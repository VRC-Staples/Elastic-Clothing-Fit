"""Session-only placement evidence. No mesh, group, scene or solver writes."""

from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from typing import TYPE_CHECKING
from weakref import ReferenceType

import bpy
from bpy.props import EnumProperty, FloatProperty, StringProperty
from bpy.types import Operator, SpaceView3D
import numpy as np

from . import body_section, candidate_review, geometry, saved_fit
from .clearance import geometry_digest, triangles
from .constraints import pose_rows_match
from .fit_groups import group_indices
from .opening_loops import ordered_loop
from .opening_metrics import compare, measure
from .placement import _Sections

if TYPE_CHECKING:
    from .opening_move import _Move


@dataclass
class _Check:
    owner: tuple
    labels: tuple
    requirements: dict
    side: str
    section: bool = False
    binding: tuple = ()
    signature: tuple = ()
    watched: set = field(default_factory=set)
    report: dict = field(default_factory=dict)
    handler: object = None
    batches: tuple = ()
    sample: tuple = ()
    trial: tuple = ()
    area_ids: frozenset = frozenset()
    move: "_Move | None" = None
    move_batches: tuple = ()
    placed_rows: ReferenceType | None = None


_pair = None
_STALE = dict(status='STALE', message='Placement changed. Refresh, or choose the opening and target again.')
_EMPTY = dict(status='NONE', message='No opening declared.')


def _owner(ctx):
    p = ctx.scene.efit_props
    return (ctx.scene.session_uid, ctx.view_layer.as_pointer(),
            *((o.session_uid, o.data.session_uid) if o and o.type == 'MESH' else None for o in (p.clothing_obj, p.body_obj)))


def _signature(ctx):
    from . import fit_session
    live = fit_session.current(ctx)
    p = ctx.scene.efit_props
    return (_owner(ctx), candidate_review._signature(ctx.scene), ctx.mode, p.start_alignment, p.fit_amount, p.offset,
            p.alignment_y, p.alignment_z, p.sleeve_reach, p.sleeve_fullness,
            (id(live[1]), live[1].correction_epoch, live[1].showing_start, live[1].pending_offset, live[1].error) if live else None,
            tuple((obj.parent.session_uid if obj.parent else None, len(obj.vertex_groups), len(obj.data.vertices), len(obj.data.polygons))
                  for obj in (p.clothing_obj, p.body_obj) if obj and obj.type == 'MESH'))


def _redraw():
    if not bpy.app.background:
        from .inspection import _redraw as redraw
        redraw()


def expire():
    if _pair is not None and _pair.signature:
        _pair.signature = _pair.batches = _pair.sample = _pair.trial = ()
        _pair.move, _pair.move_batches = None, ()
        _pair.report = _STALE
        _pair.area_ids = frozenset()
        _redraw()


def clear():
    global _pair
    old, _pair = _pair, None
    if old and old.handler is not None:
        SpaceView3D.draw_handler_remove(old.handler, 'WINDOW')
        _redraw()


def invalidate(scene, graph):
    if _pair is None or not _pair.signature:
        return
    if scene.session_uid != _pair.owner[0] or any(
            u.id.original.session_uid in _pair.watched and (u.is_updated_geometry or u.is_updated_transform or u.id.id_type == 'KEY')
            for u in graph.updates):
        expire()


def current(ctx):
    if _pair is None:
        return None
    if not _pair.signature or _pair.signature != _signature(ctx):
        return _STALE
    return _pair.report


def link_areas(areas):
    """Link only shared rows in this inspection. Not anatomical ownership."""
    if _pair and _pair.signature and _pair.binding:
        rim = set(_pair.binding[2])
        _pair.area_ids = frozenset((a.component, a.number) for a in areas if not rim.isdisjoint(a.vertices))


def touches_area(ctx, area):
    return bool(_pair and (area.component, area.number) in _pair.area_ids and current(ctx) is not _STALE)


def _batches(rim, target=None, centers=None):
    import gpu
    from gpu_extras.batch import batch_for_shader
    batches = []
    lines = ((rim, (1., .08, .75, 1.)),) if target is None else (
        (rim, (1., .28, .02, 1.)), (target, (.01, .95, .83, 1.)), (centers, (1., 1., 1., 1.)))
    for points, color in lines:
        point = len(points) == 1
        line = points if point or points is centers else np.concatenate((points, points[:1]))
        shader = gpu.shader.from_builtin('POINT_UNIFORM_COLOR' if point else 'POLYLINE_UNIFORM_COLOR')
        batch = batch_for_shader(shader, 'POINTS' if point else 'LINE_STRIP', {'pos': np.asarray(line, dtype=np.float32)})
        batches.append((shader, batch, color, point))
    return tuple(batches)


def _draw():
    import gpu
    ctx = bpy.context
    if not _pair or not _pair.batches or not ctx.space_data.overlay.show_overlays or current(ctx) is _STALE:
        return
    p = ctx.scene.efit_props
    if not all(o.visible_get(viewport=ctx.space_data) for o in (p.clothing_obj, p.body_obj)):
        return
    state = gpu.state
    depth, mask, blend = state.depth_test_get(), state.depth_mask_get(), state.blend_get()
    try:
        state.depth_test_set('NONE')
        state.depth_mask_set(False)
        state.blend_set('ALPHA')
        for shader, batch, color, point in _pair.batches + _pair.move_batches:
            shader.bind()
            if point:
                shader.uniform_float('size', 10.)
            else:
                shader.uniform_float('viewportSize', state.viewport_get()[2:])
                shader.uniform_float('lineWidth', 3.)
            shader.uniform_float('color', color)
            batch.draw(shader)
    finally:
        state.depth_test_set(depth)
        state.depth_mask_set(mask)
        state.blend_set(blend)


def _selector(obj, label):
    if label.startswith('rows:'):
        values = label[5:].split(',')
        if not all(v.isascii() and v.isdecimal() for v in values):
            raise ValueError('Use comma-separated nonnegative vertex numbers after rows:.')
        rows = tuple(map(int, values))
        if len(set(rows)) != len(rows) or max(rows) >= len(obj.data.vertices):
            raise ValueError('Choose distinct vertices on this mesh.')
        return rows
    if label:
        return tuple(map(int, group_indices(obj, label)))
    return tuple(v.index for v in obj.data.vertices if v.select)


def _loop(obj, rows, boundary):
    mesh = obj.data
    faces = triangles(mesh)
    if boundary:
        order = ordered_loop(faces, rows, boundary=True)
    else:
        order = ordered_loop(faces, rows, boundary=False, edges=saved_fit._edge_layout(mesh).reshape(-1, 2))
    return tuple(map(int, order))


def _world(obj, rows):
    local = np.array([obj.data.vertices[i].co[:] for i in rows], dtype=float)
    return geometry.world_coordinates(obj, local)


def _watch(objects):
    ids = set()
    for obj in objects:
        ids.update((obj.session_uid, obj.data.session_uid))
        if obj.data.shape_keys:
            ids.add(obj.data.shape_keys.session_uid)
        for mod in geometry.active_armatures(obj):
            ids.update((mod.object.session_uid, mod.object.data.session_uid))
        while obj.parent:
            obj = obj.parent
            ids.add(obj.session_uid)
    return ids


def _references(live, cloth, indices, scale):
    if live:
        prepared = live[1].prepared
        source = prepared.originals if prepared.pose is None else prepared.pose.positions
        return dict(reference=geometry.world_coordinates(cloth, source[indices]) * scale,
                    prepared=geometry.world_coordinates(cloth, prepared.positions[indices]) * scale)
    if saved_fit.can_restore(cloth) and not geometry.active_armatures(cloth) and not cloth.data.shape_keys:
        try:
            saved = saved_fit.restore_coordinates(cloth)
        except ValueError:
            return {}
        if saved is not None:
            return dict(reference=geometry.world_coordinates(cloth, saved.reshape(-1, 3)[indices]) * scale)
    return {}


def _suggest(body, rim, side, scale):
    points, faces = geometry.world_geometry(body)
    sections = _Sections(points, faces)
    sections.check_torso()
    sign = 1 if side == 'LEFT' else -1
    shoulder, wrist = sections.arm(sign, sleeve=False)
    center = rim.mean(axis=0)
    conflict = (center[0] - sections.center) * sign < 0
    evidence = 'conflicting' if conflict else 'unconfirmed'
    return dict(status='UNRESOLVED', correspondence=evidence, side=side,
                message=('Opening is on the opposite side. Check the limb.' if conflict else
                         'Wrist estimate only. Confirm with a body loop in Check Placement.'),
                wrist_mm=(wrist * scale).tolist(), shoulder_mm=(shoulder * scale).tolist(),
                distance_mm=float(np.linalg.norm(center - wrist) * scale)), wrist


def _outside_move(pair, preview, evaluated, scale):
    """Compare the wrapped Preview with its start, not with the previous fit."""
    if not pair.placed_rows or preview.showing_start or not preview.placement_history:
        return None
    rows = pair.placed_rows()
    if rows is not preview.placement_history[-1][0] or len(rows) == len(evaluated.data.vertices):
        return None
    delta = geometry.read_coordinates(evaluated.data)
    delta -= preview.prepared.positions
    delta[rows] = 0
    world = delta @ np.asarray(evaluated.matrix_world.to_3x3()).T
    distance = np.linalg.norm(world, axis=1)
    if not np.isfinite(distance).all():
        raise ValueError('Cannot measure movement outside the opening move.')
    return dict(vertices=len(delta) - len(rows), max_mm=float(distance.max() * scale))


def _read(ctx, graph, pair):
    from . import fit_session
    p = ctx.scene.efit_props
    cloth, body = p.clothing_obj, p.body_obj
    live = fit_session.current(ctx)
    if not cloth or not body or cloth == body or cloth.type != 'MESH' or body.type != 'MESH':
        raise ValueError('Choose separate clothing and body meshes.')
    if ctx.mode not in ('OBJECT', 'POSE') or any(o.data.is_editmode or o.name not in ctx.view_layer.objects for o in (cloth, body)):
        raise ValueError('Return both meshes to the same view layer in Object or Pose Mode.')
    if fit_session.has_live_preview() and (not live or live[0] != cloth or live[1].pending_offset or live[1].error):
        return _STALE
    if live:
        live[1].require_layout(cloth.data, live=True)
    evaluated = tuple(o.evaluated_get(graph) for o in (cloth, body))
    pair.watched = _watch((cloth, body))
    mapped = pose_rows_match(evaluated[0])
    if not mapped and live:
        owned = live[1].modifiers(cloth)
        mapped = len(evaluated[0].data.vertices) == len(cloth.data.vertices) and all(
            not m.show_viewport or m.type == 'ARMATURE' or m in owned for m in cloth.modifiers)
    if not mapped or not pose_rows_match(evaluated[1]):
        return dict(status='UNSUPPORTED', message='Cannot verify vertex mapping. Use Armatures or Preview-owned smoothing on clothing.')
    topology = tuple(saved_fit._topology(o.data) for o in (cloth, body))
    if pair.binding and pair.binding[0] != topology:
        return _STALE
    selected = []
    for i, (obj, label) in enumerate(zip((cloth, body), pair.labels)):
        if i and pair.side:
            break
        # Selection is a declaration made at Check, not a live selection filter.
        rows = pair.binding[1][i] if pair.binding and not label else _selector(obj, label)
        selected.append(tuple(sorted(rows)))
    if pair.binding:
        if selected != pair.binding[1]:
            return _STALE
        opening, target = pair.binding[2:]
    else:
        opening = _loop(cloth, selected[0], True)
        target = () if pair.side else _loop(body, selected[1], False)
        pair.binding = topology, selected, opening, target
    scale = ctx.scene.unit_settings.scale_length * 1000
    rim = _world(evaluated[0], opening)
    info = dict(garment=cloth.name, body=body.name, opening=pair.labels[0] or 'Selection', target=pair.labels[1] or 'Selection',
                opening_rows=list(opening), target_rows=list(target), requirements=pair.requirements,
                sample=('Starting position' if live[1].showing_start else 'Preview') if live else 'Current pose',
                frame=ctx.scene.frame_current_final, scale_mm=scale)
    if pair.side:
        report, wrist = _suggest(evaluated[1], rim, pair.side, scale)
        ring = wrist[None, :]
        centers = np.stack((rim.mean(axis=0), wrist))
        info['target'] = pair.side + ' wrist estimate'
    else:
        ring = _world(evaluated[1], target)
        ref = _references(live, cloth, list(opening), scale)
        # Input RNA storage is float32 even though projection is in doubles.
        precision = 8 * np.finfo(np.float32).eps * float(max(abs(rim).max(), abs(ring).max())) * scale
        if pair.section:
            points, faces = geometry.world_geometry(evaluated[1])
            ring, residual = body_section.cut(points, faces, target, precision / scale)
            info['section'] = dict(vertices=len(ring), max_deviation_mm=residual * scale)
        options = dict(**pair.requirements, **ref, precision_mm=float(precision))
        report = measure(rim * scale, ring * scale, **options)
        if pair.section:
            report['message'] = 'Surface section only. ' + report['message']
        m = report['measurements']
        centers = (np.array([m['opening_center_mm'], m['target_center_mm']]) / scale if 'opening_center_mm' in m else
                   np.stack((rim.mean(axis=0), ring.mean(axis=0))))
        pair.sample = rim, ring, scale, options
        info['correspondence'] = 'artist-declared'
        info['reference'] = 'Fitting pose' if live else 'Saved fit' if ref else 'Not measured'
        if live and (outside := _outside_move(pair, live[1], evaluated[0], scale)):
            info['outside_move'] = outside
        if live and pair.placed_rows and live[1].protected_wrap and not live[1].showing_start:
            live[1].protected_wrap.require(ctx, cloth, starting=False)
            info['wrap'] = live[1].protected_wrap.report
    stamp = (pair.owner, pair.binding, info, geometry_digest(rim, ring), report)
    return dict(report, **info, revision=sha256(repr(stamp).encode()).hexdigest()), rim, ring, centers


def _measure(ctx, graph, *, declaring=False):
    pair = _pair
    if pair is None:
        return _STALE
    if not declaring and not pair.binding:
        # A failed selection never authorized a new pair. In particular, a
        # later Inspect Fit must not adopt a different current selection.
        return current(ctx) or _STALE
    expire()
    if pair.owner != _owner(ctx):
        return _STALE
    try:
        result = _read(ctx, graph, pair)
        if result is _STALE:
            return result
        if isinstance(result, dict):
            report = result
        else:
            report, rim, ring, centers = result
            if not bpy.app.background:
                pair.batches = _batches(rim, ring, centers)
                if pair.handler is None:
                    pair.handler = SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    except (ValueError, RuntimeError, np.linalg.LinAlgError) as error:
        report = dict(status='UNRESOLVED', message=str(error), correspondence='unresolved')
    pair.report = report
    pair.signature = _signature(ctx)
    _redraw()
    return report


def refresh(ctx):
    """Called at existing inspection boundaries, never during draw."""
    if _pair is not None:
        graph = ctx.evaluated_depsgraph_get()
        if current(ctx) is _STALE:
            return _measure(ctx, graph)
        return _pair.report


def review_result(ctx, state):
    if _pair is None or not state.index:
        return None
    report = current(ctx)
    if report is None:
        return None
    if report is _STALE or not _pair.sample:
        return dict(change='UNRESOLVED', message=report['message'])
    key = state.rows[state.index]['candidate_id']
    if _pair.trial and _pair.trial[0] == key:
        return _pair.trial[1]
    rim, ring, scale, options = _pair.sample
    indices = report['opening_rows']
    if not np.allclose(state.points[indices], rim, rtol=0., atol=options['precision_mm'] / scale):
        return dict(change='UNRESOLVED', message='Placement and review use different snapshots.')
    changes = state.trials[key]
    rows = np.asarray(changes['changed_vertices'], dtype=int)
    trial = report
    if rows.size:
        positions = np.minimum(np.searchsorted(rows, indices), rows.size - 1)
        changed = rows[positions] == indices
        if changed.any():
            candidate = rim.copy()
            candidate[changed] = np.asarray(changes['coordinates']).reshape(-1, 3)[positions[changed]]
            trial = measure(candidate * scale, ring * scale, **options)
    comparison = dict(compare(report, trial), candidate_id=key, revision=report['revision'], current=report['status'])
    _pair.trial = key, comparison
    return comparison


def selected_trial(ctx, state):
    """Draw may read only the previously compared candidate."""
    if not _pair or not _pair.trial or not state.index or current(ctx) is _STALE:
        return None
    key, result = _pair.trial
    return result if key == state.rows[state.index]['candidate_id'] else None


def placement(context, action, *, opening='', target='', station_mm=0., minimum_mm=0., maximum_mm=0., tilt_deg=0., side='') -> dict:
    global _pair
    limits = dict(station_mm=station_mm, minimum_mm=minimum_mm, maximum_mm=maximum_mm, tilt_deg=tilt_deg)
    explicit = action in ('CHECK', 'SECTION')
    declaring = explicit or action == 'SUGGEST'
    if not declaring and action not in {'REFRESH', 'STATUS', 'CLEAR'}:
        raise ValueError('Unknown placement action.')
    if (not all(isfinite(x) and x >= 0 for x in limits.values()) or tilt_deg > 90 or (maximum_mm and maximum_mm < minimum_mm)
            or (not explicit and (target or any(limits.values()))) or (not declaring and opening)
            or (side not in ('LEFT', 'RIGHT') if action == 'SUGGEST' else bool(side))):
        raise ValueError('Check placement options and limits. Choose a side only for Suggest Wrist.')
    if action == 'CLEAR':
        clear()
        return _EMPTY
    graph = context.evaluated_depsgraph_get()
    if declaring:
        clear()
        _pair = _Check(_owner(context), (opening, target), limits, side, section=action == 'SECTION')
    if _pair is None:
        return _EMPTY
    if action == 'STATUS':
        return current(context) or _EMPTY
    result = _measure(context, graph, declaring=declaring)
    from . import inspection
    link_areas(inspection.visible_areas())
    state = candidate_review.current(context)
    if state and state.index:
        review_result(context, state)
    return result


class EFIT_OT_check_placement(Operator):
    bl_idname = 'efit.check_placement'
    bl_label = 'Check Placement'
    bl_description = 'Inspect one declared opening and target section in the current pose without moving either mesh'
    bl_options = {'INTERNAL'}

    action: EnumProperty(items=[(k, name, '') for k, name in (('CHECK', 'Check Placement'), ('SUGGEST', 'Suggest Wrist'),
                         ('REFRESH', 'Refresh'), ('STATUS', 'Status'), ('CLEAR', 'Clear'), ('SECTION', 'Check Section'))], options={'SKIP_SAVE'})
    opening: StringProperty(name='Opening', options={'SKIP_SAVE'})
    target: StringProperty(name='Target', options={'SKIP_SAVE'})
    side: EnumProperty(items=[('LEFT', 'Left (+X)', ''), ('RIGHT', 'Right (−X)', '')], options={'SKIP_SAVE'})
    station_mm: FloatProperty(name='Max axial offset (mm)', min=0., options={'SKIP_SAVE'})
    minimum_mm: FloatProperty(name='Min width (mm)', min=0., options={'SKIP_SAVE'})
    maximum_mm: FloatProperty(name='Max diameter (mm)', min=0., options={'SKIP_SAVE'})
    tilt_deg: FloatProperty(name='Max tilt (°)', min=0., max=90., options={'SKIP_SAVE'})

    def invoke(self, context, event):
        if self.action not in ('CHECK', 'SUGGEST', 'SECTION'):
            return self.execute(context)
        if _pair and _owner(context) == _pair.owner:
            self.opening, self.target = _pair.labels
            for key, value in _pair.requirements.items():
                setattr(self, key, value)
        return context.window_manager.invoke_props_dialog(self, width=370)

    def draw(self, context):
        p = context.scene.efit_props
        layout = self.layout
        layout.label(text='Choose a group or leave blank for mesh selection.')
        layout.prop_search(self, 'opening', p.clothing_obj, 'vertex_groups')
        layout.label(text='One rim vertex or the whole opening.')
        if self.action == 'SUGGEST':
            layout.prop(self, 'side', expand=True)
            layout.label(text='Estimate only. Use straight arms out to the sides.')
        else:
            layout.prop_search(self, 'target', p.body_obj, 'vertex_groups')
            layout.label(text='One complete body edge loop. No loose vertices.')
            if self.action == 'SECTION':
                layout.label(text='Cut the skin at a nonplanar loop. Inspection only.')
            layout.label(text='Optional limits · zero skips a limit')
            for key in ('station_mm', 'minimum_mm', 'maximum_mm', 'tilt_deg'):
                layout.prop(self, key)
        layout.label(text='Replaces the session check. Does not move fabric.')

    def execute(self, context):
        try:
            options = {}
            if self.action in ('CHECK', 'SECTION'):
                options = dict(opening=self.opening, target=self.target, station_mm=self.station_mm,
                               minimum_mm=self.minimum_mm, maximum_mm=self.maximum_mm, tilt_deg=self.tilt_deg)
            elif self.action == 'SUGGEST':
                options = dict(opening=self.opening, side=self.side)
            result = placement(context, self.action, **options)
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, result['message'])
        return {'FINISHED'}
