# ============================================================================
#  Elastic Clothing Fit - Blender Add-on
# ============================================================================
#
#  Elastic, UV-safe clothing fitting with live preview and per-region offset control.
#
#  Copyright (C) 2026 .Staples.
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# ============================================================================

bl_info = {
    "name": ".Staples. Elastic Clothing Fit",
    "author": ".Staples.",
    "version": (1, 1, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar > .Staples. ECF",
    "description": "Elastic, UV-safe clothing fitting with live preview and per-region offset control",
    "category": "3D View",
}

import bpy

# An older Blender can fail while defining properties, before register runs.
if bpy.app.version < bl_info["blender"]:
    minimum = ".".join(map(str, bl_info["blender"]))
    raise RuntimeError(
        f"Elastic Clothing Fit requires Blender {minimum} or later. You have {bpy.app.version_string}. "
        "For Blender 3.2 through 5.1, use the legacy release: "
        "https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6"
    )

from bpy.props import PointerProperty

from .properties import EFitDetailGroup, EFitExclusiveGroup, EFitOffsetGroup, EFitProximityGroup, EFitProperties, EFitAddonPreferences
from .adjustments import EFIT_OT_add_adjustment
from .inspection import EFIT_OT_inspect_fit
from .wrap_review import EFIT_OT_compare_wrap
from .wrap_strengths import EFIT_OT_compare_strengths
from . import opening_check, opening_move
from .candidate_review import EFIT_OT_review_fit
from .candidate_apply import EFIT_OT_apply_correction
from .touchup import EFIT_OT_touch_up


from .operators import (
    EFIT_OT_fit,
    EFIT_OT_preview_apply,
    EFIT_OT_preview_cancel,
    EFIT_OT_remove,
    EFIT_OT_reset_defaults,
    EFIT_OT_working_copy,
    EFIT_OT_clear_blockers,
    EFIT_OT_detail_group_add,
    EFIT_OT_detail_group_remove,
    EFIT_OT_offset_group_add,
    EFIT_OT_offset_group_remove,
    EFIT_OT_proximity_group_add,
    EFIT_OT_proximity_group_remove,
    EFIT_OT_exclusive_group_add,
    EFIT_OT_exclusive_group_remove,
    EFIT_OT_check_update,
    EFIT_OT_download_update,
    EFIT_OT_install_restart,
)
from .armature_ops import (
    EFIT_OT_armature_display,
    EFIT_OT_merge_armatures,
)
from .mesh_ops import (
    EFIT_OT_mesh_split,
    EFIT_OT_mesh_join,
)
from .pose_check import EFIT_OT_check_pose, EFIT_OT_corrective
from . import attachment_check, binding_review
from .panels import SVRC_PT_elastic_fit
from . import updater
from . import deps
from . import fit_session
from . import avatar_tools


_PANEL_TOGGLES = (
    "show_fit_settings",
    "show_shape_preservation",
    "show_preserve_group",
    "show_proximity_falloff",
    "show_displacement_smoothing",
    "show_offset_fine_tuning",
    "show_misc",
    "show_armature_display",
    "show_merge_armatures",
    "show_mesh_split",
    "show_mesh_join",
    "show_mesh_cleanup",
    "show_avatar_repair",
    "show_pose_tools",
    "show_bone_tools",
    "show_face_tools",
    "show_material_tools",
    "show_constraint_groups",
    "show_advanced",
)


def _collapse_all_panels():
    for scene in bpy.data.scenes:
        p = scene.efit_props
        for attr in _PANEL_TOGGLES:
            setattr(p, attr, False)


@bpy.app.handlers.persistent
def _efit_session_cleanup_on_load(_):
    attachment_check.clear()
    opening_check.clear()
    fit_session.retire()
    _collapse_all_panels()


@bpy.app.handlers.persistent
def _efit_retire_preview_after_undo(_):
    attachment_check.clear()
    opening_check.clear()
    fit_session.retire()


# Registration order matters: PropertyGroups used as CollectionProperty types
# must be registered before the PropertyGroup that holds them.
_classes = (
    EFitAddonPreferences,
    EFitProximityGroup,
    EFitExclusiveGroup,
    EFitOffsetGroup,
    EFitDetailGroup,
    EFitProperties,
    EFIT_OT_add_adjustment,
    EFIT_OT_inspect_fit,
    EFIT_OT_compare_wrap,
    EFIT_OT_compare_strengths,
    opening_check.EFIT_OT_check_placement,
    opening_move.EFitOpeningAttachment,
    opening_move.EFIT_OT_position_opening,
    EFIT_OT_review_fit,
    EFIT_OT_apply_correction,
    EFIT_OT_touch_up,
    EFIT_OT_fit,
    EFIT_OT_preview_apply,
    EFIT_OT_preview_cancel,
    EFIT_OT_remove,
    EFIT_OT_reset_defaults,
    EFIT_OT_working_copy,
    EFIT_OT_clear_blockers,
    EFIT_OT_detail_group_add,
    EFIT_OT_detail_group_remove,
    EFIT_OT_offset_group_add,
    EFIT_OT_offset_group_remove,
    EFIT_OT_proximity_group_add,
    EFIT_OT_proximity_group_remove,
    EFIT_OT_exclusive_group_add,
    EFIT_OT_exclusive_group_remove,
    EFIT_OT_check_update,
    EFIT_OT_download_update,
    EFIT_OT_install_restart,
    EFIT_OT_armature_display,
    EFIT_OT_merge_armatures,
    EFIT_OT_mesh_split,
    EFIT_OT_mesh_join,
    *avatar_tools.CLASSES,
    EFIT_OT_check_pose,
    attachment_check.EFIT_OT_check_attachments,
    binding_review.EFIT_OT_compare_bindings,
    binding_review.EFIT_OT_create_binding_copy,
    EFIT_OT_corrective,
    SVRC_PT_elastic_fit,
)


def register():
    from . import _meta

    _meta.ADDON_VERSION = tuple(bl_info["version"])

    deps.attempt_import()

    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.efit_props = PointerProperty(type=EFitProperties)
    fit_session.register()
    bpy.app.handlers.load_post.append(_efit_session_cleanup_on_load)
    bpy.app.handlers.undo_post.append(_efit_retire_preview_after_undo)
    bpy.app.handlers.redo_post.append(_efit_retire_preview_after_undo)

    updater.activate()
    updater.check_for_update()

    from . import panels as _panels

    _panels._refresh_nightly_content()
    addon = bpy.context.preferences.addons.get(__package__)
    _panels._cached_developer_mode = bool(addon and addon.preferences.developer_mode)


def unregister():
    attachment_check.clear()
    opening_check.clear()
    updater.shutdown()
    if _efit_session_cleanup_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_efit_session_cleanup_on_load)
    bpy.app.handlers.undo_post.remove(_efit_retire_preview_after_undo)
    bpy.app.handlers.redo_post.remove(_efit_retire_preview_after_undo)
    fit_session.unregister()
    deps.shutdown()
    del bpy.types.Scene.efit_props
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
