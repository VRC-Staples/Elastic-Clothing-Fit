"""Offline Check Pose pilot: generated triangles, box bodies, and discrete bone poses."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from itertools import product
from math import cos, dist, hypot, isfinite, radians, sin
import re

import bpy

from check_pose import ORIGIN, _bind, _contents, _mesh, _report, _world
from elastic_fit import inspection


_MARGIN = 0.005
_TOL = 2e-6  # World positions are evaluated in Blender's float32 geometry.
_PANEL = ((-1 / 32, 31 / 32, -1 / 32), (1 / 32, 31 / 32, -1 / 32), (0, 33 / 32, -1 / 32))
_NARROW = ((-0.25, 0.75, -0.25), (0.25, 1.25, 0))
_LID = ((-2, -2, -0.25), (2, 2, 0))
_BINDINGS = {
    "correct": "All three rows follow the intended bone.",
    "missing": "Only a non-deform bone and a trim group remain; no rows follow the bone.",
    "masked": "All rows have deform weights, but the modifier mask excludes the tip (row 2).",
    "conflicting": "Equal weights on two active bones with opposite translations cancel the lift; weight coverage alone does not identify the conflict.",
}
_REPORT = re.compile(
    r"Clipping or touching: (\d+) triangles\. Below clearance only: (\d+)\."
    r" Vertices without deform weights: (\d+)\.(.*?)"
    r"(?: Affected areas: (\d+)\. Use Next in Current Pose to locate them\.)?"
)


@dataclass(frozen=True)
class _Probe:
    name: str
    finding: str
    degrees: float = 0.0
    move: tuple[float, float, float] = (0, 0, 0)


def _remove(obj, bank):
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bank.remove(data)


@contextmanager
def _fixture(bounds, binding):
    context = bpy.context
    layer, settings = context.view_layer, context.scene.efit_props
    active, selected = layer.objects.active, tuple(context.selected_objects)
    previous = settings.body_obj, settings.clothing_obj, settings.fit_solver, settings.minimum_clearance

    def restore_context():
        settings.body_obj, settings.clothing_obj, settings.fit_solver, settings.minimum_clearance = previous
        for obj in selected:
            obj.select_set(True)
        layer.objects.active = active
        layer.update()

    with ExitStack() as cleanup:
        cleanup.callback(restore_context)
        (x0, y0, z0), (x1, y1, z1) = bounds
        rim = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        faces = [(3, 2, 1, 0), (4, 5, 6, 7)]
        faces.extend((i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4))
        body = _mesh("Pilot box", [(x, y, z) for z in (z0, z1) for x, y in rim], faces)
        cleanup.callback(_remove, body, bpy.data.meshes)
        cloth = _mesh("Pilot skinned panel", _PANEL, [(0, 1, 2)])
        cleanup.callback(_remove, cloth, bpy.data.meshes)
        for obj in selected:
            obj.select_set(False)
        bone = _bind(cloth)
        skin = cloth.modifiers[0]
        rig = skin.object
        cleanup.callback(_remove, rig, bpy.data.armatures)
        cleanup.callback(inspection.hide)
        control = rig.pose.bones["Control"]
        skin.use_vertex_groups = True
        skin.use_bone_envelopes = skin.use_deform_preserve_volume = False
        if binding == "missing":
            cloth.vertex_groups.remove(cloth.vertex_groups[bone.name])
        elif binding == "masked":
            cloth.vertex_groups["Trim"].remove([2])
            skin.vertex_group = "Trim"
        elif binding == "conflicting":
            control.bone.use_deform = True
        settings.body_obj, settings.clothing_obj = body, cloth
        settings.fit_solver, settings.minimum_clearance = "CLASSIC", _MARGIN
        layer.update()
        yield settings, cloth, body, skin, bone, control


def _world_point(point):
    return tuple(a + b for a, b in zip(ORIGIN, point))


def _world_rows(obj):
    return tuple(tuple(map(float, row)) for row in _world(obj))


def _reference(probe, binding):
    # The rest bones are coincident, aligned with +Y, with zero roll. The
    # expected world positions use scalar rigid motion and hand-set weights,
    # independent of the depsgraph and of Check Pose's contact implementation.
    theta = radians(probe.degrees)
    c, s = cos(theta), sin(theta)
    dx, dy, dz = probe.move
    rows = []
    for i, (x, y, z) in enumerate(_PANEL):
        moved = (c * x - s * y + dx, s * x + c * y + dy, z + dz)
        if binding == "missing" or (binding == "masked" and i == 2):
            target = (x, y, z)
        elif binding == "conflicting":
            target = tuple((a + b) / 2 for a, b in zip(moved, (x - dx, y - dy, z - dz)))
        else:
            target = moved
        rows.append(_world_point(target))
    return rows


def _signed_box_distance(row, lo, hi):
    # Signed nearest-face distance inside, Euclidean distance outside.
    delta = tuple(max(a - x, x - b) for x, a, b in zip(row, lo, hi))
    return hypot(*(max(0, d) for d in delta)) if max(delta) > 0 else max(delta)


def _triangle_witness(rows, lo, hi):
    # Convexity: a common separating slab bounds the whole triangle. Over
    # the lid the smallest vertex height is the closest point if above it;
    # a vertex strictly between the lid and base certifies inside contact.
    spans = [(min(axis), max(axis)) for axis in zip(*rows)]
    if any(a - high > _MARGIN or low - b > _MARGIN for (low, high), a, b in zip(spans, lo, hi)):
        return "clear"
    if all(a < low <= high < b for (low, high), a, b in zip(spans[:2], lo[:2], hi[:2])):
        gap = spans[2][0] - hi[2]
        if lo[2] < spans[2][0] < hi[2]:
            return "contact"
        if 0 < gap < _MARGIN:
            return "below clearance"
    return None


def _set_pose(probe, bone, control, binding):
    bone.rotation_euler.z = radians(probe.degrees)
    bone.location = probe.move
    control.location = tuple(-x for x in probe.move) if binding == "conflicting" else (0, 0, 0)
    bpy.context.view_layer.update()


def _observed(settings):
    # _report invokes the registered operator and captures the same production
    # execute path while checking scene and pose invariance on both calls.
    severity, message = _report(settings)
    match = _REPORT.fullmatch(message)
    if match is None:
        raise ValueError(f"Unexpected Check Pose report: {message}")
    contact, near, missing, symptoms, areas = match.groups()
    return {
        "contact_triangles": int(contact), "below_clearance_triangles": int(near),
        "missing_weight_vertices": int(missing), "affected_areas": int(areas) if areas else 0,
        "severity": ", ".join(sorted(severity)), "binding_symptoms": [symptoms.strip()] if symptoms.strip() else [],
    }


def _sample(settings, cloth, probe, binding, lo, hi):
    rows = _world_rows(cloth)
    valid = len(rows) == len(_PANEL) and all(isfinite(x) for row in rows for x in row)
    reference = _reference(probe, binding)
    error = max(dist(row, expected) for row, expected in zip(rows, reference)) if valid else None
    witness = _triangle_witness(rows, lo, hi) if valid else None
    contact, near = int(probe.finding == "contact"), int(probe.finding == "below clearance")
    missing = {"missing": 3, "masked": 1}.get(binding, 0)
    symptoms = ["No clothing group matches a deform bone."] if binding == "missing" else []
    expected = {
        "contact_triangles": contact, "below_clearance_triangles": near,
        "missing_weight_vertices": missing, "affected_areas": int(bool(contact or near or missing)),
        "severity": "WARNING" if contact or near or missing else "INFO", "binding_symptoms": symptoms,
    }
    failures = []
    try:
        observed = _observed(settings)
    except (AssertionError, RuntimeError, ValueError) as exc:
        observed = None
        failures.append(f"Check Pose: {str(exc) or 'operator did not finish'}")
    if observed is not None and observed != expected:
        failures.append("Check Pose counts, severity, or symptoms differ from the fixture expectation.")
    if error is None or error > _TOL:
        failures.append("Evaluated world positions differ from the analytic skinning reference.")
    if witness != probe.finding:
        failures.append("Analytic box witness does not support the expected triangle finding.")
    return {
        "sample": probe.name, "rotation_deg": probe.degrees, "translation_m": list(probe.move),
        "expected_box_relation": probe.finding, "observed_box_relation": witness,
        "signed_vertex_gaps_mm": [round(1000 * _signed_box_distance(row, lo, hi), 4) for row in rows] if valid else None,
        "max_world_position_error_mm": round(1000 * error, 6) if error is not None else None,
        "expected_findings": expected, "observed_findings": observed,
        "status": "fail" if failures else "pass", "failures": failures,
    }


def _rig_state(skin):
    rig = skin.object
    return (
        rig, rig.data, rig.matrix_basis.copy(), rig.data.pose_position,
        tuple((b.name, b.use_deform, b.matrix_local.copy()) for b in rig.data.bones),
        skin.use_vertex_groups, skin.use_bone_envelopes, skin.use_deform_preserve_volume,
        skin.vertex_group, skin.invert_vertex_group,
    )


def _pose_state(bone, control):
    return tuple((tuple(b.location), tuple(b.rotation_euler), b.matrix_basis.copy()) for b in (bone, control))


def _case(name, mechanics, bounds, probes, binding="correct"):
    lo, hi = map(_world_point, bounds)
    with _fixture(bounds, binding) as (settings, cloth, body, skin, bone, control):
        expected_box = set(product(*zip(lo, hi)))
        box_verified = set(_world_rows(body)) == expected_box
        _set_pose(probes[0], bone, control, binding)
        pose_before = _pose_state(bone, control)
        evaluated_before = _world_rows(cloth)
        contents_before = _contents(cloth), _contents(body)
        topology_before = tuple(tuple(p.vertices) for obj in (cloth, body) for p in obj.data.polygons)
        rig_before = _rig_state(skin)
        samples = []
        try:
            for probe in probes:
                _set_pose(probe, bone, control, binding)
                samples.append(_sample(settings, cloth, probe, binding, lo, hi))
        finally:
            for b, (location, rotation, _) in zip((bone, control), pose_before):
                b.location, b.rotation_euler = location, rotation
            bpy.context.view_layer.update()
        checks = {
            "evaluated_body_matches_world_box": box_verified and set(_world_rows(body)) == expected_box,
            "base_geometry_and_weights_unchanged": contents_before == (_contents(cloth), _contents(body))
            and topology_before == tuple(tuple(p.vertices) for obj in (cloth, body) for p in obj.data.polygons),
            "rig_and_modifier_binding_unchanged": rig_before == _rig_state(skin),
            "starting_pose_and_evaluated_positions_restored": pose_before == _pose_state(bone, control)
            and evaluated_before == _world_rows(cloth),
        }
    return {
        "case": name,
        "lineage": "Generated triangle, static closed axis-aligned box, and two coincident straight Blender bones; no imported or fitted assets.",
        "mechanics": mechanics, "binding_control": binding, "binding_symptom": _BINDINGS[binding],
        "minimum_gap_mm": 1000 * _MARGIN, "checks": checks, "samples": samples,
        "status": "pass" if all(checks.values()) and all(s["status"] == "pass" for s in samples) else "fail",
        "unsupported": ["Unsampled poses and continuous motion", "Anatomical rigs and real garments"],
    }


def run() -> list[dict]:
    """Measure the registered current-pose diagnostic; never apply a suggestion."""
    cases = [
        _case("elbow-hinge-endpoints-clear", "Synthetic planar hinge: rotate the off-axis panel through a narrow box.", _NARROW, (
            _Probe("start", "clear", -60), _Probe("early", "clear", -30),
            _Probe("interior", "contact"), _Probe("late", "clear", 30), _Probe("end", "clear", 60),
        )),
        _case("upper-body-mechanics", "Synthetic single-bone proxies for arm sweep, cuff movement, and trunk twist; not anatomy.", _LID, (
            _Probe("shoulder sweep and lift", "clear", 30, (1 / 8, 0, 1 / 16)),
            _Probe("wrist turn and cuff shift", "below clearance", 12, (0, 1 / 16, 9 / 256)),
            _Probe("torso twist and drop", "contact", -22.5, (0, 0, -1 / 32)),
        )),
        _case("lower-body-mechanics", "Synthetic single-bone proxies for leg sweep, hinge flexion, and ankle lowering; not anatomy.", _LID, (
            _Probe("hip sweep and lift", "clear", -45, (-1 / 8, 0, 3 / 32)),
            _Probe("knee hinge and shift", "below clearance", 55, (0, -1 / 16, 9 / 256)),
            _Probe("ankle turn and drop", "contact", -15, (0, 0, -1 / 64)),
        )),
    ]
    for binding in _BINDINGS:
        probes = (
            _Probe("start below lid", "contact"),
            _Probe("lift at constant angle", "clear" if binding == "correct" else "contact", move=(0, 0, 1 / 8)),
        )
        cases.append(_case(f"weight-control-{binding}", "Matched translation samples; vary only the clothing binding.", _LID, probes, binding))
    return cases
