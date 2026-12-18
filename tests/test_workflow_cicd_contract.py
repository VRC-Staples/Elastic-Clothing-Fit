import ast
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml


_ROOT = Path(__file__).resolve().parents[1]


def _read_workflow(path: str) -> dict:
    workflow = yaml.safe_load((_ROOT / path).read_text(encoding="utf-8"))
    assert isinstance(workflow, dict), f"{path} must contain a workflow mapping"
    return workflow


def _triggers(workflow):
    # PyYAML's YAML 1.1 loader reads an unquoted `on` key as True.
    return workflow["on"] if "on" in workflow else workflow[True]


def _evaluate(node, context):
    if isinstance(node, ast.BoolOp):
        combine = all if isinstance(node.op, ast.And) else any
        return combine(_evaluate(value, context) for value in node.values)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
        left = _evaluate(node.left, context)
        right = _evaluate(node.comparators[0], context)
        return left.casefold() == right.casefold()
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _evaluate(node.operand, context)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in {"true", "false"}:
            return node.id == "true"
        return context[node.id]
    if isinstance(node, ast.Attribute):
        return _evaluate(node.value, context)[node.attr]
    raise AssertionError(f"Unsupported release condition: {ast.unparse(node)}")


def _setup_runs(workflow, github):
    condition = workflow["jobs"]["setup"]["if"].strip()
    condition = condition.removeprefix("${{").removesuffix("}}").strip()
    # The release condition uses comparisons and boolean operators. Parse without executing it.
    expression = condition.replace("&&", " and ").replace("||", " or ")
    return _evaluate(ast.parse(f"({expression})", mode="eval").body, {"github": github})


@pytest.fixture(scope="module")
def release():
    return _read_workflow(".github/workflows/release.yml")


def test_release_triggers_on_ci_completion_on_main(release):
    trigger = _triggers(release)["workflow_run"]
    assert trigger["workflows"] == ["CI"]
    assert trigger["types"] == ["completed"]
    assert trigger["branches"] == ["main"]


def test_release_can_be_dispatched_with_an_opt_in_hotfix(release):
    hotfix = _triggers(release)["workflow_dispatch"]["inputs"]["hotfix"]
    assert hotfix["type"] == "boolean"
    assert hotfix["default"] is False


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({}, True, id="main-push-passed"),
        pytest.param({"conclusion": "failure"}, False, id="main-push-failed"),
        pytest.param({"conclusion": "cancelled"}, False, id="main-push-cancelled"),
        pytest.param({"event": "pull_request"}, False, id="pr-run"),
        pytest.param({"head_repository": {"full_name": "example/fork"}}, False, id="foreign-run"),
        pytest.param({"head_branch": "dev"}, False, id="dev-branch"),
    ],
)
def test_automatic_release_requires_successful_main_push_in_this_repository(release, changes, expected):
    repository = "example/project"
    run = {"conclusion": "success", "event": "push", "head_repository": {"full_name": repository}, "head_branch": "main"} | changes
    github = {"event_name": "workflow_run", "ref": "refs/heads/main", "repository": repository, "event": {"workflow_run": run}}
    assert _setup_runs(release, github) is expected


@pytest.mark.parametrize(("ref", "expected"), [("refs/heads/main", True), ("refs/heads/dev", False), ("refs/tags/v1.0.0", False)])
def test_manual_release_only_runs_on_main(release, ref, expected):
    assert _setup_runs(release, {"event_name": "workflow_dispatch", "ref": ref}) is expected


def test_ci_triggers_on_main_pushes_and_pull_requests():
    triggers = _triggers(_read_workflow(".github/workflows/ci.yml"))
    assert triggers["push"]["branches"] == ["main"]
    assert triggers["pull_request"]["branches"] == ["main"]


def _expand(values, **context):
    """Substitute the simple dotted references used by the functional gate, without executing expressions."""
    def resolve(match):
        value = context
        for key in match[1].split("."):
            value = value[key]
        return value

    return {key: re.sub(r"\$\{\{\s*([\w.-]+)\s*\}\}", resolve, value) for key, value in values.items()}


@pytest.mark.parametrize(("workflow", "job"), [("ci", "ci"), ("nightly", "nightly"), ("release", "build")])
def test_blender_matrix_runs_the_functional_gate_on_the_packaged_archive(workflow, job):
    build = _read_workflow(f".github/workflows/{workflow}.yml")["jobs"][job]
    blender = _read_workflow(build["uses"])["jobs"]["blender"]
    matrix = blender["strategy"]["matrix"]["include"]
    for platform in ("windows", "linux"):
        rows = [entry for entry in matrix if entry["platform"] == platform]
        assert {entry["blender_version"] for entry in rows if entry.get("minimum")} == {"3.2.0"}
        full = [entry for entry in rows if not entry.get("minimum")]
        assert {entry["blender_version"] for entry in full} == {"3.6.23", "4.2.19", "5.1.0", "5.2.5"}
        assert {entry["python"] for entry in full} == {"3.11", "3.12", "3.13", "3.14"}
    gate_path = "./.github/actions/functional-regression"
    (gate,) = [step for step in blender["steps"] if step.get("uses") == gate_path]
    condition = gate.get("if", "true").strip().removeprefix("${{").removesuffix("}}")
    expression = ast.parse(condition.replace("!", "not ").strip(), mode="eval").body
    for entry in matrix:
        enabled = _evaluate(expression, {"matrix": {"minimum": False, **entry}})
        assert enabled == (entry["blender_version"] != "3.2.0")
        context = {
            "matrix": entry,
            "github": {"workspace": "/build workspace"},
            "needs": {"package": {"outputs": {"archive": "chosen nightly.zip"}}},
        }
        inputs = _expand(gate["with"], env=_expand(blender["env"], **context), **context)
        runner = _expand({"os": blender["runs-on"]}, **context)["os"]
        assert runner.startswith("windows" if entry["platform"] == "windows" else "ubuntu")
        assert inputs["blender-dir"] == f"blender-{entry['blender_version']}-{entry['platform']}-x64"
        assert inputs["blender-version"] == entry["blender_version"]
        assert inputs["archive"] == "/build workspace/dist/chosen nightly.zip"


@pytest.fixture
def bash():
    bash = shutil.which("bash")
    if os.name == "nt":
        git = shutil.which("git")
        git_bash = Path(git).parent.parent / "bin" / "bash.exe" if git else None
        bash = str(git_bash) if git_bash and git_bash.is_file() else None
    if not bash:
        pytest.skip("Bash is required to exercise the workflow commands")
    return bash


@pytest.mark.parametrize("scenario", ["superseded", "upload-failure", "notes-failure", "refresh", "first"])
def test_rolling_release_keeps_last_download_until_replacement_is_published(bash, tmp_path, scenario):
    job = _read_workflow(".github/workflows/nightly.yml")["jobs"]["publish-nightly"]
    publish = next(step["run"] for step in job["steps"] if "gh release create" in step.get("run", ""))
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/ElasticClothingFit-v1.1.0-nightly-202612010900.zip").touch()
    # Local release state. No GitHub credentials, repository or network.
    old = tmp_path / "old.zip"
    if scenario != "first":
        old.touch()
    commands = r'''
    export RUNNER_TEMP=. SOURCE_SHA=current GITHUB_REPOSITORY=local/test GITHUB_RUN_ID=1
    python3() { echo "SHA256: checked"; }
    git() { echo "one change"; }
    gh() {
      case "$1 $2" in
        "api repos/local/test/commits/dev")
          if [[ $SCENARIO == superseded ]]; then echo newer; else echo current; fi ;;
        "api repos/local/test/releases/tags/nightly")
          [[ -f old.zip ]] || return 1
          echo 123 ;;
        "release upload")
          [[ $SCENARIO != upload-failure ]] || return 9
          cp "$4" new.zip ;;
        "api --method")
          if [[ $3 == PATCH ]]; then echo "$*" > tag
          elif [[ $3 == DELETE && $4 == repos/local/test/releases/assets/123 ]]; then
            [[ -f new.zip && -f notes ]] || return 8
            rm old.zip
          else return 7; fi ;;
        "release edit")
          [[ $SCENARIO != notes-failure ]] || return 6
          echo "$*" > notes ;;
        "release create")
          [[ ! -f old.zip ]] || return 5
          cp "$4" new.zip
          echo "$*" > notes
          echo "$*" > tag ;;
        *) return 4 ;;
      esac
    }
    '''
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", commands + publish],
        cwd=tmp_path, env={key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if key in os.environ}
        | {"SCENARIO": scenario}, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == {"upload-failure": 9, "notes-failure": 6}.get(scenario, 0), result.stderr
    published = scenario in ("refresh", "first")
    assert old.exists() == (not published)
    assert (tmp_path / "new.zip").exists() == (published or scenario == "notes-failure")
    if published:
        assert "current" in (tmp_path / "tag").read_text()
        assert "SHA256: checked" in (tmp_path / "notes").read_text()
    else:
        assert not (tmp_path / "notes").exists()


@pytest.fixture
def run_functional_step(tmp_path, bash):
    shims = {
        "xvfb-run": '#!/bin/bash\nif [[ "$1" == -a ]]; then shift; fi\nexport ECF_TEST_XVFB=yes\nexec "$@"\n',
        "python": '#!/bin/bash\nprintf "%s\\n" "${ECF_TEST_XVFB:-no}" "$@"\nif [[ "$1" == tests/run_all.py ]]; then exit 17; fi\n',
    }
    for name, script in shims.items():
        executable = tmp_path / name
        executable.write_bytes(script.encode())
        executable.chmod(0o755)

    def run(step, inputs, platform):
        assert step["shell"] == "bash"
        env = os.environ.copy()
        for key in ("BLENDER_DIR", "RUN_ALL_JSON", "ADDON_ARCHIVE"):
            env.pop(key, None)
        env.update(_expand(step["env"], inputs=inputs, runner={"temp": "audit workspace"}))
        env["PATH"] = str(tmp_path) + os.pathsep + os.environ["PATH"]
        env["ECF_TEST_XVFB"] = "no"
        env["RUNNER_OS"] = platform
        return subprocess.run(
            [bash, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", step["run"]],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    return run


@pytest.mark.parametrize("archive", ["", "release artifacts/chosen nightly.zip"], ids=["build-from-checkout", "test-supplied-archive"])
@pytest.mark.parametrize("platform", ["Windows", "Linux"])
def test_functional_gate_checks_the_same_report_even_when_blender_fails(run_functional_step, archive, platform):
    from tools.verify_run_all_json import _build_parser

    action = _read_workflow(".github/actions/functional-regression/action.yml")
    steps = action["runs"]["steps"]
    runner = [i for i, step in enumerate(steps) if "tests/run_all.py" in step.get("run", "")]
    verifier = [i for i, step in enumerate(steps) if "tools/verify_run_all_json.py" in step.get("run", "")]
    assert len(runner) == 1, "Expected one Blender suite step"
    assert len(verifier) == 1, "Expected one independent report verifier step"
    assert runner[0] < verifier[0], "The verifier must run after the suites"
    run_step, verify_step = steps[runner[0]], steps[verifier[0]]
    condition = verify_step.get("if", "").strip().removeprefix("${{").removesuffix("}}")
    assert "".join(condition.split()) == "always()", "The report verifier must run even if the Blender step fails"

    inputs = {"blender-dir": "fixture-blender", "blender-version": "5.2.5", "archive": archive}
    run = run_functional_step(run_step, inputs, platform)
    assert run.returncode == 17, run.stdout + run.stderr
    xvfb, script, *args = run.stdout.splitlines()
    assert (xvfb, script) == ("yes" if platform == "Linux" else "no", "tests/run_all.py")
    assert args[args.index("--blender") + 1].endswith("/blender.exe" if platform == "Windows" else "/blender")
    assert "--programmatic" in args
    report = args[args.index("--json-out") + 1]
    assert report.startswith("audit workspace/") and inputs["blender-version"] in report
    if archive:
        assert args.count("--zip") == 1
        assert args[args.index("--zip") + 1] == archive
    else:
        assert "--zip" not in args

    verify = run_functional_step(verify_step, inputs, platform)
    assert verify.returncode == 0, verify.stdout + verify.stderr
    _, verifier_path, *argv = verify.stdout.splitlines()
    assert verifier_path == "tools/verify_run_all_json.py"
    parsed = _build_parser().parse_args(argv)
    assert parsed.json == report
    assert parsed.blender_version == inputs["blender-version"]
    assert parsed.archive == (Path(archive) if archive else None)
