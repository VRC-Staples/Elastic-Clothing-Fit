"""Opposite walls bound the width independently of any common translation."""

from importlib import import_module

import numpy as np
import pytest


@pytest.fixture(scope='module')
def flex(candidate_core):
    return import_module('.opening_flex', candidate_core.__package__)


# Intentionally non-cyclic vertex IDs. The 4 by 2 rectangle is off the origin.
RECT = np.array([[3., 6., 1.], [7., 8., 1.], [7., 6., 1.], [3., 8., 1.]])
FACES = np.array([[0, 2, 1], [0, 1, 3]])


def _walls(flex, sign, limit, *, pinned=False, linked=(), source=RECT):
    rims = flex.Openings(source, FACES, np.array([False, False, pinned, False]), linked, limit)
    solve = rims.bind(np.array([0, 1]), np.zeros(4, dtype=int),
                      sign * np.array([[-1., 0., 0.], [1., 0., 0.]]), np.array([.2, .2]), [np.arange(4)])
    return solve(np.zeros_like(source))


@pytest.mark.parametrize('sign', [1, -1])
def test_opposing_walls_need_at_least_ten_percent_uniform_change(flex, sign):
    motion = _walls(flex, sign, .12)
    actual = RECT + motion
    ratio = np.ptp(actual[:, 0]) / 4
    assert .1 - 1e-10 <= sign * (ratio - 1) <= .12 + 1e-10
    np.testing.assert_allclose(actual - actual[0], (RECT - RECT[0]) * ratio, atol=1e-10)
    assert sign * motion[0, 0] <= -.2 + 1e-10 and sign * motion[1, 0] >= .2 - 1e-10
    with pytest.raises(flex.RepairRejected):
        _walls(flex, sign, .09)


@pytest.mark.parametrize('options', [dict(pinned=True), dict(linked=([1, 2],)), dict(linked=([3],)),
                                      dict(source=RECT[[0, 2, 1, 3]])])
def test_pins_explicit_links_and_crossed_projections_cannot_resize(flex, options):
    with pytest.raises(flex.RepairRejected):
        _walls(flex, 1, .20, **options)


@pytest.mark.parametrize('factor', [.89, 1.11])
def test_readback_rejects_scale_outside_limit(flex, factor):
    rims = flex.Openings(RECT, FACES, np.zeros(4, bool), (), .10)
    with pytest.raises(flex.RepairRejected):
        rims.check(RECT * factor, 0)


def test_readback_rejects_distortion_even_when_minimum_width_is_unchanged(flex):
    rims = flex.Openings(RECT, FACES, np.zeros(4, bool), (), .15)
    # Stretch only the already longer sides. Caliper width remains exactly two.
    with pytest.raises(flex.RepairRejected, match='shape'):
        rims.check(RECT * [1.05, 1., 1.], 0)


def test_distinct_rims_can_change_in_opposite_directions_without_moving_a_third(flex):
    points = np.vstack([RECT, RECT + [0, 0, 1], RECT + [0, 0, 2]])
    faces = np.vstack([FACES, FACES + 4, FACES + 8])
    groups = [np.arange(i, i + 4) for i in (0, 4, 8)]
    rims = flex.Openings(points, faces, np.zeros(12, bool), (), .15)
    solve = rims.bind(np.array([0, 1, 4, 5]), np.repeat([0, 4, 8], 4),
                      np.array([[-1., 0, 0], [1., 0, 0], [1., 0, 0], [-1., 0, 0]]), np.full(4, .2), groups)
    actual = points + solve(np.zeros_like(points))
    assert np.ptp(actual[:4, 0]) >= 4.4 - 1e-10 and np.ptp(actual[4:8, 0]) <= 3.6 + 1e-10
    np.testing.assert_array_equal(actual[8:], points[8:])
