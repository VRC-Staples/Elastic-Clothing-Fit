from dataclasses import FrozenInstanceError, asdict
import json

import numpy as np
import pytest


_TRIANGLE = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
_FACE = [(0, 1, 2)]


@pytest.fixture(scope='module')
def measure(candidate_core):
    return candidate_core.material.measure


@pytest.mark.parametrize('world_scale', [1e-120, 1.0, 1e120])
def test_simple_shear_measures_principal_directions_not_edge_lengths(measure, world_scale):
    reference = np.array(_TRIANGLE) * world_scale
    points = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0)]) * world_scale
    result = measure(reference, points, _FACE, tolerance=world_scale * 1e-10)

    # Unit determinant, trace three for the squared stretches. The three
    # edge ratios are 1, sqrt(2), and 1/sqrt(2); neither extremum is principal.
    phi = (1 + np.sqrt(5)) / 2
    assert result.min_stretch == pytest.approx(1 / phi)
    assert result.max_stretch == pytest.approx(phi)
    assert result.min_area_ratio == pytest.approx(1)
    assert result.max_area_ratio == pytest.approx(1)
    assert result.max_shear == pytest.approx(1 / np.sqrt(2))
    assert result.max_edge_change == pytest.approx(np.sqrt(2) - 1)
    assert result.edge_change == pytest.approx((np.sqrt(2) - 1,))
    assert result.collapsed == result.reversed == result.uncertain == ()


def test_oblique_reference_removes_original_corner_angle_and_preserves_face_ids(measure):
    reference = np.array([(0, 0, 0), (2, 0, 0), (1, 1, 0), (3, 0, 0), (5, 0, 0), (4, 1, 0)], dtype=float)
    points = reference.copy()
    points[:3] *= (3, 0.5, 1)
    points[3:] = (reference[3:] - reference[3]) * 0.75 + reference[3]
    result = measure(reference, points, [(3, 4, 5), (0, 1, 2)], tolerance=1e-10)

    assert (result.min_stretch, result.max_stretch) == pytest.approx((0.5, 3))
    assert (result.min_area_ratio, result.max_area_ratio) == pytest.approx((0.75**2, 1.5))
    assert result.max_shear == pytest.approx(0)
    assert result.edge_change == pytest.approx((0.25, 2))
    assert result.max_edge_change == pytest.approx(2)
    assert json.loads(json.dumps(asdict(result), allow_nan=False))['edge_change'] == [0.25, 2.0]
    with pytest.raises(FrozenInstanceError):
        result.max_edge_change = 0


@pytest.mark.parametrize('use_labels', [False, True])
def test_independent_rigid_rotations_of_disconnected_coincident_pieces(measure, use_labels):
    piece = np.array([(0, 0, 0), (2, 0, 0), (0, 3, 0), (0, 0, 4)], dtype=float)
    surface = np.array([(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    reference = np.vstack((piece, piece))
    points = np.vstack((piece + (11, -7, 3), piece * (1, -1, -1) + (-20, 5, 9)))
    faces = np.stack((surface, surface + 4), axis=1).reshape(-1, 3)
    options = {'components': np.tile([0, 1], 4)} if use_labels else {}

    result = measure(reference, points, faces, tolerance=1e-9, **options)

    assert (result.min_stretch, result.max_stretch, result.min_area_ratio, result.max_area_ratio) == pytest.approx((1, 1, 1, 1))
    assert (result.max_shear, result.max_edge_change) == pytest.approx((0, 0))
    assert result.collapsed == result.reversed == result.uncertain == ()


def test_local_fold_has_unchanged_lengths_but_one_reversed_triangle_after_rigid_motion(measure):
    reference = np.array([(-2, 0, 0), (2, 0, 0), (0, 4, 0), (0, -1, 0)])
    points = reference.copy()
    points[3, 1] = 1  # Only the small flap crosses the indexed hinge.
    points = points[:, [2, 0, 1]] + (10, 20, 30)  # A proper 120-degree rotation and translation.

    result = measure(reference, points, [(0, 1, 2), (1, 0, 3)], tolerance=1e-9)

    assert result.edge_change == pytest.approx((0, 0))
    assert (result.min_stretch, result.max_stretch) == pytest.approx((1, 1))
    assert result.reversed == (1,)
    assert result.collapsed == result.uncertain == ()


def test_planar_mirror_is_indistinguishable_from_a_half_turn(measure):
    reference = np.array([(0, 0, 0), (2, 0, 0), (0, 3, 0), (2, 3, 0)])
    # On z=0, y -> -y is also the complete action of a proper half-turn about X.
    points = reference * (1, -1, 1)
    result = measure(reference, points, [(0, 1, 2), (2, 1, 3)], tolerance=1e-9)

    assert result.uncertain == (0, 1)
    assert result.reversed == result.collapsed == ()
    assert result.edge_change == pytest.approx((0, 0))


def test_symmetric_spatial_reflection_has_no_unique_best_rotation(measure):
    # This regular tetrahedron has isotropic vertex covariance. Every choice
    # of an axis to leave mismatched when fitting the reflection ties.
    reference = np.array([(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)])
    points = reference * (-1, 1, 1)
    faces = [(0, 1, 2), (0, 3, 1), (0, 2, 3), (1, 3, 2)]
    result = measure(reference, points, faces, tolerance=1e-9)

    assert result.uncertain == (0, 1, 2, 3)
    assert result.reversed == result.collapsed == ()
    assert result.edge_change == pytest.approx((0, 0, 0, 0))


@pytest.mark.parametrize('points, maximum, shear', [
    ([(0, 0, 0), (2, 0, 0), (1, 0, 0)], np.sqrt(5), 1),
    ([(2, 2, 2)] * 3, 0, 0),
])
def test_candidate_collapse_reports_damage_without_undefined_ratios(measure, points, maximum, shear):
    result = measure(_TRIANGLE, points, _FACE, tolerance=1e-9)

    assert result.collapsed == (0,)
    assert result.reversed == result.uncertain == ()
    assert (result.min_stretch, result.max_stretch) == pytest.approx((0, maximum))
    assert result.min_area_ratio == result.max_area_ratio == 0
    assert result.max_shear == pytest.approx(shear)
    assert result.edge_change == pytest.approx((1,))
    json.dumps(asdict(result), allow_nan=False)


def test_collapse_uses_world_altitude_and_preserves_measured_ratios(measure):
    reference = np.array(_TRIANGLE)
    points = reference * (1, 0.0005, 1)
    below = measure(reference, points, _FACE, tolerance=0.001)
    above = measure(10 * reference, 10 * points, _FACE, tolerance=0.001)

    assert below.collapsed == (0,)
    assert above.collapsed == ()
    for result in (above, below):
        assert (result.min_stretch, result.min_area_ratio) == pytest.approx((0.0005, 0.0005))


def test_nonzero_area_below_numeric_resolution_is_uncertain_not_a_proven_reversal(measure):
    points = [(0, 0, 0), (1, 0, 0), (0, -1e-16, 0)]
    result = measure(_TRIANGLE, points, _FACE, tolerance=0)

    assert result.uncertain == (0,)
    assert result.collapsed == result.reversed == ()
    assert result.min_area_ratio == pytest.approx(1e-16, rel=1e-12, abs=0)


@pytest.mark.parametrize('reference, faces', [
    ([(0, 0, 0), (1, 0, 0), (2, 0, 0)], _FACE),
    ([(0, 0, 0), (1, 0, 0), (0, 1e-10, 0)], _FACE),
    ([(0, 0, 0), (1, 0, 0), (0, np.nan, 0)], _FACE),
    (_TRIANGLE, [(0, 1, 1)]),
    (_TRIANGLE, [(0, 1, -1)]),
    (_TRIANGLE, [(0, 1, 3)]),
    (_TRIANGLE, [(0.0, 1.0, 2.0)]),
    (_TRIANGLE, []),
])
def test_invalid_or_degenerate_reference_is_not_measurable(measure, reference, faces):
    with pytest.raises(ValueError):
        measure(reference, _TRIANGLE, faces, tolerance=1e-9)


@pytest.mark.parametrize('points, tolerance, options', [
    (_TRIANGLE[:2], 0, {}),
    ([(0, 0, 0), (1, 0, 0), (0, np.inf, 0)], 0, {}),
    (_TRIANGLE, -1, {}),
    (_TRIANGLE, np.nan, {}),
    (_TRIANGLE, np.inf, {}),
    (_TRIANGLE, 0, {'components': [0, 0]}),
])
def test_invalid_candidate_or_options_are_not_measurable(measure, points, tolerance, options):
    with pytest.raises(ValueError):
        measure(_TRIANGLE, points, _FACE, tolerance=tolerance, **options)
