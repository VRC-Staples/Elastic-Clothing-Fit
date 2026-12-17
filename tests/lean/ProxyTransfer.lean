import Std

/- Run with `lean tests/lean/ProxyTransfer.lean` (Lean 4.24). Model one mesh in
   common fixed-point units. This covers raw movement before smoothing, falloff,
   group offsets and follow. It does not model Blender or floating-point rounding. -/
namespace ProxyTransfer

abbrev Point := Fin 3 → Int

def gap (a b : Point) : Int :=
  let sq := fun i => (a i - b i) * (a i - b i)
  sq 0 + sq 1 + sq 2

-- The runtime checks the whole original prefix before gathering fitted rows.
-- A fitted vertex need not be at the same index as its row in that gather.
theorem aligned_transfer {n k : Nat} (original : Fin n → Point)
    (before after : Fin (n + k) → Point)
    (aligned : ∀ i : Fin n, before (i.castAdd k) = original i)
    (fitted : Fin n) :
    let j := fitted.castAdd k
    -- Even a coincident preserved point cannot win the strict pinning test.
    (∀ preserved : Fin n, ¬ gap (before j) (original preserved) < gap (before j) (original fitted)) ∧
    -- At full strength this movement lands exactly on the wrapped sample.
    (∀ axis, original fitted axis + (after j axis - before j axis) = after j axis) := by
  dsimp only
  rw [aligned fitted]
  constructor
  · intro preserved
    have sq (x : Int) : 0 ≤ x * x := by
      by_cases h : 0 ≤ x
      · exact Int.mul_nonneg h h
      · have neg : x ≤ 0 := by omega
        exact Int.mul_nonneg_of_nonpos_of_nonpos neg neg
    have h : 0 ≤ gap (original fitted) (original preserved) :=
      Int.add_nonneg (Int.add_nonneg (sq _) (sq _)) (sq _)
    have zero : gap (original fitted) (original fitted) = 0 := by simp [gap]
    omega
  · intro axis
    omega

-- One coordinate of a two-movement blend, clearing the denominator. With
-- positive weight on a different movement, no finite anchor weight is exact.
theorem neighbor_bias (anchor neighbor ownWeight otherWeight : Int)
    (different : anchor ≠ neighbor) (positive : 0 < otherWeight) :
    anchor * (ownWeight + otherWeight) ≠ anchor * ownWeight + neighbor * otherWeight := by
  rw [Int.mul_add]
  intro same
  exact different (Int.eq_of_mul_eq_mul_right (Int.ne_of_gt positive) (by omega))

end ProxyTransfer
