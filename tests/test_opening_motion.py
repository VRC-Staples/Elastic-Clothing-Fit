from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture(scope="module")
def motion():
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "opening_motion.py"
    return SimpleNamespace(**runpy.run_path(str(source)))


@pytest.mark.parametrize("reverse_edges", [False, True])
def test_cyclic_mesh_tapers_by_shortest_weighted_edge_path(motion, reverse_edges):
    points = np.array([
        (0, 0, 0), (0, 2, 0), (4, 0, 0), (7, 0, 0),
        (10, 0, 0), (12, 0, 0), (5.5, 0, 0), (8.5, 0, 0),
    ])
    edges = np.array([(0, 1), (1, 3), (0, 2), (2, 6), (6, 3), (3, 7), (7, 4), (4, 5)])
    if reverse_edges:
        edges = edges[::-1, ::-1]
    rim = np.array([0])
    offset = np.array([0.0, 3.0, 4.0])
    snapshots = [array.copy() for array in (points, edges, rim, offset)]

    rows, gains = motion.propose(points, edges, rim, offset, 10.0)

    # To row 3, the two-edge detour costs 2 + sqrt(53); the three-edge
    # straight path costs 7. A hop count or first-discovery path gives a different gain.
    # Rows 6 and 7 sit one quarter and three quarters into the taper.
    assert rows.dtype == np.dtype(np.intp)
    assert np.issubdtype(gains.dtype, np.floating)
    np.testing.assert_array_equal(rows, [0, 1, 2, 3, 6, 7])
    np.testing.assert_allclose(gains, [1, 1, 1, 0.5, 27 / 32, 5 / 32])
    for array, before in zip((points, edges, rim, offset), snapshots):
        np.testing.assert_array_equal(array, before)


def test_reach_does_not_cross_folds_or_coincident_disconnected_fabric(motion):
    points = np.array([(0, 0, 0), (3, 0, 0), (0, 0.125, 0), (0, 0, 0), (3, 0, 0)])
    edges = np.array([(0, 1), (1, 2), (3, 4)])

    rows, gains = motion.propose(points, edges, [0], (0, 1, 0), 5.0)

    # Row 2 is only 0.125 away in space, but over 6 away by the folded path.
    # Rows 3 and 4 coincide with reachable vertices without sharing their edges.
    np.testing.assert_array_equal(rows, [0, 1])
    np.testing.assert_allclose(gains, [1, 20 / 27])


@pytest.mark.parametrize("rim", [(0, 1), (1, 0)])
@pytest.mark.parametrize("reach, end_gain", [(5.0, 7 / 27), (15.0, 1.0)])
def test_each_rim_vertex_seeds_reach_on_rotated_isolated_sleeve(motion, rim, reach, end_gain):
    # Sleeve points lie along the world direction (0, 3/5, 4/5).
    # Each non-rim sleeve row is 4 units from its nearest rim vertex.
    station = np.array([0, 8, 4, -4, 12, -4])
    points = np.array([1.0, 2.0, 3.0]) + station[:, None] * (0, 0.6, 0.8)
    edges = np.array([(0, 2), (2, 1), (0, 3), (1, 4)], dtype=np.int32)

    rows, gains = motion.propose(points, edges, iter(rim), (5, 0, 0), reach)

    np.testing.assert_array_equal(rows, [0, 1, 2, 3, 4])
    np.testing.assert_allclose(gains, [1, 1, end_gain, end_gain, end_gain])


@pytest.mark.parametrize(("field", "invalid"), [
    pytest.param("points", [(0, 0), (1, 0)], id="point-shape"),
    pytest.param("points", [(0, 0, 0), (np.nan, 0, 0)], id="nonfinite-point"),
    pytest.param("edges", [0, 1], id="edge-shape"),
    pytest.param("edges", [(0.0, 1.0)], id="float-edge-indices"),
    pytest.param("edges", [(-1, 1)], id="negative-edge-index"),
    pytest.param("edges", [(0, 2)], id="edge-index-out-of-bounds"),
    pytest.param("rim", [], id="empty-rim"),
    pytest.param("rim", [0.5], id="fractional-rim-index"),
    pytest.param("rim", [-1], id="negative-rim-index"),
    pytest.param("rim", [2], id="rim-index-out-of-bounds"),
    pytest.param("offset", (0, 1), id="offset-shape"),
    pytest.param("offset", (0, 0, 0), id="zero-offset"),
    pytest.param("offset", (0, np.inf, 0), id="nonfinite-offset"),
    pytest.param("offset", (3, 4, 0), id="displacement-norm-exceeds-reach"),
    pytest.param("reach", 0, id="zero-reach"),
    pytest.param("reach", -1, id="negative-reach"),
    pytest.param("reach", np.inf, id="infinite-reach"),
    pytest.param("reach", np.nan, id="nan-reach"),
    pytest.param("reach", [4.0], id="nonscalar-reach"),
])
def test_invalid_proposal_is_rejected(motion, field, invalid):
    args = dict(
        points=np.array([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]),
        edges=np.array([(0, 1)]),
        rim=[0],
        offset=(0, 1, 0),
        reach=4.0,
    )
    args[field] = np.asarray(invalid) if field in ("points", "edges") else invalid
    with pytest.raises(ValueError):
        motion.propose(**args)


@pytest.mark.parametrize("axis", [(0, 6, 8), (0, -3, -4)])
def test_transverse_moves_toward_target_without_changing_axial_position(motion, axis):
    opening = (2, 10, -4)
    target = (7, 11, 14)

    delta = motion.transverse(opening, target, axis)

    # Target minus opening is (5, -8, 6) plus three times (0, 3, 4).
    np.testing.assert_allclose(delta, [5, -8, 6], atol=1e-12)


def test_transverse_is_zero_for_axial_separation_alone(motion):
    delta = motion.transverse((2, 10, -4), (2, 16, 4), (0, 3, 4))

    np.testing.assert_allclose(delta, [0, 0, 0], atol=1e-12)


@pytest.mark.parametrize("axis", [(0, 0, 0), (0, 1), (0, np.nan, 1)])
def test_invalid_axis_cannot_define_transverse_motion(motion, axis):
    with pytest.raises(ValueError):
        motion.transverse((0, 0, 0), (0, 1, 0), axis)
