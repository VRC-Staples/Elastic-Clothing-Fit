"""Per-Preview constraints. Blender owns the source meshes, never the solver."""

import heapq

import numpy as np

from . import geometry
from .clearance import check_deformation
from .fit_groups import group_indices
from .fit_strategy import PosedFit
from .preview_smoothing import smooth_candidate


def _links(cloth, p, original):
    # Never weld by distance. Only join coincident pairs explicitly marked as a seam.
    pairs = {}
    marked = group_indices(cloth, p.seam_group)
    for vi in marked:
        pairs.setdefault(tuple(original[vi]), []).append(vi)
    if any(len(pair) != 2 for pair in pairs.values()):
        raise ValueError('Each seam vertex needs exactly one coincident partner in the seam group.')
    rigid = group_indices(cloth, p.rigid_group)
    if len(rigid) and not set(rigid).isdisjoint(marked):
        raise ValueError('Use separate vertices for seams and rigid attachments.')
    seams = [np.asarray(pair) for pair in pairs.values()]
    return seams, rigid


class _EdgeFollow:
    """Find the closest fitted rows along cloth edges, including explicit stitches."""

    def __init__(self, cloth, prepared, seams):
        self.graph = [[] for _ in prepared.positions]
        self.targets = np.asarray(prepared.preserved_indices)
        self.rows = prepared.row_of_vertex
        self.fitted = prepared.fitted_originals
        self.originals = prepared.positions
        world = geometry.world_coordinates(cloth, self.originals)
        for edge in cloth.data.edges:
            a, b = edge.vertices
            distance = float(np.linalg.norm(world[a] - world[b]))
            self.graph[a].append((b, distance))
            self.graph[b].append((a, distance))
        for a, b in seams:
            self.graph[a].append((b, 0.0))
            self.graph[b].append((a, 0.0))
        self.count = 0

    def clear(self):
        self.count = 0
        self.sources = self.weights = None

    def _neighbors(self, count):
        # Multi-source Dijkstra. Once k distinct sources reached a vertex,
        # a later path through it cannot beat them at any downstream vertex.
        found = [{} for _ in self.graph]
        # An interior fitted row can be the second-nearest across a boundary.
        queue = [(0.0, row, vi) for vi, row in self.rows.items()]
        pending = len(self.targets)
        heapq.heapify(queue)
        while queue:
            distance, row, vi = heapq.heappop(queue)
            if row in found[vi] or len(found[vi]) == count:
                continue
            found[vi][row] = distance
            if vi not in self.rows and len(found[vi]) == count:
                pending -= 1
                if not pending:
                    break
            for other, length in self.graph[vi]:
                if row not in found[other] and len(found[other]) < count:
                    heapq.heappush(queue, (distance + length, row, other))
        self.sources = np.zeros((len(self.targets), count), dtype=np.int32)
        self.weights = np.zeros_like(self.sources, dtype=np.float64)
        for i, vi in enumerate(self.targets):
            for j, (row, distance) in enumerate(found[vi].items()):
                self.sources[i, j] = row
                self.weights[i, j] = 1 / max(distance, 1e-7)
        totals = self.weights.sum(axis=1, keepdims=True)
        self.weights /= np.where(totals > 0, totals, 1)
        self.count = count

    def apply(self, coordinates, fitted_positions, strength, count, factory):
        count = min(count, len(self.rows))
        if self.count != count:
            self._neighbors(count)
        moves = fitted_positions - self.fitted
        coordinates[self.targets] = self.originals[self.targets] + strength * np.einsum('ij,ijk->ik', self.weights, moves[self.sources])


class Constraints(PosedFit):
    def __init__(self, context, cloth, body, preparation, settings):
        self.pose = preparation.prepared.pose
        self.body_id = body.as_pointer()
        self.surface = geometry.body_surface(body.evaluated_get(context.evaluated_depsgraph_get()))
        originals = preparation.prepared.originals
        self.preserve_name = preparation.preserve_name
        self.fixed = np.ones(len(originals), dtype=bool)
        self.fixed[preparation.prepared.fitted_array] = False
        seams, rigid = _links(cloth, settings, originals)
        self.linked = seams + ([rigid] if len(rigid) else [])
        if self.linked:
            self.rest = geometry.world_coordinates(cloth, preparation.prepared.positions)
            if any(not np.allclose(self.rest[a], self.rest[b], rtol=0, atol=1e-7) for a, b in seams):
                raise ValueError('The rig separates a seam pair. Match the weights or restore the fitting pose.')
        self.regional = group_indices(cloth, settings.clearance_group)
        if preparation.prepared.preserved_indices and preparation.prepared.fitted_indices:
            preparation.prepared.set_follow(_EdgeFollow(cloth, preparation.prepared, seams))

    def _margins(self, p, faces):
        if not len(self.regional):
            return p.minimum_clearance
        limits = np.full(len(self.fixed), p.minimum_clearance)
        limits[self.regional] = p.region_clearance
        return limits[faces].max(axis=1)

    def _repair(self, start, faces, settings):
        points = start.copy() if self.linked else start
        for link in self.linked:
            fixed = link[self.fixed[link]]
            source = fixed if len(fixed) else link
            moves = start[source] - self.rest[source]
            if len(fixed) > 1 and not np.allclose(moves, moves[:1], rtol=0, atol=1e-7):
                raise ValueError('Fixed vertices cannot satisfy the selected seam or rigid group.')
            movable = link[~self.fixed[link]]
            points[movable] = self.rest[movable] + moves.mean(axis=0)
        return self.surface.repair(points, faces, self._margins(settings, faces), fixed=self.fixed, linked=self.linked)

    def refine(self, context, cloth, coordinates, settings):
        candidate = smooth_candidate(context, cloth, coordinates, self.preserve_name, settings)
        candidate[self.fixed] = coordinates[self.fixed]
        local, start, actual, faces = geometry.solve_in_pose(context, cloth, candidate, lambda points, faces: self._repair(points, faces, settings), self.pose)
        if actual is not start:
            check_deformation(start[faces], actual[faces], settings.repair_strain / 100)
            if self.surface.check(actual, faces, self._margins(settings, faces)):
                raise ValueError('The evaluated garment misses the gap. Check the clothing pose and scale.')
        self.expected = actual
        return local

    def validate(self, context, cloth):
        p = context.scene.efit_props
        if p.body_obj is None or p.body_obj.as_pointer() != self.body_id:
            raise ValueError('The body changed. Cancel and fit again.')
        if p.body_obj.name not in context.view_layer.objects:
            raise ValueError('Restore the body to the active view layer or cancel the fit.')
        graph = context.evaluated_depsgraph_get()
        surface = geometry.body_surface(p.body_obj.evaluated_get(graph))
        points, faces = geometry.validate_pose(cloth, graph, self.expected)
        bad = surface.check(points, faces, self._margins(p, faces))
        if bad:
            raise ValueError(f'{bad} evaluated triangles may clip or miss the gap. Restore the fitting pose or cancel.')
