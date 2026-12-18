"""Budgeted, deformation-aware collapse on independent mesh copies."""

import csv
import re
from contextlib import ExitStack

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
import numpy as np

from . import fit_session, geometry

_PRESETS = {'GOOD': 70000, 'EXCELLENT': 32000, 'QUEST': 5000}
_FINGER = re.compile(r'thumb|index|middle|(?<![a-z])ring|pinky|little|finger|人指|人差|中指|小指|薬指|親指|(?-i:Ring)', re.I)


def _triangles(mesh):
    return len(mesh.loops) - 2 * len(mesh.polygons)


def _names(text, available):
    names = {s for s in next(csv.reader([text], skipinitialspace=True, strict=True)) if s}
    if missing := names - available:
        raise ValueError('Unknown selection: ' + ', '.join(sorted(missing)))
    return names


def _finger_mask(obj):
    groups = {g.index for g in obj.vertex_groups if _FINGER.search(g.name)}
    if not groups:
        return None
    vertices = obj.data.vertices
    mask = np.fromiter((any(g.group in groups and g.weight > 0 for g in v.groups) for v in vertices),
                       dtype=bool, count=len(vertices))
    return mask if mask.any() else None


def _plan(objects, options, budget):
    sizes = {o: _triangles(o.data) for o in objects}
    total = sum(sizes.values())
    if total <= budget:
        raise ValueError(f'The selection already fits: {total:,} triangles.')
    custom = options.mode == 'CUSTOM'
    protect = _names(options.protect_meshes, {o.name for o in objects}) if custom else set()
    keys = {o: o.data.shape_keys.key_blocks if o.data.shape_keys else () for o in objects}
    locked = _names(options.protect_keys, {k.name for blocks in keys.values() for k in blocks}) if custom else set()
    capacity, fingers = {}, {}
    for obj, size in sizes.items():
        blocks = keys[obj]
        if options.mode == 'SAFE' and len(blocks) > 1 or options.mode == 'HALF' and len(blocks) >= 4:
            continue
        if obj.name in protect or any(k.name in locked for k in blocks):
            continue
        if size <= 4:
            continue
        if options.protect_fingers:
            mask = _finger_mask(obj)
            if mask is not None:
                if mask.all():
                    continue
                fingers[obj] = mask
        capacity[obj] = size - 4
    # Reserve small pieces and all skipped faces before allocating any surplus.
    remaining = sum(capacity.values())
    floor = total - remaining
    if floor > budget:
        raise ValueError(f'Protected meshes and minimum sizes require at least {floor:,} triangles. Raise the target or change protection.')
    extra = budget - floor
    for obj, room in capacity.items():
        share = extra * room // remaining
        extra -= share
        remaining -= room
        # Even an initially unchanged mesh can absorb another mesh's excess.
        yield obj, 4 + share, fingers.get(obj)


def _coords(rows):
    return geometry.coordinate_buffer(rows).reshape(-1, 3)


def _motion(obj, options, target, fingers):
    """Keep seams of motion, not whole regions that translate rigidly."""
    mesh = obj.data
    count = len(mesh.vertices)
    weights = np.ones(count, dtype=np.float32)
    if fingers is not None:
        weights[fingers] = 0
    strength = options.animation_weight
    if not strength:
        return weights
    rig = obj.find_armature()
    if not rig and not mesh.shape_keys:
        return weights
    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.edges.foreach_get('vertices', edges.ravel())
    left, right = edges.T
    importance = np.zeros(count, dtype=np.float32)
    if rig:
        deform = {b.name for b in rig.data.bones if b.use_deform}
        groups = {g.index for g in obj.vertex_groups if g.name in deform}
        bone = np.full(count, -1, np.int32)
        weight = np.zeros(count, np.float32)
        for v in mesh.vertices:
            for g in v.groups:
                if g.group in groups and g.weight > weight[v.index]:
                    bone[v.index], weight[v.index] = g.group, g.weight
        change = np.where(bone[left] != bone[right], 1.0, abs(weight[left] - weight[right]))
        np.maximum.at(importance, left, change)
        np.maximum.at(importance, right, change)
    if mesh.shape_keys:
        # Discrete curvature prioritizes peaks and valleys, not just the steepest
        # slope. Flat regions of a moving panel can still collapse cheaply.
        degree = np.bincount(edges.ravel(), minlength=count).clip(min=1).astype(np.float32)
        reference = mesh.shape_keys.reference_key
        base = _coords(reference.data)
        for key in mesh.shape_keys.key_blocks:
            if key == reference:
                continue
            delta = _coords(key.data)
            if mesh.shape_keys.use_relative:
                delta -= base if key.relative_key == reference else _coords(key.relative_key.data)
                group = obj.vertex_groups.get(key.vertex_group)
                if group:
                    # A uniform raw offset can still hide a very local
                    # expression. Protect the motion after its paint mask.
                    index = group.index
                    mask = np.fromiter((next((g.weight for g in v.groups if g.group == index), 0.0)
                                        for v in mesh.vertices), dtype=np.float32, count=count)
                    delta *= mask[:, None]
            else:
                delta -= base
            diff = delta[left] - delta[right]
            laplace = np.zeros_like(delta)
            np.add.at(laplace, left, diff)
            np.add.at(laplace, right, -diff)
            curvature = np.linalg.norm(laplace, axis=1) / degree
            peak = curvature.max(initial=0)
            if peak > 1e-5 * np.abs(delta).max(initial=0):
                np.maximum(importance, curvature / peak, out=importance)
    # Keep small isolated features intact. Soft weighting handles areas that
    # exceed the reserve, including broad joint boundaries with tied scores.
    # A closed triangular surface has about two faces per vertex. Give
    # sparse deformation up to two thirds of that approximate vertex budget.
    allowance = int(strength * target / 3)
    weights *= 1.0 - 0.99 * strength * np.sqrt(importance)
    if allowance:
        # Extend a sparse lock through the low-amplitude falloff when there
        # is room. Dense motion needs sampling across the entire surface.
        for threshold in (0.001, 0.01, 0.1, 0.75):
            peaks = importance >= threshold
            if peaks.sum() <= allowance:
                weights[peaks] = 0.0
                break
    return weights


def _encode_keys(obj, keep):
    keys = obj.data.shape_keys
    if not keys:
        return []
    if not keep:
        obj.shape_key_clear()
        return []
    # Interpolate offsets as point attributes. Blender can move a collapse
    # point off its original edge, so interpolating absolute key coordinates
    # directly would add an unintended displacement to every expression.
    obj.active_shape_key_index = 0
    base = _coords(keys.reference_key.data)
    layers = []
    for key in list(keys.key_blocks)[1:]:
        layer = obj.data.attributes.new('.ecf_delta', 'FLOAT_VECTOR', 'POINT')
        layer.data.foreach_set('vector', (_coords(key.data) - base).ravel())
        layers.append(layer.name)
    return layers


def _decode_keys(mesh, layers):
    if not layers:
        return
    base = _coords(mesh.vertices)
    offset = np.empty_like(base)
    for key, name in zip(list(mesh.shape_keys.key_blocks)[1:], layers, strict=True):
        layer = mesh.attributes[name]
        layer.data.foreach_get('vector', offset.ravel())
        key.data.foreach_set('co', (base + offset).ravel())
        mesh.attributes.remove(layer)
    mesh.update()


def _collapse(obj, target, options, fingers):
    mesh = obj.data
    weights = _motion(obj, options, target, fingers)
    active_key = obj.active_shape_key_index
    layers = _encode_keys(obj, options.mode == 'SMART')
    active_group = obj.vertex_groups.active_index
    group = obj.vertex_groups.new(name='ECF collapse cost')
    obj.vertex_groups.active_index = group.index
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        bm = bmesh.from_edit_mesh(mesh)
        deform = bm.verts.layers.deform.verify()
        for v in bm.verts:
            v[deform][group.index] = float(weights[v.index])
            v.hide_set(False)
        if options.weld:
            # Do not weld coincident points with different skinning or morphs.
            deltas = [bm.verts.layers.float_vector[name] for name in layers]
            seen, merge = {}, {}
            for v in bm.verts:
                if not weights[v.index]:
                    continue
                signature = (tuple(v.co), tuple(sorted(v[deform].items())), *(tuple(v[layer]) for layer in deltas))
                if signature in seen:
                    merge[v] = seen[signature]
                else:
                    seen[signature] = v
            if merge:
                bmesh.ops.weld_verts(bm, targetmap=merge)
        bmesh.update_edit_mesh(mesh)
        bpy.ops.mesh.select_all(action='SELECT')
        count = sum(len(f.verts) - 2 for f in bm.faces)
        if count > target:
            result = bpy.ops.mesh.decimate(ratio=target / count, use_vertex_group=True, vertex_group_factor=10.0)
            if 'FINISHED' not in result:
                raise ValueError(f'Blender could not reduce {obj.name}.')
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    obj.vertex_groups.remove(group)
    if obj.vertex_groups:
        obj.vertex_groups.active_index = active_group
    _decode_keys(mesh, layers)
    if layers:
        obj.active_shape_key_index = active_key
    actual = _triangles(mesh)
    if not actual:
        raise ValueError(f'Reduction left no faces on {obj.name}. Raise the target.')
    return actual


def _discard(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def _stage(context, source, target, options, fingers, outputs):
    previous = outputs.get(source, source)
    current = _triangles(previous.data)
    if current <= target:
        return current
    if previous == source:
        if source.library or source.override_library or len(source.users_scene) > 1:
            raise ValueError(f'Make a local copy of {source.name} in this scene first.')
        if fit_session.can_remove(source):
            raise ValueError(f'Convert the Saved fit on {source.name} to a shape key first.')

    # Always start from the source. A second collapse of a staged copy would
    # interpolate expressions twice and use the wrong finger vertex indices.
    with ExitStack() as scratch:
        copy = geometry.stage_mesh(context, source, scratch, name=source.name + ' Reduced',
                                   collections=source.users_collection)
        context.view_layer.objects.active = copy
        copy.select_set(True)
        actual = _collapse(copy, target, options, fingers)
        copy.select_set(False)
        if actual >= current:
            return current
        if previous != source:
            _discard(previous)
        outputs[source] = copy
        scratch.pop_all()
    return actual


def _reduce(context, options):
    selected, active = context.selected_objects, context.active_object
    objects = [o for o in selected if o.type == 'MESH']
    budget = _PRESETS.get(options.preset, options.triangles)
    plan = list(_plan(objects, options, budget))
    # Try partial locks first so other meshes can usually compensate in one pass.
    plan.sort(key=lambda row: row[2] is None)
    before = sum(_triangles(o.data) for o in objects)
    outputs = {}
    with ExitStack() as rollback:
        @rollback.callback
        def discard_outputs():
            for copy in outputs.values():
                _discard(copy)

        try:
            for obj in selected:
                obj.select_set(False)
            # The planned shares plus the fixed meshes sum to the budget.
            # Carry Blender's actual over- or undershoot to the next share.
            excess = 0
            spare = []
            for source, share, fingers in plan:
                target = max(4, share - excess)
                actual = _stage(context, source, target, options, fingers, outputs)
                excess += actual - share
                if 4 < actual <= target:
                    spare.append((source, actual, fingers))
            # A late constraint can still need room from earlier meshes.
            for source, current, fingers in spare:
                if excess <= 0:
                    break
                target = max(4, current - excess)
                excess += _stage(context, source, target, options, fingers, outputs) - current
            after = budget + excess
            if after > budget:
                raise ValueError(f'Blender reached {after:,} triangles, above the target of {budget:,}. Raise the target or reduce protection.')
        finally:
            context.view_layer.objects.active = active
            for obj in selected:
                obj.select_set(True)
        # Hiding an original can also deselect it. Restore selection after
        # unhiding every original if publishing a later copy fails.
        rollback.callback(setattr, context.view_layer.objects, 'active', active)
        for source, copy in outputs.items():
            if source.parent in outputs:
                if source.parent_type != 'OBJECT':
                    raise ValueError(f'Use object parenting on {source.name} before reducing its parent mesh.')
                # A reduced child must follow the reduced parent, not the
                # hidden original. Both parents still have the same frame.
                copy.parent = outputs[source.parent]
                copy.matrix_parent_inverse = source.matrix_parent_inverse
            for layer in context.scene.view_layers:
                if layer != context.view_layer and copy.name in layer.objects:
                    copy.hide_set(True, view_layer=layer)
            rollback.callback(source.select_set, True)
            rollback.callback(source.hide_set, False)
            rollback.callback(setattr, source, 'hide_render', source.hide_render)
            source.hide_set(True)
            source.hide_render = True
            copy.select_set(True)
        context.view_layer.objects.active = outputs.get(active, active)
        rollback.pop_all()
    return before, after


class EFIT_OT_reduce_avatar(bpy.types.Operator):
    bl_idname = 'efit.reduce_avatar'
    bl_label = 'Reduce Triangles'
    bl_description = 'Reduce selected meshes on copies. Hide the originals in this view layer and in renders'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(name='Method', items=(
        ('SMART', 'Smart', 'Carry shape key offsets through each collapse'),
        ('SAFE', 'Safe', 'Skip meshes with expressions'),
        ('HALF', 'Half', 'Skip meshes with three or more expressions. Remove keys on reduced copies'),
        ('FULL', 'Full', 'Remove all shape keys on reduced copies'),
        ('CUSTOM', 'Custom', 'Skip named meshes and meshes with protected keys. Remove keys on other reduced copies'),
    ))
    preset: EnumProperty(name='Target', items=(('CUSTOM', 'Custom', 'Set a triangle budget'),
        ('GOOD', 'Good · 70,000', 'Legacy desktop preset'), ('EXCELLENT', 'Excellent · 32,000', 'Legacy desktop preset'),
        ('QUEST', 'Quest · 5,000', 'Legacy mobile preset')))
    triangles: IntProperty(name='Triangle budget', min=4, default=32000)
    protect_meshes: StringProperty(name='Skip meshes', description='Exact object names separated by commas')
    protect_keys: StringProperty(name='Skip meshes with keys', description='Exact shape key names separated by commas')
    protect_fingers: BoolProperty(name='Protect finger groups', default=True, description='Lock vertices weighted to finger groups')
    weld: BoolProperty(name='Weld matching duplicates', description='Merge coincident vertices only when weights and retained key offsets agree')
    animation_weight: FloatProperty(name='Protect motion', default=1.0, min=0, max=1, description='Favor changes in expression offsets and bone weights')

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and not fit_session.has_live_preview() and any(o.type == 'MESH' for o in context.selected_objects)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=400)

    def draw(self, context):
        col = self.layout.column()
        total = sum(_triangles(o.data) for o in context.selected_objects if o.type == 'MESH')
        col.label(text=f'Selected meshes: {total:,} triangles before modifiers')
        col.label(text='ECF creates copies and hides the originals.')
        col.prop(self, 'mode')
        if self.mode == 'CUSTOM':
            col.label(text='Separate exact names with commas.')
            col.prop(self, 'protect_meshes')
            col.prop(self, 'protect_keys')
        if self.mode not in {'SMART', 'SAFE'}:
            col.label(text='Reduced copies lose their shape keys.', icon='ERROR')
        col.prop(self, 'preset')
        if self.preset == 'CUSTOM':
            col.prop(self, 'triangles')
        col.prop(self, 'animation_weight', slider=True)
        col.prop(self, 'protect_fingers')
        col.prop(self, 'weld')

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}
        try:
            before, after = _reduce(context, self)
        except (ValueError, RuntimeError, csv.Error) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f'{before:,} to {after:,} triangles. ECF hid the originals.')
        return {'FINISHED'}
