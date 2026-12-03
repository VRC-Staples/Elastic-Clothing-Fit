from contextlib import ExitStack
from dataclasses import dataclass
from uuid import uuid4

import bpy

from .state import EFIT_PREFIX

_RESERVED_PREFIX = f"{EFIT_PREFIX}Preview_"
_LEGACY_NAMES = {f"{EFIT_PREFIX}Smooth", f"{EFIT_PREFIX}Laplacian"}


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


def startup_cleanup(cloth, *, cleanup: bool) -> list[bpy.types.Modifier]:
    if cleanup:
        return [modifier for modifier in cloth.modifiers if modifier.name.startswith(EFIT_PREFIX)]
    for modifier in cloth.modifiers:
        name = modifier.name
        if name in _LEGACY_NAMES or name.startswith(_RESERVED_PREFIX):
            raise ValueError(f"Existing smoothing '{name}' conflicts with Preview. Enable Replace Previous or resolve that modifier manually, then try again.")
    return []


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

    def _create(self, modifiers, rollback: ExitStack, label: str, kind: str, defaults: dict) -> tuple[bpy.types.Modifier, _OwnedModifier]:
        modifier = modifiers.new(f"{_RESERVED_PREFIX}{label}_{uuid4().hex}", kind)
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
                "Smooth",
                settings.smooth_iterations > 0,
                "CORRECTIVE_SMOOTH",
                {"smooth_type": "SIMPLE", "use_only_smooth": False},
                {"factor": settings.smooth_factor, "iterations": settings.smooth_iterations},
            ),
            (
                "Laplacian",
                settings.post_laplacian,
                "LAPLACIANSMOOTH",
                {"lambda_border": 0.0, "use_volume_preserve": True, "use_normalized": True},
                {"lambda_factor": settings.laplacian_factor, "iterations": settings.laplacian_iterations},
            ),
        )
        for label, enabled, kind, defaults, values in plan:
            modifier = current.get(kind)
            if not enabled:
                if modifier is not None:
                    obsolete.append(modifier)
                continue
            if modifier is None:
                modifier, owned[kind] = self._create(cloth.modifiers, rollback, label, kind, defaults)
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
