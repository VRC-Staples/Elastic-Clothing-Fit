"""Check the public motion workflow, including interruption midway through a detached evaluation."""

from math import radians, sin

import bpy

from elastic_fit import attachment_check, attachment_sampling, inspection
from pilot_attachment_motion import _snapshot, fixture, run


def check_motion():
    ctx = bpy.context
    check = attachment_check.check
    p = ctx.scene.efit_props
    old = p.fit_solver
    p.fit_solver = 'CLASSIC'
    try:
        cases = run()
        for case in cases:
            result = case['result']
            worst = result['worst']['Hardware']
            if worst['contact']:
                assert worst['frame'] == 2 and abs(worst['vertex_depth_mm'] - 15.625) < .001
            if worst['interference']:
                assert worst['frame'] == 2 and 'construction' in worst['causes']
            if worst['tracking_error_mm'] > 1:
                assert 'binding' in worst['causes']
            if worst['shape_error_mm'] > 1:
                assert 'deformation' in worst['causes']
        # Isolate hinge turns from translation. An unweighted piece at radius r
        # misses the predicted row by the chord 2r sin(theta/2).
        for joint_name, axis, angle in [('elbow', 0, 90), ('wrist', 1, 30), ('shoulder', 2, 60),
                                        ('hip', 0, -45), ('knee', 1, -75)]:
            with fixture('missing') as (body, cloth, rig, pairs):
                bone = rig.pose.bones['Joint']
                bone.rotation_euler[axis] = radians(angle)
                bone.keyframe_insert('rotation_euler', frame=3)
                bone.rotation_euler[axis] = 0
                bone.keyframe_insert('rotation_euler', frame=1)
                bone.keyframe_insert('location', frame=3)
                ctx.scene.frame_set(1)
                report = check(ctx, frames=[3], attachments=pairs)
                assert report['status'] == 'REVIEW', (joint_name, report)
                row = report['samples'][-1]
                radius = max(sum(x*x for i, x in enumerate(v.co) if i != axis)**.5 for v in list(cloth.data.vertices)[:3])
                assert abs(row['rotation_error_deg'] - abs(angle)) < .001, (joint_name, row)
                assert abs(row['tracking_error_mm'] - 2000 * radius * sin(radians(abs(angle)/2))) < .001, (joint_name, row)
        with fixture('body') as (body, cloth, rig, pairs):
            ctx.scene.frame_set(2)
            report = check(ctx, frames=[1, 3], attachments=pairs)
            assert 'placement' in report['samples'][0]['causes'] and report['index'] == 0
        with fixture('missing') as (body, cloth, rig, pairs):
            assert bpy.ops.efit.check_pose() == {'FINISHED'}
            labels = inspection.summary()
            assert labels
            before = _snapshot(ctx, body, cloth, rig)
            assert bpy.ops.efit.check_attachments(frames='1,3', subdivisions=1, attachment_count=1, attachments=[
                dict(name='Hardware', accessory='Hardware', support='Support')]) == {'FINISHED'}
            report = check(ctx, 'STATUS')
            assert report['status'] == 'REVIEW' and report['index'] == 3, report
            assert bpy.ops.efit.check_attachments(action='NEXT') == {'FINISHED'}
            assert check(ctx, 'STATUS')['index'] == 0
            assert check(ctx, 'PREVIOUS') == report
            assert _snapshot(ctx, body, cloth, rig) == before and inspection.summary() == labels
            assert bpy.ops.efit.check_attachments(action='CLEAR') == {'FINISHED'}
            assert check(ctx, 'STATUS')['status'] == 'NONE'
            inspection.hide()

            def measure():
                return check(ctx, frames=[1, 3], subdivisions=1, attachments=pairs)

            # Raise from the second detached evaluation, after the isolated
            # reference agreed, not from the live or preflight read.
            real = attachment_sampling.evaluated
            inventory = tuple(len(bank) for bank in (bpy.data.scenes, bpy.data.objects, bpy.data.actions))

            def interrupted(a, b, graph):
                if a != cloth and graph.scene.frame_current == 2:
                    raise KeyboardInterrupt
                return real(a, b, graph)

            attachment_sampling.evaluated = interrupted
            try:
                measure()
            except KeyboardInterrupt:
                assert check(ctx, 'STATUS')['status'] == 'NONE'
            else:
                raise AssertionError('Sampling did not reach the intermediate pose.')
            finally:
                attachment_sampling.evaluated = real
            assert _snapshot(ctx, body, cloth, rig) == before
            assert inventory == tuple(len(bank) for bank in (bpy.data.scenes, bpy.data.objects, bpy.data.actions))

            def stale():
                ctx.view_layer.update()
                assert check(ctx, 'STATUS')['status'] == 'STALE'

            assert measure()['status'] == 'REVIEW'
            joint = rig.pose.bones['Joint']
            joint.keyframe_insert('location', frame=3)
            stale()
            assert measure()['status'] == 'REVIEW'
            cloth.vertex_groups['Joint'].add([0, 1, 2], 1., 'REPLACE')
            stale()
            assert measure()['status'] == 'CLEAR'
            cloth.modifiers[0].vertex_group = 'Support'
            stale()
            assert measure()['status'] == 'REVIEW'
            cloth.vertex_groups['Support'].remove([3])
            stale()
            assert measure()['status'] == 'UNRESOLVED'
            cloth.vertex_groups['Support'].add([3], 1., 'REPLACE')
            cloth.modifiers[0].vertex_group = ''
            assert measure()['status'] == 'CLEAR'
            cloth.data.vertices[0].co.z += .001
            cloth.data.update()
            stale()
            for kind in ('SMOOTH', 'SUBSURF'):
                mod = cloth.modifiers.new('Unsupported', kind)
                result = measure()
                assert result['status'] == 'UNRESOLVED' and not result.get('samples')
                cloth.modifiers.remove(mod)
            rig.data.pose_position = 'REST'
            assert measure()['status'] == 'UNRESOLVED'
            rig.data.pose_position = 'POSE'
            cloth.modifiers[0].show_viewport = False
            assert measure()['status'] == 'UNRESOLVED'
            cloth.modifiers[0].show_viewport = True
            constraint = joint.constraints.new('LIMIT_ROTATION')
            assert measure()['status'] == 'UNRESOLVED'
            joint.constraints.remove(constraint)
            cloth.data.vertices[0].co = cloth.data.vertices[1].co
            cloth.data.update()
            damaged = _snapshot(ctx, body, cloth, rig)
            assert measure()['status'] == 'UNRESOLVED'
            assert _snapshot(ctx, body, cloth, rig) == damaged
    finally:
        attachment_check.clear()
        inspection.hide()
        p.fit_solver = old
