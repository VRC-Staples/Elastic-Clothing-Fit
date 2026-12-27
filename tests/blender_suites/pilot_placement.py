"""Generated, offline opening controls. Reuse M1-I readback, never its decisions in production."""

from pathlib import Path
from time import perf_counter_ns
import tracemalloc

import bpy
import numpy as np
from check_clearance import coordinates, mesh_object, square
from correction_transactions import choose, setup
from elastic_fit import candidate_apply, candidate_review, fit_session, inspection, opening_check, touchup
from elastic_fit.clearance import triangles
from elastic_fit.opening_loops import ordered_loop
from elastic_fit.opening_metrics import measure
from pilot_motion import _fixture
from pilot_openings import _angles, _boot, _configure, _cuff, _operator, _shape, _skirt, _tube, _world


CTX = bpy.context


def _rows(first, count):
    return 'rows:' + ','.join(map(str, range(first, first + count)))


def _check(**kwargs):
    return opening_check.placement(CTX, 'CHECK', **kwargs)


def _action(action):
    return opening_check.placement(CTX, action)


def _pair(case, workflow, amount):
    body = mesh_object('Station', *case.body)
    cloth = mesh_object('Pattern', *case.garment)
    _configure(body, cloth, workflow)
    CTX.scene.efit_props.fit_amount = amount
    if case.family == 'cuff':
        # The 120..205 band has constant radius. Our target ring is 50 mm
        # proximal to the independent x=170 landmark, not a coincident station.
        request = dict(opening='rows:72', target=_rows(48, 24), station_mm=55, minimum_mm=case.acceptance['cuff.min_width_mm'][0])
    elif case.family == 'boot':
        request = dict(opening='rows:160', target=_rows(192, 32), station_mm=7)
    else:
        # The pelvis plane is only a projection frame for the hem. This does
        # not assert passage of two separate legs at the knee.
        request = dict(opening='rows:0', target=_rows(48, 24), minimum_mm=328)
    original = coordinates(cloth)
    body_start = coordinates(body)
    before = _check(**request)
    output: dict = dict(case=case.name, solver=workflow, amount=amount, before=before, source=_shape(case, _world(cloth)[0]))
    assert before['status'] == ('PLACEMENT_FAILED' if 'beside' in case.name else 'VERIFIED'), output
    error = _operator(bpy.ops.efit.fit)
    if error:
        assert workflow == 'CONSTRAINED' and case.family == 'skirt' and not fit_session.has_live_preview(), error
        output['refused'] = error
    else:
        state = _action('REFRESH')
        output.update(after=state, landmarks=_shape(case, _world(cloth)[0]))
        assert state['status'] not in ('NONE', 'STALE', 'UNSUPPORTED'), output
        if case.family == 'cuff':
            beside = 'beside' in case.name
            assert output['landmarks']['cuff.landmarks_outside'] == (5 if beside else 0), output
            assert state['status'] == ('SHAPE_FAILED' if beside else 'VERIFIED'), output
            assert state['measurements']['contains'] is (not beside), output
        if case.family == 'skirt' and amount == 1:
            assert state['status'] == 'SHAPE_FAILED', output
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    np.testing.assert_array_equal(coordinates(body), body_start)
    _action('CLEAR')
    output['restored'] = True
    return output


def _motion():
    # The triangle sits at y=1 with 15.6 mm half-width there. A centered
    # 4 mm square fits; after +125 mm of bone motion it cannot overlap.
    with _fixture(((-.002, .998, -.1), (.002, 1.002, 0.)), 'correct') as (settings, cloth, body, skin, bone, control):
        original = coordinates(cloth)
        before = _check(opening='rows:0', target=_rows(4, 4), station_mm=40)
        assert before['status'] == 'VERIFIED', before
        bone.location.x = .125
        CTX.view_layer.update()
        assert _action('STATUS')['status'] == 'STALE'
        assert bpy.ops.efit.check_pose() == {'FINISHED'}
        after = _action('STATUS')
        assert after['status'] == 'PLACEMENT_FAILED' and 124 < after['measurements']['transverse_mm'] < 126, after
        bone.location.x = 0
        CTX.view_layer.update()
        assert _action('REFRESH')['status'] == 'VERIFIED'
        skin.show_viewport = False
        cloth.modifiers.new('Row ambiguity', 'MIRROR')
        assert _action('REFRESH')['status'] == 'UNSUPPORTED'
        np.testing.assert_array_equal(coordinates(cloth), original)
        _action('CLEAR')
        return dict(case='bone translation', before=before, after=after)


def _profile(fn, repeats=5):
    times = []
    for _ in range(repeats):
        start = perf_counter_ns()
        fn()
        times.append((perf_counter_ns() - start) / 1e6)
    tracemalloc.start()
    try:
        fn()
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return dict(ms=times, retained=retained, peak=peak)


def _trial():
    # An admissible gap lift from 0.5 to >=5 mm must break a 2 mm axial
    # requirement even if it preserves projected shape and clears the box.
    body = mesh_object('Stop', square(0, 0, -20, 10) + square(0, 0, 0, 10),
                       [(3, 2, 1, 0), (4, 5, 6, 7)] + [(i, (i+1)%4, (i+1)%4+4, i+4) for i in range(4)])
    cloth = mesh_object('Lip', square(0, 0, .5, 20), [(0, 1, 2), (0, 2, 3)])
    original = coordinates(cloth)
    setup(CTX.scene.efit_props, body, cloth, gap=.005)
    before = _check(opening='rows:0', target=_rows(4, 4), station_mm=2)
    assert before['status'] == 'VERIFIED', before
    inspected = inspection.show(CTX)
    assert inspected['opening_areas'] == [(1, 1)] and inspected['placement']['status'] == 'VERIFIED', inspected
    request, row = choose((0, 1))
    active = candidate_review.current(CTX)
    assert active is not None
    summary: dict = candidate_review.review(CTX, 'STATUS')
    evidence = summary['placement']
    assert evidence['change'] == 'REGRESSED' and 'off_station' in evidence['introduced'], evidence
    assert not active.reason and evidence['candidate_id'] == request['candidate_id']

    def compare_again():
        _action('REFRESH')
        compared = opening_check.selected_trial(CTX, active)
        assert compared and compared['change'] == 'REGRESSED'

    timings = _profile(compare_again)
    cached = _profile(lambda: opening_check.review_result(CTX, active))
    np.testing.assert_array_equal(coordinates(cloth), original)
    receipt = candidate_apply.apply_correction(CTX, **request)
    assert receipt['applied'], receipt
    assert _action('STATUS')['status'] == 'STALE'
    after = _action('REFRESH')
    assert after['status'] == 'PLACEMENT_FAILED', after
    assert abs(after['measurements']['axial_mm'] - evidence['trial']['measurements']['axial_mm']) < .001
    touchup.edit(CTX, 'UNDO')
    assert _action('STATUS')['status'] == 'STALE'
    assert _action('REFRESH')['status'] == 'VERIFIED'
    # OUT follows the nearest box face, which may be vertical at a corner.
    # Demand an explicit out-of-plane move to exercise the nonplanar case.
    touchup.edit(CTX, 'MOVE', 0, radius=.001, delta=(0., 0., .0002))
    assert _action('STATUS')['status'] == 'STALE'
    np.testing.assert_allclose(coordinates(cloth)[:, 2] * 1000, [.7, .5, .5, .5], atol=.0001)
    bent = _action('REFRESH')
    assert bent['status'] == 'UNRESOLVED' and 'nonplanar' in bent['issues'], bent
    touchup.edit(CTX, 'RESET')
    assert _action('STATUS')['status'] == 'STALE'
    assert _action('REFRESH')['status'] == 'VERIFIED'
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    _action('CLEAR')
    return dict(case='axial regression', before=before, after=after, evidence=evidence, outcome=row['outcome'], refresh_compare=timings, cached=cached)


def _scale(n, count):
    points, faces = [], []
    for part in range(count):
        vertices, panels = _tube([(z, 100*part, 0, 25, 25, 0) for z in range(0, 120, 10)], _angles(n))
        faces.extend(tuple(i + len(points) for i in face) for face in panels)
        points.extend(vertices)
    cloth = mesh_object('Many sleeves', points, faces)
    body = mesh_object('Ring', *_tube([(z, 0, 0, 15, 15, 0) for z in (0, 55, 110)], _angles(n)))
    _configure(body, cloth, 'CLASSIC')
    CTX.view_layer.update()
    ids, target = tuple(range(n)), tuple(range(n, 2*n))
    a, b = triangles(cloth.data), triangles(body.data)
    rim, ring = np.asarray(points[:n]), coordinates(body)[n:2*n] * 1000

    def check():
        assert _check(opening='rows:0', target=_rows(n, n))['status'] == 'VERIFIED'

    def invalidate():
        cloth.location.x = .0005 - cloth.location.x
        CTX.view_layer.update()
        assert _action('STATUS')['status'] == 'STALE'
        assert _action('REFRESH')['status'] == 'VERIFIED'

    start = perf_counter_ns()
    check()
    first = (perf_counter_ns() - start) / 1e6
    return dict(case='scale', vertices=len(points), triangles=len(faces), components=count, n=n, first_ms=first,
                seed=_profile(lambda: ordered_loop(a, [0], boundary=True)), boundary=_profile(lambda: ordered_loop(a, ids, boundary=True)),
                section=_profile(lambda: ordered_loop(b, target, boundary=False)), geometry=_profile(lambda: measure(rim, ring)),
                check=_profile(check), redraw_lookup=_profile(lambda: opening_check.current(CTX), 20), cached=_profile(lambda: _action('STATUS')),
                invalidate_refresh=_profile(invalidate))


def run():
    rows: list[dict] = [_pair(case, workflow, 1.) for case in (*(_cuff(r, side) for r in (27, 34) for side in (False, True)), _skirt(), _boot())
                        for workflow in ('CLASSIC', 'CONSTRAINED')]
    rows.extend((_pair(_skirt(), 'CLASSIC', .05), _trial(), _motion()))
    rows.extend(_scale(n, count) for n, count in ((24, 1), (64, 8), (192, 24)))
    _action('CLEAR')
    rows.append(_reserve())
    return rows


def _reserve():
    # Held out after deciding semantics. A punched asymmetric yoke, not a
    # tube: outer cut, neck cut-out, and an unrelated coincident facing.
    hole = [(-22, -12), (19, -12), (24, -4), (16, 18), (-10, 23), (-22, 10)]
    front = [(factor*x, factor*y, 0) for factor in (1, 3) for x, y in hole]
    panels = [(i, 6+i, 6+(i+1)%6, (i+1)%6) for i in range(6)]
    cloth = mesh_object('Facing', front * 2, panels + [tuple(i+12 for i in face) for face in panels])
    body = mesh_object('Neck', square(0, 0, 0, 6), [(0, 1, 2, 3)])
    _configure(body, cloth, 'CLASSIC')
    for obj in (cloth, body):
        obj.location = (4, -3, .125)
        obj.rotation_euler = (.6, -.25, .37)
        obj.scale = (-1.25, .8, 1.)
    CTX.view_layer.update()
    original = coordinates(cloth)
    request = dict(target=_rows(0, 4))
    both = _check(opening=_rows(0, 6) + ',12,13,14,15,16,17', **request)
    assert both['status'] == 'UNRESOLVED', both
    before = _check(opening='rows:1', **request)
    assert before['status'] == 'VERIFIED' and sorted(before['opening_rows']) == list(range(6)), before
    # Independently known separating halfspace: min x=34 exceeds max rim x=24.
    for v in body.data.vertices:
        v.co.x += .04
    body.data.update()
    after = _action('REFRESH')
    assert after['status'] == 'PLACEMENT_FAILED' and after['measurements']['contains'] is False, after
    np.testing.assert_array_equal(coordinates(cloth), original)
    path = str(Path.cwd() / 'session.blend')
    assert bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False) == {'FINISHED'}
    assert _action('STATUS')['status'] == 'NONE'
    return dict(case='reserved yoke', before=before, after=after, ambiguous=both, reopened='NONE')
