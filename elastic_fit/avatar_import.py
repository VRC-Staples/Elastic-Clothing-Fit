"""Import avatar models without editing the destination scene during parsing."""

from contextlib import ExitStack
from pathlib import Path

import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper

from . import _avatar_files, _avatar_mmd, fit_session
from .avatar_mesh import _AvatarOperation


EXTENSIONS = ('.pmx', '.pmd', '.glb', '.gltf', '.vrm', '.obj', '.smd')


def _native(path):
    if path.suffix.lower() == '.obj':
        if 'obj_import' not in dir(bpy.ops.wm):
            raise ValueError('Use a version of Blender with the built-in OBJ importer.')
        _avatar_files.check_obj(path)
        importer = bpy.ops.wm.obj_import
        options = dict(import_vertex_groups=True, mtl_name_collision_mode='MAKE_UNIQUE')
    else:
        if 'gltf' not in dir(bpy.ops.import_scene):
            raise ValueError("Enable Blender's glTF importer first.")
        importer = bpy.ops.import_scene.gltf
        options = dict(import_pack_images=False, disable_bone_shape=True, import_scene_as_collection=False, import_scene_extras=False)
    properties = importer.get_rna_type().properties
    options = {key: value for key, value in options.items() if key in properties}
    with ExitStack() as resources:
        source = path if path.suffix.lower() == '.obj' else resources.enter_context(_avatar_files.gltf_path(path))
        if 'FINISHED' not in importer(filepath=str(source), **options):
            raise ValueError(f'Blender could not import {path.name}.')
    return 'Imported glTF geometry without VRM runtime settings.' if path.suffix.lower() == '.vrm' else ''


def _destination(context):
    if context.mode != 'OBJECT' or fit_session.has_live_preview():
        raise ValueError('Apply or cancel Preview and switch to Object Mode first.')
    if not context.window or context.window.scene != context.scene or context.window.view_layer != context.view_layer:
        raise ValueError('Import into the current scene and view layer.')
    collection = context.collection
    # The master layer reports is_visible=False even in an unrestricted scene.
    if (not collection or collection.library or collection.override_library or collection.hide_select
            or (collection != context.scene.collection and not context.view_layer.active_layer_collection.is_visible)):
        raise ValueError('Choose a visible, selectable local collection for the avatar.')
    if any(collection in scene.collection.children_recursive for scene in bpy.data.scenes if scene != context.scene):
        raise ValueError('Choose an import collection that belongs only to this scene.')
    return collection


def _stage(context, path, destination):
    # Native importers can create collections, change scene extras or start
    # editing a rig before they fail. Give them a private scene and view layer.
    window, scene, layer = context.window, context.scene, context.view_layer
    with ExitStack() as cleanup:
        scratch = bpy.data.scenes.new('Avatar Import')
        cleanup.callback(bpy.data.scenes.remove, scratch)
        scratch.render.fps = scene.render.fps
        scratch.render.fps_base = scene.render.fps_base
        # A scene-only context override leaves active_object and the Edit
        # Mode operator bound to the original window's selected rig.
        cleanup.callback(setattr, window, 'view_layer', layer)
        cleanup.callback(setattr, window, 'scene', scene)
        window.scene = scratch
        try:
            if path.suffix.lower() in ('.pmx', '.pmd'):
                note = _avatar_mmd.build(context, path)
            elif path.suffix.lower() == '.smd':
                from .avatar_source import import_smd

                note = import_smd(context, path) or ''
            else:
                note = _native(path)
        finally:
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
        objects = list(scratch.objects)
        active = max((obj for obj in objects if obj.type == 'MESH' and obj.data.polygons),
                     key=lambda obj: len(obj.data.polygons), default=None)
        if active is None:
            raise ValueError(f'{path.name} contains no avatar mesh with faces.')
        for obj in scratch.collection.objects:
            destination.objects.link(obj)
        for child in scratch.collection.children:
            destination.children.link(child)
        return objects, active, note


def _pack_images(images):
    for image in images:
        if image.source != 'FILE' or image.packed_file:
            continue
        if not Path(bpy.path.abspath(image.filepath)).is_file():
            raise ValueError(f'Could not find {image.name} in the archive.')
        image.pack()
        if not image.packed_file:
            raise ValueError(f'Blender could not pack {image.name}.')


def _track_import_data(rollback):
    # Run after object cleanup. Meshes release materials, which in turn
    # release images and actions. Leave pre-existing or shared data alone.
    stores = ('meshes', 'armatures', 'curves', 'lights', 'cameras',
              'materials', 'node_groups', 'actions', 'textures', 'images')
    before = {name: set(getattr(bpy.data, name)) for name in stores}

    @rollback.callback
    def remove_orphans():
        for name, old in before.items():
            store = getattr(bpy.data, name)
            for item in set(store) - old:
                if item.users <= int(item.use_fake_user):
                    store.remove(item, do_unlink=True)

    return before


def _import(context, path, destination, pack):
    data = bpy.data
    old_objects, old_collections = set(data.objects), set(data.collections)
    previous, selected = context.active_object, list(context.selected_objects)
    with ExitStack() as rollback:
        before = _track_import_data(rollback)

        @rollback.callback
        def remove_partial():
            for obj in set(data.objects) - old_objects:
                data.objects.remove(obj, do_unlink=True)
            for collection in set(data.collections) - old_collections:
                data.collections.remove(collection, do_unlink=True)
            for obj in selected:
                obj.select_set(True)
            context.view_layer.objects.active = previous

        objects, active, note = _stage(context, path, destination)
        if pack:
            _pack_images(set(data.images) - before['images'])
        context.view_layer.update()
        for obj in selected:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        context.view_layer.objects.active = active
        if not active.select_get():
            raise ValueError('Choose a selectable collection for the avatar.')
        rollback.pop_all()
    return f'Imported {path.name}. {note}'.rstrip()


def import_model(context, path, *, pack=False):
    """Import a standalone or extracted model and return its operator message."""
    destination = _destination(context)
    if path.suffix.lower() not in EXTENSIONS:
        raise ValueError('Choose a PMX, PMD, GLB, glTF, VRM, OBJ or SMD file.')
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= _avatar_files._MAX_BYTES:
            raise ValueError('Choose a nonempty model file no larger than 256 MiB.')
        return _import(context, path.resolve(), destination, pack)
    except (OSError, TypeError, OverflowError) as exc:
        raise ValueError(f'Could not import {path.name}: {exc}') from exc


class EFIT_OT_import_avatar(_AvatarOperation, Operator, ImportHelper):
    bl_idname = 'efit.import_avatar'
    bl_label = 'Import Avatar'
    bl_description = 'Import PMX, PMD, glTF, GLB, VRM, OBJ or SMD. VRM uses glTF geometry without runtime settings'
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(default=';'.join('*' + suffix for suffix in EXTENSIONS), options={'HIDDEN'})

    def run(self, context):
        if not self.filepath:
            raise ValueError('Choose an avatar file.')
        return import_model(context, Path(bpy.path.abspath(self.filepath)))


CLASSES = (EFIT_OT_import_avatar,)


def draw(layout):
    layout.operator('efit.import_avatar', text='Import Avatar Model', icon='IMPORT')
