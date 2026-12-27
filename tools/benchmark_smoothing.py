"""Compare repeated PreparedFit.evaluate calls with and without smoothing reuse.

Run with host Python -I -B tools/benchmark_smoothing.py. No Blender, assets,
native library, construction or tracing in the timed slider blocks. CPU is
process time (coarse on Windows); allocation peaks are tracemalloc bytes,
not process RSS. The second peak includes retained first-call allocations.
"""

import json
from pathlib import Path
import runpy
from statistics import median
import sys
from time import perf_counter_ns, process_time_ns
import tracemalloc
from types import SimpleNamespace

import numpy as np


PreparedFit = runpy.run_path(str(Path(__file__).resolve().parents[1] / "elastic_fit" / "deformation.py"))["PreparedFit"]


class Uncached(PreparedFit):
    # The previous path ran the same validated passes on every edit. Bypass
    # lookup AND snapshot creation; clearing the entry would charge for both.
    _smoothed_rows = PreparedFit._smooth_passes


def panel(rows, shuffled):
    grid = np.arange(128 * 64).reshape(128, 64)
    edges = np.vstack([np.column_stack((a.ravel(), b.ravel())) for a, b in (
        (grid[:, :-1], grid[:, 1:]), (grid[:-1], grid[1:]), (grid[:-1, :-1], grid[1:, 1:]),
    )])
    y, x = np.indices(grid.shape).reshape(2, -1) / 128
    original = np.column_stack((x, y, 0.01 * np.cos(40 * x)))
    ids = grid[:rows].ravel()
    if shuffled:
        ids = np.random.default_rng(1701).permutation(ids)
    movement = np.zeros((len(ids), 3))
    movement[:, 2] = 0.02 * np.sin(31 * x[ids]) * np.cos(19 * y[ids])
    normals = np.zeros_like(movement)
    normals[:, 2] = 1
    return original, movement, ids.tolist(), edges, normals


def edits(mode):
    return [SimpleNamespace(offset=0., fit_amount=(i + 1) / 8, follow_strength=0.,
                            disp_smooth_passes=0 if mode == "off" else 2,
                            disp_smooth_threshold=1. + (i % 2 if mode == "changing" else 0),
                            disp_smooth_min=0.125, disp_smooth_max=0.5) for i in range(8)]


def memory(cls, data, sequence):
    fit = cls(*data)
    tracemalloc.start()
    try:
        fit.evaluate(sequence[0])
        retained, cold = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        fit.evaluate(sequence[1])
        return dict(first_peak=cold, retained=retained, edit_peak=tracemalloc.get_traced_memory()[1])
    finally:
        tracemalloc.stop()


def measure(rows, shuffled, mode):
    data, sequence = panel(rows, shuffled), edits(mode)
    models = (Uncached, PreparedFit)
    fits = [cls(*data) for cls in models]
    for p in sequence:
        before, after = (fit.evaluate(p) for fit in fits)
        np.testing.assert_array_equal(before.view(np.uint64), after.view(np.uint64))
    samples = [[], []]
    block = sequence * (2 if rows == 128 else 8)
    # Alternate the first runner; each block ends at the last slider value.
    for i in (0, 1, 1, 0, 0, 1, 1, 0):
        evaluate = fits[i].evaluate
        cpu = process_time_ns()
        start = perf_counter_ns()
        for p in block:
            evaluate(p)
        elapsed = perf_counter_ns() - start
        samples[i].append((elapsed, process_time_ns() - cpu))
    result = dict(vertices=len(data[0]), fitted=len(data[2]), shuffled=shuffled, mode=mode, calls=len(block) * len(samples[0]))
    for name, cls, measurements in zip(("uncached", "prepared"), models, samples):
        wall, cpu = zip(*measurements)
        result[name] = dict(median_wall_us_per_edit=round(median(wall) / len(block) / 1000, 2),
                            wall_ms=sum(wall) / 1e6, cpu_ms=sum(cpu) / 1e6, traced_bytes=memory(cls, data, sequence))
    return result


if __name__ == "__main__":
    cases = [(16, False, "amount"), (16, True, "amount"), (16, True, "changing"), (16, True, "off"), (128, False, "amount")]
    print(json.dumps(dict(python=sys.version.split()[0], numpy=np.__version__, cases=[measure(*case) for case in cases]), indent=2))
