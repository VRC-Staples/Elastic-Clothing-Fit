"""Opening placement checks on a generated garment and target body."""

from contextlib import ExitStack
import json

import bpy
from check_clearance import MM, coordinates, mesh_object
from elastic_fit.opening_check import placement
from pilot_openings import _configure, _cuff


_RIM = tuple(range(72, 96))
_WRIST = tuple(range(48, 72))
_LIMITS = dict(station_mm=60, minimum_mm=60, maximum_mm=84, tilt_deg=5)


def _group(obj, name, rows):
    group = obj.vertex_groups.new(name=name)
    group.add(rows, 0.75, 'REPLACE')
    return group.name


def _status(result, expected):
    assert result['status'] == expected, (expected, result)
    return result


def _selection(ctx, body, cloth):
    return (
        ctx.view_layer.objects.active,
        tuple(ctx.scene.tool_settings.mesh_select_mode),
        tuple((obj.select_get(), *(tuple(e.select for e in domain)
                                  for domain in (obj.data.vertices, obj.data.edges, obj.data.polygons)))
              for obj in (body, cloth)),
    )


def _snapshot(ctx, body, cloth):
    p = ctx.scene.efit_props
    return (
        _selection(ctx, body, cloth),
        (p.body_obj, p.clothing_obj, p.fit_solver, p.fit_amount, p.offset, p.post_laplacian),
        tuple((coordinates(obj).tobytes(), tuple(tuple(row) for row in obj.matrix_world),
               tuple(tuple(e.vertices) for e in obj.data.edges), tuple(tuple(f.vertices) for f in obj.data.polygons))
              for obj in (body, cloth)),
    )


def _check_pair(ctx, body, cloth, pair):
    # A seed on the garment uniquely picks its boundary. The target requires
    # the entire ring. Neither command may promote the seed in mesh selection.
    before = _snapshot(ctx, body, cloth)
    _status(placement(ctx, 'CHECK', **_LIMITS), 'VERIFIED')
    rows = 'rows:' + ','.join(map(str, _WRIST))
    _status(placement(ctx, 'CHECK', opening='rows:72', target=rows, **_LIMITS), 'VERIFIED')
    assert bpy.ops.efit.check_placement(action='CHECK', **pair, **_LIMITS) == {'FINISHED'}
    report = _status(placement(ctx, 'STATUS'), 'VERIFIED')
    json.dumps(report, allow_nan=False)
    assert isinstance(report['message'], str) and report['message']
    assert isinstance(report['revision'], str) and report['revision']
    assert report['issues'] == [], report
    measures = report['measurements']
    # The two planes are x=120 and x=170. The cuff is a regular 24-gon of
    # radius 41 mm; 82 mm diameter and about 81.3 mm between parallel sides.
    assert abs(measures['axial_mm'] - 50) < 0.02, measures
    assert abs(measures['transverse_mm']) < 0.02 and abs(measures['tilt_deg']) < 0.02, measures
    assert abs(measures['width_mm'] - 81.30) < 0.02 and abs(measures['diameter_mm'] - 82) < 0.02, measures
    assert abs(measures['area_mm2'] - 5220.90) < 0.1 and measures['contains'] is True, measures
    assert _snapshot(ctx, body, cloth) == before

    # A narrower station limit fails despite good projected shape.
    result = _status(placement(ctx, 'CHECK', **pair, **dict(_LIMITS, station_mm=45)), 'PLACEMENT_FAILED')
    assert result['measurements']['contains'] is True and result['issues'], result
    for bound in (dict(minimum_mm=81.7, maximum_mm=0), dict(minimum_mm=0, maximum_mm=81.7)):
        # 81.7 is between the caliper width and diameter, so swapping width
        # and diameter in either check would incorrectly pass its limit.
        result = _status(placement(ctx, 'CHECK', **pair, **bound), 'SHAPE_FAILED')
        assert result['measurements']['contains'] is True and result['issues'], result
    _status(placement(ctx, 'CHECK', **pair, **_LIMITS), 'VERIFIED')

    # The wrist center still projects inside, but the far side of the ring
    # now sticks out. Enclosure must use the ring, not just its centroid.
    cloth.location.y = 20 * MM
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    result = _status(placement(ctx, 'REFRESH'), 'PLACEMENT_FAILED')
    assert result['measurements']['contains'] is False, result
    assert abs(result['measurements']['transverse_mm'] - 20) < 0.02, result
    cloth.location.y = 0
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    _status(placement(ctx, 'REFRESH'), 'VERIFIED')

    # Editing the target mesh in place doesn't replace the object, mesh, or
    # selected rows. Its wrist plane nevertheless moves from x=120 to x=100.
    for row in _WRIST:
        body.data.vertices[row].co.x -= 20 * MM
    body.data.update()
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    result = _status(placement(ctx, 'REFRESH'), 'PLACEMENT_FAILED')
    assert abs(result['measurements']['axial_mm'] - 70) < 0.02, result
    for row in _WRIST:
        body.data.vertices[row].co.x = 120 * MM
    body.data.update()
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    _status(placement(ctx, 'REFRESH'), 'VERIFIED')
    assert _snapshot(ctx, body, cloth) == before


def _check_section(ctx, body, cloth, pair):
    from elastic_fit import opening_move

    # Alternating offsets keep the best-fit station at x=120. Flattening
    # these vertices in place would incorrectly change the user's mesh.
    start = [body.data.vertices[i].co.x for i in _WRIST]
    for i in _WRIST:
        body.data.vertices[i].co.x += (1 if i % 2 else -1) * MM
    body.data.update()
    ctx.view_layer.update()
    before = _snapshot(ctx, body, cloth)
    _status(placement(ctx, 'CHECK', **pair), 'UNRESOLVED')
    assert bpy.ops.efit.check_placement(action='SECTION', **pair) == {'FINISHED'}
    result = _status(placement(ctx, 'STATUS'), 'VERIFIED')
    assert abs(result['measurements']['axial_mm'] - 50) < .02
    assert abs(result['section']['max_deviation_mm'] - 1) < .02
    assert _snapshot(ctx, body, cloth) == before
    cloth.location.y = 20 * MM
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    failed = _status(placement(ctx, 'REFRESH'), 'PLACEMENT_FAILED')
    assert not opening_move.available(ctx, failed) and not failed['measurements']['contains']
    cloth.location.y = 0
    for i, x in zip(_WRIST, start):
        body.data.vertices[i].co.x = x
    body.data.update()
    ctx.view_layer.update()
    _status(placement(ctx, 'REFRESH'), 'UNRESOLVED')
    _status(placement(ctx, 'CHECK', **pair, **_LIMITS), 'VERIFIED')


def _check_preview(ctx, body, cloth):
    original = coordinates(cloth).tobytes()
    p = ctx.scene.efit_props
    for finish in ('CANCEL', 'APPLY'):
        p.fit_amount = 1
        assert bpy.ops.efit.fit() == {'FINISHED'}
        assert coordinates(cloth).tobytes() != original
        _status(placement(ctx, 'STATUS'), 'STALE')
        before = _snapshot(ctx, body, cloth)
        assert bpy.ops.efit.check_placement(action='REFRESH') == {'FINISHED'}
        full = _status(placement(ctx, 'STATUS'), 'VERIFIED')['measurements']['width_mm']
        assert 60 < full < 78, full
        assert _snapshot(ctx, body, cloth) == before

        p.fit_amount = 0.5
        _status(placement(ctx, 'STATUS'), 'STALE')
        before = _snapshot(ctx, body, cloth)
        partial = _status(placement(ctx, 'REFRESH'), 'VERIFIED')['measurements']['width_mm']
        assert full + 1 < partial < 81, (full, partial)
        assert _snapshot(ctx, body, cloth) == before

        if finish == 'APPLY':
            assert bpy.ops.efit.preview_apply() == {'FINISHED'}
            saved = _status(placement(ctx, 'REFRESH'), 'VERIFIED')['measurements']['width_mm']
            assert abs(saved - partial) < 0.02, (saved, partial)
            assert bpy.ops.efit.remove() == {'FINISHED'}
        else:
            assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert coordinates(cloth).tobytes() == original
        _status(placement(ctx, 'STATUS'), 'STALE')
        restored = _status(placement(ctx, 'REFRESH'), 'VERIFIED')['measurements']['width_mm']
        assert abs(restored - 81.30) < 0.02, restored


def _check_evidence(ctx, body, cloth, pair):
    _status(placement(ctx, 'CHECK', **pair, **_LIMITS), 'VERIFIED')
    ctx.scene.unit_settings.scale_length = 2
    _status(placement(ctx, 'STATUS'), 'STALE')
    enlarged = _status(placement(ctx, 'REFRESH'), 'SHAPE_FAILED')
    assert abs(enlarged['measurements']['diameter_mm'] - 164) < .02
    ctx.scene.unit_settings.scale_length = 1
    _status(placement(ctx, 'REFRESH'), 'VERIFIED')
    group = cloth.vertex_groups[pair['opening']]
    group.remove([_RIM[-1]])
    ctx.view_layer.update()
    _status(placement(ctx, 'STATUS'), 'STALE')
    _status(placement(ctx, 'REFRESH'), 'STALE')
    group.add([_RIM[-1]], .75, 'REPLACE')
    ctx.view_layer.update()
    _status(placement(ctx, 'CHECK', **pair), 'VERIFIED')
    mesh = cloth.data
    copy = mesh.copy()
    cloth.data = copy
    ctx.view_layer.update()
    _status(placement(ctx, 'REFRESH'), 'STALE')
    cloth.data = mesh
    bpy.data.meshes.remove(copy)
    ctx.view_layer.update()
    ambiguous = _group(cloth, 'Both sleeve rims', (*range(24), *_RIM))
    _status(placement(ctx, 'CHECK', **dict(pair, opening=ambiguous)), 'UNRESOLVED')
    _status(placement(ctx, 'CHECK', **dict(pair, target='rows:48')), 'UNRESOLVED')
    try:
        placement(ctx, 'CHECK', **pair, tilt_deg=91)
    except ValueError:
        pass
    else:
        raise AssertionError('Check accepted a tilt limit over 90 degrees')

    _status(placement(ctx, 'CHECK', **pair, **_LIMITS), 'VERIFIED')
    modifier = cloth.modifiers.new('Double cuff rim', 'SOLIDIFY')
    modifier.thickness = MM
    ctx.view_layer.update()
    assert placement(ctx, 'STATUS')['status'] != 'VERIFIED'
    _status(placement(ctx, 'REFRESH'), 'UNSUPPORTED')
    cloth.modifiers.remove(modifier)
    ctx.view_layer.update()

    # If shape keys are not supported, refuse the measurement. If they are
    # supported, the posed ring is visibly beside the garment, not inside it.
    _status(placement(ctx, 'CHECK', **pair, **_LIMITS), 'VERIFIED')
    body.shape_key_add(name='Basis')
    key = body.shape_key_add(name='Wrist beside cuff')
    for row in _WRIST:
        key.data[row].co.y += 86 * MM
    key.value = 1
    ctx.view_layer.update()
    assert placement(ctx, 'STATUS')['status'] != 'VERIFIED'
    result = placement(ctx, 'REFRESH')
    if result['status'] != 'UNSUPPORTED':
        _status(result, 'PLACEMENT_FAILED')
        assert result['measurements']['contains'] is False, result
    key.value = 0
    ctx.view_layer.update()
    _status(placement(ctx, 'REFRESH'), 'VERIFIED')
    # Even an unrelated topology edit retires the declaration; source row
    # indices cannot establish old identity after a topology change.
    cloth.data.vertices.add(1)
    cloth.data.update()
    ctx.view_layer.update()
    _status(placement(ctx, 'REFRESH'), 'STALE')
    _status(placement(ctx, 'CLEAR'), 'NONE')
    _status(placement(ctx, 'STATUS'), 'NONE')


def check_placement():
    ctx = bpy.context
    window = ctx.window
    with ExitStack() as cleanup:
        scene = bpy.data.scenes.new('ECF Check Placement')
        cleanup.callback(bpy.data.scenes.remove, scene)
        cleanup.callback(setattr, window, 'scene', window.scene)
        window.scene = scene

        def create_mesh(name, geometry):
            obj = mesh_object(name, *geometry)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        cuff = _cuff(27, False)
        body = create_mesh('Check Placement Body', cuff.body)
        cloth = create_mesh('Check Placement Sleeve', cuff.garment)
        _configure(body, cloth, 'CLASSIC')
        pair = dict(opening=_group(cloth, 'Cuff rim', _RIM), target=_group(body, 'Wrist ring', _WRIST))
        for vertex in body.data.vertices:
            vertex.select = vertex.index in _WRIST
        for vertex in cloth.data.vertices:
            vertex.select = vertex.index == _RIM[0]
        cloth.select_set(True)
        ctx.view_layer.objects.active = cloth
        ctx.view_layer.update()
        try:
            _check_pair(ctx, body, cloth, pair)
            _check_section(ctx, body, cloth, pair)
            _check_preview(ctx, body, cloth)
            _check_evidence(ctx, body, cloth, pair)
        finally:
            if bpy.ops.efit.preview_cancel.poll():
                bpy.ops.efit.preview_cancel()
