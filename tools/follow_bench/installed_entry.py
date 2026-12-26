"""Blender worker: install one trusted ZIP and exercise its real registration and dependency selection."""

import gc
import importlib
import json
from pathlib import Path
import runpy
import shutil
import socket
import sys
import weakref

import numpy as np


def _check_backend(addon, expected, scripts):
    factory = addon.deps.follow_backend()
    assert ("pykdtree.kdtree" in sys.modules) == (expected == "pykdtree")
    if expected != "rust":
        assert addon.deps.contact_backend() is None
    if expected == "mathutils":
        assert factory is None
        return None
    if expected == "pykdtree":
        module = sys.modules["pykdtree.kdtree"]
        assert factory is module.KDTree and module.__file__ and Path(module.__file__).resolve().is_relative_to(scripts / "modules")
    else:
        assert type(factory).__module__ == "elastic_fit._native_tree"
        root = scripts.parent / "config" if sys.platform == "win32" else scripts / "addons/elastic_fit/native"
        assert Path(factory.lib._name).resolve().is_relative_to(root)
        # A Preview benchmark or a fallback tree must not disable triangle contact.
        addon.deps.set_follow_backend(None)
        try:
            face = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]], dtype=np.float64)
            np.testing.assert_array_equal(addon.deps.contact_backend()(face, face, np.zeros(1)), [True])
        finally:
            addon.deps.set_follow_backend(factory)
    # Query a unique nearest point with hand-computable distances on each enable.
    points = np.array([[0, 0, 0], [4, 0, 0]], dtype=np.float32)
    distances, rows = factory(points).query(np.array([[3, 0, 0]], dtype=np.float32), k=2)
    np.testing.assert_array_equal(rows, [[1, 0]])
    np.testing.assert_array_equal(distances, [[1, 3]])
    return weakref.ref(factory) if expected == "rust" else None


def _damage_install(folder, config):
    # Alter only the disposable installation, never the candidate ZIP.
    native = importlib.import_module("elastic_fit._native_tree")
    target = native.host_target()
    directory = folder / "native" / target
    library = directory / native.LIBRARIES[target]
    if config["fault"] == "missing":
        library.unlink()
    elif config["fault"] == "corrupt":
        library.write_bytes(b"incomplete download")
    elif config["fault"] == "incompatible":
        manifest = directory / "manifest.json"
        info = json.loads(manifest.read_bytes())
        info["abi"] += 1
        manifest.write_text(json.dumps(info), encoding="utf-8")
    else:
        raise ValueError("Unknown installation fault")
    if config["backend"] == "pykdtree":
        wheel = Path(config["wheel"])
        shutil.copyfile(wheel, folder / "wheels" / wheel.name)
    else:
        for wheel in (folder / "wheels").glob("*.whl"):
            wheel.unlink()


def _exercise_fit(bpy, addon):
    from _programmatic_geometry import make_icosphere

    body = make_icosphere("NativeBody", subdivisions=1)
    cloth = make_icosphere("NativeGarment", radius=1.25, subdivisions=1)
    mesh = cloth.data
    layer = mesh.uv_layers.new(name="Native UV")
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    uvs = np.linspace(0, 1, len(mesh.loops) * 2, dtype=np.float32)
    layer.data.foreach_set("uv", uvs)

    def snapshot():
        mesh.vertices.foreach_get("co", coords)
        mesh.uv_layers["Native UV"].data.foreach_get("uv", uvs)
        return coords.tobytes(), uvs.tobytes()

    hem = cloth.vertex_groups.new(name="Hem")
    hem.add([0, 1], 1.0, "REPLACE")
    props = bpy.context.scene.efit_props
    props.body_obj = body
    props.clothing_obj = cloth
    props.offset = 0.02
    props.proxy_triangles = 10000
    props.smooth_iterations = 0
    props.post_laplacian = False
    props.preserve_uvs = True
    props.use_proximity_falloff = False
    props.fit_amount = 0.5
    props.preserve_group = hem.name
    props.follow_strength = 1.0
    props.follow_neighbors = 2
    bpy.context.view_layer.objects.active = cloth
    cloth.select_set(True)
    bpy.context.view_layer.update()
    original = snapshot()
    for apply in (False, True):
        assert bpy.ops.efit.fit() == {"FINISHED"}
        follow = addon.fit_session.current(bpy.context)[1].prepared._preserve_follow
        assert follow.factory is addon.deps.follow_backend() and follow.table.rows.shape == (2, 2)
        before = snapshot()
        props.fit_amount = 0.75 if props.fit_amount == 0.5 else 0.5
        after = snapshot()
        assert after[0] != before[0] and after[1] == original[1]
        if apply:
            assert bpy.ops.efit.preview_apply() == {"FINISHED"} and snapshot() == after
            assert bpy.ops.efit.remove() == {"FINISHED"}
        else:
            assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        assert snapshot() == original


def main():
    bpy = importlib.import_module("bpy")
    if not bpy.app.background or getattr(bpy.app, "online_access", False) or not __debug__:
        raise RuntimeError("Use offline background Blender with assertions enabled")
    root, worker = sys.argv[sys.argv.index("--") + 1 :]
    # Windows runners can pass an 8.3 alias for the temporary profile directory.
    profile = Path.cwd().resolve(strict=True)
    scripts = profile / "scripts"
    if Path(bpy.utils.user_resource("CONFIG")).resolve() != profile / "config":
        raise RuntimeError("Refusing to use a live Blender configuration")
    if Path(bpy.utils.user_resource("SCRIPTS")).resolve() != scripts or "elastic_fit" in sys.modules:
        raise RuntimeError("Expected a fresh, isolated Blender profile")
    sys.path.insert(0, str(Path(root) / "tests/blender_suites"))
    forbid_network = importlib.import_module("_offline_entry").forbid_network
    socket.getaddrinfo = socket.create_connection = socket.socket.connect = socket.socket.connect_ex = forbid_network
    config = json.loads(Path("run.json").read_text(encoding="utf-8"))
    folder = scripts / "addons/elastic_fit"
    upgrade = config.get("upgrade", False)
    assert folder.exists() == upgrade and "elastic_fit" not in bpy.context.preferences.addons
    ops = bpy.ops.preferences
    assert ops.addon_install(filepath=config["archive"], overwrite=upgrade) == {"FINISHED"}
    if "fault" in config:
        _damage_install(folder, config)
    addon = importlib.import_module("elastic_fit")
    assert addon.__file__ and Path(addon.__file__).resolve() == folder / "__init__.py"
    addon.updater.check_for_update = lambda: None
    # Only expose benchmark helpers after the installed package owns its import name.
    sys.path.append(root)
    for attempt in range(2):
        assert ops.addon_enable(module="elastic_fit") == {"FINISHED"}
        try:
            bpy.app.timers.unregister(addon._efit_start_mcp_server)
            assert "elastic_fit" in bpy.context.preferences.addons and hasattr(bpy.context.scene, "efit_props")
            pool = _check_backend(addon, config["backend"], scripts)
            if attempt == 1 and not config.get("first_install"):
                if "body" in config:
                    runpy.run_path(worker, run_name="__main__")
                else:
                    _exercise_fit(bpy, addon)
                    if upgrade:
                        from tools.verification_coverage import check_surface

                        check_surface({
                            "operators": [op for op in dir(bpy.ops.efit) if not op.startswith("_")],
                            "settings": sorted(set(bpy.context.scene.efit_props.bl_rna.properties.keys()) - set(bpy.types.PropertyGroup.bl_rna.properties.keys())),
                        })
                        importlib.import_module("avatar_archive_cases").check()
                    Path("result.json").write_text(json.dumps({"blender": bpy.app.version_string, "avatar": upgrade}), encoding="utf-8")
        finally:
            assert ops.addon_disable(module="elastic_fit") == {"FINISHED"}
        assert "elastic_fit" not in bpy.context.preferences.addons and not hasattr(bpy.context.scene, "efit_props")
        assert addon.deps.follow_backend() is None and addon.deps.contact_backend() is None
        if pool is not None:
            gc.collect()
            assert pool() is None, "Native pool retained after disable"
    if config.get("first_install"):
        # Replace the native file on the next launch. A mapped Windows DLL
        # inside the add-on would prevent removal even after disable.
        native = importlib.import_module("elastic_fit._native_tree")
        target = native.host_target()
        (folder / "native" / target / native.LIBRARIES[target]).unlink()
    else:
        shutil.rmtree(folder)


if __name__ == "__main__":
    main()
