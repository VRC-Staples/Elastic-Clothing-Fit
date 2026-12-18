"""Avatar editing tools that run outside the live fit session."""

from contextlib import ExitStack

import bpy
from bpy.props import StringProperty
import numpy as np

from . import (
    avatar_archive, avatar_atlas, avatar_bones, avatar_face, avatar_fbx, avatar_import, avatar_materials,
    avatar_mesh, avatar_pose, avatar_reduce, avatar_repair, fit_session, geometry, saved_fit,
)


def _add_key(cloth, name):
    key = cloth.shape_key_add(name=name, from_mix=False)
    if not key or key.name != name or len(key.data) != len(cloth.data.vertices):
        raise ValueError(f"Blender could not create the shape key '{name}'.")
    return key


def _recover_saved_fit(cloth, original):
    # A failed discard may already have removed the vertex identities.
    with ExitStack() as rollback, saved_fit.stage_preview(cloth, original.reshape(-1, 3), rollback):
        rollback.pop_all()


def _convert_saved_fit(cloth, name):
    mesh = cloth.data
    if not name or name == 'Basis' or len(name.encode('utf-8')) > 63:
        raise ValueError('Use a short shape key name other than Basis.')
    if cloth.library or cloth.override_library or mesh.library or mesh.override_library or mesh.users - mesh.use_fake_user > 1 or mesh.shape_keys:
        raise ValueError('Use local, single-user clothing without shape keys.')
    coords = saved_fit.restore_coordinates(cloth)
    if coords is None:
        raise ValueError('Select clothing with a Saved fit.')
    original = coords.astype(np.float32)
    applied = geometry.coordinate_buffer(mesh.vertices)
    with ExitStack() as rollback:
        rollback.callback(mesh.update)
        rollback.callback(mesh.vertices.foreach_set, 'co', applied)
        rollback.callback(setattr, cloth, 'active_shape_key_index', cloth.active_shape_key_index)
        # No keys existed on entry. Clear even a partially created Basis
        # before writing the fitted positions back to the same mesh.
        rollback.callback(cloth.shape_key_clear)
        basis = _add_key(cloth, 'Basis')
        fit = _add_key(cloth, name)
        basis.data.foreach_set('co', original)
        fit.value = 1.0
        cloth.active_shape_key_index = 1
        check = np.empty_like(original)
        for key, expected in ((basis, original), (fit, applied)):
            key.data.foreach_get('co', check)
            if not np.array_equal(check, expected):
                raise ValueError(f"Blender could not save the coordinates for '{key.name}'.")
        mesh.vertices.foreach_set('co', original)
        mesh.update()
        mesh.vertices.foreach_get('co', check)
        if not np.array_equal(check, original) or fit.relative_key != basis or fit.value != 1.0:
            raise ValueError('Blender could not apply the fit as a relative shape key.')
        rollback.callback(_recover_saved_fit, cloth, original)
        saved_fit.discard(cloth)
        rollback.pop_all()


class EFIT_OT_fit_to_shape_key(bpy.types.Operator):
    bl_idname = 'efit.fit_to_shape_key'
    bl_label = 'Saved Fit to Shape Key'
    bl_description = 'Replace Remove Fit with a slider. Zero restores the original. One shows the applied fit'
    bl_options = {'REGISTER', 'UNDO'}

    name: StringProperty(name='Shape key', default='ECF Fit')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or fit_session.has_live_preview() or not fit_session.can_remove(context.active_object):
            cls.poll_message_set('Apply the fit, then select the fitted clothing in Object Mode.')
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, 'name')
        self.layout.label(text='The slider replaces Remove Fit.')
        self.layout.label(text='0 = original, 1 = applied fit')

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}
        name = self.name.strip()
        try:
            _convert_saved_fit(context.active_object, name)
        except (ValueError, RuntimeError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Use {name} instead of Remove Fit.')
        return {'FINISHED'}


CLASSES = (
    *avatar_fbx.CLASSES, *avatar_import.CLASSES, avatar_archive.EFIT_OT_import_avatar_zip,
    *avatar_mesh.CLASSES, *avatar_pose.CLASSES,
    EFIT_OT_fit_to_shape_key, avatar_reduce.EFIT_OT_reduce_avatar, *avatar_materials.CLASSES,
    *avatar_atlas.CLASSES, *avatar_repair.CLASSES, *avatar_bones.CLASSES, *avatar_face.CLASSES,
)


def draw(layout):
    box = layout.box()
    box.label(text='Clothing and detail', icon='MESH_DATA')
    box.operator('efit.fit_to_shape_key', icon='SHAPEKEY_DATA')
    box.operator('efit.reduce_avatar', icon='MOD_DECIM')
    box = layout.box()
    box.label(text='Avatar and Mesh')
    avatar_fbx.draw(box)
    avatar_import.draw(box)
    box.operator('efit.import_avatar_zip', icon='IMPORT')
    avatar_mesh.draw(box)
    avatar_repair.draw(layout)
    avatar_pose.draw(layout)
    avatar_bones.draw(layout)
    avatar_face.draw(layout)
    avatar_materials.draw(layout)
    avatar_atlas.draw(layout)
