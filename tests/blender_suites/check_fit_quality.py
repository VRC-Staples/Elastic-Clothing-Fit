"""Measure a curved torso, layered panels and a folded strip through Fit and Apply."""

import json
from math import cos, pi, sin, tau
from statistics import median
from time import perf_counter
import tracemalloc

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from _programmatic_geometry import make_notched_body
from check_clearance import MM, POSITION_TOLERANCE, fixture, mesh_object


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


def _fit_panel(p, solver, faces, half, full):
    """Measure the live and applied garment against world-space landmarks in mm."""
    cloth = p.clothing_obj
    p.fit_solver, p.fit_amount = solver, 0.5
    p.minimum_clearance = 2 * MM
    original = coordinates(cloth.data)
    origin = np.array(p.body_obj.location)

    def world_mm():
        obj = cloth.evaluated_get(bpy.context.evaluated_depsgraph_get())
        assert [tuple(poly.vertices) for poly in obj.data.polygons] == faces, f"{cloth.name}: topology or winding changed"
        return (np.array([tuple(obj.matrix_world @ v.co) for v in obj.data.vertices]) - origin) / MM

    def normals(points):
        a, b, c = points[faces].transpose(1, 0, 2)
        return np.cross(b - a, c - a)

    before = world_mm()
    reference = normals(before)
    samples = []
    assert bpy.ops.efit.fit() == {"FINISHED"}, solver
    samples.append(world_mm())
    p.fit_amount = 1
    samples.append(world_mm())
    assert bpy.ops.efit.preview_apply() == {"FINISHED"}, solver
    samples.append(world_mm())
    for points in samples:
        assert (np.sum(reference * normals(points), axis=1) > 0).all(), f"{solver}: {cloth.name} folded over or collapsed"
    error = max(lengths(points - expected).max() for points, expected in zip(samples, (half, full, full)))
    assert bpy.ops.efit.remove() == {"FINISHED"}
    np.testing.assert_array_equal(coordinates(cloth.data), original)
    return before, samples, error


def _layered_panels(p):
    # Two asymmetric cuts share a footprint. The lining starts 2 mm inside
    # the box and the outer layer 14 mm outside. Only the outer layer has
    # a 2 x 60 mm strap, attached along the short edge between rows 3 and 4.
    body, cloth, _, _ = fixture(False)
    outline = [(-60, -45), (46, -35), (42, 24), (24, 24), (22, 24), (-37, 24)]
    n = len(outline)
    points = [(x, y, z) for z in (-2, 14) for x, y in outline] + [(24, 84, 14), (22, 84, 14)]
    faces = [(base, base + i, base + i + 1) for base in (0, n) for i in range(1, n - 1)]
    faces.extend(((n + 4, n + 3, 2 * n), (n + 4, 2 * n, 2 * n + 1)))
    cloth.data.clear_geometry()
    cloth.data.from_pydata((np.array(points) * MM).tolist(), [], faces)
    p.body_obj, p.clothing_obj, p.offset = body, cloth, 4 * MM
    outer = cloth.vertex_groups.new(name="Outer layer")
    outer.add(list(range(n, 2 * n)), 1, "REPLACE")
    outer.add([2 * n, 2 * n + 1], 0.25, "REPLACE")
    tuning = p.offset_groups.add()
    tuning.group_name, tuning.influence = outer.name, 200

    # A 4 mm wrap plus 4 mm at full weight or 1 mm at quarter weight.
    # The group adjustment is independent of Fit Amount. Halfway, the
    # lining is at +1 mm unless the world-space floor raises it to +2.
    half = np.array(points, dtype=float)
    full = half.copy()
    half[n:2 * n, 2], half[2 * n:, 2] = 13, 10
    full[:n, 2], full[n:2 * n, 2], full[2 * n:, 2] = 4, 8, 5
    for solver, lining in (("CLASSIC", 1), ("CONSTRAINED", 2)):
        half[:n, 2] = lining
        _, samples, error = _fit_panel(p, solver, faces, half, full)
        # Identical triangles on both layers: vertical separation is
        # affine on each triangle, so its extrema occur at these corners.
        separation = max(np.abs(points[n:2 * n, 2] - points[:n, 2] - gap).max()
                         for points, gap in zip(samples, (13 - lining, 4, 4)))
        width = max(abs(np.linalg.norm(points[i] - points[i + 1]) - 2)
                    for points in samples for i in (n + 3, 2 * n))
        prefix = f"layered_{solver.lower()}_"
        yield [
            metric(prefix + "max_position_error", error, "mm", POSITION_TOLERANCE),
            metric(prefix + "max_layer_gap_error", separation, "mm", POSITION_TOLERANCE),
            metric(prefix + "max_strap_width_error", width, "mm", POSITION_TOLERANCE),
        ]
    p.offset_groups.clear()


def _folded_strip(p):
    # A continuous strip goes down one wall, across the recessed back and
    # up the opposite wall of a U-shaped body. In mm the cavity is bounded
    # by x = +/-100 and y = -100. Bevels bridge the two inside corners.
    body = make_notched_body()
    body.location, body.scale = (0.125, -0.25, 0.5), (0.1, 0.1, 0.1)
    path = [(-92, 74), (-92, -66), (-50, -94), (46, -94), (88, -48), (88, 33)]
    start = np.array([(x, y, z) for x, y in path for z in (-18, 18)], dtype=float)
    faces = []
    for i in range(0, len(start) - 2, 2):
        faces.extend(((i, i + 1, i + 3), (i, i + 3, i + 2)))
    # A quarter turn after nonuniform scale maps (2y, -x, z/2) to (x,y,z).
    cloth = mesh_object("Folded strip", [(2 * y, -x, z / 2) for x, y, z in start], faces)
    cloth.location, cloth.rotation_euler.z = body.location, pi / 2
    cloth.scale = (0.5, 1, 2)
    p.body_obj, p.clothing_obj, p.offset = body, cloth, 5 * MM

    # The 5 mm clothing-space wrap leaves 5 mm at each side and 2.5 mm
    # at the back. Every triangle stays inside the convex clear portion
    # of the recess if its three vertices do; a hull would bridge the U.
    full = start.copy()
    full[:4, 0], full[4:8, 1], full[8:, 0] = -95, -97.5, 95
    half = (start + full) / 2
    for solver in ("CLASSIC", "CONSTRAINED"):
        before, samples, error = _fit_panel(p, solver, faces, half, full)
        np.testing.assert_allclose(before, start, atol=POSITION_TOLERANCE, rtol=0)
        for points in samples:
            assert np.max(np.abs(points[:, 0])) <= 98 and points[:, 1].min() >= -98, f"{solver}: folded strip misses 2 mm gap"

        def edges(points):
            triangles = points[faces]
            return np.linalg.norm(triangles - np.roll(triangles, 1, axis=1), axis=2)

        rest = edges(before)
        strain = max(np.abs(edges(points) / rest - 1).max() for points in samples)
        # Only the bevels change length. The largest relative endpoint
        # shift is under 8 mm on an edge longer than 50 mm (under 16%).
        prefix = f"folded_{solver.lower()}_"
        yield [
            metric(prefix + "max_position_error", error, "mm", POSITION_TOLERANCE),
            metric(prefix + "max_edge_distortion", strain * 100, "%", 16.0),
        ]


def main():
    body, _ = shell("ECF_QualityBody", 192, 65, 0.34)
    clothing, seams = shell("ECF_QualityGarment", 96, 33, 0.27, garment=True)
    settings = bpy.context.scene.efit_props
    settings.fit_solver = "CLASSIC"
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
    cases = 1
    for garment in (_layered_panels, _folded_strip):
        for measurements in garment(settings):
            metrics.extend(measurements)
            cases += 1
    scope += (
        " Additional untimed Classic and Constrained cases: asymmetric lining, outer panel and 2 mm strap "
        "(4 mm offset, full and quarter weights); folded strip inside a U (5 mm local offset, rotated and scaled). "
        "All vertices at 50% and 100% Preview and after full Apply; 2 mm Constrained floor. "
        "Position, layer gap and strap width tolerance: 0.01 mm, 1/200 of the strap width."
    )
    receipt = {"metrics": metrics, "scope": scope, "cases": cases}
    print("@@ECF_QUALITY@@ " + json.dumps(receipt, allow_nan=False), flush=True)
    failures = [f"{m['name']} {m['value']:.6g} > {m['limit']} {m['unit']}" for m in metrics if m["limit"] is not None and m["value"] > m["limit"]]
    if failures:
        raise AssertionError("Fit quality: " + "; ".join(failures))


if __name__ == "__main__":
    main()
