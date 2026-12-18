"""Load benchmark controls from a trusted, isolated working directory."""

from importlib import import_module
from pathlib import Path


def rust_backend(directory: Path):
    from tools.build_native import native

    backend = native.NativeBackend.from_path(directory / native.LIBRARIES[native.host_target()])
    if backend.follow is None:
        raise RuntimeError("Expected a native Preserve-follow tree")
    return backend


def factories(names, directory: Path):
    result = {}
    if "pykdtree" in names:
        module = import_module("pykdtree.kdtree")
        # Windows runners can reach the temporary directory through a junction.
        if not module.__file__ or Path(module.__file__).resolve().parent != directory.resolve() / "pykdtree":
            raise RuntimeError("Expected the unpacked reference wheel")
        result["pykdtree"] = module.KDTree
    if "rust" in names:
        result["rust"] = rust_backend(directory).follow
    return result
