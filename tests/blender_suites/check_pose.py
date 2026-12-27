"""Current-pose checks on a transformed panel, a moving closed box and a real bone."""

from dataclasses import asdict
from itertools import product
import json
from math import pi

import bpy
import numpy as np

from _programmatic_geometry import make_icosphere
from elastic_fit import fit_session, inspection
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
    rigs = {m.object for m in p.clothing_obj.modifiers if m.type == "ARMATURE"}
    return (
        {obj: obj.matrix_basis.copy() for obj in (p.clothing_obj, p.body_obj, *rigs)},
        {(rig, bone.name): bone.matrix_basis.copy() for rig in rigs for bone in rig.pose.bones},
        set(bpy.data.objects),
        set(bpy.data.meshes),
        set(bpy.data.shape_keys),
        bpy.context.active_object,
        set(bpy.context.selected_objects),
        bpy.context.mode,
        p.clothing_obj,
        p.body_obj,
        (p.fit_solver, p.minimum_clearance, p.region_clearance, p.clearance_group),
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
    assert _scene(p) == before, "Check Pose changed geometry, weights, pose or selection"
    assert EFIT_OT_check_pose.execute(Reporter(), bpy.context) == {"FINISHED"}
    assert _scene(p) == before, "Check Pose changed geometry, weights, pose or selection"
    (report,) = messages
    return report


def diagnostics():
    p, cloth, raised = _fixture(True, True)
    assert bpy.ops.object.mode_set(mode="POSE") == {"FINISHED"}
    # Resetting this control would not move any vertex.
    cloth.modifiers[0].object.pose.bones["Control"].location.x = 0.125
    cases = [(0, 0, 0, 0), (0.75, 0, 1, 0), (1, 1, 0, 0), (1, 1, 0, 1)]
    for height, contact, near, missing in cases:
        raised.value = height
        if height == 1 and not missing:
            # Moving the evaluated lid via its shape key invalidates the selected gap.
            bpy.context.view_layer.update()
            assert not inspection.visible() and inspection.current_area() is None
        if missing:
            # Neither a positive control-bone weight nor a trim group is a deform weight.
            cloth.vertex_groups["Sleeve"].add([2], 0, "REPLACE")
        severity, message = _report(p)
        assert severity == ({"WARNING"} if contact or near or missing else {"INFO"}), message
        assert f"Clipping or touching: {contact} triangles." in message, message
        assert f"Below clearance only: {near}." in message, message
        assert f"Vertices without deform weights: {missing}." in message, message
        assert inspection.current_area() is None
        if near or contact:
            before = _scene(p)
            assert bpy.ops.efit.inspect_fit(action="NEXT") == {"FINISHED"}
            area = inspection.current_area()
            assert (area.component, area.number, tuple(area.triangles)) == (1, 1, (0,))
            assert tuple(area.near_triangles) == ((0,) if near else ())
            assert tuple(area.contact_triangles) == ((0,) if contact else ())
            if near:
                # The panel is fully over the box lid, not its sides or base.
                assert area.gap_faces and set(area.gap_faces) <= {2, 3}
            if contact and not missing:
                assert tuple(area.inside_vertices) == (0, 1, 2)
            assert _scene(p) == before, "Selecting a pose area changed the scene"
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}

    # Even the unposed vertices now clear the lid: weight incidents alone
    # must surface the triangle, with exactly the vertices selected by the mask.
    p.body_obj.location.z -= 0.25
    cloth.vertex_groups["Sleeve"].add([2], 1, "REPLACE")
    cloth.vertex_groups["Trim"].remove([0, 1])
    mask = cloth.modifiers[0]
    mask.vertex_group = "Trim"
    for invert, rows in ((False, (0, 1)), (True, (2,))):
        mask.invert_vertex_group = invert
        message = _report(p)[1]
        assert f"Vertices without deform weights: {len(rows)}." in message, message
        assert "Clipping or touching: 0 triangles. Below clearance only: 0." in message, message
        before = _scene(p)
        assert bpy.ops.efit.inspect_fit(action="PREVIOUS") == {"FINISHED"}
        area = asdict(inspection.current_area())
        assert tuple(area["triangles"]) == (0,) and not area["contact_triangles"] and not area["near_triangles"]
        assert area["missing_weights"] == rows
        assert "weight" in area["guidance"].lower()
        assert bpy.ops.efit.inspect_fit(action="ALL") == {"FINISHED"}
        assert inspection.visible() and inspection.current_area() is None
        assert bpy.ops.efit.inspect_fit(action="NEXT") == {"FINISHED"}
        assert bpy.ops.efit.inspect_fit(action="HIDE") == {"FINISHED"}
        assert not inspection.visible() and inspection.current_area() is None
        assert _scene(p) == before, "Navigating pose areas changed the scene"
    other = cloth.modifiers.new("Second skin", "ARMATURE")
    other.object = mask.object
    other.vertex_group = "Trim"
    assert "Vertices without deform weights: 0." in _report(p)[1]
    return len(cases) + 3


def _check_applied_clearance(p, cloth):
    # Apply left the entire rigged triangle 2 mm above the evaluated lid.
    def expect(near, *, global_only=False, requirement=None):
        severity, message = _report(p)
        assert severity == ({"WARNING"} if near or global_only else {"INFO"}), message
        assert "Clipping or touching: 0 triangles." in message, message
        assert f"Below clearance only: {near}." in message, message
        assert ("global-only" in message) == global_only, message
        if requirement is not None:
            assert bpy.ops.efit.inspect_fit(action="NEXT") == {"FINISHED"}
            area = asdict(inspection.current_area())
            assert tuple(area["triangles"]) == tuple(area["near_triangles"]) == (0,)
            (actual,) = area["requirements"]
            source, gap = requirement
            assert actual["source"] == source and tuple(actual["triangles"]) == (0,)
            np.testing.assert_allclose(actual["gap"], gap, rtol=0, atol=1e-9)
            if source != "global":
                assert area["group"] == p.clearance_group
            if global_only:
                assert not area["group"] and any("global-only" in note for note in area["limitations"])

    minimum, regional = p.minimum_clearance, p.region_clearance
    low, high = 0.001, 0.004
    trim = cloth.vertex_groups["Trim"]
    p.clearance_group = trim.name
    p.minimum_clearance, p.region_clearance = low, high
    expect(1, requirement=("region", high))
    # One positive corner still imposes the larger gap, without blending.
    trim.add([0], 0.25, "REPLACE")
    trim.add([1, 2], 0, "REPLACE")
    expect(1, requirement=("mixed", high))
    p.region_clearance = low
    expect(0)
    p.minimum_clearance = high
    expect(1)
    trim.add([1, 2], 0.25, "REPLACE")
    expect(0)
    p.fit_solver = "CLASSIC"
    expect(1)
    p.fit_solver = "CONSTRAINED"

    def expect_global():
        # Both a clean and a below-gap result must come from the global gap.
        for global_gap, region_gap, near in ((low, high, 0), (high, low, 1)):
            p.minimum_clearance, p.region_clearance = global_gap, region_gap
            expect(near, global_only=True, requirement=("global", global_gap) if near else None)

    empty = cloth.vertex_groups.new(name="Zero-only gap")
    empty.add([0], 0, "REPLACE")
    for name in ("Missing gap group", empty.name):
        p.clearance_group = name
        expect_global()

    p.clearance_group = trim.name
    p.minimum_clearance, p.region_clearance = low, high
    modifier = cloth.modifiers.new("Triangulate existing triangle", "TRIANGULATE")
    modifier.show_viewport = False
    expect(1)
    modifier.show_viewport = True
    evaluated = cloth.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert len(evaluated.vertices) == len(cloth.data.vertices)
    assert len(evaluated.polygons) == len(cloth.data.polygons)
    expect_global()

    cloth.modifiers.remove(modifier)
    cloth.vertex_groups.remove(empty)
    trim.add([0, 1, 2], 1, "REPLACE")
    p.clearance_group = ""
    p.minimum_clearance, p.region_clearance = minimum, regional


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
    _check_applied_clearance(p, cloth)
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


def smoothed_pose():
    # A flat rest mesh with one raised point in pose. Baking the smooth
    # before skinning would leave the full peak when the bone moves it.
    p, _, _ = _fixture(False, False)
    rim = [(x, y, 0.125) for x, y in [(-0.25, -0.25), (0.25, -0.25), (0.25, 0.25), (-0.25, 0.25)]]
    p.clothing_obj = cloth = _mesh("Cuff", rim + [(0, 0, 0.125)], [(i, (i + 1) % 4, 4) for i in range(4)])
    bone = _bind(cloth)
    cloth.vertex_groups["Sleeve"].remove([0, 1, 2])
    cloth.vertex_groups["Sleeve"].add([4], 1, "REPLACE")
    bone.location.z = 0.0625
    bpy.context.view_layer.objects.active = cloth
    cloth.select_set(True)
    p.fit_solver, p.fit_amount, p.offset = "CLASSIC", 0.5, 0
    p.proxy_triangles, p.smooth_iterations, p.disp_smooth_passes = 10000, 0, 0
    p.post_laplacian = p.use_proximity_falloff = False
    original, start = _contents(cloth), _world(cloth)
    assert bpy.ops.efit.fit() == {"FINISHED"}
    raw = _world(cloth)
    p.post_laplacian = True
    preview = _world(cloth)
    assert raw[0, 2] < preview[4, 2] < raw[4, 2] - 1e-5
    p.smooth_iterations = 2
    corrected = _world(cloth)
    assert abs(corrected[4, 2] - preview[4, 2]) > 1e-5, "Corrective Smooth ignored the posed peak"
    preview = corrected
    extra = cloth.modifiers.new("User smoothing", "SMOOTH")
    before = _contents(cloth)
    try:
        fit_session.apply(bpy.context)
    except fit_session.PreviewBakeError as exc:
        assert "modifiers changed" in str(exc)
    else:
        raise AssertionError("Apply baked an unrelated modifier")
    assert _contents(cloth) == before and fit_session.has_live_preview()
    cloth.modifiers.remove(extra)
    bone.location.z = 0.25
    try:
        fit_session.apply(bpy.context)
    except fit_session.PreviewBakeError as exc:
        assert "fitting pose" in str(exc)
    else:
        raise AssertionError("Apply used the old inverse after a pose change")
    bone.location.z = 0.0625
    np.testing.assert_array_equal(_world(cloth), preview)
    assert bpy.ops.efit.preview_apply() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), preview)
    assert _contents(cloth)[2:6] == original[2:6]
    assert bpy.ops.efit.remove() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), start)
    assert _contents(cloth) == original
    p.post_laplacian = False
    return 1


def _check_masked_preview_candidates():
    from elastic_fit import geometry, touchup
    from elastic_fit.candidate_apply import apply_correction
    from elastic_fit.candidate_preview import evaluate_preview, generate_preview
    from elastic_fit.candidate_review import review
    from elastic_fit.clearance import TriangleSurface, geometry_digest

    ctx = bpy.context
    p, cloth, _ = _fixture(False, False)
    bone = _bind(cloth)
    bone.scale.z, bone.location.z = 2, -3 / 32
    skin = cloth.modifiers[0]
    skin.vertex_group = "Trim"
    cloth.vertex_groups["Trim"].add([0, 1, 2], 0.5, "REPLACE")
    alignment = p.start_alignment
    p.start_alignment, p.fit_solver = "MANUAL", "CLASSIC"
    p.proxy_triangles, p.fit_amount, p.smooth_iterations, p.disp_smooth_passes = 10000, 0, 0, 0
    p.post_laplacian = p.use_proximity_falloff = p.auto_correct_clipping = False
    original = _contents(cloth)
    start = _world(cloth)
    np.testing.assert_allclose(start[:, 2], ORIGIN[2] + 3 / 64, atol=1e-6, rtol=0)
    p.start_alignment, p.fit_solver, p.local_wrap = "OFF", "CONSTRAINED", True
    assert bpy.ops.efit.fit() == {"FINISHED"}
    lifted = _world(cloth)
    np.testing.assert_allclose(lifted[:, 2], ORIGIN[2] + HEIGHT + p.minimum_clearance, atol=3e-6, rtol=0)
    np.testing.assert_array_equal(lifted[:, :2], start[:, :2])
    bone.location.z += 1 / 16
    ctx.view_layer.update()
    assert bpy.ops.efit.preview_apply() == {"CANCELLED"}
    bone.location.z -= 1 / 16
    ctx.view_layer.update()
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
    assert _contents(cloth) == original
    p.start_alignment, p.fit_solver, p.local_wrap = "MANUAL", "CLASSIC", False
    assert bpy.ops.efit.fit() == {"FINISHED"}

    from elastic_fit import wrap_review, wrap_strengths
    strengths = wrap_strengths.compare(ctx)
    assert strengths['current_amount'] == 0 and strengths['current']['preview']['contacts'] == 1
    np.testing.assert_array_equal(_world(cloth), start)
    half = next(row for row in strengths['trials'] if row['amount'] == .5)
    p.fit_amount = .5
    assert half['comparison'] == wrap_review.compare(ctx), half
    p.fit_amount = 0
    np.testing.assert_array_equal(_world(cloth), start)

    # Seed a real touch-up. +31 mm clears a 5 mm gap only from the live
    # touched-up Preview, not the pre-touch-up pose. A half mask makes the
    # skin's vertical gain 1.5; using the full bone inverse falls short.
    assert touchup.edit(ctx, "OUT", 0, radius=2, strength=.010) == {
        "changed": 3, "pinned": 0, "undo_steps": 1,
    }
    baseline = _world(cloth)
    lid = ORIGIN[2] + HEIGHT
    assert lid < baseline[:, 2].min() + .024 < lid + p.minimum_clearance
    assert baseline[:, 2].min() + .031 > lid + p.minimum_clearance
    assert start[:, 2].min() + .031 < lid
    cloth.modifiers[0].object.select_set(True)
    inspection.show(ctx)
    assert bpy.ops.efit.inspect_fit(action="NEXT") == {"FINISHED"}
    assert inspection.current_area() is not None

    def snapshot():
        return _scene(p), skin.vertex_group, skin.invert_vertex_group, inspection.summary(), inspection.current_area()

    def trial(call, *args, **options):
        before = snapshot()
        owner, preview = fit_session.current(ctx)
        try:
            result = call(ctx, *args, **options)
        finally:
            assert snapshot() == before, args
            current_owner, current_preview = fit_session.current(ctx)
            assert current_owner == owner and current_preview is preview
            np.testing.assert_array_equal(_world(cloth), baseline)
        json.dumps(result, allow_nan=False)
        return result

    # The half-masked pre-Fit garment is inside the lid, even before the
    # touch-up. Compare in the same rig pose without disturbing Inspect Fit.
    comparison = trial(wrap_review.compare)
    assert comparison['original']['contacts'] == comparison['preview']['contacts'] == 1, comparison
    assert comparison['crossings']['new_pairs'] == 0, comparison
    try:
        trial(wrap_strengths.compare)
    except ValueError as exc:
        assert 'touch-up' in str(exc)
    else:
        raise AssertionError('A strength trial discarded the manual touch-up')

    def refuses_review(action, **options):
        try:
            trial(review, action, **options)
        except ValueError:
            return
        raise AssertionError(f"{action} accepted a stale or unsupported evaluated Preview")

    def evaluate(operation, outcome=None, **options):
        result = trial(evaluate_preview, operation, (0,), **options)
        if outcome is not None:
            assert result["outcome"] == outcome, result
        if outcome in ("REJECTED", "INCONCLUSIVE"):
            assert result["reasons"], result
        return result

    def choose_acceptable(generation, state=None):
        if state is None:
            state = trial(review, "START", target=(0,), revision=generation["revision"])
        acceptable = {row["candidate_id"]: row for row in generation["candidates"] if row["outcome"] == "ACCEPTABLE"}
        for _ in range(state["count"]):
            if state["current"] in acceptable:
                return state, acceptable[state["current"]]
            state = trial(review, "NEXT", revision=state["revision"])
        raise AssertionError(f"No acceptable correction can be displayed: {generation}")

    def apply(selection, **override):
        request = dict(revision=selection["revision"], candidate_id=selection["current"])
        request.update(override)
        receipt = apply_correction(ctx, **request)
        json.dumps(receipt, allow_nan=False)
        assert receipt["revision"] == request["revision"] and receipt["candidate_id"] == request["candidate_id"], receipt
        return receipt

    def preserved():
        *scene, garment, body = _scene(p)
        mesh, _, *attributes = garment  # Only the coordinate buffer may change.
        topology = (
            tuple(tuple(e.vertices) for e in mesh.edges),
            tuple((tuple(f.vertices), f.material_index) for f in mesh.polygons),
            tuple(mesh.materials),
        )
        return scene, mesh, attributes, body, topology, skin.object, skin.vertex_group, skin.invert_vertex_group

    def refuses_apply(selection, **override):
        posed, editable, before = _world(cloth), _coords(cloth.data.vertices), preserved()
        owner, preview = fit_session.current(ctx)
        receipt = apply(selection, **override)
        assert receipt["applied"] is False and receipt["rollback"] == "not_needed" and receipt["error"], receipt
        current_owner, current_preview = fit_session.current(ctx)
        assert current_owner == owner and current_preview is preview
        assert preserved() == before and _coords(cloth.data.vertices) == editable
        np.testing.assert_array_equal(_world(cloth), posed)

    def check_applied(candidate, before, editable, posed):
        assert preserved() == before
        assert fit_session.has_live_preview()
        assert not inspection.visible() and inspection.current_area() is None
        assert review(ctx, "STATUS") == {"active": False}
        expected = np.asarray(candidate["coordinates"])
        np.testing.assert_allclose(_world(cloth), expected, atol=1e-6, rtol=0)
        # Object scale is (.5, 1, .5); the half mask raises the Z skin gain
        # from 1 to 1.5. The editable displacement must undo both gains.
        actual = np.asarray(_coords(cloth.data.vertices))
        expected_editable = editable + (expected - posed) / (.5, 1, .75)
        np.testing.assert_allclose(actual, expected_editable, atol=2e-6, rtol=0)
        assert geometry_digest(geometry.world_coordinates(cloth, actual)) == candidate["binding"]["rest_candidate_id"]

    # Single-precision scratch storage cannot reproduce this fractional
    # translation at 2**24. Refuse after rig evaluation and release the copy.
    evaluate("TRANSLATE", "INCONCLUSIVE", delta=(0, 0, 2**24 + .375))
    short = evaluate("TRANSLATE", delta=(0, 0, .024))
    assert short["remaining"] == [0] and short["resolved"] == [], short
    for accepted in (
        evaluate("TRANSLATE", "ACCEPTABLE", delta=(0, 0, .031)),
        evaluate("OUT", "ACCEPTABLE", vertex=0, radius=2, strength=.036),
    ):
        assert accepted["resolved"] == [0] and accepted["remaining"] == accepted["introduced"] == [], accepted
        assert accepted["changed_vertices"] == [0, 1, 2] and accepted["outside_vertices"] == [], accepted

    generated = trial(generate_preview, (0,))
    candidates = generated["candidates"]
    assert candidates[0]["operation"] == "IDENTITY" and candidates[0]["remaining"] == [0], generated
    accepted = [c for c in candidates if c["outcome"] == "ACCEPTABLE"]
    assert accepted, generated
    graph = ctx.evaluated_depsgraph_get()
    _, faces = geometry.world_geometry(cloth.evaluated_get(graph))
    shell = TriangleSurface(*geometry.body_geometry(p.body_obj.evaluated_get(graph)))
    for candidate in accepted:
        assert candidate["resolved"] == [0] and candidate["remaining"] == [], candidate
        assert candidate["changed_vertices"] == [0, 1, 2], candidate
        final = np.asarray(candidate["coordinates"])
        assert final.shape == (3, 3) and np.all(final[:, 2] > lid + p.minimum_clearance), candidate
        assert shell.assess(final, faces, p.minimum_clearance).geometry_id == candidate["candidate_id"], candidate

    revision = generated["revision"]
    opened = trial(review, "START", target=(0,), revision=revision, preferences=("LOCAL",))
    assert opened["active"] and opened["current"] == generated["baseline_id"], opened
    advanced = trial(review, "NEXT", revision=revision)
    assert advanced["current"] != opened["current"], advanced

    selected, _ = choose_acceptable(generated, advanced)
    assert touchup.edit(ctx, "PIN", 0, radius=.01)["pinned"] == 1
    refuses_apply(selected)
    refuses_review("NEXT", revision=revision)
    refuses_review("START", target=(0,), revision=revision)
    evaluate("TRANSLATE", "REJECTED", delta=(0, 0, .031))
    stale = trial(generate_preview, (0,), revision=generated["revision"])
    assert stale["status"] == "INCONCLUSIVE" and stale["candidates"] == [], stale
    pinned = trial(generate_preview, (0,))
    assert pinned["candidates"][0]["operation"] == "IDENTITY", pinned
    assert all(0 not in c["changed_vertices"] and c["outcome"] != "ACCEPTABLE" for c in pinned["candidates"]), pinned
    assert touchup.edit(ctx, "UNDO") == {"changed": 1, "pinned": 0, "undo_steps": 1}

    # The evaluated triangle and vertex counts still match, but this modifier
    # was never part of the fitting map.
    reopened = trial(review, "START", target=(0,))
    assert reopened["active"], reopened
    selected, _ = choose_acceptable(generated, reopened)
    modifier = cloth.modifiers.new("Unverified mapping", "TRIANGULATE")
    ctx.view_layer.update()
    evaluated = cloth.evaluated_get(ctx.evaluated_depsgraph_get()).data
    assert len(evaluated.vertices) == 3 and len(evaluated.polygons) == 1
    refuses_apply(selected)
    refuses_review("NEXT", revision=reopened["revision"])
    refuses_review("START", target=(0,))
    assert trial(review, "DISMISS") == {"active": False}
    evaluate("TRANSLATE", "INCONCLUSIVE", delta=(0, 0, .031))
    unsupported = trial(generate_preview, (0,))
    assert unsupported["status"] in ("INCONCLUSIVE", "BLOCKED") and unsupported["candidates"] == [], unsupported
    cloth.modifiers.remove(modifier)
    evaluate("TRANSLATE", "ACCEPTABLE", delta=(0, 0, .031))

    selected, _ = choose_acceptable(generated)
    pose_z = bone.location.z
    bone.location.z += 1 / 64
    ctx.view_layer.update()
    assert np.all(_world(cloth)[:, 2] > baseline[:, 2] + .005)
    refuses_apply(selected)
    bone.location.z = pose_z
    ctx.view_layer.update()
    np.testing.assert_array_equal(_world(cloth), baseline)

    reference = trial(review, "START", target=(0,), revision=revision)
    refuses_apply(reference)
    reference = trial(review, "START", target=(0,), revision=revision)
    refuses_apply(reference, candidate_id=accepted[0]["candidate_id"])
    selected, _ = choose_acceptable(generated)
    refuses_apply(selected, revision=pinned["revision"])
    selected, _ = choose_acceptable(generated)
    refuses_apply(selected, candidate_id=reference["current"])

    inspection.show(ctx)
    assert bpy.ops.efit.inspect_fit(action="NEXT") == {"FINISHED"}
    assert inspection.current_area() is not None
    selected, candidate = choose_acceptable(generated)
    before, editable = preserved(), np.asarray(_coords(cloth.data.vertices))
    receipt = apply(selected)
    assert receipt["applied"] is True and receipt["stage"] == "verified" and receipt["rollback"] == "not_needed", receipt
    assert receipt["resulting_revision"] and receipt["resulting_revision"] != revision, receipt
    assert receipt["changed_vertices"] == [0, 1, 2] and receipt["affected_triangles"] == [0], receipt
    assert receipt["verification"]["outcome"] == "ACCEPTABLE" and receipt["undo_steps"] == 2, receipt
    check_applied(candidate, before, editable, baseline)

    corrected, corrected_editable = _world(cloth), _coords(cloth.data.vertices)
    assert touchup.edit(ctx, "OUT", 0, radius=.01, strength=.001) == {
        "changed": 1, "pinned": 0, "undo_steps": 3,
    }
    assert _world(cloth)[0, 2] > corrected[0, 2]
    assert touchup.edit(ctx, "UNDO") == {"changed": 1, "pinned": 0, "undo_steps": 2}
    np.testing.assert_array_equal(_world(cloth), corrected)
    assert _coords(cloth.data.vertices) == corrected_editable
    assert touchup.edit(ctx, "UNDO") == {"changed": 3, "pinned": 0, "undo_steps": 1}
    np.testing.assert_array_equal(_world(cloth), baseline)
    assert _coords(cloth.data.vertices) == tuple(map(tuple, editable))

    # Review and trial actions must neither consume nor append the real dab.
    assert touchup.edit(ctx, "UNDO") == {"changed": 3, "pinned": 0, "undo_steps": 0}
    np.testing.assert_array_equal(_world(cloth), start)
    baseline = start
    assert trial(review, "START", target=(0,))["active"]
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
    np.testing.assert_array_equal(_world(cloth), start)
    assert review(ctx, "STATUS") == {"active": False}

    p.start_alignment = "MANUAL"
    assert bpy.ops.efit.fit() == {"FINISHED"}
    for finish in ("RESET", "CANCEL"):
        assert touchup.edit(ctx, "OUT", 0, radius=2, strength=.010) == {
            "changed": 3, "pinned": 0, "undo_steps": 1,
        }
        baseline = _world(cloth)
        selected, candidate = choose_acceptable(trial(generate_preview, (0,)))
        before, editable = preserved(), np.asarray(_coords(cloth.data.vertices))
        assert bpy.ops.efit.apply_correction(revision=selected["revision"], candidate_id=selected["current"]) == {"FINISHED"}
        check_applied(candidate, before, editable, baseline)
        if finish == "RESET":
            assert touchup.edit(ctx, "RESET") == {"changed": 3, "pinned": 0, "undo_steps": 0}
            assert fit_session.has_live_preview()
        else:
            assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
            assert not fit_session.has_live_preview()
        assert _contents(cloth) == original
        np.testing.assert_array_equal(_world(cloth), start)
    # Identity skin, one missing deform weight: reproducing the world
    # coordinates is not itself evidence that the binding is supported.
    p, cloth, _ = _fixture(False, False)
    _bind(cloth)
    cloth.vertex_groups["Sleeve"].remove([2])
    ctx.view_layer.update()
    p.start_alignment = "MANUAL"
    assert bpy.ops.efit.fit() == {"FINISHED"}
    before = _contents(cloth)
    opened = review(ctx, "START", target=(0,))
    missing = [r for r in opened["comparison"]["candidates"] if r.get("changed_vertices") and 2 in r["changed_vertices"]]
    assert missing and any(r["outcome"] == "INCONCLUSIVE" for r in missing), missing
    for _ in range(opened["count"] - 1):
        opened = review(ctx, "NEXT")
        assert not opened["eligible"]
        receipt = apply(opened)
        assert not receipt["applied"] and receipt["rollback"] == "not_needed"
        assert _contents(cloth) == before
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
    p.start_alignment = alignment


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
    _check_masked_preview_candidates()
    return 2


def correctives():
    cases = list(product(("none", "rotated"), (False, True))) + [("masked", True), ("pinned", False)]
    for rig, keyed in cases:
        p, source, _ = _fixture(rig == "rotated", keyed)
        source.show_only_shape_key = rig == "pinned"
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
        assert source.show_only_shape_key == (rig == "pinned")
    return len(cases)


def guards():
    cases = ("modifier", "absolute", "pinned mix", "already clear", "singular skin")
    for case in cases:
        p, cloth, raised = _fixture(False, True)
        if case == "modifier":
            # A deform modifier can keep the vertex count without a safe inverse.
            cloth.modifiers.new("Smoothing", "SMOOTH")
        elif case == "absolute":
            cloth.data.shape_keys.use_relative = False
        elif case == "pinned mix":
            cloth.show_only_shape_key = True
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
        "posed_fits": constrained_pose() + wrapped_pose() + opposing_bones() + masked_pose() + smoothed_pose(),
        "pose_correctives": correctives(),
        "pose_guards": guards(),
    }
    from attachment_cases import check_motion
    from binding_cases import check_bindings

    def completed(case):
        result = case()
        counts[case.__name__] = counts.get(case.__name__, 0) + 1
        return result

    completed(check_motion)
    states = completed(check_bindings)
    print("@@ECF_TRACE@@ " + json.dumps({"states": states}))
    print("@@ECF_CONTRACTS@@ " + json.dumps(counts))
