"""Object Mode tools for avatar meshes and rest transforms."""

from contextlib import ExitStack
from contextvars import ContextVar

import bmesh
import bpy
from bpy.props import EnumProperty
from bpy.types import Operator
from mathutils import Matrix
import numpy as np

from . import fit_session, geometry, saved_fit
from .avatar_pose import _BEND, _require_unlocked


# Blender returns CANCELLED without the operator report. An automation caller
# can collect exceptions for one synchronous invocation without scraping stdout.
operation_errors = ContextVar("ecf_operation_errors", default=None)


class InputConflict(ValueError):
    """A refusal before any scene or file changes, safe to correct and retry."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


class _AvatarOperation:
    @classmethod
    def poll(cls, context):
        if fit_session.has_live_preview():
            cls.poll_message_set("Apply or cancel Preview first.")
            return False
        if context.mode != "OBJECT":
            cls.poll_message_set("Switch to Object Mode first.")
            return False
        return True

    def execute(self, context):
        # File selectors and dialogs can stay open across a context change.
        if not self.poll(context):
            return {"CANCELLED"}
        try:
            message = self.run(context)
        except (OSError, ValueError, RuntimeError) as exc:
            errors = operation_errors.get()
            if errors is not None:
                errors.append(exc)
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, message)
        return {"FINISHED"}


def _require_local(obj):
    if obj.library or obj.override_library or (len(bpy.data.scenes) > 1 and len(obj.users_scene) > 1):
        raise ValueError(f"Make a local copy of '{obj.name}' in this scene first.")


def _require_editable(obj):
    _require_local(obj)
    data = obj.data
    if data.library or data.override_library or saved_fit.data_users(obj) > 1:
        raise ValueError(f"Make the data of '{obj.name}' local and single-user first.")
    if obj.type == "MESH" and saved_fit.can_restore(obj):
        raise ValueError(f"'{obj.name}' has a Saved fit. Use Remove Fit or edit a separate copy.")


def _custom_normals(mesh):
    if not mesh.has_custom_normals:
        return None
    normals = np.empty((len(mesh.loops), 3), dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", normals.ravel())
    return normals


def _reverse_corners(normals, face):
    # Blender keeps the first corner fixed when it reverses a polygon.
    start = face.loop_start + 1
    end = face.loop_start + face.loop_total
    normals[start:end] = normals[end - 1 : start - 1 : -1]


def _flip_all(mesh, normals, rollback):
    if normals is not None:
        for face in mesh.polygons:
            _reverse_corners(normals, face)
    mesh.flip_normals()
    rollback.callback(mesh.flip_normals)


def flip_faces(mesh, indices, rollback):
    """Reverse a planned set of faces; undo only the completed flips."""
    count = 0

    @rollback.callback
    def restore():
        for i in range(count):
            mesh.polygons[indices[i]].flip()

    for index in indices:
        mesh.polygons[index].flip()
        count += 1


def faces_to_flip(mesh):
    """Yield source polygons that need reversing, without rebuilding keys or attributes."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        for oriented in bm.faces:
            face = mesh.polygons[oriented.index]
            # Reversing a face keeps the first corner and changes the second.
            if oriented.verts[1].index != mesh.loops[face.loop_start + 1].vertex_index:
                yield face
    finally:
        bm.free()


class _NormalsOperation(_AvatarOperation):
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not any(obj.type == "MESH" for obj in context.selected_objects):
            cls.poll_message_set("Select at least one mesh.")
            return False
        return True

    def run(self, context):
        meshes = [obj for obj in context.selected_objects if obj.type == "MESH"]
        for obj in meshes:
            _require_editable(obj)
            if not obj.data.polygons:
                raise ValueError(f"'{obj.name}' has no faces. Deselect it first.")
        plans = {}
        for obj in meshes:
            mesh = obj.data
            indices = [face.index for face in faces_to_flip(mesh)] if self.outward else None
            if indices is None or indices:
                plans[mesh] = indices, _custom_normals(mesh)
        with ExitStack() as rollback:
            for mesh, (indices, normals) in plans.items():
                rollback.callback(mesh.update)
                if normals is not None:
                    rollback.callback(mesh.normals_split_custom_set, normals)
                    normals = normals.copy()
                if indices is None:
                    if normals is not None:
                        normals *= -1
                    _flip_all(mesh, normals, rollback)
                else:
                    if normals is not None:
                        for index in indices:
                            face = mesh.polygons[index]
                            _reverse_corners(normals, face)
                            normals[face.loop_start : face.loop_start + face.loop_total] *= -1
                    flip_faces(mesh, indices, rollback)
                if normals is not None:
                    mesh.normals_split_custom_set(normals)
                mesh.update()
            rollback.pop_all()
        return f"Updated normals on {len(meshes)} mesh objects."


class EFIT_OT_recalculate_normals(_NormalsOperation, Operator):
    bl_idname = "efit.recalculate_normals"
    bl_label = "Recalculate Outward"
    bl_description = "Recalculate face winding on each selected mesh so closed surfaces point outward"
    outward = True


class EFIT_OT_flip_normals(_NormalsOperation, Operator):
    bl_idname = "efit.flip_normals"
    bl_label = "Flip Normals"
    bl_description = "Reverse all faces and their normals on the selected meshes"
    outward = False


def _rigs(mesh):
    parent = mesh.parent
    while parent is not None:
        if parent.type == "ARMATURE":
            yield parent
            break
        parent = parent.parent
    for modifier in mesh.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            yield modifier.object


def _transform_targets(context, scope):
    scene = context.scene
    if scope == "ALL":
        targets = {obj for obj in scene.objects if obj.type in {"ARMATURE", "MESH"}}
        if not targets:
            raise ValueError("Add a mesh or armature to the scene first.")
        return targets
    active = context.active_object
    if active and active.type == "MESH":
        rigs = set(_rigs(active))
        active = next(iter(rigs)) if len(rigs) == 1 else None
    if not active or active.type != "ARMATURE" or active.name not in scene.objects:
        raise ValueError("Select an armature or a mesh with one armature, or choose All Models.")
    return {active} | {obj for obj in scene.objects if obj.type == "MESH" and active in _rigs(obj)}


def _posed(bone):
    return (
        not bone.matrix_basis.is_identity
        or any(getattr(bone, channel) for channel in _BEND)
        or bone.bbone_scalein[:] != (1, 1, 1)
        or bone.bbone_scaleout[:] != (1, 1, 1)
    )


def _require_static_keys(targets):
    # Even a mesh outside this rig can read a transform we are about to
    # clear. Key drivers live on separate IDs, not on the mesh objects.
    data = {obj.data for obj in targets}
    for keys in bpy.data.shape_keys:
        if not keys.animation_data:
            continue
        for curve in keys.animation_data.drivers:
            driver = curve.driver
            # A Python expression on a baked mesh can bypass its variables.
            if keys.user in data and driver.type == "SCRIPTED" and (driver.use_self or not driver.is_simple_expression):
                raise ValueError(f"Bake the scripted shape key driver on '{keys.user.name}' before applying transforms.")
            for variable in driver.variables:
                for target in variable.targets:
                    if variable.type == "SINGLE_PROP" and target.data_path.startswith('["'):
                        continue  # Ordinary custom-property sliders are unchanged.
                    if target.id in targets or target.id in data:
                        raise ValueError(f"'{keys.name}' reads '{target.id.name}'. Bake its shape key driver before applying transforms.")


def _require_static(obj):
    animation = obj.animation_data
    if obj.constraints or obj.rigid_body or (animation and (animation.action or animation.drivers or animation.nla_tracks)):
        raise ValueError(f"Remove animation, constraints and physics from '{obj.name}' before applying transforms.")
    if obj.type == "ARMATURE":
        if any(bone.constraints or _posed(bone) for bone in obj.pose.bones):
            raise ValueError(f"Reset the pose and remove bone constraints from '{obj.name}' first.")
        if not obj.matrix_world.is_identity:
            for bone in obj.data.bones:
                head = obj.matrix_world @ bone.head_local
                tail = obj.matrix_world @ bone.tail_local
                if not (tail - head).length > 1e-6:
                    raise ValueError(f"Applying transforms would shorten '{bone.name}' enough for Blender to discard it.")
    if obj.type == "MESH":
        if obj.data.shape_keys and not obj.matrix_world.is_identity:
            for key in obj.data.shape_keys.key_blocks:
                _require_unlocked(key)
        # A modifier can depend on local distances, the origin or another
        # target's frame. Baking only the base mesh cannot preserve that stack.
        for modifier in obj.modifiers:
            if modifier.type != "ARMATURE":
                raise ValueError(f"Apply or remove the '{modifier.name}' modifier on '{obj.name}' before applying transforms.")
    if not obj.matrix_world.to_3x3().determinant():
        raise ValueError(f"'{obj.name}' has a zero scale. Set a nonzero scale before applying transforms.")


def _parent_frame(obj):
    if obj.parent_type == "BONE":
        bone = obj.parent.data.bones.get(obj.parent_bone)
        if bone is None:
            raise ValueError(f"Set a valid parent bone for '{obj.name}' first.")
        if not bone.use_relative_parent:
            return bone.matrix_local @ Matrix.Translation((0, bone.length, 0))
    elif obj.parent_type != "OBJECT":
        raise ValueError(f"Switch '{obj.name}' to object parenting and keep its transform first.")
    return Matrix.Identity(4)


def _transform_mesh(mesh, world, rollback):
    # Keep the mesh and Key IDs intact. An inverse transform would accumulate
    # round-off and cannot restore the original float32 positions exactly.
    rollback.callback(mesh.update)
    normals = _custom_normals(mesh)
    if normals is not None:
        rollback.callback(mesh.normals_split_custom_set, normals)
        # Normals are row vectors here, so the inverse transpose acts on the right.
        normals = normals @ np.asarray(world.to_3x3().inverted(), dtype=np.float32)
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        np.divide(normals, lengths, out=normals, where=lengths != 0)
    rollback.callback(mesh.vertices.foreach_set, "co", geometry.coordinate_buffer(mesh.vertices))
    if mesh.shape_keys:
        for key in mesh.shape_keys.key_blocks:
            rollback.callback(key.data.foreach_set, "co", geometry.coordinate_buffer(key.data))
    mesh.transform(world, shape_keys=True)
    if world.is_negative:
        _flip_all(mesh, normals, rollback)
    if normals is not None:
        mesh.normals_split_custom_set(normals)
    mesh.update()


def _transform_armature(obj, world, rollback, scratch):
    # Blender exposes the rest bones as read-only in Object Mode. Only use
    # the backup on failure; a successful bake must keep the original ID.
    data = obj.data
    backup = data.copy()

    @scratch.callback
    def discard_unused():
        if obj.data != backup:
            bpy.data.armatures.remove(backup)

    data.transform(world)

    @rollback.callback
    def restore():
        name = data.name
        backup.use_fake_user = data.use_fake_user
        obj.data = backup
        bpy.data.armatures.remove(data, do_unlink=False)
        backup.name = name

    data.update_tag()


def _reset_channels(obj, rollback):
    # Keep the exact channels rather than decomposing a combined basis
    # matrix, which would lose the signs of scales and the original deltas.
    for name in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale",
                 "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale"):
        rollback.callback(setattr, obj, name, tuple(getattr(obj, name)))
    obj.delta_location = (0, 0, 0)
    obj.delta_rotation_euler = (0, 0, 0)
    obj.delta_rotation_quaternion = (1, 0, 0, 0)
    obj.delta_scale = (1, 1, 1)
    obj.matrix_basis = Matrix.Identity(4)


def _apply_transforms(context, targets):
    context.view_layer.update()
    worlds = {}
    inverses = {}
    for obj in targets:
        if obj.name not in context.view_layer.objects:
            raise ValueError(f"Include '{obj.name}' in the active view layer first.")
        _require_editable(obj)
        _require_static(obj)
        world = obj.matrix_world.copy()
        worlds[obj] = world
        if obj.parent in targets:
            _parent_frame(obj)  # Validate before the parent's rest frame changes.
            inverses[obj] = Matrix.Identity(4)
        elif obj.parent:
            # Leave a non-model parent (for example an import root) in place.
            inverses[obj] = obj.matrix_parent_inverse @ obj.matrix_basis @ world.inverted()

    _require_static_keys(targets)

    # Applying a parent must not move its other children, even outside selection.
    for child in bpy.data.objects:
        if child in targets:
            continue
        if child.parent in targets:
            _require_local(child)
            if child.name not in context.scene.objects:
                raise ValueError(f"'{child.name}' is parented in another scene. Make a separate rig copy first.")
            inverses[child] = worlds[child.parent] @ _parent_frame(child) @ child.matrix_parent_inverse
        if child.type == "MESH" and any(rig in targets for rig in _rigs(child)):
            raise ValueError(f"'{child.name}' uses this rig outside the scene. Make a separate rig copy first.")

    # Bake each original world matrix once. Finish the mesh writes before
    # changing any rest bones or object channels.
    with ExitStack() as scratch, ExitStack() as rollback:
        rollback.callback(context.view_layer.update)
        for obj, world in worlds.items():
            if obj.type == "MESH" and not world.is_identity:
                _transform_mesh(obj.data, world, rollback)
        for obj, world in worlds.items():
            if obj.type == "ARMATURE" and not world.is_identity:
                _transform_armature(obj, world, rollback, scratch)
            _reset_channels(obj, rollback)
        for obj, inverse in inverses.items():
            if obj.parent in targets and obj.parent_type == "BONE":
                inverse = _parent_frame(obj).inverted() @ inverse
            rollback.callback(setattr, obj, "matrix_parent_inverse", obj.matrix_parent_inverse.copy())
            obj.matrix_parent_inverse = inverse
        context.view_layer.update()
        rollback.pop_all()


class EFIT_OT_apply_transforms(_AvatarOperation, Operator):
    bl_idname = "efit.apply_transforms"
    bl_label = "Apply Transforms"
    bl_description = "Apply location, rotation and scale to rest bones, mesh vertices and shape keys"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="Apply To",
        items=(
            ("RIG", "Active Rig and Meshes", "Use the active armature or the armature of the active mesh"),
            ("ALL", "All Models", "Apply transforms to every mesh and armature in this scene"),
        ),
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def run(self, context):
        targets = _transform_targets(context, self.scope)
        _apply_transforms(context, targets)
        return f"Applied transforms to {len(targets)} objects."


CLASSES = (
    EFIT_OT_recalculate_normals,
    EFIT_OT_flip_normals,
    EFIT_OT_apply_transforms,
)


def draw(layout):
    layout.label(text="Use Object Mode.", icon="OBJECT_DATA")
    layout.operator("efit.recalculate_normals", text="Recalculate Normals Outward")
    layout.operator("efit.flip_normals")
    layout.operator("efit.apply_transforms")
