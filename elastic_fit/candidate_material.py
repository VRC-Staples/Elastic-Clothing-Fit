"""Measure one indexed candidate against fixed reference triangles, in world units."""

from dataclasses import dataclass

import numpy as np

from .diagnostics import _components


_ROUNDOFF = 64 * np.finfo(np.float64).eps


@dataclass(frozen=True, slots=True)
class MaterialMeasurement:
    min_stretch: float
    max_stretch: float
    min_area_ratio: float
    max_area_ratio: float
    max_shear: float
    max_edge_change: float
    collapsed: tuple[int, ...]
    reversed: tuple[int, ...]
    uncertain: tuple[int, ...]
    edge_change: tuple[float, ...]


def _coordinates(values):
    points = np.asarray(values)
    if points.ndim != 2 or points.shape[1] != 3 or points.dtype.kind not in 'fiu':
        raise ValueError('Material coordinates must have three real values per vertex.')
    points = points.astype(np.float64, copy=False)
    if not np.isfinite(points).all():
        raise ValueError('Material coordinates must be finite.')
    return points


def _norm(vectors):
    return np.hypot.reduce(vectors, axis=-1)


def _dot(a, b):
    return np.einsum('ij,ij->i', a, b)


@dataclass(slots=True)
class _Shape:
    edges: np.ndarray
    lengths: np.ndarray
    scale: np.ndarray
    normal: np.ndarray
    area: np.ndarray
    height: np.ndarray


def _shape(points, faces):
    edges = np.empty((3, len(faces), 3))
    for edge, (a, b) in zip(edges, ((0, 1), (0, 2), (1, 2))):
        np.subtract(points[faces[:, b]], points[faces[:, a]], out=edge)
    # Work in face units before taking cross products or squared lengths.
    scale = np.max(abs(edges), axis=(0, 2))
    edges /= np.where(scale > 0, scale, 1)[None, :, None]
    lengths = _norm(edges)
    normal = np.cross(edges[0], edges[1])
    area = _norm(normal)
    longest = lengths.max(axis=0)
    height = area / np.where(longest > 0, longest, 1)
    return _Shape(edges, lengths, scale, normal, area, height)


def _ratios(rest, candidate):
    # Resolve the ordered reference edges into tangent axes: edge 01, then
    # the perpendicular tangent in the direction of corner 2.
    projection = _dot(rest.edges[0], rest.edges[1]) / rest.lengths[0]
    altitude = rest.area / rest.lengths[0]
    u = candidate.edges[0] / rest.lengths[0, :, None]
    v = (candidate.edges[1] - projection[:, None] * u) / altitude[:, None]
    uu, vv, uv = _dot(u, u), _dot(v, v), _dot(u, v)
    largest = np.sqrt((uu + vv + np.hypot(uu - vv, 2 * uv)) * 0.5)
    # The product of the singular values is the area ratio. Recover the
    # smaller value without subtracting nearly equal Gram eigenvalues.
    smallest = np.divide(candidate.area / rest.area, largest, out=np.zeros_like(largest), where=largest > 0)
    scale = candidate.scale / rest.scale
    largest *= scale
    smallest *= scale
    shear = np.divide(abs(uv), np.sqrt(uu) * np.sqrt(vv), out=np.zeros_like(uv), where=(uu > 0) & (vv > 0))
    edge_change = np.max(abs(candidate.lengths / rest.lengths * scale - 1), axis=0)
    return smallest, largest, smallest * largest, np.minimum(shear, 1), edge_change


def _cloud(points, vertices):
    cloud = points[vertices] - points[vertices[0]]
    scale = np.max(abs(cloud))
    cloud /= scale
    cloud -= cloud.mean(axis=0)
    return cloud, scale


def _orientation(reference, points, faces, labels, rest, candidate, collapsed, tolerance):
    reversed_ = np.zeros(len(faces), dtype=bool)
    uncertain = ~collapsed & (candidate.height <= _ROUNDOFF)
    usable = ~(collapsed | uncertain)
    if not usable.any():
        return reversed_, uncertain

    order = np.argsort(labels, kind='stable')
    sorted_labels = labels[order]
    splits = np.flatnonzero(sorted_labels[1:] != sorted_labels[:-1]) + 1
    rest_height = rest.height * rest.scale
    candidate_height = candidate.height * candidate.scale
    for group in np.split(order, splits):
        rows = group[usable[group]]
        if not len(rows):
            continue
        vertices = np.unique(faces[group])
        a, a_scale = _cloud(reference, vertices)
        b, b_scale = _cloud(points, vertices)
        u, s, vh = np.linalg.svd((a.T @ b) / len(vertices))
        sign = -1 if np.linalg.det(u @ vh) < 0 else 1
        # Proper Kabsch rotation. Its weakest rotational support is the sum
        # of the last two signed singular values (zero for a tied reflection).
        gap = s[1] + sign * s[2]
        noise = _ROUNDOFF + 4 * (tolerance / a_scale + tolerance / b_scale)
        if gap <= noise:
            uncertain[rows] = True
            continue
        u[:, -1] *= sign
        rotation = u @ vh
        old_normal = rest.normal[rows] / rest.area[rows, None]
        new_normal = candidate.normal[rows] / candidate.area[rows, None]
        cosine = _dot(old_normal @ rotation, new_normal)
        margin = (noise / gap + 4 * (tolerance / rest_height[rows] + tolerance / candidate_height[rows])
                  + _ROUNDOFF / rest.height[rows] + _ROUNDOFF / candidate.height[rows])
        flipped = cosine < -margin
        reversed_[rows] = flipped
        uncertain[rows] = abs(cosine) <= margin
        if s[2] <= noise and not flipped.any():
            # With no third direction to anchor the frame, a coherent planar
            # normal flip can also be explained by a proper rigid rotation.
            uncertain[rows] |= _dot(old_normal, new_normal) < -margin
    return reversed_, uncertain


def measure(reference, points, faces, *, tolerance, components=None):
    """Return material ratios and sorted, zero-based rows of the supplied triangles.

    The indexed triangles and their winding are fixed. A triangle is collapsed
    when its shortest altitude is within the absolute world tolerance. Use
    that tolerance for both meshes; degenerate reference triangles are invalid.
    Shear is the absolute angle cosine of the mapped material axes; a missing
    axis contributes no shear sample (collapse is reported separately).

    Normals are compared after subtracting one best proper rigid motion per
    indexed edge-connected component. Pass ``components`` only with aligned
    labels for that same partition, e.g. from ``diagnostics._components``.
    Reversal is relative to this fitted frame, not a self-intersection test.
    A coherent component with opposed input normals and no resolved third
    direction, or a poorly supported normal comparison, is uncertain rather
    than reversed. No orientation is assigned to collapsed faces.
    """
    tolerance = np.asarray(tolerance)
    if tolerance.ndim or tolerance.dtype.kind not in 'fiu':
        raise ValueError('Material tolerance must be a finite nonnegative world distance.')
    tolerance = float(tolerance)
    if not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError('Material tolerance must be a finite nonnegative world distance.')
    try:
        with np.errstate(divide='raise', over='raise', invalid='raise', under='ignore'):
            reference = _coordinates(reference)
            points = _coordinates(points)
            if points.shape != reference.shape:
                raise ValueError('Candidate coordinates must match the reference vertices.')
            faces = np.asarray(faces)
            if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or faces.dtype.kind not in 'iu'
                    or faces.min() < 0 or faces.max() >= len(reference)):
                raise ValueError('Use at least one indexed triangle with valid vertex IDs.')
            faces = faces.astype(np.intp, copy=False)
            if components is not None:
                components = np.asarray(components)
                if components.shape != (len(faces),) or components.dtype.kind not in 'iu':
                    raise ValueError('Component labels must align with the material triangles.')

            rest = _shape(reference, faces)
            if np.any((rest.height <= _ROUNDOFF) | (rest.height * rest.scale <= tolerance)):
                raise ValueError('The material reference contains a degenerate triangle.')
            candidate = _shape(points, faces)
            collapsed = candidate.height * candidate.scale <= tolerance
            small, large, area, shear, edges = _ratios(rest, candidate)
            labels = _components(faces, len(reference)) if components is None else components
            reversed_, uncertain = _orientation(reference, points, faces, labels, rest, candidate, collapsed, tolerance)
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise ValueError('Material measurements are outside the numeric range.') from exc

    return MaterialMeasurement(
        float(small.min()), float(large.max()), float(area.min()), float(area.max()), float(shear.max()), float(edges.max()),
        tuple(np.flatnonzero(collapsed).tolist()), tuple(np.flatnonzero(reversed_).tolist()),
        tuple(np.flatnonzero(uncertain).tolist()), tuple(edges.tolist()),
    )
