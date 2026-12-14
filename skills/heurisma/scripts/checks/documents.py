"""Offline paginated-document citation verification (appendix/documents.csv + index.json + P3-PAGE)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from checks.common import is_confined
from contracts import DOCUMENTS_CSV, read_withheld

_LOCATOR_PAT = (
    r"(?:pp?\.\s*[A-Za-z0-9ivxlcdmIVXLCDM]+(?:\s*[-–—]\s*[A-Za-z0-9ivxlcdmIVXLCDM]+)?"
    r"|(?:ch|cap)\.\s*[A-Za-z0-9ivxlcdmIVXLCDM]+)"
)
_LOCATED_CITE_RE = re.compile(
    rf"\[@([A-Za-z0-9_.-]+)\s*,\s*({_LOCATOR_PAT})(?:\s*;\s*[^\]]+)?\]",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(r"^pp?\.\s*([A-Za-z0-9]+)\s*[-–—]\s*([A-Za-z0-9]+)$", re.IGNORECASE)
_SINGLE_PAGE_RE = re.compile(r"^pp?\.\s*([A-Za-z0-9]+)$", re.IGNORECASE)
_CHAPTER_RE = re.compile(r"^(?:ch|cap)\.\s*([A-Za-z0-9]+)$", re.IGNORECASE)
_QUOTE_RE = re.compile(r'(?:"([^"\n]{6,350})"|«([^»\n]{6,350})»|“([^”\n]{6,350})”)')


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_int_or_str(tok: str) -> int | str:
    s = tok.strip()
    return int(s) if s.isdigit() else s


def _preceding_quote(text: str, cite_start: int) -> str | None:
    window = text[max(0, cite_start - 400) : cite_start]
    # Keep only text within the same sentence / paragraph
    last_break = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if last_break != -1:
        window = window[last_break + 2 :]
    matches = list(_QUOTE_RE.finditer(window))
    if not matches:
        return None
    m = matches[-1]
    return (m.group(1) or m.group(2) or m.group(3) or "").strip()


def extract_located_citations(clean_text: str) -> list[dict[str, Any]]:
    """Extract located citations (`[@ID, p. N]`, `pp. N-M`, `ch. N`/`cap. N`) and any preceding quote."""
    out: list[dict[str, Any]] = []
    for m in _LOCATED_CITE_RE.finditer(clean_text):
        cid = m.group(1).strip()
        loc = m.group(2).strip()
        line_no = clean_text.count("\n", 0, m.start()) + 1
        quote = _preceding_quote(clean_text, m.start())
        rm = _RANGE_RE.match(loc)
        if rm:
            out.append(
                {
                    "claim_id": cid,
                    "kind": "range",
                    "start": _parse_int_or_str(rm.group(1)),
                    "end": _parse_int_or_str(rm.group(2)),
                    "preceding_quote": quote,
                    "line": line_no,
                }
            )
            continue
        pm = _SINGLE_PAGE_RE.match(loc)
        if pm:
            out.append(
                {
                    "claim_id": cid,
                    "kind": "page",
                    "start": _parse_int_or_str(pm.group(1)),
                    "end": None,
                    "preceding_quote": quote,
                    "line": line_no,
                }
            )
            continue
        cm = _CHAPTER_RE.match(loc)
        if cm:
            out.append(
                {
                    "claim_id": cid,
                    "kind": "chapter",
                    "start": _parse_int_or_str(cm.group(1)),
                    "end": None,
                    "preceding_quote": quote,
                    "line": line_no,
                }
            )
    return out


def _normalize_for_quote(text: str) -> str:
    # Join hyphenated line breaks ("non-\nlinear" -> "nonlinear") and collapse whitespace
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _quote_matches_text(quote: str, page_text: str) -> bool:
    norm_page = _normalize_for_quote(page_text)
    segments = [
        _normalize_for_quote(seg)
        for seg in re.split(r"\s*(?:\[\.{2,3}\]|\(\.{2,3}\)|\[…\]|\(…\)|…)\s*", quote)
        if seg.strip()
    ]
    if not segments:
        return True
    pos = 0
    for seg in segments:
        if len(seg) < 3:
            continue
        found = norm_page.find(seg, pos)
        if found == -1:
            return False
        pos = found + len(seg)
    return True


def _resolve_page_entry(pages: list[dict[str, Any]], label: int | str) -> dict[str, Any] | None:
    target_str = str(label).strip().lower()
    for entry in pages:
        pl = str(entry.get("printed_label") or "").strip().lower()
        if pl and pl == target_str:
            return entry
    if isinstance(label, int):
        for entry in pages:
            raw_page = entry.get("pdf_page")
            if raw_page is None:
                continue
            try:
                if int(raw_page) == label:
                    return entry
            except (TypeError, ValueError):
                continue
    return None


def _verify_document_source_sha(
    report_dir: Path,
    appendix_dir: Path,
    doc_row: dict[str, str],
    sources_rows: list[dict[str, str]],
) -> str | None:
    """Verify documents.csv:sha256 against disk or EXCLUDED.csv; return error string or None."""
    declared_sha = (doc_row.get("sha256") or "").strip().lower()
    if not declared_sha:
        return None
    withheld = read_withheld(appendix_dir)
    if any((w_sha or "").strip().lower() == declared_sha for w_sha in withheld.values()):
        return None
    cid = (doc_row.get("source_claim_id") or "").strip()
    for srow in sources_rows:
        if (srow.get("claim_id") or "").strip() != cid:
            continue
        url = (srow.get("url") or "").strip()
        if not url or "://" in url:
            continue
        cand = report_dir / url
        if not is_confined(cand, report_dir):
            return f"appendix/{DOCUMENTS_CSV}: source file '{url}' for {cid} is a symlink or escapes the report directory."
        if cand.is_file():
            actual = _sha256_file(cand).lower()
            if actual != declared_sha:
                return f"appendix/{DOCUMENTS_CSV}: source file '{url}' for {cid} changed since extraction (sha256 mismatch)."
            return None
    # Also check appendix/corpus/<doc_id>.* if present on disk
    doc_id = (doc_row.get("doc_id") or "").strip()
    corpus_dir = appendix_dir / "corpus"
    if doc_id and is_confined(corpus_dir, report_dir) and corpus_dir.is_dir():
        for cand in corpus_dir.iterdir():
            if cand.stem == doc_id and is_confined(cand, report_dir) and cand.is_file():
                actual = _sha256_file(cand).lower()
                if actual != declared_sha:
                    return f"appendix/{DOCUMENTS_CSV}: corpus file 'appendix/corpus/{cand.name}' changed since extraction (sha256 mismatch)."
                return None
    return None


def check_documents(
    report_dir: Path | None,
    clean_text: str,
    sources_rows: list[dict[str, str]],
    level: int | None,
) -> tuple[list[str], list[str]]:
    """Validate located citations (`[@ID, p. N]`, `pp. N-M`, `ch. N`) against appendix/documents.csv + index.json."""
    errors: list[str] = []
    warnings: list[str] = []
    cites = extract_located_citations(clean_text)

    # Rule 1: Inverted numeric page ranges always error, even without documents.csv
    for c in cites:
        if c["kind"] == "range" and isinstance(c["start"], int) and isinstance(c["end"], int) and c["start"] > c["end"]:
            errors.append(
                f"appendix/{DOCUMENTS_CSV}: inverted page range pp. {c['start']}-{c['end']} for [@{c['claim_id']}] (line {c['line']})."
            )

    if report_dir is None or not cites:
        return errors, warnings

    appendix_dir = report_dir / "appendix"
    docs_csv = appendix_dir / DOCUMENTS_CSV
    if not is_confined(docs_csv, report_dir):
        if docs_csv.is_symlink() or docs_csv.exists():
            errors.append(f"appendix/{DOCUMENTS_CSV}: file is a symlink or escapes the report directory.")
        return errors, warnings
    if not docs_csv.is_file():
        return errors, warnings

    try:
        with docs_csv.open(encoding="utf-8-sig", newline="") as fh:
            doc_rows = list(csv.DictReader(fh))
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        errors.append(f"appendix/{DOCUMENTS_CSV}: unable to read CSV ({exc}).")
        return errors, warnings

    by_claim: dict[str, dict[str, str]] = {}
    for row in doc_rows:
        cid = (row.get("source_claim_id") or "").strip()
        if cid and cid not in by_claim:
            by_claim[cid] = row

    checked_docs: set[str] = set()
    loaded_index: dict[str, tuple[Path, dict[str, Any]] | None] = {}

    for c in cites:
        cid = c["claim_id"]
        doc_row = by_claim.get(cid)
        if doc_row is None:
            continue  # Rule 2: unindexed source skips silently

        if cid not in checked_docs:
            checked_docs.add(cid)
            sha_err = _verify_document_source_sha(report_dir, appendix_dir, doc_row, sources_rows)
            if sha_err:
                errors.append(sha_err)

        if cid not in loaded_index:
            pages_rel = (doc_row.get("pages_dir") or "").strip().replace("\\", "/")
            pages_dir = report_dir / pages_rel if pages_rel else appendix_dir / "data" / "texts" / (doc_row.get("doc_id") or "")
            if not is_confined(pages_dir, report_dir) or not pages_dir.is_dir():
                errors.append(f"appendix/{DOCUMENTS_CSV}: pages_dir '{pages_rel}' for {cid} is missing or escapes the report directory.")
                loaded_index[cid] = None
                continue
            idx_path = pages_dir / "index.json"
            if not is_confined(idx_path, report_dir) or not idx_path.is_file():
                errors.append(f"appendix/{DOCUMENTS_CSV}: index.json missing or unconfined under '{pages_rel}' for {cid}.")
                loaded_index[cid] = None
                continue
            try:
                idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                errors.append(f"appendix/{DOCUMENTS_CSV}: invalid index.json for {cid} ({exc}).")
                loaded_index[cid] = None
                continue
            if not isinstance(idx_data, dict) or not isinstance(idx_data.get("pages"), list):
                errors.append(f"appendix/{DOCUMENTS_CSV}: index.json for {cid} must contain a 'pages' list.")
                loaded_index[cid] = None
                continue
            loaded_index[cid] = (pages_dir, idx_data)

        loaded = loaded_index.get(cid)
        if loaded is None:
            continue
        pages_dir, idx_data = loaded
        pages: list[dict[str, Any]] = [p for p in idx_data["pages"] if isinstance(p, dict)]

        if c["kind"] == "chapter":
            chapters = idx_data.get("chapters")
            if isinstance(chapters, list) and chapters:
                target_ch = str(c["start"]).strip().lower()
                matched_ch = any(
                    str(ch.get("number") or ch.get("id") or "").strip().lower() == target_ch
                    for ch in chapters
                    if isinstance(ch, dict)
                )
                if not matched_ch:
                    errors.append(
                        f"appendix/{DOCUMENTS_CSV}: chapter '{c['start']}' cited for [@{cid}] (line {c['line']}) not found in index.json chapters."
                    )
            continue

        # Page or range
        targets: list[int | str] = [c["start"]]
        if c["kind"] == "range" and c["end"] is not None:
            if isinstance(c["start"], int) and isinstance(c["end"], int) and c["start"] <= c["end"]:
                targets = list(range(c["start"], min(c["end"] + 1, c["start"] + 50)))
            else:
                targets = [c["start"], c["end"]]

        resolved_entries: list[dict[str, Any]] = []
        missing_pages: list[str] = []
        for t in targets:
            entry = _resolve_page_entry(pages, t)
            if entry is None:
                missing_pages.append(str(t))
            else:
                resolved_entries.append(entry)

        if missing_pages:
            errors.append(
                f"appendix/{DOCUMENTS_CSV}: cited page(s) {', '.join(missing_pages)} for [@{cid}] (line {c['line']}) not found in index.json."
            )
            continue

        combined_texts: list[str] = []
        page_ok = True
        for entry in resolved_entries:
            fname = str(entry.get("file") or "").strip()
            expected_sha = str(entry.get("sha256") or "").strip().lower()
            pfile = pages_dir / fname
            if not fname or not is_confined(pfile, report_dir) or not pfile.is_file():
                errors.append(
                    f"appendix/{DOCUMENTS_CSV}: page file '{fname}' for [@{cid}] (line {c['line']}) is missing or escapes the report directory."
                )
                page_ok = False
                continue
            actual_sha = _sha256_file(pfile).lower()
            if expected_sha and actual_sha != expected_sha:
                errors.append(
                    f"appendix/{DOCUMENTS_CSV}: page file '{fname}' for [@{cid}] (line {c['line']}) failed sha256 digest verification."
                )
                page_ok = False
                continue
            try:
                combined_texts.append(pfile.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                errors.append(f"appendix/{DOCUMENTS_CSV}: unable to read page file '{fname}' for [@{cid}]: {exc}.")
                page_ok = False

        if page_ok and c["preceding_quote"]:
            if not _quote_matches_text(c["preceding_quote"], "\n".join(combined_texts)):
                warnings.append(
                    f"appendix/{DOCUMENTS_CSV}: quoted text before [@{cid}, p. {c['start']}] (line {c['line']}) was not found on the cited page(s)."
                )

    return errors, warnings
