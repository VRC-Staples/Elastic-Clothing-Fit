"""Compare the staged host library with the bundled reference wheel, without installing either."""

import argparse
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def _check_partial_libraries(native, lib):
    """Hide one export at a time while running real queries on the same library."""
    import numpy as np

    def without(symbol):
        class Library:
            def __getattr__(self, name):
                if name == symbol:
                    raise AttributeError(name)
                return getattr(lib, name)

        return native.NativeBackend(Library())

    neighbors = without("ecf_close_pairs")
    assert neighbors.contact is None
    points = np.array([[0, 0, 0], [4, 0, 0]], dtype=np.float32)
    distances, rows = neighbors.follow(points).query(np.array([[3, 0, 0]], dtype=np.float32), k=1)
    np.testing.assert_array_equal(rows, [1])
    np.testing.assert_array_equal(distances, [1])

    triangles = without("ecf_query")
    assert triangles.follow is None
    face = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float64)
    left = np.stack([face, face])
    right = np.stack([face, face + [0, 0, 1]])
    np.testing.assert_array_equal(triangles.contact(left, right, np.full(2, 0.5)), [True, False])


def _compare(directory: Path):
    import numpy as np
    from build_native import native
    from follow_bench import measure
    from follow_bench.backends import factories

    reference = factories(["pykdtree"], Path.cwd())["pykdtree"]
    backend = native.load_backend(directory, Path.cwd)
    if backend is None or backend.follow is None:
        raise RuntimeError("No native Preserve-follow tree for this host")
    rust = backend.follow
    _check_partial_libraries(native, rust.lib)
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

    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        parser.error("The reference wheels require standard CPython. Run this comparison with CPython 3.11.")
    try:
        reference = reference_wheel()
    except SystemExit as exc:
        parser.error(f"{exc} Run this comparison with CPython 3.11. No native parity checks ran.")

    # Clean up only after the operating system releases the mapped extension.
    with TemporaryDirectory(prefix="ecf-native-") as scratch:
        with ZipFile(reference) as wheel:
            wheel.extractall(scratch)
        subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(args.directory.resolve(strict=True)), "--worker"], cwd=scratch, check=True
        )


if __name__ == "__main__":
    main()
