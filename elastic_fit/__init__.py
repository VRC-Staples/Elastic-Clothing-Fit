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
    "blender": (3, 2, 0),
    "location": "View3D > Sidebar > .Staples. ECF",
    "description": "Elastic, UV-safe clothing fitting with live preview and per-region offset control",
    "category": "3D View",
}

import bpy
from bpy.props import PointerProperty

from .properties import EFitDetailGroup, EFitExclusiveGroup, EFitOffsetGroup, EFitProximityGroup, EFitProperties, EFitAddonPreferences
from .adjustments import EFIT_OT_add_adjustment


from .operators import (
    EFIT_OT_fit,
    EFIT_OT_preview_apply,
    EFIT_OT_preview_cancel,
    EFIT_OT_remove,
    EFIT_OT_reset_defaults,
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
    fit_session.retire()
    _collapse_all_panels()


@bpy.app.handlers.persistent
def _efit_retire_preview_after_undo(_):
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
    EFIT_OT_fit,
    EFIT_OT_preview_apply,
    EFIT_OT_preview_cancel,
    EFIT_OT_remove,
    EFIT_OT_reset_defaults,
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
    EFIT_OT_corrective,
    SVRC_PT_elastic_fit,
)


def _efit_start_mcp_server():
    """Start the optional Blender MCP server once after add-on registration.

    Reuse the shared server or look for a compatible module. If neither is
    available, do nothing. Returning None removes the timer.
    """
    try:
        server = getattr(bpy.types, "blendermcp_server", None)
        if server is None:
            try:
                import addon_utils

                for mod in addon_utils.modules():
                    if getattr(mod, "bl_info", {}).get("name", "").lower().startswith("blender mcp"):
                        BlenderMCPServer = getattr(mod, "BlenderMCPServer", None)
                        if BlenderMCPServer:
                            bpy.types.blendermcp_server = BlenderMCPServer(port=9876)
                            server = bpy.types.blendermcp_server
                            break
            except Exception:
                pass

        if server is None:
            return None

        if not server.running:
            server.start()
            for scene in bpy.data.scenes:
                if hasattr(scene, "blendermcp_server_running"):
                    scene.blendermcp_server_running = True

    except Exception as e:
        print(f"[ECF] MCP server auto-start skipped: {e}")

    return None


_MIN_BLENDER = (3, 2, 0)


def register():
    if bpy.app.version < _MIN_BLENDER:
        ver = ".".join(str(x) for x in _MIN_BLENDER)
        raise RuntimeError(f".Staples. Elastic Clothing Fit requires Blender {ver} or later (running {bpy.app.version_string}). Please upgrade Blender.")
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

    bpy.app.timers.register(_efit_start_mcp_server, first_interval=0.5)


def unregister():
    updater.shutdown()
    if bpy.app.timers.is_registered(_efit_start_mcp_server):
        bpy.app.timers.unregister(_efit_start_mcp_server)
    if _efit_session_cleanup_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_efit_session_cleanup_on_load)
    bpy.app.handlers.undo_post.remove(_efit_retire_preview_after_undo)
    bpy.app.handlers.redo_post.remove(_efit_retire_preview_after_undo)
    fit_session.unregister()
    deps.shutdown()
    del bpy.types.Scene.efit_props
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
