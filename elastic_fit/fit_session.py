from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING

import bmesh
import bpy
import numpy as np
from bpy.props import PointerProperty

from . import saved_fit, state
from .deformation import PreparedFit
from .preview_smoothing import PreviewSmoothing, is_previous_smoothing, startup_cleanup
from .state import _restore_uvs, _save_uvs

if TYPE_CHECKING:
    from .pipeline import FitPreparation

_BINDINGS = (
    ("efit_preview_scene", bpy.types.Scene),
    ("efit_preview_clothing", bpy.types.Object),
)


class PreviewBakeError(RuntimeError):
    """Apply could not bake smoothing without changing the live Preview."""


@dataclass(frozen=True)
class _Preview:
    prepared: PreparedFit
    smoothing: PreviewSmoothing
    saved_uvs: dict | None
    mesh_identity: int
    layout: saved_fit.PreviewLayout

    def require_layout(self, mesh, *, restore_uvs=False, live=False):
        try:
            self.layout.require(mesh, restore_uvs=restore_uvs, live=live)
        except ValueError as exc:
            raise PreviewBakeError(str(exc)) from exc


_active: _Preview | None = None


def register():
    for name, kind in _BINDINGS:
        setattr(bpy.types.WindowManager, name, PointerProperty(type=kind, options={"HIDDEN", "SKIP_SAVE"}))


def unregister():
    retire()
    for name, _ in _BINDINGS:
        delattr(bpy.types.WindowManager, name)


def fit_blockers(cloth):
    """Use the current modifier names and types for warnings, Fit and Clear Blockers."""
    keys = cloth.data.shape_keys
    modifiers = [mod for mod in cloth.modifiers if mod.type != "ARMATURE" and not is_previous_smoothing(mod)]
    return keys is not None and len(keys.key_blocks) > 0, modifiers


def start(context, cloth, body, settings) -> "FitPreparation":
    """Fit the current coordinates and publish only after preview setup succeeds."""
    from .pipeline import prepare_fit

    previous_modifiers = startup_cleanup(cloth, cleanup=settings.cleanup)
    other = saved_fit.shared_saved_fit_clothing(cloth)
    if other is not None:
        raise ValueError(
            f"'{other.name}' has a saved fit that uses the same mesh as '{cloth.name}'. Make the linked copy single-user or unlink it, then try again."
        )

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
        coordinates = prepared.evaluate(settings, proximity_weights=weights, initial_fit=True)

        with saved_fit.stage_preview(cloth, prepared.originals, rollback, track_uvs=bool(saved_uvs)) as layout:
            rollback.callback(_write_coordinates, mesh, prepared.originals, saved_uvs)
            _write_coordinates(mesh, coordinates, saved_uvs)
            _restore_selection(context, (cloth,), cloth, "OBJECT")
            smoothing = PreviewSmoothing(preparation.preserve_name)
            owned, obsolete = smoothing.stage(cloth, settings, rollback)
            rollback.callback(retire)
            _publish(context, cloth, prepared, layout=layout, smoothing=smoothing, saved_uvs=saved_uvs)
            smoothing.finish(cloth, owned, previous_modifiers + obsolete)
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


def _publish(context, cloth, prepared, *, layout: saved_fit.PreviewLayout, smoothing: PreviewSmoothing | None = None, saved_uvs=None):
    global _active
    retire()
    manager = context.window_manager
    manager.efit_preview_scene = context.scene
    manager.efit_preview_clothing = cloth
    mesh = cloth.data
    _active = _Preview(
        prepared,
        smoothing if smoothing is not None else PreviewSmoothing(),
        saved_uvs,
        _mesh_identity(mesh),
        layout,
    )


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


def _uses_preview_mesh(cloth) -> bool:
    preview = _active
    if cloth is None or preview is None:
        return False
    for manager in bpy.data.window_managers:
        if manager.efit_preview_clothing == cloth:
            return True
        if manager.efit_preview_scene is not None:
            bound = _bound_clothing(manager, preview)
            if bound is not None and bound.data == cloth.data:
                return True
    return False


def can_remove(cloth):
    return not _uses_preview_mesh(cloth) and saved_fit.can_restore(cloth)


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


def _apply_smoothing_modifier(staged, name: str, kind: str) -> None:
    modifier = staged.modifiers.get(name)
    if modifier is None or modifier.type != kind:
        raise PreviewBakeError(f"Smoothing modifier '{name}' is missing or changed in the bake.")
    try:
        result = bpy.ops.object.modifier_apply(modifier=name)
    except RuntimeError as exc:
        raise PreviewBakeError(f"Could not bake '{name}': {exc}") from exc
    if result != {"FINISHED"} or name in staged.modifiers:
        raise PreviewBakeError(f"Blender did not bake '{name}'.")


def _bake_smoothing(context, cloth, modifiers: tuple[tuple[str, str], ...], preview: _Preview) -> np.ndarray:
    mesh = cloth.data
    if mesh.users - mesh.use_fake_user > 1:
        raise PreviewBakeError("The clothing shares its mesh. Make it single-user before applying smoothing.")

    # Blender removes each modifier as it bakes. Keep all bakes off the live mesh until they succeed.
    with ExitStack() as cleanup:
        baked_mesh = mesh.copy()
        cleanup.callback(bpy.data.meshes.remove, baked_mesh)
        staged = cloth.copy()
        cleanup.callback(bpy.data.objects.remove, staged, do_unlink=True)
        staged.data = baked_mesh
        context.scene.collection.objects.link(staged)
        with context.temp_override(object=staged, active_object=staged):
            for name, kind in modifiers:
                _apply_smoothing_modifier(staged, name, kind)
        preview.require_layout(baked_mesh)
        return _mesh_coordinates(baked_mesh)


def _mesh_coordinates(mesh) -> np.ndarray:
    coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coordinates)
    return coordinates


def _validate_saved_uvs(mesh, saved_uvs: dict | None) -> None:
    if not saved_uvs:
        return
    if mesh.is_editmode:
        edit_mesh = bmesh.from_edit_mesh(mesh)
        layers = edit_mesh.loops.layers.uv
        length = sum(len(face.loops) for face in edit_mesh.faces) * 2
    else:
        layers = mesh.uv_layers
        length = len(mesh.loops) * 2
    for name, values in saved_uvs.items():
        if layers.get(name) is not None and len(values) != length:
            raise PreviewBakeError(f"UV layer '{name}' no longer matches the Preview's saved UVs. Undo back to before Fit.")


def _commit_preview_mesh(mesh, coordinates: np.ndarray | None, saved_uvs: dict | None) -> None:
    _validate_saved_uvs(mesh, saved_uvs)
    before_uvs = _save_uvs(mesh) if saved_uvs else None
    try:
        with ExitStack() as rollback:
            if before_uvs:
                rollback.callback(_restore_uvs, mesh, before_uvs)
            if coordinates is not None:
                rollback.callback(_write_coordinates, mesh, _mesh_coordinates(mesh), None)
                _write_coordinates(mesh, coordinates, saved_uvs)
            elif saved_uvs:
                _restore_uvs(mesh, saved_uvs)
            rollback.pop_all()
    except (RuntimeError, ValueError, TypeError) as exc:
        raise PreviewBakeError(f"Could not write the fitted mesh: {exc}") from exc


def apply(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    modifiers = tuple(preview.smoothing.resolve(cloth).values())
    if cloth.name not in context.view_layer.objects:
        raise PreviewBakeError("The clothing is not in the active View Layer. Switch to its View Layer, then try again.")
    mesh = cloth.data
    _validate_saved_uvs(mesh, preview.saved_uvs)
    preview.require_layout(mesh, restore_uvs=True)
    with ExitStack() as rollback:
        if _enter_object_mode(context, rollback):
            preview.require_layout(mesh, restore_uvs=True)
        coordinates = _bake_smoothing(context, cloth, tuple((modifier.name, modifier.type) for modifier in modifiers), preview) if modifiers else None
        _commit_preview_mesh(mesh, coordinates, preview.saved_uvs)
        for modifier in modifiers:
            cloth.modifiers.remove(modifier)
        rollback.pop_all()
    preview.layout.finish_apply(mesh)
    _finish(context)
    bpy.ops.object.select_all(action="DESELECT")
    cloth.select_set(True)
    context.view_layer.objects.active = cloth
    return True


def _enter_object_mode(context, rollback):
    active = context.active_object
    if active is None or active.mode == "OBJECT":
        return False
    mode = active.mode
    result = bpy.ops.object.mode_set(mode="OBJECT")
    if result != {"FINISHED"} or active.mode != "OBJECT":
        raise PreviewBakeError("Switch the active object to Object Mode before finishing the Preview.")
    rollback.callback(bpy.ops.object.mode_set, mode=mode)
    return True


def cancel(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    preview.require_layout(cloth.data)
    modifiers = tuple(preview.smoothing.resolve(cloth).values())
    with ExitStack() as rollback:
        if _enter_object_mode(context, rollback):
            preview.require_layout(cloth.data)
        for modifier in modifiers:
            cloth.modifiers.remove(modifier)
        _write_originals(cloth, preview.prepared.originals.ravel())
        rollback.pop_all()
    _finish(context)
    return True


def remove(cloth):
    """Restore an applied fit from the object, including after a file load."""
    if _uses_preview_mesh(cloth):
        return False
    flat = saved_fit.restore_coordinates(cloth)
    if flat is None:
        return False
    _write_originals(cloth, flat)
    return True
