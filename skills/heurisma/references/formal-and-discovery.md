# Formal Mathematics (Lean 4 / Lake) & Symbolic Theory Discovery

Part of **Heurisma** (loaded on demand when an inquiry involves mathematical or logical theorems, Lean 4 formal verification, dimensional analysis, or discovering symbolic laws/conjectures from empirical data). Both tools are **100% opt-in** and use only the Python ≥ 3.9 standard library; local `lake` / `lean` (plus optional `comparator` and `landrun`) are detected automatically when installed and never auto-installed.

---

## 1. Symbolic Theory Discovery & Buckingham $\Pi$ (`<skill-dir>/scripts/conjecture.py`)

When an empirical dataset exhibits an unknown scaling law, conservation invariant, or functional relationship, use `conjecture.py` to enforce exact dimensional homogeneity and discover parsimonious candidate laws on an uncontaminated train/holdout split before elevating any equation to a hypothesis or formal theorem.

### 1.1 Exact Dimensional Analysis & Buckingham $\Pi$ (`units`)

Every physical equation must be dimensionally homogeneous over the 6 SI base dimensions (`M, L, T, Theta, I, N`), computed with exact rational exponents (`fractions.Fraction`):

```bash
python3 -B <skill-dir>/scripts/conjecture.py units \
    --target "T=s" \
    --var "L=m" --var "g=m/s^2" --var "m=kg"
```

- Rejects any target variable whose base dimensions lie outside the rational column space of the predictors (`UnitError`), dropping dimensionally orphaned predictors automatically (for example, mass `m=kg` in a simple pendulum).
- Emits the dimensionless $\Pi$ groups ($\Pi_1, \dots, \Pi_{n-r}$) from the rational nullspace of the dimension matrix.

### 1.2 Uncontaminated Train / K-Fold CV / Holdout Symbolic Search (`discover`)

```bash
python3 -B <skill-dir>/scripts/conjecture.py discover appendix/data/pendulum.csv \
    --target T \
    --predictors L,g,m \
    --units "T=s,L=m,g=m/s^2,m=kg" \
    --source-ids C5,C6 \
    --falsifier-at "L=2.5,g=9.80665,m=1.0" \
    --holdout-fraction 0.25 \
    --holdout-mode tail \
    [--scale linear|log] \
    [--tolerance 0.05] \
    --out appendix/conjectures.json
```

#### Epistemic & Statistical Guarantees (`P4-CONJECTURE`)
1. **Joint Data-Driven & Dimensional Search (`B1`, `--units`):** `conjecture.py discover` **always** evaluates the 13 data-driven model families (`linear`, `linear_2var`, `quadratic`, `power_law`, `power_law_rational`, `shifted_power`, `power_affine`, `inverse_log`, `log_affine`, `iterated_log`, `exponential`, `rational_ratio`, plus `null_constant`) on all varying predictors—even when `--units` is omitted (so an unconstrained search without a dimensional-closure column always runs). `quadratic` (`c0 + c1*x + c2*x^2`) evaluates dimensionless 1D predictors without requiring positive predictor domains. When `--units` is supplied, `discover` **additionally** evaluates the exact Buckingham $\Pi$ families (`buckingham_pi_monomial`, `buckingham_pi_power`) and tags every candidate with `"dimensionally_consistent": true | false`. Any predictor with zero variance on `train` (e.g., a constant central `GM` column) or a small training split (`train_count < 10`) is automatically flagged in `conjectures.json["warnings"]` and excluded from singular free regressions.
2. **Strict Holdout Isolation (`P-02`):** Candidate generation, domain/pole filtering, rational exponent grid search, and model selection run **exclusively** on the training partition (`train_count >= 4`) using internal contiguous $K$-fold out-of-fold validation (`_val_bic`). The holdout partition (`holdout_count >= 2`, `tail` extrapolation by default so the law is tested outside the fitted range) is touched **once** after candidate ranking is frozen, solely to report `holdout_rmse` and `holdout_r2`.
3. **Common-Scale BIC & Multiplicity Penalty (`P-08`, `--scale`):** By default (`--scale linear`), every candidate family is evaluated on the **original target scale** (`likelihood_scale = "additive_gaussian_y"`). Pass `--scale log` for positive heavy-tailed targets (`y > 0`): fits and scores residuals on `log10(y)` (`likelihood_scale = "multiplicative_log10_y"`, rejected for non-positive target values or `--target __invariant__`) and seals `scale = "log10"` with `max_log10_abs_error` in `falsifier_struct`. The top candidate ranked by out-of-fold `_val_bic` sets `beats_null = true` only when `(null_train_bic - train_bic) >= 6 + 2 * ln(M_evaluated)`, `val_rmse < null_val_rmse`, `holdout_rmse < 0.95 * null_holdout_rmse`, and `holdout_r2 > 0.10`.
4. **Conservation Invariants:** Pass `--target __invariant__` to search for non-trivial zero-variance combinations $g(x) \approx c_0$ across regimes (`linear_invariant`, `linear_invariant_rational`, `monomial_invariant`).
5. **Tamper-Evident Sealing, `--source-ids`, `--falsifier-at`, `--tolerance` & Calibration Ceiling (`M59`, `M61`, `M62`):** `appendix/conjectures.json` (and any secondary `appendix/*conjecture*.json`) embeds a canonical 64-hex `sha256` digest over its payload, the input CSV's 64-hex `data_sha256`, the `--source-ids` (`sources.csv` claim IDs from which the discovery table was built), and an explicit `falsifier_point` / `falsifier_prediction` (`max_abs_error <= ...` or `max_log10_abs_error <= ...`, configurable via `--falsifier-at col=val,...` and `--tolerance <val>`). When `--tolerance` is omitted, `discover` defaults to `3 * holdout_rmse` (floored relative to the prediction) and emits a warning if that automatic threshold exceeds the target interquartile range (IQR).
   - An empirical symbolic conjecture discovered on dataset $D$ is **capped at `[Preliminary]` or `[Moderate]`** on $D$ (`M59`).
   - To reach `[Strong]` / `[Fuerte]`, the claim must cite **either** an independent `Tier 1` formal proof (`kind=formal-proof`, verified in `appendix/formal_proofs.csv`) **or** an independent `Tier 1` replication dataset (never the discovery `source_ids` themselves; pass `--source-ids C5,C6` when sealing a derived discovery CSV). If `beats_null` is `false`, any claim above `[Preliminary]` triggers a `P4-CONJECTURE` warning.
6. **One Model, One Rank:** a `linear` fit on a log-transformed column (e.g. `lnN`) and the equivalent logarithmic family on the raw column (`log_affine` on `N`) make the same predictions and are ranked once; other families that merely agree on the data (a free power law and a dimensional monomial) stay listed as separate hypotheses.
7. **Boundary Exponents (`boundary_exponent`):** a `power_affine` candidate whose |p| lies within `1e-3` of the search limits `0.05` or `2` carries `"boundary_exponent": true` (the exponent is not identified). When that candidate is the winner, `conjectures.json["warnings"]` also gets a `boundary_exponent:` entry: compare the logarithmic family (`ln(x)` or `ln(ln(x))`) instead of reading it as a power law.
8. **Windowed Drift:** `windowed_drift` (for the winner) and `windowed_drift_log` (for the best `log_affine` / `iterated_log` fit) are always objects: the half-window slopes (`predictor`, `family`, `first_half_slope`, `second_half_slope`, `relative_drift_pct`), or `{"value": null, "reason": "..."}` when no single slope can be compared (another family, more than one predictor, fewer than 12 training rows, an ill-conditioned refit). A winner drift of 5% or more adds a warning.
9. **What Counts as a Mention (`P4-CONJECTURE`):** a Claim-Evidence Matrix row or Findings line is checked against the conjecture caps when it names a candidate ID or expression (or, in Findings, the conjecture file), or the target and a predictor **written as a formula** (`target = ... predictor`, `target ∝ ...`, `target ~ ...`; case-sensitive). The variable names as loose words in prose ("at N = 10000") do not count.

### 1.3 Scoring the Sealed Falsifier (`evaluate`)

When the observation at the sealed `--falsifier-at` point arrives, score it against the prediction sealed in `falsifier_struct`:

```bash
python3 -B <skill-dir>/scripts/conjecture.py evaluate appendix/conjectures.json --observed 3.17 [--se 0.02]
```

- Exit `0` when `beats_null` is not `false` and the error is within the sealed tolerance (`passes`); exit `3` when it exceeds tolerance (`fails`) or when `beats_null` is `false` (recorded as `verdict = "inconclusive_null_not_beaten"`, even if the numerical error is within tolerance); exit `1` on an error (unreadable file, broken `sha256` seal, non-finite `--observed`, non-positive `--observed` under `scale="log10"`, or no usable `falsifier_struct`, e.g. a file sealed by an older version: re-run `discover`).
- Never rewrites the sealed file; appends one JSON line (`predicted`, `observed`, `tolerance`, `error`, `verdict`, the sealed `sha256`) to `falsifier_evaluations.jsonl` beside it (`appendix/falsifier_evaluations.jsonl` for `appendix/conjectures.json`). That write changes `appendix/`, which the QA gate hash covers, so run every `evaluate` before Stage 6 QA (a later run marks `appendix/gates/qa.md` stale).
- `--se` is reported (`deviation_in_se`), never used in the verdict.

---

## 2. Formal Mathematical Verification (`<skill-dir>/scripts/formal_math.py`)

Heurisma follows the [`anthropics/formal-math`](https://github.com/anthropics/formal-math) two-file layout under `appendix/formal/<slug>/`:
- **`Challenge.lean` (`namespace Challenge`):** states the target definitions and theorem signatures (`:= by sorry` is permitted here as the open challenge specification, while custom axioms and vacuous hypotheses are forbidden).
- **`Solution.lean` (`import Challenge`, `namespace Solution`):** proves every theorem declared in `Challenge.lean` with **zero `sorry`** and without referencing any `sorry`-backed `Challenge` symbol. Pairing is by full name: `Challenge.X.y` is proved by `Solution.X.y` (or `Solution.X.y_proof`). The kernel replay reads the declarations from the compiled environment, not from the source text: every `sorry`-backed constant of `Challenge.lean` (theorem, or `def`/`abbrev` whose type is a proposition) must have that partner, or the status is `failed_kernel_replay` with `unproved Challenge declaration <name>`.

### 2.1 Commands

```bash
# 1. Scaffold a Lean 4 / Lake project (optionally seeded from appendix/conjectures.json)
python3 -B <skill-dir>/scripts/formal_math.py init kepler-third-law --appendix appendix \
    --theorem-name kepler_scaling --statement "(n : Nat) : n + 0 = n" \
    [--from-conjecture C_LAW_1] [--toolchain "leanprover/lean4:v4.16.0"] [--mathlib]

# 2. Verify the proof with the Lean 4 kernel in an isolated temp copy (and optional comparator / landrun),
#    writing verify.json and updating appendix/formal_proofs.csv (plus appendix/sources.csv when --register is passed)
python3 -B <skill-dir>/scripts/formal_math.py check kepler-third-law --register --claim FM1 --appendix appendix [--require-kernel]

# 3. Read-only fetch of an external benchmark problem (e.g., from anthropics/formal-math)
#    Hashed in appendix/download_log.csv via fetch_lib.fetch(..., allow_private=False); logs offline/failures to appendix/data_attempts.csv
python3 -B <skill-dir>/scripts/formal_math.py fetch-ref anthropics/formal-math/eth --appendix appendix \
    [--branch main] [--files Challenge.lean]
```

### 2.2 What `formal_math.py check` and `checks/formal.py` (`P4-LEAN`) Enforce

1. **Nested-Comment, Multi-File & Lakefile Escape Scanner (`P-07`, `B5`, `D1`):** Strips arbitrarily nested Lean block comments (`/- ... -/`), line comments (`-- ...`), string literals (including `s!"…"` / `f!"…"` interpolation), and `'…'` char literals before scanning. Forbids `sorry` and `admit` in `Solution.lean`; forbids `axiom`, `opaque`, `unsafe`, `@[extern]`, `@[implemented_by]`, `native_decide`, `Lean.ofReduceBool`, `set_option debug.*`, `import Lean` / `import Lean.*`, metaprogramming (`elab`, `elab_rules`, `run_elab`, `run_cmd`, `macro`, `macro_rules`, `syntax`, `declare_syntax_cat`), and `initialize` / `builtin_initialize` across `Challenge.lean`, `Solution.lean`, and all auxiliary `*.lean` modules under `appendix/formal/<slug>/`, as well as `debug.` / `skipKernelTC` / `moreLeanArgs` / `weakLeanArgs` / `leanOptions` debug flags or IO/metaprogramming in `lakefile.toml` / `lakefile.lean`. Rejects empty, vacuous, or trivial `Challenge.lean` theorems by text (`(h : False)`, `False ->`, `: True`, or zero declared `theorem`/`lemma` items); the kernel replay (point 2) adds the semantic test. Records `trivial_proof_warnings` (`single_tactic_proof:<thm>:<tactic>`) as a `P4-LEAN` validator warning.
2. **Statement Pairing & Independent Kernel Replay (`P-01`, `D1`, `D8`, `D9`):**
   - Statically pairs every theorem in `Challenge.lean` with its counterpart in `Solution.lean` by full name (`Challenge.X.y` ↔ `Solution.X.y` or `Solution.X.y_proof`; Unicode and `«…»` names are read whole, and a duplicated name is an error). This text check only gives early messages; the replay below reads the declarations from the compiled environment and forbids calling `Challenge.<thm>` inside `Solution.lean`. A static signature difference is recorded as an informational warning, not a hard failure: the Lean kernel definitional-equality check is authoritative.
   - When `lake` / `lean` is installed, copies `appendix/formal/<slug>/` into a temporary directory (so no `.lake/` build cache or `_Heurisma*.lean` helper is left inside `appendix/`), runs `lake build`, and executes an independent kernel-replay script `_HeurismaKernelReplay.lean` (`import Lean` and `import Lean.Replay`, never importing `Challenge` or `Solution` at top level so user macros/initializers never run). It loads `.olean` modules via `importModules`, partitions trusted toolchain/library base imports from local project declarations (`Challenge`, `Solution`, and any auxiliary local modules), replays all local declarations through the C++ kernel via `Lean.Environment.replay` (replacing the legacy direct-import `_heurisma_same_stmt` check), checks `Lean.Kernel.isDefEq` and `levelParams` compatibility for every paired `(Challenge, Solution)` theorem, and records per-theorem axioms via `Lean.collectAxioms` (`verify.json["theorems"]`, with top-level `axioms` union and semicolon-joined `theorem_name` in `formal_proofs.csv`). Every depended-on axiom must belong to `STANDARD_LEAN_AXIOMS`:
     `propext`, `Classical.choice`, `Quot.sound`. In the same replay, every `sorry`-backed constant of the non-`Solution` local modules (theorem, or `def`/`abbrev` whose type is a proposition; `private` and internal names included) must be paired as above, or the status is `failed_kernel_replay` with `unproved Challenge declaration <name>`. Each paired statement is also tested for **contradictory hypotheses**: if `omega` derives `False` from its propositional premises within a bounded search, the status is `failed_vacuous_hypotheses` (this covers linear arithmetic over `Nat`/`Int`, such as `b < a` with `a < b` or `0 = 1`; a contradiction outside that fragment is not detected). Only the binders written in the statement (including a `∀ … , h → …` prefix) are premises: the conclusion is never unfolded, so `a + 1 ≠ a`, `¬ P` and a Prop-valued `def` conclusion are not treated as hypotheses, and a statement whose conclusion is literally `False` (it asserts that its premises are incompatible) is accepted; a premise hidden behind a `def` is not unfolded either. Replay also runs a **semantic trivial-statement probe** (`HEURISMA_TRIVIAL_STMT` via `intros; subst_vars; (first | rfl | omega | simp)` within a bounded heartbeat budget): any `Challenge` theorem whose unfolded type closes automatically is recorded in `verify.json["hazards"]["trivial_proof_warnings"]` and surfaced by `checks/formal.py` as a `P4-LEAN` warning regardless of `Solution.lean` length. Replay failure records `status = "failed_kernel_replay"` (capped at `Tier 3`); missing `Lean.Replay` support records `status = "unverified_replay_unavailable"` (capped at `Tier 3` unless `comparator` verifies).
   - Writes a `comparator.json` config (`challenge_module`, `solution_module`, `theorem_names`, `permitted_axioms`) for optional `leanprover/comparator` verification. When the standalone `comparator` binary is installed (`HEURISMA_COMPARATOR` or `comparator` on `PATH`), it is run in the temporary build directory after the kernel check (`status = "comparator-verified"`, `verification_mode = "comparator"`; otherwise `status = "kernel-verified"`, `verification_mode = "kernel-defeq"`); the comparator additionally requires `landrun` and `lean4export` on `PATH`. When `landrun` is available (`HEURISMA_LANDRUN`), `lake build`, kernel replay, and the comparator run are all wrapped in a read-only sandbox. Under `HEURISMA_OFFLINE=1`, sets `GIT_CONFIG_COUNT=1` (`protocol.allow=never`) so `lake` never fetches remote git packages (`P-05`).
3. **Graceful Degradation Without `lake` (`M56`):** If `lake` / `lean` is not installed on the machine, `formal_math.py check` runs all static hazard and statement-pairing checks, records `status = "unverified_no_toolchain"` (`verification_mode = "none"`), and registers the source at **`Tier 3`** (`[Preliminary]` ceiling). `check` exits non-zero (2) for an unverified proof; exit code `0` is reserved for `kernel-verified` / `comparator-verified`.
4. **Registry Schema (`appendix/formal_proofs.csv`, `FORMAL_PROOF_COLS`):**
   `proof_id, slug, theorem_name, challenge_file, challenge_sha256, solution_file, solution_sha256, toolchain, lean_version, verification_mode, status, sorries, axioms, verified_utc`
   Every `sources.csv` row with `kind = formal-proof` must match a row in `appendix/formal_proofs.csv` (`M60`) and point to `appendix/formal/<slug>/Solution.lean` (or `Challenge.lean`). `validate_report.py` recomputes the full SHA-256 of `Challenge.lean` and `Solution.lean` against both `appendix/formal_proofs.csv` and `appendix/formal/<slug>/verify.json`.
5. **Lean Replay on Reproduce (`--reproduce-lean`, `P-04`):** `validate_report.py --reproduce --level 3` also replays every `kernel-verified` / `comparator-verified` project in `appendix/formal_proofs.csv` (it implies `--reproduce-lean`) in a clean temporary copy, after stripping any pre-built `.lake/build/` `.olean` files. At Levels 1–2, pass `--reproduce-lean` explicitly; at Level 3, pass `--no-reproduce-lean` to opt out (the two flags are mutually exclusive). Because `lake build` executes `lakefile.toml` / `lakefile.lean` and Lean metaprograms (`macro`, `elab`, `#eval`), run either form **only on trusted reports**:
   ```bash
   python3 -B <skill-dir>/scripts/validate_report.py report.md --level 3 --html report.html --strict --reproduce
   ```
   Without local `lake` / `lean`, the implied replay prints `[not-run] FORMAL-NOT-REPLAYED: ...`, which does not fail `--strict`; with an explicit `--reproduce-lean` the same `FORMAL-NOT-REPLAYED` warning does fail `--strict`. `render_report.py` adds a `FORMAL-NOT-REPLAYED` note to `report.html` when Lean is missing on the machine that rendered it.

---

### 2.3 What `kernel-verified` Guarantees, and What It Does Not

`kernel-verified` (or `comparator-verified`) means: the Lean kernel accepted every local declaration on replay; every `sorry`-backed Challenge statement is proved in `Solution.lean` by a declaration whose type is definitionally equal to it, using only `propext`, `Classical.choice` and `Quot.sound`; and no paired statement has hypotheses that `omega` refutes.

It does **not** mean that `Challenge.lean` states what the report claims. The checks compare the two files with each other, so an author can still:
- weaken a statement in both files at once;
- define a concept trivially in `Challenge.lean` (for example `def fib (_ : Nat) : Nat := 0`), which makes the stated theorem true for the wrong reason;
- leave a required theorem out of both files;
- re-stamp a gate hash (`--gate-hash`) instead of re-running the gate.

These are inherent to a cooperative author. Reviewer #2's blind back-translation of `Challenge.lean` and `validate_report.py --reproduce` mitigate them; the report must still argue, in prose, that the formal statement is the claim it makes (see Section 3).

## 3. The Statement-Fidelity Law & Interdisciplinary Deductive Bridge (`P-03`, `P-10`)

A Lean 4 kernel proof guarantees that `Solution.lean` proves `Challenge.lean` — it **cannot** guarantee by itself that `Challenge.lean` faithfully formalizes the natural-language claim in `report.md` or that the mathematical axioms hold in an empirical system.

1. **Statement-Fidelity Law (`P-03`):**
   - Never simplify a non-linear or real-valued (`Real` / `Float`) hypothesis into a trivial identity or `Nat` toy lemma in `Challenge.lean` while claiming in `report.md` that the general theorem was proved.
   - Include the exact `Challenge.lean` theorem signature (or its verbatim mathematical translation, including domain restrictions such as $x > 0$ or linearity) in Section 3 or Section 4 of `report.md`.
   - At Level 3, `--gate-header reviewer` records `FORMAL-SHA256` over `appendix/formal/*/Challenge.lean`, and **Reviewer #2** performs a **blind back-translation** of `Challenge.lean` into natural language *before* reading `report.md`'s claim prose to expose any statement-fidelity gap.
2. **Deductive-to-Empirical Bridge (`P-10`):**
   - In an empirical inquiry (*Natural/Physical, Biomedical, Social/Economics, Engineering*), a `[Strong]` / `[Fuerte]` claim that rests **solely** on a `kind=formal-proof` citation must explicitly scope the sentence to the formal model (*"Under the idealized linear model […]"* / *"Bajo el modelo formal […]"*).
   - If the claim asserts an empirical measurement or real-world observation (*"measured"*, *"observed"*, *"field experiment"*), pair the `formal-proof` citation with an independent empirical `Tier 1` dataset/study (`[@FM1; @C1]`), or `validate_report.py` emits a `P4-LEAN` bridge warning.
