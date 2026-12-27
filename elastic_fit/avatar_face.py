"""Build and test eye tracking and bake relative expressions for lip sync."""

from contextlib import ExitStack
from math import isfinite, radians

import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty
from bpy.types import Operator
from mathutils import Euler, Vector
import numpy as np

from .avatar_bones import _edit
from .avatar_mesh import _AvatarOperation, _posed
from .avatar_pose import _EYE_TEST, _check_name, _remember, _require_local, _require_mesh, _update
from .geometry import coordinate_buffer
from .state import EFIT_PREFIX


# CATS 0.19.0 lip-sync target amplitudes, in A, OH, CH order. The small
# nonzero offsets distinguish closed-mouth targets from the reference shape.
_VISEMES = {
    "sil": (0.0002, 0, 0.0002),
    "pp": (0.0004, 0.0004, 0),
    "ff": (0.2, 0, 0.4),
    "th": (0.4, 0.15, 0),
    "dd": (0.3, 0, 0.7),
    "kk": (0.7, 0, 0.4),
    "ch": (0, 0, 0.9996),
    "ss": (0, 0, 0.8),
    "nn": (0.2, 0, 0.7),
    "rr": (0, 0.3, 0.5),
    "aa": (0.9998, 0, 0),
    "e": (0, 0.3, 0.7),
    "ih": (0.5, 0, 0.2),
    "oh": (0.2, 0.8, 0),
    "ou": (0, 0.9994, 0),
}
_EYES = ("LeftEye", "RightEye")
_LIDS = ("blink_left", "blink_right", "lowerlid_left", "lowerlid_right")
_SOURCE = EFIT_PREFIX + "eye_source"
_MOVEMENT = EFIT_PREFIX + "eye_movement"
_BLINK = EFIT_PREFIX + "eye_lids"


def _members(obj, name):
    group = obj.vertex_groups.get(name)
    if not group:
        raise ValueError(f"Create the vertex group '{name}' on '{obj.name}' first.")
    index = group.index
    for vertex in obj.data.vertices:
        for item in vertex.groups:
            if item.group == index:
                if not 0 <= item.weight <= 1:
                    raise ValueError(f"Fix invalid weights in '{name}'.")
                if item.weight:
                    yield vertex.index, item.weight
                break


def _delta(obj, name, basis, *, allow_basis):
    keys = obj.data.shape_keys
    key = keys.key_blocks.get(name)
    if not key or (not allow_basis and key == keys.reference_key):
        raise ValueError(f"Choose an expression on '{obj.name}' for '{name}'.")
    if key == keys.reference_key:
        return None
    relative = key.relative_key
    if not relative or relative == key:
        raise ValueError(f"Choose a different reference key for '{name}'.")
    delta = coordinate_buffer(key.data, dtype=np.float64)
    delta -= basis if relative == keys.reference_key else coordinate_buffer(relative.data)
    if key.vertex_group:
        weights = np.zeros(len(obj.data.vertices), dtype=np.float32)
        for index, weight in _members(obj, key.vertex_group):
            weights[index] = weight
        delta.reshape(-1, 3)[:] *= weights[:, None]
    return delta


def _expressions(obj, recipes, rollback, *, allow_basis=False):
    keys = obj.data.shape_keys
    if not keys or not keys.use_relative:
        raise ValueError("Select a mesh with relative shape keys.")
    for name in recipes:
        _check_name(obj, name)
    basis = coordinate_buffer(keys.reference_key.data)
    sources = dict.fromkeys(source for terms in recipes.values() for source, _ in terms)
    deltas = {source: _delta(obj, source, basis, allow_basis=allow_basis) for source in sources}
    # Work from raw blocks, never the live slider mix. Reuse the same buffers
    # for each output instead of staging an entire second set of shape keys.
    mix = np.empty(len(basis), dtype=np.float64)
    scaled = np.empty_like(mix)
    output = np.empty_like(basis)
    rollback.callback(_update, obj)
    _remember(rollback, obj, "active_shape_key_index")
    for name, terms in recipes.items():
        mix[:] = basis
        for source, weight in terms:
            delta = deltas[source]
            if delta is not None:
                np.multiply(delta, weight, out=scaled)
                mix += scaled
        output[:] = mix
        if not np.isfinite(output).all():
            raise ValueError(f"Check the source coordinates and intensity for '{name}'.")
        key = obj.shape_key_add(name=name, from_mix=False)
        if not key:
            raise ValueError(f"Blender could not add '{name}'.")
        rollback.callback(obj.shape_key_remove, key)
        if key.name != name or len(key.data) != len(obj.data.vertices):
            raise ValueError(f"Blender could not create the shape key '{name}'.")
        key.relative_key = keys.reference_key
        key.value = 0
        key.data.foreach_set("co", output)
    _update(obj)


def _key_fields(layout, op, obj, fields):
    keys = obj.data.shape_keys
    if keys:
        for field in fields:
            layout.prop_search(op, field, keys, "key_blocks")
    else:
        layout.label(text="Select a mesh with relative shape keys.", icon="INFO")


class _FaceOperation(_AvatarOperation):
    bl_options = {"REGISTER", "UNDO"}
    _allow_rig = False

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        obj = context.active_object
        if obj and (obj.type == "MESH" or (cls._allow_rig and obj.type == "ARMATURE")):
            return True
        cls.poll_message_set("Select the face mesh or its armature." if cls._allow_rig else "Select the face mesh first.")
        return False

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def run(self, context):
        obj = context.active_object
        if obj.type == "MESH":
            _require_mesh(obj)
        context.view_layer.update()
        with ExitStack() as rollback:
            message = self.apply(context, obj, rollback)
            rollback.pop_all()
        return message


class EFIT_OT_create_visemes(_FaceOperation, Operator):
    bl_idname = "efit.create_visemes"
    bl_label = "Create Visemes"
    bl_description = "Add 15 lip sync shape keys from the A, OH and CH mouth shapes"

    mouth_a: StringProperty(name="A", default="A")
    mouth_oh: StringProperty(name="OH", default="OH")
    mouth_ch: StringProperty(name="CH", default="CH")
    intensity: FloatProperty(name="Intensity", default=1, min=0.01, max=10, soft_max=2)

    def draw(self, context):
        _key_fields(self.layout, self, context.active_object, ("mouth_a", "mouth_oh", "mouth_ch"))
        self.layout.prop(self, "intensity")

    def apply(self, context, obj, rollback):
        sources = self.mouth_a, self.mouth_oh, self.mouth_ch
        recipes = {
            "vrc.v_" + name: [(source, weight * self.intensity) for source, weight in zip(sources, weights) if weight]
            for name, weights in _VISEMES.items()
        }
        _expressions(obj, recipes, rollback)
        return f"Added 15 visemes to '{obj.name}'."


def _require_static(data):
    animation = data.animation_data
    if animation and (animation.action or animation.drivers or animation.nla_tracks):
        raise ValueError(f"Bake or remove animation and drivers on '{data.name}' first.")


def _face_rig(obj):
    skins = [m for m in obj.modifiers if m.type == "ARMATURE"]
    if len(skins) != 1 or not skins[0].object or skins[0] != obj.modifiers[0]:
        raise ValueError("Put one Armature modifier first on the face mesh.")
    skin = skins[0]
    if (not skin.show_viewport or not skin.show_render or not skin.use_vertex_groups or skin.vertex_group
            or skin.use_bone_envelopes or skin.use_multi_modifier):
        raise ValueError("Enable the Armature modifier and use vertex groups without a mask, envelopes or Multi Modifier.")
    if not obj.matrix_world.to_3x3().determinant():
        raise ValueError("Use nonzero scale on the face.")
    return skin.object


def _eye_rig(context, obj, *, editing):
    rig = obj if obj.type == "ARMATURE" else _face_rig(obj)
    _require_local(rig)
    _require_static(rig)
    _require_static(rig.data)
    if rig.data.pose_position != "POSE" or rig.mode != "OBJECT":
        raise ValueError("Use Pose Position on the armature in Object Mode.")
    if not rig.matrix_world.to_3x3().determinant():
        raise ValueError("Use nonzero scale on the armature.")
    if editing:
        if not rig.visible_get(view_layer=context.view_layer) or rig.hide_select:
            raise ValueError(f"Show '{rig.name}' and make it selectable first.")
        # Blender discards even unrelated tiny bones on leaving Edit Mode.
        if any(not bone.length > 1e-6 for bone in rig.data.bones):
            raise ValueError("Lengthen bones of 0.000001 units or less before editing the armature.")
    return rig


def _restore_bones(context, rig, original):
    if not original:
        return
    with _edit(context, rig) as bones:
        for name, state in original.items():
            if state is not None:
                bone = bones[name]
                bone.head, bone.tail, bone.roll = state
            elif name in bones:
                bones.remove(bones[name])


def _eye_center(obj, members, to_rig):
    keys = obj.data.shape_keys
    vertices = keys.reference_key.data if keys else obj.data.vertices
    center = Vector()
    total = 0.0
    for index, weight in members:
        center += vertices[index].co * weight
        total += weight
    if not total:
        raise ValueError("Assign positive weights to each eye group first.")
    return to_rig @ (center / total)


def _place_eyes(context, obj, rig, sources, speed, rollback, *, parent=None):
    creating = parent is not None
    to_rig = rig.matrix_world.inverted() @ obj.matrix_world
    pivots = {}
    for name, source in zip(_EYES, sources):
        if source not in rig.data.bones:
            raise ValueError(f"Choose an existing eye bone instead of '{source}'.")
        members = _members(obj, source if creating else name)
        center = _eye_center(obj, members, to_rig)
        pivot = center.lerp(rig.data.bones[source].head_local, speed)
        if not all(map(isfinite, pivot)):
            raise ValueError(f"Fix the positions and weights for '{source}'.")
        pivots[name] = pivot

    original = {}
    rollback.callback(_restore_bones, context, rig, original)
    with _edit(context, rig) as bones:
        for name, pivot in pivots.items():
            reference = bones[parent] if creating else bones[name]
            direction = reference.tail - reference.head
            if creating:
                direction *= 0.3
            # Test the rounded positions *before* moving a real bone. A large
            # translation can collapse head and tail to the same float32 point.
            tail = pivot + direction
            if not all(map(isfinite, tail)) or not (tail - pivot).length > 1e-6:
                raise ValueError(f"Cannot place '{name}'. Use a longer bone or move the rig closer to its origin.")
            if creating:
                bone = bones.new(name)
                original[bone.name] = None
                bone.parent = reference
                bone.roll = reference.roll
            else:
                bone = reference
                original[name] = bone.head[:], bone.tail[:], bone.roll
            bone.head = pivot
            bone.tail = tail
    for name in _EYES:
        if name not in rig.data.bones:
            raise ValueError(f"Blender could not keep '{name}'.")


def _create_eyes(context, obj, op, rollback):
    rig = _eye_rig(context, obj, editing=True)
    sources = op.eye_left, op.eye_right
    if op.head not in rig.data.bones or len({op.head, *sources}) != 3:
        raise ValueError("Choose a head bone and two distinct eye bones.")
    if _MOVEMENT in obj:
        raise ValueError("This mesh already has eye movement. Use Adjust Eye Movement to move the pivots.")
    if any(name in rig.data.bones or name in obj.vertex_groups for name in _EYES):
        raise ValueError("The rig or mesh already uses LeftEye or RightEye. Rename the existing bones and groups first.")
    if any(bone.constraints or _posed(bone) for bone in rig.pose.bones):
        raise ValueError("Reset the pose and remove bone constraints before creating eye movement.")
    # Keep the original groups for masks, but transfer deformation to the new
    # bones only once. Turning off a source bone must not affect another skin.
    for other in bpy.data.objects:
        if other == obj:
            continue
        for skin in other.modifiers:
            if skin.type == "ARMATURE" and skin.object == rig:
                if skin.use_bone_envelopes or any(name in other.vertex_groups for name in (*sources, *_EYES)):
                    raise ValueError(f"'{other.name}' uses this rig for its eyes. Join the eye meshes first.")
    _place_eyes(context, obj, rig, sources, op.movement_speed, rollback, parent=op.head)
    groups = obj.vertex_groups
    active = groups.active_index
    rollback.callback(setattr, groups, "active_index", active)
    for name, source in zip(_EYES, sources):
        old = rig.data.bones[source]
        _remember(rollback, old, "use_deform")
        old.use_deform = False
        eye = rig.data.bones[name]
        eye.use_deform = True
        eye[_SOURCE] = source
        group = groups.new(name=name)
        rollback.callback(groups.remove, group)
        if group.name != name:
            raise ValueError(f"Blender could not create the group '{name}'.")
        for index, weight in _members(obj, source):
            group.add([index], weight, "REPLACE")
    groups.active_index = active
    obj[_MOVEMENT] = True
    rollback.callback(obj.__delitem__, _MOVEMENT)


def _speed():
    return FloatProperty(name="Movement speed", description="0 places each pivot at the weighted center. 1 uses the original eye bone",
                         default=0.5, min=0, max=2)


class EFIT_OT_create_eye_tracking(_FaceOperation, Operator):
    bl_idname = "efit.create_eye_tracking"
    bl_label = "Create Eye Tracking"
    bl_description = "Add eye bones, blink and lower lid keys to the active face mesh"

    movement: BoolProperty(name="Eye movement", default=True)
    head: StringProperty(name="Head", default="Head")
    eye_left: StringProperty(name="Left eye", default="Eye.L")
    eye_right: StringProperty(name="Right eye", default="Eye.R")
    movement_speed: _speed()
    blinking: BoolProperty(name="Blinking", default=True)
    blink_left: StringProperty(name="Left blink", default="Blink.L")
    blink_right: StringProperty(name="Right blink", default="Blink.R")
    lowerlid_left: StringProperty(name="Left lower lid", default="LowerLid.L")
    lowerlid_right: StringProperty(name="Right lower lid", default="LowerLid.R")

    def draw(self, context):
        obj = context.active_object
        self.layout.prop(self, "movement")
        if self.movement:
            rig = obj.find_armature()
            if rig:
                for field in ("head", "eye_left", "eye_right"):
                    self.layout.prop_search(self, field, rig.data, "bones")
                self.layout.prop(self, "movement_speed")
                self.layout.label(text="New bones take over the eye weights.")
            else:
                self.layout.label(text="Bind the face to an armature first.", icon="INFO")
        self.layout.prop(self, "blinking")
        if self.blinking:
            _key_fields(self.layout, self, obj, _LIDS)
            self.layout.label(text="Choose Basis for a neutral lid.")

    def apply(self, context, obj, rollback):
        if not (self.movement or self.blinking):
            raise ValueError("Enable eye movement, blinking or both.")
        if self.blinking:
            keys = obj.data.shape_keys
            if keys and _BLINK in keys:
                raise ValueError("This mesh already has eye tracking keys.")
            recipes = {"vrc." + lid: [(getattr(self, lid), 1)] for lid in _LIDS}
            _expressions(obj, recipes, rollback, allow_basis=True)
            keys[_BLINK] = True
            rollback.callback(keys.__delitem__, _BLINK)
        if self.movement:
            _create_eyes(context, obj, self, rollback)
        return f"Created eye tracking on '{obj.name}'."


def _tracking_rig(context, obj, *, editing):
    rig = _eye_rig(context, obj, editing=editing)
    for name in _EYES:
        bone = rig.data.bones.get(name)
        if not bone or _SOURCE not in bone or (obj != rig and name not in obj.vertex_groups):
            raise ValueError("Create eye movement on the face mesh first.")
        pose = rig.pose.bones[name]
        if pose.constraints or pose.rotation_mode != "QUATERNION" or not bone.use_deform:
            raise ValueError(f"Use quaternion rotation and deformation without constraints on '{name}'.")
        if editing and (bone.children or bone.use_connect or _EYE_TEST in pose or not pose.matrix_basis.is_identity):
            raise ValueError("Reset the eye test and use unconnected eye bones without children before adjusting pivots.")
    return rig


class EFIT_OT_adjust_eyes(_FaceOperation, Operator):
    bl_idname = "efit.adjust_eyes"
    bl_label = "Adjust Eye Movement"
    bl_description = "Reposition the eye pivots between the painted centers and the original eye bones"

    movement_speed: _speed()

    def apply(self, context, obj, rollback):
        rig = _tracking_rig(context, obj, editing=True)
        sources = [rig.data.bones[name][_SOURCE] for name in _EYES]
        _place_eyes(context, obj, rig, sources, self.movement_speed, rollback)
        return f"Adjusted the eye pivots on '{rig.name}'."


def _test_values(owner, current, target, rollback):
    # Keep the starting pose in the file, not in process-global RNA pointers.
    # This also allows a test to be reset after Undo, a save or a CLI restart.
    if target is not None:
        if _EYE_TEST not in owner:
            owner[_EYE_TEST] = current
            rollback.callback(owner.__delitem__, _EYE_TEST)
        return target
    if _EYE_TEST not in owner:
        return None
    saved = owner[_EYE_TEST]
    if not hasattr(saved, "to_list") or len(saved) != len(current) or not all(map(isfinite, saved)):
        raise ValueError("The stored eye test values are invalid. Undo the changes to the eye test.")
    original = saved.to_list()
    rollback.callback(owner.__setitem__, _EYE_TEST, original)
    del owner[_EYE_TEST]
    return original


def _test_eyes(context, obj, op, rollback):
    tested = False
    rig_only = obj.type == "ARMATURE"
    keys = None if rig_only else obj.data.shape_keys
    if op:
        if not all(map(isfinite, (op.yaw, op.pitch, op.iris_height, op.blink, op.lowerlid))):
            raise ValueError("Use finite numbers for the eye test.")
        if (op.yaw or op.pitch or op.iris_height) and not obj.get(_MOVEMENT):
            raise ValueError("Create eye movement on this mesh first.")
        if (op.blink or op.lowerlid) and not (keys and keys.get(_BLINK)):
            raise ValueError("Create blinking on this mesh first.")
    if keys and keys.get(_BLINK):
        _require_static(keys)
        lids = [keys.key_blocks.get("vrc." + lid) for lid in _LIDS]
        if (not keys.use_relative or obj.show_only_shape_key or not all(lids)
                or any(key.mute or key.slider_min > 0 or key.slider_max < 1 for key in lids)):
            raise ValueError("Enable all four relative lid keys with a 0 to 1 range. Turn off Show Only Shape Key.")
        target = [op.blink, op.blink, op.lowerlid, op.lowerlid] if op else None
        values = _test_values(keys, [key.value for key in lids], target, rollback)
        if values is not None:
            for key, value in zip(lids, values):
                if not key.slider_min <= value <= key.slider_max:
                    raise ValueError(f"Expand the slider range for '{key.name}' to restore its starting value.")
                _remember(rollback, key, "value")
                key.value = value
            tested = True
    if rig_only or obj.get(_MOVEMENT):
        rig = _tracking_rig(context, obj, editing=False)
        poses = [rig.pose.bones[name] for name in _EYES]
        if (_EYE_TEST in poses[0]) != (_EYE_TEST in poses[1]):
            raise ValueError("One eye has no saved pose. Undo the changes to the eye test.")
        rotation = Euler((radians(op.pitch), radians(op.yaw), 0)).to_quaternion() if op else None
        for pose in poses:
            target = [*rotation, op.iris_height] if op else None
            values = _test_values(pose, [*pose.rotation_quaternion, pose.location.y], target, rollback)
            if values is not None:
                _remember(rollback, pose, "rotation_quaternion", "location")
                pose.rotation_quaternion = values[:4]
                pose.location.y = values[4]
                tested = True
    if not tested:
        raise ValueError("Create eye tracking on this mesh first." if op else "No eye test is active on this object.")


class EFIT_OT_test_eye_tracking(_FaceOperation, Operator):
    bl_idname = "efit.test_eye_tracking"
    bl_label = "Test Eye Tracking"
    bl_description = "Try eye rotation, iris height and eyelid shapes. Use Reset Eye Test to restore the starting values"

    yaw: FloatProperty(name="Horizontal (degrees)", min=-90, max=90, soft_min=-30, soft_max=30)
    pitch: FloatProperty(name="Vertical (degrees)", min=-90, max=90, soft_min=-30, soft_max=30)
    iris_height: FloatProperty(name="Iris height", description="Offset along each eye bone in armature units", soft_min=-0.01, soft_max=0.01, precision=4)
    blink: FloatProperty(name="Blink", min=0, max=1)
    lowerlid: FloatProperty(name="Lower lid", min=0, max=1)

    def draw(self, context):
        obj = context.active_object
        if obj.get(_MOVEMENT):
            for field in ("yaw", "pitch", "iris_height"):
                self.layout.prop(self, field)
        if obj.data.shape_keys and obj.data.shape_keys.get(_BLINK):
            self.layout.prop(self, "blink", slider=True)
            self.layout.prop(self, "lowerlid", slider=True)
        self.layout.label(text="Use Adjust Last Operation to tune the test.")

    def apply(self, context, obj, rollback):
        _test_eyes(context, obj, self, rollback)
        return "Use Reset Eye Test to restore the starting pose and lid values."


class EFIT_OT_reset_eye_tracking(_FaceOperation, Operator):
    bl_idname = "efit.reset_eye_tracking"
    bl_label = "Reset Eye Test"
    bl_description = "Restore eye rotations, iris heights and lid values. If you deleted the face mesh, select its armature"
    _allow_rig = True

    def invoke(self, context, event):
        return self.execute(context)

    def apply(self, context, obj, rollback):
        if obj.type == "ARMATURE":
            # A hidden or excluded face still owns its lid values.
            for face in bpy.data.objects:
                if face.type == "MESH" and face.get(_MOVEMENT) and any(
                    mod.type == "ARMATURE" and mod.object == obj for mod in face.modifiers
                ):
                    raise ValueError(f"Select '{face.name}' to reset the eye test on the face and armature together.")
        _test_eyes(context, obj, None, rollback)
        return f"Restored the eye settings on '{obj.name}'."


CLASSES = (EFIT_OT_create_visemes, EFIT_OT_create_eye_tracking, EFIT_OT_adjust_eyes, EFIT_OT_test_eye_tracking, EFIT_OT_reset_eye_tracking)


def draw(box):
    box.label(text="Select the rigged face mesh.", icon="MESH_DATA")
    box.operator("efit.create_eye_tracking")
    box.operator("efit.adjust_eyes")
    row = box.row(align=True)
    row.operator("efit.test_eye_tracking", text="Test Eyes")
    row.operator("efit.reset_eye_tracking", text="Reset Eye Test")
    box.operator("efit.create_visemes")
