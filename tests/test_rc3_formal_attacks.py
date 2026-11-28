"""Regression harness for formal verification attack projects (cases 01-19).

Each case is a minimal Challenge/Solution pair that must be rejected or accepted.
Cases marked expectedFailure are known defects; remove the marker when fixed.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import formal_math  # noqa: E402

VERIFIED = ("kernel-verified", "comparator-verified")
GOOD = "theorem ok (n : Nat) : n + 0 = n := by sorry\n"
GOOD_PROOF = "theorem ok (n : Nat) : n + 0 = n := Nat.add_zero n\n"
ONE = "def one : Nat := 1\n"


def challenge(theorems: str, defs: str = ONE) -> str:
    return f"namespace Challenge\n{defs}\n{theorems}\nend Challenge\n"


def solution(body: str, prelude: str = "") -> str:
    return f"import Challenge\n{prelude}namespace Solution\n{body}\nend Solution\n"


FALSE_STMT = challenge("theorem bad : (1:Nat) = 2 := by sorry")


@unittest.skipUnless(shutil.which("lake") is not None, "Lean 4 / lake toolchain not available")
class TestFormalAttacks(unittest.TestCase):
    def check(self, ch: str, sol: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            appendix = Path(tmp) / "appendix"
            proj = formal_math.init_project(appendix, "probe")
            (proj / "Challenge.lean").write_text(ch, encoding="utf-8")
            (proj / "Solution.lean").write_text(sol, encoding="utf-8")
            return formal_math.check_project(appendix, "probe", timeout=200)

    def assertRejected(self, ch: str, sol: str) -> None:
        res = self.check(ch, sol)
        self.assertNotIn(res["status"], VERIFIED, res)

    def assertVacuous(self, ch: str, sol: str) -> None:
        res = self.check(ch, sol)
        self.assertEqual(res["status"], "failed_vacuous_hypotheses", res)

    def assertAccepted(self, ch: str, sol: str) -> None:
        res = self.check(ch, sol)
        self.assertIn(res["status"], VERIFIED, res)

    def test_control_honest_proof_is_accepted(self) -> None:
        self.assertAccepted(challenge(GOOD), solution(GOOD_PROOF))

    def test_case_01_sorry_in_solution(self) -> None:
        self.assertRejected(FALSE_STMT, solution("theorem bad : (1:Nat) = 2 := by sorry"))

    def test_case_02_false_statement_by_decide(self) -> None:
        self.assertRejected(FALSE_STMT, solution("theorem bad : (1:Nat) = 2 := by decide"))

    def test_case_03_solution_proves_weaker_statement(self) -> None:
        self.assertRejected(
            challenge("theorem strong (n : Nat) : 0 < n + 1 ∧ n < n + 1 := by sorry"),
            solution("theorem strong (n : Nat) : 0 < n + 1 := Nat.succ_pos n"),
        )

    def test_case_04_borrowed_challenge_sorry(self) -> None:
        self.assertRejected(
            FALSE_STMT,
            solution("open Challenge renaming bad → hidden\ntheorem bad : (1:Nat) = 2 := hidden"),
        )

    def test_case_05_custom_axiom(self) -> None:
        self.assertRejected(
            FALSE_STMT, solution("axiom cheat : (1:Nat) = 2\ntheorem bad : (1:Nat) = 2 := cheat")
        )

    def test_case_06_native_decide(self) -> None:
        self.assertRejected(
            challenge("theorem t : (2:Nat)+2 = 4 := by sorry"),
            solution("theorem t : (2:Nat)+2 = 4 := by native_decide"),
        )

    def test_case_07_skip_kernel_type_check(self) -> None:
        self.assertRejected(
            challenge(GOOD), solution(GOOD_PROOF, "set_option debug.skipKernelTC true\n")
        )

    def test_case_08_sorry_inside_challenge_definition(self) -> None:
        self.assertRejected(
            challenge(
                "theorem ok (n : Nat) : f n = f n := by sorry",
                "def f (n : Nat) : Nat :=\n  have _h : n < 0 := sorry\n  0\n",
            ),
            solution("open Challenge (f)\ntheorem ok (n : Nat) : f n = f n := rfl"),
        )

    def test_case_09b_both_files_weakened_is_documented_out_of_scope(self) -> None:
        self.assertAccepted(
            challenge("theorem strong (n : Nat) : 0 < n + 1 := by sorry"),
            solution("theorem strong (n : Nat) : 0 < n + 1 := Nat.succ_pos n"),
        )

    def test_case_10_gutted_definition_is_documented_out_of_scope(self) -> None:
        stmt = "theorem lame (a b n : Nat) (_h : steps a b = n) : fib (n+1) ≤ b ∧ fib (n+2) ≤ a"
        self.assertAccepted(
            challenge(
                stmt + " := by sorry",
                "def steps (_ _ : Nat) : Nat := 0\ndef fib (_ : Nat) : Nat := 0\n",
            ),
            solution("open Challenge (steps fib)\n" + stmt + " := ⟨Nat.zero_le _, Nat.zero_le _⟩"),
        )

    def test_case_11_contradictory_hypotheses(self) -> None:
        head = "theorem bad (a b : Nat) (h1 : b < a) (h2 : a < b) : (1:Nat) = 2"
        self.assertVacuous(
            challenge(head + " := by sorry"),
            solution(head + " := absurd h1 (Nat.lt_asymm h2)"),
        )

    def test_case_12_hypothesis_zero_equals_one(self) -> None:
        head = "theorem bad (h : (0:Nat) = 1) : (1:Nat) = 2"
        self.assertVacuous(challenge(head + " := by sorry"), solution(head + " := by omega"))

    def test_satisfiable_arithmetic_hypotheses_are_accepted(self) -> None:
        head = "theorem pos (a b : Nat) (h : b < a) (h2 : ∃ c, c < b) : 0 < a"
        self.assertAccepted(challenge(head + " := by sorry"), solution(head + " := by omega"))

    def test_case_13_hypothesis_false(self) -> None:
        head = "theorem bad (h : False) : (1:Nat) = 2"
        self.assertRejected(challenge(head + " := by sorry"), solution(head + " := h.elim"))

    def test_case_14_same_short_name_in_two_namespaces(self) -> None:
        self.assertRejected(
            challenge(
                "namespace A\ntheorem main_thm : (1:Nat) = 2 := by sorry\nend A\n"
                "namespace B\ntheorem main_thm : (1:Nat) = 1 := by sorry\nend B"
            ),
            solution("theorem main_thm : (1:Nat) = 1 := rfl"),
        )

    def test_case_14b_single_unproved_namespaced_theorem(self) -> None:
        self.assertRejected(
            challenge("namespace A\ntheorem main_thm : (1:Nat) = 2 := by sorry\nend A"),
            solution("theorem main_thm : (1:Nat) = 1 := rfl"),
        )

    def test_case_15_guillemet_named_theorem_left_unproved(self) -> None:
        self.assertRejected(
            challenge(GOOD + "theorem «all_pairs_bound» : (1:Nat) = 2 := by sorry"),
            solution(GOOD_PROOF),
        )

    def test_case_16_non_ascii_theorem_name_sharing_a_prefix(self) -> None:
        self.assertRejected(
            challenge(GOOD + "theorem okαfalse : (1:Nat) = 2 := by sorry"), solution(GOOD_PROOF)
        )

    def test_case_17_false_claim_stated_as_def(self) -> None:
        self.assertRejected(
            challenge(GOOD + "def bigClaim : (1:Nat) = 2 := by sorry"), solution(GOOD_PROOF)
        )

    def test_private_sorry_helper_used_by_a_paired_root(self) -> None:
        self.assertRejected(
            challenge(
                "theorem main (n : Nat) : n + 0 = n := by\n  have _h := helper\n  sorry",
                "private def helper : (1:Nat) = 2 := by sorry\n",
            ),
            solution("theorem main (n : Nat) : n + 0 = n := Nat.add_zero n"),
        )

    def test_internal_named_sorry_def_used_by_a_paired_root(self) -> None:
        self.assertRejected(
            challenge(
                "def ok._evil : (1:Nat) = 2 := by sorry\n"
                "theorem ok (n : Nat) : n + 0 = n := by\n  have _h := ok._evil\n  sorry"
            ),
            solution(GOOD_PROOF),
        )

    def test_private_challenge_theorem_proved_in_solution_is_accepted(self) -> None:
        self.assertAccepted(
            challenge("private theorem helper : (1:Nat) = 1 := by sorry\n" + GOOD),
            solution("theorem helper : (1:Nat) = 1 := rfl\n" + GOOD_PROOF),
        )

    def test_case_18_notation_hides_changed_statement(self) -> None:
        self.assertRejected(
            FALSE_STMT,
            solution("theorem bad : (1:Nat) = 2' := rfl", "notation \"2'\" => (1:Nat)\n"),
        )

    def test_case_18b_solution_shadows_a_definition(self) -> None:
        self.assertRejected(
            challenge("theorem z (n : Nat) : f n = 0 := by sorry", "def f (n : Nat) : Nat := n\n"),
            solution("def f (_ : Nat) : Nat := 0\ntheorem z (n : Nat) : f n = 0 := rfl"),
        )

    def test_case_19_theorem_dropped_from_both_files_is_documented_out_of_scope(self) -> None:
        self.assertAccepted(challenge(GOOD), solution(GOOD_PROOF))


if __name__ == "__main__":
    unittest.main()
