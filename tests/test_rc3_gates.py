"""RC3 Phase 2: QA disclosure block, gate hash format v2, executable anchor, and dismissal rules."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_rc3_validator_attacks import AttackCase, SCRIPTS_DIR, file_sha

from checks import gates  # noqa: E402

REPORT = """# T

## 1. Executive Summary
Text.

## 4. Findings
Finding A [@C1] `[Moderate]`.

## 5. Counter-Evidence & Alternative Explanations
Counter.

## 6. Claim-Evidence Matrix
| a | b |

## 7. Limitations & Open Questions
- A limitation.
"""

BLOCK = (
    "<!-- qa-disclosure -->\n"
    "check 3 [known-limitation]: the verdict numbers come from the cited external trial.\n"
    "<!-- /qa-disclosure -->\n"
)


class TestHashFunctions(unittest.TestCase):
    def test_disclosure_block_does_not_change_the_normalized_report(self) -> None:
        self.assertEqual(
            gates.normalized_report_for_qa(REPORT),
            gates.normalized_report_for_qa(REPORT + "\n" + BLOCK + "\n"),
        )

    def test_block_with_unexpected_content_stays_in_the_hash(self) -> None:
        dirty = BLOCK.replace("check 3", "| smuggled | table |\ncheck 3")
        self.assertNotEqual(
            gates.normalized_report_for_qa(REPORT), gates.normalized_report_for_qa(REPORT + "\n" + dirty)
        )

    def test_block_outside_section7_stays_in_the_hash(self) -> None:
        moved = REPORT.replace("Finding A", BLOCK + "Finding A")
        self.assertNotEqual(gates.normalized_report_for_qa(REPORT), gates.normalized_report_for_qa(moved))

    def test_sv_sections_cover_findings_and_matrix_only(self) -> None:
        base = gates.sv_sections_text(REPORT)
        self.assertEqual(base, gates.sv_sections_text(REPORT.replace("`.\n", "`.\n\n\n")))
        self.assertEqual(base, gates.sv_sections_text(REPORT.replace("Counter.", "Other.")))
        self.assertNotEqual(base, gates.sv_sections_text(REPORT.replace("Finding A", "Finding B")))
        self.assertNotEqual(base, gates.sv_sections_text(REPORT.replace("| a | b |", "| a | c |")))


class TestDisclosureRules(unittest.TestCase):
    def errors(self, body: str, failed: set[str]) -> list[str]:
        return gates.qa_disclosure_errors("<!-- qa-disclosure -->\n" + body + "\n<!-- /qa-disclosure -->", failed)

    GOOD = "check 3 [known-limitation]: the verdict numbers come from the cited external trial."

    def test_valid_block(self) -> None:
        self.assertEqual(self.errors(self.GOOD, {"3"}), [])
        self.assertEqual(self.errors("- " + self.GOOD, {"3"}), [])

    def test_rejections(self) -> None:
        cases = (
            (self.GOOD + " See {{num:n}}.", {"3"}),
            (self.GOOD + " `[Strong]`", {"3"}),
            (self.GOOD + " [@C1]", {"3"}),
            (self.GOOD + "\n| a | b |", {"3"}),
            (self.GOOD, {"4"}),
            (self.GOOD, {"3", "4"}),
            ("check 3: no reason code here but long enough text.", {"3"}),
            ("check 3 [known-limitation]: ok", {"3"}),
            ("", {"3"}),
        )
        for body, failed in cases:
            with self.subTest(body=body, failed=failed):
                self.assertTrue(self.errors(body, failed))

    def test_missing_or_unterminated_block(self) -> None:
        self.assertTrue(gates.qa_disclosure_errors("- nothing", {"3"}))
        self.assertTrue(gates.qa_disclosure_errors("<!-- qa-disclosure -->\n" + self.GOOD, {"3"}))


class TestQaAcceptance(AttackCase):
    def fail_check3(self) -> None:
        self.sub("appendix/gates/qa.md", "QA: PASS", "QA: FAIL (1 checks failed)")
        self.sub("appendix/gates/qa.md", "\n3 PASS", "\n3 FAIL")
        self.sub("appendix/gates/qa.md", "FAIL count: 0", "FAIL count: 1")
        self.restamp("qa")

    def disclose(self, line: str) -> None:
        report = self.study / "report.md"
        report.write_text(
            report.read_text(encoding="utf-8") + f"\n<!-- qa-disclosure -->\n{line}\n<!-- /qa-disclosure -->\n",
            encoding="utf-8",
        )

    def test_disclosed_failure_is_accepted_under_strict_with_visible_notice(self) -> None:
        self.fail_check3()
        self.assertNotEqual(self.validate()[0], 0)
        self.disclose("check 3 [permission-denied]: the sandbox policy blocked the reproduce command.")
        code, out = self.validate()
        self.assertEqual(code, 0, out)
        self.assertIn("QA accepted with 1 failed checks", out)

    def test_disclosure_cannot_smuggle_a_claim_tag(self) -> None:
        self.fail_check3()
        self.disclose("check 3 [permission-denied]: the sandbox blocked it and the law is `[Strong]`.")
        self.assertRejected(r"qa-disclosure")

    def test_disclosed_report_banner_in_html(self) -> None:
        self.fail_check3()
        self.disclose("check 3 [permission-denied]: the sandbox policy blocked the reproduce command.")
        out = self.study / "report.html"
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "render_report.py"), str(self.study / "report.md"),
             "--out", str(out), "--charts", str(self.study / "charts.json"),
             "--appendix", str(self.study / "appendix")],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = out.read_text(encoding="utf-8")
        self.assertIn('<div class="qa-fail-banner" role="alert">', html)
        self.assertNotIn("qa-disclosure -->", html.split('<div class="qa-fail-banner"')[1].split("<h2")[-1])
        self.assertNotIn("&lt;!-- qa-disclosure", html)


class TestHashFormatMigration(AttackCase):
    def test_v1_stamp_reports_a_clear_message(self) -> None:
        for gate in ("source_verifier", "qa"):
            path = self.study / "appendix" / "gates" / f"{gate}.md"
            legacy = gates.gate_hash(self.study, gate, legacy=True)
            self.assertNotEqual(legacy, gates.gate_hash(self.study, gate))
            path.write_text(
                re.sub(r"REVIEWED-SHA256: [0-9a-f]{64}", "REVIEWED-SHA256: " + legacy,
                       path.read_text(encoding="utf-8"), count=1),
                encoding="utf-8",
            )
        self.assertRejected(r"gate hash format v1; re-run gate")


class TestExecutableAnchor(AttackCase):
    def downgrade_reviewer_anchor(self) -> None:
        """Rewrite the reviewer gate as older versions did: analysis.py hash only, no ANCHOR-SCOPE line."""
        path = self.study / "appendix" / "gates" / "reviewer.md"
        legacy = file_sha(self.study / "appendix" / "analysis.py")
        text, hashes = re.subn(r"(?m)^ANALYSIS-SHA256: [0-9a-f]{64}", f"ANALYSIS-SHA256: {legacy}",
                               path.read_text(encoding="utf-8"), count=1)
        text, scopes = re.subn(r"(?m)^ANCHOR-SCOPE: code\n", "", text, count=1)
        self.assertEqual((hashes, scopes), (1, 1))
        path.write_text(text, encoding="utf-8")

    def test_anchor_covers_code_but_not_data_or_gates(self) -> None:
        appendix = self.study / "appendix"
        before = gates.executable_anchor(appendix)
        (appendix / "data" / "extra.py").write_text("x = 1\n", encoding="utf-8")
        self.assertEqual(before, gates.executable_anchor(appendix))
        for name in ("kernel.c", "helper.py", "Extra.lean"):
            (appendix / name).write_text("x\n", encoding="utf-8")
            self.assertNotEqual(before, gates.executable_anchor(appendix), name)
            (appendix / name).unlink()

    def test_legacy_anchor_is_a_notice_not_an_error(self) -> None:
        self.downgrade_reviewer_anchor()
        self.restamp("qa")
        code, out = self.validate()
        self.assertEqual(code, 0, out)
        self.assertIn("legacy ANALYSIS-SHA256", out)

    def test_new_anchor_needs_current_prefix_in_post_review_changes(self) -> None:
        self.anchor_reviewer_on_current_code()
        self.assertEqual(self.validate()[0], 0)
        path = self.study / "appendix" / "generate_data.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
        self.restamp("source_verifier", "qa")
        anchor = gates.executable_anchor(self.study / "appendix")
        self.assertRejected(r"Post-review changes")
        # Added on the existing first line: the example's QA gate quotes a later report line by number.
        self.sub("report.md", "Executable code anchor updated from",
                 f"Code anchor `{anchor[:12]}`: comment edit in `appendix/generate_data.py`. Executable code anchor updated from")
        self.restamp("source_verifier", "qa")
        code, out = self.validate()
        self.assertEqual(code, 0, out)


class TestSourceVerifierDismissal(AttackCase):
    PROBLEMS = (
        "Problems:\n1. 1 · C4 · The abstract does not state the break. · Reword the row.\n"
        "2. 6 · Matrix row 1 (FM1) · The Strong sentence omits a condition. · Add the condition."
    )

    def fail_verifier(self) -> None:
        path = self.study / "appendix" / "gates" / "source_verifier.md"
        text = path.read_text(encoding="utf-8")
        text = text.replace("1. PASS", "1. FAIL", 1).replace("6. PASS", "6. FAIL", 1)
        text = text.replace("Problems: none", self.PROBLEMS).replace(
            "SOURCE-VERIFIER: PASS", "SOURCE-VERIFIER: FAIL (2 problems)")
        path.write_text(text, encoding="utf-8")
        # The QA gate must not quote the verdict line rewritten above, so only the dismissal is under test.
        qa_text = (self.study / "appendix" / "gates" / "qa.md").read_text(encoding="utf-8")
        self.assertNotIn("QUOTE: appendix/gates/source_verifier.md", qa_text)

    def disclose(self, *lines: str) -> None:
        self.sub("report.md", "- **Actionable Next Steps",
                 "".join(f"- {line}\n" for line in lines) + "- **Actionable Next Steps")
        self.restamp("source_verifier", "qa")

    def test_one_line_with_reason_code_for_both_problems_is_rejected(self) -> None:
        self.fail_verifier()
        self.disclose("Problems with C4 and FM1 in appendix/gates/source_verifier.md [known-limitation]: accepted as is today.")
        self.assertRejected(r"source_verifier")

    def test_line_per_problem_without_reason_code_is_rejected(self) -> None:
        self.fail_verifier()
        self.disclose("appendix/gates/source_verifier.md C4 stays as written for this release.",
                      "appendix/gates/source_verifier.md FM1 stays as written for this release.")
        self.assertRejected(r"source_verifier")

    def test_line_per_problem_is_accepted_with_a_visible_notice(self) -> None:
        self.fail_verifier()
        self.disclose(
            "appendix/gates/source_verifier.md C4 [known-limitation]: only the abstract could be read.",
            "appendix/gates/source_verifier.md FM1 [known-limitation]: the condition is stated in Section 4.",
        )
        code, out = self.validate()
        self.assertEqual(code, 0, out)
        self.assertIn("source-verifier FAIL accepted", out)


if __name__ == "__main__":
    unittest.main()
