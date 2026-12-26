"""Compare installed Rust, wheel and Blender fallback paths from one trusted add-on ZIP."""

import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--wheel", required=True, type=Path, help="Trusted pykdtree wheel matching Blender's Python")
    parser.add_argument("--body", required=True, type=Path)
    parser.add_argument("--garment", required=True, type=Path, action="append")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent)]
    from isolated_preview import compare
    from measure import GARMENT_COUNTS

    inputs = dict(
        body=str(args.body.resolve(strict=True)),
        garments=[str(path.resolve(strict=True)) for path in args.garment],
        counts=GARMENT_COUNTS,
        wheel=str(args.wheel.resolve(strict=True)),
    )
    archives = dict.fromkeys(("pykdtree", "rust", "mathutils"), args.zip.resolve(strict=True))
    print(json.dumps(compare(args.blender.resolve(strict=True), archives, inputs), allow_nan=False))


if __name__ == "__main__":
    main()
