"""Public effects and their evidence groups. Group results are not per-action execution counts."""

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
    'geometry': 'Application.partition_preserves_faces ProxyTransfer.aligned_transfer ProxyTransfer.neighbor_bias',
    'controls': 'Application.remove_group_row',
    'fit': 'Application.remaining_rejections',
    'release': 'Application.archive_bound',
    'avatar': 'Decimation.share_bounds Decimation.exact_budget Decimation.reserved_budget Decimation.account Decimation.accepted_bound',
    'regions': 'Clearance.triangle_lower_bound Clearance.contact_transfer Clearance.joint_contact Clearance.corner_slide Clearance.carry_vote '
               + ' '.join(CLEARANCE_CASES) + ' '
               'Clearance.correction_noop Clearance.correction_safe Clearance.correction_minimal Clearance.correction_idempotent Clearance.corridor_infeasible '
               'Clearance.nearest_shift Clearance.balanced_shift Clearance.area_path Clearance.area_floor Fitting.relative_lift Fitting.lift_headroom '
               'Fitting.expansion_band Fitting.bodysuit_lift',
    'properties': 'Fitting.normalized_bounds Fitting.normalized_constant Fitting.follow_bounds',
    'blender-suites': 'Fitting.nearest_order',
    'host': 'Clearance.axis_pruning Clearance.recenter_distance Fitting.mix_bounds Fitting.smoothing_stable Fitting.falloff_bounds '
            'Fitting.falloff_antitone Fitting.neutral_influence Fitting.additive_offsets Fitting.world_alignment Fitting.displacement_transform '
            'Fitting.material_isometry Fitting.direction_bound Fitting.material_band Fitting.prefit_length Fitting.face_relaxation '
            'Fitting.budget_fraction Fitting.stage_bound',
}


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

    return {
        'Operators': [row(names, dict.fromkeys(('controls', *groups))) for groups, names in OPERATORS.items()],
        'Scene settings': [row(names, dict.fromkeys(('controls', *groups))) for groups, names in SETTINGS.items()],
        'Model properties': [row(names, (model, *groups.split())) for model, (groups, names) in MODEL_EVIDENCE.items()],
        'Lean claims and regression groups': [row(names, ('lean', group)) for group, names in LEAN_EVIDENCE.items()],
    }
