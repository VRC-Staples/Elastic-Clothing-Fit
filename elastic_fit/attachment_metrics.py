"""World-space attachment errors. The support is a reference frame, not a rigid constraint on fabric."""

import numpy as np

from .attachment_motion import rigid_frame, transport


def edge_change(before, after, triangles):
    def lengths(points):
        t = points[triangles]
        return np.linalg.norm(t - np.roll(t, 1, axis=1), axis=2)

    return float(np.max(np.abs(lengths(after) - lengths(before))))


def measure(before, after, patch, rows, triangles, scale):
    return measure_target(before, after, patch, rows, triangles, scale)[0]


def measure_target(before, after, patch, rows, triangles, scale):
    """Report relative rotation, not the angle of the patch in the world."""
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('Choose a positive world scale.')
    uncertainty = .001 / scale
    expected, _, residual = transport(before, after, patch, rows, uncertainty=uncertainty)
    actual = after[rows]
    _, _, _, angle, rigid_error = rigid_frame(expected, actual, uncertainty)
    metrics = dict(tracking_error_mm=float(np.max(np.linalg.norm(actual - expected, axis=1))) * scale,
                   rotation_error_deg=angle, support_error_mm=residual * scale, rigid_error_mm=rigid_error * scale,
                   shape_error_mm=edge_change(before, after, triangles) * scale)
    if not all(np.isfinite(value) for value in metrics.values()):
        raise ValueError('Cannot measure non-finite attachment geometry.')
    return metrics, expected
