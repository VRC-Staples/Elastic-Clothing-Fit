"""Exercise regional constraints and recovery on disposable Blender meshes."""

import json
from types import SimpleNamespace

import bpy
import numpy as np

from check_clearance import coordinates, fixture, mesh_object, square
from elastic_fit import fit_session
from elastic_fit.clearance import Surface, triangles
from elastic_fit.constraints import Constraints, _EdgeFollow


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
    settings = SimpleNamespace(seam_group=group(cloth, 'Seam', [0, 3]), rigid_group=group(cloth, 'Badge', [6, 7, 8]),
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
    p.seam_group = group(cloth, 'Stitches', [1, 2, 4, 7])
    p.rigid_group = group(cloth, 'Badge', list(range(8, 12)))
    p.preserve_group = group(cloth, 'Lining', list(range(12, 16)))
    p.clearance_group = group(cloth, 'Left panel', list(range(4)))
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
    for case, args in ((check_panels, (body, p)), (check_locked, (body, p)),
                       (check_neighbors, ()), (check_linked_motion, (body,)),
                       (check_classic_exclusive, (body, p)), (check_details, (body, p))):
        case(*args)
        completed += 1
    print('@@ECF_CONTRACTS@@ ' + json.dumps({'regional_cases': completed, 'surface_checks': check_surfaces(body)}))


if __name__ == '__main__':
    main()
