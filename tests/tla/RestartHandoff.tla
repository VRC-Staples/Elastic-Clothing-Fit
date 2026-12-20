--------------------------- MODULE RestartHandoff ---------------------------
EXTENDS Naturals, Sequences
\* Two possible builds of the same ZIP, plus an oversized file. Model each
\* as two chunks, so a replacement during the read can produce a mixed copy.
\* A token represents the digest-bound bytes, not SHA-256 itself.
Builds == {"A", "B"}
Files == {<<a, b>> : a, b \in Builds} \cup {<<"A", "A", "A">>}
VARIABLES request, source, staged, phase, installed, enabled, saved, removed
vars == <<request, source, staged, phase, installed, enabled, saved, removed>>

Init ==
    /\ request \in Builds /\ source = <<request, request>>
    /\ staged = <<>> /\ phase = "copy" /\ installed = <<>>
    /\ enabled = FALSE /\ saved = FALSE /\ removed = FALSE

Replace ==
    /\ phase \notin {"cleanup", "done"}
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
    /\ phase = "cleanup" /\ staged' = <<>> /\ phase' = "done"
    /\ removed' \in IF saved THEN BOOLEAN ELSE {FALSE}
    /\ UNCHANGED <<request, source, installed, enabled, saved>>

Next == Replace \/ CopyChunk \/ Validate \/ Install \/ Enable \/ Save \/ Fail \/ Cleanup
        \/ (phase = "done" /\ UNCHANGED vars)

OnlyVerifiedCopy == installed = <<>> \/ installed = <<request, request>>
NoEarlyDeletion == removed => saved /\ enabled /\ installed # <<>>
NoPartialActivation == (saved => enabled) /\ (enabled => installed # <<>>)
NoStagingLeak == phase = "done" => staged = <<>>
=============================================================================
