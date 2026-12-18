"""Disposable avatar fixtures for the Tools operators."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector
import numpy as np

from elastic_fit import avatar_fbx, avatar_mesh


def _select(active, *others):
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def _object(name, data):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _mesh(name):
    mesh = bpy.data.meshes.new(name)
    # One side has inconsistent winding. The centroid lies inside all four planes.
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)], [],
        [(0, 1, 2), (0, 1, 3), (0, 3, 2), (1, 2, 3)],
    )
    uv = mesh.uv_layers.new(name="UVMap")
    for i, loop in enumerate(mesh.loops):
        uv.data[i].uv = (loop.vertex_index / 4, i // 3 / 4)
    mesh.update()
    return _object(name, mesh)


def _rig(name):
    rig = _object(name, bpy.data.armatures.new(name))
    _select(rig)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        root = rig.data.edit_bones.new("Root")
        root.head, root.tail = (0, 0, 0), (0, 0, 1)
        tip = rig.data.edit_bones.new("Tip")
        tip.head, tip.tail, tip.parent = (0, 0, 1), (0.5, 0, 2), root
        tip.use_connect = True
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    return rig


def _bind(obj, rig):
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    obj.vertex_groups.new(name="Root").add([0, 1, 2, 3], 1.0, "REPLACE")


def _expression(obj):
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Smile")
    key.data[1].co.y = 0.25
    return key


def _check_normals():
    obj = _mesh("Normals")
    mesh = obj.data
    mesh.normals_split_custom_set([tuple(face.normal) for face in mesh.polygons for _ in face.loop_indices])
    key = _expression(obj)
    other = _mesh("Not selected")
    untouched = [tuple(face.vertices) for face in other.data.polygons]
    _select(obj)
    for operator, direction in ((bpy.ops.efit.recalculate_normals, 1), (bpy.ops.efit.flip_normals, -1)):
        assert operator() == {"FINISHED"}
        if hasattr(mesh, "calc_normals_split"):
            mesh.calc_normals_split()
        for face in mesh.polygons:
            assert direction * face.normal.dot(face.center - Vector((0.25, 0.5, 0.75))) > 0
            for i in face.loop_indices:
                loop = mesh.loops[i]
                assert tuple(mesh.uv_layers[0].data[i].uv) == (loop.vertex_index / 4, face.index / 4)
                if hasattr(mesh, "corner_normals"):
                    assert mesh.corner_normals[i].vector.dot(face.normal) > 0.999
        assert tuple(key.data[1].co) == (1, 0.25, 0)
        assert [tuple(face.vertices) for face in other.data.polygons] == untouched

    # Refuse the whole selection before touching the first valid mesh.
    shared = _object("Other user", other.data)
    _select(obj, other)
    before = [tuple(face.vertices) for face in mesh.polygons]
    assert bpy.ops.efit.flip_normals() == {"CANCELLED"}
    assert [tuple(face.vertices) for face in mesh.polygons] == before
    assert shared.data == other.data
    bpy.data.objects.remove(shared, do_unlink=True)


def _world_points(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.asarray([evaluated.matrix_world @ vertex.co for vertex in evaluated.data.vertices])


def _bone_ends(rig):
    return np.asarray([rig.matrix_world @ p for bone in rig.data.bones for p in (bone.head_local, bone.tail_local)])


def _check_transforms():
    rig = _rig("Transform rig")
    rig.location = (1, -2, 3)
    rig.rotation_euler.y = 0.35
    rig.scale = (2, 3, 4)
    body = _mesh("Parent and skin")
    body.parent = rig
    body.matrix_parent_inverse = Matrix.Translation((-1, 0.5, 0))
    body.rotation_euler.x = -0.4  # Nonuniform parent scale makes this a sheared world frame.
    body.location = (1, 1, 1)
    _bind(body, rig)
    key = _expression(body)
    key.value = 0.75
    clothing = _mesh("Skin only")
    clothing.location = (4, 5, 6)
    clothing.scale = (-1, 2, 0.5)
    _bind(clothing, rig)
    attachment = _mesh("Bone child")
    attachment.parent = rig
    attachment.parent_type = "BONE"
    attachment.parent_bone = "Tip"
    helper = _object("Unrelated empty", None)
    helper.parent = rig
    helper.location = (1, 0, -1)
    standalone = _mesh("Other model")
    standalone.location = (1, -4, 2)
    standalone.delta_location = (0.5, 0, -0.5)
    standalone.delta_rotation_euler.x = 0.2
    standalone.delta_scale = (0.5, 2, 1)
    other_rig = _rig("Other rig")
    other_rig.location = (2, 1, 0)
    _select(body)
    bpy.context.view_layer.update()
    points = {obj: _world_points(obj) for obj in (body, clothing, attachment, standalone)}
    bones = _bone_ends(rig)
    other_bones = _bone_ends(other_rig)
    helper_world = helper.matrix_world.copy()
    key_world = body.matrix_world @ key.data[1].co

    shared = _object("Shared skin", clothing.data)
    assert bpy.ops.efit.apply_transforms(scope="RIG") == {"CANCELLED"}
    assert tuple(rig.location) == (1, -2, 3)
    bpy.data.objects.remove(shared, do_unlink=True)

    rig.scale.z = 1e-7
    assert bpy.ops.efit.apply_transforms(scope="RIG") == {"CANCELLED"}
    assert tuple(rig.data.bones["Root"].tail_local) == (0, 0, 1)
    rig.scale.z = 4
    if hasattr(key, "lock_shape"):
        key.lock_shape = True
        assert bpy.ops.efit.apply_transforms(scope="RIG") == {"CANCELLED"}
        assert tuple(key.data[1].co) == (1, 0.25, 0)
        key.lock_shape = False

    # The driver lives on Key, not the mesh object. Resetting the rig would
    # turn off the expression despite baking the correct key coordinates.
    driver = key.driver_add("value").driver
    driver.type = "AVERAGE"
    variable = driver.variables.new()
    variable.type = "TRANSFORMS"
    target = variable.targets[0]
    target.id = rig
    target.transform_type = "LOC_X"
    posed = _world_points(body)
    assert not np.allclose(posed, points[body])
    assert bpy.ops.efit.apply_transforms(scope="RIG") == {"CANCELLED"}
    np.testing.assert_array_equal(_world_points(body), posed)
    assert tuple(rig.location) == (1, -2, 3)
    key.driver_remove("value")
    # A separate model can also read this rig through a single RNA property.
    external = _expression(standalone)
    driver = external.driver_add("value").driver
    driver.type = "AVERAGE"
    target = driver.variables.new().targets[0]
    target.id = rig
    target.data_path = "location[0]"
    before = _world_points(standalone)
    assert bpy.ops.efit.apply_transforms(scope="RIG") == {"CANCELLED"}
    np.testing.assert_array_equal(_world_points(standalone), before)
    external.driver_remove("value")
    external.value = 0
    # A custom-property slider does not read the channels being reset.
    rig["smile"] = 0.75
    driver = key.driver_add("value").driver
    driver.type = "AVERAGE"
    target = driver.variables.new().targets[0]
    target.id = rig
    target.data_path = '["smile"]'

    rig.data.bones["Root"].bbone_segments = 5
    root = rig.pose.bones["Root"]
    for channel, value in (("bbone_curveinx", 0.5), ("bbone_scaleout", (2, 1, 1))):
        original = getattr(root, channel)
        original = original[:] if channel == "bbone_scaleout" else original
        setattr(root, channel, value)
        posed = _world_points(body)
        assert root.matrix_basis.is_identity
        assert bpy.ops.efit.apply_transforms(scope="ALL") == {"CANCELLED"}
        np.testing.assert_array_equal(_world_points(body), posed)
        np.testing.assert_array_equal(_bone_ends(rig), bones)
        assert tuple(rig.scale) == (2, 3, 4)
        setattr(root, channel, original)
    rig.data.bones["Root"].bbone_segments = 1

    # Baking translation moves the local mirror plane. Baking scale changes
    # the shell thickness. Neither failure may partially bake the other targets.
    guarded = _mesh("Modifier stack")
    _bind(guarded, rig)
    for scope, kind, x, scale in (("RIG", "MIRROR", 3, 1), ("ALL", "SOLIDIFY", 0, 2)):
        guarded.location.x = x
        guarded.scale = (scale,) * 3
        modifier = guarded.modifiers.new(kind, kind)
        before = _world_points(guarded)
        assert bpy.ops.efit.apply_transforms(scope=scope) == {"CANCELLED"}
        np.testing.assert_array_equal(_world_points(guarded), before)
        assert guarded.location.x == x and tuple(guarded.scale) == (scale,) * 3
        assert tuple(rig.location) == (1, -2, 3) and tuple(clothing.location) == (4, 5, 6)
        np.testing.assert_array_equal(_bone_ends(rig), bones)
        assert tuple(key.data[1].co) == (1, 0.25, 0)
        guarded.modifiers.remove(modifier)

    # Interrupt the commit only once the writes are visible in Blender.
    # An earlier validation failure would leave the same pristine scene.
    winding = [tuple(face.vertices) for face in clothing.data.polygons]
    interrupted = False

    class InterruptCommit(ExitStack):
        def pop_all(self):
            nonlocal interrupted
            if (tuple(rig.location) == (0, 0, 0)
                    and tuple(rig.data.bones["Root"].head_local) == (1, -2, 3)
                    and tuple(clothing.data.vertices[0].co) == (4, 5, 6)
                    and [tuple(face.vertices) for face in clothing.data.polygons] != winding
                    and tuple(key.data[1].co) != (1, 0.25, 0)):
                interrupted = True
                raise RuntimeError("Interrupted transform commit")
            return super().pop_all()

    with patch.object(avatar_mesh, "ExitStack", InterruptCommit):
        result = bpy.ops.efit.apply_transforms(scope="RIG")
    assert interrupted, "Apply Transforms never reached the fault after baking the meshes and rig"
    assert result == {"CANCELLED"}
    assert tuple(rig.location) == (1, -2, 3) and tuple(clothing.scale) == (-1, 2, 0.5)
    assert tuple(key.data[1].co) == (1, 0.25, 0)
    assert [tuple(face.vertices) for face in clothing.data.polygons] == winding
    np.testing.assert_array_equal(helper.matrix_world, helper_world)
    np.testing.assert_array_equal(_bone_ends(rig), bones)
    for obj, expected in points.items():
        np.testing.assert_array_equal(_world_points(obj), expected)

    assert bpy.ops.efit.apply_transforms(scope="RIG") == {"FINISHED"}
    assert tuple(standalone.location) == (1, -4, 2) and tuple(other_rig.location) == (2, 1, 0)
    for obj in (rig, body, clothing, attachment):
        np.testing.assert_allclose(obj.matrix_world, np.eye(4), atol=2e-6)
    for obj, expected in points.items():
        np.testing.assert_allclose(_world_points(obj), expected, atol=4e-6, err_msg=obj.name)
    np.testing.assert_allclose(key.data[1].co, key_world, atol=2e-6)
    np.testing.assert_allclose(helper.matrix_world, helper_world, atol=2e-6)
    np.testing.assert_allclose(_bone_ends(rig), bones, atol=2e-6)
    assert body.parent == rig and clothing.modifiers[0].object == rig and attachment.parent_bone == "Tip"
    assert bpy.ops.efit.apply_transforms(scope="ALL") == {"FINISHED"}
    np.testing.assert_allclose(standalone.matrix_world, np.eye(4), atol=2e-6)
    assert tuple(standalone.location) == tuple(standalone.rotation_euler) == (0, 0, 0)
    assert tuple(standalone.scale) == (1, 1, 1)
    np.testing.assert_allclose(_world_points(standalone), points[standalone], atol=2e-6)
    np.testing.assert_allclose(other_rig.matrix_world, np.eye(4), atol=2e-6)
    np.testing.assert_allclose(_bone_ends(other_rig), other_bones, atol=2e-6)
    rig["smile"] = 0.25
    rig.update_tag()
    assert not np.allclose(_world_points(body), points[body])


def _textured(obj, path):
    image = bpy.data.images.new("Avatar Color", width=2, height=2)
    image.generated_color = (0.8, 0.3, 0.2, 1.0)
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    material = bpy.data.materials.new("Avatar fabric")
    if material.node_tree is None:
        material.use_nodes = True
    nodes = material.node_tree.nodes
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    obj.data.materials.append(material)
    return texture


def _check_texture_sources(folder, node, source):
    original = node.image
    # A generated packed PNG can have a Blender-relative name but no file.
    atlas = bpy.data.images.new(f"{folder.name}_atlas.png", width=1, height=1, alpha=True)
    atlas.pixels[:] = [0.2, 0.7, 0.3, 1.0]
    atlas.update()
    atlas.pack()
    atlas.filepath_raw = "//" + atlas.name
    atlas.packed_files[0].filepath = atlas.filepath_raw
    node.image = atlas
    path = folder / "atlas.fbx"
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(path), embed_textures=False) == {"CANCELLED"}
    assert not path.exists()
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(path), embed_textures=True) == {"FINISHED"}
    assert atlas.packed_file.data in path.read_bytes()

    # COPY flattens folder names. Two different payloads cannot share a
    # media name, but using one image on two sockets is safe.
    tree = node.id_data
    other = tree.nodes.new("ShaderNodeTexImage")
    shader = next(item for item in tree.nodes if item.type == "BSDF_PRINCIPLED")
    tree.links.new(other.outputs["Color"], shader.inputs["Roughness"])
    other.image = atlas
    shared = folder / "shared.fbx"
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(shared), embed_textures=True) == {"FINISHED"}
    assert atlas.packed_file.data in shared.read_bytes()
    duplicate = bpy.data.images.new("Other color", width=1, height=1)
    duplicate.pixels[:] = [0.9, 0.1, 0.2, 1.0]
    duplicate.update()
    duplicate.pack()
    duplicate.filepath_raw = "//other/" + atlas.name
    duplicate.packed_files[0].filepath = duplicate.filepath_raw
    other.image = duplicate
    collision = folder / "collision.fbx"
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(collision), embed_textures=True) == {"CANCELLED"}
    assert not collision.exists()
    duplicate.filepath_raw = "//other/roughness.png"
    duplicate.packed_files[0].filepath = duplicate.filepath_raw
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(collision), embed_textures=True) == {"FINISHED"}
    exported = collision.read_bytes()
    assert atlas.packed_file.data in exported and duplicate.packed_file.data in exported
    tree.nodes.remove(other)

    # The file exists beside the library, not beside the importing project.
    library = folder / "fabric.blend"
    original.filepath_raw = "//" + source.name
    bpy.data.libraries.write(str(library), {original})
    original.filepath_raw = str(source)
    with bpy.data.libraries.load(str(library), link=True) as (_, linked):
        linked.images = [original.name]
    image, = linked.images
    assert image.library and image.filepath.startswith("//") and not image.packed_file
    assert Path(bpy.path.abspath(image.filepath, library=image.library)).samefile(source)
    node.image = image
    path = folder / "library.fbx"
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(path), embed_textures=True) == {"CANCELLED"}
    assert not path.exists()
    node.image = original


def _check_fbx(folder):
    rig = _rig("Export rig")
    obj = _mesh("Export mesh")
    obj.parent = rig
    _bind(obj, rig)
    _expression(obj)
    texture = folder / f"{folder.name}_color.png"
    node = _textured(obj, texture)
    _select(rig, obj)
    expected = _world_points(obj)
    for embed in (False, True):
        path = folder / ("embedded.fbx" if embed else "linked.fbx")
        assert bpy.ops.efit.export_avatar_fbx(filepath=str(path), embed_textures=embed) == {"FINISHED"}
        assert (texture.read_bytes() in path.read_bytes()) == embed
    occupied = folder / "keep.fbx"
    occupied.write_bytes(b"not an export")
    assert bpy.ops.efit.export_avatar_fbx(filepath=str(occupied)) == {"CANCELLED"}
    assert occupied.read_bytes() == b"not an export"
    _check_texture_sources(folder, node, texture)
    texture.unlink()
    missing = folder / "missing.fbx"
    for embed in (False, True):
        assert bpy.ops.efit.export_avatar_fbx(filepath=str(missing), embed_textures=embed) == {"CANCELLED"}
        assert not missing.exists()

    old = set(bpy.context.scene.objects)
    objects = set(bpy.data.objects)
    meshes = set(bpy.data.meshes)
    materials = set(bpy.data.materials)
    active, selected = bpy.context.active_object, set(bpy.context.selected_objects)

    render = bpy.context.scene.render
    render.fps, render.fps_base = 24, 1.001
    rate = render.fps, render.fps_base

    def legacy_import(*, use_anim):
        render.fps, render.fps_base = 30, 1.0
        if outcome != "FINISHED":
            partial = _mesh("Interrupted import")
            partial.data.materials.append(bpy.data.materials.new("Interrupted material"))
            bpy.data.objects.new("Not linked yet", bpy.data.meshes.new("Not linked yet"))
            bpy.data.meshes.new("Incomplete geometry")
            _select(partial)
            if outcome == "ERROR":
                raise RuntimeError("Interrupted import")
        return {outcome}

    for outcome, animated in (("CANCELLED", True), ("ERROR", True), ("FINISHED", False), ("FINISHED", True)):
        try:
            avatar_fbx._import_fbx(bpy.context, legacy_import, folder / "embedded.fbx", {"use_anim": animated})
        except ValueError as exc:
            assert outcome == "CANCELLED" and "could not import" in str(exc), exc
        except RuntimeError as exc:
            assert outcome == "ERROR" and "Interrupted import" in str(exc), exc
        else:
            assert outcome == "FINISHED", "Accepted an incomplete FBX import"
        expected_rate = (30, 1) if outcome == "FINISHED" and animated else rate
        assert (render.fps, render.fps_base) == expected_rate
        assert set(bpy.context.scene.objects) == old and set(bpy.data.meshes) == meshes
        assert set(bpy.data.objects) == objects and set(bpy.data.materials) == materials
        assert bpy.context.active_object == active and set(bpy.context.selected_objects) == selected
    render.fps, render.fps_base = rate
    assert bpy.ops.efit.import_avatar_fbx(filepath=str(folder / "embedded.fbx")) == {"FINISHED"}
    assert (render.fps, render.fps_base) == rate
    imported = set(bpy.context.scene.objects) - old
    mesh, = [item for item in imported if item.type == "MESH"]
    armature, = [item for item in imported if item.type == "ARMATURE"]
    assert {bone.name for bone in armature.data.bones} == {"Root", "Tip"}
    assert any(mod.type == "ARMATURE" and mod.object == armature for mod in mesh.modifiers)
    assert mesh.vertex_groups["Root"].weight(1) > 0.999
    assert "Smile" in mesh.data.shape_keys.key_blocks
    np.testing.assert_allclose(_world_points(mesh), expected, atol=3e-5)

    # Use an independent animated FBX to distinguish the two import presets.
    animated = _mesh("Motion")
    _select(animated)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 3
    for frame, x in ((1, 0), (3, 2)):
        animated.location.x = x
        animated.keyframe_insert(data_path="location", frame=frame)
    motion = folder / "motion.fbx"
    assert bpy.ops.export_scene.fbx(
        filepath=str(motion), use_selection=True, bake_anim=True,
        bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False,
    ) == {"FINISHED"}
    for preset in ("AVATAR", "ANIMATED"):
        old = set(scene.objects)
        assert bpy.ops.efit.import_avatar_fbx(filepath=str(motion), preset=preset) == {"FINISHED"}
        avatar, = [item for item in set(scene.objects) - old if item.type == "MESH"]
        scene.frame_set(1)
        start = avatar.matrix_world.translation.copy()
        scene.frame_set(3)
        distance = (avatar.matrix_world.translation - start).length
        np.testing.assert_allclose(distance, 0 if preset == "AVATAR" else 2, atol=1e-5, err_msg=preset)
        scene.frame_set(2)
        np.testing.assert_allclose(animated.location.x, 1, atol=1e-5, err_msg="Existing action was retimed")
        np.testing.assert_allclose((avatar.matrix_world.translation - start).length,
                                   0 if preset == "AVATAR" else 1, atol=1e-5, err_msg=preset)


def check():
    window = bpy.context.window
    original = window.scene
    collections = (
        bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.materials,
        bpy.data.images, bpy.data.actions, bpy.data.collections, bpy.data.libraries,
    )
    existing = [set(collection) for collection in collections]
    scene = bpy.data.scenes.new("ECF Avatar Cases")
    window.scene = scene
    try:
        _check_normals()
        _check_transforms()
        with TemporaryDirectory() as directory:
            _check_fbx(Path(directory))
    finally:
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        window.scene = original
        bpy.data.scenes.remove(scene)
        for collection, old in zip(collections, existing):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)
