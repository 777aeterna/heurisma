"""RC3 Phase 1: theorem pairing by qualified name, Unicode names, and environment-derived Challenge audit."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import formal_math as fm  # noqa: E402
from checks import formal as checks_formal  # noqa: E402


class TestQualifiedPairing(unittest.TestCase):
    def test_same_short_name_in_two_namespaces_is_paired_separately(self) -> None:
        ch = (
            "namespace Challenge\nnamespace A\ntheorem main_thm : (1:Nat) = 2 := by sorry\nend A\n"
            "namespace B\ntheorem main_thm : (1:Nat) = 1 := by sorry\nend B\nend Challenge\n"
        )
        sol = "namespace Solution\nnamespace B\ntheorem main_thm : (1:Nat) = 1 := rfl\nend B\nend Solution\n"
        ok, missing, _warns, pairs = fm.resolve_theorem_pairs(ch, sol)
        self.assertFalse(ok)
        self.assertEqual(pairs, [("Challenge.B.main_thm", "Solution.B.main_thm")])
        self.assertTrue(any("Challenge.A.main_thm" in m for m in missing), missing)

    def test_duplicate_qualified_name_is_an_explicit_error(self) -> None:
        ch = "namespace Challenge\ntheorem t : True := by sorry\ntheorem t : True := by sorry\nend Challenge\n"
        sol = "namespace Solution\ntheorem t : True := trivial\nend Solution\n"
        ok, missing, _warns, _pairs = fm.resolve_theorem_pairs(ch, sol)
        self.assertFalse(ok)
        self.assertTrue(any("duplicate qualified name Challenge.t" in m for m in missing), missing)

    def test_proof_suffix_variant_is_kept(self) -> None:
        ch = "namespace Challenge\ntheorem t : True := by sorry\nend Challenge\n"
        sol = "namespace Solution\ntheorem t_proof : True := trivial\nend Solution\n"
        ok, _missing, _warns, pairs = fm.resolve_theorem_pairs(ch, sol)
        self.assertTrue(ok)
        self.assertEqual(pairs, [("Challenge.t", "Solution.t_proof")])

    def test_non_ascii_name_is_not_truncated(self) -> None:
        src = "namespace Challenge\ntheorem okαfalse : (1:Nat) = 2 := by sorry\nend Challenge\n"
        self.assertEqual(fm._qualified_theorem_names(src), {"okαfalse": "Challenge.okαfalse"})

    def test_guillemet_name_is_visible(self) -> None:
        src = "namespace Challenge\ntheorem «all pairs bound» : (1:Nat) = 2 := by sorry\nend Challenge\n"
        self.assertEqual(
            fm._qualified_theorem_names(src), {"«all pairs bound»": "Challenge.«all pairs bound»"}
        )
        hazards = fm.scan_lean_hazards(src, "import Challenge\n")
        self.assertIn("«all pairs bound»", hazards["challenge_theorems"])


class TestReplayScript(unittest.TestCase):
    def test_name_literal_handles_guillemets(self) -> None:
        self.assertEqual(
            fm._replay_name_lit("Challenge.«all pairs».x"), 'nameOf ["Challenge", "all pairs", "x"]'
        )

    def test_name_literal_rejects_quotes_and_backslashes(self) -> None:
        for bad in ('Challenge.a"b', "Challenge.a\\b", "Challenge..x", "Challenge.«open"):
            with self.assertRaises(fm.FormalError):
                fm._replay_name_lit(bad)

    def test_script_audits_every_challenge_constant(self) -> None:
        script = fm._build_replay_script([("Challenge.«a b»", "Solution.«a b»")])
        for needle in ("HEURISMA_CH_DECL", "HEURISMA_CH_SORRY", "HEURISMA_CH_UNPROVED", "HEURISMA_PAIR",
                       "Lean.Meta.isProp", "privateToUserName?", 'nameOf ["Challenge", "a b"]'):
            self.assertIn(needle, script)

    def test_parse_replay_markers(self) -> None:
        out = (
            "HEURISMA_CH_DECL\tChallenge.ok\ttheorem\n"
            "HEURISMA_CH_DECL\tChallenge.«a b»\tdef\n"
            "HEURISMA_CH_SORRY\tChallenge.ok\n"
            "HEURISMA_PAIR\tChallenge.ok\tSolution.ok\n"
            "HEURISMA_CH_UNPROVED\tChallenge.«a b»\n"
        )
        markers = fm._parse_replay_markers(out)
        self.assertEqual(markers["decls"], [("Challenge.ok", "theorem"), ("Challenge.«a b»", "def")])
        self.assertEqual(markers["sorry_decls"], ["Challenge.ok"])
        self.assertEqual(markers["pairs"], [("Challenge.ok", "Solution.ok")])
        self.assertEqual(markers["unproved"], ["Challenge.«a b»"])

    def test_axiom_line_accepts_names_with_spaces(self) -> None:
        m = fm._THM_AXIOMS_LINE_RE.match("HEURISMA_THM_AXIOMS\tSolution.«a b»\tpropext")
        self.assertIsNotNone(m)
        self.assertEqual((m.group(1), m.group(2)), ("Solution.«a b»", "propext"))


class TestVerifyJsonPairing(unittest.TestCase):
    def setUp(self) -> None:
        self.data = {
            "status": "kernel-verified",
            "challenge_sorry_decls": 2,
            "unproved_challenge_decls": [],
            "theorems": [
                {"name": "a", "challenge_name": "Challenge.a", "qualified_name": "Solution.a", "paired": True},
                {"name": "b", "challenge_name": "Challenge.N.b", "qualified_name": "Solution.N.b", "paired": True},
            ],
        }

    def test_legacy_record_without_theorems_is_accepted(self) -> None:
        self.assertEqual(checks_formal.verify_pairing_errors({"status": "kernel-verified"}, "p"), [])

    def test_untouched_example_has_no_pairing_error(self) -> None:
        self.assertEqual(checks_formal.verify_pairing_errors(self.data, "lame-theorem"), [])

    def test_duplicate_qualified_name_fails(self) -> None:
        self.data["theorems"].append(dict(self.data["theorems"][0]))
        errs = checks_formal.verify_pairing_errors(self.data, "lame-theorem")
        self.assertTrue(any("duplicate qualified_name" in e for e in errs), errs)

    def test_more_sorry_declarations_than_pairs_fails(self) -> None:
        self.data["challenge_sorry_decls"] = len(self.data["theorems"]) + 1
        errs = checks_formal.verify_pairing_errors(self.data, "lame-theorem")
        self.assertTrue(any("unproved Challenge declaration" in e for e in errs), errs)

    def test_unproved_list_fails(self) -> None:
        self.data["unproved_challenge_decls"] = ["Challenge.hidden"]
        errs = checks_formal.verify_pairing_errors(self.data, "lame-theorem")
        self.assertTrue(any("Challenge.hidden" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
