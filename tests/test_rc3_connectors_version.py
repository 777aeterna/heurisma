"""RC3 Phase 5: publisher-URL DOIs (D9), UTC registration date (D15), formal anchor wording (D20), version (V1)."""

from __future__ import annotations

import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import contracts  # noqa: E402
import formal_math  # noqa: E402
from checks import gates  # noqa: E402
from providers import base  # noqa: E402

SPRINGER = "10.1007/s00208-022-02452-2"


class TestPublisherUrlDoi(unittest.TestCase):
    def test_file_extensions_and_view_suffixes_are_not_part_of_the_doi(self) -> None:
        for url in (
            f"https://link.springer.com/content/pdf/{SPRINGER}.pdf",
            f"https://link.springer.com/article/{SPRINGER}.html",
            f"https://publisher.example/doi/{SPRINGER}/pdf",
            f"https://publisher.example/doi/{SPRINGER}/fulltext",
            f"https://publisher.example/doi/{SPRINGER}.xml?download=true",
            f"https://publisher.example/doi/{SPRINGER}.epub",
        ):
            self.assertEqual(base.key_from_url(url), SPRINGER, url)

    def test_dois_that_end_in_similar_text_are_kept(self) -> None:
        self.assertEqual(base.key_from_url("https://doi.org/10.1234/report.pdfx"), "10.1234/report.pdfx")
        self.assertEqual(base.key_from_url("https://doi.org/10.1234/a/pdfs"), "10.1234/a/pdfs")

    def test_explicit_doi_column_wins_over_the_url(self) -> None:
        row = {"url": "https://example.org/files/paper.pdf", "doi": SPRINGER.upper()}
        self.assertEqual(base.key_from_row(row), SPRINGER)
        self.assertEqual(base.key_from_row({"url": f"https://doi.org/{SPRINGER}", "doi": ""}), SPRINGER)
        self.assertEqual(base.key_from_row({"url": f"https://doi.org/{SPRINGER}", "doi": "not a doi"}), SPRINGER)


class TestUtcRegistrationDate(unittest.TestCase):
    def test_register_uses_the_utc_date(self) -> None:
        source = Path(formal_math.__file__).read_text(encoding="utf-8")
        self.assertNotIn("date.today()", source)
        self.assertEqual(formal_math._utc_today(), datetime.now(timezone.utc).date().isoformat())
        fake = datetime(2026, 11, 28, 1, 30, tzinfo=timezone.utc)
        with mock.patch.object(formal_math, "datetime") as clock:
            clock.now.return_value = fake
            self.assertEqual(formal_math._utc_today(), "2026-11-28")


class TestFormalAnchorWording(unittest.TestCase):
    def test_message_names_the_formal_anchor(self) -> None:
        source = Path(gates.__file__).read_text(encoding="utf-8")
        self.assertIn("formal anchor", source)
        self.assertNotIn("Challenge.lean hash prefix", source)
        self.assertNotIn("hash prefix ({current[:12]}); list", source)


class TestVersionConsistency(unittest.TestCase):
    def test_version_consistency(self) -> None:
        version = contracts.__version__
        self.assertEqual(version, "0.11.2")
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        released = re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\]", changelog)
        self.assertIsNotNone(released)
        self.assertEqual(released.group(1), version)
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"badge/Version-v{version}-", readme)
        self.assertIn(f"heurisma-skill-v{version}.zip", readme)


if __name__ == "__main__":
    unittest.main()
