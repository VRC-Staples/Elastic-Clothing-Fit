from dataclasses import FrozenInstanceError
from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture(scope="module")
def diagnostics():
    source = Path(__file__).resolve().parents[1] / "elastic_fit"
    return SimpleNamespace(
        diagnostic_areas=runpy.run_path(str(source / "diagnostics.py"))["diagnostic_areas"],
        ClearanceFinding=runpy.run_path(str(source / "clearance.py"))["ClearanceFinding"],
    )


def _finding(diagnostics, faces, row, *, source="global", gap=0.125, contact=(), near=(0,), inside=()):
    return diagnostics.ClearanceFinding(row, tuple(faces[row]), gap, source, contact, near, inside)


def _partition(areas):
    return [(area.component, area.number, area.triangles) for area in areas]


def test_tessellation_edge_connects_but_coincident_panel_and_shared_corner_do_not(diagnostics):
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 0), (1, 0, 0), (1, 1, 0), (-1, 0, 0), (0, -1, 0)]
    # The quad shares its indexed diagonal. Another panel duplicates its
    # first triangle geometrically; the last panel shares only corner 0.
    faces = [(0, 1, 2), (2, 3, 0), (4, 5, 6), (0, 7, 8)]
    findings = tuple(_finding(diagnostics, faces, row) for row in range(4))
    areas = diagnostics.diagnostic_areas(points, faces, findings)

    assert _partition(areas) == [(1, 1, (0, 1)), (2, 1, (2,)), (3, 1, (3,))]
    assert [area.vertices for area in areas] == [(0, 1, 2, 3), (4, 5, 6), (0, 7, 8)]


def test_clear_bridge_joins_the_component_but_not_the_areas(diagnostics):
    points = [(i // 2, i % 2, 0) for i in range(12)]
    # Row 0 is its own clear component. Clear row 1 joins affected rows 3
    # and 4 via two edges. Affected row 2 belongs to a later component.
    faces = [(9, 10, 11), (1, 2, 3), (6, 7, 8), (0, 1, 2), (2, 3, 4)]
    findings = tuple(_finding(diagnostics, faces, row) for row in (4, 2, 3))
    areas = diagnostics.diagnostic_areas(points, faces, findings)

    assert _partition(areas) == [(2, 1, (3,)), (2, 2, (4,)), (3, 1, (2,))]
    assert [area.vertices for area in areas] == [(0, 1, 2), (2, 3, 4), (6, 7, 8)]
    assert diagnostics.diagnostic_areas(points, faces, findings[::-1]) == areas


@pytest.mark.parametrize("affected", [(0, 1, 2), (0, 2), (1, 2)])
def test_nonmanifold_edge_connects_every_affected_side(diagnostics, affected):
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, -1, 0)]
    faces = [(0, 1, 2), (1, 0, 3), (0, 1, 4)]
    findings = tuple(_finding(diagnostics, faces, row) for row in affected)

    assert _partition(diagnostics.diagnostic_areas(points, faces, findings)) == [(1, 1, affected)]


def test_area_keeps_contact_containment_and_gap_evidence_without_double_counting(diagnostics):
    points = [(i // 2, i % 2, 0) for i in range(7)]
    faces = [(2, 0, 1), (1, 2, 3), (2, 3, 4), (3, 4, 5), (4, 5, 6)]
    findings = (
        _finding(diagnostics, faces, 0, gap=0.25, contact=(3, 8), near=(6, 11), inside=(2, 0)),
        _finding(diagnostics, faces, 1, source="mixed", gap=0.25, contact=(3, 7), near=(6, 12), inside=(2,)),
        _finding(diagnostics, faces, 2, source="mixed", gap=0.25, near=(11, 12)),
        _finding(diagnostics, faces, 3, source="region", near=(), inside=(3, 5)),
        _finding(diagnostics, faces, 4, source="region", near=(3, 6)),
    )
    area, = diagnostics.diagnostic_areas(points, faces, findings, group="Hem")

    assert area.triangles == (0, 1, 2, 3, 4)
    assert area.contact_triangles == (0, 1, 3)
    assert area.near_triangles == (2, 4)
    assert area.inside_vertices == (0, 2, 3, 5)
    assert area.contact_faces == (3, 7, 8)
    assert area.gap_faces == (3, 6, 11, 12)
    assert area.group == "Hem"
    # Global and mixed provenance stay separate even at the same threshold.
    assert tuple((row.source, row.gap, row.triangles) for row in area.requirements) == (
        ("global", 0.25, (0,)),
        ("mixed", 0.25, (1, 2)),
        ("region", 0.125, (3, 4)),
    )


def test_role_context_is_local_and_the_area_owns_immutable_rows(diagnostics):
    points = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], dtype=float)
    faces = np.array([(2, 0, 1), (2, 3, 0)])
    findings = (_finding(diagnostics, faces, 0),)
    roles = [
        ("preserved", "Seam", [3, 2, 0]),
        ("pinned", "Cuff", [2]),
        ("linked", "Lining", [1, 0]),
        ("frozen", "Sleeve", [3]),
        ("frozen", "Hem", [1]),
    ]
    original_points, original_faces = points.copy(), faces.copy()
    area, = diagnostics.diagnostic_areas(points, faces, findings, roles=roles)
    assert diagnostics.diagnostic_areas(points, faces, findings, roles=iter(reversed(roles))) == (area,)
    np.testing.assert_array_equal(points, original_points)
    np.testing.assert_array_equal(faces, original_faces)
    assert roles[0][2] == [3, 2, 0] and roles[2][2] == [1, 0]

    faces[0] = (2, 3, 0)
    roles[0][2].clear()
    assert area.vertices == (0, 1, 2)
    assert tuple((role.kind, role.name, role.vertices) for role in area.roles) == (
        ("frozen", "Hem", (1,)),
        ("linked", "Lining", (0, 1)),
        ("pinned", "Cuff", (2,)),
        ("preserved", "Seam", (0, 2)),
    )
    with pytest.raises(FrozenInstanceError):
        area.number = 2
    with pytest.raises(FrozenInstanceError):
        area.requirements[0].gap = 0.25
    with pytest.raises(FrozenInstanceError):
        area.roles[0].name = "Other"


def test_distorted_edge_marks_incident_faces_not_an_entire_vertex_fan(diagnostics):
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (2, 0, 0)]
    faces = [(0, 1, 2), (1, 3, 2), (1, 4, 3)]
    area, = diagnostics.diagnostic_areas(points, faces, (), distorted=[(2, 1)])
    assert area.triangles == (0, 1) and area.distorted_edges == ((1, 2),)
    assert area.bounds == ((0, 0, 0), (1, 1, 0))
    assert not area.near_triangles and not area.contact_triangles


def test_unknown_samples_do_not_become_a_clearance_diagnosis(diagnostics):
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    faces = [(0, 1, 2)]
    area, = diagnostics.diagnostic_areas(points, faces, (), unmeasured=[1], unsigned=True)
    assert area.unmeasured_vertices == (1,)
    assert not area.near_triangles and not area.contact_triangles
    assert 'unmeasured' in area.guidance and any('unknown' in note for note in area.limitations)
    assert diagnostics.diagnostic_areas(points, faces, ()) == ()


@pytest.mark.parametrize("bad_face", [(-1, 1, 2), (0, 1, 4), (0.5, 1, 2), (0, 1, 1)])
def test_invalid_face_is_rejected_even_without_a_finding_on_it(diagnostics, bad_face):
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    faces = [(0, 1, 2), bad_face]
    findings = (_finding(diagnostics, faces, 0),)

    with pytest.raises(ValueError):
        diagnostics.diagnostic_areas(points, faces, findings)


@pytest.mark.parametrize("coordinate", [np.nan, np.inf, -np.inf])
def test_nonfinite_point_is_rejected_even_if_not_used_by_a_face(diagnostics, coordinate):
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, coordinate, 0)]
    faces = [(0, 1, 2)]
    findings = (_finding(diagnostics, faces, 0),)

    with pytest.raises(ValueError):
        diagnostics.diagnostic_areas(points, faces, findings)


@pytest.mark.parametrize("bad_row", [-1, 1])
def test_finding_cannot_reference_a_triangle_outside_the_evaluation(diagnostics, bad_row):
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0)]
    faces = [(0, 1, 2)]
    finding = _finding(diagnostics, faces, 0)._replace(triangle=bad_row)

    with pytest.raises(ValueError):
        diagnostics.diagnostic_areas(points, faces, (finding,))
