"""Offline certificates for frozen contact planes on an unlinked, unpinned mesh."""

from itertools import chain
from math import gcd, isqrt


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _solve(planes, dimension):
    """Intersect integer half-spaces n·x + d >= 0 in homogeneous coordinates.

    If a new plane excludes the previous solution, any feasible extension
    has a segment back to that solution crossing the new boundary. Solve
    there, eliminating one coordinate. Return a point or conflict weights.
    """
    point = (0,) * dimension + (1,)
    for i, plane in enumerate(planes):
        if _dot(plane, point) >= 0:
            continue
        axis = next((k for k in range(dimension) if plane[k]), None)
        if axis is None:
            return None, {i: 1}
        pivot = abs(plane[axis])
        sign = 1 if plane[axis] > 0 else -1
        indices = [k for k in range(dimension + 1) if k != axis]
        reduced = [tuple(pivot * row[k] - sign * row[axis] * plane[k] for k in indices)
                   for row in planes[:i]]
        sub, weights = _solve(reduced, dimension - 1)
        if sub is None:
            conflict = {j: pivot * w for j, w in weights.items()}
            conflict[i] = -sign * sum(planes[j][axis] * w for j, w in weights.items())
            return None, conflict
        value = -sign * sum(plane[k] * x for k, x in zip(indices, sub))
        lifted = tuple(pivot * x for x in sub)
        point = lifted[:axis] + (value,) + lifted[axis:]
    return point, {}


def _certificate(planes):
    point, weights = _solve(planes, 3)
    if point is not None:
        if point[-1] <= 0 or any(_dot(row, point) < 0 for row in planes):
            raise ArithmeticError('Invalid contact witness.')
        return None
    # Check the certificate independently of the search. The weighted sum
    # must cancel all three coordinates and leave a strictly negative gap.
    divisor = gcd(*weights.values())
    terms = [(i, w // divisor) for i, w in weights.items()]
    residual = [sum(w * planes[i][k] for i, w in terms) for k in range(4)]
    if any(w < 0 for _, w in terms) or any(residual[:3]) or residual[3] >= 0:
        raise ArithmeticError('Invalid contact conflict.')
    return terms


def contact_conflict(rest, points, faces, rows, normals, offsets, tolerance, limit):
    """Return one verified contradiction or None (not a full fit decision).

    Rows refer to individual vertex translations from points. Use the exact
    stored binary values and allow the solver's plane tolerance. First test
    each vertex independently, then include necessary bounds from neighbors
    one material edge away. An empty intersection rules out only this frozen
    linearization, not the original body or a different placement.
    """
    if not len(rows):
        return None
    # In units of 1/q every input is an integer. Dot products use 1/q².
    values = chain(rest.flat, points.flat, normals.flat, offsets.flat, (tolerance, limit))
    q = max(float(v).as_integer_ratio()[1] for v in values)

    def scaled(value):
        num, den = float(value).as_integer_ratio()
        return num * (q // den)

    slack = scaled(tolerance)
    stretch = q + scaled(limit)
    groups = {}
    for i, (vertex, normal, offset) in enumerate(zip(rows, normals, offsets)):
        v = int(vertex)
        n = tuple(map(scaled, normal))
        d = (slack - scaled(offset)) * q - _dot(n, map(scaled, points[v]))
        groups.setdefault(v, {})[(*n, d)] = i

    def conflict(v, constraints, kind):
        planes = list(constraints)
        weights = _certificate(planes)
        if weights is None:
            return None
        return {'kind': kind, 'vertex': v, 'scale': q,
                'terms': [{'row': constraints[planes[i]], 'weight': w, 'plane': planes[i]} for i, w in weights]}

    for v, group in groups.items():
        result = conflict(v, group, 'planes')
        if result:
            return result

    neighbors = {}
    for i, j, k in faces.tolist():
        for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):
            if a in groups:
                neighbors.setdefault(b, set()).add(a)
                neighbors.setdefault(c, set()).add(a)
    positions = {v: tuple(map(scaled, rest[v])) for v in neighbors.keys() | groups.keys()}
    for v, adjacent in neighbors.items():
        if v not in groups and len(adjacent) < 2:
            continue
        bounds = groups.get(v, {}).copy()
        for u in adjacent:
            length_sq = sum((a - b) ** 2 for a, b in zip(positions[v], positions[u]))
            for plane, index in groups[u].items():
                n = plane[:3]
                # Round the permitted normal reach UP, including non-unit
                # normals. A marginally feasible edge must not be ruled out.
                square = _dot(n, n) * length_sq * stretch ** 2
                reach = (isqrt(square - 1) // q + 1) if square else 0
                bounds[(*n, plane[3] + reach)] = index
        result = conflict(v, bounds, 'edge reach')
        if result:
            return result
    return None
