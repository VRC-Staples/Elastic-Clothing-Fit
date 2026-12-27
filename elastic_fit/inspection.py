"""One disposable evaluated Preview or pose snapshot, never a mesh selection."""

from collections import defaultdict
from dataclasses import asdict, dataclass

import bpy
from bpy.props import EnumProperty
from bpy.types import Operator, SpaceView3D
import numpy as np

from . import candidate_review, geometry, opening_check
from .clearance import ClearanceFinding, Surface, geometry_digest
from .constraints import Constraints, DiagnosticGap
from .diagnostics import Area


@dataclass
class _View:
    signature: tuple
    watched: set[int]
    layer: int
    owner: int | None
    labels: tuple[str, ...]
    areas: tuple[Area, ...]
    component_count: int
    positions: np.ndarray | None = None
    offsets: np.ndarray | None = None
    focus: int | None = None
    outline: tuple = ()
    handler: object = None


_view = None


def _signature(scene):
    p = scene.efit_props
    return (scene.session_uid, scene.frame_current_final, scene.unit_settings.scale_length,
            tuple((obj.session_uid, getattr(obj.data, "session_uid", None)) if obj else None for obj in (p.body_obj, p.clothing_obj)),
            p.fit_solver, p.clearance_group, p.minimum_clearance, p.region_clearance, p.inspection_max_gap, p.repair_strain,
            p.seam_group, p.rigid_group, p.ring_group, p.preserve_group, p.fit_mode)


@bpy.app.handlers.persistent
def invalidate_geometry(scene, graph):
    """Drop stale drawing batches without reading vertex buffers on every draw."""
    from . import attachment_check, attachment_sampling
    if attachment_sampling.temporary(scene):
        return
    attachment_check.invalidate(scene, graph)
    candidate_review.invalidate(scene, graph)
    opening_check.invalidate(scene, graph)
    if _view is None:
        return
    if _signature(scene) != _view.signature or any(
        (update.is_updated_geometry or update.is_updated_transform) and update.id.original.session_uid in _view.watched
        for update in graph.updates
    ):
        hide()


def _self_overlaps(fabric):
    pairs = fabric.tree.overlap(fabric.tree)
    if not pairs:
        return []
    pairs = np.asarray(pairs, dtype=np.int32)
    # Ignore ordinary neighbors and split seams with duplicate vertex rows.
    # Both sides of a crossing matter, even if one triangle hits several others.
    left, right = fabric.points[fabric.faces[pairs]].transpose(1, 0, 2, 3)
    shared = (left[:, :, None] == right[:, None, :]).all(axis=3).any(axis=(1, 2))
    return np.unique(pairs[~shared])


def _inspection_surface(body, points, faces):
    target, triangles = geometry.body_geometry(body)
    if not np.isfinite(target).all():
        raise ValueError("The body has invalid coordinates. Check the mesh.")
    try:
        shell = Surface(target, triangles)
    except ValueError:
        # Open FBX shells still support unsigned distances and triangle intersections.
        # A nearest normal alone cannot tell us which side is inside.
        digest = geometry_digest(target, triangles, points, faces)
        a, b, c = target[triangles].transpose(1, 0, 2)
        usable = np.any(np.cross(b - a, c - a) != 0, axis=1)
        if not usable.any():
            raise ValueError("The body has no triangles with a nonzero area. Check the body mesh.")
        if not usable.all():
            triangles = triangles[usable]
        origin = (target.min(axis=0) + target.max(axis=0)) * 0.5
        target -= origin
        tree = geometry.FabricSurface(target, triangles).tree
        return None, origin, tree, np.flatnonzero(usable), digest
    return shell, shell.origin, shell.nearest, None, None


def _contacts(points, faces, surface, gap, max_gap, counts):
    shell, origin, tree, body_rows, digest = surface
    if not np.isfinite(points).all():
        raise ValueError("The clothing has invalid coordinates. Check the mesh.")
    local = points - origin
    vertices = local.tolist()
    fabric = geometry.FabricSurface(local, faces, vertices=vertices)
    red = np.zeros(len(faces), dtype=bool)

    # Sample each vertex once, not once per incident triangle. This is not a
    # minimum over triangle interiors. A missing sample is not a clear vertex.
    distance = np.fromiter((tree.find_nearest(v)[3] for v in vertices), dtype=np.float64, count=len(vertices))
    missing = ~np.isfinite(distance)
    counts["unmeasured_vertices"] = int(missing.sum())
    counts["inside_vertices"] = counts["max_inside_depth"] = None
    if shell is None:
        hits = defaultdict(list)
        for row, body_row in fabric.tree.overlap(tree):
            red[row] = True
            hits[row].append(int(body_rows[body_row]))
        near = (distance < gap.minimum)[faces].any(axis=1) & ~red
        findings = tuple(ClearanceFinding(int(i), tuple(map(int, faces[i])), gap.minimum, 'global',
                                          tuple(sorted(hits.get(i, ()))), (), ()) for i in np.flatnonzero(red | near))
    else:
        # A single garment row can have several contacts and gap witnesses.
        # Match Check Pose: contact or containment takes priority over amber.
        assessment = gap.assess(shell, points, faces)
        findings, digest = assessment.findings, assessment.geometry_id
        near = np.zeros(len(faces), dtype=bool)
        inside = np.zeros(len(points), dtype=bool)
        for row in findings:
            if row.contact_faces:
                red[row.triangle] = True
            if row.inside_vertices:
                inside[list(row.inside_vertices)] = True
            near[row.triangle] = not row.contact
    counts["crossing_triangles"] = int(red.sum())
    counts["crossing_vertices"] = np.unique(faces[red]).tolist()
    if shell is not None:
        red |= inside[faces].any(axis=1)
        counts["contact_triangles"] = int(red.sum())
        # Boundary points may count in the ray test. Exclude the uncertainty
        # band from the separate sampled depth measurement.
        inside &= ~missing & (distance > shell.pad)
        counts["inside_vertices"] = int(inside.sum())
        counts["max_inside_depth"] = float(distance.max(where=inside, initial=0.0))
    counts["near_triangles"] = int(near.sum())
    # A deep penetration is not loose fabric. On a triangle with mixed
    # samples, show the crossing or small gap first.
    far = None
    if max_gap:
        far = ((distance > max_gap) & ~missing)[faces].any(axis=1) & ~red & ~near
    counts["far_triangles"] = int(far.sum()) if far is not None else 0
    overlaps = _self_overlaps(fabric)
    counts["self_overlap_triangles"] = len(overlaps)
    counts["geometry_id"] = digest
    return red, near, far, overlaps, missing, findings


def _distortion(obj, points, prepared, limit, counts):
    # Use mesh edges, not the changing diagonals of tessellated quads.
    edges = np.empty((len(obj.data.edges), 2), dtype=np.int32)
    obj.data.edges.foreach_get("vertices", edges.ravel())
    a, b = edges.T
    start = geometry.world_coordinates(obj, prepared.positions)
    before = np.linalg.norm(start[a] - start[b], axis=1)
    after = np.linalg.norm(points[a] - points[b], axis=1)
    measured = before > 0
    changed = measured & (np.abs(after - before) > before * (limit / 100))
    counts["unmeasured_edges"] = len(edges) - int(measured.sum())
    counts["distorted_edges"] = int(changed.sum())
    return edges, changed


_RED = (1.0, 0.01, 0.01, 0.85)
_PINK = (1.0, 0.15, 0.48, 1.0)


def _batches(points, faces, red, near, far, overlaps, missing, changed, preserved, pinned):
    import gpu
    from gpu_extras.batch import batch_for_shader

    batches = []
    points = points.astype(np.float32)

    def add(kind, rows, color):
        if not len(rows):
            return
        shader = gpu.shader.from_builtin("POINT_UNIFORM_COLOR" if kind == "POINTS" else "UNIFORM_COLOR")
        batch = batch_for_shader(shader, kind, {"pos": points[rows].reshape(-1, 3)})
        batches.append((shader, batch, kind, color))

    if far is not None:
        add("TRIS", faces[far], (0.03, 0.25, 1.0, 0.7))
    add("TRIS", faces[near], (1.0, 0.53, 0.0, 0.65))
    add("TRIS", faces[red], _RED)
    if len(overlaps):
        add("LINES", faces[overlaps[:, None], (0, 1, 1, 2, 2, 0)], _PINK)
    add("LINES", changed, (0.85, 0.02, 1.0, 1.0))
    add("POINTS", np.asarray(preserved, dtype=np.int32), (0.12, 1.0, 0.15, 1.0))
    if pinned is not None:
        add("POINTS", np.flatnonzero(pinned), (0.0, 0.9, 1.0, 1.0))
    add("POINTS", np.flatnonzero(missing), (1.0, 1.0, 1.0, 1.0))
    return batches


def _draw(batches):
    import gpu

    context = bpy.context
    if not visible() or not context.space_data.overlay.show_overlays:
        return
    cloth = context.scene.efit_props.clothing_obj
    if not cloth.visible_get(viewport=context.space_data):
        return

    state = gpu.state
    blend, depth, mask = state.blend_get(), state.depth_test_get(), state.depth_mask_get()
    try:
        state.blend_set("ALPHA")
        state.depth_mask_set(False)
        state.depth_test_set("LESS_EQUAL")
        for shader, batch, kind, color in batches:
            shader.bind()
            if color in (_RED, _PINK):
                # Draw occluded intersections faintly behind the body or another layer.
                state.depth_test_set("GREATER")
                shader.uniform_float("color", (*color[:3], 0.22))
                batch.draw(shader)
                state.depth_test_set("LESS_EQUAL")
            if kind == "POINTS":
                shader.uniform_float("size", 6.0)
            shader.uniform_float("color", color)
            batch.draw(shader)
        if _view.outline:
            # Locate even fully buried panels without changing selection or X-Ray.
            shader, batch = _view.outline
            state.depth_test_set("NONE")
            shader.bind()
            shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
            batch.draw(shader)
    finally:
        state.depth_test_set(depth)
        state.depth_mask_set(mask)
        state.blend_set(blend)


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def hide():
    global _view
    candidate_review.dismiss()
    previous, _view = _view, None
    if previous and previous.handler is not None:
        SpaceView3D.draw_handler_remove(previous.handler, "WINDOW")
        _redraw()


def visible() -> bool:
    from . import fit_session

    context = bpy.context
    if _view is None or context.view_layer.as_pointer() != _view.layer or _signature(context.scene) != _view.signature:
        return False
    cloth = context.scene.efit_props.clothing_obj
    if not cloth or cloth.data.is_editmode or context.scene.efit_props.body_obj.data.is_editmode:
        return False
    if _view.owner is None:
        return not fit_session.has_live_preview() and context.mode in {'OBJECT', 'POSE'}
    live = fit_session.current(context)
    return bool(live and live[0] == cloth and id(live[1]) == _view.owner and not live[1].status(cloth).error)


def summary() -> tuple[str, ...]:
    return _view.labels if visible() else ()


def current_area() -> Area | None:
    if visible() and _view.focus is not None:
        return _view.areas[_view.focus]
    return None


def visible_areas():
    return _view.areas if visible() else ()


def area_counts():
    return (_view.component_count, len(_view.areas)) if visible() else (0, 0)


def _focus(action):
    if not visible() or not _view.areas:
        raise ValueError("Run Inspect Fit or Check Pose again to locate affected areas.")
    candidate_review.dismiss()
    if action == 'ALL':
        _view.focus = None
        _view.outline = ()
    else:
        forward = action == 'NEXT'
        i = _view.focus
        if i is None:
            i = -1 if forward else 0
        i = (i + (1 if forward else -1)) % len(_view.areas)
        if _view.positions is not None:
            import gpu
            from gpu_extras.batch import batch_for_shader

            start, end = _view.offsets[i:i + 2]
            points = _view.positions[start:end, [0, 1, 1, 2, 2, 0]].reshape(-1, 3)
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            _view.outline = shader, batch_for_shader(shader, "LINES", {"pos": points})
        _view.focus = i
    if not bpy.app.background:
        _redraw()


def _publish(context, preview, labels, areas, points, faces, batches):
    global _view
    settings = context.scene.efit_props
    watched = set()
    for obj in (settings.clothing_obj, settings.body_obj):
        watched.update((obj.session_uid, obj.data.session_uid))
        for modifier in geometry.active_armatures(obj):
            watched.update((modifier.object.session_uid, modifier.object.data.session_uid))
    view = _View(_signature(context.scene), watched, context.view_layer.as_pointer(), id(preview) if preview else None,
                 tuple(labels), areas, len({a.component for a in areas}))
    if not bpy.app.background:
        if areas:
            # Keep only affected coordinates. Build one outline on navigation,
            # not one GPU object per island and no mesh access on redraw.
            view.offsets = np.cumsum([0] + [len(a.triangles) for a in areas])
            rows = np.fromiter((i for a in areas for i in a.triangles), dtype=np.int32, count=int(view.offsets[-1]))
            view.positions = points[faces[rows]].astype(np.float32)
        view.handler = SpaceView3D.draw_handler_add(_draw, (batches,), "WINDOW", "POST_VIEW")
        _redraw()
    _view = view
    opening_check.refresh(context)
    opening_check.link_areas(areas)


def show_pose(context, result, points, faces):
    labels = [f"Contact or inside: {result.contact} triangles", f"Gap not certified: {result.near} more"]
    if result.missing is not None:
        labels.append(f"Without deform weights: {result.missing} source vertices")
    labels.extend(result.symptoms)
    labels.append("Current pose only. Check placement separately. Motion is not verified.")
    batches = ()
    if not bpy.app.background:
        red = np.zeros(len(faces), dtype=bool)
        near = np.zeros(len(faces), dtype=bool)
        missing = np.zeros(len(points), dtype=bool)
        for area in result.areas:
            red[list(area.contact_triangles)] = True
            near[list(area.near_triangles)] = True
            missing[list(area.missing_weights)] = True
        batches = _batches(points, faces, red, near, None, (), missing, (), (), None)
    _publish(context, None, labels, result.areas, points, faces, batches)


def _roles(preview, pinned):
    prepared, strategy = preview.prepared, preview.strategy
    yield 'fitted', '', prepared.fitted_indices
    if prepared.preserved_indices:
        yield 'preserved', preview.preparation.preserve_name, prepared.preserved_indices
    if len(prepared.fitted_indices) + len(prepared.preserved_indices) < len(prepared.positions):
        frozen = np.ones(len(prepared.positions), dtype=bool)
        frozen[prepared.fitted_array] = False
        frozen[list(prepared.preserved_indices)] = False
        yield 'frozen', '', np.flatnonzero(frozen)
    if pinned is not None:
        yield 'pinned', '', np.flatnonzero(pinned)
    if isinstance(strategy, Constraints):
        if strategy.seam_count:
            yield 'seam', strategy.seam_name, np.concatenate(strategy.linked[:strategy.seam_count])
        if len(strategy.linked) > strategy.seam_count:
            yield 'rigid', strategy.rigid_name, strategy.linked[-1]
    for name, (indices, anchor, _) in getattr(strategy, 'bindings', {}).items():
        yield 'rigid', name, indices
        yield 'anchor', name, (anchor,)
    if rings := getattr(strategy, 'rings', ()):
        yield 'attachment', strategy.ring_name, np.concatenate([ring.rows for ring in rings])


def show(context) -> dict:
    """Return snapshot counts and distances in world units, including without a GPU."""
    counts, areas = _inspect(context)
    counts['areas'] = [asdict(area) for area in areas]
    if placement := opening_check.current(context):
        counts['placement'] = placement
        counts['opening_areas'] = [(a.component, a.number) for a in areas if opening_check.touches_area(context, a)]
    return counts


def _inspect(context):
    from . import fit_session

    hide()
    cloth, preview = fit_session.require_touchup(context, inspect_only=True)
    preview.correction_notice = ''
    settings = context.scene.efit_props
    if settings.clothing_obj != cloth:
        raise ValueError("Restore the Preview clothing before inspection.")
    body = settings.body_obj
    if body is None or body == cloth or body.type != "MESH":
        raise ValueError("Choose a separate mesh for Body.")
    graph = context.evaluated_depsgraph_get()
    obj = cloth.evaluated_get(graph)
    if isinstance(preview.strategy, Constraints):
        gap = preview.strategy.inspection_gap(cloth, settings)
        shell, points, faces = preview.strategy.evaluated(context, cloth)
        surface = shell, shell.origin, shell.nearest, None, None
    else:
        owned = preview.modifiers(cloth)
        if any(m.show_viewport and m.type != "ARMATURE" and m not in owned for m in cloth.modifiers):
            raise ValueError("Restore the Preview modifiers before mapping garment areas.")
        gap = DiagnosticGap(settings.minimum_clearance)
        points, faces = geometry.world_geometry(obj)
        if len(points) != len(preview.prepared.positions):
            raise ValueError("The clothing topology changed. Restore the original modifiers or cancel.")
        surface = _inspection_surface(body.evaluated_get(graph), points, faces)
        shell = surface[0]
    max_gap, limit = settings.inspection_max_gap, settings.repair_strain
    counts = {"vertices": len(points), "triangles": len(faces), "minimum_gap": gap.minimum, "maximum_gap": max_gap, "edge_change_percent": limit}
    if gap.group:
        counts.update(clearance_group=gap.group, region_clearance=gap.regional)
    counts["gap_method"] = "triangles" if shell is not None else "unsigned_vertices"
    red, near, far, overlaps, missing, findings = _contacts(points, faces, surface, gap, max_gap, counts)
    edges, changed = _distortion(obj, points, preview.prepared, limit, counts)
    preserved = preview.prepared.preserved_indices
    pinned = preview.touchup.pinned if preview.touchup is not None else None
    counts["preserved_vertices"] = len(preserved)
    counts["pinned_vertices"] = int(np.count_nonzero(pinned)) if pinned is not None else 0
    areas = gap.areas(points, faces, findings, roles=_roles(preview, pinned), unsigned=shell is None, maximum=max_gap,
                      far=np.flatnonzero(far) if far is not None else (), overlaps=overlaps,
                      unmeasured=np.flatnonzero(missing), distorted=edges[changed])

    inside = counts["inside_vertices"]
    mm = context.scene.unit_settings.scale_length * 1000
    labels = [
        f"Red: {counts['crossing_triangles']} triangles cross or touch the body",
        "Inside unknown (unsigned gaps only)" if inside is None else f"Red: {inside} vertices inside",
    ]
    if shell is None:
        labels.append(f"Amber: {counts['near_triangles']} triangles with a vertex gap < {gap.minimum * mm:g} mm")
    else:
        labels.append(f"Amber: {counts['near_triangles']} triangles may miss the minimum gap ({gap.minimum * mm:g} mm global)")
        if gap.group:
            labels.append(f"Region Gap: {gap.group} · {gap.regional * mm:g} mm. Boundaries use the larger gap.")
    if max_gap:
        labels.append(f"Blue: {counts['far_triangles']} triangles with a vertex gap > {max_gap * mm:g} mm")
    labels.append(f"Pink outlines: {len(overlaps)} self-overlapping triangles")
    labels.append(f"Purple: {counts['distorted_edges']} edges changed by more than {limit:g}%")
    if preserved:
        labels.append(f"Green: {len(preserved)} preserved vertices")
    if counts["pinned_vertices"]:
        labels.append(f"Cyan: {counts['pinned_vertices']} pinned vertices")
    if counts["unmeasured_vertices"]:
        labels.append(f"White: {counts['unmeasured_vertices']} gaps unknown")
    if counts["unmeasured_edges"]:
        labels.append(f"{counts['unmeasured_edges']} zero-length edges skipped")

    batches = ()
    if not bpy.app.background:
        batches = _batches(points, faces, red, near, far, overlaps, missing, edges[changed], preserved, pinned)
    _publish(context, preview, labels, areas, points, faces, batches)
    return counts, areas


class EFIT_OT_inspect_fit(Operator):
    bl_idname = "efit.inspect_fit"
    bl_label = "Inspect Fit"
    bl_description = "Show or hide a snapshot of body crossings, fabric overlaps, gaps, edge changes and protected vertices"

    action: EnumProperty(items=[
        ("SHOW", "Show", "Measure the current Preview"),
        ("HIDE", "Hide", "Hide the measurements"),
        ("NEXT", "Next", "Outline the next affected area in white"),
        ("PREVIOUS", "Previous", "Outline the previous affected area in white"),
        ("ALL", "All", "Return to the overview without a focused outline"),
    ], default="SHOW")

    def execute(self, context):
        if self.action == "HIDE":
            hide()
        else:
            try:
                if self.action == "SHOW":
                    _inspect(context)
                else:
                    _focus(self.action)
            except (ValueError, RuntimeError) as exc:
                self.report({"WARNING"}, str(exc))
                return {"CANCELLED"}
        return {"FINISHED"}
