"""Binding review transactions, animated counterexamples and source ownership."""

from math import cos, pi, radians, sin

import bpy

from elastic_fit import attachment_check, binding_review, binding_trials, fit_session, saved_fit
from pilot_attachment_motion import fixture
from pilot_bindings import _inventory, _source_state, _weights, run


_CTX = bpy.context


def _compare(pairs, frames=(1, 3), subdivisions=1):
    result = attachment_check.check(_CTX, attachments=pairs, frames=frames, subdivisions=subdivisions)
    assert result.get('samples'), result
    return binding_review.review(_CTX, accessory=pairs[0][0])


def _refuse(identifier, *, confirm=True):
    owned = _inventory()
    try:
        binding_review.review(_CTX, 'CREATE', candidate_id=identifier, confirm=confirm)
    except (ValueError, RuntimeError):
        assert _inventory() == owned
    else:
        raise AssertionError('Created a stale, unverified or unconfirmed garment.')


def _dispose(copy):
    data = copy.data
    bpy.data.objects.remove(copy, do_unlink=True)
    bpy.data.meshes.remove(data)


def _transaction():
    review = binding_review.review
    with fixture('missing') as (body, cloth, rig, pairs):
        shape = cloth.shape_key_add(name='Basis')
        key = cloth.shape_key_add(name='Artist edit')
        key.data[4].co.x += .001
        key.value = .25
        uv = cloth.data.uv_layers.new(name='Original UV')
        uv.data[2].uv = (.25, .75)
        cloth.vertex_groups.new(name='Artist control').add([0], .125, 'REPLACE')
        material = bpy.data.materials.new('Original trim')
        cloth.data.materials.append(material)
        try:
            old = _inventory()
            before = _source_state(_CTX, body, cloth, rig)
            assert bpy.ops.efit.check_pose() == {'FINISHED'}
            assert bpy.ops.efit.check_attachments(frames='1,3', attachment_count=1, attachments=[
                dict(name='Hardware', accessory='Hardware', support='Support')]) == {'FINISHED'}
            assert bpy.ops.efit.compare_bindings(action='COMPARE') == {'FINISHED'}
            result = review(_CTX, 'STATUS')
            assert result['status'] == 'READY', result
            identifier = result['candidates'][result['index']]['candidate_id']

            def observe():
                status = review(_CTX, 'STATUS')
                selected = 'none' if status['status'] == 'NONE' else ('original' if status['index'] == 0 else 'trial')
                return [selected, len(set(bpy.data.objects) - objects)]

            objects = set(bpy.data.objects)
            states = [observe()]
            _refuse('wrong')
            _refuse(identifier, confirm=False)
            assert review(_CTX, 'NEXT')['index'] == 0
            states.append(observe())
            _refuse(identifier)
            assert review(_CTX, 'PREVIOUS') == result
            states.append(observe())
            assert review(_CTX, 'NEXT_SAMPLE')['sample_index'] != result['sample_index']
            assert review(_CTX, 'PREVIOUS_SAMPLE') == result
            assert _source_state(_CTX, body, cloth, rig) == before and _inventory() == old
            real = binding_trials.verify_weights
            corrupted = False

            def fail(source, copy, changes):
                nonlocal corrupted
                if copy.users_collection:
                    copy.vertex_groups['Joint'].remove([1])
                    corrupted = True
                real(source, copy, changes)

            def interrupt(source, copy, changes):
                raise KeyboardInterrupt

            try:
                binding_trials.verify_weights = fail
                _refuse(identifier)
                assert corrupted, 'Refusal happened before linked-copy verification.'
                binding_trials.verify_weights = interrupt
                try:
                    review(_CTX, 'CREATE', candidate_id=identifier, confirm=True)
                except KeyboardInterrupt:
                    assert _inventory() == old
                else:
                    raise AssertionError('Interrupted copy survived.')
            finally:
                binding_trials.verify_weights = real
            assert _source_state(_CTX, body, cloth, rig) == before
            assert bpy.ops.efit.create_binding_copy(candidate_id=identifier) == {'FINISHED'}
            copy, = set(bpy.data.objects) - objects
            try:
                states.append(observe())
                _refuse(identifier)
                assert copy.data != cloth.data and copy.data.shape_keys != cloth.data.shape_keys
                basis, artist = copy.data.shape_keys.key_blocks
                assert basis.name == shape.name and artist.name == key.name and artist.value == key.value
                assert tuple(artist.data[4].co) == tuple(key.data[4].co)
                assert copy.data.materials[0] == material and tuple(copy.data.uv_layers[uv.name].data[2].uv) == (.25, .75)
                assert _weights(copy)[0]['Artist control'] == .125
                assert _source_state(_CTX, body, cloth, rig) == before
            finally:
                _dispose(copy)
        finally:
            cloth.data.materials.clear()
            bpy.data.materials.remove(material)
    return states


def _counterexamples():
    with fixture('garment') as (_, cloth, rig, pairs):
        # The correct binding crosses a thin stationary facing at frame 2 only.
        # Original endpoints, original midpoint and candidate endpoints are clear.
        cloth.vertex_groups['Joint'].remove([0, 1, 2])
        result = _compare(pairs, subdivisions=0)
        original, proposed = result['candidates']
        assert result['status'] == 'WITHHELD' and proposed['outcome'] == 'REJECTED', result
        assert all(not row['interference'] for row in original['samples'])
        assert [(r['frame'], r['held_out']) for r in proposed['samples'] if r['interference']] == [(2, True)]
        assert proposed['samples'][-1]['tracking_error_mm'] < .001 < original['samples'][-1]['tracking_error_mm']
        _refuse(proposed['candidate_id'])
    with fixture('missing') as (_, cloth, rig, pairs):
        _CTX.scene.frame_set(2)
        result = _compare(pairs)
        assert result['status'] == 'WITHHELD' and result['candidates'][1]['reference_shift_mm'] == 62.5, result
        _CTX.scene.frame_set(1)
        # Unweighted hardware is intentional here: no measured relative motion.
        bone = rig.pose.bones['Joint']
        for frame in (2, 3):
            bone.keyframe_insert('location', frame=frame)
        assert len(_compare(pairs)['candidates']) == 1
        cloth.vertex_groups['Joint'].remove([3])
        cloth.vertex_groups.new(name='Independent').add([3], 1., 'REPLACE')
        bone.location.x = .05
        bone.keyframe_insert('location', frame=3)
        _CTX.scene.frame_set(1)
        ambiguous = _compare(pairs)
        assert ambiguous['status'] == 'WITHHELD' and 'shared' in ambiguous['message'], ambiguous
    with fixture('dual') as (_, cloth, rig, pairs):
        _CTX.scene.frame_set(-2)
        cloth.vertex_groups['Joint'].remove([0, 1, 2])
        result = _compare(pairs, frames=(-2, -1))
        assert result['status'] == 'READY', result
        try:
            binding_review.review(_CTX)
        except ValueError as exc:
            assert 'exact accessory' in str(exc)
        else:
            raise AssertionError('Multiple accessories require a choice.')
        assert binding_review.review(_CTX, accessory=pairs[1][0])['status'] == 'WITHHELD'
        _refuse(result['candidates'][1]['candidate_id'])
        result = binding_review.review(_CTX, accessory=pairs[0][0])
        created = binding_review.review(_CTX, 'CREATE', candidate_id=result['candidates'][1]['candidate_id'], confirm=True)
        copy = bpy.data.objects[created['copy']]
        try:
            assert _weights(copy)[3:] == _weights(cloth)[3:]
        finally:
            _dispose(copy)
    with fixture('missing') as (_, cloth, rig, pairs):
        def ready():
            result = _compare(pairs)
            assert result['status'] == 'READY', result
            return result['candidates'][1]['candidate_id']
        identifier = ready()
        cloth.vertex_groups['Joint'].lock_weight = True
        assert binding_review.review(_CTX, 'STATUS')['status'] == 'STALE'
        _refuse(identifier)
        cloth.vertex_groups['Joint'].lock_weight = False
        identifier = ready()
        rig.pose.bones['Joint'].keyframe_insert('location', frame=3)
        assert binding_review.review(_CTX, 'STATUS')['status'] == 'STALE'
        _refuse(identifier)
        identifier = ready()
        cloth.vertex_groups['Support'].remove([3])
        assert binding_review.review(_CTX, 'STATUS')['status'] == 'STALE'
        _refuse(identifier)


def _hardware(cloth, part):
    # Closed planar button, hollow rectangular buckle or two-panel strap.
    if part == 'Button':
        rim = [(cos(i*pi/4)/64, sin(i*pi/4)/64) for i in range(8)] + [(0, 0)]
        faces = [(i, (i+1) % 8, 8) for i in range(8)]
    elif part == 'Buckle':
        rim = [(x*r, y*r) for r in (1/64, 1/128) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        faces = [triangle for i in range(4) for j in [(i+1) % 4] for triangle in ((i, j, i+4), (j, j+4, i+4))]
    else:
        rim = [(x, y) for x in (-1/32, 0, 1/32) for y in (-1/256, 1/256)]
        faces = [(0, 2, 1), (1, 2, 3), (2, 4, 3), (3, 4, 5)]
    vertices = [(x+.25, y, 1/16) for x, y in rim]
    patch = list(range(len(vertices), len(vertices)+3))
    vertices.extend(tuple(v.co) for v in list(cloth.data.vertices)[3:])
    cloth.data.clear_geometry()
    cloth.data.from_pydata(vertices, [], [*faces, tuple(patch)])
    for name, rows in ((part, list(range(len(rim)))), ('Support', patch), ('Joint', patch)):
        group = cloth.vertex_groups.get(name) or cloth.vertex_groups.new(name=name)
        group.add(rows, 1., 'REPLACE')


def _mixed_patch():
    with fixture('missing') as (_, cloth, rig, pairs):
        # A stationary contribution is not a reason to promote the majority bone.
        # Both skinning contributions are necessary for the patch's 93.75 mm travel.
        patch = [3, 4, 5]
        cloth.vertex_groups['Joint'].add(patch, .75, 'REPLACE')
        cloth.vertex_groups.new(name='Independent').add(patch, .25, 'REPLACE')
        report = _compare(pairs)
        original, blended, dominant = report['candidates']
        assert original['samples'][-1]['tracking_error_mm'] == 93.75 and blended['eligible'], report
        assert dominant['method'] == 'DOMINANT' and dominant['outcome'] == 'IMPROVED' and not dominant['eligible'], report
        assert dominant['samples'][-1]['tracking_error_mm'] == 31.25
        binding_review.review(_CTX, 'NEXT')
        _refuse(dominant['candidate_id'])
        binding_review.review(_CTX, 'PREVIOUS')
        receipt = binding_review.review(_CTX, 'CREATE', candidate_id=blended['candidate_id'], confirm=True)
        copy = bpy.data.objects[receipt['copy']]
        try:
            assert all(row['Joint'] == .75 and row['Independent'] == .25 for row in _weights(copy))
        finally:
            _dispose(copy)


def _articulation():
    for joint, part, axis, angle in [('elbow', 'Button', 0, 90), ('wrist', 'Buckle', 1, 30), ('shoulder', 'Strap', 2, 60),
                                     ('hip', 'Buckle', 0, -45), ('knee', 'Button', 1, -75)]:
        with fixture('missing') as (_, cloth, rig, pairs):
            _hardware(cloth, part)
            pairs[0][0] = part
            bone = rig.pose.bones['Joint']
            bone.rotation_euler[axis] = radians(angle)
            bone.keyframe_insert('rotation_euler', frame=3)
            bone.rotation_euler[axis] = 0
            bone.keyframe_insert('rotation_euler', frame=1)
            bone.keyframe_insert('location', frame=3)
            _CTX.scene.frame_set(1)
            result = _compare(pairs)
            old, trial = result['candidates']
            assert trial['eligible'] and abs(old['samples'][-1]['rotation_error_deg'] - abs(angle)) < .001, (joint, result)
            assert all(row['tracking_error_mm'] < .001 and row['rotation_error_deg'] < .001 for row in trial['samples']), joint


def _preview():
    with fixture('missing') as (_, cloth, rig, pairs):
        original = cloth.data
        assert bpy.ops.efit.fit() == {'FINISHED'}
        try:
            live = fit_session.current(_CTX)
            before = cloth.data, _weights(cloth)
            result = _compare(pairs)
            assert result['status'] == 'READY', result
            receipt = binding_review.review(_CTX, 'CREATE', candidate_id=result['candidates'][1]['candidate_id'], confirm=True)
            copy = bpy.data.objects[receipt['copy']]
            try:
                assert fit_session.current(_CTX) == live and (cloth.data, _weights(cloth)) == before
                assert not saved_fit.preview_record(copy) and copy.data != original
                assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
                assert cloth.data == original and _weights(copy)[0]['Joint'] == 1. and 'Joint' not in _weights(cloth)[0]
            finally:
                _dispose(copy)
        finally:
            if fit_session.has_live_preview():
                bpy.ops.efit.preview_cancel()


def check_bindings():
    p = _CTX.scene.efit_props
    old = p.fit_solver
    p.fit_solver = 'CLASSIC'
    try:
        run()
        states = _transaction()
        _counterexamples()
        _articulation()
        _mixed_patch()
        _preview()
        return states
    finally:
        attachment_check.clear()
        p.fit_solver = old
