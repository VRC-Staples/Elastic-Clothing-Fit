"""Material and texture tools for the selected meshes."""

from contextlib import ExitStack
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator
import numpy as np

from . import fit_session, saved_fit
from .avatar_mesh import faces_to_flip, flip_faces


class _SelectedMeshes:
    @classmethod
    def poll(cls, context):
        if fit_session.has_live_preview():
            cls.poll_message_set("Apply or cancel Preview first.")
        elif context.mode != "OBJECT" or not any(obj.type == "MESH" for obj in context.selected_objects):
            cls.poll_message_set("Select meshes in Object Mode.")
        else:
            return True
        return False

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        if not self.poll(context):
            return {"CANCELLED"}
        meshes = [obj for obj in context.selected_objects if obj.type == "MESH"]
        meshes.sort(key=lambda obj: (obj != context.active_object, obj.name))
        try:
            message = self.run(meshes)
        except (ValueError, OSError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, message)
        return {"FINISHED"}


def _require_editable(meshes):
    for obj in meshes:
        if any(owner.library or owner.override_library for owner in (obj, obj.data)):
            raise ValueError(f"Make {obj.name} and its mesh local before editing materials.")
        if len(bpy.data.scenes) > 1 and len(obj.users_scene) > 1:
            raise ValueError(f"Make a separate copy of {obj.name} in this scene before editing materials.")
        if obj.data.users - obj.data.use_fake_user > 1:
            raise ValueError(f"Make the mesh on {obj.name} single-user first.")


def _materials(meshes):
    return dict.fromkeys(slot.material for obj in meshes for slot in obj.material_slots if slot.material)


def _copy_material(material, rollback):
    if material.library or material.override_library or material.animation_data or material.node_tree.animation_data:
        raise ValueError(f"Make {material.name} local and remove its animation before editing it.")
    copy = material.copy()
    rollback.callback(bpy.data.materials.remove, copy)
    return copy


def _assign_copies(meshes, replacements, rollback):
    for obj in meshes:
        for slot in obj.material_slots:
            if slot.material in replacements and slot.material != replacements[slot.material]:
                rollback.callback(setattr, slot, "material", slot.material)
                slot.material = replacements[slot.material]


def _source(socket):
    if socket.is_linked:
        link = socket.links[0]
        if link.is_valid and not link.is_muted and not link.from_node.mute:
            return link.from_socket
    return None


def _repair_plan(material, connect_texture, alpha_mode):
    tree = material.node_tree
    if not tree or (bpy.app.version < (5, 0, 0) and not material.use_nodes):
        return None
    outputs = [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL" and node.is_active_output]
    if len(outputs) != 1:
        return None
    surface = _source(outputs[0].inputs["Surface"])
    if not surface or surface.node.type != "BSDF_PRINCIPLED":
        return None
    shader = surface.node
    base = shader.inputs["Base Color"]
    alpha = shader.inputs["Alpha"]
    source = _source(base)
    texture = None
    if source and source.node.type == "TEX_IMAGE" and source == source.node.outputs["Color"] and source.node.image:
        texture = source.node
    elif connect_texture and not base.is_linked:
        candidates = [node for node in tree.nodes if node.type == "TEX_IMAGE" and node.image
                      and not node.mute and not node.outputs["Color"].is_linked]
        if len(candidates) == 1:
            texture = candidates[0]
    color_link = texture is not None and not base.is_linked
    alpha_link = alpha_mode == "TEXTURE" and texture is not None and not alpha.is_linked
    opaque = alpha_mode == "OPAQUE"
    use_alpha = alpha_mode == "TEXTURE" and (alpha_link or alpha.is_linked or alpha.default_value < 1)
    blend = None
    if not hasattr(material, "surface_render_method"):
        if opaque and material.blend_method != "OPAQUE":
            blend = "OPAQUE"
        elif use_alpha and material.blend_method == "OPAQUE":
            blend = "HASHED"
    if not (color_link or alpha_link or blend or (opaque and (alpha.is_linked or alpha.default_value != 1))):
        return None
    return shader.name, texture.name if texture else None, color_link, alpha_link, opaque, blend


def _repair_material(material, plan):
    shader_name, texture_name, color_link, alpha_link, opaque, blend = plan
    tree = material.node_tree
    inputs = tree.nodes[shader_name].inputs
    if color_link:
        tree.links.new(tree.nodes[texture_name].outputs["Color"], inputs["Base Color"])
    if alpha_link:
        tree.links.new(tree.nodes[texture_name].outputs["Alpha"], inputs["Alpha"])
    if opaque:
        for link in inputs["Alpha"].links:
            tree.links.remove(link)
        inputs["Alpha"].default_value = 1
    if blend:
        material.blend_method = blend


def _inward_faces(obj):
    if saved_fit.can_restore(obj) or obj.data.has_custom_normals:
        raise ValueError(f"{obj.name} has a Saved fit or custom normals. Turn off Recalculate Normals.")
    return [face.index for face in faces_to_flip(obj.data)]


class EFIT_OT_repair_materials(_SelectedMeshes, Operator):
    bl_idname = "efit.repair_materials"
    bl_label = "Repair Materials and Shading"
    bl_description = "Repair direct Principled shaders on material copies and adjust shading on the selected meshes"
    bl_options = {"REGISTER", "UNDO"}

    connect_texture: BoolProperty(
        name="Connect Base Color", default=True,
        description="Connect a single unused image color output to an empty Base Color input",
    )
    alpha_mode: EnumProperty(
        name="Alpha", default="TEXTURE",
        items=(
            ("KEEP", "Keep", "Keep existing transparency"),
            ("TEXTURE", "Use Texture", "Connect the base image to an empty Alpha input and keep existing links"),
            ("OPAQUE", "Make Opaque", "Disconnect Alpha and set it to one"),
        ),
    )
    shading: EnumProperty(
        name="Shading", default="SMOOTH",
        items=(("KEEP", "Keep", "Leave face shading unchanged"), ("SMOOTH", "Smooth", "Shade all faces smooth"),
               ("FLAT", "Flat", "Shade all faces flat")),
    )
    recalculate_normals: BoolProperty(
        name="Recalculate Normals", default=False,
        description="Orient faces consistently toward the outside. Leave this off for open panels or custom normals",
    )

    def run(self, meshes):
        _require_editable(meshes)
        plans = {}
        if self.connect_texture or self.alpha_mode != "KEEP":
            for material in _materials(meshes):
                plan = _repair_plan(material, self.connect_texture, self.alpha_mode)
                if plan:
                    plans[material] = plan
        flips = {obj: _inward_faces(obj) for obj in meshes} if self.recalculate_normals else {}
        if not plans and self.shading == "KEEP" and not any(flips.values()):
            raise ValueError("No changes found. Use a direct Principled shader or choose a shading change.")
        with ExitStack() as rollback:
            copies = {}
            for material, plan in plans.items():
                copies[material] = _copy_material(material, rollback)
                _repair_material(copies[material], plan)
            _assign_copies(meshes, copies, rollback)
            for obj in meshes:
                if not flips.get(obj) and self.shading == "KEEP":
                    continue
                mesh = obj.data
                rollback.callback(mesh.update)
                if flips.get(obj):
                    flip_faces(mesh, flips[obj], rollback)
                if self.shading != "KEEP":
                    previous = np.empty(len(mesh.polygons), dtype=bool)
                    mesh.polygons.foreach_get("use_smooth", previous)
                    rollback.callback(mesh.polygons.foreach_set, "use_smooth", previous)
                    mesh.polygons.foreach_set("use_smooth", np.full(len(mesh.polygons), self.shading == "SMOOTH"))
                mesh.update()
            rollback.pop_all()
        return f"Repaired {len(plans)} material(s). Flipped {sum(map(len, flips.values()))} face(s)."


# Only compare nodes whose settings are scalars, sockets and the explicitly
# handled image/mapping data. In particular, do not guess at scripts or groups.
_SIMPLE_NODES = {
    "BSDF_PRINCIPLED", "BSDF_DIFFUSE", "BSDF_TRANSPARENT", "OUTPUT_MATERIAL", "EMISSION",
    "MIX_SHADER", "ADD_SHADER", "MIX_RGB", "MIX", "RGB", "VALUE", "TEX_IMAGE", "TEX_COORD",
    "UVMAP", "MAPPING", "NORMAL_MAP", "BUMP", "MATH", "VECT_MATH", "SEPRGB", "COMBRGB",
    "SEPARATE_COLOR", "COMBINE_COLOR", "INVERT", "GAMMA", "HUE_SAT", "BRIGHTCONTRAST",
}


def _settings(block, ignore=()):
    values = []
    for prop in block.bl_rna.properties:
        key = prop.identifier
        if prop.is_readonly or key in ignore or prop.type in {"POINTER", "COLLECTION"}:
            continue
        value = getattr(block, key)
        if getattr(prop, "is_array", False):
            value = np.asarray(value).tobytes()
        elif isinstance(value, set):
            value = frozenset(value)
        values.append(value)
    return tuple(values)


def _socket_key(socket):
    value = getattr(socket, "default_value", None)
    if socket.type in {"RGBA", "VECTOR", "ROTATION"}:
        value = tuple(value)
    return socket.identifier, socket.bl_idname, socket.enabled, value


def _material_key(material):
    tree = material.node_tree
    if (material.library or material.override_library or material.animation_data or material.grease_pencil
            or material.asset_data or any(key != "cycles" for key in material.keys())):
        return None
    settings = _settings(material, {"name", "tag", "use_fake_user", "use_extra_user", "paint_active_slot", "paint_clone_slot"})
    cycles = _settings(material.cycles) if hasattr(material, "cycles") else None
    common = settings, cycles, _settings(material.lineart)
    if not tree:
        return common
    if tree.animation_data or tree.keys():
        return None
    nodes = []
    sockets = {}
    for index, node in enumerate(tree.nodes):
        if node.type not in _SIMPLE_NODES or node.mute or node.keys():
            return None
        extra = None
        if node.type == "TEX_IMAGE":
            if node.color_mapping.use_color_ramp or (node.image and (node.image.is_multiview or node.image.type == "MULTILAYER")):
                return None
            extra = node.image, _settings(node.image_user), _settings(node.texture_mapping), _settings(node.color_mapping)
        elif node.type == "TEX_COORD":
            extra = node.object
        for group in (node.inputs, node.outputs):
            for port, socket in enumerate(group):
                if socket.is_multi_input:
                    return None
                sockets[socket] = (index, port)
        nodes.append((node.bl_idname, _settings(node, bpy.types.ShaderNode.bl_rna.properties), extra,
                      tuple(map(_socket_key, node.inputs)), tuple(map(_socket_key, node.outputs))))
    links = []
    for link in tree.links:
        if link.is_muted or not link.is_valid:
            return None
        links.append((sockets[link.from_socket], sockets[link.to_socket]))
    return common, tuple(nodes), tuple(sorted(links))


def face_slots(mesh):
    faces = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", faces)
    return faces


def _write_slots(obj, materials, faces, active):
    mesh = obj.data
    mesh.materials.clear()
    for material in materials:
        mesh.materials.append(material)
    mesh.polygons.foreach_set("material_index", faces)
    obj.active_material_index = active


def remap_slots(obj, materials, indices, faces, rollback):
    """Apply a many-to-one slot map without losing face or active assignments."""
    active = obj.active_material_index
    rollback.callback(_write_slots, obj, obj.data.materials[:], faces, active)
    _write_slots(obj, materials, indices[faces], int(indices[active]))


def _slot_plan(obj, canonical):
    if any(slot.link != "DATA" for slot in obj.material_slots):
        raise ValueError(f"Set the material slots on {obj.name} to Data first.")
    first = {}
    indices = []
    slots = []
    changes = 0
    for original in obj.data.materials:
        material = canonical.get(original, original)
        if material in canonical and material in first:
            changes += 1
        else:
            first[material] = len(slots)
            slots.append(material)
            changes += material != original
        indices.append(first[material])
    if not changes:
        return None
    if obj.data.animation_data or any(m.type == "NODES" for m in obj.modifiers):
        raise ValueError(f"Apply Geometry Nodes or remove mesh animation on {obj.name} before combining materials.")
    if len(slots) == len(indices):
        return slots, None, None, changes
    if any(hasattr(mod, "material_offset") or hasattr(mod, "material") for mod in obj.modifiers):
        raise ValueError(f"Apply the modifier that uses material slots on {obj.name} first.")
    faces = face_slots(obj.data)
    if faces.size and (faces.min() < 0 or faces.max() >= len(indices)):
        raise ValueError(f"Assign valid face materials on {obj.name} first.")
    return slots, np.asarray(indices, dtype=np.int32), faces, changes


class EFIT_OT_combine_materials(_SelectedMeshes, Operator):
    bl_idname = "efit.combine_materials"
    bl_label = "Combine Equivalent Materials"
    bl_description = "Reuse matching materials from the active mesh first. Keep originals outside the selection"
    bl_options = {"REGISTER", "UNDO"}

    def draw(self, context):
        self.layout.label(text="Share matching materials across selected meshes.")
        self.layout.label(text="Remove duplicate slots and keep face assignments.")
        self.layout.label(text="Skip animated materials and complex node graphs.")

    def run(self, meshes):
        _require_editable(meshes)
        seen = {}
        canonical = {}
        for material in _materials(meshes):
            key = _material_key(material)
            if key is not None:
                canonical[material] = seen.setdefault(key, material)
        plans = {obj: plan for obj in meshes if (plan := _slot_plan(obj, canonical))}
        if not plans:
            raise ValueError("No equivalent materials found. Select meshes with matching simple shaders and images.")
        changes = 0
        with ExitStack() as rollback:
            for obj, (slots, indices, faces, count) in plans.items():
                mesh = obj.data
                rollback.callback(mesh.update)
                if indices is None:
                    _assign_copies((obj,), canonical, rollback)
                else:
                    remap_slots(obj, slots, indices, faces, rollback)
                mesh.update()
                changes += count
            rollback.pop_all()
        return f"Combined {changes} material slot(s) on {len(plans)} mesh(es)."


def _image_nodes(tree, seen):
    if not tree or tree in seen:
        return
    seen.add(tree)
    for node in tree.nodes:
        if node.type == "TEX_IMAGE" and node.image:
            yield node
        elif node.type == "GROUP":
            yield from _image_nodes(node.node_tree, seen)


def _png_sources(meshes, relink):
    sources = {}
    materials = {}
    for material in _materials(meshes):
        for node in _image_nodes(material.node_tree, set()):
            if relink and node.id_data != material.node_tree:
                raise ValueError(f"{material.name} uses an image in a node group. Turn off Relink Materials to export only.")
            materials[material] = None
            image = node.image
            if image in sources:
                continue
            if image.source not in {"FILE", "GENERATED"} or image.type == "MULTILAYER" or image.is_multiview:
                raise ValueError(f"{image.name} is not a single still image. Select meshes with still textures only.")
            if not all(image.size):
                raise ValueError(f"Blender could not read {image.name}. Locate the missing texture first.")
            name = bpy.path.basename(image.filepath) if image.filepath else image.name
            sources[image] = bpy.path.clean_name(Path(name).stem) or "Texture"
    if not sources:
        raise ValueError("Select meshes with image textures in their materials.")
    return sources, materials


def _write_png(image, scene, scratch, directory, stem, rollback):
    # Use a separate scene so the project's display transform, compositing
    # settings and file format never affect the texture or change on export.
    scene.view_settings.view_transform = "Raw" if image.colorspace_settings.is_data else "Standard"
    scene.render.image_settings.color_depth = "16" if image.is_float else "8"
    image.save_render(str(scratch), scene=scene)
    with scratch.open("rb") as staged:
        if staged.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Blender could not write a PNG for {image.name}.")
    number = 0
    while True:
        suffix = f"_{number:03d}" if number else ""
        path = directory / f"{stem}{suffix}.png"
        try:
            target = path.open("xb")
            break
        except FileExistsError:
            number += 1
    rollback.callback(path.unlink)
    with target, scratch.open("rb") as source:
        shutil.copyfileobj(source, target)
    scratch.unlink()
    return path


class EFIT_OT_convert_textures_png(_SelectedMeshes, Operator):
    bl_idname = "efit.convert_textures_png"
    bl_label = "Convert Textures to PNG"
    bl_description = "Write numbered PNG copies without overwriting files. Undo does not remove exported files"
    bl_options = {"UNDO"}

    directory: StringProperty(name="Output Folder", subtype="DIR_PATH")
    relink: BoolProperty(
        name="Relink Materials", default=True,
        description="Use the new PNGs on material copies for selected meshes only",
    )

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        self.layout.prop(self, "relink")
        self.layout.label(text="PNG clips values outside 0 to 1.")
        self.layout.label(text="Undo keeps the exported files.")

    def run(self, meshes):
        directory = Path(bpy.path.abspath(self.directory))
        if not self.directory or not directory.is_dir():
            raise ValueError("Choose an existing folder for the PNG files.")
        if self.relink:
            _require_editable(meshes)
        sources, materials = _png_sources(meshes, self.relink)
        with ExitStack() as rollback:
            copies = {material: _copy_material(material, rollback) for material in materials} if self.relink else {}
            paths = {}
            with TemporaryDirectory(dir=directory) as folder, ExitStack() as scratch:
                scene = bpy.data.scenes.new("PNG Conversion")
                scratch.callback(bpy.data.scenes.remove, scene)
                scene.render.image_settings.file_format = "PNG"
                scene.render.image_settings.color_mode = "RGBA"
                scene.render.dither_intensity = 0
                for image, stem in sources.items():
                    paths[image] = _write_png(image, scene, Path(folder) / "image.png", directory, stem, rollback)
            if self.relink:
                images = {}
                for image, path in paths.items():
                    png = bpy.data.images.load(str(path), check_existing=False)
                    rollback.callback(bpy.data.images.remove, png)
                    if image.colorspace_settings.is_data:
                        png.colorspace_settings.name = image.colorspace_settings.name
                    if image.alpha_mode in {"CHANNEL_PACKED", "NONE"}:
                        png.alpha_mode = image.alpha_mode
                    images[image] = png
                for material in copies.values():
                    for node in _image_nodes(material.node_tree, set()):
                        node.image = images[node.image]
                _assign_copies(meshes, copies, rollback)
            rollback.pop_all()
        return f"Wrote {len(paths)} PNG file(s) to {directory}."


CLASSES = (EFIT_OT_repair_materials, EFIT_OT_combine_materials, EFIT_OT_convert_textures_png)


def draw(box):
    box.label(text="Select the meshes to edit.", icon="MATERIAL")
    for cls in CLASSES:
        box.operator(cls.bl_idname)
