from math import cos, radians, sin, sqrt
from pathlib import Path
import runpy
import sys
from types import ModuleType

import numpy as np
import pytest


@pytest.fixture(scope="module")
def measure():
    source = Path(__file__).resolve().parents[1] / "elastic_fit"
    package = ModuleType("_ecf_attachment_metrics_test")
    package.__path__ = [str(source)]
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, package.__name__, package)
        try:
            yield runpy.run_path(
                str(source / "attachment_metrics.py"), run_name=f"{package.__name__}.attachment_metrics"
            )["measure"]
        finally:
            sys.modules.pop(f"{package.__name__}.attachment_motion", None)


@pytest.fixture
def attachment():
    # A centered support patch and two accessory triangles, all with global row IDs.
    before = np.array([
        (-2, -1, 0),
        (5, 7, 3),
        (2, -1, 0),
        (19, -23, 29),  # unrelated garment vertex
        (2, 1, 0),
        (8, 7, 3),
        (-2, 1, 0),
        (5, 11, 3),
        (0, 0, 0),
        (5, 7, 5),
    ], dtype=np.float64)
    return before, np.array([8, 2, 6, 0, 4]), np.array([9, 5, 7, 1]), np.array([[7, 1, 9], [5, 1, 7]])


def _support_pose(before):
    # Cycle the axes for a 120-degree rotation about (1, 1, 1), away from the origin.
    pivot = np.array((7, -3, 11))
    return (before - pivot)[:, [2, 0, 1]] + pivot + (3, -4, 5)


def test_rigid_attachment_follows_support_without_error(measure, attachment):
    before, patch, rows, triangles = attachment
    after = _support_pose(before)
    after[3] = (-300, 400, 500)

    result = measure(before, after, patch, rows, triangles, 10.0)

    assert result["tracking_error_mm"] == pytest.approx(0, abs=1e-9)
    assert result["support_error_mm"] == pytest.approx(0, abs=1e-9)
    assert result["shape_error_mm"] == pytest.approx(0, abs=1e-9)
    assert result["rotation_error_deg"] == pytest.approx(0, abs=3e-6)


@pytest.mark.parametrize("turn_deg", [37, 179.999, 180])
def test_rotation_is_relative_to_support_even_with_a_different_axis_and_pivot(measure, attachment, turn_deg):
    before, patch, rows, triangles = attachment
    after = _support_pose(before)
    axis = np.array((2, -3, 6)) / 7
    pivot = (23, -15, 8)
    offset = after[rows] - pivot
    angle = radians(turn_deg)
    after[rows] = (
        pivot
        + offset * cos(angle)
        + np.cross(axis, offset) * sin(angle)
        + (offset @ axis)[:, None] * axis * (1 - cos(angle))
        + (2, 5, -3)
    )

    result = measure(before, after, patch, rows, triangles, 1.0)

    assert result["rotation_error_deg"] == pytest.approx(turn_deg, rel=0, abs=3e-6)
    assert result["shape_error_mm"] == pytest.approx(0, abs=1e-9)


@pytest.mark.parametrize("scale", [0.25, 10.0])
def test_support_and_accessory_strain_report_distinct_worst_distances_in_mm(measure, attachment, scale):
    before, patch, rows, triangles = attachment
    offset = (-4, 3, 2)
    after = before + offset
    after[patch] = before[patch] * (17 / 16, 15 / 16, 1) + offset
    after[rows] = after[1] + (before[rows] - before[1]) / 2 + (-3, -2, 0)

    result = measure(before, after, patch, rows, triangles, scale)

    # The support's symmetric stretch leaves the fitted rotation unchanged.
    assert result["support_error_mm"] == pytest.approx(scale * sqrt(5) / 16)
    # The worst accessory row (7) misses by (-3, -4, 0), not just the translation.
    assert result["tracking_error_mm"] == pytest.approx(scale * 5)
    # The closing edge of the second triangle contracts from 5 to 2.5.
    assert result["shape_error_mm"] == pytest.approx(scale * 2.5)
    assert result["rotation_error_deg"] == pytest.approx(0, abs=3e-6)


@pytest.mark.parametrize("stage", ["reference", "sample"])
@pytest.mark.parametrize("role", ["support", "accessory"])
def test_collinear_rows_cannot_determine_a_turn(measure, attachment, stage, role):
    before, patch, rows, triangles = attachment
    after = before.copy()
    points = before if stage == "reference" else after
    points[patch if role == "support" else rows, 1:] = 0

    with pytest.raises(ValueError):
        measure(before, after, patch, rows, triangles, 1.0)


def test_reflected_volumetric_support_cannot_supply_a_rigid_target(measure, attachment):
    before, patch, rows, triangles = attachment
    before[8, 2] = 1
    after = before.copy()
    after[patch, 0] *= -1

    with pytest.raises(ValueError):
        measure(before, after, patch, rows, triangles, 1.0)


def test_planar_accessory_reflection_is_a_proper_half_turn_in_3d(measure, attachment):
    before, patch, rows, triangles = attachment
    before[9] = (4, 8, 3)
    after = before.copy()
    after[rows, 0] = 10 - before[rows, 0]

    result = measure(before, after, patch, rows, triangles, 1.0)

    assert result["rotation_error_deg"] == pytest.approx(180, rel=0, abs=3e-6)
    assert result["shape_error_mm"] == pytest.approx(0, abs=1e-9)


def test_measure_accepts_read_only_inputs_without_changing_them(measure, attachment):
    before, patch, rows, triangles = attachment
    inputs = (before, _support_pose(before), patch, rows, triangles)
    snapshots = tuple(array.copy() for array in inputs)
    for array in inputs:
        array.setflags(write=False)

    measure(*inputs, 1.0)

    for array, snapshot in zip(inputs, snapshots):
        assert not array.flags.writeable
        np.testing.assert_array_equal(array, snapshot)
