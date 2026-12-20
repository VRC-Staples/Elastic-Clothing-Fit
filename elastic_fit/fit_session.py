from contextlib import ExitStack
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING

import bmesh
import bpy
import numpy as np
from bpy.props import PointerProperty

from . import fit_groups, geometry, saved_fit
from .clearance import RepairRejected
from .deformation import PreparedFit
from .fit_strategy import Classic, PosedFit, strategy_for
from .preview_smoothing import SmoothingOwnershipError, is_previous_smoothing, startup_cleanup
from .state import _restore_uvs, _save_uvs

if TYPE_CHECKING:
    from .pipeline import FitPreparation

_SHAPE_KEY_CONFLICT = "The clothing now has shape keys. Undo back to before you added them."
_BINDINGS = (
    ("efit_preview_scene", bpy.types.Scene),
    ("efit_preview_clothing", bpy.types.Object),
)


class PreviewBakeError(RuntimeError):
    """The requested operation cannot safely change the Preview."""


@dataclass(frozen=True)
class PreviewStatus:
    error: str
    smoothing_conflict: bool = False
    modifiers: tuple = ()


def _evaluate(context, cloth, prepared, strategy, settings, *, initial_fit=False, profile=False):
    start = perf_counter() if profile else 0.0
    prepared.refresh_offset(context, settings.offset)
    weights = fit_groups.prepare_groups(prepared, cloth, settings, initial_fit=initial_fit)
    proximity = perf_counter() - start if profile else 0.0
    coordinates = strategy.evaluate(context, cloth, prepared, settings, proximity_weights=weights, initial_fit=initial_fit, profile=profile)
    if profile:
        prepared.last_timings["prox"] = proximity
    return coordinates


@dataclass
class FitSession:
    prepared: PreparedFit
    strategy: Classic | PosedFit
    saved_uvs: dict | None
    mesh_identity: int
    layout: saved_fit.PreviewLayout
    error: str = ""
    showing_start: bool = False
    _updating: bool = False
    _pending_smoothing: bool = False
    pending_offset: bool = False
    _rejected: set = field(default_factory=set)

    def reject_control(self, row, key):
        # RNA rollback can restore valid geometry without correcting the request.
        self._rejected.add((row, key))

    def accept_controls(self, row, keys):
        for key in keys:
            self._rejected.discard((row, key))

    def modifiers(self, cloth):
        smoothing = self.strategy.smoothing
        return tuple(smoothing.resolve(cloth).values()) if smoothing else ()

    def status(self, cloth):
        """Cheap blockers for display. Apply also checks layout and evaluated pose."""
        try:
            modifiers = self.modifiers(cloth)
        except SmoothingOwnershipError as exc:
            return PreviewStatus(str(exc), smoothing_conflict=True)
        if cloth.data.shape_keys:
            return PreviewStatus(_SHAPE_KEY_CONFLICT)
        if self.pending_offset:
            return PreviewStatus("Wait for the new distance to appear in Preview.")
        if self.showing_start and not self.error:
            return PreviewStatus("Turn off Show Starting Position to apply the fit.")
        if self._rejected:
            names = ", ".join(sorted({key for _, key in self._rejected}))
            return PreviewStatus(f"Correct the rejected Preview settings ({names}) or cancel before Apply.")
        return PreviewStatus(self.error, modifiers=modifiers)

    def adjust(self, context, cloth, *, smoothing_only=False, profile=False):
        if self._updating:
            return
        self._updating = True
        try:
            smoothing = self.strategy.smoothing
            if smoothing_only and smoothing:
                self._pending_smoothing = True
            require_private_clothing(cloth)
            if cloth.data.is_editmode:
                raise PreviewBakeError("In Object Mode, adjust a slider to refresh Preview.")
            settings = context.scene.efit_props
            if smoothing_only and smoothing and not self.error:
                self.require_layout(cloth.data)
                smoothing.sync(cloth, settings)
                self._pending_smoothing = False
                return
            self.require_layout(cloth.data, live=True)
            self.modifiers(cloth)
            show_start = self.prepared.alignment_y is not None and settings.show_start_position
            if show_start:
                coordinates = self.prepared.positions
                if self.prepared.pose is not None:
                    coordinates = self.prepared.pose.unpose(coordinates)
            else:
                coordinates = _evaluate(context, cloth, self.prepared, self.strategy, settings, profile=profile)
            if self._pending_smoothing and smoothing:
                smoothing.sync(cloth, settings)
                self._pending_smoothing = False
            start = perf_counter() if profile else 0.0
            _write_coordinates(cloth.data, coordinates, None)
            self.showing_start = show_start
            if profile:
                self.prepared.last_timings["fset"] = perf_counter() - start
            self.error = ""
        except Exception as exc:
            # Blender consumes exceptions from RNA callbacks. Never allow a
            # failed update to commit an older shape under the new settings.
            self.error = str(exc) or "Preview failed. Adjust the settings or cancel the fit."
            raise
        finally:
            self._updating = False

    def require_layout(self, mesh, *, restore_uvs=False, live=False):
        if mesh.shape_keys:
            raise PreviewBakeError(_SHAPE_KEY_CONFLICT)
        try:
            self.layout.require(mesh, restore_uvs=restore_uvs, live=live)
        except ValueError as exc:
            raise PreviewBakeError(str(exc)) from exc


_active: FitSession | None = None


def private_clothing(cloth):
    mesh = cloth.data
    return saved_fit.data_users(cloth) <= 1 and not (mesh.library or mesh.override_library or cloth.library or cloth.override_library)


def require_private_clothing(cloth):
    # A linked copy can appear after Fit starts. Cancel must remain available.
    if not private_clothing(cloth):
        raise PreviewBakeError(f"Make '{cloth.name}' and its mesh local and single-user before editing the clothing.")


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


def _initial_fit(context, cloth, body, settings):
    from .pipeline import prepare_fit

    def evaluate(preparation):
        prepared = preparation.prepared
        if settings.fit_mode == "EXCLUSIVE" and not prepared.fitted_indices:
            raise ValueError("Assign vertices with positive weights to at least one group in Groups to Fit.")
        strategy = strategy_for(context, cloth, body, preparation, settings)
        coordinates = _evaluate(context, cloth, prepared, strategy, settings, initial_fit=True)
        return preparation, strategy, coordinates

    def candidate(shift_y):
        return evaluate(prepare_fit(context, cloth, body, settings, shift_y=shift_y))

    initial = prepare_fit(context, cloth, body, settings)
    if initial.alternate_y is not None:
        # Only Constrained Auto supplies a second placement. Rebuild the
        # wrap from the source; never move an already corrected result.
        try:
            return evaluate(initial)
        except RepairRejected:
            alternate = initial.alternate_y
        del initial
        return candidate(alternate)

    proposed = evaluate(initial)
    del initial
    shift = proposed[0].prepared.alignment_y
    # Constrained checks its own clearance. Never override a manual placement.
    if settings.start_alignment != "AUTO" or settings.fit_solver != "CLASSIC" or not shift:
        return proposed

    screen = geometry.AlignmentScreen(body.evaluated_get(context.evaluated_depsgraph_get()))
    score = screen.measure(context, cloth, proposed[2])
    if not any(score):
        return proposed

    baseline = candidate(0.0)
    limits = screen.measure(context, cloth, baseline[2])

    def no_worse(values):
        return all(value <= limit for value, limit in zip(values, limits))

    if no_worse(score):
        return proposed
    # Try one shorter step, not a search fitted to a particular garment.
    del proposed
    shorter = candidate(shift * 0.5)
    if no_worse(screen.measure(context, cloth, shorter[2])):
        return shorter
    return baseline


def start(context, cloth, body, settings) -> "FitPreparation":
    """Fit the current coordinates and publish only after preview setup succeeds."""
    if has_live_preview():
        raise PreviewBakeError("Finish the current Preview before starting another fit.")
    previous_modifiers = startup_cleanup(cloth, cleanup=settings.cleanup)
    other = saved_fit.shared_saved_fit_clothing(cloth)
    if other is not None:
        raise ValueError(
            f"'{other.name}' has a saved fit that uses the same mesh as '{cloth.name}'. Make the linked copy single-user or unlink it, then try again."
        )
    require_private_clothing(cloth)

    active = context.view_layer.objects.active
    mode = active.mode if active is not None else "OBJECT"
    selected = tuple(context.selected_objects)
    mesh = cloth.data
    with ExitStack() as rollback:
        if mode != "OBJECT" and bpy.ops.object.mode_set(mode="OBJECT") != {"FINISHED"}:
            raise PreviewBakeError("Switch to Object Mode before starting Fit.")
        rollback.callback(_restore_selection, context, selected, active, mode)
        if mesh.is_editmode or body.data.is_editmode:
            raise PreviewBakeError("Switch the clothing and body to Object Mode before starting Fit.")
        saved_uvs = _save_uvs(mesh) if settings.preserve_uvs else None
        preparation, strategy, coordinates = _initial_fit(context, cloth, body, settings)
        prepared = preparation.prepared

        with saved_fit.stage_preview(cloth, prepared.originals, rollback, track_uvs=bool(saved_uvs)) as layout:
            rollback.callback(_write_coordinates, mesh, prepared.originals, saved_uvs)
            _write_coordinates(mesh, coordinates, saved_uvs)
            _restore_selection(context, (cloth,), cloth, "OBJECT")
            smoothing = strategy.smoothing
            if smoothing:
                owned, obsolete = smoothing.stage(cloth, settings, rollback)
            rollback.callback(retire)
            settings.property_unset("show_start_position")
            _publish(context, cloth, prepared, layout=layout, strategy=strategy, saved_uvs=saved_uvs)
            if smoothing:
                smoothing.finish(cloth, owned, previous_modifiers + obsolete)
            else:
                for modifier in previous_modifiers:
                    cloth.modifiers.remove(modifier)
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


def _publish(context, cloth, prepared, *, layout: saved_fit.PreviewLayout, strategy, saved_uvs=None):
    global _active
    retire()
    manager = context.window_manager
    manager.efit_preview_scene = context.scene
    manager.efit_preview_clothing = cloth
    mesh = cloth.data
    _active = FitSession(prepared, strategy, saved_uvs, _mesh_identity(mesh), layout)


def retire():
    global _active
    if _active is not None and _active.pending_offset:
        from .preview import _cancel_offset

        _cancel_offset(_active)
    _active = None
    for manager in bpy.data.window_managers:
        for name, _ in _BINDINGS:
            manager.property_unset(name)


def _mesh_identity(mesh):
    # An RNA pointer property would count as a mesh user and prevent Apply.
    return mesh.session_uid if hasattr(mesh, "session_uid") else mesh.as_pointer()


def _bound_clothing(manager, preview: FitSession):
    cloth = manager.efit_preview_clothing
    if cloth is None:
        return None
    mesh = cloth.data
    if mesh is not None and _mesh_identity(mesh) == preview.mesh_identity and len(mesh.vertices) == len(preview.prepared.originals):
        return cloth
    return None


def has_live_preview():
    # Replacing the mesh or changing its vertex count suspends edits, not ownership.
    return _active is not None and any(
        manager.efit_preview_scene is not None and manager.efit_preview_clothing is not None for manager in bpy.data.window_managers
    )


def current(context):
    """Return the clothing and its preview only in the scene that started it."""
    preview = _active
    manager = context.window_manager
    if preview is None or manager is None or manager.efit_preview_scene != context.scene:
        return None
    cloth = _bound_clothing(manager, preview)
    return (cloth, preview) if cloth is not None else None


def for_update(context, scene, *, smoothing_only):
    """An RNA edit belongs to its data owner, not necessarily the active scene."""
    preview = _active
    manager = context.window_manager
    if preview is None or manager is None or manager.efit_preview_scene != scene:
        return None
    live = current(context)
    if live is None:
        # The setting changed, but the original mesh or scene was not available.
        preview.error = "Adjust a slider in the original scene to refresh Preview before Apply."
        preview.pending_offset = False
        if smoothing_only:
            preview._pending_smoothing = True
    return live


def _uses_preview_mesh(cloth) -> bool:
    preview = _active
    if cloth is None or preview is None:
        return False
    for manager in bpy.data.window_managers:
        owner = manager.efit_preview_clothing
        if owner is not None and manager.efit_preview_scene is not None:
            if owner == cloth or (cloth.type == "MESH" and _mesh_identity(cloth.data) == preview.mesh_identity):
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
    settings.property_unset("show_start_position")
    settings.property_unset("start_alignment")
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


def _bake_smoothing(context, cloth, modifiers: tuple[tuple[str, str], ...], preview: FitSession) -> np.ndarray:
    # Blender removes each modifier as it bakes. Keep all bakes off the live mesh until they succeed.
    with geometry.temporary_mesh(context, cloth, "Bake") as staged:
        baked_mesh = staged.data
        with context.temp_override(object=staged, active_object=staged):
            for name, kind in modifiers:
                _apply_smoothing_modifier(staged, name, kind)
        preview.require_layout(baked_mesh)
        return geometry.coordinate_buffer(baked_mesh.vertices)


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
                rollback.callback(_write_coordinates, mesh, geometry.coordinate_buffer(mesh.vertices), None)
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
    status = preview.status(cloth)
    if status.error:
        raise PreviewBakeError(status.error)
    # Re-enabling an effect appends it after any other active smoothing.
    modifiers = sorted(status.modifiers, key=lambda modifier: cloth.modifiers.find(modifier.name))
    require_private_clothing(cloth)
    if cloth.name not in context.view_layer.objects:
        raise PreviewBakeError("The clothing is not in the active View Layer. Switch to its View Layer, then try again.")
    mesh = cloth.data
    _validate_saved_uvs(mesh, preview.saved_uvs)
    preview.require_layout(mesh, restore_uvs=True)
    with ExitStack() as rollback:
        if _enter_object_mode(context, mesh, rollback):
            preview.require_layout(mesh, restore_uvs=True)
        try:
            if isinstance(preview.strategy, PosedFit):
                preview.strategy.validate(context, cloth)
            coordinates = _bake_smoothing(context, cloth, tuple((modifier.name, modifier.type) for modifier in modifiers), preview) if modifiers else None
        except (ValueError, RuntimeError) as exc:
            raise PreviewBakeError(str(exc)) from exc
        _commit_preview_mesh(mesh, coordinates, preview.saved_uvs)
        for modifier in modifiers:
            cloth.modifiers.remove(modifier)
        rollback.pop_all()
    preview.layout.finish_apply(cloth)
    _finish(context)
    bpy.ops.object.select_all(action="DESELECT")
    cloth.select_set(True)
    context.view_layer.objects.active = cloth
    return True


def _enter_object_mode(context, mesh, rollback):
    active = context.active_object
    changed = active is not None and active.mode != "OBJECT"
    if changed:
        mode = active.mode
        result = bpy.ops.object.mode_set(mode="OBJECT")
        if result != {"FINISHED"} or active.mode != "OBJECT":
            raise PreviewBakeError("Switch the active object to Object Mode before finishing the Preview.")
        rollback.callback(bpy.ops.object.mode_set, mode=mode)
    # The clothing can still be in Edit Mode in another window or scene.
    if mesh.is_editmode:
        raise PreviewBakeError("Switch the clothing to Object Mode before finishing the Preview.")
    return changed


def cancel(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    preview.require_layout(cloth.data)
    modifiers = preview.modifiers(cloth)
    with ExitStack() as rollback:
        if _enter_object_mode(context, cloth.data, rollback):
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
