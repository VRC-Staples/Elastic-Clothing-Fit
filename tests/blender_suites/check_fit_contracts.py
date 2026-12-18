"""Exhaust finite Prepared fit inputs and Blender fit-operation traces."""

from contextlib import contextmanager
from itertools import permutations, product
import json
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np

from _programmatic_geometry import make_icosphere
from elastic_fit import fit_session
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
    mesh.uv_layers["Contract UV"].uv.foreach_get("vector", uvs)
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
        layer.uv.foreach_set("vector", np.linspace(0, 1, len(mesh.loops) * 2, dtype=np.float32))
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
        active_settings = read_mesh(clothing)
        original_uvs = active_settings[1]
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
                    active_settings = before
                    state = "preview"
                elif name == "preview_apply":
                    assert after == before, f"Apply altered the unsmoothed Preview after {prefix}"
                    state = "applied"
                else:
                    assert after == active_settings, f"{name} did not restore exact pre-Fit coordinates and UVs after {prefix}"
                    state = "original"
            assert after[1] == original_uvs, f"{name} changed UVs after {prefix}"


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


def check_lifecycle() -> int:
    body = make_icosphere("ECF_ContractBody", subdivisions=1)
    try:
        cases = 0
        check_recovery(body)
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
