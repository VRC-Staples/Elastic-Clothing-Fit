"""Generated cuff placement controls for independent layers and declared stitching."""

from contextlib import ExitStack

import bpy
import numpy as np

from check_clearance import coordinates, mesh_object
from elastic_fit import fit_session, opening_check, opening_move
from pilot_openings import _bridge, _cap, _configure, _cuff, _faces, _world
from pilot_placement import _rows


CTX = bpy.context
_COLUMNS = 24
_RIM = slice(72, 96)
_SHIFT_MM = 10
_DELTA = (0, -_SHIFT_MM, 0)
_SPLIT = range(48, 72)
_SEAM = 'Paired sleeve seam'


def _body(case):
    # Keep the x=50, 120 and 205 rings. Cap the shortened wrist so the
    # target body still has an oriented surface with only 140 triangles.
    points = case.body[0][24:96]
    faces = []
    _bridge(faces, range(24), range(24, 48))
    _bridge(faces, range(24, 48), range(48, 72))
    _cap(faces, range(23, -1, -1))
    _cap(faces, range(48, 72))
    return points, faces


def _garment(case, mode):
    cuff, panels = case.garment
    points = [(x, y - (86 - _SHIFT_MM), z) for x, y, z in cuff]
    if mode == 'seam':
        # Split on the interior x=140 ring, not on the artist's cuff rim.
        # The two copies become boundaries of the two sleeve sections.
        points.extend(points[i] for i in _SPLIT)
        faces = [tuple(i + 48 if i in _SPLIT and min(face) < 48 else i for i in face) for face in panels]
        return points, faces, list(_SPLIT)

    # An independently cut curved lining/facing on the +Y side. Copy the
    # triangulation over the same XZ footprint. Pitch the tunneling lining
    # so the halfway sleeve intersects it transversely, not just coplanarly.
    source = [r * _COLUMNS + c % _COLUMNS for r in (1, 2) for c in range(-2, 3)]
    offsets = {'clear': (12, 14), 'tunnel': (-4, -6), 'facing': (0, 0)}[mode]
    rows = {i: len(points) + j for j, i in enumerate(source)}
    for i in source:
        x, y, z = points[i]
        points.append((x, y + offsets[i // _COLUMNS - 1], z))
    faces = panels + [tuple(rows[i] for i in face) for face in panels if all(i in rows for i in face)]
    return points, faces, source


def _weights(obj):
    return (tuple(g.name for g in obj.vertex_groups),
            tuple(tuple((g.group, g.weight) for g in v.groups) for v in obj.data.vertices))


def _state(obj):
    return coordinates(obj).tobytes(), _faces(obj), _weights(obj)


def _gap(points, source, end):
    outer = points[source]
    layer = points[96:]
    np.testing.assert_array_equal(outer[:, (0, 2)], layer[:, (0, 2)])
    assert layer[:, 1].min() > _SHIFT_MM  # No contact with the sleeve's back side.
    # Over matched projected triangles, signed Y gap varies linearly. Vertex
    # extrema bound the whole patch, not just sampled distances at the rim.
    gap = layer[:, 1] - outer[:, 1] + end * _SHIFT_MM
    return [float(gap.min()), float(gap.max())]


def _evidence(start, source, mode):
    if mode == 'seam':
        other = start[96:]
        np.testing.assert_array_equal(start[source], other)
        # An indexed-only move would shift just the rim-side seam boundary.
        split = np.linalg.norm(other - (start[source] + _DELTA), axis=1)
        return dict(seam_pairs=len(source), start_seam_gap_mm=0., unlinked_end_seam_gap_mm=float(split.max()))
    before, after = _gap(start, source, 0), _gap(start, source, 1)
    result = dict(start_layer_gap_mm=before, proposed_end_layer_gap_mm=after)
    if mode == 'clear':
        assert before[0] > 11 and after[0] > 21, (before, after)
    elif mode == 'tunnel':
        middle = _gap(start, source, .5)
        assert before[1] < -3 and after[0] > 3, (before, after)
        assert middle[0] < -.9 and middle[1] > .9, middle
        result['proposed_mid_layer_gap_mm'] = middle
    else:
        assert before == [0., 0.] and after[0] == _SHIFT_MM, (before, after)
    return result


def _reset():
    try:
        if fit_session.has_live_preview():
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert bpy.ops.efit.reset_defaults() == {'FINISHED'}
    finally:
        opening_check.clear()


def _case(name, mode):
    case = _cuff(34, True)
    points, faces, source = _garment(case, mode)
    with ExitStack() as cleanup:
        def mesh(label, geometry):
            obj = mesh_object(label, *geometry)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        body = mesh('Layer control wrist', _body(case))
        cloth = mesh('Layer control sleeve', (points, faces))
        cleanup.callback(_reset)
        # A shared nonzero Z origin keeps exact projected XZ matching after
        # the center calculation and Blender's float32 write, even at sin(0).
        body.location.z = cloth.location.z = .025
        CTX.view_layer.update()
        _configure(body, cloth, 'CLASSIC')
        settings = CTX.scene.efit_props
        settings.start_alignment = 'MANUAL'
        weights = cloth.vertex_groups.new(name='Pattern weights')
        weights.add(list(range(96)), .75, 'REPLACE')
        weights.add(list(range(96, len(points))), .25, 'REPLACE')
        if mode == 'seam':
            group = cloth.vertex_groups.new(name=_SEAM)
            group.add(source + list(range(96, 120)), 1., 'REPLACE')
            settings.seam_group = group.name
        else:
            assert not settings.seam_group

        original, wrist = _state(cloth), _state(body)
        assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
        start, topology = _world(cloth)
        local = coordinates(cloth)
        start_state = _state(cloth)
        before = opening_check.placement(CTX, 'CHECK', opening=_rows(_RIM.start, _COLUMNS),
                                         target=_rows(24, _COLUMNS), station_mm=55,
                                         minimum_mm=case.acceptance['cuff.min_width_mm'][0])
        assert before['sample'] == 'Starting position' and before['status'] == 'PLACEMENT_FAILED', before
        assert before['issues'] == ['crossing'], before
        row: dict = dict(case=name, before=before, **_evidence(start, source, mode))
        _, preview = fit_session.require_touchup(CTX)
        trial = None
        try:
            trial = opening_move.position(CTX, 'REVIEW', reach_mm=300)
        except ValueError as error:
            refusal = 'Protected or linked fabric' if mode == 'seam' else 'A layer blocks this move'
            assert mode != 'clear' and refusal in str(error), str(error)
            assert opening_move.position(CTX, 'STATUS') == dict(active=False)
            row.update(outcome='refused', reason=str(error))
        else:
            assert mode == 'clear', (name, trial)
        # Neither Review nor a refusal may publish even a partial move.
        assert _state(cloth) == start_state and _state(body) == wrist
        np.testing.assert_array_equal(_world(cloth)[0], start)
        assert preview.moved_start is None and not preview.placement_history

        if trial is not None:
            used = opening_move.position(CTX, 'USE', move_id=trial['move_id'])
            assert used['used'] and used['move_id'] == trial['move_id'] and used['undo_steps'] == 1, used
            placed = used['placement']
            assert placed['sample'] == 'Starting position' and placed['status'] == 'VERIFIED', placed
            actual, actual_topology = _world(cloth)
            assert actual_topology == topology and _state(body) == wrist and _weights(cloth) == original[2]
            np.testing.assert_array_equal(actual[96:], start[96:])
            np.testing.assert_array_equal(coordinates(cloth)[96:], local[96:])
            np.testing.assert_allclose(actual[:96] - start[:96], np.tile(_DELTA, (96, 1)), rtol=0, atol=.001)
            assert trial['moved'] == 96 and trial['max_edge_change'] < .001, trial
            end_gap = _gap(actual, source, 0)
            assert end_gap[0] > 21, end_gap
            settings.show_start_position = False
            wrapped = opening_check.placement(CTX, 'STATUS')
            assert wrapped['sample'] == 'Preview' and not preview.error, wrapped
            assert _state(body) == wrist and _weights(cloth) == original[2]
            fitted = _world(cloth)[0]
            row['wrapped_lining_shift_mm'] = float(np.linalg.norm(fitted[96:] - actual[96:], axis=1).max())
            assert wrapped['outside_move']['vertices'] == 10
            assert abs(wrapped['outside_move']['max_mm'] - row['wrapped_lining_shift_mm']) < .001
            wrapped_rim = fitted[_RIM]
            wrap_move = float(np.linalg.norm(wrapped_rim - actual[_RIM], axis=1).max())
            assert wrap_move > .1  # Show Fit must actually reevaluate; its placement is a separate observation.
            row.update(outcome='verified', moved=trial['moved'], max_edge_change=trial['max_edge_change'],
                       placed=placed, end_layer_gap_mm=end_gap, wrapped=wrapped, wrap_rim_move_mm=wrap_move)

        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert not fit_session.has_live_preview() and _state(cloth) == original and _state(body) == wrist
        return dict(row, restored=True)


def run():
    return [_case(name, mode) for name, mode in (
        ('Cuff clears independent lining', 'clear'),
        ('Cuff tunnels through endpoint-clear lining', 'tunnel'),
        ('Cuff touches coincident independent facing', 'facing'),
        ('Cuff meets a declared split seam', 'seam'),
    )]
