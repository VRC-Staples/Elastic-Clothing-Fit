"""Manual avatar rig edits. Bone names and weight plans survive Edit Mode, RNA bone handles do not."""

from collections import defaultdict
from contextlib import ExitStack, contextmanager
import csv
import math
from os.path import commonprefix
import re

import bpy
from bpy.props import IntProperty, StringProperty
from bpy.types import Operator
from mathutils import Vector

from .avatar_mesh import _posed
from .avatar_pose import _AvatarOperation, _require_mesh, _restore_selection, _rig
from .avatar_reduce import _names as _parse_names


def _names(context, rig, text):
    if text.strip():
        try:
            names = _parse_names(text.strip(), set(rig.data.bones.keys()))
        except csv.Error as exc:
            raise ValueError("Separate bone names with commas. Quote names that contain commas.") from exc
    else:
        names = {bone.name for bone in context.selected_pose_bones} if context.mode == "POSE" else set()
    if not names:
        raise ValueError("Enter bone names or select bones in Pose Mode.")
    return names


def _suggestions(self, context, edit_text):
    rig = context.active_object and _rig(context.active_object)
    if not rig:
        return []
    groups = defaultdict(list)
    for bone in rig.data.bones:
        if "," not in bone.name and not bone.name.startswith('"'):
            stem = re.sub(r"[._ -]*(?:\d+|[LR])$", "", bone.name)
            groups[bone.parent, stem].append(bone.name)
    query = edit_text.casefold()
    return [", ".join(names) for names in groups.values() if len(names) > 1 and any(query in name.casefold() for name in names)]


def _bone_names(*, suggest=False):
    return StringProperty(
        name="Bones", description="Separate bone names with commas. Leave blank to use the Pose Mode selection",
        **({"search": _suggestions} if suggest else {}),
    )


def _animated(data):
    animation = data.animation_data
    return animation and (animation.action or animation.nla_tracks or animation.drivers)


def _require_static(rig):
    if _animated(rig) or _animated(rig.data):
        raise ValueError("Remove armature animation and drivers first.")
    if any(bone.length <= 1e-6 for bone in rig.data.bones):
        raise ValueError("Lengthen very short bones before entering Edit Mode.")
    if any(_posed(bone) for bone in rig.pose.bones):
        raise ValueError("Reset the pose before editing the bone hierarchy.")


@contextmanager
def _edit(context, rig):
    # Isolate the rig so Blender does not also rebuild other selected armatures.
    posed = context.mode == "POSE"
    active, selected = context.active_object, context.selected_objects
    if posed:
        bpy.ops.object.mode_set(mode="OBJECT")
    try:
        for obj in selected:
            if obj != rig:
                obj.select_set(False)
        rig.select_set(True)
        context.view_layer.objects.active = rig
        if bpy.ops.object.mode_set(mode="EDIT") != {"FINISHED"}:
            raise ValueError(f"Cannot edit '{rig.name}'.")
        mirror = rig.data.use_mirror_x
        try:
            if mirror:
                rig.data.use_mirror_x = False
            yield rig.data.edit_bones
        finally:
            if mirror:
                rig.data.use_mirror_x = True
            bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        _restore_selection(context, active, selected)
        if posed:
            bpy.ops.object.mode_set(mode="POSE")


def _bindings(context, rig):
    for obj in bpy.data.objects:
        skins = [mod for mod in obj.modifiers if mod.type == "ARMATURE"]
        if not any(mod.object == rig for mod in skins):
            continue
        if obj.type != "MESH" or obj.name not in context.scene.objects:
            raise ValueError(f"'{obj.name}' uses this rig. Use only meshes in the current scene.")
        _require_mesh(obj)
        if len(skins) != 1 or not skins[0].use_vertex_groups or skins[0].use_bone_envelopes:
            raise ValueError(f"Use one Armature modifier with vertex groups and no envelopes on '{obj.name}'.")
        yield obj


def _masks(obj):
    keys = obj.data.shape_keys
    if keys:
        for key in keys.key_blocks:
            yield key.vertex_group
    for mod in obj.modifiers:
        for prop in mod.bl_rna.properties:
            if prop.type == "STRING" and "vertex_group" in prop.identifier:
                yield getattr(mod, prop.identifier)


def _targets(owner, rig):
    for constraint in owner.constraints:
        for target in (constraint, *getattr(constraint, "targets", ())):
            if getattr(target, "target", None) == rig:
                yield getattr(target, "subtarget", "")
        if getattr(constraint, "pole_target", None) == rig:
            yield constraint.pole_subtarget
        if getattr(constraint, "space_object", None) == rig:
            yield constraint.space_subtarget


def _references(rig):
    # A driver can belong to a material, a shape key or another object, not just the rig.
    users = bpy.data.user_map(subset={rig, rig.data})
    for owner in users[rig] | users[rig.data]:
        animation = getattr(owner, "animation_data", None)
        if animation:
            for curve in animation.drivers:
                for variable in curve.driver.variables:
                    for target in variable.targets:
                        if target.id in (rig, rig.data):
                            if target.bone_target:
                                yield target.bone_target
                            elif "bones[" in target.data_path:
                                raise ValueError(f"Remove the bone driver on '{owner.name}' first.")
        if not isinstance(owner, bpy.types.Object):
            continue
        if owner.parent == rig and owner.parent_type == "BONE":
            yield owner.parent_bone
        yield from _targets(owner, rig)
        for mod in owner.modifiers:
            if getattr(mod, "object", None) == rig:
                yield getattr(mod, "subtarget", "")
        if owner.pose:
            for bone in owner.pose.bones:
                yield from _targets(bone, rig)
    # Self references are not reported by user_map.
    yield from _targets(rig, rig)
    for bone in rig.pose.bones:
        if bone.constraints or bone.custom_shape or bone.keys() or bone.bone.keys() or not bone.bone.use_deform:
            yield bone.name
        yield from _targets(bone, rig)
        for handle in (bone.custom_shape_transform, bone.bone.bbone_custom_handle_start, bone.bone.bbone_custom_handle_end):
            if handle:
                yield handle.name


def _weighted(obj):
    groups = obj.vertex_groups
    pending = set(range(len(groups)))
    for vertex in obj.data.vertices:
        for entry in vertex.groups:
            if entry.group in pending and entry.weight > 0:
                pending.remove(entry.group)
                yield groups[entry.group].name
        if not pending:
            break


def _parents(rig, removed):
    # Resolve the whole deletion set before editing. A selected parent may itself disappear.
    parents = {}
    for name in removed:
        if name in parents:
            continue
        path = [name]
        parent = rig.data.bones[name].parent
        while parent and parent.name in removed and parent.name not in parents:
            path.append(parent.name)
            parent = parent.parent
        destination = parents.get(parent.name, parent.name) if parent else None
        for child in path:
            parents[child] = destination
    return parents


def _weight_plan(obj, parents):
    groups = obj.vertex_groups
    sources = {groups[name].index: dest for name, dest in parents.items() if name in groups}
    if not sources:
        return None
    active = groups.active.name if groups.active else None
    destinations = set(sources.values()) - {None}
    touched = {groups[index].name for index in sources} | destinations
    blocked = touched.intersection(_masks(obj))
    if blocked:
        raise ValueError(f"'{sorted(blocked)[0]}' also controls a modifier or shape key on '{obj.name}'.")
    for name in touched:
        if name in groups and groups[name].lock_weight:
            raise ValueError(f"Unlock '{name}' on '{obj.name}' first.")
    changes = defaultdict(list)
    if destinations:
        existing = {groups[name].index: name for name in destinations if name in groups}
        for vertex in obj.data.vertices:
            additions = {}
            for entry in vertex.groups:
                dest = sources.get(entry.group)
                if dest and entry.weight:
                    additions[dest] = additions.get(dest, 0.0) + entry.weight
            if not additions:
                continue
            before = {existing[e.group]: e.weight for e in vertex.groups if e.group in existing}
            for name, addition in additions.items():
                total = before.get(name, 0.0) + addition
                if not math.isfinite(total) or total > 1.000001:
                    raise ValueError(f"Normalize weights on '{obj.name}' first. Vertex {vertex.index} would exceed 1 for '{name}'.")
                changes[name].append((vertex.index, before.get(name), min(1.0, total)))
    return obj, active, [groups[index].name for index in sources], changes


def _restore_group(group, rows):
    for index, old, _ in rows:
        if old is None:
            group.remove([index])
        else:
            group.add([index], old, "REPLACE")


def _transfer(obj, active, changes, rollback):
    groups = obj.vertex_groups
    if active:
        rollback.callback(setattr, groups, "active_index", groups[active].index)
    for name, rows in changes.items():
        group = groups.get(name)
        if group:
            rollback.callback(_restore_group, group, rows)
        else:
            group = groups.new(name=name)
            rollback.callback(groups.remove, group)
        for index, _, total in rows:
            group.add([index], total, "REPLACE")


def _remove(context, rig, removed, *, unused=False):
    _require_static(rig)
    meshes = list(_bindings(context, rig))
    protected = set(_references(rig))
    if unused:
        weighted = {name for obj in meshes for name in _weighted(obj) if name in rig.data.bones}
        if not weighted:
            raise ValueError("Bind a mesh with bone weights before removing unused bones.")
        protected.update(weighted)
        for obj in meshes:
            protected.update(_masks(obj))
            protected.update(group.name for group in obj.vertex_groups if group.lock_weight)
        for name in protected:
            bone = rig.data.bones.get(name)
            while bone and bone.name in removed:
                removed.remove(bone.name)
                bone = bone.parent
        if not removed:
            raise ValueError("No unused bones to remove.")
    elif removed & protected:
        raise ValueError(f"Keep '{sorted(removed & protected)[0]}'. Another object or a rig control needs it.")
    # Unused branches never have surviving children or positive weights to transfer.
    parents = dict.fromkeys(removed) if unused else _parents(rig, removed)
    if not unused:
        for name, parent in parents.items():
            if not parent or not rig.data.bones[parent].use_deform:
                raise ValueError(f"Keep '{name}' or choose bones with a deforming parent that will remain.")
    plans = [plan for obj in meshes if (plan := _weight_plan(obj, parents))]
    with ExitStack() as rollback:
        for obj, active, _, changes in plans:
            _transfer(obj, active, changes, rollback)
        with _edit(context, rig) as bones:
            for bone in bones:
                if bone.parent and bone.parent.name in removed and bone.name not in removed:
                    parent = parents[bone.parent.name]
                    bone.use_connect = False
                    bone.parent = bones[parent]
            for name in removed:
                bones.remove(bones[name])
        # All meshes passed preflight. Remove the old groups only after the new weights and rig exist.
        for obj, active, sources, _ in plans:
            groups = obj.vertex_groups
            for name in sources:
                groups.remove(groups[name])
            if active and active in groups:
                groups.active_index = groups[active].index
        rollback.pop_all()


class EFIT_OT_create_root_bone(_AvatarOperation, Operator):
    bl_idname = "efit.create_root_bone"
    bl_label = "Create Root Bone"
    bl_description = "Group sibling bones under one new root without moving their rest positions"
    bl_options = {"REGISTER", "UNDO"}

    bone_names: _bone_names(suggest=True)
    root_name: StringProperty(name="New root", description="Leave blank for an automatic RootBone name")

    def draw(self, context):
        self.layout.label(text="Choose siblings or leave blank for selected pose bones.")
        self.layout.prop(self, "bone_names")
        self.layout.prop(self, "root_name")

    def run(self, context, rig):
        _require_static(rig)
        names = _names(context, rig, self.bone_names)
        siblings = [rig.data.bones[name] for name in sorted(names)]
        parent = siblings[0].parent
        if len(names) < 2 or any(bone.parent != parent for bone in siblings):
            raise ValueError("Choose two or more bones with the same parent.")
        stem = commonprefix(sorted(names)).rstrip("._ -") or siblings[0].name
        name = self.root_name.strip() or "RootBone_" + stem
        if len(name.encode("utf-8")) > 63 or name in rig.data.bones:
            raise ValueError("Use a short, unique name for the new root.")
        parent_name = parent.name if parent else None
        head = sum((bone.head_local for bone in siblings), Vector()) / len(names)
        tail = head + Vector((0, 0, sum(bone.length for bone in siblings) / len(names)))
        if (tail - head).length <= 1e-6:
            raise ValueError("Move the bones closer to the armature origin first.")
        with _edit(context, rig) as bones:
            root = bones.new(name)
            root.head, root.tail = head, tail
            root.use_deform = False
            if parent_name:
                root.parent = bones[parent_name]
            for child in names:
                bones[child].use_connect = False
                bones[child].parent = root
        self.report({"INFO"}, f"Grouped {len(names)} bones under '{name}'.")


class EFIT_OT_remove_zero_weight_bones(_AvatarOperation, Operator):
    bl_idname = "efit.remove_zero_weight_bones"
    bl_label = "Remove Zero-Weight Bones"
    bl_description = "Keep weighted bones, their parents, controls and attachment points across all bound meshes"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def run(self, context, rig):
        removed = set(rig.data.bones.keys())
        _remove(context, rig, removed, unused=True)
        self.report({"INFO"}, f"Removed {len(removed)} unused bones.")


class EFIT_OT_merge_weights_to_parents(_AvatarOperation, Operator):
    bl_idname = "efit.merge_weights_to_parents"
    bl_label = "Merge Weights to Parents"
    bl_description = "Delete the chosen bones and add their weights to the nearest parents that remain"
    bl_options = {"REGISTER", "UNDO"}

    bone_names: _bone_names()

    def draw(self, context):
        self.layout.label(text="Delete these bones or the selected pose bones.")
        self.layout.prop(self, "bone_names")

    def run(self, context, rig):
        removed = _names(context, rig, self.bone_names)
        _remove(context, rig, removed)
        self.report({"INFO"}, f"Merged {len(removed)} bones into their parents.")


class EFIT_OT_reduce_bone_chains(_AvatarOperation, Operator):
    bl_idname = "efit.reduce_bone_chains"
    bl_label = "Reduce Bone Chains"
    bl_description = "Merge evenly spaced bones into their parents. Keep the start of each chain and stop at forks"
    bl_options = {"REGISTER", "UNDO"}

    bone_names: _bone_names(suggest=True)
    percentage: IntProperty(name="Remove (%)", min=1, max=100, default=50)

    def draw(self, context):
        self.layout.label(text="Choose chain starts or use selected pose bones.")
        self.layout.prop(self, "bone_names")
        self.layout.prop(self, "percentage")
        self.layout.label(text="Each chain stops at the next fork.")

    def run(self, context, rig):
        names = _names(context, rig, self.bone_names)
        removed = set()
        for name in names:
            bone = rig.data.bones[name]
            chain = [name]
            while len(bone.children) == 1:
                bone = bone.children[0]
                if bone.name in names or len(bone.children) > 1:
                    break
                chain.append(bone.name)
            count = len(chain)
            keep = max(1, count - (count * self.percentage + 50) // 100)
            survivors = {i * count // keep for i in range(keep)}
            removed.update(item for i, item in enumerate(chain) if i not in survivors)
        if not removed:
            raise ValueError("Choose the start of a longer chain or increase the percentage.")
        _remove(context, rig, removed)
        self.report({"INFO"}, f"Merged {len(removed)} bones along the chains.")


class EFIT_OT_remove_bone_constraints(_AvatarOperation, Operator):
    bl_idname = "efit.remove_bone_constraints"
    bl_label = "Remove Bone Constraints"
    bl_description = "Remove constraints from pose bones without removing object constraints"
    bl_options = {"REGISTER", "UNDO"}

    bone_names: StringProperty(name="Bones", description="Separate names with commas. Leave blank for all bones")

    def draw(self, context):
        self.layout.label(text="Leave blank to remove constraints from all bones.")
        self.layout.prop(self, "bone_names")

    def run(self, context, rig):
        if _animated(rig):
            raise ValueError("Remove armature animation and drivers before deleting constraints.")
        names = _names(context, rig, self.bone_names) if self.bone_names.strip() else rig.pose.bones.keys()
        count = 0
        for name in names:
            constraints = rig.pose.bones[name].constraints
            for constraint in list(constraints):
                constraints.remove(constraint)
                count += 1
        if not count:
            raise ValueError("No constraints on these bones.")
        self.report({"INFO"}, f"Removed {count} bone constraints.")


class EFIT_OT_attach_mesh_to_bone(_AvatarOperation, Operator):
    bl_idname = "efit.attach_mesh_to_bone"
    bl_label = "Attach Mesh to Bone"
    bl_description = "Bind an unparented accessory to one bone at full weight. Place it in the rest pose first"
    bl_options = {"REGISTER", "UNDO"}
    modes = {"OBJECT"}

    mesh_name: StringProperty(name="Mesh")
    bone_name: StringProperty(name="Bone")

    def invoke(self, context, event):
        meshes = [obj for obj in context.selected_objects if obj.type == "MESH" and not _rig(obj)]
        if len(meshes) == 1:
            self.mesh_name = meshes[0].name
        bone = _rig(context.active_object).data.bones.active
        if bone:
            self.bone_name = bone.name
        return super().invoke(context, event)

    def draw(self, context):
        self.layout.prop_search(self, "mesh_name", context.scene, "objects")
        self.layout.prop_search(self, "bone_name", _rig(context.active_object).data, "bones")

    def run(self, context, rig):
        obj = context.scene.objects.get(self.mesh_name)
        bone = rig.data.bones.get(self.bone_name)
        if not obj or obj.type != "MESH" or not bone or not bone.use_deform:
            raise ValueError("Choose a mesh and a deforming bone.")
        _require_mesh(obj)
        if obj.parent or obj.constraints or obj.rigid_body or _animated(obj) or obj.modifiers:
            raise ValueError("Use an unparented mesh without modifiers, constraints, object animation or physics.")
        if any(group.name in rig.data.bones for group in obj.vertex_groups) or bone.name in _masks(obj):
            raise ValueError("Rename existing bone groups and masks on the accessory first.")
        parent = rig.parent
        while parent:
            if parent == obj:
                raise ValueError("The mesh already parents this armature.")
            parent = parent.parent
        if rig in bpy.data.user_map(subset={obj})[obj]:
            raise ValueError("Remove references to the mesh from the armature first.")
        if rig.pose.bones[bone.name].matrix != bone.matrix_local or bone.bbone_segments > 1 or bone.use_envelope_multiply:
            raise ValueError("Use a straight bone in its rest pose without envelope multiplication.")
        if not obj.matrix_world.to_3x3().determinant() or not rig.matrix_world.to_3x3().determinant():
            raise ValueError("Set nonzero scale on the mesh and armature first.")
        groups = obj.vertex_groups
        with ExitStack() as rollback:
            active = groups.active
            group = groups.new(name=bone.name)
            rollback.callback(groups.remove, group)
            if active:
                groups.active_index = active.index
            group.add(range(len(obj.data.vertices)), 1.0, "REPLACE")
            rollback.callback(setattr, obj, "matrix_parent_inverse", obj.matrix_parent_inverse.copy())
            rollback.callback(setattr, obj, "parent_type", obj.parent_type)
            rollback.callback(setattr, obj, "parent", None)
            obj.parent = rig
            obj.parent_type = "OBJECT"
            obj.matrix_parent_inverse = rig.matrix_world.inverted()
            skin = obj.modifiers.new("Armature", "ARMATURE")
            rollback.callback(obj.modifiers.remove, skin)
            skin.object = rig
            context.view_layer.update()
            rollback.pop_all()
        self.report({"INFO"}, f"Attached '{obj.name}' to '{bone.name}'.")


CLASSES = (
    EFIT_OT_create_root_bone, EFIT_OT_remove_zero_weight_bones, EFIT_OT_merge_weights_to_parents,
    EFIT_OT_reduce_bone_chains, EFIT_OT_remove_bone_constraints, EFIT_OT_attach_mesh_to_bone,
)


def draw(box):
    box.label(text="Select a rig or bound mesh.", icon="BONE_DATA")
    for operation in CLASSES:
        box.operator(operation.bl_idname)
