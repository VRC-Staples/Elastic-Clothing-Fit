from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tests import run_all
from tools import blender_runtime
from tools.verify_run_all_json import DEFAULT_REQUIRED_SUITES, verify_payload


@pytest.mark.parametrize(("banner", "flags"), [
    (b"Blender 3.6.23 LTS\n", ()),
    (b"Blender 4.1.1\r\n", ()),
    (b"startup message\nBlender 4.2.0 LTS\n", ("--offline-mode",)),
    (b"Blender 5.2.5\n", ("--offline-mode",)),
])
def test_offline_mode_depends_on_selected_executable(monkeypatch, tmp_path, banner, flags):
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: banner)
    assert blender_runtime.offline_flags(tmp_path / "blender") == flags


@pytest.fixture
def runner(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run_all.deploy, "_find_blender", lambda _override: "test-blender")
    monkeypatch.setattr(run_all.deploy, "_read_version", lambda: "1.0.0")
    monkeypatch.setattr(run_all.deploy, "_build_zip", lambda _version: tmp_path / "addon.zip")
    (tmp_path / "addon.zip").write_bytes(b"test archive")
    monkeypatch.setattr(run_all.deploy, "_run_install", lambda *_args, **kwargs: 0)
    monkeypatch.setattr(run_all, "blender_version", lambda _: (4, 1, 1))
    monkeypatch.setattr(run_all, "offline_flags", lambda _: ())
    healthy_output = "[PASS] a completed check\n" * 40

    def invoke(outcomes=None, transport=None, *, extra_args=()):
        outcomes = outcomes or {}
        calls = []

        def execute(command, **kwargs):
            calls.append(command)
            if transport:
                return transport(command, **kwargs)
            script = Path(command[command.index("--python") + 1]).name
            if "--skip" in command:
                return subprocess.CompletedProcess(command, 0, "[SKIP] Fit Pipeline did not pass\n", "")
            outcome = outcomes.get(script, (0, healthy_output + f"@@ECF_COMPLETE@@ {script}\n"))
            if isinstance(outcome, Exception):
                raise outcome
            return subprocess.CompletedProcess(command, outcome[0], outcome[1], "")

        monkeypatch.setattr(run_all.subprocess, "run", execute)
        destination = tmp_path / "result.json"
        monkeypatch.setattr(sys, "argv", ["run_all.py", "--programmatic", "--json-out", str(destination), *extra_args])
        with pytest.raises(SystemExit) as exit_info:
            run_all.main()
        return exit_info.value.code, json.loads(destination.read_text()), capsys.readouterr().out, calls

    return invoke


@pytest.mark.parametrize(
    "outcome",
    [
        (1, "[PASS] before abnormal exit\n"),
        (0, ""),
        (0, "[PASS] setup only\n"),
        (0, "[PASS] setup\n@@ECF_COMPLETE@@ suite_mesh_tools.py\n"),
        (0, "[PASS] setup\n@@ECF_COMPLETE@@ suite_ux_tabs.py\n[PASS] after checkpoint\n"),
        (0, "[PASS] setup\n@@ECF_COMPLETE@@ suite_ux_tabs.py\n@@ECF_COMPLETE@@ suite_ux_tabs.py\n"),
        subprocess.TimeoutExpired("test-blender", 300, output=b"[PASS] before timeout\n"),
        OSError("executable could not start"),
    ],
    ids=["nonzero-after-pass", "empty-success", "early-zero", "wrong-checkpoint", "premature-checkpoint",
         "duplicate-checkpoint", "timeout-after-pass", "could-not-start"],
)
def test_incomplete_suite_fails_despite_other_suites_exceeding_minimum(runner, outcome):
    code, payload, text, _calls = runner({"suite_ux_tabs.py": outcome})
    assert code == 1
    assert payload["total_passed"] >= 240
    assert payload["total_failed"] == 0
    assert "ALL SUITES PASSED" not in text
    assert verify_payload(payload, expected_suites=7, min_checks=240, required_suite_names=DEFAULT_REQUIRED_SUITES)


def test_programmatic_mode_passes_geometry_flag_to_suites_that_need_blends(runner):
    code, _payload, _text, calls = runner()
    assert code == 0
    commands_by_script = {Path(command[command.index("--python") + 1]).name: command for command in calls}
    assert "--programmatic" in commands_by_script["suite_fit_pipeline.py"]
    assert "--blend-root" not in commands_by_script["suite_fit_pipeline.py"]
    assert "--programmatic" not in commands_by_script["suite_mesh_tools.py"]


def test_supplied_archive_reaches_install_without_rebuilding(runner, monkeypatch, tmp_path):
    archive = tmp_path / "nightly artifact.zip"
    archive.write_bytes(b"archive selected by the caller")
    installed = []
    monkeypatch.setattr(run_all.deploy, "_build_zip", lambda *_args: pytest.fail("Rebuilt the selected archive"))

    def install(_blender, path, *, env):
        assert Path(env["BLENDER_USER_CONFIG"]).is_dir()
        archive.write_bytes(b"another build replaced the caller's path")
        installed.append(path.read_bytes())
        return 0

    monkeypatch.setattr(run_all.deploy, "_run_install", install)
    code, payload, _text, _calls = runner(extra_args=["--zip", str(archive)])
    assert code == 0
    assert payload["setup"]["returncode"] == 0
    assert installed == [b"archive selected by the caller"]
    assert payload["archive_sha256"] == sha256(installed[0]).hexdigest()


def test_installed_receipt_cannot_be_reused_for_different_bytes_or_blender(runner, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import check_project_contracts as checks

    archive = tmp_path / "selected.zip"
    archive.write_bytes(b"first build")
    code, payload, _, _ = runner(extra_args=["--zip", str(archive)])
    assert code == 0
    report = tmp_path / "result.json"
    monkeypatch.setattr(checks, "blender_version", lambda v: v)
    row = checks.Result()
    checks._packaged_report(report, row, archive, (4, 1, 1))
    assert len(row.notes) == len(payload["suites"])
    with pytest.raises(ValueError, match="Blender version"):
        checks._packaged_report(report, row, archive, (4, 2, 0))
    report.write_text(json.dumps(payload | {"platform": "linux" if sys.platform == "win32" else "win32"}))
    with pytest.raises(ValueError, match="platform"):
        checks._packaged_report(report, row, archive, (4, 1, 1))
    for change in ({"suite_sha256": "0" * 64}, {"programmatic": False}):
        report.write_text(json.dumps(payload | change))
        with pytest.raises(ValueError, match="programmatic"):
            checks._packaged_report(report, row, archive, (4, 1, 1))
    report.write_text(json.dumps(payload))
    archive.write_bytes(b"rebuilt with same name")
    with pytest.raises(ValueError, match="archive"):
        checks._packaged_report(report, row, archive, (4, 1, 1))


def test_regions_require_one_completed_case_per_clearance_claim(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import check_project_contracts as checks

    counts = '@@ECF_CONTRACTS@@ {"regional_cases":18,"surface_checks":13}\n'
    marker = "@@ECF_CLEARANCE_CASES@@ "
    passed = list(checks.CLEARANCE_CASES.items())
    first, second, *others = passed
    swapped = [(first[0], second[1]), (second[0], first[1]), *others]

    def receipt(cases):
        return marker + json.dumps({"passed": cases}) + "\n"

    complete = receipt(passed[::-1])
    cases = checks._clearance_cases(counts + complete)
    assert cases["Clearance.edge_reach"] == "check_projected_edge_reach"
    for invalid in (
        "", complete + complete, receipt(passed[1:]), receipt([second, second, *others]),
        receipt([*passed, first]), receipt(swapped), receipt([(None, first[1]), *passed[1:]]),
        receipt([("Clearance.unknown", first[1]), *passed[1:]]),
        receipt([(first[0], "skipped"), *passed[1:]]),
        marker + json.dumps({"passed": passed, "skipped": [first]}),
        marker + '{"passed":[],"passed":' + json.dumps(passed) + '}',
        complete + "  [SKIP] missing fixture\n", "[FAIL] assertion failed\n" + complete,
    ):
        with pytest.raises((ValueError, RuntimeError)):
            checks._clearance_cases(counts + invalid)


def test_missing_supplied_archive_does_not_uninstall(runner, monkeypatch, tmp_path):
    archive = tmp_path / "missing.zip"
    monkeypatch.setattr(run_all.deploy, "_run_install", lambda *_args: pytest.fail("Started install without the supplied ZIP"))
    code, payload, _text, calls = runner(extra_args=["--zip", str(archive)])
    assert code == 1
    assert not calls
    assert archive.name in payload["setup"]["error"]
    assert all(suite["skipped"] for suite in payload["suites"])


def test_failed_install_fails_and_records_suites_that_did_not_run(runner, monkeypatch):
    monkeypatch.setattr(run_all.deploy, "_run_install", lambda *_args, **kwargs: 1)
    code, payload, text, calls = runner()
    assert code == 1
    assert not calls
    assert payload["total_failed"] == 0
    assert all(suite["skipped"] and suite["skip_reasons"] for suite in payload["suites"])
    assert payload["setup"]["returncode"] == 1
    assert "ALL SUITES PASSED" not in text


def test_install_timeout_still_writes_a_failing_artifact(runner, monkeypatch):
    def timeout(*_args, **kwargs):
        raise subprocess.TimeoutExpired("test-blender", 180)

    monkeypatch.setattr(run_all.deploy, "_run_install", timeout)
    code, payload, text, calls = runner()
    assert code == 1
    assert not calls
    assert payload["setup"]["timed_out"] is True
    assert "ALL SUITES PASSED" not in text


def test_abnormal_fit_execution_prevents_dependent_suite(runner):
    code, payload, _text, _calls = runner({"suite_fit_pipeline.py": (1, "[PASS] before exit\n")})
    assert code == 1
    proximity = next(s for s in payload["suites"] if s["name"] == "Proximity")
    assert proximity["skipped"] and proximity["skip_reasons"]
    assert proximity["passed"] == 0


def test_complete_success_remains_accepted_by_independent_verifier(runner):
    code, payload, text, _calls = runner()
    assert code == 0
    assert payload["total_passed"] == 280
    assert payload["total_failed"] == 0
    assert "ALL SUITES PASSED" in text
    assert verify_payload(payload, expected_suites=7, min_checks=240, required_suite_names=DEFAULT_REQUIRED_SUITES) == []


@pytest.mark.parametrize(("first", "last", "expected_code"), [("fixture unavailable", "optional", 0), ("", "optional", 1), ("optional", "", 1)])
def test_partial_skip_needs_a_reason_on_every_skip_marker(runner, first, last, expected_code):
    output = f"[PASS] completed check\n  [SKIP] {first}\n[SKIP] {last}\n@@ECF_COMPLETE@@ suite_ux_tabs.py\n"
    code, payload, _text, _calls = runner({"suite_ux_tabs.py": (0, output)})
    assert code == expected_code
    suite = payload["suites"][0]
    assert suite["passed"] == 1
    assert suite["skipped"] is True
    assert suite["skip_reasons"] == [first, last]
    assert bool(verify_payload(payload, expected_suites=7, min_checks=240, required_suite_names=DEFAULT_REQUIRED_SUITES)) == bool(expected_code)


def test_failed_check_is_reported_in_json_and_fails_a_successful_exit(runner):
    output = "[PASS] completed check\n  [FAIL] expected [PASS] but value differs  \n@@ECF_COMPLETE@@ suite_ux_tabs.py\n"
    code, payload, _text, _calls = runner({"suite_ux_tabs.py": (0, output)})
    assert code == 1
    suite = payload["suites"][0]
    assert suite["passed"] == 1
    assert suite["failed"] == 1
    assert suite["failures"] == ["[FAIL] expected [PASS] but value differs"]


def test_real_child_that_prints_pass_then_exits_one_fails_run(runner):
    real_run = subprocess.run
    first = True

    def transport(command, **kwargs):
        nonlocal first
        if first:
            first = False
            return real_run([sys.executable, "-c", "print('[PASS] real child check');raise SystemExit(1)"], **kwargs)
        script = Path(command[command.index("--python") + 1]).name
        return subprocess.CompletedProcess(command, 0, "[PASS] other completed check\n" * 40 + f"@@ECF_COMPLETE@@ {script}\n", "")

    code, payload, text, _calls = runner(transport=transport)
    assert code == 1
    assert payload["total_passed"] == 241
    assert payload["total_failed"] == 0
    assert "[PASS] real child check" in text
    assert payload["suites"][0]["returncode"] == 1
