"""Packaging parity guard for heurisma-skill-v<version>.zip and terminal UIX banner tests."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _expected_skill_entries(repo_root: Path) -> dict[str, Path]:
    """Return {archive_rel_path: source_path} for skills/heurisma/ + agents/ (excluding bytecode/caches)."""
    entries: dict[str, Path] = {}
    skill_root = repo_root / "skills" / "heurisma"
    for p in sorted(skill_root.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix == ".pyc" or ".lake" in p.parts:
            continue
        arc = f"heurisma/{p.relative_to(skill_root).as_posix()}"
        entries[arc] = p
    agents_root = repo_root / "agents"
    if agents_root.is_dir():
        for p in sorted(agents_root.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            arc = f"claude-agents/{p.relative_to(agents_root).as_posix()}"
            entries[arc] = p
    return entries


def build_skill_zip(repo_root: Path, out_zip: Path) -> Path:
    """Build a deterministic skill ZIP from skills/heurisma/ and agents/."""
    entries = _expected_skill_entries(repo_root)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc in sorted(entries):
            info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, entries[arc].read_bytes())
    return out_zip


def verify_zip_parity(zip_path: Path, repo_root: Path) -> tuple[list[str], list[str], list[str]]:
    """Return (missing, extra, sha_mismatches) comparing ``zip_path`` against ``skills/heurisma/`` + ``agents/``."""
    expected = _expected_skill_entries(repo_root)
    with zipfile.ZipFile(zip_path, "r") as zf:
        actual_names = {info.filename for info in zf.infolist() if not info.is_dir()}
        missing = sorted(set(expected) - actual_names)
        extra = sorted(actual_names - set(expected))
        mismatches: list[str] = []
        for arc in sorted(set(expected) & actual_names):
            exp_sha = hashlib.sha256(expected[arc].read_bytes()).hexdigest()
            got_sha = hashlib.sha256(zf.read(arc)).hexdigest()
            if exp_sha != got_sha:
                mismatches.append(f"{arc}: zip={got_sha[:12]} != repo={exp_sha[:12]}")
    return missing, extra, mismatches


class TestZipParityAndUiBanner(unittest.TestCase):
    def test_built_skill_zip_has_zero_sha256_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            zpath = build_skill_zip(REPO_ROOT, Path(td) / "heurisma-skill-test.zip")
            missing, extra, mismatches = verify_zip_parity(zpath, REPO_ROOT)
            self.assertEqual(missing, [])
            self.assertEqual(extra, [])
            self.assertEqual(mismatches, [])

    def test_tampered_zip_member_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            zpath = build_skill_zip(REPO_ROOT, Path(td) / "heurisma-skill-test.zip")
            tampered = Path(td) / "tampered.zip"
            with zipfile.ZipFile(zpath, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == "heurisma/scripts/contracts.py":
                        data += b"\n# drift\n"
                    zout.writestr(info, data)
            missing, extra, mismatches = verify_zip_parity(tampered, REPO_ROOT)
            self.assertEqual(missing, [])
            self.assertEqual(extra, [])
            self.assertEqual(len(mismatches), 1)
            self.assertIn("contracts.py", mismatches[0])

    def test_ui_banner_formats_cleanly_and_respects_tty_and_json(self) -> None:
        import contracts
        import ui

        banner = ui.format_banner(level=3, topic="Test Study", command="validate", color=False)
        self.assertIn(f"v{contracts.__version__}", banner)
        self.assertIn("Level 3", banner)
        self.assertIn("Topic: Test Study", banner)
        self.assertNotIn(chr(27), banner)

        # Non-TTY stream stays silent unless force=True
        buf = io.StringIO()
        self.assertFalse(ui.maybe_banner("validate", stream=buf))
        self.assertEqual(buf.getvalue(), "")
        self.assertTrue(ui.maybe_banner("validate", force=True, no_color=True, stream=buf))
        self.assertIn("v" + contracts.__version__, buf.getvalue())

        # CLI --json emits valid JSON without ASCII art
        out_buf = io.StringIO()
        orig_stdout = sys.stdout
        try:
            sys.stdout = out_buf
            rc = ui.main(["--level", "2", "--topic", "API Run", "--json"])
        finally:
            sys.stdout = orig_stdout
        self.assertEqual(rc, 0)
        parsed = json.loads(out_buf.getvalue())
        self.assertEqual(parsed["tool"], "heurisma")
        self.assertEqual(parsed["version"], contracts.__version__)
        self.assertEqual(parsed["level"], 2)


if __name__ == "__main__":
    unittest.main()
