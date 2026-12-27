"""Application contracts, their formal scope and independent implementation evidence."""

# Keys describe the behavior that the named groups must establish. Keep this
# independent of Blender registration so that new actions require a decision.
OPERATORS = {
    ('fit', 'blender-suites'): 'fit preview_apply preview_cancel remove',
    ('controls',): 'reset_defaults clear_blockers working_copy ' + ' '.join(
        f'{kind}_group_{action}' for kind in ('offset', 'exclusive', 'detail', 'proximity') for action in ('add', 'remove')),
    ('updater', 'host', 'controls'): 'check_update download_update',
    ('host', 'blender-suites', 'release'): 'install_restart',
    ('regions',): 'add_adjustment inspect_fit check_placement position_opening touch_up',
    ('regions', 'pose'): 'compare_wrap compare_strengths review_fit apply_correction check_attachments',
    ('pose',): 'check_pose corrective compare_bindings create_binding_copy',
    ('geometry', 'blender-suites'): 'mesh_split mesh_join merge_armatures',
    ('blender-suites',): 'armature_display',
    ('avatar', 'installation'): 'import_avatar_zip',
    ('avatar', 'decimation'): 'reduce_avatar',
    ('avatar',): 'import_avatar_fbx import_avatar export_avatar_fbx fix_model translate_avatar create_root_bone '
                 'merge_weights_to_parents reduce_bone_chains remove_bone_constraints remove_zero_weight_bones '
                 'attach_mesh_to_bone create_visemes create_eye_tracking adjust_eyes test_eye_tracking reset_eye_tracking '
                 'recalculate_normals flip_normals apply_transforms start_pose stop_pose pose_to_shape_key pose_to_rest '
                 'shape_key_to_basis fit_to_shape_key repair_materials combine_materials convert_textures_png create_atlas',
}

SETTINGS = {
    ('controls', 'blender-suites'): 'ui_tab show_fit_settings show_shape_preservation show_preserve_group show_proximity_falloff '
                                  'show_displacement_smoothing show_offset_fine_tuning show_misc show_armature_display show_merge_armatures '
                                  'show_mesh_split show_mesh_join show_mesh_cleanup show_avatar_repair show_pose_tools show_bone_tools '
                                  'show_face_tools show_material_tools show_constraint_groups show_advanced armature_display_type armature_show_in_front',
    ('geometry', 'blender-suites'): 'merge_source_armature merge_target_armature merge_bones merge_align_first mesh_split_mode '
                                  'mesh_split_group mesh_join_merge mesh_join_threshold',
    ('host', 'blender-suites'): 'update_save_file update_reopen_file use_nightly_channel dev_update_url',
    ('fit', 'blender-suites'): 'body_obj clothing_obj fit_mode use_exclusive_mode exclusive_groups proxy_triangles preserve_uvs cleanup',
    ('fit', 'quality', 'clearance'): 'fit_amount offset fit_solver',
    ('clearance', 'regions'): 'minimum_clearance clearance_group region_clearance seam_group rigid_group repair_strain',
    ('fit', 'regions'): 'post_laplacian laplacian_factor laplacian_iterations smooth_factor smooth_iterations',
    ('regions', 'pose'): 'detail_groups local_wrap',
    ('regions',): 'opening_flex ring_group correction_group auto_correct_clipping start_alignment alignment_y alignment_z expand_xy expand_direction '
                  'expand_area expand_group show_start_position sleeve_reach sleeve_fullness touchup_radius touchup_strength inspection_max_gap',
    ('fit', 'properties', 'regions'): 'offset_groups preserve_group follow_strength follow_neighbors',
    ('properties', 'host', 'fit'): 'disp_smooth_passes disp_smooth_threshold disp_smooth_min disp_smooth_max',
    ('blender-suites', 'properties'): 'use_proximity_falloff proximity_mode proximity_start proximity_end proximity_curve '
                                     'use_proximity_group_tuning proximity_groups',
    ('blender-suites',): 'use_proxy_hull',
}

# A model and a production test exercise different abstractions. Showing both
# prevents a model-only run from being mistaken for implementation evidence.
MODEL_EVIDENCE = {
    'apply-model': ('fit blender-suites', 'ApplyStages RollbackBuffersAndRecords ModifierOwnership ApplyCommitted '
                    'CorrectOriginalRestored RangeRefusalIsReadOnly RecoveryPaths'),
    'install-model': ('host installation', 'InstallCommitPairsPackageAndPrefs InstallFailureRestoresPriorState InstallPreservesDriftedPaths '
                      'InstallReapsBeforeRollback InstallRetainsRecoveryOnKillOrRefusal SourceBuildPreservesExistingArchive '
                      'SourceBuildPublishesOnlyClosedArchive ScreenshotOutputIsIsolated ScreenshotReceiptRequiresAllViews'),
    'recovery-model': ('host release', 'UnrecognizedFilesPreserved AtMostOnePublisher PublishedRequestPreserved LiveParentProtected '
                       'LiveChildProtected RecoveryRequiresExitedMarker TimerClaimsOwnedNonce TimerClaimsOnce '
                       'UntransferredLaunchKeepsScript AbandonedLaunchRecoverable'),
    'binding-model': ('geometry blender-suites', 'RefusalIsAtomic ExactSplit CorrectDisposition ReferenceInventory ExactGroupIdentity '
                      'DeformBindings MaskPreservation'),
    'review-model': ('regions pose', 'ReadOnlyDiagnosis ScopedSettingsWrite LiveEditsOwned ExpiredEvidenceNotUsed ComparisonsRequireFit '
                     'SamplingRequiresCurrentReference VerifiedEditsMatchReview FailedEditsRestore UnverifiedRollbackBlocks '
                     'TouchUpRecordsEdit ReversionRestoresHistory'),
    'edits-model': ('avatar', 'AdmissionAndPaths RollbackComplete NormalCorners WorldFrames ReversibleBasis SavedFitSlider MaterialOwnership '
                    'AtlasReadback PoseModeContract PoseBakeContract'),
    'scene-model': ('pose controls avatar blender-suites', 'RigScope WorkingIsolation ReviewIsolation NoPartialCopy'),
    'preview-model': ('fit blender-suites', 'FailureAtomic PreviewOwner OriginalsRestored SavedFitBound SafeApply QueuedPreview'),
    'fit-model': ('regions pose clearance properties', 'FollowIsolation PoseRoundTrip SafeCommit'),
    'controls-model': ('controls', 'ControlScope'),
    'pose-model': ('pose', 'Diagnosis SourceIntact CopyOwnership CorrectiveResult'),
    'mesh-model': ('geometry blender-suites', 'FaceInventory Partition LiveReferences WorldFrames BoneHierarchy'),
    'rig-model': ('avatar', 'FailureAtomic ChainOrder Protected Weights Attachment PoseSafety Tracking FirstTestRestored'),
    'avatar-model': ('avatar', 'PreviewProtected SourcesIntact RollbackComplete ArchiveChoice ImportDestination IndependentScene '
                                'ReducedCopies NoOverwrite CompleteExport TextureOwnership'),
    'session-model': ('cli', 'RequestScope InspectionReadOnly Recoverable NoRetry NoOverwrite PublishOnlyCommitted StopOnPartial'),
    'backend-model': ('installation', 'NoStaleCapability IndependentFallback'),
    'release-model': ('release host', 'ExactRelease'),
    'update-model': ('updater host', 'AttemptOwnership InstallReadiness ReleaseIdentity RetiredCallbacksIgnored'),
    'restart-model': ('release host', 'OnlyVerifiedCopy NoEarlyDeletion NoPartialActivation NoStagingLeak '
                                     'ChildOnlyClaim ClaimOnce PreserveSuccessor SafeReopen'),
}


# Independent of the Blender runner. Each claim needs a completed case,
# not just a passing group or the expected number of assertions.
CLEARANCE_CASES = {
    'Clearance.contact_conflict': 'check_contact_conflicts',
    'Clearance.edge_reach': 'check_projected_edge_reach',
    'Clearance.translated_separator': 'check_padded_layer_shift',
    'Clearance.shared_corner': 'check_altitude_weighted_votes',
    'Clearance.spread_bound': 'check_lift_gradient',
    'Clearance.shared_step': 'check_short_edge_slack',
    'Clearance.joint_start': 'check_endpoint_relative_shift',
    'Clearance.exit_edge': 'check_exit_margins',
    'Clearance.patch_opposition': 'check_incident_opposition',
    'Clearance.patch_backtrack': 'check_owner_backtracking',
    'Clearance.midpoint_travel': 'check_midpoint_lower_bound',
    'Clearance.taper_edge': 'check_rigid_core_and_taper',
}


# Each group has its own execution receipt. A math-only run must show the
# corresponding missing Blender, property, release or host evidence.
LEAN_EVIDENCE = {
    'geometry': 'Application.partition_preserves_faces ProxyTransfer.aligned_transfer ProxyTransfer.neighbor_bias Safety.guarded_retarget_keeps_deform_weights',
    'pose': 'Review.complementary_pose_masks Review.review_steps_inverse Review.review_wraps_original',
    'controls': 'Application.remove_group_row',
    'fit': 'Application.remaining_rejections Storage.coordinate_range',
    'release': 'Application.archive_bound',
    'avatar': 'Decimation.share_bounds Decimation.exact_budget Decimation.reserved_budget Decimation.account Decimation.accepted_bound',
    'regions': 'Review.opening_verified Review.attachment_range_complete '
               'Clearance.triangle_lower_bound Clearance.contact_transfer Clearance.joint_contact Clearance.corner_slide Clearance.carry_vote '
               + ' '.join(CLEARANCE_CASES) + ' '
               'Clearance.correction_noop Clearance.correction_safe Clearance.correction_minimal Clearance.correction_idempotent Clearance.corridor_infeasible '
               'Clearance.nearest_shift Clearance.balanced_shift Clearance.area_path Clearance.area_floor Fitting.relative_lift Fitting.lift_headroom '
               'Fitting.expansion_band Fitting.bodysuit_lift',
    'properties': 'Fitting.normalized_bounds Fitting.normalized_constant Fitting.follow_bounds',
    'blender-suites': 'Fitting.nearest_order Safety.face_group_name_exact Safety.group_partition_accounting Safety.apply_partial_rollback',
    'host': 'Clearance.axis_pruning Clearance.recenter_distance Fitting.mix_bounds Fitting.smoothing_stable Fitting.falloff_bounds '
            'Fitting.falloff_antitone Fitting.neutral_influence Fitting.additive_offsets Fitting.world_alignment Fitting.displacement_transform '
            'Fitting.material_isometry Fitting.direction_bound Fitting.material_band Fitting.prefit_length Fitting.face_relaxation '
            'Fitting.budget_fraction Fitting.stage_bound',
}


# Claim references are deliberately narrower than the regression groups.
# For example, Group Add does not exercise the Lean theorem about erasure.
_OPERATOR_CLAIMS = {
    'fit': 'preview-model.PreviewOwner preview-model.QueuedPreview fit-model.FollowIsolation fit-model.PoseRoundTrip Fitting.follow_bounds',
    'preview_apply': 'preview-model.SafeApply apply-model.ApplyCommitted apply-model.RollbackBuffersAndRecords '
                     'apply-model.ModifierOwnership Safety.apply_partial_rollback',
    'preview_cancel': 'preview-model.OriginalsRestored apply-model.CorrectOriginalRestored',
    'remove': 'preview-model.SavedFitBound apply-model.CorrectOriginalRestored apply-model.RangeRefusalIsReadOnly Storage.coordinate_range',
    'reset_defaults clear_blockers offset_group_add exclusive_group_add detail_group_add proximity_group_add': 'controls-model.ControlScope',
    'offset_group_remove exclusive_group_remove detail_group_remove proximity_group_remove': 'controls-model.ControlScope Application.remove_group_row',
    'working_copy': 'scene-model.WorkingIsolation scene-model.NoPartialCopy',
    'check_update': 'update-model.RetiredCallbacksIgnored',
    'download_update': 'update-model.AttemptOwnership update-model.ReleaseIdentity',
    'install_restart': 'update-model.InstallReadiness restart-model.OnlyVerifiedCopy restart-model.SafeReopen '
                       'recovery-model.TimerClaimsOwnedNonce recovery-model.RecoveryRequiresExitedMarker '
                       'recovery-model.UntransferredLaunchKeepsScript recovery-model.AbandonedLaunchRecoverable Application.archive_bound',
    'add_adjustment': 'review-model.ScopedSettingsWrite',
    'inspect_fit review_fit': 'review-model.ReadOnlyDiagnosis review-model.ExpiredEvidenceNotUsed',
    'check_placement': 'review-model.ReadOnlyDiagnosis review-model.ExpiredEvidenceNotUsed Review.opening_verified',
    'position_opening': 'review-model.VerifiedEditsMatchReview review-model.FailedEditsRestore Review.opening_verified',
    'touch_up': 'review-model.LiveEditsOwned review-model.TouchUpRecordsEdit review-model.ReversionRestoresHistory',
    'compare_wrap compare_strengths': 'review-model.ReadOnlyDiagnosis review-model.ComparisonsRequireFit',
    'apply_correction': 'review-model.VerifiedEditsMatchReview review-model.ExpiredEvidenceNotUsed review-model.UnverifiedRollbackBlocks',
    'check_attachments': 'review-model.ReadOnlyDiagnosis review-model.SamplingRequiresCurrentReference',
    'check_pose': 'pose-model.Diagnosis pose-model.SourceIntact Review.complementary_pose_masks',
    'corrective': 'pose-model.CopyOwnership pose-model.CorrectiveResult',
    'compare_bindings': 'scene-model.ReviewIsolation Review.review_steps_inverse Review.review_wraps_original',
    'create_binding_copy': 'scene-model.ReviewIsolation scene-model.NoPartialCopy',
    'mesh_split': 'mesh-model.Partition binding-model.ExactSplit binding-model.RefusalIsAtomic Safety.face_group_name_exact Safety.group_partition_accounting',
    'mesh_join': 'mesh-model.FaceInventory mesh-model.Partition Application.partition_preserves_faces',
    'merge_armatures': 'mesh-model.LiveReferences mesh-model.WorldFrames mesh-model.BoneHierarchy binding-model.ReferenceInventory '
                       'binding-model.DeformBindings binding-model.MaskPreservation Safety.guarded_retarget_keeps_deform_weights',
    'armature_display remove_bone_constraints': 'scene-model.RigScope',
    'import_avatar_fbx import_avatar': 'avatar-model.ImportDestination avatar-model.RollbackComplete',
    'import_avatar_zip': 'avatar-model.ArchiveChoice avatar-model.ImportDestination avatar-model.RollbackComplete',
    'export_avatar_fbx': 'avatar-model.NoOverwrite avatar-model.CompleteExport',
    'fix_model translate_avatar': 'avatar-model.IndependentScene avatar-model.SourcesIntact',
    'reduce_avatar': 'avatar-model.ReducedCopies Decimation.exact_budget Decimation.accepted_bound',
    'create_root_bone': 'rig-model.ChainOrder',
    'merge_weights_to_parents reduce_bone_chains remove_zero_weight_bones': 'rig-model.ChainOrder rig-model.Protected rig-model.Weights',
    'attach_mesh_to_bone': 'rig-model.Attachment',
    'create_visemes create_eye_tracking adjust_eyes': 'rig-model.Tracking',
    'test_eye_tracking reset_eye_tracking': 'rig-model.FirstTestRestored',
    'recalculate_normals flip_normals': 'edits-model.NormalCorners',
    'apply_transforms': 'edits-model.WorldFrames',
    'start_pose stop_pose': 'edits-model.PoseModeContract',
    'pose_to_shape_key pose_to_rest': 'edits-model.PoseBakeContract rig-model.PoseSafety',
    'shape_key_to_basis': 'edits-model.ReversibleBasis edits-model.RollbackComplete',
    'fit_to_shape_key': 'edits-model.SavedFitSlider edits-model.RollbackComplete',
    'repair_materials combine_materials': 'edits-model.MaterialOwnership',
    'convert_textures_png': 'avatar-model.TextureOwnership',
    'create_atlas': 'edits-model.AtlasReadback edits-model.RollbackComplete',
}


def _operator_claims():
    claims = {f'{key}.{prop}': (key,) for key, (_, props) in MODEL_EVIDENCE.items() for prop in props.split()}
    claims.update({name: ('lean', group) for group, names in LEAN_EVIDENCE.items() for name in names.split()})
    operators = {}
    for names, refs in _OPERATOR_CLAIMS.items():
        for name in names.split():
            if name in operators or not refs.split() or not set(refs.split()) <= claims.keys():
                raise ValueError(f'Duplicate operator or invalid formal scope: {name}: {refs}')
            operators[name] = {ref: claims[ref] for ref in refs.split()}
    expected = {name for names in OPERATORS.values() for name in names.split()}
    if expected != operators.keys():
        raise ValueError(f'Operator and formal scopes disagree: {sorted(expected ^ operators.keys())}')
    return operators


def check_surface(surface):
    for label, groups in (('operators', OPERATORS), ('settings', SETTINGS)):
        listed = [name for names in groups.values() for name in names.split()]
        actual = surface[label]
        if sorted(listed) != sorted(actual):
            raise ValueError(f'{label}: missing contracts {sorted(set(actual) - set(listed))}, '
                             f'not registered {sorted(set(listed) - set(actual))}. Each entry must occur once.')


def coverage_rows(results):
    def row(names, groups):
        return {
            'contracts': names.split(),
            'groups': list(groups),
            'failed': [key for key in groups if key in results and results[key].status == 'Failed'],
            'not_run': [key for key in groups if key not in results or results[key].status == 'Not run'],
            'with_skips': [key for key in groups if key in results and results[key].skips],
        }

    operators = []
    claims = _operator_claims()
    for groups, names in OPERATORS.items():
        for name in names.split():
            formal = claims[name]
            evidence = dict.fromkeys(('controls', *groups, *(key for keys in formal.values() for key in keys)))
            item = row(name, evidence)
            item['claims'] = list(formal)
            item['returns'] = {script: outcomes for result in results.values() if result.status == 'Passed'
                               for script, outcomes in result.operator_returns.get(name, {}).items()}
            operators.append(item)

    return {
        'Operators': operators,
        'Scene settings': [row(names, dict.fromkeys(('controls', *groups))) for groups, names in SETTINGS.items()],
        'Model properties': [row(names, (model, *groups.split())) for model, (groups, names) in MODEL_EVIDENCE.items()],
        'Lean claims and regression groups': [row(names, ('lean', group)) for group, names in LEAN_EVIDENCE.items()],
    }
