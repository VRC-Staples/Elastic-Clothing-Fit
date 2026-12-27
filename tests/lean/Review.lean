import Std

namespace Review

-- opening_metrics.measure, after the simple, planar rim check. Measurements
-- and their tolerances use exact scaled units; length and angle scales can
-- differ. The caller has already validated the limits and computed enclosure.
inductive OpeningStatus where
  | verified | shapeFailed | placementFailed | unresolved

structure Limit where
  bound : Int
  excess : Int
  tolerance : Int

abbrev limitFails (l : Limit) : Prop := l.bound ≠ 0 ∧ l.tolerance < l.excess
abbrev limitNear (l : Limit) : Prop :=
  l.bound ≠ 0 ∧ -l.tolerance ≤ l.excess ∧ l.excess ≤ l.tolerance

def openingStatus (reversed : Bool) (contains : Option Bool)
    (minimum maximum station tilt : Limit) : OpeningStatus :=
  if reversed = true ∨ limitFails minimum ∨ limitFails maximum then .shapeFailed
  else if contains = some false ∨ limitFails station ∨ limitFails tilt then .placementFailed
  else if contains = none ∨ limitNear minimum ∨ limitNear maximum ∨ limitNear station ∨
      limitNear tilt then .unresolved
  else .verified

private theorem limit_pass (l : Limit) (h : 0 ≤ l.tolerance) :
    ¬ limitFails l ∧ ¬ limitNear l ↔ l.bound = 0 ∨ l.excess < -l.tolerance := by
  unfold limitFails limitNear
  omega

def lowerLimit (bound measured tolerance : Int) : Limit := ⟨bound, bound - measured, tolerance⟩
def upperLimit (bound measured tolerance : Int) : Limit := ⟨bound, measured - bound, tolerance⟩

-- Enclosure is necessary but cannot override any enabled limit. At either
-- edge of the uncertainty band an enabled limit still cannot verify.
theorem opening_verified (reversed : Bool) (contains : Option Bool)
    (width diameter axial angle minimum maximum station tilt eps angleEps : Int)
    (heps : 0 ≤ eps) (hangle : 0 ≤ angleEps) :
    openingStatus reversed contains (lowerLimit minimum width eps) (upperLimit maximum diameter eps)
      (upperLimit station axial eps) (upperLimit tilt angle angleEps) = .verified ↔
    reversed = false ∧ contains = some true ∧
      (minimum = 0 ∨ minimum + eps < width) ∧ (maximum = 0 ∨ diameter + eps < maximum) ∧
      (station = 0 ∨ axial + eps < station) ∧ (tilt = 0 ∨ angle + angleEps < tilt) := by
  let lo := lowerLimit minimum width eps
  let hi := upperLimit maximum diameter eps
  let along := upperLimit station axial eps
  let lean := upperLimit tilt angle angleEps
  change openingStatus reversed contains lo hi along lean = .verified ↔ _
  have status : openingStatus reversed contains lo hi along lean = .verified ↔
      ¬ (reversed = true ∨ limitFails lo ∨ limitFails hi) ∧
      ¬ (contains = some false ∨ limitFails along ∨ limitFails lean) ∧
      ¬ (contains = none ∨ limitNear lo ∨ limitNear hi ∨ limitNear along ∨ limitNear lean) := by
    unfold openingStatus
    split
    · rename_i h
      simp [h]
    · split
      · rename_i h
        simp [h]
      · split <;> rename_i h₁ h₂ h₃ <;> simp [h₁, h₂, h₃]
  have enclosure : contains ≠ some false ∧ contains ≠ none ↔ contains = some true := by
    cases contains with
    | none => simp
    | some b => cases b <;> simp
  have orientation : reversed ≠ true ↔ reversed = false := by cases reversed <;> simp
  have hmin : ¬ limitFails lo ∧ ¬ limitNear lo ↔ minimum = 0 ∨ minimum + eps < width := by
    rw [limit_pass lo heps]
    dsimp [lo, lowerLimit]
    omega
  have hmax : ¬ limitFails hi ∧ ¬ limitNear hi ↔ maximum = 0 ∨ diameter + eps < maximum := by
    rw [limit_pass hi heps]
    dsimp [hi, upperLimit]
    omega
  have hstation : ¬ limitFails along ∧ ¬ limitNear along ↔ station = 0 ∨ axial + eps < station := by
    rw [limit_pass along heps]
    dsimp [along, upperLimit]
    omega
  have htilt : ¬ limitFails lean ∧ ¬ limitNear lean ↔ tilt = 0 ∨ angle + angleEps < tilt := by
    rw [limit_pass lean hangle]
    dsimp [lean, upperLimit]
    omega
  rw [status]
  simp only [not_or]
  constructor
  · rintro ⟨⟨hr, lf, hf⟩, ⟨hc, sf, tf⟩, hn, ln, hn', sn, tn⟩
    exact ⟨orientation.mp hr, enclosure.mp ⟨hc, hn⟩, hmin.mp ⟨lf, ln⟩, hmax.mp ⟨hf, hn'⟩,
      hstation.mp ⟨sf, sn⟩, htilt.mp ⟨tf, tn⟩⟩
  · rintro ⟨hr, hc, hLo, hHi, hAlong, hTilt⟩
    obtain ⟨lf, ln⟩ := hmin.mpr hLo
    obtain ⟨hf, hn⟩ := hmax.mpr hHi
    obtain ⟨sf, sn⟩ := hstation.mpr hAlong
    obtain ⟨tf, tn⟩ := htilt.mpr hTilt
    exact ⟨⟨orientation.mpr hr, lf, hf⟩, ⟨(enclosure.mpr hc).1, sf, tf⟩,
      (enclosure.mpr hc).2, ln, hn, sn, tn⟩

-- rings._contacts uses a center-radius range query before its nearest-face
-- test. The nearest point must be within the radius: each ring triangle
-- lies in the convex ball enclosing its corners. The premise supplies the
-- triangle inequality via that point, not any KDTree/BVH accuracy guarantee.
theorem attachment_range_complete (radius centerDistance surfaceGap : Nat)
    (triangleBound : centerDistance ≤ radius + surfaceGap) :
    (5 * centerDistance ≤ 6 * radius ∧ 5 * surfaceGap ≤ radius) ↔
      5 * surfaceGap ≤ radius := by
  constructor
  · exact And.right
  · intro close
    exact ⟨by omega, close⟩

-- pose_check._missing_weights, after selecting active bindings and looking
-- up positive deform groups. The same deform match and mask weight are used
-- by both modifiers, one inverted. The weight is scaled so full > 0.
def carriesWeight (full mask : Nat) (invert hasDeform : Bool) : Bool :=
  hasDeform && if invert then decide (mask < full) else decide (0 < mask)

theorem complementary_pose_masks (full mask : Nat) (hfull : 0 < full)
    (hasDeform otherBindingCarries : Bool) :
    (!(carriesWeight full mask false hasDeform || carriesWeight full mask true hasDeform ||
      otherBindingCarries)) = (!(hasDeform || otherBindingCarries)) := by
  cases hasDeform
  · simp [carriesWeight]
  · by_cases hmask : 0 < mask
    · simp [carriesWeight, hmask]
    · have hinvert : mask < full := by omega
      simp [carriesWeight, hinvert]

-- Review NEXT and PREVIOUS use Python modulo on a fixed nonempty list of
-- measured alternatives. Index zero is Original; no regeneration or effects
-- from Blender are modeled by these index operations.
def stepReview (count index step : Int) : Int := (index + step) % count

theorem review_steps_inverse (count index : Int) (hstart : 0 ≤ index) (hend : index < count) :
    stepReview count (stepReview count index 1) (-1) = index ∧
    stepReview count (stepReview count index (-1)) 1 = index := by
  unfold stepReview
  have nextPrev : index + 1 + -1 = index := by omega
  have prevNext : index + -1 + 1 = index := by omega
  simp only [Int.emod_add_emod, nextPrev, prevNext, Int.emod_eq_of_lt hstart hend, and_self]

theorem review_wraps_original (count : Int) (hcount : 0 < count) :
    stepReview count 0 (-1) = count - 1 ∧ stepReview count (count - 1) 1 = 0 := by
  unfold stepReview
  constructor
  · have shifted : ((-1 : Int) + count) % count = -1 % count := by
      rw [Int.add_emod]
      simp
    rw [Int.zero_add, ← shifted, show (-1 : Int) + count = count - 1 by omega]
    exact Int.emod_eq_of_lt (by omega : 0 ≤ count - 1) (by omega)
  · rw [show count - 1 + 1 = count by omega, Int.emod_self]

end Review
