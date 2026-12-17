#!/usr/bin/env python3
"""
Elastic Clothing Fit: standalone deployment tool.

Usage:
    python tools/deploy.py build [--blender <exe>] [--skip-test] [--release-metadata <path>]
    python tools/deploy.py select [--zip <path>] [--blender <exe>] [--skip-test]
    python tools/deploy.py meta --field {version,blender-min}
    python tools/deploy.py verify-tag --tag <vX.Y.Z>
"""

import argparse
import datetime
import glob
import os
import pathlib
import re
import shutil
import subprocess
import sys
import zipfile

if __package__:
    from .blender_outcome import evaluate_blender_output
    from .release_metadata import archive_notes as _archive_release_metadata
    from .release_metadata import parse_bl_info_tuple, sha256_file as _sha256_file
else:
    from blender_outcome import evaluate_blender_output
    from release_metadata import archive_notes as _archive_release_metadata
    from release_metadata import parse_bl_info_tuple, sha256_file as _sha256_file


_ROOT = pathlib.Path(__file__).parent.parent
_ADDON_DIR = _ROOT / "elastic_fit"
_INIT_PY = _ADDON_DIR / "__init__.py"
_TESTS_DIR = _ROOT / "tests"
_PHASE1_SCRIPT = _TESTS_DIR / "test_deployment_phase1.py"
_PHASE2_SCRIPT = _TESTS_DIR / "test_deployment_phase2.py"
_UNINSTALL_SCRIPT = _TESTS_DIR / "test_deployment_uninstall.py"
_INSTALL_SCRIPT = _TESTS_DIR / "test_deployment_install.py"


def _parse_zip_version(filename):
    m = re.search(r"v(\d+)\.(\d+)\.(\d+)", str(filename))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _read_bl_info_tuple(field, init_path=None):
    path = pathlib.Path(init_path or _INIT_PY)
    return parse_bl_info_tuple(field, path.read_text(encoding="utf-8"), path)


def _read_version(init_path=None):
    major, minor, patch = _read_bl_info_tuple("version", init_path=init_path)
    return f"{major}.{minor}.{patch}"


def _read_blender_min(init_path=None):
    major, minor, patch = _read_bl_info_tuple("blender", init_path=init_path)
    return f"{major}.{minor}.{patch}"


_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _expected_release_tag(init_path=None):
    return f"v{_read_version(init_path=init_path)}"


def _validate_release_tag(tag, init_path=None):
    expected = _expected_release_tag(init_path=init_path)
    if not _TAG_RE.fullmatch(tag or ""):
        return False, expected, f"Tag '{tag}' is malformed; expected format vX.Y.Z"
    if tag != expected:
        return False, expected, f"Tag '{tag}' does not match addon version '{expected}'"
    return True, expected, f"Tag '{tag}' matches addon version '{expected}'"


def _version_from_path(path):
    m = re.search(r"(\d+)[.\s](\d+)", str(path))
    if m:
        return (int(m.group(1)), int(m.group(2)), 0)
    return (0, 0, 0)


def _find_blender(cli_override=None):
    candidates = []

    for p in glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"):
        candidates.append(p)

    steam = r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe"
    if pathlib.Path(steam).is_file():
        candidates.append(steam)

    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        for p in glob.glob(str(pathlib.Path(local) / "Programs" / "Blender Foundation" / "Blender*" / "blender.exe")):
            candidates.append(p)

    which = shutil.which("blender")
    if which:
        candidates.append(which)

    if candidates:
        candidates.sort(key=_version_from_path, reverse=True)
        return candidates[0]

    env = os.environ.get("BLENDER_PATH", "")
    if env and pathlib.Path(env).is_file():
        return env

    if cli_override and pathlib.Path(str(cli_override)).is_file():
        return str(cli_override)

    return None


def _build_zip(version, nightly=False, *, native_members=None, output_dir=None):
    """
    Build the release zip from the elastic_fit/ directory.
    Excludes .pyc files and __pycache__ directories.
    When nightly=True the zip is named with a date suffix.
    Returns the zip path as a pathlib.Path.
    """
    nightly_stamp = datetime.datetime.now().strftime("%Y%m%d%H%M") if nightly else None
    if nightly_stamp is not None:
        zip_name = f"ElasticClothingFit-v{version}-nightly-{nightly_stamp}.zip"
    else:
        zip_name = f"ElasticClothingFit-v{version}.zip"
    zip_path = (output_dir or _ROOT) / zip_name
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in _ADDON_DIR.rglob("*"):
            if f.suffix == ".pyc" or "__pycache__" in f.parts or f.relative_to(_ADDON_DIR).parts[0] == "native":
                continue
            if f.name in {"_dev_mode", "_nightly.txt"}:
                continue
            zf.write(f, f.relative_to(_ROOT))
        if native_members:
            for name, data in native_members.items():
                zf.writestr(name, data)
        if nightly_stamp is not None:
            try:
                result = subprocess.run(
                    ["git", "rev-parse", "--short=7", "HEAD"],
                    capture_output=True,
                    text=True,
                    cwd=str(_ROOT),
                    timeout=180,
                )
                short_hash = result.stdout.strip() if result.returncode == 0 else "unknown"
            except Exception:
                short_hash = "unknown"
            zf.writestr("elastic_fit/_nightly.txt", f"{nightly_stamp} {short_hash}")
    return zip_path


def _run_phase(blender, script, zip_path):
    """
    Run one Blender background test phase.
    --factory-startup prevents user addons (including MCP servers) from loading,
    which avoids port conflicts with a running interactive Blender session.
    """
    try:
        result = subprocess.run(
            [blender, "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(script), "--", "--zip", str(zip_path)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired as exc:
        partial = "".join(part.decode(errors="replace") if isinstance(part, bytes) else (part or "") for part in (exc.stdout, exc.stderr))
        return None, partial + f"\n[ERROR] Deployment process timed out: {exc}\n"
    except OSError as exc:
        return None, f"[ERROR] Could not start deployment process: {exc}\n"


def _print_summary(*phases):

    print("\n" + "=" * 52)
    print(f"  {'Phase':<10} {'Tests':<8} {'Passed':<8} {'Failed'}")
    print("  " + "-" * 48)
    for label, results in phases:
        total = results.passed + results.failed
        print(f"  {label:<10} {total:<8} {results.passed:<8} {results.failed}")
    print("=" * 52)

    if any(results.failed for _, results in phases):
        print("\nFailed tests:")
        for label, results in phases:
            for line in results.failures:
                print(f"  [{label}] {line}")


def _run_tests(blender, zip_path):
    print(f"\nBlender : {blender}")
    print(f"Zip     : {zip_path}")

    print("\n--- PHASE 1 ---")
    rc1, out1 = _run_phase(blender, _PHASE1_SCRIPT, zip_path)
    print(out1)
    r1 = evaluate_blender_output(out1, rc1)

    print("\n--- PHASE 2 ---")
    rc2, out2 = _run_phase(blender, _PHASE2_SCRIPT, zip_path)
    print(out2)
    r2 = evaluate_blender_output(out2, rc2)

    phases = (("PHASE_1", r1), ("PHASE_2", r2))
    _print_summary(*phases)

    ok = True
    for (name, results), rc in zip(phases, (rc1, rc2)):
        if not results.ok:
            print(f"[ERROR] {name} did not pass: returncode={rc}, passed={results.passed}, failed={results.failed}")
            ok = False
    return 0 if ok else 1


def _run_install(blender, zip_path):
    print(f"\nBlender : {blender}")
    print(f"Zip     : {zip_path}")

    # Load saved preferences so uninstall can disable the add-on before deleting its files.
    print("\n--- UNINSTALL ---")
    result_u = subprocess.run(
        [blender, "--background", "--python-exit-code", "1", "--python", str(_UNINSTALL_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    out_u = result_u.stdout + result_u.stderr
    print(out_u)
    if result_u.returncode != 0:
        print(f"  [FAIL] Uninstall subprocess exited with code {result_u.returncode}")
    r_u = evaluate_blender_output(out_u, result_u.returncode)

    # Load saved preferences so the install script can persist the enabled add-on.
    # The install step runs even if the uninstall step reported failure.
    print("\n--- INSTALL ---")
    result_i = subprocess.run(
        [blender, "--background", "--python-exit-code", "1", "--python", str(_INSTALL_SCRIPT), "--", "--zip", str(zip_path)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    out_i = result_i.stdout + result_i.stderr
    print(out_i)
    if result_i.returncode != 0:
        print(f"  [FAIL] Install subprocess exited with code {result_i.returncode}")
    r_i = evaluate_blender_output(out_i, result_i.returncode)

    # Try to remove stale bytecode. Timestamp-based caches can appear valid
    # when replacement source files have the same timestamp and size.
    import shutil as _shutil

    addons_dir = pathlib.Path.home() / "AppData" / "Roaming" / "Blender Foundation" / "Blender"
    for pyc_dir in addons_dir.glob("*/scripts/addons/elastic_fit/__pycache__"):
        _shutil.rmtree(pyc_dir, ignore_errors=True)
        print(f"  Cleared __pycache__: {pyc_dir}")

    _print_summary(("UNINSTALL", r_u), ("INSTALL", r_i))
    return 0 if r_u.ok and r_i.ok else 1


def cmd_build(args):
    version = _read_version()
    nightly = getattr(args, "nightly", False)

    wheels_dir = _ADDON_DIR / "wheels"
    bundled_wheels = list(wheels_dir.glob("pykdtree-*.whl")) if wheels_dir.is_dir() else []
    if not bundled_wheels:
        print(
            "WARNING: elastic_fit/wheels/ contains no pykdtree wheels.\n"
            "         Run: python tools/fetch_wheels.py\n"
            "         then commit the downloaded .whl files before building."
        )

    members = None
    if args.native_dir:
        if __package__:
            from .build_native import archive_members
        else:
            from build_native import archive_members
        try:
            members = archive_members(args.native_dir, host_only=args.host_only)
        except (OSError, ValueError) as exc:
            print(f"ERROR: Cannot package Preserve-follow: {exc}", file=sys.stderr)
            return 1
    if args.host_only:
        version += "-local"
    zip_path = _build_zip(version, nightly=nightly, native_members=members)
    print(f"Built: {zip_path}")
    if args.release_metadata is None:
        print(f"SHA256: {_sha256_file(zip_path)}")
    else:
        metadata = _archive_release_metadata(zip_path)
        args.release_metadata.write_text(metadata, encoding="utf-8")
        print(metadata, end="")

    if args.skip_test:
        return 0

    blender = _find_blender(getattr(args, "blender", None))
    if not blender:
        print("ERROR: Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        return 1

    return _run_tests(blender, zip_path)


def cmd_select(args):
    if getattr(args, "zip", None):
        zip_path = pathlib.Path(args.zip)
        if not zip_path.is_file():
            print(f"ERROR: Zip not found: {zip_path}")
            return 1
    else:
        zips = sorted(
            _ROOT.glob("ElasticClothingFit-v*.zip"),
            key=lambda p: _parse_zip_version(p.name),
            reverse=True,
        )
        if not zips:
            print("No ElasticClothingFit-v*.zip files found in project root.")
            return 1

        print("\nAvailable zips (newest first):")
        for i, z in enumerate(zips, 1):
            print(f"  {i}. {z.name}")

        choice = input("\nSelect zip number: ").strip()
        try:
            zip_path = zips[int(choice) - 1]
        except (ValueError, IndexError):
            print(f"Invalid selection: {choice!r}")
            return 1

    if args.skip_test:
        print(f"Selected: {zip_path}")
        return 0

    blender = _find_blender(getattr(args, "blender", None))
    if not blender:
        print("ERROR: Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        return 1

    return _run_tests(blender, zip_path)


def cmd_install(args):
    version = _read_version()
    zip_path = _build_zip(version)
    digest = _sha256_file(zip_path)
    print(f"Built: {zip_path}")
    print(f"SHA256: {digest}")

    blender = _find_blender(getattr(args, "blender", None))
    if not blender:
        print("ERROR: Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        return 1

    return _run_install(blender, zip_path)


def cmd_meta(args):
    field = args.field
    if field == "version":
        print(_read_version())
        return 0
    if field == "blender-min":
        print(_read_blender_min())
        return 0

    print(f"ERROR: Unsupported --field value: {field}")
    return 1


def cmd_verify_tag(args):
    ok, _expected, message = _validate_release_tag(args.tag)
    if ok:
        print(message)
        return 0
    print(f"ERROR: {message}")
    return 1


def main():
    parser = argparse.ArgumentParser(description="Elastic Clothing Fit: standalone deployment tool")
    parser.add_argument(
        "--blender",
        metavar="EXE",
        help="Path to blender.exe (last-resort fallback after auto-detect and BLENDER_PATH)",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    build_p = sub.add_parser("build", help="Build zip from source and run deployment test")
    build_p.add_argument("--native-dir", type=pathlib.Path, help="Directory with verified Preserve-follow artifacts for Windows x64 and Linux x64")
    build_p.add_argument("--host-only", action="store_true", help="Build a local test ZIP with only this host's native library")
    build_p.add_argument("--skip-test", action="store_true", dest="skip_test", help="Build zip only, skip deployment test")
    build_p.add_argument("--nightly", action="store_true", help="Name zip with nightly timestamp suffix (ElasticClothingFit-vX.Y.Z-nightly-YYYYMMDDHHMM.zip)")
    build_p.add_argument(
        "--release-metadata",
        type=pathlib.Path,
        metavar="PATH",
        help="Write the archive's SHA256 and BLENDER_MIN release notes to PATH",
    )

    select_p = sub.add_parser("select", help="Select an existing zip and run deployment test")
    select_p.add_argument("--zip", metavar="PATH", help="Use this zip directly (skips interactive prompt)")
    select_p.add_argument("--skip-test", action="store_true", dest="skip_test", help="Select zip only, skip deployment test")

    sub.add_parser("install", help="Build zip and install addon into Blender (leaves it enabled)")

    meta_p = sub.add_parser("meta", help="Print metadata values derived from bl_info")
    meta_p.add_argument(
        "--field",
        choices=("version", "blender-min"),
        required=True,
        help="Metadata field to print",
    )

    verify_tag_p = sub.add_parser(
        "verify-tag",
        help="Validate that a stable release tag matches bl_info.version",
    )
    verify_tag_p.add_argument(
        "--tag",
        required=True,
        help="Tag to validate (must be vX.Y.Z and equal v{bl_info.version})",
    )

    args = parser.parse_args()

    if args.command == "build":
        if (args.nightly or args.release_metadata) and (not args.native_dir or args.host_only):
            parser.error("Release and nightly builds require --native-dir with Windows x64 and Linux x64 artifacts")
        if args.host_only and not args.native_dir:
            parser.error("--host-only requires --native-dir")
        sys.exit(cmd_build(args))
    elif args.command == "select":
        sys.exit(cmd_select(args))
    elif args.command == "install":
        sys.exit(cmd_install(args))
    elif args.command == "meta":
        sys.exit(cmd_meta(args))
    elif args.command == "verify-tag":
        sys.exit(cmd_verify_tag(args))


if __name__ == "__main__":
    main()
