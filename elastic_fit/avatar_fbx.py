"""Avatar FBX import and export presets."""

from contextlib import ExitStack
import os
from pathlib import Path
import tempfile

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper
import numpy as np

from .avatar_mesh import _AvatarOperation


def _fbx_path(filepath):
    if not filepath:
        raise ValueError("Choose an FBX file.")
    path = Path(bpy.path.abspath(filepath))
    if path.suffix.lower() != ".fbx":
        raise ValueError("Use a file name that ends in .fbx.")
    return path


def _correct_legacy_timing(action, fps_base):
    # The Python FBX importer converts seconds to frames with integer fps,
    # not fps / fps_base. Our zero animation offset keeps frame zero fixed.
    if hasattr(action, "layers"):
        curves = (curve for layer in action.layers for strip in layer.strips
                  for bag in strip.channelbags for curve in bag.fcurves)
    else:
        curves = action.fcurves
    for curve in curves:
        keys = curve.keyframe_points
        if not keys:
            continue
        coords = np.empty(2 * len(keys), dtype=np.float32)
        keys.foreach_get("co", coords)
        coords[::2] /= fps_base
        keys.foreach_set("co", coords)
        curve.update()


def _import_fbx(context, importer, path, options, *, legacy=False):
    # Blender's importer links objects itself. A cancelled import can already
    # have changed selection and linked part of the model. Limit cleanup to
    # new objects in the destination and the new data those objects owned.
    collection = context.collection
    existing = set(bpy.data.objects)
    stores = {"MESH": bpy.data.meshes, "ARMATURE": bpy.data.armatures, "LIGHT": bpy.data.lights,
              "CAMERA": bpy.data.cameras, "CURVE": bpy.data.curves}
    previous = {kind: set(store) for kind, store in stores.items()}
    with ExitStack() as rollback:
        rollback.callback(setattr, context.view_layer.objects, "active", context.active_object)
        for obj in context.selected_objects:
            rollback.callback(obj.select_set, True)

        @rollback.callback
        def remove_partial_import():
            if context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            for obj in context.selected_objects:
                obj.select_set(False)
            for obj in set(collection.all_objects) - existing:
                kind, data = obj.type, obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                if kind in stores and data not in previous[kind] and not data.users:
                    stores[kind].remove(data)

        # The legacy importer sets the scene rate before validating the
        # file, even when the caller requested no animation.
        render = context.scene.render
        rate = render.fps, render.fps_base
        prior_actions = set(bpy.data.actions) if legacy and options.get("use_anim") else None
        finished = False
        try:
            if "FINISHED" not in importer(**options):
                raise ValueError(f"Blender could not import {path.name}. Choose a binary FBX file.")
            if prior_actions is not None and render.fps_base != 1.0:
                for action in bpy.data.actions:
                    if action not in prior_actions:
                        _correct_legacy_timing(action, render.fps_base)
            finished = True
        finally:
            if not finished or not options.get("use_anim"):
                if (render.fps, render.fps_base) != rate:
                    render.fps, render.fps_base = rate
        rollback.pop_all()


class EFIT_OT_import_avatar_fbx(_AvatarOperation, Operator, ImportHelper):
    bl_idname = "efit.import_avatar_fbx"
    bl_label = "Import Avatar FBX"
    bl_description = "Import an FBX with custom normals and original bone axes, with or without animation"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".fbx"
    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})
    preset: EnumProperty(
        name="Preset",
        items=(
            ("AVATAR", "Avatar", "Import the model without animation"),
            ("ANIMATED", "Animated Avatar", "Import the model and its animation"),
        ),
    )
    ignore_leaf_bones: BoolProperty(
        name="Ignore Leaf Bones",
        description="Skip terminal bones that mark the ends of bone chains",
    )

    def run(self, context):
        path = _fbx_path(self.filepath)
        if not path.is_file():
            raise ValueError(f"Choose an existing FBX file: {path}")
        collection = context.collection
        if collection is None or collection.library or collection.override_library:
            raise ValueError("Choose a local collection for the avatar.")
        if any(collection in scene.collection.children_recursive for scene in bpy.data.scenes if scene != context.scene):
            raise ValueError("Choose an import collection that belongs only to this scene.")

        options = dict(
            filepath=str(path), use_anim=self.preset == "ANIMATED", ignore_leaf_bones=self.ignore_leaf_bones,
            use_custom_normals=True, use_custom_props=False, anim_offset=0.0,
        )
        # The native importer and Blender's older bundled FBX importer have
        # different option sets. Some versions ship both.
        native = "fbx_import" in dir(bpy.ops.wm)
        if native:
            importer = bpy.ops.wm.fbx_import
        elif "fbx" in dir(bpy.ops.import_scene):
            importer = bpy.ops.import_scene.fbx
            options.update(automatic_bone_orientation=False, use_image_search=False, bake_space_transform=False)
        else:
            raise ValueError("Enable Blender's FBX importer first.")
        if "mtl_name_collision_mode" in importer.get_rna_type().properties:
            options["mtl_name_collision_mode"] = "MAKE_UNIQUE"
        _import_fbx(context, importer, path, options, legacy=not native)
        return f"Imported {path.name}."


def _require_texture_sources(objects, embed):
    # The exporter can report success with a broken link or empty image data.
    materials = {slot.material for obj in objects if obj.type == "MESH" for slot in obj.material_slots}
    media = {}
    for material in materials:
        if not material or not material.node_tree:
            continue
        for node in material.node_tree.nodes:
            if node.type != "TEX_IMAGE" or not node.image or not any(output.is_linked for output in node.outputs):
                continue
            image = node.image
            if embed:
                # COPY uses only the basename. Blender writes just one
                # payload per media path, even for different packed images.
                basename = bpy.path.basename(image.filepath)
                previous = media.setdefault(os.path.normcase(basename), image)
                if previous != image and (previous.packed_file or image.packed_file or previous.filepath != image.filepath):
                    raise ValueError(f"'{previous.name}' and '{image.name}' both use '{basename}'. Give the textures different file names.")
                if image.packed_file:
                    continue
            # For unpacked images the exporter opens the path relative to the
            # current blend file, not the library that owns the image.
            if embed and image.library and (image.filepath.startswith("//") or not os.path.isabs(image.filepath)):
                raise ValueError(f"'{image.name}' uses a library-relative path. Pack it in the library or use an absolute path before embedding.")
            if not os.path.isfile(bpy.path.abspath(image.filepath, library=image.library)):
                if image.packed_file:
                    raise ValueError(f"'{image.name}' has no external file. Turn on Embed Textures or save the image to disk.")
                raise ValueError(f"Save or locate '{image.name}' before export.")


class EFIT_OT_export_avatar_fbx(_AvatarOperation, Operator, ExportHelper):
    bl_idname = "efit.export_avatar_fbx"
    bl_label = "Export Avatar FBX"
    bl_description = "Export selected meshes and armatures with shape keys, without extra leaf bones or animation"

    filename_ext = ".fbx"
    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})
    check_existing: BoolProperty(default=False, options={"HIDDEN"})
    embed_textures: BoolProperty(
        name="Embed Textures",
        description="Include packed or saved image textures that Blender's FBX exporter supports",
    )

    def run(self, context):
        path = _fbx_path(self.filepath)
        if os.path.lexists(path):
            raise ValueError(f"{path.name} already exists. Choose a new file name.")
        if not path.parent.is_dir():
            raise ValueError(f"Choose an existing export folder: {path.parent}")
        objects = context.selected_objects
        if not any(obj.type in {"MESH", "ARMATURE"} for obj in objects):
            raise ValueError("Select the meshes and armatures to export.")
        if "fbx" not in dir(bpy.ops.export_scene):
            raise ValueError("Enable Blender's FBX exporter first.")
        _require_texture_sources(objects, self.embed_textures)

        # Preserve relative texture paths. Publish only a complete export and
        # never replace a file that appeared while Blender was writing it.
        fd, staged = tempfile.mkstemp(dir=path.parent, suffix=".fbx")
        os.close(fd)
        try:
            result = bpy.ops.export_scene.fbx(
                filepath=staged, check_existing=False, use_selection=True, object_types={"MESH", "ARMATURE"},
                apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
                use_mesh_modifiers=False, add_leaf_bones=False, bake_anim=False, use_custom_props=False,
                path_mode="COPY" if self.embed_textures else "RELATIVE", embed_textures=self.embed_textures,
            )
            if "FINISHED" not in result or not os.path.getsize(staged):
                raise ValueError(f"Blender could not export {path.name}. Check the selected meshes and armatures.")
            if os.name == "nt":
                os.rename(staged, path)  # Windows refuses an existing destination.
            else:
                os.link(staged, path)
        finally:
            Path(staged).unlink(missing_ok=True)
        return f"Exported {path.name}."


CLASSES = (EFIT_OT_import_avatar_fbx, EFIT_OT_export_avatar_fbx)


def draw(layout):
    row = layout.row(align=True)
    row.operator("efit.import_avatar_fbx", text="Import FBX")
    row.operator("efit.export_avatar_fbx", text="Export FBX")
