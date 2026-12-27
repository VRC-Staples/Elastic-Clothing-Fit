from contextlib import ExitStack

import bpy
from bpy.props import BoolProperty, IntProperty
from bpy.types import Operator

from . import fit_session, geometry, saved_fit, updater
from .preview import _efit_preview_update
from .preview_smoothing import SmoothingOwnershipError


_MISSING_GROUP = "Choose a clothing vertex group in Groups to Fit."
_RECOVER_FIRST = "Use Remove Fit to restore the clothing from the unfinished Preview first."


def _clothing_ready(cls, cloth):
    if not cloth or cloth.type != "MESH" or fit_session.has_live_preview():
        return False
    if fit_session.needs_recovery(cloth):
        cls.poll_message_set(_RECOVER_FIRST)
        return False
    return True


def _missing_fit_group(p):
    return p.fit_mode == "EXCLUSIVE" and not any(
        entry.group_name and p.clothing_obj.vertex_groups.get(entry.group_name) is not None for entry in p.exclusive_groups
    )


class EFIT_OT_fit(Operator):
    bl_idname = "efit.fit"
    bl_label = "Fit Clothing"
    bl_description = "Start a live preview. Adjust Fit Settings, then Apply to keep the fit or Cancel to restore the starting shape"
    bl_options = {"REGISTER", "UNDO"}

    place_first: BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        if not p.body_obj or p.body_obj.type != "MESH" or p.clothing_obj == p.body_obj:
            return False
        if not _clothing_ready(cls, p.clothing_obj):
            return False
        if _missing_fit_group(p):
            cls.poll_message_set(_MISSING_GROUP)
            return False
        return True

    def execute(self, context):
        p = context.scene.efit_props
        cloth = p.clothing_obj
        body = p.body_obj

        if not cloth or cloth.type != "MESH":
            self.report({"ERROR"}, "Select a valid clothing mesh.")
            return {"CANCELLED"}
        if not body or body.type != "MESH":
            self.report({"ERROR"}, "Select a valid body mesh.")
            return {"CANCELLED"}
        if cloth == body:
            self.report({"ERROR"}, "Clothing and body must be different objects.")
            return {"CANCELLED"}
        if cloth.name not in context.view_layer.objects:
            self.report({"ERROR"}, f"'{cloth.name}' is not in the active View Layer. Check that its collection is not excluded.")
            return {"CANCELLED"}
        if body.name not in context.view_layer.objects:
            self.report({"ERROR"}, f"'{body.name}' is not in the active View Layer. Check that its collection is not excluded.")
            return {"CANCELLED"}

        if fit_session.needs_recovery(cloth):
            self.report({"WARNING"}, _RECOVER_FIRST)
            return {"CANCELLED"}
        has_sk, blocker_mods = fit_session.fit_blockers(cloth)
        if has_sk:
            self.report({"ERROR"}, "Clothing has shape keys. Use Make Working Copy to fit the current shape without deleting them.")
            return {"CANCELLED"}
        if blocker_mods:
            names = ", ".join(mod.name for mod in blocker_mods)
            self.report({"ERROR"}, f"Clothing has unapplied modifiers: {names}. Review them or use Make Working Copy to omit them.")
            return {"CANCELLED"}

        if _missing_fit_group(p):
            self.report({"ERROR"}, _MISSING_GROUP)
            return {"CANCELLED"}

        try:
            preparation = fit_session.start(context, cloth, body, p)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not prepare fit: {exc}")
            return {"CANCELLED"}
        p.show_fit_settings = True
        if self.place_first and preparation.prepared.alignment_y is not None:
            p.show_start_position = True
        for warning in preparation.warnings:
            self.report({"WARNING"}, warning)

        self.report({"INFO"}, "Adjust the fit in Preview. Apply to keep it or Cancel to restore the original.")
        return {"FINISHED"}


class EFIT_OT_preview_apply(Operator):
    """Accept the current preview and finalize the fit."""

    bl_idname = "efit.preview_apply"
    bl_label = "Apply Fit"
    bl_description = "Accept the current fit and finalize it"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return fit_session.current(context) is not None

    def execute(self, context):
        try:
            applied = fit_session.apply(context)
        except (SmoothingOwnershipError, fit_session.PreviewBakeError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        if not applied:
            self.report({"WARNING"}, "No preview to apply.")
            return {"CANCELLED"}
        self.report({"INFO"}, "Fit applied.")
        return {"FINISHED"}


class EFIT_OT_preview_cancel(Operator):
    """Cancel the preview and restore the clothing to its original shape."""

    bl_idname = "efit.preview_cancel"
    bl_label = "Cancel Fit"
    bl_description = "Throw away the current fit and restore the original clothing shape"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return fit_session.current(context) is not None

    def execute(self, context):
        try:
            cancelled = fit_session.cancel(context)
        except (SmoothingOwnershipError, fit_session.PreviewBakeError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        if not cancelled:
            self.report({"WARNING"}, "No preview to cancel.")
            return {"CANCELLED"}
        self.report({"INFO"}, "Fit cancelled. Clothing restored.")
        return {"FINISHED"}


class EFIT_OT_remove(Operator):
    """Recover an unfinished Preview or restore a Saved fit."""

    bl_idname = "efit.remove"
    bl_label = "Remove Fit"
    bl_description = "Restore the clothing from before the unfinished Preview or, if there is none, undo the last applied fit"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return fit_session.can_remove(context.scene.efit_props.clothing_obj)

    def execute(self, context):
        cloth = context.scene.efit_props.clothing_obj
        recovering = fit_session.needs_recovery(cloth)
        try:
            if not fit_session.remove(cloth):
                self.report({"WARNING"}, "No saved fit to remove.")
                return {"CANCELLED"}
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, "Restored the clothing from before the unfinished Preview." if recovering else "Fit removed.")
        return {"FINISHED"}


def _working_copy(context, source):
    # A shared collection would publish the copy to other scenes as well.
    collections = source.users_collection if len(source.users_scene) == 1 else None
    if collections and any(c.library or c.override_library for c in collections):
        collections = None
    with ExitStack() as rollback:
        copy = geometry.stage_mesh(context, source, rollback, name=f"{source.name} Working", collections=collections)
        saved_fit.discard_copy_markers(copy.data)
        fit_session.require_private_clothing(copy)
        keys, modifiers = fit_session.fit_blockers(copy)
        if keys:
            # Blender mixes the keys in mesh space, without baking the rig or blocking modifiers.
            mixed = copy.shape_key_add(name="Working shape", from_mix=True)
            coordinates = geometry.coordinate_buffer(mixed.data)
            copy.shape_key_clear()
            copy.data.vertices.foreach_set("co", coordinates)
            copy.data.update()
        for modifier in modifiers:
            copy.modifiers.remove(modifier)

        # Leave the original's render settings and visibility in other views alone.
        copy.hide_render = True
        for layer in context.scene.view_layers:
            if layer != context.view_layer and copy.name in layer.objects:
                copy.hide_set(True, view_layer=layer)
        active = context.active_object
        rollback.callback(setattr, context.view_layer.objects, "active", active)
        rollback.callback(source.select_set, source.select_get())
        rollback.callback(source.hide_set, False)
        source.hide_set(True)
        if active == source:
            context.view_layer.objects.active = copy
            copy.select_set(True)
        context.scene.efit_props.clothing_obj = copy
        rollback.pop_all()
    return copy


class EFIT_OT_working_copy(Operator):
    bl_idname = "efit.working_copy"
    bl_label = "Make Working Copy"
    bl_description = (
        "Fit a separate mesh with the current shape key mix and no blocking modifiers. "
        "Hide the original in this view layer only. The copy is off for renders"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        cloth = p.clothing_obj
        if not _clothing_ready(cls, cloth) or cloth == p.body_obj:
            return False
        if context.mode != "OBJECT" or cloth.mode != "OBJECT" or cloth.data.is_editmode:
            cls.poll_message_set("Switch to Object Mode to make a working copy.")
            return False
        if not cloth.visible_get(view_layer=context.view_layer):
            cls.poll_message_set("Show the clothing in this view layer first.")
            return False
        return True

    def execute(self, context):
        source = context.scene.efit_props.clothing_obj
        try:
            copy = _working_copy(context, source)
        except (RuntimeError, ValueError) as exc:
            self.report({"WARNING"}, f"Could not make a working copy: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Clothing is now '{copy.name}'. Use the Outliner eye to show '{source.name}' again.")
        return {"FINISHED"}


class EFIT_OT_clear_blockers(Operator):
    """Remove shape keys and unapplied modifiers from the clothing."""

    bl_idname = "efit.clear_blockers"
    bl_label = "Clear Blockers"
    bl_description = "Remove shape keys and extra modifiers from the clothing so it can be fitted"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _clothing_ready(cls, context.scene.efit_props.clothing_obj)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        cloth = context.scene.efit_props.clothing_obj
        has_keys, modifiers = fit_session.fit_blockers(cloth)
        self.layout.label(text=f"Delete from {cloth.name}?", icon="ERROR")
        if has_keys:
            self.layout.label(text=f"All shape keys ({len(cloth.data.shape_keys.key_blocks)})")
        if modifiers:
            self.layout.label(text=f"Blocking modifiers ({len(modifiers)}) without applying them")
        self.layout.label(text="Cancel Fit cannot restore these.")
        self.layout.label(text="Save a separate copy first.")

    def execute(self, context):
        cloth = context.scene.efit_props.clothing_obj
        if not cloth or cloth.type != "MESH":
            self.report({"ERROR"}, "Select a valid clothing mesh first.")
            return {"CANCELLED"}
        if not self.poll(context):
            return {"CANCELLED"}
        if cloth == context.scene.efit_props.body_obj or cloth.name not in context.view_layer.objects:
            self.report({"WARNING"}, "Choose clothing in this view layer that is different from the body.")
            return {"CANCELLED"}
        try:
            fit_session.require_private_clothing(cloth)
        except fit_session.PreviewBakeError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}

        if cloth.mode != "OBJECT":
            if context.active_object == cloth:
                bpy.ops.object.mode_set(mode="OBJECT")
            if cloth.mode != "OBJECT":
                self.report({"WARNING"}, "Switch the clothing to Object Mode before clearing blockers.")
                return {"CANCELLED"}

        removed = []
        has_sk, blocker_mods = fit_session.fit_blockers(cloth)

        if has_sk:
            count = len(cloth.data.shape_keys.key_blocks)
            cloth.shape_key_clear()
            removed.append(f"{count} shape keys")

        for modifier in blocker_mods:
            cloth.modifiers.remove(modifier)
        if blocker_mods:
            removed.append(f"{len(blocker_mods)} modifiers")

        if removed:
            self.report({"INFO"}, f"Removed: {', '.join(removed)}")
        else:
            self.report({"INFO"}, "Nothing to remove.")
        return {"FINISHED"}


class EFIT_OT_reset_defaults(Operator):
    """Reset all Elastic Fit sliders to their default values."""

    bl_idname = "efit.reset_defaults"
    bl_label = "Reset Defaults"
    bl_description = "Reset all settings back to their defaults"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        p = context.scene.efit_props
        for prop_name in (
            "fit_mode",
            "fit_solver",
            "local_wrap",
            "opening_flex",
            "start_alignment",
            "sleeve_reach",
            "sleeve_fullness",
            "touchup_radius",
            "touchup_strength",
            "alignment_y",
            "alignment_z",
            "expand_xy",
            "expand_direction",
            "expand_area",
            "expand_group",
            "show_start_position",
            "minimum_clearance",
            "region_clearance",
            "repair_strain",
            "auto_correct_clipping",
            "correction_group",
            "clearance_group",
            "rigid_group",
            "ring_group",
            "seam_group",
            "use_exclusive_mode",
            "ui_tab",
            "fit_amount",
            "offset",
            "proxy_triangles",
            "preserve_uvs",
            "use_proxy_hull",
            "smooth_factor",
            "smooth_iterations",
            "post_laplacian",
            "laplacian_factor",
            "laplacian_iterations",
            "follow_strength",
            "cleanup",
            "disp_smooth_passes",
            "disp_smooth_threshold",
            "disp_smooth_min",
            "disp_smooth_max",
            "follow_neighbors",
            "use_proximity_falloff",
            "proximity_mode",
            "proximity_start",
            "proximity_end",
            "proximity_curve",
            "use_proximity_group_tuning",
            "show_fit_settings",
            "show_shape_preservation",
            "show_preserve_group",
            "show_proximity_falloff",
            "show_constraint_groups",
            "show_advanced",
            "show_displacement_smoothing",
            "show_offset_fine_tuning",
            "show_misc",
        ):
            p.property_unset(prop_name)
        _efit_preview_update(context)
        self.report({"INFO"}, "All sliders reset to defaults.")
        return {"FINISHED"}


class EFIT_OT_detail_group_add(Operator):
    bl_idname = "efit.detail_group_add"
    bl_label = "Add Keep Shape Group"
    bl_description = "Keep one group in its original shape during Classic full mesh fitting"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        context.scene.efit_props.detail_groups.add()
        return {"FINISHED"}


class EFIT_OT_detail_group_remove(Operator):
    bl_idname = "efit.detail_group_remove"
    bl_label = "Remove Keep Shape Group"
    bl_description = "Stop protecting this detail without deleting the vertex group"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty()

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        rows = context.scene.efit_props.detail_groups
        if 0 <= self.index < len(rows):
            rows.remove(self.index)
        return {"FINISHED"}


class EFIT_OT_offset_group_add(Operator):
    """Add a new vertex group offset entry."""

    bl_idname = "efit.offset_group_add"
    bl_label = "Add Offset Group"
    bl_description = "Add a vertex group to adjust its offset separately"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        item = context.scene.efit_props.offset_groups.add()
        item.influence = 100
        return {"FINISHED"}


class EFIT_OT_offset_group_remove(Operator):
    """Remove the offset group entry at the given list index."""

    bl_idname = "efit.offset_group_remove"
    bl_label = "Remove Offset Group"
    bl_description = "Remove this offset group entry"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty()

    def execute(self, context):
        groups = context.scene.efit_props.offset_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
            _efit_preview_update(context)
        return {"FINISHED"}


class EFIT_OT_proximity_group_add(Operator):
    """Add a new per-group proximity falloff entry."""

    bl_idname = "efit.proximity_group_add"
    bl_label = "Add Proximity Group"
    bl_description = "Add a vertex group with its own proximity falloff"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        context.scene.efit_props.proximity_groups.add()
        return {"FINISHED"}


class EFIT_OT_proximity_group_remove(Operator):
    """Remove the proximity group entry at the given list index."""

    bl_idname = "efit.proximity_group_remove"
    bl_label = "Remove Proximity Group"
    bl_description = "Remove this proximity falloff entry"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty()

    def execute(self, context):
        groups = context.scene.efit_props.proximity_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
            _efit_preview_update(context)
        return {"FINISHED"}


class EFIT_OT_exclusive_group_add(Operator):
    """Add a vertex group to the Exclusive Vertex Group Fit list."""

    bl_idname = "efit.exclusive_group_add"
    bl_label = "Add Exclusive Group"
    bl_description = "Add a vertex group to the exclusive fit list"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        context.scene.efit_props.exclusive_groups.add()
        return {"FINISHED"}


class EFIT_OT_exclusive_group_remove(Operator):
    """Remove a vertex group entry from the Exclusive Vertex Group Fit list."""

    bl_idname = "efit.exclusive_group_remove"
    bl_label = "Remove Exclusive Group"
    bl_description = "Remove this group from the exclusive fit list"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty()

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        groups = context.scene.efit_props.exclusive_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
        return {"FINISHED"}


class EFIT_OT_check_update(Operator):
    """Check GitHub for a newer release of Elastic Clothing Fit."""

    bl_idname = "efit.check_update"
    bl_label = "Check for Updates"
    bl_description = "Check online for a newer version of the addon"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        updater.check_for_update()
        return {"FINISHED"}


class EFIT_OT_download_update(Operator):
    """Download the latest release zip in the background."""

    bl_idname = "efit.download_update"
    bl_label = "Download Update"
    bl_description = "Download the update in the background"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return updater.can_download()

    def execute(self, context):
        updater.download_and_prepare()
        return {"FINISHED"}


def _restart_blocker(p):
    if bpy.data.is_dirty:
        if not bpy.data.filepath:
            return "Use File > Save As to save your work before restarting."
        if not p.update_save_file:
            return "Save your changes or enable Save current file before restarting."
    return ""


class EFIT_OT_install_restart(Operator):
    """Write the install startup script and relaunch Blender."""

    bl_idname = "efit.install_restart"
    bl_label = "Restart and Install"
    bl_description = "Install the update and restart Blender only after saving any changes"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if fit_session.has_live_preview() or not updater.can_install():
            return False
        if reason := _restart_blocker(context.scene.efit_props):
            cls.poll_message_set(reason)
            return False
        return True

    def execute(self, context):
        p = context.scene.efit_props
        if reason := _restart_blocker(p):
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            try:
                saved = bpy.ops.wm.save_mainfile()
            except RuntimeError as exc:
                self.report({"WARNING"}, f"Blender did not save the file. Restart canceled. {exc}")
                return {"CANCELLED"}
            if saved != {"FINISHED"} or bpy.data.is_dirty:
                self.report({"WARNING"}, "There are still unsaved changes. Save the file and try again.")
                return {"CANCELLED"}
        reopen = bpy.data.filepath if (bpy.data.filepath and p.update_reopen_file) else ""
        if not updater.install_and_restart(reopen_filepath=reopen):
            self.report({"WARNING"}, updater.get_state()["error"] or "Update restart canceled.")
            return {"CANCELLED"}
        return {"FINISHED"}
