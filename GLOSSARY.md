# Elastic Clothing Fit

Elastic Clothing Fit changes clothing geometry to fit a body while the user adjusts a preview.

## Language

- Prefitted outfit: Clothing that a designer shaped for a body before the artist starts a new fit.
- Target body: The body that the artist wants the outfit to fit.
- Original body: The body that the designer used to shape the outfit. It is distinct from the original clothing mesh.
- Placement landmark: A point or opening on the outfit that corresponds to a location on the target body, such as a cuff at a wrist.
- Fitted vertex: A clothing vertex that receives direct fit displacement.
- Preserved vertex: A clothing vertex excluded from direct fit displacement. Preserve-follow can still move this vertex.
- Frozen vertex: A clothing vertex outside the selected groups in exclusive fitting. Fit controls do not move this vertex.
- Prepared fit: The original geometry and fit displacements for one preview. Preview controls recalculate positions from this data.
- Saved fit: Original clothing coordinates retained for Remove Fit, tied to the fitted mesh.
- Preview smoothing: Temporary smoothing modifiers that the current Preview creates and controls.
- Fit blocker: A shape key or modifier that must be resolved before fitting. Armatures and recognized previous smoothing are not blockers.
- Preserve-follow: Movement of preserved vertices based on nearby fitted vertices. Group offset changes do not contribute to this movement.
- Update attempt: One selected add-on release and its download.
- Verified archive: A downloaded add-on archive that matches its advertised SHA-256 value.
