"""An artist-declared transverse move; no limb detection or mesh writes here."""

from heapq import heapify, heappop, heappush
from numbers import Real

import numpy as np


def transverse(opening_center, target_center, target_axis):
    frame = np.asarray((opening_center, target_center, target_axis), dtype=float)
    if frame.shape != (3, 3) or not np.isfinite(frame).all():
        raise ValueError('Choose two finite centers and a section axis.')
    origin, target, axis = frame
    length = np.hypot.reduce(axis)
    if not 0 < length < np.inf:
        raise ValueError('The section has no reliable axis.')
    normal = axis / length
    delta = target - origin
    return delta - (delta @ normal) * normal


def propose(points, edges, rim, offset, reach):
    """Return sorted vertex IDs and gains. Only indexed paths carry movement."""
    points = np.asarray(points, dtype=float)
    edges = np.asarray(edges)
    seeds = np.asarray(tuple(rim))
    offset = np.asarray(offset, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all()
            or edges.ndim != 2 or edges.shape[1] != 2 or edges.dtype.kind not in 'iu'
            or seeds.ndim != 1 or not seeds.size or seeds.dtype.kind not in 'iu'
            or any(a.size and (a.min() < 0 or a.max() >= len(points)) for a in (edges, seeds))):
        raise ValueError('Use a finite garment with valid indexed edges and rim vertices.')
    if not isinstance(reach, Real) or isinstance(reach, bool):
        raise ValueError('Reach must be a number.')
    reach = float(reach)
    if not 0 < reach < np.inf or offset.shape != (3,) or not 0 < np.hypot.reduce(offset) <= reach:
        raise ValueError('Choose a positive reach at least as large as the move.')

    # Do not build Python neighbor sets for the whole outfit. Group directed
    # edges by source and visit only the part reached from the opening.
    pairs = np.concatenate((edges, edges[:, ::-1])).astype(np.intp, copy=False)
    first = np.bincount(pairs[:, 0], minlength=len(points)).cumsum()
    neighbors = pairs[np.argsort(pairs[:, 0], kind='stable'), 1]
    distance = np.full(len(points), float(reach))
    distance[seeds] = 0.
    queue = [(0., int(i)) for i in seeds]
    heapify(queue)
    while queue:
        d, i = heappop(queue)
        if d > distance[i]:
            continue
        for j in neighbors[first[i - 1] if i else 0:first[i]]:
            if distance[j] <= d:
                continue
            step = d + float(np.linalg.norm(points[j] - points[i]))
            if step < distance[j]:
                distance[j] = step
                heappush(queue, (step, int(j)))
    rows = np.flatnonzero(distance < reach)
    t = np.minimum(1., (reach - distance[rows]) / (.6 * reach))
    return rows, t * t * (3 - 2 * t)
