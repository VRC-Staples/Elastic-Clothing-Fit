import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest


VERIFY = Path(__file__).resolve().parents[1] / "tools" / "release_metadata.py"


@pytest.mark.parametrize("damage", ["", "minimum", "digest", "extra-field"])
def test_verify_release_metadata(tmp_path, damage):
    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("elastic_fit/__init__.py", 'bl_info = {"blender": (4, 2, 0)}\nraise RuntimeError("do not execute source")\n')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    minimum = "99.0.0" if damage == "minimum" else "4.2.0"
    claimed_digest = "0" * 64 if damage == "digest" else digest
    metadata = f"SHA256: {claimed_digest}\nBLENDER_MIN={minimum}\n"
    if damage == "extra-field":
        metadata += "TRAILING=bad\n"
    notes = tmp_path / "archive-metadata.txt"
    notes.write_text(metadata, encoding="utf-8")
    result = subprocess.run([sys.executable, "-B", str(VERIFY), str(archive), str(notes)], capture_output=True, text=True, timeout=20)
    if damage:
        assert result.returncode == 1
        assert not result.stdout
        assert "does not match the archive" in result.stderr
    else:
        assert result.returncode == 0
        assert result.stdout == f"SHA256: {digest}\nBLENDER_MIN=4.2.0\n"
