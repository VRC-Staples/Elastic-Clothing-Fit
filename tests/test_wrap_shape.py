from importlib import import_module
import json

import numpy as np
import pytest


@pytest.fixture(scope='module')
def shape(candidate_core):
    return import_module('.wrap_shape', candidate_core.__package__)


def test_coincident_boundaries_are_separate_and_rigid_turn_is_not_collapse(shape):
    points = np.tile(np.array([[0., 0, 0], [3., 0, 0], [3., 2, 0], [0., 2, 0]]), (2, 1))
    faces = np.array([[0, 1, 2], [2, 3, 0], [4, 5, 6], [6, 7, 4]])
    trial = points[:, [0, 2, 1]].copy()
    trial[4:, 2] = 0
    issues = []
    a, b = shape.openings(points, trial, faces, 10, 8, issues)
    assert not issues and a['seed'] == 0 and b['seed'] == 4
    assert (a['original_mm'], a['preview_mm']) == pytest.approx((20, 20)) and not a['collapsed']
    assert b['collapsed'] and b['preview_mm'] == 0 and b['loss_pct'] == 100
    json.dumps([a, b], allow_nan=False)


def test_traversal_detects_a_fold_even_with_unchanged_caliper_width(shape):
    points = np.array([[0., 0, 0], [3., 0, 0], [3., 2, 0], [0., 2, 0]])
    rim, = shape.openings(points, points[[0, 1, 3, 2]], np.array([[0, 1, 2], [2, 3, 0]]), 1, 8, [])
    assert rim['folded'] and not rim['reduced'] and rim['preview_mm'] == pytest.approx(2)


def test_shared_point_is_not_one_certifiable_opening(shape):
    points = np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0], [-1., 0, 0], [0., -1, 0]])
    issues = []
    assert shape.openings(points, points, np.array([[0, 1, 2], [0, 3, 4]]), 1, 8, issues) == []
    assert issues


def test_rim_motion_joins_only_explicit_links_and_leaves_interior_free(shape):
    # Two fan interiors are free to lift independently. A rigid detail joins
    # one rim to the third panel; a seam then couples both fan boundaries.
    fan = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    faces = np.vstack([fan, fan + 5, [10, 11, 12]])
    separate = shape.translation_groups(faces, ())
    assert [g.tolist() for g in separate] == [[0, 1, 2, 3], [5, 6, 7, 8], [10, 11, 12]]
    for links in ([[1, 5], [7, 10]], [[10, 7], [5, 1]]):
        joined, = shape.translation_groups(faces[::-1], links)
        assert joined.tolist() == [0, 1, 2, 3, 5, 6, 7, 8, 10, 11, 12]


def test_branched_boundary_cannot_be_treated_as_an_unprotected_patch(shape):
    with pytest.raises(ValueError, match='boundaries'):
        shape.translation_groups(np.array([[0, 1, 2], [0, 3, 4]]), ())


def test_section_is_actual_surface_cut_not_flattened_ring(candidate_core):
    cut = import_module('.body_section', candidate_core.__package__).cut
    # The plane cuts each corner a quarter of the way up a sloping wall.
    corners = np.array([[1., 1], [-1., 1], [-1., -1], [1., -1]])
    points = np.vstack([np.column_stack((r * corners, z)) for r, z in (
        (2, [-1.5] * 4), (1, [.5, -.5, .5, -.5]), (2, [1.5] * 4))])
    faces = []
    for i in range(8):
        j = i // 4 * 4 + (i + 1) % 4
        faces.extend([(i, j, j + 4), (i, j + 4, i + 4)])
    result, residual = cut(points, np.array(faces), range(4, 8), 1e-6)
    np.testing.assert_allclose(result[:, 2], 0, atol=1e-12)
    assert residual == pytest.approx(.5) and np.max(abs(result[:, :2])) == pytest.approx(1.25)
    with pytest.raises(ValueError):
        cut(points, np.array(faces[2:]), range(4, 8), 1e-6)
