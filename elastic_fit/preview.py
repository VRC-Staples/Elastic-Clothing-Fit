import time

from . import fit_session, state
from .preview_smoothing import SmoothingOwnershipError

_last_tick_timings: "dict | None" = None


def _report_preview_conflict(exc: Exception) -> None:
    message = str(exc)
    if state._efit_last_error != message:
        state._efit_last_error = message
        print(f"[ECF] {message}")


def _efit_preview_update(context):
    global _last_tick_timings
    if state._efit_updating:
        return
    live = fit_session.current(context)
    if live is None:
        return
    state._efit_updating = True
    try:
        try:
            from . import panels

            developer_mode = panels._cached_developer_mode
        except Exception:
            developer_mode = False
        total_start = time.perf_counter() if developer_mode else 0.0
        p = context.scene.efit_props
        cloth, session = live
        if cloth.data.is_editmode:
            raise fit_session.PreviewBakeError("Switch the clothing to Object Mode to update the Preview.")
        session.require_layout(cloth.data, live=True)
        session.smoothing.resolve(cloth)
        prepared = session.prepared
        start = time.perf_counter() if developer_mode else 0.0
        weights = state._get_proximity_weights(cloth, p, prepared)
        proximity_time = time.perf_counter() - start if developer_mode else 0.0
        coordinates = prepared.evaluate(p, proximity_weights=weights, profile=developer_mode)
        start = time.perf_counter() if developer_mode else 0.0
        cloth.data.vertices.foreach_set("co", coordinates.ravel())
        cloth.data.update()
        if developer_mode:
            _last_tick_timings = dict(prepared.last_timings, prox=proximity_time, fset=time.perf_counter() - start, total=time.perf_counter() - total_start)
            print(
                "[ECF] tick"
                + "".join(
                    f"  {name}={_last_tick_timings[name] * 1000:.2f}ms" for name in ("adj", "smooth", "prox", "cobuf", "offgrp", "preserve", "fset", "total")
                )
            )
        if context.screen:
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except (SmoothingOwnershipError, fit_session.PreviewBakeError) as exc:
        _report_preview_conflict(exc)
    except Exception as exc:
        import traceback

        state._efit_last_error = str(exc)
        print(f"[ECF] preview update failed: {exc}")
        traceback.print_exc()
    finally:
        state._efit_updating = False


def _on_preview_prop_update(self, context):
    _efit_preview_update(context)


def _on_smooth_mod_update(self, context):
    live = fit_session.current(context)
    if live is None:
        return
    cloth, session = live
    try:
        session.require_layout(cloth.data)
        session.smoothing.sync(cloth, context.scene.efit_props)
    except (SmoothingOwnershipError, fit_session.PreviewBakeError) as exc:
        _report_preview_conflict(exc)
    if context.screen:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _on_offset_group_influence_update(self, context):
    _efit_preview_update(context)


def _on_offset_group_name_update(self, context):
    live = fit_session.current(context)
    if live is None:
        return
    cloth, session = live
    try:
        session.require_layout(cloth.data)
        session.smoothing.resolve(cloth)
    except (SmoothingOwnershipError, fit_session.PreviewBakeError) as exc:
        _report_preview_conflict(exc)
        return
    prepared = session.prepared
    membership = {}
    for vertex in cloth.data.vertices:
        if vertex.index not in prepared.fitted_set:
            continue
        for group in vertex.groups:
            if group.weight > 0.0:
                membership.setdefault(group.group, {})[vertex.index] = group.weight
    prepared.vg_membership = membership
    prepared.set_offset_weights(
        state._compute_offset_group_weights(cloth, context.scene.efit_props.offset_groups, prepared.fitted_indices, vg_membership=membership)
    )
    _efit_preview_update(context)
