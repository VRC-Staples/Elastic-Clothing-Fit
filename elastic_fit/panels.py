import pathlib
from textwrap import wrap

import bpy
from bpy.types import Panel

from . import _meta, fit_session, updater
from . import avatar_atlas, avatar_bones, avatar_face, avatar_fbx, avatar_import, avatar_materials, avatar_mesh, avatar_pose, avatar_repair
from .operators import _missing_fit_group
from .preview_smoothing import is_previous_smoothing
from .state import PANEL_CATEGORY
from .properties import _resolve_vg_name

_nightly_path = pathlib.Path(__file__).parent / "_nightly.txt"

_BLENDER_VERSION_STR: str = "v" + ".".join(str(x) for x in bpy.app.version)

_nightly_content: "str | None" = None

_cached_developer_mode: bool = False


def _refresh_nightly_content() -> None:
    """Cache the installed nightly marker, or None if it cannot be read.

    The read and assignment are not synchronized. The last refresh to assign
    its result wins, even if it read the file before another refresh.
    """
    global _nightly_content
    try:
        _nightly_content = _nightly_path.read_text().strip() if _nightly_path.is_file() else None
    except OSError:
        _nightly_content = None


_refresh_nightly_content()


def _message(layout, context, text, icon="INFO"):
    # Keep the recovery step visible even when the sidebar is narrow.
    width = context.region.width / context.preferences.system.ui_scale if context.region else 300
    for i, line in enumerate(wrap(text, width=max(14, int((width - 58) / 7.5)), break_on_hyphens=False)):
        layout.label(text=line, icon=icon if i == 0 else "NONE")


def _draw_mesh_pickers(layout, p):
    box = layout.box()
    box.prop(p, "body_obj", icon="OUTLINER_OB_MESH")
    box.prop(p, "clothing_obj", icon="MATCLOTH")
    if not p.body_obj and not p.clothing_obj:
        box.label(text="Pick the body, then the clothing.", icon="INFO")
    elif not p.body_obj:
        box.label(text="Pick the body to fit onto.", icon="INFO")
    elif not p.clothing_obj:
        box.label(text="Pick the clothing to reshape.", icon="INFO")
    elif p.body_obj.type != "MESH" or p.clothing_obj.type != "MESH":
        box.label(text="Choose two mesh objects.", icon="ERROR")
    elif p.body_obj == p.clothing_obj:
        row = box.row()
        row.alert = True
        row.label(text="Choose two different meshes.", icon="ERROR")
    else:
        return True
    return False


def _draw_fit_blockers(layout, context, p):
    cloth = p.clothing_obj
    if fit_session.has_live_preview():
        owner = context.window_manager.efit_preview_scene
        _message(layout, context, f"Finish Preview in scene {owner.name} first." if owner else "Finish Preview in the other scene first.")
        return True
    for obj in (cloth, p.body_obj):
        if obj.name not in context.view_layer.objects:
            _message(layout, context, f"Include {obj.name} in this view layer first.", "ERROR")
            return True
    if not fit_session.private_clothing(cloth):
        _message(layout, context, "Make the clothing and its mesh local and single-user before fitting.", "ERROR")
        return True
    keys, modifiers = fit_session.fit_blockers(cloth)
    if keys or modifiers:
        box = layout.box()
        box.label(text="Fit needs a clean mesh.", icon="ERROR")
        if keys:
            box.label(text=f"Shape keys: {len(cloth.data.shape_keys.key_blocks)}", icon="SHAPEKEY_DATA")
        if modifiers:
            _message(box, context, f"Modifiers: {', '.join(mod.name for mod in modifiers)}", "MODIFIER")
        box.label(text="Save a copy first.", icon="INFO")
        box.label(text="Clearing deletes these items.")
        box.operator("efit.clear_blockers", text="Clear Blockers...", icon="TRASH")
        return True
    if not p.cleanup and any(is_previous_smoothing(mod) for mod in cloth.modifiers):
        _message(layout, context, "Resolve the old smoothing modifier or enable Replace Previous under Advanced Settings.", "ERROR")
        return True
    if p.fit_solver == "CONSTRAINED":
        for name in (p.seam_group, p.rigid_group, p.clearance_group):
            if name and cloth.vertex_groups.get(name) is None:
                _message(layout, context, f"Group {name} is missing. Change or clear it under Seams, Rigid Parts and Gaps.", "ERROR")
                return True
    elif p.fit_mode == "FULL":
        if any(cloth.vertex_groups.get(row.group_name) is None for row in p.detail_groups):
            _message(layout, context, "In Shape Preservation, choose a group for each rigid detail or remove the row.", "ERROR")
            return True
    return False


def _draw_preview_actions(layout, context, cloth, status):
    box = layout.box()
    box.label(text=f"Preview: {cloth.name}", icon="HIDE_OFF")
    error = status.error
    if not error and not fit_session.private_clothing(cloth):
        error = "The clothing now shares its mesh. Cancel before making it single-user."
    if not error and cloth.name not in context.view_layer.objects:
        error = "Switch to the clothing's view layer to apply."
    if error:
        warning = box.column(align=True)
        warning.alert = True
        if status.smoothing_conflict:
            warning.label(text="Preview smoothing changed.", icon="ERROR")
        else:
            warning.label(text="Apply unavailable.", icon="ERROR")
            if status.error and not cloth.data.shape_keys:
                box.label(text="Showing the last valid fit.")
        _message(box, context, error)
    else:
        box.label(text="Apply keeps the fit.")
        box.label(text="Cancel restores the starting fit.")
    row = box.row(align=True)
    row.scale_y = 1.4
    apply = row.row(align=True)
    apply.enabled = not error
    apply.operator("efit.preview_apply", icon="CHECKMARK", text="Apply")
    cancel = row.row(align=True)
    cancel.enabled = not status.smoothing_conflict and not cloth.data.shape_keys
    cancel.operator("efit.preview_cancel", icon="CANCEL", text="Cancel")


def _collapsible(layout, p, prop_name):
    row = layout.row()
    row.prop(
        p,
        prop_name,
        icon="TRIA_DOWN" if getattr(p, prop_name) else "TRIA_RIGHT",
        emboss=False,
    )
    return getattr(p, prop_name)


def _section(layout, p, prop_name, draw_fn, *args):
    box = layout.box()
    expanded = _collapsible(box, p, prop_name)
    if expanded:
        draw_fn(box, *args)


def _draw_fit_settings(layout, p, in_preview):
    col = layout.column(align=True)
    col.prop(p, "fit_amount", slider=True)
    col.prop(p, "offset")
    if not in_preview:
        layout.separator()
        layout.prop(p, "proxy_triangles")
        layout.prop(p, "preserve_uvs")
        layout.prop(p, "use_proxy_hull")


def _draw_proximity_falloff(layout, p, in_preview):
    layout.prop(p, "use_proximity_falloff")
    if not p.use_proximity_falloff:
        return

    if not in_preview or p.proximity_groups:
        layout.prop(p, "use_proximity_group_tuning")
    if not in_preview and p.use_proximity_group_tuning and not p.proximity_groups:
        layout.label(text="No groups. Global settings apply.", icon="INFO")
    if p.use_proximity_group_tuning and p.proximity_groups:
        for i, pg in enumerate(p.proximity_groups):
            box = layout.box()
            _group_picker(box, pg, "efit.proximity_group_remove", i, in_preview)
            _falloff_fields(box, pg)
    else:
        _falloff_fields(layout, p)
    if p.use_proximity_group_tuning and not in_preview:
        layout.operator("efit.proximity_group_add", text="Add Group", icon="ADD")


def _falloff_fields(layout, settings):
    col = layout.column(align=True)
    col.prop(settings, "proximity_mode")
    col.prop(settings, "proximity_start")
    col.prop(settings, "proximity_end")
    col.prop(settings, "proximity_curve")


def _group_picker(layout, entry, remove, index, in_preview):
    if in_preview:
        layout.label(text=entry.group_name or "No group selected", icon="GROUP_VERTEX")
    else:
        row = layout.row(align=True)
        row.prop(entry, "group_name", text="")
        row.operator(remove, text="", icon="REMOVE").index = index


def _draw_shape_preservation(layout, p, in_preview):
    col = layout.column(align=True)
    col.prop(p, "smooth_factor")
    col.prop(p, "smooth_iterations")
    if p.fit_solver == "CLASSIC" and p.fit_mode == "FULL":
        if p.detail_groups:
            layout.label(text="One group per bow or accessory.")
        for i, detail in enumerate(p.detail_groups):
            box = layout.box()
            _group_picker(box, detail, "efit.detail_group_remove", i, in_preview)
            box.prop(detail, "detail_gap")
        if not in_preview:
            layout.operator("efit.detail_group_add", icon="ADD")
    elif p.detail_groups:
        layout.label(text="Rigid details off in this mode", icon="INFO")
    layout.separator()
    _draw_proximity_falloff(layout, p, in_preview)


def _draw_preserve_group(layout, p, in_preview):
    if p.clothing_obj and p.clothing_obj.type == "MESH":
        row = layout.row()
        row.enabled = not in_preview
        row.prop(p, "preserve_group", text="Group")
        if _resolve_vg_name(p.preserve_group):
            col = layout.column(align=True)
            col.prop(p, "follow_strength", slider=True)
            col.prop(p, "follow_neighbors")
    else:
        layout.label(text="Select clothing first", icon="INFO")


def _draw_displacement_smoothing(layout, p):
    col = layout.column(align=True)
    col.prop(p, "disp_smooth_passes")
    col.prop(p, "disp_smooth_threshold")
    col.prop(p, "disp_smooth_min")
    col.prop(p, "disp_smooth_max")
    layout.prop(p, "post_laplacian")
    if p.post_laplacian:
        col = layout.column(align=True)
        col.prop(p, "laplacian_factor")
        col.prop(p, "laplacian_iterations")


def _draw_influences(layout, p, in_preview):
    exclusive = p.fit_mode == "EXCLUSIVE"
    entries = p.exclusive_groups if exclusive else p.offset_groups
    kind = "exclusive" if exclusive else "offset"
    if entries:
        layout.label(text="100% uses the current Offset.")
        if not p.offset:
            layout.label(text="Raise Offset to use Influence.", icon="INFO")
    for i, entry in enumerate(entries):
        col = layout.column(align=True)
        _group_picker(col, entry, f"efit.{kind}_group_remove", i, in_preview)
        col.prop(entry, "influence")
    if not in_preview:
        layout.operator(f"efit.{kind}_group_add", text="Add Group", icon="ADD")


def _draw_misc(layout, p):
    layout.prop(p, "cleanup")
    layout.operator("efit.reset_defaults", icon="LOOP_BACK")


def _draw_armature_display(layout, p):
    layout.label(text="Select the armature to show.", icon="ARMATURE_DATA")
    col = layout.column(align=True)
    col.prop(p, "armature_display_type")
    col.prop(p, "armature_show_in_front")
    layout.separator()
    layout.operator("efit.armature_display", icon="ARMATURE_DATA")


def _draw_merge_armatures(layout, p):
    layout.label(text="Keep Base. Check both rigs.", icon="INFO")
    col = layout.column(align=True)
    col.prop(p, "merge_source_armature", icon="ARMATURE_DATA")
    col.prop(p, "merge_target_armature", icon="ARMATURE_DATA")
    layout.separator()
    col = layout.column(align=True)
    col.prop(p, "merge_bones")
    col.prop(p, "merge_align_first")
    layout.separator()
    if p.merge_source_armature and p.merge_source_armature == p.merge_target_armature:
        layout.label(text="Choose two different rigs.", icon="ERROR")
    layout.operator("efit.merge_armatures", text="Merge Armatures" if p.merge_bones else "Reparent Meshes", icon="CONSTRAINT_BONE")


def _draw_mesh_split(layout, p, active):
    if not active or active.type != "MESH":
        layout.label(text="Select a mesh to split.", icon="INFO")
    layout.prop(p, "mesh_split_mode")
    if p.mesh_split_mode == "BY_VERTEX_GROUP" and active and active.type == "MESH":
        layout.prop_search(p, "mesh_split_group", active, "vertex_groups", text="Group")
    layout.separator()
    layout.operator("efit.mesh_split", icon="MESH_DATA")


def _draw_mesh_join(layout, p):
    layout.label(text="Select two or more meshes.", icon="INFO")
    layout.label(text="The active mesh stays.")
    layout.prop(p, "mesh_join_merge")
    if p.mesh_join_merge:
        layout.prop(p, "mesh_join_threshold")
    layout.separator()
    layout.operator("efit.mesh_join", icon="OBJECT_DATA")


def _draw_material_tools(layout):
    avatar_materials.draw(layout)
    avatar_atlas.draw(layout)


def _tools_tab(layout, p, active):
    files = layout.box()
    files.label(text="Import and export", icon="FILE_FOLDER")
    avatar_fbx.draw(files)
    avatar_import.draw(files)
    files.operator("efit.import_avatar_zip", icon="IMPORT")

    layout.label(text=f"Active: {active.name}" if active else "No active object", icon="OBJECT_DATA")
    layout.operator("efit.fit_to_shape_key", icon="SHAPEKEY_DATA")
    layout.operator("efit.reduce_avatar", icon="MOD_DECIM")

    layout.label(text="Mesh and avatar", icon="MESH_DATA")
    _section(layout, p, "show_mesh_split", _draw_mesh_split, p, active)
    _section(layout, p, "show_mesh_join", _draw_mesh_join, p)
    _section(layout, p, "show_mesh_cleanup", avatar_mesh.draw)
    _section(layout, p, "show_avatar_repair", avatar_repair.draw)
    _section(layout, p, "show_material_tools", _draw_material_tools)

    layout.label(text="Rig and expressions", icon="ARMATURE_DATA")
    _section(layout, p, "show_armature_display", _draw_armature_display, p)
    _section(layout, p, "show_merge_armatures", _draw_merge_armatures, p)
    _section(layout, p, "show_bone_tools", avatar_bones.draw)
    _section(layout, p, "show_pose_tools", avatar_pose.draw)
    _section(layout, p, "show_face_tools", avatar_face.draw)


def _draw_update_tab(layout, context):
    p = context.scene.efit_props
    s = updater.get_state()

    version_str = "v" + ".".join(str(x) for x in _meta.ADDON_VERSION)
    nightly_ts = _nightly_content
    if nightly_ts:
        parts = nightly_ts.split()
        ts_part = parts[0] if parts else nightly_ts
        commit_part = parts[1] if len(parts) > 1 else ""
        if len(ts_part) >= 8 and ts_part[:8].isdigit():
            d = ts_part[:8]
            display_date = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        else:
            display_date = ts_part
    split = layout.split(factor=0.4)
    split.label(text="ECF")
    split.label(text=version_str)
    if nightly_ts:
        layout.label(text=f"Nightly: {display_date}  {commit_part[:8]}")
    split = layout.split(factor=0.4)
    split.label(text="Blender")
    split.label(text=_BLENDER_VERSION_STR)
    layout.separator()

    developer_mode = _cached_developer_mode
    if developer_mode:
        layout.prop(p, "use_nightly_channel", text="Use nightly builds")
        if updater._is_dev_mode():
            layout.prop(p, "dev_update_url")
        layout.separator()
    elif p.use_nightly_channel:
        layout.prop(p, "use_nightly_channel", text="Use nightly builds")
        _message(layout, context, "Enable Developer Mode in Preferences to manage nightly builds.")
        layout.separator()

    if s["transfer_tag"]:
        fraction = min(1.0, max(0.0, s["progress"]))
        layout.label(text=f"Downloading {s['transfer_tag']}... {int(fraction * 100)}%", icon="SORTTIME")
        if hasattr(layout, "progress"):
            layout.progress(factor=fraction, type="BAR")

    if s["status"] == "checking":
        layout.label(text="Checking for updates...", icon="SORTTIME")

    elif s["status"] == "up_to_date":
        row = layout.row()
        row.label(text="Up to date.", icon="CHECKMARK")
        row.operator("efit.check_update", text="", icon="FILE_REFRESH")

    elif s["status"] == "available":
        layout.label(text=f"Update available: {s['tag']}", icon="INFO")
        if s["blender_blocked"] and (req := s["blender_min_required"]) is not None:
            req_str = ".".join(str(x) for x in req)
            layout.label(text=f"Requires Blender {req_str} or later.", icon="ERROR")
        if not s["transfer_tag"]:
            dl_col = layout.column()
            dl_col.enabled = s["can_download"]
            dl_col.operator("efit.download_update", text=f"Download {s['tag']}", icon="IMPORT")
        layout.operator("efit.check_update", text="Re-check", icon="FILE_REFRESH")

    elif s["status"] == "error":
        _message(layout, context, s["error"], "ERROR")
        layout.operator("efit.check_update", text="Try Again", icon="FILE_REFRESH")

    elif s["status"] not in {"downloading", "ready"}:
        layout.operator("efit.check_update", text="Check for Updates", icon="FILE_REFRESH")

    if s["install_tag"]:
        layout.label(text=f"{s['install_tag']} downloaded.", icon="INFO")
        if bpy.data.filepath:
            if bpy.data.is_dirty:
                layout.prop(p, "update_save_file")
            layout.prop(p, "update_reopen_file")
        else:
            warn = layout.box()
            warn.alert = True
            warn.label(text="Untitled and unsaved.", icon="ERROR")
            _message(warn, context, "Save the file first. Restarting discards unsaved work.")
        layout.operator("efit.install_restart", text="Restart and Install", icon="LOOP_BACK")


def _constraint_groups(layout, p):
    for name in ("seam_group", "rigid_group", "clearance_group"):
        field = layout.column(align=True)
        field.label(text=p.bl_rna.properties[name].name)
        field.prop_search(p, name, p.clothing_obj, "vertex_groups", text="")


def _clearance_controls(layout, p, in_preview):
    box = layout.box()
    if not in_preview:
        box.label(text="Gap checks need a closed body.", icon="INFO")
    box.prop(p, "minimum_clearance")
    if not in_preview and p.clothing_obj:
        _section(box, p, "show_constraint_groups", _constraint_groups, p)
    if p.clearance_group:
        box.label(text=p.clearance_group, icon="GROUP_VERTEX")
        box.prop(p, "region_clearance")
    box.prop(p, "repair_strain", slider=True)


def _draw_setup(layout, p, context):
    ready = _draw_mesh_pickers(layout, p)
    blocked = not ready or _draw_fit_blockers(layout, context, p)
    layout.row(align=True).prop(p, "fit_solver", expand=True)
    if p.fit_solver == "CONSTRAINED":
        _clearance_controls(layout, p, False)
    else:
        layout.label(text="For clipping, try Constrained.", icon="INFO")
    layout.prop(p, "use_exclusive_mode", text="Fit only listed groups")
    if p.fit_mode == "EXCLUSIVE":
        box = layout.box()
        box.label(text="Groups to Fit", icon="GROUP_VERTEX")
        box.label(text="Other vertices stay in place.")
        if p.clothing_obj and _missing_fit_group(p):
            box.label(text="Choose a clothing group.", icon="INFO")
            blocked = True
        _draw_influences(box, p, False)

    if fit_session.can_remove(p.clothing_obj):
        _message(layout, context, "Starting another fit replaces the Saved fit. Remove Fit first to start from the original.")
        layout.operator("efit.remove", icon="LOOP_BACK")
    fit = layout.row()
    fit.scale_y = 1.5
    fit.enabled = not blocked
    fit.operator("efit.fit", text="Fit Clothing (Preview)", icon="HIDE_OFF")
    if p.fit_solver == "CONSTRAINED":
        pose = layout.column(align=True)
        pose.operator("efit.check_pose", icon="VIEWZOOM")
        pose.operator("efit.corrective", icon="DUPLICATE")


def _full_tab(layout, p, context, live):
    in_preview = live is not None
    is_exclusive = p.fit_mode == "EXCLUSIVE"
    if in_preview:
        cloth, preview = live
        status = preview.status(cloth)
        _draw_preview_actions(layout, context, cloth, status)
        if status.smoothing_conflict:
            return
    else:
        _draw_setup(layout, p, context)

    layout.separator()
    _section(layout, p, "show_fit_settings", _draw_fit_settings, p, in_preview)
    if in_preview:
        if p.fit_solver == "CONSTRAINED":
            _clearance_controls(layout, p, True)
        if is_exclusive:
            _draw_influences(layout.box(), p, True)
    _section(layout, p, "show_shape_preservation", _draw_shape_preservation, p, in_preview)
    if not is_exclusive and (not in_preview or p.preserve_group):
        _section(layout, p, "show_preserve_group", _draw_preserve_group, p, in_preview)

    if _collapsible(layout, p, "show_advanced"):
        _section(layout, p, "show_displacement_smoothing", _draw_displacement_smoothing, p)
        if not is_exclusive and (not in_preview or p.offset_groups):
            _section(layout, p, "show_offset_fine_tuning", _draw_influences, p, in_preview)
        if not in_preview:
            _section(layout, p, "show_misc", _draw_misc, p)


class SVRC_PT_elastic_fit(Panel):
    bl_label = "Elastic Clothing Fit"
    bl_idname = "SVRC_PT_elastic_fit"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = PANEL_CATEGORY
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        p = context.scene.efit_props
        live = fit_session.current(context)
        # F3 and scripts can start Preview from any tab. Always expose its exit.
        if live is not None:
            _full_tab(layout, p, context, live)
            return
        manager = context.window_manager
        if fit_session.has_live_preview() and manager.efit_preview_scene == context.scene:
            cloth = manager.efit_preview_clothing
            _message(layout, context, f"Restore the original mesh and vertex count on {cloth.name} to resume Preview. Otherwise, undo back to before Fit.", "ERROR")
            return
        layout.row(align=True).prop(p, "ui_tab", expand=True)
        layout.separator()
        if p.ui_tab == "FULL":
            _full_tab(layout, p, context, None)
        elif p.ui_tab == "TOOLS":
            _tools_tab(layout, p, context.active_object)
        elif p.ui_tab == "UPDATE":
            _draw_update_tab(layout, context)
