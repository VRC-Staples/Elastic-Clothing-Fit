"""One artist-facing entry point for the existing fit controls. No parallel scene state."""

from collections import Counter
from textwrap import wrap

import bpy
from bpy.props import EnumProperty, StringProperty

from . import fit_session, geometry
from .fit_groups import group_indices
from .rings import attachment_candidate


# Stable enum numbers even when switching solvers changes the available choices.
_CHOICES = (
    ('CHOOSE', 'Choose a behavior', 'Choose what should happen to the selected area.', 0),
    ('SPACING', 'Adjust Spacing', 'Move this area closer to or farther from the body.', 1),
    ('PRESERVE', 'Preserve Original Shape', 'Skip the direct fit. Let this area follow nearby fabric.', 2),
    ('DETAIL', 'Keep Shape', 'Move the entire group as one piece. Follow the nearest fabric point.', 3),
    ('ATTACH', 'Keep Shape & Attachments', 'Move each separate piece with the fabric touching it. Select whole pieces without the fabric.', 4),
    ('TOGETHER', 'Move Together', 'Move the group without rotating or bending it.', 5),
    ('CONNECT', 'Keep Connected', 'Keep matching vertices together. Include both sides of each split edge.', 6),
    ('GAP', 'Set Minimum Gap', 'Set a minimum distance from the body after smoothing.', 7),
    ('FALLOFF', 'Reduce Fit by Distance', 'Let loose areas move less. This enables per-group falloff instead of global falloff.', 8),
    ('CORRECT', 'Reduce Clipping', 'Lift fabric where the body pokes through. Include some fabric around the spot. Protected parts stay in place.', 9),
)
FIELDS = {'PRESERVE': 'preserve_group', 'ATTACH': 'ring_group', 'TOGETHER': 'rigid_group', 'CONNECT': 'seam_group',
          'GAP': 'clearance_group', 'CORRECT': 'correction_group'}
LISTS = {'DETAIL': 'detail_groups', 'SPACING': 'offset_groups', 'FALLOFF': 'proximity_groups'}
SECTIONS = {'PRESERVE': 'show_preserve_group', 'SPACING': 'show_offset_fine_tuning', 'FALLOFF': 'show_proximity_falloff',
            'TOGETHER': 'show_constraint_groups', 'CONNECT': 'show_constraint_groups', 'GAP': 'show_constraint_groups'}


def choices(p):
    full = p.fit_mode == 'FULL'
    allowed = {'FALLOFF'}
    if full:
        allowed.update(('SPACING', 'PRESERVE', 'ATTACH'))
    if p.fit_solver == 'CONSTRAINED':
        allowed.update(('TOGETHER', 'CONNECT', 'GAP'))
    elif full:
        allowed.update(('DETAIL', 'CORRECT'))
    return {key: label for key, label, _, _ in _CHOICES if key in allowed}


def _paired(cloth, indices):
    if len(indices) % 2:
        return False
    pairs = Counter(tuple(cloth.data.vertices[int(i)].co) for i in indices)
    return all(n == 2 for n in pairs.values())


def _attachment(p, cloth, name, automatic):
    excluded = [p.preserve_group]
    if p.fit_solver == 'CLASSIC':
        excluded.extend(row.group_name for row in p.detail_groups)
    else:
        excluded.extend((p.seam_group, p.rigid_group))
    return attachment_candidate(cloth, name, *geometry.world_geometry(cloth), excluded=excluded, automatic=automatic)


def suggest(p, cloth, name):
    """Offer a preselection only for recognizable geometry. Never edit the garment."""
    indices = group_indices(cloth, name)
    if p.fit_solver == 'CONSTRAINED' and not p.seam_group and _paired(cloth, indices):
        return 'CONNECT', 'Each selected vertex has one matching partner.'
    if p.fit_mode == 'FULL' and not p.ring_group:
        try:
            if _attachment(p, cloth, name, True):
                return 'ATTACH', 'Small separate pieces sit near fabric. Check that these contacts belong together.'
        except ValueError:
            pass  # A partial group or a missing contact rules out only this behavior.
    return 'CHOOSE', 'Choose how this area should move. ECF found no clear match.'


def _items(self, context):
    if context is None:
        return _CHOICES
    allowed = choices(context.scene.efit_props)
    return [item for item in _CHOICES if item[0] == 'CHOOSE' or item[0] in allowed]


class EFIT_OT_add_adjustment(bpy.types.Operator):
    bl_idname = 'efit.add_adjustment'
    bl_label = 'Add Adjustment'
    bl_description = 'Choose a clothing vertex group and how it should move during the fit'
    bl_options = {'UNDO'}

    group_name: StringProperty(name='Vertex Group', options={'SKIP_SAVE'})
    last_group = ''
    reason = ''
    behavior: EnumProperty(name='Behavior', items=_items, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        cloth = context.scene.efit_props.clothing_obj
        return bool(cloth and cloth.type == 'MESH' and cloth.vertex_groups and context.mode == 'OBJECT' and not fit_session.has_live_preview())

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=370)

    def check(self, context):
        # Only a new picker choice may preselect a behavior. Never overwrite a manual override on redraw.
        if self.group_name == self.last_group:
            return False
        self.last_group = self.group_name
        p = context.scene.efit_props
        try:
            self.behavior, self.reason = suggest(p, p.clothing_obj, self.group_name) if self.group_name else ('CHOOSE', '')
        except ValueError as exc:
            self.behavior, self.reason = 'CHOOSE', str(exc)
        return True

    def draw(self, context):
        p = context.scene.efit_props
        layout = self.layout
        layout.prop_search(self, 'group_name', p.clothing_obj, 'vertex_groups')
        if not self.group_name:
            return
        for line in wrap(self.reason, 48):
            layout.label(text=line)
        layout.prop(self, 'behavior', text='')
        if self.behavior != 'CHOOSE':
            hint = next(text for key, _, text, _ in _CHOICES if key == self.behavior)
            for line in wrap(hint, 48):
                layout.label(text=line)
        if self.behavior in FIELDS and getattr(p, FIELDS[self.behavior]):
            layout.label(text='Already in use. Edit the existing group.', icon='ERROR')

    def execute(self, context):
        p = context.scene.efit_props
        key, name = self.behavior, self.group_name
        if not name or key not in choices(p):
            self.report({'ERROR'}, 'Choose a clothing group and an available behavior.')
            return {'CANCELLED'}
        try:
            cloth = p.clothing_obj
            if key == 'ATTACH':
                _attachment(p, cloth, name, False)
            else:
                indices = group_indices(cloth, name)
                if key == 'CONNECT' and not _paired(cloth, indices):
                    raise ValueError('Include both matching vertices of each pair in the group.')
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if key in FIELDS:
            field = FIELDS[key]
            if getattr(p, field):
                self.report({'ERROR'}, 'Edit or clear the existing group in Local Adjustments first.')
                return {'CANCELLED'}
            setattr(p, field, name)
        else:
            rows = getattr(p, LISTS[key])
            if any(row.group_name == name for row in rows):
                self.report({'ERROR'}, 'This group already uses that behavior. Edit its adjustment instead.')
                return {'CANCELLED'}
            rows.add().group_name = name
            if key == 'FALLOFF':
                p.use_proximity_falloff = p.use_proximity_group_tuning = True
        p.show_shape_preservation = True
        if key in SECTIONS:
            setattr(p, SECTIONS[key], True)
        return {'FINISHED'}
