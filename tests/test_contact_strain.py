from importlib import import_module

import numpy as np
import pytest


LIMIT = 0.2
TOL = 1e-6


@pytest.fixture
def relieve_strain(candidate_core):
    return import_module('.contact_projection', candidate_core.__package__).relieve_strain


@pytest.fixture
def plane_contact():
    start = np.array([[0., 0., 0.], [0.25, 0., -1.], [2., 0., -1.]])
    faces = np.array([[0, 1, 2]])
    motion = np.zeros_like(start)
    motion[0, 2] = 0.4
    supports = (np.array([0]), np.array([[0., 0., 1.]]), np.array([0.4]))
    return start, faces, motion, supports


def _solve(relieve_strain, start, faces, motion, *, locked, owner=None, supports=None):
    if owner is None:
        owner = np.arange(len(start))
    inputs = (start, faces, motion, owner, locked, *(supports or ()))
    before = tuple(array.copy() for array in inputs)
    result = relieve_strain(start, faces, motion, owner, locked, LIMIT, supports=supports)
    for array, original in zip(inputs, before):
        np.testing.assert_array_equal(array, original)
    return result


def _assert_valid(start, faces, motion, result, locked, supports=None):
    assert result is not None
    assert result.shape == motion.shape
    np.testing.assert_array_equal(result[locked], motion[locked])

    moved = start + result
    for a, b, c in faces:
        for u, v in ((a, b), (b, c), (c, a)):
            original = np.linalg.norm(start[u] - start[v])
            final = np.linalg.norm(moved[u] - moved[v])
            assert 1 - LIMIT - TOL <= final / original <= 1 + LIMIT + TOL, (u, v)

    travel = np.linalg.norm(result, axis=1)
    assert travel.max() <= np.linalg.norm(motion, axis=1).max() + TOL
    if supports is not None:
        corners, axes, depths = supports
        assert np.all((result[corners] * axes).sum(axis=1) >= depths - TOL)


@pytest.mark.parametrize('delta', [0.4, -0.4], ids=['stretch', 'compression'])
def test_relieve_strain_restores_edge_bounds_with_pinned_corners(relieve_strain, delta):
    start = np.array([[0., 0., 0.], [1., 0., 0.], [0., 2., 0.]])
    faces = np.array([[0, 1, 2]])
    motion = np.zeros_like(start)
    motion[1, 0] = delta  # Unit edge becomes 1.4 or 0.6; both violate [0.8, 1.2].
    locked = np.array([True, False, True])

    result = _solve(relieve_strain, start, faces, motion, locked=locked)

    _assert_valid(start, faces, motion, result, locked)


def test_relieve_strain_keeps_motion_already_within_bounds(relieve_strain):
    start = np.array([[0., 0., 0.], [1., 0., 0.], [0., 2., 0.]])
    faces = np.array([[0, 1, 2]])
    motion = np.zeros_like(start)
    motion[1, 0] = 0.1
    locked = np.array([True, False, True])

    result = _solve(relieve_strain, start, faces, motion, locked=locked)

    _assert_valid(start, faces, motion, result, locked)
    np.testing.assert_array_equal(result, motion)


def test_plane_contact_makes_adjacent_fabric_follow(relieve_strain, plane_contact):
    start, faces, motion, supports = plane_contact
    locked = np.array([False, False, True])

    result = _solve(relieve_strain, start, faces, motion, locked=locked, supports=supports)

    _assert_valid(start, faces, motion, result, locked, supports)
    # The 0–1 edge can reach only 1.2 * sqrt(17/16), even along Z alone.
    assert result[1, 2] >= 1.4 - 1.2 * np.sqrt(17 / 16) - TOL


def test_plane_contact_and_nearby_pin_can_make_strain_impossible(relieve_strain, plane_contact):
    start, faces, motion, supports = plane_contact
    locked = np.array([False, True, False])

    # Even ignoring X, the supported corner is at least 1.4 from the pin,
    # greater than the edge cap of 1.2 * sqrt(17/16).
    assert _solve(relieve_strain, start, faces, motion, locked=locked, supports=supports) is None


def test_disjoint_coincident_panel_does_not_follow_contact(relieve_strain, plane_contact):
    start, faces, motion, supports = plane_contact
    start = np.concatenate((start, start))
    faces = np.concatenate((faces, faces + 3))
    motion = np.concatenate((motion, np.tile([0.125, 0., 0.], (3, 1))))
    locked = np.array([False, False, True, False, False, False])

    result = _solve(relieve_strain, start, faces, motion, locked=locked, supports=supports)

    _assert_valid(start, faces, motion, result, locked, supports)
    np.testing.assert_array_equal(result[3:], motion[3:])


def test_linked_rim_keeps_approved_scale_and_stays_within_travel(relieve_strain):
    start = np.array([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]])
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    motion = np.array([[0., 0., 0.], [0.4, 0., 0.], [0.4, 0.1, 0.], [0., 0., 0.]])
    owner = np.array([0, 1, 1, 0])
    locked = np.array([True, False, False, True])

    result = _solve(relieve_strain, start, faces, motion, owner=owner, locked=locked)

    _assert_valid(start, faces, motion, result, locked)
    # The correction must retain the approved 10% lengthening of the linked rim.
    np.testing.assert_allclose(result[2] - result[1], [0., 0.1, 0.], rtol=0., atol=TOL)


@pytest.mark.parametrize('reverse', [False, True])
def test_layer_projection_respects_immovable_lining_and_body_bounds(candidate_core, reverse):
    core = import_module('.contact_projection', candidate_core.__package__)
    panel = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    start = np.vstack((panel, panel + (0., 0., .25)))
    faces = np.arange(6).reshape(2, 3)
    pairs = np.array([[1, 0] if reverse else [0, 1]])
    motion = np.zeros_like(start)
    motion[:3, 2] = [.2, .3, .3]  # Intersects the lining at x+y=.5.
    locked = np.arange(6) >= 3
    walls = core.layer_supports(start, faces, pairs, motion, locked, .001)
    assert walls is not None

    def solve(gap):
        body = np.array([1]), np.array([[0., 0., 1.]]), np.array([gap])
        supports = tuple(np.concatenate(part) for part in zip(body, walls))
        return _solve(core.relieve_strain, start, faces, motion, locked=locked, supports=supports)

    result = solve(.24)
    _assert_valid(start, faces, motion, result, locked)
    assert result[1, 2] >= .24 - TOL and result[:3, 2].max() < .25
    assert solve(.26) is None  # The requested body gap lies beyond the lining.


def test_layer_projection_cannot_buy_more_travel(candidate_core):
    core = import_module('.contact_projection', candidate_core.__package__)
    panel = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    start = np.vstack((panel, panel + (0., 0., .001)))
    faces = np.arange(6).reshape(2, 3)
    motion = np.zeros_like(start)
    motion[:3, 2], motion[3:, 2] = .4, .1
    locked = np.zeros(6, bool)
    walls = core.layer_supports(start, faces, np.array([[0, 1]]), motion, locked, .00075)
    body = np.array([0]), np.array([[0., 0., 1.]]), np.array([.4])
    # A 0.0015 separation above z=.4 requires >.4 on the upper piece.
    supports = tuple(np.concatenate(part) for part in zip(body, walls))
    assert _solve(core.relieve_strain, start, faces, motion, locked=locked, supports=supports) is None
