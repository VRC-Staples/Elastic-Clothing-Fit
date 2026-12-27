"""Keep each marked accessory rigid while its attachment follows the fitted fabric."""

from typing import NamedTuple

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .clearance import RepairRejected, check_deformation, interior_steps, lift_hidden_tips, spread_local_lift, taper_lift, triangles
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

    def improves(self, baseline):
        score = self.screen.score
        return score != baseline and all(a <= b for a, b in zip(score, baseline))

    def blocked_vertices(self, before):
        """Do not trade a smaller total for a new penetration elsewhere."""
        screen = self.screen
        blocked = screen.lift.any(axis=1) & ~before.lift.any(axis=1)
        pairs = screen.new_overlaps(before)
        if pairs:
            blocked[screen.faces[list(pairs)]] = True
        # A vertex can pass completely through a fixed lining without an
        # overlap at either endpoint. Cast back to avoid hitting its own fan
        # at the start of every lift.
        moved = np.any(screen.points != before.points, axis=1)
        for i in np.flatnonzero(moved & ~blocked):
            end = screen.points[i]
            back = Vector(before.points[i] - end)
            _, _, hit, _ = before.tree.ray_cast(end, back, back.length)
            if hit is not None and not moved[before.faces[hit]].any():
                blocked[i] = True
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


class _Seat:
    """Keep the bridge ordered and its folded edges distinct during wrapping."""

    def __init__(self, original, faces, hold, origin, linear):
        rows = np.flatnonzero(hold > 0)
        patch = faces[(hold[faces] > 0).any(axis=1)]
        self.vertices = np.union1d(rows, patch)
        self.faces = np.searchsorted(self.vertices, patch)
        self.all_faces = faces
        self.start = original[self.vertices] + origin
        self.hold = hold[self.vertices, None]
        self.origin = origin
        self.to_local_normal = linear.transposed()
        self.height = np.ptp(original[:, 2])

    def apply(self, target, surface, settings):
        # Opposite thighs can pull the two edges past each other. Keep
        # the placed width. Taper differences in depth and height movement
        # along the cloth, not the coordinates of the fold itself.
        points = target[self.vertices]
        motion = points - self.start
        motion[:, 0] = 0
        limited = taper_lift(self.start, self.faces, motion, 0.075)
        points += (self.start + limited - points) * self.hold
        if len(self.faces) and settings.fit_amount and not settings.use_proximity_falloff and not settings.offset_groups:
            self._settle_back(points, surface, settings, target)
        target[self.vertices] = points

    def _settle_back(self, points, surface, settings, target):
        """Take up slack in depth only. Keep the width and rise of the placed strip."""
        local = points - self.origin
        shift = np.zeros_like(local)
        extra = np.zeros_like(local)
        cap = 0.02 * self.height * settings.fit_amount
        reserve = 0.003 * self.height
        for i in np.flatnonzero(self.hold):
            point = local[i]
            hit, normal, _, distance = surface.find_nearest(point)
            if normal.y <= 0 or hit.y >= point[1] or normal.dot(Vector(point) - hit) <= 0:
                continue
            # Full padding on both steep sides of a crease holds the panel
            # above it. Keep full padding on a flat back and at least a
            # quarter on a slope. Convert the local wrap gap along this normal.
            gap = settings.offset * (self.to_local_normal @ normal).length
            padding = gap * max(0.25, (1 - abs(normal.x)) ** 2)
            room = distance - max(padding, reserve)
            travel = min(cap, max(0, room / max(normal.y, 0.6)))
            shift[i, 1] = -travel * self.hold[i, 0]
            if abs(normal.x) > 0.6 and distance > reserve * 0.5:
                # A nearby side wall can hide a much larger gap behind the
                # panel. Follow depth, not the sideways nearest-point pull.
                _, back, _, depth = surface.ray_cast(point, (0, -1, 0), 3 * cap)
                if back is not None and back.y > 0:
                    step = min(cap, depth - max(gap, reserve))
                    if step > travel and surface.find_nearest(point - (0, step, 0))[3] >= reserve * 0.5:
                        extra[i, 1] = -(step - travel) * self.hold[i, 0]
        if not shift.any() and not extra.any():
            return
        full = target - self.origin
        full[self.vertices] = local
        before = geometry.FabricSurface(full, self.all_faces)
        # A folded hem can clear the body but cut through another layer.
        # On contact, try a more uniform translation from the same start.
        trials = [(shift, 0.1), (shift, 0.025)]
        if extra.any():
            trials.insert(0, (shift + extra, 0.1))
        for proposal, limit in trials:
            delta = taper_lift(local, self.faces, proposal, limit)
            moved = full.copy()
            moved[self.vertices] += delta
            trial = geometry.FabricSurface(moved, self.all_faces)
            hits = trial.tree.overlap(surface)
            if hits and set(hits).difference(before.tree.overlap(surface)):
                continue
            if not trial.new_overlaps(before):
                points += delta
                break


def _layer_motion(start, movement, normals, rows, radius):
    """Carry crossing layers together without averaging away their shape."""
    tree = KDTree(len(start))
    for i, point in enumerate(start):
        tree.insert(point, i)
    tree.balance()
    distance = np.full(len(start), radius)
    count = min(24, len(start))
    for i in rows:
        for _, j, d in tree.find_n(start[i], count):
            distance[j] = min(distance[j], d)
    # Favor the layer pushed out by the body. Work on bounded batches
    # rather than allocating a garment-sized table on every slider tick.
    outward = np.einsum('ij,ij->i', movement, normals)
    delta = np.zeros_like(start)
    affected = np.flatnonzero(distance < radius)
    for first in range(0, len(affected), 1024):
        patch = affected[first:first + 1024]
        neighbors = np.asarray([[(j, d) for _, j, d in tree.find_n(start[i], count)] for i in patch])
        indices = neighbors[:, :, 0].astype(np.intp)
        falloff = np.maximum(0, 1 - neighbors[:, :, 1] / radius)
        weights = np.exp(np.minimum(6 * (outward[indices] - outward[patch, None]) / radius, 8)) * falloff ** 2
        change = np.einsum('ij,ijk->ik', weights, movement[indices]) / weights.sum(axis=1, keepdims=True) - movement[patch]
        delta[patch] = change * (1 - (distance[patch, None] / radius) ** 2) ** 2
    return delta


class RigidDetails(PosedFit):
    """Classic post-smoothing step. Cache rest-space bindings for this Preview only."""

    def __init__(self, context, cloth, body, preparation, settings):
        self.preserve_name = preparation.preserve_name
        prepared = preparation.prepared
        self.pose = prepared.pose
        from .placement import SLEEVE_MODES, seat_width_mask, sleeve_masks

        self.sleeve_fit = prepared if settings.start_alignment in SLEEVE_MODES else None
        if self.sleeve_fit is not None:
            source = prepared.originals if self.pose is None else self.pose.positions
            self.cuffs, self.sleeves = sleeve_masks(geometry.world_coordinates(cloth, source))
            # In clothing space, like the wrap distance. Allow about 3 mm
            # of inward travel per metre of garment before resisting folds.
            self.take_up = 0.003 * np.linalg.norm(np.ptp(prepared.positions, axis=0))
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
        self.ring_name = settings.ring_group
        self.rings = bind_rings(cloth, self.ring_name, original, faces, available) if self.ring_name else []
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
        self.correction_scores = None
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
        vertices, body_faces = self.body
        self.surface = BVHTree.FromPolygons(vertices.tolist(), body_faces.tolist(), all_triangles=True)
        self.seat = None
        if settings.start_alignment == 'BODYSUIT':
            center = (vertices[:, 0].min() + vertices[:, 0].max()) / 2
            hold = seat_width_mask(original, center)
            hold[~available] = 0
            self.seat = _Seat(original, faces, hold, self.origin, cloth.matrix_world.to_3x3())

    def _place_details(self, points, settings):
        if self.seat is None and not self.bindings and not self.rings:
            return points
        target = points.copy()
        if self.seat is not None:
            self.seat.apply(target, self.surface, settings)
        for ring in self.rings:
            aligned = ring.align(target)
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
        if self.sleeve_fit is not None:
            fit = self.sleeve_fit
            back = fit.positions - candidate
            hold = np.maximum(self.cuffs, settings.sleeve_fullness * self.sleeves)
            if not settings.use_proximity_falloff:
                # Resist inward pulls on loose fabric. Fade to the sleeve
                # control at the shoulders, or defer to explicit falloff.
                rows = fit.fitted_array
                pull = np.einsum('ij,ij->i', back[rows], fit.body_normals)
                slack = np.maximum(0, np.minimum(pull, fit.body_distances - settings.offset))
                torso = 1 - self.sleeves[rows]
                hold[rows] += torso * (slack / (slack + self.take_up))
                if self.seat is not None and 0 < settings.fit_amount < 1 and not settings.offset_groups:
                    # Give embedded panels more of the outward wrap without
                    # amplifying smoothing or sliding fabric along the body.
                    normal = np.einsum('ij,ij->i', fit.displacements, fit.body_normals)
                    outward = np.maximum(0, np.minimum(-pull, settings.fit_amount * normal))
                    ramp = np.minimum(outward / (2 * self.take_up), 1)
                    lift = outward * (1 - settings.fit_amount) * ramp * torso
                    candidate[rows] += lift[:, None] * fit.body_normals
            candidate += back * hold[:, None]
        local, _, self.expected, faces = geometry.solve_in_pose(context, cloth, candidate, lambda points, faces: self._place_details(points, settings), self.pose)
        if self.movable is not None:
            with geometry.correction_trials(context, cloth, faces, self.pose) as evaluate_trial:
                local = self._correct(local, faces, settings, evaluate_trial)
        elif (self.seat is not None and settings.fit_amount and not self.bindings and not self.rings and not self.automatic
              and not self.sleeve_fit.preserved_indices and not settings.offset_groups and not settings.use_proximity_falloff):
            local = self._separate_layers(context, cloth, local, faces)
        return local

    def _separate_layers(self, context, cloth, local, faces):
        # Do not change an artist's placement to fix an existing intersection.
        # Correct only new crossings on a body-clear result.
        points = self.expected - self.origin
        current = geometry.FabricSurface(points, faces)
        if current.tree.overlap(self.surface):
            return local
        start = geometry.world_coordinates(cloth, self.sleeve_fit.positions) - self.origin
        placed = geometry.FabricSurface(start, faces)
        conflicts = current.new_overlaps(placed)
        if not conflicts:
            return local
        rows = np.unique(faces[list(conflicts)])
        normals = self.sleeve_fit.body_normals @ np.asarray(cloth.matrix_world.to_3x3().inverted())
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
        delta = _layer_motion(start, points - start, normals, rows, self.seat.height * 0.025)
        delta[self.seat.vertices] = 0
        delta[self.cuffs > 0] = 0
        patch = faces[delta[faces].any(axis=(1, 2))]
        if not len(patch):
            return local
        try:
            delta = taper_lift(points, patch, delta, 0.199)
            with geometry.correction_trials(context, cloth, faces, self.pose) as evaluate:
                trial, world, final_faces = evaluate(local, delta)
            moved = world - self.origin
            check_deformation(points[patch], moved[patch], 0.2)
            if not np.array_equal(faces, final_faces):
                changed = final_faces[delta[final_faces].any(axis=(1, 2))]
                check_deformation(points[changed], moved[changed], 0.2)
        except RepairRejected:
            return local
        if not np.allclose(world, self.expected + delta, atol=1e-6, rtol=0):
            return local
        candidate = geometry.FabricSurface(moved, final_faces)
        if candidate.tree.overlap(self.surface) or next(geometry._embedded(moved[delta.any(axis=1)], self.surface), None) is not None:
            return local
        if len(candidate.new_overlaps(placed)) >= len(conflicts):
            return local
        self.expected = world
        return trial

    def _correct(self, local, faces, settings, evaluate_trial):
        points = self.expected - self.origin
        rows = np.flatnonzero(self.movable)
        gap = settings.minimum_clearance
        measurements = geometry.CorrectionPatch(rows, gap)
        initial = geometry.ClippingScreen(points, faces, self.surface, patch=measurements)
        before = initial.score
        self.correction_scores = before, before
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

        if self.automatic:
            best = self._automatic_lift(initial, points, patch, delta, limit, evaluate)
            if best is None:
                self.correction_status = 'No safe lift. Try a manual adjustment.'
                return local
            if limit and best.screen.hits and best.screen.score[1]:
                best = self._lift_interior(best, evaluate, points, gap, limit, tips=False)
            return self._accept_correction(before, best)

        # Keep the first safe uniform step as the control. A local taper may
        # clear many crossings yet push a single fold deeper than that control.
        best = None
        tapered = None
        for step in range(7):
            if not delta.any():
                break
            candidate = evaluate(delta)
            if candidate is not None and candidate.improves(before):
                best = candidate
                break
            if step == 0 and candidate is None and limit:
                tapered = taper_lift(points, patch, delta, limit)
            delta *= 0.5
        control = before if best is None else best.screen.score
        motion = delta
        if tapered is not None and any(control) and tapered.any():
            candidate = evaluate(tapered)
            if candidate is not None and candidate.improves(control):
                best, motion = candidate, tapered
            elif best is not None:
                # On a steep boundary the conservative taper can move less
                # than the safe uniform step. Keep that step there and try
                # the extra lift elsewhere, checking the mixed edges again.
                keep = np.einsum('ij,ij->i', tapered, tapered) < np.einsum('ij,ij->i', delta, delta)
                if keep.any():
                    tapered[keep] = delta[keep]
                    candidate = evaluate(tapered)
                    if candidate is not None and candidate.improves(control):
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
            if candidate is not None and candidate.improves(before):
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
            return self._accept_correction(before, best)
        self.correction_status = 'No safe improvement. Try a wider group.'
        return local

    def _accept_correction(self, before, best):
        self.expected = best.world
        after = best.screen.score
        self.correction_scores = before, after
        if after[0] or after[1]:
            self.correction_status = 'Some clipping remains. Inspect both sides before applying.'
        else:
            self.correction_status = 'Reduced clipping. Inspect both sides.'
        return best.local

    @staticmethod
    def _automatic_lift(initial, points, patch, delta, limit, evaluate):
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
                if len(screen.crossed) > len(initial.crossed):
                    # A buried patch can break through the body along a fixed
                    # rim. Keep the full lift elsewhere. If nothing would
                    # move, back off uniformly instead of losing the lift.
                    added = screen.faces[list(screen.crossed - initial.crossed)]
                    remaining = delta.any(axis=1) & ~blocked
                    remaining[added] = False
                    if remaining.any():
                        blocked[added] = True
                if blocked.any():
                    delta[blocked] = 0
                    continue
                if trial.improves(initial.score):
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
        elif self.automatic:
            # Limit the extra work to remaining crossings and their incident
            # triangles. The measured lift is zero on protected vertices.
            delta = np.zeros_like(corrected)
            delta[corners] = previous.lift[corners]
            if not delta.any():
                return best
            depth = np.einsum('ij,ij->i', previous.lift, previous.lift)
        else:
            if not self.interior[corners].any():
                return best
            delta = previous.lift.copy()
            delta[~self.interior] = 0
            spread_local_lift(corrected, faces, self.body, previous.hits, self.interior, gap, delta)
        affected = delta.any(axis=1) if self.automatic else self.interior
        patch = faces[affected[faces].any(axis=1)]
        for motion in interior_steps(start, corrected, patch, delta, limit, preserve_peak=self.interior if tips else None):
            trial = evaluate(motion, best)
            if trial is None:
                motion *= 0.5
                continue
            # Keep the same diagonals for contact identity. A conflict freezes
            # its corners, not the entire selection or a nearby separate layer.
            screen = trial.screen
            blocked = trial.blocked_vertices(previous)
            if self.automatic:
                blocked |= np.einsum('ij,ij->i', screen.lift, screen.lift) > depth
            blocked[faces[np.any(screen.faces != faces, axis=1)]] = True
            blocked[faces[list(screen.crossed - previous.crossed)]] = True
            if blocked.any():
                motion[blocked] = 0
            elif (self.automatic or screen.score[0] < previous.score[0]) and trial.improves(previous.score):
                return trial
            else:
                motion *= 0.5
        return best

    def validate(self, context, cloth, *, start=None):
        body = context.scene.efit_props.body_obj
        if body is None or body.as_pointer() != self.body_id or body.name not in context.view_layer.objects:
            raise ValueError('Restore the original body or cancel the fit.')
        graph = context.evaluated_depsgraph_get()
        current = _body_geometry(body.evaluated_get(graph), self.origin)
        if any(not np.array_equal(a, b) for a, b in zip(current, self.body)):
            raise ValueError('The body changed. Restore the fitting pose or cancel.')
        geometry.validate_pose(cloth, graph, self.expected if start is None else start)
