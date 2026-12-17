from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

import numpy as np
import mathutils
from mathutils.kdtree import KDTree
from mathutils.bvhtree import BVHTree

import bmesh
import bpy

from . import deps, state
from .deformation import PreparedFit
from .state import EFIT_PREFIX, _calc_subdivisions
from .properties import _resolve_vg_name


@dataclass(frozen=True)
class FitPreparation:
    prepared: PreparedFit
    preserve_name: str
    actual_tris: int
    subdiv_levels: int
    warnings: tuple[str, ...]


class _DuplicateUnavailable(RuntimeError):
    pass


@contextmanager
def _temporary_fit_mesh(context, source, suffix):
    with ExitStack() as resources:
        try:
            mesh = source.data.copy()
            resources.callback(bpy.data.meshes.remove, mesh)
            duplicate = source.copy()
            resources.callback(bpy.data.objects.remove, duplicate, do_unlink=True)
            duplicate.data = mesh
            duplicate.name = f"{EFIT_PREFIX}{suffix}"
            context.scene.collection.objects.link(duplicate)
        except RuntimeError as exc:
            raise _DuplicateUnavailable(f"Could not duplicate '{source.name}'. {exc}") from exc

        for modifier in list(duplicate.modifiers):
            duplicate.modifiers.remove(modifier)
        yield duplicate


def prepare_fit(context, cloth, body, p) -> FitPreparation:
    """Prepare a fit without changing the source meshes or publishing a preview."""
    originals = _read_coordinates(cloth.data)
    preserve_name = _resolve_vg_name(p.preserve_group)
    has_preserve = bool(preserve_name and cloth.vertex_groups.get(preserve_name))
    warnings = []
    if preserve_name and not has_preserve:
        warnings.append(f"Preserve group '{preserve_name}' not found, skipping.")

    with _temporary_fit_mesh(context, cloth, "Proxy") as proxy:
        actual_tris, subdiv_levels = _prepare_clothing_proxy(context, proxy, cloth.name, p)
        fitted, preserved, has_preserve, preserve_name = _efit_classify_vertices(cloth, p, has_preserve, preserve_name)

        with ExitStack() as hull_resources:
            target = body
            if p.use_proxy_hull:
                try:
                    target = hull_resources.enter_context(_temporary_fit_mesh(context, body, "HullProxy"))
                except _DuplicateUnavailable:
                    warnings.append("Could not create hull proxy, fitting against body directly.")
                else:
                    _build_hull(target)
            proxy_pre, proxy_post = _efit_shrinkwrap_proxy(context, proxy, target, p)

        prepared = _efit_transfer_displacements(cloth, proxy, proxy_pre, proxy_post, body, originals, fitted, preserved if has_preserve else (), p)

    return FitPreparation(prepared, preserve_name if has_preserve else "", actual_tris, subdiv_levels, tuple(warnings))


def _read_coordinates(mesh):
    buf = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", buf)
    return buf.reshape(-1, 3)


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

    _lt2 = np.empty(len(proxy.data.polygons), dtype=np.int32)
    proxy.data.polygons.foreach_get("loop_total", _lt2)
    actual_tris = int(np.sum(np.maximum(0, _lt2 - 2)))

    # Validate the proxy before building the surface map. Validation can remove
    # duplicate faces, but it does not merge coincident vertices.
    if proxy.data.validate(verbose=False):
        proxy.data.update()
        print(f"[ECF] proxy geometry corrected by validate() on {cloth_name!r} -- source mesh may have invalid geometry")

    return actual_tris, subdiv_levels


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


def _efit_shrinkwrap_proxy(context, proxy, body, p):
    pre = _read_coordinates(proxy.data)
    if not np.isfinite(pre).all():
        raise RuntimeError("Proxy contains non-finite coordinates before shrinkwrap. The clothing mesh may have invalid geometry.")

    mod_sw = proxy.modifiers.new(f"{EFIT_PREFIX}Shrinkwrap", "SHRINKWRAP")
    mod_sw.target = body
    mod_sw.wrap_method = "NEAREST_SURFACEPOINT"
    mod_sw.wrap_mode = "OUTSIDE_SURFACE"
    mod_sw.offset = p.offset

    _apply_proxy_modifier(context, proxy, mod_sw.name)

    if len(proxy.data.vertices) != len(pre):
        raise RuntimeError(
            f"Proxy vertex count changed after shrinkwrap ({len(pre)} -> {len(proxy.data.vertices)}). The clothing mesh may have invalid geometry."
        )
    post = _read_coordinates(proxy.data)
    if not np.isfinite(post).all():
        raise RuntimeError(
            "Proxy contains non-finite coordinates after shrinkwrap. "
            "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve "
            "on the clothing, or use a newer Blender version."
        )

    return pre, post


def _pin_preserved_proxy_vertices(proxy_pre, proxy_post, originals, fitted_indices, preserved_indices):
    nearest = KDTree(len(fitted_indices) + len(preserved_indices))
    fitted = KDTree(len(fitted_indices))
    for vi in fitted_indices:
        nearest.insert(originals[vi], 0)
        fitted.insert(originals[vi], 0)
    for vi in preserved_indices:
        nearest.insert(originals[vi], 1)
    nearest.balance()
    fitted.balance()

    for i, position in enumerate(proxy_pre):
        _, is_preserved, distance = nearest.find(position)
        # The fitted point wins ties, including distances rounded by Blender.
        if is_preserved and distance < fitted.find(position)[2]:
            proxy_post[i] = position.copy()


def _build_body_bvh(cloth: bpy.types.Object, body: bpy.types.Object) -> tuple[BVHTree, float]:
    # Measure in clothing space so falloff thresholds and offsets use clothing units.
    try:
        body_to_clothing = np.linalg.solve(np.asarray(cloth.matrix_world, dtype=np.float64), np.asarray(body.matrix_world, dtype=np.float64))
    except np.linalg.LinAlgError as exc:
        raise ValueError("The clothing transform cannot be inverted. Set its scale to nonzero values before fitting.") from exc
    linear = body_to_clothing[:3, :3]
    body_verts = _read_coordinates(body.data) @ linear.T + body_to_clothing[:3, 3]
    body_faces = [tuple(poly.vertices) for poly in body.data.polygons]
    try:
        bvh = BVHTree.FromPolygons(body_verts, body_faces)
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


def _proxy_displacements(proxy, pre, post, originals, fitted_indices, preserved_indices):
    # Simple subdivision normally appends points. Check rather than assume that layout.
    # A fitted point at distance zero cannot be closer to a preserved point, even at a seam.
    mesh = proxy.data
    if not fitted_indices or not mesh.polygons:
        return np.zeros((len(fitted_indices), 3), dtype=np.float64)

    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    if corners.min() < 0 or corners.max() >= len(pre):
        raise RuntimeError("Proxy face references a missing vertex. Check the clothing mesh for invalid geometry.")

    if np.array_equal(pre[: len(originals)], originals):
        # Loose vertices have no surface sample. Keep the nearest-face path for them.
        on_surface = np.zeros(len(pre), dtype=bool)
        on_surface[corners] = True
        rows = np.asarray(fitted_indices, dtype=np.intp)
        if on_surface[rows].all():
            movement = post[rows]
            movement -= originals[rows]
            return movement

    proxy_pre = [mathutils.Vector(row) for row in pre]
    if preserved_indices:
        _pin_preserved_proxy_vertices(proxy_pre, post, originals, fitted_indices, preserved_indices)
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

    movement = np.zeros((len(fitted_indices), 3), dtype=np.float64)
    for row, vi in enumerate(fitted_indices):
        position = mathutils.Vector(originals[vi])
        _, _, face_idx, _ = bvh.find_nearest(position)
        if face_idx is None:
            continue

        total = 0.0
        for corner in proxy_faces[face_idx]:
            distance = (position - proxy_pre[corner]).length
            if distance == 0.0:
                movement[row] = post[corner] - pre[corner]
                break
            weight = 1.0 / max(distance, 0.00001)
            movement[row] += (post[corner] - pre[corner]) * weight
            total += weight
        else:
            movement[row] /= total
    return movement


def _efit_transfer_displacements(cloth, proxy, proxy_pre, proxy_post, body, originals, fitted_indices, preserved_indices, p):
    cloth_displacements = _proxy_displacements(proxy, proxy_pre, proxy_post, originals, fitted_indices, preserved_indices)
    N_fitted = len(fitted_indices)
    bvh_body, normal_sign = _build_body_bvh(cloth, body)
    cloth_body_normals = np.zeros((N_fitted, 3), dtype=np.float64)
    cloth_body_distances = np.zeros(N_fitted, dtype=np.float64)
    post_wrap_distances = np.zeros(N_fitted, dtype=np.float64)
    for pos_i, vi in enumerate(fitted_indices):
        original = mathutils.Vector(originals[vi])
        cloth_body_distances[pos_i], normal = _measure_body_surface(bvh_body, original, normal_sign)
        if normal is not None:
            cloth_body_normals[pos_i] = normal
        unattenuated_wrap = mathutils.Vector(originals[vi] + cloth_displacements[pos_i])
        post_wrap_distances[pos_i], _ = _measure_body_surface(bvh_body, unattenuated_wrap, normal_sign)

    fitted_set_vg = set(fitted_indices)
    vg_membership = {}
    for v in cloth.data.vertices:
        if v.index not in fitted_set_vg:
            continue
        for g in v.groups:
            if g.weight > 0.0:
                vg_membership.setdefault(g.group, {})[v.index] = g.weight

    source_groups = p.exclusive_groups if p.fit_mode == "EXCLUSIVE" else p.offset_groups
    offset_group_weights = state._compute_offset_group_weights(cloth, source_groups, fitted_indices, vg_membership=vg_membership)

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
        offset_group_weights=offset_group_weights,
        vg_membership=vg_membership,
        post_wrap_distances=post_wrap_distances,
        follow_backend=deps.follow_backend,
    )
