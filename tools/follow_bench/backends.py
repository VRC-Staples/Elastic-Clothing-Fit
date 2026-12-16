"""Load benchmark controls from a trusted, isolated working directory."""

from importlib import import_module
from pathlib import Path


def factories(names, directory: Path):
    result = {}
    if "pykdtree" in names:
        module = import_module("pykdtree.kdtree")
        # Windows runners can reach the temporary directory through a junction.
        if not module.__file__ or Path(module.__file__).resolve().parent != directory.resolve() / "pykdtree":
            raise RuntimeError("Expected the unpacked reference wheel")
        result["pykdtree"] = module.KDTree
    if "rust" in names:
        from tools.build_native import native

        result["rust"] = native.WorkerPool(directory / native.LIBRARIES[native.host_target()])
    return result
