"""Check bounded release and restart handoff cases without invoking Blender or GitHub."""

from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
from itertools import product
import os
from pathlib import Path
import runpy
from shutil import copytree, ignore_patterns
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import deploy
from release_metadata import verified_archive_notes
from verify_run_all_json import DEFAULT_REQUIRED_SUITES, MINIMUM_TOTAL_CHECKS, verify_payload


ADDON = Path(__file__).resolve().parents[1] / "elastic_fit"
SUITES = ("UX Tabs", "Fit Pipeline", "Proximity", "Armature Tools", "Mesh Tools", "Proxy Hull", "VG Stability")


def report_fixture() -> dict:
    return {
        "setup": {"returncode": 0, "timed_out": False, "error": None},
        "total_passed": 240,
        "total_failed": 0,
        "suites": [
            {"name": name, "passed": passed, "failed": 0, "returncode": 0, "timed_out": False,
             "completed": True, "skipped": False, "skip_reasons": [], "failures": []}
            for name, passed in zip(SUITES, (36, 34, 34, 34, 34, 34, 34))
        ],
    }


def check_reports() -> int:
    baseline = report_fixture()
    cases = 0
    for flags in product((False, True), repeat=11):
        setup_exit, setup_timeout, setup_error, wrong_suite, suite_exit, suite_timeout, failing_check, too_few, wrong_total, early, unexplained = flags
        payload = deepcopy(baseline)
        setup, row = payload["setup"], payload["suites"][0]
        if setup_exit:
            setup["returncode"] = 1
        if setup_timeout:
            setup["timed_out"] = True
        if setup_error:
            setup["error"] = "Synthetic setup error"
        if wrong_suite:
            row["name"] = "Unrequired suite"
        if suite_exit:
            row["returncode"] = 1
        if suite_timeout:
            row["timed_out"] = True
        if early:
            row["completed"] = False
        if unexplained:
            row.update(skipped=True, skip_reasons=["Optional fixture", " "])
        if failing_check:
            payload["total_failed"] = row["failed"] = 1
            row["failures"] = ["Synthetic check failure"]
        if too_few:
            row["passed"] -= 1
            payload["total_passed"] -= 1
        if wrong_total:
            payload["total_passed"] += 1
        violations = verify_payload(
            payload, expected_suites=len(DEFAULT_REQUIRED_SUITES), min_checks=MINIMUM_TOTAL_CHECKS, required_suite_names=DEFAULT_REQUIRED_SUITES
        )
        assert bool(violations) == any(flags), f"Regression report {flags}: got {violations!r}"
        cases += 1
    return cases


def _build_archives(root: Path) -> list[Path]:
    addon = root / "elastic_fit"
    copytree(ADDON, addon, ignore=ignore_patterns("__pycache__", "*.pyc"))
    for name in ("_dev_mode", "_nightly.txt", "contract.pyc"):
        (addon / name).write_bytes(b"local marker")
    payload = addon / "contract-fixture.txt"
    version = deploy._read_version(addon / "__init__.py")
    archives = []
    # Vary only the payload. The release version must not substitute for the archive digest.
    with patch.object(deploy, "_ROOT", root), patch.object(deploy, "_ADDON_DIR", addon):
        for label in ("A", "B"):
            payload.write_text(label, encoding="utf-8")
            archive = deploy._build_zip(version)
            path = archive.rename(root / f"{label}.zip")
            with ZipFile(path) as packed:
                expected = {
                    f.relative_to(root).as_posix(): f.read_bytes() for f in addon.rglob("*")
                    if f.is_file() and not (f.parent == addon / "wheels" and ("-cp310-" in f.name or "-cp311-" in f.name))
                }
                for name in ("_dev_mode", "_nightly.txt", "contract.pyc"):
                    del expected[f"elastic_fit/{name}"]
                names = [member.filename for member in packed.infolist() if not member.is_dir()]
                assert sorted(names) == sorted(expected), f"Archive inventory {label}: {names!r}"
                for name, content in expected.items():
                    assert packed.read(name) == content, f"Archive {label} changed {name}"
            archives.append(path)
    return archives


def check_archives(root: Path) -> int:
    archives = _build_archives(root)
    digests = [sha256(path.read_bytes()).hexdigest() for path in archives]
    assert digests[0] != digests[1], "The fixture archives must have distinct digests"
    notes = root / "notes.txt"
    # Release policy, independent of the parser under test.
    packaged_minimum = "5.2.0"
    cases = 0
    for archive_index, digest_index, wrong_minimum, extra_field in product(range(2), range(3), (False, True), (False, True)):
        digest = digests[digest_index] if digest_index < 2 else "0" * 64
        minimum = "3.2.0" if wrong_minimum else packaged_minimum
        text = f"SHA256: {digest}\nBLENDER_MIN={minimum}\n"
        notes.write_text(text + ("UNEXPECTED=1\n" if extra_field else ""), encoding="utf-8")
        try:
            verified = verified_archive_notes(archives[archive_index], notes)
        except ValueError as exc:
            assert str(exc) == "Release metadata does not match the archive", str(exc)
            verified = None
        expected = text if archive_index == digest_index and not wrong_minimum and not extra_field else None
        assert verified == expected, f"Archive notes accepted or refused incorrectly: {(archive_index, digest_index, wrong_minimum, extra_field)}"
        cases += 1
    return cases


def check_handoff_case(root: Path, size: int, cap: int, digest_ok: bool, install_ok: bool, enable_ok: bool, save_ok: bool) -> None:
    source = root / "downloaded.zip"
    content = b"A" * size
    source.write_bytes(content)
    digest = sha256(content if digest_ok else b"B" * size).hexdigest()
    callbacks = []
    effect_order = []
    staged_paths = []

    def install(*, overwrite: bool, filepath: str) -> set[str]:
        path = Path(filepath)
        assert overwrite and path != source and path.read_bytes() == content, "Install must get the staged bytes"
        staged_paths.append(path)
        effect_order.append("install")
        return {"FINISHED"} if install_ok else {"CANCELLED"}

    def enable(*, module: str) -> set[str]:
        assert module == "elastic_fit"
        effect_order.append("enable")
        return {"FINISHED"} if enable_ok else {"CANCELLED"}

    def save() -> set[str]:
        effect_order.append("save")
        return {"FINISHED"} if save_ok else {"CANCELLED"}

    bpy = ModuleType("bpy")
    bpy.__dict__["ops"] = SimpleNamespace(preferences=SimpleNamespace(addon_install=install, addon_enable=enable), wm=SimpleNamespace(save_userpref=save))
    bpy.__dict__["app"] = SimpleNamespace(timers=SimpleNamespace(register=lambda callback, **kwargs: callbacks.append(callback)))
    with patch.dict(sys.modules, {"bpy": bpy}), patch.dict(os.environ, {"ECF_RESTART_REQUEST": "other"}), redirect_stdout(StringIO()):
        handoff = runpy.run_path(str(ADDON / "update_handoff.py"))
        script, payload = handoff["prepare"](source, digest, cap, "")
        runpy.run_path(str(script), run_name="__main__")
        assert not callbacks and script.exists() and source.exists(), "An unrelated child consumed the restart"
        os.environ["ECF_RESTART_REQUEST"] = payload
        child = runpy.run_path(str(script), run_name="__main__")
        child["register"]()
        assert len(callbacks) == 1, "The restart must register exactly one installer"
        install_once = callbacks.pop()
        install_once()
        install_once()
        assert not callbacks, "The restart scheduled extra work"
    expected = []
    if digest_ok and size <= cap:
        expected.append("install")
        if install_ok:
            expected.append("enable")
            if enable_ok:
                expected.append("save")
    case = (size, cap, digest_ok, install_ok, enable_ok, save_ok)
    assert effect_order == expected, f"Restart handoff effects {case}: got {effect_order}, expected {expected}"
    assert source.exists() == ("save" not in expected or not save_ok), f"Restart handoff retired the wrong download {case}"
    if source.exists():
        assert source.read_bytes() == content, f"Restart handoff changed the retained download {case}"
    assert not script.parent.exists() and not any(path.exists() for path in staged_paths), f"Restart handoff leaked staging files {case}"


def check_handoffs(root: Path) -> int:
    cases = 0
    for size, delta in product((1, 65536, 65537), (-1, 0, 1)):
        for outcomes in product((False, True), repeat=4):
            check_handoff_case(root, size, size + delta, *outcomes)
            cases += 1
    return cases


def main() -> None:
    if not __debug__:
        raise RuntimeError("Run without Python optimization.")
    reports = check_reports()
    with TemporaryDirectory(prefix="ecf-release-contracts-") as directory:
        root = Path(directory)
        archives = check_archives(root)
        handoffs = check_handoffs(root)
    print(f"PASS: {reports} regression reports, {archives} archive-note cases, {handoffs} restart handoffs")


if __name__ == "__main__":
    main()
