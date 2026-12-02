import contextlib
import gzip
import hashlib
import json
import os
import re
import sys
import threading
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import bpy


@dataclass(frozen=True)
class _Release:
    tag: str = ""
    version: tuple | None = None
    url: str = ""
    expected_sha256: str | None = None
    blender_min: tuple | None = None
    blender_blocked: bool = False


@dataclass(frozen=True)
class _DownloadAttempt:
    release: _Release
    lifetime: threading.Event


@dataclass(frozen=True)
class _VerifiedArchive:
    path: str
    release: _Release


class _UpdateState(TypedDict):
    status: str
    zip_path: str
    progress: float
    error: str


class _UpdateSnapshot(_UpdateState):
    tag: str
    version: tuple | None
    url: str
    expected_sha256: str | None
    blender_min: tuple | None
    blender_min_required: tuple | None
    blender_blocked: bool
    can_download: bool
    transfer_tag: str
    install_tag: str


class _UpdateOwner:
    def __init__(self):
        self._release = _Release()
        self._state: _UpdateState = {"status": "idle", "zip_path": "", "progress": 0.0, "error": ""}
        self._state_lock = threading.Lock()
        self.lifetime = threading.Event()
        self.check_thread = None
        self.download_thread = None
        self._attempt = None
        self._ready_download = None

    def snapshot(self, *, download_supported: bool) -> _UpdateSnapshot:
        with self._state_lock:
            release = self._release
            active = self._attempt
            ready = self._ready_download
            return {
                **self._state,
                "tag": release.tag,
                "version": release.version,
                "url": release.url,
                "expected_sha256": release.expected_sha256,
                "blender_min": release.blender_min,
                "blender_min_required": release.blender_min,
                "blender_blocked": release.blender_blocked,
                "can_download": download_supported and self._can_download(),
                "transfer_tag": active.release.tag if active is not None else "",
                "install_tag": ready.release.tag if ready is not None else "",
            }

    def status(self):
        return self._state["status"]

    def _retire(self):
        self.lifetime.set()
        self._attempt = None
        self._ready_download = None
        self._state.update(status="idle", zip_path="")

    def activate(self):
        with self._state_lock:
            self._retire()
            self.lifetime = threading.Event()
            self.check_thread = None

    def shutdown(self):
        with self._state_lock:
            self._retire()

    def _can_start(self, thread):
        return not self.lifetime.is_set() and (thread is None or not thread.is_alive())

    def can_check(self):
        return self._can_start(self.check_thread)

    def _can_download(self):
        return self._state["status"] == "available" and not self._release.blender_blocked and self._attempt is None and self._can_start(self.download_thread)

    def can_download(self):
        with self._state_lock:
            return self._can_download()

    def start_check(self, worker, **arguments):
        with self._state_lock:
            if not self.can_check():
                return False
            self._state.update(status="checking", error="")
            self.check_thread = threading.Thread(target=worker, kwargs=dict(arguments, lifetime=self.lifetime), daemon=True)
            self.check_thread.start()
            return True

    def start_download(self, worker, scripts_dir):
        with self._state_lock:
            if not self._can_download():
                return False
            attempt = _DownloadAttempt(self._release, self.lifetime)
            self._attempt = attempt
            self._ready_download = None
            self._state.update(status="downloading", progress=0.0, error="")
            self.download_thread = threading.Thread(target=worker, kwargs={"scripts_dir": scripts_dir, "attempt": attempt}, daemon=True)
            self.download_thread.start()
            return True

    def publish_check(self, lifetime, release, status):
        with self._state_lock:
            if lifetime is not self.lifetime or lifetime.is_set():
                return False
            self._release = release
            self._state["status"] = status
            return True

    def check_failed(self, lifetime, error):
        with self._state_lock:
            if lifetime is not self.lifetime or lifetime.is_set():
                return False
            self._state.update(status="error", error=error)
            return True

    def _owns_attempt(self, attempt):
        return attempt is self._attempt and attempt.lifetime is self.lifetime and not attempt.lifetime.is_set()

    def publish_progress(self, attempt, progress):
        with self._state_lock:
            if not self._owns_attempt(attempt):
                return False
            self._state["progress"] = progress
            return True

    def download_failed(self, attempt, error):
        with self._state_lock:
            if not self._owns_attempt(attempt):
                return False
            self._attempt = None
            self._state.update(status="error", error=error)
            return True

    def complete_download(self, attempt, path):
        with self._state_lock:
            if not self._owns_attempt(attempt):
                return False
            self._attempt = None
            self._release = attempt.release
            self._ready_download = _VerifiedArchive(path, attempt.release)
            self._state.update(zip_path=path, status="ready", progress=1.0)
            return True

    def fail(self, error):
        return self.check_failed(self.lifetime, error)

    def ready_archive(self):
        with self._state_lock:
            return self._ready_download

    def archive_missing(self, archive):
        with self._state_lock:
            if self._ready_download is not archive or self.lifetime.is_set():
                return
            if archive is not None:
                self._ready_download = None
                self._state["zip_path"] = ""
            self._state.update(status="error", error="Downloaded zip not found")


_owner = _UpdateOwner()


def activate():
    """Start a new registered lifetime without reviving old workers."""
    _owner.activate()


def shutdown():
    """Retire this lifetime and prevent its workers from publishing readiness."""
    _owner.shutdown()


def get_state() -> _UpdateSnapshot:
    """Return discovery, active transfer, and install information together."""
    return _owner.snapshot(download_supported=not bpy.app.background)


def get_status() -> str:
    return _owner.status()


def can_download() -> bool:
    return not bpy.app.background and _owner.can_download()


def can_install() -> bool:
    return _owner.ready_archive() is not None


def _get_current_version():
    return _CURRENT_VERSION


def _schedule_redraw():
    """Tag all VIEW_3D areas for redraw from a background thread.

    Uses bpy.app.timers so the actual tag_redraw() call runs on the
    main thread (Blender's UI is not thread-safe).
    """

    def _do_redraw():
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
        return None  # returning None unregisters the timer

    try:
        bpy.app.timers.register(_do_redraw, first_interval=0.0)
    except Exception as exc:
        print(f"[ECF] redraw schedule failed: {exc}")


def _parse_version(tag):
    tag = tag.lstrip("vV").strip()
    parts = tag.split(".")
    try:
        return tuple(int(p) for p in parts)
    except (ValueError, AttributeError):
        return None


# Capture the installed version once at import time on the main thread.
# Background threads cannot reliably query sys.modules or bpy.context, so
# we resolve the version here where the module environment is fully loaded.
def _read_installed_version():
    pkg = sys.modules.get(__package__)
    if pkg and hasattr(pkg, "bl_info"):
        v = pkg.bl_info.get("version")
        if isinstance(v, (tuple, list)) and len(v) >= 2:
            return tuple(v)
    return (1, 0, 4)


_CURRENT_VERSION = _read_installed_version()


RELEASES_URL = "https://api.github.com/repos/VRC-Staples/Elastic-Clothing-Fit/releases/latest"
NIGHTLY_URL = "https://api.github.com/repos/VRC-Staples/Elastic-Clothing-Fit/releases/tags/nightly"

_NIGHTLY_MARKER = os.path.join(os.path.dirname(__file__), "_nightly.txt")

_DEV_MODE_MARKER = os.path.join(os.path.dirname(__file__), "_dev_mode")


def _is_dev_mode():
    return os.path.exists(_DEV_MODE_MARKER)


_VALID_DOWNLOAD_DOMAINS = (
    "https://github.com/",
    "https://objects.githubusercontent.com/",
    "https://github-releases.githubusercontent.com/",
)

_NIGHTLY_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)-nightly-(\d{8,12})\.zip$")

_SHA256_RE = re.compile(r"\bSHA256:\s*([0-9a-fA-F]{64})\b")

#   - Literal 'nightly': the static GitHub release tag used by the nightly
#     channel.  The nightly release is always published under this fixed tag
#     and fetched via NIGHTLY_URL (/releases/tags/nightly).  Without this
#     alternative, the download thread rejects it with "Invalid tag format".
_SAFE_TAG_RE = re.compile(r"^(?:nightly|v?\d+\.\d+\.\d+)")

MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024

MAX_JSON_BYTES = 1 * 1024 * 1024


def _installed_channel():
    return "nightly" if os.path.exists(_NIGHTLY_MARKER) else "stable"


def _parse_nightly_asset(assets):
    for asset in assets:
        m = _NIGHTLY_RE.search(asset.get("name", ""))
        if m:
            ver = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return ver, asset["browser_download_url"], m.group(4)
    return None, None, ""


def _installed_nightly_ts():
    try:
        with open(_NIGHTLY_MARKER, "r", encoding="utf-8") as fh:
            return fh.read().strip().split()[0]
    except (FileNotFoundError, OSError, IndexError, ValueError):
        return ""


def _parse_blender_min(body):
    if not body:
        return None
    m = re.search(r"BLENDER_MIN=(\d+)\.(\d+)\.(\d+)", body)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _validate_dev_url(url):
    """Validate dev_update_url against a localhost-only allowlist.

    Only http/https scheme is accepted, and the host must be localhost,
    127.0.0.1, or a *.local mDNS hostname — never a public internet address.

    Raises ValueError with a descriptive message on any mismatch.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"dev_update_url scheme must be http or https, got: {parsed.scheme!r}")
    host = parsed.hostname or ""
    if host not in ("localhost", "127.0.0.1") and not host.endswith(".local"):
        raise ValueError(f"dev_update_url host must be localhost/127.0.0.1/*.local, got: {host!r}")


class _AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP redirects that point outside _VALID_DOWNLOAD_DOMAINS.

    GitHub's CDN (objects.githubusercontent.com, github-releases.githubusercontent.com)
    is the only expected redirect target.  Any other domain indicates a potential
    redirect attack and should fail loudly rather than silently following.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not any(newurl.startswith(d) for d in _VALID_DOWNLOAD_DOMAINS):
            raise urllib.error.URLError(f"Redirect to untrusted domain blocked: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urlopen_with_retry(req_or_opener, req=None, timeout=10, max_retries=3, *, cancellation):
    for attempt in range(max_retries):
        try:
            if req is not None:
                return req_or_opener.open(req, timeout=timeout)
            else:
                return urllib.request.urlopen(req_or_opener, timeout=timeout)
        except urllib.error.URLError as exc:
            if not isinstance(exc.reason, OSError):
                raise
            if attempt == max_retries - 1:
                raise
            if cancellation.wait(timeout=2**attempt):
                break


def check_for_update():
    """Spawn a background thread that queries the GitHub releases API.

    Updates _state and schedules a panel redraw when done.
    Re-entry guarded: a second call while a check is in-flight is a no-op.
    No-op in headless/background mode: bpy.ops.wm.open_mainfile() discards the
    Python environment while the thread is live, causing a use-after-free crash
    in CPython's GC. Background Blender has no update panel to show anyway.
    """
    if bpy.app.background:
        return
    if not _owner.can_check():
        return

    try:
        p = bpy.context.scene.efit_props
        use_nightly = p.use_nightly_channel
        dev_url_base = p.dev_update_url.strip() if _is_dev_mode() else ""
    except Exception:
        use_nightly = False
        dev_url_base = ""

    blender_version = bpy.app.version

    if dev_url_base:
        try:
            _validate_dev_url(dev_url_base)
        except ValueError as e:
            if _owner.fail(str(e)[:120]):
                _schedule_redraw()
            return

    if _owner.start_check(_check_thread, use_nightly=use_nightly, dev_url_base=dev_url_base, blender_version=blender_version):
        _schedule_redraw()


def _check_thread(use_nightly=False, dev_url_base="", blender_version=(0, 0, 0), *, lifetime):
    if lifetime.is_set():
        return
    try:
        current = _get_current_version()

        def _fetch(url):
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "ElasticClothingFit-Updater",
                    "Accept-Encoding": "gzip",
                },
            )
            opener = urllib.request.build_opener(_AllowlistRedirectHandler)
            with contextlib.closing(_urlopen_with_retry(opener, req=req, timeout=10, cancellation=lifetime)) as resp:
                raw = resp.read(MAX_JSON_BYTES + 1)
            if len(raw) > MAX_JSON_BYTES:
                raise ValueError("Response too large")
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))

        if dev_url_base:
            _base = dev_url_base.rstrip("/")
            releases_url = _base + "/repos/VRC-Staples/Elastic-Clothing-Fit/releases/latest"
            nightly_url = _base + "/repos/VRC-Staples/Elastic-Clothing-Fit/releases/tags/nightly"
        else:
            releases_url = RELEASES_URL
            nightly_url = NIGHTLY_URL

        installed_channel = _installed_channel()
        remote_ts = ""

        if use_nightly:
            data = _fetch(nightly_url)
            assets = data.get("assets", [])
            remote_version, zip_url, remote_ts = _parse_nightly_asset(assets)
            if remote_version is None or not zip_url:
                if _owner.check_failed(lifetime, "No nightly zip asset found"):
                    _schedule_redraw()
                return
            blender_min = _parse_blender_min(data.get("body", ""))
            tag_name = data.get("tag_name", "nightly")
        else:
            data = _fetch(releases_url)
            tag_name = data.get("tag_name", "")
            if not tag_name:
                if _owner.check_failed(lifetime, "No releases found"):
                    _schedule_redraw()
                return
            remote_version = _parse_version(tag_name)
            if remote_version is None:
                if _owner.check_failed(lifetime, f"Could not parse version: {tag_name}"):
                    _schedule_redraw()
                return
            assets = data.get("assets", [])
            zip_url = ""
            for asset in assets:
                name = asset.get("name", "")
                if name.endswith(".zip"):
                    zip_url = asset.get("browser_download_url", "")
                    break
            blender_min = _parse_blender_min(data.get("body", ""))

        if not zip_url:
            if _owner.check_failed(lifetime, "No zip asset in release"):
                _schedule_redraw()
            return

        valid_domains = _VALID_DOWNLOAD_DOMAINS + (("http://localhost",) if _is_dev_mode() else ())
        if not any(zip_url.startswith(d) for d in valid_domains):
            if _owner.check_failed(lifetime, "Unexpected download URL domain"):
                _schedule_redraw()
            return

        body = data.get("body", "") or ""
        sha256_match = _SHA256_RE.search(body)

        if use_nightly:
            if remote_version > current:
                status = "available"
            elif remote_version == current and installed_channel == "nightly":
                installed_ts = _installed_nightly_ts()
                status = "available" if remote_ts > installed_ts else "up_to_date"
            else:
                status = "available" if remote_version >= current else "up_to_date"
        else:
            if installed_channel == "nightly" and remote_version >= current:
                status = "available"
            elif remote_version > current:
                status = "available"
            else:
                status = "up_to_date"

        release = _Release(
            tag=tag_name,
            version=remote_version,
            url=zip_url,
            expected_sha256=sha256_match.group(1).lower() if sha256_match else None,
            blender_min=blender_min,
            blender_blocked=bool(blender_min and blender_version < blender_min),
        )
        published = _owner.publish_check(lifetime, release, status)
    except Exception as exc:
        published = _owner.check_failed(lifetime, str(exc)[:120])

    if published:
        _schedule_redraw()


def download_and_prepare():
    """Spawn a background thread that streams the release zip to disk.

    Updates _state['progress'] as the download proceeds and schedules
    panel redraws so the user sees a live percentage.
    Re-entry guarded: a second call while a download is in-flight is a no-op.
    No-op in headless/background mode for the same reason as check_for_update.
    """
    if not can_download():
        return
    scripts_dir = bpy.utils.user_resource("SCRIPTS")
    if _owner.start_download(_download_thread, scripts_dir):
        _schedule_redraw()


def _download_thread(scripts_dir, attempt):
    zip_path = ""
    if attempt.lifetime.is_set():
        return
    try:
        tag = attempt.release.tag
        url = attempt.release.url
        cache_dir = os.path.join(scripts_dir, "efit_update_cache")
        os.makedirs(cache_dir, exist_ok=True)
        if not _SAFE_TAG_RE.match(tag):
            if _owner.download_failed(attempt, "Invalid tag format"):
                _schedule_redraw()
            return
        zip_path = os.path.join(cache_dir, f"ElasticClothingFit-{tag}.zip")

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ElasticClothingFit-Updater",
                "Accept-Encoding": "gzip",
            },
        )

        def _open(req):
            opener = urllib.request.build_opener(_AllowlistRedirectHandler)
            resp = _urlopen_with_retry(opener, req=req, timeout=60, cancellation=attempt.lifetime)
            if resp.headers.get("Content-Encoding") == "gzip":
                return gzip.GzipFile(fileobj=resp)
            return resp

        resp = _open(req)

        total = int(resp.headers.get("Content-Length", 0) or 0)
        chunk_size = 65536

        h = hashlib.sha256()

        downloaded = 0
        _last_redraw_pct = 0.0
        with contextlib.closing(resp), open(zip_path, "wb") as fh:
            while True:
                chunk = resp.read(chunk_size)
                if attempt.lifetime.is_set():
                    break
                if not chunk:
                    break
                fh.write(chunk)
                h.update(chunk)
                downloaded += len(chunk)
                if downloaded > MAX_DOWNLOAD_BYTES:
                    fh.close()
                    try:
                        os.remove(zip_path)
                    except OSError:
                        pass
                    if _owner.download_failed(attempt, "Download too large"):
                        _schedule_redraw()
                    return
                progress = downloaded / total if total > 0 else 0.0
                if not _owner.publish_progress(attempt, progress):
                    break
                if progress - _last_redraw_pct >= 0.05:
                    _schedule_redraw()
                    _last_redraw_pct = progress

        if attempt.lifetime.is_set():
            with contextlib.suppress(OSError):
                os.remove(zip_path)
            return

        expected = attempt.release.expected_sha256
        if expected:
            if h.hexdigest() != expected:
                try:
                    os.remove(zip_path)
                except OSError:
                    pass
                if _owner.download_failed(attempt, "SHA-256 mismatch -- download may be corrupt"):
                    _schedule_redraw()
                return
        else:
            if _owner.download_failed(attempt, "Release has no SHA-256 hash \u2014 cannot verify download integrity"):
                _schedule_redraw()
            return

        published = _owner.complete_download(attempt, zip_path)
        if not published:
            with contextlib.suppress(OSError):
                os.remove(zip_path)
            return

        try:
            from . import panels as _panels

            _panels._refresh_nightly_content()
        except Exception:
            pass

    except Exception as exc:
        if zip_path and os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass
        published = _owner.download_failed(attempt, str(exc)[:120])

    if published:
        _schedule_redraw()


def _cleanup_install_files(script_path="", sidecar_path=""):
    for p in (script_path, sidecar_path):
        if p:
            try:
                os.remove(p)
            except OSError:
                pass


def install_and_restart(reopen_filepath=""):
    """Write a one-shot startup script and relaunch Blender.

    The startup script installs the downloaded zip.
    If reopen_filepath is provided the startup script will reopen that
    .blend file after the addon is installed.

    Paths are serialised via a JSON sidecar file (_efit_update_paths.json)
    written atomically with os.replace() — no path embedding in the script
    source string.  The static template script reads the sidecar at timer
    callback time (deferred), not at import time.

    Called on the main thread from the operator.
    """
    ready = _owner.ready_archive()
    if ready is None or not os.path.isfile(ready.path):
        _owner.archive_missing(ready)
        return

    startup_dir = os.path.join(bpy.utils.user_resource("SCRIPTS"), "startup")
    script_path = os.path.join(startup_dir, "_efit_pending_update.py")
    sidecar_path = os.path.join(startup_dir, "_efit_update_paths.json")

    sidecar_data = {
        "zip_path": ready.path,
        "reopen_filepath": reopen_filepath,
        "expected_sha256": ready.release.expected_sha256,
        "max_archive_bytes": MAX_DOWNLOAD_BYTES,
    }
    tmp_sidecar = sidecar_path + ".tmp"
    tmp_script = script_path + ".tmp"
    try:
        script_src = Path(__file__).with_name("update_handoff.py").read_bytes()
        os.makedirs(startup_dir, exist_ok=True)
        Path(tmp_script).write_bytes(script_src)
        Path(tmp_sidecar).write_text(json.dumps(sidecar_data), encoding="utf-8")
        os.replace(tmp_sidecar, sidecar_path)
        os.replace(tmp_script, script_path)
    except OSError as exc:
        _cleanup_install_files(tmp_script, tmp_sidecar)
        _cleanup_install_files(script_path, sidecar_path)
        _owner.fail(f"Could not prepare update restart: {exc}")
        return

    if not os.path.isfile(bpy.app.binary_path):
        _owner.fail(f"Blender binary not found: {bpy.app.binary_path}")
        _cleanup_install_files(script_path, sidecar_path)
        return

    if _owner.ready_archive() is not ready:
        _cleanup_install_files(script_path, sidecar_path)
        return

    # On Windows, DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP prevent the child
    # from being killed when the parent process exits via quit_blender().
    try:
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([bpy.app.binary_path], **kwargs)
    except Exception as exc:
        _owner.fail(f"Could not launch Blender: {exc}")
        _cleanup_install_files(script_path, sidecar_path)
        return

    bpy.ops.wm.quit_blender()
