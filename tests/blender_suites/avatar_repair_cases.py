"""Exercise translated and rebuilt copies on generated data, never on user scenes."""

import bpy
import numpy as np

from avatar_mesh_cases import _mesh, _object, _select


def _avatar():
    rig = _object('Model', bpy.data.armatures.new('Model'))
    _select(rig)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        for name, x, z in (
            ('センター', 0, 0), ('下半身', 0, 1.2), ('上半身', 0, 1.5), ('上半身２', 0, 1.7),
            ('首', 0, 2), ('頭', 0, 2.2), ('左足', 0.2, 1), ('右足', -0.2, 1), ('左腕', 0.3, 1.9),
            ('左腕捩１', 0.4, 1.9), ('mixamorig:LeftForeArm', 0.5, 1.9), ('左手首', 0.7, 1.9),
            ('左人指１', 0.8, 1.9), ('未登録', 0.5, 2), ('Unused', 0.9, 1),
        ):
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail = (x, 0, z), (x, 0.1, z)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    rig.location = (1, 2, 3)
    head, hair = _mesh('顔'), _mesh('髪')
    hair.location.x = 4
    for obj in (head, hair):
        obj.modifiers.new('Skin', 'ARMATURE').object = rig
        obj.vertex_groups.new(name='下半身').add([0], 0.125, 'REPLACE')
        obj.vertex_groups.new(name='センター').add([0], 0.25, 'REPLACE')
        obj.vertex_groups.new(name='左足').add([0], 0.125, 'REPLACE')
        obj.vertex_groups.new(name='左腕').add([1], 0.25, 'REPLACE')
        obj.vertex_groups.new(name='左腕捩１').add([1], 0.25, 'REPLACE')
        obj.vertex_groups.new(name='頭').add([1], 0.5, 'REPLACE')
        obj.vertex_groups.new(name='未登録').add([2, 3], 1, 'REPLACE')
        obj.vertex_groups.new(name='Discard')
        obj.data.materials.append(bpy.data.materials.new('肌' if obj == head else '髪'))
    head.shape_key_add(name='Basis')
    blink = head.shape_key_add(name='まばたき', from_mix=False)
    blink.data[3].co.x = 0.5
    blink.slider_max, blink.value = 1.5, 0.4
    hair.shape_key_add(name='Basis')
    curl = hair.shape_key_add(name='巻き', from_mix=False)
    curl.data[0].co.y = 0.2
    curl.slider_min = -1
    _select(rig)
    return rig, head, hair


def _humanoid_names():
    source = bpy.context.scene
    rig = _object('Partial rig', bpy.data.armatures.new('Partial rig'))
    _select(rig)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        for i, name in enumerate(('J_Bip_C_Hips', 'J_Bip_C_Spine', 'mixamorig:LeftUpLeg', 'mixamorig:LeftLeg', 'mixamorig:LeftFoot')):
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail = (0, 0, i), (0, 0, i + 1)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    assert bpy.ops.efit.fix_model() == {'FINISHED'}
    bones = bpy.context.object.data.bones
    assert bones['Spine'].parent.name == 'Hips'
    assert bones['Left ankle'].parent.name == 'Left knee'
    assert bones['Left knee'].parent.name == 'Left leg' and bones['Left leg'].parent.name == 'Hips'
    bpy.context.window.scene = source


def _unrigged():
    source = bpy.context.scene
    obj = _mesh('リボン')
    obj['style'] = 'braid'
    obj.location = (2, -3, 1)
    _select(obj)
    assert bpy.ops.efit.translate_avatar(scope='BONES') == {'CANCELLED'}
    assert bpy.ops.efit.translate_avatar(scope='MESHES') == {'FINISHED'}
    result = bpy.context.object
    assert result.name.partition('.')[0] == 'Ribbon' and result.data != obj.data
    assert result['style'] == 'braid'
    np.testing.assert_allclose(result.matrix_world, obj.matrix_world, atol=1e-6)
    bpy.context.window.scene = source


def _translation():
    source = bpy.context.scene
    rig, face, hair = _avatar()
    face.data.shape_keys.key_blocks[1].vertex_group = '頭'
    face.shape_key_add(name='ウィンク２右.001', from_mix=False)
    face.shape_key_add(name='未登録Ａ', from_mix=False)
    rig.pose.bones['頭'].rotation_quaternion = (0.9, 0.1, 0, 0)
    bpy.context.view_layer.update()
    assert bpy.ops.efit.translate_avatar(mapping='{"未登録":"Custom", "巻き":"Curl"}') == {'FINISHED'}
    assert bpy.context.scene != source
    copy = bpy.context.object
    head, = [o for o in bpy.context.scene.objects if o.name.partition('.')[0] == 'Face']
    assert copy.data != rig.data and head.data != face.data and head.modifiers[0].object == copy
    assert copy.data.bones['Head'].parent is None and 'Unused' in copy.data.bones
    np.testing.assert_allclose(copy.pose.bones['Head'].matrix, rig.pose.bones['頭'].matrix, atol=1e-6)
    assert head.vertex_groups['Custom'].weight(3) == 1 and head.vertex_groups['Left leg'].weight(0) == 0.125
    assert head.active_material.name.partition('.')[0] == 'Skin' and head.active_material != face.active_material
    assert 'Wink Right 2.001' in head.data.shape_keys.key_blocks
    assert '未登録Ａ' in head.data.shape_keys.key_blocks
    blink = head.data.shape_keys.key_blocks['Blink']
    assert blink.vertex_group == 'Head' and blink.data[3].co.x == 0.5
    other, = [o for o in bpy.context.scene.objects if o.name.partition('.')[0] == 'Hair']
    assert 'Curl' in other.data.shape_keys.key_blocks
    assert '頭' in rig.data.bones and face.vertex_groups['頭'].weight(1) == 0.5
    assert face.data.shape_keys.key_blocks['まばたき'].vertex_group == '頭'
    assert '巻き' in hair.data.shape_keys.key_blocks and face.active_material.name.partition('.')[0] == '肌'
    bpy.context.window.scene = source
    _select(face)
    assert bpy.ops.efit.translate_avatar(scope='SHAPE_KEYS') == {'FINISHED'}
    translated = next(obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and 'Blink' in obj.data.shape_keys.key_blocks)
    assert '頭' in bpy.context.object.data.bones and translated.data.shape_keys.key_blocks['Blink'].vertex_group == '頭'
    assert '巻き' in next(obj.data.shape_keys.key_blocks for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj != translated)
    bpy.context.window.scene = source
    face.shape_key_remove(face.data.shape_keys.key_blocks['未登録Ａ'])
    face.shape_key_remove(face.data.shape_keys.key_blocks['ウィンク２右.001'])
    _select(rig)
    return rig, face, hair


def _failure(rig, face, hair, collections):
    source = bpy.context.scene
    old = [set(collection) for collection in collections]
    for mapping in ('[]', '{"頭": "First", "頭": "Second"}', '{"まばたき":"Basis"}', '{"頭":"Neck"}'):
        assert bpy.ops.efit.translate_avatar(mapping=mapping) == {'CANCELLED'}
        assert all(set(collection) == before for collection, before in zip(collections, old))
        assert bpy.context.scene == source and bpy.context.object == rig
    hair.modifiers[0].use_deform_preserve_volume = True
    assert bpy.ops.efit.fix_model() == {'CANCELLED'}
    assert all(set(collection) == before for collection, before in zip(collections, old))
    assert bpy.context.scene == source and bpy.context.object == rig
    assert face.vertex_groups['下半身'].weight(0) == 0.125
    hair.modifiers[0].use_deform_preserve_volume = False
    hair.data.shape_keys.reference_key.name = 'Alternate Basis'
    assert bpy.ops.efit.fix_model() == {'CANCELLED'}
    assert all(set(collection) == before for collection, before in zip(collections, old))
    hair.data.shape_keys.reference_key.name = 'Basis'
    for obj in (face, hair):
        obj.active_shape_key_index = 1
        obj.show_only_shape_key = True
    assert bpy.ops.efit.fix_model() == {'CANCELLED'}
    assert all(set(collection) == before for collection, before in zip(collections, old))
    for obj in (face, hair):
        obj.show_only_shape_key = False
        obj.active_shape_key_index = 0
    hair.vertex_groups.new(name='Left wrist').add([0], 1, 'REPLACE')
    assert bpy.ops.efit.translate_avatar() == {'CANCELLED'}
    assert all(set(collection) == before for collection, before in zip(collections, old))
    hair.vertex_groups.remove(hair.vertex_groups['Left wrist'])
    key = face.data.shape_keys.key_blocks[1]
    key.driver_add('value')
    assert bpy.ops.efit.fix_model() == {'CANCELLED'}
    key.driver_remove('value')


def _repair(rig, face, hair):
    source = bpy.context.scene
    face.data.shape_keys.key_blocks[1].vertex_group = ''
    rig.pose.bones['頭'].constraints.new('LIMIT_ROTATION')
    face.constraints.new('LIMIT_LOCATION')
    proxy_parent = _object('RigidBodies', None)
    proxy_parent.parent = rig
    proxy = _mesh('Physics')
    proxy.parent = proxy_parent
    face.data.materials.append(hair.active_material)
    face.data.polygons[0].material_index = 1
    assert bpy.ops.efit.fix_model(join_meshes=False, remove_unused=False) == {'FINISHED'}
    assert len([o for o in bpy.context.scene.objects if o.type == 'MESH']) == 2
    assert 'Unused' in bpy.context.object.data.bones
    assert all(len(o.material_slots) == 1 for o in bpy.context.scene.objects if o.type == 'MESH')
    bpy.context.window.scene = source
    assert len(face.material_slots) == 2 and face.data.polygons[0].material_index == 1
    assert bpy.ops.efit.fix_model(mapping='{"未登録":"Custom", "巻き":"Curl"}') == {'FINISHED'}
    copy = bpy.context.object
    body, = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    assert len(body.data.vertices) == 8 and body.modifiers[0].object == copy and not body.constraints
    assert copy.type == 'ARMATURE' and not copy.pose.bones['Head'].constraints
    assert all(face.use_smooth for face in body.data.polygons) and not any(p.use_smooth for p in face.data.polygons)
    assert len(body.material_slots) == 1 and body.active_material not in {face.active_material, hair.active_material}
    bones = copy.data.bones
    assert 'Unused' not in bones and 'Center' not in bones and 'Left Arm Twist1' not in bones
    assert 'Discard' not in body.vertex_groups and 'Center' not in body.vertex_groups
    assert bones['Hips'].parent is None and bones['Head'].parent.name == 'Neck'
    assert bones['Left elbow'].parent.name == 'Left arm' and bones['Left arm'].parent.name == 'Chest'
    assert bones['Index1_L'].parent.name == 'Left wrist'
    np.testing.assert_allclose(bones['Hips'].head_local, (0, 0, 1))
    np.testing.assert_allclose(bones['Hips'].tail_local, (0, 0, 1.5))
    world = {tuple(body.matrix_world @ v.co): v.index for v in body.data.vertices}
    for x in (0, 4):
        bottom, arm = world[x, 0, 0], world[x + 1, 0, 0]
        assert body.vertex_groups['Hips'].weight(bottom) == 0.75
        assert body.vertex_groups['Left leg'].weight(bottom) == 0.25
        assert body.vertex_groups['Left arm'].weight(arm) == 0.5
        assert body.vertex_groups['Head'].weight(arm) == 0.5
    keys = body.data.shape_keys.key_blocks
    assert keys['Blink'].slider_max == 1.5 and keys['Curl'].slider_min == -1
    assert (body.matrix_world @ keys['Blink'].data[world[0, 0, 3]].co).x == 0.5
    assert abs((body.matrix_world @ keys['Curl'].data[world[4, 0, 0]].co).y - 0.2) < 1e-6
    bpy.context.window.scene = source
    assert rig.pose.bones['頭'].constraints and face.constraints and 'Unused' in rig.data.bones
    assert hair.modifiers[0].object == rig and face.vertex_groups['センター'].weight(0) == 0.25
    assert proxy.parent == proxy_parent and bpy.context.object == rig


def check():
    window = bpy.context.window
    original = window.scene
    collections = (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.materials)
    existing = [set(collection) for collection in collections]
    window.scene = bpy.data.scenes.new('Repair fixture')
    try:
        _humanoid_names()
        _unrigged()
        rig, face, hair = _translation()
        _failure(rig, face, hair, (*collections, bpy.data.shape_keys))
        _repair(rig, face, hair)
    finally:
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        window.scene = original
        for collection, old in zip(collections, existing):
            for item in set(collection) - old:
                collection.remove(item, do_unlink=True)
