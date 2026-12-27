"""Instrument Blender on generated inputs only. Time and allocation samples are disjoint."""

from collections import Counter
import gc
from pathlib import Path
from time import perf_counter
import tracemalloc

import bpy
import numpy as np
from check_clearance import coordinates, fixture, mesh_object
from elastic_fit import candidate_apply, candidate_preview, candidate_review, fit_session, inspection, touchup
from pilot_panels import CTX, configure, world
from pilot_profile import profile


def blocks():
    return [len(getattr(bpy.data, key)) for key in ('objects', 'meshes', 'materials', 'shape_keys', 'armatures')]


def chart(size, pattern):
    body, _, _, _ = fixture(False)
    points, faces, target = [], [], []
    for i in range(size**2):
        active = i == 0 or pattern == 'widespread' or (pattern == 'fragmented' and i % 3 == 0)
        x, y = -70 + 150*(i % size)/size, -70 + 150*(i // size)/size
        z = -2 if active else 2
        points.extend(((x, y, z), (x+6, y, z), (x, y+6, z)))
        faces.append((3*i, 3*i+1, 3*i+2))
        if active:
            target.append(i)
    cloth = mesh_object('Scale', points, faces)
    return body, cloth, tuple(target)


def request(target):
    # Fixed test edit: first outward normal field, not the recommendation.
    status: dict = candidate_review.review(CTX, 'START', target=target)
    rows = status['comparison']['candidates']
    outward = next(r for r in rows if r['operation'] == 'OUTWARD')
    for _ in range(status['count'] - 1):
        status = dict(candidate_review.review(CTX, 'NEXT'))
        if status['current'] == outward['candidate_id']:
            assert status['eligible'], outward
            return dict(revision=status['revision'], candidate_id=status['current']), Counter(r['outcome'] for r in rows[1:])
    raise AssertionError('Expected outward field missing')


def history_bytes():
    live = fit_session.current(CTX)
    assert live and live[1].touchup
    state = live[1].touchup
    assert state.original is not None
    sparse = 0
    for rows, old in state.history:
        assert not isinstance(old, bool)
        sparse += rows.nbytes + old[0].nbytes + old[1].nbytes
    return dict(shared=state.base.nbytes + state.original.nbytes + state.pinned.nbytes, sparse=sparse)


def bench(size, pattern):
    body, cloth, target = chart(size, pattern)
    p = configure(body, cloth)
    expected = np.repeat(np.array(target), 3) * 3 + np.tile(np.arange(3), len(target))
    initial = coordinates(cloth)
    counts = blocks()
    runs = []
    for kind in ('warmup', 'sample', 'sample', 'sample', 'traced', 'profile'):
        times, traced = {}, {}

        def stage(key, call, *args, **kwargs):
            start = 0
            if kind == 'traced':
                tracemalloc.reset_peak()
                start = tracemalloc.get_traced_memory()[0]
            t = perf_counter()
            value = call(*args, **kwargs)
            times[key] = (perf_counter() - t)*1000
            if kind == 'traced':
                current, peak = tracemalloc.get_traced_memory()
                traced[key] = [peak-start, current-start]
            return value

        def cycle() -> dict:
            p.fit_amount = .25
            assert stage('fit', bpy.ops.efit.fit) == {'FINISHED'}
            before = world(cloth)
            stage('adjust', setattr, p, 'fit_amount', .375)
            stage('restore', setattr, p, 'fit_amount', .25)
            np.testing.assert_array_equal(world(cloth), before)
            info = stage('inspect', inspection.show, CTX)
            assert len(info['areas']) == len(target)
            stage('reinspect', inspection.show, CTX)
            stage('snapshot', candidate_preview.snapshot, CTX, target)
            req, outcomes = stage('review', request, target)
            stage('priority', candidate_review.review, CTX, 'PREFER', preferences=('LOCAL',))
            receipt = stage('transfer', candidate_apply.apply_correction, CTX, **req)
            assert receipt['applied'], receipt.get('error')
            times.update({'tx_'+key: value for key, value in receipt['timings_ms'].items()})
            after = world(cloth)
            np.testing.assert_array_equal(np.flatnonzero((before != after).any(axis=1)), expected)
            assert after[expected, 2].min() >= 1 and not inspection.visible() and not candidate_review.current(CTX)
            payload = history_bytes()
            stage('undo', touchup.edit, CTX, 'UNDO')
            np.testing.assert_array_equal(world(cloth), before)
            assert stage('cancel', bpy.ops.efit.preview_cancel) == {'FINISHED'}
            np.testing.assert_array_equal(coordinates(cloth), initial)
            assert blocks() == counts, (counts, blocks())
            return dict(history=payload, outcomes=outcomes, blocks=counts)

        if kind == 'traced':
            gc.collect()
            tracemalloc.start()
        if kind == 'profile':
            summary, breakdown = profile(cycle)
            summary['profile'] = breakdown
        else:
            summary = cycle()
        if kind == 'traced':
            gc.collect()
            summary['retained'] = tracemalloc.get_traced_memory()[0]
            summary['stage_bytes'] = traced
            tracemalloc.stop()
        runs.append(dict(kind=kind, ms=times, **summary))
    return dict(pattern=pattern, triangles=size**2, target=len(target), runs=runs)


def run():
    rows = [bench(size, pattern) for size in (2, 6, 12) for pattern in ('sparse', 'fragmented', 'widespread')]
    # Additional isolated observations, not pooled into the scaling curves.
    from check_pose import _bind, _fixture, _scene

    p, cloth, _ = _fixture(False, False)
    bone = _bind(cloth)
    bone.scale.z, bone.location.z = 2, -3 / 32
    cloth.modifiers[0].vertex_group = 'Trim'
    cloth.vertex_groups['Trim'].add([0, 1, 2], .5, 'REPLACE')
    configure(p.body_obj, cloth, amount=0)
    p.minimum_clearance = .005
    assert bpy.ops.efit.fit() == {'FINISHED'}
    saved = _scene(p)
    trial, trace = profile(lambda: candidate_preview.generate_preview(CTX, (0,)))
    assert trial['candidates'] and _scene(p) == saved
    rows.append(dict(pattern='masked rig', profile=trace, outcomes=[r['outcome'] for r in trial['candidates']]))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    body, _, _, _ = fixture(False)
    cloth = mesh_object('Badge and anchor', [(-40, -10, 2), (-20, -10, 2), (-40, 10, 2),
                        (0, -10, 6), (20, -10, 6), (0, 10, 6)], [(0, 1, 2), (3, 4, 5)])
    cloth.vertex_groups.new(name='Link').add([0, 1, 2, 3], 1, 'REPLACE')
    configure(body, cloth, 'CONSTRAINED', 0)
    p.rigid_group = 'Link'
    assert bpy.ops.efit.fit() == {'FINISHED'}
    body.location.z = .002
    CTX.view_layer.update()
    saved_coords = world(cloth)
    trial, trace = profile(lambda: candidate_preview.generate_preview(CTX, (0,)))
    assert trial['candidates']
    records = []
    for result in trial['candidates'][1:]:
        moved = saved_coords.copy()
        if result['changed_vertices']:
            moved[result['changed_vertices']] = np.array(result['coordinates'])*1000
        drift = float(np.ptp((moved-saved_coords)[:4], axis=0).max())
        records.append(dict(operation=result['operation'], outcome=result['outcome'], drift_mm=drift,
                            anchor_mm=float(moved[3, 2]-saved_coords[3, 2]), reasons=result['reasons']))
    np.testing.assert_array_equal(world(cloth), saved_coords)
    rows.append(dict(pattern='badge', profile=trace, trials=records, skipped=trial['skipped']))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    return rows


def recovery():
    body, cloth, _ = chart(4, 'widespread')
    mesh = cloth.data
    mesh.uv_layers.new(name='UV').data[1].uv = (.75, .125)
    mesh.edges[0].use_seam = True
    mesh.materials.append(bpy.data.materials.new('Weave'))
    mesh.attributes.new('Station', 'INT', 'POINT').data[2].value = 42
    cloth.vertex_groups.new(name='Hem').add([1, 2, 3], .25, 'REPLACE')
    other = mesh_object('Control', [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    other.shape_key_add(name='Basis')
    other.shape_key_add(name='Keep').value = .25
    other.parent = body
    other.select_set(True)
    configure(body, cloth)
    original = coordinates(cloth)
    name = cloth.name

    def authorship():
        obj = bpy.data.objects[name]
        data = obj.data
        control = bpy.data.objects['Control']
        return (coordinates(control.parent).tobytes(), coordinates(control).tobytes(), control.data.shape_keys.key_blocks['Keep'].value,
                tuple(tuple(v.co) for v in control.data.shape_keys.key_blocks['Keep'].data), control.parent.name,
                tuple((tuple(p.vertices), p.material_index) for p in data.polygons), tuple(e.use_seam for e in data.edges),
                tuple(mat.name for mat in data.materials), tuple(tuple(x.uv) for x in data.uv_layers['UV'].data),
                tuple(x.value for x in data.attributes['Station'].data), tuple(g.name for g in obj.vertex_groups),
                tuple(tuple((g.group, g.weight) for g in v.groups) for v in data.vertices), tuple(map(tuple, obj.matrix_world)))

    saved = authorship()
    timings, history, selection = {}, [], {}

    def capture(key):
        selection[key] = dict(active=CTX.active_object.name if CTX.active_object else None,
                              selected=sorted(o.name for o in CTX.selected_objects))
        assert authorship() == saved, key

    # Successful Fit and Apply intentionally focus the garment. Keep the
    # pre-Fit selection as evidence, distinct from preservation during editing.
    capture('original')
    assert 'Control' in selection['original']['selected']

    def step(key, fn, *args):
        t = perf_counter()
        result = fn(*args)
        timings[key] = (perf_counter()-t)*1000
        capture(key)
        return result

    def apply(index):
        chosen, _ = request((index,))
        result = candidate_apply.apply_correction(CTX, **chosen)
        assert result['applied'], result.get('error')
        return result

    assert bpy.ops.efit.fit() == {'FINISHED'}
    capture('fit')
    assert selection['fit'] == dict(active=name, selected=[name])
    start = world(cloth)
    for i in range(8):
        assert apply(i)['undo_steps'] == i+1
        history.append(history_bytes())
    assert step('reset', touchup.edit, CTX, 'RESET')['undo_steps'] == 0
    assert selection['reset'] == selection['fit']
    np.testing.assert_array_equal(world(cloth), start)
    apply(0)
    last = coordinates(cloth)
    assert step('apply_fit', bpy.ops.efit.preview_apply) == {'FINISHED'}
    assert bpy.ops.efit.fit() == {'FINISHED'}
    assert step('cancel_refit', bpy.ops.efit.preview_cancel) == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), last)

    def reopen(label):
        path = str(Path.cwd() / (label+'.blend'))
        assert bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False) == {'FINISHED'}
        assert bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False) == {'FINISHED'}
        assert not fit_session.has_live_preview() and not candidate_review.current(CTX)
        capture(label)
        return bpy.data.objects[name]

    cloth = reopen('applied')
    np.testing.assert_array_equal(coordinates(cloth), last)
    assert step('remove', bpy.ops.efit.remove) == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    configure(CTX.scene.efit_props.body_obj, cloth)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    apply(0)
    cloth = reopen('interrupted')
    assert step('recover', bpy.ops.efit.remove) == {'FINISHED'}
    np.testing.assert_array_equal(coordinates(cloth), original)
    return [dict(case='sequential, reset, apply, refit/cancel, reopen, remove, interrupted reopen, recover',
                 ms=timings, history=history, selection=selection)]
