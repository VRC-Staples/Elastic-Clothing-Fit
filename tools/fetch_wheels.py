#!/usr/bin/env python3
"""
Fetch the pykdtree wheels bundled with Elastic Clothing Fit.

Run this when bumping the pykdtree version, then commit the updated .whl files.

Usage:
    python tools/fetch_wheels.py [--version X.Y.Z]

The download directory is elastic_fit/wheels/. Commit the wheels so the
release ZIP includes them. The add-on can install a matching bundled wheel
without fetching it. It uses mathutils.KDTree when pykdtree is unavailable.

Wheel targets:
    CPython 3.10, 3.11, and 3.13
    Windows x86_64 (win_amd64)
    macOS Intel (macosx_13_0_x86_64)
    macOS Apple Silicon (macosx_14_0_arm64)
    Linux x86_64 (manylinux2014_x86_64)
"""

import argparse
import importlib.util
import json
import pathlib
import urllib.request

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_WHEELS_DIR = _ROOT / "elastic_fit" / "wheels"


def _load_wheel_tags():
    # Load the shared policy by path so the CLI does not import Blender's add-on package.
    spec = importlib.util.spec_from_file_location("_ecf_wheel_tags", _ROOT / "elastic_fit" / "_wheel_tags.py")
    if spec is None or spec.loader is None:
        raise ImportError("Could not load the wheel compatibility policy.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_wheel_tags = _load_wheel_tags()

_PLATFORM_TAGS = [
    "win_amd64",
    "macosx_13_0_x86_64",
    "macosx_14_0_arm64",
    "manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64",
]

_PY_TAGS = ["cp310", "cp311", "cp313"]


def _fetch_pypi_meta(package: str, version: str | None) -> tuple[str, list[dict]]:
    if version:
        url = f"https://pypi.org/pypi/{package}/{version}/json"
    else:
        url = f"https://pypi.org/pypi/{package}/json"
    print(f"Querying PyPI: {url}")
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.loads(r.read())
    resolved = data["info"]["version"]
    return resolved, data["urls"]


def _matches(filename: str) -> bool:
    tags = _wheel_tags.pykdtree_tags(filename)
    return tags is not None and tags.python in _PY_TAGS and tags.matches_cpython(tags.python) and tags.platform in _PLATFORM_TAGS


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch the pykdtree wheels bundled with Elastic Clothing Fit.")
    parser.add_argument("--version", default=None, help="pykdtree version to fetch (default: latest)")
    args = parser.parse_args()

    _WHEELS_DIR.mkdir(parents=True, exist_ok=True)

    version, urls = _fetch_pypi_meta("pykdtree", args.version)
    print(f"pykdtree version: {version}")
    print()

    for old in _WHEELS_DIR.glob("pykdtree-*.whl"):
        if not old.name.startswith(f"pykdtree-{version}-"):
            print(f"  removing stale: {old.name}")
            old.unlink()

    fetched = 0
    for file_info in urls:
        fn = file_info["filename"]
        if not _matches(fn):
            continue
        dest = _WHEELS_DIR / fn
        if dest.exists():
            print(f"  already have {fn}")
            fetched += 1
            continue
        size_kb = file_info["size"] // 1024
        print(f"  downloading {fn} ({size_kb}KB)…", flush=True)
        with urllib.request.urlopen(file_info["url"], timeout=60) as r:
            dest.write_bytes(r.read())
        print(f"  done: {fn}")
        fetched += 1

    print()
    print(f"Fetched {fetched} wheels → {_WHEELS_DIR.relative_to(_ROOT)}")
    print("Commit the updated .whl files before building a release.")


if __name__ == "__main__":
    main()
