import argparse
import ast
import hashlib
from pathlib import Path
import re
import sys
from typing import BinaryIO
import zipfile


def _sha256_stream(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(65536), b""):
        digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return _sha256_stream(stream)


def parse_bl_info_tuple(field: str, text: str, source: str | Path) -> tuple[int, int, int]:
    error = f"Could not parse bl_info['{field}'] tuple from {source}"
    definitions = [
        node.value
        for node in ast.parse(text, filename=str(source)).body
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "bl_info" for target in node.targets)
    ]
    if len(definitions) != 1 or not isinstance(definitions[0], ast.Dict):
        raise ValueError(error)
    try:
        values = ast.literal_eval(definitions[0]).get(field)
    except ValueError as exc:
        raise ValueError(error) from exc
    if not isinstance(values, tuple) or len(values) != 3:
        raise ValueError(error)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError(f"bl_info['{field}'] must contain non-negative integers in {source}")
    return values


def archive_notes(zip_path: Path) -> str:
    """Return the digest and Blender minimum of the ZIP without executing add-on code."""
    member = "elastic_fit/__init__.py"
    with zip_path.open("rb") as stream:
        with zipfile.ZipFile(stream) as archive:
            files = [entry for entry in archive.infolist() if entry.filename == member]
            if len(files) != 1:
                raise ValueError(f"Expected exactly one {member} in {zip_path}")
            source = archive.read(files[0]).decode("utf-8")
            # Release names drive discovery. A renamed ZIP must not advertise
            # a different version or turn a nightly into a stable update.
            package = re.fullmatch(r"ElasticClothingFit-v([0-9]+\.[0-9]+\.[0-9]+)(?:-nightly-([0-9]{8,12}))?\.zip", zip_path.name)
            if package:
                version = parse_bl_info_tuple("version", source, f"{zip_path}:{member}")
                if package[1] != ".".join(map(str, version)):
                    raise ValueError("Archive filename does not match the packaged add-on version")
                markers = [entry for entry in archive.infolist() if entry.filename == "elastic_fit/_nightly.txt"]
                if package[2] is None:
                    if markers:
                        raise ValueError("Stable archive contains a nightly marker")
                elif len(markers) != 1 or archive.read(markers[0]).decode("utf-8").split()[:1] != [package[2]]:
                    raise ValueError("Nightly archive does not match its build timestamp")
        major, minor, patch = parse_bl_info_tuple("blender", source, f"{zip_path}:{member}")
        stream.seek(0)
        digest = _sha256_stream(stream)
    return f"SHA256: {digest}\nBLENDER_MIN={major}.{minor}.{patch}\n"


def verified_archive_notes(archive: Path, metadata: Path) -> str:
    expected = archive_notes(archive)
    if metadata.read_text(encoding="utf-8") != expected:
        raise ValueError("Release metadata does not match the archive")
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify release notes against the packaged add-on")
    parser.add_argument("archive", type=Path)
    parser.add_argument("metadata", type=Path)
    args = parser.parse_args()
    try:
        expected = verified_archive_notes(args.archive, args.metadata)
    except (OSError, ValueError, SyntaxError, zipfile.BadZipFile) as exc:
        print(f"Cannot verify release metadata: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(expected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
