"""Verify Elastic Clothing Fit models, proofs, generated inputs and offline Blender behavior."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from blender_outcome import evaluate_blender_output
from blender_runtime import blender_version, host_environment, offline_flags
from functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES
from verification_coverage import CLEARANCE_CASES, LEAN_EVIDENCE, MODEL_EVIDENCE, check_surface
from verification_report import Result, compare_trace, write_report
from verification_traces import PATHS, prepare_replay, read_replay
from verify_run_all_json import DEFAULT_REQUIRED_SUITES, verify_identity, verify_payload


ROOT = Path(__file__).resolve().parents[1]
BLENDER_ENTRY = ROOT / "tests" / "blender_suites" / "_offline_entry.py"
NATIVE = {
    "regions": ("check_regions.py", {
        "regional_cases": 18, "surface_checks": 13, "check_placement": 1, "check_opening_moves": 1, "check_wrap": 1,
        "check_strengths": 1, "check_local_construction": 1, "check_local_wrap": 1, "check_opening_flex": 1,
    }),
    "pose": ("check_pose.py", {
        "pose_diagnostics": 7, "posed_fits": 11, "pose_correctives": 6, "pose_guards": 8, "check_motion": 1, "check_bindings": 1,
    }),
    "controls": ("check_application.py", {"group_edits": 20, "reset": 6, "blockers": 10, "history": 2}),
    "fit": ("check_fit_contracts.py", {"prepared_fit": 2304, "fit_lifecycle": 625, "saved_rows": 18}),
    "geometry": ("check_geometry_tools.py", {
        "split_join": 8, "armature_merge": 32, "surface": 6, "collapsed_proxy": 3, "check_edit_isolation": 1,
        "_check_mask_binding": 1, "check_merge_bindings": 1, "_check_unsupported_donor_user": 2, "_check_deform_rebinding": 3,
        "_check_two_donor_skins": 1, "_check_existing_base_skin": 1,
    }),
    "avatar": ("check_avatar_tools.py", {
        "fit_slider": 1, "seam_and_custom_selection": 4, "reduction_modes": 5, "reduction_history": 2, "protected_vertices": 1,
        "shared_budget": 1, "reduction_collections": 1, "avatar_pose_cases": 1, "avatar_materials_cases": 1,
        "avatar_atlas_cases": 1, "avatar_mesh_cases": 1, "avatar_bones_cases": 1, "avatar_face_cases": 1,
        "avatar_repair_cases": 1, "avatar_import_cases": 1, "avatar_archive_cases": 1,
    }),
}
HOST = {
    "updater": ("check_update_attempts.py", "PASS: 12,870 schedules of 13 events."),
    "release": ("_check_release_contracts.py", "PASS: 2048 regression reports, 24 archive-note cases, 144 restart handoffs"),
}
MODELS = {
    "preview-model": "FitLifecycle",
    "fit-model": "FitPolicy",
    "controls-model": "ControlLifecycle",
    "pose-model": "PoseLifecycle",
    "mesh-model": "MeshLifecycle",
    "rig-model": "RigLifecycle",
    "avatar-model": "AvatarLifecycle",
    "session-model": "CommandSession",
    "backend-model": "BackendLifecycle",
    "release-model": "ReleaseGate",
    "update-model": "UpdateOwnership",
    "restart-model": "RestartHandoff",
    "scene-model": "SceneEdits",
    "apply-model": "ApplyRecovery",
    "install-model": "InstallTransaction",
    "recovery-model": "RestartRecovery",
    "binding-model": "BindingSafety",
    "review-model": "RegionReview",
    "edits-model": "AvatarEdits",
}
MEASUREMENTS = {
    "quality": ("check_fit_quality.py", "@@ECF_QUALITY@@ ", 5),
    "decimation": ("check_decimation.py", "@@ECF_DECIMATION@@ ", 3),
    "clearance": ("check_clearance.py", "@@ECF_CLEARANCE@@ ", 6),
    "trials": ("check_refinement.py", "@@ECF_TRIALS@@ ", 4),
}
CHECKS = (*MODELS, "lean", "properties", *NATIVE, *HOST, "host", "installation", *MEASUREMENTS, "blender-suites")
TOOLS = ROOT / ".venv" / "verification"
TLC_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_process(command: list[str], scratch: Path, logs: Path, name: str, *, env: dict[str, str] | None = None) -> str:
    if env is None and command[0] == sys.executable:
        env = host_environment()
    try:
        process = subprocess.run(
            command, cwd=scratch, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=CREATE_NO_WINDOW
        )
    except subprocess.TimeoutExpired as exc:
        partial = b"\n".join(output for output in (exc.stdout, exc.stderr) if output is not None)
        (logs / f"{name}.log").write_bytes(partial)
        raise RuntimeError(f"{name} timed out after 300 seconds:\n{partial[-3000:].decode(errors='replace')}") from exc
    output = process.stdout + process.stderr
    (logs / f"{name}.log").write_text(output, encoding="utf-8")
    if process.returncode:
        raise RuntimeError(f"{name} exited {process.returncode}:\n{output[-5000:]}")
    return output


def run_blender(blender: Path, script: str, scratch: Path, logs: Path, *, native_dir: Path | None = None) -> str:
    profile = scratch / Path(script).stem
    profile.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("BLENDER_", "PYTHON"))}
    env.update(TEMP=str(profile), TMP=str(profile), TMPDIR=str(profile), PYTHONDONTWRITEBYTECODE="1")
    for key in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
        path = profile / key.lower()
        path.mkdir()
        env[f"BLENDER_USER_{key}"] = str(path)
    command = [
        str(blender),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        *offline_flags(blender),
        "--threads",
        "2",
        "--python-exit-code",
        "1",
        "--python",
        str(BLENDER_ENTRY),
        "--",
        str(ROOT),
        script,
    ]
    if script in {entry[0] for entry in NATIVE.values()} or any(script == suite.script for suite in REQUIRED_SUITES):
        command.append("--observe-operators")
    if native_dir is not None:
        command.append(str(native_dir.resolve()))
    return run_process(command, profile, logs, Path(script).stem, env=env)


def _receipt(output, marker):
    records = [line.removeprefix(marker) for line in output.splitlines() if line.startswith(marker)]
    if len(records) != 1:
        raise RuntimeError(f"Expected exactly one {marker} result.")
    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError(f"Duplicate field in {marker} result.")
        return fields

    payload = json.loads(records[0], object_pairs_hook=unique_fields)
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid {marker} result.")
    return payload


def _record_operators(output, script, row):
    calls = _receipt(output, "@@ECF_OPERATORS@@ ")
    for name, outcomes in calls.items():
        if not isinstance(outcomes, dict) or not outcomes or any(type(count) is not int or count < 1 for count in outcomes.values()):
            raise ValueError(f"Invalid operator observations for {name} in {script}")
        row.operator_returns.setdefault(name, {})[script] = outcomes


def _model(name, scratch, logs, row):
    directory = ROOT / "tests" / "tla"
    for suffix in (".tla", ".cfg"):
        files = {path.stem for path in directory.glob("*" + suffix)}
        unmatched = files.symmetric_difference(MODELS.values())
        if unmatched:
            raise ValueError(f"Model registry and {suffix} files disagree: {sorted(unmatched)}")
    jar = Path(os.environ.get("TLA2TOOLS_JAR", Path(__file__).with_name("tla2tools.jar"))).resolve()
    if sha256(jar.read_bytes()).hexdigest() != TLC_SHA256:
        raise ValueError("Expected the official TLA+ tools v1.8.0 JAR. See TLA2TOOLS_JAR in the verification skill.")
    module = MODELS[name]
    work = scratch / module
    work.mkdir()
    for suffix in (".tla", ".cfg"):
        shutil.copyfile(directory / (module + suffix), work / (module + suffix))
    declarations = (work / (module + ".cfg")).read_text(encoding="utf-8").split()
    properties = [word for word in declarations[4:] if word not in {"INVARIANTS", "INVARIANT", "PROPERTIES", "PROPERTY"}]
    if set(MODELS) != MODEL_EVIDENCE.keys() or sorted(properties) != sorted(MODEL_EVIDENCE[name][1].split()):
        raise ValueError(f"Unmapped or missing model properties in {module}: {properties}")
    command = ["java", "-Xmx512m", "-XX:+UseParallelGC", "-cp", str(jar), "tlc2.TLC", "-workers", "1"]
    output = run_process([*command, "-config", module + ".cfg", module + ".tla"], work, logs, name)
    stats = re.search(r"([\d,]+) distinct states found, 0 states left on queue", output)
    if "Model checking completed. No error has been found." not in output or not stats:
        raise RuntimeError(f"TLC did not finish exploring {module}. See {name}.log.")
    if name in PATHS or name == "release-model":
        prepare_replay(work, module, name)
        # Replay terminates at the last requested state. The unrestricted run above checks deadlock.
        replay = run_process([*command, "-deadlock", "Replay.tla"], work, logs, name + "-replay")
        row.trace = read_replay(replay, name)
        if name == "release-model":
            row.notes.append("The JSON verifier agreed with TLC on 648 report cases.")
    return f"TLA+ · {module}: {stats[1]} distinct states"


def _lean(scratch, logs):
    # Elan resolves the toolchain from the working directory, not the source path.
    pin = (ROOT / "lean-toolchain").read_text(encoding="utf-8").strip()
    (scratch / "lean-toolchain").write_text(pin + "\n", encoding="utf-8")
    version = pin.removeprefix("leanprover/lean4:v")
    portable = TOOLS / f"lean-{version}-windows" / "bin" / "lean.exe"
    lean = os.environ.get("ECF_LEAN") or (str(portable) if portable.is_file() else shutil.which("lean"))
    if not lean:
        elan_bin = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan")) / "bin"
        lean = shutil.which("lean", path=str(elan_bin))
    if not lean:
        raise RuntimeError(f"Lean {version} not found. Install Elan or set ECF_LEAN to the Lean executable.")
    actual = run_process([lean, "--short-version"], scratch, logs, "lean-version").strip()
    if actual != version:
        raise RuntimeError(f"Expected Lean {version}, got {actual}. Check ECF_LEAN and PATH.")
    checker = ROOT / "tools" / "CheckProofs.lean"
    digest = sha256(checker.read_text(encoding="utf-8").encode()).hexdigest()
    if digest != checker.with_suffix(".sha256").read_text(encoding="ascii").split()[0]:
        raise RuntimeError("CheckProofs.lean differs from the reviewed checker. Sync the checker and its checksum.")
    output = run_process(
        [lean, "-DwarningAsError=true", "--run", str(checker), str(ROOT / "tests" / "lean"), str(ROOT)],
        scratch, logs, "lean",
    )
    groups = {f"tests/blender_suites/{script}": key for key, (script, _) in NATIVE.items()}
    groups.update({"tools/check_fit_properties.py": "properties", "tools/_check_release_contracts.py": "release",
                   "tests/blender_suites/suite_fit_pipeline.py": "blender-suites",
                   "tests/blender_suites/suite_mesh_tools.py": "blender-suites",
                   "tests/test_deformation.py": "host", "tests/test_fit_geometry.py": "host"})
    pending = {name: group for group, names in LEAN_EVIDENCE.items() for name in names.split()}
    for line in (ROOT / "tests/lean/contracts.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        module, names, _, _, test = (field.strip() for field in line.split("|"))
        for name in names.split():
            claim = f"{module}.{name}"
            if test not in groups or pending.pop(claim, None) != groups[test]:
                raise RuntimeError(f"{claim}: no matching regression group for {test}")
    if pending:
        raise RuntimeError(f"Missing Lean regression contracts: {sorted(pending)}")
    return "LEAN · " + ", ".join(line for line in output.splitlines() if line.endswith("public theorems"))


def _properties(directory, scratch, logs):
    command = [sys.executable, "-B", str(ROOT / "tools" / "check_fit_properties.py"), str(directory)]
    counts = _receipt(run_process(command, scratch, logs, "properties"), "@@ECF_PROPERTIES@@ ")
    if counts.keys() != {"falloff", "smoothing", "neighbors", "preview", "releases", "contacts"} or not all(type(n) is int and n > 0 for n in counts.values()):
        raise RuntimeError(f"Incomplete generated cases: {counts!r}")
    return f"GENERATED · {sum(counts.values()):,} cases: " + ", ".join(f"{n} {k}" for k, n in counts.items())


def _clearance_cases(output):
    for line in output.splitlines():
        if line.lstrip().startswith(("[SKIP]", "[FAIL]")):
            raise RuntimeError(f"Incomplete regions run: {line.strip()}")
    receipt = _receipt(output, "@@ECF_CLEARANCE_CASES@@ ")
    if receipt.keys() != {"passed"} or not isinstance(receipt["passed"], list):
        raise ValueError("Expected only completed clearance cases.")
    cases = {}
    for entry in receipt["passed"]:
        if not isinstance(entry, list) or len(entry) != 2 or not all(isinstance(s, str) for s in entry):
            raise ValueError(f"Invalid clearance case: {entry!r}")
        claim, case = entry
        if claim in cases or CLEARANCE_CASES.get(claim) != case:
            raise ValueError(f"Repeated or unexpected clearance case: {claim} / {case}")
        cases[claim] = case
    missing = CLEARANCE_CASES.keys() - cases.keys()
    if missing:
        raise ValueError(f"Missing clearance cases: {sorted(missing)}")
    return cases


def run_native(name: str, blender: Path, scratch: Path, logs: Path, native_dir: Path | None, row: Result) -> str:
    script, expected = NATIVE[name]
    output = run_blender(blender, script, scratch, logs, native_dir=native_dir if name == "regions" else None)
    counts = _receipt(output, "@@ECF_CONTRACTS@@ ")
    _record_operators(output, script, row)
    if name in ("fit", "controls", "pose"):
        row.trace = _receipt(output, "@@ECF_TRACE@@ ")["states"]
    if name == "controls":
        check_surface(_receipt(output, "@@ECF_SURFACE@@ "))
    if counts != expected or any(type(value) is not int for value in counts.values()):
        raise RuntimeError(f"Unexpected {name} contract counts: {counts!r}")
    if name == "regions":
        row.regressions = _clearance_cases(output)
        counts["named_clearance_cases"] = len(row.regressions)
    return "BOUNDED · " + ", ".join(f"{n:,} {key.replace('_', ' ')}" for key, n in counts.items())


def _metric_limits(name):
    if name == "decimation":
        return {f"{shape}_{mode}_{metric}": limit for shape in ("fold", "dimple", "broad")
                for mode in ("uniform", "motion") for metric, limit in (("rms", 0.1 if mode == "motion" else None), ("triangles", 300))}
    if name == "trials":
        limits = {"training_including_simulations": None}
        for method in ("geometric", "spring", "learned_spring"):
            limits[method + "_max_gap_shortfall"] = 0.001
            for metric in ("worst_panel_equilibrium_rms", "max_edge_distortion", "median_runtime"):
                limits[f"{method}_{metric}"] = None
        return limits
    if name == "clearance":
        limits = {}
        for case in ("panel_67", "panel_100", "bump"):
            for solver in ("classic", "constrained"):
                prefix = f"{case}_{solver}_"
                baseline = solver == "classic" and case != "panel_100"
                limits[prefix + "inside_area"] = limits[prefix + "max_depth"] = None if baseline else 0
                limits[prefix + "minimum_gap"] = None
                if solver == "constrained":
                    limits[prefix + "gap_shortfall"] = 0
                limits[prefix + "max_position_error"] = limits[prefix + "max_edge_distortion"] = 0.01
                for error in (("area_error", "depth_error") if baseline else ("gap_error",)):
                    limits[prefix + error] = 0.01
        return limits
    limits = {
        "max_penetration_depth": 0, "max_clearance_error": 0.5, "max_edge_distortion": 20, "inverted_or_collapsed_triangles": 0,
        "absolute_area_change": 5, "max_seam_separation": 0.01, "median_fit_runtime": None, "peak_traced_fit_memory": None,
    }
    for solver in ("classic", "constrained"):
        for key in ("position", "layer_gap", "strap_width"):
            limits[f"layered_{solver}_max_{key}_error"] = 0.01
        limits[f"folded_{solver}_max_position_error"] = 0.01
        limits[f"folded_{solver}_max_edge_distortion"] = 16.0
    return limits


def _measure(name, blender, scratch, logs, row, native_dir):
    script, marker, cases = MEASUREMENTS[name]
    output = run_blender(blender, script, scratch, logs, native_dir=native_dir if name == "clearance" else None)
    payload = _receipt(output, marker)
    metrics = payload.get("metrics")
    if not isinstance(metrics, list) or not isinstance(payload.get("scope"), str) or not payload["scope"].strip():
        raise ValueError("Missing measurement scope or metrics.")
    if type(payload.get("cases")) is not int or payload["cases"] != cases:
        raise ValueError("Missing garment measurements.")
    expected = _metric_limits(name)
    for item in metrics:
        key, value, limit = item["name"], item["value"], item["limit"]
        if not isinstance(item.get("unit"), str) or type(limit) is bool:
            raise ValueError(f"Invalid unit or limit: {item!r}")
        if key not in expected or type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid measurement: {item!r}")
        if expected.pop(key) != limit or (limit is not None and value > limit):
            raise ValueError(f"Outside fit limits: {item!r}")
    if expected:
        raise ValueError(f"Missing measurements: {sorted(expected)}")
    row.metrics = metrics
    if name == "decimation":
        values = {item["name"]: item["value"] for item in metrics}
        for shape, ratio in (("fold", 0.5), ("dimple", 0.5), ("broad", 0.95)):
            uniform, motion = (values[f"{shape}_{mode}_triangles"] for mode in ("uniform", "motion"))
            # A single interior collapse removes two triangles.
            if min(uniform, motion) < 298 or abs(uniform - motion) > 1:
                raise ValueError(f"{shape}: unmatched triangle budgets ({uniform} uniform, {motion} motion)")
            baseline, weighted = (values[f"{shape}_{mode}_rms"] for mode in ("uniform", "motion"))
            if weighted > ratio * baseline:
                raise ValueError(f"{shape}: motion RMS {weighted:g} mm exceeds {ratio:g} × uniform RMS {baseline:g} mm")
    return "MEASURED · " + payload["scope"]


def run_suites(blender: Path, scratch: Path, logs: Path, row: Result, native_dir: Path | None) -> str:
    passed = 0
    errors = []
    for suite in REQUIRED_SUITES:
        try:
            output = run_blender(blender, suite.script, scratch, logs, native_dir=native_dir)
            outcome = evaluate_blender_output(output, 0, script=suite.script)
            row.skips.extend(f"{suite.name}: {reason}" for reason in outcome.skip_reasons)
            if not outcome.completed:
                raise RuntimeError("Missing, duplicate or incorrect final checkpoint.")
            if not all(outcome.skip_reasons):
                raise RuntimeError("A skipped check has no reason.")
            if not outcome.ok:
                raise RuntimeError("\n".join(outcome.failures) or "No passing checks.")
            _record_operators(output, suite.script, row)
            passed += outcome.passed
            row.notes.append(f"{suite.name}: {outcome.passed} passed")
        except (OSError, RuntimeError) as exc:
            errors.append(f"{suite.name}: {exc}")
    if errors:
        raise RuntimeError("\n".join(errors))
    if passed < MINIMUM_TOTAL_CHECKS:
        raise RuntimeError(f"Functional suites reported {passed} checks, below the {MINIMUM_TOTAL_CHECKS} check floor.")
    return f"FUNCTIONAL · {passed} checks in {len(REQUIRED_SUITES)} offline source suites"


def _packaged_report(path, row, archive, blender, *, fresh=False):
    payload = json.loads(path.read_text(encoding="utf-8"))
    errors = verify_payload(payload, expected_suites=len(REQUIRED_SUITES), min_checks=MINIMUM_TOTAL_CHECKS, required_suite_names=DEFAULT_REQUIRED_SUITES)
    if errors:
        raise RuntimeError("\n".join(errors))
    if archive is None:
        raise ValueError("Use --archive with --functional-report.")
    if blender is None:
        raise ValueError("Select Blender to verify the report's Blender version.")
    verify_identity(payload, archive, ".".join(map(str, blender_version(blender))))
    for suite in payload["suites"]:
        row.notes.append(f"{suite['name']}: {suite['passed']} passed")
        row.skips.extend(f"{suite['name']}: {reason}" for reason in suite["skip_reasons"])
    source = "installed ZIP" if fresh else "supplied installed ZIP report (not rerun)"
    return f"FUNCTIONAL · {payload['total_passed']} checks in the {source}"


def _host_tests(logs, row):
    # Use the application test roster, not local-only agent tooling. The four
    # deployment scripts are Blender entry points excluded by tests/conftest.py.
    xml = logs / "host.xml"
    run_process([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests",
                 "--ignore-glob=tests/test_agent_cli*.py", f"--junitxml={xml}"], ROOT, logs, "host")
    try:
        cases = ElementTree.parse(xml).findall(".//testcase")
    except ElementTree.ParseError as exc:
        raise ValueError(f"Invalid pytest receipt: {exc}") from exc
    for case in cases:
        skip = case.find("skipped")
        if skip is not None:
            reason = (skip.get("message") or "").strip()
            if not reason:
                raise ValueError(f"{case.get('name')} skipped without a reason")
            row.skips.append(f"{case.get('name')}: {reason}")
    if len(cases) <= len(row.skips) or any(case.find("failure") is not None or case.find("error") is not None for case in cases):
        raise ValueError("The host test receipt contains failures or no passing tests.")
    return f"HOST · {len(cases) - len(row.skips)} Python tests passed"


def _installation(args, scratch, logs, row):
    import build_native
    import deploy

    archive = args.archive
    if archive is None:
        members = build_native.archive_members(args.native_dir, host_only=True)
        archive = deploy._build_zip(deploy._read_version() + "-local", native_members=members, output_dir=scratch)
    else:
        archive = Path(shutil.copyfile(archive, scratch / "candidate.zip"))
    target = ["--blender", str(args.blender), "--zip", str(archive.resolve())]
    output = run_process([sys.executable, "-B", str(ROOT / "tools/check_installed.py"), *target], scratch, logs, "installation")
    receipts = [line.removeprefix("PASS: ") for line in output.splitlines() if line.startswith("PASS: ")]
    expected = {f"{fault} library without a wheel selects Blender KDTree" for fault in ("missing", "corrupt", "incompatible")}
    expected.add("installed operators, settings, avatar skinning and packed textures")
    if len(receipts) != 5 or not receipts[0].startswith("Blender ") or set(receipts[1:]) != expected:
        raise RuntimeError("Missing installation or fallback results.")
    row.notes.extend(receipts)
    if not args.functional_report and (not args.check or "blender-suites" in args.check):
        report = logs / "installed-suites.json"
        run_process([sys.executable, "-B", str(ROOT / "tests/run_all.py"), *target, "--programmatic", "--json-out", str(report)],
                    scratch, logs, "installed-suites")
        row.notes.append(_packaged_report(report, row, archive, args.blender, fresh=True))
    if args.functional_report:
        args.archive = archive
    return f"INSTALLED · {archive.name} in disposable Blender profiles"


def _check(name, args, scratch, logs, row):
    if name == "host":
        return _host_tests(logs, row)
    if name in MODELS:
        return _model(name, scratch, logs, row)
    if name == "lean":
        return _lean(scratch, logs)
    if name == "properties":
        return _properties(args.native_dir.resolve(), scratch, logs)
    if name in HOST:
        filename, expected = HOST[name]
        output = run_process([sys.executable, "-B", str(ROOT / "tools" / filename)], scratch, logs, name)
        if not output.strip().startswith(expected):
            raise RuntimeError(f"Unexpected {name} result: {output.strip()!r}")
        if name == "updater":
            row.trace = _receipt(output, "@@ECF_TRACE@@ ")["states"]
        return f"BOUNDED · {output.splitlines()[0].removeprefix('PASS: ')}"
    if name == "blender-suites" and args.functional_report:
        return _packaged_report(args.functional_report, row, args.archive, args.blender)
    if args.blender is None:
        raise RuntimeError("Blender not found. Pass --blender with the path to an existing executable.")
    if name in NATIVE:
        return run_native(name, args.blender, scratch, logs, args.native_dir, row)
    if name == "installation":
        return _installation(args, scratch, logs, row)
    if name in MEASUREMENTS:
        return _measure(name, args.blender, scratch, logs, row, args.native_dir)
    return run_suites(args.blender, scratch, logs, row, args.native_dir)


def run_checks(args, scratch: Path, logs: Path) -> int:
    results = {}
    for name in CHECKS:
        row = results[name] = Result()
        if args.check and name not in args.check:
            print(f"NOT RUN {name}", flush=True)
            continue
        try:
            if args.blender and (name in NATIVE or name in MEASUREMENTS or name in {"installation", "blender-suites"}):
                row.notes.append("Blender " + ".".join(map(str, blender_version(args.blender))))
            row.detail = _check(name, args, scratch, logs, row)
            row.status = "Passed"
            for model, (implementation, *_) in PATHS.items():
                if name == implementation:
                    compare_trace(results, model, name)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            row.status = "Failed"
            row.detail = str(exc)
        print(f"{row.status} {name}: {row.detail}", file=sys.stderr if row.status == "Failed" else sys.stdout, flush=True)
        for note in row.notes + row.skips:
            print(f"  {note}", flush=True)
    passed = sum(row.status == "Passed" for row in results.values())
    selected = sum(row.status != "Not run" for row in results.values())
    print(f"Result: {passed}/{selected} selected groups passed.", flush=True)
    if args.log_dir:
        write_report(logs, results)
        print(f"Report: {logs / 'index.html'}")
    return int(passed != selected)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, help="Existing Blender executable. Defaults to BLENDER_PATH or blender on PATH.")
    parser.add_argument("--check", action="append", choices=CHECKS, help="Select one or more check groups. Default: all.")
    parser.add_argument("--models", action="store_true", help="Run all TLA+ models plus any explicitly selected checks.")
    parser.add_argument("--native-dir", type=Path, help="Trusted build_native.py output for Rust checks and offline Blender suites.")
    parser.add_argument("--archive", type=Path, help="Trusted add-on ZIP to test instead of building a temporary host ZIP.")
    parser.add_argument("--functional-report", type=Path, help="Validate a tests/run_all.py JSON receipt instead of rerunning source suites.")
    parser.add_argument("--log-dir", type=Path, help="New directory for HTML, JSON and logs. Full runs default to artifacts/verification/<UTC time>.")
    args = parser.parse_args()
    if args.functional_report and not args.archive:
        parser.error("Use --archive with --functional-report.")
    if args.models:
        args.check = [*MODELS, *(args.check or [])]
    if args.native_dir is None and (not args.check or {"properties", "installation"}.intersection(args.check)):
        args.native_dir = ROOT / "dist" / "native"
    fallback = os.environ.get("BLENDER_PATH") or shutil.which("blender")
    args.blender = args.blender.resolve() if args.blender else Path(fallback).resolve() if fallback else None
    if not args.check and not args.log_dir:
        args.log_dir = ROOT / "artifacts" / "verification" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with TemporaryDirectory(prefix="ecf-contracts-") as directory:
        scratch = Path(directory)
        logs = args.log_dir.resolve() if args.log_dir else scratch / "logs"
        try:
            logs.mkdir(parents=True)
        except OSError as exc:
            parser.error(f"Cannot create a new log directory: {exc}")
        return run_checks(args, scratch, logs)


if __name__ == "__main__":
    raise SystemExit(main())
