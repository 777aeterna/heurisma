#!/usr/bin/env python3
"""Deterministic data generator for the Euclidean algorithm cost study.

Convention (fixed across all code, Lean 4 proofs, and report):
- Inputs: integer pairs (a, b) with a > b > 0.
- One step: one modulo operation (a, b) -> (b, a % b), terminating when b == 0.
  Thus euclid_steps(a, 0) = 0, and euclid_steps(a, b) = 1 + euclid_steps(b, a % b).

Outputs written under appendix/data/:
- worst_case.csv: exact maximum step count W(N) = max_{1 <= b < a <= N} euclid_steps(a, b)
  across 44 bounds N from 2 to 10,000,000 (exhaustively verified for all N <= 2,000;
  computed via exact Fibonacci threshold equivalence for N > 2,000).
- average_case.csv: mean step count across three populations (all pairs 1 <= b < a <= N,
  coprime pairs gcd(a, b) = 1, and fixed-a slice a = N with 1 <= b < N) across 36 bounds
  N from 10 to 10,000,000 (exact enumeration for all-pairs/coprime up to N = 2,000 and
  fixed-a up to N = 200,000; seeded Monte Carlo with seed = 42 and M = 50,000 draws
  for larger N, with explicit standard errors).
- exact_checkpoint_dist.csv: exact step-count frequency distributions at N = 100, 500, 2000
  (all pairs and coprime pairs) for parametric and robust dispersion audits.
"""

from __future__ import annotations

import csv
import math
import random
from pathlib import Path

APPENDIX = Path(__file__).resolve().parent
DATA_DIR = APPENDIX / "data"
SEED = 42
MC_SAMPLES = 50_000
EXACT_ALL_PAIRS_MAX = 2_000
EXACT_FIXED_A_MAX = 200_000


def euclid_steps(a: int, b: int) -> int:
    """Count modulo operations for (a, b) with a > b > 0."""
    steps = 0
    while b:
        a, b = b, a % b
        steps += 1
    return steps


def fib_sequence(limit: int) -> list[int]:
    """Return Fibonacci numbers F(0), F(1), ..., F(k) until F(k) > limit."""
    fibs = [0, 1]
    while fibs[-1] <= limit:
        fibs.append(fibs[-1] + fibs[-2])
    return fibs


def worst_case_by_fib(n: int, fibs: list[int]) -> tuple[int, int, int]:
    """Return (W(n), witness_a, witness_b) via consecutive Fibonacci thresholds.

    By Lamé's theorem, for a > b > 0 with euclid_steps(a, b) = k, a >= F(k+2) and b >= F(k+1),
    and euclid_steps(F(k+2), F(k+1)) = k for all k >= 1. Therefore W(n) is the largest k >= 1
    such that F(k+2) <= n.
    """
    k = 1
    while fibs[k + 2] <= n:
        k += 1
    k -= 1
    return k, fibs[k + 2], fibs[k + 1]


def exact_enumeration_up_to(max_n: int, checkpoints: set[int]) -> tuple[
    dict[int, tuple[int, int, int]],
    dict[int, dict[str, float | int]],
    dict[int, dict[str, dict[int, int]]],
]:
    """Exhaustively enumerate all pairs 1 <= b < a <= max_n in one incremental pass."""
    best_steps = 0
    best_a = 2
    best_b = 1
    cum_all_sum = 0
    cum_all_sq = 0
    cum_all_cnt = 0
    cum_cop_sum = 0
    cum_cop_sq = 0
    cum_cop_cnt = 0

    all_hist: dict[int, int] = {}
    cop_hist: dict[int, int] = {}

    worst_exact: dict[int, tuple[int, int, int]] = {}
    avg_exact: dict[int, dict[str, float | int]] = {}
    dist_snapshots: dict[int, dict[str, dict[int, int]]] = {}

    for a in range(2, max_n + 1):
        row_sum = 0
        for b in range(1, a):
            # Inline Euclid loop for speed and simultaneous gcd check
            x, y = a, b
            s = 0
            while y:
                x, y = y, x % y
                s += 1
            if s > best_steps:
                best_steps = s
                best_a = a
                best_b = b
            row_sum += s
            cum_all_sum += s
            cum_all_sq += s * s
            cum_all_cnt += 1
            all_hist[s] = all_hist.get(s, 0) + 1
            if x == 1:
                cum_cop_sum += s
                cum_cop_sq += s * s
                cum_cop_cnt += 1
                cop_hist[s] = cop_hist.get(s, 0) + 1

        worst_exact[a] = (best_steps, best_a, best_b)
        if a in checkpoints:
            mean_all = cum_all_sum / cum_all_cnt
            var_all = max(0.0, cum_all_sq / cum_all_cnt - mean_all * mean_all)
            mean_cop = cum_cop_sum / cum_cop_cnt
            var_cop = max(0.0, cum_cop_sq / cum_cop_cnt - mean_cop * mean_cop)
            mean_fixed = row_sum / (a - 1)
            avg_exact[a] = {
                "mean_all": mean_all,
                "sd_all": math.sqrt(var_all),
                "n_all": cum_all_cnt,
                "mean_coprime": mean_cop,
                "sd_coprime": math.sqrt(var_cop),
                "n_coprime": cum_cop_cnt,
                "mean_fixed_a": mean_fixed,
                "n_fixed_a": a - 1,
            }
            if a in {100, 500, 2000}:
                dist_snapshots[a] = {
                    "all_pairs": dict(sorted(all_hist.items())),
                    "coprime_pairs": dict(sorted(cop_hist.items())),
                }

    return worst_exact, avg_exact, dist_snapshots


def exact_fixed_a_mean(n: int) -> tuple[float, float]:
    """Exact mean and SD of euclid_steps(n, b) over 1 <= b < n."""
    total = 0
    total_sq = 0
    for b in range(1, n):
        x, y = n, b
        s = 0
        while y:
            x, y = y, x % y
            s += 1
        total += s
        total_sq += s * s
    m = n - 1
    mean = total / m
    var = max(0.0, total_sq / m - mean * mean)
    return mean, math.sqrt(var)


def sample_pairs_at_n(n: int, rng: random.Random, n_samples: int) -> dict[str, float | int]:
    """Uniform Monte Carlo over 1 <= b < a <= n (rejection on a != b), plus coprime subset."""
    all_sum = 0.0
    all_sq = 0.0
    cop_sum = 0.0
    cop_sq = 0.0
    cop_cnt = 0

    for _ in range(n_samples):
        a = rng.randint(1, n)
        b = rng.randint(1, n)
        while a == b:
            b = rng.randint(1, n)
        if a < b:
            a, b = b, a
        x, y = a, b
        s = 0
        while y:
            x, y = y, x % y
            s += 1
        all_sum += s
        all_sq += s * s
        if x == 1:
            cop_sum += s
            cop_sq += s * s
            cop_cnt += 1

    mean_all = all_sum / n_samples
    sd_all = math.sqrt(max(0.0, (all_sq - n_samples * mean_all * mean_all) / (n_samples - 1)))
    se_all = sd_all / math.sqrt(n_samples)

    mean_cop = cop_sum / cop_cnt
    sd_cop = math.sqrt(max(0.0, (cop_sq - cop_cnt * mean_cop * mean_cop) / (cop_cnt - 1)))
    se_cop = sd_cop / math.sqrt(cop_cnt)

    return {
        "mean_all": mean_all,
        "sd_all": sd_all,
        "se_all": se_all,
        "n_all": n_samples,
        "mean_coprime": mean_cop,
        "sd_coprime": sd_cop,
        "se_coprime": se_cop,
        "n_coprime": cop_cnt,
    }


def sample_fixed_a_at_n(n: int, rng: random.Random, n_samples: int) -> tuple[float, float, float]:
    """Uniform Monte Carlo of euclid_steps(n, b) for b in 1..n-1."""
    total = 0.0
    total_sq = 0.0
    for _ in range(n_samples):
        b = rng.randint(1, n - 1)
        x, y = n, b
        s = 0
        while y:
            x, y = y, x % y
            s += 1
        total += s
        total_sq += s * s
    mean = total / n_samples
    sd = math.sqrt(max(0.0, (total_sq - n_samples * mean * mean) / (n_samples - 1)))
    se = sd / math.sqrt(n_samples)
    return mean, sd, se


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fibs = fib_sequence(10_000_000)

    # 44 worst-case bounds spanning N = 2 to 10,000,000 (clean log-spaced grid + exact Fibonacci jump points)
    worst_grid = sorted(
        {
            2, 3, 5, 8, 10, 13, 21, 34, 50, 55, 89, 100, 144, 200, 233, 377, 500, 610,
            987, 1000, 1597, 2000, 2584, 4181, 5000, 6765, 10000, 17711, 28657, 50000,
            75025, 100000, 196418, 317811, 500000, 832040, 1000000, 1346269, 2178309,
            3524578, 5000000, 5702887, 9227465, 10000000,
        }
    )

    # 36 average-case bounds spanning N = 10 to 10,000,000
    avg_grid = [
        10, 15, 20, 30, 50, 75, 100, 150, 200, 300, 500, 750, 1000, 1500, 2000,
        3000, 5000, 7500, 10000, 15000, 20000, 30000, 50000, 75000, 100000, 150000,
        200000, 300000, 500000, 750000, 1000000, 1500000, 2000000, 3000000, 5000000,
        10000000,
    ]

    exact_checkpoints = {n for n in avg_grid if n <= EXACT_ALL_PAIRS_MAX}
    worst_exact, avg_exact, dist_snapshots = exact_enumeration_up_to(
        EXACT_ALL_PAIRS_MAX, exact_checkpoints
    )

    # Verify exact enumeration matches Fibonacci threshold for EVERY a in 2..EXACT_ALL_PAIRS_MAX
    for a in range(2, EXACT_ALL_PAIRS_MAX + 1):
        w_enum = worst_exact[a][0]
        w_fib, _, _ = worst_case_by_fib(a, fibs)
        if w_enum != w_fib:
            raise AssertionError(f"Mismatch at N={a}: enum={w_enum} vs fib={w_fib}")

    # Write worst_case.csv
    worst_path = DATA_DIR / "worst_case.csv"
    with worst_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["N", "lnN", "worst_steps", "witness_a", "witness_b", "method"])
        for n in worst_grid:
            if n <= EXACT_ALL_PAIRS_MAX:
                steps, wa, wb = worst_exact[n]
                method = "exact_enumeration"
            else:
                steps, wa, wb = worst_case_by_fib(n, fibs)
                method = "exact_fibonacci_threshold"
            w.writerow([n, f"{math.log(n):.10f}", steps, wa, wb, method])

    # Write average_case.csv
    rng = random.Random(SEED)
    avg_path = DATA_DIR / "average_case.csv"
    with avg_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "N",
                "lnN",
                "mean_all_pairs",
                "se_all_pairs",
                "n_all_pairs",
                "all_pairs_method",
                "mean_coprime",
                "se_coprime",
                "n_coprime",
                "mean_fixed_a",
                "se_fixed_a",
                "n_fixed_a",
                "fixed_a_method",
            ]
        )
        for n in avg_grid:
            if n <= EXACT_ALL_PAIRS_MAX:
                rec = avg_exact[n]
                mean_all = float(rec["mean_all"])
                se_all = 0.0
                n_all = int(rec["n_all"])
                all_method = "exact"
                mean_cop = float(rec["mean_coprime"])
                se_cop = 0.0
                n_cop = int(rec["n_coprime"])
                mean_fix = float(rec["mean_fixed_a"])
                se_fix = 0.0
                n_fix = int(rec["n_fixed_a"])
                fix_method = "exact"
            else:
                srec = sample_pairs_at_n(n, rng, MC_SAMPLES)
                mean_all = float(srec["mean_all"])
                se_all = float(srec["se_all"])
                n_all = int(srec["n_all"])
                all_method = f"mc_seed{SEED}"
                mean_cop = float(srec["mean_coprime"])
                se_cop = float(srec["se_coprime"])
                n_cop = int(srec["n_coprime"])
                if n <= EXACT_FIXED_A_MAX:
                    mean_fix, _ = exact_fixed_a_mean(n)
                    se_fix = 0.0
                    n_fix = n - 1
                    fix_method = "exact"
                else:
                    mean_fix, _, se_fix = sample_fixed_a_at_n(n, rng, MC_SAMPLES)
                    n_fix = MC_SAMPLES
                    fix_method = f"mc_seed{SEED}"

            w.writerow(
                [
                    n,
                    f"{math.log(n):.10f}",
                    f"{mean_all:.8f}",
                    f"{se_all:.8f}",
                    n_all,
                    all_method,
                    f"{mean_cop:.8f}",
                    f"{se_cop:.8f}",
                    n_cop,
                    f"{mean_fix:.8f}",
                    f"{se_fix:.8f}",
                    n_fix,
                    fix_method,
                ]
            )

    # Write exact_checkpoint_dist.csv
    dist_path = DATA_DIR / "exact_checkpoint_dist.csv"
    with dist_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["N", "population", "steps", "count"])
        for n in sorted(dist_snapshots):
            for pop in ("all_pairs", "coprime_pairs"):
                for s, cnt in dist_snapshots[n][pop].items():
                    w.writerow([n, pop, s, cnt])

    # --- Post-review controls (Reviewer #2 items 3, 5, 6, 7, 8, 9, 10) ---
    # Keep worst_case.csv, average_case.csv, and exact_checkpoint_dist.csv byte-for-byte unchanged
    # so sealed conjectures*.json keep their exact data_sha256.
    ctrl_rows: list[list[object]] = []

    # (A) Preregistered exact limits: N=5,000 all-pairs/coprime & N=1,000,000 fixed-a
    s_all_5k = s_cop_5k = n_all_5k = n_cop_5k = 0
    w_5k = 0
    for a in range(2, 5001):
        for b in range(1, a):
            x, y = a, b
            st = 0
            while y:
                x, y = y, x % y
                st += 1
            if st > w_5k:
                w_5k = st
            s_all_5k += st
            n_all_5k += 1
            if x == 1:
                s_cop_5k += st
                n_cop_5k += 1
    ctrl_rows.append(["exact_5000_all", 5000, f"{math.log(5000):.10f}", f"{s_all_5k / n_all_5k:.8f}", "0.00000000", n_all_5k, f"W={w_5k}"])
    ctrl_rows.append(["exact_5000_coprime", 5000, f"{math.log(5000):.10f}", f"{s_cop_5k / n_cop_5k:.8f}", "0.00000000", n_cop_5k, f"W={w_5k}"])
    mean_fix_1m, sd_fix_1m = exact_fixed_a_mean(1_000_000)
    ctrl_rows.append(["exact_1m_fixed_a", 1_000_000, f"{math.log(1_000_000):.10f}", f"{mean_fix_1m:.8f}", "0.00000000", 999_999, f"sd={sd_fix_1m:.6f}"])

    # (B) Deterministic N=10^8 and N=10^9 falsifier witnesses and seeded MC means
    fibs_big = fib_sequence(1_000_000_000)
    for target_n, fseed in ((100_000_000, 108), (1_000_000_000, 109)):
        wk, wa, wb = worst_case_by_fib(target_n, fibs_big)
        ctrl_rows.append([f"worst_{target_n}", target_n, f"{math.log(target_n):.10f}", str(wk), "0.00000000", 1, f"witness=({wa},{wb})"])
        frng = random.Random(fseed)
        frec = sample_pairs_at_n(target_n, frng, MC_SAMPLES)
        ctrl_rows.append([f"mc_all_{target_n}", target_n, f"{math.log(target_n):.10f}", f"{frec['mean_all']:.8f}", f"{frec['se_all']:.8f}", frec["n_all"], f"seed={fseed}"])

    # (C) Prime vs. composite fixed-a matched control (15 primes vs 15 multiples of 5000)
    prime_bounds = [
        10007, 15013, 20011, 30011, 50021, 75011, 100003, 150001,
        200003, 300007, 500009, 1000003, 2000003, 5000011, 10000019,
    ]
    comp_bounds = [
        10000, 15000, 20000, 30000, 50000, 75000, 100000, 150000,
        200000, 300000, 500000, 1000000, 2000000, 5000000, 10000000,
    ]
    prng = random.Random(301)
    for pn, cn in zip(prime_bounds, comp_bounds):
        pm, _, pse = sample_fixed_a_at_n(pn, prng, MC_SAMPLES)
        cm, _, cse = sample_fixed_a_at_n(cn, prng, MC_SAMPLES)
        ctrl_rows.append(["fixed_a_prime", pn, f"{math.log(pn):.10f}", f"{pm:.8f}", f"{pse:.8f}", MC_SAMPLES, "seed=301"])
        ctrl_rows.append(["fixed_a_composite", cn, f"{math.log(cn):.10f}", f"{cm:.8f}", f"{cse:.8f}", MC_SAMPLES, "seed=301"])

    # (D) Expanded n=32 large-N grid (N >= 10,000) for analytic t-CIs & paired slope tests
    large32 = [
        10007, 12503, 15803, 20011, 25013, 31607, 39821, 50021,
        63097, 79423, 100003, 125887, 158489, 199523, 251191, 316223,
        398107, 501187, 630959, 794327, 1000003, 1258927, 1584893, 1995263,
        2511887, 3162277, 3981077, 5011877, 6309577, 7943287, 9000011, 10000019,
    ]
    lrng = random.Random(401)
    for n in large32:
        rec = sample_pairs_at_n(n, lrng, MC_SAMPLES)
        fm, _, fse = sample_fixed_a_at_n(n, lrng, MC_SAMPLES)
        ctrl_rows.append(["large32_all", n, f"{math.log(n):.10f}", f"{rec['mean_all']:.8f}", f"{rec['se_all']:.8f}", rec["n_all"], "seed=401"])
        ctrl_rows.append(["large32_coprime", n, f"{math.log(n):.10f}", f"{rec['mean_coprime']:.8f}", f"{rec['se_coprime']:.8f}", rec["n_coprime"], "seed=401"])
        ctrl_rows.append(["large32_fixed_a", n, f"{math.log(n):.10f}", f"{fm:.8f}", f"{fse:.8f}", MC_SAMPLES, "seed=401"])

    # (E) Multi-seed MC sensitivity on the 9-point tail holdout (N >= 300,000)
    holdout9 = [300000, 500000, 750000, 1000000, 1500000, 2000000, 3000000, 5000000, 10000000]
    for s_id in (101, 202):
        srng = random.Random(s_id)
        for n in holdout9:
            rec = sample_pairs_at_n(n, srng, MC_SAMPLES)
            ctrl_rows.append([f"holdout_seed{s_id}", n, f"{math.log(n):.10f}", f"{rec['mean_all']:.8f}", f"{rec['se_all']:.8f}", rec["n_all"], f"seed={s_id}"])

    # (F) Fibonacci-free worst-case grid (40 log-spaced non-Fibonacci bounds incl. F_k - 1)
    fib_set = set(fibs)
    fibfree_grid = sorted(
        {
            n for n in [
                10, 12, 20, 33, 54, 88, 120, 143, 232, 376, 609, 986, 1596, 2583, 4180,
                6764, 10945, 17710, 28656, 46367, 75024, 121392, 196417, 317810, 514228,
                832039, 1346268, 2178308, 3524577, 5702886, 9227464,
                25, 180, 750, 3000, 15000, 60000, 250000, 1000000, 4500000,
            ]
            if n not in fib_set
        }
    )
    for n in fibfree_grid:
        wk, wa, wb = worst_case_by_fib(n, fibs)
        ctrl_rows.append(["worst_fibfree", n, f"{math.log(n):.10f}", str(wk), "0.00000000", 1, f"witness=({wa},{wb})"])

    ctrl_path = DATA_DIR / "post_review_controls.csv"
    with ctrl_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["block", "N", "lnN", "value", "se", "n_obs", "notes"])
        w.writerows(ctrl_rows)

    print(
        f"Generated {worst_path.name} ({len(worst_grid)} rows), "
        f"{avg_path.name} ({len(avg_grid)} rows), "
        f"{dist_path.name} (checkpoints: {sorted(dist_snapshots)}), "
        f"{ctrl_path.name} ({len(ctrl_rows)} rows)"
    )
    print(f"Exact enumeration verified W(N) == Fibonacci threshold for all 2 <= N <= {EXACT_ALL_PAIRS_MAX}.")


if __name__ == "__main__":
    main()
