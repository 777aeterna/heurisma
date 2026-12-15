# Prompt — Level 3 Physics Showcase (`emergence-in-physics`)

> **Prompt given to the agent:**
>
> *"Emergence, Universality, and Coarse-Graining in Local-Rule Spin Lattices: A Falsification Test of Collective Order in 1D vs. 2D Ising Models"*
>
> (Level 3 — Deep Multi-Disciplinary, 100% English: preregistration with quantitative refutation criteria, verified academic literature via `papers.py`, deterministic stdlib-only Wolff Monte Carlo + 3×3 block-spin MCRG, sealed symbolic scaling discovery via `conjecture.py discover --scale log` + independent $L = 48$ `evaluate --se`, and 3 independent `MODE: subagent` gates.)

## What This Showcase Demonstrates

- **Level 3 (Deep Multi-Disciplinary):** bridges Statistical & Condensed-Matter Physics, Formal Sciences (exact 1D transfer-matrix & 2D Onsager solutions, computability), and Philosophy of Science (weak/explanatory emergence vs. micro-level reduction).
- **Preregistration (`appendix/preregistration.json`):** sealed before data generation and analysis with explicit $H_0$/$H_1$/$H_2$ hypotheses and four quantitative refutation criteria tied to `appendix/numbers.json` — including transparent reporting of a literal preregistered MCRG test failure above $T_c$ (+0.0593 at $1.18\,T_c$ from the $1/L$ Gaussian noise floor) resolved via post-hoc size-matched MCRG ($L = 27 \to 9$ vs. bare $L = 9$, spread $0.2863 \pm 0.0124$).
- **Verified academic literature (`appendix/papers.csv`, `appendix/search_log.csv`, `appendix/data/papers/raw/`):** API-verified papers retrieved via `scripts/papers.py` (OpenAlex / Crossref / Europe PMC / arXiv) with SHA-256-logged raw responses (`papers.py replay` runs offline directly from this folder). All 8 downloaded third-party PDFs are cleanly withheld via `appendix/data/papers/EXCLUDED.csv` keeping their verified `download_log.csv` SHA-256 digests and zero HTML links to withheld files.
- **Reproducible computation & sealed symbolic discovery (`appendix/generate_data.py`, `appendix/analysis.py`, `appendix/conjectures.json`, `appendix/falsifier_evaluations.jsonl`):**
  - 1D control reproduces exact transfer-matrix susceptibility within `1.65%` mean error and collapses $U_4$ from `0.6391` ($L = 16$) to `0.4039` ($L = 64$) at $T = 0.60$ (zero finite-$T$ crossing).
  - 2D square ($z = 4$, $T_c = 2.2724 \pm 0.0085$) and triangular ($z = 6$, $T_c = 3.6425 \pm 0.0157$) lattices differ in $T_c$ by `1.6030×` yet yield statistically equivalent WLS susceptibility exponents $\gamma/\nu$ (`1.7593 ± 0.0052` vs. `1.7581 ± 0.0068`, TOST equivalence $|\Delta| < 0.03$, $p = 0.0004$).
  - Sealed symbolic scaling discovery (`conjecture.py discover --scale log`) evaluated out-of-sample at independent $L = 48$ ($\chi = 417.97 \pm 5.12$, `conjecture.py evaluate --se`): `C_LAW_1` passes the wide auto tolerance (`0.01352 <= 0.02654`) but is rejected at `2.58 SE` (`[Preliminary]`), while runner-up `C_LAW_2` ($\propto L^{7/4}$) sits within `0.78 SE`.
  - Emits `output.txt`, `numbers.json`, and **5 publication-grade inline SVGs** (`charts.json`).
- **Independent subagent gates (`MODE: subagent`):** `appendix/gates/reviewer.md` (21 critiques across all 6 categories, 100% closed in Section 5's Disposition Table + *Post-review changes*), `appendix/gates/source_verifier.md` (`SOURCE-VERIFIER: PASS`, 7/7 checks), and `appendix/gates/qa.md` (`QA: PASS`, `FAIL count: 0`).

## Validation Note (Withheld Publisher PDFs via `EXCLUDED.csv`)

This repository copy passes `validate_report.py report.md --level 3 --html report.html --strict --reproduce` directly and `papers.py replay` offline with `0` discrepancies:
- Open [`report.html`](report.html) offline directly (0 JS, 5 inline SVGs, embedded appendix, gate traces, and withheld-files notice).
- Re-run `validate_report.py report.md --level 3 --html report.html --strict --reproduce` to re-execute `appendix/generate_data.py` + `appendix/analysis.py` (`appendix/reproduce.json`) and verify byte-for-byte reproduction.
- Run `HEURISMA_OFFLINE=1 python3 -B ../../skills/heurisma/scripts/papers.py replay --appendix appendix` offline against `appendix/data/papers/raw/`.
