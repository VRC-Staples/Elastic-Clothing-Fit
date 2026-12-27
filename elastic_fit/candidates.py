"""Opt-in comparison of evaluated coordinates, never a proposal or an Apply gate."""

from dataclasses import dataclass, fields
from hashlib import sha256
import json

import numpy as np

from . import candidate_contacts as contacts, candidate_material as material
from .clearance import TriangleSurface, geometry_digest, triangle_margins
from .diagnostics import _components


def _indices(rows, count):
    rows = tuple(rows)
    if any(isinstance(i, bool) or not isinstance(i, (int, np.integer)) or not 0 <= i < count for i in rows):
        raise ValueError('Invalid candidate scope or construction index.')
    return tuple(sorted(set(map(int, rows))))


def _snapshot(array, dtype) -> np.ndarray:
    data = np.asarray(array, dtype=dtype)
    return np.frombuffer(data.tobytes(), dtype=dtype).reshape(data.shape)


def _reference(rows, points):
    if rows is None or np.array_equal(rows, points):
        return points
    rows = _snapshot(rows, np.float64)
    if rows.shape != points.shape or not np.isfinite(rows).all():
        raise ValueError('Invalid reference coordinates.')
    return rows


def _motion(a, b):
    distance = np.linalg.norm(b - a, axis=1)
    return dict(maximum=float(distance.max()), rms=float(np.sqrt(np.mean(distance ** 2))))


def _summary(metrics):
    return {f.name: getattr(metrics, f.name) for f in fields(metrics) if f.name != 'edge_change'}


def _rigid_error(a, b):
    # Proper rotations only. A reflection of a volume is not a rigid detail move.
    a, b = a - a.mean(axis=0), b - b.mean(axis=0)
    u, _, v = np.linalg.svd(a.T @ b)
    if np.linalg.det(u @ v) < 0:
        u[:, -1] *= -1
    return float(np.linalg.norm(a @ (u @ v) - b, axis=1).max())


@dataclass(frozen=True, slots=True)
class Construction:
    frozen: tuple
    pinned: tuple
    preserved: tuple
    seams: tuple
    together: tuple
    rigid: tuple
    attachments: tuple

    def violations(self, points, final, changed, tolerance):
        errors = {}
        for role in ('pinned', 'frozen'):
            moved = sorted(changed.intersection(getattr(self, role)))
            if moved:
                errors[role] = moved
        for name, groups in (('seam', self.seams), ('move_together', self.together), ('rigid', self.rigid), ('attachment', self.attachments)):
            for group in groups:
                if changed.isdisjoint(group):
                    continue
                a, b = points[list(group)], final[list(group)]
                if name == 'rigid':
                    residual = _rigid_error(a, b)
                elif name == 'attachment':
                    residual = abs(np.linalg.norm(b[0] - b[1]) - np.linalg.norm(a[0] - a[1]))
                elif name == 'seam':
                    residual = np.linalg.norm(b[0] - b[1])
                else:
                    residual = np.linalg.norm((b - b[0]) - (a - a[0]), axis=1).max()
                if residual > tolerance:
                    errors.setdefault(name, []).append(dict(vertices=group, residual=float(residual)))
        return errors


def _decision(errors, unknown, improved, remaining):
    if errors:
        return 'REJECTED', errors + unknown
    if unknown:
        return 'INCONCLUSIVE', unknown
    if not improved:
        return 'NO_IMPROVEMENT', ['No established improvement on the target.']
    if remaining:
        return 'IMPROVED_INCOMPLETE', ['Target improved; contact or uncertified clearance remains.']
    return 'ACCEPTABLE', ['Target cleared within the evaluated scope only.']


class Baseline:
    """One owned world-space snapshot. Rebuild on any changed input, never advance after a trial.

    Host callers omitting original/prepared explicitly model an unfitted starting mesh.
    An imported proposal must supply the revision of its originating snapshot.
    """

    def __init__(self, body_points, body_faces, points, faces, *, minimum, target, allowed,
                 original=None, prepared=None, region=None, regional=None, group='', maximum=0.,
                 frozen=(), pinned=(), preserved=(), seams=(), together=(), rigid=(), attachments=(),
                 edge_limit=None, tolerance=0., unavailable=(), context='', close_pairs=None, follow_positions=None):
        self._surface = TriangleSurface(body_points, body_faces, **({} if close_pairs is None else {'close_pairs': close_pairs}))
        self.points = _snapshot(points, np.float64)
        if self.points.ndim != 2 or self.points.shape[1] != 3 or not len(points) or not np.isfinite(self.points).all():
            raise ValueError('Invalid baseline coordinates.')
        n = len(points)
        self.original = _reference(original, self.points)
        self.prepared = _reference(prepared, self.points)
        self._follow = None if follow_positions is None else _reference(follow_positions, self.points)
        self.region = None if region is None else _indices(region, n)
        self.minimum, self.regional, self.group = float(minimum), None if regional is None else float(regional), group
        self.maximum = float(maximum)
        self.edge_limit = None if edge_limit is None else float(edge_limit)
        if not (0 <= tolerance < np.inf and 0 <= maximum < np.inf and (edge_limit is None or 0 <= edge_limit <= 1)):
            raise ValueError('Invalid tolerance, advisory maximum or edge limit.')
        self.margins = triangle_margins(n, faces, minimum, region=self.region, region_clearance=self.regional)
        if isinstance(self.margins, np.ndarray):
            self.margins.flags.writeable = False
        self.faces = _snapshot(faces, np.int32)
        self.target, self.allowed = _indices(target, len(faces)), _indices(allowed, n)
        if not self.target:
            raise ValueError('Choose at least one target triangle.')
        self.target_vertices = tuple(np.unique(self.faces[list(self.target)]).tolist())
        self.unavailable = tuple(unavailable)
        self.context = context
        self.construction = Construction(*(_indices(rows, n) for rows in (frozen, pinned, preserved)),
                                         *(tuple(sorted(_indices(rows, n) for rows in groups)) for groups in (seams, together, rigid, attachments)))
        if any(len(pair) != 2 for pair in self.construction.seams + self.construction.attachments) or any(
                not group for group in self.construction.together + self.construction.rigid):
            raise ValueError('Invalid construction relationship.')
        # A world-space precision floor, not permission to change a clearance requirement.
        magnitude = max(np.abs(self.points).max(), np.abs(self._surface.origin).max(), np.abs(self._surface.body).max())
        self.tolerance = float(max(tolerance, 16 * np.spacing(magnitude)))
        self.before = self._measure(self.points)
        self._components = _components(self.faces, n)
        self._original_shape = self._shape(self.original, self.points)
        self._prepared_shape = self._original_shape if np.array_equal(self.original, self.prepared) else self._shape(self.prepared, self.points)
        self.references = (geometry_digest(self.original), geometry_digest(self.prepared))
        key = (self.before.assessment.geometry_id, self.references, self.minimum, self.region, self.regional, self.group,
               self.maximum, self.edge_limit, self.target, self.allowed, self.construction, self.unavailable, self.tolerance, context,
               None if self._follow is None else geometry_digest(self._follow))
        self.revision = sha256(repr(key).encode()).hexdigest()

    def __setattr__(self, name, value):
        if hasattr(self, 'revision'):
            raise AttributeError('Create a new baseline for a different evaluation.')
        super().__setattr__(name, value)

    def _shape(self, reference, points):
        return material.measure(reference, points, self.faces, tolerance=self.tolerance, components=self._components)

    def _measure(self, points):
        return contacts.measure(self._surface, points, self.faces, self.minimum, self.region, self.regional, self.group, self.maximum)

    def _limits(self, final, changed, errors, unknown):
        # An edge already beyond its budget may recover, but not get worse.
        # Compare the same edge, not just the largest value on either mesh.
        rows = np.flatnonzero(np.isin(self.faces, list(changed)).any(axis=1))
        faces = self.faces[rows]
        if self.edge_limit is not None and len(rows):
            def lengths(points):
                return np.linalg.norm(points[faces] - points[faces[:, (1, 2, 0)]], axis=2)
            before, after = lengths(self.points), lengths(final)
            for name, reference in [('step', self.points), ('original', self.original), ('prepared', self.prepared)]:
                start = before if reference is self.points else lengths(reference)
                over = np.abs(after - start) - np.maximum(self.edge_limit * start, np.abs(before - start))
                if (over > self.tolerance).any():
                    errors.append(f'{name} edge change exceeds the declared limit.')
                elif (over > 0).any() and (np.abs(after - before) > self.tolerance).any():
                    unknown.append(f'{name} edge limit is within measurement uncertainty.')
        if len(rows):
            margin = np.broadcast_to(self.margins, (len(self.faces),))[rows]
            near = self._surface._contacts(final[faces] - self._surface.origin, margin + self.tolerance)
            return {int(rows[j]) for indices, _ in near for j in indices}
        return set()

    def evaluate(self, candidate_points, candidate_faces, *, operation='candidate', revision=None, parameters=None) -> dict:
        """Return a detached, JSON-safe observation. No writes, ranking or solver callbacks."""
        report = dict(operation=operation, parameters={} if parameters is None else json.loads(json.dumps(parameters, allow_nan=False)),
                      revision=self.revision, baseline_id=self.before.assessment.geometry_id, context=self.context,
                      target=list(self.target), allowed=list(self.allowed), original_id=self.references[0], prepared_id=self.references[1],
                      requirements=dict(minimum=self.minimum, group=self.group, members=self.region, regional=self.regional,
                                        advisory_maximum=self.maximum, edge_limit=self.edge_limit, tolerance=self.tolerance),
                      construction={f.name: getattr(self.construction, f.name) for f in fields(self.construction)},
                      limitations=['Current sample only; no placement, binding quality, layer order or motion guarantee.',
                                   'Non-incident triangle pairs only. Near is not exact distance; maximum gap samples vertices only.'])
        if revision is not None and revision != self.revision:
            return dict(report, outcome='INCONCLUSIVE', reasons=['Stale baseline, requirements or correspondence.'])
        if self.unavailable:
            return dict(report, outcome='INCONCLUSIVE', reasons=list(self.unavailable))
        faces = np.asarray(candidate_faces)
        if faces.dtype.kind not in 'iu' or not np.array_equal(faces, self.faces):
            return dict(report, outcome='INCONCLUSIVE', reasons=['Changed tessellation or triangle identity.'])
        try:
            final = np.asarray(candidate_points, dtype=np.float64)
            if final.shape != self.points.shape or not np.isfinite(final).all():
                raise ValueError('Invalid candidate coordinates or vertex mapping.')
            with np.errstate(over='raise', invalid='raise', divide='raise'):
                return self._compare(final, report)
        except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
            return dict(report, outcome='INCONCLUSIVE', reasons=[str(exc)])

    def _compare(self, final, report):
        changed = set(np.flatnonzero((final != self.points).any(axis=1)).tolist())
        outside = sorted(changed.difference(self.allowed))
        report.update(changed_vertices=sorted(changed), outside_vertices=outside,
                      outside_target=sorted(changed.difference(self.target_vertices)),
                      displacement=_motion(self.points, final), original_before=_motion(self.original, self.points),
                      original_after=_motion(self.original, final), prepared_after=_motion(self.prepared, final), before=self.before.report())
        errors, unknown = [], []
        if outside:
            errors.append('Movement outside the permitted vertices.')
        violations = self.construction.violations(self.points, final, changed, self.tolerance)
        report['violations'] = violations
        errors.extend(f'Construction violation: {role}.' for role in violations)
        preserved = sorted(changed.intersection(self.construction.preserved))
        if preserved:
            if self._follow is None:
                unknown.append('Moved preserved rows need independently evaluated follow positions.')
            elif not np.allclose(self._follow[preserved], final[preserved], rtol=0, atol=self.tolerance):
                errors.append('Preserved vertices differ from the follow calculation.')
        step = self._original_shape if not changed and self.original is self.points else self._shape(self.points, final)
        report['step'] = _summary(step)
        if step.collapsed:
            return dict(report, outcome='REJECTED', reasons=errors + ['Collapsed candidate triangles.'])
        original = self._original_shape if not changed else step if self.original is self.points else self._shape(self.original, final)
        prepared = self._prepared_shape if not changed else step if self.prepared is self.points else self._shape(self.prepared, final)
        for name, before, after in [('original', self._original_shape, original), ('prepared', self._prepared_shape, prepared)]:
            report[name + '_material'] = dict(before=_summary(before), after=_summary(after))
            if set(after.reversed).difference(before.reversed) or step.reversed:
                errors.append(f'Local fold relative to {name} or baseline.')
            if set(after.uncertain).difference(before.uncertain) or step.uncertain:
                unknown.append(f'Uncertain orientation relative to {name} or baseline.')
        after = self._measure(final) if changed else self.before
        resolved, active, better, worse, transferred = contacts.changes(self.before, after, self.tolerance)
        remaining = sorted(active & self.target)
        improved = sorted(better.intersection(self.target))
        new_pairs = sorted(after.pairs - self.before.pairs)
        report.update(candidate_id=after.assessment.geometry_id, after=after.report(), resolved=sorted(resolved.intersection(self.target)),
                      remaining=remaining, introduced=sorted(worse), transferred=sorted(transferred), improved=improved,
                      new_overlaps=new_pairs, other_unresolved=sorted(active - self.target),
                      new_advisories=sorted(set(after.far).difference(self.before.far)))
        if worse:
            errors.append('New or worse body contact, containment or gap failure.')
        if new_pairs:
            errors.append('New garment triangle contact between non-incident faces.')
        if changed:
            for i, j in after.pairs & self.before.pairs:
                rows = self.faces[[i, j]].ravel()
                if not changed.isdisjoint(rows) and _rigid_error(self.points[rows], final[rows]) > self.tolerance:
                    unknown.append('An existing self-contact changed shape; its severity is unknown.')
                    break
        if transferred:
            unknown.append('Body witnesses changed on unresolved triangles; relocation cannot be excluded.')
        borderline = self._limits(final, changed, errors, unknown) - active
        if borderline:
            unknown.append('Clearance within the precision band on changed triangles.')
        if improved and report['displacement']['maximum'] <= self.tolerance:
            unknown.append('Target difference is below measurement precision.')
        outcome, reasons = _decision(errors, unknown, improved, remaining)
        return dict(report, outcome=outcome, reasons=reasons)


def alternatives(reports):
    """Set comparison only. Do not infer design intent from displacement or input order."""
    reports = tuple(reports)
    if not reports or len({r.get('revision') for r in reports}) != 1 or not reports[0].get('revision'):
        return dict(status='INCONCLUSIVE', reasons=['Need alternatives on the same baseline and requirements.'])
    feasible = sorted({r['candidate_id'] for r in reports if r['outcome'] == 'ACCEPTABLE'})
    return dict(status='NEEDS_INTENT' if len(feasible) > 1 else 'ONE_FEASIBLE' if feasible else 'NONE_ESTABLISHED',
                feasible=feasible, unchanged=reports[0]['baseline_id'])
