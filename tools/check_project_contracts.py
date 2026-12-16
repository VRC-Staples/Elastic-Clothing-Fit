"""Run Elastic Clothing Fit's bounded contracts and offline Blender suites."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from blender_outcome import evaluate_blender_output
from functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES


ROOT = Path(__file__).resolve().parents[1]
BLENDER_ENTRY = ROOT / "tests" / "blender_suites" / "_offline_entry.py"
NATIVE = {
    "fit": ("check_fit_contracts.py", {"prepared_fit": 2304, "fit_lifecycle": 625, "saved_rows": 18}),
    "geometry": ("check_geometry_tools.py", {"split_join": 8, "armature_merge": 16}),
}
HOST = {
    "updater": ("check_update_attempts.py", "PASS: 12,870 schedules of 13 events."),
    "release": ("_check_release_contracts.py", "PASS: 512 regression reports, 24 archive-note cases, 72 restart handoffs"),
}
CHECKS = (*NATIVE, *HOST, "blender-suites")
CONTRACT_MARKER = "@@ECF_CONTRACTS@@ "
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


def run_blender(blender: Path, script: str, scratch: Path, logs: Path) -> str:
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
    return run_process(command, profile, logs, Path(script).stem, env=env)


def run_native(name: str, blender: Path, scratch: Path, logs: Path) -> None:
    script, expected = NATIVE[name]
    output = run_blender(blender, script, scratch, logs)
    receipts = [line.removeprefix(CONTRACT_MARKER) for line in output.splitlines() if line.startswith(CONTRACT_MARKER)]
    if len(receipts) != 1:
        raise RuntimeError(f"{name} did not return exactly one result.")
    try:
        counts = json.loads(receipts[0])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid {name} contract result: {exc}") from exc
    if counts != expected:
        raise RuntimeError(f"Unexpected {name} contract counts: {counts!r}")
    print(f"BOUNDED {name}: {counts}", flush=True)


def run_suites(blender: Path, scratch: Path, logs: Path) -> None:
    passed = 0
    errors = []
    for suite in REQUIRED_SUITES:
        try:
            output = run_blender(blender, suite.script, scratch, logs)
            outcome = evaluate_blender_output(output, 0)
            if not outcome.ok:
                details = "\n".join(outcome.failures) or "No passing checks."
                raise RuntimeError(details)
            passed += outcome.passed
            skips = [line.strip() for line in output.splitlines() if "[SKIP]" in line]
            print(f"FUNCTIONAL {suite.name}: {outcome.passed} passed, {len(skips)} skip messages", flush=True)
            for skip in skips:
                print(f"  {skip}", flush=True)
        except (OSError, RuntimeError) as exc:
            errors.append(f"{suite.name}: {exc}")
    if errors:
        raise RuntimeError("\n".join(errors))
    if passed < MINIMUM_TOTAL_CHECKS:
        raise RuntimeError(f"Functional suites reported {passed} checks, below the {MINIMUM_TOTAL_CHECKS} check floor.")
    print(f"FUNCTIONAL total: {passed} checks in {len(REQUIRED_SUITES)} suites", flush=True)


def run_checks(selected: set[str], blender: Path | None, scratch: Path, logs: Path) -> int:
    failed = []
    for name in CHECKS:
        if name not in selected:
            print(f"NOT RUN {name}", flush=True)
            continue
        try:
            if name in HOST:
                filename, expected = HOST[name]
                output = run_process([sys.executable, "-B", str(ROOT / "tools" / filename)], scratch, logs, name)
                if not output.strip().startswith(expected):
                    raise RuntimeError(f"Unexpected {name} result: {output.strip()!r}")
                print(f"BOUNDED {name}: {output.strip()}", flush=True)
            elif blender is None:
                raise RuntimeError("Blender not found. Pass --blender with the path to an existing executable.")
            elif name in NATIVE:
                run_native(name, blender, scratch, logs)
            else:
                run_suites(blender, scratch, logs)
        except (OSError, RuntimeError, ValueError) as exc:
            failed.append(name)
            print(f"FAILED {name}: {exc}", file=sys.stderr, flush=True)
    print(f"Result: {len(selected) - len(failed)}/{len(selected)} selected groups passed. See the skill for coverage limits.", flush=True)
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, help="Existing Blender executable. Defaults to BLENDER_PATH or blender on PATH.")
    parser.add_argument("--check", action="append", choices=CHECKS, help="Select one or more check groups. Default: all.")
    parser.add_argument("--log-dir", type=Path, help="New directory for full logs. Without this flag, temporary logs are removed.")
    args = parser.parse_args()
    fallback = os.environ.get("BLENDER_PATH") or shutil.which("blender")
    blender = args.blender.resolve() if args.blender else Path(fallback).resolve() if fallback else None
    if args.blender and (blender is None or not blender.is_file()):
        parser.error("--blender must point to an existing executable.")
    with TemporaryDirectory(prefix="ecf-contracts-") as directory:
        scratch = Path(directory)
        logs = args.log_dir.resolve() if args.log_dir else scratch / "logs"
        try:
            logs.mkdir()
        except OSError as exc:
            parser.error(f"Cannot create a new log directory: {exc}")
        return run_checks(set(args.check or CHECKS), blender, scratch, logs)


if __name__ == "__main__":
    raise SystemExit(main())
