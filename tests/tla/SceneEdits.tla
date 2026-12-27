----------------------------- MODULE SceneEdits -----------------------------
EXTENDS Naturals, FiniteSets
\* One isolated command family, two rigs, two bones, two layers. Tokens
\* represent whole mesh states; no concurrent writes inside synchronous edits.
\* Cleanup is assumed to succeed. Display edits use private armature data.
VARIABLES request, phase, scene, selection
vars == <<request, phase, scene, selection>>
Rigs == {"rig", "other"}
Bones == {"left", "right"}
Requests == [kind : {"display"}, active : Rigs, mode : {"stick", "wire"}, front : BOOLEAN]
    \cup [kind : {"constraints"}, chosen : SUBSET Bones, animated : BOOLEAN]
    \cup [kind : {"working"}, active : {"source", "body"}, keys : BOOLEAN, bevel : BOOLEAN]
    \cup [kind : {"binding"}, eligible : BOOLEAN, confirmed : BOOLEAN, exact : BOOLEAN,
           fault : {"none", "stamp", "samples", "replay", "linked", "weights", "interrupt"}]
Empty == [data |-> "none", mods |-> {}, visible |-> {}, render |-> FALSE, linked |-> FALSE]
Source == [data |-> "source", mods |-> IF request.kind = "working" THEN
                 IF request.bevel THEN {"rig", "bevel"} ELSE {"rig"} ELSE {"rig"},
           visible |-> {1,2}, render |-> TRUE, linked |-> TRUE]
Initial == [styles |-> [r \in Rigs |-> [mode |-> "solid", front |-> FALSE]],
            pins |-> {"object", "left", "right"}, source |-> Source, copy |-> Empty,
            active |-> IF request.kind = "working" THEN request.active ELSE "source", target |-> "source"]
Init == /\ request \in Requests /\ phase = "start" /\ scene = Initial /\ selection = "none"

RigEdit ==
    /\ phase = "start" /\ UNCHANGED selection
    /\ \/ /\ request.kind = "display" /\ phase' = "done"
          /\ scene' = [scene EXCEPT !.styles[request.active] = [mode |-> request.mode, front |-> request.front]]
       \/ /\ request.kind = "constraints"
          /\ IF request.animated THEN phase' = "refused" /\ UNCHANGED scene
             ELSE /\ phase' = "done"
                  /\ scene' = [scene EXCEPT !.pins = @ \ (IF request.chosen = {} THEN Bones ELSE request.chosen)]

Working ==
    /\ request.kind = "working" /\ UNCHANGED selection
    /\ \/ /\ phase = "start" /\ phase' = "staged"
          /\ scene' = [scene EXCEPT !.copy = [Source EXCEPT !.data = IF request.keys THEN "mix" ELSE "private",
                                               !.mods = @ \ {"bevel"}, !.render = FALSE, !.visible = {1}]]
       \/ /\ phase = "staged" /\ phase' = "hidden"
          /\ scene' = [scene EXCEPT !.source.visible = @ \ {1}, !.active = IF @ = "source" THEN "copy" ELSE @]
       \/ /\ phase = "hidden" /\ phase' = "done" /\ scene' = [scene EXCEPT !.target = "copy"]
       \/ /\ phase \in {"staged", "hidden"} /\ phase' = "failed"
          /\ scene' = [scene EXCEPT !.copy = Empty, !.source.visible = @ \cup {1}, !.active = request.active]

\* Comparison selects a trial, not permission to publish it. The user can
\* switch back to Original and attempt creation with the previous trial ID.
Binding ==
    /\ request.kind = "binding"
    /\ \/ /\ phase = "start" /\ phase' = "reviewed" /\ selection' = "trial" /\ UNCHANGED scene
       \/ /\ phase = "reviewed" /\ UNCHANGED <<phase, scene>>
          /\ selection' = IF selection = "trial" THEN "original" ELSE "trial"
       \/ /\ phase = "reviewed" /\ UNCHANGED selection
          /\ IF request.confirmed /\ request.exact /\ request.eligible /\ selection = "trial"
                /\ request.fault \notin {"stamp", "samples"}
             THEN /\ phase' = "staged"
                  /\ scene' = [scene EXCEPT !.copy = [Source EXCEPT !.data = "corrected", !.linked = FALSE]]
             ELSE phase' = "refused" /\ UNCHANGED scene
       \/ /\ phase = "staged" /\ UNCHANGED selection
          /\ IF request.fault \in {"replay", "interrupt"} THEN phase' = "rollback" /\ UNCHANGED scene
             ELSE phase' = "linked" /\ scene' = [scene EXCEPT !.copy.linked = TRUE]
       \/ /\ phase = "linked" /\ UNCHANGED scene
          /\ IF request.fault \in {"linked", "weights"} THEN phase' = "rollback" /\ UNCHANGED selection
             ELSE phase' = "done" /\ selection' = "none"
       \/ /\ phase = "rollback" /\ phase' = "failed" /\ UNCHANGED selection
          /\ scene' = [scene EXCEPT !.copy = Empty]

Next == /\ UNCHANGED request
        /\ (RigEdit \/ Working \/ Binding \/ (phase \in {"done", "failed", "refused"} /\ UNCHANGED vars))

RigScope ==
    /\ request.kind = "display" /\ phase = "done" =>
        /\ \A r \in Rigs : scene.styles[r] = IF r = request.active THEN [mode |-> request.mode, front |-> request.front]
                                              ELSE Initial.styles[r]
        /\ scene.pins = Initial.pins
    /\ request.kind = "constraints" /\ phase = "done" =>
        /\ ~request.animated /\ "object" \in scene.pins /\ scene.styles = Initial.styles
        /\ \A b \in Bones : (b \in scene.pins) <=> (request.chosen # {} /\ b \notin request.chosen)
    /\ request.kind \in {"display", "constraints"} => scene.source = Source /\ scene.copy = Empty

WorkingIsolation == request.kind = "working" /\ phase = "done" =>
    /\ scene.source = [Source EXCEPT !.visible = {2}]
    /\ scene.copy.data = IF request.keys THEN "mix" ELSE "private"
    /\ scene.copy.mods = {"rig"} /\ scene.copy.visible = {1} /\ ~scene.copy.render /\ scene.copy.linked
    /\ scene.target = "copy" /\ scene.active = IF request.active = "body" THEN "body" ELSE "copy"

ReviewIsolation == request.kind = "binding" =>
    /\ scene.source = Source /\ scene.active = "source" /\ scene.target = "source"
    /\ phase = "reviewed" => scene.copy = Empty /\ ENABLED (Next /\ selection' # selection)
    /\ phase = "staged" => ~scene.copy.linked /\ selection = "trial"
    /\ phase = "done" =>
        /\ request.confirmed /\ request.exact /\ request.eligible /\ request.fault = "none"
        /\ scene.copy.linked /\ scene.copy.data = "corrected" /\ selection = "none"
    /\ phase = "reviewed" /\ selection = "trial" /\ request.fault = "none"
       /\ request.eligible /\ request.exact /\ request.confirmed => ENABLED (Next /\ phase' = "staged")
    /\ phase = "reviewed" /\ selection = "original" => ~ENABLED (Next /\ phase' = "staged")
    /\ phase = "linked" => ENABLED (Next /\ phase' = IF request.fault = "none" THEN "done" ELSE "rollback")

NoPartialCopy == phase \in {"refused", "failed"} => scene = Initial
=============================================================================
