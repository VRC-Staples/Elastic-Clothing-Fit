"""Current-pose checks on a transformed panel, a moving closed box and a real bone."""

from itertools import product
import json
from math import pi

import bpy
import numpy as np

from _programmatic_geometry import make_icosphere
from elastic_fit import fit_session
from elastic_fit.pose_check import EFIT_OT_check_pose


ORIGIN = (2, -1, 1)
HEIGHT = 5 / 64


def _link(name, data):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = ORIGIN
    return obj


def _mesh(name, points, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], faces)
    return _link(name, data)


def _bind(panel):
    rig = _link("Rig", bpy.data.armatures.new("Rig"))
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    for name in ("Sleeve", "Control"):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}
    rig.data.bones["Control"].use_deform = False
    panel.modifiers.new("Skin", "ARMATURE").object = rig
    for name in ("Sleeve", "Control", "Trim"):
        panel.vertex_groups.new(name=name).add([0, 1, 2], 1.0, "REPLACE")
    bone = rig.pose.bones["Sleeve"]
    bone.rotation_mode = "XYZ"
    return bone


def _fixture(rigged, keyed):
    p = bpy.context.scene.efit_props
    p.minimum_clearance = 0.005
    # Mirroring in X reverses world winding. The upper face rises with a key.
    corners = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7)] + [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]
    p.body_obj = body = _mesh("Body", [(x, y, z) for z in (-1, 0) for x, y in corners], faces)
    body.scale.x = -1
    body.shape_key_add(name="Basis")
    raised = body.shape_key_add(name="Lift", from_mix=False)
    for i in range(4, 8):
        raised.data[i].co.z = HEIGHT
    raised.value = 1

    # In both frames the panel ends up horizontal at world height 1 + 1/16.
    # On the rig a world +Z correction has to change local X, not local Z.
    xy = [(-0.25, -0.25), (0.25, -0.25), (0, 0.25)]
    points = [(-0.125, y, x) if rigged else (x, y, 0.125) for x, y in xy]
    p.clothing_obj = cloth = _mesh("Sleeve", points, [(0, 1, 2)])
    cloth.scale = (0.5, 1, 0.25 if rigged else 0.5)
    uv = cloth.data.uv_layers.new(name="Cut")
    uv.data[1].uv = (0.125, 0.75)
    if rigged:
        _bind(cloth).rotation_euler.y = pi / 2
    if keyed:
        cloth.shape_key_add(name="Basis")
        old = cloth.shape_key_add(name="EFit_Pose", from_mix=False)
        old.data[2].co.y += 0.125
        old.value = 0.5
        cloth.active_shape_key_index = 1
    bpy.context.view_layer.update()
    return p, cloth, raised


def _coords(rows):
    return tuple(tuple(v.co) for v in rows)


def _contents(obj):
    keys = obj.data.shape_keys
    return (
        obj.data,
        _coords(obj.data.vertices),
        tuple(tuple(v.uv) for uv in obj.data.uv_layers for v in uv.data),
        tuple((g.name, g.index) for g in obj.vertex_groups),
        tuple(tuple((g.group, g.weight) for g in v.groups) for v in obj.data.vertices),
        tuple((m.type, m.name) for m in obj.modifiers),
        obj.active_shape_key_index,
        keys,
        tuple((key.name, key.value, key.relative_key.name, _coords(key.data)) for key in keys.key_blocks) if keys else (),
    )


def _scene(p):
    return (
        set(bpy.data.objects),
        set(bpy.data.meshes),
        set(bpy.data.shape_keys),
        bpy.context.active_object,
        set(bpy.context.selected_objects),
        bpy.context.mode,
        p.clothing_obj,
        p.body_obj,
        _contents(p.clothing_obj),
        _contents(p.body_obj),
    )


def _world(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([tuple(evaluated.matrix_world @ vertex.co) for vertex in evaluated.data.vertices])


def _report(p):
    messages = []

    class Reporter:
        run = EFIT_OT_check_pose.run

        def report(self, severity, message):
            messages.append((severity, message))

    before = _scene(p)
    assert bpy.ops.efit.check_pose() == {"FINISHED"}
    assert EFIT_OT_check_pose.execute(Reporter(), bpy.context) == {"FINISHED"}
    assert _scene(p) == before, "Check Pose changed geometry, weights, pose or selection"
    (report,) = messages
    return report


def diagnostics():
    p, cloth, raised = _fixture(True, True)
    assert bpy.ops.object.mode_set(mode="POSE") == {"FINISHED"}
    cases = [(0, 0, 0, 0), (0.75, 0, 1, 0), (1, 1, 0, 0), (1, 1, 0, 1)]
    for height, contact, near, missing in cases:
        raised.value = height
        if missing:
            # Neither a positive control-bone weight nor a trim group is a deform weight.
            cloth.vertex_groups["Sleeve"].add([2], 0, "REPLACE")
        severity, message = _report(p)
        assert severity == ({"WARNING"} if contact or near or missing else {"INFO"}), message
        assert f"Clipping or touching: {contact} triangles." in message, message
        assert f"Below clearance only: {near}." in message, message
        assert f"Vertices without deform weights: {missing}." in message, message
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}

    cloth.vertex_groups["Sleeve"].add([2], 1, "REPLACE")
    cloth.vertex_groups["Trim"].remove([0, 1])
    mask = cloth.modifiers[0]
    mask.vertex_group = "Trim"
    for invert, missing in ((False, 2), (True, 1)):
        mask.invert_vertex_group = invert
        assert f"Vertices without deform weights: {missing}." in _report(p)[1]
    other = cloth.modifiers.new("Second skin", "ARMATURE")
    other.object = mask.object
    other.vertex_group = "Trim"
    assert "Vertices without deform weights: 0." in _report(p)[1]
    return len(cases) + 3


def constrained_pose():
    p, cloth, _ = _fixture(True, False)
    bpy.context.view_layer.objects.active = cloth
    cloth.select_set(True)
    p.fit_solver = "CONSTRAINED"
    p.fit_amount = p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.use_proximity_falloff = False
    p.proxy_triangles = 10000
    start = _world(cloth)
    before = set(bpy.data.objects), set(bpy.data.meshes)
    assert bpy.ops.efit.fit() == {"FINISHED"}
    for gap in (0.005, 0.002):
        p.minimum_clearance = gap
        final = _world(cloth)
        np.testing.assert_allclose(final[:, :2], start[:, :2], atol=1e-6, rtol=0)
        np.testing.assert_allclose(final[:, 2], ORIGIN[2] + HEIGHT + gap, atol=5e-6, rtol=0)
    assert bpy.ops.efit.preview_apply() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), final)
    assert before == (set(bpy.data.objects), set(bpy.data.meshes))
    assert bpy.ops.efit.remove() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), start)
    p.fit_solver = "CLASSIC"
    p.fit_amount = 1
    return 1


def wrapped_pose():
    cases = list(product(("CLASSIC", "CONSTRAINED"), (False, True)))
    for solver, hull in cases:
        p, cloth, raised = _fixture(True, False)
        # Both meshes move two units in X. The body is mirrored, so its key
        # moves in -X. The posed panel starts 1/32 above the evaluated lid.
        for row in raised.data:
            row.co.x -= 2
        cloth.modifiers[0].object.pose.bones["Sleeve"].location = (2, 0, 3 / 64)
        bpy.context.view_layer.objects.active = cloth
        cloth.select_set(True)
        p.fit_solver, p.use_proxy_hull = solver, hull
        p.smooth_iterations = p.disp_smooth_passes = 0
        p.post_laplacian = p.use_proximity_falloff = False
        p.proxy_triangles, p.offset, p.fit_amount = 10000, 1 / 32, 0.5
        start = _world(cloth)
        before = _contents(cloth), _contents(p.body_obj), set(bpy.data.meshes), set(bpy.data.shape_keys)

        def check_gap(gap):
            actual = _world(cloth)
            np.testing.assert_allclose(actual[:, :2], start[:, :2], atol=1e-6, rtol=0)
            np.testing.assert_allclose(actual[:, 2], ORIGIN[2] + HEIGHT + gap, atol=1e-6, rtol=0)

        check_gap(1 / 32)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        check_gap(5 / 256)
        # In evaluated clothing space the initial gap is 1/8 and the
        # unattenuated wrap leaves 1/32. The live offset uses the same units.
        p.offset = 1 / 16
        check_gap(3 / 128)
        p.fit_amount = 1
        check_gap(1 / 64)
        p.proximity_mode, p.proximity_curve = "PRE_FIT", "LINEAR"
        p.proximity_start, p.proximity_end = 0, 1 / 4
        p.use_proximity_falloff = True
        check_gap(3 / 128)
        p.proximity_mode = "POST_SHRINKWRAP"
        # The live wrap is 1/16 from the lid, not the starting 1/32.
        # At 75% influence the gap is (1/8 - 3/4 * 1/16) / 4.
        check_gap(5 / 256)
        p.offset = 1 / 32
        check_gap(11 / 1024)
        p.offset = 1 / 16
        check_gap(5 / 256)
        p.use_proximity_falloff = False
        if hull:
            assert bpy.ops.efit.preview_apply() == {"FINISHED"}
            check_gap(1 / 64)
            assert bpy.ops.efit.remove() == {"FINISHED"}
        else:
            assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        assert before == (_contents(cloth), _contents(p.body_obj), set(bpy.data.meshes), set(bpy.data.shape_keys))
        np.testing.assert_array_equal(_world(cloth), start)
    p.fit_solver, p.use_proxy_hull, p.use_proximity_falloff = "CLASSIC", False, False
    return len(cases)


def opposing_bones():
    # Same posed height and normal, but opposite local moves. Mixing the
    # unposed displacements would distort the panel or move the tip away.
    p, cloth, _ = _fixture(False, False)
    _bind(cloth).location.z = 3 / 64
    rig = cloth.modifiers[0].object
    rig.data.bones["Control"].use_deform = True
    tip = rig.pose.bones["Control"]
    tip.rotation_mode = "XYZ"
    tip.rotation_euler.y = pi
    tip.location.z = 11 / 64
    cloth.vertex_groups["Control"].remove([0, 1])
    cloth.vertex_groups["Sleeve"].remove([2])
    bpy.context.view_layer.objects.active = cloth
    cloth.select_set(True)
    p.fit_solver, p.fit_amount, p.offset = "CLASSIC", 1, 0
    p.proxy_triangles, p.smooth_iterations, p.disp_smooth_passes = 10000, 0, 1
    p.post_laplacian = p.use_proximity_falloff = False
    start = _world(cloth)
    np.testing.assert_allclose(start[:, 2], ORIGIN[2] + HEIGHT + 1 / 32, atol=1e-6, rtol=0)
    for group in ("", "Control"):
        p.preserve_group = group
        assert bpy.ops.efit.fit() == {"FINISHED"}
        np.testing.assert_allclose(_world(cloth)[:, 2], ORIGIN[2] + HEIGHT, atol=1e-6, rtol=0)
        assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        np.testing.assert_array_equal(_world(cloth), start)
    p.preserve_group = ""
    # Smoothing a horizontal panel in the posed frame cannot change its
    # height. Its rest shape, by contrast, now has two different heights.
    p.exclusive_groups.add().group_name = "Trim"
    p.use_exclusive_mode = True
    p.smooth_iterations, p.smooth_factor = 1, 0.2
    assert bpy.ops.efit.fit() == {"FINISHED"}
    np.testing.assert_allclose(_world(cloth)[:, 2], ORIGIN[2] + HEIGHT, atol=1e-6, rtol=0)
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), start)
    p.exclusive_groups.clear()
    return 3


def masked_pose():
    p, cloth, _ = _fixture(False, False)
    bone = _bind(cloth)
    bone.scale.z, bone.location.z = 2, 1 / 32
    cloth.modifiers[0].vertex_group = "Trim"
    cloth.vertex_groups["Trim"].add([0, 1, 2], 0.5, "REPLACE")
    cloth.vertex_groups.new(name="Hem").add([0, 1], 1, "REPLACE")
    bpy.context.view_layer.objects.active = cloth
    cloth.select_set(True)
    p.exclusive_groups.add().group_name = "Hem"
    p.proxy_triangles, p.smooth_iterations, p.disp_smooth_passes = 10000, 0, 0
    p.post_laplacian = p.use_proximity_falloff = False
    p.fit_amount, p.offset = 1, 1 / 64
    start = _world(cloth)
    frozen = tuple(cloth.data.vertices[2].co)
    for solver in ("CLASSIC", "CONSTRAINED"):
        p.use_exclusive_mode = True
        p.fit_solver = solver
        assert bpy.ops.efit.fit() == {"FINISHED"}
        np.testing.assert_allclose(_world(cloth)[:2, 2], ORIGIN[2] + HEIGHT + 1 / 128, atol=1e-6, rtol=0)
        assert tuple(cloth.data.vertices[2].co) == frozen
        assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        np.testing.assert_array_equal(_world(cloth), start)
    p.exclusive_groups.clear()
    p.use_exclusive_mode, p.fit_solver = False, "CLASSIC"
    return 2


def correctives():
    cases = list(product(("none", "rotated"), (False, True))) + [("masked", True)]
    for rig, keyed in cases:
        p, source, _ = _fixture(rig == "rotated", keyed)
        if rig == "masked":
            # Scale about the starting height. The half mask gives a gain
            # of 1.5, so using the full bone inverse would leave a shortfall.
            bone = _bind(source)
            bone.scale.z, bone.location.z = 2, -1 / 16
            source.modifiers[0].vertex_group = "Trim"
            source.vertex_groups["Trim"].add([0, 1, 2], 0.5, "REPLACE")
            bpy.context.view_layer.update()
        before, body = _contents(source), _contents(p.body_obj)
        start = _world(source)
        np.testing.assert_allclose(start[:, 2], ORIGIN[2] + 1 / 16, atol=1e-6, rtol=0)
        objects = set(bpy.data.objects)
        assert bpy.ops.efit.corrective() == {"FINISHED"}, (rig, keyed)
        (copy,) = set(bpy.data.objects) - objects
        assert copy.name in bpy.context.scene.objects and copy.data != source.data
        assert p.clothing_obj == source and _contents(source) == before and _contents(p.body_obj) == body
        assert _contents(copy)[1:6] == before[1:6], "The copy changed base geometry, UVs, groups, weights or modifiers"
        keys = copy.data.shape_keys
        assert keys != source.data.shape_keys and keys.use_relative
        assert len(keys.key_blocks) == (3 if keyed else 2)
        if keyed:
            assert _contents(copy)[-1][:-1] == before[-1], "A pre-existing relative key changed"
        key = keys.key_blocks[-1]
        assert key.value == 1 and key.relative_key == keys.reference_key
        final = _world(copy)
        np.testing.assert_allclose(final[:, :2], start[:, :2], atol=1e-6, rtol=0)
        clearance = final[:, 2] - (ORIGIN[2] + HEIGHT)
        assert np.all(clearance >= p.minimum_clearance) and np.all(clearance < p.minimum_clearance + 1e-5), clearance
        key.value = 0
        np.testing.assert_allclose(_world(copy), start, atol=1e-6, rtol=0)
    return len(cases)


def guards():
    cases = ("modifier", "absolute", "already clear", "singular skin")
    for case in cases:
        p, cloth, raised = _fixture(False, True)
        if case == "modifier":
            # A deform modifier can keep the vertex count without a safe inverse.
            cloth.modifiers.new("Smoothing", "SMOOTH")
        elif case == "absolute":
            cloth.data.shape_keys.use_relative = False
        elif case == "already clear":
            raised.value = 0
        else:
            # Valid triangle, impossible displacement: the bone collapses the normal.
            # The failed readback must also remove the staged mesh and its keys.
            _bind(cloth).scale.z = 0
        bpy.context.view_layer.update()
        before = _scene(p)
        assert bpy.ops.efit.check_pose() == {"FINISHED"}, case
        assert bpy.ops.efit.corrective() == {"CANCELLED"}, case
        assert _scene(p) == before, case

    p.body_obj = make_icosphere("Body", subdivisions=1)
    p.clothing_obj = make_icosphere("Garment", radius=1.25, subdivisions=1)
    p.proxy_triangles = 10000
    p.smooth_iterations = 0
    p.post_laplacian = False
    bpy.context.view_layer.objects.active = p.clothing_obj
    assert bpy.ops.efit.fit() == {"FINISHED"} and fit_session.has_live_preview()
    assert not bpy.ops.efit.check_pose.poll() and not bpy.ops.efit.corrective.poll()
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}

    for case in ("singular", "envelope"):
        p, cloth, _ = _fixture(True, False)
        skin = cloth.modifiers[0]
        if case == "singular":
            skin.object.pose.bones["Sleeve"].scale.x = 0
        else:
            skin.use_bone_envelopes = True
        bpy.context.view_layer.update()
        before = _scene(p)
        try:
            fit_session.start(bpy.context, cloth, p.body_obj, p)
        except ValueError as exc:
            assert ("collapses" if case == "singular" else "envelopes") in str(exc), exc
        else:
            raise AssertionError(f"Fit accepted a {case} skin")
        assert not fit_session.has_live_preview() and _scene(p) == before
    return len(cases) + 3


if __name__ == "__main__":
    counts = {
        "pose_diagnostics": diagnostics(),
        "posed_fits": constrained_pose() + wrapped_pose() + opposing_bones() + masked_pose(),
        "pose_correctives": correctives(),
        "pose_guards": guards(),
    }
    print("@@ECF_CONTRACTS@@ " + json.dumps(counts))
