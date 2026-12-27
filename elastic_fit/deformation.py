"""Prepared fit data and array calculations shared by initial fit and preview.

Original coordinates have shape (N, 3). Displacement and normal row i belongs
to fitted_indices[i], not mesh vertex i. Inputs stay unchanged during evaluation.
Body distances and proximity weights have shape (M,) in the same fitted-row order.
Mesh edges have shape (E, 2) and contain original vertex indices.
Callers resolve mesh groups and read and write mesh coordinates.
"""

import time
from contextlib import contextmanager
from functools import cached_property
from typing import NamedTuple

import numpy as np


_FOLLOW_BATCH_SIZE = 1024
_USE_CONFIGURED_BACKEND = object()


def body_to_clothing(cloth_world, body_world, *, bake=False):
    """Solve and check the affine map in the precision used by the caller."""
    cloth = np.asarray(cloth_world, dtype=np.float64)
    body = np.asarray(body_world, dtype=np.float64)
    storage = np.finfo(np.float32)
    orientation = 1
    for name, matrix in (("clothing", cloth), ("body", body)):
        if (matrix.shape != (4, 4) or not np.array_equal(matrix[3], (0, 0, 0, 1))
                or not np.all(np.abs(matrix) <= storage.max)):
            raise ValueError(f"The {name} transform must be a finite affine matrix.")
        # Test independence of the axes, not the volume in world units.
        # A small model or a nonuniform scale alone does not collapse a frame.
        axes = matrix[:3, :3]
        scales = np.max(np.abs(axes), axis=0)
        volume = 0 if (scales < storage.smallest_subnormal).any() else np.linalg.det(axes / scales)
        if abs(volume) <= storage.eps:
            raise ValueError(f"The {name} transform collapses a direction. Check its scale and axes before fitting.")
        orientation *= np.sign(volume)

    # Solve the translation difference separately from the common world origin.
    rhs = body[:3].copy()
    rhs[:, 3] -= cloth[:3, 3]
    try:
        solution = np.linalg.solve(cloth[:3, :3], rhs)
    except np.linalg.LinAlgError as exc:
        raise ValueError("The clothing transform cannot be inverted. Set its scale to nonzero values before fitting.") from exc
    if not np.all(np.abs(solution) <= storage.max):
        raise ValueError("The body transform exceeds the range of clothing coordinates. Check both object scales.")
    local = np.eye(4, dtype=np.float32 if bake else np.float64)
    local[:3] = solution
    # Check every basis vector and the shift independently. In particular, a
    # large translation must not hide a lost axis or an inaccurate small shift.
    residual = cloth[:3, :3] @ local[:3] - rhs
    tolerance = 8 * storage.eps * np.max(np.abs(rhs), axis=0)
    if not np.all(np.abs(residual) <= tolerance) or np.linalg.slogdet(local[:3, :3])[0] != orientation:
        raise ValueError("The body and clothing transforms cannot be aligned accurately. Check both object scales.")
    return local


def require_mesh_range(points):
    """Reject NaN and out-of-range coordinates before Blender narrows them."""
    limit = np.finfo(np.float32).max
    if points.size and not (-limit <= points.min() and points.max() <= limit):
        raise ValueError("Fit coordinates are outside the mesh range. Check the geometry and object scales.")


@contextmanager
def _fit_arithmetic():
    # An overflowing weighted sum can turn into NaN and silently fail the
    # movement mask. Reject it before the result reaches the mesh buffer.
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            yield
    except FloatingPointError as exc:
        raise ValueError("Fit arithmetic exceeded the mesh range. Check the coordinates and object scales.") from exc


def _require_distances(distances):
    if distances.size and not (distances.min() >= 0 and np.isfinite(distances.max())):
        raise ValueError("Fit distances must be finite and nonnegative.")


class _FollowNeighbors(NamedTuple):
    rows: np.ndarray
    weights: np.ndarray
    totals: np.ndarray
    rest: np.ndarray


class _MathutilsFollow:
    def __init__(self, fitted):
        from mathutils.kdtree import KDTree

        self.tree = KDTree(len(fitted))
        for start in range(0, len(fitted), _FOLLOW_BATCH_SIZE):
            points = fitted[start : start + _FOLLOW_BATCH_SIZE].tolist()
            for row, point in enumerate(points, start):
                self.tree.insert(point, row)
        self.tree.balance()

    def neighbors(self, rest, count):
        shape = (len(rest), count)
        rows = np.empty(shape, dtype=np.int32)
        distances = np.empty(shape, dtype=np.float64)
        find = self.tree.find_n
        for start in range(0, len(rest), _FOLLOW_BATCH_SIZE):
            stop = min(start + _FOLLOW_BATCH_SIZE, len(rest))
            batch_rows = []
            batch_distances = []
            for point in rest[start:stop].tolist():
                for _, row, distance in find(point, count):
                    batch_rows.append(row)
                    batch_distances.append(distance)
            if len(batch_rows) != (stop - start) * count:
                raise ValueError("Preserve-follow could not find the requested fitted vertices.")
            rows[start:stop].flat[:] = batch_rows
            distances[start:stop].flat[:] = batch_distances
        _require_distances(distances)
        weights = 1.0 / np.maximum(distances, 0.0001)
        totals = np.zeros((len(rows), 1), dtype=np.float64)
        for column in weights.T:
            totals[:, 0] += column
        return _FollowNeighbors(rows, weights, totals, rest)

    def apply(self, coordinates, targets, neighbors, fitted_disp, strength):
        rows, weights, totals, rest = neighbors
        dtype = np.result_type(fitted_disp[0, 0], 1.0)
        weighted = np.zeros((len(rows), 3), dtype=dtype)
        # Sum in native neighbor order to preserve the scalar backend's rounding.
        for indices, column in zip(rows.T, weights.T):
            weighted += fitted_disp[indices] * column.astype(dtype, copy=False)[:, None]
        valid = totals > 0.0
        weighted *= np.divide(1.0, totals, out=np.zeros_like(totals), where=valid).astype(dtype, copy=False)
        dx, dy, dz = np.abs(weighted).T
        mask = valid[:, 0] & (dx + dy + dz >= 1e-7)
        coordinates[targets[mask]] = rest[mask] + weighted[mask] * strength


class _BatchFollow:
    def __init__(self, fitted, factory):
        self.tree = factory(fitted.astype(np.float32))

    def neighbors(self, rest, count):
        rest = rest.astype(np.float32)
        distances, rows = self.tree.query(rest, k=count)
        _require_distances(distances)
        shape = (len(rest), count)
        weights = 1.0 / np.maximum(distances.reshape(shape), np.float32(1e-4))
        return _FollowNeighbors(rows.reshape(shape), weights, weights.sum(axis=1, keepdims=True), rest)

    def apply(self, coordinates, targets, neighbors, fitted_disp, strength):
        rows, weights, totals, rest = neighbors
        neighbor_disp = fitted_disp.astype(np.float32)[rows]
        weighted = (neighbor_disp * weights[:, :, None]).sum(axis=1) / totals
        mask = np.abs(weighted).sum(axis=1) >= 1e-7
        if mask.any():
            coordinates[targets[mask]] = rest[mask] + weighted[mask] * np.float32(strength)


class _PreserveFollow:
    def __init__(self, originals, fitted, targets):
        self.originals = originals
        self.fitted = fitted
        self.targets = np.asarray(targets, dtype=np.int64)
        self.factory = None
        self.adapter: _MathutilsFollow | _BatchFollow | None = None
        self.table: _FollowNeighbors | None = None

    def clear(self):
        self.factory = None
        self.adapter = None
        self.table = None

    def apply(self, coordinates, fitted_positions, strength, count, factory):
        if count < 1:
            raise ValueError("Preserve-follow needs at least one neighbor.")
        count = min(count, len(self.fitted))
        if self.adapter is None or self.factory is not factory:
            self.adapter = _MathutilsFollow(self.fitted) if factory is None else _BatchFollow(self.fitted, factory)
            self.factory = factory
            self.table = None
        if self.table is None or self.table.rows.shape[1] != count:
            self.table = self.adapter.neighbors(self.originals[self.targets], count)
        self.adapter.apply(coordinates, self.targets, self.table, fitted_positions - self.fitted, strength)


def compute_proximity_weights(distances, start, end, curve_key):
    """Return aligned falloff rows, with full weight at start and zero at end."""
    start, end = float(start), float(end)
    if not (0 <= start < np.inf and 0 <= end < np.inf):
        raise ValueError("Proximity thresholds must be finite and nonnegative.")
    distances = np.asarray(distances, dtype=np.float64)
    _require_distances(distances)
    if end <= start:
        return np.where(distances <= start, 1.0, 0.0)
    # Clip before division so distant samples cannot overflow a tiny ramp.
    t_arr = np.clip(distances, start, end)
    t_arr -= start
    t_arr /= end - start
    if curve_key == "LINEAR":
        w_arr = 1.0 - t_arr
    elif curve_key == "SHARP":
        w_arr = (1.0 - t_arr) ** 2
    elif curve_key == "ROOT":
        w_arr = np.sqrt(np.maximum(0.0, 1.0 - t_arr))
    else:
        s = 1.0 - t_arr
        w_arr = s * s * (3.0 - 2.0 * s)
    return w_arr


class _SmoothedRows(NamedTuple):
    controls: tuple
    movement: np.ndarray
    normals: np.ndarray | None
    result: np.ndarray

    def matches(self, controls, movement, normals):
        if self.controls != controls or self.movement.dtype != movement.dtype or not np.array_equal(self.movement, movement):
            return False
        if self.normals is None or normals is None:
            return self.normals is normals
        return self.normals.dtype == normals.dtype and np.array_equal(self.normals, normals)


class PreparedFit:
    """Own one fit's aligned inputs, topology and derived caches.

    Preserved indices are eligible follow targets. Other non-fitted vertices stay fixed.
    Property values are read without modifying them. The optional follow_backend
    supplies the current batch factory, or None for mathutils. Output buffers never alias the inputs.
    """

    def __init__(
        self,
        originals,
        displacements,
        fitted_indices,
        edges,
        body_normals,
        preserved_indices=(),
        original_offset=0.0,
        body_distances=None,
        offset_group_weights=None,
        post_wrap_distances=None,
        *,
        wrap=None,
        follow_backend=None,
        pose=None,
        alignment=None,
    ):
        self.originals = originals
        self.pose = pose
        self.positions = originals if pose is None else pose.positions
        self.alignment_y = None
        self.alignment_z = None
        self.expand_xy = 0.0
        self.expand_direction = None
        self.room_area = ""
        if alignment is not None:
            self.positions, self.alignment_y, self.alignment_z, self.expand_xy, self.expand_direction, self.room_area = alignment
        self.displacements = displacements
        self.body_normals = body_normals
        self.fitted_indices = tuple(fitted_indices)
        self.preserved_indices = tuple(preserved_indices)
        self.original_offset = original_offset
        self.body_distances = body_distances
        self.post_wrap_distances = post_wrap_distances
        self._wrap = wrap
        count = len(self.fitted_indices)
        if originals.ndim != 2 or originals.shape[1] != 3:
            raise ValueError("Original coordinates must have shape (N, 3)")
        if displacements.shape != (count, 3) or body_normals.shape != (count, 3):
            raise ValueError("Displacement and normal rows must match fitted vertices")
        for distances in (body_distances, post_wrap_distances):
            if distances is not None and np.shape(distances) != (count,):
                raise ValueError("Distance rows must match fitted vertices")
        for indices in (self.fitted_indices, self.preserved_indices):
            for vi in indices:
                if type(vi) is not int and not (isinstance(vi, np.integer) and vi.dtype.kind in "iu"):
                    raise ValueError("Fit indices must be integers")
                if not 0 <= vi < len(originals):
                    raise ValueError("Fit indices must refer to original vertices")
        self.fitted_set = set(self.fitted_indices)
        if (len(self.fitted_set) != count or len(set(self.preserved_indices)) != len(self.preserved_indices)
                or not self.fitted_set.isdisjoint(self.preserved_indices)):
            raise ValueError("Fitted and preserved vertices must be unique and separate")
        edges = np.asarray(edges)
        if edges.ndim != 2 or edges.shape[1] != 2 or edges.dtype.kind not in "iu":
            raise ValueError("Mesh edges must be integer vertex pairs")
        if edges.size and (edges.min() < 0 or edges.max() >= len(originals)):
            raise ValueError("Mesh edges must refer to original vertices")
        self.fitted_array = np.array(self.fitted_indices, dtype=np.int32)
        self.fitted_originals = self.positions[self.fitted_array]
        self.row_of_vertex = {vi: row for row, vi in enumerate(self.fitted_indices)}
        vertex_rows = np.full(len(originals), -1, dtype=np.int32)
        vertex_rows[self.fitted_array] = np.arange(count, dtype=np.int32)
        row_edges = vertex_rows[edges]
        row_edges = row_edges[(row_edges >= 0).all(axis=1) & (row_edges[:, 0] != row_edges[:, 1])]
        row_edges = np.sort(row_edges, axis=1)
        self.source_rows, self.destination_rows = row_edges[np.argsort(row_edges[:, 0], kind="stable")].T
        degree = np.zeros(count, dtype=np.float64)
        np.add.at(degree, self.source_rows, 1.0)
        np.add.at(degree, self.destination_rows, 1.0)
        self.degree = np.where(degree > 0.0, degree, 1.0)
        self.has_neighbors = degree > 0.0
        self._smoothed = None
        self._follow_backend = follow_backend
        self._preserve_follow = _PreserveFollow(self.positions, self.fitted_originals, self.preserved_indices) if count and self.preserved_indices else None
        self._global_falloff = None
        self.proximity_weights = None
        self.last_timings = {}
        self._offset_arrays = {}
        if offset_group_weights:
            self.set_offset_weights(offset_group_weights)

    def refresh_offset(self, context, offset):
        """Finish a new wrap before replacing the previous slider sample."""
        if self._wrap is None or offset == self.original_offset:
            return
        movement = self._wrap.displacements(context, offset)
        if movement.shape != (len(self.fitted_indices), 3):
            raise ValueError("Displacement rows must match fitted vertices")
        self.displacements = movement
        self._smoothed = None
        self.original_offset = offset
        self.post_wrap_distances = None
        self._global_falloff = None

    def proximity_for(self, falloff, rows=None):
        """Measure the current wrap only when a group or global falloff needs it."""
        if falloff.mode == "POST_SHRINKWRAP" and self.post_wrap_distances is None and self._wrap is not None:
            self.post_wrap_distances = self._wrap.distances(self.fitted_originals, self.displacements)
        distances = self.post_wrap_distances if falloff.mode == "POST_SHRINKWRAP" else self.body_distances
        if distances is None:
            raise ValueError(f"Prepared fit has no distances for {falloff.mode}")
        return compute_proximity_weights(distances if rows is None else distances[rows], falloff.start, falloff.end, falloff.curve)

    def _offset_data(self, rows, weights):
        return self.fitted_array[rows], self.body_normals[rows], weights

    def set_offset_weights(self, weights):
        """Prepare explicit vertex weights for evaluation without a clothing mesh."""
        self._offset_arrays = {}
        for name, group in weights.items():
            vertices = [vi for vi in group if vi in self.row_of_vertex]
            rows = np.array([self.row_of_vertex[vi] for vi in vertices], dtype=np.int32)
            self._offset_arrays[name] = self._offset_data(rows, np.array([group[vi] for vi in vertices], dtype=np.float64))

    def set_group_data(self, offsets, *, falloff, tuned, initial_fit):
        """Replace offset rows and evaluate either global or ordered per-group falloff."""
        self._offset_arrays.clear()
        for name, rows, weights in offsets:
            self._offset_arrays[name] = self._offset_data(rows, weights)
        if tuned is not None:
            # Untuned rows receive the full fit. Later groups win on overlaps.
            weights = np.ones(len(self.fitted_indices), dtype=np.float64)
            for rows, group_falloff in tuned:
                if len(rows):
                    weights[rows] = self.proximity_for(group_falloff, rows)
            self.proximity_weights = weights
        elif falloff is None:
            self.proximity_weights = None
        elif falloff != self._global_falloff:
            self.proximity_weights = self.proximity_for(falloff)
        self._global_falloff = None if initial_fit else falloff
        return self.proximity_weights

    @cached_property
    def _panel_lengths(self):
        # Don't add independent smoothing to opposite sides of an unmarked
        # split. Find connected components once per fit, ignoring loose rows.
        src, dst = self.source_rows, self.destination_rows
        parent = np.arange(len(self.fitted_indices), dtype=np.int32)
        while True:
            a, b = parent[src], parent[dst]
            if np.array_equal(a, b):
                break
            np.minimum.at(parent, np.maximum(a, b), np.minimum(a, b))
            parent = parent[parent]
        if np.any(a != a[0]):
            return None
        return np.linalg.norm(self.fitted_originals[src] - self.fitted_originals[dst], axis=1)

    def _smooth(self, displacements, p):
        if not p.disp_smooth_passes or not len(self.source_rows):
            return displacements
        low, high = p.disp_smooth_min, p.disp_smooth_max
        if not (0 <= low <= 1 and 0 <= high <= 1):
            raise ValueError("Smooth blends must be between zero and one.")
        if low == high == 0:
            return displacements
        sensitivity = p.disp_smooth_threshold if low != high else None
        if low != high and not 0 < sensitivity < np.inf:
            raise ValueError("Gradient Threshold must be finite and positive.")
        normals = self.body_normals if sensitivity is not None and self._panel_lengths is not None else None
        return self._smoothed_rows(displacements, (p.disp_smooth_passes, low, high, sensitivity), normals)

    def _smoothed_rows(self, displacements, controls, normals):
        # Edges and posed panel lengths belong to this Prepared fit. Movement
        # and normals can alias caller arrays, so comparing identities is unsafe.
        # Cache only the last pass result, before Fit Amount or group adjustments.
        if self._smoothed is not None and self._smoothed.matches(controls, displacements, normals):
            return self._smoothed.result
        self._smoothed = None
        result = self._smooth_passes(displacements, controls, normals)
        # Offset adjustment already produced a private array when nonzero.
        movement = displacements.copy() if displacements is self.displacements else displacements
        self._smoothed = _SmoothedRows(controls, movement, None if normals is None else normals.copy(), result)
        return result

    def _smooth_passes(self, displacements, controls, normals):
        passes, low, high, sensitivity = controls
        count = len(self.fitted_indices)
        source, destination = self.source_rows, self.destination_rows
        local_threshold = None
        if sensitivity is not None:
            gradient = np.empty(count, dtype=np.float64)
            if normals is not None:
                # At default sensitivity a jump over 20% of the edge length
                # triggers extra smoothing. Coincident endpoints have no
                # length scale, so use only the mesh-wide ramp there.
                local_threshold = self._panel_lengths * (0.1 * sensitivity)
                local_threshold[local_threshold == 0] = np.inf
        buf_a = displacements.copy()
        buf_b = np.empty_like(buf_a)
        for _pass in range(passes):
            buf_b.fill(0)
            np.add.at(buf_b, source, buf_a[destination])
            np.add.at(buf_b, destination, buf_a[source])
            buf_b /= self.degree[:, None]
            if low == high:
                blend = low
            else:
                norms = np.linalg.norm(buf_a[source] - buf_a[destination], axis=1)
                gradient.fill(0)
                np.maximum.at(gradient, source, norms)
                np.maximum.at(gradient, destination, norms)
                threshold = max(float(np.median(gradient)) * sensitivity, 0.0001)
                ramp = np.clip(gradient / threshold - 1, 0.0, 1.0)
                if local_threshold is not None:
                    local = np.clip(norms / local_threshold - 1, 0.0, 1.0)
                    gradient.fill(0)
                    np.maximum.at(gradient, source, local)
                    np.maximum.at(gradient, destination, local)
                    # Keep the mesh-wide blend where extra smoothing would
                    # pull the fold further into the body.
                    gradient[np.einsum('ij,ij->i', buf_b - buf_a, normals) < 0] = 0
                    np.maximum(ramp, gradient, out=ramp)
                blend = (low + (high - low) * ramp)[:, None]
            buf_b *= blend
            buf_b += buf_a * (1.0 - blend)
            buf_b[~self.has_neighbors] = buf_a[~self.has_neighbors]
            buf_a, buf_b = buf_b, buf_a
        return buf_a

    def set_follow(self, follow):
        """Select a per-fit Preserve-follow strategy before the first evaluation."""
        self._preserve_follow = follow

    def clear_follow_cache(self):
        """Discard derived Preserve-follow data so a benchmark can measure a cold evaluation."""
        if self._preserve_follow is not None:
            self._preserve_follow.clear()

    def _apply_follow(self, coordinates, fitted_positions, p, batch_tree):
        if self._preserve_follow is None or p.follow_strength == 0.0:
            return
        if not 0 < p.follow_strength < np.inf:
            raise ValueError("Follow Strength must be finite and nonnegative.")
        if batch_tree is _USE_CONFIGURED_BACKEND:
            batch_tree = self._follow_backend() if self._follow_backend is not None else None
        self._preserve_follow.apply(coordinates, fitted_positions, p.follow_strength, p.follow_neighbors, batch_tree)

    @_fit_arithmetic()
    def evaluate(self, p, proximity_weights=None, batch_tree=_USE_CONFIGURED_BACKEND, profile=False, initial_fit=False, *, posed=False):
        """Return mesh coordinates, or keep them in fitting space for posed repair."""
        if proximity_weights is not None and proximity_weights.shape != (len(self.fitted_indices),):
            raise ValueError("Proximity weights must match fitted vertices")
        timings = {} if profile else None
        start = time.perf_counter() if timings is not None else 0.0
        offset = p.offset
        offset_delta = offset - self.original_offset
        adjusted = self.displacements + self.body_normals * offset_delta if offset_delta != 0.0 else self.displacements
        if timings is not None:
            timings["adj"] = time.perf_counter() - start
            start = time.perf_counter()
        smoothed = self._smooth(adjusted, p)
        if timings is not None:
            timings["smooth"] = time.perf_counter() - start
            start = time.perf_counter()
        coordinates = self.positions.copy()
        if proximity_weights is not None:
            fitted_positions = self.fitted_originals + smoothed * (p.fit_amount * proximity_weights[:, None])
        else:
            fitted_positions = self.fitted_originals + smoothed * p.fit_amount
        if initial_fit:
            fitted_positions = fitted_positions.astype(np.float32).astype(np.float64)
        coordinates[self.fitted_array] = fitted_positions
        if timings is not None:
            timings["cobuf"] = time.perf_counter() - start
            start = time.perf_counter()
        if self._offset_arrays and offset != 0.0:
            groups = p.exclusive_groups if p.fit_mode == "EXCLUSIVE" else p.offset_groups
            for group in groups:
                name = group.group_name
                if not name or name not in self._offset_arrays:
                    continue
                multiplier = group.influence / 100.0 - 1.0
                if abs(multiplier) < 0.0001:
                    continue
                vertices, normals, weights = self._offset_arrays[name]
                deltas = normals * (offset * multiplier * weights[:, None])
                np.add.at(coordinates, vertices, deltas)
        if timings is not None:
            timings["offgrp"] = time.perf_counter() - start
            start = time.perf_counter()
        if initial_fit:
            coordinates[self.fitted_array] = coordinates[self.fitted_array].astype(np.float32)
        self._apply_follow(coordinates, fitted_positions, p, batch_tree)
        if timings is not None:
            timings["preserve"] = time.perf_counter() - start
            self.last_timings = timings
        if self.pose is not None and not posed:
            coordinates = self.pose.unpose(coordinates)
        require_mesh_range(coordinates)
        return coordinates
