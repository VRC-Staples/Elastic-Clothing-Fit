"""Offline entry. Each part gets a fresh Blender process and a disposable profile."""

import json
import os
from time import perf_counter

import bpy
from elastic_fit import deps, fit_session


def run(part):
    if part == 'controls':
        import pilot_controls
        return pilot_controls.run()
    if part == 'scale':
        import pilot_scale
        return pilot_scale.run()
    if part == 'recovery':
        import pilot_scale
        return pilot_scale.recovery()
    if part == 'motion':
        import pilot_motion
        return pilot_motion.run()
    if part == 'bindings':
        import pilot_bindings
        return pilot_bindings.run()
    if part == 'attachment-motion':
        import pilot_attachment_motion
        return pilot_attachment_motion.run(profile=True)
    if part == 'attachments':
        import pilot_attachments
        return pilot_attachments.run()
    if part == 'protected':
        import pilot_protected
        return pilot_protected.run()
    if part == 'construction':
        import pilot_hardware
        import pilot_layers
        return pilot_layers.run() + pilot_hardware.run()
    if part == 'sleeves':
        import pilot_sleeves
        return pilot_sleeves.run()
    if part == 'position':
        import pilot_position
        return pilot_position.run()
    if part == 'placement':
        import pilot_placement
        return pilot_placement.run()
    if part == 'openings':
        import pilot_openings
        return pilot_openings.run()
    if part in ('panels', 'reserve'):
        import pilot_panels
        return pilot_panels.run(part == 'reserve')
    raise ValueError(part)


if __name__ == '__main__':
    assert bpy.app.background and not bpy.app.online_access
    part = os.environ['ECF_PILOT_PART']
    start = perf_counter()
    rows = run(part)
    assert not fit_session.has_live_preview()
    result = dict(part=part, run_s=perf_counter()-start, blender=bpy.app.version_string,
                  native=deps.contact_backend() is not None, rows=rows)
    print('@@PILOT@@' + json.dumps(result, allow_nan=False, separators=(',', ':')))
