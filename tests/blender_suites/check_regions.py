"""Exercise regional constraints and recovery on disposable Blender meshes."""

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


def check_alignment(body, p):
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
    for right in (-5, 55):
        points, panels = [], []
        for x, center in ((-50, -5), (70, right)):
            for y in (center - 120, center + 120):
                panels.append(tuple(range(len(points), len(points) + 4)))
                points.extend([(x - 25, y, -70), (x + 25, y, -70), (x + 25, y, -10), (x - 25, y, -10)])
        p.clothing_obj = pair = mesh_object('Split panels', points, panels)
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

    # Front and back need incompatible shifts (+9 and -3 mm): the
    # best common placement leaves exactly 6 mm for each side to repair.
    shift = _gap_shift(9, -3)
    assert 9 - shift == shift + 3 == 6
    assert _gap_shift(-8, -3) == -3 and _gap_shift(3, 8) == 3
    p.fit_solver = 'CLASSIC'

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
    result = _relocate(shell, FabricSurface(local, patch), local, local, failed, patch,
                       np.array([.1]), np.arange(3), np.zeros(3, dtype=bool), walls, .199)
    assert result is not None and not shell.check(result, patch, .1)
    assert (result[:, 2] <= -1.1).all() or (result[:, 2] >= 1.1).all()
    np.testing.assert_allclose(result, local + failed)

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
    p.fit_amount = 0.75
    np.testing.assert_array_equal(coordinates(cloth)[12:], original[12:])
    p.fit_amount = 0
    # A stale body must not be committed. Cancel still owns the starting mesh.
    body.location.z += 0.01
    bpy.context.view_layer.update()
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    assert fit_session.current(bpy.context) is not None
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    body.location.z = 0
    p.seam_group = p.preserve_group = p.rigid_group = p.clearance_group = ''


def check_locked(body, p):
    faces = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)]
    # Exclusive: smoothing on scratch must never move a frozen panel. An
    # impossible clearance edit must leave the last valid Preview recoverable.
    cloth = mesh_object('Locked', square(-25, 0, -2, 12) + square(25, 0, 4, 12), faces)
    p.clothing_obj = cloth
    p.use_exclusive_mode = True
    p.exclusive_groups.add().group_name = group(cloth, 'Movable', [0, 1, 2, 3])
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
    p.smooth_iterations = 2
    good = coordinates(cloth)
    np.testing.assert_array_equal(good[4:], original[4:])
    assert np.min(good[:, 2]) >= 0.001
    p.minimum_clearance = 0.006
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert fit_session.current(bpy.context)[1].status(cloth).error
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    p.minimum_clearance = 0.001
    assert not fit_session.current(bpy.context)[1].status(cloth).error
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), good)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)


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
    print('@@ECF_CLEARANCE_CASES@@ ' + json.dumps({'passed': passed}))
    print('@@ECF_CONTRACTS@@ ' + json.dumps({'regional_cases': completed, 'surface_checks': check_surfaces(body)}))


if __name__ == '__main__':
    main()
