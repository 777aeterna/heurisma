#!/usr/bin/env python3
"""Deterministic stdlib-only Ising Monte Carlo & block-spin RG data generator.

Generates primary simulation datasets under appendix/data/:
  - ising_1d_control.csv       : 1D Ising chain control (Wolff MC + exact transfer matrix)
  - ising_2d_binder_scan.csv   : 2D square (z=4) & triangular (z=6) Binder U4 scan across T and L
  - ising_2d_fss_square.csv    : 2D square finite-size susceptibility scaling at exact Tc (L=6..36)
  - ising_2d_fss_triangular.csv: 2D triangular finite-size susceptibility scaling at exact Tc (L=6..36)
  - ising_2d_fss_test_L48.csv  : Independent out-of-sample L=48 test point for both geometries
  - ising_2d_rg_flow.csv       : 3x3 majority-rule block-spin RG coarse-graining (L=27 -> 9 -> 3)
"""

from __future__ import annotations

import csv
import math
import random
import statistics
from pathlib import Path

APPENDIX = Path(__file__).resolve().parent
DATA_DIR = APPENDIX / "data"

TC_SQUARE = 2.0 / math.log(1.0 + math.sqrt(2.0))
TC_TRIANGULAR = 4.0 / math.log(3.0)


def build_neighbors_1d(n: int) -> list[tuple[int, int]]:
    return [((i - 1) % n, (i + 1) % n) for i in range(n)]


def build_neighbors_square(L: int) -> list[tuple[int, int, int, int]]:
    nbrs = []
    for y in range(L):
        ym = ((y - 1) % L) * L
        yp = ((y + 1) % L) * L
        y0 = y * L
        for x in range(L):
            xm = (x - 1) % L
            xp = (x + 1) % L
            nbrs.append((y0 + xm, y0 + xp, ym + x, yp + x))
    return nbrs


def build_neighbors_triangular(L: int) -> list[tuple[int, int, int, int, int, int]]:
    nbrs = []
    for y in range(L):
        ym = ((y - 1) % L) * L
        yp = ((y + 1) % L) * L
        y0 = y * L
        for x in range(L):
            xm = (x - 1) % L
            xp = (x + 1) % L
            # Rhombic periodic torus: 4 square neighbors + 2 diagonal neighbors
            nbrs.append((y0 + xm, y0 + xp, ym + x, yp + x, ym + xp, yp + xm))
    return nbrs


def wolff_simulate(
    nbrs: list[tuple[int, ...]],
    temp: float,
    n_eq: int,
    n_meas: int,
    steps_per_meas: int,
    seed: int,
    record_configs: bool = False,
) -> tuple[float, float, float, list[list[int]]]:
    """Run Wolff single-cluster MC and return (<|m|>, <m^2>, <m^4>, optional configs)."""
    rng = random.Random(seed)
    n = len(nbrs)
    spins = [1] * n
    p_add = 1.0 - math.exp(-2.0 / temp)
    rand = rng.random
    randrange = rng.randrange

    def wolff_step() -> None:
        seed_idx = randrange(n)
        s0 = spins[seed_idx]
        s_new = -s0
        spins[seed_idx] = s_new
        stack = [seed_idx]
        pop = stack.pop
        append = stack.append
        while stack:
            u = pop()
            for v in nbrs[u]:
                if spins[v] == s0 and rand() < p_add:
                    spins[v] = s_new
                    append(v)

    for _ in range(n_eq):
        wolff_step()

    sum_abs_m = 0.0
    sum_m2 = 0.0
    sum_m4 = 0.0
    configs: list[list[int]] = []
    inv_n = 1.0 / n
    for _ in range(n_meas):
        for _ in range(steps_per_meas):
            wolff_step()
        m = sum(spins) * inv_n
        m2 = m * m
        sum_abs_m += abs(m)
        sum_m2 += m2
        sum_m4 += m2 * m2
        if record_configs:
            configs.append(spins.copy())

    inv_meas = 1.0 / n_meas
    return sum_abs_m * inv_meas, sum_m2 * inv_meas, sum_m4 * inv_meas, configs


def replica_summary(
    nbrs: list[tuple[int, ...]],
    temp: float,
    n_replicas: int,
    n_eq: int,
    n_meas: int,
    steps_per_meas: int,
    base_seed: int,
) -> dict[str, float]:
    """Run independent Wolff replicas and compute mean + replica-bootstrap SEs."""
    n = len(nbrs)
    rep_abs_m: list[float] = []
    rep_m2: list[float] = []
    rep_m4: list[float] = []
    rep_chi: list[float] = []
    rep_u4: list[float] = []

    for r in range(n_replicas):
        am, m2, m4, _ = wolff_simulate(
            nbrs, temp, n_eq, n_meas, steps_per_meas, base_seed + r * 1009
        )
        rep_abs_m.append(am)
        rep_m2.append(m2)
        rep_m4.append(m4)
        rep_chi.append((n / temp) * m2)
        rep_u4.append(1.0 - m4 / (3.0 * m2 * m2) if m2 > 0.0 else 0.0)

    # Pooled ratio estimator for U4 + replica bootstrap for SE
    mean_abs_m = statistics.fmean(rep_abs_m)
    mean_m2 = statistics.fmean(rep_m2)
    mean_m4 = statistics.fmean(rep_m4)
    mean_chi = (n / temp) * mean_m2
    mean_u4 = 1.0 - mean_m4 / (3.0 * mean_m2 * mean_m2) if mean_m2 > 0.0 else 0.0

    # Deterministic replica bootstrap (B=400)
    brng = random.Random(base_seed + 77777)
    b_chi: list[float] = []
    b_u4: list[float] = []
    b_am: list[float] = []
    k = len(rep_m2)
    for _ in range(400):
        idxs = [brng.randrange(k) for _ in range(k)]
        bm2 = sum(rep_m2[i] for i in idxs) / k
        bm4 = sum(rep_m4[i] for i in idxs) / k
        bam = sum(rep_abs_m[i] for i in idxs) / k
        b_am.append(bam)
        b_chi.append((n / temp) * bm2)
        b_u4.append(1.0 - bm4 / (3.0 * bm2 * bm2) if bm2 > 0.0 else 0.0)

    return {
        "m_abs_mean": mean_abs_m,
        "m_abs_se": statistics.stdev(b_am),
        "chi_mean": mean_chi,
        "chi_se": statistics.stdev(b_chi),
        "u4_mean": mean_u4,
        "u4_se": statistics.stdev(b_u4),
        "m2_mean": mean_m2,
        "m4_mean": mean_m4,
    }


def block_spin_3x3(spins: list[int], L: int) -> list[int]:
    """Apply 3x3 majority-rule block-spin RG transformation (L must be divisible by 3)."""
    L_new = L // 3
    out = [0] * (L_new * L_new)
    for by in range(L_new):
        y0 = by * 3
        for bx in range(L_new):
            x0 = bx * 3
            s = (
                spins[(y0 + 0) * L + (x0 + 0)]
                + spins[(y0 + 0) * L + (x0 + 1)]
                + spins[(y0 + 0) * L + (x0 + 2)]
                + spins[(y0 + 1) * L + (x0 + 0)]
                + spins[(y0 + 1) * L + (x0 + 1)]
                + spins[(y0 + 1) * L + (x0 + 2)]
                + spins[(y0 + 2) * L + (x0 + 0)]
                + spins[(y0 + 2) * L + (x0 + 1)]
                + spins[(y0 + 2) * L + (x0 + 2)]
            )
            # 9 spins (+/-1) -> sum is always odd, zero ties
            out[by * L_new + bx] = 1 if s > 0 else -1
    return out


def nn_correlation_square(spins: list[int], L: int) -> float:
    """Mean nearest-neighbor spin-spin correlation <s_i s_j> on LxL square torus."""
    acc = 0
    for y in range(L):
        y0 = y * L
        yp = ((y + 1) % L) * L
        for x in range(L):
            s = spins[y0 + x]
            acc += s * (spins[y0 + ((x + 1) % L)] + spins[yp + x])
    return acc / (2.0 * L * L)


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. 1D Ising chain control (Wolff MC + exact transfer matrix)
    rows_1d: list[dict[str, object]] = []
    temps_1d = [0.6, 0.8, 1.0, 1.3, 1.7, 2.2, 3.0]
    for L in (16, 32, 64):
        nbrs = build_neighbors_1d(L)
        for ti, temp in enumerate(temps_1d):
            t_tanh = math.tanh(1.0 / temp)
            chi_exact = (1.0 / temp) * math.exp(2.0 / temp) * (1.0 - t_tanh**L) / (1.0 + t_tanh**L)
            xi_exact = -1.0 / math.log(t_tanh)
            # Normalize Wolff cluster updates per measurement to >= 1 full chain sweep at high T
            steps_1d = max(4, int(round(L / max(1.0, xi_exact))))
            n_eq_1d = max(60, 20 * steps_1d)
            res = replica_summary(
                nbrs,
                temp=temp,
                n_replicas=12,
                n_eq=n_eq_1d,
                n_meas=200,
                steps_per_meas=steps_1d,
                base_seed=100000 + L * 500 + ti * 31,
            )
            rows_1d.append(
                {
                    "L": L,
                    "T": f"{temp:.4f}",
                    "xi_exact": f"{xi_exact:.6f}",
                    "chi_exact": f"{chi_exact:.6f}",
                    "chi_mc": f"{res['chi_mean']:.6f}",
                    "chi_se": f"{res['chi_se']:.6f}",
                    "m_abs_mean": f"{res['m_abs_mean']:.6f}",
                    "m_abs_se": f"{res['m_abs_se']:.6f}",
                    "u4_mean": f"{res['u4_mean']:.6f}",
                    "u4_se": f"{res['u4_se']:.6f}",
                }
            )
    write_csv(
        DATA_DIR / "ising_1d_control.csv",
        ["L", "T", "xi_exact", "chi_exact", "chi_mc", "chi_se", "m_abs_mean", "m_abs_se", "u4_mean", "u4_se"],
        rows_1d,
    )

    # 2. 2D Binder cumulant U4 scan (square z=4 and triangular z=6)
    rows_binder: list[dict[str, object]] = []
    t_ratios = [0.92, 0.95, 0.975, 0.99, 1.00, 1.01, 1.025, 1.05, 1.08]
    for geom, tc, builder, seed_off in (
        ("square", TC_SQUARE, build_neighbors_square, 200000),
        ("triangular", TC_TRIANGULAR, build_neighbors_triangular, 300000),
    ):
        for L in (8, 12, 16, 24):
            nbrs = builder(L)
            for ti, ratio in enumerate(t_ratios):
                temp = tc * ratio
                res = replica_summary(
                    nbrs,
                    temp=temp,
                    n_replicas=12,
                    n_eq=45,
                    n_meas=140,
                    steps_per_meas=2,
                    base_seed=seed_off + L * 700 + ti * 37,
                )
                rows_binder.append(
                    {
                        "geometry": geom,
                        "L": L,
                        "T_over_Tc": f"{ratio:.4f}",
                        "T": f"{temp:.6f}",
                        "m_abs_mean": f"{res['m_abs_mean']:.6f}",
                        "m_abs_se": f"{res['m_abs_se']:.6f}",
                        "chi_mean": f"{res['chi_mean']:.6f}",
                        "chi_se": f"{res['chi_se']:.6f}",
                        "u4_mean": f"{res['u4_mean']:.6f}",
                        "u4_se": f"{res['u4_se']:.6f}",
                    }
                )
    write_csv(
        DATA_DIR / "ising_2d_binder_scan.csv",
        ["geometry", "L", "T_over_Tc", "T", "m_abs_mean", "m_abs_se", "chi_mean", "chi_se", "u4_mean", "u4_se"],
        rows_binder,
    )

    # 3. Finite-size susceptibility scaling at exact Tc (L=6..36 discovery + L=48 independent test)
    fss_sizes = [6, 8, 10, 12, 14, 16, 20, 24, 28, 36]
    test_rows: list[dict[str, object]] = []
    for geom, tc, builder, seed_off, out_name in (
        ("square", TC_SQUARE, build_neighbors_square, 400000, "ising_2d_fss_square.csv"),
        ("triangular", TC_TRIANGULAR, build_neighbors_triangular, 500000, "ising_2d_fss_triangular.csv"),
    ):
        fss_rows: list[dict[str, object]] = []
        for L in fss_sizes:
            nbrs = builder(L)
            n_meas = 220 if L <= 24 else 160
            res = replica_summary(
                nbrs,
                temp=tc,
                n_replicas=16,
                n_eq=55,
                n_meas=n_meas,
                steps_per_meas=2,
                base_seed=seed_off + L * 911,
            )
            fss_rows.append(
                {
                    "geometry": geom,
                    "L": L,
                    "T": f"{tc:.6f}",
                    "chi_mean": f"{res['chi_mean']:.6f}",
                    "chi_se": f"{res['chi_se']:.6f}",
                    "m_abs_mean": f"{res['m_abs_mean']:.6f}",
                    "m_abs_se": f"{res['m_abs_se']:.6f}",
                    "u4_mean": f"{res['u4_mean']:.6f}",
                    "u4_se": f"{res['u4_se']:.6f}",
                }
            )
        write_csv(
            DATA_DIR / out_name,
            ["geometry", "L", "T", "chi_mean", "chi_se", "m_abs_mean", "m_abs_se", "u4_mean", "u4_se"],
            fss_rows,
        )

        # Independent out-of-sample L=48 test point (distinct seed stream)
        L_test = 48
        nbrs_test = builder(L_test)
        res_test = replica_summary(
            nbrs_test,
            temp=tc,
            n_replicas=16,
            n_eq=60,
            n_meas=140,
            steps_per_meas=2,
            base_seed=seed_off + 90000 + L_test * 997,
        )
        test_rows.append(
            {
                "geometry": geom,
                "L": L_test,
                "T": f"{tc:.6f}",
                "chi_mean": f"{res_test['chi_mean']:.6f}",
                "chi_se": f"{res_test['chi_se']:.6f}",
                "m_abs_mean": f"{res_test['m_abs_mean']:.6f}",
                "m_abs_se": f"{res_test['m_abs_se']:.6f}",
                "u4_mean": f"{res_test['u4_mean']:.6f}",
                "u4_se": f"{res_test['u4_se']:.6f}",
            }
        )
    write_csv(
        DATA_DIR / "ising_2d_fss_test_L48.csv",
        ["geometry", "L", "T", "chi_mean", "chi_se", "m_abs_mean", "m_abs_se", "u4_mean", "u4_se"],
        test_rows,
    )

    # 4. 3x3 majority-rule block-spin RG flow on 2D square lattice (L=27 -> 9 -> 3, plus bare L=9 size-matched reference)
    rows_rg: list[dict[str, object]] = []
    L_rg = 27
    nbrs_rg = build_neighbors_square(L_rg)
    nbrs_bare9 = build_neighbors_square(9)
    rg_ratios = [0.75, 0.85, 0.93, 1.00, 1.08, 1.18, 1.30]
    for ti, ratio in enumerate(rg_ratios):
        temp = TC_SQUARE * ratio
        rep_m0: list[float] = []
        rep_m1: list[float] = []
        rep_m2: list[float] = []
        rep_mbare9: list[float] = []
        rep_c0: list[float] = []
        rep_c1: list[float] = []
        rep_dm_matched: list[float] = []
        rep_dc1: list[float] = []
        for r in range(12):
            _, _, _, cfgs = wolff_simulate(
                nbrs_rg,
                temp=temp,
                n_eq=50,
                n_meas=80,
                steps_per_meas=2,
                seed=600000 + ti * 1301 + r * 1009,
                record_configs=True,
            )
            mb9, _, _, _ = wolff_simulate(
                nbrs_bare9,
                temp=temp,
                n_eq=50,
                n_meas=120,
                steps_per_meas=2,
                seed=700000 + ti * 1301 + r * 1009,
                record_configs=False,
            )
            m0_vals: list[float] = []
            m1_vals: list[float] = []
            m2_vals: list[float] = []
            c0_vals: list[float] = []
            c1_vals: list[float] = []
            for cfg in cfgs:
                m0_vals.append(abs(sum(cfg)) / (L_rg * L_rg))
                c0_vals.append(nn_correlation_square(cfg, 27))
                b1 = block_spin_3x3(cfg, 27)
                m1_vals.append(abs(sum(b1)) / 81.0)
                c1_vals.append(nn_correlation_square(b1, 9))
                b2 = block_spin_3x3(b1, 9)
                m2_vals.append(abs(sum(b2)) / 9.0)
            m0 = statistics.fmean(m0_vals)
            m1 = statistics.fmean(m1_vals)
            m2 = statistics.fmean(m2_vals)
            c0 = statistics.fmean(c0_vals)
            c1 = statistics.fmean(c1_vals)
            rep_m0.append(m0)
            rep_m1.append(m1)
            rep_m2.append(m2)
            rep_mbare9.append(mb9)
            rep_c0.append(c0)
            rep_c1.append(c1)
            rep_dm_matched.append(m1 - mb9)
            rep_dc1.append(c1 - c0)

        se_dm = statistics.stdev(rep_dm_matched) / math.sqrt(len(rep_dm_matched))
        se_dc1 = statistics.stdev(rep_dc1) / math.sqrt(len(rep_dc1))
        rows_rg.append(
            {
                "T_over_Tc": f"{ratio:.4f}",
                "T": f"{temp:.6f}",
                "m_L27": f"{statistics.fmean(rep_m0):.6f}",
                "m_cg_L9": f"{statistics.fmean(rep_m1):.6f}",
                "m_bare_L9": f"{statistics.fmean(rep_mbare9):.6f}",
                "m_cg_L3": f"{statistics.fmean(rep_m2):.6f}",
                "delta_m_matched": f"{statistics.fmean(rep_dm_matched):.6f}",
                "delta_m_se": f"{se_dm:.6f}",
                "c1_L27": f"{statistics.fmean(rep_c0):.6f}",
                "c1_cg_L9": f"{statistics.fmean(rep_c1):.6f}",
                "delta_c1": f"{statistics.fmean(rep_dc1):.6f}",
                "delta_c1_se": f"{se_dc1:.6f}",
            }
        )
    write_csv(
        DATA_DIR / "ising_2d_rg_flow.csv",
        [
            "T_over_Tc",
            "T",
            "m_L27",
            "m_cg_L9",
            "m_bare_L9",
            "m_cg_L3",
            "delta_m_matched",
            "delta_m_se",
            "c1_L27",
            "c1_cg_L9",
            "delta_c1",
            "delta_c1_se",
        ],
        rows_rg,
    )
    print("Generated 6 simulation datasets in appendix/data/.")


if __name__ == "__main__":
    main()
