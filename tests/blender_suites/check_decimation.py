"""Compare the same Smart collapse with motion weighting off and on."""

import json

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np

from check_geometry_tools import mesh_object, select


def patch(name, side=25):
    points = [(x * 0.002, y * 0.002, 0.0) for y in range(side) for x in range(side)]
    faces = []
    for y in range(side - 1):
        for x in range(side - 1):
            a = y * side + x
            faces.extend(((a, a + 1, a + side + 1), (a, a + side + 1, a + side)))
    return mesh_object(name, points, faces)


def measure(profile, strength):
    obj = patch('Expression')
    obj.shape_key_add(name='Basis')
    shape = obj.shape_key_add(name='Motion', from_mix=False)
    for i, point in enumerate(shape.data):
        point.co.z = 0.004 * profile(i % 25 - 12, i // 25 - 12)
    expected = [v.co.copy() for v in shape.data]
    select(obj)
    assert bpy.ops.efit.reduce_avatar(triangles=300, animation_weight=strength) == {'FINISHED'}
    mesh = bpy.context.object.data
    shape = mesh.shape_keys.key_blocks['Motion']
    surface = BVHTree.FromPolygons([p.co for p in shape.data], [p.vertices[:] for p in mesh.polygons])
    # Distance in mm from each original expression sample to the reduced
    # expression surface. This is one-way RMS, not a Hausdorff guarantee.
    errors = np.array([surface.find_nearest(p)[3] * 1000 for p in expected])
    mesh.calc_loop_triangles()
    return float(np.sqrt(np.mean(errors ** 2))), len(mesh.loop_triangles)


def masked_panel():
    parent, child = patch('Base panel', 13), patch('Masked panel', 13)
    child.parent = parent
    parent.location.x = 2
    child.shape_key_add(name='Basis')
    shape = child.shape_key_add(name='Raise', from_mix=False)
    for point in shape.data:
        point.co.z = 0.004
    shape.vertex_group = 'Spot'
    child.vertex_groups.new(name='Spot').add([84], 1, 'REPLACE')
    shape.value = 1
    select(parent, child)
    assert bpy.ops.efit.reduce_avatar(triangles=200, animation_weight=1) == {'FINISHED'}
    reduced = bpy.context.object
    other, = [o for o in bpy.context.selected_objects if o != reduced]
    assert reduced != parent and other != child and other.parent == reduced
    reduced.location.x += 1
    evaluated = other.evaluated_get(bpy.context.evaluated_depsgraph_get())
    peak = max(evaluated.data.vertices, key=lambda v: v.co.z)
    np.testing.assert_allclose(evaluated.matrix_world @ peak.co, (3.012, 0.012, 0.004), atol=1e-6)
    assert child.parent == parent and parent.location.x == 2


def main():
    masked_panel()
    profiles = {'fold': lambda x, y: max(0, 1 - abs(x) / 2) * max(0, 1 - abs(y) / 4),
                'dimple': lambda x, y: np.exp(-(x*x + y*y) / 3),
                'broad': lambda x, y: np.exp(-(x*x + y*y) / 40)}
    metrics = []
    for name, profile in profiles.items():
        for mode, strength in [('uniform', 0), ('motion', 1)]:
            rms, triangles = measure(profile, strength)
            metrics.append(dict(name=f'{name}_{mode}_rms', value=rms, unit='mm', limit=0.1 if mode == 'motion' else None))
            metrics.append(dict(name=f'{name}_{mode}_triangles', value=triangles, unit='triangles', limit=300))
    print('@@ECF_DECIMATION@@ ' + json.dumps(dict(cases=len(profiles), metrics=metrics,
          scope='Three generated 1,152-triangle panels, 4 mm expressions. One-way surface RMS at 625 source vertices. Smart, target 300, motion weight 0 vs 1.')))


if __name__ == '__main__':
    main()
