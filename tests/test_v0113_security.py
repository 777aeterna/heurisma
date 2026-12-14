"""Security regression tests for the v0.11.3 hardening fixes (one test class per finding)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from checks import provenance  # noqa: E402
import fetch_lib  # noqa: E402
import formal_math  # noqa: E402
import local_data  # noqa: E402
import papers  # noqa: E402
from providers import base  # noqa: E402
import render_report  # noqa: E402
import textsafe  # noqa: E402
from test_local_data import _build_minimal_xlsx  # noqa: E402
from test_v0112_formal import _make_replay_toolchain, _write_exe  # noqa: E402
import validate_report  # noqa: E402


@unittest.skipUnless(hasattr(os, "symlink"), "symlinks are not available on this platform")
class TestSymlinkAppendix(unittest.TestCase):
    """S1: symlinks inside appendix/ are never followed by the renderer or the validator."""

    REPORT = "# Report\n\n## 1. Executive Summary\nShort summary.\n"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.outside = base / "outside"
        self.report_dir = base / "workspace"
        self.appendix = self.report_dir / "appendix"
        self.outside.mkdir()
        (self.appendix / "gates").mkdir(parents=True)

    def _symlink(self, link: Path, target: Path, *, is_dir: bool = False) -> None:
        try:
            os.symlink(target, link, target_is_directory=is_dir)
        except OSError as exc:  # Windows without the symlink privilege
            self.skipTest(f"cannot create symlinks: {exc}")

    def _validate(self) -> tuple[list[str], list[str]]:
        return validate_report.validate_report_full(self.REPORT, level=2, report_dir=self.report_dir)

    def test_symlinked_appendix_file_is_not_embedded(self) -> None:
        secret = self.outside / "secret.txt"
        secret.write_text("TOP-SECRET-HOST-CONTENT\n", encoding="utf-8")
        self._symlink(self.appendix / "leak.py", secret)
        page = render_report.render_html(self.REPORT, appendix_dir=self.appendix)
        self.assertNotIn("TOP-SECRET-HOST-CONTENT", page)
        self.assertNotIn("appendix/leak.py", page)

    def test_file_behind_symlinked_directory_is_not_embedded(self) -> None:
        (self.outside / "secret.py").write_text("TOP-SECRET-HOST-CONTENT\n", encoding="utf-8")
        self._symlink(self.appendix / "linked", self.outside, is_dir=True)
        page = render_report.render_html(self.REPORT, appendix_dir=self.appendix)
        self.assertNotIn("TOP-SECRET-HOST-CONTENT", page)
        self.assertNotIn("appendix/linked", page)

    def test_is_inside(self) -> None:
        regular = self.appendix / "analysis.py"
        regular.write_text("print(1)\n", encoding="utf-8")
        outside = self.outside / "secret.py"
        outside.write_text("x\n", encoding="utf-8")
        self._symlink(self.appendix / "internal.py", regular)
        self.assertTrue(render_report._is_inside(regular, self.appendix))
        self.assertFalse(render_report._is_inside(self.appendix / "internal.py", self.appendix))
        self.assertFalse(render_report._is_inside(outside, self.appendix))
        self.assertFalse(render_report._is_inside(self.appendix / ".." / ".." / "outside" / "secret.py", self.appendix))

    def test_broken_symlink_does_not_crash_render_or_validate(self) -> None:
        self._symlink(self.appendix / "gates" / "x.md", self.outside / "missing.md")
        render_report.render_html(self.REPORT, appendix_dir=self.appendix)
        _, warnings = self._validate()
        self.assertEqual(
            [w for w in warnings if "gates/x.md" in w],
            ["appendix/gates/x.md is a symlink and is ignored"],
        )

    def test_validator_does_not_follow_symlinked_gate(self) -> None:
        target = self.outside / "notes.md"
        target.write_text("path /home/someone/private and {{num:k}}\n", encoding="utf-8")
        self._symlink(self.appendix / "gates" / "x.md", target)
        errors, warnings = self._validate()
        self.assertEqual(
            [m for m in errors + warnings if "gates/x.md" in m],
            ["appendix/gates/x.md is a symlink and is ignored"],
        )

    # -- symlinked appendix/ directory ---------------------------------------

    LINK_REPORT = REPORT + "Value {{num:k}} from a source [@C1].\n"

    def _fill_hostile(self, root: Path) -> None:
        """An appendix-shaped tree whose every readable file carries a marker."""
        (root / "gates").mkdir(parents=True, exist_ok=True)
        (root / "data" / "papers").mkdir(parents=True, exist_ok=True)
        files = {
            "analysis.py": "SECRET_CODE = 1\n",
            "output.txt": "SECRET_OUTPUT\n",
            "numbers.json": '{"k": "SECRET_NUMBER"}\n',
            "sources.csv": "claim_id,title,url\nC1,SECRET_SOURCE,https://example.org/x\n",
            "gates/qa.md": "QA: FAIL\n77 FAIL\n",
            "formal_proofs.csv": "claim_id,status\nC1,kernel-verified\n",
            "papers.csv": "id\n1\n",
            "data/papers/EXCLUDED.csv": "file,sha256\nSECRET_PAPER.pdf," + "a" * 64 + "\n",
            "run.json": '{"run_started_utc": "2099-01-01T00:00:00Z"}\n',
            "charts.json": "[]\n",
        }
        for rel, text in files.items():
            (root / rel).write_text(text, encoding="utf-8")

    def _link_appendix(self) -> None:
        (self.appendix / "gates").rmdir()
        self.appendix.rmdir()
        self._fill_hostile(self.outside / "linked")
        self._symlink(self.appendix, self.outside / "linked", is_dir=True)

    def _render(self, **kwargs: object) -> str:
        with mock.patch.object(formal_math, "find_lake", return_value=(None, "")):
            return render_report.render_html(self.LINK_REPORT, **kwargs)

    def _main(self, *extra: str) -> str:
        report = self.report_dir / "report.md"
        report.write_text(self.LINK_REPORT, encoding="utf-8")
        out = self.report_dir / "report.html"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = render_report.main([str(report), "--out", str(out), *extra])
        self.assertEqual(code, 0)
        return out.read_text(encoding="utf-8")

    def test_hostile_fixture_is_read_when_it_is_a_real_directory(self) -> None:
        self._fill_hostile(self.appendix)
        page = self._render(appendix_dir=self.appendix)
        for marker in ("SECRET_CODE", "SECRET_NUMBER", "SECRET_SOURCE", "SECRET_PAPER", "FORMAL-NOT-REPLAYED:", "check 77"):
            self.assertIn(marker, page)

    def test_symlinked_appendix_directory_is_ignored_by_renderer(self) -> None:
        self._link_appendix()
        self.assertEqual(self._render(appendix_dir=self.appendix), self._render())

    def test_symlinked_appendix_directory_is_not_hashed(self) -> None:
        self._link_appendix()
        report = self.report_dir / "report.md"
        report.write_text(self.LINK_REPORT, encoding="utf-8")
        self.assertEqual(
            render_report.compute_source_hash(report, None, None, self.appendix),
            render_report.compute_source_hash(report, None, None, None),
        )

    def test_main_does_not_read_numbers_through_symlinked_appendix(self) -> None:
        self._link_appendix()
        numbers = str(self.appendix / "numbers.json")
        for extra in (("--appendix", str(self.appendix), "--numbers", numbers), ("--numbers", numbers)):
            with self.subTest(extra=extra):
                self.assertNotIn("SECRET_", self._main(*extra))

    def test_validator_reports_symlinked_appendix_and_reads_nothing_from_it(self) -> None:
        self._link_appendix()
        message = "appendix is a symlink and is ignored"
        report = "> **As-Of Date:** 2026-01-01\n\n" + self.LINK_REPORT
        for level in (None, 1, 2, 3):
            with self.subTest(level=level):
                errors, warnings = validate_report.validate_report_full(report, level=level, report_dir=self.report_dir)
                self.assertIn(message, errors if level in (2, 3) else warnings)
                joined = "\n".join(errors + warnings)
                self.assertNotIn("SECRET_", joined)
                self.assertNotIn("2099-01-01", joined)

    def test_validator_tools_refuse_symlinked_appendix(self) -> None:
        self._link_appendix()
        (self.outside / "linked" / "README.md").write_text("python3 -B appendix/analysis.py\n", encoding="utf-8")
        self.assertEqual(validate_report.reproduce(self.report_dir), ["reproduce: appendix is a symlink and is ignored"])
        self.assertEqual(
            validate_report.reproduce_lean(self.report_dir), (["reproduce: appendix is a symlink and is ignored"], [])
        )
        report = self.report_dir / "report.md"
        report.write_text(self.LINK_REPORT, encoding="utf-8")
        for flags in (["--gate-hash", "qa"], ["--gate-header", "reviewer"], ["--check-gate", "qa"], ["--diff", str(self.report_dir)]):
            with self.subTest(flags=flags):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = validate_report.main([str(report), *flags])
                self.assertEqual((code, out.getvalue()), (1, ""))
                self.assertIn("appendix is a symlink and is ignored", err.getvalue())

    # -- symlinked files inside a real appendix/ -----------------------------

    def _link_file(self, rel: str) -> None:
        self._fill_hostile(self.outside / "linked")
        (self.appendix / rel).parent.mkdir(parents=True, exist_ok=True)
        self._symlink(self.appendix / rel, self.outside / "linked" / rel)

    def test_symlinked_numbers_json_is_not_substituted(self) -> None:
        self._link_file("numbers.json")
        page = self._render(appendix_dir=self.appendix)
        self.assertNotIn("SECRET_NUMBER", page)
        self.assertIn("{{num:k}}", page)

    def test_main_explicit_numbers_does_not_follow_appendix_symlink(self) -> None:
        self._link_file("numbers.json")
        numbers = self.appendix / "numbers.json"
        alias = self.report_dir / "alias.json"
        self._symlink(alias, numbers)
        dir_alias = self.report_dir / "alias_dir"
        self._symlink(dir_alias, self.appendix, is_dir=True)
        for path in (numbers, alias, dir_alias / "numbers.json", self.appendix / "gates" / ".." / "numbers.json"):
            for extra in ((), ("--appendix", str(self.appendix))):
                with self.subTest(path=path, extra=extra):
                    self.assertNotIn("SECRET_NUMBER", self._main("--numbers", str(path), *extra))

    def test_main_still_reads_legitimate_explicit_numbers(self) -> None:
        inside = self.appendix / "numbers.json"
        inside.write_text('{"k": "LEGIT_INSIDE"}', encoding="utf-8")
        outside = self.outside / "mine.json"
        outside.write_text('{"k": "LEGIT_OUTSIDE"}', encoding="utf-8")
        link = self.report_dir / "mine_link.json"
        self._symlink(link, outside)
        extra = ("--appendix", str(self.appendix))
        self.assertIn("LEGIT_INSIDE", self._main("--numbers", str(inside), *extra))
        self.assertIn("LEGIT_OUTSIDE", self._main("--numbers", str(outside), *extra))
        self.assertIn("LEGIT_OUTSIDE", self._main("--numbers", str(link), *extra))

    def test_symlinked_metadata_files_are_not_read_by_renderer(self) -> None:
        (self.appendix / "papers.csv").write_text("id\n1\n", encoding="utf-8")
        for rel, marker in (
            ("sources.csv", "SECRET_SOURCE"),
            ("gates/qa.md", "check 77"),
            ("formal_proofs.csv", "FORMAL-NOT-REPLAYED:"),
            ("data/papers/EXCLUDED.csv", "SECRET_PAPER"),
        ):
            with self.subTest(rel=rel):
                self._link_file(rel)
                self.assertNotIn(marker, self._render(appendix_dir=self.appendix))
                (self.appendix / rel).unlink()

    def test_symlinked_qa_pass_is_not_counted_by_validator(self) -> None:
        target = self.outside / "qa.md"
        target.write_text("MODE: subagent\nQA: PASS\n" + "padding " * 100, encoding="utf-8")
        self._symlink(self.appendix / "gates" / "qa.md", target)
        _, warnings = self._validate()
        self.assertIn("appendix/gates/qa.md is a symlink and is ignored", warnings)
        about_qa = [w for w in warnings if w.startswith("appendix/gates/qa.md ")]
        self.assertEqual(len(about_qa), 2, about_qa)
        self.assertTrue(any("is missing or empty" in w for w in about_qa), about_qa)


class TestXlsxXml(unittest.TestCase):
    """S2: XLSX XML members are checked in every encoding and unsafe worksheet targets are refused."""

    MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    DOC_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def _xlsx_with(self, member: str, data: bytes) -> Path:
        """The minimal workbook of test_local_data with one member replaced."""
        source = self.base / "source.xlsx"
        target = self.base / "case.xlsx"
        _build_minimal_xlsx(source)
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, data if name == member else src.read(name))
        return target

    def _workbook(self, declared: str, dtd: str) -> str:
        return (
            f'<?xml version="1.0" encoding="{declared}"?>{dtd}'
            f'<workbook xmlns="{self.MAIN_NS}" xmlns:r="{self.DOC_REL_NS}">'
            '<sheets><sheet name="Series" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )

    def _rels(self, *relationships: str) -> bytes:
        body = "".join(f'<Relationship Type="{self.DOC_REL_NS}/worksheet" {r}/>' for r in relationships)
        return f'<Relationships xmlns="{self.PKG_REL_NS}">{body}</Relationships>'.encode("utf-8")

    def _assert_refused(self, member: str, data: bytes, message: str) -> None:
        path = self._xlsx_with(member, data)
        with self.assertRaisesRegex(ValueError, message):
            local_data.read_xlsx(path)

    def test_utf16_doctype_member_rejected(self) -> None:
        xml = self._workbook("UTF-16", '<!DOCTYPE workbook [<!ENTITY a "x">]>')
        for codec in ("utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(codec=codec):
                self._assert_refused("xl/workbook.xml", xml.encode(codec), "DOCTYPE/ENTITY")

    def test_utf32_entity_member_rejected(self) -> None:
        xml = self._workbook("UTF-32", '<!entity a "x">')
        self._assert_refused("xl/workbook.xml", xml.encode("utf-32"), "DOCTYPE/ENTITY")

    def test_forbidden_decl_helper_honours_requested_declarations(self) -> None:
        doctype = "<!DOCTYPE html><a/>".encode("utf-16")
        entity = '<!ENTITY a "x">'.encode("utf-16-be")
        self.assertTrue(local_data._xml_has_forbidden_decl(doctype))
        self.assertFalse(local_data._xml_has_forbidden_decl(doctype, ("ENTITY",)))
        self.assertTrue(local_data._xml_has_forbidden_decl(entity, ("ENTITY",)))
        self.assertFalse(local_data._xml_has_forbidden_decl(b"<a>DOCTYPE ENTITY</a>"))

    def test_external_relationship_target_rejected(self) -> None:
        rels = self._rels('Id="rId1" Target="worksheets/sheet1.xml" TargetMode="External"')
        self._assert_refused("xl/_rels/workbook.xml.rels", rels, "external")

    def test_url_target_rejected(self) -> None:
        rels = self._rels('Id="rId1" Target="http://example.invalid/sheet1.xml"')
        self._assert_refused("xl/_rels/workbook.xml.rels", rels, "unsafe")

    def test_dotdot_target_rejected(self) -> None:
        for target in ("../../x.xml", "/xl/../x.xml"):
            with self.subTest(target=target):
                rels = self._rels(f'Id="rId1" Target="{target}"')
                self._assert_refused("xl/_rels/workbook.xml.rels", rels, "unsafe")

    def test_non_sheet_relationships_do_not_block_reading(self) -> None:
        rels = self._rels(
            'Id="rId1" Target="/xl/worksheets/sheet1.xml"',
            'Id="rId8" Target="../customXml/item1.xml"',
            'Id="rId9" Target="http://example.invalid/book.xlsx" TargetMode="External"',
        )
        sheets, rows = local_data.read_xlsx(self._xlsx_with("xl/_rels/workbook.xml.rels", rels))
        self.assertEqual(sheets, ["Series"])
        self.assertEqual(len(rows), 5)


class TestReproduceEnv(unittest.TestCase):
    """S3 + S12b: --reproduce runs report code with a reduced environment and refuses symlinks under appendix/."""

    SECRET = "HOST_SECRET_TEST"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "workspace"
        self.app = self.root / "appendix"
        self.app.mkdir(parents=True)
        (self.root / "report.md").write_text("# R\n", encoding="utf-8")
        (self.app / "README.md").write_text(
            "```bash\npython3 -B appendix/analysis.py > appendix/output.txt\n```\n", encoding="utf-8"
        )
        patcher = mock.patch.dict(os.environ, {self.SECRET: "abc"})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("HEURISMA_OFFLINE", None)  # restored by patch.dict

    def _case(self, script: str, expected_output: str) -> list[str]:
        (self.app / "analysis.py").write_text(script, encoding="utf-8")
        (self.app / "output.txt").write_text(expected_output, encoding="utf-8")
        return validate_report.reproduce(self.root, timeout=30)

    def _symlink(self, link: Path, target: Path) -> None:
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as exc:  # Windows without the symlink privilege
            self.skipTest(f"cannot create symlinks: {exc}")

    def test_reproduce_env_is_allowlisted(self) -> None:
        kept = {"LANG": "C.UTF-8", "PYTHONHASHSEED": "0", "USERPROFILE": "C:/Users/u", "PATHEXT": ".COM;.EXE;.BAT"}
        with mock.patch.dict(os.environ, kept):
            env = validate_report._reproduce_env()
        self.assertNotIn(self.SECRET, env)
        self.assertEqual(env["HEURISMA_OFFLINE"], "1")
        for key, value in kept.items():
            self.assertEqual(env[key], value, key)
        self.assertLessEqual(set(env), set(validate_report.REPRODUCE_ENV_ALLOW) | {"HEURISMA_OFFLINE"})

    def test_secret_env_not_visible_to_analysis(self) -> None:
        errs = self._case(f"import os\nprint(os.environ.get({self.SECRET!r}))\n", "None\n")
        self.assertEqual(errs, [], errs)

    def test_offline_forced(self) -> None:
        errs = self._case("import os\nprint(os.environ.get('HEURISMA_OFFLINE'))\n", "1\n")
        self.assertEqual(errs, [], errs)

    def test_parent_environment_is_untouched(self) -> None:
        self._case("print(1)\n", "1\n")
        self.assertEqual(os.environ.get(self.SECRET), "abc")
        self.assertIsNone(os.environ.get("HEURISMA_OFFLINE"))

    def test_reduced_env_under_spawn_and_in_nested_spawn_pool(self) -> None:
        """The worker scrubs its environment under spawn too, and grandchildren inherit the reduced one."""
        import multiprocessing

        script = (
            "import multiprocessing, os\n"
            "def probe(_):\n"
            f"    return (os.environ.get({self.SECRET!r}), os.environ.get('HEURISMA_OFFLINE'))\n"
            "if __name__ == '__main__':\n"
            "    print(probe(0))\n"
            "    with multiprocessing.get_context('spawn').Pool(1) as pool:\n"
            "        print(pool.map(probe, [0])[0])\n"
        )
        spawn_process = multiprocessing.get_context("spawn").Process
        with mock.patch.object(multiprocessing, "Process", spawn_process):
            errs = self._case(script, "(None, '1')\n(None, '1')\n")
        self.assertEqual(errs, [], errs)

    def test_symlink_in_appendix_data_rejected(self) -> None:
        (self.app / "data").mkdir()
        outside = self.base / "outside.csv"
        outside.write_text("secret\n", encoding="utf-8")
        self._symlink(self.app / "data" / "x.csv", outside)
        errs = self._case("print(1)\n", "1\n")
        self.assertEqual(errs, ["appendix/data/x.csv is a symlink; --reproduce refuses it."])

    def test_internal_symlink_in_appendix_rejected(self) -> None:
        (self.app / "real.csv").write_text("a\n", encoding="utf-8")
        self._symlink(self.app / "alias.csv", self.app / "real.csv")
        errs = self._case("print(1)\n", "1\n")
        self.assertEqual(errs, ["appendix/alias.csv is a symlink; --reproduce refuses it."])

    def test_guard_exempts_bare_environ_only_inside_reproduce_worker(self) -> None:
        from test_security_scanner_guard import VALIDATE_REPORT_REL, bare_environ_violations

        src = (
            "import os\n"
            "def _reproduce_worker(env):\n"
            "    for k in list(os.environ.keys()):\n"
            "        os.environ.pop(k, None)\n"
            "def other():\n"
            "    return dict(os.environ)\n"
            "LEAK = os.environ\n"
        )
        flagged = [v.split(":")[1] for v in bare_environ_violations(VALIDATE_REPORT_REL, src)]
        self.assertEqual(flagged, ["6", "7"])
        elsewhere = [v.split(":")[1] for v in bare_environ_violations("skills/heurisma/scripts/x.py", src)]
        self.assertEqual(elsewhere, ["3", "4", "6", "7"])
        nested = "class C:\n    def _reproduce_worker(self):\n        return os.environ\n"
        self.assertEqual(len(bare_environ_violations(VALIDATE_REPORT_REL, nested)), 1)


class TestIntake(unittest.TestCase):
    """S4: intake() skips symlinks, hidden files, non-documents and oversized files, and never overwrites a copy."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.inbox = self.base / "workspace" / "inbox" / "sources"
        self.appendix = self.base / "workspace" / "appendix"
        self.outside = self.base / "outside"
        self.inbox.mkdir(parents=True)
        self.outside.mkdir()

    def _write(self, rel: str, text: str) -> Path:
        path = self.inbox / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def _symlink(self, link: Path, target: Path, *, is_dir: bool = False) -> None:
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks are not available on this platform")
        try:
            os.symlink(target, link, target_is_directory=is_dir)
        except OSError as exc:  # Windows without the symlink privilege
            self.skipTest(f"cannot create symlinks: {exc}")

    def _intake(self, channel: str = "sources") -> dict:
        return local_data.intake(self.inbox, self.appendix, channel=channel)

    def _reasons(self, res: dict) -> dict:
        return {rel: why for rel, why in res["rejected"]}

    def _copied(self) -> list:
        return sorted(p.name for p in self.appendix.rglob("*") if p.parent.name in ("corpus", "data"))

    def _check_symlinks_skipped(self, channel: str, name: str) -> None:
        (self.outside / name).write_text("a\nSECRET\n", encoding="utf-8")
        self._symlink(self.inbox / name, self.outside / name)
        self._symlink(self.inbox / "linked", self.outside, is_dir=True)
        res = self._intake(channel)
        self.assertEqual(res["accepted"], [])
        reasons = self._reasons(res)
        for rel in (name, "linked"):
            self.assertTrue(reasons[rel].startswith("symlink"), reasons)
        self.assertEqual(self._copied(), [])
        self.assertFalse((self.appendix / "sources.csv").exists())

    def test_symlinks_to_outside_are_skipped_in_sources(self) -> None:
        self._check_symlinks_skipped("sources", "leak.txt")

    def test_symlinks_to_outside_are_skipped_in_data(self) -> None:
        self._check_symlinks_skipped("data", "leak.csv")

    def test_file_resolving_outside_the_folder_is_skipped(self) -> None:
        """A junction is not reported by is_symlink(): containment must catch it on its own."""
        self._write("a.md", "x\n")
        (self.outside / "a.md").write_text("SECRET\n", encoding="utf-8")
        real = Path.resolve
        escaped = real(self.outside / "a.md")

        def fake(path, *args, **kwargs):
            if path == self.inbox / "a.md":
                return escaped
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "resolve", fake):
            res = self._intake()
        self.assertEqual(res["accepted"], [])
        self.assertTrue(self._reasons(res)["a.md"].startswith("symlink"), res)

    def test_hidden_files_and_executables_are_skipped_in_sources(self) -> None:
        self._write(".env", "TOKEN=1\n")
        self._write(".git/notes.md", "x\n")
        self._write("run.sh", "#!/bin/sh\n")
        self._write("noext", "x\n")
        self._write("paper.MD", "# Paper\n")
        res = self._intake()
        self.assertEqual([a["file"] for a in res["accepted"]], ["paper.MD"])
        reasons = self._reasons(res)
        for rel in (".env", ".git/notes.md"):
            self.assertTrue(reasons[rel].startswith("hidden"), reasons)
        for rel in ("run.sh", "noext"):
            self.assertTrue(reasons[rel].startswith("extension"), reasons)
        self.assertEqual(self._copied(), ["paper.MD"])
        report = (self.appendix / "intake.md").read_text(encoding="utf-8")
        self.assertRegex(report, r"rejected: run\.sh .*extension")

    def test_hidden_files_are_skipped_in_data(self) -> None:
        self._write(".secret.csv", "a\n1\n")
        self._write(".cache/t.csv", "a\n2\n")
        self._write("ok.csv", "a\n3\n")
        res = self._intake("data")
        self.assertEqual([a["file"] for a in res["accepted"]], ["ok.csv"])
        self.assertEqual(self._copied(), ["ok.csv"])
        self.assertTrue(self._reasons(res)[".secret.csv"].startswith("hidden"))

    def test_hidden_parent_of_the_intake_folder_does_not_hide_its_files(self) -> None:
        self.inbox = self.base / ".hidden-parent" / "sources"
        self._write("paper.md", "x\n")
        self.assertEqual([a["file"] for a in self._intake()["accepted"]], ["paper.md"])

    def test_source_extension_allowlist(self) -> None:
        expected = ".pdf .txt .md .csv .tsv .json .xml .html .htm .xlsx .docx .rtf .tex .bib .ris".split()
        self.assertEqual(local_data.SOURCE_EXTENSIONS, frozenset(expected))
        self.assertIsInstance(local_data.SOURCE_EXTENSIONS, frozenset)

    def test_oversized_file_is_skipped_in_both_channels(self) -> None:
        for channel, name in (("sources", "big.txt"), ("data", "big.csv")):
            with self.subTest(channel=channel):
                self._write(name, "a\n" + "1\n" * 1000)
                with mock.patch.dict(os.environ, {"HEURISMA_MAX_BYTES": "1024"}):
                    res = self._intake(channel)
                self.assertEqual(res["accepted"], [])
                self.assertTrue(self._reasons(res)[name].startswith("too large"), res)
                self.assertEqual(self._copied(), [])
                (self.inbox / name).unlink()

    def test_same_name_in_subfolders_does_not_overwrite_and_is_idempotent(self) -> None:
        first = self._write("a/paper.md", "first\n")
        second = self._write("b/paper.md", "second\n")
        suffixed = f"paper-{local_data.sha256_file(second)[:8]}.md"
        for _ in range(2):
            res = self._intake()
            self.assertEqual(res["rejected"], [])
            self.assertEqual(self._copied(), sorted(["paper.md", suffixed]))
            corpus = self.appendix / "corpus"
            self.assertEqual((corpus / "paper.md").read_bytes(), first.read_bytes())
            self.assertEqual((corpus / suffixed).read_bytes(), second.read_bytes())
        rows = local_data._read_rows(self.appendix / "sources.csv")
        self.assertEqual(
            sorted(r["url"] for r in rows), sorted(["appendix/corpus/paper.md", f"appendix/corpus/{suffixed}"])
        )

    def test_symlink_at_the_destination_is_not_written_through(self) -> None:
        self._write("paper.md", "x\n")
        (self.appendix / "corpus").mkdir(parents=True)
        victim = self.outside / "victim.md"
        self._symlink(self.appendix / "corpus" / "paper.md", victim)
        res = self._intake()
        self.assertFalse(victim.exists())
        self.assertEqual(res["accepted"], [])
        self.assertTrue(self._reasons(res)["paper.md"].startswith("symlink"), res)

    def test_cli_prints_each_skipped_file_with_its_reason(self) -> None:
        self._write("run.sh", "x\n")
        if os.name == "posix":
            self._write("odd\nname.sh", "x\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            local_data.main(["intake", str(self.inbox), "--appendix", str(self.appendix), "--channel", "sources"])
        self.assertRegex(out.getvalue(), r"skipped: run\.sh - extension")
        if os.name == "posix":
            self.assertIn("skipped: odd?name.sh - extension", out.getvalue())

    def _assert_refused(self, folder: Path, appendix: Path, channel: str = "sources") -> str:
        with self.assertRaises(ValueError) as ctx:
            local_data.intake(folder, appendix, channel=channel)
        return str(ctx.exception)

    def test_symlinked_intake_folder_is_refused(self) -> None:
        (self.outside / "secret.md").write_text("SECRET\n", encoding="utf-8")
        link = self.base / "linked-folder"
        self._symlink(link, self.outside, is_dir=True)
        message = self._assert_refused(link, self.appendix)
        self.assertIn("real path", message)
        self.assertFalse(self.appendix.exists())

    def test_folder_under_the_report_root_resolving_outside_is_refused(self) -> None:
        (self.outside / "sources").mkdir()
        (self.outside / "sources" / "secret.md").write_text("SECRET\n", encoding="utf-8")
        self.inbox.rmdir()
        self.inbox.parent.rmdir()
        self._symlink(self.inbox.parent, self.outside, is_dir=True)
        self.assertIn("real path", self._assert_refused(self.inbox, self.appendix))
        self.assertFalse(self.appendix.exists())
        alias = self.base / "alias"  # the same folder, with the report root itself spelled through another link
        self._symlink(alias, self.base / "workspace", is_dir=True)
        self.assertIn("real path", self._assert_refused(alias / "inbox" / "sources", self.appendix))
        self.assertFalse(self.appendix.exists())
        res = local_data.intake(self.outside / "sources", self.appendix, channel="sources")  # the real path works
        self.assertEqual([a["file"] for a in res["accepted"]], ["secret.md"])

    def test_linked_ancestor_outside_the_report_root_is_accepted(self) -> None:
        self._write("paper.md", "x\n")
        alias = self.base / "alias"
        self._symlink(alias, self.base / "workspace", is_dir=True)
        folder = alias / "inbox" / "sources"
        for appendix in (alias / "appendix", self.base / "elsewhere" / "appendix"):
            with self.subTest(appendix=appendix):
                res = local_data.intake(folder, appendix, channel="sources")
                self.assertEqual([a["file"] for a in res["accepted"]], ["paper.md"])

    def test_symlinked_destination_directories_are_refused(self) -> None:
        for channel, sub, name in (("sources", "corpus", "p.md"), ("data", "data", "t.csv")):
            with self.subTest(channel=channel):
                self._write(name, "a\n1\n")
                self.appendix.mkdir(parents=True, exist_ok=True)
                self._symlink(self.appendix / sub, self.outside, is_dir=True)
                self.assertIn(sub, self._assert_refused(self.inbox, self.appendix, channel))
                self.assertEqual(list(self.outside.iterdir()), [])
                self.assertFalse((self.appendix / "sources.csv").exists())
                (self.appendix / sub).unlink()

    def test_symlinked_report_files_and_appendix_are_never_written_through(self) -> None:
        self._write("t.csv", "a\n1\n")
        self.appendix.mkdir(parents=True)
        for name in ("intake.md", "sources.csv", "data_attempts.csv"):
            with self.subTest(name=name):
                victim = self.outside / name
                self._symlink(self.appendix / name, victim)
                self.assertIn(name, self._assert_refused(self.inbox, self.appendix, "data"))
                self.assertFalse(victim.exists())
                self.assertFalse((self.appendix / "data").exists())
                (self.appendix / name).unlink()
        self.appendix.rmdir()
        self._symlink(self.appendix, self.outside, is_dir=True)
        self._assert_refused(self.inbox, self.appendix, "data")
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_symlink_at_the_data_destination_is_rejected_dangling_or_not(self) -> None:
        self._write("t.csv", "a\n1\n")
        self._write("u.csv", "a\n2\n")
        (self.appendix / "data").mkdir(parents=True)
        dangling = self.outside / "dangling.csv"
        same = self.outside / "same.csv"
        same.write_bytes((self.inbox / "u.csv").read_bytes())
        self._symlink(self.appendix / "data" / "t.csv", dangling)
        self._symlink(self.appendix / "data" / "u.csv", same)
        res = self._intake("data")
        self.assertEqual(res["accepted"], [])
        for rel in ("t.csv", "u.csv"):
            self.assertTrue(self._reasons(res)[rel].startswith("symlink"), res)
        self.assertFalse(dangling.exists())
        with self.assertRaisesRegex(ValueError, "symlink"):
            local_data.import_local(
                self.inbox / "t.csv", self.appendix / "data", self.appendix / "sources.csv", "Tier 3", "t"
            )
        self.assertFalse(dangling.exists())

    def test_rerun_with_backslashes_in_names_rewrites_the_section(self) -> None:
        self._write("ok.md", "x\n")
        backslash = chr(92)
        names = [f"a{backslash}d.sh", f"b{backslash}1.sh"] if os.name == "posix" else []
        for name in names:
            self._write(name, "x\n")
        self._intake()
        report = self.appendix / "intake.md"
        # a backslash reaching the section by any route (here the folder's own report line) must survive a re-run
        with mock.patch.object(local_data, "utc_now", return_value=f"C:{backslash}Users{backslash}x"):
            self._intake()
        text = report.read_text(encoding="utf-8")
        self.assertIn(f"C:{backslash}Users{backslash}x", text)
        self.assertEqual(text.count("## Channel: sources"), 1)
        for name in names:
            self.assertIn(name, text)

    def test_reasons_are_one_line_in_report_and_output(self) -> None:
        self._write("t.csv", "a\n1\n")
        nasty = f"boom{chr(10)}- accepted: forged{chr(27)}[2J"
        out = io.StringIO()
        with mock.patch.object(local_data, "csv_columns", side_effect=ValueError(nasty)), contextlib.redirect_stdout(out):
            local_data.main(["intake", str(self.inbox), "--appendix", str(self.appendix), "--channel", "data"])
        expected = "boom?- accepted: forged?[2J"
        self.assertIn(f"skipped: t.csv - {expected}", out.getvalue())
        self.assertNotIn(chr(27), out.getvalue())
        report = (self.appendix / "intake.md").read_text(encoding="utf-8")
        self.assertIn(expected, report)
        self.assertNotIn(chr(27), report)

    def test_too_long_collision_name_rejects_only_that_file(self) -> None:
        name = "n" * 250 + ".md"
        try:
            self._write(f"a/{name}", "first\n")
            self._write(f"b/{name}", "second\n")
        except OSError as exc:
            self.skipTest(f"cannot create long names: {exc}")
        self._write("c/later.md", "third\n")
        res = self._intake()
        self.assertEqual([a["file"] for a in res["accepted"]], [f"a/{name}", "c/later.md"])
        self.assertTrue(self._reasons(res)[f"b/{name}"].startswith("name too long"), res)
        self.assertEqual(self._copied(), sorted([name, "later.md"]))
        self.assertTrue((self.appendix / "intake.md").is_file())


    def test_einval_on_a_very_long_name_is_a_rejection_like_windows_python_39(self) -> None:
        # Windows with Python 3.9 reports an over-long name as plain EINVAL (no winerror, no ENAMETOOLONG).
        name = "n" * 250 + ".md"
        self._write(f"a/{name}", "first\n")
        self._write("c/later.md", "third\n")
        real_copy = shutil.copy2

        def copy(src, dst, *args, **kwargs):  # type: ignore[no-untyped-def]
            if len(Path(dst).name) > 200:
                raise OSError(errno.EINVAL, "Invalid argument")
            return real_copy(src, dst, *args, **kwargs)

        with mock.patch.object(local_data.shutil, "copy2", side_effect=copy):
            res = self._intake()
        self.assertEqual([a["file"] for a in res["accepted"]], ["c/later.md"])
        self.assertTrue(self._reasons(res)[f"a/{name}"].startswith("name too long"), res)

    def test_einval_on_a_short_name_is_not_swallowed(self) -> None:
        self._write("c/later.md", "third\n")
        with mock.patch.object(local_data.shutil, "copy2", side_effect=OSError(errno.EINVAL, "Invalid argument")):
            with self.assertRaises(OSError):
                self._intake()



class TestFetchLib(unittest.TestCase):
    """S5 (redirect header leak, unscrubbed failure reasons, narrow QUERY_SECRET) and S11 (TLS floor)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.appendix = Path(self.tmp.name) / "appendix"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @staticmethod
    def _raising_opener(exc: Exception):  # type: ignore[no-untyped-def]
        def opener(req, timeout=None):  # type: ignore[no-untyped-def]
            raise exc

        return opener

    def _attempts_after_failure(self, exc: Exception) -> tuple[str, list[str]]:
        seen: list[str] = []
        fetch_lib.fetch(
            "T", "src", "https://h.example/x", "x.csv", self.appendix, retries=0,
            opener=self._raising_opener(exc), sleep=lambda _s: None, on_fail=lambda _o, r: seen.append(r),
        )
        return (self.appendix / "data_attempts.csv").read_text(encoding="utf-8"), seen

    @staticmethod
    def _guard() -> "fetch_lib._GuardedRedirects":
        return fetch_lib._GuardedRedirects(block_private=False, allowed_hosts=())

    @staticmethod
    def _request(url: str, headers: dict[str, str]):  # type: ignore[no-untyped-def]
        return urllib.request.Request(url, headers=headers)

    def test_scrub_url_redacts_token_and_secret_params(self) -> None:
        url = (
            "https://api.example.org/v1?q=1&token=T0K&access_token=AT0K&auth-token=AUT&secret=S3C&password=PW1"
            "&passwd=PW2&sig=SG1&signature=SG2&x-api-key=XK1&apikey=AK1&api-key=AK2&Email=a@b.c"
        )
        out = fetch_lib.scrub_url(url)
        for secret in ("T0K", "AT0K", "AUT", "S3C", "PW1", "PW2", "SG1", "SG2", "XK1", "AK1", "AK2", "a@b.c"):
            self.assertNotIn(secret, out)
        self.assertIn("x-api-key=REDACTED", out)
        self.assertIn("q=1", out)
        self.assertEqual(fetch_lib.scrub_url("https://u:pw@h.example/p?token=abc"), "https://h.example/p?token=REDACTED")

    def test_query_secret_is_shared_with_provider_redaction(self) -> None:
        from providers import base

        out = base.redact("GET https://h.example/x?access_token=abc&x-api-key=def", env={})
        self.assertNotIn("abc", out)
        self.assertNotIn("def", out)

    def test_failure_reason_is_scrubbed_in_data_attempts(self) -> None:
        text, seen = self._attempts_after_failure(urllib.error.URLError("https://h/x?token=abc"))
        self.assertNotIn("abc", text)
        self.assertIn("token=REDACTED", text)
        self.assertNotIn("abc", seen[0])

    def test_userinfo_inside_a_free_text_reason_is_stripped(self) -> None:
        text, seen = self._attempts_after_failure(urllib.error.URLError("cannot reach https://u:p@ss@h.example/data now"))
        self.assertNotIn("u:p", text)
        self.assertNotIn("ss@", text)
        self.assertIn("https://h.example/data", text)
        self.assertNotIn("u:p", seen[0])

    def test_userinfo_after_non_letter_scheme_chars_is_stripped(self) -> None:
        for prefix in ("-", "...", "1.", "+", "--proxy=-"):
            out = fetch_lib.scrub_text(f"x {prefix}https://u:p@h.example/ y")
            self.assertNotIn("u:p", out, prefix)
            self.assertIn("h.example/", out, prefix)

    def test_scrub_text_is_linear_on_long_server_text(self) -> None:
        import time

        for text in ("a." * 32768, "a://" * 16384, "a://" + "x:" * 32768, "1." * 32768, "-a" * 32768, "1-" * 32768 + "a"):
            start = time.perf_counter()
            fetch_lib.scrub_text(text)
            self.assertLess(time.perf_counter() - start, 1.0, text[:8])

    def test_refused_and_http_error_reasons_are_scrubbed(self) -> None:
        exc = urllib.error.HTTPError("https://h/x", 404, "Not Found for https://h/x?secret=zzz", {}, None)
        text, _ = self._attempts_after_failure(exc)
        self.assertNotIn("zzz", text)
        text, _ = self._attempts_after_failure(fetch_lib.Refused("redirect to https://a:b@evil.example/ refused"))
        self.assertNotIn("a:b", text)

    def test_cross_origin_redirect_drops_authorization(self) -> None:
        for target in ("https://cdn.example/f", "http://api.example/f", "https://api.example:8443/f"):
            req = self._request(
                "https://api.example/f",
                {"Authorization": "Bearer X", "PROXY-AUTHORIZATION": "Basic Y", "cookie": "s=1", "Accept": "text/csv"},
            )
            new = self._guard().redirect_request(req, None, 302, "Found", {}, target)
            names = {k.lower() for k in new.headers} | {k.lower() for k in new.unredirected_hdrs}
            self.assertNotIn("authorization", names, target)
            self.assertNotIn("proxy-authorization", names, target)
            self.assertNotIn("cookie", names, target)
            self.assertEqual(new.get_header("Accept"), "text/csv")

    def test_same_origin_redirect_keeps_headers(self) -> None:
        req = self._request("https://api.example/f", {"Authorization": "Bearer X", "Cookie": "s=1"})
        new = self._guard().redirect_request(req, None, 301, "Moved", {}, "https://API.example:443/g")
        self.assertEqual(new.get_header("Authorization"), "Bearer X")
        self.assertEqual(new.get_header("Cookie"), "s=1")
        self.assertEqual(new.full_url, "https://API.example:443/g")

    def test_headers_stay_dropped_after_returning_to_the_origin(self) -> None:
        guard = self._guard()
        req = self._request("https://api.example/f", {"Authorization": "Bearer X"})
        hop1 = guard.redirect_request(req, None, 302, "Found", {}, "https://cdn.example/f")
        hop2 = guard.redirect_request(hop1, None, 302, "Found", {}, "https://api.example/f2")
        self.assertIsNone(hop2.get_header("Authorization"))

    def test_redirect_limit(self) -> None:
        guard = self._guard()
        req = self._request("https://api.example/0", {})
        for n in range(1, fetch_lib.MAX_REDIRECTS_DEFAULT + 1):
            req = guard.redirect_request(req, None, 302, "Found", {}, f"https://api.example/{n}")
        with self.assertRaises(fetch_lib.Refused) as cm:
            guard.redirect_request(req, None, 302, "Found", {}, "https://api.example/last")
        self.assertIn("too many redirects", str(cm.exception))

    def test_redirect_chain_through_a_real_opener(self) -> None:
        import email.message
        import urllib.response

        seen: list[tuple[str, set[str]]] = []

        class _Server(urllib.request.BaseHandler):
            handler_order = 100  # ahead of the stock HTTPSHandler: no network

            def __init__(self, plan: dict[str, str]) -> None:
                self.plan = plan

            def https_open(self, req):  # type: ignore[no-untyped-def]
                seen.append((req.full_url, {k.lower() for k, _ in req.header_items()}))
                hdrs = email.message.Message()
                loc = self.plan.get(req.full_url)
                if loc:
                    hdrs["Location"] = loc
                    resp = urllib.response.addinfourl(io.BytesIO(b""), hdrs, req.full_url, 302)
                    resp.msg = "Found"
                    return self.parent.error("https", req, resp, 302, "Found", hdrs)
                resp = urllib.response.addinfourl(io.BytesIO(b"ok"), hdrs, req.full_url, 200)
                resp.msg = "OK"  # read by HTTPErrorProcessor
                return resp

        def opener(plan: dict[str, str]):  # type: ignore[no-untyped-def]
            return urllib.request.build_opener(_Server(plan), self._guard())

        req = self._request("https://a.example/1", {"Authorization": "B", "Cookie": "c"})
        plan = {"https://a.example/1": "/2", "https://a.example/2": "https://b.example/3"}
        with opener(plan).open(req) as resp:
            self.assertEqual(resp.read(), b"ok")
        self.assertIn("authorization", seen[1][1])  # same origin: kept
        self.assertTrue({"authorization", "cookie"}.isdisjoint(seen[2][1]))  # other origin: dropped
        seen.clear()
        loop = {f"https://a.example/{i}": f"/{i + 1}" for i in range(10)}
        with self.assertRaises(fetch_lib.Refused):
            opener(loop).open(self._request("https://a.example/0", {}))
        self.assertEqual(len(seen), fetch_lib.MAX_REDIRECTS_DEFAULT + 1)

    def test_tls_context_minimum_version(self) -> None:
        ctx = fetch_lib._tls_context()
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        pinned = fetch_lib._PinnedHTTPSHandler("93.184.216.34")
        self.assertGreaterEqual(pinned._context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_default_fetch_opener_uses_the_tls_floor(self) -> None:
        captured: list[object] = []

        class _Opener:
            def open(self, req, timeout=None):  # type: ignore[no-untyped-def]
                raise urllib.error.URLError("offline test")

        def fake_build_opener(*handlers):  # type: ignore[no-untyped-def]
            captured.extend(handlers)
            return _Opener()

        with mock.patch.object(fetch_lib.urllib.request, "build_opener", side_effect=fake_build_opener):
            fetch_lib.fetch("T", "src", "https://h.example/x", "x.csv", self.appendix, retries=0, sleep=lambda _s: None)
        https = [h for h in captured if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertTrue(https, captured)
        self.assertGreaterEqual(https[0]._context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(any(isinstance(h, fetch_lib._GuardedRedirects) for h in captured))


class TestPapersInput(unittest.TestCase):
    """S6: arXiv is recognised by hostname, only well-formed arXiv ids reach a URL, and entity declarations are refused."""

    DOI = "10.1234/s6.work"
    DOCTYPE = (b'<?xml version="1.0"?>\n<!DOCTYPE article PUBLIC "-//NLM//DTD JATS (Z39.96) Journal Archiving DTD v1.2//EN" '
               b'"JATS-archivearticle1.dtd">\n<article><body/></article>')
    ENTITY = b'<?xml version="1.0"?>\n<!DOCTYPE article [<!ENTITY a "b">]>\n<article>&a;</article>'

    def _run_fulltext(self, record: dict[str, str], bodies: dict[str, bytes] | None = None, **env: str):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        appendix = Path(tmp.name) / "appendix"
        appendix.mkdir()
        rec = base.empty_record()
        rec.update({"doi": self.DOI, "is_oa": "true", **record})
        papers._write_atomic(appendix / "papers.csv", papers.PAPER_COLS, [rec])
        ctx = base.Context(appendix, env=dict(env))
        tried: list[tuple[str, str]] = []

        def fake_download(provider: str, url: str, filename: str, **_kw: object) -> Path:
            tried.append((provider, url))
            body = (bodies or {}).get(url)
            if body is None:
                raise base.NotFound("not found")
            dest = appendix / "data" / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
            fetch_lib._log_download(appendix / "download_log.csv", {"file": filename, "url": url, "bytes": len(body)})
            return dest

        with mock.patch.object(ctx, "download", fake_download):
            path = papers.fulltext(ctx, rec)
        return appendix, path, tried

    def test_is_arxiv_host(self) -> None:
        for url in ("https://arxiv.org/pdf/2401.08922", "http://export.arxiv.org/abs/cs/0307062",
                    "HTTPS://ArXiv.org/abs/2401.08922", "arxiv.org/abs/2401.08922"):
            self.assertTrue(base.is_arxiv_host(url), url)
        for url in ("https://evil.example/arxiv.org/x.pdf", "https://notarxiv.org/pdf/1", "https://arxiv.org.evil.example/x",
                    "https://arxiv.org@evil.example/x", "https://evil.example/?u=https://arxiv.org/abs/2401.08922",
                    "evil.example/arxiv.org/abs/2401.08922", "https://[arxiv.org/x", ""):
            self.assertFalse(base.is_arxiv_host(url), url)

    def test_wellformed_ids_still_resolve(self) -> None:
        cases = {
            "arxiv:2401.08922v2": "2401.08922",
            "arxiv:0806.3020": "0806.3020",
            "10.48550/arXiv.math.GT/0309136": "math.gt/0309136",
            "10.48550/arxiv.cond-mat/0407717": "cond-mat/0407717",
            "arxiv.org/abs/2401.08922": "2401.08922",
            "https://arxiv.org/pdf/cond-mat/0012164v3.pdf": "cond-mat/0012164",
            "http://export.arxiv.org/abs/quant-ph/0501161v1/": "quant-ph/0501161",
            "https://arxiv.org/html/2401.08922v1?x=1": "2401.08922",
        }
        for text, wanted in cases.items():
            self.assertEqual(base.arxiv_id_from_doi(text), wanted, text)

    def test_malformed_ids_and_foreign_hosts_give_no_arxiv_id(self) -> None:
        for text in ("arxiv:../../etc", "arxiv:2401.08922/../../x", "10.48550/arxiv.../../etc", "arxiv:1234",
                     "https://arxiv.org/abs/../../etc", "https://arxiv.org/pdf/2401.08922%2F..%2Fx",
                     "https://evil.example/arxiv.org/abs/2401.08922", "https://notarxiv.org/abs/2401.08922",
                     "https://arxiv.org.evil.example/abs/2401.08922"):
            self.assertIsNone(base.arxiv_id_from_doi(text), text)

    def test_key_from_url_requires_an_arxiv_host(self) -> None:
        self.assertEqual(base.key_from_url("arxiv.org/abs/2401.08922v1"), "arxiv:2401.08922")
        for url in ("https://evil.example/arxiv.org/abs/2401.08922", "https://notarxiv.org/abs/2401.08922"):
            self.assertIsNone(base.key_from_url(url), url)

    def test_www_arxiv_org_is_arxiv_and_its_lookalike_is_not(self) -> None:
        url = "https://www.arxiv.org/abs/2401.08922"
        self.assertEqual(base.arxiv_id_from_doi(url), "2401.08922")
        self.assertEqual(base.key_from_url(url), "arxiv:2401.08922")
        lookalike = "https://www.arxiv.org.evil.example/abs/2401.08922"
        self.assertIsNone(base.arxiv_id_from_doi(lookalike))
        self.assertIsNone(base.key_from_url(lookalike))

    def test_a_malformed_id_yields_no_arxiv_pdf_url(self) -> None:
        _, _, tried = self._run_fulltext({"alt_ids": "arxiv:../../etc", "oa_url": "https://arxiv.org/abs/../../etc"})
        self.assertEqual(tried, [])

    def test_a_malformed_id_is_not_looked_up(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = base.Context(Path(tmp.name), env={})
        with mock.patch.object(ctx, "get", side_effect=AssertionError("no request expected")):
            self.assertIsNone(papers.lookup(ctx, "arxiv:../../etc"))

    def test_only_arxiv_hosts_and_the_configured_base_count_as_arxiv(self) -> None:
        urls = {
            "https://evil.example/arxiv.org/x.pdf": "publisher",
            "https://export.arxiv.org.evil.example/x.pdf": "publisher",
            "http://mirror.test/ax-evil/x.pdf": "publisher",
            "http://mirror.test/ax/x.pdf": "arxiv",
            "https://arxiv.org/ftp/x.pdf": "arxiv",
        }
        _, _, tried = self._run_fulltext({"oa_urls": ";".join(urls)}, HEURISMA_ARXIV_URL="http://mirror.test/ax/")
        self.assertEqual({url: provider for provider, url in tried}, urls)

    def test_default_base_lookalike_is_not_arxiv(self) -> None:
        url = "https://export.arxiv.org.evil/x.pdf"
        _, _, tried = self._run_fulltext({"oa_url": url})
        self.assertEqual(tried, [("publisher", url)])

    def test_xml_ok(self) -> None:
        self.assertTrue(papers._xml_ok(self.DOCTYPE))
        self.assertFalse(papers._xml_ok(self.ENTITY))
        self.assertFalse(papers._xml_ok(b'<article><!entity a "b"></article>'))
        self.assertFalse(papers._xml_ok(self.ENTITY.decode("ascii").encode("utf-16")))

    def _europepmc(self, body: bytes):
        url = "http://epmc.test/PMC1/fullTextXML"
        return self._run_fulltext({"pmcid": "PMC1"}, {url: body}, HEURISMA_EUROPEPMC_URL="http://epmc.test")

    def test_jats_with_a_doctype_is_saved(self) -> None:
        appendix, path, _ = self._europepmc(self.DOCTYPE)
        assert path is not None
        self.assertEqual(path.read_bytes(), self.DOCTYPE)
        self.assertTrue(papers.read_papers(appendix)[0]["fulltext_file"])

    def test_xml_with_an_entity_is_refused_without_a_trace(self) -> None:
        appendix, path, _ = self._europepmc(self.ENTITY)
        self.assertIsNone(path)
        self.assertEqual([p for p in (appendix / "data").rglob("*") if p.is_file()], [])
        row = papers.read_papers(appendix)[0]
        self.assertEqual((row["fulltext_file"], row["fulltext_sha256"]), ("", ""))
        self.assertEqual(papers._read(appendix / "download_log.csv"), [])
        attempt = papers._read(appendix / "data_attempts.csv")[-1]
        self.assertIn("ENTITY", attempt["failure_reason"])


class TestCsvAndTemp(unittest.TestCase):
    """S7 (spreadsheet formulas and bidi characters in appended CSV rows) and S8 (predictable temporary files)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.appendix = self.root / "appendix"
        (self.appendix / "data").mkdir(parents=True)
        self.attempts = self.appendix / "data_attempts.csv"
        self.sources = self.appendix / "sources.csv"

    def _plant(self, link: Path) -> Path:
        """A symlink at ``link`` pointing to a victim file that must stay unchanged."""
        victim = self.root / "victim.txt"
        victim.write_bytes(b"keep")
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(victim, link)
        except (OSError, AttributeError, NotImplementedError) as exc:
            self.skipTest(f"cannot create symlinks: {exc}")
        return victim

    def test_cell_neutralizer(self) -> None:
        for raw in ("=HYPERLINK(1)", "+cmd", "-1+1", "@SUM(A1)", "  =1+1"):
            self.assertEqual(textsafe.safe_cell(raw), "'" + raw, raw)
        self.assertEqual(textsafe.safe_cell("\tx"), "'x")
        self.assertEqual(textsafe.safe_cell("\rx"), "'x")
        self.assertEqual(textsafe.safe_cell(chr(0x202E) + "=1"), "'=1")
        self.assertEqual(textsafe.safe_cell("a" + chr(0x2066) + "b" + chr(0) + "c" + chr(0x84) + "d" + chr(0x7F)), "abcd")
        self.assertEqual(textsafe.safe_cell("line one\r\nline two\tend"), "line one  line two end")
        self.assertEqual(textsafe.safe_cell("x" * 5000), "x" * 5000)

    def test_cell_neutralizer_leaves_legitimate_values_alone(self) -> None:
        for raw in (
            "", "-", "--", "-5", "+3.5", "-1,234.50", "-1.2e-5", "-12%", "-.5", "2026-11-29", "2026-11-29T10:00:00Z",
            "https://doi.org/10.1/a-b?x=1&y=@2", "10.1000/xyz", "appendix/data/x.csv", "file:///tmp/a%20b.csv",
            "'=already", "Tier 1", "GET https://h.example/x", "local:appendix/data/x.csv sha256:ab", "Serie  doble",
        ):
            self.assertEqual(textsafe.safe_cell(raw), raw)
        self.assertEqual(textsafe.safe_cell(12), 12)
        self.assertIsNone(textsafe.safe_cell(None))
        self.assertEqual(textsafe.plain_cell("'-gdp"), "-gdp")
        self.assertEqual(textsafe.plain_cell("'quoted'"), "'quoted'")

    def test_append_attempt_neutralizes_new_rows_only(self) -> None:
        old = ",".join(local_data.ATTEMPT_COLS) + "\n=old,s,q,error,r,,2000-01-01T00:00:00Z\n"
        self.attempts.write_text(old, encoding="utf-8")
        local_data.append_attempt(
            self.attempts, "t", "s" + chr(0x202E) + "x", "q", "error", failure_reason="=HYPERLINK(1)", fallback="-"
        )
        self.assertTrue(self.attempts.read_text(encoding="utf-8").startswith(old))
        row = local_data._read_rows(self.attempts)[-1]
        self.assertEqual(row["failure_reason"], "'=HYPERLINK(1)")
        self.assertEqual(row["source_tried"], "sx")
        self.assertEqual(row["fallback_used"], "-")

    def test_formula_named_download_still_matches(self) -> None:
        opener = lambda req, timeout=None: io.BytesIO(req.full_url.encode("ascii"))  # noqa: E731
        for name in ("-flows.csv", "=sum.csv", "@x.csv"):
            path = fetch_lib.fetch("T", "src", "https://h.example/" + name[1:], name, self.appendix, opener=opener)
            assert path is not None
            logged = local_data._read_rows(self.appendix / "download_log.csv")[-1]["file"]
            self.assertEqual(logged, "./" + name)
            row = local_data.register_local(path, self.sources, "Tier 3", name, from_download=True)
            self.assertEqual(row["url"], "https://h.example/" + name[1:])
            self.assertEqual(
                local_data._resolve_source_local_file(row["url"], self.sources, report_dir=self.root), path
            )
        paths, _ = provenance._registered_data_files(self.root, self.appendix, [])
        self.assertEqual(paths, {"-flows.csv", "=sum.csv", "@x.csv"})

    def test_log_download_neutralizes_the_url(self) -> None:
        log = self.appendix / "download_log.csv"
        fetch_lib._log_download(
            log, {"file": "x.csv", "url": "=1" + chr(0x202E), "retrieved_utc": "-", "bytes": 3, "sha256": "ab"}
        )
        row = local_data._read_rows(log)[0]
        self.assertEqual((row["file"], row["url"], row["retrieved_utc"], row["bytes"]), ("x.csv", "'=1", "-", "3"))

    def test_registered_file_with_a_formula_name_resolves(self) -> None:
        data = self.root / "-x.csv"
        data.write_text("a\n1\n", encoding="utf-8")
        row = local_data.register_local(data, self.sources, "Tier 3", "=evil", relative_to=self.root)
        stored = local_data._read_rows(self.sources)[0]
        self.assertEqual(stored["url"], "./-x.csv")
        self.assertEqual(row["url"], stored["url"])
        self.assertTrue(stored["source_title"].startswith("'=evil (local file"))
        self.assertEqual(local_data._resolve_source_local_file(stored["url"], self.sources, report_dir=self.root), data)
        again = local_data.register_local(data, self.sources, "Tier 3", "=evil", relative_to=self.root)
        self.assertEqual(again["claim_id"], stored["claim_id"])
        self.assertEqual(len(local_data._read_rows(self.sources)), 1)

    def test_validator_matches_a_prefixed_target_to_its_older_row(self) -> None:
        old = ",".join(local_data.ATTEMPT_COLS) + "\n-gdp flows,s,q,error,r,,2000-01-01T00:00:00Z\n"
        self.attempts.write_text(old, encoding="utf-8")
        local_data.run_start(self.appendix)
        local_data.append_attempt(self.attempts, "-gdp flows", "s", "q", "error", failure_reason="r")
        errors, warnings = validate_report.validate_report_full(
            "# Report\n\n## 1. Executive Summary\nShort.\n", level=2, report_dir=self.root
        )
        self.assertEqual([m for m in errors + warnings if "inherited from an earlier run" in m], [])

    def test_write_atomic_ignores_a_planted_part_symlink(self) -> None:
        dest = self.appendix / "data" / "x.bin"
        victim = self._plant(dest.with_name("x.bin.part"))
        fetch_lib.write_atomic(dest, b"new")
        self.assertEqual((dest.read_bytes(), victim.read_bytes()), (b"new", b"keep"))
        self.assertFalse(dest.is_symlink())
        if os.name == "posix":
            self.assertEqual(dest.stat().st_mode & 0o777, 0o644)

    def test_write_atomic_cleans_up_on_failure_and_accepts_long_names(self) -> None:
        dest = self.appendix / "data" / ("n" * 230)
        with mock.patch("os.replace", side_effect=PermissionError("busy")):
            with self.assertRaises(PermissionError):
                fetch_lib.write_atomic(dest, b"new")
        self.assertEqual(list(dest.parent.iterdir()), [])
        fetch_lib.write_atomic(dest, b"new")
        self.assertEqual(list(dest.parent.iterdir()), [dest])

    def test_fetch_and_store_ignore_planted_part_symlinks(self) -> None:
        victim = self._plant(self.appendix / "data" / "x.csv.part")
        opener = lambda req, timeout=None: io.BytesIO(b"new")  # noqa: E731
        path = fetch_lib.fetch("T", "src", "https://h.example/x", "x.csv", self.appendix, opener=opener)
        assert path is not None
        self.assertEqual((path.read_bytes(), victim.read_bytes()), (b"new", b"keep"))
        digest = hashlib.sha256(b"raw").hexdigest()
        raw = self.appendix / "data" / "papers" / "raw"
        raw.mkdir(parents=True)
        os.symlink(victim, raw / f"imp-{digest[:12]}.json.part")
        stored = self.root / papers.Context(self.appendix).store("imp", b"raw", "json", "import:x")
        self.assertEqual((stored.read_bytes(), victim.read_bytes()), (b"raw", b"keep"))

    def test_formal_csv_writes_ignore_planted_tmp_symlinks(self) -> None:
        registry = self.appendix / "formal_proofs.csv"
        victim = self._plant(self.appendix / "formal_proofs.csv.tmp")
        os.symlink(victim, self.appendix / "sources.csv.tmp")
        formal_math._upsert_formal_proofs_csv(registry, {"slug": "s", "proof_id": ""})
        self.assertIn("F1", registry.read_text(encoding="utf-8"))
        proj = self.appendix / "formal" / "s"
        proj.mkdir(parents=True)
        digests = {}
        for key, name in (("solution_sha256", "Solution.lean"), ("challenge_sha256", "Challenge.lean")):
            (proj / name).write_bytes(b"-- x\n")
            digests[key] = hashlib.sha256(b"-- x\n").hexdigest()
        (proj / "verify.json").write_text(json.dumps({"status": "kernel-verified", **digests}), encoding="utf-8")
        formal_math.register_formal_source(self.appendix, "s", sources_csv=self.sources, claim_id="F1")
        self.assertEqual(local_data._read_rows(self.sources)[0]["claim_id"], "F1")
        self.assertEqual(victim.read_bytes(), b"keep")


class TestHtmlHardening(unittest.TestCase):
    """S9: report.html carries a CSP and no-referrer, redacts Windows home paths and filters reference links."""

    REPORT = "# Report\n\n## 1. Executive Summary\nShort summary [@C1].\n"
    CSP = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; '
        'img-src \'self\' data:; base-uri \'none\'; form-action \'none\'" />'
    )

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.appendix = Path(tmp.name) / "appendix"
        self.appendix.mkdir()

    def _render_reference(self, url: str) -> str:
        (self.appendix / "sources.csv").write_text(
            f"claim_id,source_title,url\nC1,A source,{url}\n", encoding="utf-8"
        )
        rendered = render_report.render_html(self.REPORT, appendix_dir=self.appendix)
        return rendered.split('<section class="references">', 1)[1].split("</section>", 1)[0]

    def test_head_carries_csp_and_no_referrer_before_any_content(self) -> None:
        head = render_report.render_html(self.REPORT).split("</head>", 1)[0]
        self.assertIn(self.CSP, head)
        self.assertIn('<meta name="referrer" content="no-referrer" />', head)
        self.assertLess(head.index(self.CSP), head.index("<style>"))

    def test_windows_home_paths_are_redacted_in_the_embedded_appendix(self) -> None:
        for path in ("C:/Users/bob/x.py", "d:/Users/bob/x.py", "C:\\Users\\bob\\x.py"):
            with self.subTest(path=path):
                (self.appendix / "output.txt").write_text(f"saved to {path} ok\n", encoding="utf-8")
                rendered = render_report.render_html(self.REPORT, appendix_dir=self.appendix)
                self.assertIn("saved to [path] ok", rendered)
                self.assertNotIn("bob", rendered)

    def test_reference_url_with_control_character_is_plain_text(self) -> None:
        for bad in (chr(1), chr(127), chr(0x200B)):
            with self.subTest(code=ord(bad)):
                refs = self._render_reference(f"https://example.org/a{bad}b")
                self.assertNotIn("<a ", refs)
                self.assertIn("<code>https://example.org/a", refs)

    def test_reference_link_goes_through_the_url_filter(self) -> None:
        with mock.patch.object(render_report, "_is_safe_url", return_value=False):
            refs = self._render_reference("https://example.org/paper")
        self.assertNotIn("<a ", refs)

    def test_reference_link_carries_rel(self) -> None:
        refs = self._render_reference("https://example.org/paper?a=1&b=2")
        escaped = "https://example.org/paper?a=1&amp;b=2"
        self.assertIn(f'<a href="{escaped}" rel="noopener noreferrer">{escaped}</a>', refs)


class TestSandboxArgs(unittest.TestCase):
    """S12a: landrun reads only system and toolchain directories; S10: the CI workflow is pinned."""

    SYSTEM = ("/usr", "/lib", "/lib64", "/bin", "/etc", "/dev")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.home = self.ws / "home"
        self.work = self.ws / "work" / "proj"
        for d in (self.home, self.work):
            d.mkdir(parents=True)

    def _toolchain(self, root: Path) -> Path:
        (root / "lib" / "lean").mkdir(parents=True)
        (root / "bin").mkdir()
        lake = root / "bin" / "lake"
        lake.write_text("", encoding="utf-8")
        return lake

    def _args(self, lake: Path, **env: str) -> tuple[list[str], list[str]]:
        args = formal_math.landrun_args(
            self.work, str(self.work.parent), lake, env=dict({"HOME": str(self.home)}, **env)
        )
        flags, paths = args[0::2], args[1::2]
        self.assertLessEqual(set(flags), {"--ro", "--rw"}, args)
        self.assertIn("--rw", flags, args)
        self.assertEqual(len(flags), len(paths), args)
        ro = [p for f, p in zip(flags, paths) if f == "--ro"]
        rw = [p for f, p in zip(flags, paths) if f == "--rw"]
        self.assertEqual(rw, [str(self.work), str(self.work.parent)])
        return ro, rw

    def test_landrun_args_do_not_mount_root_read_only(self) -> None:
        elan = self.home / ".elan"
        lake = self._toolchain(elan)
        ro, _ = self._args(lake)
        self.assertNotIn("/", ro)
        self.assertNotIn(str(self.home), ro)
        self.assertIn(str(elan), ro)
        self.assertIn(str(lake.parent), ro)
        for path in self.SYSTEM:
            self.assertEqual(path in ro, os.path.exists(path), path)

    def test_only_existing_paths_and_elan_home_override(self) -> None:
        lake = self._toolchain(self.ws / "tc")
        custom = self.ws / "custom-elan"
        custom.mkdir()
        (self.home / ".elan").mkdir()
        ro, _ = self._args(lake, ELAN_HOME=str(custom), LAKE_HOME=str(self.ws / "absent"))
        self.assertIn(str(custom), ro)
        self.assertNotIn(str(self.home / ".elan"), ro)
        ro, _ = self._args(lake, ELAN_HOME=str(self.ws / "absent-elan"))
        for path in ro:
            self.assertTrue(os.path.exists(path), path)
        self.assertEqual(len(ro), len(set(ro)), ro)

    def test_symlinked_lake_grants_the_real_toolchain_root(self) -> None:
        real = self._toolchain(self.ws / "opt" / "lean-4")
        link_dir = self.ws / "links"
        link_dir.mkdir()
        link = link_dir / "lake"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        ro, _ = self._args(link)
        self.assertIn(str(link_dir), ro)
        self.assertIn(str(real.parent), ro)
        self.assertIn(str(real.parent.parent), ro)  # lake needs ../lib/lean beside bin/
        self.assertNotIn(str(self.ws / "opt"), ro)

    def test_root_home_and_home_ancestors_are_never_granted(self) -> None:
        (self.home / "lib" / "lean").mkdir(parents=True)
        for lake in (self.home / "lake", self.home / "bin" / "lake", self.ws / "lake", Path(self.ws.anchor) / "lake"):
            with self.subTest(lake=str(lake)):
                ro, _ = self._args(lake, ELAN_HOME=str(self.home), LAKE_HOME=self.ws.anchor)
                for broad in (self.ws.anchor, str(self.home), str(self.ws), str(self.ws.parent)):
                    self.assertNotIn(broad, ro)

    def test_build_replay_and_comparator_share_the_narrow_sandbox(self) -> None:
        app = self.ws / "appendix"
        formal_math.init_project(app, "sandboxed")
        lake, lean = _make_replay_toolchain(self.ws / "bin")
        comp = _write_exe(self.ws / "comp-bin", "comparator", "print('OK')\n")
        log = self.ws / "landrun.log"
        landrun = _write_exe(
            self.ws / "bin",
            "landrun",
            "import subprocess, sys\n"
            "args = sys.argv[1:]\n"
            "i = 0\n"
            "while i < len(args) and args[i] in ('--ro', '--rw'):\n"
            "    i += 2\n"
            f"with open({str(log)!r}, 'a', encoding='utf-8') as fh:\n"
            "    fh.write('\\t'.join(args[:i]) + '\\n')\n"
            "sys.exit(subprocess.run(args[i:]).returncode)\n",
        )
        env = {
            "PATH": str(self.ws / "bin"), "HOME": str(self.home), "HEURISMA_LAKE": str(lake),
            "HEURISMA_LEAN": str(lean), "HEURISMA_LANDRUN": str(landrun), "HEURISMA_COMPARATOR": str(comp),
        }
        res = formal_math.check_project(app, "sandboxed", env=env)
        self.assertEqual(res["status"], "comparator-verified", res)
        calls = [line.split("\t") for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(calls), 3, calls)  # build, kernel replay, comparator
        for call in calls:
            self.assertEqual(call, calls[0])
            ro = [call[i + 1] for i in range(0, len(call), 2) if call[i] == "--ro"]
            self.assertNotIn("/", ro)
            self.assertIn(str(lake.parent), ro)
            self.assertIn(str(comp.parent), ro)

    def test_workflow_is_read_only_and_pinned(self) -> None:
        text = (REPO_ROOT / ".github" / "workflows" / "validate-skill.yml").read_text(encoding="utf-8")
        self.assertIn("\npermissions:\n  contents: read\n", text.split("\njobs:\n", 1)[0])
        self.assertEqual(text.count("permissions:"), 1)
        uses = re.findall(r"uses:\s*(.+)", text)
        self.assertEqual(len(uses), 4, uses)
        for ref in uses:
            self.assertRegex(ref, r"^actions/[a-z-]+@[0-9a-f]{40} # v\d+$")
        self.assertRegex(text, r"pip install ruff==\d+\.\d+\.\d+ mypy==\d+\.\d+\.\d+\n")


class TestFinalFixes(unittest.TestCase):
    """Final wave: userinfo in connector logs, prefixed secret names, write-through refusal, XML scan cost."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.appendix = self.root / "appendix"
        self.appendix.mkdir()
        self.victim = self.root / "victim.txt"
        self.victim.write_text("ORIGINAL\n", encoding="utf-8")

    def _symlink(self, link: Path, target: Path) -> None:
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks are not available on this platform")
        try:
            os.symlink(target, link)
        except OSError as exc:  # Windows without the symlink privilege
            self.skipTest(f"cannot create symlinks: {exc}")

    # F1
    def test_redact_strips_userinfo_of_any_scheme_and_case(self) -> None:
        for url in ("HTTPS://user:SECRETPW@127.0.0.1/x.pdf", "ftp://user:SECRETPW@host.invalid/x.pdf",
                    "https://user:SECRET@PW@host.invalid/x.pdf"):
            out = base.redact(f"GET {url} failed", env={})
            self.assertNotIn("SECRET", out, url)
            self.assertNotIn("PW@", out, url)

    def test_connector_download_never_logs_a_password(self) -> None:
        ctx = base.Context(self.appendix, env={})
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HEURISMA_OFFLINE", None)
            for url in ("HTTPS://user:SECRETPW@127.0.0.1/x.pdf", "ftp://user:SECRETPW@host.invalid/x.pdf"):
                with self.assertRaises(base.ProviderUnavailable):
                    ctx.download("publisher", url, "x.pdf")
        text = (self.appendix / "data_attempts.csv").read_text(encoding="utf-8")
        self.assertEqual(text.count("x.pdf"), 2)
        self.assertNotIn("SECRETPW", text)

    def test_redact_userinfo_is_linear(self) -> None:
        import time
        for hostile in ("a://" + "@" * 65536, "http://" * 9000, "a" * 65536 + "://"):
            start = time.perf_counter()
            base.redact(hostile, env={})
            self.assertLess(time.perf_counter() - start, 1.0)

    # F2
    def test_prefixed_secret_names_are_redacted(self) -> None:
        url = ("https://h.example/x?client_secret=S1&refresh_token=S2&id_token=S3&private_token=S4"
               "&x-api-key=S5&api_key=S6&access_token=S7&mailto=S8&pageToken=P1&page=2")
        out = fetch_lib.scrub_url(url)
        for secret in ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"):
            self.assertNotIn(f"={secret}", out, secret)
        for name in ("client_secret", "refresh_token", "id_token", "private_token", "x-api-key"):
            self.assertIn(f"{name}=REDACTED", out)
        self.assertIn("pageToken=REDACTED", out)
        self.assertIn("page=2", out)
        # a cursor named ``*_token`` is treated as a credential: losing a pagination cursor from a log is the safe side
        self.assertIn("next_page_token=REDACTED", fetch_lib.scrub_url("https://h.example/?next_page_token=N"))

    def test_query_secret_is_linear_on_hostile_input(self) -> None:
        import time
        for hostile in ("a_" * 32768, "a-" * 32768, "_" * 65536, "a" * 65536, "a_token" * 9000, "token_" * 10000):
            start = time.perf_counter()
            fetch_lib.scrub_text(hostile)
            self.assertLess(time.perf_counter() - start, 1.0, hostile[:8])

    # F3
    def test_renderer_refuses_a_symlinked_output(self) -> None:
        report = self.root / "report.md"
        report.write_text("# Report\n\n## 1. Executive Summary\nShort.\n", encoding="utf-8")
        out = self.root / "report.html"
        self._symlink(out, self.victim)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = render_report.main([str(report), "--out", str(out)])
        self.assertNotEqual(code, 0)
        self.assertIn("symlink", err.getvalue())
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "ORIGINAL\n")

    def test_csv_appends_refuse_a_symlinked_file(self) -> None:
        attempts = self.appendix / "data_attempts.csv"
        self._symlink(attempts, self.victim)
        with self.assertRaisesRegex(ValueError, "symlink"):
            local_data.append_attempt(attempts, "T", "src", "GET x", "error")
        log = self.appendix / "download_log.csv"
        self._symlink(log, self.victim)
        with self.assertRaisesRegex(ValueError, "symlink"):
            fetch_lib._log_download(log, {"file": "x.csv", "url": "u", "retrieved_utc": "", "bytes": 1, "sha256": ""})
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "ORIGINAL\n")

    def test_fetch_fails_cleanly_before_any_request_on_a_symlinked_log(self) -> None:
        def opener(*_a: object, **_k: object) -> object:
            raise AssertionError("no request expected")

        for name in ("download_log.csv", "data_attempts.csv"):
            link = self.appendix / name
            self._symlink(link, self.victim)
            with self.assertRaisesRegex(ValueError, f"symlink.*{name}|{name}.*symlink"):
                fetch_lib.fetch("T", "src", "https://h.example/x", "x.csv", self.appendix, opener=opener)
            link.unlink()
        self.assertFalse((self.appendix / "data" / "x.csv").exists())
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "ORIGINAL\n")

    # F4
    def test_xml_scan_decodes_utf8_only_without_nul_bytes(self) -> None:
        calls: list[str] = []

        class Spy(bytes):
            def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str:
                calls.append(encoding)
                return super().decode(encoding, errors)

        self.assertFalse(local_data._xml_has_forbidden_decl(Spy(b"<a>" + b"x" * 1000 + b"</a>")))
        self.assertEqual(calls, ["utf-8"])
        self.assertTrue(local_data._xml_has_forbidden_decl(Spy(b'<!doctype a [<!ENTITY e "x">]><a/>')))
        decl = '<!DOCTYPE a [<!ENTITY e "x">]><a/>'
        for enc in ("utf-16", "utf-16-le", "utf-16-be", "utf-32"):
            self.assertTrue(local_data._xml_has_forbidden_decl(decl.encode(enc)), enc)

    # N1, F3, N2 (v0.11.3 security re-review follow-ups)
    def test_redact_url_password_with_question_and_hash(self) -> None:
        self.assertEqual(
            base.redact("https://alice:p?w#1@api.example.org/v1", env={}),
            "https://api.example.org/v1",
        )
        preserved = base.redact("https://api.example.org?contact=alice@example.org", env={})
        self.assertIn("api.example.org", preserved)
        self.assertEqual(preserved, "https://api.example.org?contact=alice@example.org")
        with_colon = base.redact("https://api.example.org?time=12:00&contact=alice@example.org", env={})
        self.assertEqual(with_colon, "https://api.example.org?time=12:00&contact=alice@example.org")

    def test_context_store_refuses_symlink_log_before_writing_raw(self) -> None:
        self._symlink(self.appendix / "download_log.csv", self.victim)
        ctx = base.Context(self.appendix, env={})
        with self.assertRaisesRegex(ValueError, "symlink"):
            ctx.store("openalex", b"{}", "json", "https://x")
        raw_dir = self.appendix / "data" / "papers" / "raw"
        self.assertEqual(list(raw_dir.rglob("*")) if raw_dir.exists() else [], [])
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "ORIGINAL\n")

    def test_papers_and_formal_cli_catch_symlink_valueerror(self) -> None:
        self._symlink(self.appendix / "data_attempts.csv", self.victim)
        with mock.patch.dict(os.environ, {"HEURISMA_OFFLINE": "1"}):
            p_err, p_out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(p_err), contextlib.redirect_stdout(p_out):
                p_code = papers.main(["lookup", "10.1000/x", "--appendix", str(self.appendix)])
        self.assertEqual(p_code, 1)
        self.assertIn("Error:", p_err.getvalue())
        self.assertIn("symlink", p_err.getvalue())

        f_err, f_out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(f_err), contextlib.redirect_stdout(f_out):
            f_code = formal_math.main(["fetch-ref", "o/r", "--appendix", str(self.appendix)])
        self.assertEqual(f_code, 1)
        self.assertIn("Error:", f_err.getvalue())
        self.assertIn("symlink", f_err.getvalue())
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "ORIGINAL\n")


if __name__ == "__main__":
    unittest.main()
