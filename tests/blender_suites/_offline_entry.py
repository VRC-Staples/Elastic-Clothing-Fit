"""Run one trusted checkout script in a disposable background Blender process."""

from contextlib import contextmanager
import json
from pathlib import Path
import runpy
import socket
import sys

import bpy


def forbid_network(*_args, **_kwargs):
    raise RuntimeError("Network access is outside this verification run.")


@contextmanager
def _observe_operators(classes):
    # Watch return sites, not dispatch strings. Several registered operators
    # inherit the same execute method, so identify the instance at return.
    monitor = sys.monitoring
    tool = monitor.COVERAGE_ID
    event = monitor.events.PY_RETURN
    names = {cls: cls.bl_idname.removeprefix("efit.") for cls in classes if issubclass(cls, bpy.types.Operator)}
    codes = {cls.execute.__code__ for cls in names}
    calls = {}

    def returned(code, offset, result):
        frame = sys._getframe(1)
        name = names.get(type(frame.f_locals["self"]))
        if name is None:  # Direct calls using a diagnostic reporter are not registered operator executions.
            return
        outcomes = calls.setdefault(name, {})
        for status in result:
            outcomes[status] = outcomes.get(status, 0) + 1

    monitor.use_tool_id(tool, "ECF offline operators")
    try:
        monitor.register_callback(tool, event, returned)
        for code in codes:
            monitor.set_local_events(tool, code, event)
        yield
    finally:
        for code in codes:
            monitor.set_local_events(tool, code, 0)
        monitor.register_callback(tool, event, None)
        monitor.free_tool_id(tool)
        # Keep the entire receipt, including its newline, in one write.
        sys.stdout.write("\n@@ECF_OPERATORS@@ " + json.dumps(calls, sort_keys=True) + "\n")
        sys.stdout.flush()


def main():
    root, script_name, *native = sys.argv[sys.argv.index("--") + 1 :]
    observe = "--observe-operators" in native
    if observe:
        native.remove("--observe-operators")
    root = Path(root).resolve()
    suites = Path(__file__).resolve().parent
    script = suites / script_name
    sys.path[:0] = [str(root), str(suites)]
    sys.argv = [str(script), "--", "--programmatic"]

    if not bpy.app.background or bpy.app.online_access or not __debug__:
        raise RuntimeError("Use background Blender with offline mode and Python assertions enabled.")
    socket.getaddrinfo = socket.create_connection = socket.socket.connect = socket.socket.connect_ex = forbid_network
    import elastic_fit

    if Path(elastic_fit.__file__).resolve() != root / "elastic_fit" / "__init__.py":
        raise RuntimeError("Blender imported the add-on from outside the selected checkout.")
    elastic_fit.deps.attempt_import = lambda: False
    elastic_fit.updater.check_for_update = lambda: None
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
        if observe:
            with _observe_operators(elastic_fit._classes):
                runpy.run_path(str(script), run_name="__main__")
        else:
            runpy.run_path(str(script), run_name="__main__")
    finally:
        elastic_fit.unregister()


if __name__ == "__main__":
    main()
