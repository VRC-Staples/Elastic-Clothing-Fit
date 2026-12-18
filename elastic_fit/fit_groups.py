"""Read clothing vertex groups without retaining Blender objects in a Prepared fit."""

from typing import NamedTuple

import numpy as np


class Falloff(NamedTuple):
    mode: str
    start: float
    end: float
    curve: str

    @classmethod
    def from_settings(cls, entry):
        return cls(entry.proximity_mode, entry.proximity_start, entry.proximity_end, entry.proximity_curve)


def group_indices(cloth, name):
    """Return all positive members, including preserved and frozen vertices."""
    if not name:
        return np.empty(0, dtype=np.int32)
    group = cloth.vertex_groups.get(name)
    if group is None:
        raise ValueError(f"Choose an existing group instead of {name!r}.")
    index = group.index
    indices = [v.index for v in cloth.data.vertices if any(g.group == index and g.weight > 0 for g in v.groups)]
    if not indices:
        raise ValueError(f"Assign vertices to {name!r} first.")
    return np.asarray(indices, dtype=np.int32)


def selected_groups(cloth, entries):
    """Resolve optional offset and falloff rows in control order, skipping missing groups."""
    for entry in entries:
        name = (entry.group_name or "").strip()
        group = cloth.vertex_groups.get(name) if name else None
        if group is not None:
            yield (name, group.index), entry


def fitted_membership(cloth, row_of_vertex, offsets, tuned):
    """Read positive fitted memberships once, retaining weights only for offset groups."""
    rows = {index: [] for index in offsets.values()}
    weights = {index: [] for index in rows}
    for index, _ in tuned or ():
        if index not in rows:
            rows[index] = []
    for vertex in cloth.data.vertices:
        row = row_of_vertex.get(vertex.index)
        if row is None:
            continue
        for member in vertex.groups:
            index = member.group
            if index in rows and (weight := member.weight) > 0.0:
                rows[index].append(row)
                if index in weights:
                    weights[index].append(weight)
    return {index: np.asarray(group, dtype=np.int32) for index, group in rows.items()}, weights


def prepare_groups(prepared, cloth, settings, *, initial_fit=False):
    """Resolve current group controls for both initial fitting and live adjustments."""
    offsets = None
    if settings.offset:
        entries = settings.exclusive_groups if settings.fit_mode == "EXCLUSIVE" else settings.offset_groups
        offsets = {name: index for (name, index), entry in selected_groups(cloth, entries) if entry.influence != 100}

    falloff = tuned = None
    if settings.use_proximity_falloff and prepared.body_distances is not None and len(prepared.body_distances):
        if settings.use_proximity_group_tuning and settings.proximity_groups:
            tuned = [(index, Falloff.from_settings(entry)) for (_, index), entry in selected_groups(cloth, settings.proximity_groups)]
        else:
            falloff = Falloff.from_settings(settings)

    if not offsets and not tuned:
        return prepared.set_group_data((), falloff=falloff, tuned=tuned, initial_fit=initial_fit)

    # Object Mode assignments can change without renaming groups or notifying Preview.
    if offsets is None:
        offsets = {}
    rows, weights = fitted_membership(cloth, prepared.row_of_vertex, offsets, tuned)
    return prepared.set_group_data(
        ((name, rows[index], np.asarray(weights[index], dtype=np.float64)) for name, index in offsets.items()),
        falloff=falloff,
        tuned=None if tuned is None else ((rows[index], value) for index, value in tuned),
        initial_fit=initial_fit,
    )
