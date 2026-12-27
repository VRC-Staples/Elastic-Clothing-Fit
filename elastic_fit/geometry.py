"""Own staged Blender geometry and map corrections between local and posed space."""

from contextlib import ExitStack, contextmanager, nullcontext

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import saved_fit
from .clearance import RepairRejected, Surface, check_deformation, taper_lift, triangles
from .deformation import body_to_clothing
from .fit_groups import group_indices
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
            # A corrective copy must not retain a user of the source mesh.
            saved_fit.discard(duplicate)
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
            transform = body_to_clothing(evaluated_in.matrix_world, evaluated.matrix_world, bake=True)
            mesh = bpy.data.meshes.new_from_object(evaluated)
            cleanup.callback(bpy.data.meshes.remove, mesh)
            mesh.transform(Matrix(transform))
            if np.linalg.slogdet(transform[:3, :3])[0] < 0:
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
    # Match Blender's native buffer for the bulk read, then widen once for
    # calculations. Asking RNA for doubles converts every component separately.
    return coordinate_buffer(mesh.vertices).astype(np.float64).reshape(-1, 3)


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

    def bake_smoothing(self, context, cloth, coordinates, smoothing, settings):
        # Corrective Smooth needs both the rest mesh and the armature result.
        # Bake the evaluated displacement before Preview, not a second time on Apply.
        with _pose_mesh(context, cloth, "Smooth") as staged:
            _set_points(staged.data, self.unpose(coordinates).astype(np.float32))
            smoothing.sync(staged, settings)
            visible = staged.evaluated_get(context.evaluated_depsgraph_get())
            target = read_coordinates(visible.data)
            for modifier in smoothing.resolve(staged).values():
                staged.modifiers.remove(modifier)
            local = self.unpose(target).astype(np.float32)
            _set_points(staged.data, local)
            actual = staged.evaluated_get(context.evaluated_depsgraph_get())
            expected = _world_vertices(actual)
            if not np.allclose(expected, world_coordinates(actual, target), atol=1e-6, rtol=0):
                raise ValueError("The rig cannot reproduce the smoothed Preview. Restore the fitting pose or reduce smoothing.")
        return local, expected

    def unpose(self, positions):
        # Invert displacements, not points: translations already contributed
        # to the fitting pose. An unchanged row keeps its original mesh bytes.
        delta = positions - self.positions
        movement = np.einsum("ni,nij->nj", delta, self.inverse)
        delta[:] = self.originals
        np.add(delta, movement, out=delta, where=movement != 0)
        return delta


def _gap_shift(lower, upper):
    """Smallest Y translation inside the sampled interval, or balance both deficits."""
    if lower > upper:
        return (lower + upper) * 0.5
    return min(max(0.0, lower), upper)


def _depth_shifts(proxy, body, gap):
    """Compare opposing surfaces at matching world X/Z, independent of mesh density."""
    garment, panels = world_geometry(proxy)
    target, faces = world_geometry(body)
    low, high = garment.min(axis=0), garment.max(axis=0)
    center = (low + high) * 0.5
    width, depth, height = high - low
    span = max(depth, np.max(np.abs(target[:, 1] - center[1]))) * 2
    failure = "No reliable front and back match. Set Start Position to Manual or Off."
    if min(width, depth, height) <= 0 or not np.isfinite(span):
        raise ValueError(failure)
    # Center both trees before Blender converts the points to single precision.
    fabric = BVHTree.FromPolygons((garment - center).tolist(), panels.tolist(), all_triangles=True)
    skin = BVHTree.FromPolygons((target - center).tolist(), faces.tolist(), all_triangles=True)

    def interval(tree, x, z):
        front = tree.ray_cast((x, -span, z), (0, 1, 0))[0]
        back = tree.ray_cast((x, span, z), (0, -1, 0))[0]
        if front is not None and back is not None and back.y - front.y > span * 1e-5:
            return (front.y + back.y) * 0.5, back.y - front.y
        return None

    heights = height * np.linspace(-0.3, 0.3, 7)

    def sections(columns, *, bilateral=False):
        shifts, depths = [], []
        lower, upper = -np.inf, np.inf
        for z in heights:
            samples, slack, thicknesses = [], [], []
            for x in columns:
                a, b = interval(fabric, x, z), interval(skin, x, z)
                if a and b and 0.5 * b[1] <= a[1] <= 2 * b[1]:
                    samples.append(b[0] - a[0])
                    thicknesses.append(b[1])
                    if gap is not None:
                        slack.append((a[1] - b[1]) * 0.5 - gap)
            if not bilateral:
                depths.extend(thicknesses)
            if len(samples) < 2:
                continue
            if bilateral:
                # A central opening is not evidence for moving a single side.
                if abs(samples[0] - samples[1]) > 0.2 * min(thicknesses):
                    continue
                depths.extend(thicknesses)
            shifts.append(float(np.median(samples)))
            if gap is not None:
                # Positive Y buys room at the back and costs as much at the
                # front. Give each supported height one vote per side.
                centers = np.asarray(samples)
                lower = max(lower, float(np.median(centers - slack)))
                upper = min(upper, float(np.median(centers + slack)))
        return shifts, depths, lower, upper

    shifts, depths, lower, upper = sections((-0.06 * width, 0, 0.06 * width))
    bilateral = len(shifts) < 3
    if bilateral:
        shifts, depths, lower, upper = sections((-0.25 * width, 0.25 * width), bilateral=True)
    if len(shifts) < 3:
        raise ValueError(failure)
    shift, thickness = float(np.median(shifts)), np.median(depths)
    # Reject gross misplacement or inconsistent cross sections, not just missed rays.
    if abs(shift) > 0.5 * thickness or np.median(np.abs(np.asarray(shifts) - shift)) > 0.2 * thickness:
        raise ValueError(failure)
    alternate = None
    if gap is not None:
        balanced = _gap_shift(lower, upper)
        if abs(balanced) <= 0.5 * thickness and abs(balanced - shift) > span * 1e-5:
            alternate = balanced
    return shift, alternate, bilateral


def _room_area(p):
    cloth = p.clothing_obj
    protected = []
    if p.preserve_group and cloth.vertex_groups.get(p.preserve_group) is not None:
        protected.append(p.preserve_group)
    if p.fit_solver == "CLASSIC":
        protected.extend(row.group_name for row in p.detail_groups)
    elif p.rigid_group:
        protected.append(p.rigid_group)
    if p.ring_group or (protected and p.expand_area == "ALL"):
        raise ValueError("Add Room would resize a protected group. Set Add Room to zero.")
    if p.expand_area == "ALL":
        return None

    vertices = cloth.data.vertices
    if p.expand_area == "GROUP":
        if not p.expand_group:
            raise ValueError("Choose a clothing group for Add Room.")
        area = np.zeros(len(vertices), dtype=bool)
        area[group_indices(cloth, p.expand_group)] = True
    else:
        area = np.fromiter((v.select and not v.hide for v in vertices), dtype=bool, count=len(vertices))
        if not area.any() or area.all():
            raise ValueError("Select only the fabric that needs more room in Edit Mode.")
    # Keep both copies of a declared seam fixed. Do not infer stitches or
    # attachments from nearby points on a fold or a separate layer.
    if p.fit_solver == "CONSTRAINED" and p.seam_group:
        protected.append(p.seam_group)
    for name in protected:
        area[group_indices(cloth, name)] = False
    if not area.any():
        raise ValueError("Choose fabric outside protected groups for Add Room.")
    return area


def _local_room(mesh, positions, linear, xy, area):
    # Compare with the translated garment, relative to its object origin.
    world = positions @ np.asarray(linear).T
    faces = triangles(mesh)
    patch = faces[area[faces].any(axis=1)]
    delta = np.zeros_like(world)
    delta[area, :2] = xy[area]
    # Leave headroom for Blender's float32 mesh when checking the 20% cap.
    delta = taper_lift(world, patch, delta, 0.199)
    positions += delta[:, :2] @ np.asarray(linear.inverted())[:, :2].T
    _set_points(mesh, positions)
    positions = read_coordinates(mesh)
    actual = positions @ np.asarray(linear).T
    if not np.any((actual != world).any(axis=1)[patch]):
        raise ValueError("Select a larger area of fabric for Add Room.")
    try:
        check_deformation(world[patch], actual[patch], 0.2)
    except RepairRejected as exc:
        raise ValueError("Add Room would fold or stretch the fabric too far. Reduce the amount or widen the area.") from exc
    if FabricSurface(actual, triangles(mesh)).new_overlaps(FabricSurface(world, faces)):
        raise ValueError("Add Room crossed another part of the garment. Reduce the amount or change the area.")
    return positions


def align_proxy(context, proxy, body, settings, shift):
    if settings.start_alignment == "OFF":
        return None, None, False
    if settings.fit_mode != "FULL":
        raise ValueError("Start Position moves the whole garment. Turn it off for Groups to Fit.")
    from .placement import SLEEVE_MODES, place

    if settings.start_alignment in SLEEVE_MODES:
        if settings.fit_solver != "CLASSIC":
            raise ValueError("Choose Classic in Advanced Settings to place long sleeves.")
        world, faces = world_geometry(proxy)
        target = body.evaluated_get(context.evaluated_depsgraph_get())
        placed = place(world, faces, *world_geometry(target), one_piece=settings.start_alignment == "BODYSUIT", reach=settings.sleeve_reach)
        positions = read_coordinates(proxy.data) + local_correction(proxy.matrix_world.to_3x3(), world, placed)
        _set_points(proxy.data, positions)
        return (positions, 0.0, 0.0, 0.0, None, ""), None, False
    alternate = None
    guard_layers = shift is not None and settings.fit_solver == "CONSTRAINED"
    height = 0.0
    if settings.start_alignment == "MANUAL":
        shift = settings.alignment_y
        height = settings.alignment_z
    elif shift is None:
        gap = settings.minimum_clearance if settings.fit_solver == "CONSTRAINED" else None
        shift, alternate, guard_layers = _depth_shifts(proxy, body.evaluated_get(context.evaluated_depsgraph_get()), gap)
    expansion = settings.expand_xy if settings.start_alignment == "MANUAL" else 0.0
    linear = proxy.matrix_world.to_3x3()
    positions = read_coordinates(proxy.data)
    area_name = ""
    direction = settings.expand_direction if expansion else None
    if shift or height:
        positions += local_correction(linear, np.zeros(3), np.array([0, shift, height]))
    if expansion:
        area = _room_area(settings)
        # One world-space center for every panel, seam copy and lining.
        # Object translation cancels when subtracting the center.
        xy = positions @ np.asarray(linear)[:2].T
        xy -= (xy.min(axis=0) + xy.max(axis=0)) * 0.5
        # Direction and area limit the extra room, not the translation.
        if direction == "WIDTH":
            xy[:, 1] = 0
        elif direction == "DEPTH":
            xy[:, 0] = 0
        xy *= expansion / 100
        if area is not None:
            area_name = settings.expand_group if settings.expand_area == "GROUP" else "Edit Mode Selection"
            if shift or height:
                _set_points(proxy.data, positions)
                positions = read_coordinates(proxy.data)
            positions = _local_room(proxy.data, positions, linear, xy, area)
        else:
            positions += xy @ np.asarray(linear.inverted())[:, :2].T
            _set_points(proxy.data, positions)
    elif shift or height:
        _set_points(proxy.data, positions)
    return (positions, shift, height, expansion, direction, area_name), alternate, guard_layers


class FabricSurface:
    """Indexed triangles in the same frame before and after a correction."""

    def __init__(self, points, faces, *, vertices=None):
        self.points = points
        self.faces = faces
        if vertices is None:
            vertices = points.tolist()
        self.tree = BVHTree.FromPolygons(vertices, faces.tolist(), all_triangles=True)

    def new_overlaps(self, before):
        """Check moved or retessellated triangles against the actual trial mesh."""
        moved = np.any(self.points != before.points, axis=1)
        changed = np.any(self.faces != before.faces, axis=1)
        affected = np.flatnonzero(changed | moved[self.faces].any(axis=1))
        if not len(affected):
            return set()
        added = _patch_overlaps(self.points, self.faces, self.tree, affected)
        if added:
            # Only pairs present after the move can be new. The original
            # surface often needs just a few faces queried, not the full patch.
            # Reusing an index after a diagonal change does not establish
            # that the same two triangles already overlapped.
            suspects = sorted({i for i, j in added if not changed[i] and not changed[j]})
            if suspects:
                old = _patch_overlaps(before.points, before.faces, before.tree, np.asarray(suspects))
                added.difference_update((i, j) for i, j in old if not changed[j])
        return added


class ClippingScreen(FabricSurface):
    """One evaluated candidate. Body and layer checks share its exact surface."""

    def __init__(self, points, faces, surface, *, patch=None):
        vertices = points.tolist()
        super().__init__(points, faces, vertices=vertices)
        self.hits = self.tree.overlap(surface)
        self.crossed = {i for i, _ in self.hits}
        if patch is None:
            self.lift = None
            peak = total = 0.0
            for _, distance, _, _ in _embedded(vertices, surface):
                peak = max(peak, distance)
                total += distance
        else:
            self.lift, peak, total = patch.measure(points, vertices, surface)
        self.score = (len(self.crossed), peak, total)


def _embedded(points, surface):
    # A fully embedded patch can have no crossings.
    for i, point in enumerate(points):
        position = Vector(point)
        location, normal, _, distance = surface.find_nearest(position)
        if location is not None and (position - location).dot(normal) < 0:
            yield i, distance, location, normal


class CorrectionPatch:
    """Reuse point queries between trials of one correction, never across slider edits."""

    def __init__(self, rows, gap):
        self.rows = rows
        self.gap = gap
        self._points = None
        self._depth = np.zeros(len(rows))

    def measure(self, points, vertices, surface):
        selected = points[self.rows]
        if self._points is None:
            lift = np.zeros_like(points)
            changed = None
            rows = self.rows
        else:
            # Compare actual posed positions, not proposed motion. Even a rejected
            # trial can supply exact point queries, but never a new motion baseline.
            changed = np.flatnonzero(np.any(selected != self._points, axis=1))
            if not len(changed):
                return self._result
            rows = self.rows[changed]
            lift = self._result[0].copy()
            lift[rows] = 0
            self._depth[changed] = 0

        gap = self.gap
        for i, distance, location, normal in _embedded((vertices[row] for row in rows), surface):
            self._depth[i if changed is None else changed[i]] = distance
            row = rows[i]
            # Scale the normal at its native precision before the world-space sum.
            lift[row] = np.asarray(location) - points[row] + np.asarray(normal) * gap
        self._points = selected
        # Preserve the original left-to-right order for close score comparisons.
        self._result = lift, self._depth.max(), self._depth.cumsum()[-1]
        return self._result


def _patch_overlaps(points, faces, tree, rows):
    # The patch may be small on a large garment. Give it local indices and
    # map hits back to the original face IDs before excluding adjacent faces.
    vertices, local = np.unique(faces[rows], return_inverse=True)
    patch = BVHTree.FromPolygons(points[vertices].tolist(), local.reshape(-1, 3).tolist(), all_triangles=True)
    pairs = patch.overlap(tree)
    if not pairs:
        return set()
    left, right = np.asarray(pairs, dtype=np.int32).T
    left = rows[left]
    adjacent = (faces[left, :, None] == faces[right, None, :]).any(axis=(1, 2))
    return set(zip(left[~adjacent].tolist(), right[~adjacent].tolist()))


@contextmanager
def correction_trials(context, cloth, faces, pose):
    """Reuse one scratch mesh within a correction, never between Preview edits."""
    direct = pose is None and len(cloth.data.loops) == 3 * len(cloth.data.polygons)
    staged = None

    def evaluate(local, delta=None):
        nonlocal staged
        # Already converted Preview rows need tessellation/pose readback only.
        trial = local
        if delta is not None:
            rows = np.flatnonzero(np.any(delta != 0, axis=1))
            movement = delta[rows] @ np.asarray(cloth.matrix_world.to_3x3().inverted()).T
            if pose is not None:
                movement = np.einsum("ni,nij->nj", movement, pose.inverse[rows])
            trial = local.copy()
            trial[rows] += movement
        if direct:
            return trial, world_coordinates(cloth, trial), faces
        if pose is None:
            # Only the diagonals can change. Tessellate the same float32 local
            # positions as solve_in_pose without evaluating a second object.
            if staged is None:
                staged = cloth.data.copy()
                cleanup.callback(bpy.data.meshes.remove, staged)
            _set_points(staged, trial)
            return trial, world_coordinates(cloth, trial), triangles(staged)
        if staged is None:
            staged = cleanup.enter_context(_pose_mesh(context, cloth, "Correction"))
        # Overwrite every row: a rejected trial must not seed the next one.
        _set_points(staged.data, trial)
        points, final_faces = world_geometry(staged.evaluated_get(context.evaluated_depsgraph_get()))
        return trial, points, final_faces

    with ExitStack() as cleanup:
        yield evaluate


class AlignmentScreen:
    """Compare Classic candidates on the evaluated body, never its fitting hull."""

    def __init__(self, body):
        points, faces = body_geometry(body)
        self.origin = (points.min(axis=0) + points.max(axis=0)) * 0.5
        points -= self.origin
        self.surface = BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)

    def measure(self, context, cloth, coordinates):
        # A shift can change the tessellation of a fitted quad or the posed
        # location of a skinned point. Measure what Blender will display.
        with _pose_mesh(context, cloth, "Placement") as staged:
            _set_points(staged.data, coordinates)
            points, faces = world_geometry(staged.evaluated_get(context.evaluated_depsgraph_get()))
        points -= self.origin
        return ClippingScreen(points, faces, self.surface).score


@contextmanager
def wrap_proxy(context, cloth, originals, *, placement=None):
    """Reuse the skinning scratch mesh as the unsubdivided, posed proxy."""
    if placement is not None or not active_armatures(cloth):
        with temporary_mesh(context, cloth, "Proxy", keep_modifiers=False) as proxy:
            if placement is None:
                yield proxy, None
            else:
                # The live garment already shows the edited pose. Sampling
                # its rig again against the rest mesh would double the move.
                previous, positions = placement
                _set_points(proxy.data, positions.astype(np.float32, copy=False))
                yield proxy, previous.pose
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
