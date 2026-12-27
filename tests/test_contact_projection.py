from importlib import import_module

import numpy as np
import pytest


_TOLERANCE = 1e-10


@pytest.fixture(scope='module')
def project(candidate_core):
    return import_module('.contact_projection', candidate_core.__package__).project


def _project_without_mutation(project, rows, axes, depths, seed):
    inputs = (rows, axes, depths, seed)
    before = tuple(array.copy() for array in inputs)
    result = project(*inputs)
    for array, snapshot in zip(inputs, before):
        np.testing.assert_array_equal(array, snapshot)
    return result


def _project_feasible(project, rows, axes, depths, seed):
    displacement = _project_without_mutation(project, rows, axes, depths, seed)
    assert isinstance(displacement, np.ndarray)
    assert displacement.shape == seed.shape
    assert np.all(np.isfinite(displacement))
    assert np.all(np.linalg.norm(displacement, axis=1) <= 10.0)
    normal_motion = np.sum(displacement[rows] * axes, axis=1)
    assert np.all(normal_motion >= depths - _TOLERANCE)
    return displacement


def test_right_angle_contacts_both_clear_on_one_vertex(project):
    rows = np.array([0, 0])
    axes = np.array([[1., 0., 0.], [0., 1., 0.]])
    depths = np.array([0.5, 0.75])
    _project_feasible(project, rows, axes, depths, np.zeros((1, 3)))


def test_obtuse_contacts_allow_joint_motion_on_one_vertex(project):
    # These unit normals are 120 degrees apart; (1, sqrt(3), 0) clears both.
    rows = np.array([0, 0])
    axes = np.array([[1., 0., 0.], [-0.5, np.sqrt(3) / 2, 0.]])
    depths = np.array([1., 1.])
    _project_feasible(project, rows, axes, depths, np.zeros((1, 3)))


def test_distinct_vertices_clear_independently_without_changing_tangent_or_untouched_seed(project):
    # Opposing contacts are compatible here because they act on different vertices.
    rows = np.array([2, 0])
    axes = np.array([[-1., 0., 0.], [1., 0., 0.]])
    depths = np.array([0.75, 0.5])
    seed = np.array([[0., 0.25, -0.5], [1., -2., 3.], [0., -0.125, 0.375]])
    displacement = _project_feasible(project, rows, axes, depths, seed)
    np.testing.assert_allclose(displacement[rows, 1:], seed[rows, 1:], atol=_TOLERANCE, rtol=0)
    np.testing.assert_array_equal(displacement[1], seed[1])


def test_parallel_duplicate_contacts_respect_the_deepest_demand(project):
    rows = np.array([0, 0, 0])
    axes = np.array([[1., 0., 0.]] * 3)
    depths = np.array([0.25, 0.75, 0.5])
    _project_feasible(project, rows, axes, depths, np.zeros((1, 3)))


def test_incompatible_opposing_contacts_return_no_displacement(project):
    rows = np.array([0, 0])
    axes = np.array([[1., 0., 0.], [-1., 0., 0.]])
    depths = np.array([0.5, 0.25])
    seed = np.zeros((1, 3))
    assert _project_without_mutation(project, rows, axes, depths, seed) is None


def test_already_feasible_nonzero_seed_is_preserved(project):
    rows = np.array([0, 0])
    axes = np.array([[1., 0., 0.], [0., 1., 0.]])
    depths = np.array([0.5, 1.])
    seed = np.array([[1.5, 2., -0.25]])
    displacement = _project_feasible(project, rows, axes, depths, seed)
    np.testing.assert_allclose(displacement, seed, atol=_TOLERANCE, rtol=0)


def test_no_contacts_preserves_seed(project):
    rows = np.empty(0, dtype=np.intp)
    axes = np.empty((0, 3))
    depths = np.empty(0)
    seed = np.array([[1., -2., 3.], [-0.5, 1., 0.25]])
    displacement = _project_feasible(project, rows, axes, depths, seed)
    np.testing.assert_array_equal(displacement, seed)


@pytest.fixture(scope='module')
def consistent_normals(candidate_core):
    return import_module('.contact_projection', candidate_core.__package__)._consistent_normals


def _roof_triangles():
    garment = np.array([[0., 0., -10.], [0., 1., 2.], [0., -1., 2.]])
    panel = garment + np.array([[0., -0.5, 0.], [0., 0.5, 0.], [0., 0., 0.]])[:, None, :]
    body = np.array([
        [[0., -2., 0.], [2., 0., -2.], [0., 2., 0.]],
        [[0., -2., 0.], [0., 2., 0.], [-2., 0., -2.]],
    ])
    outward = np.array([[1., 0., 1.], [-1., 0., 1.]]) / np.sqrt(2)
    return panel, body, outward


def _assert_clear_with_motion(consistent_normals, panel, body, outward, rows, obstacles, gaps, motion):
    inputs = (panel, body, outward, rows, obstacles, gaps)
    before = tuple(array.copy() for array in inputs)
    supports, _ = consistent_normals(*inputs)
    for array, snapshot in zip(inputs, before):
        np.testing.assert_array_equal(array, snapshot)
    assert isinstance(supports, np.ndarray)
    assert supports.shape == (len(rows), 3)
    np.testing.assert_allclose(np.linalg.norm(supports, axis=1), 1., atol=_TOLERANCE, rtol=0)

    # The whole translated garment triangle must lie beyond the whole body
    # triangle by at least the gap along the returned support axis.
    lifted = panel[rows] + motion[rows, None, :]
    garment_min = np.einsum('pvi,pi->pv', lifted, supports).min(axis=1)
    body_max = np.einsum('pvi,pi->pv', body[obstacles], supports).max(axis=1)
    assert np.all(garment_min - body_max >= gaps - _TOLERANCE)


@pytest.mark.parametrize('order', [[0, 1, 2, 3], [3, 2, 1, 0], [1, 3, 0, 2]], ids=['interleaved', 'reverse-order', 'grouped'])
@pytest.mark.parametrize('reverse_winding', [False, True])
@pytest.mark.parametrize('transform', [False, True])
def test_opposing_contacts_on_one_garment_face_allow_a_common_exterior_move(consistent_normals, order, reverse_winding, transform):
    panel, body, outward = _roof_triangles()
    rows = np.array([2, 0, 2, 1])
    obstacles = np.array([1, 1, 0, 0])
    roof_gap = 0.5
    gaps = np.array([roof_gap, 0.25, roof_gap, 0.75])
    # Each roof slope offers a shorter +/-x shift than its exterior normal,
    # but those shifts oppose each other on garment row 2. Moving upward
    # instead puts its lowest vertex exactly roof_gap above both slope planes.
    motion = np.array([
        [-2. - gaps[1], 0., 0.],
        [2. + gaps[3], 0., 0.],
        [0., 0., 10. + np.sqrt(2) * roof_gap],
    ])
    if reverse_winding:
        panel = panel[:, ::-1, :]
    if transform:
        rotation = np.array([[2., -2., 1.], [1., 2., 2.], [-2., -1., 2.]]) / 3
        translation = np.array([5., -3., 7.])
        panel = panel @ rotation + translation
        body = body @ rotation + translation
        outward = outward @ rotation
        motion = motion @ rotation

    _assert_clear_with_motion(consistent_normals, panel, body, outward, rows[order], obstacles[order], gaps[order], motion)


def test_no_common_exterior_does_not_drop_a_wall(candidate_core, consistent_normals):
    rejected = import_module('.clearance', candidate_core.__package__).RepairRejected
    panel, _, _ = _roof_triangles()
    # A 0.2-wide slot cannot give a planar sheet 0.5 clearance on both sides.
    body = panel[:1] + np.array([[-.1, 0., 0.], [.1, 0., 0.]])[:, None]
    body[1] = body[1, ::-1]
    outward = np.array([[1., 0., 0.], [-1., 0., 0.]])
    with pytest.raises(rejected):
        consistent_normals(panel, body, outward, np.array([0, 0]), np.array([0, 1]), np.full(2, .5))


def test_unequal_slope_counts_do_not_push_into_the_minority_wall(consistent_normals):
    panel, body, outward = _roof_triangles()
    body[:, :, 2] *= 4
    outward[:, 0] *= 4
    outward /= np.linalg.norm(outward, axis=1)[:, None]
    # The mean of these three outward normals points into the left slope.
    # Both slopes still have a common exterior above the ridge.
    ids = np.array([0, 0, 1])
    directions, _ = consistent_normals(panel, body, outward, np.zeros(3, int), ids, np.full(3, .1))
    assert np.all(np.sum(directions * outward[ids], axis=1) > 0)
    np.testing.assert_allclose(np.linalg.norm(directions, axis=1), 1., atol=_TOLERANCE, rtol=0)


def test_opposing_contacts_on_distinct_garment_faces_clear_independently(consistent_normals):
    panel, body, outward = _roof_triangles()
    rows = np.array([2, 0])
    obstacles = np.array([0, 1])
    gaps = np.array([0.5, 0.75])
    # The roof ends at x = +/-2. Each garment face can move past its own
    # obstacle's edge without being forced up the roof with the other face.
    motion = np.array([[-2. - gaps[1], 0., 0.], [0., 0., 0.], [2. + gaps[0], 0., 0.]])
    _assert_clear_with_motion(consistent_normals, panel, body, outward, rows, obstacles, gaps, motion)
