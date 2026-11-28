"""RC3 final review: denied-QA path, disclosure tags, --redact abbreviation, DOI keys, QA verdict numbers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_rc3_validator_attacks import AttackCase, SCRIPTS_DIR, VALIDATOR

import formal_math  # noqa: E402
from checks import common, gates  # noqa: E402
from providers import base  # noqa: E402

QA_CHECKS = SCRIPTS_DIR / "qa_checks.py"


class TestPermissionDeniedQaValidates(AttackCase):
    """Finding 1: the orchestrator's pre-dispatch header lets a denied QA run reach a valid, honest state."""

    def test_denied_qa_answer_with_disclosure_validates_strict(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), str(self.study / "report.md"), "--gate-header", "qa"],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        header = proc.stdout.strip().splitlines()
        self.assertEqual(len(header), 3, header)
        report_lines = (self.study / "report.md").read_text(encoding="utf-8").splitlines()
        quotes = [
            f'QUOTE: report.md:{i}: "{line.strip()[:50]}"'
            for i, line in enumerate(report_lines, 1)
            if line.startswith("## ") and '"' not in line and "\\" not in line
        ][:2]
        self.assertEqual(len(quotes), 2)
        denial = ("[permission-denied] the execution environment denied the qa_checks.py command; it was not "
                  "retried; the user is advised to run it in their own terminal")
        answer = "\n".join(
            header + quotes + ["", "QA: FAIL (8 checks failed)"]
            + [f"{n} FAIL — {denial}" for n in range(1, 9)] + ["FAIL count: 8"]
        ) + "\n"
        (self.study / "appendix" / "gates" / "qa.md").write_text(answer, encoding="utf-8")
        block = "\n".join(
            f"check {n} [permission-denied]: the sandbox policy denied the QA command for this run."
            for n in range(1, 9)
        )
        report = self.study / "report.md"
        report.write_text(
            report.read_text(encoding="utf-8") + f"\n<!-- qa-disclosure -->\n{block}\n<!-- /qa-disclosure -->\n",
            encoding="utf-8",
        )
        code, out = self.validate()
        self.assertEqual(code, 0, out)
        self.assertIn("QA accepted with 8 failed checks", out)


class TestDisclosureTags(unittest.TestCase):
    """Finding 4: every canonical confidence tag (Spanish feminine forms, bold forms) is rejected."""

    GOOD = "check 3 [known-limitation]: the verdict numbers come from the cited external trial."

    def errors(self, body: str) -> list[str]:
        return gates.qa_disclosure_errors("<!-- qa-disclosure -->\n" + body + "\n<!-- /qa-disclosure -->", {"3"})

    def test_good_line_with_ordinary_numbers_passes(self) -> None:
        self.assertEqual(self.errors(self.GOOD), [])
        self.assertEqual(self.errors("check 3 [known-limitation]: section 4 cites 2 trials from 2019 only."), [])

    def test_every_tag_and_bold_form_is_rejected(self) -> None:
        for tag in ("[Moderada]", "[Especulativa]", "[Moderado]", "[Especulativo]", "[Fuerte]", "[Strong]",
                    "**Strong**", "**Moderada**", "__Especulativa__", "**[Moderate]**"):
            with self.subTest(tag=tag):
                self.assertTrue(self.errors(self.GOOD[:-1] + f" and the law is {tag}."))


class TestRedactAbbreviation(AttackCase):
    """Finding 5: an argparse abbreviation of --redact-home must not recurse."""

    def test_redact_abbreviation_terminates_and_redacts(self) -> None:
        home = str(Path.home())
        self.sub("appendix/gates/source_verifier.md", "QUOTE: appendix/sources.csv:",
                 f"QUOTE: {home}/x.txt:1: \"abc\"\nQUOTE: appendix/sources.csv:")
        proc = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), str(self.study / "report.md"), "--level", "3", "--redact"],
            capture_output=True, text=True, encoding="utf-8", timeout=200,
        )
        self.assertNotIn("RecursionError", proc.stderr)
        self.assertNotIn(home, proc.stdout + proc.stderr)
        self.assertIn("~", proc.stdout + proc.stderr)


class TestDoiKeys(unittest.TestCase):
    """Finding 6: bioRxiv '.full.pdf' views and query-string DOIs followed by other parameters."""

    def test_biorxiv_full_pdf(self) -> None:
        self.assertEqual(
            base.key_from_url("https://www.biorxiv.org/content/10.1101/2020.03.01.123456v2.full.pdf"),
            "10.1101/2020.03.01.123456v2",
        )
        self.assertEqual(
            base.key_from_url("https://www.biorxiv.org/content/10.1101/2020.03.01.123456v2.full"),
            "10.1101/2020.03.01.123456v2",
        )

    def test_query_doi_drops_later_parameters(self) -> None:
        self.assertEqual(
            base.key_from_url("https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0123456"
                              "&type=printable"),
            "10.1371/journal.pone.0123456",
        )

    def test_similar_suffixes_are_kept(self) -> None:
        self.assertEqual(base.key_from_url("https://doi.org/10.1234/report.pdfx"), "10.1234/report.pdfx")


class TestHomePathForwardSlash(unittest.TestCase):
    """Finding 8: a Windows home directory written with forward slashes is still a home path."""

    def test_forward_slash_windows_home(self) -> None:
        self.assertTrue(common.HOME_PATH_RE.search("see C:/Users/someone/data.csv"))
        self.assertTrue(common.HOME_PATH_RE.search("see C:\\Users\\someone\\data.csv"))
        self.assertEqual(common.redact_home("see C:/Users/someone/data.csv"), "see ~/data.csv")
        self.assertIsNone(common.HOME_PATH_RE.search("ratio 3:/4 and Users/ list"))


class TestQaVerdictNumberAndProgress(AttackCase):
    """Findings 3 and 7: an untraced verdict number is REVIEW; progress goes to stderr, JSON stays clean."""

    def test_untraced_verdict_number_is_review_and_stdout_is_json(self) -> None:
        self.sub("report.md", "**Calibrated Verdict:** Under", "**Calibrated Verdict:** Across 987654.321 and under")
        proc = subprocess.run(
            [sys.executable, "-B", str(QA_CHECKS), "--report", str(self.study / "report.md"), "--level", "3",
             "--json", "--no-reproduce"],
            capture_output=True, text=True, encoding="utf-8", timeout=400,
        )
        data = json.loads(proc.stdout)
        check3 = data["checks"][2]
        self.assertEqual(check3["status"], "REVIEW", check3)
        self.assertIn("987654.321", json.dumps(check3))
        self.assertRegex(proc.stderr, re.compile(r"qa_checks: .*check", re.IGNORECASE))


def _lake_available() -> bool:
    return formal_math.find_lake(formal_math.formal_env())[0] is not None or shutil.which("lake") is not None


@unittest.skipUnless(_lake_available(), "Lean 4 / lake toolchain not available")
class TestVacuityOnlyStatementBinders(unittest.TestCase):
    """Finding 2: a negated conclusion is not a hypothesis; contradictory binders are still rejected."""

    DEFS = "def one : Nat := 1\ndef Small (a : Nat) : Prop := a < 0 → False\n"

    def check(self, stmt: str, proof: str) -> dict:
        ch = f"namespace Challenge\n{self.DEFS}\n{stmt} := by sorry\nend Challenge\n"
        sol = f"import Challenge\nopen Challenge\nnamespace Solution\n{stmt} := {proof}\nend Solution\n"
        with tempfile.TemporaryDirectory() as tmp:
            appendix = Path(tmp) / "appendix"
            proj = formal_math.init_project(appendix, "probe")
            (proj / "Challenge.lean").write_text(ch, encoding="utf-8")
            (proj / "Solution.lean").write_text(sol, encoding="utf-8")
            return formal_math.check_project(appendix, "probe", timeout=300)

    def test_negated_conclusions_and_def_conclusions_are_accepted(self) -> None:
        for stmt, proof in (
            ("theorem ne_succ (a : Nat) : a + 1 ≠ a", "by omega"),
            ("theorem not_lt (a : Nat) : ¬ (a + 1 < a)", "by omega"),
            ("theorem small (a : Nat) : Small a", "by unfold Small; omega"),
            ("theorem incompatible (a b : Nat) (h : b < a) : ¬ (a < b)", "by omega"),
            ("theorem explicit (a b : Nat) (h1 : b < a) (h2 : a < b) : False", "by omega"),
        ):
            with self.subTest(stmt=stmt):
                res = self.check(stmt, proof)
                self.assertEqual(res["status"], "kernel-verified", res)

    def test_contradictory_binders_are_still_rejected(self) -> None:
        for stmt in (
            "theorem bad (a b : Nat) (h1 : b < a) (h2 : a < b) : (1:Nat) = 2",
            "theorem bad (h : (0:Nat) = 1) : (1:Nat) = 2",
            "theorem bad : ∀ a b : Nat, b < a → a < b → (1:Nat) = 2",
        ):
            with self.subTest(stmt=stmt):
                res = self.check(stmt, "by omega" if "∀" not in stmt else "by intro a b h1 h2; omega")
                self.assertEqual(res["status"], "failed_vacuous_hypotheses", res)


if __name__ == "__main__":
    unittest.main()
