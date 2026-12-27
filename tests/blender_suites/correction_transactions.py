"""Live Preview transaction boundaries. Imported by the regional suite."""

from unittest.mock import patch

import bpy
import numpy as np

from check_clearance import coordinates, fixture, mesh_object
from elastic_fit import candidate_apply as transaction, candidate_review, fit_session, geometry, inspection, touchup
from elastic_fit.clearance import TriangleSurface


def setup(p, body, cloth, limit=20, gap=.001):
    p.body_obj, p.clothing_obj = body, cloth
    p.start_alignment, p.fit_solver, p.proxy_triangles = 'MANUAL', 'CLASSIC', 10000
    p.fit_amount = p.smooth_iterations = p.disp_smooth_passes = 0
    p.post_laplacian = p.use_proximity_falloff = p.auto_correct_clipping = False
    p.minimum_clearance, p.inspection_max_gap, p.repair_strain = gap, 0, limit
    bpy.context.view_layer.update()
    assert bpy.ops.efit.fit() == {'FINISHED'}


def choose(target, *, outcome='ACCEPTABLE', extended=None):
    ctx = bpy.context
    status: dict = candidate_review.review(ctx, 'START', target=target, preferences=('LOCAL',))
    for _ in range(status['count'] - 1):
        status = candidate_review.review(ctx, 'NEXT')
        row = next(r for r in status['comparison']['candidates'] if r['candidate_id'] == status['current'])
        if row['outcome'] == outcome and (extended is None or bool(row['outside_target']) == extended):
            assert status['eligible'] == (outcome == 'ACCEPTABLE'), status
            return dict(revision=status['revision'], candidate_id=status['current']), row
    raise AssertionError((target, outcome, extended, [(r['operation'], r['outcome'], r['reasons']) for r in status['comparison']['candidates']]))


def strip():
    points = [(x, y, 2.5 if x < -30 else 12.5) for x in range(-60, 61, 20) for y in (-20, 0)]
    faces = [tri for i in range(0, 12, 2) for tri in ((i, i + 2, i + 3), (i, i + 3, i + 1))]
    return mesh_object('Correction strip', points, faces)


def _limits(p):
    ctx = bpy.context
    body, _, _, _ = fixture(False)
    cloth = strip()
    start = coordinates(cloth)
    for limit in (8, 20):
        setup(p, body, cloth, limit, .010)
        if limit == 8:
            # A 7.5 mm local lift compresses the adjacent sloping edge by
            # about 10%, even though the target itself clears the plane.
            request, _ = choose((0, 1), outcome='REJECTED', extended=False)
            refused = transaction.apply_correction(ctx, **request)
            assert not refused['applied'] and refused['rollback'] == 'not_needed', refused
            np.testing.assert_array_equal(coordinates(cloth), start)
        for extended in ((True,) if limit == 8 else (False, True)):
            request, row = choose((0, 1), extended=extended)
            if limit == 20 and extended:
                selected = candidate_review.current(ctx)
                assert selected and selected.decision['recommendation'] != request['candidate_id']
            result = transaction.apply_correction(ctx, **request)
            assert result['applied'] and result['verification']['outcome'] == 'ACCEPTABLE', result
            final = coordinates(cloth)
            assert np.min(final[:4, 2]) > .01 and bool(np.any(final[4:] != start[4:])) == extended
            np.testing.assert_array_equal(final[-2:], start[-2:])
            edges = np.array([tuple(e.vertices) for e in cloth.data.edges])
            lengths = [np.linalg.norm(shape[edges[:, 0]] - shape[edges[:, 1]], axis=1) for shape in (start, final)]
            assert np.max(abs(lengths[1] / lengths[0] - 1)) <= limit / 100, row
            assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 0
            np.testing.assert_array_equal(coordinates(cloth), start)
            newer, _ = choose((0, 1), extended=extended)
            assert newer['candidate_id'] == request['candidate_id'] and newer['revision'] != request['revision']
            assert not transaction.apply_correction(ctx, **request)['applied']
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}


def _transformed(p):
    ctx = bpy.context
    body, cloth, _, _ = fixture(True)
    start = coordinates(cloth)
    matrix = cloth.matrix_world.copy()
    setup(p, body, cloth)
    request, _ = choose((0,))
    result = transaction.apply_correction(ctx, **request)
    assert result['applied'] and cloth.matrix_world == matrix, result
    graph = ctx.evaluated_depsgraph_get()
    shape = geometry.world_geometry(cloth.evaluated_get(graph))
    shell = TriangleSurface(*geometry.body_geometry(body.evaluated_get(graph)))
    assert shell.assess(*shape, p.minimum_clearance).geometry_id == request['candidate_id']
    assert np.min(shape[0][:, 2] - body.location.z) > .001
    retained = coordinates(cloth)
    body.location.z += .01
    ctx.view_layer.update()
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    np.testing.assert_array_equal(coordinates(cloth), retained)
    body.location.z -= .01
    ctx.view_layer.update()
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), retained)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), start)


def _interruptions(p):
    ctx = bpy.context
    body, cloth, _, _ = fixture(False)
    start = coordinates(cloth)
    setup(p, body, cloth)
    touchup.edit(ctx, 'PIN', 4, .001)
    touchup.edit(ctx, 'MOVE', 5, .001, delta=(0, 0, .0005))
    live = fit_session.current(ctx)
    assert live
    preview = live[1]
    previous = preview.touchup
    assert previous
    before = coordinates(cloth)
    body_start = coordinates(body)
    resources = set(bpy.data.meshes), set(bpy.data.objects)
    write = fit_session._write_coordinates
    publish = transaction._publish
    verify = transaction._verify
    hide = inspection.hide

    def fail(*_):
        raise RuntimeError('Injected interruption')

    def partial(mesh, values, uvs):
        if not np.array_equal(values, before):
            mesh.vertices[1].co = values[1]
            mesh.update()
            fail()
        write(mesh, values, uvs)

    def corrupt(mesh, values, uvs):
        write(mesh, values, uvs)
        if not np.array_equal(values, before):
            # A single float32 ULP on the unrelated panel is not authorized.
            mesh.vertices[4].co.z = np.nextafter(values[4, 2], np.float32(1))
            mesh.update()

    def after_verify(*args):
        report = verify(*args)
        if not np.array_equal(coordinates(cloth), before):
            fail()
        return report

    def after_publish(*args):
        publish(*args)
        fail()

    def cleanup():
        hide()
        fail()

    for owner, name, inject, stage, rollback in (
            (transaction, '_stage', fail, 'stage', 'not_needed'),
            (inspection, 'hide', cleanup, 'cleanup', 'not_needed'),
            (fit_session, '_write_coordinates', partial, 'write', 'restored'),
            (fit_session, '_write_coordinates', corrupt, 'readback', 'restored'),
            (transaction, '_verify', after_verify, 'verification', 'restored'),
            (transaction, '_publish', after_publish, 'history', 'restored')):
        request, _ = choose((0, 1))
        with patch.object(owner, name, inject):
            result = transaction.apply_correction(ctx, **request)
        assert (result['applied'], result['stage'], result['rollback']) == (False, stage, rollback), result
        assert result['error'] and not preview.status(cloth).error and not candidate_review.current(ctx)
        assert preview.touchup is previous and len(previous.history) == 2 and previous.pinned[4]
        assert resources == (set(bpy.data.meshes), set(bpy.data.objects))
        np.testing.assert_array_equal(coordinates(cloth), before)
        np.testing.assert_array_equal(coordinates(body), body_start)
        print('CORRECTION BOUNDARY', stage, rollback, result['error'])
    assert touchup.edit(ctx, 'UNDO') == dict(changed=1, pinned=1, undo_steps=1)
    np.testing.assert_array_equal(coordinates(cloth), start)
    request, _ = choose((0, 1))
    with patch.object(transaction, '_verify', after_verify), patch.object(transaction, '_restore', fail):
        # Force a failure *after* the write and then deny restoration. The
        # damaged Preview must be blocked, but Cancel must still be available.
        before = start
        result = transaction.apply_correction(ctx, **request)
    assert not result['applied'] and result['rollback'] == 'failed' and preview.status(cloth).error, result
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), start)


def _stale(p):
    ctx = bpy.context
    body, cloth, _, _ = fixture(False)
    group = cloth.vertex_groups.new(name='Lining')
    group.add([5], .25, 'REPLACE')
    setup(p, body, cloth)
    floor, hem = body.data.vertices[0].co.z, cloth.data.vertices[7].co.z
    for change in ('weight', 'body', 'transform', 'share', 'clothing', 'topology'):
        request, _ = choose((0, 1))
        if change == 'weight':
            group.add([5], .75, 'REPLACE')
        elif change == 'body':
            body.data.vertices[0].co.z -= .001
            body.data.update()
        elif change == 'transform':
            body.location.x = .002
        elif change == 'share':
            other = cloth.copy()
            ctx.collection.objects.link(other)
        elif change == 'clothing':
            cloth.data.vertices[7].co.z += .001
            cloth.data.update()
        else:
            cloth.data.polygons[0].flip()
            cloth.data.update()
        ctx.view_layer.update()
        before = coordinates(cloth)
        result = transaction.apply_correction(ctx, **request)
        assert not result['applied'] and result['rollback'] == 'not_needed', (change, result)
        np.testing.assert_array_equal(coordinates(cloth), before)
        print('CORRECTION STALE', change, result['error'])
        if change == 'share':
            bpy.data.objects.remove(other, do_unlink=True)
        elif change == 'body':
            body.data.vertices[0].co.z = floor
            body.data.update()
        elif change == 'transform':
            body.location.x = 0
        elif change == 'clothing':
            cloth.data.vertices[7].co.z = hem
            cloth.data.update()
        elif change == 'topology':
            cloth.data.polygons[0].flip()
            cloth.data.update()
        ctx.view_layer.update()
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}


def _withheld(p):
    ctx = bpy.context
    body, _, _, _ = fixture(False)
    # A straight lift to the required 1 mm would tunnel through the lining
    # at 0.75 mm. Both endpoints alone can look intersection-free.
    cloth = mesh_object('Intervening lining',
                        [(-30, -30, .25), (-10, -30, .25), (-30, -10, .25),
                         (-60, -60, .75), (60, -60, .75), (-60, 60, .75)], [(0, 1, 2), (3, 4, 5)])
    setup(p, body, cloth)
    before = coordinates(cloth)
    status = candidate_review.review(ctx, 'START', target=(0,))
    rows = status['comparison']['candidates']
    assert any(r.get('layer_path', {}).get('blocked') or r.get('layer_path', {}).get('uncertain') for r in rows), rows
    for _ in range(status['count']):
        assert not status['eligible']
        result = transaction.apply_correction(ctx, revision=status['revision'], candidate_id=status['current'])
        assert not result['applied'] and result['rollback'] == 'not_needed'
        np.testing.assert_array_equal(coordinates(cloth), before)
        status = candidate_review.review(ctx, 'NEXT')
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

    cloth = mesh_object('Locked joint', [(-30, -30, -2), (-10, -30, -2), (-30, -10, -2),
                                         (10, 10, -2), (30, 10, -2), (10, 30, -2)], [(0, 1, 2), (3, 4, 5)])
    setup(p, body, cloth)
    before = coordinates(cloth)
    assert touchup.edit(ctx, 'PIN', 3, .001)['pinned'] == 1
    # One fixed corner allows the rest of the second face to change its
    # penetration witnesses. Only a fully fixed face is a known remainder.
    uncertain, _ = choose((0, 1), outcome='INCONCLUSIVE')
    assert not transaction.apply_correction(ctx, **uncertain)['applied']
    np.testing.assert_array_equal(coordinates(cloth), before)
    assert touchup.edit(ctx, 'PIN', 3, .05)['pinned'] == 3
    partial, _ = choose((0, 1), outcome='IMPROVED_INCOMPLETE')
    assert not transaction.apply_correction(ctx, **partial)['applied']
    np.testing.assert_array_equal(coordinates(cloth), before)
    request, _ = choose((0,))
    with patch.object(transaction, 'MAX_HISTORY_BYTES', 1):
        refused = transaction.apply_correction(ctx, **request)
    assert not refused['applied'] and refused['undo_steps'] == 2 and refused['can_undo']
    np.testing.assert_array_equal(coordinates(cloth), before)
    request, _ = choose((0,))
    assert transaction.apply_correction(ctx, **request)['applied']
    np.testing.assert_array_equal(coordinates(cloth)[3:], before[3:])
    status = candidate_review.review(ctx, 'START', target=(0,))
    assert not status['eligible'] and status['comparison']['status'] == 'CLEAR'
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}


def _regional(p):
    # The raised lid leaves 1.5 mm, enough for the global 1 mm but short
    # of the declared 3 mm on the left. The right island is frozen.
    ctx = bpy.context
    body, cloth, _, _ = fixture(False)
    for v in list(cloth.data.vertices)[:4]:
        v.co.z = .0035
    cloth.data.update()
    start = coordinates(cloth)
    cloth.vertex_groups.new(name='Left').add([0, 1, 2, 3], 1, 'REPLACE')
    p.body_obj, p.clothing_obj = body, cloth
    p.use_exclusive_mode = True
    p.exclusive_groups.add().group_name = 'Left'
    p.fit_solver, p.clearance_group, p.region_clearance = 'CONSTRAINED', 'Left', .003
    ctx.view_layer.update()
    assert bpy.ops.efit.fit() == {'FINISHED'}
    body.location.z = .002
    ctx.view_layer.update()
    base = coordinates(cloth)
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
    request, _ = choose((0, 1))
    receipt = transaction.apply_correction(ctx, **request)
    assert receipt['applied'], receipt
    assert receipt['verification']['requirements']['group'] == 'Left'
    assert tuple(receipt['verification']['construction']['frozen']) == (4, 5, 6, 7)
    assert np.min(coordinates(cloth)[:4, 2]) >= .005
    np.testing.assert_array_equal(coordinates(cloth)[4:], start[4:])
    assert bpy.ops.efit.touch_up(mode='UNDO') == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), base)
    request, _ = choose((0, 1))
    assert transaction.apply_correction(ctx, **request)['applied']
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), start)
    p.use_exclusive_mode = False
    p.exclusive_groups.clear()
    p.clearance_group = ''


def check_transactions(p):
    _stale(p)
    _limits(p)
    _transformed(p)
    _interruptions(p)
    _withheld(p)
    _regional(p)
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}
