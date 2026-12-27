"""Choose once per fit. Only unrestricted Classic can smooth on the live mesh."""

from abc import ABC, abstractmethod

from . import geometry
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
    # A second live modifier would invalidate the evaluated result.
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


class _RiggedClassic(PosedFit):
    def __init__(self, prepared, preserve_name):
        self.pose = prepared.pose
        self.preserve_name = preserve_name
        self.expected = None

    def refine(self, context, cloth, coordinates, settings):
        if not settings.smooth_iterations and not settings.post_laplacian:
            self.expected = None
            return self.pose.unpose(coordinates)
        local, self.expected = self.pose.bake_smoothing(context, cloth, coordinates, PreviewSmoothing(self.preserve_name), settings)
        return local

    def validate(self, context, cloth):
        if self.expected is not None:
            geometry.validate_pose(cloth, context.evaluated_depsgraph_get(), self.expected)


def strategy_for(context, cloth, body, preparation, settings):
    if settings.fit_solver == 'CONSTRAINED':
        from .constraints import Constraints

        return Constraints(context, cloth, body, preparation, settings, guard_layers=preparation.guard_layers)
    from .placement import SLEEVE_MODES

    if settings.fit_mode == 'FULL' and (
        settings.start_alignment in SLEEVE_MODES or settings.start_alignment == 'MANUAL'
        or settings.detail_groups or settings.ring_group or settings.correction_group or settings.auto_correct_clipping
    ):
        from .details import RigidDetails

        return RigidDetails(context, cloth, body, preparation, settings)
    exclusive = settings.fit_mode == 'EXCLUSIVE'
    prepared = preparation.prepared
    aligned = prepared.alignment_y is not None
    if prepared.pose is not None and not exclusive and not aligned:
        return _RiggedClassic(prepared, preparation.preserve_name)
    return Classic(preparation.preserve_name, exclusive=exclusive, aligned=aligned)
