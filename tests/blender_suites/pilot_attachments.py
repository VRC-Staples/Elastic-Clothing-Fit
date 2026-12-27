"""Independent rigid measurements on generated hardware, using the displayed Blender mesh."""

from contextlib import ExitStack, contextmanager
from time import perf_counter

import bpy
import numpy as np

from check_clearance import mesh_object
from check_pose import _bind
from elastic_fit import attachment_check, fit_session, opening_check, opening_move, touchup
from pilot_hardware import _garment, _snapshot, _structure
from pilot_layers import _reset
from pilot_openings import _configure, _cuff, _world


CTX = bpy.context
BUTTON = ('Button', 'Patch')
BUCKLE = ('Buckle', 'Strap')
# Each support is a single indexed face; the button and buckle lie above
# different sides of the sleeve. Neither follows the second, nearer lining.
PATCH = [48, 49, 73]
STRAP = [30, 31, 55]


def garment(kind):
    case = _cuff(34, True)
    (points, faces), button = _garment(case, 'button')
    groups = dict(Button=list(button), Patch=PATCH, Cuff=list(range(72, 96)))
    pairs: list[tuple[str, str]] = [BUTTON]
    if kind == 'damaged':
        faces.append(faces[-1])
    if kind == 'embedded':
        points[96:] = [(x, y-49, z) for x, y, z in points[96:]]
    if kind in ('buckle', 'dual'):
        if kind == 'buckle':
            points, faces = map(list, case.garment)
            del groups['Button'], groups['Patch']
            pairs.clear()
        first = len(points)
        points.extend([(110, 80, 57), (130, 80, 57), (130, 90, 57), (110, 90, 57)])
        faces.extend([(first, first+1, first+2), (first, first+2, first+3)])
        groups.update(Buckle=list(range(first, first+4)), Strap=STRAP)
        pairs.append(BUCKLE)
        if kind == 'buckle':
            points = [(x, y-76, z) for x, y, z in points]
    if kind in ('dual', 'blocked'):
        first = len(points)
        # A nearby facing, or a sheet in the swept path of the button but
        # beyond the end of the sleeve itself.
        y = 142 if kind == 'dual' else 97
        x = 155 if kind == 'dual' else 173
        points.extend([(x, y, -10), (182, y, -10), (182, y, 10), (x, y, 10)])
        faces.extend([(first, first+1, first+2), (first, first+2, first+3)])
        groups['Lining'] = list(range(first, first+4))
    groups['Stationary'] = list(range(96, len(points)))
    return case.body, (points, faces), groups, pairs


@contextmanager
def fixture(kind):
    body_data, cloth_data, groups, pairs = garment(kind)
    with ExitStack() as cleanup:
        def make(name, data):
            obj = mesh_object(name, *data)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        body, cloth = make('Wrist', body_data), make('Sleeve', cloth_data)
        body.vertex_groups.new(name='Section').add(list(range(48, 72)), 1., 'REPLACE')
        for name, rows in groups.items():
            cloth.vertex_groups.new(name=name).add(rows, .5, 'REPLACE')
        bone = None
        if kind == 'rigged':
            bone = _bind(cloth)
            rig = cloth.modifiers['Skin'].object
            cleanup.callback(bpy.data.armatures.remove, rig.data)
            cleanup.callback(bpy.data.objects.remove, rig, do_unlink=True)
            rig.location = cloth.location
            cloth.vertex_groups['Sleeve'].add(list(range(len(cloth.data.vertices))), 1., 'REPLACE')
            bone.location.y = .012
        if kind == 'transformed':
            for obj in (body, cloth):
                obj.rotation_euler.x = .37
                obj.location = (.1, -.02, .15)
                obj.scale.x = .9
        _configure(body, cloth, 'CLASSIC')
        CTX.scene.efit_props.start_alignment = 'MANUAL'
        CTX.view_layer.update()
        cleanup.callback(_reset)
        try:
            yield body, cloth, groups, pairs, bone
        finally:
            if fit_session.has_live_preview():
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}


def _start():
    # Cancel and Remove Fit retire the previous starting alignment.
    CTX.scene.efit_props.start_alignment = 'MANUAL'
    assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
    report = opening_check.placement(CTX, 'CHECK', opening='Cuff', target='Section', station_mm=55, minimum_mm=75)
    assert report['status'] == 'PLACEMENT_FAILED', report


def _measure(source, result, rows, patch):
    # All pair distances, not only mesh edges. Independently check offset
    # from the patch centroid and signed orientation relative to its plane.
    def frame(mesh):
        a, b, c = mesh[patch]
        n = np.cross(b-a, c-a)
        return mesh[patch].mean(axis=0), n / np.linalg.norm(n)

    def distances(x):
        return np.linalg.norm(x[:, None] - x[None, :], axis=2)

    old, new = source[rows], result[rows]
    p, n = frame(source)
    q, m = frame(result)
    a, b = old-p, new-q
    return dict(travel_mm=float(np.linalg.norm(new-old, axis=1).max()),
                distortion_mm=float(np.abs(distances(new)-distances(old)).max()),
                offset_error_mm=float(np.abs(np.linalg.norm(a, axis=1) - np.linalg.norm(b, axis=1)).max()),
                normal_error_mm=float(np.abs(a @ n - b @ m).max()))


def _turn(cloth, pairs, *, protected):
    # The wrist runs along X. Rotate the entire cuff, two separate pieces
    # and the lining through the same angle; relative motion must be zero.
    ctx = bpy.context
    frame = ctx.scene.frame_current
    report = attachment_check.check(ctx, frames=[frame, frame + 2], subdivisions=1, attachments=() if protected else pairs)
    assert report['status'] in ('REVIEW', 'CLEAR') and set(report['worst']) == {'Button', 'Buckle'}, report
    assert all(max(r['tracking_error_mm'], r['shape_error_mm'], r['rotation_error_deg']) < .001 for r in report['samples']), report
    assert attachment_check.check(ctx, 'STATUS') == report
    return report


def _case(kind):
    with fixture(kind) as (body, cloth, groups, pairs, _):
        if kind == 'dual':
            frame = CTX.scene.frame_current
            cloth.rotation_euler.x = .3
            cloth.keyframe_insert('rotation_euler', index=0, frame=frame + 2)
            cloth.rotation_euler.x = 0
            cloth.keyframe_insert('rotation_euler', index=0, frame=frame)
            CTX.view_layer.update()
        initial, target = _snapshot(cloth), _snapshot(body)
        world = _world(cloth)[0]
        reach = 105 if kind == 'buckle' else 300
        data: dict = dict(case=kind, results={})
        if kind == 'buckle':
            # The tapered start leaves the proximal sleeve off-axis. Full
            # wrapping exceeds the fabric strain budget even with fixed hardware.
            _start()
            try:
                opening_move.position(CTX, 'REVIEW', reach_mm=reach, protect_wrap=True, fixed_group='Stationary')
            except ValueError as exc:
                assert 'stretch' in str(exc), exc
                data['full_wrap_refusal'] = str(exc)
            else:
                raise AssertionError('Full wrap strained the tapered sleeve.')
            assert _snapshot(cloth) == initial and not opening_move.current(CTX)
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            CTX.scene.efit_props.fit_amount = .5
        for mode in ('classic', 'fixed', 'attached'):
            _start()
            data['fit_amount'] = CTX.scene.efit_props.fit_amount
            assert data['fit_amount'] == (.5 if kind == 'buckle' else 1.)
            clock = perf_counter()
            review = opening_move.position(CTX, 'REVIEW', reach_mm=reach, protect_wrap=mode != 'classic',
                                           fixed_group='Stationary' if mode == 'fixed' else 'Lining' if mode == 'attached' and kind == 'dual' else '',
                                           attachments=pairs if mode == 'attached' else ())
            elapsed = (perf_counter()-clock) * 1000
            assert _snapshot(cloth) == initial and _snapshot(body) == target
            assert opening_move.position(CTX, 'USE', move_id=review['move_id'])['used']
            placed = _world(cloth)[0]
            CTX.scene.efit_props.show_start_position = False
            report = opening_check.placement(CTX, 'STATUS')
            assert report['sample'] == 'Preview' and report['status'] == 'VERIFIED', report
            result = _world(cloth)[0]
            values = {}
            for name, support in pairs:
                rows, patch = groups[name], groups[support]
                start = _measure(world, placed, rows, patch)
                wrap = _measure(placed, result, rows, patch)
                values[name] = dict(start=start, wrap=wrap)
                if mode == 'attached':
                    for step in (start, wrap):
                        assert max(step[k] for k in ('distortion_mm', 'offset_error_mm', 'normal_error_mm')) < .001, step
                    assert start['travel_mm'] > 1 and wrap['travel_mm'] > .1, values
                    if kind != 'buckle':
                        difference = placed[rows] - world[rows]
                        np.testing.assert_allclose(difference, np.broadcast_to(placed[72]-world[72], difference.shape), atol=.001, rtol=0)
                else:
                    np.testing.assert_array_equal(placed[rows], world[rows])
                    if mode == 'fixed':
                        np.testing.assert_array_equal(result[rows], world[rows])
            data['results'][mode] = dict(review_ms=elapsed, width_mm=report['measurements']['width_mm'], parts=values)
            if mode == 'attached':
                evidence = review['wrap']['attachments']
                assert report['wrap']['attachments'] == evidence and len(evidence) == len(pairs)
                data['attachments'] = evidence
                for item in evidence:
                    measured = values[item['accessory']]
                    for stage, key in (('start', 'start'), ('protected', 'wrap')):
                        assert abs(item[stage]['displacement_mm'] - measured[key]['travel_mm']) < .001
                    assert item['classic']['tracking_error_mm'] > 1, item
                if kind == 'buckle':
                    assert evidence[0]['start']['rotation_deg'] > 1, evidence
                    assert abs((placed[97]-placed[96])[1]) > .2, placed[96:]
                if kind == 'dual':
                    np.testing.assert_array_equal(result[groups['Lining']], world[groups['Lining']])
                    assert abs(values['Button']['wrap']['travel_mm'] - values['Buckle']['wrap']['travel_mm']) > .1
                assert _structure(cloth) == initial[1] and _snapshot(body) == target
                fitted = _snapshot(cloth)
                if kind == 'dual':
                    data['motion'] = _turn(cloth, pairs, protected=True)
                assert bpy.ops.efit.preview_apply() == {'FINISHED'} and _snapshot(cloth) == fitted
                if kind == 'dual':
                    assert attachment_check.check(CTX, 'STATUS')['status'] == 'STALE'
                    assert _turn(cloth, pairs, protected=False) == data['motion']
                assert bpy.ops.efit.remove() == {'FINISHED'}
                if kind == 'dual':
                    assert attachment_check.check(CTX, 'STATUS')['status'] == 'STALE'
                    attachment_check.clear()
            else:
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            assert _snapshot(cloth) == initial and _snapshot(body) == target
        data['restored'] = True
        return data


def check_attachments():
    for kind, expected in (('damaged', 'fan'), ('embedded', 'body'), ('blocked', 'layer')):
        with fixture(kind) as (_, cloth, _, pairs, _):
            original = _snapshot(cloth)
            _start()
            try:
                opening_move.position(CTX, 'REVIEW', protect_wrap=True, reach_mm=300, attachments=pairs, fixed_group='Lining' if kind == 'blocked' else '')
            except ValueError as exc:
                assert expected in str(exc), exc
            else:
                raise AssertionError(f'Accepted {kind} hardware')
            assert _snapshot(cloth) == original and not opening_move.current(CTX)
    with fixture('rigged') as (body, cloth, _, _, bone):
        assert bone is not None
        for name, rows in [('Partial', [96]), ('Line', [48, 49]), ('Split', PATCH+STRAP)]:
            cloth.vertex_groups.new(name=name).add(rows, 1., 'REPLACE')
        original, wrist = _snapshot(cloth), _snapshot(body)
        _start()
        for invalid in ([('Button', 'Line')], [('Button', 'Split')], [('Partial', 'Patch')], [BUTTON, BUTTON], [('Button', 'Button')]):
            try:
                opening_move.position(CTX, 'REVIEW', protect_wrap=True, reach_mm=300, attachments=invalid)
            except ValueError:
                assert _snapshot(cloth) == original and not opening_move.current(CTX)
            else:
                raise AssertionError(f'Invalid attachment accepted: {invalid}')
        p = CTX.scene.efit_props
        for action in ('stale', 'UNDO', 'RESET', 'pose'):
            opening_check.placement(CTX, 'REFRESH')
            assert bpy.ops.efit.position_opening(action='REVIEW', reach_mm=300, protect_wrap=True, attachment_count=1,
                                                attachments=[dict(name='Button', accessory='Button', support='Patch')]) == {'FINISHED'}
            move = opening_move.position(CTX, 'STATUS')
            assert move['wrap']['attachments'][0]['accessory'] == 'Button'
            if action == 'stale':
                # Append then remove so restoring the test edit also restores
                # the original order of every other weight in Blender.
                cloth.vertex_groups['Patch'].add([72], .5, 'REPLACE')
                changed = _snapshot(cloth)
                assert bpy.ops.efit.position_opening(action='USE', move_id=move['move_id']) == {'CANCELLED'}
                assert _snapshot(cloth) == changed
                cloth.vertex_groups['Patch'].remove([72])
            else:
                assert bpy.ops.efit.position_opening(action='USE', move_id=move['move_id']) == {'FINISHED'}
                p.show_start_position = False
                assert opening_check.placement(CTX, 'STATUS')['wrap'] == move['wrap']
                fitted = _snapshot(cloth)
                assert bpy.ops.efit.check_attachments(frames='1,3', subdivisions=1) == {'FINISHED'}
                check = attachment_check.check(CTX, 'STATUS')
                assert check['status'] in ('CLEAR', 'REVIEW') and check['worst']['Button']['support'] == 'Patch', check
                assert _snapshot(cloth) == fitted and _snapshot(body) == wrist
                assert opening_check.placement(CTX, 'STATUS')['wrap'] == move['wrap']
                if action == 'pose':
                    bone.location.y += .002
                    CTX.view_layer.update()
                    assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
                    bone.location.y = .012
                    CTX.view_layer.update()
                    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
                else:
                    p.show_start_position = True
                    assert touchup.edit(CTX, action)['undo_steps'] == 0
            assert _snapshot(cloth) == original and _snapshot(body) == wrist


def run():
    return [_case(kind) for kind in ('button', 'buckle', 'dual', 'rigged', 'transformed')]
