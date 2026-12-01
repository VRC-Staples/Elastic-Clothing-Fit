"""Prepare a fit while owning all temporary Blender geometry."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

import numpy as np
import mathutils
from mathutils.kdtree import KDTree
from mathutils.bvhtree import BVHTree

import bmesh
import bpy

from . import state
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
        fitted, preserved, has_preserve, preserve_name = _efit_classify_vertices(
            cloth, p, has_preserve, preserve_name)

        with ExitStack() as hull_resources:
            target = body
            if p.use_proxy_hull:
                try:
                    target = hull_resources.enter_context(
                        _temporary_fit_mesh(context, body, "HullProxy"))
                except _DuplicateUnavailable:
                    warnings.append("Could not create hull proxy, fitting against body directly.")
                else:
                    _build_hull(target)
            proxy_pre, proxy_post = _efit_shrinkwrap_proxy(
                context, proxy, target, originals, fitted, preserved, has_preserve, p)

        prepared = _efit_transfer_displacements(
            cloth, proxy, proxy_pre, proxy_post, body, originals, fitted,
            preserved if has_preserve else (), p)

    return FitPreparation(
        prepared, preserve_name if has_preserve else "", actual_tris, subdiv_levels,
        tuple(warnings))


def _read_coordinates(mesh):
    buf = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", buf)
    return buf.reshape(-1, 3)


def _prepare_clothing_proxy(context, proxy, cloth_name, p):
    _lt = np.empty(len(proxy.data.polygons), dtype=np.int32)
    proxy.data.polygons.foreach_get("loop_total", _lt)
    current_tris  = int(np.sum(np.maximum(0, _lt - 2)))
    subdiv_levels = _calc_subdivisions(current_tris, p.proxy_triangles)

    if subdiv_levels > 0:
        mod_sub = proxy.modifiers.new("_temp_subdiv", 'SUBSURF')
        mod_sub.levels             = subdiv_levels
        mod_sub.render_levels      = subdiv_levels
        mod_sub.subdivision_type   = 'SIMPLE'

        _apply_proxy_modifier(context, proxy, mod_sub.name)

    _lt2 = np.empty(len(proxy.data.polygons), dtype=np.int32)
    proxy.data.polygons.foreach_get("loop_total", _lt2)
    actual_tris = int(np.sum(np.maximum(0, _lt2 - 2)))

    # Repair any invalid geometry from the source mesh before downstream
    # stages depend on stable topology.  validate() is a no-op on clean
    # meshes; on broken imports it fixes winding, duplicate vertices, and
    # other defects that can cause Blender's native BVH builder to crash.
    if proxy.data.validate(verbose=False):
        proxy.data.update()
        print(f"[ECF] proxy geometry corrected by validate() on {cloth_name!r} -- "
              "source mesh may have invalid geometry")

    return actual_tris, subdiv_levels


def _build_hull(hull):
    """Fill body concavities so shrinkwrap cannot pull clothing into them."""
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
                context='FACES',
            )

        bm.to_mesh(hull.data)
    finally:
        bm.free()
    hull.data.update()


def _efit_classify_vertices(cloth, p, has_preserve, preserve_name):
    """Classify each clothing vertex as fitted or preserved.

    Returns (fitted_indices, preserved_indices, has_preserve, preserve_name).
    In EXCLUSIVE mode, has_preserve and preserve_name are forced to False/""
    because the frozen vertices do not participate in the preserve-follow step.
    """
    preserved_indices = []
    fitted_indices    = []

    if p.fit_mode == 'EXCLUSIVE':
        # In EVGF mode only the union of the listed exclusive groups is fitted.
        # Everything else is frozen in place; no follow step is needed.
        # Iterate v.groups to avoid try/except-as-flow-control overhead.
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
        fitted_indices    = list(fitted_set)
        preserved_indices = [v.index for v in cloth.data.vertices
                             if v.index not in fitted_set]
        has_preserve  = False
        preserve_name = ""
    elif has_preserve:
        preserve_vg_idx = cloth.vertex_groups[preserve_name].index
        # Single pass: populate preserved_set and collect all vertex indices
        # simultaneously, then derive fitted_indices with a list comprehension.
        # This replaces three separate cloth.data.vertices iterations with one.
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
    bpy.ops.object.select_all(action='DESELECT')
    proxy.select_set(True)
    context.view_layer.objects.active = proxy
    if 'FINISHED' not in bpy.ops.object.modifier_apply(modifier=modifier_name):
        raise RuntimeError(f"Could not apply temporary modifier '{modifier_name}'.")


def _efit_shrinkwrap_proxy(context, proxy, body, all_originals, fitted_indices,
                           preserved_indices, has_preserve, p):
    """Apply shrinkwrap to proxy and zero displacement near the preserve boundary.

    The boundary zeroing step prevents deformation from bleeding into preserved regions
    via BVH interpolation by nullifying proxy displacement for vertices topologically
    closer to a preserved clothing vertex than to a fitted one.

    Returns (proxy_pre, proxy_post).
    """
    pre = _read_coordinates(proxy.data)
    if not np.isfinite(pre).all():
        raise RuntimeError(
            "Proxy contains non-finite coordinates before shrinkwrap. "
            "The clothing mesh may have invalid geometry."
        )

    mod_sw              = proxy.modifiers.new(f"{EFIT_PREFIX}Shrinkwrap", 'SHRINKWRAP')
    mod_sw.target       = body
    mod_sw.wrap_method  = 'NEAREST_SURFACEPOINT'
    mod_sw.wrap_mode    = 'OUTSIDE_SURFACE'
    mod_sw.offset       = p.offset

    _apply_proxy_modifier(context, proxy, mod_sw.name)

    # Check vertex count before allocating or reading the post-shrinkwrap buffer.
    if len(proxy.data.vertices) != len(pre):
        raise RuntimeError(
            f"Proxy vertex count changed after shrinkwrap "
            f"({len(pre)} -> {len(proxy.data.vertices)}). "
            "The clothing mesh may have invalid geometry."
        )
    post = _read_coordinates(proxy.data)
    if not np.isfinite(post).all():
        raise RuntimeError(
            "Proxy contains non-finite coordinates after shrinkwrap. "
            "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve "
            "on the clothing, or use a newer Blender version."
        )

    proxy_pre = [mathutils.Vector(row) for row in pre]
    proxy_post = [mathutils.Vector(row) for row in post]

    # Zero out displacement for proxy vertices that are topologically closer
    # to a preserved clothing vertex than a fitted one, so deformation does
    # not bleed into the preserved region via BVH interpolation.
    if has_preserve and preserved_indices:
        kd_preserve = KDTree(len(preserved_indices))
        for i, vi in enumerate(preserved_indices):
            kd_preserve.insert(all_originals[vi], i)
        kd_preserve.balance()

        kd_fitted = KDTree(len(fitted_indices))
        for i, vi in enumerate(fitted_indices):
            kd_fitted.insert(all_originals[vi], i)
        kd_fitted.balance()

        for pi in range(len(proxy_pre)):
            pos = proxy_pre[pi]
            _, _, d_pres = kd_preserve.find(pos)
            _, _, d_fit  = kd_fitted.find(pos)
            if d_pres < d_fit:
                proxy_post[pi] = proxy_pre[pi].copy()

    return proxy_pre, proxy_post


def _efit_transfer_displacements(cloth, proxy, proxy_pre, proxy_post, body,
                                 originals, fitted_indices, preserved_indices, p):
    """Transfer shrinkwrap displacement from the proxy to the clothing via BVH interpolation.

    The BVHTree is built from the proxy's PRE-shrinkwrap positions so each cloth vertex
    maps to the topologically adjacent proxy face rather than a geometrically coincident
    but topologically distant one (e.g. the opposite leg in a pants mesh).

    Also caches the nearest body-surface normal per fitted vertex (used by the live preview
    to apply offset changes without re-running shrinkwrap) and precomputes per-vertex weights
    for offset influence groups.
    """
    # Use plain Python indices at this BVH boundary for compatibility with Blender versions.
    proxy_faces = [tuple(int(v) for v in poly.vertices) for poly in proxy.data.polygons]

    # Preflight: verify all face indices are within the vertex array bounds.
    # Blender 4.0 can crash natively on an out-of-bounds index; raising here
    # converts that silent crash into a readable operator error.
    n_proxy_verts = len(proxy_pre)
    for face in proxy_faces:
        for idx in face:
            if idx < 0 or idx >= n_proxy_verts:
                raise RuntimeError(
                    f"Proxy BVH input invalid: face index {idx} is out of bounds "
                    f"for {n_proxy_verts} vertices. "
                    "The clothing mesh likely has corrupt geometry. "
                    "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve."
                )

    try:
        bvh = BVHTree.FromPolygons(proxy_pre, proxy_faces)
    except Exception as exc:
        raise RuntimeError(
            "Could not build the temporary surface map for fitting. "
            "The clothing mesh may have invalid geometry. "
            "Try Mesh > Clean Up > Merge by Distance and Degenerate Dissolve, "
            "or update to a newer Blender version."
        ) from exc

    proxy_polys = proxy.data.polygons

    # Compute per-fitted-vertex displacement via inverse-distance weighted
    # barycentric interpolation from the three nearest proxy face vertices.
    # Output is np.ndarray (N_fitted, 3) float64; row i corresponds to
    # fitted_indices[i] (positional indexing convention).
    N_fitted = len(fitted_indices)
    cloth_displacements = np.zeros((N_fitted, 3), dtype=np.float64)
    for pos_i, vi in enumerate(fitted_indices):
        _vi_co = mathutils.Vector(originals[vi])
        loc, normal, face_idx, dist = bvh.find_nearest(_vi_co)

        if face_idx is None:
            continue  # row already zeros

        face = proxy_polys[face_idx]
        fv   = list(face.vertices)

        # Weight each proxy face vertex's displacement by 1/distance.
        # 0.00001 floor avoids division-by-zero when positions coincide exactly.
        weights = [1.0 / max((_vi_co - proxy_pre[fi]).length, 0.00001) for fi in fv]
        w_sum   = sum(weights)

        avg_disp = mathutils.Vector((0.0, 0.0, 0.0))
        for fi, w in zip(fv, weights):
            avg_disp += (proxy_post[fi] - proxy_pre[fi]) * (w / w_sum)

        cloth_displacements[pos_i] = [avg_disp.x, avg_disp.y, avg_disp.z]

    # Cache the nearest body-surface normal per fitted vertex.  The preview
    # engine uses these to apply offset-slider changes live without re-running
    # the full shrinkwrap.
    body_key = (body.name, len(body.data.vertices), len(body.data.polygons))
    bvh_body = state._bvh_cache.get(body_key)
    if bvh_body is None:
        body_faces = [tuple(int(v) for v in poly.vertices) for poly in body.data.polygons]
        _bv_n   = len(body.data.vertices)
        _bv_buf = np.empty(_bv_n * 3, dtype=np.float64)
        body.data.vertices.foreach_get("co", _bv_buf)
        body_verts = [(_bv_buf[i*3], _bv_buf[i*3+1], _bv_buf[i*3+2]) for i in range(_bv_n)]
        try:
            bvh_body = BVHTree.FromPolygons(body_verts, body_faces)
        except Exception as exc:
            raise RuntimeError(
                "Could not build the surface map for the body mesh. "
                "The body mesh may have invalid geometry."
            ) from exc
        state._bvh_cache.clear()
        state._bvh_cache[body_key] = bvh_body

    cloth_body_normals = np.zeros((N_fitted, 3), dtype=np.float64)
    cloth_body_distances = np.zeros(N_fitted, dtype=np.float64)
    for pos_i, vi in enumerate(fitted_indices):
        _vi_co = mathutils.Vector(originals[vi])
        loc, normal, face_idx, dist = bvh_body.find_nearest(_vi_co)
        if normal is not None:
            n_normed = normal.normalized()
            cloth_body_normals[pos_i] = [n_normed.x, n_normed.y, n_normed.z]
        # else: row already zeros
        if dist is None:
            cloth_body_distances[pos_i] = 0.0
        elif loc is not None and normal is not None:
            # Detect inside/outside via ray cast along the nearest face normal.
            # A ray fired outward from an inside vertex hits the far body wall
            # (hit is not None); from an outside vertex the ray exits the mesh
            # without a hit (hit is None).  This is reliable for non-convex
            # meshes where the dot-product sign test fails: in concave regions
            # (inner thigh, crotch, armpits) the nearest face normal can point
            # inward relative to an outside query point, causing the dot test to
            # misidentify outside verts as inside and apply their full (large)
            # displacement unconditionally -- which explodes the mesh.
            n_unit = normal.normalized()
            hit, _, _, _ = bvh_body.ray_cast(_vi_co + n_unit * 0.0001, n_unit)
            cloth_body_distances[pos_i] = 0.0 if (hit is not None) else dist
        else:
            cloth_body_distances[pos_i] = dist

    # Precompute per-fitted-vertex weights for offset influence groups.
    # In EVGF mode the exclusive groups carry their own influence sliders;
    # in Full Mesh Fit mode the offset_groups list is used instead.

    # Build VG membership cache: {vg_idx: {vi: weight}} for all vertex groups.
    # Stores weights at build time so _compute_offset_group_weights can do a
    # single-pass dict comprehension with zero additional RNA reads (C2 fix).
    fitted_set_vg = set(fitted_indices)
    vg_membership = {}
    for v in cloth.data.vertices:
        if v.index not in fitted_set_vg:
            continue
        for g in v.groups:
            if g.weight > 0.0:
                vg_membership.setdefault(g.group, {})[v.index] = g.weight

    source_groups = p.exclusive_groups if p.fit_mode == 'EXCLUSIVE' else p.offset_groups
    offset_group_weights = state._compute_offset_group_weights(
        cloth, source_groups, fitted_indices, vg_membership=vg_membership)

    n_edges = len(cloth.data.edges)
    edge_buf = np.empty(n_edges * 2, dtype=np.int32)
    cloth.data.edges.foreach_get("vertices", edge_buf)
    cloth_edges = edge_buf.reshape(-1, 2)

    return PreparedFit(
        originals, cloth_displacements, fitted_indices, cloth_edges, cloth_body_normals,
        preserved_indices=preserved_indices, original_offset=p.offset,
        body_distances=cloth_body_distances, offset_group_weights=offset_group_weights,
        vg_membership=vg_membership)
