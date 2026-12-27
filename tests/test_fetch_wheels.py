import hashlib
from importlib import import_module
import io
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from tools import fetch_wheels


@pytest.mark.parametrize("fault", [None, "missing", "corrupt", "truncated"])
def test_fetch_wheels_refreshes_host_and_blender_without_requiring_legacy_python(monkeypatch, tmp_path, fault):
    platforms = (
        "win_amd64",
        "manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64",
    )
    expected = {f"pykdtree-1.4.3-{python}-{python}-{platform}.whl" for python in ("cp311", "cp313") for platform in platforms}
    excluded = {
        "pykdtree-1.4.3-cp310-cp310-win_amd64.whl",
        "pykdtree-1.4.3-cp311-cp311-macosx_13_0_x86_64.whl",
        "pykdtree-1.4.3-cp311-cp311-macosx_14_0_arm64.whl",
        "pykdtree-1.4.3-cp313-cp313t-win_amd64.whl",
        "pykdtree-1.4.3-cp313-cp313-win_arm64.whl",
        "pykdtree-1.4.3-cp312-cp312-win_amd64.whl",
        "pykdtree-1.4.3.tar.gz",
    }
    files = {f"https://files.example/{name}": name.encode("ascii") for name in expected | excluded}
    metadata_url = "https://pypi.org/pypi/pykdtree/1.4.3/json"
    files[metadata_url] = json.dumps(
        {
            "info": {"version": "1.4.3"},
            "urls": [
                {"filename": url.rsplit("/", 1)[-1], "size": len(data), "url": url, "digests": {"sha256": hashlib.sha256(data).hexdigest()}}
                for url, data in files.items()
                if not (fault == "missing" and url.endswith("cp311-cp311-win_amd64.whl"))
            ],
        },
    ).encode("utf-8")

    def open_fixture(url, *, timeout):
        data = files[url]
        if url.endswith("cp311-cp311-win_amd64.whl"):
            if fault == "corrupt":
                data = b"X" + data[1:]
            elif fault == "truncated":
                data = data[:-1]
        return io.BytesIO(data)

    destination = tmp_path / "wheels"
    destination.mkdir()
    previous = {"pykdtree-1.4.2-cp311-cp311-win_amd64.whl": b"previous build", "pykdtree-1.4.3-cp313-cp313-win_amd64.whl": b"corrupt cached file"}
    for name, data in previous.items():
        (destination / name).write_bytes(data)
    monkeypatch.setattr(fetch_wheels, "_ROOT", tmp_path)
    monkeypatch.setattr(fetch_wheels, "_WHEELS_DIR", destination)
    monkeypatch.setattr(fetch_wheels.urllib.request, "urlopen", open_fixture)
    monkeypatch.setattr(sys, "argv", ["fetch_wheels.py", "--version", "1.4.3"])

    if fault:
        with pytest.raises(ValueError, match="Missing pykdtree wheels|Size or SHA-256 mismatch"):
            fetch_wheels.main()
        assert {path.name: path.read_bytes() for path in destination.iterdir()} == previous
    else:
        fetch_wheels.main()
        assert {path.name: path.read_bytes() for path in destination.iterdir()} == {name: files[f"https://files.example/{name}"] for name in expected}


@pytest.fixture
def wheel_runtime(monkeypatch, tmp_path):
    addon = Path(__file__).resolve().parents[1] / "elastic_fit"
    package = ModuleType("ecf_wheel_contract")
    package.__path__ = [str(addon)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, "bpy", ModuleType("bpy"))
    runtime = import_module(f"{package.__name__}.deps")
    monkeypatch.setattr(runtime, "__file__", str(tmp_path / "deps.py"))
    monkeypatch.setattr(runtime, "_python_tag", lambda: "cp313")
    monkeypatch.setattr(runtime, "_modules_path", lambda: str(tmp_path / "modules"))
    monkeypatch.setattr(runtime, "_ensure_sys_path", lambda _: None)
    (tmp_path / "wheels").mkdir()
    yield runtime
    for name in tuple(sys.modules):
        if name.startswith(f"{package.__name__}."):
            del sys.modules[name]


@pytest.mark.parametrize(
    ("tags", "platform_tag", "free_threaded", "compatible"),
    [
        ("cp313-cp313t-win_amd64", "win_amd64", False, False),
        ("cp313t-cp313-win_amd64", "win_amd64", False, False),
        ("cp313-cp313-not_win_amd64", "win_amd64", False, False),
        ("cp313-cp313-win_amd64", "", False, False),
        ("cp313-cp313-win_amd64", "win_amd64", False, True),
        ("cp313-cp313-manylinux_2_28_x86_64.manylinux2014_x86_64", "manylinux2014_x86_64", False, True),
        ("cp313-cp313-win_amd64", "win_amd64", True, False),
        ("cp313-cp313t-win_amd64", "win_amd64", True, True),
    ],
)
def test_runtime_installs_only_a_compatible_wheel(monkeypatch, tmp_path, wheel_runtime, tags, platform_tag, free_threaded, compatible):
    candidate = tmp_path / "wheels" / f"pykdtree-1.4.3-{tags}.whl"
    candidate.touch()
    calls = []
    imports = iter((False, True))
    monkeypatch.setattr(wheel_runtime, "_platform_tag", lambda: platform_tag)
    monkeypatch.setattr(wheel_runtime, "sysconfig", SimpleNamespace(get_config_var=lambda key: free_threaded if key == "Py_GIL_DISABLED" else None))
    monkeypatch.setattr(wheel_runtime, "_try_import", lambda: next(imports))
    monkeypatch.setattr(wheel_runtime.subprocess, "check_call", lambda args, **_: calls.append(Path(args[-1])))

    assert wheel_runtime.attempt_import() is compatible
    assert calls == ([candidate] if compatible else [])


@pytest.mark.parametrize("python", ["cp312", "cp313", "cp314"])
def test_no_matching_wheel_selects_blender_without_an_install(monkeypatch, tmp_path, wheel_runtime, python):
    (tmp_path / "wheels" / "pykdtree-1.4.3-cp311-cp311-win_amd64.whl").touch()
    monkeypatch.setattr(wheel_runtime, "_python_tag", lambda: python)
    monkeypatch.setattr(wheel_runtime, "_platform_tag", lambda: "win_amd64")
    monkeypatch.setattr(wheel_runtime, "_try_import", lambda: False)
    monkeypatch.setattr(wheel_runtime.subprocess, "check_call", lambda *args, **kwargs: pytest.fail("Cannot install a CPython 3.11 wheel"))
    assert not wheel_runtime.attempt_import()
    assert wheel_runtime.follow_backend() is None


def test_no_modules_folder_does_not_install_in_the_working_directory(monkeypatch, tmp_path, wheel_runtime):
    (tmp_path / "wheels" / "pykdtree-1.4.3-cp313-cp313-win_amd64.whl").touch()
    monkeypatch.setattr(wheel_runtime, "_platform_tag", lambda: "win_amd64")
    monkeypatch.setattr(wheel_runtime, "_modules_path", lambda: "")
    monkeypatch.setattr(wheel_runtime, "_try_import", lambda: False)
    monkeypatch.setattr(wheel_runtime.subprocess, "check_call", lambda *args, **kwargs: pytest.fail("Missing install target"))
    assert not wheel_runtime.attempt_import()
    assert wheel_runtime.follow_backend() is None
