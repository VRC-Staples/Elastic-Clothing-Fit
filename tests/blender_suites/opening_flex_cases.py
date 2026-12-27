"""Check bounded Local Wrap opening changes on an analytic square tube."""

import bpy
import numpy as np

from check_clearance import MM, POSITION_TOLERANCE, coordinates, square
from elastic_fit import fit_session
from pilot_openings import _operator, _world
from wrap_cases import _report, _wrap_panel, _wrap_scene


_GAP_MM = 1
_BODY_WIDTH_MM = 40
_ORIGINAL_WIDTH_MM = 38
_FLEX_PCT = 15
_EDGE_PCT = 20


def _fixture(ctx, create_mesh):
    sides = [(i, j, j + 4, i + 4) for i, j in zip(range(4), (1, 2, 3, 0))]
    body = create_mesh('Tall square prism',
                       square(0, 0, -80, _BODY_WIDTH_MM / 2) + square(0, 0, 80, _BODY_WIDTH_MM / 2),
                       sides + [(3, 2, 1, 0), (4, 5, 6, 7)])
    tube = square(0, 0, -10, _ORIGINAL_WIDTH_MM / 2) + square(0, 0, 10, _ORIGINAL_WIDTH_MM / 2)
    faces = [face for a, b, c, d in sides for face in ((a, b, c), (a, c, d))]
    return body, _wrap_panel(ctx, create_mesh, 'Open square tube', body, tube, faces, offset=0)


def _layout(cloth):
    mesh = cloth.data
    return (mesh, tuple(tuple(edge.vertices) for edge in mesh.edges),
            tuple(tuple(face.vertices) for face in mesh.polygons),
            tuple((layer.name, tuple(tuple(corner.uv) for corner in layer.data)) for layer in mesh.uv_layers))


def _require_idle(cloth):
    assert not fit_session.has_live_preview() and not fit_session.needs_recovery(cloth)
    assert not bpy.ops.efit.remove.poll(), 'Fit left a saved result'


def _refuse_fit(cloth, original, layout, case):
    assert bpy.ops.efit.fit.poll(), case
    assert _operator(bpy.ops.efit.fit), f'Fit accepted {case}'
    _require_idle(cloth)
    assert coordinates(cloth).tobytes() == original and _layout(cloth) == layout, case


def _require_preview(ctx, cloth):
    bound = fit_session.current(ctx)
    assert bound is not None and bound[0] == cloth, 'Fit did not retain the clothing Preview'
    return bound[1]


def _check_preview(ctx, body, cloth, layout, *, operator=False):
    assert _layout(cloth) == layout, 'Preview changed indexed topology or UVs'
    world, _ = _world(cloth)
    world -= np.asarray(body.location) / MM
    report = _report(ctx, body, cloth, operator=operator)
    assert report['preview']['below_gap'] == report['preview']['contacts'] == 0, report
    assert report['crossings']['new_pairs'] == 0, report
    assert report['deformation']['over_limit'] == report['deformation']['collapsed'] == report['deformation']['reversed'] == 0, report

    openings = {row['seed']: row for row in report['openings']}
    assert len(report['openings']) == 2 and openings.keys() == {0, 4}, report
    unit_rim = np.asarray(square(0, 0, 0, .5))
    # Each wall must stay outside its corresponding body face; a translation
    # that sends the entire tube past one side is not a fit around the body.
    min_width = _BODY_WIDTH_MM + 2 * _GAP_MM
    max_width = _ORIGINAL_WIDTH_MM * (1 + _FLEX_PCT / 100)
    for seed, row in openings.items():
        rim = world[seed:seed + 4]
        width = np.ptp(rim[:, :2], axis=0).min()
        assert min_width - POSITION_TOLERANCE <= width <= max_width + POSITION_TOLERANCE, (seed, width)
        assert (rim[:, :2] * (2 * unit_rim[:, :2])).min() >= min_width / 2 - POSITION_TOLERANCE, rim
        # Subtract the free translation. Both axes must share one scale in the
        # original plane; a skew, rotation or independent corner shift is not flex.
        np.testing.assert_allclose(rim - rim.mean(axis=0), unit_rim * width, atol=POSITION_TOLERANCE, rtol=0)
        assert row['vertices'] == 4 and row['loss_pct'] < 0 and not row['folded'] and not row['collapsed'], row
        np.testing.assert_allclose((row['original_mm'], row['preview_mm']), (_ORIGINAL_WIDTH_MM, width),
                                   atol=POSITION_TOLERANCE, rtol=0)


def check_opening_flex():
    with _wrap_scene('ECF Opening Flex') as (ctx, create_mesh):
        body, cloth = _fixture(ctx, create_mesh)
        p = ctx.scene.efit_props
        assert p.opening_flex == 0, 'Max Opening Change must be opt-in'
        p.fit_solver, p.local_wrap, p.minimum_clearance = 'CONSTRAINED', True, _GAP_MM * MM
        p.repair_strain = _EDGE_PCT
        original, layout = coordinates(cloth).tobytes(), _layout(cloth)

        # Even 5% permits only 39.9 mm, short of the 42 mm clear opening.
        _refuse_fit(cloth, original, layout, 'translation only')
        p.opening_flex = 5
        _refuse_fit(cloth, original, layout, 'a 5% opening cap')
        p.opening_flex, p.repair_strain = _FLEX_PCT, 5
        _refuse_fit(cloth, original, layout, 'a 5% edge cap despite a sufficient opening cap')
        p.repair_strain = _EDGE_PCT

        assert bpy.ops.efit.fit() == {'FINISHED'}
        _check_preview(ctx, body, cloth, layout, operator=True)
        assert bpy.ops.efit.inspect_fit(action='SHOW') == {'FINISHED'}
        live = _require_preview(ctx, cloth)
        last_good = coordinates(cloth).tobytes()
        p.opening_flex = 5
        assert _require_preview(ctx, cloth) is live and live.error, 'Too-tight cap did not mark the live Preview'
        assert coordinates(cloth).tobytes() == last_good and _layout(cloth) == layout
        assert bpy.ops.efit.preview_apply() == {'CANCELLED'}, 'Apply accepted the last good shape under the new cap'
        assert _require_preview(ctx, cloth) is live
        assert coordinates(cloth).tobytes() == last_good and _layout(cloth) == layout

        p.opening_flex = _FLEX_PCT
        assert _require_preview(ctx, cloth) is live and not live.error
        _check_preview(ctx, body, cloth, layout)
        preview = coordinates(cloth).tobytes()
        assert bpy.ops.efit.preview_apply() == {'FINISHED'}
        assert not fit_session.has_live_preview()
        assert coordinates(cloth).tobytes() == preview and _layout(cloth) == layout
        assert bpy.ops.efit.remove() == {'FINISHED'}
        _require_idle(cloth)
        assert coordinates(cloth).tobytes() == original and _layout(cloth) == layout

        assert bpy.ops.efit.fit() == {'FINISHED'}
        _check_preview(ctx, body, cloth, layout)
        assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
        _require_idle(cloth)
        assert coordinates(cloth).tobytes() == original and _layout(cloth) == layout

        pinned = cloth.vertex_groups.new(name='Pinned opening corner')
        pinned.add([0], 1, 'REPLACE')
        p.preserve_group = pinned.name
        _refuse_fit(cloth, original, layout, 'an opening touching a preserved row')
        p.preserve_group = ''
        rigid = cloth.vertex_groups.new(name='Rigid opening edge')
        rigid.add([0, 1], 1, 'REPLACE')
        p.rigid_group = rigid.name
        _refuse_fit(cloth, original, layout, 'an opening touching Move Together')
