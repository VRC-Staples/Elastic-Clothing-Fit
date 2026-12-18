"""Run one trusted checkout script in a disposable background Blender process."""

from pathlib import Path
import runpy
import socket
import sys

import bpy


def forbid_network(*_args, **_kwargs):
    raise RuntimeError("Network access is outside this verification run.")


def main():
    root, script_name, *native = sys.argv[sys.argv.index("--") + 1 :]
    root = Path(root).resolve()
    suites = Path(__file__).resolve().parent
    script = suites / script_name
    sys.path[:0] = [str(root), str(suites)]
    sys.argv = [str(script), "--", "--programmatic"]

    # 3.6 has no offline switch. All versions also block sockets and add-on services below.
    if not bpy.app.background or (bpy.app.version >= (4, 2, 0) and bpy.app.online_access) or not __debug__:
        raise RuntimeError("Use background Blender with offline mode and Python assertions enabled.")
    socket.getaddrinfo = socket.create_connection = socket.socket.connect = socket.socket.connect_ex = forbid_network
    import elastic_fit

    if Path(elastic_fit.__file__).resolve() != root / "elastic_fit" / "__init__.py":
        raise RuntimeError("Blender imported the add-on from outside the selected checkout.")
    elastic_fit.deps.attempt_import = lambda: False
    elastic_fit.updater.check_for_update = lambda: None
    elastic_fit._efit_start_mcp_server = lambda: None
    elastic_fit.register()
    try:
        if native:
            from elastic_fit._native_tree import load_backend

            elastic_fit.deps.set_native_backend(load_backend(Path(native[0]), Path.cwd))
            if script_name in {"check_clearance.py", "check_regions.py"}:
                if elastic_fit.deps.contact_backend() is None:
                    raise RuntimeError("Expected native triangle contact for this check.")
            elif elastic_fit.deps.follow_backend() is None:
                raise RuntimeError("Expected native Preserve-follow for this check.")
        runpy.run_path(str(script), run_name="__main__")
    finally:
        elastic_fit.unregister()


if __name__ == "__main__":
    main()
