"""Run offline numerical controls for Lean claims, not mutations of the proofs.

Each control must fail at its named numerical assertion. A collection failure,
exception, skip or unrelated assertion is not evidence that the test works.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
DEFORMATION = "elastic_fit/deformation.py"
MATERIAL = "tools/torso_prefit.py"
CLEARANCE = "elastic_fit/clearance.py"
ALIGNMENT = "tests/test_deformation.py::test_body_alignment_preserves_world_points_in_reflected_sheared_frames"
CONTACT = "tests/test_fit_geometry.py::test_contact_at_adjacent_float32_gaps_keeps_the_boundary_candidate"


class Mutation(NamedTuple):
    claim: str
    source: str
    original: str
    replacement: str
    test: str
    reason: str


CONTROLS = (
    Mutation(
        "Fitting.falloff_bounds", DEFORMATION,
        "t_arr /= end - start", "t_arr /= max(end - start, 1e-6)",
        "tests/test_deformation.py::test_proximity_uses_the_actual_span_even_across_two_float32_steps",
        "A thin positive span must keep its midpoint",
    ),
    Mutation(
        "Fitting.falloff_antitone", DEFORMATION,
        "np.where(distances <= start, 1.0, 0.0)", "np.where(distances < start, 1.0, 0.0)",
        "tests/test_deformation.py::test_proximity_start_endpoint_takes_precedence_for_empty_or_reversed_intervals",
        "A nonpositive span must include the start endpoint",
    ),
    Mutation(
        "Fitting.face_relaxation", "tools/material_budget.py",
        "for _ in range(4):", "for _ in range(0):",
        "tests/test_fit_geometry.py::test_face_relaxation_redistributes_motion_to_free_corners",
        "A face vote must redistribute motion to both free corners",
    ),
    Mutation(
        "Fitting.world_alignment", DEFORMATION,
        "rhs[:, 3] -= cloth[:3, 3]", "rhs[:, 3] += cloth[:3, 3]",
        ALIGNMENT, "The aligned body origin moved in world space",
    ),
    Mutation(
        "Fitting.displacement_transform", DEFORMATION,
        "rhs = body[:3].copy()", "rhs = body[:3].copy()\n    rhs[:, :3] /= np.linalg.norm(rhs[:, :3], axis=0)",
        ALIGNMENT, "The local displacement lost the body scale",
    ),
    Mutation(
        "Fitting.additive_offsets", DEFORMATION,
        "for group in groups:\n                name = group.group_name", "for group in groups[:1]:\n                name = group.group_name",
        "tests/test_deformation.py::test_overlapping_offsets_accumulate_and_neutral_influence_changes_nothing",
        "The fitted vertex needs both group offsets",
    ),
    Mutation(
        "Fitting.material_isometry", MATERIAL,
        "v -= u * self.projection", "v += u * self.projection",
        "tests/test_fit_geometry.py::test_material_lengths_distinguish_compression_from_a_fold",
        "Reflection must preserve both material lengths",
    ),
    Mutation(
        "Fitting.direction_bound", MATERIAL,
        "np.hypot(a - b, 2 * c)", "np.abs(a - b)",
        "tests/test_fit_geometry.py::test_stage_caps_an_oblique_grain_even_when_both_basis_directions_fit",
        "The diagonal rise exceeds the material budget",
    ),
    Mutation(
        "Clearance.axis_pruning", CLEARANCE,
        "lo[row] <= upper[node]", "lo[row] < upper[node]",
        CONTACT, "The broad phase must keep the unit-gap boundary",
    ),
    Mutation(
        "Clearance.recenter_distance", CLEARANCE,
        "origin = a[:, :1]", "origin = 0.",
        "tests/test_fit_geometry.py::test_world_translation_preserves_submillimeter_clearance",
        "A shared translation changed the submillimeter gap",
    ),
)


def _run(root, tests, mutation=None):
    # A fresh interpreter and no bytecode keep runpy and imported modules on
    # the same scratch revision, even when two edits have the same byte count.
    report = root / "results.xml"
    report.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=results.xml", *tests],
        cwd=root, env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
    )
    cases = ET.parse(report).findall(".//testcase") if report.exists() else []
    expected = {node.split("::")[1] for node in tests}
    observed = {case.attrib["name"].split("[")[0] for case in cases}
    valid = expected == observed and not any(case.find("error") is not None or case.find("skipped") is not None for case in cases)
    if mutation is None:
        valid = valid and result.returncode == 0 and all(case.find("failure") is None for case in cases)
        label = "Baseline"
    else:
        label = mutation.claim
        messages = [case.find("failure").get("message", "") if case.find("failure") is not None else "" for case in cases]
        valid = valid and result.returncode == 1 and all("AssertionError" in msg and mutation.reason in msg for msg in messages)
    if not valid:
        raise SystemExit(f"{label}: unexpected pytest outcome (exit {result.returncode})\n{result.stdout}")
    if mutation is None:
        print(f"Baseline: {len(cases)} passed", flush=True)
    else:
        print(f"Rejected {label} by {mutation.test} ({len(cases)}): {mutation.reason}", flush=True)


# A claim can share a numerical example without sharing its mutation.
# Blender, release and generated properties have separate execution receipts.
EXAMPLES = {
    "Fitting.mix_bounds Fitting.smoothing_stable": "tests/test_deformation.py::test_adaptive_smoothing_reclassifies_flat_ramp_and_sharp_edges_each_pass",
    "Fitting.falloff_bounds Fitting.falloff_antitone": "tests/test_deformation.py::test_proximity_endpoints_and_midpoint_have_independent_curve_expectations",
    "Fitting.neutral_influence": "tests/test_deformation.py::test_overlapping_offsets_accumulate_and_neutral_influence_changes_nothing",
    "Fitting.material_band Fitting.prefit_length": "tests/test_fit_geometry.py::test_prefit_limits_shear_from_a_pinned_edge_and_preserves_height",
    "Fitting.stage_bound": "tests/test_fit_geometry.py::test_stage_keeps_the_remaining_budget_and_an_independent_translation",
    "Fitting.budget_fraction": "tests/test_fit_geometry.py::test_material_budget_has_no_remaining_step_at_the_cap",
}


def _examples():
    examples = {name: [(None, test)] for names, test in EXAMPLES.items() for name in names.split()}
    for control in CONTROLS:
        examples.setdefault(control.claim, []).append((control.source, control.test))
    pending = set(examples)
    for line in (ROOT / "tests/lean/contracts.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        module, names, source, _, regression = (field.strip() for field in line.split("|"))
        if not regression.startswith("tests/test_"):
            continue
        for name in names.split():
            claim = f"{module}.{name}"
            if claim not in pending or any(
                test.split("::")[0] != regression or origin not in (None, source)
                for origin, test in examples[claim]
            ):
                raise SystemExit(f"{claim}: no matching host example for {source} and {regression}")
            pending.remove(claim)
    if pending:
        raise SystemExit(f"Missing host regression contracts: {sorted(pending)}")
    return tuple(dict.fromkeys(test for cases in examples.values() for _, test in cases))


def main():
    tests = _examples()
    files = {"pytest.ini", "tests/__init__.py", "tests/conftest.py", "tools/__init__.py"}
    files.update(node.split("::")[0] for node in tests)
    files.update(control.source for control in CONTROLS)
    with TemporaryDirectory(prefix="ecf-numerics-") as directory:
        root = Path(directory)
        for name in files:
            (root / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / name, root / name)
        _run(root, tests)
        for control in CONTROLS:
            path = root / control.source
            source = path.read_text(encoding="utf-8")
            if source.count(control.original) != 1:
                raise SystemExit(f"{control.claim}: expected one mutation site in {control.source}")
            path.write_text(source.replace(control.original, control.replacement), encoding="utf-8")
            _run(root, [control.test], control)
            path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
