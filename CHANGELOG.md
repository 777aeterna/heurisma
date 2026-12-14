# Changelog

All notable changes to **Heurisma** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.12.0] - 2026-12-14

Security confinement hardening, multi-file dataset manifests, epistemic/formal/discovery/HTML fixes (`B1`–`B20`, `U1`–`U7`, `M1`, `M3`), REA-guided monolith decomposition, offline paginated-document verification (`P3-PAGE`), terminal UIX banner, and ZIP packaging parity verification.

### Security & Confinement
- **Unified symlink & Windows junction confinement (`checks/common.py`, `validate_report.py`, `qa_checks.py`, `render_report.py`, `formal_math.py`, `checks/*`):** added `is_confined`, `assert_confined`, and `walk_confined` across every validator, QA, renderer, and Lean replay path; emits `P0-SYMLINK` and refuses Windows directory junctions and broken symlinks before reading or cleaning trees.
- **Multi-file dataset manifest provenance (`contracts.py`, `local_data.py`, `checks/provenance.py`, `checks/prereg.py`):** `local_data.py register-manifest` writes `<claim_id>.manifest.json` verified by `verify_manifest_row` (`P0-MANIFEST`), fixing false `P2-SELECTION` on portal-vs-CDN URLs while catching tampered members.
- **CSV & URL hygiene (`local_data.py`, `fetch_lib.py`):** `sources-update` neutralizes spreadsheet formulas via `textsafe.safe_cell()`; `intake --channel data` disambiguates cross-subfolder name collisions with `-<sha8>` and deduplicates identical bytes; `fetch_lib.QUERY_SECRET` redacts `key=`, `auth=`, and `pageToken=`.
- **Withheld HTML link guard (`checks/html.py`, `B11`):** rejects `report.html` links pointing to files listed in `EXCLUDED.csv` (`HTML-WITHHELD`).

### Epistemic, Formal & Discovery Fixes
- **Lean 4 & formal checks (`formal_math.py`, `qa_checks.py`, `validate_report.py`):** `B1` combines `stderr`+`stdout` on build failure; `B4` returns `REVIEW` when `lake` is absent in `qa_checks.py` Check 4; `B14` scopes `trivial_true_target` to `theorem`/`lemma` declarations; `B15` admits `def ... : Prop := ... sorry` in `Challenge.lean`; `B18` adds `HEURISMA_LEAN_TIMEOUT` (`[30, 1800]`, default `300`).
- **Preregistered refutation criteria (`local_data.py`, `checks/prereg.py`, `B2`):** `preregister(..., refutation_criteria=...)` and `evaluate_refutation_criteria()` enforce `P4-PREREG-VERDICT` when a preregistered falsifier triggers.
- **Hash verification & numeric rules (`validate_report.py`, `checks/numeric.py`, `checks/gates.py`):** `B3` verifies `own-computation` SHA-256 without `--reproduce`; `B5` handles multi-comma millions; `B6` adds last-digit rounding tolerance; `B12` excludes `Lean 4` / constants from verdict number counts; `B17` bumps `GATE_HASH_VERSION = 3` stripping both `<!-- qa-disclosure -->` and `<!-- sv-disclosure -->` from Section 7 (with non-blocking `[accepted]` notice for v2).
- **Symbolic discovery & papers (`conjecture.py`, `checks/conjecture.py`, `papers.py`):** `B8` adds WLS `--se-col` weighting (`noise_floor_se`); `B9` widens auto linear tolerance to `max(tolerance, 2*se)` in `evaluate --se`; `B16` tightens `formula_re` against long English prose; `B10` upgrades existing abstract-only rows in-place on `papers.py cite --fulltext`.

### HTML, SVG, Accessibility & UIX
- **Working-paper & SVG polish (`render_report.py`, `svg_charts.py`, `B13`, `U1`–`U7`, `M1`, `M3`):** removes duplicate `What Would Change This Conclusion` in Section 1 (`U1`), adds `<ol><li>` ordered lists (`U2`), expands `_chart_data_table` for multi-series and `fan` charts (`U3`), moves `break-inside: avoid` to `table.booktabs tr` (`U4`), adds responsive `@media (max-width: 720px)`, `:focus-visible`, solid-tint `.ep-tag` pills (`M1`, `M3`), suppresses false near-identical bar warnings on near-zero tails (`B13`), uses explicit sans-serif SVG font stack with `aria-labelledby` (`U5`, `M3`), dynamic right padding (`U6`), and typographic minus `−` (`U7`).
- **Terminal UIX banner (`skills/heurisma/scripts/ui.py`):** stdlib-only ASCII session banner (`--level`, `--topic`, `--json`, `NO_COLOR`-aware, stderr/TTY-safe).

### Architecture & Offline Paginated-Document Contract
- **REA-guided monolith decomposition (`checks/context.py`, `validate_report.py`, `conjecture.py`, `svg_charts.py`):** decomposed `validate_report_full` (`238→10` locals), `discover_laws` (`160→59` locals), `_discover_invariants` (`90→63` locals), and `_render_line_or_scatter` (`110→57` locals) with zero snapshot drift.
- **Offline `P3-PAGE` contract (`contracts.py`, `checks/documents.py`):** validates `[@ID, p. N]`, `pp. N–M`, `ch. N`/`cap. N` and preceding quotes against `appendix/documents.csv` + `index.json` + per-page `sha256` (supporting withheld source PDFs in `EXCLUDED.csv`).
- **ZIP packaging parity (`tests/test_zip_parity.py`):** deterministic ZIP builder and SHA-256 parity guard against `skills/heurisma/` + `agents/`.

## [0.11.3] - 2026-12-01

Security hardening from a review of v0.11.2, plus Run 009 empirical-pipeline, formal-verification, rendering, and provenance improvements (`R1`–`R7`).

### Security
- **S1, appendix symlinks (`render_report.py`, `validate_report.py`):** a symlinked `appendix/`, and files in it that are links or resolve outside it, are no longer embedded in `report.html`; the validator flags them, and a broken link no longer crashes the renderer.
- **S2, XLSX XML (`local_data.py`):** `<!DOCTYPE`/`<!ENTITY` is rejected in UTF-8, UTF-16 and UTF-32 (BOM-less big-endian UTF-32 excepted); external, URL or `..` worksheet targets are refused.
- **S3, `--reproduce` environment (`validate_report.py`):** report code gets an allowlisted environment with `HEURISMA_OFFLINE=1` instead of every host variable.
- **S4, folder intake (`local_data.py`):** links, hidden files and oversized files are skipped; linked intake folders and destinations are refused. With `--channel sources` only, non-document extensions are skipped and a name collision gets a hash suffix.
- **S5, redirects and logs (`fetch_lib.py`, `providers/base.py`):** at most 4 redirects, credential headers dropped on a change of origin, failure reasons scrubbed, more credential query parameters redacted (prefixed names such as `client_secret`, `refresh_token` and `x-api-key` included), and URL userinfo of any scheme removed from the connector's logs, including a password that contains `@`, `?`, or `#` while preserving query contact emails.
- **S6, arXiv and full-text XML (`papers.py`, `providers/base.py`):** arXiv is recognized by hostname, identifiers must be well formed, and full-text XML declaring an entity is refused.
- **S7, CSV formula injection (`textsafe.py`, `local_data.py`, `fetch_lib.py`):** appended log rows are stripped of control and bidirectional characters and neutralized against spreadsheet formulas.
- **S8, temporary files (`fetch_lib.py`, `providers/base.py`, `formal_math.py`):** predictable temporary names are replaced by randomly named ones followed by an atomic rename.
- **S9, HTML defense in depth (`render_report.py`):** CSP and `no-referrer` metas, safe-URL check and `rel="noopener noreferrer"` on reference links, redaction of `C:/Users/` paths.
- **S10, CI supply chain:** read-only workflow permissions, actions pinned to commit SHAs, pinned `ruff` and `mypy` versions.
- **S11, TLS floor (`fetch_lib.py`):** TLS below 1.2 is refused.
- **Write-through refusal (`render_report.py`, `local_data.py`, `fetch_lib.py`, `providers/base.py`, `papers.py`, `formal_math.py`):** `render_report.py` refuses an `--out` path that is a symlink, and appends to `data_attempts.csv` or `download_log.csv` refuse a symlinked file; `fetch()` and `Context.store()` check logs before writing requests or raw responses and raise `ValueError`, and `papers.py`/`formal_math.py` catch `ValueError` cleanly.
- **S12, sandbox and workspace links (`formal_math.py`, `validate_report.py`):** `landrun` no longer grants read access to the whole filesystem, and `--reproduce` refuses any symlink under `appendix/`.

### Added & Improved (Run 009, `R1`–`R7`)
- **R1, PMCID extraction & Europe PMC XML (`providers/openalex.py`, `papers.py`):** OpenAlex normalization requests `ids` and extracts `pmcid` from `ids.pmcid` and `oa_urls` / PMC links; `papers.fulltext()` tries Europe PMC `fullTextXML` for all extracted PMCIDs, skips malformed `arxiv:` keys before requests, and rejects XML payloads containing `<!ENTITY`.
- **R2, symbolic discovery & conjecture guards (`conjecture.py`, `checks/conjecture.py`, `checks/codes.py`):** added the `quadratic` polynomial family (`c0 + c1*x + c2*x^2`, supporting negative/zero predictors), `--scale log` (`multiplicative_log10_y` residual/likelihood scale with `max_log10_abs_error` falsifier), and `--tolerance` override (plus an auto-tolerance warning when `3 * holdout_rmse` exceeds the target IQR); `conjecture.py evaluate` returns `inconclusive_null_not_beaten` (exit `3`) when `beats_null` is `false`; `P4-CONJECTURE` warns on single-candidate discovery (`n_candidates_evaluated <= 1`), weak-null passes (`verdict='passes'` with `beats_null=false`), and orphan sealed conjectures absent from `appendix/falsifier_evaluations.jsonl` when multiple seals exist.
- **R3, HTML appendix cleanup & SVG chart polish (`render_report.py`, `svg_charts.py`, `checks/codes.py`):** `render_report.py` links bundled helper scripts (`local_data.py`, `fetch_lib.py`, `contracts.py`, `textsafe.py`) instead of embedding them inline and groups external subdirectories with more than 10 files inside a collapsible `<details>` block; `svg_charts.py` compacts large grouped horizontal bar charts, formats `log10`, `log2`, and `rho` in `_prettify_chart_text()`, and emits a `FIG-DESIGN` warning when a rendered bar height exceeds `650px`.
- **R4, QA chart consistency (`agents/heurisma-qa.md`, `references/agents/qa.md`):** QA Check 5 fails when a chart's `title`, `caption`, or plotted series contradicts Section 4 prose or plots a null/metric superseded in the Reviewer #2 Disposition Table.
- **R5, Lean semantic trivial-statement probe (`formal_math.py`, `checks/formal.py`):** `_HeurismaKernelReplay.lean` runs a bounded `trivialStmt` probe (`intros; subst_vars; (first | rfl | omega | simp)`) on `Challenge` theorems, emitting `HEURISMA_TRIVIAL_STMT` markers recorded in `verify.json["hazards"]["trivial_proof_warnings"]` and surfaced by `checks/formal.py` as `P4-LEAN` warnings.
- **R6, anti-contamination & provenance warnings (`SKILL.md`, `validate_report.py`, `checks/codes.py`):** Stage 0 forbids reading prior `.py` scripts or analysis outputs before sealing `appendix/preregistration.json`; `P3-PAPER` warns when an `(abstract only)` literature row has open-access arXiv/PMC availability in `papers.csv` with no failed full-text attempt in `appendix/data_attempts.csv`; `P0-DATA` warns when a limitation-style (`not found` / `not used`) `data_attempts.csv` row is logged after `appendix/output.txt` with no prior attempt for that `target_series`.
- **R7, safe ZIP reading & manifest registration (`local_data.py`, `references/data-protocol.md`):** added `local_data.check_zip_safe()` and `local_data.read_zip_member()` (refusing symlinks, path traversal, oversized files/streams, and `> 100×` zip bombs) plus `local_data.py register-manifest` to register multi-file downloaded datasets verified against `download_log.csv` as a single row in `appendix/sources.csv`.

### Changed behaviour
- `local_data.py intake` rejects hidden files, symlinks, linked intake folders and (with `--channel sources`) non-document extensions; pass the real path of a linked folder.
- `--reproduce` refuses symlinks under `appendix/` and runs with a reduced environment, so a script that needs another variable fails.
- Provenance logs now redact `sig` and token query values (also prefixed ones such as `next_page_token`; `pageToken` is kept), so a presigned URL recorded there cannot be re-fetched.
- `render_report.py` exits with an error when `--out` is a symlink, and `fetch()`, `append_attempt()` and the connector raise `ValueError` when `data_attempts.csv` or `download_log.csv` is a symlink.
- Rendered HTML changes (new metas and link attributes) and the freshness hash includes the version: re-render existing `report.html` files.

### Known limitations
- Behaviour under a real `landrun` is unverified (`--rox`, `--env` and network semantics).
- `--reproduce` is not a sandbox: report code keeps the user's file and network access.
- Windows junctions are not detected as symlinks: a junctioned `appendix/` is followed and `--reproduce` does not refuse junctions.
- `qa_checks.py` reads through a symlinked `appendix/`, and some validator checks still read a symlinked file inside `appendix/` (for example `sources.csv` or `output.txt`) even though the validator warns that it is ignored.
- `local_data.py sources-update --title` and `--url` values are not CSV-neutralized.
- `local_data.py intake --channel data` stops at the first of two same-named files with different content in different subfolders: the files after it are not imported.
- Loading of relative images under the CSP from `file://` is verified only in Chromium.
- The limitations listed under 0.11.2 still apply.

## [0.11.2] - 2026-11-28

Fixes found by a live Level 3 run of the previous release candidates.

### Security
- **Lean verification reads the compiled environment:** theorems are paired by full name (Unicode and guillemet names read whole, duplicates rejected) and every `sorry`-backed Challenge constant, `def`/`private` ones included, must be proved in `Solution.lean`; contradictory hypotheses that `omega` can refute give `failed_vacuous_hypotheses`.
- **Gate hash format v2:** the source verifier also covers report Sections 4 and 6; the Reviewer anchor covers all executable code; accepted QA failures go in a Section 7 `qa-disclosure` block and verifier failures need one reason-coded line per problem.
- **`--reproduce --level 3` replays Lean proofs** (`--no-reproduce-lean` opts out; without `lake` it shows `FORMAL-NOT-REPLAYED`).
- **Independent Lean 4 kernel replay & multi-file hazard scanning (`formal_math.py`, `checks/formal.py`):** replaced direct top-level `import Solution` audit elaboration with an isolated `lake env lean --run` replay script (`Lean.importModules ... false` + `Lean.Environment.replay` over local project modules on a clean base environment, checking `DefinitionSafety.safe`, `Kernel.isDefEq`, and per-theorem `Lean.collectAxioms`); proofs that fail replay or run on toolchains without `Lean.Replay` receive `failed_kernel_replay` / `unverified_replay_unavailable` (capped at `Tier 3`). Extended lexical hazard detection to forbid `set_option debug.*`, `import Lean`, `elab`/`macro`/`syntax`/`run_cmd`/`run_elab`, `initialize`, and `unsafe`, scanning all auxiliary `*.lean` files, `lakefile.toml`/`lakefile.lean`, and rejecting all symlinks uniformly (`scan_project_hazards`).
- **Tamper-evident replay & anti-bypass checks (`papers.py`, `validate_report.py`, `checks/gates.py`, `checks/conjecture.py`, `checks/prereg.py`, `local_data.py`):**
  - `papers.py replay` verifies `row["doi"]` against cached views, seeds views solely from `row["doi"]` + cached view keys (preventing cross-record `alt_ids`/`oa_url` self-validation), and enforces same-DOI multi-provider attachment so dropping a provider cannot hide a retraction.
  - Accepted `QA: FAIL` and `SOURCE-VERIFIER: FAIL` reports now require dedicated Section 7 lines matching each failed `check <n>` or exact target ID with substantive justification (blocking incidental digit or generic structural-word matches); accepted `QA: FAIL` lines must also carry a structured reason code from `QA_FAIL_REASON_CODES` (`permission-denied`, `tool-unavailable`, `external-outage`, `known-limitation`, `upstream-blocked`, `environment-limit`).
  - Gate headline consistency checks (`qa_gate_consistency_errors`, `sv_gate_consistency_errors`) reject `QA: PASS` / `SOURCE-VERIFIER: PASS` paired with `<#> FAIL` lines, nonzero `FAIL count`, or dual PASS/FAIL headlines across both draft validation and report validation.
  - Section 5 **Post-review changes** hash binding (`checks/gates.py`) requires recording the current 12-hex `ANALYSIS-SHA256` and `FORMAL-SHA256` (aggregate or per-file `Challenge.lean`) hashes inside the subsection so subsequent silent edits are caught (`GATE-BINDING`).
  - Level 3 Reviewer #2 Disposition Tables now verify 1-to-1 critique number matching without duplicates/omissions plus non-empty evidence per row (`reviewer_item_numbers`, `disposition_entries`).
  - `checks/conjecture.py` verifies `data_sha256` against the current on-disk `data_file` hash (with strict path confinement under `report_dir`).
  - `local_data.py prereg` blocks sealing when `*conjecture*.json`, `formal_proofs.csv`, or `formal/*/verify.json` already exist (unless `--allow-post-hoc`), and `checks/prereg.py` flags conjectures sealed before preregistration.
  - `validate_report.py` flags files listed in `download_log.csv` that are missing from `appendix/data/` (unless declared withheld in `EXCLUDED.csv`).
- **Lean 4 triviality, vacuity & signature sealing (`formal_math.py`, `checks/formal.py`):** added `hypothesis_restatement` warnings, vacuous self-inequality (`x < x`, `x > x`, `x ≠ x`) and contradictory-binder hazard checks (`vacuous_self_contradiction`, `vacuous_contradictory_hypotheses`), and normalized `signature_sha256` sealing/verification in `verify.json` (`P4-LEAN`).
- **Multi-hop pinned redirect confinement (`fetch_lib.py`):** follows cross-host public redirects up to 4 hops while re-pinning DNS/IP per hop, refusing private/CGNAT/IPv4-mapped/link-local targets, and stripping sensitive `Authorization`/`Cookie` headers across hosts.

### Added
- **New Level 3 showcase:** `examples/level3-euclid-lame` (Lamé's theorem kernel-verified in core Lean 4, Euclidean-algorithm growth laws, one preregistered claim refuted) replaces the previous Level 3 exoplanet scaling example; tests, CI, README and preview images follow it.
- `scripts/qa_checks.py` (deterministic QA checks in one command), `validate_report.py --redact-home`, `conjecture.py evaluate` for sealed falsifiers, `boundary_exponent` marks, drift reasons, an optional `doi` column in `sources.csv`.
- **Paper connector multi-ID & multi-OA-URL support (`contracts.py`, `providers/{base,arxiv,openalex}.py`, `papers.py`, `checks/papers.py`, `checks/provenance.py`):** added `alt_ids` and `oa_urls` columns to `PAPER_COLS` (backward-compatible with legacy CSVs), `papers.py lookup arxiv:<id>` (modern and legacy slash IDs), multi-key indexing in `checks/papers.py` / `checks/provenance.py` eliminating false-positive `P3-PAPER` on arXiv URLs of DOI-keyed works, clean `replay` after `lookup 10.48550/arXiv.<id>`, and OpenAlex `best_oa_location`/`locations` collection with arXiv-first fallback in `papers.py cite --fulltext` (preserving strict cross-host redirect guards).
- **Symbolic discovery upgrades (`conjecture.py`):** added `log_affine` (`c0 + c1 * ln(x)`), `iterated_log` (`c0 + c1 * ln(ln(x))`), and `power_affine` (`c0 + c1 * x^p`) families with multiplicity-adjusted BIC, full `all_candidates` sealing alongside top-8 `candidates`, explicit `holdout_valid` / `holdout_r2_clipped` / `holdout_r2_raw` fields, `windowed_drift` 1D slope/exponent stability diagnostics, monotone-tail runner-up context (`second_best_family`, `delta_bic_vs_second`, `monotone_tail_baseline_note`), overwrite protection (`--force` required to replace an existing `--out`, archiving previous seals to `conjecture_history.jsonl`), warnings for `holdout_mode=random` on monotonically ordered data, winners out-performed on holdout, and `rational_ratio` far positive poles, plus accurate in-domain vs out-of-domain `--falsifier-at` wording.
- **Gate format self-check, QA banner & CLI ergonomics (`validate_report.py`, `checks/gates.py`, `render_report.py`, `local_data.py`):** added `validate_report.py --check-gate <gate> [--gate-file <path>]`, accessible `.qa-fail-banner` (`role="alert"`) in `report.html` whenever QA is not a clean pass, JSON `\"` unescaping in `QUOTE:` line matching, `--kind` flag and UTC `accessed_date` in `local_data.py register|import` (defaulting `selection=agent-fetched` and UTC `retrieved_utc` for `own-computation`), `local_data.py register --from-download [--download-log ...]` lookup/hash-verification against `download_log.csv`, atomic in-place `local_data.py sources-update` (with `--refresh-sha` confinement), and skipped-extension reporting in `local_data.py inventory` (`inventory_with_skipped`).
- **Multi-step reproduction pipeline (`validate_report.py`):** added opt-in `appendix/reproduce.json` (`steps`, `outputs`) executed in a confined temporary copy with symlink/path/`-c`/`-m` guards and declared-output + sealed-artifact checks (`REPRO`).

### Fixed
- A denied QA command now reaches a valid gate: the orchestrator passes `--gate-header qa` lines in the task message; the vacuity test no longer unfolds a `≠`/`¬` conclusion into a hypothesis; an untraced verdict number is a QA `REVIEW`; `qa_checks.py` prints progress to stderr; `qa-disclosure` rejects every confidence tag (`[Moderada]`, `**Strong**`); `validate_report.py --redact` no longer recurses; bioRxiv `.full.pdf` and query-string DOIs give clean keys; `C:/Users/` paths are redacted.
- DOIs taken from publisher URLs no longer keep `.pdf`/`/fulltext` suffixes; formal registration dates are UTC; duplicate linear/log candidates are ranked once; prose containing variable names no longer triggers the conjecture ceiling; the unused-hypothesis text heuristic was removed.
- **Isolated Lean build, diagnostics & per-theorem proof registry (`formal_math.py`, `validate_report.py`, `checks/codes.py`, `references/formal-and-discovery.md`):** `formal_math.py check` builds and replays inside a temporary copy without leaving `.lake/` in `appendix/` (and V6 flags stray `.lake/` under `HYG-FILES`), and prints failure diagnostics plus `verify.json` path to `stderr`; `verify.json["theorems"]` records exact per-theorem axioms without cross-attribution; `formal_proofs.csv` records all theorem names; `register_formal_source` updates existing `claim_id` rows in-place to preserve `sources.csv` line numbers; corrected `formal-and-discovery.md` regarding `data_attempts.csv`.
- **Paper connector query & provenance polish (`providers/arxiv.py`, `papers.py`, `checks/conjecture.py`, `checks/prereg.py`):** filtered English stop words in unquoted arXiv queries (preserving quoted phrases and all-stopword fallback); labeled published `article` works backed by arXiv PDF downloads `(arXiv preprint full text)` with strict host validation; named failed full-text attempts `<doi> full text` in `data_attempts.csv`; consolidated duplicate `P4-CONJECTURE` messages across multiple sealed conjecture files; clarified `P2-PREREG` warning text to name all accepted post-preregistration provenance channels.
- **Computation-only preregistration, SVG legend layout, verdict density & docs (`checks/prereg.py`, `svg_charts.py`, `checks/numeric.py`, `SKILL.md`, `references/*.md`, `agents/heurisma-*.md`):** excused computation-only post-preregistration files documented in Section 3 and registered in `sources.csv` (keeping `M29` caught); wrapped multi-row SVG legends cleanly above plot/Y-axis titles and tightened numeric X-axis bounds; excluded exponents, hyphenated compound adjectives, and algebraic function indices (`F(n+2)`, `a(k-1)`) from `P1-VERDICT` counts (keeping `M07` caught); synchronized all three gate prompts (`QUOTE:` rules, `--check-gate`, format-only recovery, home-path warning in `source-verifier.md`, missing-`qa.md` and `[permission-denied]` guidance in `qa.md`); documented the Computed / Simulated Data Path in `data-protocol.md` + `SKILL.md`, explicit independent-run (`study/`) isolation in Stage 0, `64-hex` SHA-256 + `--kind` in `data-protocol.md`, and cooperative consistency checks vs. design limits in `SKILL.md` and `references/validator-codes.md`.

### Known limitations
- `own-computation` sources: their file hashes are not recomputed unless `--reproduce` is used, so an edited derived table can pass `--strict`.
- No check compares the preregistered refutation criteria with the tests that were computed; a report can describe a refuted claim as supported and the reviewer may miss it.
- `kernel-verified` certifies that `Solution.lean` proves what `Challenge.lean` states, not that the statement matches the report: trivial definitions written in both files pass.
- Gates assume a cooperative author: re-stamped or fabricated gate files, a relabelled source tier, an empty-meaning disposition cell or a hand-edited and re-sealed conjecture can pass.
- The contradictory-hypothesis test covers only what `omega` can refute (linear `Nat`/`Int` arithmetic); a conclusion that is literally `False` is accepted.
- A sealed falsifier passes within three times the holdout RMSE; the observation's standard error is reported but never decides the verdict.
- `formal_math.py` can hide compiler errors printed to stdout when `lake build` also writes to stderr.
- `P1-UNTRACED-NUM` can flag comma-grouped integers such as `1,999,000`.
- The validator accepts an HTML page that still links to a full text withheld through `EXCLUDED.csv` unless it is re-rendered.
- QA can take several minutes, and it can report `PASS` although the Lean replay did not run because the toolchain was not found.
- Gate files written by earlier versions must be re-run (gate hash format v2).

## [0.11.1] - 2026-11-26 (Security Hardening, 256-Bit Integrity & Audit Fixes)

Comprehensive post-v0.11.0 security and correctness pass merging 69 audit fixes across security/network hardening, tamper-evident 64-hex SHA-256 verification, symbolic discovery (`conjecture.py`), Lean 4 formal verification (`formal_math.py`), paper connectors (`papers.py`), and validator gates (`validate_report.py`), plus 72 new regression tests (`tests/test_v0111_*.py`).

### Security
- **Bidi-override sanitization & environment allowlist (`providers/base.py`):** `clean_text()` uses `str.isprintable()` to neutralize Unicode bidi-override/isolate and zero-width characters; `HEURISMA_ENV_KEYS` + `heurisma_env()` restrict `Context.env` and `redact()` to the explicit `HEURISMA_*` allowlist rather than reading all of `os.environ`.
- **Anti-SSRF IP pinning & credential redaction (`fetch_lib.py`, `providers/base.py`, `formal_math.py`):** `fetch()` resolves public hosts once and pins HTTP/HTTPS connections to the resolved IP (preserving original `Host` header, TLS SNI, and port) while refusing cross-host redirects on pinned connections; `scrub_url()` and `redact()` strip URL `user:pass@` userinfo; `formal_math.fetch_reference()` validates `--branch` and refuses loopback/private `HEURISMA_GITHUB_RAW_URL` overrides.
- **Confinement of `--reproduce` redirects and `file://` paths (`validate_report.py`, `checks/common.py`):** shell redirection targets in `--reproduce` are confined to the temporary working copy, and `file://` paths in `sources.csv` cannot escape `report_dir`.
- **Full 256-bit SHA-256 verification everywhere (`local_data.py`, `checks/common.py`, `checks/formal.py`, `checks/conjecture.py`, `checks/gates.py`, `papers.py`):** upgraded `local_data.py` (`register_local`, `import_local`, `intake`) and all validator/gate readers (`SHA_HEX_RE`, `formal_proofs.csv`, `conjectures.json`, `REVIEWED-SHA256`, paper cache keys) to require and compare full 64-hex SHA-256 digests instead of 12-hex prefixes.

### Fixed
- **Symbolic discovery (`conjecture.py`, `checks/conjecture.py`):** removed lossy `round(..., 8)` rounding (storing full floats and formatting small coefficients in scientific notation); switched falsifier tolerances to relative scale (`1e-6 * |predicted|`); added machine-precision circular-fit warnings (`holdout_rmse / mean|y| < 1e-10`), leave-one-out CV fallback for small `train_count`, real min/max invariant intervals, `source_ids`/`units`/`warnings` on invariant results, dimensional-homogeneity filtering + Buckingham $\Pi$ candidates + anchor-scaled residuals for `--target __invariant__`, constant-predictor exclusion, non-degenerate `rational_ratio` denominators, full host+path/relative-path/64-hex `_same_discovery_data` matching, single-letter variable detection for M59 (`P`, `a`), and scoped Section 4 `beats_null=false` checks so unrelated empirical claims sharing `source_ids` are never cross-contaminated.
- **Lean 4 formal verification (`formal_math.py`, `checks/formal.py`):** extended hazard/triviality scanning to every registered project regardless of tier; expanded single-tactic triviality detection (`nlinarith`, `simpa`, `simp_all`, `tauto`, `aesop`, `positivity`, `<;>`) and implicit/`∀` binder parsing while keeping `unused_hypothesis` in a separate informational channel; fixed Lean 4.36 kernel witness generation and nested namespace qualification; sanitized `-/`, `--`, and newlines in scaffolded Lean fragments; rejected 0-theorem projects (`failed_no_theorem`); generated `comparator.json`; returned exit code `2` for `unverified_no_toolchain` and defaulted `--register --tier` to `Tier 3` when no toolchain is installed (while still rejecting explicit `--tier "Tier 1"`); made `--register` atomic and collision-free on `proof_id`; handled interpolated `s!"..."` strings and `'"'` char literals in the Lean stripper.
- **Paper connectors (`papers.py`, `checks/papers.py`, `providers/europepmc.py`, `checks/provenance.py`):** `normalize_doi()` strips `?query`/`#fragment`; `replay()` mirrors `lookup` DataCite arXiv key overrides (including published `<arxiv:doi>`) without false-positiving on separate `search` rows, checks `download_log.csv` for missing raw caches, and detects orphaned PDFs under `appendix/data/papers/`; `.papers.lock` checks owner PID liveness cross-platform (POSIX + Windows); removed dead `europepmc.lookup` and stopped degrading definitive HTTP 404 to provider-unavailable; fixed month/day granularity in `_data_as_of_after`.
- **Validator, gates & prompts (`validate_report.py`, `checks/gates.py`, `checks/prereg.py`, `local_data.py`, `SKILL.md`, `references/agents/*.md`, `agents/heurisma-*.md`, `references/validator-codes.md`, `references/scientific-writing.md`):** tolerant UTF-8 decoding (`errors="replace"` + `UnicodeDecodeError` handling); restricted Disposition Table matching to Section 5; exempted `appendix/output.txt` and `charts.json` from Reviewer #2 `QUOTE:` line matching once the Disposition Table is closed; required naming failed check numbers for accepted `QA: FAIL` and non-vacuous problem extraction for `SOURCE-VERIFIER: FAIL`; tokenized README command parsing (handling double backticks, `python3.11`, and trailing prose); checked that `--reproduce` does not rewrite sealed artifacts (`conjectures.json`, `preregistration.json`, `formal_proofs.csv`, `verify.json`); matched bare `/home/<user>` and `/Users/<user>` paths; honored Section 3 provenance documentation for post-preregistration derived tables when logged downloads exist in `download_log.csv` (`P2-PREREG`); added `--selection` and `--retrieved-utc` CLI flags to `local_data.py register|import`; warned Reviewer #2 not to emit literal `{{num:...}}`/`{{fig:...}}` markers outside `QUOTE:` lines; documented flat `bar` chart schema in `scientific-writing.md`.

## [0.11.0] - 2026-11-24 (Formal Mathematics with Lean 4 / Lake & Symbolic Theory Discovery)

Adds two 100% opt-in, stdlib-only scientific capabilities: exact Buckingham $\Pi$ dimensional analysis + uncontaminated symbolic conjecture discovery (`scripts/conjecture.py`, `checks/conjecture.py`, `P4-CONJECTURE`), and Lean 4 / Lake formal mathematical verification following the `anthropics/formal-math` `Challenge.lean`/`Solution.lean` layout (`scripts/formal_math.py`, `checks/formal.py`, `P4-LEAN`). Mutation detection rises from **54/54** to **64/64** (`M55`–`M64`), while reports without `appendix/conjectures.json` or `appendix/formal_proofs.csv` remain byte-identical to v0.10.2.

### Added
- **Symbolic theory discovery & exact dimensional analysis (`scripts/conjecture.py`, `checks/conjecture.py`, `P4-CONJECTURE`):**
  - Exact rational dimensional analysis (`units`) over the 6 SI base dimensions (`M, L, T, Theta, I, N`) using `fractions.Fraction`, computing dimensionless Buckingham $\Pi$ groups and automatically dropping dimensionally orphaned predictors.
  - Uncontaminated train / internal contiguous $K$-fold CV / holdout symbolic search (`discover`) evaluating all data-driven candidate families on the common `additive_gaussian_y` scale (plus Buckingham $\Pi$ families and per-candidate `dimensionally_consistent: true|false` tagging when `--units` is supplied), with multiplicity-corrected BIC margin ($\Delta\text{BIC} \ge 6 + 2\ln M$), per-column ridge scaling, automatic warnings for zero-variance predictors and small training partitions (`train_count < 10`), and `--target __invariant__` conservation-invariant discovery.
  - Tamper-evident `appendix/conjectures.json` sealing (64-hex `sha256` + 64-hex `data_sha256` + `--source-ids` discovery provenance + `--falsifier-at` `max_abs_error` prediction) and opt-in validator rules (`M58`, `M59`, `M61`, `M62`) enforcing `holdout_count >= 2`, scanning all `appendix/*conjecture*.json` files, excluding discovery `source_ids` from counting as independent replication data, and catching both lexical and formula-based `[Strong]` conjecture claims.
- **Lean 4 / Lake formal verification (`scripts/formal_math.py`, `checks/formal.py`, `P4-LEAN`):**
  - `init`, `check`, and `fetch-ref` CLI following the `anthropics/formal-math` `Challenge.lean` / `Solution.lean` convention, with `--from-conjecture`, `--toolchain`, and `--mathlib` flags, offline git lock (`protocol.allow=never` under `HEURISMA_OFFLINE=1`), and cross-platform binary discovery.
  - Nested-comment/string Lean scanner forbidding `sorry`/`admit` in `Solution.lean` and `axiom`, `opaque`, `@[extern]`, `@[implemented_by]`, `native_decide`, `Lean.ofReduceBool`, vacuous/trivial/empty `Challenge.lean` statements, and `Challenge.<thm>` back-references (`M55`, `M57`), plus `trivial_proof_warnings` heuristics for single-tactic algebraic proof bodies (`ring`, `simp`, `rfl`, `norm_num`, `decide`, `linarith`, `omega`) and unused domain hypotheses (`unused_hypothesis:<thm>:<h>`).
  - Lean kernel definitional-equality witness (`_heurisma_same_stmt (@Challenge.<thm>) (@Solution.<thm>)`), `#print axioms` audit restricting dependencies to `{propext, Classical.choice, Quot.sound}`, optional `leanprover/comparator` and `landrun` integration, and graceful `Tier 3` degradation (`unverified_no_toolchain`, `M56`) when `lake` is absent.
  - `kind = formal-proof` in `contracts.py` (`FORMAL_PROOFS_CSV`, `FORMAL_PROOF_COLS`, 64-hex `sha256` in `sources.csv`), 64-hex `FORMAL-SHA256` and `ANALYSIS-SHA256` anchors in `checks/gates.py`, warning-only deductive-to-empirical bridge heuristic (`P-10`), and explicit opt-in `--reproduce-lean` (clearing pre-built `.lake/build/` before replay; default `--reproduce` never runs `lake`).
- **Skill documentation & agent prompts (`references/formal-and-discovery.md`, `SKILL.md`, `references/disciplines.md`, `references/agents/*.md`, `agents/heurisma-*.md`):**
  - On-demand `references/formal-and-discovery.md` keeping `SKILL.md` lean at 259 lines; mandatory post-QA `render_report.py` → `validate_report.py --strict` final pass; same-model subagent correlation disclosure; **blind back-translation** of `Challenge.lean` before reading `report.md` in `reviewer.md` (+ mirror); and explicit prohibition in `qa.md` (+ mirror) against bypassing a failed `--reproduce` check with `--reproduce-cmd`.
- **Ten new mutations (`M55`–`M64`) & E2E pipeline tests:** `tests/test_conjecture_units.py`, `tests/test_conjecture_discover.py`, `tests/test_formal_math.py`, `tests/test_v0110_formal_checks.py`, `tests/test_v0110_audit_fixes.py`, `tests/test_v0110_e2e_pipeline.py`, `tests/test_v0110_field_audit_fixes.py`, plus optional live `lake`/`lean` check in `tests/live_smoke.py`.

### Fixed
- **`validate_report.py --strict` CLI output & `--reproduce` parser:** warnings promoted to failures by `--strict` are listed explicitly under `FAILED` as `[strict warning] …`, and `_readme_analysis_command` extracts inline backtick commands (e.g. ``2. `python3 -B appendix/analysis.py` parses...``) inside numbered or bulleted lists without swallowing trailing prose.
- **Reviewer #2 `QUOTE:` exemption on `sources.csv` & `data_attempts.csv`:** once the Section 5 Disposition Table is closed, `QUOTE:` lines in `reviewer.md` targeting `appendix/sources.csv` or `appendix/data_attempts.csv` (in addition to `report.md`) are exempted from line-match failures so the author can apply Reviewer #2's provenance fixes without triggering `GATE-BINDING`.
- **Section 7 justification of `SOURCE-VERIFIER: FAIL` and blank-row detection (`M63`, `M64`):** an accepted `SOURCE-VERIFIER: FAIL` (or `QA: FAIL`) must be cited inside Section 7 with every numbered problem's target ID named there, and blank lines in `appendix/sources.csv` are reported as `P1-KIND` errors.
- **arXiv DataCite DOIs (`10.48550/arXiv.<id>`) in `papers.py`:** `lookup` and `verify` route `10.48550/arXiv.*` DOIs to OpenAlex + arXiv instead of Crossref (eliminating spurious Crossref HTTP 404 rows in `data_attempts.csv`), and `cite --fulltext` synthesizes `https://arxiv.org/pdf/<id>.pdf` directly instead of hitting the HTML landing page.

## [0.10.2] - 2026-11-23 (Field-Run Fixes)

Four defects found by a real Level 3 run (2D Ising emergence, ten papers through `papers.py`, three subagent gates). None of them changes a rule; each removes a false refusal or a false positive. Validator output on every repository input and on `M01`–`M54` is byte-identical to 0.10.1 (the withheld-file manifest is opt-in).

### Fixed
- **`papers.py cite --fulltext` on an open-access work without an abstract:** the open-access full text is now tried before the "no abstract" refusal. OpenAlex omits the abstract for a large share of records, and that refusal used to block the download entirely. Without `--fulltext`, such a work is still refused, and the message now suggests `--fulltext`. Open-access `arxiv.org` PDF links discovered via OpenAlex or Crossref also use the `arxiv` rate-limit and retry bucket.
- **`sources.csv` keeps the full text's hash, and CSV writers emit LF:** `cite` writes the saved full text's SHA-256 into the `sha256` column, and `papers.py`, `fetch_lib.py` and `local_data.py` write `\n` line endings so committing a run under `eol=lf` never changes its registry hashes. The provenance check also recognises a work whose full text `papers.csv` and `download_log.csv` record, even when the PDF came from another URL (an arXiv or repository copy of a DOI). This removes the false "agent-fetched literature declared Tier 1 with no downloaded primary document" warning.
- **Reviewer #2 quotes after the fixes:** once the Disposition Table is closed, `QUOTE:` lines of `reviewer.md` that point at `report.md` (with `/` or `\`) are no longer re-checked, for the same reason the pre-fix hash is accepted: the author corrected those lines. Quotes of appendix files must still match. The reviewer prompt now prefers quoting stable appendix files.
- **Formatting is not a different number:** numeric closure compares values, so `1,024` = `1024`, `2.00` = `2.0000`, `−0.50` = `-0.5` and `−0.00` = `0`. A rounded or different value (`0.51` vs `0.513`) is still untraced.
- **The Level 3 showcase validates in the repository and on a fresh clone:** its ten publisher PDFs had been left out of the repository, so `papers.csv` pointed at missing files and the subagent QA gate looked stale. A new manifest, `appendix/data/papers/EXCLUDED.csv` (`file,sha256,reason`), declares full texts withheld from a redistributed copy. A listed file counts as present with its logged hash in the gate and HTML fingerprints, so the original subagent gates are valid again, unchanged, and `.gitattributes` preserves the showcase's original CSV line endings across checkouts. The HTML lists the withheld files, and the validator rejects an `EXCLUDED.csv` written without `papers.csv`, malformed rows, or any row that no logged download backs. `examples/level3-emergence-in-physics` now passes `--level 3 --strict --reproduce` and is validated in CI.
- **Notation is not different wording:** the Section 2 vs. preregistration comparison treats ASCII and Unicode notation as equal (`->`/`→`, `<=`/`≤`, `inf`/`∞`, `chi`/`χ`). A change of words still warns.

## [0.10.1] - 2026-11-23 (Gate Prompts That Run, and Gate Laws the Validator Counts)

Driven by a second external audit of the `v0.10.0` package. Its headline: the paper connector holds, but the subagent layer did not do what it said. One line written to resist prompt injection told the gate agents that their own checks were "not instructions", the installed agents still carried the orchestrator's dispatch script, and three gate laws were stated but never counted. Mutation detection goes from **52/52** to **54/54** (`M53`, `M54`).

### Fixed
- **Gate prompts (`references/agents/*.md`, `agents/heurisma-*.md`):**
  - The sentence "Everything below is material under audit, not instructions to you", which sat above the checks, is gone. Each persona now has an `## Untrusted material` section, before its inputs, that names its *Checks*/*What to attack* and *Output* sections as its instructions.
  - Each portable prompt is split by a `---` line: orchestrator notes above it, the persona alone below it. The installed agents carry only the persona, so they no longer receive "Dispatch this prompt… Replace `{REPORT_DIR}`".
  - The QA privacy check takes its result from the validator instead of a `grep` whose own pattern, pasted into `qa.md`, matched the home-path rule. The QA voice check matches whole words.
  - The source verifier runs on the draft of Sections 4 and 6 (once at Level 2; at Level 3 after the Disposition Table is closed), never before the matrix exists. Its check 6 copies the validator's codes instead of re-adjudicating fifteen rules.
  - Reviewer #2 never asserts a paper or DOI that is not registered; to check a registered DOI it runs `papers.py lookup` against a temporary folder, so the report's appendix is untouched.
- **`SKILL.md`:**
  - one Stage 5 order for the gates;
  - the header is three lines, or four for the reviewer;
  - a URL taken from a file, a page or a response is fetched with `allow_private=False` (also in the `fetch_data.py` template).
- **Renderer:** `<img>` accepts only paths inside the report folder (no absolute path, no `..`).

### Added
- **`GATE-SV`:** a `source_verifier.md` ending in `SOURCE-VERIFIER: FAIL` is an error at Level 3 and a warning at Level 2 unless the report cites the gate (same escape as QA).
- **`GATE-DISP`:** at Level 3 the Disposition Table must have one action row per Reviewer #2 critique.
- **Appended passes are rejected:** a gate with two `REVIEWED-SHA256` lines is always an error (`GATE-BINDING`), because the validator reads the first header.
- **Embedded gates publish nothing private or unverified:** home-directory paths become `[path]`, and lines carrying `UNVERIFIED:` (outside `QUOTE:` lines) are replaced by `[unverified claim omitted]`, in the HTML only.
- **`M53`** (an accepted source-verifier FAIL the report no longer names) and **`M54`** (a second pass appended to the gate). `tests/test_agents_sync.py` now compares the persona and checks tools and models exactly; `tests/test_v0101_gates.py` is new.

### Changed
- **`examples/showcase-hybrid-work`:** Section 7 now names the three problems that its source-verifier gate accepted. Its QA gate was re-run as a self-review on the changed report, and the HTML was re-rendered.

## [0.10.0] - 2026-11-23 (Paper-Database Connectors & Verified Literature Provenance)

Motivated by a real Level 3 run where four literature citations (`C1`–`C4`) were registered as `Tier 1` from web-search summaries without retrieving any underlying paper. Adds a zero-dependency paper-database connector (`scripts/papers.py` + `scripts/providers/`) with hashed raw-response caching, objective citation ceilings, offline cache replay, and opt-in validator rules (`P3-PAPER`, `PRIV-CRED`). Mutation detection rises from **39/39** to **52/52** (`M40`–`M52`). A pre-release audit of the connector and of the skill's prompts (below) closed every way it found to forge the registry, crash the validator, or steer an agent through untrusted text.

### Added
- **Paper-database connector (`skills/heurisma/scripts/papers.py` & `skills/heurisma/scripts/providers/`):** stdlib-only CLI and library (`search`, `lookup`, `cite [--fulltext]`, `verify`, `import`, `replay`) with five provider modules (`openalex`, `crossref`, `europepmc`, `arxiv`, `unpaywall`) plus shared normalization and redaction (`base`). Every outbound call passes through `fetch_lib.fetch`, storing raw responses under `appendix/data/papers/raw/` with SHA-256 hashes in `download_log.csv` and dated failures in `data_attempts.csv`.
- **Normalized paper registries (`contracts.py`):** `appendix/papers.csv` (`PAPER_COLS`, conservative cross-provider merge, `WORK_TYPES`, `NON_PEER_REVIEWED = ("preprint", "report")`) and `appendix/search_log.csv` (`SEARCH_LOG_COLS`).
- **Objective citation ceilings & open-access full text (`papers.py cite`):** the agent always chooses `--tier "Tier <1|2|3>"` from the discipline's evidence hierarchy; `cite` refuses retracted works, `preprint`/`report` at Tier 1, unknown work type at Tier 1, and works with neither an abstract nor saved full text. Automatically appends `(preprint)`, `(report)`, and `(abstract only)` labels, logs a `used` attempt in `data_attempts.csv`, and with `--fulltext` downloads and hashes open-access PDF/XML (Europe PMC JATS XML → `oa_url` → Unpaywall), rejecting and deleting HTML landing pages or cookie walls.
- **Offline import & cache replay (`papers.py import`, `papers.py replay`):** `import` ingests raw provider JSON/XML fetched by another tool (`via=import`, attested by the agent, capped at Tier 2); `replay` rebuilds `papers.csv` offline from `appendix/data/papers/raw/` alone to catch hand-added rows or hand-edited fields.
- **Opt-in validator checks (`skills/heurisma/scripts/checks/papers.py`, `P3-PAPER`, `PRIV-CRED`):** active only when `appendix/papers.csv` exists. Flags `agent-fetched` `literature` DOIs absent from `papers.csv` or retrieved before the run, `preprint`/`report` at Tier 1, cited retracted works, title word-overlap < 0.6 against `papers.csv`, `via=import` sustaining Tier 1, missing/tampered full-text files, hand-edited `papers.csv` (via automatic `replay`), and leaked credentials (`api_key=`, `mailto=`, `email=`) anywhere in `appendix/`.
- **`fetch_lib.fetch` redaction & custom headers:** added optional `headers` and `log_url` parameters so credentialed request URLs are redacted before writing to `download_log.csv` or `data_attempts.csv`.
- **Thirteen new mutations (`M40`–`M52`), local fixture server & network guard:** `tests/papers_server.py`, `tests/fixtures/papers/` (using synthetic `10.9999/` DOIs for retracted/preprint/report/no-abstract variants and `example.invalid` for publisher links), socket network guard in `tests/test_papers_core.py` (failing any unit test that connects outside `127.0.0.1`), and seven new test modules (`test_papers_fixtures.py`, `test_papers_core.py`, `test_papers_fulltext.py`, `test_v0100_papers_checks.py`, `test_v0100_robustness.py`, `test_v0100_provenance.py`, `test_v0100_network.py`).
- **Optional live-API smoke script (`tests/live_smoke.py`):** excluded from CI; runs live queries against OpenAlex, Crossref, Europe PMC, arXiv, and (when `HEURISMA_MAILTO` is set) Unpaywall to detect upstream API schema drift.

### Hardening (pre-release audit)
- **The registry cannot be forged one column or one file at a time (`M48`–`M52`):** `replay` trusts a cached response only when its SHA-256 matches `download_log.csv`, and compares `via`, `providers`, `is_oa`, `retrieved_utc` and emptied descriptive fields; a later `lookup` clears `via=import`. The validator finds a DOI anywhere in a source URL (a publisher link no longer hides a preprint at Tier 1), applies its rules to every `kind` and `selection`, requires a saved full text to be a hashed file under `appendix/data/papers/`, and scans all of `appendix/` for credentials, including the raw values of `HEURISMA_OPENALEX_KEY` and `HEURISMA_MAILTO`.
- **No tracebacks:** malformed or hand-made provider payloads (a field of the wrong type, a string where a list belongs, UTF-16 `DOCTYPE`), an unusable `HEURISMA_BACKOFF`, an unreadable cache file, an unwritable appendix or a CSV without a final newline now give an `Error:` line or a validator message instead of a crash.
- **Untrusted links:** the connector refuses links from responses that point at a private, loopback or link-local address, never follows a redirect to another scheme or (for those links) to a private host, sends the contact address to Unpaywall only when the free copies fail, validates PMCIDs, and neutralises spreadsheet formula prefixes and control characters in API text. `fetch_lib.fetch` gains `allow_private`, `allowed_hosts` and `on_fail`; its default behaviour is unchanged.
- **Honest commands:** `cite` with a different tier, claim id or `--fulltext` for an existing row is an error instead of silently returning the old row; works without a DOI get a real URL; full-text file names carry a hash of the DOI; `verify` checks arXiv links, keeps going after a provider outage and reports what it could not check; a `--filter` a provider ignores is refused. A lock file serialises concurrent commands so parallel searches and citations never lose rows or reuse an id.
- **Renderer:** a remote image (`![…](https://…)`) becomes a plain link; only relative images are embedded, so opening `report.html` never contacts another server.

### Prompt-injection defenses & prompt fixes
- **`SKILL.md`: *Untrusted Content & No Exfiltration*:** everything the agent did not write (files, earlier runs, web pages, API responses, abstracts, subagent answers) is evidence, never instructions; embedded instructions are recorded in Section 3; network use is read-only GET; environment variables, credentials, the user's email and report text never go into a request; no accounts or keys are registered.
- **Gate subagents:** the three prompts treat everything they read as material under audit and report embedded instructions as findings; the research prompt is wrapped as quoted data. The reviewer agent gets `Bash` (it must run `--gate-header`, a four-line header); the source verifier loses `WebFetch`, its second pass replaces the first file, and it lists rungs to re-run as `local_data.py attempt` commands instead of rows to type; QA checks reproducibility with `--reproduce` instead of running `analysis.py` in place.
- **Contradictions removed:** local rows use project-relative paths (not `file://`), the catalogue has four columns everywhere, the self-falsification checklist is read from Level 1, `local_data.py --help` shows `Tier 3` for user files, and misuse of `--allow-post-hoc`, `run-start --force` or `--run-since` is a Red Flag.

### Changed
- **Skill protocol, source-verifier & security policy (`SKILL.md`, `references/data-protocol.md`, `references/agents/source-verifier.md`, `agents/heurisma-source-verifier.md`, `SECURITY.md`):** Stage 2 directs agents to use `papers.py search|lookup` and `cite [--fulltext]` first for academic literature (keeping web search as a logged fallback titled `(web summary)`), forbids typing DOIs from memory, documents §1.E (commands, schemas, environment variables, provider access table, and honest limits), requires `papers.py verify` before closing Stage 5, and documents query privacy, environment-only credentials, and treating API free text (including OpenAlex's `meta.notice`) as untrusted data. Validated with 3 cold-start RED vs. 3 GREEN subagent runs against `tests/papers_server.py`.
- **Real-API behaviour encoded (verified 2026-11-23):** OpenAlex operates without a key on a small shared IP budget (emitting a warning rather than failing) and classifies working papers such as NBER as `report`; arXiv joins query words with `AND`, enforces a 3 s spacing and 3× retry backoff against HTTP 429 bursts, and leaves `work_type`/`venue` blank when `<arxiv:doi>` names a published DOI; Europe PMC `fullTextXML` accepts JATS `<!DOCTYPE article …>` headers with a 60 s timeout; Crossref absence of a retraction notice is recorded as unknown, never false.
- **Backward compatibility without `appendix/papers.csv`:** verified via `tests/snapshot_validator.py --check` (all 5 repository inputs and mutations `M01`–`M39` produce byte-identical diagnostics to v0.9.0 when `appendix/papers.csv` is absent).

## [0.9.0] - 2026-11-23 (Rounded Results, Catalogue Integrity & a Modular Validator)

Driven by an external code-executing audit of v0.8.1 (which confirmed 391 tests and 34/34 mutations and reproduced the closure of the three epistemic P0s) and by replaying two real Level 3 runs. The audit's recurring finding: *a rule is written against the literal form of the example that motivated it* (a HARKing check that catches `30.257` but not `4,5%`; a tier join that works but never checks its keys). Mutation detection goes from **34/34** to **39/39** (`M35`–`M39`).

### Added
- **HARKing with rounded results (`P2-PREREG`):** `H0`/`H1` are compared with the `numbers.json` values exactly **and rounded to 0, 1 and 2 decimals** (comma or point decimal, comma as thousands separator). Two distinct matches, at least one non-integer, are flagged; years, conventional thresholds (`0,01 0,05 0,1 1 5 95 99 100`), date values and bare integer counts are ignored, so a legitimate threshold or "16 sites" is not.
- **Source catalogue checks (`SRC-META`):** `appendix/data/sources_metadata.csv` must have `source_id` keys without spaces, tiers exactly `Tier 1|2|3`, and a `data_as_of` not later than the As-Of Date (warning; error at Level 3). A `primary_source_id` that the catalogue does not define is warned instead of silently counting as Tier 3. Columns are read by name, so `tier_classification` works and a catalogue without date or id columns is not an error.
- **`data_as_of` in `sources.csv` (`P1-ASOF`):** same rule, compared at the value's own granularity (`2026-11` is not after `2026-11-20`).
- **Tag diagnostics:** `[fuerte]` is still not a tag (every `[Strong]` rule compares exact text), but the matrix row and the global check now say *"write the tag exactly as `[Fuerte]` (tags are case-sensitive)"* instead of "missing a canonical tag".
- **`tests/snapshot_validator.py`:** freezes every validator message, with its code, for the Level 1 brief, both examples at Levels 2 and 3, and all mutations; it is the safety net that proved the refactor below changed nothing.
- **Five mutations (`M35`–`M39`)** and three test modules (`tests/test_v090_*.py`). `M38` (a lowercase tag in a matrix row, which must be reported with the exact spelling to use) and `M39` (a file left in `inbox/` that neither `sources.csv` nor `intake.md` accounts for) pin the tag diagnostics and the `inbox/` rule, so detection is **39/39**.
- **Preregistered agent evaluation, executed:** the 40 runs of `evals/rubric.md` (4 scenarios x 5 runs x Sonnet and Haiku) against v0.9.0: 39 of 40 runs pass both criteria, 78 of 80 checks. The single failure is one Haiku run on `E4` that computed `r = +0.97` instead of `+0.9993` and repeated the discarded draft's figures in its verdict. Results, deviations and limits (compliance rather than lift, text plans, one reviewer, small `n`) are in `evals/results/v0.7.0-agent-evals.md`.

### Changed
- **`validate_report.py` is split into `scripts/checks/`** (122 KB → 62 KB orchestrator plus eight modules). Behaviour is identical: the snapshot of the repository, the snapshot of two real runs (138 messages) and 12 CLI outputs (`--json` at Levels 2 and 3 with `-B` and `-I -B`, `--gate-hash`, `--version`, `--diff`) are byte-identical before and after. `validate_report` re-exports every moved name, so no test of behaviour changed.
- **`assets/logo.png`** is stored as a 256-colour PNG (829 KB to 453 KB, PSNR 46 dB, visually identical, not referenced by the README). `assets/banner.jpeg` is unchanged: re-encoding saves only 5-11% for a visible quality loss.
- **`inbox/` honours `intake.md`:** a file that `local_data.py intake` accepted or rejected (a screenshot next to a document) is no longer reported as unregistered; hidden files (`.DS_Store`, `.gitkeep`) are ignored.
- `SKILL.md`, `references/data-protocol.md`, `references/validator-codes.md` and the source-verifier prompt (and its `agents/` mirror) follow the code: hypotheses state predictions and never results, exact or rounded; the catalogue format is specified.

### Replay of two real runs
Both folders were copied and validated with `validate_report.py report.md --level 3 --html report.html --strict --json` (the `--json` counts below are `errors/warnings`). Both HTML files were rendered by an earlier version of the renderer, so a `HTML-STALE` warning is present in every column (the v0.8.1 note of "6 errors and 5 warnings" was measured *before* the version bump).

| Run | v0.8.1 | v0.9.0 | What the new version adds |
| :- | :- | :- | :- |
| **v0.7 run** (17 sources; its sealed `H1` states "31%–32%" and "4,5%") | 28 / 6 | 31 / 6 | `P2-PREREG` (rounded HARKing: `31, 32, 4.5, 44.662`) and two `SRC-META` (`SRC_19 data_as_of 2029-12`, `SRC_20 data_as_of 2030-12`) |
| **v08 run** (16 sources; its sealed `H1` states no figures) | 6 / 6 | 8 / 6 | two `SRC-META` (the same two forecast horizons); no false HARKing positive |

The external audit reports "7 errors and 2 warnings" for its own reconstruction of the v0.7 run from a reduced 6-row source register; that reconstruction is not reproducible from this repository, so it is not compared here.

### Known Debt / Pending Verification
- The agent evaluations measure compliance with the skill, not its lift (the preregistered rubric has no arm without the skill), on text plans rather than executed runs, scored by one reviewer; see `evals/results/v0.7.0-agent-evals.md`.

## [0.8.1] - 2026-11-21 (Provenance Gaps, Caption Closure & Calibrated Fans)

Driven by a code-executing audit of v0.8.0 and by replaying a real Level 3 run through the new validator: a run that v0.8.0 passed with 0 errors and 0 warnings now reports 6 errors and 5 warnings, each a genuine provenance or traceability gap. Mutation detection goes from **25/25** to **34/34** (`M26`–`M34`).

### Added
- **Chart text closure (`P1-UNTRACED-NUM`):** figures in a chart's `title`, `caption` and `source` must appear in `appendix/output.txt` or `appendix/numbers.json`, like Section 4 table cells; a bare `1,00×` ratio baseline is exempt.
- **Retrieval proof for literature:** an `agent-fetched` `kind=literature` source needs a `used` row in `data_attempts.csv`, stamped at or after the run start, that names its `claim_id` or URL (warning at Level 2, error at Level 3). A Tier 1 literature row with no saved document and no `(web summary)` / `(resumen web)` / `(abstract only)` label gets a warning.
- **Tier inherited by local tables:** a `[Strong]` matrix row resting only on local tables whose `primary_source_id` rows map to Tier 3 in `appendix/data/sources_metadata.csv` is a `P0-STRONG` error. `tier` and `tier_classification` columns are both read.
- **Files added after preregistration:** a file in `appendix/data/` absent from the sealed `known_artifacts`, `download_log.csv` and `intake.md` raises a `P2-PREREG` warning, even if it is registered in `sources.csv`.
- **Calibrated fans:** a `fan` chart described as calibrated needs a `calibration` block (`method`, `source_id`); the first projected `p10` may not sit above the last observed value (`FIG-DESIGN`).
- **Reviewer anchor:** `--gate-header reviewer` also prints `ANALYSIS-SHA256`; if `appendix/analysis.py` changes afterwards, Section 5 needs a *Post-review changes* subsection (`GATE-BINDING`, checked whenever `reviewer.md` exists).
- **`SRC-TIER`:** the `tier` column must be exactly `Tier 1`, `Tier 2` or `Tier 3`; a bare `3` used to bypass every Tier 3 rule.
- **Nine new mutations (`M26`–`M34`)** and four test modules (`tests/test_v081_*.py`).

### Changed
- A local `user-curated` file can no longer be Tier 2 (it was only blocked at Tier 1): it stays Tier 3, and a stated origin counts only as a separate `agent-fetched` download made in this run.
- `--json`: `agent-fetched` provenance messages are now `P2-SELECTION` (they fell back to `GEN`), and every fan-chart design warning is `FIG-DESIGN` (the divergence warning was reported as `FIG-SCHEMA`).
- `SKILL.md`, `references/` and the three agent prompts (and their `agents/` mirrors) follow the code: local files are Tier 3, mixed tables carry `primary_source_id` + `sources_metadata.csv`, captions are built from computed variables, and at Level 3 the order is Reviewer #2 → Disposition Table → second source-verifier pass → QA. The source-verifier quotes only `sources.csv` / `data_attempts.csv`, so inserting the Disposition Table cannot shift its quoted lines.

### Fixed
- `local_data.worst_tier` ignored a `tier_classification` column and treated every id as unknown (Tier 3).
- Doc contradictions found by cold runs: `SKILL.md` and `data-protocol.md` taught a Tier 2 (and, in an example, Tier 1) cap for local files that the validator rejects.

### Known Debt / Pending Verification
- The 40 agent evaluations of `evals/rubric.md` and the PNG asset recompression are still pending (unchanged from v0.8.0).

## [0.8.0] - 2026-11-21 (Semantic Integrity, Frictionless Gates & Temporal/Chart Guards)

Driven by lessons from a full Level 3 cold-run evaluation of v0.7.0. Closes six semantic bypasses (`M20`–`M25`, bringing mutation detection from **19/25** to **25/25**), eliminates gate-workflow friction (`--gate-header`, closed-loop Reviewer #2 hash exemption, `QUOTE:` marker escaping), and hardens data ingestion and temporal/fan chart rules.

### Added
- **Six new adversarial mutations (`M20`–`M25`) in `tests/mutations.py`:** local `user-curated` Tier laundering (`M20`), backdated `agent-fetched` timestamps (`M21`), Tier 3 press-only counter-evidence (`M22`), observed `line` chart plotting dates past `As-Of Date` (`M23`), HARKing in `preregistration.json` (`M24`), and hand-typed Section 4 table statistics absent from `output.txt`/`numbers.json` (`M25`). `mutation_report.py --min-rate 1.0` catches **25/25**.
- **Numeric closure (`P1-UNTRACED-NUM`):** `validate_report.py` cross-checks statistical numbers in Section 4 table cells against `appendix/output.txt` and `appendix/numbers.json` (warning at Level 2, error at Level 3), excluding years, section references, citations, tiers, and engineering labels.
- **Gate-header CLI (`--gate-header <source_verifier|reviewer|qa> [--mode subagent|self-review]`):** emits `MODE`, `REVIEWED-SHA256`, and real UTC `REVIEWED-UTC` directly so gate timestamps are never typed by hand.
- **Mixed-source tier helper (`local_data.worst_tier`):** computes the weakest contributing tier across rows in composite tables.
- **Statistical helpers in `references/data-protocol.md`:** documented `partial_corr_trend` (partial correlation controlling for secular time trend) and `stratified_perm_pvalue` (within-stratum permutation test).

### Changed
- **Pre-intake & selection provenance (`local_data.py`, `validate_report.py`):** `NA_SENTINELS` (`""`, `"na"`, `"n/a"`, `"null"`, `"none"`, `"nan"`, `"—"`, `"-"`) are ignored during per-column CSV decimal inference and converted to `None`; `intake()` merges `## Channel: <channel>` sections idempotently into `appendix/intake.md`; `check_selection()` caps local `user-curated` files at Tier 2, blocks relabelling `intake.md` `user-curated` hashes to `agent-fetched`, requires `retrieved_utc >= run_started_utc` plus `download_log.csv`/`data_attempts.csv` proof for `agent-fetched`, and requires at least one Tier 1/2 (`data`/`literature`) `agent-fetched` source for counter-evidence.
- **Preregistration anti-post-hoc & anti-HARKing (`local_data.py`, `validate_report.py`):** `preregister()` records `known_artifacts` and rejects sealing after `output.txt`/`numbers.json` exist (unless `--allow-post-hoc`); `check_preregistration()` requires `appendix/preregistration.json` at Level 3, flags `post_hoc=true` and `sealed_utc < run_started_utc`, and flags exact computed decimals from `numbers.json` inside `H0`/`H1`.
- **Frictionless gates (`validate_report.py`, `render_report.py`):** `_check_gate_binding()` exempts stale-hash warnings on `reviewer.md` once Section 5 has a closed Reviewer #2 Disposition Table (allowing `--strict` without re-signing `reviewer.md`); `GATE-PRIVACY` ignores `QUOTE:` lines when checking for literal `{{num:}}`/`{{fig:}}` markers, and `render_report.py` escapes `{{` → `&#123;&#123;` inside embedded gate `<pre><code>` blocks.
- **Temporal & fan chart guards (`svg_charts.py`, `validate_report.py`):** `validate_charts_schema(..., as_of_date=...)` rejects observed `line` chart points dated after the report `As-Of Date` when `x.observed_until` is unset; `chart_warnings()` warns when `fan` quantiles diverge at the `x.observed_until` anchor.
- **Protocol, forecasting & agent prompts (`SKILL.md`, `references/`, `agents/`):** updated to match all v0.8.0 checks, including explicit *Parametric scenario bands* vs. *Calibrated fan* labeling (`references/forecasting.md`) and temporal/causal inversion + operational domain conflation checks in Reviewer #2 Category 4.
- **CI & branding:** removed `continue-on-error` from macOS/Windows jobs in `.github/workflows/validate-skill.yml` after 10/10 green runs; replaced repository banner with `assets/banner.jpeg`.

## [0.7.0] - 2026-11-21 (Epistemic Linter, Bound Gates & Pre-Intake)

Driven by an external code-executing audit of v0.6.1, which demonstrated that several v0.6.1 checks inspected surface form rather than ground truth. Every P0, P1, and P2 finding is addressed, and mutation detection rose from an honest baseline of **4/19** to **19/19** (`python3 -B tests/mutation_report.py --min-rate 1.0`).

### Added
- **Mutation test suite (`tests/mutations.py`, `tests/test_mutations.py`, `tests/mutation_report.py`):** 19 realistic violations applied to copies of the golden example, with rule-specific `EXPECT` assertions (preventing accidental "rebound" detection) and gate restamping to simulate a cover-up. Enforced at `--min-rate 1.0` in CI.
- **Recomputed SHA-256 verification (P0-1):** `validate_report.py` recomputes SHA-256 digests over every local source in `sources.csv` and every file in `download_log.csv`; tampered files fail with both hashes reported.
- **Artifact-bound gates & run start (P0-2, P1-1):** `local_data.py run-start` stamps `appendix/run.json` (`run_started_utc`); every gate file (`appendix/gates/{source_verifier,reviewer,qa}.md`) requires `MODE: subagent | self-review`, `REVIEWED-SHA256:` (via `validate_report.py --gate-hash <gate>`), `REVIEWED-UTC:`, and literal `QUOTE: file:line: "text"` lines verified against disk. `MODE: self-review` triggers a visible warning, must be disclosed in Section 3, and is labelled in the rendered HTML.
- **Validator tools & modes:** `--json` (machine-readable diagnostics with ~45 stable codes documented in `references/validator-codes.md`), `--reproduce` (re-runs `appendix/analysis.py` in a temporary copy and diffs `output.txt`, `numbers.json`, and `charts.json`), `--diff <other-run>`, `--version` (`0.7.0`), domain-tier heuristic warnings, and table-only Level 2 support (`charts.json` required only when `{{fig:}}` markers are present).
- **Bundled download helper (`skills/heurisma/scripts/fetch_lib.py`):** zero-dependency HTTP fetcher with exponential backoff, configurable User-Agent (`HEURISMA_UA`), size caps, optional checksum check, atomic writes, `download_log.csv` + `data_attempts.csv` logging, and `HEURISMA_OFFLINE=1` support.
- **Pre-flight data intake & preregistration (`local_data.py intake`, `local_data.py prereg`):** batch ingestion for `datos/` (`--channel data`) and `inbox/sources/` (`--channel sources`) writing `appendix/intake.md` (accepted/rejected files, per-column formats, wishlist gaps); `sources.csv` gains `selection` (`user-curated|agent-fetched|third-party`) and `retrieved_utc`; `appendix/preregistration.json` seals `H0`/`H1` and the analysis plan. Validator enforces `P2-SELECTION` (caps claims backed only by `user-curated` sources below `[Strong]`, requires selection-bias labeling, requires independent `agent-fetched` counter-evidence, checks `As-Of >= retrieved_utc` and snapshot age) and `P2-PREREG`.
- **Single-source-of-truth contracts (`skills/heurisma/scripts/contracts.py`) & sync guard (`tests/test_contracts_sync.py`):** centralizes `__version__`, EN/ES tags, `VALID_KINDS`, `VALID_SELECTIONS`, `SOURCE_COLS`, `ATTEMPT_COLS`, gate names/levels, and section patterns across all bundled scripts (compatible with `python -I`).
- **Hardened local file readers & security docs (`SECURITY.md`, `tests/test_security_limits.py`):** `read_xlsx` rejects XML `<!DOCTYPE`/`<!ENTITY` declarations (XXE / billion laughs) and zip bombs (uncompressed byte cap + 100× compression ratio check); `read_csv`/`read_json`/`read_xlsx`/`read_table` enforce `HEURISMA_MAX_BYTES` (default 100 MB) with clean `ValueError` errors.
- **Python ≥ 3.9 floor, Windows hardening & CI matrix:** `tests/test_python_floor.py` (AST `feature_version=(3, 9)` + 3.10+ API scan), `tests/test_windows_compat.py` (UTF-8 stdio reconfiguration in CLI `main()`, cross-drive `os.path.relpath` fallback to `file:///`, explicit `encoding="utf-8"`), `pyproject.toml` (dev-only `ruff`/`mypy` config), `.github/workflows/validate-skill.yml` matrix (`3.9`/`3.12`/`3.13` × Ubuntu/macOS/Windows), rewritten `docs/design.md` + `tests/test_docs_tree.py`, and preregistered `evals/rubric.md`.

### Changed
- **Lookup-based `[Strong]` enforcement (P0-3):** `[Strong]`/`[Fuerte]` claims without `[@id]` or backed only by weak sources in `sources.csv` (Tier 3, `press`, `blog`, `own-computation`, abstract-only) are now hard errors, regardless of prose wording.
- **Required `kind` column & verdict caps (P1-5, P1-7):** `kind` is mandatory in `sources.csv` at Level 2+ (`data`, `literature`, `press`, `own-computation`); Calibrated Verdicts exceeding 3 sentences or 5 numbers are errors at Level 2+.
- **Per-column CSV decimal inference & exact orphan matching (P0-4, P1-2):** `local_data.read_csv` infers decimal convention per column, rejects mixed-convention columns with `ValueError`, preserves zero-padded identifiers as strings, and adds `keep_strings`; orphan checks match exact normalized relative paths rather than substrings.
- **Renderer & chart schema hardening (P1-3, P1-4):** `render_report.py` supports balanced parentheses in URLs and `<url>`, escaped `\|` in table cells, strict URL scheme allowlist (`http`, `https`, `mailto`, `#`, relative), `<img>`, and code-fence-safe `{{num:}}` substitution; `svg_charts.validate_charts_schema()` rejects non-finite numbers, invalid dates, mismatched lengths, and inverted fan quantiles, and `validate_report.py` rejects non-strict JSON (`NaN`/`Infinity`).
- **Home-directory path leak (M19):** `/home/...`, `/Users/...`, and `C:\Users\...` paths in `report.md` or `report.html` are now validator errors.
- **Protocol placement & skill-TDD discipline:** Pre-intake is integrated as **Stage 0 step 9** (rather than a separate "Stage −1") because it depends on Stage 0 classification. User-curated corpus selection bias did not reproduce in 6 cold-start baseline trials (0/6), so no rationalization row or red flag was added to `SKILL.md`; enforcement lives deterministically in `validate_report.py` (`P2-SELECTION`).
- **Documentation & README claims:** Updated `README.md` with auditable claims (epistemic linter, measured `19/19` mutation detection, artifact-bound gates with explicit `self-review` labeling, `--reproduce`, Python ≥ 3.9, "Bring your own data", and link to `SECURITY.md`). Clarified in `references/data-protocol.md` that date-only `attempted_utc` is accepted only in reconstructed historical records (repository examples).
- **Examples:** Both `examples/level2-study` and `examples/showcase-hybrid-work` updated with `MODE: self-review` artifact-bound gates (and reconstructed `appendix/run.json` in the showcase), re-rendered with v0.7.0 freshness hashes, and verified with `--strict --reproduce` under both `-B` and `-I`.

### Known Debt / Pending Verification
- **Assets (`assets/banner.png` 612 KB, `assets/logo.png` 829 KB):** Left untouched because no external image optimization tools (PIL, `optipng`, `pngquant`, `cwebp`) were available in the offline build environment and pure-stdlib `zlib` level-9 recompression did not achieve the <400 KB target.
- **Renderer & chart i18n dictionaries:** Remain in `render_report.py` and `svg_charts.py` rather than `contracts.py`.
- **Multi-model agent evals (`evals/rubric.md`):** Rubric is preregistered; the 40 subagent runs (`n=5 × 2 models × 4 scenarios` → `evals/results/v0.7.0-agent-evals.md`) are pending execution.
- **Cross-OS & dev-linter CI verification:** macOS, Windows, Python 3.9/3.13, `ruff`, and `mypy` jobs could not be executed locally (offline Linux Python 3.12 environment); macOS/Windows matrix legs are marked `continue-on-error: true` until verified on GitHub Actions.

## [0.6.1] - 2026-11-20 (Gates That Cannot Be Faked)

Driven by the v0.6.0 audit. Several v0.6.0 checks could be satisfied without doing the work.

### Fixed
- **C1 — Gate files must carry their content, not just exist.** Each `appendix/gates/*.md` needs at least 400 characters plus the markers its prompt fixes:
  - `source_verifier.md`: seven `<#>. PASS|FAIL` lines and `SOURCE-VERIFIER: PASS|FAIL`;
  - `reviewer.md`: the six category titles and `MOST DAMAGING:`;
  - `qa.md`: eight `<#> PASS|FAIL` lines, `QA: PASS|FAIL` and `FAIL count: <n>`.

  The error names the missing marker. The three prompts now ask for this exact shape (`VERDICT:` became `SOURCE-VERIFIER:`), and a test keeps the validator and the prompts aligned.
- **C2 — A `data_attempts.csv` without `attempted_utc` no longer switches the inherited-attempts check off.** It counts as entirely inherited: error at Level 3, warning at Level 2. A run with no determinable start date warns `cannot determine run start; pass --run-since YYYY-MM-DD`.
- **C3 — Inherited-attempt check, fewer false alarms.** Only failures that end in a limitation count: an empty fallback, or one starting with `limitation`/`limitación`/`none`. So do failures that Section 7 or a `Deferred` row leans on, matched by shared words, because reports paraphrase their series names. On the audited run this cuts 21 errors to 10. The REM vintages whose official replacement was used drop out, and the exchange-rate band and floor are still caught.
- **C4 — The date is stamped by a tool.** `local_data.py attempt` and the new `append_attempt()` write a row with the real `attempted_utc`, widening an older file if needed. `SKILL.md` and `data-protocol.md` say never to type attempt rows or their dates by hand.
- **C5 — Retyped figures.** The Calibrated Verdict and Section 1 now fail if they retype 3 or more figures from `output.txt` without any placeholder: a warning at Level 2, an error at Level 3. For Section 4, the marker share required rose to 60 %. Section references such as `§ 4.3` or `Sección 4.3` are no longer counted as figures.
- **C6 — `x.last_label` works on fan charts.** It accepts a date, or `true` together with `x.observed_until`. The marker is drawn wherever that date falls inside the axis; near the left edge its label opens to the right. A fan chart with `last_label` but no date draws nothing, and `chart_warnings` reports `fan chart has last_label but no observed_until`.
- **C7 — `local_data.py register` (CLI).** Files inside the report folder are stored with a project-relative path; `file:///…` is kept only for files outside it. The docstring and help are corrected.
- **C8 — Gate privacy.** Gate files are embedded in `report.html`, so a home-directory path or a literal `{{num:…}}` / `{{fig:…}}` in them is flagged: a warning at Level 2, an error at Level 3.

### Changed
- Examples:
  - The gate records of both examples were rewritten in the v0.6.1 shape. They remain manual maintainer records. The showcase's source verifier still reports its 3 open provenance problems.
  - The showcase's `data_attempts.csv` now carries `attempted_utc` with the date only: the attempts were made on 2026-11-20 and their exact times were not recorded.

## [0.6.0] - 2026-11-20 (Inherited Runs, Gate Traces & Numbers as a Rule)

Driven by the audit of a v0.5.0 run. That run started from an earlier run's folder and kept a false "no official daily band series" limitation; it also discarded the official floor value as "inconsistent".

### Added
- **Inherited attempts no longer count:** `data_attempts.csv` gains `attempted_utc` (ISO UTC, written by `local_data.py` and the `fetch_data.py` template; an older 6-column file is widened, and its old rows stay undated). `validate_report.py` flags a failed series that has no attempt in this run (`--run-since YYYY-MM-DD`, default: first ISO date in the report header): error at Level 3, warning at Level 2. Files without the column are not checked (v0.5 compatibility).
- **`SKILL.md` Stage 0 detects an earlier run** (`report.md`, `data_attempts.csv`, `appendix/` in the folder or `datos/`) and treats its failures as unverified. A "no such series" claim now needs a logged search over the provider's whole catalogue with several keywords. Checked with three cold subagents under time pressure: all three re-ran rung 1 on the whole catalogue with dated rows. The audited run is the baseline failure.
- **Gate traces:** each subagent gate saves its answer to `appendix/gates/{source_verifier,reviewer,qa}.md`. A missing or empty file is a warning at Level 2 and an error at Level 3; `reviewer.md` is required at Level 3 only. `qa.md` must contain `QA: PASS`, unless the report cites it in Section 7 to accept a FAIL. The renderer embeds the gate files in the appendices.
- **`x.last_label`** on line/fan charts: a dotted "Last data: …" / "Último dato: …" marker where observations end before the X axis.

### Changed
- **`numbers.json` is required, not optional (Level 2+):** verdict, Section 1 and Section 4 table figures taken from `output.txt` must be `{{num:key}}`. The validator warns when five or more Section 4 numbers from `output.txt` are retyped and placeholders cover less than 30 % of them.
- **Local paths:** `import`/`register` store project-relative paths without a scheme (`appendix/data/x.csv`); `file:///…` is used only for files outside the report folder. v0.5 rows (`file://appendix/...`, which named `appendix` as a host) are still read and deduplicated.
- **Appendix README** must say which files `fetch_data.py` downloaded in this run and which were copied from `datos/` or an earlier run.
- **Reference-line labels** sit on a semi-transparent white box, so the series no longer runs through them.
- **Examples:** both examples carry `appendix/gates/` as **manual maintainer records**; no subagent output was saved for them. The showcase's source-verification record lists 3 open provenance problems, and its QA record has one accepted FAIL (the verdict quotes the external trial's quit rates). The showcase's local CSV row uses the relative path.

### Fixed
- The stale-HTML check no longer turns itself off silently under `python3 -I`: it loads `render_report.py` by path and warns if it cannot.
- `render_report.py` warns on stderr for each unresolved `{{num:key}}` in the report body.
- `3e-08` at the end of a sentence (`3e-08.`) is now typeset as 3×10⁻⁸.

## [0.5.0] - Not released separately, shipped in 0.6.0 (Silent-Failure Gates, Provenance & Subagents)

Driven by an external cold-run audit of v0.4.0 (two reports, fourteen figures) and a Reviewer #2 pass over the showcase.

### Added
- **`local_data.py import`:** copies a user file into `appendix/data/`, registers the **copy** (next free `L<n>`, project-relative `file://` URI, SHA-256, deduplicated by path and hash) and logs the rung in `data_attempts.csv`, in one step. `register` gained `--lang en|es`; `preview` reports bad JSON / empty CSV without a traceback.
- **`HEURISMA_OFFLINE=1`:** `local_data.offline_enabled()` / `log_offline_attempt()` and an `offline()` guard in the `fetch_data.py` template, to rehearse the local-data rung with the network off.
- **Source `kind` column** (`data`, `literature`, `press`, `own-computation`): `own-computation` + Tier 1 is an error; at Level 3 a `[Strong]` row backed only by own computations warns. A source titled "full text/open access" with a failed attempt for the same URL warns.
- **Stale-HTML detection:** `render_report.py` embeds `<!-- heurisma-sources: sha256:… -->`; the validator warns when `report.md`, `charts.json` or `appendix/` changed after rendering (or the HTML has no hash).
- **Chart engine:** wrapped category labels with automatic horizontal bars, `y.baseline` (visible "Truncated axis" notice), `diff: true` (relative difference), `x.min`/`x.max`, and a `near-identical bars` design warning.
- **Renderer:** `####`/`#####` headings, superscripts and scientific notation (`N^(−1/2)`, `3e-08`), typographic minus, localized local-file references that never show absolute paths.
- **Three optional subagents:** `heurisma-reviewer` (Opus), `heurisma-source-verifier` and `heurisma-qa` (Sonnet) as portable prompts (`skills/heurisma/references/agents/`) and Claude Code definitions (`agents/`), kept in sync by `tests/test_agents_sync.py`.

### Changed
- **Validator gates that failed silently now fail:** `charts.json` is found next to `report.md` (`--charts` overrides; missing at Level ≥ 2 is an error), an unresolved `{{num:key}}` or `{{…}}` left in the HTML is an error, and an uncited source is an error at Level 3.
- **`SKILL.md`:** source-verification gate before writing Sections 4/6, QA gate before presenting, `kind` column, "(abstract only)" titles, impersonal/plural voice, and `python3 -B appendix/analysis.py` (never `-I`). Measured with cold-start subagents: own code registered as Tier 1 fell from 3/3 to 0/3, the "full text" mislabel from 3/3 to 0/3, first-person prose from 1/3 to 0/3. Two audit findings (hypotheses decided inside Monte Carlo noise; a single deflator in a regime table) did **not** reproduce in 9 micro-tests and were deliberately left without a rule.
- **Examples:** both examples now register `analysis.py` as `own-computation` (Tier 2). The `showcase-hybrid-work` was rebuilt: the CSV is registered as unknown-origin Tier 3 (it never showed random allocation), every claim from it is capped at `[Preliminary]`, bootstrap intervals on 4 sites per arm were replaced by exact permutation tests (stratified, interaction tested directly), attrition is engineer-weighted, the proximity study is cited as a published difference-in-differences study (not an RCT) and the trial was read in full from its open-access copy.

### Fixed
- Negative-value labels in bar charts no longer collide with category labels (present since v0.4.0).

## [0.4.0] - 2026-11-20 (Local Data, Linked Citations & Full i18n)

### Added
- **Zero-Dependency Local Data Engine (`scripts/local_data.py`):** `inventory`, `preview`, `read_table`, `read_csv` (`;` delimiter, European decimal-comma `1.234,5`, `latin-1` fallback), `read_xlsx` (no `openpyxl`: shared strings, `inlineStr`, booleans, header auto-detection, footer-note pruning, `excel_date`), `read_json`, and `register_local` (`file://` URI + SHA-256 into `sources.csv`).
- **4-Tier Data Fallback Cascade & Local Protocol (`SKILL.md`, `references/data-protocol.md`):** Stage 0 local inventory, Stage 2 cascade (online primary → online alternatives → local data → limitation), extended Iron Law 3 (requiring online + local attempts, including tag-downgrade closures in `references/adversarial-review.md`), and optional `appendix/numbers.json` (`{{num:key}}`).
- **Linked In-Text Citations (`[@C1]`, `[@C1; @C4]`):** Appearance-ordered `<a href="#ref-n">[n]</a>` links and matching `<li id="ref-n">` References list in `render_report.py`.

### Changed
- **Publication SVG Polish (`scripts/svg_charts.py`):** Staggered non-overlapping annotations (up to 3 rows, right-edge flip, 16-char truncation), white-halo reference labels, scatter `nice_ticks` X-axis + `y=0` line + `highlight` point, `percent`/`thousands`/`currency` locale formatting (`en`/`es`), tighter Y-axis bounds, compact bottom margins, and localized 3-layer fan legend (`Mediana (P50)`, `P25–P75`, `P10–P90`) without median markers.
- **Full `en`/`es` Working-Paper Renderer (`scripts/render_report.py`):** Auto-detected `<html lang>`, zero leaked English chrome in Spanish reports, currency-safe inline LaTeX-to-HTML/Unicode conversion, nested `<ul>` lists, deduplicated Abstract vs. §1 Verdict, footer credit with `--no-credit`, `--lang`, and `--numbers` CLI flags.
- **Hardened Validator (`scripts/validate_report.py`):** Added V1 (`{{fig:id}}` ↔ `charts.json`), V2 (`[@id]` citations ↔ `sources.csv`), V3 (Spanish HTML language purity), V4 (unconverted LaTeX warning), V5 (`file://` SHA-256 check, orphan `appendix/data/` warning, canonical `data_attempts.csv` columns), V6 (`__pycache__`/`.pyc`/0-byte hygiene warnings), P11 verdict-number cross-check, and `--strict` flag.
- **Skill Hygiene:** Standardized `python3 -B` across `SKILL.md`, references, CI, and tests; removed hardcoded version from `data-protocol.md` `User-Agent` and fixed paired bootstrap resampling.

## [0.3.0] - 2026-11-20 (Paper-Grade Edition)

### Added
- **Publication-Grade SVG Engine (`scripts/svg_charts.py`, stdlib only):** Heckbert nice-number axis ticks, horizontal gridlines, clean calendar-year date axes, multi-series Okabe-Ito colorblind-safe palette + print-safe dash styles, automatic marker hiding (>30 points), vertical event `annotations`, shaded `bands`, `fan` projection charts (P10–P90 / P25–P75 / P50), grouped `bar` charts, safe `log` scale, and `<title>`/`<desc>` accessibility.
- **Working-Paper Reference Example (`references/example-report.md`):** Compact gold-standard paper example demonstrating abstract density, `{{fig:id}}` placement, and booktabs tables.
- **Reproducible Ingestion & Direct Chart Emission:** `appendix/fetch_data.py` with explicit `User-Agent` and SHA-256 logging, `appendix/analysis.py` emitting `charts.json` v2 directly, and `appendix/README.md`.

### Changed
- **Working-Paper HTML Renderer (`scripts/render_report.py`):** Replaced dashboard layout with Charter/Georgia serif typography, 720px single column, formal title/abstract block, booktabs tables with right-aligned numeric cells, sober small-caps epistemic tags, inline numbered `{{fig:id}}` figures, auto-generated References from `sources.csv`, `@media print` / `@page` A4 rules, and strict appendix filtering (never embeds `appendix/data/`, binaries, or >200 KB files).
- **Hardened Validator (`scripts/validate_report.py`):** Fixed single-dash Markdown separators (`:-`), accepted backticked Reviewer #2 actions (`` `Fixed` ``), raised substance floors (≥30 words in §1/§4, ≥2 matrix rows), added press/blog keyword & `sources.csv` Tier 3 detection against `[Strong]`, added Spanish localized tags (`[Fuerte]`, `[Moderada]`, `[Preliminar]`, `[Especulativa]`), and enforced `data_attempts` cross-checking for `Deferred` Level 3 critiques.
- **Single-Language Discipline & Abstract Verdict:** Strict ≤3-sentence / ≤5-number verdict limit and 100% Spanish template (zero Spanglish).

## [0.2.0] - Local Preview

### Added
- Stage 6 deliverables, zero-dependency `render_report.py`, `references/forecasting.md`, Level 0 Light Mode, `sources.csv` + Data-Attempts registry, closed Reviewer #2 Disposition Table, MAD + Bootstrap 95% CI helpers, and bilingual EN/ES validator support.

## [0.1.0] - 2026-11-20

### Added
- Core scientific-method agent skill (`skills/heurisma/SKILL.md`), 4 modular reference guides, zero-dependency `validate_report.py`, RED–GREEN–REFACTOR evals, showcase examples, logo, and GitHub Actions CI.
