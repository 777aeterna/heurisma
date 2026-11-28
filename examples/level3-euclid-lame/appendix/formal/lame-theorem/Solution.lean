import Challenge

namespace Solution

open Challenge

private theorem euclidSteps_zero (a : Nat) : euclidSteps a 0 = 0 := by
  unfold euclidSteps
  simp

private theorem euclidSteps_pos {a b : Nat} (hb : b > 0) :
    euclidSteps a b = 1 + euclidSteps b (a % b) := by
  conv => lhs; unfold euclidSteps
  have hne : b ≠ 0 := Nat.ne_of_gt hb
  simp [hne]

private theorem fib_pos (k : Nat) (hk : k ≥ 1) : fib k ≥ 1 := by
  match k with
  | 0 => omega
  | 1 => decide
  | m + 2 =>
    have h1 : fib (m + 1) ≥ 1 := fib_pos (m + 1) (by omega)
    show fib (m + 1) + fib m ≥ 1
    omega

private theorem fib_lt_succ (k : Nat) (hk : k ≥ 2) : fib k < fib (k + 1) := by
  match k with
  | 0 => omega
  | 1 => omega
  | m + 2 =>
    have hpos : fib (m + 1) ≥ 1 := fib_pos (m + 1) (by omega)
    show fib (m + 2) < fib (m + 2) + fib (m + 1)
    omega

theorem fib_euclid_steps (n : Nat) (hn : n ≥ 1) :
    euclidSteps (fib (n + 2)) (fib (n + 1)) = n := by
  match n with
  | 0 => omega
  | 1 =>
    have h1 : fib 3 = 2 := rfl
    have h2 : fib 2 = 1 := rfl
    rw [h1, h2, euclidSteps_pos (by omega)]
    have hmod : 2 % 1 = 0 := by decide
    rw [hmod, euclidSteps_zero]
  | m + 2 =>
    have hpos : fib (m + 3) > 0 := fib_pos (m + 3) (by omega)
    have hdef : fib (m + 4) = fib (m + 3) + fib (m + 2) := rfl
    rw [hdef, euclidSteps_pos hpos, Nat.add_mod_left]
    have hlt : fib (m + 2) < fib (m + 3) := fib_lt_succ (m + 2) (by omega)
    rw [Nat.mod_eq_of_lt hlt]
    have ih : euclidSteps (fib (m + 3)) (fib (m + 2)) = m + 1 :=
      fib_euclid_steps (m + 1) (by omega)
    rw [ih]
    omega

theorem lame_lower_bound (a b n : Nat) (hb : b > 0) (hab : a > b)
    (hsteps : euclidSteps a b = n) :
    b ≥ fib (n + 1) ∧ a ≥ fib (n + 2) := by
  induction n generalizing a b with
  | zero =>
    rw [euclidSteps_pos hb] at hsteps
    omega
  | succ k ih =>
    cases k with
    | zero =>
      have hf2 : fib 2 = 1 := rfl
      have hf3 : fib 3 = 2 := rfl
      rw [hf2, hf3]
      omega
    | succ m =>
      rw [euclidSteps_pos hb] at hsteps
      have hsub : euclidSteps b (a % b) = m + 1 := by omega
      have hrem_pos : a % b > 0 := by
        cases h0 : a % b with
        | zero =>
          rw [h0, euclidSteps_zero] at hsub
          omega
        | succ _ => omega
      have hrem_lt : a % b < b := Nat.mod_lt a hb
      have hrec : a % b ≥ fib (m + 2) ∧ b ≥ fib (m + 3) :=
        ih b (a % b) hrem_pos hrem_lt hsub
      have hdiv_pos : a / b ≥ 1 := by
        cases hq : a / b with
        | zero =>
          have hdm := Nat.div_add_mod a b
          rw [hq] at hdm
          omega
        | succ _ => omega
      have hmul : b * (a / b) ≥ b := by
        calc
          b * (a / b) ≥ b * 1 := Nat.mul_le_mul_left b hdiv_pos
          _ = b := Nat.mul_one b
      have hdm : b * (a / b) + a % b = a := Nat.div_add_mod a b
      have hf : fib (m + 4) = fib (m + 3) + fib (m + 2) := rfl
      change b ≥ fib (m + 3) ∧ a ≥ fib (m + 4)
      rw [hf]
      omega

end Solution
