"""Intersect the evaluated skin at a declared nonplanar station, never by proximity."""

import numpy as np


def cut(points, faces, rows, precision):
    """Return one closed contour in the marked ring's one-ring band, in input units.

    A cut node is a mesh edge, not an interpolated location. A segment leaving
    the band, branching, or meeting a vertex within storage noise is ambiguous.
    """
    ring = points[list(rows)]
    center = ring.mean(axis=0)
    _, singular, axes = np.linalg.svd(ring - center, full_matrices=False)
    if singular[1] - singular[2] <= precision * np.sqrt(len(rows)):
        raise ValueError('The target loop does not determine a stable section plane.')
    normal = axes[2]
    distance = (points - center) @ normal
    residual = float(abs(distance[list(rows)]).max())
    if residual <= precision:
        raise ValueError('Use Check Placement for a planar target loop.')
    selected = np.zeros(len(points), dtype=bool)
    selected[list(rows)] = True
    band = faces[selected[faces].any(axis=1)]
    d = distance[band]
    touching = (d.min(axis=1) <= precision) & (d.max(axis=1) >= -precision)
    if (abs(d[touching]) <= precision).any():
        raise ValueError('The section meets a mesh vertex. Choose another target loop.')
    edges = {}
    for a, b, c in band[touching].tolist():
        first, second = (tuple(sorted((i, j))) for i, j in ((a, b), (b, c), (c, a)) if (distance[i] > 0) != (distance[j] > 0))
        edges.setdefault(first, []).append(second)
        edges.setdefault(second, []).append(first)
    if not edges or any(len(adj) != 2 or adj[0] == adj[1] for adj in edges.values()):
        raise ValueError('The section branches or leaves the marked band. Choose a different loop.')
    if not set(rows).issubset(i for edge in edges for i in edge):
        raise ValueError('The cut does not follow the entire marked loop.')
    start = min(edges)
    order = [start]
    node, end = edges.pop(start)
    while node in edges:
        order.append(node)
        left, right = edges.pop(node)
        node = left if left in edges else right
    if edges or order[-1] != end:
        raise ValueError('More than one contour crosses this band. Choose an isolated section.')
    a, b = np.asarray(order).T
    fraction = distance[a] / (distance[a] - distance[b])
    return points[a] + fraction[:, None] * (points[b] - points[a]), residual
