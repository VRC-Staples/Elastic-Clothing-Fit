"""Opt-in, one-move Classic wrap. Never infer attachments from proximity."""

from dataclasses import dataclass

import numpy as np

from . import candidate_apply, fit_session, geometry, saved_fit
from .clearance import geometry_digest
from .details import RigidDetails
from .fit_groups import group_indices
from .opening_metrics import measure
from .pipeline import FitPreparation


@dataclass(frozen=True)
class ProtectedWrap:
    preparation: FitPreparation
    strategy: RigidDetails
    local: np.ndarray
    environment: str
    starting_id: str
    wrapped_id: str
    target_group: str
    target_rows: tuple
    target_layout: str
    report: dict

    def require(self, context, cloth, *, starting):
        """Approval covers one exact editable and evaluated result, including the rig."""
        p = context.scene.efit_props
        body = p.body_obj
        stale = 'Protected wrap changed. Restore the reviewed inputs, undo the starting move or cancel.'
        if (p.clothing_obj != cloth or not body or body.type != 'MESH' or body.data.is_editmode
                or any(m.type != 'ARMATURE' for m in cloth.modifiers)
                or saved_fit._topology(body.data) != self.target_layout
                or (self.target_group and tuple(group_indices(body, self.target_group)) != self.target_rows)):
            raise ValueError(stale)
        graph = context.evaluated_depsgraph_get()
        local = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
        world, faces = geometry.world_geometry(cloth.evaluated_get(graph))
        expected = self.starting_id if starting else self.wrapped_id
        if candidate_apply.read_stamp(context, cloth, local, world, faces) != (self.environment, expected):
            raise ValueError(stale)


def fixed_rows(cloth, group, faces, moved):
    rows = group_indices(cloth, group)
    if len(rows):
        mask = np.zeros(len(cloth.data.vertices), dtype=bool)
        mask[rows] = True
        selected = mask[faces]
        if (mask[moved].any() or np.any(selected.any(axis=1) != selected.all(axis=1))
                or not np.isin(rows, faces).all()):
            raise ValueError('Fixed Group must contain complete separate mesh pieces outside the starting move.')
    return rows


def review(context, cloth, preview, pair, *, start, placed, world, local_start, trial, final, faces, moved, environment,
           fixed_group, fixed, outside_mm, bindings):
    """Compute both controls off the live mesh using identical Classic preparation."""
    p = context.scene.efit_props
    rim = pair.report['opening_rows']
    _, section, scale, options = pair.sample
    outside = np.ones(len(world), dtype=bool)
    outside[moved] = False
    if not np.array_equal(local_start[outside], trial[outside]) or not np.array_equal(world[outside], final[outside]):
        raise ValueError('The rig moved fabric outside the starting move.')

    def evidence(points, source):
        assessed = measure(points[rim] * scale, section * scale, **options)
        distance = np.linalg.norm(points - source, axis=1) * scale
        if not np.isfinite(distance).all():
            raise ValueError('Cannot measure the wrapped garment.')
        return dict(status=assessed['status'], width_mm=assessed['measurements'].get('width_mm'),
                    fixed_max_mm=float(distance[fixed].max()) if len(fixed) else None,
                    outside_max_mm=float(distance[outside].max()) if outside.any() else None)

    def wrap(positions):
        prep, strategy, coordinates = fit_session.wrap_from(context, cloth, preview.prepared, positions, p)
        if not isinstance(strategy, RigidDetails):
            raise ValueError('Protect Wrap needs Full Classic with Manual placement.')
        return prep, strategy, coordinates

    # Both ordinary results are observations, never fallbacks for a failed guard.
    original = evidence(wrap(start)[1].expected, world)
    prep, strategy, local = wrap(placed)
    ordinary = strategy.expected
    classic = evidence(ordinary, final)
    held = np.concatenate((rim, fixed))
    local[held] = trial[held]
    with geometry.correction_trials(context, cloth, faces, prep.prepared.pose) as evaluate:
        _, protected, tessellation = evaluate(local)
        if bindings:
            if not np.array_equal(tessellation, faces):
                raise ValueError('The wrap changed triangulation. Check the support patches.')
            delta = np.zeros_like(protected)
            for item in bindings:
                delta[item.rows] = item.target(final, protected) - protected[item.rows]
            local, protected, tessellation = evaluate(local, delta)
    if not np.array_equal(tessellation, faces) or not np.array_equal(protected[held], final[held]):
        raise ValueError('The wrap changed the protected rows or triangulation. Check the pose and mesh.')
    result = evidence(protected, final)
    if result['status'] != 'VERIFIED':
        raise ValueError('The protected wrap cannot verify the declared opening.')
    maximum = result['outside_max_mm']
    if outside_mm and maximum is not None and maximum > outside_mm:
        raise ValueError(f'Outside the starting move: {maximum:.3f} mm exceeds {outside_mm:g} mm. Reduce Fit Amount.')
    surface = geometry.body_surface(p.body_obj.evaluated_get(context.evaluated_depsgraph_get()))
    for item in bindings:
        if surface.check(final, item.triangles, 0.):
            raise ValueError(f'{item.name!r} touches or enters the body at the edited start. Adjust placement.')
    if surface.check(protected, faces, 0.):
        raise ValueError('The protected wrap touches or enters the body. Adjust placement or fit settings.')
    strategy.expected = protected
    report = dict(original=original, classic=classic, protected=result, fixed_group=fixed_group,
                  fixed_count=len(fixed), rim_count=len(rim), outside_mm=outside_mm)
    if bindings:
        report['attachments'] = [
            dict(accessory=item.name, support=item.support, vertices=len(item.rows),
                 start=item.evidence(world, final, scale),
                 classic=item.evidence(final, ordinary, scale, enforce=False),
                 protected=item.evidence(final, protected, scale))
            for item in bindings
        ]
    label = pair.labels[1]
    return ProtectedWrap(prep, strategy, local, environment, geometry_digest(trial, final, faces),
                         geometry_digest(local, protected, faces), '' if label.startswith('rows:') else label,
                         pair.binding[1][1], pair.binding[0][1], report)
