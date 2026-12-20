"""Offline candidate for upright garments already aligned from hip to neck.

Use corresponding interior landmarks on two closed, outward-facing bodies in
matching poses. All positions are world coordinates. No rig or garment part is
identified by proximity. Only pass fabric with known torso correspondence.
"""

from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np


@contextmanager
def _material_arithmetic():
    try:
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            yield
    except FloatingPointError as exc:
        raise ValueError('The material calculation exceeded the numeric range. Check the mesh and scales.') from exc


@dataclass(frozen=True)
class Torso:
    hip: np.ndarray
    axis: np.ndarray
    spans: np.ndarray
    centers: np.ndarray

    # Stay below the neck. Measure the first exits from the torso, not the
    # outermost surfaces of arms alongside it. Fractions refer to world Z.
    levels = np.linspace(0, 0.8, 9)

    @classmethod
    @_material_arithmetic()
    def measure(cls, skin, hip, neck):
        """Cast from world-space landmarks into the body's world-space BVH."""
        hip = np.asarray(hip, dtype=float)
        axis = np.subtract(neck, hip)
        height = axis[2]
        if not height > 0 or not np.isfinite([hip, axis]).all():
            raise ValueError('Place the neck above the hip in world Z.')
        # Express each body in its own torso units. Global size and the
        # lean of the landmark line were already transferred at registration.
        spans = np.empty((len(cls.levels), 2))
        centers = np.empty_like(spans)
        for i, level in enumerate(cls.levels):
            origin = hip + axis * level
            for j, direction in enumerate(((1, 0, 0), (0, 1, 0))):
                front = skin.ray_cast(origin, direction)
                back = skin.ray_cast(origin, tuple(-x for x in direction))
                if (front[0] is None or back[0] is None
                        or not (0 < front[1][j] < np.inf and -np.inf < back[1][j] < 0)
                        or not (0 < front[3] < np.inf and 0 < back[3] < np.inf)):
                    raise ValueError(f'No opposing torso exits at {level:.0%} of hip-to-neck height. Check both landmarks.')
                spans[i, j] = (front[3] + back[3]) / height
                centers[i, j] = (front[3] - back[3]) * 0.5 / height
        if not np.all((spans > 0) & np.isfinite(spans) & np.isfinite(centers)):
            raise ValueError('The torso profile needs finite widths and centers.')
        return cls(hip, axis, spans, centers)


def directional_ratios(rest, field, faces):
    """Extreme length ratios in *all* material directions of each reference face.

    For a displacement field these are relative displacement gradients. For
    final coordinates they are principal stretches. Use the same indexed
    material corners on both sides, even if a quad later changes diagonals.
    """
    return _principal_values(material_gradient(rest, field, faces))


@_material_arithmetic()
def _principal_values(gradient):
    try:
        values = np.linalg.svd(gradient, compute_uv=False)
    except np.linalg.LinAlgError as exc:
        raise ValueError('Could not measure the material directions.') from exc
    if not np.all(np.isfinite(values) & (values >= 0)):
        raise ValueError('The material lengths are outside the numeric range.')
    return values


def _material_faces(faces, count):
    faces = np.asarray(faces)
    if (faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu'
            or (faces.size and (faces.min() < 0 or faces.max() >= count))):
        raise ValueError('Material triangles must refer to three mesh vertices.')
    return faces


class _MaterialFrame:
    """Reuse the reference basis while testing several stages of one proposal."""

    def __init__(self, rest, faces):
        rest = np.asarray(rest, dtype=np.float64)
        if rest.ndim != 2 or rest.shape[1] != 3:
            raise ValueError('Use three coordinates per material vertex.')
        self.shape = rest.shape
        self.i, self.j, self.k = _material_faces(faces, len(rest)).T
        self.a, self.b = self._edges(rest)
        # Compute shape in face units. Squaring an unscaled area can underflow
        # on tiny but sound faces, or overflow on large ones.
        scale = np.maximum(np.max(abs(self.a), axis=1), np.max(abs(self.b), axis=1))
        if not np.all(np.isfinite(scale) & (scale > 0)):
            raise ValueError('The reference contains a collapsed or invalid triangle.')
        a, b = self.a / scale[:, None], self.b / scale[:, None]
        length = np.linalg.norm(a, axis=1)
        area = np.linalg.norm(np.cross(a, b), axis=1)
        if not np.all(area > 64 * np.finfo(float).eps):
            raise ValueError('The reference contains a collapsed or nearly collinear triangle.')
        self.length = (length * scale)[:, None]
        self.projection = (np.einsum('ij,ij->i', a, b) / length * scale)[:, None]
        self.height = (area / length * scale)[:, None]

    def _edges(self, field):
        field = np.asarray(field, dtype=np.float64)
        if field.shape != self.shape:
            raise ValueError('The material field must match the reference vertices.')
        corner = field[self.i]
        return field[self.j] - corner, field[self.k] - corner

    def gradient(self, field, *, displacement=False):
        u, v = self._edges(field)
        if displacement:
            # Compare stored edges, not rounded per-vertex translations. A
            # large common shift can otherwise hide an entire collapsed face.
            u -= self.a
            v -= self.b
        u /= self.length
        v -= u * self.projection
        v /= self.height
        result = np.stack((u, v), axis=2)
        if not np.isfinite(result).all():
            raise ValueError('The material gradient must be finite.')
        return result

    def peak(self, points):
        # Only the largest singular value is needed for limiting. Compute it
        # from the two eigenvalues of the 2x2 Gram matrix, without a batch SVD.
        gradient = self.gradient(points, displacement=True)
        scale = np.max(abs(gradient), axis=(1, 2))
        gradient /= np.where(scale > 0, scale, 1)[:, None, None]
        u, v = gradient[:, :, 0], gradient[:, :, 1]
        a = np.einsum('ij,ij->i', u, u)
        b = np.einsum('ij,ij->i', v, v)
        c = np.einsum('ij,ij->i', u, v)
        return scale * np.sqrt((a + b + np.hypot(a - b, 2 * c)) * 0.5)

    def fractions(self, start, step, over, old, peak, limit):
        """Bound each offending face before choosing a shared interpolation."""
        room = limit - old
        increase = peak[over] - old
        fraction = room / increase
        # Adding a small step to world coordinates can round by far more than
        # one ULP of the fraction. Estimate that error in material units via
        # the same edge length, projection and altitude as the gradient.
        magnitude = 0.
        for corner in (self.i, self.j, self.k):
            rows = corner[over]
            magnitude = np.maximum(magnitude, np.max(abs(start[rows]), axis=1))
            magnitude = np.maximum(magnitude, fraction * np.max(abs(step[rows]), axis=1))
        error = 4 * np.finfo(float).eps * magnitude
        first = error / self.length[over, 0]
        reserve = first + (error + first * abs(self.projection[over, 0])) / self.height[over, 0]
        # When the estimate consumes the entire allowance, rely on the
        # stored-coordinate check rather than barring an exactly representable move.
        fraction = np.where(reserve < room, room - reserve, room) / increase
        if not np.all((fraction >= 0) & (fraction <= 1) & (old + fraction * increase <= limit)):
            raise ValueError('The stage has no reliable deformation fraction.')
        return fraction


@_material_arithmetic()
def material_gradient(rest, field, faces):
    """Map orthonormal material directions to the two corresponding 3D vectors."""
    return _MaterialFrame(rest, faces).gradient(field)


@_material_arithmetic()
def prefit(points, faces, source, target, *, limit, fixed=None):
    """Return a new starting mesh, never an accepted fit. Keep Z and pinned rows.

    Use a common expansion in X and Y, not independent scales that would
    flatten a round opening. Never take up existing ease on a narrower body.
    Limit the entire displacement field with one factor to avoid cracks.
    """
    if not 0 < limit < 1:
        raise ValueError('Use a fractional deformation limit between zero and one.')
    points = np.asarray(points, dtype=np.float64)
    frame = _MaterialFrame(points, faces)
    if not len(faces) or not np.isfinite(points).all():
        raise ValueError('Use finite garment vertices and at least one material triangle.')
    for profile_data in (source, target):
        if not (np.isfinite(profile_data.spans).all() and (profile_data.spans > 0).all()
                and np.isfinite(profile_data.centers).all()):
            raise ValueError('Use positive torso widths and finite profile values.')
    height = target.axis[2]
    if not (height > 0 and np.isfinite(target.axis).all() and np.isfinite(target.hip).all()):
        raise ValueError('Place the neck above the hip in world Z.')
    z = (points[:, 2] - target.hip[2]) / height
    axis = target.hip[:2] + z[:, None] * target.axis[:2]

    def profile(values):
        return np.column_stack([np.interp(z, Torso.levels, col) for col in values.T])

    radius = points[:, :2] - axis - height * profile(source.centers)
    shift = height * profile(target.centers - source.centers)
    growth = np.clip((target.spans / source.spans).max(axis=1) - 1, 0, limit)
    delta = np.zeros_like(points, dtype=float)
    delta[:, :2] = shift + radius * np.interp(z, Torso.levels, growth)[:, None]
    # Taper outside the supported sections and laterally beyond the trunk.
    # This envelope is not a substitute for masking sleeves or rigid trim.
    extent = height * np.interp(z, Torso.levels, source.spans[:, 0])
    weight = np.clip(np.minimum(1 + z / 0.3, (1 - z) / 0.2), 0, 1)
    weight *= np.clip((1 - abs(radius[:, 0]) / extent) / 0.4, 0, 1)
    if fixed is not None:
        weight[fixed] = 0
    delta *= weight[:, None]
    candidate = points + delta
    if not np.isfinite(candidate).all():
        raise ValueError('The torso profile produced invalid garment coordinates.')
    peak = frame.peak(candidate)
    over = peak > limit
    if over.any():
        delta *= frame.fractions(points, delta, over, 0., peak, limit).min()
        candidate = points + delta
        if (frame.peak(candidate) > limit).any():
            raise ValueError('The rounded prefit exceeds the deformation limit. Move the garment closer to the origin.')
    return candidate
