"""Offline refinement trials on pleated panels above a tilting planar support."""

import json
from time import perf_counter

import numpy as np

from elastic_fit.clearance import Surface


GAP = 0.005  # metres
STEPS = 3
TRAIN_PANELS = ((7, 5, 1), (8, 6, 2))  # columns, rows, pleat cycles
TEST_PANELS = ((9, 7, 2.5), (6, 8, 1.5))
TRAIN_TILTS = (-6, 0, 6)
TEST_TILTS = (-4, 3)
METHODS = ("geometric", "spring", "learned_spring")

# The outward top face has local z = 0. Rotate the box, not the garment.
BOX = np.array([(x, y, z) for z in (-0.3, 0.0) for x, y in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5))])
BOX_FACES = np.array([
    (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
    (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
    (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
], dtype=np.int32)


def frame(degrees):
    angle = np.deg2rad(degrees)
    c, s = np.cos(angle), np.sin(angle)
    return np.array(((c, 0, -s), (0, 1, 0), (s, 0, c)))


def panel(columns, rows, cycles):
    x, y = np.meshgrid(np.linspace(-1, 1, columns), np.linspace(-1, 1, rows))
    z = 0.006 + 0.009 * np.sin(cycles * np.pi * x + 0.7 * y) + 0.003 * y
    points = np.stack((0.018 * (columns - 1) * x, 0.018 * (rows - 1) * y, z), axis=-1).reshape(-1, 3)
    a = np.arange(rows * columns, dtype=np.int32).reshape(rows, columns)[:-1, :-1].ravel()
    b, c, d = a + 1, a + columns + 1, a + columns
    faces = np.vstack((np.column_stack((a, b, c)), np.column_stack((a, c, d))))
    edges = np.vstack((faces[:, :2], faces[:, 1:], faces[:, ::2]))
    return points, faces, np.unique(np.sort(edges, axis=1), axis=0)


def equilibrium(lower, edges):
    """Independent static reference: normal displacements u >= lower.

    Twice the energy is sum(u_i^2) + sum_edges((u_i - u_j)^2): unit
    return springs and a tensioned membrane. This is not a cloth simulator.
    """
    stiffness = np.eye(len(lower))
    for i, j in edges:
        stiffness[i, i] += 1
        stiffness[j, j] += 1
        stiffness[i, j] = stiffness[j, i] = -1

    # Start with every vertex on the obstacle. Release contacts that would
    # require attraction, then solve force balance directly on all free rows.
    u = lower.copy()
    free = np.zeros(len(u), dtype=bool)
    while True:
        reaction = stiffness @ u
        release = ~free & (reaction < -1e-12)
        if not release.any():
            break
        free |= release
        rhs = -stiffness[np.ix_(free, ~free)] @ lower[~free]
        u[free] = np.linalg.solve(stiffness[np.ix_(free, free)], rhs)

    # Feasibility, nonnegative contact pressure and zero force off contact
    # certify the unique minimum of this strictly convex quadratic.
    assert np.all(u >= lower - 1e-11) and np.all(reaction >= -1e-11)
    assert np.all(np.abs(reaction[free]) < 1e-11) and free.any() and not free.all()
    return u


def neighborhood(edges):
    i, j = edges.T
    source, target = np.concatenate((i, j)), np.concatenate((j, i))

    def sums(values):
        return np.bincount(target, weights=values[source])

    return sums, np.bincount(target)


def features(lower, sums, degree):
    # Only posed input geometry and one ring of neighbors, no reference state.
    lift = np.maximum(0, lower)
    mean = sums(lift) / degree
    return np.column_stack((lower, lift, mean, np.maximum(0, mean - lift)))


def train():
    inputs, labels = [], []
    for garment in TRAIN_PANELS:
        points, _, edges = panel(*garment)
        sums, degree = neighborhood(edges)
        for tilt in TRAIN_TILTS:
            lower = GAP - points @ frame(tilt)[2]
            inputs.append(features(lower, sums, degree))
            labels.append(equilibrium(lower, edges))
    weights, _, rank, _ = np.linalg.lstsq(np.vstack(inputs), np.concatenate(labels), rcond=None)
    assert rank == len(weights) and np.isfinite(weights).all()
    return weights


def refine(points, edges, normal, weights):
    lower = GAP - points @ normal
    sums, degree = neighborhood(edges)
    if weights is None:
        u = np.maximum(0, lower)
    else:
        u = np.maximum(lower, features(lower, sums, degree) @ weights)
    # Same projected Jacobi budget after either initialization.
    for _ in range(STEPS):
        u = np.maximum(lower, sums(u) / (1 + degree))
    return points + u[:, None] * normal


def main():
    assert {p[:2] for p in TRAIN_PANELS}.isdisjoint(p[:2] for p in TEST_PANELS)
    assert set(TRAIN_TILTS).isdisjoint(TEST_TILTS)
    start = perf_counter()
    weights = train()
    training_ms = (perf_counter() - start) * 1000
    observations = {method: [] for method in METHODS}
    for garment in TEST_PANELS:
        points, faces, edges = panel(*garment)
        i, j = edges.T
        rest = np.linalg.norm(points[i] - points[j], axis=1)
        for tilt in TEST_TILTS:
            axes = frame(tilt)
            body, normal = BOX @ axes, axes[2]
            lower = GAP - points @ normal
            assert lower.max() > GAP and lower.min() < 0, "Expected both penetration and free space"
            results = {}
            for method in METHODS:
                start = perf_counter()
                candidate = points if method == "geometric" else refine(points, edges, normal, weights if method == "learned_spring" else None)
                fitted = Surface(body, BOX_FACES).repair(candidate, faces, GAP)
                results[method] = fitted, (perf_counter() - start) * 1000

            # Generate test labels only after predictions. Measure full positions
            # and actual edge lengths, not the residual of the candidate update.
            reference = points + equilibrium(lower, edges)[:, None] * normal
            for method, (fitted, elapsed) in results.items():
                local = fitted @ axes.T
                assert np.isfinite(local).all() and np.abs(local[:, :2]).max() < 0.5, "Panel left the planar support"
                # Height is affine on each triangle, so its minimum is at a vertex.
                shortfall = max(0, GAP - local[:, 2].min()) * 1000
                rms = np.sqrt(np.mean(np.sum((fitted - reference) ** 2, axis=1))) * 1000
                lengths = np.linalg.norm(fitted[i] - fitted[j], axis=1)
                distortion = np.abs(lengths / rest - 1).max() * 100
                observations[method].append((shortfall, rms, distortion, elapsed))

    metrics = [{"name": "training_including_simulations", "value": training_ms, "unit": "ms", "limit": None}]
    for method, samples in observations.items():
        gap, rms, distortion, elapsed = np.asarray(samples).T
        for label, value, unit, limit in (
            ("max_gap_shortfall", gap.max(), "mm", 0.001),
            ("worst_panel_equilibrium_rms", rms.max(), "mm", None),
            ("max_edge_distortion", distortion.max(), "%", None),
            ("median_runtime", np.median(elapsed), "ms", None),
        ):
            metrics.append({"name": f"{method}_{label}", "value": float(value), "unit": unit, "limit": limit})
    scope = (
        "Generated pleated panels; linear warm start trained on 7x5 and 8x6 panels at -6/0/6 degrees. "
        "Held out 9x7 and 6x8 panels at -4/3 degrees. Geometric repair alone vs. plane lift or learned lift "
        f"plus {STEPS} projected spring steps, all ending in the same repair. Vertex minima on a planar box top, "
        "5 mm gap; shape vs. a static normal-spring equilibrium, edge distortion vs. input. One wall time per case "
        "including surface construction and repair, excluding fixtures, training and scoring. No dynamics, "
        "self-contact, real garment quality or production selection."
    )
    receipt = {"scope": scope, "metrics": metrics, "cases": len(TEST_PANELS) * len(TEST_TILTS)}
    print("@@ECF_TRIALS@@ " + json.dumps(receipt, allow_nan=False), flush=True)
    for metric in metrics:
        if metric["limit"] is not None and metric["value"] > metric["limit"]:
            raise AssertionError(f"Refinement contact failed: {metric}")


if __name__ == "__main__":
    main()
