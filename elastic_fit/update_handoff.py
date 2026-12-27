import hashlib
import importlib
import json
import os
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy


REQUEST_ENV = "ECF_RESTART_REQUEST"


def _file_stamp(filepath):
    try:
        stat = os.stat(filepath)
    except OSError:
        return None
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _script_name(payload):
    return hashlib.sha256(payload.encode()).hexdigest() + ".py"


def retire(script):
    # Never remove a shared slot unless we removed our own file first.
    with suppress(OSError):
        script.unlink()
        script.parent.rmdir()


def prepare(archive: Path, digest: str, cap: int, reopen_filepath: str):
    # The slot excludes concurrent writers. Only the child receives the
    # request. A fresh nonce distinguishes even retries of the same ZIP.
    payload = json.dumps({
        "nonce": os.urandom(16).hex(),
        "zip_path": str(archive),
        "expected_sha256": digest,
        "max_archive_bytes": cap,
        "reopen_filepath": reopen_filepath,
        "reopen_stamp": _file_stamp(reopen_filepath) if reopen_filepath else None,
    })
    slot = archive.parent / "restart"
    script = slot / _script_name(payload)
    source = Path(__file__).read_bytes()
    try:
        slot.mkdir(mode=0o700)
    except FileExistsError:
        raise FileExistsError("Another update is already waiting for a restart.") from None
    try:
        output = script.open("xb")
    except OSError:
        with suppress(OSError):
            slot.rmdir()
        raise
    try:
        with output:
            output.write(source)
    except OSError:
        retire(script)
        raise
    return script, payload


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


def _untouched():
    return not bpy.data.filepath and not bpy.data.is_dirty


def _run(script, request, may_reopen):
    # Consume only the exact script we scheduled. Replayed timers and old
    # processes cannot claim or retire a subsequent writer's request.
    claimed = script.with_suffix(".claimed")
    try:
        script.rename(claimed)
    except FileNotFoundError:
        return
    except OSError as exc:
        print(f"[ECF] Could not claim the update: {exc}")
        return

    try:
        may_reopen = may_reopen and _untouched()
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
        retire(claimed)

    if may_reopen and _untouched():
        def reopen():
            nonlocal may_reopen
            if not may_reopen:
                return
            may_reopen = False
            filepath = request["reopen_filepath"]
            if _untouched() and _file_stamp(filepath) == request["reopen_stamp"]:
                bpy.ops.wm.open_mainfile(filepath=filepath)

        bpy.app.timers.register(reopen, first_interval=3.5)


def register():
    script = Path(__file__)
    payload = os.environ.get(REQUEST_ENV)
    if not payload or script.name != _script_name(payload) or not script.is_file():
        return
    request = json.loads(payload)
    if script.parent != Path(request["zip_path"]).parent / "restart":
        return
    del os.environ[REQUEST_ENV]
    may_reopen = request["reopen_stamp"] is not None and _untouched()
    # Loading a project must not strand the writer slot. The reopen timer
    # itself is nonpersistent and also checks for edits just before opening.
    bpy.app.timers.register(lambda: _run(script, request, may_reopen), first_interval=2.0, persistent=True)


if __name__ == "__main__":
    register()
