"""Pose an avatar and bake armature deformation into mesh and shape key coordinates."""

from contextlib import ExitStack

import bpy
from bpy.props import BoolProperty, StringProperty
from bpy.types import Operator
from mathutils import Matrix
import numpy as np

from . import fit_session, geometry, saved_fit
from .state import EFIT_PREFIX


_EYE_TEST = EFIT_PREFIX + "eye_test"


def _rig(obj):
    if obj.type == "ARMATURE":
        return obj
    if obj.type == "MESH":
        return obj.find_armature()
    return None


def _require_local(obj):
    for part in (obj, obj.data):
        if part.library or part.override_library:
            raise ValueError(f"Make '{obj.name}' and its data local first.")
    if saved_fit.data_users(obj) > 1 or len(obj.users_scene) > 1:
        raise ValueError(f"Make '{obj.name}' and its data single-user first.")


def _require_mesh(obj):
    _require_local(obj)
    if obj.mode != "OBJECT" or not obj.data.vertices:
        raise ValueError(f"Use a mesh with vertices in Object Mode for '{obj.name}'.")
    if fit_session.can_remove(obj):
        raise ValueError(f"Resolve the Saved fit on '{obj.name}' first. Use Remove Fit or save it as a shape key.")
    keys = obj.data.shape_keys
    if keys:
        if keys.library or keys.override_library:
            raise ValueError(f"Make the shape keys on '{obj.name}' local first.")
        for key in keys.key_blocks:
            if len(key.data) != len(obj.data.vertices):
                raise ValueError(f"Restore the vertex count of '{obj.name}' to match '{key.name}'.")


def _require_unlocked(key):
    if getattr(key, "lock_shape", False):
        raise ValueError(f"Unlock the shape key '{key.name}' first.")


def _check_name(obj, name):
    if not name or len(name.encode("utf-8")) > 63:
        raise ValueError("Use a nonempty key name of at most 63 UTF-8 bytes.")
    keys = obj.data.shape_keys
    if (keys and name in keys.key_blocks) or (not keys and name == "Basis"):
        raise ValueError(f"'{obj.name}' already uses the key name '{name}'. Choose another name.")


def _remember(rollback, owner, *attributes):
    # Restore in declaration order: slider limits must precede the old value.
    original = {}
    for attr in attributes:
        value = getattr(owner, attr)
        original[attr] = value if isinstance(value, (str, int, float)) else value[:]

    def restore():
        for attr, value in original.items():
            setattr(owner, attr, value)

    rollback.callback(restore)


def _snapshot(rollback, rows):
    original = geometry.coordinate_buffer(rows)
    rollback.callback(rows.foreach_set, "co", original)
    return original


def _update(obj):
    if obj.data.shape_keys:
        obj.data.shape_keys.update_tag()
    obj.data.update()


def _require_no_eye_test(rig):
    if any(_EYE_TEST in bone for bone in rig.pose.bones):
        raise ValueError("Use Reset Eye Test before resetting or applying the pose.")


def _require_fixed_mix(obj, rig):
    # Resetting a bone also moves bone-parented meshes and can drive
    # expression sliders. A mesh-local key cannot reproduce those changes.
    child = obj
    while child.parent:
        if child.parent == rig and child.parent_type == "BONE":
            raise ValueError(f"Use object parenting on '{child.name}' before saving the pose.")
        child = child.parent
    for owner in (obj, obj.data.shape_keys):
        if not owner or not owner.animation_data:
            continue
        for curve in owner.animation_data.drivers:
            for var in curve.driver.variables:
                for target in var.targets:
                    if target.id == rig and (target.bone_target or "pose.bones[" in target.data_path):
                        raise ValueError(f"Bake the pose driver on '{obj.name}' before saving the pose.")


def _bindings(context, rig, *, rest):
    if rig.data.pose_position != "POSE":
        raise ValueError("Switch the armature to Pose Position first.")
    if not rig.data.bones or not rig.matrix_world.to_3x3().determinant():
        raise ValueError("Use an armature with bones and nonzero scale.")
    # Reset clears pose channels, not the controls that can apply them again.
    if rig.constraints or any(bone.constraints for bone in rig.pose.bones):
        raise ValueError("Bake and remove armature and bone constraints before saving the pose.")
    for data in (rig, rig.data):
        animation = data.animation_data
        if animation and animation.drivers:
            raise ValueError("Remove armature drivers before saving the pose.")
        if rest and animation and (animation.action or animation.nla_tracks):
            raise ValueError("Remove armature animation before changing the rest pose.")
    if rest:
        _require_no_eye_test(rig)
        for bone in rig.pose.bones:
            if not bone.matrix.to_3x3().determinant():
                raise ValueError("Set nonzero scale on all pose bones first.")
            # Blender can drop or disconnect short bones when it commits
            # the new rest pose. Measure the posed endpoints in rig space.
            if not (bone.tail - bone.head).length > 1e-6:
                raise ValueError(f"Lengthen the posed bone '{bone.name}' to more than 0.000001 Blender units first.")
    bound = []
    for obj in bpy.data.objects:
        if rest and obj.parent == rig and obj.parent_type != "OBJECT":
            raise ValueError(f"Use object parenting on '{obj.name}' before changing the rest pose.")
        skins = [mod for mod in obj.modifiers if mod.type == "ARMATURE" and mod.object == rig]
        if not skins:
            continue
        if obj.type != "MESH" or obj.name not in context.scene.objects:
            raise ValueError(f"'{obj.name}' uses this armature. Use only meshes in the current scene.")
        _require_mesh(obj)
        _require_fixed_mix(obj, rig)
        skin = skins[0]
        if len(skins) != 1 or obj.modifiers[0] != skin:
            raise ValueError(f"Put one Armature modifier for this rig first on '{obj.name}'.")
        # A later rig can blend against the original coordinates, not the baked ones.
        if any(mod.type == "ARMATURE" and mod.use_multi_modifier for mod in obj.modifiers):
            raise ValueError(f"Turn off Multi Modifier on all Armature modifiers on '{obj.name}'.")
        if not skin.show_viewport or (rest and not skin.show_render):
            raise ValueError(f"Enable the Armature modifier on '{obj.name}' in the viewport and render.")
        if not obj.matrix_world.to_3x3().determinant():
            raise ValueError(f"Set nonzero scale on '{obj.name}' first.")
        keys = obj.data.shape_keys
        if keys and rest:
            # Each relative delta must see the same linear map as its reference.
            # Envelope and segmented-bone weights can depend on the key's coordinates.
            if skin.use_bone_envelopes or any(b.use_deform and (b.bbone_segments > 1 or b.use_envelope_multiply) for b in rig.data.bones):
                raise ValueError(f"Use vertex weights without envelopes or segmented bones to preserve the keys on '{obj.name}'.")
            if keys.animation_data and keys.animation_data.drivers:
                raise ValueError(f"Bake shape key drivers on '{obj.name}' before changing the rest pose.")
            for key in keys.key_blocks:
                _require_unlocked(key)
        elif keys and (not keys.use_relative or obj.show_only_shape_key):
            raise ValueError(f"Use relative shape keys on '{obj.name}' and turn off Show Only Shape Key.")
        bound.append((obj, skin.name))
    return bound


def _bake(context, obj, skin_name, *, rest):
    """Return posed coordinates and any raw key writes, with their rollback buffers."""
    with ExitStack() as cleanup:
        keys = obj.data.shape_keys
        # Only baking raw blocks edits the scratch mesh. Other evaluations read
        # the original mesh through an independent object and modifier stack.
        stage = geometry.stage_mesh(context, obj, cleanup, copy_data=bool(rest and keys))
        if rest and keys:
            stage.shape_key_clear()
        for mod in list(stage.modifiers):
            if mod.name != skin_name:
                stage.modifiers.remove(mod)
        stage.hide_viewport = False

        def evaluated():
            result = stage.evaluated_get(context.evaluated_depsgraph_get())
            if len(result.data.vertices) != len(obj.data.vertices):
                raise ValueError(f"The Armature modifier changed the vertex count on '{obj.name}'.")
            co = geometry.coordinate_buffer(result.data.vertices)
            if not np.isfinite(co).all():
                raise ValueError(f"Check bone scales and vertex weights on '{obj.name}'. The pose produced invalid coordinates.")
            return co

        if not keys:
            return evaluated(), ()
        if not rest:
            # Subtract the *same* expression mix without the skin. A new key at
            # one then reproduces the pose after reset, without doubling the mix.
            posed = evaluated()
            stage.modifiers.remove(stage.modifiers[skin_name])
            posed -= evaluated()
            posed += geometry.coordinate_buffer(keys.reference_key.data)
            if not np.isfinite(posed).all():
                raise ValueError(f"The pose on '{obj.name}' is too large to store as a shape key.")
            return posed, ()

        # Read raw blocks, not a slider mix: this also handles muted, masked,
        # absolute and chained keys without changing their metadata or values.
        blocks = []
        for key in keys.key_blocks:
            raw = geometry.coordinate_buffer(key.data)
            stage.data.vertices.foreach_set("co", raw)
            stage.data.update()
            blocks.append((key.data, raw, evaluated()))
        return blocks[0][2], blocks


def _restore_selection(context, active, selected):
    if context.mode == "POSE":
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in context.selected_objects:
        if obj not in selected:
            obj.select_set(False)
    for obj in selected:
        obj.select_set(True)
    context.view_layer.objects.active = active


def _enter_pose(context, rig, rollback):
    if context.mode == "OBJECT":
        selected = context.selected_objects
        rollback.callback(_restore_selection, context, context.active_object, selected)
        for obj in selected:
            if obj != rig:
                obj.select_set(False)
        rig.select_set(True)
        context.view_layer.objects.active = rig
        if bpy.ops.object.mode_set(mode="POSE") != {"FINISHED"}:
            raise ValueError(f"Cannot enter Pose Mode. Make '{rig.name}' selectable first.")


_ROTATION = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}
_BEND = ("bbone_curveinx", "bbone_curveinz", "bbone_curveoutx", "bbone_curveoutz", "bbone_rollin", "bbone_rollout", "bbone_easein", "bbone_easeout")


def _reset(rig, rollback):
    # An eye test keeps its own reset point.
    _require_no_eye_test(rig)
    identity = Matrix.Identity(4)
    for bone in rig.pose.bones:
        # Store the actual channels: decomposing matrix_basis can change Euler
        # angles and negative scales. B-Bones also deform outside matrix_basis.
        rotation = _ROTATION.get(bone.rotation_mode, "rotation_euler")
        _remember(rollback, bone, "location", rotation, "scale", *_BEND, "bbone_scalein", "bbone_scaleout")
        bone.matrix_basis = identity
        for channel in _BEND:
            setattr(bone, channel, 0.0)
        bone.bbone_scalein = bone.bbone_scaleout = (1.0, 1.0, 1.0)


class _AvatarOperation:
    modes = {"OBJECT", "POSE"}
    mesh_only = False

    @classmethod
    def _blocked(cls, context):
        if fit_session.has_live_preview():
            return "Apply or cancel Preview first."
        if context.mode not in cls.modes:
            return "Switch to " + ("Pose Mode." if cls.modes == {"POSE"} else "Object Mode.")
        obj = context.active_object
        if cls.mesh_only:
            if not (obj and obj.type == "MESH" and obj.data.shape_keys and len(obj.data.shape_keys.key_blocks) > 1):
                return "Select a mesh with a shape key other than Basis."
        elif not obj or not _rig(obj):
            return "Select an armature or a mesh bound to it."
        return None

    @classmethod
    def poll(cls, context):
        reason = cls._blocked(context)
        if reason:
            cls.poll_message_set(reason)
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        # The dialog may have stayed open through a mode or Preview change.
        reason = self._blocked(context)
        if reason:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        obj = context.active_object
        try:
            if self.mesh_only:
                _require_mesh(obj)
                self.run(context, obj)
            else:
                rig = _rig(obj)
                _require_local(rig)
                if not rig.visible_get(view_layer=context.view_layer) or rig.hide_select:
                    raise ValueError(f"Show '{rig.name}' and make it selectable in the active view layer first.")
                if context.mode == "POSE" and len(context.objects_in_mode) > 1:
                    raise ValueError("Use Pose Mode on one armature at a time.")
                context.view_layer.update()
                self.run(context, rig)
        except (ValueError, RuntimeError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class EFIT_OT_start_pose(_AvatarOperation, Operator):
    bl_idname = "efit.start_pose"
    bl_label = "Start Pose"
    bl_description = "Enter Pose Mode on the active armature or the rig of the active mesh"
    bl_options = {"REGISTER", "UNDO"}
    modes = {"OBJECT"}

    reset: BoolProperty(name="Reset Pose", description="Clear all bone transforms on entry. Turn off to keep the current pose", default=True)

    def run(self, context, rig):
        with ExitStack() as rollback:
            _enter_pose(context, rig, rollback)
            _remember(rollback, rig.data, "pose_position")
            rig.data.pose_position = "POSE"
            if self.reset:
                _reset(rig, rollback)
            rollback.pop_all()


class EFIT_OT_stop_pose(_AvatarOperation, Operator):
    bl_idname = "efit.stop_pose"
    bl_label = "Stop Pose"
    bl_description = "Leave Pose Mode and reset or keep the bone transforms"
    bl_options = {"REGISTER", "UNDO"}
    modes = {"POSE"}

    reset: BoolProperty(name="Reset Pose", description="Clear all bone transforms on exit. Turn off to keep the current pose", default=True)

    def run(self, context, rig):
        with ExitStack() as rollback:
            if self.reset:
                _reset(rig, rollback)
            if bpy.ops.object.mode_set(mode="OBJECT") != {"FINISHED"}:
                raise ValueError("Cannot leave Pose Mode. Make the armature active first.")
            rollback.pop_all()


class EFIT_OT_pose_to_shape_key(_AvatarOperation, Operator):
    bl_idname = "efit.pose_to_shape_key"
    bl_label = "Pose to Shape Key"
    bl_description = "Save the current pose on each bound mesh. Reset the pose before setting the new keys to 1"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Key Name", default="Pose")

    def run(self, context, rig):
        name = self.name.strip()
        bound = _bindings(context, rig, rest=False)
        if not bound:
            raise ValueError(f"Bind a mesh to '{rig.name}' with an Armature modifier first.")
        for obj, _ in bound:
            _check_name(obj, name)
        plans = [(obj, _bake(context, obj, skin, rest=False)[0]) for obj, skin in bound]
        with ExitStack() as rollback:
            for obj, coordinates in plans:
                rollback.callback(_update, obj)
                _remember(rollback, obj, "active_shape_key_index")
                if not obj.data.shape_keys:
                    basis = obj.shape_key_add(name="Basis", from_mix=False)
                    rollback.callback(obj.shape_key_remove, basis)
                key = obj.shape_key_add(name=name, from_mix=False)
                rollback.callback(obj.shape_key_remove, key)
                key.relative_key = obj.data.shape_keys.reference_key
                key.value = 0.0
                key.data.foreach_set("co", coordinates)
                _update(obj)
            rollback.pop_all()
        self.report({"INFO"}, f"Saved '{name}' on {len(bound)} meshes. Reset the pose before setting the key to 1.")


class EFIT_OT_pose_to_rest(_AvatarOperation, Operator):
    bl_idname = "efit.pose_to_rest"
    bl_label = "Pose to Rest Pose"
    bl_description = "Make this pose the rest pose and bake it into all bound meshes and their shape keys"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def run(self, context, rig):
        bound = _bindings(context, rig, rest=True)
        plans = [(obj, _bake(context, obj, skin, rest=True)) for obj, skin in bound]
        with ExitStack() as rollback:
            _enter_pose(context, rig, rollback)
            # Changing the rest bones is irreversible here. Do every fallible
            # mesh write first and keep its original bytes until Blender commits.
            for obj, (basis, blocks) in plans:
                rollback.callback(_update, obj)
                _snapshot(rollback, obj.data.vertices)
                obj.data.vertices.foreach_set("co", basis)
                for rows, original, posed in blocks:
                    rollback.callback(rows.foreach_set, "co", original)
                    rows.foreach_set("co", posed)
                _update(obj)
            if bpy.ops.pose.armature_apply(selected=False) != {"FINISHED"}:
                raise ValueError("Blender could not apply the pose. Make the armature editable first.")
            rollback.pop_all()
        try:
            finished = bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}
        except RuntimeError:
            finished = False
        if not finished:
            self.report({"WARNING"}, "Applied the rest pose. Switch to Object Mode manually.")
            return
        self.report({"INFO"}, f"Applied the rest pose to '{rig.name}' and {len(bound)} meshes.")


_REVERSE = " - Reverted"


class EFIT_OT_shape_key_to_basis(_AvatarOperation, Operator):
    bl_idname = "efit.shape_key_to_basis"
    bl_label = "Shape Key to Basis"
    bl_description = "Apply the active relative key at its current value (1 if zero). Keep a key that reverses the change"
    bl_options = {"REGISTER", "UNDO"}
    modes = {"OBJECT"}
    mesh_only = True

    key_name: StringProperty(name="Key Name", description="Leave blank to use the active shape key", default="", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def run(self, context, obj):
        keys = obj.data.shape_keys
        if not keys.use_relative:
            raise ValueError("Use relative shape keys to change Basis.")
        if _EYE_TEST in keys:
            raise ValueError("Use Reset Eye Test before changing Basis.")
        if keys.animation_data and (keys.animation_data.action or keys.animation_data.drivers or keys.animation_data.nla_tracks):
            raise ValueError("Remove shape key animation and drivers before changing Basis.")
        active = keys.key_blocks.get(self.key_name) if self.key_name else obj.active_shape_key
        if not active or active == keys.reference_key:
            raise ValueError(f"Choose a shape key other than Basis on '{obj.name}'.")
        name = active.name.removesuffix(_REVERSE) if active.name.endswith(_REVERSE) else active.name + _REVERSE
        _check_name(obj, name)
        # Every block below the active one must move with its reversed parent,
        # not with Basis. Walk the reference tree once, rejecting cycles.
        children = {}
        for key in keys.key_blocks:
            _require_unlocked(key)
            if key != keys.reference_key:
                children.setdefault(key.relative_key.name, []).append(key)
        order = [(keys.reference_key, False)]
        for key, reverse in order:
            order.extend((child, reverse or child == active) for child in children.get(key.name, ()))
        if len(order) != len(keys.key_blocks):
            raise ValueError("Fix circular shape key references. Each chain must end at Basis.")

        delta = geometry.coordinate_buffer(active.data)
        delta -= geometry.coordinate_buffer(active.relative_key.data)
        value = active.value or 1.0
        group = obj.vertex_groups.get(active.vertex_group)
        # Keep the reverse key's mask. Its new raw delta is -value * delta;
        # every other relative delta stays unchanged, including indirect children.
        if group:
            index = group.index
            weights = np.fromiter((next((g.weight for g in v.groups if g.group == index), 0.0) for v in obj.data.vertices), dtype=np.float32, count=len(obj.data.vertices))
            weights *= value
            shift = (delta.reshape(-1, 3) * weights[:, None]).ravel()
            reverse_shift = shift - (1.0 + value) * delta
        else:
            shift = value * delta
            reverse_shift = -delta
        co = delta  # Reuse the delta buffer now that both shifts are known.
        with ExitStack() as rollback:
            rollback.callback(_update, obj)
            for key, reverse in order:
                original = _snapshot(rollback, key.data)
                np.add(original, reverse_shift if reverse else shift, out=co)
                if not np.isfinite(co).all():
                    raise ValueError(f"Check the coordinates and value of '{key.name}' before changing Basis.")
                key.data.foreach_set("co", co)
                if key == keys.reference_key:
                    _snapshot(rollback, obj.data.vertices)
                    obj.data.vertices.foreach_set("co", co)
            _remember(rollback, obj, "active_shape_key_index", "show_only_shape_key")
            _remember(rollback, active, "name", "slider_min", "slider_max", "value", "mute")
            obj.active_shape_key_index = keys.key_blocks.find(active.name)
            active.name = name
            active.slider_min, active.slider_max = 0.0, 1.0
            active.value = 0.0
            active.mute = False
            obj.show_only_shape_key = False
            _update(obj)
            rollback.pop_all()
        self.report({"INFO"}, f"Set '{name}' to 1 to reverse the change to Basis.")


CLASSES = (EFIT_OT_start_pose, EFIT_OT_stop_pose, EFIT_OT_pose_to_shape_key, EFIT_OT_pose_to_rest, EFIT_OT_shape_key_to_basis)


def draw(box):
    box.label(text="Select a rig or bound mesh.", icon="POSE_HLT")
    row = box.row(align=True)
    row.operator("efit.start_pose")
    row.operator("efit.stop_pose")
    box.operator("efit.pose_to_shape_key")
    box.operator("efit.pose_to_rest")
    box.operator("efit.shape_key_to_basis")
