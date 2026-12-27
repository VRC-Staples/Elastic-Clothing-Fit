"""Opt-in attachment diagnostics. Inspect captured poses without changing the working frame."""

from copy import deepcopy
from dataclasses import dataclass
from math import isfinite

import bpy
from bpy.props import CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
import numpy as np

from . import attachment_diagnosis as diagnosis
from . import attachment_sampling as sampling
from . import attachments as relationships
from . import fit_session, inspection, opening_check, opening_move
from .constraints import Constraints, DiagnosticGap


@dataclass
class _Review:
    report: dict
    signature: tuple
    watched: set
    outlines: dict
    positions: list
    handler: object = None
    batches: tuple = ()
    comparison: object = None


_review = None
_EMPTY = dict(status='NONE', message='No attachment samples.')
_STALE = dict(status='STALE', message='Motion inputs changed. Check Attachments again.')


def _defaults(context):
    live = fit_session.current(context)
    if live and live[1].protected_wrap:
        return tuple((a['accessory'], a['support']) for a in live[1].protected_wrap.report.get('attachments', ()))
    return ()


def _signature(context):
    s = context.scene
    return (opening_check._signature(context), _defaults(context), s.render.frame_map_old, s.render.frame_map_new)


def clear():
    global _review
    old, _review = _review, None
    if old and old.handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(old.handler, 'WINDOW')
        inspection._redraw()


def invalidate(scene, graph):
    if _review is None or not _review.signature:
        return
    if any(u.id.original.session_uid in _review.watched and (
            u.id.id_type != 'OBJECT' or u.is_updated_geometry or u.is_updated_transform) for u in graph.updates):
        _review.signature = ()
        _review.positions.clear()
        _review.comparison = None
        _review.batches = ()
        _review.report = _STALE


def _current(context) -> dict:
    if _review is None:
        return _EMPTY
    if _review.signature != _signature(context):
        return _STALE
    if _review.comparison:
        cloth = context.scene.efit_props.clothing_obj
        if _review.comparison.locks != tuple(g.lock_weight for g in cloth.vertex_groups):
            return _STALE
    return _review.report


def _draw():
    import gpu
    ctx = bpy.context
    if not _review or not _review.batches or not ctx.space_data.overlay.show_overlays or _current(ctx) is _STALE:
        return
    if not ctx.scene.efit_props.clothing_obj.visible_get(viewport=ctx.space_data):
        return
    state = gpu.state
    depth, mask = state.depth_test_get(), state.depth_mask_get()
    try:
        state.depth_test_set('NONE')
        state.depth_mask_set(False)
        for shader, batch, color in _review.batches:
            shader.bind()
            shader.uniform_float('viewportSize', state.viewport_get()[2:])
            shader.uniform_float('lineWidth', 2.)
            shader.uniform_float('color', color)
            batch.draw(shader)
    finally:
        state.depth_test_set(depth)
        state.depth_mask_set(mask)


def overlay(review, key, positions):
    if not bpy.app.background:
        import gpu
        from gpu_extras.batch import batch_for_shader
        edges = review.outlines[key]
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        colors = ((1., .3, .01, 1.), (0., .9, 1., 1.))
        review.batches = tuple((shader, batch_for_shader(shader, 'LINES', {'pos': coords}, indices=edges), color)
                               for coords, color in zip(positions, colors))
        if review.handler is None:
            review.handler = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
        inspection._redraw()


def _focus(review, index):
    review.comparison = None
    if not bpy.app.background:
        overlay(review, review.report['samples'][index]['accessory'], review.positions[index])
    review.report['index'] = index


def inputs(context, pairs):
    """Resolve the current scene, mapping and requirements for inspection or comparison."""
    p = context.scene.efit_props
    cloth, body = p.clothing_obj, p.body_obj
    live = fit_session.current(context)
    if fit_session.has_live_preview():
        if not live or live[0] != cloth or live[1].correcting or live[1].status(cloth).error:
            raise ValueError('Restore the fitted Preview in its original scene before sampling.')
        live[1].require_layout(cloth.data, live=True)
        if live[1].protected_wrap:
            live[1].protected_wrap.require(context, cloth, starting=False)
    objects = sampling.sources(cloth, body)
    graph = context.evaluated_depsgraph_get()
    reference = sampling.evaluated(cloth, body, graph)
    if live and isinstance(live[1].strategy, Constraints):
        gap = live[1].strategy.inspection_gap(cloth, p)
    else:
        gap = DiagnosticGap.for_pose(cloth.evaluated_get(graph), p, p.minimum_clearance)
    if gap.warning:
        raise ValueError(gap.warning)
    empty = np.empty(0, dtype=np.int32)
    return objects, reference, gap, relationships.bind(cloth, pairs, reference[1], empty, empty)


def _run(context, pairs, frames, tolerance):
    objects, reference, gap, bindings = inputs(context, pairs)
    signature = _signature(context)
    cloth, body = objects[:2]
    weights = diagnosis.influences(cloth, bindings)
    scale = context.scene.unit_settings.scale_length * 1000
    base = context.scene.frame_current + context.scene.frame_subframe
    rows, positions, outlines = [], [], {}
    if not bpy.app.background:
        for pair in bindings:
            local = np.searchsorted(pair.rows, pair.triangles)
            outlines[pair.name] = np.stack((local, np.roll(local, 1, axis=1)), axis=-1).reshape(-1, 2).astype(np.int32)

    def observe(frame, data, initial=False):
        for row, indices, target in diagnosis.sample(reference, data, bindings, weights, gap, scale, tolerance, frame, initial=initial):
            rows.append(row)
            if not bpy.app.background:
                positions.append((data[0][indices].astype(np.float32), target.astype(np.float32)))

    observe(base, reference, True)
    with sampling.isolated(context, objects, reference) as sample:
        for frame in frames:
            observe(frame, reference if frame == base else sample(frame))
    # Flush temporary dependency changes before publishing. Both the sampling
    # inputs (such as scene units) and the evaluated reference must still match.
    graph = context.evaluated_depsgraph_get()
    if signature != _signature(context) or not all(
            np.array_equal(a, b) for a, b in zip(reference, sampling.evaluated(cloth, body, graph))):
        raise ValueError('The reference changed during sampling. Restore the fit and try again.')
    watched = opening_check._watch((cloth, body))
    for obj in objects:
        if obj.data:
            watched.add(obj.data.session_uid)
        if obj.animation_data and obj.animation_data.action:
            watched.add(obj.animation_data.action.session_uid)
    report = dict(reference_frame=base, sample_count=len(frames), samples=rows, tolerance_mm=tolerance,
                  minimum_gap_mm=gap.minimum * scale, region=gap.group,
                  region_gap_mm=gap.regional * scale if gap.regional is not None else None, **diagnosis.summarize(rows))
    return _Review(report, signature, watched, outlines, positions)


def check(context, action='CHECK', *, attachments=(), frames=(), subdivisions=0, tolerance_mm=.1):
    global _review
    if action in {'STATUS', 'NEXT', 'PREVIOUS'} and _review:
        context.evaluated_depsgraph_get()
    if action == 'CHECK':
        schedule = sampling.schedule(frames, subdivisions)
        if type(tolerance_mm) not in (float, int) or not isfinite(tolerance_mm) or tolerance_mm <= 0:
            raise ValueError('Choose a positive, finite tolerance in millimetres.')
        p = context.scene.efit_props
        if (context.mode not in {'OBJECT', 'POSE'} or p.clothing_obj == p.body_obj
                or any(not obj or obj.type != 'MESH' or not obj.visible_get(view_layer=context.view_layer)
                       for obj in (p.clothing_obj, p.body_obj))):
            raise ValueError('Choose separate visible clothing and body meshes in Object or Pose Mode.')
        pairs = _defaults(context) if attachments == () else attachments
        if not pairs or not isinstance(pairs, (list, tuple)) or any(
                not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(s, str) and s.strip() for s in pair)
                for pair in pairs):
            raise ValueError('Choose an accessory and its support group for each attachment.')
        clear()
        try:
            result = _run(context, pairs, schedule, tolerance_mm)
        except (ValueError, np.linalg.LinAlgError) as exc:
            result = _Review(dict(status='UNRESOLVED', message=str(exc)), _signature(context), set(), {}, [])
        if result.report.get('samples'):
            _focus(result, result.report['index'])
        _review = result
    elif action == 'CLEAR':
        clear()
    elif action in {'NEXT', 'PREVIOUS'}:
        report = _current(context)
        if not report.get('samples'):
            raise ValueError(report['message'])
        _focus(_review, (report['index'] + (1 if action == 'NEXT' else -1)) % len(report['samples']))
    elif action != 'STATUS':
        raise ValueError('Choose CHECK, STATUS, NEXT, PREVIOUS or CLEAR.')
    return deepcopy(_current(context))


class EFIT_OT_check_attachments(bpy.types.Operator):
    bl_idname = 'efit.check_attachments'
    bl_label = 'Check Attachments'
    bl_description = 'Compare accessories with the current fitted pose at selected frames without changing the timeline'
    bl_options = {'INTERNAL'}

    action: EnumProperty(items=[(s, s.title(), '') for s in ('CHECK', 'STATUS', 'NEXT', 'PREVIOUS', 'CLEAR')], options={'SKIP_SAVE'})
    frames: StringProperty(name='Frames', description='Increasing whole frames separated by commas', options={'SKIP_SAVE'})
    subdivisions: IntProperty(name='Subdivisions', min=0, max=8, description='Extra samples per interval', options={'SKIP_SAVE'})
    tolerance_mm: FloatProperty(name='Tolerance (mm)', min=.001, default=.1, precision=3, options={'SKIP_SAVE'})
    attachment_count: IntProperty(name='Attachments', min=0, soft_max=8, options={'SKIP_SAVE'})
    attachments: CollectionProperty(type=opening_move.EFitOpeningAttachment, options={'SKIP_SAVE'})

    def invoke(self, context, event):
        if self.action != 'CHECK':
            return self.execute(context)
        scene = context.scene
        self.frames = ', '.join(map(str, sorted({scene.frame_start, scene.frame_end})))
        self.subdivisions = 1
        pairs = _defaults(context)
        self.attachment_count = len(pairs) or 1
        self.check(context)
        for pair, (name, support) in zip(self.attachments, pairs):
            pair.accessory, pair.support = name, support
        return context.window_manager.invoke_props_dialog(self, width=370)

    check = opening_move.resize_pairs

    def draw(self, context):
        self.layout.label(text='Current pose is the reference. Samples only.')
        self.layout.prop(self, 'frames')
        self.layout.prop(self, 'subdivisions')
        self.layout.prop(self, 'tolerance_mm')
        opening_move.draw_pairs(self, context.scene.efit_props.clothing_obj)

    def execute(self, context):
        try:
            if self.action == 'CHECK':
                if self.attachment_count != len(self.attachments):
                    raise ValueError('Choose an accessory and support for every attachment.')
                result = check(context, frames=[int(s) for s in self.frames.split(',')], subdivisions=self.subdivisions,
                               tolerance_mm=self.tolerance_mm, attachments=tuple((a.accessory, a.support) for a in self.attachments))
            else:
                result = check(context, self.action)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if self.action == 'CHECK':
            self.report({'INFO'} if result['status'] == 'CLEAR' else {'WARNING'}, result['message'])
        return {'FINISHED'}


def draw_panel(layout, context, message):
    layout.operator('efit.check_attachments', icon='ACTION').action = 'CHECK'
    result = _current(context)
    if result is _EMPTY:
        return
    box = layout.box()
    if result.get('samples') and _review.comparison:
        from . import binding_review
        binding_review.panel(box, context, message, _review.comparison)
        return
    message(box, context, result['message'])
    if result.get('samples'):
        i, rows = result['index'], result['samples']
        row = rows[i]
        box.label(text=f"{result['sample_count']} samples · Reference {result['reference_frame']:g}")
        for name in result['affected']:
            box.label(text=f"Worst: {name} at {result['worst'][name]['frame']:g}")
        nav = box.row(align=True)
        nav.operator('efit.check_attachments', text='Previous').action = 'PREVIOUS'
        nav.label(text=f'{i + 1} / {len(rows)}')
        nav.operator('efit.check_attachments', text='Next').action = 'NEXT'
        label = 'Reference' if row['reference'] else 'Frame'
        box.label(text=f"{label} {row['frame']:g} · {row['accessory']} / {row['support']}")
        box.label(text=f"Drift {row['tracking_error_mm']:.3f} mm · {row['rotation_error_deg']:.2f}°")
        box.label(text=f"Shape {max(row['shape_error_mm'], row['rigid_error_mm']):.3f} · Support {row['support_error_mm']:.3f} mm")
        box.label(text=f"Body {row['contact']} · Gap {row['near']} · Layer {row['interference']}")
        if row['vertex_depth_mm'] is not None:
            box.label(text=f"Deepest inside vertex: {row['vertex_depth_mm']:.3f} mm")
        if row['missing'] or row['support_missing']:
            box.label(text=f"Unbound: {row['missing']} piece · {row['support_missing']} support")
        if row['causes']:
            message(box, context, 'Possible: ' + ', '.join(row['causes']))
        box.operator('efit.compare_bindings', icon='MOD_ARMATURE').accessory = row['accessory']
        message(box, context, row['advice'])
        message(box, context, 'Orange: sampled. Cyan: expected. Between samples not checked.')
    box.operator('efit.check_attachments', text='Clear Samples').action = 'CLEAR'
