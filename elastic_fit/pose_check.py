"""Check the current evaluated pose. Write corrective keys only on independent copies."""

from contextlib import ExitStack
from dataclasses import dataclass

from bpy.types import Operator
import numpy as np

from . import fit_session, geometry, inspection
from .constraints import DiagnosticGap, pose_rows_match
from .diagnostics import Area
from .state import EFIT_PREFIX
from .rings import ring_contacts


@dataclass(frozen=True)
class _Diagnosis:
    contact: int
    near: int
    missing: int | None
    symptoms: tuple[str, ...]
    geometry_id: str
    areas: tuple[Area, ...]


def _missing_weights(source, rigs, symptoms):
    groups = source.vertex_groups
    bindings = []
    for modifier in rigs:
        if not modifier.use_vertex_groups:
            continue
        bones = {bone.name for bone in modifier.object.data.bones if bone.use_deform}
        indices = {group.index for group in groups if group.name in bones}
        if indices:
            mask = groups.get(modifier.vertex_group) if modifier.vertex_group else None
            bindings.append((indices, mask.index if mask else None, modifier.invert_vertex_group))
    if not bindings:
        symptoms.append("No clothing group matches a deform bone.")
        return range(len(source.data.vertices))

    def weighted(vertex):
        weights = {g.group: g.weight for g in vertex.groups if g.weight > 0}
        for indices, mask, invert in bindings:
            if mask is not None:
                value = weights.get(mask, 0.0)
                if (value >= 1 if invert else value <= 0):
                    continue
            if not indices.isdisjoint(weights):
                return True
        return False

    return tuple(v.index for v in source.data.vertices if not weighted(v))


def _diagnose(cloth, body, gap):
    """Count evaluated triangles, but report weight gaps on the editable source vertices."""
    surface = geometry.body_surface(body)
    points, faces = geometry.world_geometry(cloth)
    assessment = gap.assess(surface, points, faces)
    findings = assessment.findings
    contact = sum(row.contact for row in findings)

    symptoms = [gap.warning] if gap.warning else []
    rigs = geometry.active_armatures(cloth)
    body_rigs = geometry.active_armatures(body)
    if not rigs:
        symptoms.append("The clothing has no active armature.")
    elif body_rigs and not {m.object for m in rigs}.intersection(m.object for m in body_rigs):
        symptoms.append("The clothing and body use different armatures.")
    if any(m.use_bone_envelopes for m in rigs):
        symptoms.append("Bone envelopes can also move vertices.")

    missing = None
    unbound = ()
    if any(m.use_vertex_groups for m in rigs):
        unbound = _missing_weights(cloth.original, rigs, symptoms)
        missing = len(unbound)
        if missing and not pose_rows_match(cloth):
            symptoms.append("Source weights cannot be mapped through these modifiers.")
            unbound = ()
    elif rigs:
        symptoms.append("The armature does not use vertex groups.")
    areas = gap.areas(points, faces, findings, missing_weights=unbound)
    result = _Diagnosis(contact, len(findings) - contact, missing, tuple(symptoms), assessment.geometry_id, areas)
    return result, points, faces


def _corrective(context, cloth, body, margin):
    source = cloth.original
    keys = source.data.shape_keys
    if keys is not None and (not keys.use_relative or cloth.show_only_shape_key):
        raise ValueError("Correctives need relative shape keys. Turn off Show Only Shape Key if it is on.")
    # Equal vertex counts alone do not rule out reordering by a modifier.
    if any(m.show_viewport and m.type != "ARMATURE" for m in cloth.modifiers) or len(cloth.data.vertices) != len(source.data.vertices):
        raise ValueError("Cannot map this pose to shape keys. Only Armature modifiers can be active on the clothing.")
    surface = geometry.body_surface(body)
    points, faces = geometry.world_geometry(cloth)
    settings = context.scene.efit_props
    links = []
    if settings.fit_mode == 'FULL' and settings.ring_group:
        links = ring_contacts(source, settings.ring_group, points, faces)
    target = surface.repair(points, faces, margin, linked=links)
    if np.array_equal(points, target):
        raise ValueError("The clothing already meets the minimum clearance in this pose.")
    # Linking the copy can invalidate the evaluated object's transform.
    delta = geometry.local_correction(cloth.matrix_world.to_3x3(), points, target)

    with ExitStack() as rollback:
        duplicate = geometry.stage_mesh(context, source, rollback, name=f"{source.name} Corrective")
        mesh = duplicate.data
        if mesh.shape_keys is None:
            # Even a mesh without keys can carry a pin. The new slider must
            # control the mix rather than always showing the active key.
            duplicate.show_only_shape_key = False
            duplicate.shape_key_add(name="Basis", from_mix=False)
        key = duplicate.shape_key_add(name=f"{EFIT_PREFIX}Pose", from_mix=False)
        key.relative_key = mesh.shape_keys.reference_key
        duplicate.active_shape_key_index = len(mesh.shape_keys.key_blocks) - 1
        key.value = 1.0
        geometry.set_corrective(context, duplicate, key, delta)

        # Singular skinning and nonlinear deformation can invalidate the inverse.
        # Verify the actual float32 result, including Blender's final tessellation.
        actual, final_faces = geometry.world_geometry(duplicate.evaluated_get(context.evaluated_depsgraph_get()))
        if not np.allclose(actual, target, atol=1e-6, rtol=0) or surface.check(actual, final_faces, margin):
            raise ValueError("The corrective did not reproduce the fitted pose. Check the clothing rig and scale.")
        rollback.pop_all()
    return duplicate.name, key.name


class _PoseOperation:
    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        if fit_session.has_live_preview():
            cls.poll_message_set("Apply or cancel Preview first.")
            return False
        if context.mode not in {"OBJECT", "POSE"}:
            cls.poll_message_set("Switch to Object Mode or Pose Mode.")
            return False
        return p.clothing_obj is not None and p.body_obj is not None and p.clothing_obj != p.body_obj

    def execute(self, context):
        p = context.scene.efit_props
        for obj in (p.clothing_obj, p.body_obj):
            if obj.type != "MESH" or not obj.visible_get(view_layer=context.view_layer):
                self.report({"WARNING"}, f"Show '{obj.name}' as a mesh in the active view layer first.")
                return {"CANCELLED"}
        graph = context.evaluated_depsgraph_get()
        try:
            self.run(context, p.clothing_obj.evaluated_get(graph), p.body_obj.evaluated_get(graph), p.minimum_clearance)
        except (ValueError, RuntimeError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class EFIT_OT_check_pose(_PoseOperation, Operator):
    bl_idname = "efit.check_pose"
    bl_label = "Check Pose"
    bl_description = "Check the current pose for body contact, clearance and missing deform weights without editing the meshes"

    def run(self, context, cloth, body, margin):
        gap = DiagnosticGap.for_pose(cloth, context.scene.efit_props, margin)
        inspection.hide()
        result, points, faces = _diagnose(cloth, body, gap)
        inspection.show_pose(context, result, points, faces)
        message = f"Clipping or touching: {result.contact} triangles. Below clearance only: {result.near}."
        if gap.group:
            message += f" Region Gap: {gap.group}. Corrective copies use Minimum Gap only."
        if result.missing is not None:
            message += f" Vertices without deform weights: {result.missing}."
        if result.symptoms:
            message += " " + " ".join(result.symptoms)
        if result.areas:
            message += f" Affected areas: {len(result.areas)}. Use Next in Current Pose to locate them."
        warning = result.contact or result.near or result.missing or result.symptoms
        self.report({"WARNING"} if warning else {"INFO"}, message)


class EFIT_OT_corrective(_PoseOperation, Operator):
    bl_idname = "efit.corrective"
    bl_label = "Create Corrective Copy"
    bl_description = "Add a relative shape key for this pose on a copy of the clothing. Keep the original keys and weights"
    bl_options = {"REGISTER", "UNDO"}

    def run(self, context, cloth, body, margin):
        name, key = _corrective(context, cloth, body, margin)
        self.report({"INFO"}, f"Created '{name}' with '{key}' at 1. Set the key to 0 for the original shape.")
