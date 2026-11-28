namespace Challenge

/-- Standard Fibonacci sequence: F(0) = 0, F(1) = 1, F(n+2) = F(n+1) + F(n). -/
def fib : Nat → Nat
  | 0 => 0
  | 1 => 1
  | n + 2 => fib (n + 1) + fib n

/-- Exact count of Euclidean modulo operations (a, b) ↦ (b, a % b) until b = 0. -/
def euclidSteps (a b : Nat) : Nat :=
  if h : b = 0 then
    0
  else
    1 + euclidSteps b (a % b)
termination_by b
decreasing_by
  exact Nat.mod_lt a (Nat.pos_of_ne_zero h)

/-- Required theorem 1: consecutive Fibonacci inputs (F(n+2), F(n+1)) take exactly n steps for all n ≥ 1. -/
theorem fib_euclid_steps (n : Nat) (hn : n ≥ 1) :
    euclidSteps (fib (n + 2)) (fib (n + 1)) = n := by
  sorry

/-- Main goal (Lamé's lower bound): for all a > b > 0, if the Euclidean algorithm takes n steps,
    then b ≥ F(n+1) and a ≥ F(n+2). -/
theorem lame_lower_bound (a b n : Nat) (hb : b > 0) (hab : a > b)
    (hsteps : euclidSteps a b = n) :
    b ≥ fib (n + 1) ∧ a ≥ fib (n + 2) := by
  sorry

end Challenge
