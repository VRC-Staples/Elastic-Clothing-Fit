"""Keep each marked accessory rigid while its attachment follows the fitted fabric."""

from typing import NamedTuple

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .clearance import check_deformation, interior_steps, lift_hidden_tips, spread_local_lift, taper_lift, triangles
from . import geometry
from .fit_groups import group_indices
from .fit_strategy import PosedFit
from .outlines import bind_outlines, improved_outlines, outline_step
from .preview_smoothing import smooth_candidate
from .rings import bind_rings


class _Correction(NamedTuple):
    local: np.ndarray
    world: np.ndarray
    screen: geometry.ClippingScreen

    def blocked_vertices(self, before):
        """Do not trade a smaller total for a new penetration elsewhere."""
        screen = self.screen
        blocked = screen.lift.any(axis=1) & ~before.lift.any(axis=1)
        pairs = screen.new_overlaps(before)
        if pairs:
            blocked[screen.faces[list(pairs)]] = True
        return blocked


def _body_geometry(body, origin):
    vertices, faces = geometry.body_geometry(body)
    vertices -= origin
    return vertices, faces


def _place(rest, pivot, surface, gap, name, *, locked_count=None):
    # For a contact at arm r, the linearized gain along n is
    # n·translation + (r × n)·rotation. Minimize squared translation plus
    # lever² times squared rotation: pivot long tails, lift near the knot.
    core = rest[:locked_count]
    lever_sq = max(1e-16, np.max(np.sum(core * core, axis=1)) * 0.05**2)
    points = rest + pivot
    for step in range(17):
        worst = gap
        contact = None
        for point in points[:locked_count]:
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
                raise ValueError('Choose a group for each Keep Shape row or remove the empty row.')
            indices = group_indices(cloth, name)
            if not available[indices].all():
                raise ValueError(f'Use separate vertices for {name!r}, other Keep Shape groups and Preserve Original Shape.')
            available[indices] = False
            groups[name] = indices

        # Ignore loose points. Never attach one bow to another or to a moving tail.
        faces = triangles(cloth.data)
        self.rings = bind_rings(cloth, settings.ring_group, original, faces, available) if settings.ring_group else []
        if groups:
            fabric = np.unique(faces)
            fabric = fabric[available[fabric]]
            if not len(fabric):
                raise ValueError('Leave some fitted fabric outside Keep Shape groups to anchor them.')
            tree = KDTree(len(fabric))
            for i in fabric:
                tree.insert(original[i], int(i))
            tree.balance()
        self.bindings = {}
        for name, indices in groups.items():
            nearest = (tree.find(point) for point in original[indices])
            _, anchor = min((distance, i) for _, i, distance in nearest)
            self.bindings[name] = indices, anchor, original[indices] - original[anchor]

        self.movable = None
        self.correction_status = None
        self.automatic = settings.auto_correct_clipping and not settings.correction_group
        if self.automatic or settings.correction_group:
            for ring in self.rings:
                available[ring.rows] = False
            for _, anchor, _ in self.bindings.values():
                available[anchor] = False
            if self.automatic:
                self.outlines, self.interior = bind_outlines(cloth.data, original, available, lock_rims=True)
                if self.interior.any():
                    self.movable = self.interior
                else:
                    self.correction_status = 'No interior fabric to lift. Select a group to adjust an opening.'
            else:
                selected = group_indices(cloth, settings.correction_group)
                self.movable = np.zeros(len(original), dtype=bool)
                self.movable[selected] = available[selected]
                if not self.movable.any():
                    raise ValueError('Reduce Clipping needs fitted fabric outside protected parts and their attachments.')
                self.outlines, self.interior = bind_outlines(cloth.data, original, self.movable)

        self.body_id = body.as_pointer()
        self.body = _body_geometry(body.evaluated_get(context.evaluated_depsgraph_get()), self.origin)
        vertices, faces = self.body
        self.surface = BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)

    def _place_details(self, points, settings):
        if not self.bindings and not self.rings:
            return points
        target = points.copy()
        for ring in self.rings:
            aligned = ring.align(points)
            pivot = aligned[:len(ring.locked)].mean(axis=0)
            placed = _place(aligned - pivot, pivot - self.origin, self.surface, min(settings.offset, 0.0005),
                            settings.ring_group, locked_count=len(ring.locked))
            ring.attach(target, placed + self.origin)
        for row in settings.detail_groups:
            indices, anchor, rest = self.bindings[row.group_name]
            pivot = target[anchor] - self.origin
            target[indices] = _place(rest, pivot, self.surface, row.detail_gap, row.group_name) + self.origin
        return target

    def refine(self, context, cloth, coordinates, settings):
        candidate = smooth_candidate(context, cloth, coordinates, self.preserve_name, settings)
        local, _, self.expected, faces = geometry.solve_in_pose(context, cloth, candidate, lambda points, faces: self._place_details(points, settings), self.pose)
        if self.movable is not None:
            with geometry.correction_trials(context, cloth, faces, self.pose) as evaluate_trial:
                local = self._correct(local, faces, settings, evaluate_trial)
        return local

    def _correct(self, local, faces, settings, evaluate_trial):
        points = self.expected - self.origin
        rows = np.flatnonzero(self.movable)
        gap = settings.minimum_clearance
        measurements = geometry.CorrectionPatch(rows, gap)
        initial = geometry.ClippingScreen(points, faces, self.surface, patch=measurements)
        before = initial.score
        if not before[1] and not any(self.movable[faces[i]].any() for i in initial.crossed):
            self.correction_status = 'No clipping detected on movable fabric.' if self.automatic else 'No clipping detected in this group.'
            return local

        limit = settings.repair_strain / 100
        delta = initial.lift.copy()
        spread_local_lift(points, faces, self.body, initial.hits, self.movable, gap, delta, peak_limit=limit if self.automatic else None)
        patch = faces[self.movable[faces].any(axis=1)]
        reference = self.expected[patch]

        def evaluate(motion, previous=None):
            base, expected = (local, self.expected) if previous is None else (previous.local, previous.world)
            trial, actual, final_faces = evaluate_trial(base, motion)
            if not np.allclose(actual, expected + motion, atol=1e-6, rtol=0):
                if previous is not None:
                    return None  # The accepted lift is still reproducible.
                raise ValueError('The rig could not reproduce the correction. Check the clothing pose and scale.')
            try:
                check_deformation(reference, actual[patch], limit)
                if not np.array_equal(faces, final_faces):
                    changed = final_faces[self.movable[final_faces].any(axis=1)]
                    check_deformation(self.expected[changed], actual[changed], limit)
            except ValueError:
                return None
            screen = geometry.ClippingScreen(actual - self.origin, final_faces, self.surface, patch=measurements)
            return _Correction(trial, actual, screen)

        def improves(candidate, baseline):
            if candidate is None:
                return False
            score = candidate.screen.score
            return score != baseline and all(a <= b for a, b in zip(score, baseline))

        if self.automatic:
            best = self._automatic_lift(initial, points, patch, delta, limit, evaluate, improves)
            if best is None:
                self.correction_status = 'No safe lift. Try a manual adjustment.'
                return local
            self.expected = best.world
            self.correction_status = 'Reduced clipping. Inspect both sides.'
            return best.local

        # Keep the first safe uniform step as the control. A local taper may
        # clear many crossings yet push a single fold deeper than that control.
        best = None
        tapered = None
        for step in range(7):
            if not delta.any():
                break
            candidate = evaluate(delta)
            if improves(candidate, before):
                best = candidate
                break
            if step == 0 and candidate is None and limit:
                tapered = taper_lift(points, patch, delta, limit)
            delta *= 0.5
        control = before if best is None else best.screen.score
        motion = delta
        if tapered is not None and any(control) and tapered.any():
            candidate = evaluate(tapered)
            if improves(candidate, control):
                best, motion = candidate, tapered
            elif best is not None:
                # On a steep boundary the conservative taper can move less
                # than the safe uniform step. Keep that step there and try
                # the extra lift elsewhere, checking the mixed edges again.
                keep = np.einsum('ij,ij->i', tapered, tapered) < np.einsum('ij,ij->i', delta, delta)
                if keep.any():
                    tapered[keep] = delta[keep]
                    candidate = evaluate(tapered)
                    if improves(candidate, control):
                        best, motion = candidate, tapered

        # Only screen the winning proposal. Retry from the smoothed mesh
        # so a rejected trial never becomes the new contact baseline.
        retries = 6
        while best is not None:
            blocked = best.blocked_vertices(initial)
            if not blocked.any():
                break
            best = None
            motion[blocked] = 0
            if not retries or not motion.any():
                break
            retries -= 1
            if limit:
                motion = taper_lift(points, patch, motion, limit)
            candidate = evaluate(motion)
            if improves(candidate, before):
                best = candidate

        if best is not None and self.outlines and limit:
            previous = best.screen
            motion, checks = outline_step(self.outlines, points, previous.points, patch, self.movable, limit, self.surface, gap)
            if motion is not None:
                candidate = evaluate(motion, best)
                if candidate is not None:
                    screen = candidate.screen
                    if (np.array_equal(previous.faces, screen.faces)
                            and all(a <= b for a, b in zip(screen.score, previous.score))
                            and screen.crossed <= previous.crossed
                            and improved_outlines(checks, previous.points, screen.points, self.surface, gap)
                            and not candidate.blocked_vertices(previous).any()):
                        best = candidate
        if limit:
            if best is not None and best.screen.hits:
                best = self._lift_interior(best, evaluate, points, gap, limit, tips=False)
            # A hidden peak can survive a smooth lift with no change in the
            # crossing count. Try it even when the first lift was rejected.
            current = best if best is not None else _Correction(local, self.expected, initial)
            if current.screen.hits:
                lifted = self._lift_interior(current, evaluate, points, gap, limit, tips=True)
                if lifted is not current:
                    best = lifted
        if best is not None:
            self.expected = best.world
            self.correction_status = 'Reduced clipping. Inspect both sides.'
            return best.local
        self.correction_status = 'No safe improvement. Try a wider group.'
        return local

    @staticmethod
    def _automatic_lift(initial, points, patch, delta, limit, evaluate, improves):
        # Clearing one corner of a fully embedded triangle can turn it into
        # a crossing. Never transfer contact to a previously clear triangle.
        magnitude = np.einsum('ij,ij->i', initial.lift, initial.lift)
        contact = magnitude[initial.faces].any(axis=1)
        contact[list(initial.crossed)] = True
        for _ in range(6):
            if not delta.any():
                break
            if limit:
                delta = taper_lift(points, patch, delta, limit)
            trial = evaluate(delta)
            if trial is not None:
                screen = trial.screen
                blocked = trial.blocked_vertices(initial)
                # A difficult fold must not force a smaller step everywhere.
                blocked |= np.einsum('ij,ij->i', screen.lift, screen.lift) > magnitude
                crossed = np.fromiter(screen.crossed, dtype=np.int32)
                # A changed diagonal invalidates the old triangle identity.
                changed = np.any(screen.faces[crossed] != initial.faces[crossed], axis=1)
                conflicts = crossed[changed | ~contact[crossed]]
                blocked[screen.faces[conflicts]] = True
                blocked[initial.faces[conflicts]] = True
                if blocked.any():
                    delta[blocked] = 0
                    continue
                if improves(trial, initial.score):
                    return trial
            delta *= 0.5
        return None

    def _lift_interior(self, best, evaluate, start, gap, limit, *, tips):
        """Try a connected lift without disturbing the accepted borders."""
        previous = best.screen
        faces, corrected = previous.faces, previous.points
        corners = faces[sorted(previous.crossed)]
        if tips:
            clear = corners[self.interior[corners].all(axis=1) & ~previous.lift[corners].any(axis=(1, 2))]
            if not len(clear):
                return best
            delta = np.zeros_like(corrected)
            lift_hidden_tips(corrected, clear, self.surface, gap, delta)
            if not delta.any():
                return best
        else:
            if not self.interior[corners].any():
                return best
            delta = previous.lift.copy()
            delta[~self.interior] = 0
            spread_local_lift(corrected, faces, self.body, previous.hits, self.interior, gap, delta)
        patch = faces[self.interior[faces].any(axis=1)]
        for motion in interior_steps(start, corrected, patch, delta, limit, preserve_peak=self.interior if tips else None):
            trial = evaluate(motion, best)
            if trial is None:
                motion *= 0.5
                continue
            # Keep the same diagonals for contact identity. A conflict freezes
            # its corners, not the entire selection or a nearby separate layer.
            screen = trial.screen
            blocked = trial.blocked_vertices(previous)
            blocked[faces[np.any(screen.faces != faces, axis=1)]] = True
            blocked[faces[list(screen.crossed - previous.crossed)]] = True
            if blocked.any():
                motion[blocked] = 0
            elif screen.score[0] < previous.score[0] and all(a <= b for a, b in zip(screen.score, previous.score)):
                return trial
            else:
                motion *= 0.5
        return best

    def validate(self, context, cloth):
        body = context.scene.efit_props.body_obj
        if body is None or body.as_pointer() != self.body_id or body.name not in context.view_layer.objects:
            raise ValueError('Restore the original body or cancel the fit.')
        graph = context.evaluated_depsgraph_get()
        current = _body_geometry(body.evaluated_get(graph), self.origin)
        if any(not np.array_equal(a, b) for a, b in zip(current, self.body)):
            raise ValueError('The body changed. Restore the fitting pose or cancel.')
        geometry.validate_pose(cloth, graph, self.expected)
