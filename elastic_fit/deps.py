# Preserve-follow uses batch queries when pykdtree is available.
#   - Check `deps.PYKDTREE_AVAILABLE` before using `deps.BatchKDTree`.
#   - When unavailable (unsupported platform / install failed), fall back to mathutils.KDTree.

import pathlib
import platform
import site
import subprocess
import sys

import bpy


#: True once pykdtree has been successfully imported.
PYKDTREE_AVAILABLE: bool = False

#: The pykdtree.kdtree.KDTree class, or None when not available.
BatchKDTree = None


def _modules_path() -> str:
    return bpy.utils.user_resource("SCRIPTS", path="modules", create=True)


def _ensure_sys_path(modules_path: str) -> None:
    if modules_path not in sys.path:
        sys.path.insert(0, modules_path)
    site.addsitedir(modules_path)


def _try_import() -> bool:
    global PYKDTREE_AVAILABLE, BatchKDTree
    try:
        from pykdtree.kdtree import KDTree as _pyKDTree

        BatchKDTree = _pyKDTree
        PYKDTREE_AVAILABLE = True
        return True
    except ImportError:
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

    if system == "Darwin":
        if machine == "arm64":
            return "macosx_14_0_arm64"
        return "macosx_13_0_x86_64"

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

    for whl in wheels_dir.glob("pykdtree-*.whl"):
        name = whl.name
        if py_tag in name and plat_tag in name:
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
                "--no-deps",
                "--upgrade",
                "--target",
                modules_path,
                str(wheel),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return True
    except subprocess.CalledProcessError as exc:
        print(f"[ECF] deps: bundled wheel install failed: {exc}")
        return False
    except Exception as exc:
        print(f"[ECF] deps: bundled wheel install error: {exc}")
        return False


def attempt_import() -> bool:
    """Try an existing pykdtree import before installing a matching wheel.

    Return False if neither path loads the backend. Preserve-follow can then
    use mathutils.KDTree.
    """
    modules_path = _modules_path()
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
