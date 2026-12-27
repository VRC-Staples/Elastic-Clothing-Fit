"""Offline shape limiter for successive proposals on one indexed garment."""

import numpy as np

from .torso_prefit import _MaterialFrame, _material_arithmetic, _material_faces


def _islands(count, faces):
    # A single interpolation factor per connected piece keeps shared vertices
    # consistent without letting a small, separate panel stall the whole fit.
    parent = np.arange(count, dtype=np.int32)
    while True:
        roots = parent[faces]
        first = roots.min(axis=1)
        if np.all(roots == first[:, None]):
            return parent
        np.minimum.at(parent, roots, first[:, None])
        parent = parent[parent]


class MaterialBudget:
    """Cap the gradient of total displacement from a fixed material reference.

    This sufficient condition also limits rotations. It does not imply a body
    gap or layer separation. Recheck those on the resulting stored mesh.
    """

    def __init__(self, rest, faces):
        self.rest = np.asarray(rest, dtype=np.float64)
        self.faces = _material_faces(faces, len(self.rest))
        if not len(self.faces) or not np.isfinite(self.rest).all():
            raise ValueError('Use finite reference vertices and at least one material triangle.')
        self.islands = _islands(len(self.rest), self.faces)

    @_material_arithmetic()
    def advance(self, start, proposed, limit, *, fixed=None):
        """Limit a stage without resetting the budget after a previous stage."""
        if not 0 < limit < 1:
            raise ValueError('Use a fractional deformation limit between zero and one.')
        start = np.asarray(start, dtype=np.float64)
        proposed = np.asarray(proposed, dtype=np.float64)
        if (start.shape != self.rest.shape or proposed.shape != self.rest.shape
                or not np.isfinite(start).all() or not np.isfinite(proposed).all()):
            raise ValueError('Each stage needs finite coordinates for every reference vertex.')
        frame = _MaterialFrame(self.rest, self.faces)
        previous = frame.peak(start)
        if (previous > limit).any():
            raise ValueError('The starting mesh already exceeds the deformation limit.')
        if fixed is not None:
            proposed = proposed.copy()
            proposed[fixed] = start[fixed]
        peak = frame.peak(proposed)
        if not (peak > limit).any():
            return proposed
        step = proposed - start
        # Relax only the incremental displacement, never the original folds.
        # A centroid vote from each incident offending face respects topology.
        for _ in range(4):
            active = self.faces[peak > limit]
            votes = step[active].mean(axis=1)
            total = np.zeros_like(step)
            np.add.at(total, active, votes[:, None, :])
            counts = np.bincount(active.ravel(), minlength=len(step))
            rows = counts > 0
            if fixed is not None:
                rows[fixed] = False
            step[rows] = (step[rows] + total[rows] / counts[rows, None]) * 0.5
            candidate = start + step
            peak = frame.peak(candidate)
            if not (peak > limit).any():
                return candidate

        # Convex bound on each face: (1-t)*previous + t*peak <= limit.
        # Use the tightest upper bound across each island, not a different
        # blend at each corner (which would introduce another gradient).
        over = peak > limit
        fraction = frame.fractions(start, step, over, previous[over], peak, limit)
        scale = np.ones(len(step))
        np.minimum.at(scale, self.islands[self.faces[over, 0]], fraction)
        step *= scale[self.islands, None]
        candidate = start + step
        if (frame.peak(candidate) > limit).any():
            raise ValueError('The rounded stage exceeds the deformation limit. Move the garment closer to the origin.')
        return candidate
