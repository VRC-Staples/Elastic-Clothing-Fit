---------------------------- MODULE RegionReview ----------------------------
EXTENDS Naturals, Sequences

\* Bounded operator traces on synthetic scenes: before Fit, Show Starting
\* Position, a mapped fitted Preview, Local Wrap, and a fitted Protect Wrap.
\* Each profile runs the applicable slice, plus representative refusals.
\* Geometry, settings and the timeline are tokens, not Blender calculations.
\* One brush/pin kind per representation, at most two history entries, one
\* adjustment slot, one declared pair, one inspection area, and two samples.
\* Transactions are observed at return; staging/readback/restore failures and
\* wrong IDs/stamps are inputs. No revision hashing, Blender callbacks, GPU,
\* float32, rigging, or cleanup is verified. The fitted Protect Wrap fixture
\* tests strength refusal, not its transition from Show Starting Position.
\* Attachment sampling uses an explicit pair without Preview; default pairs
\* and exact sample values are outside the model. No Fit/Apply Fit/Cancel/Remove
\* workflow, scoring, or visual acceptance is implied.
VARIABLES s, receipt, broken

Profiles == {"idle", "start", "fitted", "local", "protected"}
Init ==
    /\ s = [profile |-> "idle", context |-> "owner",
            scene |-> "same body, frame and mesh identity", setting |-> "none",
            mesh |-> <<"base", 0>>, pinned |-> FALSE, history |-> <<>>, recovery |-> FALSE,
            editStamp |-> "current", inspect |-> "none", pair |-> <<"none", "current">>, move |-> "none",
            review |-> "none", samples |-> "none"]
    /\ receipt = <<"init", "none">> /\ broken = {}

\* These fixtures stand in for operations outside this module. Start/Fit do
\* not run in the model; previews never transfer ownership between fixtures.
Fixture(p) == [s EXCEPT !.profile = p]

Return(result, after) == [result |-> result, after |-> after]
Live == s.profile # "idle"
Owner == Live /\ s.context # "foreign" /\ ~s.recovery
Fitted == Owner /\ s.profile # "start"
IdleEdit == s.context # "busy" /\ s.editStamp = "current"
ProtectedStart == \E i \in 1..Len(s.history) : s.history[i].kind = "protected"
CanPlace == Owner /\ s.profile = "start" /\ s.context # "busy" /\ ~ProtectedStart
HasCorrection == \E i \in 1..Len(s.history) : s.history[i].kind = "correction"
Hide(view) == [view EXCEPT !.inspect = "none", !.review = "none"]
Stale(cache) == IF cache = "none" THEN "none" ELSE "stale"
Pair(kind) == <<kind, "current">>
PairStatus == IF s.pair[2] = "stale" THEN "stale" ELSE s.pair[1]
StalePair(pair) == IF pair[1] = "none" THEN pair ELSE <<pair[1], "stale">>
Edited(view) == [Hide(view) EXCEPT !.pair = StalePair(@), !.move = "none", !.samples = Stale(@)]
CoordinateEdits == {"brush", "opening", "protected", "correction"}
NewMesh(kind, depth) == <<kind, depth>>

AppendEdit(kind) ==
    LET after == [s EXCEPT !.history = Append(@, [kind |-> kind, mesh |-> s.mesh, pinned |-> s.pinned]),
                           !.mesh = IF kind \in CoordinateEdits THEN NewMesh(kind, Len(s.history) + 1) ELSE @,
                           !.pinned = IF kind = "pin" THEN ~@ ELSE @]
    IN IF kind = "pin" THEN Hide(after) ELSE Edited(after)

\* adjustments.py: the Blender poll holds while a Preview is suspended too.
Adjustment(arg) ==
    IF Live \/ s.context # "owner" \/ arg = "invalid" THEN Return("refused", s)
    ELSE IF arg = "list" /\ s.setting = "list" THEN Return("duplicate", s)
    ELSE IF s.setting # "none" THEN Return("refused", s)
    ELSE Return("stored", [s EXCEPT !.setting = arg])

\* inspection.py: Show owns the snapshot; navigation needs a visible area.
Inspect(arg) ==
    IF arg = "hide" THEN Return("hidden", Hide(s))
    ELSE IF arg = "show" THEN IF Fitted THEN Return("shown", [Hide(s) EXCEPT !.inspect = "overview"])
                              ELSE Return("refused", Hide(s))
    ELSE IF s.inspect = "none" \/ ~Fitted THEN Return("refused", s)
    ELSE IF arg = "all" THEN Return("shown", [s EXCEPT !.inspect = "overview", !.review = "none"])
    ELSE Return("focused", [s EXCEPT !.inspect = "contact", !.review = "none"])

\* opening_check.py: one bound opening, a section that cannot authorize a move,
\* and an unresolved declaration that Refresh must not bind to a new selection.
Placement(arg) ==
    IF arg = "clear" THEN Return("none", [s EXCEPT !.pair = Pair("none"), !.move = "none"])
    ELSE IF arg = "status" THEN Return(PairStatus, s)
    ELSE IF s.context = "foreign" THEN Return("stale", s)
    ELSE IF arg # "refresh" THEN Return(arg, [s EXCEPT !.pair = Pair(arg), !.move = "none"])
    ELSE IF s.pair[1] \in {"unbound", "none"} THEN Return(PairStatus, s)
    ELSE Return(s.pair[1], [s EXCEPT !.pair = Pair(s.pair[1]), !.move = "none"])

\* opening_move.py and fit_session.place: Review is staged; Use checks both
\* the chosen move and the sampled revision before exact live readback.
Position(arg) ==
    IF arg = "status" THEN Return(IF CanPlace /\ PairStatus = "outside" THEN s.move ELSE "none", s)
    ELSE IF arg = "dismiss" THEN Return("none", [s EXCEPT !.move = "none"])
    ELSE IF arg \in {"review", "protect"} THEN
        IF CanPlace /\ PairStatus = "outside"
        THEN Return("reviewed", [s EXCEPT !.move = IF arg = "protect" THEN "protected" ELSE "opening"])
        ELSE Return("refused", [s EXCEPT !.move = "none"])
    ELSE IF ~CanPlace \/ PairStatus # "outside" \/ s.move = "none" \/ arg \in {"wrong ID", "old stamp"}
         THEN Return("refused", s)
    ELSE IF arg = "bad readback" THEN Return("restored", [s EXCEPT !.move = "none"])
    ELSE Return("used", [AppendEdit(s.move) EXCEPT !.pair = Pair("verified")])

Restore(view, arg) ==
    LET keep == IF arg = "reset" THEN 0 ELSE Len(view.history) - 1
        saved == view.history[keep + 1]
        after == [view EXCEPT !.mesh = saved.mesh, !.pinned = saved.pinned,
                              !.history = SubSeq(@, 1, keep)]
    IN IF saved.mesh = view.mesh THEN Hide(after) ELSE Edited(after)

\* touchup.edit: pin and geometry share correction history on the fitted
\* side; the starting side only moves/unwinds the placement history.
Touch(arg) ==
    IF ~Owner \/ ~IdleEdit \/ (s.profile = "start" /\ arg \notin {"brush", "undo", "reset"})
    THEN Return("refused", s)
    ELSE IF arg \in {"undo", "reset"}
         THEN IF Len(s.history) = 0 THEN Return("refused", s) ELSE Return("reverted", Restore(s, arg))
         ELSE IF (s.profile = "start" /\ ~CanPlace) \/ s.profile \notin {"start", "fitted"}
              THEN Return("refused", s)
              ELSE Return("edited", AppendEdit(arg))

\* wrap_review.prepare_comparison and wrap_strengths.compare: the comparisons
\* have no persistent result. Incomplete measurement is not a passing report.
Compare(strengths, arg) ==
    IF ~Fitted \/ (strengths /\ (s.profile \in {"local", "protected"} \/ Len(s.history) > 0))
    THEN Return("refused", s)
    ELSE Return(IF arg = "incomplete" THEN "incomplete" ELSE "measured", s)

\* candidate_review.py: the UI starts from a focused contact area. Navigation
\* and preferences do not apply a candidate; Original is never eligible.
Review(arg) ==
    IF arg = "dismiss" THEN Return("none", [s EXCEPT !.review = "none"])
    ELSE IF arg = "start" THEN
        IF Fitted /\ s.profile = "fitted" /\ s.inspect = "contact"
        THEN Return("original", [s EXCEPT !.review = "original"])
        ELSE Return("refused", [s EXCEPT !.review = "none"])
    ELSE IF ~Fitted \/ s.review = "none" \/ arg = "old revision" THEN Return("refused", s)
    ELSE IF arg = "prefer" THEN Return("preferred", s)
    ELSE Return(arg, [s EXCEPT !.review = arg])

\* candidate_apply.py: preflight -> stage -> clear inspection -> write/read
\* back -> verify -> publish history, or restore. A failed restore must block
\* the Preview; the mesh is deliberately not assumed to have been restored.
ApplyCorrection(arg) ==
    IF s.review # "eligible" \/ arg \in {"wrong ID", "old revision"} THEN Return("refused", s)
    ELSE IF ~Fitted \/ ~IdleEdit \/ arg \in {"old stamp", "stage failure"} THEN Return("refused", [s EXCEPT !.review = "none"])
    ELSE IF arg = "bad readback" THEN Return("restored", Hide(s))
    ELSE IF arg = "lost restore" THEN Return("recovery", [Edited(s) EXCEPT !.mesh = <<"unverified", 0>>, !.recovery = TRUE])
    ELSE Return("applied", AppendEdit("correction"))

\* A scene-unit change invalidates millimetres even when the live mesh
\* matches the initial reference. Observe the two inputs independently.
SampleInputs == {"check", "geometry drift", "unit drift", "both drift"}
Attachments(arg) ==
    IF arg \in SampleInputs THEN
        IF arg \in {"geometry drift", "both drift"} \/ arg \in {"unit drift", "both drift"}
        THEN Return("unresolved", [s EXCEPT !.samples = "unresolved"])
        ELSE Return("samples", [s EXCEPT !.samples = "worst"])
    ELSE IF arg = "clear" THEN Return("none", [s EXCEPT !.samples = "none"])
    ELSE IF arg = "status" THEN Return(s.samples, s)
    ELSE IF s.samples \in {"worst", "reference"} THEN
         Return("focused", [s EXCEPT !.samples = IF @ = "worst" THEN "reference" ELSE "worst"])
    ELSE Return("refused", s)

Dispatch(op, arg) ==
    CASE op = "add_adjustment" -> Adjustment(arg)
      [] op = "inspect_fit" -> Inspect(arg)
      [] op = "check_placement" -> Placement(arg)
      [] op = "position_opening" -> Position(arg)
      [] op = "touch_up" -> Touch(arg)
      [] op = "compare_wrap" -> Compare(FALSE, arg)
      [] op = "compare_strengths" -> Compare(TRUE, arg)
      [] op = "review_fit" -> Review(arg)
      [] op = "apply_correction" -> ApplyCorrection(arg)
      [] op = "check_attachments" -> Attachments(arg)

Args == [add_adjustment |-> {"singleton", "list", "invalid"}, inspect_fit |-> {"show", "hide", "focus", "all"},
         check_placement |-> {"outside", "section", "unbound", "status", "refresh", "clear"},
         position_opening |-> {"review", "protect", "use", "wrong ID", "old stamp", "bad readback", "dismiss", "status"},
         touch_up |-> {"brush", "pin", "undo", "reset"}, compare_wrap |-> {"complete", "incomplete"},
         compare_strengths |-> {"complete", "incomplete"}, review_fit |-> {"start", "original", "screened", "eligible", "prefer", "old revision", "dismiss"},
         apply_correction |-> {"use", "wrong ID", "old revision", "old stamp", "stage failure", "bad readback", "lost restore"},
         check_attachments |-> SampleInputs \cup {"next", "previous", "status", "clear"}]
Comparisons == {"compare_wrap", "compare_strengths"}
Commands ==
    CASE s.profile = "idle" -> {"add_adjustment", "inspect_fit", "check_attachments", "compare_wrap", "compare_strengths"}
      [] s.profile = "start" -> {"add_adjustment", "check_placement", "position_opening", "touch_up"}
      [] s.profile = "fitted" -> Comparisons \cup {"inspect_fit", "touch_up", "review_fit", "apply_correction"}
      [] OTHER -> Comparisons

\* Check observed before/after state and replies, independent of Dispatch.
\* Do not define "current" or "successful" as a promise by the caller.
Observed(op, arg, result) ==
    LET diagnosis == op \in Comparisons \cup {"inspect_fit", "check_placement", "review_fit", "check_attachments"}
                     \/ (op = "position_opening" /\ arg \in {"review", "protect", "status", "dismiss"})
        edits == result \in {"used", "edited", "reverted", "applied", "restored", "recovery"}
        ruledOut == s.context = "foreign" \/ s.recovery \/ s.profile = "idle"
        sameCloth == <<s'.mesh, s'.pinned, s'.history>> = <<s.mesh, s.pinned, s.history>>
        checks ==
          [ReadOnlyDiagnosis |-> diagnosis => sameCloth /\ s'.setting = s.setting /\ s'.recovery = s.recovery,
           ScopedSettingsWrite |-> /\ s'.scene = s.scene /\ s'.profile = s.profile /\ s'.context = s.context
                                  /\ IF op = "add_adjustment"
                                     THEN /\ (result = "duplicate") = (s.profile = "idle" /\ s.context = "owner"
                                                                       /\ arg = "list" /\ s.setting = "list")
                                          /\ IF result = "stored" THEN s.profile = "idle" /\ s.setting = "none"
                                                                       /\ arg # "invalid" /\ s' = [s EXCEPT !.setting = arg]
                                                                  ELSE s' = s
                                     ELSE s'.setting = s.setting,
           LiveEditsOwned |-> edits => ~ruledOut /\ s.context # "busy"
                /\ (op # "position_opening" \/ (s.profile = "start" /\ ~ProtectedStart))
                /\ (op # "touch_up" \/ s.editStamp = "current")
                /\ (op # "touch_up" \/ result # "edited"
                    \/ (s.profile = "fitted" \/ (s.profile = "start" /\ arg = "brush" /\ ~ProtectedStart))),
           ExpiredEvidenceNotUsed |->
                /\ (op = "inspect_fit" /\ result = "focused") => s.inspect # "none" /\ ~ruledOut /\ s.profile # "start"
                /\ (op = "check_placement" /\ arg = "status" /\ s.pair[2] = "stale") => result = "stale"
                /\ (op = "check_placement" /\ arg = "refresh" /\ s.pair[1] = "unbound")
                    => s'.pair = s.pair /\ result \in {"unbound", "stale"}
                /\ (op = "check_placement" /\ arg = "refresh" /\ s.pair[1] = "section")
                    => s'.pair[1] = "section"
                /\ (op = "review_fit" /\ arg = "old revision") => result = "refused"
                /\ (op = "review_fit" /\ result = "original" /\ arg = "start") => s.inspect = "contact" /\ ~ruledOut
                /\ (op = "position_opening" /\ result = "reviewed") => s.pair = <<"outside", "current">> /\ s.profile = "start" /\ ~ruledOut
                /\ (op = "position_opening" /\ edits) => s.pair = <<"outside", "current">> /\ s.move # "none" /\ arg \notin {"wrong ID", "old stamp"}
                /\ (op = "apply_correction" /\ edits) => s.review = "eligible" /\ s.editStamp = "current"
                    /\ arg \notin {"wrong ID", "old revision", "old stamp", "stage failure"},
           ComparisonsRequireFit |-> (op \in Comparisons /\ result # "refused") =>
                    ~ruledOut /\ s.profile # "start"
                    /\ (op # "compare_strengths" \/ (Len(s.history) = 0 /\ s.profile \notin {"local", "protected"})),
           SamplingRequiresCurrentReference |->
                /\ (op = "check_attachments" /\ arg \in SampleInputs) =>
                    IF arg = "check"
                    THEN result = "samples" /\ s'.samples = "worst"
                    ELSE result = "unresolved" /\ s'.samples = "unresolved"
                /\ (op = "check_attachments" /\ result = "focused") => s.samples \in {"worst", "reference"},
           VerifiedEditsMatchReview |->
                /\ (result = "used") => arg = "use" /\ s'.mesh = NewMesh(s.move, Len(s.history) + 1)
                    /\ s'.pair = <<"verified", "current">> /\ s'.move = "none"
                /\ (result = "applied") => arg = "use" /\ s'.mesh = NewMesh("correction", Len(s.history) + 1)
                    /\ s'.review = "none" /\ s'.inspect = "none"
                /\ (result \in {"used", "applied"}) => Len(s'.history) = Len(s.history) + 1
                    /\ s'.history[Len(s'.history)].mesh = s.mesh /\ s'.history[Len(s'.history)].pinned = s.pinned
                    /\ s'.history[Len(s'.history)].kind = (IF result = "used" THEN s.move ELSE "correction"),
           FailedEditsRestore |->
                /\ (result \in {"refused", "restored"}) => sameCloth /\ s'.recovery = s.recovery
                /\ (op \in {"position_opening", "apply_correction"} /\ arg = "bad readback")
                    => result \in {"refused", "restored"} /\ sameCloth
                /\ (op = "position_opening" /\ result = "restored") => s'.move = "none" /\ s'.pair = s.pair,
           UnverifiedRollbackBlocks |-> /\ (result = "recovery") => s'.recovery /\ s'.history = s.history /\ s'.review = "none"
                                        /\ s.recovery => ~edits /\ s'.recovery,
           TouchUpRecordsEdit |-> result = "edited" =>
                /\ Len(s'.history) = Len(s.history) + 1
                /\ s'.history[Len(s'.history)] = [kind |-> arg, mesh |-> s.mesh, pinned |-> s.pinned]
                /\ IF arg = "pin" THEN s'.mesh = s.mesh /\ s'.pinned # s.pinned
                   ELSE s'.mesh # s.mesh /\ s'.pinned = s.pinned,
           ReversionRestoresHistory |-> result = "reverted" =>
                LET n == IF arg = "reset" THEN 1 ELSE Len(s.history)
                IN /\ n > 0
                   /\ s'.mesh = s.history[n].mesh /\ s'.pinned = s.history[n].pinned
                   /\ s'.history = SubSeq(s.history, 1, n - 1)]
    IN broken' = {name \in DOMAIN checks : ~checks[name]}

Invoke(op, arg) ==
    /\ Len(s.history) < 2 \/ <<op, arg>> \notin {<<"touch_up", "pin">>, <<"touch_up", "brush">>,
                                                <<"position_opening", "use">>, <<"apply_correction", "use">>}
    /\ LET reply == Dispatch(op, arg)
       IN /\ s' = reply.after /\ receipt' = <<op, reply.result>> /\ Observed(op, arg, reply.result)

\* Watched edits and ownership changes invalidate display evidence. An input
\* change can also invalidate the exact stamp of an already committed edit.
ContextChange(kind) ==
    /\ receipt[1] # "init" /\ kind # s.context
    /\ LET view == IF kind = "foreign" THEN Edited(s) ELSE s
       IN s' = [view EXCEPT !.context = kind,
                           !.editStamp = IF HasCorrection /\ kind = "foreign" THEN "stale" ELSE s.editStamp]
    /\ receipt' = <<"context", kind>> /\ broken' = {}

Next ==
    \/ /\ receipt[1] = "init" /\ \E p \in Profiles : s' = Fixture(p)
       /\ receipt' = <<"fixture", "ready">> /\ broken' = {}
    \/ /\ receipt[1] # "init" /\ \E op \in Commands : \E arg \in Args[op] : Invoke(op, arg)
    \/ \E kind \in {"owner", "foreign", "busy"} : ContextChange(kind)

ReadOnlyDiagnosis == "ReadOnlyDiagnosis" \notin broken
ScopedSettingsWrite == "ScopedSettingsWrite" \notin broken
LiveEditsOwned == "LiveEditsOwned" \notin broken
ExpiredEvidenceNotUsed == "ExpiredEvidenceNotUsed" \notin broken
ComparisonsRequireFit == "ComparisonsRequireFit" \notin broken
SamplingRequiresCurrentReference == "SamplingRequiresCurrentReference" \notin broken
VerifiedEditsMatchReview == "VerifiedEditsMatchReview" \notin broken
FailedEditsRestore == "FailedEditsRestore" \notin broken
UnverifiedRollbackBlocks == "UnverifiedRollbackBlocks" \notin broken
TouchUpRecordsEdit == "TouchUpRecordsEdit" \notin broken
ReversionRestoresHistory == "ReversionRestoresHistory" \notin broken
=============================================================================
