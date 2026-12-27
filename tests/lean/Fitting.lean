import Std

/- Exact arithmetic for deformation.py and pipeline.py.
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

-- Extra normal travel on a bodysuit is limited by the unused wrap.
-- This bounds the increment, not the smoothed position or body clearance.
theorem bodysuit_lift {amount normal outward fade : R}
    (ha : inside 0 1 amount) (hn : 0 ≤ normal)
    (ho : inside 0 (amount * normal) outward) (hf : inside 0 1 fade) :
    inside 0 ((1 - amount) * normal) (outward * (1 - amount) * fade) := by
  have h := mul_le_mul_of_nonneg_right ha.2 hn
  have hu : outward ≤ normal := by have := ho.2; grind
  have hc : 0 ≤ 1 - amount := by have := ha.2; grind
  have low := mul_le_mul_of_nonneg_right ho.1 hc
  have high := mul_le_mul_of_nonneg_right hu hc
  have bound := mix_bounds (lo := 0) (hi := (1 - amount) * normal)
    (x := 0) (y := outward * (1 - amount)) (by unfold inside; grind)
    (by unfold inside; grind) hf
  unfold mix inside at bound
  unfold inside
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

/- compute_proximity_weights. Only a positive span uses a curve. -/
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

def clipped (start stop d : R) :=
  if d ≤ start then start else if stop ≤ d then stop else d

def remaining (start stop d : R) :=
  1 - (clipped start stop d - start) / (stop - start)

-- Equal and reversed thresholds use the inclusive start step, not a
-- collapsed ramp. Even the narrowest positive span uses its actual width.
def proximityWeight (start stop d w : R) (curve : Curve) : Prop :=
  if stop ≤ start then w = (if d ≤ start then 1 else 0)
  else curveValue (remaining start stop d) w curve

private theorem ramp {start stop d e : R} (width : start < stop) (h : d ≤ e) :
    inside 0 1 (remaining start stop e) ∧ inside 0 1 (remaining start stop d) ∧
    remaining start stop e ≤ remaining start stop d := by
  have pos : 0 < stop - start := by grind
  have inv := Preorder.le_of_lt (Field.IsOrdered.inv_pos_iff.mpr pos)
  have full := Field.mul_inv_cancel (Preorder.ne_of_gt pos)
  have bounds (z : R) : inside 0 1 (remaining start stop z) := by
    have := mul_nonneg (show 0 ≤ clipped start stop z - start by unfold clipped; grind) inv
    have := mul_le_mul_of_nonneg_right
      (show clipped start stop z - start ≤ stop - start by unfold clipped; grind) inv
    unfold inside remaining
    rw [Field.div_eq_mul_inv]
    grind
  refine ⟨bounds e, bounds d, ?_⟩
  have := mul_le_mul_of_nonneg_right
    (show clipped start stop d - start ≤ clipped start stop e - start by unfold clipped; grind) inv
  simp only [remaining, Field.div_eq_mul_inv]
  grind

theorem falloff_bounds {curve : Curve} {start stop d w : R}
    (hw : proximityWeight start stop d w curve) : inside 0 1 w := by
  unfold proximityWeight at hw
  split at hw
  · unfold inside
    grind
  have hr := (ramp (start := start) (stop := stop) (by grind) (le_refl d)).1
  have zero : curveValue (0 : R) 0 curve := by cases curve <;> simp only [curveValue] <;> grind
  have one : curveValue (1 : R) 1 curve := by cases curve <;> simp only [curveValue] <;> grind
  exact ⟨curve_mono ⟨le_refl _, zero_le_one⟩ hr hr.1 zero hw,
    curve_mono hr ⟨zero_le_one, le_refl _⟩ hr.2 hw one⟩

theorem falloff_antitone {curve : Curve} {start stop d e a b : R}
    (h : d ≤ e) (ha : proximityWeight start stop d a curve)
    (hb : proximityWeight start stop e b curve) : b ≤ a := by
  by_cases step : stop ≤ start
  · simp only [proximityWeight, ite_eq_left step] at ha hb
    grind
  simp only [proximityWeight, ite_eq_right step] at ha hb
  obtain ⟨he, hd, order⟩ := ramp (start := start) (stop := stop) (by grind) h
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

-- One face vote before sharing corners or reapplying contact constraints.
-- Any material direction is a linear combination of two edge differences.
-- The choice of common center cannot affect the resulting gradient.
theorem face_relaxation (a b c center : Point R) (u v keep : R) :
    let vote := fun (p : Point R) (i : Fin 3) => p i + (center i - p i) * (1 - keep)
    let along := fun (x y z : Point R) (i : Fin 3) => u * (y i - x i) + v * (z i - x i)
    along (vote a) (vote b) (vote c) = fun i => keep * along a b c i := by
  intro vote along
  funext i
  dsimp only [along, vote]
  grind

-- Equal Gram matrices of two mapped edge pairs give equal lengths in
-- *every* material direction. Translation cancels in the edge differences.
-- This includes reflections, hence the separate orientation check.
theorem material_isometry (a b c d : Point R) (u v : R)
    (first : dot a a = dot c c) (second : dot b b = dot d d)
    (mixed : dot a b = dot c d) :
    let lenSq := fun (x y : Point R) =>
      let z := fun i => u * x i + v * y i
      dot z z
    lenSq a b = lenSq c d := by
  intro lenSq
  have expand (x y : Point R) :
      lenSq x y = u*u * dot x x + 2*u*v * dot x y + v*v * dot y y := by
    simp only [lenSq, dot]
    grind
  rw [expand, expand, first, second, mixed]

def squaredDistance (p q : Point R) := dot (fun i => p i - q i) (fun i => p i - q i)
end Algebra

theorem nearest_order (p a b : Point R) {da db : R} (ha : 0 ≤ da) (hb : 0 ≤ db)
    (sa : da * da = squaredDistance p a) (sb : db * db = squaredDistance p b) :
    squaredDistance p a < squaredDistance p b ↔ da < db := by
  rw [← sa, ← sb, square_lt ha hb]

/- tools/torso_prefit.py: in orthonormal principal coordinates the squared
   length of the displacement difference is a weighted sum of squared
   components. Assume the measured singular value bounds, not SVD accuracy. -/
theorem direction_bound {a b limit : R} (ha : 0 ≤ a) (hb : 0 ≤ b)
    (aCap : a ≤ limit) (bCap : b ≤ limit) (x y : R) :
    (a*x)*(a*x) + (b*y)*(b*y) ≤ (limit*limit)*(x*x + y*y) := by
  have square (v : R) : 0 ≤ v*v := by
    by_cases h : 0 ≤ v
    · exact mul_nonneg h h
    · have neg : 0 ≤ -v := by grind
      have := mul_nonneg neg neg
      grind
  have aa : a*a ≤ limit*limit := by
    have := mul_le_mul_of_nonneg_right aCap ha
    have := mul_le_mul_of_nonneg_left aCap (show 0 ≤ limit by grind)
    grind
  have bb : b*b ≤ limit*limit := by
    have := mul_le_mul_of_nonneg_right bCap hb
    have := mul_le_mul_of_nonneg_left bCap (show 0 ≤ limit by grind)
    grind
  have := mul_le_mul_of_nonneg_right aa (square x)
  have := mul_le_mul_of_nonneg_right bb (square y)
  grind

-- A bound on both principal stretches protects the full face against
-- compression as well as extension, not just its three mesh edges.
theorem material_band {lo hi a b : R} (nonnegative : 0 ≤ lo)
    (first : inside lo hi a) (second : inside lo hi b) (x y : R) :
    inside (lo*lo*(x*x + y*y)) (hi*hi*(x*x + y*y))
      ((a*x)*(a*x) + (b*y)*(b*y)) := by
  have lower {s : R} (h : lo ≤ s) (t : R) : lo*lo*(t*t) ≤ (s*t)*(s*t) := by
    have square : 0 ≤ t*t := by
      by_cases ht : 0 ≤ t
      · exact mul_nonneg ht ht
      · have neg : 0 ≤ -t := by grind
        have := mul_nonneg neg neg
        grind
    have bound : lo*lo ≤ s*s := by
      have := mul_le_mul_of_nonneg_left h nonnegative
      have := mul_le_mul_of_nonneg_right h (show 0 ≤ s by grind)
      grind
    have := mul_le_mul_of_nonneg_right bound square
    grind
  have left := lower first.1 x
  have right := lower second.1 y
  have ha : 0 ≤ a := by have := first.1; grind
  have hb : 0 ≤ b := by have := second.1; grind
  exact ⟨by grind, direction_bound ha hb first.2 second.2 x y⟩

-- Before wrapping, the shared center and shift cancel in every segment.
-- Either horizontal axis can stay fixed while the other grows.
theorem expansion_band {s width depth : R}
    (w : inside 1 s width) (d : inside 1 s depth) (x y z : R) :
    inside (x*x + y*y + z*z) (s*s*(x*x + y*y + z*z))
      ((width*x)*(width*x) + (depth*y)*(depth*y) + z*z) := by
  have grow := le_trans w.1 w.2
  have xy := material_band (show (0 : R) ≤ 1 by grind) w d x y
  have vertical := material_band (show (0 : R) ≤ 1 by grind)
    (show inside 1 s 1 from ⟨le_refl _, grow⟩) ⟨le_refl _, grow⟩ z 0
  unfold inside at *
  grind

/- For any segment within a reference face use the two triangle inequalities
   for its vector before and after adding the displacement difference. -/
theorem prefit_length {before after delta limit : R}
    (length : 0 ≤ before) (size : 0 ≤ delta) (cap : 0 ≤ limit)
    (bound : delta*delta ≤ limit*limit*(before*before))
    (forward : after ≤ before + delta) (reverse : before ≤ after + delta) :
    inside ((1 - limit)*before) ((1 + limit)*before) after := by
  have positive := mul_nonneg cap length
  have small : delta ≤ limit*before := by
    by_cases h : limit*before < delta
    · have := (square_lt positive size).mpr h
      grind
    · grind
  unfold inside
  grind

/- For a face over budget, solve the linear upper bound for the largest
   allowed fraction. This need not be the largest physically feasible move. -/
theorem budget_fraction {old proposed cap : R} (start : old ≤ cap) (over : cap < proposed) :
    let t := (cap - old) / (proposed - old)
    inside 0 1 t ∧ ∀ s : R, mix old proposed s ≤ cap ↔ s ≤ t := by
  have positive : 0 < proposed - old := by grind
  intro t
  have exactStep : t * (proposed - old) = cap - old := by
    dsimp [t]
    rw [Field.div_eq_mul_inv, Semiring.mul_assoc, Field.inv_mul_cancel (Preorder.ne_of_gt positive), Semiring.mul_one]
  have compare (s : R) : mix old proposed s ≤ cap ↔ s ≤ t := by
    have scaled : s * (proposed - old) ≤ t * (proposed - old) ↔ s ≤ t :=
      Field.IsOrdered.mul_le_mul_iff_of_pos_right positive
    rw [← scaled, exactStep]
    unfold mix
    grind
  refine ⟨⟨(compare 0).mp (by unfold mix; grind), ?_⟩, compare⟩
  apply (Field.IsOrdered.mul_le_mul_iff_of_pos_right positive).mp
  grind

/- One fraction shared by all corners of a face. For any unit material
   direction assume the triangle inequality for its mixed displacement.
   No assumption about which faces or vertices were relaxed first. -/
theorem stage_bound {old proposed cap t x y moved : R}
    (fraction : inside 0 1 t) (allowed : mix old proposed t ≤ cap)
    (initial : x ≤ old) (candidate : y ≤ proposed)
    (triangle : moved ≤ mix x y t) : moved ≤ cap := by
  have complement : 0 ≤ 1 - t := by have := fraction.2; grind
  have := mul_le_mul_of_nonneg_right initial complement
  have := mul_le_mul_of_nonneg_right candidate fraction.1
  unfold mix at allowed triangle
  grind

-- A face vote keeps the common translation and scales only the difference
-- between two material points. This identity holds in each world coordinate.
omit [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] in
theorem relative_lift (a b center t : R) :
    (center + t*(a-center)) - (center + t*(b-center)) = t*(a-b) := by
  grind

-- For any unit reference direction, old is the current length. The two
-- triangle inequalities allow arbitrary lift directions, including inward.
-- Shared-vertex averaging changes the vote, so remeasure the assembled mesh.
theorem lift_headroom {old radius cap t gradient delta moved : R}
    (current : inside (1-radius) (1+radius) old)
    (room : t*gradient ≤ cap-radius) (increment : delta ≤ t*gradient)
    (forward : moved ≤ old + delta) (reverse : old ≤ moved + delta) :
    inside (1-cap) (1+cap) moved := by
  unfold inside at current ⊢
  grind

end Fitting
