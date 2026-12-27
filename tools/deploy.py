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
from contextlib import contextmanager
import datetime
import glob
import os
import pathlib
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import zipfile

if __package__:
    from .blender_outcome import evaluate_blender_output
    from .blender_runtime import blender_version, offline_flags
    from .release_metadata import archive_notes as _archive_release_metadata
    from .release_metadata import parse_bl_info_tuple, sha256_file as _sha256_file
else:
    from blender_outcome import evaluate_blender_output
    from blender_runtime import blender_version, offline_flags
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
_DEPLOYMENT_SCOPE = "Deployment tests only support current add-on ZIPs on Blender 5.2 or later."
_LEGACY_INSTALL = (
    "For Blender 3.2 through 5.1, manually install ElasticClothingFit-v1.0.6.zip in Preferences > Add-ons. "
    "Download it from https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6"
)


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
    selected = cli_override if cli_override is not None else os.environ.get("BLENDER_PATH")
    if selected is not None:
        path = pathlib.Path(selected)
        return str(path.resolve()) if path.is_file() else None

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

    return None


@contextmanager
def _archive_writer(path, *, replace):
    # Do not truncate the previous package if a source read or ZIP write fails.
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temporary, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            yield archive
        if replace:
            os.replace(temporary.name, path)
        elif os.name == "nt":
            os.rename(temporary.name, path)  # Windows rename refuses an occupied destination.
        else:
            # Publish atomically, without racing a universal build for this name.
            os.link(temporary.name, path)
    finally:
        pathlib.Path(temporary.name).unlink(missing_ok=True)


def _build_zip(version, nightly=False, *, native_members=None, output_dir=None):
    """
    Build the release zip from the elastic_fit/ directory.
    Excludes bytecode and the legacy CPython wheels used for host comparisons.
    When nightly=True the zip is named with a date suffix.
    Returns the zip path as a pathlib.Path.
    """
    nightly_stamp = datetime.datetime.now().strftime("%Y%m%d%H%M") if nightly else None
    if nightly_stamp is not None:
        zip_name = f"ElasticClothingFit-v{version}-nightly-{nightly_stamp}.zip"
    else:
        zip_name = f"ElasticClothingFit-v{version}.zip"
    zip_path = (output_dir or _ROOT) / zip_name
    with _archive_writer(zip_path, replace=bool(native_members)) as zf:
        # Keep checkout timestamps and filesystem enumeration out of the ZIP
        # digest. Nightlies intentionally include their build stamp.
        for f in sorted(_ADDON_DIR.rglob("*")):
            if f.suffix == ".pyc" or "__pycache__" in f.parts or f.relative_to(_ADDON_DIR).parts[0] == "native":
                continue
            if f.match("wheels/*-cp31[01]-*.whl"):
                continue
            if f.name in {"_dev_mode", "_nightly.txt"}:
                continue
            if f.is_dir():
                continue
            member = zipfile.ZipInfo(f.relative_to(_ROOT).as_posix())
            member.compress_type = zipfile.ZIP_DEFLATED
            with f.open("rb") as source, zf.open(member, "w") as dest:
                shutil.copyfileobj(source, dest)
        if native_members:
            for name, data in sorted(native_members.items()):
                zf.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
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


@contextmanager
def isolated_profile():
    """Share one disposable Blender profile across related test processes."""
    with TemporaryDirectory(prefix="ecf-deploy-") as folder:
        # Expand Windows short names before passing the expected paths to Blender.
        folder = str(pathlib.Path(folder).resolve(strict=True))
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("BLENDER_", "PYTHON", "PIP_"))}
        env.update(TEMP=folder, TMP=folder, TMPDIR=folder, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_CACHE_DIR="1")
        for key in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
            directory = pathlib.Path(folder) / key.lower()
            directory.mkdir()
            env[f"BLENDER_USER_{key}"] = str(directory)
        (pathlib.Path(folder) / "scripts" / "addons").mkdir()
        yield env


def _run_phase(blender, script, zip_path, env):
    """Run one Blender background test phase with no saved preferences."""
    try:
        result = subprocess.run(
            [blender, "--background", "--factory-startup", "--disable-autoexec", *offline_flags(blender),
             "--python-exit-code", "1", "--python", str(script), "--", "--profile", env["TEMP"], "--zip", str(zip_path)],
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired as exc:
        partial = "".join(part.decode(errors="replace") if isinstance(part, bytes) else (part or "") for part in (exc.stdout, exc.stderr))
        return None, partial + f"\n[ERROR] Deployment process timed out: {exc}\n"
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return None, f"\n[ERROR] Could not start deployment process: {exc}\n"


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

    phases = []
    with isolated_profile() as env:
        for number, script in enumerate((_PHASE1_SCRIPT, _PHASE2_SCRIPT), 1):
            print(f"\n--- PHASE {number} ---")
            rc, output = _run_phase(blender, script, zip_path, env)
            print(output)
            results = evaluate_blender_output(output, rc, script=script.name)
            name = f"PHASE_{number}"
            phases.append((name, results))
            if not results.ok:
                _print_summary(*phases)
                print(f"[ERROR] {name} did not pass: returncode={rc}, passed={results.passed}, failed={results.failed}")
                return 1
    _print_summary(*phases)
    return 0


def _run_install(blender, zip_path, *, env=None):
    print(f"\nBlender : {blender}")
    print(f"Zip     : {zip_path}")
    # Check the executable before uninstalling a working legacy add-on.
    try:
        blender_version(blender)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"[ERROR] Cannot install: {exc}")
        return 1
    if env is None:
        return _install_for_user(blender, zip_path)

    target = ("--profile", env["TEMP"])
    phases = []
    for label, script, args in (
        ("UNINSTALL", _UNINSTALL_SCRIPT, target),
        ("INSTALL", _INSTALL_SCRIPT, (*target, "--zip", str(zip_path))),
    ):
        result = _run_install_phase(blender, label, script, args, env=env, isolated=True)
        phases.append((label, result))
        if not result.ok:
            _print_summary(*phases)
            return 1
    _print_summary(*phases)
    return 0


def _run_install_phase(blender, label, script, args, *, env=None, isolated=False, activating=False):
    print(f"\n--- {label} ---")
    flags = ("--disable-autoexec", "--offline-mode") if isolated else ()
    command = [blender, "--background", *flags, "--python-exit-code", "1", "--python", str(script), "--", *args]
    options = {"env": env, "encoding": "utf-8", "errors": "replace"}
    if activating:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as process:
            try:
                stdout, stderr = process.communicate(timeout=180)
            except BaseException:
                # Stop all writes by this child before restoring the old package.
                process.kill()
                process.wait()
                raise
            code = process.returncode
    else:
        result = subprocess.run(command, capture_output=True, timeout=180, **options)
        stdout, stderr, code = result.stdout, result.stderr, result.returncode
    output = stdout + stderr
    print(output)
    if code != 0:
        print(f"  [FAIL] {label} subprocess exited with code {code}")
    return evaluate_blender_output(output, code, script=script.name)


def _install_for_user(blender, zip_path):
    # Only the trusted repository's profile guard may describe the live paths.
    sys.path.insert(0, str(_TESTS_DIR))
    try:
        from test_deployment_profile import UserInstall
    finally:
        sys.path.pop(0)

    phases = []

    def run(label, script, args, **kwargs):
        result = _run_install_phase(blender, label, script, args, **kwargs)
        phases.append((label, result))
        return result.ok

    try:
        with isolated_profile() as sandbox:
            manifest = pathlib.Path(sandbox["TEMP"]) / "user-install.json"
            target = ("--user-install", "--transaction", str(manifest))
            if not run("PREPARE", _UNINSTALL_SCRIPT, target):
                return 1
            if not run("STAGE", _INSTALL_SCRIPT, ("--profile", sandbox["TEMP"], "--zip", str(zip_path)), env=sandbox, isolated=True):
                return 1
            source = pathlib.Path(sandbox["BLENDER_USER_SCRIPTS"]) / "addons" / "elastic_fit"
            with UserInstall(manifest).replace_package(source) as config:
                if run("INSTALL", _INSTALL_SCRIPT, target, activating=True, env=os.environ | {"BLENDER_USER_CONFIG": str(config)}):
                    return 0
                raise RuntimeError("Activation did not complete; the previous installation was restored.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"[ERROR] User installation failed: {exc or type(exc).__name__}")
        return 1
    finally:
        if phases:
            _print_summary(*phases)


def _test_archive(args, zip_path):
    # Read the package, not its filename, before probing or launching Blender.
    member = "elastic_fit/__init__.py"
    try:
        with zipfile.ZipFile(zip_path) as archive:
            if sum(entry.filename == member for entry in archive.infolist()) != 1:
                raise ValueError(f"Expected exactly one {member}")
            source = archive.read(member).decode("utf-8")
        minimum = parse_bl_info_tuple("blender", source, f"{zip_path}:{member}")
    except (OSError, ValueError, SyntaxError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"ERROR: Cannot read the Blender minimum from {zip_path}: {exc}")
        return 1

    if minimum < _read_bl_info_tuple("blender"):
        print(f"ERROR: Cannot test legacy ZIP {zip_path}. {_DEPLOYMENT_SCOPE}\n{_LEGACY_INSTALL}")
        return 1

    blender = _find_blender(getattr(args, "blender", None))
    if not blender:
        print("ERROR: Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        return 1

    try:
        version = blender_version(blender)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"ERROR: Cannot run deployment tests: {exc}")
        return 1
    if version < minimum:
        print(
            f"ERROR: {zip_path} requires Blender {'.'.join(map(str, minimum))} or later. "
            f"Found Blender {'.'.join(map(str, version))}."
        )
        return 1

    return _run_tests(blender, zip_path)


def cmd_build(args):
    version = _read_version()
    nightly = getattr(args, "nightly", False)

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
    try:
        zip_path = _build_zip(version, nightly=nightly, native_members=members)
    except FileExistsError as exc:
        print(f"ERROR: Source-only build will not replace an existing archive: {exc.filename2 or exc.filename}", file=sys.stderr)
        return 1
    print(f"Built: {zip_path}")
    if args.release_metadata is None:
        print(f"SHA256: {_sha256_file(zip_path)}")
    else:
        metadata = _archive_release_metadata(zip_path)
        args.release_metadata.write_text(metadata, encoding="utf-8")
        print(metadata, end="")

    if args.skip_test:
        return 0

    return _test_archive(args, zip_path)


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
            index = int(choice)
            if not 1 <= index <= len(zips):
                raise ValueError
            zip_path = zips[index - 1]
        except (ValueError, IndexError):
            print(f"Invalid selection: {choice!r}")
            return 1

    if args.skip_test:
        print(f"Selected: {zip_path}")
        return 0

    return _test_archive(args, zip_path)


def cmd_install(args):
    blender = _find_blender(getattr(args, "blender", None))
    if not blender:
        print("ERROR: Blender not found.\n  Set BLENDER_PATH environment variable or pass --blender <exe>.")
        return 1

    with TemporaryDirectory(prefix="ecf-install-") as scratch:
        zip_path = _build_zip(_read_version(), output_dir=pathlib.Path(scratch))
        print(f"Built: {zip_path}")
        print(f"SHA256: {_sha256_file(zip_path)}")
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
    parser = argparse.ArgumentParser(description=f"Elastic Clothing Fit: standalone deployment tool. {_DEPLOYMENT_SCOPE}")
    parser.add_argument(
        "--blender",
        metavar="EXE",
        help="Path to the Blender executable. Overrides BLENDER_PATH and auto-detection.",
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

    select_p = sub.add_parser(
        "select",
        help="Select an existing ZIP and test the current add-on on Blender 5.2 or later",
        description=f"{_DEPLOYMENT_SCOPE} {_LEGACY_INSTALL}",
    )
    select_p.add_argument("--zip", metavar="PATH", help="Select a ZIP without the interactive prompt")
    select_p.add_argument("--skip-test", action="store_true", help="Print the selection without checking compatibility or starting Blender")

    for command in (build_p, select_p):
        command.add_argument("--blender", metavar="EXE", default=argparse.SUPPRESS, help="Path to the Blender executable")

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
