--------------------------- MODULE CommandSession ---------------------------
\* One offline --keep-going worker. The target token represents the request's
\* scene, selection and settings. Output is a single new destination that a
\* competing writer can claim between argument validation and publication.
VARIABLES phase, target, preview, file, before, action, terminal, confirmed
vars == <<phase, target, preview, file, before, action, terminal, confirmed>>
Idle == [target |-> "A", preview |-> FALSE]
State == [target |-> target, preview |-> preview]
\* Inspection can report another mesh, but target tracks only the persistent pickers.
Actions == {"switch", "adjust", "start", "finish", "tool", "save", "inspect"}
Init ==
    /\ phase = "ready" /\ target = "A" /\ preview = FALSE /\ file = "empty"
    /\ before = Idle /\ action = "none" /\ terminal = FALSE /\ confirmed = FALSE

Begin ==
    /\ phase = "ready" /\ phase' = "running" /\ before' = State
    /\ action' \in Actions /\ confirmed' \in BOOLEAN
    /\ action' = "tool" => confirmed'
    /\ preview => action' \in {"finish", "adjust", "inspect"}
    /\ action' = "finish" => preview
    /\ action' = "save" => file = "empty"
    /\ target' = IF action' \in {"tool", "switch", "start"} THEN IF target = "A" THEN "B" ELSE "A" ELSE target
    /\ UNCHANGED <<preview, terminal, file>>

Execute ==
    /\ phase = "running" /\ phase' = "executed"
    /\ preview' = CASE action = "start" -> TRUE [] action = "finish" -> FALSE [] OTHER -> preview
    /\ terminal' = (action \in {"tool", "finish"})
    /\ UNCHANGED <<target, action, file, before, confirmed>>

Race ==
    /\ phase \in {"running", "executed"} /\ file = "empty" /\ file' = "other"
    /\ UNCHANGED <<phase, target, preview, action, before, terminal, confirmed>>

Commit ==
    /\ phase = "executed" /\ phase' = "ready"
    /\ IF action = "save" THEN file = "empty" /\ file' = target ELSE UNCHANGED file
    /\ terminal' = FALSE
    /\ UNCHANGED <<target, preview, action, before, confirmed>>

\* Poll failure is recoverable. An entered tool can already have written data.
Fail ==
    /\ phase \in {"running", "executed"} /\ phase' = "error"
    /\ target' = before.target
    /\ terminal' = (terminal \/ preview # before.preview)
    /\ UNCHANGED <<action, file, preview, before, confirmed>>

Recover ==
    /\ phase = "error" /\ phase' = IF terminal THEN "stopped" ELSE "ready"
    /\ UNCHANGED <<target, preview, action, file, before, terminal, confirmed>>

Next == Begin \/ Execute \/ Race \/ Commit \/ Fail \/ Recover \/ (phase = "stopped" /\ UNCHANGED vars)

RequestScope == phase \in {"running", "executed"} =>
    /\ action = "tool" => confirmed
    /\ before.preview => target = before.target /\ action \in {"adjust", "finish", "inspect"}
InspectionReadOnly == action = "inspect" => State = before
Recoverable == phase = "error" /\ ~terminal => State = before
StopOnPartial == [][(phase = "executed" /\ action \in {"tool", "finish"} /\ phase' = "error") => terminal']_vars
NoOverwrite == [][file # "empty" => file' = file]_vars
PublishOnlyCommitted == [][(file = "empty" /\ file' \in {"A", "B"}) =>
    action = "save" /\ ~preview /\ file' = before.target /\ phase' = "ready"]_vars
NoRetry == phase = "ready" => ~terminal
=============================================================================
