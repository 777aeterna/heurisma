"""Phase 5 regression tests: D10-D14, QUOTE JSON unescape, P1-VERDICT polish, and Design Limits docs."""

from __future__ import annotations

import csv
import datetime as _dt
import io
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_ROOT = REPO_ROOT / "skills" / "heurisma"
SCRIPTS_DIR = SKILL_ROOT / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_data  # noqa: E402
import mutations as M  # noqa: E402
import svg_charts  # noqa: E402
import validate_report  # noqa: E402
from checks import codes, gates, numeric  # noqa: E402


class TestD10GatesQuoteUnescapeAndCheckGate(unittest.TestCase):
    def test_quote_matching_unescapes_json_escaped_double_quotes(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            run_json = ws / "appendix" / "run.json"
            run_json.write_text('{\n  "run_started_utc": "2026-11-20T08:00:00Z"\n}\n', encoding="utf-8")
            qa_hash = gates.gate_hash(ws, "qa")
            draft = (
                "MODE: subagent\n"
                f"REVIEWED-SHA256: {qa_hash}\n"
                "REVIEWED-UTC: 2026-11-20T12:00:00Z\n"
                'QUOTE: appendix/run.json:2: "\\"run_started_utc\\": \\"2026-11-20T08:00:00Z\\""\n'
                'QUOTE: appendix/sources.csv:1: "claim_id,source_title"\n'
                "\nQA: PASS\n"
                + "\n".join(f"{i} PASS — verified item {i} cleanly with evidence." for i in range(1, 9))
                + "\nFAIL count: 0\n"
                + "Substantive QA evidence padding for length requirement. " * 6
            )
            issues = gates.check_gate_draft(ws, "qa", draft)
            self.assertEqual(issues, [], issues)

            # A genuinely wrong JSON quote must still fail
            bad_draft = draft.replace('\\"2026-11-20T08:00:00Z\\"', '\\"2099-01-01T00:00:00Z\\"')
            bad_issues = gates.check_gate_draft(ws, "qa", bad_draft)
            self.assertTrue(any("quotes appendix/run.json:2" in m for m in bad_issues), bad_issues)

            # A whitespace-only QUOTE must never bypass line matching
            self.assertFalse(gates._quote_matches_line("   ", "claim_id,source_title"))
            blank_draft = draft.replace(
                'QUOTE: appendix/sources.csv:1: "claim_id,source_title"',
                'QUOTE: appendix/sources.csv:1: "   "',
            )
            blank_issues = gates.check_gate_draft(ws, "qa", blank_draft)
            self.assertTrue(any("quotes appendix/sources.csv:1" in m for m in blank_issues), blank_issues)
        finally:
            tmp.cleanup()

    def test_check_gate_draft_detects_all_format_and_binding_defects(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            qa_hash = gates.gate_hash(ws, "qa")
            valid_qa = (
                "MODE: subagent\n"
                f"REVIEWED-SHA256: {qa_hash}\n"
                "REVIEWED-UTC: 2026-11-20T12:00:00Z\n"
                'QUOTE: appendix/sources.csv:1: "claim_id"\n'
                'QUOTE: appendix/sources.csv:1: "source_title"\n'
                "\nQA: PASS\n"
                + "\n".join(f"{i} PASS — verified check {i} cleanly." for i in range(1, 9))
                + "\nFAIL count: 0\n"
                + "Substantive verification detail for gate minimum length. " * 6
            )
            self.assertEqual(gates.check_gate_draft(ws, "qa", valid_qa), [])

            # Too short
            short_issues = gates.check_gate_draft(ws, "qa", "QA: PASS")
            self.assertTrue(any("under" in m for m in short_issues), short_issues)

            # Duplicate REVIEWED-SHA256
            dup = valid_qa + f"\nREVIEWED-SHA256: {qa_hash}\n"
            dup_issues = gates.check_gate_draft(ws, "qa", dup)
            self.assertTrue(any("REVIEWED-SHA256 lines" in m for m in dup_issues), dup_issues)

            # Stale hash
            stale = valid_qa.replace(qa_hash, "0" * 64)
            stale_issues = gates.check_gate_draft(ws, "qa", stale)
            self.assertTrue(any("earlier version" in m for m in stale_issues), stale_issues)

            # Home path leak
            leaked_home = valid_qa + "\nChecked /home/alice/report.md\n"
            home_issues = gates.check_gate_draft(ws, "qa", leaked_home)
            self.assertTrue(any("home-directory path" in m for m in home_issues), home_issues)

            # Literal template marker outside QUOTE:
            leaked_marker = valid_qa + "\nFound {{num:pr_did_p}} in verdict.\n"
            marker_issues = gates.check_gate_draft(ws, "qa", leaked_marker)
            self.assertTrue(any("literal" in m for m in marker_issues), marker_issues)

            # Missing required gate marker
            no_fail_count = valid_qa.replace("FAIL count: 0", "Summary: ok")
            marker_missing = gates.check_gate_draft(ws, "qa", no_fail_count)
            self.assertTrue(any("missing marker" in m for m in marker_missing), marker_missing)
        finally:
            tmp.cleanup()

    def test_cli_check_gate_subcommand_passes_and_fails(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            # Default gate file (appendix/gates/qa.md) on golden workspace
            M.restamp_gates(ws)
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                rc = validate_report.main([str(ws / "report.md"), "--check-gate", "qa"])
            self.assertEqual(rc, 0, buf_err.getvalue())
            self.assertIn("Gate format OK: qa", buf_out.getvalue())

            # Explicit --gate-file with defect exits 1
            bad_file = ws / "draft_sv.md"
            bad_file.write_text("MODE: subagent\nSOURCE-VERIFIER: PASS\n", encoding="utf-8")
            buf_out2, buf_err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out2), redirect_stderr(buf_err2):
                rc2 = validate_report.main(
                    [str(ws / "report.md"), "--check-gate", "source_verifier", "--gate-file", str(bad_file)]
                )
            self.assertEqual(rc2, 1)
            self.assertTrue(buf_err2.getvalue().strip())
        finally:
            tmp.cleanup()

    def test_gate_prompts_document_quote_rule_check_gate_and_source_verifier_privacy(self) -> None:
        pairs = (
            ("reviewer.md", "heurisma-reviewer.md", "reviewer"),
            ("source-verifier.md", "heurisma-source-verifier.md", "source_verifier"),
            ("qa.md", "heurisma-qa.md", "qa"),
        )
        for portable, installed, gate in pairs:
            for path in (SKILL_ROOT / "references" / "agents" / portable, REPO_ROOT / "agents" / installed):
                text = path.read_text(encoding="utf-8")
                self.assertIn(f"--check-gate {gate}", text, msg=str(path))
                self.assertRegex(text, r"(?i)escap", msg=f"{path} missing QUOTE escaping rule")
                self.assertRegex(text, r"(?i)format-only|header, quote", msg=f"{path} missing format-only rule")
                self.assertNotIn("/home/", text, msg=str(path))
                self.assertNotIn("/Users/", text, msg=str(path))
        sv_text = (SKILL_ROOT / "references" / "agents" / "source-verifier.md").read_text(encoding="utf-8")
        self.assertRegex(sv_text, r"(?i)home-directory path")


class TestD11LocalDataKindAndUtcDate(unittest.TestCase):
    def test_cli_register_and_import_accept_kind_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"
            f1 = data_dir / "sim.csv"
            f1.write_text("x,y\n1,2\n", encoding="utf-8")
            f2 = root / "paper_notes.txt"
            f2.write_text("notes\n", encoding="utf-8")

            with redirect_stdout(io.StringIO()):
                rc1 = local_data.main([
                    "register", str(f1), "--sources", str(src_csv),
                    "--tier", "Tier 2", "--title", "Simulation", "--kind", "own-computation",
                ])
                rc2 = local_data.main([
                    "import", str(f2), "--into", str(data_dir), "--sources", str(src_csv),
                    "--tier", "Tier 3", "--title", "Notes", "--kind", "literature",
                ])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            with src_csv.open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["kind"] for r in rows], ["own-computation", "literature"])

    def test_register_local_uses_utc_date_for_accessed_date(self) -> None:
        class _FakeDateTime(_dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 1, 0, 30, 0, tzinfo=_dt.timezone.utc)

        class _FakeDate(_dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 30)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "a.csv"
            f.write_text("a\n1\n", encoding="utf-8")
            with mock.patch.object(local_data, "datetime", _FakeDateTime), mock.patch.object(local_data, "date", _FakeDate):
                row = local_data.register_local(f, root / "sources.csv", "Tier 3", "UTC test")
            self.assertEqual(row["accessed_date"], "2026-12-01")

    def test_data_protocol_documents_64_hex_sha_and_kind_flag(self) -> None:
        dp = (SKILL_ROOT / "references" / "data-protocol.md").read_text(encoding="utf-8")
        self.assertIn("64-hex", dp)
        self.assertNotIn("sha256` column (12-hex prefix)", dp)
        self.assertIn("--kind", dp)


class TestD12PreregComputationOnly(unittest.TestCase):
    def _seal_prereg(self, ws: Path) -> None:
        app = ws / "appendix"
        (app / "preregistration.json").unlink(missing_ok=True)
        # Temporarily hide output.txt/numbers.json while sealing
        saved = {}
        for name in ("output.txt", "numbers.json"):
            p = app / name
            if p.is_file():
                saved[name] = p.read_bytes()
                p.unlink()
        try:
            local_data.preregister(
                app,
                {"H0": "No difference between hybrid and office sites.", "H1": "Hybrid changes output."},
                "Exact stratified permutation tests.",
            )
        finally:
            for name, raw in saved.items():
                (app / name).write_bytes(raw)

    def test_computation_only_post_prereg_file_excused_when_documented_and_registered(self) -> None:
        for kind, sel in (("own-computation", "user-curated"), ("data", "agent-fetched")):
            with self.subTest(kind=kind, selection=sel):
                tmp, ws = M.fresh_workspace()
                try:
                    (ws / "appendix" / "download_log.csv").unlink(missing_ok=True)
                    self._seal_prereg(ws)
                    gen = ws / "appendix" / "data" / "sim_table.csv"
                    gen.write_text("k,val\n1,42\n", encoding="utf-8")
                    local_data.register_local(
                        gen, ws / "appendix" / "sources.csv",
                        tier="Tier 2", title="Computed simulation table",
                        claim_id="C9", relative_to=ws, kind=kind, selection=sel,
                        retrieved_utc="2026-11-20T12:00:00Z",
                    )
                    M._edit(
                        ws,
                        "report.md",
                        "## 3. Methodology & Evidence Standards",
                        "## 3. Methodology & Evidence Standards\n\nGenerated table `appendix/data/sim_table.csv` was computed after sealing.\n",
                    )
                    text = (ws / "report.md").read_text(encoding="utf-8")
                    _, warnings = validate_report.validate_report_full(text, level=2, report_dir=ws)
                    prereg_warns = [w for w in warnings if "sim_table.csv" in w and "preregistration" in w]
                    self.assertEqual(prereg_warns, [], prereg_warns)
                finally:
                    tmp.cleanup()

    def test_undocumented_or_user_curated_post_prereg_file_still_warns_and_m29_caught(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            (ws / "appendix" / "download_log.csv").unlink(missing_ok=True)
            self._seal_prereg(ws)
            gen = ws / "appendix" / "data" / "sim_table.csv"
            gen.write_text("k,val\n1,42\n", encoding="utf-8")
            # Registered as own-computation but NOT documented in Sec 3 -> must STILL warn
            local_data.register_local(
                gen, ws / "appendix" / "sources.csv",
                tier="Tier 2", title="Undocumented simulation",
                claim_id="C9", relative_to=ws, kind="own-computation",
            )
            text = (ws / "report.md").read_text(encoding="utf-8")
            _, warnings = validate_report.validate_report_full(text, level=2, report_dir=ws)
            self.assertTrue(any("sim_table.csv" in w and "preregistration" in w for w in warnings), warnings)
        finally:
            tmp.cleanup()

        # Documented in Section 3, no download_log.csv, kind=data + selection=user-curated -> MUST still warn P2-PREREG
        tmp_uc, ws_uc = M.fresh_workspace()
        try:
            (ws_uc / "appendix" / "download_log.csv").unlink(missing_ok=True)
            self._seal_prereg(ws_uc)
            curated = ws_uc / "appendix" / "data" / "curated_post.csv"
            curated.write_text("k,val\n1,99\n", encoding="utf-8")
            local_data.register_local(
                curated, ws_uc / "appendix" / "sources.csv",
                tier="Tier 2", title="User curated post-prereg table",
                claim_id="C10", relative_to=ws_uc, kind="data", selection="user-curated",
                retrieved_utc="2026-11-20T12:00:00Z",
            )
            M._edit(
                ws_uc,
                "report.md",
                "## 3. Methodology & Evidence Standards",
                "## 3. Methodology & Evidence Standards\n\nAdded `appendix/data/curated_post.csv` after sealing.\n",
            )
            text_uc = (ws_uc / "report.md").read_text(encoding="utf-8")
            _, warnings_uc = validate_report.validate_report_full(text_uc, level=2, report_dir=ws_uc)
            p2_warns = [
                w for w in warnings_uc
                if "curated_post.csv" in w and codes.classify_message(w)[0] == "P2-PREREG"
            ]
            self.assertTrue(p2_warns, warnings_uc)
        finally:
            tmp_uc.cleanup()

        # M29 must remain caught
        tmp2, ws2 = M.fresh_workspace()
        try:
            M.m29_data_file_added_after_prereg(ws2)
            M.rerender(ws2)
            msgs = M.detect(ws2)
            self.assertTrue(any("parameters.csv" in m and "preregistration" in m for m in msgs), msgs)
        finally:
            tmp2.cleanup()


class TestD13InventorySkippedFiles(unittest.TestCase):
    def test_inventory_return_type_and_inventory_with_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ok.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            (root / "archive.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            (root / "extra.ZIP").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            (root / "README").write_text("no ext", encoding="utf-8")
            (root / "cache.pyc").write_bytes(b"\x00")
            pc = root / "__pycache__"
            pc.mkdir()
            (pc / "x.bin").write_bytes(b"\x00")

            # Backward-compatible inventory()
            rows_only = local_data.inventory([str(root)])
            self.assertIsInstance(rows_only, list)
            self.assertEqual(len(rows_only), 1)

            rows, skipped = local_data.inventory_with_skipped([str(root)])
            self.assertEqual(len(rows), 1)
            self.assertEqual(skipped, {".zip": 2, "(no ext)": 1})

    def test_inventory_cli_prints_skipped_even_when_zero_supported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bundle.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = local_data.main(["inventory", str(root)])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("No local data files found", out)
            self.assertIn("Skipped 1 unsupported file(s): .zip (1)", out)


class TestD14SvgLegendWrappingAndNumericX(unittest.TestCase):
    def test_four_long_series_legend_wraps_without_overlapping_y_axis(self) -> None:
        chart = {
            "id": "four_long",
            "type": "line",
            "title": "Four Long Series",
            "x": {"label": "Sample size N"},
            "y": {"label": "Residual norm"},
            "series": [
                {"name": "Asymptotic analytic expansion (order 3)", "points": [[100, 1.0], [500, 0.4], [1000, 0.2]]},
                {"name": "Empirical Monte Carlo median estimate", "points": [[100, 1.1], [500, 0.45], [1000, 0.21]]},
                {"name": "Upper 95% bootstrap confidence envelope", "points": [[100, 1.3], [500, 0.52], [1000, 0.25]]},
                {"name": "Lower 95% bootstrap confidence envelope", "points": [[100, 0.9], [500, 0.38], [1000, 0.17]]},
            ],
        }
        svg = svg_charts.render_chart_svg(chart)
        root = ET.fromstring(svg)  # valid XML
        legend_xs: list[float] = []
        legend_ys: set[float] = set()
        y_label_y: float | None = None
        series_names = {s["name"] for s in chart["series"]}
        for el in root.iter("text"):
            txt = el.text or ""
            if txt in series_names:
                legend_xs.append(float(el.attrib["x"]))
                legend_ys.add(float(el.attrib["y"]))
            elif txt == "Residual norm":
                y_label_y = float(el.attrib["y"])
        self.assertEqual(len(legend_xs), 4)
        self.assertGreaterEqual(len(legend_ys), 2, f"Expected multi-row legend, got ys={legend_ys}")
        for lx in legend_xs:
            self.assertGreaterEqual(lx, 68.0, f"Legend text x={lx} went left of pad_l=68")
        # Also verify legend lines have x1 >= 68
        for el in root.iter("line"):
            if el.attrib.get("stroke-width") == "2.2":
                self.assertGreaterEqual(float(el.attrib["x1"]), 68.0)
        self.assertIsNotNone(y_label_y)
        self.assertGreater(y_label_y, max(legend_ys) + 6.0, f"Y label y={y_label_y} overlaps legend max y={max(legend_ys)}")

    def test_numeric_x_axis_uses_compact_domain_without_forcing_zero(self) -> None:
        chart = {
            "id": "compact_x",
            "type": "line",
            "title": "Compact Numeric X",
            "x": {"label": "N"},
            "y": {"label": "Error"},
            "series": [{"name": "Err", "points": [[100, 0.5], [500, 0.2], [1000, 0.1]]}],
        }
        svg = svg_charts.render_chart_svg(chart)
        ET.fromstring(svg)
        # X-axis tick labels sit at y = height - pad_b + 18; 0 must NOT be forced onto X axis
        root = ET.fromstring(svg)
        vb = [float(v) for v in root.attrib["viewBox"].split()]
        height = vb[3]
        x_tick_labels = [
            (el.text or "").strip()
            for el in root.iter("text")
            if el.attrib.get("text-anchor") == "middle" and abs(float(el.attrib["y"]) - (height - 48 + 18)) < 2.0
        ]
        self.assertNotIn("0", x_tick_labels, f"Numeric X axis forced 0: {x_tick_labels}")
        # First data point (x=100) should lie close to left plot edge (pad_l=68), not >120px in
        poly = next(el.attrib["points"] for el in root.iter("polyline"))
        first_px = float(poly.split()[0].split(",")[0])
        self.assertLess(first_px, 110.0, f"Excessive empty left margin: first point at x={first_px}")

        # Bar charts MUST still include 0
        bar_svg = svg_charts.render_chart_svg({
            "id": "bar_zero", "type": "bar", "title": "Bars",
            "series": [{"label": "A", "value": 100.0}, {"label": "B", "value": 200.0}],
        })
        ET.fromstring(bar_svg)
        self.assertIn(">0<", bar_svg)

    def test_grouped_bar_four_long_series_legend_wraps_and_valid_xml(self) -> None:
        chart = {
            "id": "bar_long_leg",
            "type": "bar",
            "title": "Grouped Bar",
            "groups": ["G1", "G2"],
            "y": {"label": "Score"},
            "series": [
                {"name": "Baseline reference specification (v1)", "values": [10.0, 20.0]},
                {"name": "Adjusted sensitivity specification (v2)", "values": [12.0, 22.0]},
                {"name": "Alternative robust estimator (Huber)", "values": [11.0, 21.0]},
                {"name": "Out-of-sample cross-validated model", "values": [13.0, 24.0]},
            ],
        }
        svg = svg_charts.render_chart_svg(chart)
        root = ET.fromstring(svg)
        names = {s["name"] for s in chart["series"]}
        ys = set()
        for el in root.iter("text"):
            if (el.text or "") in names:
                self.assertGreaterEqual(float(el.attrib["x"]), 68.0)
                ys.add(float(el.attrib["y"]))
        self.assertGreaterEqual(len(ys), 2)


class TestP1VerdictPolish(unittest.TestCase):
    def test_exponents_and_hyphenated_compounds_do_not_inflate_verdict_count(self) -> None:
        verdict = (
            "Across 3-regime, 5-fold tests of 2-body systems up to N = 10^5, "
            "error decays as N^(-3/2) and N^(1/5) with residual {{num:err_max}} [Moderate]."
        )
        n_sent, n_num = numeric._verdict_stats(verdict)
        self.assertEqual(n_sent, 1)
        # Only "10" (from 10^5) + 1 {{num:err_max}} = 2 (exponents and 3-regime/5-fold/2-body excluded)
        self.assertEqual(n_num, 2, f"Expected 2 numbers, got {n_num}")

        # Spanish accented compound adjective also excluded
        verdict_es = "En el modelo de 3-régimen hasta 10^(-6) el error cae a {{num:e1}} [Moderada]."
        _, n_num_es = numeric._verdict_stats(verdict_es)
        self.assertEqual(n_num_es, 2, f"Expected 2 numbers in ES verdict, got {n_num_es}")

        # M07 bloated verdict MUST still be caught
        tmp, ws = M.fresh_workspace()
        try:
            M.m07_bloated_verdict(ws)
            M.rerender(ws)
            msgs = M.detect(ws)
            self.assertTrue(any("Calibrated Verdict has 7 sentences" in m for m in msgs), msgs)
            self.assertTrue(any("Calibrated Verdict has 15 numbers" in m for m in msgs), msgs)
        finally:
            tmp.cleanup()


class TestDesignLimitsDocs(unittest.TestCase):
    def test_skill_md_under_275_lines_lake_hygiene_and_cooperative_framing(self) -> None:
        text = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(len(text.splitlines()), 275)
        self.assertIn(".lake/", text)
        self.assertNotIn("The validator enforces all of these.", text)
        self.assertRegex(text, r"(?i)cooperative author")
        self.assertIn("references/validator-codes.md", text)
        for banned in ("skills/heurisma/scripts", "search_web", "TypeName"):
            self.assertNotIn(banned, text)

    def test_validator_codes_documents_six_design_limits(self) -> None:
        doc = (SKILL_ROOT / "references" / "validator-codes.md").read_text(encoding="utf-8")
        self.assertIn("## Consistency Checks vs. Guarantees (Design Limits)", doc)
        for phrase in (
            "Gate independence",
            "Hash re-stamping",
            "Self-hashed conjectures",
            "Self-declared tiers",
            "Semantic numeric mapping",
            "Formal statement fidelity",
        ):
            self.assertIn(phrase, doc, f"Missing design limit: {phrase}")


if __name__ == "__main__":
    unittest.main()
