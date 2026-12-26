import Std

/- Integer budgets for avatar_reduce._plan. Capacities omit protected meshes
   and reserve four triangles for each reducible mesh. No claims about
   floating-point collapse costs, Blender topology or expression quality. -/
namespace Decimation

def shares : List Nat → Nat → List Nat
  | [], _ => []
  | room :: rooms, extra =>
    let take := extra * room / (room + rooms.sum)
    take :: shares rooms (extra - take)

theorem share_bounds (extra room rest : Nat) (h : extra ≤ room + rest) :
    let take := extra * room / (room + rest)
    take ≤ room ∧ take ≤ extra ∧ extra - take ≤ rest := by
  dsimp
  by_cases zero : room + rest = 0
  · simp [zero]; omega
  have pos : 0 < room + rest := by omega
  have upper : extra * room ≤ room * (room + rest) := by
    rw [Nat.mul_comm extra]; exact Nat.mul_le_mul_left room h
  have bound : extra * room / (room + rest) ≤ room * (room + rest) / (room + rest) :=
    Nat.div_le_div_right upper
  rw [Nat.mul_div_cancel _ pos] at bound
  have bound' : extra * room / (room + rest) ≤ extra * (room + rest) / (room + rest) :=
    Nat.div_le_div_right (Nat.mul_le_mul_left extra (Nat.le_add_right room rest))
  rw [Nat.mul_div_cancel _ pos] at bound'
  refine ⟨bound, bound', ?_⟩
  by_cases small : extra ≤ rest
  · exact Nat.le_trans (Nat.sub_le _ _) small
  suffices extra - rest ≤ extra * room / (room + rest) by omega
  apply (Nat.le_div_iff_mul_le pos).mpr
  rw [Nat.sub_mul, Nat.mul_add extra, Nat.mul_comm rest (room + rest)]
  have := Nat.mul_le_mul_right rest h
  omega

theorem exact_budget (rooms : List Nat) (extra : Nat) (h : extra ≤ rooms.sum) :
    (shares rooms extra).sum = extra := by
  induction rooms generalizing extra with
  | nil => simp at h; simp [shares, h]
  | cons room rooms ih =>
    simp only [List.sum_cons] at h
    obtain ⟨_, upper, rest⟩ := share_bounds extra room rooms.sum h
    simp only [shares, List.sum_cons, ih _ rest]
    omega

theorem reserved_budget (rooms : List Nat) (locked floor target : Nat)
    (lo : locked + floor ≤ target) (hi : target ≤ locked + floor + rooms.sum) :
    locked + floor + (shares rooms (target - (locked + floor))).sum = target := by
  rw [exact_budget _ _ (by omega)]
  omega

-- Each pair is (new count, allocation) on the first pass, or (new count,
-- previous count) on a retry. A mesh may overshoot if another compensates.
def carry (excess : Int) (pair : Nat × Nat) : Int :=
  excess + (pair.1 : Int) - pair.2

theorem account (pairs : List (Nat × Nat)) (excess : Int) :
    pairs.foldl carry excess = excess + ((pairs.map Prod.fst).sum : Int) - (pairs.map Prod.snd).sum := by
  induction pairs generalizing excess with
  | nil => simp
  | cons p ps ih =>
    simp only [List.foldl_cons, ih, List.map_cons, List.sum_cons, carry]
    omega

-- Retries replace earlier outputs rather than consuming fresh budget.
theorem accepted_bound (pairs retries : List (Nat × Nat)) (fixed target : Nat)
    (ok : retries.foldl carry (pairs.foldl carry 0) ≤ 0)
    (budget : fixed + (pairs.map Prod.snd).sum ≤ target) :
    fixed + (pairs.map Prod.fst).sum + (retries.map Prod.fst).sum ≤
      target + (retries.map Prod.snd).sum := by
  rw [account, account] at ok
  omega

end Decimation
