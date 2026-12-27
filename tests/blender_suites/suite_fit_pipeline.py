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


import bmesh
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


def _check_excluded_fit_input(obj):
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    collection = bpy.data.collections.new("ECF_ExcludedFitInput")
    scene.collection.children.link(collection)
    collection.objects.link(obj)
    scene.collection.objects.unlink(obj)
    try:
        layer.layer_collection.children[collection.name].exclude = True
        layer.update()
        before = tuple(vertex.co[:] for vertex in p.clothing_obj.data.vertices)
        active = layer.objects.active
        selected = {item.name for item in bpy.context.selected_objects}
        message = ""
        try:
            bpy.ops.efit.fit()
        except RuntimeError as exc:
            message = str(exc).strip().partition("\n")[0]
        label = f"excluded {obj.name}"
        _assert_true(f"'{obj.name}' is not in the active View Layer" in message, f"{label}: Fit identifies the excluded input ({message})")
        _assert_true(not bpy.ops.efit.preview_cancel.poll(), f"{label}: Fit does not publish a Preview")
        _assert_true(tuple(vertex.co[:] for vertex in p.clothing_obj.data.vertices) == before, f"{label}: Fit leaves clothing coordinates intact")
        _assert_equal(layer.objects.active, active, f"{label}: Fit leaves the active object unchanged")
        _assert_equal({item.name for item in bpy.context.selected_objects}, selected, f"{label}: Fit leaves selection unchanged")
    finally:
        scene.collection.objects.link(obj)
        bpy.data.collections.remove(collection)
        layer.update()
        if bpy.ops.efit.preview_cancel.poll():
            bpy.ops.efit.preview_cancel()


def _assert_fit_setup_controls(available, stage):
    for name in ("reset_defaults", "offset_group_add", "proximity_group_add", "exclusive_group_add"):
        operator = getattr(bpy.ops.efit, name)
        _assert_equal(operator.poll(), available, f"{name} availability {stage}")


before_fit = np.array([vertex.co[:] for vertex in p.clothing_obj.data.vertices])
_win, _area, _region = get_view3d_context()
with bpy.context.temp_override(window=_win, area=_area, region=_region):
    if _programmatic:
        for fit_input in (p.clothing_obj, p.body_obj):
            _check_excluded_fit_input(fit_input)
        _assert_fit_setup_controls(True, "before Fit")
    result = bpy.ops.efit.fit()
    if _programmatic:
        _assert_fit_setup_controls(False, "during Preview")
_assert_equal(result, {"FINISHED"}, "efit.fit returned FINISHED")
_assert_true(bpy.ops.efit.preview_cancel.poll(), "preview can be cancelled after fit")
current = fit_session.current(bpy.context)
if current is None:
    _assert_true(False, "Fit publishes a Preview for the operating scene")
    sys.exit(1)
_, live = current
prepared = live.prepared
_assert_true(np.isfinite(prepared.originals).all(), "original coordinates are finite")
_assert_true(np.isfinite(prepared.displacements).all(), "fitted displacements are finite")
distances = prepared.body_distances
_assert_true(
    distances is not None and distances.shape == (len(prepared.fitted_indices),) and np.isfinite(distances).all(),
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

print("\n=== STEP 5: Check fitted vertices against the body surface ===")
from mathutils.bvhtree import BVHTree
import mathutils


def _check_clipping():
    body = bpy.data.objects[BODY_NAME_LOCAL]
    indices = prepared.fitted_indices
    normals = prepared.body_normals
    if not _assert_true(len(indices) > 0, "Fit publishes fitted vertices"):
        return
    _assert_true(
        normals is not None and normals.shape == (len(indices), 3) and np.isfinite(normals).all() and np.all(np.linalg.norm(normals, axis=1) >= 1e-6),
        "Every fitted vertex has a usable body normal",
    )
    if _programmatic:
        # Full Fit on an ungrouped fixture must cover every original row once.
        expected = range(len(before_fit))
        _assert_true(sorted(indices) == list(expected), "Fitted rows cover exactly the original clothing vertices")
        # The generated icosphere is convex and centered on the origin. A point
        # is inside only if it lies behind every outward face plane. Use the
        # actual facets, not the circumscribed sphere or the fit's normals.
        centers = np.array([face.center[:] for face in body.data.polygons])
        planes = np.array([face.normal[:] for face in body.data.polygons])
        offsets = np.einsum("ij,ij->i", planes, centers)

        def inside(point):
            return np.all(planes @ point < offsets)

        # Both probes are closer than the former 0.001 ray-origin nudge.
        shallow = planes[0] * 0.00025
        _assert_true(inside(np.zeros(3)) and inside(centers[0] - shallow), "Body center and shallow penetration count as inside")
        _assert_true(not inside(centers[0] + shallow) and not inside(2 * centers[0]), "Near and far exterior points stay outside")
        # The concentric clothing starts 0.1 units out and only partially wraps.
        limit = 0.0
    else:
        expected = indices
        # A loaded body may be concave. Use the side of the closest surface,
        # not a hit on a distant fold along a ray from outside.
        bvh = BVHTree.FromPolygons([v.co.copy() for v in body.data.vertices], [tuple(f.vertices) for f in body.data.polygons])

        def inside(point):
            location, normal, _, _ = bvh.find_nearest(point)
            return (point - location).dot(normal) < 0

        limit = 0.10

    evaluated = cloth.evaluated_get(bpy.context.evaluated_depsgraph_get())
    for stage, obj in (("Raw fit", cloth), ("Evaluated Preview", evaluated)):
        mesh = obj.data
        to_body = body.matrix_world.inverted() @ obj.matrix_world
        clipping = checked = 0
        for vi in expected:
            point = to_body @ mesh.vertices[vi].co
            if np.isfinite(point).all():
                clipping += int(inside(point))
                checked += 1
        _assert_true(checked == len(expected) and checked > 0, f"{stage}: checked every fitted vertex ({checked}/{len(expected)})")
        if checked:
            fraction = clipping / checked
            _assert_true(fraction <= limit, f"{stage}: clipping at fitted vertices: {clipping}/{checked} ({fraction:.1%}) <= {limit:.1%}")
        if _programmatic:
            # A chord can enter the body even when both endpoints are outside.
            _assert_true(bool(mesh.edges) and bool(mesh.polygons), f"{stage}: clothing has edges and faces to sample")
            vertices = mesh.vertices
            midpoints = ((vertices[a].co + vertices[b].co) * 0.5 for a, b in (edge.vertices for edge in mesh.edges))
            for label, points in (("edge midpoints", midpoints), ("face centers", (face.center for face in mesh.polygons))):
                invalid = sum(not np.isfinite(q).all() or inside(q) for q in (to_body @ point for point in points))
                _assert_equal(invalid, 0, f"{stage}: every {label} sample is finite and outside the body")


_check_clipping()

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
    if _programmatic:
        _assert_fit_setup_controls(True, "after Apply")
_assert_true(result == {"FINISHED"}, "preview_apply returned FINISHED")
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closes after apply")

_assert_true(np.array_equal(_evaluated_coordinates(cloth), before_apply), "Apply preserves the evaluated preview coordinates")

print("\n=== Failed preview start preserves the applied fit ===")
from unittest.mock import patch


def _fit_row_markers(mesh):
    return {layer.name for layer in mesh.attributes if layer.name.startswith(".efit_rows_")}


before_retry = np.array([vertex.co[:] for vertex in cloth.data.vertices])
markers_before_retry = _fit_row_markers(cloth.data)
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
_assert_equal(_fit_row_markers(cloth.data), markers_before_retry, "failed Fit keeps the applied fit's markers and removes staged markers")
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
        fit_mesh.name = "Saved fit renamed after Apply"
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
if _programmatic:
    kept = cloth.modifiers.get(modifier_name)
    _assert_true(kept is not None and kept.iterations == 7, "Remove Fit preserves existing smoothing after reopening the file")


def _check_invalid_exclusive_groups():
    original = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    for name in (None, "ECF_MissingFitGroup"):
        label = "missing group" if name else "no groups"
        p.exclusive_groups.clear()
        if name:
            p.exclusive_groups.add().group_name = name
        with bpy.context.temp_override(window=_win, area=_area, region=_region):
            _assert_true(not bpy.ops.efit.fit.poll(), f"exclusive {label}: Fit is unavailable")
            try:
                result = bpy.ops.efit.fit()
            except RuntimeError as exc:
                _assert_true("Advanced Settings" not in str(exc), f"exclusive {label}: do not send users to the wrong section")
                result = {"CANCELLED"} if "Groups to Fit" in str(exc) else str(exc)
            _assert_equal(result, {"CANCELLED"}, f"exclusive {label}: Fit refuses and names the missing configuration")
            _assert_true(np.array_equal(np.array([v.co[:] for v in cloth.data.vertices]), original), f"exclusive {label}: geometry is unchanged")
            _assert_true(not bpy.ops.efit.preview_cancel.poll(), f"exclusive {label}: no Preview starts")
        p.exclusive_groups.clear()


print("\n=== STEP 8: Exclusive fitting keeps unselected vertices fixed ===")
p.fit_mode = "EXCLUSIVE"
p.exclusive_groups.clear()
if _programmatic:
    _check_invalid_exclusive_groups()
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
    _assert_true(bpy.ops.efit.fit.poll(), "exclusive Fit becomes available with one valid group")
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

from contextlib import ExitStack
from types import SimpleNamespace
from elastic_fit import deps, preview, saved_fit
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
    previous_backend = deps.follow_backend()
    mesh = bpy.data.meshes.new("ECF_FollowPrecision")
    mesh.from_pydata(original.tolist(), [], [])
    precision_cloth = bpy.data.objects.new("ECF_FollowPrecision", mesh)
    bpy.context.collection.objects.link(precision_cloth)
    try:
        precision_cloth.vertex_groups.new(name="A").add([0, 1], 1.0, "REPLACE")
        deps.set_follow_backend(batch_tree)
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
            props = bpy.context.scene.efit_props
            for field, value in vars(settings).items():
                if field != "offset_groups":
                    setattr(props, field, value)
            props.offset_groups.clear()
            for group in groups:
                entry = props.offset_groups.add()
                entry.group_name = group.group_name
                entry.influence = group.influence
            with saved_fit.stage_preview(precision_cloth, prepared.originals) as layout:
                fit_session._publish(bpy.context, precision_cloth, prepared, layout=layout, strategy=fit_session.Classic(""))
            preview._efit_preview_update(bpy.context)
            error = fit_session.current(bpy.context)[1].status(precision_cloth).error
            _assert_true(not error, f"{label}: preview completes without error ({error})")
            observed = np.array([vertex.co[:] for vertex in mesh.vertices])
            _assert_true(
                np.allclose(observed[2], [epsilon, 0.0, 0.0], rtol=2e-7, atol=0.0),
                f"{label}: preview follow retains its small displacement (preserved {observed[2].tolist()})",
            )
            expected_x = 32.0 + 2.0**-18 if group_offsets else 32.0
            _assert_true(
                np.array_equal(observed[:2, 0], [expected_x, expected_x]), f"{label}: fitted preview coordinates retain the group-offset mesh boundary"
            )
            fit_session.cancel(bpy.context)
    finally:
        fit_session.retire()
        deps.set_follow_backend(previous_backend)
        bpy.data.objects.remove(precision_cloth, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def _check_preserved_proxy_boundary():
    from elastic_fit.pipeline import _preserved_proxy_mask

    originals = [mathutils.Vector((-2, 0, 0)), mathutils.Vector((2, 0, 0))]
    positions = [mathutils.Vector((x, y, z)) for x in range(-4, 5) for y in (-2, 0, 2) for z in (-2, 0, 2)]
    for fitted, preserved, sign in ((0, 1, 1), (1, 0, -1)):
        pinned = _preserved_proxy_mask(positions, originals, [fitted], [preserved])
        expected = [sign * position.x > 0 for position in positions]
        _assert_equal(pinned.tolist(), expected, f"preserved proxy vertices stop at the midpoint in direction {sign:+}")


def _check_preserve_follow_backend_switch():
    class TwoPointBatchTree:
        def __init__(self, fitted_points):
            np.testing.assert_array_equal(fitted_points, [[0, 0, 0], [4, 0, 0]])

        def query(self, preserved_points, k):
            np.testing.assert_array_equal(preserved_points, [[1, 0, 0]])
            distances = np.array([[1.0, 3.0]], dtype=np.float32)
            rows = np.array([[0, 1]], dtype=np.int32)
            if k == 1:
                return distances[:, 0], rows[:, 0]
            return distances, rows

    batch_tree = deps.follow_backend() or TwoPointBatchTree
    preserved_x = 1.0 + 2.0**-25
    prepared = PreparedFit(
        np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [preserved_x, 0.0, 0.0]]),
        np.array([[0.0, 0.0, 4.0], [0.0, 0.0, 8.0]]),
        [0, 1],
        np.empty((0, 2), dtype=np.int32),
        np.zeros((2, 3)),
        preserved_indices=[2],
    )
    settings = SimpleNamespace(offset=0.0, fit_amount=1.0, disp_smooth_passes=0, follow_strength=1.0, follow_neighbors=2)
    for label, factory in (("mathutils", None), ("switch to batch", batch_tree), ("switch back to mathutils", None)):
        expected_x = preserved_x if factory is None else 1.0
        for count, amount, strength, expected_z in ((2, 1.0, 1.0, 5.0), (2, 0.5, 0.5, 1.25), (1, 1.0, 1.0, 4.0), (2, 1.0, 1.0, 5.0)):
            settings.follow_neighbors, settings.fit_amount, settings.follow_strength = count, amount, strength
            coordinates = prepared.evaluate(settings, batch_tree=factory)
            _assert_true(
                coordinates[2, 0] == expected_x and np.isclose(coordinates[2, 2], expected_z, rtol=0.0, atol=1e-6),
                f"{label}: {count} neighbors at amount {amount} and strength {strength} give ({expected_x}, 0, {expected_z}), got {coordinates[2].tolist()}",
            )


print("\n=== Native preserve-follow contracts ===")
_check_preserved_proxy_boundary()
_check_native_preserve_follow("mathutils", None)
_check_preserve_follow_backend_switch()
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

    object_ops = SimpleNamespace(
        modifier_apply=fail_second_bake,
        modifier_copy_to_selected=bpy.ops.object.modifier_copy_to_selected,
        mode_set=bpy.ops.object.mode_set,
        select_all=bpy.ops.object.select_all,
    )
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
            foreign = applied_cloth.modifiers.get("EFit_Smooth")
            _assert_true(foreign is not None and foreign.iterations == 9, "Remove Fit preserves the unrelated smoothing modifier and its settings")
        live = fit_session.current(bpy.context)
        _assert_true(live is not None and live[0] == other, "unrelated Remove Fit leaves the active Preview bound")
    finally:
        _remove_smoothing_test_clothing(other)


def _assert_smoothing_conflict(test_cloth, change, reserved_name):
    before = _base_coordinates(test_cloth)
    modifiers = [(modifier.name, modifier.type, modifier.iterations) for modifier in test_cloth.modifiers]
    p.smooth_iterations = 11
    p.fit_amount = 0.29 if p.fit_amount > 0.5 else 0.84
    error = fit_session.current(bpy.context)[1].status(test_cloth).error
    _assert_true(reserved_name in error, f"{change}: live updates report the modifier to recover")
    _assert_true("before Fit" in error, f"{change}: recovery directs Undo back to before Fit")
    _assert_true(np.array_equal(_base_coordinates(test_cloth), before), f"{change}: live shape changes stop before writes")
    _assert_equal(
        [(modifier.name, modifier.type, modifier.iterations) for modifier in test_cloth.modifiers],
        modifiers,
        f"{change}: live sync validates the second effect before retuning the first",
    )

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


def _check_modifier_blockers(reserved_name):
    test_cloth = make_icosphere("ECF_ModifierBlockers", radius=1.175)
    try:
        modifiers = test_cloth.modifiers
        modifiers.new("EFit_Rig", "ARMATURE")
        modifiers.new("EFit_Laplacian", "LAPLACIANSMOOTH")
        keep = list(modifiers.keys())
        blockers = ("EFit_Belt", "EFit_Preview_Smooth_custom", reserved_name)
        for name in blockers:
            modifiers.new(name, "CORRECTIVE_SMOOTH").iterations = 9
        modifiers.new("EFit_Smooth", "BEVEL")
        original = _base_coordinates(test_cloth)
        try:
            result = _start_smoothing_preview(test_cloth)
        except RuntimeError as exc:
            result = {"CANCELLED"} if all(name in str(exc) for name in (*blockers, "EFit_Smooth")) else str(exc)
        _assert_equal(result, {"CANCELLED"}, "Fit names unrelated, malformed and wrong-type modifiers even with Replace Previous on")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), original), "blocked Fit does not move the mesh")
        _assert_equal(list(modifiers.keys()), [*keep, *blockers, "EFit_Smooth"], "blocked Fit leaves the whole stack intact")
        _assert_equal(bpy.ops.efit.clear_blockers(), {"FINISHED"}, "Clear Blockers removes unrelated modifiers on request")
        _assert_equal(list(modifiers.keys()), keep, "Clear Blockers keeps the armature and recognized smoothing")
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "Fit starts with only the armature and previous smoothing")
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "Cancel removes only the new Preview smoothing")
        _assert_equal(list(modifiers.keys()), ["EFit_Rig"], "Replace Previous removes the legacy smoothing but keeps the armature")
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_no_cleanup_smoothing_collision(name, kind):
    test_cloth = make_icosphere("ECF_NoCleanupSmoothing", radius=1.175)
    original = _base_coordinates(test_cloth)
    modifier = test_cloth.modifiers.new(name, kind)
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


def _reverse_mesh_rows(element, *, leave_edit_mode=False):
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type=element)
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.sort_elements(type="REVERSE", elements={element})
    if not leave_edit_mode:
        bpy.ops.object.mode_set(mode="OBJECT")


def _check_preview_row_refusal(element):
    test_cloth = make_icosphere("ECF_ReorderedPreview", radius=1.15)
    original = _base_coordinates(test_cloth)
    mesh = test_cloth.data
    p.preserve_uvs = element == "FACE"
    if p.preserve_uvs:
        uv = mesh.uv_layers.new(name="ECF_OrderedUVs")
        uv.data.foreach_set("uv", np.arange(len(uv.data) * 2, dtype=np.float32) / 512)

    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, f"{element}: Fit starts before reordering")
        _reverse_mesh_rows(element)
        before = _base_coordinates(test_cloth)
        names = tuple(test_cloth.modifiers.keys())
        uv_before = saved_uvs = None
        if element == "FACE":
            saved_uvs = mesh.uv_layers["ECF_OrderedUVs"]
            uv_before = [tuple(item.uv) for item in saved_uvs.data]
        if element == "VERT":
            p.fit_amount = 0.25 if p.fit_amount > 0.5 else 0.75
            error = fit_session.current(bpy.context)[1].status(test_cloth).error
            _assert_true("vertex order no longer matches" in error, "vertex reorder: live update reports the conflict")
            _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "vertex reorder: live controls leave coordinates exact")
            _assert_equal(bpy.ops.efit.preview_cancel(), {"CANCELLED"}, "vertex reorder: Cancel refuses the wrong row order")
        _assert_equal(bpy.ops.efit.preview_apply(), {"CANCELLED"}, f"{element}: Apply refuses the wrong row order")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), f"{element}: refusal leaves coordinates unchanged")
        _assert_equal(tuple(test_cloth.modifiers.keys()), names, f"{element}: refusal leaves modifiers intact")
        if saved_uvs is not None:
            _assert_equal([tuple(item.uv) for item in saved_uvs.data], uv_before, "corner refusal leaves reordered UVs unchanged")
        _reverse_mesh_rows(element, leave_edit_mode=element == "VERT")
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"{element}: restoring the order makes Cancel safe again")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), original), f"{element}: Cancel restores exact original coordinates")
    finally:
        if test_cloth.mode == "EDIT":
            bpy.ops.object.mode_set(mode="OBJECT")
        _remove_smoothing_test_clothing(test_cloth)


def _check_live_rewired_edge():
    test_cloth = make_icosphere("ECF_RewiredPreview", radius=1.13)
    mesh = test_cloth.data
    count = len(mesh.vertices)
    with ExitStack() as resources:
        edit = bmesh.new()
        resources.callback(edit.free)
        edit.from_mesh(mesh)
        points = [edit.verts.new(position) for position in ((1.5, 0, 0), (0, 2, 0), (0, 0, 2.5))]
        edit.edges.new(points[:2])
        edit.to_mesh(mesh)
    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, "rewired edge: Fit starts")
        edge = next(edge for edge in mesh.edges if min(edge.vertices) >= count)
        before_endpoints = tuple(edge.vertices)
        edge.vertices = (count, count + 2)
        mesh.update()
        before = _base_coordinates(test_cloth)
        p.fit_amount = 0.25 if p.fit_amount > 0.5 else 0.75
        error = fit_session.current(bpy.context)[1].status(test_cloth).error
        _assert_true("topology changed" in error, "rewired edge: live update rejects changed adjacency")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "rewired edge: live update leaves the mesh untouched")
        edge.vertices = before_endpoints
        mesh.update()
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "rewired edge: original adjacency permits Cancel")
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_legacy_remove_refusal():
    test_cloth = make_icosphere("ECF_UntrackedSavedFit", radius=1.19)
    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, "legacy fixture: Fit starts")
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "legacy fixture: Fit is applied")
        mesh = test_cloth.data
        for name in _fit_row_markers(mesh):
            mesh.attributes.remove(mesh.attributes[name])
        test_cloth["_efit_saved_fit_key"] = mesh["_efit_saved_fit_key"] = "0" * 32
        before = _base_coordinates(test_cloth)
        metadata = tuple(test_cloth["_efit_originals"])
        try:
            outcome = bpy.ops.efit.remove()
        except RuntimeError as exc:
            outcome = str(exc)
        _assert_true("older Saved fit has no vertex identities" in outcome, "legacy Remove Fit explains safe refusal")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "legacy Remove Fit leaves geometry unchanged")
        _assert_equal(tuple(test_cloth["_efit_originals"]), metadata, "legacy Remove Fit retains the saved coordinates")
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _reverse_loose_vertices(mesh):
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="VERT")
    bpy.ops.mesh.select_all(action="DESELECT")
    edit = bmesh.from_edit_mesh(mesh)
    for vertex in edit.verts:
        if not vertex.link_edges:
            vertex.select_set(True)
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    bpy.ops.mesh.sort_elements(type="REVERSE", elements={"VERT"})
    bpy.ops.object.mode_set(mode="OBJECT")


def _check_saved_fit_loose_order():
    test_cloth = make_icosphere("ECF_ReorderedSavedFit", radius=1.2)
    mesh = test_cloth.data
    edit = bmesh.new()
    try:
        edit.from_mesh(mesh)
        edit.verts.new((1.5, 0, 0))
        edit.verts.new((0, 2.0, 0))
        edit.to_mesh(mesh)
    finally:
        edit.free()
    original = _base_coordinates(test_cloth)
    try:
        _assert_equal(_start_smoothing_preview(test_cloth), {"FINISHED"}, "loose rows: Fit starts")
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "loose rows: Fit is applied")
        signature = saved_fit._topology(mesh)
        fitted = _base_coordinates(test_cloth)
        _reverse_loose_vertices(mesh)
        _assert_equal(saved_fit._topology(mesh), signature, "loose rows: reversing isolated points does not change the topology digest")
        before = _base_coordinates(test_cloth)
        _assert_true(np.array_equal(before[-2:], fitted[-2:][::-1]), "loose rows: Blender swaps the two isolated points")
        try:
            outcome = bpy.ops.efit.remove()
        except RuntimeError as exc:
            outcome = str(exc)
        _assert_true("vertex order no longer matches" in outcome, "loose rows: Remove Fit rejects order despite matching topology")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), before), "loose rows: refusal leaves all coordinates intact")
        _reverse_loose_vertices(mesh)
        _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "loose rows: restoring the order permits Remove Fit")
        _assert_true(np.array_equal(_base_coordinates(test_cloth), original), "loose rows: Remove Fit restores exact coordinates")
    finally:
        _remove_smoothing_test_clothing(test_cloth)


def _check_proxy_at_resolution_boundary():
    from elastic_fit.pipeline import _prepare_clothing_proxy

    for difference in (-1, 0, 1):
        proxy = make_icosphere("ECF_ResolutionBoundary", subdivisions=6)
        mesh = proxy.data
        triangles = len(mesh.polygons)
        vertices = len(mesh.vertices)
        target = triangles + difference
        label = f"proxy target {target} vs source {triangles}"
        try:
            try:
                actual, _ = _prepare_clothing_proxy(bpy.context, proxy, proxy.name, SimpleNamespace(proxy_triangles=target))
            except RuntimeError as exc:
                _assert_true(False, f"{label}: build succeeds ({exc})")
                continue
            if difference <= 0:
                _assert_equal((actual, len(proxy.data.vertices)), (triangles, vertices), f"{label}: keep source resolution")
            else:
                _assert_true(actual > triangles and len(proxy.data.vertices) > vertices, f"{label}: increase resolution")
        finally:
            bpy.data.objects.remove(proxy, do_unlink=True)
            bpy.data.meshes.remove(mesh)


def _check_refit_after_apply():
    garment = make_icosphere("ECF_RefitAfterApply", radius=1.25)
    mesh = garment.data
    duplicate = None
    original = _base_coordinates(garment)
    p.clothing_obj = garment
    p.fit_amount = 0.5
    p.offset = 0.0
    p.offset_groups.clear()
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.use_proximity_falloff = False
    p.proxy_triangles = 10000
    try:
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "re-fit: first Fit starts")
        half = _base_coordinates(garment)
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            p.fit_amount = 0
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        _assert_equal(bpy.ops.efit.preview_apply(), {"CANCELLED"}, "Classic: Apply refuses the old shape after an Edit Mode adjustment")
        _assert_true(np.array_equal(_base_coordinates(garment), half), "Classic: refusal keeps the last valid coordinates")
        p.fit_amount = 0.25
        _assert_true(np.allclose(_base_coordinates(garment), (original + half) / 2, rtol=0, atol=2e-6), "Classic: a valid adjustment recovers the live shape")
        p.fit_amount = 0.5
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "re-fit: first Fit applies")
        applied = _base_coordinates(garment)
        previous_markers = _fit_row_markers(mesh)
        _assert_true(np.max(np.linalg.norm(applied - original, axis=1)) > 0.05, "re-fit: first Apply changes the original shape")
        _assert_true(bool(previous_markers), "re-fit: Apply retains vertex identities for Remove Fit")

        duplicate = garment.copy()
        duplicate.data = duplicate.data.copy()
        bpy.context.collection.objects.link(duplicate)
        mesh.use_fake_user = True
        _assert_true(not saved_fit.can_restore(duplicate), "re-fit: the copy cannot restore the original mesh's Saved fit")
        duplicate["other_mesh_reference"] = mesh
        _assert_true(bool(fit_session.clothing_edit_error(garment)), "re-fit: unrelated mesh references still block edits")
        del duplicate["other_mesh_reference"]

        p.fit_amount = 0.0
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "re-fit: second Fit starts")
        _assert_true(previous_markers < _fit_row_markers(mesh), "re-fit: Preview keeps the previous vertex identities alongside its own")
        _assert_true(np.array_equal(_base_coordinates(garment), applied), "re-fit: zero influence keeps the applied shape")
        p.fit_amount = 1.0
        _assert_true(np.max(np.linalg.norm(_base_coordinates(garment) - applied, axis=1)) > 0.05, "re-fit: live controls still change the applied shape")
        _assert_true(np.array_equal(_base_coordinates(duplicate), applied), "re-fit: the independent copy keeps its applied shape")
        _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "re-fit: second Preview cancels")
        _assert_true(np.array_equal(_base_coordinates(garment), applied), "re-fit: Cancel restores the applied shape, not the original garment")
        _assert_equal(_fit_row_markers(mesh), previous_markers, "re-fit: Cancel removes only the new Preview markers")
        _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "re-fit: Cancel retains the earlier Remove Fit action")
        _assert_true(np.array_equal(_base_coordinates(garment), original), "re-fit: Remove Fit still reaches the untouched garment")
        _assert_true(np.array_equal(_base_coordinates(duplicate), applied), "re-fit: Remove Fit does not move the independent copy")
        _assert_equal(_fit_row_markers(mesh), set(), "re-fit: Remove Fit releases the last recovery markers")
    finally:
        if bpy.ops.efit.preview_cancel.poll():
            bpy.ops.efit.preview_cancel()
        if duplicate is not None:
            copied_mesh = duplicate.data
            bpy.data.objects.remove(duplicate, do_unlink=True)
            if copied_mesh != mesh:
                bpy.data.meshes.remove(copied_mesh)
        p.clothing_obj = cloth
        bpy.data.objects.remove(garment, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def _check_late_apply_rollback(failure, recovery):
    garment = make_icosphere("ECF_LateApply", radius=1.25, subdivisions=1)
    mesh = garment.data
    mesh.vertices[0].co *= 1.35
    uv = mesh.uv_layers.new(name="ECF_LateApplyUV")
    original_uvs = np.linspace(0, 1, 2 * len(uv.data), dtype=np.float32)
    uv.data.foreach_set("uv", original_uvs)
    original = _base_coordinates(garment)
    p.clothing_obj = garment
    p.preserve_uvs = True
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.fit_amount = 0.5
    label = f"{failure} then {recovery}"

    def uvs():
        values = np.empty_like(original_uvs)
        mesh.uv_layers["ECF_LateApplyUV"].data.foreach_get("uv", values)
        return values

    def stack():
        return [
            (m.name, m.type, m.iterations, m.show_viewport, m.show_render,
             m.use_only_smooth if m.type == "CORRECTIVE_SMOOTH" else m.lambda_factor)
            for m in garment.modifiers
        ]

    try:
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"{label}: initial Fit starts")
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, f"{label}: initial Fit applies")
        applied = _base_coordinates(garment)
        previous_key = mesh["_efit_saved_fit_key"]
        previous_rows = _fit_row_markers(mesh)
        p.fit_amount = 0.8
        _assert_equal(_start_smoothing_preview(garment), {"FINISHED"}, f"{label}: refit starts")
        _, session = fit_session.current(bpy.context)
        record = saved_fit.preview_record(garment)
        pending_key = record["_efit_saved_fit_key"]
        expected_rows = _fit_row_markers(mesh)
        _assert_true(previous_rows < expected_rows, f"{label}: previous and Preview rows coexist")
        corrective, laplacian = garment.modifiers
        corrective.use_only_smooth = True
        corrective.show_render = False
        foreign = garment.modifiers.new("ECF_Foreign", "CORRECTIVE_SMOOTH")
        foreign.show_viewport = False
        garment.modifiers.move(2, 1)
        garment.modifiers.active = laplacian
        unchanged = {m.name: m.as_pointer() for m in (foreign, laplacian)}
        expected_stack = stack()
        before = _base_coordinates(garment)
        evaluated = _evaluated_coordinates(garment)
        modified_uvs = 1 - original_uvs
        mesh.uv_layers["ECF_LateApplyUV"].data.foreach_set("uv", modified_uvs)
        objects_and_meshes = (set(bpy.data.objects.keys()), set(bpy.data.meshes.keys()))
        injected = []

        def fail():
            injected.append(True)
            raise RuntimeError("injected late Apply failure")

        def check_promotion():
            _assert_true(
                saved_fit.preview_record(garment) is None and mesh["_efit_saved_fit_key"] == pending_key
                and np.array_equal(np.asarray(garment["_efit_originals"]), applied.ravel()),
                f"{label}: the new Saved fit was actually promoted",
            )
            _assert_equal(len(_fit_row_markers(mesh)), 1, f"{label}: previous and Preview corner markers were actually removed")

        real_remove_rows = saved_fit._remove_rows
        real_promote = saved_fit.PreviewLayout.finish_apply
        real_remove_modifier = fit_session._remove_smoothing_modifier

        def fail_after_rows(target, key, domain, rollback=None):
            real_remove_rows(target, key, domain, rollback)
            if target == mesh and key == pending_key and domain == "CORNER":
                _assert_true(not previous_rows.intersection(_fit_row_markers(mesh)), f"{label}: previous rows were already removed")
                _assert_equal(len(_fit_row_markers(mesh)), 1, f"{label}: Preview corner rows were actually removed")
                fail()

        def fail_after_promotion(layout, target, originals, **kwargs):
            real_promote(layout, target, originals, **kwargs)
            check_promotion()
            fail()

        def fail_after_remove(target, modifier):
            name = modifier.name
            real_remove_modifier(target, modifier)
            check_promotion()
            _assert_equal(list(garment.modifiers.keys()), [name for name, *_ in expected_stack[1:]], f"{label}: first live modifier was actually removed")
            _assert_true(name not in garment.modifiers and not np.array_equal(_base_coordinates(garment), before),
                         f"{label}: modifier removal follows a real write to live coordinates")
            _assert_true(np.array_equal(uvs(), original_uvs), f"{label}: modifier removal follows a real write to live UVs")
            fail()

        fault = {
            "marker removal": patch.object(saved_fit, "_remove_rows", fail_after_rows),
            "promotion": patch.object(saved_fit.PreviewLayout, "finish_apply", fail_after_promotion),
            "first modifier removal": patch.object(fit_session, "_remove_smoothing_modifier", fail_after_remove),
        }[failure]
        with fault:
            _assert_equal(bpy.ops.efit.preview_apply(), {"CANCELLED"}, f"{label}: Apply reports failure")
        _assert_equal(injected, [True], f"{label}: fault was reached")
        _assert_true(garment.data == mesh and np.array_equal(_base_coordinates(garment), before), f"{label}: original live mesh and coordinates survive")
        _assert_true(np.array_equal(uvs(), modified_uvs), f"{label}: live UVs survive")
        _assert_equal(stack(), expected_stack, f"{label}: modifier settings and stack order survive")
        _assert_equal(garment.modifiers.active.name, laplacian.name, f"{label}: active modifier survives")
        _assert_equal({name: garment.modifiers[name].as_pointer() for name in unchanged}, unchanged, f"{label}: present modifiers are not replaced")
        _assert_true(np.array_equal(_evaluated_coordinates(garment), evaluated), f"{label}: evaluated smoothing survives")
        _assert_equal(_fit_row_markers(mesh), expected_rows, f"{label}: both sets of row markers survive")
        _assert_true(
            fit_session.current(bpy.context) == (garment, session) and bpy.ops.efit.preview_apply.poll() and bpy.ops.efit.preview_cancel.poll(),
            f"{label}: the same live Preview still owns its smoothing and can Apply or Cancel",
        )
        _assert_true(
            garment["_efit_saved_fit_key"] == mesh["_efit_saved_fit_key"] == previous_key
            and np.array_equal(np.asarray(garment["_efit_originals"]), original.ravel()),
            f"{label}: earlier Saved fit survives",
        )
        restored_record = saved_fit.preview_record(garment)
        _assert_true(restored_record is not None and restored_record["_efit_saved_fit_key"] == pending_key
                     and np.array_equal(np.asarray(restored_record["_efit_originals"]), applied.ravel()),
                     f"{label}: interrupted Preview recovery point survives")
        _assert_equal((set(bpy.data.objects.keys()), set(bpy.data.meshes.keys())), objects_and_meshes, f"{label}: no rollback data blocks remain")

        if recovery == "retry":
            _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, f"{label}: retry succeeds")
            _assert_true(np.array_equal(_base_coordinates(garment), evaluated) and np.array_equal(uvs(), original_uvs),
                         f"{label}: retry bakes the displayed shape and restores saved UVs")
            expected_removal = applied
        else:
            if recovery == "remove":
                fit_session.retire()
                finish = bpy.ops.efit.remove
            else:
                finish = bpy.ops.efit.preview_cancel
            _assert_equal(finish(), {"FINISHED"}, f"{label}: Preview recovery succeeds")
            _assert_true(np.array_equal(_base_coordinates(garment), applied), f"{label}: recovers the pre-refit garment")
            _assert_equal(_fit_row_markers(mesh), previous_rows, f"{label}: only the previous Saved fit rows remain")
            expected_removal = original
        _assert_equal(list(garment.modifiers.keys()), [foreign.name], f"{label}: recovery consumes only owned modifiers")
        _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, f"{label}: Remove Fit remains available")
        _assert_true(np.array_equal(_base_coordinates(garment), expected_removal), f"{label}: Remove Fit restores the correct original")
    finally:
        _remove_smoothing_test_clothing(garment)


def _check_reopened_preview():
    garment = make_icosphere("ECF_Interrupted", radius=1.25, subdivisions=1)
    settings = bpy.context.scene.efit_props
    settings.body_obj = make_icosphere("ECF_RecoveryBody", subdivisions=1)
    settings.clothing_obj = garment
    settings.fit_amount = 0.5
    settings.smooth_iterations = 0
    settings.post_laplacian = False
    settings.use_proximity_falloff = False
    settings.offset = 0.02
    original = _base_coordinates(garment)
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "reopen: first Fit starts")
        _assert_equal(bpy.ops.efit.preview_apply(), {"FINISHED"}, "reopen: first Fit applies")
        applied = _base_coordinates(garment)
        _assert_equal(_start_smoothing_preview(garment), {"FINISHED"}, "reopen: Preview starts over the applied fit")
        previous_name = next(m.name for m in garment.modifiers if m.type == "CORRECTIVE_SMOOTH")
        settings.smooth_iterations = 0
        settings.smooth_iterations = 4
        # A valid but no longer owned UUID must not be treated as Preview smoothing.
        foreign = garment.modifiers.new(previous_name, "CORRECTIVE_SMOOTH")
        foreign.iterations = 11
        foreign.show_viewport = False
        owned_name = next(m.name for m in garment.modifiers if m.type == "CORRECTIVE_SMOOTH" and m != foreign)
        preview = _base_coordinates(garment)
        _assert_true(not np.array_equal(original, applied) and not np.array_equal(applied, preview), "reopen: all three shapes differ")

    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "unfinished.blend")
        _assert_equal(bpy.ops.wm.save_as_mainfile(filepath=path, copy=True), {"FINISHED"}, "reopen: file saved during Preview")
        _assert_equal(bpy.ops.wm.open_mainfile(filepath=path, load_ui=False), {"FINISHED"}, "reopen: unfinished file loaded")

    garment = bpy.context.scene.efit_props.clothing_obj
    mesh = garment.data
    _assert_true(np.array_equal(_base_coordinates(garment), preview), "reopen: loading alone does not overwrite the displayed mesh")
    _assert_true(not bpy.ops.efit.preview_cancel.poll() and not bpy.ops.efit.preview_apply.poll(), "reopen: no stale live controls")
    _assert_true(not bpy.ops.efit.fit.poll() and not bpy.ops.efit.clear_blockers.poll(), "reopen: recover before replacing Preview")
    _assert_true(not bpy.ops.efit.fit_to_shape_key.poll(), "reopen: an unfinished Preview cannot be converted into a shape key")
    _assert_true(bpy.ops.efit.remove.poll(), "reopen: recovery is available")

    copy = mesh.copy()
    garment.data = copy
    _assert_true(not bpy.ops.efit.remove.poll() and not fit_session.remove(garment), "reopen: a matching copy cannot claim recovery")
    garment.data = mesh
    bpy.data.meshes.remove(copy)

    def refused(reason):
        stack = [(m.name, m.type, m.iterations) for m in garment.modifiers]
        try:
            result = bpy.ops.efit.remove()
        except RuntimeError as exc:
            result = {"CANCELLED"} if reason in str(exc) else str(exc)
        _assert_equal(result, {"CANCELLED"}, f"reopen: refuses recovery with {reason}")
        _assert_true(np.array_equal(_base_coordinates(garment), preview), f"reopen: {reason} leaves coordinates intact")
        _assert_equal([(m.name, m.type, m.iterations) for m in garment.modifiers], stack, f"reopen: {reason} leaves all modifiers intact")

    linked = bpy.data.objects.new("ECF_SharedRecovery", mesh)
    bpy.context.collection.objects.link(linked)
    refused("single-user")
    bpy.data.objects.remove(linked, do_unlink=True)

    owned = garment.modifiers[owned_name]
    owned.iterations = 8
    refused(owned_name)
    owned.iterations = 4
    owned.name = "Renamed by artist"
    lookalike = garment.modifiers.new(owned_name, owned.type)
    lookalike.iterations = owned.iterations
    lookalike.factor = owned.factor
    refused(owned_name)
    lookalike.name = "Other smoothing"
    owned.name = owned_name
    _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "reopen: returning the original modifier allows recovery")
    _assert_true(np.array_equal(_base_coordinates(garment), applied), "reopen: recovery restores exactly the pre-Preview result")
    _assert_equal([(m.name, m.iterations) for m in garment.modifiers], [(previous_name, 11), ("Other smoothing", 4)],
                  "reopen: recovery removes both current effects and preserves unrelated smoothing")
    _assert_true(bpy.ops.efit.remove.poll(), "reopen: the previous Saved fit is available separately")
    _assert_equal(bpy.ops.efit.remove(), {"FINISHED"}, "reopen: remove the earlier applied fit")
    _assert_true(np.array_equal(_base_coordinates(garment), original), "reopen: second removal restores the untouched garment")
    _assert_true(not bpy.ops.efit.remove.poll() and not _fit_row_markers(mesh), "reopen: no further recovery point remains")


if _programmatic:
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        _check_refit_after_apply()

    print("\n=== Linked clothing cannot overwrite another scene's saved fit ===")
    check_linked_saved_fit()

    print("\n=== Failed smoothing bakes leave Preview open and intact ===")
    for bake_failure in ("cancelled second bake", "missing second modifier", "failed UV commit"):
        _check_atomic_smoothing_apply(bake_failure)

    print("\n=== Failed live Apply preserves both refit recovery points ===")
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        for late_failure, recovery in (("marker removal", "cancel"), ("promotion", "retry"),
                                       ("first modifier removal", "retry"), ("first modifier removal", "remove")):
            _check_late_apply_rollback(late_failure, recovery)

    print("\n=== Preview smoothing touches only the effects it owns ===")
    with bpy.context.temp_override(window=_win, area=_area, region=_region):
        applied_names = _check_smoothing_toggle_and_finish("Apply")
        cancelled_names = _check_smoothing_toggle_and_finish("Cancel")
        _assert_true(applied_names.isdisjoint(cancelled_names), "separate previews use isolated smoothing names")
        _check_remove_from_linked_preview()
        for outside_change in ("renamed", "removed", "same-name replacement"):
            last_reserved_name = _check_smoothing_conflict(outside_change)
        _check_modifier_blockers(last_reserved_name)
        _check_no_cleanup_smoothing_collision("EFit_Smooth", "CORRECTIVE_SMOOTH")
        _check_no_cleanup_smoothing_collision(last_reserved_name, "LAPLACIANSMOOTH")
        for edit_mode in (False, True):
            _check_apply_with_changed_uv_loops(edit_mode)
        for element in ("VERT", "FACE"):
            _check_preview_row_refusal(element)
        _check_live_rewired_edge()
        _check_legacy_remove_refusal()
        _check_saved_fit_loose_order()
        _check_proxy_at_resolution_boundary()

    # Opening the file invalidates every earlier Blender object and window reference.
    _check_reopened_preview()

print(f"\n=== FIT PIPELINE SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
print("@@ECF_COMPLETE@@ suite_fit_pipeline.py")
sys.exit(0 if _failed == 0 else 1)
