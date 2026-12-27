import re
from contextlib import ExitStack
from dataclasses import dataclass
from uuid import uuid4

import bpy

from . import geometry, saved_fit
from .state import EFIT_PREFIX

_RESERVED_PREFIX = f"{EFIT_PREFIX}Preview_"
_LABELS = {"CORRECTIVE_SMOOTH": "Smooth", "LAPLACIANSMOOTH": "Laplacian"}
_PREVIEW_ID = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")


class SmoothingOwnershipError(RuntimeError):
    """A modifier no longer matches the Preview effect that was created."""


@dataclass(frozen=True)
class _OwnedModifier:
    name: str
    kind: str
    pointer: int
    uid: int | None

    def matches(self, modifier: bpy.types.Modifier) -> bool:
        # Blender can reuse both the address and UID after deletion. Require the reserved name too.
        return (
            modifier.name == self.name
            and modifier.type == self.kind
            and modifier.as_pointer() == self.pointer
            and getattr(modifier, "persistent_uid", None) == self.uid
        )


def is_previous_smoothing(modifier: bpy.types.Modifier) -> bool:
    """Recognize replaceable smoothing at Fit startup, never ownership during Preview."""
    label = _LABELS.get(modifier.type)
    if label is None:
        return False
    name = modifier.name
    if name == f"{EFIT_PREFIX}{label}":
        return True
    prefix = f"{_RESERVED_PREFIX}{label}_"
    return name.startswith(prefix) and _PREVIEW_ID.fullmatch(name, len(prefix)) is not None


def _recovery_identity(modifier):
    # Blender may reuse a deleted modifier's UID. Do not claim a newly
    # created effect with the same reserved name but different settings.
    return {
        "name": modifier.name,
        "uid": modifier.persistent_uid,
        "iterations": modifier.iterations,
        "factor": modifier.factor if modifier.type == "CORRECTIVE_SMOOTH" else modifier.lambda_factor,
        "group": modifier.vertex_group,
    }


def recovery_modifiers(cloth, record):
    """Validate the entire recorded set before changing the mesh or removing any effect."""
    effects = record.get("smoothing")
    if not hasattr(effects, "items"):
        raise ValueError("Preview smoothing ownership is missing. Reopen the pre-fit copy.")
    modifiers = []
    for kind, effect in effects.items():
        if kind not in _LABELS or not hasattr(effect, "get"):
            raise ValueError("Preview smoothing ownership is invalid. Reopen the pre-fit copy.")
        name = effect.get("name")
        prefix = f"{_RESERVED_PREFIX}{_LABELS[kind]}_"
        if not isinstance(name, str) or not name.startswith(prefix) or not _PREVIEW_ID.fullmatch(name, len(prefix)):
            raise ValueError("Preview smoothing ownership is invalid. Reopen the pre-fit copy.")
        modifier = cloth.modifiers.get(name)
        if modifier is None or modifier.type != kind or any(effect.get(key) != value for key, value in _recovery_identity(modifier).items()):
            raise ValueError(
                f"Cannot identify Preview smoothing '{name}'. Restore the original modifier, name and settings, "
                "then retry recovery, or reopen your pre-fit copy."
            )
        modifiers.append(modifier)
    return modifiers


def _copy_modifier(context, source, target, name):
    with context.temp_override(object=source, active_object=source, selected_objects=[source, target], selected_editable_objects=[target]):
        result = bpy.ops.object.modifier_copy_to_selected(modifier=name)
    copied = target.modifiers.get(name)
    if result != {"FINISHED"} or copied is None:
        raise RuntimeError(f"Could not copy Preview smoothing '{name}'.")
    return copied


def startup_cleanup(cloth, *, cleanup: bool) -> list[bpy.types.Modifier]:
    previous = [modifier for modifier in cloth.modifiers if is_previous_smoothing(modifier)]
    if previous and not cleanup:
        raise ValueError(f"Existing smoothing '{previous[0].name}' conflicts with Preview. Enable Replace Previous or resolve that modifier manually, then try again.")
    return previous


class PreviewSmoothing:
    def __init__(self, preserve_name: str = ""):
        self._preserve_name = preserve_name
        self._owned: dict[str, _OwnedModifier] = {}

    def resolve(self, cloth) -> dict[str, bpy.types.Modifier]:
        """Resolve every owned effect before the caller changes the Preview."""
        resolved = {}
        for kind, effect in self._owned.items():
            modifier = cloth.modifiers.get(effect.name)
            if modifier is None or not effect.matches(modifier):
                raise SmoothingOwnershipError(
                    f"Preview smoothing '{effect.name}' changed. If renamed, give any unrelated modifier a different name, then restore the original name. "
                    "If you cannot restore the original modifier, undo back to before Fit."
                )
            resolved[kind] = modifier
        return resolved

    def _create(self, modifiers, rollback: ExitStack, kind: str, defaults: dict) -> tuple[bpy.types.Modifier, _OwnedModifier]:
        modifier = modifiers.new(f"{_RESERVED_PREFIX}{_LABELS[kind]}_{uuid4().hex}", kind)
        rollback.callback(modifiers.remove, modifier)
        for attr, value in defaults.items():
            setattr(modifier, attr, value)
        if self._preserve_name:
            modifier.vertex_group = self._preserve_name
            modifier.invert_vertex_group = True
        return modifier, _OwnedModifier(modifier.name, kind, modifier.as_pointer(), getattr(modifier, "persistent_uid", None))

    def stage(self, cloth, settings, rollback: ExitStack) -> tuple[dict[str, _OwnedModifier], list[bpy.types.Modifier]]:
        current = self.resolve(cloth)
        owned = {}
        obsolete = []
        plan = (
            (
                settings.smooth_iterations > 0,
                "CORRECTIVE_SMOOTH",
                {"smooth_type": "SIMPLE", "use_only_smooth": False},
                {"factor": settings.smooth_factor, "iterations": settings.smooth_iterations},
            ),
            (
                settings.post_laplacian,
                "LAPLACIANSMOOTH",
                {"lambda_border": 0.0, "use_volume_preserve": True, "use_normalized": True},
                {"lambda_factor": settings.laplacian_factor, "iterations": settings.laplacian_iterations},
            ),
        )
        for enabled, kind, defaults, values in plan:
            modifier = current.get(kind)
            if not enabled:
                if modifier is not None:
                    obsolete.append(modifier)
                continue
            if modifier is None:
                modifier, owned[kind] = self._create(cloth.modifiers, rollback, kind, defaults)
            else:
                owned[kind] = self._owned[kind]
                for attr in values:
                    rollback.callback(setattr, modifier, attr, getattr(modifier, attr))
            for attr, value in values.items():
                setattr(modifier, attr, value)
        return owned, obsolete

    def finish(self, cloth, owned: dict[str, _OwnedModifier], obsolete: list[bpy.types.Modifier]) -> None:
        if (owned or self._owned) and (record := saved_fit.preview_record(cloth)) is not None:
            record["smoothing"] = {kind: _recovery_identity(cloth.modifiers[effect.name]) for kind, effect in owned.items()}
        for modifier in obsolete:
            cloth.modifiers.remove(modifier)
        self._owned = owned

    def stage_apply(self, context, cloth, modifiers, cleanup, rollback) -> None:
        """Back up only the owned effects, including any Blender bind data."""
        backup = bpy.data.objects.new(f"{EFIT_PREFIX}Apply", cloth.data)
        cleanup.callback(bpy.data.objects.remove, backup, do_unlink=True)
        context.scene.collection.objects.link(backup)
        active = cloth.modifiers.active
        effects = [(self._owned[m.type], cloth.modifiers.find(m.name)) for m in modifiers]
        for effect, _ in effects:
            _copy_modifier(context, cloth, backup, effect.name)
        rollback.callback(self._restore_removed, context, cloth, backup, effects, active.name if active is not None else None)

    def _restore_removed(self, context, cloth, backup, effects, active_name):
        missing = [(effect, index) for effect, index in effects if effect.name not in cloth.modifiers]
        if not missing:
            return
        record = saved_fit.preview_record(cloth)
        persisted = record.get("smoothing") if record is not None else None
        for effect, index in missing:
            modifier = _copy_modifier(context, backup, cloth, effect.name)
            appended = cloth.modifiers.find(effect.name)
            if appended != index:
                cloth.modifiers.move(appended, index)
            uid = getattr(modifier, "persistent_uid", None)
            self._owned[effect.kind] = _OwnedModifier(effect.name, effect.kind, modifier.as_pointer(), uid)
            old = persisted.get(effect.kind) if hasattr(persisted, "get") else None
            if uid is not None and uid != effect.uid and hasattr(old, "get") and old.get("name") == effect.name and old.get("uid") == effect.uid:
                old["uid"] = uid
        cloth.modifiers.active = cloth.modifiers[active_name] if active_name is not None else None

    def sync(self, cloth, settings) -> None:
        with ExitStack() as rollback:
            owned, obsolete = self.stage(cloth, settings, rollback)
            self.finish(cloth, owned, obsolete)
            rollback.pop_all()


def smooth_candidate(context, cloth, coordinates, preserve_name, settings):
    # Bake on a scratch copy so a later modifier cannot distort a solved gap.
    if not settings.smooth_iterations and not settings.post_laplacian:
        return coordinates
    with geometry.temporary_mesh(context, cloth, "Constrained", keep_modifiers=False) as staged:
        staged.data.vertices.foreach_set("co", coordinates.ravel())
        staged.data.update()
        smoothing = PreviewSmoothing(preserve_name)
        smoothing.sync(staged, settings)
        with context.temp_override(object=staged, active_object=staged):
            for modifier in smoothing.resolve(staged).values():
                if bpy.ops.object.modifier_apply(modifier=modifier.name) != {"FINISHED"}:
                    raise ValueError("Could not smooth the temporary garment.")
        if any(face.area == 0 for face in staged.data.polygons):
            raise ValueError("Smoothing collapsed a face. Reduce Elastic Strength or the number of smoothing iterations.")
        return geometry.read_coordinates(staged.data)
