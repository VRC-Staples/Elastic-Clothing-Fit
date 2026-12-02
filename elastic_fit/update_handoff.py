import hashlib
import json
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


def _run():
    script = Path(__file__)
    sidecar = script.with_name("_efit_update_paths.json")
    reopen_filepath = ""
    try:
        request = json.loads(sidecar.read_text(encoding="utf-8"))
        reopen_filepath = request.get("reopen_filepath", "") if isinstance(request, dict) else ""
        archive = Path(request["zip_path"])
        with TemporaryDirectory(prefix="ecf-update-") as directory:
            staged = Path(directory) / "ElasticClothingFit.zip"
            _stage_verified_archive(archive, staged, request["expected_sha256"], request["max_archive_bytes"])
            if bpy.ops.preferences.addon_install(overwrite=True, filepath=str(staged)) != {"FINISHED"}:
                raise RuntimeError("Blender did not install the update")
            if bpy.ops.preferences.addon_enable(module="elastic_fit") != {"FINISHED"}:
                raise RuntimeError("Blender did not enable the update")
            bpy.ops.wm.save_userpref()
        with suppress(OSError):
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
