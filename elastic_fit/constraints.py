"""Per-Preview constraints. Blender owns the source meshes, never the solver."""

import heapq
from dataclasses import dataclass

import numpy as np

from . import geometry
from .clearance import RepairRejected, RepairStalled, check_deformation, triangle_margins, triangles
from .diagnostics import diagnostic_areas
from .fit_groups import group_indices
from .fit_strategy import PosedFit
from .preview_smoothing import smooth_candidate
from .rings import bind_rings


def _links(cloth, p, original):
    # Never weld by distance. Only join coincident pairs explicitly marked as a seam.
    pairs = {}
    marked = group_indices(cloth, p.seam_group)
    for vi in marked:
        pairs.setdefault(tuple(original[vi]), []).append(vi)
    if any(len(pair) != 2 for pair in pairs.values()):
        raise ValueError('Keep Connected needs exactly one matching partner at each position.')
    rigid = group_indices(cloth, p.rigid_group)
    if len(rigid) and not set(rigid).isdisjoint(marked):
        raise ValueError('Use separate vertices for Keep Connected and Move Together.')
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


def pose_rows_match(cloth):
    return len(cloth.data.vertices) == len(cloth.original.data.vertices) and not any(
        m.show_viewport and m.type != 'ARMATURE' for m in cloth.modifiers
    )


@dataclass(frozen=True)
class DiagnosticGap:
    """One evaluation's requirements, never inferred from a Saved fit."""
    minimum: float
    group: str = ''
    members: np.ndarray | None = None
    regional: float | None = None
    warning: str = ''

    @classmethod
    def for_pose(cls, cloth, settings, minimum):
        # After Apply there is no Prepared fit. Resolve today's group on the
        # source garment only when evaluated rows still have source identities.
        name = settings.clearance_group if settings.fit_solver == 'CONSTRAINED' else ''
        if not name:
            return cls(minimum)
        source = cloth.original
        if not pose_rows_match(cloth):
            reason = 'Only Armature modifiers support regional vertex mapping.'
        else:
            try:
                members = group_indices(source, name)
            except ValueError as exc:
                reason = str(exc)
            else:
                return cls(minimum, name, members, settings.region_clearance)
        return cls(minimum, warning=f'Region {name!r} not checked (global-only). {reason}')

    def assess(self, surface, points, faces):
        return surface.assess(points, faces, self.minimum, region=self.members, region_clearance=self.regional)

    def areas(self, points, faces, findings, **signals):
        def additional(rows):
            if self.members is None:
                return (('global', self.minimum) for _ in rows)
            gaps = triangle_margins(len(points), rows, self.minimum, region=self.members, region_clearance=self.regional)
            counts = np.isin(rows, self.members).sum(axis=1)
            return ((('global', 'mixed', 'mixed', 'region')[count], float(gap)) for count, gap in zip(counts, gaps))

        return diagnostic_areas(points, faces, findings, group=self.group, warning=self.warning, extra_requirements=additional, **signals)


class Constraints(PosedFit):
    def __init__(self, context, cloth, body, preparation, settings, *, guard_layers=False, follow=True):
        self.guard_layers = guard_layers
        self.pose = preparation.prepared.pose
        self.body_id = body.as_pointer()
        self.surface = geometry.body_surface(body.evaluated_get(context.evaluated_depsgraph_get()))
        originals = preparation.prepared.originals
        self.preserve_name = preparation.preserve_name
        self.fixed = np.ones(len(originals), dtype=bool)
        self.fixed[preparation.prepared.fitted_array] = False
        seams, rigid = _links(cloth, settings, originals)
        self.linked = seams + ([rigid] if len(rigid) else [])
        self.seam_count = len(seams)
        self.seam_name, self.rigid_name = settings.seam_group, settings.rigid_group
        self.rings = []
        rings = settings.ring_group if settings.fit_mode == 'FULL' else ''
        self.ring_name = rings
        if self.linked or rings:
            self.rest = geometry.world_coordinates(cloth, preparation.prepared.positions)
            if any(not np.allclose(self.rest[a], self.rest[b], rtol=0, atol=1e-7) for a, b in seams):
                raise ValueError('The rig separates a seam pair. Match the weights or restore the fitting pose.')
        if rings:
            available = ~self.fixed
            for link in self.linked:
                available[link] = False
            self.rings = bind_rings(cloth, rings, self.rest, triangles(cloth.data), available)
        self.repair_links = self.linked + [ring.locked for ring in self.rings]
        self.clearance_group = settings.clearance_group
        self.regional = group_indices(cloth, self.clearance_group) if self.clearance_group else None
        if follow and preparation.prepared.preserved_indices and preparation.prepared.fitted_indices:
            preparation.prepared.set_follow(_EdgeFollow(cloth, preparation.prepared, seams))

    def _margins(self, p, faces):
        return triangle_margins(
            len(self.fixed), faces, p.minimum_clearance,
            region=self.regional, region_clearance=p.region_clearance if self.regional is not None else None,
        )

    def _align_links(self, start):
        points = start.copy() if self.linked else start
        for link in self.linked:
            fixed = link[self.fixed[link]]
            source = fixed if len(fixed) else link
            moves = start[source] - self.rest[source]
            if len(fixed) > 1 and not np.allclose(moves, moves[:1], rtol=0, atol=1e-7):
                raise ValueError('Fixed vertices prevent Keep Connected or Move Together. Check Groups to Fit.')
            movable = link[~self.fixed[link]]
            points[movable] = self.rest[movable] + moves.mean(axis=0)
        return points

    def refine(self, context, cloth, coordinates, settings):
        candidate = smooth_candidate(context, cloth, coordinates, self.preserve_name, settings)
        candidate[self.fixed] = coordinates[self.fixed]
        if self.rings:
            # Fit hardware as rigid pieces, not as flattened fabric that has to
            # be stretched back into shape during clearance repair. Tessellate
            # this fit before checking seam, rigid group and clearance changes.
            linear = cloth.matrix_world.to_3x3()
            world = geometry.world_coordinates(cloth, candidate)
            for ring in self.rings:
                aligned = ring.align(world)
                before = world[ring.rows]
                ring.attach(world, aligned)
                candidate[ring.rows] += geometry.local_correction(linear, before, world[ring.rows])

        recovery_faces = None

        def repair(start, faces):
            nonlocal recovery_faces
            if self.guard_layers:
                recovery_faces = faces
            points = self._align_links(start)
            margins = self._margins(settings, faces)
            try:
                return self.surface.repair(points, faces, margins, fixed=self.fixed, linked=self.repair_links)
            except RepairStalled:
                # Restart from the same aligned garment, not the distorted
                # last iterate. Keep the original path for successful fits.
                recovery_faces = faces
                return self.surface.repair(points, faces, margins, fixed=self.fixed, linked=self.repair_links, wide=True)

        local, start, actual, faces = geometry.solve_in_pose(context, cloth, candidate, repair, self.pose)
        if actual is not start:
            check_deformation(start[faces], actual[faces], settings.repair_strain / 100)
            if self.surface.check(actual, faces, self._margins(settings, faces)):
                raise RepairRejected('The evaluated garment misses the gap. Check the clothing pose and scale.')
            if recovery_faces is not None:
                before = geometry.FabricSurface(start - self.surface.origin, recovery_faces)
                after = geometry.FabricSurface(actual - self.surface.origin, faces)
                if after.new_overlaps(before):
                    raise RepairRejected('The correction crossed another part of the garment. Separate the layers or adjust the starting fit.')
        self.expected = actual
        return local

    def inspection_gap(self, cloth, settings):
        # Live sliders can change the distances, not the fitted rows. Do not
        # describe a different group as the one that produced this Preview.
        if settings.fit_solver != 'CONSTRAINED' or settings.clearance_group != self.clearance_group:
            raise ValueError('The solver or gap group changed. Restore the Preview settings or cancel and fit again.')
        if self.regional is None:
            return DiagnosticGap(settings.minimum_clearance)
        if not np.array_equal(group_indices(cloth, self.clearance_group), self.regional):
            raise ValueError('The gap group membership changed. Restore the weights or cancel and fit again.')
        return DiagnosticGap(settings.minimum_clearance, self.clearance_group, self.regional, settings.region_clearance)

    def evaluated(self, context, cloth):
        """Validate correspondence before inspection or the stricter Apply gate."""
        p = context.scene.efit_props
        if p.body_obj is None or p.body_obj.as_pointer() != self.body_id:
            raise ValueError('The body changed. Cancel and fit again.')
        if p.body_obj.name not in context.view_layer.objects:
            raise ValueError('Restore the body to the active view layer or cancel the fit.')
        graph = context.evaluated_depsgraph_get()
        surface = geometry.body_surface(p.body_obj.evaluated_get(graph))
        points, faces = geometry.validate_pose(cloth, graph, self.expected)
        return surface, points, faces

    def validate(self, context, cloth):
        surface, points, faces = self.evaluated(context, cloth)
        bad = surface.check(points, faces, self._margins(context.scene.efit_props, faces))
        if bad:
            raise ValueError(f'{bad} evaluated triangles may clip or miss the gap. Restore the fitting pose or cancel.')
