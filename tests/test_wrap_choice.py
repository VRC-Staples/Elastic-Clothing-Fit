"""A clear body gap is necessary, not sufficient, for advising a slider change."""

from importlib import import_module

import pytest


@pytest.fixture(scope='module')
def policy(candidate_core):
    return import_module('.wrap_choice', candidate_core.__package__)


def _evidence(*, gap: int | None = 0, misses_before: int | None = 1, edge=4., shear=.05, rims=(1., 2.), missing=False, new=0):
    return dict(original=dict(below_gap=misses_before), preview=dict(below_gap=gap, crossings=new),
                incomplete=['Unknown orientation'] if missing else [], reasons=['New crossing'] if new else [],
                deformation=dict(edge_max_pct=edge, edge_p95_pct=edge / 2, min_stretch=.98,
                                 max_stretch=1.03, max_shear=shear),
                openings=[dict(seed=i, loss_pct=value) for i, value in enumerate(rims)])


def _trial(policy, amount, **options):
    report = _evidence(**options)
    return dict(amount=amount, comparison=report, status=policy.status(report), matches_original=False)


@pytest.mark.parametrize('unusable', [dict(gap=1), dict(new=1), dict(missing=True), dict(gap=None)])
def test_smaller_deformation_cannot_buy_clearance_or_evidence(policy, unusable):
    rejected = dict(amount=0, status='REJECTED', comparison=None)
    tempting = _trial(policy, .25, edge=0, **unusable)
    good = _trial(policy, .5, edge=5)
    current = _evidence(gap=1)
    assert policy.choose(current, [tempting, rejected])[:2] == ('WITHHELD', None)
    assert policy.choose(current, [tempting, rejected, good])[:2] == ('AMOUNT', .5)


def test_a_smaller_maximum_loss_does_not_justify_worsening_one_opening(policy):
    one = _trial(policy, .25, rims=(2, 4))
    two = _trial(policy, .5, rims=(1, 5))
    assert policy.choose(_evidence(new=1), [one, two])[:2] == ('WITHHELD', None)


def test_equal_edge_changes_do_not_hide_shear_and_order_does_not_break_ties(policy):
    current = _evidence(shear=.2)
    low = _trial(policy, .25, shear=.08)
    high = _trial(policy, .75, shear=.03)
    for trials in ([low, high], [high, low]):
        assert policy.choose(current, trials)[:2] == ('AMOUNT', .75)
        assert policy.choose(high['comparison'], [low, _trial(policy, .5, shear=.03)])[:2] == ('CURRENT', None)
    assert policy.choose(current, [low, _trial(policy, .5, shear=.08)])[:2] == ('WITHHELD', None)


def test_zero_is_not_original_when_smoothing_or_group_offsets_move_the_garment(policy):
    zero = _trial(policy, 0., misses_before=0)
    bad = _evidence(new=3, misses_before=0)
    assert policy.choose(bad, [zero])[:2] == ('AMOUNT', 0.)
    assert policy.choose(bad, [dict(zero, matches_original=True)])[:2] == ('ORIGINAL', None)


def test_known_new_shortfall_supports_cancel_but_missing_baseline_does_not(policy):
    assert policy.choose(_evidence(gap=4, misses_before=0), [])[:2] == ('ORIGINAL', None)
    assert policy.choose(_evidence(gap=4, misses_before=None, missing=True), [])[:2] == ('WITHHELD', None)
