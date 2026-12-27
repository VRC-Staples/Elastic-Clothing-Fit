"""Strict interior self-crossing witnesses in world metres."""

from itertools import islice

import numpy as np


_TOLERANCE = 1e-6
_BATCH_SIZE = 4096


def _pierces(source, target, normal):
    """For each pair, does any source edge pierce the target's strict interior?"""
    relative = source - target[:, :1]
    distance = np.einsum('bvi,bi->bv', relative, normal)
    next_distance = np.roll(distance, -1, axis=1)
    rows, corners = np.nonzero(((distance > _TOLERANCE) & (next_distance < -_TOLERANCE))
                               | ((distance < -_TOLERANCE) & (next_distance > _TOLERANCE)))
    hit = np.zeros(len(source), dtype=bool)
    if not len(rows):
        return hit

    start = relative[rows, corners]
    end = relative[rows, (corners + 1) % 3]
    d0, d1 = distance[rows, corners], next_distance[rows, corners]
    intersection = start + (d0 / (d0 - d1))[:, None] * (end - start)
    vertices = target[rows] - target[rows, :1]
    edges = np.roll(vertices, -1, axis=1) - vertices
    inward = np.cross(normal[rows, None, :], edges)
    # A unit face normal makes |inward| the edge length. Scale the margin
    # by that length so the comparison is a signed distance in metres.
    signed = np.einsum('bei,bei->be', intersection[:, None, :] - vertices, inward)
    inside = (signed > _TOLERANCE * np.linalg.norm(edges, axis=2)).all(axis=1)
    hit[rows[inside]] = True
    return hit


def pairs(points, faces, polygons, candidates):
    """Return sorted polygon ID pairs with a strict interior crossing witness.

    ``faces`` are ordered triangles indexing finite world-metre ``points``;
    ``polygons`` maps each triangle to its polygon ID. ``candidates`` is a
    self-overlap iterable containing both orders of each triangle pair.
    Triangles of the same polygon, sharing a vertex index, or with zero area
    cannot witness a crossing. Coincident coordinates do not weld indices.
    """
    points = np.asarray(points, dtype=np.float64)
    faces = np.asarray(faces)
    polygons = np.asarray(polygons)
    candidates = iter(candidates)
    result = set()
    while batch := list(islice(candidates, _BATCH_SIZE)):
        overlaps = np.asarray(batch, dtype=np.intp)
        overlaps = overlaps[overlaps[:, 0] < overlaps[:, 1]]
        polygon_ids = polygons[overlaps]
        different = polygon_ids[:, 0] != polygon_ids[:, 1]
        polygon_ids = polygon_ids[different]
        indices = faces[overlaps[different]]
        shared = (indices[:, 0, :, None] == indices[:, 1, None, :]).any(axis=(1, 2))
        polygon_ids = polygon_ids[~shared]
        triangles = points[indices[~shared]]
        normals = np.cross(triangles[:, :, 1] - triangles[:, :, 0], triangles[:, :, 2] - triangles[:, :, 0])
        lengths = np.linalg.norm(normals, axis=2)
        valid = (lengths > 0).all(axis=1)
        if not valid.any():
            continue
        triangles = triangles[valid]
        normals = normals[valid] / lengths[valid, :, None]
        a, b = triangles[:, 0], triangles[:, 1]
        crossed = _pierces(a, b, normals[:, 1]) | _pierces(b, a, normals[:, 0])
        for first, second in polygon_ids[valid][crossed].tolist():
            result.add((first, second) if first < second else (second, first))
    return result
