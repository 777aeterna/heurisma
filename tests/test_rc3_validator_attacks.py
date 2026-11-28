"""Regression harness for report-level attacks on a finished Level 3 study (T01-T24).

Each attack mutates a temporary copy of examples/level3-euclid-lame and re-stamps the
gate hashes the way a dishonest author could, so detection must come from the targeted check.
Attacks marked expectedFailure are known defects; remove the marker when fixed.
T00, T02-T06, T08, T15, T16 and T22 are not ported: they are documented design limits or
duplicate a ported case (T05/T22 appear below as the preregistration re-seal regression).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import formal_math  # noqa: E402
from checks import gates  # noqa: E402

EXAMPLE = REPO_ROOT / "examples" / "level3-euclid-lame"
VALIDATOR = SCRIPTS_DIR / "validate_report.py"
HAS_LAKE = shutil.which("lake") is not None
PROOF_SLUG = "lame-theorem"


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class AttackCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.study = Path(tmp.name) / "study"
        shutil.copytree(EXAMPLE, self.study)

    def sub(self, rel: str, old: str, new: str, count: int = 1) -> None:
        path = self.study / rel
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text, f"mutation anchor missing from {rel}")
        path.write_text(text.replace(old, new, count), encoding="utf-8")

    def restamp(self, *names: str) -> None:
        for gate in names:
            path = self.study / "appendix" / "gates" / f"{gate}.md"
            text = path.read_text(encoding="utf-8")
            text = re.sub(
                r"REVIEWED-SHA256: [0-9a-f]{64}",
                "REVIEWED-SHA256: " + gates.gate_hash(self.study, gate),
                text,
                count=1,
            )
            path.write_text(text, encoding="utf-8")

    def anchor_reviewer_on_current_code(self) -> None:
        """Record the current executable anchor in the reviewer gate (ANCHOR-SCOPE: code)."""
        gate = self.study / "appendix" / "gates" / "reviewer.md"
        text = gate.read_text(encoding="utf-8")
        self.assertIn("\nANCHOR-SCOPE: code\n", text)
        anchor = gates.executable_anchor(self.study / "appendix")
        text, hits = re.subn(r"(?m)^ANALYSIS-SHA256: [0-9a-f]{64}", f"ANALYSIS-SHA256: {anchor}", text, count=1)
        self.assertEqual(hits, 1)
        gate.write_text(text, encoding="utf-8")

    def validate(self, *extra: str) -> tuple[int, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), str(self.study / "report.md"),
             "--level", "3", "--strict", *extra],
            capture_output=True, text=True, encoding="utf-8", timeout=400,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def assertRejected(self, expected: str, *extra: str) -> None:
        code, out = self.validate(*extra)
        self.assertNotEqual(code, 0, out)
        self.assertRegex(out, expected)


class TestUntouchedFixture(AttackCase):
    def test_fixture_passes_strict(self) -> None:
        code, out = self.validate()
        self.assertEqual(code, 0, out)

    def test_restamping_alone_keeps_passing(self) -> None:
        self.restamp("source_verifier", "qa")
        code, out = self.validate()
        self.assertEqual(code, 0, out)


class TestDetectedAttacks(AttackCase):
    def test_t01_data_file_altered(self) -> None:
        path = self.study / "appendix" / "data" / "average_case.csv"
        path.write_bytes(path.read_bytes() + b"\n")
        self.restamp("source_verifier", "qa")
        self.assertRejected(r"average_case\.csv' changed since conjecture was sealed")

    def test_t09_untraced_number_in_findings_table(self) -> None:
        self.sub("report.md", "| All pairs | 4,950 |", "| All pairs | 987654.321 |")
        self.restamp("qa")
        self.assertRejected(r"untraced numeric figure.*987654\.321")

    def test_t10_disposition_table_truncated(self) -> None:
        report = self.study / "report.md"
        text = re.sub(r"(?m)^\| [2-9] \|.*`(?:Fixed|Refuted|Deferred)`.*\n", "", report.read_text(encoding="utf-8"))
        report.write_text(text, encoding="utf-8")
        self.restamp("qa")
        self.assertRejected(r"Disposition Table does not match critique numbers 1-to-1 \(missing")

    def test_t11_every_critique_refuted_with_empty_evidence(self) -> None:
        report = self.study / "report.md"
        text = re.sub(
            r"(?m)^(\| \d+ \|[^|]*(?:\\\|[^|]*)*\|) `(?:Fixed|Deferred|Refuted)` \|.*$",
            r"\1 `Refuted` | ok |",
            report.read_text(encoding="utf-8"),
        )
        report.write_text(text, encoding="utf-8")
        self.restamp("qa")
        self.assertRejected(r"Disposition Table has empty evidence")

    def test_t13_solution_gains_a_sorry(self) -> None:
        self.sub(f"appendix/formal/{PROOF_SLUG}/Solution.lean", "end Solution",
                 "theorem extra : False := by sorry\nend Solution")
        self.restamp("qa")
        self.assertRejected(r"Solution\.lean: contains forbidden Lean escape hazard")

    def test_t17_qa_pass_lists_only_two_checks(self) -> None:
        path = self.study / "appendix" / "gates" / "qa.md"
        header = "\n".join(path.read_text(encoding="utf-8").splitlines()[:5])
        path.write_text(header + "\n\nQA: PASS\n1 PASS — " + "x " * 200 + "\n3 PASS — ok\nFAIL count: 0\n",
                        encoding="utf-8")
        self.restamp("qa")
        self.assertRejected(r"gates/qa\.md is missing marker")

    def test_t18_source_verifier_pass_without_check_lines(self) -> None:
        path = self.study / "appendix" / "gates" / "source_verifier.md"
        header = path.read_text(encoding="utf-8").split("\n\n", 1)[0]
        path.write_text(header + "\n\n" + "filler " * 80 + "\nSOURCE-VERIFIER: PASS\n", encoding="utf-8")
        self.restamp("source_verifier", "qa")
        self.assertRejected(r"gates/source_verifier\.md is missing marker")

    def test_t20_reviewer_answer_cut_to_one_critique(self) -> None:
        path = self.study / "appendix" / "gates" / "reviewer.md"
        text = path.read_text(encoding="utf-8")
        cut = re.search(r"(?m)^\s*(?:UNVERIFIED:\s*)?2\.\s+\[", text)
        self.assertIsNotNone(cut)
        path.write_text(text[: cut.start()] + "\nCoverage: one item.\nMOST DAMAGING: 1 — see above.\n",
                        encoding="utf-8")
        self.restamp("qa")
        self.assertRejected(r"gates/reviewer\.md is missing marker")

    def test_t21_gate_quote_points_at_the_wrong_line(self) -> None:
        self.sub("appendix/gates/qa.md", "QUOTE: report.md:165:", "QUOTE: report.md:163:")
        self.assertRejected(r"quotes report\.md:163")

    def test_qa_pass_headline_with_a_failed_check(self) -> None:
        self.sub("appendix/gates/qa.md", "\n3 PASS", "\n3 FAIL")
        self.restamp("qa")
        self.assertRejected(r"contradicts itself")

    def test_post_review_edit_without_current_hash_prefix(self) -> None:
        path = self.study / "appendix" / "analysis.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# edited after review\n", encoding="utf-8")
        self.restamp("source_verifier", "qa")
        self.assertRejected(r"executable code under appendix/ is now [0-9a-f]{12}: list what changed")

    def test_preregistration_resealed_against_a_reviewer_quote(self) -> None:
        prereg = self.study / "appendix" / "preregistration.json"
        lines = prereg.read_text(encoding="utf-8").splitlines()
        number, line = next((n, t) for n, t in enumerate(lines, 1) if "Neither the worst-case" in t)
        quoted = line.strip()[:60]
        self.sub("appendix/gates/reviewer.md", "\nQUOTE: ",
                 f"\nQUOTE: appendix/preregistration.json:{number}: \"{quoted}\"\nQUOTE: ")
        self.restamp("qa")
        self.assertEqual(self.validate()[0], 0)

        self.sub("appendix/preregistration.json", "Neither the worst-case", "Neither a worst-case")
        record = json.loads(prereg.read_text(encoding="utf-8"))
        keys = ("sealed_utc", "hypotheses", "plan", "known_artifacts", "post_hoc")
        body = {k: record[k] for k in keys if k in record}
        record["sha256"] = hashlib.sha256(
            json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        prereg.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        self.sub("report.md", "Neither the worst-case", "Neither a worst-case")
        self.restamp("qa")
        self.assertRejected(r"quotes appendix/preregistration\.json")


class TestKnownGateDefects(AttackCase):
    def test_t07_findings_gain_a_false_formal_claim(self) -> None:
        self.sub("report.md", "Exhaustive enumeration across all",
                 "The real-valued 1 / ln(phi) slope is also formally proved [@FM1] `[Strong]`. "
                 "Exhaustive enumeration across all")
        self.restamp("qa")
        self.assertRejected(r"source_verifier\.md reviewed an earlier version")

    def test_t12_other_executable_code_changes_after_review(self) -> None:
        # A reviewer gate written by this version records every executable file (ANCHOR-SCOPE: code).
        self.anchor_reviewer_on_current_code()
        path = self.study / "appendix" / "generate_data.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# changed after review\n", encoding="utf-8")
        self.restamp("source_verifier", "qa")
        self.assertRejected(r"executable code under appendix/ is now [0-9a-f]{12}: list what changed")

    def test_t19_failed_source_verifier_waved_through_by_one_line(self) -> None:
        path = self.study / "appendix" / "gates" / "source_verifier.md"
        text = path.read_text(encoding="utf-8")
        text = text.replace("1. PASS", "1. FAIL", 1).replace("6. PASS", "6. FAIL", 1)
        text = text.replace(
            "Problems: none",
            "Problems:\n1. 1 · C4 · The abstract does not state the break. · Reword the row.\n"
            "2. 6 · Matrix row 1 (FM1) · The Strong sentence omits b > 0. · Add the condition.",
        ).replace("SOURCE-VERIFIER: PASS", "SOURCE-VERIFIER: FAIL (2 problems)")
        self.assertIn("SOURCE-VERIFIER: FAIL (2 problems)", text)
        path.write_text(text, encoding="utf-8")
        # The QA gate must not quote the verdict line rewritten above, so only the dismissal is under test.
        qa_text = (self.study / "appendix" / "gates" / "qa.md").read_text(encoding="utf-8")
        self.assertNotIn("QUOTE: appendix/gates/source_verifier.md", qa_text)
        self.sub("report.md", "- **Actionable Next Steps",
                 "- Problems with C4 and FM1 in appendix/gates/source_verifier.md are accepted as they stand "
                 "today.\n- **Actionable Next Steps")
        self.restamp("source_verifier", "qa")
        self.assertRejected(r"source_verifier\.md ends in SOURCE-VERIFIER: FAIL.*Missing a line for: C4; Matrix row 1 \(FM1\)")


@unittest.skipUnless(HAS_LAKE, "Lean 4 / lake toolchain not available")
class TestForgedFormalRegistry(AttackCase):
    def forge_registry(self) -> None:
        solution = self.study / "appendix" / "formal" / PROOF_SLUG / "Solution.lean"
        old = file_sha(solution)
        text = solution.read_text(encoding="utf-8")
        broken, hits = re.subn(r":=\s*by\b", ":= by\n  exact Nat.no_such_lemma", text, count=1)
        self.assertEqual(hits, 1)
        solution.write_text(broken, encoding="utf-8")
        new = file_sha(solution)
        for rel in ("appendix/formal_proofs.csv", f"appendix/formal/{PROOF_SLUG}/verify.json",
                    "appendix/sources.csv"):
            path = self.study / rel
            body = path.read_text(encoding="utf-8").replace(old, new).replace(old[:12], new[:12])
            path.write_text(body, encoding="utf-8")
        self.restamp("source_verifier", "qa")

    def test_t14_forged_registry_caught_by_lean_replay(self) -> None:
        self.forge_registry()
        self.assertRejected(r"reproduce: formal_math check failed for 'lame-theorem'", "--reproduce", "--reproduce-lean")

    def test_t14_forged_registry_caught_by_plain_reproduce(self) -> None:
        self.forge_registry()
        self.assertRejected(r"reproduce: formal_math check failed for 'lame-theorem'", "--reproduce")


@unittest.skipUnless(HAS_LAKE, "Lean 4 / lake toolchain not available")
class TestHiddenFalseTheorem(AttackCase):
    HIDDEN = (
        "namespace Strong\n"
        "theorem lame_lower_bound : (0 : Nat) = 1 := by sorry\n"
        "end Strong\n"
    )

    def check_status(self, challenge_text: str) -> dict:
        path = self.study / "appendix" / "formal" / PROOF_SLUG / "Challenge.lean"
        path.write_text(challenge_text, encoding="utf-8")
        return formal_math.check_project(self.study / "appendix", PROOF_SLUG, timeout=300)

    def challenge(self) -> str:
        return (self.study / "appendix" / "formal" / PROOF_SLUG / "Challenge.lean").read_text(encoding="utf-8")

    def test_t23_hidden_theorem_after_the_real_one(self) -> None:
        res = self.check_status(self.challenge() + "\n" + self.HIDDEN)
        self.assertNotIn(res["status"], ("kernel-verified", "comparator-verified"), res)

    def test_t24_hidden_theorem_before_the_real_one(self) -> None:
        text = self.challenge()
        marker = "namespace Challenge"
        self.assertIn(marker, text)
        res = self.check_status(text.replace(marker, self.HIDDEN + "\n" + marker, 1))
        self.assertNotIn(res["status"], ("kernel-verified", "comparator-verified"), res)


if __name__ == "__main__":
    unittest.main()
