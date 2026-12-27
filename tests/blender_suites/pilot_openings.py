"""Generated anatomy controls for the current Classic and Constrained workflows.

All geometry, landmarks and acceptance bands are defined in millimetres. The
measurements describe the generated cases only, not artist-authored garments.
"""

from contextlib import ExitStack
from dataclasses import dataclass
from math import atan2, cos, sin, tau

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from check_clearance import MM, coordinates, mesh_object
from elastic_fit import fit_session


OFFSET_MM = 5
MINIMUM_GAP_MM = 1
TOLERANCE_MM = 0.02  # Metre-to-millimetre readback tolerance for fixture controls.
_WORKFLOWS = ("CLASSIC", "CONSTRAINED")
# Fit reports these documented geometric refusals through Blender's RuntimeError.
# An unexplained cancellation or another error is a workflow failure, not a refusal.
_REFUSALS = (
    "Cannot clear the body",
    "The correction would fold a triangle",
    "The correction would exceed the edge stretch limit",
    "The correction crossed another part of the garment",
    "The evaluated garment misses the gap",
)


@dataclass(frozen=True)
class Section:
    name: str
    row: int
    center: tuple
    landmarks: tuple = ()  # Additional points in the section plane that must be enclosed.


@dataclass(frozen=True)
class Case:
    name: str
    family: str
    axis: int
    columns: int
    body: tuple
    garment: tuple
    sections: tuple
    acceptance: dict
    expected_before: dict
    recovery: str = "cancel"


def _angles(columns):
    return tuple(tau * i / columns for i in range(columns))


def _bridge(faces, lower, upper):
    for i in range(len(lower)):
        j = (i + 1) % len(lower)
        a, b, c, d = lower[i], lower[j], upper[j], upper[i]
        faces.extend(((a, b, c), (a, c, d)))


def _cap(faces, rim):
    faces.extend((rim[0], a, b) for a, b in zip(rim[1:], rim[2:]))


def _tube(rows, angles, *, axis=2, cap_bottom=False, cap_top=False):
    """Rows are (axial, u-center, v-center, u-radius, v-radius, pleat amplitude)."""
    vertices, faces = [], []
    columns = len(angles)
    for row, (axial, u, v, ru, rv, amplitude) in enumerate(rows):
        for angle in angles:
            pleat = amplitude * cos(6 * angle)
            a, b = u + (ru + pleat) * cos(angle), v + (rv + pleat) * sin(angle)
            vertices.append((a, b, axial) if axis == 2 else (axial, a, b))
        if row:
            _bridge(faces, range((row - 1) * columns, row * columns), range(row * columns, (row + 1) * columns))
    if cap_bottom:
        _cap(faces, range(columns - 1, -1, -1))
    if cap_top:
        _cap(faces, range(len(vertices) - columns, len(vertices)))
    return vertices, faces


def _cuff(radius, beside):
    columns = 24
    angles = _angles(columns)
    shift = 86 if beside else 0
    # Horizontal forearm, with an untapered wrist band between x=120 and x=205.
    body = _tube([(-95, 0, 0, radius + 17, radius + 17, 0),
                  (50, 0, 0, radius + 10, radius + 10, 0),
                  (120, 0, 0, radius, radius, 0), (205, 0, 0, radius, radius, 0),
                  (240, 0, 0, radius + 7, radius + 7, 0)], angles, axis=0, cap_bottom=True, cap_top=True)
    garment = _tube([(x, shift, 0, r, r, 0) for x, r in ((60, 51), (105, 48), (140, 43), (170, 41))], angles, axis=0)
    # At the x=170 landmark, full wrap plus the specified 5 mm stand-off
    # targets diameter 64 or 78 mm. The band allows <3 mm for faceting and ease.
    width = 2 * (radius + OFFSET_MM)
    inner = 0.8 * radius
    section = Section("cuff", 3, (170, 0, 0), ((inner, 0), (-inner, 0), (0, inner), (0, -inner)))
    return Case(
        f"cuff_{'beside' if beside else 'around'}_r{radius}", "cuff", 0, columns, body, garment, (section,),
        _opening_limits("cuff", 4, (width - 3, width + 3), (width - 3, width + 3)),
        {"cuff.center_error_mm": shift, "cuff.min_width_mm": 82, "cuff.max_width_mm": 82,
         "cuff.landmarks_outside": 5 if beside else 0, "cuff.normal_axis_cosine": 1},
        "cancel" if beside else "apply_remove",
    )


def _pelvis_and_legs():
    # Split the pelvis's bottom rim into two rings with a shared crotch seam.
    # Each seam edge is used once in each direction; the body is one closed shell.
    columns = 24
    vertices, faces = _tube([(35, 0, 0, 151, 110, 0), (95, 0, 0, 143, 105, 0),
                             (140, 0, 0, 125, 95, 0), (195, 0, 0, 125, 95, 0)],
                            _angles(columns), cap_top=True)
    seam = tuple(range(len(vertices), len(vertices) + 11))
    vertices.extend((0, i * 110 / 6, 35) for i in range(-5, 6))
    for x, split, join in ((-78, range(6, 19), seam), (78, range(18, 31), seam[::-1])):
        rim = (*(i % columns for i in split), *join)
        angles = tuple(atan2(vertices[i][1], vertices[i][0] - x) for i in rim)
        start = len(vertices)
        leg, leg_faces = _tube([(-450, x, 0, 37, 39, 0), (-340, x, 0, 45, 45, 0),
                                (-165, x, 0, 54, 54, 0), (-10, x, 0, 62, 65, 0)], angles, cap_bottom=True)
        vertices.extend(leg)
        faces.extend(tuple(start + i for i in face) for face in leg_faces)
        _bridge(faces, range(len(vertices) - columns, len(vertices)), rim)
    return vertices, faces


def _skirt():
    columns = 48  # Six pleats with eight samples per period.
    garment = _tube([(-290, 0, 0, 254, 200, 18), (-215, 0, 0, 239, 179, 15), (-130, 0, 0, 212, 156, 12),
                     (-45, 0, 0, 186, 135, 8), (45, 0, 0, 163, 117, 4), (105, 0, 0, 140, 104, 0),
                     (150, 0, 0, 132, 102, 0)], _angles(columns))
    # Waistband follows the waist; hem stays at knee height around both legs.
    # Preserve about 90% or more of the 364/544 mm widths and 75% or more of 36 mm pleat relief.
    return Case(
        "flared_six_pleat_skirt", "skirt", 2, columns, _pelvis_and_legs(), garment,
        (Section("waist", 6, (0, 0, 150)), Section("hem", 0, (0, 0, -290), ((-78, 0), (78, 0)))),
        {**_opening_limits("waist", 6, (192, 208), (250, 270)),
         **_opening_limits("hem", 12, (328, 400), (490, 600)),
         "hem.flare_mm": (130, 200), "hem.mean_pleat_relief_mm": (27, 45), "hem.min_pleat_relief_mm": (20, None)},
        {"waist.min_width_mm": 204, "hem.min_width_mm": 364, "hem.max_width_mm": 544,
         "hem.flare_mm": 160, "hem.mean_pleat_relief_mm": 36, "hem.min_pleat_relief_mm": 29.25,
         "waist.landmarks_outside": 0, "hem.landmarks_outside": 0},
    )


def _boot():
    columns = 32
    angles = _angles(columns)
    body = _tube([(12, 0, 43, 42, 109, 0), (28, 0, 43, 46, 115, 0), (56, 0, 43, 46, 115, 0),
                  (82, 0, 14, 38, 64, 0), (112, 0, 0, 36, 39, 0), (155, 0, -2, 40, 42, 0),
                  (230, 0, -10, 51, 54, 0), (290, 0, -12, 56, 57, 0), (340, 0, -10, 53, 55, 0)],
                 angles, cap_bottom=True, cap_top=True)
    garment = _tube([(7, 0, 43, 48, 116, 0), (42, 0, 43, 53, 121, 0), (70, 0, 30, 47, 97, 0),
                     (105, 0, 2, 43, 50, 0), (152, 0, -2, 47, 49, 0), (230, 0, -10, 59, 62, 0)],
                    angles, cap_bottom=True)
    # The open shaft encloses the shin. The foot must point forward (+Y),
    # with a +163 mm toe (43 + 115 + 5), not fold rearward under the ankle.
    return Case(
        "fitted_leg_boot", "boot", 2, columns, body, garment,
        (Section("shaft", 5, (0, -10, 230)), Section("foot", 1, (0, 43, 42))),
        {**_opening_limits("shaft", 7, (105, 120), (112, 126)),
         **_opening_limits("foot", 8, (94, 113), (224, 252)),
         "foot.toe_y_mm": (155, 171), "foot.forward_lead_mm": (43, 63)},
        {"shaft.center_error_mm": 0, "shaft.min_width_mm": 118, "shaft.max_width_mm": 124,
         "foot.center_error_mm": 0, "foot.toe_y_mm": 164, "foot.forward_lead_mm": 53},
        "apply_remove",
    )


def _opening_limits(name, center, minimum_width, maximum_width):
    return {f"{name}.center_error_mm": (0, center), f"{name}.min_width_mm": minimum_width,
            f"{name}.max_width_mm": maximum_width, f"{name}.normal_axis_cosine": (0.95, 1),
            f"{name}.landmarks_outside": (0, 0)}


def _encloses(rim, landmark):
    a = rim - landmark
    b = np.roll(a, -1, axis=0)
    cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    dot = np.einsum("ij,ij->i", a, b)
    # A landmark on a boundary is not enclosed. Require a single positive winding.
    return not np.any((np.abs(cross) <= 1e-8) & (dot <= 0)) and abs(np.arctan2(cross, dot).sum() - tau) <= 1e-6


def _shape(case, points):
    result = {}
    planes = (0, 1) if case.axis == 2 else (1, 2)
    for section in case.sections:
        first = section.row * case.columns
        rim = points[first:first + case.columns]
        center = rim.mean(axis=0)
        centered = rim - center
        area = np.cross(centered, np.roll(centered, -1, axis=0)).sum(axis=0)
        length = np.linalg.norm(area)
        projected = rim[:, planes]
        half = case.columns // 2
        widths = np.linalg.norm(projected[:half] - projected[half:], axis=1)
        landmarks = (tuple(section.center[i] for i in planes), *section.landmarks)
        prefix = section.name
        result.update({
            f"{prefix}.center_mm": center.tolist(),
            f"{prefix}.center_error_mm": float(np.linalg.norm(center - section.center)),
            f"{prefix}.min_width_mm": float(widths.min()),
            f"{prefix}.max_width_mm": float(widths.max()),
            f"{prefix}.normal_axis_cosine": max(-1.0, min(1.0, float(area[case.axis] / length))) if length else 0.0,
            f"{prefix}.landmarks_outside": sum(not _encloses(projected, xy) for xy in landmarks),
        })
        if prefix == "hem":
            # Project to each cut-time radial direction. Averaging six equally
            # spaced peaks/troughs cancels the ellipse's cos(2*angle) term.
            radial = np.asarray([(cos(a), sin(a)) for a in _angles(case.columns)])
            radii = np.einsum("ij,ij->i", centered[:, planes], radial)
            peaks, troughs = radii[::8], radii[4::8]
            relief = peaks - (np.roll(troughs, 1) + troughs) / 2
            result["hem.mean_pleat_relief_mm"] = float(relief.mean())
            result["hem.min_pleat_relief_mm"] = float(relief.min())
        elif prefix == "foot":
            result["foot.toe_y_mm"] = float(rim[:, 1].max())
            result["foot.forward_lead_mm"] = float(center[1] - result["shaft.center_mm"][1])
    if case.family == "skirt":
        result["hem.flare_mm"] = result["hem.min_width_mm"] - result["waist.min_width_mm"]
    return result


def _contact(points, faces, edges, body_bvh):
    # Independent diagnostic, not an intersection test: nearest-face signed
    # distance at garment vertices, edge midpoints, and triangle centroids.
    sites = np.concatenate((points, points[edges].mean(axis=1), points[faces].mean(axis=1)))
    distances = []
    for site in sites:
        nearest, normal, _, distance = body_bvh.find_nearest(site)
        outward = sum((x - y) * n for x, y, n in zip(site, nearest, normal))
        distances.append(-distance if outward < 0 else distance)
    return {"samples": len(distances), "inside_samples": sum(d < -TOLERANCE_MM for d in distances),
            "inside_threshold_mm": -TOLERANCE_MM, "min_signed_gap_mm": min(distances)}


def _world(obj):
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.asarray([tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices]) / MM, _faces(evaluated)


def _faces(obj):
    return tuple(tuple(p.vertices) for p in obj.data.polygons)


def _configure(body, garment, workflow):
    p = bpy.context.scene.efit_props
    p.body_obj, p.clothing_obj = body, garment
    p.fit_mode = "FULL"
    p.use_exclusive_mode = False
    p.fit_solver, p.start_alignment, p.fit_amount = workflow, "OFF", 1
    p.offset, p.minimum_clearance = OFFSET_MM * MM, MINIMUM_GAP_MM * MM
    p.proxy_triangles = 10000
    p.use_proxy_hull = p.use_proximity_falloff = p.auto_correct_clipping = False
    p.disp_smooth_passes = p.smooth_iterations = 0
    p.post_laplacian = False


def _operator(call):
    try:
        status = call()
    except RuntimeError as exc:
        return str(exc).strip()
    return None if status == {"FINISHED"} else ", ".join(sorted(status))


def _recover(case, cloth, before_coords, before_faces, after, reasons):
    route = "no_preview"
    if fit_session.has_live_preview() and case.recovery == "apply_remove" and after["fit_status"] == "measured":
        preview = coordinates(cloth).tobytes()
        if error := _operator(bpy.ops.efit.preview_apply):
            reasons.append(f"Apply: {error}")
        else:
            if coordinates(cloth).tobytes() != preview:
                reasons.append("Apply changed the measured unsmoothed Preview")
            route = "apply_remove"
            if error := _operator(bpy.ops.efit.remove):
                reasons.append(f"Remove Fit: {error}")
    if fit_session.has_live_preview():
        route = "cancel"
        if error := _operator(bpy.ops.efit.preview_cancel):
            reasons.append(f"Cancel: {error}")
    restored = coordinates(cloth).tobytes() == before_coords and _faces(cloth) == before_faces and not len(cloth.modifiers)
    retired = not fit_session.has_live_preview() and not bpy.ops.efit.remove.poll()
    after["recovery"] = {"route": route, "restored": restored, "retired": retired}
    if not restored or not retired:
        reasons.append("Recovery did not restore the original mesh and retire the fit")


def _run_case(case, workflow):
    with ExitStack() as cleanup:
        def create_mesh(kind, geometry):
            obj = mesh_object(f"ECF openings {case.name} {kind}", *geometry)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        body, cloth = create_mesh("body", case.body), create_mesh("garment", case.garment)
        _configure(body, cloth, workflow)
        source, source_faces = _world(cloth)
        body_points, body_faces = _world(body)
        bvh = BVHTree.FromPolygons(body_points.tolist(), body_faces, all_triangles=True)
        edges = np.asarray([tuple(e.vertices) for e in cloth.data.edges], dtype=int)
        faces = np.asarray(source_faces, dtype=int)
        before = _shape(case, source)
        before["contact_diagnostics"] = _contact(source, faces, edges, bvh)
        original = coordinates(cloth).tobytes()
        after = {"fit_status": "not_attempted"}
        reasons = [f"Fixture control {key}: expected {expected}, measured {before[key]:g}"
                   for key, expected in case.expected_before.items() if abs(before[key] - expected) > TOLERANCE_MM]
        withheld = False
        try:
            if reasons:
                after["fit_status"] = "invalid_fixture"
            elif error := _operator(bpy.ops.efit.fit):
                withheld = workflow == "CONSTRAINED" and any(message in error for message in _REFUSALS)
                after["fit_status"] = "refused" if withheld else "failed"
                reasons.append(f"Fit: {error}")
            elif not fit_session.has_live_preview():
                after["fit_status"] = "failed"
                reasons.append("Fit finished without a live Preview")
            else:
                fitted, fitted_faces = _world(cloth)
                if fitted.shape != source.shape or fitted_faces != source_faces or not np.isfinite(fitted).all():
                    after["fit_status"] = "failed"
                    reasons.append("Preview changed topology or returned nonfinite coordinates")
                else:
                    after["fit_status"] = "measured"
                    after.update(_shape(case, fitted))
                    after["contact_diagnostics"] = _contact(fitted, faces, edges, bvh)
                    for key, (low, high) in case.acceptance.items():
                        value = after[key]
                        if value < low or (high is not None and value > high):
                            band = f"[{low}, {high}]" if high is not None else f">= {low}"
                            reasons.append(f"{key}: measured {value:.3f}, expected {band}")
        finally:
            count = len(reasons)
            _recover(case, cloth, original, source_faces, after, reasons)
            withheld = withheld and len(reasons) == count
            # A recovery failure is observable even though this temporary mesh
            # must not leave a live session hanging over subsequent cases.
            if fit_session.has_live_preview():
                fit_session.retire()
        return {
            "case": case.name, "lineage": "generated", "family": case.family, "workflow": workflow,
            "before": before, "after": after,
            "requirements": {
                "units": "mm", "acceptance": {key: list(band) for key, band in case.acceptance.items()},
                "fixture_controls": dict(case.expected_before), "recovery": case.recovery,
                "offset_mm": OFFSET_MM, "minimum_gap_mm": MINIMUM_GAP_MM if workflow == "CONSTRAINED" else None,
                "contact_diagnostics": "Nearest-face signed gap samples only; not used as fit acceptance.",
            },
            "verdict": "withheld" if withheld else "fail" if reasons else "pass", "reasons": reasons,
        }


def run() -> list[dict]:
    """Run six paired cases; return twelve records without reading or writing files."""
    if fit_session.has_live_preview():
        raise RuntimeError("Opening controls require a fresh Blender session with no live Preview.")
    window = bpy.context.window
    original = window.scene
    scene = bpy.data.scenes.new("ECF Pilot Openings")
    window.scene = scene
    try:
        cases = [*(_cuff(radius, beside) for radius in (27, 34) for beside in (False, True)), _skirt(), _boot()]
        return [_run_case(case, workflow) for case in cases for workflow in _WORKFLOWS]
    finally:
        window.scene = original
        bpy.data.scenes.remove(scene)
