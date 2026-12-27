"""Order indexed placement landmark loops without reading or changing mesh geometry."""

from operator import index

import numpy as np


def ordered_loop(faces, rows, *, boundary, edges=None) -> tuple[int, ...]:
    """Return a garment boundary or induced target body cycle, starting at its lowest vertex ID.

    A garment selection can be one seed or every vertex on the boundary. Follow
    the incident face winding. A target body selection must contain every vertex
    in the cycle; follow the lower-ID neighbor first, regardless of winding.
    When supplied for the body, edges excludes triangulation diagonals.
    """
    faces = np.asarray(faces)
    if faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu':
        raise ValueError('Use an indexed triangle mesh to select an opening loop.')
    if not faces.size:
        raise ValueError('Select an opening loop on a mesh with faces.')
    if faces.min() < 0:
        raise ValueError('Triangle vertex IDs must be nonnegative.')
    selected = set()
    try:
        for row in rows:
            if isinstance(row, (bool, np.bool_)):
                raise ValueError('Select mesh vertices by integer vertex ID, not by a boolean mask.')
            selected.add(index(row))
    except TypeError as exc:
        raise ValueError('Select mesh vertices by integer vertex ID.') from exc
    if not selected:
        raise ValueError('Select garment boundary vertices or a complete target body loop.')
    if min(selected) < 0 or max(selected) > np.iinfo(faces.dtype).max:
        raise ValueError('Select valid mesh vertex IDs for the opening loop.')
    if boundary and len(selected) == 1:
        return _garment_loop(faces, selected, seed=True)
    if len(selected) < 3:
        hint = 'one seed or all vertices of a garment boundary' if boundary else 'all vertices of one target body edge loop'
        raise ValueError(f'Select {hint}.')
    if boundary:
        return _garment_loop(faces, selected, seed=False)
    return _body_loop(faces, selected, edges)


def _selected_corners(faces, selected):
    return np.isin(faces, np.fromiter(selected, dtype=faces.dtype, count=len(selected)))


def _garment_loop(faces, selected, *, seed):
    if seed:
        # The ring is unknown. Index corners once, then inspect only incident faces
        # as the walk reaches each vertex. Do not build a graph of all mesh edges.
        corners = faces.ravel()
        by_vertex = np.argsort(corners)

        def indexed_faces(row):
            row = corners.dtype.type(row)
            first = np.searchsorted(corners, row, sorter=by_vertex)
            last = np.searchsorted(corners, row, side='right', sorter=by_vertex)
            return by_vertex[first:last] // 3

        incident_faces = indexed_faces
    else:
        # Include faces with just one selected corner: a second face fan sharing a
        # boundary vertex is nonmanifold even if it shares no selected edges.
        incident = {row: [] for row in selected}
        for face_id in np.flatnonzero(_selected_corners(faces, selected).any(axis=1)):
            for row in map(int, faces[face_id]):
                if row in incident:
                    incident[row].append(face_id)

        incident_faces = incident.__getitem__

    start = row = min(selected)
    ordered = {}
    while row not in ordered:
        if not seed and row not in selected:
            raise ValueError('The garment selection is partial; select the whole boundary or one seed vertex.')
        ordered[row] = None
        row = _outgoing_boundary(faces, row, incident_faces(row))
    if row != start or (not seed and len(ordered) != len(selected)):
        raise ValueError('Select exactly one complete indexed garment boundary, not multiple loops or extra vertices.')
    result = tuple(ordered)
    if seed:
        first = result.index(min(result))
        if first:
            return result[first:] + result[:first]
    return result


def require_fabric_fans(faces, rows, size):
    """A reached vertex may have one open or closed fan, never a point join."""
    reached = np.zeros(size, dtype=bool)
    reached[rows] = True
    incident = {int(i): [] for i in rows}
    for face in np.flatnonzero(reached[faces].any(axis=1)):
        for i in faces[face].tolist():
            if i in incident:
                incident[i].append(face)
    for row, fan in incident.items():
        _outgoing_boundary(faces, row, fan, allow_interior=True)


def _outgoing_boundary(faces, row, incident, *, allow_interior=False):
    # Each triangle (row, a, b) adds a directed link a -> b. A manifold
    # boundary fan is exactly one path, from the outgoing edge to the incoming edge.
    forward = {}
    incoming = set()
    for face_id in incident:
        a, b, c = map(int, faces[face_id])
        if a == b or b == c or c == a:
            raise ValueError(f'Garment boundary vertex {row} touches a degenerate triangle; repair the mesh.')
        if row == a:
            tail, head = b, c
        elif row == b:
            tail, head = c, a
        else:
            tail, head = a, b
        if tail in forward or head in incoming:
            raise ValueError(f'Garment boundary vertex {row} has a nonmanifold or inconsistently oriented face fan; repair the mesh.')
        forward[tail] = head
        incoming.add(head)

    starts = forward.keys() - incoming
    if not starts:
        if not allow_interior or not forward:
            raise ValueError(f'Vertex {row} is not on an open garment boundary; select a boundary vertex.')
        start = next(iter(forward))
    elif len(starts) == 1:
        start, = starts
    else:
        raise ValueError(f'Garment boundary branches at vertex {row}; select an unbranched boundary or repair the mesh.')
    # Consume links so a small closed cycle cannot mask a second fan.
    end = start
    while end in forward:
        end = forward.pop(end)
    if forward:
        raise ValueError(f'Garment vertex {row} has disconnected face fans; repair the mesh.')
    return start


def _body_loop(faces, selected, edges):
    actual = None
    if edges is not None:
        edges = np.asarray(edges)
        if edges.ndim != 2 or edges.shape[1] != 2 or edges.dtype.kind not in 'iu':
            raise ValueError('Provide actual target body mesh edges as pairs of integer vertex IDs.')
        if max(selected) > np.iinfo(edges.dtype).max:
            raise ValueError('Select target body vertices that belong to actual mesh edges.')
        actual = set()
        for edge_id in np.flatnonzero(_selected_corners(edges, selected).all(axis=1)):
            a, b = map(int, edges[edge_id])
            actual.add((a, b) if a < b else (b, a))

    counts = {}
    neighbors = {row: [] for row in selected}
    u, v, w = _selected_corners(faces, selected).T
    for face_id in np.flatnonzero((u & v) | (v & w) | (w & u)):
        a, b, c = map(int, faces[face_id])
        if a == b or b == c or c == a:
            raise ValueError('The target body selection touches a degenerate triangle; repair the mesh or select another loop.')
        for left, right in ((a, b), (b, c), (c, a)):
            if left not in selected or right not in selected:
                continue
            edge = (left, right) if left < right else (right, left)
            if actual is not None and edge not in actual:
                continue
            count = counts.get(edge, 0)
            if count == 2:
                raise ValueError(f'Target body edge {edge} has more than two incident faces; select a manifold edge loop.')
            if not count:
                neighbors[left].append(right)
                neighbors[right].append(left)
            counts[edge] = count + 1

    for row, adjacent in neighbors.items():
        if len(adjacent) != 2:
            raise ValueError(f'Target body vertex {row} has {len(adjacent)} selected neighbors; select one complete edge loop without chords.')

    start = min(selected)
    order = [start]
    previous, row = start, min(neighbors[start])
    while row != start:
        order.append(row)
        a, b = neighbors[row]
        previous, row = row, b if a == previous else a
    if len(order) != len(selected):
        raise ValueError('Select exactly one connected target body edge loop, not multiple loops.')
    return tuple(order)
