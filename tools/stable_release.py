"""Publish a verified stable ZIP as a new release or an existing-tag hotfix."""

import argparse
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

if __package__:
    from .release_metadata import sha256_file, verified_archive_notes
else:
    from release_metadata import sha256_file, verified_archive_notes


def _gh(*args: str, capture: bool = False) -> str:
    result = subprocess.run(["gh", *args], check=True, text=True, encoding="utf-8", stdout=subprocess.PIPE if capture else None)
    return result.stdout if capture else ""


def _release_body(tag: str) -> str:
    response = _gh("release", "view", tag, "--json", "tagName,isDraft,isPrerelease,body", capture=True)
    try:
        release = json.loads(response)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Could not read release details for {tag}") from exc
    if (
        not isinstance(release, dict)
        or release.get("tagName") != tag
        or release.get("isDraft") is not False
        or release.get("isPrerelease") is not False
        or not isinstance(release.get("body"), str)
    ):
        raise ValueError(f"Expected a published stable release for {tag}")
    return release["body"]


def _download_asset(tag: str, destination: Path) -> None:
    _gh("release", "download", tag, "--pattern", destination.name, "--dir", str(destination.parent))
    if not destination.is_file() or destination.stat().st_size == 0:
        raise ValueError(f"Release {tag} does not contain {destination.name}")


def _restore_asset(tag: str, backup: Path, working_dir: Path) -> None:
    current = working_dir / backup.name
    try:
        _download_asset(tag, current)
    except (subprocess.SubprocessError, ValueError):
        # Do not clobber a healthy old asset if the readback was unavailable.
        _gh("release", "upload", tag, str(backup))
        return
    if sha256_file(current) != sha256_file(backup):
        _gh("release", "upload", tag, str(backup), "--clobber")


def _hotfix(tag: str, archive: Path, notes: str) -> None:
    _gh("api", f"repos/{os.environ['GH_REPO']}/git/ref/tags/{tag}", capture=True)
    old_notes = _release_body(tag)
    with TemporaryDirectory(prefix="ecf-hotfix-") as directory:
        backup = Path(directory) / "backup" / archive.name
        backup.parent.mkdir()
        _download_asset(tag, backup)
        readback = Path(directory) / "readback"
        readback.mkdir()
        try:
            _gh("release", "upload", tag, str(archive), "--clobber")
        except subprocess.SubprocessError:
            _restore_asset(tag, backup, readback)
            raise
        try:
            _gh("release", "edit", tag, "--notes", notes)
        except subprocess.SubprocessError:
            current_notes = _release_body(tag)
            if current_notes.rstrip("\r\n") == notes.rstrip("\r\n"):
                return
            if current_notes != old_notes:
                raise ValueError(f"Notes for {tag} changed unexpectedly; archive rollback was not attempted")
            _restore_asset(tag, backup, readback)
            raise


def _release_notes(tag: str, archive_name: str, verified_notes: str) -> str:
    minimum = verified_notes.partition("BLENDER_MIN=")[2].strip()
    return (
        f"## {tag}\n\n[Read the patch notes](https://github.com/{os.environ['GH_REPO']}/blob/{tag}/PATCH_NOTES.md)\n\n"
        f"### Installation\nRequires Blender {minimum} or later on Windows x64 or Linux x64.\n\n"
        f"For Blender 3.2 through 5.1, use the [legacy v1.0.6 installer](https://github.com/{os.environ['GH_REPO']}/releases/tag/v1.0.6) instead.\n\n"
        f"1. Download `{archive_name}`. Do not use the source ZIP.\n"
        "2. In Blender, open **Edit > Preferences > Add-ons**.\n"
        "3. Open the Add-ons menu and choose **Install from Disk**.\n"
        "4. Select the downloaded ZIP.\n"
        "5. Enable **.Staples. Elastic Clothing Fit**.\n\n### Verification\n\n"
        f"{verified_notes.rstrip()}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("create", "hotfix"))
    parser.add_argument("tag")
    parser.add_argument("archive", type=Path)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("--head")
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.tag) or args.archive.name != f"ElasticClothingFit-{args.tag}.zip":
            raise ValueError("Expected a stable tag and its matching archive filename")
        # gh opens the path again after several remote operations. Verify and
        # upload a private copy so a concurrent rebuild cannot change the bytes.
        with TemporaryDirectory(prefix="ecf-publish-") as directory:
            archive = Path(directory) / args.archive.name
            copyfile(args.archive, archive)
            notes = _release_notes(args.tag, archive.name, verified_archive_notes(archive, args.metadata))
            if args.mode == "hotfix":
                _hotfix(args.tag, archive, notes)
            else:
                if not args.head or not re.fullmatch(r"[a-f0-9]{40}", args.head):
                    raise ValueError("Creating a release requires its full commit SHA")
                # Creating the ref fails without changing it if the tag already exists.
                _gh("api", "--method", "POST", f"repos/{os.environ['GH_REPO']}/git/refs", "-f", f"ref=refs/tags/{args.tag}", "-f", f"sha={args.head}")
                _gh("release", "create", args.tag, str(archive), "--verify-tag", "--title", args.tag, "--notes", notes)
    except (OSError, ValueError, KeyError, SyntaxError, BadZipFile, subprocess.SubprocessError) as exc:
        print(f"Stable publication failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
