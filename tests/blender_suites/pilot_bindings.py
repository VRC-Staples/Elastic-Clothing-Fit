"""Exercise binding review and the resulting Blender copy on generated assets."""

import json
from math import dist
from time import perf_counter
import tracemalloc

import bpy

from pilot_attachment_motion import fixture


_REPAIRS = {'missing': (3, 'Joint'), 'partial': (1, 'Joint'), 'conflicting': (3, 'Independent')}
_CONTROLS = ('masked', 'rigid', 'dual', 'lining', 'body', 'garment', 'locked')
_SCHEDULED = (1, 2, 3)
_HELD_OUT = (1.5, 2.5)
_TOLERANCE_MM = .01  # Above Blender float32 noise and below the diagnostic threshold.
_BANKS = ('objects', 'meshes', 'armatures', 'actions', 'scenes', 'collections')


def _inventory():
    return {bank: {item.session_uid for item in getattr(bpy.data, bank)} for bank in _BANKS}


def _geometry(obj):
    return tuple(tuple(v.co) for v in obj.data.vertices), tuple(tuple(p.vertices) for p in obj.data.polygons)


def _weights(obj):
    names = tuple(group.name for group in obj.vertex_groups)
    return tuple({names[g.group]: g.weight for g in v.groups} for v in obj.data.vertices)


def _world(obj, graph):
    evaluated = obj.evaluated_get(graph)
    return tuple(tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices)


def _skin(obj):
    return tuple((m.name, m.type, m.object, m.vertex_group, m.invert_vertex_group,
                  m.use_vertex_groups, m.use_bone_envelopes, m.use_deform_preserve_volume,
                  m.show_viewport, m.show_render) for m in obj.modifiers)


def _source_state(context, body, cloth, rig):
    graph = context.evaluated_depsgraph_get()
    action = rig.animation_data.action
    curves = tuple(
        (fc.data_path, fc.array_index, fc.extrapolation,
         tuple((tuple(k.co), tuple(k.handle_left), tuple(k.handle_right), k.interpolation) for k in fc.keyframe_points))
        for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves
    )
    props = context.scene.efit_props
    return (
        tuple((obj.data, obj.parent, tuple(obj.users_collection), tuple(map(tuple, obj.matrix_world))) for obj in (body, cloth, rig)),
        tuple((_geometry(obj), _world(obj, graph), _weights(obj)) for obj in (body, cloth)),
        tuple((g.name, g.lock_weight) for g in cloth.vertex_groups), _skin(cloth),
        action, rig.animation_data.action_slot, curves,
        tuple((b.name, tuple(b.location), tuple(b.rotation_euler)) for b in rig.pose.bones),
        props.body_obj, props.clothing_obj, props.minimum_clearance, context.scene.frame_current, context.scene.frame_subframe,
    )


def _sample_rows(candidate, pair):
    rows = candidate['samples']
    assert all((row['accessory'], row['support']) == tuple(pair) for row in rows), rows
    assert [(row['frame'], row['held_out']) for row in rows if row['reference']] == [(1, False)], rows
    assert sorted((row['frame'], row['held_out']) for row in rows if not row['reference']) == sorted(
        [(frame, False) for frame in _SCHEDULED] + [(frame, True) for frame in _HELD_OUT]
    ), rows
    return rows


def _assert_candidate(kind, report, pair):
    candidates = report['candidates']
    original, *alternatives = candidates
    assert original['outcome'] == 'ORIGINAL' and not original['eligible'], original
    assert len({c['candidate_id'] for c in candidates}) == len(candidates), candidates
    assert all(c['eligible'] == (c['outcome'] == 'RESOLVED') for c in alternatives), alternatives
    eligible = [index for index, c in enumerate(candidates) if c['eligible']]
    assert eligible and report['index'] == eligible[0], report
    chosen = candidates[report['index']]
    assert 0 <= report['sample_index'] < len(chosen['samples']), report
    changed_vertices, changed_group = _REPAIRS[kind]
    assert chosen['changed_vertices'] == changed_vertices and changed_group in chosen['changed_groups'], chosen
    assert abs(chosen['reference_shift_mm']) <= _TOLERANCE_MM, chosen

    # The stationary piece or unbound tip falls behind the moving support by
    # 1/16 m per keyed step; equal opposing translations cancel in the source.
    original_rows = _sample_rows(original, pair)
    scheduled = {row['frame']: row for row in original_rows if not row['reference'] and not row['held_out']}
    for frame, expected_mm in zip(_SCHEDULED, (0, 62.5, 125)):
        assert abs(scheduled[frame]['tracking_error_mm'] - expected_mm) <= _TOLERANCE_MM, scheduled[frame]
    for row in original_rows:
        if row['held_out']:
            left = int(row['frame'])
            assert scheduled[left]['tracking_error_mm'] < row['tracking_error_mm'] < scheduled[left + 1]['tracking_error_mm'], row
    for row in _sample_rows(chosen, pair):
        assert abs(row['tracking_error_mm']) <= _TOLERANCE_MM and abs(row['shape_error_mm']) <= _TOLERANCE_MM, row
        assert row['missing'] == row['contact'] == row['near'] == row['interference'] == 0, row
    return chosen


def _assert_animation(context, copy, rig, reference):
    scene = context.scene
    working_frame, working_subframe = scene.frame_current, scene.frame_subframe
    try:
        for frame in sorted((*_SCHEDULED, *_HELD_OUT)):
            scene.frame_set(int(frame), subframe=frame % 1)
            graph = context.evaluated_depsgraph_get()
            dx = rig.evaluated_get(graph).pose.bones['Joint'].location.x
            if frame in _SCHEDULED:
                assert dx == (frame - 1) / 16, (frame, dx)
            else:
                assert (int(frame) - 1) / 16 < dx < int(frame) / 16, (frame, dx)
            # Rest coordinates and the rig's actual X translation give the
            # expected world coordinates, without the review's motion scorer.
            for (x, y, z), actual in zip(reference, _world(copy, graph), strict=True):
                assert dist((x + dx, y, z), actual) * 1000 <= _TOLERANCE_MM, (frame, actual, (x, y, z), dx)
    finally:
        scene.frame_set(working_frame, subframe=working_subframe)
        context.view_layer.update()


def _assert_create(context, review, chosen, body, cloth, rig, pair, before, owned):
    objects, meshes = set(bpy.data.objects), set(bpy.data.meshes)
    try:
        created = review(context, 'CREATE', candidate_id=chosen['candidate_id'], confirm=True)
        assert created['status'] == 'CREATED', created
        copy = bpy.data.objects[created['copy']]
        assert copy not in objects and copy.data not in meshes, created
        assert context.scene.objects.get(copy.name) == copy and copy.parent == cloth.parent, created
        assert _inventory() == {**owned, 'objects': owned['objects'] | {copy.session_uid},
                                'meshes': owned['meshes'] | {copy.data.session_uid}}, created
        assert _geometry(copy) == _geometry(cloth), created
        assert _skin(copy) == _skin(cloth), created  # In particular, retain the original rig target.
        assert _source_state(context, body, cloth, rig) == before, created
        source_weights, copy_weights = _weights(cloth), _weights(copy)
        for source, corrected in zip(source_weights, copy_weights, strict=True):
            expected = dict(source)
            if pair[0] in source:
                expected.pop('Independent', None)
                expected['Joint'] = 1.0
            assert corrected == expected, (created, expected, corrected)
        reference = _world(cloth, context.evaluated_depsgraph_get())
        _assert_animation(context, copy, rig, reference)
        assert _source_state(context, body, cloth, rig) == before, created
    finally:
        for obj in set(bpy.data.objects) - objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in set(bpy.data.meshes) - meshes:
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
    assert _inventory() == owned, created


def run():
    from elastic_fit.attachment_check import check
    from elastic_fit.binding_review import review

    context = bpy.context
    results = []
    for kind in (*_REPAIRS, *_CONTROLS):
        expected = 'READY' if kind in _REPAIRS else 'WITHHELD'
        with fixture('conflicting' if kind == 'locked' else kind) as (body, cloth, rig, pairs):
            if kind == 'locked':
                cloth.vertex_groups['Independent'].lock_weight = True
            before = _source_state(context, body, cloth, rig)
            owned = _inventory()
            selection = (context.view_layer.objects.active, set(context.selected_objects))
            try:
                measured = check(context, attachments=pairs, frames=[1, 3], subdivisions=1)
                assert measured['sample_count'] == 3, measured
                assert measured['status'] == ('CLEAR' if kind in ('rigid', 'dual', 'lining') else 'REVIEW'), measured
                accessory = pairs[0][0] if len(pairs) > 1 else ''
                tracemalloc.start()
                try:
                    started = perf_counter()
                    report = review(context, 'COMPARE', accessory=accessory)
                    check_ms = (perf_counter() - started) * 1000
                    peak_traced_bytes = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                assert report['status'] == expected and report['message'], (kind, report)
                assert _source_state(context, body, cloth, rig) == before, kind
                assert (context.view_layer.objects.active, set(context.selected_objects)) == selection, kind
                assert _inventory() == owned, kind
                if expected == 'READY':
                    assert report['accessory'] == pairs[0][0], report
                    chosen = _assert_candidate(kind, report, pairs[0])
                    _assert_create(context, review, chosen, body, cloth, rig, pairs[0], before, owned)
                else:
                    assert not any(c['eligible'] for c in report.get('candidates', ())), report
                record = dict(name=kind, expected=expected, report=report, check_ms=check_ms, peak_traced_bytes=peak_traced_bytes)
                json.dumps(record, allow_nan=False)
                results.append(record)
            finally:
                review(context, 'CLEAR')
                check(context, 'CLEAR')
    return results
