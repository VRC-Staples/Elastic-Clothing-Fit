from contextlib import ExitStack
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING

import bmesh
import bpy
import numpy as np
from bpy.props import PointerProperty

from . import fit_groups, geometry, inspection, saved_fit
from .clearance import RepairRejected
from .deformation import PreparedFit
from .fit_strategy import Classic, PosedFit, strategy_for
from .local_wrap import LocalWrap
from .preview_smoothing import SmoothingOwnershipError, is_previous_smoothing, recovery_modifiers, startup_cleanup
from .state import _restore_uvs, _save_uvs

if TYPE_CHECKING:
    from .opening_wrap import ProtectedWrap
    from .pipeline import FitPreparation
    from .touchup import _Touchup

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
    shared: bool = False
    modifiers: tuple = ()


def _evaluate(context, cloth, prepared, strategy, settings, *, initial_fit=False, profile=False):
    if isinstance(strategy, LocalWrap):
        # Initial and live edits both start at the unwrapped fitting pose.
        return strategy.refine(context, cloth, prepared.positions, settings)
    start = perf_counter() if profile else 0.0
    prepared.refresh_offset(context, settings.offset)
    weights = fit_groups.prepare_groups(prepared, cloth, settings, initial_fit=initial_fit)
    proximity = perf_counter() - start if profile else 0.0
    coordinates = strategy.evaluate(context, cloth, prepared, settings, proximity_weights=weights, initial_fit=initial_fit, profile=profile)
    if profile:
        prepared.last_timings["prox"] = proximity
    return coordinates


def wrap_from(context, cloth, previous, positions, settings, *, profile=False):
    """Evaluate a detached starting position, restoring the active selection."""
    from .pipeline import prepare_fit

    body = settings.body_obj
    with ExitStack() as cleanup:
        cleanup.callback(_restore_selection, context, tuple(context.selected_objects), context.view_layer.objects.active, "OBJECT")
        prep = prepare_fit(context, cloth, body, settings, placement=(previous, positions))
        strategy = strategy_for(context, cloth, body, prep, settings)
        result = _evaluate(context, cloth, prep.prepared, strategy, settings, initial_fit=True, profile=profile)
    return prep, strategy, result


@dataclass
class FitSession:
    prepared: PreparedFit
    strategy: Classic | PosedFit
    saved_uvs: dict | None
    mesh_identity: int
    layout: saved_fit.PreviewLayout
    preparation: "FitPreparation | None" = None
    error: str = ""
    showing_start: bool = False
    _updating: bool = False
    _pending_smoothing: bool = False
    pending_offset: bool = False
    _rejected: set = field(default_factory=set)
    touchup: "_Touchup | None" = None
    correction_epoch: int = 0
    correcting: bool = False
    recovery_error: str = ""
    correction_notice: str = ""
    placement_history: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)
    moved_start: np.ndarray | None = None
    protected_wrap: "ProtectedWrap | None" = None

    @property
    def can_place(self):
        return self.showing_start and self.can_touch_up and self.touchup is None and not (self.pending_offset or self.error or self._rejected)

    def place(self, context, cloth, positions, *, rows=None, verify=None):
        """Publish one starting edit only after pose and optional trial readback."""
        if self.protected_wrap and rows is not None:
            raise ValueError("Undo the protected move before editing the start.")
        local = self.prepared.pose.unpose(positions) if self.prepared.pose is not None else positions
        before = geometry.coordinate_buffer(cloth.data.vertices)
        with ExitStack() as rollback:
            rollback.callback(_write_coordinates, cloth.data, before, None)
            _write_coordinates(cloth.data, local, None)
            self.strategy.validate(context, cloth, start=geometry.world_coordinates(cloth, positions))
            if verify is not None:
                verify()
            if rows is not None:
                start = self.prepared.positions if self.moved_start is None else self.moved_start
                self.placement_history.append((rows, start[rows]))
            rollback.pop_all()
        self.moved_start = positions
        # Undo/Reset has now restored the preceding start successfully.
        self.protected_wrap = None

    def _rewrap(self, context, cloth, settings, profile):
        # Rebuild once on leaving placement, not for each brush stroke.
        self.strategy.validate(context, cloth, start=geometry.world_coordinates(cloth, self.moved_start))
        prep, strategy, result = wrap_from(context, cloth, self.prepared, self.moved_start, settings, profile=profile)
        self.preparation, self.strategy, self.prepared = prep, strategy, prep.prepared
        self.moved_start = None
        return result

    @property
    def can_touch_up(self):
        from .details import RigidDetails

        return (isinstance(self.strategy, RigidDetails) and not (self.strategy.bindings or self.strategy.rings or self.prepared.preserved_indices)
                and (not self.protected_wrap or self.showing_start))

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
        if self.recovery_error:
            return PreviewStatus(self.recovery_error)
        if cloth.data.shape_keys:
            return PreviewStatus(_SHAPE_KEY_CONFLICT)
        if reason := clothing_edit_error(cloth, preview=True):
            return PreviewStatus(reason, shared=True)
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
        if self.correcting or self.recovery_error:
            raise PreviewBakeError(self.recovery_error or "Wait for the correction to finish.")
        if self.touchup is not None:
            raise PreviewBakeError("Reset touch-ups before changing the whole fit.")
        self.correction_notice = ""
        inspection.hide()
        self._updating = True
        try:
            smoothing = self.strategy.smoothing
            if smoothing_only and smoothing:
                self._pending_smoothing = True
            if cloth.name not in context.scene.objects:
                raise PreviewBakeError("Return the clothing to the Preview scene, then adjust a slider.")
            require_private_clothing(cloth, preview=True)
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
                coordinates = self.prepared.positions if self.moved_start is None else self.moved_start
                if self.prepared.pose is not None:
                    coordinates = self.prepared.pose.unpose(coordinates)
            elif self.protected_wrap:
                self.protected_wrap.require(context, cloth, starting=self.showing_start)
                coordinates = self.protected_wrap.local
            elif self.moved_start is not None:
                coordinates = self._rewrap(context, cloth, settings, profile)
            else:
                coordinates = _evaluate(context, cloth, self.prepared, self.strategy, settings, profile=profile)
            if self._pending_smoothing and smoothing:
                smoothing.sync(cloth, settings)
                self._pending_smoothing = False
            start = perf_counter() if profile else 0.0
            if self.protected_wrap and not show_start:
                with ExitStack() as rollback:
                    rollback.callback(_write_coordinates, cloth.data, geometry.coordinate_buffer(cloth.data.vertices), None)
                    _write_coordinates(cloth.data, coordinates, None)
                    self.protected_wrap.require(context, cloth, starting=False)
                    rollback.pop_all()
            else:
                _write_coordinates(cloth.data, coordinates, None)
            leaving_start = self.showing_start and not show_start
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
        if leaving_start:
            # Check what Blender actually wrapped, not the proposed starting rim.
            from . import opening_check
            opening_check.refresh(context)

    def require_layout(self, mesh, *, restore_uvs=False, live=False):
        if mesh.shape_keys:
            raise PreviewBakeError(_SHAPE_KEY_CONFLICT)
        try:
            self.layout.require(mesh, restore_uvs=restore_uvs, live=live)
        except ValueError as exc:
            raise PreviewBakeError(str(exc)) from exc


_active: FitSession | None = None


def clothing_edit_error(cloth, *, preview=False):
    """A single object can belong to several scenes without adding a mesh user."""
    mesh = cloth.data
    if len(bpy.data.scenes) > 1 and len(cloth.users_scene) > 1:
        reason = f"Other scenes also use '{cloth.name}'."
        remedy = "Choose a separate copy that belongs only to this scene."
    elif mesh.library or mesh.override_library or cloth.library or cloth.override_library or saved_fit.data_users(cloth) > 1:
        reason = f"'{cloth.name}' uses linked or shared data."
        remedy = "Make the clothing and its mesh local and single-user."
    else:
        return ""
    return f"{reason} Cancel Preview first. {remedy}" if preview else f"{reason} {remedy}"


def require_private_clothing(cloth, *, preview=False):
    # Sharing can change after Fit starts. Cancel must remain available.
    if reason := clothing_edit_error(cloth, preview=preview):
        raise PreviewBakeError(reason)


def register():
    for name, kind in _BINDINGS:
        setattr(bpy.types.WindowManager, name, PointerProperty(type=kind, options={"HIDDEN", "SKIP_SAVE"}))
    bpy.app.handlers.depsgraph_update_post.append(inspection.invalidate_geometry)


def unregister():
    retire()
    bpy.app.handlers.depsgraph_update_post.remove(inspection.invalidate_geometry)
    for name, _ in _BINDINGS:
        delattr(bpy.types.WindowManager, name)


def fit_blockers(cloth):
    """Use the current modifier names and types for warnings, Fit and Clear Blockers."""
    keys = cloth.data.shape_keys
    modifiers = [mod for mod in cloth.modifiers if mod.type != "ARMATURE" and not is_previous_smoothing(mod)]
    return keys is not None and len(keys.key_blocks) > 0, modifiers


def _initial_fit(context, cloth, body, settings):
    from .pipeline import prepare_fit

    if settings.fit_solver == 'CONSTRAINED' and settings.local_wrap:
        from .local_wrap import prepare
        preparation, strategy = prepare(context, cloth, body, settings)
        return preparation, strategy, _evaluate(context, cloth, preparation.prepared, strategy, settings, initial_fit=True)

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
    if needs_recovery(cloth):
        raise PreviewBakeError("Recover the unfinished Preview before starting another fit.")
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

        with saved_fit.stage_preview(cloth, prepared.originals, track_uvs=bool(saved_uvs)) as layout:
            rollback.callback(_write_coordinates, mesh, prepared.originals, saved_uvs)
            _write_coordinates(mesh, coordinates, saved_uvs)
            _restore_selection(context, (cloth,), cloth, "OBJECT")
            smoothing = strategy.smoothing
            if smoothing:
                owned, obsolete = smoothing.stage(cloth, settings, rollback)
            rollback.callback(retire)
            settings.property_unset("show_start_position")
            _publish(context, cloth, prepared, layout=layout, strategy=strategy, saved_uvs=saved_uvs, preparation=preparation)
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


def _publish(context, cloth, prepared, *, layout: saved_fit.PreviewLayout, strategy, saved_uvs=None, preparation=None):
    global _active
    retire()
    manager = context.window_manager
    manager.efit_preview_scene = context.scene
    manager.efit_preview_clothing = cloth
    mesh = cloth.data
    _active = FitSession(prepared, strategy, saved_uvs, _mesh_identity(mesh), layout, preparation)


def retire():
    global _active
    inspection.hide()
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


def require_touchup(context, *, inspect_only=False):
    live = current(context)
    if live is None:
        raise ValueError("Start Preview first.")
    cloth, preview = live
    placing = not inspect_only and preview.can_place
    if placing:
        require_private_clothing(cloth, preview=True)
        if cloth.data.shape_keys:
            raise ValueError(_SHAPE_KEY_CONFLICT)
    elif error := preview.status(cloth).error:
        raise ValueError(error)
    if context.mode != 'OBJECT' or cloth.name not in context.view_layer.objects:
        raise ValueError("Return to Object Mode in the clothing's view layer.")
    preview.require_layout(cloth.data)
    if placing:
        start = preview.prepared.positions if preview.moved_start is None else preview.moved_start
        preview.strategy.validate(context, cloth, start=geometry.world_coordinates(cloth, start))
    elif isinstance(preview.strategy, PosedFit):
        from .constraints import Constraints

        # Inspect Fit validates Constrained correspondence itself, then
        # displays clearance failures that must still block Apply.
        if not (inspect_only and isinstance(preview.strategy, Constraints)):
            preview.strategy.validate(context, cloth)
    if not inspect_only and not preview.can_touch_up:
        raise ValueError("Use a full Classic fit with Manual placement and no protected groups.")
    return live


def require_verified_edits(context, cloth, preview):
    state = preview.touchup
    if state is not None and state.corrections:
        from .candidate_apply import require_current
        require_current(context, cloth, state)


def commit_touchup(context, cloth, preview, world, *, restore=None, motion=None):
    """Check Blender's actual posed result; never reproject unaffected rows."""
    before = geometry.coordinate_buffer(cloth.data.vertices).reshape(-1, 3)
    strategy = preview.strategy
    if restore is None:
        with geometry.correction_trials(context, cloth, geometry.triangles(cloth.data), preview.prepared.pose) as evaluate:
            local, actual, _ = evaluate(before, motion)
            if not np.allclose(actual, world, atol=1e-6, rtol=0):
                raise ValueError("The rig could not reproduce this change. Check the fitting pose.")
    else:
        local = restore
    with ExitStack() as rollback:
        rollback.callback(_write_coordinates, cloth.data, before, None)
        _write_coordinates(cloth.data, local, None)
        actual = geometry.world_geometry(cloth.evaluated_get(context.evaluated_depsgraph_get()))[0]
        if not np.allclose(actual, world, atol=1e-6, rtol=0):
            raise ValueError("The rig moved during the edit. Return to the fitting pose.")
        state = preview.touchup
        if state is not None and state.corrections:
            from .candidate_apply import read_stamp
            if not np.array_equal(actual, world) and restore is not None:
                raise ValueError("Undo did not reproduce the previous pose. Cancel Preview.")
            state.stamp = read_stamp(context, cloth, local, actual)
        rollback.pop_all()
    if isinstance(strategy, PosedFit):
        strategy.expected = actual
    if hasattr(strategy, 'correction_status'):
        strategy.correction_scores = strategy.correction_status = None
    inspection.hide()
    return before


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


def needs_recovery(cloth):
    return saved_fit.preview_record(cloth) is not None and not _uses_preview_mesh(cloth)


def can_remove(cloth):
    return not _uses_preview_mesh(cloth) and saved_fit.can_restore(cloth)


def _write_originals(cloth, flat):
    cloth.data.vertices.foreach_set("co", flat)
    cloth.data.update()


def _finish(context):
    retire()
    settings = context.scene.efit_props
    settings.property_unset("show_start_position")
    settings.property_unset("start_alignment")
    settings.property_unset("sleeve_reach")
    settings.property_unset("expand_xy")
    settings.property_unset("expand_direction")
    settings.property_unset("expand_area")
    settings.property_unset("expand_group")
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


def _remove_smoothing_modifier(cloth, modifier):
    name = modifier.name
    cloth.modifiers.remove(modifier)
    if name in cloth.modifiers:
        raise RuntimeError(f"Could not remove Preview smoothing '{name}'.")


def _commit_preview_mesh(context, cloth, coordinates: np.ndarray | None, preview: FitSession, modifiers) -> None:
    mesh, saved_uvs = cloth.data, preview.saved_uvs
    _validate_saved_uvs(mesh, saved_uvs)
    try:
        with ExitStack() as cleanup, ExitStack() as rollback:
            if modifiers:
                preview.strategy.smoothing.stage_apply(context, cloth, modifiers, cleanup, rollback)
            if saved_uvs:
                before_uvs = _save_uvs(mesh)
                rollback.callback(_restore_uvs, mesh, before_uvs)
            if coordinates is not None:
                rollback.callback(_write_coordinates, mesh, geometry.coordinate_buffer(mesh.vertices), None)
                _write_coordinates(mesh, coordinates, saved_uvs)
            elif saved_uvs:
                _restore_uvs(mesh, saved_uvs)
            preview.layout.finish_apply(cloth, preview.prepared.originals, rollback=rollback)
            for modifier in modifiers:
                _remove_smoothing_modifier(cloth, modifier)
            rollback.pop_all()
    except (RuntimeError, ValueError, TypeError) as exc:
        raise PreviewBakeError(f"Could not commit Apply: {exc}") from exc


def apply(context):
    live = current(context)
    if live is None:
        return False
    cloth, preview = live
    status = preview.status(cloth)
    if status.error:
        raise PreviewBakeError(status.error)
    if preview.correcting:
        raise PreviewBakeError("Wait for the correction to finish.")
    # Re-enabling an effect appends it after any other active smoothing.
    modifiers = sorted(status.modifiers, key=lambda modifier: cloth.modifiers.find(modifier.name))
    if cloth.name not in context.view_layer.objects:
        raise PreviewBakeError("The clothing is not in the active View Layer. Switch to its View Layer, then try again.")
    mesh = cloth.data
    _validate_saved_uvs(mesh, preview.saved_uvs)
    preview.require_layout(mesh, restore_uvs=True)
    with ExitStack() as rollback:
        if _enter_object_mode(context, mesh, rollback):
            preview.require_layout(mesh, restore_uvs=True)
        try:
            require_verified_edits(context, cloth, preview)
            if preview.protected_wrap:
                preview.protected_wrap.require(context, cloth, starting=False)
            if isinstance(preview.strategy, PosedFit):
                preview.strategy.validate(context, cloth)
            coordinates = _bake_smoothing(context, cloth, tuple((modifier.name, modifier.type) for modifier in modifiers), preview) if modifiers else None
        except (ValueError, RuntimeError) as exc:
            raise PreviewBakeError(str(exc)) from exc
        _commit_preview_mesh(context, cloth, coordinates, preview, modifiers)
        rollback.pop_all()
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
    if preview.correcting:
        raise PreviewBakeError("Wait for the correction to finish.")
    preview.require_layout(cloth.data)
    if saved_fit.preview_record(cloth) is None:
        raise PreviewBakeError("The Preview recovery point changed. Undo back to before Fit.")
    modifiers = preview.modifiers(cloth)
    with ExitStack() as rollback:
        if _enter_object_mode(context, cloth.data, rollback):
            preview.require_layout(cloth.data)
        _write_originals(cloth, preview.prepared.originals.ravel())
        for modifier in modifiers:
            cloth.modifiers.remove(modifier)
        saved_fit.discard_preview(cloth)
        rollback.pop_all()
    _finish(context)
    return True


def remove(cloth):
    """Recover an interrupted Preview first; only a separate Remove consumes the Saved fit."""
    if _uses_preview_mesh(cloth):
        return False
    record = saved_fit.preview_record(cloth)
    if record is not None:
        if reason := clothing_edit_error(cloth):
            raise ValueError(reason)
        modifiers = recovery_modifiers(cloth, record)
    flat = saved_fit.restore_coordinates(cloth)
    if flat is None:
        return False
    _write_originals(cloth, flat)
    if record is None:
        saved_fit.discard(cloth)
    else:
        for modifier in modifiers:
            cloth.modifiers.remove(modifier)
        saved_fit.discard_preview(cloth)
    return True
