--------------------------- MODULE ApplyRecovery ---------------------------
EXTENDS Naturals, Sequences

\* One local clothing mesh in a live refit with Preserve UVs and two owned
\* smoothing effects. Start after Fit: the earlier Saved fit and the refit's
\* cancellation point coexist. A disabled foreign effect sits between the two
\* owned effects in the live stack, as in suite_fit_pipeline.py's
\* _check_late_apply_rollback. No other command interleaves an Apply.
\* Whole buffers, row-attribute names/values, bindings and modifier settings
\* are tokens. No layout changes, mesh swaps, real file reload, pose, Blender
\* callback or cleanup failures. The private bake succeeds; only the three
\* named late faults can abort, at most once before retry. Rollback operations
\* themselves succeed. The range token is finite float64 outside float32;
\* no rounding, NaNs or individual components are modeled.

PreviousRows == {"previous point rows"}
PendingPoint == {"refit point rows"}
PendingRows == PendingPoint \cup {"refit corner rows"}
NoSaved == [key |-> "none", originals |-> "none"]
NoPending == [originals |-> "none", uids |-> <<>>]
PreviousSaved == [key |-> "previous", originals |-> "unfitted"]
RefitSaved == [key |-> "refit", originals |-> "first fit"]
Pending == [originals |-> "first fit", uids |-> <<0, 0>>]
OutsideFloat32 == "finite outside float32"

Corrective(handle, uid) == [kind |-> "corrective", handle |-> handle, uid |-> uid, settings |-> "tuned"]
Laplacian == [kind |-> "laplacian", handle |-> "L", uid |-> 0, settings |-> "laplacian settings"]
Foreign == [kind |-> "foreign", handle |-> "F", uid |-> 0, settings |-> "disabled"]
IsForeign(modifier) == modifier.kind = "foreign"
IsOwned(modifier) == ~IsForeign(modifier)
Effects(stack) == SelectSeq(stack, IsOwned)
Handles(effects) == [i \in DOMAIN effects |-> effects[i].handle]
Uids(effects) == [i \in DOMAIN effects |-> effects[i].uid]

Fixture(active) == [points |-> "refit preview", uv |-> "live UV edit",
    saved |-> PreviousSaved, pending |-> Pending, rows |-> PreviousRows \cup PendingRows,
    stack |-> <<Corrective("C", 0), Foreign, Laplacian>>, active |-> active,
    owner |-> <<"C", "L">>]

VARIABLES phase, cloth, before, fault, removeBefore
vars == <<phase, cloth, before, fault, removeBefore>>

Init ==
    /\ phase = "ready" /\ fault = "none" /\ removeBefore = "none"
    /\ \E active \in {"corrective", "laplacian"} : cloth = Fixture(active)
    /\ before = cloth

Step(step, result) == phase' = step /\ cloth' = result
LiveOwns == cloth.owner # <<>> /\ cloth.owner = Handles(Effects(cloth.stack))
LiveReady == phase \in {"ready", "failed"} /\ LiveOwns

\* fit_session.apply, _bake_smoothing and PreviewSmoothing.stage_apply:
\* retain the command-entry data before the first live write.
StageApply ==
    /\ LiveReady /\ Step("staged", cloth) /\ before' = cloth
    /\ UNCHANGED <<fault, removeBefore>>

WriteBuffers ==
    /\ phase = "staged"
    /\ Step("written", [cloth EXCEPT !.points = "baked refit", !.uv = "refit UVs"])
    /\ UNCHANGED <<before, fault, removeBefore>>

\* PreviewLayout.finish_apply installs the new binding, removes the old
\* point and new corner markers, then drops the Preview record and replaces
\* the original-coordinate payload. The first fault is after both removals.
RemoveRows ==
    /\ phase = "written"
    /\ Step("rows removed", [cloth EXCEPT !.saved.key = "refit", !.rows = @ \ (PreviousRows \cup (PendingRows \ PendingPoint))])
    /\ UNCHANGED <<before, fault, removeBefore>>

Promote ==
    /\ phase = "rows removed"
    /\ Step("promoted", [cloth EXCEPT !.saved.originals = cloth.pending.originals, !.pending = NoPending])
    /\ UNCHANGED <<before, fault, removeBefore>>

RemoveFirst ==
    /\ phase = "promoted"
    /\ Step("first removed", [cloth EXCEPT !.stack = Tail(@),
           !.active = IF @ = "corrective" THEN "laplacian" ELSE @])
    /\ UNCHANGED <<before, fault, removeBefore>>

RemoveSecond ==
    /\ phase = "first removed"
    /\ Step("second removed", [cloth EXCEPT !.stack = <<@[1]>>, !.active = "foreign"])
    /\ UNCHANGED <<before, fault, removeBefore>>

PublishApply ==
    /\ phase = "second removed"
    /\ Step("applied", [cloth EXCEPT !.owner = <<>>])
    /\ UNCHANGED <<before, fault, removeBefore>>

FaultSites == {"rows removed", "promoted", "first removed"}

\* The inner or outer ExitStack restores records before the outer stack
\* restores the live buffers and reconstructs only missing owned effects.
UndoRecords ==
    /\ phase \in FaultSites /\ fault = "none" /\ fault' = phase
    /\ Step("records restored", [cloth EXCEPT !.saved = before.saved,
           !.pending = before.pending, !.rows = before.rows])
    /\ UNCHANGED <<before, removeBefore>>

UndoBuffers ==
    /\ phase = "records restored"
    /\ Step("buffers restored", [cloth EXCEPT !.points = before.points, !.uv = before.uv])
    /\ UNCHANGED <<before, fault, removeBefore>>

\* PreviewSmoothing._restore_removed: the recreated modifier has a new live
\* handle. Its persistent UID can stay the same or change. Put it back at
\* the backed-up index and rebind both live and persistent ownership.
RestoreFirst(uid) ==
    LET copied == [before.stack[1] EXCEPT !.handle = "C restored", !.uid = uid]
    IN [cloth EXCEPT !.stack = <<copied>> \o @, !.active = before.active,
          !.owner[1] = copied.handle, !.pending.uids[1] = copied.uid]

UndoModifiers ==
    /\ phase = "buffers restored"
    /\ IF Len(cloth.stack) = 2
          THEN \E uid \in {0, 1} : Step("failed", RestoreFirst(uid))
          ELSE Step("failed", cloth)
    /\ UNCHANGED <<before, fault, removeBefore>>

\* Cancel uses the live Prepared fit; retire loses only the session. Neither
\* Cancel nor either form of Remove Fit writes UVs (fit_session._write_originals).
DiscardPending == [cloth EXCEPT !.pending = NoPending, !.rows = @ \ PendingRows,
    !.stack = SelectSeq(@, IsForeign), !.active = "foreign", !.owner = <<>>]

Cancel ==
    /\ LiveReady
    /\ Step("cancelled", [DiscardPending EXCEPT !.points = "first fit"])
    /\ UNCHANGED <<before, fault, removeBefore>>

Retire ==
    /\ LiveReady
    /\ Step("detached", [cloth EXCEPT !.owner = <<>>])
    /\ UNCHANGED <<before, fault, removeBefore>>

SavedReady ==
    /\ phase \in {"applied", "cancelled", "recovered"}
    /\ Step("saved ready", cloth)
    /\ UNCHANGED <<before, fault, removeBefore>>

\* saved_fit._restore_record prefers pending Preview metadata. Resolve the
\* detached Preview's effect identities before validating or writing points.
RestoringPreview == cloth.pending # NoPending
Payload == IF RestoringPreview THEN cloth.pending.originals ELSE cloth.saved.originals
WithPayload(value) == IF RestoringPreview THEN [cloth EXCEPT !.pending.originals = value]
                     ELSE [cloth EXCEPT !.saved.originals = value]

CorruptStoredCoordinates ==
    /\ phase \in {"detached", "saved ready"} /\ Payload # OutsideFloat32
    /\ Step(phase, WithPayload(OutsideFloat32))
    /\ UNCHANGED <<before, fault, removeBefore>>

CheckRemove ==
    /\ phase \in {"detached", "saved ready"} /\ cloth.owner = <<>>
    /\ RestoringPreview => cloth.pending.uids = Uids(Effects(cloth.stack))
    /\ Step("remove check", cloth) /\ removeBefore' = cloth
    /\ UNCHANGED <<before, fault>>

Remove ==
    /\ phase = "remove check"
    /\ CASE Payload = OutsideFloat32 -> Step("range refused", cloth)
         [] RestoringPreview -> Step("recovered", [DiscardPending EXCEPT !.points = Payload])
         [] OTHER -> Step("removed", [cloth EXCEPT !.points = Payload, !.saved = NoSaved, !.rows = {}])
    /\ UNCHANGED <<before, fault, removeBefore>>

RepairPayload ==
    /\ phase = "range refused"
    /\ LET corrected == IF RestoringPreview \/ cloth.saved.key = "refit" THEN "first fit" ELSE "unfitted"
       IN Step(IF RestoringPreview THEN "detached" ELSE "saved ready", WithPayload(corrected))
    /\ UNCHANGED <<before, fault, removeBefore>>

Next ==
    \/ StageApply \/ WriteBuffers \/ RemoveRows \/ Promote \/ RemoveFirst \/ RemoveSecond \/ PublishApply
    \/ UndoRecords \/ UndoBuffers \/ UndoModifiers \/ Cancel \/ Retire \/ SavedReady
    \/ CorruptStoredCoordinates \/ CheckRemove \/ Remove \/ RepairPayload
    \/ (phase = "removed" /\ UNCHANGED vars) \* The bounded fixture ends after final Remove Fit.

\* Intermediate checkpoints make the injected faults occur after observable writes.
ApplyStages ==
    /\ phase = "staged" => cloth = before
    /\ phase \in {"written", "rows removed", "promoted", "first removed", "second removed"} =>
        cloth.points = "baked refit" /\ cloth.uv = "refit UVs"
    /\ phase = "rows removed" =>
        /\ cloth.rows = PendingPoint /\ cloth.saved.key = "refit"
        /\ cloth.saved.originals = "unfitted" /\ cloth.pending = before.pending
    /\ phase \in {"promoted", "first removed", "second removed"} =>
        cloth.saved = RefitSaved /\ cloth.pending = NoPending /\ cloth.rows = PendingPoint
    /\ phase = "first removed" => cloth.stack = <<Foreign, Laplacian>>
    /\ phase = "second removed" => cloth.stack = <<Foreign>>

RollbackBuffersAndRecords == phase = "failed" =>
    /\ cloth.points = before.points /\ cloth.uv = before.uv
    /\ cloth.saved = PreviousSaved /\ cloth.rows = PreviousRows \cup PendingRows
    /\ cloth.pending.originals = "first fit"

ModifierOwnership ==
    /\ SelectSeq(cloth.stack, IsForeign) = <<Foreign>>
    /\ phase = "failed" =>
        /\ Len(cloth.stack) = 3 /\ cloth.active = before.active
        /\ SubSeq(cloth.stack, 2, 3) = <<Foreign, Laplacian>>
        /\ cloth.stack[1].kind = "corrective" /\ cloth.stack[1].settings = before.stack[1].settings
        /\ IF fault = "first removed" THEN cloth.stack[1].handle # before.stack[1].handle
                                      ELSE cloth.stack[1] = before.stack[1]
        /\ cloth.owner = <<cloth.stack[1].handle, Laplacian.handle>>
        /\ cloth.pending.uids = <<cloth.stack[1].uid, Laplacian.uid>>

ApplyCommitted == phase = "applied" =>
    /\ cloth.saved = RefitSaved /\ cloth.rows = PendingPoint
    /\ cloth.pending = NoPending /\ cloth.owner = <<>> /\ cloth.stack = <<Foreign>>
    /\ cloth.points = "baked refit" /\ cloth.uv = "refit UVs"

CorrectOriginalRestored ==
    /\ phase \in {"cancelled", "recovered"} =>
        /\ cloth.points = "first fit" /\ cloth.uv = "live UV edit"
        /\ cloth.saved = PreviousSaved /\ cloth.rows = PreviousRows
        /\ cloth.pending = NoPending /\ cloth.owner = <<>> /\ cloth.stack = <<Foreign>>
    /\ phase = "removed" =>
        /\ cloth.points = IF removeBefore.saved.key = "refit" THEN "first fit" ELSE "unfitted"
        /\ cloth.uv = removeBefore.uv /\ cloth.saved = NoSaved /\ cloth.rows = {}
        /\ cloth.pending = NoPending /\ cloth.owner = <<>> /\ cloth.stack = <<Foreign>>

RangeRefusalIsReadOnly == phase = "range refused" =>
    /\ cloth = removeBefore
    /\ IF cloth.pending # NoPending THEN cloth.pending.originals = OutsideFloat32
                                     ELSE cloth.saved.originals = OutsideFloat32

\* Check real Next successors: a reachable phase must offer its success or
\* refusal, not just satisfy a conditional about a branch the model omits.
RecoveryPaths ==
    /\ phase = "ready" => ENABLED (Next /\ phase' = "staged")
    /\ phase = "staged" => ENABLED (Next /\ phase' = "written")
    /\ phase = "written" => ENABLED (Next /\ phase' = "rows removed")
    /\ phase = "rows removed" => ENABLED (Next /\ phase' = "promoted")
    /\ phase = "promoted" => ENABLED (Next /\ phase' = "first removed")
    /\ phase = "first removed" => ENABLED (Next /\ phase' = "second removed")
    /\ phase = "second removed" => ENABLED (Next /\ phase' = "applied")
    /\ phase \in FaultSites /\ fault = "none" => ENABLED (Next /\ phase' = "records restored")
    /\ phase = "records restored" => ENABLED (Next /\ phase' = "buffers restored")
    /\ phase = "buffers restored" => ENABLED (Next /\ phase' = "failed")
    /\ phase = "failed" =>
        /\ ENABLED (Next /\ phase' = "staged")
        /\ ENABLED (Next /\ phase' = "cancelled")
        /\ ENABLED (Next /\ phase' = "detached")
    /\ phase \in {"detached", "saved ready"} =>
        /\ ENABLED (Next /\ phase' = "remove check")
        /\ (cloth.pending.originals # OutsideFloat32 /\ cloth.saved.originals # OutsideFloat32) =>
            ENABLED (Next /\ phase' = phase /\ cloth' # cloth)
    /\ phase = "remove check" =>
        IF removeBefore.pending.originals = OutsideFloat32 \/ removeBefore.saved.originals = OutsideFloat32
        THEN /\ ENABLED (Next /\ phase' = "range refused")
             /\ ~ENABLED (Next /\ phase' \in {"recovered", "removed"})
        ELSE ENABLED (Next /\ phase' = (IF removeBefore.pending # NoPending THEN "recovered" ELSE "removed"))
    /\ phase = "range refused" => ENABLED (Next /\ phase' \in {"detached", "saved ready"})
    /\ phase \in {"applied", "cancelled", "recovered"} => ENABLED (Next /\ phase' = "saved ready")
=============================================================================
