"""Whole-garment measurements. Indexed boundaries are not presumed to be cuffs."""

import numpy as np

from . import candidate_material, opening_metrics


def _boundaries(faces):
    edges = np.sort(np.stack((faces, np.roll(faces, -1, axis=1)), axis=2).reshape(-1, 2), axis=1)
    edges, counts = np.unique(edges, axis=0, return_counts=True)
    adjacent = {}
    for a, b in edges[counts == 1].tolist():
        adjacent.setdefault(a, []).append(b)
        adjacent.setdefault(b, []).append(a)
    rings = []
    incomplete = bool((counts > 2).any())
    for seed in tuple(adjacent):
        if seed not in adjacent:
            continue
        stack, ring = [seed], []
        simple = True
        while stack:
            node = stack.pop()
            if node not in adjacent:
                continue
            neighbors = adjacent.pop(node)
            simple &= len(neighbors) == 2
            ring.append(node)
            stack.extend(neighbors)
        if simple and 3 <= len(ring) <= opening_metrics.MAX_ROWS:
            rings.append(ring)
        else:
            incomplete = True
    return rings, incomplete


def translation_groups(faces, linked):
    """Close explicit seam/rigid links transitively over indexed boundary loops."""
    rings, incomplete = _boundaries(faces)
    if incomplete:
        raise ValueError('Local Wrap needs simple indexed boundaries. Check nonmanifold edges and split rims.')
    # A split seam can tie two cuffs together. Independently restoring each
    # loop after every step would open the seam or move a pinned partner.
    parent = {}

    def root(row):
        while parent[row] != row:
            parent[row] = parent[parent[row]]
            row = parent[row]
        return row

    for rows in (*rings, *linked):
        first = int(rows[0])
        parent.setdefault(first, first)
        anchor = root(first)
        for row in rows[1:]:
            row = int(row)
            parent.setdefault(row, row)
            parent[root(row)] = anchor
    groups = {}
    for row in sorted(parent):
        groups.setdefault(root(row), []).append(row)
    return tuple(np.asarray(rows, dtype=np.int32) for rows in groups.values())


def _width(points, eps):
    centered = points - points.mean(axis=0)
    _, singular, axes = np.linalg.svd(centered, full_matrices=False)
    if singular[1] <= eps:
        return 0., False
    projected = centered @ axes[:2].T
    width, _ = opening_metrics._span(projected)
    return width, bool(opening_metrics._simple(projected, eps))


def openings(before, after, faces, scale, limit, incomplete):
    rings, skipped = _boundaries(faces)
    if skipped:
        incomplete.append('Branched, nonmanifold or oversized boundaries need manual inspection.')
    results = []
    for ring in rings:
        # Refit each plane: rigid rotations must not masquerade as flattening.
        a, b = before[ring], after[ring]
        eps = 8 * np.finfo(np.float32).eps * float(max(abs(a).max(), abs(b).max()))
        old, simple = _width(a, eps)
        new, intact = _width(b, eps)
        loss = float(100 * (1 - new / old)) if old > eps else None
        collapsed = bool(old > eps and new <= eps)
        folded = simple and not intact and not collapsed
        reduced = bool(loss is not None and old - new > old * limit / 100 + 2 * eps)
        results.append(dict(seed=min(ring), vertices=len(ring), original_mm=old * scale, preview_mm=new * scale,
                            loss_pct=loss, collapsed=collapsed, folded=folded, reduced=reduced, simple_original=simple))
    if any(not row['simple_original'] for row in results):
        incomplete.append('Some original boundaries fold or collapse in projection. Width alone does not establish an open rim.')
    return results


def deformation(before, after, faces, edges, limit, incomplete):
    def lengths(points):
        return np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)

    original = lengths(before)
    valid = original > 0
    if not valid.all():
        incomplete.append('Zero-length original edges have no strain ratio.')
    changes = np.abs(lengths(after)[valid] / original[valid] - 1) * 100
    result = dict(limit_pct=limit, edge_max_pct=float(changes.max()) if changes.size else None,
                  edge_p95_pct=float(np.percentile(changes, 95)) if changes.size else None,
                  over_limit=int((changes > limit).sum()), skipped_edges=int((~valid).sum()))
    try:
        material = candidate_material.measure(before, after, faces, tolerance=0.)
    except ValueError as exc:
        incomplete.append(str(exc))
    else:
        result.update(min_stretch=material.min_stretch, max_stretch=material.max_stretch, max_shear=material.max_shear,
                      min_area_ratio=material.min_area_ratio, max_area_ratio=material.max_area_ratio,
                      reversed=len(material.reversed), collapsed=len(material.collapsed), uncertain=len(material.uncertain))
        if material.uncertain:
            incomplete.append('Some triangle orientations are uncertain.')
    return result
