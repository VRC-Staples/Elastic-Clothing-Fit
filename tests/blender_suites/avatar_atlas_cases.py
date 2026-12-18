"""Sample a generated atlas at known texels, including seams and gutters."""

from contextlib import ExitStack
from unittest.mock import patch

import bpy
import numpy as np

from elastic_fit import avatar_atlas


def _material(mesh, name):
    material = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        material.use_nodes = True
    mesh.materials.append(material)
    return material, _surface(material)


def _surface(material):
    return material.node_tree.get_output_node('ALL').inputs['Surface'].links[0].from_node


def _texture(mesh, name, width, height, colors, extension, *, non_color=False, link_alpha=True):
    material, shader = _material(mesh, name)
    tree = material.node_tree
    node = tree.nodes.new('ShaderNodeTexImage')
    image = bpy.data.images.new(name, width, height, alpha=True)
    if non_color:
        image.colorspace_settings.name = 'Non-Color'
    image.pixels[:] = colors.ravel()
    image.update()
    node.image = image
    node.extension = extension
    tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
    if link_alpha:
        tree.links.new(node.outputs['Alpha'], shader.inputs['Alpha'])
    return material, node


def _reject(message, **options):
    try:
        result = bpy.ops.efit.create_atlas(**options)
    except RuntimeError as error:
        assert message in str(error), str(error)
    else:
        assert result == {'CANCELLED'}, f"Atlas ignored {message}"


def _sample_atlas(obj):
    mesh = obj.data
    # The same vertex belongs to corners on two different UV islands.
    points = [(x, y, 0) for x in range(6) for y in (0, 1)]
    mesh.from_pydata(points, [], [(2*x, 2*x+2, 2*x+3, 2*x+1) for x in range(5)])
    red = np.array([[1, 0, 0, 1], [0, 1, 0, 0.25], [0, 0, 1, 0.5],
                    [1, 1, 0, 0.75], [1, 0, 1, 0], [0, 1, 1, 1]], dtype=np.float32)
    blue = red[::-1].copy()
    a, node_a = _texture(mesh, 'ECF Red, Green', 3, 2, red, 'REPEAT')
    keep, keep_shader = _material(mesh, 'ECF Unchosen')
    noise = keep.node_tree.nodes.new('ShaderNodeTexNoise')
    keep.node_tree.links.new(noise.outputs['Color'], keep_shader.inputs['Base Color'])
    b, node_b = _texture(mesh, 'ECF Blue', 2, 3, blue, 'EXTEND')
    flat, flat_shader = _material(mesh, 'ECF Gray')
    flat_shader.inputs['Base Color'].default_value = (0.18, 0.18, 0.18, 1)
    flat_shader.inputs['Roughness'].default_value = 0.875
    for face, slot in zip(mesh.polygons, [0, 2, 1, 0, 3]):
        face.material_index = slot
    mesh.uv_layers.new(name='Export')
    detail = mesh.uv_layers.new(name='Detail')
    detail.active_render = True
    uv = mesh.uv_layers['Export']
    uv_node = b.node_tree.nodes.new('ShaderNodeUVMap')
    uv_node.uv_map = uv.name
    b.node_tree.links.new(uv_node.outputs['UV'], node_b.inputs['Vector'])
    quad = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    original = np.tile(quad, (5, 1))
    original[4:8] = quad[::-1]
    original[8:12] += 1.25
    uv.data.foreach_set('uv', original.ravel())
    source = np.tile(quad, (5, 1))
    source[12:16] += (5.25, -1)
    source[16:] = 0  # The unused render map must not collapse the gray quad on UV0.
    detail.data.foreach_set('uv', source.ravel())
    mesh.update()

    materials, images = set(bpy.data.materials), set(bpy.data.images)
    peer = obj.copy()
    try:
        _reject('single-user')
    finally:
        bpy.data.objects.remove(peer)
    _reject(keep.name)
    _reject("16 px", materials=b.name, padding=8, max_size=16)
    assert mesh.materials[:] == [a, keep, b, flat]
    np.testing.assert_array_equal([corner.uv[:] for corner in uv.data], original)
    assert set(bpy.data.materials) == materials and set(bpy.data.images) == images

    names = f'"{a.name}", {b.name}, {flat.name}'
    wire = obj.modifiers.new('Alternate wire material', 'WIREFRAME')
    try:
        wire.material_offset = 1
        _reject(wire.name, materials=names, padding=2)
        assert mesh.materials[:] == [a, keep, b, flat]
        np.testing.assert_array_equal([corner.uv[:] for corner in uv.data], original)
    finally:
        obj.modifiers.remove(wire)
    remap = avatar_atlas.remap_slots

    def fail_after_remap(*args):
        remap(*args)
        raise RuntimeError('Interrupted atlas')

    with patch.object(avatar_atlas, 'remap_slots', fail_after_remap):
        _reject('Interrupted atlas', materials=names, padding=2)
    assert mesh.materials[:] == [a, keep, b, flat]
    assert [face.material_index for face in mesh.polygons] == [0, 2, 1, 0, 3]
    np.testing.assert_array_equal([corner.uv[:] for corner in uv.data], original)
    assert set(bpy.data.materials) == materials and set(bpy.data.images) == images
    assert bpy.ops.efit.create_atlas(materials=names, padding=2) == {'FINISHED'}
    assert obj.data == mesh and len(mesh.materials) == 3
    first, second, untouched, repeat, gray = (mesh.materials[face.material_index] for face in mesh.polygons)
    assert first == second == repeat and untouched == keep and gray != first
    assert keep_shader.inputs['Base Color'].links[0].from_node == noise
    shader = _surface(first)
    texture = shader.inputs['Base Color'].links[0].from_node
    assert shader.inputs['Alpha'].links[0].from_node == texture
    assert shader.inputs['Alpha'].links[0].from_socket.name == 'Alpha'
    assert texture.inputs['Vector'].links[0].from_node.uv_map == 'Export'
    image = texture.image
    assert image.packed_file.data.startswith(b'\x89PNG\r\n\x1a\n')
    assert image.filepath.endswith('.png') and image.filepath == image.packed_files[0].filepath
    gray_shader = _surface(gray)
    assert gray_shader.inputs['Base Color'].links[0].from_node.image == image
    assert gray_shader.inputs['Roughness'].default_value == 0.875
    assert not gray_shader.inputs['Alpha'].is_linked
    # The two sources remain available to other meshes and keep their original pixels.
    for node, expected in [(node_a, red), (node_b, blue)]:
        assert node.image in images
        np.testing.assert_allclose(node.image.pixels[:], expected.ravel(), atol=1/255)
    np.testing.assert_array_equal([corner.uv[:] for corner in detail.data], source)
    values = np.asarray([corner.uv[:] for corner in uv.data])
    np.testing.assert_array_equal(values[8:12], original[8:12])
    coords = values * image.size[:]
    width, height = image.size
    rgba = np.asarray(image.pixels[:]).reshape(height, width, 4)
    x, y = np.rint(coords[0]).astype(int)
    np.testing.assert_allclose(coords[:4], (x, y) + quad * (3, 2), atol=1e-5)
    np.testing.assert_allclose(coords[12:16], (x + 0.75, y) + quad * (3, 2), atol=1e-5)
    np.testing.assert_allclose(rgba[y:y+2, x:x+3], red.reshape(2, 3, 4), atol=1/255)
    np.testing.assert_allclose(rgba[y, x-2:x], red[1:3], atol=1/255)
    np.testing.assert_allclose(rgba[y, x+3], red[0], atol=1/255)
    x, y = np.rint(coords[7]).astype(int)
    np.testing.assert_allclose(coords[4:8], (x, y) + quad[::-1] * (2, 3), atol=1e-5)
    np.testing.assert_allclose(rgba[y:y+3, x:x+2], blue.reshape(3, 2, 4), atol=1/255)
    np.testing.assert_allclose(rgba[y-2, x-2], blue[0], atol=1/255)
    np.testing.assert_allclose(rgba[y+4, x+3], blue[-1], atol=1/255)
    np.testing.assert_allclose(coords[16:] - coords[16], quad, atol=1e-5)
    x, y = coords[16].astype(int)
    np.testing.assert_allclose(rgba[y, x], (0.461, 0.461, 0.461, 1), atol=1/255)


def _flat_only(obj):
    mesh = obj.data
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0)], [], [(0, 1, 2), (2, 3, 0), (1, 4, 2)])
    first, shader = _material(mesh, 'ECF Flat')
    shader.inputs['Base Color'].default_value = (0, 1, 0, 1)
    second, _ = _material(mesh, 'ECF Skip')
    _, red = _material(mesh, 'ECF Red')
    red.inputs['Base Color'].default_value = (1, 0, 0, 1)
    mesh.polygons[1].material_index = 1
    mesh.polygons[2].material_index = 2
    assert bpy.ops.efit.create_atlas(selected=(True, False, True) + (False,) * 29) == {'FINISHED'}
    assert mesh.materials[0] != first and mesh.materials[mesh.polygons[1].material_index] == second
    for index, color in ((0, [0, 1, 0, 1]), (2, [1, 0, 0, 1])):
        face = mesh.polygons[index]
        corners = np.asarray([mesh.uv_layers[0].data[i].uv[:] for i in face.loop_indices])
        assert abs(np.linalg.det(corners[1:] - corners[0])) > 1e-5, 'Atlas collapsed a UV triangle'
        texture = _surface(mesh.materials[face.material_index]).inputs['Base Color'].links[0].from_node
        width, height = texture.image.size
        pixels = np.asarray(texture.image.pixels[:]).reshape(height, width, 4)
        for sample in (corners.mean(axis=0), *corners):
            assert np.all((0 <= sample) & (sample < 1))
            x, y = np.floor(sample * (width, height)).astype(int)
            np.testing.assert_allclose(pixels[y, x], color, atol=1/255)


def _non_color(obj):
    mesh = obj.data
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2), (2, 3, 0)])
    color = np.array([0.2, 0.4, 0.6, 0.25], dtype=np.float32)
    for linked in (False, True):
        _texture(mesh, 'ECF Data', 1, 1, color, 'EXTEND', non_color=True, link_alpha=linked)
    mesh.polygons[1].material_index = 1
    uv = mesh.uv_layers.new()
    uv.data.foreach_set('uv', np.tile(np.array([0, 0, 1, 0, 0, 1], dtype=np.float32), 2))
    assert bpy.ops.efit.create_atlas(padding=1) == {'FINISHED'}
    for face, linked in zip(mesh.polygons, (False, True)):
        shader = _surface(mesh.materials[face.material_index])
        texture = shader.inputs['Base Color'].links[0].from_node
        assert shader.inputs['Alpha'].is_linked == linked
        if linked:
            assert shader.inputs['Alpha'].links[0].from_socket == texture.outputs['Alpha']
        image = texture.image
        width, height = image.size
        x, y = np.rint(np.asarray(uv.data[face.loop_start].uv) * (width, height)).astype(int)
        pixels = np.asarray(image.pixels[:]).reshape(height, width, 4)
        expected = [0.48453, 0.66519, 0.79774, 0.25 if linked else 1]
        np.testing.assert_allclose(pixels[y, x], expected, atol=1/255)
        np.testing.assert_allclose(pixels[y-1, x-1], expected, atol=1/255)


def _image_memory(obj):
    mesh = obj.data
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    material, node = _texture(mesh, 'ECF Crop', 320, 256, np.ones(320 * 256 * 4, dtype=np.float32), 'REPEAT')
    uv = mesh.uv_layers.new()
    images, materials = set(bpy.data.images), set(bpy.data.materials)
    with patch.object(avatar_atlas, '_IMAGE_BUDGET', 1024 ** 2):
        # A tiny crop still reads the full source. Conversely, a tiny source
        # repeated over a wide UV range can overflow the atlas budget alone.
        # In the middle case each image fits separately, not together.
        for size, span in ((None, 1 / 256), (224, 0.625), (1, 320)):
            if size:
                node.image.scale(size, size)
            original = np.array([0, 0, span, 0, 0, span], dtype=np.float32)
            uv.data.foreach_set('uv', original)
            _reject('MiB', padding=1)
            np.testing.assert_array_equal([corner.uv[:] for corner in uv.data], original.reshape(3, 2))
            assert mesh.materials[:] == [material]
            assert set(bpy.data.images) == images and set(bpy.data.materials) == materials
        uv.data.foreach_set('uv', np.array([0, 0, 1, 0, 0, 1], dtype=np.float32))
        assert bpy.ops.efit.create_atlas(padding=1) == {'FINISHED'}


def check():
    context = bpy.context
    previous = context.view_layer.objects.active
    with ExitStack() as cleanup:
        for collection in (bpy.data.images, bpy.data.materials, bpy.data.meshes, bpy.data.objects):
            before = set(collection)
            def remove_new(data=collection, existing=before):
                for item in set(data) - existing:
                    data.remove(item, do_unlink=True)
            cleanup.callback(remove_new)
        cleanup.callback(setattr, context.view_layer.objects, 'active', previous)
        for case in (_sample_atlas, _flat_only, _non_color, _image_memory):
            mesh = bpy.data.meshes.new('ECF Atlas Strip')
            obj = bpy.data.objects.new('ECF Atlas Strip', mesh)
            context.scene.collection.objects.link(obj)
            context.view_layer.objects.active = obj
            obj.select_set(True)
            case(obj)
