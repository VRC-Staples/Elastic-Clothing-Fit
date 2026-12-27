from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest


SOURCE = Path(__file__).resolve().parents[1] / "elastic_fit"


@pytest.fixture(scope="module")
def numeric():
    return SimpleNamespace(**runpy.run_path(str(SOURCE / "deformation.py")))


@pytest.fixture(scope="module")
def fit_groups():
    return SimpleNamespace(**runpy.run_path(str(SOURCE / "fit_groups.py")))


def settings(**changes):
    values = dict(
        fit_amount=0.5,
        offset=0.0,
        disp_smooth_passes=0,
        disp_smooth_threshold=1.0,
        disp_smooth_min=0.0,
        disp_smooth_max=1.0,
        follow_strength=0.0,
        follow_neighbors=2,
        fit_mode="FULL",
        offset_groups=[],
        exclusive_groups=[],
    )
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize("scale", [2.0**-60, 1, 2.0**60])
@pytest.mark.parametrize("bake", [False, True])
def test_body_alignment_preserves_world_points_in_reflected_sheared_frames(numeric, scale, bake):
    cloth = np.array([[0., -2, 0, 8], [4, 1, 0, -3], [0, 0, 0.25, 2], [0, 0, 0, 1]])
    body = np.array([[-1., 0, 0, 4], [0, 2, 0, 5], [0, 0, 0.5, 1], [0, 0, 0, 1]])
    cloth[:3] *= scale
    body[:3] *= scale
    local = numeric.body_to_clothing(cloth, body, bake=bake)
    # The origin maps to (4,5,1). A second sample maps to (2,3,3).
    origin = local @ [0, 0, 0, 1]
    sample = local @ [2, -1, 4, 1]
    np.testing.assert_array_equal((cloth @ origin)[:3], np.array([4, 5, 1]) * scale, err_msg="The aligned body origin moved in world space")
    np.testing.assert_array_equal(sample - origin, [-0.75, 1, 8, 0], err_msg="The local displacement lost the body scale")
    np.testing.assert_array_equal((cloth @ sample)[:3], np.array([2, 3, 3]) * scale)
    assert np.linalg.det(local[:3, :3]) < 0


@pytest.mark.parametrize("side", ["clothing", "body"])
@pytest.mark.parametrize("invalid", ["singular", "parallel", "nonfinite", "projective"])
def test_alignment_refuses_invalid_frames_before_building_the_surface(numeric, side, invalid):
    cloth, body = np.eye(4), np.eye(4)
    frame = cloth if side == "clothing" else body
    if invalid == "singular":
        frame[1, 1] = 0
    elif invalid == "parallel":
        frame[:3, 1] = [1, 1e-12, 0]
    elif invalid == "nonfinite":
        frame[1, 3] = np.nan
    else:
        frame[3, 2] = 0.01
    with pytest.raises(ValueError, match=side):
        numeric.body_to_clothing(cloth, body)


@pytest.mark.parametrize("column", [1, 3])
def test_baked_alignment_detects_a_lost_axis_or_shift_even_far_from_the_origin(numeric, column):
    # The two terms 3*(-32768/3) + 32768 cancel in X only before baking.
    cloth = np.eye(4)
    cloth[:2, :2] = [[3, 1], [0, 2.0**-15]]
    cloth[0, 3] = 2.0**30
    body = cloth.copy()
    body[:3, column] = [0, 1, 0] if column == 1 else [2.0**30, 1, 0]
    precise = numeric.body_to_clothing(cloth, body)
    np.testing.assert_allclose(precise[:2, column], [-32768 / 3, 32768], rtol=1e-15)
    with pytest.raises(ValueError, match="aligned"):
        numeric.body_to_clothing(cloth, body, bake=True)


def test_alignment_distinguishes_anisotropic_axes_from_an_unstorable_map(numeric):
    cloth = np.diag([2.0**-80, 1.0, 2.0**60, 1.0])
    np.testing.assert_array_equal(numeric.body_to_clothing(cloth, cloth, bake=True), np.eye(4))
    with pytest.raises(ValueError, match="range"):
        numeric.body_to_clothing(cloth, np.diag([2.0**60, 1, 1, 1]))


def test_proximity_clips_distant_samples_before_dividing_by_a_subnormal_span(numeric):
    step = float(np.nextafter(0., 1.))
    with np.errstate(over="raise", invalid="raise"):
        weights = numeric.compute_proximity_weights(np.array([0, step, step * 2, 1]), 0, step * 2, "LINEAR")
    np.testing.assert_array_equal(weights, [1, 0.5, 0, 0])


@pytest.mark.parametrize("bad", [np.nan, np.inf, -1.0])
def test_invalid_distances_do_not_silently_select_a_falloff_endpoint(numeric, bad):
    with pytest.raises(ValueError, match="distances"):
        numeric.compute_proximity_weights(np.array([bad]), 1, 0, "LINEAR")
    with pytest.raises(ValueError, match="thresholds"):
        numeric.compute_proximity_weights(np.array([0.0]), 0, bad, "ROOT")


def test_collapsed_proximity_compares_the_actual_threshold_to_stored_samples(numeric):
    samples = np.array([1, 1 + 2.0**-23], dtype=np.float32)
    threshold = 1 + 3 * 2.0**-25
    weights = numeric.compute_proximity_weights(samples, threshold, threshold, "LINEAR")
    np.testing.assert_array_equal(weights, [1, 0])


@pytest.mark.parametrize("initial", [False, True])
def test_smoothing_rejects_extrapolation_and_out_of_range_mesh_writes(numeric, initial):
    motion = np.array([[1., 0, 0], [0, 0, 0]])
    fit = numeric.PreparedFit(np.zeros_like(motion), motion, [0, 1], np.array([[0, 1]]), np.zeros_like(motion))
    with pytest.raises(ValueError, match="blends"):
        fit.evaluate(settings(disp_smooth_passes=1, disp_smooth_max=np.nextafter(1., 2.)), initial_fit=initial)
    with pytest.raises(ValueError, match="mesh range"):
        fit.evaluate(settings(fit_amount=2.0**128), initial_fit=initial)


def test_prepared_fit_reuses_follow_queries_until_count_or_backend_changes(numeric):
    class BatchTree:
        builds = queries = 0

        def __init__(self, points):
            type(self).builds += 1
            self.points = points

        def query(self, points, k):
            type(self).queries += 1
            distances = np.linalg.norm(points[:, None] - self.points, axis=2)
            rows = distances.argsort(axis=1)[:, :k]
            return np.take_along_axis(distances, rows, axis=1), rows

        @classmethod
        def work(cls):
            return cls.builds, cls.queries

    class OtherBatchTree(BatchTree):
        pass

    original = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    args = (original, np.array([[0.0, 0.0, 4.0], [0.0, 0.0, 8.0]]), [0, 1], np.empty((0, 2), dtype=np.int32), np.zeros((2, 3)))
    backend = BatchTree
    prepared = numeric.PreparedFit(*args, preserved_indices=[2], follow_backend=lambda: backend)

    full = settings(fit_amount=1.0, follow_strength=1.0, follow_neighbors=8)
    half = settings(fit_amount=0.5, follow_strength=0.5, follow_neighbors=2)
    one = settings(fit_amount=1.0, follow_strength=1.0, follow_neighbors=1)
    # At distances 1 and 3 the inverse-distance mean is (3*4 + 8)/4.
    assert prepared.evaluate(full)[2, 2] == pytest.approx(5.0)
    warm = backend.work()
    assert min(warm) > 0
    assert prepared.evaluate(half)[2, 2] == pytest.approx(1.25)
    assert backend.work() == warm, "Slider edits and equivalent neighbor limits must reuse the search"

    assert prepared.evaluate(one)[2, 2] == 4.0
    assert backend.builds == warm[0], "Changing the neighbor count need not rebuild the tree"
    backend = OtherBatchTree
    previous_queries = backend.queries
    assert prepared.evaluate(one)[2, 2] == 4.0
    assert backend.queries > previous_queries, "The replacement backend must supply its own neighbors"

    # The same fitted rows with a different preserved point have the opposite nearest neighbor.
    shifted = original.copy()
    shifted[2, 0] = 3.0
    other = numeric.PreparedFit(shifted, *args[1:], preserved_indices=[2], follow_backend=lambda: backend)
    np.testing.assert_array_equal(other.evaluate(one)[2], [3, 0, 8])
    warm = backend.work()
    np.testing.assert_array_equal(prepared.evaluate(one)[2], [1, 0, 4])
    assert backend.work() == warm, "A second Prepared fit must not evict the first fit's search"

    prepared.clear_follow_cache()
    assert prepared.evaluate(one)[2, 2] == 4.0
    assert backend.builds > warm[0] and backend.queries > warm[1], "A cold evaluation must rebuild the search"


def test_sparse_fitted_rows_scatter_to_their_vertices_without_mutating_inputs(numeric):
    original = np.arange(27, dtype=np.float64).reshape(9, 3)
    displacement = np.array([[2.0, 0.0, 0.0], [0.0, 4.0, 0.0]])
    prepared = numeric.PreparedFit(original, displacement, [7, 2], np.empty((0, 2), dtype=np.int32), np.zeros((2, 3)))
    result = prepared.evaluate(settings())
    np.testing.assert_array_equal(result[7], [22.0, 22.0, 23.0])
    np.testing.assert_array_equal(result[2], [6.0, 9.0, 8.0])
    untouched = [0, 1, 3, 4, 5, 6, 8]
    np.testing.assert_array_equal(result[untouched], original[untouched])
    np.testing.assert_array_equal(original, np.arange(27).reshape(9, 3))
    np.testing.assert_array_equal(displacement, [[2.0, 0.0, 0.0], [0.0, 4.0, 0.0]])
    np.testing.assert_array_equal(prepared.evaluate(settings(fit_amount=0.0)), original)


def test_smoothed_sparse_movement_tracks_vertex_ids_even_when_both_rows_move(numeric):
    original = np.arange(27, dtype=float).reshape(9, 3)
    movement = np.array([[8., 0, 0], [0., 4, 0]])
    edge = np.array([[2, 7]])
    p = settings(fit_amount=1., disp_smooth_passes=1, disp_smooth_min=0.25, disp_smooth_max=0.25)

    # Vertex 7 moves along X and 2 along Y. A quarter blend exchanges
    # exactly 2 units of X for 1 of Y, independent of row representation.
    expected = original.copy()
    expected[7] += [6, 1, 0]
    expected[2] += [2, 3, 0]
    for ids, rows in (([7, 2], movement), ([2, 7], movement[::-1])):
        fit = numeric.PreparedFit(original, rows, ids, edge, np.zeros_like(rows))
        np.testing.assert_array_equal(fit.evaluate(p, initial_fit=True), expected)
        # Warm edits must not return a cached final coordinate buffer.
        half = settings(fit_amount=0.5, disp_smooth_passes=1, disp_smooth_min=0.25, disp_smooth_max=0.25)
        np.testing.assert_array_equal(fit.evaluate(half), (expected + original) / 2)

    # Swapping IDs alone is well-formed but wrong for this known garment.
    swapped = numeric.PreparedFit(original, movement, [2, 7], edge, np.zeros_like(movement))
    mismatched = np.flatnonzero(np.any(swapped.evaluate(p) != expected, axis=1))
    np.testing.assert_array_equal(mismatched, [2, 7])


@pytest.mark.parametrize("fitted, preserved", [
    ([7, 7], []), ([7, 2], [0, 0]), ([7, 2], [2]), ([7, -1], []), ([7, 8], []),
    ([7, 2.5], []), ([True, 2], []), ([7, 2], [8]), ([7, 2], [False]),
])
def test_invalid_ids_cannot_alias_fitted_or_preserved_vertices(numeric, fitted, preserved):
    with pytest.raises(ValueError, match="indices|unique"):
        numeric.PreparedFit(np.zeros((8, 3)), np.ones((2, 3)), fitted, np.array([[2, 7]]), np.zeros((2, 3)), preserved)


@pytest.mark.parametrize("edges", [[[-1, 2]], [[2, 8]], [[2, 7, 1]], [[2.5, 7]]])
def test_invalid_mesh_edges_cannot_create_spurious_smoothing_neighbors(numeric, edges):
    with pytest.raises(ValueError, match="edges"):
        numeric.PreparedFit(np.zeros((8, 3)), np.ones((2, 3)), [7, 2], np.array(edges), np.zeros((2, 3)))


def test_sparse_falloff_cannot_broadcast_one_distance_or_weight_to_both_vertices(numeric):
    args = (np.zeros((8, 3)), np.ones((2, 3)), [7, 2], np.array([[2, 7]]), np.zeros((2, 3)))
    with pytest.raises(ValueError, match="Distance rows"):
        numeric.PreparedFit(*args, body_distances=np.array([0.5]))
    with pytest.raises(ValueError, match="Proximity weights"):
        numeric.PreparedFit(*args).evaluate(settings(), proximity_weights=np.array([0.5]))


def test_smoothing_reacts_to_changed_movement_normals_and_posed_panel_length(numeric):
    # A two-unit jump over a unit edge saturates the local ramp. The
    # mesh-wide ramp and the local ramp on a 20-unit edge are both zero.
    original = np.zeros((8, 3))
    original[2, 0] = 1
    movement = np.array([[0., 0, 0], [0., 0, 2]])
    normals = np.array([[0., 0, 1], [0., 0, 1]])
    p = settings(fit_amount=1., disp_smooth_passes=1, disp_smooth_threshold=2)
    args = (movement, [7, 2], np.array([[2, 7]]), normals)
    fit = numeric.PreparedFit(original, *args)
    np.testing.assert_array_equal(fit.evaluate(p)[[7, 2], 2], [2, 2])
    long = original.copy()
    long[2, 0] = 20
    for other in (numeric.PreparedFit(long, *args), numeric.PreparedFit(original, *args, pose=SimpleNamespace(positions=long))):
        np.testing.assert_array_equal(other.evaluate(p, posed=True)[[7, 2]], [[0, 0, 0], [20, 0, 2]])
    # Reversing outward normals reverses which endpoint may move.
    normals[:, 2] = -1
    np.testing.assert_array_equal(fit.evaluate(p)[[7, 2], 2], [0, 0])
    movement[:, 2] += 1
    np.testing.assert_array_equal(fit.evaluate(p)[[7, 2], 2], [1, 1])
    p.offset = 0.5
    np.testing.assert_array_equal(fit.evaluate(p)[[7, 2], 2], [0.5, 0.5])
    p.disp_smooth_threshold = 32
    np.testing.assert_array_equal(fit.evaluate(p)[[7, 2], 2], [0.5, 2.5])


def test_smoothing_keeps_isolated_vertices_and_does_not_borrow_another_session_topology(numeric):
    original = np.zeros((8, 3))
    displacement = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 8.0, 0.0]])
    p = settings(fit_amount=1.0, disp_smooth_passes=1, disp_smooth_min=0.5, disp_smooth_max=0.5)
    connected = numeric.PreparedFit(original, displacement, [7, 2, 5], np.array([[7, 2]], dtype=np.int32), np.zeros((3, 3)))
    isolated = numeric.PreparedFit(original, displacement, [7, 2, 5], np.empty((0, 2), dtype=np.int32), np.zeros((3, 3)))
    result = connected.evaluate(p)
    np.testing.assert_array_equal(result[[7, 2, 5]], [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 8.0, 0.0]])
    np.testing.assert_array_equal(isolated.evaluate(p)[[7, 2, 5]], displacement)
    np.testing.assert_array_equal(connected.evaluate(p), result)


@pytest.mark.parametrize(
    "passes, remaining",
    [
        (1, [0.75, 1.5, 1.5, 1.5, 1.5]),
        (2, [0.5625, 1.125, 1.125, 1.125, 1.125]),
    ],
)
def test_adaptive_smoothing_reclassifies_flat_ramp_and_sharp_edges_each_pass(numeric, passes, remaining):
    # Five independent pairs have median gap 2. Gaps 1 and 2 use 1/8,
    # 3 is halfway up the ramp (1/4), and 6 saturates (3/8). Each endpoint
    # closes its share of the gap. After one pass all pairs are flat.
    motion = np.zeros((10, 3))
    motion[1::2, 0] = [1, 2, 2, 3, 6]
    fit = numeric.PreparedFit(np.zeros_like(motion), motion, range(10), np.arange(10).reshape(-1, 2), np.zeros_like(motion))
    p = settings(fit_amount=1.0, disp_smooth_passes=passes, disp_smooth_min=0.125, disp_smooth_max=0.375)
    result = fit.evaluate(p)
    np.testing.assert_array_equal(result[1::2, 0] - result[::2, 0], remaining)
    np.testing.assert_array_equal(result[1::2] + result[::2], motion[1::2])


def test_smoothing_spreads_outward_wrap_across_short_edges_without_flattening_a_pleat(numeric):
    # Equal wrap differences across a fine fold and two broad panels.
    # Only the fold needs redistribution. Pulling its lower point back
    # toward its buried position would undo the wrap on a wider body.
    original = np.zeros((6, 3))
    original[1::2, 0] = [1, 20, 20]
    original[::2, 2] = -2
    movement = np.zeros_like(original)
    movement[::2, 2] = 2
    normals = np.tile([0., 0., 1.], (6, 1))
    original[2:4, 1] = 20
    original[4:, 1] = 40
    edges = np.array([[0, 1], [2, 3], [4, 5], [0, 2], [4, 2]])
    fit = numeric.PreparedFit(original, movement, range(6), edges, normals)
    p = settings(fit_amount=1, disp_smooth_passes=1, disp_smooth_threshold=2)
    result = fit.evaluate(p)
    np.testing.assert_allclose(result[:2], original[:2] + [0, 0, 2])
    np.testing.assert_allclose(result[2:], original[2:] + movement[2:])


def test_extra_smoothing_does_not_open_a_split_between_fine_and_coarse_panels(numeric):
    # Both cuts end at the same position and have the same wrap there.
    # Moving just the fine side toward its neighbor would leave a 2 mm gap.
    original = np.array([[-1., 0, -2], [0., 0, 0], [0., 0, 0], [20., 0, -2]]) * 0.001
    movement = np.zeros_like(original)
    movement[[0, 3], 2] = 0.002
    normals = np.tile([0., 0., 1.], (4, 1))
    fit = numeric.PreparedFit(original, movement, range(4), np.array([[0, 1], [3, 2]]), normals)
    for amount in (0.5, 1.0):
        result = fit.evaluate(settings(fit_amount=amount, disp_smooth_passes=1, disp_smooth_threshold=2))
        np.testing.assert_array_equal(result[1], result[2])
        np.testing.assert_allclose(result[[0, 3], 2], -0.002 * (1 - amount))


def test_smoothing_counts_repeated_edges_but_ignores_self_edges_and_nonfitted_endpoints(numeric):
    original = np.zeros((8, 3))
    original[0] = [20.0, 30.0, 40.0]
    displacement = np.array([[0.0, 0.0, 0.0], [6.0, 0.0, 0.0], [0.0, 12.0, 0.0], [0.0, 0.0, 18.0]])
    edges = np.array([[5, 7], [0, 2], [2, 7], [7, 2], [7, 7], [0, 3]], dtype=np.int32)
    original_edges = edges.copy()
    prepared = numeric.PreparedFit(original, displacement, [7, 2, 5, 1], edges, np.zeros((4, 3)))
    p = settings(fit_amount=1.0, disp_smooth_passes=1, disp_smooth_min=0.5, disp_smooth_max=0.5)
    result = prepared.evaluate(p)
    np.testing.assert_array_equal(result[[7, 2, 5, 1]], [[2.0, 2.0, 0.0], [3.0, 0.0, 0.0], [0.0, 6.0, 0.0], [0.0, 0.0, 18.0]])
    np.testing.assert_array_equal(result[[0, 3, 4, 6]], original[[0, 3, 4, 6]])
    np.testing.assert_array_equal(edges, original_edges)


def test_smoothing_retains_small_terms_when_neighbor_displacements_cancel(numeric):
    original = np.zeros((8, 3))
    displacement = np.array([[1e16, 0.0, 0.0], [-1e16, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0]])
    prepared = numeric.PreparedFit(original, displacement, [7, 2, 5, 1], np.array([[5, 1], [7, 1], [2, 1]], dtype=np.int32), np.zeros((4, 3)))
    p = settings(fit_amount=1.0, disp_smooth_passes=1, disp_smooth_min=1.0, disp_smooth_max=1.0)
    result = prepared.evaluate(p)
    np.testing.assert_array_equal(result[1], [1.0 / 3.0, 0.0, 0.0])
    np.testing.assert_array_equal(result[[7, 2, 5]], np.zeros((3, 3)))


def test_overlapping_offsets_accumulate_and_neutral_influence_changes_nothing(numeric):
    original = np.arange(27, dtype=np.float64).reshape(9, 3)
    groups = [SimpleNamespace(group_name="A", influence=100.0), SimpleNamespace(group_name="B", influence=100.0)]
    prepared = numeric.PreparedFit(
        original,
        np.zeros((2, 3)),
        [7, 2],
        np.empty((0, 2), dtype=np.int32),
        np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]),
        original_offset=0.25,
        offset_group_weights={"A": {7: 0.5}, "B": {7: 0.25}},
    )
    p = settings(offset=0.25, offset_groups=groups)
    np.testing.assert_array_equal(prepared.evaluate(p), original)
    groups[0].influence = 200.0
    groups[1].influence = 300.0
    result = prepared.evaluate(p)
    np.testing.assert_array_equal(result[7], [21.25, 22.0, 23.0], err_msg="The fitted vertex needs both group offsets")
    np.testing.assert_array_equal(result[[0, 1, 2, 3, 4, 5, 6, 8]], original[[0, 1, 2, 3, 4, 5, 6, 8]])


@pytest.mark.parametrize("group_offset", [False, True])
def test_initial_fit_preserves_float32_mesh_boundaries(numeric, group_offset):
    # This displacement is below half the float32 spacing at x=32.
    epsilon = 3 * 2.0**-21
    original = np.array([[32.0, 1.0, 0.0], [32.0, -1.0, 0.0]])
    groups = [SimpleNamespace(group_name="A", influence=200.0)] if group_offset else []
    prepared = numeric.PreparedFit(
        original,
        np.array([[epsilon, 0.0, 0.0], [epsilon, 0.0, 0.0]]),
        [0, 1],
        np.empty((0, 2), dtype=np.int32),
        np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]),
        original_offset=epsilon,
        offset_group_weights={"A": {0: 1.0, 1: 1.0}} if group_offset else {},
    )
    p = settings(fit_amount=1.0, offset=epsilon, offset_groups=groups)
    np.testing.assert_array_equal(prepared.evaluate(p, initial_fit=True), original)
    preview_x = 32.0 + epsilon * (2 if group_offset else 1)
    np.testing.assert_array_equal(prepared.evaluate(p)[:, 0], [preview_x, preview_x])


def test_smoothing_rounds_halfway_coordinates_only_on_initial_fit(numeric):
    # A half blend moves each endpoint half a float32 step. The two ties
    # round in opposite directions because the middle float has an odd mantissa.
    step = 2.0**-23
    original = np.array([[1.0, 0, 0], [1.0 + step, 1, 0]])
    prepared = numeric.PreparedFit(
        original, np.array([[0.0, 0, 0], [step, 0, 0]]), [0, 1], np.array([[0, 1]]), np.zeros((2, 3))
    )
    p = settings(fit_amount=1.0, disp_smooth_passes=1, disp_smooth_min=0.5, disp_smooth_max=0.5)
    np.testing.assert_array_equal(prepared.evaluate(p, initial_fit=True)[:, 0], [1.0, 1.0 + 2 * step])
    np.testing.assert_array_equal(prepared.evaluate(p)[:, 0], [1.0 + step / 2, 1.0 + 1.5 * step])


def test_proximity_uses_the_actual_span_even_across_two_float32_steps(numeric):
    start = 2.0**-10
    step = 2.0**-33
    distances = np.array([start, start + step, start + 2 * step], dtype=np.float32)
    end = float(distances[-1])
    weights = numeric.compute_proximity_weights(distances, start, end, "LINEAR")
    np.testing.assert_array_equal(weights, [1.0, 0.5, 0.0], err_msg="A thin positive span must keep its midpoint")
    # A slider change smaller than half a stored step collapses the ramp.
    collapsed = float(np.float32(start + step / 4))
    weights = numeric.compute_proximity_weights(distances, start, collapsed, "LINEAR")
    np.testing.assert_array_equal(weights, [1.0, 0.0, 0.0])


def test_replacing_offset_membership_discards_previous_scatter_targets(numeric):
    original = np.zeros((8, 3))
    prepared = numeric.PreparedFit(
        original,
        np.zeros((2, 3)),
        [7, 2],
        np.empty((0, 2), dtype=np.int32),
        np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]]),
        original_offset=0.25,
        offset_group_weights={"A": {7: 0.5}},
    )
    p = settings(offset=0.25, offset_groups=[SimpleNamespace(group_name="A", influence=200.0)])
    np.testing.assert_array_equal(prepared.evaluate(p)[[7, 2]], [[0.0, 0.125, 0.0], [0.0, 0.0, 0.0]])
    prepared.set_offset_weights({"A": {2: 0.75}})
    np.testing.assert_array_equal(prepared.evaluate(p)[[7, 2]], [[0.0, 0.0, 0.0], [0.0, 0.1875, 0.0]])
    prepared.set_offset_weights({})
    np.testing.assert_array_equal(prepared.evaluate(p), original)


@pytest.mark.parametrize(
    ("curve", "interior"),
    [
        ("LINEAR", [0.75, 0.5, 0.25]),
        ("SMOOTH", [0.84375, 0.5, 0.15625]),
        ("SHARP", [0.5625, 0.25, 0.0625]),
        ("ROOT", [0.8660254037844386, 0.7071067811865476, 0.5]),
    ],
)
@pytest.mark.parametrize("start, width", [(0.0, 1.0), (0.125, 2.0**-15)])
def test_proximity_endpoints_and_midpoint_have_independent_curve_expectations(numeric, curve, interior, start, width):
    distances = np.linspace(start, start + width, 5)
    weights = numeric.compute_proximity_weights(distances, start, start + width, curve)
    np.testing.assert_allclose(weights, [1.0, *interior, 0.0], rtol=0.0, atol=1e-15)


def test_proximity_weights_scale_fitted_displacement_not_the_original_coordinates(numeric):
    original = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]])
    prepared = numeric.PreparedFit(original, np.array([[0.0, 0.0, 4.0], [0.0, 0.0, 4.0]]), [2, 0], np.empty((0, 2), dtype=np.int32), np.zeros((2, 3)))
    result = prepared.evaluate(settings(), proximity_weights=np.array([0.5, 0.0]))
    np.testing.assert_array_equal(result, [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 10.0]])


@pytest.fixture
def proximity_case(numeric):
    memberships = {0: [(10, 1.0)], 7: [(10, 0.125)], 2: [(10, 0.9), (20, 0.01)], 8: [(20, 0.8)], 4: [(10, 0.0)]}
    cloth = SimpleNamespace(
        vertex_groups={"A": SimpleNamespace(index=10), "B": SimpleNamespace(index=20)},
        data=SimpleNamespace(
            vertices=[SimpleNamespace(index=vi, groups=[SimpleNamespace(group=g, weight=w) for g, w in groups]) for vi, groups in memberships.items()]
        ),
    )
    groups = [
        SimpleNamespace(group_name="A", proximity_mode="PRE_FIT", proximity_start=0.0, proximity_end=1.0, proximity_curve="SHARP"),
        SimpleNamespace(group_name="B", proximity_mode="PRE_FIT", proximity_start=0.0, proximity_end=1.0, proximity_curve="LINEAR"),
    ]
    original = np.zeros((9, 3))
    original[0] = [12.0, 13.0, 14.0]
    prepared = numeric.PreparedFit(
        original,
        np.array([[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 8.0], [8.0, 8.0, 8.0]]),
        [7, 2, 8, 4],
        np.empty((0, 2), dtype=np.int32),
        np.zeros((4, 3)),
        body_distances=np.array([0.25, 0.5, 0.75, 0.9]),
    )
    p = settings(
        use_proximity_falloff=True,
        use_proximity_group_tuning=True,
        proximity_groups=groups,
        proximity_mode="PRE_FIT",
        proximity_start=0.0,
        proximity_end=1.0,
        proximity_curve="LINEAR",
    )
    return cloth, p, prepared


def test_clearance_includes_preserved_and_frozen_corners_but_not_zero_weights(numeric, fit_groups):
    clearance = runpy.run_path(str(SOURCE / "clearance.py"))
    # Each island has two fitted rows. The remaining corners are preserved
    # (2), frozen (5), and a zero-weight control (8), respectively.
    prepared = numeric.PreparedFit(
        np.zeros((9, 3)), np.zeros((6, 3)), [0, 1, 3, 4, 6, 7],
        np.empty((0, 2), dtype=np.int32), np.zeros((6, 3)), preserved_indices=[2],
    )
    vertices = [SimpleNamespace(index=i, groups=[]) for i in range(9)]
    for index, weight in [(2, 0.125), (5, 1.0), (8, 0.0)]:
        vertices[index].groups.append(SimpleNamespace(group=10, weight=weight))
    vertices[8].groups.append(SimpleNamespace(group=11, weight=1.0))
    cloth = SimpleNamespace(vertex_groups={"Gap": SimpleNamespace(index=10)}, data=SimpleNamespace(vertices=vertices))
    region = fit_groups.group_indices(cloth, "Gap")
    faces = [[0, 1, 2], [3, 4, 5], [6, 7, 8]]
    margins = clearance["triangle_margins"](len(prepared.originals), faces, 0.001, region=region, region_clearance=0.004)
    np.testing.assert_array_equal(margins, [0.004, 0.004, 0.001])


def test_missing_or_unassigned_clearance_group_is_not_an_optional_override(fit_groups, proximity_case):
    cloth, _, _ = proximity_case
    with pytest.raises(ValueError, match="existing group"):
        fit_groups.group_indices(cloth, "Missing")
    cloth.vertex_groups["Empty"] = SimpleNamespace(index=30)
    with pytest.raises(ValueError, match="Assign vertices"):
        fit_groups.group_indices(cloth, "Empty")


@pytest.mark.parametrize("initial_fit", [False, True])
@pytest.mark.parametrize("reverse_groups", [False, True])
def test_proximity_groups_follow_sparse_rows_and_last_group_wins(proximity_case, fit_groups, initial_fit, reverse_groups):
    cloth, p, prepared = proximity_case
    if reverse_groups:
        p.proximity_groups.reverse()
    p.proximity_groups[:0] = [SimpleNamespace(group_name=" "), SimpleNamespace(group_name="Missing")]
    result = prepared.evaluate(p, fit_groups.prepare_groups(prepared, cloth, p, initial_fit=initial_fit), initial_fit=initial_fit)
    np.testing.assert_array_equal(result[[7, 2, 8, 4]], [[2.25, 0.0, 0.0], [0.0, 1.0 if reverse_groups else 2.0, 0.0], [0.0, 0.0, 1.0], [4.0, 4.0, 4.0]])
    np.testing.assert_array_equal(result[[0, 1, 3, 5, 6]], prepared.originals[[0, 1, 3, 5, 6]])


def test_proximity_group_removal_refreshes_weights_and_disabled_falloff_keeps_full_fit(proximity_case, fit_groups):
    cloth, p, prepared = proximity_case
    weights = fit_groups.prepare_groups(prepared, cloth, p)
    np.testing.assert_array_equal(prepared.evaluate(p, weights)[7], [2.25, 0.0, 0.0])
    p.proximity_groups.pop(0)
    refreshed = fit_groups.prepare_groups(prepared, cloth, p)
    np.testing.assert_array_equal(prepared.evaluate(p, refreshed)[7], [4.0, 0.0, 0.0])
    p.use_proximity_falloff = False
    disabled = fit_groups.prepare_groups(prepared, cloth, p)
    assert disabled is None
    np.testing.assert_array_equal(prepared.evaluate(p, disabled)[[7, 2, 8, 4]], [[4.0, 0.0, 0.0], [0.0, 4.0, 0.0], [0.0, 0.0, 4.0], [4.0, 4.0, 4.0]])
    p.use_proximity_falloff = True
    retained = fit_groups.prepare_groups(prepared, cloth, p)
    np.testing.assert_array_equal(prepared.evaluate(p, retained)[8], [0.0, 0.0, 1.0])


def test_first_preview_reads_current_membership_after_initial_fit(proximity_case, fit_groups):
    cloth, p, prepared = proximity_case
    initial = fit_groups.prepare_groups(prepared, cloth, p, initial_fit=True)
    np.testing.assert_array_equal(prepared.evaluate(p, initial)[7], [2.25, 0.0, 0.0])
    next(vertex for vertex in cloth.data.vertices if vertex.index == 7).groups.clear()
    preview = fit_groups.prepare_groups(prepared, cloth, p)
    np.testing.assert_array_equal(prepared.evaluate(p, preview)[7], [4.0, 0.0, 0.0])


@pytest.mark.parametrize("end, expected", [(1.0, 1.0), (2.0, 2.25)])
def test_membership_edit_refreshes_offsets_and_falloff_on_the_same_fitted_rows(numeric, fit_groups, proximity_case, end, expected):
    cloth, p, _ = proximity_case
    p.offset = 0.25
    p.offset_groups = [SimpleNamespace(group_name="A", influence=200)]
    prepared = numeric.PreparedFit(
        np.zeros((9, 3)),
        np.array([[8.0, 0.0, 0.0], [8.0, 0.0, 0.0]]),
        [7, 4],
        np.empty((0, 2), dtype=np.int32),
        np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]]),
        original_offset=p.offset,
        body_distances=np.array([0.25, 0.5]),
    )
    before = prepared.evaluate(p, fit_groups.prepare_groups(prepared, cloth, p))
    np.testing.assert_array_equal(before[[7, 4]], [[2.25, 0.03125, 0.0], [4.0, 0.0, 0.0]])
    for vertex in cloth.data.vertices:
        if vertex.index == 7:
            vertex.groups.clear()
        elif vertex.index == 4:
            vertex.groups[0].weight = 0.5
    p.proximity_groups[0].proximity_end = end
    after = prepared.evaluate(p, fit_groups.prepare_groups(prepared, cloth, p))
    np.testing.assert_array_equal(after[[7, 4]], [[4.0, 0.0, 0.0], [expected, 0.125, 0.0]])


@pytest.mark.parametrize("mode", ["FULL", "EXCLUSIVE"])
@pytest.mark.parametrize("initial_offset", [0.0, 0.005])
def test_group_influence_multiplies_live_offset_and_tracks_weight_edits(numeric, fit_groups, proximity_case, mode, initial_offset):
    cloth, p, _ = proximity_case
    p.use_proximity_falloff = False
    p.fit_mode = mode
    p.fit_amount = 1.0
    p.offset = initial_offset
    groups = p.exclusive_groups if mode == "EXCLUSIVE" else p.offset_groups
    groups.append(SimpleNamespace(group_name="A", influence=200))
    membership = next(vertex for vertex in cloth.data.vertices if vertex.index == 7).groups[0]
    membership.weight = 1.0
    prepared = numeric.PreparedFit(
        np.zeros((9, 3)),
        np.array([[initial_offset, 0.0, 0.0]]),
        [7],
        np.empty((0, 2), dtype=np.int32),
        np.array([[1.0, 0.0, 0.0]]),
        original_offset=initial_offset,
    )

    def gap(initial=False):
        weights = fit_groups.prepare_groups(prepared, cloth, p, initial_fit=initial)
        return prepared.evaluate(p, weights, initial_fit=initial)[7, 0]

    assert gap(initial=True) == pytest.approx(2 * initial_offset)
    p.offset = 0.002
    assert gap() == pytest.approx(0.004)
    membership.weight = 0.5
    assert gap() == pytest.approx(0.003)
    groups[0].influence = 0
    assert gap() == pytest.approx(0.001)
    p.offset = 0.0
    assert gap() == 0.0


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (0.5, 0.5, [1.0, 1.0, 0.0, 0.0]),
        (1.0, 0.5, [1.0, 1.0, 1.0, 0.0]),
    ],
)
def test_proximity_start_endpoint_takes_precedence_for_empty_or_reversed_intervals(numeric, start, end, expected):
    result = numeric.compute_proximity_weights(np.array([0.0, 0.5, 1.0, 2.0]), start, end, "LINEAR")
    np.testing.assert_array_equal(result, expected, err_msg="A nonpositive span must include the start endpoint")


def test_preparation_rejects_displacement_rows_that_do_not_match_fitted_vertices(numeric):
    with pytest.raises(ValueError, match="fitted"):
        numeric.PreparedFit(np.zeros((8, 3)), np.zeros((1, 3)), [7, 2], np.empty((0, 2), dtype=np.int32), np.zeros((2, 3)))
