"""Archive selection, texture lifetime, and reference SMD skinning on generated data."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import bpy
import numpy as np


_REFERENCE = '''version 1
nodes
4 "Clasp" 2
2 "Band" -1
end
skeleton
time 0
2 0 0 1 0 0 0
4 0 0 2 0 0 0
end
triangles
Ribbon
2 0 0 0 0 0 1 0 0
2 1 0 0 0 0 1 1 0 1 4 0.25
4 1 1 0 0 0 1 1 1
Ribbon
2 0 0 0 0 0 1 0.5 0
4 1 1 0 0 0 1 1 1
4 0 1 0 0 0 1 0 1
end
'''


def _reject(path, **options):
    before = set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures), set(bpy.data.scenes)
    assert bpy.ops.efit.import_avatar_zip(filepath=str(path), **options) == {'CANCELLED'}
    assert before == (set(bpy.data.objects), set(bpy.data.meshes), set(bpy.data.armatures), set(bpy.data.scenes))


def check():
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'outfit.zip'
        for extra in ('../escape.obj', 'outer\\..\\inner.obj', 'C:/model.obj', 'A.SMD'):
            with ZipFile(path, 'w') as archive:
                archive.writestr('a.smd', _REFERENCE)
                archive.writestr(extra, 'unused')
            _reject(path, member='a.smd')
        with ZipFile(path, 'w') as archive:
            archive.writestr('outfit/a.smd', _REFERENCE)
            archive.writestr('cycle.smd', _REFERENCE.replace('"Band" -1', '"Band" 4'))
        _reject(path)
        _reject(path, member='cycle.smd')
        assert bpy.ops.efit.import_avatar_zip(filepath=str(path), member='outfit/a.smd') == {'FINISHED'}
        obj = bpy.context.active_object
        rig = obj.find_armature()
        assert rig.data.bones['Clasp'].parent.name == 'Band'
        np.testing.assert_allclose(rig.data.bones['Clasp'].head_local[:], [0, 0, 0.0762], atol=1e-7)
        assert len(obj.data.vertices) == 4 and len(obj.data.polygons) == 2
        assert obj.data.uv_layers[0].data[3].uv.x == 0.5 and obj.data.uv_layers[0].data[0].uv.x == 0
        rig.pose.bones['Clasp'].location.x = 0.04
        mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        np.testing.assert_allclose([v.co.x for v in mesh.vertices], [0, 0.0354, 0.0654, 0.04], atol=1e-6)

        image = bpy.data.images.new('Archive sample', 1, 1)
        image.filepath_raw = str(Path(folder) / 'color.png')
        image.file_format = 'PNG'
        image.pixels[:] = (0, 1, 0, 1)
        image.save()
        bpy.data.images.remove(image)
        with ZipFile(path, 'w') as archive:
            archive.writestr('dress.obj', 'mtllib dress.mtl\no Dress\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl Silk\nf 1 2 3\n')
            archive.writestr('dress.mtl', 'newmtl Silk\nKd 1 1 1\nmap_Kd color.png\n')
            archive.write(Path(folder) / 'color.png', 'color.png')
        assert bpy.ops.efit.import_avatar_zip(filepath=str(path)) == {'FINISHED'}
        material = bpy.context.active_object.data.materials[0]
        texture, = [node.image for node in material.node_tree.nodes if node.type == 'TEX_IMAGE']
    assert texture.packed_file and not Path(bpy.path.abspath(texture.filepath)).exists()
    np.testing.assert_allclose(texture.pixels[:], [0, 1, 0, 1], atol=1/255)
