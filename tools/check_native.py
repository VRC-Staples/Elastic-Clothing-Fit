"""Compare the staged host library with the bundled reference wheel, without installing either."""

import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def _compare(directory: Path):
    import numpy as np
    from build_native import native
    from follow_bench import measure
    from follow_bench.backends import factories

    reference = factories(["pykdtree"], Path.cwd())["pykdtree"]
    rust = native.load_backend(directory, Path.cwd)
    if rust is None:
        raise RuntimeError("No native library for this host")
    measure.PreparedFit = measure.load_prepared_fit()
    errors = measure.edge_cases({"pykdtree": reference, "rust": rust}, {"rust": []})
    if errors:
        raise AssertionError(errors)
    # Dyadic lattice points include coincident seams and ties across split planes.
    rng = np.random.default_rng(104)
    fitted = rng.integers(-8, 9, (512, 3)).astype(np.float32)
    fitted[1:12] = fitted[0]
    queries = rng.integers(-12, 13, (512, 3)).astype(np.float32)
    queries[0] = fitted[0]
    expected = reference(fitted)
    tree = rust(fitted.copy())
    for k in range(1, 65):
        distances, rows = tree.query(queries, k=k)
        want_distances, want_rows = expected.query(queries, k=k)
        np.testing.assert_array_equal(rows, want_rows, err_msg=f"neighbor order k={k}")
        np.testing.assert_allclose(distances, want_distances, rtol=2e-7, atol=0, err_msg=f"distances k={k}")
    for invalid in (np.nan, np.inf, -np.inf, 6e18, -6e18):
        bad = np.full((1, 3), invalid, dtype=np.float32)
        with np.testing.assert_raises(ValueError):
            rust(bad)
        with np.testing.assert_raises(ValueError):
            tree.query(bad, k=1)
    for k in (0, 65):
        with np.testing.assert_raises(ValueError):
            tree.query(queries, k=k)
    print(f"PASS: {native.host_target()} 64 neighbor counts, 8 seam cases and invalid input rejection")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if args.worker:
        sys.path.insert(0, str(Path.cwd()))
        _compare(args.directory)
        return
    from follow_bench.benchmark import reference_wheel

    # Clean up only after the operating system releases the mapped extension.
    with TemporaryDirectory(prefix="ecf-native-") as scratch:
        with ZipFile(reference_wheel()) as wheel:
            wheel.extractall(scratch)
        subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(args.directory.resolve(strict=True)), "--worker"], cwd=scratch, check=True
        )


if __name__ == "__main__":
    main()
