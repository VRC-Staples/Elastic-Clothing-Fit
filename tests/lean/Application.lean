import Std

/- Discrete specifications for mesh tools, list editing and the restart handoff.
   A face key includes both material and world coordinates. This says nothing
   about Blender's choice of keys, vertex welding or floating-point equality. -/
namespace Application

-- Splitting by any label then joining without welding preserves multiplicities,
-- including duplicate faces. Repeat the result for a sequence of partitions.
theorem partition_preserves_faces {α : Type} (select isFace : α → Bool) (faces : List α) :
    (((faces.filter select) ++ (faces.filter fun f => !(select f))).filter isFace).length =
      (faces.filter isFace).length := by
  simp only [List.filter_append, List.length_append]
  induction faces with
  | nil => rfl
  | cons f fs ih =>
    simp only [List.filter_filter] at ih
    cases hs : select f <;> cases hm : isFace f <;> simp [hs, hm] <;> omega

-- Removing a settings row leaves every earlier entry in place and shifts
-- later rows one place left. Out-of-range indices have no effect.
theorem remove_group_row {α : Type} (rows : List α) (index j : Nat) :
    (rows.eraseIdx index)[j]? = rows[if j < index then j else j + 1]? := by
  induction rows generalizing index j with
  | nil => simp
  | cons r rs ih =>
    cases index with
    | zero => simp [List.eraseIdx]
    | succ index =>
      cases j with
      | zero => simp [List.eraseIdx]
      | succ j =>
        by_cases h : j < index <;> simp [List.eraseIdx, ih, h]

-- A control is identified by its group, row and field, not just its name.
-- Successful requests remove just their own controls, even in a batch.
def correct {α : Type} [DecidableEq α] (blocked : List α) : List α → List α
  | [] => blocked
  | key :: rest => correct (blocked.filter (· != key)) rest

theorem remaining_rejections {α : Type} [DecidableEq α] (blocked edits : List α) (key : α) :
    key ∈ correct blocked edits ↔ key ∈ blocked ∧ key ∉ edits := by
  induction edits generalizing blocked with
  | nil => simp [correct]
  | cons first rest ih =>
    simp only [correct, ih, List.mem_filter, bne_iff_ne, List.mem_cons]
    simp [and_assoc]

-- _stage_verified_archive checks the remaining byte budget before each write.
-- This is a size check, not a proof about SHA-256, files or installation.
def withinBudget : Nat → List Nat → Bool
  | _, [] => true
  | budget, size :: rest => if size > budget then false else withinBudget (budget - size) rest

theorem archive_bound (budget : Nat) (sizes : List Nat) :
    withinBudget budget sizes = true ↔ sizes.sum ≤ budget := by
  induction sizes generalizing budget with
  | nil => simp [withinBudget]
  | cons n ns ih =>
    simp only [withinBudget, List.sum_cons]
    split
    · simp; omega
    · rw [ih]; omega

end Application
