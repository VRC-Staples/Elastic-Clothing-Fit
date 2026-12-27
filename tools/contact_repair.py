"""Offline recovery for a shape-limited correction that lost its body gap."""

import numpy as np

from elastic_fit.clearance import RepairRejected, _margins
from elastic_fit.contact_projection import _project_sweeps, _supports
from .torso_prefit import directional_ratios


def _project(points, rows, normals, offsets, fixed, tolerance):
    """Keep tangential freedom. Revisit *all* half-spaces after each move."""
    if not _project_sweeps(points, rows, normals, offsets, fixed, tolerance):
        raise RepairRejected('The contact planes did not settle together.')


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
