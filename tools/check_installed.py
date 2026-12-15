"""Exercise a trusted add-on ZIP in disposable Blender profiles, not the user's preferences.

Optionally supply private body/garment NPZ files and a trusted wheel for Blender's
Python to compare the actual installed Fit and Preview meshes with pykdtree.
"""

import argparse
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--body", type=Path)
    parser.add_argument("--garment", type=Path, action="append")
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    if bool(args.body) != bool(args.garment):
        parser.error("Supply both --body and --garment")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from follow_bench.isolated_preview import run_backend

    blender = args.blender.resolve(strict=True)
    archive = args.zip.resolve(strict=True)
    version = subprocess.check_output([str(blender), "--version"], text=True, errors="replace", timeout=30)
    # Blender 3.x predates the offline switch. The worker also blocks Python sockets.
    inputs: dict = {"legacy": version.startswith("Blender 3."), "verify": True}
    if args.body:
        inputs.update(
            body=str(args.body.resolve(strict=True)),
            garments=[str(p.resolve(strict=True)) for p in args.garment],
            counts=[1, 2, 3, 4, 8, 16, 32, 64],
        )
    result = run_backend(blender, "rust", archive, inputs)
    print(f"PASS: Blender {result['blender']} native installation, disable, reinstall, Preview, cleanup and removal", flush=True)
    if args.wheel:
        control = run_backend(blender, "pykdtree", archive, dict(inputs, fault="missing", wheel=str(args.wheel.resolve(strict=True))))
        if args.body and result["digests"] != control["digests"]:
            raise ValueError("Rust and pykdtree differ on the installed Fit or Preview mesh")
        print("PASS: missing library selects the supplied wheel", flush=True)
        if args.body:
            print(f"PASS: exact Fit and cold/cached Preview meshes for {len(args.garment)} garment(s) and {len(inputs['counts'])} neighbor counts")
    for fault in ("corrupt", "incompatible", "missing"):
        run_backend(blender, "mathutils", archive, dict(legacy=inputs["legacy"], fault=fault))
        print(f"PASS: {fault} library without a wheel selects Blender KDTree", flush=True)


if __name__ == "__main__":
    main()
