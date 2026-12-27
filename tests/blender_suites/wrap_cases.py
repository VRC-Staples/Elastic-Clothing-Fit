"""Compare Classic Previews and alternative Strengths on generated geometry."""

from contextlib import ExitStack, contextmanager
import json
from math import hypot
from typing import Any

import bpy
import numpy as np

from check_clearance import MM, coordinates, mesh_object, square
from elastic_fit import fit_session, wrap_review, wrap_strengths
from opening_cases import _snapshot
from pilot_openings import _configure, _world


def _assets(body, cloth):
    return (
        tuple(bpy.data.objects), tuple(bpy.data.meshes),
        tuple((obj.data, tuple(obj.modifiers)) for obj in (body, cloth)),
        tuple(tuple(loop.uv) for loop in cloth.data.uv_layers['Cut'].data),
    )


def _report(ctx, body, cloth, *, operator=False) -> dict[str, Any]:
    def state():
        return _snapshot(ctx, body, cloth), _assets(body, cloth)

    before = state()
    live = fit_session.current(ctx)
    assert live is not None
    if operator:
        assert bpy.ops.efit.compare_wrap() == {'FINISHED'}
        assert state() == before, 'Compare Wrap operator changed the live mesh or scene'
    report: dict[str, Any] = wrap_review.compare(ctx)
    assert state() == before, 'Compare Wrap API changed the live mesh or scene'
    after = fit_session.current(ctx)
    assert after is not None and after[0] == cloth and after[1] is live[1], 'Compare Wrap replaced the Preview'
    assert isinstance(report, dict) and report['status'] in {'REVIEW', 'INCOMPLETE', 'NO_REGRESSION'}, report
    assert all(isinstance(report[key], list) for key in ('reasons', 'incomplete', 'openings')), report
    for key in ('original', 'preview'):
        sample = report[key]
        assert isinstance(sample, dict), sample
        for metric in ('below_gap', 'contacts'):
            assert sample[metric] is None or type(sample[metric]) is int, sample
    assert type(report['crossings']['new_pairs']) is int and report['crossings']['new_pairs'] == 0, report
    edge = report['deformation']['edge_max_pct']
    assert edge is None or type(edge) is float, report
    json.dumps(report, allow_nan=False)
    return report


def _reject_without_preview(ctx):
    try:
        wrap_review.compare(ctx)
    except ValueError:
        pass
    else:
        raise AssertionError('Compare Wrap accepted a scene without a live Preview')


def _check_compression(ctx, body, cloth, panel):
    # The top is the nearest face for all three rows. Only Z changes as the
    # panel wraps, so the 8 mm edge with a 32 mm rise loses the largest fraction
    # of its length. Cloth's unapplied Y scale makes the local ratio different.
    origin = np.array(body.location) / MM
    p = ctx.scene.efit_props
    original_slant = hypot(8, 32)
    original_width = 12 * original_slant / hypot(12, original_slant)
    for amount in (1.0, 0.25, 0.0):
        p.fit_amount = amount
        z = (1 - amount) * panel[:, 2] + amount * 5
        expected = panel.copy()
        expected[:, 2] = z
        np.testing.assert_allclose(_world(cloth)[0] - origin, expected, atol=.01, rtol=0)
        report = _report(ctx, body, cloth, operator=amount == 1.0)
        for key in ('original', 'preview'):
            assert report[key]['contacts'] == report[key]['below_gap'] == 0, report
        slant = hypot(8, (1 - amount) * 32)
        compression = 100 * (1 - slant / original_slant)
        edge = report['deformation']['edge_max_pct']
        assert edge is not None, report
        np.testing.assert_allclose(edge, compression, atol=.1, rtol=0)
        # For a triangle, the smallest width is the altitude to its longest edge.
        rim, = report['openings']
        np.testing.assert_allclose([rim['original_mm'], rim['preview_mm']],
                                   [original_width, 12 * slant / hypot(12, slant)], atol=.01, rtol=0)
        if amount == 1.0:
            assert report['status'] == 'REVIEW' and report['reasons'], report
        elif amount == 0.0:
            assert report['status'] == 'NO_REGRESSION', report


@contextmanager
def _wrap_scene(name):
    ctx = bpy.context
    window = ctx.window
    with ExitStack() as cleanup:
        scene = bpy.data.scenes.new(name)
        cleanup.callback(bpy.data.scenes.remove, scene)
        cleanup.callback(setattr, window, 'scene', window.scene)
        window.scene = scene
        scene.unit_settings.scale_length = 1

        def create_mesh(name, points, faces):
            obj = mesh_object(name, points, faces)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        try:
            yield ctx, create_mesh
        finally:
            if bpy.ops.efit.preview_cancel.poll():
                bpy.ops.efit.preview_cancel()


def _wrap_box(create_mesh):
    sides = [(i, j, j + 4, i + 4) for i, j in ((0, 1), (1, 2), (2, 3), (3, 0))]
    box = create_mesh('Wrap box', square(0, 0, -80, 100) + square(0, 0, 0, 100),
                      sides + [(3, 2, 1, 0), (4, 5, 6, 7)])
    box.location = (.25, -.25, .125)
    return box


def _wrap_panel(ctx, create_mesh, name, body, panel, faces, offset):
    cloth = create_mesh(name, panel, faces)
    cloth.location, cloth.scale = (.28, -.23, .165), (1.25, .5, 1)
    ctx.view_layer.update()
    cloth.data.transform(cloth.matrix_world.inverted() @ body.matrix_world)
    cloth.data.uv_layers.new(name='Cut').data[1].uv = (.125, .75)
    cloth.select_set(True)
    ctx.view_layer.objects.active = cloth
    _configure(body, cloth, 'CLASSIC')
    p = ctx.scene.efit_props
    p.offset, p.minimum_clearance = offset * MM, 3 * MM
    origin = np.array(body.location) / MM
    np.testing.assert_allclose(_world(cloth)[0] - origin, panel, atol=.01, rtol=0)
    return cloth


def check_wrap():
    with _wrap_scene('ECF Compare Wrap') as (ctx, create_mesh):
        box = _wrap_box(create_mesh)
        plane = create_mesh('Open wrap body', square(0, 0, 0, 100), [(0, 1, 2, 3)])
        plane.location = box.location
        for name, body, heights, offset in (
            ('Raised panel', box, (4, 4, 36), 5),
            ('Buried panel', box, (-8, -8, -8), 1),
            ('Flat panel', plane, (4, 4, 4), 5),
        ):
            panel = np.array([(-6, 0, heights[0]), (6, 0, heights[1]), (-6, 8, heights[2])], dtype=float)
            cloth = _wrap_panel(ctx, create_mesh, name, body, panel, [(0, 1, 2)], offset)
            assets = _assets(body, cloth)
            body_before, cloth_before = coordinates(body).tobytes(), coordinates(cloth).tobytes()
            _reject_without_preview(ctx)
            assert bpy.ops.efit.fit() == {'FINISHED'}
            assert not cloth.modifiers, 'Fixture must use an unsmoothed Classic Preview'
            if name == 'Raised panel':
                _check_compression(ctx, body, cloth, panel)
                # Recover from a nonzero fit, not the identical zero-amount sample.
                ctx.scene.efit_props.fit_amount = .25
            else:
                origin = np.array(body.location) / MM
                np.testing.assert_allclose(_world(cloth)[0][:, 2] - origin[2], offset, atol=.01, rtol=0)
                report = _report(ctx, body, cloth)
                if body == plane:
                    assert report['status'] == 'INCOMPLETE' and report['incomplete'], report
                    for key in ('original', 'preview'):
                        assert report[key]['contacts'] is None and report[key]['below_gap'] is None, report
                else:
                    # This original triangle is wholly inside, with no
                    # intersection on the shell. The Preview only falls short of gap.
                    assert report['original']['contacts'] == 1 and report['preview']['contacts'] == 0, report
                    assert report['original']['below_gap'] == report['preview']['below_gap'] == 1, report
            assert coordinates(cloth).tobytes() != cloth_before
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            assert coordinates(cloth).tobytes() == cloth_before and coordinates(body).tobytes() == body_before
            assert _assets(body, cloth) == assets
            assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
            assert not fit_session.can_remove(cloth)
            _reject_without_preview(ctx)


def _reject_strengths(ctx, body, cloth):
    before = _snapshot(ctx, body, cloth), _assets(body, cloth)
    try:
        wrap_strengths.compare(ctx)
    except ValueError:
        pass
    else:
        raise AssertionError('Compare Strengths accepted clothing without a live Preview')
    assert (_snapshot(ctx, body, cloth), _assets(body, cloth)) == before
    if bpy.ops.efit.compare_strengths.poll():
        assert bpy.ops.efit.compare_strengths() == {'CANCELLED'}
        assert (_snapshot(ctx, body, cloth), _assets(body, cloth)) == before


def _same_findings(actual, expected, path):
    """Compare live and trial findings without requiring identical float rounding."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys(), (path, actual, expected)
        for key, value in expected.items():
            _same_findings(actual[key], value, f'{path}.{key}')
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), (path, actual, expected)
        for i, (a, b) in enumerate(zip(actual, expected)):
            _same_findings(a, b, f'{path}[{i}]')
    elif isinstance(expected, float):
        np.testing.assert_allclose(actual, expected, atol=1e-3, rtol=0, err_msg=path)
    else:
        assert actual == expected, (path, actual, expected)


def _strength_trials(ctx, body, cloth):
    p = ctx.scene.efit_props

    def state():
        ctx.view_layer.update()
        evaluated = cloth.evaluated_get(ctx.evaluated_depsgraph_get())
        return (
            _snapshot(ctx, body, cloth), _assets(body, cloth), coordinates(evaluated).tobytes(),
            (p.smooth_iterations, p.smooth_factor, p.laplacian_factor, p.laplacian_iterations),
            tuple((m.name, m.type, m.show_viewport, m.show_render, m.iterations, m.lambda_factor)
                  for m in cloth.modifiers),
        )

    live = fit_session.current(ctx)
    assert live is not None and live[0] == cloth
    before = state()
    assert bpy.ops.efit.compare_strengths() == {'FINISHED'}
    assert state() == before, 'Compare Strengths operator changed the live Preview'
    current = p.fit_amount
    report = wrap_strengths.compare(ctx)
    assert state() == before, 'Compare Strengths API changed the live Preview'
    after = fit_session.current(ctx)
    assert after is not None and after[0] == cloth and after[1] is live[1], 'Compare Strengths replaced the Preview'
    json.dumps(report, allow_nan=False)
    assert type(report['current_amount']) is float and report['current_amount'] == current, report
    _same_findings(report['current'], wrap_review.compare(ctx), 'current')

    menu = [amount for amount in (0., .25, .5, .75, 1.) if amount != current]
    trials = report['trials']
    assert isinstance(trials, list) and [trial['amount'] for trial in trials] == menu, report
    assert report['recommendation'] in {'ORIGINAL', 'CURRENT', 'AMOUNT', 'WITHHELD'}, report
    if report['recommendation'] == 'AMOUNT':
        assert type(report['amount']) is float and report['amount'] in menu, report
    else:
        assert report['amount'] is None, report
    assert isinstance(report['reason'], str) and report['reason'], report

    for trial in trials:
        assert isinstance(trial['error'], str), trial
        assert trial['status'] in {'CLEAR', 'REVIEW', 'INCOMPLETE'}, trial
        p.fit_amount = trial['amount']
        expected = wrap_review.compare(ctx)
        _same_findings(trial['comparison'], expected, f"Fit Amount {trial['amount']:g}")
        if trial['status'] == 'CLEAR':
            sample = expected['preview']
            assert isinstance(sample, dict) and expected['status'] == 'NO_REGRESSION' and sample['below_gap'] == 0, trial
        if trial['amount'] == 0 and not cloth.modifiers:
            # Zero on the unsmoothed panel restores its known clear, 4 mm minimum original gap.
            assert trial['status'] == 'CLEAR', trial
    p.fit_amount = current
    assert state() == before, 'Dialling the menu and returning to the current amount changed the Preview'


def check_local_construction():
    from pilot_openings import _operator

    with _wrap_scene('ECF Local construction') as (ctx, create_mesh):
        body = _wrap_box(create_mesh)
        # A shallow central dent needs less than 5% of a spoke's length.
        # A global shrinkwrap or a component translation would move the rim.
        panel = square(0, 0, 8, 65) + [(0, 0, -1)]
        cloth = _wrap_panel(ctx, create_mesh, 'Dented panel', body, panel,
                            [(i, (i + 1) % 4, 4) for i in range(4)], 5)
        p = ctx.scene.efit_props
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        p.post_laplacian = True
        original = coordinates(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth)[:4], original[:4])
        height = _world(cloth)[0][4, 2] - body.location.z / MM
        assert 1 <= height < 1.01, height
        assert not cloth.modifiers
        report = _report(ctx, body, cloth)
        assert report['original']['contacts'] == 4 and report['preview']['below_gap'] == 0
        assert abs(report['openings'][0]['loss_pct']) < 1e-5
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)

        # The lower fabric would end 4 mm above its lining. Both endpoints
        # are layer-clear; only the swept test witnesses the intervening hit.
        panel = [(-10, -10, -2), (10, -10, -2), (0, 10, -2), (-15, -15, 4), (15, -15, 4), (0, 15, 4)]
        cloth = _wrap_panel(ctx, create_mesh, 'Lining', body, panel, [(0, 1, 2), (3, 4, 5)], 5)
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        cloth.vertex_groups.new(name='Lower').add([0, 1, 2], 1., 'REPLACE')
        p.clearance_group, p.region_clearance = 'Lower', 8 * MM
        before = coordinates(cloth)
        error = _operator(bpy.ops.efit.fit)
        assert error and 'layer separation' in error, error
        assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
        np.testing.assert_array_equal(coordinates(cloth), before)
        p.region_clearance = 2 * MM
        assert bpy.ops.efit.fit() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth)[3:], before[3:])
        cloth.vertex_groups['Lower'].remove([0])
        assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), before)


def check_strengths():
    with _wrap_scene('ECF Compare Strengths') as (ctx, create_mesh):
        body = _wrap_box(create_mesh)
        raised = [(-6, 0, 4), (6, 0, 4), (-6, 8, 36)]
        p = ctx.scene.efit_props
        for finish, amount in (('CANCEL', .5), ('APPLY', .625)):
            if finish == 'CANCEL':
                cloth = _wrap_panel(ctx, create_mesh, 'Strength panel', body, raised, [(0, 1, 2)], 5)
            else:
                # Same rim, with a lifted interior vertex so Laplacian smoothing changes the live mesh.
                cloth = _wrap_panel(ctx, create_mesh, 'Smoothed strength panel', body, raised + [(-2, 3, 28)],
                                    [(0, 1, 3), (1, 2, 3), (2, 0, 3)], 5)
                p.post_laplacian = True
                p.laplacian_factor = .5
            assets = _assets(body, cloth)
            body_before, cloth_before = coordinates(body).tobytes(), coordinates(cloth).tobytes()
            _reject_strengths(ctx, body, cloth)
            assert bpy.ops.efit.fit() == {'FINISHED'}
            p.fit_amount = amount
            assert coordinates(cloth).tobytes() != cloth_before
            ctx.view_layer.update()
            evaluated = coordinates(cloth.evaluated_get(ctx.evaluated_depsgraph_get()))
            if finish == 'APPLY':
                assert np.max(np.abs(evaluated - coordinates(cloth))) > 1e-6, 'Smoothing did not move the fixture'

            _strength_trials(ctx, body, cloth)
            if finish == 'APPLY':
                assert bpy.ops.efit.preview_apply() == {'FINISHED'}
                np.testing.assert_allclose(coordinates(cloth), evaluated, atol=1e-6, rtol=0)
                assert fit_session.can_remove(cloth) and not fit_session.needs_recovery(cloth)
                _reject_strengths(ctx, body, cloth)
                assert bpy.ops.efit.remove() == {'FINISHED'}
            else:
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            assert coordinates(cloth).tobytes() == cloth_before and coordinates(body).tobytes() == body_before
            assert _assets(body, cloth) == assets
            assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
            assert not fit_session.can_remove(cloth)
            _reject_strengths(ctx, body, cloth)
