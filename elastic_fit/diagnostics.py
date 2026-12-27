"""Read-only summaries of one evaluated triangulation. No fitting or Blender state."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class Requirement:
    source: str
    gap: float
    triangles: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Role:
    kind: str
    name: str
    vertices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Area:
    component: int
    number: int
    triangles: tuple[int, ...]
    vertices: tuple[int, ...]
    bounds: tuple[tuple[float, ...], tuple[float, ...]]
    contact_triangles: tuple[int, ...]
    near_triangles: tuple[int, ...]
    inside_vertices: tuple[int, ...]
    contact_faces: tuple[int, ...]
    gap_faces: tuple[int, ...]
    requirements: tuple[Requirement, ...]
    group: str
    roles: tuple[Role, ...]
    far_triangles: tuple[int, ...]
    overlap_triangles: tuple[int, ...]
    distorted_edges: tuple[tuple[int, int], ...]
    unmeasured_vertices: tuple[int, ...]
    missing_weights: tuple[int, ...]
    guidance: str
    limitations: tuple[str, ...]


def _edge_ids(a, b, size):
    return np.minimum(a, b).astype(np.int64) * size + np.maximum(a, b)


def _components(faces, size):
    """Minimum triangle index per edge-connected component, including tessellation diagonals."""
    edges = _edge_ids(faces, faces[:, [1, 2, 0]], size).ravel()
    order = edges.argsort(kind='stable')
    edges = edges[order]
    same = edges[:-1] == edges[1:]
    # Consecutive pairs join every incident face even on a non-manifold edge.
    # A fan of k faces requires k-1 links, not a clique of k*(k-1)/2.
    left, right = order[:-1][same] // 3, order[1:][same] // 3
    parent = np.arange(len(faces), dtype=np.int32)
    while True:
        a, b = parent[left], parent[right]
        if np.array_equal(a, b):
            return parent
        np.minimum.at(parent, np.maximum(a, b), np.minimum(a, b))
        parent = parent[parent]


def _islands(faces, size, rows):
    whole = _components(faces, size)
    components = np.searchsorted(np.unique(whole), whole[rows]) + 1
    # Rebuild incidence on the subset: a clear face between two affected
    # faces in a non-manifold fan must not break their shared edge.
    roots = whole if len(rows) == len(faces) else _components(faces[rows], size)
    order = np.lexsort((roots, components))
    ordered = roots[order]
    previous = number = 0
    for indices in np.split(order, np.flatnonzero(ordered[1:] != ordered[:-1]) + 1):
        component = int(components[indices[0]])
        number = number + 1 if component == previous else 1
        previous = component
        yield component, number, rows[indices]


def _guidance(*, roles, contact, near, regional, far, overlap, edges, unknown, weights, unsigned, warning, conflict):
    # Prioritize gaps in the evidence and restrictions on editing. Nothing
    # here identifies the cause of a collision or certifies a correction.
    if warning:
        return 'Review the unavailable regional check before deciding on a correction.'
    if unknown:
        return 'Check the unmeasured vertices and body surface before editing.'
    if conflict:
        return 'Check the intended spacing: the inspection maximum is below the minimum here.'
    if weights:
        return 'Inspect deform weights and modifier masks here before changing the shape.'
    if any(role.kind in {'pinned', 'preserved', 'frozen'} for role in roles):
        return 'Review the protected vertices here before moving this area.'
    if any(role.kind in {'linked', 'seam', 'rigid', 'attachment', 'anchor'} for role in roles):
        return 'Check the linked parts together before moving either side.'
    if overlap:
        return 'Inspect the overlapping fabric and intended layer order.'
    if contact:
        return 'Compare local placement with the body before changing the shape.'
    if near:
        if unsigned:
            return 'Inspect the sampled gap and which side of the body the fabric lies on.'
        if regional:
            return 'Review the local gap and group boundary before changing the global gap.'
        return 'Inspect local spacing. The check did not establish the requested gap.'
    if edges:
        return 'Compare these edges with the starting shape before adjusting the fit.'
    if far:
        return 'Check whether this area is meant to hang loose.'
    raise ValueError('Cannot describe an area without evidence.')


def diagnostic_areas(points, faces, findings, *, group='', roles=(), far=(), overlaps=(), distorted=(),
                     unmeasured=(), missing_weights=(), unsigned=False, warning='', extra_requirements=None, maximum=0):
    """Group already measured rows. Roles and body witnesses never create mesh links.

    `extra_requirements` resolves the gap for rows flagged only by other checks.
    Its output is context, not an additional failed clearance test.
    """
    points, faces = np.asarray(points), np.asarray(faces)
    size = len(points)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError('Expected finite garment coordinates.')
    if (faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu'
            or faces.size and (faces.min() < 0 or faces.max() >= size)
            or np.any(faces == faces[:, [1, 2, 0]])):
        raise ValueError('Expected three distinct garment vertex indices per triangle.')
    evidence = {f.triangle: f for f in findings}
    if evidence and (min(evidence) < 0 or max(evidence) >= len(faces)):
        raise ValueError('Finding outside the evaluated garment.')
    far, overlaps = set(map(int, far)), set(map(int, overlaps))
    unknown, weights = set(map(int, unmeasured)), set(map(int, missing_weights))
    affected = set(evidence) | far | overlaps
    if unknown or weights:
        affected.update(np.flatnonzero(np.isin(faces, list(unknown | weights)).any(axis=1)))
    changes = defaultdict(list)
    if len(distorted):
        a, b = np.asarray(distorted).T
        keys = _edge_ids(a, b, size)
        incident = np.isin(_edge_ids(faces, faces[:, [1, 2, 0]], size), keys)
        for row, col in zip(*np.nonzero(incident)):
            edge = int(faces[row, col]), int(faces[row, (col + 1) % 3])
            changes[row].append(tuple(sorted(edge)))
        affected.update(changes)
    if not affected:
        return ()
    requirements = {i: (f.source, f.required_gap) for i, f in evidence.items()}
    if extra_requirements and len(affected) > len(evidence):
        other = sorted(affected.difference(evidence))
        requirements.update(zip(other, extra_requirements(faces[other]), strict=True))
    memberships = defaultdict(set)
    for kind, name, indices in roles:
        memberships[kind, name].update(map(int, indices))
    roles_by_name = sorted(memberships.items())
    result = []
    for component, number, rows in _islands(faces, size, np.asarray(sorted(affected))):
        triangles = tuple(map(int, rows))
        indices = np.unique(faces[rows])
        vertices = tuple(map(int, indices))
        coords = points[indices]
        bounds = tuple(map(float, coords.min(axis=0))), tuple(map(float, coords.max(axis=0)))
        local = tuple(Role(kind, name, tuple(sorted(hit))) for (kind, name), members in roles_by_name if (hit := members.intersection(vertices)))
        reports = [evidence[i] for i in triangles if i in evidence]
        contact = tuple(f.triangle for f in reports if f.contact)
        near = tuple(f.triangle for f in reports if not f.contact)
        inside = tuple(sorted({v for f in reports for v in f.inside_vertices}))
        touches = tuple(sorted({i for f in reports for i in f.contact_faces}))
        gaps = tuple(sorted({i for f in reports for i in f.gap_faces}))
        by_gap = defaultdict(list)
        for i in triangles:
            if i in requirements:
                by_gap[requirements[i]].append(i)
        rules = tuple(Requirement(source, gap, tuple(ids)) for (source, gap), ids in sorted(by_gap.items()))
        region = group if any(rule.source != 'global' for rule in rules) else ''
        loose = tuple(i for i in triangles if i in far)
        crossing = tuple(i for i in triangles if i in overlaps)
        edges = tuple(sorted({edge for i in triangles for edge in changes.get(i, ())}))
        skipped = tuple(sorted(unknown.intersection(vertices)))
        unbound = tuple(sorted(weights.intersection(vertices)))
        limits = [warning] if warning else []
        if unsigned:
            limits.append('Unsigned vertex samples only; inside and triangle clearance unknown.')
        elif near:
            limits.append('Gap not certified; no exact distance measured.')
        if loose:
            limits.append('Maximum gap sampled at vertices only.')
        if skipped:
            limits.append('Some vertex gaps are unknown.')
        if unbound:
            limits.append('Missing group weights do not prove a binding defect.')
        conflict = maximum > 0 and any(rule.gap > maximum for rule in rules)
        if conflict:
            limits.append('Maximum Gap is a diagnostic limit, not a solver constraint.')
        guidance = _guidance(roles=local, contact=contact, near=near, regional=region, far=loose, overlap=crossing,
                             edges=edges, unknown=skipped, weights=unbound, unsigned=unsigned, warning=warning, conflict=conflict)
        result.append(Area(
            component=component, number=number, triangles=triangles, vertices=vertices, bounds=bounds,
            contact_triangles=contact, near_triangles=near, inside_vertices=inside, contact_faces=touches, gap_faces=gaps,
            requirements=rules, group=region, roles=local, far_triangles=loose, overlap_triangles=crossing,
            distorted_edges=edges, unmeasured_vertices=skipped, missing_weights=unbound, guidance=guidance, limitations=tuple(limits),
        ))
    return tuple(result)
