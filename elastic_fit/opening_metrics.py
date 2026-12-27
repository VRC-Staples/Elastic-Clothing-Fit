"""One declared opening and one closed section. Ordered world-space polygons in mm.

The certificate concerns their straight edges projected onto the section plane,
not the volume between stations, the identity of a limb, or the rest of a fit.
"""

import math

import numpy as np


# Bound quadratic polygon work on the main thread. Never simplify away a notch.
MAX_ROWS = 1024


def _points(value):
    p = np.asarray(value, dtype=np.float64)
    if p.ndim != 2 or p.shape[1] != 3 or len(p) < 3 or not np.isfinite(p).all():
        raise ValueError('Choose at least three finite 3D points on each loop.')
    return p


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _normal(p):
    q = p - p.mean(axis=0)
    area = np.cross(q, np.roll(q, -1, axis=0)).sum(axis=0)
    length = np.linalg.norm(area)
    return area / length if length else area


def _span(p):
    # The narrowest supporting strip has an edge of the convex hull on one side.
    def chain(points):
        out = []
        for a in points:
            while len(out) >= 2 and _cross(out[-1] - out[-2], a - out[-1]) <= 0:
                out.pop()
            out.append(a)
        return out[:-1]

    ordered = p[np.lexsort((p[:, 1], p[:, 0]))]
    hull = np.array(chain(ordered) + chain(ordered[::-1]))
    edges = np.roll(hull, -1, axis=0) - hull
    lengths = np.linalg.norm(edges, axis=1)
    if not lengths.any():
        return 0., 0.
    normals = edges[:, ::-1] * [-1, 1] / lengths[:, None]
    width, diameter = math.inf, 0.
    for i in range(0, len(hull), 64):
        width = min(width, np.ptp(normals[i:i + 64] @ hull.T, axis=1).min())
        delta = hull[i:i + 64, None] - hull
        diameter = max(diameter, np.einsum('ijk,ijk->ij', delta, delta).max())
    return float(width), math.sqrt(diameter)


def _intersections(p, q, eps):
    """Separate proper crossings from unresolved near contacts, in bounded tiles."""
    same = p is q
    b = np.roll(q, -1, axis=0)
    e = b - q
    tol = eps * np.linalg.norm(e, axis=1)
    lo, hi = np.minimum(q, b) - eps, np.maximum(q, b) + eps
    close = False
    for start in range(0, len(p), 64):
        a = p[start:start + 64, None]
        c = p[(np.arange(start, start + len(a)) + 1) % len(p), None]
        possible = ((np.maximum(a, c) >= lo) & (np.minimum(a, c) <= hi)).all(axis=2)
        i, j = np.nonzero(possible)
        if same:
            keep = (j > start + i + 1) & (j - start - i < len(p) - 1)
            i, j = i[keep], j[keep]
        if not len(i):
            continue
        x, y = a[i, 0], c[i, 0]
        d = y - x
        t = eps * np.linalg.norm(d, axis=1)
        u, v = _cross(d, q[j] - x), _cross(d, b[j] - x)
        r, s = _cross(e[j], x - q[j]), _cross(e[j], y - q[j])
        if (((u * v < 0) & (np.minimum(abs(u), abs(v)) > t)) &
                ((r * s < 0) & (np.minimum(abs(r), abs(s)) > tol[j]))).any():
            return 'crossing'
        separate = ((np.minimum(u, v) > t) | (np.maximum(u, v) < -t) |
                    (np.minimum(r, s) > tol[j]) | (np.maximum(r, s) < -tol[j]))
        close |= not separate.all()
    return 'touching' if close else 'separate'


def _simple(p, eps):
    edge = np.roll(p, -1, axis=0) - p
    lengths = np.linalg.norm(edge, axis=1)
    prev = np.roll(edge, 1, axis=0)
    back = (np.einsum('ij,ij->i', edge, prev) < 0) & (abs(_cross(edge, prev)) <= eps * np.maximum(lengths, np.roll(lengths, 1)))
    return lengths.min() > eps and not back.any() and _intersections(p, p, eps) == 'separate'


def _inside(p, point):
    x, y = (p - point).T
    a, b = np.roll(x, -1), np.roll(y, -1)
    cut = (y > 0) != (b > 0)
    return bool(np.count_nonzero((x[cut] * b[cut] - a[cut] * y[cut]) / (b[cut] - y[cut]) > 0) % 2)


def _center(p):
    other = np.roll(p, -1, axis=0)
    weights = np.linalg.norm(other - p, axis=1)
    return np.average((p + other) * .5, weights=weights, axis=0) if weights.any() else p[0]


def _profile(p):
    width, diameter = _span(p)
    area = abs(_cross(p, np.roll(p, -1, axis=0)).sum()) / 2
    return dict(width_mm=width, diameter_mm=diameter, area_mm2=float(area))


def measure(rim, section, *, station_mm=0., minimum_mm=0., maximum_mm=0., tilt_deg=0., reference=None, prepared=None, precision_mm=0.):
    """Strict enclosure with optional artist limits. Zero disables an optional limit."""
    limits = (station_mm, minimum_mm, maximum_mm, tilt_deg, precision_mm)
    if not all(math.isfinite(x) and x >= 0 for x in limits) or tilt_deg > 90 or (maximum_mm and minimum_mm > maximum_mm):
        raise ValueError('Use nonnegative finite limits, minimum ≤ maximum and tilt ≤ 90°.')
    rim, section = _points(rim), _points(section)
    m: dict = dict(contains=None)
    issues = []

    def result(status, message):
        return dict(status=status, message=message, measurements=m, issues=issues)

    if max(len(section), len(rim)) > MAX_ROWS:
        return result('UNSUPPORTED', f'Choose loops of at most {MAX_ROWS} vertices. No edges were skipped.')
    origin = section[0]
    r, s = rim - origin, section - origin
    extent = max(float(abs(s).max()), float(abs(r).max()))
    eps = max(precision_mm, 64 * np.finfo(float).eps * max(float(abs(origin).max()), extent), extent * 1e-10)
    m['uncertainty_mm'] = eps
    center = _center(s)
    _, singular, axes = np.linalg.svd(s - center, full_matrices=False)
    plane, normal = axes[:2].T, axes[2]
    q = (s - center) @ plane
    if singular[1] <= eps or abs((s - center) @ normal).max() > eps or not _simple(q, eps):
        return result('UNRESOLVED', 'Choose a simple, nearly planar target section without duplicate or crossing edges.')
    delta = _center(r) - center
    p = (r - center) @ plane
    n = _normal(r)
    tilt = math.degrees(math.atan2(np.linalg.norm(np.cross(normal, n)), abs(normal @ n))) if n.any() else None
    m.update(_profile(p), axial_mm=abs(float(delta @ normal)), transverse_mm=float(np.linalg.norm(delta @ plane)),
             distance_mm=float(np.linalg.norm(delta)), tilt_deg=tilt, section=_profile(q),
             opening_center_mm=(delta + center + origin).tolist(), target_center_mm=(center + origin).tolist(),
             target_axis=normal.tolist(), opening_normal=n.tolist())
    reversed_rim = False
    for key, source in (('original', reference), ('prepared', prepared)):
        if source is None:
            continue
        source = _points(source)
        if source.shape != r.shape:
            raise ValueError('The reference must use the same ordered opening rows.')
        ref = source - origin
        u = (ref - _center(ref)) @ plane
        profile: dict = _profile(u)
        profile['width_change_mm'] = m['width_mm'] - profile['width_mm']
        profile['diameter_change_mm'] = m['diameter_mm'] - profile['diameter_mm']
        if _simple(u, eps):
            if key == 'original':
                reversed_rim = bool((_normal(ref) @ normal) * (n @ normal) < 0)
            # Indexed radial changes distinguish local flattening from translation.
            profile['max_radial_loss_mm'] = float((np.linalg.norm(u, axis=1) - np.linalg.norm(p - delta @ plane, axis=1)).max())
            profile['area_ratio'] = m['area_mm2'] / profile['area_mm2'] if profile['area_mm2'] else None
        m[key] = profile
    if m['width_mm'] <= eps:
        issues.append('collapsed')
        return result('SHAPE_FAILED', 'The projected opening collapsed. Inspect the starting position and reduce wrapping.')
    simple = _simple(p, eps) and tilt is not None
    if not simple or abs((r - _center(r)) @ n).max() > eps:
        # Even an ambiguous projection can prove impossibility: a containing
        # polygon must span at least the section's minimum supporting width.
        issues.append('nonplanar' if simple else 'fold_or_overlap')
        if not simple:
            m['area_mm2'] = None
            for key in ('original', 'prepared'):
                if key in m:
                    m[key].pop('area_ratio', None)
        if m['width_mm'] + 2 * eps < max(minimum_mm, m['section']['width_mm']):
            issues.append('too_narrow')
            if m['width_mm'] + 2 * eps < m['section']['width_mm']:
                m['contains'] = False
            return result('SHAPE_FAILED', 'Even the projected span is too narrow. Inspect folds and the starting position.')
        return result('UNRESOLVED', 'The rim is nonplanar or folds in projection. Inspect the opening before clearance.')
    contact = _intersections(p, q, eps)
    m['boundary'] = contact
    uncertain = contact == 'touching'
    if not uncertain:
        m['contains'] = contact == 'separate' and _inside(p, q[0])
    if reversed_rim:
        issues.append('reversed')
    for value, limit, code, tolerance in ((minimum_mm - m['width_mm'], minimum_mm, 'too_narrow', eps),
                                          (m['diameter_mm'] - maximum_mm, maximum_mm, 'too_wide', eps),
                                          (m['axial_mm'] - station_mm, station_mm, 'off_station', eps),
                                          (tilt - tilt_deg, tilt_deg, 'tilted', math.degrees(eps / m['width_mm']))):
        if limit and value > tolerance:
            issues.append(code)
        elif limit and abs(value) <= tolerance:
            uncertain = True
    if m['contains'] is False:
        issues.append('crossing' if contact == 'crossing' else 'outside')
    if reversed_rim:
        return result('SHAPE_FAILED', 'The opening reversed relative to the original. Inspect folds and orientation.')
    if 'too_narrow' in issues or 'too_wide' in issues:
        return result('SHAPE_FAILED', 'Opening size violates the declared range. Check placement and wrap amount.')
    if 'outside' in issues:
        return result('PLACEMENT_FAILED', 'Target outside the opening. Check the intended limb and starting position before clearance.')
    if 'crossing' in issues:
        return result('PLACEMENT_FAILED', 'The section crosses the rim. Check centering and opening size before clearance.')
    if issues:
        return result('PLACEMENT_FAILED', 'Check the starting position along the limb and the opening angle.')
    if uncertain:
        return result('UNRESOLVED', 'Near contact or a limit within measurement precision. Inspect both loops.')
    return result('VERIFIED', 'Declared section inside the projected opening. Clearance and motion not checked.')


def compare(current, trial):
    """No clearance rank or eligibility is inferred from a placement observation."""
    known = {'VERIFIED', 'SHAPE_FAILED', 'PLACEMENT_FAILED'}
    a, b = current['status'], trial['status']
    if a not in known or b not in known:
        change = 'UNRESOLVED'
    elif a != b and 'VERIFIED' in (a, b):
        change = 'IMPROVED' if b == 'VERIFIED' else 'REGRESSED'
    elif set(trial['issues']) == set(current['issues']):
        change = 'UNCHANGED_REQUIREMENTS'
    else:
        change = 'CHANGED_DEFECTS'
    delta = {key: trial['measurements'][key] - current['measurements'][key]
             for key in ('distance_mm', 'width_mm', 'transverse_mm', 'axial_mm')
             if key in trial['measurements'] and key in current['measurements']}
    return dict(change=change, delta=delta, introduced=sorted(set(trial['issues']) - set(current['issues'])),
                resolved=sorted(set(current['issues']) - set(trial['issues'])), trial=trial)
