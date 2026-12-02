# Run via: blender --background --python tests/blender_suites/suite_fit_pipeline.py -- --blend-root <repo_root>
# REQUIRES: elastic_fit addon installed and enabled.
#           tests/ECF_Test.blend with Body and Outfit objects.
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed

import sys
import os
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from _programmatic_geometry import (
    clear_programmatic_objects,
    get_view3d_context,
    make_icosphere,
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


def _assert_in_range(value, lo, hi, label):
    global _failed
    ok = lo <= value <= hi
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  (got {value!r}, expected [{lo}, {hi}])"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


import bpy

print("\n=== STEP 1: Load blend file ===")
if _programmatic:
    clear_programmatic_objects()
    body = make_icosphere("ECF_Body", radius=1.0)
    cloth = make_icosphere("ECF_Clothing", radius=1.1)
    BODY_NAME_LOCAL = body.name
    CLOTHING_NAME_LOCAL = cloth.name
    print("[INFO] programmatic geometry: ECF_Body, ECF_Clothing")
else:
    bpy.ops.wm.open_mainfile(filepath=BLEND_PATH)
    BODY_NAME_LOCAL = BODY_NAME
    CLOTHING_NAME_LOCAL = CLOTHING_NAME

_assert_true(BODY_NAME_LOCAL in bpy.data.objects, f"{BODY_NAME_LOCAL!r} exists in scene")
_assert_true(CLOTHING_NAME_LOCAL in bpy.data.objects, f"{CLOTHING_NAME_LOCAL!r} exists in scene")

print("\n=== STEP 2: Set mesh pickers ===")
p = bpy.context.scene.efit_props
p.body_obj = bpy.data.objects[BODY_NAME_LOCAL]
p.clothing_obj = bpy.data.objects[CLOTHING_NAME_LOCAL]
_assert_equal(p.body_obj.name, BODY_NAME_LOCAL, "body_obj set correctly")
_assert_equal(p.clothing_obj.name, CLOTHING_NAME_LOCAL, "clothing_obj set correctly")

print("\n=== STEP 3: Run fit and verify preview cache ===")
import elastic_fit.state as state
from elastic_fit import fit_session

_assert_true(not bpy.ops.efit.preview_cancel.poll(), "no active preview before fit")
before_fit = np.array([vertex.co[:] for vertex in p.clothing_obj.data.vertices])
_win, _area, _region = get_view3d_context()
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.fit()
_assert_equal(result, {"FINISHED"}, "efit.fit returned FINISHED")
_assert_true(bpy.ops.efit.preview_cancel.poll(), "preview can be cancelled after fit")
_, live = fit_session.current(bpy.context)
prepared = live.prepared
_assert_true(np.isfinite(prepared.originals).all(), "original coordinates are finite")
_assert_true(np.isfinite(prepared.displacements).all(), "fitted displacements are finite")
_assert_true(
    prepared.body_distances.shape == (len(prepared.fitted_indices),) and np.isfinite(prepared.body_distances).all(),
    "body distances have one finite value per fitted row",
)

print("\n=== STEP 4: Adjust fit_amount, verify vertices moved ===")
p = bpy.context.scene.efit_props
cloth = bpy.data.objects[CLOTHING_NAME_LOCAL]

before = [v.co.copy() for v in cloth.data.vertices]
old_amount = p.fit_amount

p.fit_amount = max(0.0, old_amount - 0.2)

after = [v.co.copy() for v in cloth.data.vertices]

moved = sum(1 for a, b in zip(before, after) if (a - b).length > 1e-6)
_assert_true(moved > 0, f"at least one vertex moved after fit_amount change ({moved} moved)")

p.fit_amount = old_amount

print("\n=== STEP 5: Verify no clipping (ray cast inside-test) ===")
from mathutils.bvhtree import BVHTree
import mathutils

MAX_CLIP_FRACTION = 0.50 if _programmatic else 0.10
if _programmatic:
    print("[INFO] programmatic MAX_CLIP_FRACTION override: 50%")

p = bpy.context.scene.efit_props
cloth = bpy.data.objects[CLOTHING_NAME_LOCAL]
body = bpy.data.objects[BODY_NAME_LOCAL]

body_verts = [v.co.copy() for v in body.data.vertices]
body_faces = [tuple(f.vertices) for f in body.data.polygons]
bvh = BVHTree.FromPolygons(body_verts, body_faces)

fitted_indices = prepared.fitted_indices
body_normals = prepared.body_normals

_assert_true(len(fitted_indices) > 0, "fitted_indices non-empty in cache")
_assert_true(body_normals is not None and len(body_normals) > 0, "cloth_body_normals non-empty in cache")

vi_to_pos = {vi: i for i, vi in enumerate(fitted_indices)}

RAY_NUDGE = 1e-3
clipping = 0
no_normal = 0

for vi in fitted_indices:
    pos = vi_to_pos.get(vi)
    if pos is None:
        no_normal += 1
        continue
    n = body_normals[pos]
    n_len = np.linalg.norm(n)
    if n_len < 1e-6:
        no_normal += 1
        continue

    co = cloth.data.vertices[vi].co
    n_unit = n / n_len
    n_unit_vec = mathutils.Vector(n_unit)

    origin = co + n_unit_vec * RAY_NUDGE
    direction = n_unit_vec

    hit_loc, hit_normal, hit_idx, hit_dist = bvh.ray_cast(origin, direction)

    if hit_loc is not None:
        clipping += 1

total = len(fitted_indices)
pct = (clipping / total * 100) if total else 0.0
max_allowed = int(total * MAX_CLIP_FRACTION)

print(f"  Checked {total} fitted vertices  |  inside body: {clipping} ({pct:.1f}%)  |  max allowed: {max_allowed} ({MAX_CLIP_FRACTION * 100:.0f}%)")
if no_normal > 0:
    print(f"  Skipped {no_normal} vertices with no cached body normal")

_assert_true(clipping <= max_allowed, f"clipping within tolerance: {clipping}/{total} ({pct:.1f}%) <= {MAX_CLIP_FRACTION * 100:.0f}% limit")

cloth = bpy.data.objects[CLOTHING_NAME_LOCAL]

_win, _area, _region = get_view3d_context()

print("\n=== STEP 6: Apply fit ===")
snapshot_after_fit = [v.co.copy() for v in cloth.data.vertices]
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.preview_apply()
_assert_true(result == {"FINISHED"}, "preview_apply returned FINISHED")
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closes after apply")

after_apply = [v.co.copy() for v in cloth.data.vertices]
stable = all((a - b).length < 0.05 for a, b in zip(snapshot_after_fit, after_apply))
_assert_true(stable, "vertex positions stable after apply")

print("\n=== Failed preview start preserves the applied fit ===")
from unittest.mock import patch

before_retry = np.array([vertex.co[:] for vertex in cloth.data.vertices])
old_modifier = cloth.modifiers.new(f"{state.EFIT_PREFIX}Smooth", "CORRECTIVE_SMOOTH")
old_modifier.iterations = 7
observed_setup = []
stage_smoothing = fit_session._stage_smoothing


def fail_smoothing(*args, **kwargs):
    stage_smoothing(*args, **kwargs)
    observed_setup.append(np.array([vertex.co[:] for vertex in cloth.data.vertices]))
    raise RuntimeError("injected smoothing failure")


p.fit_amount = 0.17
p.cleanup = True
p.smooth_iterations = 2
with patch.object(fit_session, "_stage_smoothing", fail_smoothing), bpy.context.temp_override(window=_win, area=_area, region=_region):
    try:
        result = bpy.ops.efit.fit()
    except RuntimeError as exc:
        result = {"CANCELLED"} if "injected smoothing failure" in str(exc) else str(exc)
_assert_equal(result, {"CANCELLED"}, "failed smoothing rejects the new fit")
_assert_true(len(observed_setup) == 1 and not np.array_equal(observed_setup[0], before_retry), "smoothing fails after the new coordinates were written")
_assert_true(
    np.array_equal(np.array([vertex.co[:] for vertex in cloth.data.vertices]), before_retry), "failed fit leaves the previously applied coordinates intact"
)
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "failed fit does not publish a preview")
_assert_equal(list(cloth.modifiers), [old_modifier], "failed fit preserves the old modifier and removes staged smoothing")
_assert_equal(old_modifier.iterations, 7, "failed fit preserves the old modifier settings")

print("\n=== STEP 7: Remove fit ===")
if _programmatic:
    fit_mesh = cloth.data
    unrelated = make_icosphere("ECF_UnrelatedRestoreMesh", radius=3.0)
    replacement_mesh = unrelated.data
    bpy.data.objects.remove(unrelated, do_unlink=True)
    replacement_before = np.array([vertex.co[:] for vertex in replacement_mesh.vertices])
    _assert_equal(len(replacement_before), len(before_fit), "replacement has the same vertex count")
    modifier_name = old_modifier.name
    cloth.data = replacement_mesh
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        offered = bpy.ops.efit.remove.poll()
        _assert_true(not offered, "Remove Fit refuses unrelated same-count replacement")
        if offered:
            bpy.ops.efit.remove()
    _assert_true(np.array_equal(np.array([v.co[:] for v in replacement_mesh.vertices]), replacement_before), "Remove Fit leaves replacement coordinates intact")
    _assert_true(modifier_name in cloth.modifiers, "Remove Fit leaves replacement modifiers intact")
    cloth.data = fit_mesh
    _assert_true(bpy.ops.efit.remove.poll(), "reattaching the original mesh restores the Remove Fit action")
    bpy.data.meshes.remove(replacement_mesh)
    if offered:
        sys.exit(1)

    duplicate = fit_mesh.copy()
    cloth.data = duplicate
    _assert_true(not bpy.ops.efit.remove.poll(), "Remove Fit rejects a Blender copy of the original mesh")
    cloth.data = fit_mesh
    bpy.data.meshes.remove(duplicate)

    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "applied_fit.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
        fit_mesh.edges.add(1)
        fit_mesh.edges[-1].vertices = (0, 2)
        changed_before = np.array([vertex.co[:] for vertex in fit_mesh.vertices])
        _assert_equal(len(changed_before), len(before_fit), "changed topology keeps the same vertex count")
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            try:
                result = bpy.ops.efit.remove()
            except RuntimeError as exc:
                result = {"CANCELLED"} if "topology no longer matches" in str(exc) else str(exc)
        _assert_equal(result, {"CANCELLED"}, "Remove Fit rejects in-place topology changes")
        _assert_true(np.array_equal(np.array([v.co[:] for v in fit_mesh.vertices]), changed_before), "topology rejection leaves coordinates intact")
        _assert_true(modifier_name in cloth.modifiers, "topology rejection leaves modifiers intact")
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    p = bpy.context.scene.efit_props
    cloth = p.clothing_obj
    _win, _area, _region = get_view3d_context()
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.remove()
_assert_true(result == {"FINISHED"}, "efit.remove returned FINISHED")

restored = np.array([vertex.co[:] for vertex in cloth.data.vertices])
_assert_true(np.array_equal(restored, before_fit), "Remove Fit restores the original coordinates exactly")

print("\n=== STEP 8: Exclusive fitting keeps unselected vertices fixed ===")
p.fit_mode = "EXCLUSIVE"
p.exclusive_groups.clear()
exclusive_group = cloth.vertex_groups.new(name="ECF_ExclusiveRegression")
selected = [vertex.index for vertex in cloth.data.vertices if vertex.index % 2 == 0]
frozen = [vertex.index for vertex in cloth.data.vertices if vertex.index % 2 != 0]
exclusive_group.add(selected, 1.0, "REPLACE")
entry = p.exclusive_groups.add()
entry.group_name = exclusive_group.name
p.fit_amount = 0.67
p.follow_strength = 1.0
p.follow_neighbors = 2
p.use_proximity_falloff = False
original = np.array([vertex.co[:] for vertex in cloth.data.vertices])
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.fit()
_assert_equal(result, {"FINISHED"}, "exclusive fit returned FINISHED")
initial = np.array([vertex.co[:] for vertex in cloth.data.vertices])
_assert_true(np.array_equal(initial[frozen], original[frozen]), "exclusive initial fit keeps frozen coordinates exact with follow enabled")
_assert_true(np.any(initial[selected] != original[selected]), "exclusive fit moves selected vertices")
original_name = cloth.name
cloth.name = f"{original_name}_Renamed"
replacement_mesh = cloth.data.copy()
replacement = bpy.data.objects.new(original_name, replacement_mesh)
bpy.context.collection.objects.link(replacement)
replacement_before = np.array([vertex.co[:] for vertex in replacement_mesh.vertices])
p.fit_amount = 0.72
preview_coordinates = np.array([vertex.co[:] for vertex in cloth.data.vertices])
_assert_true(np.any(preview_coordinates[selected] != initial[selected]), "a slider still moves the renamed clothing")
_assert_true(np.array_equal(preview_coordinates[frozen], original[frozen]), "exclusive preview keeps frozen coordinates exact with follow enabled")
p.fit_amount = 0.67
roundtrip = np.array([vertex.co[:] for vertex in cloth.data.vertices])
_assert_true(np.array_equal(roundtrip[frozen], original[frozen]), "exclusive slider round trip keeps frozen coordinates exact")
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.preview_cancel()
_assert_equal(result, {"FINISHED"}, "exclusive cancel returned FINISHED")
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "exclusive cancel closes the preview")
restored = np.array([vertex.co[:] for vertex in cloth.data.vertices])
_assert_true(np.array_equal(restored, original), "exclusive cancel restores all original coordinates exactly")
_assert_true(
    np.array_equal(np.array([vertex.co[:] for vertex in replacement_mesh.vertices]), replacement_before),
    "neither the slider nor cancel changes the mesh using the old name",
)
bpy.data.objects.remove(replacement, do_unlink=True)
bpy.data.meshes.remove(replacement_mesh)
cloth.name = original_name

from types import SimpleNamespace
from elastic_fit import deps, preview
from elastic_fit.deformation import PreparedFit


def _check_native_preserve_follow(backend_name, batch_tree):
    original = np.array([[2.0, 0.0, 0.0], [10.0, 20.0, 30.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [30.0, 40.0, 50.0]])
    prepared = PreparedFit(
        original,
        np.array([[0.0, 0.0, 2.0], [0.0, 0.0, 4.0]]),
        [3, 0],
        np.empty((0, 2), dtype=np.int32),
        np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]]),
        preserved_indices=[2],
        original_offset=0.25,
        offset_group_weights={"A": {3: 1.0, 0: 1.0}},
    )
    settings = SimpleNamespace(
        fit_amount=1.0,
        offset=0.25,
        disp_smooth_passes=0,
        follow_neighbors=2,
        follow_strength=0.5,
        fit_mode="FULL",
        offset_groups=[SimpleNamespace(group_name="A", influence=200.0)],
    )
    coordinates = prepared.evaluate(settings, batch_tree=batch_tree)
    _assert_true(
        np.array_equal(coordinates[[3, 0]], [[0.0, 0.25, 2.0], [2.0, 0.25, 4.0]]), f"{backend_name}: fitted vertices receive displacement and group offset"
    )
    _assert_true(
        np.array_equal(coordinates[2], [1.0, 0.0, 1.5]),
        f"{backend_name}: preserved follows sparse neighbors but not group offsets (got {coordinates[2].tolist()})",
    )
    _assert_true(np.array_equal(coordinates[[1, 4]], original[[1, 4]]), f"{backend_name}: unrelated vertices stay exact")

    # Below half the float32 spacing at x=32, initial rounding erases each delta.
    epsilon = 3 * 2.0**-21
    original = np.array([[32.0, 1.0, 0.0], [32.0, -1.0, 0.0], [0.0, 0.0, 0.0]])
    previous_error = state._efit_last_error
    previous_backend_available = deps.PYKDTREE_AVAILABLE
    mesh = bpy.data.meshes.new("ECF_FollowPrecision")
    mesh.from_pydata(original.tolist(), [], [])
    precision_cloth = bpy.data.objects.new("ECF_FollowPrecision", mesh)
    bpy.context.collection.objects.link(precision_cloth)
    try:
        deps.PYKDTREE_AVAILABLE = batch_tree is not None
        for group_offsets in (False, True):
            groups = [SimpleNamespace(group_name="A", influence=200)] if group_offsets else []
            settings = SimpleNamespace(
                fit_amount=1.0,
                offset=epsilon,
                disp_smooth_passes=0,
                follow_neighbors=2,
                follow_strength=1.0,
                fit_mode="FULL",
                offset_groups=groups,
                use_proximity_falloff=False,
            )
            prepared = PreparedFit(
                original,
                np.array([[epsilon, 0.0, 0.0], [epsilon, 0.0, 0.0]]),
                [0, 1],
                np.empty((0, 2), dtype=np.int32),
                np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]),
                preserved_indices=[2],
                original_offset=epsilon,
                offset_group_weights={"A": {0: 1.0, 1: 1.0}} if group_offsets else {},
            )
            initial = prepared.evaluate(settings, batch_tree=batch_tree, initial_fit=True)
            mesh.vertices.foreach_set("co", initial.ravel())
            mesh.update()
            observed = np.array([vertex.co[:] for vertex in mesh.vertices])
            label = f"{backend_name}, group offsets={group_offsets}"
            _assert_true(np.array_equal(observed, original), f"{label}: initial follow keeps rounded-away movement zero (preserved {observed[2].tolist()})")
            fit_session.retire()
            props = bpy.context.scene.efit_props
            for field, value in vars(settings).items():
                if field != "offset_groups":
                    setattr(props, field, value)
            props.offset_groups.clear()
            for group in groups:
                entry = props.offset_groups.add()
                entry.group_name = group.group_name
                entry.influence = group.influence
            fit_session._publish(bpy.context, precision_cloth, prepared)
            state._efit_last_error = ""
            preview._efit_preview_update(bpy.context)
            _assert_true(not state._efit_last_error, f"{label}: preview completes without error ({state._efit_last_error})")
            observed = np.array([vertex.co[:] for vertex in mesh.vertices])
            _assert_true(
                np.allclose(observed[2], [epsilon, 0.0, 0.0], rtol=2e-7, atol=0.0),
                f"{label}: preview follow retains its small displacement (preserved {observed[2].tolist()})",
            )
            expected_x = 32.0 + 2.0**-18 if group_offsets else 32.0
            _assert_true(
                np.array_equal(observed[:2, 0], [expected_x, expected_x]), f"{label}: fitted preview coordinates retain the group-offset mesh boundary"
            )
    finally:
        fit_session.retire()
        state._efit_last_error = previous_error
        deps.PYKDTREE_AVAILABLE = previous_backend_available
        bpy.data.objects.remove(precision_cloth, do_unlink=True)
        bpy.data.meshes.remove(mesh)


print("\n=== Native preserve-follow contracts ===")
_check_native_preserve_follow("mathutils", None)
if deps.PYKDTREE_AVAILABLE:
    _check_native_preserve_follow("pykdtree", deps.BatchKDTree)
else:
    print("[SKIP] Native preserve-follow batch checks: pykdtree is unavailable")

print(f"\n=== FIT PIPELINE SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
sys.exit(0 if _failed == 0 else 1)
