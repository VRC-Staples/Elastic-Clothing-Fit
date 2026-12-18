"""Generated shader, face assignment and external PNG cases."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy
import numpy as np

from elastic_fit import avatar_materials, saved_fit


def _mesh(name, materials):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], [],
                     [(0, 1, 2), (0, 1, 3), (1, 2, 3), (2, 0, 3)])
    for material in materials:
        mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _shader(material):
    return next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")


def _image_node(material):
    return next(node for node in material.node_tree.nodes if node.type == "TEX_IMAGE")


def _select(active, *others):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def _reject(operator, reason, **kwargs):
    try:
        result = operator(**kwargs)
    except RuntimeError as exc:
        assert reason in str(exc), str(exc)
    else:
        assert result == {"CANCELLED"}, result


def _repair(original):
    selected = _mesh("Selected", [original])
    outside = _mesh("Outside", [original])
    uv = selected.data.uv_layers.new()
    for loop in selected.data.loops:
        uv.data[loop.index].uv = (loop.vertex_index, 1)
    flip = avatar_materials.flip_faces
    materials = set(bpy.data.materials)

    def fail_on_second_mesh(mesh, indices, rollback):
        flip(mesh, indices, rollback)
        if mesh == outside.data:
            raise RuntimeError("Interrupted repair")

    _select(selected, outside)
    with patch.object(avatar_materials, "flip_faces", fail_on_second_mesh):
        _reject(bpy.ops.efit.repair_materials, "Interrupted repair", recalculate_normals=True)
    assert set(bpy.data.materials) == materials
    for obj in (selected, outside):
        assert obj.active_material == original and obj.data.polygons[0].normal.z > 0.99
        assert not any(face.use_smooth for face in obj.data.polygons)
    _select(selected)
    other_scene = bpy.data.scenes.new("Linked avatar")
    try:
        other_scene.collection.objects.link(selected)
        _reject(bpy.ops.efit.repair_materials, "separate copy")
        assert selected.active_material == original and not any(face.use_smooth for face in selected.data.polygons)
    finally:
        bpy.data.scenes.remove(other_scene)
    assert bpy.ops.efit.repair_materials(recalculate_normals=True) == {"FINISHED"}
    for loop in selected.data.loops:
        assert uv.data[loop.index].uv.x == loop.vertex_index
    repaired = selected.active_material
    assert repaired != original and outside.active_material == original
    assert not _shader(original).inputs["Base Color"].is_linked
    for socket, output in (("Base Color", "Color"), ("Alpha", "Alpha")):
        source = _shader(repaired).inputs[socket].links[0].from_socket
        assert source == _image_node(repaired).outputs[output]
    assert all(face.use_smooth for face in selected.data.polygons)
    assert selected.data.polygons[0].normal.z < -0.99
    assert outside.data.polygons[0].normal.z > 0.99
    assert bpy.ops.efit.repair_materials(alpha_mode="OPAQUE", shading="FLAT") == {"FINISHED"}
    alpha = _shader(selected.active_material).inputs["Alpha"]
    assert not alpha.is_linked and alpha.default_value == 1
    assert not any(face.use_smooth for face in selected.data.polygons)
    assert _shader(repaired).inputs["Alpha"].is_linked

    custom = _mesh("Custom normals", [original])
    custom.data.normals_split_custom_set([(0, 1, 0)] * len(custom.data.loops))
    _select(outside, custom)
    _reject(bpy.ops.efit.repair_materials, "custom normals", recalculate_normals=True)
    for obj in (outside, custom):
        assert obj.active_material == original and obj.data.polygons[0].normal.z > 0.99
    assert custom.data.has_custom_normals
    _select(custom)
    assert bpy.ops.efit.repair_materials(recalculate_normals=False) == {"FINISHED"}
    assert custom.active_material != original and custom.data.has_custom_normals

    coordinates = np.array([v.co[:] for v in outside.data.vertices], dtype=np.float64)
    with ExitStack() as rollback, saved_fit.stage_preview(outside, coordinates, rollback):
        rollback.pop_all()
    _select(outside)
    _reject(bpy.ops.efit.repair_materials, "Saved fit", recalculate_normals=True)
    assert outside.active_material == original and outside.data.polygons[0].normal.z > 0.99
    assert bpy.ops.efit.repair_materials() == {"FINISHED"}
    assert np.array_equal(saved_fit.restore_coordinates(outside), coordinates.ravel())
    return repaired


def _combine(repaired):
    twin = repaired.copy()
    _image_node(twin).location.x += 500
    rough = repaired.copy()
    _shader(rough).inputs["Roughness"].default_value = 0.13
    other_link = repaired.copy()
    tree = other_link.node_tree
    tree.links.new(_image_node(other_link).outputs["Alpha"], _shader(other_link).inputs["Base Color"])
    other_image = repaired.copy()
    _image_node(other_image).image = bpy.data.images.new("Different", width=1, height=1)
    animated = repaired.copy()
    animated.keyframe_insert(data_path="roughness", frame=3)
    clipped = repaired.copy()
    _image_node(clipped).extension = "CLIP"
    culled = repaired.copy()
    culled.use_backface_culling = not repaired.use_backface_culling
    distinct = [rough, other_link, other_image, animated, clipped, culled]
    selected = _mesh("Clothing", [repaired, twin, *distinct])
    second = _mesh("Trim", [twin])
    outside = _mesh("Other", [twin])
    for face, index in zip(selected.data.polygons, [0, 2, 1, 3]):
        face.material_index = index
    selected.active_material_index = 3
    _select(selected, second)
    remap = avatar_materials.remap_slots

    def fail_after_remap(*args):
        remap(*args)
        raise RuntimeError("Interrupted remap")

    with patch.object(avatar_materials, "remap_slots", fail_after_remap):
        _reject(bpy.ops.efit.combine_materials, "Interrupted remap")
    assert list(selected.data.materials) == [repaired, twin, *distinct]
    assert selected.active_material_index == 3
    assert [face.material_index for face in selected.data.polygons] == [0, 2, 1, 3]
    assert second.active_material == twin
    assert bpy.ops.efit.combine_materials() == {"FINISHED"}
    assert list(selected.data.materials) == [repaired, *distinct]
    assert selected.active_material == other_link
    assert [selected.data.materials[face.material_index] for face in selected.data.polygons] == [
        repaired, rough, repaired, other_link,
    ]
    assert second.active_material == repaired and outside.active_material == twin
    shared = bpy.data.objects.new("Shared", second.data)
    bpy.context.collection.objects.link(shared)
    _select(outside, second)
    _reject(bpy.ops.efit.combine_materials, "single-user")
    assert outside.active_material == twin and shared.active_material == repaired


def _png(repaired, directory):
    color = bpy.data.images.new("Albedo", width=1, height=1, alpha=True)
    color.pixels[:] = [0.35, 0.72, 0.52, 0.65]
    color.pack()
    albedo = repaired.copy()
    _image_node(albedo).image = color
    selected = _mesh("Textured", [repaired, albedo, repaired])
    selected.active_material_index = 2
    outside = _mesh("Original", [repaired])
    _select(selected)
    original = _image_node(repaired).image
    occupied = directory / f"{original.name}.png"
    occupied.write_bytes(b"existing file")
    assert bpy.ops.efit.convert_textures_png(directory=str(directory)) == {"FINISHED"}
    assert selected.active_material_index == 2
    assert selected.data.materials[0] == selected.data.materials[2] != repaired
    image = _image_node(selected.active_material).image
    path = Path(image.filepath)
    assert image != original and outside.active_material == repaired
    converted = _image_node(selected.data.materials[1]).image
    assert converted != color and color.packed_file and converted.file_format == "PNG"
    assert all(abs(a - b) < 0.01 for a, b in zip(converted.pixels[:], color.pixels[:]))
    assert _image_node(repaired).image == original and not original.filepath
    assert occupied.read_bytes() == b"existing file"
    assert path.parent == directory and path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert tuple(image.size) == (2, 1) and image.colorspace_settings.is_data
    assert all(abs(a - b) < 0.01 for a, b in zip(image.pixels[:], original.pixels[:]))
    _select(outside)
    assert bpy.ops.efit.convert_textures_png(directory=str(directory), relink=False) == {"FINISHED"}
    assert outside.active_material == repaired and len(list(directory.glob("*.png"))) == 4


def check():
    original_active = bpy.context.view_layer.objects.active
    original_selection = tuple(bpy.context.selected_objects)
    collections = (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.actions)
    before = [set(collection) for collection in collections]
    try:
        image = bpy.data.images.new("Fabric", width=2, height=1, alpha=True)
        image.colorspace_settings.name = "Non-Color"
        image.pixels[:] = [0.2, 0.4, 0.6, 1, 0.8, 0.2, 0.6, 0.5]
        material = bpy.data.materials.new("Fabric")
        if bpy.app.version < (5, 0, 0):
            material.use_nodes = True
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        repaired = _repair(material)
        _combine(repaired)
        with TemporaryDirectory() as directory:
            _png(repaired, Path(directory))
    finally:
        for collection, existing in zip(collections, before):
            for block in set(collection) - existing:
                collection.remove(block, do_unlink=True)
        for obj in original_selection:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = original_active
