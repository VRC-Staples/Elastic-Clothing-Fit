"""Read a Source reference SMD. Keep corner normals and UVs separate from the skin."""

from math import isfinite
import re

import bpy
from mathutils import Euler, Matrix, Vector


# Source character models conventionally use inches. Both applications use Z up.
_UNIT = 0.0254


def _lines(stream):
    for line in stream:
        text = line.partition('//')[0].strip()
        if text:
            yield text


def _section(lines, name):
    if next(lines, '') != name:
        raise ValueError(f'Expected the {name} section in the reference SMD.')
    for line in lines:
        if line == 'end':
            return
        yield line
    raise ValueError(f'Unterminated {name} section in the SMD.')


def _numbers(columns):
    values = tuple(map(float, columns))
    if not all(isfinite(x) and abs(x) < 1e12 for x in values):
        raise ValueError('Invalid SMD coordinate or weight.')
    return values


def _skeleton(lines):
    if next(lines, '') != 'version 1':
        raise ValueError('Use a version 1 reference SMD.')
    nodes = {}
    names = set()
    for line in _section(lines, 'nodes'):
        match = re.fullmatch(r'(\d+)\s+"([^"]+)"\s+(-?\d+)', line)
        if not match:
            raise ValueError('Expected a numbered, quoted SMD bone name and parent ID.')
        index, name, parent = match.groups()
        index = int(index)
        if index in nodes or name in names or len(name.encode()) > 63 or len(nodes) >= 4096:
            raise ValueError('Use unique bone IDs and names of at most 63 bytes in the SMD.')
        nodes[index] = name, int(parent)
        names.add(name)
    local = {}
    for line in _section(lines, 'skeleton'):
        if line == 'time 0' and not local:
            continue
        fields = line.split()
        if len(fields) != 7 or fields[0] == 'time':
            raise ValueError('Use the reference SMD, not an animation sequence.')
        index = int(fields[0])
        if index in local:
            raise ValueError('Duplicate SMD bone pose.')
        values = _numbers(fields[1:])
        local[index] = Matrix.Translation(Vector(values[:3]) * _UNIT) @ Euler(values[3:]).to_matrix().to_4x4()
    if not nodes or nodes.keys() != local.keys():
        raise ValueError('The SMD must include a reference pose for every bone.')
    # IDs need not be sequential or in parent order. Resolve each ancestor once.
    rest = {}
    for index in nodes:
        chain = {}
        while index != -1 and index not in rest:
            if index not in nodes or index in chain:
                raise ValueError('Invalid parent or cycle in the SMD skeleton.')
            chain[index] = nodes[index][1]
            index = chain[index]
        for child, parent in reversed(chain.items()):
            rest[child] = local[child] if parent == -1 else rest[parent] @ local[child]
    return nodes, rest


def _corner(line, nodes):
    fields = line.split()
    if len(fields) < 9:
        raise ValueError('Incomplete SMD triangle.')
    parent = int(fields[0])
    values = _numbers(fields[1:9])
    count = int(fields[9]) if len(fields) > 9 else 0
    if not 0 <= count <= len(nodes) or len(fields) not in (9, 10 + 2 * count) or parent not in nodes:
        raise ValueError('Invalid SMD skin binding.')
    weights = {}
    for i in range(10, len(fields), 2):
        bone, weight = int(fields[i]), float(fields[i + 1])
        if bone not in nodes or not 0 <= weight <= 1:
            raise ValueError('Unknown SMD bone or invalid weight.')
        if weight:
            weights[bone] = weights.get(bone, 0) + weight
    total = sum(weights.values())
    if total > 1.0001:
        raise ValueError('SMD weights exceed 100%.')
    if total < 1:
        weights[parent] = weights.get(parent, 0) + 1 - total
    return tuple(x * _UNIT for x in values[:3]), tuple(sorted(weights.items())), values[3:6], values[6:]


def import_smd(context, path):
    # The shared avatar importer owns rollback and the final selection.
    vertices, rows, faces, normals, uvs, slots, materials = {}, [], [], [], [], [], {}
    with path.open(encoding='utf-8-sig') as stream:
        lines = _lines(stream)
        nodes, rest = _skeleton(lines)
        data = _section(lines, 'triangles')
        for label in data:
            if len(faces) >= 500_000:
                raise ValueError('Split the reference SMD into files with at most 500,000 triangles.')
            slots.append(materials.setdefault(label, len(materials)))
            face = []
            for _ in range(3):
                point, weights, normal, uv = _corner(next(data, ''), nodes)
                key = point, weights
                if key not in vertices:
                    vertices[key] = len(rows)
                    rows.append(point)
                face.append(vertices[key])
                normals.append(normal)
                uvs.append(uv)
            if len(set(face)) != 3 or len(materials) > 32767:
                raise ValueError('Degenerate SMD face or too many materials.')
            faces.append(face)
        if not faces or next(lines, None):
            raise ValueError('Expected a reference SMD ending with triangles.')

    armature = bpy.data.armatures.new(path.stem)
    rig = bpy.data.objects.new(path.stem + ' Rig', armature)
    context.collection.objects.link(rig)
    context.view_layer.update()
    context.view_layer.objects.active = rig
    rig.select_set(True)
    if bpy.ops.object.mode_set(mode='EDIT') != {'FINISHED'}:
        raise ValueError('Cannot edit the imported SMD armature.')
    try:
        for index, matrix in rest.items():
            name, parent = nodes[index]
            bone = armature.edit_bones.new(name)
            if parent != -1:
                bone.parent = armature.edit_bones[nodes[parent][0]]
            bone.tail = (0, _UNIT, 0)
            bone.matrix = matrix
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    if set(armature.bones.keys()) != {name for name, _ in nodes.values()}:
        raise ValueError('Blender could not keep all the SMD bones.')

    mesh = bpy.data.meshes.new(path.stem)
    obj = bpy.data.objects.new(path.stem, mesh)
    context.collection.objects.link(obj)
    mesh.from_pydata(rows, [], faces)
    for label in materials:
        mesh.materials.append(bpy.data.materials.new(label))
    for face, slot in zip(mesh.polygons, slots):
        face.material_index = slot
        face.use_smooth = True
    layer = mesh.uv_layers.new()
    for corner, uv in zip(layer.data, uvs):
        corner.uv = uv
    mesh.normals_split_custom_set(normals)
    if hasattr(mesh, 'use_auto_smooth'):
        mesh.use_auto_smooth = True
    groups = {}
    for (_, weights), row in vertices.items():
        for index, weight in weights:
            if index not in groups:
                groups[index] = obj.vertex_groups.new(name=nodes[index][0])
            groups[index].add([row], min(weight, 1), 'REPLACE')
    obj.parent = rig
    obj.modifiers.new('Armature', 'ARMATURE').object = rig
    return 'Imported the reference mesh and rig. Assign textures to the material slots in Blender.'
