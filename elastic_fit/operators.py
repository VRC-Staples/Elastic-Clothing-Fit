import bpy
from bpy.props import IntProperty
from bpy.types import Operator

from . import fit_session, updater
from .preview import _efit_preview_update
from .preview_smoothing import SmoothingOwnershipError


_MISSING_GROUP = "Choose a clothing vertex group in Groups to Fit."


def _missing_fit_group(p):
    return p.fit_mode == "EXCLUSIVE" and not any(
        entry.group_name and p.clothing_obj.vertex_groups.get(entry.group_name) is not None for entry in p.exclusive_groups
    )


class EFIT_OT_fit(Operator):
    bl_idname = "efit.fit"
    bl_label = "Fit Clothing"
    bl_description = "Start a live preview. Adjust Fit Settings, then Apply to keep the fit or Cancel to restore the starting shape"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        if not p.clothing_obj or p.clothing_obj.type != "MESH" or not p.body_obj or p.body_obj.type != "MESH":
            return False
        if p.clothing_obj == p.body_obj or fit_session.has_live_preview():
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

        has_sk, blocker_mods = fit_session.fit_blockers(cloth)
        if has_sk:
            self.report({"ERROR"}, "Clothing has shape keys. Save a copy before removing them.")
            return {"CANCELLED"}
        if blocker_mods:
            names = ", ".join(mod.name for mod in blocker_mods)
            self.report({"ERROR"}, f"Clothing has unapplied modifiers: {names}. Save a copy and review them first.")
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
        for warning in preparation.warnings:
            self.report({"WARNING"}, warning)

        self.report(
            {"INFO"}, f"Preview ready. Adjust sliders, then Apply or Cancel. ({preparation.actual_tris:,} tris, {preparation.subdiv_levels} subdivision levels)"
        )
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
    """Restore the Saved fit without changing modifiers."""

    bl_idname = "efit.remove"
    bl_label = "Remove Fit"
    bl_description = "Restore the original clothing coordinates and remove the Saved fit without changing modifiers"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return fit_session.can_remove(context.scene.efit_props.clothing_obj)

    def execute(self, context):
        cloth = context.scene.efit_props.clothing_obj
        try:
            if not fit_session.remove(cloth):
                self.report({"WARNING"}, "No saved fit to remove.")
                return {"CANCELLED"}
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, "Fit removed.")
        return {"FINISHED"}


class EFIT_OT_clear_blockers(Operator):
    """Remove shape keys and unapplied modifiers from the clothing."""

    bl_idname = "efit.clear_blockers"
    bl_label = "Clear Blockers"
    bl_description = "Remove shape keys and extra modifiers from the clothing so it can be fitted"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        return not fit_session.has_live_preview() and p.clothing_obj is not None and p.clothing_obj.type == "MESH"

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
            "start_alignment",
            "alignment_y",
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


class EFIT_OT_install_restart(Operator):
    """Write the install startup script and relaunch Blender."""

    bl_idname = "efit.install_restart"
    bl_label = "Restart and Install"
    bl_description = "Save your work (if selected), install the update, and restart Blender"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview() and updater.can_install()

    def execute(self, context):
        p = context.scene.efit_props
        if p.update_save_file and bpy.data.filepath and bpy.data.is_dirty:
            try:
                saved = bpy.ops.wm.save_mainfile()
            except RuntimeError as exc:
                self.report({"WARNING"}, f"Blender did not save the file. Restart canceled. {exc}")
                return {"CANCELLED"}
            if saved != {"FINISHED"}:
                self.report({"WARNING"}, "Blender did not save the file. Restart canceled.")
                return {"CANCELLED"}
        reopen = bpy.data.filepath if (bpy.data.filepath and p.update_reopen_file) else ""
        updater.install_and_restart(reopen_filepath=reopen)
        return {"FINISHED"}
