import Std

/- Saved fit restore gate after decoding and shape validation. Finite floating
   point values and the float32 maximum share an exact integer scale (e.g.
   units of 2⁻¹⁰⁷⁴). None represents a non-finite component, which poisons
   at least one comparison. This is not a proof of decoding or rounding. -/
namespace Storage

def scan : List (Option Int) → Option (Int × Int)
  | [] => some (0, 0)
  | none :: _ => none
  | some x :: xs => (scan xs).map fun p => (min x p.1, max x p.2)

def admitted (limit : Int) : Option (Int × Int) → Prop
  | none => False
  | some (lo, hi) => -limit ≤ lo ∧ hi ≤ limit

-- A successful pair of extrema checks excludes one bad component even
-- among an arbitrary number of valid vertices. Both endpoints are inclusive.
theorem coordinate_range (limit : Int) (nonnegative : 0 ≤ limit) (xs : List (Option Int)) :
    admitted limit (scan xs) ↔ ∀ item ∈ xs, ∃ x, item = some x ∧ -limit ≤ x ∧ x ≤ limit := by
  induction xs with
  | nil => simp [scan, admitted, nonnegative]
  | cons head rest ih =>
    rw [List.forall_mem_cons, ← ih]
    cases head with
    | none => simp [scan, admitted]
    | some x =>
      simp only [scan]
      cases scan rest with
      | none => simp [admitted]
      | some pair =>
        obtain ⟨lo, hi⟩ := pair
        simp [admitted, Int.le_min, Int.max_le, and_assoc, and_left_comm, and_comm]

end Storage
