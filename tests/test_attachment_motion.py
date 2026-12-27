from math import sqrt
from pathlib import Path
import runpy

import numpy as np
import pytest


@pytest.fixture(scope="module")
def transport():
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "attachment_motion.py"
    return runpy.run_path(str(source))["transport"]


@pytest.fixture
def attachment():
    # Interleave a support quad and its center with an accessory and an unrelated row.
    points = np.array([
        (-2, -1, 0),
        (0.25, 0.5, 2),
        (2, -1, 0),
        (19, -23, 29),
        (2, 1, 0),
        (1.5, -0.25, 3),
        (-2, 1, 0),
        (-1, 0.75, 2.5),
        (0, 0, 0),
    ], dtype=np.float64)
    return points, np.array([0, 2, 4, 6, 8]), np.array([1, 5, 7])


def test_support_triangle_translates_accessory(transport, attachment):
    before, patch, accessory = attachment
    patch = patch[:3]
    offset = (3, -4, 5)
    after = before.copy()
    after[patch] += offset

    target, angle, residual = transport(before, after, patch, accessory)

    np.testing.assert_allclose(target, before[accessory] + offset, rtol=0, atol=1e-12)
    assert angle == pytest.approx(0, abs=1e-6)
    assert residual == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize("permute", [False, True], ids=["ordered", "permuted"])
def test_oblique_rotation_away_from_origin_preserves_input_order_and_data(
    transport, attachment, permute,
):
    local, patch, accessory = attachment
    # Lift the center so this patch spans three dimensions.
    local[patch[-1], 2] = 1
    pivot = (7, -3, 11)
    before = local + pivot
    # Cycling x -> y -> z -> x is a 120-degree rotation about (1, 1, 1).
    rotated = local[:, [2, 0, 1]] + pivot
    after = before.copy()
    after[patch] = rotated[patch]
    if permute:
        patch = patch[[2, 0, 4, 1, 3]]
        accessory = accessory[[2, 0, 1]]
    inputs = (before, after, patch, accessory)
    snapshots = tuple(array.copy() for array in inputs)
    expected = rotated[accessory]

    target, angle, residual = transport(*inputs)

    np.testing.assert_allclose(target, expected, rtol=0, atol=1e-12)
    assert angle == pytest.approx(120, abs=1e-6)
    assert residual == pytest.approx(0, abs=1e-12)
    for array, snapshot in zip(inputs, snapshots):
        np.testing.assert_array_equal(array, snapshot)


def test_mild_support_strain_translates_without_stretching_accessory(transport, attachment):
    before, patch, accessory = attachment
    offset = (-4, 3, 2)
    after = before.copy()
    after[patch] = before[patch] * (17 / 16, 15 / 16, 1) + offset
    # The symmetric stretch leaves the best-fit rotation at identity. Each
    # corner misses by (±2/16, ±1/16, 0); the center has zero error.
    expected_residual = sqrt(5) / 16

    target, angle, residual = transport(before, after, patch, accessory)

    np.testing.assert_allclose(target, before[accessory] + offset, rtol=0, atol=1e-12)
    assert angle == pytest.approx(0, abs=1e-6)
    assert residual == pytest.approx(expected_residual, abs=1e-12)


@pytest.mark.parametrize("stage", ["before", "after"])
@pytest.mark.parametrize("x_scale", [1, 0], ids=["collinear", "collapsed"])
def test_transport_refuses_degenerate_support_at_either_end(transport, attachment, stage, x_scale):
    before, patch, accessory = attachment
    after = before.copy()
    invalid = before if stage == "before" else after
    invalid[patch] *= (x_scale, 0, 0)

    with pytest.raises(ValueError):
        transport(before, after, patch, accessory)


def test_support_thinner_than_readback_uncertainty_cannot_determine_a_turn(transport, attachment):
    points, patch, accessory = attachment
    points[patch, 1] *= 1e-5
    with pytest.raises(ValueError, match="wider"):
        transport(points, points, patch, accessory, uncertainty=1e-4)


def test_transport_refuses_reflected_volumetric_support(transport, attachment):
    before, patch, accessory = attachment
    before[patch[-1], 2] = 1
    after = before.copy()
    # Flipping x reverses the signed volume of the raised center and three corners.
    after[patch, 0] *= -1

    with pytest.raises(ValueError):
        transport(before, after, patch, accessory)
