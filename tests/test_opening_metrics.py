from math import sqrt
from pathlib import Path
import runpy

import numpy as np
import pytest


@pytest.fixture(scope="module")
def measure():
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "opening_metrics.py"
    return runpy.run_path(str(source))["measure"]


def _ring(*xy):
    return np.array([(x, y, 0.0) for x, y in xy])


def _rectangle(x, y):
    return _ring((-x, -y), (x, -y), (x, y), (-x, y))


@pytest.mark.parametrize("scale", [0.25, 1.0, 10.0])
def test_irregular_opening_has_physical_dimensions_after_rigid_transform(measure, scale):
    # The 5-12-13 triangle has area 30, diameter 13, and its shortest
    # altitude (the minimum caliper width) is 60/13, not a box dimension.
    rim = _ring((0, 0), (12, 0), (0, 5))
    section = _rectangle(0.25, 0.25) + (4, 5 / 3, 0)
    rotation = np.array([[0.6, -0.48, 0.64], [0.8, 0.36, -0.48], [0, 0.8, 0.6]])
    origin = np.array([35, -70, 120])
    result = measure(scale * (rim @ rotation.T) + origin, scale * (section @ rotation.T) + origin)

    assert result["status"] == "VERIFIED"
    metrics = result["measurements"]
    assert metrics["contains"] is True
    assert metrics["width_mm"] == pytest.approx(scale * 60 / 13)
    assert metrics["diameter_mm"] == pytest.approx(scale * 13)
    assert metrics["area_mm2"] == pytest.approx(scale**2 * 30)


@pytest.mark.parametrize("z", [-6, 6])
def test_station_limit_measures_unsigned_axial_separation_not_total_offset(measure, z):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1) + (3, 4, z)

    accepted = measure(rim, section, station_mm=7)
    assert accepted["status"] == "VERIFIED"
    assert accepted["measurements"]["axial_mm"] == pytest.approx(6)
    assert accepted["measurements"]["transverse_mm"] == pytest.approx(5)
    assert measure(rim, section, station_mm=5)["status"] == "PLACEMENT_FAILED"
    assert measure(rim, section, station_mm=0)["status"] == "VERIFIED"


def test_tilt_limit_uses_the_acute_plane_angle_independent_of_section_winding(measure):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1)
    section[:, 1:] = section[:, 1, None] * (sqrt(0.5), sqrt(0.5))

    result = measure(rim, section[::-1], tilt_deg=50)
    assert result["status"] == "VERIFIED"
    assert result["measurements"]["tilt_deg"] == pytest.approx(45)
    assert measure(rim, section[::-1], tilt_deg=40)["status"] == "PLACEMENT_FAILED"
    assert measure(rim, section[::-1], tilt_deg=0)["status"] == "VERIFIED"


def test_loose_opening_fails_diameter_limit_even_when_section_is_inside(measure):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1)

    assert measure(rim, section, maximum_mm=26)["status"] == "VERIFIED"
    result = measure(rim, section, maximum_mm=25)
    assert result["status"] == "SHAPE_FAILED"
    assert result["measurements"]["contains"] is True
    assert result["measurements"]["diameter_mm"] == pytest.approx(sqrt(656))


def test_narrow_opening_fails_caliper_limit_even_when_section_is_inside(measure):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1)

    assert measure(rim, section, minimum_mm=15)["status"] == "VERIFIED"
    result = measure(rim, section, minimum_mm=17)
    assert result["status"] == "SHAPE_FAILED"
    assert result["measurements"]["contains"] is True
    assert result["measurements"]["width_mm"] == pytest.approx(16)


@pytest.mark.parametrize("offset", [9, 24], ids=["partly_enclosed", "different_limb"])
def test_matching_axial_station_does_not_establish_enclosure(measure, offset):
    result = measure(_rectangle(10, 8), _rectangle(2, 1) + (offset, 0, 0), station_mm=1)

    assert result["status"] == "PLACEMENT_FAILED"
    assert result["measurements"]["contains"] is False


def test_section_touching_the_opening_is_not_strictly_enclosed(measure):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1)

    assert measure(rim, section + (7, 0, 0))["status"] == "VERIFIED"
    result = measure(rim, section + (8, 0, 0))
    assert result["status"] != "VERIFIED"
    assert result.get("measurements", {}).get("contains") is not True


def test_notch_rejects_crossing_edges_even_when_every_section_vertex_is_inside(measure):
    # The 12-by-10 rim has a 2-by-5 notch from its top edge. Both horizontal
    # section edges cross that notch, although all four corners lie in the arms.
    rim = _ring((-6, -5), (6, -5), (6, 5), (1, 5), (1, 0), (-1, 0), (-1, 5), (-6, 5))
    enclosed = measure(rim, _rectangle(2, 1) + (0, -3, 0))
    assert enclosed["status"] == "VERIFIED"
    assert enclosed["measurements"]["area_mm2"] == pytest.approx(110)

    crossing = measure(rim, _rectangle(4, 1) + (0, 2, 0))
    assert crossing["status"] == "PLACEMENT_FAILED"
    assert crossing["measurements"]["contains"] is False


def test_edge_on_rim_collapses_in_projection_even_without_a_tilt_limit(measure):
    rim = _rectangle(10, 8)[:, [0, 2, 1]]
    result = measure(rim, _rectangle(2, 1))

    assert result["status"] == "SHAPE_FAILED"


def test_reference_rejects_opening_reversal_but_not_ring_start_or_section_winding(measure):
    reference = _ring((0, 0), (12, 0), (0, 5))
    rim = np.roll(reference, 1, axis=0)
    section = _rectangle(0.25, 0.25) + (4, 5 / 3, 0)

    assert measure(rim, section[::-1], reference=reference)["status"] == "VERIFIED"
    assert measure(rim[::-1], section, reference=reference)["status"] == "SHAPE_FAILED"


@pytest.mark.parametrize("role", ["rim", "section"])
def test_a_nonplanar_boundary_cannot_certify_placement(measure, role):
    rim = _rectangle(10, 8)
    section = _rectangle(2, 1)
    (rim if role == "rim" else section)[0, 2] = 3

    result = measure(rim, section)
    assert result["status"] != "VERIFIED"


def test_self_crossing_rim_cannot_certify_a_section_in_one_lobe(measure):
    # Unequal lobes give nonzero signed area; the section sits well inside the
    # upper lobe. Area and point-in-polygon alone cannot reject this rim.
    rim = _ring((-10, -8), (10, 8), (-10, 8), (8, -8))
    result = measure(rim, _rectangle(1, 1) + (0, 5, 0))

    assert result["status"] != "VERIFIED"


@pytest.mark.parametrize(
    "section",
    [_ring((-3, -2), (3, 2), (-3, 2), (2, -2)), _ring((-2, 0), (0, 0), (2, 0))],
    ids=["self_crossing", "collinear"],
)
def test_invalid_section_cannot_certify_placement_inside_a_valid_opening(measure, section):
    result = measure(_rectangle(10, 8), section)

    assert result["status"] != "VERIFIED"


@pytest.mark.parametrize("limits", [{"station_mm": -1}, {"minimum_mm": np.nan}, {"maximum_mm": np.inf}, {"tilt_deg": 91}])
def test_invalid_limits_do_not_fall_back_to_an_unlimited_check(measure, limits):
    with pytest.raises(ValueError):
        measure(_rectangle(10, 8), _rectangle(2, 1), **limits)


def test_measurement_never_writes_source_rows(measure):
    rim = _rectangle(10, 8)[::-1]
    section = _rectangle(2, 1)
    reference = _rectangle(10, 8)[::-1]
    inputs = (rim, section, reference)
    snapshots = [points.copy() for points in inputs]
    for points in inputs:
        points.flags.writeable = False

    assert measure(rim, section, reference=reference)["status"] == "VERIFIED"
    for points, before in zip(inputs, snapshots, strict=True):
        np.testing.assert_array_equal(points, before)
