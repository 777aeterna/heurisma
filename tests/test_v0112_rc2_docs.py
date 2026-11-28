"""RC2 Phase 5 regression tests: D19 (Computed/Simulated Data Path), D21 (isolated run), and CHANGELOG sync."""

from __future__ import annotations

from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_ROOT = REPO_ROOT / "skills" / "heurisma"
SKILL_MD = SKILL_ROOT / "SKILL.md"
DATA_PROTOCOL_MD = SKILL_ROOT / "references" / "data-protocol.md"
CHANGELOG_MD = REPO_ROOT / "CHANGELOG.md"


class TestRc2Phase5Docs(unittest.TestCase):
    def test_skill_md_line_cap_and_d19_d21_pointers(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLess(len(lines), 275, f"SKILL.md has {len(lines)} lines (must stay < 275)")

        # D21: Stage 0 step 6 independent/isolated run guidance
        stage0 = text.split("### Stage 0:", 1)[1].split("### Stage 1:", 1)[0]
        self.assertIn("independent / isolated run", stage0)
        self.assertIn("study/", stage0)

        # D19: concise pointer in Stage 3 to Computed / Simulated Data Path and reproduce.json
        stage3 = text.split("### Stage 3:", 1)[1].split("### Stage 4:", 1)[0]
        self.assertIn("Computed / Simulated Data Path", stage3)
        self.assertIn("appendix/reproduce.json", stage3)

    def test_data_protocol_documents_computed_simulated_data_path(self) -> None:
        text = DATA_PROTOCOL_MD.read_text(encoding="utf-8")
        self.assertIn("## Computed / Simulated Data Path", text)
        section = text.split("## Computed / Simulated Data Path", 1)[1].split("\n## ", 1)[0]
        for token in (
            "appendix/generate_data.py",
            "own-computation",
            "agent-fetched",
            "P2-PREREG",
            "sources-update",
            "--from-download",
            "appendix/reproduce.json",
            "--reproduce",
        ):
            self.assertIn(token, section, f"{token!r} missing from Computed / Simulated Data Path")

    def test_changelog_release_section_covers_rc2_highlights(self) -> None:
        text = CHANGELOG_MD.read_text(encoding="utf-8")
        self.assertIn("## [0.11.2]", text)
        unreleased = text.split("## [0.11.2]", 1)[1].split("\n## [", 1)[0]
        for token in (
            "Post-review changes",
            "power_affine",
            "sources-update",
            "reproduce.json",
        ):
            self.assertIn(token, unreleased, f"{token!r} missing from CHANGELOG.md [0.11.2]")

    def test_skill_markdown_files_have_no_banned_portability_strings_or_personal_paths(self) -> None:
        banned = ("skills/heurisma/scripts", "search_web", "TypeName", "/home/", "/Users/")
        for md_path in sorted(SKILL_ROOT.rglob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            rel = md_path.relative_to(REPO_ROOT).as_posix()
            for token in banned:
                self.assertNotIn(token, text, f"{rel} contains banned token {token!r}")


if __name__ == "__main__":
    unittest.main()
