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
from functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES
from verification_report import Result, write_report
from verify_run_all_json import DEFAULT_REQUIRED_SUITES, verify_payload


ROOT = Path(__file__).resolve().parents[1]
BLENDER_ENTRY = ROOT / "tests" / "blender_suites" / "_offline_entry.py"
NATIVE = {
    "controls": ("check_application.py", {"group_edits": 15, "reset": 6, "blockers": 8, "history": 2}),
    "fit": ("check_fit_contracts.py", {"prepared_fit": 2304, "fit_lifecycle": 625, "saved_rows": 18}),
    "geometry": ("check_geometry_tools.py", {"split_join": 8, "armature_merge": 32, "surface": 6, "collapsed_proxy": 3}),
}
HOST = {
    "updater": ("check_update_attempts.py", "PASS: 12,870 schedules of 13 events."),
    "release": ("_check_release_contracts.py", "PASS: 512 regression reports, 24 archive-note cases, 72 restart handoffs"),
}
MODELS = {"preview-model": "FitLifecycle", "update-model": "UpdateOwnership", "restart-model": "RestartHandoff"}
PROOFS = {
    "Application": ("partition_preserves_faces", "remove_group_row", "archive_bound"),
    "ProxyTransfer": ("aligned_transfer", "neighbor_bias"),
    "Fitting": (
        "normalized_bounds", "normalized_constant", "follow_bounds", "mix_bounds", "smoothing_stable",
        "falloff_bounds", "falloff_antitone", "neutral_influence", "additive_offsets",
        "world_alignment", "displacement_transform", "nearest_order",
    ),
}
CHECKS = (*MODELS, "lean", "properties", *NATIVE, *HOST, "host", "installation", "quality", "blender-suites")
TOOLS = ROOT / ".venv" / "verification"
TLC_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_process(command: list[str], scratch: Path, logs: Path, name: str, *, env: dict[str, str] | None = None) -> str:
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
        "--offline-mode",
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
    if native_dir is not None:
        command.append(str(native_dir.resolve()))
    return run_process(command, profile, logs, Path(script).stem, env=env)


def _receipt(output, marker):
    records = [line.removeprefix(marker) for line in output.splitlines() if line.startswith(marker)]
    if len(records) != 1:
        raise RuntimeError(f"Expected exactly one {marker} result.")
    payload = json.loads(records[0])
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid {marker} result.")
    return payload


def _model(name, scratch, logs):
    jar = Path(os.environ.get("TLA2TOOLS_JAR", TOOLS / "tla2tools.jar")).resolve()
    if sha256(jar.read_bytes()).hexdigest() != TLC_SHA256:
        raise ValueError("Expected the official TLA+ tools v1.8.0 JAR. See TLA2TOOLS_JAR in the verification skill.")
    module = MODELS[name]
    work = scratch / module
    work.mkdir()
    for suffix in (".tla", ".cfg"):
        shutil.copyfile(ROOT / "tests" / "tla" / (module + suffix), work / (module + suffix))
    command = ["java", "-Xmx512m", "-XX:+UseParallelGC", "-cp", str(jar), "tlc2.TLC", "-workers", "1", "-config", module + ".cfg", module + ".tla"]
    output = run_process(command, work, logs, name)
    stats = re.search(r"([\d,]+) distinct states found, 0 states left on queue", output)
    if "Model checking completed. No error has been found." not in output or not stats:
        raise RuntimeError(f"TLC did not finish exploring {module}. See {name}.log.")
    return f"TLA+ · {module}: {stats[1]} distinct states"


def _lean(scratch, logs):
    portable = TOOLS / "lean-4.24.0-windows" / "bin" / "lean.exe"
    lean = os.environ.get("ECF_LEAN") or (str(portable) if portable.is_file() else "lean")
    verified = []
    for module, theorems in PROOFS.items():
        # Ask Lean for the transitive axioms of each exported result. An empty
        # file, missing theorem or custom axiom must not count as a proof.
        source = (ROOT / "tests" / "lean" / f"{module}.lean").read_text(encoding="utf-8")
        names = [f"{module}.{t}" for t in theorems]
        file = scratch / f"{module}.lean"
        file.write_text(source + "\n" + "".join(f"#print axioms {n}\n" for n in names), encoding="utf-8")
        output = run_process([lean, "-DwarningAsError=true", file.name], scratch, logs, module)
        for name in names:
            deps = re.search(rf"'{re.escape(name)}' (?:does not depend on any axioms|depends on axioms:\s*\[([^\]]*)\])", output)
            if not deps or set((deps[1] or "").replace(",", " ").split()) - {"propext", "Classical.choice", "Quot.sound"}:
                raise RuntimeError(f"Missing proof or unexpected axioms for {name}. See {module}.log.")
        verified.append(f"{module}: {len(names)} theorems")
    return "LEAN · " + ", ".join(verified)


def _properties(directory, scratch, logs):
    command = [sys.executable, "-B", str(ROOT / "tools" / "check_fit_properties.py"), str(directory)]
    counts = _receipt(run_process(command, scratch, logs, "properties"), "@@ECF_PROPERTIES@@ ")
    if counts.keys() != {"falloff", "smoothing", "neighbors", "preview", "releases"} or not all(type(n) is int and n > 0 for n in counts.values()):
        raise RuntimeError(f"Incomplete generated cases: {counts!r}")
    return f"GENERATED · {sum(counts.values()):,} cases: " + ", ".join(f"{n} {k}" for k, n in counts.items())


def run_native(name: str, blender: Path, scratch: Path, logs: Path) -> str:
    script, expected = NATIVE[name]
    counts = _receipt(run_blender(blender, script, scratch, logs), "@@ECF_CONTRACTS@@ ")
    if counts != expected:
        raise RuntimeError(f"Unexpected {name} contract counts: {counts!r}")
    return "BOUNDED · " + ", ".join(f"{n:,} {key.replace('_', ' ')}" for key, n in counts.items())


def _quality(blender, scratch, logs, row):
    output = run_blender(blender, "check_fit_quality.py", scratch, logs)
    payload = _receipt(output, "@@ECF_QUALITY@@ ")
    metrics = payload.get("metrics")
    if not isinstance(metrics, list) or not payload.get("scope") or payload.get("cases") != 1:
        raise ValueError("Missing garment measurements.")
    expected = {
        "max_penetration_depth", "max_clearance_error", "max_edge_distortion", "inverted_or_collapsed_triangles",
        "absolute_area_change", "max_seam_separation", "median_fit_runtime", "peak_traced_fit_memory",
    }
    for item in metrics:
        key, value, limit = item["name"], item["value"], item["limit"]
        if key not in expected or not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid measurement: {item!r}")
        expected.remove(key)
        if key not in ("median_fit_runtime", "peak_traced_fit_memory") and (limit is None or not math.isfinite(limit) or value > limit):
            raise ValueError(f"Outside fit limits: {item!r}")
    if expected:
        raise ValueError(f"Missing measurements: {sorted(expected)}")
    row.metrics = metrics
    return "MEASURED · " + payload["scope"]


def run_suites(blender: Path, scratch: Path, logs: Path, row: Result, native_dir: Path | None) -> str:
    passed = 0
    errors = []
    for suite in REQUIRED_SUITES:
        try:
            output = run_blender(blender, suite.script, scratch, logs, native_dir=native_dir)
            outcome = evaluate_blender_output(output, 0)
            if not outcome.ok:
                details = "\n".join(outcome.failures) or "No passing checks."
                raise RuntimeError(details)
            passed += outcome.passed
            skips = [line.strip() for line in output.splitlines() if "[SKIP]" in line]
            row.notes.append(f"{suite.name}: {outcome.passed} passed")
            row.skips.extend(f"{suite.name}: {skip}" for skip in skips)
        except (OSError, RuntimeError) as exc:
            errors.append(f"{suite.name}: {exc}")
    if errors:
        raise RuntimeError("\n".join(errors))
    if passed < MINIMUM_TOTAL_CHECKS:
        raise RuntimeError(f"Functional suites reported {passed} checks, below the {MINIMUM_TOTAL_CHECKS} check floor.")
    return f"FUNCTIONAL · {passed} checks in {len(REQUIRED_SUITES)} offline source suites"


def _packaged_report(path, row):
    payload = json.loads(path.read_text(encoding="utf-8"))
    errors = verify_payload(payload, expected_suites=len(REQUIRED_SUITES), min_checks=MINIMUM_TOTAL_CHECKS, required_suite_names=DEFAULT_REQUIRED_SUITES)
    if errors:
        raise RuntimeError("\n".join(errors))
    for suite in payload["suites"]:
        row.notes.append(f"{suite['name']}: {suite['passed']} passed")
        if suite["skipped"]:
            row.skips.append(f"{suite['name']}: {suite['skip_reason']}")
    return f"FUNCTIONAL · {payload['total_passed']} checks in the supplied installed ZIP report (not rerun)"


def _host_tests(logs, row):
    # Use the application test roster, not local-only agent tooling. The four
    # deployment scripts are Blender entry points excluded by tests/conftest.py.
    xml = logs / "host.xml"
    run_process([sys.executable, "-B", "-m", "pytest", "-q", "tests", "--ignore-glob=tests/test_agent_cli*.py", f"--junitxml={xml}"], ROOT, logs, "host")
    try:
        cases = ElementTree.parse(xml).findall(".//testcase")
    except ElementTree.ParseError as exc:
        raise ValueError(f"Invalid pytest receipt: {exc}") from exc
    for case in cases:
        skip = case.find("skipped")
        if skip is not None:
            row.skips.append(f"{case.get('name')}: {skip.get('message')}")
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
    command = [sys.executable, "-B", str(ROOT / "tools/check_installed.py"), "--blender", str(args.blender), "--zip", str(archive.resolve())]
    output = run_process(command, scratch, logs, "installation")
    row.notes.extend(line.removeprefix("PASS: ") for line in output.splitlines() if line.startswith("PASS: "))
    if len(row.notes) != 4:
        raise RuntimeError("Missing installation or fallback results.")
    return f"INSTALLED · {archive.name} in disposable Blender profiles"


def _check(name, args, scratch, logs, row):
    if name == "host":
        return _host_tests(logs, row)
    if name in MODELS:
        return _model(name, scratch, logs)
    if name == "lean":
        return _lean(scratch, logs)
    if name == "properties":
        return _properties(args.native_dir.resolve(), scratch, logs)
    if name in HOST:
        filename, expected = HOST[name]
        output = run_process([sys.executable, "-B", str(ROOT / "tools" / filename)], scratch, logs, name)
        if not output.strip().startswith(expected):
            raise RuntimeError(f"Unexpected {name} result: {output.strip()!r}")
        return f"BOUNDED · {output.strip().removeprefix('PASS: ')}"
    if name == "blender-suites" and args.functional_report:
        return _packaged_report(args.functional_report, row)
    if args.blender is None:
        raise RuntimeError("Blender not found. Pass --blender with the path to an existing executable.")
    if name in NATIVE:
        return run_native(name, args.blender, scratch, logs)
    if name == "installation":
        return _installation(args, scratch, logs, row)
    if name == "quality":
        return _quality(args.blender, scratch, logs, row)
    return run_suites(args.blender, scratch, logs, row, args.native_dir)


def run_checks(args, scratch: Path, logs: Path) -> int:
    results = {}
    for name in CHECKS:
        row = results[name] = Result()
        if args.check and name not in args.check:
            print(f"NOT RUN {name}", flush=True)
            continue
        try:
            row.detail = _check(name, args, scratch, logs, row)
            row.status = "Passed"
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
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
    parser.add_argument("--native-dir", type=Path, help="Trusted build_native.py output for Rust checks and offline Blender suites.")
    parser.add_argument("--archive", type=Path, help="Trusted add-on ZIP to test instead of building a temporary host ZIP.")
    parser.add_argument("--functional-report", type=Path, help="Validate a tests/run_all.py JSON receipt instead of rerunning source suites.")
    parser.add_argument("--log-dir", type=Path, help="New directory for HTML, JSON and logs. Full runs default to artifacts/verification/<UTC time>.")
    args = parser.parse_args()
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
