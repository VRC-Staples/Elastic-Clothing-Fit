# Elastic Clothing Fit release checklist

Start at the first open box. Record the build ID and evidence beside each completed item. If the build changes, reopen the affected items. Keep the v2 redesign separate from this release.

## Blender 5.2 transition — BLOCKED, do not publish

RC1 predates the new minimum. Its ZIP, hosted checks and installation results do not qualify the new candidate.

- [ ] Freeze a new candidate. Confirm `BLENDER_MIN=5.2.0` in both release channels and check the [legacy installer](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6) for Blender 3.2 through 5.1.
- [ ] Run the [release checklist](.github/release-checklist.md) on that exact ZIP. Repeat installation, upgrade, fallback and reserved garment checks on Windows and Linux.

## v1.1.0 RC1 — BLOCKED, do not publish

Private [readiness report](artifacts/release-readiness/index.html) · [archive identity](artifacts/release-readiness/rc1/identity.json) · [artist tasks and recording plan](artifacts/release-readiness/artist-plan.md). The following results supersede earlier runs only for the cases repeated here.

- [x] Freeze the local payload on `dev` base `6005e37118fb378ab3dd2b001b89d85f277256cc` plus uncommitted changes. This base is **not** the tested revision. Member manifest digest `f66eab4e2d3608937f44780e44f4da2d869ce841303ac917d024d6be347bc37d`. `artifacts/release-readiness/rc1/ElasticClothingFit-v1.1.0.zip` SHA-256 `efb7c67ce4a5598c7630301f13aa0969c6ff4d36c7bd431efcd836a205a6733c`. Requalify any replacement archive, including a CI rebuild.
- [x] On Windows x64, Blender 5.2.5, pass 29/29 verification groups and 101 CLI tests. The regional test and reporting changes invalidated the first suite fingerprint. Use the [refreshed receipt](artifacts/release-readiness/rc1/refresh/installed-suites.json), not the original. Rerun five affected groups (24 unselected), including 340 host tests and 828 installed checks in seven suites, without skips. In a separate fallback run, three groups passed and 26 were not selected. The native-only batch check skipped there and ran with native support. Repeat all 12 named clearance cases on both paths.
- [x] Test a clean install, v1.0.6 upgrade and offline handoff. Reject a replaced download, then install the verified copy and check all installed files in a fresh process. Older Saved fits without mesh identity cannot safely restore. Keep the pre-fit file. This was not an online Update button test.
- [x] Repeat 12 pilot, 63 expanded Classic and 75 Constrained cases on the installed ZIP. All 86 previously applied results matched run 04 exactly. Three more Constrained fits applied. All 89 matched Preview and restored on Remove. All 12 pilot files reopened correctly. Repeat Classic directly on all 30 unrepaired E-Girl and Panda inputs separately.
- [x] Compare three additional garments on two bodies against v1.0.6 after freezing. Classic applied six. Constrained applied four and refused two. Do not add these to the 150 cases or reuse them for tuning. The MakeHuman lace skirt had 81 Classic crossing triangles instead of 12, but less material distortion. See `matrix/diagnosis.json` in the private report folder. Disabling the extra smoothing hurt the shirt. Do not change defaults based on one garment.
- [ ] **Fit quality:** review 16 Classic regressions against run 01 and the new skirt regression. Compare each original and fitted garment on the original body in the same fitting pose. Of 75 Classic results, only four had no detected body crossings. Of 14 Constrained results with no body crossings, eight had new fabric overlap flags, including two between separate pieces. Judge the actual layers, not just the body gap. Keep Start Position off and leave Trial 29 out.
- [ ] **Rights and human review:** resolve the missing asset terms, conflicting jeans notices, separate Julius and Pochi terms and approved demonstration assets. All open clothing, contact, reference and artist tasks below require suitable inputs or human judgment. Review both recordings, audio, captions and credits before approval.
- [x] **Validation only:** opened [draft PR 3](https://github.com/VRC-Staples/Elastic-Clothing-Fit/pull/3) from `validation/ecf-1.1.0-rc1` at `e1efbf32115f5fef16fba393041d6b165816d216` against `main` at `6f93a4e67ba55f4d4ae25e3ba31e48caded8d01a`. The isolated checkout matched RC1 sources and passed lint, the installed receipt validator and [three local groups](artifacts/release-readiness/rc1/validation-branch/index.html). The local ZIP predates this commit. No merge or publication approval.
- [x] **Hosted validation:** [CI run 50581515641](https://github.com/VRC-Staples/Elastic-Clothing-Fit/actions/runs/50581515641) passed all 14 jobs. The [test merge](artifacts/release-readiness/ci-50581515641/merge.json) and PR head have the same tree. Windows and Linux passed Blender 3.2.0 smoke checks and all eight full rows. Each full row passed 828 installed checks in seven suites without skips. The receipts match the platform, Blender version, suite fingerprint and [CI ZIP](artifacts/release-readiness/ci-50581515641/downloads/addon-3c1a9408ed651d545822cd96a8f60f1d62353cfe/ElasticClothingFit-v1.1.0.zip) SHA-256 `ca53b0a783507f51cf84fdae612240008f8cb1427e705ab38c858a47e0bdb491`. LF and CRLF checkouts reproduced the Linux and Windows fingerprints respectively.
- [ ] **Candidate identity and recovery:** the CI ZIP differs from the local ZIP in the Windows DLL and its manifest. Repeat affected private tests on the exact distribution build. Verify upgrades and interactive recovery on supported installations, including cancelled saves and an end-to-end restart on a test machine.
- [ ] **Publication:** approval, publishing and post-publication checks remain separate. Do not merge, push, tag or distribute without explicit authorization. See the [release gates](.github/release-checklist.md).

## 1. Test real clothing on different bodies

### Current priority: fit quality on original bodies

- [x] Keep the tested build labeled 1.1.0 RC1. Decide the public version before the next build. Consider 2.0.0 if the release drops macOS support and cannot restore older Saved fits. Do not rename a tested ZIP.
- [x] Keep existing safety limits and checks. Add coverage only for a demonstrated failure or a mathematical rule that affects a real decision. Do not add another solver, proof suite or garment-specific control for this comparison.
- [x] Compare the long skirt and shift dress on five original bodies. Compare the reserved lace skirt separately, without changing its original score. Use the [CI ZIP measurements](artifacts/release-readiness/ci-50581515641/loose/comparison.json), [Blender log](artifacts/release-readiness/ci-50581515641/loose/blender.log) and [matched views](artifacts/release-readiness/ci-50581515641/loose/). These are 33 Classic fits, not 33 independent garments.
- [ ] Review the [Daemon neckline](artifacts/release-readiness/ci-50581515641/loose/Daemon-dress_shift.png), [Panda rear hem](artifacts/release-readiness/ci-50581515641/loose/Panda-skirt_full_long.png) and [E-Girl waistband](artifacts/release-readiness/ci-50581515641/loose/Egirl-skirt_full_long.png) on posed copies. Check the [Panda dress](artifacts/release-readiness/ci-50581515641/loose/Panda-dress_shift.png) for remaining breakthrough. Compare the same poses and cameras. Inspect the actual folds behind the overlap flags.
- [x] Compare the [fluted dress, flapper dress and tiered skirt](artifacts/release-readiness/ci-50581515641/independent/comparison.json) on MakeHuman, Daemon, E-Girl and Panda. Keep Classic defaults. Smooth Pre-Fit falloff (0–50 mm here) with automatic correction preserved the flare better than automatic correction alone, but none of the 12 fits cleared the body.
- [x] Reject stronger global settings as a general fix. Compare [Panda](artifacts/release-readiness/ci-50581515641/local-spacing/Panda-tier_skirt.png) and [E-Girl](artifacts/release-readiness/ci-50581515641/local-spacing/Egirl-tier_skirt.png). Rows: 67% at 5 mm, 67% at 10 mm, 100% at 5 mm, then 67% at 5 mm with a feathered rear hip group at 200% Influence. All use Pre-Fit and automatic correction. Orange marks nearby body in front of fabric, not a confirmed crossing. Inspect the folds even when the orange disappears.
- [x] Screen [Panda's dress](artifacts/release-readiness/ci-50581515641/poses/Panda-dress_shift.png) and [E-Girl's skirt](artifacts/release-readiness/ci-50581515641/poses/Egirl-skirt_full_long.png) on the original rigs. Rows: rest, 15° chest bend, 25° left leg lift. Keep the same clothing weights across fits, estimated from the nearest body triangle before fitting. These are not artist weights. [Daemon has no armature](artifacts/release-readiness/ci-50581515641/daemon-inventory/blender.log).
- [x] Compare the tiered skirt on Panda and E-Girl. A [backward shift](artifacts/release-readiness/ci-50581515641/hip-start/comparison.json) moved clipping to the front. [Extra room at the back and sides](artifacts/release-readiness/ci-50581515641/hip-room/comparison.json) reduced body crossings but added folds on Panda. [Fit Selected Areas](artifacts/release-readiness/ci-50581515641/hip-selected/comparison.json) kept the lower tiers fixed but left more body crossings. Keep the existing defaults.
- [x] Inspect [Panda at rest](artifacts/release-readiness/ci-50581515641/hip-poses/Panda-rest.png), [Panda stepping](artifacts/release-readiness/ci-50581515641/hip-poses/Panda-step.png), [E-Girl at rest](artifacts/release-readiness/ci-50581515641/hip-poses/Egirl-rest.png) and [E-Girl stepping](artifacts/release-readiness/ci-50581515641/hip-poses/Egirl-step.png). Rows: original start after fitting, extra room after fitting, then changes. Blue marks fabric that now covers the body. Red marks body that now shows in front. Yellow marks lost fabric coverage. These views use estimated weights.
- [x] Isolate the folds on the tiered skirt. [Displacement smoothing](artifacts/release-readiness/ci-50581515641/skirt-smoothing/comparison.json) added most of the extra overlaps, not the corrective modifier. [Turning it off](artifacts/release-readiness/ci-50581515641/skirt-blends/comparison.json) left more distorted fabric. Keep the current defaults.
- [x] Reject global inverse-length averaging. Inspect [Panda’s skirt](artifacts/release-readiness/ci-50581515641/skirt-edge-trial/Panda-room.png), [E-Girl’s skirt](artifacts/release-readiness/ci-50581515641/skirt-edge-trial/Egirl-room.png) and [Panda’s flapper dress](artifacts/release-readiness/ci-50581515641/skirt-edge-trial/Panda-flapper_dress_1.png). Rows: current fit, experimental fit, changes. Red marks new body exposure and blue marks recovered coverage where both garments project. Yellow marks lost fabric coverage and violet marks gained coverage.
- [x] Test half and full reductions only at new overlaps. [Before automatic correction](artifacts/release-readiness/ci-50581515641/fold-local/Egirl-room-half.png), the change spread beyond those faces and exposed more of E-Girl’s hips. [After correction](artifacts/release-readiness/ci-50581515641/fold-after/Panda-room-half.png), the rims and unrelated vertices stayed fixed, but Panda’s skirt still had visible clipping. Neither reduction helped E-Girl’s skirt. Keep both experiments out of the add-on.
- [x] [Check existing weights and armature bindings](artifacts/release-readiness/ci-50581515641/weight-preservation/results.json) through Preview, Apply, Cancel and Remove Fit on a generated sleeve with both solvers. Fit changes coordinates. Weight transfer and painting are out of scope.
- [x] Inspect the [upper skirt and separate tiers](artifacts/release-readiness/fitting-pose/index.html) in the fitting pose. Extra hip room exposed new patches below the rear tier on Panda. Keep placement manual. Constrained at zero Fit Amount preserved tier order in the two mini skirts, but three other garments reached the edge limit. Keep the defaults.
- [ ] Confirm intended folds and openings with the garment author. Treat other poses as diagnostics. Compare identical weights before attributing clipping in another pose to Fit.

The original and independent garment comparisons show the input, Classic defaults, Reduce Clipping Automatically, then automatic correction with Proximity Falloff (Pre-Fit, Smooth, 0–50 mm). The spacing and pose images use the row orders above. The views use the same scale within each case.

On the ten main pairs, the three fits had 4,312, 2,812 and 2,369 crossing triangles in total. The combination lowered the share of distorted fabric on each pair. Only two pairs had zero body crossings with the combination. On the Daemon dress, adding falloff raised crossings from 437 to 439 and new fabric overlap flags from 41 to 54. On the Panda skirt, the crossing count stayed at 164 but the rear hem warning grew. Keep both controls optional.

The [reserved lace skirt](artifacts/release-readiness/ci-50581515641/loose/MakeHuman-skirt_full_lace_ruffle.png) had 81, 3 and 0 body crossings. The last fit still had ten new fabric overlap flags. Do not count this as a visual pass.

### Earlier development measurements (run 04 and focused trials)

- [x] Trial 29, `dev` 6005e37 plus sources listed in `artifacts/wardrobe/transfer29/summary.json`: compare 144 coordinated moves with full relaxation at 12 matched starts. Every move introduced over-limit faces and none settled. Three accepted controls matched exactly; ten cases refused. Stop this search. Keep the experiment out of the add-on. See `artifacts/wardrobe/transfer29/index.html` and `lean.log` for the separate linear gap bounds. The bounds do not prove physical infeasibility.

Local evidence: `artifacts/wardrobe/run04/index.html`, `matrix.csv`, `alignment.json` and `checkout.sha256`. See `artifacts/verification/wardrobe04/index.html` for the ten selected checks. Keep the meshes and reports private.

- [x] Compare both solvers on all 150 cases in Blender 5.2.5. Match the inputs and settings to run 01. All 86 applied fits matched Preview and restored the original coordinates on removal. All 12 pilot files passed the reopen check.
- [x] Check shape and separation independently. Classic reduced the 95th percentile edge change on 50 pairs and increased it on none. Maximum separation stayed unchanged on all 23 pairs with nearby disconnected parts. Proximity alone does not identify attachments.
- [x] Test front-to-back alignment separately on three tops and five bodies. It reduced crossing counts on 12 pairs but increased them on three. Do not apply it automatically.
- [x] Compare the [16 Classic pairs and the reserved lace skirt](artifacts/release-readiness/fitting-pose/index.html) on the original bodies. The MakeHuman long skirt and shift dress and the Daemon halter exposed more body on all four sample grids. Check the front of the lace skirt separately from the back.
- [x] [Compare Classic falloff and smoothing](artifacts/release-readiness/fitting-pose/classic/index.html) on those four garments. Keep the defaults. For the two skirts, inspect the upper front band with Pre-Fit from 0 to 25 mm and Smooth Passes at zero.
- [x] [Check the shift dress underarms and halter neckline separately](artifacts/release-readiness/fitting-pose/classic/local/index.html). The selected upper and rear panels kept the shift’s underarm folds fixed. The halter required a change to the starting collar and back. Keep these adjustments manual.
- [ ] Review compression at the shift shoulder and the changed halter opening before accepting either silhouette. A clear body does not establish that the shape is right.
- [x] Investigate the 64 run 04 refusals. RC1 left 24 gap, 21 fold, 14 edge and two fabric crossing refusals. All 61 left the input unchanged. These are solver outcomes, not proofs of infeasibility. Keep the limits intact.
- [x] Test **Start Position** in Preview. On the 15 matched Classic fits, Auto reduced crossing counts on 11 pairs, increased them on three and tied on one. Apply matched Preview exactly. Cancel and Remove Fit both restored the unshifted coordinates on all 15. See `artifacts/wardrobe/alignment01/summary.html` and `artifacts/verification/alignment02/index.html`.
- [x] Investigate all three Auto regressions. In Blender 5.2.5, Classic kept the original placement for the Shingox hoodie and MakeHuman T-shirt. Half the proposed shift (+8.85 mm) reduced the Daemon T-shirt from 478 to 451 intersecting triangles. Disabling smoothing alone did not fix any of the three.
- [x] Compare the revised Classic Auto with Off on 15 matched pairs. Six had fewer intersecting triangles on the original body and nine tied. None increased peak or summed inward vertex distances on the fitting body. All 15 matched Preview on Apply and restored the original on Cancel and Remove Fit. See `artifacts/wardrobe/alignment02/summary.html`, `comparison.json`, `checkout.sha256` and `artifacts/verification/alignment03/index.html`. Keep these local. This supersedes the earlier Auto measurements above.
- [x] Compare Manual with Auto on the E-Girl hoodie. Manual at −3.81 mm cut crossings from 518 to 291 and peak inward depth from 12.86 to 10.16 mm, but the sum of inward distances rose from 199.84 to 281.91 mm. Auto kept the unshifted fit. These vertex samples do not measure area or visibility.
- [x] Test **Reduce Clipping** on three tops and five original bodies in Blender 5.2.5. Use the same start position for each pair. Mark crossings, inward vertices and one ring of neighbors. Exclude nearby points on separate pieces. Twelve fits had fewer crossing triangles and three tied (6,960 to 6,688 total). No unmarked vertex moved relative to the control. The largest edge change from the correction was 17.73% at a 20% limit. Apply matched Preview. Cancel and Remove Fit restored all 15 originals.
- [x] Compare repaired shells with the original targets. On the Panda shell, the sweater and T-shirt each gained three crossings against the original body. With the original body as the target, the sweater improved and the T-shirt tied. Do not use a shell result as evidence of clearance on the original. See the local `artifacts/wardrobe/local01/summary.html`, `sections.html`, `comparison.json`, `direct.json` and `artifacts/verification/local01/index.html`.
- [x] Trace the Shingox hoodie near vertex 101 and sweater near vertex 433. On the hoodie, a 0.246 mm edge limited the whole group. The first step within the edge limit added nine crossings. Local lift reduction cut crossings from 486 to 427 on the hoodie and from 442 to 366 on the sweater.
- [x] Compare the revised **Reduce Clipping** with the previous correction on the same 15 original-body fits. Ten improved and five tied (6,688 to 5,021 crossing triangles). Neither peak nor total sampled inward depth increased on any pair. No triangle flipped relative to the smoothed control. The largest edge change was 19.53% at the 20% limit. Unmarked vertices stayed fixed. Apply matched Preview. Cancel and Remove Fit restored the originals. See `artifacts/wardrobe/local04/comparison.json` and `artifacts/verification/local04/index.html`.
- [x] Compare the Shingox openings separately. The hoodie rim shortened from 150.6 to 145.3 mm. The sweater rim grew from 255.9 to 281.3 mm. In a separate one-sided placement trial, shifting the starting sleeve reduced local peak depth on both garments. The sweater gained seven crossings overall. Do not automate that shift. See `artifacts/wardrobe/local04/summary.html` and `placement/`.
- [x] Compare **Reduce Clipping** with the previous correction on the same 15 Classic fits in Blender 5.2.5. Of 75 closed boundaries with marked vertices, 27 came closer to the original perimeter and bends. The other 48 did not change. The largest center shift was 0.131 mm rounded up. The largest edge change from the smoothed fit was 19.71% at a 20% limit. Apply matched Preview. Cancel and Remove Fit restored the originals.
- [x] Check individual triangles on the original bodies and between clothing layers. Reject the first trial: three hoodies gained new overlaps. In the revised trial, the outline step added no crossed clothing triangles against the body and no new overlapping triangle pairs without shared vertices. Body crossings fell from 5,021 to 5,018. See `artifacts/wardrobe/opening02/outline.json`, `contacts.json`, `comparison.json`, `checkout.sha256` and `artifacts/verification/opening02/index.html`.
- [x] Compare both sleeve openings with the original Shingox arm sections in Blender 5.2.5. Test placement separately from selecting the clipping area again. After both changes, the hoodie, sweater and T-shirt had no rim edges crossing the body, down from 4, 6 and 6. The tilted T-shirt rims still crossed the arm outlines in projection.
- [x] Check the rest of each garment before adopting the placement. The sweater had 400 crossing triangles with its old selection and 301 after reselection, versus 366 before moving it. The new fit introduced 45 different pairs of overlapping clothing faces. The hoodie introduced three. Keep automatic placement unchanged.
- [x] Identify the shoulder, elbow and wrist on both sides of the E-Girl and Panda rigs. Use named joints in the neutral pose. Shingox arm sections remain estimates.
- [x] Test sleeve placement with the torso fixed. On the Panda sweater, both cuffs came within 0.24 mm of the estimated targets. Crossing triangles rose from 371 to 471. Reject the full move on all six fits.
- [x] Screen 144 local adjustments on the six fits. Five small adjustments passed on three fits. None cleared the whole garment. Keep automatic placement unchanged. See `artifacts/wardrobe/rigmarks01/index.html`.
- [x] Test a gradual sleeve adjustment along connected edges with the torso fixed. Check the shortest edges and the shoulder transition on six fits at four strengths. Reject all 24 moves: 21 introduced new crossed triangles and the other three exceeded 20% edge change. Keep automatic placement unchanged. See `artifacts/wardrobe/connected02/sleeve.json`.
- [x] Test local lifts instead of moving whole sleeves. On 15 matched Classic fits, 14 improved and the clear fit stayed clear. Crossed garment triangles fell from 5,018 to 3,464. The extra lifts left borders and unmarked vertices fixed. No new garment triangles crossed the body, and no new pairs of nonadjacent clothing triangles overlapped. See `artifacts/wardrobe/connected02/index.html` and `artifacts/verification/connected02/index.html`.
- [x] Time Preview on the E-Girl hoodie and T-shirt. Compare three starts and six Target Gap changes per garment after warm-up. Median slider time fell from 534 to 239 ms and from 212 to 185 ms, respectively. All 15 matched Classic fits kept identical coordinates and contact IDs. See `artifacts/wardrobe/visibility01/index.html`.
- [x] Test overlap protection on 15 matched Classic fits. The previous correction added 212 overlapping polygon pairs relative to smoothing alone. The revised correction added none. It left 3,601 triangles crossing the body instead of 3,464. See `artifacts/wardrobe/guard02/layers.json`.
- [x] Test **Reduce Clipping** on all 75 garment and body pairs in Blender 5.2.5. Compared with smoothing alone, 69 fits had fewer crossing triangles and six tied. Nine had no detected crossings. The correction added no overlapping pairs of nonadjacent polygons or inward vertices. Apply matched Preview. Cancel and Remove Fit restored all 75 originals. See `artifacts/wardrobe/guard02/index.html` and `artifacts/verification/guard02/index.html`.
- [ ] Inspect the remaining clipping at the recorded vertex and triangle IDs on the original bodies. Check both sides and distinguish intended overlaps from visible breakthrough. Keep Start Position off by default.
- [ ] Confirm attachment placement on garments with artist-marked contacts. Test the original body as well as any repaired shell.

Classic had four results without detected contact and Constrained had 11. No previously clear pair lost that status. These screens do not establish visual quality.

### First benchmark: review the results before release

Local evidence: `artifacts/wardrobe/run01/index.html` and `matrix.csv` in the same folder. The run used Blender 5.2.5 and the working copy of `dev` at `6005e37`. The evidence folder contains the source hashes. Keep the folder private.

- [x] Run the Classic pilot on E-Girl, Panda and MakeHuman. Use a T-shirt, wool pants, a hoodie and a strap set.
- [x] Expand Classic to 15 garments on five bodies. Include DaemonBase and Shingox.
- [x] Run Constrained on the same 75 inputs. Compare input hashes, Preview, Apply and removal.
- [x] Repeat Classic on both original open bodies. All 30 results still had intersections.
- [x] Inspect the aligned wool pants and correct five zero-area triangles on separate copies. Three coincident vertex pairs shared zero-length edges. Welding only those pairs changed neither the five Classic crossing counts nor the Constrained outcomes. Keep the original baseline.
- [x] Compare the E-Girl hoodie with the artist version in the same rig frame. The local sleeve adjustment left median shoulder, chest and back clearance unchanged. The largest median difference was at the shoulders (4.9 mm less clearance).
- [x] Compare front and back views of the E-Girl hoodie. Both fits show skin at the center opening. Only the ECF fit shows exposed patches on both front shoulders.
- [x] Trace the E-Girl hoodie patches to individual garment faces. The new Classic correction cleared the measured shoulder and front chest zones (21 and 67 crossing triangles) without closing the center opening. The full hoodie still has 161 crossing triangles. See `artifacts/wardrobe/connected02/summary.json`.
- [x] Inspect all 161 remaining E-Girl hoodie crossings on the original body from 12 directions. In at least one view, 67 faces showed both fabric and the intersecting body surface. These included 32 cuff, 25 lower back, five neck and five side faces. The other 94 remain unresolved. See `artifacts/wardrobe/visibility01/trace.json`.
- [x] Repeat the 12 views after overlap protection. The cuff count fell from 32 to 22 faces with both body and fabric visible. The lower back count rose from 25 to 35. All nine spacing trials that reduced lower back crossings added fabric overlaps relative to the original smoothed fit. Do not use these settings as defaults.
- [x] Trace the ten lower back overlap pairs before Preview smoothing. At 67% fit and 5 mm spacing, three pairs crossed before displacement smoothing and ten crossed after it. Removing spacing cleared those ten but increased whole-garment body crossings from 598 to 1,093. See `artifacts/wardrobe/transfer01/stages.json`.
- [x] Test moving the fold together while holding the surrounding fit fixed through Apply. In one Classic experiment on the E-Girl hoodie, crossing triangles fell from 183 to 127. All ten watched pairs cleared. None of the 11 mirrored vertex pairs ended in reverse order. This is not in the add-on. See `artifacts/wardrobe/transfer01/index.html`.
- [x] Test automatic fold correction on 15 garments and five bodies in Blender 5.2.5. All 75 Classic controls matched the earlier fits. The detector found 14 candidates. Thirteen added body contacts, even though eight reduced the total crossing count. The other 61 fits had no candidate. See `artifacts/wardrobe/transfer02/index.html`.
- [x] Compare bending and stretch separately. Only the E-Girl hoodie passed the initial screen. On one thin triangle, peak stretch rose from 5.13 to 15.79 times the input length. A narrower patch failed the orientation check. Holding the thin boundary fixed protected that triangle but left a sharp bend and one new order warning. Keep Classic unchanged.
- [x] Test smaller moves along the cloth surface. None of the 70 patch slides or 10,120 single-point moves passed all checks and reduced contacts. Keep the current fit. See `artifacts/wardrobe/transfer03/index.html`.
- [x] Compare fresh fits with Preview changes between 0 and 5 mm on the 14 flagged Classic fits. All 28 comparisons differed in which garment and body faces touched. Returning to the starting value restored the original Preview in all 28 cases.
- [x] Test a fresh wrap at 2.5 mm from the original clothing. All 14 experimental Previews matched a fresh fit exactly. Interpolating two wraps added a fabric overlap on the Panda shift dress.
- [x] Repeat Offset changes from the original garment in Blender 5.2.5. All 42 Classic comparisons on 14 flagged fits matched fresh fits at 0, 2.5 and 5 mm. Apply kept Preview. Both solvers passed Preserve, group spacing, falloff, pose and scale checks. See `artifacts/wardrobe/transfer04/index.html`.
- [x] Profile Offset with Reduce Clipping in Blender 5.2.5, without concurrent checks. Correction took longer than wrapping on both timed garments. Reusing unchanged point measurements cut median edit time from 430 to 347 ms on the shift dress and 166 to 136 ms on Velvet. All 42 edits matched the fresh-fit coordinates. See `artifacts/wardrobe/transfer05/index.html`.
- [x] Check Distance from Body in a visible Blender 5.2.5 viewport with Reduce Clipping on. Apply kept the last drawn mesh. Cancel and Remove restored the original on both garments. See `artifacts/wardrobe/transfer06/index.html`.
- [x] Batch fast Distance from Body edits in the sidebar. In Blender 5.2.5 with three threads, five simulated moves went from four updates to one (1.40 s to 0.31 s in updates). Two moves took one update (0.34 s to 0.32 s). Both matched the recorded endpoint and fresh Preview at 18.5 mm. Check pending Apply refusal, Cancel and synchronous CLI changes separately.
- [x] Trace the upper front of the Egirl shift dress to intersections already present at the neckline. The 5 mm correction still left 33 upper-front crossing triangles. Review the 2.5 mm view separately. See `artifacts/wardrobe/release-review/index.html` for the original-body comparison, including the 16 Classic regressions (+419, offset by 339 reductions), the three later gap recoveries and the five degenerate wool triangles.
- [ ] Repeat the Offset checks on the other supported Blender versions. Matching a fresh fit does not mean the garment is clear.
- [ ] Review layer order and the intended openings with the artist before changing defaults.
- [ ] Separate intentional overlaps from visible clipping. Use the 61 RC1 refusals for current review, not the earlier 68. Do not relax the safety limits.

Run 01 (historical baseline): Classic applied all 75 fits. Four had no detected crossings. Constrained applied seven fits without detected crossings and refused 68. Two pairs already had no detected crossings before fitting. These are not the RC1 results.

The first run used 12 MakeHuman garments and three private garments. The BOOTH downloads required sign-in. The separate dress comparison remains open.

### Select the assets

- [x] Identify free clothing meshes and compare the terms on the creator pages. See the shortlist below.
- [x] Locate the existing demonstration body and a second standalone base in the local library.
- [ ] Record the source, version, file hash and license for each selected garment and body.
- [ ] Confirm permission for private edits separately from permission to publish images, videos or files.
- [x] Keep the local runs private. The RC1 archive contains only add-on files and native libraries with notices. Recheck the tracked file list before sending any revision to CI.
- [x] Use the existing E-Girl Flat Foot setup as body A. Keep the original and closed comparison meshes distinct.
- [x] Prepare a private copy of the standalone Panda Flat base as body B.
- [x] Choose MakeHuman as body C for different proportions and topology.
- [ ] If an avatar permits separate body reuse, isolate its body and rig in a disposable copy. Otherwise, use a standalone base.
- [ ] Inspect each copy for missing skin under clothing, open edges, overlapping shells, flipped normals and hidden geometry.
- [ ] Record the pose, units, scale, active body shapes and any repairs. Keep the untouched source for comparison.

Free candidates, not tested or cleared for redistribution:

| Source | Useful case | Limits from the listing |
| --- | --- | --- |
| [Virtual Spice: Cut off Halter Top](https://payhip.com/b/Gs0Nt) | Unrigged FBX for a simple torso fit | Credit and link required. No asset redistribution. |
| [MurderMoth: Lovers Leggings](https://payhip.com/b/yRK70) | E-Girl FBX for waist and leg fit | Private and commercial use. No sharing. Inspect shape keys on a copy. |
| [Peeps Boutique: Gamer Girl pack](https://payhip.com/b/92qO1) | E-Girl FBX with a top, tights, collar and other meshes | Free tier requires Discord and VRChat details. Edits do not grant publication rights. |
| [Blurrbi: Heart Leg Chain](https://payhip.com/b/JA0ZV) | Separate E-Girl and Zinfit FBXs for attachment tests | VRChat or Resonite avatars only. Credit and link required. Do not share the separate asset. |
| [Siroino Works: SiroinoSotai](https://booth.pm/ja/items/8268676) | Alternative body with PC and mobile FBXs | The creator lists the body files under CC0. This does not cover third-party dependencies. |
| [MakeHuman and MPFB](https://static.makehumancommunity.org/mpfb/faq/can_i_sell_models.html) | Open body with adjustable proportions | Core assets use CC0. Review each third-party garment separately. |

### Compare against an independent fit

- [ ] Start with the [Summer Flowers Dress](https://booth.pm/ja/items/7050727). Review the separate licenses for [Julius](https://booth.pm/ja/items/5380991) and [Pochi](https://booth.pm/ja/items/6283622).
- [ ] Confirm that the archive contains distinct garment fits, not just changes in scale.
- [ ] Fit the Julius version to Pochi. Reserve the Pochi version for comparison after the run.
- [ ] Compare the waist placement, hem width and clipping from the same viewpoints. Keep both versions private.
- [ ] Resolve conflicting notices before comparing jeans shorts with harem pants from the [MakeHuman pants pack](https://static.makehumancommunity.org/assets/assetpacks/pants01.html). The jeans OBJ says AGPL3 and its mapping says CC0. Do not assume a pack-wide license.
- [ ] Save the source garment before changing bodies. Disable other automatic fitting tools during the ECF run.

The local research notes are `docs/wardrobe-multibase.md` and `docs/wardrobe-sources.md`. They cover three creator-made garments and six CC0 options. These notes stay outside Git.

### Run a pilot before expanding the wardrobe

- [x] Select four garments. The pilot used wool pants instead of leggings.
- [x] Run each garment on all three bodies. Record 12 garment and body combinations before counting solver variants.
- [x] Reuse the recorded poses, meter-scale frames and alignment in `artifacts/wardrobe/run04/manifest.json`. Check input hashes before comparing outcomes. Record any further manual changes separately.
- [x] Start each run from the same aligned garment for that case. Never use the previous result as input.
- [x] Keep the E-Girl hoodie out of the fit. Compare the Flexuh result with the E-Girl version afterward.
- [x] Run Classic first. Run [Constrained](README.md#check-and-correct-clipping) on eligible closed bodies from the same starting state.
- [x] Record refusals and reasons separately from applied fits. Never count skipped cases as passes.
- [ ] Record default results before trying [Local Adjustments](README.md#local-adjustments). Save the settings and time for each correction.

### Cover the full wardrobe

- [ ] T-shirts: inspect shoulders, sleeves and underarms.
- [ ] Hoodies: inspect hood volume, cuffs and folds.
- [ ] Dresses and skirts: inspect the hem, drape and separation from the legs.
- [ ] Jeans: inspect the waistband, crotch and inner legs.
- [ ] Lingerie: inspect narrow straps, trim and small details.
- [ ] Armor: inspect rigid shapes and the order of overlapping plates.
- [ ] Jackets: inspect the lining, lapels and clearance over inner layers.
- [ ] Accessories: inspect buckles, buttons, chains, rings and their attachment points.
- [ ] Asymmetric outfits: inspect each side independently, especially disconnected pieces.
- [x] Repeat on E-Girl, Panda, MakeHuman, Daemon and Shingox. Do not count foot variants as independent body shapes.

### Keep comparable evidence

- [ ] Define intended contacts, loose areas and acceptable deviations before scoring each garment.
- [x] Capture matching front, side, back and detail projections for 75 pairs and six held-out pairs. See `artifacts/release-readiness/views/`. These are static diagnostics, not artist approval.
- [ ] Record body intersections, unwanted gaps in millimeters and lost volume in loose areas. Inspect layer crossings separately.
- [ ] Compare outlines and detail dimensions against the original garment. Measure separation at the same named attachment points.
- [ ] If mesh layouts differ, compare corresponding landmarks rather than vertex numbers.
- [x] Record time to Preview and Apply per successful case and adjustment time in matched sidebar trials. Windows x64, ECF 1.1.0, Blender 5.2.5. Concurrent batch timings are not speed guarantees.
- [x] Test Cancel and Remove Fit after reopening on the 12 pilot cases. Compare Apply with Preview for every applied fit.
- [x] Keep the private inputs, settings, views and measurements in `artifacts/wardrobe/` and `artifacts/release-readiness/`. Use a fresh independent set if these evaluation cases inform development.
- [ ] Reproduce each release blocker on a small shareable mesh where possible. Repeat affected cases after repairs.

## 2. Test with artists

- [ ] Ask a first-time user to reach Preview without documentation.
- [ ] Ask them to correct a clipping spot without moving the rest of the garment.
- [ ] Ask them to choose an adjustment for a detail and override an unsuitable suggestion.
- [ ] Ask them to recover from a mistaken adjustment without losing a previous fit.
- [ ] Ask them to explain a Fit blocker without deleting needed shape keys.
- [ ] Record wrong turns, requests for help and unintended changes. Correct confusing steps before adding controls.
- [ ] Repeat the affected tasks with a narrow sidebar and larger text.

## 3. Complete the engineering review

- [ ] Review the release changes for correctness, data loss, failure recovery and performance. Fix confirmed defects and repeat the review.
- [x] Audit behavior and recovery coverage. Add cases for replacement meshes with reused names, renaming across reopen and pending sidebar edits.
- [x] Update the Preview lifecycle model and verify all 12 models. Check 60 existing public theorems and two separate Trial 29 bounds with Lean 4.37.1. See the reports for assumptions.
- [x] Exercise CLI actions and refusal paths, including suggestions, manual overrides and failed saves.
- [x] Reopen a v1.0.6 fixture under RC1. Check applied positions, group weights, slider, offset group, safe refusal of unbound restoration and recovery after a new fit.
- [x] Run the expanded CI matrix for the candidate revision. See the [hosted results](artifacts/release-readiness/index.html) for every row. No failures or reported test skips. Blender 3.2.0 ran two groups only. Seven rows ran 13 of 29 groups. Linux 5.2.5 ran all 29.

## 4. Prepare the release candidate

- [x] Freeze the RC1 feature set at `e1efbf32115f5fef16fba393041d6b165816d216` for hosted validation. Reopen affected gates after any change.
- [x] Build and test the exact local RC1 ZIP above. Check Windows and Linux library inventory separately from platform execution.
- [x] Test clean installation and fallback in disposable profiles on all eight full CI rows. Blender 3.2.0 has smoke coverage only.
- [ ] Test upgrades in disposable profiles across the supported versions.
- [x] Repeat the reserved wardrobe cases with the installed candidate. Record regressions for review above.
- [x] Update README, patch notes and wiki for RC1 controls, recovery and limits. Recheck after any change.
- [ ] Record the promo and tutorial with approved assets. Show setup, adjustments, recovery and the finished result.

## 5. Release

- [ ] Resolve release blockers and document remaining limitations. Review the evidence for the exact candidate.
- [ ] Obtain release approval before publishing the tested ZIP, release notes and approved media.
- [ ] Install the published download in a clean profile. Confirm that it matches the tested archive.
