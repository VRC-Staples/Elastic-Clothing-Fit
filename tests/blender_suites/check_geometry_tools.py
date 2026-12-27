"""Bounded contracts for material split/join and parented armature merges."""

from collections import Counter
from itertools import product
import json

import bpy
from mathutils import Vector
import numpy as np

from elastic_fit.avatar_mesh import InputConflict, operation_errors
from elastic_fit.geometry import local_correction, temporary_mesh
from elastic_fit.pipeline import _build_body_bvh, _measure_body_surface, _proxy_samples


def select(*objects):
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def mesh_object(name, points, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def face_signature(obj):
    mesh = obj.data
    uv = mesh.uv_layers.active.data
    signature = Counter()
    for face in mesh.polygons:
        corners = tuple(
            (tuple(obj.matrix_world @ mesh.vertices[mesh.loops[i].vertex_index].co), tuple(uv[i].uv))
            for i in face.loop_indices
        )
        # Blender may rotate the first loop but must not reverse the face.
        first = corners.index(min(corners))
        signature[mesh.materials[face.material_index].name, corners[first:] + corners[:first]] += 1
    return signature


def check_split_join(labels):
    old_objects = set(bpy.context.scene.objects)
    old_meshes = set(bpy.data.meshes)
    # Three faces share edges in a strip. Their materials need not be contiguous.
    points = [(x, y, 0) for x in range(4) for y in (0, 1)]
    faces = [(2 * x, 2 * x + 2, 2 * x + 3, 2 * x + 1) for x in range(3)]
    obj = mesh_object("ECF_ContractStrip", points, faces)
    materials = [bpy.data.materials.new(f"ECF_ContractMaterial{index}") for index in range(2)]
    try:
        for material in materials:
            obj.data.materials.append(material)
        # Each quad starts at its lower-left corner and has its own UV island,
        # so even a shared vertex has a different UV on each side of the seam.
        uv = obj.data.uv_layers.new(name="UVMap")
        expected = Counter()
        for x, label in enumerate(labels):
            face = obj.data.polygons[x]
            face.material_index = label
            island = tuple(((2 * x + u) / 8, v / 2) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)))
            for i, coord in zip(face.loop_indices, island, strict=True):
                uv.data[i].uv = coord
            corners = tuple((points[index], coord) for index, coord in zip(faces[x], island, strict=True))
            expected[materials[label].name, corners] += 1
        select(obj)
        settings = bpy.context.scene.efit_props
        settings.mesh_split_mode = "BY_MATERIAL"
        settings.mesh_join_merge = False
        assert bpy.ops.efit.mesh_split() == {"FINISHED"}, f"Material split {labels} did not finish"
        outputs = set(bpy.context.scene.objects) - old_objects
        assert len(outputs) == len(set(labels)), f"Material split {labels} did not produce one object per used material"
        split_faces = Counter()
        for output in outputs:
            signature = face_signature(output)
            assert len({name for name, _ in signature}) == 1, f"Material split mixed faces {labels}"
            split_faces.update(signature)
        assert split_faces == expected, f"Material split changed face geometry, winding, UVs or materials {labels}"
        if len(outputs) > 1:
            select(*sorted(outputs, key=lambda part: part.name))
            assert bpy.ops.efit.mesh_join() == {"FINISHED"}, f"Mesh join {labels} did not finish"
            (joined,) = set(bpy.context.scene.objects) - old_objects
            assert face_signature(joined) == expected, f"Mesh join changed face geometry, winding, UVs or materials {labels}"
        else:
            select(obj)
            assert not bpy.ops.efit.mesh_join.poll(), "Join must require two meshes"
    finally:
        for output in set(bpy.context.scene.objects) - old_objects:
            bpy.data.objects.remove(output, do_unlink=True)
        for mesh in set(bpy.data.meshes) - old_meshes:
            bpy.data.meshes.remove(mesh)
        for material in materials:
            bpy.data.materials.remove(material)


def rig(name, root_name, child_name, translation):
    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    obj.location.x = translation
    bpy.context.scene.collection.objects.link(obj)
    select(obj)
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    root = data.edit_bones.new(root_name)
    root.head, root.tail = (0, 0, 0), (0, 0, 1)
    child = data.edit_bones.new(child_name)
    child.head, child.tail = (0, 0, 1), (0, 0, 2)
    child.parent = root
    assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}
    return obj


def world_matrix(obj):
    return tuple(tuple(row) for row in obj.matrix_world)


def posed_world_vertices(obj):
    posed = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return [tuple(posed.matrix_world @ vertex.co) for vertex in posed.data.vertices]


def check_merge(merge_bones, collision, translation, has_modifier, reflected):
    old_objects = set(bpy.context.scene.objects)
    old_rigs = set(bpy.data.armatures)
    base = rig("ECF_ContractBase", "Root", "Base Bone", 4)
    donor = rig("ECF_ContractDonor", "root" if collision else "Donor Root", "Donor Bone", translation)
    if reflected:
        donor.scale.x = -1
    child = mesh_object("ECF_ContractDonorMesh", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    donor_name = donor.name
    child_mesh = child.data
    try:
        child.parent = donor
        child.location = (8, 1, 2)
        modifier = child.modifiers.new("Donor binding", "ARMATURE") if has_modifier else None
        if modifier is not None:
            modifier.object = donor
        bpy.context.view_layer.update()
        before = world_matrix(child)
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature = base
        settings.merge_target_armature = donor
        settings.merge_align_first = False
        settings.merge_bones = merge_bones
        case = (merge_bones, collision, translation, has_modifier, reflected)
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}, f"Armature merge failed {case}"
        bpy.context.view_layer.update()
        assert child.parent == base, f"Armature merge lost parent {case}"
        if reflected:
            # Decomposing a negative scale can include a half turn in float32.
            np.testing.assert_allclose(world_matrix(child), before, atol=5e-7, rtol=0, err_msg=str(case))
        else:
            assert world_matrix(child) == before, f"Armature merge changed world transform {case}"
        if modifier is not None:
            assert modifier.object == base, f"Armature merge did not retarget child modifier {case}"
        assert (bpy.data.objects.get(donor_name) is None) == merge_bones, f"Armature merge incorrectly removed or retained donor {case}"
        names = {"Root", "Base Bone"}
        if merge_bones:
            root_name = "Root" if collision else "Donor Root"
            names.update((root_name, "Donor Bone"))
            bone = base.data.bones.get("Donor Bone")
            assert bone is not None and bone.parent.name == root_name, f"Armature merge lost hierarchy {case}"
            assert tuple(base.matrix_world @ bone.head_local) == (translation, 0, 1), f"Armature merge moved a donor bone {case}"
        assert set(base.data.bones.keys()) == names, f"Armature merge changed the wrong bones {case}"
    finally:
        for obj in set(bpy.context.scene.objects) - old_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(child_mesh)
        for data in set(bpy.data.armatures) - old_rigs:
            bpy.data.armatures.remove(data)


def check_edit_isolation():
    # Blender enters multi-object Edit Mode by default. A second selected
    # mesh must neither be cut nor lose its selection during Split.
    before = set(bpy.data.objects), set(bpy.data.meshes)
    try:
        points = [(x, y, z) for z in (0, 2) for x, y in ((0, 0), (1, 0), (0, 1))]
        faces = [(0, 1, 2), (3, 4, 5)]
        target, other = [mesh_object(name, points, faces) for name in ("Target", "Unrelated")]
        select(target, other)
        settings = bpy.context.scene.efit_props
        settings.mesh_split_mode = "LOOSE_PARTS"
        assert bpy.ops.efit.mesh_split() == {"FINISHED"}
        assert len(target.data.polygons) == 1 and len(other.data.polygons) == 2
        assert bpy.context.active_object == target and other.select_get() and bpy.context.mode == "OBJECT"

        shared = other.copy()
        bpy.context.scene.collection.objects.link(shared)
        select(target, other)
        assert bpy.ops.efit.mesh_join() == {"CANCELLED"}
        assert shared.data == other.data and len(target.data.polygons) == 1 and len(other.data.polygons) == 2
        select(other)
        assert bpy.ops.efit.mesh_split() == {"CANCELLED"}
        assert shared.data == other.data and len(shared.data.polygons) == 2
    finally:
        for obj in set(bpy.data.objects) - before[0]:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in set(bpy.data.meshes) - before[1]:
            bpy.data.meshes.remove(mesh)


def _check_mask_binding():
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Body", "Root", "Spine", 4)
        donor = rig("Jacket", "Root", "Sleeve", 0)
        panel = mesh_object("Mask panel", [(1, 0, 0)], [])
        panel.parent = donor
        skin = panel.modifiers.new("Skin", "ARMATURE")
        skin.object = donor
        mask = panel.vertex_groups.new(name="Spine")
        mask.add([0], 1, "REPLACE")
        p = bpy.context.scene.efit_props
        p.merge_source_armature, p.merge_target_armature = base, donor
        p.merge_align_first = True
        for merge in (False, True):
            p.merge_bones = merge
            assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}
            assert panel.parent == donor and skin.object == donor and "Sleeve" not in base.data.bones
            assert mask.name == "Spine" and mask.weight(0) == 1
        # Matching bone names do not imply a binding if deformation was off.
        donor.data.bones["Sleeve"].name = "spine"
        donor.data.bones["spine"].use_deform = False
        mask.name = "spine"
        assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}
        assert donor.location.x == 0 and mask.name == "spine"
        base.pose.bones["Spine"].location.x = 0.5
        posed = panel.evaluated_get(bpy.context.evaluated_depsgraph_get())
        np.testing.assert_allclose(posed.matrix_world @ posed.data.vertices[0].co, (1, 0, 0), atol=1e-6)
        base.pose.bones["Spine"].location.x = 0
        # Envelope-only retargeting neither binds nor renames this group.
        skin.use_vertex_groups = False
        skin.use_bone_envelopes = True
        envelope_mask = panel.vertex_groups.new(name="Envelope mask")
        envelope_mask.add([0], 0.5, "REPLACE")
        skin.vertex_group = envelope_mask.name
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}
        assert panel.parent == base and skin.object == base
        assert skin.use_bone_envelopes and not skin.use_vertex_groups
        assert mask.name == "spine" and mask.weight(0) == 1
        assert skin.vertex_group == "Envelope mask" and envelope_mask.weight(0) == 0.5
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def check_merge_bindings():
    # Casing is ignored only for matching bones. Blender binds groups by
    # exact name, and a modifier does not imply an object parent.
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Base", "Root", "Spine", 4)
        donor = rig("Donor", "root", "spine", 0)
        outer = mesh_object("Container", [], [])
        outer.scale = (2, 1, 1)
        donor.parent = outer
        child = mesh_object("Panel", [(0, 0, 0)], [])
        child.parent = donor
        child.rotation_euler.z = 0.5
        loose = mesh_object("Loose", [(1, 0, 0)], [])
        skin = loose.modifiers.new("Skin", "ARMATURE")
        skin.object = donor
        loose.vertex_groups.new(name="root").add([0], 1, "REPLACE")
        conflict = loose.vertex_groups.new(name="Root")
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature, settings.merge_target_armature = base, donor
        settings.merge_bones = settings.merge_align_first = True
        bpy.context.view_layer.update()
        original = child.matrix_world.copy()
        assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}
        bpy.context.view_layer.update()
        assert child.parent == donor and child.matrix_world == original and skin.object == donor
        assert donor.location.x == loose.location.x == 0 and loose.vertex_groups["root"].weight(0) == 1
        loose.vertex_groups.remove(conflict)
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}
        bpy.context.view_layer.update()
        original.translation.x += 4
        np.testing.assert_allclose(child.matrix_world, original, atol=1e-6)
        assert child.parent == base and loose.parent is None and skin.object == base
        assert loose.location.x == 4 and loose.vertex_groups["Root"].weight(0) == 1
        base.pose.bones["Root"].location.x = 0.5
        posed = loose.evaluated_get(bpy.context.evaluated_depsgraph_get())
        np.testing.assert_allclose(posed.matrix_world @ posed.data.vertices[0].co, (5.5, 0, 0), atol=1e-6)
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def _check_unsupported_donor_user(mixed):
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Base", "Root", "Spine", 4)
        donor = rig("Donor", "root", "spine", 0)
        child = mesh_object("Panel", [(1, 0, 0)], [])
        child.parent = donor
        skin = child.modifiers.new("Skin", "ARMATURE")
        skin.object = donor
        group = child.vertex_groups.new(name="root")
        group.add([0], 0.75, "REPLACE")
        owner = child if mixed else mesh_object("Unrelated mirror", [(1, 0, 0)], [])
        mirror = owner.modifiers.new("Mirror", "MIRROR")
        mirror.mirror_object = donor
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature, settings.merge_target_armature = base, donor
        settings.merge_bones = settings.merge_align_first = True
        bpy.context.view_layer.update()
        original = world_matrix(child), world_matrix(donor)
        donor_name = donor.name

        assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}, f"Accepted donor used by mirror (mixed={mixed})"
        bpy.context.view_layer.update()
        assert bpy.data.objects.get(donor_name) == donor
        assert mirror.mirror_object == donor and skin.object == donor and child.parent == donor
        assert group.name == "root" and group.weight(0) == 0.75
        assert (world_matrix(child), world_matrix(donor)) == original
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def _check_deform_rebinding(merge, matched):
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Base", "Root", "Spine", 4)
        bone = "spine" if matched else "Sleeve"
        donor = rig("Donor", "root", bone, 0)
        base.data.bones["Spine"].use_deform = False
        child = mesh_object("Panel", [(1, 0, 1)], [])
        child.parent = donor
        skin = child.modifiers.new("Skin", "ARMATURE")
        skin.object = donor
        group = child.vertex_groups.new(name=bone)
        group.add([0], 0.75, "REPLACE")
        mask = child.vertex_groups.new(name="Skin mask")
        mask.add([0], 1, "REPLACE")
        skin.vertex_group = mask.name
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature, settings.merge_target_armature = base, donor
        settings.merge_bones, settings.merge_align_first = merge, matched
        bpy.context.view_layer.update()
        original = world_matrix(child), world_matrix(donor)
        donor_name = donor.name

        assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}, (merge, matched)
        bpy.context.view_layer.update()
        assert bpy.data.objects.get(donor_name) == donor and child.parent == donor and skin.object == donor
        assert group.name == bone and group.weight(0) == 0.75
        assert skin.vertex_group == "Skin mask" and mask.weight(0) == 1
        assert (world_matrix(child), world_matrix(donor)) == original
        assert set(base.data.bones.keys()) == {"Root", "Spine"} and not base.data.bones["Spine"].use_deform

        # Empty and explicitly zero-weight groups aren't deform bindings.
        if matched and merge:
            group.add([0], 0, "REPLACE")
        elif matched:
            group.remove([0])
        else:
            # Full merge creates this deform bone; Reparent alone cannot.
            settings.merge_bones = True
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}, (merge, matched)
        assert child.parent == base and skin.object == base
        assert skin.vertex_group == "Skin mask" and mask.weight(0) == 1
        if not matched:
            assert child.vertex_groups["Sleeve"].weight(0) == 0.75 and base.data.bones["Sleeve"].use_deform
            base.pose.bones["Sleeve"].location.x = 0.5
            posed = child.evaluated_get(bpy.context.evaluated_depsgraph_get())
            np.testing.assert_allclose(posed.matrix_world @ posed.data.vertices[0].co, (1.5, 0, 1), atol=1e-6)
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def _check_two_donor_skins():
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Base", "Root", "Spine", 4)
        donor = rig("Donor", "Root", "Sleeve", 0)
        points = [(1, 0, 1), (2, 0, 1)]
        panel = mesh_object("Panel", points, [])
        panel.parent = donor
        panel.vertex_groups.new(name="Sleeve").add([0, 1], 0.75, "REPLACE")
        skins, masks = [], []
        for index, name in enumerate(("First skin", "Second skin")):
            skin = panel.modifiers.new(name, "ARMATURE")
            skin.object = donor
            mask = panel.vertex_groups.new(name=f"{name} mask")
            mask.add([index], 1, "REPLACE")
            skin.vertex_group = mask.name
            skins.append(skin)
            masks.append(mask)
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature, settings.merge_target_armature = base, donor
        settings.merge_bones, settings.merge_align_first = True, False
        donor_name = donor.name

        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}
        assert bpy.data.objects.get(donor_name) is None and panel.parent == base
        assert list(panel.modifiers) == skins and all(skin.object == base for skin in skins)
        assert [skin.vertex_group for skin in skins] == [mask.name for mask in masks]
        assert [panel.vertex_groups["Sleeve"].weight(index) for index in (0, 1)] == [0.75, 0.75]
        np.testing.assert_allclose(posed_world_vertices(panel), points, rtol=0, atol=1e-6)
        # Each modifier owns a different vertex: dropping either link leaves
        # one vertex still, and ignoring a mask moves a vertex twice.
        base.pose.bones["Sleeve"].location.x = 0.5
        np.testing.assert_allclose(posed_world_vertices(panel), [(1.5, 0, 1), (2.5, 0, 1)], rtol=0, atol=1e-6)
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def _check_existing_base_skin():
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures)
    try:
        base = rig("Base", "Root", "Spine", 4)
        donor = rig("Donor", "Root", "Sleeve", 0)
        panel = mesh_object("Panel", [(1, 0, 1)], [])
        panel.parent = donor
        donor_skin = panel.modifiers.new("Donor skin", "ARMATURE")
        donor_skin.object = donor
        sleeve = panel.vertex_groups.new(name="Sleeve")
        sleeve.add([0], 1, "REPLACE")
        body = mesh_object("Base skin", [(4, 0, 1), (5, 0, 1)], [])
        base_skin = body.modifiers.new("Base skin", "ARMATURE")
        base_skin.object = base
        conflict = body.vertex_groups.new(name="Sleeve")
        conflict.add([0], 0.75, "REPLACE")
        spine = body.vertex_groups.new(name="Spine")
        spine.add([1], 1, "REPLACE")
        settings = bpy.context.scene.efit_props
        settings.merge_source_armature, settings.merge_target_armature = base, donor
        settings.merge_bones, settings.merge_align_first = True, False
        bpy.context.view_layer.update()
        donor_name = donor.name
        original = tuple(map(world_matrix, (base, donor, panel, body)))

        errors = []
        token = operation_errors.set(errors)
        try:
            assert bpy.ops.efit.merge_armatures() == {"CANCELLED"}
        finally:
            operation_errors.reset(token)
        assert len(errors) == 1 and isinstance(errors[0], InputConflict), errors
        assert errors[0].details == {"mesh": body.name, "group": "Sleeve", "bone": "Sleeve"}
        bpy.context.view_layer.update()
        assert bpy.data.objects.get(donor_name) == donor and settings.merge_target_armature == donor
        assert panel.parent == donor and donor_skin.object == donor and base_skin.object == base
        assert set(base.data.bones.keys()) == {"Root", "Spine"} and set(donor.data.bones.keys()) == {"Root", "Sleeve"}
        assert sleeve.name == conflict.name == "Sleeve" and sleeve.weight(0) == 1 and conflict.weight(0) == 0.75
        assert spine.name == "Spine" and spine.weight(1) == 1
        assert tuple(map(world_matrix, (base, donor, panel, body))) == original
        donor.pose.bones["Sleeve"].location.x = base.pose.bones["Spine"].location.x = 0.5
        np.testing.assert_allclose(posed_world_vertices(panel), [(1.5, 0, 1)], rtol=0, atol=1e-6)
        unchanged_body = [(4, 0, 1), (5.5, 0, 1)]
        np.testing.assert_allclose(posed_world_vertices(body), unchanged_body, rtol=0, atol=1e-6)
        donor.pose.bones["Sleeve"].location.x = base.pose.bones["Spine"].location.x = 0

        # A capitalization-only correction permits merge without binding the
        # old base weights. Restore the exact spelling to demonstrate the hazard.
        conflict.name = "sleeve"
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}
        assert bpy.data.objects.get(donor_name) is None and donor_skin.object == base and base_skin.object == base
        assert conflict.name == "sleeve" and conflict.weight(0) == 0.75
        base.pose.bones["Sleeve"].location.x = base.pose.bones["Spine"].location.x = 0.5
        np.testing.assert_allclose(posed_world_vertices(panel), [(1.5, 0, 1)], rtol=0, atol=1e-6)
        np.testing.assert_allclose(posed_world_vertices(body), unchanged_body, rtol=0, atol=1e-6)
        conflict.name = "Sleeve"
        np.testing.assert_allclose(posed_world_vertices(body), [(4.5, 0, 1), (5.5, 0, 1)], rtol=0, atol=1e-6)
    finally:
        for collection, old in zip((bpy.data.objects, bpy.data.meshes, bpy.data.armatures), before):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)


def check_surface(scale, reflection):
    # The same world plane, expressed in two frames. A world gap of 1 is
    # exactly 1/scale in clothing space, including reflected body transforms.
    body = mesh_object("Plane", [(-4, -4, 0), (4, -4, 0), (0, 4, 0)], [(0, 1, 2)])
    cloth = mesh_object("Sample", [], [])
    try:
        body.location = (2, 0, 3)
        body.scale.x = reflection
        cloth.location = (1, 0, 1)
        cloth.scale = (scale, 2 * scale, scale)
        bpy.context.view_layer.update()
        surface, sign = _build_body_bvh(cloth, body)
        gap, normal = _measure_body_surface(surface, Vector((1 / scale, 0, 3 / scale)), sign)
        assert gap == 1 / scale and tuple(normal) == (0, 0, 1), (scale, reflection, gap, normal)

        # The shrinkwrap path bakes the evaluated mesh into float32, unlike
        # the BVH solve. Check its stored vertices and winding in Blender.
        with temporary_mesh(bpy.context, body, "Alignment", evaluated_in=cloth) as staged:
            world = np.array([staged.matrix_world @ vertex.co for vertex in staged.data.vertices])
            expected = [[2 - 4 * reflection, -4, 3], [2 + 4 * reflection, -4, 3], [2, 4, 3]]
            np.testing.assert_array_equal(world, expected)
            assert staged.data.polygons[0].normal.z > 0
            # A world correction is a vector: no object translation, and
            # the same world movement along Y needs half as many local units.
            delta = local_correction(cloth.matrix_world.to_3x3(), world, world + [2, 2, -1])
            np.testing.assert_array_equal(delta, np.tile([2, 1, -1], (3, 1)) / scale)

        # A quarter turn sends local X to world Y and local Y to -X
        # at twice the scale. Matching world vertices alone would also
        # accept a mesh baked into a different offset frame.
        cloth.rotation_euler.z = np.pi / 2
        bpy.context.view_layer.update()
        with temporary_mesh(bpy.context, body, "Alignment", evaluated_in=cloth) as staged:
            np.testing.assert_array_equal(staged.matrix_world, cloth.matrix_world)
            world = np.array([staged.matrix_world @ vertex.co for vertex in staged.data.vertices])
            np.testing.assert_allclose(world, expected, rtol=0, atol=1e-6)
            delta = local_correction(staged.matrix_world.to_3x3(), world, world + [2, 2, -1])
            np.testing.assert_allclose(delta * scale, [[2, -1, -1]] * 3, rtol=0, atol=1e-6)
    finally:
        for obj in (body, cloth):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)


def check_collapsed_proxy(scale):
    # Distinct rows at a coincident seam on a zero-area face must keep their
    # own movements rather than borrowing a preserved point's displacement.
    points = np.array([(0, 0, 0), (1, 0, 0), (0, 0, 0)], dtype=float) * scale
    proxy = mesh_object("Collapsed", points, [(0, 1, 2)])
    try:
        after = points + np.array([(1, 2, 3), (4, 5, 6), (-1, -2, -3)]) * scale
        moves = _proxy_samples(proxy, points, points, [2, 1], [0]).displacements(points, after)
        np.testing.assert_array_equal(points[[2, 1]] + moves, after[[2, 1]])
    finally:
        mesh = proxy.data
        bpy.data.objects.remove(proxy, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def main():
    completed = {}

    def run(case, *args):
        case(*args)
        completed[case.__name__] = completed.get(case.__name__, 0) + 1

    run(check_edit_isolation)
    run(_check_mask_binding)
    run(check_merge_bindings)
    for mixed in (False, True):
        run(_check_unsupported_donor_user, mixed)
    for merge, matched in ((False, False), (False, True), (True, True)):
        run(_check_deform_rebinding, merge, matched)
    run(_check_two_donor_skins)
    run(_check_existing_base_skin)
    split_cases = list(product((0, 1), repeat=3))
    for labels in split_cases:
        check_split_join(labels)
    merge_cases = list(product((False, True), (False, True), (0, 2), (False, True), (False, True)))
    for case in merge_cases:
        check_merge(*case)
    scales = (1 / 256, 1, 256)
    for scale in scales:
        check_collapsed_proxy(scale)
        for reflection in (-1, 1):
            check_surface(scale, reflection)
    print(
        "@@ECF_CONTRACTS@@ "
        + json.dumps(
            {
                **completed,
                "split_join": len(split_cases),
                "armature_merge": len(merge_cases),
                "surface": 2 * len(scales),
                "collapsed_proxy": len(scales),
            }
        )
    )


if __name__ == "__main__":
    main()
