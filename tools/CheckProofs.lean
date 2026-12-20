import Lean

open Lean Elab

-- Check elaborated declarations, not source lines or user-controlled #print output.
private def checkStatement (name : Name) (type : Expr) : MetaM Unit := do
  Meta.forallTelescope type fun args goal => do
    let goal := goal.consumeMData
    if goal.isConstOf ``True then throwError "{name}: trivial conclusion"
    if goal.isAppOfArity ``Iff 2 && goal.appFn!.appArg! == goal.appArg! then
      throwError "{name}: identical sides of equivalence"
    if let some (_, a, b) := goal.eq? then
      if a == b then throwError "{name}: identical sides of equality"
    for arg in args do
      let premise := (← Meta.inferType arg).consumeMData
      if premise.isConstOf ``False || premise == goal then
        throwError "{name}: assumes False or its own conclusion"

-- Fingerprint kernel expressions, not pretty-printer output. Ignore binder
-- spelling and source annotations, but keep implicit arguments and universes.
private def fingerprint (e : Expr) : UInt64 :=
  match e with
  | .bvar i => hash (0, i)
  | .sort u => hash (1, u)
  | .const n us => hash (2, n, us)
  | .app f a => hash (3, fingerprint f, fingerprint a)
  | .lam _ t b i => hash (4, i, fingerprint t, fingerprint b)
  | .forallE _ t b i => hash (5, i, fingerprint t, fingerprint b)
  | .letE _ t v b _ => hash (6, fingerprint t, fingerprint v, fingerprint b)
  | .lit v => hash (7, v)
  | .proj n i a => hash (8, n, i, fingerprint a)
  | .mdata _ a => fingerprint a
  | .fvar .. | .mvar .. => unreachable! -- kernel declarations are closed

-- Keep one line per declaration. Follow local definitions and constructors
-- used by the statements, never theorem proof terms or unrelated executables.
private def snapshot (env : Environment) (claims : Array Name) (review : Bool) :
    MetaM (Array String) := do
  let mut todo := claims
  let mut seen := NameSet.empty
  let mut lines := #[]
  while let some name := todo.back? do
    todo := todo.pop
    if seen.contains name then continue
    seen := seen.insert name
    let some info := env.constants.map₂.find? name | continue
    todo := todo ++ info.type.getUsedConstants
    let mut line := s!"{name} {fingerprint info.type}"
    if let .inductInfo val := info then
      todo := todo ++ val.ctors.toArray
      line := line ++ s!" constructors {val.ctors}"
    if !info.isTheorem then
      if let some body := info.value? (allowOpaque := true) then
        todo := todo ++ body.getUsedConstants
        line := line ++ s!" := {fingerprint body}"
    if review && info.isTheorem then
      IO.println s!"{name} : {← Meta.ppExpr info.type}"
    lines := lines.push line
  return lines.qsort (· < ·)

private def inspectProofs : MetaM (Array Name) := do
  let env ← getEnv
  let mut names := #[]
  for (name, info) in env.constants.map₂ do
    if let .axiomInfo _ := info then throwError "{name}: local axiom"
    unless info.isTheorem do continue
    for dep in ← collectAxioms name do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains dep do
        throwError "{name}: unexpected axiom {dep}"
    -- Compiler auxiliaries also undergo the axiom check, but are not user claims.
    let user := privateToUserName name
    if user.isInternalOrNum || env.isProjectionFn name || (← findDeclarationRanges? name).isNone then continue
    checkStatement user info.type
    if !isPrivateName name then names := names.push name
  return names

-- Only ordinary data and proof declarations. A scoped command must pass on
-- both sides of `in`; in particular, `open ... in` cannot wrap an evaluator.
private partial def checkCommand (file : String) (publicAudit : Bool) (cmd : Syntax) : IO Unit := do
  if cmd.isOfKind ``Parser.Command.in then
    checkCommand file publicAudit cmd[0]
    checkCommand file publicAudit cmd[2]
    return
  if cmd.isOfKind ``Parser.Command.declaration then
    unless [``Parser.Command.definition, ``Parser.Command.abbrev, ``Parser.Command.theorem,
            ``Parser.Command.structure, ``Parser.Command.inductive].contains cmd[1].getKind do
      throw <| IO.userError s!"{file}: declaration {cmd[1].getKind} is not permitted"
  -- Trusted local evidence prints computed observations with #eval.
  else unless (!publicAudit && cmd.isOfKind ``Parser.Command.eval) ||
              [``Parser.Command.namespace, ``Parser.Command.section, ``Parser.Command.end,
               ``Parser.Command.variable, ``Parser.Command.omit, ``Parser.Command.open,
               ``Parser.Command.eoi].contains cmd.getKind do
    throw <| IO.userError s!"{file}: command {cmd.getKind} is not permitted"
  -- Inspect nested terms and tactics before elaboration, not just declarations
  -- that survive the kernel check. Allow plain `decide` and `decide +kernel`.
  if let some bad := cmd.find? (fun s =>
      if s.isOfKind ``Parser.Tactic.decide then
        s[1][0].getArgs.any fun item =>
          !(item[0].isOfKind ``Parser.Tactic.posConfigItem && item[0][1].getId == `kernel)
      else
        [``Parser.Term.set_option, ``Parser.Tactic.set_option, ``Parser.Term.attributes,
         ``Parser.Command.unsafe, ``Parser.Command.meta, ``Parser.Command.partial,
         ``byElab, ``Parser.Tactic.runTac, ``Parser.Tactic.nativeDecide,
         ``Parser.Tactic.bvDecide, ``Parser.Tactic.bvTrace, ``Parser.Tactic.bvCheck,
         ``Parser.Tactic.Grind.bvDecide, ``Parser.Tactic.Grind.bvTrace,
         ``Parser.Tactic.Grind.bvCheck, ``Parser.Tactic.Grind.bvDecidePush].contains s.getKind) then
    throw <| IO.userError s!"{file}: proof syntax {bad.getKind} is not permitted"

open Elab.Frontend in
private def checkedCommands (publicAudit : Bool) : FrontendM Unit := do
  let input ← getInputContext
  repeat
    updateCmdPos
    let state ← getCommandState
    let scope := state.scopes.head!
    let (cmd, parser, messages) := Parser.parseCommand input
      {env := state.env, options := scope.opts, currNamespace := scope.currNamespace,
       openDecls := scope.openDecls} (← getParserState) state.messages
    checkCommand input.fileName publicAudit cmd
    if messages.hasErrors then
      for msg in messages.toList do
        if msg.severity == .error then throw <| IO.userError (← msg.toString)
    setParserState parser
    setMessages messages
    elabCommandAtFrontend cmd
    if Parser.isTerminalCommand cmd || (← getCommandState).messages.hasErrors then break

private def checkFile (path : System.FilePath) (publicAudit review : Bool) :
    IO (Array String × Array String) := do
  let input := Parser.mkInputContext (← IO.FS.readFile path) path.toString
  let (header, parser, msgs) ← Parser.parseHeader input
  let opts := maxHeartbeats.set (maxRecDepth.set (warningAsError.set {} true) 512) 200000
  for msg in msgs.toList do
    unless msg.severity == .information do throw <| IO.userError (← msg.toString)
  -- processHeader loads extensions and can run initializers. Check the parsed
  -- header first, including imports in review and local evidence files.
  if HeaderSyntax.isModule header || !header.raw[1].isNone then
    throw <| IO.userError s!"{path}: module and prelude headers are not permitted"
  for dep in HeaderSyntax.imports header (includeInit := false) do
    unless (dep.module == `Init || dep.module == `Std) && !dep.isMeta && !dep.importAll do
      throw <| IO.userError s!"{path}: import {dep.module} is not permitted"
  unsafe enableInitializersExecution
  let (env, msgs) ← processHeader header opts msgs input (mainModule := .mkSimple path.fileStem.get!)
  for msg in msgs.toList do
    unless msg.severity == .information do throw <| IO.userError (← msg.toString)
  let (_, st) ← (checkedCommands publicAudit {inputCtx := input}).run
    {commandState := Command.mkState env {} opts, parserState := parser, cmdPos := parser.pos}
  for msg in st.commandState.messages.toList do
    unless msg.severity == .information do throw <| IO.userError (← msg.toString)
  let inspect : MetaM _ := do
    let claims ← inspectProofs
    let lines ← if publicAudit then snapshot (← getEnv) claims review else pure #[]
    return (claims.map (·.toString), lines)
  let (result, _) ← inspect.run'.toIO {fileName := path.toString, fileMap := input.fileMap, options := opts}
    {env := st.commandState.env}
  if result.1.isEmpty then throw <| IO.userError s!"{path}: no public theorems"
  return result

private def checkPin (pin : String) : IO Unit := do
  unless pin.trimAscii == s!"leanprover/lean4:v{Lean.versionString}".toSlice do
    throw <| IO.userError s!"Expected {pin.trimAscii}, got Lean {Lean.versionString}"

-- One row can cover several claims with the same implementation and assumptions.
-- Paths are relative to the project, even when the caller uses a scratch directory.
private def contracts (project root : System.FilePath) :
    IO (Std.HashMap System.FilePath (Array String)) := do
  let file := root / "contracts.txt"
  let mut byFile : Std.HashMap System.FilePath (Array String) := {}
  for line in ← IO.FS.lines file do
    if line.trimAscii.isEmpty || line.startsWith "#" then continue
    let [module, claims, source, assumptions, test] := (line.splitOn "|").map (·.trimAscii.toString)
      | throw <| IO.userError s!"{file}: expected five fields: {line}"
    if [module, claims, source, assumptions, test].any String.isEmpty then
      throw <| IO.userError s!"{file}: incomplete contract: {line}"
    for ref in [source, test] do
      let path := project / ref
      unless (← path.pathExists) && !(← path.isDir) do
        throw <| IO.userError s!"{file}: missing contract file {ref}"
    let path := root / (module ++ ".lean")
    unless ← path.pathExists do throw <| IO.userError s!"Missing module {path}"
    let mut names : Array String := byFile.getD path #[]
    for claim in (claims.splitOn " ").filter (!·.isEmpty) do
      let name := s!"{path.fileStem.get!}.{claim}"
      if names.contains name then throw <| IO.userError s!"{file}: duplicate contract for {name}"
      names := names.push name
    byFile := byFile.insert path names
  return byFile

private def audit (root : System.FilePath) (project : Option System.FilePath)
    (review := false) : IO Unit := do
  let required ← match project with
    | some dir => contracts dir root
    | none => pure {}
  let paths := (← root.walkDir).filter (·.extension == some "lean")
  if paths.isEmpty then throw <| IO.userError s!"{root}: no Lean files"
  let mut statements := #[]
  for path in paths.qsort (fun a b => a.toString < b.toString) do
    let (names, lines) ← checkFile path project.isSome review
    statements := statements ++ lines
    if project.isSome then
      let expected := required.getD path #[]
      for name in expected do
        unless names.contains name do throw <| IO.userError s!"{path}: missing theorem {name}"
      for name in names do
        unless expected.contains name do throw <| IO.userError s!"{path}: no contract for {name}"
    IO.println s!"{path.fileStem.get!}: {names.size} public theorems"
  if project.isSome then
    let lock := root / "statements.lock"
    if review then
      let candidate := root / "statements.candidate"
      IO.FS.writeFile candidate (String.intercalate "\n" statements.toList ++ "\n")
      IO.println s!"Review {candidate} against {lock}. The reviewed lock has not changed."
      return
    unless ← lock.pathExists do throw <| IO.userError s!"Missing reviewed statements: {lock}"
    let expected ← IO.FS.lines lock
    if expected != statements then
      let i := (expected.zip statements).findIdx (fun (a, b) => a != b)
      throw <| IO.userError s!"{lock}:{i+1}: statement or definition changed. Expected '{expected[i]?.getD "<end>"}', got '{statements[i]?.getD "<end>"}'. Run --review {root} and inspect the diff."
  IO.println s!"Lean {Lean.versionString}: {paths.size} files passed"

-- A broken import, parser or checker must not pass a negative test by accident.
private def rejects (reason : String) (action : IO Unit) : IO Unit := do
  try action
  catch error =>
    if error.toString.contains reason then return
    throw <| IO.userError s!"Expected '{reason}', got {error}"
  throw <| IO.userError s!"Checker accepted invalid input: {reason}"

private def selfTest : IO Unit := IO.FS.withTempDir fun root => do
  let src := root / "Sample.lean"
  let manifest := root / "contracts.txt"
  let good := "structure Input where\n  n : Nat\n  positive : 0 < n\ndef cap (n : Nat) := n+1\ntheorem Sample.bound (n : Nat) : n ≤ cap n := by unfold cap; omega\n"
  let row := "Sample | bound | Sample.lean | Natural numbers | Sample.lean\n"
  let run := audit root (some root) false
  IO.FS.writeFile src good
  IO.FS.writeFile manifest row
  audit root (some root) true
  rejects "Missing reviewed statements" run
  IO.FS.rename (root / "statements.candidate") (root / "statements.lock")
  IO.FS.writeFile src (good.replace "n ≤ cap n := by unfold cap; omega" "n ≤ cap n := Nat.le_succ n")
  run
  IO.FS.writeFile src (good.replace "(n : Nat) : n ≤ cap n" "(k : Nat) : k ≤ cap k")
  run
  for changed in [good.replace "n ≤ cap n" "n ≤ cap n + 1", good.replace "n+1" "n+2",
      good.replace "n ≤ cap n" "n ≠ 0 → n ≤ cap n"] do
    IO.FS.writeFile src changed
    rejects "statement or definition changed" run
  rejects "Expected leanprover" (checkPin "leanprover/lean4:v0.0.0")
  for (reason, text) in [
      ("sorry", "theorem unfinished : 0 < 1 := by sorry"),
      ("axiom", "axiom assumed : 0 < 1\ntheorem inherits : 0 < 1 := assumed"),
      ("not permitted", "private theorem compiled : 0 < 1 := by native_decide"),
      ("not permitted", "theorem compiled : 0 < 1 := by decide +native"),
      ("not permitted", "theorem compiled : 0 < 1 := by decide (config := {native := true})"),
      ("not permitted", "run_cmd pure ()"),
      ("not permitted", "initialize pure ()"),
      ("not permitted", "unsafe def raw := 1"),
      ("not permitted", "@[extern \"external\"] def nativeFn := 1"),
      ("not permitted", "def generated : Nat := by_elab pure default"),
      ("not permitted", "theorem dynamicProof : 0 < 1 := by run_tac pure (); decide"),
      ("not permitted", "#exit\ntheorem ignored : 0 < 1 := by sorry"),
      ("own conclusion", "theorem circular (p : Prop) (h : p) : p := h"),
      ("identical sides", "theorem same (x : Nat) : x = x := rfl"),
      ("trivial conclusion", "theorem vacuous : True := trivial"),
      ("not permitted", "set_option linter.unusedVariables false in\ntheorem silenced : 1 < 2 := by decide"),
      ("not permitted", "set_option warningAsError false"),
      ("not permitted", "set_option maxHeartbeats 0 in\ntheorem unlimited : True := by missing_tactic"),
      ("not permitted", "theorem deep : 1 < 2 := set_option maxRecDepth 1000000 in by decide"),
      ("not permitted", "theorem slow : 1 < 2 := by set_option maxHeartbeats 900000 in decide"),
      ("not explicitly referenced", "theorem unused (x : Nat) : 1 < 2 := by decide"),
      ("no contract", "theorem Sample.extra : 0 < 1 := by decide")] do
    IO.FS.writeFile src (good ++ text ++ "\n")
    rejects reason run
  let marker := root / "executed"
  for prefixText in ["", "open Nat in\n"] do
    IO.FS.writeFile src (good ++ prefixText ++ s!"#eval IO.FS.writeFile {repr marker.toString} \"ran\"\n")
    rejects "not permitted" run
    if ← marker.pathExists then throw <| IO.userError "Proof command executed before rejection"
    rejects "not permitted" (audit root (some root) true)
    if ← marker.pathExists then throw <| IO.userError "Review ran the proof command"
  IO.FS.writeFile src (good ++ "#eval cap 2\n")
  audit root none
  for preamble in ["import Lean", "import Std\nimport MissingProofDependency", "prelude",
                   "module\npublic import Lean"] do
    IO.FS.writeFile src (preamble ++ "\n" ++ good)
    rejects "not permitted" run
  -- Avoid invoking an external decision procedure even for well-typed goals.
  IO.FS.writeFile src ("import Std\n" ++ good ++
    "theorem bits (word : BitVec 32) (pixel : BitVec 4) :\n" ++
    "    let offset := 2 * pixel.zeroExtend 32\n" ++
    "    ((word ^^^ 0x55555555#32) >>> offset) &&& 3 = ((word >>> offset) &&& 3) ^^^ 1 := by bv_decide\n")
  rejects "not permitted" run
  IO.FS.writeFile src "-- No results\n"
  rejects "no public theorems" run
  IO.FS.writeFile src good
  for (reason, entry) in [
      ("missing theorem", row.replace "bound" "bound deleted"),
      ("Missing module", row.replace "Sample |" "Gone |"),
      ("incomplete contract", row.replace "Natural numbers" ""),
      ("missing contract file", row.replace "Sample.lean" "removed.py"),
      ("duplicate contract", row ++ row)] do
    IO.FS.writeFile manifest entry
    rejects reason run
  IO.FS.writeFile manifest row
  IO.FS.createDir (root / "nested")
  IO.FS.writeFile (root / "nested" / "Added.lean") "theorem Added.extra : 0 < 1 := by decide\n"
  rejects "no contract for Added.extra" run
  IO.println "Checker self-tests passed"

def main (args : List String) : IO Unit := do
  checkPin (← IO.FS.readFile "lean-toolchain")
  -- Resolve proof imports from the running toolchain, never from LEAN_PATH.
  searchPathRef.set (← getBuiltinSearchPath (← getBuildDir))
  -- A heartbeat budget cannot interrupt a blocking command or external tool.
  let watchdog ← IO.asTask (prio := .dedicated) do
    let deadline := (← IO.monoMsNow) + 240000
    while (← IO.monoMsNow) < deadline do
      IO.sleep 250
      if ← IO.checkCanceled then return
    IO.eprintln "Lean proof audit exceeded 240 seconds"
    IO.Process.exit 124
  try
    match args with
    | ["--self-test"] => selfTest
    | ["--review", dir] => audit dir (some ".") true
    | ["--local", dir] => audit dir none
    | [dir] => audit dir (some ".")
    | [dir, project] => audit dir (some project)
    | _ => throw <| IO.userError "Expected a proof directory, --review DIR, --local DIR or --self-test"
  finally
    IO.cancel watchdog
