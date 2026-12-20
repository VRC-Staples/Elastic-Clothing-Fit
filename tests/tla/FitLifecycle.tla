-------------------------- MODULE FitLifecycle --------------------------
\* One clothing object, two scenes and two interchangeable, equal-size meshes.
\* Coordinate tokens stand for whole buffers. A new Fit starts on intact rows;
\* between commands users can switch context, reorder rows, link the mesh or
\* substitute a lookalike modifier. No new Fit takes over a detached Preview.

Scenes == {"front", "back"}
Meshes == {"shirt", "copy"}
Controls == {"gap", "amount"}
NoPreview == [scene |-> "none", mesh |-> "none", original |-> "none", smooth |-> FALSE, rejected |-> {}, pending |-> FALSE]
NoSaved == [mesh |-> "none", original |-> "none"]
Initial == [points |-> [m \in Meshes |-> m], mods |-> {"rig"},
            preview |-> NoPreview, saved |-> NoSaved]

\* before is the command-entry snapshot. original tracks the coordinates at
\* the last *successful* Fit, independently of both restoration mechanisms.
VARIABLES scene, mesh, ordered, shared, cloth, phase, before, original, requested
context == <<scene, mesh, ordered, shared>>

Init ==
    /\ scene = "front" /\ mesh = "shirt" /\ ordered = TRUE /\ shared = FALSE
    /\ cloth = Initial /\ phase = "idle" /\ before = Initial
    /\ original = Initial.points
    /\ requested = "none"

ChangeContext ==
    /\ UNCHANGED <<cloth, phase, before, original>>
    /\ \/ /\ scene' \in Scenes \ {scene} /\ UNCHANGED <<mesh, ordered, shared>>
       \/ /\ mesh' \in Meshes \ {mesh} /\ UNCHANGED <<scene, ordered, shared>>
       \/ /\ ordered' = ~ordered /\ UNCHANGED <<scene, mesh, shared>>
       \/ /\ shared' = ~shared /\ UNCHANGED <<scene, mesh, ordered>>

ReplaceModifier ==
    /\ "owned" \in cloth.mods
    /\ cloth' = [cloth EXCEPT !.mods = (@ \ {"owned"}) \cup {"lookalike"}]
    /\ UNCHANGED <<context, phase, before, original>>

Begin(step, result) ==
    /\ phase' = step /\ before' = cloth /\ cloth' = result
    /\ UNCHANGED <<context, original>>

\* fit_session.start: stage Saved fit, write coordinates and bind Preview.
\* No external command can run inside the transaction.
Start(smooth) ==
    /\ cloth.preview = NoPreview /\ ordered /\ ~shared
    /\ Begin("starting", [cloth EXCEPT
           !.saved = [mesh |-> mesh, original |-> cloth.points[mesh]],
           !.points[mesh] = "fit",
           !.mods = IF smooth THEN @ \cup {"owned"} ELSE @,
           !.preview = [scene |-> scene, mesh |-> mesh,
                        original |-> cloth.points[mesh], smooth |-> smooth, rejected |-> {}, pending |-> FALSE]])

Publish ==
    /\ phase = "starting" /\ phase' = "started"
    /\ original' = before.points
    /\ UNCHANGED <<context, cloth, before>>

Editable ==
    /\ cloth.preview.scene = scene /\ cloth.preview.mesh = mesh /\ ordered
    /\ ~cloth.preview.smooth \/ "owned" \in cloth.mods

\* A rejected request rolls its values back. Only a successful adjustment
\* of the same control releases its block. Cancel remains available.
Reject(control) ==
    /\ Editable /\ requested' = control
    /\ Begin("rejected", [cloth EXCEPT !.preview.rejected = @ \cup {control}])

\* A sidebar burst queues one refresh, not a sequence of coordinate writes.
QueueOffset ==
    /\ Editable
    /\ cloth' = [cloth EXCEPT !.preview.pending = TRUE]
    /\ UNCHANGED <<context, phase, before, original>>

Adjust(control) ==
    /\ Editable /\ ~shared /\ requested' = control
    /\ Begin("adjusted", [cloth EXCEPT !.points[mesh] = IF @ = "fit" THEN "tuned" ELSE "fit",
                                       !.preview.pending = FALSE, !.preview.rejected = @ \ {control}])

Cancel ==
    /\ Editable
    /\ Begin("cancelled", [cloth EXCEPT !.points[mesh] = cloth.preview.original,
           !.mods = @ \ {"owned"}, !.preview = NoPreview, !.saved = NoSaved])

Remove ==
    /\ cloth.preview = NoPreview /\ cloth.saved.mesh = mesh /\ ordered
    /\ Begin("removed", [cloth EXCEPT !.points[mesh] = cloth.saved.original, !.saved = NoSaved])

\* Smoothing bakes on a private copy. Model a failure even after the live
\* coordinate write, before modifier removal and retirement of the Preview.
StageApply ==
    /\ Editable /\ cloth.preview.rejected = {} /\ ~cloth.preview.pending /\ ~shared
    /\ Begin("applying", [cloth EXCEPT !.points[mesh] = IF cloth.preview.smooth THEN "baked" ELSE @])

CommitApply ==
    /\ phase = "applying" /\ phase' = "applied"
    /\ cloth' = [cloth EXCEPT !.mods = @ \ {"owned"}, !.preview = NoPreview]
    /\ UNCHANGED <<context, before, original>>

RollBack ==
    /\ phase \in {"starting", "applying"} /\ phase' = "failed"
    /\ cloth' = [cloth EXCEPT !.points[mesh] = before.points[mesh],
           !.saved = before.saved, !.mods = before.mods, !.preview = before.preview]
    /\ UNCHANGED <<context, before, original>>

Return ==
    /\ phase \in {"started", "adjusted", "rejected", "cancelled", "removed", "applied", "failed"}
    /\ phase' = "idle" /\ before' = Initial
    /\ UNCHANGED <<context, cloth, original>>

Next ==
    \/ /\ phase = "idle"
       /\ \E control \in Controls : Adjust(control) \/ Reject(control)
    \/ /\ requested' = "none"
       /\ \/ /\ phase = "idle"
             /\ \/ ChangeContext \/ ReplaceModifier \/ QueueOffset \/ Cancel \/ Remove \/ StageApply
                \/ \E smooth \in BOOLEAN : Start(smooth)
          \/ Publish \/ CommitApply \/ RollBack \/ Return

\* Check observable results against command-entry facts, not Editable or the
\* staged Saved fit. In particular the second Fit can start on an applied fit.
FailureAtomic == phase = "failed" => cloth = before

PreviewOwner ==
    /\ phase = "started" =>
        /\ before.preview = NoPreview
        /\ cloth.preview.scene = scene /\ cloth.preview.mesh = mesh
        /\ cloth.preview.original = before.points[mesh]
        /\ cloth.preview.smooth = ("owned" \in cloth.mods)
    /\ phase \in {"adjusted", "rejected", "applying", "cancelled"} =>
        /\ before.preview.scene = scene /\ before.preview.mesh = mesh
        /\ ordered /\ "lookalike" \notin before.mods

SavedFitBound ==
    /\ phase = "removed" =>
        /\ before.preview = NoPreview /\ before.saved.mesh = mesh /\ ordered
    /\ phase \notin {"starting", "applying"} =>
        /\ cloth.preview # NoPreview => cloth.preview.mesh = cloth.saved.mesh
        /\ \A m \in Meshes : IF cloth.saved.mesh = m
              THEN cloth.saved.original = original[m]
              ELSE cloth.points[m] = original[m]

OriginalsRestored ==
    phase \in {"cancelled", "removed"} =>
        /\ cloth.points = original /\ cloth.preview = NoPreview /\ cloth.saved = NoSaved
        /\ cloth.mods = {"rig"}

SafeApply ==
    /\ "rig" \in cloth.mods
    /\ phase = "rejected" =>
        /\ cloth.points = before.points /\ cloth.saved = before.saved /\ cloth.mods = before.mods
        /\ before.preview.rejected \subseteq cloth.preview.rejected
        /\ cloth.preview.rejected # {}
        /\ requested \in cloth.preview.rejected
    /\ phase = "adjusted" =>
        /\ \A c \in Controls :
             (c \in cloth.preview.rejected) <=> (c # requested /\ c \in before.preview.rejected)
    /\ phase \in {"starting", "adjusted", "applying"} => ~shared
    /\ phase = "applying" => before.preview.rejected = {} /\ ~before.preview.pending
    /\ phase \in {"adjusted", "cancelled", "applied", "removed"} => ~cloth.preview.pending
    /\ phase = "applied" =>
        /\ cloth.preview = NoPreview /\ cloth.saved = before.saved
        /\ cloth.mods = before.mods \ {"owned"}
        /\ cloth.points = IF "owned" \in before.mods
              THEN [before.points EXCEPT ![mesh] = "baked"] ELSE before.points
=============================================================================
