"""Own staged Blender geometry and map corrections between local and posed space."""

from contextlib import ExitStack, contextmanager, nullcontext

import bpy
import numpy as np

from .clearance import Surface, triangles
from .state import EFIT_PREFIX


class DuplicateUnavailable(RuntimeError):
    """The source object or its mesh could not be copied into the scene."""


def stage_mesh(context, source, rollback, *, name=None, copy_data=True, collections=None):
    """Link a copy owned by rollback. Share data only for read-only evaluation."""
    try:
        mesh = source.data
        if copy_data:
            mesh = mesh.copy()
            rollback.callback(bpy.data.meshes.remove, mesh)
            keys = source.data.shape_keys
            if keys and (not mesh.shape_keys or mesh.shape_keys == keys):
                raise ValueError(f"Could not copy the shape keys on '{source.name}' independently.")
        duplicate = source.copy()
        rollback.callback(bpy.data.objects.remove, duplicate, do_unlink=True)
        if copy_data:
            duplicate.data = mesh
        if name is not None:
            duplicate.name = name
        if collections is None:
            context.scene.collection.objects.link(duplicate)
        else:
            for collection in collections:
                collection.objects.link(duplicate)
    except RuntimeError as exc:
        raise DuplicateUnavailable(f"Could not duplicate '{source.name}'. {exc}") from exc
    return duplicate


@contextmanager
def temporary_mesh(context, source, suffix, *, keep_modifiers=True, evaluated_in=None):
    """Copy a mesh, optionally baking its evaluated surface into another object's frame."""
    with ExitStack() as cleanup:
        name = f"{EFIT_PREFIX}{suffix}"
        if evaluated_in is None:
            staged = stage_mesh(context, source, cleanup, name=name)
            if not keep_modifiers:
                staged.modifiers.clear()
        else:
            evaluated = source.evaluated_get(context.evaluated_depsgraph_get())
            transform = evaluated_in.matrix_world.inverted() @ evaluated.matrix_world
            mesh = bpy.data.meshes.new_from_object(evaluated)
            cleanup.callback(bpy.data.meshes.remove, mesh)
            mesh.transform(transform)
            if transform.to_3x3().determinant() < 0:
                mesh.flip_normals()
            staged = stage_mesh(context, evaluated_in, cleanup, name=name, copy_data=False)
            staged.data = mesh
            staged.modifiers.clear()
        yield staged


def coordinate_buffer(rows, *, dtype=np.float32):
    """Read a flat Blender vertex or shape key buffer suitable for foreach_set."""
    co = np.empty(len(rows) * 3, dtype=dtype)
    rows.foreach_get("co", co)
    return co


def read_coordinates(mesh):
    return coordinate_buffer(mesh.vertices, dtype=np.float64).reshape(-1, 3)


def world_coordinates(obj, coords):
    matrix = np.asarray(obj.matrix_world, dtype=np.float64)
    world = coords @ matrix[:3, :3].T
    world += matrix[:3, 3]
    return world


def _world_vertices(obj):
    if not obj.data.polygons:
        raise ValueError(f"'{obj.name}' has no faces in this pose.")
    return world_coordinates(obj, read_coordinates(obj.data))


def world_geometry(obj):
    return _world_vertices(obj), triangles(obj.data)


def body_geometry(obj):
    world, faces = world_geometry(obj)
    if obj.matrix_world.to_3x3().determinant() < 0:
        faces = faces[:, ::-1]
    return world, faces


def body_surface(obj):
    return Surface(*body_geometry(obj))


def active_armatures(obj):
    return [m for m in obj.modifiers if m.type == "ARMATURE" and m.show_viewport and m.object is not None]


def local_correction(world_linear, start, target):
    """Convert a world displacement to posed clothing units."""
    return (target - start) @ np.asarray(world_linear.inverted()).T


@contextmanager
def _pose_mesh(context, cloth, suffix):
    # Previous smoothing may still be present until Preview is published.
    with temporary_mesh(context, cloth, suffix) as staged:
        for modifier in list(staged.modifiers):
            if modifier.type != "ARMATURE":
                staged.modifiers.remove(modifier)
        yield staged


def _set_points(mesh, points, key=None):
    if key is None:
        mesh.vertices.foreach_set("co", points.ravel())
    else:
        key.data.foreach_set("co", points.ravel())
        mesh.shape_keys.update_tag()
    mesh.update()


def _sample_pose(context, staged, originals, key=None):
    # Crazyspace can omit the undeformed part of a partially masked Armature.
    # With fixed weights, three probes measure the actual stack for every row.
    def evaluated():
        return read_coordinates(staged.evaluated_get(context.evaluated_depsgraph_get()).data)

    positions = evaluated()
    axes = np.empty((len(originals), 3, 3), dtype=np.float64)
    probe = originals.astype(np.float32)
    step = np.maximum(1.0, np.abs(positions).max(axis=1))
    for axis in range(3):
        probe[:, axis] += np.maximum(step, np.abs(originals[:, axis]))
        _set_points(staged.data, probe, key)
        axes[:, axis] = (evaluated() - positions) / (probe[:, axis] - originals[:, axis])[:, None]
        probe[:, axis] = originals[:, axis]
    return positions, axes


def _variable_weights(staged, rigs):
    return any(
        modifier.use_bone_envelopes or any(
            bone.use_deform and (bone.bbone_segments > 1 or bone.use_envelope_multiply) and bone.name in staged.vertex_groups
            for bone in modifier.object.data.bones
        )
        for modifier in rigs
    )


def set_corrective(context, staged, key, delta):
    """Write Basis + inverse-skinned delta, leaving other relative keys in the mix."""
    basis = coordinate_buffer(key.relative_key.data).reshape(-1, 3)
    rigs = active_armatures(staged)
    if any(modifier.vertex_group for modifier in rigs) and not _variable_weights(staged, rigs):
        # Probe only the new key on the duplicate. An unrelated singular
        # row with no requested movement needs no inverse.
        _, axes = _sample_pose(context, staged, basis, key)
        moved = delta.any(axis=1)
        try:
            delta[moved] = np.linalg.solve(axes[moved].transpose(0, 2, 1), delta[moved, :, None])[:, :, 0]
        except np.linalg.LinAlgError as exc:
            raise ValueError("The clothing rig collapses a direction needed for the corrective.") from exc
    elif rigs:
        staged.crazyspace_eval(context.evaluated_depsgraph_get(), context.scene)
        try:
            for row in np.flatnonzero(delta.any(axis=1)):
                delta[row] = staged.crazyspace_displacement_to_original(vertex_index=int(row), displacement=tuple(delta[row]))
        finally:
            staged.crazyspace_eval_clear()
    basis += delta
    _set_points(staged.data, basis, key)


class _WrapPose:
    """An affine map per vertex, in clothing units, for one fitting pose."""

    def __init__(self, context, staged, originals):
        # Spatially varying weights cannot be inverted by one matrix per row.
        if _variable_weights(staged, active_armatures(staged)):
            raise ValueError("Fit needs fixed bone weights. Disable bone envelopes and use one segment per deform bone.")

        self.originals = originals
        self.positions, axes = _sample_pose(context, staged, originals)
        try:
            self.inverse = np.linalg.inv(axes)
        except np.linalg.LinAlgError as exc:
            raise ValueError("The clothing rig collapses a direction. Check the bone scales and weights before fitting.") from exc
        if not np.isfinite(self.inverse).all():
            raise ValueError("The clothing rig produced invalid coordinates. Check the bone scales and weights before fitting.")

    def unpose(self, positions):
        # Invert displacements, not points: translations already contributed
        # to the fitting pose. An unchanged row keeps its original mesh bytes.
        delta = positions - self.positions
        movement = np.einsum("ni,nij->nj", delta, self.inverse)
        delta[:] = self.originals
        np.add(delta, movement, out=delta, where=movement != 0)
        return delta


@contextmanager
def wrap_proxy(context, cloth, originals):
    """Reuse the skinning scratch mesh as the unsubdivided, posed proxy."""
    if not active_armatures(cloth):
        with temporary_mesh(context, cloth, "Proxy", keep_modifiers=False) as proxy:
            yield proxy, None
        return
    with _pose_mesh(context, cloth, "Proxy") as proxy:
        pose = _WrapPose(context, proxy, originals)
        proxy.modifiers.clear()
        _set_points(proxy.data, pose.positions)
        yield proxy, pose


def solve_in_pose(context, cloth, candidate, solve, pose):
    """Repair the posed candidate, unpose once, and verify Blender's final mesh."""
    # Non-triangular faces can change tessellation when their vertices move.
    retessellate = len(cloth.data.loops) != 3 * len(cloth.data.polygons)
    scratch = _pose_mesh(context, cloth, "Pose") if pose is not None or retessellate else nullcontext()
    with scratch as staged:
        local = candidate.astype(np.float32, copy=False)
        if retessellate:
            _set_points(staged.data, local)
            faces = triangles(staged.data)
        else:
            faces = triangles(cloth.data)
        start = world_coordinates(cloth, local)
        target = solve(start, faces)
        if not np.array_equal(target, start):
            local += local_correction(cloth.matrix_world.to_3x3(), start, target)
        elif pose is None:
            return local, start, start, faces
        if pose is not None:
            local = pose.unpose(local).astype(np.float32)

        if staged is None:
            actual, final_faces = world_coordinates(cloth, local), faces
        else:
            _set_points(staged.data, local)
            actual, final_faces = world_geometry(staged.evaluated_get(context.evaluated_depsgraph_get()))
        if not np.allclose(actual, target, atol=1e-6, rtol=0):
            raise ValueError("The rig could not reproduce the correction. Check the clothing pose and scale.")
        return local, start, actual, final_faces


def validate_pose(cloth, graph, expected):
    """Return the current evaluated garment only if it still matches Preview."""
    obj = cloth.evaluated_get(graph)
    if len(obj.data.vertices) != len(expected) or any(m.type != "ARMATURE" for m in cloth.modifiers):
        raise ValueError("The garment modifiers changed. Cancel and fit again.")
    points, faces = world_geometry(obj)
    if not np.allclose(points, expected, atol=1e-7, rtol=0):
        raise ValueError("The clothing changed. Restore the fitting pose or cancel.")
    return points, faces
