from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
import pathlib
import runpy
import signal
import subprocess
import sys
import textwrap
from types import SimpleNamespace
import zipfile

import pytest
from tests.test_deployment_profile import UserInstall

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "tools"))
import deploy
from tools import build_native


def test_blender_selection_never_substitutes_a_different_install(monkeypatch, tmp_path):
    requested = tmp_path / "requested.exe"
    configured = tmp_path / "configured.exe"
    requested.touch()
    configured.touch()
    monkeypatch.setattr(deploy.shutil, "which", lambda _: "other-blender")
    monkeypatch.setenv("BLENDER_PATH", str(configured))
    assert deploy._find_blender(requested) == str(requested.resolve())
    assert deploy._find_blender() == str(configured.resolve())
    requested.unlink()
    assert deploy._find_blender(requested) is None
    configured.unlink()
    assert deploy._find_blender() is None


@pytest.mark.parametrize("choice", ["0", "-1"])
def test_out_of_range_choice_does_not_select_an_archive(monkeypatch, tmp_path, choice):
    for name in ("1.0.0", "1.0.1"):
        (tmp_path / f"ElasticClothingFit-v{name}.zip").touch()
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr("builtins.input", lambda _: choice)
    monkeypatch.setattr(sys, "argv", ["deploy.py", "select", "--skip-test"])
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 1


@pytest.mark.parametrize("interactive", [False, True])
def test_select_redirects_legacy_zip_to_manual_install_before_probing_blender(monkeypatch, tmp_path, capsys, interactive):
    path = tmp_path / ("ElasticClothingFit-v1.0.6.zip" if interactive else "renamed.zip")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("elastic_fit/__init__.py", 'bl_info = {"version": (1, 0, 6), "blender": (3, 2, 0)}\n')
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr("builtins.input", lambda _: "1")
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: pytest.fail("Probed Blender for a legacy ZIP"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Started a deployment phase"))
    blender = tmp_path / "blender"
    blender.touch()
    argv = ["deploy.py", "select", "--blender", str(blender)]
    if not interactive:
        argv.extend(["--zip", str(path)])
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 1
    output = capsys.readouterr().out
    assert "legacy ZIP" in output and "5.2" in output
    assert "manually install ElasticClothingFit-v1.0.6.zip" in output and "releases/tag/v1.0.6" in output


def test_select_only_does_not_require_valid_metadata_or_blender(monkeypatch, tmp_path, capsys):
    path = tmp_path / "unverified.zip"
    path.touch()
    monkeypatch.setattr(deploy, "_find_blender", lambda _: pytest.fail("Looked for Blender"))
    monkeypatch.setattr(sys, "argv", ["deploy.py", "select", "--zip", str(path), "--skip-test"])
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 0
    assert f"Selected: {path}" in capsys.readouterr().out


@pytest.mark.parametrize("minimum,version", [((5, 2, 0), "5.1.99"), ((5, 2, 6), "5.2.5")])
def test_select_requires_both_source_and_archive_compatibility_before_testing(monkeypatch, tmp_path, capsys, minimum, version):
    path = tmp_path / "candidate.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("elastic_fit/__init__.py", f'bl_info = {{"blender": {minimum}}}\n')
    blender = tmp_path / "blender"
    blender.touch()
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: f"Blender {version}\n".encode())
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Started an incompatible deployment phase"))
    monkeypatch.setattr(sys, "argv", ["deploy.py", "select", "--zip", str(path), "--blender", str(blender)])
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 1
    output = capsys.readouterr().out
    assert version in output and ".".join(map(str, minimum)) in output
    assert "PHASE 1" not in output


def test_failed_packaging_keeps_last_complete_archive(monkeypatch, tmp_path):
    previous = tmp_path / "ElasticClothingFit-v9.0.0.zip"
    previous.write_bytes(b"complete release")
    addon = tmp_path / "elastic_fit"
    addon.mkdir()
    (addon / "__init__.py").touch()

    def full_disk(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(zipfile.ZipFile, "open", full_disk)
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", addon)
    with pytest.raises(OSError, match="disk full"):
        deploy._build_zip("9.0.0")
    assert previous.read_bytes() == b"complete release"
    assert set(tmp_path.iterdir()) == {addon, previous}


@pytest.mark.parametrize("command", ["build", "install"])
def test_source_only_commands_preserve_an_existing_universal_zip(monkeypatch, tmp_path, command):
    addon = tmp_path / "elastic_fit"
    addon.mkdir()
    (addon / "__init__.py").write_bytes(b"# candidate\n")
    canonical = tmp_path / "ElasticClothingFit-v1.0.0.zip"
    with zipfile.ZipFile(canonical, "w") as archive:
        archive.writestr("elastic_fit/native/windows-x64/ecf_tree.dll", b"universal build")
    original = canonical.read_bytes()
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", addon)
    monkeypatch.setattr(deploy, "_read_version", lambda: "1.0.0")
    monkeypatch.setattr(deploy, "_find_blender", lambda _: "test-blender")
    entries = []

    def install(_blender, path):
        assert path.name == canonical.name and path != canonical
        with zipfile.ZipFile(path) as archive:
            assert archive.namelist() == ["elastic_fit/__init__.py"]
        entries.append(path)
        return 0

    monkeypatch.setattr(deploy, "_run_install", install)
    monkeypatch.setattr(sys, "argv", ["deploy.py", command] + (["--skip-test"] if command == "build" else []))
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert canonical.read_bytes() == original
    if command == "build":
        assert result.value.code == 1
        assert not entries
    else:
        assert result.value.code == 0
        [scratch] = entries
        assert not scratch.exists()


class TestParseZipVersion:
    def test_standard_filename(self):
        assert deploy._parse_zip_version("ElasticClothingFit-v1.0.5.zip") == (1, 0, 5)

    def test_no_version_returns_zeros(self):
        assert deploy._parse_zip_version("noversion.zip") == (0, 0, 0)

    def test_multi_digit(self):
        assert deploy._parse_zip_version("ElasticClothingFit-v10.20.300.zip") == (10, 20, 300)

    def test_version_in_path(self):
        assert deploy._parse_zip_version(r"C:\builds\ElasticClothingFit-v2.1.0.zip") == (2, 1, 0)


class TestReadVersion:
    def test_reads_version(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text(
            textwrap.dedent("""
                bl_info = {
                    "name": "Test Addon",
                    "version": (1, 2, 3),
                }
            """),
            encoding="utf-8",
        )
        assert deploy._read_version(init_py) == "1.2.3"

    def test_missing_version_raises(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text("# no bl_info here", encoding="utf-8")
        with pytest.raises(ValueError, match=r"bl_info\['version'\]"):
            deploy._read_version(init_py)

    def test_version_with_spaces(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text('bl_info = {"version"  :  ( 2 , 0 , 1 ),}', encoding="utf-8")
        assert deploy._read_version(init_py) == "2.0.1"


class TestReadBlenderMin:
    def test_reads_blender_min(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text(
            textwrap.dedent("""
                bl_info = {
                    "blender": (3, 6, 23),
                }
            """),
            encoding="utf-8",
        )
        assert deploy._read_blender_min(init_py) == "3.6.23"

    def test_missing_blender_tuple_raises(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text('bl_info = {"version": (1, 0, 0)}', encoding="utf-8")
        with pytest.raises(ValueError, match=r"bl_info\['blender'\]"):
            deploy._read_blender_min(init_py)

    def test_negative_tuple_value_raises(self, tmp_path):
        init_py = tmp_path / "__init__.py"
        init_py.write_text('bl_info = {"blender": (3, -2, 0)}', encoding="utf-8")
        with pytest.raises(ValueError, match="non-negative integers"):
            deploy._read_blender_min(init_py)


class TestValidateReleaseTag:
    def _init_with_version(self, tmp_path, version_tuple: str):
        init_py = tmp_path / "__init__.py"
        init_py.write_text(
            f'bl_info = {{"version": {version_tuple}, "blender": (3, 2, 0)}}',
            encoding="utf-8",
        )
        return init_py

    def test_accepts_matching_semver_tag(self, tmp_path):
        init_py = self._init_with_version(tmp_path, "(1, 2, 3)")
        ok, expected, message = deploy._validate_release_tag("v1.2.3", init_py)
        assert ok is True
        assert expected == "v1.2.3"
        assert "matches addon version" in message

    def test_rejects_missing_v_prefix(self, tmp_path):
        init_py = self._init_with_version(tmp_path, "(1, 2, 3)")
        ok, expected, message = deploy._validate_release_tag("1.2.3", init_py)
        assert ok is False
        assert expected == "v1.2.3"
        assert "malformed" in message

    def test_rejects_mismatched_version(self, tmp_path):
        init_py = self._init_with_version(tmp_path, "(1, 2, 3)")
        ok, expected, message = deploy._validate_release_tag("v1.2.4", init_py)
        assert ok is False
        assert expected == "v1.2.3"
        assert "does not match addon version" in message

    def test_rejects_non_semver_shape(self, tmp_path):
        init_py = self._init_with_version(tmp_path, "(1, 2, 3)")
        ok, expected, message = deploy._validate_release_tag("v1.2", init_py)
        assert ok is False
        assert expected == "v1.2.3"
        assert "malformed" in message


def test_nightly_filename_and_marker_share_one_clock_read(monkeypatch, tmp_path):
    addon = tmp_path / "elastic_fit"
    addon.mkdir()
    (addon / "_nightly.txt").write_text("202601010000 stale", encoding="utf-8")
    moments = iter((deploy.datetime.datetime(2026, 11, 30, 23, 59), deploy.datetime.datetime(2026, 12, 1)))

    class Clock:
        @staticmethod
        def now():
            return next(moments)

    monkeypatch.setattr(deploy, "datetime", type("FakeDatetime", (), {"datetime": Clock}))
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", addon)
    monkeypatch.setattr(deploy.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "abc1234\n"))
    archive_path = deploy._build_zip("9.0.0", nightly=True)

    assert archive_path.name == "ElasticClothingFit-v9.0.0-nightly-202611302359.zip"
    marker = "elastic_fit/_nightly.txt"
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.namelist().count(marker) == 1
        assert archive.read(marker) == b"202611302359 abc1234"
    with zipfile.ZipFile(deploy._build_zip("9.0.0")) as archive:
        assert marker not in archive.namelist()


def test_native_build_uses_cargos_current_artifact_not_a_stale_release_directory(monkeypatch, tmp_path):
    target = "windows-x64"
    name = "ecf_tree.dll"
    stale = tmp_path / "release" / name
    fresh = tmp_path / "x86_64-pc-windows-msvc" / "release" / name
    for library in (stale, fresh):
        library.parent.mkdir(parents=True)
        library.write_bytes(b"old binary" if library == stale else b"current binary")

    def cargo(command, **kwargs):
        if "metadata" in command:
            result = {"target_directory": str(tmp_path), "resolve": {"root": "tree"}, "packages": []}
        else:
            result = {"reason": "compiler-artifact", "package_id": "tree", "filenames": [str(fresh)]}
        return json.dumps(result).encode()

    monkeypatch.setattr(build_native.native, "host_target", lambda: target)
    monkeypatch.setattr(build_native.subprocess, "check_output", cargo)
    output = build_native.build(tmp_path / "distribution")
    assert output.read_bytes() == b"current binary"
    binary, _ = build_native.native.verified_binary(output.parent, target)
    assert binary == b"current binary"


@pytest.mark.parametrize("damage", ["missing", "changed", "wrong-platform", "no-license"])
def test_incomplete_release_cannot_replace_archive(monkeypatch, tmp_path, native_artifacts, damage):
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", tmp_path / "elastic_fit")
    archive = tmp_path / f"ElasticClothingFit-v{deploy._read_version()}.zip"
    archive.write_bytes(b"previous release")
    directory = native_artifacts / "linux-x64"
    library = directory / "libecf_tree.so"
    if damage == "missing":
        library.unlink()
    elif damage == "changed":
        library.write_bytes(b"wrong data")
    elif damage == "wrong-platform":
        manifest = directory / "manifest.json"
        info = json.loads(manifest.read_bytes())
        info["target"] = "windows-x64"
        manifest.write_text(json.dumps(info), encoding="utf-8")
    else:
        (directory / "licenses.txt").unlink()
    monkeypatch.setattr(sys, "argv", ["deploy.py", "build", "--skip-test", "--native-dir", str(native_artifacts)])
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code != 0
    assert archive.read_bytes() == b"previous release"


def test_universal_zip_contains_only_verified_native_members(monkeypatch, tmp_path, native_artifacts):
    addon = tmp_path / "elastic_fit"
    (addon / "native").mkdir(parents=True)
    (addon / "native" / "stale.dll").touch()
    (native_artifacts / "linux-x64" / "private.npz").touch()
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", addon)
    monkeypatch.setattr(sys, "argv", ["deploy.py", "build", "--skip-test", "--native-dir", str(native_artifacts)])
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 0
    with zipfile.ZipFile(next(tmp_path.glob("*.zip"))) as archive:
        expected = {
            f"elastic_fit/native/{entry.relative_to(native_artifacts).as_posix()}": entry
            for entry in native_artifacts.glob("*/*")
            if entry.suffix != ".npz"
        }
        assert sorted(archive.namelist()) == sorted(expected)
        for name, entry in expected.items():
            if entry.suffix == ".json":
                assert json.loads(archive.read(name)) == json.loads(entry.read_bytes())
            else:
                assert archive.read(name) == entry.read_bytes()


def test_archive_metadata_requires_a_blender_minimum_in_bl_info(tmp_path):
    archive_path = tmp_path / "release.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("elastic_fit/__init__.py", 'bl_info = {"version": (9, 0, 0)}\n# "blender": (4, 2, 0)\n')

    with pytest.raises(ValueError, match=r"bl_info\['blender'\]"):
        deploy._archive_release_metadata(archive_path)


@pytest.mark.parametrize(
    "phases",
    [
        [(1, "[PASS] before abnormal exit"), (0, "[PASS] next phase")],
        [(0, "[PASS] first phase"), (2, "[PASS] before abnormal exit")],
        [(0, ""), (0, "[PASS] next phase")],
        [(0, "[PASS] early"), (0, "[PASS] next phase")],
        [(0, "[PASS] first phase\n[SKIP] optional\n[SKIP]"), (0, "[PASS] next phase")],
    ],
    ids=["first-phase-nonzero", "second-phase-nonzero", "empty-phase", "early-success", "blank-skip"],
)
def test_deployment_rejects_incomplete_phases(monkeypatch, phases):
    results = iter(phases)

    def run_phase(_blender, script, *_args):
        code, output = next(results)
        if output != "[PASS] early":
            output += f"\n@@ECF_COMPLETE@@ {script.name}"
        return code, output

    monkeypatch.setattr(deploy, "_run_phase", run_phase)
    assert deploy._run_tests("test-blender", pathlib.Path("test.zip")) == 1


def test_deployment_accepts_two_completed_phases(monkeypatch):
    monkeypatch.setattr(deploy, "_run_phase", lambda _, script, *_args: (0, f"[PASS] completed check\n[SKIP] optional\n@@ECF_COMPLETE@@ {script.name}"))
    assert deploy._run_tests("test-blender", pathlib.Path("test.zip")) == 0


def test_deployment_reports_failed_checks_even_with_successful_exit(monkeypatch, capsys):
    phases = iter(
        [
            (0, "  [PASS] addon installed\n  [FAIL] efit_props not found\n  [PASS] cleanup ok"),
            (0, "[PASS] next phase"),
        ]
    )
    def run_phase(_blender, script, *_args):
        code, output = next(phases)
        return code, output + f"\n@@ECF_COMPLETE@@ {script.name}"

    monkeypatch.setattr(deploy, "_run_phase", run_phase)
    assert deploy._run_tests("test-blender", pathlib.Path("test.zip")) == 1
    output = capsys.readouterr().out
    assert "  [PHASE_1] [FAIL] efit_props not found\n" in output
    assert "[ERROR] PHASE_1 did not pass: returncode=0, passed=2, failed=1\n" in output


@pytest.mark.parametrize("functional", [False, True])
def test_test_installations_share_a_disposable_profile_and_never_clean_the_live_profile(monkeypatch, tmp_path, functional):
    cache = tmp_path / "AppData" / "Roaming" / "Blender Foundation" / "Blender" / "5.2" / "scripts" / "addons" / "elastic_fit" / "__pycache__"
    cache.mkdir(parents=True)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("BLENDER_USER_SCRIPTS", str(tmp_path))
    monkeypatch.setenv("BLENDER_SYSTEM_SCRIPTS", str(tmp_path))
    monkeypatch.setattr(deploy, "offline_flags", lambda _: ("--offline-mode",))
    monkeypatch.setattr(deploy, "blender_version", lambda _: (5, 2, 5))
    profiles = []

    def execute(command, *, env, **kwargs):
        assert "--offline-mode" in command and "--disable-autoexec" in command
        assert "BLENDER_SYSTEM_SCRIPTS" not in env
        config = pathlib.Path(env["BLENDER_USER_CONFIG"])
        scripts = pathlib.Path(env["BLENDER_USER_SCRIPTS"])
        assert scripts != tmp_path and config != scripts and config.is_dir() and scripts.is_dir()
        marker = scripts / "first-phase"
        if profiles:
            assert marker.read_bytes() == b"first phase"
        else:
            marker.write_bytes(b"first phase")
        profiles.append((config, scripts))
        script = pathlib.Path(command[command.index("--python") + 1]).name
        return subprocess.CompletedProcess(command, 0, f"[PASS] tested\n@@ECF_COMPLETE@@ {script}", "")

    monkeypatch.setattr(deploy.subprocess, "run", execute)
    if functional:
        with deploy.isolated_profile() as env:
            assert deploy._run_install("test-blender", pathlib.Path("test.zip"), env=env) == 0
    else:
        path = tmp_path / "candidate.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("elastic_fit/__init__.py", 'bl_info = {"blender": (5, 2, 0)}\nraise RuntimeError("Do not import")\n')
        blender = tmp_path / "blender"
        blender.touch()
        monkeypatch.setattr(sys, "argv", ["deploy.py", "select", "--zip", str(path), "--blender", str(blender)])
        with pytest.raises(SystemExit) as result:
            deploy.main()
        assert result.value.code == 0
    assert len(profiles) == 2 and profiles[0] == profiles[1]
    assert all(not path.exists() for path in profiles[0])
    assert cache.is_dir()


@pytest.mark.parametrize("version", ["3.2.0", "3.6.23", "4.2.19", "5.1.99"])
def test_legacy_install_is_refused_before_uninstall(monkeypatch, capsys, tmp_path, version):
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: f"Blender {version}\n".encode())
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Touched the legacy profile"))
    assert deploy._run_install(str(tmp_path / "blender"), tmp_path / "candidate.zip") == 1
    output = capsys.readouterr().out
    assert version in output and "5.2.0" in output and "releases/tag/v1.0.6" in output


def test_failed_uninstall_stops_install_and_preserves_unrelated_caches(monkeypatch, capsys, tmp_path):
    cache = tmp_path / "AppData" / "Roaming" / "Blender Foundation" / "Blender" / "5.2" / "scripts" / "addons" / "elastic_fit" / "__pycache__"
    cache.mkdir(parents=True)
    monkeypatch.setattr(deploy, "blender_version", lambda _: (5, 2, 5))
    legacy = tmp_path / "AppData" / "Roaming" / "Blender Foundation" / "Blender" / "5.1" / "scripts" / "addons" / "elastic_fit" / "__pycache__"
    legacy.mkdir(parents=True)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)

    def execute(command, **_kwargs):
        script = pathlib.Path(command[command.index("--python") + 1]).name
        stdout = {
            "test_deployment_uninstall.py": "[PASS] checked preferences\n[FAIL] could not disable old addon",
            "test_deployment_install.py": "[PASS] installed new addon",
        }[script]
        return subprocess.CompletedProcess(command, 0, stdout + f"\n@@ECF_COMPLETE@@ {script}", "")

    monkeypatch.setattr(deploy.subprocess, "run", execute)
    assert deploy._run_install("test-blender", pathlib.Path("test.zip")) == 1
    output = capsys.readouterr().out
    assert "  [PREPARE] [FAIL] could not disable old addon\n" in output
    assert "[PASS] installed new addon\n" not in output
    assert cache.is_dir()
    assert legacy.is_dir()


@pytest.fixture
def deployment(monkeypatch, tmp_path):
    """Run the actual Blender entry points against independent on-disk packages."""
    with deploy.isolated_profile() as env:
        for key, value in env.items():
            if key.startswith("BLENDER_USER_") or key == "TEMP":
                monkeypatch.setenv(key, value)
        scripts = pathlib.Path(env["BLENDER_USER_SCRIPTS"])
        addons = scripts / "addons"
        addons.mkdir(exist_ok=True)
        package = addons / "elastic_fit"
        foreign = tmp_path / "other" / "elastic_fit"
        foreign.mkdir(parents=True)
        sentinel = foreign / "__init__.py"
        sentinel.write_bytes(b"# user's add-on\n")
        resources = {"SCRIPTS": scripts, "CONFIG": pathlib.Path(env["BLENDER_USER_CONFIG"])}
        preferences = SimpleNamespace(addons={})
        scene = SimpleNamespace()
        types = SimpleNamespace()
        calls = []

        def current_package():
            return resources["SCRIPTS"] / "addons" / "elastic_fit"

        def install(*, filepath, overwrite):
            calls.append("install")
            target = current_package()
            target.mkdir()
            (target / "__init__.py").write_bytes(b"# candidate\n")
            return {"FINISHED"}

        def enable(*, module):
            calls.append("enable")
            spec = importlib.util.spec_from_file_location(module, current_package() / "__init__.py")
            monkeypatch.setitem(sys.modules, module, importlib.util.module_from_spec(spec))
            preferences.addons[module] = object()
            scene.efit_props = SimpleNamespace(ui_tab="FULL", fit_mode="FULL")
            types.SVRC_PT_elastic_fit = object()
            return {"FINISHED"}

        def disable(*, module):
            calls.append("disable")
            del preferences.addons[module]
            del scene.efit_props
            return {"FINISHED"}

        ops = SimpleNamespace(addon_install=install, addon_enable=enable, addon_disable=disable)
        bpy = SimpleNamespace(
            context=SimpleNamespace(preferences=preferences, scene=scene),
            types=types,
            utils=SimpleNamespace(user_resource=lambda key, path="": str(resources[key] / path)),
            ops=SimpleNamespace(preferences=ops, wm=SimpleNamespace(save_userpref=lambda: {"FINISHED"})),
        )
        monkeypatch.setitem(sys.modules, "bpy", bpy)
        monkeypatch.setitem(sys.modules, "addon_utils", SimpleNamespace(paths=lambda: [str(foreign.parent), str(addons)]))
        monkeypatch.delitem(sys.modules, "elastic_fit", raising=False)
        monkeypatch.syspath_prepend(str(addons))

        def run(script, *args):
            monkeypatch.setattr(sys, "argv", ["blender", "--", *args])
            runpy.run_path(str(script), run_name="__main__")

        yield SimpleNamespace(
            env=env, package=package, foreign=foreign, resources=resources, calls=calls, ops=ops,
            run=run, profile=("--profile", env["TEMP"]), archive=("--zip", "test.zip"), bpy=bpy,
        )
        assert sentinel.read_bytes() == b"# user's add-on\n"


@pytest.mark.parametrize("script", [deploy._PHASE1_SCRIPT, deploy._PHASE2_SCRIPT])
def test_phase_removes_only_its_new_package_even_if_foreign_addon_is_listed_first(deployment, script):
    deployment.run(script, *deployment.profile, *deployment.archive)
    assert deployment.calls == ["install", "enable", "disable"]
    assert not deployment.package.exists()
    assert (deployment.foreign / "__init__.py").read_bytes() == b"# user's add-on\n"


@pytest.mark.parametrize("script", [deploy._PHASE1_SCRIPT, deploy._PHASE2_SCRIPT, deploy._INSTALL_SCRIPT, deploy._UNINSTALL_SCRIPT])
def test_disposable_scripts_refuse_existing_installation_before_any_changes(deployment, script):
    deployment.package.mkdir()
    marker = deployment.package / "local.txt"
    marker.write_bytes(b"keep me")
    args = () if script == deploy._UNINSTALL_SCRIPT else deployment.archive
    with pytest.raises(RuntimeError, match="already exists"):
        deployment.run(script, *deployment.profile, *args)
    assert deployment.calls == []
    assert marker.read_bytes() == b"keep me"


@pytest.mark.parametrize("resource", ["SCRIPTS", "CONFIG"])
def test_deployment_refuses_blender_using_a_different_profile(deployment, resource):
    deployment.resources[resource] = deployment.foreign.parent
    with pytest.raises(RuntimeError, match="profile"):
        deployment.run(deploy._PHASE1_SCRIPT, *deployment.profile, *deployment.archive)
    assert deployment.calls == []


def test_deployment_rejects_linked_addons_parent(deployment):
    addons = deployment.package.parent
    addons.rmdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(deployment.foreign.parent), str(addons))
    else:
        addons.symlink_to(deployment.foreign.parent, target_is_directory=True)
    with pytest.raises(RuntimeError, match="link"):
        deployment.run(deploy._PHASE2_SCRIPT, *deployment.profile, *deployment.archive)
    assert deployment.calls == []


def test_shadowed_import_cannot_enable_or_remove_either_package(monkeypatch, deployment):
    monkeypatch.syspath_prepend(str(deployment.foreign.parent))
    with pytest.raises(RuntimeError, match="origin"):
        deployment.run(deploy._PHASE1_SCRIPT, *deployment.profile, *deployment.archive)
    assert deployment.calls == ["install"]
    assert (deployment.package / "__init__.py").read_bytes() == b"# candidate\n"


def test_foreign_loaded_module_blocks_disable_and_removal(deployment):
    enable = deployment.ops.addon_enable

    def load_other(*, module):
        result = enable(module=module)
        sys.modules[module].__file__ = str(deployment.foreign / "__init__.py")
        return result

    deployment.ops.addon_enable = load_other
    with pytest.raises(RuntimeError, match="origin"):
        deployment.run(deploy._PHASE2_SCRIPT, *deployment.profile, *deployment.archive)
    assert deployment.calls == ["install", "enable"]
    assert (deployment.package / "__init__.py").read_bytes() == b"# candidate\n"


@pytest.mark.parametrize("identified", [False, True])
def test_explicit_user_install_only_replaces_recognized_addon(deployment, monkeypatch, identified):
    deployment.package.mkdir()
    source = deployment.package / "__init__.py"
    source.write_bytes(b"# previous installation\n")
    metadata = SimpleNamespace(
        __file__=str(source), bl_info={"name": ".Staples. Elastic Clothing Fit" if identified else "Someone else's package"},
    )
    monkeypatch.setattr(sys.modules["addon_utils"], "modules", lambda: [metadata], raising=False)
    with pytest.raises(SystemExit) as refused:
        deployment.run(deploy._UNINSTALL_SCRIPT)
    assert refused.value.code != 0
    assert source.read_bytes() == b"# previous installation\n"
    manifest = deployment.resources["CONFIG"] / "test-transaction.json"
    args = ("--user-install", "--transaction", str(manifest))
    if not identified:
        with pytest.raises(RuntimeError, match="Cannot identify"):
            deployment.run(deploy._UNINSTALL_SCRIPT, *args)
        assert not manifest.exists()
    else:
        deployment.run(deploy._UNINSTALL_SCRIPT, *args)
        assert manifest.is_file()
    assert source.read_bytes() == b"# previous installation\n"
    assert deployment.calls == []


@pytest.mark.parametrize(
    ("outcome", "previously_enabled"),
    [
        ("stage-failure", True),
        ("enable-failure", True),
        ("save-failure", True),
        ("save-failure", False),
        ("no-save", False),
        ("nonzero-after-save", True),
        ("timeout", True),
        ("interrupt", False),
        ("interrupted-swap", True),
        ("interrupt-after-commit", False),
        ("profile-redirect", True),
        ("concurrent-prefs", True),
        ("startup-enabled", True),
        ("success", True),
        ("success", False),
        ("success", None),
        ("save-failure", None),
    ],
)
def test_user_install_commits_only_after_success_and_restores_on_failure(deployment, monkeypatch, outcome, previously_enabled):
    source = deployment.package / "__init__.py"
    live_scripts = deployment.resources["SCRIPTS"]
    live_config = deployment.resources["CONFIG"]
    prefs = live_config / "userpref.blend"
    unrelated = live_config / "another-file"
    unrelated.write_bytes(b"keep this config")
    original = {"enabled": previously_enabled, "other_addon": "keep this preference"}
    if previously_enabled is not None:
        deployment.package.mkdir()
        source.write_bytes(b"# previous installation\n")
        (deployment.package / "user-data.txt").write_bytes(b"keep this old package data on rollback")
        prefs.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(
        sys.modules["addon_utils"],
        "modules",
        lambda: [SimpleNamespace(__file__=str(source), bl_info={"name": ".Staples. Elastic Clothing Fit"})],
        raising=False,
    )
    monkeypatch.setattr(deploy, "blender_version", lambda _: (5, 2, 5))
    install = deployment.ops.addon_install
    enable = deployment.ops.addon_enable
    addon_state = deployment.bpy.context.preferences.addons
    reached = []
    reaped = []
    if outcome == "interrupted-swap":
        rename = pathlib.Path.rename

        def interrupt_promotion(path, target):
            if path.name == "candidate":
                assert not deployment.package.exists()
                raise KeyboardInterrupt()
            return rename(path, target)

        monkeypatch.setattr(pathlib.Path, "rename", interrupt_promotion)
    elif outcome == "interrupt-after-commit":
        replace = pathlib.Path.replace

        def interrupt_after_commit(path, target):
            result = replace(path, target)
            if target == prefs:
                assert json.loads(prefs.read_text(encoding="utf-8")) == original | {"enabled": True}
                reached.append("preference-commit")
                raise KeyboardInterrupt()
            return result

        monkeypatch.setattr(pathlib.Path, "replace", interrupt_after_commit)

    def execute(command, *, env, **_kwargs):
        script = pathlib.Path(command[command.index("--python") + 1])
        args = command[command.index("--") + 1:]
        phase = "prepare" if script == deploy._UNINSTALL_SCRIPT else "stage" if "--profile" in args else "activate"
        reached.append(phase)
        scripts = pathlib.Path(env["BLENDER_USER_SCRIPTS"]) if phase == "stage" else live_scripts
        config = pathlib.Path(env["BLENDER_USER_CONFIG"]) if phase != "prepare" else live_config
        if phase == "activate":
            assert source.read_bytes() == b"# candidate\n"
            assert not (deployment.package / "user-data.txt").exists()
            assert config != live_config
            if outcome == "timeout":
                raise subprocess.TimeoutExpired(command, 180)
            if outcome == "interrupt":
                raise KeyboardInterrupt()
        current_prefs = config / prefs.name
        stored = json.loads(current_prefs.read_text(encoding="utf-8")) if current_prefs.exists() else {}
        if phase == "activate":
            assert stored == (original if previously_enabled is not None else {})
            if outcome == "concurrent-prefs":
                prefs.write_text(json.dumps(original | {"other_addon": "newer value"}), encoding="utf-8")

        def stage_package(**kwargs):
            result = install(**kwargs)
            return {"CANCELLED"} if outcome == "stage-failure" else result

        def enable_package(**kwargs):
            assert sys.modules.get("elastic_fit") is None
            result = enable(**kwargs)
            return {"CANCELLED"} if phase == "activate" and outcome == "enable-failure" else result

        def save():
            if phase == "activate" and outcome == "no-save":
                return {"FINISHED"}
            current_prefs.write_text(json.dumps(stored | {"enabled": "elastic_fit" in addon_state}), encoding="utf-8")
            return {"CANCELLED"} if phase == "activate" and outcome == "save-failure" else {"FINISHED"}

        output = StringIO()
        with monkeypatch.context() as child:
            child.setitem(deployment.resources, "SCRIPTS", scripts)
            child.setitem(deployment.resources, "CONFIG", live_config if outcome == "profile-redirect" and phase == "activate" else config)
            child.syspath_prepend(str(scripts / "addons"))
            if phase == "stage":
                for key in ("TEMP", "BLENDER_USER_SCRIPTS", "BLENDER_USER_CONFIG"):
                    child.setenv(key, env[key])
            child.setattr(deployment.ops, "addon_install", stage_package)
            child.setattr(deployment.ops, "addon_enable", enable_package)
            child.setattr(deployment.bpy.ops.wm, "save_userpref", save)
            addon_state.clear()
            if stored.get("enabled") and (phase == "prepare" or (phase == "activate" and outcome == "startup-enabled")):
                enable(module="elastic_fit")
                sys.modules["elastic_fit"].__addon_enabled__ = True
            try:
                with redirect_stdout(output):
                    deployment.run(script, *args)
                code = 1 if phase == "activate" and outcome == "nonzero-after-save" else 0
            except RuntimeError as exc:
                code = 1
                output.write(f"{exc}\n")
            finally:
                sys.modules.pop("elastic_fit", None)
        return subprocess.CompletedProcess(command, code, output.getvalue(), "")

    class ActivationProcess:
        def __init__(self, command, **kwargs):
            self.command = command
            self.env = kwargs["env"]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def communicate(self, *, timeout):
            result = execute(self.command, env=self.env)
            self.returncode = result.returncode
            return result.stdout, result.stderr

        def kill(self):
            assert source.read_bytes() == b"# candidate\n"
            reaped.append("kill")

        def wait(self):
            assert source.read_bytes() == b"# candidate\n"
            reaped.append("wait")

    monkeypatch.setattr(deploy.subprocess, "run", execute)
    monkeypatch.setattr(deploy.subprocess, "Popen", ActivationProcess)
    result = deploy._run_install("test-blender", pathlib.Path("test.zip"))
    phases = ["prepare", "stage"]
    if outcome not in {"stage-failure", "interrupted-swap"}:
        phases.append("activate")
    if outcome == "interrupt-after-commit":
        phases.append("preference-commit")
    assert reached == phases
    assert reaped == (["kill", "wait"] if outcome in {"timeout", "interrupt"} else [])
    assert unrelated.read_bytes() == b"keep this config"
    if outcome in {"success", "startup-enabled", "interrupt-after-commit"}:
        assert result == (1 if outcome == "interrupt-after-commit" else 0)
        assert source.read_bytes() == b"# candidate\n"
        expected = original | {"enabled": True} if previously_enabled is not None else {"enabled": True}
        assert json.loads(prefs.read_text(encoding="utf-8")) == expected
        assert not (deployment.package / "user-data.txt").exists()
    else:
        assert result == 1
        if previously_enabled is None:
            assert not prefs.exists() and not deployment.package.exists()
        else:
            assert source.read_bytes() == b"# previous installation\n"
            assert (deployment.package / "user-data.txt").read_bytes() == b"keep this old package data on rollback"
            expected = original | {"other_addon": "newer value"} if outcome == "concurrent-prefs" else original
            assert json.loads(prefs.read_text(encoding="utf-8")) == expected
    assert not list(live_config.glob(".ecf-install-*"))
    assert not list(deployment.package.parent.glob(".ecf-install-*"))


@pytest.fixture
def user_install_transaction(deployment, monkeypatch, tmp_path):
    package = deployment.package
    package.mkdir()
    init = package / "__init__.py"
    init.write_bytes(b"# previous installation\n")
    (package / "artist-data").write_bytes(b"keep original data")
    config = deployment.resources["CONFIG"]
    (config / "userpref.blend").write_bytes(b"original preferences")
    metadata = SimpleNamespace(__file__=str(init), bl_info={"name": ".Staples. Elastic Clothing Fit"})
    monkeypatch.setattr(sys.modules["addon_utils"], "modules", lambda: [metadata], raising=False)
    manifest = config / "test-transaction.json"
    deployment.run(deploy._UNINSTALL_SCRIPT, "--user-install", "--transaction", str(manifest))

    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "__init__.py").write_bytes(b"# candidate\n")
    return UserInstall(manifest), staged


def test_user_install_host_killed_after_backup_leaves_previous_package_recoverable(user_install_transaction):
    transaction, staged = user_install_transaction
    previous = transaction.directory.stat()
    kill_signal = signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL
    process = subprocess.run(
        [sys.executable, "-I", "-B", "-c", textwrap.dedent("""\
            import os
            from pathlib import Path
            import sys

            sys.path.insert(0, sys.argv[1])
            from test_deployment_profile import UserInstall

            transaction = UserInstall(Path(sys.argv[2]))
            rename = Path.rename

            def kill_after_backup(path, target):
                result = rename(path, target)
                if path == transaction.directory:
                    assert result.name == "previous"
                    os.kill(os.getpid(), int(sys.argv[4]))
                    raise AssertionError("Host survived the kill")
                return result

            Path.rename = kill_after_backup
            with transaction.replace_package(Path(sys.argv[3])):
                raise AssertionError("Reached activation")
            """), str(deploy._TESTS_DIR.resolve()), str(transaction.manifest), str(staged), str(int(kill_signal))],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    assert process.returncode == (kill_signal if sys.platform == "win32" else -kill_signal), process.stderr
    recovery, = transaction.directory.parent.glob(".ecf-install-*")
    assert f"User-install recovery directory: {recovery}" in process.stdout.splitlines()
    assert not transaction.directory.exists()
    assert transaction.prefs.read_bytes() == b"original preferences"
    assert (recovery / "candidate" / "__init__.py").read_bytes() == b"# candidate\n"
    backup = recovery / "previous"
    assert backup.stat().st_ino == previous.st_ino
    backup.rename(transaction.directory)
    assert (transaction.directory / "__init__.py").read_bytes() == b"# previous installation\n"
    assert (transaction.directory / "artist-data").read_bytes() == b"keep original data"


@pytest.mark.parametrize("change", ["moved", "replaced"])
@pytest.mark.parametrize(
    ("path_kind", "refusal"),
    [
        ("addons-root", "deployment file or directory|profile changed"),
        ("config-root", "deployment file or directory|profile changed"),
        ("workspace", "workspace changed; refusing rollback"),
        ("activation-config", "configuration changed; refusing rollback"),
        ("backup", "Previous package moved|Deployment paths changed"),
    ],
)
def test_user_install_refuses_rollback_after_identity_drift(deployment, user_install_transaction, path_kind, refusal, change):
    transaction, staged = user_install_transaction
    profile = pathlib.Path(deployment.env["TEMP"])

    def profile_entries():
        return {
            path.relative_to(profile): (path.stat().st_ino, path.read_bytes() if path.is_file() else None)
            for path in profile.rglob("*")
        }

    with pytest.raises(RuntimeError, match=refusal):
        with transaction.replace_package(staged) as config:
            (config / transaction.prefs.name).write_bytes(b"candidate preferences")
            workspace, = transaction.directory.parent.glob(".ecf-install-*")
            backup = workspace / "previous"
            assert (transaction.directory / "__init__.py").read_bytes() == b"# candidate\n"
            assert (backup / "artist-data").read_bytes() == b"keep original data"
            assert transaction.prefs.read_bytes() == b"original preferences"
            path = {
                "addons-root": transaction.directory.parent,
                "config-root": transaction.config,
                "activation-config": config,
                "workspace": workspace,
                "backup": backup,
            }[path_kind]
            path.rename(path.with_name(f"{path.name}-moved"))
            if change == "replaced":
                path.mkdir()
                (path / "__init__.py").write_bytes(b"# foreign replacement\n")
            drifted = profile_entries()
            raise KeyboardInterrupt()

    assert profile_entries() == drifted


def test_disable_cannot_redirect_cleanup_to_a_replacement_directory(deployment):
    disable = deployment.ops.addon_disable

    def replace(*, module):
        result = disable(module=module)
        deployment.package.rename(deployment.package.with_name("moved"))
        deployment.package.mkdir()
        (deployment.package / "__init__.py").write_bytes(b"# replacement\n")
        return result

    deployment.ops.addon_disable = replace
    with pytest.raises(RuntimeError, match="changed"):
        deployment.run(deploy._PHASE2_SCRIPT, *deployment.profile, *deployment.archive)
    assert (deployment.package / "__init__.py").read_bytes() == b"# replacement\n"


@pytest.mark.parametrize(
    "problem",
    [
        subprocess.TimeoutExpired("test-blender", 180, output=b"[PASS] partial before timeout\n"),
        OSError("executable could not start"),
    ],
    ids=["timeout", "could-not-start"],
)
def test_deployment_transport_failure_returns_failure_without_losing_partial_output(monkeypatch, capsys, problem):
    def execute(*_args, **_kwargs):
        raise problem

    monkeypatch.setattr(deploy.subprocess, "run", execute)
    monkeypatch.setattr(deploy, "offline_flags", lambda _: ())
    assert deploy._run_tests("test-blender", pathlib.Path("test.zip")) == 1
    output = capsys.readouterr().out
    assert "[ERROR]" in output
    if isinstance(problem, subprocess.TimeoutExpired):
        assert "[PASS] partial before timeout" in output
