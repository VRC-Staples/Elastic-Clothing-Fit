--------------------------- MODULE RestartRecovery --------------------------
EXTENDS Naturals

\* One restart directory, one original request, two competing prepares with
\* fresh nonces. Only the original parent and child advance beyond publication.
\* Names stand for exact nonce/PID paths, not bytes or actual PID probes.
\* Model process exit at call boundaries, stable opaque files, and atomic
\* filesystem renames. An empty destination can be replaced (POSIX) or refused
\* (Windows); nonempty destinations cannot be replaced. No arbitrary I/O errors,
\* external file edits, reclaimer death, later restarts, or fairness guarantees.
\* RestartHandoff models archive validation and effects after the timer claim.
Parent == 1
Child == 4
Writers == {2, 3}
Opaque == {"redirected", "unowned", "unrecognized"}
Seeds == Opaque \cup {"legacy", "pending", "empty", "absent"}
Slot(n, pid, kind) == [nonce |-> n, owner |-> pid, file |-> kind]
Absent == Slot(0, 0, "absent")
Empty == Slot(0, 0, "empty")
Original == Slot(1, Parent, "script")
OpaqueWithMarker == {"redirected", "unrecognized"}
InitialSlot(kind) ==
    CASE kind = "pending" -> Original
      [] kind = "legacy" -> Absent
      [] kind \in OpaqueWithMarker -> Slot(1, Parent, kind)
      [] OTHER -> Slot(0, 0, kind)
Attempt(phase, observed, nonce, owner) ==
    [phase |-> phase, observed |-> observed, nonce |-> nonce, owner |-> owner]

VARIABLES seed, slot, parent, child, transferBy, writers, claim
processes == <<parent, child, transferBy, claim>>
vars == <<seed, slot, processes, writers>>

Init ==
    /\ seed \in Seeds
    /\ slot = InitialSlot(seed)
    /\ parent = CASE seed = "pending" -> "ready"
                   [] seed \in OpaqueWithMarker -> "dead"
                   [] OTHER -> "off"
    /\ child = "off" /\ transferBy = "none"
    /\ writers = [w \in Writers |-> Attempt("new", "none", 0, 0)]
    /\ claim = [count |-> 0, nonce |-> 0, owner |-> 0]

\* updater.install_and_restart: Popen can return a child before either side
\* renames the owner marker. A retired ready archive or a failed Popen retires
\* the unclaimed script instead. Calling quit does not atomically kill the parent.
Launch ==
    /\ parent = "ready" /\ parent' = "launched" /\ child' = "starting"
    /\ UNCHANGED <<seed, slot, transferBy, writers, claim>>

RenameToChild(caller) ==
    IF slot.nonce = 1 /\ slot.owner = Parent
    THEN /\ slot' = [slot EXCEPT !.owner = Child] /\ transferBy' = caller
    ELSE UNCHANGED <<slot, transferBy>>

ParentTransfer ==
    /\ parent = "launched" /\ parent' = "sent"
    /\ RenameToChild("parent")
    /\ UNCHANGED <<seed, child, writers, claim>>

\* register checks the payload-derived script name and that the script exists,
\* consumes the request, races the same marker rename, then checks its own marker.
Register(pathNonce) ==
    /\ child = "starting"
    /\ IF pathNonce = 1 /\ slot.nonce = pathNonce /\ slot.file = "script"
       THEN /\ child' = "checking" /\ RenameToChild("child")
       ELSE /\ child' = "rejected" /\ UNCHANGED <<slot, transferBy>>
    /\ UNCHANGED <<seed, parent, writers, claim>>

CheckChildOwner ==
    /\ child = "checking"
    /\ child' = IF slot.nonce = 1 /\ slot.owner = Child THEN "armed" ELSE "rejected"
    /\ UNCHANGED <<seed, slot, parent, transferBy, writers, claim>>

\* _run claims by renaming its exact script, not by checking the owner again.
\* A previously armed callback can retry after normal cleanup; after a process
\* exit it cannot run. A missing script makes a stale callback a no-op.
Claim ==
    /\ child \in {"armed", "done"}
    /\ slot.file = "script" /\ slot.nonce = 1
    /\ slot' = [slot EXCEPT !.file = "claimed"] /\ child' = "claimed"
    /\ claim' = [count |-> claim.count + 1, nonce |-> slot.nonce, owner |-> slot.owner]
    /\ UNCHANGED <<seed, parent, transferBy, writers>>

ExitParent ==
    /\ parent \in {"ready", "launched", "sent", "unmark", "rmdir"}
    /\ parent' = "dead" /\ UNCHANGED <<seed, slot, child, transferBy, writers, claim>>

ExitChild ==
    /\ child \in {"starting", "checking", "armed", "claimed", "rejected", "unmark", "rmdir", "done"}
    /\ child' = "dead" /\ UNCHANGED <<seed, slot, parent, transferBy, writers, claim>>

\* retire unlinks its exact script (or .claimed), unlinks its own marker,
\* then tries rmdir. An interruption can leave marker-only or empty residue.
DropFile(form, nextPc) ==
    IF slot.nonce = 1 /\ slot.file = form
    THEN /\ slot' = [slot EXCEPT !.file = "owner"] /\ nextPc = "unmark"
    ELSE /\ UNCHANGED slot /\ nextPc = "done"

RetireParent ==
    /\ parent = "ready" /\ DropFile("script", parent')
    /\ UNCHANGED <<seed, child, transferBy, writers, claim>>

RetireChild ==
    /\ child = "claimed" /\ DropFile("claimed", child')
    /\ UNCHANGED <<seed, parent, transferBy, writers, claim>>

RetireMarker(pc, nextPc, pid) ==
    /\ pc = "unmark"
    /\ IF slot = Slot(1, pid, "owner")
       THEN /\ slot' = Empty /\ nextPc = "rmdir"
       ELSE /\ UNCHANGED slot /\ nextPc = "done"

RemoveEmpty == slot' = IF slot = Empty THEN Absent ELSE slot
RetireDirectory(pc, nextPc) == pc = "rmdir" /\ nextPc = "done" /\ RemoveEmpty

SetAttempt(w, attempt) == writers' = [writers EXCEPT ![w] = attempt]
Step(w, phase) == SetAttempt(w, [writers[w] EXCEPT !.phase = phase])

\* _exited only authorizes recovery on positive exit evidence. A dead process
\* can still yield an unknown probe or a live, reused PID; those results are
\* deliberately indistinguishable from refusal at the prepare boundary.
ProbeResults(pid) ==
    IF (pid = Parent /\ parent = "dead") \/ (pid = Child /\ child = "dead")
    THEN {"exited", "unknown", "reused"} ELSE {"live", "unknown"}

\* Legacy startup files prevent prepare. Within the slot, an unexpected entry
\* or redirect blocks inspection even if a recognizable dead-owner marker exists.
Inspect(w) ==
    /\ writers[w].phase = "new"
    /\ CASE seed = "legacy" -> Step(w, "refused")
         [] slot = Empty -> Step(w, "rmdir")
         [] slot.file \in Opaque \/ slot.owner = 0 -> Step(w, "publish")
         [] OTHER -> \E result \in ProbeResults(slot.owner) :
                SetAttempt(w, Attempt(IF result = "exited" THEN "seize" ELSE "publish",
                                      result, slot.nonce, slot.owner))
    /\ UNCHANGED slot

\* Spawn atomically inherits the open marker (Windows deny-write / POSIX
\* shared flock). Exit closes it even if registration never starts. A
\* successful transfer renames this exact marker before the child releases
\* its handle. The original parent cannot launch again after exiting.
GuardHeld == child = "starting" /\ transferBy = "none"

\* _recover uses the marker captured by the probe, not the current directory
\* owner. A transfer or another reclaimer can win before this rename.
Seize(w) ==
    LET attempt == writers[w] IN
    /\ attempt.phase = "seize"
    /\ IF slot.nonce = attempt.nonce /\ slot.owner = attempt.owner /\ ~GuardHeld
       THEN /\ slot' = [slot EXCEPT !.owner = w] /\ Step(w, "unlink")
       ELSE /\ UNCHANGED slot /\ Step(w, "refused")

UnlinkOldRequest(w) ==
    /\ writers[w].phase = "unlink"
    /\ slot' = IF slot.nonce = writers[w].nonce THEN [slot EXCEPT !.file = "owner"] ELSE slot
    /\ Step(w, "unmark")

UnlinkRecoveryMarker(w) ==
    /\ writers[w].phase = "unmark"
    /\ IF slot = Slot(writers[w].nonce, w, "owner")
       THEN /\ slot' = Empty /\ Step(w, "rmdir")
       ELSE /\ UNCHANGED slot /\ Step(w, "refused")

RemoveRecoveryDirectory(w) ==
    /\ writers[w].phase = "rmdir" /\ RemoveEmpty
    /\ Step(w, IF slot = Empty THEN "publish" ELSE "refused")

Publish(w) ==
    /\ writers[w].phase = "publish"
    /\ \/ /\ slot \in {Absent, Empty}
          /\ slot' = Slot(w, w, "script") /\ Step(w, "published")
       \/ /\ slot # Absent /\ UNCHANGED slot /\ Step(w, "refused")

Writer(w) ==
    /\ Inspect(w) \/ Seize(w) \/ UnlinkOldRequest(w) \/ UnlinkRecoveryMarker(w)
       \/ RemoveRecoveryDirectory(w) \/ Publish(w)
    /\ UNCHANGED <<seed, processes>>

Quiescent ==
    /\ parent \in {"off", "dead", "done"}
    /\ child \in {"off", "dead", "done", "rejected"}
    /\ \A w \in Writers : writers[w].phase \in {"published", "refused"}

Next == Launch \/ ParentTransfer \/ CheckChildOwner \/ Claim \/ ExitParent \/ ExitChild
        \/ (\E pathNonce \in (IF slot.file = "script" THEN {1, slot.nonce} ELSE {1}) :
                Register(pathNonce))
        \/ RetireParent \/ RetireChild
        \/ ((RetireMarker(parent, parent', Parent) \/ RetireDirectory(parent, parent'))
            /\ UNCHANGED <<seed, child, transferBy, writers, claim>>)
        \/ ((RetireMarker(child, child', Child) \/ RetireDirectory(child, child'))
            /\ UNCHANGED <<seed, parent, transferBy, writers, claim>>)
        \/ (\E w \in Writers : Writer(w))
        \/ (Quiescent /\ UNCHANGED vars)

UnrecognizedFilesPreserved ==
    /\ (seed \in Opaque => slot = InitialSlot(seed))
    /\ (seed = "legacy" => slot = Absent)
AtMostOnePublisher == \A w, v \in Writers :
    (writers[w].phase = "published" /\ writers[v].phase = "published") => w = v
PublishedRequestPreserved == \A w \in Writers :
    writers[w].phase = "published" => slot = Slot(w, w, "script")
LiveParentProtected ==
    (parent \in {"ready", "launched", "sent"} /\ transferBy = "none") => slot = Original
LiveChildProtected ==
    (transferBy # "none" /\ child \in {"starting", "checking", "armed", "claimed", "rejected"})
    => slot = Slot(1, Child, IF child = "claimed" THEN "claimed" ELSE "script")
RecoveryRequiresExitedMarker == \A w \in Writers :
    (slot.nonce = 1 /\ slot.owner = w) =>
        /\ writers[w].observed = "exited"
        /\ CASE writers[w].owner = Parent -> parent = "dead"
             [] writers[w].owner = Child -> child = "dead"
             [] OTHER -> FALSE
TimerClaimsOwnedNonce == claim.count > 0 => claim.nonce = 1 /\ claim.owner = Child
TimerClaimsOnce == claim.count <= 1

\* The original script AND marker are needed for registration to succeed.
UntransferredLaunchKeepsScript ==
    (parent = "dead" /\ child = "starting" /\ transferBy = "none") =>
        slot = Original /\ ENABLED (Register(1) /\ child' = "checking")
\* A dead child must not leave a permanent reservation. A reclaimer
\* that has verified exit can take the exact remaining marker.
AbandonedLaunchRecoverable ==
    (parent = "dead" /\ child = "dead" /\ slot = Original) =>
        \A w \in Writers : writers[w].phase = "seize" =>
            ENABLED (Seize(w) /\ slot'.owner = w)
=============================================================================
