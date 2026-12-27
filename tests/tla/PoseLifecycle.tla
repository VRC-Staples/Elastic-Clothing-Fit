-------------------------- MODULE PoseLifecycle --------------------------
EXTENDS Integers, FiniteSets
\* One evaluated triangle over a plane, three source vertices. Height and
\* clearance use integer ticks. The Trim mask covers vertex 3. Each active
\* rig has the same deform group; positive non-deform weights are irrelevant.
\* A missing count of -1 means not reported. A bare source has an implicit
\* Basis at its mesh coordinates until the copy gets its first shape key.
\* A trial can diagnose or request a corrective directly. A staged copy is
\* private to that transaction; no concurrent edits or partial cleanup errors.
Rows == 1..3
Trim == {3}
Bindings == {{}, {"full"}, {"mask"}, {"inverse"}, {"mask", "inverse"}}
NoCopy == [mesh |-> "none", keyData |-> "none", solo |-> FALSE]
EmptyKey == [relative |-> "none", value |-> 0, points |-> <<>>]

VARIABLES input, phase, report, meshes, keys, duplicate, drift, blocked
scene == <<meshes, keys, duplicate>>
readback == <<drift, blocked>>

InitialMeshes == [cloth |-> [uv |-> "panel", deform |-> input.weights, rigs |-> input.bindings],
                  body |-> [uv |-> "box", deform |-> {}, rigs |-> {}], copy |-> "absent"]
InitialKeys == [cloth |-> [kind |-> input.kind, basis |-> 2,
                            mix |-> IF input.kind = "bare" THEN 2 ELSE 3, pose |-> EmptyKey],
                body |-> "bodyKeys", copy |-> "absent"]

Init ==
    /\ input \in [height : -1..2, margin : {0, 2}, weights : SUBSET Rows, bindings : Bindings,
                 kind : {"bare", "relative", "absolute"},
                 context : {"ready", "preview", "hidden", "modifier", "rowCount", "soloKey"}]
    /\ phase = "idle" /\ report = "none" /\ duplicate = NoCopy
    /\ meshes = InitialMeshes /\ keys = InitialKeys
    /\ drift = 0 /\ blocked = FALSE

\* Pose operations are excluded during Preview. Both require visible meshes.
Visible == input.context \notin {"preview", "hidden"}
Violations(gap) == IF input.height <= 0 \/ input.height < gap THEN 1 ELSE 0
Weighted(i) ==
    /\ i \in meshes.cloth.deform
    /\ \E m \in meshes.cloth.rigs :
          m = "full" \/ (m = "mask" /\ i \in Trim) \/ (m = "inverse" /\ i \notin Trim)

Diagnose ==
    /\ phase = "idle" /\ Visible /\ phase' = "diagnosed"
    /\ LET total == Violations(input.margin)
           hits == IF total > 0 /\ input.margin > 0 THEN Violations(0) ELSE total
       IN report' = [contact |-> hits, near |-> total - hits,
                     missing |-> IF meshes.cloth.rigs = {} THEN -1
                                 ELSE Cardinality({i \in Rows : ~Weighted(i)})]
    /\ UNCHANGED <<scene, readback>>

CanMap ==
    /\ keys.cloth.kind = "bare" \/ (keys.cloth.kind = "relative" /\ input.context # "soloKey")
    /\ input.context \notin {"modifier", "rowCount"}

Request ==
    /\ phase = "idle" /\ Visible
    /\ IF CanMap /\ Violations(input.margin) > 0
       THEN /\ phase' = "staged" /\ duplicate' = [mesh |-> "copy", keyData |-> "copy", solo |-> input.context = "soloKey"]
            /\ meshes' = [meshes EXCEPT !.copy = meshes.cloth]
            /\ keys' = [keys EXCEPT !.copy = [keys.cloth EXCEPT !.kind = "relative"]]
       ELSE /\ phase' = "refused" /\ UNCHANGED scene
    /\ UNCHANGED <<report, readback>>

\* A signed unit response models opposite local displacements. The target
\* is a clear pose one tick beyond the gap. An inverse can fail outright,
\* miss the target, or reproduce it with bad final tessellation (blocked).
Target == input.margin + 1
Sign(i) == IF Weighted(i) THEN -1 ELSE 1
WriteKey ==
    /\ phase = "staged" /\ phase' = "written"
    /\ LET basis == keys[duplicate.keyData].basis
           points == [i \in Rows |-> basis + Sign(i) * (Target - input.height)]
       IN keys' = [keys EXCEPT ![duplicate.keyData].pose =
                        [relative |-> "Basis", value |-> 1, points |-> points]]
    /\ drift' \in {0, 1} /\ blocked' \in BOOLEAN
    /\ duplicate' = [duplicate EXCEPT !.solo = FALSE]
    /\ UNCHANGED <<meshes, report>>

Height(i) ==
    LET k == keys[duplicate.keyData]
        delta == k.pose.points[i] - k.basis
        displayed == IF duplicate.solo THEN 1 ELSE k.pose.value
    IN input.height + Sign(i) * (k.mix - keys.cloth.mix + displayed * delta) + drift

Verify ==
    /\ phase = "written"
    /\ phase' = IF (\A i \in Rows : Height(i) = Target) /\ ~blocked THEN "published" ELSE "rollback"
    /\ UNCHANGED <<scene, report, readback>>

Rollback ==
    /\ phase \in {"staged", "rollback"} /\ phase' = "failed"
    /\ duplicate' = NoCopy /\ meshes' = [meshes EXCEPT !.copy = "absent"]
    /\ keys' = [keys EXCEPT !.copy = "absent"]
    /\ UNCHANGED <<report, readback>>

ToggleKey ==
    /\ phase \in {"published", "disabled"}
    /\ phase' = IF phase = "published" THEN "disabled" ELSE "published"
    /\ keys' = [keys EXCEPT ![duplicate.keyData].pose.value = 1 - @]
    /\ UNCHANGED <<report, meshes, duplicate, readback>>

Next ==
    /\ UNCHANGED input
    /\ \/ Diagnose \/ Request \/ WriteKey \/ Verify \/ Rollback \/ ToggleKey
       \/ /\ phase \in {"diagnosed", "refused", "failed"} \/ (phase = "idle" /\ ~Visible)
          /\ UNCHANGED <<phase, report, scene, readback>>

\* Check the report against the mask's truth table, not the weight loop.
DrivenRows ==
    input.weights \cap (CASE input.bindings = {} -> {}
                          [] input.bindings = {"mask"} -> {3}
                          [] input.bindings = {"inverse"} -> {1, 2}
                          [] OTHER -> Rows)
Diagnosis ==
    phase = "diagnosed" =>
        /\ report.contact = IF input.height \in {-1, 0} THEN 1 ELSE 0
        /\ report.near = IF input.height = 1 /\ input.margin = 2 THEN 1 ELSE 0
        /\ report.missing = IF input.bindings = {} THEN -1 ELSE 3 - Cardinality(DrivenRows)

SourceIntact ==
    /\ meshes.cloth = InitialMeshes.cloth /\ keys.cloth = InitialKeys.cloth
    /\ meshes.body = InitialMeshes.body /\ keys.body = InitialKeys.body
    /\ phase \in {"idle", "diagnosed", "failed", "refused"} =>
           /\ duplicate = NoCopy /\ meshes = InitialMeshes /\ keys = InitialKeys

CopyOwnership ==
    /\ input.context \in {"preview", "hidden"} => phase = "idle"
    /\ phase = "refused" =>
           \/ input.context \in {"modifier", "rowCount"}
           \/ input.kind = "absolute" \/ (input.context = "soloKey" /\ input.kind # "bare")
           \/ input.height > 0 /\ input.height >= input.margin
    /\ phase \in {"staged", "written", "rollback", "published", "disabled"} =>
           /\ input.context = "ready" \/ (input.context = "soloKey" /\ input.kind = "bare")
           /\ input.kind # "absolute"
           /\ input.height <= 0 \/ input.height < input.margin
           /\ duplicate.mesh = "copy" /\ duplicate.keyData = "copy"
           /\ meshes.copy = InitialMeshes.cloth
           /\ keys.copy.kind = "relative"
           /\ keys.copy.basis = InitialKeys.cloth.basis /\ keys.copy.mix = InitialKeys.cloth.mix

CorrectiveResult ==
    \* Opposite errors in the inverse and the readback can cancel each other.
    /\ phase = "written" =>
           \A i \in Rows :
              LET travel == input.margin + 1 - input.height
              IN keys.copy.pose.points[i] = InitialKeys.cloth.basis +
                                            (IF i \in DrivenRows THEN -travel ELSE travel)
    /\ phase = "rollback" => blocked \/ drift # 0
    /\ phase \in {"published", "disabled"} =>
           /\ ~blocked /\ drift = 0 /\ keys.copy.pose.relative = "Basis"
           /\ keys.copy.pose.value = IF phase = "published" THEN 1 ELSE 0
           /\ \A i \in Rows : IF phase = "disabled" THEN Height(i) = input.height
                             ELSE Height(i) = input.margin + 1
=============================================================================
