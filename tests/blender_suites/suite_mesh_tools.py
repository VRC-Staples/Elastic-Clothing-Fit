# No .blend file needed — all geometry is created programmatically.
# REQUIRES: elastic_fit addon installed and enabled.
#           A VIEW_3D area must be open in Blender.
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed

import sys

_failed = 0


def _assert_true(condition, label):
    global _failed
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        _failed += 1
    return condition


def _assert_equal(actual, expected, label):
    global _failed
    ok = actual == expected
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  (got {actual!r}, expected {expected!r})"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


import bpy


def _scene_meshes():
    return {obj for obj in bpy.context.scene.objects if obj.type == "MESH"}


def _coordinates(mesh, indices):
    return frozenset(tuple(mesh.vertices[index].co) for index in indices)


print("\n=== STEP 1: mesh tools properties exist with correct defaults ===")

p = bpy.context.scene.efit_props

_assert_true(hasattr(p, "mesh_split_mode"), "mesh_split_mode property exists")
_assert_true(hasattr(p, "mesh_split_group"), "mesh_split_group property exists")
_assert_true(hasattr(p, "mesh_join_merge"), "mesh_join_merge property exists")
_assert_true(hasattr(p, "mesh_join_threshold"), "mesh_join_threshold property exists")
_assert_equal(p.mesh_split_mode, "LOOSE_PARTS", "mesh_split_mode default is LOOSE_PARTS")
_assert_equal(p.mesh_split_group, "", "mesh_split_group default is empty")
_assert_equal(p.mesh_join_merge, False, "mesh_join_merge default is False")

_assert_true(0.0 < p.mesh_join_threshold <= 0.01, f"mesh_join_threshold default is small positive ({p.mesh_join_threshold})")

print("\n=== STEP 1 COMPLETE ===")

print("\n=== STEP 2: split by loose parts ===")

mesh_data = bpy.data.meshes.new("ECF_Split_LooseData")
mesh_data.from_pydata(
    [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 2), (1, 0, 2), (0, 1, 2)],
    [],
    [(0, 1, 2), (3, 4, 5)],
)
obj = bpy.data.objects.new("ECF_Split_LooseObj", mesh_data)
bpy.context.scene.collection.objects.link(obj)
for o in bpy.context.view_layer.objects:
    o.select_set(False)
obj.select_set(True)
bpy.context.view_layer.objects.active = obj

count_before = len([o for o in bpy.context.scene.objects if o.type == "MESH"])

p = bpy.context.scene.efit_props
p.mesh_split_mode = "LOOSE_PARTS"

result = bpy.ops.efit.mesh_split()
_assert_equal(result, {"FINISHED"}, "efit.mesh_split returned FINISHED")

count_after = len([o for o in bpy.context.scene.objects if o.type == "MESH"])
_assert_equal(count_after, count_before + 1, f"scene has one more mesh object after split (before={count_before}, after={count_after})")

for o in list(bpy.context.scene.objects):
    if o.name.startswith("ECF_Split_Loose"):
        bpy.data.objects.remove(o, do_unlink=True)
if "ECF_Split_LooseData" in bpy.data.meshes:
    bpy.data.meshes.remove(bpy.data.meshes["ECF_Split_LooseData"])

print("\n=== STEP 2 COMPLETE ===")

print("\n=== STEP 3: split by material ===")

mesh_data = bpy.data.meshes.new("ECF_Split_MatData")
mesh_data.from_pydata(
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)],
    [],
    [(0, 1, 2, 3), (1, 4, 5, 2)],
)
mat_a = bpy.data.materials.new("ECF_Split_MatA")
mat_b = bpy.data.materials.new("ECF_Split_MatB")
mesh_data.materials.append(mat_a)
mesh_data.materials.append(mat_b)
for i, poly in enumerate(mesh_data.polygons):
    poly.material_index = i

obj = bpy.data.objects.new("ECF_Split_MatObj", mesh_data)
bpy.context.scene.collection.objects.link(obj)
for o in bpy.context.view_layer.objects:
    o.select_set(False)
obj.select_set(True)
bpy.context.view_layer.objects.active = obj

before = _scene_meshes()

p = bpy.context.scene.efit_props
p.mesh_split_mode = "BY_MATERIAL"

result = bpy.ops.efit.mesh_split()
_assert_equal(result, {"FINISHED"}, "efit.mesh_split returned FINISHED")

outputs = (_scene_meshes() - before) | {obj}
expected_faces = {
    (mat_a, frozenset({(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)})),
    (mat_b, frozenset({(1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0)})),
}
if _assert_equal(sorted(len(output.data.polygons) for output in outputs), [1, 1], "material split puts one quad in each output"):
    faces = set()
    for output in outputs:
        mesh = output.data
        face = mesh.polygons[0]
        faces.add((mesh.materials[face.material_index], _coordinates(mesh, face.vertices)))
    _assert_equal(faces, expected_faces, "each material quad keeps its geometry and material")

for o in list(bpy.context.scene.objects):
    if o.name.startswith("ECF_Split_Mat"):
        bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.meshes):
    if m.name.startswith("ECF_Split_Mat"):
        bpy.data.meshes.remove(m)
for m in list(bpy.data.materials):
    if m.name.startswith("ECF_Split_Mat"):
        bpy.data.materials.remove(m)

print("\n=== STEP 3 COMPLETE ===")

print("\n=== STEP 4: split by exact vertex group name ===")

vertices = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)]
left = (0, 1, 2, 3)
right = (1, 4, 5, 2)

p.mesh_split_mode = "BY_VERTEX_GROUP"
for group_name, selected_face, retained_face in ((" Cuff", left, right), ("Cuff", right, left), ("  ", right, left)):
    mesh_data = bpy.data.meshes.new("ECF_Split_VGData")
    mesh_data.from_pydata(vertices, [], [left, right])
    obj = bpy.data.objects.new("ECF_Split_VGObj", mesh_data)
    bpy.context.scene.collection.objects.link(obj)
    for name, indices in ((" Cuff", left), ("Cuff", right), ("  ", right)):
        obj.vertex_groups.new(name=name).add(indices, 1.0, "ADD")

    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    before = _scene_meshes()

    p.mesh_split_group = ""
    _assert_equal(bpy.ops.efit.mesh_split.poll(), False, "mesh_split refuses an empty group name")

    p.mesh_split_group = group_name
    if not _assert_true(bpy.ops.efit.mesh_split.poll(), f"mesh_split accepts group {group_name!r}"):
        continue
    _assert_equal(bpy.ops.efit.mesh_split(), {"FINISHED"}, f"mesh_split returned FINISHED for {group_name!r}")

    outputs = _scene_meshes() - before
    if _assert_equal(len(outputs), 1, f"split by {group_name!r} creates one output"):
        (separated,) = outputs
        mesh = separated.data
        _assert_equal(
            [_coordinates(mesh, face.vertices) for face in mesh.polygons],
            [frozenset(vertices[index] for index in selected_face)],
            f"the separated mesh contains only the quad assigned to {group_name!r}",
        )
    _assert_equal(
        [_coordinates(obj.data, face.vertices) for face in obj.data.polygons],
        [frozenset(vertices[index] for index in retained_face)],
        f"the original retains the other quad and its shared edge after splitting {group_name!r}",
    )

p.mesh_split_group = ""
p.mesh_split_mode = "LOOSE_PARTS"
for o in list(bpy.context.scene.objects):
    if o.name.startswith("ECF_Split_VG"):
        bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.meshes):
    if m.name.startswith("ECF_Split_VG"):
        bpy.data.meshes.remove(m)

print("\n=== STEP 4 COMPLETE ===")

print("\n=== STEP 5: join two meshes into one ===")


def _make_tri(name, offset_x):
    d = bpy.data.meshes.new(f"{name}Data")
    d.from_pydata([(offset_x, 0, 0), (offset_x + 1, 0, 0), (offset_x, 1, 0)], [], [(0, 1, 2)])
    o = bpy.data.objects.new(name, d)
    bpy.context.scene.collection.objects.link(o)
    return o


obj_a = _make_tri("ECF_Join_A", 0.0)
obj_b = _make_tri("ECF_Join_B", 3.0)

for o in bpy.context.view_layer.objects:
    o.select_set(False)
obj_a.select_set(True)
obj_b.select_set(True)
bpy.context.view_layer.objects.active = obj_a

count_before = len([o for o in bpy.context.scene.objects if o.type == "MESH"])

p = bpy.context.scene.efit_props
p.mesh_join_merge = False

result = bpy.ops.efit.mesh_join()
_assert_equal(result, {"FINISHED"}, "efit.mesh_join returned FINISHED")

count_after = len([o for o in bpy.context.scene.objects if o.type == "MESH"])
_assert_equal(count_after, count_before - 1, f"scene has one fewer mesh object after join (before={count_before}, after={count_after})")

active = bpy.context.view_layer.objects.active
_assert_true(active is not None and active.type == "MESH", "active object is a mesh after join")
_assert_equal(len(active.data.vertices), 6, "joined mesh has 6 vertices (3 from each original triangle)")

for o in list(bpy.context.scene.objects):
    if o.name.startswith("ECF_Join_"):
        bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.meshes):
    if m.name.startswith("ECF_Join_"):
        bpy.data.meshes.remove(m)

print("\n=== STEP 5 COMPLETE ===")

print("\n=== STEP 6: join respects Merge Distance ===")

mesh_a_data = bpy.data.meshes.new("ECF_Merge_AData")
mesh_a_data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
mesh_b_data = bpy.data.meshes.new("ECF_Merge_BData")
# The three pairs are coincident, about 0.002 apart, and about 0.008 apart.
# Only the first would merge at the default distance.
mesh_b_data.from_pydata([(0, 0, 0), (1, 0, 1 / 512), (0, 1, 1 / 128)], [], [(0, 2, 1)])

obj_a = bpy.data.objects.new("ECF_Merge_A", mesh_a_data)
obj_b = bpy.data.objects.new("ECF_Merge_B", mesh_b_data)
bpy.context.scene.collection.objects.link(obj_a)
bpy.context.scene.collection.objects.link(obj_b)

for o in bpy.context.view_layer.objects:
    o.select_set(False)
obj_a.select_set(True)
obj_b.select_set(True)
bpy.context.view_layer.objects.active = obj_a

p = bpy.context.scene.efit_props
p.mesh_join_merge = True
p.mesh_join_threshold = 0.004

result = bpy.ops.efit.mesh_join()
_assert_equal(result, {"FINISHED"}, "efit.mesh_join with merge returned FINISHED")

joined = bpy.context.view_layer.objects.active
# Blender may keep either endpoint of a merged pair.
columns = sorted((v.co.x, v.co.y) for v in joined.data.vertices)
_assert_equal(columns, [(0, 0), (0, 1), (0, 1), (1, 0)], "only the exact and near pairs weld at Merge Distance 0.004")

p.mesh_join_merge = False
for o in list(bpy.context.scene.objects):
    if o.name.startswith("ECF_Merge_"):
        bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.meshes):
    if m.name.startswith("ECF_Merge_"):
        bpy.data.meshes.remove(m)

print("\n=== STEP 6 COMPLETE ===")
print("@@ECF_COMPLETE@@ suite_mesh_tools.py")

print(f"\n=== MESH TOOLS SUITE {'PASSED' if _failed == 0 else 'FAILED'} ({_failed} failure(s)) ===")
sys.exit(0 if _failed == 0 else 1)
