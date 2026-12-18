"""Required coverage for the functional regression gate."""

from hashlib import sha256
from pathlib import Path
from typing import NamedTuple


class FunctionalSuite(NamedTuple):
    name: str
    script: str
    needs_blend_root: bool


REQUIRED_SUITES = (
    FunctionalSuite("UX Tabs", "suite_ux_tabs.py", False),
    FunctionalSuite("Fit Pipeline", "suite_fit_pipeline.py", True),
    FunctionalSuite("Proximity", "suite_proximity.py", True),
    FunctionalSuite("Armature Tools", "suite_armature_tools.py", True),
    FunctionalSuite("Mesh Tools", "suite_mesh_tools.py", False),
    FunctionalSuite("Proxy Hull", "suite_proxy_hull.py", True),
    FunctionalSuite("VG Stability", "suite_vg_stability.py", True),
)
MINIMUM_TOTAL_CHECKS = 240


def suite_fingerprint() -> str:
    """Reject stale installed results after edits to suites, fixtures or the runner."""
    root = Path(__file__).resolve().parents[1]
    tests = root / "tests"
    tools = root / "tools"
    digest = sha256()
    for path in (tests / "run_all.py", tools / "functional_regression.py", tools / "blender_outcome.py",
                 tools / "deploy.py", tools / "blender_runtime.py", *sorted(tests.glob("test_deployment_*.py")),
                 *sorted((tests / "blender_suites").glob("*.py"))):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()
