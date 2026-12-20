"""Blender RNA callbacks. FitSession owns adjustment, recovery and Apply eligibility."""

import time
import traceback

from . import fit_session

_last_tick_timings: "dict | None" = None


def _efit_preview_update(context, *, scene=None, smoothing_only=False):
    global _last_tick_timings
    live = fit_session.for_update(context, scene if scene is not None else context.scene, smoothing_only=smoothing_only)
    if live is None:
        return
    from . import panels

    cloth, session = live
    previous = session.error
    profile = panels._cached_developer_mode and not smoothing_only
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


def _on_preview_prop_update(self, context):
    _efit_preview_update(context, scene=self.id_data)


def _on_smooth_mod_update(self, context):
    _efit_preview_update(context, scene=self.id_data, smoothing_only=True)
