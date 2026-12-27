#!/usr/bin/env python3
"""
Fetch the pykdtree host reference and optional Blender fallback wheels.

Run this when bumping the pykdtree version, then commit the updated .whl files.

Usage:
    python tools/fetch_wheels.py [--version X.Y.Z]

The download directory is elastic_fit/wheels/. The release ZIP excludes the
3.11 host reference. Blender can use a compatible 3.13 wheel when available.

Wheel targets:
    CPython 3.11 and 3.13
    Windows x86_64 (win_amd64)
    Linux x86_64 (manylinux2014_x86_64)
"""

import argparse
import hashlib
import importlib.util
import json
import pathlib
from tempfile import TemporaryDirectory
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

_PLATFORM_TAGS = ("win_amd64", "manylinux2014_x86_64")

_PY_TAGS = ("cp311", "cp313")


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


def _target(filename: str) -> tuple[str, str] | None:
    tags = _wheel_tags.pykdtree_tags(filename)
    if tags is None or tags.python not in _PY_TAGS or not tags.matches_cpython(tags.python):
        return None
    for platform in _PLATFORM_TAGS:
        if tags.supports_platform(platform):
            return tags.python, platform
    return None


def _verified(path: pathlib.Path, info: dict) -> bool:
    if not path.is_file() or path.stat().st_size != info["size"]:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == info["digests"]["sha256"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch pykdtree reference and fallback wheels.")
    parser.add_argument("--version", default=None, help="pykdtree version to fetch (default: latest)")
    args = parser.parse_args()

    _WHEELS_DIR.mkdir(parents=True, exist_ok=True)

    version, urls = _fetch_pypi_meta("pykdtree", args.version)
    print(f"pykdtree version: {version}")
    print()

    selected = {}
    for info in urls:
        name = info["filename"]
        target = _target(name)
        if target is None or not name.startswith(f"pykdtree-{version}-"):
            continue
        if target in selected:
            raise ValueError(f"More than one wheel matches {target}")
        selected[target] = info
    # CI requires the host reference. Not every release has CPython 3.13 wheels.
    required = {("cp311", platform) for platform in _PLATFORM_TAGS}
    previous = list(_WHEELS_DIR.glob("pykdtree-*.whl"))
    required.update(target for path in previous if (target := _target(path.name)))
    if missing := required.difference(selected):
        raise ValueError(f"Missing pykdtree wheels: {sorted(missing)}")

    # Verify every replacement before touching the current distribution.
    with TemporaryDirectory(dir=_ROOT) as scratch:
        for info in selected.values():
            name = info["filename"]
            if _verified(_WHEELS_DIR / name, info):
                print(f"  already have {name}")
                continue
            print(f"  downloading {name} ({info['size'] // 1024}KB)...", flush=True)
            staged = pathlib.Path(scratch) / name
            with urllib.request.urlopen(info["url"], timeout=60) as response:
                staged.write_bytes(response.read(info["size"] + 1))
            if not _verified(staged, info):
                raise ValueError(f"Size or SHA-256 mismatch for {name}")
        for staged in pathlib.Path(scratch).iterdir():
            staged.replace(_WHEELS_DIR / staged.name)

    retained = {info["filename"] for info in selected.values()}
    for old in previous:
        if old.name not in retained and _target(old.name) is not None:
            print(f"  removing stale: {old.name}")
            old.unlink()

    print()
    print(f"Fetched {len(selected)} wheels in {_WHEELS_DIR.relative_to(_ROOT)}")
    print("Commit the updated .whl files before building a release.")


if __name__ == "__main__":
    main()
