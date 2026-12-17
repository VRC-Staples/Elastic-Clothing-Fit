"""Measure a two-panel garment through the registered Fit and Apply operators."""

import json
from math import cos, sin, tau
from statistics import median
from time import perf_counter
import tracemalloc

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np


GAP = 0.005  # One Blender unit is one metre in this fixture.
TIMED_FITS = 5


def shell(name, segments, rows, half_height, *, garment=False):
    # Elliptical hip, narrower waist and rib cage. The garment spans only the
    # side wall and starts both inside and outside it (-2 to +14 mm of ease).
    columns = list(range(segments))
    links = [(i, (i + 1) % segments) for i in columns]
    if garment:
        # Two disconnected panels with distinct, coincident rows at both sides.
        side = segments // 2
        columns = [*range(side + 1), *range(side, segments), 0]
        links = [(i, i + 1) for i in range(segments + 1) if i != side]
    stride = len(columns)
    vertices, faces, seams = [], [], []
    for row in range(rows):
        z = half_height * (2 * row / (rows - 1) - 1)
        waist = cos(tau * z / 0.54)
        start = len(vertices)
        for column in columns:
            angle = tau * column / segments
            ease = 0.006 + 0.008 * cos(2 * angle + 3 * z) if garment else 0.0
            x = (0.153 - 0.026 * waist + ease) * cos(angle)
            y = (0.113 - 0.018 * waist + ease) * sin(angle)
            vertices.append((x, y, z))
        if garment:
            seams.extend(((start, start + stride - 1), (start + side, start + side + 1)))
        if row:
            for left, right in links:
                a, b = start + left, start + right
                faces.extend(((a - stride, b - stride, b), (a - stride, b, a)))
    if not garment:
        faces.extend((tuple(reversed(range(stride))), tuple(range(len(vertices) - stride, len(vertices)))))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj, np.asarray(seams, dtype=np.int32)


def coordinates(mesh):
    data = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", data)
    return data.reshape(-1, 3)


def run_fit(clothing, original):
    # Time Fit up to the live Preview only. Keep tracing off the timed path.
    samples = []
    for trial in range(TIMED_FITS + 1):
        start = perf_counter()
        result = bpy.ops.efit.fit()
        seconds = perf_counter() - start
        assert result == {"FINISHED"}, f"Fit returned {result}"
        if trial:
            samples.append(seconds * 1000)
        assert bpy.ops.efit.preview_cancel() == {"FINISHED"}, "Could not reset the garment"
        assert np.array_equal(coordinates(clothing.data), original), "Cancel changed the benchmark input"

    tracemalloc.start()
    try:
        result = bpy.ops.efit.fit()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result == {"FINISHED"}, f"Traced Fit returned {result}"
    assert bpy.ops.efit.preview_apply() == {"FINISHED"}, "Could not apply the measured fit"
    return median(samples), peak / 2**20


def signed_distance(surface, point):
    # For this closed, consistently wound torso the nearest face's outward
    # normal distinguishes penetration from a gap of the same magnitude.
    position = Vector(point)
    nearest, normal, _, distance = surface.find_nearest(position)
    return -distance if (position - nearest).dot(normal) < 0 else distance


def lengths(vectors):
    return np.linalg.norm(vectors, axis=1)


def metric(name, value, unit, limit=None):
    return {"name": name, "value": float(value), "unit": unit, "limit": limit}


def main():
    body, _ = shell("ECF_QualityBody", 192, 65, 0.34)
    clothing, seams = shell("ECF_QualityGarment", 96, 33, 0.27, garment=True)
    settings = bpy.context.scene.efit_props
    settings.body_obj = body
    settings.clothing_obj = clothing
    settings.fit_amount = 1.0
    settings.offset = GAP
    settings.proxy_triangles = 10000
    settings.use_proxy_hull = False
    settings.use_proximity_falloff = False
    settings.disp_smooth_passes = 0
    settings.smooth_iterations = 0
    settings.post_laplacian = False

    # Sample the original body, not the fit proxy or the add-on's distance cache.
    surface = BVHTree.FromObject(body, bpy.context.evaluated_depsgraph_get())
    mesh = clothing.data
    original = coordinates(mesh)
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    left, right = edges.reshape(-1, 2).T
    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    a, b, c = corners.reshape(-1, 3).T
    runtime, peak = run_fit(clothing, original)
    fitted = coordinates(clothing.data)
    assert np.isfinite(fitted).all(), "Applied fit contains non-finite coordinates"
    new_corners = np.empty(len(clothing.data.loops), dtype=np.int32)
    clothing.data.loops.foreach_get("vertex_index", new_corners)
    assert np.array_equal(corners, new_corners), "Fit changed garment topology or winding"

    # Vertices alone can miss clipping between samples of a curved surface.
    midpoints = (fitted[left] + fitted[right]) / 2
    centroids = (fitted[a] + fitted[b] + fitted[c]) / 3
    distances = np.fromiter(
        (signed_distance(surface, p) for points in (fitted, midpoints, centroids) for p in points),
        dtype=np.float64, count=len(fitted) + len(midpoints) + len(centroids),
    )
    strain = lengths(fitted[left] - fitted[right]) / lengths(original[left] - original[right]) - 1
    before = np.cross(original[b] - original[a], original[c] - original[a])
    after = np.cross(fitted[b] - fitted[a], fitted[c] - fitted[a])
    inverted = np.count_nonzero(np.sum(before * after, axis=1) <= 0)
    area_change = lengths(after).sum(dtype=np.float64) / lengths(before).sum(dtype=np.float64) - 1
    separation = lengths(fitted[seams[:, 0]] - fitted[seams[:, 1]])

    # Full Fit should leave the requested gap within 10% even across triangle
    # chords. Allow local stretch for the varying ease but not a collapsed edge,
    # substantial overall resizing, a foldover, or an opened side seam.
    metrics = [
        metric("max_penetration_depth", max(0.0, -distances.min()) * 1000, "mm", 0.0),
        metric("max_clearance_error", np.abs(distances - GAP).max() * 1000, "mm", 0.5),
        metric("max_edge_distortion", np.abs(strain).max() * 100, "%", 20.0),
        metric("inverted_or_collapsed_triangles", inverted, "triangles", 0.0),
        metric("absolute_area_change", abs(area_change) * 100, "%", 5.0),
        metric("max_seam_separation", separation.max() * 1000, "mm", 0.01),
        metric("median_fit_runtime", runtime, "ms"),
        metric("peak_traced_fit_memory", peak, "MiB"),
    ]
    scope = (
        f"Blender {bpy.app.version_string}; torso {len(body.data.vertices)} vertices, two-panel garment "
        f"{len(fitted)} vertices, {len(midpoints)} edges, {len(centroids)} triangles, {len(seams)} seam pairs; "
        f"{len(distances)} clearance samples (vertices, edge midpoints, centroids) after Apply; "
        f"Full Fit 100%, {GAP * 1000:g} mm gap, no smoothing or falloff; Fit to Preview only: "
        f"1 warm-up, {TIMED_FITS} wall times, 1 separate tracemalloc peak (traced allocations, not process RSS)."
    )
    receipt = {"metrics": metrics, "scope": scope, "cases": 1}
    print("@@ECF_QUALITY@@ " + json.dumps(receipt, allow_nan=False), flush=True)
    failures = [f"{m['name']} {m['value']:.6g} > {m['limit']} {m['unit']}" for m in metrics if m["limit"] is not None and m["value"] > m["limit"]]
    if failures:
        raise AssertionError("Fit quality: " + "; ".join(failures))


if __name__ == "__main__":
    main()
