from importlib import import_module
import json

import numpy as np
import pytest

from tests.test_candidates import _baseline, _box, _panels


@pytest.fixture(scope="module")
def generate(candidate_core):
    return import_module(f"{candidate_core.__package__}.proposals").generate


def _identity(result):
    identity = result["candidates"][0]
    assert identity["operation"] == "IDENTITY"
    assert identity["candidate_id"] == result["baseline_id"]
    assert identity["outcome"] == "NO_IMPROVEMENT"
    assert identity["changed_vertices"] == identity["coordinates"] == identity["resolved"] == []
    return identity


def _accepted(result):
    return [trial for trial in result["candidates"] if trial["outcome"] == "ACCEPTABLE"]


def _final(points, trial):
    final = points.copy()
    rows = trial["changed_vertices"]
    if rows:
        final[rows] = trial["coordinates"]
    return final


def test_preview_returns_distinct_repeatable_patches_without_moving_the_baseline(candidate_core, generate):
    points, faces = _panels(0.25, 2)
    original = points.copy()
    base = _baseline(candidate_core.Baseline, points, faces, target=(0, 1), allowed=range(6))

    first = generate(base)
    second = generate(base, revision=first["revision"])

    assert _identity(first)["remaining"] == [0]
    assert _identity(second) == _identity(first)
    assert second["revision"] == first["revision"]
    assert second["status"] == first["status"]
    by_id = {trial["candidate_id"]: trial for trial in first["candidates"]}
    assert 1 < len(first["candidates"]) == len(by_id) <= 7
    assert {trial["candidate_id"]: trial for trial in second["candidates"]} == by_id
    assert isinstance(first["skipped"], list)
    assert isinstance(first["truncated"], bool)
    json.dumps(first, allow_nan=False)
    for trial in first["candidates"]:
        assert trial["revision"] == first["revision"]
        assert trial["baseline_id"] == first["baseline_id"]
        assert trial["operation"] and trial["reasons"]
        rows, coordinates = trial["changed_vertices"], trial["coordinates"]
        assert isinstance(rows, list) and rows == sorted(set(rows))
        assert isinstance(coordinates, list) and len(coordinates) == len(rows)
        assert all(isinstance(xyz, list) and len(xyz) == 3 for xyz in coordinates)
        final = _final(original, trial)
        assert rows == np.flatnonzero(np.any(final != original, axis=1)).tolist()
    np.testing.assert_array_equal(base.points, original)
    np.testing.assert_array_equal(points, original)


def test_stale_revision_cannot_reuse_an_old_movement_permission(candidate_core, generate):
    points, faces = _panels(0.25)
    original = points.copy()
    former = _baseline(candidate_core.Baseline, points, faces, allowed=range(3))
    revision = generate(former)["revision"]
    current = _baseline(candidate_core.Baseline, points, faces, allowed=(1, 2))

    result = generate(current, revision=revision)

    assert result["status"] == "INCONCLUSIVE"
    assert result["candidates"] == []
    np.testing.assert_array_equal(current.points, original)
    np.testing.assert_array_equal(points, original)


def test_budget_one_keeps_the_unchanged_choice_and_marks_omitted_trials(candidate_core, generate):
    points, faces = _panels(0.25)
    base = _baseline(candidate_core.Baseline, points, faces, allowed=range(3))

    result = generate(base, budget=1)

    assert result["candidates"] == [_identity(result)]
    assert result["truncated"] is True


def test_repair_lifts_left_panel_above_one_mm_without_moving_the_clear_right_panel(candidate_core, generate):
    points, faces = _panels(0.25, 2)
    body_points, body_faces = _box()
    # The box top is z=0 and both panels are above its interior; z is the gap in meters.
    points *= 1e-3
    base = candidate_core.Baseline(body_points * 1e-3, body_faces, points, faces,
                                   minimum=1e-3, target=(0, 1), allowed=range(6))

    result = generate(base)

    assert _identity(result)["remaining"] == [0]
    accepted = _accepted(result)
    assert accepted
    for trial in accepted:
        assert trial["resolved"] == [0] and trial["remaining"] == []
        final = _final(points, trial)
        assert np.all(final[:3, 2] > 1e-3)
        np.testing.assert_array_equal(final[3:], points[3:])


@pytest.mark.parametrize("rules", [
    pytest.param(dict(allowed=(1, 2)), id="outside-allowed"),
    pytest.param(dict(allowed=range(3), frozen=(0,)), id="frozen"),
    pytest.param(dict(allowed=range(3), pinned=(0,)), id="pinned"),
    pytest.param(dict(allowed=range(3), preserved=(0,)), id="preserved"),
])
def test_proposals_do_not_move_excluded_vertices(candidate_core, generate, rules):
    points, faces = _panels(0.25)
    base = _baseline(candidate_core.Baseline, points, faces, **rules)

    result = generate(base)

    assert _identity(result)["remaining"] == [0]
    # The excluded corner remains 0.25 above the body, so no repair can clear the whole panel.
    assert not _accepted(result)
    assert all(0 not in trial["changed_vertices"] for trial in result["candidates"])


@pytest.mark.parametrize("role", ["seams", "together", "rigid"], ids=["seam", "move-together", "rigid"])
def test_repair_respects_construction_across_non_target_rows(candidate_core, generate, role):
    points, faces = _panels(0.25, 2, 2)
    group = tuple(range(6))
    if role == "seams":
        # Two unwelded triangles meet at one corner; the second fits beside the first.
        points[3:6] = points[0] + np.array([(0, 0, 0), (-1, 0, 0), (0, -1, 0)])
        group = (0, 3)
    # A joint upward translation can clear the target and satisfy each relationship.
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), allowed=range(6), **{role: (group,)})

    accepted = _accepted(generate(base))

    assert accepted
    for trial in accepted:
        assert trial["resolved"] == [0] and trial["remaining"] == []
        final = _final(points, trial)
        assert np.all(final[:3, 2] > 1)
        assert set(trial["changed_vertices"]).issubset(range(6))
        assert set(trial["changed_vertices"]).intersection((3, 4, 5))
        if role == "seams":
            np.testing.assert_allclose(final[0], final[3], rtol=0, atol=1e-10)
        elif role == "together":
            delta = final[:6] - points[:6]
            np.testing.assert_allclose(delta - delta[0], 0, rtol=0, atol=1e-10)
        else:
            # Pairwise lengths preserve the shape; a signed tetrahedron also rules out reflection.
            before_edges = points[:6, None] - points[None, :6]
            after_edges = final[:6, None] - final[None, :6]
            np.testing.assert_allclose(np.linalg.norm(after_edges, axis=2), np.linalg.norm(before_edges, axis=2), atol=1e-10)
            corners = [1, 2, 3]
            assert np.linalg.det(final[corners] - final[0]) == pytest.approx(7)


def test_near_threshold_does_not_certify_clearance_inside_the_precision_band(candidate_core, generate):
    tolerance = 1e-7
    points, faces = _panels(1 - 1e-8)
    base = _baseline(candidate_core.Baseline, points, faces, allowed=range(3), tolerance=tolerance)

    result = generate(base)

    assert _identity(result)["remaining"] == [0]
    assert result["status"] != "CLEAR"
    for trial in _accepted(result):
        assert np.all(_final(points, trial)[:, 2] > 1 + tolerance)


def test_body_gap_repair_does_not_pass_through_an_intervening_layer(candidate_core, generate):
    low, _ = _panels(0.25)
    layer = np.array([(-7, -7, 0.75), (7, -7, 0.75), (-7, 7, 0.75)])
    points = np.vstack((low, layer))
    faces = np.array([(0, 1, 2), (3, 4, 5)])
    # Neither endpoint needs to intersect the broad upper layer. Moving straight up to
    # the required body gap would still cross it and reverse the layer order.
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), allowed=range(3),
                     region=(3, 4, 5), regional=0.5, group="Outer layer")

    result = generate(base)

    assert _identity(result)["remaining"] == [0]
    assert not _accepted(result)
    assert result["status"] not in {"CLEAR", "ONE_FEASIBLE", "NEEDS_INTENT"}


def test_gap_only_mixed_region_uses_the_strictest_corner_requirement(candidate_core, generate):
    points, faces = _panels(1.5, 1.5)
    # Both panels clear the global gap 1; one corner raises the whole left triangle's requirement to 2.
    base = _baseline(candidate_core.Baseline, points, faces, target=(0, 1), allowed=range(6),
                     region=(0,), regional=2, group="Hem")

    result = generate(base)

    assert _identity(result)["remaining"] == [0]
    accepted = _accepted(result)
    assert accepted
    for trial in accepted:
        assert trial["resolved"] == [0] and trial["remaining"] == []
        final = _final(points, trial)
        assert np.all(final[:3, 2] > 2)
        np.testing.assert_array_equal(final[3:], points[3:])


def test_clear_target_does_not_trigger_repairs_on_an_unrelated_defect(candidate_core, generate):
    points, faces = _panels(2, 0.25)
    base = _baseline(candidate_core.Baseline, points, faces, target=(0,), allowed=range(6))

    result = generate(base)

    assert result["status"] == "CLEAR"
    assert _identity(result)["remaining"] == []
    assert not any(trial["changed_vertices"] for trial in result["candidates"])
