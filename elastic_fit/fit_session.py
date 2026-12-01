"""Bind a Prepared fit to Blender-owned identities for one live preview."""
from dataclasses import dataclass

import bpy
import numpy as np
from bpy.props import PointerProperty

from .deformation import PreparedFit
from .state import EFIT_PREFIX, _restore_uvs

_ORIGINALS = '_efit_originals'
_SMOOTH_MODIFIERS = (f'{EFIT_PREFIX}Smooth', f'{EFIT_PREFIX}Laplacian')
_BINDINGS = (
    ('efit_preview_scene', bpy.types.Scene),
    ('efit_preview_clothing', bpy.types.Object),
)


@dataclass(frozen=True)
class _Preview:
    prepared: PreparedFit
    preserve_name: str
    saved_uvs: dict | None
    mesh_identity: int


_active: _Preview | None = None


def register():
    for name, kind in _BINDINGS:
        setattr(bpy.types.WindowManager, name, PointerProperty(type=kind, options={'HIDDEN', 'SKIP_SAVE'}))


def unregister():
    retire()
    for name, _ in _BINDINGS:
        delattr(bpy.types.WindowManager, name)


def begin(context, cloth, prepared, *, preserve_name='', saved_uvs=None):
    global _active
    retire()
    manager = context.window_manager
    manager.efit_preview_scene = context.scene
    manager.efit_preview_clothing = cloth
    _active = _Preview(prepared, preserve_name, saved_uvs, _mesh_identity(cloth.data))


def retire():
    global _active
    _active = None
    for manager in bpy.data.window_managers:
        for name, _ in _BINDINGS:
            manager.property_unset(name)


def _mesh_identity(mesh):
    # An RNA pointer property would count as a mesh user and prevent Apply.
    return mesh.session_uid if hasattr(mesh, 'session_uid') else mesh.as_pointer()


def _bound_clothing(manager):
    cloth = manager.efit_preview_clothing
    if cloth is None:
        return None
    mesh = cloth.data
    if (mesh is not None and _mesh_identity(mesh) == _active.mesh_identity
            and len(mesh.vertices) == len(_active.prepared.originals)):
        return cloth
    return None


def has_live_preview():
    return _active is not None and any(
        manager.efit_preview_scene is not None and _bound_clothing(manager) is not None
        for manager in bpy.data.window_managers
    )


def current(context):
    """Return the clothing and its preview only in the scene that started it."""
    manager = context.window_manager
    if _active is None or manager is None or manager.efit_preview_scene != context.scene:
        return None
    cloth = _bound_clothing(manager)
    return (cloth, _active) if cloth is not None else None


def has_originals(cloth):
    return cloth is not None and _ORIGINALS in cloth


def save_originals(cloth, coordinates):
    cloth[_ORIGINALS] = coordinates.ravel().tolist()


def discard_originals(cloth):
    if has_originals(cloth):
        del cloth[_ORIGINALS]


def _write_originals(cloth, flat):
    cloth.data.vertices.foreach_set('co', flat)
    cloth.data.update()
    discard_originals(cloth)


def _finish(context):
    retire()
    settings = context.scene.efit_props
    settings.fit_mode = 'FULL'
    settings.use_exclusive_mode = False
    settings.ui_tab = 'FULL'


def apply(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    if context.active_object and context.active_object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    cloth.select_set(True)
    context.view_layer.objects.active = cloth
    for name in _SMOOTH_MODIFIERS:
        modifier = cloth.modifiers.get(name)
        if modifier is not None:
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    if preview.saved_uvs:
        _restore_uvs(cloth.data, preview.saved_uvs)
    _finish(context)
    bpy.ops.object.select_all(action='DESELECT')
    cloth.select_set(True)
    context.view_layer.objects.active = cloth
    return True


def cancel(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    for name in _SMOOTH_MODIFIERS:
        modifier = cloth.modifiers.get(name)
        if modifier is not None:
            cloth.modifiers.remove(modifier)
    _write_originals(cloth, preview.prepared.originals.ravel())
    _finish(context)
    return True


def remove(cloth):
    """Restore an applied fit from the object, including after a file load."""
    if not has_originals(cloth):
        return False
    flat = cloth[_ORIGINALS]
    if len(flat) != 3 * len(cloth.data.vertices):
        raise ValueError('Clothing vertex count no longer matches the saved fit.')
    for modifier in list(cloth.modifiers):
        if modifier.name.startswith(EFIT_PREFIX):
            cloth.modifiers.remove(modifier)
    _write_originals(cloth, np.asarray(flat, dtype=np.float64))
    if _active is not None and any(manager.efit_preview_clothing == cloth for manager in bpy.data.window_managers):
        retire()
    return True
