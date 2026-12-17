# Elastic Clothing Fit

[![CI](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml/badge.svg)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/ci.yml)
[![Nightly Dev Build](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml/badge.svg?branch=dev)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/workflows/nightly.yml)
[![Latest Release](https://img.shields.io/github/v/release/VRC-Staples/Elastic-Clothing-Fit?label=release)](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/latest)
[![Blender](https://img.shields.io/badge/Blender-3.2%2B-orange?logo=blender&logoColor=white)](https://www.blender.org/)
[![License: GPL v3](https://img.shields.io/badge/license-GPL%20v3-blue)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/WyDmWdThXM)

Fit a clothing mesh to a body in Blender. Adjust the fit in Preview before you apply it.

**Minimum Blender version: 3.2.** The current development checkout was verified locally on Blender 5.2.4. That run does not establish compatibility with every earlier version.

A **video tutorial** is available on the [Jinxxy product page](https://jinxxy.com/Staples3D/uvtcA).

See the [patch notes](PATCH_NOTES.md) for unreleased changes and published version history. This README describes the development checkout. Some safeguards below are not in the v1.0.6 release.

See the [AI tooling policy](AIPOLICY.MD) for this project's use of AI tools.

For developer documentation, see the [Wiki](../../wiki).

## Features

- **Fit workflow.** Select a body and a clothing mesh, then click **Fit Clothing**. Use **Advanced Settings** for displacement smoothing, offset fine-tuning, and cleanup.
- **Two fit modes.** Full Mesh Fit fits the entire clothing mesh. Exclusive Vertex Group Fit (EVGF) fits only the vertex groups you specify, leaving the rest of the mesh untouched.
- **Live Preview.** Adjust the fit before applying it. The Preview stays with the scene, clothing object, and mesh that started it, even if you rename the object.
- **UV preservation.** With **Preserve UVs** on, **Apply** restores the recorded UVs. If the face-corner order changed, **Apply** refuses rather than restoring UVs to the wrong corners.
- **Preserve Group.** Exclude vertex groups from fitting (e.g. waistbands, collars) with smooth blending at the border.
- **Proximity Falloff.** Scale the fit effect by how close each clothing vertex is to the body. Vertices far from the body receive less (or no) displacement. Supports per-vertex-group overrides with independent Mode, Start, End, and Curve settings per group.
- **Crease smoothing.** Automatically softens sharp pinches in tight areas (like between legs) while leaving smooth regions untouched.
- **Live smoothing.** Preview shape correction and extra smoothing as modifiers. **Apply** bakes them into the mesh.
- **Offset fine-tuning.** Per-vertex-group offset overrides (0-1000%) for precise local control of the body gap.
- **Hull Fit.** Optional convex-hull proxy of the body fills concave regions (crotch, inner thigh, armpits) so clothing conforms to the body center instead of being pulled toward individual limbs.
- **Preserve-follow performance.** Live adjustments reuse the neighbor lookup for the current Preview. A change to the effective neighbor count or search backend rebuilds the lookup. The add-on tries Rust first, then `pykdtree`, then Blender's KDTree.
- **Safe restoration.** **Cancel** restores the coordinates from the start of the current Preview. **Remove Fit** restores a matching Saved fit after Apply, even after reopening the file. See [restore or cancel a fit](#restore-or-cancel-a-fit) for the limits.
- **Reset Defaults.** One-click reset of all sliders to default values.
- **Update checker.** The add-on checks for updates when Blender starts with a user interface. It verifies the release's SHA-256 checksum before offering **Restart and Install** and checks the staged copy again before installing. See [update the add-on](#update-the-add-on).
- **Mesh and armature tools.** Utilities for splitting meshes (by loose parts, material, or vertex group), joining meshes, displaying armature settings, and merging armature hierarchies.

## Installation

Starting with the next release, Elastic Clothing Fit supports Windows x64 and Linux x64 only. It no longer supports macOS.

1. Download the `ElasticClothingFit-v<version>.zip` asset from [Releases](../../releases).
2. In Blender, open **Edit > Preferences > Add-ons**.
3. Use **Install from Disk** (called **Install** in older versions) and select the ZIP.
4. Enable **.Staples. Elastic Clothing Fit** in the add-on list.

The panel appears in **View3D > Sidebar (N) > .Staples. ECF**.

The release ZIP includes native Preserve-follow libraries for both platforms. You do not need to install Rust. If the native library cannot load, the add-on can still use `pykdtree` during the transition. The bundled Python wheels are deprecated. Leave existing installations in place because other add-ons can use them.

## Usage

### Panel layout

The panel has three tabs in the sidebar:

- **Fit** - Fitting workflow (default). Includes a toggle for Exclusive Vertex Group mode.
- **Tools** - Mesh and armature utilities
- **Update** - Update checker

Tab switching is disabled while a preview is active.

### Fitting Clothing

1. Select the **Body** and **Clothing** meshes in the panel
2. Click **Fit Clothing**. The fit runs and enters **Preview Mode**
3. In Preview Mode, adjust the live controls in **Fit Settings**, **Shape Preservation**, **Preserve Group**, and **Advanced Settings**:
   - **Fit Amount.** How far clothing moves toward the body (0 = none, 1 = full snap)
   - **Offset.** Gap between fitted clothing and body surface
   - **Elastic Strength / Iterations.** Shape correction visible live in the viewport
   - **Laplacian Smooth.** Toggle and tune extra smoothing visible live in the viewport
   - **Displacement Smoothing.** Controls for crease softening (under Advanced Settings)
   - **Proximity Falloff.** Scale the fit by body distance (under Shape Preservation, a top-level section)
   - **Offset Fine Tuning.** Per-vertex-group offset multipliers (under Advanced Settings)
4. Click **Apply** to finalize (bakes smoothing) or **Cancel** to revert

> **Note:** To change **Proxy Resolution**, **Preserve UVs**, **Hull Fit**, or the selected groups, end the Preview and fit again.

### Restore or cancel a fit

**Cancel** returns the clothing to its coordinates at the start of that Preview. If you fit a garment again after Apply, Cancel restores the previously applied shape, not the shape from before the first Fit.

After Apply, use **Remove Fit** in Object Mode to restore the saved original coordinates. It requires the same mesh data, topology, and vertex order. If you renamed the mesh data-block, restore its original name first. Older Saved fits that lack vertex identities cannot be restored with Remove Fit. Use a copy saved before fitting if one is available.

**Remove Fit** leaves all modifiers in place. If you saved during Preview, inspect the smoothing modifiers after reopening the file. **Replace Previous** removes only smoothing modifiers with a matching Elastic Fit name and type when a new Preview starts. Other non-armature modifiers block Fit, even if their names start with `EFit_`. Review them before using **Clear Blockers**, which deletes them and all shape keys.

If you renamed a Preview smoothing modifier, restore its original name before applying or canceling. A new modifier with the same name does not count as the original. If you cannot restore the original modifier or mesh order, undo back to before Fit. If another object owns a Saved fit on the same mesh, make the clothing mesh single-user or unlink the shared copy before fitting.

### Fit Mode

The **Fit** tab supports two modes, toggled with the **Exclusive Vertex Group Mode** button:

- **Full Mesh Fit** (default) - the entire clothing mesh is fitted to the body. Use the Preserve Group to lock specific areas such as waistbands or collars.
- **Exclusive Vertex Group Fit** - only the vertex groups you list are fitted. Everything else on the mesh stays exactly where it is, with no follow blending needed.

The mode resets to Full Mesh Fit after Apply or Cancel.

#### Using Exclusive Vertex Group Fit

EVGF is useful when you want to fit specific panels or regions of a garment without touching the rest of the mesh at all.

1. Click the **Exclusive Vertex Group Mode** toggle in the Fit tab
2. Click **Add Group** in the **Groups to Fit** list
3. Select a vertex group from the clothing mesh
4. Set the **Influence** slider for that group (0-1000%):
   - **100%** - neutral, uses the base offset
   - **0%** - pulls those vertices flush to the body
   - **200%** - doubles the gap from the body
5. Add as many groups as needed; only vertices in those groups will be moved

Vertices outside the listed groups are completely frozen and are never touched by the fit.

### Preserve Group

To keep parts of the clothing in place (e.g. a waistband):

1. Create a vertex group on the clothing with weight on the vertices to preserve
2. Select that group in the **Preserve Group** dropdown
3. Preserved vertices will follow the fitted mesh smoothly based on **Follow Strength**

Preserved vertices are not fitted directly. Instead, they follow the movement of nearby fitted vertices with weighted blending, so the border between preserved and fitted areas stays smooth. Preserved vertices are never directly affected by Offset Fine Tuning — they follow the base shrinkwrap displacement only.

### Proximity Falloff

Proximity Falloff scales the fit effect based on how far each clothing vertex is from the body surface. Vertices close to the body receive the full displacement. Vertices already far away receive less (or none at all). This is useful for loose garments where only the parts near the body need to conform.

1. Expand **Shape Preservation** (a top-level collapsible section)
2. Enable **Use Proximity Falloff**
3. Set **Start** and **End** distances in clothing-local units. With End above Start, vertices at or below Start get full effect and vertices at or above End get no effect. The selected curve controls the transition.
4. Choose a **Curve** shape: Linear, Smooth, Sharp, or Root
5. Choose a **Mode**:
   - **Pre-Fit** - distances are measured before the fit runs (based on the original clothing position)
   - **Post Shrinkwrap** (default). Measure from the positions after the shrinkwrap step.

**Mode**, **Start**, **End**, and **Curve** update during Preview. Fit records both distance measurements, so changing the mode does not require another fit.

#### Tune Per Group

Enable **Tune Per Group** to assign each vertex group its own independent proximity settings:

1. Enable **Use Proximity Falloff**, then enable **Tune Per Group**
2. Click **Add Group** and select a vertex group from the clothing mesh
3. Set the **Mode**, **Start**, **End**, and **Curve** for that group independently
4. Add groups as needed. If a vertex belongs to more than one listed group, the last matching entry wins.
5. Vertices outside the listed groups receive full proximity weight (1.0).

Finish the Preview before changing the configured group list. If you edit vertex membership in Blender, fit again to refresh the cached weights.

### Post-Fit Options

These options can be set before fitting or adjusted during preview, and are finalized when you click **Apply**:

- **Shape Preservation.** Keeps the clothing closer to its original silhouette after fitting. Strength and iteration count can be adjusted live during preview.
- **Laplacian Smooth.** An extra smoothing pass to clean up small surface irregularities. Can be toggled on/off and tuned live during preview.

### Tools Tab

The **Tools** tab provides mesh and armature utilities independent of the fitting workflow:

- **Armature Display.** Set the active armature's display style and **In Front** setting.
- **Merge Armatures.** Pick the armature to keep under **Base** and the donor under **To Merge**. With **Merge Bones** off, the tool reparents the donor's child meshes without merging bones.
- **Mesh Split** — separate a mesh object into multiple objects by loose parts, material, or vertex group
- **Mesh Join** — join multiple mesh objects into a single object, with optional merge-by-distance

### Offset Fine Tuning

Available under **Advanced Settings**, this lets you override the body gap for specific areas of the clothing:

1. Expand **Advanced Settings** and scroll to **Offset Fine Tuning**
2. Click **Add Group** to add an entry
3. Select a vertex group from the clothing mesh
4. Set the **Influence** slider (0-1000%):
   - **100%** - No change from the base offset (neutral)
   - **0%** - Those vertices are pulled flush to the body surface
   - **200%** - Those vertices are pushed twice as far as the base offset
   - Values above 200% push vertices progressively further out, up to 10x the base offset at 1000%
5. Add as many groups as needed; click the minus button on an entry to remove it

Influence sliders update during Preview. End the Preview before adding or removing entries or changing which vertex group an entry uses.

**Interaction with Preserve Group.** Offset fine-tuning only affects the fitted vertices it is assigned to. Preserved vertices always follow the base fit displacement and are never moved by offset fine-tuning, even if the two groups are near each other.

## Slider Reference

| Slider | Default | Description |
|--------|---------|-------------|
| Fit Amount | 0.67 | How far clothing moves toward the body |
| Offset | 0.005 | Gap between clothing and body |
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
| Use Proximity Falloff | Off | Enable falloff scaling by body distance |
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

To switch channels, enable Developer Mode in Blender Preferences and toggle **Nightly Dev Build (Possibly Unstable)** in the **Update** tab. Turn it off to return to stable.

## Requirements

- Blender 3.2 or newer.
- A clothing mesh without shape keys or blocking modifiers. If Blender shows a blocker warning, review it before using **Clear Blockers**. That command removes or applies mesh data.

## Run offline verification

Use Python 3.11 and Blender 5.2.5 in a trusted checkout. For the full run, [prepare the verification tools](.agents/skills/elastic-clothing-fit/SKILL.md#prerequisites-by-group) first. These include Java and TLC, Lean, Hypothesis, NumPy, pytest, PyYAML and the host Rust library. Blender users do not need them to run the add-on.

```sh
python -B tools/check_project_contracts.py
```

If Blender is not on `PATH` or in `BLENDER_PATH`, pass its executable path with `--blender`. Open the printed `index.html` path to inspect measurements, results and skips. The runner uses generated meshes. It installs a temporary test ZIP only in disposable Blender profiles.

For the garment measurements alone, use `--check quality --log-dir artifacts/garment` with a new output folder. This needs only Python and Blender. See the [feature map](.agents/skills/elastic-clothing-fit/COVERAGE.md) for the limits of each check.

## License

This project is licensed under the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0.en.html). See [LICENSE](LICENSE) for details.

See [TERMS.md](TERMS.md) for full terms of use, including the no-warranty disclaimer, redistribution rules, and auto-updater network notice.
