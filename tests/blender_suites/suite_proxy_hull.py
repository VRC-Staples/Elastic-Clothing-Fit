# suite_proxy_hull.py
# Run via: blender --background --python tests/blender_suites/suite_proxy_hull.py -- --blend-root <repo_root>
#
# REQUIRES: elastic_fit addon installed and enabled.
#           tests/ECF_Test.blend with Body and Outfit objects.
#
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed

import sys
import os
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
from _programmatic_geometry import (
    clear_programmatic_objects,
    get_view3d_context,
    make_concave_body,
    make_icosphere,
)

# ---- parse CLI args ----
_argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
_blend_root = None
_programmatic = False
_i = 0
while _i < len(_argv):
    if _argv[_i] == "--blend-root" and _i + 1 < len(_argv):
        _blend_root = _argv[_i + 1]
        _i += 2
    elif _argv[_i] == "--programmatic":
        _programmatic = True
        _i += 1
    else:
        _i += 1

if _blend_root is None and not _programmatic:
    print("[ERROR] --blend-root <repo_root> is required (unless --programmatic is set)")
    sys.exit(1)

BLEND_PATH = os.path.join(_blend_root, "tests", "ECF_Test.blend") if _blend_root else None
BODY_NAME = "Body"
CLOTHING_NAME = "Outfit"

# ---- failure counter ----
_failed = 0


# ---- test helpers ----
def _assert_true(condition, label):
    global _failed
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        _failed += 1
    return condition


def _assert_equal(actual, expected, label):
    global _failed
    ok = actual == expected
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  (got {actual!r}, expected {expected!r})"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


# ---- import bpy (Blender's Python API) ----
import bpy
import mathutils
import elastic_fit.pipeline as pipeline
from elastic_fit import fit_session


def _setup_scene_for_fit():
    """Create/reset test geometry and bind efit mesh pickers for one fit pass."""
    if _programmatic:
        clear_programmatic_objects()
        body = make_concave_body("ECF_Body")
        # Radius 1.2 intentionally increases contact with concave regions so
        # STEP 4 produces measurable hull/no-hull divergence.
        cloth = make_icosphere("ECF_Clothing", radius=1.2)
        print("[INFO] programmatic geometry: concave body + sphere clothing")
    else:
        bpy.ops.wm.open_mainfile(filepath=BLEND_PATH)
        body = bpy.data.objects[BODY_NAME]
        cloth = bpy.data.objects[CLOTHING_NAME]

    p = bpy.context.scene.efit_props
    p.body_obj = body
    p.clothing_obj = cloth
    if _programmatic:
        p.proxy_triangles = 10_000

    # Re-fetch VIEW_3D handles after each scene reset; references can go stale.
    _win, _area, _region = get_view3d_context()
    return body, cloth, _win, _area, _region


def _scene_ids():
    return (
        {(obj.name, obj.as_pointer()) for obj in bpy.data.objects},
        {(mesh.name, mesh.as_pointer()) for mesh in bpy.data.meshes},
    )


def _mesh_coordinates(obj):
    return tuple(tuple(vertex.co) for vertex in obj.data.vertices)


def _assert_clean_failure(stage):
    body, cloth, win, area, region = _setup_scene_for_fit()
    bpy.context.scene.efit_props.use_proxy_hull = True
    previous_ids = _scene_ids()
    original_body = _mesh_coordinates(body)
    original_cloth = _mesh_coordinates(cloth)
    original_modifiers = tuple(modifier.name for modifier in cloth.modifiers)
    expected_error = f"Could not prepare fit: injected {stage} failure"

    with bpy.context.temp_override(window=win, area=area, region=region):
        try:
            result = bpy.ops.efit.fit()
        except RuntimeError as exc:
            # bpy.ops raises for an ERROR report even when execute returns CANCELLED.
            _assert_true(expected_error in str(exc), f"{stage} failure has a Fit error report")
        else:
            _assert_equal(result, {"CANCELLED"}, f"{stage} failure cancels Fit")
        _assert_true(not bpy.ops.efit.preview_cancel.poll(), f"{stage} failure publishes no preview")

    _assert_equal(_scene_ids(), previous_ids, f"{stage} failure leaves no temporary object or mesh")
    _assert_true(_mesh_coordinates(body) == original_body, f"{stage} failure leaves body unchanged")
    _assert_true(_mesh_coordinates(cloth) == original_cloth, f"{stage} failure leaves cloth unchanged")
    _assert_equal(tuple(mod.name for mod in cloth.modifiers), original_modifiers,
                  f"{stage} failure adds no modifiers")
    _assert_true("_efit_originals" not in cloth, f"{stage} failure publishes no saved originals")


# ============================================================
# STEP 1: Property exists with correct default
# ============================================================
print("\n=== STEP 1: use_proxy_hull property default ===")
p = bpy.context.scene.efit_props
_assert_true(hasattr(p, "use_proxy_hull"), "use_proxy_hull property exists")
_assert_equal(p.use_proxy_hull, False, "use_proxy_hull defaults to False")
print("\n=== STEP 1 COMPLETE ===")

# ============================================================
# STEP 2: Hull disabled -- fit produces same result as baseline
#         (toggle=False must not change pipeline behaviour)
# ============================================================
print("\n=== STEP 2: hull=False fit runs without error ===")
_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = False
previous_ids = _scene_ids()

with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.fit()

_assert_equal(result, {"FINISHED"}, "efit.fit returned FINISHED with hull=False")
_assert_true(bpy.ops.efit.preview_cancel.poll(), "preview can be cancelled after fit with hull=False")

_assert_equal(_scene_ids(), previous_ids, "hull=False leaves no temporary object or mesh")

# Cancel preview so the clothing is restored before the hull test.
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closes after cancel")
print("\n=== STEP 2 COMPLETE ===")

# ============================================================
# STEP 3: Hull enabled -- fit runs without error, no hull leaks
# ============================================================
print("\n=== STEP 3: hull=True fit runs, no hull leaks ===")
_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = True
previous_ids = _scene_ids()

with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.fit()

_assert_equal(result, {"FINISHED"}, "efit.fit returned FINISHED with hull=True")
_assert_true(bpy.ops.efit.preview_cancel.poll(), "preview can be cancelled after fit with hull=True")

_assert_equal(_scene_ids(), previous_ids, "hull=True leaves no temporary object or mesh")

# Fitted vertices must have actually moved from their original positions.
_, live = fit_session.current(bpy.context)
prepared = live.prepared
originals = prepared.originals
fitted = prepared.fitted_indices

moved = 0
for vi in fitted:
    idx = int(vi)
    arr_row = mathutils.Vector(originals[idx])
    if (cloth.data.vertices[idx].co - arr_row).length > 1e-6:
        moved += 1

_assert_true(moved > 0, f"at least one fitted vertex moved with hull=True ({moved} moved)")

# Apply and confirm hull still absent after apply.
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_apply()
hull_after_apply = [o for o in bpy.data.objects if "HullProxy" in o.name]
_assert_equal(len(hull_after_apply), 0, "no EFit_HullProxy after apply")

# Reset.
p.use_proxy_hull = False
print("\n=== STEP 3 COMPLETE ===")

# ============================================================
# STEP 4: Hull produces different vertex positions than no-hull
#         (verifies the hull actually changes the shrinkwrap target)
# ============================================================
print("\n=== STEP 4: hull produces different positions than no-hull ===")

# Fit WITHOUT hull and record applied positions.
_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = False
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.fit()
no_hull_positions = [v.co.copy() for v in cloth.data.vertices]
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

# Fit WITH hull and record applied positions.
_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = True
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.fit()
hull_positions = [v.co.copy() for v in cloth.data.vertices]
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

# At least some vertices must differ between the two fits.
# On a body with concave regions the hull fills those areas, so the
# shrinkwrap displaces clothing vertices differently.
differing = sum(
    1 for a, b in zip(no_hull_positions, hull_positions)
    if (a - b).length > 1e-5
)
_assert_true(
    differing > 0,
    f"hull=True produces different vertex positions than hull=False ({differing} vertices differ)"
)
print(f"  differing_verts: {differing}")
print(f"  {differing}/{len(hull_positions)} vertices differ between hull and no-hull fits")

p.use_proxy_hull = False
print("\n=== STEP 4 COMPLETE ===")

if _programmatic:
    print("\n=== STEP 5: Unavailable hull falls back to the borrowed body ===")
    body, cloth, _win, _area, _region = _setup_scene_for_fit()
    body.name = "EFit_BorrowedBody"
    p = bpy.context.scene.efit_props
    p.cleanup = True
    p.use_proxy_hull = True
    previous_ids = _scene_ids()
    original_body = _mesh_coordinates(body)
    acquire = pipeline._temporary_fit_mesh

    def unavailable_hull(context, source, suffix):
        if source == body:
            raise pipeline._DuplicateUnavailable("injected hull acquisition failure")
        return acquire(context, source, suffix)

    with patch.object(pipeline, "_temporary_fit_mesh", unavailable_hull):
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            result = bpy.ops.efit.fit()
    _assert_equal(result, {"FINISHED"}, "unavailable hull still produces a fit")
    _assert_true(_mesh_coordinates(cloth) == tuple(tuple(co) for co in no_hull_positions),
                 "hull fallback fits against the real body")
    _assert_equal(_scene_ids(), previous_ids, "hull fallback leaves no temporary object or mesh")
    _assert_true(_mesh_coordinates(body) == original_body, "hull fallback leaves body unchanged")
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        bpy.ops.efit.preview_cancel()
    body.name = "ECF_Body"

    print("\n=== STEP 6: Preparation errors leave no temporary geometry or preview ===")
    for stage, function in (
        ("clothing proxy", "_prepare_clothing_proxy"),
        ("shrinkwrap", "_efit_shrinkwrap_proxy"),
        ("transfer", "_efit_transfer_displacements"),
    ):
        with patch.object(pipeline, function, side_effect=RuntimeError(f"injected {stage} failure")):
            _assert_clean_failure(stage)

    hull_bmeshes = []

    def fail_convex_hull(bm, **_):
        hull_bmeshes.append(bm)
        raise RuntimeError("injected convex hull failure")

    hull_bmesh = SimpleNamespace(
        new=pipeline.bmesh.new, ops=SimpleNamespace(convex_hull=fail_convex_hull))
    with patch.object(pipeline, "bmesh", hull_bmesh):
        _assert_clean_failure("convex hull")
    _assert_equal([bm.is_valid for bm in hull_bmeshes], [False],
                  "convex hull failure frees its bmesh")

print("\n=== ALL PROXY HULL TESTS COMPLETE ===")

# ============================================================
# Exit
# ============================================================
print(f"\n=== PROXY HULL SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
sys.exit(0 if _failed == 0 else 1)
