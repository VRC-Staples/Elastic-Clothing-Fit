# operators.py
# All Blender operators for Elastic Clothing Fit.
# Temporary preparation geometry lives in pipeline.py.

import bpy
from bpy.props import IntProperty
from bpy.types import Operator

from . import deps, fit_session, state
from . import updater
from .state import (
    EFIT_PREFIX,
    _has_blockers,
    _save_uvs, _restore_uvs,
)
from .properties import _resolve_vg_name
from .preview import _efit_preview_update, _sync_preview_modifiers
from .pipeline import prepare_fit


class EFIT_OT_fit(Operator):
    bl_idname = "efit.fit"
    bl_label = "Fit Clothing"
    bl_description = "Fit the clothing to the body with a smooth, elastic result"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        if (p.clothing_obj is None
                or p.body_obj is None
                or p.clothing_obj == p.body_obj
                or fit_session.has_live_preview()):
            return False
        if p.fit_mode == 'EXCLUSIVE':
            cloth = p.clothing_obj
            has_valid = any(
                _resolve_vg_name(eg.group_name) and cloth.vertex_groups.get(_resolve_vg_name(eg.group_name))
                for eg in p.exclusive_groups
            )
            if not has_valid:
                cls.poll_message_set(
                    "Add at least one vertex group to 'Groups to Fit' "
                    "(under Advanced Settings) before fitting."
                )
                return False
        return True

    def execute(self, context):
        p     = context.scene.efit_props
        cloth = p.clothing_obj
        body  = p.body_obj

        # Expand the relevant settings panels so the user can review what was applied.
        p.show_advanced      = True
        p.show_fit_settings  = True

        # -- Validation --
        if not cloth or cloth.type != 'MESH':
            self.report({'ERROR'}, "Select a valid clothing mesh.")
            return {'CANCELLED'}
        if not body or body.type != 'MESH':
            self.report({'ERROR'}, "Select a valid body mesh.")
            return {'CANCELLED'}
        if cloth == body:
            self.report({'ERROR'}, "Clothing and body must be different objects.")
            return {'CANCELLED'}
        if cloth.name not in context.view_layer.objects:
            self.report({'ERROR'},
                        f"'{cloth.name}' is not in the active View Layer. "
                        "Check that its collection is not excluded.")
            return {'CANCELLED'}
        if body.name not in context.view_layer.objects:
            self.report({'ERROR'},
                        f"'{body.name}' is not in the active View Layer. "
                        "Check that its collection is not excluded.")
            return {'CANCELLED'}

        has_sk, blocker_mods = _has_blockers(cloth)
        if has_sk:
            self.report({'ERROR'},
                        "Clothing has shape keys. Use 'Clear Blockers' to remove them first.")
            return {'CANCELLED'}
        if blocker_mods:
            self.report({'ERROR'},
                        f"Clothing has unapplied modifiers: {', '.join(blocker_mods)}. "
                        "Use 'Clear Blockers' to remove them first.")
            return {'CANCELLED'}

        if p.fit_mode == 'EXCLUSIVE':
            valid_groups = [eg for eg in p.exclusive_groups
                            if _resolve_vg_name(eg.group_name) and cloth.vertex_groups.get(_resolve_vg_name(eg.group_name))]
            if not valid_groups:
                self.report({'ERROR'},
                            "Exclusive Vertex Group Fit requires at least one group in the "
                            "'Groups to Fit' list. Add a vertex group under Advanced Settings.")
                return {'CANCELLED'}

        if context.active_object and context.active_object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        if p.cleanup:
            # Fitting starts from current coordinates, without restoring a prior fit.
            for m in [m for m in cloth.modifiers if m.name.startswith(EFIT_PREFIX)]:
                cloth.modifiers.remove(m)
        saved_uvs = _save_uvs(cloth.data) if p.preserve_uvs else None

        try:
            preparation = prepare_fit(context, cloth, body, p)
        except Exception as exc:
            self.report({'ERROR'}, f"Could not prepare fit: {exc}")
            return {'CANCELLED'}
        for warning in preparation.warnings:
            self.report({'WARNING'}, warning)
        prepared = preparation.prepared
        preserve_name = preparation.preserve_name
        has_preserve = bool(preserve_name)
        weights = state._get_proximity_weights(cloth, p, prepared, initial_fit=True)
        coordinates = prepared.evaluate(
            p, proximity_weights=weights, initial_fit=True,
            batch_tree=deps.BatchKDTree if deps.PYKDTREE_AVAILABLE else None)
        fit_session.save_originals(cloth, prepared.originals)
        cloth.data.vertices.foreach_set('co', coordinates.ravel())
        cloth.data.update()
        if saved_uvs:
            _restore_uvs(cloth.data, saved_uvs)

        # Reselect clothing.
        bpy.ops.object.select_all(action='DESELECT')
        cloth.select_set(True)
        context.view_layer.objects.active = cloth

        # Add live preview modifiers so smoothing is visible immediately.
        _sync_preview_modifiers(cloth, p, has_preserve, preserve_name)
        fit_session.begin(context, cloth, prepared, preserve_name=preserve_name, saved_uvs=saved_uvs)

        self.report({'INFO'},
                    f"Preview ready. Adjust sliders, then Apply or Cancel. "
                    f"({preparation.actual_tris:,} tris, {preparation.subdiv_levels} subdivision levels)")
        return {'FINISHED'}


class EFIT_OT_preview_apply(Operator):
    """Accept the current preview and finalize the fit."""
    bl_idname      = "efit.preview_apply"
    bl_label       = "Apply Fit"
    bl_description = "Accept the current fit and finalize it"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return fit_session.current(context) is not None

    def execute(self, context):
        if not fit_session.apply(context):
            self.report({'WARNING'}, "No preview to apply.")
            return {'CANCELLED'}
        self.report({'INFO'}, "Fit applied.")
        return {'FINISHED'}


class EFIT_OT_preview_cancel(Operator):
    """Cancel the preview and restore the clothing to its original shape."""
    bl_idname      = "efit.preview_cancel"
    bl_label       = "Cancel Fit"
    bl_description = "Throw away the current fit and restore the original clothing shape"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return fit_session.current(context) is not None

    def execute(self, context):
        if not fit_session.cancel(context):
            self.report({'WARNING'}, "No preview to cancel.")
            return {'CANCELLED'}
        self.report({'INFO'}, "Fit cancelled. Clothing restored.")
        return {'FINISHED'}


class EFIT_OT_remove(Operator):
    """Remove all fit data from the clothing."""
    bl_idname      = "efit.remove"
    bl_label       = "Remove Fit"
    bl_description = "Remove all fit data and restore the clothing to its original shape"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return fit_session.has_originals(context.scene.efit_props.clothing_obj)

    def execute(self, context):
        cloth = context.scene.efit_props.clothing_obj
        try:
            if not fit_session.remove(cloth):
                self.report({'WARNING'}, "No saved fit to remove.")
                return {'CANCELLED'}
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        self.report({'INFO'}, "Fit removed.")
        return {'FINISHED'}


class EFIT_OT_clear_blockers(Operator):
    """Remove shape keys and unapplied modifiers from the clothing."""
    bl_idname      = "efit.clear_blockers"
    bl_label       = "Clear Blockers"
    bl_description = "Remove shape keys and extra modifiers from the clothing so it can be fitted"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        p = context.scene.efit_props
        return p.clothing_obj is not None and p.clothing_obj.type == 'MESH'

    def execute(self, context):
        cloth = context.scene.efit_props.clothing_obj
        if not cloth or cloth.type != 'MESH':
            self.report({'ERROR'}, "Select a valid clothing mesh first.")
            return {'CANCELLED'}

        if context.active_object and context.active_object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        removed = []

        # Remove all shape keys via the operator (handles Basis key correctly).
        if cloth.data.shape_keys:
            count = len(cloth.data.shape_keys.key_blocks)
            bpy.ops.object.select_all(action='DESELECT')
            cloth.select_set(True)
            context.view_layer.objects.active = cloth
            bpy.ops.object.shape_key_remove(all=True)
            removed.append(f"{count} shape keys")

        # Remove non-EFit, non-armature modifiers.
        non_efit = [m for m in cloth.modifiers
                    if not m.name.startswith(EFIT_PREFIX) and m.type != 'ARMATURE']
        for m in non_efit:
            cloth.modifiers.remove(m)
        if non_efit:
            removed.append(f"{len(non_efit)} modifiers")

        if removed:
            self.report({'INFO'}, f"Removed: {', '.join(removed)}")
        else:
            self.report({'INFO'}, "Nothing to remove.")
        return {'FINISHED'}


class EFIT_OT_reset_defaults(Operator):
    """Reset all Elastic Fit sliders to their default values."""
    bl_idname      = "efit.reset_defaults"
    bl_label       = "Reset Defaults"
    bl_description = "Reset all settings back to their defaults"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        # Disabled during an active preview so slider resets cannot mutate
        # mid-preview state and race with _efit_preview_update.
        return not fit_session.has_live_preview()

    def execute(self, context):
        p = context.scene.efit_props
        for prop_name in (
            'fit_mode', 'use_exclusive_mode', 'ui_tab',
            'fit_amount', 'offset', 'proxy_triangles', 'preserve_uvs', 'use_proxy_hull',
            'smooth_factor', 'smooth_iterations',
            'post_laplacian', 'laplacian_factor', 'laplacian_iterations',
            'follow_strength', 'cleanup',
            'disp_smooth_passes', 'disp_smooth_threshold',
            'disp_smooth_min', 'disp_smooth_max', 'follow_neighbors',
            'use_proximity_falloff', 'proximity_mode',
            'proximity_start', 'proximity_end', 'proximity_curve',
            'use_proximity_group_tuning',
            'show_fit_settings', 'show_shape_preservation', 'show_preserve_group',
            'show_displacement_smoothing',
            'show_offset_fine_tuning', 'show_misc',
        ):
            p.property_unset(prop_name)
        _efit_preview_update(context)
        self.report({'INFO'}, "All sliders reset to defaults.")
        return {'FINISHED'}


class EFIT_OT_offset_group_add(Operator):
    """Add a new vertex group offset entry."""
    bl_idname      = "efit.offset_group_add"
    bl_label       = "Add Offset Group"
    bl_description = "Add a vertex group to adjust its offset separately"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        # Disabled during an active preview so the offset group list cannot
        # change mid-fit and cause stale weight lookups.
        return not fit_session.has_live_preview()

    def execute(self, context):
        item           = context.scene.efit_props.offset_groups.add()
        item.influence = 100
        return {'FINISHED'}


class EFIT_OT_offset_group_remove(Operator):
    """Remove the offset group entry at the given list index."""
    bl_idname      = "efit.offset_group_remove"
    bl_label       = "Remove Offset Group"
    bl_description = "Remove this offset group entry"
    bl_options     = {'REGISTER', 'UNDO'}

    index: IntProperty()

    def execute(self, context):
        groups = context.scene.efit_props.offset_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
            _efit_preview_update(context)
        return {'FINISHED'}


class EFIT_OT_proximity_group_add(Operator):
    """Add a new per-group proximity falloff entry."""
    bl_idname      = "efit.proximity_group_add"
    bl_label       = "Add Proximity Group"
    bl_description = "Add a vertex group with its own proximity falloff"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        # Disabled during an active preview so the proximity group list cannot
        # change mid-fit and cause stale weight lookups.
        return not fit_session.has_live_preview()

    def execute(self, context):
        context.scene.efit_props.proximity_groups.add()
        return {'FINISHED'}


class EFIT_OT_proximity_group_remove(Operator):
    """Remove the proximity group entry at the given list index."""
    bl_idname      = "efit.proximity_group_remove"
    bl_label       = "Remove Proximity Group"
    bl_description = "Remove this proximity falloff entry"
    bl_options     = {'REGISTER', 'UNDO'}

    index: IntProperty()

    def execute(self, context):
        groups = context.scene.efit_props.proximity_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
            _efit_preview_update(context)
        return {'FINISHED'}


class EFIT_OT_exclusive_group_add(Operator):
    """Add a vertex group to the Exclusive Vertex Group Fit list."""
    bl_idname      = "efit.exclusive_group_add"
    bl_label       = "Add Exclusive Group"
    bl_description = "Add a vertex group to the exclusive fit list"
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        # Disabled during an active preview so the list cannot change mid-fit.
        return not fit_session.has_live_preview()

    def execute(self, context):
        context.scene.efit_props.exclusive_groups.add()
        return {'FINISHED'}


class EFIT_OT_exclusive_group_remove(Operator):
    """Remove a vertex group entry from the Exclusive Vertex Group Fit list."""
    bl_idname      = "efit.exclusive_group_remove"
    bl_label       = "Remove Exclusive Group"
    bl_description = "Remove this group from the exclusive fit list"
    bl_options     = {'REGISTER', 'UNDO'}

    index: IntProperty()

    @classmethod
    def poll(cls, context):
        return not fit_session.has_live_preview()

    def execute(self, context):
        groups = context.scene.efit_props.exclusive_groups
        if 0 <= self.index < len(groups):
            groups.remove(self.index)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Update operators
# ---------------------------------------------------------------------------

class EFIT_OT_check_update(Operator):
    """Check GitHub for a newer release of Elastic Clothing Fit."""
    bl_idname      = "efit.check_update"
    bl_label       = "Check for Updates"
    bl_description = "Check online for a newer version of the addon"
    bl_options     = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        # Grey out during an active preview so a network call cannot start mid-fit.
        return not fit_session.has_live_preview()

    def execute(self, context):
        updater.check_for_update()
        return {'FINISHED'}


class EFIT_OT_download_update(Operator):
    """Download the latest release zip in the background."""
    bl_idname      = "efit.download_update"
    bl_label       = "Download Update"
    bl_description = "Download the update in the background"
    bl_options     = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return updater.can_download()

    def execute(self, context):
        updater.download_and_prepare()
        return {'FINISHED'}


class EFIT_OT_install_restart(Operator):
    """Write the install startup script and relaunch Blender."""
    bl_idname      = "efit.install_restart"
    bl_label       = "Restart and Install"
    bl_description = "Save your work (if selected), install the update, and restart Blender"
    bl_options     = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return updater.can_install()

    def execute(self, context):
        p = context.scene.efit_props
        if p.update_save_file and bpy.data.filepath and bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        reopen = bpy.data.filepath if (bpy.data.filepath and p.update_reopen_file) else ''
        updater.install_and_restart(reopen_filepath=reopen)
        return {'FINISHED'}



