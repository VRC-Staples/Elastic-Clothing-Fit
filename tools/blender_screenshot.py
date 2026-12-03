"""blender_screenshot.py -- headless Blender script to render 6 orthographic views of a mesh.

Usage:
    blender --background --python tools/blender_screenshot.py -- --blend-file <path> [--out-dir <path>]

Arguments (after the -- separator):
    --blend-file <path>   Path to the .blend file to open. Required.
    --out-dir <path>      Root output directory. Defaults to <repo_root>/tmp.
                          Renders are saved to <out-dir>/fit-test/<YYYYMMDD_HHMMSS>/.

Exit codes:
    0 -- success, all 6 views rendered
    1 -- failure; an [ERROR] line is printed describing what went wrong
"""

import sys
from pathlib import Path
from datetime import datetime

import bpy
from mathutils import Vector


_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
_blend_file = None
_out_dir = None
_i = 0
while _i < len(_argv):
    if _argv[_i] == "--blend-file" and _i + 1 < len(_argv):
        _blend_file = _argv[_i + 1]
        _i += 2
    elif _argv[_i] == "--out-dir" and _i + 1 < len(_argv):
        _out_dir = _argv[_i + 1]
        _i += 2
    else:
        _i += 1

if _blend_file is None:
    print("[ERROR] --blend-file <path> is required")
    sys.exit(1)

blend_path = Path(_blend_file).resolve()
if not blend_path.exists():
    print(f"[ERROR] blend file not found: {blend_path}")
    sys.exit(1)


try:
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
except Exception as exc:
    print(f"[ERROR] failed to open blend file '{blend_path}': {exc}")
    sys.exit(1)


scene = bpy.context.scene

ENGINES_IN_PREFERENCE_ORDER = [
    "BLENDER_EEVEE_NEXT",
    "BLENDER_EEVEE",
    "BLENDER_WORKBENCH",
]

selected_engine = None
for candidate in ENGINES_IN_PREFERENCE_ORDER:
    try:
        scene.render.engine = candidate
        if scene.render.engine == candidate:
            selected_engine = candidate
            break
    except Exception:
        continue

if selected_engine is None:
    selected_engine = scene.render.engine

print(f"[ENGINE] {selected_engine}")


repo_root = Path(__file__).parent.parent
base_out = Path(_out_dir).resolve() if _out_dir else repo_root / "tmp"
timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
fit_test_dir = base_out / "fit-test"
output_dir = fit_test_dir / timestamp

try:
    output_dir.mkdir(parents=True, exist_ok=True)
except Exception as exc:
    print(f"[ERROR] could not create output directory '{output_dir}': {exc}")
    sys.exit(1)

print(f"[SCREENSHOTS] {output_dir}")


_MAX_SCREENSHOT_SETS = 25


def _prune_old_screenshot_sets(fit_test_root, max_sets):
    import re
    import shutil

    pattern = re.compile(r"^\d{8}_\d{6}$")

    try:
        entries = [d for d in fit_test_root.iterdir() if d.is_dir() and pattern.match(d.name)]
    except Exception as exc:
        print(f"[WARNING] could not list screenshot sets in '{fit_test_root}': {exc}")
        return

    if len(entries) <= max_sets:
        return

    entries.sort(key=lambda d: d.name)
    to_delete = entries[: len(entries) - max_sets]

    for old_dir in to_delete:
        try:
            shutil.rmtree(old_dir)
            print(f"[PRUNE] removed old screenshot set: {old_dir}")
        except Exception as exc:
            print(f"[WARNING] could not remove old screenshot set '{old_dir}': {exc}")


_prune_old_screenshot_sets(fit_test_dir, _MAX_SCREENSHOT_SETS)


def _get_scene_bounds(scene):
    mesh_objects = [obj for obj in scene.objects if obj.type == "MESH"]

    if not mesh_objects:
        return Vector((0.0, 0.0, 0.0)), Vector((1.0, 1.0, 1.0))

    xs, ys, zs = [], [], []
    for obj in mesh_objects:
        for corner in obj.bound_box:
            world_corner = obj.matrix_world @ Vector(corner)
            xs.append(world_corner.x)
            ys.append(world_corner.y)
            zs.append(world_corner.z)

    min_v = Vector((min(xs), min(ys), min(zs)))
    max_v = Vector((max(xs), max(ys), max(zs)))
    center = (min_v + max_v) / 2.0
    dimensions = max_v - min_v

    if dimensions.x < 1e-6:
        dimensions.x = 1.0
    if dimensions.y < 1e-6:
        dimensions.y = 1.0
    if dimensions.z < 1e-6:
        dimensions.z = 1.0

    return center, dimensions


def _setup_lights(scene, center, size):
    max_dim = max(size.x, size.y, size.z)
    base_energy = max_dim * 10.0
    dist = max_dim * 2.0

    light_specs = [
        {
            "name": "ECF_Light_Key",
            "type": "AREA",
            "energy": base_energy,
            "offset": Vector((-dist, dist, dist)),
        },
        {
            "name": "ECF_Light_Fill",
            "type": "AREA",
            "energy": base_energy * 0.5,
            "offset": Vector((dist, dist, dist * 0.5)),
        },
        {
            "name": "ECF_Light_Rim",
            "type": "AREA",
            "energy": base_energy * 0.3,
            "offset": Vector((0.0, -dist, dist * 1.5)),
        },
    ]

    created = []
    for spec in light_specs:
        light_data = bpy.data.lights.new(name=spec["name"], type=spec["type"])
        light_data.energy = spec["energy"]
        # Scale the emitter size with the scene without changing its angular spread.
        light_data.size = max_dim * 0.5

        light_obj = bpy.data.objects.new(name=spec["name"], object_data=light_data)
        light_obj.location = center + spec["offset"]

        direction = center - light_obj.location
        rot = direction.to_track_quat("-Z", "Y")
        light_obj.rotation_euler = rot.to_euler()

        scene.collection.objects.link(light_obj)
        created.append(light_obj)

    return created


_VIEW_CONFIGS = [
    {
        "name": "front",
        "direction": Vector((0.0, -1.0, 0.0)),
        "scale_axes": ("x", "z"),
    },
    {
        "name": "back",
        "direction": Vector((0.0, 1.0, 0.0)),
        "scale_axes": ("x", "z"),
    },
    {
        "name": "left",
        "direction": Vector((-1.0, 0.0, 0.0)),
        "scale_axes": ("y", "z"),
    },
    {
        "name": "right",
        "direction": Vector((1.0, 0.0, 0.0)),
        "scale_axes": ("y", "z"),
    },
    {
        "name": "top",
        "direction": Vector((0.0, 0.0, 1.0)),
        "scale_axes": ("x", "y"),
    },
    {
        "name": "bottom",
        "direction": Vector((0.0, 0.0, -1.0)),
        "scale_axes": ("x", "y"),
    },
]


def _setup_cameras(scene, center, size):
    max_dim = max(size.x, size.y, size.z)
    camera_distance = max_dim * 2.5

    cameras = []
    for cfg in _VIEW_CONFIGS:
        cam_data = bpy.data.cameras.new(name=f"ECF_Cam_{cfg['name']}")
        cam_data.type = "ORTHO"

        a0 = getattr(size, cfg["scale_axes"][0])
        a1 = getattr(size, cfg["scale_axes"][1])
        cam_data.ortho_scale = max(a0, a1) * 1.1

        cam_obj = bpy.data.objects.new(name=f"ECF_Cam_{cfg['name']}", object_data=cam_data)
        cam_obj.location = center + cfg["direction"] * camera_distance

        direction_to_center = center - cam_obj.location
        rot = direction_to_center.to_track_quat("-Z", "Y")
        cam_obj.rotation_euler = rot.to_euler()

        scene.collection.objects.link(cam_obj)
        cameras.append((cfg["name"], cam_obj))

    return cameras


scene_center, scene_size = _get_scene_bounds(scene)
lights = _setup_lights(scene, scene_center, scene_size)
cameras = _setup_cameras(scene, scene_center, scene_size)

print(f"[BOUNDS] center={tuple(round(v, 3) for v in scene_center)} size={tuple(round(v, 3) for v in scene_size)}")
print(f"[CAMERAS] {len(cameras)} cameras created: {[name for name, _ in cameras]}")
print(f"[LIGHTS] {len(lights)} lights created: {[obj.name for obj in lights]}")


scene.render.resolution_x = 1024
scene.render.resolution_y = 1024
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
if hasattr(scene.eevee, "taa_render_samples"):
    scene.eevee.taa_render_samples = 16
elif hasattr(scene.eevee, "samples"):
    scene.eevee.samples = 16


def _cleanup(cameras, lights):
    for _name, cam_obj in cameras:
        try:
            cam_data = cam_obj.data
            bpy.data.objects.remove(cam_obj, do_unlink=True)
            bpy.data.cameras.remove(cam_data)
        except Exception as exc:
            print(f"[WARNING] could not remove camera '{cam_obj.name}': {exc}")

    for light_obj in lights:
        try:
            light_data = light_obj.data
            bpy.data.objects.remove(light_obj, do_unlink=True)
            bpy.data.lights.remove(light_data)
        except Exception as exc:
            print(f"[WARNING] could not remove light '{light_obj.name}': {exc}")


render_failed = False

for view_name, cam_obj in cameras:
    scene.camera = cam_obj
    out_filepath = str(output_dir / f"{view_name}.png")
    scene.render.filepath = out_filepath

    print(f"[RENDER] {view_name} -> {out_filepath}")

    try:
        bpy.ops.render.render(write_still=True)
    except Exception as exc:
        print(f"[ERROR] render failed for {view_name}: {exc}", file=sys.stderr)
        print(f"[ERROR] render failed for {view_name}: {exc}")
        render_failed = True


_cleanup(cameras, lights)


if render_failed:
    print("[ERROR] one or more renders failed; see above for details", file=sys.stderr)
    print("[ERROR] one or more renders failed; see above for details")
    sys.exit(1)

print(f"[SCREENSHOTS] {output_dir}")
sys.exit(0)
