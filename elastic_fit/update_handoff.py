import hashlib
import importlib
import json
import os
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy


def _stage_verified_archive(source: Path, destination: Path, expected: str, max_bytes: int) -> None:
    digest = hashlib.sha256()
    remaining = max_bytes
    with source.open("rb") as original, destination.open("xb") as staged:
        while chunk := original.read(64 * 1024):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError("Downloaded ZIP is too large")
            digest.update(chunk)
            staged.write(chunk)
    if digest.hexdigest() != expected:
        raise ValueError("Downloaded ZIP no longer matches its SHA-256 digest")


def _unload_previous_version():
    # The restarted Blender can already have enabled the old add-on from
    # preferences. Blender reloads __init__ on overwrite, not its submodules.
    if "elastic_fit" in sys.modules:
        import addon_utils

        def failed(exc):
            raise RuntimeError("Blender could not disable the previous version") from exc

        if addon_utils.check("elastic_fit")[1]:
            addon_utils.disable("elastic_fit", default_set=False, handle_error=failed)
    for name in tuple(sys.modules):
        if name == "elastic_fit" or name.startswith("elastic_fit."):
            del sys.modules[name]
    importlib.invalidate_caches()


def _run():
    script = Path(__file__)
    sidecar = script.with_name("_efit_update_paths.json")
    reopen_filepath = ""
    try:
        request = json.loads(sidecar.read_text(encoding="utf-8"))
        reopen_filepath = request.get("reopen_filepath", "") if isinstance(request, dict) else ""
        archive = Path(request["zip_path"])
        original = archive.stat()
        with TemporaryDirectory(prefix="ecf-update-") as directory:
            staged = Path(directory) / "ElasticClothingFit.zip"
            _stage_verified_archive(archive, staged, request["expected_sha256"], request["max_archive_bytes"])
            if bpy.ops.preferences.addon_install(overwrite=True, filepath=str(staged)) != {"FINISHED"}:
                raise RuntimeError("Blender did not install the update")
            _unload_previous_version()
            if bpy.ops.preferences.addon_enable(module="elastic_fit") != {"FINISHED"}:
                raise RuntimeError("Blender did not enable the update")
            if bpy.ops.wm.save_userpref() != {"FINISHED"}:
                raise RuntimeError("Blender did not save the updated preferences")
        # Installation can take time. Do not delete a different download
        # that replaced the source after the private copy was verified.
        with suppress(OSError):
            current = archive.stat()
            if os.path.samestat(original, current) and original.st_size == current.st_size and original.st_mtime_ns == current.st_mtime_ns:
                archive.unlink()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f"[ECF] Update could not finish: {exc}")
    finally:
        for path in (script, sidecar):
            with suppress(OSError):
                path.unlink()
    if isinstance(reopen_filepath, str) and reopen_filepath:

        def reopen():
            bpy.ops.wm.open_mainfile(filepath=reopen_filepath)

        bpy.app.timers.register(reopen, first_interval=3.5)


def register():
    bpy.app.timers.register(_run, first_interval=2.0)
