# Appendix Reproduction Instructions

Run the full computational pipeline from the report root folder:

```bash
python3 -B appendix/generate_data.py
python3 -B appendix/analysis.py > appendix/output.txt
```

## Data Provenance
- `appendix/data/worst_case.csv`, `appendix/data/average_case.csv`, `appendix/data/exact_checkpoint_dist.csv`, and `appendix/data/post_review_controls.csv` are generated deterministically by `appendix/generate_data.py` (registered in `appendix/sources.csv` as `D1`–`D3` and `D5`, `kind = own-computation`).
- `appendix/data/papers/raw/` holds the cached provider responses retrieved in this run via `papers.py` (logged in `appendix/download_log.csv` and `appendix/papers.csv`). The two open-access full-text PDFs downloaded in the run (for `C1` and `C2`) are omitted from this repository copy for size and licensing; `appendix/data/papers/EXCLUDED.csv` lists each file with the SHA-256 logged in `appendix/download_log.csv`, and `papers.py replay` re-derives `papers.csv` from the cached responses alone.
- `appendix/conjectures*.json`, `appendix/preregistration.json`, `appendix/formal_proofs.csv`, and `appendix/formal/lame-theorem/verify.json` are sealed one-off artifacts and are not rewritten by `appendix/analysis.py`.
