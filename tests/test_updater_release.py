import runpy
from functools import partial
from pathlib import Path

import pytest


FIRST_URL = "https://github.com/example/addon/releases/download/1/first.zip"
SECOND_URL = "https://github.com/example/addon/releases/download/1/second.zip"
SHA256 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture(scope="module")
def interpret_release():
    path = Path(__file__).resolve().parents[1] / "elastic_fit" / "_release.py"
    return partial(
        runpy.run_path(str(path))["_interpret_release"],
        use_nightly=False,
        current_version=(1, 0, 4),
        installed_channel="stable",
        blender_version=(4, 2, 0),
    )


def test_interpret_stable_release_uses_first_zip_and_accepts_blender_at_minimum(interpret_release):
    payload = {
        "tag_name": "V1.0.5",
        "assets": [
            {"name": "checksum.txt", "browser_download_url": "https://github.com/example/addon/checksum.txt"},
            {"name": "first.zip", "browser_download_url": FIRST_URL},
            {"name": "second.zip", "browser_download_url": SECOND_URL},
        ],
        "body": "SHA256: 0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF\nBLENDER_MIN=4.2.0",
    }

    decision = interpret_release(payload)

    assert decision.status("") == "available"
    release = decision.release
    assert (release.tag, release.version, release.url) == ("V1.0.5", (1, 0, 5), FIRST_URL)
    assert release.expected_sha256 == SHA256
    assert release.blender_min == (4, 2, 0)
    assert not release.blender_blocked


@pytest.mark.parametrize("tag", ["v1.0.5.1", "vv1.0.5", "v1.0.+5", "1.0.5 ", "1.0.5_0"])
def test_malformed_version_is_not_offered_as_a_stable_update(interpret_release, tag):
    with pytest.raises(ValueError, match="Could not parse version"):
        interpret_release({"tag_name": tag, "assets": [{"name": "first.zip", "browser_download_url": FIRST_URL}]})


def test_rolling_nightly_tracks_published_digest_while_both_builds_are_present(interpret_release):
    old, new = "a" * 64, "b" * 64
    assets = [
        {"name": "Addon-v1.1.0-nightly-20261101.zip", "browser_download_url": FIRST_URL, "digest": "sha256:" + old},
        {"name": "Addon-v1.1.0-nightly-20261102.zip", "browser_download_url": SECOND_URL, "digest": "sha256:" + new},
    ]
    for digest, expected in ((old, FIRST_URL), (new, SECOND_URL)):
        decision = interpret_release({"body": "SHA256: " + digest, "assets": assets}, use_nightly=True)
        assert decision.release.url == expected


def test_interpret_nightly_release_uses_first_matching_zip_and_reports_blocked_blender(interpret_release):
    payload = {
        "assets": [
            {"name": "Addon-v1.0.8.zip", "browser_download_url": SECOND_URL},
            {"name": "Addon-v1.0.6-nightly-20261101.zip", "browser_download_url": FIRST_URL},
            {"name": "Addon-v1.0.7-nightly-202611021201.zip", "browser_download_url": SECOND_URL},
        ],
        "body": "BLENDER_MIN=4.2.1\nSHA256: 0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF",
    }

    decision = interpret_release(payload, use_nightly=True)

    assert decision.status("") == "available"
    release = decision.release
    assert (release.tag, release.version, release.url) == ("nightly", (1, 0, 6), FIRST_URL)
    assert release.expected_sha256 == SHA256
    assert release.blender_min == (4, 2, 1)
    assert release.blender_blocked


@pytest.mark.parametrize("width", range(17))
def test_nightly_timestamp_width_preserves_the_legacy_asset_contract(interpret_release, width):
    timestamp = "0123456789" * 2
    timestamp = timestamp[:width]
    payload = {"assets": [{"name": f"Addon-v1.0.4-nightly-{timestamp}.zip", "browser_download_url": FIRST_URL}]}

    if width not in {8, 9, 10, 11, 12}:
        with pytest.raises(ValueError, match="No nightly zip asset found"):
            interpret_release(payload, use_nightly=True, installed_channel="nightly")
        return

    decision = interpret_release(payload, use_nightly=True, installed_channel="nightly")
    assert decision.release.url == FIRST_URL
    assert decision.status("") == "available"
    assert decision.status(timestamp[:-1]) == "available"
    assert decision.status(timestamp) == "up_to_date"


@pytest.mark.parametrize("body", [None, "SHA256: 0123456789abcdef\nBLENDER_MIN=4.2"], ids=["absent", "invalid"])
def test_interpret_release_keeps_missing_digest_and_minimum_unset(interpret_release, body):
    payload = {"tag_name": "v1.0.5", "assets": [{"name": "first.zip", "browser_download_url": FIRST_URL}], "body": body}
    decision = interpret_release(payload)

    assert decision.status("") == "available"
    release = decision.release
    assert release.expected_sha256 is None
    assert release.blender_min is None
    assert not release.blender_blocked


@pytest.mark.parametrize(
    ("use_nightly", "installed_channel", "remote_version", "remote_ts", "installed_ts", "expected"),
    [
        (False, "stable", "1.0.5", "", "", "available"),
        (False, "stable", "1.0.4", "", "", "up_to_date"),
        (False, "stable", "1.0.3", "", "", "up_to_date"),
        (False, "nightly", "1.0.4", "", "", "available"),
        (False, "nightly", "1.0.3", "", "", "up_to_date"),
        (True, "stable", "1.0.4", "202611011200", "", "available"),
        (True, "stable", "1.0.3", "202611011200", "", "up_to_date"),
        (True, "nightly", "1.0.4", "202611011200", "202610301200", "available"),
        (True, "nightly", "1.0.4", "202611011200", "202611011200", "up_to_date"),
        (True, "nightly", "1.0.4", "202611011200", "202611021200", "up_to_date"),
        (True, "nightly", "1.0.5", "202610301200", "202611021200", "available"),
        (True, "nightly", "1.0.3", "202611021200", "202610301200", "up_to_date"),
        (True, "nightly", "1.0.4", "202611011200", "", "available"),
    ],
)
def test_interpret_release_compares_installed_channel_version_and_timestamp(
    interpret_release, use_nightly, installed_channel, remote_version, remote_ts, installed_ts, expected
):
    tag = "nightly" if use_nightly else f"v{remote_version}"
    name = f"Addon-v{remote_version}-nightly-{remote_ts}.zip" if use_nightly else f"Addon-{tag}.zip"
    payload = {"tag_name": tag, "assets": [{"name": name, "browser_download_url": FIRST_URL}], "body": f"SHA256: {SHA256}"}

    decision = interpret_release(payload, use_nightly=use_nightly, installed_channel=installed_channel)

    assert decision.status(installed_ts) == expected
    assert decision.release.tag == tag and decision.release.expected_sha256 == SHA256


@pytest.mark.parametrize(
    ("use_nightly", "payload", "raises", "error"),
    [
        (False, {}, ValueError, "No releases found"),
        (False, {"tag_name": "v1.0.5-pre"}, ValueError, "Could not parse version: v1.0.5-pre"),
        (
            False,
            {"tag_name": "v1.0.5", "assets": [{"name": "first.zip"}, {"name": "second.zip", "browser_download_url": SECOND_URL}]},
            ValueError,
            "No zip asset in release",
        ),
        (
            True,
            {"assets": [{"name": "Addon-v1.0.5-nightly-2026110.zip", "browser_download_url": FIRST_URL}]},
            ValueError,
            "No nightly zip asset found",
        ),
        (True, {"assets": [{"name": "Addon-v1.0.5-nightly-20261101.zip"}]}, KeyError, "browser_download_url"),
        (False, [], AttributeError, "'list' object has no attribute 'get'"),
    ],
    ids=["no-release", "invalid-version", "first-zip-has-no-url", "no-nightly-zip", "nightly-missing-url", "not-an-object"],
)
def test_interpret_release_rejects_unsuitable_or_malformed_payloads(interpret_release, use_nightly, payload, raises, error):
    with pytest.raises(raises, match=error):
        interpret_release(payload, use_nightly=use_nightly)
