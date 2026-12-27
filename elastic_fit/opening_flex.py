"""One bounded dilation per independent opening, in the garment's fitting pose."""

import numpy as np

from . import wrap_shape
from .clearance import RepairRejected, _dot
from .contact_projection import project


class Openings:
    def __init__(self, start, faces, fixed, linked, limit):
        self.limit = limit
        protected = fixed.copy()
        for link in linked:
            protected[link] = True
        self.rims = {}
        self.radial = np.zeros_like(start)
        # Use cyclic order, not the sorted rows of a merged translation group.
        # Local Wrap already rejects incomplete topology before contact repair.
        for ring in wrap_shape._boundaries(faces)[0]:
            if protected[ring].any():
                continue
            points = start[ring]
            eps = 8 * np.finfo(np.float32).eps * np.max(np.abs(points))
            width, simple = wrap_shape._width(points, eps)
            if not simple or width <= eps:
                continue
            centered = points - points.mean(axis=0)
            radius = np.linalg.norm(centered, axis=1).max()
            self.radial[ring] = centered / radius
            self.rims[min(ring)] = (ring, radius, width)

    def bind(self, corners, owner, normals, depths, groups):
        """Prepare the same half-spaces for the initial and post-diffusion solves."""
        # At corner i require n·t + (n·radial_i) d >= depth. The change d
        # in maximum radius keeps all four unknowns in the same length units.
        roots, rows = np.unique(owner[corners], return_inverse=True)
        active = {}
        for root, (ring, radius, _) in self.rims.items():
            row = roots.searchsorted(root)
            if row < len(roots) and roots[row] == root:
                active[root] = (row, ring, radius)
        translate = [group for group in groups if group[0] not in active]
        axes = np.zeros((len(rows) + 2 * len(active), 4))
        planes = axes[:len(rows)]
        planes[:, :3] = normals
        planes[:, 3] = _dot(normals, self.radial[corners])
        lengths = np.linalg.norm(planes, axis=1)
        planes /= lengths[:, None]
        axes[len(rows)::2, 3] = 1
        axes[len(rows) + 1::2, 3] = -1
        bounds = np.repeat([r for r, _, _ in active.values()], 2).astype(np.intp)
        caps = np.repeat([radius for _, _, radius in active.values()], 2) * self.limit
        units = np.concatenate((rows, bounds))
        offsets = np.concatenate((depths / lengths, -caps))

        def solve(field, *, spread=False):
            # Gather a displacement field into one translation and optionally
            # one scale per unit. A non-contacted rim only inherits translation.
            if spread:
                for group in translate:
                    field[group[0]] = field[group].mean(axis=0)
            state = np.zeros((len(roots), 4))
            state[:, :3] = field[roots]
            for row, ring, _ in active.values():
                moves = field[ring]
                radial = self.radial[ring]
                state[row, :3] = moves.mean(axis=0)
                state[row, 3] = _dot(moves, radial).sum() / _dot(radial, radial).sum()
            result = project(units, axes, offsets, state)
            if result is None:
                raise RepairRejected('Local Wrap could not clear the body within the opening limits. Check placement and linked rims.')
            field[roots] = result[:, :3]
            motion = field[owner]
            for row, ring, _ in active.values():
                motion[ring] += self.radial[ring] * result[row, 3]
            return motion

        return solve

    def check(self, actual, root):
        """Check the evaluated rows independently of the contact solution."""
        ring, radius, width = self.rims[root]
        directions = self.radial[ring]
        points = actual[ring]
        eps = 8 * np.finfo(np.float32).eps * np.max(np.abs(points))
        span, simple = wrap_shape._width(points, eps)
        if not simple or abs(span - width) > width * self.limit:
            raise RepairRejected('Local Wrap would fold an opening or exceed Max Opening Change.')
        # A matching width alone cannot rule out shear, rotation or a moved notch.
        centered = points - points.mean(axis=0)
        fitted = _dot(centered, directions).sum() / _dot(directions, directions).sum()
        tolerance = min(1e-6, width * 1e-4)
        if (abs(fitted - radius) > radius * self.limit or
                np.any(np.linalg.norm(centered - fitted * directions, axis=1) > tolerance)):
            raise RepairRejected('The evaluated opening changed shape. Check the rig and starting placement.')
