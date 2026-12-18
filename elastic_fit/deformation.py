"""Prepared fit data and array calculations shared by initial fit and preview.

Original coordinates have shape (N, 3). Displacement and normal row i belongs
to fitted_indices[i], not mesh vertex i. Inputs stay unchanged during evaluation.
Body distances and proximity weights have shape (M,) in the same fitted-row order.
Mesh edges have shape (E, 2) and contain original vertex indices.
Callers resolve mesh groups and read and write mesh coordinates.
"""

import time
from typing import NamedTuple

import numpy as np


_FOLLOW_BATCH_SIZE = 1024
_USE_CONFIGURED_BACKEND = object()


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
            rows[start:stop].flat[:] = batch_rows
            distances[start:stop].flat[:] = batch_distances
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
    span = max(end - start, 0.0001)
    t_arr = np.clip((distances - start) / span, 0.0, 1.0)
    if curve_key == "LINEAR":
        w_arr = 1.0 - t_arr
    elif curve_key == "SHARP":
        w_arr = (1.0 - t_arr) ** 2
    elif curve_key == "ROOT":
        w_arr = np.sqrt(np.maximum(0.0, 1.0 - t_arr))
    else:
        s = 1.0 - t_arr
        w_arr = s * s * (3.0 - 2.0 * s)
    return np.where(distances <= start, 1.0, np.where(distances >= end, 0.0, w_arr))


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
        follow_backend=None,
        pose=None,
    ):
        self.originals = originals
        self.pose = pose
        self.positions = originals if pose is None else pose.positions
        self.displacements = displacements
        self.body_normals = body_normals
        self.fitted_indices = tuple(fitted_indices)
        self.preserved_indices = tuple(preserved_indices)
        self.original_offset = original_offset
        self.body_distances = body_distances
        self.post_wrap_distances = post_wrap_distances
        count = len(self.fitted_indices)
        if originals.ndim != 2 or originals.shape[1] != 3:
            raise ValueError("Original coordinates must have shape (N, 3)")
        if displacements.shape != (count, 3) or body_normals.shape != (count, 3):
            raise ValueError("Displacement and normal rows must match fitted vertices")
        self.fitted_set = set(self.fitted_indices)
        if len(self.fitted_set) != count or self.fitted_set.intersection(self.preserved_indices):
            raise ValueError("Fitted vertices must be unique and separate from preserved vertices")
        if any(vi < 0 or vi >= len(originals) for vi in (*self.fitted_indices, *self.preserved_indices)):
            raise ValueError("Fit indices must refer to original vertices")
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
        self._follow_backend = follow_backend
        self._preserve_follow = _PreserveFollow(self.positions, self.fitted_originals, self.preserved_indices) if count and self.preserved_indices else None
        self._global_falloff = None
        self.proximity_weights = None
        self.last_timings = {}
        self._offset_arrays = {}
        if offset_group_weights:
            self.set_offset_weights(offset_group_weights)

    def proximity_for(self, falloff, rows=None):
        """Evaluate falloff against the requested fit-time measurement."""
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

    def _smooth(self, displacements, p):
        count = len(self.fitted_indices)
        source, destination = self.source_rows, self.destination_rows
        has_edges = len(source) > 0
        buf_a = displacements.copy()
        buf_b = np.empty_like(buf_a)
        for _pass in range(p.disp_smooth_passes):
            gradient = np.zeros(count, dtype=np.float64)
            if has_edges:
                diffs = buf_a[source] - buf_a[destination]
                norms = np.sqrt((diffs**2).sum(axis=1))
                np.maximum.at(gradient, source, norms)
                np.maximum.at(gradient, destination, norms)
            median_grad = float(np.median(gradient))
            threshold = max(median_grad * p.disp_smooth_threshold, 0.0001)
            t = np.clip((gradient - threshold) / max(threshold, 0.0001), 0.0, 1.0)
            blend = np.where(gradient <= threshold, p.disp_smooth_min, p.disp_smooth_min + (p.disp_smooth_max - p.disp_smooth_min) * t)
            if has_edges:
                neighbor_sum = np.zeros_like(buf_a)
                np.add.at(neighbor_sum, source, buf_a[destination])
                np.add.at(neighbor_sum, destination, buf_a[source])
                avg = neighbor_sum / self.degree[:, None]
                blended = buf_a * (1.0 - blend[:, None]) + avg * blend[:, None]
                buf_b[:] = np.where(self.has_neighbors[:, None], blended, buf_a)
            else:
                buf_b[:] = buf_a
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
        if self._preserve_follow is None or p.follow_strength <= 0.0:
            return
        if batch_tree is _USE_CONFIGURED_BACKEND:
            batch_tree = self._follow_backend() if self._follow_backend is not None else None
        self._preserve_follow.apply(coordinates, fitted_positions, p.follow_strength, p.follow_neighbors, batch_tree)

    def evaluate(self, p, proximity_weights=None, batch_tree=_USE_CONFIGURED_BACKEND, profile=False, initial_fit=False, *, posed=False):
        """Return mesh coordinates, or keep them in fitting space for posed repair."""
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
                name = (group.group_name or "").strip()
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
        return coordinates
