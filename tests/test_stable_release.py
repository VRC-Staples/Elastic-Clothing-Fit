import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

import pytest

from tools import stable_release

TAG = "v9.0.0"
HEAD = "a" * 40
OLD_ASSET = b"previously published archive"
OLD_NOTES = "previously published notes"


class GitHub:
    def __init__(self, tag_exists=False, published=False, fail_at=""):
        self.tag = "b" * 40 if tag_exists else None
        self.notes = OLD_NOTES if published else None
        self.asset = OLD_ASSET if published else None
        self.fail_at = fail_at
        self.attempts = []

    def run(self, command, **_kwargs):
        assert command[0] == "gh"
        action = tuple(command[1:3])
        self.attempts.append(action)
        failure = subprocess.CalledProcessError(1, command)
        stdout = ""
        if action == ("api", "--method"):
            assert command[3:7] == ["POST", "repos/example/project/git/refs", "-f", f"ref=refs/tags/{TAG}"]
            if self.tag is not None:
                raise failure
            self.tag = command[-1].removeprefix("sha=")
        elif action == ("api", f"repos/example/project/git/ref/tags/{TAG}"):
            if self.tag is None:
                raise failure
        elif action == ("release", "create"):
            assert self.tag and self.notes is None and "--verify-tag" in command
            self.asset = Path(command[4]).read_bytes()
            self.notes = command[-1]
        elif action == ("release", "view"):
            if self.notes is None:
                raise failure
            stdout = json.dumps({"tagName": TAG, "isDraft": False, "isPrerelease": self.fail_at == "prerelease", "body": self.notes})
        elif action == ("release", "download"):
            if self.asset is None:
                raise failure
            (Path(command[-1]) / command[5]).write_bytes(self.asset)
        elif action == ("release", "upload"):
            if "--clobber" in command:
                self.asset = None
            elif self.asset is not None:
                raise failure
            incoming = Path(command[4]).read_bytes()
            if self.fail_at == "upload" and incoming != OLD_ASSET:
                raise failure
            self.asset = incoming
        elif action == ("release", "edit"):
            if self.fail_at == "edit":
                raise failure
            self.notes = command[-1]
            if self.fail_at == "edit_response":
                raise failure
        else:
            pytest.fail(f"Unexpected release command: {command}")
        return subprocess.CompletedProcess(command, 0, stdout=stdout)


@pytest.fixture
def archive_with_metadata(tmp_path):
    archive = tmp_path / f"ElasticClothingFit-{TAG}.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("elastic_fit/__init__.py", 'bl_info = {"version": (9, 0, 0), "blender": (5, 2, 0)}\n')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    metadata = tmp_path / "metadata.txt"
    metadata.write_text(f"SHA256: {digest}\nBLENDER_MIN=5.2.0\n", encoding="utf-8")
    return archive, metadata


def publish(monkeypatch, files, github, mode):
    monkeypatch.setenv("GH_REPO", "example/project")
    monkeypatch.setattr(stable_release.subprocess, "run", github.run)
    archive, metadata = files
    return stable_release.main([mode, TAG, str(archive), str(metadata), "--head", HEAD])


def test_create_publishes_at_the_new_tag(monkeypatch, archive_with_metadata):
    github = GitHub()
    assert publish(monkeypatch, archive_with_metadata, github, "create") == 0
    archive, metadata = archive_with_metadata
    assert github.tag == HEAD and github.asset == archive.read_bytes()
    assert f"https://github.com/example/project/blob/{TAG}/PATCH_NOTES.md" in github.notes
    assert "Blender 5.2.0 or later" in github.notes
    assert "https://github.com/example/project/releases/tag/v1.0.6" in github.notes
    assert github.notes.count("BLENDER_MIN=") == 1
    assert metadata.read_text(encoding="utf-8").strip() in github.notes


@pytest.mark.parametrize("mode", ["create", "hotfix"])
def test_publication_uses_verified_bytes_even_if_source_is_rebuilt(monkeypatch, archive_with_metadata, mode):
    archive, _ = archive_with_metadata
    expected = archive.read_bytes()

    class RebuildingGitHub(GitHub):
        def run(self, command, **kwargs):
            if command[1] == "api":
                archive.write_bytes(b"new build")
            return super().run(command, **kwargs)

    github = RebuildingGitHub(tag_exists=mode == "hotfix", published=mode == "hotfix")
    assert publish(monkeypatch, archive_with_metadata, github, mode) == 0
    assert github.asset == expected and hashlib.sha256(expected).hexdigest() in github.notes


@pytest.mark.parametrize("damage", ["nightly", "wrong-version"])
def test_matching_digest_cannot_publish_a_mislabeled_stable_build(monkeypatch, archive_with_metadata, damage):
    archive, notes = archive_with_metadata
    version = (9, 0, 1) if damage == "wrong-version" else (9, 0, 0)
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("elastic_fit/__init__.py", f'bl_info = {{"version": {version}, "blender": (5, 2, 0)}}\n')
        if damage == "nightly":
            output.writestr("elastic_fit/_nightly.txt", "202601010101 abc1234")
    notes.write_text(f"SHA256: {hashlib.sha256(archive.read_bytes()).hexdigest()}\nBLENDER_MIN=5.2.0\n", encoding="utf-8")
    github = GitHub()
    assert publish(monkeypatch, archive_with_metadata, github, "create") == 1
    assert not github.attempts


def test_create_does_not_overwrite_existing_tag(monkeypatch, archive_with_metadata):
    github = GitHub(tag_exists=True, published=True)
    assert publish(monkeypatch, archive_with_metadata, github, "create") == 1
    assert github.tag == "b" * 40 and github.asset == OLD_ASSET and github.notes == OLD_NOTES
    assert ("release", "create") not in github.attempts


def test_hotfix_requires_an_existing_tag(monkeypatch, archive_with_metadata):
    github = GitHub(published=True)
    assert publish(monkeypatch, archive_with_metadata, github, "hotfix") == 1
    assert github.tag is None and github.asset == OLD_ASSET and github.notes == OLD_NOTES


@pytest.mark.parametrize("error", ["", "upload", "edit", "edit_response", "no-release", "metadata", "prerelease"])
def test_hotfix_preserves_the_tag_and_only_advertises_uploaded_bytes(monkeypatch, archive_with_metadata, error):
    github = GitHub(tag_exists=True, published=error != "no-release", fail_at=error)
    archive, metadata = archive_with_metadata
    if error == "metadata":
        original = metadata.read_text(encoding="utf-8")
        metadata.write_text(original.replace("5.2.0", "3.2.0"), encoding="utf-8")
    result = publish(monkeypatch, archive_with_metadata, github, "hotfix")
    assert github.tag == "b" * 40
    assert ("api", "--method") not in github.attempts and ("release", "create") not in github.attempts
    if error in ("", "edit_response"):
        assert result == 0 and github.asset == archive.read_bytes()
        assert metadata.read_text(encoding="utf-8").strip() in github.notes
    else:
        assert result == 1
        assert github.asset == (None if error == "no-release" else OLD_ASSET)
        assert github.notes == (None if error == "no-release" else OLD_NOTES)
        if error != "edit":
            assert ("release", "edit") not in github.attempts
        if error == "metadata":
            assert not github.attempts
