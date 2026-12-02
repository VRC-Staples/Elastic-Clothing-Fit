from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING

import bpy
from bpy.props import PointerProperty

from . import deps, saved_fit, state
from .deformation import PreparedFit
from .state import EFIT_PREFIX, _restore_uvs, _save_uvs

if TYPE_CHECKING:
    from .pipeline import FitPreparation

_SMOOTH_MODIFIERS = (f"{EFIT_PREFIX}Smooth", f"{EFIT_PREFIX}Laplacian")
_BINDINGS = (
    ("efit_preview_scene", bpy.types.Scene),
    ("efit_preview_clothing", bpy.types.Object),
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
        setattr(bpy.types.WindowManager, name, PointerProperty(type=kind, options={"HIDDEN", "SKIP_SAVE"}))


def unregister():
    retire()
    for name, _ in _BINDINGS:
        delattr(bpy.types.WindowManager, name)


def start(context, cloth, body, settings) -> "FitPreparation":
    """Fit the current coordinates and publish only after preview setup succeeds."""
    from .pipeline import prepare_fit

    active = context.view_layer.objects.active
    mode = active.mode if active is not None else "OBJECT"
    selected = tuple(context.selected_objects)
    mesh = cloth.data
    with ExitStack() as rollback:
        rollback.callback(_restore_selection, context, selected, active, mode)
        if mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        saved_uvs = _save_uvs(mesh) if settings.preserve_uvs else None
        preparation = prepare_fit(context, cloth, body, settings)
        prepared = preparation.prepared
        weights = state._get_proximity_weights(cloth, settings, prepared, initial_fit=True)
        coordinates = prepared.evaluate(settings, proximity_weights=weights, initial_fit=True, batch_tree=deps.BatchKDTree if deps.PYKDTREE_AVAILABLE else None)

        saved_fit.stage(cloth, prepared.originals, rollback)
        rollback.callback(_write_coordinates, mesh, prepared.originals, saved_uvs)
        _write_coordinates(mesh, coordinates, saved_uvs)
        _restore_selection(context, (cloth,), cloth, "OBJECT")
        obsolete, names = _stage_smoothing(cloth, settings, preparation.preserve_name, rollback, cleanup=settings.cleanup)
        rollback.callback(retire)
        _publish(context, cloth, prepared, preserve_name=preparation.preserve_name, saved_uvs=saved_uvs)
        _finish_smoothing(cloth, obsolete, names)
        rollback.pop_all()
    return preparation


def _restore_selection(context, selected, active, mode):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in selected:
        obj.select_set(True)
    context.view_layer.objects.active = active
    if mode != "OBJECT" and active.mode != mode:
        bpy.ops.object.mode_set(mode=mode)


def _write_coordinates(mesh, coordinates, saved_uvs):
    mesh.vertices.foreach_set("co", coordinates.ravel())
    mesh.update()
    if saved_uvs:
        _restore_uvs(mesh, saved_uvs)


def sync_smoothing(cloth, settings, preserve_name):
    with ExitStack() as rollback:
        obsolete, names = _stage_smoothing(cloth, settings, preserve_name, rollback)
        _finish_smoothing(cloth, obsolete, names)
        rollback.pop_all()


def _stage_smoothing(cloth, settings, preserve_name, rollback, *, cleanup=False):
    modifiers = cloth.modifiers
    obsolete = [mod for mod in modifiers if mod.name.startswith(EFIT_PREFIX)] if cleanup else []
    names = []
    smooth, laplacian = _SMOOTH_MODIFIERS
    plan = (
        (
            smooth,
            settings.smooth_iterations > 0,
            "CORRECTIVE_SMOOTH",
            {"smooth_type": "SIMPLE", "use_only_smooth": False},
            {"factor": settings.smooth_factor, "iterations": settings.smooth_iterations},
        ),
        (
            laplacian,
            settings.post_laplacian,
            "LAPLACIANSMOOTH",
            {"lambda_border": 0.0, "use_volume_preserve": True, "use_normalized": True},
            {"lambda_factor": settings.laplacian_factor, "iterations": settings.laplacian_iterations},
        ),
    )
    for name, enabled, kind, defaults, values in plan:
        modifier = None if cleanup else modifiers.get(name)
        if not enabled:
            if modifier is not None:
                obsolete.append(modifier)
            continue
        if modifier is None:
            modifier = modifiers.new(name, kind)
            rollback.callback(modifiers.remove, modifier)
            names.append((modifier, name))
            if preserve_name:
                defaults.update(vertex_group=preserve_name, invert_vertex_group=True)
            for attr, value in defaults.items():
                setattr(modifier, attr, value)
        else:
            for attr in values:
                rollback.callback(setattr, modifier, attr, getattr(modifier, attr))
        for attr, value in values.items():
            setattr(modifier, attr, value)
    return obsolete, names


def _finish_smoothing(cloth, obsolete, names):
    for modifier in obsolete:
        cloth.modifiers.remove(modifier)
    for modifier, name in names:
        modifier.name = name


def _publish(context, cloth, prepared, *, preserve_name="", saved_uvs=None):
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
    return mesh.session_uid if hasattr(mesh, "session_uid") else mesh.as_pointer()


def _bound_clothing(manager, preview: _Preview):
    cloth = manager.efit_preview_clothing
    if cloth is None:
        return None
    mesh = cloth.data
    if mesh is not None and _mesh_identity(mesh) == preview.mesh_identity and len(mesh.vertices) == len(preview.prepared.originals):
        return cloth
    return None


def has_live_preview():
    preview = _active
    return preview is not None and any(
        manager.efit_preview_scene is not None and _bound_clothing(manager, preview) is not None for manager in bpy.data.window_managers
    )


def current(context):
    """Return the clothing and its preview only in the scene that started it."""
    preview = _active
    manager = context.window_manager
    if preview is None or manager is None or manager.efit_preview_scene != context.scene:
        return None
    cloth = _bound_clothing(manager, preview)
    return (cloth, preview) if cloth is not None else None


def can_remove(cloth):
    return saved_fit.can_restore(cloth)


def _write_originals(cloth, flat):
    cloth.data.vertices.foreach_set("co", flat)
    cloth.data.update()
    saved_fit.discard(cloth)


def _finish(context):
    retire()
    settings = context.scene.efit_props
    settings.fit_mode = "FULL"
    settings.use_exclusive_mode = False
    settings.ui_tab = "FULL"


def apply(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    if context.active_object and context.active_object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    cloth.select_set(True)
    context.view_layer.objects.active = cloth
    for name in _SMOOTH_MODIFIERS:
        modifier = cloth.modifiers.get(name)
        if modifier is not None:
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    if preview.saved_uvs:
        _restore_uvs(cloth.data, preview.saved_uvs)
    _finish(context)
    bpy.ops.object.select_all(action="DESELECT")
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
    flat = saved_fit.restore_coordinates(cloth)
    if flat is None:
        return False
    for modifier in list(cloth.modifiers):
        if modifier.name.startswith(EFIT_PREFIX):
            cloth.modifiers.remove(modifier)
    _write_originals(cloth, flat)
    if _active is not None and any(manager.efit_preview_clothing == cloth for manager in bpy.data.window_managers):
        retire()
    return True
