import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy


REQUEST_ENV = "ECF_RESTART_REQUEST"
_GUARD_ENV = "ECF_RESTART_GUARD"


def _file_stamp(filepath):
    try:
        stat = os.stat(filepath)
    except OSError:
        return None
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _script_name(payload):
    return hashlib.sha256(payload.encode()).hexdigest() + ".py"


def _owner(script, pid):
    return script.with_suffix(f".{pid}.owner")


def _exited(pid):
    # Unknown ownership (including access denied or a reused PID) must block.
    if sys.platform == "win32":
        import _winapi

        try:
            handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        except OSError as exc:
            return exc.winerror == 87  # ERROR_INVALID_PARAMETER: no such process
        try:
            return _winapi.WaitForSingleObject(handle, 0) == 0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    return False


def launch(command, script, payload):
    """Keep the parent marker busy from before spawn until the child transfers it."""
    marker = _owner(script, os.getpid())
    env = {**os.environ, REQUEST_ENV: payload}
    if sys.platform == "win32":
        import _winapi

        # Share reads and renames (FILE_SHARE_READ | FILE_SHARE_DELETE),
        # but not the write access requested by a reclaimer. Unlike a byte
        # range lock, the sharing restriction follows the inherited handle.
        handle = _winapi.CreateFile(str(marker), _winapi.GENERIC_READ, 1 | 4, 0, _winapi.OPEN_EXISTING, 0, 0)
        try:
            os.set_handle_inheritable(handle, True)
            env[_GUARD_ENV] = str(handle)
            startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [handle]})
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            return subprocess.Popen(command, env=env, creationflags=flags, startupinfo=startup)
        finally:
            _winapi.CloseHandle(handle)

    import fcntl

    with marker.open("rb") as guard:
        fcntl.flock(guard, fcntl.LOCK_SH | fcntl.LOCK_NB)
        env[_GUARD_ENV] = str(guard.fileno())
        return subprocess.Popen(command, env=env, pass_fds=(guard.fileno(),))


def _recover(slot):
    # Never take over a legacy or unrecognized slot, or follow a redirected one.
    if slot.resolve() != slot.parent.resolve() / slot.name:
        return
    entries = set(slot.iterdir())
    if not entries:
        slot.rmdir()
        return
    if any(path.is_symlink() or not path.is_file() for path in entries):
        return
    marker = next((path for path in entries if path.suffix == ".owner"), None)
    if marker is None:
        return
    match = re.fullmatch(r"([a-f0-9]{64})\.([1-9][0-9]{0,9})\.owner", marker.name)
    if not match:
        return
    stem, pid = match[1], int(match[2])
    script = slot / f"{stem}.py"
    claimed = slot / f"{stem}.claimed"
    if entries - {marker, script, claimed} or pid > 0x7fffffff or not _exited(pid):
        return
    # The PID may still be the parent's after it died in Popen. The child
    # inherits the guard atomically with launch and drops it only after the
    # rename or on exit. No new launch can acquire this nonce after PID exit.
    try:
        with marker.open("r+b") as probe:
            if sys.platform != "win32":
                import fcntl

                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (PermissionError, BlockingIOError):
        return
    # The exact marker rename still arbitrates between competing reclaimers.
    mine = _owner(script, os.getpid())
    marker.rename(mine)
    script.unlink(missing_ok=True)
    claimed.unlink(missing_ok=True)
    mine.unlink()
    slot.rmdir()


def transfer(script, parent_pid, child_pid):
    # Either side may arrive first. The parent publishes the child PID before
    # quitting; the child can take ownership even if the parent was interrupted.
    if parent_pid != child_pid:
        with suppress(FileNotFoundError):
            _owner(script, parent_pid).rename(_owner(script, child_pid))


def retire(script):
    with suppress(OSError):
        script.unlink()
        _owner(script, os.getpid()).unlink()
        script.parent.rmdir()


def prepare(archive: Path, digest: str, cap: int, reopen_filepath: str):
    # The slot excludes concurrent writers. Only the child receives the
    # request. A fresh nonce distinguishes even retries of the same ZIP.
    payload = json.dumps({
        "nonce": os.urandom(16).hex(),
        "parent_pid": os.getpid(),
        "zip_path": str(archive),
        "expected_sha256": digest,
        "max_archive_bytes": cap,
        "reopen_filepath": reopen_filepath,
        "reopen_stamp": _file_stamp(reopen_filepath) if reopen_filepath else None,
    })
    slot = archive.parent / "restart"
    script = slot / _script_name(payload)
    if slot.exists():
        _recover(slot)
    # Publish the owner and script together. A concurrent preparation must
    # never see an empty directory between mkdir and the first file write.
    with TemporaryDirectory(dir=archive.parent, prefix="preparing-") as directory:
        pending = Path(directory) / script.name
        pending.write_bytes(Path(__file__).read_bytes())
        _owner(pending, os.getpid()).touch()
        try:
            pending.parent.rename(slot)
        except OSError:
            if slot.exists():
                raise FileExistsError("Another update is already waiting for a restart.") from None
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
    transfer(script, request["parent_pid"], os.getpid())
    guard = os.environ.pop(_GUARD_ENV, None)
    if guard is not None and request["parent_pid"] != os.getpid():
        if sys.platform == "win32":
            import _winapi

            _winapi.CloseHandle(int(guard))
        else:
            os.close(int(guard))
    if not _owner(script, os.getpid()).is_file():
        return
    may_reopen = request["reopen_stamp"] is not None and _untouched()
    # Loading a project must not strand the writer slot. The reopen timer
    # itself is nonpersistent and also checks for edits just before opening.
    bpy.app.timers.register(lambda: _run(script, request, may_reopen), first_interval=2.0, persistent=True)


if __name__ == "__main__":
    register()
