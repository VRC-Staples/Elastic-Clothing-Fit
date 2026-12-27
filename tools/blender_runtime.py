"""Host-side options for the selected Blender, independent of the host Python."""

from functools import cache
import os
from pathlib import Path
import re
import subprocess

if __package__:
    from .release_metadata import parse_bl_info_tuple
else:
    from release_metadata import parse_bl_info_tuple


@cache
def blender_version(blender):
    banner = subprocess.check_output(
        [str(blender), "--version"], stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    match = re.search(rb"(?m)^Blender (\d+)\.(\d+)\.(\d+)\b", banner)
    if not match:
        raise ValueError(f"Could not determine the Blender version from {blender}")
    version = tuple(map(int, match.groups()))
    source = Path(__file__).resolve().parents[1] / "elastic_fit" / "__init__.py"
    minimum = parse_bl_info_tuple("blender", source.read_text(encoding="utf-8"), source)
    if version < minimum:
        raise ValueError(
            f"Found Blender {'.'.join(map(str, version))}. Select Blender {'.'.join(map(str, minimum))} or later. "
            "For Blender 3.2 through 5.1, use https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6"
        )
    return version


def offline_flags(blender):
    blender_version(blender)
    return ("--offline-mode",)


def host_environment():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "PYTEST_"))}
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    return env
