"""Worker for benchmark.py. Times only operations on an already prepared fit."""

import argparse
import ctypes as ct
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
# Exercise every fixed-width search on batches large enough to use the pool.
GARMENT_COUNTS = (1, 2, 3, 4, 8, 16, 32, 64)


def balanced_schedule(backends):
    """Warm each backend, then balance every predecessor, including itself."""
    names = list(backends)
    cycle = []
    for i, name in enumerate(names):
        cycle.append(name)
        for other in names[i + 1 :]:
            cycle.extend((name, other))
    # The last warmup closes the cycle. Traverse it in both directions,
    # ending on the same backend so the next block has the same predecessor.
    block = cycle + cycle[-2::-1] + cycle[-1:]
    return names, block * (2 if len(names) == 2 else 1)


def timing_summary(observations) -> dict[str, dict]:
    """Report noise per stage. Never subtract separately computed medians."""
    centers, deviations = {}, {}
    for name, samples in observations.items():
        centers[name], deviations[name] = {}, {}
        for key in samples[0]:
            values = [row[key] * 1000 for row in samples]
            center = median(values)
            centers[name][key] = center
            deviations[name][key] = median(abs(v - center) for v in values)
    return dict(median_ms=centers, mad_ms=deviations, samples_seconds=observations)


def load_prepared_fit():
    # Import the numerical module directly, without running Blender registration.
    spec = spec_from_file_location("deformation", HERE.parents[1] / "elastic_fit" / "deformation.py")
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load the PreparedFit module")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PreparedFit


def synthetic(size: int, percent: int, hem: bool):
    rng = np.random.default_rng(1701 + size)
    # A tapered, pleated surface. Jitter avoids a lattice of artificial ties.
    angle, z = rng.uniform([0, 0], [2 * np.pi, 1], (size, 2)).T
    radius = 0.4 - 0.2 * z + 0.03 * np.cos(14 * angle)
    xyz = np.column_stack((radius * np.cos(angle), radius * np.sin(angle), z))
    count = size * percent // 100
    order = z.argsort() if hem else rng.permutation(size)
    mask = np.zeros(size, dtype=bool)
    mask[order[:count]] = True
    return xyz, np.flatnonzero(~mask), np.flatnonzero(mask), rng.normal(0, 0.02, (size - count, 3))


def garment(path: Path):
    with np.load(path, allow_pickle=False) as arrays:
        xyz = np.ascontiguousarray(arrays["originals"], dtype=np.float64)
        fitted, targets = arrays["fitted_indices"], arrays["preserved_indices"]
        disp = np.ascontiguousarray(arrays["displacements"], dtype=np.float64)
    for indices in (fitted, targets):
        if indices.ndim != 1 or indices.dtype.kind not in "iu" or not len(indices) or len(np.unique(indices)) != len(indices):
            raise ValueError("Expected nonempty, unique integer vertex indices in each group")
    if not np.isfinite(xyz).all() or not np.isfinite(disp).all() or np.max(np.abs(xyz)) > 1e15:
        raise ValueError("Expected finite garment data within float32 distance range")
    return xyz, fitted, targets, disp


def workloads(path):
    yield "scatter-10", synthetic(1024, 10, False), (*range(1, 33), 64)
    yield "hem-30", synthetic(10240, 30, True), GARMENT_COUNTS
    yield "scatter-30", synthetic(10240, 30, False), (8, 32)
    yield "scatter-10-large", synthetic(49152, 10, False), (8, 32)
    yield "scatter-50", synthetic(49152, 50, False), (8, 32)
    if path:
        yield "garment", garment(path), GARMENT_COUNTS


def prepare(data, factory):
    xyz, fitted, targets, disp = data
    return PreparedFit(
        xyz, disp, fitted.tolist(), np.empty((0, 2), dtype=np.int32), np.zeros_like(disp), preserved_indices=targets.tolist(), follow_backend=lambda: factory
    )


def settings(k):
    return SimpleNamespace(fit_amount=1.0, offset=0.0, disp_smooth_passes=0, follow_strength=1.0, follow_neighbors=k)


def peak_rss_bytes():
    if sys.platform == "win32":

        class Counters(ct.Structure):
            _fields_ = [("size", ct.c_uint32), ("faults", ct.c_uint32), ("peak", ct.c_size_t), ("rest", ct.c_size_t * 7)]

        counters = Counters()
        get_memory = ct.windll.psapi.GetProcessMemoryInfo
        get_memory.argtypes = [ct.c_void_p, ct.POINTER(Counters), ct.c_uint32]
        if not get_memory(-1, ct.byref(counters), ct.sizeof(counters)):
            raise ct.WinError()
        return counters.peak
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def memory_run(factory, path):
    # One backend per fresh interpreter; include the retained tree and cached apply.
    for _, data, counts in workloads(path):
        fit = prepare(data, factory)
        p = settings(min(max(counts), len(data[1])))
        fit.evaluate(p, initial_fit=True)
        fit.evaluate(p)
        del fit
    return {"peak_rss_bytes": peak_rss_bytes()}


def sample(fit, tree, queries, k):
    p = settings(k)
    fit.clear_follow_cache()
    initial = fit.evaluate(p, initial_fit=True, profile=True)
    cold = fit.last_timings["preserve"]
    p.fit_amount = 0.625
    warm = fit.evaluate(p, profile=True)
    cached = fit.last_timings["preserve"]
    p.follow_neighbors = 2 if k == 1 else 1
    fit.evaluate(p)
    p.follow_neighbors = k
    changed = fit.evaluate(p, profile=True)
    refresh = fit.last_timings["preserve"]
    start = perf_counter_ns()
    distances, rows = tree.query(queries, k=k)
    query = (perf_counter_ns() - start) * 1e-9
    times = dict(cold=cold, query=query, change_k=refresh, cached=cached)
    return times, (distances, rows, initial, warm, changed)


def differences(expected, actual):
    failures = []
    for label, reference, candidate in zip(("distances", "rows", "initial", "warm", "changed"), expected, actual):
        if candidate.shape != reference.shape or candidate.dtype != reference.dtype:
            failures.append(label + ": shape or dtype")
        elif label == "rows":
            # A different tie winner can move a vertex in a different direction.
            if not np.array_equal(reference, candidate):
                failures.append(f"rows: {np.count_nonzero(reference != candidate)} mismatches")
        elif not np.allclose(reference, candidate, rtol=2e-7, atol=0 if label == "distances" else 1e-7):
            failures.append(f"{label}: max error {np.max(np.abs(reference - candidate)):.4g}")
    return failures


def measure_case(runs, points, queries, k, warmup, order):
    observations = {name: [] for name in runs}
    errors = {name: set() for name in runs}
    expected = None
    for index, name in enumerate(warmup + order):
        fit, factory, tree = runs[name]
        start = perf_counter_ns()
        fresh = factory(points)
        build = (perf_counter_ns() - start) * 1e-9
        del fresh
        times, output = sample(fit, tree, queries, k)
        if expected is None:
            assert name == "pykdtree"
            expected = output
        else:
            errors[name].update(differences(expected, output))
        if index >= len(warmup):
            times["build"] = build
            observations[name].append(times)
    return timing_summary(observations), {name: sorted(items) for name, items in errors.items() if items}


def edge_cases(factories, failures):
    # Coincident seam vertices and equidistant points have different displacements.
    # Report tie-order differences even when they leave the weighted position intact.
    checks = {}
    for n in (4, 34):
        xyz = np.zeros((n + 1, 3))
        xyz[2:n:2, 0] = 1
        xyz[3:n:2, 0] = -1
        rows = np.arange(n)
        rows[:2] = [1, 0]
        data = xyz, rows, np.array([n]), np.arange(n * 3).reshape(n, 3) * 0.01
        for k in (1, 2, 3, n):
            case = f"seam-{n}/k={k}"
            points, queries = xyz[rows].astype(np.float32), xyz[n:].astype(np.float32)
            reference = factories["pykdtree"]
            _, expected = sample(prepare(data, reference), reference(points), queries, k)
            for name, factory in factories.items():
                if name == "pykdtree":
                    continue
                _, outputs = sample(prepare(data, factory), factory(points), queries, k)
                if errors := differences(expected, outputs):
                    checks.setdefault(name, {})[case] = errors
                    failures[name].append(f"{case}/equivalence")
    return checks


def cached_control(data, counts, reference, candidate):
    """Time two independent reference fits and one pooled fit without intervening searches."""
    fits = [prepare(data, factory) for factory in (reference, reference, candidate)]
    blocks = 5 if len(data[2]) <= 512 else 2 if len(data[2]) <= 4096 else 1
    _, order = balanced_schedule(range(3))
    results = {}
    for k in dict.fromkeys(min(count, len(data[1])) for count in counts):
        p = settings(k)
        for fit in fits:
            fit.evaluate(p)
        samples = [[], [], []]
        for index in order * blocks:
            p.fit_amount = 0.5 if len(samples[index]) % 2 else 0.75
            fit = fits[index]
            fit.evaluate(p, profile=True)
            samples[index].append(fit.last_timings["preserve"] * 1000)
        ref, repeat, pooled = samples
        results[k] = {
            "samples_ms": dict(reference=ref, repeat=repeat, pooled=pooled),
            "repeat_delta_pct": 100 * (median(repeat) / median(ref) - 1),
            "pooled_delta_pct": 100 * (median(pooled) / median(ref) - 1),
        }
    return results


def cache_diagnostics(factories, path):
    # Run after the main measurements so these probes cannot warm their caches.
    controls = {}
    for label, data, counts in workloads(path):
        measurements = cached_control(data, counts, factories["pykdtree"], factories["rust"])
        for k, measurement in measurements.items():
            controls[f"{label}/k={k}"] = measurement
    return controls


def compare(factories, path):
    failures = {name: [] for name in factories if name != "pykdtree"}
    edges = edge_cases(factories, failures)
    warmup, order = balanced_schedule(factories)
    cases = []
    for label, data, counts in workloads(path):
        xyz, fitted, targets, _ = data
        queries = xyz[targets].astype(np.float32)
        points = xyz[fitted].astype(np.float32)
        runs = {name: (prepare(data, factory), factory, factory(points)) for name, factory in factories.items()}
        for k in dict.fromkeys(min(count, len(data[1])) for count in counts):
            summary, errors = measure_case(runs, points, queries, k, warmup, order)
            case = f"{label}/k={k}"
            for name in errors:
                failures[name].append(f"{case}/equivalence")
            cases.append(dict(case=case, vertices=len(xyz), fitted=len(fitted), targets=len(targets), errors=errors, **summary))
    return dict(numpy=np.__version__, repeats=len(order) // len(factories), warmup=warmup, order=order, cases=cases, seam_errors=edges, failures=failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backends", nargs="+")
    parser.add_argument("--garment", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(HERE.parents[1]))
    from tools.follow_bench.backends import factories

    sys.path.insert(0, str(Path.cwd()))
    PreparedFit = load_prepared_fit()
    selected = factories(args.backends, Path.cwd())
    if len(selected) == 1:
        result = memory_run(next(iter(selected.values())), args.garment)
    else:
        result = compare(selected, args.garment)
        result["cache_controls"] = cache_diagnostics(selected, args.garment)
    print(json.dumps(result, allow_nan=False))
