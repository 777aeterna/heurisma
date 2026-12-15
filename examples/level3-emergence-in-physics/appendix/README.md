# Appendix Reproduction Guide

Run from the report root directory (never with `python3 -I`):

```bash
python3 -B appendix/generate_data.py
python3 -B appendix/analysis.py > appendix/output.txt
```

- **Generated simulation datasets (`S1`–`S6`):** produced deterministically by `appendix/generate_data.py` under `appendix/data/` (zero external dependencies; declared in `appendix/reproduce.json`).
- **Literature provenance (`C1`–`C10`):** retrieved in this session via `papers.py` (OpenAlex / Crossref / arXiv); open-access full-text PDFs were downloaded and hashed in `appendix/download_log.csv` (see `appendix/data/papers/EXCLUDED.csv` if withheld for redistribution).
- **Sealed symbolic discovery:** `appendix/conjectures.json` and `appendix/falsifier_evaluations.jsonl` were produced by one-off `conjecture.py discover` and `conjecture.py evaluate` commands in Stage 3 and are read (never rewritten) by `appendix/analysis.py`.
