"""Choose once per fit. Only unrestricted Classic can smooth on the live mesh."""

from abc import ABC, abstractmethod

from .preview_smoothing import PreviewSmoothing, smooth_candidate


class Classic:
    def __init__(self, preserve_name, *, exclusive=False, aligned=False):
        self.preserve_name = "" if exclusive else preserve_name
        self.exclusive = exclusive
        # A live modifier would also smooth the position-only comparison.
        self.smoothing = None if exclusive or aligned else PreviewSmoothing(preserve_name)

    def evaluate(self, context, cloth, prepared, settings, **options):
        if self.smoothing is not None:
            return prepared.evaluate(settings, **options)
        # Smooth in the same pose as the wrap. Neighboring bones can move
        # opposite ways in rest space even when the posed panel is flat.
        coordinates = prepared.evaluate(settings, posed=True, **options)
        candidate = smooth_candidate(context, cloth, coordinates, self.preserve_name, settings)
        if not self.exclusive:
            coordinates = candidate
        elif candidate is not coordinates:
            # Even Laplacian's volume-preserving rescale must leave frozen rows alone.
            rows = prepared.fitted_array
            coordinates[rows] = candidate[rows]
        return coordinates if prepared.pose is None else prepared.pose.unpose(coordinates)


class PosedFit(ABC):
    # Both posed strategies bake smoothing on a private copy. Adding a second
    # live modifier would invalidate their clearance and attachment checks.
    smoothing = None

    def evaluate(self, context, cloth, prepared, settings, **options):
        coordinates = prepared.evaluate(settings, posed=True, **options)
        return self.refine(context, cloth, coordinates, settings)

    @abstractmethod
    def refine(self, context, cloth, coordinates, settings):
        """Return the corrected garment in clothing-local space."""

    @abstractmethod
    def validate(self, context, cloth):
        """Reject an evaluated pose that no longer matches the solved garment."""


def strategy_for(context, cloth, body, preparation, settings):
    if settings.fit_solver == 'CONSTRAINED':
        from .constraints import Constraints

        return Constraints(context, cloth, body, preparation, settings, guard_layers=preparation.guard_layers)
    if settings.fit_mode == 'FULL' and (settings.detail_groups or settings.ring_group or settings.correction_group or settings.auto_correct_clipping):
        from .details import RigidDetails

        return RigidDetails(context, cloth, body, preparation, settings)
    return Classic(preparation.preserve_name, exclusive=settings.fit_mode == 'EXCLUSIVE', aligned=preparation.prepared.alignment_y is not None)
