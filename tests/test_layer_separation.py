from importlib import import_module

import numpy as np
import pytest


_TRIANGLE = np.array([(0, 0, 0), (2, 0, 0), (0, 2, 0)], dtype=np.float64)
_TOLERANCE = 1e-9


@pytest.fixture(scope='module')
def layer_axes(candidate_core):
    return import_module('.candidate_path', candidate_core.__package__).layer_axes


def _mesh(*triangles):
    # Interleave vertices so face row IDs are not contiguous vertex triples.
    start = np.array(triangles, dtype=np.float64).transpose(1, 0, 2).reshape(-1, 3)
    faces = np.arange(len(start), dtype=np.int64).reshape(3, -1).T.copy()
    return start, faces


def _axes(layer_axes, start, faces, pairs, tolerance):
    inputs = (start, faces, pairs)
    originals = tuple(array.copy() for array in inputs)
    axes = layer_axes(start, faces, pairs, tolerance)
    for actual, original in zip(inputs, originals):
        np.testing.assert_array_equal(actual, original)
    return axes


def _assert_separates(layer_axes, start, faces, pairs, tolerance=_TOLERANCE):
    axes = _axes(layer_axes, start, faces, pairs, tolerance)
    assert isinstance(axes, np.ndarray)
    assert axes.shape == (len(pairs), 3)
    np.testing.assert_allclose(np.linalg.norm(axes, axis=1), np.ones(len(pairs)))
    for (first, second), axis in zip(pairs, axes):
        assert (start[faces[second]] @ axis).min() - (start[faces[first]] @ axis).max() > tolerance


def test_original_layer_axes_follow_face_pair_order_not_winding(layer_axes):
    higher = _TRIANGLE[::-1] + (0, 0, 0.25)
    # The coplanar pair has overlapping XY boxes but lies across x+y=2.5.
    across = [(2, 2, 0), (2, 1, 0), (1, 2, 0)]
    start, faces = _mesh(_TRIANGLE, higher, across)
    pairs = np.array([(2, 0), (0, 1), (1, 0)], dtype=np.int64)
    _assert_separates(layer_axes, start, faces, pairs)


def test_transformed_original_layers_separate_with_crossing_projected_edges(layer_axes):
    # In local XY the edges cross, but no vertex is inside the opposing triangle.
    lower = [(-3, -1, -2), (3, -1, -2), (0, 2, -2)]
    upper = [(-3, 1, 0), (3, 1, 0), (0, -2, 0)]
    start, faces = _mesh(lower, upper)
    rotation = np.array([(-10, 2, 11), (10, -5, 10), (5, 14, 2)]) / 15
    start = start @ rotation.T + (13, -7, 19)
    pairs = np.array([(0, 1)], dtype=np.int64)
    _assert_separates(layer_axes, start, faces, pairs)


@pytest.mark.parametrize('offset', [0.0625, 0.125, 0.25], ids=['below', 'equal', 'above'])
def test_original_layer_gap_must_exceed_tolerance(layer_axes, offset):
    # Identical XY footprints: the vertical offset is the maximal unit-axis gap.
    start, faces = _mesh(_TRIANGLE, _TRIANGLE + (0, 0, offset))
    pairs = np.array([(0, 1)], dtype=np.int64)
    tolerance = 0.125
    if offset > tolerance:
        _assert_separates(layer_axes, start, faces, pairs, tolerance)
    else:
        assert _axes(layer_axes, start, faces, pairs, tolerance) is None


@pytest.mark.parametrize('other', [
    [(0, 0, 0), (2, 0, 0), (0, -2, 0)],  # A coincident edge with distinct vertex IDs.
    [(1, 0.5, -1), (1, 0.5, 1), (1, 1.5, 0)],  # An edge pierces the interior at (1, 0.5, 0).
], ids=['touching-edge', 'intersecting-interior'])
def test_original_layer_contact_has_no_strict_separation(layer_axes, other):
    start, faces = _mesh(_TRIANGLE, other)
    pairs = np.array([(0, 1)], dtype=np.int64)
    assert _axes(layer_axes, start, faces, pairs, _TOLERANCE) is None


@pytest.mark.parametrize('pairs', [[(0, 1), (2, 0)], [(2, 0), (0, 1)]], ids=['invalid-last', 'invalid-first'])
def test_coincident_original_rows_reject_entire_layer_batch(layer_axes, pairs):
    start, faces = _mesh(_TRIANGLE, _TRIANGLE + (0, 0, 0.25), _TRIANGLE[::-1])
    assert _axes(layer_axes, start, faces, np.array(pairs, dtype=np.int64), _TOLERANCE) is None
