"""Exercise manual edits on generated armatures and their visible and unselected meshes."""

from contextlib import ExitStack
from unittest.mock import patch

import bpy
import numpy as np

from elastic_fit import avatar_bones


def _link(cleanup, data):
    obj = bpy.data.objects.new(data.name, data)
    bpy.context.scene.collection.objects.link(obj)
    cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
    return obj


def _mesh(cleanup, name, rig=None):
    data = bpy.data.meshes.new(name)
    cleanup.callback(bpy.data.meshes.remove, data)
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = _link(cleanup, data)
    if rig:
        obj.modifiers.new("Skin", "ARMATURE").object = rig
    return obj


def _rig(cleanup):
    data = bpy.data.armatures.new("Hair rig")
    cleanup.callback(bpy.data.armatures.remove, data)
    rig = _link(cleanup, data)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    rig.location = (3, -1, 2)
    rig.scale = (2, 0.5, 1)
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    base = data.edit_bones.new("Head")
    base.head, base.tail = (0, 0, -1), (0, 0, 0)
    for suffix, x in (("L", -1), ("R", 1)):
        parent = base
        for i in range(4):
            bone = data.edit_bones.new(f"Hair{i}.{suffix}")
            bone.head, bone.tail = (x, i, 0), (x, i + 1, 0)
            bone.parent = parent
            bone.use_connect = i > 0
            parent = bone
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}
    return rig


def _world(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices])


def _assign(obj, name, index, value):
    group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    group.add([index], value, "REPLACE")
    return group


def _group(cleanup, rig):
    obj = _mesh(cleanup, "Hair", rig)
    _assign(obj, "Hair1.L", 0, 1.0)
    _assign(obj, "Hair1.R", 1, 1.0)
    bones = rig.data.bones
    rest = {bone.name: bone.matrix_local.copy() for bone in bones}
    assert bpy.ops.efit.create_root_bone(bone_names="Hair0.L,Hair1.L") == {"CANCELLED"}
    assert bpy.ops.efit.create_root_bone(bone_names="Hair0.L, Hair0.R", root_name="Head") == {"CANCELLED"}
    assert set(bones.keys()) == set(rest)
    assert bpy.ops.efit.create_root_bone(bone_names="Hair0.L, Hair0.R", root_name="Hair") == {"FINISHED"}
    assert bones["Hair"].parent == bones["Head"]
    assert {b.name for b in bones["Hair"].children} == {"Hair0.L", "Hair0.R"}
    for name, frame in rest.items():
        np.testing.assert_allclose(bones[name].matrix_local, frame, atol=1e-6)
    idle = _world(obj)
    rig.pose.bones["Hair"].location.x = 0.25
    np.testing.assert_allclose(_world(obj) - idle, [(0.5, 0, 0), (0.5, 0, 0), (0, 0, 0)], atol=1e-6)


def _unused(cleanup, rig):
    left = _mesh(cleanup, "Left", rig)
    right = _mesh(cleanup, "Right", rig)
    right.hide_set(True)
    _assign(left, "Hair1.L", 0, 0.5)
    _assign(left, "Hair2.L", 1, 0.0)
    _assign(right, "Hair1.R", 2, 1e-7)
    _assign(right, "Mask", 1, 0.25)
    clip = _mesh(cleanup, "Clip")
    clip.parent = rig
    clip.parent_type = "BONE"
    clip.parent_bone = "Hair2.R"
    pin = _mesh(cleanup, "Pin")
    follow = pin.constraints.new("COPY_LOCATION")
    follow.target, follow.subtarget = rig, "Hair3.R"
    assert bpy.ops.efit.remove_zero_weight_bones() == {"FINISHED"}
    assert set(rig.data.bones.keys()) == {"Head", "Hair0.L", "Hair1.L", "Hair0.R", "Hair1.R", "Hair2.R", "Hair3.R"}
    assert "Hair2.L" not in left.vertex_groups
    assert right.vertex_groups["Mask"].weight(1) == 0.25
    assert bpy.ops.efit.remove_zero_weight_bones() == {"CANCELLED"}
    pin.constraints.remove(follow)
    assert bpy.ops.efit.remove_zero_weight_bones() == {"FINISHED"}
    assert "Hair3.R" not in rig.data.bones and "Hair2.R" in rig.data.bones
    clip.parent = None
    assert bpy.ops.efit.remove_zero_weight_bones() == {"FINISHED"}
    assert "Hair2.R" not in rig.data.bones and "Hair1.R" in rig.data.bones


def _merge(cleanup, rig):
    first = _mesh(cleanup, "Hair", rig)
    second = _mesh(cleanup, "Tips", rig)
    _assign(first, "Hair0.L", 0, 0.125)
    _assign(first, "Hair1.L", 0, 0.25)
    _assign(first, "Hair2.L", 0, 0.375)
    _assign(first, "Hair2.L", 1, 1.0)
    _assign(first, "Hair0.R", 0, 0.25)
    _assign(second, "Hair2.L", 2, 0.5)
    initial = rig.data.bones["Hair3.L"].matrix_local.copy()
    op = bpy.ops.efit.merge_weights_to_parents
    assert op(bone_names="Head") == {"CANCELLED"}
    rig.pose.bones["Hair1.L"].bbone_curveinx = 0.25
    assert op(bone_names="Hair1.L,Hair2.L") == {"CANCELLED"}
    rig.pose.bones["Hair1.L"].bbone_curveinx = 0
    assert first.vertex_groups["Hair1.L"].weight(0) == 0.25
    rig.data.use_mirror_x = True
    opposite = rig.data.bones["Hair3.R"].matrix_local.copy()
    assert op(bone_names="Hair1.L,Hair2.L") == {"FINISHED"}
    assert "Hair1.L" not in rig.data.bones and "Hair2.L" not in rig.data.bones
    assert rig.data.use_mirror_x and rig.data.bones["Hair3.R"].matrix_local == opposite
    assert rig.data.bones["Hair3.L"].parent.name == "Hair0.L"
    np.testing.assert_allclose(rig.data.bones["Hair3.L"].matrix_local, initial, atol=1e-6)
    for obj in first, second:
        assert "Hair1.L" not in obj.vertex_groups and "Hair2.L" not in obj.vertex_groups
    assert first.vertex_groups["Hair0.L"].weight(0) == 0.75
    assert first.vertex_groups["Hair0.L"].weight(1) == 1.0
    assert first.vertex_groups["Hair0.R"].weight(0) == 0.25
    assert second.vertex_groups["Hair0.L"].weight(2) == 0.5
    idle = _world(first)
    rig.pose.bones["Hair0.L"].location.x = 1.0
    np.testing.assert_allclose(_world(first) - idle, [(1.5, 0, 0), (2, 0, 0), (0, 0, 0)], atol=1e-6)


def _chains(cleanup, rig):
    obj = _mesh(cleanup, "Strands", rig)
    _assign(obj, "Hair1.R", 0, 0.25)
    _assign(obj, "Hair2.R", 0, 0.25)
    _assign(obj, "Hair3.R", 0, 0.5)
    assert bpy.ops.efit.reduce_bone_chains(bone_names="Hair0.R", percentage=50) == {"FINISHED"}
    bones = rig.data.bones
    assert {name for name in bones.keys() if name.endswith(".R")} == {"Hair0.R", "Hair2.R"}
    assert bones["Hair2.R"].parent.name == "Hair0.R"
    assert obj.vertex_groups["Hair0.R"].weight(0) == 0.25
    assert obj.vertex_groups["Hair2.R"].weight(0) == 0.75
    assert bpy.ops.efit.reduce_bone_chains(bone_names="Hair0.L", percentage=100) == {"FINISHED"}
    assert set(bones.keys()) == {"Head", "Hair0.L", "Hair0.R", "Hair2.R"}
    assert bpy.ops.efit.reduce_bone_chains(bone_names="Head", percentage=100) == {"CANCELLED"}


def _constraints(cleanup, rig):
    rig.constraints.new("LIMIT_LOCATION")
    for side in ("L", "R"):
        bone = rig.pose.bones["Hair1." + side]
        bone.constraints.new("LIMIT_ROTATION")
        bone.constraints.new("LIMIT_LOCATION")
    assert bpy.ops.efit.remove_bone_constraints(bone_names="Hair1.L") == {"FINISHED"}
    assert not rig.pose.bones["Hair1.L"].constraints and len(rig.pose.bones["Hair1.R"].constraints) == 2
    assert bpy.ops.efit.remove_bone_constraints() == {"FINISHED"}
    assert not rig.pose.bones["Hair1.R"].constraints and len(rig.constraints) == 1


def _attach(cleanup, rig):
    obj = _mesh(cleanup, "Pin")
    obj.location = (2, -3, 4)
    obj.scale = (1, 2, 3)
    obj.rotation_euler.y = 0.3
    _assign(obj, "Decoration", 2, 0.375)
    obj.shape_key_add(name="Basis")
    lift = obj.shape_key_add(name="Lift")
    lift.data[1].co.z += 0.25
    lift.value = 1.0
    idle = _world(obj)
    attach = bpy.ops.efit.attach_mesh_to_bone
    assert attach(mesh_name=obj.name, bone_name="Hair2.R") == {"FINISHED"}
    assert obj.parent == rig and obj.modifiers[0].object == rig
    assert obj.vertex_groups["Decoration"].weight(2) == 0.375
    assert all(obj.vertex_groups["Hair2.R"].weight(i) == 1.0 for i in range(3))
    np.testing.assert_allclose(_world(obj), idle, atol=2e-6)
    # Half a turn about Z through the joint at world (5, 0, 2).
    rig.pose.bones["Hair2.R"].rotation_quaternion = (0, 0, 0, 1)
    np.testing.assert_allclose(_world(obj), idle * (-1, -1, 1) + (10, 0, 0), atol=2e-6)
    assert attach(mesh_name=obj.name, bone_name="Hair3.R") == {"CANCELLED"}
    assert "Hair3.R" not in obj.vertex_groups and len(obj.modifiers) == 1


def _guards(cleanup, rig):
    obj = _mesh(cleanup, "First", rig)
    other = _mesh(cleanup, "Second", rig)
    _assign(obj, "Hair1.L", 1, 0.25)
    target = _assign(other, "Hair0.L", 1, 0.5)
    source = _assign(other, "Hair1.L", 1, 0.75)
    merge = bpy.ops.efit.merge_weights_to_parents
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    assert target.weight(1) == 0.5 and source.weight(1) == 0.75
    source.add([1], 0.25, "REPLACE")
    target.lock_weight = True
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    target.lock_weight = False
    other.shape_key_add(name="Basis")
    key = other.shape_key_add(name="Clip")
    key.vertex_group = "Hair1.L"
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    key.vertex_group = ""
    driver = key.driver_add("value").driver
    driver.type = "AVERAGE"
    variable = driver.variables.new()
    variable.type = "SINGLE_PROP"
    target_id = variable.targets[0]
    target_id.id_type = "ARMATURE"
    target_id.id = rig.data
    target_id.data_path = 'bones["Hair1.L"].length'
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    assert key.value == 1 and "Hair1.L" in rig.data.bones
    key.driver_remove("value")
    other.modifiers[0].use_bone_envelopes = True
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    other.modifiers[0].use_bone_envelopes = False
    # Losing access to the rig after preparing the two meshes must undo both
    # a new parent group and the addition to an existing parent group.
    with patch.object(avatar_bones, "_edit", side_effect=RuntimeError("Cannot enter Edit Mode")):
        assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    _link(cleanup, other.data)
    assert merge(bone_names="Hair1.L") == {"CANCELLED"}
    assert "Hair0.L" not in obj.vertex_groups and obj.vertex_groups["Hair1.L"].weight(1) == 0.25
    assert rig.data.bones["Hair2.L"].parent.name == "Hair1.L"
    assert target.weight(1) == 0.5 and source.weight(1) == 0.25


def _selection(cleanup, rig):
    assert bpy.ops.efit.merge_weights_to_parents() == {"CANCELLED"}
    assert bpy.ops.object.mode_set(mode="POSE") == {"FINISHED"}
    bpy.ops.pose.select_all(action="DESELECT")
    bone = rig.data.bones["Hair3.R"]
    rig.data.bones.active = bone
    if hasattr(bone, "select"):
        bone.select = True
    else:
        rig.pose.bones[bone.name].select = True
    assert bpy.ops.efit.merge_weights_to_parents() == {"FINISHED"}
    assert bpy.context.mode == "POSE"
    assert "Hair3.R" not in rig.data.bones and "Hair2.R" in rig.data.bones


def check():
    active = bpy.context.active_object
    selected = bpy.context.selected_objects
    for obj in selected:
        obj.select_set(False)
    try:
        for case in (_group, _unused, _merge, _chains, _constraints, _attach, _guards, _selection):
            with ExitStack() as cleanup:
                try:
                    case(cleanup, _rig(cleanup))
                finally:
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        bpy.context.view_layer.objects.active = active
        for obj in selected:
            obj.select_set(True)
