"""Indexed placement landmarks are independent of position and tessellation density."""

from pathlib import Path
from runpy import run_path

import numpy as np
import pytest


@pytest.fixture(scope='module')
def ordered_loop():
    return run_path(str(Path(__file__).resolve().parents[1] / 'elastic_fit' / 'opening_loops.py'))['ordered_loop']


# One side of the rectangular patch has a short segment (0, 4) and a
# subdivided incident triangle. Boundary winding is 0 -> 4 -> 1 -> 3 -> 2 -> 0.
_POINTS = np.array([(0, 0), (4, 0), (0, 3), (4, 3), (.04, 0), (2, 1), (.68, 1 / 3)])
_FACES = np.array([(0, 4, 6), (4, 5, 6), (5, 0, 6), (4, 1, 5), (1, 3, 5), (3, 2, 5), (2, 0, 5)], dtype=np.int32)
_RING = (0, 4, 1, 3, 2)


@pytest.mark.parametrize('selection', [(3,), (4, 2, 3, 1, 0)])
def test_garment_boundary_follows_winding_through_mixed_density(ordered_loop, selection):
    assert ordered_loop(_FACES, selection, boundary=True) == _RING
    # Flip all winding as for a mirrored mesh, and also reverse face storage order.
    assert ordered_loop(_FACES[::-1, ::-1], selection, boundary=True) == (0, 2, 3, 1, 4)


def test_body_loop_ignores_winding_and_allows_one_or_two_incident_faces(ordered_loop):
    faces = np.vstack((_FACES, [(0, 4, 7)]))
    assert ordered_loop(faces[::-1], [3, 1, 2, 4, 0], boundary=False) == (0, 2, 3, 1, 4)


def test_body_quad_uses_actual_edges_not_the_tessellation_diagonal_or_loose_edges(ordered_loop):
    faces = np.array([(0, 3, 2), (0, 2, 1)])
    edges = np.array([(3, 0), (2, 3), (2, 1), (1, 0), (1, 3)])
    rows = (3, 0, 2, 1)
    with pytest.raises(ValueError, match='without chords'):
        ordered_loop(faces, rows, boundary=False)
    # (0, 2) is a triangulation diagonal; (1, 3) has no incident face.
    assert ordered_loop(faces, rows, boundary=False, edges=edges) == (0, 1, 2, 3)


@pytest.mark.parametrize(('rows', 'boundary', 'message'), [
    ((), True, 'Select garment boundary'),
    ((0, 4), True, 'one seed or all vertices'),
    ((0, 4, 1), True, 'partial'),
    ((5,), True, 'not on an open garment boundary'),
    ((30,), True, 'not on an open garment boundary'),
    ((*_RING, 5), True, 'extra vertices'),
    ((0,), False, 'all vertices'),
    ((0, 4, 1), False, 'selected neighbors'),
    ((*_RING, 30), False, 'selected neighbors'),
    ((0.0,), True, 'integer vertex ID'),
    ((False,), True, 'integer vertex ID'),
    ((-1,), True, 'valid mesh vertex IDs'),
])
def test_missing_or_incomplete_selection_is_not_a_loop(ordered_loop, rows, boundary, message):
    with pytest.raises(ValueError, match=message):
        ordered_loop(_FACES, rows, boundary=boundary)


@pytest.mark.parametrize(('extra_faces', 'message'), [
    ([(0, 7, 8)], 'branches'),
    ([(0, 7, 8), (0, 8, 9), (0, 9, 7), (7, 9, 8)], 'disconnected face fans'),
    ([(0, 5, 7)], 'nonmanifold'),
    ([(0, 7, 7)], 'degenerate triangle'),
])
def test_garment_rejects_nonmanifold_fans_even_when_the_seed_is_elsewhere(ordered_loop, extra_faces, message):
    with pytest.raises(ValueError, match=message):
        ordered_loop(np.vstack((_FACES, extra_faces)), (3,), boundary=True)


def test_moving_patch_cannot_jump_between_closed_fans_at_an_interior_vertex():
    validate = run_path(str(Path(__file__).resolve().parents[1] / 'elastic_fit' / 'opening_loops.py'))['require_fabric_fans']
    # Two independently closed rings of faces meet only at vertex 5.
    pinched = np.vstack((_FACES, [(5, 7, 8), (5, 8, 9), (5, 9, 7)]))
    with pytest.raises(ValueError, match='disconnected face fans'):
        validate(pinched, [5], 10)


def test_garment_rejects_inconsistent_local_face_winding(ordered_loop):
    faces = np.vstack((_FACES[0, ::-1], _FACES[1:]))
    with pytest.raises(ValueError, match='inconsistently oriented'):
        ordered_loop(faces, _RING, boundary=True)


def test_body_rejects_an_edge_with_three_incident_faces(ordered_loop):
    faces = np.vstack((_FACES, [(4, 0, 7), (0, 4, 8)]))
    with pytest.raises(ValueError, match='more than two incident faces'):
        ordered_loop(faces, _RING, boundary=False)


@pytest.mark.parametrize('boundary', [True, False])
def test_coincident_indexed_loops_stay_separate(ordered_loop, boundary):
    # Duplicate the patch at exactly the same coordinates with separate IDs.
    points = np.vstack((_POINTS, _POINTS))
    offset = len(_POINTS)
    faces = np.vstack((_FACES, _FACES + offset))
    order = _RING if boundary else (0, 2, 3, 1, 4)
    first = ordered_loop(faces, _RING, boundary=boundary)
    second_rows = tuple(row + offset for row in _RING)
    second = ordered_loop(faces, second_rows, boundary=boundary)
    assert first == order
    assert second == tuple(row + offset for row in order)
    np.testing.assert_array_equal(points[list(first)], points[list(second)])
    with pytest.raises(ValueError, match='multiple loops'):
        ordered_loop(faces, _RING + second_rows, boundary=boundary)
    with pytest.raises(ValueError, match='partial|selected neighbors'):
        ordered_loop(faces, (*_RING[:-1], second_rows[-1]), boundary=boundary)
