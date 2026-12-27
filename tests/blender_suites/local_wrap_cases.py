"""Check Local Wrap against an analytic top face in a disposable scene."""

import bpy
import numpy as np

from check_clearance import MM, POSITION_TOLERANCE, coordinates
from elastic_fit import fit_session, inspection
from pilot_openings import _world
from wrap_cases import _report, _wrap_box, _wrap_panel, _wrap_scene


def _uvs(cloth):
    return tuple(tuple(corner.uv) for corner in cloth.data.uv_layers['Cut'].data)


def _check_repair(ctx, body, cloth, before, world_before, gap_mm):
    # The first triangle is 2 mm below the top, far from every other box face.
    # All three rim vertices must get the same translation, without sideways drift.
    world, _ = _world(cloth)
    expected = np.tile((0., 0., 2 + gap_mm), (3, 1))
    np.testing.assert_allclose(world[:3] - world_before[:3], expected, atol=POSITION_TOLERANCE, rtol=0)
    np.testing.assert_allclose(world[:3, 2] - body.location.z / MM, gap_mm, atol=POSITION_TOLERANCE, rtol=0)
    assert coordinates(cloth)[3:].tobytes() == before[3:].tobytes(), 'Local Wrap moved the clear disconnected triangle'

    report = _report(ctx, body, cloth, operator=True)
    np.testing.assert_allclose(report['gap_mm'], gap_mm, atol=POSITION_TOLERANCE, rtol=0)
    assert report['original']['contacts'] == report['original']['below_gap'] == 1, report
    assert report['preview']['contacts'] == report['preview']['below_gap'] == 0, report


def _channel(create_mesh, slope):
    # Closed extrusion with a V-shaped recess. In the middle, free space
    # begins above z = slope * abs(x). Face normals oppose in X, not in Z.
    profile = [(-20, -25), (20, -25), (20, 20 * slope), (0, 0), (-20, 20 * slope)]
    points = [(x, y, z) for y in (-25, 25) for x, z in profile]
    ends = [(0, 1, 3), (1, 2, 3), (0, 3, 4)]
    sides = [(i, i + 5, j + 5, j) for i, j in zip(range(5), (1, 2, 3, 4, 0))]
    return create_mesh('Recess', points, ends + [tuple(i + 5 for i in reversed(face)) for face in ends] + sides)


def _check_swept_opening():
    from check_clearance import square
    from pilot_openings import _operator

    with _wrap_scene('ECF Lined opening') as (ctx, create_mesh):
        sides = [(i, j, j + 4, i + 4) for i, j in zip(range(4), (1, 2, 3, 0))]
        body = create_mesh('Wrist', square(0, 0, -80, 20) + square(0, 0, 80, 20),
                           sides + [(3, 2, 1, 0), (4, 5, 6, 7)])
        tube = square(0, 0, -10, 19) + square(0, 0, 10, 19)
        # The patch clears its global 0.2 mm gap. Moving the right sleeve
        # wall from x=19 to x>=21 would cross it despite clear endpoints.
        lining = [(20.5, -4, -2), (20.5, 4, -2), (20.5, 0, 3)]
        faces = [tri for a, b, c, d in sides for tri in ((a, b, c), (a, c, d))]
        cloth = _wrap_panel(ctx, create_mesh, 'Sleeve', body, tube + lining, faces + [(8, 9, 10)], 0)
        shell = cloth.vertex_groups.new(name='Outer')
        shell.add(list(range(8)), 1, 'REPLACE')
        p = ctx.scene.efit_props
        p.fit_solver, p.local_wrap, p.opening_flex = 'CONSTRAINED', True, 15
        p.minimum_clearance, p.clearance_group, p.region_clearance = .2 * MM, shell.name, MM
        before = coordinates(cloth)
        error = _operator(bpy.ops.efit.fit)
        assert error and 'layer separation' in error, error
        assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
        np.testing.assert_array_equal(coordinates(cloth), before)


def _check_competing_contacts():
    from pilot_openings import _operator

    rim = [(-4, -5, 0), (4, -5, 0), (4, 5, 0)]
    with _wrap_scene('ECF Opposing walls') as (ctx, create_mesh):
        body = _channel(create_mesh, 2)
        panel = rim + [(35, 0, 0), (38, 0, 0), (38, 4, 0)]
        cloth = _wrap_panel(ctx, create_mesh, 'Recess panel', body, panel, [(0, 1, 2), (3, 4, 5)], 5)
        p = ctx.scene.efit_props
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        before = coordinates(cloth)
        uvs = _uvs(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        for gap, flex in ((1, 0), (2, 15), (1, 0)):
            p.opening_flex = flex
            p.minimum_clearance = gap * MM
            points = _world(cloth)[0]
            # Both edges of the rigid rim must clear the two planes by
            # (z - 8) / sqrt(5). A single wall push shifts the rim sideways.
            np.testing.assert_allclose(points[:3, :2], np.asarray(rim)[:, :2], atol=.01, rtol=0)
            np.testing.assert_allclose(points[:3, 2], 8 + gap * np.sqrt(5), atol=.01, rtol=0)
            np.testing.assert_array_equal(coordinates(cloth)[3:], before[3:])
            report = _report(ctx, body, cloth)
            assert report['preview']['below_gap'] == 0 and report['original']['contacts'] == 1
        preview = coordinates(cloth)
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), preview)
        assert bpy.ops.efit.remove() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert _uvs(cloth) == uvs

        # The 1 mm move clears the walls below a small lining. The 2 mm
        # move would tunnel through it even though its endpoint is clear.
        panel = rim + [(-.5, -3, 11), (.5, -3, 11), (.5, -2, 11)]
        cloth = _wrap_panel(ctx, create_mesh, 'Lined recess', body, panel, [(0, 1, 2), (3, 4, 5)], 5)
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        original = coordinates(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        safe = coordinates(cloth)
        p.minimum_clearance = 2 * MM
        assert 'layer separation' in fit_session.current(ctx)[1].error
        np.testing.assert_array_equal(coordinates(cloth), safe)
        assert bpy.ops.efit.preview_apply() == {'CANCELLED'}
        p.minimum_clearance = MM
        assert not fit_session.current(ctx)[1].error
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), original)

        body = _channel(create_mesh, 6)
        cloth = _wrap_panel(ctx, create_mesh, 'Deep recess', body, rim, [(0, 1, 2)], 5)
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        before = coordinates(cloth)
        error = _operator(bpy.ops.efit.fit)
        assert error and 'travel' in error, error
        assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
        np.testing.assert_array_equal(coordinates(cloth), before)


def _ridge(create_mesh):
    # A closed diamond section with a shallow ridge at z=0. Mirror the
    # triangulation so all four slopes at the positive X tip have equal area.
    points, faces = [], []
    for z in range(-60, 61, 2):
        r = 30 - abs(z) / 8
        base = len(points)
        points.extend([(r, 0, z), (0, r, z), (-r, 0, z), (0, -r, z)])
        if not base:
            continue
        for i in range(4):
            a, b = base - 4 + i, base - 4 + (i + 1) % 4
            if (i % 2 == 0) == (z > 0):
                faces.extend([(a, b, b + 4), (a, b + 4, a + 4)])
            else:
                faces.extend([(a, b, a + 4), (b, b + 4, a + 4)])
    faces.extend([(3, 2, 1, 0), tuple(range(base, base + 4))])
    return create_mesh('Diamond ridge', points, faces)


def _check_ridge():
    from pilot_openings import _operator

    with _wrap_scene('ECF Ridge') as (ctx, create_mesh):
        body = _ridge(create_mesh)
        # Every corner is outside, yet the triangle contains the tip at
        # (30, 0, 0). The two slopes demand opposite Z lifts. A shared +X
        # translation puts the entire garment beyond the tip plus the gap.
        panel = [(22, -20, 0), (40, 0, 0), (22, 20, 0)]
        cloth = _wrap_panel(ctx, create_mesh, 'Ridge panel', body, panel, [(0, 1, 2)], 0)
        p = ctx.scene.efit_props
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        before, uvs = coordinates(cloth), _uvs(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        for gap in (1, 1.25, 1):
            p.minimum_clearance = gap * MM
            world = _world(cloth)[0]
            np.testing.assert_allclose(world, np.asarray(panel) + (8 + gap, 0, 0), atol=POSITION_TOLERANCE, rtol=0)
            report = _report(ctx, body, cloth)
            assert report['original']['contacts'] == 1 and report['preview']['below_gap'] == 0
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        assert bpy.ops.efit.remove() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert _uvs(cloth) == uvs

        # A different separator must not give itself a bigger reach. The
        # original 2 mm facets plus 1 mm gap allow about 12 mm, not 17.
        deep = [(14, -22, 0), (40, 0, 0), (14, 22, 0)]
        lining = [(45, -2, -1), (45, 2, -1), (45, 0, 2)]
        for points, reason in ((deep, 'travel'), (panel + lining, 'overlap')):
            faces = [(0, 1, 2)] if len(points) == 3 else [(0, 1, 2), (3, 4, 5)]
            cloth = _wrap_panel(ctx, create_mesh, 'Blocked ridge', body, points, faces, 0)
            p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
            before = coordinates(cloth)
            error = _operator(bpy.ops.efit.fit)
            assert error and reason in error, error
            assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
            np.testing.assert_array_equal(coordinates(cloth), before)


def _check_strain_sharing():
    from check_clearance import square
    from pilot_openings import _operator

    # A square funnel over a flat box. A 3 mm translation clears the
    # recessed center with zero strain. A tapered lift compresses the
    # spokes: each 4 x 4 x 4 mm step has to retain its sqrt(48) length.
    panel = [(0, 0, -2)]
    faces = []
    for radius in (4, 8, 12):
        base = len(panel)
        panel.extend(square(0, 0, radius - 2, radius))
        for i in range(4):
            a, b = base + i, base + (i + 1) % 4
            if base == 1:
                faces.append((0, a, b))
            else:
                faces.extend([(a - 4, a, b), (a - 4, b, b - 4)])
    with _wrap_scene('ECF Edge sharing') as (ctx, create_mesh):
        body = _wrap_box(create_mesh)
        cloth = _wrap_panel(ctx, create_mesh, 'Funnel', body, panel, faces, 0)
        p = ctx.scene.efit_props
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, MM
        before, uv = coordinates(cloth), _uvs(cloth)
        # The ordinary, accepted repair at 20% would fail the tighter cap.
        p.repair_strain = 20
        assert bpy.ops.efit.fit() == {'FINISHED'}
        assert _report(ctx, body, cloth)['deformation']['edge_max_pct'] > .1
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}

        p.repair_strain = .1
        assert bpy.ops.efit.fit() == {'FINISHED'}
        for gap in (1, 2, 1):
            p.minimum_clearance = gap * MM
            points = _world(cloth)[0] - np.array(body.location) / MM
            # Three diagonal steps at 0.1% allow less than .04 mm of
            # vertical motion loss when the XY coordinates do not change.
            np.testing.assert_allclose(points[:, :2], np.asarray(panel)[:, :2], atol=.001, rtol=0)
            np.testing.assert_allclose(points[:, 2] - np.asarray(panel)[:, 2], 2 + gap, atol=.05, rtol=0)
            report = _report(ctx, body, cloth)
            assert report['preview']['below_gap'] == 0 and report['deformation']['edge_max_pct'] <= .1
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        assert bpy.ops.efit.remove() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert _uvs(cloth) == uv

        # A fixed rim cannot take up the lift. Do not publish a partial fit.
        pin = cloth.vertex_groups.new(name='Hold rim')
        pin.add([9], 1, 'REPLACE')
        p.preserve_group = pin.name
        assert _operator(bpy.ops.efit.fit)
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)

        # Two overlapping parallel tabs start below the same flat body.
        # A 2 mm regional requirement on the lower one would lift it
        # through the upper one's 1 mm endpoint. Both already need a lift.
        # The 3 mm funnel correction leaves enough travel for both tabs.
        tabs = [(x, y, z) for z in (-.8, -.4) for x, y in ((20, 0), (23, 0), (20, 3))]
        cloth = _wrap_panel(ctx, create_mesh, 'Layered funnel', body, panel + tabs,
                            faces + [(13, 14, 15), (16, 17, 18)], 0)
        lower = cloth.vertex_groups.new(name='Under tab')
        lower.add([13, 14, 15], 1, 'REPLACE')
        p.preserve_group = ''
        p.fit_solver, p.local_wrap, p.minimum_clearance, p.repair_strain = 'CONSTRAINED', True, MM, .1
        p.clearance_group, p.region_clearance = lower.name, 2 * MM
        before, uv = coordinates(cloth), _uvs(cloth)
        assert bpy.ops.efit.fit() == {'FINISHED'}
        for gap in (2, 1.5, 2):
            p.region_clearance = gap * MM
            points = _world(cloth)[0] - np.array(body.location) / MM
            np.testing.assert_allclose(points[13:, :2], np.asarray(tabs)[:, :2], atol=.001, rtol=0)
            np.testing.assert_allclose(points[13:16, 2], gap, atol=POSITION_TOLERANCE, rtol=0)
            assert points[16:, 2].min() > points[13:16, 2].max()
            assert points[16:, 2].max() < 2.6
            report = _report(ctx, body, cloth)
            assert report['preview']['below_gap'] == 0 and report['deformation']['edge_max_pct'] <= .1
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert _uvs(cloth) == uv

        # The rim would pass through this independent patch on its way up.
        lining = [(11.25, -.25, 12), (11.75, -.25, 12), (11.5, .25, 12)]
        cloth = _wrap_panel(ctx, create_mesh, 'Lined funnel', body, panel + lining, faces + [(13, 14, 15)], 0)
        p.preserve_group = p.clearance_group = ''
        p.fit_solver, p.local_wrap, p.minimum_clearance, p.repair_strain = 'CONSTRAINED', True, MM, .1
        before = coordinates(cloth)
        error = _operator(bpy.ops.efit.fit)
        assert error and 'layer separation' in error, error
        np.testing.assert_array_equal(coordinates(cloth), before)
        assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)


def check_local_wrap():
    _check_strain_sharing()
    _check_ridge()
    _check_competing_contacts()
    _check_swept_opening()
    with _wrap_scene('ECF Local Wrap') as (ctx, create_mesh):
        body = _wrap_box(create_mesh)
        panel = np.array([(-35, 10, -2), (-23, 10, -2), (-35, 18, -2),
                          (145, 10, 25), (157, 10, 25), (145, 18, 25)], dtype=float)
        cloth = _wrap_panel(ctx, create_mesh, 'Local Wrap panels', body, panel, [(0, 1, 2), (3, 4, 5)], offset=12)
        cloth.data.uv_layers['Cut'].data[4].uv = (.625, .25)
        p = ctx.scene.efit_props
        assert not p.local_wrap, 'Local Wrap must be opt-in'
        p.fit_solver, p.start_alignment, p.local_wrap = 'CONSTRAINED', 'OFF', True
        p.minimum_clearance, p.repair_strain, p.inspection_max_gap = MM, 20, 0
        before, uvs = coordinates(cloth), _uvs(cloth)
        world_before, _ = _world(cloth)

        assert bpy.ops.efit.fit() == {'FINISHED'}
        _check_repair(ctx, body, cloth, before, world_before, 1)
        assert _uvs(cloth) == uvs
        if bpy.ops.efit.compare_strengths.poll():
            assert bpy.ops.efit.compare_strengths() == {'CANCELLED'}

        p.minimum_clearance = 3 * MM
        _check_repair(ctx, body, cloth, before, world_before, 3)
        assert _uvs(cloth) == uvs
        assert bpy.ops.efit.inspect_fit(action='SHOW') == {'FINISHED'}
        assert inspection.visible() and not inspection.visible_areas()
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        assert coordinates(cloth).tobytes() == before.tobytes() and _uvs(cloth) == uvs
        assert not fit_session.has_live_preview() and not bpy.ops.efit.remove.poll()

        assert bpy.ops.efit.fit() == {'FINISHED'}
        _check_repair(ctx, body, cloth, before, world_before, 3)
        preview = coordinates(cloth).tobytes()
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        assert coordinates(cloth).tobytes() == preview and _uvs(cloth) == uvs
        assert not fit_session.has_live_preview()
        assert bpy.ops.efit.remove() == {'FINISHED'}
        assert coordinates(cloth).tobytes() == before.tobytes() and _uvs(cloth) == uvs

        # A preserved row remains buried even though the other rows can move.
        fixed = cloth.vertex_groups.new(name='Pinned rim vertex')
        fixed.add([0], 1, 'REPLACE')
        p.preserve_group = fixed.name
        p.minimum_clearance = MM
        assert bpy.ops.efit.fit.poll(), 'The impossible case must reach Fit, not fail its poll'
        try:
            result = bpy.ops.efit.fit()
        except RuntimeError:
            pass  # Blender raises for operators that report an ERROR before cancelling.
        else:
            assert result == {'CANCELLED'}, 'Local Wrap accepted a buried preserved vertex'
        assert not fit_session.has_live_preview() and not bpy.ops.efit.remove.poll()
        assert coordinates(cloth).tobytes() == before.tobytes() and _uvs(cloth) == uvs
