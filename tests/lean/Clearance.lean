import Std

/- Exact arithmetic in one coordinate frame (Lean 4.24). A fixed plane has
   equation n · p = offset. For physical distances, n must be a unit outward
   normal. These results do not bound rounding, choose a contact plane, or
   establish clearance from a curved body by testing only the vertices. -/
namespace Clearance
open Std Lean.Grind Lean.Grind.OrderedRing

variable {R : Type} [Field R] [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R]

abbrev Point (R : Type) := Fin 3 → R

def signedGap (n : Point R) (offset : R) (p : Point R) :=
  n 0 * p 0 + n 1 * p 1 + n 2 * p 2 - offset

def trianglePoint (a b c : Point R) (u v w : R) : Point R :=
  fun i => u * a i + v * b i + w * c i

-- The vertex test is necessary and sufficient for the entire closed triangle,
-- including edges, coincident vertices and triangles of zero area.
theorem triangle_lower_bound (n a b c : Point R) (offset target : R) :
    (∀ u v w : R, 0 ≤ u → 0 ≤ v → 0 ≤ w → u + v + w = 1 →
      target ≤ signedGap n offset (trianglePoint a b c u v w)) ↔
    target ≤ signedGap n offset a ∧ target ≤ signedGap n offset b ∧
      target ≤ signedGap n offset c := by
  constructor
  · intro h
    have ha := h 1 0 0 zero_le_one (le_refl _) (le_refl _) (by grind)
    have hb := h 0 1 0 (le_refl _) zero_le_one (le_refl _) (by grind)
    have hc := h 0 0 1 (le_refl _) (le_refl _) zero_le_one (by grind)
    simp only [signedGap, trianglePoint] at ha hb hc ⊢
    grind
  · rintro ⟨ha, hb, hc⟩ u v w hu hv hw sum
    have affine : signedGap n offset (trianglePoint a b c u v w) =
        u * signedGap n offset a + v * signedGap n offset b + w * signedGap n offset c := by
      have : (u + v + w) * offset = offset := by rw [sum, Semiring.one_mul]
      simp only [signedGap, trianglePoint]
      grind
    rw [affine]
    have := mul_le_mul_of_nonneg_left ha hu
    have := mul_le_mul_of_nonneg_left hb hv
    have := mul_le_mul_of_nonneg_left hc hw
    have : (u + v + w) * target = target := by rw [sum, Semiring.one_mul]
    grind

section Correction
variable [DecidableLE R]

-- A scalar displacement along the fixed unit normal adds to the signed gap.
-- Only outward movement is allowed: the correction is max(0, target - gap).
def correction (target gap : R) := if target - gap ≤ 0 then 0 else target - gap

theorem correction_noop {target gap : R} (safe : target ≤ gap) : correction target gap = 0 := by
  unfold correction
  split <;> grind

theorem correction_safe (target gap : R) :
    0 ≤ correction target gap ∧ target ≤ gap + correction target gap := by
  unfold correction
  split <;> grind

theorem correction_minimal {target gap move : R} (outward : 0 ≤ move)
    (safe : target ≤ gap + move) : correction target gap ≤ move := by
  unfold correction
  split <;> grind

theorem correction_idempotent (target gap : R) :
    let corrected := gap + correction target gap
    corrected + correction target corrected = corrected := by
  dsimp only
  rw [correction_noop (correction_safe target gap).2, Semiring.add_zero]
end Correction

-- Parallel planes face each other. Any movement along their common axis
-- increases one gap by exactly the amount it decreases the other.
theorem corridor_infeasible {leftGap rightGap leftTarget rightTarget : R}
    (narrow : leftGap + rightGap < leftTarget + rightTarget) :
    ¬ ∃ move : R, leftTarget ≤ leftGap + move ∧ rightTarget ≤ rightGap - move := by
  grind

def squaredDistance (p q : Point R) :=
  let sq := fun i => (p i - q i) * (p i - q i)
  sq 0 + sq 1 + sq 2

-- Any single separating axis suffices. Bounds must enclose the points on
-- that axis. Strict separation keeps pairs tied at the search radius.
theorem axis_pruning (p q : Point R) (axis : Fin 3) {pLo pHi qLo qHi gap : R}
    (hp : pLo ≤ p axis ∧ p axis ≤ pHi) (hq : qLo ≤ q axis ∧ q axis ≤ qHi)
    (radius : 0 ≤ gap) (apart : pHi + gap < qLo ∨ qHi + gap < pLo) :
    gap * gap < squaredDistance p q := by
  have larger (x : R) (h : gap < x) : gap * gap < x * x := by
    have := mul_le_mul_of_nonneg_left (Preorder.le_of_lt h) radius
    have := mul_lt_mul_of_pos_right h (Preorder.lt_of_le_of_lt radius h)
    grind
  have far : gap * gap < (p axis - q axis) * (p axis - q axis) := by
    rcases apart with h | h
    · have := larger (q axis - p axis) (by grind)
      grind
    · exact larger _ (by grind)
  have square (x : R) : 0 ≤ x * x := by
    by_cases h : 0 ≤ x
    · exact mul_nonneg h h
    · have neg : 0 ≤ -x := by grind
      have := mul_nonneg neg neg
      grind
  have := square (p 0 - q 0)
  have := square (p 1 - q 1)
  have := square (p 2 - q 2)
  have axes : axis = 0 ∨ axis = 1 ∨ axis = 2 := by omega
  unfold squaredDistance
  rcases axes with rfl | rfl | rfl <;> grind

-- Use the same origin for both points. This also covers an entire rigid
-- group moving by one translation. It assumes exact, not float32, inputs.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem recenter_distance (p q origin : Point R) :
    squaredDistance (fun i => p i - origin i) (fun i => q i - origin i) = squaredDistance p q := by
  have cancel (i : Fin 3) : (p i - origin i) - (q i - origin i) = p i - q i := by grind
  simp only [squaredDistance, cancel]

end Clearance
