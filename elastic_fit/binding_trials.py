"""Generate changes only within an explicit attachment and measure Blender's actual skinning."""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from mathutils.kdtree import KDTree

from . import attachment_diagnosis, attachment_sampling, binding_policy, geometry, saved_fit
from .clearance import geometry_digest


@dataclass
class Trial:
    report: dict
    changes: tuple
    positions: list
    digest: str


def _groups(cloth, indices, names):
    groups = {g.index: g.name for g in cloth.vertex_groups if g.name in names}
    return [{groups[g.group]: g.weight for g in cloth.data.vertices[i].groups if g.group in groups and g.weight > 0}
            for i in indices]


def _nearest(points, pair, support):
    tree = KDTree(len(pair.patch))
    for i, row in enumerate(pair.patch):
        tree.insert(points[row], i)
    tree.balance()
    nearest = []
    for row in pair.rows:
        (_, first, a), (_, second, b) = tree.find_n(points[row], 2)
        if np.isclose(a, b, rtol=1e-6, atol=1e-9) and support[first] != support[second]:
            return None
        nearest.append(first)
    return nearest


def alternatives(cloth, pairs, pair, baseline, gap, tolerance, live):
    if len(cloth.modifiers) != 1:
        raise ValueError('Use one enabled vertex-group Armature modifier.')
    mod = cloth.modifiers[0]
    if not any('binding' in row['causes'] and max(row['tracking_error_mm'], row['shape_error_mm'], row['rigid_error_mm']) > tolerance
               for row in baseline.report['samples'] if not row['held_out']):
        raise ValueError('No measured binding drift on this accessory. Check placement and construction separately.')
    if mod.vertex_group:
        if any(row.get(mod.vertex_group, 0.) != float(not mod.invert_vertex_group)
               for row in _groups(cloth, np.concatenate((pair.patch, pair.rows)), {mod.vertex_group})):
            raise ValueError('The modifier mask excludes or attenuates this attachment. Inspect the mask before rebinding.')
    names = {b.name for b in mod.object.data.bones if b.use_deform}
    roles = {name for item in pairs for name in (item.name, item.support)}
    if cloth.data.shape_keys:
        roles.update(k.vertex_group for k in cloth.data.shape_keys.key_blocks if k.vertex_group)
    if names & roles or mod.vertex_group in names or gap.group in names:
        raise ValueError('Use separate groups for attachment declarations, masks, gaps and deform weights.')
    locked = {g.name for g in cloth.vertex_groups if g.lock_weight}
    support = _groups(cloth, pair.patch, names)
    hardware = _groups(cloth, pair.rows, names)
    if any(not row for row in support):
        raise ValueError('The support patch itself lacks deform weights.')
    # Separate support owners that happen to move together in the current
    # action are not evidence for combining their bones.
    if not any(all(name in row for row in support) for name in support[0]):
        raise ValueError('Support rows have no shared deform influence. Choose a more specific patch.')
    if any(row['support_error_mm'] > tolerance for row in baseline.report['samples'] if not row['held_out']):
        raise ValueError('Support does not move as a unit. Choose a smaller, unambiguous patch.')
    nearest = _nearest(live[0], pair, support)
    choices = binding_policy.proposals(support, hardware, locked, nearest=nearest)
    seen = set()
    for method, candidate in choices.items():
        try:
            changes = binding_policy.edits(pair.rows, hardware, candidate)
        except ValueError:
            if method == 'MINIMAL':
                continue
            raise
        if changes and changes not in seen and not any(name in locked for _, name, _, _ in changes):
            seen.add(changes)
            yield method, changes
    if not seen:
        raise ValueError('No distinct normalized correction can respect locked groups and existing influences.')


def _write(copy, changes):
    for index, name, before, value in changes:
        group = copy.vertex_groups[name]
        if group.lock_weight:
            raise ValueError(f'{name} is locked. Compare bindings again.')
        if value:
            group.add([index], value, 'REPLACE')
        elif before:
            group.remove([index])
    copy.data.update()


def verify_weights(source, copy, changes):
    names = tuple(g.name for g in source.vertex_groups)
    if copy.data == source.data or tuple(g.name for g in copy.vertex_groups) != names:
        raise ValueError('A separate mesh with the same vertex groups is required.')
    edits = {}
    for index, name, before, value in changes:
        edits.setdefault(index, []).append((source.vertex_groups[name].index, before, value))
    for vertex, actual in zip(source.data.vertices, copy.data.vertices, strict=True):
        expected = {g.group: g.weight for g in vertex.groups}
        for group, before, value in edits.get(vertex.index, ()):
            if expected.get(group, 0.) != before:
                raise ValueError('The reviewed weights changed. Compare bindings again.')
            if value:
                expected[group] = value
            else:
                del expected[group]
        if expected != {g.group: g.weight for g in actual.groups}:
            raise ValueError('Corrected weight readback failed. No copy kept.')


def stage(context, source, stack, changes):
    copy = geometry.stage_mesh(context, source, stack, name=f'{source.name} Corrected Binding', collections=())
    saved_fit.discard_copy_markers(copy.data)
    _write(copy, changes)
    verify_weights(source, copy, changes)
    return copy


def schedule(report):
    frames = sorted({row['frame'] for row in report['samples'] if not row['reference']})
    if len(frames) < 2:
        raise ValueError('Check at least two different frames before comparing bindings.')
    base = report['reference_frame']
    holdouts = {(a + b) / 2 for a, b in zip(frames, frames[1:])} - {base}
    times = sorted(set(frames) | holdouts)
    if not holdouts or len(set(map(np.float32, [*times, base]))) != len(set([*times, base])):
        raise ValueError('Choose frames with at least one distinct intermediate pose time.')
    return [(base, True, False)] + [(t, False, t in holdouts) for t in times]


class Evaluation:
    def __init__(self, context, inputs, pair, motion):
        self.context = context
        self.objects, self.reference, self.gap, _ = inputs
        self.pair = pair
        self.times = schedule(motion)
        self.scale = context.scene.unit_settings.scale_length * 1000
        self.tolerance = motion['tolerance_mm']
        self.outside = np.ones(len(self.reference[0]), dtype=bool)
        self.outside[pair.rows] = False
        self.fixed = []

    def measure(self, cloth, method='ORIGINAL', changes=()):
        original = method == 'ORIGINAL'
        pair = self.pair
        rows, positions = [], []
        evidence = attachment_diagnosis.influences(cloth, [pair])
        digest = sha256()
        shift = 0.
        objects = (cloth, *self.objects[1:])
        with attachment_sampling.isolated(self.context, objects, self.reference if original else None) as sample:
            for i, (frame, initial, held_out) in enumerate(self.times):
                data = sample(frame)
                points, faces, body, body_faces = data
                fixed = geometry_digest(points[self.outside], faces, body, body_faces)
                if original:
                    self.fixed.append(fixed)
                elif fixed != self.fixed[i]:
                    raise ValueError('Body or unrelated fabric changed. No copy kept.')
                actual = points[pair.rows]
                if initial:
                    shift = float(np.linalg.norm(actual - self.reference[0][pair.rows], axis=1).max()) * self.scale
                digest.update(fixed.encode())
                digest.update(actual)
                (row, _, _), = attachment_diagnosis.sample(self.reference, data, [pair], evidence, self.gap,
                                                           self.scale, self.tolerance, frame, initial=initial)
                row['held_out'] = held_out
                rows.append(row)
                positions.append(actual if initial else actual.astype(np.float32))
        report = dict(method=method, eligible=False, outcome='ORIGINAL', candidate_id='', reasons=[], samples=rows,
                      reference_shift_mm=shift, changed_vertices=len({c[0] for c in changes}),
                      changed_groups=sorted({c[1] for c in changes}), changed_weights=len(changes), changes=changes)
        return Trial(report, changes, positions, digest.hexdigest())

    def compare(self, source, baseline, method, changes):
        with ExitStack() as rollback:
            copy = stage(self.context, source, rollback, changes)
            trial = self.measure(copy, method, changes)
        report = trial.report
        outcome, reasons = binding_policy.decision(baseline.report['samples'], report['samples'],
                                                   report['reference_shift_mm'], self.tolerance)
        report.update(outcome=outcome, eligible=outcome == 'RESOLVED', reasons=reasons)
        return trial
