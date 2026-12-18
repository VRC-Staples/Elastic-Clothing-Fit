"""Public effects and their evidence groups. Group results are not per-action execution counts."""

# Keys describe the behavior that the named groups must establish. Keep this
# independent of Blender registration so that new actions require a decision.
OPERATORS = {
    ('fit', 'blender-suites'): 'fit preview_apply preview_cancel remove',
    ('controls',): 'reset_defaults clear_blockers ' + ' '.join(
        f'{kind}_group_{action}' for kind in ('offset', 'exclusive', 'detail', 'proximity') for action in ('add', 'remove')),
    ('updater', 'host', 'controls'): 'check_update download_update',
    ('host', 'blender-suites', 'release'): 'install_restart',
    ('pose',): 'check_pose corrective',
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
    ('regions', 'pose'): 'detail_groups',
    ('fit', 'properties', 'regions'): 'offset_groups preserve_group follow_strength follow_neighbors',
    ('properties', 'host', 'fit'): 'disp_smooth_passes disp_smooth_threshold disp_smooth_min disp_smooth_max',
    ('blender-suites', 'properties'): 'use_proximity_falloff proximity_mode proximity_start proximity_end proximity_curve '
                                     'use_proximity_group_tuning proximity_groups',
    ('blender-suites',): 'use_proxy_hull',
}

# A model and a production test exercise different abstractions. Showing both
# prevents a model-only run from being mistaken for implementation evidence.
MODEL_EVIDENCE = {
    'preview-model': ('fit blender-suites', 'FailureAtomic PreviewOwner OriginalsRestored SavedFitBound SafeApply'),
    'fit-model': ('regions pose clearance properties', 'FollowIsolation PoseRoundTrip SafeCommit'),
    'controls-model': ('controls', 'ControlScope'),
    'pose-model': ('pose', 'Diagnosis SourceIntact CopyOwnership CorrectiveResult'),
    'mesh-model': ('geometry blender-suites', 'FaceInventory Partition LiveReferences WorldFrames BoneHierarchy'),
    'rig-model': ('avatar', 'FailureAtomic ChainOrder Protected Weights Attachment PoseSafety Tracking FirstTestRestored'),
    'avatar-model': ('avatar', 'PreviewProtected SourcesIntact RollbackComplete ArchiveChoice ImportDestination IndependentScene '
                                'ReducedCopies NoOverwrite CompleteExport TextureOwnership'),
    'session-model': ('cli', 'RequestScope Recoverable NoRetry NoOverwrite PublishOnlyCommitted StopOnPartial'),
    'backend-model': ('installation', 'NoStaleCapability IndependentFallback'),
    'release-model': ('release host', 'ExactRelease'),
    'update-model': ('updater host', 'AttemptOwnership InstallReadiness ReleaseIdentity RetiredCallbacksIgnored'),
    'restart-model': ('release host', 'OnlyVerifiedCopy NoEarlyDeletion NoPartialActivation NoStagingLeak'),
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
        missing = [key for key in groups if key not in results or results[key].status != 'Passed']
        skipped = [key for key in groups if key in results and results[key].skips]
        return {'contracts': names.split(), 'groups': list(groups), 'missing_or_failed': missing, 'with_skips': skipped}

    return {
        'Operators': [row(names, dict.fromkeys(('controls', *groups))) for groups, names in OPERATORS.items()],
        'Scene settings': [row(names, dict.fromkeys(('controls', *groups))) for groups, names in SETTINGS.items()],
        'Model properties': [row(names, (model, *groups.split())) for model, (groups, names) in MODEL_EVIDENCE.items()],
    }
