import re
from dataclasses import dataclass
from typing import Any, Literal


_Version = tuple[int, ...]
_ReleaseStatus = Literal["available", "up_to_date"]

_NIGHTLY_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)-nightly-(\d{8,12})\.zip$")
_SHA256_RE = re.compile(r"\bSHA256:\s*([0-9a-fA-F]{64})\b")
_BLENDER_MIN_RE = re.compile(r"BLENDER_MIN=(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class _Release:
    tag: str = ""
    version: _Version | None = None
    url: str = ""
    expected_sha256: str | None = None
    blender_min: _Version | None = None
    blender_blocked: bool = False


@dataclass(frozen=True)
class _ReleaseDecision:
    release: _Release
    _available: bool
    nightly_timestamp_to_compare: str | None

    def status(self, installed_ts: str) -> _ReleaseStatus:
        available = self._available
        if self.nightly_timestamp_to_compare is not None:
            available = self.nightly_timestamp_to_compare > installed_ts
        return "available" if available else "up_to_date"


class _ReleaseError(ValueError):
    """A release response with no usable candidate."""


def _parse_version(tag: str) -> _Version | None:
    parts = tag.lstrip("vV").strip().split(".")
    try:
        return tuple(int(part) for part in parts)
    except (ValueError, AttributeError):
        return None


def _select_asset(data: Any, use_nightly: bool) -> tuple[str, _Version, str, str]:
    if use_nightly:
        for asset in data.get("assets", []):
            match = _NIGHTLY_RE.search(asset.get("name", ""))
            if match:
                version = (int(match[1]), int(match[2]), int(match[3]))
                url = asset["browser_download_url"]
                if not url:
                    break
                return data.get("tag_name", "nightly"), version, url, match[4]
        raise _ReleaseError("No nightly zip asset found")

    tag = data.get("tag_name", "")
    if not tag:
        raise _ReleaseError("No releases found")
    version = _parse_version(tag)
    if version is None:
        raise _ReleaseError(f"Could not parse version: {tag}")
    for asset in data.get("assets", []):
        if asset.get("name", "").endswith(".zip"):
            return tag, version, asset.get("browser_download_url", ""), ""
    return tag, version, "", ""


def _interpret_release(
    data: Any,
    *,
    use_nightly: bool,
    current_version: _Version,
    installed_channel: str,
    blender_version: _Version,
) -> _ReleaseDecision:
    tag, version, url, remote_ts = _select_asset(data, use_nightly)
    body = data.get("body", "") or ""
    minimum = _BLENDER_MIN_RE.search(body)
    blender_min = (int(minimum[1]), int(minimum[2]), int(minimum[3])) if minimum else None
    if not url:
        raise _ReleaseError("No zip asset in release")
    digest = _SHA256_RE.search(body)

    installed_nightly = installed_channel == "nightly"
    same_version = version == current_version
    available = version > current_version or (same_version and (use_nightly or installed_nightly))
    nightly_timestamp_to_compare = remote_ts if same_version and use_nightly and installed_nightly else None

    release = _Release(
        tag=tag,
        version=version,
        url=url,
        expected_sha256=digest[1].lower() if digest else None,
        blender_min=blender_min,
        blender_blocked=blender_min is not None and blender_version < blender_min,
    )
    return _ReleaseDecision(release, available, nightly_timestamp_to_compare)
