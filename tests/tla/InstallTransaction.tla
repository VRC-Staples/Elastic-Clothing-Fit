------------------------- MODULE InstallTransaction -------------------------
EXTENDS Naturals
\* Disjoint domains: one host install, one source-only ZIP build, or one
\* screenshot invocation. No claim of ordering or interference across domains.
\*
\* Install: tools/deploy.py owns child sequencing; UserInstall in
\* tests/test_deployment_profile.py owns live renames and preference replace.
\* Start after PREPARE recorded a recognized package or its absence and an
\* independent preference stamp. STAGE and scratch copying are abstracted.
\* Tokens stand for observed identities/stamps, not paths or actual bytes.
\* One drift at a recheck boundary; no ABA, TOCTOU within a check/rename,
\* rollback/cleanup I/O errors, power loss, second transaction, or recovery
\* after host death. A caught interrupt is not a process kill. On host kill
\* only host-owned state is frozen; the activation child may still be alive.
VARIABLES domain, previous, originalPrefs, install, archive, shot
vars == <<domain, previous, originalPrefs, install, archive, shot>>

InstallInit ==
    /\ domain = "install"
    /\ previous \in {"absent", "previous"}
    /\ originalPrefs \in {"absent", "original"}
    /\ install = [phase |-> "inspected", outcome |-> "pending",
                  live |-> previous, backup |-> "absent", backupMade |-> FALSE,
                  prefs |-> originalPrefs, workspace |-> FALSE, config |-> FALSE,
                  child |-> "not started", acknowledged |-> FALSE,
                  fresh |-> FALSE, drift |-> "none"]
    /\ archive = "inactive" /\ shot = "inactive"

ArchiveInit ==
    /\ domain = "archive"
    /\ \E mode \in {"direct", "scratch"}, existing \in BOOLEAN :
         archive = [mode |-> mode, phase |-> "writing", sealed |-> FALSE,
                    protected |-> existing, canonical |-> IF existing THEN "old" ELSE "absent",
                    private |-> "absent"]
    /\ previous = "absent" /\ originalPrefs = "absent"
    /\ install = "inactive" /\ shot = "inactive"

ScreenshotSlots == {"older", "timestamp", "suffix"}
ScreenshotInitial(collision) ==
    [path \in ScreenshotSlots |->
        IF path = "older" \/ (path = "timestamp" /\ collision) THEN "old" ELSE "absent"]

ScreenshotInit ==
    /\ domain = "screenshot"
    /\ \E collision \in BOOLEAN :
         shot = [collision |-> collision, phase |-> "allocate", output |-> "none",
                 entries |-> ScreenshotInitial(collision), attempted |-> 0,
                 finished |-> 0, written |-> 0, reported |-> FALSE]
    /\ previous = "absent" /\ originalPrefs = "absent"
    /\ install = "inactive" /\ archive = "inactive"

Init == InstallInit \/ ArchiveInit \/ ScreenshotInit

RootsMatch == install.drift # "roots"
WorkspaceMatches == install.drift # "workspace"
ConfigMatches == install.drift # "config"
Preflight == RootsMatch /\ install.prefs = originalPrefs /\ install.live = previous

\* External changes before live replacement or while activation is in progress
\* (including after the child exits, before the host commits). Missing or
\* foreign backups are possible only once the old installation has moved.
Drift(kind) ==
    /\ install.phase \in {"inspected", "staged", "activating", "ready"}
    /\ install.drift = "none"
    /\ CASE kind \in {"roots", "prefs", "live"} -> TRUE
         [] kind \in {"workspace", "config"} -> install.phase \in {"activating", "ready"}
         [] OTHER -> install.backupMade
    /\ install' = [install EXCEPT !.drift = kind,
         !.live = IF kind = "live" THEN "foreign" ELSE @,
         !.prefs = IF kind = "prefs" THEN "foreign" ELSE @,
         !.backup = CASE kind = "backup moved" -> "absent"
                       [] kind = "backup replaced" -> "foreign"
                       [] OTHER -> @]

CopyCandidate ==
    /\ install.phase = "inspected" /\ Preflight
    /\ install' = [install EXCEPT !.phase = "staged", !.workspace = TRUE, !.config = TRUE]

StageFails ==
    /\ install.phase = "inspected"
    /\ install' = [install EXCEPT !.phase = "done", !.outcome = "untouched"]

BackupPrevious ==
    /\ install.phase = "staged" /\ Preflight
    /\ install' = [install EXCEPT !.phase = "swap", !.backup = install.live,
                    !.backupMade = previous # "absent", !.live = "absent"]

RejectBeforeSwap ==
    /\ install.phase = "staged" /\ ~Preflight
    /\ install' = [install EXCEPT !.phase = "cleanup", !.outcome = "untouched"]

PromoteCandidate ==
    /\ install.phase = "swap"
    /\ install' = [install EXCEPT !.phase = "promoted", !.live = "candidate"]

StartActivation ==
    /\ install.phase = "promoted"
    /\ install' = [install EXCEPT !.phase = "activating", !.child = "running"]

\* A completed child can fail after writing preferences, or succeed without
\* changing the staged stamp. Neither observation alone authorizes commit.
ActivationExit(ok, wrote) ==
    /\ install.phase = "activating"
    /\ (ok \/ wrote) => RootsMatch /\ ConfigMatches /\ install.live = "candidate"
    /\ install' = [install EXCEPT !.phase = IF ok THEN "ready" ELSE "rollback",
                    !.child = "reaped", !.acknowledged = ok, !.fresh = wrote]

CommitPreferences ==
    /\ install.phase = "ready"
    /\ RootsMatch /\ install.prefs = originalPrefs /\ WorkspaceMatches /\ ConfigMatches
    /\ install.live = "candidate" /\ install.backup = previous /\ install.fresh
    /\ install' = [install EXCEPT !.phase = "committed", !.prefs = "candidate"]

\* Covers commit refusal/failure and caught interruption before replace. At
\* communicate(), the host must kill and wait before allowing rollback.
CatchFailure ==
    /\ install.phase \in {"swap", "promoted", "activating", "ready"}
    /\ install' = [install EXCEPT !.phase = IF install.phase = "activating" THEN "stopping" ELSE "rollback"]

ReapInterruptedActivation ==
    /\ install.phase = "stopping"
    /\ install' = [install EXCEPT !.phase = "rollback", !.child = "reaped"]

FinishCommit(interrupted) ==
    /\ install.phase = "committed"
    /\ install' = [install EXCEPT !.phase = "cleanup",
                    !.outcome = IF interrupted THEN "committed despite interruption" ELSE "success"]

RollbackSafe ==
    /\ RootsMatch /\ WorkspaceMatches /\ ConfigMatches
    /\ install.backup \in {"absent", previous}
    /\ install.live \in {"absent", previous, "candidate"}
    /\ previous # "absent" => previous \in {install.live, install.backup}

BeginRollback ==
    /\ install.phase = "rollback"
    /\ IF RollbackSafe
       THEN install' = [install EXCEPT !.phase = "restore",
                         !.live = IF install.live = "candidate" THEN "absent" ELSE @]
       ELSE install' = [install EXCEPT !.phase = "done", !.outcome = "refused rollback"]

RestoreBackup ==
    /\ install.phase = "restore"
    /\ install' = [install EXCEPT !.phase = "cleanup", !.outcome = "restored",
                    !.live = IF install.backup # "absent" THEN install.backup ELSE @,
                    !.backup = "absent"]

Cleanup ==
    /\ install.phase = "cleanup"
    /\ install' = [install EXCEPT !.phase = "done",
                    !.workspace = IF WorkspaceMatches THEN FALSE ELSE @,
                    !.backup = IF WorkspaceMatches THEN "absent" ELSE @,
                    !.config = IF ConfigMatches THEN FALSE ELSE @]

KillHost ==
    /\ install.phase \in {"swap", "promoted", "activating", "stopping", "ready",
                          "rollback", "restore", "committed", "cleanup"}
    /\ install' = [install EXCEPT !.phase = "killed"]

InstallNext ==
    /\ domain = "install"
    /\ \/ \E kind \in {"roots", "prefs", "live", "workspace", "config", "backup moved", "backup replaced"} : Drift(kind)
       \/ CopyCandidate \/ StageFails \/ BackupPrevious \/ RejectBeforeSwap
       \/ PromoteCandidate \/ StartActivation \/ CatchFailure \/ ReapInterruptedActivation
       \/ \E ok, wrote \in BOOLEAN : ActivationExit(ok, wrote)
       \/ CommitPreferences \/ \E interrupted \in BOOLEAN : FinishCommit(interrupted)
       \/ BeginRollback \/ RestoreBackup \/ Cleanup \/ KillHost
    /\ UNCHANGED <<domain, previous, originalPrefs, archive, shot>>

\* Source-only _archive_writer: direct runs publish by no-clobber rename/link;
\* cmd_install and run_all's implicit build instead publish in private scratch.
\* Only the canonical name can become occupied during writing. No native
\* replacement, provided archive, filesystem link attack, or ZIP byte model.
OccupyCanonical ==
    /\ archive.phase \in {"writing", "publish"} /\ archive.canonical = "absent"
    /\ archive' = [archive EXCEPT !.canonical = "old", !.protected = TRUE]

SealArchive ==
    /\ archive.phase = "writing"
    /\ archive' = [archive EXCEPT !.phase = "publish", !.sealed = TRUE]

PublishArchive ==
    /\ archive.phase = "publish"
    /\ archive' = [archive EXCEPT !.phase = "done",
         !.canonical = IF archive.mode = "direct" /\ archive.canonical = "absent" THEN "source" ELSE @,
         !.private = IF archive.mode = "scratch" THEN "source" ELSE @]

ArchiveFailure ==
    /\ archive.phase \in {"writing", "publish"}
    /\ archive' = [archive EXCEPT !.phase = "done"]

ArchiveNext ==
    /\ domain = "archive"
    /\ OccupyCanonical \/ SealArchive \/ PublishArchive \/ ArchiveFailure
    /\ UNCHANGED <<domain, previous, originalPrefs, install, shot>>

\* run_all passes <blend_root>/tmp; blender_screenshot creates a fresh child
\* of fit-test, using mkdtemp on collision. Model old folders, a same-second
\* collision, setup error and partial renders. Assume an ordinary stable
\* parent and valid basenames; no concurrent path redirection or Blender I/O.
AllocateScreenshot ==
    /\ shot.phase = "allocate"
    /\ LET output == IF shot.entries["timestamp"] = "absent" THEN "timestamp" ELSE "suffix"
       IN shot' = [shot EXCEPT !.phase = "render", !.output = output, !.entries[output] = "empty"]

ScreenshotSetupFails ==
    /\ shot.phase \in {"allocate", "render"}
    /\ shot' = [shot EXCEPT !.phase = "failed"]

\* A canceled render can still leave bytes behind; FINISHED can lack a
\* nonempty output. There are six distinct filenames in the new directory.
Views == 6
RenderScreenshot(ok, file) ==
    /\ shot.phase = "render" /\ shot.attempted < Views
    /\ shot' = [shot EXCEPT !.attempted = @ + 1,
                !.finished = IF ok THEN @ + 1 ELSE @,
                !.written = IF file THEN @ + 1 ELSE @,
                !.entries[shot.output] = IF file THEN "png" ELSE @,
                !.phase = IF shot.attempted + 1 = Views THEN "report" ELSE @]

FinishScreenshots ==
    /\ shot.phase = "report"
    /\ LET success == shot.finished = Views /\ shot.written = Views
       IN shot' = [shot EXCEPT !.phase = IF success THEN "done" ELSE "failed", !.reported = success]

ScreenshotNext ==
    /\ domain = "screenshot"
    /\ AllocateScreenshot \/ ScreenshotSetupFails \/ FinishScreenshots
       \/ \E ok, file \in BOOLEAN : RenderScreenshot(ok, file)
    /\ UNCHANGED <<domain, previous, originalPrefs, install, archive>>

Terminal ==
    CASE domain = "install" -> install.phase \in {"done", "killed"}
      [] domain = "archive" -> archive.phase = "done"
      [] OTHER -> shot.phase \in {"done", "failed"}

Next == InstallNext \/ ArchiveNext \/ ScreenshotNext \/ (Terminal /\ UNCHANGED vars)

\* Install invariants concern live objects and independent observations, not
\* a claimed status. A handled interruption after replace can report failure
\* without undoing the committed pair. Drift can prevent safe rollback.
InstallCommitPairsPackageAndPrefs ==
    domain = "install" =>
        /\ install.prefs = "candidate" => install.live = "candidate" /\ install.acknowledged /\ install.fresh
        /\ install.outcome \in {"success", "committed despite interruption"} => install.prefs = "candidate"

InstallFailureRestoresPriorState ==
    (domain = "install" /\ install.phase = "done" /\ install.outcome \in {"untouched", "restored"}) =>
        /\ install.live = (IF install.drift = "live" THEN "foreign" ELSE previous)
        /\ install.prefs = (IF install.drift = "prefs" THEN "foreign" ELSE originalPrefs)
        /\ install.backup = "absent"

InstallPreservesDriftedPaths ==
    domain = "install" =>
        /\ install.drift = "live" => install.live = "foreign"
        /\ install.drift = "prefs" => install.prefs = "foreign"
        /\ install.drift = "workspace" => install.workspace
        /\ install.drift = "config" => install.config
        /\ install.drift = "backup replaced" => install.backup = "foreign"
        /\ install.drift = "backup moved" => install.backup = "absent"
        /\ (install.phase = "done" /\ install.drift \in {"workspace", "config", "backup moved", "backup replaced"})
            => install.outcome = "refused rollback" /\ install.live = "candidate" /\ install.prefs = originalPrefs

InstallReapsBeforeRollback ==
    (domain = "install" /\ install.phase \in {"rollback", "restore", "cleanup", "done"}) =>
        install.child # "running"

InstallRetainsRecoveryOnKillOrRefusal ==
    (/\ domain = "install"
     /\ install.phase = "killed" \/ install.outcome = "refused rollback"
     /\ install.backupMade /\ install.live # "previous"
     /\ install.drift \notin {"workspace", "backup moved", "backup replaced"}) =>
        install.backup = "previous" /\ install.workspace

SourceBuildPreservesExistingArchive ==
    domain = "archive" =>
        /\ archive.protected => archive.canonical = "old"
        /\ archive.mode = "scratch" => archive.canonical # "source"

SourceBuildPublishesOnlyClosedArchive ==
    (domain = "archive" /\ "source" \in {archive.canonical, archive.private}) => archive.sealed

ScreenshotOutputIsIsolated ==
    domain = "screenshot" =>
        LET initial == ScreenshotInitial(shot.collision)
        IN /\ \A path \in ScreenshotSlots :
                  path # shot.output => shot.entries[path] = initial[path]
           /\ shot.output # "none" => initial[shot.output] = "absent"

ScreenshotReceiptRequiresAllViews ==
    domain = "screenshot" =>
        /\ shot.reported => shot.attempted = Views /\ shot.finished = Views /\ shot.written = Views
        /\ (shot.phase = "done") = shot.reported
        /\ (shot.phase = "failed") => shot.finished < Views \/ shot.written < Views
=============================================================================
