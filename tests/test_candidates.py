import numpy as np
import pytest


@pytest.fixture(scope="module")
def baseline_type(candidate_core):
    return candidate_core.Baseline


def _box():
    # Outward-facing closed box; top is z=0 with its edges remote from the panels.
    return np.array([
        (-8, -8, -8), (8, -8, -8), (8, 8, -8), (-8, 8, -8),
        (-8, -8, 0), (8, -8, 0), (8, 8, 0), (-8, 8, 0),
    ], dtype=float), np.array([
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
        (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
    ])


def _panels(*heights):
    # Separate 2-by-2 right triangles. Above the box, each gap equals its z height.
    points = [(x + dx, -5 + dy, z) for x, z in zip((-6, -2, 2), heights)
              for dx, dy in ((0, 0), (2, 0), (0, 2))]
    return np.array(points, dtype=float), np.arange(len(points)).reshape(-1, 3)


def _baseline(baseline_type, points, faces, *, body=None, target=None, allowed=None, **rules):
    body_points, body_faces = _box() if body is None else body
    return baseline_type(
        body_points, body_faces, points, faces, minimum=1,
        target=range(len(faces)) if target is None else target,
        allowed=range(len(points)) if allowed is None else allowed, **rules,
    )


@pytest.mark.parametrize("start", [
    pytest.param([(-6, -5, -4), (-4, -5, -4), (-6, -3, -4)], id="contained"),
    pytest.param([(-16, -4, -2), (16, -4, -2), (0, 16, -2)], id="crossing-with-clear-corners"),
])
def test_resolves_body_defects_without_relying_on_corner_clearance(baseline_type, start):
    # The first triangle is far from the shell but inside it. The second has
    # exterior corners far from the shell but its interior crosses the shell.
    points = np.array(start, dtype=float)
    faces = np.array([(0, 1, 2)])
    baseline = _baseline(baseline_type, points, faces)
    candidate = points.copy()
    candidate[:, 2] = 2

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == "ACCEPTABLE"
    assert report["resolved"] == [0]
    assert report["remaining"] == report["introduced"] == []


@pytest.mark.parametrize("heights, outcome, changed, resolved, remaining, introduced", [
    ((2, 2, 2), "ACCEPTABLE", [0, 1, 2, 6, 7, 8], [0, 2], [], []),
    ((0.25, 2, 2), "IMPROVED_INCOMPLETE", [6, 7, 8], [2], [0], []),
    ((0.5, 2, 0.5), "NO_IMPROVEMENT", [0, 1, 2, 6, 7, 8], [], [0, 2], []),
    ((2, 0.25, 0.25), "REJECTED", list(range(6)), [0], [2], [1]),
    # Both requested repairs succeed, but moving the middle panel under the
    # minimum creates a new defect. A lower total is not enough.
    ((2, 0.25, 2), "REJECTED", list(range(9)), [0, 2], [], [1]),
])
def test_compares_triangle_rows_not_just_failure_counts(
    baseline_type, heights, outcome, changed, resolved, remaining, introduced,
):
    points, faces = _panels(0.25, 2, 0.25)
    baseline = _baseline(baseline_type, points, faces, target=(2, 0), allowed=range(8, -1, -1))
    candidate = points.copy()
    candidate[:, 2] = np.repeat(heights, 3)

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == outcome
    assert report["changed_vertices"] == changed
    assert report["outside_vertices"] == []
    assert report["resolved"] == resolved
    assert report["remaining"] == remaining
    assert report["introduced"] == introduced


@pytest.mark.parametrize("missing", ["revision", "face-rows", "finite-coordinates", "binding"])
def test_inconclusive_when_evaluation_cannot_be_bound(baseline_type, missing):
    points, faces = _panels(0.25, 2)
    candidate = points.copy()
    candidate[:3, 2] = 2
    candidate_faces = faces.copy()
    options = {}
    if missing == "revision":
        options["revision"] = "obsolete"
    elif missing == "face-rows":
        candidate_faces = candidate_faces[::-1].copy()
    elif missing == "finite-coordinates":
        candidate[0, 2] = np.nan
    baseline = _baseline(baseline_type, points, faces, unavailable=("binding",) if missing == "binding" else ())

    report = baseline.evaluate(candidate, candidate_faces, **options)

    assert report["outcome"] == "INCONCLUSIVE"
    assert report["reasons"]


@pytest.mark.parametrize("role, outcome", [
    ("outside", "REJECTED"), ("frozen", "REJECTED"), ("pinned", "REJECTED"),
    ("preserved", "INCONCLUSIVE"),  # Following can move preserved vertices, but no evidence was supplied.
])
def test_measured_repair_does_not_clear_protected_movement(baseline_type, role, outcome):
    points, faces = _panels(0.25)
    candidate = points + (0, 0, 1.75)
    rules = {"allowed": (1, 2)} if role == "outside" else {role: (0,)}
    baseline = _baseline(baseline_type, points, faces, **rules)

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == outcome
    assert report["reasons"]
    assert report["changed_vertices"] == [0, 1, 2]
    assert report["resolved"] == [0]
    assert report["remaining"] == report["introduced"] == []
    if role == "outside":
        assert report["outside_vertices"] == [0]


def test_existing_gap_failure_does_not_allow_new_containment_on_same_row(baseline_type):
    points, faces = _panels(0.25)
    baseline = _baseline(baseline_type, points, faces)
    candidate = points.copy()
    candidate[:, 2] = -2

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == []
    assert report["remaining"] == report["introduced"] == [0]


def test_clearing_body_does_not_allow_new_contact_between_panels(baseline_type):
    points, faces = _panels(0.25, 0.25)
    baseline = _baseline(baseline_type, points, faces)
    candidate = points + (0, 0, 1.75)
    candidate[3:, 0] -= 3  # The two coplanar triangles now overlap over a positive area.

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0, 1]
    assert report["remaining"] == report["introduced"] == []
    assert report["new_overlaps"] == [(0, 1)]


def test_a_changed_existing_contact_cannot_hide_behind_the_same_pair_id(baseline_type):
    points, faces = _panels(0.25, 0.25)
    points[3:, 0] -= 3
    base = _baseline(baseline_type, points, faces)
    together = points + (0, 0, 2)
    assert base.evaluate(together, faces)['outcome'] == 'ACCEPTABLE'
    together[3:, 0] -= 0.5
    changed = base.evaluate(together, faces)
    assert changed['outcome'] == 'INCONCLUSIVE'
    assert changed['before']['overlaps'] == changed['after']['overlaps'] == [(0, 1)]


def test_collapsing_a_panel_is_not_a_repair(baseline_type):
    points, faces = _panels(0.25)
    baseline = _baseline(baseline_type, points, faces)
    candidate = points + (0, 0, 1.75)
    candidate[2] = (candidate[0] + candidate[1]) / 2

    assert baseline.evaluate(candidate, faces)["outcome"] == "REJECTED"


def test_coincident_seam_endpoints_must_stay_connected(baseline_type):
    # Two triangles meet only at the marked corner; its vertex rows are distinct.
    points = np.array([
        (0, -3, 0.25), (-2, -3, 0.25), (0, -5, 0.25),
        (0, -3, 0.25), (2, -3, 0.25), (0, -1, 0.25),
    ])
    faces = np.array([(0, 1, 2), (3, 4, 5)])
    baseline = _baseline(baseline_type, points, faces, seams=((0, 3),))
    joined = points + (0, 0, 1.75)
    split = joined.copy()
    split[3:, 2] = 3

    assert baseline.evaluate(joined, faces)["outcome"] == "ACCEPTABLE"
    report = baseline.evaluate(split, faces)
    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0, 1]


def test_move_together_allows_translation_not_rotation(baseline_type):
    points, faces = _panels(0.25)
    baseline = _baseline(baseline_type, points, faces, together=((2, 0, 1),))
    translated = points + (0, 0, 1.75)
    # Quarter turn around vertex 0, keeping lengths, winding, and gap.
    rotated = np.array([(-6, -5, 2), (-6, -3, 2), (-8, -5, 2)], dtype=float)

    assert baseline.evaluate(translated, faces)["outcome"] == "ACCEPTABLE"
    report = baseline.evaluate(rotated, faces)
    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0]


def test_rigid_detail_allows_rotation_but_not_a_mirror(baseline_type):
    # Four noncoplanar points distinguish a mirror from a proper rigid motion.
    points = np.array([(-5, -4, 0.25), (-3, -4, 0.25), (-5, -2, 0.25), (-3, -2, 0.75)])
    faces = np.array([(0, 1, 2), (1, 3, 2)])
    baseline = _baseline(baseline_type, points, faces, rigid=((3, 1, 0, 2),))
    rotated = np.array([(-3, -4, 2), (-3, -2, 2), (-5, -4, 2), (-5, -2, 2.5)])
    mirrored = rotated.copy()
    mirrored[3, 2] = 1.5  # All six pair distances are unchanged, including both diagonals.

    assert baseline.evaluate(rotated, faces)["outcome"] == "ACCEPTABLE"
    report = baseline.evaluate(mirrored, faces)
    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0, 1]


def test_attachment_preserves_separation_without_welding_or_locking_direction(baseline_type):
    points, faces = _panels(0.25, 0.25)
    baseline = _baseline(baseline_type, points, faces, attachments=((0, 3),))
    swung = points + (0, 0, 1.75)
    swung[3:] += (-4, 4, 0)  # Endpoints go from (4, 0, 0) apart to (0, 4, 0).
    stretched = swung.copy()
    stretched[3:, 1] += 1  # Separation grows to 5; the panels themselves are unchanged.

    assert baseline.evaluate(swung, faces)["outcome"] == "ACCEPTABLE"
    report = baseline.evaluate(stretched, faces)
    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0, 1]


@pytest.mark.parametrize("reference", ["original", "prepared"])
def test_edge_allowance_is_cumulative_not_reset_by_current_fit(baseline_type, reference):
    rest, faces = _panels(0.25)
    current = rest.copy()
    current[1, 0] += 0.375
    baseline = _baseline(baseline_type, current, faces, edge_limit=0.25, **{reference: rest})
    within_budget = current + (0, 0, 1.75)
    over_budget = within_budget.copy()
    over_budget[1, 0] += 0.375
    # The edge goes 2 -> 2.375 -> 2.75: a <16% step but 37.5% cumulative stretch.

    assert baseline.evaluate(within_budget, faces)["outcome"] == "ACCEPTABLE"
    report = baseline.evaluate(over_budget, faces)
    assert report["outcome"] == "REJECTED"
    assert report["resolved"] == [0]


@pytest.mark.parametrize("regional, height, resolved, remaining", [
    pytest.param(2, 1.5, [1], [0, 2], id="stricter-regional-gap"),
    pytest.param(0.5, 0.75, [2], [0, 1], id="looser-regional-gap"),
])
def test_mixed_region_uses_strictest_corner_gap(baseline_type, regional, height, resolved, remaining):
    points, faces = _panels(0.25, 0.25, 0.25)
    # Panel 0 is mixed, 1 global only, and 2 regional only.
    baseline = _baseline(baseline_type, points, faces, region=(8, 6, 0, 7), regional=regional, group="Hem")
    candidate = points.copy()
    candidate[:, 2] = height

    report = baseline.evaluate(candidate, faces)

    assert report["outcome"] == "IMPROVED_INCOMPLETE"
    assert report["resolved"] == resolved
    assert report["remaining"] == remaining
    assert report["introduced"] == []


def test_ids_bind_geometry_and_evaluation_never_mutates_inputs(baseline_type):
    body_points, body_faces = _box()
    points, faces = _panels(0.25, 2)
    original, prepared = points.copy(), points.copy()
    candidate = points.copy()
    candidate[:3, 2] = 2
    candidate_faces = faces.copy()
    arrays = (body_points, body_faces, points, faces, original, prepared, candidate, candidate_faces)
    saved = tuple(array.copy() for array in arrays)
    baseline = _baseline(baseline_type, points, faces, body=(body_points, body_faces), original=original, prepared=prepared)

    first = baseline.evaluate(candidate, candidate_faces)
    higher = candidate.copy()
    higher[:3, 2] = 3
    second = baseline.evaluate(higher, candidate_faces)
    moved_body = _baseline(baseline_type, points, faces, body=(body_points - (0, 0, 0.5), body_faces))
    third = moved_body.evaluate(candidate, candidate_faces)

    assert isinstance(first, dict)
    assert all(report["outcome"] == "ACCEPTABLE" and report["resolved"] == [0]
               for report in (first, second, third))
    assert first["baseline_id"] == second["baseline_id"] != third["baseline_id"]
    assert len({report["candidate_id"] for report in (first, second, third)}) == 3
    assert baseline.evaluate(candidate.copy(), candidate_faces.copy()) == first
    for array, before in zip(arrays, saved):
        np.testing.assert_array_equal(array, before)


def test_alternatives_keep_intent_open_and_the_unchanged_option(candidate_core):
    points, faces = _panels(0.25, 2)
    base = _baseline(candidate_core.Baseline, points, faces, target=[0], allowed=range(3))
    left = points.copy()
    left[:3] += (-0.5, 0, 2)
    right = points.copy()
    right[:3] += (0.5, 0, 2)
    global_move = points + (0, 0, 2)
    identity, a, b, harmful = [base.evaluate(x, faces) for x in (points, left, right, global_move)]
    assert identity['outcome'] == 'NO_IMPROVEMENT'
    assert identity['candidate_id'] == identity['baseline_id']
    assert harmful['outcome'] == 'REJECTED' and harmful['outside_vertices'] == [3, 4, 5]
    assert candidate_core.alternatives([identity, harmful]) == dict(
        status='NONE_ESTABLISHED', feasible=[], unchanged=identity['baseline_id'])
    choices = candidate_core.alternatives([a, identity, b, harmful])
    assert choices['status'] == 'NEEDS_INTENT'
    assert choices == candidate_core.alternatives([harmful, b, a, identity, a])
    assert base.evaluate(left, faces) == a
    other = _baseline(candidate_core.Baseline, points, faces, target=[0], allowed=range(3), pinned=(2,))
    assert other.evaluate(right, faces, revision=base.revision)['outcome'] == 'INCONCLUSIVE'
    assert candidate_core.alternatives([a, other.evaluate(right, faces)])['status'] == 'INCONCLUSIVE'


def test_measured_follow_is_not_a_pin_or_permission_for_arbitrary_motion(baseline_type):
    points, faces = _panels(0.25)
    follow = points + (0, 0, 2)
    base = _baseline(baseline_type, points, faces, preserved=[2], follow_positions=follow)
    assert base.evaluate(follow, faces)['outcome'] == 'ACCEPTABLE'
    assert base.evaluate(follow + (0, 0, 1), faces)['outcome'] == 'REJECTED'


def test_clearance_roundoff_cannot_certify_an_improvement(baseline_type):
    points, faces = _panels(1 - 1e-8)
    base = _baseline(baseline_type, points, faces, tolerance=1e-7)
    assert base.evaluate(points + (0, 0, 2e-8), faces)['outcome'] == 'INCONCLUSIVE'
    assert base.evaluate(points + (0, 0, 0.125), faces)['outcome'] == 'ACCEPTABLE'


def test_translated_reflected_body_and_nonuniform_frame(baseline_type):
    points, faces = _panels(0.25)
    body, surface = _box()
    scale, offset = (-2, 0.5, 1), (2**27, -(2**24), 2**25)
    start = points * scale + offset
    base = _baseline(baseline_type, start, faces, body=(body * scale + offset, surface[:, ::-1]), maximum=1.5)
    seen = base.evaluate(start + (0, 0, 2), faces)
    assert seen['outcome'] == 'ACCEPTABLE' and seen['new_advisories'] == [0]
    assert seen['displacement'] == {'maximum': 2, 'rms': 2}
    assert seen['after']['distance_samples'] == ((0, 2.25), (1, 2.25), (2, 2.25))


def test_unchanged_contact_elsewhere_and_precision_are_local(baseline_type):
    points, faces = _panels(-0.5, -0.5)
    candidate = points.copy()
    candidate[:3, 2] = 2
    base = _baseline(baseline_type, points, faces, target=[0])
    result = base.evaluate(candidate, faces)
    assert result['outcome'] == 'ACCEPTABLE' and result['other_unresolved'] == [1]
    candidate[3:, 2] = -1
    deeper = base.evaluate(candidate, faces)
    assert deeper['outcome'] == 'REJECTED' and deeper['introduced'] == [1]
    points[:] = 0
    assert base.evaluate(candidate, faces) == deeper
    with pytest.raises(ValueError):
        base.points.flags.writeable = True
