--------------------------- MODULE RestartHandoff ---------------------------
EXTENDS Naturals, Sequences
\* Two possible builds of the same ZIP, plus an oversized file. Model each
\* as two chunks, so a replacement during the read can produce a mixed copy.
\* A token represents the digest-bound bytes, not SHA-256 itself.
Builds == {"A", "B"}
Files == {<<a, b>> : a, b \in Builds} \cup {<<"A", "A", "A">>}
VARIABLES request, source, staged, phase, installed, enabled, saved, removed
VARIABLES slot, claimant, claims, successor, workspace, reopened
ownership == <<slot, claimant, claims, successor>>
project == <<workspace, reopened>>
archive == <<request, source, staged, installed, enabled, saved, removed>>
vars == <<phase, archive, ownership, project>>

Init ==
    /\ request \in Builds /\ source = <<request, request>>
    /\ staged = <<>> /\ phase = "pending" /\ installed = <<>>
    /\ enabled = FALSE /\ saved = FALSE /\ removed = FALSE
    /\ slot = "pending" /\ claimant = "none" /\ claims = 0 /\ successor = FALSE
    /\ workspace = "untouched" /\ reopened = FALSE

\* The child has the private request. The rename consumes only its own
\* script. Both a replay and an unrelated process can try at any time.
Claim(who) ==
    /\ who = "child" /\ slot = "pending"
    /\ slot' = "claimed" /\ claimant' = who /\ claims' = claims + 1
    /\ phase' = "copy"
    /\ UNCHANGED <<archive, successor, project>>

PublishSuccessor ==
    /\ slot = "free" /\ ~successor
    /\ slot' = "next" /\ successor' = TRUE
    /\ UNCHANGED <<phase, archive, claimant, claims, project>>

Replace ==
    /\ phase \notin {"cleanup", "reopen", "done"}
    /\ source' \in Files \ {source}
    /\ UNCHANGED <<request, staged, phase, installed, enabled, saved, removed>>

CopyChunk ==
    /\ phase = "copy" /\ Len(staged) < 2
    /\ staged' = Append(staged, source[Len(staged) + 1])
    /\ UNCHANGED <<request, source, phase, installed, enabled, saved, removed>>

Validate ==
    /\ phase = "copy" /\ Len(staged) = 2
    /\ phase' = IF Len(source) = 2 /\ staged = <<request, request>> THEN "install" ELSE "cleanup"
    /\ UNCHANGED <<request, source, staged, installed, enabled, saved, removed>>

Install ==
    /\ phase = "install" /\ installed' = staged /\ phase' = "enable"
    /\ UNCHANGED <<request, source, staged, enabled, saved, removed>>

Enable ==
    /\ phase = "enable" /\ enabled' = TRUE /\ phase' = "save"
    /\ UNCHANGED <<request, source, staged, installed, saved, removed>>

Save ==
    /\ phase = "save" /\ saved' = TRUE /\ phase' = "cleanup"
    /\ UNCHANGED <<request, source, staged, installed, enabled, removed>>

Fail ==
    /\ phase \in {"copy", "install", "enable", "save"} /\ phase' = "cleanup"
    /\ UNCHANGED <<request, source, staged, installed, enabled, saved, removed>>

Cleanup ==
    /\ phase \in {"cleanup", "reopen", "done"} /\ slot = "claimed"
    /\ slot' = "free" /\ staged' = <<>> /\ phase' = "reopen"
    /\ removed' \in IF saved THEN BOOLEAN ELSE {FALSE}
    /\ UNCHANGED <<request, source, installed, enabled, saved, claimant, claims, successor, project>>

ChangeProject ==
    /\ phase # "done" /\ workspace = "untouched"
    /\ workspace' \in {"dirty", "loaded", "target changed"}
    /\ UNCHANGED <<phase, archive, ownership, reopened>>

Reopen ==
    /\ phase = "reopen" /\ phase' = "done"
    /\ reopened' = (workspace = "untouched")
    /\ UNCHANGED <<workspace, ownership, archive>>

Next == (\E who \in {"child", "other"} : Claim(who))
        \/ PublishSuccessor \/ ChangeProject \/ Cleanup \/ Reopen
        \/ ((Replace \/ CopyChunk \/ Validate \/ Install \/ Enable \/ Save \/ Fail)
            /\ UNCHANGED <<ownership, project>>)
        \/ (phase = "done" /\ UNCHANGED vars)

OnlyVerifiedCopy == installed = <<>> \/ installed = <<request, request>>
NoEarlyDeletion == removed => saved /\ enabled /\ installed # <<>>
NoPartialActivation == (saved => enabled) /\ (enabled => installed # <<>>)
NoStagingLeak == phase = "done" => staged = <<>>
ChildOnlyClaim == phase # "pending" => claimant = "child"
ClaimOnce == claims <= 1
PreserveSuccessor == successor => slot = "next"
SafeReopen == reopened => workspace = "untouched"
=============================================================================
