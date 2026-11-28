"""RC3 Phase 3: at Level 3 --reproduce replays Lean by default (D7); no lexical unused-hypothesis noise (D16)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_rc3_validator_attacks import AttackCase, HAS_LAKE, SCRIPTS_DIR, VALIDATOR

import formal_math as fm  # noqa: E402

NOT_RUN = "FORMAL-NOT-REPLAYED"


class TestReproduceImpliesLean(AttackCase):
    def run_without_toolchain(self, script: str, *args: str) -> subprocess.CompletedProcess:
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "COMSPEC") if k in os.environ}
        env.update({"PATH": str(Path(self.study) / "no-bin"), "HOME": str(self.study / "no-home")})
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / script), *args], capture_output=True, text=True,
            encoding="utf-8", env=env, timeout=400,
        )

    def test_missing_toolchain_prints_a_visible_notice_and_does_not_block(self) -> None:
        proc = self.run_without_toolchain(
            "validate_report.py", str(self.study / "report.md"), "--level", "3", "--strict", "--reproduce")
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn(NOT_RUN, out)

    def test_no_reproduce_lean_flag_opts_out_silently(self) -> None:
        proc = self.run_without_toolchain(
            "validate_report.py", str(self.study / "report.md"), "--level", "3", "--strict", "--reproduce",
            "--no-reproduce-lean")
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertNotIn(NOT_RUN, out)

    def test_level_2_reproduce_does_not_imply_lean(self) -> None:
        proc = self.run_without_toolchain(
            "validate_report.py", str(self.study / "report.md"), "--level", "2", "--reproduce")
        self.assertNotIn(NOT_RUN, proc.stdout + proc.stderr)

    def test_html_shows_the_notice_when_the_toolchain_is_missing(self) -> None:
        proc = self.run_without_toolchain(
            "render_report.py", str(self.study / "report.md"), "--out", str(self.study / "report.html"),
            "--charts", str(self.study / "charts.json"), "--appendix", str(self.study / "appendix"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.study / "report.html").read_text(encoding="utf-8")
        self.assertIn('class="formal-not-replayed"', html)
        self.assertIn(NOT_RUN, html)

    def test_flags_are_mutually_exclusive(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), str(self.study / "report.md"), "--reproduce-lean",
             "--no-reproduce-lean"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 2)

    @unittest.skipUnless(HAS_LAKE, "Lean 4 / lake toolchain not available")
    def test_with_toolchain_the_replay_runs_and_prints_no_notice(self) -> None:
        code, out = self.validate("--reproduce")
        self.assertEqual(code, 0, out)
        self.assertNotIn(NOT_RUN, out)


class TestNoLexicalUnusedHypothesisWarning(unittest.TestCase):
    def test_hazards_no_longer_report_unused_hypotheses(self) -> None:
        src = "import Challenge\nnamespace Solution\ntheorem t (a : Nat) (h : a < 3) : a < 4 := by omega\nend Solution\n"
        hazards = fm.scan_lean_hazards(
            "namespace Challenge\ntheorem t (a : Nat) (h : a < 3) : a < 4 := by sorry\nend Challenge\n", src)
        self.assertNotIn("unused_hypothesis_warnings", hazards)
        self.assertFalse([w for w in hazards["trivial_proof_warnings"] if "unused" in w])


if __name__ == "__main__":
    unittest.main()
