from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest

from tools.material_budget import MaterialBudget
from tools.torso_prefit import Torso, directional_ratios, prefit


@pytest.fixture(scope="module")
def clearance():
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "clearance.py"
    return SimpleNamespace(**runpy.run_path(str(source)))


def test_contact_at_adjacent_float32_gaps_keeps_the_boundary_candidate(clearance):
    # Mesh samples immediately below, exactly at and immediately above a unit gap.
    # Promote the stored values before the tree search, as Surface does.
    heights = np.array([1 - 2.0**-24, 1, 1 + 2.0**-23], dtype=np.float32)
    obstacle = np.array([[[0., 0, 0], [2, 0, 0], [0, 2, 0]]])
    panels = np.repeat(obstacle, 3, axis=0)
    panels[:, :, 2] = heights[:, None]
    tree = clearance._bounds_tree(obstacle)
    candidates = clearance._pairs(tree, panels.min(axis=1) - 1, panels.max(axis=1) + 1)
    assert sorted(i for rows, _ in candidates for i in rows) == [0, 1], "The broad phase must keep the unit-gap boundary"

    # Equality must reach the narrow phase, but it needs no lift.
    body = np.repeat(obstacle, 3, axis=0)
    np.testing.assert_array_equal(
        clearance._close_pairs(panels, body, np.ones(3)), [True, False, False], err_msg="Only the sub-unit gap needs clearance repair"
    )
    normals = clearance._normals(body[:2])
    size, direction = clearance._face_shift(panels[:2], normals, body[:2], normals, np.ones(2))
    np.testing.assert_array_equal(size, [2.0**-24, 0])
    np.testing.assert_array_equal(direction[0], [0, 0, 1])


def _check_translated_gap(close_pairs):
    # At 2**40 the unit in the last place is 1/4096. Both heights are
    # exact, but projecting them separately onto the face normal (0,0,25)
    # rounds their difference from 25 to 32 such units. The true spacing
    # needs repair for a 9/8-unit margin but not at equality.
    unit = 2.0**-12
    body = np.array([[[0., 0, 0], [5, 0, 0], [0, 5, 0]]])
    body = np.repeat(body, 2, axis=0)
    panel = body + [0, 0, unit]
    margins = np.array([unit, 1.125 * unit])
    for shift in (0., 2.0**40):
        offset = [0, 0, shift]
        actual = close_pairs(panel + offset, body + offset, margins)
        np.testing.assert_array_equal(actual, [False, True], err_msg="A shared translation changed the submillimeter gap")


def test_world_translation_preserves_submillimeter_clearance(clearance):
    _check_translated_gap(clearance._close_pairs)


def test_material_lengths_distinguish_compression_from_a_fold(clearance):
    # The two grain directions are the diagonals, not the material basis axes.
    rest = np.array([[0., 0, 0], [2, 0, 0], [1, 1, 0]])
    faces = np.array([[0, 1, 2]])
    reflected = rest * [1, -1, 1] + [32, 2, 4]
    np.testing.assert_allclose(
        directional_ratios(rest, reflected, faces), [[1, 1]], rtol=1e-14, err_msg="Reflection must preserve both material lengths"
    )
    with pytest.raises(clearance.RepairRejected, match="fold"):
        clearance.check_deformation(rest[faces], reflected[faces], 0.25)

    sheared = np.array([[0., 0, 0], [2, 0.5, 0], [1.25, 1.25, 0]])
    np.testing.assert_allclose(directional_ratios(rest, sheared, faces), [[1.25, 0.75]], rtol=1e-14)


def test_material_budget_has_no_remaining_step_at_the_cap():
    rest = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
    budget = MaterialBudget(rest, np.array([[0, 1, 2]]))
    at_cap = rest.copy()
    at_cap[2, 1] = 1.25
    proposal = at_cap.copy()
    proposal[2, 1] = 3
    # Pinned corners leave no translation that could absorb more vertical motion.
    stored = budget.advance(at_cap, proposal, 0.25, fixed=[0, 1])
    np.testing.assert_array_equal(stored, at_cap)
    above = at_cap.copy()
    above[2, 1] = np.nextafter(np.float32(1.25), np.float32(2))
    with pytest.raises(ValueError, match="starting mesh"):
        budget.advance(above, rest, 0.25)


@pytest.mark.parametrize("size", [1e-120, 1e120, np.float32(1e-25), np.float32(1e25)])
def test_material_shape_does_not_depend_on_the_units(size):
    # The lengths along the two orthogonal edges change by 1/2 and 2.
    rest = np.array([[0, 0, 0], [size, 0, 0], [0, size, 0]], dtype=type(size))
    mapped = np.array([[0, 0, 0], [0, 0, size / 2], [2 * size, 0, 0]], dtype=type(size))
    np.testing.assert_allclose(directional_ratios(rest, mapped, np.array([[0, 1, 2]])), [[2, 0.5]], rtol=1e-14)


@pytest.mark.parametrize("height", [0., 1e-17, np.nan, np.inf])
def test_invalid_or_nearly_collinear_reference_cannot_certify_a_material_bound(height):
    rest = np.array([[0., 0, 0], [1, 0, 0], [0.5, height, 0]])
    with pytest.raises(ValueError, match="reference"):
        directional_ratios(rest, rest, np.array([[0, 1, 2]]))


def test_unrepresentable_material_gradient_rejects_before_comparing_the_budget():
    rest = np.array([[0., 0, 0], [1e-100, 0, 0], [0, 1e-100, 0]])
    mapped = np.array([[0., 0, 0], [1e300, 0, 0], [0, 1e300, 0]])
    with pytest.raises(ValueError, match="range"):
        directional_ratios(rest, mapped, np.array([[0, 1, 2]]))


def test_prefit_limits_shear_from_a_pinned_edge_and_preserves_height():
    rest = np.array([[0., 0, 0.5], [1, 0, 0.5], [0, 1, 0.5]])
    spans = np.full((len(Torso.levels), 2), 4.)
    source = Torso(np.zeros(3), np.array([0., 0, 1]), spans, np.zeros_like(spans))
    target = Torso(source.hip, source.axis, spans, source.centers + [0.5, 0])
    # Only the third corner moves. Across one unit of Y the allowed X
    # movement is 1/8, although the profile calls for a half-unit shift.
    stored = prefit(rest, np.array([[0, 1, 2]]), source, target, limit=0.125, fixed=[0, 1])
    np.testing.assert_array_equal(stored[:2], rest[:2])
    np.testing.assert_array_equal(stored[2, 1:], [1, 0.5])
    assert 0.125 - 1e-14 <= stored[2, 0] <= 0.125


def test_stage_keeps_the_remaining_budget_and_an_independent_translation():
    triangle = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
    rest = np.vstack([triangle, triangle + [0, 0, 2]])
    budget = MaterialBudget(rest, np.array([[0, 1, 2], [3, 4, 5]]))
    start = rest.copy()
    start[2, 1] = 1.0625
    goal = start.copy()
    goal[2, 1] = 16
    goal[3:] += [0, 0, 4]
    stored = budget.advance(start, goal, 0.1, fixed=[0, 1])
    # The float above 1 + 1/10 already exceeds the budget when measured from rest.
    assert 0.1 - 1e-14 <= stored[2, 1] - 1 <= 0.1
    np.testing.assert_array_equal(stored[:2], rest[:2])
    np.testing.assert_array_equal(stored[3:], goal[3:])
    np.testing.assert_array_equal(budget.advance(stored, stored, 0.1), stored)


def test_stage_reserves_rounding_room_for_shear_across_a_millimeter_seam():
    # Only the free edge moves in X. The short vertical textile direction
    # permits 0.1 mm of shear. X and Z use different coordinate spacings.
    rest = np.array([[0.105, 0., 0.2], [0.105, 0.21, 0.2], [0.105, 0., 0.201]])
    goal = rest.copy()
    goal[2, 0] += 0.1
    budget = MaterialBudget(rest, np.array([[0, 1, 2]]))
    stored = budget.advance(rest, goal, 0.1, fixed=[0, 1])
    shear = stored[2, 0] - rest[2, 0]
    assert 0.0001 - 1e-14 < shear <= 0.1 * (rest[2, 2] - rest[0, 2])


def test_stage_caps_an_oblique_grain_even_when_both_basis_directions_fit():
    # Moving both corners by 0.2 in Z gives a diagonal rise of 0.4
    # over sqrt(2), greater than a quarter even though each axis fits.
    rest = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
    goal = rest.copy()
    goal[1:, 2] = 0.2
    stored = MaterialBudget(rest, np.array([[0, 1, 2]])).advance(rest, goal, 0.25, fixed=[0])
    rise = stored[1, 2] + stored[2, 2]
    assert rise > 0
    assert rise <= 0.25 * np.sqrt(2), "The diagonal rise exceeds the material budget"


def test_stage_does_not_certify_a_translation_that_rounds_away_the_entire_triangle():
    rest = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
    budget = MaterialBudget(rest, np.array([[0, 1, 2]]))
    collapsed = rest + 2.0**60
    with pytest.raises(ValueError, match="starting mesh"):
        budget.advance(collapsed, rest, 0.25)
    with pytest.raises(ValueError, match="rounded stage"):
        budget.advance(rest, collapsed, 0.25)


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf])
def test_stage_rejects_nonfinite_points_even_on_loose_vertices_and_pins(invalid):
    rest = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    budget = MaterialBudget(rest, np.array([[0, 1, 2]]))
    bad = rest.copy()
    bad[3, 0] = invalid
    with pytest.raises(ValueError, match="finite"):
        budget.advance(rest, bad, 0.25, fixed=[3])
    with pytest.raises(ValueError, match="finite"):
        budget.advance(bad, rest, 0.25)


def test_clearance_rejects_nonfinite_limit_and_overflowed_edge_even_with_finite_area(clearance):
    triangle = np.array([[[0., 0, 0], [1e200, 0, 0], [0, 1e-200, 0]]])
    with pytest.raises(clearance.RepairRejected, match="edge lengths"):
        clearance.check_deformation(triangle, triangle, 0.125)
    regular = np.array([[[0., 0, 0], [1, 0, 0], [0, 1, 0]]])
    with pytest.raises(ValueError, match="Max Edge Change"):
        clearance.check_deformation(regular, regular * 2, np.nan)
