"""Generated opening moves with independent hardware and protected construction."""

from contextlib import ExitStack

import bpy
import numpy as np

from check_clearance import coordinates, mesh_object
from elastic_fit import fit_session, opening_check, opening_move
from pilot_openings import _bridge, _configure, _cuff, _faces, _world
from pilot_placement import _rows


CTX = bpy.context
CUFF = slice(72, 96)


def _garment(case, kind):
    points, faces = map(list, case.garment)
    first = len(points)
    if kind == 'pinch':
        # A single vertex touches two separate fans. It is not an attachment.
        return (points + [(135, 144, 0), (145, 144, 0)], faces + [(48, first, first+1)]), (first, first+1)
    if kind == 'strap':
        # Extend the tapered pilot's sleeve. The split strap meets the new
        # proximal rim, outside 105 mm of reach but inside a 400 mm move.
        points = [(x, y - 76, z) for x, y, z in points]
        points.extend((35, y, z) for _, y, z in points[:24])
        _bridge(faces, range(first, first + 24), range(24))
        a, b = points[first:first + 2]
        strap = len(points)
        points.extend((a, b, (22, b[1], b[2]), (22, a[1], a[2])))
        faces.extend(((strap, strap + 2, strap + 1), (strap, strap + 3, strap + 2)))
        return (points, faces), (first, first + 1, strap, strap + 1)
    # A domed button beside the cuff, with a gap on the outside of the sweep.
    points.extend(((161, 135, -4), (169, 135, -7), (177, 135, -4),
                   (177, 135, 4), (169, 135, 7), (161, 135, 4), (169, 137, 0)))
    faces.extend((first + 6, first + i, first + (i + 1) % 6) for i in range(6))
    rows = (72, 73, 74) if kind == 'preserve' else range(first, len(points))
    return (points, faces), rows


def _structure(obj):
    return (_faces(obj), tuple(tuple(e.vertices) for e in obj.data.edges),
            tuple(g.name for g in obj.vertex_groups),
            tuple(tuple((g.group, g.weight) for g in v.groups) for v in obj.data.vertices))


def _snapshot(obj):
    return coordinates(obj).tobytes(), _structure(obj)


def _review(reach_mm):
    trial = opening_move.position(CTX, 'REVIEW', reach_mm=reach_mm)
    assert trial['move_id'] and trial['after']['status'] == 'VERIFIED', trial
    return trial


def _refuse(cloth, preview, action, **options):
    before = _snapshot(cloth)
    try:
        opening_move.position(CTX, action, **options)
    except ValueError as exc:
        reason = str(exc)
    else:
        raise AssertionError(f'{action} accepted protected or ambiguously contacting fabric: {options}')
    assert _snapshot(cloth) == before
    live = fit_session.current(CTX)
    assert live and live[1] is preview and not preview.placement_history
    return reason


def _reset(settings):
    opening_check.clear()
    settings.property_unset('preserve_group')  # Reset Defaults does not clear the assignment.
    assert bpy.ops.efit.reset_defaults() == {'FINISHED'}


def _case(name, kind):
    case = _cuff(34, True)
    garment, rows = _garment(case, kind)
    with ExitStack() as cleanup:
        def create_mesh(label, data):
            obj = mesh_object(label, *data)
            cleanup.callback(bpy.data.meshes.remove, obj.data)
            cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
            return obj

        body, cloth = create_mesh('Wrist', case.body), create_mesh(name, garment)
        p = CTX.scene.efit_props
        cleanup.callback(_reset, p)
        _configure(body, cloth, 'CLASSIC')
        p.start_alignment = 'MANUAL'
        group = cloth.vertex_groups.new(name={'strap': 'Split strap seam', 'preserve': 'Cuff embroidery'}.get(kind, 'Button'))
        group.add(list(rows), .75, 'REPLACE')
        if kind == 'strap':
            p.seam_group = group.name
        elif kind == 'preserve':
            p.preserve_group = group.name
        CTX.view_layer.update()
        original, wrist = _snapshot(cloth), _snapshot(body)
        try:
            assert bpy.ops.efit.fit(place_first=True) == {'FINISHED'}
            live = fit_session.current(CTX)
            assert live and live[0] == cloth
            preview = live[1]
            start = _world(cloth)[0]
            assert _snapshot(cloth) == original
            before = opening_check.placement(CTX, 'CHECK', opening=_rows(CUFF.start, 24), target=_rows(48, 24),
                                             station_mm=55, minimum_mm=case.acceptance['cuff.min_width_mm'][0])
            assert before['sample'] == 'Starting position' and before['status'] == 'PLACEMENT_FAILED', before
            row: dict = dict(case=name, outcome='refused', before=before['status'])
            if kind in ('preserve', 'pinch'):
                row['reason'] = _refuse(cloth, preview, 'REVIEW', reach_mm=300)
                if kind == 'pinch':
                    assert 'disconnected face fans' in row['reason']
            elif kind == 'strap':
                np.testing.assert_array_equal(start[list(rows[:2])], start[list(rows[2:])])
                row['reason'] = _refuse(cloth, preview, 'REVIEW', reach_mm=105)
                p.seam_group = ''
                assert opening_check.placement(CTX, 'REFRESH')['status'] == 'PLACEMENT_FAILED'
                # With no declaration, a whole-sleeve translation cannot
                # silently weld the coincident strap onto the moving sleeve.
                row['undeclared_contact_reason'] = _refuse(cloth, preview, 'REVIEW', reach_mm=400)
                row['clear_short_review_moved'] = _review(105)['moved']
            else:
                trial = _review(300)
                assert _snapshot(cloth) == original and not preview.placement_history
                if kind == 'rigid':
                    p.rigid_group = group.name
                    row['stale_use_reason'] = _refuse(cloth, preview, 'USE', move_id=trial['move_id'])
                    assert opening_check.placement(CTX, 'REFRESH')['status'] == 'PLACEMENT_FAILED'
                    row['reason'] = _refuse(cloth, preview, 'REVIEW', reach_mm=300)
                else:
                    used = opening_move.position(CTX, 'USE', move_id=trial['move_id'])
                    assert used['move_id'] == trial['move_id'] and used['placement']['status'] == 'VERIFIED', used
                    placed = _world(cloth)[0]
                    np.testing.assert_allclose(placed[CUFF] - start[CUFF], np.tile((0, -86, 0), (24, 1)), rtol=0, atol=.001)
                    np.testing.assert_array_equal(placed[96:], start[96:])
                    button_shift = float(np.linalg.norm(placed[96:] - start[96:], axis=1).max())
                    assert trial['moved'] == np.count_nonzero(np.any(placed != start, axis=1)) == 96
                    assert _structure(cloth) == original[1] and _snapshot(body) == wrist
                    p.show_start_position = False  # Show Fit is a new measurement, not the starting verdict.
                    wrapped = opening_check.placement(CTX, 'STATUS')
                    assert wrapped['sample'] == 'Preview' and not preview.error, wrapped
                    wrapped_points = _world(cloth)[0]
                    row['wrapped_button_shift_mm'] = float(np.linalg.norm(wrapped_points[96:] - placed[96:], axis=1).max())
                    assert wrapped['outside_move']['vertices'] == 7
                    assert abs(wrapped['outside_move']['max_mm'] - row['wrapped_button_shift_mm']) < .001
                    assert row['wrapped_button_shift_mm'] > 90
                    wrap_shift = float(np.linalg.norm(wrapped_points[CUFF] - placed[CUFF], axis=1).max())
                    assert wrap_shift > .1
                    assert _structure(cloth) == original[1]
                    row.update(outcome='verified', moved=trial['moved'], max_edge_change=trial['max_edge_change'],
                               button_move_mm=button_shift, wrapped=wrapped, wrapped_rim_shift_mm=wrap_shift)
            if row['outcome'] == 'refused':
                assert _snapshot(cloth) == original and not preview.placement_history
            assert _snapshot(body) == wrist
        finally:
            if fit_session.has_live_preview():
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert not fit_session.has_live_preview()
        assert _snapshot(cloth) == original and _snapshot(body) == wrist
        row['restored'] = True
        return row


def run() -> list[dict]:
    if fit_session.has_live_preview():
        raise RuntimeError('Hardware controls require no live Preview.')
    window = CTX.window
    original = window.scene
    scene = bpy.data.scenes.new('ECF Pilot Hardware')
    window.scene = scene
    try:
        return [_case(name, kind) for name, kind in (
            ('Independent button', 'button'),
            ('Rigid button declared after Review', 'rigid'),
            ('Split strap with a declared seam', 'strap'),
            ('Cuff embroidery preserved before Fit', 'preserve'),
            ('Button joined at a single vertex', 'pinch'),
        )]
    finally:
        window.scene = original
        bpy.data.scenes.remove(scene)
