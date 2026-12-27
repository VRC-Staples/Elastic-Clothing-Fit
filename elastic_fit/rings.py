"""Bind separate pieces to the fabric in contact with them."""

from dataclasses import dataclass
import heapq

import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .fit_groups import group_indices


@dataclass
class Ring:
    rows: np.ndarray
    rest: np.ndarray
    weights: np.ndarray
    piece_count: int

    @property
    def locked(self):
        return self.rows[:len(self.rows) - len(self.weights)]

    def align(self, points):
        # Closest proper rigid transform to the wrap, in posed world units.
        # Include both ribbon ends so a single closest point cannot steer the ring.
        target = points[self.locked]
        center = target.mean(axis=0)
        u, _, vt = np.linalg.svd(self.rest[:len(target)].T @ (target - center))
        if np.linalg.det(u @ vt) < 0:
            u[:, -1] *= -1
        return self.rest @ (u @ vt) + center

    def attach(self, points, aligned):
        count = len(self.locked)
        points[self.locked] = aligned[:count]
        fringe = self.rows[count:]
        points[fringe] += self.weights * (aligned[count:] - points[fringe])


def _pieces(edges, selected):
    mask = selected[edges]
    if np.any(mask[:, 0] != mask[:, 1]):
        raise ValueError('Select whole, disconnected pieces for Keep Shape & Attachments. Leave the fabric out.')
    neighbors = {i: [] for i in np.flatnonzero(selected)}
    for i, j in edges[mask[:, 0]]:
        neighbors[i].append(j)
        neighbors[j].append(i)
    seen = set()
    for i in neighbors:
        if i in seen:
            continue
        piece = [i]
        seen.add(i)
        for j in piece:
            for k in neighbors[j]:
                if k not in seen:
                    seen.add(k)
                    piece.append(k)
        yield np.asarray(piece)


def _edges(mesh):
    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.edges.foreach_get('vertices', edges.ravel())
    return edges


# In units of each ring's outer radius, independent of scene scale.
_CONTACT = 0.2
_FADE = 2.0


def _contacts(cloth, name, original, faces, available, edges, nearby=None):
    """Reserve the metal in available. Only the fit needs neighbors for falloff."""
    metal = group_indices(cloth, name)
    if not available[metal].all():
        raise ValueError('Keep Shape & Attachments needs separate vertices from other protected areas.')
    selected = np.zeros(len(original), dtype=bool)
    selected[metal] = True
    available[metal] = False
    pieces = list(_pieces(edges, selected))
    fabric = np.unique(faces)
    fabric = fabric[available[fabric]]
    if not len(fabric):
        raise ValueError('Leave some fitted fabric outside Keep Shape & Attachments.')
    tree = KDTree(len(fabric))
    for i in fabric:
        tree.insert(original[i], int(i))
    tree.balance()
    labels = np.full(len(original), -1, dtype=np.int32)
    for j, piece in enumerate(pieces):
        labels[piece] = j
    polygons = [[] for _ in pieces]
    for face in faces[selected[faces[:, 0]]]:
        polygons[labels[face[0]]].append(face)

    claimed = set()
    reach = 1 + _CONTACT + (_FADE if nearby is not None else 0)
    for j, piece in enumerate(pieces):
        rest = original[piece]
        center = rest.mean(axis=0)
        radius = np.linalg.norm(rest - center, axis=1).max()
        if not radius:
            raise ValueError('Select whole pieces with faces, not loose vertices.')
        local = {i: j for j, i in enumerate(piece)}
        triangles = [[local[i] for i in face] for face in polygons[j]]
        if not triangles:
            raise ValueError('Each separate piece needs faces.')
        surface = BVHTree.FromPolygons((rest - center).tolist(), triangles, all_triangles=True)
        contacts = []
        for _, i, distance in tree.find_range(center, radius * reach):
            if nearby is not None:
                nearby[i] = True
            if distance > radius * (1 + _CONTACT):
                continue
            nearest, _, _, gap = surface.find_nearest(original[i] - center)
            if nearest is not None and gap <= radius * _CONTACT:
                if i in claimed:
                    raise ValueError('Two pieces share a fabric contact. Separate them before fitting.')
                contacts.append(i)
                claimed.add(i)
        if not contacts:
            raise ValueError('A piece has no nearby fabric. Align it with the fabric or choose a different adjustment.')
        yield piece, contacts, radius


def attachment_candidate(cloth, name, original, faces, *, excluded, automatic):
    """Check contacts at any scale. Limit suggestions to small pieces relative to the garment."""
    available = np.ones(len(original), dtype=bool)
    for other in excluded:
        if other:
            available[group_indices(cloth, other)] = False
    limit = np.ptp(original, axis=0).max() / 8 if automatic else None
    for _, _, radius in _contacts(cloth, name, original, faces, available, _edges(cloth.data)):
        if limit is not None and radius > limit:
            return False
    return True


def ring_contacts(cloth, name, original, faces):
    available = np.ones(len(original), dtype=bool)
    return [np.concatenate((piece, contacts)) for piece, contacts, _ in _contacts(cloth, name, original, faces, available, _edges(cloth.data))]


def bind_rings(cloth, name, original, faces, available):
    nearby = np.zeros(len(original), dtype=bool)
    edges = _edges(cloth.data)
    queue = []
    locks = []
    for j, (piece, contacts, radius) in enumerate(_contacts(cloth, name, original, faces, available, edges, nearby)):
        locks.append((np.concatenate((piece, contacts)), len(piece)))
        queue.extend((0., j, i, radius * _FADE) for i in contacts)
    heapq.heapify(queue)

    # Fade the correction along the ribbon, not across layers.
    # Each fabric vertex follows at most one ring, even on a short strap.
    graph = {}
    for a, b in edges[nearby[edges].all(axis=1)]:
        graph.setdefault(a, []).append(b)
        graph.setdefault(b, []).append(a)
    fringe = [[] for _ in locks]
    weights = [[] for _ in locks]
    visited = set()
    while queue:
        distance, j, i, reach = heapq.heappop(queue)
        if i in visited:
            continue
        visited.add(i)
        if distance > 0:
            fringe[j].append(i)
            weights[j].append(1 - distance / reach)
        for k in graph.get(i, ()):
            if k not in visited:
                step = distance + np.linalg.norm(original[k] - original[i])
                if step < reach:
                    heapq.heappush(queue, (step, j, k, reach))

    bindings = []
    for (locked, piece_count), outer, blend in zip(locks, fringe, weights):
        rows = np.concatenate((locked, np.asarray(outer, dtype=np.int32)))
        rest = original[rows] - original[locked].mean(axis=0)
        bindings.append(Ring(rows, rest, np.asarray(blend)[:, None], piece_count))
    return bindings
