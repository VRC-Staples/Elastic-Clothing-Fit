"""Generated placement controls: same starting cuff with and without an approved move."""

from time import perf_counter

import bpy
import numpy as np

from check_clearance import coordinates, mesh_object
from check_pose import _bind
from elastic_fit import fit_session, opening_check, opening_move
from pilot_openings import _configure, _cuff, _shape, _world
from pilot_placement import _rows


CTX = bpy.context


def _case(radius, mode):
    case = _cuff(radius, True)
    body = mesh_object('Wrist', *case.body)
    points, faces = case.garment
    shift, reach = 86, 300
    if mode == 'taper':
        shift, reach = 10, 105
        points = [(x, y-76, z) for x, y, z in points]
    if mode in ('separate', 'barrier'):
        # The same stationary triangle away from the sleeve, or inside its
        # final bore. In the second case both endpoints clear the triangle.
        y = 200 if mode == 'separate' else 0
        points = [*points, (135, y, -4), (157, y, -4), (150, y, 4)]
        faces = [*faces, (96, 97, 98)]
    cloth = mesh_object('Sleeve', points, faces)
    if mode == 'rigged':
        bone = _bind(cloth)
        cloth.modifiers[0].object.location = (0, 0, 0)
        cloth.vertex_groups['Sleeve'].add(list(range(96)), 1., 'REPLACE')
        bone.location.y = .012
        shift += 12
    _configure(body, cloth, 'CLASSIC')
    p = CTX.scene.efit_props
    p.start_alignment = 'MANUAL'
    CTX.view_layer.update()
    original, wrist = coordinates(cloth), coordinates(body)
    assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
    start = _world(cloth)[0]
    before = opening_check.placement(CTX, 'CHECK', opening='rows:72', target=_rows(48, 24), station_mm=55,
                                     minimum_mm=case.acceptance['cuff.min_width_mm'][0])
    assert before['status'] == 'PLACEMENT_FAILED', before
    row: dict = dict(case=case.name, mode=mode, before=before, reach_mm=reach)
    if mode != 'baseline':
        clock = perf_counter()
        try:
            trial = opening_move.position(CTX, 'REVIEW', reach_mm=reach)
        except ValueError as exc:
            assert mode == 'barrier' and 'layer' in str(exc), str(exc)
            row['refusal'] = str(exc)
            live = fit_session.current(CTX)
            assert live and not live[1].placement_history
        else:
            assert mode != 'barrier', 'The sleeve passed through the stationary panel.'
            row['review_ms'] = (perf_counter() - clock) * 1000
            np.testing.assert_array_equal(_world(cloth)[0], start)
            clock = perf_counter()
            used = opening_move.position(CTX, 'USE', move_id=trial['move_id'])
            row.update(use_ms=(perf_counter() - clock) * 1000, moved=trial['moved'], placed=used['placement'],
                       delta_mm=trial['delta_mm'], max_edge_change=trial['max_edge_change'])
            actual = _world(cloth)[0]
            np.testing.assert_allclose(actual[72:96]-start[72:96], np.tile((0, -shift, 0), (24, 1)), rtol=0, atol=.001)
            if mode == 'separate':
                np.testing.assert_array_equal(actual[96:], start[96:])
            if mode == 'taper':
                np.testing.assert_array_equal(actual[:24], start[:24])
                assert 0 < np.mean(start[24:48, 1] - actual[24:48, 1]) < shift
            assert used['placement']['status'] == 'VERIFIED'
    if mode != 'barrier':
        p.show_start_position = False
        report = opening_check.placement(CTX, 'STATUS')
        assert report['sample'] == 'Preview', report
        observed = _shape(case, _world(cloth)[0])
        row.update(wrapped=report, landmarks=observed)
        if mode == 'baseline':
            assert observed['cuff.landmarks_outside'] == 5 and report['status'] == 'SHAPE_FAILED', row
        else:
            assert report['status'] == 'VERIFIED', row
            assert all(lo <= observed[k] <= hi for k, (lo, hi) in case.acceptance.items()), row
    else:
        np.testing.assert_array_equal(coordinates(cloth), original)
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    np.testing.assert_array_equal(coordinates(body), wrist)
    opening_check.clear()
    row['restored'] = True
    return row


def run():
    return [_case(r, mode) for r in (27, 34) for mode in ('baseline', 'center')] + [
        _case(34, mode) for mode in ('separate', 'barrier', 'rigged', 'taper')]
