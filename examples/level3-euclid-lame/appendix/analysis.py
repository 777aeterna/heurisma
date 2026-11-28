#!/usr/bin/env python3
"""Reproducible statistical analysis and chart generator for the Euclidean algorithm study.

Reads only from appendix/data/ and read-only sealed artifacts (appendix/conjectures*.json,
appendix/falsifier_evaluations.jsonl, appendix/formal_proofs.csv). Never re-seals any artifact.
Emits:
- stdout -> appendix/output.txt
- appendix/numbers.json
- charts.json (v2 schema)
"""

from __future__ import annotations

import csv
import json
import math
import random
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPENDIX = Path(__file__).resolve().parent
DATA_DIR = APPENDIX / "data"

PHI = (1.0 + math.sqrt(5.0)) / 2.0
THEO_WORST_SLOPE = 1.0 / math.log(PHI)
THEO_AVG_SLOPE = 12.0 * math.log(2.0) / (math.pi ** 2)
THEO_SLOPE_RATIO = THEO_WORST_SLOPE / THEO_AVG_SLOPE


def write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, allow_nan=False, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def ols_slope_inference(xs: list[float], ys: list[float]) -> tuple[float, float, float, float, float, float]:
    """Return (intercept, slope, se_slope, t_stat, ci_lo, ci_hi) using exact Student-t (df = n - 2)."""
    n = len(xs)
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    sse = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    df = max(1, n - 2)
    s2 = sse / df
    se_slope = math.sqrt(s2 / sxx) if sxx else 0.0
    t_stat = slope / se_slope if se_slope > 0 else 0.0
    # Exact two-sided t_0.975 critical values for df=30 (2.042272) and df=13 (2.160369)
    t_crit = 2.042272 if df == 30 else (2.160369 if df == 13 else 1.96)
    return intercept, slope, se_slope, t_stat, slope - t_crit * se_slope, slope + t_crit * se_slope


def two_sided_normal_p(z: float) -> float:
    """Two-sided p-value using normal approximation (conservative check alongside t_30)."""
    return math.erfc(abs(z) / math.sqrt(2.0))


def ols_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Return (intercept, slope, r2) for y = intercept + slope * x."""
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    r2 = (sxy * sxy) / (sxx * syy) if (sxx > 0 and syy > 0) else 0.0
    return intercept, slope, r2


def pearson_r(xs: list[float], ys: list[float]) -> float:
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    den = math.sqrt(sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys))
    return num / den if den else 0.0


def ranks(vals: list[float]) -> list[float]:
    indexed = sorted(enumerate(vals), key=lambda t: t[1])
    out = [0.0] * len(vals)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_r = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[indexed[k][0]] = avg_r
        i = j + 1
    return out


def spearman_rho(xs: list[float], ys: list[float]) -> float:
    return pearson_r(ranks(xs), ranks(ys))


def bootstrap_slope_ci(
    xs: list[float], ys: list[float], n_boot: int = 2000, seed: int = 42
) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(xs)
    slopes: list[float] = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        _, sl, _ = ols_fit([xs[i] for i in idx], [ys[i] for i in idx])
        slopes.append(sl)
    slopes.sort()
    return slopes[int(0.025 * n_boot)], slopes[int(0.975 * n_boot)]


def weighted_quantiles_from_hist(hist: dict[int, int]) -> dict[str, float]:
    """Compute exact mean, sd, median, q25, q75, iqr, mad, and tail share from integer histogram."""
    total = sum(hist.values())
    mean = sum(k * v for k, v in hist.items()) / total
    var = sum(v * (k - mean) ** 2 for k, v in hist.items()) / total
    sd = math.sqrt(max(0.0, var))

    def quantile(p: float) -> float:
        target = p * total
        cum = 0
        for k in sorted(hist):
            cum += hist[k]
            if cum >= target:
                return float(k)
        return float(max(hist))

    q25 = quantile(0.25)
    med = quantile(0.50)
    q75 = quantile(0.75)
    iqr = q75 - q25

    abs_dev_hist: dict[float, int] = {}
    for k, v in hist.items():
        d = abs(k - med)
        abs_dev_hist[d] = abs_dev_hist.get(d, 0) + v
    cum = 0
    mad = 0.0
    for d in sorted(abs_dev_hist):
        cum += abs_dev_hist[d]
        if cum >= 0.5 * total:
            mad = float(d)
            break

    upper_fence = med + 3.0 * iqr
    outliers = sum(v for k, v in hist.items() if k > upper_fence)
    return {
        "n": float(total),
        "mean": mean,
        "sd": sd,
        "median": med,
        "iqr": iqr,
        "mad": mad,
        "max": float(max(hist)),
        "outlier_pct": 100.0 * outliers / total,
    }


def main() -> None:
    worst_rows = read_csv_rows(DATA_DIR / "worst_case.csv")
    avg_rows = read_csv_rows(DATA_DIR / "average_case.csv")
    dist_rows = read_csv_rows(DATA_DIR / "exact_checkpoint_dist.csv")
    ctrl_rows = read_csv_rows(DATA_DIR / "post_review_controls.csv")

    def ctrl_block(name: str) -> list[dict[str, str]]:
        return [r for r in ctrl_rows if r["block"] == name]

    # Parse worst-case series
    w_n = [int(r["N"]) for r in worst_rows]
    w_ln = [float(r["lnN"]) for r in worst_rows]
    w_steps = [float(r["worst_steps"]) for r in worst_rows]

    # Parse average-case series
    a_n = [int(r["N"]) for r in avg_rows]
    a_ln = [float(r["lnN"]) for r in avg_rows]
    a_all = [float(r["mean_all_pairs"]) for r in avg_rows]
    a_all_se = [float(r["se_all_pairs"]) for r in avg_rows]
    a_cop = [float(r["mean_coprime"]) for r in avg_rows]
    a_cop_se = [float(r["se_coprime"]) for r in avg_rows]
    a_fix = [float(r["mean_fixed_a"]) for r in avg_rows]
    a_fix_se = [float(r["se_fixed_a"]) for r in avg_rows]

    # Regime indices for average case
    idx_exact = [i for i, n in enumerate(a_n) if n <= 2000]
    idx_large = [i for i, n in enumerate(a_n) if n >= 10000]

    # OLS fits across populations and regimes
    w_int, w_slope, w_r2 = ols_fit(w_ln, w_steps)
    w_ci_lo, w_ci_hi = bootstrap_slope_ci(w_ln, w_steps, seed=42)

    all_int_full, all_slope_full, all_r2_full = ols_fit(a_ln, a_all)
    all_int_ex, all_slope_ex, all_r2_ex = ols_fit(
        [a_ln[i] for i in idx_exact], [a_all[i] for i in idx_exact]
    )
    all_int_lg, all_slope_lg, all_r2_lg = ols_fit(
        [a_ln[i] for i in idx_large], [a_all[i] for i in idx_large]
    )
    all_lg_lo, all_lg_hi = bootstrap_slope_ci(
        [a_ln[i] for i in idx_large], [a_all[i] for i in idx_large], seed=42
    )

    cop_int_full, cop_slope_full, cop_r2_full = ols_fit(a_ln, a_cop)
    cop_int_lg, cop_slope_lg, cop_r2_lg = ols_fit(
        [a_ln[i] for i in idx_large], [a_cop[i] for i in idx_large]
    )
    cop_lg_lo, cop_lg_hi = bootstrap_slope_ci(
        [a_ln[i] for i in idx_large], [a_cop[i] for i in idx_large], seed=43
    )

    fix_int_full, fix_slope_full, fix_r2_full = ols_fit(a_ln, a_fix)
    fix_int_lg, fix_slope_lg, fix_r2_lg = ols_fit(
        [a_ln[i] for i in idx_large], [a_fix[i] for i in idx_large]
    )
    fix_lg_lo, fix_lg_hi = bootstrap_slope_ci(
        [a_ln[i] for i in idx_large], [a_fix[i] for i in idx_large], seed=44
    )

    # Population offsets on large N (>= 10,000)
    diff_cop_all = [a_cop[i] - a_all[i] for i in idx_large]
    diff_fix_all = [a_fix[i] - a_all[i] for i in idx_large]
    mean_diff_cop = statistics.fmean(diff_cop_all)
    sd_diff_cop = statistics.stdev(diff_cop_all)
    med_diff_cop = statistics.median(diff_cop_all)
    mad_diff_cop = statistics.median([abs(d - med_diff_cop) for d in diff_cop_all])

    mean_diff_fix = statistics.fmean(diff_fix_all)
    sd_diff_fix = statistics.stdev(diff_fix_all)
    med_diff_fix = statistics.median(diff_fix_all)
    mad_diff_fix = statistics.median([abs(d - med_diff_fix) for d in diff_fix_all])

    # Load read-only sealed conjectures
    cj_worst_raw = json.loads((APPENDIX / "conjectures.json").read_text(encoding="utf-8"))
    cj_worst_ln = json.loads((APPENDIX / "conjectures_worst_lnN.json").read_text(encoding="utf-8"))
    cj_avg_raw = json.loads((APPENDIX / "conjectures_avg_raw.json").read_text(encoding="utf-8"))
    cj_avg_ln = json.loads((APPENDIX / "conjectures_avg_lnN.json").read_text(encoding="utf-8"))

    # Extract sealed slopes and drift
    w_disc_slope = float(cj_worst_raw["candidates"][0]["parameters"]["c1"])
    w_disc_int = float(cj_worst_raw["candidates"][0]["parameters"]["c0"])
    w_disc_rmse = float(cj_worst_raw["candidates"][0]["holdout_rmse"])
    w_disc_r2 = float(cj_worst_raw["candidates"][0]["holdout_r2"])
    w_drift_h1 = float(cj_worst_raw["windowed_drift"]["first_half_slope"])
    w_drift_h2 = float(cj_worst_raw["windowed_drift"]["second_half_slope"])
    w_drift_pct = float(cj_worst_raw["windowed_drift"]["relative_drift_pct"])

    avg_disc_slope = float(cj_avg_raw["candidates"][0]["parameters"]["c1"])
    avg_disc_int = float(cj_avg_raw["candidates"][0]["parameters"]["c0"])
    avg_disc_rmse = float(cj_avg_raw["candidates"][0]["holdout_rmse"])
    avg_disc_r2 = float(cj_avg_raw["candidates"][0]["holdout_r2"])
    avg_drift_h1 = float(cj_avg_raw["windowed_drift"]["first_half_slope"])
    avg_drift_h2 = float(cj_avg_raw["windowed_drift"]["second_half_slope"])
    avg_drift_pct = float(cj_avg_raw["windowed_drift"]["relative_drift_pct"])

    avg_ln_top = cj_avg_ln["candidates"][0]
    avg_ln_c0 = float(avg_ln_top["parameters"]["c0"])
    avg_ln_c1 = float(avg_ln_top["parameters"]["c1"])
    avg_ln_rmse = float(avg_ln_top["holdout_rmse"])
    avg_ln_r2 = float(avg_ln_top["holdout_r2"])
    avg_ln_exp = float(avg_ln_top["parameters"]["p"])
    avg_ln_drift_pct = float(cj_avg_ln["windowed_drift"]["relative_drift_pct"])

    # Holdout R2 of the power-law families in the sealed raw-N runs (Section 4.2): power_affine per target, max of the rest
    power_families = ("power_law", "power_affine", "power_law_rational", "shifted_power")
    def family_r2(cj: dict, family: str) -> float:
        return max(float(c["holdout_r2_raw"]) for c in cj["all_candidates"] if c["family"] == family)
    w_pa_r2 = family_r2(cj_worst_raw, "power_affine")
    avg_pa_r2 = family_r2(cj_avg_raw, "power_affine")
    pow_other_max_r2 = max(
        family_r2(cj, fam) for cj in (cj_worst_raw, cj_avg_raw) for fam in power_families if fam != "power_affine"
        if any(c["family"] == fam for c in cj["all_candidates"])
    )

    # Discrepancies vs literature constants
    w_disc_err_pct = 100.0 * (w_disc_slope - THEO_WORST_SLOPE) / THEO_WORST_SLOPE
    w_h2_err_pct = 100.0 * (w_drift_h2 - THEO_WORST_SLOPE) / THEO_WORST_SLOPE
    avg_disc_err_pct = 100.0 * (avg_disc_slope - THEO_AVG_SLOPE) / THEO_AVG_SLOPE
    avg_h1_err_pct = 100.0 * (avg_drift_h1 - THEO_AVG_SLOPE) / THEO_AVG_SLOPE
    avg_h2_err_pct = 100.0 * (avg_drift_h2 - THEO_AVG_SLOPE) / THEO_AVG_SLOPE
    all_lg_err_pct = 100.0 * (all_slope_lg - THEO_AVG_SLOPE) / THEO_AVG_SLOPE
    cop_lg_err_pct = 100.0 * (cop_slope_lg - THEO_AVG_SLOPE) / THEO_AVG_SLOPE
    fix_lg_err_pct = 100.0 * (fix_slope_lg - THEO_AVG_SLOPE) / THEO_AVG_SLOPE

    # Read falsifier evaluations at N = 10^8
    evals: dict[str, dict] = {}
    eval_path = APPENDIX / "falsifier_evaluations.jsonl"
    if eval_path.exists():
        for line in eval_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                evals[Path(rec["sealed_file"]).name] = rec

    # Parse exact checkpoint distributions
    hists: dict[tuple[int, str], dict[int, int]] = {}
    for r in dist_rows:
        key = (int(r["N"]), r["population"])
        hists.setdefault(key, {})[int(r["steps"])] = int(r["count"])
    dist_stats = {k: weighted_quantiles_from_hist(v) for k, v in hists.items()}

    # Correlations
    w_pearson = pearson_r(w_ln, w_steps)
    w_spearman = spearman_rho(w_ln, w_steps)
    a_pearson = pearson_r(a_ln, a_all)
    a_spearman = spearman_rho(a_ln, a_all)

    # --- Post-review controls (from post_review_controls.csv) ---
    ex5k_all = float(ctrl_block("exact_5000_all")[0]["value"])
    ex5k_cop = float(ctrl_block("exact_5000_coprime")[0]["value"])
    ex5k_w = int(ctrl_block("exact_5000_all")[0]["notes"].split("=")[1])
    ex1m_fix = float(ctrl_block("exact_1m_fixed_a")[0]["value"])

    w1e8_row = ctrl_block("worst_100000000")[0]
    w_at_1e8 = int(w1e8_row["value"])
    w1e8_witness = w1e8_row["notes"].split("=", 1)[1]
    mc1e8_row = ctrl_block("mc_all_100000000")[0]
    mc1e8_val = float(mc1e8_row["value"])
    mc1e8_se = float(mc1e8_row["se"])

    mc1e9_row = ctrl_block("mc_all_1000000000")[0]
    mc1e9_val = float(mc1e9_row["value"])
    mc1e9_se = float(mc1e9_row["se"])
    ln1e9 = math.log(1_000_000_000)
    pred1e9_raw = avg_disc_int + avg_disc_slope * ln1e9
    pred1e9_ln = avg_ln_c0 + avg_ln_c1 * (ln1e9 ** avg_ln_exp)
    pred1e9_lg = all_int_lg + all_slope_lg * ln1e9
    err1e9_raw = pred1e9_raw - mc1e9_val
    err1e9_ln = pred1e9_ln - mc1e9_val
    err1e9_lg = pred1e9_lg - mc1e9_val

    # Prime vs. composite fixed-a control
    p_rows = ctrl_block("fixed_a_prime")
    c_rows = ctrl_block("fixed_a_composite")
    p_ln = [float(r["lnN"]) for r in p_rows]
    p_val = [float(r["value"]) for r in p_rows]
    c_ln = [float(r["lnN"]) for r in c_rows]
    c_val = [float(r["value"]) for r in c_rows]
    _, p_slope, p_se, _, p_ci_lo, p_ci_hi = ols_slope_inference(p_ln, p_val)
    _, c_slope, c_se, _, c_ci_lo, c_ci_hi = ols_slope_inference(c_ln, c_val)
    pc_diffs = [pv - cv for pv, cv in zip(p_val, c_val)]
    mean_pc_diff = statistics.fmean(pc_diffs)
    sd_pc_diff = statistics.stdev(pc_diffs)

    # Expanded n=32 large-N grid: analytic Student-t CIs & Holm-Bonferroni paired slope tests
    l32_all = ctrl_block("large32_all")
    l32_cop = ctrl_block("large32_coprime")
    l32_fix = ctrl_block("large32_fixed_a")
    l32_ln = [float(r["lnN"]) for r in l32_all]
    l32_all_v = [float(r["value"]) for r in l32_all]
    l32_cop_v = [float(r["value"]) for r in l32_cop]
    l32_fix_v = [float(r["value"]) for r in l32_fix]
    _, l32_all_sl, _, _, l32_all_lo, l32_all_hi = ols_slope_inference(l32_ln, l32_all_v)
    _, l32_cop_sl, _, _, l32_cop_lo, l32_cop_hi = ols_slope_inference(l32_ln, l32_cop_v)
    _, l32_fix_sl, _, _, l32_fix_lo, l32_fix_hi = ols_slope_inference(l32_ln, l32_fix_v)

    pair_tests = []
    for label, ys1, ys2 in (
        ("coprime - all", l32_cop_v, l32_all_v),
        ("fixed_a(odd) - all", l32_fix_v, l32_all_v),
        ("coprime - fixed_a(odd)", l32_cop_v, l32_fix_v),
    ):
        diffs = [a - b for a, b in zip(ys1, ys2)]
        _, d_sl, d_se, d_t, d_lo, d_hi = ols_slope_inference(l32_ln, diffs)
        p_raw = two_sided_normal_p(d_t)
        pair_tests.append({"pair": label, "diff_slope": d_sl, "se": d_se, "t": d_t, "p_raw": p_raw, "ci_lo": d_lo, "ci_hi": d_hi})
    # Holm-Bonferroni adjustment across m = 3 pairwise comparisons
    order = sorted(range(len(pair_tests)), key=lambda i: pair_tests[i]["p_raw"])
    running_max = 0.0
    for rank_idx, orig_i in enumerate(order):
        adj = min(1.0, pair_tests[orig_i]["p_raw"] * (len(pair_tests) - rank_idx))
        running_max = max(running_max, adj)
        pair_tests[orig_i]["p_holm"] = running_max

    # Multi-seed MC sensitivity on 9-point tail holdout
    holdout_ns = [300000, 500000, 750000, 1000000, 1500000, 2000000, 3000000, 5000000, 10000000]
    seed_rmses: dict[int, tuple[float, float]] = {}
    h42_vals = [a_all[a_n.index(n)] for n in holdout_ns]
    for sid, vals in (
        (42, h42_vals),
        (101, [float(r["value"]) for r in ctrl_block("holdout_seed101")]),
        (202, [float(r["value"]) for r in ctrl_block("holdout_seed202")]),
    ):
        r_raw = math.sqrt(statistics.fmean([(avg_disc_int + avg_disc_slope * math.log(n) - y) ** 2 for n, y in zip(holdout_ns, vals)]))
        r_ln = math.sqrt(statistics.fmean([(avg_ln_c0 + avg_ln_c1 * (math.log(n) ** avg_ln_exp) - y) ** 2 for n, y in zip(holdout_ns, vals)]))
        seed_rmses[sid] = (r_raw, r_ln)
    rmse_edge_42 = seed_rmses[42][0] - seed_rmses[42][1]
    rmse_edge_101 = seed_rmses[101][0] - seed_rmses[101][1]
    rmse_edge_202 = seed_rmses[202][0] - seed_rmses[202][1]

    # Fibonacci-free worst-case sensitivity grid (40 points: 30 train, 10 tail holdout)
    ff_rows = ctrl_block("worst_fibfree")
    ff_ln = [float(r["lnN"]) for r in ff_rows]
    ff_w = [float(r["value"]) for r in ff_rows]
    ff_tr_int, ff_tr_sl, _ = ols_fit(ff_ln[:30], ff_w[:30])
    ff_hold_rmse = math.sqrt(statistics.fmean([(ff_tr_int + ff_tr_sl * x - y) ** 2 for x, y in zip(ff_ln[30:], ff_w[30:])]))

    # Print verbatim console report -> appendix/output.txt
    print("========================================================================")
    print("EUCLIDEAN ALGORITHM STEP-COUNT ANALYSIS (LEVEL 3)")
    print("Convention: a > b > 0; 1 step = 1 modulo operation (a, b) -> (b, a % b)")
    print("========================================================================")
    print(f"Theoretical worst-case slope 1/ln(phi):       {THEO_WORST_SLOPE:.6f}")
    print(f"Theoretical average-case slope 12*ln(2)/pi^2: {THEO_AVG_SLOPE:.6f}")
    print(f"Theoretical worst/average slope ratio:        {THEO_SLOPE_RATIO:.4f}x")
    print()

    print("--- 1. Worst-Case Growth W(N) ---")
    print(f"Grid points: {len(w_n)} (N = {w_n[0]} to {w_n[-1]:,})")
    print(f"W(2,000) = {int(w_steps[w_n.index(2000)])}; W(10,000,000) = {int(w_steps[-1])}")
    print(f"Full-grid OLS vs ln(N): intercept={w_int:.4f}, slope={w_slope:.5f} (95% boot CI [{w_ci_lo:.5f}, {w_ci_hi:.5f}]), R2={w_r2:.6f}")
    print(f"Pearson r(ln N, W) = {w_pearson:.6f}, Spearman rho = {w_spearman:.6f}")
    print(f"Sealed conjecture.py (raw N, train=33, holdout=11): {cj_worst_raw['candidates'][0]['expr']}")
    print(f"  Holdout RMSE = {w_disc_rmse:.4f}, Holdout R2 = {w_disc_r2:.6f}")
    print(f"  Slope vs 1/ln(phi): {w_disc_slope:.5f} vs {THEO_WORST_SLOPE:.5f} ({w_disc_err_pct:+.2f}%)")
    print(f"  Windowed drift: 1st half = {w_drift_h1:.5f}, 2nd half = {w_drift_h2:.5f} ({w_drift_pct:+.2f}%; 2nd half vs theory {w_h2_err_pct:+.2f}%)")
    print()

    print("--- 2. Average-Case Growth E(N) Across Populations ---")
    print(f"Grid points: {len(a_n)} (N = {a_n[0]} to {a_n[-1]:,}; exact all-pairs N <= 2,000, exact fixed-a N <= 200,000, MC seed=42 M=50,000 beyond)")
    print(f"At N = 10,000,000: all_pairs = {a_all[-1]:.4f} (SE {a_all_se[-1]:.4f}), coprime = {a_cop[-1]:.4f} (SE {a_cop_se[-1]:.4f}), fixed_a = {a_fix[-1]:.4f} (SE {a_fix_se[-1]:.4f})")
    print(f"Pearson r(ln N, E_all) = {a_pearson:.6f}, Spearman rho = {a_spearman:.6f}")
    print(f"All-pairs OLS (full):         slope = {all_slope_full:.5f}, intercept = {all_int_full:.4f}, R2 = {all_r2_full:.6f}")
    print(f"All-pairs OLS (exact <=2000): slope = {all_slope_ex:.5f}, intercept = {all_int_ex:.4f}, R2 = {all_r2_ex:.6f}")
    print(f"All-pairs OLS (N >= 10,000):  slope = {all_slope_lg:.5f} (95% boot CI [{all_lg_lo:.5f}, {all_lg_hi:.5f}]), vs theory {all_lg_err_pct:+.2f}%, R2 = {all_r2_lg:.6f}")
    print(f"Coprime OLS   (N >= 10,000):  slope = {cop_slope_lg:.5f} (95% boot CI [{cop_lg_lo:.5f}, {cop_lg_hi:.5f}]), vs theory {cop_lg_err_pct:+.2f}%, R2 = {cop_r2_lg:.6f}")
    print(f"Fixed-a OLS   (N >= 10,000):  slope = {fix_slope_lg:.5f} (95% boot CI [{fix_lg_lo:.5f}, {fix_lg_hi:.5f}]), vs theory {fix_lg_err_pct:+.2f}%, R2 = {fix_r2_lg:.6f}")
    print(f"Large-N offset (coprime - all): mean = {mean_diff_cop:+.4f} (SD {sd_diff_cop:.4f}), median = {med_diff_cop:+.4f} (MAD {mad_diff_cop:.4f})")
    print(f"Large-N offset (fixed_a - all): mean = {mean_diff_fix:+.4f} (SD {sd_diff_fix:.4f}), median = {med_diff_fix:+.4f} (MAD {mad_diff_fix:.4f})")
    print()

    print("--- 3. Symbolic Discovery (conjecture.py) & N = 10^8 Falsifier Evaluation ---")
    print(f"Average-case raw N (train=27, holdout=9): {cj_avg_raw['candidates'][0]['expr']}")
    print(f"  Holdout RMSE = {avg_disc_rmse:.4f}, Holdout R2 = {avg_disc_r2:.6f}")
    print(f"  Slope vs 12*ln(2)/pi^2: {avg_disc_slope:.5f} vs {THEO_AVG_SLOPE:.5f} ({avg_disc_err_pct:+.2f}%)")
    print(f"  Windowed drift: 1st half = {avg_drift_h1:.5f} ({avg_h1_err_pct:+.2f}%), 2nd half = {avg_drift_h2:.5f} ({avg_h2_err_pct:+.2f}%), drift = {avg_drift_pct:+.2f}%")
    print(f"Average-case with researcher-added lnN: {avg_ln_top['expr']} (family={avg_ln_top['family']}, exp={avg_ln_exp:.3f})")
    print(f"  Holdout RMSE = {avg_ln_rmse:.4f}, Holdout R2 = {avg_ln_r2:.6f}")
    print(f"Raw-N power-law holdout R2: power_affine worst = {w_pa_r2:.4f}, average = {avg_pa_r2:.4f}; best other power family = {pow_other_max_r2:.2f}")
    for fname in ("conjectures.json", "conjectures_worst_lnN.json", "conjectures_avg_raw.json", "conjectures_avg_lnN.json"):
        ev = evals.get(fname)
        if ev:
            se_str = f", {ev['deviation_in_se']:.1f} SE" if ev.get("deviation_in_se") is not None else ""
            print(f"  Falsifier N=10^8 [{fname}]: pred={ev['predicted']:.4f}, obs={ev['observed']:.4f}, err={ev['error']:.4f}, tol={ev['tolerance']:.4f}, verdict={ev['verdict']}{se_str}")
    print()

    print("--- 4. Exact Step-Count Distribution & Dispersion Checkpoints ---")
    for n in (100, 500, 2000):
        for pop in ("all_pairs", "coprime_pairs"):
            st = dist_stats[(n, pop)]
            print(
                f"N={n:4d} {pop:13s}: n={int(st['n']):7d}, mean={st['mean']:.4f}, sd={st['sd']:.4f}, "
                f"median={st['median']:.1f}, IQR={st['iqr']:.1f}, MAD={st['mad']:.1f}, max={int(st['max'])}, >med+3IQR={st['outlier_pct']:.3f}%"
            )

    print()
    print("--- 5. Post-Review Controls (Reviewer #2 Remediation) ---")
    print(f"Preregistered exact N=5,000: W(5000)={ex5k_w}, mean_all={ex5k_all:.4f}, mean_coprime={ex5k_cop:.4f}")
    print(f"Preregistered exact N=1,000,000 fixed-a: mean={ex1m_fix:.4f} (n=999,999)")
    print(f"Deterministic N=10^8: W(10^8)={w_at_1e8} witness={w1e8_witness}; MC E_all(10^8)={mc1e8_val:.4f} (SE {mc1e8_se:.4f})")
    print(f"Deeper N=10^9 check: MC E_all(10^9)={mc1e9_val:.4f} (SE {mc1e9_se:.4f}); raw log_affine pred={pred1e9_raw:.4f} (err {err1e9_raw:+.4f}), lnN^1.111 pred={pred1e9_ln:.4f} (err {err1e9_ln:+.4f}), large-N log_affine pred={pred1e9_lg:.4f} (err {err1e9_lg:+.4f})")
    print(f"Prime vs Composite fixed-a (15 matched pairs): prime slope={p_slope:.5f} (95% t-CI [{p_ci_lo:.5f}, {p_ci_hi:.5f}]), composite slope={c_slope:.5f} (95% t-CI [{c_ci_lo:.5f}, {c_ci_hi:.5f}]), mean(prime-composite)={mean_pc_diff:+.4f} (SD {sd_pc_diff:.4f})")
    print(f"Expanded n=32 large-N grid (analytic t_30 95% CIs):")
    print(f"  All pairs:      slope={l32_all_sl:.5f} [{l32_all_lo:.5f}, {l32_all_hi:.5f}]")
    print(f"  Coprime pairs:  slope={l32_cop_sl:.5f} [{l32_cop_lo:.5f}, {l32_cop_hi:.5f}]")
    print(f"  Fixed-a(odd):   slope={l32_fix_sl:.5f} [{l32_fix_lo:.5f}, {l32_fix_hi:.5f}]")
    for pt in pair_tests:
        print(f"  Paired diff ({pt['pair']}): delta_slope={pt['diff_slope']:+.5f}, SE={pt['se']:.5f}, t={pt['t']:+.2f}, p_holm={pt['p_holm']:.3f}")
    print(f"Multi-seed 9-pt holdout RMSE (raw log_affine vs lnN^1.111): seed42={seed_rmses[42][0]:.4f} vs {seed_rmses[42][1]:.4f} (edge {rmse_edge_42:+.4f}); seed101={seed_rmses[101][0]:.4f} vs {seed_rmses[101][1]:.4f} (edge {rmse_edge_101:+.4f}); seed202={seed_rmses[202][0]:.4f} vs {seed_rmses[202][1]:.4f} (edge {rmse_edge_202:+.4f})")
    print(f"Fibonacci-free worst-case control (n=40, 30 train / 10 holdout): intercept={ff_tr_int:.4f}, slope={ff_tr_sl:.5f}, holdout RMSE={ff_hold_rmse:.4f}")

    # Export appendix/numbers.json
    ev_w = evals.get("conjectures.json", {})
    ev_a_raw = evals.get("conjectures_avg_raw.json", {})
    ev_a_ln = evals.get("conjectures_avg_lnN.json", {})
    st_2000_all = dist_stats[(2000, "all_pairs")]
    st_2000_cop = dist_stats[(2000, "coprime_pairs")]
    st_500_all = dist_stats[(500, "all_pairs")]
    st_100_all = dist_stats[(100, "all_pairs")]

    numbers = {
        "theo_worst_slope": f"{THEO_WORST_SLOPE:.5f}",
        "theo_avg_slope": f"{THEO_AVG_SLOPE:.5f}",
        "theo_slope_ratio": f"{THEO_SLOPE_RATIO:.2f}",
        "w_grid_n": len(w_n),
        "a_grid_n": len(a_n),
        "w_at_2000": int(w_steps[w_n.index(2000)]),
        "w_at_1e7": int(w_steps[-1]),
        "w_at_1e8": w_at_1e8,
        "w_at_1e8_witness": w1e8_witness,
        "ex5k_w": ex5k_w,
        "ex5k_all": f"{ex5k_all:.4f}",
        "ex5k_cop": f"{ex5k_cop:.4f}",
        "ex1m_fix": f"{ex1m_fix:.4f}",
        "mc1e8_se": f"{mc1e8_se:.4f}",
        "mc1e9_val": f"{mc1e9_val:.4f}",
        "mc1e9_se": f"{mc1e9_se:.4f}",
        "pred1e9_raw": f"{pred1e9_raw:.4f}",
        "pred1e9_ln": f"{pred1e9_ln:.4f}",
        "pred1e9_lg": f"{pred1e9_lg:.4f}",
        "err1e9_raw": f"{err1e9_raw:+.4f}",
        "err1e9_ln": f"{err1e9_ln:+.4f}",
        "err1e9_lg": f"{err1e9_lg:+.4f}",
        "prime_fix_slope": f"{p_slope:.5f}",
        "prime_fix_lo": f"{p_ci_lo:.5f}",
        "prime_fix_hi": f"{p_ci_hi:.5f}",
        "prime_fix_err_pct": f"{100.0 * (p_slope - THEO_AVG_SLOPE) / THEO_AVG_SLOPE:+.2f}%",
        "comp_fix_slope": f"{c_slope:.5f}",
        "comp_fix_lo": f"{c_ci_lo:.5f}",
        "comp_fix_hi": f"{c_ci_hi:.5f}",
        "comp_fix_err_pct": f"{100.0 * (c_slope - THEO_AVG_SLOPE) / THEO_AVG_SLOPE:+.2f}%",
        "mean_pc_diff": f"{mean_pc_diff:+.4f}",
        "sd_pc_diff": f"{sd_pc_diff:.4f}",
        "l32_all_sl": f"{l32_all_sl:.5f}",
        "l32_all_lo": f"{l32_all_lo:.5f}",
        "l32_all_hi": f"{l32_all_hi:.5f}",
        "l32_all_err_pct": f"{100.0 * (l32_all_sl - THEO_AVG_SLOPE) / THEO_AVG_SLOPE:+.2f}%",
        "l32_cop_sl": f"{l32_cop_sl:.5f}",
        "l32_cop_lo": f"{l32_cop_lo:.5f}",
        "l32_cop_hi": f"{l32_cop_hi:.5f}",
        "l32_cop_err_pct": f"{100.0 * (l32_cop_sl - THEO_AVG_SLOPE) / THEO_AVG_SLOPE:+.2f}%",
        "l32_fix_sl": f"{l32_fix_sl:.5f}",
        "l32_fix_lo": f"{l32_fix_lo:.5f}",
        "l32_fix_hi": f"{l32_fix_hi:.5f}",
        "holm_cop_all_p": f"{pair_tests[0]['p_holm']:.3f}",
        "holm_fix_all_p": f"{pair_tests[1]['p_holm']:.3f}",
        "holm_cop_fix_p": f"{pair_tests[2]['p_holm']:.3f}",
        "rmse_edge_42": f"{rmse_edge_42:+.4f}",
        "rmse_edge_101": f"{rmse_edge_101:+.4f}",
        "rmse_edge_202": f"{rmse_edge_202:+.4f}",
        "ff_tr_int": f"{ff_tr_int:.4f}",
        "ff_tr_sl": f"{ff_tr_sl:.5f}",
        "ff_hold_rmse": f"{ff_hold_rmse:.4f}",
        "w_disc_slope": f"{w_disc_slope:.5f}",
        "w_disc_int": f"{w_disc_int:.4f}",
        "w_disc_rmse": f"{w_disc_rmse:.4f}",
        "w_disc_r2": f"{w_disc_r2:.4f}",
        "w_disc_err_pct": f"{w_disc_err_pct:+.2f}%",
        "w_drift_h1": f"{w_drift_h1:.5f}",
        "w_drift_h2": f"{w_drift_h2:.5f}",
        "w_drift_pct": f"{w_drift_pct:+.2f}%",
        "w_h2_err_pct": f"{w_h2_err_pct:+.2f}%",
        "w_ols_slope": f"{w_slope:.5f}",
        "w_ci_lo": f"{w_ci_lo:.5f}",
        "w_ci_hi": f"{w_ci_hi:.5f}",
        "avg_disc_slope": f"{avg_disc_slope:.5f}",
        "avg_disc_int": f"{avg_disc_int:.4f}",
        "avg_disc_rmse": f"{avg_disc_rmse:.4f}",
        "avg_disc_r2": f"{avg_disc_r2:.4f}",
        "avg_disc_err_pct": f"{avg_disc_err_pct:+.2f}%",
        "avg_drift_h1": f"{avg_drift_h1:.5f}",
        "avg_drift_h2": f"{avg_drift_h2:.5f}",
        "avg_drift_pct": f"{avg_drift_pct:+.2f}%",
        "avg_h1_err_pct": f"{avg_h1_err_pct:+.2f}%",
        "avg_h2_err_pct": f"{avg_h2_err_pct:+.2f}%",
        "avg_ln_c0": f"{avg_ln_c0:.4f}",
        "avg_ln_c1": f"{avg_ln_c1:.4f}",
        "avg_ln_exp": f"{avg_ln_exp:.3f}",
        "avg_ln_drift_pct": f"{avg_ln_drift_pct:+.2f}%",
        "avg_ln_rmse": f"{avg_ln_rmse:.4f}",
        "avg_ln_r2": f"{avg_ln_r2:.4f}",
        "w_pa_r2": f"{w_pa_r2:.2f}",
        "avg_pa_r2": f"{avg_pa_r2:.2f}",
        "pow_other_max_r2": f"{pow_other_max_r2:.1f}",
        "all_slope_ex": f"{all_slope_ex:.5f}",
        "all_slope_lg": f"{all_slope_lg:.5f}",
        "all_lg_lo": f"{all_lg_lo:.5f}",
        "all_lg_hi": f"{all_lg_hi:.5f}",
        "all_lg_err_pct": f"{all_lg_err_pct:+.2f}%",
        "cop_slope_lg": f"{cop_slope_lg:.5f}",
        "cop_lg_lo": f"{cop_lg_lo:.5f}",
        "cop_lg_hi": f"{cop_lg_hi:.5f}",
        "cop_lg_err_pct": f"{cop_lg_err_pct:+.2f}%",
        "fix_slope_lg": f"{fix_slope_lg:.5f}",
        "fix_lg_lo": f"{fix_lg_lo:.5f}",
        "fix_lg_hi": f"{fix_lg_hi:.5f}",
        "fix_lg_err_pct": f"{fix_lg_err_pct:+.2f}%",
        "mean_all_1e7": f"{a_all[-1]:.4f}",
        "se_all_1e7": f"{a_all_se[-1]:.4f}",
        "mean_cop_1e7": f"{a_cop[-1]:.4f}",
        "se_cop_1e7": f"{a_cop_se[-1]:.4f}",
        "mean_fix_1e7": f"{a_fix[-1]:.4f}",
        "se_fix_1e7": f"{a_fix_se[-1]:.4f}",
        "mean_diff_cop": f"{mean_diff_cop:+.4f}",
        "sd_diff_cop": f"{sd_diff_cop:.4f}",
        "med_diff_cop": f"{med_diff_cop:+.4f}",
        "mad_diff_cop": f"{mad_diff_cop:.4f}",
        "mean_diff_fix": f"{mean_diff_fix:+.4f}",
        "sd_diff_fix": f"{sd_diff_fix:.4f}",
        "med_diff_fix": f"{med_diff_fix:+.4f}",
        "mad_diff_fix": f"{mad_diff_fix:.4f}",
        "falsif_w_pred": f"{ev_w.get('predicted', 0.0):.2f}",
        "falsif_w_err": f"{ev_w.get('error', 0.0):.2f}",
        "falsif_w_tol": f"{ev_w.get('tolerance', 0.0):.2f}",
        "falsif_a_raw_pred": f"{ev_a_raw.get('predicted', 0.0):.4f}",
        "falsif_a_raw_obs": f"{ev_a_raw.get('observed', 0.0):.4f}",
        "falsif_a_raw_err": f"{ev_a_raw.get('error', 0.0):.4f}",
        "falsif_a_raw_tol": f"{ev_a_raw.get('tolerance', 0.0):.4f}",
        "falsif_a_raw_se": f"{ev_a_raw.get('deviation_in_se', 0.0):.1f}",
        "falsif_a_ln_pred": f"{ev_a_ln.get('predicted', 0.0):.4f}",
        "falsif_a_ln_err": f"{ev_a_ln.get('error', 0.0):.4f}",
        "falsif_a_ln_tol": f"{ev_a_ln.get('tolerance', 0.0):.4f}",
        "falsif_a_ln_se": f"{ev_a_ln.get('deviation_in_se', 0.0):.1f}",
        "d100_all_mean": f"{st_100_all['mean']:.4f}",
        "d100_all_sd": f"{st_100_all['sd']:.4f}",
        "d100_all_med": f"{st_100_all['median']:.1f}",
        "d100_all_iqr": f"{st_100_all['iqr']:.1f}",
        "d500_all_mean": f"{st_500_all['mean']:.4f}",
        "d500_all_sd": f"{st_500_all['sd']:.4f}",
        "d500_all_med": f"{st_500_all['median']:.1f}",
        "d500_all_iqr": f"{st_500_all['iqr']:.1f}",
        "d2000_all_n": int(st_2000_all["n"]),
        "d2000_all_mean": f"{st_2000_all['mean']:.4f}",
        "d2000_all_sd": f"{st_2000_all['sd']:.4f}",
        "d2000_all_med": f"{st_2000_all['median']:.1f}",
        "d2000_all_iqr": f"{st_2000_all['iqr']:.1f}",
        "d2000_all_mad": f"{st_2000_all['mad']:.1f}",
        "d2000_all_out_pct": f"{st_2000_all['outlier_pct']:.3f}%",
        "d2000_cop_n": int(st_2000_cop["n"]),
        "d2000_cop_mean": f"{st_2000_cop['mean']:.4f}",
        "d2000_cop_sd": f"{st_2000_cop['sd']:.4f}",
        "d2000_cop_med": f"{st_2000_cop['median']:.1f}",
        "d2000_cop_iqr": f"{st_2000_cop['iqr']:.1f}",
        "d2000_cop_mad": f"{st_2000_cop['mad']:.1f}",
    }
    write_json(APPENDIX / "numbers.json", numbers)

    # Build charts.json (v2 schema) directly from computed arrays
    hist_2000_all = hists[(2000, "all_pairs")]
    hist_2000_cop = hists[(2000, "coprime_pairs")]
    total_2000_all = sum(hist_2000_all.values())
    total_2000_cop = sum(hist_2000_cop.values())
    step_cats = [str(k) for k in range(1, 16)]

    charts = [
        {
            "id": "growth_comparison",
            "type": "line",
            "title": "Worst-Case vs. Average-Case Euclidean Division Steps Against ln(N)",
            "caption": (
                f"Both W(N) and E(N) grow linearly in ln(N), with worst-case slope "
                f"{w_disc_slope:.5f} (theory {THEO_WORST_SLOPE:.5f}) versus average-case "
                f"large-N slope {all_slope_lg:.5f} (theory {THEO_AVG_SLOPE:.5f})."
            ),
            "source": "Own computations in appendix/generate_data.py and appendix/analysis.py.",
            "x": {"type": "number", "label": "ln(N)"},
            "y": {"label": "Modulo division steps", "scale": "linear"},
            "series": [
                {
                    "name": "Worst case W(N) (exact)",
                    "points": [[round(x, 4), round(y, 4)] for x, y in zip(w_ln, w_steps) if x >= 2.0],
                },
                {
                    "name": "Average case E(N) — all pairs",
                    "points": [[round(x, 4), round(y, 4)] for x, y in zip(a_ln, a_all)],
                },
                {
                    "name": "Average case E(N) — coprime",
                    "points": [[round(x, 4), round(y, 4)] for x, y in zip(a_ln, a_cop)],
                },
            ],
        },
        {
            "id": "population_offsets",
            "type": "line",
            "title": "Average-Case Step Offsets Across Input Populations",
            "caption": (
                f"For large N, coprime pairs average {mean_diff_cop:+.4f} steps above all pairs "
                f"(SD {sd_diff_cop:.4f}), while fixed-a slices average {mean_diff_fix:+.4f} "
                f"(SD {sd_diff_fix:.4f}) on the composite grid; the coprime offset is stable, the fixed-a "
                f"offset is not, and on the separate odd-N grid the fixed-a slope differs significantly from all pairs (Section 4.3)."
            ),
            "source": "Own computations in appendix/generate_data.py and appendix/analysis.py.",
            "x": {"type": "number", "label": "ln(N)"},
            "y": {"label": "Mean step difference vs. all pairs", "scale": "linear"},
            "series": [
                {
                    "name": "Coprime minus All pairs",
                    "points": [[round(x, 4), round(c - a, 4)] for x, c, a in zip(a_ln, a_cop, a_all)],
                },
                {
                    "name": "Fixed-a minus All pairs",
                    "points": [[round(x, 4), round(f - a, 4)] for x, f, a in zip(a_ln, a_fix, a_all)],
                },
            ],
            "reference_lines": [{"name": "Zero offset", "value": 0.0}],
        },
        {
            "id": "slope_convergence",
            "type": "bar",
            "title": "Fitted Logarithmic Slopes vs. Theoretical Asymptotic Constants",
            "caption": (
                f"Average-case slope drifts by {avg_drift_pct:+.2f}% across the training window "
                f"({avg_drift_h1:.5f} to {avg_drift_h2:.5f}) toward {THEO_AVG_SLOPE:.5f}; "
                f"worst-case second-half slope ({w_drift_h2:.5f}) matches {THEO_WORST_SLOPE:.5f}."
            ),
            "source": "Sealed conjecture.py fits, appendix/analysis.py OLS, and theoretical constants.",
            "y": {"label": "Slope (steps per unit ln N)"},
            "series": [
                {"label": "Worst (1st half)", "value": round(w_drift_h1, 5)},
                {"label": "Worst (full train)", "value": round(w_disc_slope, 5)},
                {"label": "Worst (2nd half)", "value": round(w_drift_h2, 5)},
                {"label": "Theory 1/ln(phi)", "value": round(THEO_WORST_SLOPE, 5)},
                {"label": "Avg (1st half)", "value": round(avg_drift_h1, 5)},
                {"label": "Avg (full train)", "value": round(avg_disc_slope, 5)},
                {"label": "Avg (2nd half)", "value": round(avg_drift_h2, 5)},
                {"label": "Avg (N >= 10^4)", "value": round(all_slope_lg, 5)},
                {"label": "Theory 12 ln2/pi^2", "value": round(THEO_AVG_SLOPE, 5)},
            ],
        },
        {
            "id": "step_distribution_n2000",
            "type": "line",
            "title": "Exact Step-Count Distribution at N = 2000 (All vs. Coprime Pairs)",
            "caption": (
                f"Exact probability mass over all pairs (mean {st_2000_all['mean']:.4f}, "
                f"SD {st_2000_all['sd']:.4f}) and coprime pairs "
                f"(mean {st_2000_cop['mean']:.4f}, SD {st_2000_cop['sd']:.4f}); max W(2000) = {int(st_2000_all['max'])}."
            ),
            "source": "Exact enumeration in appendix/generate_data.py (appendix/data/exact_checkpoint_dist.csv).",
            "x": {"type": "number", "label": "Modulo division steps"},
            "y": {"label": "Share of pairs", "format": "percent"},
            "series": [
                {
                    "name": "All pairs",
                    "points": [[int(k), round(hist_2000_all.get(int(k), 0) / total_2000_all, 6)] for k in step_cats],
                },
                {
                    "name": "Coprime pairs",
                    "points": [[int(k), round(hist_2000_cop.get(int(k), 0) / total_2000_cop, 6)] for k in step_cats],
                },
            ],
        },
    ]
    write_json(ROOT / "charts.json", charts)


if __name__ == "__main__":
    main()
