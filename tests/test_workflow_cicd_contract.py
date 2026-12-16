import ast
import os
from pathlib import Path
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


@pytest.mark.parametrize(("workflow", "job"), [("ci", "ci"), ("nightly", "nightly"), ("release", "build")])
def test_blender_matrix_runs_the_functional_gate_on_the_packaged_archive(workflow, job):
    build = _read_workflow(f".github/workflows/{workflow}.yml")["jobs"][job]
    blender = _read_workflow(build["uses"])["jobs"]["blender"]
    matrix = blender["strategy"]["matrix"]["include"]
    assert {entry["blender_version"] for entry in matrix} == {"3.6.23", "4.2.19", "5.1.0", "5.2.5"}
    gate_path = "./.github/actions/functional-regression"
    (gate,) = [step for step in blender["steps"] if step.get("uses") == gate_path]
    assert gate["with"]["blender-version"].replace(" ", "") == "${{matrix.blender_version}}"
    assert gate["with"]["archive"].replace(" ", "") == "${{env.ADDON_ARCHIVE}}"
    assert blender["env"]["ADDON_ARCHIVE"].replace(" ", "") == "${{github.workspace}}/dist/${{needs.package.outputs.archive}}"


@pytest.fixture
def run_functional_step(tmp_path):
    bash = shutil.which("bash")
    if os.name == "nt":
        git = shutil.which("git")
        git_bash = Path(git).parent.parent / "bin" / "bash.exe" if git else None
        bash = str(git_bash) if git_bash and git_bash.is_file() else None
    if not bash:
        return pytest.skip("Bash is required to exercise the functional action commands")

    shims = {
        "xvfb-run": '#!/bin/bash\nif [[ "$1" == -a ]]; then shift; fi\nexport ECF_TEST_XVFB=yes\nexec "$@"\n',
        "python": '#!/bin/bash\nprintf "%s\\n" "${ECF_TEST_XVFB:-no}" "$@"\nif [[ "$1" == tests/run_all.py ]]; then exit 17; fi\n',
    }
    for name, script in shims.items():
        executable = tmp_path / name
        executable.write_bytes(script.encode())
        executable.chmod(0o755)

    def run(step, *, report, archive=""):
        assert step["shell"] == "bash"
        env = os.environ | {
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "BLENDER_DIR": "fixture-blender",
            "RUN_ALL_JSON": report,
            "ADDON_ARCHIVE": archive,
            "ECF_TEST_XVFB": "no",
        }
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
def test_functional_gate_checks_the_same_report_even_when_blender_fails(run_functional_step, archive):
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
    assert run_step["env"]["RUN_ALL_JSON"] == verify_step["env"]["RUN_ALL_JSON"]

    report = "audit workspace/functional report.json"
    run = run_functional_step(run_step, report=report, archive=archive)
    assert run.returncode == 17, run.stdout + run.stderr
    xvfb, script, *args = run.stdout.splitlines()
    assert (xvfb, script) == ("yes", "tests/run_all.py")
    assert "--programmatic" in args
    assert args[args.index("--json-out") + 1] == report
    if archive:
        assert args.count("--zip") == 1
        assert args[args.index("--zip") + 1] == archive
    else:
        assert "--zip" not in args

    verify = run_functional_step(verify_step, report=report, archive=archive)
    assert verify.returncode == 0, verify.stdout + verify.stderr
    assert verify.stdout.splitlines()[1:] == ["tools/verify_run_all_json.py", "--json", report]
