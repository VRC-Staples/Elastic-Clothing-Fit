# REQUIRES: elastic_fit addon installed and enabled.
#           No .blend file is needed for these tests.
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed

from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

_blend_root = None
_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
_i = 0
while _i < len(_argv):
    if _argv[_i] == "--blend-root" and _i + 1 < len(_argv):
        _blend_root = _argv[_i + 1]
        _i += 2
    else:
        _i += 1

_failed = 0


def _assert_true(condition, label):
    global _failed
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        _failed += 1
    return condition


def _assert_equal(actual, expected, label):
    global _failed
    ok = actual == expected
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  (got {actual!r}, expected {expected!r})"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


def _assert_in_range(value, lo, hi, label):
    global _failed
    ok = lo <= value <= hi
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  (got {value!r}, expected [{lo}, {hi}])"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


def _assert_all_in_range(mapping, lo, hi, label):
    global _failed
    bad = {k: v for k, v in mapping.items() if not (lo <= v <= hi)}
    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    extra = "" if ok else f"  ({len(bad)} out of range, e.g. {list(bad.items())[:3]})"
    print(f"  [{status}] {label}{extra}")
    if not ok:
        _failed += 1
    return ok


import bpy

p = bpy.context.scene.efit_props

print("\n=== STEP 1: Verify defaults ===")
_assert_equal(type(p).bl_rna.properties["ui_tab"].default, "FULL", "ui_tab default is FULL")
_assert_equal(type(p).bl_rna.properties["fit_mode"].default, "FULL", "fit_mode default is FULL")
_assert_equal(type(p).bl_rna.properties["use_exclusive_mode"].default, False, "use_exclusive_mode default is False")

print("\n=== STEP 2: Verify EXCLUSIVE tab no longer exists ===")
tab_items = [item.identifier for item in type(p).bl_rna.properties["ui_tab"].enum_items]
_assert_true("EXCLUSIVE" not in tab_items, f"EXCLUSIVE not in ui_tab enum items {tab_items}")
_assert_true("FULL" in tab_items, "FULL tab still present")
_assert_true("TOOLS" in tab_items, "TOOLS tab still present")
_assert_true("UPDATE" in tab_items, "UPDATE tab still present")
_assert_equal(len(tab_items), 3, "ui_tab has exactly 3 items (FULL, TOOLS, UPDATE)")

print("\n=== STEP 3: use_exclusive_mode toggle syncs fit_mode ===")
p.use_exclusive_mode = False
p.fit_mode = "FULL"
_assert_equal(p.use_exclusive_mode, False, "use_exclusive_mode starts False")
_assert_equal(p.fit_mode, "FULL", "fit_mode starts FULL")

p.use_exclusive_mode = True
_assert_equal(p.use_exclusive_mode, True, "use_exclusive_mode set to True")
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode synced to EXCLUSIVE when toggle enabled")

p.use_exclusive_mode = False
_assert_equal(p.use_exclusive_mode, False, "use_exclusive_mode set back to False")
_assert_equal(p.fit_mode, "FULL", "fit_mode synced back to FULL when toggle disabled")

print("\n=== STEP 4: Switching tabs does not alter use_exclusive_mode or fit_mode ===")
p.ui_tab = "FULL"
p.use_exclusive_mode = True
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode is EXCLUSIVE before tab switch")

p.ui_tab = "TOOLS"
_assert_equal(p.ui_tab, "TOOLS", "ui_tab set to TOOLS")
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode unchanged when switching to TOOLS")
_assert_equal(p.use_exclusive_mode, True, "use_exclusive_mode unchanged when switching to TOOLS")

p.ui_tab = "UPDATE"
_assert_equal(p.ui_tab, "UPDATE", "ui_tab set to UPDATE")
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode unchanged when switching to UPDATE")
_assert_equal(p.use_exclusive_mode, True, "use_exclusive_mode unchanged when switching to UPDATE")

p.ui_tab = "FULL"
_assert_equal(p.ui_tab, "FULL", "ui_tab back to FULL")
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode still EXCLUSIVE after returning to FULL tab")
_assert_equal(p.use_exclusive_mode, True, "use_exclusive_mode still True after returning to FULL tab")

p.use_exclusive_mode = False

print("\n=== STEP 5: Verify collapse toggles exist and respond ===")
toggle_props = [
    "show_fit_settings",
    "show_shape_preservation",
    "show_preserve_group",
    "show_displacement_smoothing",
    "show_offset_fine_tuning",
    "show_misc",
]
for prop in toggle_props:
    _assert_true(hasattr(p, prop), f"property {prop!r} exists")
    original = getattr(p, prop)
    setattr(p, prop, not original)
    _assert_equal(getattr(p, prop), not original, f"{prop!r} toggles correctly")
    setattr(p, prop, original)

from elastic_fit import panels

print("\n=== STEP 6: Advanced Settings controls visibility ===")
p.show_displacement_smoothing = True
for expanded in (False, True):
    p.show_advanced = expanded
    layout = Mock()
    panels._full_tab(layout, p, bpy.context, None)
    shows_passes = any(call[0].endswith(".prop") and call.args == (p, "disp_smooth_passes") for call in layout.mock_calls)
    _assert_equal(shows_passes, expanded, f"Advanced expanded={expanded}: shows displacement smoothing controls")


def _labels(layout, icon=None):
    return [
        call.kwargs.get("text", "")
        for call in layout.mock_calls
        if call[0].split(".")[-1] == "label" and (icon is None or call.kwargs.get("icon") == icon)
    ]


def _check_mesh_picker_guidance():
    original = (p.body_obj, p.clothing_obj)
    mesh = bpy.data.meshes.new("ECF_PickerFixture")
    body = bpy.data.objects.new("ECF_PickerBody", mesh)
    clothing = bpy.data.objects.new("ECF_PickerClothing", mesh)
    try:
        for body_obj, clothing_obj, missing in (
            (None, None, "both"),
            (body, None, "clothing"),
            (None, clothing, "body"),
            (body, clothing, "none"),
        ):
            p.body_obj, p.clothing_obj = body_obj, clothing_obj
            layout = Mock()
            panels._draw_mesh_pickers(layout, p)
            info = " ".join(_labels(layout, icon="INFO")).lower()
            _assert_equal(("body" in info, "clothing" in info), (body_obj is None, clothing_obj is None), f"mesh picker identifies missing inputs: {missing}")
    finally:
        p.body_obj, p.clothing_obj = original
        bpy.data.objects.remove(body)
        bpy.data.objects.remove(clothing)
        bpy.data.meshes.remove(mesh)


_check_mesh_picker_guidance()


def _check_preview_exits():
    # Starting Fit via search must not strand the user on a disabled Tools or Update tab.
    sys.path.insert(0, str(Path(__file__).parent))
    from _programmatic_geometry import make_icosphere
    body = make_icosphere("Preview body", subdivisions=1)
    clothing = make_icosphere("Preview clothing", radius=1.25, subdivisions=1)
    p.body_obj, p.clothing_obj = body, clothing
    p.proxy_triangles = 10000
    p.smooth_iterations = 0
    bpy.context.view_layer.update()
    try:
        for tab in ("TOOLS", "UPDATE"):
            p.ui_tab = tab
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"start a fit from {tab}")
            panel = Mock()
            panels.SVRC_PT_elastic_fit.draw(panel, bpy.context)
            actions = {call.args[0] for call in panel.layout.mock_calls if call[0].endswith("operator")}
            _assert_true({"efit.preview_apply", "efit.preview_cancel"} <= actions, f"both Preview exits are visible from {tab}")
            _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"leave Preview from {tab}")
    finally:
        p.body_obj = p.clothing_obj = None
        for obj in (body, clothing):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)


_check_preview_exits()

print("\n=== STEP 7: Update tab shows progress through rediscovery ===")

state = dict(panels.updater.get_state(), status="available", tag="v9.1.0", transfer_tag="v9.0.0", progress=0.42, can_download=False)
layout = Mock()
with patch.object(panels.updater, "get_state", return_value=state):
    panels._draw_update_tab(layout, bpy.context)
labels = _labels(layout)
_assert_true("Downloading v9.0.0... 42%" in labels, "tab shows progress for active download")
_assert_true("Update available: v9.1.0" in labels, "tab also shows the newly discovered release")
_assert_true(not any("efit.download_update" in call.args for call in layout.mock_calls), "tab does not offer a second download during the active transfer")
major, minor, patchlevel = bpy.app.version
_assert_true(("Blender", f"v{major}.{minor}.{patchlevel}") in zip(labels, labels[1:]), "Update tab displays the running Blender version with the v prefix")


def _check_update_save_guidance():
    ready = dict(panels.updater.get_state(), status="ready", install_tag="v9.0.0")
    with tempfile.TemporaryDirectory() as directory, patch.object(panels.updater, "get_state", return_value=ready):
        _assert_equal(bpy.data.filepath, "", "update guidance fixture starts untitled")
        for saved in (False, True):
            if saved:
                path = Path(directory) / "Local Update Fixture.blend"
                _assert_equal(bpy.ops.wm.save_as_mainfile(filepath=str(path)), {"FINISHED"}, "temporary update guidance fixture saves")
            layout = Mock()
            panels._draw_update_tab(layout, bpy.context)
            warnings = [text.lower() for text in _labels(layout)]
            untitled = any("untitled" in label and "unsaved" in label for label in warnings)
            can_reopen = any(call[0].endswith("prop") and "update_reopen_file" in call.args for call in layout.mock_calls)
            _assert_equal((untitled, can_reopen), (not saved, saved), f"saved={saved}: update warning and reopen control match file state")


_check_update_save_guidance()


def _check_failed_save():
    from elastic_fit import operators

    # Keep both the save and restart boundaries off the actual Blender session.
    with (
        patch.object(operators, "bpy") as app,
        patch.object(panels.updater, "can_install", return_value=True),
        patch.object(panels.updater, "install_and_restart") as restart,
    ):
        app.data.filepath = "Working copy.blend"
        app.data.is_dirty = True
        app.ops.wm.save_mainfile.side_effect = [{"CANCELLED"}, RuntimeError("Write failed"), {"FINISHED"}]
        p.update_save_file = p.update_reopen_file = True
        for reason in ("canceled", "failed"):
            _assert_equal(bpy.ops.efit.install_restart(), {"CANCELLED"}, f"A {reason} save cancels Restart and Install")
            _assert_true(not restart.called, f"A {reason} save leaves Blender open")
        _assert_equal(bpy.ops.efit.install_restart(), {"FINISHED"}, "Restart can retry after saving succeeds")
        _assert_equal(restart.call_args.kwargs["reopen_filepath"], app.data.filepath, "Restart reopens the saved file")


_check_failed_save()

print("\n=== ALL UX TAB TESTS COMPLETE ===")

sys.exit(0 if _failed == 0 else 1)
