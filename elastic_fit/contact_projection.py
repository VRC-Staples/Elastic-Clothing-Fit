"""Body-relative contact planes shared by Local Wrap and material trials."""

import numpy as np

from .candidate_path import layer_axes
from .clearance import RepairRejected, RepairStalled, _dot, _face_shift, _margins, _normals, _spread_lift


def _deepest(count, rows, deficit, active):
    """Pick one contact per moving unit; ties use the first active row."""
    largest = np.zeros(count)
    np.maximum.at(largest, rows, deficit)
    best = np.flatnonzero(active & (deficit == largest[rows]))
    chosen = np.full(count, len(rows), dtype=np.intp)
    np.minimum.at(chosen, rows[best], best)
    return chosen


def _project_sweeps(points, rows, normals, offsets, fixed, tolerance):
    """Independent rows can settle even if another moving unit cannot."""
    previous = None
    for _ in range(64):
        deficit = offsets - _dot(points[rows], normals)
        active = deficit > tolerance
        if not active.any():
            return True
        if fixed is not None and fixed[rows[active]].any():
            raise RepairRejected('A fixed corner prevents the requested contact correction.')
        # One projection per vertex per sweep. Summing repeated face contacts
        # can overshoot badly, especially across a triangulated flat surface.
        chosen = _deepest(len(points), rows, deficit, active)
        use = chosen[chosen < len(rows)]
        indices = rows[use]
        direction = normals[use]
        if previous is not None:
            # At an acute corner a normal push can undo the last wall.
            # Stay tangent to that wall instead. For a parallel or poorly
            # resolved pair keep the ordinary projection and full recheck.
            prior = previous[indices]
            paired = prior < len(rows)
            first = normals[prior[paired]]
            c = _dot(first, direction[paired])
            gain = 1 - c * c
            slide = (c < 0) & (gain > 1e-10)
            where = np.flatnonzero(paired)[slide]
            direction[where] = (direction[where] - c[slide, None] * first[slide]) / gain[slide, None]
        points[indices] += direction * deficit[use, None]
        previous = chosen
    return not (offsets - _dot(points[rows], normals) > tolerance).any()


def project(rows, axes, depths, seed):
    """Project translations onto unit-normal bounds, not onto the body itself."""
    motion = np.array(seed, dtype=np.float64, copy=True)
    if _project_sweeps(motion, rows, axes, depths, None, 1e-12) and np.isfinite(motion).all():
        return motion
    return None


def _buried_supports(surface, points, faces, margins):
    # Work in the same body-relative frame used by Surface.check. An inside
    # vertex can miss every triangle intersection, so find its exit first.
    floor = np.zeros(len(points))
    np.maximum.at(floor, faces, margins[:, None])
    buried = np.flatnonzero((floor > 0) & surface._inside(points))
    if len(buried):
        hits = [surface.nearest.find_nearest(points[i]) for i in buried]
        outward = np.asarray([hit[1] for hit in hits], dtype=float)
        outward /= np.linalg.norm(outward, axis=1)[:, None]
        offsets = _dot(np.asarray([hit[0] for hit in hits]), outward) + floor[buried] + surface.pad
        return buried, outward, offsets
    return None


def _supports(surface, points, faces, margins):
    """Streaming supports for the independent material and contact trials."""
    buried = _buried_supports(surface, points, faces, margins)
    if buried is not None:
        yield buried
        return

    cloth = points[faces]
    for rows, obstacles in surface._contacts(cloth, margins):
        panel, body = cloth[rows], surface.body[obstacles]
        gap = margins[rows] + surface.pad
        _, normals = _face_shift(panel, _normals(panel), body, surface.normals[obstacles], gap)
        # Each corner must clear the furthest obstacle corner along this
        # separating direction. Do not translate a clear corner by the full
        # shortfall of a different vertex, or average two opposing normals.
        offsets = _dot(body, normals[:, None]).max(axis=1) + gap
        yield faces[rows].ravel(), np.repeat(normals, 3, axis=0), np.repeat(offsets, 3)


def _consistent_normals(panel, body, outward, rows, obstacles, gaps):
    """Return joint supports and the original peak lift for the reach guard."""
    cloth = panel[rows]
    axes = _normals(cloth)
    shifts, normals = _face_shift(cloth, axes, body[obstacles], outward[obstacles], gaps)
    # The two signs of a cloth normal cannot both lift the same triangle.
    # Key by indexed face, not by vertex, shared motion unit or spatial batch.
    alignment = _dot(axes, normals)
    signs = np.zeros(len(panel), dtype=np.uint8)
    side = np.where(alignment > 1 - 1e-12, 1, np.where(alignment < -1 + 1e-12, 2, 0))
    np.bitwise_or.at(signs, rows, side)
    conflict = np.flatnonzero(signs[rows] == 3)
    if len(conflict):
        # Choose a single exterior direction per conflicted garment face.
        # Each obstacle will still contribute its own furthest-corner bound.
        ids = conflict[np.lexsort((obstacles[conflict], rows[conflict]))]
        unique, units = np.unique(rows[ids], return_inverse=True)
        walls = outward[obstacles[ids]]
        shared = np.zeros((len(unique), 3))
        np.add.at(shared, units, walls)
        # A mean can point into a minority wall. Seek the common outward
        # cone instead of accepting an inward push or dropping that wall.
        if (_dot(shared[units], walls) <= 0).any():
            shared = project(units, walls, np.ones(len(ids)), np.zeros_like(shared))
            if shared is None:
                raise RepairStalled('Local Wrap found no common outward direction. Check tight folds and placement.')
        shared /= np.linalg.norm(shared, axis=1)[:, None]
        normals[ids] = shared[units]
    return normals, shifts.max()


def _linked_supports(surface, points, faces, margins, remaining):
    buried = _buried_supports(surface, points, faces, margins)
    if buried is not None:
        if len(buried[0]) > remaining:
            raise RepairStalled('Too many simultaneous contacts. Improve placement before using Local Wrap.')
        return (*buried, None)

    # The BVH may deliver the same garment triangle in different batches.
    # Bound the index buffer before gathering any pair geometry.
    panel = points[faces]
    pairs = []
    for rows, obstacles in surface._contacts(panel, margins):
        remaining -= 3 * len(rows)
        if remaining < 0:
            raise RepairStalled('Too many simultaneous contacts. Improve placement before using Local Wrap.')
        pairs.append((rows, obstacles))
    if not pairs:
        return None
    if len(pairs) == 1:
        rows, obstacles = pairs[0]
    else:
        rows, obstacles = (np.concatenate(part) for part in zip(*pairs))
    gaps = margins[rows] + surface.pad
    normals, peak = _consistent_normals(panel, surface.body, surface.normals, rows, obstacles, gaps)
    offsets = _dot(surface.body[obstacles], normals[:, None]).max(axis=1) + gaps
    return faces[rows].ravel(), np.repeat(normals, 3, axis=0), np.repeat(offsets, 3), peak


def motion_units(fixed, groups):
    owner = np.arange(len(fixed))
    locked = fixed.copy()
    for group in groups:
        owner[group] = group[0]
        if fixed[group].any():
            locked[group] = True
    return owner, locked


def layer_supports(start, faces, pairs, motion, locked, pad):
    """Split each original layer interval into two sets of displacement bounds."""
    axes = layer_axes(start, faces, pairs, pad)
    if axes is None:
        return None
    left, right = faces[pairs].transpose(1, 0, 2)
    axis = axes[:, None]
    origin = start[left[:, :1]]
    a = _dot(start[left] - origin, axis)
    b = _dot(start[right] - origin, axis)
    advance = _dot(motion[left], axis)
    retreat = _dot(motion[right], axis)
    low = a + advance
    high = b + retreat
    # Allow the separating plane to translate with the layers. Fixed
    # fabric cannot pay half the shortfall, even on a shared rim.
    lower = np.where(locked[left], low, -np.inf).max(axis=1) + pad
    upper = np.where(locked[right], high, np.inf).min(axis=1) - pad
    if (lower > upper).any():
        return None
    # In a common outward lift, carry the leading sheet ahead rather
    # than pulling the trailing sheet back into its body contact.
    front, back = low.max(axis=1), high.min(axis=1)
    split = (front + back) * .5
    forward = (advance.min(axis=1) > 0) & (retreat.min(axis=1) > 0)
    backward = (advance.max(axis=1) < 0) & (retreat.max(axis=1) < 0)
    split[forward] = front[forward] + pad
    split[backward] = back[backward] - pad
    middle = np.clip(split, lower, upper)[:, None]
    corners = np.concatenate((left, right)).ravel()
    normals = np.repeat(np.concatenate((-axes, axes)), 3, axis=0)
    depths = np.concatenate((a - middle + pad, middle - b + pad)).ravel()
    free = ~locked[corners]
    return corners[free], normals[free], depths[free]


def relieve_strain(start, faces, motion, owner, locked, limit, *, supports=None):
    """Share lift across strained fabric edges, translating each linked unit as one."""
    edges = np.stack((faces, faces[:, [1, 2, 0]]), axis=2).reshape(-1, 2)
    edges.sort(axis=1)
    left, right = np.unique(edges, axis=0).T
    rest = start[left] - start[right]
    lengths = np.linalg.norm(rest, axis=1)
    peak = _dot(motion, motion).max()
    field = motion
    extra = np.zeros_like(motion)
    planes = None
    if supports is not None:
        corners, axes, depths = supports
        # Solve for extra translation only. The approved radial component
        # stays in motion, including on opposite sides of a resized rim.
        bounds = np.subtract(depths, _dot(motion[corners], axes))
        planes = owner[corners], axes, bounds
        # A new layer can require a correction even on an edge within
        # its budget. Project before testing for convergence.
        if np.any(bounds > 1e-12):
            if not _project_sweeps(extra, *planes, locked, 1e-12):
                return None
            field = motion + extra[owner]
            if not np.isfinite(field).all() or np.any(_dot(field, field) > peak * (1 + 1e-12)):
                return None
    for _ in range(64):
        relative = field[left] - field[right]
        current = np.linalg.norm(rest + relative, axis=1)
        bad = np.flatnonzero(abs(current - lengths) > limit * lengths)
        if not len(bad):
            return field
        a, b = left[bad], right[bad]
        if ((owner[a] == owner[b]) | (locked[a] & locked[b])).any():
            return None

        # Along e + s*(u-v), s=0 restores the rest edge and s=1 is
        # outside the band. Solve for the intervening length, leaving
        # headroom for neighboring votes and Blender's float32 readback.
        e, d = rest[bad], relative[bad]
        target = lengths[bad] * (1 + .9 * limit * np.sign(current[bad] - lengths[bad]))
        dd, ed = _dot(d, d), _dot(e, d)
        constant = _dot(e, e) - target**2
        root = np.sqrt(np.maximum(0., ed**2 - dd * constant))
        s = (-ed + np.sign(current[bad] - lengths[bad]) * root) / dd
        change = (1 - s[:, None]) * d

        # Prefer carrying a larger lift into its neighbors over pulling a
        # contact back into the body. A pin always wins, regardless of lift.
        size = _dot(field, field)
        size[locked] = np.inf
        take_a = size[a] <= size[b]
        take_b = size[b] <= size[a]
        change[take_a & take_b] *= .5
        units = np.concatenate((owner[a[take_a]], owner[b[take_b]]))
        votes = np.concatenate((-change[take_a], change[take_b]))
        active, index, counts = np.unique(units, return_inverse=True, return_counts=True)
        total = np.zeros((len(active), 3))
        np.add.at(total, index, votes)
        extra[active] += total / counts[:, None]
        if planes is not None and not _project_sweeps(extra, *planes, locked, 1e-12):
            return None
        updated = motion + extra[owner]
        if not np.isfinite(updated).all() or np.any(_dot(updated, updated) > peak * (1 + 1e-12)):
            return None
        if np.array_equal(updated, field):
            return None
        field = updated
    return None


def recover_linked(surface, start, faces, margin, fixed, groups, *, openings=None):
    """Return cleared coordinates and all retained displacement bounds."""
    margins = _margins(margin, len(faces))
    base = start - surface.origin
    owner, locked = motion_units(fixed, groups)

    # Retain prior walls in the original displacement frame. Dropping a wall
    # as soon as it clears makes a cuff bounce between opposite contacts.
    points = base
    motion = np.zeros_like(base)
    planes = []
    count = 0
    for step in range(8):
        supports = _linked_supports(surface, points, faces, margins, 262144 - count)
        if supports is None:
            break
        corners, normals, offsets, peak = supports
        count += len(corners)
        depths = offsets - _dot(base[corners], normals)
        held = locked[corners]
        if (held & (depths > 0)).any():
            raise RepairRejected('A fixed corner or linked rim prevents the requested gap.')
        if held.any():
            free = ~held
            corners, normals, depths = corners[free], normals[free], depths[free]
        planes.append((corners, normals, depths))
        if step:
            corners, axes, depths = (np.concatenate(parts) for parts in zip(*planes))
        else:
            axes = normals
        if not len(corners):
            raise RepairStalled('Only fixed fabric remains in contact. Check the starting placement.')
        if not step:
            # Nearly opposing normals can intersect arbitrarily far away.
            # Do not let a narrow crease eject a loose piece across the body.
            # Changing the separator must never buy a larger travel budget.
            reach = 4 * max(margins.max(), depths.max() if peak is None else min(peak, depths.max()))
        if openings is None:
            rows = owner[corners]
            projected = project(rows, axes, depths, motion)
            if projected is None:
                raise RepairStalled('Local Wrap could not reconcile the contact directions. Check placement and linked rims.')
            motion = projected[owner]
        else:
            project_rims = openings.bind(corners, owner, axes, depths, groups)
            motion = project_rims(motion)
        if np.any(_dot(motion, motion) > reach * reach):
            raise RepairStalled('The contact directions require too much travel. Move the garment closer first.')

        # Diffuse the total lift along fabric edges, then put every contact
        # back on its allowed side. Averaging alone can lose a narrow peak.
        _spread_lift(base, faces, motion, locked)
        if openings is None:
            for group in groups:
                motion[group[0]] = motion[group].mean(axis=0)
            if not _project_sweeps(motion, rows, axes, depths, locked, 1e-12):
                raise RepairStalled('The spread lift cannot hold the requested gaps together. Adjust placement.')
            motion = motion[owner]
        else:
            motion = project_rims(motion, spread=True)
        if not np.isfinite(motion).all() or np.any(_dot(motion, motion) > reach * reach):
            raise RepairStalled('The spread lift exceeds local reach. Adjust the starting placement.')
        points = base + motion

    result = start + motion
    if surface.check(result, faces, margins):
        raise RepairStalled('Local Wrap still misses the gap. Check narrow spaces and the starting pose.')
    return result, (corners, axes, depths) if planes else None
