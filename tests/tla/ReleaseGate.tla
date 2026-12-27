----------------------------- MODULE ReleaseGate -----------------------------
EXTENDS Naturals, Sequences
\* One candidate ZIP. Two possible builds of the same version, two required
\* suites, a threshold of three checks. Metadata and test evidence are
\* independent gates. A skip with a reason need not fail a nonempty suite.
VARIABLES archive, notes, setup, rows, header, phase
vars == <<archive, notes, setup, rows, header, phase>>
Builds == {"A", "B"}
Suites == {"fit", "tools"}
Good == [name |-> "fit", passed |-> 2, failed |-> 0, status |-> "ok"]
Other == [Good EXCEPT !.name = "tools", !.passed = 1]
Faults(s) == {s, [s EXCEPT !.name = "unknown"], [s EXCEPT !.passed = 0],
             [s EXCEPT !.failed = 1], [s EXCEPT !.status = "timeout"],
             [s EXCEPT !.status = "exit"], [s EXCEPT !.status = "unexplained"],
             [s EXCEPT !.status = "incomplete"]}
Init ==
    /\ archive \in Builds
    /\ notes \in [digest: Builds, minimum: {<<3, 2, 0>>, <<5, 2, 0>>}]
    /\ setup \in {"ok", "timeout", "error"}
    /\ rows \in {<<a,b>> : a \in Faults(Good), b \in Faults(Other) \cup {Good}}
    /\ header \in 2..4 /\ phase = "review"

Report ==
    /\ setup = "ok"
    /\ {rows[i].name : i \in DOMAIN rows} = Suites
    /\ \A i \in DOMAIN rows : rows[i].passed > 0 /\ rows[i].status = "ok"
    /\ rows[1].failed + rows[2].failed = 0
    /\ header = rows[1].passed + rows[2].passed /\ header >= 3

Next ==
    /\ UNCHANGED <<archive, notes, setup, rows, header>>
    /\ phase' = CASE phase = "review" -> IF Report THEN "metadata" ELSE "reject"
                  [] phase = "metadata" -> IF notes.digest = archive /\ notes.minimum = <<5, 2, 0>> THEN "accept" ELSE "reject"
                  [] OTHER -> phase

\* Enumerate the one acceptable fixture independently of the validator.
ExactRelease == phase \in {"accept", "reject"} =>
    ((phase = "accept") <=> (setup = "ok" /\ rows = <<Good, Other>> /\ header = 3 /\
                              notes = [digest |-> archive, minimum |-> <<5, 2, 0>>]))
=============================================================================
