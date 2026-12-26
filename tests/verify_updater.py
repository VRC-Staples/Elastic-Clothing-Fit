#!/usr/bin/env python
"""Run the updater behavior checks without Blender or network access."""

from pathlib import Path
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_updater_attempt.py", "tests/test_updater_release.py"],
        cwd=root,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
