"""Review measured alternatives, not proposal names, success flags or inferred garment intent."""

from itertools import combinations

import numpy as np


# Each preference minimizes one observable. A mesh boundary may be a split
# seam, not an opening; do not substitute it for a semantic request.
PRIORITIES = {
    'LOCAL': 'Stay closer to target',
    'AREA': 'Affect less fabric',
    'MOVEMENT': 'Move less overall',
    'STRAIN': 'Limit edge change',
    'SHEAR': 'Limit shear',
    'BOUNDARY': 'Move boundaries less',
}
_UNSUPPORTED = {'SILHOUETTE', 'OPENINGS', 'FOLDS', 'VOLUME', 'LAYER_SPACING', 'LOOSENESS'}


def _boundary(faces, n):
    edges = np.sort(faces[:, ((0, 1), (1, 2), (2, 0))], axis=2).reshape(-1, 2)
    ids, counts = np.unique(edges[:, 0].astype(np.int64) * n + edges[:, 1], return_counts=True)
    boundary = np.zeros(n, dtype=bool)
    a, b = np.divmod(ids[counts == 1], n)
    boundary[a] = boundary[b] = True
    return boundary


def _metrics(base, report, boundary, area, components):
    rows = report['changed_vertices']
    tri = report['affected_triangles']
    shape = report.get('step', {})
    movement = report.get('displacement', {})
    result = dict(moved=len(rows), triangles=len(tri), components=np.unique(components[tri]).tolist(),
                  LOCAL=len(report.get('outside_target', ())), AREA=float(area[tri].sum()), MOVEMENT=movement.get('rms'),
                  maximum=movement.get('maximum'), STRAIN=shape.get('max_edge_change'), SHEAR=shape.get('max_shear'),
                  stretch=shape.get('max_stretch'), compression=shape.get('min_stretch'),
                  area_ratio=(shape.get('min_area_ratio'), shape.get('max_area_ratio')),
                  BOUNDARY=0. if boundary.any() else None)
    if rows and len(report.get('coordinates', ())) == len(rows):
        distance = np.linalg.norm(np.asarray(report['coordinates']) - base.points[rows], axis=1)
        result['mean_moved'] = float(distance.mean())
        if result['BOUNDARY'] is not None:
            result['BOUNDARY'] = float(distance.max(where=boundary[rows], initial=0))
    return result


def _same_effect(a, b, band, material_precision):
    # Test actual edited rows, not a mean or a bounding box. No transitive
    # tolerance chains: every member must agree with the entire group.
    if any(a.get(k) != b.get(k) for k in ('changed_vertices', 'resolved', 'remaining', 'other_unresolved', 'new_advisories')):
        return False
    if any(a['after'][k] != b['after'][k] for k in ('overlaps', 'findings', 'far_triangles')):
        return False
    if any(a.get('binding', {}).get(k) != b.get('binding', {}).get(k) for k in ('before', 'after')):
        return False
    if any(abs(a['step'][k] - b['step'][k]) > material_precision
           for k in ('max_edge_change', 'max_stretch', 'min_stretch', 'max_shear')):
        return False
    diff = np.asarray(a['coordinates']) - b['coordinates']
    return bool(np.all(np.linalg.norm(diff, axis=1) <= band))


def _eligible(report):
    # The verifier is authoritative. Missing witnesses never mean zero
    # defects. A reported pass does not erase a blocked movement path.
    path = report.get('layer_path', {})
    return (report.get('candidate_id') and report.get('changed_vertices') and report.get('resolved')
            and all(report.get(k) == [] for k in ('remaining', 'introduced', 'outside_vertices', 'new_overlaps'))
            and report.get('violations') == {} and path.get('uncertain') == path.get('blocked') == []
            and all(k in report.get('after', {}) for k in ('findings', 'overlaps', 'far_triangles'))
            and all(k in report for k in ('outside_target', 'original_material', 'prepared_material', 'requirements', 'construction'))
            and report.get('transferred') == [] and report.get('affected_triangles')
            and len(report['changed_vertices']) == len(report.get('coordinates', ()))
            and all(report.get('step', {}).get(k) in ((), []) for k in ('collapsed', 'reversed', 'uncertain')))


def _frontier(groups, scores, goals, precision):
    """Compare the worst member to the other's best. Never break ties by ID."""
    dominated = {}
    if goals:
        for left, right in combinations(groups, 2):
            for a, b in ((left, right), (right, left)):
                differences = {g: max(scores[i][g] for i in a) - min(scores[i][g] for i in b) for g in goals}
                if all(d <= 0 for d in differences.values()) and any(d < -precision[g] for g, d in differences.items()):
                    for i in b:
                        dominated.setdefault(i, []).append(dict(by=a, better=[g for g, d in differences.items() if d < -precision[g]]))
    return [group for group in groups if group[0] not in dominated], dominated


class Comparison:
    """Prepare sparse per-trial evidence once. Changing priorities never re-runs a fit."""

    def __init__(self, base, generation):
        self.revision = base.revision
        self.original = base.before.assessment.geometry_id
        self.rows = []
        self.groups = []
        self.scores = {}
        self.precision_groups = []
        self.duplicates = list(generation.get('duplicates', ()))
        self.skipped = list(generation.get('skipped', ()))
        self.stop = None
        self.requirements = {}
        self.construction = {}
        self.findings = ()
        self.truncated = generation.get('truncated', False)
        reports = generation.get('candidates', ())
        if (not reports or generation.get('revision') != self.revision or generation.get('baseline_id') != self.original
                or tuple(generation.get('target', ())) != base.target or any(
                    r.get('revision') != self.revision or r.get('baseline_id') != self.original for r in reports)):
            self.stop = 'Missing or stale evaluation. Inspect the current Preview again.'
            return
        points, faces = base.points, base.faces
        boundary = _boundary(faces, len(points))
        tri = points[faces]
        edges = np.linalg.norm(tri - tri[:, [1, 2, 0]], axis=2)
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) * .5
        components = np.unique(base._components, return_inverse=True)[1] + 1
        # Review resolution, not a clearance waiver or perceptual threshold.
        # One outward padding increment is sufficient to distinguish two
        # otherwise identical solves which only differ in numerical padding.
        self.band = float(max(4 * base.tolerance, 8 * np.finfo(np.float32).eps * np.abs(base._surface.body).max()))
        # Do not group a local strain difference just because the larger
        # body's outward padding is large relative to a small garment.
        material_precision = 2 * base.tolerance / float(edges.min())
        self.precision = dict(LOCAL=0, AREA=0, MOVEMENT=self.band, BOUNDARY=self.band,
                              STRAIN=2 * self.band / float(edges.min()), SHEAR=2 * self.band / float((2 * area / edges.max(axis=1)).min()))
        accepted, seen = {}, {}
        for r in reports:
            key = r.get('candidate_id')
            if key and key in seen:
                if (seen[key]['outcome'] != r['outcome'] or seen[key].get('coordinates') != r.get('coordinates')
                        or r['outcome'] == 'ACCEPTABLE' and not _eligible(r)):
                    self.stop = 'Contradictory evaluations for the same geometry.'
                self.duplicates.append(dict(candidate_id=key, stage='identical geometry'))
                continue
            if key:
                seen[key] = r
            metrics = _metrics(base, r, boundary, area, components) if 'affected_triangles' in r else {}
            row = dict(candidate_id=key, operation=r['operation'], outcome=r['outcome'], reasons=list(r['reasons']), metrics=metrics)
            for k in ('remaining', 'introduced', 'resolved', 'other_unresolved', 'new_advisories', 'violations', 'new_overlaps',
                      'layer_path', 'binding', 'original_material', 'prepared_material', 'step', 'transferred',
                      'affected_triangles', 'outside_target', 'changed_vertices', 'improved', 'after'):
                if k in r:
                    row[k] = r[k]
            self.rows.append(row)
            if r['outcome'] == 'ACCEPTABLE':
                required = ('LOCAL', 'AREA', 'MOVEMENT', 'maximum', 'STRAIN', 'SHEAR', 'stretch', 'compression')
                if (not _eligible(r) or not metrics or any(metrics[k] is None or not np.isfinite(metrics[k]) for k in required)):
                    self.stop = 'An acceptable entry lacks complete, consistent measurements.'
                    continue
                accepted[key], self.scores[key] = r, metrics
        self.rows.sort(key=lambda r: (r['candidate_id'] != self.original, r['candidate_id'] or ''))
        identity = seen.get(self.original)
        if (not identity or identity['outcome'] != 'NO_IMPROVEMENT' or identity.get('changed_vertices') != []
                or not all(k in identity for k in ('remaining', 'requirements', 'construction', 'before'))):
            self.stop = 'No verified unchanged reference.'
            return
        self.clear = not identity['remaining']
        self.requirements = identity['requirements']
        self.construction = identity['construction']
        self.findings = generation.get('evidence', ())
        self.unresolved = bool(generation.get('ambiguous_vertices'))
        for key in sorted(accepted):
            for group in self.groups:
                if all(_same_effect(accepted[key], accepted[j], self.band, material_precision) for j in group):
                    group.append(key)
                    break
            else:
                self.groups.append([key])
        for group in self.groups:
            for a, b in combinations(group, 2):
                if _same_effect(accepted[a], accepted[b], 2 * base.tolerance, material_precision):
                    self.precision_groups.append([a, b])

    def decide(self, preferences=()):
        prefs = sorted(set(preferences))
        if set(prefs) - PRIORITIES.keys() - _UNSUPPORTED:
            raise ValueError('Unknown comparison priority. Use the listed preferences or clear the selection.')
        result: dict = dict(revision=self.revision, original=self.original, preferences=prefs, candidates=self.rows,
                      recommendation=None, equivalent=[g for g in self.groups if len(g) > 1], precision_pairs=self.precision_groups,
                      choices=[], dominated=[], dominance={}, duplicates=self.duplicates, questions=[], skipped=self.skipped,
                      truncated=self.truncated, resolution=getattr(self, 'band', None), requirements=self.requirements,
                      construction=self.construction, findings=self.findings,
                      limitations=['Only this target and pose. Not proof of placement, binding, motion or layer intent.',
                                   'Indexed boundaries may be split seams. Silhouette, folds, volume and intended openings are not measured.'])

        def decision(status, reason):
            return dict(result, status=status, reasons=[reason])

        if self.stop:
            return decision('INCONCLUSIVE', self.stop)
        if self.clear:
            return decision('CLEAR', 'No contact or minimum-gap correction is needed on this target.')
        if not self.groups:
            outcomes = {r['outcome'] for r in self.rows[1:]}
            if 'IMPROVED_INCOMPLETE' in outcomes:
                return decision('PARTIAL', 'Some defects improve, but none of the trials clears the target safely.')
            if self.unresolved or 'INCONCLUSIVE' in outcomes or self.truncated:
                return decision('INCONCLUSIVE', 'Missing evidence or untested moves. Check the target, pose and trial limits.')
            if not outcomes:
                return decision('BLOCKED', 'No supported move. Check pins, attachments and permitted rows.')
            if outcomes == {'REJECTED'}:
                return decision('ALL_REJECTED', 'Every tested correction failed a requirement. Another direction or placement may work.')
            return decision('NO_ACCEPTABLE', 'No improvement established. This menu may lack the required move.')
        available = [k for k in PRIORITIES if all(m[k] is not None for m in self.scores.values())]
        # Measured dominance is informational without declared intent. A
        # more displaced patch may still preserve an unmeasured silhouette.
        result['measured_dominance'] = _frontier(self.groups, self.scores, available, self.precision)[1]
        unsupported = sorted(set(prefs).difference(available))
        if unsupported:
            return decision('INCONCLUSIVE', 'Cannot verify this preference: ' + ', '.join(unsupported) + '. Review the shapes directly.')
        front, dominated = _frontier(self.groups, self.scores, prefs, self.precision)
        result.update(choices=sorted(i for g in front for i in g), dominated=sorted(dominated), dominance=dominated)
        if self.truncated:
            return decision('INCONCLUSIVE', 'The trial budget omitted alternatives. Compare the full set first.')
        if len(front) == 1:
            if len(front[0]) > 1:
                return decision('EQUIVALENT', 'Same affected vertices and findings within review resolution. No preference needed between these results.')
            result['recommendation'] = front[0][0]
            result['reconsider'] = ('Recheck after edits, new poses or changes to priorities. '
                                    'Reject this suggestion if its silhouette, openings or layer spacing look wrong.')
            if dominated:
                return decision('RECOMMENDED', 'Preferred among measured passes: ' + '; '.join(PRIORITIES[k].lower() for k in prefs) + '.')
            return decision('RECOMMENDED', 'Only one measured correction clears this target and passes the checks.')
        # A question must actually narrow the current options. Do not present
        # two different labels for the same choice, or silently override intent.
        winners = set()
        if not prefs:
            for k in available:
                subset, _ = _frontier(front, self.scores, [k], self.precision)
                keys = tuple(sorted(i for g in subset for i in g))
                if len(subset) < len(front) and keys not in winners:
                    winners.add(keys)
                    result['questions'].append(dict(preference=k, label=PRIORITIES[k], choices=list(keys)))
        if not result['questions']:
            return decision('NEEDS_INTENT', 'No single preference resolves these shapes. Compare them directly or change priorities.')
        return decision('NEEDS_INTENT', 'Different shapes pass. Compare their effects or choose what to preserve.')


def compare(base, generation, preferences=()):
    return Comparison(base, generation).decide(preferences)
