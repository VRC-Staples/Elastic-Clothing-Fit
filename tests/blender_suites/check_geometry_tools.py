"""Bounded contracts for material split/join and parented armature merges."""

from collections import Counter
from itertools import product
import json

import bpy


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
    return Counter(
        (mesh.materials[face.material_index].name, frozenset(tuple(obj.matrix_world @ mesh.vertices[index].co) for index in face.vertices))
        for face in mesh.polygons
    )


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
        for face, label in zip(obj.data.polygons, labels):
            face.material_index = label
        expected = Counter((materials[label].name, frozenset(points[i] for i in face)) for label, face in zip(labels, faces))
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
        assert split_faces == expected, f"Material split changed faces {labels}"
        if len(outputs) > 1:
            select(*sorted(outputs, key=lambda part: part.name))
            assert bpy.ops.efit.mesh_join() == {"FINISHED"}, f"Mesh join {labels} did not finish"
            (joined,) = set(bpy.context.scene.objects) - old_objects
            assert face_signature(joined) == expected, f"Mesh join changed faces {labels}"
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


def check_merge(merge_bones, collision, translation, has_modifier):
    old_objects = set(bpy.context.scene.objects)
    old_rigs = set(bpy.data.armatures)
    base = rig("ECF_ContractBase", "Root", "Base Bone", 4)
    donor = rig("ECF_ContractDonor", "root" if collision else "Donor Root", "Donor Bone", translation)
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
        case = (merge_bones, collision, translation, has_modifier)
        assert bpy.ops.efit.merge_armatures() == {"FINISHED"}, f"Armature merge failed {case}"
        bpy.context.view_layer.update()
        assert child.parent == base and world_matrix(child) == before, f"Armature merge lost parent or world transform {case}"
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


def main():
    split_cases = list(product((0, 1), repeat=3))
    for labels in split_cases:
        check_split_join(labels)
    merge_cases = list(product((False, True), (False, True), (0, 2), (False, True)))
    for case in merge_cases:
        check_merge(*case)
    print("@@ECF_CONTRACTS@@ " + json.dumps({"split_join": len(split_cases), "armature_merge": len(merge_cases)}))


if __name__ == "__main__":
    main()
