"""In-memory profiling for one pilot operation in the offline Blender worker."""

import cProfile


# Use qualified names to distinguish methods and closures with common names.
# These are selected production scopes, not an exhaustive time partition.
_STAGE_SCOPES = {
    'acquisition': (
        ('geometry.py', 'coordinate_buffer'),
    ),
    'prepare': (
        ('pipeline.py', 'prepare_fit'),
        ('fit_strategy.py', 'strategy_for'),
    ),
    'proxy': (
        ('geometry.py', 'wrap_proxy'),
        ('pipeline.py', '_prepare_clothing_proxy'),
        ('pipeline.py', '_build_hull'),
        ('pipeline.py', '_efit_shrinkwrap_proxy'),
        ('pipeline.py', '_WrapTarget.wrap'),
    ),
    'correspondence': (
        ('geometry.py', 'align_proxy'),
        ('pipeline.py', '_proxy_samples'),
        ('pipeline.py', '_ProxySamples.displacements'),
    ),
    'adjustment': (
        ('fit_session.py', 'FitSession.adjust'),
    ),
    'snapshot': (
        ('candidate_preview.py', 'snapshot'),
        ('constraints.py', 'Constraints.evaluated'),
        ('inspection.py', '_inspection_surface'),
    ),
    # Inspection's outer contact scope also handles unsigned fallback and
    # calls the signed assessment and self-overlap routines when applicable.
    'inspection_contacts': (
        ('inspection.py', '_contacts'),
    ),
    'contact_body': (
        ('clearance.py', 'TriangleSurface.assess'),
        ('candidate_contacts.py', '_distances'),
        ('pipeline.py', '_measure_body_surface'),
    ),
    'contact_garment': (
        ('candidate_contacts.py', 'overlaps'),
        ('inspection.py', '_self_overlaps'),
    ),
    'opening_extraction': (
        ('opening_loops.py', 'ordered_loop'),
    ),
    'opening_measurement': (
        ('opening_metrics.py', 'measure'),
    ),
    'propagation': (
        ('opening_motion.py', 'propose'),
    ),
    'deformation': (
        ('clearance.py', 'check_deformation'),
    ),
    'rig_evaluation': (
        ('geometry.py', '_WrapPose.unpose'),
        ('geometry.py', 'validate_pose'),
    ),
    'placement_readback': (
        ('opening_move.py', '_use.<locals>.verify'),
    ),
    'pair_fallback': (
        ('candidate_path.py', '_classify'),
    ),
    'material': (
        ('candidate_material.py', 'measure'),
        ('inspection.py', '_distortion'),
    ),
    'path': (
        ('candidate_path.py', 'screen'),
    ),
    'proposals': (
        ('candidate_preview.py', '_propose'),
        ('proposals.py', '_propose'),
    ),
    'evaluation': (
        ('candidates.py', 'Baseline.evaluate'),
        ('fit_session.py', '_evaluate'),
    ),
    'comparison': (
        ('candidate_comparison.py', 'Comparison.__init__'),
        ('candidate_comparison.py', 'Comparison.decide'),
        ('proposals.py', '_compare'),
    ),
    'overlay': (
        ('candidate_review.py', '_batches'),
        ('candidate_review.py', '_draw'),
        ('inspection.py', '_batches'),
        ('inspection.py', '_draw'),
    ),
    'publication': (
        ('candidate_apply.py', '_publish'),
        ('candidate_review.py', '_Review.show'),
        ('fit_session.py', '_publish'),
        ('fit_session.py', '_write_coordinates'),
        ('inspection.py', '_publish'),
    ),
    'readback': (
        ('candidate_apply.py', '_readback'),
        ('fit_session.py', 'commit_touchup'),
        ('geometry.py', 'correction_trials.<locals>.evaluate'),
    ),
    'undo': (
        ('touchup.py', '_revert'),
    ),
}
_STAGE_BY_SCOPE = {scope: stage for stage, scopes in _STAGE_SCOPES.items() for scope in scopes}


def profile(call):
    """Call once and return (unchanged result, observed stage metrics).

    Each stage sums cProfile call counts, inclusive time and self time over
    its selected scopes. Inclusive times overlap within and across stages;
    do not sum them as operation time. Counts can include generator resumes.
    Omitted stages were not measured, not timed at zero (e.g. GPU overlay in
    background Blender). These are instrumented timings on the calling thread;
    native work can contribute to its enclosing scope, not a separate stage.
    Exceptions from the callable propagate after profiling is stopped.
    """
    with cProfile.Profile() as profiler:
        result = call()

    timings = {}
    for entry in profiler.getstats():
        code = entry.code
        if isinstance(code, str):
            continue  # Native/built-in frames have no production code object.
        path = code.co_filename.replace('\\', '/').rsplit('/', 2)
        if len(path) < 2 or path[-2] != 'elastic_fit':
            continue
        stage = _STAGE_BY_SCOPE.get((path[-1], code.co_qualname))
        if stage is None:
            continue
        row = timings.get(stage)
        if row is None:
            timings[stage] = row = dict(calls=0, inclusive_ms=0.0, self_ms=0.0)
        row['calls'] += entry.callcount
        row['inclusive_ms'] += entry.totaltime * 1000
        row['self_ms'] += entry.inlinetime * 1000
    return result, timings
