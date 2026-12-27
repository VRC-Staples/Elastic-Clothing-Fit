"""Deterministic alternatives for one declared accessory. No pose measurements or Blender state."""

from math import fsum, isfinite
from struct import Struct


_FLOAT = Struct('f')


def _normalized(row):
    if not all(isfinite(w) and w >= 0 for w in row.values()):
        raise ValueError('Deform weights must be finite and nonnegative.')
    total = fsum(row.values())
    if not total:
        raise ValueError('Every support vertex needs deform weights.')
    return {key: w / total for key, w in sorted(row.items()) if w}


def proposals(support, hardware, locked=(), *, nearest=None):
    """Nearest maps only within an already declared patch, never between owners."""
    if not support or not hardware:
        raise ValueError('Choose a complete accessory and a weighted patch.')
    patch = [_normalized(row) for row in support]
    for row in hardware:
        if row:
            _normalized(row)
    names = sorted(set().union(*patch))
    mean = {name: fsum(row.get(name, 0.) for row in patch) / len(patch) for name in names}
    choices = {}

    def offer(method, values):
        rows = tuple(dict(row) for row in values)
        if any(old.get(k) != new.get(k) for old, new in zip(hardware, rows) for k in locked):
            return
        if rows != tuple(hardware) and rows not in choices.values():
            choices[method] = rows

    offer('MINIMAL', (row or mean for row in hardware))
    if nearest is not None:
        if len(nearest) != len(hardware) or any(not 0 <= i < len(patch) for i in nearest):
            raise ValueError('Invalid support correspondence.')
        offer('SUPPORT', (patch[i] for i in nearest))
    offer('RIGID', (mean for _ in hardware))
    for name in names:
        if all(row.get(name, 0.) > .5 for row in patch):
            offer('DOMINANT', ({name: 1.} for _ in hardware))
            break
    return choices


def edits(rows, original, candidate):
    """Bind identity and readback to Blender's stored float32, not an unrepresentable proposal."""
    changes = []
    for index, old, new in zip(rows, original, candidate, strict=True):
        if abs(fsum(new.values()) - 1.) > 1e-6:
            raise ValueError('This alternative leaves unnormalized accessory weights.')
        for name in sorted(old.keys() | new.keys()):
            before = old.get(name, 0.)
            value, = _FLOAT.unpack(_FLOAT.pack(new.get(name, 0.)))
            if before != value:
                changes.append((int(index), name, before, value))
    return tuple(changes)


def decision(original, trial, shift, tolerance):
    """An improvement at one time never cancels a regression at another."""
    reasons = []
    improved = False
    remains = False
    if shift > .001:
        reasons.append('The reference pose would move by more than 0.001 mm.')
    for old, new in zip(original, trial, strict=True):
        when = ('Held-out frame ' if new['held_out'] else 'Frame ') + f"{new['frame']:g}"
        if new['support_error_mm'] > tolerance:
            reasons.append(f'{when}: the support no longer moves as a unit.')
        if new['contact'] or new['near'] or new['interference']:
            reasons.append(f'{when}: body gap or layer separation not verified.')
        for key in ('tracking_error_mm', 'shape_error_mm', 'rigid_error_mm'):
            if new[key] > max(tolerance, old[key] + .001):
                reasons.append(f'{when}: {key} increased.')
            improved |= old[key] > tolerance and new[key] < old[key] - .001
            remains |= new[key] > tolerance
        if new['rotation_error_deg'] > old['rotation_error_deg'] + .001:
            reasons.append(f'{when}: relative rotation worsened.')
        if new['missing'] or new['support_missing']:
            reasons.append(f'{when}: missing or masked influences remain.')
    if not improved:
        reasons.append('No measured motion defect improved.')
    if reasons:
        return 'REJECTED', list(dict.fromkeys(reasons))
    if remains:
        return 'IMPROVED', ['Motion improved but exceeds the review tolerance.']
    return 'RESOLVED', []
