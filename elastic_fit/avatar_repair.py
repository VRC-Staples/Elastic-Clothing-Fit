"""Build a translated or repaired avatar without editing any source IDs."""

from contextlib import ExitStack
import re

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator
import numpy as np

from . import avatar_materials, saved_fit
from .avatar_mesh import _AvatarOperation, _rigs
from .avatar_translation import PARENT, read_mapping, translate


_SKIN = ('use_vertex_groups', 'use_bone_envelopes', 'use_deform_preserve_volume', 'vertex_group',
         'invert_vertex_group', 'show_viewport', 'show_render', 'show_in_editmode', 'show_on_cage')
_KEY = ('slider_min', 'slider_max', 'value', 'interpolation', 'vertex_group', 'mute')
_TWISTS = {
    'arm': {'armtwist', 'upperarmtwist', 'armroll'}, 'elbow': {'forearmtwist', 'wristtwist', 'lowerarmtwist', 'forearmroll'},
    'leg': {'thightwist', 'uplegtwist', 'upperlegtwist', 'legd'}, 'knee': {'calftwist', 'lowerlegtwist', 'kneed'},
    'ankle': {'ankled'}, 'toe': {'toed'}, 'shoulder': {'shoulderp', 'shoulderc'},
}


def _physics_proxy(obj):
    if obj.rigid_body_constraint or getattr(obj, 'mmd_type', '') in {'RIGID_BODY', 'JOINT'}:
        return True
    if obj.rigid_body and (obj.hide_render or obj.display_type in {'BOUNDS', 'WIRE'}):
        return not any(mod.type == 'ARMATURE' for mod in obj.modifiers)
    parent = obj.parent
    while parent and parent.type == 'EMPTY':
        if parent.name.casefold().split('.')[0] in {'rigidbodies', 'rigid bodies', 'joints', '剛体', 'ジョイント'}:
            return True
        parent = parent.parent
    return False


def _sources(context, fix):
    active = context.active_object
    if not active or active.type not in {'MESH', 'ARMATURE'} or active.name not in context.scene.objects:
        raise ValueError('Select an armature or one of its meshes.')
    rigs = {active} if active.type == 'ARMATURE' else set(_rigs(active))
    if len(rigs) > 1:
        raise ValueError('Select a mesh with one armature.')
    if not rigs:
        if fix:
            raise ValueError('Fix Model needs an armature. Select a rig or a mesh bound to it.')
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if active not in meshes or any(set(_rigs(obj)) for obj in meshes):
            raise ValueError('Select only unrigged meshes, or make the armature active.')
        return None, meshes
    rig, = rigs
    if not rig.data.bones or rig.name not in context.scene.objects:
        raise ValueError('Select an armature with bones in the current scene.')
    meshes = []
    for obj in context.scene.objects:
        if obj.type != 'MESH':
            continue
        targets = set(_rigs(obj))
        if rig not in targets or _physics_proxy(obj):
            continue
        if targets != rigs:
            raise ValueError(f'Bind {obj.name} to a single armature first.')
        meshes.append(obj)
    return rig, meshes


def _require_static(owner):
    if owner.library or owner.override_library:
        raise ValueError(f'Make {owner.name} local first.')
    animation = owner.animation_data
    if animation and (animation.action or animation.drivers or animation.nla_tracks):
        raise ValueError(f'Remove animation and drivers from {owner.name} before copying the model.')


def _validate(obj, fix):
    _require_static(obj)
    _require_static(obj.data)
    if obj.mode != 'OBJECT' or not obj.matrix_world.determinant():
        raise ValueError(f'Switch {obj.name} to Object Mode and use a nonzero scale.')
    if not fix and (obj.constraints or obj.rigid_body or obj.rigid_body_constraint):
        raise ValueError(f'Use Fix Model to remove constraints and physics from a copy of {obj.name}.')
    if obj.type == 'ARMATURE':
        if not fix and any(b.constraints or b.custom_shape for b in obj.pose.bones):
            raise ValueError('Use Fix Model to remove pose constraints and custom shapes from a copy first.')
        if fix and any(b.bbone_segments > 1 for b in obj.data.bones):
            raise ValueError('Use single-segment bones before rebuilding the hierarchy.')
        return
    if saved_fit.can_restore(obj):
        raise ValueError(f'Convert the Saved fit on {obj.name} to a shape key first.')
    if obj.parent_type != 'OBJECT' and obj.parent:
        raise ValueError(f'Convert the attachment on {obj.name} to an Armature modifier first.')
    if any(slot.link != 'DATA' for slot in obj.material_slots):
        raise ValueError(f'Set the material slots on {obj.name} to Data first.')
    keys = obj.data.shape_keys
    if keys:
        _require_static(keys)
        if any(len(k.data) != len(obj.data.vertices) for k in keys.key_blocks):
            raise ValueError(f'Restore the shape key vertex counts on {obj.name}.')
    skin = None
    for mod in obj.modifiers:
        if fix and mod.type in {'CLOTH', 'COLLISION', 'SOFT_BODY'}:
            continue
        if mod.type != 'ARMATURE' or skin or not mod.object or mod.use_multi_modifier:
            raise ValueError(f'Apply extra modifiers on {obj.name} first. Keep one Armature modifier.')
        if fix and (not mod.use_vertex_groups or mod.use_bone_envelopes):
            raise ValueError(f'Use vertex groups without envelopes on {obj.name} first.')
        skin = mod
    return skin


def _remove(collection, item):
    # Join consumes the donor objects, and may also release their data.
    try:
        collection.remove(item, do_unlink=True)
    except ReferenceError:
        # The RNA handle is invalid once Blender has removed the donor ID.
        return


def _copy_object(scene, source, name, rollback, *, clean):
    data = source.data.copy()
    ids = bpy.data.armatures if source.type == 'ARMATURE' else bpy.data.meshes
    rollback.callback(_remove, ids, data)
    # A clean object has no rigid body, joints, pose constraints or simulation caches.
    obj = bpy.data.objects.new(name, data) if clean else source.copy()
    rollback.callback(_remove, bpy.data.objects, obj)
    if not clean:
        obj.data = data
        obj.name = name
        obj.parent = None
    scene.collection.objects.link(obj)
    if source.type == 'MESH':
        if source.data.shape_keys and (not data.shape_keys or data.shape_keys == source.data.shape_keys):
            raise ValueError(f'Blender could not copy the shape keys on {source.name}.')
        obj.active_shape_key_index = source.active_shape_key_index
        obj.show_only_shape_key = source.show_only_shape_key
        obj.active_material_index = source.active_material_index
    obj.hide_render = source.hide_render
    return obj


def _rename(rows, names):
    if not names:
        return
    desired = [names.get(row.name, row.name) for row in rows]
    if len(set(desired)) != len(desired):
        raise ValueError('Two names would match after translation. Use the name map to give them distinct names.')
    changes = [(row, new) for row, new in zip(rows, desired) if row.name != new]
    # Free the old names first so user mappings can also swap names.
    for index, (row, _) in enumerate(changes):
        row.name = f'__ECF_name_{index}'
    for row, new in changes:
        row.name = new
        if row.name != new:
            raise ValueError(f'Blender could not use the name {new}. Choose a shorter, unique name.')


def _bone_names(rig, mapping, fix):
    names = {b.name: translate(b.name, mapping, humanoid=fix) for b in rig.data.bones}
    if fix:
        # Mixamo's Leg means lower leg only when the same side has an UpLeg.
        for old, role in names.items():
            if old in mapping:
                continue
            if role == 'Center' and 'Hips' not in names.values():
                names[old] = 'Hips'
            if role in {'Left leg', 'Right leg'} and re.search(r'(?:left|right)leg$', old, re.I):
                if any(value == role and re.search(r'(?:up|upper)leg$', key, re.I) for key, value in names.items()):
                    names[old] = role.replace('leg', 'knee')
    return names


def _material_copies(meshes, mapping, options, rollback):
    result = {}
    canonical = {}
    for original in avatar_materials._materials(meshes):
        _require_static(original)
        if original.node_tree:
            _require_static(original.node_tree)
        key = avatar_materials._material_key(original) if options and options.combine_materials else None
        if key is not None and key in canonical:
            result[original] = canonical[key]
            continue
        material = original.copy()
        rollback.callback(_remove, bpy.data.materials, material)
        if mapping is not None:
            material.name = translate(original.name, mapping)
        if options and options.repair_shading:
            plan = avatar_materials._repair_plan(material, True, 'TEXTURE')
            if plan:
                avatar_materials._repair_material(material, plan)
        if key is not None:
            canonical[key] = material
        result[original] = material
        # The slot planner also uses membership to recognize a shared destination.
        result[material] = material
    return result


def _mesh_copy(scene, source, skin, rig, bones, materials, mapping, scope, options, rollback):
    name = translate(source.name, mapping) if scope in {'ALL', 'MESHES'} else source.name
    obj = _copy_object(scene, source, name, rollback, clean=options is not None)
    if rig:
        obj.parent = rig
        relative = rig.matrix_world.inverted() @ source.matrix_world
        obj.matrix_parent_inverse = relative if options else relative @ obj.matrix_basis.inverted()
    else:
        obj.matrix_world = source.matrix_world
    for name in set(bones.values()).difference(bones):
        if name in obj.vertex_groups:
            raise ValueError(f'The unrelated group {name} would bind to a translated bone. Rename the group first.')
    _rename(obj.vertex_groups, bones)
    if rig and (skin or options):
        if options:
            mod = obj.modifiers.new(skin.name if skin else 'Armature', 'ARMATURE')
            if skin:
                for prop in _SKIN:
                    setattr(mod, prop, getattr(skin, prop))
        else:
            mod = obj.modifiers[0]
        mod.object = rig
        if skin:
            mod.vertex_group = bones.get(skin.vertex_group, skin.vertex_group)
    mesh = obj.data
    keys = mesh.shape_keys
    if keys:
        if scope in {'ALL', 'SHAPE_KEYS'}:
            _rename(keys.key_blocks, {k.name: translate(k.name, mapping) for k in keys.key_blocks})
        for before, key in zip(source.data.shape_keys.key_blocks, keys.key_blocks):
            key.vertex_group = bones.get(before.vertex_group, before.vertex_group)
    if options and options.combine_materials:
        plan = avatar_materials._slot_plan(obj, materials)
        if plan:
            slots, indices, faces, _ = plan
            if indices is not None:
                avatar_materials._write_slots(obj, slots, indices[faces], int(indices[obj.active_material_index]))
            else:
                for i, material in enumerate(slots):
                    mesh.materials[i] = material
    else:
        for slot in obj.material_slots:
            if slot.material:
                slot.material = materials[slot.material]
    if options and options.repair_shading and not mesh.has_custom_normals:
        mesh.polygons.foreach_set('use_smooth', np.ones(len(mesh.polygons), dtype=bool))
        mesh.update()
    return obj


def _masks(obj):
    names = {mod.vertex_group for mod in obj.modifiers}
    if obj.data.shape_keys:
        names.update(key.vertex_group for key in obj.data.shape_keys.key_blocks)
    names.discard('')
    return names


def _merge_target(name, roles):
    if name in {'Root', 'Center', 'Groove', 'Waist', 'LowerBody'} and 'Hips' in roles:
        return 'Hips'
    token = re.sub(r'[._\s-]+', '', name.casefold().split(':')[-1])
    for side, letter in (('Left', 'L'), ('Right', 'R')):
        if token.startswith(side.lower()):
            part = token[len(side):]
        elif token.endswith(letter.lower()):
            part = token[:-1]
        else:
            continue
        part = re.sub(r'\d+$', '', part)
        for limb, aliases in _TWISTS.items():
            if part in aliases and f'{side} {limb}' in roles:
                return f'{side} {limb}'
    return None


def _weights(obj, deform, merge, options):
    groups = obj.vertex_groups
    masks = _masks(obj)
    names = [g.name for g in groups]
    targets = [merge.get(n, n) if n in deform else None for n in names]
    used = set()
    for vertex in obj.data.vertices:
        weights = {}
        changed = set()
        for link in vertex.groups:
            if link.weight <= 0:
                continue
            name = names[link.group]
            target = targets[link.group]
            used.add(target or name)
            if target:
                weights[target] = weights.get(target, 0.0) + link.weight
                if target != name:
                    changed.add(target)
        total = sum(weights.values())
        normalize = total and options.normalize_weights and abs(total - 1.0) > 1e-6
        for name, weight in weights.items():
            if not normalize and name not in changed:
                continue
            if not normalize and weight > 1.000001:
                raise ValueError('Enable Normalize Weights to combine weights above 1.')
            group = groups.get(name) or groups.new(name=name)
            if group.lock_weight or name in masks:
                raise ValueError(f'Unlock {name} and separate it from masks before changing its weights.')
            group.add([vertex.index], weight / total if normalize else min(weight, 1.0), 'REPLACE')
    for group in reversed(list(groups)):
        if group.name in merge or (options.remove_unused and group.name not in used and group.name not in masks and not group.lock_weight):
            groups.remove(group)
    return used


def _hierarchy(rig, meshes, options, mapped):
    bones = rig.data.bones
    names = set(bones.keys())
    roles = names.intersection(PARENT)
    protected = set(mapped)
    for obj in meshes:
        protected.update(_masks(obj))
        protected.update(g.name for g in obj.vertex_groups if g.lock_weight)
    deform = {b.name for b in bones if b.use_deform}
    merge = {}
    if options.merge_weights:
        for name in names - roles - protected:
            target = _merge_target(name, roles)
            if target in deform and name in deform:
                merge[name] = target
    used = set()
    for obj in meshes:
        used.update(_weights(obj, deform, merge, options))
    remove = set(merge)
    if options.remove_unused and used.intersection(deform):
        remove.update(names - roles - used - protected)
    keep = names - remove
    # Work from the unmodified parent map. Removing an edit bone first makes
    # its children roots, losing the nearest retained ancestor.
    parents = {b.name: b.parent.name if b.parent else None for b in bones}
    for name in keep:
        parent = PARENT.get(name) if name in roles else parents[name]
        while parent and parent not in keep:
            parent = PARENT[parent] if name in roles else merge.get(parent, parents[parent])
        if not parent and name != 'Hips' and 'Hips' in roles:
            parent = 'Hips'
        parents[name] = parent
    if hasattr(rig.data, 'collections'):
        while rig.data.collections:
            rig.data.collections.remove(rig.data.collections[0])
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        edit = rig.data.edit_bones
        for bone in edit:
            bone.use_connect = False
            bone.parent = None
        for name in remove:
            edit.remove(edit[name])
        for name in keep:
            if parents[name]:
                edit[name].parent = edit[parents[name]]
        if options.fix_hips and {'Hips', 'Spine'} <= roles:
            hips = edit['Hips']
            start = hips.head.copy()
            if {'Left leg', 'Right leg'} <= roles:
                start = (edit['Left leg'].head + edit['Right leg'].head) / 2
            end = edit['Spine'].head
            if (end - start).length > 1e-5:
                hips.head, hips.tail, hips.roll = start, end, 0.0
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    if set(bones.keys()) != keep or any((b.parent.name if b.parent else None) != parents[b.name] for b in bones):
        raise ValueError('Blender could not keep the repaired skeleton. Resolve very short bones or invalid parents first.')
    return len(remove)


def _join(context, meshes):
    target = meshes[0]
    signature = None
    key_settings = {}
    reference_name = None
    for obj in meshes:
        skin = obj.modifiers[0]
        uv = next((layer.name for layer in obj.data.uv_layers if layer.active_render), None)
        pinned = obj.active_shape_key.name if obj.show_only_shape_key and obj.active_shape_key else None
        current = tuple(getattr(skin, prop) for prop in _SKIN), uv, obj.hide_render, pinned
        if signature is not None and current != signature:
            raise ValueError('Turn off Join Meshes for different skin settings, render UVs, pinned expressions or visibility.')
        # A missing mask is ignored on an individual mesh. If another
        # part supplies the named group, Join would mask these vertices out.
        for mask in _masks(obj):
            if mask not in obj.vertex_groups and any(mask in other.vertex_groups for other in meshes):
                raise ValueError(f'Fix the missing mask {mask} on {obj.name} or turn off Join Meshes.')
        signature = current
        if (target.matrix_world.inverted() @ obj.matrix_world).determinant() < 0:
            raise ValueError('Apply mirrored transforms or turn off Join Meshes.')
        keys = obj.data.shape_keys
        if not keys:
            continue
        if reference_name and keys.reference_key.name != reference_name:
            raise ValueError('Use matching Basis names or turn off Join Meshes.')
        reference_name = keys.reference_key.name
        target = obj
        if not keys.use_relative or any(k.relative_key != keys.reference_key for k in keys.key_blocks):
            raise ValueError('Turn off Join Meshes for absolute keys or keys relative to another expression.')
        for key in keys.key_blocks:
            settings = tuple(getattr(key, prop) for prop in _KEY), getattr(key, 'lock_shape', False)
            if key_settings.setdefault(key.name, settings) != settings:
                raise ValueError(f'Turn off Join Meshes. The settings for {key.name} differ between meshes.')
    donors = [obj.data for obj in meshes if obj != target]
    count = sum(len(obj.data.vertices) for obj in meshes)
    context.view_layer.objects.active = target
    for obj in meshes:
        obj.select_set(True)
    if bpy.ops.object.join() != {'FINISHED'} or len(target.data.vertices) != count:
        raise ValueError('Blender could not join all copied meshes.')
    for mesh in donors:
        _remove(bpy.data.meshes, mesh)
    if key_settings:
        blocks = target.data.shape_keys.key_blocks
        if set(blocks.keys()) != set(key_settings):
            raise ValueError('Use matching Basis names or turn off Join Meshes.')
        for name, (settings, locked) in key_settings.items():
            for prop, value in zip(_KEY, settings):
                setattr(blocks[name], prop, value)
            if hasattr(blocks[name], 'lock_shape'):
                blocks[name].lock_shape = locked
    return target


def _build(context, mapping, *, scope='ALL', options=None):
    context.view_layer.update()
    source, sources = _sources(context, options)
    if scope == 'BONES' and not source:
        raise ValueError('Select an armature to translate bones.')
    if scope in {'MESHES', 'MATERIALS', 'SHAPE_KEYS'} and not sources:
        raise ValueError('Select a mesh or an armature with meshes.')
    if source:
        _validate(source, options)
    skins = [_validate(obj, options) for obj in sources]
    bones = _bone_names(source, mapping, options) if source and scope in {'ALL', 'BONES'} else {}
    original = context.scene
    with ExitStack() as rollback:
        scene = bpy.data.scenes.new('Fixed Avatar' if options else 'Translated Avatar')
        rollback.callback(bpy.data.scenes.remove, scene)
        scene.unit_settings.system = original.unit_settings.system
        scene.unit_settings.scale_length = original.unit_settings.scale_length
        rollback.callback(setattr, context.window, 'scene', original)
        context.window.scene = scene
        rig = None
        if source:
            rig = _copy_object(scene, source, 'Armature' if options else source.name, rollback, clean=options is not None)
            rig.matrix_world = source.matrix_world
            context.view_layer.update()
            if not np.allclose(rig.matrix_world, source.matrix_world, atol=1e-6):
                raise ValueError('Remove shear from the armature transform first.')
            _rename(rig.data.bones, bones)
        materials = _material_copies(sources, mapping if scope in {'ALL', 'MATERIALS'} else None, options, rollback)
        meshes = [_mesh_copy(scene, obj, skin, rig, bones, materials, mapping, scope, options, rollback)
                  for obj, skin in zip(sources, skins)]
        context.view_layer.update()
        for copy, obj in zip(meshes, sources):
            if not np.allclose(copy.matrix_world, obj.matrix_world, atol=1e-6):
                raise ValueError(f'Blender could not preserve the transform of {obj.name}.')
        if options:
            context.view_layer.objects.active = rig
            rig.select_set(True)
            removed = _hierarchy(rig, meshes, options, mapping.values())
            rig.select_set(False)
            if options.join_meshes and len(meshes) > 1:
                meshes = [_join(context, meshes)]
                meshes[0].name = 'Body'
        for obj in meshes:
            obj.select_set(True)
        if rig:
            rig.select_set(True)
        context.view_layer.objects.active = rig or meshes[0]
        rollback.pop_all()
    count = len(meshes)
    report = f'Created {scene.name} with {count} mesh object' + ('.' if count == 1 else 's.')
    if options:
        report += f' Removed {removed} bones.'
        core = ('Hips', 'Spine', 'Head', 'Left arm', 'Right arm', 'Left leg', 'Right leg')
        missing = [name for name in core if name not in rig.data.bones]
        if missing:
            options.report({'WARNING'}, 'Incomplete humanoid. Missing bones: ' + ', '.join(missing))
    return report


class _ModelCopy(_AvatarOperation):
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.window is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        self.layout.label(text='Open the copy in a new scene. Keep the original scene intact.')
        for name in self.__annotations__:
            self.layout.prop(self, name)
        self.layout.label(text='Use exact names in JSON, for example {"顔": "Face"}.')


class EFIT_OT_fix_model(_ModelCopy, Operator):
    bl_idname = 'efit.fix_model'
    bl_label = 'Fix Model'
    bl_description = 'Copy the active rig and its meshes at rest. Rebuild humanoid parents and remove constraints and physics'

    fix_hips: BoolProperty(name='Align Hips to Legs and Spine', default=True)
    merge_weights: BoolProperty(name='Merge Root and Twist Weights', default=True)
    normalize_weights: BoolProperty(name='Normalize Deform Weights', default=True)
    remove_unused: BoolProperty(name='Remove Unused Bones and Groups', default=True)
    repair_shading: BoolProperty(name='Smooth Faces and Repair Texture Links', default=True)
    combine_materials: BoolProperty(name='Combine Equivalent Materials', default=True)
    join_meshes: BoolProperty(name='Join Meshes', default=True)
    mapping: StringProperty(name='Name Map', description='Optional JSON object of exact source and replacement names')

    def run(self, context):
        return _build(context, read_mapping(self.mapping), options=self)


class EFIT_OT_translate_avatar(_ModelCopy, Operator):
    bl_idname = 'efit.translate_avatar'
    bl_label = 'Translate Avatar'
    bl_description = 'Translate Japanese names offline on a copy of the active rig and its meshes, or selected unrigged meshes'

    scope: EnumProperty(name='Translate', items=(
        ('ALL', 'All Names', ''), ('BONES', 'Bones and Matching Groups', ''), ('MESHES', 'Mesh Objects', ''),
        ('MATERIALS', 'Materials', ''), ('SHAPE_KEYS', 'Shape Keys', ''),
    ))
    mapping: StringProperty(name='Name Map', description='Optional JSON object of exact source and replacement names')

    def run(self, context):
        return _build(context, read_mapping(self.mapping), scope=self.scope)


CLASSES = (EFIT_OT_fix_model, EFIT_OT_translate_avatar)


def draw(layout):
    layout.label(text="Opens a copy in a new scene.", icon="SCENE_DATA")
    for cls in CLASSES:
        layout.operator(cls.bl_idname)
