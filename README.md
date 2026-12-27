# Elastic Clothing Fit

[![CI](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml/badge.svg)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml)
[![Nightly Dev Build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml/badge.svg?branch=dev)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml)
[![Latest Release](https://img.shields.io/github/v/release/VRC-Staples/Elastic-Clothing-Fit?label=release)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest)
[![Blender](https://img.shields.io/badge/Blender-5.2%2B-orange?logo=blender&logoColor=white)](#installation)
[![License: GPL v3](https://img.shields.io/badge/license-GPL%20v3-blue)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/WyDmWdThXM)

Fit a clothing mesh to a body in Blender. Adjust the fit in Preview before you apply it.

This guide covers the **v1.1.0 release candidate** for Blender 5.2 or later. [Choose your installer](#installation) before you start.

For **Blender 3.2 through 5.1**, use the [legacy v1.0.6 release](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6). Newer controls in this guide do not apply to that release.

A **video tutorial** is available on the [Jinxxy product page](https://jinxxy.com/Staples3D/uvtcA).

| What do you want to do? | Start here |
| --- | --- |
| Fit a garment for the first time | [Install the add-on](#installation), then [try Classic](#fitting-clothing). |
| Keep bows or buttons from flattening | [Mark each rigid detail](#keep-a-multipart-detail-in-shape) in Classic. |
| Keep rings attached to straps | [Mark the rings together](#keep-separate-pieces-attached) in Classic or Constrained. |
| Lift a small patch without changing the rest of the fit | [Mark the clipping area](#check-and-correct-clipping) in Classic. |
| Fix a small gap on a prefitted garment | [Use Local Wrap](#repair-a-prefitted-garment-with-local-wrap) without wrapping the whole garment again. |
| Recover an earlier shape | [Compare Cancel and Remove Fit](#restore-or-cancel-a-fit) before starting another Preview. |
| Fix clipping at a seam or joint | [Use Constrained or make a corrective copy](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit). |
| Check a cuff or move it into place before wrapping | [Check an opening](#check-an-opening). |
| See what the wrap changed before keeping it | [Compare the whole wrap](#compare-the-whole-wrap). |
| See whether a button or buckle follows its fabric patch in motion | [Check attachments](#check-attachments). |
 | Compare weight changes for a drifting button or buckle | [Compare bindings](#compare-bindings). |
| Save a fit as a slider or prepare an avatar for export | [Follow the Tools walkthrough](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Avatar-Tools). |
| Find a change or trace it in the code | Read the [patch notes](PATCH_NOTES.md) or the [developer wiki](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki). |
| See what we plan to improve | Read the [plan for fitting a prefitted outfit to a new body](ROADMAP.md). |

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
- **Live smoothing.** A full Classic fit can use live modifiers on unrigged clothing. Rigged clothing, Start Position, rigid details, attachments, clipping correction, selected areas and Constrained use a temporary copy instead.
- **Rigged clothing.** Keep the fitting pose until you apply the fit. Preview shows the smoothed result with the armature active. Apply keeps that shape without smoothing it again.
- **Adjust Spacing.** Change the target distance for one area without moving the whole garment.
- **Hull Fit.** Optional convex-hull proxy of the body fills concave regions (crotch, inner thigh, armpits) so clothing conforms to the body center instead of being pulled toward individual limbs.
- **Preserve-follow performance.** Live adjustments reuse the neighbor lookup for the current Preview. A change to the effective neighbor count or search backend rebuilds the lookup. The add-on tries Rust first, then `pykdtree`, then Blender's KDTree.
- **Safe restoration.** **Cancel** restores the coordinates from the start of the current Preview. **Remove Fit** restores a matching Saved fit after Apply, even after reopening the file. See [restore or cancel a fit](#restore-or-cancel-a-fit) for the limits.
- **Reset Defaults.** Reset fit settings outside Preview. Review the remaining group rows and their values before fitting again. This does not undo a fit.
- **Update checker.** With online access, the add-on checks for updates when Blender enables it outside background mode. It compares the download and the installation copy against the release's SHA-256 checksum. See [update the add-on](#update-the-add-on).
- **Mesh and avatar tools.** Split or join meshes, merge armatures, repair a rig, create expressions, reduce triangles, pack textures or export an FBX.

## Installation

The current candidate requires Blender 5.2 or later on Windows x64 or Linux x64.

| Blender version | Which ZIP to use |
| --- | --- |
| 5.2 or later | Use the v1.1.0 candidate ZIP for this guide. For normal work, see [Stable](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest). The candidate is not yet a stable release. |
| 3.2 through 5.1 | Download `ElasticClothingFit-v1.0.6.zip` from [Legacy](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6). Keep this version until you upgrade Blender. Do not switch to nightly. |
| Earlier than 3.2 | Upgrade Blender first. Neither ZIP supports your version. |

Use a copy of your project with v1.0.6. Its cleanup can delete other objects and modifiers whose names start with `EFit_`.

If you use v1.0.6, [save a recovery copy before upgrading](#upgrade-from-v106).

1. Get the ZIP for your Blender version from the table above. Do not extract it or use GitHub's source ZIP.
2. Compare its SHA-256 with `SHA256:` in the matching release notes or the checksum supplied with the candidate. Use `Get-FileHash .\filename.zip` in PowerShell or `sha256sum filename.zip` on Linux. Substitute the downloaded filename. If the values differ, do not install it.
3. In Blender, open **Edit → Preferences → Add-ons**. Open the menu at the top right and choose **Install from Disk**. In older versions, click **Install** instead.
4. Select the ZIP. Enable **.Staples. Elastic Clothing Fit** in the add-on list.
5. In the 3D Viewport, press `N` and open **.Staples. ECF → Update**. Make sure that the ECF and Blender versions match your intended setup.

The candidate ZIP includes native Preserve-follow libraries for both platforms. You do not need to install Rust. If the library cannot load, ECF can use a compatible `pykdtree` installation or Blender's KDTree. Leave existing packages in place because other add-ons can use them.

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

1. Save a separate file. In Object Mode, choose two visible meshes under **Body** and **Clothing**. For shape keys or incompatible modifiers, choose **Make Working Copy**. The copy keeps the current shape, not the keys or blocking modifiers. It replaces the original in this view layer, not in renders. Use the Outliner to show the original again. **Clear Blockers** deletes the keys and blocking modifiers on the selected garment instead.
2. Already aligned? Choose **Fit Clothing (Preview)**. Otherwise, in Classic, pick **Manual**, **Long Sleeves** or **Bodysuit** and choose **Place Clothing (Preview)**. With no protected groups or rings, use **Drag Starting Fabric** to move one cuff, shoulder or part of the waist. Drag in the plane of the view. Orbit to change direction. Increase Radius to move an opening together. **Undo Move** steps back. **Reset Moves** clears placement edits. Choose **Show Fit** to wrap from the new position.
3. Under **Adjust Fit**, change **Fit Amount** for movement, **Distance from Body** for the wrap target and **Smoothing** for the silhouette. At zero Fit Amount, local spacing, smoothing and gap corrections can still move fabric.
4. Orbit around the garment. Choose **Inspect Fit** to see where it crosses the body. Compare corrections for a focused area or use **Touch Up** if available. Click **Apply Fit** to keep the live Preview or **Cancel** to restore the starting shape.

**Advanced Settings** contains the solver, proxy resolution, UV preservation, hull fit, extra smoothing and cleanup. Choose the solver and proxy options before Preview. If the garment is already placed and only needs gap repair, [use Local Wrap](#repair-a-prefitted-garment-with-local-wrap) instead of the normal wrap.

If the whole garment sits too far forward or back, try **Start Position** before a full mesh fit. **Auto** compares front and back surfaces at matching heights. Use it on upright meshes that already line up in width, height and scale. If the center has too little fabric, both solvers look for matching sections on the left and right. If the sides disagree, use **Manual** and enter a signed **Shift Y** along the world Y axis.

For long sleeves, you only need the outfit and the body you want it to fit. Use the full Classic fit. Stand both meshes upright, facing the same way, with arms and sleeves extended along the X axis. Use a full body with visible hands. No original body or matching bone names are needed.

- Choose **Long Sleeves** for a separate top. Choose **Bodysuit** for a long-sleeved one-piece with fabric between the legs. Neither option is for trousers or skirts.
- **Bodysuit** uses the width of the back panel to place the seat. It keeps the center strip from folding sideways and helps preserve turned edges. Check both leg openings from below. If the thighs pinch the fabric, try a pose with the legs farther apart.
- Start Preview with the default **Fit Amount** and **Distance from Body**. Toggle **Show Starting Position** to check both wrists, the shoulders and the hem before wrapping. If both cuffs are off, cancel and adjust **Sleeve Length**. Increase **Keep Sleeve Volume** for a looser fit.
- **Bodysuit** can move overlapping layers together after wrapping when it detects no body crossings. It leaves cuffs and the seat bridge out of this correction. It does not untangle the original outfit. Inspect the neckline and seams again.
- If only a few spots clip, try **Reduce Clipping Automatically** before increasing the distance for the whole outfit. This prioritizes lifting fabric off the body over separating layers.
- Both sleeve options pull loose fabric on the torso inward less to keep the shape of hoods, folds and pockets. To control that pull yourself, enable **Local Adjustments → Proximity Falloff**. Choose **Pre-Fit** and adjust the start and end distances.
- **Bodysuit** draws the center strip closer to the seat without pulling it sideways. The gap on steep sides can be smaller than **Distance from Body**. Inspect the leg openings from below. Proximity Falloff or group offsets turn off this extra adjustment.
- For folded arms, missing hands or an uncertain match, use **Manual**. A negative **Raise / Lower** moves the garment down. This does not change the sleeve angle.

**Inspect Fit** shows a snapshot. Turn on Blender's viewport overlays. Red marks possible contact and, for a closed body, fabric inside it. Amber marks triangles that may miss the minimum gap. In Constrained, inspection uses the group fitted at the start of Preview and the current gap sliders. If you change which vertices belong to the group, restore them or cancel and fit again. On an open body, Classic can only sample unsigned gaps at vertices and check crossings. Buried fabric can go undetected.

Purple marks edges that changed length since placement. Green marks preserved vertices and cyan marks pins. Inspect again after edits. Always check the silhouette, openings and layers from several angles.

Pink outlines flag overlapping fabric. This check can miss coplanar faces and ignores triangles sharing a corner. Set **Maximum Gap** before inspecting to mark distant fabric in blue. Zero disables the check. Loose cuffs and outer layers can be intentionally far from the body. This measures the nearest surface, not the depth across a crease.

Inspection starts with an overview. Use **Next** or **Previous** to cycle through affected areas. A white outline marks the focused area, even behind the body. Choose **All** for the overview or **Hide Inspection** to clear the overlay. These controls do not select or edit the mesh. Group roles give context, not a guarantee that the fabric can move.

During Preview, choose **Inspect Fit**. Use **Next** to focus an area with body contact or a gap below the minimum. Choose **Compare Corrections**. Use the review's **Previous** and **Next** to browse. Choose **Original** for the unchanged inspection or **Close Review** to exit. Browsing and changing priorities do not move the garment. ECF never uses a recommendation automatically.

In the review, blue edges show the trial shape, gold lines show movement, pink marks unresolved targets, and green marks protected vertices. If the current trial says **Target cleared** and offers **Use in Preview**, click it to try that correction on the live garment. If the change passes the check on the live mesh, ECF closes the review and inspection and adds one **Touch Up** step. Run **Inspect Fit** again to see the new result. **Apply Fit** keeps only the live Preview, never an overlay.

**Original**, partial improvements, and rejected or unverified trials cannot be used. **Target cleared** covers the focused problem in this pose, not the entire garment. See [Use a correction in Preview](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#use-a-correction-in-preview) for unsupported cases and recovery.

**Touch Up** brushes are available with Manual placement, either sleeve option or clipping correction in a full Classic fit without protected groups or rings. Finish the whole-garment adjustments first.

1. Set **Radius** in meters. Choose **Drag Patch** and drag across the viewport to reposition one area. Orbit first to choose the direction.
2. For small corrections, set **Strength** in meters. Choose **Push Out**, **Push In**, **Relax** or **Restore**, then click the fabric. Hold Shift to repeat. Press Esc to finish.
3. **Pin** protects a patch from further brush edits. **Unpin** releases it. Pins last only for this Preview.
4. **Undo Last** reverses the latest brush edit, pin change or correction used in Preview. **Reset All** clears this shared history, restores the fit before those edits, removes the pins and unlocks the fit sliders. Neither changes the skin weights.

If only the seat hangs loose, switch to a side view. Use **Drag Patch** with a wide radius to move the back panel toward the body. Use a smaller radius under the seat. Run **Inspect Fit** again and check both leg openings.

If the garment feels tight, choose **Manual** and raise **Add Room** a little. Choose **Direction** before wrapping. **Width & Depth** expands both equally. If the sleeves already reach the wrists but the chest clips, try **Depth Only** (front to back, world Y). For tight sides, try **Width Only** (world X). All three keep the starting height. Use **Width & Depth** to keep round openings round on the whole garment.

Choose **Where**:

- **Whole Garment** includes the sleeves and trim.
- **Edit Mode Selection** uses the fabric you select on the clothing. For a tight chest, select the torso and leave the cuffs and neckline out.
- **Vertex Group** reuses an existing clothing group. Choose the group below **Where**.

The effect fades near unselected fabric. Only **Add Room** uses this area. **Shift Y**, **Raise / Lower** and the fit still affect the whole garment. To leave other areas fixed throughout the fit, use **Fit Selected Areas** instead. Leave Add Room at zero with **Keep Shape & Attachments**.

With **Classic**, Auto checks the initial fit against the body. If the proposed shift increases the number of intersecting triangles, the deepest inward vertex distance or the sum of inward distances, ECF tries half the shift. If that also fails, Preview shows a zero shift. This can take up to three fits.

With **Constrained**, if the centered fit fails a geometry check, ECF can try one other shift. It chooses the smallest shift that leaves the requested gap at the sampled sections. If the sections disagree, it balances the largest front and back shortfalls. ECF still checks the fitted mesh against the body and the edge limit. **Manual** always uses your distance.

In Preview, turn on **Show Starting Position** to see the garment before wrapping. Turn it off to inspect the fit before applying. Check both sides, especially near openings and after changing sliders. The wrap can still change the width and depth. The initial check uses nearby face normals to estimate depth. It does not guarantee a clip-free result. **Cancel** restores the original mesh. Apply and Cancel reset Start Position, Add Room, Direction and Where.

### Compare the whole wrap

While the live Preview shows the fitted garment, choose **Compare Wrap**. It compares a snapshot of the fit with the garment just before you started Fit. It reports the current gap to the body separately.

The comparison looks for new crossings between garment faces. It skips triangles that share a mesh vertex and does not count touching or faces in the same plane. It compares edge length changes from the original garment to Preview against **Max Edge Change**. It also looks for narrower openings or hems by matching boundary vertices by their mesh indices.

**Keep Original** runs **Cancel** and ends Preview. Choose **Apply Fit** yourself to keep the live fit. This optional comparison does not approve or block Apply, protect the fabric, or establish clearance during motion. See [how to read the comparison](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#compare-the-whole-wrap).

#### Compare Fit Amounts

In fitted Preview, choose **Compare Strengths** beside **Compare Wrap**. It tries **Fit Amount** values of 0%, 25%, 50%, 75%, and 100%, skipping the current value. Each trial uses the same prepared fit and settings except for **Fit Amount**. It runs the **Compare Wrap** checks independently against the garment before Fit. A 0% trial can still differ from that garment.

ECF can suggest a trial only if all checks are complete. The trial must meet the current body gap requirements and show no new strict fabric crossings or flagged damage. Otherwise, ECF can suggest keeping **Original** if it checks clear, or withhold a suggestion. This is not fit approval and does not verify intended placement or clearance in motion.

The comparison changes neither the garment nor the sliders. To try a suggestion, set **Fit Amount** yourself, then run **Compare Wrap** again. **Apply Fit** and **Cancel** still act on the live Preview as usual.

**Compare Strengths** does not run in **Local Wrap**, on a protected wrap or with live **Touch Up** edits. For Local Wrap, use **Compare Wrap**. For protection or touch-ups, remove wrap protection or choose **Touch Up → Reset All** if you want to discard those changes. See [how to read the strength comparison](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#compare-fit-amounts).

### Check an opening

In **Full Mesh Fit**, choose **Check Placement** to compare one garment opening with one body edge loop. In the dialog, choose existing vertex groups for **Opening** and **Target**. Only vertices with positive weights count. Leave a field blank to use that mesh's existing vertex selection. The opening can use one boundary vertex or the full rim. The target needs the entire edge loop.

Set any limits you need: maximum separation along the target axis, minimum projected width, maximum projected diameter, or maximum tilt. Distances are in millimeters. Tilt is in degrees. Zero skips that limit. The projected target must still sit strictly inside the projected opening.

**Suggest Wrist** takes an opening and a side. It gives a hint, not a verified match. Run **Check Placement** with an explicit body loop to verify it. Use **Refresh** to measure the declared pair again and **Clear** to remove it. ECF keeps only one pair for this session. Undo, loading a file, or disabling the add-on also clears it.

**Inspect Fit** and **Check Pose** refresh the pair. **Compare Corrections** reports placement separately without changing which corrections you can use. With overlays on, teal marks the target, orange marks the opening, and a white line joins their centers. The check does not move the garment or test clearance around the whole limb. See [what the placement result means](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#check-placement-at-an-opening).

If the wrist loop does not lie flat, choose **Check Section** with the full target loop you marked. The loop sets the plane for a cut through the body in the current pose. ECF reports an ambiguous cut as unresolved. **Check Section** is advisory and cannot start an opening move. **Check Placement** still compares the projected loops.

#### Move an opening before wrapping

With **Protect Wrap** off, **Show Fit** wraps the whole garment. A button or lining left in place by the starting move can still shift. Check the maximum movement outside the starting move and inspect those details before applying.

Use **Full Mesh Fit** with the **Classic** solver and **Manual** placement. The starting fabric must still be editable, with no protected groups, rings or active **Touch Up** edits.

1. Choose **Place Clothing (Preview)**. Stay in **Show Starting Position**.
2. Run **Check Placement** on the starting fabric. Declare the rim and the intended body loop yourself. **Suggest Wrist** and **Check Section** do not qualify.
3. If the check says the target is outside the opening or crosses the rim, choose **Review Opening Move**. Set a positive **Reach** in millimeters. With viewport overlays on, magenta shows the proposed rim. The review does not move the mesh.
4. Choose **Use Starting Move** and confirm. This keeps **Show Starting Position** on. Choose **Dismiss** to leave the fabric unchanged. **Undo Move** and **Reset Moves** share the history with **Drag Starting Fabric**.
5. Choose **Show Fit** to see the wrap from the new position and recheck the pair. Inspect the fit before choosing **Apply Fit** or **Cancel**.

To hold the moved rim during wrapping, turn on **Protect Wrap** in **Review Opening Move**. Use **Fixed Group** for complete separate pieces that must stay still. Do not include fabric connected to the garment or pieces moved during placement.

To keep a button with its cuff instead, set the **Attachments** count in the same dialog. In each row, choose an **Accessory** group for one complete separate piece. Choose a **Support** group for one connected fabric patch. Only vertices with positive weights count. The patch needs at least one whole triangle and can include the rim. It cannot overlap **Fixed Group**, any accessory, or another support patch.

ECF uses the declared patch to move and rotate the piece as a unit during placement and wrapping. It does not guess from nearby fabric. Unmarked pieces still wrap as in Classic. **Max Outside Move (mm)** caps wrap movement for every vertex that did not move during placement, including any such accessory. It measures from the edited starting position. Zero turns off the cap.

The [attachment report](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#read-the-attachment-evidence) compares how each piece follows its patch and keeps its shape against ordinary Classic from the same edited start. Inspect the piece and its contact with the fabric before applying.

If ECF cannot meet the placement or movement limits, it refuses the protected wrap. After **Use Starting Move**, choose **Show Fit** to inspect the protected result. To change settings or make another edit, return to **Show Starting Position**. Choose **Undo Move** or **Reset Moves** to remove protection, or choose **Cancel** to leave Preview. If the review goes out of date, run **Check Placement** and review again.

The move shifts the rim sideways across the target loop's axis. It does not resize or tilt the rim, slide it along the axis, or choose the intended limb. ECF can block a move if it lacks evidence or finds a conflict, fabric distortion or a risk to another layer. It never uses a proposal automatically or after it goes out of date. Neither review guarantees a clear path, final body clearance or a fit that stays clear in motion. See [how reach works](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#move-an-opening-before-wrapping).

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

ECF checks each lift for new overlaps between fabric triangles that share no vertices. It also checks for corners that move inside the body or pass through a stationary lining. If it finds a conflict on the first lift, ECF holds the affected corners still and retries elsewhere in the group. Inspect layers that move together and any existing overlaps.

If an automatic lift creates more crossings with the body, ECF tries to lift the other areas separately. It can lift a remaining dent farther if the surrounding edges stay within **Max Edge Change**. Check the cuffs and neckline before you apply. A fixed edge can leave some clipping.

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

With either solver, choose **Body** and **Clothing** in Object or Pose Mode. Outside Preview, open **Fit → Current Pose** and click **Check Pose**. It reports possible contact, triangles that may miss the gap and missing deform weights in this pose. It checks your current settings, not a saved copy of the Fit settings. Classic uses **Minimum Gap**. Constrained also uses **Region Gap** for the current group. A **global-only** warning means the region was not checked. Restore the group and its positive weights or disable non-Armature clothing modifiers before checking again.

**Check Pose** offers the same area controls as **Inspect Fit**. It also shows where deform weights are missing if the evaluated garment still uses the original vertex indices. A weight warning alone does not explain a collision.

**Create Corrective Copy** uses only **Minimum Gap**, even when Check Pose uses a region. It adds a relative shape key to a duplicate. It can preserve **Keep Shape & Attachments** contacts on a full mesh fit. Only Armature modifiers can be active on the clothing. Keep existing relative keys and turn off **Show Only Shape Key**. Compare the duplicate at zero and one. Choose the duplicate as **Clothing** to check it. Test other poses separately.

### Repair a prefitted garment with Local Wrap

Use **Local Wrap** when the garment is already in the right place and only a small area clips or needs more clearance. Choose **Constrained** under **Advanced Settings**, turn on **Local Wrap**, then click **Fit Clothing (Preview)**. Local Wrap starts from the current placement. It does not align, wrap or smooth the whole garment. Use the normal fit for ring hardware (**Keep Shape & Attachments**).

Set **Minimum Gap** and **Max Edge Change**. Use **Set Minimum Gap** if one group needs a different gap. **Preserve Original Shape** holds its vertices fixed. **Fit Selected Areas** holds vertices outside the selected groups fixed.

Leave **Advanced Settings → Max Opening Change** at 0% to let rims shift without resizing. If shifting alone cannot clear the gap, try the smallest useful limit during Preview. An eligible rim can shift and resize uniformly, but it cannot rotate or warp. The limit caps both widening and narrowing of the opening's minimum width in projection. A rim that touches fixed fabric, a **Keep Connected** seam or a **Move Together** group stays translation-only. A rim that crosses itself or collapses in projection cannot resize. The edge, gap, fold, layer and Apply checks still apply.

If a fold pushes the same patch in opposite directions, Local Wrap looks for a way to clear both sides together. If it cannot find a common outward direction, cancel and move the patch clear of the fold before trying again. Increasing **Max Opening Change** does not resolve opposing pushes on the same triangle.

If a correction clears the body but stretches or compresses an edge too far, Local Wrap can retry by spreading the motion along connected fabric. This automatic retry keeps pins, existing links and any approved rim resize, and uses the same **Max Edge Change**, gap, layer and fold checks.

During this retry, Local Wrap can redirect motion to keep layers that started apart from crossing. It uses the starting geometry, not which way the faces point. It does not move a separate, uncorrected piece just to make room or guess the order of layers that already touch. The retry does not guarantee a fit. Unresolved crossings still block the repair.

A refusal does not prove that no fit is possible. The mesh can still show the last successful Preview. Return to a setting that works, or cancel before adjusting the starting shape or group membership. After each successful change, run **Inspect Fit** and **Compare Wrap** again. Check the rim's size and position from several angles before **Apply Fit**. The checks do not prove placement, layer order or clearance in motion. See the [Local Wrap walkthrough](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#repair-a-prefitted-garment-with-local-wrap) and [Cancel and Remove Fit](#restore-or-cancel-a-fit).

### Check attachments

Use **Check Attachments** beside **Check Pose** or in fitted Preview. Choose the pose you want as your reference before you run it. Use the active protected wrap's pairs or explicitly name an **Accessory** group and its **Support** group for each piece. ECF does not pick a nearby patch for you.

Enter **Frames** as comma-separated whole Blender frame numbers in increasing order. **Subdivisions** adds evenly spaced samples between those frames. **Tolerance (mm)** defaults to 0.1 mm and flags tracking and shape errors for review. It does not set the gap from the body.

Use **Next** and **Previous** to browse snapshots. With viewport overlays on, orange shows the actual hardware and cyan shows the expected hardware position, both in world space. Use the diagnosis to decide what to inspect. If the result is stale, run the check again. **Clear** removes the result for this session.

The check samples simple keyed transforms and Armature deformation in isolation. It does not support drivers, constraints, animated shape keys or unsupported modifier stacks. It makes no edits and does not change whether you can apply the fit. A clear result covers only the measured samples, not the motion between them. See [how to read attachment results](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#check-attachments-across-frames).

 ### Compare bindings

In fitted Preview or after **Apply Fit**, use **Check Attachments** before **Compare Bindings**. Start from the intended reference frame and schedule at least two distinct sample times. The comparison uses the current check's pairs and frames. It reviews one declared pair at a time. If the check lists more than one pair, choose the exact **Accessory** group name.

The clothing needs one enabled Armature modifier that uses vertex groups. ECF withholds changes that would edit locked weights or require binding vertices excluded by an Armature mask.

In **Review Motion**, orange shows **Original** and cyan shows the candidate. ECF lists identical alternatives only once. It also checks held-out midpoints between scheduled samples without using them to propose weights. The result covers only the poses it measured.

Only a resolved candidate can be used with **Create Corrected Copy**. Select it and approve creation. ECF creates an independent copy and leaves the original unchanged. It does not correct the original automatically, retarget the rig, or save the file.

If the review is stale, return to the intended reference pose and run **Check Attachments** again. Open **Compare Bindings** again before approving a copy. See [how to review a binding correction](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Constrained-Fit#compare-bindings-for-an-attachment).

### Restore or cancel a fit

In Preview, use **Undo Last** or **Reset All** to step back through Touch Up without ending the fit. **Cancel** restores the shape from the start of this Preview, including undoing any correction used in Preview. It keeps the earlier Saved fit. If you apply a loose fit, try a tighter fit and cancel, you get the loose fit back. **Remove Fit** can still take you back to the untouched garment. **Apply Fit** replaces the earlier recovery point.

After **Apply Fit**, use **Remove Fit** in Object Mode to return to the saved starting coordinates. Do this before another Preview if you want to start over. Removal also overwrites later edits to vertex positions. It needs the original local mesh without shape keys, with matching topology and vertex order.

You can rename the clothing object or its mesh, even after Apply. A replacement with the old name is not the original. A Saved fit keeps a reference to the mesh, so Blender can show one extra mesh user. Do not make a new mesh copy just to lower that count. If recovery data is missing, use your pre-fit file.

Apply or cancel before saving. Loading a file, Undo and Redo end the live Preview. They do not run **Cancel**. If you reopen a file saved during Preview, choose the garment under **Clothing** and use **Recover Preview** to restore its starting shape and remove its Preview smoothing. This does not resume the sliders. An earlier Saved fit remains available separately.

**Remove Fit** leaves all modifiers in place. If you saved during Preview, inspect the smoothing modifiers after reopening the file. **Replace Previous** removes only smoothing modifiers with a matching Elastic Fit name and type when a new Preview starts. Other non-armature modifiers block Fit, even if their names start with `EFit_`. Review them before using **Clear Blockers**, which deletes them and all shape keys.

If you renamed a Preview smoothing modifier, restore its original name before applying or canceling. A new modifier with the same name does not count as the original. If you cannot restore the original modifier or mesh order, undo back to before Fit.

Use a clothing object that belongs only to this scene and has its own local mesh. **Check Pose** can inspect shared clothing. Fit, live changes, Apply, Clear Blockers and Saved Fit to Shape Key require an independent copy.

If you link the clothing to another scene or create a linked duplicate during Preview, click **Cancel** before you separate the copies. Cancel restores the starting coordinates wherever that mesh appears. **Remove Fit** also restores every object that uses the same mesh.

Fit uses the current pose of the clothing and body. It uses existing bone weights on rigged clothing. It does not create weights or copy them from the body. Use fixed bone weights and single-segment deform bones. Disable bone envelopes and envelope multiplication. Exclusive smoothing keeps unselected vertices in place.

### If Preview stops

- After dragging **Distance from Body**, wait for the new distance to appear in Preview. ECF can combine rapid sidebar changes. **Apply Fit** waits for the result. **Cancel** discards pending changes.
- **Apply Fit** unavailable: turn off **Show Starting Position**. Return to the original scene and view layer. In Object Mode, correct the rejected setting. The garment can still show the last valid fit, not the requested change.
- A repair fails: restore the fitting pose. If a frozen panel already clips, cancel and adjust the starting placement or the selected groups. Do not assume that a larger gap will help.
- Correction review is stale: run **Inspect Fit** again, refocus the area and open **Compare Corrections** again.
- **Use in Preview** fails: if ECF refused the edit or restored the prior shape, fix the reported issue before retrying. If ECF could not restore the prior shape, do not click **Apply Fit**. Try **Cancel**. If Cancel cannot restore the garment, return to your pre-fit file.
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
   - **Pre-Fit** measures from the starting position after placement, before the wrap.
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
  If a bone would start moving a previously unbound group, ECF stops before moving either rig. Check the named mesh. If the group is a mask, give it a name that does not match a bone. If it contains rig weights, check the intended bone before retrying.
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
3. **Test Eyes** adjusts gaze, iris height and lid values. Select the face and choose **Reset Eye Test** to restore the starting values. If you deleted the face, select its rig in Object Mode to restore the eye bones. To move the pivots, reset the test and adjust the eye movement speed. A speed of 0 uses the weighted centers and 1 uses the original eye pivots.

#### Export and cleanup

- In **Import FBX**, choose **Avatar** to skip animation and keep the scene frame rate. Choose **Animated Avatar** to import motion.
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

| Control | Default | Description |
|---------|---------|-------------|
| Local Wrap | Off | Constrained only. Repair local gaps from the garment's current position. |
| Max Opening Change | 0% | Constrained with Local Wrap only. Limits widening or narrowing of eligible rims to 0–20% of their original projected minimum width. |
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

When a fit is active, the panel enters **Preview Mode**. In [Local Wrap](#repair-a-prefitted-garment-with-local-wrap), adjust the gap, edge and opening limits live.

| Control | Live in Preview |
|---------|----------------|
| Fit Amount | Yes |
| Distance from Body | Yes |
| Detail Gap | Yes, for each Classic rigid detail |
| Start Position and Shift Y | No. Use Show Starting Position to inspect the chosen shift. |
| Target Gap and Max Edge Change | Yes, with Classic clipping correction enabled before Preview |
| Minimum Gap, Region Gap and Max Edge Change | Yes, in Constrained. Region Gap needs Set Minimum Gap. |
| Max Opening Change | Yes, in Constrained with Local Wrap |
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

1. Finish Preview and save your file. Use **Save As** for an untitled project. Restart is blocked if unsaved changes would be lost.
2. Open **Update**. If Blender is offline, you can keep fitting without checking for updates. For a manual installation, use a [verified release ZIP](#installation).
3. Download the offered release. Compare the **downloaded** version with the one you want. A new search does not replace a verified download.
4. Review **Save current file before restarting** and **Reopen file after update**. Reopening alone loads the last save. Choose **Restart and Install**. In v1.1.0, canceling a requested save stops the restart.
5. After restart, read the ECF version on **Update**. Reopening the file does not prove that installation succeeded. If you start editing or open a project in the new window, ECF leaves that work in place. If the saved file changed during restart, review it before opening it yourself.

If a checksum is missing or differs, do not install that ZIP. Try a fresh check against the matching release. For a failed restart, see [update recovery](https://github.com/VRC-Staples/Elastic-Clothing-Fit/wiki/Updater#when-the-update-stops).

If Blender closed during an update, check the installed version before retrying. ECF can retry after the previous installer exits. If an older restart still blocks updates, close **all** Blender processes using that profile before moving its `scripts/efit_update_cache/restart` folder aside. Never run a leftover installer script yourself.

For development builds on Blender 5.2 or later, enable **Developer Mode** in the add-on preferences. Change **Use nightly builds** on **Update** and check again. Compare the date and commit with the [nightly build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/nightly). Turn it off for stable searches. This does not downgrade a newer nightly.

## Requirements

- Blender 5.2 or later for v1.1.0. For older versions, see [Installation](#installation).
- A clothing mesh without shape keys or blocking modifiers. Save a separate copy first. **Clear Blockers** asks for confirmation in the panel, then deletes all clothing shape keys and blocking modifiers without applying them. **Cancel** cannot restore them.

## Run offline verification

For contributors: choose **CPython 3.11–3.14** and Blender independently. CI uses Blender 5.2.5 on Windows x64 and Linux x64. Blender uses its own Python. Do not replace it or install the host test packages into Blender.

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
