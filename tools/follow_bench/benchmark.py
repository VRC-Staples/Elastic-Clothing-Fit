"""Compare the bundled wheel with the production Rust tree outside Blender.

Use --native-dir with the output of tools/build_native.py. Timings are informational.
"""

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
BACKENDS = ("pykdtree", "rust")


def reference_wheel() -> Path:
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    suffix = {"win32": "win_amd64", "linux": "manylinux*x86_64"}.get(sys.platform)
    if suffix is None or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("The reference wheel comparison requires Windows x64 or Linux x64.")
    pattern = f"pykdtree-*-{tag}-{tag}-{suffix}.whl"
    wheels = list((HERE.parents[1] / "elastic_fit" / "wheels").glob(pattern))
    if len(wheels) != 1:
        raise SystemExit(f"Expected one bundled {pattern}; use the project CPython environment.")
    return wheels[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-dir", type=Path, required=True)
    parser.add_argument("--garment", type=Path, help="Local NPZ: originals, fitted_indices, preserved_indices, displacements in fitted-row order")
    args = parser.parse_args()
    sys.path.insert(0, str(HERE.parent))
    from build_native import native

    wheel = reference_wheel()
    target = native.host_target()
    binary, digest = native.verified_binary(args.native_dir / target, target)
    # Native libraries stay mapped on Windows until the loading process exits.
    with TemporaryDirectory(prefix="ecf-follow-") as directory:
        with ZipFile(wheel) as archive:
            archive.extractall(directory)
        (Path(directory) / native.LIBRARIES[target]).write_bytes(binary)
        command = [sys.executable, "-I", "-B", str(HERE / "measure.py")]
        if args.garment:
            command.extend(["--garment", str(args.garment.resolve(strict=True))])

        def measure(*options):
            return json.loads(subprocess.check_output([*command, *options], cwd=directory, text=True))

        result = measure(*BACKENDS)
        peaks = {name: measure(name)["peak_rss_bytes"] for name in BACKENDS}
    result.update(
        wheel=wheel.name,
        native_sha256=digest,
        python=platform.python_version(),
        platform=sysconfig.get_platform(),
        omp_threads=os.getenv("OMP_NUM_THREADS"),
        peak_rss_bytes=peaks,
    )
    # The microbenchmark excludes Blender mesh writes and viewport updates.
    result["not_measured"] = ["integrated Blender Preview"]
    if not args.garment:
        result["not_measured"].append("real garment")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
