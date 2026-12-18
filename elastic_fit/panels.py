import pathlib

import bpy
from bpy.types import Panel

from . import _meta
from . import avatar_tools
from . import fit_session
from . import updater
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


def _wrap_text(text, max_chars=40, max_lines=3):
    words = text.split()
    lines = []
    current = ""
    for word in words:
        if current and len(current) + 1 + len(word) > max_chars:
            lines.append(current)
            if len(lines) == max_lines:
                return lines
            current = word
        else:
            current = (current + " " + word).strip()
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _draw_mesh_pickers(layout, p, in_preview):
    if in_preview:
        return
    box = layout.box()
    both_set = p.body_obj and p.clothing_obj
    icon = "CHECKMARK" if both_set and p.body_obj != p.clothing_obj else "MESH_DATA"
    box.label(text="Select Meshes", icon=icon)
    if not p.body_obj or not p.clothing_obj:
        box.label(text="Pick the body, then the clothing.", icon="INFO")
    box.prop(p, "body_obj", icon="OUTLINER_OB_MESH")
    box.prop(p, "clothing_obj", icon="MATCLOTH")
    if both_set and p.body_obj == p.clothing_obj:
        col = box.column()
        col.alert = True
        col.label(text="Choose two different objects.", icon="ERROR")


def _draw_blocker_warnings(layout, p):
    if not (p.clothing_obj and p.clothing_obj.type == "MESH"):
        return
    has_sk, blocker_mods = fit_session.fit_blockers(p.clothing_obj)
    if not (has_sk or blocker_mods):
        return
    warn_box = layout.box()
    warn_box.alert = True
    warn_box.label(text="Blockers Detected", icon="ERROR")
    if has_sk:
        sk_count = len(p.clothing_obj.data.shape_keys.key_blocks)
        warn_box.label(text=f"  {sk_count} shape key(s)", icon="SHAPEKEY_DATA")
    if blocker_mods:
        warn_box.label(
            text=f"  {len(blocker_mods)} modifier(s): {', '.join(mod.name for mod in blocker_mods[:3])}" + ("..." if len(blocker_mods) > 3 else ""),
            icon="MODIFIER",
        )
    warn_box.label(text="Save a copy before deleting.", icon="INFO")
    warn_box.operator("efit.clear_blockers", text="Clear Blockers...", icon="TRASH")


def _draw_action_buttons(layout, p, in_preview, *, smoothing_conflict=False, apply_blocked=False):
    layout.separator()
    if in_preview:
        box = layout.box()
        if not smoothing_conflict and not apply_blocked:
            box.label(text="Preview: adjust Fit Settings below.", icon="HIDE_OFF")
        row = box.row(align=True)
        row.scale_y = 1.5
        apply = row.row(align=True)
        apply.enabled = not apply_blocked
        apply.operator("efit.preview_apply", icon="CHECKMARK", text="Apply")
        row.operator("efit.preview_cancel", icon="CANCEL", text="Cancel")
    else:
        fit_row = layout.row()
        fit_row.scale_y = 1.5
        fit_row.operator("efit.fit", icon="HIDE_OFF")
        if fit_session.can_remove(p.clothing_obj):
            layout.operator("efit.remove", icon="LOOP_BACK")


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
    col.prop(p, "fit_amount")
    col.prop(p, "offset")
    row = col.row()
    row.enabled = not in_preview
    row.prop(p, "proxy_triangles")
    row = col.row()
    row.enabled = not in_preview
    row.prop(p, "preserve_uvs")
    row = col.row()
    row.enabled = not in_preview
    row.prop(p, "use_proxy_hull")


def _draw_proximity_falloff(layout, p, in_preview):
    layout.prop(p, "use_proximity_falloff")
    if not p.use_proximity_falloff:
        return

    sub = layout.row()
    sub.separator(factor=1.0)
    sub.prop(p, "use_proximity_group_tuning")

    if p.use_proximity_group_tuning and len(p.proximity_groups) > 0:
        header = layout.row(align=True)
        header.scale_y = 0.6
        header.label(text="Vertex Group")
        header.label(text="Settings")
        for i, pg in enumerate(p.proximity_groups):
            grp_box = layout.box()
            row = grp_box.row(align=True)
            name_col = row.column()
            name_col.enabled = not in_preview
            name_col.prop(pg, "group_name", text="")
            rm_col = row.column()
            rm_col.enabled = not in_preview
            op = rm_col.operator("efit.proximity_group_remove", text="", icon="REMOVE")
            op.index = i
            col = grp_box.column(align=True)
            col.prop(pg, "proximity_mode")
            col.prop(pg, "proximity_start")
            col.prop(pg, "proximity_end")
            col.prop(pg, "proximity_curve")
        add_row = layout.row()
        add_row.enabled = not in_preview
        add_row.operator("efit.proximity_group_add", text="Add Group", icon="ADD")
    else:
        if p.use_proximity_group_tuning:
            layout.label(text="Add a group to override global settings.", icon="INFO")
        col = layout.column(align=True)
        col.prop(p, "proximity_mode")
        col.prop(p, "proximity_start")
        col.prop(p, "proximity_end")
        col.prop(p, "proximity_curve")
        if p.use_proximity_group_tuning:
            add_row = layout.row()
            add_row.enabled = not in_preview
            add_row.operator("efit.proximity_group_add", text="Add Group", icon="ADD")


def _draw_shape_preservation(layout, p, in_preview):
    col = layout.column(align=True)
    col.prop(p, "smooth_factor")
    col.prop(p, "smooth_iterations")
    if p.fit_solver == "CLASSIC" and p.fit_mode == "FULL":
        if p.detail_groups:
            layout.label(text="One group per bow or accessory.")
        for i, detail in enumerate(p.detail_groups):
            box = layout.box()
            row = box.row(align=True)
            row.enabled = not in_preview
            row.prop(detail, "group_name", text="")
            row.operator("efit.detail_group_remove", text="", icon="REMOVE").index = i
            box.prop(detail, "detail_gap")
        if not in_preview:
            layout.operator("efit.detail_group_add", icon="ADD")
    elif p.detail_groups:
        layout.label(text="Rigid details off in this mode", icon="INFO")
    _draw_proximity_falloff(layout, p, in_preview)


def _draw_preserve_group(layout, p, in_preview):
    if p.clothing_obj and p.clothing_obj.type == "MESH":
        row = layout.row()
        row.enabled = not in_preview
        row.prop(p, "preserve_group", text="Group")
        if _resolve_vg_name(p.preserve_group):
            col = layout.column(align=True)
            col.prop(p, "follow_strength")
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


def _draw_offset_fine_tuning(layout, p, in_preview):
    if p.offset_groups:
        header = layout.row(align=True)
        header.scale_y = 0.6
        header.label(text="Vertex Group")
        header.label(text="Influence")
    for i, og in enumerate(p.offset_groups):
        row = layout.row(align=True)
        name_col = row.column()
        name_col.enabled = not in_preview
        name_col.prop(og, "group_name", text="")
        row.prop(og, "influence", text="")
        rm_col = row.column()
        rm_col.enabled = not in_preview
        op = rm_col.operator("efit.offset_group_remove", text="", icon="REMOVE")
        op.index = i
    add_row = layout.row()
    add_row.enabled = not in_preview
    add_row.operator("efit.offset_group_add", text="Add Group", icon="ADD")


def _draw_misc(layout, p):
    layout.prop(p, "cleanup")
    layout.operator("efit.reset_defaults", icon="LOOP_BACK")


def _draw_armature_display(layout, p):
    col = layout.column(align=True)
    col.prop(p, "armature_display_type")
    col.prop(p, "armature_show_in_front")
    layout.separator()
    layout.operator("efit.armature_display", icon="ARMATURE_DATA")


def _draw_merge_armatures(layout, p):
    col = layout.column(align=True)
    col.prop(p, "merge_source_armature", icon="ARMATURE_DATA")
    col.prop(p, "merge_target_armature", icon="ARMATURE_DATA")
    layout.separator()
    col = layout.column(align=True)
    col.prop(p, "merge_bones")
    col.prop(p, "merge_align_first")
    layout.separator()
    layout.operator("efit.merge_armatures", icon="CONSTRAINT_BONE")


def _draw_mesh_split(layout, p):
    layout.prop(p, "mesh_split_mode")
    if p.mesh_split_mode == "BY_VERTEX_GROUP":
        layout.prop(p, "mesh_split_group", text="Group", icon="GROUP_VERTEX")
    layout.separator()
    layout.operator("efit.mesh_split", icon="MESH_DATA")


def _draw_mesh_join(layout, p):
    layout.prop(p, "mesh_join_merge")
    if p.mesh_join_merge:
        layout.prop(p, "mesh_join_threshold")
    layout.separator()
    layout.operator("efit.mesh_join", icon="OBJECT_DATA")


def _tools_tab(layout, p):
    layout.label(text="Mesh and avatar tools", icon="TOOL_SETTINGS")
    _section(layout, p, "show_armature_display", _draw_armature_display, p)
    _section(layout, p, "show_merge_armatures", _draw_merge_armatures, p)
    _section(layout, p, "show_mesh_split", _draw_mesh_split, p)
    _section(layout, p, "show_mesh_join", _draw_mesh_join, p)
    avatar_tools.draw(layout)


def _draw_exclusive_groups(layout, p, in_preview):
    layout.label(text="Groups to Fit", icon="GROUP_VERTEX")
    if p.exclusive_groups:
        header = layout.row(align=True)
        header.scale_y = 0.6
        header.label(text="Vertex Group")
        header.label(text="Influence")
    for i, eg in enumerate(p.exclusive_groups):
        row = layout.row(align=True)
        name_col = row.column()
        name_col.enabled = not in_preview
        name_col.prop(eg, "group_name", text="")
        row.prop(eg, "influence", text="")
        rm_col = row.column()
        rm_col.enabled = not in_preview
        op = rm_col.operator("efit.exclusive_group_remove", text="", icon="REMOVE")
        op.index = i
    add_row = layout.row()
    add_row.enabled = not in_preview
    add_row.operator("efit.exclusive_group_add", text="Add Group", icon="ADD")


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
        suffix = f"-nightly ({display_date})"
        if commit_part:
            suffix += f" [{commit_part}]"
        version_str += suffix
    split = layout.split(factor=0.4)
    split.label(text="Addon")
    split.label(text=version_str)
    split = layout.split(factor=0.4)
    split.label(text="Blender")
    split.label(text=_BLENDER_VERSION_STR)
    layout.separator()

    developer_mode = _cached_developer_mode
    if developer_mode:
        layout.prop(p, "use_nightly_channel")
        if updater._is_dev_mode():
            layout.prop(p, "dev_update_url")
        layout.separator()
    elif p.use_nightly_channel:
        layout.prop(p, "use_nightly_channel")
        layout.label(text="Enable Developer Mode in Preferences to manage this.", icon="INFO")
        layout.separator()

    if s["transfer_tag"]:
        pct = int(s["progress"] * 100)
        layout.label(text=f"Downloading {s['transfer_tag']}... {pct}%", icon="SORTTIME")

    if s["status"] == "checking":
        layout.label(text="Checking for updates...", icon="SORTTIME")

    elif s["status"] == "up_to_date":
        row = layout.row()
        row.label(text="Up to date.", icon="CHECKMARK")
        row.operator("efit.check_update", text="", icon="FILE_REFRESH")

    elif s["status"] == "available":
        layout.label(text=f"Update available: {s['tag']}", icon="ERROR")
        if s["blender_blocked"] and (req := s["blender_min_required"]) is not None:
            req_str = ".".join(str(x) for x in req)
            layout.label(text=f"Requires Blender {req_str} or later.", icon="ERROR")
        if not s["transfer_tag"]:
            dl_col = layout.column()
            dl_col.enabled = s["can_download"]
            dl_col.operator("efit.download_update", text=f"Download {s['tag']}", icon="IMPORT")
        layout.operator("efit.check_update", text="Re-check", icon="FILE_REFRESH")

    elif s["status"] == "error":
        lines = _wrap_text("Error: " + s["error"], max_chars=40, max_lines=3)
        for i, line in enumerate(lines):
            layout.label(text=line, icon="ERROR" if i == 0 else "NONE")
        layout.operator("efit.check_update", text="Try Again", icon="FILE_REFRESH")

    elif s["status"] not in {"downloading", "ready"}:
        row = layout.row()
        row.label(text="", icon="CHECKMARK")
        row.operator("efit.check_update", text="Check for Updates", icon="FILE_REFRESH")

    if s["install_tag"]:
        layout.label(text=f"{s['install_tag']} downloaded.", icon="INFO")
        if bpy.data.filepath:
            if bpy.data.is_dirty:
                layout.prop(p, "update_save_file")
            layout.prop(p, "update_reopen_file")
        else:
            warn = layout.box()
            warn.alert = True
            warn.label(text="Your .blend file is untitled and unsaved.", icon="ERROR")
            warn.label(text="Save before restarting or lose work.")
        layout.operator("efit.install_restart", text="Restart and Install", icon="LOOP_BACK")


def _draw_exclusive_mode_warning(layout):
    warn = layout.box()
    warn.alert = True
    warn.label(text="Exclusive Vertex Group Mode Active", icon="INFO")
    warn.label(text="Only vertices in the listed groups")
    warn.label(text="will be moved by the fit.")


def _full_tab(layout, p, in_preview, *, smoothing_conflict=False, apply_blocked=False):
    setup = layout.column()
    setup.enabled = not smoothing_conflict
    _draw_mesh_pickers(setup, p, in_preview)
    if not in_preview:
        _draw_blocker_warnings(setup, p)
        setup.row().prop(p, "fit_solver", expand=True)
        if p.fit_solver == "CLASSIC":
            setup.label(text="Fit Clothing starts a preview.", icon="INFO")
    if p.fit_solver == "CONSTRAINED":
        box = setup.box()
        box.label(text="Closed body · fitting pose", icon="INFO")
        box.prop(p, "minimum_clearance")
        box.prop(p, "repair_strain")
        if p.clothing_obj:
            groups = box.column()
            groups.enabled = not in_preview
            for name in ("seam_group", "rigid_group", "clearance_group"):
                field = groups.column(align=True)
                field.label(text=p.bl_rna.properties[name].name)
                field.prop_search(p, name, p.clothing_obj, "vertex_groups", text="")
        if p.clearance_group:
            box.prop(p, "region_clearance")
        if not in_preview:
            box.operator("efit.check_pose", icon="VIEWZOOM")
            box.operator("efit.corrective", icon="DUPLICATE")

    if not in_preview:
        setup.separator()
        setup.prop(p, "use_exclusive_mode", toggle=True, icon="GROUP_VERTEX")

    is_exclusive = p.fit_mode == "EXCLUSIVE"

    if is_exclusive:
        _draw_exclusive_mode_warning(setup)
        _draw_exclusive_groups(setup, p, in_preview)

    _draw_action_buttons(layout, p, in_preview, smoothing_conflict=smoothing_conflict, apply_blocked=apply_blocked)

    layout = layout.column()
    layout.enabled = not smoothing_conflict
    layout.separator()

    _section(layout, p, "show_fit_settings", _draw_fit_settings, p, in_preview)
    _section(layout, p, "show_shape_preservation", _draw_shape_preservation, p, in_preview)
    if not is_exclusive:
        _section(layout, p, "show_preserve_group", _draw_preserve_group, p, in_preview)

    layout.separator()

    if _collapsible(layout, p, "show_advanced"):
        _section(layout, p, "show_displacement_smoothing", _draw_displacement_smoothing, p)
        _section(layout, p, "show_offset_fine_tuning", _draw_offset_fine_tuning, p, in_preview)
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
        in_preview = live is not None
        smoothing_conflict = False
        apply_blocked = False

        if live is not None:
            cloth, preview = live
            layout.label(text=cloth.name, icon="MATCLOTH")
            status = preview.status(cloth)
            smoothing_conflict = status.smoothing_conflict
            apply_blocked = bool(status.error)
            if smoothing_conflict:
                box = layout.box()
                box.alert = True
                box.label(text="Preview smoothing changed.", icon="ERROR")
                box.label(text="If renamed, free and restore its name.")
                box.label(text="If lost, undo back to before Fit.")
                box.label(text="Cancel shows the expected name.")
            elif apply_blocked:
                box = layout.box()
                box.alert = True
                box.label(text="Last valid Preview. Apply blocked.", icon="ERROR")
                for line in _wrap_text(status.error):
                    box.label(text=line)

        row = layout.row(align=True)
        row.enabled = not in_preview
        row.prop(p, "ui_tab", expand=True)

        layout.separator()

        if p.ui_tab == "FULL":
            _full_tab(layout, p, in_preview, smoothing_conflict=smoothing_conflict, apply_blocked=apply_blocked)
        elif p.ui_tab == "TOOLS":
            _tools_tab(layout, p)
        elif p.ui_tab == "UPDATE":
            _draw_update_tab(layout, context)
