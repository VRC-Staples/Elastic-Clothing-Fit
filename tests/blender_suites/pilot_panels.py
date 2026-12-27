"""Frozen coupon tasks. Coordinates/requirements in mm; no reference mesh is passed to ECF.

Regression lineage: planar cut panels and slopes. Reserve: one forked harness pattern
(all placements, layer arrangements and design briefs belong to the same lineage).
The oracle only certifies normal motion on a simple XY tiling over a flat box lid.
"""

import hashlib
from time import perf_counter

import bpy
import numpy as np
from check_clearance import coordinates, fixture, mesh_object
from elastic_fit import candidate_apply, candidate_review, fit_session, inspection, touchup

CTX = bpy.context
EPS = .0002  # mm; larger than observed-coordinate float32 quantization at these fixture extents


def configure(body, cloth, solver='CLASSIC', amount=.25):
    p = CTX.scene.efit_props
    p.body_obj, p.clothing_obj = body, cloth
    p.start_alignment, p.fit_solver, p.proxy_triangles = 'MANUAL', solver, 10000
    p.offset, p.minimum_clearance, p.inspection_max_gap, p.repair_strain = .002, .001, 0, 20
    p.fit_amount, p.smooth_iterations, p.disp_smooth_passes = amount, 0, 0
    p.post_laplacian = p.use_proximity_falloff = p.auto_correct_clipping = False
    CTX.view_layer.update()
    return p


def cut(case):
    body, sample, _, _ = fixture(False)
    mesh = sample.data
    bpy.data.objects.remove(sample, do_unlink=True)
    bpy.data.meshes.remove(mesh)
    ceiling = None
    if case.startswith('fork'):
        # Two lobes, one stem and an open slot. Fan center lies in the polygon kernel.
        xy = [(0, -12), (-9, -50), (9, -50), (9, -18), (44, 30), (28, 40),
              (0, 4), (-28, 40), (-44, 30), (-9, -18)]
        points = [(x + (32 if case == 'fork-misplaced' else 0), y, -2) for x, y in xy]
        faces = [(0, i, i % 9 + 1) for i in range(1, 10)]
        if case in ('fork-external', 'fork-internal', 'fork-room'):
            # A retaining strap over the stem. The inclined strap straddles a 1 mm trial.
            height = 6 if case == 'fork-room' else .4
            ceiling = [(-24, -44, height), (24, -44, height + 1.2), (24, -26, height + 1.2), (-24, -26, height)]
            if case == 'fork-internal':
                points.extend(ceiling)
                faces.extend([(10, 11, 12), (10, 12, 13)])
            else:
                mesh_object('Separate keeper', ceiling, [(0, 1, 2, 3)])
    elif case == 'split':
        points = [(x, y, -2) for x0 in (-36, 0) for x, y in ((x0, -18), (x0+36, -18), (x0+36, 18), (x0, 18))]
        faces = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)]
    else:
        points = [(x, y, (10 if case == 'ridge' and x > 0 else -2)) for x in (-24, 0, 24) for y in (-12, 12)]
        faces = [(0, 2, 3), (0, 3, 1), (2, 4, 5), (2, 5, 3)]
        if case == 'mixed':
            faces = [(0, 2, 3, 1), *faces[2:]]
    cloth = mesh_object(case, points, faces)
    # Exercise mirrored storage without changing world-space requirements.
    if case == 'mixed':
        cloth.location = (.012, -.015, .021)
        cloth.scale = (-.8, 1.2, 1.4)
        cloth.rotation_euler.z = .41
        CTX.view_layer.update()
        cloth.data.transform(cloth.matrix_world.inverted())
    CTX.view_layer.update()
    cloth.data.calc_loop_triangles()
    triangles = np.array([tuple(t.vertices) for t in cloth.data.loop_triangles])
    n = 10 if case == 'fork-internal' else len(points)
    return body, cloth, triangles, n, ceiling


def world(cloth):
    obj = cloth.evaluated_get(CTX.evaluated_depsgraph_get())
    return np.array([tuple(obj.matrix_world @ v.co) for v in obj.data.vertices]) * 1000


def assess(case, original, points, faces, n, ceiling):
    # Vertex extrema bound every planar triangle over the lid. Same projected
    # tessellation and positive projected area exclude foldthrough in these charts.
    a, b, c = points[faces].transpose(1, 0, 2)
    reasons = []
    if np.any(np.cross(b-a, c-a)[:, 2] <= 0):
        reasons.append('lost winding or collapsed face')
    drift = float(np.max(np.abs(points[:, :2] - original[:, :2])))
    if drift > EPS:
        return dict(verdict='unknown', reasons=['not a normal-only graph'], drift=drift)
    low = float(points[:n, 2].min())
    deficient = np.flatnonzero(points[faces, 2].min(axis=1) < 1 - EPS).tolist()
    if deficient:
        reasons.append('body gap')
    edges = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    before, after = (np.diff(x[edges], axis=1)[:, 0] for x in (original, points))
    strain = float(np.max(np.abs(np.linalg.norm(after, axis=1) / np.linalg.norm(before, axis=1) - 1)))
    if strain > .20 + 1e-6:
        reasons.append('cumulative edge limit')
    if case == 'split' and np.max(np.abs(points[[1, 2]] - points[[4, 7]])) > EPS:
        reasons.append('split join opens')
    if case.startswith('fork') and abs(points[0, 0]) > EPS:
        reasons.append('stem off centerline')
    if case == 'fork-loose' and low < 1.9 - EPS:
        reasons.append('design ease below 1.9 mm')
    if case == 'ridge' and points[4:, 2].min() < 7 - EPS:
        reasons.append('raised edge flattened')
    if ceiling:
        # The strap is planar in x and the stem has x in [-9,9]. Clip each
        # stem triangle to its y band. Extrema of the signed separation occur
        # at corners or edge/band intersections; evaluate them all.
        from check_clearance import clip
        strap = points[n:] if len(points) > n else np.array(ceiling)
        if len(points) > n and np.max(np.abs(strap - original[n:])) > EPS:
            reasons.append('keeper moved')
        if np.ptp(strap[[0, 3], 2]) > EPS or np.ptp(strap[[1, 2], 2]) > EPS:
            return dict(verdict='unknown', reasons=['nonplanar keeper'])
        corners = [v for face in faces[:9] for v in clip(clip(list(points[face]), lambda q: -44-q[1]), lambda q: q[1]+26)]
        gaps = [np.interp(q[0], [-24, 24], strap[:2, 2])-q[2] for q in corners]
        if min(gaps) <= EPS:
            reasons.append('keeper intersection' if max(gaps) >= -EPS else 'layer order reversed')
    if case == 'fork-unknown' and not reasons:
        return dict(verdict='unknown', reasons=['missing design ease'], min_mm=low)
    return dict(verdict='fail' if reasons else 'pass', reasons=reasons, min_mm=low, deficient=deficient,
                max_edge_change=strain, max_move_mm=float(np.max(np.linalg.norm(points-original, axis=1))))


def classify(outcome, expected):
    if outcome == 'ACCEPTABLE':
        return {'pass': 'correct acceptance', 'fail': 'incorrect acceptance', 'unknown': 'unverified acceptance'}[expected]
    if outcome == 'REJECTED':
        return {'pass': 'unnecessary rejection', 'fail': 'correct rejection', 'unknown': 'inconclusive'}[expected]
    return 'appropriate withholding' if expected == 'unknown' else 'inconclusive'


def measure(case):
    body, cloth, faces, n, ceiling = cut(case)
    start = coordinates(cloth)
    original = world(cloth)
    target = tuple(int(i) for i in np.flatnonzero(np.all(faces < n, axis=1)))
    if case == 'split':
        cloth.vertex_groups.new(name='Join').add([1, 2, 4, 7], 1, 'REPLACE')
        target = (0, 1)
    row: dict = dict(case=case, lineage='fork' if case.startswith('fork') else 'panel', target=target,
               input_sha256=hashlib.sha256(original.tobytes()+faces.tobytes()).hexdigest(), workflows={}, trials=[])
    workflows = row['workflows']

    def score(points):
        return assess(case, original, points, faces, n, ceiling)

    def record(name):
        workflows[name] = score(world(cloth))
        return workflows[name]

    initial = record('unchanged')
    assert 'body gap' in initial['reasons'] and 'lost winding or collapsed face' not in initial['reasons']
    # A normal-only translation to exactly 1.25 mm is independently
    # constructible for a flat cut. These controls distinguish an actual
    # clearance witness from wrong station, missing intent and layer crossing.
    if case != 'ridge':
        control = original.copy()
        control[:n, 2] = 1.25
        row['control'] = score(control)
        expected = {'fork-external': 'fail', 'fork-internal': 'fail', 'fork-misplaced': 'fail',
                    'fork-loose': 'fail', 'fork-unknown': 'unknown'}.get(case, 'pass')
        assert row['control']['verdict'] == expected, (case, row['control'])
    for solver in ('CONSTRAINED', 'CLASSIC'):
        p = configure(body, cloth, solver)
        p.seam_group = 'Join' if case == 'split' and solver == 'CONSTRAINED' else ''
        np.testing.assert_array_equal(coordinates(cloth), start)
        start_time = perf_counter()
        result = bpy.ops.efit.fit()
        row.setdefault('ms', {})[solver] = 1000 * (perf_counter()-start_time)
        if result != {'FINISHED'}:
            assert not fit_session.has_live_preview()
            workflows[solver] = dict(verdict='withheld', reasons=['fit refused'])
            np.testing.assert_array_equal(coordinates(cloth), start)
            continue
        baseline = world(cloth)
        record(solver)
        if solver == 'CONSTRAINED':
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            continue
        info = inspection.show(CTX)
        row['areas'] = len(info['areas'])
        row['diagnosis'] = list(inspection.summary())
        record('inspect')
        start_time = perf_counter()
        status: dict = candidate_review.review(CTX, 'START', target=target, preferences=('LOCAL',))
        row['ms']['review'] = 1000 * (perf_counter()-start_time)
        state = candidate_review.current(CTX)
        assert state is not None
        row['skipped'] = state.comparison.skipped
        row['duplicates'] = state.comparison.duplicates
        row['recommendation'] = status['comparison']['recommendation']
        row['reference'] = status['original']
        row['comparison'] = status['comparison']['status']
        row['navigation'] = 0
        for alt in status['comparison']['candidates']:
            if alt['operation'] == 'IDENTITY':
                continue
            key = alt['candidate_id']
            trial = state.trials.get(key)
            trial_points = baseline.copy()
            if trial is None:
                expected = dict(verdict='unknown', reasons=['no reconstructed alternative'])
            else:
                if trial['changed_vertices']:
                    trial_points[trial['changed_vertices']] = np.array(trial['coordinates']) * 1000
                expected = score(trial_points)
            local = 'unknown'
            if trial and trial['changed_vertices'] and np.max(np.abs(trial_points[:, :2]-original[:, :2])) <= EPS:
                local = 'pass' if trial_points[faces[list(target)], 2].min() >= 1-EPS else 'fail'
            row['trials'].append(dict(id=key, operation=alt['operation'], outcome=alt['outcome'], reasons=alt['reasons'],
                                      target_gap=local, offered=key in state.editable and alt['outcome'] == 'ACCEPTABLE',
                                      movement_mm=alt['metrics'].get('maximum'), shear=alt['metrics'].get('SHEAR'),
                                      geometry_mm=trial_points.tolist() if trial else None,
                                      independent=expected, decision=classify(alt['outcome'], expected['verdict']),
                                      moved=trial['changed_vertices'] if trial else [], introduced=trial['introduced'] if trial else []))
        np.testing.assert_array_equal(baseline, world(cloth))
        record('review')
        # Explicit test instruction, not a ranker: only request OUTWARD on the
        # named clear-lane panels. Never write an unknown, failed or substituted trial.
        if case in ('flat', 'fork', 'fork-room', 'mixed'):
            for _ in range(status['count'] - 1):
                status = dict(candidate_review.review(CTX, 'NEXT'))
                row['navigation'] += 1
                choice = next(x for x in row['trials'] if x['id'] == status['current'])
                if choice['operation'] != 'OUTWARD' or not status['eligible'] or choice['independent']['verdict'] != 'pass':
                    continue
                receipt = candidate_apply.apply_correction(CTX, revision=status['revision'], candidate_id=choice['id'])
                row['selected'] = dict(id=choice['id'], applied=receipt['applied'], reason=receipt.get('error'), ms=receipt['timings_ms'])
                if receipt['applied']:
                    record('selected')
                    if case == 'flat':
                        touchup.edit(CTX, 'OUT', 0, .1, .0003)
                        record('plus dab')
                        touchup.edit(CTX, 'UNDO')
                    touchup.edit(CTX, 'UNDO')
                np.testing.assert_array_equal(world(cloth), baseline)
                break
        candidate_review.dismiss()
        inspection.hide()
        p.fit_amount = 1
        record('manual slider')
        if case == 'fork-misplaced':
            # Placement is a different operation. Recenter the source in a
            # separate, matched manual branch, never in the evaluated trial.
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), start)
            cloth.location.x = -.032
            configure(body, cloth, amount=1)
            assert bpy.ops.efit.fit() == {'FINISHED'}
            placed = world(cloth)
            workflows['align then fit'] = assess(case, original - [32, 0, 0], placed, faces, n, ceiling)
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
            cloth.location.x = 0
            CTX.view_layer.update()
            np.testing.assert_array_equal(coordinates(cloth), start)
            continue
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), start)
    return row


def run(reserve):
    cases = ('fork', 'fork-loose', 'fork-unknown', 'fork-misplaced', 'fork-room', 'fork-external', 'fork-internal') if reserve else ('flat', 'mixed', 'ridge', 'split')
    rows = []
    for case in cases:
        previous = set(bpy.data.objects)
        rows.append(measure(case))
        for obj in set(bpy.data.objects) - previous:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
    return rows
