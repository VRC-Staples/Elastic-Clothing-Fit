"""Single-backend Blender worker, launched by isolated_preview.py through the offline entry."""

from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter_ns

import bpy
import numpy as np

from elastic_fit import deps, fit_session, panels, preview
from tools.follow_bench import backends, measure


class _TimedTree:
    def __init__(self, factory, samples, points):
        self.samples = samples
        start = perf_counter_ns()
        self.tree = factory(points)
        samples.append(("build", (perf_counter_ns() - start) * 1e-9))

    def query(self, points, k):
        start = perf_counter_ns()
        result = self.tree.query(points, k=k)
        self.samples.append(("query", (perf_counter_ns() - start) * 1e-9))
        return result


def _tick(props, amount, cloth):
    previous = preview._last_tick_timings
    props.fit_amount = amount
    timings = preview._last_tick_timings
    error = fit_session.current(bpy.context)[1].error
    if not timings or timings is previous or error:
        raise RuntimeError(error or "Expected a profiled Preview update")
    coords = np.empty(3 * len(cloth.data.vertices), dtype=np.float32)
    cloth.data.vertices.foreach_get("co", coords)
    return timings, coords


def measure_preview(factory, fit, cloth, props, k, *, verify=False):
    """Time six cold/cached pairs after warmup. Validate mesh writes outside the timed stages."""
    props.follow_neighbors = k
    samples = []
    calls = []
    wrapper = partial(_TimedTree, factory, calls) if factory is not None else None
    if wrapper is not None:
        deps.set_follow_backend(wrapper)
    reference = None
    try:
        for _ in range(1 if verify else 7):
            fit.clear_follow_cache()
            calls.clear()
            cold, initial = _tick(props, 0.7, cloth)
            table = fit._preserve_follow.table
            assert table is not None and fit._preserve_follow.factory is wrapper
            assert table.rows.shape == (len(fit.preserved_indices), k)
            cached, updated = _tick(props, 0.9, cloth)
            assert fit._preserve_follow.table is table
            if factory is not None:
                assert [stage for stage, _ in calls] == ["build", "query"]
            if reference is None:
                assert np.isfinite(initial).all() and np.isfinite(updated).all() and not np.array_equal(initial, updated)
                reference = initial, updated
                continue
            np.testing.assert_array_equal(initial, reference[0])
            np.testing.assert_array_equal(updated, reference[1])
            row = dict(calls)
            if factory is not None:
                row["lookup"] = row["build"] + row["query"]
                row["other_follow"] = cold["preserve"] - row["lookup"]
            row["outside_follow"] = cold["total"] - cold["preserve"]
            for prefix, timing in (("cold", cold), ("cached", cached)):
                row.update({f"{prefix}_{stage}": value for stage, value in timing.items()})
            samples.append(row)
    finally:
        if factory is not None:
            deps.set_follow_backend(factory)
        fit.clear_follow_cache()
    assert reference is not None
    return samples, [sha256(coords.data).hexdigest() for coords in reference]


def _mesh(bpy, path, name):
    with np.load(path, allow_pickle=False) as arrays:
        xyz, faces = arrays["xyz"], arrays["faces"]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(xyz.tolist(), [], faces.tolist())
    mesh.update()
    assert len(mesh.vertices) == len(xyz) and len(mesh.polygons) == len(faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj, xyz


def _garment(bpy, factory, path, index, counts, *, verify=False):
    ctx = bpy.context
    props = ctx.scene.efit_props
    cloth, xyz = _mesh(bpy, path, f"Garment-{index}")
    # Preserve the bottom 30%, including all vertices tied at the hem boundary.
    z = xyz[:, 2]
    cut = int(len(z) * 0.3)
    hem = np.flatnonzero(z <= np.partition(z, cut)[cut])
    group = cloth.vertex_groups.new(name="Hem")
    group.add(hem.tolist(), 1.0, "REPLACE")
    props.clothing_obj = cloth
    props.preserve_group = group.name
    props.follow_strength = props.fit_amount = 1.0
    props.follow_neighbors = 8
    ctx.view_layer.objects.active = cloth
    cloth.select_set(True)
    ctx.view_layer.update()
    if bpy.ops.efit.fit() != {"FINISHED"}:
        raise RuntimeError("Fit failed")
    try:
        session = fit_session.current(ctx)
        assert session is not None
        fit = session[1].prepared
        follow = fit._preserve_follow
        assert follow is not None and follow.factory is factory and set(fit.preserved_indices) == set(hem)
        coords = np.empty(xyz.shape, dtype=np.float32)
        cloth.data.vertices.foreach_get("co", coords.ravel())
        assert np.isfinite(coords).all() and np.any(coords[hem] != xyz[hem])
        digests = {"fit": [sha256(coords.data).hexdigest()]}
        cases = {}
        for k in counts:
            cases[str(k)], digests[str(k)] = measure_preview(factory, fit, cloth, props, k, verify=verify)
    finally:
        if bpy.ops.efit.preview_cancel() != {"FINISHED"}:
            raise RuntimeError("Preview cancellation failed")
    cloth.data.vertices.foreach_get("co", coords.ravel())
    np.testing.assert_array_equal(coords, xyz)
    return cases, digests


def main():
    if not bpy.app.background or getattr(bpy.app, "online_access", False) or not __debug__:
        raise RuntimeError("Run through the offline Blender entry with assertions enabled")
    config = json.loads(Path("run.json").read_text(encoding="utf-8"))
    name = config["backend"]
    if "archive" not in config:
        if name == "pykdtree":
            sys.path.insert(0, str(Path.cwd()))
            deps.set_follow_backend(backends.factories([name], Path.cwd())[name])
        else:
            deps.set_native_backend(backends.rust_backend(Path.cwd()))
    factory = deps.follow_backend()
    panels._cached_developer_mode = True
    body, _ = _mesh(bpy, config["body"], "Body")
    bpy.context.scene.efit_props.body_obj = body
    cases, digests = {}, {}
    for index, path in enumerate(config["garments"]):
        cases[index], digests[index] = _garment(bpy, factory, path, index, config["counts"], verify=config.get("verify", False))
    assert ("pykdtree.kdtree" in sys.modules) == (name == "pykdtree")
    result = dict(blender=bpy.app.version_string, cases=cases, digests=digests, peak_rss_bytes=measure.peak_rss_bytes())
    Path("result.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
