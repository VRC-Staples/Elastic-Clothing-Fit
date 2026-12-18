"""Choose once per fit. Only unrestricted Classic can smooth on the live mesh."""

from abc import ABC, abstractmethod

from .preview_smoothing import PreviewSmoothing, smooth_candidate


class Classic:
    def __init__(self, preserve_name, *, exclusive=False):
        self.smoothing = None if exclusive else PreviewSmoothing(preserve_name)

    def evaluate(self, context, cloth, prepared, settings, **options):
        coordinates = prepared.evaluate(settings, **options)
        if self.smoothing is None:
            # A live modifier acts on the whole garment. Copy back only the
            # selected rows, even for Laplacian's volume-preserving rescale.
            candidate = smooth_candidate(context, cloth, coordinates, "", settings)
            if candidate is not coordinates:
                rows = prepared.fitted_array
                coordinates[rows] = candidate[rows]
        return coordinates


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

        return Constraints(context, cloth, body, preparation, settings)
    if settings.fit_mode == 'FULL' and settings.detail_groups:
        from .details import RigidDetails

        return RigidDetails(context, cloth, body, preparation, settings)
    return Classic(preparation.preserve_name, exclusive=settings.fit_mode == 'EXCLUSIVE')
