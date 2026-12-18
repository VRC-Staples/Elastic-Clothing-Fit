"""Conservative triangle separation and bounded, local garment repair in world units."""

import numpy as np


def triangles(mesh):
    mesh.calc_loop_triangles()
    faces = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get('vertices', faces.ravel())
    return faces


def _dot(a, b):
    return np.einsum('...i,...i->...', a, b)


def _normals(t):
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    size = np.linalg.norm(n, axis=1)
    if not len(size) or not np.all(np.isfinite(size) & (size > 0)):
        raise ValueError('Use meshes with finite coordinates and nonzero triangle areas.')
    return n / size[:, None]


def _bounds_tree(t):
    # Spatially order leaves once. Each parent contains both child boxes, including
    # the last unpaired leaf of an odd level. No dense cloth-by-body product.
    low, high = t.min(axis=1), t.max(axis=1)
    center = (low + high) * 0.5
    span = np.ptp(center, axis=0)
    cells = ((center - center.min(axis=0)) * (1023 / np.where(span > 0, span, 1))).astype(np.uint32)
    morton = np.zeros(len(t), dtype=np.uint32)
    for bit in range(10):
        for axis in range(3):
            morton |= ((cells[:, axis] >> bit) & 1) << (3 * bit + axis)
    order = morton.argsort()
    low, high = low[order], high[order]
    levels = [(low, high)]
    while len(low) > 1:
        start = np.arange(0, len(low), 2)
        low = np.minimum.reduceat(low, start)
        high = np.maximum.reduceat(high, start)
        levels.append((low, high))
    return order, levels


def _pairs(tree, lo, hi):
    order, levels = tree
    # Limit peak memory even for broad faces and dense overlapping panels.
    for start in range(0, len(lo), 4096):
        query = np.arange(start, min(start + 4096, len(lo)))
        pending = [(len(levels) - 1, query, np.zeros_like(query))]
        while pending:
            level, row, node = pending.pop()
            lower, upper = levels[level]
            keep = node < len(lower)
            row, node = row[keep], node[keep]
            mask = ((lo[row] <= upper[node]) & (hi[row] >= lower[node])).all(axis=1)
            if not mask.any():
                continue
            row, node = row[mask], node[mask]
            if level == 0:
                yield row, order[node]
                continue
            for offset in range(0, len(row), 8192):
                block = slice(offset, offset + 8192)
                child = np.repeat(2 * node[block], 2)
                child[1::2] += 1
                pending.append((level - 1, np.repeat(row[block], 2), child))


def _close_pairs(a, b, margin):
    # A unit axis with disjoint projections separated by the margin certifies
    # the entire pair. Lack of such a witness is conservative, not exact depth.
    ae = np.roll(a, -1, axis=1) - a
    be = np.roll(b, -1, axis=1) - b
    an = np.cross(ae[:, 0], ae[:, 1])
    bn = np.cross(be[:, 0], be[:, 1])
    cross = np.cross(ae[:, :, None], be[:, None, :]).reshape(len(a), 9, 3)
    axes = np.concatenate((an[:, None], bn[:, None], cross, np.cross(an[:, None], ae), np.cross(bn[:, None], be)), axis=1)
    origin = a[:, :1]
    ap = (a - origin) @ axes.transpose(0, 2, 1)
    bp = (b - origin) @ axes.transpose(0, 2, 1)
    gap = np.maximum(ap.min(axis=1) - bp.max(axis=1), bp.min(axis=1) - ap.max(axis=1))
    return ~((gap > 0) & (gap >= margin[:, None] * np.linalg.norm(axes, axis=2))).any(axis=1)


class Surface:
    """An outward-oriented, closed body. Do not use open or self-intersecting shells."""

    def __init__(self, coords, faces):
        from mathutils.bvhtree import BVHTree
        from . import deps

        self.close_pairs = deps.contact_backend() or _close_pairs
        faces = np.asarray(faces, dtype=np.int32)
        points = np.asarray(coords, dtype=np.float64)
        self.body = points[faces]
        self.normals = _normals(self.body)
        # Keep the float32 BVH and safety pad local to the shell, ignoring loose vertices.
        self.origin = (self.body.min(axis=(0, 1)) + self.body.max(axis=(0, 1))) * 0.5
        self.body -= self.origin
        edges = faces.ravel().astype(np.int64) * len(points) + faces[:, [1, 2, 0]].ravel()
        reverse = edges % len(points) * len(points) + edges // len(points)
        ordered = np.sort(edges)
        if np.any(ordered[1:] == ordered[:-1]) or not np.array_equal(ordered, np.sort(reverse)):
            raise ValueError('Constrained fit needs a closed body with consistent face winding. Close open edges or use Classic.')
        a, b, c = (self.body - self.body[0, 0]).transpose(1, 0, 2)
        if _dot(a, np.cross(b, c)).sum() <= 0:
            raise ValueError('Recalculate the body normals outside before fitting.')
        self.tree = _bounds_tree(self.body)
        self.nearest = BVHTree.FromPolygons((points - self.origin).tolist(), faces.tolist(), all_triangles=True)
        self.pad = max(1e-8, np.max(np.abs(self.body)) * 8 * np.finfo(np.float32).eps)

    def _inside(self, points):
        # Count signed intersections with a +X ray. A half-open projected edge
        # rule counts a shared diagonal once. Surface contact is checked separately.
        high = points.copy()
        high[:, 0] = np.inf
        count = np.zeros(len(points), dtype=np.int32)
        for row, face in _pairs(self.tree, points, high):
            t = self.body[face]
            normal = self.normals[face]
            sign = np.sign(normal[:, 0])
            rays = points[row]
            hit = _dot(t[:, 0] - rays, normal) * sign > 0
            origin = rays[:, 1:]
            for i in range(3):
                a, b = t[:, i, 1:], t[:, (i + 1) % 3, 1:]
                # Use the ray as origin. Reversing a shared edge swaps the
                # same two products, so roundoff cannot make both faces miss.
                u, v = a - origin, b - origin
                side = (u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) * sign
                edge = (b - a) * sign[:, None]
                inclusive = (edge[:, 1] > 0) | ((edge[:, 1] == 0) & (edge[:, 0] < 0))
                hit &= (side > 0) | ((side == 0) & inclusive)
            np.add.at(count, row[hit], sign[hit].astype(np.int32))
        return count != 0

    def _contacts(self, t, margins):
        for row, face in _pairs(self.tree, t.min(axis=1) - margins[:, None], t.max(axis=1) + margins[:, None]):
            hit = self.close_pairs(t[row], self.body[face], margins[row])
            if hit.any():
                yield row[hit], face[hit]

    def check(self, coords, faces, margin):
        points = np.asarray(coords, dtype=np.float64) - self.origin
        t = points[faces]
        _normals(t)
        bad = self._inside(points)[faces].any(axis=1)
        for rows, _ in self._contacts(t, _margins(margin, len(t), allow_zero=True)):
            bad[rows] = True
        return int(bad.sum())

    def repair(self, coords, faces, margin, *, fixed=None, linked=()):
        coords = np.asarray(coords, dtype=np.float64)
        points = coords - self.origin
        faces = np.asarray(faces, dtype=np.int32)
        margins = _margins(margin, len(faces))
        start = points[faces]
        reference = _normals(start)
        floor = np.zeros(len(points))
        np.maximum.at(floor, faces, margins[:, None])
        if fixed is None:
            fixed = np.zeros(len(points), dtype=bool)
        for iteration in range(13):
            t = points[faces]
            normals = _normals(t)
            inside = self._inside(points) & (floor > 0)
            delta = np.zeros_like(points)
            for vi in np.flatnonzero(inside):
                nearest, normal, _, _ = self.nearest.find_nearest(points[vi])
                delta[vi] = np.asarray(nearest) - points[vi] + np.asarray(normal) * (floor[vi] + self.pad)
            if not inside.any():
                # Prefer a common shift along the cloth normal for a hidden tip.
                # Use the obstacle plane when it needs less motion (steep cloth).
                size = np.zeros(len(t))
                shifts = np.zeros((len(t), 3))
                for rows, face in self._contacts(t, margins):
                    bn = self.normals[face]
                    cn = normals[rows].copy()
                    cn[_dot(cn, bn) < 0] *= -1
                    target = margins[rows] + self.pad
                    lift = target + _dot(self.body[face] - t[rows, :1], cn[:, None]).max(axis=1)
                    push = target - _dot(t[rows] - self.body[face, :1], bn[:, None]).min(axis=1)
                    d = np.minimum(lift, push)
                    direction = np.where((lift <= push)[:, None], cn, bn)
                    np.maximum.at(size, rows, d)
                    best = d == size[rows]
                    shifts[rows[best]] = direction[best] * d[best, None]
                hit = size > 0
                if not hit.any():
                    if (_dot(normals, reference) <= 0).any():
                        raise ValueError('The correction would fold a triangle. Adjust the garment first.')
                    if not iteration:
                        return coords
                    points += self.origin
                    points[fixed] = coords[fixed]
                    return points
                # Move shared vertices once, not once per incident triangle.
                weight = np.bincount(faces[hit].ravel(), minlength=len(points))
                for col in faces[hit].T:
                    np.add.at(delta, col, shifts[hit])
                delta /= np.maximum(weight[:, None], 1)
            for group in linked:
                moves = delta[group]
                delta[group] = moves[np.argmax(_dot(moves, moves))] if not fixed[group].any() else 0
            delta[fixed] = 0
            if iteration == 12 or not delta.any():
                break
            points += delta
        raise ValueError('Cannot clear the body within the movement constraints. Check fixed groups, narrow gaps and the starting pose.')


def _margins(margin, n, *, allow_zero=False):
    values = np.broadcast_to(np.asarray(margin, dtype=np.float64), (n,))
    if not np.all(np.isfinite(values) & ((values >= 0) if allow_zero else (values > 0))):
        raise ValueError('Invalid minimum clearance.')
    return values


def check_deformation(start, final, limit):
    """Include seam and rigid-group motion as well as clearance repair."""
    if (_dot(_normals(start), _normals(final)) <= 0).any():
        raise ValueError('The correction would fold a triangle. Adjust the garment first.')
    before = np.linalg.norm(start - np.roll(start, 1, axis=1), axis=2)
    after = np.linalg.norm(final - np.roll(final, 1, axis=1), axis=2)
    if (np.abs(after - before) > limit * before).any():
        raise ValueError('The correction would exceed the edge stretch limit. Adjust the starting fit.')
