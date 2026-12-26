"""Private geometry ABI. Also loaded by path by the build and parity tools."""

import ctypes as ct
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
from tempfile import NamedTemporaryFile
from weakref import finalize

ABI = 2
LIBRARIES = {
    "windows-x64": "ecf_tree.dll",
    "linux-x64": "libecf_tree.so",
}


def host_target():
    machine = platform.machine().lower()
    if ct.sizeof(ct.c_void_p) != 8 or machine not in ("amd64", "x86_64"):
        return None
    return {"win32": "windows-x64", "linux": "linux-x64"}.get(sys.platform)


def manifest(target, binary):
    return {"abi": ABI, "target": target, "sha256": sha256(binary).hexdigest()}


def verified_binary(folder: Path, target: str):
    info = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    binary = (folder / LIBRARIES[target]).read_bytes()
    if not binary or info != manifest(target, binary):
        raise ValueError(f"Invalid Preserve-follow library or manifest for {target}")
    return binary, info["sha256"]


def _cache_dll(cache: Path, binary: bytes, digest: str) -> Path:
    # Windows locks loaded DLLs even after the pool stops. Keep the installation
    # replaceable and give each build a distinct loader identity across upgrades.
    path = cache / f"ecf_tree-{digest}.dll"
    if path.is_file() and path.read_bytes() == binary:
        return path
    with NamedTemporaryFile(dir=cache, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(binary)
        except OSError:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def load_backend(root: Path, windows_cache):
    target = host_target()
    if target is None or not root.is_dir():
        return None
    folder = root / target
    binary, digest = verified_binary(folder, target)
    path = _cache_dll(windows_cache(), binary, digest) if sys.platform == "win32" else folder / LIBRARIES[target]
    return NativeBackend.from_path(path)


class NativeBackend:
    """Bind independent capabilities from a single ABI-checked library."""

    @classmethod
    def from_path(cls, path: Path):
        return cls(ct.CDLL(str(path.resolve(strict=True))))

    def __init__(self, lib):
        lib.ecf_abi_version.argtypes = []
        lib.ecf_abi_version.restype = ct.c_uint32
        if lib.ecf_abi_version() != ABI:
            raise ValueError("Incompatible Preserve-follow library version")

        contact = getattr(lib, "ecf_close_pairs", None)
        self.contact = _TriangleContact(contact) if contact is not None else None
        try:
            self.follow = WorkerPool(lib)
        except (AttributeError, RuntimeError) as exc:
            print(f"[ECF] Cannot start native Preserve-follow: {exc}", file=sys.stderr)
            self.follow = None


def _check_points(points):
    import numpy as np

    if points.dtype != np.float32 or points.ndim != 2 or points.shape[1] != 3 or not 0 < len(points) < 2**32:
        raise ValueError("Expected a nonempty float32 (N, 3) array with 32-bit row indices")
    if not points.flags.c_contiguous or not points.flags.aligned:
        raise ValueError("Native input must be contiguous and aligned")
    # The squared distance of any pair must fit in float32, including all three axes.
    if not (points.min() >= -5e18 and points.max() <= 5e18):
        raise ValueError("Coordinates must be finite and within the float32 distance range")


class WorkerPool:
    """One pool per registration. Every live tree keeps its pool alive."""

    def __init__(self, lib):
        ptr, size = ct.c_void_p, ct.c_size_t
        lib.ecf_create_pool.argtypes = []
        lib.ecf_create_pool.restype = ptr
        lib.ecf_destroy_pool.argtypes = [ptr]
        lib.ecf_destroy_pool.restype = None
        lib.ecf_build.argtypes = [ptr, size]
        lib.ecf_build.restype = ptr
        lib.ecf_destroy.argtypes = [ptr]
        lib.ecf_destroy.restype = None
        lib.ecf_query.argtypes = [ptr, ptr, size, size, ptr, ptr, ptr]
        lib.ecf_query.restype = ct.c_int32
        self.lib = lib
        self.handle = lib.ecf_create_pool()
        if not self.handle:
            raise RuntimeError("Could not start the Preserve-follow worker pool")
        finalize(self, lib.ecf_destroy_pool, self.handle)

    def __call__(self, points):
        return _Tree(self, points)


class _TriangleContact:
    def __init__(self, compare):
        ptr = ct.c_void_p
        compare.argtypes = [ptr, ptr, ptr, ct.c_size_t, ptr]
        compare.restype = ct.c_int32
        self.compare = compare

    def __call__(self, a, b, margins):
        import numpy as np

        n = len(margins)
        if a.shape != (n, 3, 3) or b.shape != a.shape or margins.shape != (n,):
            raise ValueError("Expected two triangle arrays and one clearance per pair")
        for array in (a, b, margins):
            if array.dtype != np.float64 or not array.flags.c_contiguous or not array.flags.aligned:
                raise ValueError("Triangle inputs must be contiguous, aligned float64 arrays")
        hits = np.empty(n, dtype=np.bool_)
        if self.compare(a.ctypes.data, b.ctypes.data, margins.ctypes.data, n, hits.ctypes.data):
            raise RuntimeError("Could not compare garment and body triangles")
        return hits


class _Tree:
    def __init__(self, pool, points):
        _check_points(points)
        self.pool = pool
        self.n = len(points)
        self.handle = pool.lib.ecf_build(points.ctypes.data, self.n)
        if not self.handle:
            raise RuntimeError("Could not build the Preserve-follow tree")
        finalize(self, pool.lib.ecf_destroy, self.handle)

    def query(self, points, k):
        import numpy as np

        _check_points(points)
        if not 1 <= k <= min(self.n, 64):
            raise ValueError("Expected 1 to 64 neighbors, not exceeding the fitted row count")
        shape = len(points) if k == 1 else (len(points), k)
        distances = np.empty(shape, dtype=np.float32)
        rows = np.empty(shape, dtype=np.uint32)
        status = self.pool.lib.ecf_query(self.handle, points.ctypes.data, len(points), k, distances.ctypes.data, rows.ctypes.data, self.pool.handle)
        if status:
            raise RuntimeError(f"Preserve-follow query failed (status {status})")
        return distances, rows
