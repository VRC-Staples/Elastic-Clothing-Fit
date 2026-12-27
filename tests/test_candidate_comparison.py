"""Candidate comparison must explain tradeoffs without accepting unproven geometry."""

from importlib import import_module

import numpy as np
import pytest

from tests.test_candidates import _baseline, _panels
from tests.test_proposal_extents import strip


@pytest.fixture(scope='module')
def compare(candidate_core):
    return import_module(candidate_core.__package__ + '.candidate_comparison').compare


@pytest.fixture(scope='module')
def generate(candidate_core):
    return import_module(candidate_core.__package__ + '.proposals').generate


def _strip_baseline(candidate_core, edge_limit=.20):
    return _baseline(candidate_core.Baseline, *strip(), target=(0, 1), edge_limit=edge_limit)


def _by_id(report):
    return {row['candidate_id']: row for row in report['candidates']}


def test_locality_and_strain_lead_to_different_corrections(candidate_core, generate, compare):
    base = _strip_baseline(candidate_core)
    menu = generate(base)
    trials = _by_id(menu)

    unspecified = compare(base, menu)
    local = compare(base, menu, preferences=('LOCAL',))
    strain = compare(base, menu, preferences=('STRAIN',))
    jointly = compare(base, menu, preferences=('LOCAL', 'STRAIN'))
    reversed_preferences = compare(base, menu, preferences=('STRAIN', 'LOCAL'))

    assert unspecified['status'] == 'NEEDS_INTENT'
    assert unspecified['recommendation'] is None
    assert unspecified['questions']
    assert menu['baseline_id'] in _by_id(unspecified)
    assert local['status'] == strain['status'] == 'RECOMMENDED'
    local_id, strain_id = local['recommendation'], strain['recommendation']
    assert local_id != strain_id
    assert trials[local_id]['outcome'] == trials[strain_id]['outcome'] == 'ACCEPTABLE'
    # Moving just the target quad shortens its adjoining edge by about 10%.
    # Spreading the lift into the strip stays under 8%, but moves other rows.
    assert not trials[local_id]['outside_target']
    assert trials[strain_id]['outside_target']
    assert trials[strain_id]['step']['max_edge_change'] < .08 < trials[local_id]['step']['max_edge_change']
    for result in (jointly, reversed_preferences):
        assert result['status'] == 'NEEDS_INTENT'
        assert result['recommendation'] is None
        assert {local_id, strain_id} <= set(result['choices'])
    assert jointly['choices'] == reversed_preferences['choices'] == sorted(jointly['choices'])


def test_local_preference_cannot_rescue_rejected_geometry(candidate_core, generate, compare):
    base = _strip_baseline(candidate_core, edge_limit=.08)
    menu = generate(base)
    rejected = {row['candidate_id'] for row in menu['candidates']
                if row['resolved'] == [0, 1] and not row['outside_target']}
    assert rejected  # The local correction clears the gap but breaks the edge allowance.

    result = compare(base, menu, preferences=('LOCAL',))

    rows = _by_id(result)
    assert all(rows[candidate_id]['outcome'] == 'REJECTED' for candidate_id in rejected)
    assert rejected.isdisjoint(result['choices'])
    assert result['recommendation'] not in rejected
    if result['recommendation'] is not None:
        assert rows[result['recommendation']]['outcome'] == 'ACCEPTABLE'


def test_trial_order_and_operation_labels_cannot_decide(candidate_core, generate, compare):
    base = _strip_baseline(candidate_core)
    menu = generate(base)
    identity, *trials = menu['candidates']
    relabelled = [dict(row, operation=other['operation']) for row, other in zip(trials, reversed(trials))]
    preferences = ('STRAIN',)
    expected = compare(base, menu, preferences=preferences)
    assert expected['recommendation'] is not None

    for alternatives in (list(reversed(trials)), relabelled):
        result = compare(base, dict(menu, candidates=[identity, *alternatives]), preferences=preferences)
        assert (result['status'], result['recommendation'], result['choices']) == (
            expected['status'], expected['recommendation'], expected['choices'],
        )


def test_similar_scores_keep_distinct_geometry_and_do_not_endorse_one(candidate_core, generate, compare):
    points, faces = _panels(-.25)
    # Raising each corner to the floor levels the panel; translating it preserves
    # this sub-tolerance height difference. Both clear the body by the lift pad.
    points[1, 2] -= 2**-21
    base = _baseline(candidate_core.Baseline, points, faces, tolerance=1e-6)
    menu = generate(base)
    accepted = {row['candidate_id'] for row in menu['candidates'] if row['outcome'] == 'ACCEPTABLE'}
    assert len(accepted) > 1

    result = compare(base, menu, preferences=('LOCAL',))

    assert result['status'] == 'EQUIVALENT'
    assert result['recommendation'] is None
    assert accepted <= _by_id(result).keys()
    assert any(accepted <= set(group) for group in result['equivalent'])


def test_partial_improvement_does_not_clear_the_target(candidate_core, generate, compare):
    points, faces = _panels(-.5, -.75)
    base = _baseline(candidate_core.Baseline, points, faces, frozen=range(3, 6))

    result = compare(base, generate(base), preferences=('LOCAL',))

    assert result['status'] == 'PARTIAL'
    assert result['recommendation'] is None
    assert any(row['outcome'] == 'IMPROVED_INCOMPLETE' for row in result['candidates'])


def test_missing_evidence_cannot_endorse_a_correction(candidate_core, generate, compare):
    base = _baseline(candidate_core.Baseline, *_panels(.25), unavailable=('Unbound reference',))

    result = compare(base, generate(base), preferences=('LOCAL',))

    assert result['status'] == 'INCONCLUSIVE'
    assert result['recommendation'] is None
    assert result['reasons']


def test_an_acceptable_trial_in_a_truncated_menu_is_not_a_recommendation(candidate_core, generate, compare):
    base = _strip_baseline(candidate_core)
    menu = generate(base, budget=2)
    assert menu['truncated'] and any(row['outcome'] == 'ACCEPTABLE' for row in menu['candidates'])

    result = compare(base, menu, preferences=('LOCAL',))

    assert result['recommendation'] is None
    assert result['status'] != 'RECOMMENDED'


def test_lift_through_a_trapped_lining_is_all_rejected(candidate_core, generate, compare):
    panel, _ = _panels(.25)
    # The outer layer is already clear at its 0.5 minimum gap. Moving the
    # lining straight up to its 1.0 minimum would pass through that layer.
    points = np.vstack((panel, panel + (0, 0, .5)))
    faces = np.arange(6).reshape(-1, 3)
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), region=range(3, 6), regional=.5)
    menu = generate(base)

    result = compare(base, menu, preferences=('LOCAL',))

    assert result['status'] == 'ALL_REJECTED'
    assert result['recommendation'] is None
    assert menu['baseline_id'] in _by_id(result)
    assert any(row['outcome'] == 'REJECTED' for row in result['candidates'])


def test_competing_nearest_exits_are_inconclusive_not_blocked(candidate_core, generate, compare):
    # The panel lies halfway between the box's top and bottom.
    points = np.array([(0., 0., -4.), (1., 0., -4.), (0., 1., -4.)])
    base = _baseline(candidate_core.Baseline, points, np.array([[0, 1, 2]]))

    result = compare(base, generate(base), preferences=('STRAIN',))

    assert result['status'] == 'INCONCLUSIVE'
    assert result['recommendation'] is None


def test_frozen_target_is_blocked_not_rejected(candidate_core, generate, compare):
    base = _baseline(candidate_core.Baseline, *_panels(.25), frozen=range(3))
    menu = generate(base)

    result = compare(base, menu, preferences=('LOCAL',))

    assert result['status'] == 'BLOCKED'
    assert result['recommendation'] is None
    assert set(_by_id(result)) == {menu['baseline_id']}


def test_unsupported_preference_cannot_be_silently_dropped(candidate_core, generate, compare):
    base = _strip_baseline(candidate_core)
    menu = generate(base)
    assert compare(base, menu, preferences=('LOCAL',))['recommendation'] is not None

    result = compare(base, menu, preferences=('LOCAL', 'SILHOUETTE'))

    assert result['status'] != 'RECOMMENDED'
    assert result['recommendation'] is None
    assert result['questions'] or result['reasons']


def test_same_geometry_does_not_revalidate_trials_after_requirements_change(candidate_core, generate, compare):
    old = _strip_baseline(candidate_core)
    current = _strip_baseline(candidate_core, edge_limit=.08)
    menu = generate(old)
    assert compare(old, menu, preferences=('LOCAL',))['recommendation'] is not None

    result = compare(current, menu, preferences=('LOCAL',))

    assert result['status'] == 'INCONCLUSIVE'
    assert result['recommendation'] is None
    assert not result['choices']


def test_clear_target_keeps_original_without_recommending_a_correction(candidate_core, generate, compare):
    base = _baseline(candidate_core.Baseline, *_panels(2))
    menu = generate(base)

    result = compare(base, menu)

    assert result['status'] == 'CLEAR'
    assert result['recommendation'] is None
    assert set(_by_id(result)) == {menu['baseline_id']}
