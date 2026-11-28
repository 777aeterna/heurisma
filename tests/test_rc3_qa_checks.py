"""RC3 Phase 2: scripts/qa_checks.py runs the deterministic QA checks in one command (D4b, cost)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_rc3_validator_attacks import AttackCase, SCRIPTS_DIR, VALIDATOR

QA_CHECKS = SCRIPTS_DIR / "qa_checks.py"


class TestQaChecks(AttackCase):
    def run_checks(self, *extra: str) -> tuple[int, dict, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(QA_CHECKS), "--report", str(self.study / "report.md"), "--level", "3",
             "--json", "--no-reproduce", *extra],
            capture_output=True, text=True, encoding="utf-8", timeout=400,
        )
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        return proc.returncode, json.loads(proc.stdout), proc.stdout

    def statuses(self, data: dict) -> dict[int, str]:
        return {c["n"]: c["status"] for c in data["checks"]}

    def render(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "render_report.py"), str(self.study / "report.md"), "--out",
             str(self.study / "report.html"), "--charts", str(self.study / "charts.json"), "--appendix",
             str(self.study / "appendix")], capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_section_reference_in_a_caption_is_review(self) -> None:
        self.render()
        _code, data, _ = self.run_checks()
        self.assertEqual(self.statuses(data)[5], "REVIEW", data["checks"][4])
        self.assertEqual(data["checks"][4]["evidence"],
                         ["chart 'population_offsets' caption: number(s) not found in the outputs: 4.3"])

    def test_emits_the_eight_checks_and_the_gate_header(self) -> None:
        # The example's one caption section reference is a check-5 REVIEW (tested above); drop it for a clean run.
        for rel in ("charts.json", "appendix/gates/qa.md"):
            self.sub(rel, "differs significantly from all pairs (Section 4.3).",
                     "differs significantly from all pairs.")
        self.restamp("source_verifier", "qa")
        self.render()
        _code, data, _ = self.run_checks()
        self.assertEqual(sorted(self.statuses(data)), [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertTrue(any(line.startswith("REVIEWED-SHA256:") for line in data["gate_header"]))
        statuses = self.statuses(data)
        for number in (1, 2, 3, 5, 6, 8):
            self.assertEqual(statuses[number], "PASS", data["checks"][number - 1])
        self.assertEqual(statuses[4], "FAIL")  # --no-reproduce never counts as a pass

    def test_reproduce_runs_by_default(self) -> None:
        self.render()
        proc = subprocess.run(
            [sys.executable, "-B", str(QA_CHECKS), "--report", str(self.study / "report.md"), "--level", "3",
             "--json", "--no-reproduce-lean"], capture_output=True, text=True, encoding="utf-8", timeout=400,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(self.statuses(data)[4], "PASS", data["checks"][3])

    def test_stale_html_fails_and_untraced_verdict_number_is_review(self) -> None:
        self.render()
        self.sub("report.md", "**Calibrated Verdict:** Under", "**Calibrated Verdict:** Across 987654.321 and under")
        code, data, _ = self.run_checks()
        statuses = self.statuses(data)
        self.assertEqual(code, 1)
        self.assertEqual(statuses[2], "FAIL")
        self.assertEqual(statuses[3], "REVIEW")  # the QA agent judges an untraced verdict number
        self.assertIn("987654.321", json.dumps(data["checks"][2]))

    def test_hygiene_and_voice(self) -> None:
        self.render()
        (self.study / "appendix" / "empty.txt").write_bytes(b"")
        self.sub("report.md", "## 7. Limitations & Open Questions\n",
                 "## 7. Limitations & Open Questions\nI think this holds.\n")
        _code, data, _ = self.run_checks()
        statuses = self.statuses(data)
        self.assertEqual(statuses[6], "FAIL")
        self.assertEqual(statuses[7], "REVIEW")

    def test_home_paths_are_never_printed(self) -> None:
        self.render()
        home = str(Path.home())
        self.sub("appendix/gates/source_verifier.md", "Problems: none", f"Problems: none {home}/secret/file.txt")
        _code, _data, raw = self.run_checks()
        self.assertNotIn(home, raw)


class TestRedactHome(AttackCase):
    def test_validator_redacts_home_directory(self) -> None:
        home = str(Path.home())
        self.sub("appendix/gates/source_verifier.md", "QUOTE: appendix/sources.csv:",
                 f"QUOTE: {home}/x.txt:1: \"abc\"\nQUOTE: appendix/sources.csv:")
        proc = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), str(self.study / "report.md"), "--level", "3", "--redact-home"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertNotIn(home, proc.stdout + proc.stderr)
        self.assertIn("~", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
