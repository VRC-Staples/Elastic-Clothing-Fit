# Verification coverage

Choose a `--check` group by the user action or risk. Pair each model with checks that call production code. A model can satisfy its rules and still omit a real transition.

## Feature map

| User action or risk | Groups | Evidence and limits |
| --- | --- | --- |
| Adjust fit, follow, regional gap or detail | `fit-model`, `fit`, `regions`, `clearance` | Two scalar rows, unit follow, two poses, a plane and a translated accessory. No rotation, arbitrary contact or float guarantees. |
| Reset, clear blockers and undo | `controls-model`, `controls` | Two settings rows, a distinct active body, one garment and shared mesh refusal. Undo and Redo retire Preview ownership. |
| Diagnose pose and create a corrective | `pose-model`, `pose` | One triangle, three rows and signed unit responses. Treats evaluated errors and final contact as inputs. |
| Split, join and merge rigs | `mesh-model`, `geometry` | Three quads, two materials and two chains. One transformed axis, not arbitrary Blender matrices. |
| Edit weights, bake a pose or test eyes | `rig-model`, `avatar` | Separate four-bone, two-mesh and paired-eye cases. No mixed workflows or partial Edit Mode failures. |
| Import, copy, reduce or export | `avatar-model`, `avatar`, `decimation` | Two archive choices, two panels, two textures and file conflicts. Assumes cleanup succeeds. Does not verify parsers or disk atomicity. |
| Chain commands and publish a working copy | `session-model`, local `verify --check cli` when available | Two targets and one competing file claim. Checks Preview isolation, rollback and terminal errors. No live editor or network. |
| Register native geometry | `backend-model`, `properties`, `installation` | Two registrations. Manifest, ABI and capability outcomes are inputs, not proofs of Rust or the loader. |
| Accept a regression report and archive | `release-model`, `release` | Two suites, three required checks and two builds of one version. No actual GitHub publication. |
| Fit, adjust, Apply, Cancel, Remove Fit | `preview-model`, `fit`, `blender-suites` | `tests/tla/FitLifecycle.tla` tracks pre-command buffers, Preview ownership, staged writes, rollback, row order, shared meshes and replacement modifiers. TLC explores repeated commands with one object, two scenes and two equal-size meshes. No new Fit over a detached Preview. It models coordinates as tokens, not UVs, Blender callbacks or partial modifier removal. |
| Discover, download, unregister and restart | `update-model`, `updater`, `release` | `tests/tla/UpdateOwnership.tla` checks ownership, readiness, release identity and late callbacks across two registrations. Three releases include two nightly digests with one tag. Lock operations are atomic. Verification success is an input. No HTTP, actual restart or guarantees of eventual completion. |
| Transfer displacement, change smoothing or falloff | `lean`, `properties`, `fit`, `geometry`, `blender-suites` | `tests/lean/ProxyTransfer.lean` covers aligned rows and neighbor bias. `tests/lean/Fitting.lean` covers positive weighted means, bounded smoothing, four monotone falloffs, active group offsets, affine maps and squared-distance order. It assumes exact arithmetic, selected rows and an exact transform solution. The runner checks named results with warnings as errors. It permits only `propext`, `Classical.choice` and `Quot.sound` in their dependencies. |
| Preserve-follow, overlapping offsets and repeated slider edits | `properties`, `fit` | `tools/check_fit_properties.py` calls `PreparedFit` and the native Rust library. Hypothesis generates up to 500 examples per property. Independent references use a remaining-distance ramp, a two-point smoothing solution, exhaustive lattice distances and scalar inverse-distance means. Ties allow any valid row order here. These are samples, not a proof about float32. |
| Inspect a fitted garment | `quality`, `regions` | Sample a 5 mm torso gap at vertices, edge centers and face centers. Measure folds, seams, layer spacing and a 2 mm strap. Move a bow support by 6 mm and check both loops. These samples do not prove continuous clearance. Timing and traced allocations are observations, not gates. |
| Split or join meshes, merge armatures | `geometry`, `blender-suites` | The cases below call Blender operators. Additional surface cases exercise the same transforms as the affine model. |
| Edit groups, reset settings, clear blockers, Undo and Redo | `controls`, `blender-suites` | `check_application.py` covers row removal, mesh group survival, reset with tab changes, shape keys, armatures, smoothing and Preview retirement. `tests/lean/Application.lean` proves row shifts, face multiplicity after partition and the archive size rule. |
| Choose an update and restart | `properties`, `host`, `restart-model`, `release` | Stable and nightly version changes, fingerprints and Blender minimums. `RestartHandoff.tla` allows two-chunk replacements before, during and after staging, a third oversized chunk, and failures. It assumes private staging and abstracts byte identity, not actual hashing. |
| Install, disable and upgrade | `installation` | Check the installed Rust library, avatar skinning and packed textures. Missing, corrupt and incompatible builds without wheels must fall back to Blender. Use disposable profiles only. |
| Ship a ZIP | `release`, `host`, `blender-suites` | Full local runs check source and installed suites. The Linux proof job reuses the installed report after validating its archive SHA-256, Blender version, suite fingerprint, setup, names, counts, completion, skip reasons and exits. Check all four full targets on Windows and Linux. Blender 3.2.0 gets deployment, controls and fit checks only. |

## Bounded contracts

| Case count | Production code | Property |
| --- | --- | --- |
| 37 application cases | `elastic_fit/operators.py`, `elastic_fit/__init__.py` | Five removal indices for each of four lists, six mode and tab combinations, nine blocker cases, Undo and Redo on one Preview. |
| 2,304 Prepared fits | `elastic_fit/deformation.py`: `PreparedFit.evaluate`, `_smooth`, `_apply_follow`, `_MathutilsFollow` | Fitted rows get the intended displacement. Frozen rows and inputs stay fixed. Group offsets do not feed Preserve-follow. |
| 625 fit traces | `elastic_fit/operators.py`: Fit, Apply, Cancel, and Remove Fit `poll` and `execute`. `fit_session.py`: `start`, `apply`, `cancel`, `remove`. `preview.py`: Fit Amount callback. | Only legal operations are offered. Apply preserves the unsmoothed Preview. Cancel and Remove Fit restore the immediate pre-Fit coordinates and UVs byte for byte. |
| 18 vertex-order cases | `elastic_fit/saved_fit.py`: `stage_preview`, `PreviewLayout.require`, `_require_order`, `restore_coordinates`. `fit_session.py`: `apply`, `cancel`, `remove`. | Apply, Cancel, and Remove Fit refuse changed vertex order without changing coordinates or UVs, or retiring fit state. |
| 8 material assignments | `elastic_fit/mesh_ops.py`: `EFIT_OT_mesh_split` and `EFIT_OT_mesh_join` | Split produces one mesh per used material. Join preserves the multiset of face coordinates and materials. |
| 32 armature merges | `elastic_fit/armature_ops.py`: `EFIT_OT_merge_armatures.execute` | Merge or reparent preserves a donor child's world transform and retargets its modifier. Bone merge keeps the expected case-insensitive names and hierarchy. |
| 6 surface frames and 3 collapsed faces | `elastic_fit/pipeline.py`: `_build_body_bvh`, `_measure_body_surface`, `_proxy_displacements` | A known gap in world space converts to clothing units. Reflected bodies keep their outward direction. Coincident rows on a collapsed face receive their own movement. |
| 12,870 Update attempt schedules | `elastic_fit/updater.py`: `_UpdateOwner` and readiness readback. `elastic_fit/_release.py`: immutable `_Release`. | A retired attempt cannot publish install readiness. The chosen release and digest stay with the correct download. See [the event model](../update-attempts/SKILL.md). |
| 144 restart handoffs | `elastic_fit/update_handoff.py`: `_stage_verified_archive`, `_run` | Unverified bytes never reach the install callback. The callback receives an exact staged copy. The handoff removes the script, sidecar, and any staged copy passed to the callback. It deletes the download only after installation, enablement and preference saving succeed. |
| 24 archive and notes pairs | `tools/deploy.py`: `_build_zip`, `_read_version`. `tools/release_metadata.py`: `verified_archive_notes`, `archive_notes`, `parse_bl_info_tuple`. | Stable ZIPs preserve packaged bytes and omit local markers and bytecode. Notes must match the exact archive digest and minimum Blender version. |
| 2,048 regression reports | `tools/verify_run_all_json.py`: `verify_payload` and its default suite and count policy from `tools/functional_regression.py` | The gate also rejects missing completion markers and unexplained later skips. Compare 648 smaller report cases against TLC separately. |

### Exact bounds and assumptions

- Prepared fit: All 24 placements of two fitted, one preserved, and one frozen vertex. Cross Fit Amount `0`, `0.5`, `1` with no or asymmetric Proximity weights, zero or one half-blend smoothing pass, Offset influence `100` or `200`, one or two neighbors, and initial or live evaluation. Use the real mathutils tree and a hand-derived answer for dyadic values. The distances are 1 and 3, with no tie. This matrix does not distinguish rounding boundaries for non-dyadic inputs.
- Fit traces: All length-four sequences over Fit, Fit Amount tick, Apply, Cancel, and Remove Fit. A failed poll is a no-op in the trace, not a direct `execute` call. Every trace starts with fresh concentric 20-face icospheres and one UV layer. Smoothing modifiers and Proximity Falloff are off. Allowed ticks alternate `0.5` and `0.75`. The check observes all operator polls at every prefix, including the end.
- Saved fit rows: All six permutations of three isolated points, crossed with Apply, Cancel, and Remove Fit. Use real BMesh row reordering in Object Mode and inspect visible coordinate and UV buffers. An identity permutation must succeed. These cases do not enumerate mesh swaps, cross-scene bindings, face-corner permutations, or failures after a successful write.
- Geometry tools: All two-material assignments on three edge-sharing quads. Check winding and UVs, not custom normals. The functional suites also test both sides of the weld threshold. The rig cases cross merge/reparent, root name collision, donor X translation `0` or `2`, X reflection and a donor-targeting modifier. Each rig has a two-bone chain. The mesh is parented to the donor, and automatic alignment is off. Frame and collapsed-face checks use scales `1/256`, `1` and `256`.
- Restart handoff: Sizes `1`, `65,536`, and `65,537` bytes. Use a cap one byte below, equal to, or one byte above the size. Vary digest match, install result, and enable result independently. Use real files and hashing. Replace only Blender's effect calls with local callbacks. The byte fixtures are not valid installable ZIPs. A fail result is not a real Blender install or restart test.
- Archives: Build two stable ZIPs of the same release version in scratch space. Give them different fixture payloads. Check both archives against either digest or an invalid digest, the correct or wrong Blender minimum, and the presence or absence of an extra notes field. Include the current bundled wheel bytes in the inventory comparison. Do not infer native wheel compatibility from ZIP inclusion.
- Regression reports: Cross failed setup exit, setup timeout, setup error, wrong suite name, failed suite exit, suite timeout, a failed check, 239 instead of 240 passing checks, inconsistent total, incomplete execution and a blank later skip. Start from independent names and counts. This matrix does not establish every CLI or workflow configuration.

## Functional coverage and gaps

Read the current report for the seven programmatic Blender suites and any skips. The offline profile disables optional backend discovery. The separate generated tests require the compiled Rust library.

| Area | Evidence and limits |
| --- | --- |
| `elastic_fit/__init__.py`, `_meta.py`, `properties.py`, `panels.py`, `operators.py` | UX Tabs samples RNA registration, defaults, draw conditions and operator routing. The controls group uses background history checkpoints. It does not drive GUI clicks or start the optional MCP server. |
| `elastic_fit/pipeline.py`, `state.py`, `preview.py`, `preview_smoothing.py`, `saved_fit.py` | Fit Pipeline, Proximity, Proxy Hull, and VG Stability sample geometry preparation, distance measurement, UV and group handling, smoothing bakes, save/reopen, and ownership conflicts. The finite trace is not a proof for arbitrary meshes, context changes, or rollback failures. Dress fit quality and performance on representative outfits are not checked. |
| `elastic_fit/mesh_ops.py`, `armature_ops.py` | Mesh Tools and Armature Tools sample additional split modes, welding, alignment, and rig operations. No exhaustive claim for arbitrary weights, modifiers, linked meshes, or rigs. |
| `elastic_fit/updater.py`, `_release.py`, `update_handoff.py` | Host tests include `test_updater_attempt.py` and `test_updater_release.py`. They control the transport and process boundary. The runner never launches a real update or restart. |
| `elastic_fit/deps.py`, `_native_tree.py`, `elastic_fit/wheels/` | Full source runs use the host library and test the Blender fallback. Standalone `blender-suites` uses only the fallback unless given `--native-dir`. Generated cases exercise Rust directly. CI runs `tools/check_native.py` separately for parity with the reference wheel. |
| `tools/deploy.py`, `release_metadata.py`, `stable_release.py`, `.github/workflows/` | Host tests cover packaging, metadata, release decisions and workflow contracts. No GitHub publication, asset replacement or live tag changes. |
| `tests/run_all.py`, `tools/functional_regression.py`, `blender_outcome.py`, `verify_run_all_json.py`, `.github/actions/functional-regression/action.yml` | The project runner reuses the suite roster and reads the process results. The receipt matrix tests the release report checker. The GitHub composite action and its subprocess wiring are not executed here. |
| Other project files | The screenshot tool, benchmark scripts, developer marker scripts, local agent CLI, and docs are outside the bounded contracts. No published release or installed profile changes. |

## Scratch controls

In a disposable copy of the trusted checkout, make one change per run. Use the listed check group. A valid control fails at the named contract, not because the add-on failed to import. Restore or delete the copy before the production rerun.

| Group | Scratch change | Expected failure |
| --- | --- | --- |
| `fit-model` | Add the group offset to the preserved row. | `FollowIsolation` |
| `controls-model` | Clear blockers on a shared mesh. | `ControlScope` |
| `pose-model` | Ignore blocked final faces at publication. | `CorrectiveResult` |
| `mesh-model` | Drop the donor modifier target instead of redirecting it. | `LiveReferences` |
| `rig-model` | Replace the saved eye value on a second test. | `FirstTestRestored` |
| `avatar-model` | Link reduced copies only to the root collection. | `ReducedCopies` |
| `session-model` | Remove the file claim guard at commit. | `NoOverwrite` |
| `backend-model` | Discard native contact if the pool fails. | `IndependentFallback` |
| `release-model` | Skip the digest comparison. | `ExactRelease` |
| `restart-model` | In `Install`, use the source file instead of the staged copy. | `OnlyVerifiedCopy` reports an unchecked replacement. |
| `preview-model` | Remove the scene comparison from `Editable`. | `PreviewOwner` reports a cross-scene command. |
| `update-model` | In `Complete`, use `owner.offer` for the archive release instead of `worker.release`. | `ReleaseIdentity` reports the wrong download binding. |
| `lean` | Replace the proof of `neutral_influence` with `by sorry`. | Lean rejects the incomplete proof. |
| `properties` | Ignore the second offset group in `PreparedFit.evaluate`. | Hypothesis shrinks an overlapping group counterexample in `preview`. |
| `quality` | Set the shrinkwrap modifier offset to zero. | Clearance error exceeds 0.5 mm. |
| `fit` | In `PreparedFit.evaluate`, pass `coordinates[self.fitted_array]` instead of `fitted_positions` to `_apply_follow`. | Offset influence moves a preserved vertex even at zero Fit Amount. |
| `fit` | In `fit_session._write_originals`, omit the coordinate write. | Cancel does not restore the pre-Fit bytes. |
| `fit` | In `saved_fit._require_order`, skip the rejection for wrong row order. | Apply accepts a changed isolated-point order. |
| `geometry` | In the `BY_MATERIAL` branch of `EFIT_OT_mesh_split.execute`, separate by `LOOSE` instead. | Material labels `(0, 0, 1)` produce one mesh instead of two. |
| `geometry` | In the bone-merge branch of `EFIT_OT_merge_armatures.execute`, clear the child modifier target instead of rebinding to the base. | The child modifier no longer targets the base armature. |
| `release` | In `verify_payload`, replace `required = required_suite_names or []` with `required = []`. | A report with the wrong suite and the right count passes the gate. |
| `release` | In `deploy._build_zip`, stop excluding `_dev_mode`. | The stable archive includes the local marker. |
| `release` | In `verified_archive_notes`, return the computed notes without comparing with the supplied file. | An archive accepts mismatched notes. |
| `release` | In `_stage_verified_archive`, remove the digest comparison. | The install callback receives wrong-digest bytes. |
| `updater` | Follow the [Update attempt skill](../update-attempts/SKILL.md) for its two controls. | A retired attempt publishes readiness or a ZIP takes the wrong release binding. |

When a covered function changes, compare its behavior with the stated bounds. Run the relevant control in isolation and the unmodified group afterward. A matching case count alone does not establish coverage.
