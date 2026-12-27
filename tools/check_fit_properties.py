"""Generate and shrink counterexamples against the Python evaluator and the host Rust library."""

import json
import runpy
from math import dist, fsum, sqrt
from pathlib import Path
import sys
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st
import numpy as np

from build_native import native
from follow_bench.measure import load_prepared_fit


PreparedFit = load_prepared_fit()
Falloff = runpy.run_path(str(Path(__file__).resolve().parents[1] / "elastic_fit" / "fit_groups.py"))["Falloff"]
POINT = st.tuples(*(st.integers(-16, 16) for _ in range(3)))
SCALE = st.sampled_from([1.0, 2.0**-16, 2.0**16])


def controls(**changes):
    values = dict(
        offset=0.0,
        fit_amount=1.0,
        disp_smooth_passes=0,
        disp_smooth_threshold=1.0,
        disp_smooth_min=0.0,
        disp_smooth_max=1.0,
        follow_strength=0.0,
        fit_mode="FULL",
    )
    return SimpleNamespace(**(values | changes))


def falloff(start, width, samples, scale):
    # A zero-width ramp belongs to the Start side at equality. Otherwise measure
    # the remaining distance from End, independently of the forward interpolation.
    start *= scale
    end = start + width * scale
    distances = np.sort(np.array([*samples, start / scale, end / scale]) * scale)
    zeros = np.zeros((len(distances), 3))
    fit = PreparedFit(zeros, zeros, range(len(zeros)), np.empty((0, 2), dtype=int), zeros, body_distances=distances)
    for curve in ("LINEAR", "SHARP", "SMOOTH", "ROOT"):
        weights = fit.proximity_for(Falloff("PRE_FIT", start, end, curve))
        assert np.all((0 <= weights) & (weights <= 1)) and np.all(np.diff(weights) <= 1e-14)
        expected = []
        for d in distances:
            t = 1 if d <= start else 0 if d >= end else (end - d) / (end - start)
            expected.append({"LINEAR": t, "SHARP": t * t, "SMOOTH": 3 * t * t - 2 * t**3, "ROOT": sqrt(t)}[curve])
        np.testing.assert_allclose(weights, expected, atol=2e-14, rtol=2e-14)


def smoothing(order, motions, passes, blend):
    # For a connected pair, each pass preserves the center and scales the
    # difference by (1 - 2b). The second component and isolated row cannot mix.
    originals = np.zeros((6, 3))
    moves = np.array(motions, dtype=float)
    a, b, c, d, isolated, frozen = order
    edges = np.array([(b, a), (c, d), (a, frozen), (isolated, isolated)])
    fit = PreparedFit(originals, moves, order[:5], edges, originals[:5])
    fraction = blend / 16
    got = fit.evaluate(controls(disp_smooth_passes=passes, disp_smooth_min=fraction, disp_smooth_max=fraction))
    for i, j, row in ((a, b, 0), (c, d, 2)):
        left, right = moves[row : row + 2]
        np.testing.assert_allclose(got[i] + got[j], left + right, atol=1e-12)
        np.testing.assert_allclose(got[i] - got[j], (left - right) * (1 - 2 * fraction) ** passes, atol=1e-12)
        assert np.all(np.minimum(left, right) <= got[[i, j]]) and np.all(got[[i, j]] <= np.maximum(left, right))
    np.testing.assert_array_equal(got[isolated], motions[-1])
    np.testing.assert_array_equal(got[frozen], [0, 0, 0])

    # Warm edits change the scale *after* smoothing. Check the inverse row
    # permutation against the closed-form solution, not an earlier evaluation.
    for n in (passes, passes + 1):
        p = controls(fit_amount=0.5, disp_smooth_passes=n, disp_smooth_min=fraction, disp_smooth_max=fraction)
        adjusted = fit.evaluate(p)
        for i, j, row in ((a, b, 0), (c, d, 2)):
            left, right = moves[row : row + 2]
            center = (left + right) / 4
            delta = (left - right) * (1 - 2 * fraction) ** n / 4
            np.testing.assert_allclose(adjusted[[i, j]], [center + delta, center - delta], atol=1e-12, rtol=0)
        np.testing.assert_array_equal(adjusted[isolated], moves[-1] / 2)
        np.testing.assert_array_equal(adjusted[frozen], [0, 0, 0])

    # A single pair's gradient is always its own median. At half the
    # median threshold the pair saturates, at twice the median it stays
    # flat. Keep both gaps above the absolute floor through eight passes.
    pair = np.array([[0, 0, 0], [8, 0, 0]], dtype=float) + moves[0]
    fit = PreparedFit(originals, pair, [a, b], edges[:1], originals[:2])
    for threshold, ratio in ((0.5, 0.25), (2.0, 0.75)):
        p = controls(disp_smooth_passes=passes, disp_smooth_min=0.125, disp_smooth_max=0.375, disp_smooth_threshold=threshold)
        got = fit.evaluate(p)
        np.testing.assert_array_equal(got[a] + got[b], pair.sum(axis=0))
        np.testing.assert_array_equal(got[b] - got[a], [8 * ratio**passes, 0, 0])


def neighbors(pool, points, query, k, scale):
    # Exact squared distances on a small lattice. Any permutation of tied
    # neighbors is legal here, but duplicate or unrelated rows are not.
    k = min(k, len(points))
    tree = pool(np.array(points, dtype=np.float32) * scale)
    distances, indices = tree.query(np.array([query], dtype=np.float32) * scale, k=k)
    rows = indices.ravel().tolist()
    squares = [sum((a - b) ** 2 for a, b in zip(query, point)) for point in points]
    expected = sorted(squares)[:k]
    assert len(set(rows)) == k and [squares[i] for i in rows] == expected
    np.testing.assert_allclose(distances.ravel(), [sqrt(x) * scale for x in expected], rtol=2e-7, atol=0)


def preview(pool, points, query, edits, initial, base):
    # One preserved point and a frozen duplicate. Both belong to the offset
    # groups. Neither may receive a group delta, even after repeated edits.
    n = len(points)
    original = np.array([*points, query, query], dtype=float)
    before = original.copy()
    moves = np.zeros((n, 3))
    moves[:, 2] = np.arange(1, n + 1) / 8
    normals = np.zeros_like(moves)
    normals[:, 0] = 1
    fit = PreparedFit(
        original,
        moves,
        range(n),
        np.empty((0, 2), dtype=int),
        normals,
        preserved_indices=[n],
        original_offset=base / 16,
        offset_group_weights={"a": dict.fromkeys(range(n + 2), 0.5), "b": dict.fromkeys(range(n + 2), 1.0)},
    )
    weights = [1 / max(dist(query, p), 1e-4) for p in points]
    mean = fsum((i + 1) * w for i, w in enumerate(weights)) / (8 * fsum(weights))
    for amount, strength, a, b, current in edits:
        groups = [SimpleNamespace(group_name="a", influence=a), SimpleNamespace(group_name="b", influence=b)]
        offset = (base if initial else current) / 16
        params = controls(offset=offset, fit_amount=amount / 8, follow_strength=strength / 8, follow_neighbors=n, offset_groups=groups)
        got = fit.evaluate(params, batch_tree=pool, initial_fit=initial)
        want = before.copy()
        base_change = (offset - base / 16) * amount / 8
        want[:n, 0] += base_change + offset * (a + 2 * b - 300) / 200
        want[n, 0] += base_change * strength / 8
        want[:n, 2] += np.arange(1, n + 1) * amount / 64
        want[n, 2] += mean * amount * strength / 64
        # One float32 mesh rounding at coordinates up to 18, plus neighbor reduction.
        np.testing.assert_allclose(got, want, atol=2.5e-6, rtol=0)
        np.testing.assert_array_equal(got[-1], query)
        np.testing.assert_array_equal(original, before)
        assert not np.shares_memory(original, got)


def releases(interpret, version, minimum, digest, stamp, nightly):
    # A version rollover beats every older patch, independent of the asset
    # order. An equal nightly is current, even if its digest changes.
    major, minor, patch = version
    tag = "v" + ".".join(map(str, version))
    suffix = f"-nightly-{stamp}" if nightly else ""
    payload = {
        "tag_name": "nightly" if nightly else tag,
        "body": f"SHA256: {digest.hex().upper()}\nBLENDER_MIN={minimum}.0.0",
        "assets": [
            {"name": "notes.txt", "browser_download_url": "notes"},
            {"name": f"Addon-{tag}{suffix}.zip", "browser_download_url": "archive"},
        ],
    }
    for current, blender, expected in (((major - 1, 99, 99), minimum - 1, "available"), (version, minimum, "up_to_date"),
                                       ((major, minor, patch + 1), minimum + 1, "up_to_date")):
        result = interpret(payload, use_nightly=nightly, current_version=current, installed_channel="nightly" if nightly else "stable",
                           blender_version=(blender, 0, 0))
        assert result.status(str(stamp)) == expected
        assert result.release.blender_blocked == (blender < minimum)
        assert result.release.expected_sha256 == digest.hex() and result.release.url == "archive"


def contacts(contact, fallback, axis, height, margin, scale, shift):
    # The small triangle projects inside the large one. Its exact separation
    # along the selected axis is |height|, including contact and equality.
    a = np.array([[0, 0, 0], [8, 0, 0], [0, 8, 0]], dtype=float)
    b = np.array([[1, 1, height], [4, 1, height], [1, 4, height]], dtype=float)
    # Only a mixed edge axis separates these at unit margin: z-y is at
    # most 0 on c and at least 2 on d, for a gap of sqrt(2).
    c = np.array([[-3, 0, 0], [3, 0, 0], [0, 3, 0]], dtype=float)
    d = np.array([[0, -3, -1], [0, 1, 3], [1, 0, 3]], dtype=float)
    left = np.stack([a, b, a, a, c, d])
    right = np.stack([b, a, a + [20, 0, 0], [[2, 2, -1], [2, 2, 1], [3, 3, 0]], d, c])
    left, right = [np.roll((points + shift) * scale, axis, axis=2) for points in (left, right)]
    margins = np.array([margin] * 4 + [1, 1], dtype=float) * scale
    near = height == 0 or abs(height) < margin
    for test in (contact, fallback):
        np.testing.assert_array_equal(test(left, right, margins), [near, near, False, True, False, False])


def main():
    if not __debug__:
        raise RuntimeError("Enable Python assertions for property checks.")
    backend = native.load_backend(Path(sys.argv[1]), Path.cwd)
    if backend is None or backend.follow is None or backend.contact is None:
        raise RuntimeError("Build the native library with Preserve-follow and triangle contact for this host first.")
    counts = {}

    def check(property_fn, *strategies, args=()):
        name = property_fn.__name__
        counts[name] = 0

        @settings(derandomize=True, max_examples=500, deadline=None, print_blob=True)
        @given(st.tuples(*strategies))
        def run(inputs):
            property_fn(*args, *inputs)
            counts[name] += 1

        print(f"Generating {name} cases", flush=True)
        run()
        print(f"{name}: {counts[name]} generated cases", flush=True)

    check(falloff, st.integers(0, 64), st.integers(0, 64), st.lists(st.integers(0, 128), min_size=1, max_size=20), st.sampled_from([2**-16, 1 / 1024, 1, 1024]))
    check(smoothing, st.permutations(range(6)), st.lists(POINT, min_size=5, max_size=5), st.integers(1, 8), st.integers(0, 16))
    check(neighbors, st.lists(POINT, min_size=1, max_size=80), POINT, st.integers(1, 64), SCALE, args=(backend.follow,))
    fallback = runpy.run_path(str(Path(__file__).resolve().parents[1] / "elastic_fit" / "clearance.py"))["_close_pairs"]
    check(contacts, st.integers(0, 2), st.integers(-8, 8), st.integers(0, 8), SCALE, POINT, args=(backend.contact, fallback))
    slider, percent = st.integers(0, 8), st.integers(0, 200)
    edit = st.tuples(slider, slider, percent, percent, slider)
    check(preview, st.lists(POINT, min_size=1, max_size=12), POINT, st.lists(edit, min_size=1, max_size=8), st.booleans(), slider, args=(backend.follow,))
    interpret = runpy.run_path(str(Path(__file__).resolve().parents[1] / "elastic_fit" / "_release.py"))["_interpret_release"]
    version = st.tuples(st.integers(1, 100), st.integers(0, 99), st.integers(0, 99))
    check(releases, version, st.integers(2, 10), st.binary(min_size=32, max_size=32), st.integers(20250101, 20301231), st.booleans(), args=(interpret,))
    print("@@ECF_PROPERTIES@@ " + json.dumps(counts))


if __name__ == "__main__":
    main()
