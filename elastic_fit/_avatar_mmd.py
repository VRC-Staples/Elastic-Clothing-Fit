"""Build the mesh, rest skeleton and expression sliders of an MMD avatar."""

import bpy
from mathutils import Vector
import numpy as np

from ._avatar_files import local_file
from ._mmd import read_model


def _material(source, folder, images):
    material = bpy.data.materials.new(source.name)
    if bpy.app.version < (5, 0, 0):
        material.use_nodes = True
    material.diffuse_color = source.color
    material.use_backface_culling = not source.two_sided
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED')
    color = shader.inputs['Base Color']
    alpha = shader.inputs['Alpha']
    color.default_value = source.color
    alpha.default_value = source.color[3]
    if source.texture:
        path = local_file(folder, source.texture)
        if path not in images:
            images[path] = bpy.data.images.load(str(path), check_existing=False)
        texture = tree.nodes.new('ShaderNodeTexImage')
        texture.location = (-700, 300)
        texture.image = images[path]
        base = texture.outputs['Color']
        if source.color[:3] != (1, 1, 1):
            tint = tree.nodes.new('ShaderNodeMixRGB')
            tint.location = (-370, 300)
            tint.blend_type = 'MULTIPLY'
            tint.inputs[0].default_value = 1
            tint.inputs[2].default_value = source.color
            tree.links.new(base, tint.inputs[1])
            base = tint.outputs[0]
        tree.links.new(base, color)
        opacity = texture.outputs['Alpha']
        if source.color[3] != 1:
            multiply = tree.nodes.new('ShaderNodeMath')
            multiply.location = (-370, 0)
            multiply.operation = 'MULTIPLY'
            multiply.inputs[1].default_value = source.color[3]
            tree.links.new(opacity, multiply.inputs[0])
            opacity = multiply.outputs[0]
        tree.links.new(opacity, alpha)
    if (source.texture or source.color[3] < 1) and not hasattr(material, 'surface_render_method'):
        material.blend_method = 'HASHED'
    return material


def _mesh(model, name, collection, folder):
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(model.vertices))
    mesh.vertices.foreach_set('co', model.vertices.ravel())
    mesh.loops.add(model.faces.size)
    mesh.loops.foreach_set('vertex_index', model.faces.ravel())
    mesh.polygons.add(len(model.faces))
    mesh.polygons.foreach_set('loop_start', np.arange(0, model.faces.size, 3, dtype=np.int32))
    if bpy.app.version < (3, 6, 0):
        mesh.polygons.foreach_set('loop_total', np.full(len(model.faces), 3, dtype=np.int32))
    mesh.polygons.foreach_set('use_smooth', np.ones(len(model.faces), dtype=bool))
    mesh.update(calc_edges=True)
    uv = mesh.uv_layers.new(name='UVMap', do_init=False)
    uv.data.foreach_set('uv', model.uv[model.faces].ravel())
    mesh.normals_split_custom_set_from_vertices(model.normals)
    if bpy.app.version < (4, 1, 0):
        mesh.use_auto_smooth = True
    images = {}
    for source in model.materials:
        mesh.materials.append(_material(source, folder, images))
    if len(model.materials) > 1:
        slots = np.repeat(np.arange(len(model.materials), dtype=np.int32), [m.triangles for m in model.materials])
        mesh.polygons.foreach_set('material_index', slots)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def _rig(context, model, name):
    rig = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    context.collection.objects.link(rig)
    context.view_layer.objects.active = rig
    rig.select_set(True)
    if 'FINISHED' not in bpy.ops.object.mode_set(mode='EDIT'):
        raise ValueError('Blender could not open the new rig in Edit Mode.')
    try:
        bones = []
        for source in model.bones:
            bone = rig.data.edit_bones.new(source.name)
            bone.head = source.head
            if source.target >= 0:
                bone.tail = model.bones[source.target].head
            else:
                bone.tail = bone.head + Vector(source.offset)
            # MMD permits point bones. Blender deletes zero-length edit bones.
            if bone.length < 1e-4:
                bone.tail = bone.head + Vector((0, 0, 0.04))
            bones.append(bone)
        for source, bone in zip(model.bones, bones):
            if source.parent >= 0:
                bone.parent = bones[source.parent]
        names = [bone.name for bone in bones]
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    if len(rig.data.bones) != len(names) or any(name not in rig.data.bones for name in names):
        raise ValueError('Blender could not preserve every MMD bone.')
    return rig, names


def _skin(obj, rig, names, model):
    obj.parent = rig
    obj.modifiers.new('Armature', 'ARMATURE').object = rig
    groups = [obj.vertex_groups.new(name=name) for name in names]
    for ids, weights in zip(model.bone_ids.T, model.weights.T):
        # Most MMD vertices have one full weight. Batch those by bone. ADD
        # preserves the sum when two source slots reference the same bone.
        rigid = np.flatnonzero(weights == 1)
        if len(rigid):
            rigid = rigid[np.argsort(ids[rigid])]
            for rows in np.split(rigid, np.flatnonzero(np.diff(ids[rigid])) + 1):
                groups[ids[rows[0]]].add(rows.tolist(), 1, 'ADD')
        for i in np.flatnonzero((weights > 0) & (weights < 1)):
            groups[ids[i]].add([int(i)], float(weights[i]), 'ADD')


def _expressions(obj, model):
    if not model.expressions:
        return
    obj.shape_key_add(name='Basis', from_mix=False)
    points = np.empty_like(model.vertices, order='C')
    for expression in model.expressions:
        points[:] = model.vertices
        # Several children of a group can move the same vertex.
        np.add.at(points, expression.vertices, expression.delta)
        if not np.isfinite(points).all():
            raise ValueError(f'Invalid expression coordinates in {expression.name}.')
        key = obj.shape_key_add(name=expression.name, from_mix=False)
        key.value = 0  # Blender 5.2 creates new keys at full strength.
        key.data.foreach_set('co', points.ravel())


def build(context, path):
    model = read_model(path)
    name = model.name or path.stem
    obj = _mesh(model, name, context.collection, path.parent)
    if model.bones:
        rig, names = _rig(context, model, name + ' Rig')
        _skin(obj, rig, names, model)
    _expressions(obj, model)
    notes = []
    if model.linearized:
        notes.append('Used linear weights for SDEF or QDEF.')
    if model.skipped_morphs:
        notes.append(f'Skipped {model.skipped_morphs} morphs without a vertex shape key equivalent.')
    return ' '.join(notes)
