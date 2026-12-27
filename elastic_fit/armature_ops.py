from contextlib import ExitStack

import bpy
from bpy.types import Operator

from .avatar_bones import _edit, _masks, _require_static
from .avatar_mesh import InputConflict, _AvatarOperation, _require_editable, _require_local


def _bone_names(rig):
    names = {bone.name.lower(): bone.name for bone in rig.data.bones}
    if len(names) != len(rig.data.bones):
        raise ValueError(f"Rename bones that differ only in capitalization on '{rig.name}'.")
    return names


def _ancestors(obj):
    while obj.parent:
        obj = obj.parent
        yield obj


def _align(context, donor, base, bound, rollback):
    roots = {b.name.lower(): b for b in base.data.bones if not b.parent}
    source = next((b for b in donor.data.bones if not b.parent and b.name.lower() in roots), None)
    if source is None:
        return False
    target = roots[source.name.lower()]
    delta = base.matrix_world @ target.head_local - donor.matrix_world @ source.head_local
    # Translate the topmost owners only. A nested skin follows its parent,
    # and object.location is in the frame *after* the parent inverse.
    moving = {donor, *bound}
    if any(parent in moving for parent in _ancestors(base)):
        raise ValueError("Unparent the base armature from the objects being aligned first.")
    for obj in moving:
        if any(parent in moving for parent in _ancestors(obj)):
            continue
        shift = delta
        if obj.parent:
            if obj.parent_type not in {"OBJECT", "ARMATURE"}:
                raise ValueError(f"Use object parenting on '{obj.name}' before aligning.")
            frame = obj.parent.matrix_world @ obj.matrix_parent_inverse
            shift = frame.to_3x3().inverted() @ delta
        rollback.callback(setattr, obj, "location", obj.location.copy())
        obj.location += shift
    context.view_layer.update()
    return True


def _add_bones(context, base, donor, names, rollback):
    transform = base.matrix_world.inverted() @ donor.matrix_world
    linear = transform.to_3x3()
    new = {}
    for bone in donor.data.bones:
        if names[bone.name] in base.data.bones:
            continue
        head, tail = transform @ bone.head_local, transform @ bone.tail_local
        if not (tail - head).length > 1e-6:
            raise ValueError(f"Lengthen '{bone.name}' in the base armature's frame before merging.")
        new[bone.name] = head, tail, linear @ bone.matrix_local.to_3x3().col[2]
    if not new:
        return
    # Never edit the donor or reparent an existing base bone. The only
    # changes to the base are additions, which can be removed on failure.
    added = []

    @rollback.callback
    def remove_added():
        if added:
            with _edit(context, base) as bones:
                for name in reversed(added):
                    if name in bones:
                        bones.remove(bones[name])

    with _edit(context, base) as bones:
        for name, (head, tail, axis) in new.items():
            source = donor.data.bones[name]
            bone = bones.new(name)
            added.append(bone.name)
            bone.head, bone.tail = head, tail
            bone.align_roll(axis)
            for prop in ("use_deform", "use_inherit_rotation", "inherit_scale", "use_local_location",
                         "use_relative_parent", "use_envelope_multiply", "envelope_distance", "envelope_weight",
                         "head_radius", "tail_radius"):
                setattr(bone, prop, getattr(source, prop))
        for name in new:
            source = donor.data.bones[name]
            if source.parent:
                bone = bones[name]
                bone.parent = bones[names[source.parent.name]]
                # A shared base parent may end elsewhere. Connecting would
                # silently snap the new head to the base parent's tail.
                bone.use_connect = source.use_connect and bone.parent.tail == bone.head
    if any(name not in base.data.bones for name in new):
        raise ValueError("Blender could not preserve all donor bones.")


def _require_supported_users(scene, donor):
    # An owner can use the donor both as a parent or skin and elsewhere.
    # Count the supported links; user_map alone only identifies the owner.
    for owner in bpy.data.user_map(subset={donor})[donor]:
        supported = 0
        if isinstance(owner, bpy.types.Object):
            supported = (owner.parent == donor) + sum(
                mod.type == "ARMATURE" and mod.object == donor for mod in owner.modifiers
            )
        elif isinstance(owner, bpy.types.Collection):
            supported = owner.objects.get(donor.name) == donor
        elif isinstance(owner, bpy.types.Scene):
            # Blender counts a base per containing view layer in addition to
            # the master collection link and the current merge picker.
            supported = (owner == scene) + (owner.collection.objects.get(donor.name) == donor)
            supported += sum(layer.objects.get(donor.name) == donor for layer in owner.view_layers)
        if not supported or owner.user_of_id(donor) > supported:
            raise ValueError(f"Resolve unsupported references to '{donor.name}' on '{owner.name}' before merging.")


def _binding_conflict(obj, group, bone):
    raise InputConflict(
        f"Bone '{bone}' would start moving vertices in '{group}' on '{obj.name}'. Rename the group if it is a mask.",
        mesh=obj.name, group=group, bone=bone,
    )


def _require_preserved_bindings(obj, names, donor_deform, target_deform):
    lost = {}
    for group in obj.vertex_groups:
        name = group.name
        target = names.get(name, name)
        if name in donor_deform:
            if target not in target_deform:
                lost[group.index] = name
        elif target in target_deform:
            _binding_conflict(obj, name, target)
    if not lost:
        return
    for vertex in obj.data.vertices:
        for entry in vertex.groups:
            if entry.weight > 0 and entry.group in lost:
                name = lost[entry.group]
                raise InputConflict(
                    f"Keep a deforming bone for weighted group '{name}' on '{obj.name}' before rebinding.",
                    mesh=obj.name, group=name, bone=names[name],
                )


def _rename_weights(obj, names, rollback):
    groups = obj.vertex_groups
    changes = [(name, names[name]) for name in groups.keys() if name in names and name != names[name]]
    if not changes:
        return
    _require_editable(obj)
    masks = set(_masks(obj))
    for old, new in changes:
        if new in groups or old in masks or new in masks or sum(m.type == "ARMATURE" for m in obj.modifiers) > 1:
            raise ValueError(f"Resolve the group or mask conflict between '{old}' and '{new}' on '{obj.name}' first.")
        group = groups[old]
        rollback.callback(setattr, group, "name", old)
        group.name = new
        if group.name != new:
            raise ValueError(f"Blender could not rename '{old}' on '{obj.name}'.")


def _reparent(obj, base, donor_to_base, rollback):
    # Preserve the entire parent frame, including shear and reflection.
    # Assigning matrix_world would decompose it and change the local channels.
    inverse = obj.matrix_parent_inverse.copy()
    rollback.callback(setattr, obj, "matrix_parent_inverse", inverse)
    rollback.callback(setattr, obj, "parent_type", obj.parent_type)
    rollback.callback(setattr, obj, "parent", obj.parent)
    obj.parent = base
    obj.matrix_parent_inverse = donor_to_base @ inverse


class EFIT_OT_armature_display(Operator):
    bl_idname = "efit.armature_display"
    bl_label = "Apply Display Settings"
    bl_description = "Apply the chosen display style and In Front setting to the selected armature"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "ARMATURE"

    def execute(self, context):
        p = context.scene.efit_props
        obj = context.active_object
        try:
            _require_editable(obj)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        obj.data.display_type = p.armature_display_type
        obj.show_in_front = p.armature_show_in_front
        self.report({"INFO"}, f"Updated {obj.name}")
        return {"FINISHED"}


class EFIT_OT_merge_armatures(_AvatarOperation, Operator):
    bl_idname = "efit.merge_armatures"
    bl_label = "Merge Armatures"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        p = context.scene.efit_props
        base = p.merge_source_armature
        donor = p.merge_target_armature
        return base is not None and donor is not None and base != donor and base.type == "ARMATURE" and donor.type == "ARMATURE"

    def run(self, context):
        p = context.scene.efit_props
        donor = p.merge_target_armature
        base = p.merge_source_armature
        context.view_layer.update()
        for rig in (base, donor):
            _require_editable(rig)
            if rig.name not in context.view_layer.objects or not rig.matrix_world.to_3x3().determinant():
                raise ValueError(f"Include '{rig.name}' in the active view layer and use a nonzero scale.")
        if donor in _ancestors(base):
            raise ValueError("Unparent the base armature from the donor first.")
        base_names, donor_names = _bone_names(base), _bone_names(donor)
        names = {name: base_names.get(lower, name) for lower, name in donor_names.items()}
        if p.merge_bones:
            if not base.visible_get(view_layer=context.view_layer) or base.hide_select:
                raise ValueError("Show the base armature and make it selectable first.")
            _require_static(base)
            _require_static(donor)
            if donor.constraints or any(b.constraints or b.custom_shape or b.keys() or b.bone.keys() or b.bone.bbone_segments > 1
                                        for b in donor.pose.bones):
                raise ValueError("Use a donor without constraints, custom bone controls or segmented bones.")
            _require_supported_users(context.scene, donor)

        active_donor = context.active_object == donor
        children = set()
        bound = {}
        base_deform = {b.name for b in base.data.bones if b.use_deform}
        donor_deform = {b.name for b in donor.data.bones if b.use_deform}
        added = {name for name in donor_deform if name.lower() not in base_names} if p.merge_bones else set()
        target_deform = base_deform | added if added else base_deform
        for obj in bpy.data.objects:
            child = obj.parent == donor and (p.merge_bones or obj.type == "MESH")
            skins = [m for m in obj.modifiers if m.type == "ARMATURE" and m.object == donor]
            if added and obj.type == "MESH" and any(m.type == "ARMATURE" and m.object == base and m.use_vertex_groups for m in obj.modifiers):
                conflict = added.intersection(obj.vertex_groups.keys())
                if conflict:
                    group = min(conflict)
                    _binding_conflict(obj, group, group)
            if not child and not (skins and (p.merge_bones or p.merge_align_first)):
                continue
            _require_local(obj)
            if obj.name not in context.scene.objects or (skins and obj.type != "MESH"):
                raise ValueError(f"'{obj.name}' uses the donor. Use only mesh bindings in this scene.")
            if child:
                if obj.parent_type not in {"ARMATURE", "OBJECT"}:
                    raise ValueError(f"Use object parenting and keep the transform on '{obj.name}' before merging.")
                children.add(obj)
            if skins:
                # Alignment can include loose meshes that Reparent never retargets.
                # Blender binds exact group names, even when we match bones by case.
                uses_groups = (p.merge_bones or child) and any(mod.use_vertex_groups for mod in skins)
                if uses_groups:
                    _require_preserved_bindings(obj, names, donor_deform, target_deform)
                bound[obj] = skins, uses_groups

        with ExitStack() as rollback:
            rollback.callback(context.view_layer.update)
            if p.merge_align_first:
                if len(base_names.keys() & donor_names.keys()) < 2 or not _align(context, donor, base, bound, rollback):
                    self.report({"WARNING"}, "Align skipped: use two shared bone names including a shared root.")
            donor_to_base = base.matrix_world.inverted() @ donor.matrix_world
            for obj in children:
                _reparent(obj, base, donor_to_base, rollback)
            for obj, (skins, uses_groups) in bound.items():
                if not p.merge_bones and obj not in children:
                    continue
                if uses_groups:
                    _rename_weights(obj, names, rollback)
                for mod in skins:
                    rollback.callback(setattr, mod, "object", donor)
                    mod.object = base
            if p.merge_bones:
                _add_bones(context, base, donor, names, rollback)
                # Donor deletion is the only irreversible step. Do it last.
                bpy.data.objects.remove(donor, do_unlink=True)
            rollback.pop_all()
        if p.merge_bones and active_donor:
            context.view_layer.objects.active = base
            base.select_set(True)
        return "Armatures merged" if p.merge_bones else "Child meshes reparented to base armature"
