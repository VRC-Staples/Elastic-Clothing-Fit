"""Outward-only fit intent: repair the posed garment, not a shrinkwrapped proxy."""

import numpy as np

from . import candidate_path, geometry, saved_fit, wrap_shape
from .clearance import EdgeChangeExceeded, RepairRejected, RepairStalled, check_deformation, geometry_digest
from .contact_projection import layer_supports, motion_units, recover_linked, relieve_strain
from .constraints import Constraints
from .deformation import PreparedFit, body_to_clothing, require_mesh_range
from .fit_groups import group_indices
from .opening_flex import Openings


def _membership(cloth, settings):
    from .properties import _resolve_vg_name

    # Like ordinary Constrained, exclusive fitting pauses Preserve. Local Wrap
    # never follows a neighbor into a preserved or unselected row.
    exclusive = settings.fit_mode == 'EXCLUSIVE'
    preserve = '' if exclusive else _resolve_vg_name(settings.preserve_group)
    names = [preserve, settings.seam_group, settings.rigid_group, settings.clearance_group]
    if exclusive:
        names.extend(_resolve_vg_name(row.group_name) for row in settings.exclusive_groups)
    return exclusive, preserve, tuple((name, geometry_digest(group_indices(cloth, name)) if name else None) for name in names)


def prepare(context, cloth, body, settings):
    from .pipeline import FitPreparation, _efit_classify_vertices

    if settings.start_alignment != 'OFF':
        raise ValueError('Turn off Start Position. Local Wrap uses the garment where it is.')
    if settings.ring_group:
        raise ValueError('Clear the ring group or turn off Local Wrap to fit ring hardware.')
    body_to_clothing(cloth.matrix_world, body.matrix_world)
    originals = geometry.read_coordinates(cloth.data)
    require_mesh_range(originals)
    membership = _membership(cloth, settings)
    _, preserve, _ = membership
    fitted, held, _, _ = _efit_classify_vertices(cloth, settings, bool(preserve), preserve)
    if not fitted:
        raise ValueError('Local Wrap needs some movable fabric. Check Preserve and Groups to Fit.')
    if geometry.active_armatures(cloth):
        with geometry.wrap_proxy(context, cloth, originals) as (proxy, pose):
            faces = geometry.triangles(proxy.data)
    else:
        pose = None
        faces = geometry.triangles(cloth.data)
    # The prepared displacement is identically zero: only the constrained
    # repair moves fabric. No subdivision, shrinkwrap or nearest transfer.
    zero = np.broadcast_to(0., (len(fitted), 3))
    edges = saved_fit._edge_layout(cloth.data).reshape(-1, 2)
    prepared = PreparedFit(originals, zero, fitted, edges, zero, held if preserve else (), pose=pose)
    prep = FitPreparation(prepared, preserve, len(faces), 0, (), None, True)
    strategy = LocalWrap(context, cloth, body, prep, settings, membership, faces)
    return prep, strategy


class LocalWrap(Constraints):
    def __init__(self, context, cloth, body, preparation, settings, membership, faces):
        super().__init__(context, cloth, body, preparation, settings, guard_layers=True, follow=False)
        self.membership = membership
        self.source_faces = faces
        self.groups = wrap_shape.translation_groups(faces, self.linked)
        self.originals = preparation.prepared.originals
        self.start = self.rest if self.linked else geometry.world_coordinates(cloth, preparation.prepared.positions)
        self.expected = None

    def _require_source(self, context, cloth, settings):
        if (settings.fit_solver != 'CONSTRAINED' or not settings.local_wrap or settings.ring_group
                or settings.clothing_obj != cloth or settings.start_alignment != 'OFF'
                or _membership(cloth, settings) != self.membership):
            raise ValueError('Local Wrap settings or group membership changed. Restore them or cancel and fit again.')
        # A slider edit must not reuse an inverse pose or obstacle from a
        # different scene state, even on a same-size mesh.
        body = settings.body_obj
        if not body or body.as_pointer() != self.body_id or body.name not in context.view_layer.objects:
            raise ValueError('Restore the Local Wrap body or cancel and fit again.')
        graph = context.evaluated_depsgraph_get()
        vertices, indices = geometry.body_geometry(body.evaluated_get(graph))
        if not np.array_equal(vertices[indices] - self.surface.origin, self.surface.body):
            raise ValueError('The Local Wrap body moved. Restore the fitting pose or cancel.')
        points, faces = geometry.validate_pose(cloth, graph, self.expected)
        if not np.array_equal(points, self.expected) or not np.array_equal(faces, self.expected_faces):
            raise ValueError('The verified Local Wrap changed. Restore the fitting pose or cancel.')
        if self.pose is not None:
            with geometry._pose_mesh(context, cloth, 'Source') as staged:
                geometry._set_points(staged.data, self.originals)
                geometry.validate_pose(staged, context.evaluated_depsgraph_get(), self.start)
        elif not np.array_equal(geometry.world_coordinates(cloth, self.originals), self.start):
            raise ValueError('The garment transform changed. Restore it or cancel Local Wrap.')

    def refine(self, context, cloth, coordinates, settings):
        if self.expected is not None:
            self._require_source(context, cloth, settings)

        openings = supports = None
        limit = settings.repair_strain / 100
        flex = min(limit, settings.opening_flex / 100)

        def repair(start, faces):
            nonlocal openings, supports, target
            if not np.array_equal(faces, self.source_faces):
                raise ValueError('The starting tessellation changed. Cancel and fit again.')
            margins = self._margins(settings, faces)
            try:
                target = self.surface.repair(start, faces, margins, fixed=self.fixed, linked=self.groups, wide=True)
                return target
            except RepairStalled:
                pass
            # Restart at the source, not the last distorted iterate. Only a
            # stalled translation solve may introduce an extra degree of freedom.
            try:
                target, supports = recover_linked(self.surface, start, faces, margins, self.fixed, self.groups)
            except RepairStalled:
                if not flex or not self.groups:
                    raise
                openings = Openings(start, faces, self.fixed, self.linked, flex)
                if not openings.rims:
                    raise
                target, supports = recover_linked(self.surface, start, faces, margins, self.fixed, self.groups, openings=openings)
            return target

        def check_edges(start, actual, faces):
            check_deformation(start[source_faces], actual[source_faces], limit)
            if not np.array_equal(source_faces, faces):
                check_deformation(start[faces], actual[faces], limit)

        source_faces = self.source_faces
        target = None
        local, start, actual, faces = geometry.solve_in_pose(context, cloth, coordinates, repair, self.pose)
        if not np.array_equal(actual, start):
            field = retry = None
            try:
                check_edges(start, actual, faces)
            except EdgeChangeExceeded:
                # Retry only the failed length check. Re-evaluate from the
                # original posed coordinates, never from a distorted Preview.
                material = source_faces if np.array_equal(source_faces, faces) else np.vstack((source_faces, faces))
                owner, locked = motion_units(self.fixed, self.groups)
                field = relieve_strain(start, material, target - start, owner, locked, limit, supports=supports)
                if field is None:
                    raise
                # An independent stationary lining is an obstacle, not
                # another source of slack. Freeze whole translation units.
                moving = np.zeros(len(start), dtype=bool)
                moving[owner[np.any(field != 0, axis=1)]] = True
                locked |= ~moving[owner]
                retry = material, owner, locked

            before = geometry.FabricSurface(start - self.surface.origin, source_faces)
            for attempt in range(5):
                if field is not None:
                    local, start, actual, faces = geometry.solve_in_pose(
                        context, cloth, coordinates, lambda base, _: base + field, self.pose)
                    check_edges(start, actual, faces)
                self._check_motion(local, start, actual, faces, settings, openings)
                after = geometry.FabricSurface(actual - self.surface.origin, faces)
                overlaps = after.new_overlaps(before)
                if overlaps:
                    reason = 'Local Wrap would create a fabric overlap. Separate the layers or adjust placement.'
                    if retry is None or attempt == 4 or len(overlaps) > 8192:
                        raise RepairRejected(reason)
                    pairs = sorted({(min(i, j), max(i, j)) for i, j in overlaps})
                    topology = faces
                else:
                    path = candidate_path.screen(start, actual, source_faces, tolerance=1e-9,
                                                 seams=self.linked[:self.seam_count])
                    if not path['blocked'] and not path['uncertain']:
                        break
                    reason = 'Local Wrap cannot verify layer separation during the move. Check seams and layers.'
                    if retry is None or attempt == 4:
                        raise RepairRejected(reason)
                    pairs = path['blocked'] + path['uncertain']
                    topology = source_faces
                if len(pairs) > 4096:
                    raise RepairRejected(reason)
                material, owner, locked = retry

                # Keep all earlier walls. Use the same indexed corners at
                # both endpoints even if Blender changed a quad diagonal.
                walls = layer_supports(start, topology, np.asarray(pairs), field, locked, self.surface.pad)
                if walls is None or not len(walls[0]):
                    raise RepairRejected(reason)
                if supports is not None:
                    if len(supports[0]) + len(walls[0]) > 262144:
                        raise RepairRejected(reason)
                    walls = tuple(np.concatenate(part) for part in zip(supports, walls))
                supports = walls
                field = relieve_strain(start, material, field, owner, locked, limit, supports=supports)
                if field is None:
                    raise RepairRejected(reason)
        self.expected, self.expected_faces = actual, faces
        self.limit = settings.repair_strain
        self.opening_flex = settings.opening_flex
        return local

    def _check_motion(self, local, start, actual, faces, settings, openings):
        if self.surface.check(actual, faces, self._margins(settings, faces)):
            raise RepairRejected('The evaluated Local Wrap misses the gap. Check placement and scale.')
        if not np.array_equal(local[self.fixed], self.originals[self.fixed]):
            raise RepairRejected('The rig moved fixed fabric. Check the fitting pose.')
        motion = actual - start
        for group in self.groups:
            if openings is not None and group[0] in openings.rims:
                openings.check(actual, group[0])
            elif not np.allclose(motion[group], motion[group[0]], atol=1e-6, rtol=0):
                raise RepairRejected('The evaluated garment cannot hold a boundary, seam or rigid group together.')

    def validate(self, context, cloth):
        settings = context.scene.efit_props
        self._require_source(context, cloth, settings)
        if self.opening_flex != settings.opening_flex:
            raise ValueError('Restore Max Opening Change or cancel and fit again.')
        if self.limit != settings.repair_strain:
            raise ValueError('Restore Max Edge Change or cancel and fit again.')
        if self.surface.check(self.expected, self.expected_faces, self._margins(settings, self.expected_faces)):
            raise ValueError('The evaluated Local Wrap misses the requested gap. Refresh or cancel Preview.')
