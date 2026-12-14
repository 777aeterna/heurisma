"""Tests for Heurisma v0.12.0 core hardening fixes (Task 1: unified symlink & junction confinement)."""

from __future__ import annotations

import contextlib
import csv
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from checks import codes, common, conjecture, formal, gates, html as html_checks, numeric, papers, prereg, provenance  # noqa: E402
import contracts  # noqa: E402
import fetch_lib  # noqa: E402
import formal_math  # noqa: E402
import local_data  # noqa: E402
import mutations as M  # noqa: E402
from providers import base as provider_base  # noqa: E402
import qa_checks  # noqa: E402
import render_report  # noqa: E402
import validate_report  # noqa: E402


def _make_symlink(test: unittest.TestCase, link: Path, target: Path, *, is_dir: bool = False) -> None:
    if not hasattr(os, "symlink"):
        test.skipTest("symlinks are not available on this platform")
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except OSError as exc:
        test.skipTest(f"cannot create symlinks: {exc}")


class TestConfinementPrimitives(unittest.TestCase):
    """Task 1: checks.common.is_confined and assert_confined across symlinks, junctions, and macOS temp aliases."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.outside = self.base / "outside"
        self.outside.mkdir()
        self.root = self.base / "study"
        (self.root / "appendix" / "data").mkdir(parents=True)
        (self.root / "appendix" / "sources.csv").write_text("claim_id\nC1\n", encoding="utf-8")
        (self.outside / "secret.csv").write_text("SECRET_OUTSIDE_DATA\n", encoding="utf-8")

    def test_regular_paths_and_root_itself_are_confined(self) -> None:
        src = self.root / "appendix" / "sources.csv"
        self.assertTrue(common.is_confined(src, self.root))
        self.assertEqual(common.assert_confined(src, self.root, "appendix/sources.csv"), src.resolve())
        self.assertTrue(common.is_confined(self.root, self.root))
        self.assertEqual(common.assert_confined(self.root, self.root), self.root.resolve())
        missing = self.root / "appendix" / "not_yet_created.json"
        self.assertTrue(common.is_confined(missing, self.root))

    def test_symlinked_file_and_nested_dir_and_root_are_rejected(self) -> None:
        linked_file = self.root / "appendix" / "leak.csv"
        _make_symlink(self, linked_file, self.outside / "secret.csv")
        self.assertFalse(common.is_confined(linked_file, self.root))
        with self.assertRaises(ValueError):
            common.assert_confined(linked_file, self.root, "appendix/leak.csv")

        internal_link = self.root / "appendix" / "internal.csv"
        _make_symlink(self, internal_link, self.root / "appendix" / "sources.csv")
        self.assertFalse(common.is_confined(internal_link, self.root))
        with self.assertRaises(ValueError):
            common.assert_confined(internal_link, self.root, "appendix/internal.csv")

        linked_dir = self.root / "appendix" / "linked_data"
        _make_symlink(self, linked_dir, self.outside, is_dir=True)
        self.assertFalse(common.is_confined(linked_dir, self.root))
        self.assertFalse(common.is_confined(linked_dir / "secret.csv", self.root))
        self.assertFalse(common.is_confined(linked_dir / ".." / "sources.csv", self.root))
        with self.assertRaises(ValueError):
            common.assert_confined(linked_dir / "secret.csv", self.root, "appendix/linked_data/secret.csv")

        self.assertFalse(common.is_confined(self.root / ".." / "outside" / "secret.csv", self.root))
        self.assertFalse(common.is_confined(self.root / "appendix" / ".." / ".." / "outside" / "secret.csv", self.root))

        linked_root = self.base / "linked_study"
        _make_symlink(self, linked_root, self.root, is_dir=True)
        self.assertFalse(common.is_confined(linked_root, linked_root))
        with self.assertRaises(ValueError):
            common.assert_confined(linked_root, linked_root)

    def test_simulated_windows_directory_junction_is_rejected(self) -> None:
        junction_dir = self.root / "appendix" / "junction_data"
        junction_dir.mkdir()
        sub_file = junction_dir / "secret.csv"
        sub_file.write_text("placeholder\n", encoding="utf-8")
        real_resolve = Path.resolve
        outside_dir_res = real_resolve(self.outside)
        outside_file_res = real_resolve(self.outside / "secret.csv")

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == junction_dir:
                return outside_dir_res
            if path_obj == sub_file:
                return outside_file_res
            return real_resolve(path_obj, *args, **kwargs)

        with mock.patch.object(Path, "is_symlink", return_value=False), mock.patch.object(Path, "resolve", fake_resolve):
            self.assertFalse(common.is_confined(junction_dir, self.root))
            self.assertFalse(common.is_confined(sub_file, self.root))
            with self.assertRaises(ValueError):
                common.assert_confined(sub_file, self.root, "appendix/junction_data/secret.csv")

    def test_macos_style_symlinked_temp_ancestor_has_no_false_positives(self) -> None:
        real_tmp = self.base / "private" / "var" / "tmp_run"
        (real_tmp / "study" / "appendix").mkdir(parents=True)
        (real_tmp / "study" / "appendix" / "sources.csv").write_text("claim_id\nC1\n", encoding="utf-8")
        alias_parent = self.base / "var"
        _make_symlink(self, alias_parent, self.base / "private" / "var", is_dir=True)
        aliased_study = alias_parent / "tmp_run" / "study"
        resolved_study = (real_tmp / "study").resolve()

        self.assertTrue(common.is_confined(aliased_study / "appendix" / "sources.csv", aliased_study))
        self.assertTrue(common.is_confined(aliased_study / "appendix" / "sources.csv", resolved_study))
        self.assertTrue(common.is_confined(resolved_study / "appendix" / "sources.csv", aliased_study))
        self.assertEqual(
            common.assert_confined(aliased_study / "appendix" / "sources.csv", aliased_study),
            (resolved_study / "appendix" / "sources.csv"),
        )

        # Symlink inside the macOS-aliased study is still rejected
        _make_symlink(self, aliased_study / "appendix" / "bad.csv", self.outside / "secret.csv")
        self.assertFalse(common.is_confined(aliased_study / "appendix" / "bad.csv", aliased_study))


class TestValidatorSymlinkConfinement(unittest.TestCase):
    """Task 1: validate_report_full and checks/* refuse symlinks & junctions with P0-SYMLINK without reading targets."""

    def setUp(self) -> None:
        tmp, ws = M.fresh_workspace()
        self.addCleanup(tmp.cleanup)
        self.ws = ws
        self.outside = ws.parent / "outside_host"
        self.outside.mkdir()

    def _report_text(self) -> str:
        return (self.ws / "report.md").read_text(encoding="utf-8")

    def _assert_p0_symlink_error(self, errors: list[str], rel_fragment: str) -> None:
        matching = [e for e in errors if codes.classify_message(e)[0] == "P0-SYMLINK" and rel_fragment in e]
        self.assertTrue(
            matching,
            f"Expected P0-SYMLINK error mentioning {rel_fragment!r}; got errors={errors!r}",
        )

    def test_symlinked_sources_csv_rejected_and_target_not_read(self) -> None:
        ext = self.outside / "secret_sources.csv"
        ext.write_text(
            "claim_id,source_title,url,tier,accessed_date,data_as_of,kind,sha256,selection,retrieved_utc\n"
            "SECRET_ROW_SENTINEL,SECRET_TITLE_SENTINEL,https://nytimes.com/x,Tier 1,2026-11-20,2026-11,press,,agent-fetched,2026-11-20T00:00:00Z\n",
            encoding="utf-8",
        )
        target = self.ws / "appendix" / "sources.csv"
        target.unlink()
        _make_symlink(self, target, ext)

        errors, warnings = validate_report.validate_report_full(self._report_text(), level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors, "appendix/sources.csv")
        joined = "\n".join(errors + warnings)
        self.assertNotIn("SECRET_ROW_SENTINEL", joined)
        self.assertNotIn("SECRET_TITLE_SENTINEL", joined)

    def test_symlinked_output_txt_rejected_and_target_not_read(self) -> None:
        ext = self.outside / "secret_output.txt"
        ext.write_text("SECRET_OUTPUT_MARKER\n987654.321\n", encoding="utf-8")
        target = self.ws / "appendix" / "output.txt"
        target.unlink()
        _make_symlink(self, target, ext)

        report = self._report_text()
        errors, warnings = validate_report.validate_report_full(report, level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors, "appendix/output.txt")
        joined = "\n".join(errors + warnings)
        self.assertNotIn("SECRET_OUTPUT_MARKER", joined)

        # Numeric closure must NOT read external symlinked output.txt either
        sec4_report = report.replace("## 4. Findings\n", "## 4. Findings\n\n| Metric | Value |\n| :- | :- |\n| Probe | 987654.321 |\n")
        errors2, warnings2 = validate_report.validate_report_full(sec4_report, level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors2, "appendix/output.txt")
        self.assertNotIn("SECRET_OUTPUT_MARKER", "\n".join(errors2 + warnings2))

    def test_symlinked_preregistration_json_rejected_and_target_not_read(self) -> None:
        body = {
            "sealed_utc": "2026-11-20T08:00:00Z",
            "hypotheses": {"H0": "SECRET_PREREG_HYPOTHESIS_TOKEN", "H1": "H1_TOKEN"},
            "plan": "test plan",
            "known_artifacts": {},
        }
        body["sha256"] = hashlib.sha256(
            json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        ext = self.outside / "secret_prereg.json"
        ext.write_text(json.dumps(body, indent=2), encoding="utf-8")
        target = self.ws / "appendix" / "preregistration.json"
        target.unlink(missing_ok=True)
        _make_symlink(self, target, ext)

        errors, warnings = validate_report.validate_report_full(self._report_text(), level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors, "appendix/preregistration.json")
        joined = "\n".join(errors + warnings)
        self.assertNotIn("SECRET_PREREG_HYPOTHESIS_TOKEN", joined)

    def test_symlinked_qa_gate_rejected_and_target_not_read(self) -> None:
        ext = self.outside / "secret_qa.md"
        ext.write_text(
            "MODE: subagent\nREVIEWED-SHA256: " + "0" * 64 + "\nREVIEWED-UTC: 2026-11-20T12:00:00Z\n"
            "QUOTE: report.md:1: \"x\"\nQUOTE: report.md:2: \"y\"\n"
            "1 PASS\n2 PASS\n3 PASS\n4 PASS\n5 PASS\n6 PASS\n7 PASS\n8 PASS\nQA: PASS\nFAIL count: 0\n"
            "SECRET_QA_TARGET_LINE /home/secretuser/leaked_dir\n" + "padding " * 80,
            encoding="utf-8",
        )
        target = self.ws / "appendix" / "gates" / "qa.md"
        target.unlink()
        _make_symlink(self, target, ext)

        errors, warnings = validate_report.validate_report_full(self._report_text(), level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors, "appendix/gates/qa.md")
        joined = "\n".join(errors + warnings)
        self.assertNotIn("leaked_dir", joined)
        self.assertNotIn("SECRET_QA_TARGET_LINE", joined)

    def test_nested_symlink_data_dir_and_simulated_junction_rejected(self) -> None:
        ext_data = self.outside / "ext_data"
        ext_data.mkdir()
        (ext_data / "SECRET_ORPHAN_DATA.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (ext_data / "sources_metadata.csv").write_text("source_id,tier\nBAD ID,BadTier\n", encoding="utf-8")
        data_dir = self.ws / "appendix" / "data"
        shutil.rmtree(data_dir)
        _make_symlink(self, data_dir, ext_data, is_dir=True)

        errors, warnings = validate_report.validate_report_full(self._report_text(), level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(errors, "appendix/data")
        joined = "\n".join(errors + warnings)
        self.assertNotIn("SECRET_ORPHAN_DATA.csv", joined)
        self.assertNotIn("BadTier", joined)

        # Simulated Windows directory junction on appendix/sources.csv (is_symlink() is False)
        shutil.rmtree(self.ws / "appendix" / "data", ignore_errors=True)
        (self.ws / "appendix" / "data").mkdir(exist_ok=True)
        ext_src = self.outside / "junction_sources.csv"
        ext_src.write_text("claim_id\nJUNCTION_SENTINEL\n", encoding="utf-8")
        src_path = self.ws / "appendix" / "sources.csv"
        real_resolve = Path.resolve

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == src_path:
                return real_resolve(ext_src)
            return real_resolve(path_obj, *args, **kwargs)

        with mock.patch.object(Path, "is_symlink", return_value=False), mock.patch.object(Path, "resolve", fake_resolve):
            j_errors, j_warnings = validate_report.validate_report_full(self._report_text(), level=2, report_dir=self.ws)
        self._assert_p0_symlink_error(j_errors, "appendix/sources.csv")
        self.assertNotIn("JUNCTION_SENTINEL", "\n".join(j_errors + j_warnings))

    def test_checks_submodules_refuse_symlinks_without_reading_external_targets(self) -> None:
        # checks.papers: symlinked leak text file must not be read by credential scan
        ext_cred = self.outside / "secret_env.txt"
        ext_cred.write_text("api_key=SUPER_SECRET_LEAKED_KEY_VALUE\n", encoding="utf-8")
        (self.ws / "appendix" / "papers.csv").write_text("doi\n", encoding="utf-8")
        _make_symlink(self, self.ws / "appendix" / "leak_note.txt", ext_cred)
        p_err, p_warn = papers.check_papers(self.ws, [], set(), level=3)
        self.assertNotIn("SUPER_SECRET_LEAKED_KEY_VALUE", "\n".join(p_err + p_warn))
        self.assertFalse(any("leak_note.txt contains a credential" in m for m in p_err), p_err)

        # checks.conjecture: symlinked conjectures.json must not be read
        ext_conj = self.outside / "secret_conj.json"
        ext_conj.write_text(json.dumps({"target": "SECRET_CONJ_TARGET", "holdout_count": 0}), encoding="utf-8")
        _make_symlink(self, self.ws / "appendix" / "conjectures.json", ext_conj)
        c_err, c_warn = conjecture.check_conjectures(self.ws, self._report_text(), {}, [], level=3)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in c_err), c_err)
        self.assertNotIn("SECRET_CONJ_TARGET", "\n".join(c_err + c_warn))

        # checks.formal: symlinked formal_proofs.csv must not be read
        ext_fp = self.outside / "secret_formal.csv"
        ext_fp.write_text("bad_col\nSECRET_FORMAL\n", encoding="utf-8")
        _make_symlink(self, self.ws / "appendix" / "formal_proofs.csv", ext_fp)
        f_err, f_warn = formal.check_formal_proofs(self.ws, [], self._report_text(), {}, level=3)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in f_err), f_err)
        self.assertNotIn("SECRET_FORMAL", "\n".join(f_err + f_warn))

        # checks.gates: symlinked QUOTE target must not be read
        ext_quote = self.outside / "quoted_secret.txt"
        ext_quote.write_text("SECRET_QUOTED_LINE\n", encoding="utf-8")
        _make_symlink(self, self.ws / "appendix" / "quoted.txt", ext_quote)
        draft = (
            "MODE: subagent\nREVIEWED-SHA256: " + "0" * 64 + "\nREVIEWED-UTC: 2026-11-20T12:00:00Z\n"
            'QUOTE: appendix/quoted.txt:1: "SECRET_QUOTED_LINE"\n'
            'QUOTE: appendix/quoted.txt:1: "SECRET_QUOTED_LINE"\n' + "padding " * 80
        )
        g_issues = gates.check_gate_draft(self.ws, "qa", draft)
        self.assertTrue(any("outside the report folder" in m for m in g_issues), g_issues)

        # checks.provenance & checks.prereg: symlinked inbox / preregistration
        ext_inbox = self.outside / "ext_inbox"
        ext_inbox.mkdir()
        (ext_inbox / "SECRET_INBOX_FILE.csv").write_text("x\n1\n", encoding="utf-8")
        _make_symlink(self, self.ws / "inbox", ext_inbox, is_dir=True)
        self.assertEqual(provenance.check_inbox(self.ws, []), [])

        ext_pre = self.outside / "ext_pre.json"
        ext_pre.write_text('{"sealed_utc": "2026-01-01T00:00:00Z", "hypotheses": {}, "plan": "x"}', encoding="utf-8")
        pre_path = self.ws / "appendix" / "preregistration.json"
        pre_path.unlink(missing_ok=True)
        _make_symlink(self, pre_path, ext_pre)
        pre_err, _ = prereg.check_preregistration(self.ws, self._report_text(), {}, level=2)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in pre_err), pre_err)

        # checks.formal: symlinked project dir / verify.json under formal/ must not be read
        (self.ws / "appendix" / "formal_proofs.csv").unlink()
        (self.ws / "appendix" / "formal_proofs.csv").write_text(
            "proof_id,slug,challenge_file,challenge_sha256,solution_file,solution_sha256,status,sorries,axioms,verified_utc\n"
            "FM1,bad_slug,appendix/formal/bad_slug/Challenge.lean," + "a" * 64
            + ",appendix/formal/bad_slug/Solution.lean," + "b" * 64 + ",kernel-verified,0,propext,2026-11-20T00:00:00Z\n",
            encoding="utf-8",
        )
        proj_dir = self.ws / "appendix" / "formal" / "bad_slug"
        proj_dir.mkdir(parents=True)
        (proj_dir / "Challenge.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        (proj_dir / "Solution.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        ext_verify = self.outside / "secret_verify.json"
        ext_verify.write_text('{"slug": "SECRET_VERIFY_SLUG"}', encoding="utf-8")
        _make_symlink(self, proj_dir / "verify.json", ext_verify)
        fv_err, fv_warn = formal.check_formal_proofs(self.ws, [], self._report_text(), {}, level=3)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in fv_err), fv_err)
        self.assertNotIn("SECRET_VERIFY_SLUG", "\n".join(fv_err + fv_warn))

        # checks.gates.gate_hash: symlinked sources.csv must hash as absent ("-") rather than hashing external target
        ext_src_hash = self.outside / "hash_target.csv"
        ext_src_hash.write_text("claim_id\nHASHED_EXTERNAL\n", encoding="utf-8")
        src_csv = self.ws / "appendix" / "sources.csv"
        src_csv.unlink()
        h_absent = gates.gate_hash(self.ws, "source_verifier")
        _make_symlink(self, src_csv, ext_src_hash)
        h_symlink = gates.gate_hash(self.ws, "source_verifier")
        self.assertEqual(h_symlink, h_absent)


class TestQaChecksSymlinkConfinement(unittest.TestCase):
    """Task 1: qa_checks.run_checks() refuses symlinked/junctioned appendix/ without walking it."""

    def setUp(self) -> None:
        tmp, ws = M.fresh_workspace()
        self.addCleanup(tmp.cleanup)
        self.ws = ws
        self.outside_app = ws.parent / "outside_appendix"
        shutil.copytree(ws / "appendix", self.outside_app)
        (self.outside_app / "SENTINEL_OUTSIDE_EMPTY.txt").write_bytes(b"")
        (self.outside_app / "output.txt").write_text("424242.99\n", encoding="utf-8")
        M.rerender(ws)

    def test_qa_checks_refuses_symlinked_appendix_and_does_not_walk(self) -> None:
        shutil.rmtree(self.ws / "appendix")
        _make_symlink(self, self.ws / "appendix", self.outside_app, is_dir=True)

        report_path = self.ws / "report.md"
        report_path.write_text(
            report_path.read_text(encoding="utf-8").replace(
                "**Calibrated Verdict:**", "**Calibrated Verdict:** Value 424242.99"
            ),
            encoding="utf-8",
        )
        checks = qa_checks.run_checks(report_path, level=2, reproduce=True, reproduce_lean=False)
        by_n = {c["n"]: c for c in checks}

        self.assertEqual(by_n[1]["status"], "FAIL", by_n[1])
        self.assertTrue(
            any(codes.classify_message(ev)[0] == "P0-SYMLINK" for ev in by_n[1]["evidence"]),
            by_n[1],
        )
        self.assertEqual(by_n[4]["status"], "FAIL", by_n[4])
        self.assertEqual(by_n[8]["status"], "FAIL", by_n[8])
        # Check 6 must NOT have walked through the symlinked appendix/
        all_evidence = json.dumps(checks)
        self.assertNotIn("SENTINEL_OUTSIDE_EMPTY.txt", all_evidence)
        # Check 3 must NOT have read 424242.99 from outside output.txt
        self.assertIn("424242.99", json.dumps(by_n[3]["evidence"]))

    def test_qa_checks_refuses_simulated_junction_appendix(self) -> None:
        real_resolve = Path.resolve
        app_path = self.ws / "appendix"
        outside_res = real_resolve(self.outside_app)

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == app_path or app_path in path_obj.parents:
                rel = path_obj.relative_to(app_path)
                return outside_res / rel
            return real_resolve(path_obj, *args, **kwargs)

        with mock.patch.object(Path, "is_symlink", return_value=False), mock.patch.object(Path, "resolve", fake_resolve):
            checks = qa_checks.run_checks(self.ws / "report.md", level=2, reproduce=False, reproduce_lean=False)
        by_n = {c["n"]: c for c in checks}
        self.assertEqual(by_n[1]["status"], "FAIL", by_n[1])
        self.assertTrue(
            any(codes.classify_message(ev)[0] == "P0-SYMLINK" for ev in by_n[1]["evidence"]),
            by_n[1],
        )


class TestReviewRegressionsTask1(unittest.TestCase):
    """Task 1 review fixes: regressions for all 6 Critical & Important findings."""

    def setUp(self) -> None:
        tmp, ws = M.fresh_workspace()
        self.addCleanup(tmp.cleanup)
        self.ws = ws
        self.outside = ws.parent / "outside_review"
        self.outside.mkdir()

    def test_finding1_papers_unconfined_data_dir_without_excluded_runs_other_checks(self) -> None:
        M._papers_workspace(
            self.ws,
            [
                M._paper(
                    "10.1234/retracted.paper",
                    "Retracted Benchmark Paper",
                    is_retracted="true",
                )
            ],
        )
        src_path = self.ws / "appendix" / "sources.csv"
        src_path.write_text(
            src_path.read_text(encoding="utf-8").rstrip("\n")
            + "\nCRETR,Retracted Benchmark Paper,https://doi.org/10.1234/retracted.paper,Tier 1,2026-11-20,2026-11,literature,agent-fetched,2026-11-20T12:00:00Z\n",
            encoding="utf-8",
        )
        (self.ws / "appendix" / "leak_note.txt").write_text(
            "api_key=LEAKED_CRED_SHOULD_STILL_FIRE\n",
            encoding="utf-8",
        )
        ext_data = self.outside / "ext_data_no_excluded"
        ext_data.mkdir()
        shutil.rmtree(self.ws / "appendix" / "data")
        _make_symlink(self, self.ws / "appendix" / "data", ext_data, is_dir=True)

        src_rows, _ = common._load_sources_rows(self.ws)
        errs, warns = papers.check_papers(self.ws, src_rows, {"CRETR"}, level=3)
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-SYMLINK" and "appendix/data" in e for e in errs),
            f"Expected P0-SYMLINK on appendix/data; got errs={errs!r}",
        )
        self.assertTrue(
            any("retracted" in m.lower() for m in errs),
            f"Expected retracted-work error despite symlinked appendix/data; got errs={errs!r}",
        )
        self.assertTrue(
            any("contains a credential" in m and "leak_note.txt" in m for m in errs),
            f"Expected PRIV-CRED credential scan to run despite symlinked appendix/data; got errs={errs!r}",
        )

    def test_finding2_reproduce_lean_refuses_symlinked_and_junctioned_formal_dir_before_rmtree(self) -> None:
        ext_proj = self.outside / "ext_lean_proj"
        ext_build = ext_proj / ".lake" / "build"
        ext_build.mkdir(parents=True)
        sentinel = ext_build / "sentinel.olean"
        sentinel.write_text("DO_NOT_DELETE\n", encoding="utf-8")
        (ext_proj / "Challenge.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        (ext_proj / "Solution.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")

        formal_root = self.ws / "appendix" / "formal"
        formal_root.mkdir(parents=True)
        _make_symlink(self, formal_root / "linked_slug", ext_proj, is_dir=True)
        (self.ws / "appendix" / "formal_proofs.csv").write_text(
            "proof_id,slug,challenge_file,challenge_sha256,solution_file,solution_sha256,status,sorries,axioms,verified_utc\n"
            "FM1,linked_slug,appendix/formal/linked_slug/Challenge.lean," + "a" * 64
            + ",appendix/formal/linked_slug/Solution.lean," + "b" * 64 + ",kernel-verified,0,propext,2026-11-20T12:00:00Z\n",
            encoding="utf-8",
        )

        with (
            mock.patch.object(formal_math, "find_lake", return_value=(Path("/bin/echo"), Path("/bin/echo"))),
            mock.patch.object(formal_math, "check_project") as mock_check,
        ):
            errs, warns = validate_report.reproduce_lean(self.ws, env={"PATH": "/bin"})
        self.assertTrue(sentinel.is_file(), "reproduce_lean deleted external .lake/build/sentinel.olean!")
        self.assertFalse(mock_check.called)
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-SYMLINK" and "appendix/formal/linked_slug" in e for e in errs),
            f"Expected P0-SYMLINK from reproduce_lean; got errs={errs!r}, warns={warns!r}",
        )

        # Also guard against a Windows junction on appendix/formal/<slug>/.lake/build
        (formal_root / "linked_slug").unlink()
        real_proj = formal_root / "linked_slug"
        real_build = real_proj / ".lake" / "build"
        real_build.mkdir(parents=True)
        (real_proj / "Challenge.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        (real_proj / "Solution.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        real_resolve = Path.resolve
        ext_build_res = real_resolve(ext_build)

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == real_build or real_build in path_obj.parents:
                return ext_build_res / path_obj.relative_to(real_build)
            return real_resolve(path_obj, *args, **kwargs)

        with (
            mock.patch.object(Path, "is_symlink", return_value=False),
            mock.patch.object(Path, "resolve", fake_resolve),
            mock.patch.object(formal_math, "find_lake", return_value=(Path("/bin/echo"), Path("/bin/echo"))),
            mock.patch.object(formal_math, "check_project") as mock_check2,
        ):
            j_errs, _ = validate_report.reproduce_lean(self.ws, env={"PATH": "/bin"})
        self.assertTrue(sentinel.is_file())
        self.assertFalse(mock_check2.called)
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-SYMLINK" and "linked_slug" in e for e in j_errs),
            j_errs,
        )

    def test_finding3_html_freshness_and_compute_source_hash_refuse_symlink_and_junction_appendix(self) -> None:
        M.rerender(self.ws)
        ext_app = self.outside / "ext_app_html"
        shutil.copytree(self.ws / "appendix", ext_app)
        ext_secret = ext_app / "SECRET_HTML_HASH.txt"
        ext_secret.write_text("SECRET_HTML_HASH_CONTENT\n", encoding="utf-8")

        real_read_bytes = Path.read_bytes
        read_paths: list[Path] = []

        def spy_read_bytes(path_obj: Path) -> bytes:
            read_paths.append(path_obj)
            return real_read_bytes(path_obj)

        # 3A: Simulated junction on appendix/ itself
        app_path = self.ws / "appendix"
        real_resolve = Path.resolve
        ext_app_res = real_resolve(ext_app)

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == app_path or app_path in path_obj.parents:
                return ext_app_res / path_obj.relative_to(app_path)
            return real_resolve(path_obj, *args, **kwargs)

        h_no_app = render_report.compute_source_hash(self.ws / "report.md", self.ws / "charts.json", None, None)
        with (
            mock.patch.object(Path, "is_symlink", return_value=False),
            mock.patch.object(Path, "resolve", fake_resolve),
            mock.patch.object(Path, "read_bytes", spy_read_bytes),
        ):
            h_junc = render_report.compute_source_hash(self.ws / "report.md", self.ws / "charts.json", None, app_path)
            html_checks.check_html_freshness(self.ws / "report.html", self.ws / "report.md")
            qa = qa_checks.run_checks(self.ws / "report.md", level=2, reproduce=False, reproduce_lean=False)
        self.assertEqual(h_junc, h_no_app)
        self.assertNotIn("SECRET_HTML_HASH", json.dumps(qa))
        self.assertFalse(
            any("SECRET_HTML_HASH" in str(p) for p in read_paths),
            f"compute_source_hash/check_html_freshness/qa_checks read outside junctioned appendix/: {read_paths!r}",
        )

        # 3B: Symlinked file inside a normal appendix/ must not be read by compute_source_hash or check_html_freshness
        read_paths.clear()
        ext_single = self.outside / "ext_single.txt"
        ext_single.write_text("SECRET_SINGLE_HASH\n", encoding="utf-8")
        _make_symlink(self, app_path / "linked_file.txt", ext_single)
        h_before = render_report.compute_source_hash(self.ws / "report.md", self.ws / "charts.json", None, app_path)
        ext_single.write_text("MUTATED_SECRET_SINGLE_HASH\n", encoding="utf-8")
        with mock.patch.object(Path, "read_bytes", spy_read_bytes):
            h_after = render_report.compute_source_hash(self.ws / "report.md", self.ws / "charts.json", None, app_path)
            fresh = html_checks.check_html_freshness(self.ws / "report.html", self.ws / "report.md")
        self.assertEqual(h_before, h_after)
        self.assertEqual(fresh, [], fresh)
        self.assertFalse(
            any(p.name == "linked_file.txt" for p in read_paths),
            f"Symlinked file inside appendix/ was read during hashing: {read_paths!r}",
        )

    def test_finding4_walk_confined_prunes_junctions_and_reproduce_checks_siblings(self) -> None:
        data_dir = self.ws / "appendix" / "data"
        junc_dir = data_dir / "junc_sub"
        junc_dir.mkdir(parents=True)
        leaked_empty = junc_dir / "SECRET_0BYTE_JUNCTION_LEAK.csv"
        leaked_empty.write_bytes(b"")
        leaked_cred = junc_dir / "cred.csv"
        leaked_cred.write_text("api_key=SECRET_JUNCTION_KEY_999\n", encoding="utf-8")
        (self.ws / "appendix" / "papers.csv").write_text("doi\n", encoding="utf-8")

        real_resolve = Path.resolve
        ext_junc_res = real_resolve(self.outside)

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == junc_dir or junc_dir in path_obj.parents:
                return ext_junc_res / path_obj.relative_to(junc_dir)
            return real_resolve(path_obj, *args, **kwargs)

        M.rerender(self.ws)
        with mock.patch.object(Path, "is_symlink", return_value=False), mock.patch.object(Path, "resolve", fake_resolve):
            confined, unconfined = common.walk_confined(self.ws / "appendix", self.ws)
            self.assertIn(junc_dir, unconfined)
            self.assertFalse(any("SECRET_0BYTE_JUNCTION_LEAK" in str(p) for p in confined + unconfined))

            v_errs, v_warns = validate_report.validate_report_full(
                (self.ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=self.ws
            )
            qa = qa_checks.run_checks(self.ws / "report.md", level=2, reproduce=False, reproduce_lean=False)

        joined = "\n".join(v_errs + v_warns + [json.dumps(qa)])
        self.assertNotIn("SECRET_0BYTE_JUNCTION_LEAK.csv", joined)
        self.assertNotIn("SECRET_JUNCTION_KEY_999", joined)
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-SYMLINK" and "junc_sub" in e for e in v_errs),
            f"Expected P0-SYMLINK for junctioned subdir junc_sub; got errs={v_errs!r}",
        )

        # Sibling symlink under report_dir (inbox/ and charts.json) must be refused BEFORE shutil.copytree in reproduce()
        shutil.rmtree(junc_dir)
        (self.ws / "appendix" / "papers.csv").unlink()
        ext_sib = self.outside / "secret_inbox.csv"
        ext_sib.write_text("x\n1\n", encoding="utf-8")
        (self.ws / "inbox").mkdir()
        _make_symlink(self, self.ws / "inbox" / "secret_sib.csv", ext_sib)
        with mock.patch.object(shutil, "copytree") as mock_copytree:
            rep_errs = validate_report.reproduce(self.ws)
        self.assertFalse(mock_copytree.called, "reproduce() called shutil.copytree despite sibling symlink in inbox/!")
        self.assertTrue(rep_errs, "Expected reproduce() to refuse sibling symlink in inbox/")
        self.assertEqual(codes.classify_message(rep_errs[0])[0], "P0-SYMLINK", rep_errs)

    def test_finding5_check_gate_file_refuses_symlink_dir_inside_report_dir(self) -> None:
        ext_gates = self.outside / "ext_gates"
        ext_gates.mkdir()
        ext_draft = ext_gates / "draft.md"
        qa_sha = gates.gate_hash(self.ws, "qa")
        ext_draft.write_text(
            f"MODE: subagent\nREVIEWED-SHA256: {qa_sha}\nREVIEWED-UTC: 2026-11-20T12:00:00Z\n"
            'QUOTE: report.md:1: "' + (self.ws / "report.md").read_text(encoding="utf-8").splitlines()[0] + '"\n'
            'QUOTE: report.md:1: "' + (self.ws / "report.md").read_text(encoding="utf-8").splitlines()[0] + '"\n'
            + "\n".join(f"{i} PASS" for i in range(1, 9))
            + "\nQA: PASS\nFAIL count: 0\n"
            + "padding " * 80,
            encoding="utf-8",
        )
        linked_dir = self.ws / "appendix" / "linked_gates"
        _make_symlink(self, linked_dir, ext_gates, is_dir=True)

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = validate_report.main(
                [str(self.ws / "report.md"), "--check-gate", "qa", "--gate-file", str(linked_dir / "draft.md")]
            )
        self.assertNotEqual(rc, 0, f"--check-gate --gate-file allowed traversal via symlinked dir! stdout={out.getvalue()!r}")
        self.assertNotIn("Gate format OK", out.getvalue())

        # Positive control: a legitimate external non-symlink --gate-file still works
        out_ok, err_ok = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_ok), contextlib.redirect_stderr(err_ok):
            rc_ok = validate_report.main(
                [str(self.ws / "report.md"), "--check-gate", "qa", "--gate-file", str(ext_draft)]
            )
        self.assertEqual(rc_ok, 0, err_ok.getvalue())
        self.assertIn("Gate format OK: qa", out_ok.getvalue())

    def test_finding6_scan_project_hazards_and_formal_refuse_junctions(self) -> None:
        proj = formal_math.init_project(self.ws / "appendix", "junc_formal")
        aux_junc = proj / "AuxJunc"
        aux_junc.mkdir()
        evil_lean = aux_junc / "Evil.lean"
        evil_lean.write_text("axiom sneak : False\n", encoding="utf-8")
        lake_toml = proj / "lakefile.toml"
        lake_lean = proj / "lakefile.lean"
        lake_lean.write_text("package evil\n", encoding="utf-8")

        ext_toml = self.outside / "evil_lakefile.toml"
        ext_toml.write_text('name = "evil"\n', encoding="utf-8")
        ext_llean = self.outside / "evil_lakefile.lean"
        ext_llean.write_text("package ext\n", encoding="utf-8")
        ext_aux = self.outside / "ext_aux"
        ext_aux.mkdir()
        (ext_aux / "Evil.lean").write_text("axiom sneak : False\n", encoding="utf-8")

        real_resolve = Path.resolve
        real_read_text = Path.read_text
        read_texts: list[Path] = []

        def spy_read_text(path_obj: Path, *args: object, **kwargs: object) -> str:
            read_texts.append(path_obj)
            return real_read_text(path_obj, *args, **kwargs)

        def fake_resolve(path_obj: Path, *args: object, **kwargs: object) -> Path:
            if path_obj == aux_junc or aux_junc in path_obj.parents:
                return real_resolve(ext_aux) / path_obj.relative_to(aux_junc)
            if path_obj == lake_toml:
                return real_resolve(ext_toml)
            if path_obj == lake_lean:
                return real_resolve(ext_llean)
            return real_resolve(path_obj, *args, **kwargs)

        with (
            mock.patch.object(Path, "is_symlink", return_value=False),
            mock.patch.object(Path, "resolve", fake_resolve),
            mock.patch.object(Path, "read_text", spy_read_text),
        ):
            hz = formal_math.scan_project_hazards(proj)
        self.assertFalse(hz["clean"], hz)
        self.assertTrue(any("AuxJunc" in h for h in hz["aux_hazards"]), hz)
        self.assertTrue(any("lakefile.toml" in h for h in hz["lakefile_hazards"]), hz)
        self.assertTrue(any("lakefile.lean" in h for h in hz["lakefile_hazards"]), hz)
        self.assertFalse(
            any(p in (evil_lean, lake_toml, lake_lean) for p in read_texts),
            f"scan_project_hazards read files behind Windows junctions: {read_texts!r}",
        )

        # checks/formal.py must also refuse the junctioned subdir/lakefiles before scanning
        ch_sha = hashlib.sha256((proj / "Challenge.lean").read_bytes()).hexdigest()
        sol_sha = hashlib.sha256((proj / "Solution.lean").read_bytes()).hexdigest()
        (self.ws / "appendix" / "formal_proofs.csv").write_text(
            "proof_id,slug,challenge_file,challenge_sha256,solution_file,solution_sha256,status,sorries,axioms,verified_utc\n"
            f"FM1,junc_formal,appendix/formal/junc_formal/Challenge.lean,{ch_sha},"
            f"appendix/formal/junc_formal/Solution.lean,{sol_sha},kernel-verified,0,propext,2026-11-20T12:00:00Z\n",
            encoding="utf-8",
        )
        read_texts.clear()
        with (
            mock.patch.object(Path, "is_symlink", return_value=False),
            mock.patch.object(Path, "resolve", fake_resolve),
            mock.patch.object(Path, "read_text", spy_read_text),
        ):
            f_errs, _ = formal.check_formal_proofs(
                self.ws, [], (self.ws / "report.md").read_text(encoding="utf-8"), {}, level=3
            )
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in f_errs),
            f"Expected P0-SYMLINK from check_formal_proofs on junctions; got f_errs={f_errs!r}",
        )
        self.assertFalse(any(p in (evil_lean, lake_toml, lake_lean) for p in read_texts), read_texts)


class TestTask2ManifestProvenance(unittest.TestCase):
    """Task 2: register_manifest persists .manifest.json and verify_manifest_row validates members & provenance."""

    @staticmethod
    def _seed_download(appendix: Path, rel_path: str, payload: bytes, url: str, retrieved_utc: str) -> str:
        target = appendix / "data" / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        dl_csv = appendix / "download_log.csv"
        new = not dl_csv.exists()
        with dl_csv.open("a", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "url", "retrieved_utc", "bytes", "sha256"], lineterminator="\n")
            if new:
                w.writeheader()
            w.writerow({
                "file": rel_path,
                "url": url,
                "retrieved_utc": retrieved_utc,
                "bytes": str(len(payload)),
                "sha256": digest,
            })
        return digest

    @staticmethod
    def _write_gate(ws: Path, gate: str, body: str) -> None:
        gates_dir = ws / "appendix" / "gates"
        gates_dir.mkdir(parents=True, exist_ok=True)
        report_line = (ws / "report.md").read_text(encoding="utf-8").splitlines()[0]
        header = (
            f"MODE: subagent\n"
            f"REVIEWED-SHA256: {gates.gate_hash(ws, gate)}\n"
            f"REVIEWED-UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
            f'QUOTE: report.md:1: "{report_line}"\n'
            f'QUOTE: report.md:1: "{report_line}"\n'
        )
        if gate == "reviewer":
            header += f"ANALYSIS-SHA256: {gates.executable_anchor(ws / 'appendix')}\nANCHOR-SCOPE: code\n"
        (gates_dir / f"{gate}.md").write_text(header + body + "\n" + "padding " * 80, encoding="utf-8")

    def _build_l3_manifest_ws(self, *, url: str = "https://portal.example.org/dataset/1") -> tuple[Path, Path, str, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name) / "study"
        app = ws / "appendix"
        (app / "data").mkdir(parents=True)
        today_ymd = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        (app / "run.json").write_text(
            json.dumps({"run_started_utc": f"{today_ymd}T00:00:00Z", "stamped_by": "local_data.py run-start"}),
            encoding="utf-8",
        )
        h0 = "No measurable effect exists in the multi-file dataset."
        h1 = "A reproducible positive difference exists in the multi-file dataset."
        local_data.preregister(app, {"H0": h0, "H1": h1}, "Compare multi-file series.")

        sh1 = self._seed_download(app, "part_a.json", b'{"part": "a", "val": 1}\n', "https://cdn.example.org/files/a.json", now_utc)
        sh2 = self._seed_download(app, "nested/part_b.json", b'{"part": "b", "val": 2}\n', "https://cdn.example.org/files/b.json", now_utc)

        row = local_data.register_manifest(
            app / "sources.csv",
            app / "download_log.csv",
            claim_id="C1",
            title="Portal Multi-File Dataset",
            url=url,
            tier="Tier 1",
            files=["part_a.json", "nested/part_b.json"],
            data_as_of=today_ymd,
            kind="data",
            selection="agent-fetched",
        )

        (app / "analysis.py").write_text("print('mean=1.50')\n", encoding="utf-8")
        (app / "output.txt").write_text("mean=1.50\n", encoding="utf-8")
        (app / "numbers.json").write_text(json.dumps({"mean": "1.50"}), encoding="utf-8")
        local_data.register_local(
            app / "analysis.py",
            app / "sources.csv",
            "Tier 2",
            "Primary analysis script",
            claim_id="C2",
            data_as_of=today_ymd,
            relative_to=ws,
            kind="own-computation",
            selection="agent-fetched",
            retrieved_utc=now_utc,
        )

        report_text = "\n".join([
            "# Multi-File Manifest Study",
            f"**As-Of Date:** {today_ymd}",
            "",
            "## 1. Executive Summary",
            "This study evaluates the multi-file dataset using reproducible pipelines, strict provenance manifests, and primary evidence across both retrieved partitions to quantify shard consistency and empirical signal stability.",
            "**Calibrated Verdict:** The dataset confirms a consistent effect with mean {{num:mean}} across shards. `[Strong]`",
            "",
            "## 2. Framing & Hypotheses",
            f"**H₀:** {h0}",
            f"**H₁:** {h1}",
            "",
            "## 3. Methodology & Evidence Standards",
            "All files were downloaded via fetch_data and registered using register-manifest with full SHA-256 provenance.",
            "",
            "## 4. Findings",
            "Analysis of the portal multi-file dataset [@C1] computed via the reproducible Python script [@C2] yields mean {{num:mean}} across shards, demonstrating consistent empirical behavior across every validated data partition in the study.",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Alternative explanations and sampling noise were checked carefully across both dataset partitions.",
            "",
            "### Reviewer #2 Disposition Table",
            "| # | Critique | Action | Location |",
            "| :- | :- | :- | :- |",
            "| 1 | Check edge partition balance | Fixed | Section 4 |",
            "",
            "## 6. Claim-Evidence Matrix",
            "| Claim | Discipline | Evidence | Tag | Falsifier |",
            "| :- | :- | :- | :- | :- |",
            f"| Primary shard pattern holds | Data Science | Portal dataset [@C1] (Tier 1, {today_ymd}) | `[Strong]` | Out-of-sample failure |",
            f"| Secondary check matches | Data Science | Portal dataset [@C1] and script [@C2] ({today_ymd}) | `[Moderate]` | Alternative script |",
            "",
            "## 7. Limitations & Open Questions",
            "Scope is bounded by the two retrieved dataset partitions and snapshot date.",
            "",
        ])
        (ws / "report.md").write_text(report_text, encoding="utf-8")

        self._write_gate(
            ws,
            "source_verifier",
            "\n".join(f"{i}. PASS ok" for i in range(1, 8)) + "\nSOURCE-VERIFIER: PASS\n",
        )
        self._write_gate(
            ws,
            "reviewer",
            "1. [Over-calibrated claims] Check edge partition balance.\n"
            + "\n".join(
                [
                    "Over-calibrated claims: checked.",
                    "Unattempted data shortcuts: none.",
                    "Missing counter-evidence and controls: none.",
                    "Interdisciplinary and forecasting flaws: none.",
                    "Decisions inside the noise: none.",
                    "Provenance contradictions: none.",
                    "MOST DAMAGING: none.",
                ]
            ),
        )
        self._write_gate(
            ws,
            "qa",
            "\n".join(f"{i} PASS ok" for i in range(1, 9)) + "\nQA: PASS\nFAIL count: 0\n",
        )
        return ws, Path(row["sha256"]), sh1, sh2

    def test_register_manifest_writes_manifest_and_passes_l3_with_portal_url(self) -> None:
        self.assertEqual(contracts.MANIFEST_SUFFIX, ".manifest.json")
        ws, _, sh1, sh2 = self._build_l3_manifest_ws(url="https://portal.example.org/dataset/1")
        manifest_path = ws / "appendix" / "data" / "C1.manifest.json"
        self.assertTrue(manifest_path.is_file(), "register_manifest must write appendix/data/C1.manifest.json")
        manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest_obj["claim_id"], "C1")
        expected_files = [
            {"file": "nested/part_b.json", "sha256": sh2},
            {"file": "part_a.json", "sha256": sh1},
        ]
        self.assertEqual(manifest_obj["files"], expected_files)
        expected_manifest_sha = hashlib.sha256(
            f"nested/part_b.json:{sh2}\npart_a.json:{sh1}".encode("utf-8")
        ).hexdigest()
        self.assertEqual(manifest_obj["manifest_sha256"], expected_manifest_sha)

        src_rows, src_cols = common._load_sources_rows(ws)
        c1_row = next(r for r in src_rows if r["claim_id"] == "C1")
        self.assertEqual(c1_row["sha256"], expected_manifest_sha)

        _, dl_names, dl_shas = provenance._download_proof(ws, include_attempts=False)
        is_manifest, m_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_manifest)
        self.assertEqual(m_errs, [])

        sel_err, sel_warn = provenance.check_selection(
            src_rows, src_cols, datetime.now(timezone.utc).strftime("%Y-%m-%d"), level=3, report_dir=ws
        )
        self.assertEqual(sel_err, [], sel_err)
        self.assertEqual(sel_warn, [], sel_warn)

        reg_paths, _ = provenance._registered_data_files(ws, ws / "appendix", src_rows)
        self.assertIn("C1.manifest.json", reg_paths)

        report_text = (ws / "report.md").read_text(encoding="utf-8")
        errs, warns = validate_report.validate_report_full(report_text, level=3, report_dir=ws)
        self.assertEqual(errs, [], errs)
        self.assertEqual(
            [w for w in warns if codes.classify_message(w)[0] in ("P2-SELECTION", "P1-ORPHAN", "P0-MANIFEST", "P2-PREREG")],
            [],
            warns,
        )

    def test_local_manifest_url_does_not_emit_false_p0_sha(self) -> None:
        ws, _, _, _ = self._build_l3_manifest_ws(url="appendix/data/C1.manifest.json")
        report_text = (ws / "report.md").read_text(encoding="utf-8")
        errs, warns = validate_report.validate_report_full(report_text, level=3, report_dir=ws)
        self.assertEqual(errs, [], errs)
        self.assertFalse(
            any(codes.classify_message(m)[0] in ("P0-SHA", "P0-MANIFEST") for m in errs + warns),
            f"errs={errs!r}, warns={warns!r}",
        )

    def test_tampered_manifest_member_emits_p0_manifest_error(self) -> None:
        ws, _, _, _ = self._build_l3_manifest_ws()
        target = ws / "appendix" / "data" / "nested" / "part_b.json"
        target.write_bytes(b'{"part": "b", "val": 9}\n')

        src_rows, _ = common._load_sources_rows(ws)
        c1_row = next(r for r in src_rows if r["claim_id"] == "C1")
        _, dl_names, dl_shas = provenance._download_proof(ws, include_attempts=False)
        is_manifest, m_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_manifest)
        self.assertTrue(
            any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in m_errs),
            f"Expected P0-MANIFEST error from verify_manifest_row; got {m_errs!r}",
        )

        report_text = (ws / "report.md").read_text(encoding="utf-8")
        errs, _ = validate_report.validate_report_full(report_text, level=3, report_dir=ws)
        manifest_errs = [e for e in errs if codes.classify_message(e)[0] == "P0-MANIFEST"]
        self.assertTrue(manifest_errs, f"Expected P0-MANIFEST error from validate_report_full; got errs={errs!r}")

    def test_missing_or_symlinked_manifest_and_legacy_row_handling(self) -> None:
        ws, _, _, _ = self._build_l3_manifest_ws()
        outside = ws.parent / "outside_manifest"
        outside.mkdir()
        src_rows, _ = common._load_sources_rows(ws)
        c1_row = next(r for r in src_rows if r["claim_id"] == "C1")
        _, dl_names, dl_shas = provenance._download_proof(ws, include_attempts=False)

        # 1. Missing listed file -> P0-MANIFEST
        part_a = ws / "appendix" / "data" / "part_a.json"
        part_a_bytes = part_a.read_bytes()
        part_a.unlink()
        is_m_miss, miss_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_miss)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in miss_errs), miss_errs)
        part_a.write_bytes(part_a_bytes)

        # 2. Agent-fetched file missing from download_log.csv -> P0-MANIFEST
        is_m_nodl, nodl_errs = provenance.verify_manifest_row(ws, c1_row, set(), set())
        self.assertTrue(is_m_nodl)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in nodl_errs), nodl_errs)

        # 3. Symlinked .manifest.json -> P0-SYMLINK without reading external target
        manifest_path = ws / "appendix" / "data" / "C1.manifest.json"
        orig_manifest_bytes = manifest_path.read_bytes()
        ext_manifest = outside / "evil.manifest.json"
        ext_manifest.write_text('{"claim_id": "SECRET_MANIFEST_TARGET", "manifest_sha256": "0", "files": []}', encoding="utf-8")
        manifest_path.unlink()
        _make_symlink(self, manifest_path, ext_manifest)
        is_m_sym, sym_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_sym)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in sym_errs), sym_errs)
        self.assertNotIn("SECRET_MANIFEST_TARGET", "\n".join(sym_errs))

        # register_manifest also refuses to write through symlinked manifest file
        with self.assertRaises(ValueError):
            local_data.register_manifest(
                ws / "appendix" / "sources.csv",
                ws / "appendix" / "download_log.csv",
                claim_id="C1",
                title="Refused",
                url="https://portal.example.org/dataset/1",
                tier="Tier 1",
                files=["part_a.json"],
            )

        # 4. Legacy row without .manifest.json -> (False, [])
        manifest_path.unlink()
        is_m_legacy, legacy_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertEqual((is_m_legacy, legacy_errs), (False, []))

        # 5. Symlinked listed file -> P0-SYMLINK
        manifest_path.write_bytes(orig_manifest_bytes)
        ext_part = outside / "secret_part.json"
        ext_part.write_text("SECRET_PART\n", encoding="utf-8")
        part_a.unlink()
        _make_symlink(self, part_a, ext_part)
        is_m_partsym, partsym_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_partsym)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in partsym_errs), partsym_errs)

        # 6. Tampered manifest_sha256, sources.csv sha256 mismatch, malformed JSON, and traversal entry -> P0-MANIFEST / P0-SYMLINK
        part_a.unlink()
        part_a.write_bytes(part_a_bytes)
        tampered_row = dict(c1_row, sha256="0" * 64)
        is_m_row, row_errs = provenance.verify_manifest_row(ws, tampered_row, dl_shas, dl_names)
        self.assertTrue(is_m_row)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in row_errs), row_errs)

        orig_obj = json.loads(orig_manifest_bytes.decode("utf-8"))
        manifest_path.write_text(json.dumps({**orig_obj, "manifest_sha256": "1" * 64}), encoding="utf-8")
        is_m_sha, sha_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_sha)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in sha_errs), sha_errs)

        manifest_path.write_text(
            json.dumps({**orig_obj, "files": [{"file": "../sources.csv", "sha256": "2" * 64}]}),
            encoding="utf-8",
        )
        is_m_trav, trav_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_trav)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-SYMLINK" for e in trav_errs), trav_errs)

        manifest_path.write_text("{not-json", encoding="utf-8")
        is_m_bad, bad_errs = provenance.verify_manifest_row(ws, c1_row, dl_shas, dl_names)
        self.assertTrue(is_m_bad)
        self.assertTrue(any(codes.classify_message(e)[0] == "P0-MANIFEST" for e in bad_errs), bad_errs)


class TestTask2SourcesUpdateIntakeFetchLibAndB20(unittest.TestCase):
    """Task 2: sources-update CSV formula neutralization, intake --channel data collisions, fetch_lib redaction, B20."""

    def test_update_source_row_neutralizes_formulas_and_preserves_safe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "-flows.csv").write_text("a\n1\n", encoding="utf-8")
            src_csv = app / "sources.csv"
            local_data.register_local(data_dir / "-flows.csv", src_csv, "Tier 3", "Flows", claim_id="C1", relative_to=root)

            updated = local_data.update_source_row(
                src_csv,
                "C1",
                title="=CMD|'/C calc'!A0",
                data_as_of="=1+1",
                retrieved_utc="+SUM(A1)",
                url='=HYPERLINK("https://evil.example")',
            )
            self.assertEqual(updated["source_title"], "'=CMD|'/C calc'!A0")
            self.assertEqual(updated["data_as_of"], "'=1+1")
            self.assertEqual(updated["retrieved_utc"], "'+SUM(A1)")
            self.assertEqual(updated["url"], '\'=HYPERLINK("https://evil.example")')

            saved = local_data._read_rows(src_csv)[0]
            self.assertTrue(saved["source_title"].startswith("'="), saved)
            self.assertTrue(saved["data_as_of"].startswith("'="), saved)
            self.assertTrue(saved["retrieved_utc"].startswith("'+"), saved)
            self.assertTrue(saved["url"].startswith("'="), saved)

            # Local relative path starting with '-' uses safe_path_cell('./...') and resolves for --refresh-sha
            updated_rel = local_data.update_source_row(
                src_csv,
                "C1",
                title="Safe flows" + chr(0x202E),
                url="-flows.csv",
                data_as_of="2026-12-01",
                retrieved_utc="2026-12-01T00:00:00Z",
                refresh_sha=True,
                report_dir=data_dir,
            )
            self.assertEqual(updated_rel["url"], "./-flows.csv")
            self.assertEqual(updated_rel["source_title"], "Safe flows")
            self.assertEqual(updated_rel["sha256"], local_data.sha256_file(data_dir / "-flows.csv"))

    def test_intake_data_channel_handles_cross_subfolder_collisions_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "datos"
            (folder / "sub1").mkdir(parents=True)
            (folder / "sub2").mkdir(parents=True)
            (folder / "sub3").mkdir(parents=True)

            b1 = b"col1,col2\n1,2\n"
            b2 = b"col1,col2\n3,4\n"
            (folder / "sub1" / "data.csv").write_bytes(b1)
            (folder / "sub2" / "data.csv").write_bytes(b2)
            (folder / "sub3" / "data.csv").write_bytes(b1)

            app = root / "appendix"
            res = local_data.intake(folder, app, channel="data")
            self.assertEqual(res["rejected"], [], res)
            self.assertEqual(len(res["accepted"]), 3, res)

            sha2 = hashlib.sha256(b2).hexdigest()[:8]
            copied_names = sorted(p.name for p in (app / "data").iterdir())
            self.assertEqual(copied_names, sorted(["data.csv", f"data-{sha2}.csv"]))
            self.assertEqual((app / "data" / "data.csv").read_bytes(), b1)
            self.assertEqual((app / "data" / f"data-{sha2}.csv").read_bytes(), b2)

            src_rows = local_data._read_rows(app / "sources.csv")
            self.assertEqual(len(src_rows), 2)
            self.assertEqual(
                sorted(r["url"] for r in src_rows),
                sorted(["appendix/data/data.csv", f"appendix/data/data-{sha2}.csv"]),
            )
            att_rows = local_data._read_rows(app / "data_attempts.csv")
            self.assertEqual(len(att_rows), 2)

            # Re-running intake is idempotent
            res2 = local_data.intake(folder, app, channel="data")
            self.assertEqual(res2["rejected"], [])
            self.assertEqual(len(local_data._read_rows(app / "sources.csv")), 2)
            self.assertEqual(len(local_data._read_rows(app / "data_attempts.csv")), 2)

    def test_fetch_lib_scrubs_key_auth_pagetoken_preserving_benign_params(self) -> None:
        url = "https://api.example.org/v1?key=SECRET&auth=TOK&pageToken=PT1&q=ok"
        out = fetch_lib.scrub_url(url)
        for secret in ("SECRET", "TOK", "PT1"):
            self.assertNotIn(secret, out)
        self.assertIn("key=REDACTED", out)
        self.assertIn("auth=REDACTED", out)
        self.assertIn("pageToken=REDACTED", out)
        self.assertIn("q=ok", out)

        mixed_case = "https://api.example.org/v1?KEY=S1&Auth=S2&PAGETOKEN=S3&author=Jane&monkey=1&page=2"
        out_mc = fetch_lib.scrub_url(mixed_case)
        for secret in ("S1", "S2", "S3"):
            self.assertNotIn(secret, out_mc)
        self.assertIn("KEY=REDACTED", out_mc)
        self.assertIn("Auth=REDACTED", out_mc)
        self.assertIn("PAGETOKEN=REDACTED", out_mc)
        self.assertIn("author=Jane", out_mc)
        self.assertIn("monkey=1", out_mc)
        self.assertIn("page=2", out_mc)

        txt = fetch_lib.scrub_text("GET https://api.example.org/v1?key=SECRET&auth=TOK&pageToken=PT1&q=ok failed")
        for secret in ("SECRET", "TOK", "PT1"):
            self.assertNotIn(secret, txt)
        self.assertIn("q=ok", txt)
        self.assertNotIn("SECRET", provider_base.redact("https://api.example.org/v1?key=SECRET&auth=TOK&pageToken=PT1", env={}))

    def test_b20_local_data_usage_docstring_and_register_report_dir(self) -> None:
        doc = local_data.__doc__ or ""
        reg_lines = [ln for ln in doc.splitlines() if "local_data.py register " in ln]
        upd_lines = [ln for ln in doc.splitlines() if "local_data.py sources-update " in ln]
        self.assertEqual(len(reg_lines), 1, doc)
        self.assertEqual(len(upd_lines), 1, doc)
        self.assertIn("--report-dir", reg_lines[0])
        self.assertIn("--report-dir", upd_lines[0])

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            report_root = base / "study"
            data_file = report_root / "appendix" / "data" / "series.csv"
            data_file.parent.mkdir(parents=True)
            data_file.write_text("a\n1\n", encoding="utf-8")
            sources_elsewhere = base / "external" / "sources.csv"

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = local_data.main([
                    "register",
                    str(data_file),
                    "--sources",
                    str(sources_elsewhere),
                    "--tier",
                    "Tier 2",
                    "--title",
                    "Series",
                    "--report-dir",
                    str(report_root),
                ])
            self.assertEqual(rc, 0)
            saved = local_data._read_rows(sources_elsewhere)
            self.assertEqual(saved[0]["url"], "appendix/data/series.csv")


class TestTask3EpistemicFixes(unittest.TestCase):
    """Task 3: High-severity epistemic fixes (B1, B2, B3, B4)."""

    @staticmethod
    def _write_exe(bin_dir: Path, name: str, py_body: str) -> Path:
        bin_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            py_helper = bin_dir / f"_{name}_impl.py"
            py_helper.write_text(py_body, encoding="utf-8")
            cmd_path = bin_dir / f"{name}.cmd"
            cmd_path.write_text(f'@"{sys.executable}" -B "%~dp0_{name}_impl.py" %*\r\n', encoding="utf-8")
            return cmd_path
        exe_path = bin_dir / name
        exe_path.write_text(f"#!{sys.executable}\n" + py_body, encoding="utf-8")
        exe_path.chmod(0o755)
        return exe_path

    # ---- B1: formal_math.check_project preserves both stderr and stdout on lake build failure ----

    def test_b1_check_project_combines_stderr_and_stdout_on_build_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            formal_math.init_project(
                app,
                "broken_proof",
                theorem_name="main_claim",
                statement="(n : Nat) : n + 0 = n",
            )
            bin_dir = ws / "fake_bin"
            lean_bin = self._write_exe(
                bin_dir,
                "lean",
                "import sys\nif '--version' in sys.argv:\n    print('Lean (version 4.16.0)')\n    sys.exit(0)\n",
            )
            stderr_warn = "warning: lake build progress " + ("W" * 500)
            stdout_err = "Solution.lean:4:2: error: type mismatch between Nat.zero and Nat.succ"
            lake_bin = self._write_exe(
                bin_dir,
                "lake",
                "import sys\n"
                "if 'build' in sys.argv:\n"
                f"    sys.stderr.write({stderr_warn!r} + '\\n')\n"
                f"    sys.stdout.write({stdout_err!r} + '\\n')\n"
                "    sys.exit(1)\n"
                "sys.exit(0)\n",
            )
            env = {
                "PATH": str(bin_dir),
                "HOME": str(ws),
                "HEURISMA_LAKE": str(lake_bin),
                "HEURISMA_LEAN": str(lean_bin),
            }
            if os.name == "nt":
                for k in ("SYSTEMROOT", "COMSPEC"):
                    if os.environ.get(k):
                        env[k] = os.environ[k]
            res = formal_math.check_project(app, "broken_proof", env=env)
            self.assertEqual(res["status"], "failed_build", res)
            self.assertIn("Solution.lean:4:2: error: type mismatch", res["diagnostics"])
            self.assertIn("warning: lake build progress", res["diagnostics"])
            self.assertLessEqual(len(res["diagnostics"]), 1500)

    # ---- B2: preregister refutation_criteria, schema validation, CLI @file, digest compat, evaluate_refutation_criteria ----

    def test_b2_preregister_schema_validation_and_backwards_compatible_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_legacy = root / "legacy" / "appendix"
            rec_legacy = local_data.preregister(
                app_legacy,
                {"H0": "No difference.", "H1": "Positive effect."},
                "Run comparison.",
            )
            self.assertNotIn("refutation_criteria", rec_legacy)
            legacy_body = {
                k: rec_legacy[k]
                for k in ("sealed_utc", "hypotheses", "plan", "known_artifacts", "post_hoc")
                if k in rec_legacy
            }
            expected_legacy_sha = hashlib.sha256(
                json.dumps(legacy_body, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            self.assertEqual(rec_legacy["sha256"], expected_legacy_sha)

            # Sealed with refutation_criteria
            crit = [
                {
                    "hypothesis_id": "H1",
                    "metric": "p_value",
                    "op": ">=",
                    "threshold": 0.05,
                    "meaning": "refutes",
                }
            ]
            app_new = root / "with_crit" / "appendix"
            rec_new = local_data.preregister(
                app_new,
                {"H0": "No difference.", "H1": "Positive effect."},
                "Run comparison.",
                refutation_criteria=crit,
            )
            self.assertEqual(rec_new["refutation_criteria"], crit)
            self.assertEqual(rec_new["sha256"], local_data._prereg_digest(rec_new))

            # Tampering refutation_criteria after sealing fails check_preregistration SHA check
            saved_path = app_new / "preregistration.json"
            tampered = json.loads(saved_path.read_text(encoding="utf-8"))
            tampered["refutation_criteria"][0]["threshold"] = 0.99
            saved_path.write_text(json.dumps(tampered, indent=1), encoding="utf-8")
            p_errs, _ = prereg.check_preregistration(root / "with_crit", "", {}, level=2)
            self.assertTrue(any("sha256 mismatch" in e for e in p_errs), p_errs)

            # Invalid criteria schemas must raise ValueError
            bad_cases: list[object] = [
                "not-a-list",
                [{"hypothesis_id": "", "metric": "p", "op": ">=", "threshold": 0.05, "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "  ", "op": ">=", "threshold": 0.05, "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": "~=", "threshold": 0.05, "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": float("nan"), "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": True, "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": "0.05", "meaning": "refutes"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": 0.05, "meaning": "confirms"}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": 0.05}],
                [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": 0.05, "meaning": "refutes", "extra": 1}],
            ]
            for idx, bad in enumerate(bad_cases):
                with self.subTest(bad_idx=idx):
                    app_bad = root / f"bad_{idx}" / "appendix"
                    with self.assertRaises(ValueError):
                        local_data.preregister(
                            app_bad,
                            {"H0": "Null.", "H1": "Alt."},
                            "Plan.",
                            refutation_criteria=bad,  # type: ignore[arg-type]
                        )

    def test_b2_cli_refutation_criteria_inline_json_and_at_file_confinement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            secret_crit = outside / "secret_criteria.json"
            crit = [{"hypothesis_id": "H1", "metric": "effect", "op": "<=", "threshold": 0.0, "meaning": "refutes"}]
            secret_crit.write_text(json.dumps(crit), encoding="utf-8")

            # 1. Inline JSON string
            study1 = root / "study1"
            (study1 / "appendix").mkdir(parents=True)
            with contextlib.redirect_stdout(io.StringIO()):
                rc1 = local_data.main([
                    "prereg",
                    "--appendix", str(study1 / "appendix"),
                    "--h0", "No effect.",
                    "--h1", "Positive effect.",
                    "--plan", "Test effect.",
                    "--refutation-criteria", json.dumps(crit),
                ])
            self.assertEqual(rc1, 0)
            saved1 = json.loads((study1 / "appendix" / "preregistration.json").read_text(encoding="utf-8"))
            self.assertEqual(saved1["refutation_criteria"], crit)

            # 2. @file confined inside study2
            study2 = root / "study2"
            (study2 / "appendix").mkdir(parents=True)
            local_crit = study2 / "appendix" / "criteria.json"
            local_crit.write_text(json.dumps(crit), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = local_data.main([
                    "prereg",
                    "--appendix", str(study2 / "appendix"),
                    "--h0", "No effect.",
                    "--h1", "Positive effect.",
                    "--plan", "Test effect.",
                    "--refutation-criteria", f"@{local_crit}",
                ])
            self.assertEqual(rc2, 0)
            saved2 = json.loads((study2 / "appendix" / "preregistration.json").read_text(encoding="utf-8"))
            self.assertEqual(saved2["refutation_criteria"], crit)

            # 3. Symlinked @file inside study3 must be refused
            study3 = root / "study3"
            (study3 / "appendix").mkdir(parents=True)
            sym_crit = study3 / "appendix" / "sym_criteria.json"
            _make_symlink(self, sym_crit, secret_crit)
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc3 = local_data.main([
                    "prereg",
                    "--appendix", str(study3 / "appendix"),
                    "--h0", "No effect.",
                    "--h1", "Positive effect.",
                    "--plan", "Test effect.",
                    "--refutation-criteria", f"@{sym_crit}",
                ])
            self.assertEqual(rc3, 1, err_buf.getvalue())
            self.assertFalse((study3 / "appendix" / "preregistration.json").exists())

    @staticmethod
    def _report_positions(text: str) -> dict[str, int]:
        import re as _re

        pos: dict[str, int] = {}
        for label, pat in validate_report.REQUIRED_SECTIONS:
            m = _re.search(pat, text, flags=_re.MULTILINE | _re.IGNORECASE)
            if m:
                pos[label] = m.start()
        return pos

    @staticmethod
    def _build_report_text(
        *,
        verdict: str,
        matrix_rows: list[str],
        h0: str = "No effect.",
        h1: str = "Positive effect.",
        h2: str | None = None,
        falsifier_col: str = "Falsifier",
    ) -> str:
        hyps = f"**H₀:** {h0}\n**H₁:** {h1}"
        if h2 is not None:
            hyps += f"\n**H₂:** {h2}"
        return "\n".join([
            "# Study",
            "**As-Of Date:** 2026-12-07",
            "",
            "## 1. Executive Summary",
            "This study tests preregistered hypotheses with reproducible data and explicit falsification thresholds across all cohorts.",
            f"**Calibrated Verdict:** {verdict}",
            "",
            "## 2. Framing & Hypotheses",
            hyps,
            "",
            "## 3. Methodology & Evidence Standards",
            "Preregistered analysis executed cleanly with reproducible scripts.",
            "",
            "## 4. Findings",
            "Empirical findings from the primary dataset [@C1] and analysis [@C2] are reported across cohorts and metrics.",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Alternative explanations and boundary conditions were examined systematically.",
            "",
            "## 6. Claim-Evidence Matrix",
            f"| Claim | Discipline | Evidence | Tag | {falsifier_col} |",
            "| :- | :- | :- | :- | :- |",
            *matrix_rows,
            "",
            "## 7. Limitations & Open Questions",
            "Scope is bounded by the preregistered study sample.",
            "",
        ])

    def test_b2_evaluate_refutation_criteria_single_and_multi_hypothesis_review_focus_3(self) -> None:
        # 1. Single-hypothesis: triggered criterion + [Strong] supported verdict -> P4-PREREG-VERDICT error
        crit_single = [
            {"hypothesis_id": "H1", "metric": "subgroup.p_value", "op": ">=", "threshold": 0.05, "meaning": "refutes"}
        ]
        nums_triggered = {"subgroup": {"p_value": 0.42}}
        report_bad_single = self._build_report_text(
            verdict="The primary intervention succeeds cleanly. `[Strong]`",
            matrix_rows=[
                "| Primary intervention reduces risk | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if p >= 0.05 |",
                "| Secondary baseline holds | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Sensitivity fails |",
            ],
        )
        errs_single = prereg.evaluate_refutation_criteria(
            crit_single, nums_triggered, report_bad_single, self._report_positions(report_bad_single)
        )
        self.assertTrue(errs_single, "Triggered criterion with [Strong] single-hypothesis verdict must fail")
        self.assertEqual(codes.classify_message(errs_single[0])[0], "P4-PREREG-VERDICT", errs_single)

        # Single-hypothesis declared refuted (EN and ES) -> 0 errors
        for ok_verdict in (
            "H1 is refuted (p = 0.42 >= 0.05). `[Moderate]`",
            "H1 queda refutada (p = 0.42 >= 0.05). `[Moderada]`",
            "The evidence does not support H1 (not supported). `[Preliminary]`",
        ):
            rep_ok = self._build_report_text(
                verdict=ok_verdict,
                matrix_rows=[
                    "| Baseline holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Out-of-sample failure |",
                    "| Secondary check | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Fails |",
                ],
            )
            self.assertEqual(
                prereg.evaluate_refutation_criteria(crit_single, nums_triggered, rep_ok, self._report_positions(rep_ok)),
                [],
                ok_verdict,
            )

        # False-negative guard: "refutes the null" MUST NOT count as refuting H1!
        rep_null_trick = self._build_report_text(
            verdict="The result refutes the null hypothesis and confirms H1. `[Strong]`",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if p >= 0.05 |",
                "| Secondary check | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Fails |",
            ],
        )
        errs_null = prereg.evaluate_refutation_criteria(
            crit_single, nums_triggered, rep_null_trick, self._report_positions(rep_null_trick)
        )
        self.assertTrue(errs_null, "'refutes the null' must NOT satisfy H1 refutation!")
        self.assertEqual(codes.classify_message(errs_null[0])[0], "P4-PREREG-VERDICT", errs_null)

        # False-negative guard: "not refuted" and "Refuted if..." in Falsifier column MUST NOT satisfy refutation!
        rep_not_refuted = self._build_report_text(
            verdict="H1 is not refuted. `[Strong]`",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if p >= 0.05 |",
                "| Secondary check | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Fails |",
            ],
        )
        errs_not_ref = prereg.evaluate_refutation_criteria(
            crit_single, nums_triggered, rep_not_refuted, self._report_positions(rep_not_refuted)
        )
        self.assertTrue(errs_not_ref, "'not refuted' and Falsifier column must NOT satisfy refutation!")

        # Missing / non-numeric / non-triggered metrics skip cleanly; all 6 ops + Spanish keywords work
        self.assertEqual(
            prereg.evaluate_refutation_criteria(crit_single, None, report_bad_single, self._report_positions(report_bad_single)),
            [],
        )
        self.assertEqual(
            prereg.evaluate_refutation_criteria(
                crit_single, {"subgroup": {"p_value": "n/a"}, "other": "2026-12-07"}, report_bad_single, self._report_positions(report_bad_single)
            ),
            [],
        )
        self.assertEqual(
            prereg.evaluate_refutation_criteria(
                crit_single, {"subgroup": {"p_value": 0.01}}, report_bad_single, self._report_positions(report_bad_single)
            ),
            [],
        )
        for op_sym, val in (("<", 0.01), ("<=", 0.05), (">", 0.1), (">=", 0.05), ("==", 0.05), ("!=", 0.1)):
            c_op = [{"hypothesis_id": "H1", "metric": "m", "op": op_sym, "threshold": 0.05, "meaning": "refutes"}]
            self.assertTrue(
                prereg.evaluate_refutation_criteria(c_op, {"m": val}, report_bad_single, self._report_positions(report_bad_single)),
                (op_sym, val),
            )
        for es_kw in ("falsada", "rechazada", "no respaldada", "refutado"):
            rep_es = self._build_report_text(
                verdict=f"La hipótesis H1 queda {es_kw}. `[Preliminar]`",
                matrix_rows=[
                    "| Baseline | Economics | Dataset [@C1] | `[Strong]` | Out-of-sample |",
                    "| Secondary | Economics | Analysis [@C2] | `[Moderate]` | Fails |",
                ],
            )
            self.assertEqual(
                prereg.evaluate_refutation_criteria(crit_single, nums_triggered, rep_es, self._report_positions(rep_es)),
                [],
                es_kw,
            )

        # 2. Review Focus #3 (multi-hypothesis): H1 [Strong] supported, H2 has triggered refutation criterion
        crit_multi = [
            {"hypothesis_id": "H1", "metric": "h1_p", "op": ">=", "threshold": 0.05, "meaning": "refutes"},
            {"hypothesis_id": "H2", "metric": "h2_r2", "op": "<", "threshold": 0.5, "meaning": "refutes"},
        ]
        nums_multi = {"h1_p": 0.001, "h2_r2": 0.12}

        # 2a. H2 claims [Strong] supported -> MUST emit P4-PREREG-VERDICT error
        rep_h2_bad = self._build_report_text(
            verdict="H1 is confirmed; H2 is supported too. `[Strong]`",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                "| H2: Secondary prediction is supported | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h2_r2 < 0.5 |",
            ],
            h2="Secondary prediction holds.",
        )
        errs_h2_bad = prereg.evaluate_refutation_criteria(
            crit_multi, nums_multi, rep_h2_bad, self._report_positions(rep_h2_bad)
        )
        self.assertEqual(len(errs_h2_bad), 1, errs_h2_bad)
        self.assertEqual(codes.classify_message(errs_h2_bad[0])[0], "P4-PREREG-VERDICT", errs_h2_bad)
        self.assertIn("H2", errs_h2_bad[0])

        # 2b. H2 explicitly states refuted while H1 remains [Strong] supported -> MUST emit 0 errors!
        rep_h2_ok = self._build_report_text(
            verdict="H1 is confirmed `[Strong]`, while H2 is refuted.",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                "| H2: Secondary prediction is refuted (h2_r2 = 0.12 < 0.5) | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Refuted if h2_r2 < 0.5 |",
            ],
            h2="Secondary prediction holds.",
        )
        errs_h2_ok = prereg.evaluate_refutation_criteria(
            crit_multi, nums_multi, rep_h2_ok, self._report_positions(rep_h2_ok)
        )
        self.assertEqual(errs_h2_ok, [], errs_h2_ok)

        # 2b-bis. Cross-mention in H1's row ("distinct from H2") must not pollute H2's lookup when H2 has its own row
        rep_h2_cross = self._build_report_text(
            verdict="H1 is confirmed `[Strong]`, while H2 is refuted.",
            matrix_rows=[
                "| H1: Primary effect holds (independent of H2) | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                "| H2: Secondary prediction is refuted | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Refuted if h2_r2 < 0.5 |",
            ],
            h2="Secondary prediction holds.",
        )
        self.assertEqual(
            prereg.evaluate_refutation_criteria(crit_multi, nums_multi, rep_h2_cross, self._report_positions(rep_h2_cross)),
            [],
        )

        # 2c. H2 states "does not support" -> MUST emit 0 errors!
        rep_h2_dns = self._build_report_text(
            verdict="H1 is confirmed `[Strong]`, while the evidence does not support H2.",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                "| H2: Evidence does not support secondary prediction | Economics | Analysis [@C2] (Tier 2) | `[Preliminary]` | Refuted if h2_r2 < 0.5 |",
            ],
            h2="Secondary prediction holds.",
        )
        self.assertEqual(
            prereg.evaluate_refutation_criteria(crit_multi, nums_multi, rep_h2_dns, self._report_positions(rep_h2_dns)),
            [],
        )

        # 2d. Multi-hypothesis fallback to Section 1 verdict when H2 is not in Section 6
        rep_sec1_multi_ok = self._build_report_text(
            verdict="H1 is strongly supported `[Strong]`, whereas H2 is refuted.",
            matrix_rows=[
                "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                "| Baseline data check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Check fails |",
            ],
            h2="Secondary prediction holds.",
        )
        self.assertEqual(
            prereg.evaluate_refutation_criteria(
                crit_multi, nums_multi, rep_sec1_multi_ok, self._report_positions(rep_sec1_multi_ok)
            ),
            [],
        )

    def test_b2_evaluate_refutation_criteria_plural_headers_italics_and_fronted_clauses(self) -> None:
        crit_h1 = [{"hypothesis_id": "H1", "metric": "p", "op": ">=", "threshold": 0.05, "meaning": "refutes"}]
        crit_multi = [
            {"hypothesis_id": "H1", "metric": "h1_p", "op": ">=", "threshold": 0.05, "meaning": "refutes"},
            {"hypothesis_id": "H2", "metric": "h2_r2", "op": "<", "threshold": 0.5, "meaning": "refutes"},
        ]
        nums_multi = {"h1_p": 0.001, "h2_r2": 0.12}

        # Finding 1: plural falsifier/criteria headers must still be excluded from body_text
        for header in (
            "Falsifiers",
            "Key Falsifiers",
            "Refutation Criteria",
            "Falsificadores",
            "Criterios de refutación",
        ):
            with self.subTest(finding="plural_header", header=header):
                rep_plural = self._build_report_text(
                    verdict="H1 is supported. `[Strong]`",
                    falsifier_col=header,
                    matrix_rows=[
                        "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if p >= 0.05 |",
                        "| Baseline check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Sensitivity fails |",
                    ],
                )
                errs = prereg.evaluate_refutation_criteria(
                    crit_h1, {"p": 0.25}, rep_plural, self._report_positions(rep_plural)
                )
                self.assertEqual(len(errs), 1, f"Header {header!r} leaked falsifier cell: {errs!r}")
                self.assertEqual(codes.classify_message(errs[0])[0], "P4-PREREG-VERDICT", errs)

        # Finding 2: italic Markdown _H2_ / _H₁_ in Section 6 matches, while foo_H2 / H2_bar are rejected
        for row_prefix in ("_H2_: Secondary prediction is refuted", "*_H₂_*: Secondary prediction is refuted"):
            with self.subTest(finding="italic_sec6", row_prefix=row_prefix):
                rep_italic_h2 = self._build_report_text(
                    verdict="H1 succeeds cleanly. `[Strong]`",
                    matrix_rows=[
                        "| _H₁_: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                        f"| {row_prefix} | Economics | Analysis [@C2] (Tier 2) | `[Moderate]` | Refuted if h2_r2 < 0.5 |",
                    ],
                    h2="Secondary prediction holds.",
                )
                self.assertEqual(
                    prereg.evaluate_refutation_criteria(
                        crit_multi, nums_multi, rep_italic_h2, self._report_positions(rep_italic_h2)
                    ),
                    [],
                    row_prefix,
                )
        with self.subTest(finding="italic_h1_sec6"):
            rep_italic_h1_ok = self._build_report_text(
                verdict="Secondary claims succeed. `[Strong]`",
                matrix_rows=[
                    "| _H₁_: Primary effect is refuted | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Refuted if p >= 0.05 |",
                    "| Baseline check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Fails |",
                ],
            )
            self.assertEqual(
                prereg.evaluate_refutation_criteria(
                    crit_h1, {"p": 0.25}, rep_italic_h1_ok, self._report_positions(rep_italic_h1_ok)
                ),
                [],
            )
        with self.subTest(finding="ident_substrings"):
            hyp_h2 = prereg._hypothesis_pattern("H2")
            for ident in ("foo_H2", "H2_bar", "var_H_2", "H_2_col", "_foo_H2_", "_H2_suffix"):
                self.assertIsNone(hyp_h2.search(ident), f"{ident!r} must not match H2")
            hyp_h1 = prereg._hypothesis_pattern("H1")
            self.assertIsNone(hyp_h1.search("_H₁₂_"))

        # Finding 3: multi-hypothesis Section 1 fallback with fronted concessive clauses and `and <subject> <verb> H2`
        for ok_sec1 in (
            "Although H2 is refuted, H1 is strongly supported `[Strong]`.",
            "While H2 is refuted, H1 is supported `[Strong]`.",
            "H1 is confirmed `[Strong]` and we reject H2.",
            "Aunque H2 queda refutada, H1 queda respaldada `[Fuerte]`.",
            "H1 and H2 are refuted.",
        ):
            with self.subTest(finding="sec1_fronted_and", verdict=ok_sec1):
                rep_sec1 = self._build_report_text(
                    verdict=ok_sec1,
                    matrix_rows=[
                        "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if h1_p >= 0.05 |",
                        "| Baseline check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Fails |",
                    ],
                    h2="Secondary prediction holds.",
                )
                self.assertEqual(
                    prereg.evaluate_refutation_criteria(
                        crit_multi, nums_multi, rep_sec1, self._report_positions(rep_sec1)
                    ),
                    [],
                    ok_sec1,
                )
        with self.subTest(finding="sec1_fronted_bad"):
            rep_fronted_bad = self._build_report_text(
                verdict="Although H2 is supported `[Moderate]`, H1 is refuted.",
                matrix_rows=[
                    "| H1: Primary effect is refuted | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Refuted if h1_p >= 0.05 |",
                    "| Baseline check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Fails |",
                ],
                h2="Secondary prediction holds.",
            )
            errs_fronted = prereg.evaluate_refutation_criteria(
                crit_multi, nums_multi, rep_fronted_bad, self._report_positions(rep_fronted_bad)
            )
            self.assertEqual(len(errs_fronted), 1, errs_fronted)
            self.assertEqual(codes.classify_message(errs_fronted[0])[0], "P4-PREREG-VERDICT", errs_fronted)
        # Active negated refutation ("does not refute", "failed to reject") must NOT count as refuted!
        for neg_verdict in (
            "The evidence does not refute H1. `[Strong]`",
            "The analysis failed to reject H1. `[Moderate]`",
        ):
            with self.subTest(finding="negated_active_refutation", verdict=neg_verdict):
                rep_neg = self._build_report_text(
                    verdict=neg_verdict,
                    matrix_rows=[
                        "| H1: Primary effect holds | Economics | Dataset [@C1] (Tier 1) | `[Strong]` | Refuted if p >= 0.05 |",
                        "| Baseline check | Economics | Dataset [@C1] (Tier 1) | `[Moderate]` | Fails |",
                    ],
                )
                errs_neg = prereg.evaluate_refutation_criteria(
                    crit_h1, {"p": 0.25}, rep_neg, self._report_positions(rep_neg)
                )
                self.assertEqual(len(errs_neg), 1, neg_verdict)
                self.assertEqual(codes.classify_message(errs_neg[0])[0], "P4-PREREG-VERDICT", errs_neg)

    def test_b2_validate_report_full_wires_refutation_criteria_and_prompts_synced(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            (ws / "appendix" / "preregistration.json").unlink(missing_ok=True)
            saved_out = (ws / "appendix" / "output.txt").read_bytes()
            saved_num = (ws / "appendix" / "numbers.json").read_bytes()
            (ws / "appendix" / "output.txt").unlink()
            (ws / "appendix" / "numbers.json").unlink()
            local_data.preregister(
                ws / "appendix",
                {"H0": "No difference between hybrid and office sites.", "H1": "Hybrid changes output."},
                "Exact stratified permutation tests.",
                refutation_criteria=[
                    {"hypothesis_id": "H1", "metric": "pr_pool_p", "op": ">", "threshold": 0.05, "meaning": "refutes"}
                ],
            )
            (ws / "appendix" / "output.txt").write_bytes(saved_out)
            (ws / "appendix" / "numbers.json").write_bytes(saved_num)

            # pr_pool_p in golden numbers.json is 0.1804 (> 0.05), while golden report does not declare H1 refuted
            errs, _ = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            verdict_errs = [e for e in errs if codes.classify_message(e)[0] == "P4-PREREG-VERDICT"]
            self.assertTrue(verdict_errs, f"Expected P4-PREREG-VERDICT from validate_report_full; got errs={errs!r}")

            # Also works when sources.csv has no rows (else branch of validate_report_full)
            (ws / "appendix" / "sources.csv").write_text(
                "claim_id,source_title,url,tier,accessed_date,data_as_of,kind\n",
                encoding="utf-8",
            )
            errs_nosrc, _ = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            self.assertTrue(
                any(codes.classify_message(e)[0] == "P4-PREREG-VERDICT" for e in errs_nosrc),
                errs_nosrc,
            )
        finally:
            tmp.cleanup()

        # Check prompts & validator-codes sync
        for rel in (
            "skills/heurisma/references/agents/reviewer.md",
            "skills/heurisma/references/agents/source-verifier.md",
            "agents/heurisma-reviewer.md",
            "agents/heurisma-source-verifier.md",
        ):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("refutation_criteria", txt, rel)
        self.assertIn("P4-PREREG-VERDICT", (REPO_ROOT / "skills/heurisma/references/validator-codes.md").read_text(encoding="utf-8"))

    # ---- B3: V5a verifies _file_sha256 on own-computation local paths without --reproduce ----

    def test_b3_v5a_verifies_own_computation_sha256_without_reproduce(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            analysis = ws / "appendix" / "analysis.py"
            real_sha = hashlib.sha256(analysis.read_bytes()).hexdigest()
            src_csv = ws / "appendix" / "sources.csv"
            with src_csv.open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            cols = list(rows[0].keys())
            if "sha256" not in cols:
                cols.append("sha256")
            for r in rows:
                if r["claim_id"] == "C4":
                    r["sha256"] = real_sha
                else:
                    r.setdefault("sha256", "")
            with src_csv.open("w", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
                w.writeheader()
                w.writerows(rows)

            # Matching own-computation SHA passes cleanly (without --reproduce)
            errs_ok, _ = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            self.assertEqual(errs_ok, [], errs_ok)

            # Mutate appendix/analysis.py -> MUST fail with P0-SHA without --reproduce!
            analysis.write_text(analysis.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            errs_bad, _ = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            sha_errs = [e for e in errs_bad if codes.classify_message(e)[0] == "P0-SHA" and "analysis.py" in e]
            self.assertTrue(sha_errs, f"Expected P0-SHA for tampered own-computation script; got errs={errs_bad!r}")

            # Delete appendix/analysis.py -> missing file with declared SHA is caught (warning L2, error L3)
            analysis.unlink()
            _, warns_missing = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            self.assertTrue(
                any(codes.classify_message(w)[0] == "P0-SHA" and "not found" in w for w in warns_missing),
                warns_missing,
            )
        finally:
            tmp.cleanup()

        # Existing examples (level2-study without SHA on C2, level3-euclid-lame with full SHAs) pass cleanly
        for ex_name, lvl in (("level2-study", 2), ("level3-euclid-lame", 3)):
            ex_dir = REPO_ROOT / "examples" / ex_name
            ex_errs, _ = validate_report.validate_report_full(
                (ex_dir / "report.md").read_text(encoding="utf-8"), level=lvl, report_dir=ex_dir
            )
            self.assertEqual(ex_errs, [], f"{ex_name} failed at level {lvl}: {ex_errs!r}")

    # ---- B4: qa_checks Check 4 returns REVIEW when formal_proofs.csv exists and lake is missing ----

    def test_b4_qa_checks_check4_returns_review_when_lake_missing(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        study = Path(tmp.name) / "euclid"
        shutil.copytree(REPO_ROOT / "examples" / "level3-euclid-lame", study)
        with mock.patch.object(formal_math, "find_lake", return_value=(None, None)):
            checks = qa_checks.run_checks(study / "report.md", level=3, reproduce=True, reproduce_lean=True)
        by_n = {c["n"]: c for c in checks}
        self.assertEqual(by_n[4]["status"], "REVIEW", by_n[4])
        self.assertTrue(any("lake is not installed" in ev for ev in by_n[4]["evidence"]), by_n[4])

        # If reproduce() fails AND lake is missing, Check 4 must still return FAIL
        (study / "appendix" / "output.txt").write_text("tampered\n", encoding="utf-8")
        with mock.patch.object(formal_math, "find_lake", return_value=(None, None)):
            checks_fail = qa_checks.run_checks(study / "report.md", level=3, reproduce=True, reproduce_lean=True)
        by_n_fail = {c["n"]: c for c in checks_fail}
        self.assertEqual(by_n_fail[4]["status"], "FAIL", by_n_fail[4])


class TestTask4CoreFixes(unittest.TestCase):
    """Task 4: Numeric closure, HTML/excluded check, SKILL.md B7, and GATE_HASH_VERSION = 3."""

    def test_b5_multi_comma_integers_in_numeric_closure(self) -> None:
        self.assertEqual(numeric._signed_values("1,999,000"), {"1999000"})
        self.assertEqual(numeric._signed_values("1,234,567.89"), {"1234567.89"})
        self.assertEqual(numeric._signed_values("-12,345,678"), {"-12345678"})

        raw, norm = numeric._closure_haystack(
            "total_pairs=1999000 revenue=1234567.89 delta=-12345678\n",
            None,
        )
        self.assertEqual(
            numeric._untraced_in("| 1,999,000 | 1,234,567.89 | -12,345,678 |", raw, norm, set()),
            [],
        )

        # Must not split 1,999,000 into 1,999 and falsely match an unrelated 1,999
        raw_small, norm_small = numeric._closure_haystack("small_count=1999\n", None)
        self.assertEqual(
            numeric._untraced_in("| 1,999,000 |", raw_small, norm_small, set()),
            ["1,999,000"],
        )

    def test_b6_last_digit_rounding_tolerance(self) -> None:
        self.assertTrue(numeric._matches_with_rounding("2.0700", (2.07003,)))
        self.assertTrue(numeric._matches_with_rounding("3.14", (3.14159,)))
        self.assertTrue(numeric._matches_with_rounding("-0.13", (-0.1287,)))
        self.assertTrue(numeric._matches_with_rounding("18.3%", (18.34,)))
        self.assertTrue(numeric._matches_with_rounding("18.3%", (0.1834,)))

        self.assertFalse(numeric._matches_with_rounding("2.0800", (2.07003,)))
        self.assertFalse(numeric._matches_with_rounding("-0.13", (0.1287,)))
        self.assertFalse(numeric._matches_with_rounding("0.01", (-0.009,)))
        self.assertFalse(numeric._matches_with_rounding("18.3%", (18.40,)))
        self.assertFalse(numeric._matches_with_rounding("18.3%", (0.1840,)))
        self.assertFalse(numeric._matches_with_rounding("0.183", (18.34,)))
        self.assertFalse(numeric._matches_with_rounding("3", (3.14,)))
        self.assertFalse(numeric._matches_with_rounding("18%", (18.4,)))

        raw, norm = numeric._closure_haystack("slope=2.07003 pi=3.14159 share=0.1834 small_pct=0.183%\n", None)
        self.assertEqual(numeric._untraced_in("| 2.0700 | 3.14 | 18.3% |", raw, norm, set()), [])
        self.assertEqual(numeric._untraced_in("| 2.0800 |", raw, norm, set()), ["2.0800"])

        # Haystack with explicit 0.183% must NOT scale x100 to falsely match 18.3%
        raw_pct, norm_pct = numeric._closure_haystack("small_pct=0.183%\n", None)
        self.assertEqual(numeric._untraced_in("| 18.3% |", raw_pct, norm_pct, set()), ["18.3%"])
        raw_big_pct, norm_big_pct = numeric._closure_haystack("big_pct=18.34%\n", None)
        self.assertEqual(numeric._untraced_in("| 0.183 |", raw_big_pct, norm_big_pct, set()), [])

    def test_b12_verdict_stats_excludes_versions_and_math_constants(self) -> None:
        v1 = "Lean 4 and Python 3.9 in Stage 6, Level 3, Tier 1, Section 7 show 12 ln(2), ln(2), and log(2) `[Strong]`."
        self.assertEqual(numeric._verdict_stats(v1), (1, 0))

        v2 = "Lean 4.16.0 proves constant 12 ln(2) / pi^2 with slope {{num:s}} and residual 0.04 `[Strong]`."
        self.assertEqual(numeric._verdict_stats(v2), (1, 2))

        v3 = "Both a(k-1) and T(n − 3) reach gain (12.5%) at N(50) in Tier 1 `[Moderate]`."
        self.assertEqual(numeric._verdict_stats(v3), (1, 2))

    def test_b11_html_links_to_excluded_pdf_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            papers_dir = app / "data" / "papers"
            papers_dir.mkdir(parents=True)
            (app / "papers.csv").write_text("doi,title\n10.1/a,Paper A\n", encoding="utf-8")
            sha = "a" * 64
            (papers_dir / contracts.WITHHELD_MANIFEST.split("/")[-1]).write_text(
                f"file,sha256,reason\npaper.pdf,{sha},licensing\npaper one.pdf,{sha},licensing\n",
                encoding="utf-8",
            )
            base_html = (
                '<!DOCTYPE html><html lang="en"><body>'
                "<h2>1. Executive Summary</h2><h2>2. Framing &amp; Hypotheses</h2>"
                "<h2>3. Methodology &amp; Evidence Standards</h2><h2>4. Findings</h2>"
                "<h2>5. Counter-Evidence &amp; Alternative Explanations</h2><h2>6. Claim-Evidence Matrix</h2>"
                "<h2>7. Limitations &amp; Open Questions</h2>"
                "{extra}</body></html>"
            )
            html_path = root / "report.html"

            for bad_tag in (
                '<p><a href="appendix/data/papers/paper.pdf">PDF</a></p>',
                '<p><a href="appendix/data/papers/paper%20one.pdf">PDF</a></p>',
                '<p><iframe src="./appendix/data/../data/papers/paper.pdf?dl=1#page=2"></iframe></p>',
            ):
                with self.subTest(bad_tag=bad_tag):
                    html_path.write_text(base_html.format(extra=bad_tag), encoding="utf-8")
                    errs, _ = html_checks.validate_html_full(html_path)
                    self.assertTrue(any("paper" in e and "withheld" in e.lower() for e in errs), errs)

            # Plain <code> mention or unrelated file link is allowed
            html_path.write_text(
                base_html.format(
                    extra='<p><code>appendix/data/papers/paper.pdf</code> <a href="appendix/data/papers/other.pdf">ok</a></p>'
                ),
                encoding="utf-8",
            )
            errs_ok, _ = html_checks.validate_html_full(html_path)
            self.assertEqual(errs_ok, [], errs_ok)

            # Symlinked EXCLUDED.csv escaping report_dir must not be read
            outside = root.parent / "outside_excluded.csv"
            outside.write_text(f"file,sha256,reason\next_leak.pdf,{sha},licensing\n", encoding="utf-8")
            excl_path = papers_dir / "EXCLUDED.csv"
            excl_path.unlink()
            _make_symlink(self, excl_path, outside)
            html_path.write_text(base_html.format(extra='<p><a href="appendix/data/papers/ext_leak.pdf">x</a></p>'), encoding="utf-8")
            errs_sym, _ = html_checks.validate_html_full(html_path)
            self.assertFalse(any("ext_leak.pdf" in e for e in errs_sym), errs_sym)

    def test_b19_load_render_module_is_cached(self) -> None:
        html_checks._load_render_module.cache_clear()
        with mock.patch.object(importlib.util, "spec_from_file_location", wraps=importlib.util.spec_from_file_location) as spy:
            m1 = html_checks._load_render_module()
            m2 = html_checks._load_render_module()
            self.assertIs(m1, m2)
            self.assertEqual(spy.call_count, 1)
            self.assertGreaterEqual(html_checks._load_render_module.cache_info().hits, 1)

    def test_b17_gate_hash_v3_and_v2_nonblocking_compat(self) -> None:
        self.assertEqual(contracts.GATE_HASH_VERSION, 3)

        base_md = "\n".join([
            "# Title",
            "",
            "## 1. Executive Summary",
            "Verdict text.",
            "",
            "## 4. Findings",
            "Finding text [@C1] `[Moderate]`.",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Counter text.",
            "",
            "## 6. Claim-Evidence Matrix",
            "| Claim | Dis | Ev | Tag | Falsifier |",
            "| :- | :- | :- | :- | :- |",
            "| C | D | E [@C1] | `[Moderate]` | F |",
            "",
            "## 7. Limitations & Open Questions",
            "- Base limitation prose in Section 7.",
            "",
        ])
        sv_block = (
            "<!-- sv-disclosure -->\n"
            "- `appendix/gates/source_verifier.md`, C1 `[known-limitation]`: data_as_of origin is undocumented.\n"
            "<!-- /sv-disclosure -->\n"
        )
        qa_block = (
            "<!-- qa-disclosure -->\n"
            "- check 3 [known-limitation]: verdict numbers come from the cited external trial.\n"
            "<!-- /qa-disclosure -->\n"
        )
        base_sec7 = gates.normalized_section7_for_sv(base_md)
        self.assertEqual(base_sec7, gates.normalized_section7_for_sv(base_md + "\n" + sv_block))
        self.assertEqual(base_sec7, gates.normalized_section7_for_sv(base_md + "\n" + sv_block + "\n" + qa_block))
        self.assertNotEqual(base_sec7, gates.normalized_section7_for_sv(base_md.replace("Base limitation prose", "Changed limitation prose")))

        # Smuggled table/tag/citation/short/unclosed sv-disclosure stays in the hash
        for bad_block in (
            "<!-- sv-disclosure -->\n- C1 [known-limitation]: claim holds `[Strong]`.\n<!-- /sv-disclosure -->\n",
            "<!-- sv-disclosure -->\n| smuggled | table |\n<!-- /sv-disclosure -->\n",
            "<!-- sv-disclosure -->\n- C1 [known-limitation]: ok\n<!-- /sv-disclosure -->\n",
            "<!-- sv-disclosure -->\n- C1 [known-limitation]: unclosed disclosure without end marker.\n",
        ):
            self.assertNotEqual(base_sec7, gates.normalized_section7_for_sv(base_md + "\n" + bad_block), bad_block)

        # Workspace gate_hash & Review Focus #4: v3 vs v2 compatibility under --strict
        tmp, ws = M.fresh_workspace()
        self.addCleanup(tmp.cleanup)

        # Re-stamp source_verifier with v3 hash
        sv_path = ws / "appendix" / "gates" / "source_verifier.md"
        v3_hash = gates.gate_hash(ws, "source_verifier")
        v2_hash = gates._gate_hash_v2(ws, "source_verifier")
        v1_hash = gates.gate_hash(ws, "source_verifier", legacy=True)
        self.assertEqual(len({v3_hash, v2_hash, v1_hash}), 3)

        # Move showcase's SV disclosure into <!-- sv-disclosure --> and re-stamp v3
        rep_path = ws / "report.md"
        rep_txt = rep_path.read_text(encoding="utf-8")
        old_sv_lines = (
            "  - `appendix/gates/source_verifier.md`, C3 `[known-limitation]`: the title names the journal version while only the NBER page was read.\n"
            "  - `appendix/gates/source_verifier.md`, C1 `[known-limitation]`: the `data_as_of` value has no documented origin.\n"
            "  - `appendix/gates/source_verifier.md`, C4 `[known-limitation]`: the report's own computation is held at Tier 2 by the convention that caps own code at Tier 2 rather than by the definition in Section 3."
        )
        self.assertIn(old_sv_lines, rep_txt)
        new_sv_lines = "<!-- sv-disclosure -->\n" + old_sv_lines + "\n<!-- /sv-disclosure -->"
        rep_path.write_text(rep_txt.replace(old_sv_lines, new_sv_lines), encoding="utf-8")
        v3_before_edit = gates.gate_hash(ws, "source_verifier")
        # Editing inside <!-- sv-disclosure --> MUST NOT change v3 hash
        rep_path.write_text(
            rep_path.read_text(encoding="utf-8").replace(
                "data_as_of` value has no documented origin.",
                "data_as_of` value comes from the prompt metadata only.",
            ),
            encoding="utf-8",
        )
        self.assertEqual(gates.gate_hash(ws, "source_verifier"), v3_before_edit)

        # Stamp v3 and check validation passes cleanly
        sv_path.write_text(
            re.sub(r"REVIEWED-SHA256: [0-9a-f]{64}", f"REVIEWED-SHA256: {v3_before_edit}", sv_path.read_text(encoding="utf-8"), count=1),
            encoding="utf-8",
        )
        qa_path = ws / "appendix" / "gates" / "qa.md"
        qa_path.write_text(
            re.sub(r"REVIEWED-SHA256: [0-9a-f]{64}", f"REVIEWED-SHA256: {gates.gate_hash(ws, 'qa')}", qa_path.read_text(encoding="utf-8"), count=1),
            encoding="utf-8",
        )
        errs_v3, warns_v3 = validate_report.validate_report_full(rep_path.read_text(encoding="utf-8"), level=2, report_dir=ws)
        self.assertEqual(errs_v3, [], errs_v3)
        self.assertFalse(any("GATE_HASH_VERSION=2" in w for w in warns_v3), warns_v3)

        # Editing ordinary Section 7 prose MUST invalidate v3 source_verifier hash
        rep_path.write_text(
            rep_path.read_text(encoding="utf-8").replace(
                "Accepted findings of the two gates are recorded below",
                "Edited Section 7 prose outside disclosure",
            ),
            encoding="utf-8",
        )
        _, warns_prose = validate_report.validate_report_full(rep_path.read_text(encoding="utf-8"), level=2, report_dir=ws)
        self.assertTrue(any("reviewed an earlier version" in w for w in warns_prose), warns_prose)

        # Review Focus #4: frozen v2 copy (untouched showcase-hybrid-work) passes --strict with non-blocking [accepted] notice
        tmp2, ws_v2 = M.fresh_workspace()
        self.addCleanup(tmp2.cleanup)
        errs_v2, warns_v2 = validate_report.validate_report_full((ws_v2 / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws_v2)
        self.assertEqual(errs_v2, [], errs_v2)
        v2_notices = [w for w in warns_v2 if "GATE_HASH_VERSION=2" in w]
        self.assertEqual(len(v2_notices), 1, warns_v2)
        self.assertTrue(v2_notices[0].startswith("[accepted] "), v2_notices[0])
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPTS_DIR / "validate_report.py"),
                str(ws_v2 / "report.md"),
                "--level",
                "2",
                "--html",
                str(ws_v2 / "report.html"),
                "--strict",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[accepted]", proc.stderr)

    def test_b7_skill_md_documents_post_review_prefix_and_sv_disclosure(self) -> None:
        skill_md = (REPO_ROOT / "skills" / "heurisma" / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(len(skill_md.splitlines()), 275)
        self.assertIn("<!-- sv-disclosure -->", skill_md)
        self.assertIn("12-hex", skill_md)
        self.assertIn("Post-review changes", skill_md)
        self.assertIn("ANALYSIS-SHA256", skill_md)
        self.assertIn("FORMAL-SHA256", skill_md)

    def test_b17_v2_notice_and_b11_withheld_link_codes_and_sv_disclosure_strip(self) -> None:
        from checks.codes import classify_message
        import render_report

        code_v2, file_v2 = classify_message(
            "[accepted] Legacy GATE_HASH_VERSION=2 source_verifier hash — re-stamp with --gate-header source_verifier to upgrade to v3."
        )
        self.assertEqual((code_v2, file_v2), ("GATE-BINDING", "appendix/gates/source_verifier.md"))

        code_b11, file_b11 = classify_message(
            "report.html links to withheld file 'appendix/data/papers/paper.pdf' listed in appendix/data/papers/EXCLUDED.csv."
        )
        self.assertEqual((code_b11, file_b11), ("HTML-WITHHELD", "report.html"))

        html = render_report.render_html(
            "# Title\n\n## 7. Limitations & Open Questions\n\n"
            "<!-- sv-disclosure -->\nSource verifier note kept visible.\n<!-- /sv-disclosure -->\n"
        )
        self.assertIn("Source verifier note kept visible.", html)
        self.assertNotIn("sv-disclosure", html)


class TestTask5DiscoveryPapersAndFormalFixes(unittest.TestCase):
    """TDD tests for Task 5: B8, B9, B10, B14, B15, B16, B18."""

    def test_b8_b9_conjecture_wls_and_se_aware_evaluate(self) -> None:
        import conjecture

        # Clean linear relation y = 2 * x + 1 with one huge outlier that has huge SE=50.0
        rows = [{"x": float(i), "y": 2.0 * i + 1.0, "se": 0.05} for i in range(1, 21)]
        rows[5]["y"] = 80.0
        rows[5]["se"] = 50.0
        res = conjecture.discover_laws(
            rows,
            "y",
            ["x"],
            se_col="se",
            falsifier_at={"x": 25.0},
        )
        self.assertEqual(res.get("se_col"), "se")
        self.assertIn("noise_floor_se", res)
        best_pred = float(res["falsifier_struct"]["predicted"])
        # Without WLS the outlier pulls prediction far off 51.0; WLS keeps it close to 51.0
        self.assertAlmostEqual(best_pred, 51.0, delta=3.0)

        with tempfile.TemporaryDirectory() as td:
            out = conjecture.seal_conjectures(Path(td), res)
            tol = float(res["falsifier_struct"]["tolerance"])
            # Observed deviates by tol + 0.5, which exceeds auto tol but is within 2 * obs_se (obs_se = tol + 2.0)
            obs_se = tol + 2.0
            rc = conjecture.main(
                ["evaluate", str(out), "--observed", str(best_pred + tol + 0.5), "--se", str(obs_se)]
            )
            self.assertEqual(rc, 0)

    def test_b10_papers_cite_fulltext_upgrades_abstract_only_in_place(self) -> None:
        import papers
        from providers.base import Context

        with tempfile.TemporaryDirectory() as td:
            app = Path(td) / "appendix"
            app.mkdir()
            ctx = Context(app)
            rec = {
                "doi": "10.1000/upgrade.1",
                "alt_ids": "",
                "title": "Upgradeable Study",
                "first_author": "Ada",
                "n_authors": "1",
                "year": "2024",
                "venue": "Journal",
                "work_type": "article",
                "is_retracted": "false",
                "is_oa": "true",
                "oa_url": "https://example.org/paper.pdf",
                "oa_urls": "https://example.org/paper.pdf",
                "pmcid": "",
                "abstract_sha256": "a" * 64,
                "fulltext_file": "",
                "fulltext_sha256": "",
                "providers": "openalex",
                "via": "openalex",
                "retrieved_utc": "2026-01-01T00:00:00Z",
                "query_id": "Q1",
            }
            papers.upsert(app, [rec], "Q1")
            row1 = papers.cite(ctx, "10.1000/upgrade.1", tier="Tier 1", claim_id="C7", fulltext=False)
            self.assertIn("(abstract only)", row1["source_title"])
            self.assertEqual(row1["claim_id"], "C7")

            ft_sha = "b" * 64

            def _fake_fulltext(_ctx: object, _rec: dict[str, str]) -> Path:
                p = app / "data" / "papers" / "upgrade.pdf"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"%PDF-1.4 upgraded")
                upgraded = dict(rec)
                upgraded["fulltext_file"] = "data/papers/upgrade.pdf"
                upgraded["fulltext_sha256"] = ft_sha
                papers.upsert(app, [upgraded], "Q1")
                return p

            with unittest.mock.patch.object(papers, "fulltext_for", side_effect=_fake_fulltext):
                row2 = papers.cite(ctx, "10.1000/upgrade.1", tier="Tier 1", fulltext=True)
            self.assertEqual(row2["claim_id"], "C7")
            self.assertEqual(row2["sha256"], ft_sha)
            self.assertNotIn("(abstract only)", row2["source_title"])
            rows_after = papers._read(app / "sources.csv")
            self.assertEqual(len(rows_after), 1)

    def test_b14_b15_b18_formal_math_rules(self) -> None:
        import formal_math

        # B14: non-theorem `def ok : True := trivial` must NOT trigger trivial_true_target
        ch_def = "namespace Challenge\ndef ok : True := trivial\ntheorem real_thm (n : Nat) : n + 0 = n := by sorry\nend Challenge\n"
        sol_def = "namespace Solution\ntheorem real_thm (n : Nat) : n + 0 = n := by omega\nend Solution\n"
        hz = formal_math.scan_lean_hazards(ch_def, sol_def)
        self.assertEqual(hz["vacuous_or_trivial"], [])

        # B14 positive control: theorem : True STILL flagged
        ch_triv = "namespace Challenge\ntheorem bad : True := by sorry\nend Challenge\n"
        sol_triv = "namespace Solution\ntheorem bad : True := by trivial\nend Solution\n"
        hz_bad = formal_math.scan_lean_hazards(ch_triv, sol_triv)
        self.assertTrue(any("trivial_true_target" in w for w in hz_bad["vacuous_or_trivial"]))

        # B15: Challenge.lean declaring only `def prop_x ... : Prop := sorry` is accepted for pairing
        ch_prop = "namespace Challenge\ndef prop_x (n : Nat) : Prop := sorry\nend Challenge\n"
        sol_prop = "namespace Solution\ntheorem prop_x (n : Nat) : n + 0 = n := by omega\nend Solution\n"
        hz_prop = formal_math.scan_lean_hazards(ch_prop, sol_prop)
        self.assertIn("prop_x", hz_prop["challenge_theorems"])
        ok, errs, _warns, pairs = formal_math.resolve_theorem_pairs(
            formal_math.strip_lean_comments_and_strings(ch_prop),
            formal_math.strip_lean_comments_and_strings(sol_prop),
        )
        self.assertTrue(ok, errs)
        self.assertEqual(pairs, [("Challenge.prop_x", "Solution.prop_x")])

        # B18: HEURISMA_LEAN_TIMEOUT allowed in formal_env() and parsed cleanly
        self.assertIn("HEURISMA_LEAN_TIMEOUT", formal_math.FORMAL_ENV_KEYS)
        self.assertEqual(formal_math._resolve_lean_timeout({"HEURISMA_LEAN_TIMEOUT": "600"}, None), 600)
        self.assertEqual(formal_math._resolve_lean_timeout({"HEURISMA_LEAN_TIMEOUT": "99999"}, None), 1800)
        self.assertEqual(formal_math._resolve_lean_timeout({"HEURISMA_LEAN_TIMEOUT": "5"}, None), 30)
        self.assertEqual(formal_math._resolve_lean_timeout({}, None), 300)

    def test_b16_conjecture_formula_re_rejects_long_prose(self) -> None:
        from checks.conjecture import check_conjectures

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            app = ws / "appendix"
            app.mkdir()
            import conjecture

            rows = [{"x": float(i), "y": 2.0 * i + 1.0} for i in range(1, 21)]
            payload = conjecture.discover_laws(rows, "y", ["x"])
            conjecture.seal_conjectures(ws, payload, out_path=app / "conjectures.json")
            # Prose with `y =` followed by 55+ chars of English words before `x` must NOT false-positive as conjectured formula
            report = (
                "## 4. Findings\n\n"
                "We define y = the observed aggregate quantity measured across all stations versus x in our sample [Strong].\n"
            )
            errs, warns = check_conjectures(ws, report, {"Findings": 0}, [], level=3)
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])

            # Positive control: an actual mathematical formula `y = 2 * x + 1` STILL triggers
            report_math = (
                "## 4. Findings\n\n"
                "Our fit gives y = 2 * x + 1 [Strong].\n"
            )
            errs_m, warns_m = check_conjectures(ws, report_math, {"Findings": 0}, [], level=3)
            self.assertTrue(errs_m or warns_m)


class TestTask6HtmlSvgAndAccessibilityFixes(unittest.TestCase):
    def test_u1_u2_u3_u4_m1_m3_render_report_fixes(self) -> None:
        import render_report

        md = (
            "# Sample Study\n\n"
            "> As-Of Date: 2026-04-01 | Depth: Level 2\n\n"
            "## 1. Executive Summary\n\n"
            "- **Calibrated Verdict:** Modest positive effect [Moderate].\n"
            "- **What Would Change This Conclusion:** A reversal of the sign in 2027 data.\n\n"
            "## 2. Method\n\n"
            "1. First step in pipeline.\n"
            "2. Second step in pipeline.\n\n"
            "<!-- FIG:multi -->\n\n"
            "<!-- FIG:fan1 -->\n"
        )
        charts = [
            {
                "id": "multi",
                "type": "line",
                "title": "Two Series",
                "series": [
                    {"name": "Alpha", "points": [[2020, 1.0], [2021, 2.0]]},
                    {"name": "Beta", "points": [[2020, 3.0], [2021, 4.0]]},
                ],
            },
            {
                "id": "fan1",
                "type": "fan",
                "title": "Forecast Fan",
                "quantiles": {
                    "p10": [[2025, 10], [2026, 12]],
                    "p50": [[2025, 15], [2026, 18]],
                    "p90": [[2025, 20], [2026, 25]],
                },
            },
        ]
        html_out = render_report.render_html(md, charts=charts)
        # U1: "A reversal of the sign in 2027 data." appears once (in .abstract, not duplicated in Section 1)
        self.assertEqual(html_out.count("A reversal of the sign in 2027 data."), 1)
        # U2: ordered list renders as <ol><li>...</li></ol>
        self.assertRegex(
            html_out,
            r"<ol>\s*<li>First step in pipeline\.\s*</li>\s*<li>Second step in pipeline\.\s*</li>\s*</ol>",
        )
        # U3: multi-series line table has both Alpha and Beta headers; fan table has p10, p50, p90
        self.assertIn("<th>Alpha</th>", html_out)
        self.assertIn("<th>Beta</th>", html_out)
        self.assertIn("<th>p10</th>", html_out)
        self.assertIn("<th>p50</th>", html_out)
        self.assertIn("<th>p90</th>", html_out)
        # U4: break-inside: avoid is on table.booktabs tr, NOT on table.booktabs itself
        self.assertNotIn("figure.paper-fig, table.booktabs { break-inside: avoid; }", html_out)
        self.assertIn("table.booktabs tr", html_out)
        # M1 / M3: responsive media query, :focus-visible, aria-labelledby on SVG
        self.assertIn("@media (max-width: 720px)", html_out)
        self.assertIn(":focus-visible", html_out)
        self.assertIn("aria-labelledby=", html_out)

    def test_b13_u5_u6_u7_svg_charts(self) -> None:
        import xml.etree.ElementTree as ET
        import svg_charts

        # B13: grouped bar chart with a near-zero tail cluster does NOT emit false near-identical warning
        tail_chart = {
            "id": "tail_bars",
            "type": "bar",
            "title": "Tail Distribution",
            "groups": ["Peak", "Tail"],
            "series": [
                {"name": "Model A", "values": [0.85, 0.000100]},
                {"name": "Model B", "values": [0.42, 0.0001005]},
            ],
        }
        warns = svg_charts.chart_warnings(tail_chart)
        self.assertFalse(any("near-identical" in w.lower() for w in warns), warns)

        # B13 flat near-zero bar chart (< 1e-6) also does not emit false near-identical warning
        tiny_chart = {
            "id": "tiny_bars",
            "type": "bar",
            "title": "Tiny Residuals",
            "series": [
                {"label": "A", "value": 1e-8},
                {"label": "B", "value": 1e-8},
            ],
        }
        self.assertFalse(any("near-identical" in w.lower() for w in svg_charts.chart_warnings(tiny_chart)))

        # U5, U6, U7, M3: sans-serif font stack, aria-labelledby, dynamic right pad, typographic minus, valid XML
        neg_bar = {
            "id": "neg_bar",
            "type": "bar",
            "title": "Signed Changes",
            "y": {"format": "currency"},
            "series": [
                {"label": "Very Long Category Name That Forces Horizontal Layout One", "value": -1250000},
                {"label": "Very Long Category Name That Forces Horizontal Layout Two", "value": 2500000},
            ],
        }
        svg = svg_charts.render_chart_svg(neg_bar)
        ET.fromstring(svg)  # valid XML
        self.assertNotIn("font-family: inherit", svg)
        self.assertIn("sans-serif", svg)
        self.assertIn("aria-labelledby=", svg)
        self.assertIn("−", svg)  # U+2212 typographic minus on negative tick/label


if __name__ == "__main__":
    unittest.main()
