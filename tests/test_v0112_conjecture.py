"""TDD tests for Phase 4 (v0.11.2): symbolic discovery engine improvements in conjecture.py.

Covers:
1. Logarithmic families (log_affine: a + b*ln(x), iterated_log: a + b*ln(ln(x))) with multiplicity
   control, dimensional consistency tagging, non-positive guards, and Gaussian noise FPR <= 0.05.
2. Distinguishing clipped holdout_r2 from invalid holdout fallback via _r2_detailed and
   holdout_valid / holdout_r2_clipped / holdout_r2_raw candidate fields.
3. Preventing silent overwrite of sealed conjectures.json (ConjectureError without --force,
   archiving previous seal metadata into conjecture_history.jsonl with --force).
4. Statistical & extrapolation warnings: random holdout on monotonically ordered data,
   winner losing on holdout (without holdout leakage into ranking), and rational_ratio pole warning.
5. In-domain vs below-min vs beyond-max wording for --falsifier-at.
"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import conjecture  # noqa: E402


class TestV0112Conjecture(unittest.TestCase):
    # ------------------------------------------------------------------ Req 1: Log families
    def test_discovers_log_affine_law(self) -> None:
        xs = [float(round(10 ** (1 + k / 10))) for k in range(45)]
        rows = [{"x": x, "y": 3.0 + 2.0 * math.log(x)} for x in xs]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"], res)
        top = res["candidates"][0]
        self.assertEqual(top["family"], "log_affine", top)
        self.assertGreater(top["holdout_r2"], 0.999)
        self.assertAlmostEqual(top["parameters"]["c0"], 3.0, places=4)
        self.assertAlmostEqual(top["parameters"]["c1"], 2.0, places=4)
        self.assertEqual(top["complexity_k"], 2)
        self.assertFalse(any("worse than" in w for w in res["warnings"]), res["warnings"])

    def test_discovers_iterated_log_law(self) -> None:
        xs = [float(round(10 ** (1 + k / 10))) for k in range(45)]
        rows = [{"x": x, "y": 2.0 * math.log(math.log(x))} for x in xs]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"], res)
        top = res["candidates"][0]
        self.assertEqual(top["family"], "iterated_log", top)
        self.assertGreater(top["holdout_r2"], 0.999)
        self.assertAlmostEqual(top["parameters"]["c0"], 0.0, places=4)
        self.assertAlmostEqual(top["parameters"]["c1"], 2.0, places=4)
        self.assertEqual(top["complexity_k"], 2)
        self.assertFalse(any("worse than" in w for w in res["warnings"]), res["warnings"])

    def test_log_families_skip_non_positive_cleanly(self) -> None:
        # Includes negative, zero, and positive x values
        rows = [{"x": float(i - 5), "y": 4.0 + 1.5 * float(i - 5)} for i in range(16)]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"])
        families = {c["family"] for c in res["candidates"]}
        self.assertNotIn("log_affine", families)
        self.assertNotIn("iterated_log", families)
        # Strict JSON serialization must succeed without NaN/Infinity
        raw = json.dumps(res, allow_nan=False)
        self.assertNotIn("NaN", raw)

        # Positive x in (0, 1): log_affine allowed, iterated_log skipped cleanly
        sub_one = [{"x": 0.1 + 0.05 * i, "y": 1.0 + 3.0 * math.log(0.1 + 0.05 * i)} for i in range(16)]
        res_sub = conjecture.discover_laws(sub_one, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res_sub["beats_null"])
        self.assertEqual(res_sub["candidates"][0]["family"], "log_affine")
        self.assertNotIn("iterated_log", {c["family"] for c in res_sub["candidates"]})

    def test_log_families_dimensional_consistency_with_units(self) -> None:
        xs = [float(round(10 ** (1 + k / 10))) for k in range(24)]
        # Dimensional predictor x in meters -> ln(x) is dimensionally inconsistent
        rows_dim = [{"x": x, "y": 3.0 + 2.0 * math.log(x)} for x in xs]
        res_dim = conjecture.discover_laws(
            rows_dim,
            target="y",
            predictors=["x"],
            units={"x": "m", "y": "m"},
            sort_by="x",
        )
        log_cands = [c for c in res_dim["candidates"] if c["family"] in ("log_affine", "iterated_log")]
        self.assertTrue(log_cands, res_dim["candidates"])
        for cand in log_cands:
            self.assertIs(cand["dimensionally_consistent"], False, cand)

        # Dimensionless predictor & target -> not tagged False
        res_dimless = conjecture.discover_laws(
            rows_dim,
            target="y",
            predictors=["x"],
            units={"x": "1", "y": "1"},
            sort_by="x",
        )
        log_cands_dl = [c for c in res_dimless["candidates"] if c["family"] in ("log_affine", "iterated_log")]
        self.assertTrue(log_cands_dl, res_dimless["candidates"])
        for cand in log_cands_dl:
            self.assertIsNot(cand["dimensionally_consistent"], False, cand)

    def test_log_families_noise_false_positive_rate_under_5_percent(self) -> None:
        false_positives = 0
        for seed in range(50):
            rng = random.Random(5000 + seed)
            rows = [
                {"x": 2.0 + 50.0 * rng.random(), "y": rng.gauss(0.0, 1.0)}
                for _ in range(40)
            ]
            res = conjecture.discover_laws(rows, target="y", predictors=["x"], seed=seed)
            if res["beats_null"]:
                false_positives += 1
        self.assertLessEqual(false_positives / 50.0, 0.05, f"Noise FPR too high: {false_positives}/50")

    # ------------------------------------------------------------------ Req 2: Clipped vs invalid R2
    def test_r2_detailed_distinguishes_clipped_and_unclipped(self) -> None:
        clipped, raw, was_clipped = conjecture._r2_detailed([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
        self.assertAlmostEqual(clipped, 1.0)
        self.assertAlmostEqual(raw, 1.0)
        self.assertFalse(was_clipped)

        clipped2, raw2, was_clipped2 = conjecture._r2_detailed([1.0, 2.0, 3.0], [100.0, 200.0, 300.0])
        self.assertEqual(clipped2, -10.0)
        self.assertLess(raw2, -10.0)
        self.assertTrue(was_clipped2)
        self.assertEqual(conjecture._r2([1.0, 2.0, 3.0], [100.0, 200.0, 300.0]), -10.0)

    def test_candidate_distinguishes_clipped_r2_from_invalid_holdout(self) -> None:
        # Case A: invalid holdout domain (train has x > 2, holdout has x = -5 -> log/inverse_log fail on holdout)
        rows_inv: list[dict[str, float]] = []
        for i in range(16):
            x_val = 2.0 + float(i) if i < 12 else -5.0 - float(i - 12)
            # Make y = 3 + 2*ln(x) on train so log_affine ranks high in candidates[:8]!
            y_val = (3.0 + 2.0 * math.log(x_val)) if x_val > 0 else 10.0 + float(i)
            rows_inv.append({"idx": float(i), "x": x_val, "y": y_val})
        res_inv = conjecture.discover_laws(rows_inv, target="y", predictors=["x"], sort_by="idx")
        log_cand = next((c for c in res_inv["candidates"] if c["family"] == "log_affine"), None)
        self.assertIsNotNone(log_cand, res_inv["candidates"])
        assert log_cand is not None
        self.assertIs(log_cand["holdout_valid"], False)
        self.assertEqual(log_cand["holdout_r2"], -10.0)
        self.assertIs(log_cand["holdout_r2_clipped"], False)
        self.assertIsNone(log_cand["holdout_r2_raw"])

        # Case B: valid finite holdout whose raw R^2 is < -10.0 (clipped!)
        # On train (x=1..12), y = 1 + 10*x; on holdout (x=13..16), y drops to ~5.0 +/- 0.1
        # Linear predicts 131..161 on holdout where y ~ 5 -> huge SS_res / tiny SS_tot -> raw R2 << -10
        rows_clip: list[dict[str, float]] = []
        for i in range(16):
            x_val = float(i + 1)
            y_val = (1.0 + 10.0 * x_val) if i < 12 else (5.0 + 0.1 * (i - 12))
            rows_clip.append({"x": x_val, "y": y_val})
        res_clip = conjecture.discover_laws(rows_clip, target="y", predictors=["x"], sort_by="x")
        lin_cand = next((c for c in res_clip["candidates"] if c["family"] == "linear"), None)
        self.assertIsNotNone(lin_cand, res_clip["candidates"])
        assert lin_cand is not None
        self.assertIs(lin_cand["holdout_valid"], True)
        self.assertEqual(lin_cand["holdout_r2"], -10.0)
        self.assertIs(lin_cand["holdout_r2_clipped"], True)
        self.assertIsNotNone(lin_cand["holdout_r2_raw"])
        self.assertLess(lin_cand["holdout_r2_raw"], -10.0)
        # Strict JSON check
        json.dumps(res_inv, allow_nan=False)
        json.dumps(res_clip, allow_nan=False)

    # ------------------------------------------------------------------ Req 3: Overwrite protection
    def test_seal_conjectures_refuses_overwrite_and_archives_history_with_force(self) -> None:
        rows1 = [{"x": float(i + 1), "y": 2.0 + 3.0 * float(i + 1)} for i in range(12)]
        rows2 = [{"x": float(i + 1), "y": 5.0 + 7.0 * float(i + 1)} for i in range(12)]
        res1 = conjecture.discover_laws(rows1, target="y", predictors=["x"], sort_by="x")
        res2 = conjecture.discover_laws(rows2, target="y", predictors=["x"], sort_by="x")

        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp)
            out_path = conjecture.seal_conjectures(rep, res1)
            first_payload = json.loads(out_path.read_text(encoding="utf-8"))
            first_sha = first_payload["sha256"]

            # Second seal without force must raise ConjectureError and leave original intact
            with self.assertRaises(conjecture.ConjectureError) as ctx:
                conjecture.seal_conjectures(rep, res2)
            self.assertIn("--force", str(ctx.exception))
            self.assertIn("conjecture_history.jsonl", str(ctx.exception))
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8"))["sha256"], first_sha)

            # Second seal with force=True overwrites and writes compact history JSONL
            out_path2 = conjecture.seal_conjectures(rep, res2, force=True)
            second_payload = json.loads(out_path2.read_text(encoding="utf-8"))
            self.assertNotEqual(second_payload["sha256"], first_sha)

            hist_path = out_path.parent / "conjecture_history.jsonl"
            self.assertTrue(hist_path.is_file())
            lines = [ln for ln in hist_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            entry = json.loads(lines[0])
            self.assertEqual(entry["out_file"], out_path.name)
            self.assertEqual(entry["previous_sha256"], first_sha)
            self.assertEqual(entry["sealed_utc"], first_payload["sealed_utc"])
            self.assertIn("replaced_utc", entry)
            self.assertEqual(entry["target"], "y")
            self.assertEqual(entry["predictors"], ["x"])
            self.assertEqual(entry["holdout_mode"], "tail")
            self.assertEqual(entry["train_count"], first_payload["train_count"])
            self.assertEqual(entry["holdout_count"], first_payload["holdout_count"])
            self.assertEqual(entry["beats_null"], first_payload["beats_null"])
            self.assertEqual(entry["expr"], first_payload["candidates"][0]["expr"])

            # Third seal with force=True appends (does not truncate) history
            conjecture.seal_conjectures(rep, res1, force=True)
            lines2 = [ln for ln in hist_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines2), 2)
            self.assertEqual(json.loads(lines2[1])["previous_sha256"], second_payload["sha256"])

            # Serialization error with force=True must NOT leave a phantom history entry
            with self.assertRaises(ValueError):
                conjecture.seal_conjectures(rep, {"target": "y", "bad": float("nan")}, force=True)
            lines3 = [ln for ln in hist_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines3), 2)

    def test_cli_discover_overwrite_refusal_and_force_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            csv_path = tdir / "data.csv"
            lines = ["x,y"] + [f"{i + 1},{2.0 + 3.0 * (i + 1)}" for i in range(12)]
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            out_json = tdir / "appendix" / "conjectures.json"

            base_argv = [
                "discover",
                str(csv_path),
                "--target", "y",
                "--predictors", "x",
                "--out", str(out_json),
            ]
            out1, err1 = io.StringIO(), io.StringIO()
            with redirect_stdout(out1), redirect_stderr(err1):
                rc1 = conjecture.main(base_argv)
            self.assertEqual(rc1, 0, err1.getvalue())

            # Second run without --force must fail with exit code 1
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = conjecture.main(base_argv)
            self.assertEqual(rc2, 1)
            self.assertIn("--force", err2.getvalue())

            # Third run with --force must succeed and create conjecture_history.jsonl
            out3, err3 = io.StringIO(), io.StringIO()
            with redirect_stdout(out3), redirect_stderr(err3):
                rc3 = conjecture.main(base_argv + ["--force"])
            self.assertEqual(rc3, 0, err3.getvalue())
            self.assertTrue((out_json.parent / "conjecture_history.jsonl").is_file())

    # ------------------------------------------------------------------ Req 4: Warnings
    def test_warning_random_holdout_on_monotonically_ordered_data(self) -> None:
        rows_inc = [{"x": float(i + 1), "y": 2.0 + 3.0 * float(i + 1)} for i in range(16)]
        res_rand = conjecture.discover_laws(
            rows_inc, target="y", predictors=["x"], sort_by="x", holdout_mode="random", seed=1
        )
        self.assertTrue(
            any("holdout_mode='random' on monotonically ordered data ('x')" in w for w in res_rand["warnings"]),
            res_rand["warnings"],
        )

        # Monotonically decreasing also triggers warning
        rows_dec = list(reversed(rows_inc))
        res_dec = conjecture.discover_laws(
            rows_dec, target="y", predictors=["x"], sort_by="x", holdout_mode="random", seed=1
        )
        self.assertTrue(
            any("holdout_mode='random' on monotonically ordered data ('x')" in w for w in res_dec["warnings"]),
            res_dec["warnings"],
        )

        # Tail mode does NOT trigger the random-on-ordered warning
        res_tail = conjecture.discover_laws(
            rows_inc, target="y", predictors=["x"], sort_by="x", holdout_mode="tail", seed=1
        )
        self.assertFalse(
            any("holdout_mode='random'" in w for w in res_tail["warnings"]),
            res_tail["warnings"],
        )

        # Unordered input rows with random mode do NOT trigger the monotonic warning
        rng = random.Random(42)
        rows_shuf = list(rows_inc)
        rng.shuffle(rows_shuf)
        res_shuf = conjecture.discover_laws(
            rows_shuf, target="y", predictors=["x"], sort_by="x", holdout_mode="random", seed=1
        )
        self.assertFalse(
            any("holdout_mode='random'" in w for w in res_shuf["warnings"]),
            res_shuf["warnings"],
        )

    def test_warning_winner_loses_on_holdout_without_changing_ranking(self) -> None:
        # Train (x=2..13): exact linear y = 10 + 5*x -> linear wins CV BIC easily.
        # Holdout (x=14..17): y saturates near 65 -> shifted/log/null has much lower holdout_rmse than linear!
        rows: list[dict[str, float]] = []
        for i in range(16):
            x_val = float(i + 2)
            y_val = (10.0 + 5.0 * x_val) if i < 12 else (65.0 + 0.5 * (i - 12))
            rows.append({"x": x_val, "y": y_val})
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        top = res["candidates"][0]
        # Ranking must stay strictly by training CV BIC (linear must remain C_LAW_1!)
        self.assertEqual(top["family"], "linear", res["candidates"])
        better = [c for c in res["candidates"][1:] if c["holdout_rmse"] < top["holdout_rmse"] * 0.99]
        self.assertTrue(better, res["candidates"])
        best_ho = min(better, key=lambda c: c["holdout_rmse"])
        self.assertTrue(
            any(best_ho["id"] in w and best_ho["family"] in w and "holdout_rmse" in w for w in res["warnings"]),
            res["warnings"],
        )

    def test_warning_winner_loses_on_holdout_small_scale_target(self) -> None:
        # Same saturating structure scaled down to y ~ 1e-15 so a hardcoded 1e-12 floor would silence the warning
        scale = 1e-16
        rows: list[dict[str, float]] = []
        for i in range(16):
            x_val = float(i + 2)
            y_val = ((10.0 + 5.0 * x_val) if i < 12 else (65.0 + 0.5 * (i - 12))) * scale
            rows.append({"x": x_val, "y": y_val})
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        top = res["candidates"][0]
        self.assertEqual(top["family"], "linear", res["candidates"])
        better = [c for c in res["candidates"][1:] if c["holdout_rmse"] < top["holdout_rmse"] * 0.99]
        self.assertTrue(better, res["candidates"])
        self.assertTrue(
            any("worse than" in w and "holdout_rmse" in w for w in res["warnings"]),
            res["warnings"],
        )

    def test_warning_rational_ratio_finite_pole(self) -> None:
        # y = (1 + 2*x) / (1 - 0.05*x) on x=1..12 -> finite pole at x = 20.0 (within 2x span and near falsifier)
        rows = [{"x": float(i), "y": (1.0 + 2.0 * i) / (1.0 - 0.05 * i)} for i in range(1, 13)]
        res = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertTrue(res["beats_null"])
        top = res["candidates"][0]
        self.assertEqual(top["family"], "rational_ratio", top)
        self.assertTrue(
            any("finite pole" in w and "x = 20" in w for w in res["warnings"]),
            res["warnings"],
        )

    # ------------------------------------------------------------------ Req 5: --falsifier-at wording
    def test_falsifier_at_wording_in_domain_below_min_and_beyond_max(self) -> None:
        rows = [{"x": float(i), "y": 3.0 + 2.0 * float(i)} for i in range(10, 26)]  # x in [10, 25]

        res_in = conjecture.discover_laws(
            rows, target="y", predictors=["x"], sort_by="x", falsifier_at={"x": 15.0}
        )
        self.assertIn("(within observed x range [10, 25])", res_in["falsifier_prediction"])
        self.assertNotIn("beyond observed", res_in["falsifier_prediction"])

        res_low = conjecture.discover_laws(
            rows, target="y", predictors=["x"], sort_by="x", falsifier_at={"x": 5.0}
        )
        self.assertIn("(below observed x min 10)", res_low["falsifier_prediction"])
        self.assertNotIn("beyond observed", res_low["falsifier_prediction"])

        res_high = conjecture.discover_laws(
            rows, target="y", predictors=["x"], sort_by="x", falsifier_at={"x": 40.0}
        )
        self.assertIn("(beyond observed x max 25)", res_high["falsifier_prediction"])

        # Default (no falsifier_at) stays beyond observed max
        res_default = conjecture.discover_laws(rows, target="y", predictors=["x"], sort_by="x")
        self.assertIn("(beyond observed x max 25)", res_default["falsifier_prediction"])


if __name__ == "__main__":
    unittest.main()
