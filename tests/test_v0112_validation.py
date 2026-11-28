"""TDD regression tests for v0.11.2 Phase 3 validator & gate anti-bypass fixes (D6, D7, R1, R2, R3)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import contracts  # noqa: E402
import local_data  # noqa: E402
import mutations as M  # noqa: E402
import validate_report as vr  # noqa: E402
from checks import conjecture as checks_conjecture  # noqa: E402
from checks import gates as checks_gates  # noqa: E402
from checks import prereg as checks_prereg  # noqa: E402


def _minimal_report(sec2: str | None = None, sec5: str | None = None, sec7: str | None = None) -> str:
    return "\n".join([
        "## 1. Executive Summary",
        "This executive summary provides sufficient context and states the calibrated verdict clearly for validation.",
        "",
        "## 2. Framing & Hypotheses",
        sec2 if sec2 is not None else "H0: No effect is present. H1: A measurable effect exists in the test cohort.",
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


def _qa_gate_text(failed: tuple[int, ...] = (2,)) -> str:
    lines = [
        "MODE: subagent",
        "REVIEWED-SHA256: " + "a" * 64,
        "REVIEWED-UTC: 2026-11-20T12:00:00Z",
        'QUOTE: report.md:1: "## 1. Executive Summary"',
        'QUOTE: report.md:4: "## 2. Framing & Hypotheses"',
        f"QA: FAIL ({len(failed)} checks failed)",
    ]
    for i in range(1, 9):
        if i in failed:
            lines.append(f"{i} FAIL — failed check {i} evidence details.")
        else:
            lines.append(f"{i} PASS — check {i} passed.")
    lines.append(f"FAIL count: {len(failed)}")
    lines.append("Extra padding so the gate exceeds the minimum character threshold. " * 6)
    return "\n".join(lines) + "\n"


def _sv_gate_text(problems: list[tuple[int, str, str]]) -> str:
    lines = [
        "MODE: subagent",
        "REVIEWED-SHA256: " + "b" * 64,
        "REVIEWED-UTC: 2026-11-20T12:00:00Z",
        'QUOTE: appendix/sources.csv:1: "claim_id"',
        'QUOTE: appendix/sources.csv:2: "C1"',
    ]
    for i in range(1, 8):
        lines.append(f"{i}. PASS — check {i} ok.")
    for idx, (chk, tgt, desc) in enumerate(problems, start=1):
        lines.append(f"{idx}. {chk} · {tgt} · {desc} · resolve")
    lines.append(f"SOURCE-VERIFIER: FAIL ({len(problems)} problems)")
    lines.append("Extra padding so the gate exceeds the minimum character threshold. " * 6)
    return "\n".join(lines) + "\n"


def _make_report_dir(tmp: str) -> Path:
    root = Path(tmp)
    (root / "appendix" / "gates").mkdir(parents=True)
    return root


def _seal_conjecture(rec: dict[str, object]) -> dict[str, object]:
    body = {k: v for k, v in rec.items() if k != "sha256"}
    out = dict(body)
    out["sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return out


class TestD6QaAndSourceVerifierHardening(unittest.TestCase):
    def test_qa_fail_not_satisfied_by_incidental_digit_in_prose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "qa.md").write_text(_qa_gate_text((2,)), encoding="utf-8")
            sec7 = "Our grid spans 2 × 10⁵ points; audit trace in appendix/gates/qa.md."
            _, warns = vr.validate_report_full(_minimal_report(sec7=sec7), level=2, report_dir=root)
            self.assertTrue(any("has no 'QA: PASS' line" in w for w in warns), warns)

    def test_qa_fail_not_satisfied_by_bare_check_number_without_justification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "qa.md").write_text(_qa_gate_text((2,)), encoding="utf-8")
            for weak_sec7 in (
                "- check 2 (appendix/gates/qa.md)",
                "- check 2: ok (appendix/gates/qa.md)",
                "- check 2: 12345678901234567890 (appendix/gates/qa.md)",
            ):
                _, warns = vr.validate_report_full(_minimal_report(sec7=weak_sec7), level=2, report_dir=root)
                self.assertTrue(any("has no 'QA: PASS' line" in w for w in warns), (weak_sec7, warns))

    def test_qa_multi_fail_requires_each_check_named_with_justification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "qa.md").write_text(_qa_gate_text((2, 5)), encoding="utf-8")
            # Only check 2 justified; 5 appears only as an incidental count
            partial = (
                "Accepted check 2 in appendix/gates/qa.md because external benchmark numbers are cited verbatim.\n"
                "We evaluated 5 replicate configurations in total."
            )
            _, warns_partial = vr.validate_report_full(_minimal_report(sec7=partial), level=2, report_dir=root)
            self.assertTrue(any("has no 'QA: PASS' line" in w for w in warns_partial), warns_partial)

            both = (
                "<!-- qa-disclosure -->\n"
                "check 2 [known-limitation]: external benchmark numbers come directly from the published trial.\n"
                "check 5 [known-limitation]: minor caption rounding difference is intentionally preserved.\n"
                "<!-- /qa-disclosure -->\n"
            )
            _, warns_both = vr.validate_report_full(_minimal_report(sec7=both), level=2, report_dir=root)
            self.assertFalse(any("has no 'QA: PASS' line" in w for w in warns_both), warns_both)

    def test_qa_fail_accepts_a_spanish_justification_in_the_disclosure_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "qa.md").write_text(_qa_gate_text((3,)), encoding="utf-8")
            sec7 = (
                "<!-- qa-disclosure -->\n"
                "- check 3 [known-limitation]: la cifra proviene del ensayo externo publicado y no del script.\n"
                "<!-- /qa-disclosure -->"
            )
            _, warns = vr.validate_report_full(_minimal_report(sec7=sec7), level=2, report_dir=root)
            self.assertFalse(any("has no 'QA: PASS' line" in w for w in warns), warns)

    def test_sv_fail_rejects_substring_collision_and_bare_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "source_verifier.md").write_text(
                _sv_gate_text([(1, "C1", "missing origin")]),
                encoding="utf-8",
            )
            for bad_sec7 in (
                "We examined EC100 records in detail; see appendix/gates/source_verifier.md for audit notes.",
                "- C1 (appendix/gates/source_verifier.md)",
                "- C1: noted (appendix/gates/source_verifier.md)",
            ):
                _, warns = vr.validate_report_full(_minimal_report(sec7=bad_sec7), level=2, report_dir=root)
                self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns), (bad_sec7, warns))

    def test_sv_fail_multi_target_requires_each_target_justified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "source_verifier.md").write_text(
                _sv_gate_text([(1, "C1", "missing origin"), (2, "C3", "abstract only")]),
                encoding="utf-8",
            )
            only_one = (
                "Accepted C1 problem in appendix/gates/source_verifier.md because the supplier omitted collection dates.\n"
                "Batch C300 was excluded before preprocessing."
            )
            _, warns_one = vr.validate_report_full(_minimal_report(sec7=only_one), level=2, report_dir=root)
            self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_one), warns_one)

            both = (
                "- C1 (`appendix/gates/source_verifier.md`) [known-limitation]: supplier omitted the original collection date.\n"
                "- C3 (`appendix/gates/source_verifier.md`) [known-limitation]: only the NBER working-paper abstract was accessible.\n"
            )
            _, warns_both = vr.validate_report_full(_minimal_report(sec7=both), level=2, report_dir=root)
            self.assertFalse(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_both), warns_both)

    def test_sv_fail_multi_token_target_rejects_stopword_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "source_verifier.md").write_text(
                _sv_gate_text([(3, "row of C6", "tier overstated")]),
                encoding="utf-8",
            )
            stopword_only = "Summary of findings is stored in appendix/gates/source_verifier.md with full notes."
            _, warns_sw = vr.validate_report_full(_minimal_report(sec7=stopword_only), level=2, report_dir=root)
            self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_sw), warns_sw)

            proper = "Accepted C6 tier note [known-limitation] in appendix/gates/source_verifier.md because the source is a secondary review."
            _, warns_ok = vr.validate_report_full(_minimal_report(sec7=proper), level=2, report_dir=root)
            self.assertFalse(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_ok), warns_ok)

    def test_sv_fail_rejects_generic_matrix_row_and_appendix_self_match_bypasses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            # Bypass A: "Matrix row 4" must not be satisfied by unrelated mention of "Claim-Evidence Matrix"
            (root / "appendix" / "gates" / "source_verifier.md").write_text(
                _sv_gate_text([(4, "Matrix row 4", "missing date")]),
                encoding="utf-8",
            )
            bypass_matrix = (
                "The Claim-Evidence Matrix was reviewed and archived in appendix/gates/source_verifier.md for transparency."
            )
            _, warns_m_bad = vr.validate_report_full(_minimal_report(sec7=bypass_matrix), level=2, report_dir=root)
            self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_m_bad), warns_m_bad)

            wrong_row = "Accepted Matrix row 7 in appendix/gates/source_verifier.md because the source date was not published."
            _, warns_m_wrong = vr.validate_report_full(_minimal_report(sec7=wrong_row), level=2, report_dir=root)
            self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_m_wrong), warns_m_wrong)

            proper_matrix = (
                "Accepted Matrix row 4 [known-limitation] in appendix/gates/source_verifier.md because the original series omitted a publication date."
            )
            _, warns_m_ok = vr.validate_report_full(_minimal_report(sec7=proper_matrix), level=2, report_dir=root)
            self.assertFalse(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_m_ok), warns_m_ok)

            # Bypass B: "appendix/sources.csv" must not self-match "appendix" inside "appendix/gates/source_verifier.md"
            (root / "appendix" / "gates" / "source_verifier.md").write_text(
                _sv_gate_text([(1, "appendix/sources.csv", "tier convention")]),
                encoding="utf-8",
            )
            bypass_app = (
                "All source verification findings were reviewed and archived in appendix/gates/source_verifier.md for transparency."
            )
            _, warns_a_bad = vr.validate_report_full(_minimal_report(sec7=bypass_app), level=2, report_dir=root)
            self.assertTrue(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_a_bad), warns_a_bad)

            proper_app = (
                "Accepted appendix/sources.csv tier note [known-limitation] in appendix/gates/source_verifier.md because own code is capped at Tier 2."
            )
            _, warns_a_ok = vr.validate_report_full(_minimal_report(sec7=proper_app), level=2, report_dir=root)
            self.assertFalse(any("ends in SOURCE-VERIFIER: FAIL" in w for w in warns_a_ok), warns_a_ok)


class TestD7DispositionMatching(unittest.TestCase):
    REVIEWER_3 = (
        "1. [1] First critique — evidence — fix one.\n"
        "UNVERIFIED: 2. [3] Second critique — evidence — fix two.\n"
        "3. [6] Third critique — evidence — fix three.\n"
    )

    def test_helpers_extract_item_numbers_and_disposition_entries(self) -> None:
        self.assertEqual(checks_gates.reviewer_item_numbers(self.REVIEWER_3), [1, 2, 3])
        table = (
            "| # | Critique | Action | Evidence |\n"
            "| :- | :- | :- | :- |\n"
            "| #1 | First | `Fixed` | Added control run |\n"
            "| **2.** | Second | Refuted | Verified in Section 4 |\n"
            "| Item 3 | Third | Deferred | Logged in data_attempts.csv |\n"
            "| Crítica 4 | Fourth | Corregida | |\n"
            "| alpha | Fifth | Fixed | Some text |\n"
        )
        entries = checks_gates.disposition_entries(table)
        self.assertEqual(len(entries), 5)
        self.assertEqual([n for n, _ in entries], [1, 2, 3, 4, None])
        self.assertEqual(entries[0][1], "Added control run")
        self.assertEqual(entries[3][1], "")

    def test_duplicate_row_attack_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "reviewer.md").write_text(self.REVIEWER_3, encoding="utf-8")
            sec5 = (
                "### Reviewer #2 Disposition Table\n"
                "| # | Critique | Action | Evidence |\n"
                "| :- | :- | :- | :- |\n"
                "| 1 | First critique | Fixed | Updated analysis.py |\n"
                "| 1 | First critique | Fixed | Updated analysis.py |\n"
                "| 1 | First critique | Fixed | Updated analysis.py |\n"
            )
            errs, _ = vr.validate_report_full(_minimal_report(sec5=sec5), level=3, report_dir=root)
            disp_errs = [e for e in errs if "Disposition Table" in e or "Reviewer #2" in e]
            self.assertTrue(any("duplicate" in e.lower() or "missing" in e.lower() for e in disp_errs), disp_errs)
            self.assertTrue(
                any(vr.classify_message(e)[0] == "GATE-DISP" for e in disp_errs if "duplicate" in e.lower() or "missing" in e.lower()),
                disp_errs,
            )

    def test_mismatched_and_unnumbered_rows_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "reviewer.md").write_text(self.REVIEWER_3, encoding="utf-8")
            sec5 = (
                "### Reviewer #2 Disposition Table\n"
                "| # | Critique | Action | Evidence |\n"
                "| :- | :- | :- | :- |\n"
                "| 1 | First critique | Fixed | Updated analysis.py |\n"
                "| 2 | Second critique | Fixed | Added robustness check |\n"
                "| 4 | Wrong number | Fixed | Added note |\n"
            )
            errs, _ = vr.validate_report_full(_minimal_report(sec5=sec5), level=3, report_dir=root)
            self.assertTrue(
                any("Disposition Table" in e and "3" in e and ("missing" in e.lower() or "mismatch" in e.lower()) for e in errs),
                errs,
            )

    def test_empty_evidence_cell_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "reviewer.md").write_text(self.REVIEWER_3, encoding="utf-8")
            sec5 = (
                "### Reviewer #2 Disposition Table\n"
                "| # | Critique | Action | Evidence |\n"
                "| :- | :- | :- | :- |\n"
                "| 1 | First critique | Fixed | Updated analysis.py |\n"
                "| 2 | Second critique | Refuted | — |\n"
                "| 3 | Third critique | Fixed | Added control table |\n"
            )
            errs, _ = vr.validate_report_full(_minimal_report(sec5=sec5), level=3, report_dir=root)
            self.assertTrue(
                any("Disposition Table" in e and "evidence" in e.lower() and "2" in e for e in errs),
                errs,
            )

    def test_valid_one_to_one_table_with_evidence_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_report_dir(tmp)
            (root / "appendix" / "gates" / "reviewer.md").write_text(self.REVIEWER_3, encoding="utf-8")
            sec5 = (
                "### Reviewer #2 Disposition Table\n"
                "| # | Critique | Action | Evidence |\n"
                "| :- | :- | :- | :- |\n"
                "| 1 | First critique | `Fixed` | Updated analysis.py |\n"
                "| #2 | Second critique | **Refuted** | Explained in Section 4 |\n"
                "| Item 3 | Third critique | Fixed | Added control table |\n"
            )
            errs, _ = vr.validate_report_full(_minimal_report(sec5=sec5), level=3, report_dir=root)
            disp_errs = [e for e in errs if "Reviewer #2" in e]
            self.assertEqual(disp_errs, [], disp_errs)


class TestR1ConjectureDataSha256(unittest.TestCase):
    def _base_conj(self, data_file: str, data_sha: str) -> dict[str, object]:
        return _seal_conjecture({
            "sealed_utc": "2026-11-20T12:00:00Z",
            "data_file": data_file,
            "data_sha256": data_sha,
            "target": "y",
            "predictors": ["x"],
            "train_count": 8,
            "holdout_count": 4,
            "beats_null": True,
            "candidates": [{"id": "C_LAW_1", "expr": "y = 2 * x"}],
        })

    def test_tampered_data_file_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "appendix" / "data"
            data_dir.mkdir(parents=True)
            csv_file = data_dir / "grid_exact.csv"
            csv_file.write_text("x,y\n1,2\n2,4\n", encoding="utf-8")
            orig_sha = hashlib.sha256(csv_file.read_bytes()).hexdigest()
            rec = self._base_conj("appendix/data/grid_exact.csv", orig_sha)
            (root / "appendix" / "conjectures.json").write_text(json.dumps(rec), encoding="utf-8")

            # Clean before tamper
            errs_ok, warns_ok = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertEqual(errs_ok + warns_ok, [], (errs_ok, warns_ok))

            # Tamper with data file on disk
            csv_file.write_text("x,y\n1,999\n2,4\n", encoding="utf-8")
            errs3, _ = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertTrue(any("changed since conjecture was sealed" in e for e in errs3), errs3)
            self.assertEqual(vr.classify_message(errs3[0])[0], "P4-CONJECTURE")

            errs2, warns2 = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=2)
            self.assertEqual(errs2, [], errs2)
            self.assertTrue(any("changed since conjecture was sealed" in w for w in warns2), warns2)

    def test_missing_data_file_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "appendix").mkdir(parents=True)
            rec = self._base_conj("appendix/data/missing.csv", "a" * 64)
            (root / "appendix" / "conjectures.json").write_text(json.dumps(rec), encoding="utf-8")
            errs, _ = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertTrue(any("does not exist on disk to verify data_sha256" in e for e in errs), errs)

    def test_path_escape_data_file_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            outside = parent / "secret.csv"
            outside.write_text("x,y\n1,2\n", encoding="utf-8")
            root = parent / "report"
            (root / "appendix").mkdir(parents=True)
            rec = self._base_conj("../secret.csv", hashlib.sha256(outside.read_bytes()).hexdigest())
            (root / "appendix" / "conjectures.json").write_text(json.dumps(rec), encoding="utf-8")
            errs, _ = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertTrue(any("escapes" in e.lower() or "outside" in e.lower() for e in errs), errs)

    def test_workspace_prefixed_appendix_path_resolves_and_verifies_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "appendix" / "data"
            data_dir.mkdir(parents=True)
            csv_file = data_dir / "observations_si.csv"
            csv_file.write_text("a,b\n1,2\n", encoding="utf-8")
            sha = hashlib.sha256(csv_file.read_bytes()).hexdigest()
            rec = self._base_conj("study/appendix/data/observations_si.csv", sha)
            (root / "appendix" / "conjectures.json").write_text(json.dumps(rec), encoding="utf-8")
            errs, warns = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertEqual(errs + warns, [], (errs, warns))

            # Tampering is still caught on prefixed path
            csv_file.write_text("a,b\n1,999\n", encoding="utf-8")
            errs_bad, _ = checks_conjecture.check_conjectures(root, _minimal_report(), {}, [], level=3)
            self.assertTrue(any("changed since conjecture was sealed" in e for e in errs_bad), errs_bad)


class TestR2PreregResealAndTemporalOrder(unittest.TestCase):
    HYPS = {"H0": "No effect exists.", "H1": "A directional effect exists."}

    def test_preregister_blocks_existing_conjectures_and_formal_artifacts(self) -> None:
        for rel in (
            "conjectures.json",
            "conjectures_alt.json",
            "formal_proofs.csv",
            "formal/demo_slug/verify.json",
        ):
            with tempfile.TemporaryDirectory() as tmp:
                app = Path(tmp) / "appendix"
                target = app / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("{}\n", encoding="utf-8")
                with self.assertRaises(ValueError) as ctx:
                    local_data.preregister(app, self.HYPS, "Test plan", allow_post_hoc=False)
                self.assertIn(Path(rel).name, str(ctx.exception))

                rec = local_data.preregister(app, self.HYPS, "Test plan", allow_post_hoc=True)
                self.assertTrue(rec.get("post_hoc"), rel)

    def test_check_preregistration_flags_conjecture_sealed_before_prereg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            app.mkdir(parents=True)
            # Seal prereg at 14:00Z
            prereg_body = {
                "sealed_utc": "2026-11-20T14:00:00Z",
                "hypotheses": self.HYPS,
                "plan": "Plan",
                "known_artifacts": {},
            }
            prereg_body["sha256"] = local_data._prereg_digest(prereg_body)
            (app / "preregistration.json").write_text(json.dumps(prereg_body), encoding="utf-8")

            # Conjecture sealed earlier at 12:00Z
            conj = _seal_conjecture({
                "sealed_utc": "2026-11-20T12:00:00Z",
                "data_file": "",
                "data_sha256": "",
                "train_count": 8,
                "holdout_count": 4,
            })
            (app / "conjectures.json").write_text(json.dumps(conj), encoding="utf-8")

            rep = _minimal_report(sec2="No effect exists. A directional effect exists.")
            sec_pos = {
                "Framing & Hypotheses": rep.index("## 2."),
                "Methodology & Evidence Standards": rep.index("## 3."),
            }
            errs3, _ = checks_prereg.check_preregistration(root, rep, sec_pos, level=3)
            self.assertTrue(any("conjectures.json" in e and "preregistration.json" in e for e in errs3), errs3)
            self.assertEqual(vr.classify_message(errs3[0])[0], "P2-PREREG")

            errs2, warns2 = checks_prereg.check_preregistration(root, rep, sec_pos, level=2)
            self.assertEqual(errs2, [], errs2)
            self.assertTrue(any("conjectures.json" in w for w in warns2), warns2)

            # Conjecture sealed AFTER prereg (16:00Z) should be clean
            conj_after = _seal_conjecture({
                "sealed_utc": "2026-11-20T16:00:00Z",
                "data_file": "",
                "data_sha256": "",
                "train_count": 8,
                "holdout_count": 4,
            })
            (app / "conjectures.json").write_text(json.dumps(conj_after), encoding="utf-8")
            errs_ok, warns_ok = checks_prereg.check_preregistration(root, rep, sec_pos, level=3)
            self.assertFalse(any("conjectures.json" in m for m in errs_ok + warns_ok), (errs_ok, warns_ok))


class TestR3DeletedDownloadLogFiles(unittest.TestCase):
    def test_deleted_downloaded_file_emits_single_warning_and_withheld_is_exempt(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            dl = ws / "appendix" / "download_log.csv"
            sha_del = "1" * 64
            sha_old = "2" * 64
            sha_raw = "3" * 64
            sha_withheld = "4" * 64
            dl.write_text(
                "file,url,retrieved_utc,bytes,sha256\n"
                f"deleted_table.csv,https://example.org/old.csv,2026-11-20T10:00:00Z,100,{sha_old}\n"
                f"deleted_table.csv,https://example.org/new.csv,2026-11-20T11:00:00Z,120,{sha_del}\n"
                f"papers/raw/crossref-abc.json,https://api.crossref.org/x,2026-11-20T11:00:00Z,50,{sha_raw}\n"
                f"papers/withheld_paper.pdf,https://example.org/p.pdf,2026-11-20T11:00:00Z,200,{sha_withheld}\n",
                encoding="utf-8",
            )
            excl = ws / "appendix" / contracts.WITHHELD_MANIFEST
            excl.parent.mkdir(parents=True, exist_ok=True)
            excl.write_text(
                f"file,sha256,reason\nwithheld_paper.pdf,{sha_withheld},publisher license\n",
                encoding="utf-8",
            )
            _, warns = vr.validate_report_full((ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws)
            del_warns = [w for w in warns if "was logged as downloaded" in w]
            self.assertEqual(len(del_warns), 1, del_warns)
            self.assertIn("deleted_table.csv", del_warns[0])
            self.assertIn(sha_del[:12], del_warns[0])
            self.assertFalse(any("papers/raw/" in w for w in del_warns), del_warns)
            self.assertFalse(any("withheld_paper.pdf" in w for w in del_warns), del_warns)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
