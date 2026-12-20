#!/usr/bin/env python3
from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import sys
from typing import Any

if __package__:
    from .functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES, suite_fingerprint
else:
    from functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES, suite_fingerprint

DEFAULT_REQUIRED_SUITES = [suite.name for suite in REQUIRED_SUITES]


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def verify_payload(
    payload: Any,
    *,
    expected_suites: int,
    min_checks: int,
    required_suite_names: list[str] | None = None,
) -> list[str]:
    """Return a list of invariant violations for the run_all JSON payload."""
    errors: list[str] = []

    if not isinstance(payload, dict):
        return ["Payload must be a JSON object at top level."]

    if "suites" not in payload:
        return ["Missing required key: suites"]

    suites = payload.get("suites")
    if not isinstance(suites, list):
        return ["Invalid type for suites: expected list"]

    setup = payload.get("setup")
    if not isinstance(setup, dict):
        errors.append("Missing or invalid setup execution evidence")
    else:
        if type(setup.get("returncode")) is not int or setup["returncode"] != 0:
            errors.append("Setup did not exit successfully")
        if setup.get("timed_out") is not False:
            errors.append("Setup timed out or timeout evidence is missing")
        if setup.get("error") is not None:
            errors.append("Setup reported an execution error")

    total_passed = _non_negative_int(payload.get("total_passed"))
    total_failed = _non_negative_int(payload.get("total_failed"))

    if "total_passed" not in payload:
        errors.append("Missing required key: total_passed")
    elif total_passed is None:
        errors.append("Invalid type/value for total_passed: expected non-negative int")

    if "total_failed" not in payload:
        errors.append("Missing required key: total_failed")
    elif total_failed is None:
        errors.append("Invalid type/value for total_failed: expected non-negative int")

    suite_names: list[str] = []
    suite_pass_sum = 0
    suite_fail_sum = 0

    for idx, suite in enumerate(suites):
        prefix = f"suites[{idx}]"
        if not isinstance(suite, dict):
            errors.append(f"{prefix} must be an object")
            continue

        name = suite.get("name")
        passed = _non_negative_int(suite.get("passed"))
        failed = _non_negative_int(suite.get("failed"))

        if not isinstance(name, str) or not name.strip():
            errors.append(f"{prefix}.name must be a non-empty string")
        else:
            suite_names.append(name)

        if passed is None:
            errors.append(f"{prefix}.passed must be a non-negative int")
        else:
            suite_pass_sum += passed

        if failed is None:
            errors.append(f"{prefix}.failed must be a non-negative int")
        else:
            suite_fail_sum += failed

        if type(suite.get("returncode")) is not int or suite["returncode"] != 0:
            errors.append(f"{prefix} did not exit successfully or returncode is missing")
        if suite.get("timed_out") is not False:
            errors.append(f"{prefix} timed out or timeout evidence is missing")
        if suite.get("completed") is not True:
            errors.append(f"{prefix} did not reach its final checkpoint")
        if passed == 0:
            errors.append(f"{prefix} completed no passing checks")
        skipped = suite.get("skipped")
        if not isinstance(skipped, bool):
            errors.append(f"{prefix}.skipped must be a bool")
        reasons = suite.get("skip_reasons")
        if not isinstance(reasons, list) or bool(reasons) != skipped or any(not isinstance(r, str) or not r.strip() for r in reasons):
            errors.append(f"{prefix} has inconsistent or unexplained skips")
        failures = suite.get("failures")
        if not isinstance(failures, list) or not all(isinstance(line, str) for line in failures):
            errors.append(f"{prefix}.failures must be a list of strings")
        elif failed is not None and len(failures) != failed:
            errors.append(f"{prefix}.failures does not match the failed check count")

    if len(suites) != expected_suites:
        errors.append(f"Suite count mismatch: expected {expected_suites}, got {len(suites)}")

    seen: dict[str, int] = {}
    for name in suite_names:
        seen[name] = seen.get(name, 0) + 1

    duplicates = sorted([name for name, count in seen.items() if count > 1])
    if duplicates:
        errors.append(f"Duplicate suite names: {', '.join(duplicates)}")

    required = required_suite_names or []
    if required:
        missing = sorted([name for name in required if seen.get(name, 0) == 0])
        unexpected = sorted([name for name in seen if name not in required])
        if missing:
            errors.append(f"Missing required suites: {', '.join(missing)}")
        if unexpected:
            errors.append(f"Unexpected suites present: {', '.join(unexpected)}")

    if total_passed is not None and total_passed != suite_pass_sum:
        errors.append(f"total_passed mismatch: header={total_passed}, computed_from_suites={suite_pass_sum}")

    if total_failed is not None and total_failed != suite_fail_sum:
        errors.append(f"total_failed mismatch: header={total_failed}, computed_from_suites={suite_fail_sum}")

    if total_failed is not None and total_failed > 0:
        errors.append(f"Run reported failing checks: total_failed={total_failed}")

    if total_passed is not None and total_failed is not None:
        total_checks = total_passed + total_failed
        if total_checks < min_checks:
            errors.append(f"Total check count below minimum: {total_checks} < min_checks={min_checks}")

    return errors


def verify_identity(payload, archive: Path | None, version: str):
    if payload.get("programmatic") is not True or payload.get("suite_sha256") != suite_fingerprint():
        raise ValueError("The functional report is not from the current programmatic suites.")
    if payload.get("platform") != sys.platform:
        raise ValueError("The functional report is not from the current platform.")
    if archive is not None:
        with archive.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if payload.get("archive_sha256") != digest:
            raise ValueError("The functional report does not identify the selected archive. Rerun tests/run_all.py with --zip.")
    if payload.get("blender_version") != [int(part) for part in version.split(".")]:
        raise ValueError("The functional report is not from the selected Blender version.")


def verify_json_file(
    json_path: Path,
    *,
    expected_suites: int,
    min_checks: int,
    required_suite_names: list[str] | None = None,
    archive: Path | None = None,
    blender_version: str | None = None,
) -> list[str]:
    """Load and verify a JSON artifact, returning invariant violations."""
    try:
        raw = json_path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"Unable to read JSON file '{json_path}': {exc}"]

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [f"Invalid JSON in '{json_path}' at line {exc.lineno}, column {exc.colno}: {exc.msg}"]

    errors = verify_payload(
        payload,
        expected_suites=expected_suites,
        min_checks=min_checks,
        required_suite_names=required_suite_names,
    )
    if archive and not blender_version:
        errors.append("Use --blender-version with --archive.")
    elif not errors and blender_version:
        try:
            verify_identity(payload, archive, blender_version)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    return errors


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate tests/run_all.py --json-out artifacts for nightly CI.")
    parser.add_argument("--json", required=True, help="Path to run_all JSON artifact.")
    parser.add_argument("--archive", type=Path, help="Require this ZIP's SHA-256 digest.")
    parser.add_argument("--blender-version", help="Require this Blender version and the current programmatic suites.")
    parser.add_argument(
        "--expected-suites",
        type=int,
        default=len(DEFAULT_REQUIRED_SUITES),
        help="Expected number of suite records in the artifact (default: %(default)s).",
    )
    parser.add_argument(
        "--min-checks",
        type=int,
        default=MINIMUM_TOTAL_CHECKS,
        help="Minimum total checks (total_passed + total_failed) required to pass (default: %(default)s).",
    )
    parser.add_argument(
        "--required-suite",
        action="append",
        default=None,
        help="Required suite name. Repeat for multiple values. If omitted, require the canonical run_all suites.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.expected_suites < 1:
        print("FAIL: --expected-suites must be >= 1")
        return 2
    if args.min_checks < 0:
        print("FAIL: --min-checks must be >= 0")
        return 2

    required_suite_names = args.required_suite or DEFAULT_REQUIRED_SUITES

    errors = verify_json_file(
        Path(args.json),
        expected_suites=args.expected_suites,
        min_checks=args.min_checks,
        required_suite_names=required_suite_names,
        archive=args.archive,
        blender_version=args.blender_version,
    )

    if errors:
        print("FAIL: run_all JSON contract verification failed")
        for error in errors:
            print(f" - {error}")
        return 1

    print(f"PASS: run_all JSON contract verified (expected_suites={args.expected_suites}, min_checks={args.min_checks})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
