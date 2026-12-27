from pathlib import Path
import runpy

import pytest


@pytest.fixture(scope="module")
def proposals():
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "binding_policy.py"
    return runpy.run_path(str(source))["proposals"]


def test_proposals_follow_priority_and_use_normalized_support_rows(proposals):
    # A's support shares are 3/4 and 7/8, so the equal-row mean is 13/16.
    support = ({"A": 6.0, "B": 2.0}, {"A": 14.0, "B": 2.0})
    hardware = ({}, {"legacy": 0.5})
    mean = {"A": 0.8125, "B": 0.1875}

    candidates = proposals(support, hardware, nearest=(1, 0))

    assert list(candidates.items()) == [
        ("MINIMAL", (mean, {"legacy": 0.5})),
        ("SUPPORT", ({"A": 0.875, "B": 0.125}, {"A": 0.75, "B": 0.25})),
        ("RIGID", (mean, mean)),
        ("DOMINANT", ({"A": 1.0}, {"A": 1.0})),
    ]


def test_rigid_blends_disjoint_influences_without_guessing_correspondence(proposals):
    candidates = proposals(({"A": 2.0}, {"B": 8.0}), ({"legacy": 1.0}, {"legacy": 1.0}))

    assert candidates == {"RIGID": ({"A": 0.5, "B": 0.5}, {"A": 0.5, "B": 0.5})}


@pytest.mark.parametrize(
    ("support", "mean"),
    [
        (({"A": 3.0, "B": 1.0}, {"B": 1.0, "A": 1.0}), {"A": 0.625, "B": 0.375}),
        (({"A": 7.0, "B": 1.0}, {"A": 1.0, "B": 3.0}), {"A": 0.5625, "B": 0.4375}),
    ],
    ids=["one-row-tied", "different-row-majorities"],
)
def test_dominant_requires_the_same_strict_majority_on_every_support_row(proposals, support, mean):
    # Both means favor A, but neither establishes a strict majority on every row.
    assert proposals(support, ({"legacy": 1.0},)) == {"RIGID": (mean,)}


@pytest.mark.parametrize(
    ("hardware", "first_method"),
    [
        (({}, {}), "MINIMAL"),
        (({"legacy": 1.0}, {"legacy": 1.0}), "SUPPORT"),
    ],
    ids=["minimal-wins", "support-wins"],
)
def test_identical_edits_keep_first_applicable_method(proposals, hardware, first_method):
    candidates = proposals(({"A": 2.0}, {"A": 8.0}), hardware, nearest=(1, 0))

    assert candidates == {first_method: ({"A": 1.0}, {"A": 1.0})}


def test_unchanged_rows_do_not_produce_a_candidate_even_in_different_key_order(proposals):
    assert proposals(({"A": 2.0, "B": 2.0},), ({"B": 0.5, "A": 0.5},), nearest=(0,)) == {}


def test_lock_allows_minimal_fill_but_not_removal_from_weighted_hardware(proposals):
    candidates = proposals(({"A": 2.0},), ({}, {"locked": 0.75}), locked=("locked",), nearest=(0, 0))

    assert candidates == {"MINIMAL": ({"A": 1.0}, {"locked": 0.75})}


def test_lock_rejects_adding_weight_that_was_absent(proposals):
    assert proposals(({"locked": 1.0},), ({},), locked=("locked",), nearest=(0,)) == {}


def test_lock_allows_unlocked_changes_but_rejects_changing_locked_magnitude(proposals):
    support = ({"locked": 3.0, "B": 1.0},)
    hardware = ({"locked": 0.75, "legacy": 0.25},)

    assert proposals(support, hardware, locked=("locked",), nearest=(0,)) == {
        "SUPPORT": ({"locked": 0.75, "B": 0.25},),
    }


def test_proposals_leave_source_rows_unchanged_and_do_not_share_them(proposals):
    support = [{"A": 3.0, "B": 1.0}, {"A": 0.75, "B": 0.25}]
    hardware = [{}, {"legacy": 0.5}]

    candidates = proposals(support, hardware, nearest=(1, 0))
    candidates["MINIMAL"][1]["legacy"] = 1.0
    candidates["SUPPORT"][0]["A"] = 1.0

    assert support == [{"A": 3.0, "B": 1.0}, {"A": 0.75, "B": 0.25}]
    assert hardware == [{}, {"legacy": 0.5}]


@pytest.mark.parametrize("support", [(), ({"A": 1.0}, {})], ids=["no-support", "unweighted-support-row"])
def test_proposals_reject_unweighted_support(proposals, support):
    with pytest.raises(ValueError):
        proposals(support, ({},))


@pytest.mark.parametrize("weight", [-0.5, float("nan"), float("inf")], ids=["negative", "nan", "infinite"])
@pytest.mark.parametrize("side", ["support", "hardware"])
def test_proposals_reject_invalid_deform_weights(proposals, side, weight):
    support = ({"A": 1.0, "B": weight},) if side == "support" else ({"A": 1.0},)
    hardware = ({"A": 1.0, "B": weight},) if side == "hardware" else ({},)

    with pytest.raises(ValueError):
        proposals(support, hardware)
