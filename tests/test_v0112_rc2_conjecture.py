"""TDD regression tests for RC2 Phase 2: D12 (conjecture.py) and D6 (checks/conjecture.py)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import conjecture  # noqa: E402
import mutations as M  # noqa: E402
import validate_report as vr  # noqa: E402
from checks import codes, conjecture as checks_conjecture  # noqa: E402


def _seal_payload(body: dict[str, object]) -> dict[str, object]:
    out = {k: v for k, v in body.items() if k != "sha256"}
    out["sha256"] = conjecture.compute_conjectures_sha256(out)
    return out


class TestD12SymbolicDiscovery(unittest.TestCase):
    def test_power_affine_discovers_shifted_fractional_power_law(self) -> None:
        xs = [1.4 ** k for k in range(32)]
        rows = [{"x": x, "y": 10.0 + 3.0 * (x ** 0.35)} for x in xs]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"], res)
        top = res["candidates"][0]
        self.assertEqual(top["family"], "power_affine", top)
        self.assertGreater(top["holdout_r2"], 0.999)
        self.assertEqual(top["complexity_k"], 3)
        self.assertAlmostEqual(top["parameters"]["c0"], 10.0, delta=0.05)
        self.assertAlmostEqual(top["parameters"]["c1"], 3.0, delta=0.05)
        self.assertAlmostEqual(top["parameters"]["p"], 0.35, delta=0.01)
        raw = json.dumps(res, allow_nan=False)
        self.assertNotIn("NaN", raw)

    def test_power_affine_helper_guards_non_positive_and_overflow_and_rational_snapping(self) -> None:
        fn = conjecture._make_power_affine_fn(10.0, 3.0, 2.0, "x")
        self.assertTrue(math.isnan(fn({"x": 0.0})))
        self.assertTrue(math.isnan(fn({"x": -3.0})))
        self.assertTrue(math.isnan(fn({"x": 1e200})))
        self.assertAlmostEqual(fn({"x": 3.0}), 37.0)

        # Exact half-power affine snaps to 1/2 when snap_rationals=True
        xs = [1.4 ** k for k in range(28)]
        rows_half = [{"x": x, "y": 5.0 + 2.0 * (x ** 0.5)} for x in xs]
        res_half = conjecture.discover_laws(
            rows_half, target="y", predictors=["x"], sort_by="x", snap_rationals=True
        )
        top_half = res_half["candidates"][0]
        self.assertEqual(top_half["family"], "power_affine", top_half)
        self.assertEqual(top_half["exponents"].get("x"), "1/2")
        self.assertIn("x^(1/2)", top_half["expr"])

        # Non-positive x rows skip power_affine without error and serialize cleanly
        neg_rows = [{"x": float(i - 5), "y": 2.0 + 3.0 * float(i - 5)} for i in range(16)]
        res_neg = conjecture.discover_laws(neg_rows, target="y", predictors=["x"], sort_by="x")
        self.assertFalse(any(c["family"] == "power_affine" for c in res_neg["all_candidates"]))
        json.dumps(res_neg, allow_nan=False)

        # Dimensional consistency tagging on power_affine with --units returns a bool
        res_units = conjecture.discover_laws(
            rows_half, target="y", predictors=["x"], units={"x": "m", "y": "m"}, sort_by="x"
        )
        pa_unit = next((c for c in res_units["all_candidates"] if c["family"] == "power_affine"), None)
        self.assertIsNotNone(pa_unit)
        assert pa_unit is not None
        self.assertIs(pa_unit["dimensionally_consistent"], False)

    def test_power_affine_multiplicity_and_noise_fpr_under_5_percent(self) -> None:
        # Mixed-sign y with positive x: power_law/exponential are skipped, but power_affine still runs
        mixed_rows = [{"x": float(i + 1), "y": -5.0 + 2.0 * ((i + 1) ** 0.5)} for i in range(20)]
        res_mixed = conjecture.discover_laws(mixed_rows, target="y", predictors=["x"], sort_by="x")
        self.assertIn("power_affine", {c["family"] for c in res_mixed["all_candidates"]})

        false_positives = 0
        for seed in range(50):
            rng = random.Random(7000 + seed)
            rows = [
                {"x": 2.0 + 50.0 * rng.random(), "y": rng.gauss(0.0, 1.0)}
                for _ in range(40)
            ]
            res = conjecture.discover_laws(rows, target="y", predictors=["x"], seed=seed)
            if res["beats_null"]:
                false_positives += 1
        self.assertLessEqual(false_positives / 50.0, 0.05, f"Noise FPR too high: {false_positives}/50")

    def test_all_candidates_seals_every_evaluated_rival_and_preserves_top8(self) -> None:
        rng = random.Random(11)
        rows = []
        for i in range(24):
            x1 = 2.0 + 0.5 * i
            x2 = 1.5 + 0.2 * ((i * 5) % 7)
            y = 4.0 + 1.5 * x1 + 0.8 * x2 + rng.gauss(0.0, 0.01)
            rows.append({"x1": x1, "x2": x2, "y": y})
        res = conjecture.discover_laws(rows, target="y", predictors=["x1", "x2"], sort_by="x1")
        self.assertLessEqual(len(res["candidates"]), 8)
        self.assertEqual(len(res["candidates"]), 8)
        self.assertGreater(len(res["all_candidates"]), 8)
        self.assertEqual(res["candidates"], res["all_candidates"][:8])

        required_fields = {
            "id",
            "family",
            "expr",
            "train_bic",
            "val_rmse",
            "holdout_rmse",
            "holdout_r2",
            "holdout_valid",
            "dimensionally_consistent",
            "complexity_k",
        }
        for idx, cand in enumerate(res["all_candidates"], start=1):
            self.assertEqual(cand["id"], f"C_LAW_{idx}")
            self.assertTrue(required_fields.issubset(cand.keys()), (cand.keys(), required_fields))

        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            out_path = conjecture.seal_conjectures(rep, res)
            sealed = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(sealed["all_candidates"]), len(res["all_candidates"]))
            errs, warns = checks_conjecture.check_conjectures(rep, "# R\n", {}, [], level=3)
            self.assertEqual(errs + warns, [], (errs, warns))

    def test_windowed_drift_detects_slope_drift_and_stays_quiet_on_converged_law(self) -> None:
        # 1. Step-offset + slope drift crossing x=0 -> linear wins BIC over rational_ratio and shows >=5% drift
        rows_drift: list[dict[str, float]] = []
        for i in range(24):
            x = -9.0 + float(i)
            # First half of train (i=0..8, x=-9..-1) has slope 2.0; second half (i=9..17, x=0..8) has slope 2.4
            wiggle = 0.8 if (i % 2 == 0) else -0.8
            y = (2.0 * x + 2.0 + wiggle) if i < 9 else (2.4 * x - 2.0 + wiggle)
            rows_drift.append({"x": x, "y": y})
        res_drift = conjecture.discover_laws(rows_drift, target="y", predictors=["x"], sort_by="x")
        top_d = res_drift["candidates"][0]
        self.assertEqual(top_d["family"], "linear", top_d)
        wd = res_drift.get("windowed_drift")
        self.assertIsNotNone(wd)
        assert wd is not None
        self.assertEqual(wd["predictor"], "x")
        self.assertEqual(wd["family"], "linear")
        self.assertGreater(abs(wd["relative_drift_pct"]), 5.0)
        self.assertTrue(
            any("drifts by" in w and "linear" in w and "converged" in w for w in res_drift["warnings"]),
            res_drift["warnings"],
        )

        # Also verify random holdout sorts train along sort_col before halving
        res_rand = conjecture.discover_laws(
            rows_drift, target="y", predictors=["x"], sort_by="x", holdout_mode="random", seed=3
        )
        if res_rand["candidates"][0]["family"] == "linear":
            wd_rand = res_rand.get("windowed_drift")
            self.assertIsNotNone(wd_rand)
            assert wd_rand is not None
            self.assertGreater(abs(wd_rand["relative_drift_pct"]), 5.0)

        # 2. Exact log_affine law with len(train) >= 12 -> ~0% drift, no drift warning
        xs = [float(round(10 ** (1 + k / 10))) for k in range(28)]
        rows_exact = [{"x": x, "y": 3.0 + 2.0 * math.log(x)} for x in xs]
        res_exact = conjecture.discover_laws(rows_exact, target="y", predictors=["x"], sort_by="x")
        self.assertEqual(res_exact["candidates"][0]["family"], "log_affine")
        wd_exact = res_exact.get("windowed_drift")
        self.assertIsNotNone(wd_exact)
        assert wd_exact is not None
        self.assertAlmostEqual(wd_exact["first_half_slope"], 2.0, places=4)
        self.assertAlmostEqual(wd_exact["second_half_slope"], 2.0, places=4)
        self.assertLess(abs(wd_exact["relative_drift_pct"]), 0.01)
        self.assertFalse(any("drifts by" in w for w in res_exact["warnings"]), res_exact["warnings"])

        # 3. Short training set (len(train) < 12) -> windowed_drift is None
        rows_short = [{"x": float(i + 1), "y": 1.0 + 2.0 * float(i + 1)} for i in range(12)]  # train=9
        res_short = conjecture.discover_laws(rows_short, target="y", predictors=["x"], sort_by="x")
        self.assertIsNone(res_short["windowed_drift"]["value"])
        self.assertIn("12 training rows", res_short["windowed_drift"]["reason"])

        # 4. 1D power_law records exponent drift; 2D power_law is not 1D so windowed_drift explains why
        rows_1d_pow = [{"x": float(i + 1), "y": 3.0 * ((i + 1) ** 1.37)} for i in range(20)]
        res_1d_pow = conjecture.discover_laws(
            rows_1d_pow, target="y", predictors=["x"], sort_by="x", snap_rationals=False
        )
        self.assertEqual(res_1d_pow["candidates"][0]["family"], "power_law")
        self.assertIsNotNone(res_1d_pow["windowed_drift"])
        assert res_1d_pow["windowed_drift"] is not None
        self.assertAlmostEqual(res_1d_pow["windowed_drift"]["first_half_slope"], 1.37, places=4)
        self.assertAlmostEqual(res_1d_pow["windowed_drift"]["second_half_slope"], 1.37, places=4)

        rows_2d_pow = [
            {
                "a": 0.4 + 0.35 * i,
                "m": 0.6 + 0.1 * ((i * 3) % 7),
                "y": ((0.4 + 0.35 * i) ** 1.5) * ((0.6 + 0.1 * ((i * 3) % 7)) ** -0.5),
            }
            for i in range(24)
        ]
        res_2d_pow = conjecture.discover_laws(
            rows_2d_pow, target="y", predictors=["a", "m"], sort_by="a", snap_rationals=False
        )
        self.assertEqual(res_2d_pow["candidates"][0]["family"], "power_law")
        self.assertIsNone(res_2d_pow["windowed_drift"]["value"])
        self.assertIn("exactly one predictor", res_2d_pow["windowed_drift"]["reason"])

    def test_rational_ratio_warns_on_far_positive_pole_beyond_falsifier(self) -> None:
        # y = (1 + 2*x) / (1 - 1e-5 * x) on x = 100..2000 -> pole at x = 1e5 >> hi_bound = 5800
        rows = [
            {"x": float(100 * i), "y": (1.0 + 2.0 * (100 * i)) / (1.0 - 1e-5 * (100 * i))}
            for i in range(1, 21)
        ]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"], res)
        top = res["candidates"][0]
        self.assertEqual(top["family"], "rational_ratio", top)
        self.assertTrue(
            any(
                "finite pole" in w and "x = " in w and "asymptotic extrapolation" in w
                for w in res["warnings"]
            ),
            res["warnings"],
        )

    def test_rational_ratio_positive_pole_below_observed_min_omits_above_min_wording(self) -> None:
        # y = (1 + 2*x) / (1 - 0.02*x) on x = 100..195 -> pole at x = 50.0 (0 < x_pole <= x_obs_min = 100)
        rows = [
            {"x": float(100 + 5 * i), "y": (1.0 + 2.0 * (100 + 5 * i)) / (1.0 - 0.02 * (100 + 5 * i))}
            for i in range(20)
        ]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"], res)
        self.assertEqual(res["candidates"][0]["family"], "rational_ratio", res["candidates"][0])
        pole_warns = [w for w in res["warnings"] if "finite pole" in w]
        self.assertTrue(pole_warns, res["warnings"])
        self.assertIn("x = 50 (positive pole)", pole_warns[0])
        self.assertNotIn("above observed min", pole_warns[0])

    def test_fit_1d_slope_for_drift_uses_centered_ols_for_large_offset_predictor(self) -> None:
        # Offset predictor x = 1e6 + i: uncentered _solve_linear suffers severe ridge attenuation; centered OLS is exact
        half = [{"x": 1_000_000.0 + float(i), "y": 2.0 * float(i) + 1.0} for i in range(8)]
        slope = conjecture._fit_1d_slope_for_drift(half, "x", "y", "linear")
        self.assertIsNotNone(slope)
        assert slope is not None
        self.assertAlmostEqual(slope, 2.0, places=9)

        train = [{"x": 1_000_000.0 + float(i), "y": 2.0 * float(i) + 1.0} for i in range(16)]
        drift = conjecture._compute_windowed_drift(train, "x", "y", {"family": "linear", "exponents": {"x": "1"}})
        self.assertIsNotNone(drift)
        assert drift is not None
        self.assertAlmostEqual(drift["first_half_slope"], 2.0, places=6)
        self.assertAlmostEqual(drift["second_half_slope"], 2.0, places=6)
        self.assertAlmostEqual(drift["relative_drift_pct"], 0.0, places=6)

    def test_power_affine_guards_extreme_overflow_and_scale_invariant_snapping(self) -> None:
        # Extreme |z| > 1e150 must return None cleanly instead of raising OverflowError
        self.assertIsNone(conjecture._fit_power_affine_given_p([1e100, 2e100, 3e100], [1.0, 2.0, 3.0], 2.0))
        self.assertIsNone(conjecture._fit_power_affine_given_p([1e80, 2e80, 3e80], [1e160, 2e160, 3e160], 2.0))
        extreme_rows = [{"x": 1e80 * float(i + 1), "y": 1.0 + 2.0 * float(i + 1)} for i in range(12)]
        res_ext = conjecture.discover_laws(extreme_rows, target="y", predictors=["x"], sort_by="x")
        self.assertIsInstance(res_ext["candidates"], list)

        # Tiny target scale (y ~ 1e-18): scale-invariant threshold must NOT snap to 1/2 when SSE worsens dramatically
        xs_tiny = [1.0 + float(i) for i in range(12)]
        ys_tiny = [1e-18 * (x ** 0.5003) for x in xs_tiny]
        fitted_tiny = conjecture._search_power_affine_exponent(xs_tiny, ys_tiny, snap_rationals=True, max_denom=8)
        self.assertIsNotNone(fitted_tiny)
        assert fitted_tiny is not None
        self.assertIsNone(fitted_tiny[3])

        # Non-finite y_energy (y ~ 1e160) must also skip rational snapping cleanly
        ys_huge = [1e160 * (x ** 0.5003) for x in xs_tiny]
        fitted_huge = conjecture._search_power_affine_exponent(xs_tiny, ys_huge, snap_rationals=True, max_denom=8)
        if fitted_huge is not None:
            self.assertIsNone(fitted_huge[3])

    def test_monotone_tail_records_runner_up_and_weak_null_context(self) -> None:
        rows_mono = [{"x": float(i + 1), "y": 3.0 + 2.0 * float(i + 1)} for i in range(16)]
        res_tail = conjecture.discover_laws(rows_mono, target="y", predictors=["x"], sort_by="x", holdout_mode="tail")
        self.assertTrue(res_tail["beats_null"])
        self.assertEqual(res_tail["second_best_family"], res_tail["candidates"][1]["family"])
        self.assertIsInstance(res_tail["delta_bic_vs_second"], float)
        self.assertTrue(math.isfinite(res_tail["delta_bic_vs_second"]))
        self.assertGreaterEqual(res_tail["delta_bic_vs_second"], 0.0)
        self.assertIsInstance(res_tail.get("monotone_tail_baseline_note"), str)
        self.assertTrue(
            any("weak baseline" in w and "monotone tail" in w for w in res_tail["warnings"]),
            res_tail["warnings"],
        )

        # Random holdout must NOT emit monotone-tail weak-null warning
        res_rand = conjecture.discover_laws(
            rows_mono, target="y", predictors=["x"], sort_by="x", holdout_mode="random", seed=1
        )
        self.assertIsNone(res_rand.get("monotone_tail_baseline_note"))
        self.assertFalse(any("monotone tail" in w for w in res_rand["warnings"]), res_rand["warnings"])

        # Non-monotonic target on tail holdout must NOT emit monotone-tail warning
        rows_nonmono = [{"x": float(i - 8), "y": float((i - 8) ** 2)} for i in range(17)]
        res_nonmono = conjecture.discover_laws(
            rows_nonmono, target="y", predictors=["x"], sort_by="x", holdout_mode="tail"
        )
        self.assertIsNone(res_nonmono.get("monotone_tail_baseline_note"))
        self.assertFalse(any("monotone tail" in w for w in res_nonmono["warnings"]), res_nonmono["warnings"])


class TestD6ConjectureDeduplication(unittest.TestCase):
    def _write_multi_conjectures(
        self,
        ws: Path,
        count: int,
        *,
        source_ids: list[str],
        data_file: str = "appendix/data/hybrid_rct_sites.csv",
        data_sha: str = "",
    ) -> None:
        if not data_sha:
            data_sha = hashlib.sha256((ws / "appendix" / "data" / "hybrid_rct_sites.csv").read_bytes()).hexdigest()
        for idx in range(count):
            name = "conjectures.json" if idx == 0 else f"conjectures_{idx + 1}.json"
            payload = _seal_payload({
                "sealed_utc": "2026-11-20T12:00:00Z",
                "data_file": data_file,
                "data_sha256": data_sha,
                "source_ids": list(source_ids),
                "target": f"y_{idx}",
                "predictors": ["x"],
                "train_count": 12,
                "holdout_count": 4,
                "holdout_mode": "tail",
                "beats_null": True,
                "candidates": [
                    {
                        "id": f"C_LAW_{idx + 1}",
                        "family": "power_law",
                        "expr": f"y_{idx} = 0.25 * x^(-1/2)",
                        "complexity_k": 2,
                        "train_bic": -42.0,
                        "holdout_rmse": 0.012,
                        "holdout_r2": 0.94,
                    }
                ],
                "falsifier_prediction": "At x = 16, y should match prediction.",
            })
            (ws / "appendix" / name).write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")

    def test_twelve_sealed_conjecture_files_emit_single_consolidated_matrix_error(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            # Make C1 a Tier 1 kind=data source matching all 12 conjecture files via source_ids=["C1"]
            def _fix_src(rows: list[dict[str, str]], cols: list[str]) -> tuple[list[dict[str, str]], list[str]]:
                for r in rows:
                    if r.get("claim_id") == "C1":
                        r["kind"] = "data"
                        r["tier"] = "Tier 1"
                return rows, cols

            M._rewrite_csv(ws, "appendix/sources.csv", _fix_src)
            self._write_multi_conjectures(ws, 12, source_ids=["C1"])

            M._edit(
                ws,
                "report.md",
                "| Lower mentoring hours explain the junior output gap",
                "| Scaling relation holds across regimes | Physics | Empirical fit [@C1], Tier 1, 2026-11 | `[Strong]` | Out-of-domain test |\n"
                "| Lower mentoring hours explain the junior output gap",
            )
            M.restamp_gates(ws)
            report_text = (ws / "report.md").read_text(encoding="utf-8")
            errs, warns = vr.validate_report_full(report_text, level=3, report_dir=ws)
            p4_errs = [e for e in errs if codes.classify_message(e)[0] == "P4-CONJECTURE"]
            self.assertEqual(len(p4_errs), 1, f"Expected 1 consolidated P4-CONJECTURE error, got {len(p4_errs)}: {p4_errs}")
            self.assertIn("appendix/conjectures.json (+11 other sealed conjecture file(s))", p4_errs[0])
            self.assertEqual(codes.classify_message(p4_errs[0]), ("P4-CONJECTURE", "appendix/conjectures.json"))
            self.assertFalse(any(codes.classify_message(w)[0] == "P4-CONJECTURE" for w in warns), warns)
        finally:
            tmp.cleanup()

    def test_twelve_files_unknown_independence_and_findings_section4_also_consolidate(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            # No source_ids and non-matching data_file -> unknown_independence warning across 12 files
            self._write_multi_conjectures(ws, 12, source_ids=[], data_file="", data_sha="")
            report = (
                "# Report\n\n"
                "## 4. Findings\n"
                "The discovered scaling law holds in regime A [@C2] `[Strong]`.\n\n"
                "## 6. Claim-Evidence Matrix\n"
                "| Claim | Discipline | Evidence | Confidence | Falsifier |\n"
                "| :- | :- | :- | :- | :- |\n"
                "| Conjectured scaling law holds universally | Physics | Empirical fit [@C2], 2026-11 | `[Strong]` | Out-of-domain |\n"
            )
            pos = {
                "Findings": report.index("## 4. Findings"),
                "Claim-Evidence Matrix": report.index("## 6. Claim-Evidence Matrix"),
            }
            errs, warns = checks_conjecture.check_conjectures(ws, report, pos, [], level=3)
            self.assertEqual(errs, [])
            matrix_warns = [w for w in warns if w.startswith("Claim-Evidence Matrix row 1")]
            sec4_warns = [w for w in warns if w.startswith("Findings (Section 4)")]
            self.assertEqual(len(matrix_warns), 1, matrix_warns)
            self.assertEqual(len(sec4_warns), 1, sec4_warns)
            self.assertIn("appendix/conjectures.json (+11 other sealed conjecture file(s))", matrix_warns[0])
            self.assertIn("appendix/conjectures.json (+11 other sealed conjecture file(s))", sec4_warns[0])
            self.assertEqual(
                codes.classify_message(sec4_warns[0]),
                ("P4-CONJECTURE", "appendix/conjectures.json"),
            )
            self.assertEqual(
                codes.classify_message("Findings (Section 4) tags an unproved symbolic conjecture as [Strong] ..."),
                ("P4-CONJECTURE", "appendix/conjectures.json"),
            )
        finally:
            tmp.cleanup()

    def test_single_file_keeps_exact_legacy_message_and_m58_m59_m61_m62_stay_caught(self) -> None:
        for mut in ("M58", "M59", "M61", "M62"):
            msgs = M.run_mutation(mut)
            self.assertTrue(M.caught(mut, msgs), f"{mut} must stay CAUGHT: {msgs}")
            if mut in ("M59", "M61", "M62"):
                p4 = [m for m in msgs if codes.classify_message(m)[0] == "P4-CONJECTURE"]
                self.assertEqual(len(p4), 1, p4)
                self.assertNotIn("other sealed conjecture file", p4[0])

    def test_twelve_files_no_replication_consolidates_at_level3_and_level2(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            self._write_multi_conjectures(ws, 12, source_ids=["C1"])
            # Matrix row cites [@C2] (literature, no Tier 1 data/formal) while discovery source C1 is known
            report = (
                "# Report\n\n"
                "## 4. Findings\n"
                "Summary.\n\n"
                "## 6. Claim-Evidence Matrix\n"
                "| Claim | Discipline | Evidence | Confidence | Falsifier |\n"
                "| :- | :- | :- | :- | :- |\n"
                "| Conjectured scaling law holds | Physics | Empirical fit [@C2], 2026-11 | `[Strong]` | Out-of-domain |\n"
            )
            pos = {
                "Findings": report.index("## 4. Findings"),
                "Claim-Evidence Matrix": report.index("## 6. Claim-Evidence Matrix"),
            }
            sources = [{"claim_id": "C2", "kind": "literature", "tier": "Tier 2", "url": "", "sha256": ""}]
            errs3, warns3 = checks_conjecture.check_conjectures(ws, report, pos, sources, level=3)
            self.assertEqual(len(errs3), 1, errs3)
            self.assertEqual(warns3, [])
            self.assertIn("appendix/conjectures.json (+11 other sealed conjecture file(s))", errs3[0])

            errs2, warns2 = checks_conjecture.check_conjectures(ws, report, pos, sources, level=2)
            self.assertEqual(errs2, [])
            self.assertEqual(len(warns2), 1, warns2)
            self.assertIn("appendix/conjectures.json (+11 other sealed conjecture file(s))", warns2[0])
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
