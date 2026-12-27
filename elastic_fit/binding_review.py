"""Session-bound comparisons. Only a confirmed, independently replayed result becomes an object."""

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

import bpy
from bpy.props import EnumProperty, StringProperty
import numpy as np

from . import attachment_check, binding_trials, candidate_apply, geometry


@dataclass
class Comparison:
    report: dict
    trials: list
    stamp: tuple
    locks: tuple


_NONE = dict(status='NONE', message='No binding comparison.')
_STALE = dict(status='STALE', message='The binding review changed. Check Attachments again.')


def _stamp(ctx, inputs):
    objects, live, _, pairs = inputs
    cloth = objects[0]
    return (candidate_apply.read_stamp(ctx, cloth, geometry.coordinate_buffer(cloth.data.vertices), *live[:2]),
            tuple((a.name, a.support, a.rows.tobytes(), a.patch.tobytes()) for a in pairs))


def _inputs(ctx, motion, accessory):
    pairs = [(r['accessory'], r['support']) for r in motion['samples'] if r['reference']]
    if not accessory and len(pairs) == 1:
        accessory = pairs[0][0]
    if accessory not in motion['worst']:
        raise ValueError('Choose one exact accessory from Check Attachments.')
    inputs = attachment_check.inputs(ctx, pairs)
    return inputs, next(p for p in inputs[3] if p.name == accessory)


def _compare(ctx, motion, accessory):
    inputs, pair = _inputs(ctx, motion, accessory)
    objects, reference, gap, pairs = inputs
    source = objects[0]
    stamp = _stamp(ctx, inputs)
    evaluation = binding_trials.Evaluation(ctx, inputs, pair, motion)
    original = evaluation.measure(source)
    rows = original.report['samples']
    scheduled = [{k: v for k, v in r.items() if k != 'held_out'} for r in rows if not r['held_out']]
    if scheduled != [r for r in motion['samples'] if r['accessory'] == pair.name]:
        raise ValueError('The sampled motion changed. Run Check Attachments again.')
    trials = [original]
    message = 'No alternative resolved the defect at every sample.'
    revision = uuid4().hex
    try:
        for method, changes in binding_trials.alternatives(source, pairs, pair, original, gap, evaluation.tolerance, reference):
            try:
                trial = evaluation.compare(source, original, method, changes)
            except (ValueError, np.linalg.LinAlgError) as exc:
                report = dict(method=method, outcome='UNRESOLVED', eligible=False, reasons=[str(exc)], samples=[],
                              changed_groups=sorted({e[1] for e in changes}), changed_vertices=len({e[0] for e in changes}),
                              changes=changes, changed_weights=len(changes), reference_shift_mm=None)
                trial = binding_trials.Trial(report, changes, [], '')
            trial.report['candidate_id'] = sha256(repr((revision, pair.name, method, changes, trial.digest)).encode()).hexdigest()
            trials.append(trial)
    except ValueError as exc:
        message = str(exc)
    eligible = [i for i, trial in enumerate(trials) if trial.report['eligible']]
    index = min(eligible, key=lambda i: len(trials[i].changes)) if eligible else min(1, len(trials) - 1)
    if eligible:
        message = 'Resolved at sampled poses. Review motion before creating a copy.'
    sample = max(range(len(rows)), key=lambda i: rows[i]['tracking_error_mm'])
    report = dict(status='READY' if eligible else 'WITHHELD', message=message, accessory=pair.name, support=pair.support,
                  index=index, sample_index=sample, candidates=[t.report for t in trials])
    return Comparison(report, trials, stamp, tuple(g.lock_weight for g in source.vertex_groups))


def _create(ctx, motion, comparison, candidate_id):
    report = comparison.report
    selected = comparison.trials[report['index']]
    if not selected.report['eligible'] or not candidate_id or selected.report['candidate_id'] != candidate_id:
        raise ValueError('Choose the exact resolved binding now on display.')
    inputs, pair = _inputs(ctx, motion, report['accessory'])
    source = inputs[0][0]
    if _stamp(ctx, inputs) != comparison.stamp or attachment_check._current(ctx) is not motion:
        raise ValueError(_STALE['message'])
    evaluation = binding_trials.Evaluation(ctx, inputs, pair, motion)
    original = evaluation.measure(source)
    if original.digest != comparison.trials[0].digest or original.report != comparison.trials[0].report:
        raise ValueError(_STALE['message'])
    with ExitStack() as rollback:
        copy = binding_trials.stage(ctx, source, rollback, selected.changes)
        replay = evaluation.measure(copy, selected.report['method'], selected.changes)
        if replay.digest != selected.digest or replay.report['samples'] != selected.report['samples']:
            raise ValueError('The corrected copy no longer reproduces the reviewed motion.')
        ctx.scene.collection.objects.link(copy)
        graph = ctx.evaluated_depsgraph_get()
        world, faces = geometry.world_geometry(copy.evaluated_get(graph))
        if (not np.array_equal(faces, inputs[1][1]) or not np.array_equal(world[pair.rows], selected.positions[0])
                or not np.array_equal(world[evaluation.outside], inputs[1][0][evaluation.outside])):
            raise ValueError('The linked copy changed the reference fit. No copy kept.')
        binding_trials.verify_weights(source, copy, selected.changes)
        result = dict(status='CREATED', message=f'Created {copy.name}. Original unchanged.', copy=copy.name,
                      candidate_id=candidate_id, changed_vertices=selected.report['changed_vertices'],
                      changed_groups=selected.report['changed_groups'])
        rollback.pop_all()
    return result


def _show(view, comparison):
    report = comparison.report
    i, sample = report['index'], report['sample_index']
    original = comparison.trials[0].positions[sample]
    trial = comparison.trials[i]
    coords = (original, trial.positions[sample]) if trial.positions and i else (original,)
    attachment_check.overlay(view, report['accessory'], coords)


def review(context, action='COMPARE', *, accessory='', candidate_id='', confirm=False) -> dict:
    if (action != 'CREATE' and (candidate_id or confirm)) or (action != 'COMPARE' and accessory):
        raise ValueError('Specify an accessory only for Compare and an exact confirmed ID only for Create.')
    context.evaluated_depsgraph_get()
    view = attachment_check._review
    motion = attachment_check._current(context)
    comparison = view.comparison if view else None
    if comparison and motion['status'] == 'STALE':
        view.comparison = None
        view.batches = ()
        view.signature = ()
        comparison = None
    if action == 'CLEAR':
        if view and comparison:
            view.comparison = None
            if motion.get('samples'):
                attachment_check._focus(view, motion['index'])
        return dict(_NONE)
    if action == 'STATUS':
        if motion['status'] == 'STALE':
            return dict(_STALE)
        return deepcopy(comparison.report if comparison else _NONE)
    if not view or not motion.get('samples'):
        raise ValueError('Run Check Attachments on the intended pose first.')
    if action == 'COMPARE':
        if comparison:
            attachment_check._focus(view, motion['index'])
        comparison = _compare(context, motion, accessory)
        if attachment_check._current(context) is not motion:
            raise ValueError(_STALE['message'])
        view.comparison = comparison
    elif not comparison:
        raise ValueError('Compare bindings first.')
    elif action == 'CREATE':
        if confirm is not True:
            raise ValueError('Confirm creation of an independent corrected copy.')
        result = _create(context, motion, comparison, candidate_id)
        view.comparison = None
        if attachment_check._current(context) is motion:
            attachment_check._focus(view, motion['index'])
        return result
    elif action in ('NEXT', 'PREVIOUS', 'NEXT_SAMPLE', 'PREVIOUS_SAMPLE'):
        report = comparison.report
        key, count = ('sample_index', len(comparison.trials[0].positions)) if action.endswith('_SAMPLE') else ('index', len(comparison.trials))
        report[key] = (report[key] + (1 if action.startswith('NEXT') else -1)) % count
    else:
        raise ValueError('Unknown binding review action.')
    _show(view, comparison)
    return deepcopy(comparison.report)


class EFIT_OT_compare_bindings(bpy.types.Operator):
    bl_idname = 'efit.compare_bindings'
    bl_label = 'Compare Bindings'
    bl_description = 'Compare deform weights for the selected attachment over checked frames and additional midpoints'
    bl_options = {'INTERNAL'}

    action: EnumProperty(items=[(s, s.title(), '') for s in ('COMPARE', 'NEXT', 'PREVIOUS', 'NEXT_SAMPLE', 'PREVIOUS_SAMPLE', 'CLEAR')],
                         options={'SKIP_SAVE'})
    accessory: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            review(context, self.action, accessory=self.accessory)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class EFIT_OT_create_binding_copy(bpy.types.Operator):
    bl_idname = 'efit.create_binding_copy'
    bl_label = 'Create Corrected Copy'
    bl_description = 'Create a separate garment with the reviewed weights. Leave the original and its rig unchanged'
    bl_options = {'UNDO', 'INTERNAL'}

    candidate_id: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title='Create a separate garment with these weights?',
                                                     confirm_text='Create Corrected Copy')

    def execute(self, context):
        try:
            result = review(context, 'CREATE', candidate_id=self.candidate_id, confirm=True)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, result['message'])
        return {'FINISHED'}


def panel(box, context, message, comparison):
    report = comparison.report
    i, j = report['index'], report['sample_index']
    candidates = report['candidates']
    current = candidates[i]
    box.label(text=f"Review Motion · {report['accessory']}")

    def nav(suffix, index, size):
        row = box.row(align=True)
        row.operator('efit.compare_bindings', text='Previous').action = 'PREVIOUS' + suffix
        row.label(text=f'{index + 1} / {size}')
        row.operator('efit.compare_bindings', text='Next').action = 'NEXT' + suffix

    nav('', i, len(candidates))
    box.label(text=f"{current['method'].title()} · {current['outcome'].title()}")
    if not i and len(candidates) > 1:
        message(box, context, 'Original weights. Choose an alternative to compare.')
    else:
        message(box, context, current['reasons'][0] if current['reasons'] else report['message'])
    if current['changed_groups']:
        message(box, context, f"{current['changed_vertices']} vertices · " + ', '.join(current['changed_groups']))
    if current['samples']:
        old, new = candidates[0]['samples'][j], current['samples'][j]
        label = 'Held out' if new['held_out'] else 'Reference' if new['reference'] else 'Frame'
        box.label(text=f"{label} {new['frame']:g} · Original → Trial")
        nav('_SAMPLE', j, len(current['samples']))
        for key, name in (('tracking_error_mm', 'Drift mm'), ('shape_error_mm', 'Edge mm'), ('rotation_error_deg', 'Turn °')):
            box.label(text=f'{name}: {old[key]:.3f} → {new[key]:.3f}')
        box.label(text=f"Reference shift {current['reference_shift_mm']:.4f} mm")
        box.label(text=f"Support {new['support_error_mm']:.3f} mm · Rigid {new['rigid_error_mm']:.3f} mm")
        box.label(text=f"Body {old['contact']} → {new['contact']} · Gap {old['near']} → {new['near']} · Layer {old['interference']} → {new['interference']}")
        message(box, context, 'Orange: Original. Cyan: trial. Samples only.')
    if current['eligible']:
        box.operator('efit.create_binding_copy', icon='DUPLICATE').candidate_id = current['candidate_id']
    box.operator('efit.compare_bindings', text='Close Comparison').action = 'CLEAR'
