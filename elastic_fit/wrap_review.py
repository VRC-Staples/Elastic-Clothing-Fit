"""On-demand, read-only comparison of the two choices at Apply / Cancel."""

from functools import partial

import bpy
import numpy as np

from . import fit_session, geometry, saved_fit, wrap_crossings, wrap_shape
from .constraints import Constraints, DiagnosticGap


def _snapshot(obj):
    points, faces = geometry.world_geometry(obj)
    if not np.isfinite(points).all():
        raise ValueError('Non-finite garment coordinates cannot be compared.')
    polygons = np.empty(len(faces), dtype=np.int32)
    obj.data.loop_triangles.foreach_get('polygon_index', polygons)
    return points, faces, polygons


def _original(context, cloth, preview):
    # Evaluate the coordinates Cancel would restore in today's pose. In particular,
    # do not use the aligned starting position or reuse Preview's quad diagonals.
    with geometry._pose_mesh(context, cloth, 'Compare') as staged:
        geometry._set_points(staged.data, preview.prepared.originals)
        return _snapshot(staged.evaluated_get(context.evaluated_depsgraph_get()))


def _evidence(snapshot, shell, gap, scale, incomplete):
    points, faces, polygons = snapshot
    local = points - points.mean(axis=0)
    tree = geometry.FabricSurface(local, faces).tree
    local *= scale / 1000
    pairs = wrap_crossings.pairs(local, faces, polygons, tree.overlap(tree))
    data: dict = dict(triangles=len(faces), crossings=len(pairs), below_gap=None, contacts=None)
    bad = None
    if shell is not None:
        try:
            findings = gap.assess(shell, points, faces).findings
        except ValueError as exc:
            incomplete.append(str(exc))
        else:
            data.update(below_gap=len(findings), contacts=sum(row.contact for row in findings))
            bad = {int(polygons[row.triangle]) for row in findings}
    return data, pairs, bad


def compare(context):
    cloth, preview = fit_session.require_touchup(context, inspect_only=True)
    current, _, _ = prepare_comparison(context, cloth, preview)
    return current


def prepare_comparison(context, cloth, preview):
    """Measure Original just once. Reuse the same gap, body and source for every trial."""
    settings = context.scene.efit_props
    body = settings.body_obj
    if settings.clothing_obj != cloth or not body or body == cloth or body.type != 'MESH' or body.name not in context.view_layer.objects:
        raise ValueError('Choose the Preview clothing and a separate body in the active view layer.')
    owned = preview.modifiers(cloth)
    if any(m.show_viewport and m.type != 'ARMATURE' and m not in owned for m in cloth.modifiers):
        raise ValueError('Restore the Preview modifiers before comparing garment rows.')
    incomplete = []
    strategy = preview.strategy
    gap = strategy.inspection_gap(cloth, settings) if isinstance(strategy, Constraints) else DiagnosticGap(settings.minimum_clearance)
    source = _original(context, cloth, preview)
    graph = context.evaluated_depsgraph_get()
    if isinstance(strategy, Constraints):
        shell, points, faces = strategy.evaluated(context, cloth)
        polygons = np.empty(len(faces), dtype=np.int32)
        cloth.evaluated_get(graph).data.loop_triangles.foreach_get('polygon_index', polygons)
        current = points, faces, polygons
    else:
        try:
            shell = geometry.body_surface(body.evaluated_get(graph))
        except ValueError as exc:
            shell = None
            incomplete.append(str(exc))
        current = _snapshot(cloth.evaluated_get(graph))
    if len(source[0]) != len(cloth.data.vertices):
        raise ValueError('Cannot compare changed garment topology.')
    scale = context.scene.unit_settings.scale_length * 1000
    old, prior, old_bad = _evidence(source, shell, gap, scale, incomplete)
    measure = partial(_measure, source=source, shell=shell, gap=gap, scale=scale, old=old, prior=prior, old_bad=old_bad,
                      garment=cloth.name, body=body.name, limit=settings.repair_strain,
                      edges=saved_fit._edge_layout(cloth.data).reshape(-1, 2), missing=incomplete)
    return measure(current), measure, source[0]


def _measure(current, *, source, shell, gap, scale, old, prior, old_bad, garment, body, limit, edges, missing):
    if current[0].shape != source[0].shape:
        raise ValueError('Cannot compare changed garment topology.')
    reasons, incomplete = [], missing.copy()
    new, now, new_bad = _evidence(current, shell, gap, scale, incomplete)
    added = now - prior
    crossings = dict(new_pairs=len(added), examples=[list(pair) for pair in sorted(added)[:8]])
    if added:
        reasons.append(f'{len(added)} new crossing polygon pairs.')
    if old_bad is not None and new_bad is not None:
        new['new_gap_polygons'] = len(new_bad - old_bad)
        if new['new_gap_polygons'] or new['below_gap'] > old['below_gap'] or new['contacts'] > old['contacts']:
            reasons.append('New or increased body contact or gap shortfall.')
    before, faces, _ = source
    after = current[0]
    shape = wrap_shape.deformation(before, after, faces, edges, limit, incomplete)
    if shape['over_limit']:
        reasons.append(f"{shape['over_limit']} edges changed by more than {limit:g}%.")
    if shape.get('collapsed') or shape.get('reversed'):
        reasons.append('Collapsed or reversed material triangles.')
    openings = wrap_shape.openings(before, after, faces, scale, limit, incomplete)
    flagged = [row for row in openings if row['collapsed'] or row['folded'] or row['reduced']]
    if flagged:
        reasons.append(f"{len(flagged)} boundaries narrowed, collapsed or folded in projection.")
    return dict(status='REVIEW' if reasons else 'INCOMPLETE' if incomplete else 'NO_REGRESSION',
                original=old, preview=new, crossings=crossings, deformation=shape, openings=openings,
                reasons=reasons, incomplete=list(dict.fromkeys(incomplete)), garment=garment, body=body,
                gap_mm=gap.minimum * scale, group=gap.group, regional_mm=gap.regional * scale if gap.group else None)


def _draw(layout, result):
    old, new = result['original'], result['preview']
    layout.label(text='Original → Preview · current pose only')
    layout.label(text=f"Global gap: {result['gap_mm']:.2f} mm")
    if result['group']:
        layout.label(text=f"{result['group']}: {result['regional_mm']:.2f} mm")
    if None not in (old['below_gap'], new['below_gap']):
        layout.label(text=f"Below gap: {old['below_gap']} → {new['below_gap']} triangles")
        layout.label(text=f"Contact or inside: {old['contacts']} → {new['contacts']}")
    else:
        layout.label(text='Body gap unavailable', icon='ERROR')
    layout.label(text=f"Crossing pairs: {old['crossings']} → {new['crossings']}")
    peak = result['deformation']['edge_max_pct']
    if peak is not None:
        layout.label(text=f'Maximum edge change: {peak:.1f}%')
    for reason in result['reasons']:
        layout.label(text=reason, icon='ERROR')
    worst = max(result['openings'], key=lambda row: row['loss_pct'] or 0., default=None)
    if worst and (worst['loss_pct'] or 0.) > 0:
        layout.label(text=f"Boundary at vertex {worst['seed']}: {worst['original_mm']:.2f} → {worst['preview_mm']:.2f} mm")
    for reason in result['incomplete']:
        layout.label(text=reason, icon='INFO')
    if result['status'] == 'NO_REGRESSION':
        layout.label(text='No regression detected. This is not fit approval.')
    layout.separator()
    layout.operator('efit.preview_cancel', text='Keep Original (Cancel Fit)', icon='LOOP_BACK')


class EFIT_OT_compare_wrap(bpy.types.Operator):
    bl_idname = 'efit.compare_wrap'
    bl_label = 'Compare Wrap'
    bl_description = 'Check the whole Preview against the garment before Fit, including new folds and opening width loss'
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
