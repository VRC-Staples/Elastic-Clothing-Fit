"""Matched, generated sleeve controls. Keep panel density separate from moving extent."""

from time import perf_counter

import bpy
import numpy as np

from check_clearance import coordinates, mesh_object
from check_pose import _bind
from elastic_fit import opening_check, opening_move, touchup
from elastic_fit.clearance import geometry_digest
from pilot_openings import _angles, _configure, _tube, _world
from pilot_placement import _rows
from pilot_profile import profile


def sleeve(columns, bands, radius, shift, rigged):
    # A side panel with an armhole at x=-80. Its upper edge stays above the
    # shoulder as the hem extends down the torso. The sleeve shares its ring.
    angles = _angles(columns)
    panel = [(-80, shift, -130*t, 62+92*t, 62+170*t, 0) for t in np.linspace(1, 0, bands+1)]
    arm = [(x, shift, 0, r, r, 0) for x, r in ((-45, 58), (0, 55), (45, 52), (90, 49), (130, 47), (170, radius))]
    body = mesh_object('Wrist', *_tube([(x, 0, 0, r, r, 0) for x, r in ((-95, 48), (50, 40), (120, 34), (205, 34), (240, 41))],
                                       angles, axis=0, cap_bottom=True, cap_top=True))
    cloth = mesh_object('Sleeve', *_tube(panel+arm, angles, axis=0))
    if rigged:
        bone = _bind(cloth)
        cloth.modifiers[0].object.location = (0, 0, 0)
        cloth.vertex_groups['Sleeve'].add(list(range(len(cloth.data.vertices))), 1., 'REPLACE')
        bone.location.y = .001
    _configure(body, cloth, 'CLASSIC')
    bpy.context.scene.efit_props.start_alignment = 'MANUAL'
    bpy.context.view_layer.update()
    return body, cloth


def _case(name, columns, bands, radius, shift, reach, rigged=False):
    ctx = bpy.context
    body, cloth = sleeve(columns, bands, radius, shift, rigged)
    before, wrist = coordinates(cloth), coordinates(body)
    assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
    world = _world(cloth)[0]
    fixed = columns * (bands + 2)
    request: dict = dict(opening=f'rows:{len(world)-1}', target=_rows(columns*2, columns), station_mm=55)
    source = geometry_digest(world, wrist)

    def cycle():
        t = perf_counter()
        check = opening_check.placement(ctx, 'CHECK', **request)
        a = perf_counter()
        assert check['status'] == 'PLACEMENT_FAILED', check
        trial = opening_move.position(ctx, 'REVIEW', reach_mm=reach)
        b = perf_counter()
        np.testing.assert_array_equal(coordinates(cloth), before)
        c = perf_counter()
        receipt = opening_move.position(ctx, 'USE', move_id=trial['move_id'])
        d = perf_counter()
        assert receipt['placement']['status'] == 'VERIFIED' and receipt['undo_steps'] == 1
        actual = _world(cloth)[0]
        np.testing.assert_array_equal(actual[:fixed], world[:fixed])
        np.testing.assert_allclose(actual[-columns:].mean(axis=0), [170, 0, 0], atol=.001)
        np.testing.assert_allclose(actual[-columns:] - world[-columns:], np.tile((0, -shift-int(rigged), 0), (columns, 1)), atol=.001)
        return dict(check_ms=(a-t)*1000, review_ms=(b-a)*1000, use_ms=(d-c)*1000), dict(
            moved=trial['moved'], max_edge_change=trial['max_edge_change'], placed=geometry_digest(actual),
            width_mm=receipt['placement']['measurements']['width_mm'], stationary_checked=fixed)

    times, samples = [], []
    for _ in range(3):
        elapsed, sample = cycle()
        times.append(elapsed)
        samples.append(sample)
        assert touchup.edit(ctx, 'UNDO')['undo_steps'] == 0
        np.testing.assert_array_equal(coordinates(cloth), before)
    (_, confirmed), stages = profile(cycle)
    assert all(confirmed == sample for sample in samples)
    ctx.scene.efit_props.show_start_position = False
    wrapped = opening_check.placement(ctx, 'STATUS')
    assert wrapped['sample'] == 'Preview' and wrapped['status'] == 'VERIFIED', wrapped
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)
    np.testing.assert_array_equal(coordinates(body), wrist)
    opening_check.clear()
    return dict(case=name, vertices=len(before), faces=len(cloth.data.polygons), source=source, reach_mm=reach,
                times=times, stages=stages, wrapped_mm=wrapped['measurements']['width_mm'], restored=True, **confirmed)


def run():
    return [_case('fitted', 16, 4, 37, 5, 90), _case('loose', 16, 4, 46, 14, 190),
            _case('rigged', 16, 4, 37, 5, 90, True), _case('dense', 32, 640, 37, 5, 90)]
