"""Offline recovery for a shape-limited correction that lost its body gap."""

import numpy as np

from elastic_fit.clearance import RepairRejected, _dot, _face_shift, _margins, _normals
from .torso_prefit import directional_ratios


def _deepest(count, rows, deficit, active):
    """Pick one contact per moving unit; ties use the first active row."""
    largest = np.zeros(count)
    np.maximum.at(largest, rows, deficit)
    best = np.flatnonzero(active & (deficit == largest[rows]))
    chosen = np.full(count, len(rows), dtype=np.intp)
    np.minimum.at(chosen, rows[best], best)
    return chosen


def _project(points, rows, normals, offsets, fixed, tolerance):
    """Keep tangential freedom. Revisit *all* half-spaces after each move."""
    if not _project_sweeps(points, rows, normals, offsets, fixed, tolerance):
        raise RepairRejected('The contact planes did not settle together.')


def _project_sweeps(points, rows, normals, offsets, fixed, tolerance):
    """Independent rows can settle even if another moving unit cannot."""
    previous = None
    for _ in range(64):
        deficit = offsets - _dot(points[rows], normals)
        active = deficit > tolerance
        if not active.any():
            return True
        if fixed[rows[active]].any():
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


def _supports(surface, points, faces, margins):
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
        yield buried, outward, offsets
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


def recover_contact(surface, budget, start, limited, faces, margin, *, fixed, limit):
    """Restore missing contact while keeping the original material reference.

    For unlinked, fixed-topology trials only. Use the original material
    triangles for strain and the current tessellation for body contact.
    The caller still checks the stored mesh, repair edges, folds and layers.
    """
    margins = _margins(margin, len(faces))
    origin = surface.origin
    base = start - origin
    points = limited - origin
    points[fixed] = base[fixed]
    rest = budget.rest - origin
    material = budget.faces
    planes = []
    for _ in range(6):
        contacts = list(_supports(surface, points, faces, margins))
        if not contacts:
            break
        planes.extend(contacts)
        rows, normals, offsets = (np.concatenate(parts) for parts in zip(*planes))
        # Only incident triangles need a new gradient after a local step.
        affected = np.arange(len(material))
        for _ in range(128):
            _project(points, rows, normals, offsets, fixed, surface.pad * 0.01)
            patch = material[affected]
            displacement = points - rest
            peak = directional_ratios(rest, displacement, patch)[:, 0]
            over = peak > limit
            if not over.any():
                break
            # Scale only the nonuniform part of each face's displacement.
            # A translation costs no material strain. Aim slightly inside
            # the budget: shared corners average several competing changes,
            # and contact projections can undo part of the relaxation.
            bad = patch[over]
            field = displacement[bad]
            fraction = 1 - .95 * limit / peak[over]
            votes = (field.mean(axis=1, keepdims=True) - field) * fraction[:, None, None]
            total = np.zeros_like(points)
            np.add.at(total, bad, votes)
            count = np.bincount(bad.ravel(), minlength=len(points))
            moved = (count > 0) & ~fixed
            points[moved] += total[moved] / count[moved, None]
            moved[rows] = True
            affected = np.flatnonzero(moved[material].any(axis=1))
        else:
            raise RepairRejected('The contact correction exceeded the material budget.')

    result = points + origin
    unchanged = (points == base).all(axis=1)
    result[unchanged] = start[unchanged]
    if surface.check(result, faces, margins):
        raise RepairRejected('The contact correction did not restore the gap.')
    if (directional_ratios(budget.rest, result - budget.rest, material)[:, 0] > limit).any():
        raise RepairRejected('The stored correction exceeded the material budget.')
    return result
