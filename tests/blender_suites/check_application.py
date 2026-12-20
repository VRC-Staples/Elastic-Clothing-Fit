"""Bound the effects of destructive actions and settings edits on a generated scene."""

from itertools import product
import json

import bpy

from _programmatic_geometry import make_icosphere
from elastic_fit import fit_session


LISTS = ("offset", "exclusive", "proximity", "detail")
NAMES = ("Cuff", "Collar", "Hem")


def check_rows(settings, clothing):
    # List indices name settings rows, never vertex groups on the mesh.
    cases = 0
    for name in NAMES:
        clothing.vertex_groups.new(name=name).add([0], 0.5, "REPLACE")
    for kind in LISTS:
        rows = getattr(settings, kind + "_groups")
        add = getattr(bpy.ops.efit, kind + "_group_add")
        remove = getattr(bpy.ops.efit, kind + "_group_remove")
        for index in (-1, 0, 1, 2, 3):
            rows.clear()
            for name in NAMES:
                assert add() == {"FINISHED"}
                rows[-1].group_name = name
            assert remove(index=index) == {"FINISHED"}
            expected = [name for i, name in enumerate(NAMES) if i != index]
            assert [row.group_name for row in rows] == expected, (kind, index)
            assert [(g.name, g.weight(0)) for g in clothing.vertex_groups] == [(n, 0.5) for n in NAMES]
            cases += 1
    return cases


def check_reset(settings, body, clothing):
    original = [tuple(v.co) for v in clothing.data.vertices]
    cases = 0
    for exclusive, tab in product((True, False), ("FULL", "TOOLS", "UPDATE")):
        settings.fit_amount = 0.25
        settings.use_exclusive_mode = exclusive
        settings.ui_tab = tab
        settings.use_proximity_falloff = True
        settings.follow_neighbors = 2
        settings.ring_group = NAMES[0]
        settings.correction_group = NAMES[1]
        settings.auto_correct_clipping = True
        assert bpy.ops.efit.reset_defaults() == {"FINISHED"}
        assert settings.fit_mode == settings.ui_tab == "FULL" and not settings.use_exclusive_mode
        assert not settings.use_proximity_falloff
        assert not settings.auto_correct_clipping
        for key in ("fit_amount", "follow_neighbors", "ring_group", "correction_group"):
            assert getattr(settings, key) == settings.bl_rna.properties[key].default
        assert settings.body_obj == body and settings.clothing_obj == clothing
        assert [tuple(v.co) for v in clothing.data.vertices] == original
        for kind in LISTS:
            assert tuple(row.group_name for row in getattr(settings, kind + "_groups")) == NAMES
        cases += 1
    return cases


def check_blockers(settings, body):
    cases = 0
    body.shape_key_add(name="Basis")
    body.shape_key_add(name="Unrelated")
    for keys, extra, smooth in product((False, True), repeat=3):
        clothing = make_icosphere("Sleeve", subdivisions=1)
        settings.clothing_obj = clothing
        rig = clothing.modifiers.new("Skeleton", "ARMATURE")
        keep = [rig.as_pointer()]
        if smooth:
            keep.append(clothing.modifiers.new("EFit_Smooth", "CORRECTIVE_SMOOTH").as_pointer())
        if extra:
            clothing.modifiers.new("EFit_Unrelated", "BEVEL")
        if keys:
            clothing.shape_key_add(name="Basis")
            clothing.shape_key_add(name="Sleeve shape")
        bpy.context.view_layer.objects.active = body
        assert bpy.ops.efit.clear_blockers() == {"FINISHED"}
        assert bpy.context.active_object == body, "Clearing clothing blockers changed the active object"
        assert clothing.data.shape_keys is None and [m.as_pointer() for m in clothing.modifiers] == keep, (keys, extra, smooth)
        assert [k.name for k in body.data.shape_keys.key_blocks] == ["Basis", "Unrelated"]
        cases += 1
    clothing = make_icosphere("Shared sleeve", subdivisions=1)
    settings.clothing_obj = clothing
    clothing.shape_key_add(name="Basis")
    clothing.shape_key_add(name="Sleeve shape")
    clothing.modifiers.new("Bevel", "BEVEL")
    linked = clothing.copy()
    bpy.context.collection.objects.link(linked)
    assert bpy.ops.efit.clear_blockers() == {"CANCELLED"}
    assert [k.name for k in linked.data.shape_keys.key_blocks] == ["Basis", "Sleeve shape"]
    assert clothing.modifiers.get("Bevel") is not None
    return cases + 1


def check_history(settings, body, clothing):
    # Push explicit checkpoints because background operators do not create GUI undo steps.
    settings.clothing_obj = clothing
    settings.body_obj = body
    settings.detail_groups.clear()
    settings.proxy_triangles = 10000
    settings.smooth_iterations = 0
    settings.post_laplacian = False
    bpy.context.view_layer.objects.active = clothing
    assert bpy.ops.ed.undo_push(message="Before fitting") == {"FINISHED"}
    assert bpy.ops.efit.fit() == {"FINISHED"}
    assert fit_session.has_live_preview() and not bpy.ops.efit.check_update.poll()
    assert bpy.ops.ed.undo_push(message="After fitting") == {"FINISHED"}
    history = ["live" if fit_session.has_live_preview() else "retired"]
    for operation in (bpy.ops.ed.undo, bpy.ops.ed.redo):
        assert operation() == {"FINISHED"}
        assert not fit_session.has_live_preview() and not bpy.ops.efit.preview_apply.poll() and not bpy.ops.efit.preview_cancel.poll()
        assert bpy.ops.efit.reset_defaults.poll() and bpy.ops.efit.check_update.poll()
        assert not bpy.ops.efit.download_update.poll() and not bpy.ops.efit.install_restart.poll()
        history.append("live" if fit_session.has_live_preview() else "retired")
    print("@@ECF_TRACE@@ " + json.dumps({"states": history}))
    return 2


def main():
    settings = bpy.context.scene.efit_props
    surface = {
        "operators": sorted(name for name in dir(bpy.ops.efit) if not name.startswith("_")),
        "settings": sorted(set(settings.bl_rna.properties.keys()) - set(bpy.types.PropertyGroup.bl_rna.properties.keys())),
    }
    print("@@ECF_SURFACE@@ " + json.dumps(surface))
    settings.body_obj = body = make_icosphere("Body", subdivisions=1)
    settings.clothing_obj = clothing = make_icosphere("Clothing", radius=1.25, subdivisions=1)
    results = {
        "group_edits": check_rows(settings, clothing),
        "reset": check_reset(settings, body, clothing),
        "blockers": check_blockers(settings, body),
        "history": check_history(settings, body, clothing),
    }
    print("@@ECF_CONTRACTS@@ " + json.dumps(results))


if __name__ == "__main__":
    main()
