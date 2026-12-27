"""Exhaust finite Prepared fit inputs and Blender fit-operation traces."""

from contextlib import contextmanager
from itertools import permutations, product
import json
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
import numpy as np

from _programmatic_geometry import make_icosphere
from elastic_fit import fit_session, saved_fit
from elastic_fit.deformation import PreparedFit


OPERATIONS = ("fit", "preview_apply", "preview_cancel", "remove", "tick")
TRACE_LENGTH = 4
ALLOWED = {
    "original": {"fit"},
    "preview": {"preview_apply", "preview_cancel", "tick"},
    "applied": {"fit", "remove"},
}


def check_deformation() -> int:
    cases = 0
    for order in permutations(range(4)):
        fitted = (order[0], order[1])
        preserved, frozen = order[2:]
        originals = np.zeros((4, 3))
        originals[list(order), 0] = [0, 4, 1, 8]
        before = originals.copy()
        prepared = PreparedFit(
            originals,
            np.array([[0.0, 0.0, 2.0], [0.0, 0.0, 4.0]]),
            fitted,
            np.array([[*fitted], [fitted[1], frozen]]),
            np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]]),
            preserved_indices=[preserved],
            original_offset=0.25,
            offset_group_weights={"Offset": {row: 1.0 for row in (fitted[0], preserved, frozen)}},
        )
        check = product((0.0, 0.5, 1.0), (False, True), (0, 1), (100, 200), (1, 2), (False, True))
        for amount, proximity, smooth, influence, neighbors, initial in check:
            case = (order, amount, proximity, smooth, influence, neighbors, initial)
            settings = SimpleNamespace(
                offset=0.25,
                fit_amount=amount,
                fit_mode="FULL",
                offset_groups=[SimpleNamespace(group_name="Offset", influence=influence)],
                disp_smooth_passes=smooth,
                disp_smooth_min=0.5,
                disp_smooth_max=0.5,
                disp_smooth_threshold=1.0,
                follow_strength=1.0,
                follow_neighbors=neighbors,
            )
            weights = np.array([1.0, 0.25]) if proximity else None
            got = prepared.evaluate(settings, proximity_weights=weights, initial_fit=initial)
            # One half-blend across the only fitted edge produces the mean of 2 and 4.
            left, right = (3.0, 3.0) if smooth else (2.0, 4.0)
            left *= amount
            right *= amount * (0.25 if proximity else 1.0)
            # The preserved vertex is 1 unit from the left and 3 from the right.
            follow = left if neighbors == 1 else (3 * left + right) / 4
            expected = before.copy()
            expected[list(order), 2] = [left + (0.25 if influence == 200 else 0.0), right, follow, 0]
            assert np.array_equal(got, expected), f"Prepared fit result {case}: got {got.tolist()}, expected {expected.tolist()}"
            assert np.array_equal(originals, before) and not np.shares_memory(got, originals), f"Prepared fit overwrote inputs {case}"
            cases += 1
    return cases


def read_mesh(clothing):
    mesh = clothing.data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    uvs = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    mesh.uv_layers["Contract UV"].data.foreach_get("uv", uvs)
    assert len(coords) and len(uvs), "The fixture must contain vertices and UVs"
    return coords.tobytes(), uvs.tobytes()


def add_loose_points(edit):
    for y in (0, 1, 2):
        edit.verts.new((0, y, 2))


@contextmanager
def garment(body, *, loose_points=False):
    clothing = make_icosphere("ECF_ContractGarment", radius=1.25, subdivisions=1)
    mesh = clothing.data
    try:
        if loose_points:
            edit_mesh(mesh, add_loose_points)
        layer = mesh.uv_layers.new(name="Contract UV")
        layer.data.foreach_set("uv", np.linspace(0, 1, len(mesh.loops) * 2, dtype=np.float32))
        settings = bpy.context.scene.efit_props
        settings.body_obj = body
        settings.clothing_obj = clothing
        settings.offset = 0.02
        settings.proxy_triangles = 10000
        settings.smooth_iterations = 0
        settings.post_laplacian = False
        settings.preserve_uvs = True
        settings.use_proximity_falloff = False
        settings.fit_amount = 0.5
        yield clothing, settings
    finally:
        fit_session.retire()
        bpy.data.objects.remove(clothing, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def check_trace(body, trace):
    with garment(body) as (clothing, settings):
        state = "original"
        original_uvs = read_mesh(clothing)[1]
        saved = None
        operators = {name: getattr(bpy.ops.efit, name) for name in OPERATIONS if name != "tick"}
        for step, name in enumerate((*trace, "end")):
            prefix = trace[:step]
            assert all(op.poll() == (key in ALLOWED[state]) for key, op in operators.items()), f"Fit polls after {prefix}: expected {state}"
            if name not in ALLOWED[state]:
                # Blender does not execute an operator when its poll fails.
                continue
            before = read_mesh(clothing)
            if name == "tick":
                settings.fit_amount = 0.75 if settings.fit_amount == 0.5 else 0.5
                after = read_mesh(clothing)
                assert before[0] != after[0], f"Preview tick had no effect after {prefix}"
            else:
                result = operators[name]()
                assert result == {"FINISHED"}, f"{name} after {prefix}: {result}"
                after = read_mesh(clothing)
                if name == "fit":
                    assert after[0] != before[0], f"Fit had no effect after {prefix}"
                    starting_shape = before
                    state = "preview"
                elif name == "preview_apply":
                    assert after == before, f"Apply altered the unsmoothed Preview after {prefix}"
                    saved = starting_shape
                    state = "applied"
                elif name == "preview_cancel":
                    assert after == starting_shape, f"Cancel did not restore exact pre-Fit coordinates and UVs after {prefix}"
                    state = "original" if saved is None else "applied"
                else:
                    assert after == saved, f"Remove Fit did not restore the last applied fit's originals after {prefix}"
                    saved = None
                    state = "original"
            assert after[1] == original_uvs, f"{name} changed UVs after {prefix}"


def check_refit_remove(body):
    # A cancelled re-fit keeps the previous recovery point. Only Apply replaces it.
    # UV buffers are a Blender-only observation, not modeled coordinate tokens.
    states = []

    def observe():
        if bpy.ops.efit.preview_apply.poll():
            states.append("preview")
        elif bpy.ops.efit.remove.poll():
            states.append("applied" if bpy.ops.efit.fit.poll() else "interrupted")
        else:
            states.append("original")

    def execute(operation):
        assert operation() == {"FINISHED"}
        observe()

    with garment(body) as (clothing, _):
        original = read_mesh(clothing)
        execute(bpy.ops.efit.fit)
        execute(bpy.ops.efit.preview_apply)
        applied = read_mesh(clothing)
        assert applied[0] != original[0] and applied[1] == original[1]

        # A distinct UV map at the second Fit exposes reuse of the first snapshot.
        mesh = clothing.data
        mesh.uv_layers["Contract UV"].data.foreach_set("uv", np.linspace(1, 0, len(mesh.loops) * 2, dtype=np.float32))
        before_refit = read_mesh(clothing)
        assert before_refit[0] == applied[0] and before_refit[1] != original[1]
        execute(bpy.ops.efit.fit)
        preview = read_mesh(clothing)
        assert preview[0] not in (original[0], applied[0]) and preview[1] == before_refit[1]

        execute(bpy.ops.efit.preview_cancel)
        assert read_mesh(clothing) == before_refit and bpy.ops.efit.remove.poll()
        execute(bpy.ops.efit.fit)
        assert read_mesh(clothing) == preview

        # Losing the live session alone cannot modify either recovery point.
        # The pipeline suite also exercises Blender's real file boundary.
        fit_session.retire()
        observe()
        assert read_mesh(clothing) == preview and not bpy.ops.efit.fit.poll()
        execute(bpy.ops.efit.remove)
        assert read_mesh(clothing) == before_refit and bpy.ops.efit.remove.poll()
        execute(bpy.ops.efit.fit)
        assert read_mesh(clothing) == preview

        # Make Preserve UVs observable: Apply must recover the re-fit's UVs,
        # not keep this edit or restore the first Fit's map.
        mesh.uv_layers["Contract UV"].data.foreach_set("uv", np.zeros(len(mesh.loops) * 2, dtype=np.float32))
        assert read_mesh(clothing)[1] not in (original[1], before_refit[1])
        execute(bpy.ops.efit.preview_apply)
        assert read_mesh(clothing) == preview, "Re-fit Apply must keep Preview coordinates and recover the re-fit's UVs"
        execute(bpy.ops.efit.remove)
        print("@@ECF_TRACE@@ " + json.dumps({"states": states}))
        assert read_mesh(clothing) == before_refit, "Remove Fit must return to the exact shape and UVs immediately before re-fitting"
        assert not bpy.ops.efit.remove.poll() and not bpy.ops.efit.preview_cancel.poll() and bpy.ops.efit.fit.poll()


def check_recovery(body):
    with garment(body) as (clothing, settings):
        assert bpy.ops.efit.fit() == {"FINISHED"}
        _, session = fit_session.current(bpy.context)
        session.reject_control(None, "fit_amount")
        session.reject_control(None, "offset")
        settings.fit_amount = 0.75
        session.accept_controls(None, ("fit_amount",))
        last_good = read_mesh(clothing)
        assert bpy.ops.efit.preview_apply() == {"CANCELLED"}
        assert read_mesh(clothing) == last_good and fit_session.has_live_preview()
        settings.offset = 0.01
        session.accept_controls(None, ("offset",))
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        assert read_mesh(clothing) != last_good


def check_preview_owner(body):
    with garment(body) as (clothing, settings):
        mesh = clothing.data
        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        other = bpy.data.scenes.new("Other settings")
        try:
            # A property in another scene must not even refresh this Preview.
            mesh.vertices[0].co.x += 1
            edited = read_mesh(clothing)
            other.efit_props.fit_amount = 0.25
            assert read_mesh(clothing) == edited
        finally:
            bpy.data.scenes.remove(other)

        linked = clothing.copy()
        bpy.context.collection.objects.link(linked)
        replacement = mesh.copy()
        try:
            clothing.data = replacement
            assert not bpy.ops.efit.fit.poll() and not bpy.ops.efit.clear_blockers.poll()
            assert not bpy.ops.efit.preview_apply.poll() and not bpy.ops.efit.preview_cancel.poll()
            assert not fit_session.remove(linked), "Remove Fit wrote to the detached Preview mesh"
            settings.fit_amount = 0.75
            assert read_mesh(clothing) == read_mesh(linked) == edited
        finally:
            clothing.data = mesh
            bpy.data.meshes.remove(replacement)
            bpy.data.objects.remove(linked, do_unlink=True)

        assert bpy.ops.efit.preview_apply() == {"CANCELLED"}, "An edit made while detached was not evaluated"
        settings.fit_amount = 0.25
        mesh.name = "Renamed during Preview"
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        old_name = mesh.name
        mesh.name = "Renamed after Apply"
        assert bpy.ops.efit.remove.poll()
        copy = mesh.copy()
        try:
            copy.name = old_name
            clothing.data = copy
            fitted = read_mesh(clothing)
            assert not bpy.ops.efit.remove.poll() and not fit_session.remove(clothing)
            assert read_mesh(clothing) == fitted
        finally:
            clothing.data = mesh
            bpy.data.meshes.remove(copy)
        assert bpy.ops.efit.remove() == {"FINISHED"}
        assert read_mesh(clothing) == original


def check_scene_sharing(body):
    with garment(body) as (clothing, settings):
        original = read_mesh(clothing)
        other = bpy.data.scenes.new("Wardrobe")
        try:
            other.collection.objects.link(clothing)
            try:
                result = bpy.ops.efit.fit()
            except RuntimeError as exc:
                assert clothing.name in str(exc) and "scene" in str(exc), exc
            else:
                assert result == {"CANCELLED"}
            assert not fit_session.has_live_preview() and read_mesh(clothing) == original
            other.collection.objects.unlink(clothing)
            assert bpy.ops.efit.fit() == {"FINISHED"}
            live = read_mesh(clothing)
            assert live != original
            other.collection.objects.link(clothing)
            assert bpy.ops.efit.preview_apply() == {"CANCELLED"}
            settings.fit_amount = 0.75
            settings.smooth_iterations = 3
            assert read_mesh(other.objects[clothing.name]) == live and not clothing.modifiers
            # Moving rather than linking leaves a single scene user, but not the Preview owner.
            collection = bpy.context.scene.collection
            collection.objects.unlink(clothing)
            settings.fit_amount = 0
            assert read_mesh(other.objects[clothing.name]) == live and not clothing.modifiers
            collection.objects.link(clothing)
            assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
            assert read_mesh(other.objects[clothing.name]) == original
            assert not fit_session.has_live_preview() and not bpy.ops.efit.remove.poll()
        finally:
            bpy.data.scenes.remove(other)


def check_pending_distance(body):
    with garment(body) as (clothing, settings):
        area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
        sidebar = next(r for r in area.regions if r.type == "UI")
        timers = bpy.app.timers

        def queue(*offsets):
            # Observe real Blender registrations without yielding to the event loop.
            before = read_mesh(clothing)
            with patch.object(timers, "register", wraps=timers.register) as register:
                with bpy.context.temp_override(area=area, region=sidebar):
                    for offset in offsets:
                        settings.offset = offset
                        assert read_mesh(clothing) == before, "A sidebar edit wrote coordinates before the timer ran"
            pending = {args[0] for args, _ in register.call_args_list if timers.is_registered(args[0])}
            assert len(pending) == 1, f"Expected one pending Preview callback for {offsets}, got {len(pending)}"
            return pending.pop()

        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        initial = read_mesh(clothing)
        callback = queue(0.04, 0.06)
        assert bpy.ops.efit.preview_apply() == {"CANCELLED"}
        assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        assert not timers.is_registered(callback) and read_mesh(clothing) == original

        assert bpy.ops.efit.fit() == {"FINISHED"}
        target = read_mesh(clothing)
        assert target != initial
        callback = queue(0.03)
        settings.offset = 0.06
        assert not timers.is_registered(callback)
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        assert read_mesh(clothing) == target

        assert bpy.ops.efit.remove() == {"FINISHED"}
        passes = settings.disp_smooth_passes
        settings.disp_smooth_passes = 0
        try:
            assert bpy.ops.efit.fit() == {"FINISHED"}
            before = read_mesh(clothing)
            callback = queue(0.04, 0.08)
            assert bpy.ops.efit.preview_apply() == {"CANCELLED"}
            assert read_mesh(clothing) == before and timers.is_registered(callback)
            timers.unregister(callback)
            assert callback() is None, "The completed Preview burst scheduled another tick"

            # Corresponding icosahedron corners lie on the same ray. At half
            # Fit Amount the radius is halfway from 1.25 to the final 1 + gap.
            preview = read_mesh(clothing)
            radii = np.linalg.norm(np.frombuffer(preview[0], dtype=np.float32).reshape(-1, 3), axis=1)
            expected = (1.25 + 1.0 + 0.08) / 2
            assert np.allclose(radii, expected, rtol=0, atol=2e-5), f"Queued Preview missed the last gap: radii {radii}, expected {expected}"
            assert preview[1] == original[1]
            assert bpy.ops.efit.preview_apply() == {"FINISHED"}, "The completed Preview burst still blocked Apply"
            assert read_mesh(clothing) == preview
        finally:
            settings.disp_smooth_passes = passes


def check_preview_blockers(body):
    with garment(body) as (clothing, settings):
        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        linked = clothing.copy()
        bpy.context.collection.objects.link(linked)
        try:
            settings.smooth_iterations = 3
            assert not clothing.modifiers
        finally:
            bpy.data.objects.remove(linked, do_unlink=True)
        settings.fit_amount = 0.75
        assert any(m.type == "CORRECTIVE_SMOOTH" and m.iterations == 3 for m in clothing.modifiers)
        clothing.shape_key_add(name="Basis")
        before = read_mesh(clothing)
        assert bpy.ops.efit.preview_cancel() == {"CANCELLED"}
        assert read_mesh(clothing) == before and clothing.data.shape_keys and clothing.modifiers
        clothing.shape_key_clear()
        clothing.data.name = "Renamed before Cancel"
        assert bpy.ops.efit.preview_cancel() == {"FINISHED"}
        assert read_mesh(clothing) == original and not any(a.name.startswith(".efit_rows_") for a in clothing.data.attributes)


def check_smoothing_order(body):
    with garment(body) as (clothing, settings):
        clothing.data.vertices[0].co *= 1.35
        settings.post_laplacian = True
        assert bpy.ops.efit.fit() == {"FINISHED"}
        # Adding corrective smoothing second reverses the original setup order.
        settings.smooth_iterations = 3
        corrective = next(m for m in clothing.modifiers if m.type == "CORRECTIVE_SMOOTH")
        corrective.use_only_smooth = True

        def preview():
            evaluated = clothing.evaluated_get(bpy.context.evaluated_depsgraph_get())
            return [v.co[:] for v in evaluated.data.vertices]

        expected = preview()
        for key, value in (("smooth_factor", 0.2), ("smooth_iterations", 1), ("laplacian_iterations", 3), ("laplacian_factor", 0.1)):
            previous = getattr(settings, key)
            setattr(settings, key, value)
            assert not np.allclose(preview(), expected, atol=1e-6), f"{key} had no effect on the evaluated shape"
            setattr(settings, key, previous)
            assert preview() == expected, f"{key} accumulated deformation"
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        assert [v.co[:] for v in clothing.data.vertices] == expected, "Apply baked a different smoothing order from Preview"


def check_empty_group(body):
    with garment(body) as (clothing, settings):
        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        applied = read_mesh(clothing)
        empty = clothing.vertex_groups.new(name="Empty")
        settings.exclusive_groups.add().group_name = empty.name
        settings.use_exclusive_mode = True
        try:
            try:
                result = bpy.ops.efit.fit()
            except RuntimeError as exc:
                assert "Groups to Fit" in str(exc), exc
            else:
                assert result == {"CANCELLED"}
            assert read_mesh(clothing) == applied
            assert bpy.ops.efit.remove() == {"FINISHED"} and read_mesh(clothing) == original
        finally:
            settings.use_exclusive_mode = False
            settings.exclusive_groups.clear()


def check_invalid_saved_fit(body):
    with garment(body) as (clothing, _):
        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        applied = read_mesh(clothing)

        def refuse(reason):
            try:
                fit_session.remove(clothing)
            except ValueError as exc:
                assert reason in str(exc), exc
            else:
                raise AssertionError(f"Remove Fit ignored a problem with {reason}")
            assert read_mesh(clothing) == applied and bpy.ops.efit.remove.poll()

        clothing.shape_key_add(name="Basis")
        refuse("shape keys")
        clothing.shape_key_clear()
        coords = clothing["_efit_originals"]
        # A single bad component at either end of the buffer must block
        # the entire write. Check inclusive bounds without deforming the mesh.
        limit = float.fromhex("0x1.fffffep127")
        for i, sign in ((0, 1), (len(coords) - 1, -1)):
            original_value = coords[i]
            coords[i] = sign * limit
            assert saved_fit.restore_coordinates(clothing)[i] == sign * limit
            for bad in (float("nan"), float("inf"), 1e40, float(np.nextafter(limit, np.inf))):
                coords[i] = sign * bad
                if np.isfinite(bad):
                    assert coords[i] == sign * bad, "fixture did not retain the finite float64 overflow"
                refuse("valid coordinates")
            coords[i] = original_value
        assert bpy.ops.efit.remove() == {"FINISHED"} and read_mesh(clothing) == original


def check_detached_preview_range(body):
    with garment(body) as (clothing, settings):
        mesh = clothing.data

        def rows():
            return {
                attr.name: (attr.domain, tuple(row.value for row in attr.data))
                for attr in mesh.attributes if attr.name.startswith(".efit_rows_")
            }

        def applied_record():
            return (
                clothing["_efit_saved_fit_key"], mesh["_efit_saved_fit_key"], clothing["_efit_saved_fit_mesh"],
                clothing["_efit_saved_fit_topology"], clothing["_efit_originals"].to_list(),
            )

        def stack():
            return [
                (m.name, m.type, m.as_pointer(), m.iterations, m.show_viewport, m.show_render,
                 m.factor if m.type == "CORRECTIVE_SMOOTH" else m.lambda_factor)
                for m in clothing.modifiers
            ]

        original, original_uvs = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        applied, _ = read_mesh(clothing)
        assert applied != original
        previous = applied_record()
        previous_rows = rows()
        assert len(previous_rows) == 1

        settings.fit_amount = 0.8
        settings.smooth_iterations = 3
        settings.post_laplacian = True
        assert bpy.ops.efit.fit() == {"FINISHED"}
        corrective, laplacian = clothing.modifiers
        assert (corrective.type, laplacian.type) == ("CORRECTIVE_SMOOTH", "LAPLACIANSMOOTH")
        foreign = clothing.modifiers.new("Foreign smoothing", "CORRECTIVE_SMOOTH")
        foreign.show_viewport = foreign.show_render = False
        clothing.modifiers.move(2, 1)
        clothing.modifiers.active = laplacian
        expected_stack = stack()

        # A live UV edit must survive both refusal and successful detached recovery.
        mesh.uv_layers["Contract UV"].data.foreach_set("uv", np.zeros(len(mesh.loops) * 2, dtype=np.float32))
        preview, edited_uvs = read_mesh(clothing)
        assert preview not in (applied, original) and edited_uvs != original_uvs

        fit_session.retire()
        assert not fit_session.has_live_preview() and not bpy.ops.efit.fit.poll()
        assert fit_session.needs_recovery(clothing) and bpy.ops.efit.remove.poll()
        record = saved_fit.preview_record(clothing)
        key = record["_efit_saved_fit_key"]
        assert key != previous[0]
        assert set(effect["name"] for _, effect in record["smoothing"].items()) == {corrective.name, laplacian.name}
        both_rows = rows()
        assert both_rows.keys() - previous_rows.keys() == {f".efit_rows_{key}_point", f".efit_rows_{key}_corner"}
        coords = record["_efit_originals"]

        # One float64 ULP beyond float32 max can round back into range on cast.
        # Remove Fit must reject the stored value itself before a mesh write.
        outside = float(np.nextafter(float.fromhex("0x1.fffffep127"), np.inf))
        with patch.object(fit_session, "_write_originals", wraps=fit_session._write_originals) as write:
            for index, bad in ((0, outside), (len(coords) - 1, -outside)):
                valid = coords[index]
                coords[index] = bad
                assert np.isfinite(bad) and saved_fit.preview_record(clothing)["_efit_originals"][index] == bad
                pending = record.to_dict()
                try:
                    fit_session.remove(clothing)
                except ValueError as exc:
                    assert "valid coordinates" in str(exc), exc
                else:
                    raise AssertionError(f"Detached Preview accepted out-of-range coordinate {bad}")
                write.assert_not_called()
                assert clothing.data == mesh and read_mesh(clothing) == (preview, edited_uvs)
                assert applied_record() == previous and rows() == both_rows
                assert mesh["_efit_pending_preview"] == key and saved_fit.preview_record(clothing).to_dict() == pending
                assert stack() == expected_stack and clothing.modifiers.active == laplacian
                assert fit_session.needs_recovery(clothing) and bpy.ops.efit.remove.poll()
                coords[index] = valid

        assert bpy.ops.efit.remove() == {"FINISHED"}
        assert read_mesh(clothing) == (applied, edited_uvs)
        assert saved_fit.preview_record(clothing) is None and "_efit_pending_preview" not in mesh and "_efit_pending_preview" not in clothing
        assert rows() == previous_rows and applied_record() == previous
        assert stack() == expected_stack[1:2] and clothing.modifiers[0] == foreign
        assert bpy.ops.efit.remove() == {"FINISHED"}
        assert read_mesh(clothing) == (original, edited_uvs)
        assert not rows() and not bpy.ops.efit.remove.poll() and stack() == expected_stack[1:2]


def check_lifecycle() -> int:
    body = make_icosphere("ECF_ContractBody", subdivisions=1)
    try:
        cases = 0
        check_refit_remove(body)
        check_recovery(body)
        check_preview_owner(body)
        check_scene_sharing(body)
        check_pending_distance(body)
        check_preview_blockers(body)
        check_smoothing_order(body)
        check_empty_group(body)
        check_invalid_saved_fit(body)
        check_detached_preview_range(body)
        for trace in product(OPERATIONS, repeat=TRACE_LENGTH):
            check_trace(body, trace)
            cases += 1
        return cases
    finally:
        mesh = body.data
        bpy.data.objects.remove(body, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def edit_mesh(mesh, operation):
    edit = bmesh.new()
    try:
        edit.from_mesh(mesh)
        operation(edit)
        edit.to_mesh(mesh)
        mesh.update()
    finally:
        edit.free()


def permute_loose_rows(clothing, order):
    def sort(edit):
        size = len(edit.verts) - 3
        rank = {old: new for new, old in enumerate(order, size)}
        edit.verts.index_update()
        edit.verts.sort(key=lambda vertex: vertex.index if vertex.index < size else rank[vertex.index - size])
        edit.verts.index_update()

    before, _ = read_mesh(clothing)
    edit_mesh(clothing.data, sort)
    after, _ = read_mesh(clothing)
    rows = np.frombuffer(before, dtype=np.float32).reshape(-1, 3)
    expected = np.concatenate((rows[:-3], rows[-3:][list(order)]))
    assert np.array_equal(np.frombuffer(after, dtype=np.float32).reshape(-1, 3), expected), f"Fixture did not apply row permutation {order}"


def check_row_case(body, name, order):
    with garment(body, loose_points=True) as (clothing, _):
        original = read_mesh(clothing)
        assert bpy.ops.efit.fit() == {"FINISHED"}
        if name == "remove":
            assert bpy.ops.efit.preview_apply() == {"FINISHED"}
        permute_loose_rows(clothing, order)
        before = read_mesh(clothing)
        operation = getattr(bpy.ops.efit, name)
        assert operation.poll(), f"Fixture could not offer {name} with rows {order}"
        if order == (0, 1, 2):
            assert operation() == {"FINISHED"}
            want = before if name == "preview_apply" else original
            assert read_mesh(clothing) == want, f"{name} changed the wrong mesh rows"
            return
        try:
            result = operation()
        except RuntimeError as exc:
            if name != "remove" or "vertex order no longer matches" not in str(exc):
                raise
            result = {"CANCELLED"}
        assert result == {"CANCELLED"}, f"{name} accepted changed vertex order {order}"
        assert read_mesh(clothing) == before, f"{name} changed coordinates or UVs after refusing rows {order}"
        assert operation.poll(), f"{name} retired fit state after refusing rows {order}"


def check_saved_rows() -> int:
    body = make_icosphere("ECF_ContractBody", subdivisions=1)
    try:
        cases = 0
        for name, order in product(("preview_apply", "preview_cancel", "remove"), permutations(range(3))):
            check_row_case(body, name, order)
            cases += 1
        return cases
    finally:
        mesh = body.data
        bpy.data.objects.remove(body, do_unlink=True)
        bpy.data.meshes.remove(mesh)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without Python optimization.")
    results = {"prepared_fit": check_deformation(), "fit_lifecycle": check_lifecycle(), "saved_rows": check_saved_rows()}
    print("@@ECF_CONTRACTS@@ " + json.dumps(results, sort_keys=True))
