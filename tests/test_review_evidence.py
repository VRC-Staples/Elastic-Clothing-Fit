"""A preference cannot manufacture evidence or identify a shape by its scores."""

from importlib import import_module
from itertools import permutations

import numpy as np
import pytest

from tests.test_candidates import _baseline, _panels


@pytest.fixture(scope='module')
def modules(candidate_core):
    return (import_module(candidate_core.__package__ + '.candidate_comparison'),
            import_module(candidate_core.__package__ + '.proposals'))


def test_equal_length_and_distortion_do_not_equate_opposite_lateral_moves(candidate_core, modules):
    comparison, proposals = modules
    points, faces = _panels(.25)
    base = _baseline(candidate_core.Baseline, points, faces)
    generated = proposals.generate(base)
    identity = generated['candidates'][0]
    trials = [identity]
    for direction in (-1, 1):
        # Both lateral translations give the same displacement and clear
        # the top. Only the artist knows which side the detail belongs on.
        final = points + (direction, 0., 1.)
        report = base.evaluate(final, faces, operation='TRANSLATE')
        assert report['outcome'] == 'ACCEPTABLE'
        report.update(coordinates=final.tolist(), affected_triangles=[0],
                      layer_path=proposals.candidate_path.screen(points, final, faces, tolerance=base.tolerance))
        trials.append(report)
    for ordered in permutations(trials):
        result = comparison.compare(base, dict(generated, candidates=ordered))
        assert result['status'] == 'NEEDS_INTENT' and result['recommendation'] is None
        assert not result['equivalent'] and not result['questions']
        assert set(result['choices']) == {r['candidate_id'] for r in trials[1:]}


def test_exact_duplicate_not_a_second_choice_and_missing_path_not_a_pass(candidate_core, modules):
    comparison, proposals = modules
    base = _baseline(candidate_core.Baseline, *_panels(.25))
    generated = proposals.generate(base)
    original, trial = generated['candidates'][:2]
    same = dict(trial, operation='another operation')
    decision = comparison.compare(base, dict(generated, candidates=[same, trial, original]))
    assert decision['recommendation'] == trial['candidate_id']
    assert not decision['questions'] and len(decision['choices']) == 1
    for field in ('layer_path', 'step', 'coordinates', 'original_material', 'outside_target'):
        missing = dict(trial)
        del missing[field]
        result = comparison.compare(base, dict(generated, candidates=[original, missing]), preferences=('STRAIN',))
        assert result['status'] == 'INCONCLUSIVE' and result['recommendation'] is None
    contradictory = dict(trial, layer_path={'blocked': [(0, 1)], 'uncertain': []})
    for trials in ([original, trial, contradictory], [original, contradictory, trial]):
        result = comparison.compare(base, dict(generated, candidates=trials))
        assert result['status'] == 'INCONCLUSIVE' and result['recommendation'] is None


def test_parallel_layers_move_independently_only_when_permitted(candidate_core, modules):
    comparison, proposals = modules
    panel, _ = _panels(.25)
    points = np.vstack((panel, panel + (0., 0., 3.)))
    faces = np.arange(6).reshape(-1, 3)
    for rules in ({}, {'rigid': (tuple(range(6)),)}, {'attachments': ((0, 3),), 'pinned': (3,)}):
        base = _baseline(candidate_core.Baseline, points, faces, target=(0,), **rules)
        generation = proposals.generate(base)
        trials = [generation['candidates'][0]]
        for which in (slice(3), slice(6)):
            final = points.copy()
            final[which, 2] += 1
            trial = base.evaluate(final, faces)
            trial.update(coordinates=final[which].tolist(), affected_triangles=[0] if which.stop == 3 else [0, 1],
                         layer_path=proposals.candidate_path.screen(points, final, faces, tolerance=base.tolerance))
            trials.append(trial)
        result = comparison.compare(base, dict(generation, candidates=trials), ('LOCAL',))
        if 'pinned' in rules:
            assert result['status'] == 'ALL_REJECTED' and result['recommendation'] is None
        else:
            # The outer panel stays still unless the shared rigid constraint
            # requires both layers to translate by exactly the same amount.
            assert result['recommendation'] == trials[2 if rules else 1]['candidate_id']


def test_sewn_edges_are_not_a_tradeoff(candidate_core, modules):
    comparison, proposals = modules
    points = np.array([[0, 0, .25], [1, 0, .25], [0, 1, .25], [1, 0, .25], [1, 1, .25], [0, 1, .25]])
    faces = np.arange(6).reshape(-1, 3)
    base = _baseline(candidate_core.Baseline, points, faces, seams=((1, 3), (2, 5)), pinned=(3, 5))
    generation = proposals.generate(base)
    opened = points.copy()
    opened[:3, 2] += 1.
    trial = base.evaluate(opened, faces)
    assert trial['outcome'] == 'REJECTED' and trial['violations']
    trial.update(coordinates=opened[:3].tolist(), affected_triangles=[0])
    result = comparison.compare(base, dict(generation, candidates=[generation['candidates'][0], trial]), ('LOCAL',))
    assert not result['choices'] and result['recommendation'] is None


def test_topological_boundary_not_invented_on_a_closed_piece(candidate_core, modules):
    comparison, proposals = modules
    points = np.array([[0., 0., .25], [1., 0., .25], [0., 1., .25], [0., 0., .5]])
    faces = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]])
    base = _baseline(candidate_core.Baseline, points, faces, together=((0, 1, 2, 3),))
    menu = proposals.generate(base)
    assert any(t['outcome'] == 'ACCEPTABLE' for t in menu['candidates'])
    result = comparison.compare(base, menu, preferences=('BOUNDARY',))
    assert result['status'] == 'INCONCLUSIVE' and result['recommendation'] is None
    assert all(c['metrics']['BOUNDARY'] is None for c in result['candidates'])
