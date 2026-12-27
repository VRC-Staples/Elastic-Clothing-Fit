"""Matched Classic wraps with and without held cuff rims and independent pieces."""

from contextlib import ExitStack

import bpy
import numpy as np

from check_clearance import coordinates, mesh_object
from elastic_fit import fit_session, opening_check, opening_move
from pilot_hardware import CUFF, _garment as _button, _snapshot, _structure
from pilot_layers import _body as _layer_body, _garment as _layer, _reset
from pilot_openings import _configure, _cuff, _world
from pilot_placement import _rows


CTX = bpy.context
REACH_MM = 300
READBACK_MM = .001  # Allow separate float32 mesh write/readback for report comparisons.


def _max_shift(points, reference):
    return float(np.linalg.norm(points - reference, axis=1).max())


def _check(target, minimum):
    report = opening_check.placement(CTX, 'CHECK', opening=_rows(CUFF.start, 24), target=_rows(target, 24),
                                       station_mm=55, minimum_mm=minimum)
    assert report['sample'] == 'Starting position' and report['status'] == 'PLACEMENT_FAILED', report
    return report


def _show_fit(settings, cloth):
    settings.show_start_position = False
    report = opening_check.placement(CTX, 'STATUS')
    assert report['sample'] == 'Preview', report
    return report, _world(cloth)[0]


def _matches_placement(summary, report):
    assert summary['status'] == report['status'], (summary, report)
    assert abs(summary['width_mm'] - report['measurements']['width_mm']) < READBACK_MM, (summary, report)


def _case(name, kind):
    case = _cuff(34, True)
    body_geometry, garment, target, shift = case.body, case.garment, 48, 86
    minimum = case.acceptance['cuff.min_width_mm'][0]
    fixed_group, fixed_rows, outside_mm = '', [], 0.
    if kind == 'button':
        garment, fixed_rows = _button(case, 'button')
        fixed_group = 'Button'
    elif kind == 'lining':
        points, faces, _ = _layer(case, 'clear')
        body_geometry, garment, target, shift = _layer_body(case), (points, faces), 24, 10
        fixed_group, fixed_rows, outside_mm = 'Lining', range(CUFF.stop, len(points)), 1.
    else:
        minimum = 80.

    with ExitStack() as cleanup:
        def mesh(label, data):
            obj = mesh_object(label, *data)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        body, cloth = mesh('Wrist', body_geometry), mesh(name, garment)
        cleanup.callback(_reset)
        if kind == 'lining':
            # Reuse the clear-layer pilot's origin as well as its geometry.
            body.location.z = cloth.location.z = .025
        pattern = cloth.vertex_groups.new(name='Pattern weights')
        pattern.add(list(range(CUFF.stop)), .75, 'REPLACE')
        fixed_rows = list(fixed_rows)
        if fixed_group:
            cloth.vertex_groups.new(name=fixed_group).add(fixed_rows, .25, 'REPLACE')
        CTX.view_layer.update()
        _configure(body, cloth, 'CLASSIC')
        settings = CTX.scene.efit_props
        original, wrist = _snapshot(cloth), _snapshot(body)
        start = _world(cloth)[0]

        def restored():
            assert not fit_session.has_live_preview()
            assert _snapshot(cloth) == original and _snapshot(body) == wrist

        def start_preview():
            settings.start_alignment = 'MANUAL'
            assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
            assert _snapshot(cloth) == original and _snapshot(body) == wrist
            return _check(target, minimum)

        def review_use(before, **options):
            trial = opening_move.position(CTX, 'REVIEW', reach_mm=REACH_MM, **options)
            assert _snapshot(cloth) == original and _snapshot(body) == wrist
            assert settings.show_start_position and opening_check.placement(CTX, 'STATUS') == before
            assert trial['after']['status'] == 'VERIFIED' and trial['moved'] == CUFF.stop, trial
            used = opening_move.position(CTX, 'USE', move_id=trial['move_id'])
            assert used['used'] and used['move_id'] == trial['move_id'] and used['undo_steps'] == 1, used
            placed = used['placement']
            assert settings.show_start_position and placed['sample'] == 'Starting position', placed
            assert placed['status'] == 'VERIFIED', placed
            actual = _world(cloth)[0]
            np.testing.assert_allclose(actual[:CUFF.stop] - start[:CUFF.stop],
                                       np.tile((0, -shift, 0), (CUFF.stop, 1)), rtol=0, atol=READBACK_MM)
            np.testing.assert_array_equal(actual[CUFF.stop:], start[CUFF.stop:])
            return trial, placed, actual

        start_preview()
        original_report, original_fit = _show_fit(settings, cloth)
        settings.show_start_position = True
        _, classic_placed, placed_points = review_use(_check(target, minimum))
        classic_report, classic_fit = _show_fit(settings, cloth)
        classic_rim_mm = _max_shift(classic_fit[CUFF], placed_points[CUFF])
        assert classic_rim_mm > .1, classic_rim_mm
        classic_fixed_mm = None
        if fixed_rows:
            classic_fixed_mm = _max_shift(classic_fit[fixed_rows], placed_points[fixed_rows])
            assert classic_fixed_mm > (90. if kind == 'button' else outside_mm), classic_fixed_mm
        else:
            assert classic_report['status'] == 'SHAPE_FAILED' and 'too_narrow' in classic_report['issues'], classic_report
            assert classic_report['measurements']['width_mm'] < minimum < classic_placed['measurements']['width_mm']
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        restored()

        def protected(recovery):
            trial, _, placed = review_use(start_preview(), protect_wrap=True, fixed_group=fixed_group, outside_mm=outside_mm)
            wrap = trial['wrap']
            assert wrap['rim_count'] == CUFF.stop - CUFF.start and wrap['fixed_count'] == len(fixed_rows), wrap
            assert wrap['fixed_group'] == fixed_group and wrap['outside_mm'] == outside_mm, wrap
            _matches_placement(wrap['original'], original_report)
            _matches_placement(wrap['classic'], classic_report)
            if fixed_rows:
                original_fixed_mm = _max_shift(original_fit[fixed_rows], start[fixed_rows])
                for stage, measured in (('original', original_fixed_mm), ('classic', classic_fixed_mm), ('protected', 0.)):
                    assert abs(wrap[stage]['fixed_max_mm'] - measured) < READBACK_MM, wrap
                    # All rows outside the starting move are in this independent piece.
                    assert abs(wrap[stage]['outside_max_mm'] - measured) < READBACK_MM, wrap
            np.testing.assert_array_equal(placed, placed_points)
            held = [*range(CUFF.start, CUFF.stop), *fixed_rows]
            local_held = coordinates(cloth)[held]
            protected_report, protected_fit = _show_fit(settings, cloth)
            assert protected_report['status'] == 'VERIFIED' and protected_report['wrap'] == wrap, protected_report
            _matches_placement(wrap['protected'], protected_report)
            np.testing.assert_array_equal(protected_fit[held], placed[held])
            np.testing.assert_array_equal(coordinates(cloth)[held], local_held)
            inner_shift = _max_shift(protected_fit[:CUFF.start], placed[:CUFF.start])
            assert inner_shift > .1, 'Show Fit must wrap the unheld sleeve, not just retain the starting move.'
            assert _structure(cloth) == original[1] and _snapshot(body) == wrist
            if recovery == 'cancel':
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            else:
                fitted = _snapshot(cloth)
                assert bpy.ops.efit.preview_apply() == {'FINISHED'}
                assert not fit_session.has_live_preview() and _snapshot(cloth) == fitted and _snapshot(body) == wrist
                assert bpy.ops.efit.remove() == {'FINISHED'}
            restored()
            return wrap, inner_shift

        # Run both terminal routes against an actual protected Show Fit.
        protected('cancel')
        wrap, inner_shift = protected('apply_remove')
        return dict(case=name, wrap=wrap, restored=True, recovery=['cancel', 'apply_remove'],
                    classic_rim_shift_mm=classic_rim_mm, classic_fixed_shift_mm=classic_fixed_mm,
                    protected_inner_shift_mm=inner_shift, moved_start_width_mm=classic_placed['measurements']['width_mm'])


def run() -> list[dict]:
    if fit_session.has_live_preview():
        raise RuntimeError('Protected Wrap controls require no live Preview.')
    window = CTX.window
    original = window.scene
    scene = bpy.data.scenes.new('ECF Pilot Protected Wrap')
    window.scene = scene
    try:
        return [_case(name, kind) for name, kind in (
            ('Protected independent button', 'button'),
            ('Protected clear lining', 'lining'),
            ('Protected cuff rim at 80 mm minimum', 'rim'),
        )]
    finally:
        window.scene = original
        bpy.data.scenes.remove(scene)
