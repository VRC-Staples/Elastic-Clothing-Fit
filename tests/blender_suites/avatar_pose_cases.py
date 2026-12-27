"""Exercise avatar poses on a translated, scaled rig with two differently bound meshes."""

from contextlib import ExitStack
from functools import partial
from math import pi
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

from elastic_fit import avatar_pose


def _link(cleanup, data):
    obj = bpy.data.objects.new(data.name, data)
    cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _select(obj):
    for item in bpy.context.selected_objects:
        item.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _armature(cleanup):
    armature = bpy.data.armatures.new("Pose rig")
    cleanup.callback(bpy.data.armatures.remove, armature)
    rig = _link(cleanup, armature)
    rig.location = (1, 2, 3)
    rig.scale = (2, 1, 1)
    _select(rig)
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    bone = armature.edit_bones.new("Arm")
    bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}
    rig.pose.bones["Arm"].rotation_mode = "XYZ"
    return rig


def _fixture(cleanup):
    rig = _armature(cleanup)

    def panel(name):
        mesh = bpy.data.meshes.new(name)
        cleanup.callback(bpy.data.meshes.remove, mesh)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = _link(cleanup, mesh)
        obj.location = (0.5, 0.25, 0)
        obj.scale = (1, 0.5, 1)
        obj.modifiers.new("Skin", "ARMATURE").object = rig
        obj.vertex_groups.new(name="Arm").add([0, 1], 1.0, "REPLACE")
        return obj

    coat, trim = panel("Coat"), panel("Trim")
    coat.parent = rig
    coat.shape_key_add(name="Basis", from_mix=False)
    lift = coat.shape_key_add(name="Lift", from_mix=False)
    lift.data[0].co.x += 0.5
    lift.value = 0.5
    fold = coat.shape_key_add(name="Fold", from_mix=False)
    fold.relative_key = lift
    fold.data[0].co = (0.5, 0.5, 0)
    fold.value = 0.25
    coat.active_shape_key_index = 2
    bpy.context.view_layer.update()
    return rig, coat, trim


def _world(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices])


def _same(actual, expected):
    np.testing.assert_allclose(actual, expected, rtol=0, atol=2e-6)


def _pose(rig, coat, trim):
    idle = _world(coat)
    bone = rig.pose.bones["Arm"]
    bone.location.x = 0.5
    _select(coat)
    assert bpy.ops.efit.start_pose(reset=False) == {"FINISHED"}
    assert bpy.context.mode == "POSE" and bpy.context.active_object == rig
    _same(_world(coat)[0], idle[0] + (1, 0, 0))
    assert bpy.ops.efit.stop_pose(reset=False) == {"FINISHED"}
    assert bpy.context.mode == "OBJECT"
    _same(_world(coat)[0], idle[0] + (1, 0, 0))
    assert bpy.ops.efit.start_pose(reset=True) == {"FINISHED"}
    _same(_world(coat), idle)
    bone.rotation_euler.z = pi / 2
    pose = _world(coat), _world(trim)
    _same(pose[0][0], (1 - 2 * (0.25 + 0.5 * 0.125), 2 + 0.75, 3))
    _same(pose[0][2], idle[2])
    assert bpy.ops.efit.pose_to_shape_key(name="Reach") == {"FINISHED"}
    _same(_world(coat), pose[0])
    assert bpy.ops.efit.stop_pose(reset=True) == {"FINISHED"}
    _same(_world(coat), idle)
    for obj, expected in zip((coat, trim), pose):
        reach = obj.data.shape_keys.key_blocks["Reach"]
        reach.value = 1
        _same(_world(obj), expected)
        reach.value = 0
    assert bpy.ops.efit.start_pose(reset=False) == {"FINISHED"}
    bone.rotation_euler.z = -pi / 2
    bone.location = (0, 0.5, 0.25)
    current = _world(coat), _world(trim)
    keys = coat.data.shape_keys.key_blocks
    keys["Lift"].value, keys["Fold"].value = 1.0, 0
    lifted = _world(coat)
    keys["Lift"].value, keys["Fold"].value = 0.5, 0.25
    trim.data.shape_keys.key_blocks["Reach"].value = 1
    reach_pose = _world(trim)
    trim.data.shape_keys.key_blocks["Reach"].value = 0
    assert bpy.ops.efit.pose_to_rest() == {"FINISHED"}
    assert bpy.context.mode == "OBJECT"
    _same(rig.data.bones["Arm"].head_local, (0, 0.5, 0.25))
    _same(rig.data.bones["Arm"].tail_local, (1, 0.5, 0.25))
    for obj, expected in zip((coat, trim), current):
        _same(_world(obj), expected)
        assert obj.modifiers["Skin"].object == rig
        _same([v.co[:] for v in obj.data.vertices], [p.co[:] for p in obj.data.shape_keys.reference_key.data])
    assert keys["Fold"].relative_key == keys["Lift"] and keys["Fold"].value == 0.25
    keys["Lift"].value, keys["Fold"].value = 1.0, 0
    _same(_world(coat), lifted)
    trim.data.shape_keys.key_blocks["Reach"].value = 1
    _same(_world(trim), reach_pose)
    rig.pose.bones["Arm"].location.z = 1
    _same(_world(coat)[0], lifted[0] + (0, 0, 1))
    _same(_world(coat)[2], lifted[2])


def _bendy_pose(rig, coat, trim):
    rig.data.bones["Arm"].bbone_segments = 6
    bone = rig.pose.bones["Arm"]
    bend = {
        "bbone_curveinx": 0.4, "bbone_curveinz": -0.2,
        "bbone_curveoutx": -0.3, "bbone_curveoutz": 0.1,
        "bbone_rollin": 0.25, "bbone_rollout": -0.5,
        "bbone_easein": 0.2, "bbone_easeout": -0.3,
        "bbone_scalein": (1.25, 0.75, 1.5), "bbone_scaleout": (0.5, 1.25, 0.75),
    }

    def apply_bend():
        for channel, value in bend.items():
            setattr(bone, channel, value)

    def check_pose(expected, *, bent):
        for channel, value in bend.items():
            neutral = (1, 1, 1) if isinstance(value, tuple) else 0
            _same(getattr(bone, channel), value if bent else neutral)
        _same(_world(coat), expected)

    idle = _world(coat)
    apply_bend()
    posed = _world(coat), _world(trim)
    assert not np.allclose(posed[0], idle)
    assert bpy.ops.efit.start_pose(reset=False) == {"FINISHED"}
    check_pose(posed[0], bent=True)
    assert bpy.ops.efit.stop_pose(reset=False) == {"FINISHED"}
    check_pose(posed[0], bent=True)
    assert bpy.ops.efit.start_pose(reset=True) == {"FINISHED"}
    check_pose(idle, bent=False)
    apply_bend()
    assert bpy.ops.efit.pose_to_rest() == {"CANCELLED"}  # Segmented deformation with expressions.
    assert bpy.context.mode == "POSE"
    check_pose(posed[0], bent=True)
    assert bpy.ops.efit.pose_to_shape_key(name="Bend") == {"FINISHED"}
    assert bpy.ops.efit.stop_pose(reset=True) == {"FINISHED"}
    check_pose(idle, bent=False)
    for obj, expected in zip((coat, trim), posed):
        obj.data.shape_keys.key_blocks["Bend"].value = 1
        _same(_world(obj), expected)


def _basis(coat):
    _select(coat)
    keys = coat.data.shape_keys.key_blocks
    mask = coat.vertex_groups.new(name="Shoulder")
    mask.add([0], 0.5, "REPLACE")
    lift = keys["Lift"]
    lift.vertex_group = mask.name
    lift.value = 0.0
    rest = _world(coat)
    lift.value = 0.5
    target = _world(coat)
    _same(target[0] - rest[0], (0.25, 0, 0))
    assert bpy.ops.efit.shape_key_to_basis(key_name="Missing") == {"CANCELLED"}
    assert coat.active_shape_key == keys["Fold"]
    assert bpy.ops.efit.shape_key_to_basis(key_name="Lift") == {"FINISHED"}
    reverse = keys["Lift - Reverted"]
    assert keys["Fold"].relative_key == reverse
    _same(_world(coat), target)
    _same(coat.data.vertices[0].co, (0.125, 0, 0))
    reverse.value = 1
    _same(_world(coat), rest)
    reverse.value = 0
    assert bpy.ops.efit.shape_key_to_basis() == {"FINISHED"}
    _same(_world(coat), rest)
    assert keys["Fold"].relative_key == keys["Lift"]
    coat.active_shape_key_index = 2
    keys["Fold"].value = 1
    folded = _world(coat)
    keys["Fold"].value = 0
    flat = _world(coat)
    assert bpy.ops.efit.shape_key_to_basis() == {"FINISHED"}
    _same(_world(coat), folded)
    keys["Fold - Reverted"].value = 1
    _same(_world(coat), flat)


def _rest_from_mesh(rig, coat, trim):
    _select(trim)
    rig.pose.bones["Arm"].location.z = 0.5
    trim.modifiers.new("Thickness", "SOLIDIFY").thickness = 0.125
    posed = _world(trim), _world(coat)
    assert bpy.ops.efit.pose_to_rest() == {"FINISHED"}
    assert trim.data.shape_keys is None
    _same(trim.data.vertices[0].co, (0, 0, 0.5))
    _same(trim.data.vertices[2].co, (0, 1, 0))
    _same(_world(trim), posed[0])
    _same(_world(coat), posed[1])


def _rest_exit_failure(rig, coat, trim, *, raises):
    _select(coat)
    bone = rig.pose.bones["Arm"]
    bone.rotation_euler.z = -pi / 2
    bone.location.z = 0.5
    keys = coat.data.shape_keys.key_blocks
    posed = _world(coat), _world(trim)
    keys["Lift"].value, keys["Fold"].value = 1.0, 0
    lifted = _world(coat)
    keys["Lift"].value, keys["Fold"].value = 0.5, 0.25

    bone_tail = (1, 0, 0.5)
    exit_attempts = 0
    mode_set = bpy.ops.object.mode_set

    def fail_exit(*, mode):
        nonlocal exit_attempts
        if mode != "OBJECT":
            return mode_set(mode=mode)
        assert bpy.context.mode == "POSE"
        _same(rig.data.bones["Arm"].tail_local, bone_tail)
        exit_attempts += 1
        if raises:
            raise RuntimeError("Injected failure leaving Pose Mode")
        return {"CANCELLED"}

    # Forward the real pose-entry and armature-apply operators. Only the
    # final mode switch fails, after Blender has installed the new rest bones.
    ops = SimpleNamespace(object=SimpleNamespace(mode_set=fail_exit), pose=bpy.ops.pose)
    with patch.object(avatar_pose, "bpy", SimpleNamespace(data=bpy.data, ops=ops)):
        assert bpy.ops.efit.pose_to_rest() == {"FINISHED"}

    assert exit_attempts == 1
    assert bpy.context.mode == "POSE" and bpy.context.active_object == rig
    assert set(bpy.context.selected_objects) == {rig}
    _same(rig.data.bones["Arm"].head_local, (0, 0, 0.5))
    _same(rig.data.bones["Arm"].tail_local, bone_tail)
    _same(rig.pose.bones["Arm"].matrix_basis, np.eye(4))

    # The two weighted vertices rotate and rise in each mesh's own frame;
    # the unweighted third vertex stays put, including in the raw key blocks.
    basis = [(-0.25, -1.5, 0.5), (-0.25, -3.5, 0.5), (0, 1, 0)]
    _same([v.co[:] for v in coat.data.vertices], basis)
    _same([v.co[:] for v in trim.data.vertices], [(-3, 4, 0.5), (-3, 3, 0.5), (0, 1, 0)])
    for name, first in (("Basis", basis[0]), ("Lift", (-0.25, -2.5, 0.5)), ("Fold", (0, -2.5, 0.5))):
        _same([p.co[:] for p in keys[name].data], [first, *basis[1:]])
    assert keys["Fold"].relative_key == keys["Lift"] and coat.active_shape_key == keys["Fold"]
    assert (keys["Lift"].value, keys["Fold"].value) == (0.5, 0.25)
    assert trim.data.shape_keys is None
    for obj, expected in zip((coat, trim), posed):
        assert obj.modifiers["Skin"].object == rig
        _same(_world(obj), expected)
    keys["Lift"].value, keys["Fold"].value = 1.0, 0
    _same(_world(coat), lifted)


def _unsupported_rigs(cleanup, rig, coat, trim):
    other = _armature(cleanup)
    _select(rig)
    bone = rig.pose.bones["Arm"]
    bone.location.y = 0.5
    other.pose.bones["Arm"].location.z = 1
    ordinary = _world(coat), _world(trim)

    def reject():
        posed = _world(coat), _world(trim)
        assert not np.allclose(posed, ordinary)
        raw = [[v.co[:] for v in obj.data.vertices] for obj in (coat, trim)]
        keys = coat.data.shape_keys.key_blocks
        expressions = [[point.co[:] for point in key.data] for key in keys]
        assert bpy.ops.efit.pose_to_shape_key(name="Unsupported") == {"CANCELLED"}
        assert bpy.ops.efit.pose_to_rest() == {"CANCELLED"}
        assert bpy.context.mode == "OBJECT" and bpy.context.active_object == rig
        _same(rig.data.bones["Arm"].head_local, (0, 0, 0))
        _same(rig.data.bones["Arm"].tail_local, (0, 1, 0))
        _same(bone.location.y, 0.5)
        assert trim.data.shape_keys is None
        _same([[point.co[:] for point in key.data] for key in keys], expressions)
        for obj, original, expected in zip((coat, trim), raw, posed):
            _same([v.co[:] for v in obj.data.vertices], original)
            _same(_world(obj), expected)

    for owner in (bone, rig):
        constraint = owner.constraints.new("LIMIT_LOCATION")
        constraint.owner_space = "LOCAL" if owner == bone else "WORLD"
        constraint.use_min_z = True
        constraint.min_z = 4
        reject()
        owner.constraints.remove(constraint)

    driver = bone.driver_add("location", 2)
    driver.driver.expression = "0.75"
    reject()
    bone.driver_remove("location", 2)
    bone.location.z = 0

    # A driver on the Key ID changes the expression mix when the bone
    # resets. A key baked from the posed mix would no longer reconstruct it.
    lift = coat.data.shape_keys.key_blocks["Lift"]
    driver = lift.driver_add("value").driver
    driver.type = "AVERAGE"
    target = driver.variables.new().targets[0]
    target.id = rig
    target.data_path = 'pose.bones["Arm"].location[0]'
    bone.location.x = 0.75
    reject()
    lift.driver_remove("value")
    lift.value = 0.5
    bone.location.x = 0

    trim.parent = rig
    trim.parent_type = "BONE"
    trim.parent_bone = "Arm"
    reject()
    trim.parent = None
    trim.parent_type = "OBJECT"

    mask = trim.vertex_groups.new(name="Blend")
    mask.add([0, 1], 0.5, "REPLACE")
    second = trim.modifiers.new("Other rig", "ARMATURE")
    second.object = other
    second.vertex_group = mask.name
    second.use_multi_modifier = True
    reject()
    trim.modifiers.remove(second)
    bone.location.y = 0


def _short_pose(rig, coat, trim):
    _select(trim)
    bone = rig.pose.bones["Arm"]
    keys = coat.data.shape_keys.key_blocks
    raw = [v.co[:] for obj in (coat, trim) for v in obj.data.vertices]
    expressions = [p.co[:] for key in keys for p in key.data]
    for scale in (1e-6, 1e-7):
        bone.scale.y = scale
        before = bone.scale[:]
        assert bpy.ops.efit.pose_to_rest() == {"CANCELLED"}
        assert bpy.context.active_object == trim and bpy.context.mode == "OBJECT"
        assert rig.data.bones["Arm"].tail_local[:] == (0, 1, 0)
        assert rig.pose.bones["Arm"].scale[:] == before
        assert [v.co[:] for obj in (coat, trim) for v in obj.data.vertices] == raw
        assert [p.co[:] for key in keys for p in key.data] == expressions
    # A tiny transverse scale does not shorten the bone.
    bone.scale = (1e-7, 1, 1)
    assert bpy.ops.efit.pose_to_rest() == {"FINISHED"}
    _same(rig.data.bones["Arm"].tail_local, (0, 1, 0))


def _guards(rig, coat, trim):
    _select(trim)
    rig.pose.bones["Arm"].location.y = 0.5
    before = _world(coat), _world(trim)
    assert bpy.ops.efit.pose_to_shape_key(name="Fold") == {"CANCELLED"}
    assert trim.data.shape_keys is None
    duplicate = trim.copy()
    try:
        bpy.context.scene.collection.objects.link(duplicate)
        bpy.context.view_layer.update()
        selected = set(bpy.context.selected_objects)
        assert bpy.ops.efit.pose_to_rest() == {"CANCELLED"}
        assert bpy.context.active_object == trim and set(bpy.context.selected_objects) == selected
        assert bpy.context.mode == "OBJECT"
        _same(rig.data.bones["Arm"].head_local, (0, 0, 0))
        _same(_world(coat), before[0])
        _same(_world(trim), before[1])
    finally:
        bpy.data.objects.remove(duplicate, do_unlink=True)
        rig.pose.bones["Arm"].location.y = 0


def _rollback(rig, coat, trim):
    _select(coat)
    bone = rig.pose.bones["Arm"]
    bone.location.z = 0.75
    bone.rotation_euler.z = 0.5
    bone.bbone_curveinx = 0.25
    lift = coat.data.shape_keys.key_blocks["Lift"]
    lift.slider_min, lift.slider_max = -0.5, 2.0
    lift.value = 1.25
    lift.mute = True

    def state():
        keys = coat.data.shape_keys.key_blocks
        return (
            bpy.context.mode, bpy.context.active_object, set(bpy.context.selected_objects),
            rig.data.pose_position, rig.data.bones["Arm"].head_local[:], rig.data.bones["Arm"].tail_local[:],
            bone.location[:], bone.rotation_euler[:], bone.bbone_curveinx,
            [[v.co[:] for v in obj.data.vertices] for obj in (coat, trim)],
            trim.data.shape_keys, coat.active_shape_key_index, coat.show_only_shape_key,
            [(key.name, key.slider_min, key.slider_max, key.value, key.mute, [p.co[:] for p in key.data]) for key in keys],
        )

    update = avatar_pose._update

    def reject_after_writes(operation, count, **kwargs):
        def fail(obj):
            nonlocal count
            update(obj)
            count -= 1
            if count == 0:
                raise RuntimeError("Failed after writing the mesh")

        before = state()
        posed = _world(coat), _world(trim)
        with patch.object(avatar_pose, "_update", fail):
            assert operation(**kwargs) == {"CANCELLED"}
        assert count <= 0, "The operation stopped before the injected write failure"
        assert state() == before
        _same(_world(coat), posed[0])
        _same(_world(trim), posed[1])

    reject_after_writes(bpy.ops.efit.pose_to_rest, 2)
    reject_after_writes(bpy.ops.efit.pose_to_shape_key, 2, name="Reach")
    coat.show_only_shape_key = True
    reject_after_writes(bpy.ops.efit.shape_key_to_basis, 1, key_name="Lift")

    reset = avatar_pose._reset

    def fail_reset(*args):
        reset(*args)
        raise RuntimeError("Failed after resetting pose channels")

    rig.data.pose_position = "REST"
    before = state()
    with patch.object(avatar_pose, "_reset", fail_reset):
        assert bpy.ops.efit.start_pose(reset=True) == {"CANCELLED"}
    assert state() == before
    assert bpy.ops.efit.start_pose(reset=False) == {"FINISHED"}
    before = state()
    with patch.object(avatar_pose, "_reset", fail_reset):
        assert bpy.ops.efit.stop_pose(reset=True) == {"CANCELLED"}
    assert state() == before


def check():
    original = bpy.context.active_object
    selected = bpy.context.selected_objects
    try:
        with ExitStack() as cleanup:
            rig, coat, trim = _fixture(cleanup)
            try:
                _guards(rig, coat, trim)
                _unsupported_rigs(cleanup, rig, coat, trim)
                _pose(rig, coat, trim)
            finally:
                if bpy.context.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
        for case in (_short_pose, _bendy_pose, _rollback,
                     partial(_rest_exit_failure, raises=False), partial(_rest_exit_failure, raises=True)):
            with ExitStack() as cleanup:
                try:
                    case(*_fixture(cleanup))
                finally:
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
        with ExitStack() as cleanup:
            rig, coat, trim = _fixture(cleanup)
            _basis(coat)
            _rest_from_mesh(rig, coat, trim)
    finally:
        bpy.context.view_layer.objects.active = original
        for obj in selected:
            obj.select_set(True)
