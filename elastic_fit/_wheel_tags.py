"""Compatibility rules for bundled pykdtree wheels, independent of Blender."""

from typing import NamedTuple


class WheelTags(NamedTuple):
    python: str
    abi: str
    platform: str

    def matches_cpython(self, python: str, *, free_threaded: bool = False) -> bool:
        return self.python == python and self.abi == (f"{python}t" if free_threaded else python)

    def supports_platform(self, platform: str) -> bool:
        return platform in self.platform.split(".")


def pykdtree_tags(filename: str) -> WheelTags | None:
    if not filename.endswith(".whl") or "/" in filename or "\\" in filename:
        return None
    fields = filename[:-4].split("-")
    if len(fields) not in (5, 6) or fields[0] != "pykdtree" or not all(fields[1:]):
        return None
    return WheelTags(*fields[-3:])
