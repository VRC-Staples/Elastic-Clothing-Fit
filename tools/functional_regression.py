"""Required coverage for the functional regression gate."""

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
