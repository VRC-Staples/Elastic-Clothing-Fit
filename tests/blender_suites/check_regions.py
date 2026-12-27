"""Exercise regional constraints and recovery on disposable Blender meshes."""

from dataclasses import FrozenInstanceError, is_dataclass
import json
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from check_clearance import coordinates, fixture, mesh_object, square
from elastic_fit import adjustments, fit_session
from elastic_fit.clearance import RepairRejected, Surface, triangles
from elastic_fit.constraints import Constraints, _EdgeFollow
from elastic_fit.geometry import ClippingScreen, CorrectionPatch, FabricSurface, _gap_shift
from tools.contact_feasibility import contact_conflict
from tools.contact_repair import _project, recover_contact
from tools.material_budget import MaterialBudget
from tools.material_repair import (
    _ShortEdges, _adaptive_lift, _coherent_exits, _joint_start, _neighborhood_lift, _oriented_step, _relax,
    _midpoint_travel, _relocate, _relocation_steps, _retarget_layers, _share_votes, _spread_amplitude,
    _spread_contact, _vote_weights,
    initial_material, repair_material,
)
from tools.torso_prefit import Torso, directional_ratios, prefit


def group(obj, name, rows):
    obj.vertex_groups.new(name=name).add(rows, 1, 'REPLACE')
    return name


def check_details(body, p):
    # Two fabric panels follow different displacements. The first bow has
    # separate loops and a low tip that must pivot clear of the plane.
    points = square(-35, 0, -3, 10) + square(35, 0, 2, 10)
    points += [(-25, 10, -2), (-24, 10, 1), (-10, 15, -12),
               (-26, 10, -1), (-32, 5, 6), (-32, 15, 6),
               (25, 10, 3), (28, 5, 9), (33, 10, 4)]
    faces = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7), (8, 9, 10), (11, 12, 13), (14, 15, 16)]
    cloth = mesh_object('Ribbon details', points, faces)
    cloth.scale = (1, 1.25, 0.8)
    bpy.context.view_layer.update()
    p.body_obj, p.clothing_obj = body, cloth
    p.fit_solver = 'CLASSIC'
    p.use_exclusive_mode = False
    p.fit_amount = 1
    p.offset = 0.005
    p.smooth_iterations = 2
    p.smooth_factor = 0.2
    original = coordinates(cloth)
    support = cloth.vertex_groups.new(name='Left knot support')
    support.add([2], 0.5, 'REPLACE')
    offset = p.offset_groups.add()
    offset.group_name, offset.influence = support.name, 100
    for label, ids in [('Left', range(8, 14)), ('Right', range(14, 17))]:
        assert bpy.ops.efit.detail_group_add() == {'FINISHED'}
        p.detail_groups[-1].group_name = group(cloth, label, list(ids))
    p.detail_groups[1].group_name = 'Left'
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'separate vertices' in str(exc), exc
    else:
        raise AssertionError('Two groups cannot own the same vertices')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(original, coordinates(cloth))
    p.detail_groups[1].group_name = 'Right'
    linked = cloth.copy()
    bpy.context.collection.objects.link(linked)
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'single-user' in str(exc), exc
    else:
        raise AssertionError('Fit accepted a linked garment with detail groups')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(linked), original)
    bpy.data.objects.remove(linked, do_unlink=True)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert not bpy.ops.efit.detail_group_remove.poll()
    assert not bpy.ops.efit.detail_group_add.poll()

    def distances(x):
        world = x * tuple(cloth.scale)
        return np.linalg.norm(world[:, None] - world, axis=2)

    first = coordinates(cloth)
    # The second detail starts above the plane and follows its own flat support.
    np.testing.assert_allclose(first[14:] - original[14:], np.tile(first[7] - original[7], (3, 1)), atol=1e-6)
    assert first[14, 2] > original[14, 2]
    p.detail_groups[0].detail_gap = 0.003
    raised = coordinates(cloth)
    np.testing.assert_array_equal(first[14:], raised[14:])
    assert raised[8:14, 2].min() > first[8:14, 2].min()
    assert raised[8:14, 2].min() * cloth.scale.z >= 0.003 - 1e-6

    # Isolate attachment from collision response. At a 12 mm world offset
    # even the tail (7.2 mm below its support) clears the 3 mm detail gap.
    # Moving ONLY the half-weight support at 200% must carry both loose
    # loops by 6 mm, not just keep their shape somewhere over the fabric.
    p.smooth_iterations = 0
    p.offset = 0.015
    clear = coordinates(cloth)
    np.testing.assert_allclose(clear[8:14] - clear[2], original[8:14] - original[2], atol=1e-6, rtol=0)
    offset.influence = 200
    expected = np.zeros_like(clear)
    expected[[2, 8, 9, 10, 11, 12, 13], 2] = 0.006
    np.testing.assert_allclose((coordinates(cloth) - clear) * tuple(cloth.scale), expected, atol=1e-6, rtol=0)
    offset.influence = 100
    p.offset = 0.005
    p.smooth_iterations = 2
    p.fit_amount = 0.8
    p.post_laplacian = True
    final = coordinates(cloth)
    for sample in (first, raised, final):
        # A tip may pivot out of contact, but the knot must stay on its
        # own corner. Allow 0.2 mm of lift beyond its 0.8 mm stand-off,
        # far less than the several mm needed to clear the tail by translation.
        knot_gap = np.linalg.norm((sample[8] - sample[2]) * tuple(cloth.scale))
        assert knot_gap <= 0.001, f'Left bow detached by {knot_gap * 1000:g} mm'
        for detail in (slice(8, 14), slice(14, 17)):
            np.testing.assert_allclose(distances(sample[detail]), distances(original[detail]), atol=1e-7)
    for point in (body.location, body.data.vertices[0].co, cloth.location, cloth.data.vertices[10].co):
        saved = point.copy()
        point.z -= 0.01
        body.data.update()
        cloth.data.update()
        bpy.context.view_layer.update()
        assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
        assert fit_session.has_live_preview()
        point[:] = saved
        body.data.update()
        cloth.data.update()
    bpy.context.view_layer.update()
    linked = cloth.copy()
    bpy.context.collection.objects.link(linked)
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    p.fit_amount = 0.7
    np.testing.assert_array_equal(coordinates(linked), final)
    bpy.data.objects.remove(linked, do_unlink=True)
    p.fit_amount = 0.8
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), final)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)


def check_rings(body, p):
    # Two separate annuli, each between two ribbons. Their different starting
    # heights require independent movement. The slope would flatten under wrap.
    points, faces, metal, assemblies = [], [], [], []
    for x, z in ((-30, 3), (30, 8)):
        start = len(points)
        for radius in (5, 3):
            for i in range(8):
                angle = i * np.pi / 4
                dx = radius * np.cos(angle)
                points.append((x + dx, radius * np.sin(angle), z + dx * 0.8))
        metal.extend(range(start, start + 16))
        for i in range(8):
            a, b = start + i, start + (i + 1) % 8
            faces.append((a, b, b + 8, a + 8))
        contacts = []
        for side in (-1, 1):
            a = len(points)
            contacts.extend([a, a + 1])
            for d in (5, 18):
                for y in (-0.4, 0.4):
                    points.append((x + side * d, y, z + side * 4 + 0.1))
            faces.append((a, a + 1, a + 3, a + 2))
        assemblies.append(list(range(start, start + 16)) + contacts)

    cloth = mesh_object('Ring straps', points, faces)
    cloth.scale.y = 1.2
    p.body_obj, p.clothing_obj = body, cloth
    p.detail_groups.clear()
    p.offset_groups.clear()
    name = group(cloth, 'Rings', metal)
    bpy.context.view_layer.update()
    assert adjustments.suggest(p, cloth, name)[0] == 'ATTACH'
    assert not p.ring_group
    assert bpy.ops.efit.add_adjustment(group_name=name, behavior='ATTACH') == {'FINISHED'}
    p.offset = 0.006
    p.fit_amount = 1
    p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = False
    bpy.context.view_layer.update()
    original = coordinates(cloth)

    def distances(sample):
        world = sample * tuple(cloth.scale)
        return np.linalg.norm(world[:, None] - world, axis=2)

    def attached(sample):
        for rows in assemblies:
            np.testing.assert_allclose(distances(sample[rows]), distances(original[rows]), atol=1e-6, rtol=0)

    for solver in ('CLASSIC', 'CONSTRAINED'):
        p.fit_solver = solver
        assert bpy.ops.efit.fit() == {'FINISHED'}
        preview = coordinates(cloth)
        attached(preview)
        # The ribbon ends beyond the attachment are still free to wrap.
        np.testing.assert_allclose(preview[[18, 19, 22, 23], 2], p.offset, atol=1e-6)
        assert preview[:16, 2].mean() > original[:16, 2].mean()
        assert preview[24:40, 2].mean() < original[24:40, 2].mean()
        p.offset = 0.007
        adjusted = coordinates(cloth)
        attached(adjusted)
        assert adjusted[:16, 2].mean() > preview[:16, 2].mean()
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        np.testing.assert_allclose(coordinates(cloth), adjusted, atol=1e-7)
        assert bpy.ops.efit.remove() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)
        p.offset = 0.006

    p.minimum_clearance = 0.004
    before = set(bpy.data.objects)
    assert bpy.ops.efit.corrective() == {'FINISHED'}
    copy, = set(bpy.data.objects) - before
    bpy.context.view_layer.update()
    repaired = coordinates(copy.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    attached(repaired)
    assert repaired[:16, 2].min() >= 0.004
    np.testing.assert_array_equal(coordinates(cloth), original)

    cloth.vertex_groups['Rings'].remove([0])
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'whole' in str(exc), exc
    else:
        raise AssertionError('A partial ring must not tear away from its remaining vertices')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.ring_group = ''


def check_adjustments(body, p):
    # A small raised plate touches one corner of a panel. The lining is close
    # enough for contact too, but selecting an entire layer is not a detail.
    points = square(0, 0, 5, 30) + square(0, 0, 6, 30) + square(30, 30, 5.2, 4) + square(-45, 0, 30, 8)
    points[10] = (34, 34, 9)
    faces = [(i, i + 1, i + 2, i + 3) for i in range(0, 16, 4)]
    cloth = mesh_object('Layered clothing', points, faces)
    p.body_obj, p.clothing_obj = body, cloth
    p.fit_solver = 'CLASSIC'
    bpy.context.view_layer.update()
    for name, rows in [('Rings', [0, 1]), ('Lining', [4, 5, 6, 7]), ('Loose', [12, 13, 14, 15])]:
        assert adjustments.suggest(p, cloth, group(cloth, name, rows))[0] == 'CHOOSE'
    plate = group(cloth, 'A', [8, 9, 10, 11])
    assert adjustments.suggest(p, cloth, plate)[0] == 'ATTACH'
    assert bpy.ops.efit.add_adjustment(group_name=plate, behavior='DETAIL') == {'FINISHED'}
    assert not p.ring_group
    assert bpy.ops.efit.add_adjustment(group_name='Loose', behavior='FALLOFF') == {'FINISHED'}
    row = p.proximity_groups[-1]
    row.proximity_mode = 'PRE_FIT'
    row.proximity_end = 0.02
    assert bpy.ops.efit.add_adjustment(group_name='Rings', behavior='SPACING') == {'FINISHED'}
    p.offset_groups[-1].influence = 200
    p.offset = 0.005

    def adjustment_settings():
        return (
            (p.show_shape_preservation, p.show_proximity_falloff, p.show_preserve_group,
             p.show_offset_fine_tuning, p.show_constraint_groups, p.use_proximity_falloff, p.use_proximity_group_tuning),
            (p.preserve_group, p.ring_group, p.rigid_group, p.seam_group, p.clearance_group, p.correction_group),
            tuple((r.group_name, r.proximity_mode, r.proximity_start, r.proximity_end, r.proximity_curve)
                  for r in p.proximity_groups),
            tuple((r.group_name, r.influence) for r in p.offset_groups),
            tuple((r.group_name, r.detail_gap) for r in p.detail_groups),
            tuple((r.group_name, r.influence) for r in p.exclusive_groups),
        )

    def geometry_state():
        return tuple((obj.data, coordinates(obj).tobytes(), tuple(tuple(face.vertices) for face in obj.data.polygons))
                     for obj in (cloth, body))

    # The existing override still blocks a duplicate while falloff is disabled
    # and its panels are closed. A refused add must not re-enable or open them.
    assert p.use_proximity_falloff and p.use_proximity_group_tuning
    assert p.show_shape_preservation and p.show_proximity_falloff
    p.use_proximity_falloff = p.use_proximity_group_tuning = False
    p.show_shape_preservation = p.show_proximity_falloff = False
    before = adjustment_settings(), geometry_state()
    assert bpy.ops.efit.add_adjustment.poll()
    try:
        bpy.ops.efit.add_adjustment(group_name='Loose', behavior='FALLOFF')
    except RuntimeError as exc:
        assert 'This group already uses that behavior.' in str(exc), exc
    else:
        raise AssertionError('Add Adjustment did not report the existing falloff row')
    assert (adjustment_settings(), geometry_state()) == before
    p.use_proximity_falloff = p.use_proximity_group_tuning = True
    p.show_shape_preservation = p.show_proximity_falloff = True

    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    fitted = coordinates(cloth)
    np.testing.assert_allclose(fitted[:2, 2], 0.010, atol=2e-6)
    np.testing.assert_allclose(fitted[2:4, 2], 0.005, atol=2e-6)
    np.testing.assert_allclose(fitted[12:], original[12:], atol=2e-6)
    assert fitted[10, 2] > fitted[8, 2] + 0.003
    assert not bpy.ops.efit.add_adjustment.poll()
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)


def check_correction(body, p):
    p.fit_solver = 'CLASSIC'
    p.fit_amount = 0
    p.minimum_clearance = 0.001
    p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.use_proximity_falloff = False
    p.proxy_triangles = 10000
    # Both panels penetrate, but only one belongs to the group.
    cloth = mesh_object('Patch', square(-20, 0, -2, 15) + square(20, 0, -2, 15), [(0, 1, 2, 3), (4, 5, 6, 7)])
    p.body_obj, p.clothing_obj = body, cloth
    original = coordinates(cloth)
    name = group(cloth, 'Patch', [0, 1, 2, 3])
    assert bpy.ops.efit.add_adjustment(group_name=name, behavior='CORRECT') == {'FINISHED'}
    assert bpy.ops.efit.fit() == {'FINISHED'}
    first = coordinates(cloth)
    np.testing.assert_allclose(first[:4, 2], 0.001, atol=1e-7)
    np.testing.assert_array_equal(first[4:], original[4:])
    p.minimum_clearance = 0.003
    np.testing.assert_allclose(coordinates(cloth)[:4, 2], 0.003, atol=1e-7)
    p.minimum_clearance = 0.001
    np.testing.assert_array_equal(coordinates(cloth), first)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # A single selected corner cannot lift without stretching its boundary.
    p.correction_group = group(cloth, 'Corner', [0])
    p.repair_strain = 0
    assert bpy.ops.efit.fit() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.repair_strain = 20
    assert coordinates(cloth)[0, 2] > original[0, 2]
    np.testing.assert_array_equal(coordinates(cloth)[1:], original[1:])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

    # Both panels start below the body. A fixed strip crosses the first
    # panel's destination, but the second panel can still reach its gap.
    strip = [(-20, -20, -1), (-20, 20, -1), (-20, 20, 2), (-20, -20, 2)]
    cloth = mesh_object('Blocked lift', square(-20, 0, -2, 15) + square(20, 0, -2, 15) + strip,
                        [(0, 1, 2, 3), (4, 5, 6, 7), (8, 9, 10, 11)])
    p.clothing_obj = cloth
    p.correction_group = group(cloth, 'Both panels', list(range(8)))
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    raised = coordinates(cloth)
    assert (raised[:4, 2] < -0.001).all()
    np.testing.assert_allclose(raised[4:8, 2], 0.001, atol=1e-7)
    np.testing.assert_array_equal(raised[8:], original[8:])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # Lifting the low tip of an isosceles panel shortens both sides. With
    # the base pinned, moving outward in the plane can recover that length
    # without giving back any of the lift.
    cloth = mesh_object('Tilted edge', [(-10, 0, 1), (10, 0, 1), (0, 10, -5)], [(0, 1, 2)])
    p.clothing_obj = cloth
    p.correction_group = group(cloth, 'Tip', [2])
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    raised = coordinates(cloth)
    np.testing.assert_array_equal(raised[:2], original[:2])
    assert raised[2, 2] > original[2, 2]
    height = np.linalg.norm(raised[2, 1:] - raised[:2, 1:].mean(axis=0))
    lift_only = np.hypot(original[2, 1], raised[2, 2] - original[0, 2])
    target = np.hypot(0.010, 0.006)
    assert abs(height - target) < abs(lift_only - target)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # A second layer just beyond the tip blocks that outward move. Keep
    # the lift, but do not push through the layer to recover the outline.
    wall = [(-5, 10.001, -15), (5, 10.001, -15), (0, 10.001, 10)]
    cloth = mesh_object('Lined edge', [(-10, 0, 1), (10, 0, 1), (0, 10, -5)] + wall, [(0, 1, 2), (3, 4, 5)])
    p.clothing_obj = cloth
    p.correction_group = group(cloth, 'Tip', [2])
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    lined = coordinates(cloth)
    assert lined[2, 1] < lined[3, 1] < raised[2, 1]
    assert lined[2, 2] > original[2, 2]
    np.testing.assert_array_equal(lined[3:], original[3:])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

    # One group includes two separate areas. A tight fold beside a fixed
    # corner must not cut the lift on the other panel, which can translate.
    cloth = mesh_object('Mixed scale', square(-20, 0, -2, 15) + square(20, 0, -12, 1),
                        [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)])
    p.clothing_obj = cloth
    p.correction_group = group(cloth, 'Both', [0, 1, 2, 3, 5, 6, 7])
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    lifted = coordinates(cloth)
    np.testing.assert_allclose(lifted[:4, 2], 0.001, atol=1e-7)
    np.testing.assert_array_equal(lifted[4], original[4])
    assert (lifted[5:, 2] > original[5:, 2]).all()
    for edge in cloth.data.edges:
        i, j = edge.vertices
        length = np.linalg.norm(original[i] - original[j])
        assert abs(np.linalg.norm(lifted[i] - lifted[j]) - length) <= 0.2 * length
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # A marked ornament and its support must not move when a wider group
    # includes both. The other corners can still lift out of the body.
    cloth = mesh_object('Trim', square(0, 0, -2, 15) + square(-15, -15, 2, 1), [(0, 1, 2, 3), (4, 5, 6, 7)])
    p.clothing_obj = cloth
    p.detail_groups.add().group_name = group(cloth, 'Trim', [4, 5, 6, 7])
    p.correction_group = ''
    assert bpy.ops.efit.fit() == {'FINISHED'}
    baseline = coordinates(cloth)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    p.correction_group = group(cloth, 'Wide', list(range(8)))
    assert bpy.ops.efit.fit() == {'FINISHED'}
    corrected = coordinates(cloth)
    np.testing.assert_array_equal(corrected[[0, 4, 5, 6, 7]], baseline[[0, 4, 5, 6, 7]])
    assert (corrected[1:4, 2] > baseline[1:4, 2]).all()
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    p.detail_groups.clear()

    # Changing a quad diagonal alone can drive a fold into the lining.
    # Along 1–2 the cloth stays below z=1 under the entire lining. Along
    # 0–3 it reaches z=1.15 at (4.25, 4.25) and z=0.8 at (6, 4.25).
    points = np.array([(0, 0, 2), (10, 0, 0), (0, 10, 0), (10, 10, 0),
                       (4.25, 4.25, 1), (6, 4.25, 1), (4.25, 6, 1)]) * 0.001
    obstacle = BVHTree.FromPolygons(coordinates(body).tolist(), triangles(body.data).tolist(), all_triangles=True)
    low = ClippingScreen(points, np.array([(0, 1, 2), (1, 3, 2), (4, 5, 6)]), obstacle)
    high = ClippingScreen(points, np.array([(0, 1, 3), (0, 3, 2), (4, 5, 6)]), obstacle)
    assert {frozenset(pair) for pair in high.new_overlaps(low)} == {frozenset((0, 2)), frozenset((1, 2))}
    assert not low.new_overlaps(high)

    # A rejected trial clears one corner and pushes another inside. Retrying
    # from the original must restore the right lifts without altering the first
    # screen. The deeper, unselected corner never contributes to the score.
    panel = np.array(square(0, 0, -8, 15), dtype=float) * 0.001
    panel[[0, 2, 3], 2] = [-0.002, 0.001, -0.003]
    patch = CorrectionPatch(np.array([0, 2, 3]), 0.001)
    faces = np.array([(0, 1, 2), (0, 2, 3)])
    start = ClippingScreen(panel, faces, obstacle, patch=patch)
    retry = panel.copy()
    retry[[0, 2], 2] = [0.001, -0.004]
    rejected = ClippingScreen(retry, faces, obstacle, patch=patch)
    restored = ClippingScreen(panel, faces, obstacle, patch=patch)
    for screen in (start, restored):
        np.testing.assert_allclose(screen.score[1:], [0.003, 0.005], atol=1e-7)
        np.testing.assert_allclose(screen.lift[:, 2], [0.003, 0, 0, 0.004], atol=1e-7)
    np.testing.assert_allclose(rejected.score[1:], [0.004, 0.007], atol=1e-7)
    np.testing.assert_allclose(rejected.lift[:, 2], [0, 0, 0.005, 0.004], atol=1e-7)

    # A shallow dimple below the plane survives a single diffused lift.
    # A second lift must respect both the fixed perimeter and a close lining.
    grid = [(10 * x, 10 * y, -0.2 if x == y == 0 else 1) for y in range(-2, 3) for x in range(-2, 3)]
    faces = [face for y in range(4) for x in range(4) for i in [5 * y + x]
             for face in ((i, i + 1, i + 6), (i, i + 6, i + 5))]
    inside = [5 * y + x for y in range(1, 4) for x in range(1, 4)]
    lining_faces = [tuple(i + 25 for i in face) for face in faces]
    for lined in (False, True):
        # A parallel copy of the dimple sits above the first lift but
        # below a full second lift. It is not part of the correction.
        layer = [(x, y, z + 0.21) for x, y, z in grid] if lined else []
        extra = lining_faces if lined else []
        cloth = mesh_object('Dimple', grid + layer, faces + extra)
        p.clothing_obj = cloth
        p.correction_group = group(cloth, 'Interior', inside)
        original = coordinates(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        result = coordinates(cloth)
        fixed = np.setdiff1d(np.arange(len(original)), inside)
        np.testing.assert_array_equal(result[fixed], original[fixed])
        if lined:
            assert original[12, 2] < result[12, 2] < result[37, 2]
        else:
            assert result[:, 2].min() > 0
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)

    # No vertex groups: lift the dent without touching the structural rim
    # or the nearby disconnected lining. A new slider value must start fresh.
    cloth = mesh_object('Automatic', grid + [(x, y, 2) for x, y, _ in grid], faces + lining_faces)
    fixed = np.setdiff1d(np.arange(50), inside)
    p.clothing_obj = cloth
    p.correction_group = ''
    p.auto_correct_clipping = True
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    raised = coordinates(cloth)
    assert 0 < raised[12, 2] < 0.002
    np.testing.assert_array_equal(raised[fixed], original[fixed])
    p.minimum_clearance = 0.0005
    assert 0 < coordinates(cloth)[12, 2] < raised[12, 2]
    p.minimum_clearance = 0.001
    np.testing.assert_array_equal(coordinates(cloth), raised)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), raised)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # The tip must rise 5 mm to reach the rim. A 10 mm spoke shortens
    # from sqrt(125) to 10 mm (10.56%), not by 5 mm. The next, deeper
    # dent would shorten a spoke by 29% and must stay within the limit.
    rim = [(10, 0, 1), (0, 10, 1), (-10, 0, 1), (0, -10, 1)]
    fan = [(4, i, (i + 1) % 4) for i in range(4)]
    for depth in (4, 9):
        cloth = mesh_object('Cuff dent', rim + [(0, 0, -depth)], fan)
        p.clothing_obj = cloth
        original = coordinates(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        lifted = coordinates(cloth)
        np.testing.assert_array_equal(lifted[:4], original[:4])
        if depth == 4:
            np.testing.assert_allclose(lifted[4], (0, 0, 0.001), atol=1e-7)
        else:
            assert original[4, 2] < lifted[4, 2] < 0
            assert np.linalg.norm(lifted[4] - lifted[0]) >= 0.8 * np.sqrt(200) * 0.001
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)

    # The second lift would cut through an unconnected lining. The lining
    # is a fixed triangle above the tapered lift, below the requested gap.
    lining = [(-3, -3, 0.5), (3, -3, 0.5), (0, 3, 0.5)]
    cloth = mesh_object('Lined cuff', rim + [(0, 0, -4)] + lining, fan + [(5, 6, 7)])
    p.clothing_obj = cloth
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    lifted = coordinates(cloth)
    np.testing.assert_array_equal(lifted[[0, 1, 2, 3, 5, 6, 7]], original[[0, 1, 2, 3, 5, 6, 7]])
    assert original[4, 2] < lifted[4, 2] < lifted[5, 2], (original[4], lifted[4], lifted[5])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

    # Two buried patches have fixed rims. Pushing their centers through
    # the plane adds twelve crossings. That must not shrink the safe lift
    # on the separate dent, which clears six crossings at full strength.
    panel = [(0, 0), (-10, -10), (0, -10), (10, 0), (10, 10), (0, 10), (-10, 0)]
    buried = [(x + shift, y, -0.2) for shift in (40, 70) for x, y in panel]
    fans = [(i, i + j, i + j % 6 + 1) for i in (0, 7) for j in range(1, 7)]
    cloth = mesh_object('Independent dents', grid + buried, faces + [tuple(25 + i for i in f) for f in fans])
    p.clothing_obj = cloth
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    result = coordinates(cloth)
    np.testing.assert_allclose(result[12, 2], 0.001, atol=1e-7)
    assert result[:25, 2].min() > 0 and result[25:, 2].max() < 0
    fixed = np.setdiff1d(np.arange(len(original)), inside + [25, 32])
    np.testing.assert_array_equal(result[fixed], original[fixed])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)

    # If every lift would cross a fixed rim, a shorter step still reduces depth.
    cloth = mesh_object('Buried patches', buried, fans)
    p.clothing_obj = cloth
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    result = coordinates(cloth)
    assert (result[[0, 7], 2] > original[[0, 7], 2]).all() and result[:, 2].max() < 0
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    p.auto_correct_clipping = False

    # The 1 mm pyramid tip pierces the interior. All three corners are clear.
    bump, panel, _, _ = fixture(True)
    # On a larger panel the tip sits at the centroid of (12, 13, 18).
    # Averaging the motion into the fixed perimeter can leave it exposed.
    sheet = mesh_object('Over tip', [(30 * x - 10, 30 * y, 0) for y in range(-2, 3) for x in range(-2, 3)], faces)
    sheet.location = bump.location
    p.body_obj, p.clothing_obj = bump, sheet
    p.correction_group = group(sheet, 'Inner sheet', inside)
    original = coordinates(sheet)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    lifted = coordinates(sheet)
    assert lifted[[12, 13, 18], 2].min() > 0.001
    border = np.setdiff1d(np.arange(25), inside)
    np.testing.assert_array_equal(lifted[border], original[border])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(sheet), original)

    p.body_obj, p.clothing_obj = bump, panel
    p.correction_group = group(panel, 'Panel', [0, 1, 2])
    original = coordinates(panel)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    result = coordinates(panel)
    np.testing.assert_allclose((result - original) * tuple(panel.scale), [[0, 0, 0.002]] * 3, atol=1e-6)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(panel), result)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(panel), original)
    p.correction_group = ''


def _check_expansion(p):
    # Local Y is vertical; local Z points toward world -Y at double scale.
    # Split front seam and lining share the same center (10, -130) mm.
    panels = square(0, -40, 60, 10) + square(20, -40, 60, 10) + square(10, -40, 70, 20)
    cloth = mesh_object('Lined panels', panels, [(i, i+1, i+2, i+3) for i in (0, 4, 8)])
    cloth.rotation_euler.x = np.pi / 2
    cloth.scale.z = 2
    bpy.context.view_layer.update()
    p.clothing_obj = cloth
    original = coordinates(cloth)
    p.start_alignment, p.alignment_y, p.expand_xy = 'MANUAL', -0.004, 20
    p.preserve_group = group(cloth, 'Lining', [8, 9, 10, 11])
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'protected group' in str(exc), exc
    else:
        raise AssertionError('Resized a protected lining')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.preserve_group = ''
    # Half width 20 -> 24 mm, half depth 10 -> 12 mm, center shifts to -134 mm.
    expected = original.copy()
    expected[:, 0] = np.array([-14, 10, 10, -14, 10, 34, 34, 10, -14, 34, 34, -14]) / 1000
    expected[:8, 2], expected[8:, 2] = .061, .073
    for solver in ('CLASSIC', 'CONSTRAINED'):
        p.fit_solver = solver
        p.start_alignment, p.expand_xy = 'MANUAL', 20
        if solver == 'CONSTRAINED':
            p.seam_group = group(cloth, 'Split seam', [1, 2, 4, 7])
        assert bpy.ops.efit.fit() == {'FINISHED'}
        np.testing.assert_allclose(coordinates(cloth), expected, atol=1e-7)
        p.show_start_position = True
        np.testing.assert_allclose(coordinates(cloth), expected, atol=1e-7)
        if solver == 'CLASSIC':
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        else:
            p.show_start_position = False
            assert bpy.ops.efit.preview_apply() == {'FINISHED'}
            np.testing.assert_allclose(coordinates(cloth), expected, atol=1e-7)
            assert bpy.ops.efit.remove() == {'FINISHED'}
        assert p.expand_xy == 0
        np.testing.assert_array_equal(coordinates(cloth), original)
        assert cloth.vertex_groups['Lining'].weight(8) == 1
    p.seam_group = ''
    # Lowering this rotated garment must affect local Y, not its scaled Z.
    # A zero-strength wrap keeps the entire starting translation.
    p.start_alignment, p.alignment_z = 'MANUAL', -0.013
    assert bpy.ops.efit.fit() == {'FINISHED'}
    np.testing.assert_allclose(coordinates(cloth), original + [0, -.013, .002], atol=1e-7)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.alignment_z = 0
    # The 4 mm Y shift alone adds 2 mm to local Z. Depth adds a
    # further +/-1 mm. Width must not change those depths, or vice versa.
    for solver, direction in (('CONSTRAINED', 'WIDTH'), ('CLASSIC', 'DEPTH')):
        p.fit_solver = solver
        p.start_alignment, p.expand_xy, p.expand_direction = 'MANUAL', 20, direction
        target = original.copy()
        if direction == 'WIDTH':
            target[:, 0] = expected[:, 0]
            target[:, 2] += .002
        else:
            target[:, 2] = expected[:, 2]
        assert bpy.ops.efit.fit() == {'FINISHED'}
        p.show_start_position = True
        np.testing.assert_allclose(coordinates(cloth), target, atol=1e-7)
        if direction == 'WIDTH':
            p.show_start_position = False
            assert bpy.ops.efit.preview_apply() == {'FINISHED'}
            np.testing.assert_allclose(coordinates(cloth), target, atol=1e-7)
            assert bpy.ops.efit.remove() == {'FINISHED'}
        else:
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert p.expand_direction == 'BOTH'
        np.testing.assert_array_equal(coordinates(cloth), original)


def _check_local_room(p):
    # A tight front panel with a loose lining just 1 mm behind it.
    # In X the panel spans +/-50 mm. Its end rows are 2 mm from fixed
    # fabric, while the middle row has 50 mm of room on either side.
    panel = [(x, y, 10) for y in (-52, -50, 0, 50, 52) for x in (-50, 50)]
    faces = [(i, i+1, i+3, i+2) for i in range(0, 8, 2)]
    cloth = mesh_object('Panel and lining', panel + square(0, 0, 9, 45), faces + [(10, 11, 12, 13)])
    p.clothing_obj = cloth
    initial = coordinates(cloth)
    name = group(cloth, 'Center', list(range(2, 8)))
    for source in ('GROUP', 'SELECTION'):
        p.start_alignment, p.expand_xy, p.alignment_y = 'MANUAL', 10, .003
        p.alignment_z = .006
        p.expand_area = source
        if source == 'GROUP':
            p.expand_group = name
        else:
            bpy.ops.object.select_all(action='DESELECT')
            cloth.select_set(True)
            bpy.context.view_layer.objects.active = cloth
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='DESELECT')
            bpy.ops.object.mode_set(mode='OBJECT')
            for v in cloth.data.vertices:
                v.select = 2 <= v.index < 8
            bpy.ops.object.mode_set(mode='EDIT')
        assert bpy.ops.efit.fit() == {'FINISHED'}
        p.show_start_position = True
        change = coordinates(cloth) - initial - [0, .003, .006]
        np.testing.assert_allclose(change[[0, 1, 8, 9, 10, 11, 12, 13]], 0, atol=1e-7)
        np.testing.assert_allclose(change[4:6], [[-.005, 0, 0], [.005, 0, 0]], atol=1e-7)
        assert 0 < np.linalg.norm(change[2]) <= .0004
        p.show_start_position = False
        np.testing.assert_allclose(coordinates(cloth), initial + change + [0, .003, .006], atol=1e-7)
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert p.expand_area == 'ALL' and not p.expand_group
        np.testing.assert_array_equal(coordinates(cloth), initial)

    p.alignment_z = 0
    # Never turn a missing area into an all-over resize.
    for v in cloth.data.vertices:
        v.select = False
    p.start_alignment, p.expand_xy = 'MANUAL', 10
    for source in ('SELECTION', 'GROUP'):
        p.expand_area = source
        try:
            bpy.ops.efit.fit()
        except RuntimeError as exc:
            assert 'Edit Mode' in str(exc) or 'clothing group' in str(exc), exc
        else:
            raise AssertionError('Expanded the whole garment for an empty area')
        assert not fit_session.has_live_preview()
        np.testing.assert_array_equal(coordinates(cloth), initial)

    # Moving the right edge of the panel from 50 to 55 mm crosses a
    # separate strip at 52 mm, even though all the vertices clear it.
    strip = [(52, y, z) for y, z in [(-10, 8), (10, 8), (10, 12), (-10, 12)]]
    cloth = mesh_object('Side trim', panel + strip, faces + [(10, 11, 12, 13)])
    p.clothing_obj = cloth
    p.expand_group = group(cloth, 'Panel', list(range(10)))
    before = coordinates(cloth)
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'crossed' in str(exc), exc
    else:
        raise AssertionError('Allowed the panel to cross the trim')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(cloth), before)
    # Depth alone should clear the side strip. The panel is free to
    # grow from 104 to 114.4 mm front to back, never toward the trim.
    p.alignment_y = 0
    p.expand_direction = 'DEPTH'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    p.show_start_position = True
    moved = coordinates(cloth)
    np.testing.assert_allclose(moved[:10, 0], before[:10, 0], atol=1e-7)
    np.testing.assert_allclose(moved[[0, 8], 1] - before[[0, 8], 1], [-.0052, .0052], atol=1e-7)
    np.testing.assert_array_equal(moved[10:], before[10:])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)


def _check_roomy_sleeves(p):
    # The target has much shorter arms, but its torso is nearly as wide
    # as the coat and sits 25 mm forward of the shoulder line.
    def mannequin(name, garment):
        points, panels = [], []

        def tube(rings, sign=1):
            for n, ring in enumerate(rings):
                base = len(points)
                points.extend(ring)
                if n:
                    for i in range(4):
                        a, b = base + i, base + (i + 1) % 4
                        panels.append((a - 4, b - 4, b, a)[::sign])

        if garment:
            tube(square(0, 0, z, 65) for z in (700, 800, 900, 980))
            arm = [(x, 40) for x in (65, 205, 330, 455, 580)]
        else:
            tube(square(0, -25, z, 60) for z in (0, 1020))
            arm = [(65, 30), (400, 15), (450, 30), (500, 30)]
        for sign in (-1, 1):
            tube(([(sign * x, y, z) for y, z, _ in square(0, 1000 if garment else 1000 - x / 2, 0, r)]
                  for x, r in arm), sign)
        return mesh_object(name, points, panels)

    cloth = mannequin('Loose coat', True)
    p.body_obj, p.clothing_obj = mannequin('Short arms', False), cloth
    p.start_alignment, p.fit_solver = 'LANDMARKS', 'CLASSIC'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    preview = coordinates(cloth)
    rings = preview.reshape(-1, 4, 3) * 1000
    torso = rings[:4]
    assert np.all(torso[:, :, 0] * [-1, 1, 1, -1] > 60)
    assert np.all(torso[:, :2, 1] < -85) and np.all(torso[:, 2:, 1] > 35)
    assert np.all(np.ptp(torso[:, :, 1], axis=1) < 150)

    for sign, sleeve in ((-1, rings[5:9]), (1, rings[10:14])):
        # Project each ring perpendicular to the known arm axis. The
        # entire arm projects inside ±30 by ±27 mm (30 / sqrt(1.25)).
        x, y, z = sleeve.transpose(2, 0, 1)
        np.testing.assert_allclose(sign * x.mean(axis=1), [160, 240, 320, 400], atol=15)
        h = (z + sign * x / 2 - 1000) / np.sqrt(1.25)
        dy = np.roll(y, -1, axis=1) - y
        dh = np.roll(h, -1, axis=1) - h
        for u, v in ((-30, -27), (30, -27), (30, 27), (-30, 27)):
            assert np.all(dy * (v - h) - dh * (u - y) > 0), 'Arm escaped the sleeve'
        area = (y[-1] * dh[-1] - h[-1] * dy[-1]).sum() / 2
        np.testing.assert_allclose(area, 80 * 80, rtol=.01)
    from elastic_fit.opening_check import placement
    for seed, side, opposite, target in ((32, 'RIGHT', 'LEFT', 12), (52, 'LEFT', 'RIGHT', 28)):
        rim = f'rows:{seed}'
        hint = placement(bpy.context, 'SUGGEST', opening=rim, side=side)
        assert hint['status'] == 'UNRESOLVED' and hint['correspondence'] == 'unconfirmed', hint
        conflict = placement(bpy.context, 'SUGGEST', opening=rim, side=opposite)
        assert conflict['correspondence'] == 'conflicting', conflict
        ring = 'rows:' + ','.join(map(str, range(target, target + 4)))
        result = placement(bpy.context, 'CHECK', opening=rim, target=ring, station_mm=20)
        assert result['status'] == 'VERIFIED', result
    placement(bpy.context, 'CLEAR')
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), preview)
    assert bpy.ops.efit.remove() == {'FINISHED'}


def _check_sleeves(p):
    # Horizontal open tubes. The wrists are the narrowest sections, at ±400 mm.
    # The hands continue to ±500. No names, weights or source body identify them.
    def mannequin(name, garment, *, one_piece=False, recessed=False):
        if one_piece:
            points, panels = _seat_fixture(garment, recessed)
        else:
            points = square(0, 0, 700 if garment else 0, 65) + square(0, 0, 1020, 65)
            panels = [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]
        for sign in (-1, 1):
            sections = [(65, 40), (450, 40)] if garment else [(65, 30), (400, 15), (450, 30), (500, 30)]
            for n, (x, radius) in enumerate(sections):
                offset = len(points)
                z = 1000 if garment else 1000 - x * 0.5
                points.extend((sign * x, y, h) for y, h, _ in square(0, z, 0, radius))
                if n:
                    panels.extend((offset - 4 + j, offset - 4 + (j + 1) % 4, offset + (j + 1) % 4, offset + j) for j in range(4))
        if garment and not one_piece:
            # A raised pocket over a lining just inside the torso.
            for y in (60, 115):
                offset = len(points)
                points.extend((x, y, z) for x, z in [(-15, 820), (-15, 870), (15, 870), (15, 820)])
                panels.append(tuple(range(offset, offset + 4)))
        return mesh_object(name, points, panels)

    cloth = mannequin('Coat', True)
    target = mannequin('Target', False)
    target.location.x = 0.25
    p.body_obj, p.clothing_obj = target, cloth
    p.fit_solver, p.proxy_triangles = 'CLASSIC', 10000
    p.start_alignment = 'LANDMARKS'
    p.sleeve_fullness = 1
    p.sleeve_reach = 0.97
    p.fit_amount, p.offset = 1, 0.008
    initial = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    result = coordinates(cloth)
    # The 65 mm torso needs the lining lifted to 73 mm. The 55 mm
    # pocket must still stand at least halfway out, not wrap flat.
    np.testing.assert_allclose(result[-8:-4, 1], .073, atol=1e-6)
    assert np.min(result[-4:, 1] - result[-8:-4, 1]) > .0275
    p.proximity_mode = 'PRE_FIT'
    p.proximity_start, p.proximity_end = .1, .2
    p.use_proximity_falloff = True
    np.testing.assert_allclose(coordinates(cloth)[-8:, 1], .073, atol=1e-6)
    p.use_proximity_falloff = False
    np.testing.assert_allclose(coordinates(cloth), result, atol=1e-6)
    for rows, x in ((slice(12, 16), -0.4), (slice(20, 24), 0.4)):
        cuff = result[rows]
        np.testing.assert_allclose(cuff.mean(axis=0), [x + 0.25, 0, 0.8], atol=0.006)
        np.testing.assert_allclose(np.ptp(cuff[:, 1]), 0.08, atol=1e-6)
    p.show_start_position = True
    np.testing.assert_allclose(coordinates(cloth)[12:16], result[12:16], atol=1e-6)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), initial)
    p.start_alignment = 'BODYSUIT'
    try:
        fit_session.start(bpy.context, cloth, target, p)
    except ValueError as exc:
        assert 'seat' in str(exc)
    else:
        raise AssertionError('A separate top was stretched to a nonexistent pelvis')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(cloth), initial)

    cloth = mannequin('One piece', True, one_piece=True)
    p.body_obj, p.clothing_obj = mannequin('Legs', False, one_piece=True), cloth
    p.start_alignment, p.offset = 'BODYSUIT', .012
    p.smooth_iterations = p.disp_smooth_passes = 0
    assert bpy.ops.efit.fit() == {'FINISHED'}
    fitted = coordinates(cloth)
    # A 12 mm offset from either thigh would swap sides in a 22 mm gap.
    left, right = fitted[20:22, 0]
    assert -.011 < left < -.007 and .007 < right < .011
    # Only the 65 mm back lies under this strip, not the 125 mm outer hip.
    np.testing.assert_allclose(fitted[6:8, 1], .065 + .012, atol=.001)
    # The turned edge runs 0.6 mm behind the panel. Wrapping the two
    # rows independently puts both on the same plane, erasing the fold.
    assert np.all(fitted[22:24, 1] - fitted[6:8, 1] > .0005)
    p.show_start_position = True
    assert np.max(coordinates(cloth)[6:8, 1]) < .080
    p.show_start_position = False
    np.testing.assert_allclose(coordinates(cloth), fitted, atol=1e-6)
    # At partial wrap the recessed lining must clear the flat 65 mm
    # back, but not overshoot the requested 5 mm gap.
    p.fit_amount, p.offset = .67, .005
    lining = coordinates(cloth)[26:30, 1]
    assert np.all((lining > .065) & (lining <= .070))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

    # A back with a 16 mm central recess. The panel must follow the
    # slopes without sliding sideways or collapsing the turned hem.
    p.body_obj = mannequin('Recessed', False, one_piece=True, recessed=True)
    p.start_alignment, p.offset = 'BODYSUIT', .007
    assert bpy.ops.efit.fit() == {'FINISHED'}
    strip = coordinates(cloth)
    x, y = strip[6:8, :2].T
    np.testing.assert_allclose(x, fitted[6:8, 0], atol=1e-6)
    # At the strip edges, allow up to 4 mm of air in depth above
    # y = 49 + 1.6 |x| (mm). Nearest-point distance hides this excess.
    depth = y - (.049 + 1.6 * np.abs(x))
    assert np.all((depth > .001) & (depth < .004)), depth
    assert np.all(strip[22:24, 1] - y > .0005)
    # The far edge of the turn must stay outside the panel too.
    panel = BVHTree.FromPolygons(strip.tolist(), [(6, 7, 11, 10)])
    hem = BVHTree.FromPolygons(strip.tolist(), [(23, 22, 24, 25)])
    assert not panel.overlap(hem)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}
    _check_roomy_sleeves(p)
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}


def _seat_fixture(garment, recessed):
    width = 9 if garment else 10
    section = [(-width, -65), (width, -65), (width, 65), (-width, 65)]
    levels = (500, 570, 755, 880, 1020)
    points = [(x, y, z) for z in levels for x, y in section]
    panels = [(i, i + 1, i + 5, i + 4) for i in range(0, 16, 4 if recessed else 2)]
    if garment:
        points.extend([(-9, 0, 500), (9, 0, 500)])
        panels.extend([(20, 21, 1, 0), (3, 2, 21, 20)])
        points.extend([(9, 65.6, 570), (-9, 65.6, 570), (9, 65.6, 580), (-9, 65.6, 580)])
        panels.extend([(7, 6, 22, 23), (23, 22, 24, 25)])
        points.extend([(-6, 44, 740), (6, 44, 740), (6, 44, 765), (-6, 44, 765)])
        panels.append((26, 27, 28, 29))
    else:
        panels.append((3, 2, 1, 0))
        for x in (-11, 11):
            i = len(points)
            points.extend([(x, -46, 0), (x, 46, 0), (x, 46, 500), (x, -46, 500)])
            panels.append((i, i + 1, i + 2, i + 3) if x < 0 else (i + 3, i + 2, i + 1, i))
        points.extend([(35, 125, 570), (35, 125, 600)])
        panels.append((6, 10, 29, 28))
        if recessed:
            center = len(points)
            points.extend((0, 49, z) for z in levels)
            for j in range(len(levels) - 1):
                i, r = 4 * j, center + j
                panels.extend([(i + 2, r, r + 1, i + 6), (r, i + 3, i + 7, r + 1)])
    return points, panels


def _check_inspection(p):
    from elastic_fit import inspection

    # Open plane at z=0. Double the clothing's local heights in world space.
    # One crossing also has a near and a far corner; it should stay red.
    p.body_obj = mesh_object('Open body', square(0, 0, 0, 100), [(0, 1, 2, 3)])
    points = [(-80, -6, -.25), (-65, -6, 1), (-80, 6, 5),
              (-50, -6, .25), (-35, -6, 2), (-50, 6, 2),
              (30, -6, 2), (45, -6, 2), (30, 6, 5)]
    # A vertical triangle cuts both tessellated halves of a quad.
    points += square(0, 0, 2, 8) + [(0, -9, 1), (0, -9, 3), (0, 19, 2.5)]
    # Faces 6 and 7 meet along a spatial seam but share only indexed vertex 16.
    # Faces 6, 8 and 9 share indexed edge (17, 18). Face 8 clears the gap
    # and bridges to another near face, 10, in the same whole component.
    points += [(60, 0, .25), (75, 0, 2), (60, 8, 2), (75, 0, 2), (60, 0, 3),
               (75, 8, 2), (70, 5, .25), (60, 13, .25)]
    faces = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (9, 10, 11, 12), (13, 14, 15),
             (16, 17, 18), (19, 16, 20), (17, 21, 18), (17, 18, 22), (18, 21, 23)]
    cloth = mesh_object('Inspection patches', points, faces)
    cloth.scale.z = 2
    bpy.context.view_layer.update()
    p.clothing_obj = cloth
    p.fit_solver, p.proxy_triangles = 'CLASSIC', 10000
    p.fit_amount = p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.auto_correct_clipping = False
    p.minimum_clearance, p.inspection_max_gap = .001, .008
    before, body_before = coordinates(cloth), coordinates(p.body_obj)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    result = inspection.show(bpy.context)
    assert result['crossing_triangles'] == 1 and result['crossing_vertices'] == [0, 1, 2], result
    assert result['inside_vertices'] is None and result['max_inside_depth'] is None
    assert result['gap_method'] == 'unsigned_vertices' and 'contact_triangles' not in result
    assert result['near_triangles'] == 5 and result['unmeasured_vertices'] == 0, result
    assert result['far_triangles'] == 1 and result['self_overlap_triangles'] == 3, result
    areas = result['areas']
    assert [(a['component'], a['number'], tuple(a['triangles'])) for a in areas] == [
        (1, 1, (0,)), (2, 1, (1,)), (3, 1, (2,)), (4, 1, (3, 4)), (5, 1, (5,)),
        (6, 1, (6, 9)), (6, 2, (10,)), (7, 1, (7,)),
    ], areas
    assert tuple(areas[0]['contact_triangles']) == (0,) and not areas[0]['near_triangles']
    assert tuple(areas[5]['near_triangles']) == (6, 9) and tuple(areas[5]['vertices']) == (16, 17, 18, 22)
    assert not areas[0]['inside_vertices'] and areas[0]['limitations'] and areas[0]['guidance']
    assert isinstance(result['geometry_id'], str) and result['geometry_id']
    assert inspection.visible() and inspection.current_area() is None

    def select(action, component, number):
        assert bpy.ops.efit.inspect_fit(action=action) == {'FINISHED'}
        area = inspection.current_area()
        assert is_dataclass(area) and not isinstance(area, type)
        assert (area.component, area.number) == (component, number)
        return area

    first = select('NEXT', 1, 1)
    assert tuple(first.triangles) == (0,)
    try:
        first.number = 99
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError('The selected area can be edited')
    select('PREVIOUS', 7, 1)
    select('NEXT', 1, 1)
    select('NEXT', 2, 1)
    assert bpy.ops.efit.inspect_fit(action='ALL') == {'FINISHED'}
    assert inspection.visible() and inspection.current_area() is None
    select('PREVIOUS', 7, 1)
    assert bpy.ops.efit.inspect_fit(action='HIDE') == {'FINISHED'}
    assert not inspection.visible() and inspection.current_area() is None

    # The high corner is 10 mm from the body. An artist can allow that room
    # or switch the upper threshold off altogether without refitting.
    inspection.show(bpy.context)
    select('NEXT', 1, 1)
    for maximum in (.012, 0):
        p.inspection_max_gap = maximum
        assert inspection.current_area() is None
        updated = inspection.show(bpy.context)
        assert updated['far_triangles'] == 0 and updated['geometry_id'] == result['geometry_id']
        assert all(2 not in a['triangles'] for a in updated['areas'])
    np.testing.assert_array_equal(coordinates(cloth), before)
    np.testing.assert_array_equal(coordinates(p.body_obj), body_before)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    assert not inspection.visible() and inspection.current_area() is None


def _check_touchup(p):
    from elastic_fit import inspection, touchup

    _check_inspection(p)

    body, cloth, _, _ = fixture(False)
    p.body_obj, p.clothing_obj = body, cloth
    # A world-space lookup on the origin-relative body would hit a side wall.
    body.location.x = cloth.location.x = 0.5
    bpy.context.view_layer.update()
    p.fit_solver, p.proxy_triangles = 'CLASSIC', 10000
    p.fit_amount = p.smooth_iterations = 0
    p.post_laplacian = False
    p.disp_smooth_passes = 0
    p.auto_correct_clipping = True
    before = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert bpy.ops.efit.inspect_fit() == {'FINISHED'}
    assert inspection.visible()
    ctx = bpy.context
    p.touchup_radius, p.touchup_strength = 0.01, 0.002
    touchup.edit(ctx, 'PIN', 0, p.touchup_radius)
    assert not inspection.visible()
    body.location.x += 0.25
    ctx.view_layer.update()
    try:
        touchup.edit(ctx, 'OUT', 1, 0.2, p.touchup_strength)
    except ValueError as exc:
        assert 'body changed' in str(exc)
    else:
        raise AssertionError('Touch-up used an outdated body surface')
    np.testing.assert_array_equal(coordinates(cloth), before)
    body.location.x -= 0.25
    ctx.view_layer.update()
    touchup.edit(ctx, 'OUT', 1, 0.2, p.touchup_strength)
    raised = coordinates(cloth)
    np.testing.assert_allclose(raised[1] - before[1], [0, 0, 0.002], atol=1e-7)
    np.testing.assert_array_equal(raised[[0, 4, 5, 6, 7]], before[[0, 4, 5, 6, 7]])
    assert bpy.ops.efit.touch_up(mode='UNDO') == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)
    # The closed box has a panel buried 12 mm and another 5 mm above it.
    # An 8 mm limit must not mistake penetration depth for excess room.
    p.inspection_max_gap = .008
    result = inspection.show(ctx)
    assert result['pinned_vertices'] == 1 and result['inside_vertices'] == 4
    assert result['far_triangles'] == 0 and result['self_overlap_triangles'] == 0
    np.testing.assert_allclose(result['max_inside_depth'], .012, atol=1e-7)
    (embedded,) = [a for a in result['areas'] if 0 in a['triangles']]
    assert tuple(embedded['triangles']) == tuple(embedded['contact_triangles']) == (0, 1)
    assert tuple(embedded['inside_vertices']) == (0, 1, 2, 3)
    assert any('pin' in role['kind'].lower() and tuple(role['vertices']) == (0,) for role in embedded['roles'])
    touchup.edit(ctx, 'UNPIN', 0, 0.01)
    touchup.edit(ctx, 'IN', 0, 0.01, 0.001)
    touchup.edit(ctx, 'RESTORE', 0, 0.01, 0.002)
    np.testing.assert_allclose(coordinates(cloth), before, atol=1e-7)
    touchup.edit(ctx, 'MOVE', 1, 0.05, delta=(0, 0, 0.002))
    touchup.edit(ctx, 'RELAX', 1, 0.01, 0.001)
    assert coordinates(cloth)[1, 2] < raised[1, 2]
    assert bpy.ops.efit.touch_up(mode='RESET') == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)
    touchup.edit(ctx, 'OUT', 2)
    final = coordinates(cloth)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), final)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}


def _check_placed_layers(p):
    from elastic_fit import touchup

    # A raised panel shares the lining's footprint. Drag it toward the
    # lining without dragging the lining too, then wrap with normal smoothing.
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}
    body, cloth, _, _ = fixture(False)
    cloth.data.clear_geometry()
    # Give corrective smoothing interior edges. A single two-triangle
    # square degenerates under ten Blender smoothing passes.
    axis = np.linspace(-20, 20, 7)
    n = len(axis)
    layer = n * n
    points = [(x, y, z) for z in (5, 20) for y in axis for x in axis]
    faces = []
    for base in (0, layer):
        for y in range(n - 1):
            for x in range(n - 1):
                i = base + n * y + x
                faces.extend(((i, i + 1, i + n + 1), (i, i + n + 1, i + n)))
    cloth.data.from_pydata((np.array(points) * .001).tolist(), [], faces)
    p.body_obj, p.clothing_obj, p.start_alignment = body, cloth, 'MANUAL'
    p.fit_amount, p.offset, p.proxy_triangles = .67, .005, 10000
    bpy.context.view_layer.update()
    assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
    touchup.edit(bpy.context, 'MOVE', layer, .25, delta=(0, 0, -.003))
    placed = coordinates(cloth)
    np.testing.assert_allclose(placed[:layer, 2], .005, atol=1e-6)
    np.testing.assert_allclose(placed[layer:, 2], .017, atol=1e-6)
    p.show_start_position = False
    fitted = coordinates(cloth)
    # Both planes wrap to 5 mm. The remaining 33% of 12 mm is 3.96 mm;
    # a stale wrap computed before the drag would erase another 2.01 mm.
    np.testing.assert_allclose(fitted[:layer, 2], .005, atol=.001)
    separation = fitted[layer:, 2] - fitted[:layer, 2]
    np.testing.assert_allclose(separation, .00396, atol=.0001)
    tree = BVHTree.FromPolygons(fitted.tolist(), faces, all_triangles=True)
    assert not any(i < len(faces) // 2 <= j for i, j in tree.overlap(tree))
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_allclose(coordinates(cloth), fitted, atol=1e-6)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_allclose(coordinates(cloth), np.array(points) * .001, atol=1e-7)
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}


def _check_preview_candidates(p):
    from elastic_fit import geometry, inspection, touchup
    from elastic_fit.candidate_apply import apply_correction
    from elastic_fit.candidate_preview import evaluate_preview, generate_preview
    from elastic_fit.candidate_review import review
    from elastic_fit.clearance import TriangleSurface

    ctx = bpy.context
    body, demo, _, _ = fixture(False)
    # Two buried panels at different depths, a clear upright lining over the
    # shallow panel, and a panel just beyond the box's right wall.
    points = [(-75, 15, -2), (-35, 15, -2), (-75, 55, -2),
              (12, -35, -8), (52, -35, -8), (12, 5, -8),
              (-55, 20, 4), (-55, 30, 4), (-55, 20, 12),
              (135, 15, -2), (145, 15, -2), (135, 25, -2)]
    cloth = mesh_object('Candidate panels', points, [(i, i + 1, i + 2) for i in range(0, len(points), 3)])
    cloth.data.uv_layers.new(name='Cut').data[1].uv = (0.125, 0.75)
    cloth.data.attributes.new('Hem mark', 'INT', 'POINT').data[1].value = 42
    cloth.data.materials.append(bpy.data.materials.new('Candidate fabric'))
    cloth.data.materials.append(bpy.data.materials.new('Candidate lining'))
    cloth.data.polygons[2].material_index = 1
    group(cloth, 'Lining weights', [6, 7, 8])
    p.body_obj, p.clothing_obj = body, cloth
    p.start_alignment, p.fit_solver, p.proxy_triangles = 'MANUAL', 'CLASSIC', 10000
    p.fit_amount = p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.use_proximity_falloff = p.auto_correct_clipping = False
    p.minimum_clearance, p.inspection_max_gap, p.repair_strain = .001, 0, 20

    def snapshot(*, preview_effects=True):
        owner, preview = fit_session.current(ctx)
        mesh = cloth.data
        return (
            owner, id(preview), p.clothing_obj, p.body_obj, mesh, body.data,
            coordinates(cloth).tobytes() if preview_effects else None, coordinates(body).tobytes(),
            tuple(tuple(face.vertices) for face in mesh.polygons),
            tuple((uv.name, tuple(tuple(corner.uv) for corner in uv.data)) for uv in mesh.uv_layers),
            tuple(v.value for v in mesh.attributes['Hem mark'].data),
            tuple(mesh.materials), tuple(face.material_index for face in mesh.polygons),
            tuple(g.name for g in cloth.vertex_groups),
            tuple(tuple((g.group, g.weight) for g in v.groups) for v in mesh.vertices),
            cloth.matrix_basis.copy(), body.matrix_basis.copy(), tuple(cloth.modifiers), tuple(body.modifiers),
            (p.fit_amount, p.start_alignment, p.fit_solver, p.minimum_clearance, p.inspection_max_gap, p.repair_strain),
            (inspection.visible(), inspection.summary(), inspection.current_area()) if preview_effects else None,
            ctx.active_object, set(ctx.selected_objects), ctx.mode,
            set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.shape_keys), set(bpy.data.materials),
        )

    def expect(outcome, operation, target, *, fields=None, **options):
        before = snapshot()
        result = evaluate_preview(ctx, operation, iter(target), **options)
        assert snapshot() == before, (operation, 'candidate changed live state')
        json.dumps(result, allow_nan=False)
        assert result['outcome'] == outcome, result
        if outcome == 'REJECTED':
            assert result['reasons'], result
        for key, value in (fields or {}).items():
            assert result[key] == value, result

    def generate(target, **options):
        before = snapshot()
        result = generate_preview(ctx, iter(target), **options)
        assert snapshot() == before, 'Generation changed live state'
        json.dumps(result, allow_nan=False)
        return result

    def review_unchanged(action, **options):
        before = snapshot()
        try:
            result = review(ctx, action, **options)
        finally:
            assert snapshot() == before, (action, 'Review changed live state')
        json.dumps(result, allow_nan=False)
        return result

    def select_candidate(opened, candidate_id=None):
        if candidate_id is None:
            candidate_id = next((c['candidate_id'] for c in opened['comparison']['candidates'] if c['outcome'] == 'ACCEPTABLE'), None)
            assert candidate_id is not None, opened
        for _ in range(opened['count']):
            if opened['current'] == candidate_id:
                return opened
            opened = review_unchanged('NEXT', revision=opened['revision'])
        raise AssertionError(('Candidate not selectable', candidate_id, opened))

    def refuse(revision, candidate_id):
        status = review_unchanged('STATUS')
        before = snapshot()
        result = apply_correction(ctx, revision=revision, candidate_id=candidate_id)
        assert snapshot() == before and review_unchanged('STATUS') == status, result
        json.dumps(result, allow_nan=False)
        assert result['applied'] is False and result['rollback'] == 'not_needed' and result['error'], result
        assert (result['revision'], result['candidate_id']) == (revision, candidate_id), result

    def commit_candidate(selected, generation, *, undo_steps=None, operator=False):
        revision, candidate_id = selected['revision'], selected['current']
        assert generation['revision'] == revision, (selected, generation)
        trial, = (c for c in generation['candidates'] if c.get('candidate_id') == candidate_id)
        assert selected['current'] != selected['original'] and trial['outcome'] == 'ACCEPTABLE', selected
        # The clothing transform is identity. The detached trial's measured
        # world coordinates are the exact local rows the artist selected.
        expected = coordinates(cloth)
        expected[trial['changed_vertices']] = trial['coordinates']
        unchanged = snapshot(preview_effects=False)
        if operator:
            assert bpy.ops.efit.apply_correction(revision=revision, candidate_id=candidate_id) == {'FINISHED'}
        else:
            result = apply_correction(ctx, revision=revision, candidate_id=candidate_id)
            json.dumps(result, allow_nan=False)
            assert result['applied'] is True and result['stage'] == 'verified' and result['rollback'] == 'not_needed', result
            assert (result['revision'], result['candidate_id']) == (revision, candidate_id), result
            assert result['resulting_revision'] and result['resulting_revision'] != revision, result
            assert result['changed_vertices'] == trial['changed_vertices'] and result['affected_triangles'] == trial['affected_triangles'], result
            assert 'readback' in result and result['verification']['outcome'] == 'ACCEPTABLE', result
            assert result['undo_steps'] == undo_steps, result
        np.testing.assert_array_equal(coordinates(cloth), expected)
        assert snapshot(preview_effects=False) == unchanged, 'Correction changed unrelated Blender data'
        assert not inspection.visible() and inspection.current_area() is None
        assert review_unchanged('STATUS') == {'active': False}
        return expected

    # Keep a distinct Saved fit underneath the new Preview. Apply must
    # retire Review, and Cancel and Remove Fit must restore their own starts.
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    applied = coordinates(cloth)
    # A selectable correction is only an overlay until Use in Preview.
    select_candidate(review_unchanged('START', target=(1,)))
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), applied)
    assert review(ctx, 'STATUS') == {'active': False}
    cloth.data.vertices[8].co.z += .001
    cloth.data.update()
    second_start = coordinates(cloth)
    # Apply retires the first placement. Request Manual again for the brush trial.
    p.start_alignment = 'MANUAL'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    body.select_set(True)
    ctx.view_layer.objects.active = body
    assert ctx.active_object == body and set(ctx.selected_objects) == {body, cloth}

    expect('NO_IMPROVEMENT', 'IDENTITY', (0, 1),
           fields=dict(changed_vertices=[], outside_vertices=[], resolved=[], remaining=[0, 1], introduced=[]))
    # +4 mm clears the 2 mm penetration but not the 8 mm penetration.
    expect('ACCEPTABLE', 'TRANSLATE', (0,), delta=(0, 0, .004),
           fields=dict(changed_vertices=[0, 1, 2], outside_vertices=[], resolved=[0], remaining=[], introduced=[]))
    expect('IMPROVED_INCOMPLETE', 'TRANSLATE', (0, 1), delta=(0, 0, .004),
           fields=dict(changed_vertices=list(range(6)), outside_vertices=[], resolved=[0], remaining=[1], introduced=[]))
    expect('ACCEPTABLE', 'REPAIR', (0, 1),
           fields=dict(outside_vertices=[], resolved=[0, 1], remaining=[], introduced=[]))
    # Relax moves only the selected corner in its plane, so it cannot lift
    # the submerged triangle. A no-op brush must not pass on outcome alone.
    expect('NO_IMPROVEMENT', 'RELAX', (0,), vertex=0, radius=.001, strength=.001,
           fields=dict(changed_vertices=[0], outside_vertices=[], resolved=[], remaining=[0], introduced=[]))

    # Moving left trades one penetration for another without stretching.
    expect('REJECTED', 'TRANSLATE', (0, 3), delta=(-.09, 0, 0),
           fields=dict(resolved=[0], introduced=[3]))
    # Lifting farther clears the body but cuts the previously clear lining.
    expect('REJECTED', 'TRANSLATE', (0,), delta=(0, 0, .008))

    inspection.show(ctx)
    assert bpy.ops.efit.inspect_fit(action='NEXT') == {'FINISHED'}
    assert inspection.current_area() is not None
    limited = generate((0, 1), budget=1)
    identity, = limited['candidates']
    assert identity['operation'] == 'IDENTITY' and identity['outcome'] == 'NO_IMPROVEMENT', limited
    assert identity['changed_vertices'] == identity['coordinates'] == [] and identity['remaining'] == [0, 1], identity
    invalid = generate((0, len(cloth.data.polygons)))
    assert invalid['status'] in ('INCONCLUSIVE', 'BLOCKED') and invalid['candidates'] == [], invalid

    opened = review_unchanged('START', target=(0,))
    refuse(opened['revision'], opened['current'])  # Original
    stale = select_candidate(opened)
    p.fit_amount = .125
    assert review_unchanged('STATUS') == {'active': False}
    refuse(stale['revision'], stale['current'])
    p.fit_amount = 0

    # A pinned buried corner cannot be lifted. A real alternative that
    # moves the other corners is still not eligible to write the Preview.
    assert touchup.edit(ctx, 'PIN', 0, .001)['pinned'] == 1
    opened = review_unchanged('START', target=(0,))
    alternatives = [c for c in opened['comparison']['candidates'] if c['candidate_id'] and c.get('changed_vertices')]
    assert alternatives and all(c['outcome'] != 'ACCEPTABLE' for c in alternatives), opened
    blocked = select_candidate(opened, alternatives[0]['candidate_id'])
    refuse(blocked['revision'], blocked['current'])
    assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 0

    base = coordinates(cloth)
    pinned = touchup.edit(ctx, 'PIN', 9, .001)
    assert (pinned['pinned'], pinned['undo_steps']) == (1, 1), pinned
    dab = touchup.edit(ctx, 'MOVE', 10, .001, delta=(0, 0, .0005))
    assert (dab['changed'], dab['pinned'], dab['undo_steps']) == (1, 1, 2), dab
    brushed = coordinates(cloth)
    expected = base.copy()
    expected[10, 2] += .0005
    np.testing.assert_allclose(brushed, expected, atol=1e-9, rtol=0)
    assert inspection.show(ctx)['pinned_vertices'] == 1
    assert bpy.ops.efit.inspect_fit(action='NEXT') == {'FINISHED'}
    assert inspection.current_area() is not None
    first_generation = generate((0,))
    chosen = select_candidate(review_unchanged('START', target=(0,), revision=first_generation['revision']))
    refuse(chosen['revision'], 'not-a-candidate')
    refuse('stale-revision', chosen['current'])
    first_final = commit_candidate(chosen, first_generation, undo_steps=3)
    np.testing.assert_array_equal(first_final[3:], brushed[3:])
    refuse(chosen['revision'], chosen['current'])

    second_generation = generate((1,))
    opened = review_unchanged('START', target=(1,), revision=second_generation['revision'])
    second = select_candidate(opened)
    refuse(chosen['revision'], second['current'])
    refuse(second['revision'], chosen['current'])
    second_final = commit_candidate(second, second_generation, undo_steps=4)
    np.testing.assert_array_equal(second_final[:3], first_final[:3])
    np.testing.assert_array_equal(second_final[6:], brushed[6:])

    undone = touchup.edit(ctx, 'UNDO')
    assert (undone['pinned'], undone['undo_steps']) == (1, 3), undone
    np.testing.assert_array_equal(coordinates(cloth), first_final)
    undone = touchup.edit(ctx, 'UNDO')
    assert (undone['pinned'], undone['undo_steps']) == (1, 2), undone
    np.testing.assert_array_equal(coordinates(cloth), brushed)
    undone = touchup.edit(ctx, 'UNDO')
    assert (undone['pinned'], undone['undo_steps']) == (1, 1), undone
    np.testing.assert_array_equal(coordinates(cloth), base)

    # Reset an interleaved pin, correction, and later brush. Then cancel a
    # fresh correction: Cancel restores pre-Preview, not the older Saved fit.
    generation = generate((0,))
    chosen = select_candidate(review_unchanged('START', target=(0,), revision=generation['revision']))
    corrected = commit_candidate(chosen, generation, undo_steps=2)
    brushed_after = touchup.edit(ctx, 'MOVE', 10, .001, delta=(0, 0, .0005))
    assert (brushed_after['pinned'], brushed_after['undo_steps']) == (1, 3), brushed_after
    np.testing.assert_array_equal(coordinates(cloth)[:3], corrected[:3])
    reset = touchup.edit(ctx, 'RESET')
    assert (reset['pinned'], reset['undo_steps']) == (0, 0), reset
    np.testing.assert_array_equal(coordinates(cloth), base)

    generation = generate((0,))
    chosen = select_candidate(review_unchanged('START', target=(0,), revision=generation['revision']))
    commit_candidate(chosen, generation, undo_steps=1)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), second_start)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    assert review(ctx, 'STATUS') == {'active': False}

    # The demo target consists of both triangles of the buried left panel.
    # Its disconnected right panel already sits 5 mm above the box.
    p.clothing_obj = cloth = demo
    cloth.data.attributes.new('Hem mark', 'INT', 'POINT').data[1].value = 73
    p.start_alignment = 'MANUAL'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    graph = ctx.evaluated_depsgraph_get()
    world, faces = geometry.world_geometry(cloth.evaluated_get(graph))
    shell = TriangleSurface(*geometry.body_geometry(body.evaluated_get(graph)))
    assert np.all(world[:4, 2] < 0) and np.all(world[4:, 2] > .001)
    generated = generate((0, 1))
    candidates = generated['candidates']
    assert isinstance(candidates, list) and 1 < len(candidates) <= 7, generated
    assert isinstance(generated['skipped'], list) and isinstance(generated['truncated'], bool), generated
    assert generated['revision'] and generated['baseline_id'] and candidates[0]['operation'] == 'IDENTITY', generated
    assert candidates[0]['candidate_id'] == generated['baseline_id'], generated
    assert all(c['revision'] == generated['revision'] for c in candidates), generated
    assert len({c['candidate_id'] for c in candidates}) == len(candidates), generated
    lifted = False
    for candidate in candidates:
        if candidate['outcome'] != 'ACCEPTABLE':
            continue
        assert candidate['resolved'] == [0, 1] and candidate['remaining'] == [], candidate
        rows = candidate['changed_vertices']
        xyz = np.asarray(candidate['coordinates'])
        assert xyz.shape == (len(rows), 3), candidate
        final = world.copy()
        final[rows] = xyz
        assert np.flatnonzero(np.any(final != world, axis=1)).tolist() == sorted(rows), candidate
        assert shell.assess(final, faces, p.minimum_clearance).geometry_id == candidate['candidate_id'], candidate
        lifted |= bool(np.all(final[:4, 2] > .001) and np.array_equal(final[4:], world[4:]))
    assert lifted, generated

    assert review_unchanged('STATUS') == {'active': False}
    inspection.show(ctx)
    assert bpy.ops.efit.inspect_fit(action='NEXT') == {'FINISHED'}
    assert tuple(inspection.current_area().triangles) == (0, 1)
    try:
        review_unchanged('START')
    except ValueError:
        pass
    else:
        raise AssertionError('Explicit Review START borrowed the inspection focus')

    # The Blender operator takes its target from the current inspection area.
    before = snapshot()
    assert bpy.ops.efit.review_fit(action='START') == {'FINISHED'}
    assert snapshot() == before, 'Opening Review changed the inspected Preview'
    revision = generated['revision']
    opened = review_unchanged('STATUS', revision=revision)
    original_id = generated['baseline_id']
    assert opened['active'] and opened['revision'] == revision and opened['target'] == [0, 1], opened
    assert opened['original'] == opened['current'] == original_id and opened['index'] == 0, opened
    assert opened['count'] > 1, opened
    comparison = opened['comparison']
    unchanged, = [c for c in comparison['candidates'] if c['candidate_id'] == original_id]
    assert unchanged['operation'] == 'IDENTITY' and unchanged['outcome'] == 'NO_IMPROVEMENT', unchanged
    by_id = {c['candidate_id']: c for c in candidates if c.get('candidate_id')}
    if comparison['recommendation'] is not None:
        assert by_id[comparison['recommendation']]['outcome'] == 'ACCEPTABLE', comparison

    last = review_unchanged('PREVIOUS', revision=revision)
    assert last['index'] == opened['count'] - 1 and last['current'] != original_id, last
    assert review_unchanged('NEXT', revision=revision)['current'] == original_id
    first = review_unchanged('NEXT', revision=revision)
    assert first['index'] == 1 and first['current'] in by_id and first['current'] != original_id, first
    assert review_unchanged('PREVIOUS', revision=revision)['current'] == original_id
    assert review_unchanged('NEXT', revision=revision)['current'] == first['current']
    restored = review_unchanged('ORIGINAL', revision=revision)
    assert restored['current'] == original_id and restored['index'] == 0, restored

    unsupported = review_unchanged('PREFER', revision=revision, preferences=('SILHOUETTE',))
    assert unsupported['comparison']['recommendation'] is None, unsupported
    cleared = review_unchanged('PREFER', revision=revision, preferences=())
    assert cleared['comparison'] == comparison and cleared['current'] == original_id, cleared
    assert review_unchanged('DISMISS', revision=revision) == {'active': False}
    assert review_unchanged('STATUS') == {'active': False}

    assert review_unchanged('START', target=iter((0, 1)), revision=revision)['active']
    try:
        review_unchanged('START', target=(len(demo.data.loop_triangles),))
    except ValueError:
        pass
    else:
        raise AssertionError('Review accepted a missing triangle')
    assert not review_unchanged('STATUS')['active']
    assert review_unchanged('START', target=(0, 1), revision=revision)['active']
    assert bpy.ops.efit.inspect_fit(action='ALL') == {'FINISHED'}
    assert not review_unchanged('STATUS')['active']
    assert review_unchanged('START', target=(0, 1))['active']
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    assert review(ctx, 'STATUS') == {'active': False}

    # Widen the static body so the repair's float32 padding sits comfortably
    # above the clearance tolerance but remains within Review resolution.
    # Only the demo's target panel is buried; both lifts can clear the body.
    body.scale.x = 2
    ctx.view_layer.update()
    demo_original = coordinates(cloth)
    p.start_alignment = 'MANUAL'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    generation = generate((0, 1))
    opened = review_unchanged('START', target=(0, 1), revision=generation['revision'])
    equivalent = opened['comparison']['equivalent']
    assert equivalent, opened
    # Pick the later of two distinct lifts. Using the first equivalent ID
    # must neither be accepted as an argument nor silently written instead.
    other_id, chosen_id = equivalent[0][:2]
    chosen = select_candidate(opened, chosen_id)
    refuse(chosen['revision'], other_id)
    assert bpy.ops.efit.apply_correction.get_rna_type().name == 'Use in Preview'
    final = commit_candidate(chosen, generation, operator=True)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), final)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), demo_original)
    body.scale.x = 1
    ctx.view_layer.update()

    # Translating the target keeps its own edge lengths but stretches the
    # neighboring 2 mm edges that share vertex 0 to over 20 mm.
    p.clothing_obj = cloth = mesh_object(
        'Candidate shared corner', [(0, 0, -2), (20, 0, -2), (0, 20, -2), (-2, 0, -2), (0, -2, -2)],
        [(0, 1, 2), (0, 3, 4)],
    )
    cloth.data.attributes.new('Hem mark', 'INT', 'POINT').data[1].value = 19
    assert bpy.ops.efit.fit() == {'FINISHED'}
    expect('REJECTED', 'TRANSLATE', (0,), delta=(0, 0, .020))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}


def check_alignment(body, p):
    from correction_transactions import check_transactions

    _check_placed_layers(p)
    _check_touchup(p)
    _check_preview_candidates(p)
    check_transactions(p)
    _check_sleeves(p)
    p.body_obj = body
    p.proxy_triangles = 10000
    p.fit_solver = 'CLASSIC'
    p.smooth_iterations = 2
    p.fit_amount = 0.5
    # Body spans -100 to +120 mm on Y. The garment spans -125 to +115.
    cloth = mesh_object('Sleeveless', square(10, -5, -70, 120) + square(10, -5, -10, 120),
                        [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)])
    p.clothing_obj = cloth
    initial = coordinates(cloth)
    p.start_alignment = 'AUTO'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    fitted = coordinates(cloth)
    p.show_start_position = True
    np.testing.assert_allclose(coordinates(cloth), initial + [0, 0.015, 0], atol=1e-7)
    assert not np.allclose(fitted, coordinates(cloth))
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    np.testing.assert_allclose(coordinates(cloth), initial + [0, 0.015, 0], atol=1e-7)
    p.show_start_position = False
    np.testing.assert_allclose(coordinates(cloth), fitted, atol=1e-7)
    p.fit_amount = 0.1
    p.show_start_position = True
    np.testing.assert_allclose(coordinates(cloth), initial + [0, 0.015, 0], atol=1e-7)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), initial)
    assert p.start_alignment == 'OFF' and not p.show_start_position

    # The middle of this loose shell suggests +20 mm, but its off-center
    # insert has only 5 mm of room at the front. Even half the shift clips.
    p.fit_amount = 0
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.use_proximity_falloff = False
    shell = square(10, -10, -70, 140) + square(10, -10, -10, 140)
    sides = [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]
    for near_y, far_y, expected_shift in ((-105, -130, 0), (-105, -106, 0), (-115, -130, 0.01)):
        # With -106 the entire insert would end up inside, with no crossing.
        # With 15 mm of room only the half step fits.
        insert = [(60, near_y, -55), (80, near_y, -55), (70, far_y, -30)]
        p.clothing_obj = garment = mesh_object('Uneven cut', shell + insert, sides + [(8, 9, 10)])
        before = coordinates(garment)
        p.start_alignment = 'AUTO'
        assert bpy.ops.efit.fit() == {'FINISHED'}
        np.testing.assert_allclose(coordinates(garment), before + [0, expected_shift, 0], atol=1e-7)
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        assert bpy.ops.efit.remove() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(garment), before)

    _check_expansion(p)
    _check_local_room(p)

    # In Constrained a preserved insert cannot move out of the body.
    # Centering moves it 15 mm inside. The unshifted shell has enough
    # room on both sides, so the alternate must be exactly zero.
    pin = [(60, -105, -55), (80, -105, -55), (70, -130, -30)]
    p.clothing_obj = garment = mesh_object('Pinned insert', shell + pin, sides + [(8, 9, 10)])
    before = coordinates(garment)
    p.fit_solver = 'CONSTRAINED'
    p.minimum_clearance = 0.001
    p.preserve_group = group(garment, 'Fixed insert', [8, 9, 10])
    p.follow_strength = 0
    p.start_alignment, p.alignment_y = 'MANUAL', 0.02
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'Cannot clear' in str(exc), exc
    else:
        raise AssertionError('Manual placement must not switch to Auto')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(garment), before)
    p.start_alignment = 'AUTO'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    p.show_start_position = True
    np.testing.assert_array_equal(coordinates(garment), before)
    p.show_start_position = False
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(garment), before)
    p.preserve_group = ''
    p.follow_strength = 1

    # No center fabric. Two matching front/back pairs independently need
    # +15 mm. A contradictory right side must not move either panel.
    def split_front(right, *, insert=False):
        points, panels = [], []
        for x, center in ((-50, -5), (70, right)):
            for y in (center - 120, center + 120):
                panels.append(tuple(range(len(points), len(points) + 4)))
                points.extend([(x - 25, y, -70), (x + 25, y, -70), (x + 25, y, -10), (x - 25, y, -10)])
        if insert:
            points.extend([(85, -110, -55), (95, -110, -55), (90, -110, -30)])
            panels.append((16, 17, 18))
        return mesh_object('Split panels', points, panels)

    for solver, right in (('CONSTRAINED', -5), ('CONSTRAINED', 55), ('CLASSIC', -5), ('CLASSIC', 55)):
        p.fit_solver = solver
        p.clothing_obj = pair = split_front(right)
        original = coordinates(pair)
        p.start_alignment = 'AUTO'
        if right == -5:
            assert bpy.ops.efit.fit() == {'FINISHED'}
            p.show_start_position = True
            np.testing.assert_allclose(coordinates(pair), original + [0, 0.015, 0], atol=1e-7)
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        else:
            try:
                bpy.ops.efit.fit()
            except RuntimeError as exc:
                assert 'Manual or Off' in str(exc), exc
            else:
                raise AssertionError('Opposite shifts cannot align both panels')
        assert not fit_session.has_live_preview()
        np.testing.assert_array_equal(coordinates(pair), original)

    # A front insert outside the two sampled columns has only 10 mm of
    # room. Classic must shorten the +15 mm shift, not bury the insert.
    p.fit_solver = 'CLASSIC'
    p.clothing_obj = pair = split_front(-5, insert=True)
    original = coordinates(pair)
    p.start_alignment = 'AUTO'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    np.testing.assert_allclose(coordinates(pair), original + [0, 0.0075, 0], atol=1e-7)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(pair), original)

    # Front and back need incompatible shifts (+9 and -3 mm): the
    # best common placement leaves exactly 6 mm for each side to repair.
    shift = _gap_shift(9, -3)
    assert 9 - shift == shift + 3 == 6
    assert _gap_shift(-8, -3) == -3 and _gap_shift(3, 8) == 3

    # A flat panel cannot establish two opposing surfaces.
    panel = mesh_object('Open panel', square(10, 10, 5, 15), [(0, 1, 2, 3)])
    p.clothing_obj = panel
    panel.rotation_euler.z = np.pi / 2
    panel.scale = (2, 1, 1)
    bpy.context.view_layer.update()
    original = coordinates(panel)
    p.start_alignment = 'AUTO'
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'Manual or Off' in str(exc), exc
    else:
        raise AssertionError('Guessed a shift for a flat panel')
    assert not fit_session.has_live_preview()
    np.testing.assert_array_equal(coordinates(panel), original)
    p.start_alignment, p.alignment_y = 'MANUAL', -0.008
    p.use_exclusive_mode = True
    p.exclusive_groups.add().group_name = group(panel, 'Corner', [0])
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'whole garment' in str(exc), exc
    else:
        raise AssertionError('Translated a group-only fit')
    p.exclusive_groups.clear()
    p.use_exclusive_mode = False
    p.fit_solver = 'CONSTRAINED'
    p.post_laplacian = False
    p.fit_amount = p.smooth_iterations = 0
    p.minimum_clearance = 0.001
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    # Local +X is world +Y, twice as long. No local Y displacement.
    np.testing.assert_allclose(coordinates(panel), original - [0.004, 0, 0], atol=1e-7)
    assert p.start_alignment == 'OFF'
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(panel), original)


def check_proportions():
    # A donor twice as tall: its normalized half-width is 100 mm in
    # target space. The new body needs 10% more room and sits 5 mm right.
    sides = [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]

    def profile(scale, x, radius, axis_x=0):
        box = mesh_object('Torso', square(x, 0, -100, radius) + square(x, 0, 1100, radius),
                          sides + [(3, 2, 1, 0), (4, 5, 6, 7)])
        skin = BVHTree.FromPolygons((coordinates(box) * scale).tolist(), triangles(box.data).tolist(), all_triangles=True)
        return Torso.measure(skin, [axis_x, 0, 0], [axis_x, 0, scale])

    donor = profile(2, 0, 100)
    target = profile(1, 5, 110)
    panel = np.asarray(square(0, 0, 200, 105) + square(0, 0, 600, 105), dtype=float) / 1000
    faces = np.array([(i, j, k) for i, j, k, _ in sides] + [(i, k, m) for i, _, k, m in sides])
    result = prefit(panel, faces, donor, target, limit=0.12)
    np.testing.assert_allclose(result, panel * [1.1, 1.1, 1] + [0.005, 0, 0], atol=1e-7)
    np.testing.assert_array_equal(prefit(panel, faces, target, target, limit=0.12), panel)

    # A pinned rim takes none of the movement. The opposing rim can
    # expand, but the constraint also limits shear between the two.
    held = prefit(panel, faces, donor, target, limit=0.05, fixed=np.arange(4))
    np.testing.assert_array_equal(held[:4], panel[:4])
    assert held[6, 0] > panel[6, 0]
    for u, v in ((0, 4), (0, 5), (4, 6)):
        ratio = np.linalg.norm(held[u] - held[v]) / np.linalg.norm(panel[u] - panel[v])
        assert 0.95 <= ratio <= 1.05
    # Short vertical edges force the global step to shrink. Without the
    # gradient limiter the free corner would move about 11.5 mm, not 1 mm.
    tight = panel.copy()
    tight[4:, 2] = 0.22
    limited = prefit(tight, faces, donor, target, limit=0.05, fixed=np.arange(4))
    assert 0 < np.linalg.norm(limited[6] - tight[6]) <= 0.001 + 1e-12

    # Every edge changes less than 10%, but the vertical grain stretches 18%.
    triangle = np.array([[-10., 0, 0], [10., 0, 0], [0, 10., 0]])
    ratios = directional_ratios(triangle, triangle * [1, 1.18, 1], np.array([[0, 1, 2]]))
    np.testing.assert_allclose(ratios, [[1.18, 1]])
    try:
        profile(1, 0, 100, axis_x=0.2)
    except ValueError as exc:
        assert 'torso exits' in str(exc)
    else:
        raise AssertionError('Accepted a landmark outside the torso')


def check_stage_budget():
    # Already 15% taller. The next stage can use 5% of the original height,
    # not another 20%. A nearby, disconnected lining translates independently.
    triangle = np.array([[-10., 0, 0], [10., 0, 0], [0, 10., 0]])
    rest = np.vstack((triangle, triangle + [0, 0, .01]))
    budget = MaterialBudget(rest, np.array([[0, 1, 2], [3, 4, 5]]))
    first = rest.copy()
    first[2, 1] = 11.5
    start = budget.advance(rest, first, .16)
    np.testing.assert_array_equal(start, first)
    goal = first.copy()
    goal[:3, 1] += 10
    goal[3:, 2] += 3
    stored = budget.advance(start, goal, .2, fixed=[0, 1])
    np.testing.assert_array_equal(stored[:2], rest[:2])
    np.testing.assert_allclose(stored[2], [0, 12, 0], atol=1e-12)
    np.testing.assert_allclose(stored[3:], goal[3:])
    # A folded proposal can have the same edge lengths as the input. Cap
    # displacement variation, not just differences in endpoint lengths.
    flip = rest.copy()
    flip[2, 1] = -10
    limited = budget.advance(rest, flip, .2, fixed=[0, 1])
    assert 8 - 1e-12 <= limited[2, 1] < 10
    try:
        budget.advance(first, rest, .1)
    except ValueError as exc:
        assert 'already exceeds' in str(exc)
    else:
        raise AssertionError('A stage silently accepted an over-budget start')


def check_contact_budget(body):
    # At this corner a single pass over both planes sends X negative
    # again. Z is free, so stopping all motion is not a valid correction.
    point = np.array([[-1., -2., 1.]])
    rows = np.array([0, 0])
    normals = np.array([[1., 0, 0], [-.6, .8, 0]])
    _project(point, rows, normals, np.zeros(2), np.array([False]), 1e-10)
    np.testing.assert_allclose(point[0], [0, 0, 1], atol=3e-10)
    try:
        _project(point, rows, np.array([[1., 0, 0], [-1., 0, 0]]), np.ones(2), np.array([False]), 1e-10)
    except RepairRejected as exc:
        assert 'together' in str(exc)
    else:
        raise AssertionError('Accepted two mutually exclusive margins')

    # Only one corner of the lower panel misses the plane by 0.8 mm.
    # Raising that corner alone exceeds the budget over a 2 mm edge.
    surface = Surface(coordinates(body), triangles(body.data))
    panel = np.array(square(10, 10, 1.4, 1) + square(10, 10, 3, 1), dtype=float) / 1000
    panel[0, 2] = .0002
    faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
    fixed = np.zeros(len(panel), dtype=bool)

    def recover():
        return recover_contact(surface, MaterialBudget(panel, faces), panel, panel, faces, .001, fixed=fixed, limit=.199)

    lifted = recover()
    assert lifted[:4, 2].min() >= .001 and lifted[1, 2] > panel[1, 2]
    np.testing.assert_allclose(lifted[:4, :2], panel[:4, :2], atol=1e-10)
    np.testing.assert_array_equal(lifted[4:], panel[4:])
    fixed[0] = True
    try:
        recover()
    except RepairRejected as exc:
        assert 'fixed corner' in str(exc)
    else:
        raise AssertionError('Moved a pinned contact')
    fixed[0] = False
    # A buried panel need not intersect any triangle of the shell.
    panel[:4, 2] = -.002
    recovered = recover()
    np.testing.assert_allclose(recovered[:4, 2], .001, atol=1e-6)
    np.testing.assert_array_equal(recovered[4:], panel[4:])


def _diagnose(rows, normals, offsets, slack=0.):
    rest = np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0]])
    return contact_conflict(rest, rest + [8, 0, 0], np.array([[0, 1, 2]]), np.array(rows),
                            np.array(normals), np.array(offsets), slack, .25)


def check_contact_conflicts():
    # Each triple has a solution, but the four walls together demand
    # x,y,z >= 0 and x+y+z <= -1 in translation space.
    normals = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [-1, -1, -1]]
    conflict = _diagnose([0]*4, normals, [0, 0, 0, 1])
    assert conflict and conflict['kind'] == 'planes'
    assert {term['row'] for term in conflict['terms']} == set(range(4))
    assert _diagnose([0]*4, normals, [0, 0, 0, 0]) is None
    assert _diagnose([0]*4, normals, [0, 0, 0, 1], .25) is None
    # Unequal weights are essential: only the ratio 2:3:4:1 cancels
    # all coordinates. The remaining gap is -1 even after translation.
    normals[-1] = [-2, -3, -4]
    conflict = _diagnose([0]*4, normals, [0, 0, 0, 1])
    terms = sorted(conflict['terms'], key=lambda term: term['row'])
    weights = [term['weight'] for term in terms]
    assert all(w > 0 for w in weights)
    np.testing.assert_array_equal(weights, np.array([2, 3, 4, 1]) * weights[-1])
    total = np.array(weights) @ np.array([term['plane'] for term in terms])
    np.testing.assert_array_equal(total, [0, 0, 0, -weights[-1] * conflict['scale']**2])
    # A narrow open wedge has a distant solution. Failure to converge is
    # not evidence of a conflict, even with a repeated supporting plane.
    assert _diagnose([0]*3, [[1, 0, 0], [-1, 1e-12, 0], [1, 0, 0]], [1, 1, 1]) is None
    return 'Clearance.contact_conflict'


def check_projected_edge_reach():
    # Opposite restrictions on two free vertices require a one-unit edge
    # to grow to 1.25 (allowed), then 1.375 (impossible). The second
    # normal is deliberately non-unit. Tolerance acts in plane units.
    ends = [[-1, 0, 0], [2, 0, 0]]
    assert _diagnose([0, 1], ends, [0, .5]) is None
    conflict = _diagnose([0, 1], ends, [0, .75])
    assert conflict and conflict['kind'] == 'edge reach'
    assert _diagnose([0, 1], ends, [0, .75], .125) is None

    # The diagonal can span 1.25 sqrt(2), between 28 and 29 sixteenths.
    # A certificate against a span of 2 must allow the full 29, not 28.
    conflict = _diagnose([2, 1], [[-1, 0, 0], [1, 0, 0]], [0, 1])
    assert conflict['kind'] == 'edge reach'
    assert {term['row'] for term in conflict['terms']} == {0, 1}
    gap = sum(term['plane'][3] for term in conflict['terms']) / conflict['scale']**2
    assert gap == -3/16
    return 'Clearance.edge_reach'


def check_joint_corner():
    # A narrow wedge: x >= 1 and -24x + 7y >= -10. The nearest point
    # from (0,-2) is (1,2). Neither wall can constrain Z. Reversing the
    # contact order or adding a redundant wall must not move the seam.
    normals = np.array([[1., 0, 0], [-24/25, 7/25, 0], [0., 1, 0]])
    bounds = np.array([1., -10/25, 0.])
    for order in ([0, 1], [1, 0], [0, 1, 2]):
        p = np.array([[0., -2., 7.]])
        _project(p, np.zeros(len(order), dtype=int), normals[order], bounds[order], np.array([False]), 1e-10)
        np.testing.assert_allclose(p[0], [1, 2, 7], rtol=0, atol=1e-9)


def check_endpoint_relative_shift():
    # A 1.5-unit push reverses a unit edge. The opposite wall on the
    # second sheet allows only 0.25 units of shared travel. It must not
    # block the first sheet's feasible translation or lose its own wall.
    panel = np.array([[0., 0, 0], [1., 0, 0], [0, 30., 0]])
    sheets = np.vstack((panel, panel + [0, 0, .01]))
    faces = np.arange(6).reshape(2, 3)
    for order in ([0, 1, 2], [2, 1, 0]):
        motion = np.zeros_like(sheets)
        motion[:, 0] = 2.
        rows = np.array([0, 3, 4])[order]
        axes = np.array([[1., 0, 0], [1., 0, 0], [-1., 0, 0]])[order]
        bounds = np.array([3.5, 3.5, -2.25])[order]
        _joint_start(sheets, sheets, faces, np.arange(6), np.zeros(6, bool), .1,
                     motion, rows, axes, bounds, 1e-10)
        np.testing.assert_allclose(motion[:, 0], [3.5, 3.5, 2., 3.5, 2., 2.], atol=1e-12)

    # The far endpoint already moved 1/16 more. Its own upper bound
    # allows exactly the required increment, not a common final position.
    motion = np.zeros_like(panel)
    motion[:, 0] = [2., 2.0625, 2.]
    _joint_start(panel, panel, faces[:1], np.arange(3), np.zeros(3, bool), .1, motion,
                 np.array([0, 1]), np.array([[1., 0, 0], [-1., 0, 0]]), np.array([3.5, -3.5625]), 1e-10)
    np.testing.assert_allclose(motion[:, 0], [3.5, 3.5625, 2.], atol=1e-12, rtol=0)

    # The far end must stay put. An extra triangle at the short end
    # would compress from 3 to 1.5 units if it followed the same push.
    joined = np.vstack((panel, [4., 0, 0], [1., 3., 0]))
    for pinned, panel_faces in ((True, [[0, 1, 2]]), (False, [[0, 1, 2], [1, 3, 4]])):
        motion = np.zeros_like(joined)
        _joint_start(joined, joined, np.array(panel_faces), np.arange(5), np.array([False, pinned, False, False, False]),
                     .1, motion, np.array([0]), np.array([[1., 0, 0]]), np.array([1.5]), 1e-10)
        np.testing.assert_allclose(motion[:, 0], [1.5, 0, 0, 0, 0], atol=1e-12)

    return 'Clearance.joint_start'


def _slab():
    slab = square(0, 0, -1., 5.) + square(0, 0, 1., 5.)
    box = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                    [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                    [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return slab, box


def _slab_exits(shell, second, depth):
    cloth = np.array([[0., 0, -depth], [2., 0, second * depth], [0., 2., .01],
                      [2., 2., .01], [1., 3., .01]])
    patch = np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4]])
    local = cloth - shell.origin
    axes = np.zeros_like(cloth)
    axes[:, 2] = [-1., second, 1., 1., 1.]
    bounds = np.array([1.05 - depth, 1.1 - depth, 1.09, 1.09, 1.09]) + shell.pad
    _coherent_exits(shell, local, local, local, patch, patch, np.array([.05, .1, .1]),
                    [(np.arange(5), axes, bounds)], .199)
    return cloth + axes * bounds[:, None], axes, patch


def check_exit_margins():
    # The same wall can lengthen or shorten the edge. Its 2-unit tangent
    # survives and the 0.05 difference in margins replaces both depths.
    slab, box = _slab()
    shell = Surface(slab, box)
    for depth in (.01, .1):
        projected, _, _ = _slab_exits(shell, 1., depth)
        np.testing.assert_allclose(projected[:, 2], [1.05, 1.1, 1.1, 1.1, 1.1], atol=2 * shell.pad, rtol=0)
        edge = projected[1] - projected[0]
        np.testing.assert_allclose(edge @ edge, 4 + .05**2, rtol=0, atol=2 * shell.pad)

    # Neither neighbor can donate the side wall. Small solids block
    # swapping to the other end's exit, leaving +X as the common way out.
    top = square(3.99, -.6, 1.01, .2) + square(3.99, -.6, 1.2, .2)
    bottom = square(3.99, .6, -1.2, .2) + square(3.99, .6, -1.01, .2)
    shell = Surface(slab + top + bottom, np.vstack((box, box + 8, box + 16)))
    cloth = np.array([[3.99, -.6, -.01], [3.99, .6, .01], [5.6, 0, 0]])
    local = cloth - shell.origin
    patch = np.array([[0, 1, 2]])
    axes = np.array([[0., 0, -1], [0., 0, 1]])
    bounds = np.full(2, 1.09 + shell.pad)
    _coherent_exits(shell, local, local, local, patch, patch, np.array([.1]),
                    [(np.arange(2), axes, bounds)], .199)
    projected = cloth[:2] + axes * bounds[:, None]
    np.testing.assert_allclose(projected, [[5.1, -.6, -.01], [5.1, .6, .01]], rtol=0, atol=2 * shell.pad)

    return 'Clearance.exit_edge'


def check_midpoint_lower_bound():
    # Unit normals (1,0),(-3/5,4/5) give a separating projection of 8.
    # With length sqrt(5) the edge can supply 4, leaving sqrt(5) travel.
    # Exactly opposite walls admit equality but no shorter edge.
    a = np.array([[1., 0, 0]] * 3)
    b = np.array([[-.6, .8, 0], [-1., 0, 0], [-1., 0, 0]])
    reach = _midpoint_travel(a, b, np.array([[4., -2, 0], [2., 0, 0], [2., 0, 0]]),
                             np.array([np.sqrt(5), 2., 1.]))
    np.testing.assert_allclose(reach, [np.sqrt(5), 0., np.inf])

    # Exchanging the endpoints cannot change travel. For nearly
    # opposite walls a positive excess still has a finite cost.
    near = np.array([[-1., 0, 0], [-.6, .8, 0], [-1., 0, 0]])
    near[0] = [-np.cos(.001), np.sin(.001), 0]
    reverse = _midpoint_travel(near, a, np.array([[-2., 0, 0], [-4., 2, 0], [-2., 0, 0]]),
                               np.array([1., np.sqrt(5), 3.]))
    assert 999 < reverse[0] < 1001
    np.testing.assert_allclose(reverse[1:], [np.sqrt(5), 0.])
    return 'Clearance.midpoint_travel'


def check_rigid_core_and_taper():
    slab, box = _slab()
    # The nearest exits split this edge across the slab. A common
    # translation keeps its length and moves the neighboring strip,
    # not the disconnected copy in the same spatial neighborhood.
    shell = Surface(slab, box)
    strip = np.array([[0., 0, -.01], [1., 0, .01], [0., 1., 0], [1., 1., 0]])
    local = np.vstack((strip, strip + [0., 0., .05]))
    patch = np.array([[0, 1, 2], [1, 3, 2], [4, 5, 6], [5, 7, 6]])
    wall = (np.arange(2), np.array([[0., 0, -1], [0., 0, 1]]), np.full(2, 1.09 + shell.pad))
    steps = list(_relocation_steps(local, local, patch, np.arange(8), wall, local, .199))
    assert {np.sign(step[0, 2]) for step in steps} == {-1, 1}
    for step in steps:
        np.testing.assert_array_equal(step[0], step[1])
        np.testing.assert_array_equal(step[4:], 0.)
        assert 0 < abs(step[2, 2]) < abs(step[0, 2])
        assert abs(step[0, 2] - step[2, 2]) < .199

    # A wide last triangle reaches a stationary rim. The taper budget
    # limits the full vector change, including on edges to that rim.
    extended = np.vstack((strip, [21., 1, 0], [1., 21, 0]))
    faces = np.array([[0, 1, 2], [1, 3, 2], [3, 4, 5]])
    tapered = list(_relocation_steps(extended, extended, faces, np.arange(6), wall, extended, .199))
    assert len(tapered) == 2
    for step in tapered:
        np.testing.assert_array_equal(step[0], step[1])
        np.testing.assert_array_equal(step[4:], 0.)
        assert 0 < abs(step[3, 2]) < abs(step[0, 2])
        changes = step[faces] - step[faces[:, [1, 2, 0]]]
        assert np.all(np.linalg.norm(changes, axis=2) <= .199 * np.array([[.71], [.71], [10 * np.sqrt(2)]]))

    # Both translations leave one corner just short of the margin.
    # A fresh face query must push the whole triangle to the same side.
    local = np.array([[0., 0, -.01], [1., 0, .01], [0., 1., -.2]])
    patch = np.array([[0, 1, 2]])
    walls = [(np.arange(3), np.array([[0., 0, -1], [0., 0, 1], [0., 0, -1]]),
              np.array([1.09, 1.09, .9]) + shell.pad)]
    failed = np.array([[0., 0, -1.09], [0., 0, 1.09], [0., 0, -.9]])
    # Use the original triangle's orthonormal frame, not the repaired
    # displacement buffer, to measure stretch in every material direction.
    _, rest_edges = np.linalg.qr((local[1:] - local[0]).T)
    result = _relocate(shell, FabricSurface(local, patch), local, local, failed, patch,
                       np.array([.1]), np.arange(3), np.zeros(3, dtype=bool), walls, .199)
    assert result is not None and not shell.check(result, patch, .1)
    assert (result[:, 2] <= -1.1).all() or (result[:, 2] >= 1.1).all()
    np.testing.assert_allclose(result, local + failed)
    gradient = np.linalg.solve(rest_edges.T, result[1:] - result[0])
    stretches = np.linalg.svd(gradient, compute_uv=False)
    assert np.all(abs(stretches - 1) <= .199 + 1e-10), stretches

    return 'Clearance.taper_edge'


def check_incident_opposition():
    # Independent nearest exits tear this panel. Moving either lower
    # corner alone creates a split along edge 0–1. With the cap over
    # corner 0, neither may switch, even if that lowers the total.
    slab, box = _slab()
    cap = square(0, 0, 1.01, .5) + square(0, 0, 1.2, .5)
    for covered in (False, True):
        shell = Surface(slab + cap, np.vstack((box, box + 8))) if covered else Surface(slab, box)
        for second in (1., -1.):
            projected, axes, patch = _slab_exits(shell, second, .01)
            expected = [-1.05, second * 1.1] if covered else [1.05, 1.1]
            np.testing.assert_allclose(projected[:, 2], [*expected, 1.1, 1.1, 1.1], atol=2 * shell.pad, rtol=0)
            # With two lower corners, edge 1–2 occurs in both faces.
            sides = np.sign(axes[patch, 2])
            splits = np.count_nonzero(sides != sides[:, [1, 2, 0]])
            assert splits == ((2 if second > 0 else 4) if covered else 0)

    # A free corner below the slab makes the boundary triangle shorter
    # than rest after the direct push. Switching both endpoints to the top
    # would change its altitude from sqrt(1 + .9²) to sqrt(1 + 3.1²),
    # farther from the rest sqrt(1 + 1.99²), despite a lower patch peak.
    shell = Surface(slab, box)
    local = np.array([[0., 0, -.01], [2., 0, -.01], [0., 2., .01], [2., 2., .01],
                      [1., 3., .01], [1., -1., -2.]])
    patch = np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4], [1, 0, 5]])
    axes = np.zeros((5, 3))
    axes[:, 2] = [-1., -1., 1., 1., 1.]
    bounds = np.full(5, 1.09 + shell.pad)
    _coherent_exits(shell, local, local, local, patch, patch, np.full(4, .1),
                    [(np.arange(5), axes, bounds)], .199)
    np.testing.assert_allclose(local[:5, 2] + axes[:, 2] * bounds, [-1.1, -1.1, 1.1, 1.1, 1.1],
                               atol=2 * shell.pad, rtol=0)

    return 'Clearance.patch_opposition'


def check_owner_backtracking():
    # Corners 0 and 1 exit in opposite directions. The opposite corner
    # 3 shares no face with 0, but must follow up to its own ceiling.
    # An almost coincident second sheet has no such connection.
    square_panel = np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0], [1., 1, 0]])
    rest = np.vstack((square_panel, square_panel + [0, 0, .01]))
    faces = np.array([[0, 1, 2], [1, 3, 2], [4, 5, 6], [5, 7, 6]])
    exits = np.array([0, 1, 3])
    directions = np.array([[0., 0, 1], [0., 0, -1], [0., 0, -1]])
    distances = np.array([1., .01, -.1])
    for pinned in (False, True):
        fixed = np.zeros(8, bool)
        fixed[3] = pinned
        motion = np.zeros_like(rest)
        motion[:2, 2] = [1., -.01]
        _spread_contact(rest, rest, faces, np.arange(8), fixed, .199, motion, rest,
                        exits, directions, distances, 1e-10)
        np.testing.assert_allclose(motion[exits, 2], [1., -.01, 0. if pinned else .1], atol=1e-10)
        np.testing.assert_array_equal(motion[4:], 0.)
        stretch = directional_ratios(rest, rest + motion, faces[:2])
        assert stretch[0].max() < np.sqrt(3) and abs(stretch[1] - 1).max() <= .199

    # The same stretched panel with one-sided pushes stays local.
    motion = np.zeros_like(rest)
    motion[:2, 2] = [1., .01]
    original = motion.copy()
    _spread_contact(rest, rest, faces, np.arange(8), np.zeros(8, bool), .199, motion, rest,
                    exits, directions[[0, 0, 2]], distances, 1e-10)
    np.testing.assert_array_equal(motion, original)

    # A thin triangle on the stationary boundary has altitude .1. Its
    # top corner must backtrack even though the wall permits .1 travel.
    rest = np.vstack((square_panel, [1.1, .9, 0], [1.1, 1.1, 0]))
    faces = np.array([[0, 1, 2], [1, 3, 2], [3, 4, 5]])
    motion = np.zeros_like(rest)
    motion[:2, 2] = [1., -.01]
    _spread_contact(rest, rest, faces, np.arange(6), np.zeros(6, bool), .199, motion, rest,
                    exits, directions, distances, 1e-10)
    assert 0 < motion[3, 2] <= .1 * np.sqrt(1.199**2 - 1)
    np.testing.assert_array_equal(motion[4:], 0.)
    assert abs(directional_ratios(rest, rest + motion, faces[1:]) - 1).max() <= .199

    # Repeated rows bound corner 3 on both sides. Only that corner
    # needs to backtrack. Its neighbor can still reach its own ceiling.
    motion.fill(0)
    motion[:2, 2] = [1., -.01]
    rows = np.array([0, 1, 3, 3, 2])
    axes = directions[[0, 1, 2, 0, 1]]
    bounds = np.array([1., .01, -.1, 0., -.2])
    _spread_contact(rest, rest, faces, np.arange(6), np.zeros(6, bool), .199, motion, rest,
                    rows, axes, bounds, 1e-10)
    assert 0 < motion[3, 2] < .1
    np.testing.assert_allclose(motion[2, 2], .2, atol=1e-10)
    assert np.all((motion[rows] * axes).sum(axis=1) >= bounds - 1e-10)
    return 'Clearance.patch_backtrack'


def check_short_edge_slack():
    # A chain of two fine edges has one corner with 0.25 units of room.
    # All three proposed moves individually clear the wall, but their
    # common step must stop at it. The other sheet is not connected.
    panel = np.array([[0., 0, 0], [1., 0, 0], [2., 0, 0], [1., 30, 0]])
    cloth = np.vstack((panel, panel + [0, 0, .01], [3., 0, 0]))
    faces = np.array([[0, 1, 3], [1, 2, 3], [4, 5, 7], [5, 6, 7], [2, 8, 3]])
    motion = np.zeros_like(cloth)
    motion[0, 2] = .25
    motion[8, 0] = -2.  # The projection turns over only the last face.
    patches = _ShortEdges(cloth, cloth, cloth + motion, faces, np.arange(9), np.zeros(9, bool), .1,
                          np.array([False, False, False, False, True]), motion,
                          np.array([0]), np.array([[0., 0, 1]]), np.array([0.]))
    motion[1:3, 2] = -1.5
    motion[3, 1] = 1.
    motion[6, 2] = .5
    moved = np.zeros(9, bool)
    patches.apply(motion, moved, 1e-10)
    np.testing.assert_allclose(motion[:, 2], [0, -.25, -.25, 0, 0, 0, .5, 0, 0], atol=1e-12)
    assert motion[3, 1] == 1.
    # Remaining tangential freedom must survive the next projection.
    motion[2, 0] = .3
    patches.apply(motion, moved, 1e-10)
    np.testing.assert_allclose(motion[:, 0], [.1, .1, .1, 0, 0, 0, 0, 0, -2], atol=1e-12)

    # A contact just inside tolerance has no positive slack to spend.
    motion.fill(0)
    motion[0, 2] = -5e-11
    motion[8, 0] = -2.
    patches = _ShortEdges(cloth, cloth, cloth + motion, faces, np.arange(9), np.zeros(9, bool), .1,
                          np.array([False, False, False, False, True]), motion,
                          np.array([0]), np.array([[0., 0, 1]]), np.array([0.]))
    motion[1:3, 2] = -1.
    patches.apply(motion, moved, 1e-10)
    np.testing.assert_array_equal(motion[:3, 2], [-5e-11, 0., 0.])
    return 'Clearance.shared_step'


def check_contact_carry():
    # Pushing just the apex of this panel up by 0.5 would stretch the
    # altitude by 50%. The base must follow rather than pulling the apex
    # through its wall. A second sheet is not connected to the panel.
    panel = np.array([[-1., 0, 0], [1, 0, 0], [0, 1, 0]])
    rest = np.vstack((panel, panel + [0, 0, .01]))
    faces = np.arange(6).reshape(2, 3)
    walls = [(np.array([2]), np.array([[0., 1, 0]]), np.array([.5]))]
    fixed = np.zeros(6, dtype=bool)

    def settle():
        return _relax(rest, rest, faces, np.zeros_like(rest), np.arange(6), fixed, .1, walls, 1e-10)

    result = settle()
    assert result[2, 1] >= 1.5 - 1e-10
    assert .9 <= result[2, 1] - result[0, 1] <= 1.1
    np.testing.assert_allclose(result[1] - result[0], [2, 0, 0], atol=1e-10)
    np.testing.assert_array_equal(result[3:], rest[3:])
    fixed[:2] = True
    try:
        settle()
    except RepairRejected as exc:
        assert 'material lengths' in str(exc)
    else:
        raise AssertionError('A pinned base cannot reach this wall within the material limit')


def _panel_fixture(body):
    surface = Surface(coordinates(body), triangles(body.data))
    triangle = np.array([[-.01, 0, .003], [.01, 0, .003], [0, .01, .003]])
    single = np.array([[0, 1, 2]])

    def solve(rest, proposal, faces=single, pins=(), links=()):
        fixed = np.zeros(len(rest), dtype=bool)
        fixed[list(pins)] = True
        return repair_material(surface, MaterialBudget(rest, faces), rest, proposal, faces, .001,
                               fixed=fixed, linked=links, limit=.1)

    return solve, triangle, single


def check_material_repair(body):
    solve, triangle, single = _panel_fixture(body)
    # A quarter-turn in the panel plane changes no lengths. Scaling along
    # its altitude can violate the limit even when all three edges pass.
    turned = triangle[:, [1, 0, 2]].copy()
    turned[:, 0] *= -1
    np.testing.assert_allclose(solve(triangle, turned), turned, atol=1e-12)
    for scale in (.82, 1.18):
        proposal = turned * [scale, 1, 1]
        result = solve(triangle, proposal)
        altitude = (result[0] + result[1]) / 2 - result[2]
        assert .009 <= altitude[0] <= .011
        np.testing.assert_allclose(result[1] - result[0], [0, .02, 0], atol=1e-12)
        np.testing.assert_allclose(result.mean(axis=0), proposal.mean(axis=0), atol=1e-12)
    try:
        solve(triangle, triangle * [1, -1, 1])
    except RepairRejected as exc:
        assert 'turned over' in str(exc)
    else:
        raise AssertionError('A mirrored triangle passed on lengths alone')

    # The upper sheet dips through a fixed lower sheet. Leave the lower
    # sheet exactly in place and restore separation on the original side.
    layers = np.vstack((triangle, triangle + [0, 0, .002]))
    faces = np.vstack((single, single + 3))
    dipped = layers.copy()
    dipped[5, 2] = .002
    separated = solve(layers, dipped, faces, pins=(0, 1, 2))
    np.testing.assert_array_equal(separated[:3], triangle)
    assert separated[3:, 2].min() > .003
    np.testing.assert_allclose(separated[3:5], layers[3:5], atol=1e-12)

    # One low corner drives an entire linked detail including its cloth
    # attachment. A pin anywhere in that group must block the same lift.
    detail = triangle.copy()
    detail[0, 2] = -.001
    assembly = np.vstack((detail, triangle + [.04, 0, 0]))
    links = (np.array([0, 1, 2, 3]),)
    lifted = solve(assembly, assembly, faces, links=links)
    assert lifted[0, 2] >= .001
    np.testing.assert_allclose(lifted[:4] - lifted[0], assembly[:4] - assembly[0], atol=1e-12)
    np.testing.assert_array_equal(lifted[4:], assembly[4:])
    try:
        solve(assembly, assembly, faces, pins=(3,), links=links)
    except RepairRejected as exc:
        assert 'fixed corner' in str(exc)
    else:
        raise AssertionError('A contact moved a pinned attachment')


def check_padded_layer_shift(body):
    solve, triangle, single = _panel_fixture(body)
    layers = np.vstack((triangle, triangle + [0, 0, .002]))
    faces = np.vstack((single, single + 3))
    # Two sheets intersect below the body surface. Freezing the split at
    # that intersection forbids the lower sheet from reaching the 1 mm
    # gap. A common translation of the reference is a feasible witness.
    buried = layers - [0, 0, .006]
    crossed = buried.copy()
    crossed[5, 2] = -.0035
    for order in (faces, faces[::-1]):
        clear = solve(buried, crossed, order)
        assert clear[:3, 2].min() >= .001
        assert clear[3:, 2].min() > clear[:3, 2].max()
        np.testing.assert_array_equal(clear[:, :2], buried[:, :2])

    # At z=0 and z=2 the old separator is z=1. A body wall requires
    # four units up or down. Move the split only as far as necessary,
    # including the tie where the two pads consume the entire gap.
    lower = np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0]])
    rest = np.vstack((lower, lower + [0, 0, 2]))
    up = np.array([[0., 0, 1]] * 3)
    for pad in (.25, 1.):
        for row, direction in ((0, 1), (3, -1)):
            wall = (np.array([row]), direction * up[:1], np.array([4.]))
            left = (faces[0], -up, np.full(3, pad - 1))
            right = (faces[1], up, np.full(3, pad - 1))
            _retarget_layers(rest, rest, faces, rest, [wall, left, right], pad, .1)
            tight, other = (left, right) if direction == 1 else (right, left)
            np.testing.assert_array_equal(tight[2], -4.)
            np.testing.assert_array_equal(other[2], 2 + 2 * pad)
    return 'Clearance.translated_separator'


def check_altitude_weighted_votes(body):
    solve, _, _ = _panel_fixture(body)
    # Two upright panels share an apex. The lower one is only 0.1 mm
    # high. An equal share of the taller panel's correction can flip the
    # short one even though both unsigned lengths end up in range.
    fan = np.array([[0., 0, 0], [-.3, -.01, 0], [.3, -.01, 0],
                    [-1, 1, 0], [1, 1, 0]]) * .01 + [0, 0, .003]
    distorted = fan.copy()
    distorted[1:3, 1] *= 1.25
    distorted[3:, 1] *= .6
    panels = np.array([[1, 2, 0], [4, 3, 0]])
    for order in (panels, panels[::-1]):
        fitted = solve(fan, distorted, order)
        assert .00009 <= fitted[0, 1] - fitted[1, 1] <= .00011
        assert .009 <= fitted[3, 1] - fitted[0, 1] <= .011
        np.testing.assert_allclose(fitted[:, [0, 2]], fan[:, [0, 2]], atol=1e-12)

    # A satisfied face still votes zero. Heights 1 and 2 give 4:1
    # weights, so a five-unit request on the taller face moves the
    # shared apex by one unit, not five or half of five.
    rest = np.array([[0., 0, 0], [-1., -1, 0], [1., -1, 0], [-1., 2, 0], [1., 2, 0]])
    shortest, weights = _vote_weights(rest, panels, np.arange(5))
    motion = np.zeros_like(rest)
    votes = np.zeros((1, 3, 3))
    votes[0, 2, 1] = 5.
    _share_votes(motion, panels[1:], votes, np.zeros(5, bool), .1, shortest, weights[1:])
    np.testing.assert_allclose(motion[0], [0., 1., 0.], atol=1e-12)
    return 'Clearance.shared_corner'


def check_lift_gradient():
    # A 3-4-5 triangle has shortest altitude 2.4. Stretching X by
    # 1/8 leaves only 1/8 of the 1/4 budget, or .3 of scalar range.
    rest = np.array([[0., 0, 0], [3., 0, 0], [0., 4, 0]])
    for middle in (0., .9):
        lift = np.array([1., 0., middle])
        _spread_amplitude(rest, rest * [1.125, 1, 1], np.array([[0, 1, 2]]), np.arange(3), .25, lift)
        assert lift[0] == 1. and .7 <= lift[1] < .71
        assert np.hypot((lift[0] - lift[1]) / 3, (lift[0] - lift[2]) / 4) <= .125
        if middle:
            assert lift[2] == middle

    # An inward push at a strip's end would reverse its first triangle.
    # The correction must reach past the first ring, but not jump the
    # 0.01 mm gap to an unconnected duplicate. Each unit edge has at
    # most 10% strain to spare, including at the outer boundary.
    strip = np.array([[x, y, 0.] for x in range(4) for y in range(2)])
    strip_faces = np.array([[0, 2, 1], [1, 2, 3], [2, 4, 3], [3, 4, 5], [4, 6, 5], [5, 6, 7]])
    sheet = np.vstack((strip, strip + [0, 0, .00001]))
    strips = np.vstack((strip_faces, strip_faces + 8))
    budget = MaterialBudget(sheet, strips)
    owner = np.arange(len(sheet))
    locked = np.zeros(len(sheet), dtype=bool)
    planes = [(np.array([0]), np.array([[1., 0, 0]]), np.array([1.2]))]

    def spread():
        return _neighborhood_lift(budget, sheet, np.zeros_like(sheet), owner, locked, .1, planes)

    lift = spread()
    assert lift is not None and lift[0, 0] >= 1.2
    np.testing.assert_array_equal(lift[8:], 0)
    np.testing.assert_array_equal(lift[:, 1:], 0)
    assert lift[6, 0] >= .9
    # Exact 2D principal stretches for [[a,b],[0,1]] from the sum
    # and difference of the singular values. No production metric here.
    for i, j, k in strip_faces:
        xy = sheet[[j, k], :2] - sheet[i, :2]
        dx, dy = np.linalg.solve(xy, lift[[j, k], 0] - lift[i, 0])
        largest = (np.hypot(dx + 2, dy) + np.hypot(dx, dy)) / 2
        assert largest <= 1.1 and (1 + dx) / largest >= .9
    locked[6] = True
    assert spread() is None
    locked[6] = False
    # A second wall at the far end still permits a useful partial
    # correction, but a full lift would worsen the initial 1.2 peak.
    planes.append((np.array([6]), np.array([[-1., 0, 0]]), np.array([.5])))
    partial = spread()
    assert partial is not None
    assert 0 < partial[0, 0] < 1.2 and 0 < partial[6, 0] <= .7
    assert (1.2 - partial[0, 0])**2 + (.5 + partial[6, 0])**2 < 1.2**2 + .5**2

    return 'Clearance.spread_bound'


def check_adaptive_lift():
    # A nearly stretched patch, a compressed patch and a freely translating
    # detail. The first two have only 5% left in opposite directions.
    rest = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]] * 3)
    rest[3:6, 2] = 2
    rest[6:, 2] = 4
    faces = np.arange(9).reshape(3, 3)
    budget = MaterialBudget(rest, faces)
    current = rest.copy()
    current[[1, 4], 0] = [1.15, .85]
    lift = np.zeros_like(rest)
    lift[[1, 4], 0] = [.4, -.4]
    lift[:, 2] = 3
    owner = np.arange(9)
    fixed = np.zeros(9, dtype=bool)
    result = _adaptive_lift(budget, current, lift, owner, fixed, budget.islands, .2)
    assert 1.15 < result[1, 0] - result[0, 0] <= 1.2
    assert .8 <= result[4, 0] - result[3, 0] < .85
    np.testing.assert_allclose(result[:, 2], rest[:, 2] + 3)
    np.testing.assert_array_equal(result[6:, :2], rest[6:, :2])

    # A shared corner must not tear its other face or move a pinned edge.
    panel = np.array([[0., 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
    budget = MaterialBudget(panel, np.array([[0, 1, 2], [0, 2, 3]]))
    lift = np.zeros_like(panel)
    lift[2, 2] = 2
    fixed = np.array([True, True, False, False])
    result = _adaptive_lift(budget, panel, lift, np.arange(4), fixed, budget.islands, .1)
    np.testing.assert_array_equal(result[:2], panel[:2])
    assert result[2, 2] > 0
    # For a graph over the unit square, the largest stretch on either
    # right triangle is sqrt(1 + (dz/dx)² + (dz/dy)²).
    z = result[:, 2]
    assert z[2] ** 2 <= 1.1 ** 2 - 1
    assert z[3] ** 2 + (z[2] - z[3]) ** 2 <= 1.1 ** 2 - 1


def check_initial_material(body):
    # Signed area stays positive at t=0, 1/2 and 1, but is negative at
    # 1/4: the two projected edges reverse at t=1/8 and t=3/8.
    face = np.array([[0, 1, 2]])
    before = np.array([[0., 0, 0], [1, 0, 0], [0, 3, 0]])
    after = np.array([[0., 0, 0], [-7, 0, 0], [0, -5, 0]])
    assert not _oriented_step(before, after, face)
    assert _oriented_step(before, before + [2, -4, 6], face)

    # Over a 2 mm horizontal run the low corner starts 2 mm below its
    # neighbors. Lifting it alone to the gap shortens that edge by >25%.
    # Carry the correction into the same panel, not the nearby loose sheet.
    surface = Surface(coordinates(body), triangles(body.data))
    rest = np.array(square(10, 10, 1.4, 1) + square(10, 10, 6, 1), dtype=float) / 1000
    rest[0, 2] = -.0006
    faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
    fixed = np.zeros(len(rest), dtype=bool)
    budget = MaterialBudget(rest, faces)

    def solve(links=()):
        return initial_material(surface, budget, rest, faces, .001, fixed=fixed, linked=links, limit=.1)

    result = solve()
    assert result[:4, 2].min() >= .001 and result[1, 2] > rest[1, 2]
    assert .9 * np.sqrt(8) <= 1000 * np.linalg.norm(result[1] - result[0]) <= 1.1 * np.sqrt(8)
    np.testing.assert_array_equal(result[4:], rest[4:])
    rigid = (np.arange(4),)
    moved = solve(rigid)
    np.testing.assert_allclose(moved[:4] - moved[0], rest[:4] - rest[0], atol=1e-12)
    assert moved[0, 2] >= .001
    fixed[2] = True
    try:
        solve(rigid)
    except RepairRejected as exc:
        assert 'fixed corner' in str(exc)
    else:
        raise AssertionError('An initial lift moved pinned hardware')


def check_neighbors():
    cloth = mesh_object('Chain', [], [])
    cloth.data.from_pydata([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [(0, 1), (1, 2)], [])
    original = coordinates(cloth)
    prepared = SimpleNamespace(positions=original, preserved_indices=[2], row_of_vertex={0: 0, 1: 1}, fitted_originals=original[:2])
    follow = _EdgeFollow(cloth, prepared, [])
    result = original.copy()
    moved = original[:2] + [[0, 0, 3], [0, 0, 0]]
    # Distances 1 and 2: the interior row contributes one third of its motion.
    for k, z in ((1, 0), (2, 1), (1, 0)):
        follow.apply(result, moved, 1, k, None)
        np.testing.assert_allclose(result[2], [2, 0, z])


def check_linked_motion(body):
    # Three distinct points coincide. Two are a seam, one belongs to a badge.
    points = [(0, 0, 5), (20, 0, 5), (0, 20, 5)] * 3
    cloth = mesh_object('Layers', points, [(0, 1, 2), (3, 4, 5), (6, 7, 8)])
    original = coordinates(cloth)
    settings = SimpleNamespace(fit_mode='FULL', ring_group='', seam_group=group(cloth, 'Seam', [0, 3]), rigid_group=group(cloth, 'Badge', [6, 7, 8]),
                               clearance_group='', minimum_clearance=0.001, smooth_iterations=0, post_laplacian=False, repair_strain=1)
    prepared = SimpleNamespace(originals=original, positions=original, pose=None, fitted_array=np.arange(9), preserved_indices=[])
    preparation = SimpleNamespace(prepared=prepared, preserve_name='')
    solver = Constraints(bpy.context, cloth, body, preparation, settings)
    candidate = original.copy()
    candidate[7, 0] += 0.004
    try:
        solver.refine(bpy.context, cloth, candidate, settings)
    except ValueError as exc:
        assert 'edge stretch' in str(exc), exc
    else:
        raise AssertionError('Rigid alignment alone shortened an edge by more than 1%')
    settings.repair_strain = 25
    result = solver.refine(bpy.context, cloth, candidate, settings)
    np.testing.assert_array_equal(result[:6], original[:6])
    np.testing.assert_allclose(result[7] - result[6], [0.02, 0, 0], atol=1e-7)


def check_classic_exclusive(body, p):
    # Laplacian smoothing has a fixed border. Give it an interior vertex
    # and leave two border vertices outside the fit despite volume scaling.
    faces = [(i, (i + 1) % 4, 4) for i in range(4)]
    cloth = mesh_object('Connected', square(0, 0, -2, 15) + [(0, 0, -2)], faces)
    p.body_obj, p.clothing_obj = body, cloth
    p.fit_solver = 'CLASSIC'
    p.use_exclusive_mode = True
    p.exclusive_groups.clear()
    p.exclusive_groups.add().group_name = group(cloth, 'Movable', [0, 1, 4])
    p.smooth_iterations = 0
    p.post_laplacian = False
    p.fit_amount = 1
    p.offset = 0.005
    bpy.context.view_layer.update()
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    raw = coordinates(cloth)
    assert (raw[:2, 2] > 0).all()
    p.smooth_factor = 0.2
    p.smooth_iterations = 2
    np.testing.assert_array_equal(coordinates(cloth)[2:4], original[2:4])
    p.post_laplacian = True
    bpy.context.view_layer.update()
    preview = coordinates(cloth.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    assert original[4, 2] < preview[4, 2] < raw[4, 2]
    np.testing.assert_array_equal(preview[2:4], original[2:4])
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), preview)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.exclusive_groups.clear()
    p.post_laplacian = False


def check_panels(body, p):
    from elastic_fit import inspection

    p.body_obj = body
    p.fit_solver = 'CONSTRAINED'
    p.minimum_clearance = 0.001
    p.proxy_triangles = 10000
    p.fit_amount = 0
    p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.use_proximity_falloff = False
    # Two panels meet at x=0. A separate slanted badge must translate without
    # flattening, and the nearby preserved lining must not follow the badge.
    points = square(-15, 0, 2, 15) + square(15, 0, 2, 15) + square(0, 35, -2, 5) + square(0, 35, 9, 5)
    points[10] = (5, 40, 4)
    faces = [tuple(i + v for v in tri) for i in range(0, 16, 4) for tri in ((0, 1, 2), (0, 2, 3))]
    cloth = mesh_object('Seamed panels', points, faces)
    p.clothing_obj = cloth
    stitches = group(cloth, 'Stitches', [1, 2, 4, 7])
    assert adjustments.suggest(p, cloth, stitches)[0] == 'CONNECT'
    assert not p.seam_group
    assert bpy.ops.efit.add_adjustment(group_name=stitches, behavior='CONNECT') == {'FINISHED'}
    for key, name, ids in [('TOGETHER', 'Badge', range(8, 12)), ('PRESERVE', 'Lining', range(12, 16)), ('GAP', 'Left panel', range(4))]:
        assert bpy.ops.efit.add_adjustment(group_name=group(cloth, name, list(ids)), behavior=key) == {'FINISHED'}
    p.region_clearance = 0.004
    p.follow_strength = 1
    bpy.context.view_layer.update()
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    preview = coordinates(cloth)
    np.testing.assert_allclose(preview[:4, 2], 0.004, atol=2e-6)
    np.testing.assert_array_equal(preview[[1, 2]], preview[[4, 7]])
    np.testing.assert_allclose(preview[8:12] - original[8:12], np.tile([0, 0, 0.003], (4, 1)), atol=2e-6)
    from elastic_fit import wrap_review, wrap_strengths
    strengths = wrap_strengths.compare(bpy.context)
    np.testing.assert_array_equal(coordinates(cloth), preview)
    assert p.fit_amount == 0
    option = next(row for row in strengths['trials'] if row['amount'] == .75)
    p.fit_amount = 0.75
    measured = wrap_review.compare(bpy.context)
    assert option['comparison'] == measured, option
    assert measured['group'] == 'Left panel' and abs(measured['regional_mm'] - 4) < 1e-5
    np.testing.assert_array_equal(coordinates(cloth)[12:], original[12:])
    p.fit_amount = 0
    # A stale body must not be committed. Cancel still owns the starting mesh.
    body.location.z += 0.01
    bpy.context.view_layer.update()
    areas = inspection.show(bpy.context)['areas']
    # The raised lid covers all four panels. The two coincident stitched
    # edges stay in different components, with the original names as context.
    assert [a['component'] for a in areas] == [1, 2, 3, 4]
    assert [[(r['kind'], r['name'], r['vertices']) for r in a['roles'] if r['kind'] != 'fitted'] for a in areas] == [
        [('seam', stitches, (1, 2))], [('seam', stitches, (4, 7))],
        [('rigid', 'Badge', (8, 9, 10, 11))], [('preserved', 'Lining', (12, 13, 14, 15))],
    ]
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    assert fit_session.current(bpy.context) is not None
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    body.location.z = 0
    p.seam_group = p.preserve_group = p.rigid_group = p.clearance_group = ''

    # Above the flat body top, height in world space is the gap. The panels
    # have one positive corner, no group assignments, and three positive
    # corners respectively. The stored zeros must not fill the first panel.
    points = square(-25, 0, -2, 12)[:3] + square(25, 0, -2, 12)[:3] + square(0, 35, -2, 12)[:3]
    cloth = mesh_object('Gap boundary', points, [(0, 1, 2), (3, 4, 5), (6, 7, 8)])
    cloth.scale.z = 2
    p.clothing_obj = cloth
    regional = cloth.vertex_groups.new(name='Regional gap')
    regional.add([0, 2], 0, 'REPLACE')
    regional.add([1, 8], 0.25, 'REPLACE')
    regional.add([6, 7], 1, 'REPLACE')
    empty = cloth.vertex_groups.new(name='Zero only')
    empty.add([1], 0, 'REPLACE')
    p.region_clearance = 0.0005
    bpy.context.view_layer.update()
    original = coordinates(cloth)
    for name, message in (('Missing gap group', 'Choose an existing group'), (empty.name, 'Assign vertices')):
        p.clearance_group = name
        try:
            bpy.ops.efit.fit()
        except RuntimeError as exc:
            assert message in str(exc) and name in str(exc), exc
        else:
            raise AssertionError(f'Expected the invalid clearance group {name!r} to block Preview')
        assert not fit_session.has_live_preview() and not fit_session.can_remove(cloth)
        np.testing.assert_array_equal(coordinates(cloth), original)

    def evaluated_world(obj, graph):
        evaluated = obj.evaluated_get(graph)
        return np.array([tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices]), triangles(evaluated.data)

    p.clearance_group = regional.name
    assert bpy.ops.efit.fit() == {'FINISHED'}
    # Check the initial looser region, then both stricter settings from the
    # boundary case, equality, and a live return to the looser gap.
    for gap, mixed, inside in ((None, 0.001, 0.0005), (0.004, 0.004, 0.004),
                               (0.006, 0.006, 0.006), (0.001, 0.001, 0.001), (0.0005, 0.001, 0.0005)):
        if gap is not None:
            p.region_clearance = gap
        graph = bpy.context.evaluated_depsgraph_get()
        world, faces = evaluated_world(cloth, graph)
        preview = coordinates(cloth)
        np.testing.assert_allclose(world[:3, 2], mixed, atol=2e-6)
        np.testing.assert_allclose(world[3:6, 2], 0.001, atol=2e-6)
        np.testing.assert_allclose(world[6:, 2], inside, atol=2e-6)
        measured = inspection.show(bpy.context)
        assert measured['gap_method'] == 'triangles' and measured['clearance_group'] == regional.name
        assert measured['contact_triangles'] == measured['near_triangles'] == 0, measured
        assert any('Region Gap' in line and regional.name in line for line in inspection.summary())

    # The fully regional panel may deliberately sit closer than Minimum Gap.
    # Raising the body 0.25 mm then leaves all panels separated but too close.
    body.location.z = 0.00025
    bpy.context.view_layer.update()
    assert not inspection.visible() and not inspection.summary()
    measured = inspection.show(bpy.context)
    assert measured['near_triangles'] == 3 and measured['contact_triangles'] == 0, measured
    gap_geometry = measured['geometry_id']
    for i, (a, source, required) in enumerate(zip(
        measured['areas'], ('mixed', 'global', 'region'), (0.001, 0.001, 0.0005), strict=True,
    )):
        assert (a['component'], a['number']) == (i + 1, 1)
        assert tuple(a['triangles']) == tuple(a['near_triangles']) == (i,)
        assert not a['contact_triangles'] and not a['inside_vertices']
        # Body triangles 10 and 11 tessellate the top of the six-quad box.
        assert a['gap_faces'] and set(a['gap_faces']) <= {10, 11}
        (requirement,) = a['requirements']
        assert requirement['source'] == source and tuple(requirement['triangles']) == (i,)
        np.testing.assert_allclose(requirement['gap'], required, rtol=0, atol=1e-9)
        if source != 'global':
            assert a['group'] == regional.name
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    body.location.z = 0.00075
    bpy.context.view_layer.update()
    measured = inspection.show(bpy.context)
    assert measured['geometry_id'] != gap_geometry
    assert measured['near_triangles'] == 2 and measured['contact_triangles'] == 1, measured
    assert measured['crossing_triangles'] == 0 and measured['inside_vertices'] == 3, measured
    regional_area = measured['areas'][2]
    assert tuple(regional_area['contact_triangles']) == (2,)
    assert tuple(regional_area['inside_vertices']) == (6, 7, 8)
    body.location.z = 0
    bpy.context.view_layer.update()
    assert inspection.show(bpy.context)['near_triangles'] == 0

    # Region identities are fixed during Preview, unlike the two gap sliders.
    regional.add([7], 0, 'REPLACE')
    bpy.context.view_layer.update()
    assert not inspection.visible()
    try:
        inspection.show(bpy.context)
    except ValueError as exc:
        assert 'membership changed' in str(exc), exc
    else:
        raise AssertionError('Inspection silently used a different set of regional rows')
    regional.add([7], 1, 'REPLACE')
    p.clearance_group = ''
    try:
        inspection.show(bpy.context)
    except ValueError as exc:
        assert 'gap group changed' in str(exc), exc
    else:
        raise AssertionError('A removed region was silently replaced by the global gap')
    p.clearance_group = regional.name
    bpy.context.view_layer.update()
    assert inspection.show(bpy.context)['near_triangles'] == 0

    surface = Surface(*evaluated_world(body, graph))
    region = (1, 6, 7, 8)
    assert surface.assess(world, faces, 0.001, region=region, region_clearance=0.0005).findings == ()
    assert surface.check(world, faces, (0.001, 0.001, 0.0005)) == 0
    assert surface.check(world, faces, 0.001) == 1  # only the fully regional triangle

    # Test diagnoses on detached evaluated coordinates: one crossing and two
    # separated triangles that are too low. All remain over the box top.
    probe = world.copy()
    probe[:6, 2] = 0.00075
    probe[0, 2] = -0.002
    probe[6:, 2] = 0.00025
    probe.setflags(write=False)
    faces.setflags(write=False)
    for gap in (0.0005, 0.001):
        report = surface.assess(probe, faces, 0.001, region=region, region_clearance=gap)
        assert isinstance(report.findings, tuple)
        assert len(report.findings) == surface.check(probe, faces, (0.001, 0.001, gap)) == 3
        mixed, control, local = sorted(report.findings, key=lambda f: f.triangle)
        assert [(f.triangle, f.vertices, f.required_gap, f.source) for f in (mixed, control, local)] == [
            (0, (0, 1, 2), 0.001, 'mixed'),
            (1, (3, 4, 5), 0.001, 'global'),
            (2, (6, 7, 8), gap, 'region'),
        ]
        assert mixed.contact_faces and mixed.inside_vertices == (0,)
        for finding in (control, local):
            assert finding.gap_faces and finding.contact_faces == finding.inside_vertices == ()
    try:
        setattr(mixed, 'triangle', 1)
    except AttributeError:
        pass
    else:
        raise AssertionError('Clearance findings must be immutable')
    np.testing.assert_array_equal(coordinates(cloth), preview)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), preview)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.clearance_group = ''


def check_locked(body, p):
    faces = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)]
    # Exclusive: smoothing on scratch must never move a frozen panel. An
    # impossible clearance edit must leave the last valid Preview recoverable.
    cloth = mesh_object('Locked', square(-25, 0, -2, 12) + square(25, 0, 4, 12), faces)
    p.clothing_obj = cloth
    p.use_exclusive_mode = True
    p.exclusive_groups.add().group_name = group(cloth, 'Movable', [0, 1, 2, 3])
    # One frozen triangle is fully regional; the other shares only two
    # members. Neither may move to meet a newly requested gap.
    p.clearance_group = group(cloth, 'Frozen gap', [4, 5, 6])
    p.region_clearance = 0.001
    p.smooth_iterations = 1
    bpy.context.view_layer.update()
    original = coordinates(cloth)
    # A single simple smoothing pass at 3/4 moves both ends of the diagonal
    # to the square center. Never publish the resulting zero-area triangles.
    p.smooth_factor = 0.75
    before = set(bpy.data.objects), set(bpy.data.meshes)
    try:
        bpy.ops.efit.fit()
    except RuntimeError as exc:
        assert 'Smoothing collapsed a face' in str(exc), exc
    else:
        raise AssertionError('Expected the collapsed panel to block Preview')
    assert not fit_session.has_live_preview() and not fit_session.can_remove(cloth)
    assert before == (set(bpy.data.objects), set(bpy.data.meshes))
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.smooth_factor = 0.2
    assert bpy.ops.efit.fit() == {'FINISHED'}
    # Corrective Smooth restores the undeformed rest detail. Clearance
    # must lift the panel, not shrink its footprint like Simple Smooth.
    p.smooth_iterations = 2
    good = coordinates(cloth)
    np.testing.assert_allclose(good[:4, :2], original[:4, :2], rtol=0, atol=1e-7)
    np.testing.assert_array_equal(good[4:], original[4:])
    assert np.min(good[:, 2]) >= 0.001
    p.minimum_clearance = 0.006
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert fit_session.current(bpy.context)[1].status(cloth).error
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    p.minimum_clearance = 0.001
    assert not fit_session.current(bpy.context)[1].status(cloth).error
    # Frozen membership still imposes the regional gap. At 6 mm it cannot
    # be met; at 3 mm the unchanged 4 mm frozen panel may be applied.
    p.region_clearance = 0.006
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert fit_session.current(bpy.context)[1].status(cloth).error
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    p.region_clearance = 0.003
    assert not fit_session.current(bpy.context)[1].status(cloth).error
    # The 4 mm frozen panel clears the minimum but exceeds this inspection
    # maximum. The conflict is informational, not a new Apply constraint.
    from elastic_fit import inspection
    previous_limit = p.inspection_max_gap
    p.inspection_max_gap = .002
    frozen, = [a for a in inspection.show(bpy.context)['areas'] if a['component'] == 2]
    assert frozen['far_triangles'] == (2, 3) and not frozen['near_triangles']
    assert any(r['kind'] == 'frozen' and r['vertices'] == (4, 5, 6, 7) for r in frozen['roles'])
    assert 'maximum' in frozen['guidance'].lower() and 'minimum' in frozen['guidance'].lower()
    p.inspection_max_gap = previous_limit
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.clearance_group = ''

    # Put identical peaks above the gap. Only the movable one may
    # flatten when Laplacian smoothing is baked on the scratch mesh.
    points = square(-25, 0, 4, 12) + [(-25, 0, 8)] + square(25, 0, 4, 12) + [(25, 0, 8)]
    faces = [(k + i, k + (i + 1) % 4, k + 4) for k in (0, 5) for i in range(4)]
    cloth = mesh_object('Peaks', points, faces)
    p.clothing_obj = cloth
    p.use_exclusive_mode = True
    p.exclusive_groups.clear()
    p.exclusive_groups.add().group_name = group(cloth, 'Left', list(range(5)))
    p.smooth_iterations = 0
    bpy.context.view_layer.update()
    original = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.post_laplacian = True
    preview = coordinates(cloth)
    assert original[0, 2] < preview[4, 2] < original[4, 2] - 1e-6, preview
    np.testing.assert_array_equal(preview[5:], original[5:])
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    p.post_laplacian = False
    p.exclusive_groups.clear()


def check_surfaces(body):
    completed = 0
    # A face entirely inside does not intersect the shell. A face spanning the
    # whole box can cross it even with all corners outside.
    surface = Surface(coordinates(body), triangles(body.data))
    face = np.array([[0, 1, 2]])
    for z, count in ((-0.02, 1), (0, 1), (0.001, 0)):
        t = np.array([[0., 0., z], [0.04, 0., z], [0., 0.04, z]])
        assert surface.check(t, face, 0.001) == count
        completed += 1
    assert surface.check(np.array([[-1., -1., -0.02], [1., -1., -0.02], [0., 1., -0.02]]), face, 0) == 1
    completed += 1
    shift = np.array([10000., 0., 0.])
    translated = Surface(coordinates(body) + shift, triangles(body.data))
    for z in (-0.002, 0.0005):
        panel = np.array([[0., 0., z], [0.04, 0., z], [0., 0.04, z]]) + shift
        assert translated.check(panel, face, 0.001) == 1
        fixed = translated.repair(panel, face, 0.001)
        np.testing.assert_allclose(fixed[:, 2], 0.001, atol=1e-6, rtol=0)
        assert translated.check(fixed, face, 0.001) == 0
        completed += 1
    # A shallow dent with a pinned rim. Even though no neighbor can
    # move, raising the center 2 mm clears the plane with <1% edge change.
    dent = square(0, 0, 3, 20) + [(0, 0, -1)]
    fan = [(i, (i + 1) % 4, 4) for i in range(4)]
    settings = SimpleNamespace(fit_mode='FULL', ring_group='', seam_group='', rigid_group='', clearance_group='',
                               minimum_clearance=0.001, smooth_iterations=0, post_laplacian=False, repair_strain=1)
    for height in (5, 1.5):
        # At 1.5 mm the separate triangle clears both body and dent at
        # the start, but cuts the raised panel 5 mm from the center.
        lining = [(3, 0, height), (8, -1, height), (8, 1, height)]
        cloth = mesh_object('Pinned dent', dent + lining, fan + [(5, 6, 7)])
        original = coordinates(cloth)
        prepared = SimpleNamespace(originals=original, pose=None, fitted_array=[4], preserved_indices=[])
        solver = Constraints(bpy.context, cloth, body, SimpleNamespace(prepared=prepared, preserve_name=''), settings)
        if height == 5:
            raised = solver.refine(bpy.context, cloth, original.copy(), settings)
            np.testing.assert_array_equal(raised[:4], original[:4])
            np.testing.assert_array_equal(raised[5:], original[5:])
            assert 0.001 <= raised[4, 2] < 0.001001
            spokes = np.linalg.norm(raised[:4] - raised[4], axis=1)
            assert np.all(np.abs(spokes / np.linalg.norm(original[:4] - original[4], axis=1) - 1) < 0.01)
        else:
            try:
                solver.refine(bpy.context, cloth, original.copy(), settings)
            except ValueError as exc:
                assert 'crossed another part' in str(exc), exc
            else:
                raise AssertionError('Raising the dent cut through the lining')
        completed += 1
    # A tilted pleat can clear the plane by translating 4 mm. Snapping
    # only its buried corners shortens the 5.1 mm slant to 1.4 mm.
    pleat = np.array([[-4, 0, -3], [-3, 0, 2], [-4, 5, -3]]) * 0.001
    lining = pleat + [0, 0, 0.005]
    layers = np.vstack((pleat, lining))
    repaired = surface.repair(layers, np.vstack((face, face + 3)), 0.001)
    assert repaired[:3, 2].min() >= 0.001 - 1e-7
    assert 0.0041 < np.linalg.norm(repaired[1] - repaired[0]) < 0.0061
    np.testing.assert_allclose(repaired[3:], lining, rtol=0, atol=1e-12)
    completed += 1
    # A rigid tab extends from below the plane to an already clear ribbon.
    # Its 4 mm lift must carry the contact and not tear the 2 mm ribbon.
    tab = np.array([[0, 0, -3], [2, 0, -3], [0, 2, -3]]) * 0.001
    ribbon = tab + [0, 0, 0.006]
    assembly = np.vstack((tab, ribbon))
    held = np.array([0, 1, 2, 3])
    result = surface.repair(assembly, np.vstack((face, face + 3)), 0.001, linked=[held])
    assert result[:, 2].min() >= 0.001 - 1e-7
    np.testing.assert_allclose(result[held] - result[0], assembly[held] - assembly[0], atol=1e-10)
    assert np.linalg.norm(result[4] - result[3]) <= 0.0024
    completed += 1
    # Completely buried panel: the only witness is a ray through the +X
    # face, on or one rounding step from the shared diagonal y = z.
    cube = square(0, 0, -1, 1) + square(0, 0, 1, 1)
    shell = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7)]
    for i in range(4):
        j = (i + 1) % 4
        shell.extend(((i, j, j + 4), (i, j + 4, i + 4)))
    box = Surface(cube, shell)
    buried = np.array([[0, -0.25, -0.25], [0.25, -0.25, -0.25], [0, -0.375, -0.375]])
    for dz in (-2**-53, 0, 2**-53):
        assert box.check(buried + [0, 0, dz], face, 0.001) == 1, dz
        completed += 1
    return completed


def main():
    body, _, _, _ = fixture(False)
    p = bpy.context.scene.efit_props
    completed = 0
    for case, args in ((check_correction, (body, p)), (check_alignment, (body, p)),
                       (check_panels, (body, p)), (check_locked, (body, p)),
                       (check_neighbors, ()), (check_proportions, ()), (check_stage_budget, ()), (check_contact_budget, (body,)),
                       (check_material_repair, (body,)), (check_initial_material, (body,)), (check_linked_motion, (body,)),
                       (check_classic_exclusive, (body, p)), (check_details, (body, p)), (check_rings, (body, p)),
                       (check_adaptive_lift, ()), (check_joint_corner, ()), (check_contact_carry, ()),
                       (check_adjustments, (body, p))):
        case(*args)
        completed += 1
    # Each case returns its claim only after all behavioral assertions.
    # Keep the executions separate so a repeat cannot hide an omission.
    passed = []
    for case, args in ((check_contact_conflicts, ()), (check_projected_edge_reach, ()),
                       (check_padded_layer_shift, (body,)), (check_altitude_weighted_votes, (body,)),
                       (check_lift_gradient, ()), (check_short_edge_slack, ()), (check_endpoint_relative_shift, ()),
                       (check_exit_margins, ()), (check_incident_opposition, ()), (check_owner_backtracking, ()),
                       (check_midpoint_lower_bound, ()), (check_rigid_core_and_taper, ())):
        passed.append((case(*args), case.__name__))
    surface_checks = check_surfaces(body)
    from opening_cases import check_placement
    from opening_move_cases import check_opening_moves
    from wrap_cases import check_local_construction, check_strengths, check_wrap
    from local_wrap_cases import check_local_wrap
    from opening_flex_cases import check_opening_flex
    counts = {'regional_cases': completed, 'surface_checks': surface_checks}
    for case in (check_placement, check_opening_moves, check_wrap, check_strengths, check_local_construction, check_local_wrap, check_opening_flex):
        case()
        counts[case.__name__] = counts.get(case.__name__, 0) + 1
    print('@@ECF_CLEARANCE_CASES@@ ' + json.dumps({'passed': passed}))
    print('@@ECF_CONTRACTS@@ ' + json.dumps(counts))


if __name__ == '__main__':
    main()
