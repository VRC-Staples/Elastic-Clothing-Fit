"""Conservative triangle separation and bounded, local garment repair in world units."""

from collections import defaultdict
from hashlib import sha256
from typing import NamedTuple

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


def _link_lift(delta, linked, fixed):
    for group in linked:
        moves = delta[group]
        delta[group] = moves[np.argmax(_dot(moves, moves))] if not fixed[group].any() else 0


def _spread_lift(points, faces, field, fixed, *, buried=None):
    """Diffuse the correction, not the garment, along triangle edges only."""
    src = faces.ravel()
    dst = faces[:, [1, 2, 0]].ravel()
    edge = points[src] - points[dst]
    change = field[src] - field[dst]
    squared = _dot(edge, edge)
    # Small, nearly uniform translations need no redistribution.
    gradient = 0.05
    if not np.any(_dot(change, change) > gradient**2 * squared):
        return

    length = np.sqrt(squared)
    n = len(points)
    # For a required gap, carry the lift along the fabric at the same
    # gradient that triggers diffusion. Keep the first attempt narrower.
    fade = 0.1 if buried is None else gradient
    requested = field[buried] if buried is not None and len(buried) else None
    _extend_lift(src, dst, fade * length, field, fixed)
    # Blend competing directions. Short edges follow each other more closely.
    # Use both directions even on boundaries. Recheck all contacts next pass.
    weight = 1 / length
    total = np.bincount(src, weight, minlength=n) + np.bincount(dst, weight, minlength=n)
    total[total == 0] = 1
    for _ in range(4):
        for axis in range(3):
            values = field[:, axis]
            neighbors = np.bincount(src, weight * values[dst], minlength=n) + np.bincount(dst, weight * values[src], minlength=n)
            values += 0.75 * (neighbors / total - values)
        field[fixed] = 0

    # A single buried corner delays all face contacts. Keep at least half
    # its requested outward component without undoing tangential smoothing.
    # Face shifts can compete at shared corners, so don't amplify them.
    if requested is not None:
        squared = _dot(requested, requested)
        shortfall = 0.5 * squared - _dot(field[buried], requested)
        lost = shortfall > 0
        if lost.any():
            field[buried[lost]] += (shortfall[lost] / squared[lost])[:, None] * requested[lost]


def _extend_lift(src, dst, fade, field, fixed):
    # Extend the dominant lift with a linear fade along the fabric. Starting
    # diffusion at zero across a thin fold can invert it before the two sides converge.
    size = np.linalg.norm(field, axis=1)
    n = len(field)
    owner = np.empty(n, dtype=np.int32)
    for _ in range(12):
        diff = size[src] - size[dst]
        forward = (diff > fade) & ~fixed[dst]
        reverse = (diff < -fade) & ~fixed[src]
        if not (forward.any() or reverse.any()):
            break
        a = np.concatenate((src[forward], dst[reverse]))
        b = np.concatenate((dst[forward], src[reverse]))
        reach = size[a] - np.concatenate((fade[forward], fade[reverse]))
        np.maximum.at(size, b, reach)
        best = size[b] == reach
        # Break exact ties by vertex index, independent of face order.
        owner.fill(n)
        np.minimum.at(owner, b[best], a[best])
        rows = np.flatnonzero(owner < n)
        motion = field[owner[rows]]
        field[rows] = motion * (size[rows] / np.linalg.norm(motion, axis=1))[:, None]


def lift_hidden_tips(points, corners, surface, gap, delta):
    """Probe crossed faces with clear corners. Keep the peak instead of averaging it away."""
    triangles = points[corners]
    centers = triangles.mean(axis=1)
    midpoints = (triangles + np.roll(triangles, 1, axis=1)) * 0.5
    # Sample the center, edge midpoints and halfway from the center to
    # each edge midpoint and corner. A contact can miss all three edges.
    centers = centers[:, None]
    probes = np.concatenate((centers, midpoints, (triangles + centers) * 0.5, (midpoints + centers) * 0.5), axis=1)
    peak = np.zeros(len(points))
    for ids, tri, normal, samples in zip(corners, triangles, _normals(triangles), probes):
        largest = 0.0
        for point in samples:
            near, outward, _, _ = surface.find_nearest(point)
            if near is None or (point - np.asarray(near)) @ outward >= 0:
                continue
            axis = normal if normal @ outward >= 0 else -normal
            # Reject grazing hits and remote surfaces, e.g. the opposite arm.
            radius = np.linalg.norm(tri - point, axis=1).min()
            _, exit_normal, _, distance = surface.ray_cast(point, axis, float(radius))
            if exit_normal is not None and axis @ exit_normal >= 0.3 and distance > largest:
                largest = distance
                lift = axis * (distance + gap)
        if largest:
            rows = ids[peak[ids] < largest]
            peak[rows] = largest
            delta[rows] = lift


def _face_shift(cloth, cn, obstacle, bn, target):
    # Prefer a common shift along the cloth normal for a hidden tip.
    # Use the obstacle plane when it needs less motion (steep cloth).
    cn = np.where((_dot(cn, bn) < 0)[:, None], -cn, cn)
    lift = target + _dot(obstacle - cloth[:, :1], cn[:, None]).max(axis=1)
    push = target - _dot(cloth - obstacle[:, :1], bn[:, None]).min(axis=1)
    return np.minimum(lift, push), np.where((lift <= push)[:, None], cn, bn)


def spread_local_lift(points, faces, body, pairs, movable, gap, delta, *, peak_limit=None):
    """Supplement inward vertex lifts with contacts through triangle interiors."""
    patch = faces[movable[faces].any(axis=1)]
    if not len(patch):
        return
    _normals(points[patch])  # Reject degenerate edges before inverse-length diffusion.
    if pairs:
        rows, obstacles = np.asarray(pairs, dtype=np.int32).T
        # An embedded corner already supplies a direction for this triangle.
        seeded = np.any(delta != 0, axis=1)
        use = movable[faces[rows]].any(axis=1) & ~seeded[faces[rows]].any(axis=1)
        if use.any():
            vertices, indices = body
            cloth = points[faces[rows[use]]]
            obstacle = vertices[indices[obstacles[use]]]
            size, direction = _face_shift(cloth, _normals(cloth), obstacle, _normals(obstacle), gap)
            # A tip often touches multiple faces. Apply its largest lift once per vertex.
            corners = faces[rows[use]]
            peak = np.zeros(len(points))
            np.maximum.at(peak, corners, size[:, None])
            pair, corner = np.nonzero(peak[corners] == size[:, None])
            delta[corners[pair, corner]] = direction[pair] * size[pair, None]
    delta[~movable] = 0
    if peak_limit is None:
        _spread_lift(points, patch, delta, ~movable)
    elif peak_limit:
        # Fade along fabric edges without averaging a small dent into its
        # neighbours. Leave some strain budget for competing lift directions.
        a, b = patch.ravel(), patch[:, [1, 2, 0]].ravel()
        fade = 0.7 * peak_limit * np.linalg.norm(points[a] - points[b], axis=1)
        _extend_lift(a, b, fade, delta, ~movable)


def taper_lift(points, patch, delta, limit):
    """Reduce large lifts toward adjacent smaller ones, never across a pin."""
    a = patch.ravel()
    b = patch[:, [1, 2, 0]].ravel()
    # The change in edge length cannot exceed the difference in endpoint
    # motions. Aim just inside the limit; Blender still checks the final mesh.
    length = np.linalg.norm(points[a] - points[b], axis=1)
    budget = length * (0.95 * limit)
    threshold = length * limit
    start = points[patch]
    reference = _normals(start)
    field = delta.copy()
    pull = np.empty(len(points))
    owner = np.empty(len(points), dtype=np.int32)
    for _ in range(24):
        distance = np.linalg.norm(field[a] - field[b], axis=1)
        q = start + field[patch]
        flipped = np.repeat(_dot(reference, np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])) <= 0, 3)
        # A skinny face can turn over even when its edges barely stretch.
        # Bring its corners toward a common translation, then revisit neighbors.
        bad = (distance > threshold) | flipped
        if not bad.any():
            break
        x, y = a[bad], b[bad]
        size = _dot(field, field)
        swap = (size[x] < size[y]) | ((size[x] == size[y]) & (x < y))
        high, low = np.where(swap, y, x), np.where(swap, x, y)
        fraction = np.ones(len(high))
        regular = ~flipped[bad]
        fraction[regular] -= budget[bad][regular] / distance[bad][regular]
        # Resolve competing edges deterministically, independent of face order.
        pull.fill(0)
        np.maximum.at(pull, high, fraction)
        strongest = fraction == pull[high]
        owner.fill(len(points))
        np.minimum.at(owner, high[strongest], low[strongest])
        rows = np.flatnonzero(owner < len(points))
        field[rows] += pull[rows, None] * (field[owner[rows]] - field[rows])
    return field


def interior_steps(start, corrected, patch, delta, limit, *, preserve_peak):
    """Spend only the remaining edge allowance, including edges to pinned rows.

    The caller can pin a conflicting triangle in delta between trials. Propagate
    the new constraints along connected edges before proposing the next step.
    """
    a, b = patch.ravel(), patch[:, [1, 2, 0]].ravel()
    length = np.linalg.norm(start[a] - start[b], axis=1)
    current = np.linalg.norm(corrected[a] - corrected[b], axis=1)
    if preserve_peak is not None:
        _extend_lift(a, b, 0.3 * limit * current, delta, ~preserve_peak)
    slack = np.maximum(0, limit * length - abs(current - length))
    scale = np.empty(len(delta))
    for _ in range(4):
        # The difference in endpoint motion bounds the change in length.
        # Scaling one endpoint can tighten an adjacent edge. The final
        # deformation check is authoritative even if relaxation stops early.
        for _ in range(16):
            # A lift across a short edge can travel farther than its length
            # changes. Only taper motions that actually exceed the cap.
            diff = np.linalg.norm(delta[a] - delta[b], axis=1)
            rows = np.flatnonzero(diff > slack)
            if not len(rows):
                break
            x, y = a[rows], b[rows]
            proposed = (corrected[x] + delta[x]) - (corrected[y] + delta[y])
            over = rows[np.abs(np.linalg.norm(proposed, axis=1) - length[rows]) > limit * length[rows]]
            if not len(over):
                break
            scale.fill(1)
            ratio = 0.98 * slack[over] / diff[over]
            np.minimum.at(scale, a[over], ratio)
            np.minimum.at(scale, b[over], ratio)
            delta *= scale[:, None]
        if not delta.any():
            return
        yield delta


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


class RepairRejected(ValueError):
    """A valid input placement could not meet the geometric limits."""


class RepairStalled(RepairRejected):
    """Movable contacts remain after the bounded correction passes."""


class EdgeChangeExceeded(RepairRejected):
    """An otherwise oriented correction stretched or compressed an edge too far."""


class ClearanceFinding(NamedTuple):
    """One evaluated garment triangle, not one count per body pair.

    contact_faces also fail the zero-gap separation test (touching or crossing).
    gap_faces separate at zero but lack a certificate at required_gap. They
    need not be closer than that gap in Euclidean distance. Neither predicate
    measures depth. inside_vertices records the independent signed-ray test.
    """
    triangle: int
    vertices: tuple[int, int, int]
    required_gap: float
    source: str
    contact_faces: tuple[int, ...]
    gap_faces: tuple[int, ...]
    inside_vertices: tuple[int, ...]

    @property
    def contact(self):
        """Match the zero-gap decision, including triangles wholly inside the body."""
        return bool(self.contact_faces or self.inside_vertices)


def _geometry_id(surface, coords, faces):
    # Bind both sets of row numbers to the actual evaluated geometry, not
    # mesh names, vertex counts, or the lifetime of a mutable NumPy buffer.
    return geometry_digest(surface.origin, surface.body, np.asarray(coords, dtype=np.float64), np.asarray(faces))


def geometry_digest(*arrays):
    digest = sha256()
    for array in arrays:
        digest.update(f'{array.shape}:{array.dtype}:'.encode())
        digest.update(np.ascontiguousarray(array))
    return digest.hexdigest()


class ClearanceAssessment(NamedTuple):
    """Snapshot of a successful query. Unlisted rows passed this predicate only."""
    geometry_id: str
    triangle_count: int
    findings: tuple[ClearanceFinding, ...]

    def require_geometry(self, surface, coords, faces):
        """Check before using these indices on another evaluation, even in the same pose."""
        if self.geometry_id != _geometry_id(surface, coords, faces):
            raise ValueError('Clearance findings belong to different evaluated geometry.')
        return self.findings


def _points(coords):
    points = np.asarray(coords, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError('Expected finite three-dimensional coordinates.')
    return points


class TriangleSurface:
    """Numerical checks on an outward-oriented, closed, non-self-intersecting body."""

    def __init__(self, coords, faces, *, close_pairs=_close_pairs):
        points = _points(coords)
        faces = np.asarray(faces)
        if faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu':
            raise ValueError('Body triangles must be integer vertex triples.')
        if faces.size and (faces.min() < 0 or faces.max() >= len(points)):
            raise ValueError('Body triangles must refer to body vertices.')
        self._prepare(points, faces.astype(np.int32, copy=False), close_pairs)

    def _prepare(self, points, faces, close_pairs):
        self.close_pairs = close_pairs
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

    def assess(self, coords, faces, minimum_clearance, *, region=None, region_clearance=None):
        """Explain Constrained checks without changing check(), repair or their costs.

        Use evaluated world coordinates and triangle order. Invalid geometry or
        requirements raise instead of returning a misleading empty assessment.
        """
        coords = _points(coords)
        faces = np.asarray(faces)
        margin = triangle_margins(len(coords), faces, minimum_clearance, region=region, region_clearance=region_clearance)
        margins = _margins(margin, len(faces))
        points = coords - self.origin
        t = points[faces]
        _normals(t)
        inside = self._inside(points)
        bad = inside[faces].any(axis=1)
        contact, gap = defaultdict(list), defaultdict(list)
        for rows, body_rows in self._contacts(t, margins):
            # Only classify pairs already flagged by the production predicate.
            # A separating axis at zero is not an exact distance measurement.
            touching = self.close_pairs(t[rows], self.body[body_rows], np.zeros(len(rows)))
            bad[rows] = True
            for row, obstacle, hit in zip(rows, body_rows, touching):
                (contact if hit else gap)[int(row)].append(int(obstacle))

        rows = np.flatnonzero(bad)
        # Derive provenance from membership, never from equality of gap values.
        membership = None if region is None else np.isin(faces[rows], region).sum(axis=1)
        sources = ('global', 'mixed', 'mixed', 'region')
        findings = []
        for i, row in enumerate(rows):
            vertices = tuple(map(int, faces[row]))
            findings.append(ClearanceFinding(
                int(row), vertices, float(margins[row]), 'global' if membership is None else sources[membership[i]],
                tuple(sorted(contact.get(row, ()))), tuple(sorted(gap.get(row, ()))),
                tuple(v for v in vertices if inside[v]),
            ))
        return ClearanceAssessment(_geometry_id(self, coords, faces), len(faces), tuple(findings))


class Surface(TriangleSurface):
    """Blender-backed nearest-point queries and repair on the checked body."""

    def __init__(self, coords, faces):
        from mathutils.bvhtree import BVHTree
        from . import deps

        # Blender supplies loop triangles; keep its existing conversion and
        # loose-vertex behavior without rescanning the mesh on every Preview.
        faces = np.asarray(faces, dtype=np.int32)
        points = np.asarray(coords, dtype=np.float64)
        self._prepare(points, faces, deps.contact_backend() or _close_pairs)
        self.nearest = BVHTree.FromPolygons((points - self.origin).tolist(), faces.tolist(), all_triangles=True)
        self.pad = max(1e-8, np.max(np.abs(self.body)) * 8 * np.finfo(np.float32).eps)

    def repair(self, coords, faces, margin, *, fixed=None, linked=(), wide=False):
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
            buried = np.flatnonzero(self._inside(points) & (floor > 0))
            delta = np.zeros_like(points)
            for vi in buried:
                nearest, normal, _, _ = self.nearest.find_nearest(points[vi])
                delta[vi] = np.asarray(nearest) - points[vi] + np.asarray(normal) * (floor[vi] + self.pad)
            if not len(buried):
                size = np.zeros(len(t))
                shifts = np.zeros((len(t), 3))
                for rows, face in self._contacts(t, margins):
                    d, direction = _face_shift(t[rows], normals[rows], self.body[face], self.normals[face], margins[rows] + self.pad)
                    np.maximum.at(size, rows, d)
                    best = d == size[rows]
                    shifts[rows[best]] = direction[best] * d[best, None]
                hit = size > 0
                if not hit.any():
                    if (_dot(normals, reference) <= 0).any():
                        raise RepairRejected('The correction would fold a triangle. Adjust the garment first.')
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
            delta[fixed] = 0
            # Seed the fabric at every attachment, then restore the common
            # translation after diffusion. Never infer links from proximity.
            _link_lift(delta, linked, fixed)
            if not delta.any() or fixed[buried].any():
                break
            if iteration == 12:
                raise RepairStalled('Cannot clear the body within the movement constraints. Check fixed groups, narrow gaps and the starting pose.')
            _spread_lift(points, faces, delta, fixed, buried=buried if wide else None)
            _link_lift(delta, linked, fixed)
            points += delta
        raise RepairRejected('Cannot clear the body. Check fixed groups, narrow gaps and the starting pose.')


def _positive_gap(value):
    gap = np.asarray(value)
    if gap.ndim or gap.dtype.kind not in 'iuf' or not 0 < float(gap) < np.inf:
        raise ValueError('Invalid minimum clearance.')
    return float(gap)


def triangle_margins(vertex_count, faces, minimum_clearance, *, region=None, region_clearance=None):
    """Resolve Constrained gaps in world units, using original mesh vertex indices.

    Omit both regional arguments for a scalar gap. Otherwise the regional gap
    replaces the global gap at every member, even if that vertex cannot move.
    Each triangle needs the largest of its three corner requirements.
    """
    if isinstance(vertex_count, bool) or not isinstance(vertex_count, (int, np.integer)) or vertex_count < 0:
        raise ValueError('Invalid clothing vertex count.')
    faces = np.asarray(faces)
    if faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu':
        raise ValueError('Triangles must be integer vertex triples.')
    if faces.size and (faces.min() < 0 or faces.max() >= vertex_count):
        raise ValueError('Triangles must refer to clothing vertices.')
    minimum = _positive_gap(minimum_clearance)
    if region is None and region_clearance is None:
        return minimum

    region = np.asarray(region)
    if region.ndim != 1 or not region.size or region.dtype.kind not in 'iu':
        raise ValueError('A clearance region requires a nonempty list of vertex indices.')
    if region.min() < 0 or region.max() >= vertex_count:
        raise ValueError('The clearance region must refer to clothing vertices.')
    local = _positive_gap(region_clearance)
    members = np.zeros(vertex_count, dtype=bool)
    members[region] = True
    # A stricter override needs one member; a looser one needs all three.
    corners = members[faces]
    use_region = corners.any(axis=1) if local > minimum else corners.all(axis=1)
    return np.where(use_region, local, minimum)


def _margins(margin, n, *, allow_zero=False):
    values = np.broadcast_to(np.asarray(margin, dtype=np.float64), (n,))
    if not np.all(np.isfinite(values) & ((values >= 0) if allow_zero else (values > 0))):
        raise ValueError('Invalid minimum clearance.')
    return values


def check_deformation(start, final, limit):
    """Include seam and rigid-group motion as well as clearance repair."""
    if not 0 <= limit <= 1:
        raise ValueError('Max Edge Change must be between 0% and 100%.')
    start = np.asarray(start, dtype=np.float64)
    final = np.asarray(final, dtype=np.float64)
    if start.shape != final.shape:
        raise ValueError('The correction must keep the same triangle corners.')
    with np.errstate(over='ignore', invalid='ignore'):
        if (_dot(_normals(start), _normals(final)) <= 0).any():
            raise RepairRejected('The correction would fold a triangle. Adjust the garment first.')
        before = np.linalg.norm(start - np.roll(start, 1, axis=1), axis=2)
        after = np.linalg.norm(final - np.roll(final, 1, axis=1), axis=2)
    if not np.all((before > 0) & (after > 0) & np.isfinite(before) & np.isfinite(after)):
        raise RepairRejected('The correction needs finite, nonzero edge lengths.')
    if (np.abs(after - before) > limit * before).any():
        raise EdgeChangeExceeded('The correction would exceed the edge stretch limit. Adjust the starting fit.')
