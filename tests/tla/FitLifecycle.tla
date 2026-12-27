-------------------------- MODULE FitLifecycle --------------------------
\* One clothing object, two scenes and two interchangeable, equal-size meshes.
\* Coordinate tokens stand for whole buffers. A new Fit starts on intact rows;
\* between commands users can switch context, reorder rows, share the mesh or object, or
\* substitute a lookalike modifier. Reopening loses the live controls but not
\* the independent Preview cancellation point. Neither state allows a new Fit.

Scenes == {"front", "back"}
Meshes == {"shirt", "copy"}
Controls == {"gap", "amount"}
\* Two slider samples, identified by the buffer each should display. A
\* burst may even return to the initial Fit after requesting a different gap.
OffsetTargets == {"fit", "tuned"}
NoPreview == [scene |-> "none", mesh |-> "none", original |-> "none", smooth |-> FALSE, rejected |-> {}, pending |-> "none"]
NoSaved == [mesh |-> "none", original |-> "none"]
Initial == [points |-> [m \in Meshes |-> m], mods |-> {"rig"},
            preview |-> NoPreview, saved |-> NoSaved]

\* before is the command-entry snapshot. original records the coordinates
\* before the Fit that was last *applied*, not a subsequent Preview.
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

\* fit_session.start: stage cancellation data, write coordinates and bind Preview.
\* No external command can run inside the transaction.
Start(smooth) ==
    /\ cloth.preview = NoPreview /\ ordered /\ ~shared
    /\ Begin("starting", [cloth EXCEPT
           !.points[mesh] = "fit",
           !.mods = IF smooth THEN @ \cup {"owned"} ELSE @,
           !.preview = [scene |-> scene, mesh |-> mesh,
                        original |-> cloth.points[mesh], smooth |-> smooth, rejected |-> {}, pending |-> "none"]])

Publish ==
    /\ phase = "starting" /\ phase' = "started"
    /\ UNCHANGED <<context, cloth, before, original>>

Editable ==
    /\ cloth.preview.scene = scene /\ cloth.preview.mesh = mesh /\ ordered
    /\ ~cloth.preview.smooth \/ "owned" \in cloth.mods

\* A rejected request rolls its values back. Only a successful adjustment
\* of the same control releases its block. Cancel remains available.
Reject(control) ==
    /\ Editable /\ requested' = control
    /\ Begin("rejected", [cloth EXCEPT !.preview.pending = "none", !.preview.rejected = @ \cup {control}])

\* The sidebar replaces the outstanding sample without writing coordinates.
QueueOffset(target) ==
    /\ Editable /\ requested' = target
    /\ Begin("queued", [cloth EXCEPT !.preview.pending = target])

\* Timer delivery is distinct from a synchronous edit superseding the burst.
\* Reject("gap") can instead consume the request without publishing it.
FlushOffset ==
    /\ Editable /\ ~shared /\ cloth.preview.pending # "none"
    /\ Begin("flushed", [cloth EXCEPT !.points[mesh] = cloth.preview.pending, !.preview.pending = "none"])

Adjust(control) ==
    /\ Editable /\ ~shared /\ requested' = control
    /\ Begin("adjusted", [cloth EXCEPT !.points[mesh] = IF @ = "fit" THEN "tuned" ELSE "fit",
                                       !.preview.pending = "none", !.preview.rejected = @ \ {control}])

RestorePreview(step) ==
    Begin(step, [cloth EXCEPT !.points[mesh] = cloth.preview.original,
           !.mods = @ \ {"owned"}, !.preview = NoPreview])

Cancel == Editable /\ RestorePreview("cancelled")

Reopen ==
    /\ cloth.preview.scene \in Scenes
    /\ Begin("reopened", [cloth EXCEPT !.preview.scene = "retired",
                            !.preview.pending = "none", !.preview.rejected = {}])

Recover ==
    /\ cloth.preview.scene = "retired" /\ cloth.preview.mesh = mesh /\ ordered /\ ~shared
    /\ ~cloth.preview.smooth \/ "owned" \in cloth.mods
    /\ RestorePreview("recovered")

Remove ==
    /\ cloth.preview = NoPreview /\ cloth.saved.mesh = mesh /\ ordered
    /\ Begin("removed", [cloth EXCEPT !.points[mesh] = cloth.saved.original, !.saved = NoSaved])

\* Smoothing bakes on a private copy. Model a failure even after the live
\* coordinate write, before modifier removal and retirement of the Preview.
StageApply ==
    /\ Editable /\ cloth.preview.rejected = {} /\ cloth.preview.pending = "none" /\ ~shared
    /\ Begin("applying", [cloth EXCEPT !.points[mesh] = IF cloth.preview.smooth THEN "baked" ELSE @])

CommitApply ==
    /\ phase = "applying" /\ phase' = "applied"
    /\ cloth' = [cloth EXCEPT !.mods = @ \ {"owned"}, !.preview = NoPreview,
                              !.saved = [mesh |-> mesh, original |-> cloth.preview.original]]
    /\ original' = [before.points EXCEPT ![mesh] = before.preview.original]
    /\ UNCHANGED <<context, before>>

RollBack ==
    /\ phase \in {"starting", "applying"} /\ phase' = "failed"
    /\ cloth' = [cloth EXCEPT !.points[mesh] = before.points[mesh],
           !.saved = before.saved, !.mods = before.mods, !.preview = before.preview]
    /\ UNCHANGED <<context, before, original>>

Return ==
    /\ phase \in {"started", "queued", "flushed", "adjusted", "rejected", "cancelled", "removed", "applied", "failed", "reopened", "recovered"}
    /\ phase' = "idle" /\ before' = Initial
    /\ UNCHANGED <<context, cloth, original>>

Next ==
    \/ /\ phase = "idle"
       /\ \/ \E control \in Controls : Adjust(control) \/ Reject(control)
          \/ \E target \in OffsetTargets : QueueOffset(target)
    \/ /\ requested' = "none"
       /\ \/ /\ phase = "idle"
             /\ \/ ChangeContext \/ ReplaceModifier \/ FlushOffset \/ Cancel \/ Reopen \/ Recover \/ Remove \/ StageApply
                \/ \E smooth \in BOOLEAN : Start(smooth)
          \/ Publish \/ CommitApply \/ RollBack \/ Return

\* Check observable results against command-entry facts, not Editable or the
\* staged writes. In particular the second Fit can start on an applied fit.
FailureAtomic == phase = "failed" => cloth = before

PreviewOwner ==
    /\ phase = "started" =>
        /\ before.preview = NoPreview
        /\ cloth.preview.scene = scene /\ cloth.preview.mesh = mesh
        /\ cloth.preview.original = before.points[mesh]
        /\ cloth.preview.smooth = ("owned" \in cloth.mods)
    /\ phase \in {"queued", "flushed", "adjusted", "rejected", "applying", "cancelled"} =>
        /\ before.preview.scene = scene /\ before.preview.mesh = mesh
        /\ ordered /\ "lookalike" \notin before.mods

SavedFitBound ==
    /\ phase \notin {"idle", "applied", "removed"} => cloth.saved = before.saved
    /\ phase = "removed" =>
        /\ before.preview = NoPreview /\ before.saved.mesh = mesh /\ ordered
    /\ \A m \in Meshes : IF cloth.saved.mesh = m
          THEN cloth.saved.original = original[m]
          ELSE cloth.preview.mesh # m => cloth.points[m] = original[m]
    /\ phase = "reopened" =>
        /\ cloth.points = before.points /\ cloth.mods = before.mods
        /\ cloth.preview.scene = "retired" /\ cloth.preview.mesh = before.preview.mesh
        /\ cloth.preview.original = before.preview.original
        /\ cloth.preview.smooth = before.preview.smooth
    /\ phase = "idle" /\ cloth.preview.scene = "retired" =>
        /\ ~ENABLED (Next /\ phase' \in {"starting", "applying", "cancelled", "removed"})
        /\ cloth.preview.mesh = mesh /\ ordered /\ ~shared /\ "lookalike" \notin cloth.mods =>
            ENABLED (Next /\ phase' = "recovered")

OriginalsRestored ==
    /\ phase = "removed" =>
        /\ cloth.points = original /\ cloth.preview = NoPreview /\ cloth.saved = NoSaved
        /\ cloth.mods = {"rig"}
    /\ phase \in {"cancelled", "recovered"} =>
        /\ before.preview.mesh = mesh /\ ordered /\ "lookalike" \notin before.mods
        /\ phase = "recovered" => before.preview.scene = "retired" /\ ~shared
        /\ cloth.points = [before.points EXCEPT ![mesh] = before.preview.original]
        /\ cloth.preview = NoPreview /\ cloth.mods = {"rig"}
    /\ phase \in {"queued", "flushed", "adjusted", "rejected", "applying"} =>
        cloth.preview.original = before.preview.original

\* Check actual Next successors, not just implications about commands that
\* might never be offered. The user can also cancel, edit synchronously or
\* change context; this does not assume fair timer dispatch or infallible Fit.
QueuedPreview ==
    /\ phase = "idle" /\ cloth.preview.scene = scene /\ cloth.preview.mesh = mesh
       /\ ordered /\ "lookalike" \notin cloth.mods =>
        /\ \A target \in OffsetTargets : ENABLED (Next /\ phase' = "queued" /\ requested' = target)
        /\ ENABLED (Next /\ phase' = "cancelled")
        /\ cloth.preview.pending # "none" =>
            /\ ENABLED (Next /\ phase' = "rejected" /\ requested' = "gap")
            /\ ~shared => ENABLED (Next /\ phase' = "flushed")
        /\ ~shared /\ cloth.preview.pending = "none" /\ cloth.preview.rejected = {} =>
            ENABLED (Next /\ phase' = "applying")
    /\ phase = "queued" =>
        /\ requested \in OffsetTargets
        /\ cloth = [before EXCEPT !.preview.pending = requested]
    /\ phase = "flushed" =>
        /\ before.preview.pending \in OffsetTargets
        /\ cloth.points[mesh] = before.preview.pending
        /\ cloth.preview = [before.preview EXCEPT !.pending = "none"]
        /\ cloth.saved = before.saved /\ cloth.mods = before.mods
    /\ phase \in {"queued", "flushed"} => ENABLED (Next /\ phase' = "idle" /\ UNCHANGED <<context, cloth>>)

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
    /\ phase \in {"starting", "adjusted", "flushed", "applying"} => ~shared
    /\ phase = "applying" => before.preview.rejected = {} /\ before.preview.pending = "none"
    /\ phase \in {"adjusted", "rejected", "cancelled", "applied", "removed"} => cloth.preview.pending = "none"
    /\ phase = "applied" =>
        /\ cloth.preview = NoPreview
        /\ cloth.saved = [mesh |-> mesh, original |-> before.preview.original]
        /\ cloth.mods = before.mods \ {"owned"}
        /\ cloth.points = IF "owned" \in before.mods
              THEN [before.points EXCEPT ![mesh] = "baked"] ELSE before.points
=============================================================================
