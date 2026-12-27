"""Offline avatar contracts on generated Blender data only."""

import json
from unittest import mock

import bpy
import numpy as np

import avatar_archive_cases
import avatar_atlas_cases
import avatar_bones_cases
import avatar_face_cases
import avatar_import_cases
import avatar_materials_cases
import avatar_mesh_cases
import avatar_pose_cases
import avatar_repair_cases
from check_clearance import fixture, coordinates
from check_decimation import patch
from check_geometry_tools import mesh_object, select
from elastic_fit import avatar_tools, fit_session, saved_fit


def _failed_conversion(cloth, applied):
    mesh = cloth.data
    keys = set(bpy.data.shape_keys)
    active = cloth.active_shape_key_index
    pinned = cloth.show_only_shape_key
    add = avatar_tools._add_key
    discard = saved_fit.discard

    def fail_after_basis(obj, name):
        add(obj, name)
        raise RuntimeError('Failed after creating Basis')

    def fail_after_discard(obj):
        discard(obj)
        raise RuntimeError('Failed after discarding Saved fit')

    for owner, operation, failure, message in (
        (avatar_tools, '_add_key', fail_after_basis, 'Failed after creating Basis'),
        (saved_fit, 'discard', fail_after_discard, 'Failed after discarding Saved fit'),
    ):
        with mock.patch.object(owner, operation, failure):
            try:
                result = bpy.ops.efit.fit_to_shape_key(name='Tailored')
            except RuntimeError as exc:
                assert message in str(exc), exc
            else:
                assert result == {'CANCELLED'}
        assert cloth.data == mesh and not mesh.shape_keys
        assert set(bpy.data.shape_keys) == keys and cloth.active_shape_key_index == active
        assert cloth.show_only_shape_key == pinned
        np.testing.assert_array_equal(coordinates(cloth), applied)
        assert fit_session.can_remove(cloth) and bpy.ops.efit.remove.poll()


def fit_slider():
    body, cloth, original, _ = fixture(False)
    settings = bpy.context.scene.efit_props
    settings.body_obj, settings.clothing_obj = body, cloth
    settings.fit_solver = 'CONSTRAINED'
    settings.minimum_clearance = 0.002
    settings.disp_smooth_passes = settings.smooth_iterations = 0
    settings.use_proximity_falloff = False
    settings.proxy_triangles = 10000
    select(cloth)
    before = coordinates(cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert not bpy.ops.efit.fit_to_shape_key.poll()
    assert not bpy.ops.efit.reduce_avatar.poll()
    select(cloth, body)
    assert not bpy.ops.efit.mesh_split.poll() and not bpy.ops.efit.mesh_join.poll()
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    select(cloth, body)
    assert bpy.ops.efit.mesh_split() == {'CANCELLED'}
    select(body, cloth)
    assert bpy.ops.efit.mesh_join() == {'CANCELLED'}
    select(cloth)
    cloth.show_only_shape_key = True
    applied = coordinates(cloth)
    assert np.min(applied[:, 2]) >= 0.00199
    _failed_conversion(cloth, applied)
    other = bpy.data.scenes.new("Wardrobe")
    try:
        other.collection.objects.link(cloth)
        try:
            result = bpy.ops.efit.fit_to_shape_key(name='Tailored')
        except RuntimeError as exc:
            assert cloth.name in str(exc) and 'scene' in str(exc), exc
        else:
            assert result == {'CANCELLED'}
        assert not cloth.data.shape_keys and fit_session.can_remove(cloth)
        np.testing.assert_array_equal(coordinates(other.objects[cloth.name]), applied)
    finally:
        bpy.data.scenes.remove(other)
    assert bpy.ops.efit.remove() == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), before)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert bpy.ops.efit.preview_apply() == {'FINISHED'}
    applied = coordinates(cloth)
    cloth.show_only_shape_key = True
    assert bpy.ops.efit.fit_to_shape_key(name='Tailored') == {'FINISHED'}
    assert not cloth.show_only_shape_key
    assert not fit_session.can_remove(cloth)
    key = cloth.data.shape_keys.key_blocks['Tailored']
    assert key.value == 1.0
    for factor in (1.0, 0.0, 0.5):
        key.value = factor
        graph = bpy.context.evaluated_depsgraph_get()
        np.testing.assert_allclose(coordinates(cloth.evaluated_get(graph)), original * 0.001 * (1-factor) + applied * factor, atol=1e-7)
    assert not bpy.ops.efit.fit_to_shape_key.poll()


def keyed(name, count):
    obj = patch(name, 13)
    obj.shape_key_add(name='Basis')
    for i in range(count):
        key = obj.shape_key_add(name=f'{name} {i}', from_mix=False)
        for v in key.data:
            v.co.z += (i + 1) * 0.003
    return obj


def reduction_modes():
    # 288 triangles in each panel. The protected panel must consume part of
    # the same budget without being hidden, renamed or losing expressions.
    completed = 0
    for mode in ('SAFE', 'HALF', 'CUSTOM', 'FULL', 'SMART'):
        protected = keyed('Protected' + mode, 3)
        target = patch('Plain', 13) if mode == 'SAFE' else keyed('Candidate' + mode, 2)
        select(target, protected)
        options = dict(mode=mode, triangles=400)
        if mode == 'CUSTOM':
            options['protect_keys'] = 'ProtectedCUSTOM 2'
        assert bpy.ops.efit.reduce_avatar(**options) == {'FINISHED'}
        result = bpy.context.object
        assert result != target and target.hide_get() and not result.hide_get()
        selected = bpy.context.selected_objects
        assert len(selected) == 2
        for obj in selected:
            obj.data.calc_loop_triangles()
        assert 0 < sum(len(o.data.loop_triangles) for o in selected) <= 400
        assert len(protected.data.shape_keys.key_blocks) == 4
        assert (protected in selected) == (mode in ('SAFE', 'HALF', 'CUSTOM'))
        if mode == 'SMART':
            for n in (1, 2):
                key = result.data.shape_keys.key_blocks[f'CandidateSMART {n-1}']
                np.testing.assert_allclose([v.co.z for v in key.data], n * 0.003, atol=1e-7)
        else:
            assert not result.data.shape_keys
        completed += 1
    return completed


def protected_vertices():
    obj = patch('Glove', 15)
    ids = [110, 111, 112, 113, 114]
    obj.vertex_groups.new(name='Left Index Proximal').add(ids, 1.0, 'REPLACE')
    expected = {tuple(obj.data.vertices[i].co) for i in ids}
    select(obj)
    assert bpy.ops.efit.reduce_avatar(triangles=100, weld=True) == {'FINISHED'}
    result = bpy.context.object
    assert expected <= {tuple(v.co) for v in result.data.vertices}
    assert list(result.vertex_groups.keys()) == ['Left Index Proximal']

    unlocked = patch('Unprotected glove', 13)
    unlocked.vertex_groups.new(name='thumb.R').add(list(range(169)), 1, 'REPLACE')
    select(unlocked)
    assert bpy.ops.efit.reduce_avatar(triangles=180, protect_fingers=False) == {'FINISHED'}
    assert unlocked.hide_get() and 0 < triangle_count(bpy.context.object) <= 180


def triangle_count(obj):
    obj.data.calc_loop_triangles()
    return len(obj.data.loop_triangles)


def impossible_budget(a, b):
    select(a, b)
    scene = set(bpy.context.scene.objects)
    objects, meshes = set(bpy.data.objects), set(bpy.data.meshes)
    try:
        bpy.ops.efit.reduce_avatar(triangles=180)
    except RuntimeError as exc:
        assert 'target' in str(exc), exc
    else:
        raise AssertionError('The protected faces alone exceed the triangle budget')
    assert set(bpy.context.scene.objects) == scene
    assert set(bpy.data.objects) == objects and set(bpy.data.meshes) == meshes
    assert set(bpy.context.selected_objects) == {a, b} and bpy.context.object == a
    assert not a.hide_render and not b.hide_render
    assert not a.hide_get() and not b.hide_get()
    assert triangle_count(a) == triangle_count(b) == 288


def shared_budget():
    a, b = patch('Allowed', 13), keyed('Locked', 1)
    b.vertex_groups.new(name='thumb.R').add(list(range(169)), 1, 'REPLACE')
    impossible_budget(a, b)
    # The fully locked mesh costs 288, leaving 112 for the other panel.
    assert bpy.ops.efit.reduce_avatar(triangles=400, mode='FULL') == {'FINISHED'}
    result = bpy.context.object
    assert set(bpy.context.selected_objects) == {result, b} and a.hide_get()
    assert not b.hide_get() and not b.hide_render and triangle_count(b) == 288
    assert len(b.data.shape_keys.key_blocks) == 2
    assert 0 < triangle_count(result) <= 112

    # Ten full rows of protected cells account for 240 triangles. Blender
    # cannot meet the even share of 200, regardless of processing order.
    for reverse in (False, True):
        first, second = patch('Left panel', 13), patch('Right panel', 13)
        free, glove = (second, first) if reverse else (first, second)
        free.vertex_groups.new(name='thumb.L').add([0], 1, 'REPLACE')
        ids = list(range(11 * 13))
        glove.vertex_groups.new(name='thumb.R').add(ids, 1, 'REPLACE')
        expected = {tuple(glove.data.vertices[i].co) for i in ids}
        if not reverse:
            # Both panels have movable vertices, so this fails only after
            # Blender attempts reduction. No staged copies may survive.
            impossible_budget(free, glove)
        select(glove, free)
        assert bpy.ops.efit.reduce_avatar(triangles=400) == {'FINISHED'}
        result = bpy.context.object
        assert expected <= {tuple(v.co) for v in result.data.vertices}
        selected = bpy.context.selected_objects
        assert len(selected) == 2 and free.hide_get()
        assert 240 <= triangle_count(result) < sum(map(triangle_count, selected)) <= 400


def reduction_collections():
    scene = bpy.context.scene
    outfit = bpy.data.collections.new('Outfit')
    scene.collection.children.link(outfit)
    trim = bpy.data.collections.new('Trim')
    outfit.children.link(trim)
    source = patch('Sleeve', 13)
    outfit.objects.link(source)
    trim.objects.link(source)
    scene.collection.objects.unlink(source)
    excluded = scene.view_layers.new('Without outfit')
    other = scene.view_layers.new('Original outfit')
    try:
        excluded.layer_collection.children[outfit.name].exclude = True
        select(source)
        assert bpy.ops.efit.reduce_avatar(triangles=180) == {'FINISHED'}
        result = bpy.context.object
        assert set(result.users_collection) == set(source.users_collection) == {outfit, trim}
        assert result.name not in excluded.objects and source.name not in excluded.objects
        assert source.visible_get(view_layer=other) and not result.visible_get(view_layer=other)
        assert result.visible_get() and not source.visible_get()
    finally:
        scene.view_layers.remove(other)
        scene.view_layers.remove(excluded)


def _mesh_state(obj):
    # RNA handles do not survive Undo. Keep only the user data, by value.
    mesh = obj.data
    return (
        tuple(v.co[:] for v in mesh.vertices),
        tuple(face.vertices[:] for face in mesh.polygons),
        tuple(tuple(sorted((obj.vertex_groups[g.group].name, g.weight) for g in v.groups)) for v in mesh.vertices),
        obj.active_shape_key_index,
        tuple((key.name, key.value, tuple(point.co[:] for point in key.data)) for key in mesh.shape_keys.key_blocks),
    )


def reduction_history():
    source = keyed('History panel', 2)
    source.active_shape_key_index = 1
    source.active_shape_key.value = 0.5
    source.vertex_groups.new(name='Shoulder').add(list(range(65)), 0.75, 'REPLACE')
    source.vertex_groups.new(name='Elbow').add(list(range(52, 169)), 0.25, 'REPLACE')
    trim = patch('History trim', 2)  # Two triangles, too small to reduce.
    select(source, trim)
    source_name, trim_name = source.name, trim.name
    original = _mesh_state(source)

    # Background operators need explicit history checkpoints.
    assert bpy.ops.ed.undo_push(message='Before reducing triangles') == {'FINISHED'}
    assert bpy.ops.efit.reduce_avatar(mode='SMART', triangles=182) == {'FINISHED'}
    result = bpy.context.object
    assert result not in (source, trim) and 0 < triangle_count(result) <= 180
    result_name = result.name

    def check_scene(has_copy):
        objects = bpy.context.scene.objects
        panel = objects[source_name]
        assert _mesh_state(panel) == original, 'Reduction changed the original mesh, weights or expressions'
        assert panel.hide_get() == panel.hide_render == has_copy and panel.visible_get() != has_copy
        assert (result_name in objects) == has_copy
        active = objects[result_name] if has_copy else panel
        assert bpy.context.active_object == active
        assert set(bpy.context.selected_objects) == {active, objects[trim_name]}
        assert active.visible_get() and not active.hide_render

    check_scene(True)
    reduced = _mesh_state(result)
    assert bpy.ops.ed.undo_push(message='After reducing triangles') == {'FINISHED'}
    assert bpy.ops.ed.undo() == {'FINISHED'}
    check_scene(False)
    assert bpy.ops.ed.redo() == {'FINISHED'}
    check_scene(True)
    assert _mesh_state(bpy.context.object) == reduced, 'Redo did not restore the reduced mesh, weights and expressions'
    return 2


def seam_and_custom_selection():
    # The strips meet at x=0. Keep group membership the same on both sides
    # so a comparison of group names alone cannot protect the weight seam.
    points = [(x + dx, y, 0) for dx in (-3, 0) for y in range(5) for x in range(4)]
    faces = [(i, i+1, i+5, i+4) for base in (0, 20) for y in range(4) for x in range(3) for i in [base + y*4 + x]]
    completed = 0
    for difference in ('none', 'expression', 'weights'):
        seam = mesh_object('Seam', points, faces)
        for name, weight in (('Shoulder', 0.75), ('Elbow', 0.25)):
            group = seam.vertex_groups.new(name=name)
            group.add(list(range(20)), weight, 'REPLACE')
            group.add(list(range(20, 40)), 1 - weight if difference == 'weights' else weight, 'REPLACE')
        seam.shape_key_add(name='Basis')
        key = seam.shape_key_add(name='Slide', from_mix=False)
        for i, point in enumerate(key.data):
            point.co.z = 1 if difference == 'expression' and i >= 20 else 0
        seam.active_shape_key_index = 1
        select(seam)
        assert bpy.ops.efit.reduce_avatar(triangles=44, animation_weight=0, weld=True) == {'FINISHED'}
        result = bpy.context.object
        assert result.active_shape_key.name == 'Slide'
        assert len(seam.data.vertices) == 40
        # Flood from the left strip, independent of vertex order or the
        # choice of edges Blender collapses.
        vertices = result.data.vertices
        reached = {min(vertices, key=lambda v: v.co.x).index}
        while True:
            expanded = reached | {i for edge in result.data.edges if reached.intersection(edge.vertices) for i in edge.vertices}
            if expanded == reached:
                break
            reached = expanded
        if difference == 'none':
            assert len(reached) == len(vertices), 'Matching skin weights and expressions should weld'
        else:
            right = max(vertices, key=lambda v: v.co.x)
            assert right.co.x > 0 and min(v.co.x for v in vertices) < 0
            assert right.index not in reached, f'Weld crossed a seam in {difference}'
            if difference == 'weights':
                shoulder = result.vertex_groups['Shoulder']
                np.testing.assert_allclose([shoulder.weight(v.index) for v in vertices],
                                           [0.75 if v.index in reached else 0.25 for v in vertices], atol=1e-6)
        completed += 1
    skip, reduce = patch('Trim', 13), patch('Body panel', 13)
    select(skip, reduce)
    assert bpy.ops.efit.reduce_avatar(mode='CUSTOM', protect_meshes=skip.name, triangles=384) == {'FINISHED'}
    assert skip in bpy.context.selected_objects and len(skip.data.polygons) == 288
    assert reduce.hide_get()
    return completed + 1


def main():
    completed = {}
    for case in (fit_slider, seam_and_custom_selection, reduction_modes, protected_vertices, shared_budget, reduction_collections, reduction_history):
        count = case()
        completed[case.__name__] = 1 if count is None else count
    for suite in (avatar_pose_cases, avatar_materials_cases, avatar_atlas_cases, avatar_mesh_cases,
                  avatar_bones_cases, avatar_face_cases, avatar_repair_cases, avatar_import_cases, avatar_archive_cases):
        suite.check()
        completed[suite.__name__] = 1
    print('@@ECF_CONTRACTS@@ ' + json.dumps(completed))


if __name__ == '__main__':
    main()
