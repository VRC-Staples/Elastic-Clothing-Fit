------------------------- MODULE UpdateOwnership -------------------------
\* Each owner call is one lock acquisition. Discovery workers can outlive a
\* registration. Even a retired download holds the worker slot until exit.
\* A successful verification is an input, not a check of bytes or the network.

\* Two nightly builds deliberately share a tag but not a release identity.
Releases == {[tag |-> "stable", digest |-> "A"],
             [tag |-> "nightly", digest |-> "B"],
             [tag |-> "nightly", digest |-> "C"]}
NoRelease == [tag |-> "none", digest |-> "none"]
NoAttempt == [epoch |-> 0, release |-> NoRelease]
NoArchive == [path |-> <<>>, release |-> NoRelease]

\* verified is a witness from the worker, independent of readiness publication.
\* It survives shutdown so a late callback is observable after registration.
VARIABLES epoch, registered, checks, worker, stage, owner, verified
vars == <<epoch, registered, checks, worker, stage, owner, verified>>

Init ==
    /\ epoch = 1 /\ registered = TRUE /\ checks = {}
    /\ worker = NoAttempt /\ stage = "idle" /\ verified = NoAttempt
    /\ owner = [offer |-> NoRelease, status |-> "idle", progress |-> 0,
                attempt |-> NoAttempt, archive |-> NoArchive]

Retire ==
    /\ owner' = [owner EXCEPT !.status = "idle", !.attempt = NoAttempt, !.archive = NoArchive]
    /\ UNCHANGED <<checks, worker, stage, verified>>

Unregister ==
    /\ registered /\ registered' = FALSE /\ UNCHANGED epoch
    /\ Retire

Register ==
    /\ ~registered /\ epoch = 1 /\ registered' = TRUE /\ epoch' = 2
    /\ Retire

StartCheck ==
    /\ registered /\ epoch \notin checks
    /\ checks' = checks \cup {epoch}
    /\ owner' = [owner EXCEPT !.status = "checking"]
    /\ UNCHANGED <<epoch, registered, worker, stage, verified>>

PublishCheck(e, release) ==
    /\ checks' = checks \ {e}
    /\ owner' = IF registered /\ e = epoch
          THEN [owner EXCEPT !.offer = release, !.status = "available"] ELSE owner
    /\ UNCHANGED <<epoch, registered, worker, stage, verified>>

StartDownload ==
    /\ registered /\ stage = "idle" /\ owner.status = "available"
    /\ owner.attempt = NoAttempt
    /\ worker' = [epoch |-> epoch, release |-> owner.offer]
    /\ stage' = "running" /\ verified' = NoAttempt
    /\ owner' = [owner EXCEPT !.status = "downloading", !.progress = 0,
                  !.attempt = worker', !.archive = NoArchive]
    /\ UNCHANGED <<epoch, registered, checks>>

Owns == registered /\ worker.epoch = epoch /\ worker = owner.attempt

Progress ==
    /\ stage = "running" /\ stage' = "reported"
    /\ owner' = IF Owns THEN [owner EXCEPT !.progress = 50] ELSE owner
    /\ UNCHANGED <<epoch, registered, checks, worker, verified>>

\* The synthetic path identifies the worker's payload, not the latest offer.
Complete ==
    /\ stage \in {"running", "reported"} /\ stage' = "exiting"
    /\ verified' = worker
    /\ owner' = IF Owns THEN [owner EXCEPT
          !.attempt = NoAttempt, !.offer = worker.release, !.status = "ready", !.progress = 100,
          !.archive = [path |-> <<worker.epoch, worker.release.digest>>, release |-> worker.release]]
          ELSE owner
    /\ UNCHANGED <<epoch, registered, checks, worker>>

DownloadFailed ==
    /\ stage \in {"running", "reported"} /\ stage' = "exiting"
    /\ owner' = IF Owns THEN [owner EXCEPT !.attempt = NoAttempt, !.status = "error"] ELSE owner
    /\ UNCHANGED <<epoch, registered, checks, worker, verified>>

Exit ==
    /\ stage = "exiting" /\ stage' = "idle" /\ worker' = NoAttempt
    /\ UNCHANGED <<epoch, registered, checks, owner, verified>>

Next ==
    \/ StartCheck \/ StartDownload \/ Progress \/ Complete \/ DownloadFailed \/ Exit
    \/ \E e \in checks, r \in Releases : PublishCheck(e, r)
    \/ Unregister \/ Register
    \/ /\ epoch = 2 /\ ~registered /\ checks = {} /\ stage = "idle"
       /\ UNCHANGED vars

\* A check can replace the displayed offer and status, even when an archive
\* is installable. Neither is evidence of the release that was downloaded.
AttemptOwnership ==
    owner.attempt = IF registered /\ worker.epoch = epoch /\ stage \in {"running", "reported"}
                    THEN worker ELSE NoAttempt

InstallReadiness ==
    (owner.archive # NoArchive) = (registered /\ verified.epoch = epoch)

ReleaseIdentity ==
    owner.archive # NoArchive =>
        /\ owner.archive.release = verified.release
        /\ owner.archive.path = <<verified.epoch, verified.release.digest>>

\* Observe retired callbacks by the worker/check that advanced, not by Owns.
\* Stale progress, errors and discovery must not change *any* owner field.
RetiredCallbacksIgnored ==
    [][( \/ \E e \in checks \ checks' : ~registered \/ e # epoch
         \/ /\ stage \in {"running", "reported"} /\ stage' # stage
            /\ ~registered \/ worker.epoch # epoch
       ) => owner' = owner]_vars
=============================================================================
