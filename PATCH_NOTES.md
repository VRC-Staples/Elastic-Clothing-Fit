# Patch Notes

## v1.1.0 (release candidate)

Changes since v1.0.6. This candidate is not a stable release. See the [installation guide](README.md#installation) and the [walkthrough](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki) for examples.

**Platform change:** v1.1.0 requires Blender 5.2 or later on Windows x64 or Linux x64. For Blender 3.2 through 5.1, use [Elastic Clothing Fit v1.0.6](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6). If you use macOS, keep your working version.

**Before upgrading:** Finish Preview. Keep the old ZIP, an untouched garment and a separate copy of the applied fit. Remove Fit needs a reference to the original mesh and matching vertex identities. Older files can lack these. See [upgrade and recovery](README.md#upgrade-from-v106).

- Cancel now keeps the previous Saved fit. Use **Recover Preview** after reopening an unfinished Preview. Use **Make Working Copy** to fit the current shape without deleting the original keys.
- In Classic, choose **Manual**, **Long Sleeves** or **Bodysuit** to place fabric before wrapping. Drag a single area, then choose **Show Fit**. **Inspect Fit** also flags self-overlap and optional gap limits.
- Restart stops if changes would be lost. Enabling Elastic Fit no longer starts a separate Blender MCP server. Start that service yourself only if you need it.

### Blender sidebar

- Fit identifies missing meshes and explains when a shared mesh, shape keys or modifiers prevent a preview.
- Preview keeps Apply and Cancel above the live controls, even when you start Fit from search or a script. Advanced Settings stays closed unless you open it.
- Tools groups mesh and rig tasks by purpose and shows the active object. Update shows download progress and warns about unsaved work.

### Avatar tools

- Convert a Saved fit to a shape key. The slider replaces Remove Fit. Zero shows the original and one shows the applied fit.
- Reduce Triangles shares one budget across selected meshes. Smart carries shape key offsets onto reduced copies. ECF hides the originals in the current view layer and in renders.
- Import OBJ, glTF, GLB, VRM geometry, PMX, PMD and reference SMD models, including from ZIP archives.
- Static and failed FBX imports keep the scene frame rate. Existing actions keep their key times.
- Create Texture Atlas remaps selected faces on the first UV map. It respects unused alpha and checks the image memory estimate. FBX export warns about missing texture sources and conflicting embedded filenames.
- Translate avatar names offline or repair a static model in a new scene. Create roots, merge weights, shorten chains, remove unused bones or constraints, and attach an accessory to a bone.
- Create 15 lip-sync keys, set up eye tracking and test or reset the gaze and lids.
- Pose to Rest refuses bones too short for Blender to retain. Apply Transforms checks Bendy Bone adjustments and dependent shape key drivers.

### Fit and Preview

- Classic and full mesh fitting remain the defaults. **Adjust Fit** opens in Preview. **Fit Selected Areas** limits fitting to the groups you list.
- **Start Position** is off by default. Auto can align an upright garment from both sides of a center opening in Classic and Constrained. In Manual, shift along Y or **Add Room** in width, depth or both. Choose the whole garment, an Edit Mode selection or a vertex group. Inspect the result with **Show Starting Position**. Turn it off before applying.
- **Local Adjustments → Add Adjustment** pairs a clothing group with a behavior. You can override suggestions for split edges and separate pieces before confirming.
- In a full Classic fit, **Keep Shape** lets one bow or button move and turn as a unit. Detail Gap targets its vertices, not entire faces.
- **Keep Shape & Attachments** moves separate pieces with nearby fabric in either solver. Mark complete pieces without the supporting fabric. Inspect the contacts on both sides.
- Classic can lift fabric after smoothing. **Reduce Clipping Automatically** keeps opening edges in place and can lift one area even if another stays caught under the body. A manual **Reduce Clipping** group takes priority and limits the lift to marked fabric. Neither guarantees a clear garment.
- **Constrained** checks clearance against a closed body after smoothing and again on Apply Fit. Use **Set Minimum Gap**, **Keep Connected** or **Move Together** for a region, split seam or group that must not turn. A repair can stop rather than fold a triangle or exceed the edge limit.
- Changing **Distance from Body** in Preview wraps the starting garment again. Post Shrinkwrap falloff follows that change. Group spacing uses the current distance, even if Preview started at zero.
- Crease smoothing can give narrow folds on a connected panel extra smoothing without increasing it across separate pieces.
- Fit measures the posed clothing and body together. Exclusive smoothing leaves unselected vertices fixed. Use local, single-user clothing for Fit and Clear Blockers.
- Check Pose and Constrained fitting detect buried faces at shared triangle edges. Max Edge Change includes seam and rigid-group adjustments. Classic refuses to apply rigid details if the body or clothing no longer matches Preview.
- Check Pose accounts for Armature masks. Reset Pose clears Bendy Bone adjustments. Pose conversion and Apply Transforms reject unsupported setups before editing the avatar.
- Both solvers offer Check Pose and Create Corrective Copy under Current Pose. Check Pose reports possible clipping and missing deform weights. The corrective shape key goes on a duplicate.
- Merge Armatures and Reparent Meshes stop if a bone would start moving a previously unbound vertex group. The warning names the mesh, group and bone.
- If you deleted the face during an eye test, select its rig in Object Mode and choose Reset Eye Test.
- Making an independent copy of a fitted garment no longer blocks edits to the original. Linked copies still share mesh data.
- Renaming the clothing object keeps its Preview attached. Switching scenes or replacing the mesh does not transfer the Preview to another object. Loading a file or using Blender Undo or Redo retires the live session.
- Fit prepares the result before showing a Preview. Failed fits clean up temporary proxy objects and meshes. A failed setup does not leave new Saved fit markers behind.
- Apply bakes smoothing on a temporary copy before writing the result to the clothing. If a smoothing modifier is renamed, deleted, or replaced during Preview, Apply and Cancel refuse to modify it. Restore the original modifier or undo back to before Fit.
- Apply refuses to restore UVs if the face-corner order changed. Apply and Cancel also refuse changed vertex order or topology rather than writing to the wrong rows.
- Remove Fit leaves all modifiers intact. Replace Previous recognizes smoothing by name and type. Other non-armature modifiers block Fit even if their names start with `EFit_`.
- Cancel restores the clothing to the start of the current Preview. After Apply, Remove Fit can restore the recorded original coordinates even after saving and reopening the file. It refuses reordered vertices, changed topology, and older Saved fits that lack vertex identities. Fit also refuses to overwrite another object's Saved fit on a shared mesh, even if that object is in another scene.
- Proximity Falloff measures both distance modes in clothing-local units. Inside points receive full falloff weight. Outside gaps retain their measured distance.
- Tune Per Group now updates Preview immediately. After editing spacing or falloff weights, return to Object Mode and adjust a fit slider. Start a new fit for other changes to group membership.
- If a live adjustment fails, Apply stays blocked until Preview updates successfully. You can still cancel the fit if the original mesh and smoothing modifiers are intact.
- Saved fits follow the original mesh across renames, even after Apply. Blender can show an extra mesh user for the Saved fit. A replacement with the same name does not qualify.
- Preview groups rapid sidebar changes to Distance from Body. Apply Fit remains unavailable until Preview updates. Cancel discards the pending change.
- Small falloff ranges now use the distances you entered. Pose checks handle inverted masks and smoothing more consistently.
- Split and rig tools protect unrelated objects and weight bindings. Pose and eye tools stop when an active test or pinned expression would interfere.
- Material edits protect users of shared materials in other scenes. Failed FBX imports clean up partial results.

### Performance and compatibility

- Initial Fit and live Preview share the same calculation. Each Preview reuses its own Preserve-follow neighbor lookup until the effective neighbor count or backend changes. Frozen vertices stay fixed, and per-group offset changes do not feed Preserve-follow.
- The Blender KDTree fallback batches setup and queries. Constrained uses paths along garment edges and marked seams for Preserve-follow.
- Fit uses each fitted point’s own movement when the temporary surface keeps the original points in order. This avoids blending in neighboring movements and skips the proxy surface search. Fitted points still win ties with preserved points.
- Preserve-follow tries the bundled Rust library first, then a compatible `pykdtree` installation and finally Blender's KDTree. The ZIP no longer includes Python 3.10 or 3.11 wheels. The add-on does not uninstall existing packages.

### Updates and releases

- An update download keeps the selected release and SHA-256 checksum even if a recheck finds another release. The **Restart and Install** button stays available for a verified download. Workers from an unregistered add-on cannot offer a late install.
- The restart handoff copies the verified archive to temporary storage, rechecks its size and SHA-256 checksum, and installs from that copy. It refuses a changed or oversized archive. Update downloads remain disabled in background Blender.
- Nightly verification uses the ZIP built for that run. Publishing checks the ZIP against its metadata and includes the SHA-256 checksum and minimum Blender version in the release notes.
- Stable publishing runs separately from the build. The automatic path requires successful CI from a push to `main`. New releases use the full source commit ID. A manual hotfix keeps the existing tag and backs up the replaced asset. Publishing jobs for the same version do not cancel one another mid-update.
- The updater respects Blender's online access setting. Canceling a requested save stops the restart. If Blender cannot save preferences during installation, the update process keeps the downloaded file.
- Publishing checks that the tested commit is still current. Nightly uploads the replacement before retiring the previous ZIP.

### Testing and maintenance

- The [verification groups](.agents/skills/elastic-clothing-fit/COVERAGE.md) include bounded models and mathematical proofs. These cover specific states and rules, not every Blender scene.
- The release checks target Blender 5.2.5 on Windows x64 and Linux x64.
- Installation checks use disposable profiles. The runner rejects a packaged report from another ZIP, platform, Blender version or suite revision.
- CI and nightly share the list of seven required Blender suites. The report check rejects missing suites, failed setup, timeouts, and inconsistent totals. Host CI pins NumPy, and host checks cover updater behavior, release metadata, wheel selection, and workflow commands.
- Expanded regression coverage for Preview and Saved fits, Proximity Falloff, invalid proxy output, mesh and armature tools, and the release ZIP passed between workflow steps.
- Added the [AI tooling policy](AIPOLICY.MD) and [project glossary](GLOSSARY.md).

## v1.0.6

### Bug fixes

- **Crash on certain CATS-imported FBX clothing meshes.** Fitting some imported garments crashed Blender (`EXCEPTION_ACCESS_VIOLATION` inside `C_BVHTree_FromPolygons`) with no Python traceback. The proxy build now runs `Mesh.validate()` after subdivision to repair corrupt geometry, verifies shrinkwrap output (vertex count stability and finite coordinates), preflights all proxy face indices against the vertex count, and wraps both `BVHTree.FromPolygons()` calls in try/except. Invalid geometry now produces a readable operator error instead of crashing Blender. Reproduced on Blender 4.0.2.
- **Nightly update channel: invalid tag format error.** Users on the nightly channel who clicked "Try Again" saw "Error: Invalid tag format" because the tag validation regex (`_SAFE_TAG_RE`) only accepted semver tags like `v1.0.5` and rejected the literal `nightly` tag used by the nightly release channel. The regex now accepts both forms.
- **Preserve-follow crash with pykdtree installed.** When the bundled pykdtree wheel was available, the preserve-follow step crashed with `AttributeError: 'KDTree' object has no attribute 'query'`. The fast path now always constructs a pykdtree `BatchKDTree` when `deps.PYKDTREE_AVAILABLE` is true, and isolates the Blender `mathutils.KDTree` to the fallback path only.

### Upgrade path from nightly to stable

Users currently on a nightly build who hit the "Invalid tag format" error can update cleanly:

1. Uncheck **"Nightly Dev Build"** in the Update tab
2. Click **Try Again**
3. v1.0.6 is offered through the stable channel, downloads and installs automatically
4. Re-enable **"Nightly Dev Build"** if desired — the fixed tag validation handles future nightly updates correctly

### Internal improvements

**CI pipeline**

- CI now runs the full functional regression suite (7 suites, 240+ checks) against a three-version Blender matrix (3.6, 4.2, 5.1) on every pull request and push to non-`dev` branches. Previously CI ran only ruff and pytest with no Blender.
- Stable release workflow expanded to the same three-version Blender matrix. Builds are validated against all supported Blender versions before a release artifact is published.
- Nightly workflow refactored into a matrix verification job and a dedicated publish job. Each matrix leg now uploads a JSON artifact on failure for post-mortem inspection.

**Testing infrastructure**

- `run_all.py` gained a `--programmatic` mode. In this mode suites run without a Blender GUI session and produce a structured JSON report. Five suites converted: `fit_pipeline`, `vg_stability`, `suite_proximity`, `suite_armature_tools`, and `suite_proxy_hull`.
- Added `tools/verify_run_all_json.py` -- a CLI tool and pytest suite that validates the `run_all` JSON output against a contract (expected suite count, minimum check count). Used by CI to catch silent suite failures.
- `test_workflow_cicd_contract.py` and `test_deploy_tool.py` added to cover workflow structure and deploy tool behavior in pytest.

**Code quality**

- Added `pyproject.toml` with ruff configuration. All 22 pre-existing lint warnings resolved.

---

## v1.0.5

### 3-tab panel layout

The sidebar panel has been reorganized into three tabs:

- **Fit** - Fitting workflow (the default). Includes a toggle for Exclusive Vertex Group mode.
- **Tools** - Mesh and armature utilities (new)
- **Update** - Update checker (previously at the bottom of every tab)

Exclusive Vertex Group Fit is no longer a separate tab. It is now a toggle button inside the Fit tab that switches between Full Mesh Fit and Exclusive mode. The separate Exclusive tab has been removed.

Tab switching is disabled while a preview is active. The fit mode resets to Full after Apply or Cancel.

### Tools tab

The new Tools tab provides mesh and armature utilities independent of the fitting workflow:

- **Armature Display** — toggle display settings for selected armatures
- **Merge Armatures** — combine two armatures into one, merging their bone hierarchies
- **Mesh Split** — separate a mesh by loose parts, material, or vertex group
- **Mesh Join** — join multiple mesh objects into one, with optional merge-by-distance

### Hull Fit

A new **Hull Fit** toggle under Fit Settings. When enabled, the pipeline builds a convex-hull proxy of the body before fitting. The convex hull fills concave regions (crotch, inner thigh, armpits) so clothing conforms to the body center instead of being pulled toward individual limbs. Disabled by default — enable it for garments that dip into concave areas.

### Symmetrize removed

The Symmetrize post-fit option has been removed. It was rarely useful and added complexity to the finalize step. Symmetry can still be achieved using Blender's native Mesh > Symmetrize operator after applying the fit.

### Nightly update channel

A new **Use Nightly Channel** toggle appears in the Update tab when Developer Mode is enabled in add-on preferences. When active, the auto-updater checks for and installs nightly development builds instead of stable releases. Nightly builds include a date stamp and commit hash in the version display.

### Advanced Settings consolidated

All settings are now under a single **Advanced Settings** collapse toggle. Previously, Fit Settings was pinned above a separate Advanced box. Now everything is one level deep under the toggle, making the panel easier to scan.

Within Advanced Settings, Fit Settings, Shape Preservation, and Preserve Group are promoted to top-level collapsible sections. The section structure matches the workflow order: settings → shape → preserve → smoothing → offset → reset.

### Section consolidation

- **Proximity Falloff controls** moved inline into the **Shape Preservation** section. Enabling the toggle expands the mode, start, end, and curve controls directly beneath it. The separate Proximity Falloff section has been removed.
- **Post-Laplacian controls** moved inline into the **Displacement Smoothing** section. Enabling the toggle expands the factor and iteration sliders directly beneath it. These controls were previously in the Post-Fit section.
- **"Misc" renamed to "Reset & Cleanup".** The section that holds Reset Defaults and Clear Blockers is now labelled clearly. Tooltip added to Reset Defaults.
- Several nested boxes and sub-boxes have been consolidated throughout, reducing visual indentation.

### Proximity Falloff

A new system that scales the fit effect based on how close each clothing vertex is to the body surface. Vertices close to the body receive the full displacement; vertices already far away receive less (or none at all). Useful for loose garments where only parts of the mesh need to conform.

- Enable with the **Use Proximity Falloff** toggle in the **Shape Preservation** section
- **Mode** - `Pre-Fit` measures distances before fitting (based on how the clothing sits before the fit runs); `Post Shrinkwrap` uses the post-shrinkwrap result
- **Start** / **End** - distance range in meters over which the falloff ramps from full effect to none
- **Curve** - shape of the falloff ramp: Linear, Smooth, Sharp, or Root
- All four sliders update live during preview

#### Tune Per Group

Enable **Tune Per Group** to assign each vertex group its own independent proximity settings:

- Add vertex groups to the proximity group list, each with its own Mode, Start, End, and Curve
- Vertices not covered by any listed group continue to receive full proximity weight (weight 1.0)
- Useful when different parts of a garment need different falloff behaviour — tight panels near the body can use a narrow band while loose fabric higher up uses a wide band or no falloff at all

### UI polish

- **Onboarding hint.** When neither body nor clothing mesh is selected, the mesh picker area shows a short hint: "Pick your avatar body, then the clothing item to fit." The hint disappears as soon as the user starts selecting.
- **Duplicate mesh alert.** If the same mesh is selected for both body and clothing, a red alert box appears immediately in the mesh picker section. The Fit button stays greyed out until different objects are selected.
- **Remove Fit conditional state.** The Remove Fit button is now greyed out when no fit data is stored for the current clothing mesh. Previously it was always enabled even when there was nothing to remove.

### Bug fixes

- **Preserve-follow KDTree cache type with pykdtree fast path.** When the bundled pykdtree wheel is available, the preserve-follow step now always uses a pykdtree `BatchKDTree` in the fast path and isolates the Blender `mathutils.KDTree` to the fallback path. A previous version could cache a mathutils KDTree under `state._efit_cache['kd_follow']` before the fast path ran, causing a crash (`AttributeError: 'KDTree' object has no attribute 'query'`) on some installs.
- **Vertex group selection stability.** All group name pickers (Preserve Group, Offset Fine Tuning, Exclusive Groups, Proximity Groups) now store the group name as a string rather than an integer index. Previously, adding, removing, or reordering vertex groups on the clothing mesh could silently remap a saved selection to a different group. String storage eliminates this index-drift entirely.
- **Inside-body vertices with Proximity Falloff.** Vertices that penetrate the body mesh now always receive full proximity weight regardless of falloff curve settings. Previously, BVHTree returned a positive distance for inside-body vertices, placing them inside the falloff band and assigning them a reduced or zero weight — leaving them at their original penetrating position instead of being pulled out by the shrinkwrap displacement.
- **Objects not in the active View Layer.** Fit Clothing now validates that both the body and clothing are in the active View Layer before running. Previously, if either object belonged to an excluded collection, Blender raised a `RuntimeError` with no actionable message.
- **Poll guards on Reset Defaults and group Add operators.** Reset Defaults, Add Offset Group, and Add Proximity Group are now greyed out while a preview is active to prevent mid-preview state mutation.

### Auto-updater hardening

- **Download size cap.** The JSON metadata fetch and zip download are now capped at fixed byte limits. Oversized responses are rejected rather than consumed unboundedly.
- **Tag name validation.** Release tag names are validated against a strict pattern before any further processing. Malformed tags are rejected before URL construction.
- **SHA-256 required.** A missing SHA-256 in the release notes is now a blocking error. Downloads without a verifiable checksum are refused.
- **Proper response cleanup.** HTTP response objects are now explicitly closed via `contextlib.closing` even when an exception occurs mid-read.
- **Thread-safe state writes.** Multi-key state updates are batched inside a single lock acquisition to prevent torn reads by the panel draw thread.

### Performance improvements

The fitting pipeline and live preview have been overhauled to eliminate unnecessary work on every slider drag.

- **Bulk vertex I/O.** Vertex positions and UV coordinates are now read and written using Blender's `foreach_get` / `foreach_set` APIs, which perform the full buffer copy in a single C-level call. Previously each vertex was read or written through the Python-to-C bridge individually.
- **Median calculation.** The adaptive smoothing passes compute the median gradient using `np.median()` (numpy's introselect, O(n)) instead of sorting the full array each pass (O(n log n)). The improvement is most noticeable at high smooth pass counts on large meshes.
- **Neighbor average accumulation.** Inside each smoothing pass, the per-vertex neighbor average is now computed as three plain float additions instead of allocating a `mathutils.Vector` object per vertex. This eliminates several hundred thousand object allocations per fit at Final quality.
- **Edge adjacency build.** The edge adjacency table is now built using a numpy bulk read + boolean mask, skipping the Python loop over all edges for the fitness check.
- **Vertex group queries.** All vertex group weight lookups that previously used `vg.weight(vi)` with `try/except RuntimeError` (Blender's only API for checking group membership) have been replaced with iteration over `v.groups`. The previous pattern constructed a Python exception object for every vertex not in a group; the new pattern has no exception overhead.
- **Body vertex buffer.** The body mesh vertex list passed to `BVHTree.FromPolygons` no longer creates a full `.copy()` of every vertex position. The BVH reads the positions directly.
- **Conditional position snapshot.** The per-fitted-vertex position snapshot taken before offset fine-tuning is now skipped entirely when there are no offset groups and no preserve group. This avoids a full mesh traversal on the common case.
- **Panel blocker detection cached.** `_has_blockers` (which checks for shape keys and incompatible modifiers) is now cached between frames in `state.py`. Blender calls the panel's `draw()` method up to 60 times per second; without the cache this ran a full modifier iteration on every frame. The cache key is `(object_name, modifier_count, shape_key_count)` and clears automatically on any change.
- **KDTree and fitted-set reuse.** The preserve-follow KDTree and fitted vertex set are built once per fit and reused across all preview updates, eliminating redundant rebuilds on every slider drag.
- **pykdtree acceleration.** The add-on bundles a pre-built pykdtree wheel (`elastic_fit/wheels/`). On first install, `elastic_fit/deps.py` installs the wheel into Blender's user scripts path if pykdtree is not already available. When pykdtree loads successfully, all KDTree operations use it via a `BatchKDTree` alias, reducing preserve-follow query time from ~60–130 ms to ~1–2 ms on typical meshes. A `PYKDTREE_AVAILABLE` flag in `deps.py` lets pipeline code fall back to `mathutils.KDTree` gracefully if installation failed.
- **Numpy pipeline optimisations.** Per-edge norm computation, proximity weight accumulation, and the falloff curve dispatch are now vectorised numpy operations. The displacement smoothing loop uses a double-buffer ping-pong to eliminate per-pass array allocations.

---

## v1.0.4

### In-panel update checker

The add-on now checks for updates automatically when loaded. A status indicator appears at the bottom of the panel showing whether you are up to date or if a newer version is available. If an update is found, you can download it and install it without leaving Blender. Blender restarts automatically and applies the update on the next launch.

- Update check runs in the background on load, no manual action needed
- Download progress is shown live in the panel as a percentage
- Installation is handled by a one-shot startup script that runs on the next Blender launch and removes itself when done
- When a download is ready, the panel shows options to save the current file before restarting and reopen it automatically after the update installs
- A developer testing mode is available under **Edit > Preferences > Add-ons** for testing the update pipeline with a local zip file

### Exclusive Vertex Group Fit mode

A new fit mode that limits fitting to only the vertex groups you specify, leaving all other vertices untouched. Useful for clothing where only part of the mesh needs to conform to the body, such as a waistband or collar.

- Switch from **Full Mesh Fit** to **Exclusive Vertex Group Fit** using the toggle at the top of the panel
- Add vertex groups to the **Groups to Fit** list under Advanced Settings
- Each group has its own **Influence** slider (0-1000%), allowing offset to be tuned per group the same way Offset Fine Tuning works in Full Mesh Fit mode
- Vertices outside the listed groups are frozen in place and do not follow nearby fitted areas
- Fit mode resets to Full Mesh Fit after Apply or Cancel

### Precision stepping for numeric fields

Arrow increments for the following fields have been reduced to 0.01 for finer control:

- Fit Amount
- Gradient Threshold
- Min Smooth Blend
- Max Smooth Blend

### Sidebar tab renamed

The sidebar tab now reads **.Staples. ECF** instead of the full add-on name.

### Code reorganized into a package

The add-on has been split from a single file into a proper Blender package with one focused module per area of responsibility. This has no effect on how the add-on works, but makes the code much easier to read and maintain.

- `state.py` - shared globals, constants, and utility functions
- `preview.py` - live preview engine and property update callbacks
- `properties.py` - all user-facing settings
- `operators.py` - all operators (fit, apply, cancel, remove, etc.)
- `panels.py` - the sidebar panel

### Bug fixes

- **Remove Fit after Apply.** Remove Fit now correctly restores the mesh to its pre-fit state after a fit has been applied. Previously, applying a fit discarded the stored original positions, leaving Remove Fit with nothing to restore.
- **Exclusive Vertex Group Fit with no groups.** The **Fit Clothing** button now greys out when Exclusive Vertex Group Fit mode is active and no valid groups are configured in the Groups to Fit list. Hovering the button shows a message explaining what to add. Previously the fit would run silently and move no vertices.
- **Exclusive Vertex Group Fit influence not applied on first fit.** Group influence sliders in Exclusive Vertex Group Fit mode now take effect immediately when fitting. Previously the adjustments were only applied after moving a slider to trigger a preview refresh; fitting and applying without touching any slider produced a result with all influence values treated as 100%.
- **Auto-update restart on Windows.** The new Blender instance spawned during an update now correctly survives the current process exiting on Windows. Previously, the child process could be terminated when the parent quit because it inherited the parent job object. Process detachment flags are now applied on Windows so the new instance starts independently. No change on macOS or Linux.

### Additional UX improvements

- The three repeated "not available in preview mode" labels in Advanced Settings have been replaced with a single note shown once at the top of the section when a preview is active.
- The **Replace Previous** checkbox and **Reset Defaults** button are now on the same row at the bottom of Advanced Settings, reducing visual clutter.
- The **Offset Fine Tuning** list now shows column headers ("Vertex Group" and "Influence") when entries are present.
- Vertex group dropdowns (**Preserve Group** and **Offset Fine Tuning** group selector) now list groups in reverse creation order, so the most recently added group appears at the top.
- Default values for **Fit Amount** and **Offset** have been adjusted to 0.67 and 0.005 respectively, based on typical use.

---

## v1.0.3

### Follow Neighbors limit increased to 64

The **Follow Neighbors** slider under Advanced Settings now goes up to 64 (previously capped at 32).

Follow Neighbors controls how many nearby fitted vertices each preserved vertex samples when calculating where to move. Raising the cap is useful for large preserve groups or coarser clothing meshes where 32 neighbors was not enough to produce a smooth blend at the boundary.

### Preserve Group no longer affected by Offset Fine Tuning

Offset Fine Tuning adjustments now only move the fitted vertices they are assigned to. Previously, nearby preserved vertices would pick up these adjustments indirectly through the follow step, causing the preserve group to shift when it should not. Preserved vertices now always follow the base shrinkwrap displacement only, regardless of any offset fine-tuning applied to nearby fitted regions.

### UX improvements

- All property tooltips have been rewritten in plain language. Descriptions now explain what a setting does and when to change it, rather than describing the underlying algorithm.
- Buttons now grey out automatically when they cannot run. For example, **Fit Clothing** is disabled while a preview is active, and **Remove Fit** is disabled when no clothing is selected. This replaces error popups with visual feedback.
- The **Advanced Settings** section was renamed from "Show Advanced Adjustments" for clarity.
- Status messages in the Info bar are now cleaner and easier to read.

---

## v1.0.1

### Preserve Group + Offset Fine Tuning interaction

Preserved vertices that are near fitted vertices affected by an **Offset Fine Tuning** group now follow the offset-adjusted positions of those vertices, rather than only following the base shrinkwrap displacement.

Previously, offset fine-tuning was applied to fitted vertices *after* the preserve-follow step ran. This meant preserved vertices would follow the fitted mesh as if no offset adjustment had been made, then the offset would be applied to fitted vertices separately, creating a subtle mismatch at the boundary between preserved and fitted regions.

Now offset fine-tuning is applied to fitted vertices *before* the follow step. When the follow step reads the current positions of nearby fitted vertices to work out how far to pull each preserved vertex, those positions already include the offset contribution. The preserved vertices themselves are never directly pushed by the offset; the adjustment reaches them indirectly through the follow mechanism, the same way the base shrinkwrap displacement does.

**Note:** This behavior was revised in v1.0.3. Preserved vertices no longer follow offset-adjusted positions, as this caused unintended movement when the preserve group and offset fine-tuning group did not share vertices.

---

## v1.0.0

Initial release.

- Proxy-based fitting with automatic subdivision
- Live preview mode with real-time slider updates
- UV preservation
- Preserve group with nearest-neighbor displacement follow
- Adaptive displacement smoothing
- Corrective smooth and Laplacian smooth as live preview modifiers
- Per-vertex-group offset fine-tuning (0-1000%)
- Symmetrize post-fit option
- Clear Blockers operator for shape keys and unapplied modifiers
- Reset Defaults operator
