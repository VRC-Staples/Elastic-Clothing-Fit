"""Select Preserve-follow and triangle contact independently for each registration."""

import pathlib
import platform
import site
import subprocess
import sys
import sysconfig

import bpy

from ._wheel_tags import pykdtree_tags


# None selects Blender's KDTree or NumPy contact. PreparedFit keys its cache
# on the identity of the selected tree factory, not the native library.
_follow = None
_contact = None


def follow_backend():
    return _follow


def contact_backend():
    return _contact


def set_follow_backend(factory):
    """Switch the tree factory without changing triangle contact."""
    global _follow
    _follow = factory


def set_native_backend(backend):
    """Select both capabilities from one load, including in offline workers."""
    global _follow, _contact
    if backend is None:
        shutdown()
    else:
        _follow, _contact = backend.follow, backend.contact


def shutdown():
    global _follow, _contact
    _follow = _contact = None


def _windows_cache() -> pathlib.Path:
    folder = bpy.utils.user_resource("CONFIG", path="elastic_fit/native", create=True)
    if not folder:
        raise OSError("Blender could not create the Preserve-follow library cache")
    return pathlib.Path(folder)


def _modules_path() -> str:
    return bpy.utils.user_resource("SCRIPTS", path="modules", create=True)


def _ensure_sys_path(modules_path: str) -> None:
    if modules_path not in sys.path:
        sys.path.insert(0, modules_path)
    site.addsitedir(modules_path)


def _try_import() -> bool:
    try:
        from pykdtree.kdtree import KDTree

        set_follow_backend(KDTree)
        return True
    except (ImportError, OSError, ValueError):
        return False


def _python_tag() -> str:
    major = sys.version_info.major
    minor = sys.version_info.minor
    return f"cp{major}{minor}"


def _platform_tag() -> str:
    system = platform.system()
    machine = platform.machine().lower()

    if system == "Windows":
        if machine in ("amd64", "x86_64"):
            return "win_amd64"
        if machine == "arm64":
            return "win_arm64"

    if system == "Linux":
        if machine in ("x86_64", "amd64"):
            return "manylinux2014_x86_64"
        if "aarch64" in machine or "arm64" in machine:
            return "manylinux2014_aarch64"

    return ""


def _find_bundled_wheel() -> "pathlib.Path | None":
    wheels_dir = pathlib.Path(__file__).parent / "wheels"
    if not wheels_dir.is_dir():
        return None

    py_tag = _python_tag()
    plat_tag = _platform_tag()
    if not plat_tag:
        return None

    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    for whl in wheels_dir.glob("pykdtree-*.whl"):
        tags = pykdtree_tags(whl.name)
        if tags is not None and tags.matches_cpython(py_tag, free_threaded=free_threaded) and tags.supports_platform(plat_tag):
            return whl

    return None


def _install_bundled_wheel(modules_path: str) -> bool:
    """Install a matching bundled wheel without installing its dependencies."""
    wheel = _find_bundled_wheel()
    if wheel is None:
        print("[ECF] deps: no bundled wheel for this platform — skipping install.")
        return False

    try:
        subprocess.check_call(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--disable-pip-version-check",
                "--no-deps",
                "--upgrade",
                "--target",
                modules_path,
                str(wheel),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except subprocess.CalledProcessError as exc:
        print(f"[ECF] deps: bundled wheel install failed: {exc}")
        return False
    except Exception as exc:
        print(f"[ECF] deps: bundled wheel install error: {exc}")
        return False


def attempt_import() -> bool:
    """Select native capabilities, then try the transition wheel for a missing tree."""
    shutdown()
    try:
        from ._native_tree import load_backend

        set_native_backend(load_backend(pathlib.Path(__file__).resolve().parent / "native", _windows_cache))
    except (ImportError, OSError, ValueError, AttributeError, RuntimeError) as exc:
        print(f"[ECF] Cannot load native library: {exc}. Trying pykdtree.")
    if _follow is not None:
        return True

    modules_path = _modules_path()
    if not modules_path:
        # An empty search path points at the current working directory.
        # Use an existing import or Blender's tree, without running pip.
        return _try_import()
    _ensure_sys_path(modules_path)

    if _try_import():
        return True

    print("[ECF] deps: installing pykdtree from bundled wheel…")
    installed = _install_bundled_wheel(modules_path)
    if not installed:
        print("[ECF] deps: pykdtree unavailable — preserve-follow uses mathutils.KDTree fallback.")
        return False

    _ensure_sys_path(modules_path)
    if _try_import():
        print("[ECF] deps: pykdtree installed — preserve-follow is accelerated.")
        return True

    print("[ECF] deps: pykdtree installed but import failed; will retry on next Blender launch.")
    return False
