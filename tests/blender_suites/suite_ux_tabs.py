# REQUIRES: elastic_fit addon installed and enabled.
#           No .blend file is needed for these tests.
# Exit codes:
#   0 — all assertions passed
#   1 — one or more [FAIL] lines were printed

from functools import partial
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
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
from elastic_fit import panels

p = bpy.context.scene.efit_props


class _PanelProbe:
    """Draw the real panel. A control is absent, disabled, or enabled by its entire layout branch."""

    def __init__(self):
        self.controls = {}
        self._labels = []
        self.layout = self._section()
        panels.SVRC_PT_elastic_fit.draw(self, bpy.context)

    def _section(self, *parents, **kwargs):
        layout = Mock(enabled=True, active=True)
        branch = (*parents, layout)
        layout.row = layout.column = layout.box = layout.split = partial(self._section, *branch)

        def record(name):
            self.controls[name] = self.controls.get(name, False) or all(item.enabled and item.active for item in branch)

        def prop(owner, name, *args, **kwargs):
            if owner == p:
                record(name)

        def operator(name, **kwargs):
            record(name)
            return SimpleNamespace()

        layout.prop = layout.prop_search = prop
        layout.operator = operator
        layout.label = lambda *, text="", icon=None: self._labels.append((text, icon))
        return layout

    def labels(self, icon=None):
        return [text for text, kind in self._labels if icon is None or kind == icon]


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

print("\n=== STEP 3: Exclusive fitting changes the group controls ===")
p.use_exclusive_mode = True
_assert_equal(p.fit_mode, "EXCLUSIVE", "fit_mode synced to EXCLUSIVE when toggle enabled")
exclusive = _PanelProbe().controls
_assert_true(exclusive.get("efit.exclusive_group_add") and "show_preserve_group" not in exclusive, "exclusive fitting offers groups to fit instead of Preserve Group")

print("\n=== STEP 4: Switch tabs without leaving exclusive fitting ===")
for tab, control in (("TOOLS", "show_mesh_split"), ("UPDATE", "efit.check_update"), ("FULL", "efit.exclusive_group_add")):
    p.ui_tab = tab
    controls = _PanelProbe().controls
    _assert_true(controls.get("ui_tab") and controls.get(control), f"{tab} exposes {control} and the tab selector")
    _assert_equal((p.fit_mode, p.use_exclusive_mode), ("EXCLUSIVE", True), f"{tab} keeps exclusive fitting selected")

p.use_exclusive_mode = False
_assert_equal(p.fit_mode, "FULL", "fit_mode synced back to FULL when toggle disabled")
full = _PanelProbe().controls
_assert_true(full.get("show_shape_preservation") and "efit.exclusive_group_add" not in full, "full fitting offers local adjustments instead of target rows")


def _check_sections():
    ordinary = (
        ("show_fit_settings", "fit_amount"),
        ("show_fit_settings", "smooth_iterations"),
        ("show_shape_preservation", "efit.add_adjustment"),
    )
    advanced = (
        ("show_displacement_smoothing", "disp_smooth_passes"),
        ("show_misc", "efit.reset_defaults"),
    )
    p.show_advanced = True
    for toggle, control in (*ordinary, *advanced):
        setattr(p, toggle, False)
        folded = _PanelProbe().controls
        _assert_true(folded.get(toggle) and control not in folded, f"collapsed {toggle} hides {control} and can be expanded")
        setattr(p, toggle, True)
        expanded = _PanelProbe().controls
        _assert_true(expanded.get(toggle) and expanded.get(control), f"expanded {toggle} makes {control} available")

    p.show_advanced = False
    folded = _PanelProbe().controls
    _assert_true(folded.get("show_advanced") and folded.get("fit_amount"), "ordinary Fit controls stay available outside Advanced Settings")
    _assert_true("fit_solver" not in folded and "proxy_triangles" not in folded, "advanced setup stays out of the default path")
    for toggle, control in advanced:
        _assert_true(toggle not in folded and control not in folded, f"collapsed Advanced Settings hides expanded {toggle}")


def _check_tool_sections():
    p.ui_tab = "TOOLS"
    sections = {
        "show_mesh_split": "mesh_split",
        "show_mesh_join": "mesh_join",
        "show_mesh_cleanup": "recalculate_normals flip_normals apply_transforms",
        "show_avatar_repair": "fix_model translate_avatar",
        "show_material_tools": "repair_materials combine_materials convert_textures_png create_atlas",
        "show_armature_display": "armature_display",
        "show_merge_armatures": "merge_armatures",
        "show_bone_tools": "create_root_bone remove_zero_weight_bones merge_weights_to_parents reduce_bone_chains remove_bone_constraints attach_mesh_to_bone",
        "show_pose_tools": "start_pose stop_pose pose_to_shape_key pose_to_rest shape_key_to_basis",
        "show_face_tools": "create_eye_tracking adjust_eyes test_eye_tracking reset_eye_tracking create_visemes",
    }
    for toggle, tools in sections.items():
        names = {"efit." + tool for tool in tools.split()}
        setattr(p, toggle, False)
        hidden = _PanelProbe().controls
        _assert_true(hidden.get(toggle) and names.isdisjoint(hidden), f"{toggle} collapses its tools")
        setattr(p, toggle, True)
        visible = _PanelProbe().controls
        _assert_true(all(visible.get(name) for name in names), f"{toggle} exposes {tools}")
    for weld in (True, False):
        p.mesh_join_merge = weld
        _assert_equal("mesh_join_threshold" in _PanelProbe().controls, weld, f"weld distance follows Merge: {weld}")
    p.ui_tab = "FULL"


def _check_solver_controls():
    p.show_advanced = False
    pose = {"minimum_clearance", "efit.check_pose", "efit.corrective"}
    controls = _PanelProbe().controls
    _assert_true(all(controls.get(key) for key in pose), "Classic users can check a pose without opening the solver settings")
    p.show_proximity_falloff = True
    p.use_proximity_falloff = True
    p.use_proximity_group_tuning = True
    controls = _PanelProbe().controls
    _assert_true(controls.get("efit.add_adjustment") and controls.get("proximity_start"), "Global falloff stays available until a group is added")
    p.use_proximity_group_tuning = p.use_proximity_falloff = False
    _assert_true("proximity_start" not in _PanelProbe().controls, "Disabling falloff hides distance tuning")
    p.fit_solver = "CONSTRAINED"
    groups = {"seam_group", "rigid_group", "clearance_group"}
    p.show_constraint_groups = True
    _assert_true(groups.isdisjoint(_PanelProbe().controls), "no unassigned region fields")
    p.seam_group = p.rigid_group = p.clearance_group = "Panel"
    p.detail_groups.add().group_name = "Panel"
    p.show_advanced = True
    p.show_constraint_groups = False
    hidden = _PanelProbe().controls
    _assert_true(hidden.get("minimum_clearance") and groups.isdisjoint(hidden), "Global clearance stays visible when groups collapse")
    p.show_constraint_groups = True
    controls = _PanelProbe().controls
    _assert_true(all(controls.get(key) for key in groups) and "efit.detail_group_remove" not in controls, "Constrained shows assigned region pickers")
    _assert_true(controls.get("efit.check_pose") and controls.get("efit.corrective"), "Constrained users can check the same pose")
    p.fit_solver = "CLASSIC"
    controls = _PanelProbe().controls
    _assert_true(controls.get("efit.detail_group_remove") and groups.isdisjoint(controls), "Classic restores existing details without region pickers")
    p.seam_group = p.rigid_group = p.clearance_group = ""
    p.detail_groups.clear()


def _check_fit_panel():
    sys.path.insert(0, str(Path(__file__).parent))
    from _programmatic_geometry import make_icosphere

    body = make_icosphere("Preview body", subdivisions=1)
    clothing = make_icosphere("Preview clothing", radius=1.25, subdivisions=1)
    bpy.context.view_layer.update()
    try:
        print("\n=== STEP 5: Mesh selection and collapsible Fit controls ===")
        for body_obj, clothing_obj, missing in (
            (None, None, "both"),
            (body, None, "clothing"),
            (None, clothing, "body"),
            (body, clothing, "none"),
        ):
            p.body_obj, p.clothing_obj = body_obj, clothing_obj
            panel = _PanelProbe()
            info = " ".join(panel.labels(icon="INFO")).lower()
            _assert_equal(("body" in info, "clothing" in info), (body_obj is None, clothing_obj is None), f"mesh picker identifies missing inputs: {missing}")
            _assert_equal(panel.controls.get("efit.fit"), missing == "none", f"Fit availability with missing inputs: {missing}")

        p.use_exclusive_mode = True
        _assert_equal(_PanelProbe().controls.get("efit.fit"), False, "Fit is disabled without any groups to fit")
        p.use_exclusive_mode = False
        p.show_shape_preservation = True
        _assert_true("efit.add_adjustment" not in _PanelProbe().controls, "no group picker until clothing has groups")
        clothing.vertex_groups.new(name="Panel").add([0, 1], 1, "REPLACE")
        _check_sections()
        _check_solver_controls()
        _check_tool_sections()

        clothing.shape_key_add(name="Basis")
        clothing.shape_key_add(name="Cuff")
        panel = _PanelProbe()
        _assert_true(not panel.controls["efit.fit"] and panel.controls.get("efit.working_copy"),
                     "shape keys offer a working copy instead of fitting the original")
        clothing.shape_key_clear()
        other = bpy.data.scenes.new("Wardrobe")
        try:
            other.collection.objects.link(clothing)
            bevel = clothing.modifiers.new("Cuff", "BEVEL")
            panel = _PanelProbe()
            _assert_true(not panel.controls["efit.fit"] and "efit.clear_blockers" not in panel.controls,
                         "sharing the object across scenes blocks fitting and deletion")
            _assert_true(panel.controls.get("efit.working_copy"), "shared clothing can be copied without editing the original")
            _assert_true(panel.controls["efit.check_pose"], "shared clothing can still be inspected")
            clothing.modifiers.remove(bevel)
        finally:
            bpy.data.scenes.remove(other)

        print("\n=== STEP 6: Preview exits stay accessible from other tabs ===")
        p.proxy_triangles = 10000
        p.smooth_iterations = 0
        for tab in ("TOOLS", "UPDATE"):
            p.ui_tab = tab
            p.show_fit_settings = False
            _assert_equal(bpy.ops.efit.fit(), {"FINISHED"}, f"start a fit from {tab}")
            controls = _PanelProbe().controls
            _assert_true(controls.get("efit.preview_apply") and controls.get("efit.preview_cancel"), f"both Preview exits are enabled from {tab}")
            _assert_true(controls.get("fit_amount") and "proxy_triangles" not in controls, "Preview keeps Fit Amount editable but hides proxy setup")
            _assert_true("efit.add_adjustment" not in controls and "fit_solver" not in controls, "Preview locks structural changes")
            _assert_true("efit.check_pose" not in controls and "efit.corrective" not in controls, "finish Preview before pose operations")
            linked = bpy.data.objects.new("Linked clothing", clothing.data)
            try:
                controls = _PanelProbe().controls
                _assert_equal((controls.get("efit.preview_apply"), controls.get("efit.preview_cancel")), (False, True), "shared clothing can be restored but not applied")
                _assert_true(not controls.get("fit_amount"), "Preview does not offer edits that cannot reach the shared mesh")
            finally:
                bpy.data.objects.remove(linked)
            _assert_equal(bpy.ops.efit.preview_cancel(), {"FINISHED"}, f"leave Preview from {tab}")
    finally:
        p.body_obj = p.clothing_obj = None
        for obj in (body, clothing):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)


_check_fit_panel()

print("\n=== STEP 7: Update tab shows progress through rediscovery ===")

p.ui_tab = "UPDATE"
for developer, local, nightly in ((False, False, False), (False, False, True), (True, False, False), (True, True, False)):
    p.use_nightly_channel = nightly
    with patch.object(panels, "_cached_developer_mode", developer), patch.object(panels.updater, "_is_dev_mode", return_value=local):
        controls = _PanelProbe().controls
        _assert_equal(("use_nightly_channel" in controls, "dev_update_url" in controls), (developer or nightly, developer and local),
                      f"Channel and server visibility: developer={developer}, local={local}, nightly={nightly}")
state = dict(panels.updater.get_state(), status="available", tag="v9.1.0", transfer_tag="v9.0.0", progress=0.42, can_download=False)
with patch.object(panels.updater, "get_state", return_value=state):
    panel = _PanelProbe()
labels = panel.labels()
_assert_true("Downloading v9.0.0... 42%" in labels, "tab shows progress for active download")
_assert_true("Update available: v9.1.0" in labels, "tab also shows the newly discovered release")
_assert_true("efit.download_update" not in panel.controls, "tab does not offer a second download during the active transfer")
major, minor, patchlevel = bpy.app.version
_assert_true(("Blender", f"v{major}.{minor}.{patchlevel}") in zip(labels, labels[1:]), "Update tab displays the running Blender version with the v prefix")

for reason, blocked, available in (("compatible", False, True), ("worker busy", False, False), ("requires newer Blender", True, False)):
    offer = dict(state, transfer_tag="", blender_blocked=blocked, blender_min_required=(99, 0, 0) if blocked else (3, 6, 0), can_download=available)
    with patch.object(panels.updater, "get_state", return_value=offer):
        panel = _PanelProbe()
    _assert_equal(panel.controls.get("efit.download_update"), available, f"{reason}: Download availability")
    _assert_equal(panel.controls.get("efit.check_update"), True, f"{reason}: a new check is still available")
    _assert_equal(any("99.0.0" in label for label in panel.labels(icon="ERROR")), blocked, f"{reason}: show unmet Blender requirement")


def _check_update_save_guidance():
    ready = dict(panels.updater.get_state(), status="ready", install_tag="v9.0.0")
    with tempfile.TemporaryDirectory() as directory, patch.object(panels.updater, "get_state", return_value=ready):
        _assert_equal(bpy.data.filepath, "", "update guidance fixture starts untitled")
        for saved in (False, True):
            if saved:
                path = Path(directory) / "Local Update Fixture.blend"
                _assert_equal(bpy.ops.wm.save_as_mainfile(filepath=str(path)), {"FINISHED"}, "temporary update guidance fixture saves")
            panel = _PanelProbe()
            warnings = [text.lower() for text in panel.labels()]
            untitled = any("untitled" in label and "unsaved" in label for label in warnings)
            reopen = panel.controls.get("update_reopen_file")
            _assert_equal((untitled, reopen), (not saved, True if saved else None), f"saved={saved}: update warning and reopen control match file state")
            _assert_equal(panel.controls.get("efit.install_restart"), saved or not bpy.data.is_dirty,
                          "Restart and Install requires a save destination for unsaved changes")


_check_update_save_guidance()


def _check_failed_save():
    from elastic_fit import operators

    # Keep both the save and restart boundaries off the actual Blender session.
    ready = dict(panels.updater.get_state(), status="ready", install_tag="v9.0.0")
    with (
        patch.object(operators, "bpy") as app,
        patch.object(panels, "bpy", app),
        patch.object(panels.updater, "get_state", return_value=ready),
        patch.object(panels.updater, "can_install", return_value=True),
        patch.object(panels.updater, "install_and_restart") as restart,
    ):
        app.data.is_dirty = True
        for path, save in (("", True), ("Working copy.blend", False)):
            app.data.filepath = path
            p.update_save_file = save
            panel = _PanelProbe()
            _assert_true(not bpy.ops.efit.install_restart.poll() and panel.controls.get("efit.install_restart") is False,
                         f"dirty file with path={bool(path)}, save={save}: block restart in the panel and operator")
            _assert_true("save" in " ".join(panel.labels(icon="ERROR")).lower(), "blocked restart explains how to save")

        app.ops.wm.save_mainfile.side_effect = [{"CANCELLED"}, RuntimeError("Write failed"), {"FINISHED"}]
        p.update_save_file = p.update_reopen_file = True
        for reason in ("canceled", "failed", "still dirty"):
            _assert_equal(bpy.ops.efit.install_restart(), {"CANCELLED"}, f"A {reason} save cancels Restart and Install")
            _assert_true(not restart.called, f"A {reason} save leaves Blender open")

        def save_changes():
            app.data.is_dirty = False
            return {"FINISHED"}

        app.ops.wm.save_mainfile.side_effect = save_changes
        restart.return_value = False
        _assert_equal(bpy.ops.efit.install_restart(), {"CANCELLED"}, "A refused launch does not report a restart")
        restart.return_value = True
        _assert_equal(bpy.ops.efit.install_restart(), {"FINISHED"}, "Restart can retry after saving succeeds")
        _assert_equal(restart.call_args.kwargs["reopen_filepath"], app.data.filepath, "Restart reopens the saved file")
        app.data.filepath = ""
        _assert_equal(bpy.ops.efit.install_restart(), {"FINISHED"}, "a clean untitled session can restart")
        _assert_equal(restart.call_args.kwargs["reopen_filepath"], "", "do not reopen another file from an untitled session")


_check_failed_save()

print("@@ECF_COMPLETE@@ suite_ux_tabs.py")

sys.exit(0 if _failed == 0 else 1)
