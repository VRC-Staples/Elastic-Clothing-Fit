import Std

namespace Safety

-- Split by Vertex Group: after a successful exact-name lookup, a whole face
-- separates when each corner belongs to that group. Shared boundary vertices
-- may be copied; this model counts face occurrences, not vertices or edges.
-- Regression: suite_mesh_tools.py, STEP 4 (" Cuff", "Cuff", and "  ").
def faceInGroup {Vertex : Type} (groups : Vertex → List String) (name : String)
    (face : List Vertex) : Bool :=
  face.all fun vertex => (groups vertex).contains name

theorem face_group_name_exact {Vertex : Type} (groups : Vertex → List String)
    (name : String) (face : List Vertex) :
    faceInGroup groups name face = true ↔ ∀ vertex ∈ face, name ∈ groups vertex := by
  simp only [faceInGroup, List.all_eq_true, List.contains_iff_mem]

def faceMultiplicity {Vertex : Type} [DecidableEq Vertex]
    (face : List Vertex) (faces : List (List Vertex)) : Nat :=
  faces.countP fun candidate => decide (candidate = face)

private theorem filtered_multiplicity {Vertex : Type} [DecidableEq Vertex]
    (keep : List Vertex → Bool) (face : List Vertex) (faces : List (List Vertex)) :
    faceMultiplicity face (faces.filter keep) =
      if keep face then faceMultiplicity face faces else 0 := by
  unfold faceMultiplicity
  induction faces with
  | nil => cases keep face <;> rfl
  | cons first rest ih =>
    by_cases same : first = face
    · subst first
      cases h : keep face <;> simp [h, ih]
    · cases h : keep first <;> simp [h, same, ih]

theorem group_partition_accounting {Vertex : Type} [DecidableEq Vertex]
    (groups : Vertex → List String) (name : String) (faces : List (List Vertex))
    (face : List Vertex) :
    (faceMultiplicity face (faces.filter (faceInGroup groups name)),
      faceMultiplicity face (faces.filter fun f => !(faceInGroup groups name f))) =
    if faceInGroup groups name face then (faceMultiplicity face faces, 0)
      else (0, faceMultiplicity face faces) := by
  rw [filtered_multiplicity, filtered_multiplicity]
  cases faceInGroup groups name face <;> rfl

-- A group row keeps its entries when its name changes. The resolved mapping
-- uses exact group names even when rig matching found a bone by case folding.
structure VertexGroup (Weight : Type) where
  name : String
  weights : List Weight

def retargetGroup {Weight : Type} (rename : String → String)
    (group : VertexGroup Weight) : VertexGroup Weight :=
  { group with name := rename group.name }

def bindingAllowed {Weight : Type} (rename : String → String) (donor target : String → Bool)
    (positive : Weight → Bool) (group : VertexGroup Weight) : Bool :=
  if donor group.name then target (rename group.name) || !(group.weights.any positive)
  else !(target (rename group.name))

def deformWeights {Weight : Type} (deforms : String → Bool) (positive : Weight → Bool)
    (group : VertexGroup Weight) : List Weight :=
  if deforms group.name then group.weights.filter positive else []

private theorem deform_weights_of_allowed {Weight : Type} (rename : String → String)
    (donor target : String → Bool) (positive : Weight → Bool) (group : VertexGroup Weight)
    (admitted : bindingAllowed rename donor target positive group = true) :
    deformWeights target positive (retargetGroup rename group) =
      deformWeights donor positive group := by
  cases hd : donor group.name <;> cases ht : target (rename group.name) <;>
    simp_all [bindingAllowed, deformWeights, retargetGroup]

-- Only for a retargeted skin using vertex groups, with admissible, exact renames
-- (no group/mask collisions). This does not prove equal poses or transforms.
-- Regression: check_geometry_tools.py, check_merge_bindings,
-- _check_deform_rebinding, and _check_mask_binding.
theorem guarded_retarget_keeps_deform_weights {Weight : Type} (rename : String → String)
    (donor target : String → Bool) (positive : Weight → Bool) (groups : List (VertexGroup Weight))
    (admitted : groups.all (bindingAllowed rename donor target positive) = true) :
    groups.map (fun group => deformWeights target positive (retargetGroup rename group)) =
      groups.map (deformWeights donor positive) := by
  induction groups with
  | nil => rfl
  | cons group rest ih =>
    simp only [List.all_cons, Bool.and_eq_true_iff] at admitted
    rw [List.map_cons, List.map_cons, deform_weights_of_allowed rename donor target positive group admitted.1,
      ih admitted.2]

-- Apply journals the old value before a write or removal. Model independently
-- addressable observable cells, including absence; a removed modifier's cell
-- stores its restorable settings, not its destroyed Blender pointer.
def writeCell {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value)
    (cell : Cell) (value : Option Value) : Cell → Option Value :=
  fun query => if query = cell then value else state query

def restore {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value) :
    List (Cell × Option Value) → Cell → Option Value
  | [] => state
  | (cell, old) :: rest => restore (writeCell state cell old) rest

def journalWrites {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value)
    (undo : List (Cell × Option Value)) : List (Cell × Option Value) →
    (Cell → Option Value) × List (Cell × Option Value)
  | [] => (state, undo)
  | (cell, next) :: rest => journalWrites (writeCell state cell next) ((cell, state cell) :: undo) rest

private theorem undo_write {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value)
    (cell : Cell) (next : Option Value) :
    writeCell (writeCell state cell next) cell (state cell) = state := by
  funext query
  by_cases same : query = cell
  · simp [writeCell, same]
  · simp [writeCell, same]

private theorem restore_journal {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value)
    (undo edits : List (Cell × Option Value)) :
    restore (journalWrites state undo edits).1 (journalWrites state undo edits).2 =
      restore state undo := by
  induction edits generalizing state undo with
  | nil => rfl
  | cons edit rest ih =>
    obtain ⟨cell, next⟩ := edit
    rw [journalWrites, ih, restore, undo_write]

private theorem journal_away {Cell Value : Type} [DecidableEq Cell] (state : Cell → Option Value)
    (undo edits : List (Cell × Option Value)) (query : Cell)
    (notEdited : query ∉ edits.map Prod.fst) (notLogged : query ∉ undo.map Prod.fst) :
    (journalWrites state undo edits).1 query = state query ∧
      query ∉ (journalWrites state undo edits).2.map Prod.fst := by
  induction edits generalizing state undo with
  | nil => exact ⟨rfl, notLogged⟩
  | cons edit rest ih =>
    obtain ⟨cell, next⟩ := edit
    simp only [List.map_cons, List.mem_cons, not_or] at notEdited
    have nextNotLogged : query ∉ ((cell, state cell) :: undo).map Prod.fst := by
      simp [notEdited.1, notLogged]
    simpa [journalWrites, writeCell, notEdited.1] using
      ih (writeCell state cell next) ((cell, state cell) :: undo) notEdited.2 nextNotLogged

-- The failure may follow any prefix, including repeated writes to one cell.
-- Preconditions: snapshots precede their effects, all rollback callbacks
-- succeed in reverse order, and there are no outside writes. A partially
-- completed primitive must be split into the individual effects it touched.
-- Regression: suite_fit_pipeline.py, _check_late_apply_rollback (marker
-- removal, promotion, first modifier removal; surviving modifiers checked by pointer).
theorem apply_partial_rollback {Cell Value : Type} [DecidableEq Cell]
    (before : Cell → Option Value) (plan : List (Cell × Option Value)) (completed : Nat) :
    let attempted := plan.take completed
    let (live, undo) := journalWrites before [] attempted
    restore live undo = before ∧
      ∀ cell, cell ∉ attempted.map Prod.fst → live cell = before cell ∧ cell ∉ undo.map Prod.fst := by
  change restore (journalWrites before [] (plan.take completed)).1
      (journalWrites before [] (plan.take completed)).2 = before ∧ _
  refine ⟨restore_journal before [] (plan.take completed), ?_⟩
  intro cell untouched
  exact journal_away before [] (plan.take completed) cell untouched (by simp)

end Safety
