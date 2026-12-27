"""Offline static repair: constrain material lengths independently of rotation."""

import numpy as np

from elastic_fit.clearance import RepairRejected, _dot, _extend_lift, _link_lift, _margins, _normals, _pairs
from elastic_fit.contact_projection import _deepest, _project_sweeps, _supports
from elastic_fit.geometry import FabricSurface
from .contact_feasibility import contact_conflict
from .contact_repair import _project
from .material_budget import _islands
from .torso_prefit import _MaterialFrame, _material_arithmetic, _principal_values, directional_ratios, material_gradient


def _retarget_layers(rest, base, material, current, planes, pad, limit):
    """Move first-pass splits only for a certified conflict involving cloth."""
    rows, normals, offsets = (np.concatenate(parts) for parts in zip(*planes))
    conflict = contact_conflict(rest, base, material, rows, normals, offsets, pad * .01, limit)
    # The final two batches hold opposite planes for the same face pairs.
    first, second = planes[-2:]
    count = len(rows) - len(first[0]) - len(second[0])
    if not conflict or all(term['row'] < count for term in conflict['terms']):
        return

    left = first[0].reshape(-1, 3)
    right = second[0].reshape(-1, 3)
    pairs = np.column_stack((left, right))
    group = _islands(len(current), pairs)
    vertices = np.unique(pairs)
    roots = group[vertices]
    shift = np.zeros_like(current)
    np.add.at(shift, roots, current[vertices] - rest[vertices])
    counts = np.bincount(roots, minlength=len(current))
    active = np.flatnonzero(counts)
    shift[active] /= counts[active, None]

    # Let both sheets follow the deepest body correction. This is only a
    # placement hint: retain all body planes in the actual solve. Repeated
    # face contacts must not multiply the translation.
    if count:
        vertices = rows[:count]
        patch = group[vertices]
        delta = rest[vertices] - base[vertices] + shift[patch]
        deficit = offsets[:count] - _dot(delta, normals[:count])
        chosen = _deepest(len(current), patch, deficit, (counts[patch] > 0) & (deficit > 0))
        use = chosen[chosen < count]
        shift[patch[use]] += normals[use] * deficit[use, None]

    # Offsets already include the pads and are relative to base. Increasing
    # the split by d relaxes the left bound and tightens the right by d.
    def required(batch):
        ids, axes, bounds = batch
        motion = rest[ids] - base[ids] + shift[group[ids]]
        return (bounds - _dot(motion, axes)).reshape(-1, 3).max(axis=1)

    lower, upper = required(first), -required(second)
    delta = np.where(lower <= upper, np.clip(0., lower, upper), (lower + upper) * .5)
    first[2].reshape(-1, 3)[:] -= delta[:, None]
    second[2].reshape(-1, 3)[:] += delta[:, None]


def _layer_planes(original, points, faces, fixed, pad):
    """Restore a separating direction from the input, never guess from winding."""
    overlaps = FabricSurface(points, faces).new_overlaps(original)
    if not overlaps:
        return
    pairs = sorted({(min(i, j), max(i, j)) for i, j in overlaps})
    # Use the same three material corners in both frames, even on a quad
    # whose diagonal changed. A missing separator is not evidence of order.
    left, right = faces[np.asarray(pairs)].transpose(1, 0, 2)
    a, b = original.points[left], original.points[right]
    ea, eb = np.roll(a, 1, axis=1) - a, np.roll(b, 1, axis=1) - b
    na, nb = _normals(a)[:, None], _normals(b)[:, None]
    edges = np.cross(ea[:, :, None], eb[:, None, :]).reshape(len(a), 9, 3)
    axes = np.concatenate((na, nb, edges, np.cross(na, ea), np.cross(nb, eb)), axis=1)
    length = np.linalg.norm(axes, axis=2)
    axes /= np.where(length > 0, length, 1)[:, :, None]
    pa = a @ axes.transpose(0, 2, 1)
    pb = b @ axes.transpose(0, 2, 1)
    forward = pb.min(axis=1) - pa.max(axis=1)
    reverse = pa.min(axis=1) - pb.max(axis=1)
    gaps = np.maximum(forward, reverse)
    if (gaps.max(axis=1) <= 0).any():
        raise RepairRejected('No input separator for a new cloth contact.')
    index = np.arange(len(a)), gaps.argmax(axis=1)
    axis = axes[index] * np.where(forward[index] > reverse[index], 1, -1)[:, None]
    low = _dot(points[left], axis[:, None])
    high = _dot(points[right], axis[:, None])
    middle = (low.max(axis=1) + high.min(axis=1)) * .5
    # Do not ask a pin to pay half the correction. If both sides block
    # the split, the common plane projection below will refuse the move.
    lower = np.where(fixed[left], low, -np.inf).max(axis=1) + pad
    upper = np.where(fixed[right], high, np.inf).min(axis=1) - pad
    middle = np.clip(middle, lower, upper)
    yield left.ravel(), np.repeat(-axis, 3, axis=0), np.repeat(pad - middle, 3)
    yield right.ravel(), np.repeat(axis, 3, axis=0), np.repeat(pad + middle, 3)


def _carry_contact(motion, targets, counts, constrained, supports, blocked, scratch):
    """Share a blocked vote across its face, never across a nearby layer."""
    # Changing an entire face by one translation preserves its edge vectors.
    # If multiple corners disagree, average their corrections. Only free
    # neighbors receive the vote; a supported corner retains its own slide.
    scratch.fill(0)
    scratch[supports] = blocked
    offsets = scratch[targets]
    active = (_dot(offsets, offsets) > 0).sum(axis=1)
    touch = active > 0
    if not touch.any():
        return
    shift = offsets[touch].sum(axis=1) / active[touch, None]
    scratch.fill(0)
    np.add.at(scratch, targets[touch], shift[:, None, :])
    free = (counts > 0) & ~constrained
    motion[free] += scratch[free] / counts[free, None]


def _altitudes(frame):
    # Divide by the first edge length before measuring the opposing edges.
    # (double area / first edge) is already available as frame.height.
    a, b = frame.a / frame.length, frame.b / frame.length
    heights = np.empty((len(a), 3))
    heights[:, 0] = np.linalg.norm(b - a, axis=1)
    heights[:, 1] = np.linalg.norm(b, axis=1)
    heights[:, 2] = 1
    np.divide(frame.height, heights, out=heights)
    return heights


@_material_arithmetic()
def _vote_weights(rest, material, owner):
    """Corner sensitivity to moving just that corner is 1 / rest altitude."""
    heights = _altitudes(_MaterialFrame(rest, material))
    ids = owner[material]
    shortest = np.full(len(rest), np.inf)
    np.minimum.at(shortest, ids, heights)
    # Normalize per owner before squaring. Include in-range neighbors in
    # the denominator: their preferred correction is zero, not absent.
    weights = (shortest[ids] / heights) ** 2
    mass = np.bincount(ids.ravel(), weights.ravel(), minlength=len(rest))
    weights /= mass[ids]
    return shortest, weights


def _share_votes(motion, targets, votes, fixed, limit, shortest, weights):
    total = np.zeros_like(motion)
    np.add.at(total, targets, votes)
    counts = np.bincount(targets.ravel(), minlength=len(motion))
    moved = (counts > 0) & ~fixed
    indices = np.flatnonzero(moved)
    step = total[indices] / counts[indices, None]
    # A small absolute correction can exceed a thin neighbor's entire
    # strain allowance. Only then minimize the sum of squared relative
    # corner errors. This is a proposal, not a substitute for rechecking.
    risk = np.linalg.norm(step, axis=1) > limit * shortest[indices]
    if risk.any():
        sensitive = indices[risk]
        total[sensitive] = 0
        use = np.zeros(len(motion), dtype=bool)
        use[sensitive] = True
        active = use[targets]
        np.add.at(total, targets[active], votes[active] * weights[active, None])
        step[risk] = total[sensitive]
    motion[indices] += step
    return total, counts, moved


def _short_geometry(rest, before, current, material, owner, limit):
    """Only couple fine edges on pieces where the projection risks turnover."""
    unsafe = ~_oriented_faces(before, current, material)
    if not unsafe.any():
        return None
    other = material[:, [1, 2, 0]]
    edges = rest[material] - rest[other]
    lengths = _dot(edges, edges)
    # The permitted change of the longest edge can exceed a whole short edge.
    short = lengths < limit**2 * lengths.max(axis=1, keepdims=True)
    if not short.any():
        return None
    islands = _islands(len(owner), owner[material])
    active = np.zeros(len(owner), dtype=bool)
    roots = islands[owner[material[:, 0]]]
    active[roots[unsafe]] = True
    short &= active[roots, None]
    return (other, lengths, short) if short.any() else None


def _joint_start(rest, points, material, owner, fixed, limit, motion, rows, normals, offsets, tolerance):
    """Project motion in place and retain the incoming positions for the turnover check."""
    initial = motion.copy()
    _project(motion, rows, normals, offsets, fixed, tolerance)
    before = points + initial[owner]
    current = points + motion[owner]
    geometry = _short_geometry(rest, before, current, material, owner, limit)
    if geometry is None:
        return before
    other, _, short = geometry
    candidates = np.flatnonzero(short.any(axis=1))
    faces = material[candidates]
    damaged = (abs(directional_ratios(rest, current, faces) - 1) > limit).any(axis=1)
    if not damaged.any():
        return before
    candidates = candidates[damaged]
    safe = (abs(directional_ratios(rest, before, material[candidates]) - 1) <= limit).all(axis=1)
    affected = candidates[safe]
    if not len(affected):
        return before
    use = short[affected]
    pairs = owner[np.column_stack((material[affected][use], other[affected][use]))]
    roots = _islands(len(owner), pairs)
    active = np.zeros(len(owner), dtype=bool)
    active[roots[pairs[:, 0]]] = True
    active[roots[fixed]] = False
    selected = active[roots[rows]]
    if not selected.any():
        return before

    # Solve in increments from the unprojected state. Include even slack
    # walls: the other endpoint's exit can violate one of them.
    ids = rows[selected]
    axis = normals[selected]
    target = offsets[selected]
    patch = roots[ids]
    shift = np.zeros_like(motion)
    _project_sweeps(shift, patch, axis, target - _dot(initial[ids], axis), fixed, tolerance)
    failed = target - _dot(initial[ids] + shift[patch], axis) > tolerance
    active[patch[failed]] = False

    # Recheck every incident face, including faces on other linked owners.
    # Removing one translation can invalidate its neighbor's proposal.
    groups = roots[owner]
    moving = np.flatnonzero(active[groups])
    if not len(moving):
        return before
    faces = material[active[groups[material]].any(axis=1)]
    prior = abs(directional_ratios(rest, current, faces) - 1).max(axis=1)
    cap = np.maximum(limit, prior)
    trial = current.copy()
    trial[moving] = points[moving] + (initial[owner[moving]] + shift[groups[moving]])
    while len(moving):
        peak = abs(directional_ratios(rest, trial, faces) - 1).max(axis=1)
        bad = (peak > cap) | ~_oriented_faces(before, trial, faces)
        rejected = groups[faces[bad]]
        if active[rejected].any():
            active[rejected] = False
        else:
            # An unrelated success must not authorize a needless change
            # to a separate patch. Recheck after dropping idle groups.
            useful = np.zeros_like(active)
            useful[groups[faces[(prior > limit) & (peak <= limit)]]] = True
            if useful[groups[moving]].all():
                keep = active[roots]
                motion[keep] = initial[keep] + shift[roots[keep]]
                break
            active &= useful
        keep = active[groups[moving]]
        undo = moving[~keep]
        trial[undo] = current[undo]
        moving = moving[keep]
    return before


class _ShortEdges:
    """Keep fine edges together between contact-feasible iterates."""

    def __init__(self, rest, before, current, material, owner, fixed, limit, outside, motion, rows, normals, offsets):
        self.ids = np.empty(0, dtype=np.intp)
        geometry = _short_geometry(rest, before, current, material, owner, limit)
        if geometry is None:
            return
        other, lengths, short = geometry
        use = short & ~outside[:, None]
        if not use.any():
            return
        pairs = owner[np.column_stack((material[use], other[use]))]
        roots = _islands(len(motion), pairs)
        ids = np.unique(pairs)
        blocked = np.zeros(len(motion), dtype=bool)
        blocked[roots[fixed]] = True
        # Alternate paths must not lock in a bad face or an overlong
        # edge shared by two otherwise independent groups.
        bad = material[outside]
        groups = roots[owner[bad]]
        blocked[groups[(groups == groups[:, :1]).all(axis=1), 0]] = True
        joined = groups == groups[:, [1, 2, 0]]
        if joined.any():
            ends = other[outside][joined]
            starts = bad[joined]
            actual = current[starts] - current[ends]
            ratio = _dot(actual, actual) / lengths[outside][joined]
            blocked[groups[joined][(ratio < (1 - limit)**2) | (ratio > (1 + limit)**2)]] = True
        self.ids = ids[~blocked[roots[ids]]]
        if not len(self.ids):
            return
        _, self.groups, self.counts = np.unique(roots[self.ids], return_inverse=True, return_counts=True)
        self.previous = motion[self.ids]
        index = np.full(len(motion), -1, dtype=np.intp)
        index[self.ids] = np.arange(len(self.ids))
        active = index[rows] >= 0
        self.corners = index[rows[active]]
        self.contact_groups = self.groups[self.corners]
        self.normals = normals[active]
        self.offsets = offsets[active]

    def apply(self, motion, moved, tolerance):
        if not len(self.ids):
            return
        delta = np.zeros((len(self.counts), 3))
        np.add.at(delta, self.groups, motion[self.ids] - self.previous)
        delta /= self.counts[:, None]
        # Averaging separately feasible steps can cross a neighbor's wall.
        # Use one fraction per connected patch, limited by every support.
        room = np.maximum(0., _dot(self.previous[self.corners], self.normals) - self.offsets)
        loss = -_dot(delta[self.contact_groups], self.normals)
        limited = loss > room
        if limited.any():
            fraction = np.ones(len(delta))
            np.minimum.at(fraction, self.contact_groups[limited], room[limited] / loss[limited])
            delta *= fraction[:, None]
        trial = self.previous + delta[self.groups]
        failed = self.offsets - _dot(trial[self.corners], self.normals) > tolerance
        if failed.any():
            reject = np.zeros(len(delta), dtype=bool)
            reject[self.contact_groups[failed]] = True
            undo = reject[self.groups]
            trial[undo] = self.previous[undo]
        motion[self.ids] = trial
        moved[self.ids] = True
        self.previous = trial


def _spread_contact(rest, points, material, owner, fixed, limit, motion, before, rows, normals, offsets, tolerance):
    """Spread conflicting contact pushes through the surrounding cloth."""
    current = points + motion[owner]
    # Ordinary one-sided contacts already have a local repair. Only a
    # split in the actual projected motion warrants moving a wider patch.
    correction = current - before
    pushed = (correction != 0).any(axis=1)
    incident = material[pushed[material].sum(axis=1) >= 2]
    axes = correction[incident]
    incident = incident[(_dot(axes, axes[:, [1, 2, 0]]) < 0).any(axis=1)]
    if not len(incident):
        return
    over = (abs(directional_ratios(rest, current, incident) - 1) > limit).any(axis=1)
    if not over.any():
        return

    # Grow through material edges and shared translations, never across a
    # spatial gap. Keep the next ring stationary but include its triangles.
    corners = owner[material]
    active = np.zeros(len(motion), dtype=bool)
    active[owner[incident[over]]] = True
    active[corners[active[corners].any(axis=1)]] = True
    active[fixed] = False
    ids = np.flatnonzero(active)
    if not len(ids):
        return
    patch = material[active[corners].any(axis=1)]
    targets = owner[patch]
    mass = 2 * np.bincount(targets.ravel(), minlength=len(motion))[ids, None]
    constrained = active[rows]
    walls = rows[constrained], normals[constrained], offsets[constrained]
    trial = motion.copy()
    total = np.zeros_like(motion)
    initial = before - points
    for _ in range(5):
        # Each incident triangle contributes the two other corner pushes.
        # Reproject after each sweep so a blocked move cannot drive the next.
        push = trial[targets] - initial[patch]
        total.fill(0)
        np.add.at(total, targets, push.sum(axis=1, keepdims=True) - push)
        trial[ids] = initial[ids] + total[ids] / mass
        if not _project_sweeps(trial, *walls, fixed, tolerance):
            r, n, h = walls
            failed = r[h - _dot(trial[r], n) > tolerance]
            trial[failed] = motion[failed]

    frame = _MaterialFrame(rest, patch)
    prior = abs(_principal_values(frame.gradient(current)) - 1).max(axis=1)
    cap = np.maximum(prior, limit)
    oriented = _oriented_faces(before, current, patch)
    # Each owner has its own feasible segment. Backtracking one move can
    # spoil a neighbor, so recheck every face touching the changed owners.
    halves = 0
    while True:
        candidate = points + trial[owner]
        peak = abs(_principal_values(frame.gradient(candidate)) - 1).max(axis=1)
        bad = (peak > cap) | (oriented & ~_oriented_faces(before, candidate, patch))
        if not bad.any() or halves == 6:
            break
        reduce = np.unique(targets[bad])
        trial[reduce] = (motion[reduce] + trial[reduce]) * .5
        halves += 1

    # Revert the remaining failures to the feasible start. Each pass
    # freezes at least one more owner, even on a long strip of cloth.
    while bad.any():
        active.fill(False)
        active[targets[bad]] = True
        active &= (trial != motion).any(axis=1)
        if not active.any():
            return
        trial[active] = motion[active]
        reverted = active[owner]
        candidate[reverted] = current[reverted]
        affected = active[targets].any(axis=1)
        faces = patch[affected]
        peak[affected] = abs(directional_ratios(rest, candidate, faces) - 1).max(axis=1)
        bad[affected] = ((peak[affected] > cap[affected])
                         | (oriented[affected] & ~_oriented_faces(before, candidate, faces)))
    r, n, h = walls
    if ((prior > limit) & (peak < prior)).any() and not (h - _dot(trial[r], n) > tolerance).any():
        motion[ids] = trial[ids]


class _RelaxationLimit(RepairRejected):
    """The iteration budget ran out with material errors still present."""


def _relax(rest, points, material, motion, owner, fixed, limit, planes, tolerance):
    """Project on each face, sharing votes only at common degrees of freedom."""
    contact = None
    before = None
    if planes:
        rows, normals, offsets = (np.concatenate(parts) for parts in zip(*planes))
        supports = np.unique(rows)
        constrained = fixed.copy()
        constrained[supports] = True
        contact = rows, normals, offsets, supports, constrained
        before = _joint_start(rest, points, material, owner, fixed, limit, motion, rows, normals, offsets, tolerance)
        _spread_contact(rest, points, material, owner, fixed, limit, motion, before, rows, normals, offsets, tolerance)
    affected = None
    sensitivity = None
    patches = None
    for _ in range(128):
        current = points + motion[owner]
        ratios = directional_ratios(rest, current, material if affected is None else material[affected])
        outside = (abs(ratios - 1) > limit).any(axis=1)
        if not outside.any():
            return current
        if sensitivity is None:
            sensitivity = _vote_weights(rest, material, owner)
            if contact is not None:
                patches = _ShortEdges(rest, before, current, material, owner, fixed, limit, outside, motion, *contact[:3])
                before = None
        shortest, weights = sensitivity
        bad_ids = np.flatnonzero(outside) if affected is None else affected[outside]
        bad = material[bad_ids]
        # Correct only offending principal directions. Left singular vectors
        # are the deformed axes; scaling around the centroid preserves its
        # translation. Never divide by a collapsed material length.
        axes, lengths, _ = np.linalg.svd(material_gradient(rest, current, bad))
        if (lengths <= 0).any():
            raise RepairRejected('A material direction collapsed during repair.')
        axes = axes[:, :, :2]
        scale = np.where(abs(lengths - 1) > limit, (1 + np.sign(lengths - 1) * (.95 * limit)) / lengths - 1, 0)
        corners = current[bad]
        votes = ((corners - corners.mean(axis=1, keepdims=True)) @ axes * scale[:, None]) @ axes.transpose(0, 2, 1)
        targets = owner[bad]
        total, counts, moved = _share_votes(motion, targets, votes, fixed, limit, shortest, weights[bad_ids])
        if contact is not None:
            rows, normals, offsets, supports, constrained = contact
            requested = motion[supports]
            _project(motion, rows, normals, offsets, fixed, tolerance)
            blocked = motion[supports] - requested
            if blocked.any():
                _carry_contact(motion, targets, counts, constrained, supports, blocked, total)
            moved[supports] = True
        if patches is not None:
            patches.apply(motion, moved, tolerance)
        affected = np.flatnonzero(moved[owner][material].any(axis=1))
    raise _RelaxationLimit('Contact and material lengths did not settle together.')


def _oriented_faces(before, after, faces):
    """Sufficient signed-area test along a straight update, not a collision test."""
    i, j, k = faces.T
    a, b = before[j] - before[i], before[k] - before[i]
    c, d = after[j] - after[i], after[k] - after[i]
    normal = np.cross(a, b)
    # Project onto the starting face. Omitting normalization scales all
    # three coefficients equally. Keep a positive floor relative to its area.
    floor = 1e-6 * _dot(normal, normal)
    mixed = _dot(normal, np.cross(a, d) + np.cross(c, b))
    last = _dot(normal, np.cross(c, d))
    return (floor > 0) & (mixed >= 2 * floor) & (last >= floor)


def _oriented_step(before, after, faces):
    return _oriented_faces(before, after, faces).all()


def _links(start, fixed, linked):
    owner = np.arange(len(start))
    locked = fixed.copy()
    for group in linked:
        owner[group] = group[0]
        locked[group] = fixed[group].any()
    return owner, locked


def _adaptive_lift(budget, current, lift, owner, locked, islands, limit):
    """Limit differential motion, not translation. Consume the scratch lift."""
    rest, faces = budget.rest, budget.faces
    trial = current + lift

    def within_limit(active):
        ratios = directional_ratios(rest, trial, active)
        return (abs(ratios - 1) <= limit).all(axis=1)

    # Each face votes on the motion about its own centroid. If the motion
    # gradient is g, a fraction t costs at most t*g of remaining stretch
    # in either direction. Leave a little room for the next contact step.
    bad = faces[~within_limit(faces)]
    for _ in range(8):
        if not len(bad):
            break
        targets = owner[bad]
        radius = abs(directional_ratios(rest, current, bad) - 1).max(axis=1)
        gain = directional_ratios(rest, lift, bad)[:, 0]
        fraction = np.divide(.95 * (limit - radius), gain, out=np.zeros_like(gain), where=gain > 0)
        np.clip(fraction, 0, 1, out=fraction)
        moves = lift[targets]
        center = moves.mean(axis=1, keepdims=True)
        center[locked[targets].any(axis=1)] = 0
        votes = (center - moves) * (1 - fraction[:, None, None])
        total = np.zeros_like(lift)
        np.add.at(total, targets, votes)
        counts = np.bincount(targets.ravel(), minlength=len(lift))
        moved = (counts[owner] > 0) & ~locked
        rows = owner[moved]
        lift[moved] += total[rows] / counts[rows, None]
        trial[moved] = current[moved] + lift[moved]
        active = faces[moved[faces].any(axis=1)]
        bad = active[~within_limit(active)]

    # Shared vertices can invalidate neighboring votes. Check the assembled
    # field, halving only affected pieces. Links join otherwise separate
    # pieces; different scales at the two ends would pull a seam apart.
    flipped = ~_oriented_faces(current, trial, faces)
    unsafe = np.concatenate((faces[flipped, 0], bad[:, 0]))
    active = faces
    for attempt in range(13):
        if not len(unsafe):
            break
        reduce = np.zeros(len(current), dtype=bool)
        reduce[islands[unsafe]] = True
        rows = reduce[islands]
        if attempt == 12:
            trial[rows] = current[rows]
            break
        lift[rows] *= .5
        trial[rows] = current[rows] + lift[rows]
        active = active[rows[active[:, 0]]]
        safe = within_limit(active) & _oriented_faces(current, trial, active)
        unsafe = active[~safe, 0]
    return trial


def initial_material(surface, budget, start, faces, margin, *, fixed, linked=(), limit):
    """Start at the smoothed garment, even when a full body push would fold it.

    Broad steps are guesses from a possibly penetrated state. Recompute body
    contacts after each accepted step; only the final joint solve can pass.
    """
    if not 0 < limit < 1:
        raise ValueError('Use a fractional material limit between zero and one.')
    margins = _margins(margin, len(faces))
    material = budget.faces
    owner, locked = _links(start, fixed, linked)
    islands = _islands(len(start), owner[material])[owner] if len(linked) else budget.islands
    current = start
    # Use an undirected fabric graph, not Euclidean proximity between layers.
    src = material.ravel()
    dst = material[:, [1, 2, 0]].ravel()
    length = np.linalg.norm(budget.rest[src] - budget.rest[dst], axis=1)
    if not np.all(length > 0):
        raise RepairRejected('The material graph contains a collapsed edge.')
    weight = 1 / length
    n = len(start)
    degree = np.bincount(src, weight, minlength=n) + np.bincount(dst, weight, minlength=n)
    degree[degree == 0] = 1
    for _ in range(8):
        centered = current - surface.origin
        lift = np.zeros_like(start)
        count = np.zeros(n)
        contacts = list(_supports(surface, centered, faces, margins))
        for rows, normals, offsets in contacts:
            deficit = offsets - _dot(centered[rows], normals)
            active = deficit > 0
            np.add.at(lift, rows[active], normals[active] * deficit[active, None])
            np.add.at(count, rows[active], 1)
        if not count.any():
            break
        lift /= np.maximum(count, 1)[:, None]
        lift[locked] = 0
        _link_lift(lift, linked, locked)
        # Carry large corrections across thin folds before averaging their
        # directions. Diffuse the lift only, never the garment positions.
        _extend_lift(src, dst, .05 * length, lift, locked)
        for _ in range(16):
            for axis in range(3):
                values = lift[:, axis]
                total = np.bincount(src, weight * values[dst], minlength=n)
                total += np.bincount(dst, weight * values[src], minlength=n)
                values += .75 * (total / degree - values)
            lift[locked] = 0
        _link_lift(lift, linked, locked)
        if np.max(_dot(lift, lift)) < surface.pad ** 2:
            break
        trial = _adaptive_lift(budget, current, lift, owner, locked, islands, limit)
        # Compare the same signed supports before and after. Refreshed
        # contacts need not have the same normals, rows or even count.
        if _shortfall(trial - surface.origin, contacts) >= _shortfall(centered, contacts):
            break
        current = trial

    result = repair_material(surface, budget, start, current, faces, margins, fixed=fixed, linked=linked, limit=limit)
    if not _oriented_step(current, result, material):
        raise RepairRejected('The final contact step risks turning a material triangle over.')
    return result


def _shortfall(points, contacts):
    total = 0.
    for rows, normals, offsets in contacts:
        missing = np.maximum(0, offsets - _dot(points[rows], normals))
        total += missing @ missing
    return total


@_material_arithmetic()
def _spread_amplitude(rest, current, material, owner, limit, amplitude):
    """Extend scalar displacement along fabric edges, never through space."""
    frame = _MaterialFrame(rest, material)
    ratios = _principal_values(frame.gradient(current))
    room = np.maximum(0., limit - abs(ratios - 1).max(axis=1))
    # A scalar linear field's gradient is bounded by its range divided
    # by the shortest altitude. One direction per island makes this also
    # a bound on the displacement gradient. Leave room for rounding.
    fade = .99 * room * _altitudes(frame).min(axis=1)
    corners = owner[material]
    for _ in range(128):
        values = amplitude[corners]
        floor = values.max(axis=1) - fade
        active = values.min(axis=1) < floor
        if not active.any():
            break
        np.maximum.at(amplitude, corners[active], floor[active, None])
    # A long panel may not have settled. The caller checks the actual
    # material lengths and orientation before using any proposal.


def _neighborhood_lift(budget, current, motion, owner, locked, limit, planes):
    """One warm start for islands where direct contact pushes turn faces over."""
    material = budget.faces
    rows, normals, offsets = (np.concatenate(parts) for parts in zip(*planes))
    need = offsets - _dot(motion[rows], normals)
    chosen = _deepest(len(motion), rows, need, (need > 0) & ~locked[rows])
    use = chosen[chosen < len(rows)]
    if not len(use):
        return None
    seeds = rows[use]
    direct = np.zeros_like(motion)
    direct[seeds] = normals[use] * need[use, None]
    unsafe = ~_oriented_faces(current, current + direct[owner], material)
    if not unsafe.any():
        return None

    islands = budget.islands if np.array_equal(owner, np.arange(len(owner))) else _islands(len(motion), owner[material])
    roots = islands[owner[material[:, 0]]]
    active = np.zeros(len(motion), dtype=bool)
    active[roots[unsafe]] = True
    # Weight each moving vertex once, regardless of contact multiplicity.
    direction = np.zeros_like(motion)
    np.add.at(direction, islands[seeds], direct[seeds])
    length = np.linalg.norm(direction, axis=1)
    active &= length > 0
    if not active.any():
        return None
    direction[active] /= length[active, None]
    direction[~active] = 0
    amplitude = np.maximum(0., _dot(direct, direction[islands]))
    _spread_amplitude(budget.rest, current, material, owner, limit, amplitude)

    # Don't cut the field off at a pin or move a linked detail in pieces.
    active[islands[locked & (amplitude > 0)]] = False
    # An opposing wall may be worse even when the total shortfall falls.
    # Clip the whole island by one fraction so the fade remains intact.
    patch = islands[rows]
    peak = np.zeros(len(motion))
    np.maximum.at(peak, patch, need)
    loss = -amplitude[rows] * _dot(direction[patch], normals)
    room = peak[patch] - need
    blocked = loss > room
    if blocked.any():
        fraction = np.ones(len(motion))
        np.minimum.at(fraction, patch[blocked], .99 * room[blocked] / loss[blocked])
        amplitude *= fraction[islands]
    lift = direction[islands] * amplitude[:, None]
    trial = current + lift[owner]
    over = (abs(directional_ratios(budget.rest, trial, material) - 1) > limit).any(axis=1)
    active[roots[over | ~_oriented_faces(current, trial, material)]] = False
    # Compare the same frozen supports per island. A large improvement
    # elsewhere must not pay for a worse contact on a separate panel.
    before = np.maximum(0., need)
    after = np.maximum(0., offsets - _dot(motion[rows] + lift[rows], normals))
    active[patch[after > peak[patch]]] = False
    gain = np.bincount(patch, before**2 - after**2, minlength=len(motion))
    active &= gain > 0
    if not active.any():
        return None
    lift[~active[islands]] = 0
    return lift


def _midpoint_travel(a, b, separation, length):
    """Necessary midpoint travel from two tight walls, before numerical tolerance."""
    difference = a - b
    excess = _dot(difference, separation) - np.linalg.norm(difference, axis=-1) * length
    speed = 2 * np.linalg.norm(a + b, axis=-1)
    # Parallel opposing walls with excess separation cannot be reconciled
    # by any common translation. At equality no travel is required.
    travel = np.where(excess > 0, np.inf, 0.)
    return np.divide(excess, speed, out=travel, where=(excess > 0) & (speed > 0))


def _surface_exits(surface, origin, direct, margin):
    """Find distinct first exits on finite body triangles, not extended tangent planes."""
    radius = 2 * np.linalg.norm(direct - origin, axis=1)
    for row, face in _pairs(surface.tree, origin - radius[:, None], origin + radius[:, None]):
        triangle = surface.body[face]
        axis = surface.normals[face]
        distance = _dot(triangle[:, 0] - origin[row], axis)
        valid = (distance > 0) & (distance <= radius[row])
        foot = origin[row] + distance[:, None] * axis
        for i in range(3):
            edge = triangle[:, (i + 1) % 3] - triangle[:, i]
            valid &= _dot(axis, np.cross(edge, foot - triangle[:, i])) >= 0
        points = foot + (margin[row] + surface.pad)[:, None] * axis
        valid &= np.linalg.norm(points - direct[row], axis=1) > surface.pad
        use = np.flatnonzero(valid)
        if not len(use):
            continue
        for k in use[~surface._inside(points[use])]:
            i = row[k]
            # A second surface beyond the first exit is not an alternative
            # wall of the buried point. Also check the padded endpoint.
            _, _, _, hit = surface.nearest.ray_cast(origin[i], axis[k], float(radius[i] + surface.pad))
            if hit is None or abs(hit - distance[k]) > surface.pad:
                continue
            _, outward, _, gap = surface.nearest.find_nearest(points[k])
            if gap >= margin[i] and np.dot(outward, axis[k]) > 0:
                yield i, axis[k], points[k]


def _exit_patch(rest, current, patch, positions, axes, choices, limit):
    """Bounded joint search. A face is scored once, when its last corner is assigned."""
    direct = positions[:len(rest)]
    prior = abs(directional_ratios(rest, direct, patch) - 1).max(axis=1)
    if prior.max() <= limit:
        return None
    # A lower patch peak can conceal damage to a different over-limit face.
    cap = np.maximum(limit, prior)
    oriented = _oriented_faces(current, direct, patch)
    left = patch
    right = patch[:, [1, 2, 0]]
    opposed = _dot(axes[left], axes[right]) < 0
    length = (1 + limit) * np.linalg.norm(rest[left] - rest[right], axis=2)
    baseline = _midpoint_travel(axes[left], axes[right], direct[left] - direct[right], length)
    # Corners without alternatives are fixed from the start. This includes
    # the entire boundary, so a reduction cannot move a conflict outside.
    rank = np.full(len(rest), -1, dtype=np.intp)
    rank[list(choices)] = np.arange(len(choices))
    last = rank[patch].max(axis=1)
    order = last.argsort()
    groups = np.split(order, np.searchsorted(last[order], np.arange(len(choices))))
    labels = np.arange(len(rest))[None, :]
    resolved = np.zeros(1, dtype=np.intp)
    travel = np.zeros(1)
    improved = np.zeros(1, dtype=bool)
    energy = np.zeros(1)
    worst = np.zeros(1)
    for (vertex, alternatives), group in zip(choices.items(), groups[1:]):
        count = len(alternatives)
        labels = np.repeat(labels, count, axis=0)
        labels[:, vertex] = np.tile(alternatives, len(energy))
        resolved = np.repeat(resolved, count)
        travel = np.repeat(travel, count)
        improved = np.repeat(improved, count)
        energy = np.repeat(energy, count)
        worst = np.repeat(worst, count)
        if len(group):
            faces = patch[group]
            ids = labels[:, faces]
            other = ids[:, :, [1, 2, 0]]
            bad = _dot(axes[ids], axes[other]) < 0
            conflict = opposed[group]
            valid = ~(bad & ~conflict).any(axis=(1, 2))
            resolved += conflict.sum() - bad.sum(axis=(1, 2))
            if conflict.any():
                i, j = ids[:, conflict], other[:, conflict]
                need = _midpoint_travel(axes[i], axes[j], positions[i] - positions[j], length[group][conflict])
                prior_need = baseline[group][conflict]
                valid &= (need <= prior_need).all(axis=1)
                improved |= (need < prior_need).any(axis=1)
                travel = np.maximum(travel, need.max(axis=1))

            # Compare assembled triangles, not isolated moves. Flatten
            # just this frontier for the shared material and area checks.
            points = positions[ids].reshape(-1, 3)
            src = np.tile(faces.ravel(), len(labels))
            triangles = np.arange(len(src)).reshape(-1, 3)
            values = directional_ratios(rest[src], points, triangles)
            peak = abs(values - 1).max(axis=1).reshape(len(labels), -1)
            safe = _oriented_faces(current[src], points, triangles).reshape(peak.shape)
            valid &= ~((~safe & oriented[group]) | (peak > cap[group])).any(axis=1)
            energy += _dot(peak, peak) - prior[group] @ prior[group]
            worst = np.maximum(worst, peak.max(axis=1))
            eligible = np.flatnonzero(valid)
            if not len(eligible):
                return None
        else:
            eligible = np.arange(len(labels))

        # Pruning limits work, not the acceptance criteria. A missed
        # combination leaves the original walls in place.
        best = np.lexsort((energy[eligible], worst[eligible], -resolved[eligible], travel[eligible]))[:32]
        keep = eligible[best]
        labels = labels[keep]
        resolved = resolved[keep]
        travel = travel[keep]
        improved = improved[keep]
        energy = energy[keep]
        worst = worst[keep]
    good = np.flatnonzero(((resolved > 0) | improved) & (energy < 0))
    return labels[good[0]] if len(good) else None


def _wall_edges(count, material, rows, normals):
    index = np.full(count, -1, dtype=np.intp)
    index[rows] = np.arange(len(rows))
    left = index[material.ravel()]
    right = index[material[:, [1, 2, 0]].ravel()]
    both = (left >= 0) & (right >= 0)
    left, right = left[both], right[both]
    return index, left, right, _dot(normals[left], normals[right]) < 0


def _coherent_exits(surface, rest, base, current, material, faces, margins, planes, limit):
    """Choose body surfaces jointly; report whether the patch had opposing buried walls."""
    rows, normals, offsets = planes[0]
    if len(rows) < 2 or (np.diff(rows) <= 0).any():
        return False
    # Only the inside-vertex pass supplies one nearest wall per buried
    # vertex. A triangle separator must never be changed corner by corner.
    index, left, right, opposed = _wall_edges(len(base), material, rows, normals)
    if not opposed.any() or not surface._inside(current[rows[:1]])[0]:
        return False

    # Keep layers out of this single-wall comparison.
    blocked = np.zeros(len(base), dtype=bool)
    for ids, _, _ in planes[1:]:
        blocked[ids] = True
    floor = np.zeros(len(base))
    np.maximum.at(floor, faces, margins[:, None])
    direct = current.copy()
    direct[rows] += normals * (offsets - _dot(current[rows] - base[rows], normals))[:, None]
    selected = np.zeros(len(base), dtype=bool)
    selected[rows[left[opposed]]] = True
    selected[rows[right[opposed]]] = True
    # Join even currently compatible edges between conflict endpoints:
    # otherwise two decisions could invalidate the same boundary face.
    i, j = rows[left], rows[right]
    shared = selected[i] & selected[j]
    roots = _islands(len(base), np.column_stack((i[shared], j[shared])))
    incident, corner = np.nonzero(selected[material])
    component = roots[material[incident, corner]]
    order = component.argsort()
    cuts = np.flatnonzero(np.diff(component[order])) + 1
    for group in np.split(order, cuts):
        vertices, inverse = np.unique(material[np.unique(incident[group])], return_inverse=True)
        patch = inverse.reshape(-1, 3)
        ids = index[vertices]
        movable = selected[vertices]
        movable[patch[blocked[vertices[patch]].any(axis=1)]] = False
        local = np.flatnonzero(movable)
        if not len(local):
            continue
        receivers = vertices[local]
        exits = _surface_exits(surface, current[receivers], direct[receivers], floor[receivers])
        # Shared edges can produce duplicate hits on coplanar triangles.
        # Order alternatives geometrically, independent of BVH traversal.
        unique = {(local[i], *axis, *point) for i, axis, point in exits}
        if not unique:
            continue
        choices = {}
        alternatives = []
        for key in sorted(unique):
            target = key[0]
            choices.setdefault(target, [target]).append(len(vertices) + len(alternatives))
            alternatives.append(key[1:])
        options = np.asarray(alternatives)
        directions, points = options[:, :3], options[:, 3:]
        axes = np.zeros((len(vertices), 3))
        supported = ids >= 0
        axes[supported] = normals[ids[supported]]
        labels = _exit_patch(rest[vertices], current[vertices], patch, np.vstack((direct[vertices], points)),
                             np.vstack((axes, directions)), choices, limit)
        if labels is None:
            continue
        changed = labels >= len(vertices)
        selected_options = labels[changed] - len(vertices)
        destinations = ids[changed]
        normals[destinations] = directions[selected_options]
        offsets[destinations] = _dot(points[selected_options] - base[vertices[changed]], normals[destinations])
    return True


def _relocation_steps(rest, current, material, owner, wall, base, limit):
    """Move each buried conflict and its taper together before querying new walls."""
    rows, axes, offsets = wall
    index, left, right, opposed = _wall_edges(len(current), material, rows, axes)
    if not opposed.any():
        return
    i, j = left[opposed], right[opposed]
    depth = offsets - _dot(current[rows] - base[rows], axes)
    direct = current[rows] + depth[:, None] * axes
    length = (1 + limit) * np.linalg.norm(rest[rows[i]] - rest[rows[j]], axis=1)
    travel = _midpoint_travel(axes[i], axes[j], direct[i] - direct[j], length)
    active = travel > 0
    if not active.any():
        return
    i, j = i[active], j[active]
    edges = np.column_stack((rows[i], rows[j]))
    roots = _islands(len(current), edges)
    core = np.unique(edges)
    amplitude = np.zeros(len(current))
    np.maximum.at(amplitude, roots[core], depth[index[core]])
    amplitude[core] = amplitude[roots[core]]
    _spread_amplitude(rest, current, material, owner, limit, amplitude)
    # A stronger nearby taper must not shear a weaker core.
    if (amplitude[edges[:, 0]] != amplitude[edges[:, 1]]).any():
        return

    # Tapers meeting along a material edge must agree on a direction.
    # Choose the most restricted edge of the merged region, not the
    # nearest vertex in space (which could belong to another sheet).
    a, b = material.ravel(), material[:, [1, 2, 0]].ravel()
    moving = (amplitude[a] > 0) & (amplitude[b] > 0)
    region = _islands(len(current), np.column_stack((a[moving], b[moving])))
    order = np.argsort(-travel[active], kind='stable')
    groups, first = np.unique(region[edges[order, 0]], return_index=True)
    chosen = order[first]
    u, v = i[chosen], j[chosen]
    swap = depth[u] < depth[v]
    primary = axes[np.where(swap, v, u)]
    secondary = axes[np.where(swap, u, v)]
    direction = np.zeros_like(current)
    for field in (primary + secondary, primary, secondary):
        size = np.linalg.norm(field, axis=1)
        valid = size > 1e-10
        if not valid.any():
            continue
        direction[groups] = 0
        direction[groups[valid]] = field[valid] / size[valid, None]
        step = amplitude[:, None] * direction[region]
        trial = current + step
        if (_oriented_step(current, trial, material)
                and (abs(directional_ratios(rest, trial, material) - 1) <= limit).all()):
            yield step


def _relocation_score(surface, original, points, faces, margins, limit):
    """Compare relaxed states on the same material reference and actual contact mesh."""
    material = original.faces
    error = abs(directional_ratios(original.points, points, material) - 1).max(axis=1)
    a, b, c = original.points[material[error > limit]].transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()
    body = surface.check(points + surface.origin, faces, margins)
    layers = FabricSurface(points, faces).new_overlaps(original)
    return error.max(), area, body, len(layers)


def _relocate(surface, original, base, current, motion, faces, margins, owner, locked, planes, limit):
    """Only replace a failed first solve with a settled, non-regressing alternative."""
    rest, material = original.points, original.faces
    for step in _relocation_steps(rest, current, material, owner, planes[0], base, limit):
        trial = current + step
        fresh = list(_supports(surface, trial, faces, margins))
        body_count = len(fresh)
        try:
            fresh.extend(_layer_planes(original, trial, faces, locked, surface.pad))
            walls = [(r, n, h - _dot(base[r], n)) for r, n, h in fresh]
            if len(walls) > body_count:
                _retarget_layers(rest, base, material, trial, walls, surface.pad, limit)
            if body_count == 1:
                _coherent_exits(surface, rest, base, trial, material, faces, margins, walls, limit)
            candidate = trial - base
            result = _relax(rest, base, material, candidate, owner, locked, limit, walls, surface.pad * .01)
        except RepairRejected:
            continue
        before = _relocation_score(surface, original, base + motion, faces, margins, limit)
        after = _relocation_score(surface, original, result, faces, margins, limit)
        if any(new > old for new, old in zip(after, before)):
            continue
        motion[:] = candidate
        planes[:] = walls
        return result
    return None


def repair_material(surface, budget, start, proposed, faces, margin, *, fixed, linked=(), limit):
    """Refine a world-space proposal. Links share a translation from start.

    Original triangles define the stretch metric. Current triangles define
    contact. Callers must recheck after storage and any retessellation.
    """
    if not 0 < limit < 1:
        raise ValueError('Use a fractional material limit between zero and one.')
    margins = _margins(margin, len(faces))
    base = start - surface.origin
    rest = budget.rest - surface.origin
    original = FabricSurface(rest, budget.faces)
    motion = proposed - start
    owner, locked = _links(start, fixed, linked)
    for group in linked:
        motion[group[0]] = motion[group].mean(axis=0)
    motion[locked] = 0
    planes = []
    relocate_from = None
    for step in range(8):
        try:
            current = _relax(rest, base, budget.faces, motion, owner, locked, limit, planes, surface.pad * .01)
        except _RelaxationLimit:
            if relocate_from is None:
                raise
            current = _relocate(surface, original, base, relocate_from, motion, faces, margins,
                                owner, locked, planes, limit)
            if current is None:
                raise
        relocate_from = None
        contacts = list(_supports(surface, current, faces, margins))
        body_count = len(contacts)
        contacts.extend(_layer_planes(original, current, faces, locked, surface.pad))
        if not contacts:
            break
        first = not planes and not len(linked) and not locked.any()
        choose_split = first and len(contacts) > body_count
        for rows, normals, offsets in contacts:
            planes.append((owner[rows], normals, offsets - _dot(base[rows], normals)))
        if choose_split:
            _retarget_layers(rest, base, budget.faces, current, planes, surface.pad, limit)
        if step == 0:
            lift = _neighborhood_lift(budget, current + surface.origin, motion, owner, locked, limit, planes)
            if lift is not None:
                motion += lift
                # Spend one of the existing rounds on a fresh contact query.
                # A previous exit normal need not describe the moved cloth.
                planes.clear()
                continue
        if first and body_count == 1:
            if _coherent_exits(surface, rest, base, current, budget.faces, faces, margins, planes, limit):
                relocate_from = current
    else:
        raise RepairRejected('New contact remained after material repair.')

    result = start + motion[owner]
    # A reflection can have perfect principal stretches. Keep this guard
    # independent of both length checks and nonadjacent intersections.
    material = budget.faces
    if (_dot(_normals(budget.rest[material]), _normals(result[material])) <= 0).any():
        raise RepairRejected('A material triangle turned over.')
    if (abs(directional_ratios(budget.rest, result, material) - 1) > limit).any():
        raise RepairRejected('The final material lengths exceed the limit.')
    if surface.check(result, faces, margins):
        raise RepairRejected('The final correction misses the body gap.')
    if FabricSurface(result - surface.origin, faces).new_overlaps(original):
        raise RepairRejected('The final correction crosses another layer.')
    return result
