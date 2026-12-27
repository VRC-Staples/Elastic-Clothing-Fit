"""Review one transverse starting-position edit, then use that exact edit once."""

from copy import deepcopy
from dataclasses import dataclass, replace
from uuid import uuid4
from weakref import ref

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
import numpy as np

from . import candidate_apply, candidate_material, candidate_path, fit_session, geometry, opening_check, opening_wrap, saved_fit
from .attachments import bind, require_separation
from .clearance import RepairRejected, check_deformation, geometry_digest
from .opening_loops import require_fabric_fans
from .opening_metrics import measure
from .opening_motion import propose, transverse


@dataclass(frozen=True)
class _Move:
    report: dict
    stamp: tuple
    rows: np.ndarray
    positions: np.ndarray
    expected: str
    wrap: opening_wrap.ProtectedWrap | None


_STALE = 'Opening move expired. Refresh Check Placement and review again.'


def available(context, result):
    if not result or 'section' in result or result['status'] != 'PLACEMENT_FAILED' or result['issues'] not in (['outside'], ['crossing']):
        return False
    p = context.scene.efit_props
    live = fit_session.current(context)
    return bool(live and live[1].can_place and not (live[1].correcting or live[1].recovery_error or live[1].protected_wrap)
                and context.mode == 'OBJECT' and p.fit_mode == 'FULL' and p.fit_solver == 'CLASSIC'
                and p.start_alignment == 'MANUAL' and p.show_start_position)


def current(context):
    pair = opening_check._pair
    if pair and pair.move and available(context, opening_check.current(context)):
        return pair.move.report
    return None


def _dismiss(pair):
    if pair and pair.move:
        pair.move, pair.move_batches = None, ()
        opening_check._redraw()


def _sample(context, pair):
    # Recheck group membership, row mapping and geometry even when Blender
    # hasn't delivered a depsgraph notification yet. Never rebind a selection.
    result = opening_check._read(context, context.evaluated_depsgraph_get(), replace(pair))
    if isinstance(result, dict):
        raise ValueError(_STALE)
    return result[0]


def _guard(start, end, faces, tolerance):
    try:
        check_deformation(start[faces], end[faces], .2)
    except RepairRejected as exc:
        raise ValueError('This move would fold or stretch the fabric. Increase Reach or drag manually.') from exc
    material = candidate_material.measure(start, end, faces, tolerance=tolerance)
    if (material.collapsed or material.uncertain or material.reversed or material.min_stretch < .8 or material.max_stretch > 1.2):
        raise ValueError('Cannot preserve the fabric shape. Increase Reach or drag manually.')
    path = candidate_path.screen(start, end, faces, tolerance=tolerance)
    if path['blocked'] or path['uncertain']:
        raise ValueError('A layer blocks this move or separation is uncertain. Inspect the garment layers.')
    return material.max_edge_change


def _review(context, pair, cloth, preview, reach, protect_wrap, fixed_group, outside_mm, attachments):
    before = pair.report
    metrics = before['measurements']
    delta = transverse(metrics['opening_center_mm'], metrics['target_center_mm'], metrics['target_axis'])
    _, ring, scale, options = pair.sample
    rim = before['opening_rows']
    world, faces = geometry.world_geometry(cloth.evaluated_get(context.evaluated_depsgraph_get()))
    mesh = cloth.data
    edges = saved_fit._edge_layout(mesh).reshape(-1, 2)
    # Loose wires do not establish a fabric connection.
    loose = np.empty(len(edges), dtype=bool)
    mesh.edges.foreach_get('is_loose', loose)
    if loose.any():
        edges = edges[~loose]
    rows, gain = propose(world, edges, rim, delta / scale, reach / scale)
    require_fabric_fans(faces, rows, len(world))
    if len(preview.prepared.fitted_array) != len(world):
        raise ValueError('Use a full fit without protected vertices.')
    start = preview.prepared.positions if preview.moved_start is None else preview.moved_start
    placed = start.copy()
    inverse = np.asarray(cloth.matrix_world.to_3x3().inverted()).T
    placed[rows] += gain[:, None] * (delta / scale @ inverse)
    fixed = opening_wrap.fixed_rows(cloth, fixed_group, faces, rows) if protect_wrap else None
    bindings = bind(cloth, attachments, faces, rows, fixed) if attachments else ()
    if bindings:
        # Use the same unmodified support geometry for every declaration.
        # A stationary patch does not exempt its accessory from the outside cap.
        moved = [rows]
        proposed = geometry.world_coordinates(cloth, placed)
        for item in bindings:
            if np.intersect1d(item.patch, rows, assume_unique=True).size:
                placed[item.rows] += (item.target(world, proposed) - world[item.rows]) @ inverse
                moved.append(item.rows)
        if len(moved) > 1:
            rows = np.sort(np.concatenate(moved))
    pose = preview.prepared.pose
    local = geometry.coordinate_buffer(mesh.vertices).reshape(-1, 3)
    stamp = candidate_apply.read_stamp(context, cloth, local, world, faces)
    trial = (pose.unpose(placed) if pose else placed).astype(np.float32, copy=False)
    with geometry.correction_trials(context, cloth, faces, pose) as evaluate:
        _, final, tessellation = evaluate(trial)
    if not np.array_equal(faces, tessellation):
        raise ValueError('The move changes triangulation. Inspect the fabric and move it manually.')
    if not np.allclose(final, geometry.world_coordinates(cloth, placed), atol=1e-7, rtol=0):
        raise ValueError('The rig cannot reproduce this opening move.')
    after = measure(final[rim] * scale, ring * scale, **options)
    if after['status'] != 'VERIFIED':
        raise ValueError('Centering alone cannot verify the declared opening. Check the size, angle and station.')
    tolerance = metrics['uncertainty_mm'] / scale
    if bindings:
        require_separation(world, faces, bindings, tolerance)
        require_separation(final, faces, bindings, tolerance)
    edge = _guard(world, final, faces, tolerance)
    if pose:
        _guard(geometry.world_coordinates(cloth, local), geometry.world_coordinates(cloth, trial), faces, tolerance)
    wrap = None
    if protect_wrap:
        wrap = opening_wrap.review(context, cloth, preview, pair, start=start, placed=placed, world=world, local_start=local, trial=trial,
                                   final=final, faces=faces, moved=rows, environment=stamp[0],
                                   fixed_group=fixed_group, fixed=fixed, outside_mm=outside_mm, bindings=bindings)
        if bindings:
            require_separation(wrap.strategy.expected, faces, bindings, tolerance)
        _guard(final, wrap.strategy.expected, faces, tolerance)
        if pose:
            _guard(geometry.world_coordinates(cloth, trial), geometry.world_coordinates(cloth, wrap.local), faces, tolerance)
    if pair is not opening_check._pair or opening_check.current(context) is not before:
        raise ValueError(_STALE)
    report = dict(active=True, move_id=uuid4().hex, reach_mm=float(reach), delta_mm=delta.tolist(), moved=len(rows),
                  before=before, after=after, max_edge_change=edge)
    if not bpy.app.background:
        pair.move_batches = opening_check._batches(final[rim])
    if wrap:
        report['wrap'] = wrap.report
    pair.move = _Move(report, stamp, rows, placed[rows], geometry_digest(trial, final, faces), wrap)
    opening_check._redraw()
    return deepcopy(report)


def _use(context, pair, cloth, preview, move):
    local = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
    world, faces = geometry.world_geometry(cloth.evaluated_get(context.evaluated_depsgraph_get()))
    if candidate_apply.read_stamp(context, cloth, local, world, faces) != move.stamp or pair.move is not move:
        raise ValueError(_STALE)
    placed = (preview.prepared.positions if preview.moved_start is None else preview.moved_start).copy()
    placed[move.rows] = move.positions

    def verify():
        actual = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
        points, triangles = geometry.world_geometry(cloth.evaluated_get(context.evaluated_depsgraph_get()))
        if geometry_digest(actual, points, triangles) != move.expected or _sample(context, pair)['status'] != 'VERIFIED':
            raise ValueError('The live mesh did not match the review. Restored the starting position.')

    _dismiss(pair)
    preview.correcting = True
    try:
        preview.place(context, cloth, placed, rows=move.rows, verify=verify)
    finally:
        preview.correcting = False
    # The history entry owns these indices. Undo, Reset and retirement must
    # not leave an independently usable copy of their identity.
    pair.placed_rows = ref(move.rows)
    if move.wrap:
        preview.protected_wrap = move.wrap
        preview.preparation = move.wrap.preparation
        preview.prepared = preview.preparation.prepared
        preview.strategy = move.wrap.strategy
        preview.moved_start = None
    report = opening_check.placement(context, 'REFRESH')
    return dict(active=False, used=True, move_id=move.report['move_id'], placement=report, undo_steps=len(preview.placement_history))


def position(context, action, *, reach_mm=None, move_id='', protect_wrap=False, fixed_group='', outside_mm=0., attachments=()) -> dict:
    if (not isinstance(attachments, (tuple, list)) or (attachments and not protect_wrap)
            or any(not isinstance(row, (tuple, list)) or len(row) != 2
                   or any(not isinstance(name, str) or not name.strip() or '\0' in name for name in row) for row in attachments)):
        raise ValueError('Use Protect Wrap and choose both an Accessory and a Support group for each attachment.')
    if (not isinstance(protect_wrap, bool) or not isinstance(fixed_group, str)
            or type(outside_mm) not in (int, float) or not 0 <= outside_mm < np.inf
            or (protect_wrap and action != 'REVIEW') or ((fixed_group or outside_mm) and not protect_wrap)):
        raise ValueError('Use Protect Wrap only on Review, with an optional Fixed Group and nonnegative Max Outside Move.')
    if (action not in ('REVIEW', 'USE', 'STATUS', 'DISMISS') or (action == 'REVIEW') != (reach_mm is not None)
            or (action == 'USE') != bool(move_id) or not isinstance(move_id, str)
            or (reach_mm is not None and (type(reach_mm) not in (int, float) or not 0 < reach_mm < np.inf))):
        raise ValueError('Specify only a positive Reach for Review, or the reviewed move ID for Use.')
    context.evaluated_depsgraph_get()
    pair = opening_check._pair
    if action == 'DISMISS':
        _dismiss(pair)
        return dict(active=False)
    if action == 'STATUS':
        return deepcopy(current(context)) or dict(active=False)
    if action == 'USE' and (not current(context) or pair.move.report['move_id'] != move_id):
        raise ValueError(_STALE)
    if action == 'REVIEW':
        _dismiss(pair)
    if not available(context, opening_check.current(context)):
        raise ValueError('Check a misplaced opening and a target loop in Full Classic, Manual, Show Starting Position.')
    p = context.scene.efit_props
    if p.seam_group or p.rigid_group or p.ring_group or p.detail_groups or p.preserve_group:
        raise ValueError('Protected or linked fabric needs manual placement.')
    cloth, preview = fit_session.require_touchup(context)
    preview.require_layout(cloth.data, live=True, restore_uvs=True)
    before = _sample(context, pair)
    if not available(context, opening_check.current(context)) or before.get('revision') != pair.report.get('revision'):
        raise ValueError(_STALE)
    if action == 'REVIEW':
        return _review(context, pair, cloth, preview, reach_mm, protect_wrap, fixed_group, outside_mm, attachments)
    if pair.move is None or pair.move.report['move_id'] != move_id:
        raise ValueError(_STALE)
    return _use(context, pair, cloth, preview, pair.move)


class EFitOpeningAttachment(bpy.types.PropertyGroup):
    accessory: StringProperty(name='Accessory', description='One complete separate rigid piece')
    support: StringProperty(name='Support', description='Connected fabric patch that carries this accessory')


def resize_pairs(operator, context):
    limit = len(context.scene.efit_props.clothing_obj.data.vertices) // 6
    if operator.attachment_count > limit:
        operator.attachment_count = limit
    if operator.attachment_count == len(operator.attachments):
        return False
    while len(operator.attachments) < operator.attachment_count:
        operator.attachments.add()
    while len(operator.attachments) > operator.attachment_count:
        operator.attachments.remove(len(operator.attachments) - 1)
    return True


def draw_pairs(operator, cloth):
    operator.layout.prop(operator, 'attachment_count')
    for pair in operator.attachments:
        box = operator.layout.box()
        box.prop_search(pair, 'accessory', cloth, 'vertex_groups')
        box.prop_search(pair, 'support', cloth, 'vertex_groups')


class EFIT_OT_position_opening(bpy.types.Operator):
    bl_idname = 'efit.position_opening'
    bl_label = 'Review Opening Move'
    bl_description = 'Center the rim across the declared section without sliding along the limb. Use Starting Move edits only the starting fabric'
    bl_options = {'INTERNAL'}

    action: EnumProperty(items=[(k, label, '') for k, label in (('REVIEW', 'Review'), ('USE', 'Use Starting Move'),
                                ('STATUS', 'Status'), ('DISMISS', 'Dismiss'))], options={'SKIP_SAVE'})
    reach_mm: FloatProperty(name='Reach (mm)', min=0., default=300., options={'SKIP_SAVE'},
                            description='Distance along fabric edges. The inner 40% moves with the rim, then movement fades to zero')
    move_id: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    protect_wrap: BoolProperty(name='Protect Wrap', options={'SKIP_SAVE'},
                               description='Hold the translated opening in place and compare wrapped results before Use')
    fixed_group: StringProperty(name='Fixed Group', options={'SKIP_SAVE'},
                               description='Keep complete independent pieces stationary, not attachments or part of a panel')
    attachment_count: IntProperty(name='Attachments', min=0, soft_max=8, options={'SKIP_SAVE'},
                                  description='Number of separate pieces to carry with declared fabric patches')
    attachments: CollectionProperty(type=EFitOpeningAttachment, options={'SKIP_SAVE'})
    outside_mm: FloatProperty(name='Max Outside Move (mm)', min=0., options={'SKIP_SAVE'},
                              description='Limit wrapping displacement outside the starting edit. Zero skips this limit')

    def invoke(self, context, event):
        if self.action == 'REVIEW':
            return context.window_manager.invoke_props_dialog(self, width=360)
        if self.action == 'USE':
            return context.window_manager.invoke_confirm(self, event, title='Use this starting move?', confirm_text='Use Starting Move')
        return self.execute(context)

    check = resize_pairs

    def draw(self, context):
        self.layout.prop(self, 'reach_mm')
        self.layout.label(text='Move across the limb, not along it.')
        self.layout.prop(self, 'protect_wrap')
        if self.protect_wrap:
            cloth = context.scene.efit_props.clothing_obj
            self.layout.prop_search(self, 'fixed_group', cloth, 'vertex_groups')
            draw_pairs(self, cloth)
            self.layout.prop(self, 'outside_mm')
            self.layout.label(text='Hold the rim and optional separate pieces.')
            self.layout.label(text='Zero skips the outside limit. No motion test.')
        else:
            self.layout.label(text='Review only. No body clearance check.')

    def execute(self, context):
        try:
            if self.protect_wrap and self.attachment_count != len(self.attachments):
                raise ValueError('Choose an Accessory and Support for every attachment.')
            result = position(context, self.action, reach_mm=self.reach_mm if self.action == 'REVIEW' else None, move_id=self.move_id,
                              protect_wrap=self.protect_wrap, fixed_group=self.fixed_group if self.protect_wrap else '',
                              outside_mm=self.outside_mm if self.protect_wrap else 0.,
                              attachments=[(a.accessory, a.support) for a in self.attachments] if self.protect_wrap else ())
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if result.get('used'):
            self.report({'INFO'}, 'Starting move used. Choose Show Fit to wrap and check placement again.')
        return {'FINISHED'}
