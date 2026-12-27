from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np
import mathutils
from mathutils.kdtree import KDTree
from mathutils.bvhtree import BVHTree

import bmesh
import bpy

from . import deps, geometry
from .deformation import PreparedFit, body_to_clothing, require_mesh_range
from .state import EFIT_PREFIX, _calc_subdivisions
from .properties import _resolve_vg_name


@dataclass(frozen=True)
class FitPreparation:
    prepared: PreparedFit
    preserve_name: str
    actual_tris: int
    subdiv_levels: int
    warnings: tuple[str, ...]
    alternate_y: float | None
    guard_layers: bool


def prepare_fit(context, cloth, body, p, *, shift_y=None, placement=None) -> FitPreparation:
    """Prepare a fit without changing the source meshes or publishing a preview."""
    relative = body_to_clothing(cloth.matrix_world, body.matrix_world)
    linear = relative[:3, :3]
    originals = geometry.read_coordinates(cloth.data) if placement is None else placement[0].originals
    require_mesh_range(originals)
    preserve_name = _resolve_vg_name(p.preserve_group)
    has_preserve = bool(preserve_name and cloth.vertex_groups.get(preserve_name))
    warnings = []
    if preserve_name and not has_preserve:
        warnings.append(f"Preserve group '{preserve_name}' not found, skipping.")

    with geometry.wrap_proxy(context, cloth, originals, placement=placement) as (proxy, pose):
        if placement is None:
            alignment, alternate_y, guard_layers = geometry.align_proxy(context, proxy, body, p, shift_y)
        else:
            previous, positions = placement
            alignment = (positions, previous.alignment_y, previous.alignment_z, previous.expand_xy, previous.expand_direction, previous.room_area)
            alternate_y, guard_layers = None, False
        actual_tris, subdiv_levels = _prepare_clothing_proxy(context, proxy, cloth.name, p)
        fitted, preserved, has_preserve, preserve_name = _efit_classify_vertices(cloth, p, has_preserve, preserve_name)

        # Shrinkwrap measures its offset in target units. Use a baked surface
        # in clothing space if the two objects do not use the same metric.
        rescale = not np.allclose(linear.T @ linear, np.eye(3), atol=1e-6, rtol=0)
        with ExitStack() as targets:
            target = body
            if p.use_proxy_hull or rescale:
                suffix = "HullProxy" if p.use_proxy_hull else "BodyProxy"
                try:
                    target = targets.enter_context(geometry.temporary_mesh(context, body, suffix, evaluated_in=proxy))
                except geometry.DuplicateUnavailable:
                    if rescale:
                        raise
                    warnings.append("Could not create hull proxy, fitting against body directly.")
                else:
                    if p.use_proxy_hull:
                        _build_hull(target)
            proxy_pre, proxy_post = _efit_shrinkwrap_proxy(context, proxy, target, p)
            evaluated = target.evaluated_get(context.evaluated_depsgraph_get())
            wrap_target = _WrapTarget(
                geometry.coordinate_buffer(evaluated.data.vertices),
                geometry.triangles(evaluated.data),
                mathutils.Matrix(relative) if target is body else None,
            )

        # Applying a modifier or unlinking the hull invalidates evaluated IDs.
        surface = body.evaluated_get(context.evaluated_depsgraph_get())
        prepared = _efit_transfer_displacements(
            cloth, proxy, proxy_pre, proxy_post, surface, originals, fitted, preserved if has_preserve else (), p, pose, alignment, wrap_target
        )

    return FitPreparation(prepared, preserve_name if has_preserve else "", actual_tris, subdiv_levels, tuple(warnings), alternate_y, guard_layers)


def _prepare_clothing_proxy(context, proxy, cloth_name, p):
    _lt = np.empty(len(proxy.data.polygons), dtype=np.int32)
    proxy.data.polygons.foreach_get("loop_total", _lt)
    current_tris = int(np.sum(np.maximum(0, _lt - 2)))
    subdiv_levels = _calc_subdivisions(current_tris, p.proxy_triangles)

    if subdiv_levels > 0:
        mod_sub = proxy.modifiers.new("_temp_subdiv", "SUBSURF")
        mod_sub.levels = subdiv_levels
        mod_sub.render_levels = subdiv_levels
        mod_sub.subdivision_type = "SIMPLE"
        mod_sub.use_limit_surface = False  # Keep the original samples at their exact coordinates.

        _apply_proxy_modifier(context, proxy, mod_sub.name)

    # Validate the proxy before building the surface map. Validation can remove
    # duplicate faces, but it does not merge coincident vertices.
    if proxy.data.validate(verbose=False):
        proxy.data.update()
        print(f"[ECF] proxy geometry corrected by validate() on {cloth_name!r} -- source mesh may have invalid geometry")

    return len(proxy.data.loops) - 2 * len(proxy.data.polygons), subdiv_levels


def _build_hull(hull):
    bm = bmesh.new()
    try:
        bm.from_mesh(hull.data)
        result = bmesh.ops.convex_hull(bm, input=bm.verts)

        interior = set(result.get("geom_interior", []))
        unused = set(result.get("geom_unused", []))
        to_delete = interior | unused
        if to_delete:
            bmesh.ops.delete(
                bm,
                geom=[g for g in to_delete if isinstance(g, bmesh.types.BMFace)],
                context="FACES",
            )

        bm.to_mesh(hull.data)
    finally:
        bm.free()
    hull.data.update()


def _efit_classify_vertices(cloth, p, has_preserve, preserve_name):
    preserved_indices = []
    fitted_indices = []

    if p.fit_mode == "EXCLUSIVE":
        target_vg_indices = {
            cloth.vertex_groups[name].index
            for eg in p.exclusive_groups
            for name in (_resolve_vg_name(eg.group_name),)
            if name and cloth.vertex_groups.get(name)
        }
        fitted_set = set()
        for v in cloth.data.vertices:
            for g in v.groups:
                if g.group in target_vg_indices and g.weight > 0.0:
                    fitted_set.add(v.index)
                    break
        fitted_indices = list(fitted_set)
        preserved_indices = [v.index for v in cloth.data.vertices if v.index not in fitted_set]
        has_preserve = False
        preserve_name = ""
    elif has_preserve:
        preserve_vg_idx = cloth.vertex_groups[preserve_name].index
        preserved_set = set()
        all_vi = []
        for v in cloth.data.vertices:
            all_vi.append(v.index)
            for g in v.groups:
                if g.group == preserve_vg_idx and g.weight > 0.0:
                    preserved_set.add(v.index)
                    break
        preserved_indices = list(preserved_set)
        fitted_indices = [vi for vi in all_vi if vi not in preserved_set]
    else:
        fitted_indices = list(range(len(cloth.data.vertices)))

    return fitted_indices, preserved_indices, has_preserve, preserve_name


def _apply_proxy_modifier(context, proxy, modifier_name):
    bpy.ops.object.select_all(action="DESELECT")
    proxy.select_set(True)
    context.view_layer.objects.active = proxy
    if "FINISHED" not in bpy.ops.object.modifier_apply(modifier=modifier_name):
        raise RuntimeError(f"Could not apply temporary modifier '{modifier_name}'.")


def _shrinkwrap_modifier(proxy, body, offset):
    mod_sw = proxy.modifiers.new(f"{EFIT_PREFIX}Shrinkwrap", "SHRINKWRAP")
    mod_sw.target = body
    mod_sw.wrap_method = "NEAREST_SURFACEPOINT"
    mod_sw.wrap_mode = "OUTSIDE_SURFACE"
    mod_sw.offset = offset
    return mod_sw


def _wrapped_points(mesh, count):
    if len(mesh.vertices) != count:
        raise RuntimeError(
            f"Proxy vertex count changed after shrinkwrap ({count} -> {len(mesh.vertices)}). The clothing mesh may have invalid geometry."
        )
    post = geometry.read_coordinates(mesh)
    if not np.isfinite(post).all():
        raise RuntimeError(
            "Proxy contains non-finite coordinates after shrinkwrap. "
            "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve "
            "on the clothing, or use a newer Blender version."
        )

    return post


def _efit_shrinkwrap_proxy(context, proxy, body, p):
    pre = geometry.read_coordinates(proxy.data)
    if not np.isfinite(pre).all():
        raise RuntimeError("Proxy contains non-finite coordinates before shrinkwrap. The clothing mesh may have invalid geometry.")
    modifier = _shrinkwrap_modifier(proxy, body, p.offset)
    _apply_proxy_modifier(context, proxy, modifier.name)
    return pre, _wrapped_points(proxy.data, len(pre))


def _scratch_object(context, cleanup, name, coords, faces=None):
    mesh = bpy.data.meshes.new(name)
    cleanup.callback(bpy.data.meshes.remove, mesh)
    mesh.vertices.add(coords.size // 3)
    mesh.vertices.foreach_set("co", coords.ravel())
    if faces is not None:
        mesh.loops.add(faces.size)
        mesh.polygons.add(len(faces))
        mesh.loops.foreach_set("vertex_index", faces.ravel())
        mesh.polygons.foreach_set("loop_start", np.arange(0, faces.size, 3, dtype=np.int32))
    mesh.update(calc_edges=faces is not None)
    obj = bpy.data.objects.new(name, mesh)
    cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
    context.scene.collection.objects.link(obj)
    return obj


@dataclass(frozen=True)
class _WrapTarget:
    """Detached fit-time triangles. Never borrow a changed body or retain scene IDs."""

    coords: np.ndarray
    faces: np.ndarray
    body_in_clothing: mathutils.Matrix | None

    def wrap(self, context, points, offset):
        # OUTSIDE_SURFACE follows the nearest-point direction at edges and
        # blends toward the normal near contact. A normal delta is not equivalent.
        with ExitStack() as cleanup:
            # Unparented objects lose shear when Blender decomposes a world
            # matrix. Replay only the relative isometry. Hulls and scaled
            # targets already have their vertices in clothing space.
            body = _scratch_object(context, cleanup, f"{EFIT_PREFIX}Target", self.coords, self.faces)
            if self.body_in_clothing is not None:
                body.matrix_world = self.body_in_clothing
            proxy = _scratch_object(context, cleanup, f"{EFIT_PREFIX}Samples", points)
            _shrinkwrap_modifier(proxy, body, offset)
            evaluated = proxy.evaluated_get(context.evaluated_depsgraph_get())
            return _wrapped_points(evaluated.data, len(points))


def _preserved_proxy_mask(proxy_pre, originals, fitted_indices, preserved_indices):
    nearest = KDTree(len(fitted_indices) + len(preserved_indices))
    fitted = KDTree(len(fitted_indices))
    for vi in fitted_indices:
        nearest.insert(originals[vi], 0)
        fitted.insert(originals[vi], 0)
    for vi in preserved_indices:
        nearest.insert(originals[vi], 1)
    nearest.balance()
    fitted.balance()

    pinned = np.zeros(len(proxy_pre), dtype=bool)
    for i, position in enumerate(proxy_pre):
        _, is_preserved, distance = nearest.find(position)
        # The fitted point wins ties, including distances rounded by Blender.
        if is_preserved and distance < fitted.find(position)[2]:
            pinned[i] = True
    return pinned


def _build_body_bvh(cloth: bpy.types.Object, body: bpy.types.Object) -> tuple[BVHTree, float]:
    # Measure in clothing space so falloff thresholds and offsets use clothing units.
    transform = body_to_clothing(cloth.matrix_world, body.matrix_world)
    linear = transform[:3, :3]
    body_verts = geometry.read_coordinates(body.data) @ linear.T
    body_verts += transform[:3, 3]
    require_mesh_range(body_verts)
    # A nonplanar polygon has more than one surface normal. Use Blender's
    # evaluated triangles, not a second tessellation and one polygon normal.
    body_faces = geometry.triangles(body.data)
    try:
        bvh = BVHTree.FromPolygons(body_verts, body_faces.tolist(), all_triangles=True)
    except Exception as exc:
        raise RuntimeError("Could not build the surface map for the body mesh. The body mesh may have invalid geometry.") from exc
    # A reflection reverses polygon normals but does not change which side is outside.
    normal_sign = -1.0 if np.linalg.det(linear) < 0.0 else 1.0
    return bvh, normal_sign


def _measure_body_surface(bvh: BVHTree, position: mathutils.Vector, normal_sign: float) -> tuple[float, mathutils.Vector | None]:
    loc, normal, _, distance = bvh.find_nearest(position)
    if distance is None:
        return 0.0, None
    if loc is None or normal is None:
        return distance, None
    outward = normal.normalized() * normal_sign
    if distance == 0.0:
        return 0.0, outward
    # Cast from the sample itself. The first hit can enter an opposite wall rather than exit the body.
    _, hit_normal, _, _ = bvh.ray_cast(position, outward)
    if hit_normal is not None and hit_normal.dot(outward) * normal_sign > 0.0:
        return 0.0, outward
    return distance, outward


@dataclass(frozen=True)
class _ProxySamples:
    """Gather only the proxy points that contribute to fitted rows."""

    indices: np.ndarray
    rows: np.ndarray | None = None
    weights: np.ndarray | None = None
    totals: np.ndarray | None = None

    def transfer(self, movement):
        if self.rows is None:
            return movement
        result = np.zeros((len(self.totals), 3))
        np.add.at(result, self.rows, movement * self.weights[:, None])
        result /= self.totals[:, None]
        return result

    def displacements(self, pre, post):
        return self.transfer(post[self.indices] - pre[self.indices])


def _proxy_samples(proxy, pre, originals, fitted_indices, preserved_indices):
    mesh = proxy.data
    count = len(fitted_indices)
    if not count or not mesh.polygons:
        empty = np.empty(0, dtype=np.intp)
        return _ProxySamples(empty, empty, np.empty(0), np.ones(count))

    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    if corners.min() < 0 or corners.max() >= len(pre):
        raise RuntimeError("Proxy face references a missing vertex. Check the clothing mesh for invalid geometry.")

    # Simple subdivision normally appends points. Keep exact seam samples
    # separate even when a loose row needs the nearest-face fallback.
    indices = np.asarray(fitted_indices, dtype=np.intp)
    if np.array_equal(pre[: len(originals)], originals):
        on_surface = np.zeros(len(pre), dtype=bool)
        on_surface[corners] = True
        direct = on_surface[indices]
        if direct.all():
            return _ProxySamples(indices)
    else:
        direct = np.zeros(count, dtype=bool)

    proxy_pre = [mathutils.Vector(row) for row in pre]
    pinned = _preserved_proxy_mask(proxy_pre, originals, fitted_indices, preserved_indices) if preserved_indices else None
    proxy_faces = [tuple(poly.vertices) for poly in mesh.polygons]
    try:
        bvh = BVHTree.FromPolygons(proxy_pre, proxy_faces)
    except Exception as exc:
        raise RuntimeError(
            "Could not build the temporary surface map for fitting. "
            "The clothing mesh may have invalid geometry. "
            "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve, "
            "or update to a newer Blender version."
        ) from exc

    rows = np.flatnonzero(direct).tolist()
    samples = indices[direct].tolist()
    weights = [1.0] * len(rows)
    totals = np.ones(count)
    for row in np.flatnonzero(~direct):
        position = mathutils.Vector(originals[indices[row]])
        _, _, face_idx, _ = bvh.find_nearest(position)
        if face_idx is None:
            continue
        contributions = []
        for corner in proxy_faces[face_idx]:
            distance = (position - proxy_pre[corner]).length
            if distance == 0.0:
                contributions = [(corner, 1.0)]
                break
            contributions.append((corner, 1.0 / max(distance, 0.00001)))
        # Pinned corners contribute zero motion but still carry their weight.
        totals[row] = sum(weight for _, weight in contributions)
        for corner, weight in contributions:
            if pinned is None or not pinned[corner]:
                rows.append(row)
                samples.append(corner)
                weights.append(weight)
    return _ProxySamples(np.asarray(samples, dtype=np.intp), np.asarray(rows, dtype=np.intp), np.asarray(weights), totals)


class _OffsetWrap:
    def __init__(self, target, samples, pre, bvh, sign):
        self.target = target
        self.samples = samples
        self.points = pre[samples.indices].astype(np.float32)
        self.bvh = bvh
        self.sign = sign

    def displacements(self, context, offset):
        if not len(self.points):
            return self.samples.transfer(np.empty((0, 3)))
        wrapped = self.target.wrap(context, self.points, offset)
        wrapped -= self.points
        return self.samples.transfer(wrapped)

    def distances(self, originals, movement):
        # Measure against the original body, even when the wrap used a hull.
        return np.fromiter(
            (_measure_body_surface(self.bvh, mathutils.Vector(point + delta), self.sign)[0] for point, delta in zip(originals, movement)),
            dtype=np.float64,
            count=len(originals),
        )


def _efit_transfer_displacements(cloth, proxy, proxy_pre, proxy_post, body, originals, fitted_indices, preserved_indices, p, pose, alignment, wrap_target):
    positions = alignment[0] if alignment is not None else originals if pose is None else pose.positions
    samples = _proxy_samples(proxy, proxy_pre, positions, fitted_indices, preserved_indices)
    cloth_displacements = samples.displacements(proxy_pre, proxy_post)
    N_fitted = len(fitted_indices)
    bvh_body, normal_sign = _build_body_bvh(cloth, body)
    cloth_body_normals = np.zeros((N_fitted, 3), dtype=np.float64)
    cloth_body_distances = np.zeros(N_fitted, dtype=np.float64)
    for pos_i, vi in enumerate(fitted_indices):
        original = mathutils.Vector(positions[vi])
        cloth_body_distances[pos_i], normal = _measure_body_surface(bvh_body, original, normal_sign)
        if normal is not None:
            cloth_body_normals[pos_i] = normal

    n_edges = len(cloth.data.edges)
    edge_buf = np.empty(n_edges * 2, dtype=np.int32)
    cloth.data.edges.foreach_get("vertices", edge_buf)
    cloth_edges = edge_buf.reshape(-1, 2)

    return PreparedFit(
        originals,
        cloth_displacements,
        fitted_indices,
        cloth_edges,
        cloth_body_normals,
        preserved_indices=preserved_indices,
        original_offset=p.offset,
        body_distances=cloth_body_distances,
        wrap=_OffsetWrap(wrap_target, samples, proxy_pre, bvh_body, normal_sign),
        follow_backend=deps.follow_backend,
        pose=pose,
        alignment=alignment,
    )
