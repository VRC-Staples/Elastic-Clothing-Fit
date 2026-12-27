"""Blender RNA callbacks. FitSession owns adjustment, recovery and Apply eligibility."""

import time
import traceback

import bpy

from . import fit_session

_last_tick_timings: "dict | None" = None


def _efit_preview_update(context, *, scene=None, smoothing_only=False):
    global _last_tick_timings
    live = fit_session.for_update(context, scene if scene is not None else context.scene, smoothing_only=smoothing_only)
    if live is None:
        return
    from . import panels

    cloth, session = live
    if session.pending_offset and not smoothing_only:
        _cancel_offset(session)
    previous = session.error
    profile = (panels._cached_developer_mode and not smoothing_only and not session.protected_wrap
               and not context.scene.efit_props.show_start_position and not isinstance(session.strategy, fit_session.LocalWrap))
    start = time.perf_counter() if profile else 0.0
    try:
        session.adjust(context, cloth, smoothing_only=smoothing_only, profile=profile)
    except (ValueError, RuntimeError) as exc:
        if previous != str(exc):
            print(f"[ECF] {exc}")
    except Exception:
        traceback.print_exc()
    else:
        if profile:
            _last_tick_timings = dict(session.prepared.last_timings, total=time.perf_counter() - start)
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


def _cancel_offset(session):
    session.pending_offset = False
    if bpy.app.timers.is_registered(_flush_offset):
        bpy.app.timers.unregister(_flush_offset)


def _flush_offset():
    # Timers run outside the original region. Don't borrow a different
    # scene's settings if the user switched scenes before the next tick.
    context = bpy.context
    scene = context.window_manager.efit_preview_scene
    live = fit_session.for_update(context, scene, smoothing_only=False)
    if live is not None and live[1].pending_offset:
        live[1].pending_offset = False
        _efit_preview_update(context, scene=scene)


def _on_offset_update(self, context):
    # Blender can deliver an entire burst of slider events before a draw.
    # Only batch interactive sidebar edits. Scripted and CLI edits are synchronous.
    if not context.region or context.region.type != "UI":
        _efit_preview_update(context, scene=self.id_data)
        return
    live = fit_session.for_update(context, self.id_data, smoothing_only=False)
    if live is None:
        return
    live[1].pending_offset = True
    if not bpy.app.timers.is_registered(_flush_offset):
        bpy.app.timers.register(_flush_offset)


def _on_preview_prop_update(self, context):
    _efit_preview_update(context, scene=self.id_data)


def _on_smooth_mod_update(self, context):
    _efit_preview_update(context, scene=self.id_data, smoothing_only=True)
