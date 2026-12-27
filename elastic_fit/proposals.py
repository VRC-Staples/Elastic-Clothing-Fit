"""Bounded, unordered corrections to one evaluated snapshot. No Blender or fit state."""

from heapq import heappop, heappush

import numpy as np

from . import candidate_path
from .candidate_contacts import _distance_squared
from .candidates import alternatives
from .clearance import _face_shift, _normals, _pairs, geometry_digest


def unavailable(reason):
    return dict(status='INCONCLUSIVE', candidates=[], skipped=[str(reason)], truncated=False)


def _closures(rules):
    # Common translation satisfies every edge in an overlapping set. It is a
    # restriction of rigid and hinge motion, not a declaration of ownership.
    parent = {}

    def root(i):
        parent.setdefault(i, i)
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for link in rules.seams + rules.together + rules.rigid + rules.attachments:
        first = root(link[0])
        for i in link[1:]:
            parent[root(i)] = first
    groups = {}
    for i in sorted(parent):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def _buried(base, rows, field, floors, pad, skipped):
    """Use measured radii to recover nearest witnesses without an all-pairs matrix."""
    if not rows:
        return set()
    surface = base._surface
    distances = dict(base.before.samples)
    indices = np.array(sorted(rows))
    points = base.points[indices] - surface.origin
    radius = np.array([distances[i] for i in indices]) + pad
    found = {}
    ambiguous = set()
    for a, b in _pairs(surface.tree, points - radius[:, None], points + radius[:, None]):
        normals = surface.normals[b]
        distance = np.sqrt(_distance_squared(points[a], surface.body[b], normals))
        for j, normal, d in zip(a, normals, distance):
            i = int(indices[j])
            if d > distances[i] + max(base.tolerance, np.spacing(radius[j]) * 16):
                continue
            if i in found and found[i] @ normal <= 0:
                ambiguous.add(i)
            found.setdefault(i, normal)
    for i in rows:
        if i in ambiguous or i not in found:
            skipped.append(f'Vertex {i}: missing or competing nearest outward directions.')
        else:
            field[i] = found[i] * (distances[i] + floors[i] + pad)
    return ambiguous | (rows - found.keys())


def _lift(base, findings, pad, skipped):
    field = np.zeros_like(base.points)
    floors = np.zeros(len(field))
    buried, faces, obstacles, gaps = set(), [], [], []
    for f in findings:
        buried.update(f.inside_vertices)
        for v in f.vertices:
            floors[v] = max(floors[v], f.required_gap)
        # The vertex witness is more local. Use face pairs for hidden tips,
        # crossings with exterior corners and uncertified positive gaps.
        if not f.inside_vertices:
            for j in f.contact_faces + f.gap_faces:
                faces.append(f.triangle)
                obstacles.append(j)
                gaps.append(f.required_gap + pad)
    if faces:
        shell = base._surface
        cloth = base.points[base.faces[faces]] - shell.origin
        size, direction = _face_shift(cloth, _normals(cloth), shell.body[obstacles], shell.normals[obstacles], np.asarray(gaps))
        peak = np.zeros(len(field))
        for i, d, axis in zip(faces, size, direction):
            for v in base.faces[i]:
                if d > peak[v]:
                    field[v], peak[v] = d * axis, d
    ambiguous = _buried(base, buried, field, floors, pad, skipped)
    if ambiguous:
        field[list(ambiguous)] = 0
    return field, ambiguous


def _couple(delta, groups):
    for group in groups:
        # Use a single witness rather than adding the same contact for every
        # incident face or diluting it over uncontacted attachment vertices.
        motion = delta[group]
        delta[group] = motion[np.argmax(np.linalg.norm(motion, axis=1))]


def _patch(base, active, free, field, groups):
    """Multi-source geodesics. The outer support boundary has zero displacement."""
    points, faces = base.points, base.faces
    target = faces[active]
    scale = float(np.median(np.linalg.norm(points[target] - points[target[:, (1, 2, 0)]], axis=2)))
    amplitude = float(np.linalg.norm(field, axis=1).max())
    # Accommodate an edge strain budget where possible. Limit exploration
    # to four local edge lengths; longer moves call for placement review.
    reach = min(4 * scale, max(2 * scale, amplitude / base.edge_limit if base.edge_limit else 2 * scale))
    support = np.isin(base._components, base._components[active])
    edges = faces[support]
    a, b = edges.ravel(), edges[:, (1, 2, 0)].ravel()
    length = np.linalg.norm(points[a] - points[b], axis=1)
    graph = {}
    for i, j, d in zip(a.tolist(), b.tolist(), length.tolist()):
        if free[i] and free[j]:
            graph.setdefault(i, {})[j] = d
            graph.setdefault(j, {})[i] = d
    for group in groups:
        if free[group[0]]:
            for j in group[1:]:
                graph.setdefault(group[0], {})[j] = 0.
                graph.setdefault(j, {})[group[0]] = 0.
    best, queue = {}, []
    for i in np.flatnonzero(field.any(axis=1)).tolist():
        heappush(queue, (0., i, i))
    while queue:
        distance, owner, i = heappop(queue)
        if i in best:
            continue
        best[i] = distance, owner
        for j, step in graph.get(i, {}).items():
            if j not in best and distance + step < reach:
                heappush(queue, (distance + step, owner, j))
    wide = field.copy()
    for i, (distance, owner) in best.items():
        wide[i] = field[owner] * (1 - distance / reach)
    yield 'PATCH', wide, dict(radius=reach, edge_scale=scale, rationale='Fade the contact lift along indexed fabric and declared links.')
    # Relax the displacement, not the shape. Include stationary neighbors in
    # the denominator. No motion propagates beyond this support or across pins.
    relaxed = wide.copy()
    weight = 1 / length
    total = np.bincount(a, weight, minlength=len(points)) + np.bincount(b, weight, minlength=len(points))
    rows = np.flatnonzero(wide.any(axis=1) & (total > 0))
    for k in range(3):
        values = wide[:, k]
        avg = np.bincount(a, weight * values[b], minlength=len(points)) + np.bincount(b, weight * values[a], minlength=len(points))
        relaxed[rows, k] = (values[rows] + avg[rows] / total[rows]) * .5
    _couple(relaxed, groups)
    yield 'RELAX', relaxed, dict(radius=reach, passes=1, rationale='Blend the lift with its inverse-edge-length neighbor mean.')
    for i, (distance, owner) in best.items():
        # Flat core, linear outer falloff. Alternative to straining short edges.
        wide[i] = field[owner] * min(1., 2 * (1 - distance / reach))
    yield 'WIDE', wide, dict(radius=reach, core=reach / 2, rationale='Carry peak displacement through the inner half of the patch.')


def _rotation(base, raw, groups, free):
    """Closest proper motion of an explicitly rigid part, optionally around a fixed anchor."""
    delta = np.zeros_like(raw)
    for group in groups:
        if tuple(group) not in base.construction.rigid or not raw[group].any():
            continue
        fixed = np.flatnonzero(~free[group])
        if len(fixed) > 1 or len(group) < 3:
            continue
        x = base.points[group]
        y = x + raw[group]
        p = x[fixed[0]] if len(fixed) else x.mean(axis=0)
        q = p if len(fixed) else y.mean(axis=0)
        u, s, vt = np.linalg.svd((x - p).T @ (y - q))
        if s[1] <= base.tolerance ** 2:
            continue
        if np.linalg.det(u @ vt) < 0:
            u[:, -1] *= -1
        delta[group] = (x - p) @ (u @ vt) + q - x
    delta[~free] = 0
    return delta


def _propose(base, findings, result, repair):
    skipped = result['skipped']
    rules = base.construction
    groups = _closures(rules)
    active = [f.triangle for f in findings]
    free = np.zeros(len(base.points), dtype=bool)
    free[list(base.allowed)] = True
    free[list(rules.pinned + rules.frozen + rules.preserved)] = False
    if rules.preserved:
        skipped.append('Direct motion of Preserve rows excluded. Only independent follow evidence can move them.')
    pad = float(max(4 * base.tolerance, 8 * np.finfo(np.float32).eps * np.abs(base._surface.body).max()))
    field, ambiguous = _lift(base, findings, pad, skipped)
    if ambiguous:
        result['ambiguous_vertices'] = sorted(ambiguous)
        free[list(ambiguous)] = False
    field[~free] = 0
    if rules.rigid:
        rotation = _rotation(base, field, groups, free)
        if rotation.any():
            yield 'ROTATE', rotation, dict(rationale='Fit a proper rigid motion to the local lifts, retaining a single fixed pivot.')
    for group in groups:
        if not free[group].all():
            free[group] = False
    field[~free] = 0
    _couple(field, groups)
    if not field.any():
        skipped.append('No supported outward lift on movable target rows and their required partners.')
        return
    yield 'OUTWARD', field, dict(pad=pad, rationale='Exit along measured nearest normals or separate a witnessed triangle pair.')
    yield from _patch(base, active, free, field, groups)
    # Independent translations of explicitly targeted components only. Do not
    # carry neighboring layers along. Shared vertices remain a single owner.
    translated = np.zeros_like(field)
    active = np.asarray(active)
    labels = base._components[active]
    order = np.argsort(labels, kind='stable')
    for part in np.split(order, np.flatnonzero(np.diff(labels[order])) + 1):
        rows = np.unique(base.faces[active[part]])
        rows = rows[free[rows]]
        if len(rows):
            translated[rows] = field[rows[np.argmax(np.linalg.norm(field[rows], axis=1))]]
    _couple(translated, groups)
    if rules.seams:
        # A common translation of both incident faces can retain an existing
        # seam contact that a corner-only move leaves impossible to verify.
        seam = np.zeros(len(field), dtype=bool)
        seam[np.asarray(rules.seams).ravel()] = True
        partners = base.faces[seam[base.faces].any(axis=1)]
        for face in partners:
            movers = face[seam[face] & field[face].any(axis=1)]
            if len(movers) and free[face].all():
                translated[face] = field[movers[0]]
        _couple(translated, groups)
    yield 'TRANSLATE', translated, dict(rationale='Share the peak lift within each affected target patch and incident seam faces.')
    if repair is not None and not ambiguous:
        fixed = ~free | ~np.isin(np.arange(len(field)), np.unique(base.faces[active]))
        for group in groups:
            if not fixed[group].all():
                fixed[group] = False
        try:
            repaired = repair(base.points, base.faces, base.margins, fixed=fixed, linked=[np.array(g) for g in groups])
        except (ValueError, RuntimeError, FloatingPointError) as exc:
            skipped.append(f'REPAIR: {exc}')
        else:
            yield 'REPAIR', repaired - base.points, dict(rationale='Existing constrained repair on affected corners and their partners.')


def _guard(base, report, actual):
    if not report.get('changed_vertices'):
        return
    path = candidate_path.screen(base.points, actual, base.faces, tolerance=base.tolerance, seams=base.construction.seams)
    report['layer_path'] = path
    if path['blocked'] or path['uncertain']:
        report['endpoint_outcome'] = report['outcome']
        prior = report['reasons'] if report['outcome'] in ('INCONCLUSIVE', 'REJECTED') else []
        if path['blocked']:
            report.update(outcome='REJECTED', reasons=['Garment crossing during the linear trial.'] + prior)
        elif report['outcome'] != 'REJECTED':
            report.update(outcome='INCONCLUSIVE', reasons=['Cannot exclude a garment crossing during the linear trial.'] + prior)


def _compare(result, findings):
    reports = result['candidates']
    comparison = alternatives(reports)
    result.update(comparison=comparison, status=comparison['status'])
    outcomes = {r['outcome'] for r in reports[1:]}
    if reports[0]['outcome'] == 'INCONCLUSIVE':
        result['status'] = 'INCONCLUSIVE'
    elif not findings:
        result['status'] = 'CLEAR'
        result['skipped'].append('No body contact or minimum-gap finding on these triangles. Other defects are outside this menu.')
    elif not comparison.get('feasible'):
        if 'IMPROVED_INCOMPLETE' in outcomes:
            result['status'] = 'PARTIAL'
        elif result['truncated'] or 'INCONCLUSIVE' in outcomes or result.get('ambiguous_vertices'):
            result['status'] = 'INCONCLUSIVE'
        elif not outcomes:
            result['status'] = 'BLOCKED'
        else:
            result['status'] = 'NO_ACCEPTABLE'
    result['all_rejected'] = outcomes == {'REJECTED'}
    result['tradeoffs'] = [dict(operation=r['operation'], geometry=r.get('candidate_id'), outcome=r['outcome'],
                                moved=len(r['changed_vertices']), outside_target=r.get('outside_target'),
                                maximum=r.get('displacement', {}).get('maximum'), unresolved=r.get('remaining'),
                                edge_change=r.get('step', {}).get('max_edge_change'), shear=r.get('step', {}).get('max_shear')) for r in reports]
    return result


def generate(base, *, budget=7, revision=None, readback=None, repair=None):
    """Evaluate distinct proposals from one snapshot. The optional adapter returns
    evaluated points, tessellation and a callback that adds binding evidence.
    """
    if type(budget) is not int or not 1 <= budget <= 7:
        raise ValueError('Use an integer budget from 1 through 7, including identity.')
    if revision is not None and revision != base.revision:
        return unavailable('Stale revision. Inspect the current Preview before targeting triangles again.')
    target = set(base.target)
    findings = [f for f in base.before.assessment.findings if f.triangle in target]
    reports, skipped, duplicates = [], [], []
    result = dict(revision=base.revision, baseline_id=base.before.assessment.geometry_id, target=list(base.target),
                  candidates=reports, budget=budget, truncated=False, skipped=skipped, duplicates=duplicates,
                  evidence=[f._asdict() for f in findings],
                  components=(np.searchsorted(np.unique(base._components), np.unique(base._components[list(base.target)])) + 1).tolist(),
                  scope='Target body contact and gap only. A bounded menu, not proof of feasibility, placement, binding or motion.')
    seen, measured = {}, {}

    def record(name, points, params):
        key = geometry_digest(points)
        if key in seen:
            duplicates.append(dict(operation=name, equivalent=seen[key], stage='proposal'))
            return
        seen[key] = name
        try:
            if readback is None:
                actual, faces, annotate = points, base.faces, None
            else:
                actual, faces, annotate = readback(points)
            measured_key = geometry_digest(actual, faces)
            if measured_key in measured:
                duplicates.append(dict(operation=name, equivalent=measured[measured_key], stage='evaluated'))
                return
            report = base.evaluate(actual, faces, operation=name, parameters=params, revision=base.revision)
            if annotate is not None:
                annotate(report)
            rows = report.get('changed_vertices')
            if rows is None:
                rows = np.flatnonzero((actual != base.points).any(axis=1)).tolist()
                report['changed_vertices'] = rows
            report['coordinates'] = actual[rows].tolist()
            report['proposed_vertices'] = np.flatnonzero((points != base.points).any(axis=1)).tolist()
            unexpected = sorted(set(rows).difference(report['proposed_vertices']))
            if unexpected:
                report.update(outcome='REJECTED', reasons=[f'Readback moved unrequested vertices: {unexpected}.'])
            report['affected_triangles'] = np.flatnonzero(np.isin(base.faces, rows).any(axis=1)).tolist()
            if report.get('candidate_id'):
                _guard(base, report, actual)
            measured[measured_key] = name
        except (ValueError, RuntimeError, FloatingPointError, np.linalg.LinAlgError) as exc:
            report = dict(operation=name, parameters=params, revision=base.revision, baseline_id=result['baseline_id'],
                          changed_vertices=[], coordinates=[], outcome='INCONCLUSIVE', reasons=[str(exc)])
        reports.append(report)

    record('IDENTITY', base.points, dict(rationale='Keep the evaluated Preview unchanged.'))
    if findings and not base.unavailable and reports[0]['outcome'] == 'NO_IMPROVEMENT':
        if budget == 1:
            result['truncated'] = True
        else:
            for name, delta, params in _propose(base, findings, result, repair):
                proposed = base.points + delta
                if base._follow is not None and base.construction.preserved:
                    # Offline callers can supply independent follow readback.
                    # Never infer it from spatial neighbors or a rigid group.
                    rows = list(base.construction.preserved)
                    proposed[rows] = base._follow[rows]
                    params['follow'] = 'provided'
                record(name, proposed, params)
                if len(reports) >= budget:
                    result['truncated'] = name != 'REPAIR' and budget < 7
                    break
        if result['truncated']:
            skipped.append('Evaluation budget exhausted; unmeasured alternatives remain unknown.')
    return _compare(result, findings)
