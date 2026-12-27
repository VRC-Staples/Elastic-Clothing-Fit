# Fit a prefitted outfit to a target body without the original body

Artists usually have a prefitted outfit and a target body, but not the body that the designer used. These are the only two required assets. Establish which parts of the outfit belong where on the target before wrapping the fabric or correcting clipping.

## Consequences

A mapping between two bodies could carry spacing from one body to another, but it would exclude artists who lack the original body. The outfit alone cannot tell us exactly how much space the designer left. Preserve the observed cut and volume. Ask the artist to mark an uncertain match rather than guess the missing body.

Use existing rigs as optional, read-only hints. Do not require matching rigs, bone names, mesh topology, a base library or a separate reference fit. Keep the [shared prepared fit](0001-shared-prepared-fit.md) so that Preview and Apply use the same placement.

Evaluate the [two-input workflow](../../ROADMAP.md) without access to the original body. A creator's fit for the target can serve as an independent comparison only after the candidate is complete.
