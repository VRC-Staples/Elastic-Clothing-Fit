"""Bounded garment self-interaction screen for straight world-space vertex paths."""

from collections import deque
from itertools import combinations

import numpy as np

from .clearance import _bounds_tree, _pairs


_ROUNDOFF = 64 * np.finfo(np.float64).eps
_MAX_DEPTH = 8
_MAX_INTERVALS = 63
_CORNER_EDGES = np.array(tuple(combinations(range(4), 2))).T
_CORNER_FACES = np.array(tuple(combinations(range(4), 3))).T


def _unit(axes):
    lengths = np.hypot.reduce(axes, axis=-1, keepdims=True)
    return np.divide(axes, lengths, out=np.zeros_like(axes), where=lengths > 0)


def _edges(triangle):
    return np.roll(triangle, -1, axis=0) - triangle


def _normal(edges):
    return np.cross(edges[0], edges[1])


def _pair_axes(pair):
    edges = np.roll(pair, -1, axis=2) - pair
    a, b = edges[:, 0], edges[:, 1]
    normals = np.cross(edges[:, :, 0], edges[:, :, 1])
    cross = np.cross(a[:, :, None], b[:, None]).reshape(-1, 9, 3)
    return _unit(np.concatenate((normals, cross, np.cross(normals[:, :1], a), np.cross(normals[:, 1:], b)), axis=1))


def _gaps(pair, axes):
    projections = pair.reshape(-1, 6, 3) @ axes.swapaxes(1, 2)
    ap, bp = projections[:, :3], projections[:, 3:]
    return np.stack((ap.min(axis=1) - bp.max(axis=1), bp.min(axis=1) - ap.max(axis=1)), axis=1)


def layer_axes(start, faces, pairs, tolerance):
    """Choose an original strict separator from the first sheet toward the second."""
    pair = start[faces[pairs]]
    pair -= pair[:, :1, :1].copy()
    axes = _pair_axes(pair)
    gaps = _gaps(pair, axes)
    best = gaps.max(axis=1)
    row = np.arange(len(pairs)), best.argmax(axis=1)
    if not np.all(best[row] > tolerance):
        return None
    reverse, forward = gaps.transpose(1, 0, 2)
    return axes[row] * np.where(forward[row] > reverse[row], 1., -1.)[:, None]


def _disjoint(start, mid, stop, margin):
    axes = _pair_axes(mid)

    # Each vertex-pair projection difference is linear, so the same direction
    # and sign at both ends separate the triangles throughout the interval.
    return ((_gaps(start, axes) > margin) & (_gaps(stop, axes) > margin)).any(axis=(1, 2))


def _corner_clear(start, mid, stop, margin):
    # The triangles already meet at their shared trajectory. Look for a plane
    # through it that puts the remaining corners strictly on opposite sides.
    # If the signed rays admit such a plane at mid, the closest hull point to
    # the origin lies on a vertex, edge, or triangular face of these four rays.
    rays = _unit(mid.reshape(-1, 4, 3))
    p, q = rays[:, _CORNER_EDGES].swapaxes(0, 1)
    direction = _unit(q - p)
    edge = p - (p * direction).sum(axis=2, keepdims=True) * direction
    p, q, r = rays[:, _CORNER_FACES].swapaxes(0, 1)
    axes = _unit(np.concatenate((rays, edge, np.cross(q - p, r - p)), axis=1))
    projected = np.stack((start, stop), axis=1).reshape(-1, 8, 3) @ axes.swapaxes(1, 2)
    return ((projected > margin).all(axis=1) | (projected < -margin).all(axis=1)).any(axis=1)


def _edge_clear(start, mid, stop, margin):
    # After subtracting the shared corner, rows are the edge and both tips.
    # Opposite signs of the cross products rule out positively collinear
    # directions around the shared edge (the only possible overlap there).
    def cross(a, b):
        return np.cross(a[:, :1], b[:, 1:])

    normals = _unit(cross(mid, mid))
    axis = _unit(normals[:, 1] - normals[:, 0])
    # Quadratic Bernstein coefficients bound the cross products on [0, 1].
    mixed = (cross(start, stop) + cross(stop, start)) * 0.5
    coefficients = np.stack((cross(start, start), mixed, cross(stop, stop)), axis=1)
    projections = (coefficients @ axis[:, None, :, None]).squeeze(-1)
    return ((projections[:, :, :1] < -margin) & (projections[:, :, 1:] > margin)).all(axis=(1, 2))


def _transverse(a, b, margin):
    edges = _edges(b)
    cross = _normal(edges)
    area = np.hypot.reduce(cross)
    if area <= margin * np.hypot.reduce(edges, axis=1).max():
        return False
    normal = cross / area
    distance = (a - b[0]) @ normal
    other = np.roll(distance, -1)
    crossing = ((distance > margin) & (other < -margin)) | ((distance < -margin) & (other > margin))
    if not crossing.any():
        return False
    t = distance[crossing] / (distance[crossing] - other[crossing])
    hit = a[crossing] + t[:, None] * _edges(a)[crossing]
    inward = _unit(np.cross(normal, edges))
    return (((hit[:, None] - b) * inward).sum(axis=2) > margin).all(axis=1).any()


def _projected_core(triangle, normal, margin):
    # Shrink about the centroid so each point of the core stays at least
    # margin from each side of the projected triangle.
    axes = _unit(np.cross(normal, _edges(triangle)))
    center = triangle.mean(axis=0)
    distance = abs(((center - triangle) * axes).sum(axis=1)).min()
    if distance <= margin:
        return None
    return center + (triangle - center) * (1 - margin / distance), axes


def _translation_crossing(start, stop, margin):
    # The caller established constant per-triangle velocities. In B's frame
    # bracket the instant(s) A crosses B's plane. Endpoint triangles can be
    # disjoint and neither triangle need have a corner inside the other.
    start = start - start[1, 0]
    stop = stop - stop[1, 0]
    normal = _unit(_normal(_edges(start[1])))
    begin, end = start[0] @ normal, stop[0] @ normal
    if (begin < -2 * margin).all():
        begin, end = -begin, -end
    if not ((begin > 2 * margin).all() and (end < -2 * margin).all()):
        return False
    speed = begin - end
    lo = ((begin - 2 * margin) / speed).min()
    hi = ((begin + 2 * margin) / speed).max()
    delta = stop[0] - start[0]
    planar_delta = delta - (delta @ normal)[:, None] * normal
    center = (lo + hi) * 0.5
    slack = (hi - lo) * 0.5 * np.hypot.reduce(planar_delta, axis=1).max()
    a = _projected_core(start[0] + center * delta, normal, margin + slack)
    b = _projected_core(start[1], normal, margin)
    if a is None or b is None:
        return False
    # An interior common projected point stays in both triangles through the
    # bracket. The ordering along that line reverses, witnessing a crossing.
    axes = np.concatenate((a[1], b[1]))
    ap, bp = a[0] @ axes.T, b[0] @ axes.T
    return (np.minimum(ap.max(axis=0), bp.max(axis=0)) - np.maximum(ap.min(axis=0), bp.min(axis=0)) > margin).all()


def _classify(start, stop, labels, tolerance):
    translating = np.array_equal(start - start[:, :1], stop - stop[:, :1])

    # A linearly moving origin preserves every relative path. Work at a local
    # scale so normal and axis calculations do not square world magnitudes.
    start = start - start[0, 0]
    stop = stop - stop[0, 0]
    if np.array_equal(start, stop):
        return None  # No relative change, including any existing contact.
    scale = float(max(np.abs(start).max(), np.abs(stop).max()))
    if not scale:
        return 'uncertain'
    start /= scale
    stop /= scale
    margin = max(tolerance / scale, _ROUNDOFF)
    a, b = np.nonzero(labels[0, :, None] == labels[1, None, :])
    if len(a) > 2 or len(set(a)) != len(a) or len(set(b)) != len(b):
        return 'uncertain'
    if not len(a) and translating and _translation_crossing(start, stop, margin):
        return 'blocked'

    if len(a) == 2:
        edge = (np.array([0, 0, 1]), np.array([a[1], 3 - a.sum(), 3 - b.sum()]))

        def separated(lo, mid, hi):
            shapes = ((pair[edge] - pair[0, a[0]])[None] for pair in (lo, mid, hi))
            return _edge_clear(*shapes, margin)[0]
    elif len(a) == 1:
        keep = np.ones((2, 3), dtype=bool)
        keep[0, a[0]] = keep[1, b[0]] = False
        signs = np.array([1, -1])[:, None, None]

        def separated(lo, mid, hi):
            shapes = ((pair[keep] - pair[0, a[0]]).reshape(1, 2, 2, 3) * signs for pair in (lo, mid, hi))
            return _corner_clear(*shapes, margin)[0]
    else:
        def separated(lo, mid, hi):
            return _disjoint(lo[None], mid[None], hi[None], margin)[0]

    def crosses(pair):
        return _transverse(pair[0], pair[1], margin) or _transverse(pair[1], pair[0], margin)

    if crosses(start) or crosses(stop):
        return 'blocked'
    intervals = deque([(start, stop, 0)])
    unresolved = False
    # Explore both sides before spending more work near an ambiguous contact.
    for _ in range(_MAX_INTERVALS):
        if not intervals:
            break
        lo, hi, depth = intervals.popleft()
        mid = (lo + hi) * 0.5
        if separated(lo, mid, hi):
            continue
        if crosses(mid):
            return 'blocked'
        if depth == _MAX_DEPTH or np.abs(hi - lo).max() <= margin:
            unresolved = True
        else:
            intervals.extend(((lo, mid, depth + 1), (mid, hi, depth + 1)))
    if intervals or unresolved:
        return 'uncertain'
    return None


def _joined_rows(points, final, seams):
    labels = np.arange(len(points))
    changed = set()

    def root(row):
        while row != labels[row]:
            labels[row] = labels[labels[row]]
            row = labels[row]
        return row

    for a, b in seams:
        if not (isinstance(a, (int, np.integer)) and isinstance(b, (int, np.integer)) and
                0 <= a < len(points) and 0 <= b < len(points)):
            raise ValueError('Invalid joined seam rows.')
        if np.array_equal(points[a], points[b]) and np.array_equal(final[a], final[b]):
            child = root(b)
            labels[child] = root(a)
            changed.add(child)
    for row in changed:
        labels[row] = root(row)
    return labels


def _unresolved(start, stop, labels, tolerance):
    """Cull only pairs certified over the entire step, never by vertex speed alone."""
    start -= start[:, :1, :1].copy()
    stop -= stop[:, :1, :1].copy()
    remaining = (start != stop).any(axis=(1, 2, 3))
    scale = np.maximum(abs(start).max(axis=(1, 2, 3)), abs(stop).max(axis=(1, 2, 3)))
    scale[~remaining] = 1.
    start /= scale[:, None, None, None]
    stop /= scale[:, None, None, None]
    # Leave borderline decisions to the original per-pair crossing tests.
    margin = (np.maximum(tolerance / scale, _ROUNDOFF) + _ROUNDOFF)[:, None, None]
    shared = labels[:, 0, :, None] == labels[:, 1, None, :]
    count = shared.sum(axis=(1, 2))
    plain = np.flatnonzero(remaining & (count == 0))
    if len(plain):
        lo, hi = start[plain], stop[plain]
        remaining[plain] = ~_disjoint(lo, (lo + hi) * .5, hi, margin[plain])

    corners = np.flatnonzero(remaining & (count == 1))
    if len(corners):
        i, a, b = np.nonzero(shared[corners])
        keep = np.ones((len(i), 2, 3), dtype=bool)
        keep[i, 0, a] = keep[i, 1, b] = False

        def rays(pair):
            relative = pair[corners] - pair[corners, 0, a][:, None, None]
            relative[:, 1] *= -1
            return relative[keep].reshape(-1, 4, 3)

        lo, hi = rays(start), rays(stop)
        remaining[corners] = ~_corner_clear(lo, (lo + hi) * .5, hi, margin[corners])

    # Repeated labels must not grant a shared-edge exemption.
    edges = np.flatnonzero(remaining & (count == 2))
    if len(edges):
        _, a, b = np.nonzero(shared[edges])
        a, b = a.reshape(-1, 2), b.reshape(-1, 2)
        valid = (a[:, 0] != a[:, 1]) & (b[:, 0] != b[:, 1])
        edges, a, b = edges[valid], a[valid], b[valid]
        tips = np.column_stack((a[:, 1], 3 - a.sum(axis=1), 3 - b.sum(axis=1)))

        def fan(pair):
            return pair[edges[:, None], [0, 0, 1], tips] - pair[edges, 0, a[:, 0]][:, None]

        lo, hi = fan(start), fan(stop)
        remaining[edges] = ~_edge_clear(lo, (lo + hi) * .5, hi, margin[edges])
    return remaining


def screen(points, final, faces, *, tolerance, seams=()):
    """Return blocked and unresolved pairs, ordered by evaluated triangle row.

    Only changed relative paths are screened. Declared seam pairs are treated
    as shared only if their trajectories are identical. A blocked pair has a
    crossing witness; a pair left unresolved by bounded subdivision is withheld
    too. This is not a certificate for other paths, initial contacts, or bodies.
    """
    points, final = np.asarray(points, dtype=np.float64), np.asarray(final, dtype=np.float64)
    faces = np.asarray(faces)
    tolerance = float(tolerance)
    if (points.ndim != 2 or points.shape[1] != 3 or final.shape != points.shape or
            not np.isfinite(points).all() or not np.isfinite(final).all() or not 0 <= tolerance < np.inf or
            faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu' or
            (faces.size and (faces.min() < 0 or faces.max() >= len(points)))):
        raise ValueError('Invalid swept garment geometry or tolerance.')
    result = dict(blocked=[], uncertain=[])
    if len(faces) < 2:
        return result
    moved = (points != final).any(axis=1)
    active = moved[faces].any(axis=1)
    query = np.flatnonzero(active)
    if not len(query):
        return result
    seams = tuple(seams)
    labels = _joined_rows(points, final, seams)[faces] if seams else faces

    # Scale only if world differences could overflow. Tree boxes are scaled
    # separately so Morton ordering does not depend on absolute world units.
    magnitude = float(max(points.max(), final.max(), -points.min(), -final.min()))
    if magnitude > np.finfo(np.float64).max / 8:
        points, final, tolerance = points / magnitude, final / magnitude, tolerance / magnitude
    corners = points[faces]
    low, high = corners.min(axis=1), corners.max(axis=1)
    del corners
    corners = final[faces]
    np.minimum(low, corners.min(axis=1), out=low)
    np.maximum(high, corners.max(axis=1), out=high)
    del corners
    scale = float(max(-low.min(), high.max()))
    if scale:
        low /= scale
        high /= scale
    padding = max(min(tolerance / scale, 2) if scale else 0, _ROUNDOFF)
    tree = _bounds_tree(np.stack((low, high), axis=1))
    for a, b in _pairs(tree, low[query] - padding, high[query] + padding):
        a = query[a]
        keep = (a != b) & ((a < b) | ~active[b])
        pairs = np.stack((a[keep], b[keep]), axis=1)
        pairs.sort(axis=1)
        # Bound scratch space for the 17 separating axes independently of
        # broad-phase overlap density. Tiny batches need no vector setup.
        for offset in range(0, len(pairs), 1024):
            batch = pairs[offset:offset + 1024]
            if len(batch) >= 8:
                rows = faces[batch]
                batch = batch[_unresolved(points[rows], final[rows], labels[batch], tolerance)]
            for i, j in batch.tolist():
                rows = faces[[i, j]]
                outcome = _classify(points[rows], final[rows], labels[[i, j]], tolerance)
                if outcome is not None:
                    result[outcome].append((i, j))
    for pairs in result.values():
        pairs.sort()
    return result
