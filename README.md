# Elastic Clothing Fit

[![CI](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml/badge.svg)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml)
[![Nightly Dev Build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml/badge.svg?branch=dev)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml)
[![Latest Release](https://img.shields.io/github/v/release/VRC-Staples/Elastic-Clothing-Fit?label=release)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest)
[![Blender](https://img.shields.io/badge/Blender-3.2%2B-orange?logo=blender&logoColor=white)](https://www.blender.org/)
[![License: GPL v3](https://img.shields.io/badge/license-GPL%20v3-blue)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/WyDmWdThXM)

Fit a clothing mesh to a body in Blender. Adjust the fit in Preview before you apply it.

This guide covers the **v1.1.0 release candidate**, not the [latest stable release](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest). Use stable for normal work. The [nightly build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/nightly) changes over time. It can show the same version number without all the controls below. Compare the date and commit on **Update** with the build you installed.

A **video tutorial** is available on the [Jinxxy product page](https://jinxxy.com/Staples3D/uvtcA).

| What do you want to do? | Start here |
| --- | --- |
| Fit a garment for the first time | [Install the add-on](#installation), then [try Classic](#fitting-clothing). |
| Keep bows or buttons from flattening | [Mark each rigid detail](#keep-a-multipart-detail-in-shape) in Classic. |
| Keep rings attached to straps | [Mark the rings together](#keep-separate-pieces-attached) in Classic or Constrained. |
| Lift a small patch without changing the rest of the fit | [Mark the clipping area](#check-and-correct-clipping) in Classic. |
| Recover an earlier shape | [Compare Cancel and Remove Fit](#restore-or-cancel-a-fit) before starting another Preview. |
| Fix clipping at a seam or joint | [Use Constrained or make a corrective copy](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit). |
| Save a fit as a slider or prepare an avatar for export | [Follow the Tools walkthrough](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Avatar-Tools). |
| Find a change or trace it in the code | Read the [patch notes](PATCH_NOTES.md) or the [developer wiki](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki). |

See the [AI tooling policy](AIPOLICY.MD) for this project's use of AI tools.

## Features

- **Fit workflow.** Select a body and clothing, then click **Fit Clothing (Preview)**. Use **Adjust Fit** for the whole garment or **Local Adjustments** for specific areas.
- **Two fit modes.** Full Mesh Fit fits the entire clothing mesh. Exclusive Vertex Group Fit (EVGF) fits only the vertex groups you specify, leaving the rest of the mesh untouched.
- **Live Preview.** Adjust the fit before applying it. The Preview stays with the scene, clothing object, and mesh that started it, even if you rename the object.
- **UV preservation.** With **Preserve UVs** on, **Apply** restores the recorded UVs. If the face-corner order changed, **Apply** refuses rather than restoring UVs to the wrong corners.
- **Preserve Original Shape.** Skip the direct fit on a group of vertices and let them follow nearby fabric.
- **Proximity Falloff.** Scale the fit effect by how close each clothing vertex is to the body. Vertices far from the body receive less (or no) displacement. Supports per-vertex-group overrides with independent Mode, Start, End, and Curve settings per group.
- **Crease smoothing.** On a continuous panel, ECF gives narrow folds extra smoothing where the fabric can move outward. If the fitted area spans separate pieces, ECF uses the original smoothing to avoid pulling their edges apart. Set **Smooth Passes** to zero to turn off crease smoothing.
- **Solver choice.** Classic is the default. Constrained checks the gap between the clothing and a closed body after smoothing and again on Apply.
- **Live smoothing.** A full Classic fit can use live modifiers. Start Position, rigid details, attachments, clipping correction, selected areas and Constrained use a temporary copy instead.
- **Adjust Spacing.** Change the target distance for one area without moving the whole garment.
- **Hull Fit.** Optional convex-hull proxy of the body fills concave regions (crotch, inner thigh, armpits) so clothing conforms to the body center instead of being pulled toward individual limbs.
- **Preserve-follow performance.** Live adjustments reuse the neighbor lookup for the current Preview. A change to the effective neighbor count or search backend rebuilds the lookup. The add-on tries Rust first, then `pykdtree`, then Blender's KDTree.
- **Safe restoration.** **Cancel** restores the coordinates from the start of the current Preview. **Remove Fit** restores a matching Saved fit after Apply, even after reopening the file. See [restore or cancel a fit](#restore-or-cancel-a-fit) for the limits.
- **Reset Defaults.** Reset fit settings outside Preview. Review the remaining group rows and their values before fitting again. This does not undo a fit.
- **Update checker.** With online access, the add-on checks for updates when Blender enables it outside background mode. It compares the download and the installation copy against the release's SHA-256 checksum. See [update the add-on](#update-the-add-on).
- **Mesh and avatar tools.** Split or join meshes, merge armatures, repair a rig, create expressions, reduce triangles, pack textures or export an FBX.

## Installation

Use Windows x64 or Linux x64. The full release checks target Blender 3.6.23, 4.2.19, 5.1.0 and 5.2.5 on both platforms. Blender 3.2.0 is the minimum. Its checks cover deployment, controls and the fit lifecycle. Type vertex group names in 3.2. Search suggestions require Blender 3.3 or later. The package no longer supports macOS.

If you use v1.0.6, [save a recovery copy before upgrading](#upgrade-from-v106).

1. Download the `ElasticClothingFit-v…zip` asset from [Stable](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest) or use the candidate ZIP supplied for review. Do not extract it or use GitHub's source ZIP.
2. Compare its SHA-256 with `SHA256:` in the matching release notes or the checksum supplied with the candidate. Use `Get-FileHash .\filename.zip` in PowerShell or `sha256sum filename.zip` on Linux. Substitute the downloaded filename. If the values differ, do not install it.
3. In Blender, open **Edit → Preferences → Add-ons**. Open the menu at the top right and choose **Install from Disk**. In older versions, click **Install** instead.
4. Select the ZIP. Enable **.Staples. Elastic Clothing Fit** in the add-on list.
5. In the 3D Viewport, press `N` and open **.Staples. ECF → Update**. Make sure that the ECF and Blender versions match your intended setup.

The release ZIP includes native Preserve-follow libraries for both platforms. You do not need to install Rust. If the native library cannot load, the add-on can still use `pykdtree` during the transition. The bundled Python wheels are deprecated. Leave existing installations in place because other add-ons can use them.

### Upgrade from v1.0.6

Finish or cancel Preview in the old version. Save the applied result and keep a separate pre-fit file. Keep the working add-on ZIP too. Without a reference to the original mesh, an older Saved fit might not offer **Remove Fit**. Installing the candidate does not rebuild missing mesh or vertex identities.

Use a separate Blender profile for a candidate or nightly. For a manual upgrade, install the replacement ZIP from **Add-ons** and restart Blender before editing. Open a copy of the file first. Review **Body**, **Clothing**, group names and weights, **Adjust Fit** and the modifier stack. Older files can retain their own values.

To go back, use the previous add-on and the untouched file together. Do not rely on an older version to interpret a newer Saved fit. Changing the update channel does not install an older version.

## Usage

### Panel layout

The panel has three tabs in the sidebar:

- **Fit** - Fitting workflow (default). Includes a toggle for Exclusive Vertex Group mode.
- **Tools** - Mesh, armature and avatar utilities
- **Update** - Update checker

During Preview, the garment name, **Apply Fit** and **Cancel** replace the tabs and object pickers. Finish or cancel the fit to get them back.

### Fitting Clothing

1. Save a separate working copy. In Object Mode, choose two different visible meshes under **Body** and **Clothing**. Use local, single-user clothing. If you need its shape keys, do not use **Clear Blockers**. It deletes them.
2. Click **Fit Clothing (Preview)**. If the button is unavailable, follow the message above it.
3. Under **Adjust Fit**, change **Fit Amount** for movement, **Distance from Body** for the wrap target and **Smoothing** for the silhouette. At zero Fit Amount, local spacing, smoothing and gap corrections can still move fabric.
4. Orbit around the garment. Click **Apply Fit** to keep the result or **Cancel** to restore the starting shape. If only one area needs work, cancel and add a local adjustment before trying again.

**Advanced Settings** contains the solver, proxy resolution, UV preservation, hull fit, extra smoothing and cleanup. Choose the solver and proxy options before Preview.

If the whole garment sits too far forward or back, try **Start Position** before a full mesh fit. **Auto** compares front and back surfaces at matching heights. Use it on upright meshes that already line up in width, height and scale. For open panels or an uneven cut, use **Manual** and enter a signed **Shift Y** along the world Y axis. Neither option rotates or resizes the garment.

With **Classic**, Auto checks the initial fit against the body. If the proposed shift increases the number of intersecting triangles, the deepest inward vertex distance or the sum of inward distances, ECF tries half the shift. If that also fails, Preview shows a zero shift. This can take up to three fits.

With **Constrained**, Auto can use matching sections on both sides of a center opening. If the centered fit fails a geometry check, ECF can try one other shift. It chooses the smallest shift that leaves the requested gap at the sampled sections. If the sections disagree, it balances the largest front and back shortfalls. ECF still checks the fitted mesh against the body and the edge limit. **Manual** always uses your distance.

In Preview, turn on **Show Starting Position** to see only the shift. Turn it off to inspect the fit before applying. Check both sides, especially near openings and after changing sliders. The initial check uses nearby face normals to estimate depth. It does not guarantee a clip-free result. **Cancel** restores the unshifted mesh. Start Position returns to **Off** after Apply or Cancel.

### Local Adjustments

In Edit Mode, select the area on the clothing and assign it to a vertex group. Back in Object Mode, open **Local Adjustments → Add Adjustment** and pick that group. ECF may suggest a behavior for matching vertex pairs or small separate pieces near fabric. It checks geometry, not names. Review the choice, change it if needed, then confirm. No fit runs until you start Preview.

| What you want | Behavior | Availability |
| --- | --- | --- |
| More or less room in one area | Adjust Spacing | Full mesh |
| Lift fabric where the body pokes through | Reduce Clipping | Classic, full mesh |
| An area that follows its neighbors instead of wrapping directly | Preserve Original Shape | Full mesh |
| Several parts that keep their shape as a single unit | Keep Shape | Classic, full mesh |
| Separate pieces that each move with nearby fabric | Keep Shape & Attachments | Full mesh |
| Less pull on loose fabric | Reduce Fit by Distance | Both solvers |
| A group that moves without rotating | Move Together | Constrained |
| Split edges that stay together | Keep Connected | Constrained |
| A different minimum distance in one area | Set Minimum Gap | Constrained |

For example, a bow with separate loops can look like several fasteners to ECF. If the pieces must move as one bow, change the suggestion to **Keep Shape** before confirming.

Adjust the values during Preview. Cancel to change groups. **Adjust Spacing**, **Keep Shape** and **Reduce Fit by Distance** accept multiple rows. The other behaviors each use one group. To replace one, edit or clear its existing field. Removing a row does not delete the vertices. Switching solvers pauses incompatible adjustments rather than deleting them.

### Check and correct clipping

**Classic** is the default. Before a full fit, open **Local Adjustments** and turn on **Reduce Clipping Automatically**. No vertex group is required. ECF looks for contact after smoothing and spreads the lift along connected fabric. This correction keeps the edges of openings in place. It cannot close a cutout or fix a misaligned sleeve.

For manual control, mark the spot and some surrounding fabric in one clothing vertex group. Choose **Local Adjustments → Add Adjustment → Reduce Clipping**. Leave **Fit Selected Areas** off. The whole garment still fits, but only marked fabric gets the extra lift. This group takes priority over automatic correction. Clear it to see the automatic toggle again.

In Preview, adjust **Target Gap** and **Max Edge Change**. These values also control **Minimum Gap** and **Max Edge Change** in Constrained. If ECF reports no safe improvement, cancel and try a wider group. Compare the result with the same fit without correction.

Both corrections skip preserved areas, rigid details and their attachment points. The manual correction also skips unmarked vertices. If a short edge stretches too far or a triangle flips, ECF reduces the lift. If no safe step improves the fit, ECF keeps the uncorrected result.

ECF checks each lift for new overlaps between fabric triangles that share no vertices. It also checks whether a clear corner moves inside the body. If either happens on the first lift, ECF holds the affected corners still and retries elsewhere in the group. Existing overlaps can remain.

If you mark an opening manually, ECF also tries to restore the original edge length and bends around the rim. Only marked fabric can move. ECF keeps the previous correction if this step detects new crossings with the body or another layer.

If the body still pokes through, ECF checks inside the fabric faces, even when their corners are clear. It tries to lift nearby fabric along connected edges without moving the rim again. If a lift creates a new crossing, ECF holds those faces still and retries within the same edge limit.

Inspect both sides on the original body before you apply. Nearby face normals can give misleading results on open bodies. The target gap is not a guarantee. If a sleeve misses the arm, align the sleeve before you adjust the gap.

For a required minimum gap, choose **Advanced Settings → Constrained** before fitting. Use a single-user garment and a closed body with outward normals. Put both meshes in their fitting pose. Do not use intersecting body shells.

- **Minimum Gap** sets a world-space floor, even at zero Fit Amount. **Distance from Body** still sets the wrap target.
- **Set Minimum Gap** assigns a different minimum to one vertex group. Boundary triangles use the larger minimum.
- **Keep Connected** keeps split seams together. Include both vertices at each matching position. Preserved areas follow along edges and these stitches, not across nearby disconnected layers.
- **Move Together** translates one group. **Max Edge Change** limits the combined effect of edge alignment, rigid motion and gap repair relative to the smoothed garment in its current pose.

To keep a fold from flattening, Constrained spreads sharp corrections along the fabric. This can lift nearby fabric above the minimum gap. Separate layers do not follow one another just because they touch. Mark connections with **Keep Connected** or **Keep Shape & Attachments** before fitting.

If the first repair stalls, Constrained tries to spread the correction farther along the fabric. It keeps the same gap and edge limits. For a wider repair, a two-sided opening match or an alternate Auto shift, ECF rejects new crossings between triangles that share no vertices. Inspect folds and layers in Preview. This extra test does not cover all fits, existing crossings, other garments or motion between poses.

Preview uses the body at the start of Fit. On rigged clothing, ECF corrects the posed mesh and checks that the rig can reproduce the change. If a seam opens in that pose, match the weights on both sides. Apply checks the evaluated triangles again. If a repair fails, adjust the gap or cancel and change the starting fit. The test can reject close triangles conservatively.

During Preview, change **Minimum Gap** under **Adjust Fit** or **Region Gap** under **Local Adjustments → Constrained Adjustments**.

Outside Preview, choose **Advanced Settings → Constrained** in Object or Pose Mode. **Check Pose** reports possible body contact, insufficient gaps and, where applicable, missing deform weights in the current pose. Both pose tools use the global **Minimum Gap**, not **Region Gap**.

**Create Corrective Copy** adds a relative shape key to a duplicate. It can preserve **Keep Shape & Attachments** contacts on a full mesh fit. Only Armature modifiers can be active on the clothing. Keep existing relative keys and turn off **Show Only Shape Key**. Compare the duplicate at zero and one. Choose the duplicate as **Clothing** to check it. Test other poses separately.

### Restore or cancel a fit

Save a copy before starting another fit. A new Preview replaces the earlier Saved fit. **Cancel** restores the coordinates from the start of this Preview and discards its Saved fit. For example, if you apply a loose fit, try a tighter fit and cancel, you get the loose fit back. **Remove Fit** can no longer take you back to the untouched garment.

After **Apply Fit**, use **Remove Fit** in Object Mode to return to the saved starting coordinates. Do this before another Preview if you want to start over. Removal also overwrites later edits to vertex positions. It needs the original local mesh without shape keys, with matching topology and vertex order.

You can rename the clothing object or its mesh, even after Apply. A replacement with the old name is not the original. A Saved fit keeps a reference to the mesh, so Blender can show one extra mesh user. Do not make a new mesh copy just to lower that count. If recovery data is missing, use your pre-fit file.

Loading a file, Undo and Redo end the live Preview. They do not run **Cancel**. After reopening, select the original garment under **Clothing** to look for **Remove Fit**. The old Preview sliders cannot resume.

**Remove Fit** leaves all modifiers in place. If you saved during Preview, inspect the smoothing modifiers after reopening the file. **Replace Previous** removes only smoothing modifiers with a matching Elastic Fit name and type when a new Preview starts. Other non-armature modifiers block Fit, even if their names start with `EFit_`. Review them before using **Clear Blockers**, which deletes them and all shape keys.

If you renamed a Preview smoothing modifier, restore its original name before applying or canceling. A new modifier with the same name does not count as the original. If you cannot restore the original modifier or mesh order, undo back to before Fit.

Use local, single-user clothing. If you create a linked duplicate during Preview, cancel before you make the clothing mesh single-user. Fit, live changes, Apply and Clear Blockers refuse shared clothing. Cancel restores the original coordinates on the shared mesh.

Fit uses the current pose of the clothing and body. It uses existing bone weights on rigged clothing. It does not create weights or copy them from the body. Use fixed bone weights and single-segment deform bones. Disable bone envelopes and envelope multiplication. Exclusive smoothing keeps unselected vertices in place.

### If Preview stops

- After dragging **Distance from Body**, wait for the new distance to appear in Preview. ECF can combine rapid sidebar changes. **Apply Fit** waits for the result. **Cancel** discards pending changes.
- **Apply Fit** unavailable: turn off **Show Starting Position**. Return to the original scene and view layer. In Object Mode, correct the rejected setting. The garment can still show the last valid fit, not the requested change.
- A repair fails: restore the fitting pose. If a frozen panel already clips, cancel and adjust the starting placement or the selected groups. Do not assume that a larger gap will help.
- Both exits unavailable: do not replace the mesh or create a lookalike modifier. If the original layout or modifier cannot be restored, undo back to before Fit or reopen the backup.

See [troubleshooting](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Troubleshooting) for more recovery examples.

### Fit Mode

On the **Fit** tab, open **Local Adjustments** to choose the scope:

- **Full Mesh Fit** (default) fits the entire clothing mesh. Use **Preserve Original Shape** to skip direct fitting on one area.
- **Exclusive Vertex Group Fit** - only the vertex groups you list are fitted. Everything else on the mesh stays exactly where it is, with no follow blending needed.

The mode resets to Full Mesh Fit after Apply or Cancel.

#### Using Exclusive Vertex Group Fit

EVGF is useful when you want to fit specific panels or regions of a garment without touching the rest of the mesh at all.

1. Turn **Start Position** off. In **Local Adjustments**, enable **Fit Selected Areas**. The group list appears above the Preview button.
2. Click **Add Group** in the **Groups to Fit** list
3. Select a vertex group from the clothing mesh
4. Set **Influence** for each group. At full vertex weight, 0% subtracts the current offset, 100% leaves it unchanged and 200% adds it. This [adjustment](#offset-fine-tuning) does not set the final distance.
5. Add as many groups as needed; only vertices in those groups will be moved

Vertices outside the listed groups are completely frozen and are never touched by the fit.

### Keep separate pieces attached

For example, to keep fasteners on a jacket or rings on straps:

1. Align the fabric with the pieces first. In Edit Mode, deselect everything. Hover over each piece and press `L` to select its linked vertices. If this also selects the fabric, the piece is not separate.
2. Assign the pieces to **one** group. Leave out the fabric and other protected areas.
3. Return to Object Mode. With **Fit Selected Areas** off, use **Add Adjustment → Keep Shape & Attachments**.
4. Preview and check each contact from multiple angles. Nearby vertices move with the piece and the effect fades along the fabric. ECF cannot tell whether a nearby layer was meant to touch the piece.

Both solvers preserve existing contacts, not missing connections. This does not weld loose ends. In Constrained, **Max Edge Change** limits subsequent repairs.

### Keep a multipart detail in shape

Use **Classic** and a full mesh fit. Select all parts that should move as one unit, such as the knot, loops and tails of one bow. Leave out the supporting fabric. Assign one group per unit and choose **Keep Shape** for each. Do not reuse vertices from other protected areas.

The group follows the nearest fitted fabric vertex and can turn without flattening. In Preview, raise **Detail Gap** if the piece clips or lower it if it floats. The gap targets vertices even at zero Fit Amount. Check faces, surrounding garments and other poses separately.

### Preserve Original Shape

Choose this behavior for an area such as a waistband. The group skips direct wrapping. Adjust **Follow Strength** to blend in motion from nearby fitted vertices. At zero the area stays in place. Local spacing changes do not directly move preserved vertices.

### Proximity Falloff

Proximity Falloff scales the fit effect based on how far each clothing vertex is from the body surface. Vertices close to the body receive the full displacement. Vertices already far away receive less (or none at all). This is useful for loose garments where only the parts near the body need to conform.

1. Open **Local Adjustments → Proximity Falloff**.
2. Enable **Proximity Falloff**
3. Set **Start** and **End** distances in clothing-local units. With End above Start, vertices at or below Start get full effect and vertices at or above End get no effect. The selected curve controls the transition.
4. Choose a **Curve** shape: Linear, Smooth, Sharp, or Root
5. Choose a **Mode**:
   - **Pre-Fit** - distances are measured before the fit runs (based on the original clothing position)
   - **Post Shrinkwrap** (default). Measure from the positions after the shrinkwrap step.

**Mode**, **Start Distance**, **End Distance** and **Curve** update during Preview. Changing **Distance from Body** wraps the garment again from its starting placement against the original target. **Post Shrinkwrap** uses the new distance. **Pre-Fit** keeps the starting distance. Cancel and fit again if you change the body or pose.

#### Tune Per Group

Enable **Tune Per Group** to assign each vertex group its own independent proximity settings:

1. Before Preview, choose **Add Adjustment** and select the clothing group.
2. Choose **Reduce Fit by Distance**. This turns on **Proximity Falloff** and **Tune Per Group**, replacing global falloff.
3. Set the **Mode**, **Start**, **End**, and **Curve** for that group independently
4. Add groups as needed. If a vertex belongs to more than one listed group, the last matching entry wins.
5. Vertices outside the listed groups receive full proximity weight (1.0).

Finish Preview before changing the group list. After editing spacing or falloff weights, return to Object Mode and adjust a fit slider. Start a new fit for changes to other group assignments.

### Post-Fit Options

These options can be set before fitting or adjusted during preview, and are finalized when you click **Apply**:

- **Smoothing.** Keeps the clothing closer to its original silhouette. Change the strength and passes under **Adjust Fit**.
- **Laplacian Smooth.** An extra smoothing pass to clean up small surface irregularities. Can be toggled on/off and tuned live during preview.

### Tools Tab

Finish or cancel Preview before you use the **Tools** tab. Save a copy of your Blender file before you edit an avatar.
The active object appears below the import and export buttons. Expand a task under **Mesh and avatar** or **Rig and expressions**. Tools use the active object, your selection or their own pickers, not the Body and Clothing fields on Fit.

- **Armature Display.** Set the active armature's display style and **In Front** setting.
- **Merge Armatures.** Pick the rig to keep under **Base** and the donor under **To Merge**. **Align Before Merge** needs two matching bone names, including a shared root. Otherwise Blender can skip alignment and still merge. **Merge Bones** keeps matching Base bones and removes the donor rig. Turn it off to reparent only the donor's child meshes and keep both rigs.
- **Mesh Split** — separate a mesh object into multiple objects by loose parts, material, or vertex group
- **Mesh Join** — join multiple mesh objects into a single object, with optional merge-by-distance

#### Save a fit as a slider

1. Fit the garment and click **Apply Fit**.
2. Select the fitted clothing in Object Mode.
3. Choose **Tools → Saved Fit to Shape Key** and enter a name.
4. Open **Object Data Properties → Shape Keys**. Set the new key to 0 for the original or 1 for the applied fit.

The slider replaces **Remove Fit**. The mesh must be local, single-user and free of shape keys. Keep a copy without keys if you plan to fit again.

#### Reduce triangles

Select the meshes that share a triangle budget and choose **Reduce Triangles**. The budget includes protected meshes but excludes modifier results. Enter a target or choose a legacy preset: Good (70,000), Excellent (32,000) or Quest (5,000). These presets are not current platform limits.

| Method | What happens to shape keys |
| --- | --- |
| Smart | Keeps keys and interpolates their offsets as edges collapse. Test the expressions after reduction. |
| Safe | Skips meshes with any keys other than Basis. |
| Half | Skips meshes with three or more keys besides Basis. Reduced copies lose their keys. |
| Full | Removes keys from reduced copies. |
| Custom | Skips named meshes and meshes with any listed key. Reduced copies lose their keys. Use comma-separated names. |

**Protect motion** favors joints and localized changes in expressions. **Protect finger groups** locks points with weights in recognized finger groups. **Weld matching duplicates** merges coincident points only when their weights and retained offsets match.

The target covers all selected meshes. If protected fingers prevent one mesh from shrinking, another mesh may lose more triangles. ECF keeps each copy in the original collections, selects it and hides its original in the current view layer and in renders. Other view layers keep the original visible where it was visible before. Undo restores the originals. If protection prevents reduction, raise the target or reduce protection. Convert a Saved fit to a key before reduction and choose Smart to keep it.

#### Prepare an avatar

**Import Avatar Model** accepts OBJ, glTF, GLB, VRM, PMX, PMD and Source reference SMD files. Keep textures and other referenced files in the model folder or its subfolders. Use **Import Avatar ZIP** for a bundle of these files. If it contains several models, enter the exact path, such as `outfit/body.obj`. ZIP imports pack the textures. Use **Import FBX** separately for FBX files.

- VRM uses the glTF mesh and rig, not VRM runtime settings. MMD import reads rest bones, weights and vertex expressions. It approximates SDEF and QDEF with linear skinning and does not simulate physics.
- Use a version 1 reference SMD, not an animation. ECF converts inches to meters and imports the skeleton, skin, normals, UVs and material slots. Assign the textures in Blender.
- **Translate Avatar** opens a new scene with translated copies of the rig and its meshes, or of the selected unrigged meshes. Choose a category, or translate all names. The offline Japanese vocabulary leaves unknown words alone. Use **Name Map** for exact replacements, such as `{"髪飾り":"Hair Pin"}`. Bone names and their matching weight groups change together.
- **Fix Model** creates a new scene from a static rig and its meshes at rest. Review the options for humanoid parenting, hips, weights, unused bones, shading and joining meshes. The copy excludes constraints and physics. Check the result in Pose Mode before export. The original scene remains available in Blender's scene selector.

#### Edit bones and weights

Select a rig or a bound mesh. Use a neutral, unanimated rig for hierarchy changes. Enter bone names separated by commas or select the bones in Pose Mode.

- **Create Root Bone** groups siblings under a new nondeforming parent.
- **Merge Weights to Parents** deletes the chosen bones and transfers weights to surviving parents. **Reduce Bone Chains** keeps each named start, removes a percentage along its chain and stops before a fork.
- **Remove Zero-Weight Bones** checks the bound meshes and keeps weighted bones, their parents and referenced controls. **Remove Bone Constraints** affects **all** bones if the list is blank.
- **Attach Mesh to Bone** binds an unparented accessory to one deforming bone at full weight. Position it at rest in Object Mode. Use a mesh without modifiers, constraints, object animation or physics. Select the mesh, Shift-select the rig last, then choose the mesh and bone in the dialog.

#### Make expressions

Select the face mesh in Object Mode. Keep the original keys and choose unused output names by renaming any existing `vrc.*` targets first.

1. **Create Visemes** blends the A, OH and CH mouth shapes into 15 `vrc.v_*` lip-sync keys. Adjust **Intensity** to scale them.
2. **Create Eye Tracking** can add movement, blinking or both. For movement, choose the head and two weighted eye bones on a neutral rig. The new `LeftEye` and `RightEye` bones take over deformation. For blinking, choose four lid shapes. Choose Basis for a neutral lid.
3. **Test Eyes** adjusts gaze, iris height and lid values. **Reset Eye Test** restores the starting values. To move the pivots, reset the test and adjust the eye movement speed. A speed of 0 uses the weighted centers and 1 uses the original eye pivots.

#### Export and cleanup

- In **Import FBX**, choose **Avatar** to skip animation and keep the scene frame rate. Choose **Animated Avatar** to import motion. The older importer can change the scene rate. ECF corrects fractional frame timing only on the actions it imports.
- Select the meshes and armature, then choose **Export FBX**. Use a new filename. The export keeps shape keys and omits animation, extra leaf bones and unapplied mesh modifiers. Relative texture links need files on disk. Enable **Embed Textures** for packed images such as an atlas. Give different embedded images distinct filenames, even across folders. For a library-relative image, pack it in the source library or use an absolute path before embedding.
- Recalculate normals on closed meshes. Flip normals to reverse the selected meshes. Apply transforms to a static rig and its meshes or to all models. Resolve modifiers other than Armature first.
- Start or stop a pose with **Reset Pose** off to keep the bone transforms. Reset also clears Bendy Bone adjustments. Save a pose to a key, then reset the pose before you raise the key. Otherwise the rig can apply the same deformation twice. Pose conversion does not support rig constraints, drivers or Armature stacks that use **Multi Modifier**.
- Apply a pose as the rest pose on a local, single-user rig without animation or constraints. Each bound mesh needs one enabled Armature modifier first in the stack. ECF rejects unsupported bindings rather than discard expressions.
- Select an active relative shape key other than Basis. **Shape Key to Basis** uses its current value, or full strength if it is zero. Set the new **- Reverted** key to 1 to see the old shape.
- Repair simple Principled materials on copies. Select **Keep** for Alpha to leave transparency unchanged. Combine equivalent materials or convert textures to new PNG files. PNG clips values outside 0 to 1. Undo does not delete exported files.
- Create an atlas on the active mesh. Choose static Principled colors or direct base color textures with optional alpha from the same image. ECF packs a PNG and remaps the chosen faces on the first UV map. It keeps distinct shader settings in separate material slots. Bake complex shaders separately first.
  If the estimated image buffers exceed 1 GiB, use smaller textures or atlas fewer materials at a time.

### Offset Fine Tuning

In a full fit, change the wrap distance for part of the garment. In Exclusive mode, use **Influence** in **Groups to Fit** instead.

1. Open **Local Adjustments**.
2. Click **Add Adjustment** and select a clothing vertex group.
3. Choose **Adjust Spacing** and confirm.
4. Set the **Influence** slider (0-1000%):
   - **100%** - No change from the base offset (neutral)
   - **0%** - Subtract the current offset at full group weight
   - **200%** - Add the current offset at full group weight
   - Lower weights scale the adjustment. Overlapping groups add their adjustments. Smoothing, Fit Amount and minimum clearance can change the final gap.
5. Add as many groups as needed; click the minus button on an entry to remove it

Influence sliders update during Preview. End the Preview before adding or removing entries or changing which vertex group an entry uses.

**Preserve Original Shape** follows the base displacement, not the local spacing adjustment.

## Slider Reference

| Slider | Default | Description |
|--------|---------|-------------|
| Solver | Classic | Choose Constrained for gap checks on a closed body |
| Fit Selected Areas | Off | Fit the whole garment |
| Start Position | Off | Optional front-to-back shift for a full fit |
| Shift Y | 0 | Signed shift along world Y in Manual mode |
| Reduce Clipping Automatically | Off | Try to lift interior fabric after smoothing in a full Classic fit |
| Fit Amount | 0.67 | How far clothing moves toward the body |
| Distance from Body | 0.005 | Wrap target before smoothing and corrections |
| Detail Gap | 0.0005 | Target at the vertices of one Classic rigid detail |
| Minimum Gap / Target Gap | 0.001 | World-space minimum for Constrained and the pose tools, or a target for Classic clipping correction |
| Region Gap | 0.003 | Local minimum for Set Minimum Gap in Constrained |
| Max Edge Change | 20% | Edge length change limit for clipping correction and Constrained repair, not for the initial wrap |
| Proxy Resolution | 300,000 | Resolution of the internal fitting mesh |
| Preserve UVs | On | Keep UVs unchanged after fitting |
| Hull Fit | Off | Build a convex-hull proxy to fill concave body regions |
| Smoothing | 0.75 | Shape correction strength |
| Smoothing Passes | 10 | How many shape correction passes to apply |
| Follow Strength | 1.0 | How closely preserved vertices follow the fitted mesh |
| Laplacian Smooth | Off | Enable extra smoothing |
| Replace Previous | On | Remove recognized previous smoothing when Preview starts |
| Laplacian Factor | 0.25 | Extra smoothing strength |
| Laplacian Iterations | 1 | How many extra smoothing passes to apply |

### Advanced Settings

| Slider | Default | Description |
|--------|---------|-------------|
| Smooth Passes | 15 | Passes to smooth sharp pinches in tight areas |
| Gradient Threshold | 2.0 | How sharp a crease must be before extra smoothing kicks in |
| Min Smooth Blend | 0.05 | Smoothing strength in flat areas |
| Max Smooth Blend | 0.80 | Smoothing strength at crease areas |
| Follow Neighbors | 8 | How many fitted vertices preserved verts sample when following (max 64) |
| Influence (per group) | 100% | Per-vertex-group offset multiplier (0-1000%) |

### Proximity Falloff (under Local Adjustments)

| Control | Default | Description |
|---------|---------|-------------|
| Proximity Falloff | Off | Enable falloff scaling by body distance |
| Mode | Post Shrinkwrap | Whether distances are measured before or after the shrinkwrap step |
| Start Distance | 0.0 | Clothing-local distance at or below which vertices receive full effect |
| End Distance | 0.05 | Clothing-local distance at or above which vertices receive no effect when End exceeds Start |
| Curve | Smooth | Falloff curve shape: Linear, Smooth, Sharp, or Root |
| Tune Per Group | Off | Override Mode/Start/End/Curve independently per vertex group |

## Preview Mode Reference

When a fit is active, the panel enters **Preview Mode**. The following controls update live:

| Control | Live in Preview |
|---------|----------------|
| Fit Amount | Yes |
| Distance from Body | Yes |
| Detail Gap | Yes, for each Classic rigid detail |
| Start Position and Shift Y | No. Use Show Starting Position to inspect the chosen shift. |
| Target Gap and Max Edge Change | Yes, with Classic clipping correction enabled before Preview |
| Minimum Gap, Region Gap and Max Edge Change | Yes, in Constrained. Region Gap needs Set Minimum Gap. |
| Solver | No (re-fit required) |
| Smoothing and Smoothing Passes | Yes |
| Laplacian Smooth (toggle + sliders) | Yes |
| Displacement Smoothing (Advanced Settings) | Yes |
| Follow Strength / Neighbors | Yes |
| Adjust Spacing Influence | Yes |
| Proximity Falloff (toggle, Mode, Start, End, and Curve) | Yes |
| Group list or group selection | No (re-fit required) |
| Proxy Resolution | No (re-fit required) |
| Preserve UVs | No (re-fit required) |
| Hull Fit | No (re-fit required) |

## Update the add-on

1. Finish Preview and save your file. Save an untitled file manually. Restarting can discard unsaved edits.
2. Open **Update**. If Blender is offline, you can keep fitting without checking for updates. For a manual installation, use a [verified release ZIP](#installation).
3. Download the offered release. Compare the **downloaded** version with the one you want. A new search does not replace a verified download.
4. Review **Save current file before restarting** and **Reopen file after update**. Reopening alone loads the last save. Choose **Restart and Install**. In v1.1.0, canceling a requested save stops the restart.
5. After restart, read the ECF version on **Update**. Reopening the file does not prove that installation succeeded.

If a checksum is missing or differs, do not install that ZIP. Try a fresh check against the matching release. For a failed restart, see [update recovery](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Updater#when-the-update-stops).

For development builds, enable **Developer Mode** in the add-on preferences. Change **Use nightly builds** on **Update** and check again. Turn it off for stable searches. This does not downgrade a newer nightly.

## Requirements

- Blender 3.2 or newer.
- A clothing mesh without shape keys or blocking modifiers. Save a separate copy first. **Clear Blockers** asks for confirmation in the panel, then deletes all clothing shape keys and blocking modifiers without applying them. **Cancel** cannot restore them.

## Run offline verification

For contributors: choose **CPython 3.11–3.14** and Blender independently. Start with one of the four Blender builds above. Blender uses its own Python. Do not replace it or install the host test packages into Blender.

For the full run, [prepare the verification tools](.agents/skills/elastic-clothing-fit/SKILL.md#prerequisites-by-group) in a trusted checkout. Use compatible NumPy, pytest, Hypothesis and PyYAML releases in the host environment. CI pins the Linux proof job to Python 3.11 for its wheels. Comparing Rust to the legacy wheel is a separate check that needs a matching wheel. None of these tools are required for normal use.

```sh
python -B tools/check_project_contracts.py --blender "path/to/blender"
```

Omit `--blender` to use `BLENDER_PATH` or automatic discovery. An explicit path takes priority. A full local run checks both the source and a temporary ZIP in disposable Blender profiles. To reuse installed results instead of rerunning the suites, supply `--functional-report` and `--archive` together. The platform, ZIP digest, Blender version and programmatic suite fingerprint must match.

Open the printed `index.html` to see measurements, failures and skip reasons. The coverage map connects operators, scene settings and model properties to their check groups. A passing group does not mean that every option combination ran. The geometry tests use generated garments with thin straps, layers and folds. Model checks explore bounded states. Selected traces also check what the application actually did.

For the garment measurements alone, use `--check quality --log-dir artifacts/garment` with a new output folder. This needs only Python and Blender. To run all 12 bounded TLA+ models, use `--models`. Use `--check lean` for the mathematical proofs. Neither replaces testing a garment in Blender. See the [command guide](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Dev-CLI) and the [feature map](.agents/skills/elastic-clothing-fit/COVERAGE.md).

## License

This project is licensed under the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0.en.html). See [LICENSE](LICENSE) for details.

See [TERMS.md](TERMS.md) for full terms of use, including the no-warranty disclaimer, redistribution rules, and auto-updater network notice.
