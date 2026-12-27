"""Development controls, separate from scored generator trials and the reserved pattern."""

from time import perf_counter

import bpy
import numpy as np
from check_clearance import coordinates, fixture, mesh_object
from elastic_fit import candidate_preview, inspection, touchup
from pilot_panels import CTX, configure, world


def _translations():
    # World chart: target at -2 mm, far inside the lid footprint. A thin
    # vertical fin crosses its interior at 4..6 mm; no common corners.
    body, _, _, _ = fixture(False)
    points = [(-30, -20, -2), (30, -20, -2), (0, 30, -2),
              (0, -10, 4), (0, 10, 4), (0, 0, 6)]
    cloth = mesh_object('Layer controls', points, [(0, 1, 2), (3, 4, 5)])
    configure(body, cloth, amount=0)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    saved = coordinates(cloth)
    rows = []
    for label, dz, expected in [('open lane', 4, 'pass'), ('partial', 2.5, 'fail'),
                                ('deeper', -2, 'fail'), ('fin intersection', 7, 'fail'),
                                ('pinned corner', 4, 'fail'), ('unknown row', 4, 'unknown')]:
        if label == 'pinned corner':
            touchup.edit(CTX, 'PIN', 0, radius=.001)
        report: dict = candidate_preview.evaluate_preview(CTX, 'TRANSLATE', (99 if label == 'unknown row' else 0,), delta=(0., 0., dz*.001))
        np.testing.assert_array_equal(coordinates(cloth), saved)
        rows.append(dict(case=label, expected=expected, height_mm=-2+dz, outcome=report['outcome'], reasons=report['reasons']))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    return rows


def _dense():
    # One low corner of a densely indexed patch, not isolated triangle soup.
    # Two triangles incident to the low corner. No need for a back-facing fold.
    body, _, _, _ = fixture(False)
    points = [(i*5-60, j*5-60, .5 if i == j == 0 else 2) for i in range(25) for j in range(25)]
    faces = [face for i in range(24) for j in range(24) for v in (i*25+j,) for face in ((v, v+25, v+26), (v, v+26, v+1))]
    cloth = mesh_object('Connected cloth', points, faces)
    configure(body, cloth, amount=0)
    assert bpy.ops.efit.fit() == {'FINISHED'}
    initial = world(cloth)
    samples = []
    report: dict = {}
    for _ in range(4):
        start = perf_counter()
        info = inspection.show(CTX)
        measured = perf_counter()
        report = candidate_preview.generate_preview(CTX, (0, 1))
        end = perf_counter()
        np.testing.assert_array_equal(initial, world(cloth))
        assert len(info['areas']) == 1 and report['candidates']
        samples.append(dict(inspect_ms=(measured-start)*1000, generate_ms=(end-measured)*1000))
    assert bpy.ops.efit.preview_cancel() == {'FINISHED'}
    return dict(case='dense corner', vertices=len(points), triangles=len(faces), samples=samples,
                outcomes=[(r['operation'], r['outcome'], r['reasons']) for r in report['candidates']])


def run():
    return [*_translations(), _dense()]
