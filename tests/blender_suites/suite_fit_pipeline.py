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
if not _assert_true(body_normals is not None and len(body_normals) > 0, "cloth_body_normals non-empty in cache") or body_normals is None:
    sys.exit(1)

RAY_NUDGE = 1e-3
clipping = 0
checked = 0

for vi, normal in zip(fitted_indices, body_normals):
    n_len = np.linalg.norm(normal)
    if not np.isfinite(n_len) or n_len < 1e-6:
        continue

    co = cloth.data.vertices[vi].co
    direction = mathutils.Vector(normal / n_len)
    hit_loc, _, _, _ = bvh.ray_cast(co + direction * RAY_NUDGE, direction)
    checked += 1
    if hit_loc is not None:
        clipping += 1

total = len(fitted_indices)
_assert_true(checked == total and checked > 0, f"clipping ray cast checked every fitted vertex ({checked}/{total})")
if checked:
    fraction = clipping / checked
    _assert_true(fraction <= MAX_CLIP_FRACTION, f"clipping within tolerance: {clipping}/{checked} ({fraction:.1%}) <= {MAX_CLIP_FRACTION:.1%}")

cloth = bpy.data.objects[CLOTHING_NAME_LOCAL]

_win, _area, _region = get_view3d_context()


def _evaluated_coordinates(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    return np.array([vertex.co[:] for vertex in evaluated.data.vertices], dtype=np.float32)


print("\n=== STEP 6: Apply fit ===")
before_apply = _evaluated_coordinates(cloth)
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    result = bpy.ops.efit.preview_apply()
_assert_true(result == {"FINISHED"}, "preview_apply returned FINISHED")
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closes after apply")

_assert_true(np.array_equal(_evaluated_coordinates(cloth), before_apply), "Apply preserves the evaluated preview coordinates")

print("\n=== Failed preview start preserves the applied fit ===")
from unittest.mock import patch

before_retry = np.array([vertex.co[:] for vertex in cloth.data.vertices])
old_modifier = cloth.modifiers.new(f"{state.EFIT_PREFIX}Smooth", "CORRECTIVE_SMOOTH")
old_modifier.iterations = 7
observed_setup = []


def fail_publish(*args, **kwargs):
    coordinates = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    staged = [modifier.type for modifier in cloth.modifiers]
    observed_setup.append((coordinates, staged))
    raise RuntimeError("injected smoothing failure")


p.fit_amount = 0.17
p.cleanup = True
p.smooth_iterations = 2
with patch.object(fit_session, "_publish", fail_publish), bpy.context.temp_override(window=_win, area=_area, region=_region):
    try:
        result = bpy.ops.efit.fit()
    except RuntimeError as exc:
        result = {"CANCELLED"} if "injected smoothing failure" in str(exc) else str(exc)
_assert_equal(result, {"CANCELLED"}, "failed smoothing rejects the new fit")
_assert_true(len(observed_setup) == 1 and not np.array_equal(observed_setup[0][0], before_retry), "startup fails after the new coordinates were written")
_assert_true(len(observed_setup) == 1 and observed_setup[0][1].count("CORRECTIVE_SMOOTH") == 2, "startup fails after corrective smoothing was staged")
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
    previous_backend = deps.follow_backend()
    mesh = bpy.data.meshes.new("ECF_FollowPrecision")
    mesh.from_pydata(original.tolist(), [], [])
    precision_cloth = bpy.data.objects.new("ECF_FollowPrecision", mesh)
    bpy.context.collection.objects.link(precision_cloth)
    try:
        deps.BatchKDTree = batch_tree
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
                follow_backend=deps.follow_backend,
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
        deps.BatchKDTree = previous_backend
        bpy.data.objects.remove(precision_cloth, do_unlink=True)
        bpy.data.meshes.remove(mesh)


print("\n=== Native preserve-follow contracts ===")
_check_native_preserve_follow("mathutils", None)
if deps.follow_backend() is not None:
    _check_native_preserve_follow("batch", deps.follow_backend())
else:
    print("[SKIP] Native preserve-follow batch checks: no batch backend is available")


def check_linked_saved_fit():
    scene = bpy.context.scene
    owner_scene = bpy.data.scenes.new("ECF_SavedFitScene")
    owner = make_icosphere("ECF_SavedFitOwner", radius=1.2)
    p.clothing_obj = owner
    p.offset_groups.clear()
    p.fit_amount = 1.0
    p.offset = 0.0
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.use_proximity_falloff = False
    p.proxy_triangles = 10000
    original = np.array([vertex.co[:] for vertex in owner.data.vertices])
    linked = None
    try:
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "owner fit starts")
            _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "owner fit applies")
        fitted = np.array([vertex.co[:] for vertex in owner.data.vertices])
        _assert_true(not np.array_equal(fitted, original), "owner's applied fit changed its coordinates")
        _assert_true(bpy.ops.efit.remove.poll(), "owner can Remove Fit before the linked fitting attempt")

        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            _assert_equal(bpy.ops.object.duplicate(linked=True), {"FINISHED"}, "Blender creates a linked duplicate")
        linked = bpy.context.view_layer.objects.active
        owner_scene.collection.objects.link(owner)
        scene.collection.objects.unlink(owner)
        _assert_true(linked != owner and linked.data == owner.data and owner.name not in scene.objects, "linked duplicate shares a mesh across scenes")
        p.clothing_obj = linked
        _assert_true(bpy.ops.efit.remove.poll(), "the linked duplicate also carries the copied saved fit metadata")
        p.offset = 0.04
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            try:
                result = bpy.ops.efit.fit()
            except RuntimeError as exc:
                result = {"CANCELLED"} if owner.name in str(exc) and "single-user" in str(exc) else str(exc)
            _assert_equal(result, {"CANCELLED"}, "linked fit refuses and names the saved fit owner and remedy")
            _assert_true(np.array_equal(np.array([v.co[:] for v in linked.data.vertices]), fitted), "refused fit leaves shared coordinates exact")
            if not _assert_true(not bpy.ops.efit.preview_cancel.poll(), "refused fit does not publish a preview"):
                bpy.ops.efit.preview_cancel()

            scene.collection.objects.link(owner)
            p.clothing_obj = owner
            if _assert_true(bpy.ops.efit.remove.poll(), "owner remains eligible for Remove Fit"):
                _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "owner removes its saved fit")
            _assert_true(np.array_equal(np.array([v.co[:] for v in linked.data.vertices]), original), "owner restores exact originals on both linked objects")
    finally:
        p.clothing_obj = cloth
        mesh = owner.data
        if linked is not None:
            bpy.data.objects.remove(linked, do_unlink=True)
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.scenes.remove(owner_scene)


def _check_atomic_smoothing_apply(failure):
    smoothing_cloth = make_icosphere("ECF_AtomicSmoothing", radius=1.175)
    mesh = smoothing_cloth.data
    mesh.vertices[0].co *= 1.35
    uv_layer = mesh.uv_layers.new(name="ECF_AtomicUV")
    original_uvs = np.linspace(0.0, 1.0, 2 * len(uv_layer.data), dtype=np.float32)
    uv_layer.data.foreach_set("uv", original_uvs)
    p.clothing_obj = smoothing_cloth
    p.smooth_factor = 0.65
    p.smooth_iterations = 3
    p.post_laplacian = True
    p.preserve_uvs = True

    try:
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"{failure}: Preview starts with two smoothing effects")
            _check_smoothing_failure_and_retry(smoothing_cloth, mesh, original_uvs, failure)
    finally:
        p.clothing_obj = cloth
        bpy.data.objects.remove(smoothing_cloth, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def _check_smoothing_failure_and_retry(smoothing_cloth, mesh, original_uvs, failure):
    def coordinates(obj):
        return np.array([vertex.co[:] for vertex in obj.data.vertices], dtype=np.float32)

    before = coordinates(smoothing_cloth)
    evaluated = _evaluated_coordinates(smoothing_cloth)
    modifier_settings = [(modifier.name, modifier.type, modifier.iterations) for modifier in smoothing_cloth.modifiers]
    names = [name for name, _, _ in modifier_settings]
    if not _assert_equal([kind for _, kind, _ in modifier_settings], ["CORRECTIVE_SMOOTH", "LAPLACIANSMOOTH"], f"{failure}: both effects exist before Apply"):
        return
    objects_and_meshes = (set(bpy.data.objects.keys()), set(bpy.data.meshes.keys()))
    modified_uvs = 1.0 - original_uvs
    mesh.uv_layers["ECF_AtomicUV"].data.foreach_set("uv", modified_uvs)
    real_apply = bpy.ops.object.modifier_apply
    changed_after_first_bake = []
    remove_second = failure == "missing second modifier"

    def fail_second_bake(*, modifier):
        target = bpy.context.active_object
        if modifier == names[1] and failure == "cancelled second bake":
            return {"CANCELLED"}
        result = real_apply(modifier=modifier)
        if modifier == names[0]:
            changed_after_first_bake.append(result == {"FINISHED"} and not np.array_equal(coordinates(target), before))
            if remove_second:
                target.modifiers.remove(target.modifiers[names[1]])
        return result

    object_ops = SimpleNamespace(modifier_apply=fail_second_bake, mode_set=bpy.ops.object.mode_set, select_all=bpy.ops.object.select_all)
    real_restore_uvs = fit_session._restore_uvs
    restored = []

    def fail_after_uv_write(target_mesh, uvs):
        real_restore_uvs(target_mesh, uvs)
        if failure == "failed UV commit" and not restored:
            restored.append(True)
            raise RuntimeError("injected failure after writing live UVs")

    with patch.object(bpy.ops, "object", object_ops), patch.object(fit_session, "_restore_uvs", fail_after_uv_write):
        try:
            result = bpy.ops.efit.preview_apply()
        except RuntimeError as exc:
            result = str(exc)
    if failure == "failed UV commit":
        _assert_equal(restored, [True], "the commit fault follows a real live UV write")
    _assert_equal(changed_after_first_bake, [True], f"{failure}: the first real bake changed coordinates before the failure")
    _assert_equal(result, {"CANCELLED"}, f"{failure}: Apply reports failure")
    _assert_true(smoothing_cloth.data == mesh and np.array_equal(coordinates(smoothing_cloth), before), f"{failure}: original mesh and coordinates survive")
    remaining = [(modifier.name, modifier.type, modifier.iterations) for modifier in smoothing_cloth.modifiers]
    _assert_equal(remaining, modifier_settings, f"{failure}: original modifiers and settings survive in order")
    actual_uvs = np.empty_like(original_uvs)
    mesh.uv_layers["ECF_AtomicUV"].data.foreach_get("uv", actual_uvs)
    _assert_true(np.array_equal(actual_uvs, modified_uvs), f"{failure}: failed Apply leaves live UVs intact")
    _assert_equal((set(bpy.data.objects.keys()), set(bpy.data.meshes.keys())), objects_and_meshes, f"{failure}: no temporary objects or meshes remain")

    if _assert_true(bpy.ops.efit.preview_apply.poll(), f"{failure}: Preview stays open for retry"):
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, f"{failure}: Apply can be retried")
        _assert_true(smoothing_cloth.data == mesh and not smoothing_cloth.modifiers, f"{failure}: retry keeps the mesh and removes baked effects")
        _assert_true(np.array_equal(coordinates(smoothing_cloth), evaluated), f"{failure}: retry bakes the exact two-effect evaluated geometry")
        mesh.uv_layers["ECF_AtomicUV"].data.foreach_get("uv", actual_uvs)
        _assert_true(np.array_equal(actual_uvs, original_uvs), f"{failure}: successful Apply restores the saved UVs")
        _assert_true(bpy.ops.efit.remove.poll(), f"{failure}: saved fit stays bound to the original mesh")


def _start_smoothing_preview(test_cloth, *, cleanup=True):
    p.clothing_obj = test_cloth
    p.cleanup = cleanup
    p.smooth_iterations = 3
    p.post_laplacian = True
    return bpy.ops.efit.fit()


def _remove_smoothing_test_clothing(test_cloth):
    fit_session.retire()
    p.clothing_obj = cloth
    mesh = test_cloth.data
    bpy.data.objects.remove(test_cloth, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def _base_coordinates(obj):
    return np.array([vertex.co[:] for vertex in obj.data.vertices], dtype=np.float32)


def _check_smoothing_toggle_and_finish(action):
    test_cloth = make_icosphere("ECF_OwnedSmoothing", radius=1.175)
    original = _base_coordinates(test_cloth)
    try:
        _assert_equal(_start_smoothing_preview(test_cloth, cleanup=False), {"FINISHED"}, f"{action}: fit starts without a collision")
        owned = {modifier.type: modifier.name for modifier in test_cloth.modifiers}
        foreign = test_cloth.modifiers.new("EFit_Smooth", "CORRECTIVE_SMOOTH")
        foreign.show_viewport = False
        foreign.iterations = 9
        p.smooth_iterations = 4
        corrective = test_cloth.modifiers[owned["CORRECTIVE_SMOOTH"]]
        _assert_equal(corrective.iterations, 4, f"{action}: live sync retunes the owned modifier")
        _assert_equal(foreign.iterations, 9, f"{action}: live sync leaves a friendly-name modifier alone")
        p.smooth_iterations = 0
        p.post_laplacian = False
        _assert_equal(list(test_cloth.modifiers.keys()), [foreign.name], f"{action}: disabling smoothing removes only owned modifiers")
        p.smooth_iterations = 2
        p.post_laplacian = True
        recreated = {modifier.type: modifier.name for modifier in test_cloth.modifiers if modifier != foreign}
        _assert_equal(set(recreated), set(owned), f"{action}: both owned modifier types return")
        _assert_true(not set(recreated.values()).intersection(owned.values()), f"{action}: re-enabled modifiers receive fresh names")
        before = _base_coordinates(test_cloth)
        p.fit_amount = 0.37 if p.fit_amount > 0.5 else 0.74
        _assert_true(not np.array_equal(_base_coordinates(test_cloth), before), f"{action}: shape sliders still work with valid smoothing")
        expected = _evaluated_coordinates(test_cloth) if action == "Apply" else original
        finish = bpy.ops.efit.preview_apply if action == "Apply" else bpy.ops.efit.preview_cancel
        _assert_equal(finish(), {"FINISHED"}, f"{action}: valid preview finishes")
        _assert_equal(list(test_cloth.modifiers.keys()), ["EFit_Smooth"], f"{action}: only the foreign modifier remains")
        if "EFit_Smooth" in test_cloth.modifiers:
            _assert_equal(test_cloth.modifiers["EFit_Smooth"].iterations, 9, f"{action}: the foreign modifier still has its original settings")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), expected), f"{action}: coordinates match the evaluated Preview or originals")
        if action == "Apply":
            _check_remove_with_other_preview(test_cloth, original)
        return set(owned.values()) | set(recreated.values())
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_remove_with_other_preview(applied_cloth, original):
    other = make_icosphere("ECF_OtherPreview", radius=1.175)
    try:
        _assert_equal(_start_smoothing_preview(other), {"FINISHED"}, "an unrelated Preview starts while another clothing object has a saved fit")
        p.clothing_obj = applied_cloth
        if _assert_true(bpy.ops.efit.remove.poll(), "Remove Fit remains available for clothing outside the active Preview"):
            _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "Remove Fit still restores an unrelated applied fit")
            _assert_true(np.array_equal(_base_coordinates(applied_cloth), original), "unrelated Remove Fit restores its original coordinates")
        live = fit_session.current(bpy.context)
        _assert_true(live is not None and live[0] == other, "unrelated Remove Fit leaves the active Preview bound")
    finally:
        _remove_smoothing_test_clothing(other)


def _assert_smoothing_conflict(test_cloth, change, reserved_name):
    before = _base_coordinates(test_cloth)
    modifiers = [(modifier.name, modifier.type, modifier.iterations) for modifier in test_cloth.modifiers]
    settings_error = state._efit_last_error
    state._efit_last_error = ""
    try:
        p.smooth_iterations = 11
        p.fit_amount = 0.29 if p.fit_amount > 0.5 else 0.84
        _assert_true(reserved_name in state._efit_last_error, f"{change}: live updates report the modifier to recover")
        _assert_true("before Fit" in state._efit_last_error, f"{change}: recovery directs Undo back to before Fit")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), f"{change}: live shape changes stop before writes")
        _assert_equal(
            [(modifier.name, modifier.type, modifier.iterations) for modifier in test_cloth.modifiers],
            modifiers,
            f"{change}: live sync validates the second effect before retuning the first",
        )
    finally:
        state._efit_last_error = settings_error

    body = p.body_obj
    test_cloth.select_set(False)
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        _assert_equal(bpy.ops.efit.preview_apply(), {"CANCELLED"}, f"{change}: Apply refuses the conflict")
        _assert_true(body.mode == "EDIT" and bpy.context.active_object == body and not test_cloth.select_get(), f"{change}: Apply leaves mode and selection")
        if bpy.ops.efit.preview_cancel.poll():
            _assert_equal(bpy.ops.efit.preview_cancel(), {"CANCELLED"}, f"{change}: Cancel refuses the conflict")
        else:
            _assert_true(False, f"{change}: Cancel remains available after refused Apply")
        _assert_true(body.mode == "EDIT" and bpy.context.active_object == body and not test_cloth.select_get(), f"{change}: Cancel leaves mode and selection")
    finally:
        if bpy.context.active_object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    _assert_true(np.array_equal(_base_coordinates(test_cloth), before), f"{change}: refusal leaves coordinates intact")
    _assert_equal(
        [(modifier.name, modifier.type, modifier.iterations) for modifier in test_cloth.modifiers], modifiers, f"{change}: refusal keeps all modifiers"
    )


def _check_remove_from_linked_preview():
    test_cloth = make_icosphere("ECF_LinkedPreview", radius=1.175)
    original = _base_coordinates(test_cloth)
    linked = None
    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, "linked-preview fixture starts Fit")
        before = _base_coordinates(test_cloth)
        _assert_true(not np.array_equal(before, original), "linked-preview fixture has displaced coordinates")
        linked = test_cloth.copy()
        bpy.context.collection.objects.link(linked)
        p.clothing_obj = linked
        _assert_equal(linked.data, test_cloth.data, "linked duplicate uses the active Preview mesh")
        _assert_true(not bpy.ops.efit.remove.poll(), "Remove Fit refuses a linked duplicate of active Preview clothing")
        _assert_true(not fit_session.remove(linked), "direct Remove Fit refuses the linked duplicate")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "linked removal refusal leaves Preview coordinates intact")
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "the owner can still cancel the Preview")
        _assert_true(np.array_equal(_base_coordinates(linked), original), "cancelling restores the shared mesh to its exact original coordinates")
    finally:
        if linked is not None:
            bpy.data.objects.remove(linked, do_unlink=True)
        _remove_smoothing_test_clothing(test_cloth)


def _check_smoothing_conflict(change):
    test_cloth = make_icosphere("ECF_SmoothingConflict", radius=1.175)
    original = _base_coordinates(test_cloth)
    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, f"{change}: Preview starts")
        effect = next(modifier for modifier in test_cloth.modifiers if modifier.type == "LAPLACIANSMOOTH")
        reserved_name = effect.name
        if change == "removed":
            test_cloth.modifiers.remove(effect)
        else:
            effect.name = "Renamed Preview Laplacian"
            if change == "same-name replacement":
                foreign = test_cloth.modifiers.new(reserved_name, "LAPLACIANSMOOTH")
                foreign.iterations = 8
                _assert_equal(foreign.name, reserved_name, "replacement claims the exact reserved name and type")
        _assert_smoothing_conflict(test_cloth, change, reserved_name)
        if change == "same-name replacement":
            before = _base_coordinates(test_cloth)
            names = list(test_cloth.modifiers.keys())
            _assert_true(not bpy.ops.efit.remove.poll(), "Remove Fit is unavailable for the bound Preview clothing")
            _assert_true(not fit_session.remove(test_cloth), "direct Remove Fit cannot bypass the ownership check")
            _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "refused Remove Fit leaves Preview coordinates intact")
            _assert_equal(list(test_cloth.modifiers.keys()), names, "refused Remove Fit leaves the foreign reserved modifier intact")
        if change != "removed" and bpy.ops.efit.preview_cancel.poll():
            if change == "same-name replacement" and reserved_name in test_cloth.modifiers:
                test_cloth.modifiers[reserved_name].name = "Foreign Laplacian"
            effect.name = reserved_name
            _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"{change}: restoring the original name lets Cancel retry")
            _assert_true(np.array_equal(_base_coordinates(test_cloth), original), f"{change}: retry restores original coordinates")
            expected = ["Foreign Laplacian"] if change == "same-name replacement" else []
            _assert_equal(list(test_cloth.modifiers.keys()), expected, f"{change}: retry removes only the original owned smoothing")
        return reserved_name
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_no_cleanup_smoothing_collision(name):
    test_cloth = make_icosphere("ECF_NoCleanupSmoothing", radius=1.175)
    original = _base_coordinates(test_cloth)
    modifier = test_cloth.modifiers.new(name, "CORRECTIVE_SMOOTH")
    modifier.iterations = 9
    try:
        p.clothing_obj = test_cloth
        p.cleanup = False
        p.smooth_iterations = 3
        p.post_laplacian = False
        active, selected = bpy.context.active_object, tuple(bpy.context.selected_objects)
        try:
            result = bpy.ops.efit.fit()
        except RuntimeError as exc:
            result = {"CANCELLED"} if name in str(exc) and "Replace Previous" in str(exc) else str(exc)
        _assert_equal(result, {"CANCELLED"}, f"{name}: a no-cleanup collision names the modifier and the recovery setting")
        _assert_true(not bpy.ops.efit.preview_apply.poll(), f"{name}: no Preview is published")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), original), f"{name}: refusal does not change coordinates")
        _assert_equal([(mod.name, mod.iterations) for mod in test_cloth.modifiers], [(name, 9)], f"{name}: refusal does not retune or remove smoothing")
        _assert_true(active == bpy.context.active_object and selected == tuple(bpy.context.selected_objects), f"{name}: selection is unchanged")
        if result == {"CANCELLED"} and not bpy.ops.efit.preview_apply.poll():
            p.cleanup = True
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"{name}: Replace Previous lets Preview start")
            _assert_equal([mod.type for mod in test_cloth.modifiers], ["CORRECTIVE_SMOOTH"], f"{name}: cleanup leaves only the new owned effect")
            _assert_true(name not in test_cloth.modifiers, f"{name}: cleanup removes the previous effect")
            _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"{name}: Preview can cancel after cleanup")
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_apply_with_changed_uv_loops(in_edit_mode):
    import bmesh

    test_cloth = make_icosphere("ECF_ChangedUVLoops", radius=1.175)
    mesh = test_cloth.data
    mesh.uv_layers.new(name="ECF_UVLoops")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        face = next(iter(bm.faces))
        face_vertices = [vertex.index for vertex in face.verts]
        bm.faces.remove(face)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    saved_count = len(mesh.loops)
    try:
        p.preserve_uvs = True
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, "changed UV loops: Preview starts")
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.faces.new([bm.verts[index] for index in face_vertices])
        bmesh.update_edit_mesh(mesh)
        if not in_edit_mode:
            bpy.ops.object.mode_set(mode="OBJECT")

        def snapshot():
            if not mesh.is_editmode:
                layer = mesh.uv_layers["ECF_UVLoops"]
                return _base_coordinates(test_cloth).tolist(), [tuple(item.uv) for item in layer.data]
            edit = bmesh.from_edit_mesh(mesh)
            layer = edit.loops.layers.uv["ECF_UVLoops"]
            return [list(vertex.co) for vertex in edit.verts], [tuple(loop[layer].uv) for face in edit.faces for loop in face.loops]

        mode = test_cloth.mode
        before = snapshot()
        _assert_equal(len(before[1]), saved_count + 3, f"{mode}: filling one triangle changed only the UV loop count")
        names = list(test_cloth.modifiers.keys())
        selection = (bpy.context.active_object, tuple(bpy.context.selected_objects))
        from unittest.mock import Mock

        mode_set = Mock(wraps=bpy.ops.object.mode_set)
        modifier_apply = Mock(wraps=bpy.ops.object.modifier_apply)
        object_ops = SimpleNamespace(mode_set=mode_set, modifier_apply=modifier_apply, select_all=bpy.ops.object.select_all)
        with patch.object(bpy.ops, "object", object_ops):
            try:
                result = bpy.ops.efit.preview_apply()
            except RuntimeError as exc:
                result = str(exc)
        _assert_equal(result, {"CANCELLED"}, f"{mode}: Apply refuses the incompatible saved UV buffer")
        _assert_true(not mode_set.called and not modifier_apply.called, f"{mode}: UV validation runs before switching mode or staging a bake")
        _assert_equal(test_cloth.mode, mode, f"{mode}: UV refusal leaves mode unchanged")
        _assert_equal((bpy.context.active_object, tuple(bpy.context.selected_objects)), selection, f"{mode}: UV refusal leaves selection unchanged")
        _assert_true(snapshot() == before, f"{mode}: UV refusal leaves coordinates and current UVs exact")
        _assert_equal(list(test_cloth.modifiers.keys()), names, f"{mode}: UV refusal preserves both modifiers")
        _assert_true(bpy.ops.efit.preview_apply.poll(), f"{mode}: UV refusal leaves Preview open")
    finally:
        if test_cloth.mode == "EDIT":
            bpy.ops.object.mode_set(mode="OBJECT")
        _remove_smoothing_test_clothing(test_cloth)


if _programmatic:
    print("\n=== Linked clothing cannot overwrite another scene's saved fit ===")
    check_linked_saved_fit()

    print("\n=== Failed smoothing bakes leave Preview open and intact ===")
    for bake_failure in ("cancelled second bake", "missing second modifier", "failed UV commit"):
        _check_atomic_smoothing_apply(bake_failure)

    print("\n=== Preview smoothing touches only the effects it owns ===")
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        applied_names = _check_smoothing_toggle_and_finish("Apply")
        cancelled_names = _check_smoothing_toggle_and_finish("Cancel")
        _assert_true(applied_names.isdisjoint(cancelled_names), "separate previews use isolated smoothing names")
        _check_remove_from_linked_preview()
        for outside_change in ("renamed", "removed", "same-name replacement"):
            last_reserved_name = _check_smoothing_conflict(outside_change)
        for collision_name in dict.fromkeys(("EFit_Smooth", last_reserved_name)):
            _check_no_cleanup_smoothing_collision(collision_name)
        for edit_mode in (False, True):
            _check_apply_with_changed_uv_loops(edit_mode)

print(f"\n=== FIT PIPELINE SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
sys.exit(0 if _failed == 0 else 1)
