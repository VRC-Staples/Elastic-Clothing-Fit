"""Rigid motion of a separate detail from an explicitly indexed fabric patch."""

import numpy as np


def transport(before, after, patch, accessory, *, uncertainty=0.):
    """Fit one proper rotation in world space. Return targets, degrees and worst patch residual."""
    a, b, rotation, angle, residual = rigid_frame(before[patch], after[patch], uncertainty)
    return (before[accessory] - a) @ rotation + b, angle, residual


def rigid_frame(source, target, uncertainty):
    """Fit two corresponding point sets, reporting residuals independently of transport."""
    if len(source) < 3 or not np.isfinite(source).all() or not np.isfinite(target).all():
        raise ValueError('Choose a finite support patch with at least three vertices.')
    a, b = source.mean(axis=0), target.mean(axis=0)
    x, y = source - a, target - b
    # Row vectors, as in candidate_material. The second independent direction
    # fixes the normal on a sheet. Never follow a reflected solid patch.
    u, s, vt = np.linalg.svd(x.T @ y)
    nx, ny = np.linalg.norm(x), np.linalg.norm(y)
    resolution = 64 * np.finfo(float).eps * nx * ny
    # A perturbation of either centered cloud by at most d in Frobenius
    # norm can perturb the covariance by d*(nx+ny) + d². Do not trust a
    # second direction that can disappear within the coordinate uncertainty.
    d = np.sqrt(len(source)) * uncertainty
    if s[1] <= resolution + d * (nx + ny + d):
        raise ValueError('Support is collapsed or collinear. Choose a wider fabric patch.')
    if np.linalg.det(u @ vt) < 0:
        if s[2] > resolution:
            raise ValueError('The support reflected. Choose a smaller patch that moves together.')
        u[:, -1] *= -1
    rotation = u @ vt
    angle = np.degrees(np.arccos(np.clip((rotation.trace() - 1) / 2, -1., 1.)))
    residual = np.linalg.norm(x @ rotation - y, axis=1).max()
    return a, b, rotation, float(angle), float(residual)
