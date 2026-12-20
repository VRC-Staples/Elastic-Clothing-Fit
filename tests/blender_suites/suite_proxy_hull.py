# Run via: blender --background --python tests/blender_suites/suite_proxy_hull.py -- --blend-root <repo_root>
# REQUIRES: elastic_fit addon installed and enabled.
#           tests/ECF_Test.blend with Body and Outfit objects.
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
    make_notched_body,
)

_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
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

_failed = 0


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


import bpy
import mathutils
import numpy as np
import elastic_fit.pipeline as pipeline
from elastic_fit import fit_session, geometry


def _setup_scene_for_fit():
    if _programmatic:
        clear_programmatic_objects()
        body = make_concave_body("ECF_Body")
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


def _assert_clean_failure(stage, *, reason=None):
    body, cloth, win, area, region = _setup_scene_for_fit()
    bpy.context.scene.efit_props.use_proxy_hull = True
    previous_ids = _scene_ids()
    original_body = _mesh_coordinates(body)
    original_cloth = _mesh_coordinates(cloth)
    original_modifiers = tuple(modifier.name for modifier in cloth.modifiers)
    expected_error = f"Could not prepare fit: {reason or f'injected {stage} failure'}"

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
    _assert_equal(tuple(mod.name for mod in cloth.modifiers), original_modifiers, f"{stage} failure adds no modifiers")
    _assert_true("_efit_originals" not in cloth, f"{stage} failure publishes no saved originals")


def _check_invalid_shrinkwrap_output(kind, reason):
    apply_modifier = pipeline._apply_proxy_modifier
    read_coordinates = geometry.read_coordinates
    wrapped_mesh = None

    def damage_after_shrinkwrap(context, proxy, name):
        nonlocal wrapped_mesh
        shrinkwrap = proxy.modifiers[name].type == "SHRINKWRAP"
        apply_modifier(context, proxy, name)
        if not shrinkwrap:
            return
        if kind == "vertex count":
            proxy.data.vertices.add(1)
        else:
            wrapped_mesh = proxy.data

    def coordinates(mesh):
        result = read_coordinates(mesh)
        if mesh == wrapped_mesh:
            result[0, 0] = float("nan")
        return result

    with (
        patch.object(pipeline, "_apply_proxy_modifier", damage_after_shrinkwrap),
        patch.object(geometry, "read_coordinates", coordinates),
        patch.object(pipeline, "_efit_transfer_displacements", side_effect=AssertionError("Invalid proxy reached surface transfer")) as transfer,
    ):
        _assert_clean_failure(f"shrinkwrap {kind}", reason=reason)
    _assert_true(not transfer.called, f"shrinkwrap {kind}: invalid proxy never reaches surface transfer")


print("\n=== STEP 1: use_proxy_hull property default ===")
p = bpy.context.scene.efit_props
_assert_true(hasattr(p, "use_proxy_hull"), "use_proxy_hull property exists")
_assert_equal(p.use_proxy_hull, False, "use_proxy_hull defaults to False")
print("\n=== STEP 1 COMPLETE ===")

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

with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closes after cancel")
print("\n=== STEP 2 COMPLETE ===")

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

fitted_surface = _mesh_coordinates(cloth.evaluated_get(bpy.context.evaluated_depsgraph_get()))
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "Apply finishes after fitting with hull=True")
    _assert_true(not bpy.ops.efit.preview_cancel.poll(), "Apply closes the hull Preview")
_assert_true(_mesh_coordinates(cloth) == fitted_surface, "Apply keeps the fitted hull Preview geometry")
_assert_equal((len(bpy.data.objects), len(bpy.data.meshes)), tuple(map(len, previous_ids)), "Apply adds no temporary hull object or mesh")

p.use_proxy_hull = False
print("\n=== STEP 3 COMPLETE ===")

print("\n=== STEP 4: hull produces different positions than no-hull ===")

_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = False
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.fit()
no_hull_positions = [v.co.copy() for v in cloth.data.vertices]
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

_body, cloth, _win, _area, _region = _setup_scene_for_fit()
p = bpy.context.scene.efit_props
p.use_proxy_hull = True
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.fit()
hull_positions = [v.co.copy() for v in cloth.data.vertices]
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    bpy.ops.efit.preview_cancel()

differing = sum(1 for a, b in zip(no_hull_positions, hull_positions) if (a - b).length > 1e-5)
_assert_true(differing > 0, f"hull=True produces different vertex positions than hull=False ({differing} vertices differ)")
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
    acquire = geometry.temporary_mesh

    def unavailable_hull(context, source, suffix, **options):
        if source == body:
            raise geometry.DuplicateUnavailable("injected hull acquisition failure")
        return acquire(context, source, suffix, **options)

    with patch.object(geometry, "temporary_mesh", unavailable_hull):
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            result = bpy.ops.efit.fit()
    _assert_equal(result, {"FINISHED"}, "unavailable hull still produces a fit")
    _assert_true(_mesh_coordinates(cloth) == tuple(tuple(co) for co in no_hull_positions), "hull fallback fits against the real body")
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

    for kind, reason in (
        ("vertex count", "Proxy vertex count changed after shrinkwrap"),
        ("non-finite coordinates", "Proxy contains non-finite coordinates after shrinkwrap"),
    ):
        _check_invalid_shrinkwrap_output(kind, reason)

    hull_bmeshes = []

    def fail_convex_hull(bm, **_):
        hull_bmeshes.append(bm)
        raise RuntimeError("injected convex hull failure")

    hull_bmesh = SimpleNamespace(new=pipeline.bmesh.new, ops=SimpleNamespace(convex_hull=fail_convex_hull))
    with patch.object(pipeline, "bmesh", hull_bmesh):
        _assert_clean_failure("convex hull")
    _assert_equal([bm.is_valid for bm in hull_bmeshes], [False], "convex hull failure frees its bmesh")

    print("\n=== STEP 7: Exact proxy samples and surface fallback ===")
    # Unequal heights expose bleed from neighboring corner movements on a flat target.
    body, cloth, win, area, region = _setup_scene_for_fit()
    for obj, vertices in (
        (body, [(-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)]),
        (cloth, [(0, 0, 0.02), (0.25, 0, 0.08), (0.25, 0.25, 0.04), (0, 0.25, 0.1)]),
    ):
        obj.data.clear_geometry()
        obj.data.from_pydata(vertices, [], [(0, 1, 2, 3)])
        obj.data.update()
    p = bpy.context.scene.efit_props
    p.use_proxy_hull = False
    p.offset = 0.0
    p.fit_amount = 1.0
    p.disp_smooth_passes = 0
    p.smooth_iterations = 0
    p.post_laplacian = False
    expected = np.array(_mesh_coordinates(cloth))
    expected[:, 2] = 0.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "fit the uneven panel to a plane")
        _assert_true(np.allclose(_mesh_coordinates(cloth), expected, atol=2e-7, rtol=0), "full fit reaches the plane without neighboring height bleed")
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "cancel the panel fit")

    # Past a finite edge the nearest-point offset has a sideways component.
    # Sliding along the face normal instead would leave every X at 2.
    for vertex in cloth.data.vertices:
        vertex.co.x += 2.125
    cloth.data.update()
    p.offset = 0.05
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "fit beyond a body edge")
    fresh = np.array(_mesh_coordinates(cloth))
    _assert_true(np.all(fresh[:, 0] > 2.03), "the outside wrap moves away from the edge, not straight up")
    bpy.ops.efit.preview_cancel()
    p.offset = 0.0
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "start with zero offset at the edge")
    zero = np.array(_mesh_coordinates(cloth))
    previous_ids = _scene_ids()
    body.location.z += 1
    bpy.context.view_layer.update()
    p.offset = 0.05
    np.testing.assert_array_equal(_mesh_coordinates(cloth), fresh)
    p.offset = 0.0
    np.testing.assert_array_equal(_mesh_coordinates(cloth), zero)
    _assert_equal(_scene_ids(), previous_ids, "spacing edits leave no temporary meshes or objects")
    body.location.z -= 1
    bpy.ops.efit.preview_cancel()

    # A coincident preserved point must not pin a fitted sample. Gather in fitted order.
    originals = np.array([(0, 0, 0), (0, 0, 0), (1, 0, 0), (0, 1, 0)], dtype=np.float64)
    pre = np.vstack((originals, [0.5, 0.5, 0]))
    post = pre.copy()
    post[:, 2] = [2, 2, 4, 8, 16]
    moves = pipeline._proxy_samples(cloth, pre, originals, [3, 0], [1, 2]).displacements(pre, post)
    _assert_true(np.array_equal(moves, [[0, 0, 8], [0, 0, 2]]), "sparse transfer keeps fitted row order and fitted wins coincident ties")

    # A loose vertex in the original prefix is not a face sample.
    pre[4] = (0.25, 0.25, 0)
    post = pre.copy()
    post[:4, 2] = 3
    moves = pipeline._proxy_samples(cloth, pre, pre.copy(), [4], []).displacements(pre, post)
    _assert_true(np.allclose(moves, [[0, 0, 3]]), "loose points still sample the nearest face")

    # A loose sample in the same request must not make two coincident seam
    # vertices borrow the first corner's motion. The loose point is at corner 3.
    pre[4] = pre[3]
    post = pre.copy()
    post[:, 2] = [2, 7, 4, 8, 16]
    moves = pipeline._proxy_samples(cloth, pre, pre.copy(), [4, 1, 0], []).displacements(pre, post)
    _assert_true(np.array_equal(moves, [[0, 0, 8], [0, 0, 7], [0, 0, 2]]), "loose fallback preserves aligned seam movements")

    # Reordered corners: the center is equidistant from four corners. The right
    # corner coincides with a preserved point and contributes zero, not its height.
    pre = np.array([(-1, 0, 0), (0, -1, 0), (1, 0, 0), (0, 1, 0)], dtype=np.float64)
    post = pre.copy()
    post[:, 2] = [4, 0, 12, 0]
    originals = np.array([(0, 0, 0), (1, 0, 0), (-1, 0, 0)], dtype=np.float64)
    moves = pipeline._proxy_samples(cloth, pre, originals, [0, 2], [1]).displacements(pre, post)
    _assert_true(np.array_equal(moves, [[0, 0, 1], [0, 0, 4]]), "surface lookup interpolates missing samples but reproduces exact corners")

    # At the center, the two horizontal corners are twice as close as the vertical ones.
    # Only the left corner moves: its share is 2 of 6, not 1 of 4.
    pre = np.array([(-1, 0, 0), (0, -2, 0), (1, 0, 0), (0, 2, 0)], dtype=np.float64)
    post = pre.copy()
    post[0, 2] = 6
    moves = pipeline._proxy_samples(cloth, pre, np.zeros((1, 3)), [0], []).displacements(pre, post)
    _assert_true(np.allclose(moves, [[0, 0, 2]], rtol=0, atol=1e-7), "closer corners contribute more to the fallback movement")

    print("\n=== STEP 8: Hull Fit bridges a notch ===")
    p.body_obj = make_notched_body()
    # Without a hull the closest points are the lips at x = ±1. With a hull the
    # nearest surface is the plane y = 2, so the panel must keep its width.
    panel = np.array([(-0.5, 2.25, -0.25), (0.5, 2.25, -0.25), (0.5, 2.25, 0.25), (-0.5, 2.25, 0.25)])
    cloth.data.clear_geometry()
    cloth.data.from_pydata(panel.tolist(), [], [(0, 1, 2, 3)])
    cloth.data.update()
    with bpy.context.temp_override(window=win, area=area, region=region):
        for hull in (False, True):
            p.use_proxy_hull = hull
            expected = panel.copy()
            expected[:, 1] = 2
            if not hull:
                expected[:, 0] = [-1, 1, 1, -1]
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"notch fit starts with hull={hull}")
            _assert_true(np.allclose(_mesh_coordinates(cloth), expected, rtol=0, atol=1e-6), f"notch fit reaches {'bridge' if hull else 'lips'}")
            _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"cancel notch fit with hull={hull}")
    p.use_proxy_hull = False

print("@@ECF_COMPLETE@@ suite_proxy_hull.py")

print(f"\n=== PROXY HULL SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
sys.exit(0 if _failed == 0 else 1)
