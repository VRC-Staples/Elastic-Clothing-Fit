"""Offline generated avatar imports, with no dependence on a saved project."""

import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory

import bpy
import numpy as np

from elastic_fit import avatar_import


# A two-material panel facing +Z in MMD. Vertex 2 moves up 0.5 MMD units
# in the expression. Vertex 1 takes 75 percent of the child bone motion.
_PANEL = (
    (0, 0, 0, 0, 0, 1, 0, 0), (2, 0, 0, 0, 0, 1, 1, 0),
    (2, 2, 0, 0, 0, 1, 1, 1), (0, 2, 0, 0, 0, 1, 0, 1),
)


def _pmx(*, modern=True, parent=-1, vertex=2, texture='images\\face.png'):
    def text(value):
        data = value.encode('utf-16-le' if modern else 'utf-8')
        return pack('<I', len(data)) + data

    def name(value):
        return text(value) + text('')

    v = 'I' if modern else 'B'
    b = 'h' if modern else 'b'
    model = bytearray(pack('<4sf9B', b'PMX ', 2.1 if modern else 2, 8, int(not modern), 1, 4 if modern else 1, 1, 1, 2 if modern else 1, 1, 1))
    model += name('衣装') + name('') + pack('<I', 4)
    skin = (
        pack('<B' + b, 0, 0), pack('<B' + b * 2 + 'f', 1, 0, 1, 0.25),
        pack('<B' + b * 2 + 'f36x', 3, 0, 1, 0.5),
        pack('<B' + b * 4 + '4f', 4 if modern else 2, 0, 1, -1, -1, 0, 1, 0, 0),
    )
    for row, weights in zip(_PANEL, skin):
        model += pack('<8f16x', *row) + weights + pack('<f', 1)
    model += pack('<I' + v * 6, 6, 0, 1, 2, 0, 2, 3)
    model += pack('<I', 1) + text(texture) + pack('<I', 2)
    for label, index, color in [('Cotton', 0, (1, 1, 1, 1)), ('Trim', -1, (0.25, 0, 1, 0.5))]:
        model += name(label) + pack('<4f28xB20xbbBBB', *color, 1, index, -1, 0, 1, 0) + text('') + pack('<I', 3)
    model += pack('<I', 2)
    model += name('Hips') + pack('<3f' + b + 'iH' + b, 0, 0, 0, parent, 0, 0x1F, 1)
    model += name('頭') + pack('<3f' + b + 'iH3f', 0, 2, 0, 0, 0, 0x1E, 0, 0, 0)
    model += pack('<I', 2)
    model += name('Half') + pack('<BBIbf', 3, 0, 1, 1, 0.5)
    model += name('笑い') + pack('<BBI' + v + '3f', 3, 1, 1, vertex, 0, 0.5, 0)
    model += pack('<III', 0, 0, 0)
    if modern:
        model += pack('<I', 0)
    return model


def _pmd(*, morph_index=0):
    model = bytearray(pack('<3sf20s256xI', b'Pmd', 1, b'Panel', 4))
    for row, percent in zip(_PANEL, (100, 25, 50, 0)):
        model += pack('<8fHHBB', *row, 0, 1, percent, 0)
    model += pack('<I6HI', 6, 0, 1, 2, 0, 2, 3, 2)
    model += pack('<4f30xI20s', 1, 1, 1, 1, 3, b'images\\face.png')
    model += pack('<4f30xI20s', 0.25, 0, 1, 0.5, 3, b'')
    model += pack('<H', 2)
    model += pack('<20sHH3x3f', b'Hips', 65535, 1, 0, 0, 0)
    model += pack('<20sHH3x3f', '頭'.encode('cp932'), 0, 0, 0, 2, 0)
    model += pack('<HH', 0, 2)
    # Base slot 0 refers to model vertex 2, not vertex 0.
    model += pack('<20sIBI3f', b'base', 1, 0, 2, 2, 2, 0)
    model += pack('<20sIBI3f', '笑い'.encode('cp932'), 1, 3, morph_index, 0, 0.5, 0)
    model += pack('<BBIB1000xII', 0, 0, 0, 0, 0, 0)
    return model


def _gltf(path):
    binary = pack('<18f', 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0.25, 0)
    binary += bytes(12) + pack('<4f', 1, 0, 0, 0) * 3
    attributes = {'POSITION': 0, 'JOINTS_0': 2, 'WEIGHTS_0': 3}
    data = {
        'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0, 1], 'extras': {'Keep': 'overwritten'}}],
        'nodes': [{'mesh': 0, 'skin': 0}, {'name': 'Hips'}], 'skins': [{'joints': [1]}], 'buffers': [{'byteLength': len(binary)}],
        'bufferViews': [dict(buffer=0, byteOffset=offset, byteLength=size) for offset, size in ((0, 36), (36, 36), (72, 12), (84, 48))],
        'accessors': [
            dict(bufferView=0, componentType=5126, type='VEC3', count=3, min=[0, 0, 0], max=[1, 1, 0]),
            dict(bufferView=1, componentType=5126, type='VEC3', count=3, min=[0, 0, 0], max=[0, 0.25, 0]),
            dict(bufferView=2, componentType=5121, type='VEC4', count=3),
            dict(bufferView=3, componentType=5126, type='VEC4', count=3),
        ],
        'meshes': [{'extras': {'targetNames': ['Raise']}, 'primitives': [{'attributes': attributes, 'targets': [{'POSITION': 1}]}]}],
    }
    if path.suffix == '.gltf':
        data['buffers'][0]['uri'] = 'panel%20shape.bin'
        (path.parent / 'panel shape.bin').write_bytes(binary)
        return json.dumps(data).encode()
    if path.suffix == '.vrm':
        data.update(extensions={'VRMC_vrm': {'specVersion': '1.0'}}, extensionsUsed=['VRMC_vrm'], extensionsRequired=['VRMC_vrm'])
    body = json.dumps(data).encode()
    body += b' ' * (-len(body) % 4)
    return (pack('<4sIII4s', b'glTF', 2, 28 + len(body) + len(binary), len(body), b'JSON')
            + body + pack('<I4s', len(binary), b'BIN\0') + binary)


def _import(path):
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    destination = bpy.context.collection
    assert bpy.ops.efit.import_avatar(filepath=str(path)) == {'FINISHED'}, path.name
    obj = bpy.context.active_object
    assert obj and obj.type == 'MESH' and obj.select_get() and obj.name in destination.all_objects
    return obj


def _image(material):
    texture, = [node for node in material.node_tree.nodes if node.type == 'TEX_IMAGE']
    assert texture.outputs['Color'].is_linked
    return texture.image


def _check_mmd(path, contents):
    path.write_bytes(contents)
    obj = _import(path)
    mesh = obj.data
    np.testing.assert_allclose([v.co for v in mesh.vertices], [(0, 0, 0), (0.16, 0, 0), (0.16, 0, 0.16), (0, 0, 0.16)])
    for face in mesh.polygons:
        np.testing.assert_allclose(face.normal, (0, 1, 0), atol=1e-6)
        for i in face.loop_indices:
            uv = [(0, 1), (1, 1), (1, 0), (0, 0)][mesh.loops[i].vertex_index]
            np.testing.assert_allclose(mesh.uv_layers.active.data[i].uv, uv)
    assert [face.material_index for face in mesh.polygons] == [0, 1]
    assert _image(mesh.materials[0]).size[:] == (2, 2)
    np.testing.assert_allclose(mesh.materials[1].diffuse_color, (0.25, 0, 1, 0.5))
    rig = obj.parent
    assert rig and rig.select_get() and rig.data.bones['頭'].parent == rig.data.bones['Hips']
    np.testing.assert_allclose(rig.data.bones['頭'].head_local, (0, 0, 0.16))
    for i, weight in enumerate((1, 0.25, 0.5)):
        np.testing.assert_allclose(obj.vertex_groups['Hips'].weight(i), weight)
    keys = mesh.shape_keys.key_blocks
    np.testing.assert_allclose(keys['笑い'].data[2].co, (0.16, 0, 0.20))
    np.testing.assert_allclose(keys['笑い'].data[0].co, (0, 0, 0))
    if path.suffix.lower() == '.pmx':
        np.testing.assert_allclose(keys['Half'].data[2].co, (0.16, 0, 0.18))
    neutral = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    np.testing.assert_allclose(neutral.data.vertices[2].co.z, 0.16, atol=1e-6)
    keys['笑い'].value = 1
    rig.pose.bones['頭'].location.x = 0.1
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    np.testing.assert_allclose([v.co.x for v in evaluated.data.vertices], (0, 0.235, 0.21, 0.1), atol=1e-6)
    np.testing.assert_allclose(evaluated.data.vertices[2].co.z, 0.20, atol=1e-6)


def _check_native(folder):
    scene = bpy.context.scene
    scene['Keep'] = 'original'
    for suffix in ('.gltf', '.GLB', '.vrm'):
        path = folder / ('Panel' + suffix)
        model = _gltf(path)
        path.write_bytes(model)
        obj = _import(path)
        assert scene['Keep'] == 'original' and path.read_bytes() == model
        key = obj.data.shape_keys.key_blocks['Raise']
        key.value = 1
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        np.testing.assert_allclose(max((ev.matrix_world @ v.co).z for v in ev.data.vertices), 1.25, atol=1e-6)
        start = ev.matrix_world @ ev.data.vertices[0].co
        obj.find_armature().pose.bones['Hips'].location.x = 0.25
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        np.testing.assert_allclose((ev.matrix_world @ ev.data.vertices[0].co - start).length, 0.25, atol=1e-6)
    path = folder / 'Drape.obj'
    path.write_text('mtllib Fabric.mtl\no Drape\nv 0 0 0\nv 2 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl Blue\nf 1/1 2/2 3/3\n', encoding='utf-8')
    (folder / 'Fabric.mtl').write_text('newmtl Blue\nKd 1 1 1\nmap_Kd images/face.png\n', encoding='utf-8')
    obj = _import(path)
    assert obj.data.uv_layers.active and len(obj.data.polygons) == 1
    np.testing.assert_allclose(obj.data.polygons[0].area, 1)
    assert _image(obj.data.materials[0]).size[:] == (2, 2)


def _stores():
    data = bpy.data
    return (data.objects, data.collections, data.meshes, data.armatures, data.cameras, data.materials, data.images, data.actions)


def _rejected(folder):
    active = bpy.context.active_object
    selected = set(bpy.context.selected_objects)
    stores = (*_stores(), bpy.data.scenes, bpy.data.shape_keys)
    existing = [set(store) for store in stores]
    # The missing texture fails after creating the mesh and its first
    # material. Neither may remain after cancellation.
    outside = folder.parent / 'outside.png'
    outside.write_bytes((folder / 'images' / 'face.png').read_bytes())
    (folder / 'Unsafe.mtl').write_text('newmtl Material\nmap_Kd ../outside.png\n', encoding='utf-8')
    unsafe = {'asset': {'version': '2.0'}, 'images': [{'uri': '%2e%2e/outside.png'}]}
    invalid = (
        ('Missing.pmx', None), ('Wrong.pmx', _pmd()), ('Cut.pmx', _pmx()[:-1]), ('Cut.pmd', _pmd()[:-1]),
        ('Cycle.pmx', _pmx(parent=1)), ('BadMorph.pmx', _pmx(vertex=4)), ('BadMorph.pmd', _pmd(morph_index=1)),
        ('Oversize.pmd', pack('<3sf276xI', b'Pmd', 1, 0xffffffff)), ('External.pmx', _pmx(texture='../outside.png')),
        ('MissingTexture.pmx', _pmx(texture='missing.png')), ('Bad.glb', b'glTF'), ('External.gltf', json.dumps(unsafe).encode()),
        ('Unsafe.obj', b'mtllib Unsafe.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'),
        ('Empty.obj', b'v 0 0 0\n'), ('Other.txt', b'not a model'),
    )
    for name, contents in invalid:
        path = folder / name
        if contents is not None:
            path.write_bytes(contents)
        assert bpy.ops.efit.import_avatar(filepath=str(path)) == {'CANCELLED'}, name
        assert bpy.context.active_object == active and set(bpy.context.selected_objects) == selected, name
        assert all(set(store) == old for store, old in zip(stores, existing)), name


def check():
    window = bpy.context.window
    original = window.scene
    stores = _stores()
    before = [set(store) for store in stores]
    scene = bpy.data.scenes.new('ECF avatar imports')
    window.scene = scene
    try:
        with TemporaryDirectory() as scratch:
            folder = Path(scratch) / 'Avatar files'
            (folder / 'images').mkdir(parents=True)
            texture = folder / 'images' / 'face.png'
            image = bpy.data.images.new('Color', width=2, height=2)
            image.filepath_raw = str(texture)
            image.file_format = 'PNG'
            image.save()
            bpy.data.images.remove(image)
            _check_mmd(folder / 'Avatar.pmx', _pmx())
            collection = bpy.data.collections.new('Import destination')
            scene.collection.children.link(collection)
            layer = scene.view_layers.new('Import layer')
            window.view_layer = layer
            layer.active_layer_collection = layer.layer_collection.children[collection.name]
            _check_mmd(folder / 'Avatar 2.PMX', _pmx(modern=False))
            _check_mmd(folder / 'Avatar.pmd', _pmd())
            _check_native(folder)
            _rejected(folder)
            avatar_import.import_model(bpy.context, folder / 'Avatar.pmx', pack=True)
            packed = _image(bpy.context.active_object.data.materials[0])
            assert packed.packed_file and packed.packed_file.data == texture.read_bytes()
    finally:
        window.scene = original
        bpy.data.scenes.remove(scene)
        for store, old in zip(stores, before):
            for item in set(store) - old:
                store.remove(item, do_unlink=True)
