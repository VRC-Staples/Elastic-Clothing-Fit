# Project direction: fit the outfit the artist has

An artist has a prefitted outfit and a target body. Those are the [only required assets](docs/adr/0003-fit-without-the-original-body.md). The goal is a wearable fit that keeps the design and takes less cleanup than fitting by hand.

This is the development plan. The [user guide](README.md) describes the current tools. Keep the release on hold for artist review. Passing the software checks alone does not establish that the outfit fits.

## What needs to change

ECF can adjust an aligned garment and restore its original shape. It still leaves too much placement work to the artist. A sleeve above an arm can flatten against the shoulder instead of enclosing the arm. A lower intersection count can also mean that the sleeve missed the arm entirely.

Start with where each garment part belongs. Use the cut, openings and relative proportions of the outfit as evidence. Do not treat every surface near the body as tight fabric. Keep Preview, Apply, Cancel, Remove Fit and the existing local adjustments.

## First experiment: one hoodie, two target bodies

Use one professionally authored hoodie with a visible neckline, loose sleeves and distinct cuffs. Use separate copies of the same unmodified outfit for each target. Do not fit the second copy from the first result.

1. Give both methods the same outfit and target body. Keep the original body and any reference fits out of the scene.
2. Record the current Classic workflow as the baseline. Include manual placement, pose preparation and cleanup in the time.
3. Pair the neckline, shoulders, cuffs and hem with their intended locations on the target. Use the garment openings and target anatomy. Treat existing bones as optional hints. If a match is uncertain, ask the artist to mark the pair.
4. Move the fabric smoothly between those landmarks. Keep the sleeves around the arms and preserve the width of each cuff. Use the existing fit and clipping correction only after placement.
5. Compare the starting outfit, Classic and the candidate with the same visible body, pose, scale and camera. Inspect the front, back and sides. Include close views of the openings and underarms.
6. Repeat without rig hints. Test a pose mismatch separately. If rotating the arms is necessary, count that work and distinguish it from automatic placement.

Run the experiment through the development CLI before adding production controls. Start with one smooth deformation method. Consider a cage or a radial basis function only if the simpler approach fails a specific garment test. Do not build a new solver framework to compare them.

Reject a result if a cuff misses the wrist, an opening closes, a layer swaps sides or a loose sleeve collapses. Record unresolved clipping and manual corrections. Keep the method only if it reduces artist work without sacrificing fit or silhouette. After each iteration, remove complexity that does not help on the real garment.

## The artist workflow

| Stage | What the artist needs |
| --- | --- |
| Place | Choose Clothing and Body. See the proposed placement. Correct a mismatched shoulder, wrist or waist directly in the viewport. |
| Fit | Choose how the garment should sit. Adjust room and distance while comparing the shape with the original. |
| Refine | Brush fabric outward or inward. Protect, pin, relax or restore a patch. Fix local clipping without canceling Preview or creating a vertex group first. |
| Inspect | Locate a problem, isolate it and compare the change. Show intersections, small gaps, distortion and protected areas with labels as well as color. Keep Apply and Cancel within reach. |

Keep technical controls available under Advanced. Artists do not need to choose a solver, proxy resolution or falloff curve to start. Keep detailed measurements, repeatable comparisons and batch work in the CLI.

## Development order

1. Establish garment-to-body matches and correct placement before local deformation. A waistband belongs at the waist. Each trouser leg belongs around one leg. A skirt spans both legs.
2. Automate reliable matches and identify pose or scale mismatches. When the shoulders line up but the wrists do not, avoid shifting the whole outfit.
3. Show where the fit fails in the viewport. Distinguish an unmeasured area from a clear one.
4. Let artists correct those areas in Preview without disturbing work elsewhere.
5. Preserve the intended fit. Close-fitting fabric follows the body. Regular clothing keeps room around it. Loose clothing keeps its volume. Rigid details keep their shape and attachment points.
6. Try brief cloth relaxation on a temporary copy only after placement works. Pin openings and attachments. Compare with the unrelaxed fit and discard changes that damage the design.

Do not change skin weights, bind a new rig or promise animation transfer. Those require a separate decision. Defer unrelated avatar tools, extra clipping passes and new solver controls while placement remains the main problem.

## How to judge progress

Use private, professionally authored outfits across different target bodies. Add a fitted top, structured jacket, bodysuit, shorts, skirt, straps and buckles. Reserve some outfits and bodies for review after tuning. Keep homemade and generated garments for focused regression tests, not showcase evidence.

For each fit, record placement, opening size, silhouette, clipping, layer order, attachment drift and visible texture stretch. Compare with a creator's target fit only after the candidate is complete. Compare shapes and landmarks rather than assuming matching vertex order.

Measure total artist time from import to an acceptable result, including retries and cleanup. Compare against manual fitting on the same tasks as well as the current tool. Count failed fits and refusals separately. The proposed target is half the manual time with no loss of visual quality. This is not a measured result.

Keep the existing recovery tests, Lean proofs and TLA+ models. Extend them for concrete failure risks. Use matched views and artist review to decide whether an outfit looks right.
