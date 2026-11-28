"""TDD regression tests for RC2 Phase 1 (D1, D2, D3, D5, D10, D15)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_ROOT = REPO_ROOT / "skills" / "heurisma"
SCRIPTS_DIR = SKILL_ROOT / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import formal_math  # noqa: E402
import mutations as M  # noqa: E402
import render_report  # noqa: E402
import validate_report as vr  # noqa: E402
from checks import codes, formal as checks_formal, gates as checks_gates  # noqa: E402


def _minimal_report(sec5: str | None = None, sec7: str | None = None) -> str:
    return "\n".join([
        "# Synthetic Audit Report",
        "",
        "> **As-Of Date:** 2026-11-27 | **Depth Level:** Level 3 | **Primary Disciplines:** Formal Sciences",
        "",
        "## 1. Executive Summary",
        "This executive summary provides sufficient context and states the calibrated verdict clearly for validation.",
        "",
        "## 2. Framing & Hypotheses",
        "H0: No effect is present. H1: A measurable effect exists in the synthetic cohort.",
        "",
        "## 3. Methodology & Evidence Standards",
        "Methodology, data provenance, and evidence tier criteria are documented in detail here.",
        "",
        "## 4. Findings",
        "Analysis findings and quantitative summaries are presented with calibrated epistemic tags.",
        "",
        "## 5. Counter-Evidence & Alternative Explanations",
        sec5 if sec5 is not None else "Counter-evidence and alternative explanations are examined carefully.",
        "",
        "## 6. Claim-Evidence Matrix",
        "| Claim | Discipline | Evidence | Tag | Falsifier |",
        "| :- | :- | :- | :- | :- |",
        "| Baseline observation holds | Science | [@C1], Tier 1 | [Moderate] | Independent replication |",
        "",
        "## 7. Limitations & Open Questions",
        sec7 if sec7 is not None else "Limitations and open questions are documented in this section.",
        "",
    ])


def _qa_header(ws: Path | None = None) -> list[str]:
    sha = checks_gates.gate_hash(ws, "qa") if ws is not None else "a" * 64
    return [
        "MODE: subagent",
        f"REVIEWED-SHA256: {sha}",
        "REVIEWED-UTC: 2026-11-27T12:00:00Z",
        'QUOTE: report.md:1: "# "' if ws is None else 'QUOTE: appendix/sources.csv:1: "claim_id"',
        'QUOTE: report.md:5: "## 1."' if ws is None else 'QUOTE: appendix/output.txt:1: "Dataset"',
    ]


def _make_qa_text(
    *,
    headline: str = "QA: PASS",
    failed: tuple[int, ...] = (),
    fail_count: int | None = 0,
    ws: Path | None = None,
) -> str:
    lines = _qa_header(ws) + [headline]
    for i in range(1, 9):
        if i in failed:
            lines.append(f"{i} FAIL — check {i} failed with concrete discrepancy.")
        else:
            lines.append(f"{i} PASS — check {i} passed cleanly.")
    if fail_count is not None:
        lines.append(f"FAIL count: {fail_count}")
    lines.append("Extra substantive verification evidence text for length threshold. " * 6)
    return "\n".join(lines) + "\n"


def _make_sv_text(*, headline: str = "SOURCE-VERIFIER: PASS", failed_checks: tuple[int, ...] = ()) -> str:
    lines = [
        "MODE: subagent",
        "REVIEWED-SHA256: " + "b" * 64,
        "REVIEWED-UTC: 2026-11-27T12:00:00Z",
        'QUOTE: appendix/sources.csv:1: "claim_id"',
        'QUOTE: appendix/sources.csv:2: "C1"',
    ]
    for i in range(1, 8):
        if i in failed_checks:
            lines.append(f"{i}. FAIL — check {i} failed.")
        else:
            lines.append(f"{i}. PASS — check {i} passed.")
    lines.append(headline)
    lines.append("Extra substantive verification evidence text for length threshold. " * 6)
    return "\n".join(lines) + "\n"


class TestD1PostReviewHashBinding(unittest.TestCase):
    def test_post_review_slice_stops_at_same_or_higher_heading(self) -> None:
        sec5 = (
            "## 5. Counter-Evidence & Alternative Explanations\n"
            "Intro prose.\n"
            "### Post-review changes\n"
            "- analysis.py (deadbeef1234): updated.\n"
            "#### Sub-detail\n"
            "- extra detail inside subsection.\n"
            "### Unrelated Subsection\n"
            "- hash cafe12345678 belongs elsewhere.\n"
        )
        sl = checks_gates._post_review_slice(sec5)
        self.assertIn("deadbeef1234", sl)
        self.assertIn("Sub-detail", sl)
        self.assertNotIn("Unrelated Subsection", sl)
        self.assertNotIn("cafe12345678", sl)

    def test_post_review_bullet_form_supported(self) -> None:
        sec5 = (
            "## 5. Counter-Evidence & Alternative Explanations\n"
            "- **Post-review changes:** analysis.py (deadbeef1234): updated.\n"
            "### Another Heading\n"
            "- hash cafe12345678.\n"
        )
        sl = checks_gates._post_review_slice(sec5)
        self.assertIn("deadbeef1234", sl)
        self.assertNotIn("cafe12345678", sl)

    def test_analysis_anchor_rejects_hashless_post_review_and_stale_hash_after_second_edit(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            M.m33_analysis_changed_after_reviewer(ws)
            M.restamp_gates(ws)
            current_sha = hashlib.sha256((ws / "appendix" / "analysis.py").read_bytes()).hexdigest()[:12]

            # 1. Hash-less Post-review changes heading MUST be rejected
            M._edit(
                ws,
                "report.md",
                "## 6. Claim-Evidence Matrix",
                "### Post-review changes\n- analysis.py: fixed random seed.\n\n## 6. Claim-Evidence Matrix",
            )
            M.restamp_gates(ws)
            e_no_hash, w_no_hash = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            hits = [m for m in e_no_hash if current_sha in m and "ANALYSIS-SHA256" in m]
            self.assertTrue(hits, (e_no_hash, w_no_hash))
            self.assertEqual(codes.classify_message(hits[0]), ("GATE-BINDING", "appendix/gates/reviewer.md"))

            # 2. Recording the current hash inside Post-review changes passes
            M._edit(
                ws,
                "report.md",
                "- analysis.py: fixed random seed.",
                f"- analysis.py ({current_sha}): fixed random seed.",
            )
            M.restamp_gates(ws)
            e_ok, w_ok = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertFalse(any("ANALYSIS-SHA256" in m for m in e_ok + w_ok), (e_ok, w_ok))

            # 3. Editing analysis.py a SECOND time invalidates the old hash in Post-review changes!
            ap = ws / "appendix" / "analysis.py"
            ap.write_text(ap.read_text(encoding="utf-8") + "\n# second silent edit\n", encoding="utf-8")
            new_sha = hashlib.sha256(ap.read_bytes()).hexdigest()[:12]
            self.assertNotEqual(new_sha, current_sha)
            M.restamp_gates(ws)
            e_second, _ = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertTrue(any("ANALYSIS-SHA256" in m and new_sha in m for m in e_second), e_second)
        finally:
            tmp.cleanup()

    def test_formal_anchor_requires_aggregate_or_every_challenge_sha_in_post_review_slice(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            proj = M._formal_workspace(ws)
            # Stamp reviewer.md with initial FORMAL-SHA256
            hdr = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "validate_report.py"), str(ws / "report.md"), "--gate-header", "reviewer"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            ).stdout
            (ws / "appendix" / "gates" / "reviewer.md").write_text(
                hdr
                + 'QUOTE: report.md:1: "Hybrid Work"\n'
                + 'QUOTE: appendix/output.txt:1: "Dataset integrity"\n\n'
                + "1. [1] Sample critique — fix — done.\n"
                + "pad " * 120,
                encoding="utf-8",
            )
            # Modify Challenge.lean post-review
            ch_path = proj / "Challenge.lean"
            ch_path.write_text(
                "namespace Challenge\ntheorem main_claim (n : Nat) : 0 + n = n := by sorry\nend Challenge\n",
                encoding="utf-8",
            )
            agg_sha = checks_gates._formal_anchor(ws)[:12]
            file_sha = hashlib.sha256(ch_path.read_bytes()).hexdigest()[:12]

            # Hash-less Post-review changes must fail
            M._edit(
                ws,
                "report.md",
                "## 6. Claim-Evidence Matrix",
                "### Post-review changes\n- Challenge.lean edited.\n\n## 6. Claim-Evidence Matrix",
            )
            errs_missing, _ = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertTrue(any("FORMAL-SHA256" in e and agg_sha in e for e in errs_missing), errs_missing)

            # Aggregate hash prefix in Post-review changes passes
            M._edit(
                ws,
                "report.md",
                "- Challenge.lean edited.",
                f"- Challenge.lean updated (FORMAL-SHA256 {agg_sha}).",
            )
            errs_agg, warns_agg = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertFalse(any("FORMAL-SHA256" in m for m in errs_agg + warns_agg), (errs_agg, warns_agg))

            # Per-file Challenge.lean hash prefix also passes
            M._edit(
                ws,
                "report.md",
                f"- Challenge.lean updated (FORMAL-SHA256 {agg_sha}).",
                f"- Challenge.lean updated ({file_sha}).",
            )
            errs_file, warns_file = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertFalse(any("FORMAL-SHA256" in m for m in errs_file + warns_file), (errs_file, warns_file))

            # Multiple Challenge.lean files: listing only 1 of 2 per-file hashes (without aggregate) MUST fail!
            proj2 = ws / "appendix" / "formal" / "second_proof"
            proj2.mkdir(parents=True, exist_ok=True)
            (proj2 / "Challenge.lean").write_text(
                "namespace Challenge\ntheorem aux_claim (n : Nat) : n + 0 = n := by sorry\nend Challenge\n",
                encoding="utf-8",
            )
            agg_multi = checks_gates._formal_anchor(ws)[:12]
            errs_partial, _ = vr.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=3, report_dir=ws
            )
            self.assertTrue(any("FORMAL-SHA256" in e and agg_multi in e for e in errs_partial), errs_partial)
        finally:
            tmp.cleanup()


class TestD2FormalTrivialVacuousAndSignatureSeal(unittest.TestCase):
    def test_hypothesis_restatement_patterns_flagged_as_trivial_warnings(self) -> None:
        ch = (
            "namespace Challenge\n"
            "theorem t1 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := by sorry\n"
            "theorem t2 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := by sorry\n"
            "theorem t3 (a b : Nat) (hb : 0 < b) : 0 < b := by sorry\n"
            "theorem t4 (a b : Nat) (hb : 0 < b) : 0 < b := by sorry\n"
            "theorem t5 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := by sorry\n"
            "end Challenge\n"
        )
        sol = (
            "import Challenge\nnamespace Solution\n"
            "theorem t1 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := ⟨hb, hab⟩\n"
            "theorem t2 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := And.intro hb hab\n"
            "theorem t3 (a b : Nat) (hb : 0 < b) : 0 < b := hb\n"
            "theorem t4 (a b : Nat) (hb : 0 < b) : 0 < b := exact hb\n"
            "theorem t5 (a b : Nat) (hb : 0 < b) (hab : b < a) : 0 < b ∧ b < a := by exact ⟨hb, hab⟩\n"
            "end Solution\n"
        )
        hz = formal_math.scan_lean_hazards(ch, sol)
        self.assertTrue(hz["clean"], "hypothesis_restatement must remain a warning, not a hard error")
        for idx in range(1, 6):
            self.assertIn(f"hypothesis_restatement:t{idx}", hz["trivial_proof_warnings"], hz["trivial_proof_warnings"])

    def test_genuine_lemmas_and_euclid_formal_emit_zero_trivial_warnings(self) -> None:
        ch = (
            "namespace Challenge\n"
            "theorem real_mod (a b : Nat) (hb : 0 < b) : a % b < b := by sorry\n"
            "theorem real_add (n : Nat) : n + 0 = n := by sorry\n"
            "end Challenge\n"
        )
        sol = (
            "import Challenge\nnamespace Solution\n"
            "theorem real_mod (a b : Nat) (hb : 0 < b) : a % b < b := Nat.mod_lt a hb\n"
            "theorem real_add (n : Nat) : n + 0 = n := by exact Nat.add_zero n\n"
            "end Solution\n"
        )
        hz = formal_math.scan_lean_hazards(ch, sol)
        self.assertEqual(hz["trivial_proof_warnings"], [], hz)

        lame_proj = REPO_ROOT / "examples" / "level3-euclid-lame" / "appendix" / "formal" / "lame-theorem"
        lame_hz = formal_math.scan_project_hazards(lame_proj)
        self.assertEqual(lame_hz["trivial_proof_warnings"], [], lame_hz)
        self.assertEqual(lame_hz["vacuous_or_trivial"], [], lame_hz)

    def test_vacuous_self_inequality_and_contradictory_hypotheses_caught(self) -> None:
        sol_dummy = "import Challenge\nnamespace Solution\nend Solution\n"
        for bad_sig in (
            "theorem bad_lt (x : Nat) (h : x < x) : 1 = 2 := by sorry",
            "theorem bad_gt (x : Nat) (h : x > x) : 1 = 2 := by sorry",
            "theorem bad_ne (x : Nat) (h : x ≠ x) : 1 = 2 := by sorry",
        ):
            hz = formal_math.scan_lean_hazards(f"namespace Challenge\n{bad_sig}\nend Challenge\n", sol_dummy)
            self.assertFalse(hz["clean"], bad_sig)
            self.assertTrue(
                any(v.startswith("vacuous_self_contradiction:") for v in hz["vacuous_or_trivial"]),
                (bad_sig, hz["vacuous_or_trivial"]),
            )

        for bad_contra in (
            "theorem c1 (a b : Nat) (hb : 0 < b) (h0 : b = 0) : a = 0 := by sorry",
            "theorem c2 (a b : Nat) (hb : b > 0) (h0 : 0 = b) : a = 0 := by sorry",
            "theorem c3 (a b : Nat) (hb : b ≠ 0) (h0 : b = 0) : a = 0 := by sorry",
        ):
            hz = formal_math.scan_lean_hazards(f"namespace Challenge\n{bad_contra}\nend Challenge\n", sol_dummy)
            self.assertFalse(hz["clean"], bad_contra)
            self.assertTrue(
                any(v.startswith("vacuous_contradictory_hypotheses:") for v in hz["vacuous_or_trivial"]),
                (bad_contra, hz["vacuous_or_trivial"]),
            )

        # Non-contradictory binders (x < x + 1, different vars, or separate theorems) MUST NOT false-positive
        safe_ch = (
            "namespace Challenge\n"
            "theorem ok1 (x : Nat) (h : x < x + 1) : x ≤ x := by sorry\n"
            "theorem ok2 (a b : Nat) (ha : 0 < a) (hb : b = 0) : a + b = a := by sorry\n"
            "theorem ok3 (b : Nat) (hb : 0 < b) : b ≠ 0 := by sorry\n"
            "end Challenge\n"
        )
        safe_hz = formal_math.scan_lean_hazards(safe_ch, sol_dummy)
        self.assertEqual(safe_hz["vacuous_or_trivial"], [], safe_hz)

    def test_signature_sha256_stored_in_verify_json_and_tampered_certificate_rejected(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            proj = M._formal_workspace(ws)
            app = ws / "appendix"
            # Generate verify.json via formal_math.check_project
            res = formal_math.check_project(app, "bound_proof", env={"PATH": ""})
            self.assertEqual(len(res["theorems"]), 1)
            sig_sha = res["theorems"][0].get("signature_sha256", "")
            self.assertRegex(sig_sha, r"^[0-9a-f]{64}$")

            # Verify expected hash matches _normalize_sig_for_hash
            ch_sigs = formal_math.extract_theorem_signatures(
                formal_math.strip_lean_comments_and_strings((proj / "Challenge.lean").read_text(encoding="utf-8"))
            )
            expected = hashlib.sha256(
                formal_math._normalize_sig_for_hash(ch_sigs["main_claim"]).encode("utf-8")
            ).hexdigest()
            self.assertEqual(sig_sha, expected)

            # Tamper signature_sha256 in verify.json -> _audit_formal_project_row catches it as P4-LEAN!
            vpath = proj / "verify.json"
            vdata = json.loads(vpath.read_text(encoding="utf-8"))
            vdata["theorems"][0]["signature_sha256"] = "0" * 64
            vpath.write_text(json.dumps(vdata, indent=1) + "\n", encoding="utf-8")

            errs: list[str] = []
            warns: list[str] = []
            checks_formal._audit_formal_project_row(
                ws,
                {
                    "proof_id": "F1",
                    "slug": "bound_proof",
                    "challenge_file": "appendix/formal/bound_proof/Challenge.lean",
                    "challenge_sha256": vdata["challenge_sha256"],
                    "solution_file": "appendix/formal/bound_proof/Solution.lean",
                    "solution_sha256": vdata["solution_sha256"],
                    "status": vdata["status"],
                    "sorries": "0",
                    "axioms": "",
                    "verified_utc": vdata["verified_utc"],
                },
                level=2,
                run_start=None,
                errors=errs,
                warnings=warns,
            )
            self.assertTrue(any("signature_sha256" in e for e in errs), errs)
            self.assertEqual(codes.classify_message(next(e for e in errs if "signature_sha256" in e))[0], "P4-LEAN")
        finally:
            tmp.cleanup()

    def test_chained_projections_and_somewhere_identifier_do_not_bypass_formal_scans(self) -> None:
        ch = (
            "namespace Challenge\n"
            "theorem t_proj (a b c : Nat) (h : (0 < a ∧ a < b) ∧ b < c) : a < b := by sorry\n"
            "theorem t_somewhere_vac : ∀ somewhere : Nat, ∀ h : somewhere < somewhere, 0 = 1 := by sorry\n"
            "theorem t_somewhere_ok : ∀ somewhere : Nat, ∀ h : 0 < somewhere, 0 < somewhere := by sorry\n"
            "end Challenge\n"
        )
        sol = (
            "import Challenge\nnamespace Solution\n"
            "theorem t_proj (a b c : Nat) (h : (0 < a ∧ a < b) ∧ b < c) : a < b := h.1.2\n"
            "theorem t_somewhere_vac : ∀ somewhere : Nat, ∀ h : somewhere < somewhere, 0 = 1 := by omega\n"
            "theorem t_somewhere_ok : ∀ somewhere : Nat, ∀ h : 0 < somewhere, 0 < somewhere := h\n"
            "end Solution\n"
        )
        hz = formal_math.scan_lean_hazards(ch, sol)
        self.assertIn("vacuous_self_contradiction:t_somewhere_vac", hz["vacuous_or_trivial"], hz)
        self.assertIn("hypothesis_restatement:t_proj", hz["trivial_proof_warnings"], hz)
        self.assertIn("hypothesis_restatement:t_somewhere_ok", hz["trivial_proof_warnings"], hz)
        self.assertTrue(formal_math._is_hypothesis_restatement("h.1.2", {"h"}))
        self.assertFalse(formal_math._is_hypothesis_restatement("h.1.bad", {"h"}))


class TestD3ContradictoryGateHeadlines(unittest.TestCase):
    def test_qa_pass_with_fail_lines_or_nonzero_fail_count_rejected_everywhere(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "appendix" / "gates").mkdir(parents=True)
            (root / "appendix" / "sources.csv").write_text("claim_id\nC1\n", encoding="utf-8")
            (root / "appendix" / "output.txt").write_text("Dataset ok\n", encoding="utf-8")
            (root / "report.md").write_text(_minimal_report(), encoding="utf-8")

            # Case 1: QA: PASS + 4 FAIL + FAIL count: 1
            bad_qa_1 = _make_qa_text(headline="QA: PASS", failed=(4,), fail_count=1, ws=root)
            self.assertTrue(checks_gates.qa_gate_consistency_errors(bad_qa_1))
            self.assertTrue(checks_gates.check_gate_draft(root, "qa", bad_qa_1))
            (root / "appendix" / "gates" / "qa.md").write_text(bad_qa_1, encoding="utf-8")
            errs, _ = vr.validate_report_full((root / "report.md").read_text(encoding="utf-8"), level=3, report_dir=root)
            qa_errs = [e for e in errs if codes.classify_message(e)[0] == "GATE-QA"]
            self.assertTrue(qa_errs, errs)

            # Case 2: QA: PASS + all PASS lines + FAIL count: 1
            bad_qa_2 = _make_qa_text(headline="QA: PASS", failed=(), fail_count=1, ws=root)
            self.assertTrue(checks_gates.qa_gate_consistency_errors(bad_qa_2))
            self.assertTrue(checks_gates.check_gate_draft(root, "qa", bad_qa_2))

            # Case 3: FAIL count disagrees with number of FAIL lines (2 vs 1)
            bad_qa_3 = _make_qa_text(headline="QA: FAIL (1 checks failed)", failed=(4,), fail_count=2, ws=root)
            self.assertTrue(checks_gates.qa_gate_consistency_errors(bad_qa_3))

            # Case 4: QA: FAIL with zero FAIL lines and FAIL count: 0
            bad_qa_4 = _make_qa_text(headline="QA: FAIL (0 checks failed)", failed=(), fail_count=0, ws=root)
            self.assertTrue(checks_gates.qa_gate_consistency_errors(bad_qa_4))

            # Case 5: Clean QA: PASS passes consistency
            clean_qa = _make_qa_text(headline="QA: PASS", failed=(), fail_count=0, ws=root)
            self.assertEqual(checks_gates.qa_gate_consistency_errors(clean_qa), [])

            # Case 6 (Fix Round 1): lowercase '4 fail — ...' paired with qa: pass & FAIL count: 0 must be rejected
            lower_fail_qa = _make_qa_text(headline="qa: pass", failed=(), fail_count=0, ws=root).replace(
                "4 PASS — check 4 passed cleanly.",
                "4 fail — check 4 lowercase failure.",
            )
            self.assertTrue(checks_gates.qa_gate_consistency_errors(lower_fail_qa))
            (root / "appendix" / "gates" / "qa.md").write_text(lower_fail_qa, encoding="utf-8")
            errs_lf, _ = vr.validate_report_full((root / "report.md").read_text(encoding="utf-8"), level=3, report_dir=root)
            self.assertTrue(any(codes.classify_message(e)[0] == "GATE-QA" for e in errs_lf), errs_lf)

            # Word boundary guard: '4 failure' must NOT be matched as a FAIL check line
            non_fail_word = _make_qa_text(headline="QA: PASS", failed=(), fail_count=0, ws=root).replace(
                "4 PASS — check 4 passed cleanly.",
                "4 failure-free check passed cleanly.",
            )
            self.assertEqual(checks_gates.qa_gate_consistency_errors(non_fail_word), [])

            # Case 7 (Fix Round 1): simultaneous QA: PASS + QA: FAIL headlines rejected
            dual_qa = _make_qa_text(headline="QA: PASS\nQA: FAIL (0 checks failed)", failed=(), fail_count=0, ws=root)
            self.assertTrue(checks_gates.qa_gate_consistency_errors(dual_qa))
            (root / "appendix" / "gates" / "qa.md").write_text(dual_qa, encoding="utf-8")
            errs_dual, _ = vr.validate_report_full((root / "report.md").read_text(encoding="utf-8"), level=3, report_dir=root)
            self.assertTrue(any(codes.classify_message(e)[0] == "GATE-QA" for e in errs_dual), errs_dual)

    def test_source_verifier_pass_with_fail_lines_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "appendix" / "gates").mkdir(parents=True)
            (root / "appendix" / "sources.csv").write_text("claim_id\nC1\n", encoding="utf-8")
            (root / "appendix" / "data_attempts.csv").write_text("target_series\nx\n", encoding="utf-8")
            (root / "report.md").write_text(_minimal_report(), encoding="utf-8")
            bad_sv = _make_sv_text(headline="SOURCE-VERIFIER: PASS", failed_checks=(2,))
            bad_sv = bad_sv.replace("b" * 64, checks_gates.gate_hash(root, "source_verifier"))
            self.assertTrue(checks_gates.check_gate_draft(root, "source_verifier", bad_sv))
            (root / "appendix" / "gates" / "source_verifier.md").write_text(bad_sv, encoding="utf-8")
            errs, _ = vr.validate_report_full((root / "report.md").read_text(encoding="utf-8"), level=3, report_dir=root)
            self.assertTrue(any(codes.classify_message(e)[0] == "GATE-SV" for e in errs), errs)

            # Fix Round 1: lowercase '2. fail — ...' paired with SOURCE-VERIFIER: PASS rejected
            lower_sv = _make_sv_text(headline="SOURCE-VERIFIER: PASS", failed_checks=()).replace(
                "2. PASS — check 2 passed.",
                "2. fail — check 2 lowercase failure.",
            )
            self.assertTrue(checks_gates.sv_gate_consistency_errors(lower_sv))

            # Fix Round 1: simultaneous SOURCE-VERIFIER: PASS + SOURCE-VERIFIER: FAIL rejected
            dual_sv = _make_sv_text(headline="SOURCE-VERIFIER: PASS\nSOURCE-VERIFIER: FAIL (0 problems)", failed_checks=())
            self.assertTrue(checks_gates.sv_gate_consistency_errors(dual_sv))


class TestD5StructuredReasonCodeAndHtmlBanner(unittest.TestCase):
    def test_reason_codes_constant_and_qa_justification_requires_tag(self) -> None:
        self.assertEqual(
            checks_gates.QA_FAIL_REASON_CODES,
            ("permission-denied", "tool-unavailable", "external-outage", "known-limitation", "upstream-blocked", "environment-limit"),
        )
        def errors(line: str) -> list[str]:
            return checks_gates.qa_disclosure_errors(
                f"<!-- qa-disclosure -->\n{line}\n<!-- /qa-disclosure -->", {"4"}
            )

        # Casual dismissal without structured reason code MUST fail
        self.assertTrue(errors("check 4 is fine, nothing to worry about."))
        # Bare reason tag without substantive explanation MUST fail
        self.assertTrue(errors("- check 4 [permission-denied]:"))
        # Structured reason tag + >= 15 non-ws chars / >= 3 words MUST pass
        self.assertEqual(errors("- check 4 [permission-denied]: host sandbox policy blocked --reproduce execution."), [])
        self.assertEqual(errors("check 4 [Known-Limitation]: external benchmark values are cited verbatim."), [])
        # validator-codes.md must list all reason codes
        vc_doc = (SKILL_ROOT / "references" / "validator-codes.md").read_text(encoding="utf-8")
        for code in checks_gates.QA_FAIL_REASON_CODES:
            self.assertIn(code, vc_doc)

    def test_render_html_emits_accessible_qa_fail_banner_only_when_qa_not_clean_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            gates = app / "gates"
            gates.mkdir(parents=True)
            (app / "sources.csv").write_text("claim_id\nC1\n", encoding="utf-8")
            (app / "output.txt").write_text("Dataset ok\n", encoding="utf-8")
            md = _minimal_report()

            # 1. No qa.md -> no banner
            html_no_qa = render_report.render_html(md, appendix_dir=app)
            self.assertNotIn("qa-fail-banner", html_no_qa)

            # 2. Clean QA: PASS -> no banner
            (gates / "qa.md").write_text(_make_qa_text(headline="QA: PASS", failed=(), fail_count=0), encoding="utf-8")
            html_pass = render_report.render_html(md, appendix_dir=app)
            self.assertNotIn("qa-fail-banner", html_pass)

            # 3. QA: FAIL -> prominent accessible banner right below header
            (gates / "qa.md").write_text(
                _make_qa_text(headline="QA: FAIL (1 checks failed)", failed=(4,), fail_count=1),
                encoding="utf-8",
            )
            html_fail = render_report.render_html(md, appendix_dir=app)
            self.assertIn('<div class="qa-fail-banner" role="alert">', html_fail)
            self.assertIn(".qa-fail-banner", html_fail)
            self.assertIn("check 4", html_fail)
            self.assertIn("appendix/gates/qa.md", html_fail)
            self.assertIn("Section 7", html_fail)
            hdr_end = html_fail.index("</header>")
            banner_pos = html_fail.index('<div class="qa-fail-banner"')
            main_pos = html_fail.index("<main>")
            self.assertLess(hdr_end, banner_pos)
            self.assertLess(banner_pos, main_pos)

            # Valid HTML check passes
            html_path = root / "report.html"
            html_path.write_text(html_fail, encoding="utf-8")
            h_errs, h_warns = vr.validate_html_full(html_path)
            self.assertEqual(h_errs, [], h_errs)
            self.assertEqual(h_warns, [], h_warns)

            # 4. Contradictory QA: PASS with 4 FAIL line still injects banner
            (gates / "qa.md").write_text(
                _make_qa_text(headline="QA: PASS", failed=(4,), fail_count=1),
                encoding="utf-8",
            )
            html_contra = render_report.render_html(md, appendix_dir=app)
            self.assertIn('<div class="qa-fail-banner" role="alert">', html_contra)
            self.assertIn("check 4", html_contra)

            # 4b (Fix Round 1): lowercase 'qa: fail' + '4 fail — ...' triggers .qa-fail-banner with check 4
            (gates / "qa.md").write_text(
                _make_qa_text(headline="qa: fail (1 checks failed)", failed=(), fail_count=1).replace(
                    "4 PASS — check 4 passed cleanly.",
                    "4 fail — lowercase failure line.",
                ),
                encoding="utf-8",
            )
            html_lower_fail = render_report.render_html(md, appendix_dir=app)
            self.assertIn('<div class="qa-fail-banner" role="alert">', html_lower_fail)
            self.assertIn("check 4", html_lower_fail)

            # 4c (Fix Round 1): lowercase 'qa: pass' with '4 fail — ...' and FAIL count: 0 still triggers banner
            (gates / "qa.md").write_text(
                _make_qa_text(headline="qa: pass", failed=(), fail_count=0).replace(
                    "4 PASS — check 4 passed cleanly.",
                    "4 fail — lowercase failure under qa: pass.",
                ),
                encoding="utf-8",
            )
            html_lower_pass_fail = render_report.render_html(md, appendix_dir=app)
            self.assertIn('<div class="qa-fail-banner" role="alert">', html_lower_pass_fail)
            self.assertIn("check 4", html_lower_pass_fail)

            # 5. Spanish report localizes the QA fail banner cleanly
            es_md = _minimal_report().replace(
                "## 1. Executive Summary", "## 1. Resumen ejecutivo"
            ).replace(
                "## 4. Findings", "## 4. Hallazgos"
            ).replace(
                "## 6. Claim-Evidence Matrix", "## 6. Matriz de afirmaciones y evidencia"
            ).replace(
                "## 7. Limitations & Open Questions", "## 7. Limitaciones y preguntas abiertas"
            )
            html_es = render_report.render_html(es_md, appendix_dir=app, lang="es")
            self.assertIn('<div class="qa-fail-banner" role="alert">', html_es)
            self.assertIn("Advertencia de control QA", html_es)
            es_path = root / "report_es.html"
            es_path.write_text(html_es, encoding="utf-8")
            es_errs, es_warns = vr.validate_html_full(es_path)
            self.assertEqual(es_errs, [], es_errs)
            self.assertEqual(es_warns, [], es_warns)

            # 6. Contradictory QA: PASS + FAIL lines localizes status label for Spanish vs English
            (gates / "qa.md").write_text(
                _make_qa_text(headline="QA: PASS", failed=(4,), fail_count=1),
                encoding="utf-8",
            )
            html_contra_en = render_report.render_html(md, appendix_dir=app, lang="en")
            self.assertIn("QA: PASS (contradictory FAIL lines)", html_contra_en)
            html_contra_es = render_report.render_html(es_md, appendix_dir=app, lang="es")
            self.assertIn("QA: PASS (líneas FAIL contradictorias)", html_contra_es)
            self.assertNotIn("contradictory FAIL lines", html_contra_es)


class TestD10QaPromptClarifications(unittest.TestCase):
    def test_qa_prompts_explain_expected_missing_qa_and_permission_denied_handling(self) -> None:
        for path in (
            SKILL_ROOT / "references" / "agents" / "qa.md",
            REPO_ROOT / "agents" / "heurisma-qa.md",
        ):
            txt = path.read_text(encoding="utf-8")
            self.assertIn("appendix/gates/qa.md is missing or empty", txt, str(path))
            self.assertIn("[permission-denied]", txt, str(path))
            self.assertRegex(txt, r"(?i)do NOT retry or bypass", str(path))
            self.assertNotIn("/home/", txt, str(path))
            self.assertNotIn("/Users/", txt, str(path))


class TestD15FormalDiagnosticsOutput(unittest.TestCase):
    def test_check_cli_prints_diagnostics_and_verify_json_path_to_stderr_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "appendix"
            proj = formal_math.init_project(app, "bad_stmt")
            # Remove matching theorem from Solution.lean to force failed_statement_mismatch (populates diagnostics)
            (proj / "Solution.lean").write_text("import Challenge\nnamespace Solution\nend Solution\n", encoding="utf-8")

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = formal_math.main(["check", "bad_stmt", "--appendix", str(app)])
            self.assertEqual(rc, 1)
            err_txt = err_buf.getvalue()
            self.assertIn("Diagnostics:", err_txt)
            self.assertIn("main_claim", err_txt)
            expected_vpath = str(app / "formal" / "bad_stmt" / "verify.json")
            self.assertIn(f"Details saved to: {expected_vpath}", err_txt)


if __name__ == "__main__":
    unittest.main()
