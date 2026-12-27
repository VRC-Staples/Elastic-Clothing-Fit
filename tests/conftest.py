import hashlib
from importlib import import_module
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec
import json
import os as _os
from pathlib import Path
import sys

import pytest

collect_ignore = [
    _os.path.join(_os.path.dirname(__file__), "test_deployment_install.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_phase1.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_phase2.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_uninstall.py"),
]


@pytest.fixture(scope="module")
def candidate_core():
    """Load the numerical package without importing the Blender add-on entry point."""
    spec = ModuleSpec("_ecf_candidate_host_tests", loader=None, is_package=True)
    spec.submodule_search_locations = [str(Path(__file__).resolve().parents[1] / "elastic_fit")]
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, spec.name, module_from_spec(spec))
        try:
            yield import_module(f"{spec.name}.candidates")
        finally:
            for name in tuple(sys.modules):
                if name.startswith(f"{spec.name}."):
                    del sys.modules[name]


@pytest.fixture
def native_artifacts(tmp_path):
    """Distinct archive bytes per platform, not executable test libraries."""
    root = tmp_path / "native"
    for target, name in (
        ("windows-x64", "ecf_tree.dll"),
        ("linux-x64", "libecf_tree.so"),
    ):
        directory = root / target
        directory.mkdir(parents=True)
        content = target.encode()
        (directory / name).write_bytes(content)
        (directory / "licenses.txt").write_bytes(b"License notice")
        info = {"abi": 2, "target": target, "sha256": hashlib.sha256(content).hexdigest()}
        (directory / "manifest.json").write_text(json.dumps(info), encoding="utf-8")
    return root
