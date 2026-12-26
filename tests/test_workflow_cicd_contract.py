import os
import pathlib
import shutil
import subprocess

import pytest
import yaml


_WORKFLOWS_DIR = pathlib.Path(__file__).parent.parent / ".github" / "workflows"
_NIGHTLY = _WORKFLOWS_DIR / "nightly.yml"
_RELEASE = _WORKFLOWS_DIR / "release.yml"
_CI = _WORKFLOWS_DIR / "ci.yml"


def _text(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Nightly workflow contract
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def nightly():
    return yaml.safe_load(_text(_NIGHTLY))


def test_main_schedules_nightly_without_release_permissions(nightly):
    triggers = nightly.get("on", nightly.get(True))
    assert triggers["schedule"] and "workflow_dispatch" in triggers
    assert "push" not in triggers
    assert nightly["permissions"] == {}
    job, = nightly["jobs"].values()
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["permissions"] == {"actions": "write"}


@pytest.mark.parametrize("exit_code", [0, 9], ids=["accepted", "rejected"])
def test_main_dispatches_once_to_dev_and_propagates_failure(nightly, tmp_path, exit_code):
    job, = nightly["jobs"].values()
    step, = job["steps"]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert not step.get("continue-on-error") and not job.get("continue-on-error")
    git = shutil.which("git")
    bash = str(pathlib.Path(git).parents[1] / "bin/bash.exe") if os.name == "nt" and git else shutil.which("bash")
    if not bash or not pathlib.Path(bash).is_file():
        pytest.skip("Bash is required to exercise the workflow command")

    # No real CLI, credentials, or network. Record each argument separately.
    prelude = r'''
    PATH=
    gh() { printf '%s\n' "$@" >> calls; return "$RESULT"; }
    '''
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", "-c", prelude + step["run"]],
        cwd=tmp_path,
        env={"GITHUB_REPOSITORY": "example/fixture", "RESULT": str(exit_code), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
        check=False,
    )
    assert (tmp_path / "calls").read_text().splitlines() == ["workflow", "run", "nightly.yml", "--repo", "example/fixture", "--ref", "dev"]
    assert result.returncode == exit_code


# ---------------------------------------------------------------------------
# Stable release workflow contract
# ---------------------------------------------------------------------------

def test_release_triggers_on_ci_completion_on_main():
    text = _text(_RELEASE)
    assert "workflow_run:" in text
    assert 'workflows: ["CI"]' in text
    assert "types: [completed]" in text
    assert "branches: [main]" in text


def test_release_triggers_on_workflow_dispatch_with_hotfix_input():
    text = _text(_RELEASE)
    assert "workflow_dispatch:" in text
    assert "hotfix:" in text


def test_release_skips_when_ci_failed():
    text = _text(_RELEASE)
    assert "workflow_run.conclusion == 'success'" in text


def test_release_reads_version_from_bl_info():
    text = _text(_RELEASE)
    assert "python tools/deploy.py meta --field version" in text


def test_release_compares_version_to_latest_release():
    text = _text(_RELEASE)
    assert "releases/latest" in text
    assert "should_release" in text


def test_release_sources_blender_min_from_metadata():
    text = _text(_RELEASE)
    assert "python tools/deploy.py meta --field blender-min" in text
    assert "BLENDER_MIN" in text


def test_release_creates_tag_automatically():
    text = _text(_RELEASE)
    assert "create_tag" in text
    assert "git/refs" in text


def test_release_has_duplicate_tag_guard():
    text = _text(_RELEASE)
    assert "Guard against duplicate tag" in text
    assert "already exists" in text


def test_release_never_runs_blender():
    text = _text(_RELEASE)
    assert "xvfb" not in text
    assert "blender-cache" not in text
    assert "Download Blender" not in text


def test_release_build_uses_skip_test():
    text = _text(_RELEASE)
    assert "--skip-test" in text


def test_release_never_publishes_nightly():
    text = _text(_RELEASE)
    assert "publish-nightly" not in text
    assert "--nightly" not in text


# ---------------------------------------------------------------------------
# CI workflow contract
# ---------------------------------------------------------------------------

def test_ci_triggers_on_push_to_main_and_prs():
    text = _text(_CI)
    assert "push:" in text
    assert "- main" in text
    assert "pull_request:" in text


def test_ci_does_not_fire_on_dev_push():
    text = _text(_CI)
    assert "branches-ignore:" not in text


def test_ci_runs_full_blender_matrix():
    text = _text(_CI)
    assert 'blender_version: "3.6.23"' in text
    assert 'blender_version: "4.2.19"' in text
    assert 'blender_version: "5.1.0"' in text
    assert "xvfb" in text
    assert "run_all.py" in text
    assert "--programmatic" in text
    assert "--expected-suites 7" in text
    assert "--min-checks 240" in text


def test_ci_baseline_steps():
    text = _text(_CI)
    assert "actions/setup-python@v5" in text
    assert "ruff check elastic_fit/ tests/ tools/" in text
    assert "pytest tests/" in text
    assert "python tests/verify_updater.py" in text


def test_ci_never_publishes_a_release():
    text = _text(_CI)
    assert "gh release" not in text
    assert "publish-release" not in text
    assert "publish-nightly" not in text
