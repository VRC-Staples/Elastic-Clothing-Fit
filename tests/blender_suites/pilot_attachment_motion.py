"""Sample keyed attachment motion against analytic skinning and contact witnesses."""

from contextlib import ExitStack, contextmanager
import json
from math import isfinite, radians
from time import perf_counter
import tracemalloc

import bpy


_PAIR = ('Hardware', 'Support')
_SECOND_PAIR = ('Second hardware', 'Second support')
_MAIN, _OTHER = 'Joint', 'Independent'
_MM = 1000
_MEASUREMENT_TOLERANCE = 0.01  # mm (or degrees for rotation), above Blender float32 noise.
_CASES = {
    'rigid': ('elbow rotation and translation', 'CLEAR'),
    'missing': ('wrist missing all hardware weights', 'REVIEW'),
    'partial': ('wrist missing one hardware weight', 'REVIEW'),
    'masked': ('shoulder modifier masks one hardware row', 'REVIEW'),
    'conflicting': ('hip opposing weights cancel motion', 'REVIEW'),
    'dual': ('shoulder and elbow hardware follow different bones', 'CLEAR'),
    'lining': ('hip independent lining moves over stationary hardware', 'CLEAR'),
    'body': ('knee hardware intersects the body between clear endpoints', 'REVIEW'),
    'garment': ('elbow hardware intersects another layer between clear endpoints', 'REVIEW'),
}


def _object(name, data, cleanup, bank):
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)

    def remove():
        animation = obj.animation_data
        action = animation.action if animation else None
        bpy.data.objects.remove(obj, do_unlink=True)
        bank.remove(data)
        if action is not None:
            bpy.data.actions.remove(action)

    cleanup.callback(remove)
    return obj


def _mesh(name, vertices, faces, cleanup):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    return _object(name, data, cleanup, bpy.data.meshes)


def _body(cleanup):
    rim = ((-1/16, -1/16), (1/16, -1/16), (1/16, 1/16), (-1/16, 1/16))
    vertices = [(x, y, z) for z in (-1/16, 0) for x, y in rim]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7)]
    faces.extend((i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4))
    return _mesh('Attachment pilot body', vertices, faces, cleanup)


def _frames(kind):
    # Exercise negative integer endpoints and a genuine inserted subframe.
    return (-2, -1.5, -1) if kind == 'dual' else (1, 2, 3)


def _rig(kind, cleanup):
    data = bpy.data.armatures.new('Attachment pilot rig')
    rig = _object(data.name, data, cleanup, bpy.data.armatures)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for name in (_MAIN, _OTHER):
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
    bpy.ops.object.mode_set(mode='OBJECT')

    joint, independent = (rig.pose.bones[name] for name in (_MAIN, _OTHER))
    joint.rotation_mode = independent.rotation_mode = 'XYZ'
    for step, frame in enumerate(_frames(kind)):
        dx, degrees = step / 16, 0
        dx_other = dz_other = 0
        if kind == 'rigid':
            degrees = 45 * step
        elif kind in ('dual', 'conflicting'):
            dx_other = -dx
        elif kind == 'lining':
            dx, dz_other = 0, -step / 256
        elif kind == 'body':
            dx = -step / 4
        elif kind == 'garment':
            dx = -step / 8
        joint.location = (dx, 0, 0)
        joint.rotation_euler.z = radians(degrees)
        independent.location = (dx_other, 0, dz_other)
        joint.keyframe_insert('location', frame=frame)
        joint.keyframe_insert('rotation_euler', index=2, frame=frame)
        independent.keyframe_insert('location', frame=frame)
    rig.select_set(False)
    return rig


def _garment(kind, rig, cleanup):
    vertices, faces, groups = [], [], {}

    def piece(name, rows):
        first = len(vertices)
        vertices.extend(rows)
        triangle = (first, first + 1, first + 2)
        faces.append(triangle)
        groups[name] = list(triangle)

    def horizontal(x, z):
        return ((x - 1/64, -1/64, z), (x + 1/64, -1/64, z), (x, 1/64, z))

    x = 1/4
    hardware = horizontal(x, 1/16)
    if kind == 'body':
        hardware = ((x - 1/64, -1/64, -1/64), (x + 1/64, -1/64, 1/64), (x, 1/64, -1/64))
    piece(_PAIR[0], hardware)
    piece(_PAIR[1], horizontal(x, 1/32))
    pairs: list[list[str]] = [list(_PAIR)]
    if kind == 'dual':
        piece(_SECOND_PAIR[0], horizontal(-x, 1/16))
        piece(_SECOND_PAIR[1], horizontal(-x, 1/32))
        pairs.append(list(_SECOND_PAIR))
    elif kind == 'lining':
        # Closer to the hardware than its declared support, but never touching.
        piece('Lining', horizontal(x, 5/64))
    elif kind == 'garment':
        # Mid-motion only: at x=1/8, the hardware crosses this stationary sheet at y=0.
        piece('Lining', ((3/32, 0, 3/64), (5/32, 0, 3/64), (1/8, 0, 3/32)))

    cloth = _mesh('Attachment pilot garment', vertices, faces, cleanup)

    def assign(name, rows, weight=1.0):
        cloth.vertex_groups.new(name=name).add(rows, weight, 'REPLACE')

    for name, rows in groups.items():
        assign(name, rows)
    hardware_rows, support_rows = (groups[name] for name in _PAIR)
    main = support_rows.copy()
    if kind != 'missing':
        main.extend(hardware_rows[:2] if kind == 'partial' else hardware_rows)
    assign(_MAIN, main)
    if kind == 'dual':
        assign(_OTHER, groups[_SECOND_PAIR[0]] + groups[_SECOND_PAIR[1]])
    elif kind == 'lining':
        assign(_OTHER, groups['Lining'])
    elif kind == 'conflicting':
        # Blender normalizes the two identical weights: (T + -T) / 2 = 0.
        assign(_OTHER, hardware_rows)

    armature = cloth.modifiers.new('Attachment pilot skin', 'ARMATURE')
    armature.object = rig
    armature.use_vertex_groups = True
    armature.use_bone_envelopes = armature.use_deform_preserve_volume = False
    if kind == 'masked':
        assign('Skin mask', support_rows + hardware_rows[:2])
        armature.vertex_group = 'Skin mask'
    return cloth, pairs


@contextmanager
def fixture(kind):
    """Yield (body, cloth, rig, pairs) with the current pose set to the reference."""
    if kind not in _CASES:
        raise ValueError(f'Unknown attachment motion fixture: {kind}')
    context = bpy.context
    scene, layer = context.scene, context.view_layer
    settings = scene.efit_props
    active, selected = layer.objects.active, tuple(context.selected_objects)
    previous = settings.body_obj, settings.clothing_obj, settings.minimum_clearance
    units = scene.unit_settings.scale_length
    frame, subframe = scene.frame_current, scene.frame_subframe

    def restore():
        settings.body_obj, settings.clothing_obj, settings.minimum_clearance = previous
        scene.unit_settings.scale_length = units
        scene.frame_set(frame, subframe=subframe)
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in selected:
            obj.select_set(True)
        layer.objects.active = active
        layer.update()

    with ExitStack() as cleanup:
        cleanup.callback(restore)
        for obj in selected:
            obj.select_set(False)
        body = _body(cleanup)
        rig = _rig(kind, cleanup)
        cloth, pairs = _garment(kind, rig, cleanup)
        settings.body_obj, settings.clothing_obj, settings.minimum_clearance = body, cloth, 1/256
        scene.unit_settings.scale_length = 1
        layer.objects.active = cloth
        cloth.select_set(True)
        # Dual's reference is outside the sweep and intentionally fractional.
        scene.frame_set(1, subframe=0.25 if kind == 'dual' else 0.0)
        layer.update()
        yield body, cloth, rig, pairs


def _snapshot(context, body, cloth, rig):
    depsgraph = context.evaluated_depsgraph_get()

    def mesh(obj):
        evaluated = obj.evaluated_get(depsgraph)
        return (
            tuple(tuple(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices),
            tuple((tuple(v.co), tuple((g.group, g.weight) for g in v.groups)) for v in obj.data.vertices),
            tuple(tuple(p.vertices) for p in obj.data.polygons),
        )

    scene = context.scene
    props = scene.efit_props
    skin = cloth.modifiers[0]
    return (
        scene.frame_current, scene.frame_subframe, frozenset(context.selected_objects), context.view_layer.objects.active,
        props.body_obj, props.clothing_obj, props.minimum_clearance,
        mesh(body), mesh(cloth), tuple((b.name, tuple(b.location), tuple(b.rotation_euler)) for b in rig.pose.bones),
        tuple(g.name for g in cloth.vertex_groups), skin.object, skin.vertex_group,
    )


def _assert_measurements(kind, result, pairs, reference_frame):
    scheduled = _frames(kind)
    rows = result['samples']
    count = len(pairs)
    assert result['reference_frame'] == reference_frame and result['sample_count'] == len(scheduled), result
    assert len(result['worst']) == count and 0 <= result['index'] < len(rows), result
    assert [(row['frame'], row['reference']) for row in rows] == [
        (frame, is_reference)
        for frame, is_reference in [(reference_frame, True), *((frame, False) for frame in scheduled)]
        for _ in pairs
    ], rows

    by_piece = {(row['reference'], row['frame'], row['accessory'], row['support']): row for row in rows}
    missing = {'missing': 3, 'partial': 1, 'masked': 1}.get(kind, 0)
    for accessory, support in pairs:
        for step, frame in enumerate((reference_frame, *scheduled), start=-1):
            row = by_piece[(step == -1, frame, accessory, support)]
            # The unbound tip or rigid piece stays at rest as its support moves
            # 0, 1/16, 2/16 m. Opposing translations cancel at equal weights.
            drift_mm = _MM * max(step, 0) / 16 if missing or kind == 'conflicting' else 0
            assert abs(row['tracking_error_mm'] - drift_mm) <= _MEASUREMENT_TOLERANCE, row
            assert abs(row['support_error_mm']) <= _MEASUREMENT_TOLERANCE, row
            # Only a partly moving triangle changes its edge lengths. No claim
            # about how its rotation is summarized once the triangle deforms.
            if step > 0 and kind in ('partial', 'masked'):
                assert row['shape_error_mm'] > 0.1 and isfinite(row['rotation_error_deg']), row
            else:
                assert abs(row['shape_error_mm']) <= _MEASUREMENT_TOLERANCE, row
                assert abs(row['rotation_error_deg']) <= _MEASUREMENT_TOLERANCE, row
            assert row['missing'] == missing, row
            assert row['near'] == 0 and row['contact'] == int(kind == 'body' and step == 1), row
            assert row['interference'] == int(kind == 'garment' and step == 1), row
            assert set(row['causes']) <= {'binding', 'deformation', 'construction', 'placement', 'unresolved'}, row
            assert 'advice' in row, row


def run(*, profile=False):
    from elastic_fit.attachment_check import check

    context = bpy.context
    results = []
    for kind, (name, expected) in _CASES.items():
        with fixture(kind) as (body, cloth, rig, pairs):
            reference_frame = context.scene.frame_current_final
            before = _snapshot(context, body, cloth, rig)
            start, _, end = _frames(kind)
            try:
                if kind in ('body', 'garment'):
                    endpoints = check(context, attachments=pairs, frames=[start, end])
                    assert endpoints['status'] == 'CLEAR', endpoints
                    assert _snapshot(context, body, cloth, rig) == before, name
                metrics = {}
                if profile:
                    tracemalloc.start()
                try:
                    clock = perf_counter()
                    result = check(context, attachments=pairs, frames=[start, end], subdivisions=1)
                    if profile:
                        metrics = dict(check_ms=(perf_counter() - clock) * 1000, peak_traced_bytes=tracemalloc.get_traced_memory()[1])
                finally:
                    if profile:
                        tracemalloc.stop()
                assert _snapshot(context, body, cloth, rig) == before, name
                assert result['status'] == expected, result
                assert isinstance(result['message'], str) and result['message'], result
                _assert_measurements(kind, result, pairs, reference_frame)
                json.dumps(result, allow_nan=False)
            finally:
                check(context, 'CLEAR')
            assert _snapshot(context, body, cloth, rig) == before, name
            results.append(dict(name=name, expected=expected, result=result, **metrics))
    return results
