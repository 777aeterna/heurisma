"""Run 009 Task 2 tests: PMCID extraction from OpenAlex & PMC URLs for Europe PMC full-text XML."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "skills" / "heurisma" / "scripts"
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import conjecture  # noqa: E402
import fetch_lib  # noqa: E402
import formal_math  # noqa: E402
import local_data  # noqa: E402
import papers  # noqa: E402
import render_report  # noqa: E402
import svg_charts  # noqa: E402
import validate_report  # noqa: E402
from checks import codes  # noqa: E402
from contracts import ATTEMPT_COLS, FORMAL_PROOF_COLS, PAPER_COLS, SOURCE_COLS  # noqa: E402
from providers import base, openalex  # noqa: E402
from test_v0112_formal import _make_replay_toolchain  # noqa: E402


class TestPmcidFulltext(unittest.TestCase):
    DOI = "10.1234/run009.pmcid"

    def _run_fulltext(
        self,
        record: dict[str, str],
        bodies: dict[str, bytes] | None = None,
        **env: str,
    ) -> tuple[Path, Path | None, list[tuple[str, str]]]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        appendix = Path(tmp.name) / "appendix"
        appendix.mkdir()
        rec = base.empty_record()
        rec.update({"doi": self.DOI, "is_oa": "true", **record})
        papers._write_atomic(appendix / "papers.csv", PAPER_COLS, [rec])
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
            fetch_lib._log_download(
                appendix / "download_log.csv",
                {
                    "file": filename,
                    "url": url,
                    "retrieved_utc": local_data.utc_now(),
                    "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                },
            )
            return dest

        with mock.patch.object(ctx, "download", fake_download):
            path = papers.fulltext(ctx, rec)
        return appendix, path, tried

    def test_normalize_pmcid_handles_urls_and_rejects_noise(self) -> None:
        self.assertEqual(base.normalize_pmcid("pmc12345"), "PMC12345")
        self.assertEqual(base.normalize_pmcid("PMC153045"), "PMC153045")
        self.assertEqual(base.normalize_pmcid("https://www.ncbi.nlm.nih.gov/pmc/articles/153045"), "PMC153045")
        self.assertEqual(base.normalize_pmcid("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC153045/"), "PMC153045")
        self.assertEqual(base.normalize_pmcid("https://pmc.ncbi.nlm.nih.gov/articles/PMC6364907/pdf/"), "PMC6364907")
        self.assertEqual(base.normalize_pmcid("http://europepmc.org/articles/PMC3497104"), "PMC3497104")
        self.assertEqual(base.normalize_pmcid("http://europepmc.org/pmc/articles/PMC6364907"), "PMC6364907")
        self.assertEqual(base.normalize_pmcid("https://evil.example/?q=PMC12345"), "")
        self.assertEqual(base.normalize_pmcid("https://evil.example/pmc/articles/PMC12345"), "")
        self.assertEqual(base.normalize_pmcid("https://europepmc.org/article/MED/12345"), "")
        self.assertEqual(base.normalize_pmcid(None), "")
        self.assertEqual(base.normalize_pmcid(12345), "")
        self.assertEqual(base.normalize_pmcid("   "), "")

    def test_openalex_normalize_populates_pmcid_from_ids_and_oa_urls(self) -> None:
        self.assertIn("ids", openalex.SELECT.split(","))

        work_with_ids = {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1234/a",
            "title": "Work with ids.pmcid",
            "ids": {"pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC153045"},
        }
        rec_ids = openalex.normalize(work_with_ids)
        self.assertEqual(rec_ids["pmcid"], "PMC153045")

        work_without_ids = {
            "id": "https://openalex.org/W2",
            "doi": "https://doi.org/10.1234/b",
            "title": "Work with PMC oa_url",
            "open_access": {"is_oa": True, "oa_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC5183127/"},
        }
        rec_oa = openalex.normalize(work_without_ids)
        self.assertEqual(rec_oa["pmcid"], "PMC5183127")

    def test_fulltext_prefers_europepmc_xml_when_pmcid_only_in_oa_urls(self) -> None:
        xml_body = b"<article><body>ok</body></article>"
        epmc_url = "http://epmc.test/PMC5183127/fullTextXML"
        appendix, path, tried = self._run_fulltext(
            {
                "pmcid": "",
                "is_oa": "true",
                "oa_urls": "https://www.biorxiv.org/content/early/x.pdf;https://pmc.ncbi.nlm.nih.gov/articles/PMC5183127/",
            },
            {epmc_url: xml_body},
            HEURISMA_EUROPEPMC_URL="http://epmc.test",
        )
        assert path is not None
        self.assertTrue(path.name.endswith(".xml"), path.name)
        self.assertEqual(tried, [("europepmc", epmc_url)])
        self.assertFalse(any("biorxiv.org" in url for _, url in tried))
        row = papers.read_papers(appendix)[0]
        self.assertEqual(row["fulltext_file"], f"appendix/data/papers/{path.name}")
        self.assertEqual(row["fulltext_sha256"], hashlib.sha256(xml_body).hexdigest())

    def test_fulltext_still_refuses_entity_in_extracted_pmcid_xml(self) -> None:
        entity_xml = b'<!DOCTYPE article [<!ENTITY x "y">]><article/>'
        epmc_url = "http://epmc.test/PMC5183127/fullTextXML"
        appendix, path, tried = self._run_fulltext(
            {
                "pmcid": "",
                "is_oa": "true",
                "oa_urls": "https://pmc.ncbi.nlm.nih.gov/articles/PMC5183127/",
            },
            {epmc_url: entity_xml},
            HEURISMA_EUROPEPMC_URL="http://epmc.test",
        )
        self.assertIsNone(path)
        self.assertEqual(tried, [("europepmc", epmc_url)])
        attempts = papers._read(appendix / "data_attempts.csv")
        self.assertTrue(attempts)
        self.assertEqual(attempts[-1]["outcome"], "rejected")
        self.assertIn("ENTITY", attempts[-1]["failure_reason"])


class TestQaPromptContract(unittest.TestCase):
    def test_qa_check5_fails_on_chart_prose_or_superseded_null_contradiction(self) -> None:
        root = TESTS_DIR.parent
        paths = (
            root / "skills" / "heurisma" / "references" / "agents" / "qa.md",
            root / "agents" / "heurisma-qa.md",
        )
        for path in paths:
            lines = path.read_text(encoding="utf-8").splitlines()
            check5_lines = [line for line in lines if line.startswith("5. **Figures.**")]
            self.assertEqual(len(check5_lines), 1, msg=f"Expected one Check 5 line in {path}")
            line = check5_lines[0]
            self.assertIn("Section 4", line, msg=str(path))
            self.assertIn("superseded", line, msg=str(path))
            self.assertIn("Reviewer #2 Disposition Table", line, msg=str(path))
            self.assertIn("`FAIL`", line, msg=str(path))
            self.assertRegex(line, r"plotted series", msg=str(path))
            self.assertRegex(line, r"never treat it as a non-blocking", msg=str(path))


class TestHtmlAppendixCleanup(unittest.TestCase):
    REPORT = "# Report\n\n## 1. Executive Summary\nOk.\n"

    def test_bundled_helper_scripts_linked_not_embedded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appendix = Path(tmp) / "appendix"
            appendix.mkdir()
            (appendix / "local_data.py").write_text("# BUNDLED_HELPER_MARKER\n", encoding="utf-8")
            (appendix / "fetch_lib.py").write_text("# FETCH_HELPER_MARKER\n", encoding="utf-8")
            (appendix / "contracts.py").write_text("# CONTRACTS_HELPER_MARKER\n", encoding="utf-8")
            (appendix / "textsafe.py").write_text("# TEXTSAFE_HELPER_MARKER\n", encoding="utf-8")
            (appendix / "analysis.py").write_text("# STUDY_SCRIPT_MARKER\n", encoding="utf-8")

            page = render_report.render_html(self.REPORT, appendix_dir=appendix)

            self.assertIn("<pre><code># STUDY_SCRIPT_MARKER", page)
            self.assertNotIn("BUNDLED_HELPER_MARKER", page)
            self.assertNotIn("FETCH_HELPER_MARKER", page)
            self.assertNotIn("CONTRACTS_HELPER_MARKER", page)
            self.assertNotIn("TEXTSAFE_HELPER_MARKER", page)
            self.assertIn('<a href="appendix/local_data.py"><code>appendix/local_data.py</code></a>', page)
            self.assertIn('<a href="appendix/fetch_lib.py"><code>appendix/fetch_lib.py</code></a>', page)
            self.assertIn('<a href="appendix/contracts.py"><code>appendix/contracts.py</code></a>', page)
            self.assertIn('<a href="appendix/textsafe.py"><code>appendix/textsafe.py</code></a>', page)

    def test_large_external_subdir_grouped_in_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appendix = Path(tmp) / "appendix"
            raw_dir = appendix / "data" / "papers" / "raw"
            raw_dir.mkdir(parents=True)
            for idx in range(12):
                (raw_dir / f"openalex-{idx:02d}.json").write_text(f'{{"id": {idx}}}\n', encoding="utf-8")
            (appendix / "data" / "a.csv").write_text("col\n1\n", encoding="utf-8")
            (appendix / "data" / "b.csv").write_text("col\n2\n", encoding="utf-8")

            page = render_report.render_html(self.REPORT, appendix_dir=appendix)

            self.assertIn('<details class="appendix-group">', page)
            self.assertIn("details.fig-data, details.appendix-item, details.appendix-group { display: none; }", page)
            group_start = page.index('<details class="appendix-group">')
            group_end = page.index("</details>", group_start)
            group_html = page[group_start:group_end]
            self.assertIn("<code>appendix/data/papers/raw/</code>", group_html)
            self.assertIn("12 files", group_html)
            self.assertIn('href="appendix/data/papers/raw/openalex-00.json"', group_html)
            self.assertNotIn("appendix/data/a.csv", group_html)

            outside_group = page[:group_start] + page[group_end:]
            self.assertIn('<li><a href="appendix/data/a.csv"><code>appendix/data/a.csv</code></a>', outside_group)
            self.assertIn('<li><a href="appendix/data/b.csv"><code>appendix/data/b.csv</code></a>', outside_group)

    def test_small_external_subdir_stays_flat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appendix = Path(tmp) / "appendix"
            raw_dir = appendix / "data" / "papers" / "raw"
            raw_dir.mkdir(parents=True)
            for idx in range(3):
                (raw_dir / f"openalex-{idx:02d}.json").write_text(f'{{"id": {idx}}}\n', encoding="utf-8")

            page = render_report.render_html(self.REPORT, appendix_dir=appendix)

            self.assertNotIn('<details class="appendix-group">', page)
            self.assertIn('<li><a href="appendix/data/papers/raw/openalex-00.json">', page)


class TestConjectureFamiliesAndScale(unittest.TestCase):
    def test_quadratic_family_evaluated_on_negative_predictors(self) -> None:
        rows = [
            {
                "x": -2.5 + 4.5 * i / 59.0,
                "y": 0.5 + 0.7 * (-2.5 + 4.5 * i / 59.0) + 0.08 * ((-2.5 + 4.5 * i / 59.0) ** 2),
            }
            for i in range(60)
        ]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertGreaterEqual(res["n_candidates_evaluated"], 2)
        all_families = [c["family"] for c in res["all_candidates"]]
        self.assertIn("quadratic", all_families)
        top = res["candidates"][0]
        self.assertEqual(top["family"], "quadratic", res["candidates"])
        self.assertTrue(res["beats_null"])
        self.assertGreater(top["holdout_r2"], 0.95)
        self.assertEqual(top["exponents"], {"x": "2"})
        self.assertAlmostEqual(top["parameters"]["c0"], 0.5, places=4)
        self.assertAlmostEqual(top["parameters"]["c1"], 0.7, places=4)
        self.assertAlmostEqual(top["parameters"]["c2"], 0.08, places=4)
        self.assertIn("x^2", top["expr"])

        # Dimensional consistency checks for quadratic
        dim_x = {"x": conjecture.parse_unit("m"), "y": conjecture.parse_unit("m")}
        self.assertIs(
            conjecture._is_candidate_dimensionally_consistent("quadratic", {"x": "2"}, "y", ["x"], dim_x, ["x"]),
            False,
        )
        dim_zero = {"x": conjecture.parse_unit("1"), "y": conjecture.parse_unit("1")}
        self.assertIs(
            conjecture._is_candidate_dimensionally_consistent("quadratic", {"x": "2"}, "y", ["x"], dim_zero, ["x"]),
            True,
        )
        dim_mixed = {"x": conjecture.parse_unit("1"), "y": conjecture.parse_unit("m")}
        self.assertIsNone(
            conjecture._is_candidate_dimensionally_consistent("quadratic", {"x": "2"}, "y", ["x"], dim_mixed, ["x"]),
        )

    def test_scale_log_handles_heavy_tailed_power_law_without_rmse_explosion(self) -> None:
        rows = []
        for i in range(80):
            m = 10.0 ** (8.0 * i / 79.0)
            eps = 0.05 * math.sin(i * 1.7)
            v = 0.8 * (m ** 2) * (10.0 ** eps)
            rows.append({"m": m, "v": v})

        res = conjecture.discover_laws(rows, target="v", predictors=["m"], sort_by="m", scale="log")
        self.assertEqual(res["likelihood_scale"], "multiplicative_log10_y")
        self.assertTrue(res["beats_null"], res)
        top = res["candidates"][0]
        self.assertIn(top["family"], ("power_law", "power_law_rational"), top)
        self.assertLess(top["holdout_rmse"], 0.2)
        struct = res["falsifier_struct"]
        self.assertEqual(struct["scale"], "log10")
        self.assertIsNotNone(struct["predicted"])
        self.assertGreater(struct["predicted"], 0.0)
        self.assertIn("max_log10_abs_error", res["falsifier_prediction"])

        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            csv_path = rep / "data.csv"
            csv_lines = ["m,v"] + [f"{r['m']},{r['v']}" for r in rows]
            csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
            out_json = rep / "appendix" / "conjectures.json"

            out_cli, err_cli = io.StringIO(), io.StringIO()
            with redirect_stdout(out_cli), redirect_stderr(err_cli):
                rc_disc = conjecture.main([
                    "discover",
                    str(csv_path),
                    "--target", "v",
                    "--predictors", "m",
                    "--sort-by", "m",
                    "--scale", "log",
                    "--out", str(out_json),
                ])
            self.assertEqual(rc_disc, 0, err_cli.getvalue())
            sealed_payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(sealed_payload["likelihood_scale"], "multiplicative_log10_y")
            self.assertEqual(sealed_payload["falsifier_struct"]["scale"], "log10")

            pred = float(sealed_payload["falsifier_struct"]["predicted"])
            out_ok, err_ok = io.StringIO(), io.StringIO()
            with redirect_stdout(out_ok), redirect_stderr(err_ok):
                rc_ok = conjecture.main(["evaluate", str(out_json), "--observed", str(pred * 1.05)])
            self.assertEqual(rc_ok, 0, err_ok.getvalue())
            self.assertIn("passes", out_ok.getvalue())

            out_fail, err_fail = io.StringIO(), io.StringIO()
            with redirect_stdout(out_fail), redirect_stderr(err_fail):
                rc_fail = conjecture.main(["evaluate", str(out_json), "--observed", str(pred * 100.0)])
            self.assertEqual(rc_fail, 3, err_fail.getvalue())
            self.assertIn("fails", out_fail.getvalue())

            out_neg, err_neg = io.StringIO(), io.StringIO()
            with redirect_stdout(out_neg), redirect_stderr(err_neg):
                rc_neg = conjecture.main(["evaluate", str(out_json), "--observed", "0.0"])
            self.assertEqual(rc_neg, 1)

    def test_scale_log_rejects_nonpositive_target(self) -> None:
        base_rows = [{"x": float(i + 1), "y": float(i + 2)} for i in range(12)]
        for bad_val in (0.0, -1.0):
            rows = [dict(r) for r in base_rows]
            rows[3]["y"] = bad_val
            with self.assertRaises(conjecture.ConjectureError) as ctx:
                conjecture.discover_laws(rows, target="y", predictors=["x"], scale="log")
            self.assertIn("non-positive", str(ctx.exception))

        all_zero = [{"x": float(i + 1), "y": 0.0} for i in range(12)]
        with self.assertRaises(conjecture.ConjectureError) as ctx_zero:
            conjecture.discover_laws(all_zero, target="y", predictors=["x"], scale="log")
        self.assertIn("non-positive", str(ctx_zero.exception))

        with self.assertRaises(conjecture.ConjectureError):
            conjecture.discover_laws(base_rows, target="y", predictors=["x"], scale="bogus")


class TestConjectureToleranceAndValidator(unittest.TestCase):
    @staticmethod
    def _minimal_report_md() -> str:
        return "\n".join([
            "## 1. Executive Summary",
            "This executive summary provides sufficient context and states the calibrated verdict clearly.",
            "",
            "## 2. Framing & Hypotheses",
            "H0: No scaling relation exists. H1: A measurable scaling relation exists in the cohort.",
            "",
            "## 3. Methodology & Evidence Standards",
            "Methodology, data provenance, and evidence tier criteria are documented in detail.",
            "",
            "## 4. Findings",
            "Analysis findings and quantitative summaries are presented with calibrated epistemic tags.",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Counter-evidence and alternative explanations are examined carefully.",
            "",
            "## 6. Claim-Evidence Matrix",
            "| Claim | Discipline | Evidence | Tag | Falsifier |",
            "| :- | :- | :- | :- | :- |",
            "| Baseline observation holds | Science | [@C1], Tier 1 | `[Moderate]` | Independent replication |",
            "",
            "## 7. Limitations & Open Questions",
            "Limitations and open questions are documented in this section.",
            "",
        ])

    def test_explicit_tolerance_cli_flag_overrides_auto(self) -> None:
        rows = [{"x": float(i + 1), "y": 2.0 + 3.0 * float(i + 1) + 0.05 * ((i % 3) - 1)} for i in range(16)]
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            csv_path = rep / "data.csv"
            csv_path.write_text(
                "x,y\n" + "\n".join(f"{r['x']},{r['y']}" for r in rows) + "\n",
                encoding="utf-8",
            )
            out_explicit = rep / "appendix" / "conjectures.json"
            out_auto = rep / "appendix" / "conjectures_auto.json"

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = conjecture.main([
                    "discover",
                    str(csv_path),
                    "--target", "y",
                    "--predictors", "x",
                    "--sort-by", "x",
                    "--tolerance", "0.301",
                    "--out", str(out_explicit),
                ])
            self.assertEqual(rc, 0, err_buf.getvalue())
            sealed_exp = json.loads(out_explicit.read_text(encoding="utf-8"))
            self.assertEqual(sealed_exp["falsifier_struct"]["tolerance"], 0.301)
            self.assertEqual(sealed_exp["falsifier_struct"]["tolerance_source"], "explicit")
            self.assertIn("0.301", sealed_exp["falsifier_prediction"])

            out_buf2, err_buf2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf2), redirect_stderr(err_buf2):
                rc2 = conjecture.main([
                    "discover",
                    str(csv_path),
                    "--target", "y",
                    "--predictors", "x",
                    "--sort-by", "x",
                    "--out", str(out_auto),
                ])
            self.assertEqual(rc2, 0, err_buf2.getvalue())
            sealed_auto = json.loads(out_auto.read_text(encoding="utf-8"))
            self.assertEqual(sealed_auto["falsifier_struct"]["tolerance_source"], "auto")

            for bad_tol in (0.0, -0.5, float("nan"), float("inf"), True):
                with self.assertRaises(conjecture.ConjectureError):
                    conjecture.discover_laws(rows, target="y", predictors=["x"], falsifier_tolerance=bad_tol)  # type: ignore[arg-type]

            for bad_cli in ("0", "-0.1", "nan", "inf"):
                out_bad, err_bad = io.StringIO(), io.StringIO()
                with redirect_stdout(out_bad), redirect_stderr(err_bad):
                    rc_bad = conjecture.main([
                        "discover",
                        str(csv_path),
                        "--target", "y",
                        "--predictors", "x",
                        "--tolerance", bad_cli,
                        "--out", str(rep / "appendix" / "bad.json"),
                    ])
                self.assertEqual(rc_bad, 1)

    def test_auto_tolerance_warns_when_exceeding_iqr(self) -> None:
        # Train (i=0..14) stays tightly clustered in [9.5, 10.5] (IQR ~ 1.0),
        # while holdout (i=15..19) oscillates +/- 8.0 so 3 * holdout_rmse >> IQR(y).
        rows = [
            {"x": float(i + 1), "y": 10.0 + (0.5 if i < 15 else 8.0) * (1.0 if i % 2 == 0 else -1.0)}
            for i in range(20)
        ]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertEqual(res["falsifier_struct"]["tolerance_source"], "auto")
        self.assertTrue(
            any(
                "Auto-computed falsifier tolerance (" in w
                and "exceeds the target interquartile range (" in w
                and "pass --tolerance to seal a domain-meaningful threshold." in w
                for w in res["warnings"]
            ),
            res["warnings"],
        )

        res_explicit = conjecture.discover_laws(
            rows, target="y", predictors=["x"], sort_by="x", falsifier_tolerance=0.5
        )
        self.assertEqual(res_explicit["falsifier_struct"]["tolerance_source"], "explicit")
        self.assertEqual(res_explicit["falsifier_struct"]["tolerance"], 0.5)
        self.assertFalse(
            any("Auto-computed falsifier tolerance" in w for w in res_explicit["warnings"]),
            res_explicit["warnings"],
        )

        # Also verify log10-space IQR comparison when scale="log"
        rows_log = [
            {"x": float(i + 1), "y": 10.0 ** (2.0 + (0.05 if i < 15 else 1.5) * (1.0 if i % 2 == 0 else -1.0))}
            for i in range(20)
        ]
        res_log = conjecture.discover_laws(rows_log, target="y", predictors=["x"], sort_by="x", scale="log")
        self.assertTrue(
            any("Auto-computed falsifier tolerance (" in w and "exceeds the target interquartile range (" in w for w in res_log["warnings"]),
            res_log["warnings"],
        )

    def test_evaluate_returns_inconclusive_when_beats_null_false(self) -> None:
        # Pure alternating/noisy signal where no candidate beats null_constant
        rows = [{"x": float(i + 1), "y": 10.0 + (1.0 if i % 2 == 0 else -1.0)} for i in range(16)]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertIs(res["beats_null"], False, res)
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            sealed_path = conjecture.seal_conjectures(rep, res)
            sealed_payload = json.loads(sealed_path.read_text(encoding="utf-8"))
            pred = float(sealed_payload["falsifier_struct"]["predicted"])

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = conjecture.main(["evaluate", str(sealed_path), "--observed", str(pred)])
            self.assertEqual(rc, 3, err_buf.getvalue())
            combined = out_buf.getvalue() + err_buf.getvalue()
            self.assertIn("inconclusive_null_not_beaten", combined)
            self.assertIn("null", combined.lower())

            log_path = sealed_path.parent / "falsifier_evaluations.jsonl"
            self.assertTrue(log_path.is_file())
            lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            entry = json.loads(lines[0])
            self.assertEqual(entry["verdict"], "inconclusive_null_not_beaten")
            self.assertNotEqual(entry["verdict"], "passes")
            self.assertEqual(entry["error"], 0.0)

    def test_validator_warns_on_single_candidate_weak_null_pass_and_orphan_conjecture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            app = rep / "appendix"
            app.mkdir(parents=True)
            report_text = self._minimal_report_md()
            (rep / "report.md").write_text(report_text, encoding="utf-8")

            conj1: dict[str, object] = {
                "sealed_utc": "2026-12-01T12:00:00Z",
                "target": "y",
                "predictors": ["x"],
                "train_count": 12,
                "holdout_count": 4,
                "n_candidates_evaluated": 1,
                "beats_null": False,
                "candidates": [{"id": "C_LAW_1", "family": "linear", "expr": "y = 1 + 2 * x"}],
                "falsifier_struct": {
                    "at": {"x": 20.0},
                    "predicted": 41.0,
                    "tolerance": 1.0,
                    "tolerance_source": "auto",
                    "relative": False,
                },
            }
            conj1["sha256"] = conjecture.compute_conjectures_sha256(conj1)
            (app / "conjectures.json").write_text(json.dumps(conj1, indent=1) + "\n", encoding="utf-8")

            conj2: dict[str, object] = {
                "sealed_utc": "2026-12-01T12:00:00Z",
                "target": "y",
                "predictors": ["x"],
                "train_count": 12,
                "holdout_count": 4,
                "n_candidates_evaluated": 5,
                "beats_null": True,
                "candidates": [{"id": "C_LAW_1", "family": "linear", "expr": "y = 1 + 2 * x"}],
                "falsifier_struct": {
                    "at": {"x": 20.0},
                    "predicted": 41.0,
                    "tolerance": 0.5,
                    "tolerance_source": "explicit",
                    "relative": False,
                },
            }
            conj2["sha256"] = conjecture.compute_conjectures_sha256(conj2)
            (app / "conjecture_raw.json").write_text(json.dumps(conj2, indent=1) + "\n", encoding="utf-8")

            eval_row = {
                "evaluated_utc": "2026-12-01T12:05:00Z",
                "sealed_file": "conjectures.json",
                "sealed_sha256": conj1["sha256"],
                "predicted": 41.0,
                "observed": 41.1,
                "tolerance": 1.0,
                "error": 0.1,
                "verdict": "passes",
            }
            (app / "falsifier_evaluations.jsonl").write_text(
                json.dumps(eval_row) + "\n",
                encoding="utf-8",
            )

            _, warns = validate_report.validate_report_full(report_text, level=3, report_dir=rep)

            w_single = "appendix/conjectures.json: only 1 non-null candidate model was evaluated; symbolic discovery comparison is uninformative."
            w_weak = "appendix/conjectures.json: falsifier_evaluations.jsonl records verdict='passes' although beats_null is false."
            w_orphan = "appendix/conjecture_raw.json: sealed conjecture has no entry in appendix/falsifier_evaluations.jsonl (abandoned or unevaluated seal)."
            for expected in (w_single, w_weak, w_orphan):
                self.assertIn(expected, warns, warns)
                self.assertEqual(codes.classify_message(expected)[0], "P4-CONJECTURE", expected)

            # Negative control: inconclusive verdict and evaluated second file clear warnings 2 & 3
            eval_rows_clean = [
                {**eval_row, "verdict": "inconclusive_null_not_beaten"},
                {
                    "evaluated_utc": "2026-12-01T12:06:00Z",
                    "sealed_file": "conjecture_raw.json",
                    "sealed_sha256": conj2["sha256"],
                    "predicted": 41.0,
                    "observed": 41.0,
                    "tolerance": 0.5,
                    "error": 0.0,
                    "verdict": "passes",
                },
            ]
            (app / "falsifier_evaluations.jsonl").write_text(
                "\n".join(json.dumps(r) for r in eval_rows_clean) + "\n",
                encoding="utf-8",
            )
            _, warns_clean = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            self.assertIn(w_single, warns_clean, warns_clean)
            self.assertNotIn(w_weak, warns_clean, warns_clean)
            self.assertNotIn(w_orphan, warns_clean, warns_clean)

            # Empty/corrupt falsifier_evaluations.jsonl (0 valid entries) does not trigger orphan warning
            (app / "falsifier_evaluations.jsonl").write_text("\nnot-json\n{}\n", encoding="utf-8")
            _, warns_empty = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            self.assertNotIn(w_orphan, warns_empty, warns_empty)

            # Single conjecture file with an unrelated evaluation entry does not trigger orphan warning
            (app / "conjectures.json").unlink()
            (app / "falsifier_evaluations.jsonl").write_text(
                json.dumps({**eval_row, "verdict": "inconclusive_null_not_beaten"}) + "\n",
                encoding="utf-8",
            )
            _, warns_one = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            self.assertNotIn(w_orphan, warns_one, warns_one)


class TestFormalTrivialStatement(unittest.TestCase):
    CHALLENGE_SRC = (
        "namespace Challenge\n"
        "\n"
        "def sumSq : List Nat → Nat\n"
        "  | [] => 0\n"
        "  | x :: xs => x * x + sumSq xs\n"
        "\n"
        "def total : List Nat → Nat\n"
        "  | [] => 0\n"
        "  | x :: xs => x + total xs\n"
        "\n"
        "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
        "    (r - a * P) + (b * N - d) = 0 := by\n"
        "  sorry\n"
        "\n"
        "theorem sumSq_le_total_sq (l : List Nat) : sumSq l <= total l * total l := by\n"
        "  sorry\n"
        "\n"
        "end Challenge\n"
    )

    SOLUTION_SRC = (
        "import Challenge\n"
        "open Challenge\n"
        "namespace Solution\n"
        "\n"
        "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
        "    (r - a * P) + (b * N - d) = 0 := by\n"
        "  subst hr\n"
        "  subst hd\n"
        "  rw [Int.sub_self, Int.sub_self, Int.add_zero]\n"
        "\n"
        "theorem sumSq_le_total_sq (l : List Nat) : sumSq l <= total l * total l := by\n"
        "  induction l with\n"
        "  | nil =>\n"
        "    simp [sumSq, total]\n"
        "  | cons x xs ih =>\n"
        "    simp only [sumSq, total]\n"
        "    have h1 : x * x + sumSq xs <= x * x + total xs * total xs :=\n"
        "      Nat.add_le_add_left ih (x * x)\n"
        "    have h2 : (x + total xs) * (x + total xs) =\n"
        "        x * x + (x * total xs + total xs * x) + total xs * total xs := by\n"
        "      rw [Nat.add_mul, Nat.mul_add, Nat.mul_add]\n"
        "      omega\n"
        "    omega\n"
        "\n"
        "end Solution\n"
    )

    def test_replay_script_and_marker_parser_include_trivial_stmt_probe(self) -> None:
        self.assertEqual(formal_math.TRIVIAL_HEARTBEATS, 10000)
        script = formal_math._build_replay_script([("Challenge.lv_trace_zero", "Solution.lv_trace_zero")])
        for needle in (
            "private def trivialStmt (ty : Expr) : MetaM Bool",
            "Lean.Meta.isProp",
            "Lean.Meta.mkFreshExprMVar",
            "Lean.Elab.Tactic.evalTactic",
            "intros",
            "subst_vars",
            "first | rfl | omega | simp",
            "goals.isEmpty",
            f"maxHeartbeats := {formal_math.TRIVIAL_HEARTBEATS} * 1000",
            "HEURISMA_TRIVIAL_STMT",
        ):
            self.assertIn(needle, script)
        markers = formal_math._parse_replay_markers(
            "HEURISMA_PAIR\tChallenge.lv_trace_zero\tSolution.lv_trace_zero\n"
            "HEURISMA_TRIVIAL_STMT\tChallenge.lv_trace_zero\n"
            "HEURISMA_REPLAY_OK\n"
        )
        self.assertEqual(markers["trivial_statements"], ["Challenge.lv_trace_zero"])

    def test_replay_parser_surfaces_heurisma_trivial_stmt_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "trivial_probe")
            (proj / "Challenge.lean").write_text(
                "namespace Challenge\n"
                "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
                "    (r - a * P) + (b * N - d) = 0 := by\n"
                "  sorry\n"
                "end Challenge\n",
                encoding="utf-8",
            )
            (proj / "Solution.lean").write_text(
                "import Challenge\n"
                "namespace Solution\n"
                "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
                "    (r - a * P) + (b * N - d) = 0 := by\n"
                "  subst hr\n"
                "  subst hd\n"
                "  rw [Int.sub_self, Int.sub_self, Int.add_zero]\n"
                "end Solution\n",
                encoding="utf-8",
            )
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=[
                    "HEURISMA_PAIR\tChallenge.lv_trace_zero\tSolution.lv_trace_zero",
                    "HEURISMA_THM_AXIOMS\tSolution.lv_trace_zero\tNONE",
                    "HEURISMA_TRIVIAL_STMT\tChallenge.lv_trace_zero",
                    "HEURISMA_TRIVIAL_STMT\tChallenge.lv_trace_zero",
                    "HEURISMA_REPLAY_OK",
                ],
            )
            env = {
                "PATH": str(ws / "bin"),
                "HOME": str(ws),
                "HEURISMA_LAKE": str(lake_b),
                "HEURISMA_LEAN": str(lean_b),
            }
            res = formal_math.check_project(app, "trivial_probe", env=env)
            self.assertEqual(res["status"], "kernel-verified", res)
            expected_msg = (
                "Challenge.lv_trace_zero: statement closes automatically by subst/rfl/omega/simp "
                "regardless of Solution.lean length"
            )
            warnings = res["hazards"]["trivial_proof_warnings"]
            self.assertTrue(any("lv_trace_zero" in w for w in warnings), warnings)
            self.assertEqual(warnings.count(expected_msg), 1, warnings)
            vdata = json.loads((proj / "verify.json").read_text(encoding="utf-8"))
            self.assertEqual(vdata["hazards"]["trivial_proof_warnings"], warnings)

    def test_live_lean_flags_expanded_lv_trace_zero_not_nontrivial(self) -> None:
        if formal_math.find_lake(formal_math.formal_env())[0] is None:
            self.skipTest("Lean 4 / lake toolchain not available")
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "live_trivial_probe")
            (proj / "Challenge.lean").write_text(self.CHALLENGE_SRC, encoding="utf-8")
            (proj / "Solution.lean").write_text(self.SOLUTION_SRC, encoding="utf-8")
            res = formal_math.check_project(app, "live_trivial_probe", timeout=300)
            self.assertEqual(res["status"], "kernel-verified", res)
            warnings = res["hazards"]["trivial_proof_warnings"]
            self.assertTrue(any("lv_trace_zero" in w for w in warnings), warnings)
            self.assertFalse(any("sumSq_le_total_sq" in w for w in warnings), warnings)

    @staticmethod
    def _build_formal_report(
        rep: Path,
        *,
        slug: str,
        solution_src: str,
        verify_trivial_warnings: list[str],
    ) -> tuple[Path, str]:
        today_ymd = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        app = rep / "appendix"
        proj = formal_math.init_project(app, slug)
        (proj / "Challenge.lean").write_text(
            "namespace Challenge\n"
            "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
            "    (r - a * P) + (b * N - d) = 0 := by\n"
            "  sorry\n"
            "end Challenge\n",
            encoding="utf-8",
        )
        (proj / "Solution.lean").write_text(solution_src, encoding="utf-8")
        ch_sha = formal_math._sha256_file(proj / "Challenge.lean")
        sol_sha = formal_math._sha256_file(proj / "Solution.lean")
        (proj / "verify.json").write_text(
            json.dumps(
                {
                    "slug": slug,
                    "theorem_name": "lv_trace_zero",
                    "theorems": [
                        {
                            "name": "lv_trace_zero",
                            "challenge_name": "Challenge.lv_trace_zero",
                            "qualified_name": "Solution.lv_trace_zero",
                            "kind": "theorem",
                            "axioms": [],
                            "paired": True,
                        }
                    ],
                    "challenge_sha256": ch_sha,
                    "solution_sha256": sol_sha,
                    "toolchain": "leanprover/lean4:v4.16.0",
                    "lean_version": "Lean (version 4.16.0)",
                    "verification_mode": "kernel-defeq",
                    "status": "kernel-verified",
                    "sorries": 0,
                    "challenge_sorries": 1,
                    "axioms": [],
                    "statement_paired": True,
                    "signature_warnings": [],
                    "hazards": {
                        "solution_hazards": [],
                        "challenge_hazards": [],
                        "aux_hazards": [],
                        "lakefile_hazards": [],
                        "vacuous_or_trivial": [],
                        "trivial_proof_warnings": verify_trivial_warnings,
                    },
                    "verified_utc": now_utc,
                },
                indent=1,
            ),
            encoding="utf-8",
        )
        with (app / "formal_proofs.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(FORMAL_PROOF_COLS), lineterminator="\n")
            w.writeheader()
            w.writerow({
                "proof_id": "FM1",
                "slug": slug,
                "theorem_name": "lv_trace_zero",
                "challenge_file": f"appendix/formal/{slug}/Challenge.lean",
                "challenge_sha256": ch_sha,
                "solution_file": f"appendix/formal/{slug}/Solution.lean",
                "solution_sha256": sol_sha,
                "toolchain": "leanprover/lean4:v4.16.0",
                "lean_version": "Lean (version 4.16.0)",
                "verification_mode": "kernel-defeq",
                "status": "kernel-verified",
                "sorries": "0",
                "axioms": "",
                "verified_utc": now_utc,
            })
        with (app / "sources.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(SOURCE_COLS), lineterminator="\n")
            w.writeheader()
            w.writerow({
                "claim_id": "FM1",
                "source_title": f"Lean 4 proof {slug}",
                "url": f"appendix/formal/{slug}/Solution.lean",
                "tier": "Tier 1",
                "accessed_date": today_ymd,
                "data_as_of": today_ymd[:7],
                "kind": "formal-proof",
                "sha256": sol_sha,
                "selection": "agent-fetched",
                "retrieved_utc": now_utc,
            })
        (app / "analysis.py").write_text("print('ok')\n", encoding="utf-8")
        (app / "output.txt").write_text("ok\n", encoding="utf-8")
        report_text = "\n".join([
            "# Study Report",
            f"**As-Of Date:** {today_ymd}",
            "",
            "## 1. Executive Summary",
            "Formal proof study summary with calibrated verdict across verified evidence.",
            "",
            "## 2. Framing & Hypotheses",
            "H0: The identity does not hold universally. H1: The identity holds under the formal axioms.",
            "",
            "## 3. Methodology & Evidence Standards",
            "Formal Lean 4 verification methodology and provenance standards.",
            "",
            "## 4. Findings",
            "Under the formal model, the theorem holds [@FM1].",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Scope boundaries and counter-evidence examined.",
            "",
            "## 6. Claim-Evidence Matrix",
            "| Claim | Discipline | Evidence | Tag | Falsifier |",
            "| :- | :- | :- | :- | :- |",
            f"| Under the formal model, trace identity holds | Formal Sciences | Lean 4 proof [@FM1], Tier 1, {today_ymd[:7]} | `[Strong]` | Counterexample violating integer axioms |",
            "",
            "## 7. Limitations & Open Questions",
            "Formal-scope limitations and open questions documented clearly.",
            "",
        ])
        (rep / "report.md").write_text(report_text, encoding="utf-8")
        return proj, report_text

    def test_validator_surfaces_replay_trivial_stmt_warning_from_verify_json(self) -> None:
        replay_warn = (
            "Challenge.lv_trace_zero: statement closes automatically by subst/rfl/omega/simp "
            "regardless of Solution.lean length"
        )
        expanded_sol = (
            "import Challenge\n"
            "namespace Solution\n"
            "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
            "    (r - a * P) + (b * N - d) = 0 := by\n"
            "  subst hr\n"
            "  subst hd\n"
            "  rw [Int.sub_self, Int.sub_self, Int.add_zero]\n"
            "end Solution\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            proj, report_text = self._build_formal_report(
                rep,
                slug="trivial_replay",
                solution_src=expanded_sol,
                verify_trivial_warnings=[replay_warn],
            )
            self.assertEqual(formal_math.scan_project_hazards(proj)["trivial_proof_warnings"], [])
            errs, warns = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            hits = [w for w in warns if replay_warn in w]
            self.assertTrue(hits, f"Expected replay trivial warning in warnings, got warns={warns}, errs={errs}")
            self.assertEqual(codes.classify_message(hits[0])[0], "P4-LEAN")
            self.assertFalse(any(replay_warn in e for e in errs), errs)

    def test_validator_deduplicates_static_and_verify_json_trivial_warnings(self) -> None:
        static_warn = "single_tactic_proof:lv_trace_zero:omega"
        replay_warn = (
            "Challenge.lv_trace_zero: statement closes automatically by subst/rfl/omega/simp "
            "regardless of Solution.lean length"
        )
        single_tactic_sol = (
            "import Challenge\n"
            "namespace Solution\n"
            "theorem lv_trace_zero (r a b d N P : Int) (hr : r = a * P) (hd : d = b * N) :\n"
            "    (r - a * P) + (b * N - d) = 0 := by omega\n"
            "end Solution\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            proj, report_text = self._build_formal_report(
                rep,
                slug="trivial_dedup",
                solution_src=single_tactic_sol,
                verify_trivial_warnings=[static_warn, replay_warn, replay_warn],
            )
            self.assertEqual(formal_math.scan_project_hazards(proj)["trivial_proof_warnings"], [static_warn])
            errs, warns = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            hits = [w for w in warns if "proof exhibits triviality signal(s)" in w]
            self.assertEqual(len(hits), 1, warns)
            self.assertEqual(hits[0].count(static_warn), 1, hits[0])
            self.assertEqual(hits[0].count(replay_warn), 1, hits[0])
            self.assertEqual(codes.classify_message(hits[0])[0], "P4-LEAN")
            self.assertEqual([e for e in errs if "triviality" in e], [], errs)


class TestProvenanceGuardsR6(unittest.TestCase):
    ANTI_CONTAM_LINE = (
        "Never read .py scripts or analysis outputs inside a pre-existing datos/ or prior-run folder "
        "before sealing appendix/preregistration.json (inventory data files only via local_data.py inventory)."
    )

    @staticmethod
    def _write_csv(path: Path, cols: tuple[str, ...], rows: list[dict[str, str]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(cols), extrasaction="ignore", restval="", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    @staticmethod
    def _report_with_cites(cites: str) -> str:
        return "\n".join([
            "# Study Report",
            "**As-Of Date:** 2026-12-01",
            "",
            "## 1. Executive Summary",
            "This executive summary provides sufficient context and states the calibrated verdict clearly across the evaluated evidence base.",
            "",
            "## 2. Framing & Hypotheses",
            "H0: No measurable effect exists under the baseline specification. H1: A measurable effect exists under the empirical test.",
            "",
            "## 3. Methodology & Evidence Standards",
            "Methodology, primary data provenance, and evidence tier criteria are documented thoroughly.",
            "",
            "## 4. Findings",
            f"Empirical analysis findings are grounded in primary records {cites} with calibrated confidence tags.",
            "",
            "## 5. Counter-Evidence & Alternative Explanations",
            "Counter-evidence, sensitivity checks, and alternative explanations are examined in detail.",
            "",
            "## 6. Claim-Evidence Matrix",
            "| Claim | Discipline | Evidence | Tag | Falsifier |",
            "| :- | :- | :- | :- | :- |",
            f"| Baseline observation holds | Science | {cites}, Tier 2 | `[Moderate]` | Independent replication |",
            f"| Secondary check holds | Science | {cites}, Tier 2 | `[Preliminary]` | Alternative specification |",
            "",
            "## 7. Limitations & Open Questions",
            "Limitations, unretrieved sources, and open questions are documented clearly in this section.",
            "",
        ])

    def test_skill_md_forbids_reading_prior_scripts_before_prereg_and_under_275_lines(self) -> None:
        skill_md = TESTS_DIR.parent / "skills" / "heurisma" / "SKILL.md"
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLess(len(lines), 275, f"SKILL.md has {len(lines)} lines (must stay < 275)")
        stage0 = text.split("### Stage 0:", 1)[1].split("### Stage 1:", 1)[0]
        self.assertIn(self.ANTI_CONTAM_LINE, stage0)

    def test_validator_warns_on_oa_abstract_only_without_download_attempt(self) -> None:
        doi = "10.1038/nature10832"
        expected_msg = (
            f"Source 'C1' ({doi}) is marked '(abstract only)' despite open-access arXiv/PMC availability "
            f"with no failed full-text attempt logged in appendix/data_attempts.csv."
        )
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            app = rep / "appendix"
            app.mkdir(parents=True)
            (app / "analysis.py").write_text("print('ok')\n", encoding="utf-8")
            (app / "output.txt").write_text("ok\n", encoding="utf-8")
            report_text = self._report_with_cites("[@C1]")
            (rep / "report.md").write_text(report_text, encoding="utf-8")

            rec = base.empty_record()
            rec.update({
                "doi": doi,
                "title": "Open Access Paper",
                "work_type": "article",
                "is_retracted": "false",
                "is_oa": "true",
                "oa_url": "https://arxiv.org/pdf/1105.2071",
                "via": "api",
                "retrieved_utc": "2026-12-01T00:05:00Z",
                "query_id": "Q1",
            })
            self._write_csv(app / "papers.csv", PAPER_COLS, [rec])
            self._write_csv(app / "sources.csv", SOURCE_COLS, [{
                "claim_id": "C1",
                "source_title": "Open Access Paper (abstract only)",
                "url": f"https://doi.org/{doi}",
                "tier": "Tier 2",
                "accessed_date": "2026-12-01",
                "data_as_of": "2026",
                "kind": "literature",
                "sha256": "",
                "selection": "agent-fetched",
                "retrieved_utc": "2026-12-01T00:05:00Z",
            }])
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [])

            errs2, warns2 = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertIn(expected_msg, warns2, warns2)
            self.assertNotIn(expected_msg, errs2, errs2)
            self.assertEqual(codes.classify_message(expected_msg)[0], "P3-PAPER")

            # Must remain a warning (never a hard error) at Level 3 as well
            errs3, warns3 = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            self.assertIn(expected_msg, warns3, warns3)
            self.assertNotIn(expected_msg, errs3, errs3)

            # A metadata-only Crossref 404 lookup must NOT silence the unattempted OA full-text warning
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [{
                "target_series": "crossref request",
                "source_tried": "crossref",
                "query_or_endpoint": f"GET https://api.crossref.org/works/{doi}",
                "outcome": "HTTP 404",
                "failure_reason": "HTTP Error 404: Not Found",
                "fallback_used": "",
                "attempted_utc": "2026-12-01T00:04:50Z",
            }])
            _, warns_meta = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertIn(expected_msg, warns_meta, warns_meta)

            # Logging a rejected full-text attempt for that DOI silences the warning
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [{
                "target_series": f"{doi} full text",
                "source_tried": "arxiv",
                "query_or_endpoint": "GET https://arxiv.org/pdf/1105.2071.pdf",
                "outcome": "rejected",
                "failure_reason": "landing page returned instead of PDF",
                "fallback_used": "",
                "attempted_utc": "2026-12-01T00:05:10Z",
            }])
            _, warns_after = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertNotIn(expected_msg, warns_after, warns_after)

            # (solo resumen) + PMC URL in oa_urls with missing data_attempts.csv triggers warning; publisher-only OA does not
            (app / "data_attempts.csv").unlink()
            doi_pmc = "10.1038/nature99999"
            doi_pub = "10.1038/nature88888"
            rec_pmc = base.empty_record()
            rec_pmc.update({
                "doi": doi_pmc,
                "title": "PMC Paper",
                "work_type": "article",
                "is_retracted": "false",
                "is_oa": "true",
                "oa_urls": "https://pmc.ncbi.nlm.nih.gov/articles/PMC5183127/",
                "via": "api",
                "retrieved_utc": "2026-12-01T00:05:00Z",
                "query_id": "Q1",
            })
            rec_pub = base.empty_record()
            rec_pub.update({
                "doi": doi_pub,
                "title": "Publisher OA Paper",
                "work_type": "article",
                "is_retracted": "false",
                "is_oa": "true",
                "oa_url": "https://publisher.example/open.pdf",
                "via": "api",
                "retrieved_utc": "2026-12-01T00:05:00Z",
                "query_id": "Q1",
            })
            self._write_csv(app / "papers.csv", PAPER_COLS, [rec_pmc, rec_pub])
            self._write_csv(app / "sources.csv", SOURCE_COLS, [
                {
                    "claim_id": "C1",
                    "source_title": "PMC Paper (solo resumen)",
                    "url": f"https://doi.org/{doi_pmc}",
                    "tier": "Tier 2",
                    "accessed_date": "2026-12-01",
                    "data_as_of": "2026",
                    "kind": "literature",
                    "sha256": "",
                    "selection": "agent-fetched",
                    "retrieved_utc": "2026-12-01T00:05:00Z",
                },
                {
                    "claim_id": "C2",
                    "source_title": "Publisher OA Paper (abstract only)",
                    "url": f"https://doi.org/{doi_pub}",
                    "tier": "Tier 2",
                    "accessed_date": "2026-12-01",
                    "data_as_of": "2026",
                    "kind": "literature",
                    "sha256": "",
                    "selection": "agent-fetched",
                    "retrieved_utc": "2026-12-01T00:05:00Z",
                },
            ])
            _, warns_pmc = validate_report.validate_report_full(self._report_with_cites("[@C1; @C2]"), level=2, report_dir=rep)
            expected_pmc = (
                f"Source 'C1' ({doi_pmc}) is marked '(abstract only)' despite open-access arXiv/PMC availability "
                f"with no failed full-text attempt logged in appendix/data_attempts.csv."
            )
            self.assertIn(expected_pmc, warns_pmc, warns_pmc)
            self.assertFalse(any(doi_pub in w and "open-access arXiv/PMC" in w for w in warns_pmc), warns_pmc)

    def test_validator_warns_on_post_output_limitation_attempt(self) -> None:
        target = "Missing benchmark series"
        out_utc = "2026-12-01T00:37:36Z"
        att_utc = "2026-12-01T00:38:14Z"
        expected_msg = (
            f"Data attempt for '{target}' in appendix/data_attempts.csv was logged after output.txt "
            f"({att_utc} > {out_utc}) with no prior attempt."
        )
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            app = rep / "appendix"
            app.mkdir(parents=True)
            (app / "analysis.py").write_text("print('ok')\n", encoding="utf-8")
            (app / "output.txt").write_text("ok\n", encoding="utf-8")
            report_text = self._report_with_cites("[@O1]")
            (rep / "report.md").write_text(report_text, encoding="utf-8")

            self._write_csv(app / "sources.csv", SOURCE_COLS, [{
                "claim_id": "O1",
                "source_title": "Analysis output",
                "url": "appendix/output.txt",
                "tier": "Tier 2",
                "accessed_date": "2026-12-01",
                "data_as_of": "2026-12",
                "kind": "own-computation",
                "sha256": "",
                "selection": "agent-fetched",
                "retrieved_utc": out_utc,
            }])
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [
                {
                    "target_series": target,
                    "source_tried": "API",
                    "query_or_endpoint": "GET https://api.example/series",
                    "outcome": "not used",
                    "failure_reason": "unavailable",
                    "fallback_used": "limitation",
                    "attempted_utc": att_utc,
                },
                {
                    "target_series": f"  {target.lower()}  ",
                    "source_tried": "Mirror",
                    "query_or_endpoint": "GET https://mirror.example/series",
                    "outcome": "not found",
                    "failure_reason": "404",
                    "fallback_used": "limitation",
                    "attempted_utc": "2026-12-01T00:39:00Z",
                },
            ])

            errs2, warns2 = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertIn(expected_msg, warns2, warns2)
            self.assertEqual(warns2.count(expected_msg), 1, warns2)
            self.assertNotIn(expected_msg, errs2, errs2)
            self.assertEqual(codes.classify_message(expected_msg)[0], "P0-DATA")
            self.assertEqual(
                codes.classify_message(
                    "Data attempt for 'user-curated inherited file' in appendix/data_attempts.csv "
                    "was logged after output.txt (2026-12-01T00:38:14Z > 2026-12-01T00:37:36Z) with no prior attempt."
                )[0],
                "P0-DATA",
            )

            # Must remain a warning (never a hard error) at Level 3 as well
            errs3, warns3 = validate_report.validate_report_full(report_text, level=3, report_dir=rep)
            self.assertIn(expected_msg, warns3, warns3)
            self.assertNotIn(expected_msg, errs3, errs3)

            # Adding an earlier attempt for the same target silences the warning
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [
                {
                    "target_series": target,
                    "source_tried": "API",
                    "query_or_endpoint": "GET https://api.example/series",
                    "outcome": "HTTP 404",
                    "failure_reason": "not found",
                    "fallback_used": "",
                    "attempted_utc": "2026-12-01T00:05:00Z",
                },
                {
                    "target_series": target,
                    "source_tried": "API",
                    "query_or_endpoint": "GET https://api.example/series",
                    "outcome": "not used",
                    "failure_reason": "unavailable",
                    "fallback_used": "limitation",
                    "attempted_utc": att_utc,
                },
            ])
            _, warns_after = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertNotIn(expected_msg, warns_after, warns_after)

            # A post-output row with outcome="used" or without an output.txt own-computation timestamp does not warn
            self._write_csv(app / "data_attempts.csv", ATTEMPT_COLS, [{
                "target_series": target,
                "source_tried": "API",
                "query_or_endpoint": "GET https://api.example/series",
                "outcome": "used",
                "failure_reason": "",
                "fallback_used": "primary",
                "attempted_utc": att_utc,
            }])
            _, warns_used = validate_report.validate_report_full(report_text, level=2, report_dir=rep)
            self.assertFalse(any("logged after output.txt" in w for w in warns_used), warns_used)


class TestSvgChartsPolish(unittest.TestCase):
    def test_large_grouped_horizontal_bar_is_compact(self) -> None:
        groups = [f"C{i}" for i in range(1, 11)] + ["H-L 1847-1903", "H-L 1900-1920", "Isle R."]
        chart = {
            "id": "compact_grouped",
            "type": "bar",
            "title": "13-Group Comparison",
            "y": {"label": "Correlation"},
            "groups": groups,
            "series": [
                {"name": "Model A", "values": [0.4 + 0.03 * i for i in range(13)]},
                {"name": "Model B", "values": [0.3 + 0.02 * i for i in range(13)]},
                {"name": "Model C", "values": [0.2 + 0.04 * i for i in range(13)]},
            ],
        }
        svg = svg_charts.render_chart_svg(chart)
        self.assertIn('data-bar-layout="horizontal"', svg)
        m = re.search(r'viewBox="0 0 680 (\d+)"', svg)
        self.assertIsNotNone(m, msg=svg[:300])
        height = int(m.group(1))
        self.assertLessEqual(height, 560)
        self.assertIn('height="8.5"', svg)
        self.assertIn('font-size="9"', svg)
        self.assertEqual(svg_charts.chart_warnings(chart), [])

    def test_small_bar_chart_dimensions_unchanged(self) -> None:
        horiz_chart = {
            "id": "small_horiz",
            "type": "bar",
            "title": "Small Horizontal Bar",
            "groups": [
                "Category-Label-With-Long-Token-Alpha-1",
                "Category-Label-With-Long-Token-Beta-2",
                "Category-Label-With-Long-Token-Gamma-3",
                "Category-Label-With-Long-Token-Delta-4",
            ],
            "series": [
                {"name": "Series 1", "values": [12.0, 24.0, 18.0, 30.0]},
                {"name": "Series 2", "values": [15.0, 20.0, 22.0, 28.0]},
            ],
        }
        svg_h = svg_charts.render_chart_svg(horiz_chart)
        self.assertIn('data-bar-layout="horizontal"', svg_h)
        self.assertIn('height="14.0"', svg_h)
        self.assertIn('font-size="10"', svg_h)

        single_series_horiz = {
            "id": "single_series_10",
            "type": "bar",
            "title": "Single Series 10 Groups",
            "groups": [f"Long-Category-Identifier-{i:02d}" for i in range(1, 11)],
            "series": [{"name": "Only", "values": [float(i) for i in range(1, 11)]}],
        }
        svg_s1 = svg_charts.render_chart_svg(single_series_horiz)
        self.assertIn('data-bar-layout="horizontal"', svg_s1)
        self.assertIn('height="14.0"', svg_s1)
        self.assertIn('font-size="10"', svg_s1)

        vert_chart = {
            "id": "small_vert",
            "type": "bar",
            "title": "Small Vertical Bar",
            "groups": ["A", "B", "C", "D"],
            "series": [
                {"name": "Series 1", "values": [12.0, 24.0, 18.0, 30.0]},
                {"name": "Series 2", "values": [15.0, 20.0, 22.0, 28.0]},
            ],
        }
        svg_v = svg_charts.render_chart_svg(vert_chart)
        self.assertIn('data-bar-layout="vertical"', svg_v)
        self.assertIn('viewBox="0 0 680 304"', svg_v)

    def test_prettify_chart_text_formats_log10_log2_and_rho(self) -> None:
        self.assertEqual(svg_charts._prettify_chart_text("log10 species"), "log₁₀ species")
        self.assertEqual(svg_charts._prettify_chart_text("log2 fold change"), "log₂ fold change")
        self.assertEqual(svg_charts._prettify_chart_text("Spearman rho"), "Spearman ρ")
        self.assertEqual(svg_charts._prettify_chart_text("log100 catalog10"), "log100 catalog10")

        scatter = {
            "id": "log10_scatter",
            "type": "scatter",
            "title": "log2 scaling and Spearman rho",
            "x": {"label": "log10 species"},
            "y": {"label": "log10 links"},
            "series": [
                {"name": "log2 series", "points": [[1.0, 1.5], [2.0, 3.0], [3.0, 4.2]]},
                {"name": "log10 fit", "points": [[1.0, 1.4], [2.0, 2.9], [3.0, 4.3]]},
            ],
        }
        svg_s = svg_charts.render_chart_svg(scatter)
        self.assertIn("log₁₀ species", svg_s)
        self.assertIn("log₁₀ links", svg_s)
        self.assertIn("log₂ scaling and Spearman ρ", svg_s)
        self.assertIn("log₂ series", svg_s)
        self.assertIn("log₁₀ fit", svg_s)
        # Raw dict is never mutated
        self.assertEqual(scatter["id"], "log10_scatter")
        self.assertEqual(scatter["x"]["label"], "log10 species")
        self.assertEqual(scatter["y"]["label"], "log10 links")

        bar = {
            "id": "rho_bar",
            "type": "bar",
            "title": "Rank Correlation",
            "y": {"label": "Spearman rho"},
            "groups": ["G1", "G2"],
            "series": [{"name": "rho", "values": [0.45, 0.72]}],
        }
        svg_b = svg_charts.render_chart_svg(bar)
        self.assertIn("Spearman ρ", svg_b)

    def test_lint_warns_when_bar_chart_exceeds_650px(self) -> None:
        chart = {
            "id": "tall_bar",
            "type": "bar",
            "title": "25-Group Chart",
            "groups": [f"Category {i:02d}" for i in range(1, 26)],
            "series": [
                {"name": "S1", "values": [10.0 + i for i in range(25)]},
                {"name": "S2", "values": [20.0 + i for i in range(25)]},
                {"name": "S3", "values": [30.0 + i for i in range(25)]},
            ],
        }
        warns = svg_charts.chart_warnings(chart)
        hits = [w for w in warns if "tall_bar" in w and "650" in w]
        self.assertTrue(hits, msg=warns)
        self.assertEqual(codes.classify_message(hits[0])[0], "FIG-DESIGN")


class TestSafeZipAndManifest(unittest.TestCase):
    @staticmethod
    def _write_zip(path: Path, members: dict[str, bytes], compress_type: int = zipfile.ZIP_DEFLATED) -> None:
        with zipfile.ZipFile(path, "w", compression=compress_type) as zf:
            for name, payload in members.items():
                zf.writestr(name, payload)

    @staticmethod
    def _seed_download(
        appendix: Path,
        rel_path: str,
        content: bytes,
        url: str = "https://example.org/dataset/item",
    ) -> str:
        target = appendix / "data" / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        fetch_lib._log_download(
            appendix / "download_log.csv",
            {
                "file": rel_path,
                "url": url,
                "retrieved_utc": "2026-12-01T12:00:00Z",
                "bytes": len(content),
                "sha256": digest,
            },
        )
        return digest

    def test_read_zip_member_reads_normal_file_and_rejects_zip_bomb_and_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Normal archive returns exact member bytes
            normal_zip = root / "normal.zip"
            expected = b"species,count\nDaphnia,42\n"
            self._write_zip(normal_zip, {"data/sample.csv": expected, "notes.txt": b"ok"})
            self.assertEqual(local_data.read_zip_member(normal_zip, "data/sample.csv"), expected)

            with zipfile.ZipFile(normal_zip) as zf:
                self.assertEqual(local_data.check_zip_safe(zf, max_bytes=512), 1024)
                self.assertEqual(local_data._check_xlsx_zip(zf), local_data._max_bytes() * 2)

            # Requesting traversal/leading-slash member name is rejected even on a normal zip
            for bad_member in ("../escape.txt", "/abs.txt", "\\win.txt"):
                with self.assertRaises(ValueError):
                    local_data.read_zip_member(normal_zip, bad_member)

            # 2. >100x compression ratio zip bomb (>= 1 MB of zeros) raises ValueError
            bomb_zip = root / "bomb.zip"
            self._write_zip(bomb_zip, {"zeros.bin": b"\x00" * (2 * 1024 * 1024)})
            with self.assertRaises(ValueError) as bomb_ctx:
                local_data.read_zip_member(bomb_zip, "zeros.bin")
            self.assertRegex(str(bomb_ctx.exception), r"(?i)ratio|bomb|uncompressed")

            # 3. Archive containing ../escape.txt or leading slash raises ValueError
            trav_zip = root / "traversal.zip"
            self._write_zip(trav_zip, {"safe.txt": b"hello", "../escape.txt": b"pwned"})
            with self.assertRaises(ValueError):
                local_data.read_zip_member(trav_zip, "safe.txt")
            with self.assertRaises(ValueError):
                local_data.read_zip_member(trav_zip, "../escape.txt")

            slash_zip = root / "leading_slash.zip"
            self._write_zip(slash_zip, {"/etc/passwd": b"root:x:0:0"})
            with self.assertRaises(ValueError):
                local_data.read_zip_member(slash_zip, "/etc/passwd")

            # 4. Symlinked zip path raises ValueError
            link_zip = root / "link.zip"
            os.symlink(normal_zip, link_zip)
            with self.assertRaises(ValueError):
                local_data.read_zip_member(link_zip, "data/sample.csv")

            # 5. Member exceeding max_bytes cap raises ValueError
            capped_zip = root / "capped.zip"
            self._write_zip(capped_zip, {"big.txt": b"A" * 2048}, compress_type=zipfile.ZIP_DEFLATED)
            with self.assertRaises(ValueError):
                local_data.read_zip_member(capped_zip, "big.txt", max_bytes=1024)

    def test_register_manifest_hashes_all_downloads_and_detects_missing_or_tampered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            app.mkdir()
            sources_csv = app / "sources.csv"
            dl_log = app / "download_log.csv"

            sh1 = self._seed_download(app, "mangal_int_80.json", b'{"id": 80}\n', "https://mangal.io/api/v2/80")
            sh2 = self._seed_download(app, "mangal_int_81.json", b'{"id": 81}\n', "https://mangal.io/api/v2/81")
            sh3 = self._seed_download(app, "nested/mangal_int_82.json", b'{"id": 82}\n', "https://mangal.io/api/v2/82")

            files = ["mangal_int_80.json", "mangal_int_81.json", "nested/mangal_int_82.json"]
            expected_pairs = sorted([
                ("mangal_int_80.json", sh1),
                ("mangal_int_81.json", sh2),
                ("nested/mangal_int_82.json", sh3),
            ])
            expected_manifest_sha = hashlib.sha256(
                "\n".join(f"{name}:{sha}" for name, sha in expected_pairs).encode("utf-8")
            ).hexdigest()

            row = local_data.register_manifest(
                sources_csv,
                dl_log,
                claim_id="C1",
                title="Mangal Ecological Networks",
                url="https://mangal.io/api/v2/",
                tier="Tier 1",
                files=files,
                data_as_of="2026-12-01",
            )
            self.assertEqual(row["claim_id"], "C1")
            self.assertEqual(row["sha256"], expected_manifest_sha)
            self.assertEqual(
                row["source_title"],
                f"Mangal Ecological Networks (3 files, manifest sha256 {expected_manifest_sha})",
            )
            self.assertEqual(row["url"], "https://mangal.io/api/v2/")
            self.assertEqual(row["tier"], "Tier 1")
            self.assertEqual(row["kind"], "data")
            self.assertEqual(row["selection"], "agent-fetched")
            self.assertRegex(row["retrieved_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

            saved = local_data._read_rows(sources_csv)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["sha256"], expected_manifest_sha)

            # Reversed file order produces the exact same deterministic manifest SHA-256
            sources_rev = app / "sources_rev.csv"
            row_rev = local_data.register_manifest(
                sources_rev,
                dl_log,
                claim_id="C1",
                title="Mangal Ecological Networks (sha256 pre-tagged)",
                url="https://mangal.io/api/v2/",
                tier="Tier 1",
                files=list(reversed(files)),
            )
            self.assertEqual(row_rev["sha256"], expected_manifest_sha)
            self.assertEqual(row_rev["source_title"], "Mangal Ecological Networks (sha256 pre-tagged)")

            # Updating one file + download_log changes the manifest sha256
            self._seed_download(app, "mangal_int_81.json", b'{"id": 81, "v": 2}\n', "https://mangal.io/api/v2/81")
            row_updated = local_data.register_manifest(
                sources_csv,
                dl_log,
                claim_id="C1b",
                title="Mangal Ecological Networks v2",
                url="https://mangal.io/api/v2/",
                tier="Tier 1",
                files=files,
            )
            self.assertNotEqual(row_updated["sha256"], expected_manifest_sha)

            # Formula injection neutralization via _append_row
            row_formula = local_data.register_manifest(
                sources_csv,
                dl_log,
                claim_id="C1f",
                title="=HYPERLINK(1)",
                url="https://mangal.io/api/v2/",
                tier="Tier 1",
                files=files,
            )
            stored_formula = local_data._read_rows(sources_csv)[-1]
            self.assertTrue(stored_formula["source_title"].startswith("'=HYPERLINK(1)"), stored_formula)
            self.assertEqual(row_formula["sha256"], row_updated["sha256"])

            count_before_err = len(local_data._read_rows(sources_csv))

            # Tampering one file without updating download_log raises ValueError
            (app / "data" / "mangal_int_80.json").write_bytes(b'{"id": 999}\n')
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv,
                    dl_log,
                    claim_id="C2",
                    title="Tampered",
                    url="https://mangal.io/api/v2/",
                    tier="Tier 1",
                    files=files,
                )

            # Deleting one file raises ValueError
            (app / "data" / "mangal_int_80.json").unlink()
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv,
                    dl_log,
                    claim_id="C3",
                    title="Missing",
                    url="https://mangal.io/api/v2/",
                    tier="Tier 1",
                    files=files,
                )

            # Empty files or traversal in files raises ValueError
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv, dl_log, claim_id="C4", title="Empty", url="https://x", tier="Tier 1", files=[]
                )
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv, dl_log, claim_id="C5", title="Trav", url="https://x", tier="Tier 1", files=["../escape.json"]
                )

            # Symlinked sources_csv, download_log, or data file raises ValueError
            sym_data = app / "data" / "sym.json"
            os.symlink(app / "data" / "mangal_int_81.json", sym_data)
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv, dl_log, claim_id="C6", title="Sym", url="https://x", tier="Tier 1", files=["sym.json"]
                )

            sym_sources = app / "sym_sources.csv"
            os.symlink(sources_csv, sym_sources)
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sym_sources, dl_log, claim_id="C7", title="SymSrc", url="https://x", tier="Tier 1", files=["mangal_int_81.json"]
                )

            sym_dl = app / "sym_dl.csv"
            os.symlink(dl_log, sym_dl)
            with self.assertRaises(ValueError):
                local_data.register_manifest(
                    sources_csv, sym_dl, claim_id="C8", title="SymDl", url="https://x", tier="Tier 1", files=["mangal_int_81.json"]
                )

            self.assertEqual(len(local_data._read_rows(sources_csv)), count_before_err)

    def test_register_manifest_cli_with_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            app.mkdir()
            sources_csv = app / "sources.csv"
            dl_log = app / "download_log.csv"

            sh_a = self._seed_download(app, "chemostat_01.csv", b"t,n\n0,10\n", "https://example.org/c/1")
            sh_b = self._seed_download(app, "chemostat_02.csv", b"t,n\n1,20\n", "https://example.org/c/2")
            self._seed_download(app, "other.csv", b"x\n1\n", "https://example.org/other")

            expected_sha = hashlib.sha256(
                f"chemostat_01.csv:{sh_a}\nchemostat_02.csv:{sh_b}".encode("utf-8")
            ).hexdigest()

            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = local_data.main([
                    "register-manifest",
                    "--sources", str(sources_csv),
                    "--download-log", str(dl_log),
                    "--claim", "C2",
                    "--title", "Chemostat Experiments",
                    "--url", "https://example.org/chemostat/",
                    "--tier", "Tier 1",
                    "--pattern", "chemostat_*.csv",
                    "--data-as-of", "2026-11-30",
                ])
            self.assertEqual(rc, 0, msg=err_buf.getvalue())

            rows = local_data._read_rows(sources_csv)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["claim_id"], "C2")
            self.assertEqual(rows[0]["sha256"], expected_sha)
            self.assertEqual(
                rows[0]["source_title"],
                f"Chemostat Experiments (2 files, manifest sha256 {expected_sha})",
            )
            self.assertEqual(rows[0]["url"], "https://example.org/chemostat/")
            self.assertEqual(rows[0]["tier"], "Tier 1")
            self.assertEqual(rows[0]["data_as_of"], "2026-11-30")

            # Unmatched pattern fails cleanly with exit 1
            err2 = io.StringIO()
            with redirect_stderr(err2):
                rc2 = local_data.main([
                    "register-manifest",
                    "--sources", str(sources_csv),
                    "--download-log", str(dl_log),
                    "--claim", "C3",
                    "--title", "Missing",
                    "--url", "https://example.org/missing/",
                    "--tier", "Tier 1",
                    "--pattern", "nope_*.csv",
                ])
            self.assertEqual(rc2, 1)
            self.assertIn("Error:", err2.getvalue())


if __name__ == "__main__":
    unittest.main()
