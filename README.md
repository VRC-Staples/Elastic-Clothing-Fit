# Elastic Clothing Fit

[![CI](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml/badge.svg)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml)
[![Nightly Dev Build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml/badge.svg?branch=dev)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml)
[![Latest Release](https://img.shields.io/github/v/release/VRC-Staples/Elastic-Clothing-Fit?label=release)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest)
[![Blender](https://img.shields.io/badge/Blender-3.2%2B-orange?logo=blender&logoColor=white)](https://www.blender.org/)
[![License: GPL v3](https://img.shields.io/badge/license-GPL%20v3-blue)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/WyDmWdThXM)

Fit a clothing mesh to a body in Blender. Adjust the fit in Preview before you apply it.

This guide covers **v1.1.0**. Check the version on the **Update** tab before following it. Download the [latest stable release](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest) for normal work. If it is still v1.0.6, the new tools are only available in [development builds](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/nightly) that include those changes.

A **video tutorial** is available on the [Jinxxy product page](https://jinxxy.com/Staples3D/uvtcA).

| What do you want to do? | Start here |
| --- | --- |
| Fit a garment for the first time | [Install the add-on](#installation), then [try Classic](#fitting-clothing). |
| Keep bows or buttons from flattening | [Mark each rigid detail](#keep-bows-and-other-small-details-in-shape) in Classic. |
| Fix clipping at a seam or joint | [Use Constrained or make a corrective copy](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit). |
| Save a fit as a slider or prepare an avatar for export | [Follow the Tools walkthrough](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Avatar-Tools). |
| Find a change or trace it in the code | Read the [patch notes](PATCH_NOTES.md) or the [developer wiki](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki). |

See the [AI tooling policy](AIPOLICY.MD) for this project's use of AI tools.

## Features

- **Fit workflow.** Select a body and a clothing mesh, then click **Fit Clothing (Preview)**. Use **Advanced Settings** for displacement smoothing, offset fine-tuning, and cleanup.
- **Two fit modes.** Full Mesh Fit fits the entire clothing mesh. Exclusive Vertex Group Fit (EVGF) fits only the vertex groups you specify, leaving the rest of the mesh untouched.
- **Live Preview.** Adjust the fit before applying it. The Preview stays with the scene, clothing object, and mesh that started it, even if you rename the object.
- **UV preservation.** With **Preserve UVs** on, **Apply** restores the recorded UVs. If the face-corner order changed, **Apply** refuses rather than restoring UVs to the wrong corners.
- **Preserve Group.** Exclude vertex groups from fitting (e.g. waistbands, collars) with smooth blending at the border.
- **Proximity Falloff.** Scale the fit effect by how close each clothing vertex is to the body. Vertices far from the body receive less (or no) displacement. Supports per-vertex-group overrides with independent Mode, Start, End, and Curve settings per group.
- **Crease smoothing.** Automatically softens sharp pinches in tight areas (like between legs) while leaving smooth regions untouched.
- **Solver choice.** Classic is the default. Constrained checks the gap between the clothing and a closed body after smoothing and again on Apply.
- **Live smoothing.** Classic uses live modifiers for a full fit without rigid details. Exclusive, rigid detail and Constrained fits smooth a temporary copy.
- **Offset fine-tuning.** Per-vertex-group offset overrides (0-1000%) for precise local control of the body gap.
- **Hull Fit.** Optional convex-hull proxy of the body fills concave regions (crotch, inner thigh, armpits) so clothing conforms to the body center instead of being pulled toward individual limbs.
- **Preserve-follow performance.** Live adjustments reuse the neighbor lookup for the current Preview. A change to the effective neighbor count or search backend rebuilds the lookup. The add-on tries Rust first, then `pykdtree`, then Blender's KDTree.
- **Safe restoration.** **Cancel** restores the coordinates from the start of the current Preview. **Remove Fit** restores a matching Saved fit after Apply, even after reopening the file. See [restore or cancel a fit](#restore-or-cancel-a-fit) for the limits.
- **Reset Defaults.** One-click reset of all sliders to default values.
- **Update checker.** The add-on checks for updates when Blender starts with a user interface. It verifies the release's SHA-256 checksum before offering **Restart and Install** and checks the staged copy again before installing. See [update the add-on](#update-the-add-on).
- **Mesh and avatar tools.** Split or join meshes, merge armatures, repair a rig, create expressions, reduce triangles, pack textures or export an FBX.

## Installation

Use Windows x64 or Linux x64. The full release checks target Blender 3.6.23, 4.2.19, 5.1.0 and 5.2.5 on both platforms. Blender 3.2.0 is the minimum. Its checks cover deployment, controls and the fit lifecycle. Type vertex group names in 3.2. Search suggestions require Blender 3.3 or later. The package no longer supports macOS.

1. Download the `ElasticClothingFit-v…zip` asset from [Nightly](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/nightly) or [Stable](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest). Do not use GitHub’s source ZIP.
2. In Blender, open **Edit > Preferences > Add-ons**.
3. Use **Install from Disk** (called **Install** in older versions) and select the ZIP.
4. Enable **.Staples. Elastic Clothing Fit** in the add-on list.

The panel appears in **View3D > Sidebar (N) > .Staples. ECF**.

The release ZIP includes native Preserve-follow libraries for both platforms. You do not need to install Rust. If the native library cannot load, the add-on can still use `pykdtree` during the transition. The bundled Python wheels are deprecated. Leave existing installations in place because other add-ons can use them.

## Usage

### Panel layout

The panel has three tabs in the sidebar:

- **Fit** - Fitting workflow (default). Includes a toggle for Exclusive Vertex Group mode.
- **Tools** - Mesh, armature and avatar utilities
- **Update** - Update checker

During Preview, the garment name, **Apply** and **Cancel** replace the tabs and object pickers. Finish or cancel the fit to get them back.

### Fitting Clothing

1. Save a separate working copy. In Object Mode, choose two different visible meshes under **Body** and **Clothing**. Use local, single-user clothing. If you need its shape keys, do not use **Clear Blockers**. It deletes them.
2. Leave **Classic** selected for your first fit. Click **Fit Clothing (Preview)**. If the button is unavailable, follow the message above it. Preview replaces the tabs with the garment name, **Apply** and **Cancel**. Cancel to change either mesh or the solver.
3. In Preview Mode, adjust the live controls in **Fit Settings**, **Shape Preservation**, **Preserve Group**, and **Advanced Settings**:
   - **Fit Amount.** Scale the measured movement. Zero does not undo smoothing, group offsets or gap corrections.
   - **Offset.** Set the wrap target, not a guaranteed final gap.
   - **Elastic Strength / Iterations.** Shape correction visible live in the viewport
   - **Laplacian Smooth.** Toggle and tune extra smoothing visible live in the viewport
   - **Displacement Smoothing.** Controls for crease softening (under Advanced Settings)
   - **Proximity Falloff.** Scale the fit by body distance (under Shape Preservation, a top-level section)
   - **Offset Fine Tuning.** Per-vertex-group offset multipliers (under Advanced Settings)
4. Click **Apply** to finalize (bakes smoothing) or **Cancel** to revert

> **Note:** To change **Proxy Resolution**, **Preserve UVs**, **Hull Fit**, or the selected groups, end the Preview and fit again.

### Check and correct clipping

**Classic** remains the default. Select **Constrained** before Fit Clothing to correct body clipping after smoothing. Use a single-user garment and a closed body with outward normals. Put both meshes in their fitting pose. Do not use intersecting body shells.

- **Minimum Gap** sets a world-space floor, even at zero Fit Amount. **Offset** still sets the wrap target.
- **Gap Group** assigns a different minimum to one vertex group. Boundary triangles use the larger minimum.
- **Seam Pairs** keeps split seams together. Select both coincident vertices of each pair in one group. Preserve-follow travels along edges and these stitches, not across nearby disconnected layers.
- **Rigid Group** moves one attachment by translation. **Max Edge Change** limits the combined effect of seam alignment, rigid motion and gap repair relative to the smoothed garment in its current pose.

Preview uses the body at the start of Fit. On rigged clothing, ECF corrects the posed mesh and checks that the rig can reproduce the change. If a seam opens in that pose, match the weights on both sides. Apply checks the evaluated triangles again. If a repair fails, adjust the gap or cancel and change the starting fit. The test can reject close triangles conservatively. It does not check cloth against itself, other garments or motion between poses.

Open **Seams, Rigid Parts and Gaps** to choose groups before Fit. During Preview, adjust **Minimum Gap** for the garment or **Region Gap** for the selected group.

Outside Preview, **Check Pose** reports body contact, insufficient gaps and missing deform weights in the current pose. **Create Corrective Copy** adds a relative shape key to a duplicate. It uses the global minimum gap, not group rules. Only Armature modifiers can be active on the clothing. Set the new key to zero to see the original shape. Do not clear existing keys for this operation.

### Restore or cancel a fit

**Cancel** returns the clothing to its coordinates at the start of that Preview. If you fit a garment again after Apply, Cancel restores the previously applied shape, not the shape from before the first Fit.

After Apply, use **Remove Fit** in Object Mode to restore the saved original coordinates. It requires the same mesh data, topology, and vertex order. Renaming the original mesh is fine. A replacement with the old name is not the same mesh. Older Saved fits that lack vertex identities cannot be restored with Remove Fit. Use a copy saved before fitting if one is available.

**Remove Fit** leaves all modifiers in place. If you saved during Preview, inspect the smoothing modifiers after reopening the file. **Replace Previous** removes only smoothing modifiers with a matching Elastic Fit name and type when a new Preview starts. Other non-armature modifiers block Fit, even if their names start with `EFit_`. Review them before using **Clear Blockers**, which deletes them and all shape keys.

If you renamed a Preview smoothing modifier, restore its original name before applying or canceling. A new modifier with the same name does not count as the original. If you cannot restore the original modifier or mesh order, undo back to before Fit.

Use local, single-user clothing. If you create a linked duplicate during Preview, cancel before you make the clothing mesh single-user. Fit, live changes, Apply and Clear Blockers refuse shared clothing. Cancel restores the original coordinates on the shared mesh.

Fit uses the current pose of the clothing and body. It uses existing bone weights on rigged clothing. It does not create weights or copy them from the body. Use fixed bone weights and single-segment deform bones. Disable bone envelopes and envelope multiplication. Exclusive smoothing keeps unselected vertices in place.

### Fit Mode

On the **Fit** tab, use **Fit only listed groups** to switch between two modes:

- **Full Mesh Fit** (default) - the entire clothing mesh is fitted to the body. Use the Preserve Group to lock specific areas such as waistbands or collars.
- **Exclusive Vertex Group Fit** - only the vertex groups you list are fitted. Everything else on the mesh stays exactly where it is, with no follow blending needed.

The mode resets to Full Mesh Fit after Apply or Cancel.

#### Using Exclusive Vertex Group Fit

EVGF is useful when you want to fit specific panels or regions of a garment without touching the rest of the mesh at all.

1. On the **Fit** tab, enable **Fit only listed groups**.
2. Click **Add Group** in the **Groups to Fit** list
3. Select a vertex group from the clothing mesh
4. Set **Influence** for each group. At full vertex weight, 0% subtracts the current offset, 100% leaves it unchanged and 200% adds it. This [adjustment](#offset-fine-tuning) does not set the final distance.
5. Add as many groups as needed; only vertices in those groups will be moved

Vertices outside the listed groups are completely frozen and are never touched by the fit.

### Keep bows and other small details in shape

Use **Classic** with **Fit only listed groups** off. Each rigid detail follows the nearest fitted fabric vertex.
It can turn and move away from the body without flattening. This option is off until you add a detail.

1. In Edit Mode, select one whole bow on the clothing. Include its knot, loops and tails. Leave the strap out.
2. Assign the selection to a new vertex group. Use a separate group for each bow. Any positive weight includes the vertex.
3. In Object Mode, open **Shape Preservation**. Click **Add Rigid Detail** and choose the group. Repeat for other accessories.
4. Click **Fit Clothing**. Orbit around each attachment. If a bow clips, increase **Detail Gap** in small steps.
5. If the bow floats, reduce its gap. To change the selection, cancel Preview first.

Detail Gap targets the distance from the body at the selected vertices, even at zero Fit Amount.
Keep the body and clothing in the same pose until you apply. If either mesh changes, restore it or cancel and fit again.
It does not test whole faces, collisions with other clothing, or animated poses. Inspect those separately.
Keep each detail separate from the Preserve Group and other details. Leave fitted fabric near each attachment.
Offset Fine Tuning can move the supporting strap. It does not reshape the bow.
Remove a detail row to return to normal fitting. The mesh keeps its vertex group.
Constrained and Exclusive fits ignore these rows.

### Preserve Group

To keep parts of the clothing in place (e.g. a waistband):

1. Create a vertex group on the clothing with weight on the vertices to preserve
2. Select that group in the **Preserve Group** dropdown
3. Preserved vertices will follow the fitted mesh smoothly based on **Follow Strength**

Preserved vertices are not fitted directly. Instead, they follow the movement of nearby fitted vertices with weighted blending, so the border between preserved and fitted areas stays smooth. Preserved vertices are never directly affected by Offset Fine Tuning — they follow the base shrinkwrap displacement only.

### Proximity Falloff

Proximity Falloff scales the fit effect based on how far each clothing vertex is from the body surface. Vertices close to the body receive the full displacement. Vertices already far away receive less (or none at all). This is useful for loose garments where only the parts near the body need to conform.

1. Expand **Shape Preservation** (a top-level collapsible section)
2. Enable **Proximity Falloff**
3. Set **Start** and **End** distances in clothing-local units. With End above Start, vertices at or below Start get full effect and vertices at or above End get no effect. The selected curve controls the transition.
4. Choose a **Curve** shape: Linear, Smooth, Sharp, or Root
5. Choose a **Mode**:
   - **Pre-Fit** - distances are measured before the fit runs (based on the original clothing position)
   - **Post Shrinkwrap** (default). Measure from the positions after the shrinkwrap step.

**Mode**, **Start**, **End**, and **Curve** update during Preview. Fit records both distance measurements, so changing the mode does not require another fit.

#### Tune Per Group

Enable **Tune Per Group** to assign each vertex group its own independent proximity settings:

1. Enable **Proximity Falloff**, then enable **Tune Per Group**
2. Click **Add Group** and select a vertex group from the clothing mesh
3. Set the **Mode**, **Start**, **End**, and **Curve** for that group independently
4. Add groups as needed. If a vertex belongs to more than one listed group, the last matching entry wins.
5. Vertices outside the listed groups receive full proximity weight (1.0).

Finish Preview before changing the group list. After editing offset or falloff weights, return to Object Mode and adjust a fit slider. Start a new fit to change a Preserve Group, Exclusive selection, seam, gap region or rigid detail.

### Post-Fit Options

These options can be set before fitting or adjusted during preview, and are finalized when you click **Apply**:

- **Shape Preservation.** Keeps the clothing closer to its original silhouette after fitting. Strength and iteration count can be adjusted live during preview.
- **Laplacian Smooth.** An extra smoothing pass to clean up small surface irregularities. Can be toggled on/off and tuned live during preview.

### Tools Tab

Finish or cancel Preview before you use the **Tools** tab. Save a copy of your Blender file before you edit an avatar.
The active object appears below the import and export buttons. Expand a task under **Mesh and avatar** or **Rig and expressions**. Tools use the active object, your selection or their own pickers, not the Body and Clothing fields on Fit.

- **Armature Display.** Set the active armature's display style and **In Front** setting.
- **Merge Armatures.** Pick the rig to keep under **Base** and the donor under **To Merge**. **Align Before Merge** needs two matching bone names, including a shared root. Otherwise Blender can skip alignment and still merge. **Merge Bones** keeps matching Base bones and removes the donor rig. Turn it off to reparent only the donor's child meshes and keep both rigs.
- **Mesh Split** — separate a mesh object into multiple objects by loose parts, material, or vertex group
- **Mesh Join** — join multiple mesh objects into a single object, with optional merge-by-distance

#### Save a fit as a slider

1. Fit the garment and click **Apply**.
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

In a full fit, use **Advanced Settings** to change the wrap offset for part of the garment. In Exclusive mode, use **Influence** in **Groups to Fit** instead.

1. Expand **Advanced Settings** and scroll to **Offset Fine Tuning**
2. Click **Add Group** to add an entry
3. Select a vertex group from the clothing mesh
4. Set the **Influence** slider (0-1000%):
   - **100%** - No change from the base offset (neutral)
   - **0%** - Subtract the current offset at full group weight
   - **200%** - Add the current offset at full group weight
   - Lower weights scale the adjustment. Overlapping groups add their adjustments. Smoothing, Fit Amount and minimum clearance can change the final gap.
5. Add as many groups as needed; click the minus button on an entry to remove it

Influence sliders update during Preview. End the Preview before adding or removing entries or changing which vertex group an entry uses.

**Interaction with Preserve Group.** Offset fine-tuning only affects the fitted vertices it is assigned to. Preserved vertices always follow the base fit displacement and are never moved by offset fine-tuning, even if the two groups are near each other.

## Slider Reference

| Slider | Default | Description |
|--------|---------|-------------|
| Fit Amount | 0.67 | How far clothing moves toward the body |
| Offset | 0.005 | Wrap target before smoothing and corrections |
| Detail Gap | 0.0005 | Target at the vertices of one Classic rigid detail |
| Minimum Gap | 0.001 | World-space minimum for Constrained and the pose tools |
| Region Gap | 0.003 | Minimum for the selected Gap Group in Constrained |
| Max Edge Change | 20% | Limit on edge length changes during Constrained repair |
| Proxy Resolution | 300,000 | Resolution of the internal fitting mesh |
| Preserve UVs | On | Keep UVs unchanged after fitting |
| Hull Fit | Off | Build a convex-hull proxy to fill concave body regions |
| Elastic Strength | 0.75 | Shape correction strength |
| Elastic Iterations | 10 | How many shape correction passes to apply |
| Follow Strength | 1.0 | How closely preserved vertices follow the fitted mesh |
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

### Proximity Falloff (under Shape Preservation)

| Control | Default | Description |
|---------|---------|-------------|
| Proximity Falloff | Off | Enable falloff scaling by body distance |
| Mode | Post Shrinkwrap | Whether distances are measured before or after the shrinkwrap step |
| Start | 0.0 | Clothing-local distance at or below which vertices receive full effect |
| End | 0.05 | Clothing-local distance at or above which vertices receive no effect when End exceeds Start |
| Curve | Smooth | Falloff curve shape: Linear, Smooth, Sharp, or Root |
| Tune Per Group | Off | Override Mode/Start/End/Curve independently per vertex group |

## Preview Mode Reference

When a fit is active, the panel enters **Preview Mode**. The following controls update live:

| Control | Live in Preview |
|---------|----------------|
| Fit Amount | Yes |
| Offset | Yes |
| Detail Gap | Yes, for each Classic rigid detail |
| Minimum Gap, Region Gap and Max Edge Change | Yes, in Constrained. Region Gap needs a Gap Group. |
| Solver, seam pairs and rigid group selection | No (re-fit required) |
| Elastic Strength | Yes |
| Elastic Iterations | Yes |
| Laplacian Smooth (toggle + sliders) | Yes |
| Displacement Smoothing (Advanced Settings) | Yes |
| Follow Strength / Neighbors | Yes |
| Offset Fine Tuning Influence | Yes |
| Proximity Falloff (toggle, Mode, Start, End, and Curve) | Yes |
| Group list or group selection | No (re-fit required) |
| Proxy Resolution | No (re-fit required) |
| Preserve UVs | No (re-fit required) |
| Hull Fit | No (re-fit required) |

## Update the add-on

Open the **Update** tab and download the offered release. Wait for **Restart and Install**. If the file has a name, you can choose to save changes before restart and reopen the file after the update. Save an untitled file manually before restarting.

To switch channels, enable Developer Mode in Blender Preferences and toggle **Use nightly builds** in the **Update** tab. Turn it off to return to stable.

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
