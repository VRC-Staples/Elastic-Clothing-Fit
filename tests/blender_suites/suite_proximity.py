# Run via: blender --background --python tests/blender_suites/suite_proximity.py -- --blend-root <repo_root>
# Pass --skip to bypass the suite (use when Fit Pipeline had failures):
#   blender --background --python tests/blender_suites/suite_proximity.py -- --skip
# REQUIRES: elastic_fit addon installed and enabled.
#           tests/ECF_Test3.blend with Body and outfit objects.
# Exit codes:
#   0 — all assertions passed, or suite was skipped
#   1 — one or more [FAIL] lines were printed

import sys
import os

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from _programmatic_geometry import (
    clear_programmatic_objects,
    make_clothing_with_groups,
    make_icosphere,
    make_notched_body,
)

_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
_skip = "--skip" in _argv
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

if _skip:
    print("[SKIP] Proximity suite skipped (Fit Pipeline had failures)")
    sys.exit(0)

if _blend_root is None and not _programmatic:
    print("[ERROR] --blend-root <repo_root> is required (unless --programmatic is set)")
    sys.exit(1)

BLEND_PATH = os.path.join(_blend_root, "tests", "ECF_Test3.blend") if _blend_root else None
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


def _assert_all_in_range(values, lo, hi, label):
    global _failed
    bad = {row: value for row, value in enumerate(values) if not (lo <= value <= hi)}
    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  ({len(bad)} out of range, e.g. {list(bad.items())[:3]})"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


import bmesh
import bpy
from mathutils import Matrix, Vector
from elastic_fit import fit_session

print("\n=== STEP 1: Load blend file and set mesh pickers ===")
if _programmatic:
    clear_programmatic_objects()
    body = make_icosphere("ECF_Body", radius=1.0)
    cloth = make_clothing_with_groups(
        "ECF_Clothing",
        radius=1.02,
        group_names=("Group1", "Group2"),
    )
    # Leave a band outside both groups so Step 9 exercises untuned fabric.
    original_fit = [v.co.copy() for v in cloth.data.vertices]
    band = [i for i, point in enumerate(original_fit) if abs(point.z) < 0.2]
    for group in cloth.vertex_groups:
        group.remove(band)
    print("[INFO] programmatic geometry: ECF_Body, ECF_Clothing (2 groups)")
else:
    bpy.ops.wm.open_mainfile(filepath=BLEND_PATH)
    body = bpy.data.objects[BODY_NAME]
    cloth = bpy.data.objects[CLOTHING_NAME]

BODY_NAME_LOCAL = body.name
CLOTHING_NAME_LOCAL = cloth.name

_assert_true(BODY_NAME_LOCAL in bpy.data.objects, f"{BODY_NAME_LOCAL!r} exists in scene")
_assert_true(CLOTHING_NAME_LOCAL in bpy.data.objects, f"{CLOTHING_NAME_LOCAL!r} exists in scene")

p = bpy.context.scene.efit_props
p.body_obj = body
p.clothing_obj = cloth
_assert_equal(p.body_obj.name, BODY_NAME_LOCAL, "body_obj set correctly")
_assert_equal(p.clothing_obj.name, CLOTHING_NAME_LOCAL, "clothing_obj set correctly")

print("\n=== STEP 2: Enable proximity falloff and run fit ===")
_win = bpy.context.window_manager.windows[0]
_area = next(a for a in _win.screen.areas if a.type == "VIEW_3D")

p.fit_mode = "FULL"
p.use_exclusive_mode = False
p.use_proximity_falloff = False
p.use_proximity_group_tuning = False
with bpy.context.temp_override(window=_win, area=_area):
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "full fit without falloff starts")
    full_fit = [vertex.co.copy() for vertex in cloth.data.vertices]
    _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "full-fit reference preview cancels")

p.use_proximity_falloff = True
p.proximity_mode = "PRE_FIT"
p.proximity_start = 0.0
p.proximity_end = 0.05
p.proximity_curve = "SMOOTH"

with bpy.context.temp_override(window=_win, area=_area):
    result = bpy.ops.efit.fit()
_assert_equal(result, {"FINISHED"}, "efit.fit returned FINISHED")

print("\n=== STEP 2 (cont): Verify cloth_body_distances in cache ===")
cloth, live = fit_session.current(bpy.context)
prepared = live.prepared
_assert_true(
    prepared.body_distances.shape == (len(prepared.fitted_indices),) and np.isfinite(prepared.body_distances).all(),
    "body distances have one finite value per fitted row",
)
_assert_true(prepared.proximity_weights.shape == (len(prepared.fitted_indices),), "proximity weights have one value per fitted row")

distances = prepared.body_distances
_assert_true(len(distances) > 0, f"cloth_body_distances non-empty ({len(distances)} entries)")

all_non_negative = all(v >= 0.0 for v in distances)
_assert_true(all_non_negative, "all distances >= 0.0")
print(f"    Distance range: [{min(distances):.4f}, {max(distances):.4f}] m")

print("\n=== STEP 3: Verify proximity_weights in [0, 1] ===")
weights = prepared.proximity_weights
_assert_true(weights is not None, "proximity_weights is not None")
_assert_true(len(weights) > 0, f"proximity_weights non-empty ({len(weights)} entries)")
_assert_all_in_range(weights, 0.0, 1.0, "all proximity weights in [0.0, 1.0]")

w_min = min(weights, default=0.0)
w_max = max(weights, default=0.0)
print(f"    Weight range: [{w_min:.4f}, {w_max:.4f}]")

print("\n=== STEP 4: Cycle curve presets, verify fitted movement ===")
# Matching icosphere vertices start 0.02 from the body, 40% through the 0–0.05 ramp.
curves = {"LINEAR": 0.6, "SMOOTH": 0.648, "SHARP": 0.36, "ROOT": np.sqrt(0.6)}


def _assert_global_motion(curve, stage):
    fraction = curves[curve]
    _assert_true(
        all((cloth.data.vertices[i].co - start.lerp(full_fit[i], fraction)).length < 1e-6 for i, start in enumerate(original_fit)),
        f"{stage}: {curve} moves the clothing by {fraction:.4%} of the fit without falloff",
    )


if _programmatic:
    _assert_true(any((end - start).length > 1e-4 for start, end in zip(original_fit, full_fit)), "The reference fit moves enough to distinguish all four curves")
prev_weights = None
for curve in curves:
    p.proximity_curve = curve
    current = prepared.proximity_weights
    _assert_true(len(current) > 0, f"curve={curve!r} weights non-empty ({len(current)} entries)")
    _assert_all_in_range(current, 0.0, 1.0, f"curve={curve!r} weights all in [0, 1]")

    if _programmatic:
        _assert_global_motion(curve, "STEP 4")
    else:
        current_vals = tuple(sorted(current))
        if prev_weights is not None:
            _assert_true(current_vals != prev_weights, f"curve={curve!r} weights differ from previous curve")
        prev_weights = current_vals
    print(f"    {curve}: min={min(current, default=0):.4f}, max={max(current, default=0):.4f}")

print("\n=== STEP 5: Adjust start/end distances, verify preview updates ===")

if cloth is None:
    print("  [SKIP] No cloth object in cache")
else:
    before = [v.co.copy() for v in cloth.data.vertices]

    p.proximity_start = 0.0
    p.proximity_end = 0.001

    after_narrow = [v.co.copy() for v in cloth.data.vertices]
    moved_narrow = sum(1 for a, b in zip(before, after_narrow) if (a - b).length > 1e-6)

    p.proximity_start = 0.0
    p.proximity_end = 1.0

    after_wide = [v.co.copy() for v in cloth.data.vertices]
    moved_wide = sum(1 for a, b in zip(after_narrow, after_wide) if (a - b).length > 1e-6)
    _assert_true(moved_wide > 0, f"widening range moved at least one vertex ({moved_wide} moved)")
    _assert_true(
        moved_wide >= moved_narrow,
        f"wide range moves at least as many vertices as narrow ({moved_wide} >= {moved_narrow})",
    )

    p.proximity_start = 0.0
    p.proximity_end = 0.05

print("\n=== STEP 6: Disable proximity falloff, verify behavior reverts ===")

if cloth is None:
    raise AssertionError("The preview has no clothing mesh")
before = [v.co.copy() for v in cloth.data.vertices]
_assert_true(any((a - b).length > 1e-6 for a, b in zip(before, full_fit)), "falloff changes the fit before it is disabled")

p.use_proximity_falloff = False

after = [v.co.copy() for v in cloth.data.vertices]
_assert_true(
    len(after) == len(full_fit) and all((a - b).length <= 1e-6 for a, b in zip(after, full_fit)),
    "disabling falloff restores the full-fit coordinates",
)


with bpy.context.temp_override(window=_win, area=_area):
    bpy.ops.efit.preview_cancel()
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "preview closed after cancel")

print("\n=== STEP 7: Per-group tuning enabled, 0 groups -> global path ===")
p.use_proximity_falloff = True
p.use_proximity_group_tuning = True
p.proximity_start = 0.0
p.proximity_end = 0.05
p.proximity_curve = "SMOOTH"
p.proximity_groups.clear()

with bpy.context.temp_override(window=_win, area=_area):
    result = bpy.ops.efit.fit()
_assert_equal(result, {"FINISHED"}, "STEP 7: efit.fit returned FINISHED")

_, live = fit_session.current(bpy.context)
pw = live.prepared.proximity_weights
_assert_true(len(pw) > 0, f"STEP 7: proximity_weights non-empty ({len(pw)} entries)")
_assert_all_in_range(pw, 0.0, 1.0, "STEP 7: all weights in [0, 1]")
if _programmatic:
    _assert_global_motion("SMOOTH", "STEP 7: empty tuning")

with bpy.context.temp_override(window=_win, area=_area):
    bpy.ops.efit.preview_cancel()
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "STEP 7: preview closed after cancel")

print("\n=== STEP 8: Per-group tuning, 1 group added ===")
cloth_obj = cloth
vg_names = [vg.name for vg in cloth_obj.vertex_groups] if cloth_obj else []

if _programmatic and not _assert_true(len(vg_names) >= 2, "Steps 8–10 require both generated clothing groups"):
    sys.exit(1)
if not vg_names:
    print("  [SKIP] No vertex groups on clothing — skipping STEP 8-10")
else:
    vg1 = vg_names[0]
    print(f"    Using vertex group: {vg1!r}")

    new_pg = p.proximity_groups.add()
    new_pg.group_name = vg1
    new_pg.proximity_start = 0.0
    new_pg.proximity_end = 0.001
    new_pg.proximity_curve = "SMOOTH"

    with bpy.context.temp_override(window=_win, area=_area):
        result = bpy.ops.efit.fit()
    _assert_equal(result, {"FINISHED"}, "STEP 8: efit.fit returned FINISHED")

    _, live = fit_session.current(bpy.context)
    pw = live.prepared.proximity_weights
    _assert_true(len(pw) > 0, f"STEP 8: proximity_weights non-empty ({len(pw)} entries)")
    _assert_all_in_range(pw, 0.0, 1.0, "STEP 8: all weights in [0, 1]")

    vg_idx = cloth_obj.vertex_groups[vg1].index
    in_group = {v.index for v in cloth_obj.data.vertices if any(g.group == vg_idx and g.weight > 0.0 for g in v.groups)}
    fitted_set = live.prepared.fitted_set
    ungrouped = fitted_set - in_group
    rows = live.prepared.row_of_vertex
    ungrouped_non_one = {vi: pw[rows[vi]] for vi in ungrouped if abs(pw[rows[vi]] - 1.0) > 1e-6}
    _assert_true(len(ungrouped_non_one) == 0, f"STEP 8: ungrouped vertices all have weight 1.0 ({len(ungrouped_non_one)} violations)")

    with bpy.context.temp_override(window=_win, area=_area):
        bpy.ops.efit.preview_cancel()
    _assert_true(not bpy.ops.efit.preview_cancel.poll(), "STEP 8: preview closed after cancel")

    print("\n=== STEP 9: 2 proximity groups, different end distances ===")
    if len(vg_names) < 2:
        print("  [SKIP] Need at least 2 vertex groups — skipping STEP 9")
    else:
        vg2 = vg_names[1]
        print(f"    Group 1: {vg1!r} end=0.001  Group 2: {vg2!r} end=0.5")

        new_pg2 = p.proximity_groups.add()
        new_pg2.group_name = vg2
        new_pg2.proximity_start = 0.0
        new_pg2.proximity_end = 0.5
        new_pg2.proximity_curve = "SMOOTH"

        with bpy.context.temp_override(window=_win, area=_area):
            result = bpy.ops.efit.fit()
        _assert_equal(result, {"FINISHED"}, "STEP 9: efit.fit returned FINISHED")

        _, live = fit_session.current(bpy.context)
        pw = live.prepared.proximity_weights
        _assert_true(len(pw) > 0, f"STEP 9: proximity_weights non-empty ({len(pw)} entries)")
        _assert_all_in_range(pw, 0.0, 1.0, "STEP 9: all weights in [0, 1]")

        vg2_idx = cloth_obj.vertex_groups[vg2].index
        in_group2 = {v.index for v in cloth_obj.data.vertices if any(g.group == vg2_idx and g.weight > 0.0 for g in v.groups)}
        ungrouped2 = live.prepared.fitted_set - in_group - in_group2
        if _programmatic:
            _assert_true(bool(band) and ungrouped2 == set(band), "STEP 9: fitted belt lies outside both groups")
            _assert_true(any((full_fit[i] - original_fit[i]).length > 1e-6 for i in band), "STEP 9: the full fit moves the belt")
            _assert_true(all((cloth_obj.data.vertices[i].co - full_fit[i]).length < 1e-6 for i in band), "STEP 9: untuned fabric receives the full fit")
        rows = live.prepared.row_of_vertex
        ungrouped2_non_one = {vi: pw[rows[vi]] for vi in ungrouped2 if abs(pw[rows[vi]] - 1.0) > 1e-6}
        _assert_true(len(ungrouped2_non_one) == 0, f"STEP 9: ungrouped vertices all weight 1.0 ({len(ungrouped2_non_one)} violations)")

        with bpy.context.temp_override(window=_win, area=_area):
            bpy.ops.efit.preview_cancel()
        _assert_true(not bpy.ops.efit.preview_cancel.poll(), "STEP 9: preview closed after cancel")

    print("\n=== STEP 10: Remove all proximity groups -> global path ===")
    p.proximity_groups.clear()
    _assert_equal(len(p.proximity_groups), 0, "STEP 10: proximity_groups cleared")

    with bpy.context.temp_override(window=_win, area=_area):
        result = bpy.ops.efit.fit()
    _assert_equal(result, {"FINISHED"}, "STEP 10: efit.fit returned FINISHED")

    _, live = fit_session.current(bpy.context)
    pw = live.prepared.proximity_weights
    _assert_true(len(pw) > 0, f"STEP 10: proximity_weights non-empty after group removal ({len(pw)} entries)")
    _assert_all_in_range(pw, 0.0, 1.0, "STEP 10: all weights in [0, 1] after group removal")
    if _programmatic:
        _assert_global_motion("SMOOTH", "STEP 10: cleared tuning")

    with bpy.context.temp_override(window=_win, area=_area):
        bpy.ops.efit.preview_cancel()
    _assert_true(not bpy.ops.efit.preview_cancel.poll(), "STEP 10: preview closed after cancel")

print("\n=== STEP 11: Removing one group refreshes its former vertices after a slider change ===")
p.fit_mode = "FULL"
p.preserve_group = ""
p.proximity_groups.clear()
p.use_proximity_falloff = True
p.use_proximity_group_tuning = True
cloth_obj = p.clothing_obj
first_indices = [vertex.index for vertex in cloth_obj.data.vertices if vertex.index % 2 == 0]
second_indices = [vertex.index for vertex in cloth_obj.data.vertices if vertex.index % 2 != 0]
for name, indices in [("ECF_ProximityRemovalFirst", first_indices), ("ECF_ProximityRemovalSecond", second_indices)]:
    group = cloth_obj.vertex_groups.new(name=name)
    group.add(indices, 1.0, "REPLACE")
    entry = p.proximity_groups.add()
    entry.group_name = group.name
    entry.proximity_mode = "PRE_FIT"
    entry.proximity_start = 0.0
    entry.proximity_end = 0.001
original_coordinates = [vertex.co.copy() for vertex in cloth_obj.data.vertices]
with bpy.context.temp_override(window=_win, area=_area):
    result = bpy.ops.efit.fit()
_assert_equal(result, {"FINISHED"}, "STEP 11: initial fit returned FINISHED")
p.fit_amount = 0.8 if p.fit_amount < 0.75 else 0.7
before_removal = [vertex.co.copy() for vertex in cloth_obj.data.vertices]
with bpy.context.temp_override(window=_win, area=_area):
    result = bpy.ops.efit.proximity_group_remove(index=0)
_assert_equal(result, {"FINISHED"}, "STEP 11: removing a group during preview returned FINISHED")
after_removal = [vertex.co.copy() for vertex in cloth_obj.data.vertices]
_assert_true(any((after_removal[vi] - before_removal[vi]).length > 1e-7 for vi in first_indices), "STEP 11: removal moves formerly suppressed vertices")
_assert_true(all(after_removal[vi] == before_removal[vi] for vi in second_indices), "STEP 11: the remaining group keeps its falloff")
p.use_proximity_falloff = False
_assert_true(
    all((cloth_obj.data.vertices[vi].co - after_removal[vi]).length < 1e-7 for vi in first_indices), "STEP 11: former group vertices receive the full fit"
)
with bpy.context.temp_override(window=_win, area=_area):
    result = bpy.ops.efit.preview_cancel()
_assert_equal(result, {"FINISHED"}, "STEP 11: cancel returned FINISHED")
_assert_true(not bpy.ops.efit.preview_cancel.poll(), "STEP 11: cancel closes the preview")
_assert_true(
    all(tuple(vertex.co) == tuple(original) for vertex, original in zip(cloth_obj.data.vertices, original_coordinates)),
    "STEP 11: cancel restores original coordinates exactly",
)


def check_falloff_modes():
    body = make_icosphere("ECF_ModeBody", radius=1.0)
    cloth = make_clothing_with_groups("ECF_ModeClothing", radius=1.2)
    p.body_obj = body
    p.clothing_obj = cloth
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.disp_smooth_passes = 0
    p.fit_amount = 1.0
    p.offset = 0.0
    p.proximity_start = 0.025
    p.proximity_end = 0.05
    p.proximity_mode = "PRE_FIT"
    p.proximity_groups.clear()
    p.use_proximity_falloff = True
    p.use_proximity_group_tuning = False

    def coordinates():
        return [vertex.co.copy() for vertex in cloth.data.vertices]

    original = coordinates()
    with bpy.context.temp_override(window=_win, area=_area):
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "Pre-Fit Mode starts a preview")
        _assert_equal(coordinates(), original, "outside End, Pre-Fit leaves all vertices unchanged")
        p.proximity_mode = "POST_SHRINKWRAP"
        post = coordinates()
        _assert_true(
            all((after - before).length > 0.1 for before, after in zip(original, post)), "switching to Post Shrinkwrap moves the clothing toward the body"
        )
        bpy.ops.efit.preview_cancel()
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "Post Shrinkwrap Mode starts a preview")
        _assert_true(all((after - before).length < 1e-6 for before, after in zip(post, coordinates())), "initial fit uses the same Post Shrinkwrap measurement")
        bpy.ops.efit.preview_cancel()

        p.offset = 0.1
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "offset Post Shrinkwrap fit starts")
        _assert_equal(coordinates(), original, "Post Shrinkwrap suppresses fit when the wrap remains beyond End")
        p.offset = 0.0
        _assert_equal(coordinates(), post, "a live zero offset restores the full wrap inside Start")
        p.offset = 0.1
        _assert_equal(coordinates(), original, "moving outside End again restores the input")
        bpy.ops.efit.preview_cancel()
        p.offset = 0.0

        p.use_proximity_group_tuning = True
        for group in cloth.vertex_groups:
            entry = p.proximity_groups.add()
            entry.group_name = group.name
            entry.proximity_mode = "PRE_FIT"
            entry.proximity_start = 0.025
            entry.proximity_end = 0.05
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "group Mode starts a preview")
        _assert_equal(coordinates(), original, "both groups begin in Pre-Fit Mode")
        p.proximity_groups[0].proximity_mode = "POST_SHRINKWRAP"
        after = coordinates()
        first = [v.index for v in cloth.data.vertices if any(g.group == 0 for g in v.groups)]
        second = [v.index for v in cloth.data.vertices if any(g.group == 1 for g in v.groups)]
        _assert_true(bool(first) and all((after[i] - original[i]).length > 0.1 for i in first), "changing group Mode moves that group")
        _assert_true(bool(second) and all(after[i] == original[i] for i in second), "changing group Mode leaves the other group unchanged")
        p.offset = 0.1
        _assert_equal(coordinates(), original, "live spacing also refreshes group Post Shrinkwrap distances")
        p.offset = 0.0
        _assert_equal(coordinates(), after, "mixed falloff groups recover after a spacing round trip")
        bpy.ops.efit.preview_cancel()
        _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "mixed group Modes start a preview")
        _assert_true(all((a - b).length < 1e-6 for a, b in zip(after, coordinates())), "initial fit honors mixed per-group proximity modes")

        p.use_proximity_group_tuning = False
        _assert_true(all((a - b).length < 1e-6 for a, b in zip(post, coordinates())), "turning off Tune Per Group immediately restores global falloff")
        p.use_proximity_group_tuning = True
        _assert_true(all((a - b).length < 1e-6 for a, b in zip(after, coordinates())), "turning on Tune Per Group immediately restores group falloff")

        # Swap two assignments with a warm cache, without changing either group name.
        a, b = first[0], second[0]
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            mesh = bmesh.from_edit_mesh(cloth.data)
            mesh.verts.ensure_lookup_table()
            deform = mesh.verts.layers.deform.active
            del mesh.verts[a][deform][0]
            mesh.verts[a][deform][1] = 1.0
            del mesh.verts[b][deform][1]
            mesh.verts[b][deform][0] = 1.0
            bmesh.update_edit_mesh(cloth.data, loop_triangles=False, destructive=False)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        p.fit_amount = 0.5
        edited = coordinates()
        _assert_true((edited[a] - original[a]).length < 1e-6, "after Edit Mode, a newly suppressed vertex returns to its original position")
        _assert_true((edited[b] - original[b].lerp(post[b], 0.5)).length < 1e-6, "the same adjustment moves a newly fitted group member")

        cloth.vertex_groups[1].remove([a])
        p.proximity_groups[1].proximity_end = 0.06
        _assert_true((coordinates()[a] - original[a].lerp(post[a], 0.5)).length < 1e-6, "changing End honors a warm Object Mode removal")
        cloth.vertex_groups[1].add([a], 1.0, "REPLACE")
        p.fit_amount = 0.75
        _assert_true(coordinates()[a] == original[a], "Fit Amount honors a warm Object Mode assignment without changing falloff")
        bpy.ops.efit.preview_cancel()
        p.fit_amount = 1.0

        p.use_proximity_falloff = False
        entry = p.offset_groups.add()
        entry.group_name = cloth.vertex_groups[1].name
        entry.influence = 200
        for initial in (0.0, 0.005):
            p.offset = initial
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"offset {initial:g} starts a Preview")
            p.offset = 0.002
            doubled = coordinates()
            entry.influence = 100
            neutral = coordinates()
            _assert_true(abs((doubled[a] - neutral[a]).length - 0.002) < 1e-6, f"200% adds the live 2 mm offset after starting at {initial:g}")
            _assert_true(doubled[b] == neutral[b], "a vertex outside the offset group retains the base fit")
            entry.influence = 200
            cloth.vertex_groups[1].add([a], 0.5, "REPLACE")
            entry.influence = 0
            _assert_true(abs((coordinates()[a] - neutral[a]).length - 0.001) < 1e-6, "warm Object Mode weight edits scale the live offset")
            bpy.ops.efit.preview_cancel()
            cloth.vertex_groups[1].add([a], 1.0, "REPLACE")
            entry.influence = 200
        p.offset_groups.clear()
        p.offset = 0.0
        p.use_proximity_falloff = True


check_falloff_modes()


def _fit_coordinates(cloth, label):
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"{label}: fit starts")
    fitted = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"{label}: fit cancels")
    return fitted


def check_post_shrinkwrap_origin():
    reference = make_icosphere("ECF_OriginReference")
    shift = Vector((8.0, -4.0, 2.0))
    shifted = make_icosphere("ECF_OriginShifted", location=shift)
    for vertex in shifted.data.vertices:
        vertex.co -= shift
    shifted.data.update()
    cloth = make_icosphere("ECF_OriginClothing", radius=1.2)
    p.clothing_obj = cloth
    p.offset = 0.05
    p.proximity_mode = "POST_SHRINKWRAP"
    p.proximity_start = 0.025
    p.proximity_end = 0.075
    p.proximity_curve = "LINEAR"
    p.use_proximity_group_tuning = False
    p.proxy_triangles = 10000
    original = np.array([vertex.co[:] for vertex in cloth.data.vertices])

    results = []
    for body in (reference, shifted):
        p.body_obj = body
        p.use_proximity_falloff = False
        full = _fit_coordinates(cloth, f"{body.name} falloff off")
        p.use_proximity_falloff = True
        attenuated = _fit_coordinates(cloth, f"{body.name} Post Shrinkwrap")
        full_move = np.linalg.norm(full - original, axis=1)
        attenuated_move = np.linalg.norm(attenuated - original, axis=1)
        _assert_true(np.all((attenuated_move > 0.02) & (attenuated_move < full_move - 0.02)), f"{body.name}: falloff partially attenuates every vertex")
        results.append((full, attenuated))

    (reference_full, reference_active), (shifted_full, shifted_active) = results
    _assert_true(np.allclose(reference_full, shifted_full, rtol=0, atol=3e-5), "equivalent world surfaces give the same fit with falloff off")
    _assert_true(np.allclose(reference_active, shifted_active, rtol=0, atol=3e-5), "compensating the body origin preserves active Post Shrinkwrap fit")


def check_body_surface_transforms():
    def triangle(name, vertices):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        return obj

    # The body plane is x + z = 0 in clothing space. Reverse its vertex order
    # when authoring it in the reflected body space to keep its outward side.
    normal = Vector((1, 0, 1)).normalized()
    clothing_world = Matrix.Translation((2, 3, -1)) @ Matrix.Rotation(0.5, 4, "Z") @ Matrix.Diagonal((2, 1, 3, 1))
    body_world = Matrix.Translation((-1, 1, 2)) @ Matrix.Rotation(0.8, 4, "Y") @ Matrix.Diagonal((-1, 3, 2, 1))
    clothing_to_body = body_world.inverted() @ clothing_world
    body = triangle("ECF_TransformedBody", [clothing_to_body @ Vector(co) for co in [(-2, -2, 2), (0, 2, 0), (2, -2, -2)]])
    cloth = triangle("ECF_TransformedClothing", [Vector(co) + 0.20 * normal for co in [(-0.2, -0.2, 0.2), (0.2, -0.2, -0.2), (0, 0.2, 0)]])
    body.matrix_world = body_world
    cloth.matrix_world = clothing_world
    p.body_obj = body
    p.clothing_obj = cloth
    p.offset = 0.0
    p.use_proximity_falloff = False
    original = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "transformed meshes fit")
    before_offset = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    p.offset = 0.125
    after_offset = np.array([vertex.co[:] for vertex in cloth.data.vertices])
    _assert_true(
        np.allclose(after_offset - before_offset, np.array(normal) * 0.125, rtol=0, atol=1e-5),
        "preview offset follows the outward unit normal in clothing space",
    )
    bpy.ops.efit.preview_cancel()

    p.offset = 0.0
    p.proximity_mode = "PRE_FIT"
    # The near gap is 0.050 in clothing space but about 0.054 in body space.
    p.proximity_start = 0.052
    p.proximity_end = 0.053
    p.use_proximity_falloff = True
    far = _fit_coordinates(cloth, "body 0.20 clothing units away")
    _assert_true(np.array_equal(far, original), "Pre-Fit suppresses a surface beyond End in clothing space")

    # Move the surface to 0.05 clothing units from the garment, with unchanged topology.
    body.location += clothing_world.to_3x3() @ (0.15 * normal)
    near = _fit_coordinates(cloth, "body moved by its object transform")
    _assert_true(np.all(np.linalg.norm(near - original, axis=1) > 0.03), "the moved body is closer than falloff End only in clothing units")

    for vertex in body.data.vertices:
        vertex.co -= clothing_to_body.to_3x3() @ (0.15 * normal)
    body.data.update()
    far_again = _fit_coordinates(cloth, "body moved by same-topology vertex edits")
    _assert_true(np.array_equal(far_again, original), "same-topology body edits take effect on the next fit")


def check_parented_offset():
    # A shared nonuniform scale cancels from the relative transform but
    # shears the rotated garment in world space. The lid is z=0 in parent space.
    parent = bpy.data.objects.new("Scaled parent", None)
    bpy.context.collection.objects.link(parent)
    parent.scale = (3, 1, 0.5)
    rotation = Matrix.Rotation(np.pi / 4, 3, "Y")
    points = np.array([(-0.2, -0.2, 0), (0.2, -0.2, 0), (0, 0.2, 0)])
    for name, vertices in (("Body", points * 6), ("Cloth", (points + [0, 0, 0.2]) @ np.asarray(rotation))):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices.tolist(), [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        obj.parent = parent
        if name == "Body":
            p.body_obj = obj
        else:
            p.clothing_obj = obj
            obj.rotation_euler.y = np.pi / 4
    bpy.context.view_layer.update()
    p.use_proxy_hull = p.use_proximity_falloff = False
    p.fit_amount, p.offset = 1, 0.03125
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "parented fit starts")
    for label, distance in (("initial", 0.03125), ("edit", 0.0625), ("return", 0.03125)):
        if label != "initial":
            p.offset = distance
        actual = np.array([v.co[:] for v in p.clothing_obj.data.vertices]) @ np.asarray(rotation).T
        _assert_true(np.allclose(actual, points + [0, 0, distance], atol=1e-6, rtol=0), f"parented {label}: same footprint and requested gap")
    _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "parented fit cancels")


def check_warped_quad():
    from elastic_fit.pipeline import _build_body_bvh, _measure_body_surface

    # Both triangles have a different normal from that of the polygon.
    # A point above each centroid should move along that triangle's normal.
    mesh = bpy.data.meshes.new("ECF_WarpedQuad")
    mesh.from_pydata([(0, 0, 0), (2, 0, 0), (2, 2, 0.5), (0, 2, 0)], [], [(0, 1, 2, 3)])
    body = bpy.data.objects.new("ECF_WarpedQuad", mesh)
    try:
        tree, sign = _build_body_bvh(body, body)
        mesh.calc_loop_triangles()
        for triangle in mesh.loop_triangles:
            a, b, c = (mesh.vertices[i].co for i in triangle.vertices)
            expected = (b - a).cross(c - a).normalized()
            sample = (a + b + c) / 3 + expected * 0.125
            distance, normal = _measure_body_surface(tree, sample, sign)
            _assert_true(
                abs(distance - 0.125) < 1e-6 and (normal - expected).length < 1e-6,
                f"warped quad: triangle {triangle.index} keeps its own surface gap and offset direction",
            )
    finally:
        bpy.data.objects.remove(body, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def check_closed_body_distance():
    from elastic_fit.pipeline import _build_body_bvh, _measure_body_surface

    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    mesh = cube.data
    reference = bpy.data.objects.new("ECF_CubeReference", mesh)
    try:
        regular = _build_body_bvh(reference, cube)
        cube.matrix_world = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
        reflected = _build_body_bvh(reference, cube)
    finally:
        bpy.data.objects.remove(reference, do_unlink=True)
        bpy.data.objects.remove(cube, do_unlink=True)
        bpy.data.meshes.remove(mesh)

    for label, (tree, normal_sign) in (("cube", regular), ("reflected cube", reflected)):
        for axis in range(3):
            for sign in (-1, 1):
                observed = []
                for depth in (1 / 32768, 0.125, 0.25, 0.5, -1 / 32768, -0.25):
                    position = Vector((0, 0, 0))
                    position[axis] = sign * (1 - depth)
                    distance, _ = _measure_body_surface(tree, position, normal_sign)
                    observed.append(distance)
                _assert_equal(observed, [0.0, 0.0, 0.0, 0.0, 1 / 32768, 0.25], f"{label} face {axis}/{sign}: inside measures zero, outside keeps its gap")


def check_concave_body_gap():
    p.body_obj = make_notched_body()
    original = np.array([(-0.75, 0.25, -0.125), (-0.75, 0.50, 0.125), (-0.75, 0.75, -0.125)])
    mesh = bpy.data.meshes.new("ECF_NotchClothing")
    mesh.from_pydata(original.tolist(), [], [(0, 1, 2)])
    cloth = bpy.data.objects.new("ECF_NotchClothing", mesh)
    bpy.context.collection.objects.link(cloth)
    p.clothing_obj = cloth
    p.use_proximity_group_tuning = False
    p.proximity_mode = "PRE_FIT"
    p.proximity_start = 0.05
    p.proximity_end = 0.125
    p.proximity_curve = "LINEAR"
    p.offset = 0.0
    p.fit_amount = 1.0
    p.use_proximity_falloff = False
    full = _fit_coordinates(cloth, "concave body falloff off")
    _assert_true(np.all(np.linalg.norm(full - original, axis=1) > 0.20), "concave body: the opposing wall does not prevent fitting when falloff is off")

    p.use_proximity_falloff = True
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "concave body Pre-Fit starts")
    _assert_true(np.array_equal(np.array([v.co[:] for v in cloth.data.vertices]), original), "concave body: the exterior gap beyond End suppresses initial Fit")
    p.proximity_end = 0.5
    widened = np.array([v.co[:] for v in cloth.data.vertices])
    _assert_true(np.all(np.linalg.norm(widened - original, axis=1) > 0.05), "concave body: widening End moves every vertex in live Preview")
    p.proximity_end = 0.125
    _assert_true(np.array_equal(np.array([v.co[:] for v in cloth.data.vertices]), original), "concave body: narrowing End restores the original coordinates")
    _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, "concave body Preview cancels")


if _programmatic:
    with bpy.context.temp_override(window=_win, area=_area):
        check_closed_body_distance()
        check_warped_quad()
        check_post_shrinkwrap_origin()
        check_body_surface_transforms()
        check_parented_offset()
        check_concave_body_gap()

p.use_proximity_falloff = False
p.use_proximity_group_tuning = False
p.proximity_groups.clear()

print(f"\n=== PROXIMITY SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
print("@@ECF_COMPLETE@@ suite_proximity.py")
sys.exit(0 if _failed == 0 else 1)
