"""Session-only review of sparse world-space alternatives. Never writes garment data."""

import bpy
from bpy.props import EnumProperty
from bpy.types import Operator, SpaceView3D
import numpy as np

from .candidate_comparison import Comparison, PRIORITIES


_active = None


def _signature(scene):
    from . import inspection

    p = scene.efit_props
    return (inspection._signature(scene), p.correction_group, p.follow_strength, p.follow_neighbors,
            tuple(row.group_name for row in p.detail_groups), tuple(row.group_name for row in p.exclusive_groups),
            tuple((m.name, m.type, m.show_viewport, getattr(m, 'vertex_group', ''), getattr(m, 'invert_vertex_group', False),
                   getattr(getattr(m, 'object', None), 'session_uid', None))
                  for obj in (p.clothing_obj, p.body_obj) if obj for m in obj.modifiers))


def _redraw():
    if not bpy.app.background:
        from . import inspection
        inspection._redraw()


def dismiss():
    global _active
    if _active is not None:
        old, _active = _active, None
        if old.handler is not None:
            SpaceView3D.draw_handler_remove(old.handler, 'WINDOW')
        _redraw()


def invalidate(scene, graph):
    if _active is None:
        return
    if _signature(scene) != _active.signature or any(
            (u.is_updated_geometry or u.is_updated_transform) and u.id.original.session_uid in _active.watched for u in graph.updates):
        dismiss()


def current(context):
    """Cheap visibility test, including on redraw. Do not touch evaluated geometry here."""
    if _active is None or context.view_layer.as_pointer() != _active.layer or context.mode != 'OBJECT':
        return None
    from . import fit_session
    if _signature(context.scene) != _active.signature:
        return None
    live = fit_session.current(context)
    if not live or id(live[1]) != _active.owner or live[1].status(live[0]).error:
        return None
    return _active


def _draw():
    import gpu

    ctx = bpy.context
    state = current(ctx)
    if not state or not state.batches or not ctx.space_data.overlay.show_overlays:
        return
    if not ctx.scene.efit_props.clothing_obj.visible_get(viewport=ctx.space_data):
        return
    gpu_state = gpu.state
    blend, depth, mask = gpu_state.blend_get(), gpu_state.depth_test_get(), gpu_state.depth_mask_get()
    try:
        gpu_state.blend_set('ALPHA')
        gpu_state.depth_mask_set(False)
        gpu_state.depth_test_set('NONE')
        for shader, batch, kind, color in state.batches:
            shader.bind()
            if kind == 'POINTS':
                shader.uniform_float('size', 7.)
            shader.uniform_float('color', color)
            batch.draw(shader)
    finally:
        gpu_state.depth_test_set(depth)
        gpu_state.depth_mask_set(mask)
        gpu_state.blend_set(blend)


def _batches(points, faces, report, protected):
    import gpu
    from gpu_extras.batch import batch_for_shader

    batches = []

    def add(kind, vertices, color):
        if not len(vertices):
            return
        shader = gpu.shader.from_builtin('POINT_UNIFORM_COLOR' if kind == 'POINTS' else 'UNIFORM_COLOR')
        batch = batch_for_shader(shader, kind, {'pos': vertices.reshape(-1, 3).astype(np.float32)})
        batches.append((shader, batch, kind, color))

    rows = np.asarray(report['changed_vertices'], dtype=np.intp)
    moved = np.asarray(report['coordinates'], dtype=np.float64).reshape(-1, 3)
    if len(rows):
        # Reconstruct only triangles in this overlay. Changed row IDs are sorted.
        tri = faces[report['affected_triangles']]
        vertices = points[tri]
        index = np.minimum(np.searchsorted(rows, tri), len(rows) - 1)
        assigned = rows[index] == tri
        vertices[assigned] = moved[index[assigned]]
        add('TRIS', vertices, (.01, .32, 1., .28))
        add('LINES', vertices[:, (0, 1, 1, 2, 2, 0)], (.035, .55, 1., 1.))
        add('LINES', np.stack((points[rows], moved), axis=1), (1., .65, .04, 1.))
        bad = np.isin(report['affected_triangles'], report['remaining'] + report['introduced'])
        add('TRIS', vertices[bad], (1., .03, .34, .8))
        stationary = np.setdiff1d(report['remaining'], report['affected_triangles']).astype(np.intp)
        add('TRIS', points[faces[stationary]], (1., .03, .34, .8))
    add('POINTS', points[protected], (.12, 1., .15, 1.))
    return batches


class _Review:
    def __init__(self, context, base, generation, preferences):
        from . import fit_session, geometry

        self.comparison = Comparison(base, generation)
        if self.comparison.stop:
            raise ValueError(self.comparison.stop)
        self.decision = self.comparison.decide(preferences)
        self.target = list(base.target)
        self.points, self.faces = base.points, base.faces
        rules = base.construction
        self.protected = list(rules.frozen + rules.pinned + rules.preserved)
        self.signature = _signature(context.scene)
        self.layer = context.view_layer.as_pointer()
        live = fit_session.current(context)
        if live is None:
            raise ValueError('Preview ended before the review was ready.')
        self.owner = id(live[1])
        self.unmapped = any(m.type != 'ARMATURE' for m in live[0].modifiers)
        self.watched = set()
        p = context.scene.efit_props
        for obj in (p.clothing_obj, p.body_obj):
            self.watched.update((obj.session_uid, obj.data.session_uid))
            if obj.data.shape_keys:
                self.watched.add(obj.data.shape_keys.session_uid)
            for mod in geometry.active_armatures(obj):
                self.watched.update((mod.object.session_uid, mod.object.data.session_uid))
        # Keep every measured alternative available, even when equivalent or
        # dominated. Never draw a trial with failed tessellation/readback.
        self.trials = {r['candidate_id']: {key: r[key] for key in ('changed_vertices', 'coordinates', 'affected_triangles',
                       'introduced', 'remaining')} for r in generation['candidates'] if r.get('candidate_id')}
        self.editable = {r['candidate_id']: r['_editable'] for r in generation['candidates']
                         if r['outcome'] == 'ACCEPTABLE' and '_editable' in r}
        self.rows = [r for r in self.comparison.rows if r['candidate_id'] in self.trials]
        self.index = 0
        self.handler = None
        self.batches = ()

    def show(self, index):
        batches = ()
        if index and not bpy.app.background:
            trial = self.trials[self.rows[index]['candidate_id']]
            batches = _batches(self.points, self.faces, trial, self.protected)
        self.index, self.batches = index, batches
        _redraw()

    @property
    def reason(self):
        row = self.rows[self.index]
        if not self.index:
            return 'Original is unchanged. Choose an alternative.'
        if row['outcome'] != 'ACCEPTABLE':
            return row['reasons'][0]
        if self.unmapped:
            return 'Only Armature modifiers are supported for Use in Preview.'
        if row['candidate_id'] not in self.editable:
            return 'Cannot map the reviewed change to the same editable vertices.'
        return ''

    def summary(self):
        return dict(active=True, eligible=not self.reason, reason=self.reason,
                    revision=self.comparison.revision, target=self.target, current=self.rows[self.index]['candidate_id'],
                    original=self.comparison.original, index=self.index, count=len(self.rows), comparison=self.decision)


def review(context, action, *, target=None, revision=None, preferences=()):
    """The operator and the private CLI share this non-undoable display action."""
    global _active
    if action not in ('START', 'ORIGINAL', 'NEXT', 'PREVIOUS', 'PREFER', 'STATUS', 'DISMISS'):
        raise ValueError('Unknown review action.')
    if (action == 'START') != (target is not None) or (preferences and action not in ('PREFER', 'START')):
        raise ValueError('Choose target rows only at Start and preferences only at Start or Prefer.')
    if action == 'START':
        from .candidate_preview import capture_review
        dismiss()
        base, generation = capture_review(context, target, revision)
        if not generation['candidates']:
            raise ValueError(' '.join(generation['skipped']))
        state = _Review(context, base, generation, preferences)
        if not bpy.app.background:
            state.handler = SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
        _active = state
        _redraw()
    else:
        # Flush outstanding dependency updates before reading cached evidence.
        if _active is not None and action != 'DISMISS':
            context.evaluated_depsgraph_get()
        state = current(context)
        if state is None:
            dismiss()
            if action in ('DISMISS', 'STATUS'):
                return dict(active=False)
            raise ValueError('Review expired. Inspect the current Preview and compare again.')
        if revision is not None and revision != state.comparison.revision:
            raise ValueError('Stale review revision. Check the current review first.')
        if action == 'DISMISS':
            dismiss()
            return dict(active=False)
        if action == 'PREFER':
            state.decision = state.comparison.decide(preferences)
            _redraw()
        if action in ('NEXT', 'PREVIOUS', 'ORIGINAL'):
            step = 1 if action == 'NEXT' else -1
            state.show(0 if action == 'ORIGINAL' else (state.index + step) % len(state.rows))
    from . import opening_check
    if action == 'START':
        opening_check.refresh(context)
    summary = state.summary()
    if evidence := opening_check.review_result(context, state):
        summary['placement'] = evidence
    return summary


class EFIT_OT_review_fit(Operator):
    bl_idname = 'efit.review_fit'
    bl_label = 'Compare Corrections'
    bl_description = 'Review measured alternatives without changing Preview. Apply keeps the live fit, not the overlay'
    bl_options = {'INTERNAL'}

    action: EnumProperty(items=[(key, key.title(), '') for key in ('START', 'NEXT', 'PREVIOUS', 'ORIGINAL', 'PREFER', 'DISMISS')])
    preference: EnumProperty(items=[('NONE', 'No priority', '')] + [(key, text, '') for key, text in PRIORITIES.items()], options={'SKIP_SAVE'})

    def execute(self, context):
        from . import inspection
        try:
            if self.action == 'START':
                area = inspection.current_area()
                if area is None or not (area.contact_triangles or area.near_triangles):
                    raise ValueError('Focus an area with contact or a minimum-gap finding first.')
                review(context, 'START', target=area.triangles)
            else:
                prefs = () if self.preference == 'NONE' else (self.preference,)
                review(context, self.action, preferences=prefs)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}
