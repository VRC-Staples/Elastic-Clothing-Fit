import Std

/- Exact arithmetic in one coordinate frame. A fixed plane has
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

-- Projecting along n changes the margin at every other wall too. This
-- identity uses a common frame and holds even for opposing normals.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem contact_transfer (n wall p : Point R) (offset move : R) :
    signedGap wall offset (fun i => p i + move * n i) =
    signedGap wall offset p + move * signedGap wall 0 n := by
  simp only [signedGap]
  grind

-- An exact unit-normal projection restores its own missing margin. A second
-- fixed plane stays feasible iff its spare gap covers the signed loss.
theorem joint_contact (n wall p : Point R) (offset other target required : R)
    (unit : signedGap n 0 n = 1) :
    let move := target - signedGap n offset p
    let result := fun i => p i + move * n i
    signedGap n offset result = target ∧
      (required ≤ signedGap wall other result ↔
       -(move * signedGap wall 0 n) ≤ signedGap wall other p - required) := by
  intro move result
  dsimp only [result]
  rw [contact_transfer, contact_transfer, unit, Semiring.mul_one]
  dsimp only [move]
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

-- For an upright garment, +Y buys space behind the body and removes the
-- same amount in front. The tightest sampled bounds are lower ≤ y ≤ upper.
-- These claims start AFTER choosing the sections and taking row medians.
section Placement
variable [DecidableLE R]

def nearestShift (lower upper : R) : R :=
  if 0 ≤ lower then lower else if upper ≤ 0 then upper else 0

-- No feasible translation has smaller magnitude than the one nearest zero.
theorem nearest_shift {lower upper : R} (room : lower ≤ upper) :
    let y := nearestShift lower upper
    lower ≤ y ∧ y ≤ upper ∧
      ∀ x : R, lower ≤ x → x ≤ upper → (y ≤ x ∧ 0 ≤ y) ∨ (x ≤ y ∧ y ≤ 0) := by
  simp only [nearestShift]
  split
  · grind
  · split <;> grind

end Placement

-- With conflicting bounds the midpoint equalizes the deficits. Every
-- other translation has at least that much shortfall on one of the sides.
theorem balanced_shift {lower upper : R} (tight : upper < lower) :
    let y := (lower + upper) / (1 + 1)
    0 < lower - y ∧ lower - y = y - upper ∧
      ∀ x : R, lower - y ≤ lower - x ∨ lower - y ≤ x - upper := by
  intro y
  have pos : (0 : R) < 1 + 1 := by
    have : (0 : R) < 1 := zero_lt_one
    grind
  have twice : y * (1 + 1) = lower + upper := by
    dsimp only [y]
    rw [Field.div_eq_mul_inv, Semiring.mul_assoc, Field.inv_mul_cancel (Preorder.ne_of_gt pos), Semiring.mul_one]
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

-- In a fixed projection, two edges following straight paths give a
-- quadratic signed double area. Endpoints alone can miss a reversal.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem area_path (ax ay bx bY cx cy dx dy t : R) :
    let blend := fun p q => (1 - t) * p + t * q
    blend ax cx * blend bY dy - blend ay cy * blend bx dx =
      (1-t)*(1-t)*(ax*bY - ay*bx) +
      (1-t)*t*((ax*dy - ay*dx) + (cx*bY - cy*bx)) +
      t*t*(cx*dy - cy*dx) := by
  intro blend
  dsimp only [blend]
  grind

-- The cross term contains two mixed determinants, hence twice the floor.
-- A sufficient test, not a necessary one or a proof of surface clearance.
theorem area_floor {a mixed b floor t : R}
    (initial : floor ≤ a) (cross : floor + floor ≤ mixed) (last : floor ≤ b)
    (lo : 0 ≤ t) (hi : t ≤ 1) :
    floor ≤ (1-t)*(1-t)*a + (1-t)*t*mixed + t*t*b := by
  have s : 0 ≤ 1 - t := by grind
  have := mul_le_mul_of_nonneg_left initial (mul_nonneg s s)
  have := mul_le_mul_of_nonneg_left cross (mul_nonneg s lo)
  have := mul_le_mul_of_nonneg_left last (mul_nonneg lo lo)
  grind

-- After reaching the first wall, move in the component of the second
-- normal tangent to it. A parallel pair has no such direction. This
-- addresses two fixed supports only; the solver rechecks every other wall.
theorem corner_slide (first second p : Point R) (a b target : R)
    (u : signedGap first 0 first = 1) (v : signedGap second 0 second = 1)
    (independent : 0 < 1 - signedGap first 0 second * signedGap first 0 second) :
    let c := signedGap first 0 second
    let tangent := fun i => second i - c * first i
    let step := (target - signedGap second b p) / (1 - c*c)
    let result := fun i => p i + step * tangent i
    signedGap first a result = signedGap first a p ∧
      signedGap second b result = target := by
  intro c tangent step result
  have same : signedGap second 0 first = c := by
    simp only [c, signedGap]
    grind
  have along (n : Point R) :
      signedGap n 0 tangent = signedGap n 0 second - c * signedGap n 0 first := by
    simp only [tangent, signedGap]
    grind
  have orthogonal : signedGap first 0 tangent = 0 := by
    rw [along, u, Semiring.mul_one]
    dsimp only [c]
    grind
  have advance : signedGap second 0 tangent = 1 - c*c := by rw [along, v, same]
  have exactStep : step * (1 - c*c) = target - signedGap second b p := by
    dsimp only [step]
    rw [Field.div_eq_mul_inv, Semiring.mul_assoc,
        Field.inv_mul_cancel (Preorder.ne_of_gt independent), Semiring.mul_one]
  dsimp only [result]
  rw [contact_transfer, contact_transfer, orthogonal, advance, exactStep]
  grind

-- If contact blocks a proposed material vote at one corner, giving both
-- corners the same adjustment preserves their relative displacement.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem carry_vote (a b allowed : R) :
    (b + (allowed - a)) - allowed = b - a := by
  grind

-- The diagnostic checks that a nonnegative combination of plane gaps
-- cancels every coordinate and leaves a strictly negative constant.
theorem contact_conflict (terms : List (R × (Point R → R)))
    (weights : ∀ t ∈ terms, 0 ≤ t.1)
    (negative : ∀ p, (terms.map (fun t => t.1 * t.2 p)).sum < 0) :
    ¬ ∃ p, ∀ t ∈ terms, 0 ≤ t.2 p := by
  rintro ⟨p, feasible⟩
  have nonneg : 0 ≤ (terms.map (fun t => t.1 * t.2 p)).sum := by
    clear negative
    induction terms with
    | nil => simp
    | cons t ts ih =>
      simp only [List.forall_mem_cons] at weights feasible
      have := mul_nonneg weights.1 feasible.1
      have := ih weights.2 feasible.2
      simp only [List.map_cons, List.sum_cons]
      grind
  have := negative p
  grind

-- Project a necessary length bound onto a neighbor's support normal.
-- The normal need not be unit length. The reach may be rounded upward.
theorem edge_reach (n p q : Point R) (offset reach : R)
    (supported : 0 ≤ signedGap n offset p) (outward : 0 ≤ reach)
    (bound : signedGap n 0 n * squaredDistance p q ≤ reach * reach) :
    0 ≤ signedGap n (offset - reach) q := by
  let d := fun i => p i - q i
  let loss := signedGap n 0 d
  let minor := fun i j => n i * d j - n j * d i
  have identity : signedGap n 0 n * squaredDistance p q =
      loss * loss + minor 0 1 * minor 0 1 + minor 1 2 * minor 1 2 + minor 2 0 * minor 2 0 := by
    simp only [loss, minor, d, signedGap, squaredDistance]
    grind
  have square (x : R) : 0 ≤ x * x := by
    by_cases h : 0 ≤ x
    · exact mul_nonneg h h
    · have neg : 0 ≤ -x := by grind
      have := mul_nonneg neg neg
      grind
  have within : loss * loss ≤ reach * reach := by
    have := square (minor 0 1)
    have := square (minor 1 2)
    have := square (minor 2 0)
    grind
  have cap : loss ≤ reach := by
    by_cases h : reach < loss
    · have := mul_le_mul_of_nonneg_left (Preorder.le_of_lt h) outward
      have := mul_lt_mul_of_pos_right h (Preorder.lt_of_le_of_lt outward h)
      grind
    · grind
  have change : signedGap n (offset - reach) q = signedGap n offset p + reach - loss := by
    simp only [loss, d, signedGap]
    grind
  grind

-- Two initially tight walls at p and q, with tolerated loss tol per end.
-- The edge reach uses the difference of the normals. The other reach
-- uses their sum against twice the displacement of the midpoint.
theorem midpoint_travel (a b p q x y : Point R) (tol edge travel : R)
    (left : signedGap a 0 p - tol ≤ signedGap a 0 x)
    (right : signedGap b 0 q - tol ≤ signedGap b 0 y)
    (he : 0 ≤ edge) (ht : 0 ≤ travel)
    (length : let d := fun i => a i - b i
              signedGap d 0 d * squaredDistance x y ≤ edge * edge)
    (shift : let s := fun i => a i + b i
             signedGap s 0 s * squaredDistance (fun i => x i + y i) (fun i => p i + q i) ≤ travel * travel) :
    signedGap (fun i => a i - b i) 0 (fun i => p i - q i) ≤ edge + travel + 4 * tol := by
  let d := fun i => a i - b i
  let s := fun i => a i + b i
  let u := fun i => x i + y i
  let v := fun i => p i + q i
  have h₁ := edge_reach d x y (signedGap d 0 x) edge (by simp only [signedGap]; grind) he length
  have h₂ := edge_reach s u v (signedGap s 0 u) travel (by simp only [signedGap]; grind) ht shift
  simp only [signedGap, d, s, u, v] at left right h₁ h₂ ⊢
  grind

-- A patch translates along one unit direction. The amplitude range
-- bounds the change of any edge vector, including at a stationary rim.
-- Taking width zero gives rigid translation of the core.
theorem taper_edge (p q n : Point R) (a b width : R)
    (unit : signedGap n 0 n = 1) (lo : -width ≤ a - b) (hi : a - b ≤ width) :
    squaredDistance (fun i => (p i + a * n i) - (q i + b * n i))
      (fun i => p i - q i) ≤ width * width := by
  have eq : squaredDistance (fun i => (p i + a * n i) - (q i + b * n i))
      (fun i => p i - q i) = (a - b) * (a - b) * signedGap n 0 n := by
    simp only [squaredDistance, signedGap]
    grind
  rw [eq, unit, Semiring.mul_one]
  have := mul_nonneg (show 0 ≤ width - (a - b) by grind) (show 0 ≤ width + (a - b) by grind)
  grind

-- The nearest admissible split preserves both padded reference sheets
-- after a common translation along their separating axis. Pins and
-- insufficient reference gaps are separate cases in the solver.
theorem translated_separator [DecidableLE R] (low high shift pad middle : R)
    (room : low + pad + pad ≤ high) :
    let delta := nearestShift (low + shift + pad - middle) (high + shift - pad - middle)
    low + shift + pad ≤ middle + delta ∧ middle + delta + pad ≤ high + shift ∧
      ∀ x : R, low + shift + pad ≤ middle + x → middle + x + pad ≤ high + shift →
        (delta ≤ x ∧ 0 ≤ delta) ∨ (x ≤ delta ∧ delta ≤ 0) := by
  intro delta
  have bounds : low + shift + pad - middle ≤ high + shift - pad - middle := by grind
  obtain ⟨lower, upper, nearest⟩ := nearest_shift bounds
  refine ⟨by grind, by grind, ?_⟩
  intro x left right
  exact nearest x (by grind) (by grind)

-- One coordinate of a shared corner. With weights proportional to inverse
-- squared altitude, this minimizes squared relative corner errors. Include
-- every incident vote (zero for an already satisfied face).
theorem shared_corner (votes : List (R × R)) (mean other : R)
    (positive : ∀ p ∈ votes, 0 ≤ p.1)
    (balanced : (votes.map (fun p => p.1 * (mean - p.2))).sum = 0) :
    (votes.map (fun p => p.1 * (mean - p.2) * (mean - p.2))).sum ≤
    (votes.map (fun p => p.1 * (other - p.2) * (other - p.2))).sum := by
  have sq : 0 ≤ (other - mean) * (other - mean) := by
    by_cases h : 0 ≤ other - mean
    · exact mul_nonneg h h
    · have neg : 0 ≤ mean - other := by grind
      have := mul_nonneg neg neg
      grind
  have bound (xs : List (R × R)) (pos : ∀ p ∈ xs, 0 ≤ p.1) :
      (xs.map (fun p => p.1 * (mean - p.2) * (mean - p.2))).sum +
      (other - mean + (other - mean)) * (xs.map (fun p => p.1 * (mean - p.2))).sum ≤
      (xs.map (fun p => p.1 * (other - p.2) * (other - p.2))).sum := by
    induction xs with
    | nil => simp only [List.map_nil, List.sum_nil, Semiring.mul_zero]; grind
    | cons x tail ih =>
      have := mul_nonneg (pos x (by simp)) sq
      have rest := ih (fun p hp => pos p (List.mem_cons_of_mem _ hp))
      simp only [List.map_cons, List.sum_cons]
      grind
  have result := bound votes positive
  rw [balanced, Semiring.mul_zero] at result
  grind

-- Along a unit material direction, the three barycentric derivatives
-- sum to zero and have magnitude at most the reciprocal shortest altitude.
-- Sort the three scalar lifts with their derivatives. The middle lift
-- cancels, so a single range budget suffices for the whole face.
theorem spread_bound (low mid high a b c bound room : R)
    (left : low ≤ mid) (right : mid ≤ high) (constant : a + b + c = 0)
    (ha : -bound ≤ a ∧ a ≤ bound) (hc : -bound ≤ c ∧ c ≤ bound)
    (budget : (high - low) * bound ≤ room) :
    -room ≤ low * a + mid * b + high * c ∧ low * a + mid * b + high * c ≤ room := by
  have l : 0 ≤ mid - low := by grind
  have r : 0 ≤ high - mid := by grind
  have := mul_le_mul_of_nonneg_left ha.1 l
  have := mul_le_mul_of_nonneg_left ha.2 l
  have := mul_le_mul_of_nonneg_left hc.1 r
  have := mul_le_mul_of_nonneg_left hc.2 r
  have cancel : mid * (a + b + c) = 0 := by rw [constant, Semiring.mul_zero]
  grind

-- Apply one translation to both ends of a short edge. At each supported
-- endpoint the step can spend positive clearance, never the tolerance.
theorem shared_step [DecidableLE R] (p q n d : Point R) (offset tol scale : R)
    (start : -tol ≤ signedGap n offset p) (nonneg : 0 ≤ tol)
    (cap : scale * (-(n 0 * d 0 + n 1 * d 1 + n 2 * d 2)) ≤
      (if 0 ≤ signedGap n offset p then signedGap n offset p else 0)) :
    let move := fun (x : Point R) i => x i + scale * d i
    (∀ i, move q i - move p i = q i - p i) ∧ -tol ≤ signedGap n offset (move p) := by
  intro move
  constructor
  · intro i
    simp only [move]
    grind
  · have change : signedGap n offset (move p) =
        signedGap n offset p + scale * (n 0 * d 0 + n 1 * d 1 + n 2 * d 2) := by
      simp only [signedGap, move]
      grind
    split at cap <;> grind

-- The first projection can start inside the obstacle. Each constraint
-- on the common translation must subtract its own endpoint's offset,
-- even for an initially clear endpoint. No feasible start is assumed.
omit [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem joint_start {I : Type} (p n : I → Point R) (offset : I → R) (d : Point R) (tol : R) :
    (∀ i, -tol ≤ signedGap (n i) (offset i) (fun j => p i j + d j)) ↔
    (∀ i, -tol ≤ signedGap (n i) (-(signedGap (n i) (offset i) (p i))) d) := by
  have translate (i : I) : signedGap (n i) (offset i) (fun j => p i j + d j) =
      signedGap (n i) (-(signedGap (n i) (offset i) (p i))) d := by
    simp only [signedGap]
    grind
  simp only [translate]

-- Moving two endpoints to one wall removes the old normal separation
-- and replaces it with the difference of their own clearance margins.
-- This can shorten an edge even when both projections clear the wall.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem exit_edge (p q n : Point R) (wall a b u v : R)
    (unit : signedGap n 0 n = 1)
    (hp : signedGap n wall p + u = a) (hq : signedGap n wall q + v = b) :
    let gap := signedGap n wall p - signedGap n wall q
    squaredDistance (fun i => p i + u * n i) (fun i => q i + v * n i) + gap * gap =
      squaredDistance p q + (a - b) * (a - b) := by
  intro gap
  have normal : (u - v) * (u - v) * signedGap n 0 n = (u - v) * (u - v) := by
    rw [unit, Semiring.mul_one]
  have delta : a - b = gap + (u - v) := by unfold gap; grind
  rw [delta]
  simp only [squaredDistance, gap, signedGap] at normal ⊢
  grind

-- Different owners may backtrack by different amounts. Every frozen
-- plane on that owner remains feasible, including repeated contact rows.
theorem patch_backtrack {I V : Type} (owner : I → V) (p q : V → Point R)
    (n : I → Point R) (offset : I → R) (t : V → R) (tol : R)
    (start : ∀ i, -tol ≤ signedGap (n i) (offset i) (p (owner i)))
    (finish : ∀ i, -tol ≤ signedGap (n i) (offset i) (q (owner i)))
    (fraction : ∀ v, 0 ≤ t v ∧ t v ≤ 1) (i : I) :
    let v := owner i
    (-tol ≤ signedGap (n i) (offset i) (fun j => (1 - t v) * p v j + t v * q v j)) := by
  intro v
  have left := mul_le_mul_of_nonneg_left (start i) (show 0 ≤ 1 - t v from by
    have := (fraction v).2
    grind)
  have right := mul_le_mul_of_nonneg_left (finish i) (fraction v).1
  simp only [signedGap, v] at left right ⊢
  grind

-- Count edge occurrences, including shared edges repeated by two faces.
-- If the boundary is included and no new opposition is allowed, every
-- resolved occurrence contributes exactly one to the global decrease.
theorem patch_opposition {E : Type} (edges : List E) (before after touched : E → Bool)
    (outside : ∀ e ∈ edges, touched e = false → after e = before e)
    (inside : ∀ e ∈ edges, touched e = true → after e = true → before e = true) :
    (edges.filter before).length = (edges.filter after).length +
      (edges.filter fun e => touched e && before e && !after e).length := by
  induction edges with
  | nil => rfl
  | cons e es ih =>
    have tail := ih (fun f hf => outside f (List.mem_cons_of_mem e hf))
                    (fun f hf => inside f (List.mem_cons_of_mem e hf))
    have same := outside e (by simp)
    have keep := inside e (by simp)
    cases ht : touched e <;> cases hb : before e <;> cases ha : after e <;>
      simp [ht, hb, ha] at same keep ⊢ <;> omega

end Clearance
