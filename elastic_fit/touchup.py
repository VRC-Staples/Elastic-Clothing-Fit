"""One connected brush dab on the posed Preview, with Preview-local undo."""

from collections import defaultdict
from dataclasses import dataclass, field
from heapq import heappop, heappush
from math import dist
from numbers import Integral, Real

import bpy
import numpy as np
from bpy.props import EnumProperty, FloatProperty
from bpy_extras import view3d_utils

from . import geometry
from .clearance import RepairRejected, check_deformation, taper_lift


_MODES = (
    ('MOVE', 'Move', 'Drag a patch across the view. Increase the radius to move a whole cuff or shoulder'),
    ('OUT', 'Push Out', 'Move fabric along the body normal at the center of the brush'),
    ('IN', 'Push In', 'Move fabric against the body normal at the center of the brush'),
    ('RELAX', 'Relax', 'Smooth the fabric toward its neighbors'),
    ('RESTORE', 'Restore', 'Move fabric toward its shape before the first touch-up'),
    ('PIN', 'Pin', 'Protect this patch from touch-ups'),
    ('UNPIN', 'Unpin', 'Allow touch-ups on this patch'),
    ('UNDO', 'Undo Last', 'Undo the last correction, brush edit or pin change'),
    ('RESET', 'Reset All', 'Remove all corrections, brush edits and pins from this Preview'),
)
_MODE_NAMES = tuple(item[0] for item in _MODES)
_MAX_DISTANCE = float(np.finfo(np.float32).max)


@dataclass
class _Touchup:
    base: np.ndarray
    pinned: np.ndarray
    # Only changed rows. A pin dab changes every affected row from the same bit.
    history: list[tuple[np.ndarray, bool | tuple[np.ndarray, np.ndarray]]] = field(default_factory=list)
    original: np.ndarray | None = None
    corrections: set[int] = field(default_factory=set)
    stamp: tuple | None = None


def _patch(world, faces, vertex, radius):
    """Use the sphere only to cull faces. Measure reach along the fabric."""
    offset = world - world[vertex]
    inside = np.einsum('ij,ij->i', offset, offset) < radius * radius
    nearby = faces[inside[faces].any(axis=1)]
    neighbors = defaultdict(set)
    for a, b, c in nearby.tolist():
        neighbors[a].update((b, c))
        neighbors[b].update((c, a))
        neighbors[c].update((a, b))
    if vertex not in neighbors:
        raise ValueError('Choose a clothing vertex on a face.')

    distance = {vertex: 0.0}
    queue = [(0.0, vertex)]
    while queue:
        length, i = heappop(queue)
        if length > distance[i]:
            continue
        for j in neighbors[i]:
            if not inside[j]:
                continue
            step = length + dist(world[i], world[j])
            if step < distance.get(j, radius):
                distance[j] = step
                heappush(queue, (step, j))
    return distance, neighbors, nearby


def _outward(strategy, center):
    # require_touchup already checked the evaluated body against this tree.
    # Query the new brush center, not the previous dab's contact.
    _, normal, _, _ = strategy.surface.find_nearest(center - strategy.origin)
    if normal is None or not normal.length_squared:
        raise ValueError('Cannot find the body surface. Check the body faces and normals.')
    return np.asarray(normal)


def _move(strategy, mode, vertex, radius, strength, state, world, patch, translation, *, placing=False):
    distance, neighbors, nearby = patch
    rows = np.fromiter((i for i in distance if not state.pinned[i]), dtype=np.intp)
    if not len(rows):
        raise ValueError('This patch is pinned. Unpin it before moving it.')
    t = np.fromiter((distance[i] for i in rows), dtype=np.float64, count=len(rows)) / radius
    if placing:
        # Translate the center together instead of pinching a cuff at the click.
        t = np.maximum(0, (t - 0.4) / 0.6)
    fade = ((1 - t) ** 2 * (1 + 2 * t))[:, None]
    if mode == 'MOVE':
        motion = fade * translation
    elif mode in ('OUT', 'IN'):
        normal = _outward(strategy, world[vertex])
        motion = fade * (strength if mode == 'OUT' else -strength) * normal
    else:
        if mode == 'RELAX':
            mean = np.array([world[list(neighbors[i])].mean(axis=0) for i in rows])
            motion = (mean - world[rows]) * 0.5
        else:
            motion = state.base[rows] - world[rows]
        length = np.linalg.norm(motion, axis=1, keepdims=True)
        motion *= fade * (strength / np.maximum(strength, length))

    # Include the stationary border in the same fold and stretch checks as Add Room.
    moved = np.zeros(len(world), dtype=bool)
    moved[rows] = True
    incident = nearby[moved[nearby].any(axis=1)]
    vertices, local = np.unique(incident, return_inverse=True)
    local = local.reshape(-1, 3)
    points = world[vertices]
    indices = np.searchsorted(vertices, rows)
    delta = np.zeros_like(points)
    delta[indices] = motion
    delta = taper_lift(points, local, delta, 0.199)
    final = points.copy()
    final[indices] += delta[indices]
    try:
        check_deformation(points[local], final[local], 0.2)
    except RepairRejected as exc:
        raise ValueError('This touch-up would fold or stretch the fabric. Reduce Strength or increase Radius.') from exc
    changed = (final != points).any(axis=1)
    return vertices[changed], final[changed]


def _revert(context, cloth, preview, world, mode):
    from . import fit_session, inspection

    state = preview.touchup
    if state is None:
        raise ValueError('There are no touch-ups to undo or reset.')
    if mode == 'RESET':
        moved = (world != state.base).any(axis=1)
        if moved.any() or state.corrections:
            fit_session.commit_touchup(context, cloth, preview, state.base, restore=state.original)
        else:
            inspection.hide()
        preview.touchup = None
        return np.count_nonzero(moved | state.pinned)

    rows, previous = state.history[-1]
    if isinstance(previous, bool):
        inspection.hide()
        state.pinned[rows] = previous
    else:
        world[rows], saved = previous
        local = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
        local[rows] = saved
        fit_session.commit_touchup(context, cloth, preview, world, restore=local)
    state.corrections.discard(len(state.history))
    state.history.pop()
    if not state.history:
        preview.touchup = None
    return len(rows)


def _dab(context, cloth, preview, world, faces, mode, vertex, radius, strength, translation):
    from . import fit_session, inspection

    pin = mode in ('PIN', 'UNPIN')
    if not isinstance(vertex, Integral) or isinstance(vertex, bool) or not 0 <= vertex < len(world):
        raise ValueError('Choose a valid clothing vertex.')
    for value in (radius,) if pin else (radius, strength):
        if not isinstance(value, Real) or isinstance(value, bool) or not 0 < value <= _MAX_DISTANCE:
            raise ValueError('Use positive, finite distances in meters.')
    scale = context.scene.unit_settings.scale_length
    radius = float(radius) / scale
    patch = _patch(world, faces, int(vertex), radius)
    state = preview.touchup or _Touchup(world, np.zeros(len(world), dtype=bool))
    if pin:
        distance, _, _ = patch
        previous = mode == 'UNPIN'
        rows = np.fromiter((i for i in distance if state.pinned[i] == previous), dtype=np.intp)
        if not len(rows):
            return 0
        inspection.hide()
        state.pinned[rows] = not previous
    else:
        rows, positions = _move(preview.strategy, mode, vertex, radius, float(strength) / scale, state, world, patch, translation, placing=preview.showing_start)
        if not len(rows):
            return 0
        previous = world[rows]
        if preview.showing_start:
            start = preview.prepared.positions if preview.moved_start is None else preview.moved_start
            placed = start.copy()
            placed[rows] += geometry.local_correction(cloth.matrix_world.to_3x3(), previous, positions)
            preview.place(context, cloth, placed, rows=rows)
            return len(rows)
        if world is state.base:
            world = world.copy()
        motion = np.zeros_like(world)
        motion[rows] = positions - previous
        world[rows] = positions
        local = fit_session.commit_touchup(context, cloth, preview, world, motion=motion)
        if state.original is None:
            state.original = local
        previous = previous, local[rows]
    state.history.append((rows, previous))
    preview.touchup = state
    return len(rows)


def edit(context, mode, vertex=None, radius=0.05, strength=0.003, delta=None):
    """Apply one dab at a zero-based clothing vertex. Both distances are meters."""
    from . import fit_session

    if mode not in _MODE_NAMES:
        raise ValueError('Choose a touch-up mode.')
    reverting = mode in ('UNDO', 'RESET') and not context.scene.efit_props.show_start_position
    cloth, preview = fit_session.require_touchup(context, inspect_only=reverting)
    if preview.correcting:
        raise ValueError('Wait for the correction to finish.')
    fit_session.require_verified_edits(context, cloth, preview)
    graph = context.evaluated_depsgraph_get()
    world, faces = geometry.world_geometry(cloth.evaluated_get(graph))
    if not np.isfinite(world).all():
        raise ValueError('The clothing has invalid coordinates. Cancel Preview and repair the mesh.')
    if preview.showing_start and mode not in ('MOVE', 'UNDO', 'RESET'):
        raise ValueError('Drag the starting garment or turn off Show Starting Position to touch up the fit.')
    if preview.showing_start and mode in ('UNDO', 'RESET'):
        history = preview.placement_history
        if not history:
            raise ValueError('There are no placement changes to undo.')
        placed = (preview.prepared.positions if preview.moved_start is None else preview.moved_start).copy()
        count = len(history) if mode == 'RESET' else 1
        for rows, previous in reversed(history[-count:]):
            placed[rows] = previous
        changed = len(np.unique(np.concatenate([rows for rows, _ in history[-count:]])))
        preview.place(context, cloth, placed)
        del history[-count:]
    elif mode in ('UNDO', 'RESET'):
        changed = _revert(context, cloth, preview, world, mode)
    else:
        if isinstance(vertex, _Ray):
            ray = vertex
            vertex = ray.pick(world, faces)
            if mode == 'MOVE':
                delta = ray.translation(world[vertex])
        if mode == 'MOVE':
            delta = np.asarray(delta, dtype=float)
            if delta.shape != (3,) or not np.isfinite(delta).all() or np.linalg.norm(delta) > radius / context.scene.unit_settings.scale_length:
                raise ValueError("Drag less than the brush radius, or use a larger radius.")
        changed = _dab(context, cloth, preview, world, faces, mode, vertex, radius, strength, delta)
    if preview.showing_start:
        return {'changed': int(changed), 'pinned': 0, 'undo_steps': len(preview.placement_history)}
    state = preview.touchup
    return {'changed': int(changed), 'pinned': int(state.pinned.sum()) if state else 0, 'undo_steps': len(state.history) if state else 0}


class _Ray:
    def __init__(self, context, event):
        # A sidebar button starts in a UI region, not the clicked viewport.
        window = None
        for region in context.area.regions:
            x, y = event.mouse_x - region.x, event.mouse_y - region.y
            if 0 <= x < region.width and 0 <= y < region.height:
                if region.type != 'WINDOW':
                    raise ValueError('Click the clothing outside the sidebar and toolbars.')
                window, point = region, (x, y)
        if window is None:
            raise ValueError('Click the clothing in the 3D Viewport.')
        with context.temp_override(region=window):
            self.region, self.view, self.start = window, context.region_data, point
            self.origin = view3d_utils.region_2d_to_origin_3d(window, context.region_data, point)
            self.direction = view3d_utils.region_2d_to_vector_3d(window, context.region_data, point)

    def translation(self, center):
        project = view3d_utils.region_2d_to_location_3d
        return project(self.region, self.view, self.end, center) - project(self.region, self.view, self.start, center)

    def pick(self, world, faces):
        hit, _, face, _ = geometry.FabricSurface(world, faces).tree.ray_cast(self.origin, self.direction)
        if hit is None:
            raise ValueError('The click missed the clothing. Click a visible patch.')
        # Only consider corners of the hit triangle, never a nearby lining.
        return min(faces[face], key=lambda i: dist(world[i], hit))


class EFIT_OT_touch_up(bpy.types.Operator):
    bl_idname = 'efit.touch_up'
    bl_label = 'Touch Up Preview'
    bl_description = 'Click the clothing once. Shift-click to keep editing. Press Esc or right-click to stop'

    mode: EnumProperty(name='Action', items=_MODES, default='OUT')
    radius: FloatProperty(name='Radius (m)', default=0.05, precision=4)
    strength: FloatProperty(name='Strength (m)', default=0.003, precision=4)

    @classmethod
    def poll(cls, context):
        from . import fit_session

        return fit_session.current(context) is not None

    def execute(self, context):
        try:
            result = edit(context, self.mode, self._ray, self.radius, self.strength)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Changed vertices: {result['changed']}. Pinned: {result['pinned']}.")
        return {'FINISHED'}

    _ray = None

    def invoke(self, context, event):
        from . import fit_session

        if self.mode in ('UNDO', 'RESET'):
            return self.execute(context)
        try:
            cloth, self._preview = fit_session.require_touchup(context)
            if not context.area or context.area.type != 'VIEW_3D' or not cloth.visible_get(viewport=context.space_data):
                raise ValueError('Show the clothing in the 3D Viewport before using the brush.')
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        context.window_manager.modal_handler_add(self)
        context.window.cursor_modal_set('CROSSHAIR')
        gesture = 'Drag the clothing' if self.mode == 'MOVE' else 'Click the clothing'
        context.area.header_text_set(f'{gesture} | Hold Shift to keep editing | Esc or right-click to stop')
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        context.window.cursor_modal_restore()
        if context.area:
            context.area.header_text_set(None)

    def modal(self, context, event):
        from . import fit_session

        if event.type in ('ESC', 'RIGHTMOUSE') or not context.area or context.area.type != 'VIEW_3D':
            self.cancel(context)
            return {'CANCELLED'}
        release = self.mode == 'MOVE' and self._ray is not None
        if event.type != 'LEFTMOUSE' or event.value != ('RELEASE' if release else 'PRESS'):
            return {'RUNNING_MODAL'}
        active = fit_session.current(context)
        if not active or active[1] is not self._preview:
            self.cancel(context)
            return {'CANCELLED'}
        try:
            if release:
                region = self._ray.region
                self._ray.end = event.mouse_x - region.x, event.mouse_y - region.y
            else:
                self._ray = _Ray(context, event)
                if self.mode == 'MOVE':
                    return {'RUNNING_MODAL'}
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'RUNNING_MODAL'}
        result = self.execute(context)
        self._ray = None
        context.area.tag_redraw()
        if event.shift and result == {'FINISHED'}:
            return {'RUNNING_MODAL'}
        self.cancel(context)
        return result
