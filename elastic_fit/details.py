"""Keep each marked accessory rigid while its attachment follows the fitted fabric."""

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .clearance import triangles
from . import geometry
from .fit_groups import group_indices
from .fit_strategy import PosedFit
from .preview_smoothing import smooth_candidate


def _body_geometry(body, origin):
    vertices, faces = geometry.body_geometry(body)
    vertices -= origin
    return vertices, faces


def _place(rest, pivot, surface, gap, name):
    # For a contact at arm r, the linearized gain along n is
    # n·translation + (r × n)·rotation. Minimize squared translation plus
    # lever² times squared rotation: pivot long tails, lift near the knot.
    lever_sq = max(1e-16, np.max(np.sum(rest * rest, axis=1)) * 0.05**2)
    points = rest + pivot
    for step in range(17):
        worst = gap
        contact = None
        for point in points:
            nearest, normal, _, distance = surface.find_nearest(point)
            if nearest is None or not normal.length_squared:
                raise ValueError('Cannot locate the body surface. Check the body faces and normals.')
            if (Vector(point) - nearest).dot(normal) < 0:
                distance = -distance
            if distance < worst:
                worst = distance
                contact = point, normal
        if contact is None:
            return points
        if step == 16:
            break
        point, normal = contact
        axis = Vector(point - pivot).cross(normal)
        # Finish with translation only if alternate contacts keep rocking the piece.
        if step >= 10:
            axis.zero()
        scale = (gap - worst + 1e-5) / (lever_sq + axis.length_squared)
        shift = np.asarray(normal) * (scale * lever_sq)
        if axis.length_squared:
            rotation = Matrix.Rotation(min(0.25, scale * axis.length), 3, axis)
            points = (points - pivot) @ np.asarray(rotation).T + pivot
        pivot += shift
        points += shift
    raise ValueError(f'Cannot clear the body around {name!r}. Reduce Detail Gap or realign the accessory.')


class RigidDetails(PosedFit):
    """Classic post-smoothing step. Cache rest-space bindings for this Preview only."""

    def __init__(self, context, cloth, body, preparation, settings):
        self.preserve_name = preparation.preserve_name
        prepared = preparation.prepared
        self.pose = prepared.pose
        original = geometry.world_coordinates(cloth, prepared.positions)
        self.origin = np.asarray(cloth.matrix_world.translation, dtype=np.float64).copy()
        original -= self.origin
        groups = {}
        available = np.zeros(len(original), dtype=bool)
        available[prepared.fitted_array] = True
        for row in settings.detail_groups:
            name = row.group_name
            if not name:
                raise ValueError('Choose a vertex group for each rigid detail or remove the empty row.')
            indices = group_indices(cloth, name)
            if not available[indices].all():
                raise ValueError(f'Use separate vertices for {name!r}, other rigid details and the Preserve Group.')
            available[indices] = False
            groups[name] = indices

        # Ignore loose points. Never attach one bow to another or to a moving tail.
        fabric = np.unique(triangles(cloth.data))
        fabric = fabric[available[fabric]]
        if not len(fabric):
            raise ValueError('Leave some fitted fabric outside the rigid details to anchor them.')
        tree = KDTree(len(fabric))
        for i in fabric:
            tree.insert(original[i], int(i))
        tree.balance()
        self.bindings = {}
        for name, indices in groups.items():
            nearest = (tree.find(point) for point in original[indices])
            _, anchor = min((distance, i) for _, i, distance in nearest)
            self.bindings[name] = indices, anchor, original[indices] - original[anchor]

        self.body_id = body.as_pointer()
        self.body = _body_geometry(body.evaluated_get(context.evaluated_depsgraph_get()), self.origin)
        vertices, faces = self.body
        self.surface = BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)

    def _place_details(self, points, settings):
        target = points.copy()
        for row in settings.detail_groups:
            indices, anchor, rest = self.bindings[row.group_name]
            pivot = points[anchor] - self.origin
            target[indices] = _place(rest, pivot, self.surface, row.detail_gap, row.group_name) + self.origin
        return target

    def refine(self, context, cloth, coordinates, settings):
        candidate = smooth_candidate(context, cloth, coordinates, self.preserve_name, settings)
        local, _, self.expected, _ = geometry.solve_in_pose(context, cloth, candidate, lambda points, faces: self._place_details(points, settings), self.pose)
        return local

    def validate(self, context, cloth):
        body = context.scene.efit_props.body_obj
        if body is None or body.as_pointer() != self.body_id or body.name not in context.view_layer.objects:
            raise ValueError('Restore the original body or cancel the fit.')
        graph = context.evaluated_depsgraph_get()
        current = _body_geometry(body.evaluated_get(graph), self.origin)
        if any(not np.array_equal(a, b) for a, b in zip(current, self.body)):
            raise ValueError('The body changed. Restore the fitting pose or cancel.')
        geometry.validate_pose(cloth, graph, self.expected)
