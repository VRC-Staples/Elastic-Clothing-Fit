"""Recover boundary shape after a local lift, without inferring body landmarks."""

import numpy as np
from mathutils import Vector


def _cycles(mesh, counts):
    # Count polygon uses, not loose edges or triangulation diagonals. Never
    # close a gap by proximity, or choose a branch at a shared vertex.
    neighbors = {}
    for edge in np.flatnonzero(counts == 1):
        a, b = mesh.edges[int(edge)].vertices
        neighbors.setdefault(a, []).append(b)
        neighbors.setdefault(b, []).append(a)
    for start in tuple(neighbors):
        if start not in neighbors:
            continue
        order = []
        i = start
        while i in neighbors:
            adjacent = neighbors.pop(i)
            if len(adjacent) != 2:
                break
            a, b = adjacent
            order.append(i)
            i = b if len(order) > 1 and order[-2] == a else a
        if i == start and len(order) >= 3:
            yield np.asarray(order, dtype=np.int32)


def _shape(points):
    edges = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    if lengths.min() <= lengths.max() * 1e-7:
        return None
    unit = edges / lengths[:, None]
    previous = np.roll(unit, 1, axis=0)
    cosine = np.einsum('ij,ij->i', previous, unit)
    turn = np.arctan2(np.linalg.norm(np.cross(previous, unit), axis=1), cosine)
    return lengths, unit, turn


def _unit(vectors):
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(lengths > 0, lengths, 1)


def _direction(shape, perimeter, turns):
    lengths, unit, turn = shape
    previous = np.roll(unit, 1, axis=0)
    # Each edge contributes to the turns at both ends. Differentiate half
    # the squared angle error, skipping straight edges and exact reversals.
    sine = np.sin(turn)
    weight = np.divide(turn - turns, sine, out=np.zeros_like(turn), where=sine > 1e-7)[:, None]
    cosine = np.cos(turn)[:, None]
    gradient = ((cosine * unit - previous) * weight + np.roll((cosine * previous - unit) * weight, -1, axis=0)) / lengths[:, None]
    bend = gradient - np.roll(gradient, 1, axis=0)
    resize = np.sign(lengths.sum() - perimeter) * (unit - previous)
    # Combine directions rather than adding angles to distances in scene units.
    return _unit(_unit(bend) + _unit(resize))


def _distance(surface, point):
    nearest, normal, _, distance = surface.find_nearest(point)
    if (Vector(point) - nearest).dot(normal) < 0:
        distance = -distance
    return distance, normal


class _Outline:
    def __init__(self, rows, shape):
        self.rows = rows
        self.perimeter = shape[0].sum()
        self.turns = shape[2]

    def error(self, shape):
        lengths, _, turn = shape
        diff = turn - self.turns
        return np.array([abs(lengths.sum() - self.perimeter), diff @ diff, np.max(np.abs(diff))])

    def propose(self, points, budget, surface, gap):
        shape = _shape(points)
        if shape is None:
            return None
        step = _direction(shape, self.perimeter, self.turns) * budget[:, None]
        for i in np.flatnonzero(budget):
            distance, normal = _distance(surface, points[i])
            if distance < gap + budget[i]:
                step[i] -= min(0, normal.dot(Vector(step[i]))) * np.asarray(normal)
                if _distance(surface, points[i] + step[i])[0] < min(distance, gap):
                    step[i] = 0
        if not step.any():
            return None
        control = self.error(shape)
        for _ in range(5):
            trial = _shape(points + step)
            if trial is not None:
                error = self.error(trial)
                if np.all(error <= control) and np.any(error < control):
                    return step, control
            step *= 0.5
        return None


def bind_outlines(mesh, original, movable, *, lock_rims=False):
    uses = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get('edge_index', uses)
    counts = np.bincount(uses, minlength=len(mesh.edges))
    # Protect even incomplete or branching borders that have no simple cycle.
    interior = movable.copy()
    for edge in np.flatnonzero(counts != 2):
        interior[list(mesh.edges[int(edge)].vertices)] = False
    if lock_rims:
        return [], interior
    result = []
    for rows in _cycles(mesh, counts):
        if movable[rows].any():
            shape = _shape(original[rows])
            if shape is not None:
                result.append(_Outline(rows, shape))
    return result, interior


def outline_step(outlines, start, corrected, patch, movable, limit, surface, gap):
    """Propose one combined step in the centered body frame."""
    # Split each edge's remaining allowance between its endpoints. Never
    # move a vertex farther in this pass than the accepted lift moved it.
    a, b = patch.ravel(), patch[:, [1, 2, 0]].ravel()
    length = np.linalg.norm(start[a] - start[b], axis=1)
    slack = (limit * length - abs(np.linalg.norm(corrected[a] - corrected[b], axis=1) - length)) * 0.5
    budget = np.linalg.norm(corrected - start, axis=1)
    np.minimum.at(budget, a, slack)
    np.minimum.at(budget, b, slack)
    budget[~movable | (budget <= 0)] = 0
    checks = []
    motion = None
    for outline in outlines:
        rows = outline.rows
        if not budget[rows].any():
            continue
        proposal = outline.propose(corrected[rows], budget[rows], surface, gap)
        if proposal is not None:
            if motion is None:
                motion = np.zeros_like(start)
            motion[rows], control = proposal
            checks.append((outline, control))
    return motion, checks


def improved_outlines(checks, corrected, actual, surface, gap):
    """Recheck each rim and the moved points on Blender's actual posed mesh."""
    for outline, control in checks:
        rows = outline.rows
        shape = _shape(actual[rows])
        if shape is None:
            return False
        error = outline.error(shape)
        if not (np.all(error <= control) and np.any(error < control)):
            return False
        for i in rows[np.any(actual[rows] != corrected[rows], axis=1)]:
            if _distance(surface, actual[i])[0] < min(gap, _distance(surface, corrected[i])[0]):
                return False
    return True
