"""Explicit, one-step transfer of a reviewed correction into the owning Preview."""

from dataclasses import replace
from time import perf_counter

import numpy as np
from bpy.props import StringProperty
from bpy.types import Operator

from . import candidate_preview, candidate_review, fit_session, geometry, inspection, proposals, saved_fit, touchup
from .candidate_comparison import _eligible
from .clearance import geometry_digest


# Never silently evict an artist's undo records. One baseline is shared by
# brushes and corrections; subsequent entries contain only changed rows.
MAX_CORRECTIONS = 64
MAX_HISTORY_BYTES = 64 * 1024 * 1024


def _stamp(inputs, local, world, faces):
    return inputs, geometry_digest(local, world, faces)


def _environment(context, cloth, graph):
    body = context.scene.efit_props.body_obj
    if not body or body.type != 'MESH' or body.name not in context.view_layer.objects:
        raise ValueError('Restore the correction body or cancel Preview.')
    return candidate_preview.environment(context, cloth, geometry.body_geometry(body.evaluated_get(graph)))


def read_stamp(context, cloth, local, world, faces=None):
    graph = context.evaluated_depsgraph_get()
    inputs = _environment(context, cloth, graph)
    if faces is None:
        faces = geometry.triangles(cloth.evaluated_get(graph).data)
    return _stamp(inputs, local, world, faces)


def require_current(context, cloth, state):
    graph = context.evaluated_depsgraph_get()
    local = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
    if (cloth != context.scene.efit_props.clothing_obj or any(m.type != 'ARMATURE' for m in cloth.modifiers)
            or read_stamp(context, cloth, local, *geometry.world_geometry(cloth.evaluated_get(graph))) != state.stamp):
        raise ValueError('The corrected mesh, pose or fit settings changed. Restore them or cancel Preview.')


def _history(source, rows):
    state = source.preview.touchup
    if state is None:
        state = touchup._Touchup(source.base.points, np.zeros(len(source.local), dtype=bool))
    if len(state.corrections) >= MAX_CORRECTIONS:
        raise ValueError('Preview has 64 corrections. Undo an edit or finish the fit first.')
    used = sum(indices.nbytes + (0 if isinstance(old, bool) else old[0].nbytes + old[1].nbytes)
               for indices, old in state.history)
    previous = source.base.points[rows], source.local[rows]
    if used + rows.nbytes + previous[0].nbytes + previous[1].nbytes > MAX_HISTORY_BYTES:
        raise ValueError('Not enough correction history space. Undo an edit or finish the fit first.')
    return replace(state, original=source.local if state.original is None else state.original,
                   history=[*state.history, (rows, previous)], corrections=state.corrections | {len(state.history) + 1})


def _verify(source, trial, local, world, faces):
    # Compare actual float32 storage and the exact evaluated geometry ID.
    # The generator's inverse tolerance and Review's equivalence band are
    # not permission to substitute even a slightly different candidate.
    base = source.base
    report = base.evaluate(world, faces, operation=trial['operation'], revision=base.revision)
    if report.get('candidate_id') != trial['candidate_id'] or report.get('changed_vertices') != trial['changed_vertices']:
        raise ValueError('The evaluated mesh does not match the selected correction.')
    source.annotate(local, world, report)
    proposals._guard(base, report, world)
    if report['binding']['rest_candidate_id'] != trial['binding']['rest_candidate_id']:
        raise ValueError('The editable correction differs from the reviewed rest mesh.')
    rows = report['changed_vertices']
    report['coordinates'] = world[rows].tolist()
    report['affected_triangles'] = np.flatnonzero(np.isin(faces, rows).any(axis=1)).tolist()
    if report['outcome'] != 'ACCEPTABLE':
        raise ValueError(' '.join(report['reasons']))
    if not _eligible(report) or report['affected_triangles'] != trial['affected_triangles']:
        raise ValueError('Incomplete safety evidence for the selected correction.')
    return report


def _stage(context, source, trial, editable):
    rows = np.asarray(trial['changed_vertices'], dtype=np.intp)
    history = _history(source, rows)
    local = source.local.copy()
    local[rows] = editable
    # Reproduce the exact stored rows, not a new inverse of the rounded pose.
    with geometry.correction_trials(context, source.cloth, source.base.faces, source.preview.prepared.pose) as evaluate:
        _, world, faces = evaluate(local)
        _verify(source, trial, local, world, faces)
    return local, world, history


def _readback(context, source, local, expected):
    cloth = source.cloth
    graph = context.evaluated_depsgraph_get()
    actual = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
    world, faces = geometry.world_geometry(cloth.evaluated_get(graph))
    if (source.preview.status(cloth).error or context.scene.efit_props.clothing_obj != cloth
            or any(m.type != 'ARMATURE' for m in cloth.modifiers)):
        raise ValueError('The Preview or its modifier stack changed during application.')
    if not np.array_equal(local.view(np.uint32), actual.view(np.uint32)):
        raise ValueError('Blender stored different editable coordinates.')
    if not np.array_equal(world, expected) or not np.array_equal(faces, source.base.faces):
        raise ValueError('Blender evaluated a different pose or tessellation.')
    if _environment(context, cloth, graph) != source.environment:
        raise ValueError('The body, rig or requirements changed during application.')
    return actual, world, faces


def _publish(preview, history, world):
    strategy = preview.strategy
    if hasattr(strategy, 'expected'):
        strategy.expected = world
    if hasattr(strategy, 'correction_status'):
        strategy.correction_scores = strategy.correction_status = None
    preview.touchup = history
    preview.correction_epoch += 1


def _restore(context, source, previous, expected, epoch):
    preview, cloth = source.preview, source.cloth
    preview.touchup, preview.correction_epoch = previous, epoch
    for key, value in expected.items():
        setattr(preview.strategy, key, value)
    live = fit_session.current(context)
    if not live or live[1] is not preview or live[0] != cloth:
        raise ValueError('Preview ownership changed during the write.')
    preview.require_layout(cloth.data)
    fit_session.require_private_clothing(cloth, preview=True)
    fit_session._write_coordinates(cloth.data, source.local, None)
    _readback(context, source, source.local, source.base.points)


def _transfer(context, source, trial, state, receipt):
    cloth, preview = source.cloth, source.preview
    previous, epoch = preview.touchup, preview.correction_epoch
    saved = {key: getattr(preview.strategy, key) for key in ('expected', 'correction_scores', 'correction_status')
             if hasattr(preview.strategy, key)}
    timings = receipt['timings_ms']
    receipt['stage'] = 'stage'
    start = perf_counter()
    local, staged, history = _stage(context, source, trial, state.editable[trial['candidate_id']])
    if (candidate_review.current(context) is not state or saved_fit.preview_record(cloth) is None
            or state.rows[state.index] is not trial or previous is not preview.touchup):
        raise ValueError('Preview changed during staging. Inspect it again.')
    preview.require_layout(cloth.data, restore_uvs=True)
    _readback(context, source, source.local, source.base.points)
    timings['stage'] = (perf_counter() - start) * 1000
    # Retire drawing resources before a write can trigger a depsgraph callback.
    receipt['stage'] = 'cleanup'
    inspection.hide()
    receipt['stage'] = 'write'
    start = perf_counter()
    try:
        fit_session._write_coordinates(cloth.data, local, None)
        receipt['stage'] = 'readback'
        actual, world, faces = _readback(context, source, local, staged)
        timings['write_readback'] = (perf_counter() - start) * 1000
        receipt['readback'] = dict(editable_exact=True, evaluated_exact=True, max_local_error=0., max_world_error=0.)
        receipt['stage'] = 'verification'
        start = perf_counter()
        report = _verify(source, trial, actual, world, faces)
        timings['verification'] = (perf_counter() - start) * 1000
        receipt['stage'] = 'history'
        history.stamp = _stamp(source.environment, actual, world, faces)
        _publish(preview, history, world)
        result = candidate_preview.snapshot(context, source.base.target)
        if (result.preview is not preview or result.environment != source.environment
                or result.base.before.assessment.geometry_id != trial['candidate_id']
                or not np.array_equal(result.local.view(np.uint32), local.view(np.uint32))):
            raise ValueError('The Preview changed while recording the correction.')
        receipt.update(applied=True, stage='verified', resulting_revision=result.base.revision,
                       changed_vertices=report['changed_vertices'], affected_triangles=trial['affected_triangles'],
                       verification=report, undo_steps=len(history.history), can_undo=True, can_reset=True)
    finally:
        if not receipt['applied']:
            receipt['rollback'] = 'failed'
            try:
                _restore(context, source, previous, saved, epoch)
                receipt['rollback'] = 'restored'
                preview.correction_notice = 'Correction failed. Previous Preview restored. Inspect again.'
            finally:
                if receipt['rollback'] == 'failed':
                    preview.recovery_error = 'Could not verify recovery. Cancel Preview before continuing.'


def apply_correction(context, *, revision, candidate_id):
    """Single mutation entry point. Neither preference nor navigation calls this."""
    receipt: dict = dict(applied=False, stage='selection', rollback='not_needed', revision=revision, candidate_id=candidate_id,
                         resulting_revision=None, changed_vertices=[], affected_triangles=[], timings_ms={})
    start = perf_counter()
    try:
        context.evaluated_depsgraph_get()
        state = candidate_review.current(context)
        if state is None or state.comparison.revision != revision:
            raise ValueError('Review expired or revision changed. Inspect and compare again.')
        trial = state.rows[state.index]
        if candidate_id != trial['candidate_id']:
            raise ValueError('Select the intended alternative in Review first.')
        if state.reason:
            raise ValueError(state.reason)
        receipt['stage'] = 'preflight'
        cloth, preview = fit_session.require_touchup(context, inspect_only=True)
        if preview.showing_start:
            raise ValueError('Return to the fitted Preview before using a correction.')
        if preview.correcting or preview._updating:
            raise ValueError('Wait for the current Preview change to finish.')
        if preview.modifiers(cloth) or any(m.type != 'ARMATURE' for m in cloth.modifiers):
            raise ValueError('Use a Preview without smoothing modifiers or other unmapped modifiers.')
        fit_session.require_verified_edits(context, cloth, preview)
        preview.correcting = True
        preview.correction_notice = ''
        try:
            source = candidate_preview.snapshot(context, state.target)
            if source.base.revision != revision or source.preview is not preview or source.cloth != cloth:
                raise ValueError('Stale correction. Inspect the current Preview and compare again.')
            receipt['timings_ms']['preflight'] = (perf_counter() - start) * 1000
            _transfer(context, source, trial, state, receipt)
        finally:
            preview.correcting = False
    except (RuntimeError, ValueError, ReferenceError, FloatingPointError, np.linalg.LinAlgError, MemoryError, OSError) as exc:
        receipt['error'] = str(exc) or 'Insufficient memory to apply this correction.'
        if receipt['rollback'] == 'failed':
            receipt['error'] += ' Recovery unverified. Cancel Preview.'
        if receipt['stage'] != 'selection':
            candidate_review.dismiss()
        live = fit_session.current(context)
        history = live[1].touchup if live else None
        steps = len(history.history) if history else 0
        available = bool(steps and live and not live[1].status(live[0]).error)
        receipt.update(undo_steps=steps, can_undo=available, can_reset=available)
    receipt['timings_ms']['total'] = (perf_counter() - start) * 1000
    return receipt


class EFIT_OT_apply_correction(Operator):
    bl_idname = 'efit.apply_correction'
    bl_label = 'Use in Preview'
    bl_description = 'Apply this exact correction to Preview and check it. Undo Last reverses it. Apply Fit keeps the fit'
    bl_options = {'INTERNAL'}

    revision: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    candidate_id: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        result = apply_correction(context, revision=self.revision, candidate_id=self.candidate_id)
        if not result['applied']:
            message = result['error']
            if result['rollback'] == 'restored':
                message += ' Previous Preview restored.'
            self.report({'WARNING'}, message)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Correction verified in Preview. Undo Last reverses it.')
        return {'FINISHED'}
