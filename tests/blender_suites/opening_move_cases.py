"""Exercise artist-guided cuff placement on a generated sleeve and wrist."""

from contextlib import ExitStack
from math import cos, pi
from unittest.mock import patch

import bpy
import numpy as np

from check_clearance import MM, coordinates, mesh_object
from elastic_fit import fit_session, opening_move, touchup
from elastic_fit.opening_check import placement
from elastic_fit.opening_move import position
from opening_cases import _selection
from pilot_openings import _configure, _cuff


_OPENING = 'rows:72'
_TARGET = 'rows:' + ','.join(map(str, range(48, 72)))
_REACH = 300.
_SHIFT = np.array([0., -86., 0.])
_START_WIDTH = 2 * 41 * cos(pi / 24)
_FIT_WIDTH = 2 * (34 + 5) * cos(pi / 24)


def _check_pair(ctx, *, station_mm=55):
    report = placement(ctx, 'CHECK', opening=_OPENING, target=_TARGET, station_mm=station_mm, minimum_mm=75)
    assert report['status'] == 'PLACEMENT_FAILED' and 'outside' in report['issues'], report
    return report


def _verified(report, sample):
    assert report['status'] == 'VERIFIED' and report['sample'] == sample, report
    assert (report['opening'], report['target']) == (_OPENING, _TARGET), report
    assert report['requirements']['station_mm'] == 55 and report['requirements']['minimum_mm'] == 75, report
    assert report['measurements']['contains'] is True, report
    return report['measurements']


def _other_data(ctx, body, cloth):
    return (
        _selection(ctx, body, cloth), coordinates(body).tobytes(),
        tuple((obj.data, tuple(tuple(row) for row in obj.matrix_world),
               tuple(tuple(e.vertices) for e in obj.data.edges),
               tuple(tuple(f.vertices) for f in obj.data.polygons)) for obj in (body, cloth)),
        tuple(tuple(loop.uv) for loop in cloth.data.uv_layers['Cut'].data),
        tuple(row.value for row in cloth.data.attributes['Hem mark'].data),
        tuple((v.index, g.group, g.weight) for v in cloth.data.vertices for g in v.groups),
    )


def _reject(ctx, action, **options):
    try:
        position(ctx, action, **options)
    except ValueError:
        return
    raise AssertionError(f'Accepted opening move {action} {options!r}')


def _begin(ctx, body, cloth, original):
    _configure(body, cloth, 'CLASSIC')
    ctx.scene.efit_props.start_alignment = 'MANUAL'
    assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
    assert ctx.scene.efit_props.show_start_position
    np.testing.assert_array_equal(coordinates(cloth), original)


def _review(ctx):
    reviewed = position(ctx, 'REVIEW', reach_mm=_REACH)
    assert reviewed['active'] is True and reviewed['reach_mm'] == _REACH, reviewed
    assert isinstance(reviewed['move_id'], str) and reviewed['move_id'], reviewed
    assert reviewed['moved'] == 96, reviewed
    np.testing.assert_allclose(reviewed['delta_mm'], _SHIFT, rtol=0, atol=.02)
    before = reviewed['before']
    assert before['status'] == 'PLACEMENT_FAILED' and 'outside' in before['issues'], before
    after = reviewed['after']
    assert after['status'] == 'VERIFIED', after
    m0, m1 = before['measurements'], after['measurements']
    assert (m0['contains'], m1['contains']) == (False, True), (m0, m1)
    np.testing.assert_allclose([m0['axial_mm'], m0['transverse_mm'], m0['width_mm']],
                               [50, 86, _START_WIDTH], rtol=0, atol=.02)
    np.testing.assert_allclose([m1['axial_mm'], m1['transverse_mm'], m1['width_mm']],
                               [50, 0, _START_WIDTH], rtol=0, atol=.02)
    assert position(ctx, 'STATUS') == reviewed
    return reviewed['move_id']


def _placed(ctx, cloth, original):
    assert position(ctx, 'STATUS') == {'active': False}
    assert ctx.scene.efit_props.show_start_position and fit_session.has_live_preview()
    assert not fit_session.can_remove(cloth), 'Use finalized the fit instead of moving the starting fabric'
    actual = coordinates(cloth)
    np.testing.assert_allclose((actual - original) / MM, np.tile(_SHIFT, (96, 1)), rtol=0, atol=.02)
    measures = _verified(placement(ctx, 'STATUS'), 'Starting position')
    assert abs(measures['width_mm'] - _START_WIDTH) < .02, measures
    return actual


def _use(ctx, cloth, original):
    move_id = _review(ctx)
    used = position(ctx, 'USE', move_id=move_id)
    assert used['active'] is False and used['used'] is True and used['move_id'] == move_id, used
    assert used['undo_steps'] == 1, used
    _verified(used['placement'], 'Starting position')
    return _placed(ctx, cloth, original)


def _check_read_only(ctx, body, cloth, original):
    others = _other_data(ctx, body, cloth)
    assert position(ctx, 'STATUS') == {'active': False}
    _reject(ctx, 'REVIEW', reach_mm=_REACH)  # No declared pair.
    placement(ctx, 'SUGGEST', opening=_OPENING, side='LEFT')
    _reject(ctx, 'REVIEW', reach_mm=_REACH)  # Suggestions are not declarations.
    _check_pair(ctx)
    for reach in (None, 0., -1., float('inf'), float('nan')):
        _reject(ctx, 'REVIEW', reach_mm=reach)
    _reject(ctx, 'REVIEW', reach_mm=_REACH, move_id='extra')
    _reject(ctx, 'STATUS', reach_mm=_REACH)
    _reject(ctx, 'DISMISS', move_id='extra')

    move_id = _review(ctx)
    _reject(ctx, 'USE', move_id=move_id, reach_mm=_REACH)
    _reject(ctx, 'USE')
    _reject(ctx, 'USE', move_id=move_id + '-wrong')
    np.testing.assert_array_equal(coordinates(cloth), original)
    assert _other_data(ctx, body, cloth) == others

    move_id = _review(ctx)
    # A fresh declaration can still fail for the same reason, but the old
    # confirmation must not authorize edits under the new artist limits.
    _check_pair(ctx, station_mm=56)
    _reject(ctx, 'USE', move_id=move_id)
    _check_pair(ctx)
    move_id = _review(ctx)
    assert position(ctx, 'DISMISS') == {'active': False}
    assert position(ctx, 'STATUS') == {'active': False}
    _reject(ctx, 'USE', move_id=move_id)
    np.testing.assert_array_equal(coordinates(cloth), original)
    assert _other_data(ctx, body, cloth) == others


def _brush(ctx):
    moved = touchup.edit(ctx, 'MOVE', 0, .05, delta=(0, 0, MM))
    assert moved['changed'] > 0 and moved['undo_steps'] == 2, moved


def _check_move_history(ctx, body, cloth, original):
    others = _other_data(ctx, body, cloth)
    placed = _use(ctx, cloth, original)
    _brush(ctx)
    assert coordinates(cloth)[0, 2] > placed[0, 2] + .9 * MM
    assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 1
    np.testing.assert_array_equal(coordinates(cloth), placed)
    assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 0
    np.testing.assert_array_equal(coordinates(cloth), original)

    _check_pair(ctx)
    _use(ctx, cloth, original)
    _brush(ctx)
    assert touchup.edit(ctx, 'RESET')['undo_steps'] == 0
    np.testing.assert_array_equal(coordinates(cloth), original)
    assert _other_data(ctx, body, cloth) == others


def _check_move_readback_rollback(ctx, body, cloth, original):
    others = _other_data(ctx, body, cloth)
    brush = touchup.edit(ctx, 'MOVE', 0, .05, delta=(0, 0, MM))
    assert brush['changed'] > 0 and brush['undo_steps'] == 1, brush
    before = coordinates(cloth)
    assert before[0, 2] > original[0, 2] + .9 * MM
    declared = _check_pair(ctx)
    move_id = _review(ctx)
    digest = opening_move.geometry_digest

    def mismatched_readback(local, points, triangles):
        # The exact check sees an already-written move, not the preflight mesh.
        np.testing.assert_array_equal(local, coordinates(cloth))
        np.testing.assert_allclose((local - before) / MM, np.tile(_SHIFT, (96, 1)), rtol=0, atol=.02)
        readback = local.copy()
        readback[0, 2] = np.nextafter(readback[0, 2], np.float32(1.))
        return digest(readback, points, triangles)

    with patch.object(opening_move, 'geometry_digest', side_effect=mismatched_readback) as readback:
        try:
            position(ctx, 'USE', move_id=move_id)
        except ValueError as error:
            assert 'The live mesh did not match the review.' in str(error), error
        else:
            raise AssertionError('Use accepted a mismatched live readback.')
    readback.assert_called_once()
    assert coordinates(cloth).tobytes() == before.tobytes()
    assert _other_data(ctx, body, cloth) == others
    assert position(ctx, 'STATUS') == {'active': False}
    assert placement(ctx, 'REFRESH') == declared
    _reject(ctx, 'USE', move_id=move_id)

    retry_id = _review(ctx)
    used = position(ctx, 'USE', move_id=retry_id)
    assert used['used'] is True and used['move_id'] == retry_id and used['undo_steps'] == 2, used
    _placed(ctx, cloth, before)
    assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 1
    assert coordinates(cloth).tobytes() == before.tobytes()
    assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 0
    assert coordinates(cloth).tobytes() == original.tobytes()
    assert _other_data(ctx, body, cloth) == others


def _show_fit(ctx, cloth):
    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}, 'Applied the starting position instead of requiring Show Fit'
    ctx.scene.efit_props.show_start_position = False
    # Read STATUS without REFRESH: Show Fit must recheck the declared pair.
    m = _verified(placement(ctx, 'STATUS'), 'Preview')
    # 24-sided wrist with radius 34 mm, wrapped at 5 mm stand-off. Allow
    # faceted normals but distinguish a rewrap from the 81.3 mm start width.
    assert abs(m['width_mm'] - _FIT_WIDTH) < 2., m
    return coordinates(cloth)


def _protected_moves(ctx, body, cloth):
    """A wrong group, stale approval or live edit must not change the saved result."""
    from check_pose import _bind

    p = ctx.scene.efit_props
    fixed = cloth.vertex_groups.new(name='Button')
    fixed.add(list(range(96, 103)), .25, 'REPLACE')
    cloth.vertex_groups.new(name='Partial').add([96], 1., 'REPLACE')
    target = body.vertex_groups.new(name='Wrist')
    target.add(list(range(48, 72)), 1., 'REPLACE')
    bone = _bind(cloth)
    # _bind builds a rig at the translated pose panel's origin, not this cuff's.
    cloth.modifiers['Skin'].object.location = cloth.location
    cloth.vertex_groups['Sleeve'].add(list(range(103)), 1., 'REPLACE')
    bone.location.y = .001
    ctx.view_layer.update()
    original = coordinates(cloth)
    _begin(ctx, body, cloth, original)
    options = dict(protect_wrap=True, reach_mm=_REACH)

    def declare():
        result = placement(ctx, 'CHECK', opening=_OPENING, target='Wrist', minimum_mm=80, station_mm=55)
        assert result['status'] == 'PLACEMENT_FAILED', result

    def use():
        declare()
        assert bpy.ops.efit.position_opening(action='REVIEW', fixed_group='Button', outside_mm=1., **options) == {'FINISHED'}
        move = position(ctx, 'STATUS')
        assert move['wrap']['protected']['outside_max_mm'] == 0.
        assert bpy.ops.efit.position_opening(action='USE', move_id=move['move_id']) == {'FINISHED'}
        p.show_start_position = False
        assert placement(ctx, 'STATUS')['wrap'] == move['wrap']
        np.testing.assert_array_equal(coordinates(cloth)[96:], original[96:])

    try:
        declare()
        for name in ('Missing', 'Partial', 'Sleeve'):
            _reject(ctx, 'REVIEW', fixed_group=name, **options)
        # The unprotected button would move about 98 mm. No held rows may
        # be inferred from its proximity to the start.
        try:
            position(ctx, 'REVIEW', outside_mm=1., **options)
        except ValueError as error:
            assert 'exceeds' in str(error), error
        else:
            raise AssertionError('Ignored the outside movement budget.')
        assert position(ctx, 'STATUS') == {'active': False}
        np.testing.assert_array_equal(coordinates(cloth), original)
        move = position(ctx, 'REVIEW', fixed_group='Button', **options)
        fixed.remove([96])
        _reject(ctx, 'USE', move_id=move['move_id'])
        np.testing.assert_array_equal(coordinates(cloth), original)
        fixed.add([96], .25, 'REPLACE')

        for mode in ('UNDO', 'RESET'):
            use()
            wrapped = coordinates(cloth)
            target.remove([48])
            assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
            np.testing.assert_array_equal(coordinates(cloth), wrapped)
            target.add([48], 1., 'REPLACE')
            p.show_start_position = True
            assert touchup.edit(ctx, mode)['undo_steps'] == 0
            np.testing.assert_array_equal(coordinates(cloth), original)

        use()
        # Clearing the diagnostic cannot release protection. A sub-tolerance
        # edit to one fixed row must still fail exact Apply readback.
        placement(ctx, 'CLEAR')
        cloth.data.vertices[96].co.z += 2e-8
        cloth.data.update()
        changed = coordinates(cloth)
        assert changed[96, 2] != original[96, 2]
        assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
        np.testing.assert_array_equal(coordinates(cloth), changed)
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)
    finally:
        if fit_session.has_live_preview():
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        rig = cloth.modifiers['Skin'].object
        armature = rig.data
        bpy.data.objects.remove(rig, do_unlink=True)
        bpy.data.armatures.remove(armature)


def check_opening_moves():
    ctx = bpy.context
    window = ctx.window
    with ExitStack() as cleanup:
        scene = bpy.data.scenes.new('ECF Opening Move')
        cleanup.callback(bpy.data.scenes.remove, scene)
        cleanup.callback(setattr, window, 'scene', window.scene)
        window.scene = scene
        scene.unit_settings.scale_length = 1

        def create_mesh(name, geometry):
            obj = mesh_object(name, *geometry)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        cuff = _cuff(34, True)
        body = create_mesh('Opening Move Body', cuff.body)
        cloth = create_mesh('Opening Move Sleeve', cuff.garment)
        cloth.data.uv_layers.new(name='Cut').data[1].uv = (.125, .75)
        cloth.data.attributes.new('Hem mark', 'INT', 'POINT').data[1].value = 42
        cloth.vertex_groups.new(name='Sewing mark').add([1, 10], .75, 'REPLACE')
        for vertex in body.data.vertices:
            vertex.select = 48 <= vertex.index < 72
        for vertex in cloth.data.vertices:
            vertex.select = vertex.index == 72
        cloth.select_set(True)
        ctx.view_layer.objects.active = cloth
        ctx.view_layer.update()

        original = coordinates(cloth)
        others = _other_data(ctx, body, cloth)
        try:
            _begin(ctx, body, cloth, original)
            _check_read_only(ctx, body, cloth, original)
            _check_move_history(ctx, body, cloth, original)
            _check_move_readback_rollback(ctx, body, cloth, original)

            _check_pair(ctx)
            _use(ctx, cloth, original)
            _show_fit(ctx, cloth)
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), original)
            assert not fit_session.has_live_preview() and not fit_session.can_remove(cloth)
            assert _other_data(ctx, body, cloth) == others

            _begin(ctx, body, cloth, original)
            _check_pair(ctx)
            op = bpy.ops.efit.position_opening
            assert op(action='REVIEW', reach_mm=_REACH) == {'FINISHED'}
            move_id = position(ctx, 'STATUS')['move_id']
            assert op(action='STATUS') == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), original)
            assert op(action='DISMISS') == {'FINISHED'}
            assert position(ctx, 'STATUS') == {'active': False}
            _reject(ctx, 'USE', move_id=move_id)
            assert op(action='REVIEW', reach_mm=_REACH) == {'FINISHED'}
            assert op(action='USE', move_id=position(ctx, 'STATUS')['move_id']) == {'FINISHED'}
            _placed(ctx, cloth, original)
            assert _other_data(ctx, body, cloth) == others

            fitted = _show_fit(ctx, cloth)
            assert bpy.ops.efit.preview_apply() == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), fitted)
            assert not fit_session.has_live_preview() and fit_session.can_remove(cloth)
            assert bpy.ops.efit.remove() == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), original)
            assert not fit_session.can_remove(cloth)
            assert _other_data(ctx, body, cloth) == others

            from pilot_hardware import _garment
            hardware, _ = _garment(cuff, 'button')
            _protected_moves(ctx, body, create_mesh('Rigged button sleeve', hardware))
            from pilot_attachments import check_attachments
            check_attachments()
        finally:
            if bpy.ops.efit.preview_cancel.poll():
                bpy.ops.efit.preview_cancel()
            placement(ctx, 'CLEAR')
