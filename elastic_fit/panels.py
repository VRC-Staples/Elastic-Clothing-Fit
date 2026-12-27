import pathlib
from textwrap import wrap

import bpy
from bpy.types import Panel

from . import _meta, attachment_check, candidate_review, fit_session, inspection, opening_check, opening_move, updater
from .placement import SLEEVE_MODES
from . import avatar_atlas, avatar_bones, avatar_face, avatar_fbx, avatar_import, avatar_materials, avatar_mesh, avatar_pose, avatar_repair
from .operators import _missing_fit_group, _restart_blocker
from .preview_smoothing import is_previous_smoothing
from .state import PANEL_CATEGORY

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
    reason = fit_session.clothing_edit_error(cloth)
    keys, modifiers = fit_session.fit_blockers(cloth)
    if reason or keys or modifiers:
        box = layout.box()
        _message(box, context, reason or "Fit needs a clean mesh.", "ERROR")
        if keys:
            _message(box, context, f"Shape keys: {len(cloth.data.shape_keys.key_blocks)}. The copy keeps the current shape, not the keys.", "SHAPEKEY_DATA")
        if modifiers:
            _message(box, context, f"Modifiers left out of the copy: {', '.join(mod.name for mod in modifiers)}.", "MODIFIER")
        _message(box, context, "The copy is for the viewport. The original stays intact, hidden only in this view layer.")
        box.operator("efit.working_copy", icon="DUPLICATE")
        if not reason:
            _message(box, context, "Clear Blockers deletes these items from the original.", "ERROR")
            box.operator("efit.clear_blockers", text="Clear Blockers...", icon="TRASH")
        return True
    if not p.cleanup and any(is_previous_smoothing(mod) for mod in cloth.modifiers):
        _message(layout, context, "Resolve the old smoothing modifier or enable Replace Previous under Advanced Settings.", "ERROR")
        return True
    if p.fit_mode == "FULL" and p.ring_group and cloth.vertex_groups.get(p.ring_group) is None:
        _message(layout, context, "Change or clear Keep Shape & Attachments in Local Adjustments.", "ERROR")
        return True
    if p.fit_solver == "CONSTRAINED":
        for name in (p.seam_group, p.rigid_group, p.clearance_group):
            if name and cloth.vertex_groups.get(name) is None:
                _message(layout, context, f"Group {name} is missing. Change or clear it in Local Adjustments.", "ERROR")
                return True
    elif p.fit_mode == "FULL":
        if p.correction_group and cloth.vertex_groups.get(p.correction_group) is None:
            _message(layout, context, f"Change or clear the missing group {p.correction_group} in Local Adjustments.", "ERROR")
            return True
        if any(cloth.vertex_groups.get(row.group_name) is None for row in p.detail_groups):
            _message(layout, context, "In Local Adjustments, choose a group for each Keep Shape row or remove it.", "ERROR")
            return True
    return False


def _draw_preview_actions(layout, context, cloth, preview, status):
    box = layout.box()
    box.label(text=f"Preview: {cloth.name}", icon="HIDE_OFF")
    _message(box, context, "Apply or Cancel before saving. Reopening ends Preview.")
    shift = preview.prepared.alignment_y
    if shift is not None:
        height = preview.prepared.alignment_z
        to_mm = context.scene.unit_settings.scale_length * 1000
        if height:
            direction = "Raised" if height > 0 else "Lowered"
            box.label(text=f"{direction} {abs(height) * to_mm:.2f} mm")
        if context.scene.efit_props.start_alignment in SLEEVE_MODES:
            box.label(text="Check both cuffs and shoulders.")
        elif shift or not (height or preview.prepared.expand_xy):
            box.label(text=f"Start shift: {shift * to_mm:+.2f} mm on Y")
        if preview.prepared.expand_xy:
            area = preview.prepared.room_area or "Whole Garment"
            direction = {"WIDTH": "Width", "DEPTH": "Depth", "BOTH": "Width & depth"}[preview.prepared.expand_direction]
            _message(box, context, f"{direction} +{preview.prepared.expand_xy:g}% · {area}", "MOD_CLOTH")
        if not status.shared and preview.touchup is None:
            box.prop(context.scene.efit_props, "show_start_position", text="Show Fit" if preview.showing_start else "Show Starting Position", toggle=True)
    error = status.error
    if not error and cloth.name not in context.view_layer.objects:
        error = "Switch to the clothing's view layer to apply."
    if status.shared:
        _message(box, context, error, "ERROR")
        _message(box, context, "Cancel restores all copies that share this mesh.")
    elif preview.pending_offset and not status.smoothing_conflict and not cloth.data.shape_keys:
        box.label(text="Updating distance...")
        box.label(text="Cancel restores the starting fit.")
    elif preview.showing_start and not preview.error and not cloth.data.shape_keys:
        if preview.can_place:
            if preview.protected_wrap:
                _message(box, context, "Protected Wrap. Undo this move to edit the start or fit settings.", "LOCKED")
            else:
                _message(box, context, "Drag one cuff, shoulder or waist into place. Use a wide radius to keep an opening round.")
            brush = box.column()
            brush.operator_context = "INVOKE_DEFAULT"
            if not preview.protected_wrap:
                p = context.scene.efit_props
                brush.prop(p, "touchup_radius")
                move = brush.operator("efit.touch_up", text="Drag Starting Fabric", icon="ORIENTATION_VIEW")
                move.mode, move.radius = "MOVE", p.touchup_radius
            if preview.placement_history:
                row = brush.row(align=True)
                row.operator("efit.touch_up", text="Undo Move", icon="LOOP_BACK").mode = "UNDO"
                row.operator("efit.touch_up", text="Reset Moves").mode = "RESET"
        _message(box, context, "Choose Show Fit to wrap from this position.")
    elif error:
        warning = box.column(align=True)
        warning.alert = True
        if status.smoothing_conflict:
            warning.label(text="Preview smoothing changed.", icon="ERROR")
        else:
            warning.label(text="Apply unavailable.", icon="ERROR")
            if status.error and not cloth.data.shape_keys and not preview.showing_start:
                box.label(text="Showing the last valid fit.")
        _message(box, context, error)
    else:
        if preview.protected_wrap:
            _message(box, context, "Protected Wrap. Show Starting Position and undo the move to edit.", "LOCKED")
        elif candidate_review.current(context):
            _message(box, context, "Apply keeps Preview, not the review overlay.")
        else:
            box.label(text="Apply keeps the fit.")
        box.label(text="Cancel restores the starting fit.")
        box.operator("efit.compare_wrap", icon="VIEWZOOM")
        if not preview.protected_wrap and preview.touchup is None and not isinstance(preview.strategy, fit_session.LocalWrap):
            box.operator("efit.compare_strengths", icon="LINCURVE")
    row = box.row(align=True)
    row.scale_y = 1.4
    apply = row.row(align=True)
    apply.enabled = not error
    apply.operator("efit.preview_apply", icon="CHECKMARK", text="Apply Fit")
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
    if p.fit_solver == "CONSTRAINED" and p.local_wrap:
        layout.label(text="Local Wrap · current placement")
        layout.prop(p, "minimum_clearance")
        return
    col = layout.column(align=True)
    col.prop(p, "fit_amount", slider=True)
    col.prop(p, "offset")
    if in_preview and p.fit_solver == "CONSTRAINED":
        col.prop(p, "minimum_clearance")
    layout.separator()
    col = layout.column(align=True)
    col.prop(p, "smooth_factor", slider=True)
    col.prop(p, "smooth_iterations")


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


def _area(layout, p, field, in_preview):
    if in_preview:
        layout.label(text=getattr(p, field), icon="GROUP_VERTEX")
    else:
        layout.prop_search(p, field, p.clothing_obj, "vertex_groups", text="")


def _draw_adjustments(layout, p, context, in_preview):
    cloth = p.clothing_obj
    full = p.fit_mode == "FULL"
    constrained = p.fit_solver == "CONSTRAINED"
    local = constrained and p.local_wrap
    if not in_preview:
        if not cloth:
            _message(layout, context, "Choose Clothing to adjust individual areas.")
        elif context.mode != "OBJECT":
            _message(layout, context, "Return to Object Mode to add an adjustment.")
        elif not cloth.vertex_groups:
            _message(layout, context, "For manual adjustments, assign vertices to a group in Edit Mode.")
        else:
            layout.operator("efit.add_adjustment", icon="ADD")
        if full:
            layout.prop(p, "use_exclusive_mode")
        if not constrained and cloth:
            _message(layout, context, "For paired edges or a minimum gap, choose Constrained in Advanced Settings.")
    else:
        _message(layout, context, "Cancel Preview to change groups.")
    if not full:
        if in_preview and not local:
            _draw_influences(layout, p, True)
        if p.ring_group or p.preserve_group or p.offset_groups:
            _message(layout, context, "Full mesh adjustments are paused while Fit Selected Areas is on.")
    elif cloth:
        if p.ring_group:
            layout.label(text=p.bl_rna.properties["ring_group"].name)
            _area(layout, p, "ring_group", in_preview)
        if p.preserve_group and _collapsible(layout, p, "show_preserve_group"):
            _area(layout, p, "preserve_group", in_preview)
            if local:
                layout.label(text="Preserved vertices stay fixed.")
            else:
                layout.prop(p, "follow_strength", slider=True)
                layout.prop(p, "follow_neighbors")
        if not local and p.offset_groups and _collapsible(layout, p, "show_offset_fine_tuning"):
            _draw_influences(layout, p, in_preview)
    if p.detail_groups:
        if full and not constrained:
            layout.label(text="Keep Shape")
            for i, detail in enumerate(p.detail_groups):
                box = layout.box()
                _group_picker(box, detail, "efit.detail_group_remove", i, in_preview)
                box.prop(detail, "detail_gap")
        else:
            _message(layout, context, "Keep Shape is paused. It needs Classic and a full mesh fit.")
    if cloth and full and not constrained and not p.correction_group and not in_preview:
        layout.prop(p, "auto_correct_clipping")
    if cloth and (p.correction_group or p.auto_correct_clipping):
        if full and not constrained:
            if p.correction_group:
                layout.label(text="Reduce Clipping")
                _area(layout, p, "correction_group", in_preview)
            elif in_preview:
                layout.label(text="Auto · Keep openings in place")
            if in_preview:
                layout.prop(p, "minimum_clearance", text="Target Gap")
            layout.prop(p, "repair_strain", slider=True)
            if in_preview:
                preview = fit_session.current(context)[1]
                if not preview.error and preview.strategy.correction_status:
                    _message(layout, context, preview.strategy.correction_status)
        else:
            _message(layout, context, "Reduce Clipping is paused. It needs Classic and a full mesh fit.")
    if cloth and (p.seam_group or p.rigid_group or p.clearance_group):
        if not constrained:
            _message(layout, context, "Constrained adjustments are paused in Classic.")
        elif _collapsible(layout, p, "show_constraint_groups"):
            for field in ("seam_group", "rigid_group", "clearance_group"):
                if getattr(p, field):
                    layout.label(text=p.bl_rna.properties[field].name)
                    _area(layout, p, field, in_preview)
            if p.clearance_group:
                layout.prop(p, "region_clearance")
    if not local and _collapsible(layout, p, "show_proximity_falloff"):
        _draw_proximity_falloff(layout, p, in_preview)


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
    local = p.fit_solver == "CONSTRAINED" and p.local_wrap
    if entries and not local:
        layout.label(text="100% keeps the base distance.")
        if not p.offset:
            layout.label(text="Raise Distance from Body first.", icon="INFO")
    for i, entry in enumerate(entries):
        col = layout.column(align=True)
        _group_picker(col, entry, f"efit.{kind}_group_remove", i, in_preview)
        if not local:
            col.prop(entry, "influence")
    if not in_preview and exclusive:
        layout.operator("efit.exclusive_group_add", text="Add Group", icon="ADD")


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
    layout.label(text="Only Base will remain." if p.merge_bones else "Keep both rigs.", icon="INFO")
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
            layout.label(text="Untitled and unsaved.", icon="INFO")
        reason = _restart_blocker(p)
        if reason:
            _message(layout, context, reason, "ERROR")
        restart = layout.row()
        restart.enabled = not reason
        restart.operator("efit.install_restart", text="Restart and Install", icon="LOOP_BACK")


def _draw_setup(layout, p, context):
    ready = _draw_mesh_pickers(layout, p)
    if p.clothing_obj and fit_session.needs_recovery(p.clothing_obj):
        _message(layout, context, "This Preview ended before Apply. Recover the starting shape before fitting again.")
        layout.operator("efit.remove", text="Recover Preview", icon="LOOP_BACK")
        return
    blocked = not ready or _draw_fit_blockers(layout, context, p)
    if p.fit_mode == "EXCLUSIVE":
        box = layout.box()
        box.prop(p, "use_exclusive_mode")
        box.label(text="Groups to Fit", icon="GROUP_VERTEX")
        box.label(text="Other vertices stay in place.")
        if p.clothing_obj and _missing_fit_group(p):
            box.label(text="Choose a clothing group.", icon="INFO")
            blocked = True
        _draw_influences(box, p, False)

    if ready and p.fit_solver == "CONSTRAINED" and p.local_wrap:
        _message(layout, context, "Local Wrap keeps loose fabric and translates rims together. Check placement before fitting.")
        if p.start_alignment != "OFF":
            layout.prop(p, "start_alignment")
            _message(layout, context, "Turn off Start Position for Local Wrap.", "ERROR")
            blocked = True
        if p.ring_group:
            _message(layout, context, "Clear the ring group or turn off Local Wrap.", "ERROR")
            blocked = True
    elif ready and (p.fit_mode == "FULL" or p.start_alignment != "OFF"):
        placement = layout.split(factor=0.48)
        placement.label(text="Start Position")
        placement.prop(p, "start_alignment", text="")
        if p.fit_mode != "FULL":
            _message(layout, context, "Turn off Start Position to fit selected groups.")
            blocked = True
        elif p.start_alignment in SLEEVE_MODES:
            if p.fit_solver != "CLASSIC":
                _message(layout, context, "Choose Classic in Advanced Settings to place sleeves.")
                blocked = True
            else:
                _message(layout, context, "Face both meshes forward. Spread the arms and sleeves to the sides.")
                layout.prop(p, "sleeve_reach", slider=True)
                layout.prop(p, "auto_correct_clipping")
        elif p.start_alignment == "OFF":
            _message(layout, context, "Already aligned? Leave Off. Otherwise choose Manual, Long Sleeves for a top or Bodysuit for a one-piece.")
        elif p.start_alignment == "MANUAL":
            if p.fit_solver == "CLASSIC":
                _message(layout, context, "Shift the whole garment here. Fine-tune one area in Preview.")
            layout.prop(p, "alignment_y")
            layout.prop(p, "alignment_z")
            layout.prop(p, "expand_xy", slider=True)
            if p.expand_xy:
                layout.prop(p, "expand_direction")
                layout.prop(p, "expand_area")
                if p.expand_area == "GROUP":
                    layout.prop_search(p, "expand_group", p.clothing_obj, "vertex_groups")
                    if p.clothing_obj.vertex_groups.get(p.expand_group) is None:
                        _message(layout, context, "Choose a clothing group or use Edit Mode Selection.")
                        blocked = True
                elif p.expand_area == "SELECTION":
                    _message(layout, context, "In Edit Mode, select the tight fabric. Leave cuffs and trim out.")
                if p.expand_area != "ALL":
                    _message(layout, context, "Only Add Room uses this area. The fit still covers the whole garment.")
        elif p.start_alignment == "AUTO":
            _message(layout, context, "Centers front to back along world Y. Check the shift in Preview.")

    if fit_session.can_remove(p.clothing_obj):
        _message(layout, context, "Apply replaces the Saved fit. Cancel keeps it.")
        layout.operator("efit.remove", icon="LOOP_BACK")
    fit = layout.row()
    fit.scale_y = 1.5
    fit.enabled = not blocked
    place = p.fit_solver == "CLASSIC" and (p.start_alignment == "MANUAL" or p.start_alignment in SLEEVE_MODES)
    fit.operator("efit.fit", text="Place Clothing (Preview)" if place else "Fit Clothing (Preview)", icon="HIDE_OFF").place_first = place
    if p.fit_solver == "CONSTRAINED":
        layout.label(text="Constrained · Closed body required", icon="INFO")

    if ready:
        pose = layout.box()
        pose.label(text="Current Pose", icon="ARMATURE_DATA")
        pose.prop(p, "minimum_clearance")
        pose.operator("efit.check_pose", icon="VIEWZOOM")
        if inspection.visible():
            _draw_diagnostics(pose, context)
        pose.operator("efit.corrective", icon="DUPLICATE")
        attachment_check.draw_panel(layout, context, _message)


def _draw_advanced(layout, p, in_preview):
    local = p.fit_solver == "CONSTRAINED" and p.local_wrap
    if not in_preview:
        layout.row(align=True).prop(p, "fit_solver", expand=True)
        if p.fit_solver == "CLASSIC":
            layout.label(text="For clipping, try Constrained.")
        else:
            layout.prop(p, "local_wrap")
        if not local:
            layout.prop(p, "proxy_triangles")
            layout.prop(p, "use_proxy_hull")
        layout.prop(p, "preserve_uvs")
    if p.fit_solver == "CONSTRAINED":
        layout.prop(p, "repair_strain", slider=True)
        if local:
            layout.prop(p, "opening_flex", slider=True)
    if not local:
        _section(layout, p, "show_displacement_smoothing", _draw_displacement_smoothing, p)
    if not in_preview:
        _section(layout, p, "show_misc", _draw_misc, p)


def _draw_diagnostics(box, context):
    components, total = inspection.area_counts()
    box.operator("efit.inspect_fit", text="Hide Inspection", icon="HIDE_ON").action = "HIDE"
    if not context.space_data.overlay.show_overlays:
        _message(box, context, "Turn on Viewport Overlays to see marks.")
    if total:
        box.label(text=f"Affected components: {components} · Areas: {total}")
        row = box.row(align=True)
        row.operator("efit.inspect_fit", text="Previous", icon="TRIA_LEFT").action = "PREVIOUS"
        row.operator("efit.inspect_fit", text="All").action = "ALL"
        row.operator("efit.inspect_fit", text="Next", icon="TRIA_RIGHT").action = "NEXT"
    area = inspection.current_area()
    if area and opening_check.touches_area(context, area):
        box.label(text="Includes the marked rim", icon="INFO")
    if area is None:
        for line in inspection.summary():
            _message(box, context, line, "NONE")
        return

    box.label(text=f"Component {area.component} · Area {area.number}", icon="VIEWZOOM")
    box.label(text=f"{len(area.triangles)} triangles · {len(area.vertices)} vertices")
    if area.group:
        _message(box, context, f"Gap group: {area.group}", "GROUP_VERTEX")
    for rows, label in (
        (area.contact_triangles, "Contact or inside"),
        (area.inside_vertices, "Inside test · vertices"),
        (area.near_triangles, "Gap not certified"),
        (area.far_triangles, "Over maximum at a vertex"),
        (area.overlap_triangles, "Self-overlap"),
        (area.distorted_edges, "Changed edges"),
        (area.missing_weights, "Without deform weights"),
        (area.unmeasured_vertices, "Unknown vertex gaps"),
    ):
        if rows:
            box.label(text=f"{label}: {len(rows)}")
    mm = context.scene.unit_settings.scale_length * 1000
    for rule in area.requirements:
        source = "mixed · larger gap" if rule.source == "mixed" else rule.source
        _message(box, context, f"Minimum: {rule.gap * mm:g} mm ({source})", "NONE")
    maximum = context.scene.efit_props.inspection_max_gap
    if maximum and fit_session.current(context):
        box.label(text=f"Maximum: {maximum * mm:g} mm")
    if area.distorted_edges:
        box.label(text=f"Edge change limit: {context.scene.efit_props.repair_strain:g}%")
    roles = [role for role in area.roles if role.kind != "fitted"]
    for role in roles[:3]:
        _message(box, context, f"{role.kind.title()}: {len(role.vertices)} {role.name}".rstrip(), "NONE")
    if len(roles) > 3:
        box.label(text=f"{len(roles) - 3} more constraints")
    _message(box, context, area.guidance, "VIEWZOOM")
    for line in area.limitations:
        _message(box, context, line)


def _draw_review(box, context, state):
    decision = state.decision
    trial = state.rows[state.index]
    row = box.row(align=True)
    row.label(text="Trial overlay", icon="VIEWZOOM")
    row.operator("efit.review_fit", text="Close Review", icon="X").action = "DISMISS"
    row = box.row(align=True)
    row.operator("efit.review_fit", text="Previous", icon="TRIA_LEFT").action = "PREVIOUS"
    row.operator("efit.review_fit", text="Original", depress=not state.index).action = "ORIGINAL"
    row.operator("efit.review_fit", text="Next", icon="TRIA_RIGHT").action = "NEXT"
    if decision["recommendation"]:
        number = next(i for i, r in enumerate(state.rows) if r["candidate_id"] == decision["recommendation"])
        box.label(text=f"Suggested: alternative {number}", icon="INFO")
    if decision["preferences"]:
        box.operator("efit.review_fit", text="Clear priority", icon="LOOP_BACK").action = "PREFER"
        for preference in decision["preferences"]:
            box.label(text=candidate_review.PRIORITIES.get(preference, preference))
    for question in decision["questions"]:
        op = box.operator("efit.review_fit", text=question["label"])
        op.action, op.preference = "PREFER", question["preference"]
    if state.index:
        names = {"OUTWARD": "Lift", "PATCH": "Tapered lift", "WIDE": "Wide lift", "TRANSLATE": "Move patch",
                 "ROTATE": "Turn rigid part", "REPAIR": "Repair", "RELAX": "Relax lift"}
        box.label(text=f"{state.index} of {len(state.rows) - 1} · {names[trial['operation']]}")
        label = {"ACCEPTABLE": "Target cleared", "REJECTED": "Rejected", "INCONCLUSIVE": "Unverified",
                 "IMPROVED_INCOMPLETE": "Partial improvement", "NO_IMPROVEMENT": "No improvement"}[trial['outcome']]
        box.label(text=label, icon="CHECKMARK" if trial["outcome"] == "ACCEPTABLE" else "INFO")
        if state.reason:
            _message(box, context, state.reason, "NONE")
        metrics = trial["metrics"]
        box.label(text=f"Moved: {metrics['moved']} vertices · {metrics['LOCAL']} outside target")
        mm = context.scene.unit_settings.scale_length * 1000
        box.label(text=f"Peak: {metrics['maximum'] * mm:.3g} mm · Edge change: {metrics['STRAIN']:.2%}")
        box.label(text=f"Remaining: {len(trial['remaining'])} · New or worse: {len(trial['introduced'])}")
        if not state.reason:
            op = box.operator("efit.apply_correction", icon="MOD_CLOTH")
            op.revision, op.candidate_id = state.comparison.revision, trial["candidate_id"]
            box.label(text="This pose only · Undo Last to revert")
        if trial["other_unresolved"] or trial["new_advisories"]:
            box.label(text=f"Elsewhere: {len(trial['other_unresolved'])} · New gap flags: {len(trial['new_advisories'])}")
        if trial["candidate_id"] in decision["dominated"]:
            box.label(text="Less suited to your priority")
        if any(trial["candidate_id"] in group for group in decision["equivalent"]):
            box.label(text="Near-identical alternative")
        box.label(text=f"Affected area: {metrics['AREA'] * mm * mm:,.2f} mm²")
        box.label(text=f"Overall movement (RMS): {metrics['MOVEMENT'] * mm:.3g} mm")
        box.label(text=f"Shear: {metrics['SHEAR']:.3g} · Triangles: {metrics['triangles']}")
        if metrics["BOUNDARY"] is not None:
            box.label(text=f"Mesh boundary: {metrics['BOUNDARY'] * mm:.3g} mm")
        if context.space_data.overlay.show_overlays:
            _message(box, context, "Blue: trial. Gold: movement. Pink: unresolved. Green: protected.", "NONE")
        else:
            _message(box, context, "Turn on Viewport Overlays to see the trial.")
    else:
        box.label(text=f"Original Preview · {len(state.rows) - 1} alternatives")
    _message(box, context, decision["reasons"][0], "NONE")
    if len(state.rows) < len(decision["candidates"]):
        _message(box, context, "Some trials have no verified drawing. Check the rig and mesh.")
    evidence = opening_check.selected_trial(context, state)
    if evidence:
        box.label(text="Opening: " + evidence["change"].replace("_", " ").title())
        _message(box, context, evidence["trial"]["message"])
        delta = evidence["delta"]
        if "width_mm" in delta:
            box.label(text=f"Width {delta['width_mm']:+.2f} · Distance {delta['distance_mm']:+.2f} mm")
        _message(box, context, "Placement is advisory. It does not change clearance eligibility.")
    else:
        _message(box, context, "Current pose only. Check silhouette and placement separately.")


def _draw_refine(layout, context, p, preview):
    box = layout.box()
    review = candidate_review.current(context)
    if review:
        _draw_review(box, context, review)
    elif inspection.visible():
        area = inspection.current_area()
        if not preview.protected_wrap and area and (area.contact_triangles or area.near_triangles):
            box.operator("efit.review_fit", text="Compare Corrections", icon="MOD_CLOTH").action = "START"
        _draw_diagnostics(box, context)
    else:
        if preview.correction_notice:
            _message(box, context, preview.correction_notice, "ERROR")
        box.prop(p, "inspection_max_gap")
        _message(box, context, "Set a gap limit for close-fitting fabric. Leave at zero for loose layers.")
        box.operator("efit.inspect_fit", text="Inspect Fit", icon="VIEWZOOM").action = "SHOW"
    if preview.protected_wrap:
        return
    if preview.touchup is not None:
        state = preview.touchup
        if state.corrections:
            box.label(text=f"Corrections in Preview: {len(state.corrections)}", icon="CHECKMARK")
            if len(state.history) in state.corrections:
                box.label(text="Verified when applied to Preview")
        row = box.row(align=True)
        row.operator("efit.touch_up", text="Undo Last", icon="LOOP_BACK").mode = "UNDO"
        row.operator("efit.touch_up", text="Reset All").mode = "RESET"
        _message(box, context, "Reset All clears corrections, brush edits and pins before whole-fit changes.")
    if not preview.can_touch_up:
        _message(box, context, "For Touch Up, cancel and choose Manual in a full Classic fit without protected groups or rings.")
        return
    box = layout.box()
    box.label(text="Touch Up", icon="BRUSH_DATA")
    box.prop(p, "touchup_radius")
    box.prop(p, "touchup_strength")
    box.operator_context = "INVOKE_DEFAULT"
    for pair in ((("MOVE", "Drag Patch"),), (("OUT", "Push Out"), ("IN", "Push In")), (("RELAX", "Relax"), ("RESTORE", "Restore")), (("PIN", "Pin"), ("UNPIN", "Unpin"))):
        row = box.row(align=True)
        for mode, label in pair:
            op = row.operator("efit.touch_up", text=label)
            op.mode, op.radius, op.strength = mode, p.touchup_radius, p.touchup_strength


def _draw_wrap(box, context, wrap):
    box.label(text="Protected Wrap · width", icon="LOCKED")
    for key, name in (("original", "No move"), ("classic", "Moved"), ("protected", "Held")):
        result = wrap[key]
        width = result["width_mm"]
        value = f"{width:.2f} mm" if width is not None else "Unknown"
        box.label(text=f"{name}: {value}", icon="CHECKMARK" if result["status"] == "VERIFIED" else "INFO")
    box.label(text=f"Rim held: {wrap['rim_count']} vertices")
    if wrap["fixed_count"]:
        _message(box, context, f"{wrap['fixed_group']}: {wrap['fixed_count']} fixed vertices. "
                 f"Classic would move them up to {wrap['classic']['fixed_max_mm']:.2f} mm.", "NONE")
    for item in wrap.get("attachments", ()):
        box.label(text=f"{item['accessory']} on {item['support']}", icon="LINKED")
        for key, name in (("start", "Start"), ("protected", "Wrap")):
            stage = item[key]
            box.label(text=f"{name}: {stage['displacement_mm']:.2f} mm · {stage['rotation_deg']:.2f}°")
        classic, held = item["classic"], item["protected"]
        for label, key in (("Tracking error", "tracking_error_mm"), ("Edge change", "shape_error_mm")):
            value = "<0.001" if held[key] < .001 else f"{held[key]:.3f}"
            _message(box, context, f"{label}: Classic {classic[key]:.3f} mm, attached {value} mm.", "NONE")
        box.label(text=f"Patch deviation: {held['support_error_mm']:.3f} mm")
    if (distance := wrap["protected"]["outside_max_mm"]) is not None:
        limit = f" / {wrap['outside_mm']:g}" if wrap["outside_mm"] else ""
        box.label(text=f"Outside: {distance:.2f}{limit} mm")
    _message(box, context, "Current pose only. Inspect layers and clearance before applying.", "INFO")


def _draw_placement(layout, context):
    result = opening_check.current(context)
    box = layout.box() if result else layout
    actions = box.column(align=True)
    actions.operator_context = "INVOKE_DEFAULT"
    actions.operator("efit.check_placement", icon="VIEWZOOM").action = "CHECK"
    actions.operator("efit.check_placement", text="Check Section").action = "SECTION"
    actions.operator("efit.check_placement", text="Suggest Wrist").action = "SUGGEST"
    if not result:
        return
    status = {"VERIFIED": "Section enclosed", "PLACEMENT_FAILED": "Placement issue", "SHAPE_FAILED": "Opening issue",
              "UNRESOLVED": "Unresolved", "STALE": "Out of date", "UNSUPPORTED": "Unsupported"}
    box.label(text=status[result["status"]], icon="INFO")
    _message(box, context, result["message"], "NONE")
    if "opening" in result:
        box.label(text=f"{result['opening']} → {result['target']}")
        _message(box, context, "Orange: rim · Teal: target · White: offset" if context.space_data.overlay.show_overlays
                 else "Enable Viewport Overlays to see the opening.", "NONE")
    if section := result.get("section"):
        box.label(text=f"Loop off plane: up to {section['max_deviation_mm']:.3f} mm")
    metrics = result.get("measurements", {})
    if "width_mm" in metrics:
        box.label(text=f"Width {metrics['width_mm']:.2f} · Diameter {metrics['diameter_mm']:.2f} mm")
        box.label(text=f"Axial {metrics['axial_mm']:.2f} · Across {metrics['transverse_mm']:.2f} mm")
        if metrics["tilt_deg"] is not None:
            box.label(text=f"Tilt {metrics['tilt_deg']:.1f}° · {result['sample']}")
        limits = result["requirements"]
        active = [f"{k} {limits[key]:g}{unit}" for key, k, unit in (
            ("minimum_mm", "Width ≥", " mm"), ("maximum_mm", "Diameter ≤", " mm"),
            ("tilt_deg", "Tilt ≤", "°"), ("station_mm", "Axial ≤", " mm")) if limits[key]]
        _message(box, context, " · ".join(active) if active else "Projection only. No size, tilt or station limits.", "NONE")
    row = box.row(align=True)
    if wrap := result.get("wrap"):
        _draw_wrap(box, context, wrap)
    elif outside := result.get("outside_move"):
        _message(box, context, f"Outside the starting move: up to {outside['max_mm']:.2f} mm from the start. Check layers and details.", "INFO")
    row.operator("efit.check_placement", text="Refresh", icon="FILE_REFRESH").action = "REFRESH"
    row.operator("efit.check_placement", text="Clear", icon="X").action = "CLEAR"
    if opening_move.available(context, result):
        actions = box.column(align=True)
        actions.operator_context = "INVOKE_DEFAULT"
        actions.operator("efit.position_opening", text="Review Opening Move", icon="ORIENTATION_VIEW").action = "REVIEW"
        if trial := opening_move.current(context):
            m = trial["after"]["measurements"]
            _message(box, context, f"Magenta: proposed rim · {trial['moved']} vertices · {trial['reach_mm']:g} mm reach", "NONE")
            box.label(text=f"Across {metrics['transverse_mm']:.2f} → {m['transverse_mm']:.2f} mm")
            box.label(text=f"Width {m['width_mm']:.2f} · Axial {m['axial_mm']:.2f} mm")
            if wrap := trial.get("wrap"):
                _draw_wrap(box, context, wrap)
            else:
                _message(box, context, "Show Fit wraps the whole garment. Check layers, details and clearance.", "INFO")
            row = box.column(align=True)
            row.operator_context = "INVOKE_DEFAULT"
            use = row.operator("efit.position_opening", text="Use Starting Move", icon="CHECKMARK")
            use.action, use.move_id = "USE", trial["move_id"]
            box.operator("efit.position_opening", text="Dismiss").action = "DISMISS"


def _full_tab(layout, p, context, live):
    in_preview = live is not None
    if in_preview:
        cloth, preview = live
        status = preview.status(cloth)
        _draw_preview_actions(layout, context, cloth, preview, status)
        if p.body_obj and p.clothing_obj:
            if not preview.showing_start and not status.error:
                attachment_check.draw_panel(layout, context, _message)
            _draw_placement(layout, context)
        if preview.protected_wrap:
            if not status.error:
                _draw_refine(layout, context, p, preview)
            return
        if status.shared or status.smoothing_conflict or (preview.showing_start and not preview.error):
            return
    else:
        _draw_setup(layout, p, context)
        if p.body_obj and p.clothing_obj:
            _draw_placement(layout, context)

    layout.separator()
    if not in_preview or preview.touchup is None:
        _section(layout, p, "show_fit_settings", _draw_fit_settings, p, in_preview)
        if in_preview and p.start_alignment in SLEEVE_MODES:
            layout.prop(p, "sleeve_fullness", slider=True)
    if in_preview:
        if not status.error:
            _draw_refine(layout, context, p, preview)
        if preview.touchup is not None:
            return
    _section(layout, p, "show_shape_preservation", _draw_adjustments, p, context, in_preview)
    _section(layout, p, "show_advanced", _draw_advanced, p, in_preview)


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
