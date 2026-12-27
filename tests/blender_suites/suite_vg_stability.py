# Run via: blender --background --python tests/blender_suites/suite_vg_stability.py -- --blend-root <repo_root>
# REQUIRES: elastic_fit addon installed and enabled.
#           tests/ECF_Test3.blend with Body and outfit objects.
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed
# A dynamic enum with implicit values can remap the selection when another group
# is removed. These fields store group names so list changes do not remap them.

import sys
import os

sys.path.insert(0, os.path.dirname(__file__))
from _programmatic_geometry import (
    clear_programmatic_objects,
    make_clothing_with_groups,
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


import bpy

print("\n=== STEP 1: Load blend file and set mesh pickers ===")
if _programmatic:
    clear_programmatic_objects()
    body = make_icosphere("ECF_Body", radius=1.0)
    cloth_obj = make_clothing_with_groups(
        "ECF_Clothing",
        radius=1.1,
        group_names=("StableGroupA", "StableGroupB"),
    )
    print("[INFO] programmatic geometry: ECF_Body, ECF_Clothing")
else:
    bpy.ops.wm.open_mainfile(filepath=BLEND_PATH)
    cloth_obj = bpy.data.objects[CLOTHING_NAME]
    body = bpy.data.objects[BODY_NAME]

_assert_true(body.name in bpy.data.objects, f"{body.name!r} exists in scene")
_assert_true(cloth_obj.name in bpy.data.objects, f"{cloth_obj.name!r} exists in scene")

p = bpy.context.scene.efit_props
p.body_obj = body
p.clothing_obj = cloth_obj

_assert_equal(p.body_obj.name, body.name, "body_obj set")
_assert_equal(p.clothing_obj.name, cloth_obj.name, "clothing_obj set")

vg_names = [vg.name for vg in cloth_obj.vertex_groups]
_assert_true(len(vg_names) >= 2, f"clothing mesh has at least 2 vertex groups (found {len(vg_names)}): {vg_names}")

vg_anchor = vg_names[0]
vg_second = vg_names[1]

print("\n=== STEP 2: offset_groups — stability across vertex group addition ===")

p.offset_groups.clear()
og = p.offset_groups.add()
og.group_name = vg_anchor
_assert_equal(og.group_name, vg_anchor, "STEP 2: offset_groups[0].group_name set to anchor")

new_vg_name = "_efit_regression_drift_test_"
new_vg = cloth_obj.vertex_groups.new(name=new_vg_name)
_assert_true(new_vg_name in [vg.name for vg in cloth_obj.vertex_groups], "STEP 2: new vertex group added to mesh")

_assert_equal(og.group_name, vg_anchor, f"STEP 2: offset_groups[0].group_name stable after adding '{new_vg_name}'")

cloth_obj.vertex_groups.remove(new_vg)
_assert_equal(og.group_name, vg_anchor, "STEP 2: offset_groups[0].group_name stable after removing new group")

og2 = p.offset_groups.add()
og2.group_name = vg_second
new_vg2 = cloth_obj.vertex_groups.new(name="_efit_regression_drift2_")
_assert_equal(og.group_name, vg_anchor, "STEP 2: first entry stable with two entries present")
_assert_equal(og2.group_name, vg_second, "STEP 2: second entry stable with two entries present")
cloth_obj.vertex_groups.remove(cloth_obj.vertex_groups[new_vg2.name])

p.offset_groups.clear()

print("\n=== STEP 3: exclusive_groups — stability across vertex group addition ===")

p.exclusive_groups.clear()
eg = p.exclusive_groups.add()
eg.group_name = vg_anchor
_assert_equal(eg.group_name, vg_anchor, "STEP 3: exclusive_groups[0].group_name set to anchor")

new_vg3 = cloth_obj.vertex_groups.new(name="_efit_regression_excl_")
_assert_equal(eg.group_name, vg_anchor, "STEP 3: exclusive_groups[0].group_name stable after adding new group")
cloth_obj.vertex_groups.remove(cloth_obj.vertex_groups[new_vg3.name])
_assert_equal(eg.group_name, vg_anchor, "STEP 3: exclusive_groups[0].group_name stable after removing new group")

p.exclusive_groups.clear()

print("\n=== STEP 4: proximity_groups — stability across vertex group addition ===")

p.proximity_groups.clear()
pg = p.proximity_groups.add()
pg.group_name = vg_anchor
_assert_equal(pg.group_name, vg_anchor, "STEP 4: proximity_groups[0].group_name set to anchor")

new_vg4 = cloth_obj.vertex_groups.new(name="_efit_regression_prox_")
_assert_equal(pg.group_name, vg_anchor, "STEP 4: proximity_groups[0].group_name stable after adding new group")
cloth_obj.vertex_groups.remove(cloth_obj.vertex_groups[new_vg4.name])
_assert_equal(pg.group_name, vg_anchor, "STEP 4: proximity_groups[0].group_name stable after removing new group")

p.proximity_groups.clear()

print("\n=== STEP 5: preserve_group — stability across vertex group addition ===")

p.preserve_group = vg_anchor
_assert_equal(p.preserve_group, vg_anchor, "STEP 5: preserve_group set to anchor")

new_vg5 = cloth_obj.vertex_groups.new(name="_efit_regression_pres_")
_assert_equal(p.preserve_group, vg_anchor, "STEP 5: preserve_group stable after adding new group")
cloth_obj.vertex_groups.remove(cloth_obj.vertex_groups[new_vg5.name])
_assert_equal(p.preserve_group, vg_anchor, "STEP 5: preserve_group stable after removing new group")

p.preserve_group = ""

print("\n=== STEP 6: empty group_name resolves correctly ===")
from elastic_fit.properties import _resolve_vg_name

p.offset_groups.clear()
og_blank = p.offset_groups.add()
og_blank.group_name = ""
_assert_equal(_resolve_vg_name(og_blank.group_name), "", "STEP 6: _resolve_vg_name('') returns empty string")

p.preserve_group = ""
_assert_equal(_resolve_vg_name(p.preserve_group), "", "STEP 6: _resolve_vg_name on unset preserve_group returns empty string")

p.offset_groups.clear()

print("\n=== STEP 7: Deleting a selected vertex group does not retarget the reference ===")
p.offset_groups.clear()
deleted_group = cloth_obj.vertex_groups.new(name="ECF_SelectedGroupToDelete")
surviving_group = cloth_obj.vertex_groups.new(name="ECF_GroupAfterDeleted")
deleted_name = deleted_group.name
surviving_name = surviving_group.name
# A stale index would select the trailing group after the deletion.
trailing_group = cloth_obj.vertex_groups.new(name="ECF_AfterSurvivor")
old_index = surviving_group.index
p.offset_groups.add().group_name = deleted_name
p.offset_groups.add().group_name = surviving_name
p.exclusive_groups.add().group_name = surviving_name
p.proximity_groups.add().group_name = surviving_name
p.preserve_group = surviving_name
cloth_obj.vertex_groups.remove(deleted_group)
_assert_equal(cloth_obj.vertex_groups[old_index].name, trailing_group.name, "STEP 7: the old index now points to a different group")
_assert_equal(_resolve_vg_name(p.offset_groups[0].group_name), deleted_name, "STEP 7: the reference retains the deleted group's name")
_assert_equal(p.offset_groups[1].group_name, surviving_name, "STEP 7: Offset keeps the selected group after an earlier deletion")
_assert_equal(p.exclusive_groups[0].group_name, surviving_name, "STEP 7: Exclusive keeps the selected group after an earlier deletion")
_assert_equal(p.proximity_groups[0].group_name, surviving_name, "STEP 7: Proximity keeps the selected group after an earlier deletion")
_assert_equal(p.preserve_group, surviving_name, "STEP 7: Preserve keeps the selected group after an earlier deletion")
p.offset_groups.clear()
p.exclusive_groups.clear()
p.proximity_groups.clear()
p.preserve_group = ""
cloth_obj.vertex_groups.remove(surviving_group)
cloth_obj.vertex_groups.remove(trailing_group)

if _programmatic:
    print("\n=== STEP 8: The selected name includes its leading space ===")
    cloth_obj.vertex_groups.new(name="Cuff").add([0], 1.0, "REPLACE")
    spaced = cloth_obj.vertex_groups.new(name=" Cuff")
    spaced.add([1], 1.0, "REPLACE")
    entry = p.offset_groups.add()
    entry.group_name = spaced.name
    entry.influence = 200
    p.fit_amount = 0
    p.offset = 0.02
    p.smooth_iterations = 0
    p.proxy_triangles = 10000
    original = [v.co.copy() for v in cloth_obj.data.vertices]
    _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, "Fit accepts a group with a leading space")
    _assert_equal(cloth_obj.data.vertices[0].co, original[0], "Offset leaves the similarly named group alone")
    _assert_true(abs((cloth_obj.data.vertices[1].co - original[1]).length - p.offset) < 1e-6, "Offset moves the exact group chosen")
    bpy.ops.efit.preview_cancel()

print("@@ECF_COMPLETE@@ suite_vg_stability.py")

sys.exit(0 if _failed == 0 else 1)
