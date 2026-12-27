"""Exhaust bounded event orders against the production Update attempt owner."""

import argparse
from collections.abc import Iterator
import importlib.util
import json
from math import comb
from pathlib import Path
import sys
import threading
from types import ModuleType, SimpleNamespace


ADDON = Path(__file__).resolve().parents[1] / "elastic_fit"
SETUP = "register -> discover A -> start download A -> start discovery B"
LANES = (
    ("A reports progress", "A completes verification", "A worker exits"),
    ("old discovery reports B", "old discovery worker exits"),
    (
        "unregister",
        "register again",
        "start fresh discovery",
        "fresh discovery reports C",
        "fresh discovery worker exits",
        "request download C",
        "C completes verification if started",
        "C worker exits if started",
    ),
)

# A failing download still holds the slot until exit. A discovery can outlive
# even the next registration's successful download.
_RETIRED_FAILURES = (
    "unregister",
    "register again",
    "start fresh discovery",
    "fresh discovery reports C",
    "fresh discovery worker exits",
    "A reports progress",
    "A reports failure",
    "A worker exits",
    "request download C",
    "C completes verification if started",
    "C worker exits if started",
    "old discovery reports failure",
    "old discovery worker exits",
)


class ScheduledThread:
    """Let the driver decide when a worker enters and exits."""

    def __init__(self, *, target, kwargs, daemon):
        self.target = target
        self.kwargs = kwargs
        self.alive = False

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def enter(self):
        assert self.alive
        return self.target(**self.kwargs)

    def exit(self):
        assert self.alive
        self.alive = False


def load_updater(path: Path) -> ModuleType:
    package = ModuleType("ecf_attempt_check")
    package.__path__ = [str(ADDON)]
    sys.modules[package.__name__] = package
    bpy = ModuleType("bpy")
    bpy.__dict__["app"] = SimpleNamespace(background=False, online_access=True)
    sys.modules["bpy"] = bpy
    spec = importlib.util.spec_from_file_location(f"{package.__name__}.updater", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load updater source: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.__dict__["threading"] = SimpleNamespace(Lock=threading.Lock, Event=threading.Event, Thread=ScheduledThread)
    return module


def interleavings(lanes: tuple[tuple[str, ...], ...]) -> Iterator[tuple[str, ...]]:
    if not any(lanes):
        yield ()
        return
    for index, lane in enumerate(lanes):
        if lane:
            remaining = lanes[:index] + (lane[1:],) + lanes[index + 1 :]
            for suffix in interleavings(remaining):
                yield (lane[0], *suffix)


class Scenario:
    def __init__(self, updater: ModuleType):
        self.updater = updater
        self.owner = updater._UpdateOwner()
        updater.__dict__["_owner"] = self.owner
        self.releases = {
            label: updater._Release(tag=f"v9.0.{i}", version=(9, 0, i), url=f"https://example.invalid/{label}.zip", expected_sha256=label.lower() * 64)
            for i, label in enumerate("ABC")
        }
        self.retired = False
        self.old_worker_exited = False
        self.offer = "A"
        self.transfer = "A"
        self.expected = None
        self.fresh_check = None
        self.fresh_download = None
        self.fresh_attempt = None

        updater.activate()
        discovery, lifetime = self._start_check()
        assert self.owner.publish_check(lifetime, self.releases["A"], "available")
        discovery.exit()
        old_download, self.old_attempt = self._start_download()
        assert old_download is not None, "Fixture must start A"
        self.old_download = old_download
        self.old_check, self.old_lifetime = self._start_check()

    def _start_check(self):
        assert self.owner.start_check(lambda *, lifetime: lifetime)
        worker = self.owner.check_thread
        return worker, worker.enter()

    def _start_download(self):
        if not self.owner.start_download(lambda *, scripts_dir, attempt: attempt, scripts_dir="unused"):
            return None, None
        worker = self.owner.download_thread
        return worker, worker.enter()

    def _old_callback(self, publish, *args):
        # RetiredCallbacksIgnored in UpdateOwnership.tla covers the whole
        # visible state, not just permission to install.
        before = self.updater.get_state() if self.retired else None
        accepted = publish(*args)
        if self.retired:
            after = self.updater.get_state()
            assert after == before, f"Retired callback changed the update panel: {before!r} -> {after!r}"
        assert accepted == (not self.retired), "Callback acceptance disagrees with the registration"

    def step(self, event: str) -> None:
        match event:
            case "A reports progress":
                self._old_callback(self.owner.publish_progress, self.old_attempt, 0.5)
            case "A completes verification":
                self._old_callback(self.owner.complete_download, self.old_attempt, "A.zip")
                if not self.retired:
                    self.offer = self.expected = "A"
                    self.transfer = None
            case "A reports failure":
                self._old_callback(self.owner.download_failed, self.old_attempt, "retired download failed")
            case "A worker exits":
                self.old_download.exit()
                self.old_worker_exited = True
            case "old discovery reports B":
                self._old_callback(self.owner.publish_check, self.old_lifetime, self.releases["B"], "available")
                if not self.retired:
                    self.offer = "B"
            case "old discovery reports failure":
                self._old_callback(self.owner.check_failed, self.old_lifetime, "retired discovery failed")
            case "old discovery worker exits":
                self.old_check.exit()
            case "unregister":
                self.updater.shutdown()
                self.retired = True
                self.offer = self.transfer = self.expected = None
            case "register again":
                self.updater.activate()
            case "start fresh discovery":
                self.fresh_check, self.fresh_lifetime = self._start_check()
            case "fresh discovery reports C":
                assert self.owner.publish_check(self.fresh_lifetime, self.releases["C"], "available")
                self.offer = "C"
            case "fresh discovery worker exits":
                assert self.fresh_check is not None
                self.fresh_check.exit()
            case "request download C":
                assert self.updater.can_download() == self.old_worker_exited, "C is available only after A exits"
                self.fresh_download, self.fresh_attempt = self._start_download()
                assert (self.fresh_download is not None) == self.old_worker_exited, "Retired A owns its worker slot until exit"
                if self.old_worker_exited:
                    self.transfer = "C"
            case "C completes verification if started":
                if self.fresh_download is not None:
                    assert self.owner.complete_download(self.fresh_attempt, "C.zip")
                    self.transfer = None
                    self.expected = "C"
            case "C worker exits if started":
                if self.fresh_download is not None:
                    self.fresh_download.exit()
            case _:
                raise ValueError(f"Unknown event: {event}")

    def check_readiness(self) -> None:
        snapshot = self.updater.get_state()
        ready = self.owner.ready_archive()
        expected_release = self.releases[self.expected] if self.expected is not None else None
        actual = None if ready is None else (ready.path, ready.release)
        expected = None if self.expected is None else (f"{self.expected}.zip", expected_release)
        assert actual == expected, f"Expected Verified archive {expected!r}; got {actual!r}"
        assert self.updater.can_install() == (expected_release is not None), "Install readiness disagrees with the current attempt"
        assert snapshot["install_tag"] == (expected_release.tag if expected_release is not None else ""), "Install tag disagrees with the current attempt"
        if self.expected is not None:
            assert snapshot["zip_path"] == f"{self.expected}.zip", "Panel points to the wrong Verified archive"
        if self.offer is not None:
            offer = self.releases[self.offer]
            assert (snapshot["tag"], snapshot["expected_sha256"]) == (offer.tag, offer.expected_sha256), f"Expected offer {self.offer}, got {snapshot!r}"
        transfer_tag = self.releases[self.transfer].tag if self.transfer else ""
        assert snapshot["transfer_tag"] == transfer_tag, f"Expected transfer {transfer_tag!r}, got {snapshot['transfer_tag']!r}"


def _check_schedule(updater: ModuleType, schedule: tuple[str, ...]) -> bool:
    prefix: list[str] = []
    try:
        scenario = Scenario(updater)
        scenario.check_readiness()
        for event in schedule:
            prefix.append(event)
            scenario.step(event)
            scenario.check_readiness()
    except AssertionError as exc:
        print(f"FAIL: {exc}\nSetup: {SETUP}", file=sys.stderr)
        for index, event in enumerate(prefix, 1):
            print(f"{index}. {event}", file=sys.stderr)
        return False
    return True


def _replay(updater):
    scenario = Scenario(updater)
    states = []

    def observe():
        archive = scenario.owner.ready_archive()
        states.append([updater.get_status(), "none" if archive is None else Path(archive.path).stem])

    observe()
    # Old discovery finishes last, after the new download is installable.
    for event in (*LANES[2][:5], *LANES[0], *LANES[2][5:7], LANES[1][0]):
        scenario.step(event)
        scenario.check_readiness()
        if event != "fresh discovery worker exits":
            observe()
    return states


def run(updater: ModuleType) -> bool:
    executed = 0
    lanes = LANES
    for schedule in interleavings(lanes):
        if not _check_schedule(updater, schedule):
            return False
        executed += 1

    old, discovery, _ = map(len, lanes)
    size = sum(map(len, lanes))
    assert executed == comb(size, old) * comb(size - old, discovery), "Schedule count does not match the declared event lanes"
    if not _check_schedule(updater, _RETIRED_FAILURES):
        return False
    print(f"PASS: {executed:,} schedules of {size} events. Install readiness stayed with the current Verified archive. Retired failure probe passed.")
    print("@@ECF_TRACE@@ " + json.dumps({"states": _replay(updater)}))
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--updater", type=Path, default=ADDON / "updater.py", help="trusted scratch copy of updater.py for a negative control")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without Python optimization so the verification assertions execute.")
    return 0 if run(load_updater(args.updater.resolve())) else 1


if __name__ == "__main__":
    raise SystemExit(main())
