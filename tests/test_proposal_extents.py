"""Analytic witnesses for scope, operation coverage and uncertainty, not solver scores."""

from importlib import import_module

import numpy as np
import pytest

from tests.test_candidates import _baseline, _box, _panels


@pytest.fixture(scope='module')
def menu(candidate_core):
    return import_module(candidate_core.__package__ + '.proposals').generate


def strip():
    # The first quad is 0.75 short. Lifting only that quad shortens a
    # sloping edge from sqrt(5) to sqrt(4.0625), more than 8% but less than 20%.
    points = np.array([(x, y, .25 if x < -3 else 1.25) for x in range(-6, 7, 2) for y in (-2, 0)])
    faces = np.array([(i, i + 2, i + 3) if j == 0 else (i, i + 3, i + 1) for i in range(0, 12, 2) for j in range(2)])
    return points, faces


def test_extending_a_lift_can_be_necessary_not_always_preferable(menu, candidate_core):
    points, faces = strip()
    for limit in (.08, .20):
        base = _baseline(candidate_core.Baseline, points, faces, target=(0, 1), edge_limit=limit)
        result = menu(base)
        feasible = [r for r in result['candidates'] if r['outcome'] == 'ACCEPTABLE']
        assert any(r['outside_target'] for r in feasible), result
        assert any(not r['outside_target'] for r in feasible) == (limit == .20)
        if limit == .20:
            assert result['status'] == 'NEEDS_INTENT'
        else:
            assert any(r['outcome'] == 'REJECTED' and r['resolved'] == [0, 1] for r in result['candidates'])
        for candidate in feasible:
            final = points.copy()
            final[candidate['changed_vertices']] = candidate['coordinates']
            assert np.min(final[:4, 2]) > 1
            np.testing.assert_array_equal(final[-2:], points[-2:])
            for i, j, k in faces:
                for a, b in ((i, j), (j, k), (k, i)):
                    assert abs(np.linalg.norm(final[a] - final[b]) / np.linalg.norm(points[a] - points[b]) - 1) <= limit


def test_evaluation_rechecks_unplanned_readback_and_tessellation(menu, candidate_core):
    points, faces = _panels(.25, 2)
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,))

    def readback(trial):
        if np.array_equal(trial, points):
            return trial, faces, None
        result = trial.copy()
        result[3:, 2] += 1
        return result, faces, None

    unexpected = menu(base, readback=readback)
    assert unexpected['all_rejected']
    assert 3 in unexpected['candidates'][1]['changed_vertices']
    changed = menu(base, readback=lambda x: (x, faces if np.array_equal(x, points) else faces[::-1], None))
    assert changed['status'] == 'INCONCLUSIVE' and not changed['comparison']['feasible']
    assert changed['candidates'][1]['outcome'] == 'INCONCLUSIVE'


def test_two_clear_endpoints_can_require_a_different_operation(menu, candidate_core):
    panel, _ = _panels(.25)
    points = np.vstack((panel, panel + (0, 0, .5)))
    faces = np.arange(6).reshape(-1, 3)
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), region=range(3, 6), regional=.5)
    result = menu(base)
    assert result['all_rejected'] and result['status'] == 'NO_ACCEPTABLE'
    assert result['candidates'][1]['layer_path']['blocked'] == [(0, 1)]
    # A diagonal translation leaves the two-unit panel's footprint before
    # reaching z=.75. This alternative is feasible but not in the lift menu.
    manual = points.copy()
    manual[:3] += (6, 0, 1)
    assert base.evaluate(manual, faces)['outcome'] == 'ACCEPTABLE'
    path = import_module(candidate_core.__package__ + '.candidate_path')
    assert path.screen(points, manual, faces, tolerance=base.tolerance) == {'blocked': [], 'uncertain': []}


def test_one_panel_frozen_does_not_erase_partial_progress(menu, candidate_core):
    points, faces = _panels(-.5, -.75)
    base = _baseline(candidate_core.Baseline, points, faces, frozen=range(3, 6))
    result = menu(base)
    assert result['status'] == 'PARTIAL'
    assert any(r['outcome'] == 'IMPROVED_INCOMPLETE' and r['remaining'] == [1] and r['resolved'] == [0] for r in result['candidates'])
    locked = menu(_baseline(candidate_core.Baseline, points, faces, pinned=(0,), together=(tuple(range(6)),)))
    assert locked['status'] == 'BLOCKED' and not locked['comparison']['feasible']


@pytest.mark.parametrize('size,offset', [(1e-5, 0.), (4., 1e7)])
def test_hidden_body_feature_under_clear_corners(menu, candidate_core, size, offset):
    body, shell = _box()
    # Entire top footprint is under the triangle. No vertex supplies a lift.
    points = np.array([(-30., -14., -1.), (30., -14., -1.), (0., 30., -1.)])
    faces = np.array([[0, 1, 2]])
    transform = np.diag([-size, size, size])
    base = candidate_core.Baseline(body @ transform + offset, shell[:, ::-1], points @ transform + offset,
                                   faces[:, ::-1], minimum=size, target=(0,), allowed=range(3))
    result = menu(base)
    assert result['evidence'][0]['inside_vertices'] == ()
    assert any(r['outcome'] == 'ACCEPTABLE' and np.min(np.array(r['coordinates'])[:, 2]) > offset + size for r in result['candidates'])


def test_rigid_pivot_and_coincident_but_unbound_rows(menu, candidate_core):
    points, faces = _panels(.25, 2)
    points[0, 2] = 1.25
    points[3] = points[0]
    # The pivot stays in the joint. The coincident second island is not its child.
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), rigid=((0, 1, 2),), pinned=(0,))
    trial, = [r for r in menu(base)['candidates'] if r['operation'] == 'ROTATE']
    assert trial['changed_vertices'] == [1, 2]
    final = points.copy()
    final[trial['changed_vertices']] = trial['coordinates']
    np.testing.assert_allclose(np.linalg.norm(final[:3] - final[[1, 2, 0]], axis=1),
                               np.linalg.norm(points[:3] - points[[1, 2, 0]], axis=1), atol=1e-12)
    assert final[1, 2] > points[1, 2]


def test_attachment_closure_and_follow_cannot_override_locks(menu, candidate_core):
    points, faces = _panels(.25, 2, 3)
    kwargs = dict(target=(0,), attachments=((0, 3),), together=((3, 4, 5),), preserved=(6, 7, 8))
    for evidence in (None, points + [0, 0, .25]):
        base = _baseline(candidate_core.Baseline, points, faces, follow_positions=evidence, **kwargs)
        accepted = [r for r in menu(base)['candidates'] if r['outcome'] == 'ACCEPTABLE']
        assert accepted
        for r in accepted:
            final = points.copy()
            final[r['changed_vertices']] = r['coordinates']
            np.testing.assert_allclose(final[3:6] - points[3:6], np.tile(final[0] - points[0], (3, 1)))
            np.testing.assert_array_equal(final[6:], (points if evidence is None else evidence)[6:])
    locked = _baseline(candidate_core.Baseline, points, faces, follow_positions=points + [0, 0, .25], pinned=(8,), **kwargs)
    assert not menu(locked)['comparison']['feasible']


def test_unavailable_and_invalid_evidence_cannot_pass(menu, candidate_core):
    points, faces = _panels(.25)
    base = _baseline(candidate_core.Baseline, points, faces, unavailable=('Unbound reference',))
    result = menu(base)
    assert result['status'] == 'INCONCLUSIVE' and result['candidates'][0]['outcome'] == 'INCONCLUSIVE'
    with pytest.raises(ValueError):
        menu(base, budget=True)
    points[0] = points[1]
    with pytest.raises(ValueError):
        _baseline(candidate_core.Baseline, points, faces)


def test_ambiguous_exit_is_not_evidence_for_placement(menu, candidate_core):
    points = np.array([[0., 0., -4.], [1., 0., -4.], [0., 1., -4.]])
    base = _baseline(candidate_core.Baseline, points, np.array([[0, 1, 2]]))
    result = menu(base)
    assert not result['comparison']['feasible'] and result['skipped']
    assert all(not r['changed_vertices'] for r in result['candidates'])
