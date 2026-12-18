------------------------- MODULE ControlLifecycle ---------------------------
EXTENDS Integers, Sequences
\* One of the four settings lists, at most two named rows. Blender's
\* zero-based remove index can be stale. The active body is not the target.
VARIABLES rows, mesh, active, shared, tab, owner, history, last, prior
vars == <<rows, mesh, active, shared, tab, owner, history, last, prior>>
Settings == {"Left", "Right"}
State == [rows |-> rows, mesh |-> mesh, active |-> active]
Skin == {"rig", "smoothing"}
Init ==
    /\ rows = <<>> /\ tab \in {"tools", "update", "full"} /\ owner = FALSE
    /\ mesh = Skin \cup {"keys", "bevel"} /\ active = {"bodyKeys"} /\ shared \in BOOLEAN
    /\ history = "none" /\ last = "initial" /\ prior = State

Add ==
    /\ ~owner /\ Len(rows) < 2 /\ last' = "add"
    /\ \E name \in Settings : rows' = Append(rows, name)
    /\ UNCHANGED <<mesh, active, tab, owner, history>>
Remove ==
    /\ ~owner /\ last' = "remove"
    /\ \E index \in -1..2 :
        rows' = IF index >= 0 /\ index < Len(rows)
                THEN SubSeq(rows, 1, index) \o SubSeq(rows, index + 2, Len(rows)) ELSE rows
    /\ UNCHANGED <<mesh, active, tab, owner, history>>
Reset ==
    /\ ~owner /\ last' = "reset" /\ tab' = "full"
    /\ UNCHANGED <<rows, mesh, active, owner, history>>
Clear ==
    /\ ~owner /\ last' = "clear"
    /\ mesh' = IF shared THEN mesh ELSE mesh \ {"keys", "bevel"}
    /\ UNCHANGED <<rows, active, tab, owner, history>>
Start ==
    /\ ~owner /\ ~shared /\ mesh = Skin /\ owner' = TRUE /\ last' = "fit"
    /\ history' = "live" /\ UNCHANGED <<rows, active, mesh, tab>>
Retire ==
    /\ history \in {"live", "undo"} /\ last' = "history" /\ owner' = FALSE
    /\ history' = IF history = "live" THEN "undo" ELSE "redo"
    /\ UNCHANGED <<rows, active, mesh, tab>>
Next == /\ prior' = State /\ UNCHANGED shared
        /\ (Add \/ Remove \/ Reset \/ Clear \/ Start \/ Retire)
ControlScope ==
    /\ active = {"bodyKeys"} /\ Skin \subseteq mesh
    /\ shared => mesh = Skin \cup {"keys", "bevel"}
    /\ last # "clear" => mesh = prior.mesh
    /\ last = "clear" /\ ~shared => mesh = Skin
    /\ last = "reset" => tab = "full" /\ State = prior
    /\ last \notin {"add", "remove"} => rows = prior.rows
    /\ owner <=> history = "live"
=============================================================================
