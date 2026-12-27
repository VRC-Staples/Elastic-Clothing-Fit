"""Resolve attachment declarations once and check the actual evaluated result at both stages."""

from dataclasses import dataclass

import numpy as np

from .attachment_metrics import edge_change
from .attachment_motion import transport
from .clearance import _bounds_tree, _close_pairs, _pairs
from .diagnostics import _components
from .fit_groups import group_indices
from .opening_loops import require_fabric_fans


# Same world-space readback budget as the protected-wrap controls. Approval
# of a particular Blender result still uses the exact local and posed digests.
_READBACK_MM = .001


def _maximum(delta):
    return float(np.linalg.norm(delta, axis=1).max())


@dataclass(frozen=True)
class Attachment:
    name: str
    support: str
    rows: np.ndarray
    patch: np.ndarray
    triangles: np.ndarray

    def target(self, before, after):
        return transport(before, after, self.patch, self.rows)[0]

    def evidence(self, before, after, scale, *, enforce=True):
        target, angle, residual = transport(before, after, self.patch, self.rows, uncertainty=_READBACK_MM / scale)
        actual = after[self.rows]
        error = _maximum(actual - target) * scale

        change = edge_change(before, after, self.triangles) * scale
        if not enforce:
            # Ordinary wrapping can deform the detail. Its support rotation
            # would not describe the accessory itself.
            return dict(tracking_error_mm=error, shape_error_mm=change)
        if not (error <= _READBACK_MM and change <= 2 * _READBACK_MM):
            raise ValueError(f'Cannot reproduce the rigid attachment of {self.name!r} to {self.support!r}. Check the rig and scale.')
        return dict(displacement_mm=_maximum(actual - before[self.rows]) * scale, rotation_deg=angle,
                    support_error_mm=residual * scale, tracking_error_mm=error, shape_error_mm=change)


def bind(cloth, declarations, faces, moved, fixed):
    """One complete accessory and one connected support patch, never an implicit chain."""
    size = len(cloth.data.vertices)
    taken = np.zeros(size, dtype=bool)
    taken[fixed] = True

    def piece(name, *, whole):
        rows = group_indices(cloth, name)
        if taken[rows].any():
            raise ValueError('Keep fixed pieces, accessories and support patches in disjoint groups.')
        taken[rows] = True
        selected = np.zeros(size, dtype=bool)
        selected[rows] = True
        corners = selected[faces]
        inside = corners.all(axis=1)
        if whole and (selected[moved].any() or np.any(corners.any(axis=1) != inside)):
            raise ValueError(f'{name!r} must contain one whole accessory separate from the fabric.')
        triangles = faces[inside]
        if len(np.unique(triangles)) != len(rows) or np.any(_components(triangles, size) != 0):
            raise ValueError(f'Choose one connected patch of complete triangles for {name!r}, without loose vertices.')
        require_fabric_fans(faces, rows, size)
        return rows, triangles

    result = []
    for name, support in declarations:
        rows, triangles = piece(name, whole=True)
        patch, _ = piece(support, whole=False)
        result.append(Attachment(name, support, rows, patch, triangles))
    return result


def layer_hits(points, faces, bindings, tolerance):
    """Yield accessory-local and garment triangle indices in bounded batches."""
    corners = points[faces]
    tree = _bounds_tree(corners)
    for binding in bindings:
        hardware = points[binding.triangles]
        own = np.isin(faces[:, 0], binding.rows)
        for a, b in _pairs(tree, hardware.min(axis=1) - tolerance, hardware.max(axis=1) + tolerance):
            other = ~own[b]
            if other.any():
                i, j = a[other], b[other]
                hits = _close_pairs(hardware[i], corners[j], np.full(len(i), tolerance))
                if hits.any():
                    yield binding, i[hits], j[hits]


def require_separation(points, faces, bindings, tolerance):
    """Also screen contacts that the swept test skips because both pieces move together."""
    for binding, _, _ in layer_hits(points, faces, bindings, tolerance):
        raise ValueError(f'Cannot verify separation between {binding.name!r} and another layer. Check spacing.')
