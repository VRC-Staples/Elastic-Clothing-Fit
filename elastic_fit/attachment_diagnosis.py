"""Compare hardware with a fitted reference independently of how the fit was proposed."""

import numpy as np

from . import attachment_metrics, attachments, geometry, pose_check
from .clearance import Surface, _normals


def influences(cloth, bindings):
    rigs = geometry.active_armatures(cloth)
    missing = set(pose_check._missing_weights(cloth, rigs, [])) if rigs else set()
    deform = {bone.name for mod in rigs for bone in mod.object.data.bones if bone.use_deform}
    groups = {g.index: g.name for g in cloth.vertex_groups if g.name in deform}

    def weights(rows):
        return {tuple(sorted((groups[g.group], g.weight) for g in cloth.data.vertices[i].groups
                             if g.group in groups and g.weight > 0)) for i in rows}

    evidence = {}
    for pair in bindings:
        hardware, support = weights(pair.rows), weights(pair.patch)
        evidence[pair.name] = dict(missing=len(missing.intersection(pair.rows)),
                                   support_missing=len(missing.intersection(pair.patch)),
                                   hardware_bones=sorted({name for row in hardware for name, _ in row}),
                                   support_bones=sorted({name for row in support for name, _ in row}),
                                   differing_weights=hardware != support,
                                   masks=[m.vertex_group for m in rigs if m.vertex_group])
    return evidence


def _explain(row, tolerance):
    causes, advice = [], []
    drift = row['tracking_error_mm'] > tolerance
    shape = max(row['shape_error_mm'], row['rigid_error_mm']) > tolerance
    if row['reference'] and (row['contact'] or row['near']):
        causes.append('placement')
        advice.append('Check the initial offset against the body.')
    if row['interference']:
        causes.append('construction')
        advice.append('Inspect the declared support and nearby layers for intended contact.')
    if row['missing'] or row['support_missing'] or ((drift or shape) and (row['differing_weights'] or row['masks'])):
        causes.append('binding')
        advice.append('Compare deform weights and modifier masks on the piece and patch.')
    if shape:
        causes.append('deformation')
        advice.append('Check rigidity of the hardware before changing the fabric.')
    if drift and 'binding' not in causes:
        causes.append('unresolved')
        advice.append('Check the support patch and motion; drift alone does not identify a cause.')
    if not row['reference'] and (row['contact'] or row['near']) and not causes:
        causes.append('unresolved')
        advice.append('Inspect body spacing in this pose before adjusting the fit.')
    row.update(causes=causes, advice=' '.join(advice) or 'No issue found at this sample.')


def sample(reference, current, bindings, weights, gap, scale, tolerance, frame, *, initial=False):
    points, faces, body, body_faces = current
    if not np.array_equal(reference[1], faces):
        raise ValueError('Garment triangulation changed. Use a stable triangulated copy.')
    _normals(points[faces])
    surface = Surface(body, body_faces)
    hits = {pair.name: set() for pair in bindings}
    obstacles = {pair.name: set() for pair in bindings}
    for pair, local, others in attachments.layer_hits(points, faces, bindings, 0.):
        hits[pair.name].update(local.tolist())
        obstacles[pair.name].update(others.tolist())
    for pair in bindings:
        metrics, target = attachment_metrics.measure_target(reference[0], points, pair.patch, pair.rows, pair.triangles, scale)
        findings = gap.assess(surface, points, pair.triangles).findings
        contact = sum(hit.contact for hit in findings)
        inside = sorted({i for hit in findings for i in hit.inside_vertices})
        # A witnessed inside vertex has a nearest-surface distance. A triangle
        # crossing without such a vertex has no measured penetration depth.
        depth = max((surface.nearest.find_nearest(points[i] - surface.origin)[3] * scale for i in inside), default=None)
        row = dict(frame=frame, reference=initial, accessory=pair.name, support=pair.support,
                   contact=contact, near=len(findings) - contact, inside_vertices=inside, vertex_depth_mm=depth,
                   body_findings=[h._asdict() for h in findings], interference=len(hits[pair.name]),
                   other_triangles=sorted(obstacles[pair.name]), **metrics, **weights[pair.name])
        _explain(row, tolerance)
        yield row, pair.rows, target


def summarize(rows):
    def severity(row):
        return (row['contact'] + row['interference'], row['vertex_depth_mm'] or 0., row['near'],
                max(row['tracking_error_mm'], row['shape_error_mm'], row['rigid_error_mm']), row['rotation_error_deg'])

    worst = {}
    for i, row in enumerate(rows):
        name = row['accessory']
        if name not in worst or severity(row) > severity(rows[worst[name]]):
            worst[name] = i
    index = max(worst.values(), key=lambda i: severity(rows[i]))
    affected = sorted({row['accessory'] for row in rows if row['causes']})
    status = 'REVIEW' if affected else 'CLEAR'
    message = (f'Inspect {len(affected)} of {len(worst)} accessories.' if affected else 'No issue found at sampled poses.')
    return dict(status=status, message=message, affected=affected, worst={name: rows[i] for name, i in worst.items()}, index=index)
