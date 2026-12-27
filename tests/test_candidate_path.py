from importlib import import_module

import numpy as np
import pytest


_CLEAR = dict(blocked=[], uncertain=[])
_SEPARATE_ROWS = [(0, 1, 2), (3, 4, 5)]


@pytest.fixture(scope='module')
def screen(candidate_core):
    return import_module(candidate_core.__package__ + '.candidate_path').screen


def test_overlapping_swept_boxes_can_have_separate_triangles(screen):
    # The two triangles stay on opposite sides of x + y = 2.5.
    start = np.array([(0, 0, 0), (2, 0, 0), (0, 2, 0), (2, 2, 0), (2, 1, 0), (1, 2, 0)], dtype=float)
    stop = start.copy()
    stop[1, 0] += 0.25
    assert screen(start, stop, _SEPARATE_ROWS, tolerance=1e-9) == _CLEAR


def _lining():
    # Parallel triangles, with overlapping interiors in XY but no projected
    # corner inside the opposing triangle. Planes meet only at t=2/5.
    start = np.array([(-3, -1, -2), (3, -1, -2), (0, 2, -2), (-3, 1, 0), (3, 1, 0), (0, -2, 0)], dtype=float)
    stop = start.copy()
    stop[:3, 2] = 3
    return start, stop


@pytest.mark.parametrize('scale', [2.0 ** -25, 1.0, 2.0 ** 25])
def test_lining_tunnel_is_blocked_in_transformed_world_frames(screen, scale):
    start, stop = _lining()
    # Reflection, axis change, anisotropic scale and shear, then translation.
    frame = np.array([(0, -2, 0), (0, 0, 1), (4, 1, 0)])
    offset = np.array([128, -256, 64])
    start, stop = (start @ frame + offset) * scale, (stop @ frame + offset) * scale
    assert screen(start, stop, _SEPARATE_ROWS[::-1], tolerance=1e-9 * scale) == dict(blocked=[(0, 1)], uncertain=[])


def test_deforming_triangle_crosses_stationary_lining_interior(screen):
    # A's three corners remain off the lining at the middle of the path.
    # Its edges meet the lining interior during the step, with clear ends.
    start = np.array([(0, -1, -2), (0, 1, -2), (0, 0, -4), (-2, -2, 0), (2, -2, 0), (0, 2, 0)], dtype=float)
    stop = start.copy()
    stop[:3, 2] = (3, 4, 1)
    assert screen(start, stop, _SEPARATE_ROWS, tolerance=1e-9) == dict(blocked=[(0, 1)], uncertain=[])


def test_pair_ids_use_evaluated_rows_and_omit_duplicates(screen):
    start, stop = _lining()
    # Two panels cross their own linings. One lining moves too, so that pair
    # is reachable in both tree queries. The two locations are disjoint.
    offset = (20, 0, 0)
    start, stop = np.vstack((start, start + offset)), np.vstack((stop, stop + offset))
    stop[9:, 2] -= 1
    faces = [(9, 10, 11), (3, 4, 5), (0, 1, 2), (6, 7, 8)]
    assert screen(start, stop, faces, tolerance=1e-9) == dict(blocked=[(0, 3), (1, 2)], uncertain=[])


def test_existing_contact_under_common_translation_does_not_block(screen):
    start, _ = _lining()
    start[:3, 2] = 0
    assert screen(start, start + (10, 2, 5), _SEPARATE_ROWS, tolerance=1e-9) == _CLEAR


def test_nonfolding_indexed_neighbors_follow_a_moving_shared_edge(screen):
    start = np.array([(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, -1, 0)], dtype=float)
    stop = start + [(0.25, 0, 0), (0, 0.125, 0.375), (0, 0, 0.125), (0, 0, -0.25)]
    assert screen(start, stop, [(0, 1, 2), (1, 0, 3)], tolerance=1e-9) == _CLEAR


def test_nonfolding_indexed_neighbors_can_share_one_moving_corner(screen):
    start = np.array([(0, 0, 0), (2, 0, 0), (1, 1, 0), (-2, 0, 0), (-1, -1, 0)], dtype=float)
    stop = start + [(0.25, 0, 0), (0, 0, 0.125), (0, 0, 0), (0, 0, -0.25), (0, 0, 0)]
    assert screen(start, stop, [(0, 1, 2), (0, 3, 4)], tolerance=1e-9) == _CLEAR


def test_shared_corner_does_not_exempt_an_intersection_away_from_it(screen):
    start = np.array([(0, 0, 0), (3, 0, 0), (0, 3, 0), (2, 0, 1), (0, 2, 1)], dtype=float)
    stop = start.copy()
    stop[3, 2] = -1
    # The moving face's opposite edge intersects the first face at (1, 1, 0).
    assert screen(start, stop, [(0, 1, 2), (0, 3, 4)], tolerance=1e-9) == dict(blocked=[(0, 1)], uncertain=[])


def test_coplanar_fold_midpath_is_withheld_despite_nonfolding_ends(screen):
    start = np.array([(0, 0, 0), (2, 0, 0), (0, 2, 0), (0, 0.75, 1)], dtype=float)
    stop = start.copy()
    stop[3, 2] = -1
    assert screen(start, stop, [(0, 1, 2), (1, 0, 3)], tolerance=1e-9) == dict(blocked=[], uncertain=[(0, 1)])


def test_coincident_seam_requires_declaration_and_identical_trajectories(screen):
    start = np.array([(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 0), (2, 0, 0), (0, -1, 0)], dtype=float)
    stop = start + [(0.25, 0, 0), (0, 0, 0), (0, 0.25, 0), (0.25, 0, 0), (0, 0, 0), (0, -0.25, 0)]
    seams = [(0, 3), (1, 4)]
    assert screen(start, stop, _SEPARATE_ROWS, tolerance=1e-9) == dict(blocked=[], uncertain=[(0, 1)])
    assert screen(start, stop, _SEPARATE_ROWS, tolerance=1e-9, seams=seams) == _CLEAR
    stop[3, 1] = 0.25
    assert screen(start, stop, _SEPARATE_ROWS, tolerance=1e-9, seams=seams) == dict(blocked=[], uncertain=[(0, 1)])


@pytest.mark.parametrize(('scale', 'travel'), [(1.0, 0.0), (1.0, 2.0 ** 30), (2.0 ** -25, 2.0 ** 30)],
                         ids=['local', 'long-travel', 'tiny-with-long-travel'])
def test_mixed_screen_keeps_blocked_and_uncertain_face_rows(screen, scale, travel):
    contact, _ = _lining()
    contact[:, 2] = 0
    # The tapered rows stay separated by x + y = 2.5 despite overlapping boxes.
    taper = np.array([(0, 0, 0), (2, 0, 0), (0, 2, 0), (2, 2, 0), (2, 1, 0), (1, 2, 0)], dtype=float)
    tapered = taper.copy()
    tapered[1, 0], tapered[2, 1] = 1.5, 1
    paths = [(contact, contact), (taper, tapered)] * 12
    paths[1] = _lining()  # Coplanar overlap at t = 2/5.

    vertical = np.array([(0, -1, -3), (0, 1, -3), (0, 0, -2), (-2, -2, 0), (2, -2, 0), (0, 2, 0)], dtype=float)
    endpoint, midstep = vertical.copy(), vertical.copy()
    # The vertical face pierces the horizontal face's interior at t=1 and
    # t=1/2 respectively. The midstep fixture is clear at both ends.
    endpoint[:3, 2] = (-1, -1, 1)
    midstep[:3, 2] = (1, 2, 4)
    paths[7], paths[9] = (vertical, endpoint), (vertical, midstep)

    seam = np.array([(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 0), (2, 0, 0), (0, -1, 0)], dtype=float)
    matched = seam + [(0.25, 0, 0), (0, 0, 0), (0, 0.25, 0), (0.25, 0, 0), (0, 0, 0), (0, -0.25, 0)]
    split = matched.copy()
    split[3, 1] = 0.25
    # Only cell 12 both declares the seam and keeps its endpoints together.
    paths[12] = paths[16] = (seam, matched)
    paths[21] = (seam, split)

    flat = np.array([(0, 0, 0), (2, 0, 0), (0, 2, 0), (0, 1, 0)], dtype=float)
    lifted = flat.copy()
    tolerance = 2.0 ** -24
    lifted[3, 2] = tolerance
    # Indexed neighbors: existing overlap is unchanged in cell 20. Cell
    # 22 closes onto that overlap from a different shape. At long travel,
    # even float64 endpoint subtraction rounds the tip's velocity to the
    # same value as the other vertices, but the supplied paths differ.
    paths[20], paths[22] = (flat, flat), (lifted, flat)

    starts, stops, face_pairs, seams = [], [], [], []
    base = 0
    for cell, (start, stop) in enumerate(paths):
        # Cells cannot meet in X; jumble their spatial and evaluated row order.
        origin = (16 * (7 * cell % len(paths)), 0, 0)
        starts.append((start + origin) * scale)
        stops.append((stop + origin + (0, 0, travel)) * scale)
        rows = [(0, 1, 2), (1, 0, 3)] if cell in (20, 22) else _SEPARATE_ROWS
        if cell % 2:
            rows = rows[::-1]
        face_pairs.append([tuple(base + v for v in row) for row in rows])
        if cell in (12, 21):
            seams.extend(((base, base + 3), (base + 1, base + 4)))
        base += len(start)
    first, second = zip(*face_pairs)

    def pair(cell):
        return cell, 2 * len(paths) - 1 - cell

    assert screen(np.vstack(starts), np.vstack(stops), first + second[::-1], tolerance=tolerance * scale, seams=seams) == dict(
        blocked=[pair(1), pair(7), pair(9)],
        uncertain=[pair(16), pair(21), pair(22)],
    )
