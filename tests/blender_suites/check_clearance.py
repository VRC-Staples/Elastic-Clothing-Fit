"""Compare registered fits against closed solids with analytic cross sections."""

import json
from math import sqrt

import bpy
import numpy as np


# Fixture coordinates and measurements are in mm. Blender stores metres here.
MM = 0.001
POSITION_TOLERANCE = 0.01


def square(x, y, z, radius):
    return [(x + dx * radius, y + dy * radius, z) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def mesh_object(name, points, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata((np.asarray(points) * MM).tolist(), [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def fixture(bump):
    # Counterclockwise rings looking down. The top annulus joins the pyramid
    # at its base; no internal cap or duplicate vertices at the join.
    top = -5 if bump else 0
    points = square(10, 10, -80, 110) + square(10, 10, top, 110)
    faces = [(3, 2, 1, 0)]
    for i in range(4):
        j = (i + 1) % 4
        faces.append((i, j, j + 4, i + 4))
        if bump:
            faces.extend(((4 + i, 4 + j, 8 + j, 8 + i), (8 + i, 8 + j, 12)))
    if bump:
        points.extend(square(10, 10, top, 6))
        points.append((10, 10, 1))
        panel = [(0, 0, 0), (60, 0, 0), (0, 60, 0)]
        triangles = [(0, 1, 2)]
    else:
        faces.append((4, 5, 6, 7))
        # A second, disconnected panel already at the target gap must not
        # move just because its embedded neighbour needs a correction.
        panel = square(-25, 0, -12, 20) + square(25, 0, 5, 20)
        triangles = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)]
    body = mesh_object("ClearanceBody", points, faces)
    cloth = mesh_object("ClearancePanel", panel, triangles)
    if bump:
        # Different origins and unapplied clothing scale. In particular, a
        # 1 mm clothing-space correction is not a 1 mm world-space correction.
        body.location = (0.35, -0.22, 1.1)
        cloth.location = (0.39, -0.25, 1.125)
        cloth.rotation_euler.z = 0.31
        cloth.scale = (0.85, 1.2, 1.5)
        bpy.context.view_layer.update()
        cloth.data.transform(cloth.matrix_world.inverted() @ body.matrix_world)
    bpy.context.view_layer.update()
    return body, cloth, np.asarray(panel, dtype=float), triangles


def coordinates(obj):
    return np.array([tuple(v.co) for v in obj.data.vertices])


def clip(polygon, signed):
    """Intersect a convex 3D polygon with the negative side of a plane."""
    result = []
    if polygon:
        a = polygon[-1]
        da = signed(a)
        for b in polygon:
            db = signed(b)
            if (da < 0) != (db < 0):
                result.append(a + (b - a) * (da / (da - db)))
            if db < 0:
                result.append(b)
            a, da = b, db
    return result


def inside_area(vertices, triangles, bump):
    # The entire panel is over the box footprint, above its bottom, and in
    # the bump case above the base. Thus only these top planes can cut it.
    assert np.all((-100 < vertices[:, :2]) & (vertices[:, :2] < 120))
    assert vertices[:, 2].min() > (-5 if bump else -80)
    area = 0.0
    for triangle in triangles:
        poly = [vertices[i] for i in triangle]
        if bump:
            # z < 1 - max(|x-10|, |y-10|). At z=0 this cuts a 2 by 2 square.
            for axis in (0, 1):
                for sign in (-1, 1):
                    poly = clip(poly, lambda v: v[2] - 1 + sign * (v[axis] - 10))
        else:
            poly = clip(poly, lambda v: v[2])
        for i in range(1, len(poly) - 1):
            area += 0.5 * np.linalg.norm(np.cross(poly[i] - poly[0], poly[i + 1] - poly[0]))
    return area


def depth_and_gap(vertices, bump):
    if not bump:
        z = vertices[:, 2].min()
        return max(0, -z), max(0, z)

    # The classic triangle is horizontal at z=0. The deepest point, directly
    # over the apex, is 1/sqrt(2) mm from each sloping face. For a lifted
    # triangle the apex is the supporting point, with its normal projection
    # strictly inside the triangle. Check both conditions before using it.
    a, b, c = vertices
    normal = np.cross(b - a, c - a)
    normal /= np.linalg.norm(normal)
    assert normal[2] > abs(normal[0]) + abs(normal[1])
    apex = np.array((10, 10, 1))
    for start, end in ((a, b), (b, c), (c, a)):
        assert np.cross(end - start, apex - start) @ normal > 0
    distance = (a - apex) @ normal
    if distance >= 0:
        return 0, distance
    return -distance / (normal[2] * sqrt(2)), 0


def expected_positions(panel, amount, constrained, minimum):
    expected = panel.copy()
    if len(panel) == 3:
        if constrained:
            expected[:, 2] = 1 + minimum
    else:
        # Classic interpolates from -12 to +5: at 67% it stops at -0.61 mm.
        height = -12 + 17 * amount
        expected[:4, 2] = max(height, minimum) if constrained else height
    return expected


def run_case(body, cloth, panel, triangles, solver, amount):
    bump = len(panel) == 3
    constrained = solver == "CONSTRAINED"
    p = bpy.context.scene.efit_props
    p.body_obj, p.clothing_obj = body, cloth
    p.fit_solver = solver
    p.fit_amount = amount
    p.offset = 5 * MM
    p.minimum_clearance = MM
    p.use_proxy_hull = p.use_proximity_falloff = False
    p.proxy_triangles = 10000
    p.disp_smooth_passes = p.smooth_iterations = 0
    p.post_laplacian = False
    original = coordinates(cloth)
    body_points = coordinates(body)
    body_transform = np.array(body.matrix_world)
    origin = body_transform[:3, 3]
    label = f"{solver} {amount:.0%}"

    def positions():
        assert [tuple(f.vertices) for f in cloth.data.polygons] == triangles, f"{label}: topology or winding changed"
        transform = np.array(cloth.matrix_world)
        world = coordinates(cloth) @ transform[:3, :3].T + transform[:3, 3]
        assert np.isfinite(world).all(), f"{label}: nonfinite coordinates"
        return (world - origin) / MM

    def preview_error(strength, minimum):
        expected = expected_positions(panel, strength, constrained, minimum)
        actual = positions()
        if constrained:
            _, gap = depth_and_gap(actual, bump)
            assert gap >= minimum, f"{label}: measured {gap} mm below the {minimum} mm Preview floor"
        return np.linalg.norm(actual - expected, axis=1).max()

    assert bpy.ops.efit.fit() == {"FINISHED"}, label
    errors = [preview_error(amount, 1)]
    p.minimum_clearance = 2 * MM
    errors.append(preview_error(amount, 2))
    if not bump:
        other = 1.0 if amount == 0.67 else 0.67
        p.fit_amount = other
        errors.append(preview_error(other, 2))
    assert bpy.ops.efit.preview_cancel() == {"FINISHED"}, label
    assert np.array_equal(coordinates(cloth), original), f"{label}: Cancel did not restore input"

    p.fit_amount = amount
    p.minimum_clearance = MM
    assert bpy.ops.efit.fit() == {"FINISHED"}, label
    preview = coordinates(cloth)
    assert bpy.ops.efit.preview_apply() == {"FINISHED"}, label
    assert np.array_equal(coordinates(cloth), preview), f"{label}: Apply changed unsmoothed Preview"
    assert np.array_equal(coordinates(body), body_points) and np.array_equal(body.matrix_world, body_transform), f"{label}: body moved"
    fitted = positions()
    errors.append(preview_error(amount, 1))
    area = inside_area(fitted, triangles, bump)
    depth, gap = depth_and_gap(fitted, bump)
    strain = 0.0
    for triangle in triangles:
        a, b, c = fitted[list(triangle)]
        assert np.cross(b - a, c - a)[2] > 0, f"{label}: inverted or collapsed face"
        for i, j in zip(triangle, triangle[1:] + triangle[:1]):
            ratio = np.linalg.norm(fitted[i] - fitted[j]) / np.linalg.norm(panel[i] - panel[j])
            strain = max(strain, abs(ratio - 1) * 100)
    assert bpy.ops.efit.remove() == {"FINISHED"}, label
    assert np.array_equal(coordinates(cloth), original), f"{label}: Remove Fit did not restore input"
    return area, depth, gap, max(errors), strain


def main():
    metrics = []

    def metric(name, value, unit, limit=None):
        metrics.append({"name": name, "value": float(value), "unit": unit, "limit": limit})

    cases = 0
    for bump in (False, True):
        body, cloth, panel, triangles = fixture(bump)
        for amount in ((0.0,) if bump else (0.67, 1.0)):
            fixture_name = "bump" if bump else f"panel_{round(amount * 100)}"
            for solver in ("CLASSIC", "CONSTRAINED"):
                area, depth, gap, error, strain = run_case(body, cloth, panel, triangles, solver, amount)
                name = f"{fixture_name}_{solver.lower()}"
                baseline = solver == "CLASSIC" and amount != 1.0
                metric(f"{name}_inside_area", area, "mm²", None if baseline else 0.0)
                metric(f"{name}_max_depth", depth, "mm", None if baseline else 0.0)
                metric(f"{name}_minimum_gap", gap, "mm")
                if solver == "CONSTRAINED":
                    metric(f"{name}_gap_shortfall", max(0, 1 - gap), "mm", 0.0)
                metric(f"{name}_max_position_error", error, "mm", POSITION_TOLERANCE)
                metric(f"{name}_max_edge_distortion", strain, "%", 0.01)
                if baseline:
                    metric(f"{name}_area_error", abs(area - (4 if bump else 1600)), "mm²", 0.01)
                    metric(f"{name}_depth_error", abs(depth - (1 / sqrt(2) if bump else 0.61)), "mm", POSITION_TOLERANCE)
                else:
                    metric(f"{name}_gap_error", abs(gap - (5 if amount == 1.0 else 1)), "mm", POSITION_TOLERANCE)
                cases += 1

    scope = (
        f"Blender {bpy.app.version_string}; Classic vs Constrained, 1 mm world minimum, 5 mm offset, no smoothing or falloff. "
        "Two 40 mm squares at -12 and +5 mm, Fit Amount 67% and 100%; transformed 60 mm right triangle at 0% over a "
        "12 mm square pyramid, apex 1 mm above the triangle. Applied inside area by polygon clipping; Euclidean depth "
        "and gap for these solids only. Position error includes live edits to 2 mm and Fit Amount. Cancel and Remove restore inputs."
    )
    print("@@ECF_CLEARANCE@@ " + json.dumps({"scope": scope, "metrics": metrics, "cases": cases}, allow_nan=False), flush=True)
    failures = [f"{m['name']} {m['value']:.6g} > {m['limit']} {m['unit']}" for m in metrics if m["limit"] is not None and m["value"] > m["limit"]]
    if failures:
        raise AssertionError("Clearance: " + "; ".join(failures))


if __name__ == "__main__":
    main()
