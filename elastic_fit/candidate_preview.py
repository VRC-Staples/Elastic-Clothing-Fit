"""Capture a Preview once for disposable trials or independent correction readback."""

from hashlib import sha256
from struct import Struct
from typing import NamedTuple

import numpy as np

from . import candidate_material, deps, fit_session, geometry, pose_check, touchup
from .candidates import Baseline
from .clearance import Surface, geometry_digest
from .constraints import Constraints, DiagnosticGap, pose_rows_match
from .details import _Correction
from .fit_groups import group_indices


def _relationships(cloth, preview, settings):
    strategy, prepared = preview.strategy, preview.prepared
    frozen = np.ones(len(prepared.positions), dtype=bool)
    frozen[prepared.fitted_array] = False
    frozen[list(prepared.preserved_indices)] = False
    pinned = np.flatnonzero(preview.touchup.pinned) if preview.touchup else ()
    seams, together, rigid = (), [], []
    if isinstance(strategy, Constraints):
        seams = strategy.linked[:strategy.seam_count]
        together.extend(strategy.linked[strategy.seam_count:])
        for current, expected, groups in ((settings.seam_group, strategy.seam_name, seams),
                                          (settings.rigid_group, strategy.rigid_name, together)):
            if current != expected or set(group_indices(cloth, current)) != {v for rows in groups for v in rows}:
                raise ValueError('Construction membership changed since preparation.')
    for name, (indices, anchor, _) in getattr(strategy, 'bindings', {}).items():
        if not np.array_equal(group_indices(cloth, name), indices):
            raise ValueError('Keep Shape membership changed since preparation.')
        # A correction cannot detach the detail from its bound anchor. The
        # initial placement itself may already have rotated the detail.
        rigid.append(np.append(indices, anchor))
    for ring in getattr(strategy, 'rings', ()):
        # The fringe receives a fade, not a rigid lock. Never rediscover
        # contacts from the candidate or merge pieces by distance.
        rigid.append(ring.locked)
    return dict(frozen=np.flatnonzero(frozen), pinned=pinned, preserved=prepared.preserved_indices,
                seams=seams, together=together, rigid=rigid)


def _propose(context, preview, base, shell, operation, delta, vertex, radius, strength):
    points, faces = base.points, base.faces
    if operation == 'IDENTITY':
        return points
    if operation == 'TRANSLATE':
        if np.shape(delta) != (3,) or not np.isfinite(delta).all():
            raise ValueError('Use three finite world-space displacements.')
        result = points.copy()
        result[list(base.allowed)] += delta
        return result
    if operation == 'REPAIR':
        fixed = np.ones(len(points), dtype=bool)
        fixed[list(base.allowed)] = False
        rules = base.construction
        fixed[list(rules.frozen + rules.preserved + rules.pinned)] = True
        linked = [np.asarray(rows) for rows in rules.seams + rules.together + rules.rigid]
        return shell.repair(points, faces, base.margins, fixed=fixed, linked=linked)
    if operation not in ('OUT', 'RELAX') or not preview.can_touch_up:
        raise ValueError('Use a Touch Up compatible Preview for OUT or RELAX.')
    if not isinstance(vertex, (int, np.integer)) or not 0 <= vertex < len(points) or not all(
            x is not None and 0 < x <= touchup._MAX_DISTANCE for x in (radius, strength)):
        raise ValueError('Choose a vertex and positive finite brush distances in meters.')
    scale = context.scene.unit_settings.scale_length
    patch = touchup._patch(points, faces, vertex, radius / scale)
    state = preview.touchup or touchup._Touchup(points, np.zeros(len(points), dtype=bool))
    rows, moved = touchup._move(preview.strategy, operation, vertex, radius / scale, strength / scale, state, points, patch, None)
    result = points.copy()
    result[rows] = moved
    return result


def _screen(shell, base, actual, local):
    # Observe only the existing clipping predicate, not its search or commit.
    before = geometry.ClippingScreen(base.points - shell.origin, base.faces, shell.nearest)
    after = geometry.ClippingScreen(actual - shell.origin, base.faces, shell.nearest)
    return dict(before=before.score, after=after.score, improves=_Correction(local, actual, after).improves(before.score),
                scope='Classic crossing and sampled depth score only; not a full Reduce Clipping decision.')


def _scope(cloth, preview, p, rules):
    """Restrict expansion to the fitted rows. Preparation, not proximity, owns membership."""
    from .pipeline import _efit_classify_vertices

    prepared, strategy = preview.prepared, preview.strategy
    preserve = p.preserve_group if p.fit_mode != 'EXCLUSIVE' else ''
    if preserve != strategy.preserve_name or (preserve and not cloth.vertex_groups.get(preserve)):
        raise ValueError('Restore the prepared Preserve group.')
    fitted, protected, _, _ = _efit_classify_vertices(cloth, p, bool(preserve), preserve)
    # In Exclusive mode the complement is frozen, not Preserve-follow.
    # Compare against the same prepared partition used by the verifier.
    expected = rules['frozen'] if p.fit_mode == 'EXCLUSIVE' else rules['preserved']
    if set(fitted) != prepared.fitted_set or set(protected) != set(expected):
        raise ValueError('Fitted or protected membership changed since preparation.')
    if p.fit_solver == 'CLASSIC' and p.fit_mode == 'FULL':
        if {row.group_name for row in p.detail_groups} != set(getattr(strategy, 'bindings', {})):
            raise ValueError('Restore the prepared Keep Shape groups.')
        if p.correction_group:
            selected = set(group_indices(cloth, p.correction_group))
            mask = getattr(strategy, 'movable', None)
            if mask is None or not set(np.flatnonzero(mask)).issubset(selected):
                raise ValueError('Restore the prepared correction mask.')
            fitted = np.flatnonzero(mask)
        elif getattr(strategy, 'automatic', False):
            fitted = np.flatnonzero(strategy.interior)
        elif getattr(strategy, 'movable', None) is not None:
            raise ValueError('Restore the prepared correction group.')
    if p.fit_mode == 'FULL':
        pieces = {i for ring in getattr(strategy, 'rings', ()) for i in ring.rows[:ring.piece_count]}
        if p.ring_group != getattr(strategy, 'ring_name', '') or pieces != set(group_indices(cloth, p.ring_group)):
            raise ValueError('Restore the prepared Keep Shape & Attachments group.')
    return fitted


def _check_rest(base, rest, previous, final, report):
    rows = report.get('changed_vertices')
    if not rows or report['outcome'] == 'REJECTED':
        return
    faces = base.faces[np.isin(base.faces, rows).any(axis=1)]

    def lengths(values):
        tri = values[faces]
        return np.linalg.norm(tri - tri[:, [1, 2, 0]], axis=2)

    original, before, after = map(lengths, (rest, previous, final))
    if (abs(after - before) > base.edge_limit * before + base.tolerance).any() or (
            abs(after - original) > np.maximum(abs(before - original), base.edge_limit * original) + base.tolerance).any():
        report.update(outcome='REJECTED', reasons=['Editable rest edge exceeds the step or cumulative change limit.'])


def _binding(cloth, base, pose, rest, local, trial, actual, report, sample, shell):
    binding = dict(sample, rest_candidate_id=geometry_digest(geometry.world_coordinates(cloth, trial)))
    report['binding'] = binding
    if not report.get('candidate_id'):
        return
    if pose is not None:
        for name, values in (('before', local), ('after', trial)):
            shape = candidate_material.measure(rest, geometry.world_coordinates(cloth, values), base.faces, tolerance=base.tolerance)
            binding[name] = dict(max_edge_change=shape.max_edge_change, max_stretch=shape.max_stretch,
                                 collapsed=shape.collapsed, reversed=shape.reversed, uncertain=shape.uncertain)
        before, after = binding['before'], binding['after']
        if any(set(after[key]) - set(before[key]) for key in ('collapsed', 'reversed')):
            report.update(outcome='REJECTED', reasons=['New damage on the editable rest mesh.'])
        elif set(after['uncertain']) - set(before['uncertain']) and report['outcome'] != 'REJECTED':
            report.update(outcome='INCONCLUSIVE', reasons=['Cannot establish rest orientation.'])
    report['clipping_score'] = _screen(shell, base, actual, trial)


def evaluate_preview(context, operation, target, *, delta=None, vertex=None, radius=None, strength=None):
    """Evaluate one isolated operation. Never call a fit setter or publish inspection state."""
    params = {k: v for k, v in dict(delta=delta, vertex=vertex, radius=radius, strength=strength).items() if v is not None}
    return _run(context, target, operation, params)


def generate_preview(context, target, *, budget=7, revision=None):
    """One scratch context and a fresh baseline for each explicit target request."""
    return _run(context, target, None, dict(budget=budget, revision=revision))


def capture_review(context, target, revision):
    """Keep the originating baseline with the measurements only during review preparation."""
    return _run(context, target, None, dict(revision=revision), capture=True)


# Include actual memberships, not only group names or the union of allowed rows.
_WEIGHT = Struct('<IIf')
_CONTROLS = ('start_alignment sleeve_reach sleeve_fullness alignment_y alignment_z expand_xy expand_direction expand_area '
             'expand_group fit_solver minimum_clearance auto_correct_clipping correction_group clearance_group region_clearance '
             'rigid_group seam_group repair_strain fit_mode fit_amount offset proxy_triangles preserve_uvs use_proxy_hull '
             'smooth_factor smooth_iterations post_laplacian laplacian_factor laplacian_iterations ring_group preserve_group '
             'follow_strength disp_smooth_passes disp_smooth_threshold disp_smooth_min disp_smooth_max follow_neighbors '
             'use_proximity_falloff proximity_mode proximity_start proximity_end proximity_curve use_proximity_group_tuning').split()


def environment(context, cloth, body):
    """Identity of the inputs a correction must not change, excluding the edited coordinates."""
    p = context.scene.efit_props
    weights = sha256()
    if cloth.vertex_groups:
        for vertex in cloth.data.vertices:
            for item in vertex.groups:
                weights.update(_WEIGHT.pack(vertex.index, item.group, item.weight))
    rigs = []
    for mod in geometry.active_armatures(cloth):
        rig = mod.object.evaluated_get(context.evaluated_depsgraph_get())
        rigs.append((mod.object.session_uid, mod.object.data.session_uid, mod.vertex_group, mod.invert_vertex_group,
                     mod.use_vertex_groups, mod.use_bone_envelopes, mod.use_deform_preserve_volume, mod.use_multi_modifier,
                     geometry_digest(np.asarray(rig.matrix_world), np.asarray([b.matrix for b in rig.pose.bones])),
                     tuple((b.name, b.use_deform, b.bbone_segments) for b in rig.data.bones)))
    identity = (
        context.scene.session_uid, context.view_layer.as_pointer(), context.scene.frame_current_final,
        context.scene.unit_settings.scale_length, cloth.session_uid, cloth.data.session_uid, p.body_obj.session_uid,
        p.body_obj.data.session_uid, geometry_digest(*body, np.asarray(cloth.matrix_world), np.asarray(p.body_obj.matrix_world)),
        tuple(getattr(p, key) for key in _CONTROLS), tuple((g.group_name, g.detail_gap) for g in p.detail_groups),
        tuple((g.group_name, g.influence) for g in p.exclusive_groups), tuple((g.group_name, g.influence) for g in p.offset_groups),
        tuple((g.group_name, g.proximity_mode, g.proximity_start, g.proximity_end, g.proximity_curve) for g in p.proximity_groups),
        tuple(g.name for g in cloth.vertex_groups), weights.hexdigest(), tuple(rigs),
    )
    return sha256(repr(identity).encode()).hexdigest()


class Snapshot(NamedTuple):
    cloth: object
    preview: object
    base: Baseline
    shell: Surface
    local: np.ndarray
    rest: np.ndarray
    previous_rest: np.ndarray | None
    sample: dict
    environment: str

    def annotate(self, trial, actual, report):
        pose = self.preview.prepared.pose
        _binding(self.cloth, self.base, pose, self.rest, self.local, trial, actual, report, self.sample, self.shell)
        if self.previous_rest is not None and report.get('candidate_id'):
            _check_rest(self.base, self.rest, self.previous_rest, geometry.world_coordinates(self.cloth, trial), report)
        missing = self.sample['missing_source_weights']
        if not set(missing).isdisjoint(report.get('changed_vertices', ())) and report['outcome'] != 'REJECTED':
            report.update(outcome='INCONCLUSIVE', reasons=['Moved rows lack source deform weights.'])


def snapshot(context, target, operation=None):
    cloth, preview = fit_session.require_touchup(context, inspect_only=True)
    if preview.protected_wrap:
        raise ValueError('Undo the protected starting move before comparing other corrections.')
    p = context.scene.efit_props
    if cloth != p.clothing_obj or not p.body_obj or p.body_obj == cloth or p.body_obj.type != 'MESH':
        raise ValueError('Restore the Preview meshes.')
    graph = context.evaluated_depsgraph_get()
    obj = cloth.evaluated_get(graph)
    if not pose_rows_match(obj):
        raise ValueError('Cannot map this modifier stack to the editable garment. Only Armature is supported.')
    strategy, prepared = preview.strategy, preview.prepared
    if isinstance(strategy, Constraints):
        gap = strategy.inspection_gap(cloth, p)
        if p.body_obj.as_pointer() != strategy.body_id or p.body_obj.name not in context.view_layer.objects:
            raise ValueError('Restore the Constrained body.')
        points, faces = geometry.validate_pose(cloth, graph, strategy.expected)
    else:
        if p.fit_solver != 'CLASSIC':
            raise ValueError('Restore the Classic Preview settings.')
        gap = DiagnosticGap(p.minimum_clearance)
        points, faces = geometry.world_geometry(obj)
    body = geometry.body_geometry(p.body_obj.evaluated_get(graph))
    target = tuple(target)
    if not target or any(not isinstance(i, (int, np.integer)) or isinstance(i, bool) or not 0 <= i < len(faces) for i in target):
        raise ValueError('Choose evaluated triangle indices from this Preview.')
    pose = prepared.pose
    rigs = geometry.active_armatures(obj)
    if bool(rigs) != (pose is not None) or not np.array_equal(faces, geometry.triangles(cloth.data)):
        raise ValueError('The armature or tessellation changed the source correspondence.')
    symptoms = []
    missing = tuple(pose_check._missing_weights(cloth, rigs, symptoms)) if rigs else ()
    local = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
    original = geometry.world_coordinates(cloth, prepared.originals if pose is None else pose.positions)
    start = geometry.world_coordinates(cloth, prepared.positions)
    rest = geometry.world_coordinates(cloth, prepared.originals)
    context_id = (p.fit_solver, context.scene.frame_current_final, context.scene.unit_settings.scale_length,
                  geometry_digest(rest, local, np.asarray(cloth.matrix_world)), tuple(m.object.name for m in rigs), missing)
    rules = _relationships(cloth, preview, p)
    inputs = ''
    if operation is None:
        if len(set(target)) != len(target):
            raise ValueError('Choose distinct target triangles.')
        allowed = _scope(cloth, preview, p, rules)
        inputs = environment(context, cloth, body)
        # A cancelled Preview can be restarted on the same mesh at the same
        # Python address. The persisted recovery marker is unique per Fit.
        context_id += (preview.layout._key, preview.mesh_identity, preview.correction_epoch, inputs,
                       geometry_digest(pose.inverse) if pose is not None else None)
    else:
        allowed = np.unique(faces[list(target)])
    base = Baseline(*body, points, faces, minimum=gap.minimum, group=gap.group, region=gap.members, regional=gap.regional,
                    maximum=p.inspection_max_gap, target=target, allowed=allowed,
                    original=original, prepared=start, edge_limit=p.repair_strain / 100, tolerance=1e-7,
                    context=repr(context_id), close_pairs=deps.contact_backend(), **rules)
    shell = Surface(*body)
    sample = dict(sample='current evaluated Preview', frame=context.scene.frame_current_final,
                  armatures=len(rigs), missing_source_weights=missing, observations=symptoms,
                  rest_geometry_id=geometry_digest(rest),
                  reference='Original evaluated in the fitting pose; rest material measured separately.')
    previous_rest = geometry.world_coordinates(cloth, local) if operation is None and rigs else None
    return Snapshot(cloth, preview, base, shell, local, rest, previous_rest, sample, inputs)


def _run(context, target, operation, params, *, capture=False):
    from . import proposals
    try:
        source = snapshot(context, target, operation)
        cloth, preview, base, shell, local, rest, _, sample, _ = source
        points, faces, pose = base.points, base.faces, preview.prepared.pose
        with geometry.correction_trials(context, cloth, faces, pose) as evaluate:
            def readback(proposed):
                if np.array_equal(proposed, points):
                    trial, actual, final_faces = local, points, faces
                else:
                    trial, actual, final_faces = evaluate(local, proposed - points)
                    if not np.allclose(actual, proposed, atol=1e-6, rtol=0):
                        raise ValueError('The evaluated rig or storage precision did not reproduce the trial.')

                def annotate(report):
                    if operation is not None:
                        _binding(cloth, base, pose, rest, local, trial, actual, report, sample, shell)
                        return
                    source.annotate(trial, actual, report)
                    if capture and report['outcome'] == 'ACCEPTABLE':
                        # Keep precisely the float32 rows that produced the reviewed pose.
                        # Inverting its rounded world coordinates again can pick a different edit.
                        rows = report['changed_vertices']
                        changed = np.flatnonzero(np.any(local.view(np.uint32) != trial.view(np.uint32), axis=1))
                        if np.array_equal(changed, rows):
                            report['_editable'] = trial[rows]

                return actual, final_faces, annotate

            if operation is None:
                generated = proposals.generate(base, readback=readback, repair=shell.repair, **params)
                return (base, generated) if capture else generated
            proposed = _propose(context, preview, base, shell, operation, *(params.get(k) for k in ('delta', 'vertex', 'radius', 'strength')))
            actual, final_faces, annotate = readback(proposed)
            report = base.evaluate(actual, final_faces, operation=operation, parameters=params, revision=base.revision)
            annotate(report)
            return report
    except (ValueError, RuntimeError, FloatingPointError, np.linalg.LinAlgError) as exc:
        if capture:
            raise ValueError(str(exc)) from exc
        if operation is None:
            return proposals.unavailable(exc)
        return dict(operation=operation, outcome='INCONCLUSIVE', reasons=[str(exc)])
