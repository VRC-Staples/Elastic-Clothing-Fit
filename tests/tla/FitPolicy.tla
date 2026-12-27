----------------------------- MODULE FitPolicy -----------------------------
EXTENDS Integers
\* One fitted row and a second row that is either preserved or frozen.
\* The pose translates both rows by one or two units. Smoothing can move
\* either row. Repair projects the fitted row onto a regional plane bound.
\* The preserved row already clears the plane. Rigid details have one anchor
\* and a two-point accessory translated with it (no rotation in this model).
VARIABLES solver, exclusive, pose, amount, offset, region, phase, candidate,
          result, current, body, gap, source, accessory
vars == <<solver, exclusive, pose, amount, offset, region, phase, candidate,
          result, current, body, gap, source, accessory>>
Inputs == <<solver, exclusive, pose, region>>
Original == <<0, 8>>
Init ==
    \* "rigged" is a full Classic fit with staged smoothing and pose readback.
    /\ solver \in {"classic", "rigged", "constrained", "details"}
    /\ exclusive \in BOOLEAN /\ ~(solver \in {"details", "rigged"} /\ exclusive)
    /\ pose \in {1, 2} /\ amount \in {0, 1} /\ offset \in {0, 1}
    /\ region \in {1, 3} /\ gap = 1
    /\ phase = "prepare" /\ candidate = Original /\ result = Original
    /\ current = Original /\ body = 0 /\ source = TRUE /\ accessory = <<2, 5>>

\* Use the Prepared fit, not the last successful Preview. An offset row
\* at 200 percent adds another offset, but must not drive Preserve-follow.
Evaluate ==
    LET motion == amount * (offset + 2 - pose)
        fitted == pose + motion
        other == pose + Original[2]
    IN /\ phase = "prepare" /\ phase' = "smooth"
       /\ candidate' = <<fitted + offset, IF exclusive THEN other ELSE other + motion>>
       /\ UNCHANGED <<Inputs, amount, offset, region, gap, result, current, body, source, accessory>>

Smooth ==
    /\ phase = "smooth" /\ phase' = "repair"
    /\ \E s \in {0, 1} :
        LET scratch == <<candidate[1] - s, candidate[2] - s>>
        IN candidate' = <<scratch[1], candidate[2]>>
    /\ UNCHANGED <<Inputs, amount, offset, gap, result, current, body, source, accessory>>

Publish ==
    LET corrected == IF solver = "constrained" /\ candidate[1] < region THEN region ELSE candidate[1]
    IN /\ phase = "repair" /\ phase' = "preview"
       /\ result' = <<corrected - pose, candidate[2] - pose>>
       /\ current' = result' /\ gap' = region
       /\ accessory' = IF solver = "details" THEN <<corrected + 2, corrected + 5>> ELSE accessory
       /\ UNCHANGED <<Inputs, amount, offset, candidate, body, source>>

Adjust ==
    /\ phase = "preview" /\ phase' = "prepare"
    /\ amount' \in {0, 1} /\ offset' \in {0, 1}
    /\ UNCHANGED <<Inputs, candidate, result, current, body, gap, source, accessory>>

\* External edits can leave the same body ID with a different surface.
Edit ==
    /\ phase = "preview"
    /\ \/ /\ current' \in {result, <<result[1] + 1, result[2]>>} /\ UNCHANGED <<body, source>>
       \/ /\ body' \in {0, 1, 4} /\ UNCHANGED <<current, source>>
       \/ /\ source' = ~source /\ UNCHANGED <<body, current>>
    /\ UNCHANGED <<Inputs, phase, amount, offset, candidate, result, gap, accessory>>

Apply ==
    /\ phase = "preview" /\ phase' = "applied"
    /\ CASE solver = "classic" -> TRUE
         [] solver = "rigged" -> current = result
         [] solver = "details" -> source /\ current = result /\ body = 0
         [] OTHER -> source /\ current = result /\ current[1] + pose - body >= gap
    /\ UNCHANGED <<Inputs, amount, offset, candidate, result, current, body, gap, source, accessory>>

Cancel ==
    /\ phase = "preview" /\ phase' = "cancelled" /\ current' = Original
    /\ UNCHANGED <<Inputs, amount, offset, candidate, result, body, gap, source, accessory>>

Next == Evaluate \/ Smooth \/ Publish \/ Adjust \/ Edit \/ Apply \/ Cancel
        \/ (phase \in {"applied", "cancelled"} /\ UNCHANGED vars)

FollowIsolation == phase \in {"preview", "applied"} =>
    result[2] = IF exclusive \/ amount = 0 THEN 8 ELSE 10 + offset - pose
PoseRoundTrip == phase = "preview" =>
    /\ IF solver = "constrained" THEN result[1] + pose >= region ELSE result[1] + pose = candidate[1]
    /\ solver = "details" => accessory[2] - accessory[1] = 3 /\ accessory[1] = result[1] + pose + 2
SafeCommit ==
    /\ phase = "cancelled" => current = Original
    /\ phase = "applied" /\ solver # "classic" =>
        /\ current = result
        /\ solver # "rigged" => source
        /\ solver = "constrained" => \A i \in {1,2} : current[i] + pose >= body + region
        /\ solver = "details" => body = 0
=============================================================================
