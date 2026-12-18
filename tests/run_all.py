#!/usr/bin/env python3
"""One-shot regression runner for Elastic Clothing Fit.

Usage:
    python tests/run_all.py [--blender <exe>] [--blend-root <path>] [--json-out <file>]

Exit codes:
    0 — all suites passed
    1 — one or more suites had failures, or setup failed
"""

import argparse
from hashlib import file_digest
import json
import pathlib
import shutil
import subprocess
import sys
import time

_ROOT = pathlib.Path(__file__).parent.parent
_SUITES_DIR = _ROOT / "tests" / "blender_suites"

sys.path.insert(0, str(_ROOT))
from tools import deploy
from tools.blender_outcome import evaluate_blender_output
from tools.blender_runtime import blender_version, offline_flags
from tools.functional_regression import MINIMUM_TOTAL_CHECKS, REQUIRED_SUITES, suite_fingerprint


def _run_suite(blender, script_path, env, extra_args=None):
    cmd = [blender, "--background", "--disable-autoexec", *offline_flags(blender), "--python-exit-code", "1", "--python", str(script_path), "--"]
    if extra_args:
        cmd.extend(extra_args)
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=300)
        combined = result.stdout + result.stderr
        return result.returncode, combined, False
    except subprocess.TimeoutExpired as exc:
        partial = "".join(part.decode(errors="replace") if isinstance(part, bytes) else (part or "") for part in (exc.stdout, exc.stderr))
        return None, partial + f"\n[TIMEOUT] Suite '{script_path.name}' timed out after 300s\n", True
    except OSError as exc:
        return None, f"[ERROR] Could not start suite '{script_path.name}': {exc}\n", False


def _run_screenshots(blender, blend_path, out_root, env):
    screenshot_script = str(_ROOT / "tools" / "blender_screenshot.py")
    out_dir = str(pathlib.Path(out_root) / "tmp")
    cmd = [
        blender,
        "--background",
        "--disable-autoexec",
        *offline_flags(blender),
        "--python",
        screenshot_script,
        "--",
        "--blend-file",
        str(blend_path),
        "--out-dir",
        out_dir,
    ]
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            reason = f"exit code {result.returncode}"
            stderr_snippet = result.stderr.strip()
            if stderr_snippet:
                reason += ": " + stderr_snippet[-200:]
            return None, reason
        for line in combined.splitlines():
            if line.strip().startswith("[SCREENSHOTS]"):
                parts = line.strip().split(None, 1)
                if len(parts) == 2:
                    return parts[1], None
        return None, "no [SCREENSHOTS] line found in output"
    except Exception as exc:
        return None, str(exc)


def main():
    parser = argparse.ArgumentParser(description="One-shot regression runner for Elastic Clothing Fit")
    parser.add_argument(
        "--blender",
        metavar="EXE",
        help="Blender executable. Overrides BLENDER_PATH and auto-detection.",
    )
    parser.add_argument(
        "--blend-root",
        metavar="PATH",
        default=str(_ROOT),
        help="Repo root for resolving .blend file paths (default: repo root)",
    )
    parser.add_argument(
        "--zip",
        type=pathlib.Path,
        metavar="FILE",
        help="Install this add-on archive instead of building one",
    )
    parser.add_argument(
        "--json-out",
        metavar="FILE",
        help="Also write JSON output to this file",
    )
    parser.add_argument(
        "--programmatic",
        action="store_true",
        help="Create all geometry programmatically (no .blend files required)",
    )
    args = parser.parse_args()

    blend_root = str(pathlib.Path(args.blend_root).resolve())
    t_start = time.time()

    blender = deploy._find_blender(args.blender)
    if not blender:
        print("[ERROR] Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        sys.exit(1)
    print(f"Blender : {blender}")
    print(f"Root    : {blend_root}")

    if args.zip is None:
        zip_path = deploy._build_zip(deploy._read_version())
        print(f"Built   : {zip_path}")
    else:
        zip_path = args.zip.resolve()
        print(f"Archive : {zip_path}")

    with deploy.isolated_profile() as env:
        _run(args, blender, zip_path, blend_root, env, t_start)


def _run(args, blender, zip_path, blend_root, env, t_start):
    print("\n" + "=" * 60)
    print("SETUP: install in a temporary profile")
    print("=" * 60)
    setup = {"returncode": None, "timed_out": False, "error": None}
    digest = version = None
    fingerprint = suite_fingerprint()
    try:
        if args.zip is not None and not zip_path.is_file():
            raise FileNotFoundError(f"Add-on archive not found: {zip_path}")
        # The build path can be replaced while Blender starts. Hash and install
        # the same private snapshot, not two successive opens of that path.
        staged = pathlib.Path(env["TEMP"]) / "candidate.zip"
        shutil.copyfile(zip_path, staged)
        with staged.open("rb") as archive:
            digest = file_digest(archive, "sha256").hexdigest()
        version = blender_version(blender)
        setup["returncode"] = deploy._run_install(blender, staged, env=env)
    except subprocess.TimeoutExpired as exc:
        setup["timed_out"] = True
        setup["error"] = str(exc)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        setup["error"] = str(exc)
    install_ok = setup["returncode"] == 0 and not setup["timed_out"] and setup["error"] is None
    if not install_ok and setup["error"] is None:
        setup["error"] = f"Addon installation exited with code {setup['returncode']}"

    suite_results = []
    run_ok = install_ok

    if not install_ok:
        print("\n[ERROR] Addon install failed — skipping all functional suites.")
        for suite in REQUIRED_SUITES:
            suite_results.append(
                {
                    "name": suite.name,
                    "passed": 0,
                    "failed": 0,
                    "skipped": True,
                    "failures": [],
                    "returncode": None,
                    "timed_out": False,
                    "completed": False,
                    "skip_reasons": ["Addon installation failed"],
                }
            )
    else:
        SCREENSHOT_BLEND = {
            "Fit Pipeline": "ECF_Test.blend",
            "Proximity": "ECF_Test3.blend",
            "Armature Tools": "ECF_Test2.blend",
            "Proxy Hull": "ECF_Test.blend",
        }

        fit_pipeline_failed = False

        for name, script_file, needs_blend_root in REQUIRED_SUITES:
            script_path = _SUITES_DIR / script_file
            print("\n" + "=" * 60)
            print(f"SUITE: {name}")
            print("=" * 60)

            if name == "Proximity" and fit_pipeline_failed:
                extra = ["--skip"]
            elif args.programmatic and needs_blend_root:
                extra = ["--programmatic"]
            elif needs_blend_root:
                extra = ["--blend-root", blend_root]
            else:
                extra = []

            rc, output, timed_out = _run_suite(blender, script_path, env, extra_args=extra)
            print(output, end="")

            outcome = evaluate_blender_output(output, rc, script=script_file, timed_out=timed_out)
            suite_ok = outcome.ok
            run_ok = run_ok and suite_ok
            if not suite_ok:
                print(f"[ERROR] {name} did not pass: returncode={rc}, timed_out={timed_out}, completed={outcome.completed}, checks={outcome.passed + outcome.failed}")

            suite_results.append(
                {
                    "name": name,
                    "passed": outcome.passed,
                    "failed": outcome.failed,
                    "skipped": bool(outcome.skip_reasons),
                    "completed": outcome.completed,
                    "failures": outcome.failures,
                    "returncode": rc,
                    "timed_out": timed_out,
                    "skip_reasons": outcome.skip_reasons,
                }
            )

            if not args.programmatic and name in SCREENSHOT_BLEND:
                blend_file = SCREENSHOT_BLEND[name]
                blend_abs = str(pathlib.Path(blend_root) / "tests" / blend_file)
                screenshot_dir, err = _run_screenshots(blender, blend_abs, blend_root, env)
                if err is not None:
                    print(f"[WARN] screenshots failed for {name}: {err}")
                else:
                    print(f"[SCREENSHOTS] {screenshot_dir}")

            if name == "Fit Pipeline" and not suite_ok:
                fit_pipeline_failed = True
                print("  [INFO] Fit Pipeline did not pass. Proximity suite will be skipped.")

    duration = round(time.time() - t_start, 2)
    total_passed = sum(s["passed"] for s in suite_results)
    if install_ok and total_passed < MINIMUM_TOTAL_CHECKS:
        print(f"[ERROR] Expected at least {MINIMUM_TOTAL_CHECKS} passing checks, got {total_passed}")
        run_ok = False
    total_failed = sum(s["failed"] for s in suite_results)

    output_data = {
        "archive_sha256": digest,
        "suite_sha256": fingerprint,
        "platform": sys.platform,
        "programmatic": args.programmatic,
        "blender_version": version,
        "setup": setup,
        "suites": suite_results,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "duration_seconds": duration,
    }

    json_text = json.dumps(output_data, indent=2)

    print("\n" + "=" * 60)
    print("RESULTS (JSON)")
    print("=" * 60)
    print(json_text)

    if args.json_out:
        out_path = pathlib.Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_text, encoding="utf-8")
        print(f"\nJSON written to: {out_path}")

    print("\n" + "=" * 60)
    if run_ok:
        print(f"ALL SUITES PASSED  ({total_passed} checks, {duration}s)")
    else:
        print(f"FAILED  ({total_failed} failing checks, execution did not pass, {duration}s)")
    print("=" * 60)

    sys.exit(0 if run_ok else 1)


if __name__ == "__main__":
    main()
