"""Check generated expression keys, eye pivots and evaluated deformation on a disposable face."""

from contextlib import ExitStack
from unittest.mock import patch

import bpy
from mathutils import Matrix
import numpy as np

from elastic_fit import avatar_face


def _select(obj):
    for item in bpy.context.selected_objects:
        item.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _object(cleanup, data):
    obj = bpy.data.objects.new(data.name, data)
    cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
    bpy.context.scene.collection.objects.link(obj)
    _select(obj)
    return obj


def _face(cleanup):
    mesh = bpy.data.meshes.new("Face")
    cleanup.callback(bpy.data.meshes.remove, mesh)
    # The eyes point toward -Y. The two triangles are mirrored across X.
    mesh.from_pydata([(side * x, y, 0) for side in (1, -1) for x, y in ((1, -1), (1, -3), (2, -2))],
                     [], [(0, 1, 2), (3, 5, 4)])
    obj = _object(cleanup, mesh)
    obj.location = (4, 0, 2)
    obj.scale = (2, 1, 1)
    return obj


def _skin(cleanup, obj):
    armature = bpy.data.armatures.new("Face bones")
    cleanup.callback(bpy.data.armatures.remove, armature)
    rig = _object(cleanup, armature)
    rig.location = (4, 0, 0)
    rig.scale = (1, 2, 1)
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    try:
        head = armature.edit_bones.new("Head")
        head.head, head.tail = (0, 0, 1), (0, 0, 3)
        for name, x in (("Eye.L", 2), ("Eye.R", -2)):
            eye = armature.edit_bones.new(name)
            eye.head, eye.tail = (x, 0, 2), (x, 0, 2.5)
            eye.parent = head
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    for name, start in (("Eye.L", 0), ("Eye.R", 3)):
        group = obj.vertex_groups.new(name=name)
        group.add([start], 1, "REPLACE")
        group.add([start + 1], 0.5, "REPLACE")
    obj.vertex_groups.new(name="Head").add([1, 4], 0.5, "REPLACE")
    _select(obj)
    return rig


def _expressions(obj):
    obj.shape_key_add(name="Basis", from_mix=False)
    smile = obj.shape_key_add(name="Smile", from_mix=False)
    smile.data[0].co.z = 1
    smile.value = 0.25
    for name, axis in (("A", 0), ("OH", 1), ("CH", 2)):
        key = obj.shape_key_add(name=name, from_mix=False)
        key.relative_key = smile
        key.data[0].co = smile.data[0].co
        key.data[0].co[axis] += 1
    keys = obj.data.shape_keys.key_blocks
    keys["A"].vertex_group = "Lip mask"
    obj.vertex_groups.new(name="Lip mask").add([0], 0.5, "REPLACE")
    keys["OH"].mute = True
    keys["CH"].slider_max = 2
    keys["CH"].value = 1.25
    for name, index, z in (("Blink.L", 2, -1), ("Blink.R", 5, -1), ("LowerLid.L", 2, 0.5), ("LowerLid.R", 5, 0.5)):
        obj.shape_key_add(name=name, from_mix=False).data[index].co.z = z
    obj.active_shape_key_index = 2
    return keys


def _evaluated(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices])


def _same(actual, expected):
    np.testing.assert_allclose(actual, expected, atol=2e-6, rtol=0)


def _visemes(obj):
    keys = _expressions(obj)
    original = _evaluated(obj)
    obj.show_only_shape_key = True
    assert bpy.ops.efit.create_visemes(intensity=2) == {"FINISHED"}
    assert obj.show_only_shape_key and obj.active_shape_key_index == 2
    obj.show_only_shape_key = False
    # With intensity 2, the mask halves only A. Each axis independently
    # identifies a source. Smile is relative context, not part of the sound.
    expected = {
        "sil": (0.0002, 0, 0.0004), "pp": (0.0004, 0.0008, 0), "ff": (0.2, 0, 0.8),
        "th": (0.4, 0.3, 0), "dd": (0.3, 0, 1.4), "kk": (0.7, 0, 0.8),
        "ch": (0, 0, 1.9992), "ss": (0, 0, 1.6), "nn": (0.2, 0, 1.4),
        "rr": (0, 0.6, 1), "aa": (0.9998, 0, 0), "e": (0, 0.6, 1.4),
        "ih": (0.5, 0, 0.4), "oh": (0.2, 1.6, 0), "ou": (0, 1.9988, 0),
    }
    for sound, displacement in expected.items():
        key = keys["vrc.v_" + sound]
        assert key.relative_key == keys[0] and key.value == 0 and not key.vertex_group
        _same(key.data[0].co - keys[0].data[0].co, displacement)
        _same(key.data[1].co, keys[0].data[1].co)
    assert keys["CH"].slider_max == 2 and keys["CH"].value == 1.25 and keys["OH"].mute
    assert keys["A"].relative_key == keys["Smile"] and keys["A"].vertex_group == "Lip mask"
    _same(_evaluated(obj), original)
    keys["vrc.v_oh"].value = 1
    _same((_evaluated(obj) - original)[0], (0.4, 1.6, 0))
    assert bpy.ops.efit.create_visemes() == {"CANCELLED"}
    assert keys["vrc.v_oh"].value == 1


def _tracking(cleanup, obj):
    rig = _skin(cleanup, obj)
    keys = _expressions(obj)
    rig.select_set(True)
    before = _evaluated(obj)
    group_index = obj.vertex_groups.active_index
    assert bpy.ops.efit.create_eye_tracking(movement_speed=0) == {"FINISHED"}
    assert bpy.context.active_object == obj and set(bpy.context.selected_objects) == {obj, rig}
    assert obj.vertex_groups.active_index == group_index
    _same(_evaluated(obj), before)
    for name, source, x, start in (("LeftEye", "Eye.L", 2, 0), ("RightEye", "Eye.R", -2, 3)):
        bone = rig.data.bones[name]
        assert bone.use_deform and bone.parent.name == "Head" and not bone.use_connect
        assert not rig.data.bones[source].use_deform
        # The 1:0.5 weighted center is y=-5/3 in mesh space and -5/6 in rig space.
        _same(bone.head_local, (x, -5 / 6, 2))
        for group in (name, source):
            assert obj.vertex_groups[group].weight(start + 1) == 0.5
    assert bpy.ops.efit.adjust_eyes(movement_speed=1) == {"FINISHED"}
    _same(rig.data.bones["LeftEye"].head_local, (2, 0, 2))
    _same(rig.data.bones["RightEye"].head_local, (-2, 0, 2))
    keys["vrc.blink_left"].value = 0.125
    pose = rig.pose.bones["RightEye"]
    pose.location.y = 0.125
    pose.rotation_quaternion = (0.8, 0.6, 0, 0)
    original = _evaluated(obj)
    assert bpy.ops.efit.test_eye_tracking(yaw=90, blink=0.5, lowerlid=0.25, iris_height=0.25) == {"FINISHED"}
    world = _evaluated(obj)
    # A quarter turn maps -Y to X. A half-weight vertex travels only half
    # that distance when blended with Head. A duplicate skin would dilute it.
    _same(world[3], (2.5, 0, 2.25))
    _same(world[4], (2.75, -1.5, 2.125))
    _same(world[[2, 5]] - before[[2, 5]], ((0, 0, -0.375), (0, 0, -0.375)))
    assert bpy.ops.efit.adjust_eyes(movement_speed=0.25) == {"CANCELLED"}
    assert bpy.ops.efit.shape_key_to_basis(key_name="vrc.blink_left") == {"CANCELLED"}
    assert bpy.ops.efit.start_pose(reset=True) == {"CANCELLED"}
    assert bpy.ops.efit.pose_to_rest() == {"CANCELLED"}
    assert bpy.context.mode == "OBJECT" and bpy.context.active_object == obj
    _same(_evaluated(obj), world)
    assert bpy.ops.efit.test_eye_tracking(pitch=90) == {"FINISHED"}
    _same(_evaluated(obj)[3], (2, 0, 1.5))
    _select(rig)
    assert bpy.ops.efit.reset_eye_tracking() == {"CANCELLED"}
    _same(_evaluated(obj)[3], (2, 0, 1.5))
    assert keys["vrc.blink_left"].value == 0
    _select(obj)
    assert bpy.ops.efit.reset_eye_tracking() == {"FINISHED"}
    _same(_evaluated(obj), original)
    assert keys["vrc.blink_left"].value == 0.125 and keys["CH"].value == 1.25
    assert bpy.ops.efit.reset_eye_tracking() == {"CANCELLED"}


def _deleted_face(cleanup):
    with ExitStack() as face_cleanup:
        obj = _face(face_cleanup)
        rig = _skin(cleanup, obj)
        _expressions(obj)
        assert bpy.ops.efit.create_eye_tracking() == {"FINISHED"}
        left, right = rig.pose.bones["LeftEye"], rig.pose.bones["RightEye"]
        left.rotation_quaternion = (0.8, 0.6, 0, 0)
        right.rotation_quaternion = (0.8, 0, -0.6, 0)
        left.location.y, right.location.y = 0.125, -0.25

        def pose():
            return [(*bone.rotation_quaternion, *bone.location) for bone in (left, right)]

        original = pose()
        assert bpy.ops.efit.test_eye_tracking(yaw=45, iris_height=0.5, blink=1) == {"FINISHED"}
        tested = pose()
        _select(rig)

    assert bpy.ops.efit.reset_eye_tracking.poll()
    saved = right[avatar_face._EYE_TEST].to_list()
    right[avatar_face._EYE_TEST] = saved[:-1]
    assert bpy.ops.efit.reset_eye_tracking() == {"CANCELLED"}
    _same(pose(), tested)
    right[avatar_face._EYE_TEST] = saved
    assert bpy.ops.efit.reset_eye_tracking() == {"FINISHED"}
    _same(pose(), original)
    assert all(avatar_face._EYE_TEST not in bone for bone in (left, right))


def _independent(cleanup, obj):
    rig = _skin(cleanup, obj)
    assert bpy.ops.efit.create_eye_tracking(blinking=False) == {"FINISHED"}
    assert obj.data.shape_keys is None
    before = _evaluated(obj)
    assert bpy.ops.efit.test_eye_tracking(iris_height=0.5) == {"FINISHED"}
    _same((_evaluated(obj) - before)[0], (0, 0, 0.5))
    assert bpy.ops.efit.reset_eye_tracking() == {"FINISHED"}
    _same(_evaluated(obj), before)
    assert rig.data.bones["LeftEye"].parent.name == "Head"
    lids = _face(cleanup)
    keys = _expressions(lids)
    before = _evaluated(lids)
    assert bpy.ops.efit.create_eye_tracking(movement=False, lowerlid_left="Basis") == {"FINISHED"}
    assert bpy.ops.efit.test_eye_tracking(lowerlid=0.5) == {"FINISHED"}
    _same((_evaluated(lids) - before)[[2, 5]], ((0, 0, 0), (0, 0, 0.25)))
    assert bpy.ops.efit.reset_eye_tracking() == {"FINISHED"}
    assert keys["vrc.lowerlid_right"].value == 0
    lid = keys["vrc.blink_left"]
    lid.slider_max, lid.value = 2, 1.5
    assert bpy.ops.efit.test_eye_tracking(blink=0.75) == {"FINISHED"}
    lid.slider_max = 1
    assert bpy.ops.efit.reset_eye_tracking() == {"CANCELLED"}
    assert lid.value == 0.75
    lid.slider_max = 2
    assert bpy.ops.efit.reset_eye_tracking() == {"FINISHED"}
    assert lid.value == 1.5


def _guards(cleanup, obj):
    rig = _skin(cleanup, obj)
    keys = _expressions(obj)
    original = _evaluated(obj)
    names = list(keys.keys())
    for args in ({"mouth_a": "Basis"}, {"mouth_oh": "Missing"}):
        assert bpy.ops.efit.create_visemes(**args) == {"CANCELLED"}
    obj.data.shape_keys.use_relative = False
    assert bpy.ops.efit.create_visemes() == {"CANCELLED"}
    obj.data.shape_keys.use_relative = True
    assert bpy.ops.efit.create_eye_tracking(eye_left="Missing") == {"CANCELLED"}
    assert bpy.ops.efit.create_eye_tracking(eye_right="Eye.L") == {"CANCELLED"}
    assert list(keys.keys()) == names and obj.active_shape_key_index == 2
    groups = obj.vertex_groups
    other = _face(cleanup)
    other.modifiers.new("Shared rig", "ARMATURE").object = rig
    other.vertex_groups.new(name="Eye.R").add([1], 1, "REPLACE")
    _select(obj)
    assert bpy.ops.efit.create_eye_tracking() == {"CANCELLED"}
    assert rig.data.bones["Eye.R"].use_deform
    other.modifiers.clear()
    conflict = groups.new(name="RightEye")
    conflict.add([0], 0.75, "REPLACE")
    assert bpy.ops.efit.create_eye_tracking() == {"CANCELLED"}
    assert conflict.weight(0) == 0.75
    groups.remove(conflict)
    members = avatar_face._members
    interrupted = False

    def fail_after_first_group(mesh, name):
        nonlocal interrupted
        if name == "Eye.R" and "RightEye" in mesh.vertex_groups:
            interrupted = True
            raise RuntimeError("Interrupted skin transfer")
        return members(mesh, name)

    with patch.object(avatar_face, "_members", fail_after_first_group):
        assert bpy.ops.efit.create_eye_tracking() == {"CANCELLED"}
    assert interrupted and list(keys.keys()) == names and obj.active_shape_key_index == 2
    assert set(rig.data.bones.keys()) == {"Head", "Eye.L", "Eye.R"}
    assert all(b.use_deform for b in rig.data.bones)
    assert set(groups.keys()) == {"Head", "Eye.L", "Eye.R", "Lip mask"}
    _same(_evaluated(obj), original)
    assert bpy.ops.efit.create_eye_tracking() == {"FINISHED"}
    assert bpy.ops.efit.create_eye_tracking() == {"CANCELLED"}


def _short_bones(cleanup, obj):
    rig = _skin(cleanup, obj)
    # Object-mode transform can create bones Blender would discard on
    # leaving Edit Mode. Even unrelated bones must survive a failed setup.
    rig.data.transform(Matrix.Scale(1e-7, 4))
    assert bpy.ops.efit.create_eye_tracking(blinking=False) == {"CANCELLED"}
    assert set(rig.data.bones.keys()) == {"Head", "Eye.L", "Eye.R"}
    assert all(bone.use_deform for bone in rig.data.bones)


def check():
    active, selected = bpy.context.active_object, bpy.context.selected_objects
    try:
        with ExitStack() as cleanup:
            _visemes(_face(cleanup))
        with ExitStack() as cleanup:
            _deleted_face(cleanup)
        for case in (_tracking, _independent, _guards, _short_bones):
            with ExitStack() as cleanup:
                case(cleanup, _face(cleanup))
    finally:
        bpy.context.view_layer.objects.active = active
        for obj in selected:
            obj.select_set(True)
