"""Independent, indexed evidence for one candidate. No Blender or proposal state."""

from dataclasses import dataclass

import numpy as np

from .clearance import ClearanceAssessment, _bounds_tree, _close_pairs, _dot, _pairs
from .diagnostics import diagnostic_areas


def overlaps(points, faces):
    """Unordered non-incident pairs. Coincidence is not an adjacency relation."""
    triangles = points[faces]
    result = set()
    for a, b in _pairs(_bounds_tree(triangles), triangles.min(axis=1), triangles.max(axis=1)):
        keep = a < b
        a, b = a[keep], b[keep]
        keep = ~(faces[a, :, None] == faces[b, None, :]).any(axis=(1, 2))
        a, b = a[keep], b[keep]
        if len(a):
            hit = _close_pairs(triangles[a], triangles[b], np.zeros(len(a)))
            result.update(zip(a[hit].tolist(), b[hit].tolist()))
    return frozenset(result)


def _distance_squared(points, triangles, normals):
    # The projected point is either in the triangle or closest to an edge.
    edge = np.roll(triangles, -1, axis=1) - triangles
    offset = points[:, None] - triangles
    t = np.clip(_dot(offset, edge) / _dot(edge, edge), 0, 1)
    to_segment = offset - t[:, :, None] * edge
    inside = (_dot(np.cross(edge, offset), normals[:, None]) >= 0).all(axis=1)
    return np.where(inside, _dot(offset[:, 0], normals) ** 2, _dot(to_segment, to_segment).min(axis=1))


def _distances(surface, points):
    """Nearest surface samples. Reuse the body hierarchy, never an N x M array."""
    order, levels = surface.tree
    best = np.full(len(points), np.inf)
    # Visit the closer child first, so the second usually prunes at its root.
    def visit(rows, nodes, level):
        if not level:
            ids = order[nodes]
            d = _distance_squared(points[rows], surface.body[ids], surface.normals[ids])
            best[rows] = np.minimum(best[rows], d)
            return
        low, high = levels[level - 1]
        children = nodes[:, None] * 2 + (0, 1)
        valid = children < len(low)
        children[~valid] = 0
        p = points[rows, None]
        offset = np.maximum(np.maximum(low[children] - p, p - high[children]), 0)
        bound = _dot(offset, offset)
        bound[~valid] = np.inf
        first = (bound[:, 1] < bound[:, 0]).astype(np.intp)
        for column in (first, 1 - first):
            index = np.arange(len(rows)), column
            keep = bound[index] < best[rows]
            if keep.any():
                visit(rows[keep], children[index][keep], level - 1)

    if len(points):
        visit(np.arange(len(points)), np.zeros(len(points), dtype=np.intp), len(levels) - 1)
    if not np.isfinite(best).all():
        raise ValueError('Unmeasured body distances.')
    return np.sqrt(best)


@dataclass(frozen=True, slots=True)
class Evidence:
    assessment: ClearanceAssessment
    samples: tuple
    far: tuple
    pairs: frozenset
    areas: tuple

    def report(self):
        return dict(geometry_id=self.assessment.geometry_id, findings=[row._asdict() for row in self.assessment.findings],
                    distance_samples=self.samples, far_triangles=self.far, overlaps=sorted(self.pairs),
                    areas=[dict(component=a.component, area=a.number, triangles=a.triangles) for a in self.areas])


def measure(surface, points, faces, minimum, region, regional, group, maximum):
    result = surface.assess(points, faces, minimum, region=region, region_clearance=regional)
    local = points - surface.origin
    ids = np.arange(len(points)) if maximum else np.asarray(sorted({v for f in result.findings for v in f.vertices}), dtype=np.intp)
    distance = _distances(surface, local[ids])
    samples = tuple(zip(ids.tolist(), distance.tolist()))
    far = ()
    if maximum:
        loose = (distance[faces] > maximum).any(axis=1)
        loose[[f.triangle for f in result.findings]] = False
        far = tuple(np.flatnonzero(loose).tolist())
    pairs = overlaps(local, faces)
    areas = diagnostic_areas(points, faces, result.findings, group=group, far=far, overlaps={i for pair in pairs for i in pair}, maximum=maximum)
    return Evidence(result, samples, far, pairs, areas)


def changes(before, after, tolerance):
    """Compare witnesses on the same material rows, not numbers of areas or hits."""
    old = {f.triangle: f for f in before.assessment.findings}
    new = {f.triangle: f for f in after.assessment.findings}
    previous, current = dict(before.samples), dict(after.samples)
    worse = new.keys() - old.keys()
    better = old.keys() - new.keys()
    transferred = set()
    for i in old.keys() & new.keys():
        a, b = old[i], new[i]
        inside = set(b.inside_vertices)
        if inside.difference(a.inside_vertices) or (b.contact and not a.contact):
            worse.add(i)
        elif set(b.contact_faces).difference(a.contact_faces) or (not a.contact and set(b.gap_faces).difference(a.gap_faces)):
            transferred.add(i)
        elif any(current[v] > previous[v] + tolerance for v in inside):
            worse.add(i)
        elif a.contact and not b.contact or inside != set(a.inside_vertices) or any(
                current[v] + tolerance < previous[v] for v in inside):
            better.add(i)
        elif not a.contact and any(current[v] + tolerance < min(a.required_gap, previous[v]) for v in b.vertices):
            worse.add(i)
    return old.keys() - new.keys(), new.keys(), better, worse, transferred
