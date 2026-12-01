"""RC3 Phase 4: boundary exponents, sealed falsifier evaluation, drift coverage, duplicate candidates, Strong heuristic."""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import conjecture  # noqa: E402
from checks import conjecture as checks_conjecture  # noqa: E402

NS = [int(round(10 ** (2 + 0.2 * i))) for i in range(30)]


def log_rows(noise: float = 0.0005) -> list[dict[str, float]]:
    return [
        {"N": n, "lnN": math.log(n), "worst": -0.79 + 2.075 * math.log(n) + noise * ((i * 7) % 5 - 2)}
        for i, n in enumerate(NS)
    ]


def discover(predictors: list[str], rows: list[dict[str, float]] | None = None) -> dict:
    return conjecture.discover_laws(rows or log_rows(), target="worst", predictors=predictors, sort_by="N")


class TestBoundaryExponent(unittest.TestCase):
    def test_winning_exponent_on_the_search_floor_is_flagged_and_warned(self) -> None:
        rows = [{"N": n, "worst": 1.0 + 10.0 * n ** 0.05} for n in NS]
        result = discover(["N"], rows)
        top = result["candidates"][0]
        self.assertEqual(top["family"], "power_affine", result["candidates"])
        self.assertTrue(top.get("boundary_exponent"))
        self.assertTrue(any(w.startswith("boundary_exponent:") and "log" in w for w in result["warnings"]),
                        result["warnings"])

    def test_boundary_runner_up_is_marked_without_a_warning(self) -> None:
        result = discover(["N"])
        self.assertNotEqual(result["candidates"][0]["family"], "power_affine")
        self.assertTrue(any(c.get("boundary_exponent") for c in result["candidates"]))
        self.assertFalse(any(w.startswith("boundary_exponent:") for w in result["warnings"]), result["warnings"])

    def test_interior_exponent_is_not_flagged(self) -> None:
        rows = [{"N": n, "worst": 3.0 + 0.5 * n ** 0.5} for n in NS]
        result = discover(["N"], rows)
        self.assertFalse(any(w.startswith("boundary_exponent:") for w in result["warnings"]), result["warnings"])
        self.assertFalse(any(c.get("boundary_exponent") for c in result["candidates"][:1]))


class TestEquivalentCandidates(unittest.TestCase):
    def test_same_model_is_ranked_once(self) -> None:
        result = discover(["N", "lnN"])
        fams = [(c["family"], c["expr"]) for c in result["all_candidates"]]
        twins = [f for f in fams if (f[0] == "linear" and f[1].endswith("* lnN"))
                 or (f[0] == "log_affine" and f[1].endswith("* ln(N)"))]
        self.assertEqual(len(twins), 1, fams)


class TestDrift(unittest.TestCase):
    def test_winner_and_best_log_candidate_always_report_drift_or_a_reason(self) -> None:
        for predictors in (["N"], ["N", "lnN"]):
            result = discover(predictors)
            for key in ("windowed_drift", "windowed_drift_log"):
                field = result[key]
                self.assertIsInstance(field, dict, (predictors, key))
                self.assertTrue("relative_drift_pct" in field or field.get("reason"), (predictors, key, field))

    def test_power_affine_winner_has_drift(self) -> None:
        rows = [{"N": n, "worst": 3.0 + 0.5 * n ** 0.5 + 0.01 * (i % 3)} for i, n in enumerate(NS)]
        result = discover(["N"], rows)
        self.assertEqual(result["candidates"][0]["family"], "power_affine")
        self.assertIn("relative_drift_pct", result["windowed_drift"])

    def test_multi_predictor_winner_explains_why_drift_is_missing(self) -> None:
        rows = [{"N": n, "M": 1.0 + (i % 5), "worst": 2.0 * n * (1.0 + (i % 5))} for i, n in enumerate(NS)]
        result = conjecture.discover_laws(rows, target="worst", predictors=["N", "M"], sort_by="N")
        field = result["windowed_drift"]
        self.assertTrue("relative_drift_pct" in field or field.get("reason"), field)


class TestSealedFalsifier(unittest.TestCase):
    def seal(self, tmp: str) -> Path:
        result = discover(["N"])
        result["data_file"] = "grid.csv"
        result["data_sha256"] = "0" * 64
        return conjecture.seal_conjectures(Path(tmp), result, out_path=Path(tmp) / "appendix" / "conjectures.json")

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(SCRIPTS_DIR / "conjecture.py"), *args],
                              capture_output=True, text=True, encoding="utf-8")

    def test_structured_falsifier_is_sealed_and_evaluated_without_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sealed = self.seal(tmp)
            payload = json.loads(sealed.read_text(encoding="utf-8"))
            struct = payload["falsifier_struct"]
            self.assertEqual(sorted(struct), ["at", "predicted", "relative", "tolerance", "tolerance_source"])
            self.assertEqual(struct["tolerance_source"], "auto")
            before = hashlib.sha256(sealed.read_bytes()).hexdigest()
            ok = self.run_cli("evaluate", str(sealed), "--observed", str(struct["predicted"]))
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("passes", ok.stdout)
            bad = self.run_cli("evaluate", str(sealed), "--observed",
                               str(struct["predicted"] + 10 * struct["tolerance"] + 1), "--se", "0.5")
            self.assertEqual(bad.returncode, 3, bad.stdout)
            self.assertIn("fails", bad.stdout)
            self.assertEqual(before, hashlib.sha256(sealed.read_bytes()).hexdigest())
            log = sealed.parent / "falsifier_evaluations.jsonl"
            self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 2)

    def test_tampered_seal_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sealed = self.seal(tmp)
            payload = json.loads(sealed.read_text(encoding="utf-8"))
            payload["falsifier_struct"]["predicted"] += 100.0
            sealed.write_text(json.dumps(payload), encoding="utf-8")
            proc = self.run_cli("evaluate", str(sealed), "--observed", "1")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("sha256", proc.stderr.lower())

    def test_old_seal_without_structure_is_explained(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sealed = self.seal(tmp)
            payload = json.loads(sealed.read_text(encoding="utf-8"))
            payload.pop("falsifier_struct")
            payload["sha256"] = conjecture.compute_conjectures_sha256(payload)
            sealed.write_text(json.dumps(payload), encoding="utf-8")
            proc = self.run_cli("evaluate", str(sealed), "--observed", "1")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("falsifier_struct", proc.stderr)


class TestDataFilePathThroughSymlink(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "symlinks need privileges on Windows")
    def test_data_file_stays_relative_when_the_study_is_reached_through_a_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real" / "study"
            (real / "appendix" / "data").mkdir(parents=True)
            link = Path(tmp) / "link"
            link.symlink_to(Path(tmp) / "real", target_is_directory=True)
            csv_path = link / "study" / "appendix" / "data" / "grid.csv"
            csv_path.write_text("N,worst\n" + "".join(f"{r['N']},{r['worst']}\n" for r in log_rows()),
                                encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "conjecture.py"), "discover", str(csv_path),
                 "--target", "worst", "--predictors", "N"],
                cwd=link / "study", capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            sealed = json.loads((real / "appendix" / "conjectures.json").read_text(encoding="utf-8"))
            self.assertEqual(sealed["data_file"], "appendix/data/grid.csv")


class TestStrongHeuristic(unittest.TestCase):
    def findings(self, line: str) -> list[str]:
        rec = {
            "target": "worst", "predictors": ["N"], "train_count": 8, "holdout_count": 2, "beats_null": True,
            "source_ids": [], "data_file": "", "data_sha256": "", "warnings": [],
            "candidates": [{"id": "C_LAW_1", "expr": "worst = -0.79 + 2.07 * ln(N)"}],
        }
        rec["sha256"] = conjecture.compute_conjectures_sha256(rec)
        clean = f"# R\n\n## Findings\n{line}\n"
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "appendix"
            app.mkdir()
            (app / "conjectures.json").write_text(json.dumps(rec), encoding="utf-8")
            errs, warns = checks_conjecture.check_conjectures(
                Path(tmp), clean, {"Findings": clean.index("## Findings")}, [], 3)
        return [m for m in errs + warns if "[Strong]" in m or "Strong" in m]

    def test_plain_prose_with_the_variable_words_is_not_a_conjecture_claim(self) -> None:
        for line in (
            "The worst observed run took 31 steps at N = 10000 `[Strong]`.",
            "In the worst-case experiment N = 5000 was sampled `[Strong]`.",
        ):
            self.assertEqual(self.findings(line), [], line)

    def test_id_expression_or_formula_still_triggers(self) -> None:
        for line in (
            "C_LAW_1 describes the maximum `[Strong]`.",
            "The law -0.79 + 2.07 * ln(N) holds `[Strong]`.",
            "We find worst ∝ ln(N) `[Strong]`.",
            "worst = 2 ln(N) throughout `[Strong]`.",
        ):
            self.assertTrue(self.findings(line), line)


if __name__ == "__main__":
    unittest.main()
