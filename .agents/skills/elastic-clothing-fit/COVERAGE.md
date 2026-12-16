# Verification coverage

The bounded checks enumerate inputs or event orders and call production code. They use standard-library Python and Blender because the contracts depend on real updater state, mesh rows, UVs, and native operators. They do not use a separate implementation of the application as a model.

## Bounded contracts

| Case count | Production code | Property |
| --- | --- | --- |
| 2,304 Prepared fits | `elastic_fit/deformation.py`: `PreparedFit.evaluate`, `_smooth`, `_apply_follow`, `_MathutilsFollow` | Fitted rows get the intended displacement. Frozen rows and inputs stay fixed. Group offsets do not feed Preserve-follow. |
| 625 fit traces | `elastic_fit/operators.py`: Fit, Apply, Cancel, and Remove Fit `poll` and `execute`. `fit_session.py`: `start`, `apply`, `cancel`, `remove`. `preview.py`: Fit Amount callback. | Only legal operations are offered. Apply preserves the unsmoothed Preview. Cancel and Remove Fit restore the immediate pre-Fit coordinates and UVs byte for byte. |
| 18 vertex-order cases | `elastic_fit/saved_fit.py`: `stage_preview`, `PreviewLayout.require`, `_require_order`, `restore_coordinates`. `fit_session.py`: `apply`, `cancel`, `remove`. | Apply, Cancel, and Remove Fit refuse changed vertex order without changing coordinates or UVs, or retiring fit state. |
| 8 material assignments | `elastic_fit/mesh_ops.py`: `EFIT_OT_mesh_split` and `EFIT_OT_mesh_join` | Split produces one mesh per used material. Join preserves the multiset of face coordinates and materials. |
| 16 armature merges | `elastic_fit/armature_ops.py`: `EFIT_OT_merge_armatures.execute` | Merge or reparent preserves a donor child's world transform and retargets its modifier. Bone merge keeps the expected case-insensitive names and hierarchy. |
| 12,870 Update attempt schedules | `elastic_fit/updater.py`: `_UpdateOwner` and readiness readback. `elastic_fit/_release.py`: immutable `_Release`. | A retired attempt cannot publish install readiness. The chosen release and digest stay with the correct download. See [the event model](../update-attempts/SKILL.md). |
| 72 restart handoffs | `elastic_fit/update_handoff.py`: `_stage_verified_archive`, `_run` | Unverified bytes never reach the install callback. The callback receives an exact staged copy. The handoff removes the script, sidecar, and any staged copy passed to the callback. It deletes the download only on success. |
| 24 archive and notes pairs | `tools/deploy.py`: `_build_zip`, `_read_version`. `tools/release_metadata.py`: `verified_archive_notes`, `archive_notes`, `parse_bl_info_tuple`. | Stable ZIPs preserve packaged bytes and omit local markers and bytecode. Notes must match the exact archive digest and minimum Blender version. |
| 512 regression reports | `tools/verify_run_all_json.py`: `verify_payload` and its default suite and count policy from `tools/functional_regression.py` | The report gate refuses an invalid execution receipt even if the report has the right number of suite rows. |

### Exact bounds and assumptions

- Prepared fit: All 24 placements of two fitted, one preserved, and one frozen vertex. Cross Fit Amount `0`, `0.5`, `1` with no or asymmetric Proximity weights, zero or one half-blend smoothing pass, Offset influence `100` or `200`, one or two neighbors, and initial or live evaluation. Use the real mathutils tree and a hand-derived answer for dyadic values. The distances are 1 and 3, with no tie. This matrix does not distinguish rounding boundaries for non-dyadic inputs.
- Fit traces: All length-four sequences over Fit, Fit Amount tick, Apply, Cancel, and Remove Fit. A failed poll is a no-op in the trace, not a direct `execute` call. Every trace starts with fresh concentric 20-face icospheres and one UV layer. Smoothing modifiers and Proximity Falloff are off. Allowed ticks alternate `0.5` and `0.75`. The check observes all operator polls at every prefix, including the end.
- Saved fit rows: All six permutations of three isolated points, crossed with Apply, Cancel, and Remove Fit. Use real BMesh row reordering in Object Mode and inspect visible coordinate and UV buffers. An identity permutation must succeed. These cases do not enumerate mesh swaps, cross-scene bindings, face-corner permutations, or failures after a successful write.
- Geometry tools: All two-material assignments on three edge-sharing quads. Join runs without welding. The face comparison does not cover winding, UVs, or normals. The rig cases cross merge/reparent, root name collision, donor X translation `0` or `2`, and presence of a donor-targeting modifier. Each rig has a two-bone chain. The mesh is parented to the donor, and automatic alignment is off.
- Restart handoff: Sizes `1`, `65,536`, and `65,537` bytes. Use a cap one byte below, equal to, or one byte above the size. Vary digest match, install result, and enable result independently. Use real files and hashing. Replace only Blender's effect calls with local callbacks. The byte fixtures are not valid installable ZIPs. A fail result is not a real Blender install or restart test.
- Archives: Build two stable ZIPs of the same release version in scratch space. Give them different fixture payloads. Check both archives against either digest or an invalid digest, the correct or wrong Blender minimum, and the presence or absence of an extra notes field. Include the current bundled wheel bytes in the inventory comparison. Do not infer native wheel compatibility from ZIP inclusion.
- Regression reports: All combinations of failed setup exit, setup timeout, setup error, a wrong suite name, failed suite exit, suite timeout, a failed check, 239 instead of 240 passing checks, and an inconsistent total. Start from independent names and counts. This matrix does not establish every CLI or workflow configuration.

## Functional coverage and gaps

The reference run passed 685 checks in seven programmatic Blender suites. Fit Pipeline skipped the optional native `pykdtree` backend. The project runner uses source registration, not the installation and screenshot steps in `tests/run_all.py`.

| Area | Evidence and limits |
| --- | --- |
| `elastic_fit/__init__.py`, `_meta.py`, `properties.py`, `panels.py`, `operators.py` | UX Tabs samples RNA registration, defaults, draw conditions, and operator routing. The runner does not drive GUI interactions, Undo/Redo, or the optional MCP server. |
| `elastic_fit/pipeline.py`, `state.py`, `preview.py`, `preview_smoothing.py`, `saved_fit.py` | Fit Pipeline, Proximity, Proxy Hull, and VG Stability sample geometry preparation, distance measurement, UV and group handling, smoothing bakes, save/reopen, and ownership conflicts. The finite trace is not a proof for arbitrary meshes, context changes, or rollback failures. Dress fit quality and performance on representative outfits are not checked. |
| `elastic_fit/mesh_ops.py`, `armature_ops.py` | Mesh Tools and Armature Tools sample additional split modes, welding, alignment, and rig operations. No exhaustive claim for arbitrary weights, modifiers, linked meshes, or rigs. |
| `elastic_fit/updater.py`, `_release.py`, `update_handoff.py`, `tools/mock_update_server.py` | Bounded ownership and staged bytes are separate from release selection, HTTP decoding and retries, or launch and restart. Existing updater tests exist in `tests/test_updater_attempt.py`, `tests/test_updater_release.py`, and `tests/verify_updater.py`. The project runner does not run those suites or a real restart. |
| `elastic_fit/deps.py`, `_wheel_tags.py`, `elastic_fit/wheels/`, `tools/fetch_wheels.py` | The runner tests the mathutils fallback and archive inclusion. It does not fetch, install, or import optional wheels. See `tests/test_fetch_wheels.py` for filename and selection fixtures. The current bundled inventory does not include CPython 3.13 wheels. |
| `tools/deploy.py`, `release_metadata.py`, `stable_release.py`, `.github/workflows/` | The runner checks local stable ZIP packaging and matching notes. Deployment, nightly publication, tag lifecycle, and GitHub asset replacement are not checked here. Local workflow and release tests are separate. |
| `tests/run_all.py`, `tools/functional_regression.py`, `blender_outcome.py`, `verify_run_all_json.py`, `.github/actions/functional-regression/action.yml` | The project runner reuses the suite roster and reads the process results. The receipt matrix tests the release report checker. The GitHub composite action and its subprocess wiring are not executed here. |
| Other project files | The screenshot tool, benchmark scripts, developer marker scripts, local agent CLI, and docs are outside the bounded contracts. No published release or installed profile changes. |

Earlier local investigations reported malformed or compressed HTTP response cleanup, stale Proximity membership, and zero-match wheel refresh behavior. This command does not retest those findings. A passing run does not close them.

## Scratch controls

In a disposable copy of the trusted checkout, make one change per run. Use the listed check group. A valid control fails at the named contract, not because the add-on failed to import. Restore or delete the copy before the production rerun.

| Group | Scratch change | Expected failure |
| --- | --- | --- |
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

All nine project scratch controls failed at their expected contracts. After deleting the scratch copies, the full project command passed. The two updater controls passed the same fail-then-restore procedure when that skill was created.

## Code sync

Base commit: `5a0fec5126c062d2d12375ff736bb78a4d96185a`. The reference run used the working tree, not a clean checkout of that commit. The modified or untracked production files below use SHA-256 with CRLF converted to LF. Other production source starts from the base commit.

| File | SHA-256 |
| --- | --- |
| `elastic_fit/deformation.py` | `fa729db37003234b5773a8b021ca530fd3d0cdd8d57664f81b4b4ef062ff8409` |
| `elastic_fit/deps.py` | `40136a1e6e6fc1aa28f722a597f1ca4762c6709689a166ef724f7084bb766991` |
| `elastic_fit/fit_session.py` | `37e8a66b0ae3af88fd48e91202085bd101f560ac1dff748f9b1016bf0ea0bc4e` |
| `elastic_fit/operators.py` | `4f06242be5d168d420a317952aa3762cefa3e25d5a8a2b3cef72db1d55cd1170` |
| `elastic_fit/pipeline.py` | `1a8e10e9462436c5938758d4aa2127f026925007e8f914ffa81a33ba4f822e4d` |
| `elastic_fit/preview.py` | `603586c40d1c2f404f35f81b3cc1ef3cd3c91f10996df227e13ff35767d9fa3c` |
| `elastic_fit/saved_fit.py` | `a90d816467bc0ef1eb5801b305524a7bad9ef14e386b0af80beb99d880a2bf6d` |
| `elastic_fit/_wheel_tags.py` | `29ad7b9408e12cc1f7108e44de95180e83a39f533a208018ab22f2f223b664d1` |
| `tools/fetch_wheels.py` | `ef264a50a81829984d931a4fd918a9bab2a75bac2340c8db3b7d120c16749ca1` |
