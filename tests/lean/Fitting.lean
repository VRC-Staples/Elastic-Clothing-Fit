import Std

/- Exact arithmetic for deformation.py and pipeline.py (Lean 4.24).
   One scalar per coordinate, in any linearly ordered field. Where the runtime
   takes a square root we require a nonnegative result with the stated square;
   we do not assume that every field contains every root. No floating-point
   error bounds, mesh indexing, spatial search or Blender behavior are proved. -/
namespace Fitting
open Std Lean.Grind Lean.Grind.OrderedRing

variable {R : Type} [Field R] [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R]
variable {ι : Type}

def inside (lo hi x : R) : Prop := lo ≤ x ∧ x ≤ hi

/- Preserve-follow uses the fitted displacements *before* group offsets.
   Rows are already selected. Repeated rows count once per occurrence. -/
def mean (rows : List ι) (weight x : ι → R) : R :=
  (rows.map fun i => x i * weight i).sum / (rows.map weight).sum

private theorem sums (rows : List ι) {weight x : ι → R} {lo hi : R}
    (hw : ∀ i, 0 < weight i) (hx : ∀ i, inside lo hi (x i)) :
    let total := (rows.map weight).sum
    (rows = [] ∧ total = 0 ∨ 0 < total) ∧
      inside (lo * total) (hi * total) (rows.map fun i => x i * weight i).sum := by
  induction rows with
  | nil => simp [inside, Semiring.mul_zero, le_refl]
  | cons i rows ih =>
    have pos := hw i
    have := mul_le_mul_of_nonneg_right (hx i).1 (Preorder.le_of_lt pos)
    have := mul_le_mul_of_nonneg_right (hx i).2 (Preorder.le_of_lt pos)
    simp only [List.map_cons, List.sum_cons, inside] at ih ⊢
    grind

theorem normalized_bounds {rows : List ι} {weight x : ι → R} {lo hi : R}
    (hne : rows ≠ []) (hw : ∀ i, 0 < weight i) (hx : ∀ i, inside lo hi (x i)) :
    inside lo hi (mean rows weight x) := by
  obtain ⟨ht, hl, hu⟩ := sums rows hw hx
  have pos : 0 < (rows.map weight).sum := ht.resolve_left fun h => hne h.1
  unfold inside mean
  rw [Field.div_eq_mul_inv, Field.IsOrdered.le_mul_inv_iff_mul_le _ _ pos]
  refine ⟨hl, ?_⟩
  apply (Field.IsOrdered.mul_le_mul_iff_of_pos_right pos).mp
  rw [Semiring.mul_assoc, Field.inv_mul_cancel (Preorder.ne_of_gt pos), Semiring.mul_one]
  exact hu

theorem normalized_constant {rows : List ι} {weight : ι → R} (c : R)
    (hne : rows ≠ []) (hw : ∀ i, 0 < weight i) : mean rows weight (fun _ => c) = c := by
  have h := normalized_bounds (lo := c) (hi := c) (x := fun _ => c) hne hw
    (fun _ => ⟨le_refl _, le_refl _⟩)
  exact le_antisymm h.2 h.1

-- Both follow backends use 1 / max(distance, floor), with floor = 0.0001.
-- For a row passing the movement mask, scale the bounds by the strength.
theorem follow_bounds [DecidableLE R] {rows : List ι} {x : ι → R} {lo hi floor strength : R}
    (rest : R) (distance : ι → R) (hne : rows ≠ []) (hf : 0 < floor) (hs : 0 ≤ strength)
    (hx : ∀ i, inside lo hi (x i)) :
    let weight := fun i => 1 / (if distance i ≤ floor then floor else distance i)
    inside (rest + lo * strength) (rest + hi * strength) (rest + mean rows weight x * strength) := by
  intro weight
  have hw : ∀ i, 0 < weight i := by
    intro i
    dsimp only [weight]
    rw [Field.div_eq_mul_inv, Semiring.one_mul, Field.IsOrdered.inv_pos_iff]
    split <;> grind
  have h := normalized_bounds hne hw hx
  have := mul_le_mul_of_nonneg_right h.1 hs
  have := mul_le_mul_of_nonneg_right h.2 hs
  unfold inside
  grind

/- PreparedFit._smooth: a simultaneous pass averages the incident rows, or
   copies an isolated vertex. The blend may change with row and pass. -/
def mix (x y t : R) := x * (1 - t) + y * t

theorem mix_bounds {lo hi x y t : R} (hx : inside lo hi x) (hy : inside lo hi y)
    (ht : inside 0 1 t) : inside lo hi (mix x y t) := by
  have hc : 0 ≤ 1 - t := by have := ht.2; grind
  have := mul_le_mul_of_nonneg_right hx.1 hc
  have := mul_le_mul_of_nonneg_right hx.2 hc
  have := mul_le_mul_of_nonneg_right hy.1 ht.1
  have := mul_le_mul_of_nonneg_right hy.2 ht.1
  unfold inside mix
  grind

def smooth (neighbors : ι → List ι) (blend : Nat → ι → R) (x : ι → R) : Nat → ι → R
  | 0 => x
  | n + 1 => fun i =>
    let prev := smooth neighbors blend x n
    match neighbors i with
    | [] => prev i
    | j :: js => mix (prev i) (mean (j :: js) (fun _ => 1) prev) (blend n i)

theorem smoothing_stable (neighbors : ι → List ι) {blend : Nat → ι → R} {x : ι → R}
    {lo hi : R} (hb : ∀ n i, inside 0 1 (blend n i)) (hx : ∀ i, inside lo hi (x i))
    (passes : Nat) : ∀ i, inside lo hi (smooth neighbors blend x passes i) := by
  induction passes with
  | zero => exact hx
  | succ n ih =>
    intro i
    simp only [smooth]
    cases neighbors i with
    | nil => exact ih i
    | cons j js =>
      exact mix_bounds (ih i)
        (normalized_bounds (rows := j :: js) (by simp) (fun _ => zero_lt_one) ih) (hb n i)

/- Nonnegative distances (and ROOT weights) and their squares have the same
   order. In particular the strict pinning comparison cannot turn a tie into a win. -/
private theorem square_lt {x y : R} (hx : 0 ≤ x) (hy : 0 ≤ y) : x * x < y * y ↔ x < y := by
  constructor
  · intro h
    by_cases hle : y ≤ x
    · have := mul_le_mul_of_nonneg_left hle hy
      have := mul_le_mul_of_nonneg_right hle hx
      grind
    · grind
  · intro h
    have := mul_le_mul_of_nonneg_left (Preorder.le_of_lt h) hx
    have := mul_lt_mul_of_pos_right h (Preorder.lt_of_le_of_lt hx h)
    grind

/- compute_proximity_weights. The branches override the clipped ramp; in the
   interior the span floor already keeps the quotient in [0,1]. Start wins
   if thresholds coincide or are reversed. -/
inductive Curve where | linear | sharp | root | smooth

def curveValue (s w : R) : Curve → Prop
  | .linear => w = s
  | .sharp => w = s * s
  | .root => 0 ≤ w ∧ w * w = s
  | .smooth => w = s * s * (3 - 2 * s)

private theorem curve_mono {curve : Curve} {x y a b : R} (hx : inside 0 1 x)
    (hy : inside 0 1 y) (h : x ≤ y) (ha : curveValue x a curve) (hb : curveValue y b curve) :
    a ≤ b := by
  cases curve <;> simp only [curveValue] at ha hb
  · grind
  · have := mul_le_mul_of_nonneg_left h hx.1
    have := mul_le_mul_of_nonneg_right h hy.1
    grind
  · have := square_lt hb.1 ha.1
    grind
  · have nx : 0 ≤ 1 - x := by have := hx.2; grind
    have ny : 0 ≤ 1 - y := by have := hy.2; grind
    have factor : 0 ≤ 2 * (x * (1 - x) + y * (1 - y)) + x * (1 - y) + y * (1 - x) := by
      have := mul_nonneg hx.1 nx
      have := mul_nonneg hy.1 ny
      have := mul_nonneg hx.1 ny
      have := mul_nonneg hy.1 nx
      grind
    have := mul_nonneg (show 0 ≤ y - x by grind) factor
    grind

section Falloff
variable [DecidableLE R]

def remaining (start stop floor d : R) :=
  if d ≤ start then 1 else if stop ≤ d then 0 else
    1 - (d - start) / (if stop - start ≤ floor then floor else stop - start)

private theorem ramp {start stop floor d e : R} (hf : 0 < floor) (h : d ≤ e) :
    inside 0 1 (remaining start stop floor e) ∧ inside 0 1 (remaining start stop floor d) ∧
    remaining start stop floor e ≤ remaining start stop floor d := by
  let span := if stop - start ≤ floor then floor else stop - start
  have pos : 0 < span := by unfold span; split <;> grind
  have width : stop - start ≤ span := by unfold span; split <;> grind
  have inv := Preorder.le_of_lt (Field.IsOrdered.inv_pos_iff.mpr pos)
  have full := Field.mul_inv_cancel (Preorder.ne_of_gt pos)
  have mono := mul_le_mul_of_nonneg_right (show d - start ≤ e - start by grind) inv
  have bounds (z : R) : inside 0 1 (remaining start stop floor z) := by
    unfold remaining
    split
    · exact ⟨zero_le_one, le_refl _⟩
    split
    · exact ⟨le_refl _, zero_le_one⟩
    have := mul_nonneg (show 0 ≤ z - start by grind) inv
    have := mul_le_mul_of_nonneg_right (show z - start ≤ span by grind) inv
    rw [Field.div_eq_mul_inv]
    unfold inside
    grind
  refine ⟨bounds e, bounds d, ?_⟩
  by_cases early : d ≤ start
  · simpa only [remaining, if_pos early] using (bounds e).2
  by_cases late : stop ≤ e
  · have afterStart : ¬ e ≤ start := by grind
    simpa only [remaining, if_neg afterStart, if_pos late] using (bounds d).1
  have afterStart : ¬ e ≤ start := by grind
  have beforeStop : ¬ stop ≤ d := by grind
  simp only [remaining, if_neg early, if_neg afterStart, if_neg late, if_neg beforeStop,
    Field.div_eq_mul_inv]
  grind

theorem falloff_bounds {curve : Curve} {start stop floor d w : R} (hf : 0 < floor)
    (hw : curveValue (remaining start stop floor d) w curve) : inside 0 1 w := by
  have hr := (ramp (start := start) (stop := stop) hf (le_refl d)).1
  have zero : curveValue (0 : R) 0 curve := by cases curve <;> simp only [curveValue] <;> grind
  have one : curveValue (1 : R) 1 curve := by cases curve <;> simp only [curveValue] <;> grind
  exact ⟨curve_mono ⟨le_refl _, zero_le_one⟩ hr hr.1 zero hw,
    curve_mono hr ⟨zero_le_one, le_refl _⟩ hr.2 hw one⟩

theorem falloff_antitone {curve : Curve} {start stop floor d e a b : R} (hf : 0 < floor)
    (h : d ≤ e) (ha : curveValue (remaining start stop floor d) a curve)
    (hb : curveValue (remaining start stop floor e) b curve) : b ≤ a := by
  obtain ⟨he, hd, order⟩ := ramp (start := start) (stop := stop) hf h
  exact curve_mono he hd order hb ha
end Falloff

/- PreparedFit.evaluate adds the contributions of overlapping groups. Model
   the active terms only; the neutral influence has zero delta even before
   the runtime skips multipliers with magnitude below 0.0001. -/
def groupDelta (normal offset weight influence : R) :=
  normal * (offset * (influence / 100 - 1) * weight)

theorem neutral_influence (normal offset weight : R) : groupDelta normal offset weight 100 = 0 := by
  have nonzero : (100 : R) ≠ 0 := by grind
  rw [groupDelta, Field.div_eq_mul_inv, Field.mul_inv_cancel nonzero]
  grind

section Algebra
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R]

theorem additive_offsets (position normal offset : R) (groups : List (R × R)) :
    let delta := fun g : R × R => groupDelta normal offset g.1 g.2
    groups.foldl (fun p g => p + delta g) position = position + (groups.map delta).sum := by
  induction groups generalizing position with
  | nil => simp [Semiring.add_zero]
  | cons g gs ih => simp only [List.foldl_cons, List.map_cons, List.sum_cons, ih, Semiring.add_assoc]

/- _build_body_bvh uses the affine transform solved from cloth * local = body.
   Assume the exact matrix equation (linear columns and translation), not
   invertibility or accuracy of numpy.linalg.solve. -/
abbrev Point (R : Type) := Fin 3 → R
structure Affine (R : Type) where
  linear : Fin 3 → Point R
  shift : Point R

def dot (u v : Point R) := u 0 * v 0 + u 1 * v 1 + u 2 * v 2

def transform (m : Affine R) (p : Point R) : Point R := fun i => dot (m.linear i) p + m.shift i

theorem world_alignment (cloth body localMap : Affine R)
    (linear : ∀ i j, dot (cloth.linear i) (fun k => localMap.linear k j) = body.linear i j)
    (shift : transform cloth localMap.shift = body.shift) (p : Point R) :
    transform cloth (transform localMap p) = transform body p := by
  funext i
  simp only [transform, dot, ← linear, ← shift]
  grind

theorem displacement_transform (m : Affine R) (p q : Point R) (i : Fin 3) :
    transform m q i - transform m p i = dot (m.linear i) (fun k => q k - p k) := by
  simp only [transform, dot]
  grind

def squaredDistance (p q : Point R) := dot (fun i => p i - q i) (fun i => p i - q i)
end Algebra

theorem nearest_order (p a b : Point R) {da db : R} (ha : 0 ≤ da) (hb : 0 ≤ db)
    (sa : da * da = squaredDistance p a) (sb : db * db = squaredDistance p b) :
    squaredDistance p a < squaredDistance p b ↔ da < db := by
  rw [← sa, ← sb, square_lt ha hb]

end Fitting
