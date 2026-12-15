import hashlib
import json
import os as _os

import pytest

collect_ignore = [
    _os.path.join(_os.path.dirname(__file__), "test_deployment_install.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_phase1.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_phase2.py"),
    _os.path.join(_os.path.dirname(__file__), "test_deployment_uninstall.py"),
]


@pytest.fixture
def native_artifacts(tmp_path):
    """Distinct archive bytes per platform, not executable test libraries."""
    root = tmp_path / "native"
    for target, name in (
        ("windows-x64", "ecf_tree.dll"),
        ("macos-arm64", "libecf_tree.dylib"),
        ("macos-x64", "libecf_tree.dylib"),
        ("linux-x64", "libecf_tree.so"),
    ):
        directory = root / target
        directory.mkdir(parents=True)
        content = target.encode()
        (directory / name).write_bytes(content)
        (directory / "licenses.txt").write_bytes(b"License notice")
        info = {"abi": 1, "target": target, "sha256": hashlib.sha256(content).hexdigest()}
        (directory / "manifest.json").write_text(json.dumps(info), encoding="utf-8")
    return root
