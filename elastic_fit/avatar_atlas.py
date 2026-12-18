"""Pack static base colors without baking or replacing the fitted mesh."""

from contextlib import ExitStack
import csv
from dataclasses import dataclass
from math import isqrt
from uuid import uuid4

import bpy
from bpy.props import BoolVectorProperty, IntProperty, StringProperty
import numpy as np

from . import fit_session
from .avatar_materials import _require_editable, face_slots, remap_slots


_MIB = 1024 ** 2
_IMAGE_BUDGET = 1024 * _MIB
_CHUNK_ROWS = 64


@dataclass
class _Tile:
    material: bpy.types.Material
    shader_key: tuple
    texture: bpy.types.ShaderNodeTexImage | None
    corners: np.ndarray
    corner_uvs: np.ndarray  # Tile-local pixel offsets until normalized in place for UV0.
    start: tuple
    width: int
    height: int
    x: int = 0
    y: int = 0


def _used(mesh, faces):
    used = np.bincount(faces, minlength=len(mesh.materials))
    return list(dict.fromkeys(m for m, count in zip(mesh.materials, used) if m and count))


def _face_groups(mesh, faces, chosen):
    # Stable grouping keeps all corners of a polygon together, including when
    # the same material appears in multiple slots. Scan the mesh only once.
    group = {m: i for i, m in enumerate(chosen)}
    slots = np.array([group.get(m, len(chosen)) for m in mesh.materials], dtype=np.int32)
    groups = slots[faces]
    lengths = np.empty_like(faces)
    mesh.polygons.foreach_get('loop_total', lengths)
    boundaries = np.bincount(groups, minlength=len(chosen)).cumsum()
    ordered = lengths[np.argsort(groups, kind='stable')]
    corners = np.argsort(np.repeat(groups, lengths), kind='stable')
    face, corner = 0, 0
    for material, end in zip(chosen, boundaries):
        counts = ordered[face:end]
        stop = corner + counts.sum()
        yield material, counts, corners[corner:stop]
        face, corner = end, stop


def _choose(materials, names, checks):
    if names.strip():
        requested = set(next(csv.reader([names], skipinitialspace=True, strict=True)))
        missing = requested.difference(m.name for m in materials)
        if missing:
            raise ValueError(f"No faces use {sorted(missing)[0]!r}. Enter exact material names on the active mesh.")
        materials = [m for m in materials if m.name in requested]
    elif len(materials) <= len(checks):
        materials = [m for m, checked in zip(materials, checks) if checked]
    if not materials:
        raise ValueError("Choose at least one material that has faces on the active mesh.")
    if len({m.name for m in materials}) != len(materials):
        raise ValueError("Make materials with duplicate names local and give them distinct names.")
    return materials


def _source(socket, output):
    link = socket.links[0]
    if link.is_muted or not link.is_valid or link.from_node.mute or link.from_socket.name != output:
        raise ValueError(f"Connect {output} directly to {socket.name} without muted links or nodes.")
    return link.from_node


def _shader(material, mesh):
    tree = material.node_tree
    if not tree or (bpy.app.version < (5, 0, 0) and not material.use_nodes):
        raise ValueError("Enable nodes and use a Principled BSDF.")
    if material.animation_data or tree.animation_data:
        raise ValueError("Remove animation or drivers before creating a static atlas.")
    if any(n.type == 'OUTPUT_AOV' and not n.mute for n in tree.nodes):
        raise ValueError("Remove AOV outputs before creating an atlas.")
    outputs = [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL" and node.is_active_output]
    if len(outputs) != 1 or outputs[0].target != "ALL" or outputs[0].mute:
        raise ValueError("Use a single active Material Output for all render engines.")
    output = outputs[0]
    if not output.inputs['Surface'].is_linked or any(s.is_linked for s in output.inputs if s.name != 'Surface'):
        raise ValueError("Connect only the Surface input on Material Output.")
    shader = _source(output.inputs['Surface'], 'BSDF')
    if shader.type != 'BSDF_PRINCIPLED' or any(s.is_linked for s in shader.inputs if s.name not in {'Base Color', 'Alpha'}):
        raise ValueError("Use a Principled BSDF with only Base Color and optional Alpha textures.")

    color, alpha = shader.inputs['Base Color'], shader.inputs['Alpha']
    texture = _source(color, 'Color') if color.is_linked else None
    if alpha.is_linked and _source(alpha, 'Alpha') != texture:
        raise ValueError("Connect Alpha from the same image as Base Color.")
    if not texture:
        # Solid colors have no source UVs. Keep the shape of UV0, even if
        # another (possibly empty) map is active for rendering.
        uv = mesh.uv_layers[0] if mesh.uv_layers else None
    else:
        uv = next((layer for layer in mesh.uv_layers if layer.active_render), None)
        if texture.type != 'TEX_IMAGE' or texture.projection != 'FLAT' or texture.interpolation not in {'Linear', 'Closest'}:
            raise ValueError("Use a flat Image Texture with Linear or Closest filtering, directly connected to Base Color.")
        if texture.outputs['Alpha'].is_linked != alpha.is_linked:
            raise ValueError("Disconnect other uses of the image Alpha output.")
        image = texture.image
        if not image or image.source not in {'FILE', 'GENERATED'} or image.type not in {'IMAGE', 'UV_TEST'} or image.use_multiview:
            raise ValueError("Choose a single still image, not a sequence, movie or UDIM set.")
        if min(image.size) <= 0 or image.channels != 4:
            raise ValueError(f"Reload {image.name!r} as an RGB or RGBA image.")
        if image.alpha_mode not in {'STRAIGHT', 'NONE'} or image.colorspace_settings.name not in {'sRGB', 'Linear', 'Linear Rec.709', 'Non-Color'}:
            raise ValueError("Use straight or opaque alpha and an sRGB or linear RGB image.")
        vector = texture.inputs['Vector']
        if vector.is_linked:
            source = _source(vector, 'UV')
            if source.type == 'UVMAP' and not source.from_instancer:
                if source.uv_map:
                    uv = mesh.uv_layers.get(source.uv_map)
            elif source.type != 'TEX_COORD' or source.from_instancer:
                raise ValueError("Use mesh UVs without mapping nodes or instancer coordinates.")
        if uv is None:
            raise ValueError("Add the UV map used by this image to the active mesh.")

    # Share a material only when the remaining shader and render settings agree.
    defaults = tuple(s.default_value[:] if s.type in {'RGBA', 'VECTOR'} else s.default_value
                     for s in shader.inputs if s != color and not s.is_linked)
    settings = ('use_backface_culling', 'use_backface_culling_shadow', 'use_backface_culling_lightprobe_volume',
                'use_transparent_shadow', 'use_transparency_overlap', 'use_raytrace_refraction', 'refraction_depth',
                'alpha_threshold', 'pass_index', 'thickness_mode', 'use_thickness_from_shadow')
    settings += ('surface_render_method',) if hasattr(material, 'surface_render_method') else (
        'blend_method', 'shadow_method', 'show_transparent_back', 'use_screen_refraction', 'use_sss_translucency')
    cycles = getattr(material, 'cycles', None)
    key = (alpha.is_linked, texture.interpolation if texture else 'Linear', defaults,
           shader.distribution, shader.subsurface_method, tuple(getattr(material, field, None) for field in settings),
           getattr(cycles, 'emission_sampling', None), getattr(cycles, 'use_bump_map_correction', None))
    return key, texture, uv


def _uvs(layer):
    values = np.empty((len(layer.data), 2), dtype=np.float32)
    layer.data.foreach_get('uv', values.ravel())
    return values


def _tile(mesh, material, counts, corners, layers, padding):
    key, texture, uv = _shader(material, mesh)
    if uv:
        if uv.name not in layers:
            layers[uv.name] = _uvs(uv)
        corner_uvs = layers[uv.name][corners].astype(np.float64)
        if not np.isfinite(corner_uvs).all():
            raise ValueError("Repair non-finite UV coordinates.")
    if texture:
        if texture.extension in {'REPEAT', 'MIRROR'}:
            # Translate whole faces by a texture period, never wrap individual
            # corners. A face crossing a tile boundary still interpolates across it.
            starts = np.cumsum(counts) - counts
            period = 2 if texture.extension == 'MIRROR' else 1
            shifts = np.floor(np.minimum.reduceat(corner_uvs, starts, axis=0) / period) * period
            corner_uvs -= np.repeat(shifts, counts, axis=0)
        corner_uvs *= texture.image.size[:]
        low = np.floor(corner_uvs.min(axis=0))
        span = np.maximum(1, np.ceil(corner_uvs.max(axis=0)) - low)
        corner_uvs -= low
        start = tuple(map(int, low))
        width, height = map(int, span)
    else:
        # Do not collapse flat-colored faces to one UV point. Importers need
        # nondegenerate UV triangles to construct tangents.
        start, width, height = (0, 0), 1, 1
        if uv:
            corner_uvs -= corner_uvs.min(axis=0)
            corner_uvs /= max(1, corner_uvs.max())
        else:
            starts = np.cumsum(counts) - counts
            angle = (np.arange(len(corners)) - np.repeat(starts, counts)) * (2 * np.pi) / np.repeat(counts, counts)
            corner_uvs = 0.5 + 0.5 * np.column_stack((np.cos(angle), np.sin(angle)))
    return _Tile(material, key, texture, corners, corner_uvs, start, width + padding * 2, height + padding * 2)


def _pack(tiles, limit):
    ordered = sorted(tiles, key=lambda tile: (-tile.height, -tile.width))
    area = sum(tile.width * tile.height for tile in tiles)
    width = max(isqrt(area), max(tile.width for tile in tiles))
    # First-fit decreasing shelves. Try the full width before rejecting a tall pack.
    for bound in (width, limit):
        if bound > limit or area > limit * limit:
            break
        shelves = []
        height = 0
        for tile in ordered:
            for row in shelves:
                if row[0] + tile.width <= bound:
                    break
            else:
                row = [0, height]
                shelves.append(row)
                height += tile.height
            tile.x, tile.y = row
            row[0] += tile.width
        if height <= limit:
            return max(row[0] for row in shelves), height
    raise ValueError(f"The atlas does not fit within {limit} px. Increase Max Size, reduce padding or choose fewer materials.")


def _check_image_budget(tiles, size):
    # foreach_get requires a full float RGBA copy even for a tiny UV crop.
    # Only one source is live at a time. Allow for the float atlas, Blender's
    # byte image, and up to three float RGBA buffers of chunk scratch space.
    width, height = size
    largest_source = largest_chunk = 0
    for tile in tiles:
        if tile.texture:
            w, h = tile.texture.image.size
            largest_source = max(largest_source, w * h)
        largest_chunk = max(largest_chunk, tile.width * min(tile.height, _CHUNK_ROWS))
    estimate = 20 * width * height + 16 * largest_source + 48 * largest_chunk
    estimate += 32 * (width + height)  # Sampling indices and their temporaries.
    if estimate > _IMAGE_BUDGET:
        raise ValueError(
            f"Atlas image buffers need about {(estimate + _MIB - 1) // _MIB} MiB. "
            f"The limit is {_IMAGE_BUDGET // _MIB} MiB. Use smaller source images or choose fewer materials."
        )


def _indices(start, count, size, extension):
    if extension in {'REPEAT', 'MIRROR'}:
        period = size if extension == 'REPEAT' else 2 * size
        index = (np.arange(count) + start % period) % period
        return index if extension == 'REPEAT' else np.minimum(index, period - 1 - index)
    index = np.arange(count) + max(-count, min(start, size))
    return index.clip(0, size - 1)


def _fill(dest, tile, padding):
    texture = tile.texture
    if texture:
        image = texture.image
        w, h = image.size
        src = np.empty((h, w, 4), dtype=np.float32)
        image.pixels.foreach_get(src.ravel())
        x0, y0 = (value - padding for value in tile.start)
        xs = _indices(x0, tile.width, w, texture.extension)
        ys = _indices(y0, tile.height, h, texture.extension)
        # Bound the advanced-indexing temporary even for large source images.
        for i in range(0, tile.height, _CHUNK_ROWS):
            dest[i:i + _CHUNK_ROWS] = src[ys[i:i + _CHUNK_ROWS, None], xs]
        del src
        # Non-Color ignores unused alpha, but the straight-alpha sRGB atlas
        # multiplies RGB by it when the shader reads only Color.
        if image.alpha_mode == 'NONE' or (image.colorspace_settings.name == 'Non-Color' and not tile.shader_key[0]):
            dest[:, :, 3] = 1
        if texture.extension == 'CLIP':
            dest[:max(0, -y0)] = dest[max(0, h - y0):] = 0
            dest[:, :max(0, -x0)] = dest[:, max(0, w - x0):] = 0
        linear = image.is_float or image.colorspace_settings.name != 'sRGB'
    else:
        shader = tile.material.node_tree.get_output_node('ALL').inputs['Surface'].links[0].from_node
        dest[:, :, :3] = shader.inputs['Base Color'].default_value[:3]
        dest[:, :, 3] = 1
        linear = True
    if linear:
        if not (dest.min() >= 0 and dest.max() <= 1):
            raise ValueError(f"{tile.material.name}: convert HDR or invalid colors to the 0 to 1 range first.")
        for i in range(0, tile.height, _CHUNK_ROWS):
            rgb = dest[i:i + _CHUNK_ROWS, :, :3]
            rgb[:] = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)


def _image(tiles, padding, size, rollback):
    width, height = size
    rgba = np.zeros((height, width, 4), dtype=np.float32)
    for tile in tiles:
        _fill(rgba[tile.y:tile.y + tile.height, tile.x:tile.x + tile.width], tile, padding)
    name = f"ECF_Atlas_{uuid4().hex[:12]}.png"
    image = bpy.data.images.new(name, width, height, alpha=True)
    rollback.callback(bpy.data.images.remove, image)
    image.pixels.foreach_set(rgba.ravel())
    del rgba
    image.update()
    image.pack()
    if not image.packed_file:
        raise ValueError("Blender could not pack the atlas image.")
    # A generated image has no source path. Give exporters a unique PNG name
    # and keep both Blender's unpack path and the image path in sync.
    image.filepath_raw = '//' + name
    image.packed_files[0].filepath = image.filepath_raw
    return image


def _material(tile, image, explicit_uv, rollback):
    material = tile.material.copy()
    rollback.callback(bpy.data.materials.remove, material)
    material.name = "ECF Atlas"
    material.use_fake_user = False
    tree = material.node_tree
    output = tree.get_output_node('ALL')
    shader = output.inputs['Surface'].links[0].from_node
    for node in list(tree.nodes):
        if node not in (output, shader):
            tree.nodes.remove(node)
    texture = tree.nodes.new('ShaderNodeTexImage')
    texture.location = shader.location.x - 360, shader.location.y
    texture.image = image
    texture.extension = 'EXTEND'
    texture.interpolation = tile.shader_key[1]
    # Exporters can multiply the linked texture by the otherwise unused tint.
    shader.inputs['Base Color'].default_value = (1, 1, 1, 1)
    material.diffuse_color = (1, 1, 1, 1)
    tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
    if tile.shader_key[0]:
        shader.inputs['Alpha'].default_value = 1
        tree.links.new(texture.outputs['Alpha'], shader.inputs['Alpha'])
    if explicit_uv:
        uv = tree.nodes.new('ShaderNodeUVMap')
        uv.location = texture.location.x - 220, texture.location.y
        uv.uv_map = explicit_uv
        tree.links.new(uv.outputs['UV'], texture.inputs['Vector'])
    return material


def _create(obj, names, checks, padding, limit):
    mesh = obj.data
    _require_editable((obj,))
    if any(slot.link != 'DATA' for slot in obj.material_slots):
        raise ValueError("Link material slots to the mesh data before creating an atlas.")
    for mod in obj.modifiers:
        if (mod.type in {'UV_WARP', 'UV_PROJECT', 'NODES', 'DATA_TRANSFER', 'SOLIDIFY', 'MIRROR', 'ARRAY', 'BEVEL', 'BOOLEAN'}
                or getattr(mod, 'material_offset', 0)):
            raise ValueError(f"Apply or remove {mod.name!r} first. It can change UVs or material assignments.")
    faces = face_slots(mesh)
    chosen = _choose(_used(mesh, faces), names, checks)
    if faces.max() >= len(mesh.materials):
        raise ValueError("Assign valid material slots to all faces first.")
    layers, tiles = {}, {}
    for material, counts, corners in _face_groups(mesh, faces, chosen):
        try:
            tiles[material] = _tile(mesh, material, counts, corners, layers, padding)
        except ValueError as exc:
            raise ValueError(f"{material.name}: {exc}") from exc
    size = _pack(tiles.values(), limit)
    _check_image_budget(tiles.values(), size)
    # Most game importers read UV0. Keep every other map and every unchosen
    # corner unchanged, even when the source shader reads a named second map.
    target = mesh.uv_layers[0] if mesh.uv_layers else None
    if target:
        original = layers[target.name] if target.name in layers else _uvs(target)
        remapped = original.copy()
    else:
        remapped = np.zeros((len(mesh.loops), 2), dtype=np.float32)
    for tile in tiles.values():
        tile.corner_uvs += tile.x + padding, tile.y + padding
        tile.corner_uvs /= size
        remapped[tile.corners] = tile.corner_uvs
    with ExitStack() as rollback:
        image = _image(tiles.values(), padding, size, rollback)
        slots, groups = [], {}
        indices = np.empty(len(mesh.materials), dtype=np.int32)
        for index, material in enumerate(mesh.materials):
            tile = tiles.get(material)
            if not tile:
                indices[index] = len(slots)
                slots.append(material)
            else:
                if tile.shader_key not in groups:
                    groups[tile.shader_key] = len(slots)
                    explicit_uv = target.name if target and not target.active_render else None
                    slots.append(_material(tile, image, explicit_uv, rollback))
                indices[index] = groups[tile.shader_key]
        rollback.callback(mesh.update)
        if target:
            rollback.callback(target.data.foreach_set, 'uv', original.ravel())
        else:
            target = mesh.uv_layers.new(do_init=False)
            rollback.callback(mesh.uv_layers.remove, target)
        target.data.foreach_set('uv', remapped.ravel())
        remap_slots(obj, slots, indices, faces, rollback)
        mesh.update()
        rollback.pop_all()
    return f"Packed {len(chosen)} materials into {image.name} ({size[0]} x {size[1]}). Used {len(groups)} atlas material(s)."


class EFIT_OT_create_atlas(bpy.types.Operator):
    bl_idname = 'efit.create_atlas'
    bl_label = "Create Texture Atlas"
    bl_description = "Pack chosen base colors into a PNG and remap their faces on the active mesh's first UV map"
    bl_options = {'UNDO'}

    materials: StringProperty(name="Materials", description="Comma-separated material names. Use double quotes around names that contain commas. Leave blank for all used materials", options={'SKIP_SAVE'})
    selected: BoolVectorProperty(size=32, default=(True,) * 32, options={'HIDDEN', 'SKIP_SAVE'})
    padding: IntProperty(name="Padding (px)", description="Extra pixels around each texture to reduce bleeding", default=4, min=1, max=64)
    max_size: IntProperty(name="Max Size (px)", description="Maximum width and height. Textures keep their pixel density", default=8192, min=16, max=16384)

    @classmethod
    def poll(cls, context):
        if fit_session.has_live_preview():
            cls.poll_message_set("Apply or cancel Preview before creating an atlas.")
            return False
        obj = context.active_object
        if context.mode != 'OBJECT' or not obj or obj.type != 'MESH':
            cls.poll_message_set("Select a mesh in Object Mode.")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=440)

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        layout.label(text=f"{obj.name}: remap chosen faces on the first UV map")
        materials = _used(obj.data, face_slots(obj.data))
        if not materials:
            layout.label(text="Assign a material to the mesh first.", icon='ERROR')
        elif len(materials) <= len(self.selected) and not self.materials:
            grid = layout.grid_flow(columns=2, align=True)
            for index, material in enumerate(materials):
                grid.prop(self, 'selected', index=index, text=material.name)
        else:
            layout.label(text="Enter names separated by commas. Leave blank for all.")
            layout.prop(self, 'materials')
        layout.prop(self, 'padding')
        layout.prop(self, 'max_size')
        layout.label(text="Uses solid colors or direct Principled image textures.")
        layout.label(text="Different shader settings keep separate materials.")

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}
        try:
            message = _create(context.active_object, self.materials, self.selected, self.padding, self.max_size)
        except (ValueError, RuntimeError, csv.Error) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        except MemoryError:
            self.report({'ERROR'}, "Not enough memory for this atlas. Choose fewer materials or smaller textures.")
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


CLASSES = (EFIT_OT_create_atlas,)


def draw(layout):
    layout.label(text="Atlas uses the active mesh.", icon="IMAGE_DATA")
    layout.operator(EFIT_OT_create_atlas.bl_idname)
