------------------------- MODULE BackendLifecycle ---------------------------
\* deps.attempt_import: two registrations; an ABI failure rejects both
\* capabilities. A failed pool startup must not discard working contact.
VARIABLES phase, build, follow, contact, artifact, wheel, backend, triangles
vars == <<phase, build, follow, contact, artifact, wheel, backend, triangles>>
Empty == "off"
Init ==
    /\ phase = "register" /\ build = "A"
    /\ follow = Empty /\ contact = Empty
    /\ artifact = "missing" /\ wheel = FALSE /\ backend = FALSE /\ triangles = FALSE

Register ==
    /\ phase = "register" /\ phase' = "probe"
    /\ artifact' \in {"missing", "corrupt", "wrongABI", "valid"}
    /\ wheel' \in BOOLEAN /\ backend' \in BOOLEAN /\ triangles' \in BOOLEAN
    /\ UNCHANGED <<build, follow, contact>>

Probe ==
    /\ phase = "probe" /\ phase' = "fallback"
    /\ IF artifact = "valid" THEN
          /\ follow' = IF backend THEN build ELSE Empty
          /\ contact' = IF triangles THEN build ELSE Empty
       ELSE UNCHANGED <<follow, contact>>
    /\ UNCHANGED <<build, artifact, wheel, backend, triangles>>

Resolve ==
    /\ phase = "fallback" /\ phase' = "ready"
    /\ follow' = IF follow # Empty THEN follow ELSE IF wheel THEN "wheel" ELSE "mathutils"
    /\ contact' = IF contact # Empty THEN contact ELSE "numpy"
    /\ UNCHANGED <<build, artifact, wheel, backend, triangles>>

Shutdown ==
    /\ phase = "ready" /\ phase' = IF build = "A" THEN "register" ELSE "closed"
    /\ build' = "B" /\ follow' = Empty /\ contact' = Empty
    /\ UNCHANGED <<artifact, wheel, backend, triangles>>
Next == Register \/ Probe \/ Resolve \/ Shutdown \/ (phase = "closed" /\ UNCHANGED vars)

NoStaleCapability ==
    /\ phase \in {"closed", "register", "probe"} => follow = Empty /\ contact = Empty
    /\ follow \in {"A", "B"} => artifact = "valid" /\ backend /\ follow = build
    /\ contact \in {"A", "B"} => artifact = "valid" /\ triangles /\ contact = build
IndependentFallback == phase = "ready" =>
    /\ (follow = build) <=> (backend /\ artifact = "valid")
    /\ (contact = build) <=> (triangles /\ artifact = "valid")
    /\ follow # build => follow = IF wheel THEN "wheel" ELSE "mathutils"
    /\ contact # build => contact = "numpy"
=============================================================================
