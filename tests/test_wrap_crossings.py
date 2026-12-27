from itertools import chain, repeat
from pathlib import Path
import runpy

import numpy as np
import pytest


@pytest.fixture(scope='module')
def pairs():
    source = Path(__file__).resolve().parents[1] / 'elastic_fit' / 'wrap_crossings.py'
    return runpy.run_path(str(source))['pairs']


_PLANE = ((0, 0, 0), (4, 0, 0), (0, 4, 0))
_FACES = ((0, 1, 2), (3, 4, 5))
_POLYGONS = (81, 12)
_OVERLAPS = ((1, 1), (1, 0), (0, 1), (0, 0))


def _probe(x=1, y=1, low=-1, high=1, span=1):
    return ((x, y, low), (x, y, high), (x, y + span, high))


@pytest.mark.parametrize(('x', 'y', 'expected'), [
    (1, 1, {(12, 81)}),        # Pierces z=0 at (1, 1) and (1, 1.5).
    (2.5, 2.5, set()),         # Overlapping bounds, but x+y exceeds 4.
    (2, 2, set()),             # Only contact is on x+y=4, also a probe edge.
    (0, 4, set()),             # Vertex touch only.
])
def test_clip_probe_to_all_three_triangle_edges(pairs, x, y, expected):
    assert pairs(_PLANE + _probe(x, y), _FACES, _POLYGONS, _OVERLAPS) == expected


@pytest.mark.parametrize(('low', 'high', 'expected'), [
    (-2e-6, 2e-6, {(12, 81)}),
    (-1e-6, 2e-6, set()),      # Either endpoint at the margin is excluded.
    (-2e-6, 1e-6, set()),
    (-0.5e-6, 2e-6, set()),
    (0, 1, set()),             # Endpoint contact is not a crossing.
])
def test_both_endpoints_must_clear_plane_margin_in_metres(pairs, low, high, expected):
    assert pairs(_PLANE + _probe(low=low, high=high), _FACES, _POLYGONS, _OVERLAPS) == expected


@pytest.mark.parametrize(('x', 'expected'), [
    (2e-6, {(12, 81)}),
    (1e-6, set()),
    (0.5e-6, set()),
    (0, set()),
])
def test_intersection_must_clear_edge_margin_in_metres(pairs, x, expected):
    # Both piercings have signed distance x from the edge from (0, 4) to (0, 0).
    assert pairs(_PLANE + _probe(x=x), _FACES, _POLYGONS, _OVERLAPS) == expected


@pytest.mark.parametrize('z', [0, 0.5])
def test_coplanar_containment_and_parallel_faces_are_not_witnesses(pairs, z):
    other = ((1, 1, z), (2, 1, z), (1, 2, z))
    assert pairs(_PLANE + other, _FACES, _POLYGONS, _OVERLAPS) == set()


@pytest.mark.parametrize(('span', 'expected'), [(0, set()), (1e-9, {(12, 81)})])
def test_degenerate_source_cannot_witness_even_if_its_line_pierces(pairs, span, expected):
    assert pairs(_PLANE + _probe(span=span), _FACES, _POLYGONS, _OVERLAPS) == expected


def test_polygon_and_shared_index_filters_do_not_weld_coincident_coordinates(pairs):
    points = _PLANE + _probe()[:2] + (_PLANE[0],)
    assert pairs(points, _FACES, (81, 81), _OVERLAPS) == set()
    assert pairs(points, (_FACES[0], (3, 4, 0)), _POLYGONS, _OVERLAPS) == set()
    assert pairs(points, _FACES, _POLYGONS, _OVERLAPS) == {(12, 81)}


def test_only_candidate_polygon_ids_are_returned_once(pairs):
    scene = np.array(_PLANE + _probe())
    points = np.concatenate([scene + (8 * i, 0, 0) for i in range(4)])
    faces = np.arange(len(points)).reshape(-1, 3)
    polygons = (81, 12, 81, 12, 200, 12, 81, 300)
    # The fourth copy also crosses but is absent from the broad-phase candidates.
    candidates = chain(repeat((0, 0), 4097), ((1, 0), (2, 3), (5, 4), (0, 1), (4, 5), (3, 2), (0, 1)))
    assert pairs(points, faces, polygons, candidates) == {(12, 81), (12, 200)}


@pytest.mark.parametrize('swap', [False, True])
def test_witness_survives_row_and_corner_permutations(pairs, swap):
    # The plane can only meet the probe plane at its boundary (y=0 or y=3),
    # outside the probe section [1, 1.5]. Only the probe can witness the crossing.
    points = np.array(_PLANE + _probe())[:, [2, 0, 1]] + (7, -9, 4)
    vertex_order = [3, 0, 4, 1, 5, 2]
    faces = np.argsort(vertex_order)[np.array(_FACES)[:, [2, 1, 0]]]
    polygons = np.array(_POLYGONS)
    order = [1, 0] if swap else [0, 1]
    assert pairs(points[vertex_order], faces[order], polygons[order], reversed(_OVERLAPS)) == {(12, 81)}
