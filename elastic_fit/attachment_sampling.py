"""Evaluate simple keyed motion on disposable objects, never by scrubbing the working scene."""

from contextlib import ExitStack, contextmanager
from math import floor

import bpy
import numpy as np

from . import geometry
from .constraints import pose_rows_match


_sampling = None


def temporary(scene):
    return scene == _sampling


def schedule(frames, subdivisions):
    if (not isinstance(frames, (tuple, list)) or not frames or len(frames) > 64
            or any(type(f) is not int or not -1048574 <= f <= 1048574 for f in frames)
            or any(a >= b for a, b in zip(frames, frames[1:]))):
        raise ValueError('Choose increasing whole frames in Blender’s frame range.')
    if type(subdivisions) is not int or not 0 <= subdivisions <= 8:
        raise ValueError('Choose 0 to 8 intermediate samples per interval.')
    step = subdivisions + 1
    if (len(frames) - 1) * step >= 64:
        raise ValueError('Choose at most 64 samples, including subdivisions.')
    return [a + (b - a) * i / step for a, b in zip(frames, frames[1:]) for i in range(step)] + [frames[-1]]


def sources(cloth, body):
    # An unremapped dependency would silently read the source scene at a different time.
    objects = dict.fromkeys((cloth, body))
    for mesh in (cloth, body):
        if mesh.data.is_editmode or any(m.type != 'ARMATURE' or not m.object for m in mesh.modifiers):
            raise ValueError('Only meshes in Object Mode with Armature modifiers or no modifiers can be sampled.')
        for m in mesh.modifiers:
            if not m.show_viewport or m.object.data.pose_position != 'POSE':
                raise ValueError('Enable the Armature modifier and switch the rig to Pose Position before sampling.')
            if m.vertex_group and mesh.vertex_groups.get(m.vertex_group) is None:
                raise ValueError('Restore the missing Armature mask group before sampling.')
            if m.use_bone_envelopes or not m.use_vertex_groups:
                raise ValueError('Use vertex-group skinning without envelopes to check attachment weights.')
            objects[m.object] = None
    for obj in tuple(objects):
        parent = obj.parent
        while parent:
            if parent.type not in {'EMPTY', 'ARMATURE'}:
                raise ValueError('Only armature and empty parents can be sampled.')
            objects[parent] = None
            parent = parent.parent
    for obj in objects:
        anim = obj.animation_data
        keys = getattr(obj.data, 'shape_keys', None)
        if (obj.constraints or (obj.pose and any(b.constraints for b in obj.pose.bones))
                or (anim and (anim.drivers or anim.nla_tracks)) or (obj.data and obj.data.animation_data)
                or (keys and keys.animation_data) or (obj.type == 'ARMATURE' and obj.data.is_editmode)):
            raise ValueError('Cannot isolate constraints, drivers, NLA, animated data or an edited rig. Check a simple keyed copy.')
        if anim and anim.action:
            for layer in anim.action.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        if any(fc.data_path.startswith('modifiers[') for fc in bag.fcurves):
                            raise ValueError('Animated modifier settings cannot establish a fixed attachment mapping.')
    return tuple(objects)


def evaluated(cloth, body, graph):
    garment = cloth.evaluated_get(graph)
    if not pose_rows_match(garment):
        raise ValueError('Cannot map evaluated hardware to its source rows.')
    return (*geometry.world_geometry(garment), *geometry.body_geometry(body.evaluated_get(graph)))


@contextmanager
def isolated(context, objects, reference):
    global _sampling
    source = context.scene
    if _sampling is not None:
        raise ValueError('An attachment check is already running.')
    if source.render.frame_map_old != source.render.frame_map_new:
        raise ValueError('Time-remapped scenes need a separate check.')
    with ExitStack() as cleanup:
        scene = bpy.data.scenes.new('ECF Motion Check')
        cleanup.callback(bpy.data.scenes.remove, scene)
        scene.render.fps = source.render.fps
        scene.render.fps_base = source.render.fps_base
        copies = {}
        for obj in objects:
            copy = copies[obj] = obj.copy()
            cleanup.callback(bpy.data.objects.remove, copy, do_unlink=True)
            scene.collection.objects.link(copy)
        for obj, copy in copies.items():
            if obj.parent:
                copy.parent = copies[obj.parent]
            for mod in copy.modifiers:
                if mod.type == 'ARMATURE':
                    mod.object = copies[mod.object]
        cloth, body = (copies[obj] for obj in objects[:2])

        def sample(frame):
            integer = floor(frame)
            scene.frame_set(integer, subframe=frame - integer)
            graph = scene.view_layers[0].depsgraph
            # Blender can split a negative time towards zero, not floor().
            # Compare the evaluated time, including the signed subframe.
            if not graph or scene.frame_current_final != float(np.float32(frame)):
                raise ValueError(f'Cannot verify sample {frame:g} (Blender time: {scene.frame_current_final:g}).')
            return evaluated(cloth, body, graph)

        _sampling = scene
        try:
            if reference is not None:
                actual = sample(source.frame_current + source.frame_subframe)
                if not all(np.array_equal(a, b) for a, b in zip(reference, actual)):
                    raise ValueError('The isolated rig differs from the current fit. Check unkeyed changes and rig dependencies.')
            yield sample
        finally:
            _sampling = None
