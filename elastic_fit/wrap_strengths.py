"""Try the existing Fit Amount control off the live mesh, without publishing a fit."""

from copy import copy
from dataclasses import dataclass

import bpy
import numpy as np

from . import fit_groups, fit_session, geometry, wrap_review
from .constraints import Constraints
from .fit_strategy import PosedFit
from .wrap_choice import choose, status


@dataclass(frozen=True)
class _Amount:
    settings: object
    fit_amount: float

    def __getattr__(self, name):
        return getattr(self.settings, name)


def _trials(context, cloth, preview, measure, original):
    settings = context.scene.efit_props
    # Share the large read-only preparation arrays. Group resolution clears its
    # offset table in place; Preserve-follow also owns a mutable neighbor cache.
    prepared = copy(preview.prepared)
    prepared._offset_arrays = {}
    prepared.set_follow(copy(prepared._preserve_follow))
    prepared.refresh_offset(context, settings.offset)
    weights = fit_groups.prepare_groups(prepared, cloth, settings)
    # Keep the owned Classic smoothing stack, unlike the pre-Fit reference.
    with geometry.temporary_mesh(context, cloth, 'Strength') as staged:
        for amount in (0., .25, .5, .75, 1.):
            if amount == settings.fit_amount:
                continue
            # Refinement can replace the expected pose and correction scores.
            strategy = copy(preview.strategy)
            try:
                local = strategy.evaluate(context, cloth, prepared, _Amount(settings, amount), proximity_weights=weights)
                geometry._set_points(staged.data, local)
                graph = context.evaluated_depsgraph_get()
                if isinstance(strategy, Constraints):
                    # The independent comparison below checks the same regional
                    # margins on the final surface. Do not solve or check twice.
                    geometry.validate_pose(staged, graph, strategy.expected)
                elif isinstance(strategy, PosedFit):
                    strategy.validate(context, staged)
                snapshot = wrap_review._snapshot(staged.evaluated_get(graph))
            except (ValueError, np.linalg.LinAlgError) as exc:
                yield dict(amount=amount, status='REJECTED', comparison=None, error=str(exc), matches_original=None)
                continue
            report = measure(snapshot)
            yield dict(amount=amount, status=status(report), comparison=report, error='',
                       matches_original=np.array_equal(original, snapshot[0]))


def compare(context):
    cloth, preview = fit_session.require_touchup(context, inspect_only=True)
    if isinstance(preview.strategy, fit_session.LocalWrap):
        raise ValueError('Local Wrap uses Minimum Gap instead of Fit Amount. Use Compare Wrap.')
    if preview.touchup is not None:
        raise ValueError('Reset touch-ups before comparing Fit Amount settings.')
    if preview.protected_wrap:
        raise ValueError('Undo the protected starting move before comparing Fit Amount settings.')
    current, measure, original = wrap_review.prepare_comparison(context, cloth, preview)
    trials = list(_trials(context, cloth, preview, measure, original))
    recommendation, amount, reason = choose(current, trials)
    return dict(current_amount=context.scene.efit_props.fit_amount, current=current, trials=trials,
                recommendation=recommendation, amount=amount, reason=reason)


def _draw(layout, result):
    def summary(label, report):
        gap = report['below_gap']
        return f"{label}: {gap if gap is not None else 'unknown'} below gap, {report['crossings']} crossing pairs"

    def option(label, report):
        layout.label(text=summary(label, report['preview']))
        peak = report['deformation']['edge_max_pct']
        peak_text = f'{peak:.1f}%' if peak is not None else 'unknown'
        rims = sum(r['collapsed'] or r['folded'] or r['reduced'] for r in report['openings'])
        layout.label(text=f"{report['crossings']['new_pairs']} new pairs, {rims} flagged rims, max edge change {peak_text}",
                     icon='INFO' if status(report) == 'CLEAR' else 'ERROR')
        if report['incomplete']:
            layout.label(text='Incomplete: ' + report['incomplete'][0])

    layout.label(text=summary('Original', result['current']['original']))
    option(f"Live {result['current_amount']:.1%}", result['current'])
    for row in result['trials']:
        layout.separator()
        if row['comparison'] is None:
            layout.label(text=f"{row['amount']:.0%}: {row['error']}", icon='ERROR')
        else:
            option(f"{row['amount']:.0%}", row['comparison'])
    layout.separator()
    layout.label(text=result['reason'], icon='INFO')
    layout.label(text='Current pose only. After changing Fit Amount, run Compare Wrap again.')
    layout.operator('efit.preview_cancel', text='Keep Original (Cancel Fit)', icon='LOOP_BACK')


class EFIT_OT_compare_strengths(bpy.types.Operator):
    bl_idname = 'efit.compare_strengths'
    bl_label = 'Compare Strengths'
    bl_description = 'Try alternative Fit Amount settings and check each whole wrap without changing Preview'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        try:
            result = compare(context)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not bpy.app.background:
            context.window_manager.popup_menu(lambda menu, ctx: _draw(menu.layout, result), title=self.bl_label)
        return {'FINISHED'}
