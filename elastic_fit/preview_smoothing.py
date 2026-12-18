import re
from contextlib import ExitStack
from dataclasses import dataclass
from uuid import uuid4

import bpy

from . import geometry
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
        for modifier in obsolete:
            cloth.modifiers.remove(modifier)
        self._owned = owned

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
