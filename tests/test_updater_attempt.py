import gzip
import hashlib
import importlib
import importlib.util
import io
import json
import os
import runpy
import subprocess
from pathlib import Path
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest

from tools import deploy


ARCHIVE_A = b"known release A archive bytes"
ARCHIVE_B = b"different release B archive bytes"
URL_A = "https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/download/v9.0.0/release.zip"
URL_B = "https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/download/v9.1.0/release.zip"
RELEASE_A = {
    "tag": "v9.0.0",
    "version": (9, 0, 0),
    "url": URL_A,
    "expected_sha256": hashlib.sha256(ARCHIVE_A).hexdigest(),
    "blender_min": (4, 2, 0),
    "blender_min_required": (4, 2, 0),
    "blender_blocked": False,
}
RELEASE_B = {
    "tag": "v9.1.0",
    "version": (9, 1, 0),
    "url": URL_B,
    "expected_sha256": hashlib.sha256(ARCHIVE_B).hexdigest(),
    "blender_min": (6, 0, 0),
    "blender_min_required": (6, 0, 0),
    "blender_blocked": True,
}


def release(tag, archive, blender_min="4.2.0"):
    return {
        "tag_name": tag,
        "body": "SHA256: " + hashlib.sha256(archive).hexdigest() + "\nBLENDER_MIN=" + blender_min,
        "assets": [
            {
                "name": f"ElasticClothingFit-{tag}.zip",
                "browser_download_url": f"https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/download/{tag}/release.zip",
            }
        ],
    }


class Response(io.BytesIO):
    def __init__(self, body, transport=None):
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body))}
        self.transport = transport

    def read(self, size: int | None = -1):
        if self.transport is not None:
            self.transport.started.set()
            assert self.transport.resume.wait(10), "Controlled download was not released"
        return super().read(size)


class Transport:
    def __init__(self, production_retry):
        self.production_retry = production_retry
        self.release = release("v9.0.0", ARCHIVE_A)
        self.archives = {URL_A: ARCHIVE_A, URL_B: ARCHIVE_B}
        self.started = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        self.download_requests = 0
        self.check_urls = []
        self.check_started = threading.Event()
        self.check_resume = threading.Event()
        self.check_resume.set()

    def open(self, _opener, *, req, timeout, cancellation=None):
        if req.full_url.startswith("https://api.github.com/"):
            self.check_urls.append(req.full_url)
            self.check_started.set()
            assert self.check_resume.wait(10), "Controlled discovery was not released"
            return Response(json.dumps(self.release).encode())
        assert req.full_url in self.archives
        self.download_requests += 1
        return Response(self.archives[req.full_url], self)


def finished(thread):
    thread.join(10)
    assert not thread.is_alive(), "Updater worker did not finish"


@pytest.fixture
def subject(monkeypatch, tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    worker_bpy_accesses = []

    class MainThreadBlender(SimpleNamespace):
        def __getattribute__(self, name):
            if threading.current_thread() is not threading.main_thread():
                worker_bpy_accesses.append(name)
            return super().__getattribute__(name)

    callbacks = []
    timers = SimpleNamespace(register=lambda callback, **kwargs: callbacks.append(callback), is_registered=callbacks.__contains__)
    bpy = MainThreadBlender(
        app=SimpleNamespace(background=False, online_access=True, version=(5, 2, 0), binary_path=sys.executable, timers=timers),
        utils=SimpleNamespace(user_resource=lambda kind: str(scripts)),
        data=SimpleNamespace(filepath="", is_dirty=False),
        context=SimpleNamespace(scene=SimpleNamespace(efit_props=SimpleNamespace(use_nightly_channel=False, dev_update_url=""))),
        ops=SimpleNamespace(wm=SimpleNamespace(quit_blender=lambda: pytest.fail("Unexpected quit"))),
    )
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    for name in tuple(sys.modules):
        if name == "elastic_fit" or name.startswith("elastic_fit."):
            monkeypatch.delitem(sys.modules, name)
    addon_dir = Path(__file__).resolve().parents[1] / "elastic_fit"
    package = ModuleType("ecf_updater_subject")
    package.__path__ = [str(addon_dir)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, package.__name__ + ".panels", SimpleNamespace(_refresh_nightly_content=lambda: None))
    spec = importlib.util.spec_from_file_location(package.__name__ + ".updater", addon_dir / "updater.py")
    assert spec is not None and spec.loader is not None
    updater = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, updater)
    spec.loader.exec_module(updater)
    transport = Transport(updater._urlopen_with_retry)
    monkeypatch.setattr(updater, "_urlopen_with_retry", transport.open)
    try:
        yield updater, transport, scripts
    finally:
        transport.resume.set()
        transport.check_resume.set()
        for thread in [updater._owner.check_thread, updater._owner.download_thread]:
            if thread is not None:
                finished(thread)
        sys.modules.pop(package.__name__ + "._release", None)
        sys.modules.pop(package.__name__ + ".update_handoff", None)
        assert not worker_bpy_accesses, f"Updater worker accessed bpy: {worker_bpy_accesses}"


def discover(updater):
    updater.check_for_update()
    finished(updater._owner.check_thread)
    assert updater.get_status() == "available"


def download(updater):
    updater.download_and_prepare()
    finished(updater._owner.download_thread)


def test_matching_bytes_are_ready_for_the_selected_release(subject):
    updater, transport, _ = subject
    discover(updater)
    download(updater)
    state = updater.get_state()
    assert state["status"] == "ready"
    assert state["tag"] == "v9.0.0"
    assert Path(state["zip_path"]).read_bytes() == ARCHIVE_A
    assert state["expected_sha256"] == hashlib.sha256(ARCHIVE_A).hexdigest()
    assert state["progress"] == 1.0
    assert state["install_tag"] == "v9.0.0" and updater.can_install()
    assert not state["can_download"] and not updater.can_download()
    assert transport.download_requests == 1


@pytest.mark.parametrize("nightly", [False, True], ids=["stable", "nightly"])
@pytest.mark.parametrize("scenario", ["matching", "changed", "unsupported"])
def test_update_attempt_uses_generated_archive_metadata(subject, monkeypatch, tmp_path, nightly, scenario, native_artifacts):
    updater, transport, _ = subject
    addon = tmp_path / "elastic_fit"
    addon.mkdir()
    (addon / "__init__.py").write_text(
        'bl_info = {"version": (9, 0, 0), "blender": (5, 2, 0)}\nraise RuntimeError("Archive metadata must not execute add-on code")\n',
        encoding="utf-8",
    )
    init_file = tmp_path / "source.py"
    init_file.write_text('bl_info = {"version": (9, 0, 0), "blender": (3, 2, 0)}', encoding="utf-8")
    monkeypatch.setattr(deploy, "_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "_ADDON_DIR", addon)
    monkeypatch.setattr(deploy, "_INIT_PY", init_file)
    metadata_path = tmp_path / "archive-metadata.txt"
    argv = ["deploy.py", "build", "--skip-test", "--native-dir", str(native_artifacts), "--release-metadata", str(metadata_path)]
    if nightly:
        argv.append("--nightly")
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as result:
        deploy.main()
    assert result.value.code == 0
    (archive_path,) = tmp_path.glob("ElasticClothingFit-*.zip")
    packed_bytes = archive_path.read_bytes()

    tag = "nightly" if nightly else "v9.0.0"
    updater.bpy.context.scene.efit_props.use_nightly_channel = nightly
    transport.release = {
        "tag_name": tag,
        "body": metadata_path.read_text(encoding="utf-8"),
        "assets": [{"name": archive_path.name, "browser_download_url": URL_A}],
    }
    transport.archives[URL_A] = packed_bytes + b"changed" if scenario == "changed" else packed_bytes
    if scenario == "unsupported":
        updater.bpy.app.version = (5, 1, 99)

    discover(updater)
    state = updater.get_state()
    assert state["blender_min"] == (5, 2, 0)
    assert state["expected_sha256"] == hashlib.sha256(packed_bytes).hexdigest()
    if scenario == "unsupported":
        assert not updater.can_download()
        updater.download_and_prepare()
        assert updater._owner.download_thread is None
        assert not updater.can_install()
        return

    download(updater)
    state = updater.get_state()
    if scenario == "changed":
        assert state["status"] == "error" and "SHA-256 mismatch" in state["error"]
        assert not updater.can_install()
    else:
        assert state["status"] == "ready" and state["install_tag"] == tag
        assert Path(state["zip_path"]).read_bytes() == packed_bytes
        assert updater.can_install()


@pytest.mark.parametrize("tag", ["not-nightly", "nightly-other", "nightly/../../unrelated", "v9.0.0-other", "v9.0.0"])
def test_unrecognized_nightly_tag_is_refused_before_archive_transfer(subject, tag):
    updater, transport, scripts = subject
    updater.bpy.context.scene.efit_props.use_nightly_channel = True
    transport.release = release(tag, ARCHIVE_A)
    transport.release["assets"] = [{"name": "ElasticClothingFit-v9.0.0-nightly-202611011200.zip", "browser_download_url": URL_A}]

    updater.check_for_update()
    finished(updater._owner.check_thread)
    assert not updater.can_download()
    updater.download_and_prepare()

    state = updater.get_state()
    assert state["status"] == "error" and state["error"] == "Invalid tag format"
    assert not state["zip_path"] and not updater.can_install()
    assert transport.download_requests == 0
    assert not list(scripts.rglob("*.zip"))


@pytest.mark.parametrize("digest", [None, "0" * 64])
def test_missing_or_wrong_digest_never_publishes_readiness(subject, digest, monkeypatch):
    updater, transport, _ = subject
    transport.release["body"] = "" if digest is None else "SHA256: " + digest
    discover(updater)
    download(updater)
    state = updater.get_state()
    assert state["status"] == "error"
    assert not state["transfer_tag"]
    assert state["zip_path"] == ""
    expected_error = "Release has no SHA-256 hash" if digest is None else "SHA-256 mismatch"
    assert expected_error in state["error"]
    assert transport.download_requests == int(digest is not None)
    assert not list(subject[2].rglob("*.zip"))
    launches = []

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: launches.append(args))
    updater.install_and_restart()
    assert not launches
    assert updater.get_status() == "error"
    assert not (subject[2] / "startup").exists()
    assert not updater.can_install() and not state["install_tag"]


@pytest.mark.parametrize("extra_bytes, expected_status", [(0, "available"), (1, "error")], ids=["at-limit", "over-limit"])
def test_plain_release_metadata_size_limit(subject, monkeypatch, extra_bytes, expected_status):
    updater, transport, _ = subject
    payload = json.dumps(transport.release).encode()
    response = Response(payload + b" " * extra_bytes)
    monkeypatch.setattr(updater, "MAX_JSON_BYTES", len(payload))
    monkeypatch.setattr(updater, "_urlopen_with_retry", lambda *_args, **_kwargs: response)

    updater.check_for_update()
    finished(updater._owner.check_thread)

    assert updater.get_status() == expected_status
    assert response.closed
    if expected_status == "error":
        assert not updater.can_download()


@pytest.mark.parametrize(
    ("size", "advertised_length", "expected_status"),
    [(31, None, "ready"), (32, 32, "ready"), (33, 32, "error"), (33, None, "error")],
    ids=["below-limit", "at-limit", "understated-length", "unknown-length"],
)
def test_archive_size_limit_uses_bytes_received(subject, monkeypatch, size, advertised_length, expected_status):
    updater, transport, scripts = subject
    archive = b"a" * size
    transport.release = release("v9.0.0", archive)
    discover(updater)
    response = Response(archive)
    response.headers = {} if advertised_length is None else {"Content-Length": str(advertised_length)}
    monkeypatch.setattr(updater, "MAX_DOWNLOAD_BYTES", 32)
    monkeypatch.setattr(updater, "_urlopen_with_retry", lambda *_args, **_kwargs: response)

    download(updater)

    state = updater.get_state()
    assert state["status"] == expected_status
    assert response.closed
    if expected_status == "ready":
        assert updater.can_install() and Path(state["zip_path"]).read_bytes() == archive
    else:
        assert state["error"] == "Download too large"
        assert not updater.can_install() and not state["zip_path"]
        assert not list((scripts / "efit_update_cache").glob("*.zip"))


@pytest.mark.parametrize(
    ("url", "reason"),
    [("ftp://localhost", "scheme must be http or https"), ("https://example.invalid", "host must be localhost")],
)
def test_discovery_rejects_disallowed_dev_urls_before_transport(subject, monkeypatch, url, reason):
    updater, _, _ = subject
    updater.bpy.context.scene.efit_props.dev_update_url = url
    monkeypatch.setattr(updater, "_is_dev_mode", lambda: True)
    requests = []

    def record_request(*args, **kwargs):
        requests.append((args, kwargs))
        raise OSError("Test transport does not make requests")

    monkeypatch.setattr(updater, "_urlopen_with_retry", record_request)
    updater.check_for_update()
    if (worker := updater._owner.check_thread) is not None:
        finished(worker)

    state = updater.get_state()
    assert state["status"] == "error"
    assert reason in state["error"]
    assert not requests


def test_discovery_caps_inflated_metadata(subject, monkeypatch):
    updater, transport, _ = subject
    payload = json.dumps(transport.release).encode() + b" " * 2048
    response = Response(gzip.compress(payload))
    response.headers["Content-Encoding"] = "gzip"
    monkeypatch.setattr(updater, "MAX_JSON_BYTES", len(payload) - 1)
    monkeypatch.setattr(updater, "_urlopen_with_retry", lambda *_args, **_kwargs: response)
    updater.check_for_update()
    finished(updater._owner.check_thread)
    assert updater.get_state()["error"] == "Response too large" and not updater.can_download()
    assert response.closed


@pytest.mark.parametrize("limit", [len(ARCHIVE_A), len(ARCHIVE_A) - 1])
def test_gzip_download_verifies_and_limits_decoded_archive(subject, monkeypatch, limit):
    updater, transport, scripts = subject
    transport.release = release("V9.0.0", ARCHIVE_A)
    discover(updater)
    response = Response(gzip.compress(ARCHIVE_A))
    response.headers["Content-Encoding"] = "gzip"
    monkeypatch.setattr(updater, "MAX_DOWNLOAD_BYTES", limit)
    monkeypatch.setattr(updater, "_urlopen_with_retry", lambda *_args, **_kwargs: response)
    download(updater)
    assert response.closed
    if limit == len(ARCHIVE_A):
        assert updater.can_install() and Path(updater.get_state()["zip_path"]).read_bytes() == ARCHIVE_A
    else:
        assert updater.get_state()["error"] == "Download too large"
        assert not updater.can_install() and not list(scripts.rglob("*.zip"))


def test_offline_blender_does_not_contact_release_or_download_servers(subject):
    updater, transport, _ = subject
    discover(updater)
    updater.bpy.app.online_access = False
    assert not updater.get_state()["can_download"] and not updater.can_download()
    updater.download_and_prepare()
    updater.check_for_update()
    assert transport.download_requests == 0 and len(transport.check_urls) == 1
    assert updater.get_status() == "error"


def test_github_release_asset_redirect_is_allowed_but_not_a_lookalike(subject):
    updater, _, _ = subject
    handler = updater._AllowlistRedirectHandler()
    req = updater.urllib.request.Request(URL_A)
    url = "https://release-assets.githubusercontent.com/github-production-release-asset/download"
    assert handler.redirect_request(req, None, 302, "", {}, url).full_url == url
    with pytest.raises(updater.urllib.error.URLError):
        handler.redirect_request(req, None, 302, "", {}, url.replace(".com/", ".com.invalid/"))


def test_development_download_requires_an_exact_localhost_name(subject, monkeypatch):
    updater, transport, _ = subject
    updater.bpy.context.scene.efit_props.dev_update_url = "http://localhost:8888"
    monkeypatch.setattr(updater, "_is_dev_mode", lambda: True)
    transport.release["assets"][0]["browser_download_url"] = "http://localhost.example.invalid/release.zip"
    monkeypatch.setattr(updater, "_urlopen_with_retry", lambda *_args, **_kwargs: Response(json.dumps(transport.release).encode()))
    updater.check_for_update()
    finished(updater._owner.check_thread)
    assert updater.get_state()["error"] == "Unexpected download URL domain" and not updater.can_download()


def test_failed_same_tag_download_never_overwrites_the_previous_archive(subject):
    updater, transport, _ = subject
    discover(updater)
    download(updater)
    previous = Path(updater.get_state()["zip_path"])
    transport.archives[URL_A] = ARCHIVE_B
    discover(updater)
    download(updater)
    assert not updater.can_install() and updater.get_status() == "error"
    assert previous.read_bytes() == ARCHIVE_A
    assert list(previous.parent.glob("*.zip")) == [previous]


def test_repeated_request_during_download_does_not_start_another_transfer(subject):
    updater, transport, _ = subject
    discover(updater)
    transport.resume.clear()
    updater.download_and_prepare()
    assert transport.started.wait(10)
    updater.download_and_prepare()
    transport.resume.set()
    finished(updater._owner.download_thread)
    assert updater.get_status() == "ready"
    assert transport.download_requests == 1


def test_later_discovery_does_not_replace_the_active_release_digest(subject):
    updater, transport, _ = subject
    discover(updater)
    transport.resume.clear()
    updater.download_and_prepare()
    assert transport.started.wait(10)
    transport.release = release("v9.1.0", ARCHIVE_B, blender_min="6.0.0")
    updater.check_for_update()
    finished(updater._owner.check_thread)
    displayed = updater.get_state()
    assert {key: displayed[key] for key in RELEASE_B} == RELEASE_B
    transport.resume.set()
    finished(updater._owner.download_thread)
    state = updater.get_state()
    assert state["status"] == "ready", (state["status"], state["tag"], state["error"], state["expected_sha256"])
    assert {key: state[key] for key in RELEASE_A} == RELEASE_A
    assert Path(state["zip_path"]).read_bytes() == ARCHIVE_A


def test_rediscovery_does_not_hide_advancing_transfer_progress(subject, monkeypatch):
    updater, transport, _ = subject
    discover(updater)
    first_read = threading.Event()
    advance = threading.Event()
    next_read = threading.Event()
    finish = threading.Event()
    response = Response(ARCHIVE_A)
    read = response.read

    def read_chunk(size: int | None = -1) -> bytes:
        if response.tell() == 0:
            first_read.set()
            assert advance.wait(10)
            return read(8)
        next_read.set()
        assert finish.wait(10)
        return read(size)

    response.read = read_chunk

    def open_release(opener, **kwargs):
        if kwargs["req"].full_url == URL_A:
            transport.download_requests += 1
            return response
        return transport.open(opener, **kwargs)

    monkeypatch.setattr(updater, "_urlopen_with_retry", open_release)
    updater.download_and_prepare()
    try:
        assert first_read.wait(10)
        transport.release = release("v9.1.0", ARCHIVE_B)
        updater.check_for_update()
        finished(updater._owner.check_thread)
        state = updater.get_state()
        assert state["tag"] == "v9.1.0"
        assert state["transfer_tag"] == "v9.0.0" and state["progress"] == 0.0
        assert not state["can_download"]
        advance.set()
        assert next_read.wait(10)
        state = updater.get_state()
        assert state["tag"] == "v9.1.0" and state["transfer_tag"] == "v9.0.0"
        assert state["progress"] == 8 / len(ARCHIVE_A)
        updater.download_and_prepare()
        assert not updater.can_download()
    finally:
        advance.set()
        finish.set()
    finished(updater._owner.download_thread)
    state = updater.get_state()
    assert not state["transfer_tag"] and state["install_tag"] == "v9.0.0"
    assert transport.download_requests == 1
    assert Path(state["zip_path"]).read_bytes() == ARCHIVE_A


def test_incompatible_release_cannot_start_a_download(subject):
    updater, transport, scripts = subject
    transport.release = release("v9.1.0", ARCHIVE_B, blender_min="6.0.0")
    discover(updater)
    assert updater.get_state()["blender_blocked"]
    assert not updater.get_state()["can_download"] and not updater.can_download()

    updater.download_and_prepare()

    assert transport.download_requests == 0
    assert not (scripts / "efit_update_cache").exists()


@pytest.mark.parametrize("reregister", [False, True])
def test_unregister_cancellation_prevents_a_blocked_worker_publishing_ready(subject, reregister):
    updater, transport, scripts = subject
    discover(updater)
    transport.resume.clear()
    updater.download_and_prepare()
    assert transport.started.wait(10)
    updater.shutdown()
    if reregister:
        updater.activate()
        discover(updater)
        assert not updater.can_download(), "Retired same-tag download still owns the shared path"
        updater.download_and_prepare()
        assert updater.get_status() == "available"
    transport.resume.set()
    finished(updater._owner.download_thread)
    state = updater.get_state()
    assert state["status"] != "ready", (state["status"], state["tag"], bool(state["zip_path"]))
    assert not state["transfer_tag"]
    assert not updater.can_install() and not state["install_tag"]
    assert state["zip_path"] == ""
    assert transport.download_requests == 1
    assert not list((scripts / "efit_update_cache").glob("*.zip"))


def test_fresh_registration_discovers_before_retired_worker_finishes(subject, monkeypatch):
    updater, transport, _ = subject
    entered, resume = threading.Event(), threading.Event()
    retired_lifetime = updater._owner.lifetime

    def lookup(opener, *, req, timeout, cancellation=None):
        if cancellation is retired_lifetime:
            entered.set()
            assert resume.wait(10)
            return Response(json.dumps(release("v9.0.0", ARCHIVE_A)).encode())
        return transport.open(opener, req=req, timeout=timeout, cancellation=cancellation)

    monkeypatch.setattr(updater, "_urlopen_with_retry", lookup)
    updater.check_for_update()
    old_thread = updater._owner.check_thread
    try:
        assert entered.wait(10)
        updater.shutdown()
        updater.activate()
        transport.release = release("v9.1.0", ARCHIVE_B)
        updater.check_for_update()
        new_thread = updater._owner.check_thread
        assert new_thread is not None and new_thread is not old_thread, "Retired discovery blocked a new check"
        finished(new_thread)
        assert updater.get_state()["tag"] == "v9.1.0"
    finally:
        resume.set()
        finished(old_thread)
    assert updater.get_state()["tag"] == "v9.1.0"


def test_retry_wait_uses_the_retired_lifetime_after_registration_changes(subject):
    updater, transport, _ = subject
    retired = updater._owner.lifetime
    updater.shutdown()
    updater.activate()
    calls = []

    def unavailable(request, timeout):
        calls.append(request)
        raise updater.urllib.error.URLError(OSError("controlled unavailable transport"))

    result = transport.production_retry(SimpleNamespace(open=unavailable), req="controlled request", cancellation=retired)
    assert result is None
    assert calls == ["controlled request"]
    assert not updater._owner.lifetime.is_set()


@pytest.mark.parametrize("download", [False, True])
def test_retired_worker_does_not_retry_under_a_new_registration(subject, monkeypatch, download):
    updater, transport, scripts = subject
    discover(updater)
    started, resume = threading.Event(), threading.Event()
    requests = []

    def unavailable(request, timeout):
        requests.append(request.full_url)
        started.set()
        assert resume.wait(10), "Controlled connection was not released"
        raise updater.urllib.error.URLError(OSError("controlled unavailable transport"))

    monkeypatch.setattr(updater, "_urlopen_with_retry", transport.production_retry)
    monkeypatch.setattr(updater.urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=unavailable))
    if download:
        updater.download_and_prepare()
        thread = updater._owner.download_thread
    else:
        updater.check_for_update()
        thread = updater._owner.check_thread
    try:
        assert started.wait(10), "Worker did not start its connection"
        updater.shutdown()
        updater.activate()
    finally:
        resume.set()
    finished(thread)
    assert len(requests) == 1
    assert updater.get_status() == "idle"
    assert updater.get_state()["zip_path"] == ""
    assert not list((scripts / "efit_update_cache").glob("*.zip"))


def test_retry_keeps_three_attempts_and_the_existing_backoff(subject):
    updater, transport, _ = subject
    calls, waits = [], []
    expected = object()

    def flaky(request, timeout):
        calls.append(request)
        if len(calls) < 3:
            raise updater.urllib.error.URLError(OSError("controlled unavailable transport"))
        return expected

    def wait(timeout):
        waits.append(timeout)
        return False

    result = transport.production_retry(SimpleNamespace(open=flaky), req="controlled request", cancellation=SimpleNamespace(wait=wait))
    assert result is expected
    assert calls == ["controlled request"] * 3
    assert waits == [1, 2]


def test_unregister_during_preparation_prevents_install_handoff(subject, monkeypatch):
    updater, _, scripts = subject
    discover(updater)
    download(updater)
    prepare = updater.update_handoff.prepare
    launches = []

    def unregister_after_script_write(*args):
        result = prepare(*args)
        updater.shutdown()
        return result

    monkeypatch.setattr(updater.update_handoff, "prepare", unregister_after_script_write)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: launches.append(args))
    updater.install_and_restart()
    assert not launches
    assert updater.get_status() == "idle"
    assert not (scripts / "startup").exists()
    assert not (scripts / "efit_update_cache" / "restart").exists()


def test_install_handoff_keeps_verified_digest_after_another_discovery(subject, monkeypatch):
    updater, transport, scripts = subject
    discover(updater)
    download(updater)
    verified_path = updater.get_state()["zip_path"]
    transport.release = release("v9.1.0", ARCHIVE_B, blender_min="6.0.0")
    discover(updater)
    displayed = updater.get_state()
    assert {key: displayed[key] for key in RELEASE_B} == RELEASE_B
    assert not displayed["can_download"] and not updater.can_download()
    assert displayed["install_tag"] == "v9.0.0" and updater.can_install()
    observed = {}

    def observe_launch(*args, **kwargs):
        observed.update(json.loads(kwargs["env"]["ECF_RESTART_REQUEST"]))
        raise OSError("controlled observation")

    monkeypatch.setattr(subprocess, "Popen", observe_launch)
    updater.install_and_restart()
    assert observed["zip_path"] == verified_path
    assert observed["expected_sha256"] == hashlib.sha256(ARCHIVE_A).hexdigest()
    assert Path(verified_path).read_bytes() == ARCHIVE_A
    assert not (scripts / "startup").exists()
    assert not (scripts / "efit_update_cache" / "restart").exists()


def _capture_launch(launches):
    def launch(argv, *, env, **kwargs):
        launches.append((argv, env))
        return SimpleNamespace(pid=os.getpid())

    return launch


def _start_child(monkeypatch, command, env):
    assert command[0] == sys.executable
    with monkeypatch.context() as child:
        child.setenv("ECF_RESTART_REQUEST", env["ECF_RESTART_REQUEST"])
        for option, script in zip(command[1::2], command[2::2], strict=True):
            assert option == "--python"
            runpy.run_path(script, run_name="__main__")
        assert "ECF_RESTART_REQUEST" not in os.environ


@pytest.mark.parametrize("scenario", [
    "success", "before-staging", "during-install", "install-refused", "dirty-at-start", "opened-before-install",
    "dirty-during-install", "dirty-before-reopen", "opened-before-reopen", "removed-on-disk", "replaced-on-disk",
])
def test_restart_installs_only_verified_bytes_and_reopens_working_file(subject, monkeypatch, scenario):
    updater, _, scripts = subject
    discover(updater)
    download(updater)
    archive = Path(updater.get_state()["zip_path"])
    launches = []
    working_file = scripts.parent / "Avatar Project" / "Working copy.blend"
    working_file.parent.mkdir()
    working_file.touch()
    effects = []
    callbacks = []

    def launch(argv, *, env, **kwargs):
        effects.append(("launch",))
        assert "ECF_RESTART_REQUEST" not in os.environ
        assert Path(argv[-1]).is_file() and str(working_file) not in argv
        launches.append((argv, env))
        return SimpleNamespace(pid=os.getpid())

    def install(*, overwrite, filepath):
        if scenario == "during-install":
            archive.write_bytes(ARCHIVE_B)
        elif scenario == "dirty-during-install":
            updater.bpy.data.is_dirty = True
        effects.append(("install", Path(filepath).read_bytes()))
        return {"CANCELLED"} if scenario == "install-refused" else {"FINISHED"}

    def reopen(*, filepath):
        effects.append(("reopen", filepath))
        return {"FINISHED"}

    wm = updater.bpy.ops.wm
    preferences = SimpleNamespace(addon_install=install, addon_enable=lambda *, module: {"FINISHED"})
    monkeypatch.setattr(updater.bpy.ops, "preferences", preferences, raising=False)
    monkeypatch.setattr(wm, "save_userpref", lambda: {"FINISHED"}, raising=False)
    monkeypatch.setattr(wm, "open_mainfile", reopen, raising=False)
    monkeypatch.setattr(wm, "quit_blender", lambda: effects.append(("quit",)))
    monkeypatch.setattr(updater.bpy.app, "timers", SimpleNamespace(register=lambda callback, **kwargs: callbacks.append(callback)))
    monkeypatch.setattr(subprocess, "Popen", launch)

    monkeypatch.delenv("ECF_RESTART_REQUEST", raising=False)
    assert updater.install_and_restart(reopen_filepath=str(working_file))
    expected = [("launch",), ("quit",)]
    assert effects == expected and not (scripts / "startup").exists()
    if scenario == "before-staging":
        archive.write_bytes(ARCHIVE_B)
    if scenario == "dirty-at-start":
        updater.bpy.data.is_dirty = True
    _start_child(monkeypatch, *launches.pop())
    if scenario == "opened-before-install":
        updater.bpy.data.filepath = "other.blend"
    if scenario == "dirty-at-start":
        updater.bpy.data.is_dirty = False
    assert len(callbacks) == 1
    callbacks.pop()()

    if scenario != "before-staging":
        expected.append(("install", ARCHIVE_A))
    assert effects == expected
    if scenario in {"before-staging", "during-install"}:
        assert archive.read_bytes() == ARCHIVE_B
    elif scenario == "install-refused":
        assert archive.read_bytes() == ARCHIVE_A
    else:
        assert not archive.exists()
    assert not (archive.parent / "restart").exists()

    if scenario in {"dirty-at-start", "opened-before-install", "dirty-during-install"}:
        assert not callbacks
        return
    assert len(callbacks) == 1, "Restart should schedule reopening after the update attempt"
    if scenario == "dirty-before-reopen":
        updater.bpy.data.is_dirty = True
    elif scenario == "opened-before-reopen":
        updater.bpy.data.filepath = "other.blend"
    elif scenario == "removed-on-disk":
        working_file.unlink()
    elif scenario == "replaced-on-disk":
        working_file.write_bytes(b"other work")
    else:
        expected.append(("reopen", str(working_file)))
    reopen_once = callbacks.pop()
    reopen_once()
    updater.bpy.data.filepath = ""
    updater.bpy.data.is_dirty = False
    reopen_once()
    assert effects == expected and not callbacks


def test_restart_replay_cannot_install_or_clean_up_a_retry_of_the_same_archive(subject, monkeypatch):
    updater, _, _ = subject
    discover(updater)
    download(updater)
    archive = Path(updater.get_state()["zip_path"])
    launches = []
    callbacks = []
    installed = []

    def install(*, overwrite, filepath):
        installed.append(Path(filepath).read_bytes())
        return {"CANCELLED"}

    monkeypatch.setattr(updater.bpy.ops, "preferences", SimpleNamespace(addon_install=install), raising=False)
    monkeypatch.setattr(updater.bpy.ops.wm, "quit_blender", lambda: None)
    monkeypatch.setattr(updater.bpy.app, "timers", SimpleNamespace(register=lambda callback, **kwargs: callbacks.append(callback)))
    monkeypatch.setattr(subprocess, "Popen", _capture_launch(launches))
    updater.install_and_restart()
    first, first_env = launches.pop()
    first_script = Path(first[-1])
    monkeypatch.delenv("ECF_RESTART_REQUEST", raising=False)
    runpy.run_path(str(first_script), run_name="__main__")
    assert not callbacks and first_script.exists()
    _start_child(monkeypatch, first, first_env)
    stale = callbacks.pop()

    # Registration does not release the profile's writer slot.
    updater.install_and_restart()
    assert not launches and updater.get_status() == "error"
    stale()
    assert installed == [ARCHIVE_A] and archive.read_bytes() == ARCHIVE_A

    updater.install_and_restart()
    retry, retry_env = launches.pop()
    with monkeypatch.context() as other:
        other.setenv("ECF_RESTART_REQUEST", first_env["ECF_RESTART_REQUEST"])
        runpy.run_path(retry[-1], run_name="__main__")
    stale()
    assert installed == [ARCHIVE_A] and not callbacks
    _start_child(monkeypatch, retry, retry_env)
    callbacks.pop()()
    assert installed == [ARCHIVE_A, ARCHIVE_A] and archive.read_bytes() == ARCHIVE_A
    assert not (archive.parent / "restart").exists()


@pytest.mark.parametrize("register", [False, True], ids=["exit-before-transfer", "child-transfers"])
def test_parent_death_during_launch_protects_unregistered_child(subject, register):
    updater, _, scripts = subject
    handoff = updater.update_handoff
    archive = scripts / "candidate.zip"
    archive.write_bytes(ARCHIVE_A)
    # The grandchild inherits just the launch guard and the test pipes.
    # Hold it before it opens the script, then let the parent die without
    # publishing a child PID. Exercise both close-on-exit and registration.
    child_code = """
import os, runpy, sys
from types import SimpleNamespace
print(os.getpid(), flush=True)
if sys.stdin.buffer.read(1) == b'r':
    callbacks = []
    timers = SimpleNamespace(register=lambda fn, **kw: callbacks.append(fn))
    sys.modules['bpy'] = SimpleNamespace(app=SimpleNamespace(timers=timers))
    api = runpy.run_path(sys.argv[1], run_name='__main__')
    assert len(callbacks) == 1
    print('registered', flush=True)
    sys.stdin.buffer.read(1)
    api['retire'](api['Path'](sys.argv[1]))
"""
    parent_code = """
import functools, os, pathlib, runpy, subprocess, sys, types
sys.modules['bpy'] = types.ModuleType('bpy')
subprocess.Popen = functools.partial(subprocess.Popen, stdin=sys.stdin, stdout=sys.stdout)
api = runpy.run_path(sys.argv[1])
script, payload = api['prepare'](pathlib.Path(sys.argv[2]), sys.argv[3], 1024, '')
api['launch']([sys.executable, '-I', '-B', '-c', sys.argv[4], str(script)], script, payload)
os._exit(0)
"""
    command = [sys._base_executable, "-I", "-B", "-c", parent_code, handoff.__file__, str(archive),
               RELEASE_A["expected_sha256"], child_code]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as parent:
        assert parent.wait(timeout=15) == 0
        child_pid = int(parent.stdout.readline())
        script, = (scripts / "restart").glob("*.py")
        try:
            assert handoff._exited(parent.pid) and not handoff._exited(child_pid)
            with pytest.raises(FileExistsError, match="already waiting"):
                handoff.prepare(archive, RELEASE_A["expected_sha256"], 1024, "")
            assert script.is_file() and script.with_suffix(f".{parent.pid}.owner").is_file()
            if register:
                parent.stdin.write(b"r")
                parent.stdin.flush()
                assert parent.stdout.readline().strip() == b"registered"
                assert script.with_suffix(f".{child_pid}.owner").is_file()
                with pytest.raises(FileExistsError):
                    handoff.prepare(archive, RELEASE_A["expected_sha256"], 1024, "")
        finally:
            parent.communicate(b"x", timeout=15)
    if register:
        assert not script.parent.exists()
    retry, _ = handoff.prepare(archive, RELEASE_A["expected_sha256"], 1024, "")
    assert retry.is_file() and not script.exists() and archive.read_bytes() == ARCHIVE_A
    handoff.retire(retry)


@pytest.mark.parametrize("phase", ["before-registration", "before-timer", "claimed"])
def test_retry_after_installer_exit_never_steals_a_live_request(subject, monkeypatch, phase):
    updater, _, _ = subject
    discover(updater)
    download(updater)
    archive = Path(updater.get_state()["zip_path"])
    launches = []
    monkeypatch.setattr(updater.bpy.ops.wm, "quit_blender", lambda: None)
    # Keep a real child alive at each boundary. Use its actual PID, not a
    # guessed dead process or an elapsed-time lease.
    code = """
import os, runpy, sys
from types import SimpleNamespace

def stop():
    print('ready', flush=True)
    sys.stdin.buffer.read(1)
    os._exit(0)

if sys.argv[2] == 'before-registration':
    stop()
callbacks = []
timers = SimpleNamespace(register=lambda fn, **kw: callbacks.append(fn))
preferences = SimpleNamespace(addon_install=lambda **kw: stop())
sys.modules['bpy'] = SimpleNamespace(app=SimpleNamespace(timers=timers), ops=SimpleNamespace(preferences=preferences))
runpy.run_path(sys.argv[1], run_name='__main__')
assert len(callbacks) == 1
if sys.argv[2] == 'before-timer':
    stop()
callbacks.pop()()
raise AssertionError('installer did not reach install')
"""
    popen = subprocess.Popen

    def launch(argv, *, env, **kwargs):
        env.update(TEMP=str(archive.parent), TMP=str(archive.parent), TMPDIR=str(archive.parent))
        # Windows venv python.exe is a launcher with a different PID.
        child = popen([sys._base_executable, "-I", "-B", "-c", code, argv[-1], phase],
                      env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **kwargs)
        launches.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    assert updater.install_and_restart()
    child, = launches
    with child:
        try:
            assert child.stdout.readline().strip() == b"ready"
            suffix = ".claimed" if phase == "claimed" else ".py"
            assert len(list((archive.parent / "restart").glob(f"*{suffix}"))) == 1
            monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("Live writer replaced"))
            assert not updater.install_and_restart()
        finally:
            child.communicate(b"x", timeout=10)
    assert child.returncode == 0
    retry = []
    monkeypatch.setattr(subprocess, "Popen", _capture_launch(retry))
    assert updater.install_and_restart()
    command, env = retry.pop()
    assert json.loads(env["ECF_RESTART_REQUEST"])["expected_sha256"] == RELEASE_A["expected_sha256"]
    assert archive.read_bytes() == ARCHIVE_A
    updater.update_handoff.retire(Path(command[-1]))
    assert not (archive.parent / "restart").exists()


def test_unowned_restart_files_are_preserved(subject, monkeypatch):
    updater, _, _ = subject
    discover(updater)
    download(updater)
    slot = Path(updater.get_state()["zip_path"]).parent / "restart"
    slot.mkdir()
    legacy = slot / ("e" * 64 + ".claimed")
    legacy.write_bytes(b"unknown installer")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("Unowned request replaced"))
    assert not updater.install_and_restart()
    assert legacy.read_bytes() == b"unknown installer"


def test_restart_loads_new_submodules_when_the_previous_version_was_enabled(subject, monkeypatch, tmp_path):
    updater, _, _ = subject
    discover(updater)
    download(updater)
    callbacks = []
    installed = tmp_path / "addons" / "elastic_fit"
    installed.mkdir(parents=True)
    monkeypatch.syspath_prepend(str(installed.parent))
    old_package = ModuleType("elastic_fit")
    old_package.__path__ = [str(installed)]
    old_logic = ModuleType("elastic_fit.logic")
    old_logic.version = "previous"
    monkeypatch.setitem(sys.modules, "elastic_fit", old_package)
    monkeypatch.setitem(sys.modules, "elastic_fit.logic", old_logic)
    enabled = ["previous"]

    def disable(module, *, default_set, handle_error):
        assert module == "elastic_fit" and not default_set
        enabled.clear()

    def install(**kwargs):
        (installed / "__init__.py").write_text('version = "current"', encoding="utf-8")
        (installed / "logic.py").write_text('version = "current"', encoding="utf-8")
        return {"FINISHED"}

    def enable(*, module):
        enabled.extend([importlib.import_module(module).version, importlib.import_module(module + ".logic").version])
        return {"FINISHED"}

    monkeypatch.setitem(sys.modules, "addon_utils", SimpleNamespace(check=lambda module: (True, True), disable=disable))
    monkeypatch.setattr(updater.bpy.ops, "preferences", SimpleNamespace(addon_install=install, addon_enable=enable), raising=False)
    monkeypatch.setattr(updater.bpy.ops.wm, "save_userpref", lambda: {"FINISHED"}, raising=False)
    monkeypatch.setattr(updater.bpy.ops.wm, "quit_blender", lambda: None)
    monkeypatch.setattr(updater.bpy.app, "timers", SimpleNamespace(register=lambda callback, **kwargs: callbacks.append(callback)))
    launches = []
    monkeypatch.setattr(subprocess, "Popen", _capture_launch(launches))
    updater.install_and_restart()
    _start_child(monkeypatch, *launches.pop())
    callbacks[0]()
    assert enabled == ["current", "current"]


def test_launch_failure_reports_error_and_removes_pending_install_files(subject, monkeypatch):
    updater, _, scripts = subject
    discover(updater)
    download(updater)

    def refuse_launch(*args, **kwargs):
        raise OSError("controlled launch refusal")

    monkeypatch.setattr(subprocess, "Popen", refuse_launch)
    assert not updater.install_and_restart()
    state = updater.get_state()
    assert state["status"] == "error"
    assert state["error"] == "Could not launch Blender: controlled launch refusal"
    assert Path(state["zip_path"]).read_bytes() == ARCHIVE_A
    assert {key: state[key] for key in RELEASE_A} == RELEASE_A
    assert not (scripts / "startup").exists()
    assert not (scripts / "efit_update_cache" / "restart").exists()


@pytest.mark.parametrize("published", [False, True], ids=["sidecar-claimed", "script-published"])
def test_another_blenders_pending_restart_is_not_overwritten(subject, monkeypatch, published):
    updater, _, scripts = subject
    discover(updater)
    download(updater)
    startup = scripts / "startup"
    startup.mkdir()
    script = startup / "_efit_pending_update.py"
    sidecar = startup / "_efit_update_paths.json"
    # The first Blender owns the request even before it publishes the startup script.
    sidecar.write_bytes(b"older handoff")
    if published:
        script.write_bytes(b"older script")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Unexpected restart"))
    updater.install_and_restart()
    assert updater.get_status() == "error"
    assert sidecar.read_bytes() == b"older handoff"
    if published:
        assert script.read_bytes() == b"older script"
    else:
        assert not script.exists()


def test_missing_verified_archive_withdraws_install_action(subject):
    updater, _, scripts = subject
    discover(updater)
    download(updater)
    Path(updater.get_state()["zip_path"]).unlink()

    updater.install_and_restart()

    state = updater.get_state()
    assert state["error"] == "Downloaded zip not found"
    assert not updater.can_install() and not state["install_tag"]
    assert not (scripts / "startup").exists()


@pytest.mark.parametrize("ready", [False, True])
def test_populated_snapshot_is_isolated_from_caller_changes(subject, ready):
    updater, _, _ = subject
    assert updater.get_state() == {
        "status": "idle",
        "tag": "",
        "version": None,
        "url": "",
        "zip_path": "",
        "progress": 0.0,
        "error": "",
        "blender_min": None,
        "blender_blocked": False,
        "blender_min_required": None,
        "expected_sha256": None,
        "can_download": False,
        "transfer_tag": "",
        "install_tag": "",
    }
    discover(updater)
    if ready:
        download(updater)
    snapshot = updater.get_state()
    expected = dict(
        RELEASE_A,
        status="ready" if ready else "available",
        zip_path=snapshot["zip_path"] if ready else "",
        progress=1.0 if ready else 0.0,
        error="",
        can_download=not ready,
        transfer_tag="",
        install_tag="v9.0.0" if ready else "",
    )
    assert snapshot == expected
    if ready:
        assert Path(snapshot["zip_path"]).read_bytes() == ARCHIVE_A
    snapshot.update(
        tag="caller",
        version=(0,),
        url="caller",
        expected_sha256="caller",
        blender_min=(99,),
        blender_min_required=(99,),
        blender_blocked=True,
        status="error",
        zip_path="caller",
        progress=-1.0,
        error="caller",
        can_download=ready,
        transfer_tag="caller",
        install_tag="caller",
    )
    snapshot.clear()
    assert updater.get_state() == expected


@pytest.mark.parametrize("digest", [None, "0" * 64])
def test_failed_later_download_preserves_previous_bytes_without_install_authority(subject, monkeypatch, digest):
    updater, transport, scripts = subject
    discover(updater)
    download(updater)
    verified_path = updater.get_state()["zip_path"]
    transport.release = release("v9.1.0", ARCHIVE_B)
    transport.release["body"] = "BLENDER_MIN=4.2.0" + ("" if digest is None else "\nSHA256: " + digest)
    discover(updater)
    download(updater)
    state = updater.get_state()
    assert state["status"] == "error" and "SHA-256" in state["error"]
    assert state["tag"] == "v9.1.0" and state["expected_sha256"] == digest
    assert not updater.can_install() and not state["install_tag"]
    assert Path(verified_path).read_bytes() == ARCHIVE_A
    launches = []
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: launches.append(args))
    updater.install_and_restart()
    assert not launches and not (scripts / "startup").exists()
    assert Path(verified_path).read_bytes() == ARCHIVE_A
    assert updater.get_state()["error"] == "Downloaded zip not found"


def test_active_download_can_still_be_installed_after_discovery_error(subject):
    updater, transport, _ = subject
    discover(updater)
    transport.resume.clear()
    updater.download_and_prepare()
    assert transport.started.wait(10)
    transport.release = {"tag_name": "v9.1.0", "assets": []}
    updater.check_for_update()
    finished(updater._owner.check_thread)
    assert updater.get_state()["error"] == "No zip asset in release"
    transport.resume.set()
    finished(updater._owner.download_thread)
    state = updater.get_state()
    assert state["status"] == "ready" and updater.can_install()
    assert state["install_tag"] == "v9.0.0" and not state["transfer_tag"]
    assert {key: state[key] for key in RELEASE_A} == RELEASE_A
    assert Path(state["zip_path"]).read_bytes() == ARCHIVE_A


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"tag_name": "v9.1.0", "assets": []}, "No zip asset in release"),
        ([], "'list' object has no attribute 'get'"),
        (
            {"tag_name": "v9.1.0", "assets": [{"name": "release.zip", "browser_download_url": "https://example.invalid/release.zip"}]},
            "Unexpected download URL domain",
        ),
    ],
    ids=["no-zip", "malformed", "untrusted"],
)
def test_discovery_failure_keeps_a_verified_archive(subject, payload, error):
    updater, transport, _ = subject
    discover(updater)
    download(updater)
    verified_path = updater.get_state()["zip_path"]

    transport.release = payload
    updater.check_for_update()
    finished(updater._owner.check_thread)

    state = updater.get_state()
    assert state["status"] == "error" and state["error"] == error
    assert {key: state[key] for key in RELEASE_A} == RELEASE_A
    assert state["zip_path"] == verified_path and Path(verified_path).read_bytes() == ARCHIVE_A
    assert state["install_tag"] == "v9.0.0" and updater.can_install()
    assert not updater.can_download()


@pytest.mark.parametrize("nightly", [False, True], ids=["stable", "nightly"])
def test_discovery_publishes_current_release_on_each_channel(subject, monkeypatch, tmp_path, nightly):
    updater, transport, _ = subject
    marker = tmp_path / "_nightly.txt"
    monkeypatch.setattr(updater, "_NIGHTLY_MARKER", str(marker))
    monkeypatch.setattr(updater, "_CURRENT_VERSION", (1, 0, 4))
    updater.bpy.context.scene.efit_props.use_nightly_channel = nightly
    tag = "nightly" if nightly else "v1.0.4"
    transport.release = release(tag, ARCHIVE_A)
    if nightly:
        marker.write_text("202611011200\n", encoding="utf-8")
        transport.release["assets"][0]["name"] = "ElasticClothingFit-v1.0.4-nightly-202611011200.zip"

    updater.check_for_update()
    finished(updater._owner.check_thread)

    endpoint = "tags/nightly" if nightly else "latest"
    assert transport.check_urls == [f"https://api.github.com/repos/VRC-Staples/Elastic-Clothing-Fit/releases/{endpoint}"]
    state = updater.get_state()
    assert state["status"] == "up_to_date"
    assert state["tag"] == tag and state["version"] == (1, 0, 4)
    assert state["expected_sha256"] == hashlib.sha256(ARCHIVE_A).hexdigest()
    assert not updater.can_download()
