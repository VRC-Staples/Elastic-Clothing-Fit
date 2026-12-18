"""Host-side options for the selected Blender, independent of the host Python."""

from functools import cache
import os
import re
import subprocess


@cache
def blender_version(blender):
    banner = subprocess.check_output(
        [str(blender), "--version"], stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    match = re.search(rb"(?m)^Blender (\d+)\.(\d+)\.(\d+)\b", banner)
    if not match:
        raise ValueError(f"Could not determine the Blender version from {blender}")
    return tuple(map(int, match.groups()))


def offline_flags(blender):
    # Before 4.2 Blender tries to open the option as a file. The offline
    # workers also disable network access inside their Python processes.
    return ("--offline-mode",) if blender_version(blender) >= (4, 2, 0) else ()


def host_environment():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "PYTEST_"))}
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    return env
