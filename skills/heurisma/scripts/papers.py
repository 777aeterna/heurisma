#!/usr/bin/env python3
"""Paper-database connector: search OpenAlex, Europe PMC and arXiv, look a DOI up in OpenAlex and Crossref, and cite a
work into ``appendix/sources.csv`` with the facts the databases report.

    python3 -B <skill-dir>/scripts/papers.py search --provider openalex --query "hybrid work attrition"
    python3 -B <skill-dir>/scripts/papers.py lookup 10.1038/s41586-024-07500-2
    python3 -B <skill-dir>/scripts/papers.py cite 10.1038/s41586-024-07500-2 --tier "Tier 1" --claim C7

Every request is cached (hashed) under ``appendix/data/papers/raw/``; every result is recorded in
``appendix/papers.csv`` and every query in ``appendix/search_log.csv``. The tool never chooses a Tier: the agent does,
from the discipline's evidence hierarchy. It only enforces objective ceilings: a retracted work is refused, a preprint
or a report (not peer reviewed as published) is at most Tier 2, and a work without an abstract or saved full text
cannot be cited as a finding.

Environment: ``HEURISMA_OPENALEX_KEY`` (free key), ``HEURISMA_MAILTO`` (a contact address you choose),
``HEURISMA_OFFLINE=1`` (no request leaves the machine). Credentials are redacted from everything logged. The query text
does leave the machine: it is sent to the provider you choose.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import fetch_lib  # noqa: E402
import local_data  # noqa: E402
from contracts import (  # noqa: E402
    NON_PEER_REVIEWED,
    PAPER_COLS,
    SEARCH_LOG_COLS,
    SOURCE_COLS,
    VALID_TIERS,
    __version__,
)
from providers import arxiv, base, crossref, europepmc, openalex, unpaywall  # noqa: E402
from providers.base import Context, NotFound, ProviderUnavailable, Record  # noqa: E402

PROVIDERS = {"openalex": openalex, "europepmc": europepmc, "arxiv": arxiv, "crossref": crossref}
IMPORTABLE = tuple(PROVIDERS)
MAX_IMPORT_BYTES = 50 * 1024 * 1024
_DOC_START = {"pdf": (b"%PDF",), "xml": (b"<?xml", b"<article", b"<!DOCTYPE article")}  # Europe PMC sends a JATS DOCTYPE first
SEARCHABLE = ("openalex", "europepmc", "arxiv")


class CiteError(Exception):
    """The work cannot be cited as asked; the message says why and what to do instead."""


class FilterError(ValueError):
    """A ``--filter`` the chosen provider cannot apply (it would otherwise be logged as if it had been)."""


# which filters each provider honours: None = any ``key:value`` of OpenAlex's own filter syntax
SUPPORTED_FILTERS: dict[str, frozenset[str] | None] = {"openalex": None, "europepmc": frozenset({"open_access"}), "arxiv": frozenset()}


def parse_filters(items: list[str], provider: str) -> dict[str, Any]:
    """``key=value`` items of ``--filter`` as a dict (``true``/``false`` become booleans); refuse one the provider ignores."""
    allowed = SUPPORTED_FILTERS.get(provider)
    filters: dict[str, Any] = {}
    for item in items:
        key, sep, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key:
            raise FilterError(f"filter '{item}' must look like key=value")
        if allowed is not None and key not in allowed:
            raise FilterError(f"{provider} does not support the filter '{key}' " + (f"(supported: {', '.join(sorted(allowed))})" if allowed else "(it takes no filters)"))
        filters[key] = True if value.lower() == "true" else False if value.lower() == "false" else value
    return filters


# ------------------------------------------------------------------------------------------------ registry files
_read = local_data._read_rows  # one CSV reader for the whole skill (BOM-tolerant)


def _write_atomic(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    """Write a CSV through a uniquely named temporary file and ``os.replace`` so a failure never leaves a half-written registry."""
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(columns), extrasaction="ignore", restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(buf.getvalue().encode("utf-8"))  # write_text(newline=) needs Python 3.10
        os.chmod(tmp_name, 0o644)  # mkstemp creates 0600
        try:
            os.replace(tmp_name, path)
        except PermissionError as exc:
            raise PermissionError(f"cannot replace {path.name}: close it if it is open in another program ({exc})") from exc
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


# ------------------------------------------------------------------------------------------------ one command at a time
_THREAD_LOCK = threading.RLock()
_HELD: dict[str, int] = {}
LOCK_NAME = ".papers.lock"


def _pid_alive(pid: int) -> bool:
    """True when a process with this PID still exists (the lock owner may still be running)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        # No portable stdlib liveness probe on Windows (os.kill would terminate the process): only this process is
        # known alive; any other owner's lock is reclaimed once it is older than ``stale_after`` seconds.
        return pid == os.getpid()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError, OverflowError):
        return True  # it exists but cannot be signalled, or the check failed: do not steal a possibly-live lock
    return True


@contextlib.contextmanager
def _locked(appendix: Path, timeout: float = 30.0, stale_after: float = 600.0) -> Iterator[None]:
    """Serialise the read-modify-write of the registry files between threads and between processes (a lock file, created
    exclusively). Re-entrant. A lock file older than ``stale_after`` seconds was left by a crashed command and is taken
    over; a stale lock whose recorded owner process is still alive is never stolen."""
    appendix.mkdir(parents=True, exist_ok=True)
    lock = appendix / LOCK_NAME
    key = str(appendix.resolve())
    with _THREAD_LOCK:
        depth = _HELD.get(key, 0)
        if depth == 0:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.write(fd, str(os.getpid()).encode("ascii"))
                    os.close(fd)
                    break
                except FileExistsError:
                    try:
                        stale = time.time() - lock.stat().st_mtime > stale_after
                    except OSError:
                        continue  # it vanished between the two calls: try again
                    if stale:
                        try:
                            pid = int(lock.read_text(encoding="utf-8").strip())
                        except (OSError, ValueError):
                            pid = None
                        if pid is None or not _pid_alive(pid):
                            with contextlib.suppress(OSError):
                                lock.unlink()
                            continue
                    if time.monotonic() >= deadline:
                        raise ProviderUnavailable(
                            f"another papers.py command is using {appendix} ({LOCK_NAME} exists); wait for it, "
                            f"or delete {LOCK_NAME} if no command is running"
                        ) from None
                    time.sleep(0.05)
        _HELD[key] = depth + 1
        try:
            yield
        finally:
            _HELD[key] -= 1
            if _HELD[key] == 0:
                del _HELD[key]
                with contextlib.suppress(OSError):
                    lock.unlink()


def read_papers(appendix: Path) -> list[Record]:
    return [{**base.empty_record(), **row} for row in _read(appendix / "papers.csv")]


def next_query_id(appendix: Path) -> str:
    numbers = [int(m.group(1)) for r in _read(appendix / "search_log.csv") if (m := re.match(r"^Q(\d+)$", r.get("query_id", "")))]
    return f"Q{max(numbers, default=0) + 1}"


# ------------------------------------------------------------------------------------------------ merging
def _tri(values: list[str]) -> str:
    """true beats false beats unknown: one provider reporting a retraction is enough."""
    return "true" if "true" in values else "false" if "false" in values else ""


def _is_published_doi(key: str) -> bool:
    norm = base.normalize_doi(key)
    return bool(norm and not norm.startswith("10.48550/arxiv."))


def _canonical_doi(records: list[Record]) -> str:
    dois = [(r.get("doi") or "").strip() for r in records if (r.get("doi") or "").strip()]
    return (
        next((d for d in dois if _is_published_doi(d)), "")
        or next((d for d in dois if d.lower().startswith("10.48550/arxiv.")), "")
        or (dois[0] if dois else "")
    )


def _is_arxiv_pdf_url(url: str) -> bool:
    low = url.lower()
    return "arxiv.org/pdf/" in low or "/arxiv/pdf/" in low


def merge(records: list[Record]) -> Record:
    """One record from several providers' views of the same work, keeping the cautious reading of every disagreement."""
    out = base.empty_record()
    for col in out:
        out[col] = next((r.get(col, "") for r in records if r.get(col, "")), "")
    out["doi"] = _canonical_doi(records)
    raw_alts: list[str] = []
    for r in records:
        if r.get("alt_ids"):
            raw_alts.append(r["alt_ids"])
        r_doi = (r.get("doi") or "").strip()
        if r_doi and r_doi != out["doi"]:
            raw_alts.append(r_doi)
    norm_alts: list[str] = []
    for group in raw_alts:
        for tok in group.split(";"):
            tok = tok.strip()
            if tok:
                norm_alts.append(base.record_key(tok) or tok.lower())
    out["alt_ids"] = base.join_tokens(*norm_alts, sort=True)
    oa_list: list[str] = []
    for r in records:
        for item in (r.get("oa_url", ""), r.get("oa_urls", "")):
            for u in item.split(";"):
                u = u.strip()
                if u:
                    oa_list.append(u)
    out["oa_urls"] = base.join_tokens(*oa_list)
    all_oa = [u for u in out["oa_urls"].split(";") if u]
    out["oa_url"] = (
        next((u for u in all_oa if _is_arxiv_pdf_url(u)), "")
        or next((r.get("oa_url", "") for r in records if r.get("oa_url", "")), "")
        or (all_oa[0] if all_oa else "")
    )
    out["work_type"] = base.most_conservative_type([r.get("work_type", "") for r in records])
    out["is_retracted"] = _tri([r.get("is_retracted", "") for r in records])
    out["is_oa"] = _tri([r.get("is_oa", "") for r in records])
    out["providers"] = ";".join(sorted({p for r in records for p in r.get("providers", "").split(";") if p}))
    # a work retrieved by the connector even once is vouched for by it; only a record that was never retrieved stays "import"
    out["via"] = "api" if any(r.get("via", "api") == "api" for r in records) else "import"
    out["retrieved_utc"] = max((r.get("retrieved_utc", "") for r in records), default="")
    return out


def _index_row(index: dict[str, int], row: Record, idx: int) -> None:
    if row.get("doi"):
        index[row["doi"]] = idx
    for k in base.all_record_keys(row):
        index.setdefault(k, idx)


def upsert(appendix: Path, records: list[Record], query_id: str) -> None:
    """Add records to papers.csv, merging by any known key and keeping the first ``query_id`` that found a work."""
    with _locked(appendix):
        rows = read_papers(appendix)
        index: dict[str, int] = {}
        for i, r in enumerate(rows):
            if r.get("doi"):
                index[r["doi"]] = i
        for i, r in enumerate(rows):
            _index_row(index, r, i)
        for rec in records:
            rec_keys = base.all_record_keys(rec)
            primary = (rec.get("doi") or "").strip()
            if not primary and not rec_keys:
                continue
            match_idx = index.get(primary) if primary else None
            if match_idx is None:
                match_idx = next((index[k] for k in sorted(rec_keys) if k in index), None)
            new = {**rec, "query_id": query_id}
            if match_idx is not None:
                merged = merge([rows[match_idx], new])
                merged["query_id"] = rows[match_idx]["query_id"] or query_id
                rows[match_idx] = merged
                _index_row(index, merged, match_idx)
            else:
                idx = len(rows)
                merged = merge([new])
                merged["query_id"] = query_id
                rows.append(merged)
                _index_row(index, merged, idx)
        _write_atomic(appendix / "papers.csv", PAPER_COLS, rows)


# ------------------------------------------------------------------------------------------------ commands
def search(ctx: Context, provider: str, query: str, *, limit: int = 25, filters: dict[str, Any] | None = None) -> tuple[str, list[Record]]:
    """Run one search, record every result and log the query. Raises ``ProviderUnavailable`` (and writes nothing) on failure."""
    if provider not in SEARCHABLE:
        raise ProviderUnavailable(f"'{provider}' cannot search; use one of {', '.join(SEARCHABLE)} (crossref only verifies a DOI)")
    records = PROVIDERS[provider].search(ctx, query, limit=limit, filters=filters)
    with _locked(ctx.appendix):  # the next free id, the works and the log row are one step: another command must not slip in between
        qid = next_query_id(ctx.appendix)
        upsert(ctx.appendix, records, qid)
        log = _read(ctx.appendix / "search_log.csv")
        log.append({
            "query_id": qid, "provider": provider, "query": base.redact(query, ctx.env), "filters": json.dumps(filters or {}, sort_keys=True),
            "n_hits": str(len(records)), "retrieved_utc": local_data.utc_now(), "raw_file": ctx.last_raw,
        })
        _write_atomic(ctx.appendix / "search_log.csv", SEARCH_LOG_COLS, log)
    return qid, records


def _query_published_providers(
    ctx: Context, pub_doi: str, providers: tuple[str, ...], found: list[Record]
) -> None:
    """Query remaining non-arXiv ``providers`` for a newly discovered published DOI, appending hits into ``found``."""
    seen_provs = {p for r in found for p in r.get("providers", "").split(";") if p}
    for name in providers:
        if name == "arxiv" or name in seen_provs:
            continue
        try:
            rec = PROVIDERS[name].lookup(ctx, pub_doi)
        except (NotFound, ProviderUnavailable):
            continue
        if rec:
            found.append(rec)


def lookup(ctx: Context, doi: str, providers: tuple[str, ...] = ("openalex", "crossref")) -> Record | None:
    """Fetch one work by DOI or ``arxiv:<id>`` from each provider, merge the answers and record the result; None if nobody has it.

    DataCite arXiv DOIs (`10.48550/arXiv.<id>`) and `arxiv:<id>` keys route to arXiv (plus OpenAlex/Crossref when a published DOI exists)."""
    norm_doi = base.normalize_doi(doi)
    rk = base.record_key(doi)
    key = norm_doi or (rk if rk and rk.startswith("arxiv:") else None)
    if not key:
        raise ProviderUnavailable(f"'{doi}' is not a DOI or arXiv identifier")
    arxiv_id = base.arxiv_id_from_doi(key)
    if key.startswith("arxiv:") and not arxiv_id:
        return None  # not a well-formed arXiv identifier: no provider has it, and it must not reach a request URL
    found: list[Record] = []
    errors: list[ProviderUnavailable] = []
    not_found = False
    if key.startswith("arxiv:") and arxiv_id:
        try:
            ax_rec = arxiv.lookup(ctx, arxiv_id)
        except NotFound:
            ax_rec = None
            not_found = True
        except ProviderUnavailable as exc:
            ax_rec = None
            errors.append(exc)
        if ax_rec is not None:
            found.append(ax_rec)
            pub_doi = (ax_rec.get("doi") or "").strip()
            if _is_published_doi(pub_doi):
                _query_published_providers(ctx, pub_doi, providers, found)
        elif not errors:
            not_found = True
    else:
        eff_providers: list[str] = []
        for p in providers:
            target = "arxiv" if (p == "crossref" and arxiv_id) else p
            if target not in eff_providers:
                eff_providers.append(target)
        for name in eff_providers:
            try:
                if name == "arxiv" and arxiv_id:
                    rec = arxiv.lookup(ctx, arxiv_id)
                else:
                    rec = PROVIDERS[name].lookup(ctx, key)
            except NotFound:
                not_found = True
                continue
            except ProviderUnavailable as exc:
                errors.append(exc)
                continue
            if rec:
                found.append(rec)
        if arxiv_id and found:
            pub_doi = next((d for r in found if _is_published_doi(d := (r.get("doi") or "").strip())), "")
            if pub_doi:
                _query_published_providers(ctx, pub_doi, providers, found)
    if not found:
        if not_found:
            # one provider answered 404 (the work is not there), so the answer is "not found" even though another
            # provider could not be asked; note the outage instead of degrading the definitive 404 to "unverified".
            if errors:
                ctx.warn(
                    f"'{key}' was reported not found by a provider (404), but another could not be queried "
                    f"({base.redact(str(errors[-1]), ctx.env)}); treating it as not found"
                )
            return None
        if errors:
            raise errors[-1]
        return None
    merged = merge(found)
    if arxiv_id:
        if not _is_published_doi(merged["doi"]):
            merged["doi"] = key
        merged["alt_ids"] = base.join_tokens(
            merged.get("alt_ids", ""), f"arxiv:{arxiv_id}", f"10.48550/arxiv.{arxiv_id}", sort=True
        )
    upsert(ctx.appendix, [merged], "lookup")
    return merged


def _find(appendix: Path, text: str) -> Record | None:
    key = base.record_key(text) or base.key_from_url(text)
    if not key:
        return None
    rows = read_papers(appendix)
    return next((r for r in rows if r["doi"] == key), None) or next(
        (r for r in rows if key in base.all_record_keys(r)), None
    )


def source_url(rec: Record) -> str:
    """The link ``sources.csv`` carries for a recorded work (a real URL even for a work with no DOI)."""
    return base.url_for_key(rec["doi"])


def _next_claim_id(rows: list[dict[str, str]]) -> str:
    used = {int(m.group(1)) for r in rows if (m := re.match(r"^C(\d+)$", r.get("claim_id", "")))}
    return f"C{max(used, default=0) + 1}"


def _is_arxiv_download_url(ctx: Context, dl_url: str) -> bool:
    """True when ``dl_url`` is anchored to arXiv (arxiv.org, doi.org arXiv DOI, configured arXiv base, or loopback /arxiv/ route)."""
    if not dl_url:
        return False
    try:
        parsed = urlparse(dl_url)
        req_port = parsed.port
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return False
    if host == "arxiv.org" or host.endswith(".arxiv.org"):
        return True
    if host in ("doi.org", "dx.doi.org") and base.arxiv_id_from_doi(dl_url):
        return True
    arxiv_base = ctx.base_url("arxiv", arxiv.DEFAULT_URL).strip().rstrip("/")
    if arxiv_base:
        try:
            base_parsed = urlparse(arxiv_base)
            base_port = base_parsed.port
        except ValueError:
            base_parsed, base_port = None, None
        if base_parsed is not None:
            base_scheme = base_parsed.scheme.lower()
            base_host = (base_parsed.hostname or "").lower()
            eff_req_port = (443 if scheme == "https" else 80) if req_port is None else req_port
            eff_base_port = (443 if base_scheme == "https" else 80) if base_port is None else base_port
            if (scheme, host, eff_req_port) == (base_scheme, base_host, eff_base_port):
                base_path = base_parsed.path.rstrip("/")
                req_path = parsed.path
                if base_path:
                    if req_path == base_path or req_path.startswith(base_path + "/"):
                        return True
                elif req_path.startswith(("/pdf/", "/abs/", "/html/")):
                    return True
    if host in ("127.0.0.1", "localhost", "::1"):
        low_path = parsed.path.lower()
        return "/arxiv/pdf/" in low_path or "/arxiv/abs/" in low_path
    return False


def _fulltext_from_arxiv(ctx: Context, fulltext_file: str) -> bool:
    """True when the newest ``download_log.csv`` row for ``fulltext_file`` originated from arXiv."""
    rel = fulltext_file.strip()
    if not rel:
        return False
    if rel.startswith("appendix/data/"):
        rel = rel[len("appendix/data/"):]
    try:
        rows = _read(ctx.appendix / "download_log.csv")
    except (OSError, csv.Error, UnicodeDecodeError):
        return False
    for row in reversed(rows):
        if (row.get("file") or "").strip() == rel:
            return _is_arxiv_download_url(ctx, (row.get("url") or "").strip())
    return False


def cite(ctx: Context, doi: str, *, tier: str, claim_id: str | None = None, fulltext: bool = False) -> dict[str, str]:
    """Write the ``sources.csv`` row for a recorded work (``literature``, ``agent-fetched``) and log its retrieval.

    The Tier is the agent's call and must be written exactly (``Tier 1``..``Tier 3``). Refused: a retracted work; a preprint or
    report above Tier 2; a work with neither an abstract nor saved full text."""
    if tier not in VALID_TIERS:
        raise CiteError(f"tier must be exactly one of {', '.join(VALID_TIERS)}, not '{tier}'")
    rec = _find(ctx.appendix, doi)
    if rec is None:
        raise CiteError(f"'{doi}' is not in appendix/papers.csv: find it with `papers.py search` or `lookup` first (a DOI typed from memory is not evidence)")
    if rec["is_retracted"] == "true":
        raise CiteError(f"{rec['doi']} is retracted; do not cite it as evidence (cite the retraction notice if the retraction itself matters)")
    if rec["work_type"] in NON_PEER_REVIEWED and tier == "Tier 1":
        raise CiteError(f"{rec['doi']} is a {rec['work_type']} (not peer reviewed as published): it cannot be Tier 1; use Tier 2 or lower, or cite the published version")
    if tier == "Tier 1" and not rec["work_type"]:
        raise CiteError(f"{rec['doi']} has no known work type (an arXiv record that names a published DOI): run `papers.py lookup {rec['doi']}` to learn whether it is peer reviewed before calling it Tier 1")
    has_text = bool(rec["fulltext_file"])
    if not rec["abstract_sha256"] and not has_text and not fulltext:
        raise CiteError(
            f"{rec['doi']} has no abstract in the databases and no saved full text, so it cannot be cited as a finding; "
            f"if it is open access, cite it with --fulltext"
        )
    sources_csv = ctx.appendix / "sources.csv"
    existing = _read(sources_csv)
    url = source_url(rec)
    for row in existing:
        if row.get("url") == url:
            if row.get("tier") != tier or (claim_id and row.get("claim_id") != claim_id):
                raise CiteError(
                    f"{rec['doi']} is already registered as {row.get('claim_id')} ({row.get('tier')}); to change its tier or claim id, "
                    f"edit appendix/sources.csv and explain the change in Section 3"
                )
            if fulltext and not has_text:
                saved = fulltext_for(ctx, rec)
                if saved is None:
                    if not rec["abstract_sha256"]:
                        raise CiteError(f"no open-access full text could be saved for {rec['doi']}, and it has no abstract, so it cannot be cited as a finding")
                    raise CiteError(f"no open-access full text could be saved for {rec['doi']}; cite it without --fulltext (it is then marked abstract only)")
                rec = _find(ctx.appendix, doi) or rec
                has_text = True
                labels = [f"({rec['work_type']})"] if rec["work_type"] in NON_PEER_REVIEWED else []
                if rec["work_type"] not in NON_PEER_REVIEWED and _fulltext_from_arxiv(ctx, rec["fulltext_file"]):
                    labels.append("(arXiv preprint full text)")
                existing_cid = row["claim_id"]
                with _locked(ctx.appendix):
                    cur_rows = _read(sources_csv)
                    updated_row: dict[str, str] | None = None
                    for cur in cur_rows:
                        if cur.get("claim_id") == existing_cid and cur.get("url") == url:
                            cur["source_title"] = " ".join([rec["title"], *labels])
                            cur["accessed_date"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                            cur["sha256"] = rec["fulltext_sha256"]
                            cur["retrieved_utc"] = rec["retrieved_utc"]
                            cur["tier"] = tier
                            updated_row = dict(cur)
                            break
                    if updated_row is not None:
                        _write_atomic(sources_csv, SOURCE_COLS, cur_rows)
                        local_data.append_attempt(
                            ctx.appendix / "data_attempts.csv",
                            f"{existing_cid} {rec['title'][:60]}",
                            rec["providers"].replace(";", "+"),
                            f"lookup doi:{rec['doi']}",
                            "used",
                            fallback=f"full text upgrade; query {rec['query_id'] or 'lookup'}",
                        )
                        return updated_row
            return row
    if fulltext and not has_text:
        saved = fulltext_for(ctx, rec)
        if saved is None:
            if not rec["abstract_sha256"]:
                raise CiteError(f"no open-access full text could be saved for {rec['doi']}, and it has no abstract, so it cannot be cited as a finding")
            raise CiteError(f"no open-access full text could be saved for {rec['doi']}; cite it without --fulltext (it is then marked abstract only)")
        rec = _find(ctx.appendix, doi) or rec
        has_text = True
    with _locked(ctx.appendix):  # choosing the next claim id and writing the row is one step
        existing = _read(sources_csv)
        for row in existing:
            if row.get("url") == url:
                return row  # another command registered it while the full text was downloading
        cid = claim_id or _next_claim_id(existing)
        if any(r.get("claim_id") == cid for r in existing):
            raise CiteError(f"claim id {cid} is already used in appendix/sources.csv by another source")
        labels = [f"({rec['work_type']})"] if rec["work_type"] in NON_PEER_REVIEWED else []
        if not has_text:
            labels.append("(abstract only)")
        elif rec["work_type"] not in NON_PEER_REVIEWED and _fulltext_from_arxiv(ctx, rec["fulltext_file"]):
            labels.append("(arXiv preprint full text)")
        row = {
            "claim_id": cid, "source_title": " ".join([rec["title"], *labels]), "url": url, "tier": tier,
            "accessed_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "data_as_of": rec["year"], "kind": "literature",
            "sha256": rec["fulltext_sha256"], "selection": "agent-fetched", "retrieved_utc": rec["retrieved_utc"],
        }
        local_data._append_row(sources_csv, SOURCE_COLS, row)
        local_data.append_attempt(
            ctx.appendix / "data_attempts.csv", f"{cid} {rec['title'][:60]}", rec["providers"].replace(";", "+"),
            f"lookup doi:{rec['doi']}", "used", fallback=f"{'full text' if has_text else 'abstract only'}; query {rec['query_id'] or 'lookup'}",
        )
    return row


# ------------------------------------------------------------------------------------------------ full text
def _slug(key: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "_", key.lower()).strip("_")


def fulltext_filename(key: str, ext: str) -> str:
    """Where the full text of ``key`` lives under ``appendix/data/``: the readable slug plus a hash of the key, so that two
    DOIs that slug alike (``10.1/a-b``, ``10.1/a_b``) never overwrite each other's file."""
    return f"papers/{_slug(key)}-{base.sha256_text(key)[:8]}.{ext}"


def _drop_download_row(appendix: Path, filename: str) -> None:
    """Remove the newest ``download_log.csv`` row for ``filename`` (the rejected download just logged), keeping earlier ones."""
    log = appendix / "download_log.csv"
    rows = _read(log)
    for i in range(len(rows) - 1, -1, -1):
        if rows[i].get("file") == filename:
            del rows[i]
            break
    _write_atomic(log, fetch_lib.DOWNLOAD_COLS, rows)


def _looks_like_pdf_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith((".pdf", "/pdf")) or "/pdf/" in path


def _xml_ok(payload: bytes) -> bool:
    """False when ``payload`` declares an entity; a JATS ``<!DOCTYPE article ...>`` is legitimate and accepted."""
    return not local_data._xml_has_forbidden_decl(payload, ("ENTITY",))


def fulltext(ctx: Context, rec: Record) -> Path | None:
    """Save the open-access full text of ``rec`` under ``appendix/data/papers/`` (hash in download_log.csv); None if there is none.

    Only a work flagged open access is tried: Europe PMC full text (by PMCID), then direct arXiv PDF whenever an
    arXiv ID is known, then remaining candidate OA URLs in ``oa_url``/``oa_urls`` (PDF links before landing pages),
    and only if all fail Unpaywall (when ``HEURISMA_MAILTO`` is set, so the address is sent only when needed).
    A download that is not a PDF or XML document (a landing page, a cookie wall), or an XML document that declares an
    entity, is deleted and logged as rejected."""
    if rec.get("is_oa") != "true":
        return None
    candidates: list[tuple[str, str, str]] = []
    seen_urls: set[str] = set()

    raw_urls: list[str] = []
    for raw_item in [rec.get("oa_url") or "", *(rec.get("oa_urls") or "").split(";")]:
        u = raw_item.strip()
        if u and u not in raw_urls:
            raw_urls.append(u)

    pmcids: list[str] = []
    for tok in [rec.get("pmcid") or "", *raw_urls]:
        pmcid = base.normalize_pmcid(tok)
        if pmcid and pmcid not in pmcids:
            pmcids.append(pmcid)

    epmc_base = ctx.base_url("europepmc", europepmc.DEFAULT_URL)
    for pmcid in pmcids:
        epmc_url = f"{epmc_base}/{pmcid}/fullTextXML"
        if epmc_url not in seen_urls:
            candidates.append(("europepmc", epmc_url, "xml"))
            seen_urls.add(epmc_url)

    arxiv_ids: list[str] = []
    for tok in [rec.get("doi") or "", *(rec.get("alt_ids") or "").split(";"), *raw_urls]:
        aid = base.arxiv_id_from_doi(tok.strip())
        if aid and aid not in arxiv_ids:
            arxiv_ids.append(aid)

    arxiv_override = (ctx.env.get("HEURISMA_ARXIV_URL") or "").strip().rstrip("/")
    arxiv_base = arxiv_override or "https://arxiv.org"
    for aid in arxiv_ids:
        ax_pdf = f"{arxiv_base}/pdf/{aid}.pdf"
        if ax_pdf not in seen_urls:
            candidates.append(("arxiv", ax_pdf, "pdf"))
            seen_urls.add(ax_pdf)

    queued_pmcids = set(pmcids)
    # arXiv and PMC links are replaced by the direct PDF / Europe PMC XML above; malformed arXiv keys are not tried
    remaining = [
        u for u in raw_urls
        if u not in seen_urls
        and not base.arxiv_id_from_doi(u)
        and not (base.key_from_url(u) or "").startswith("arxiv:")
        and base.normalize_pmcid(u) not in queued_pmcids
    ]
    remaining.sort(key=lambda u: 0 if _looks_like_pdf_url(u) else 1)
    arxiv_ctx_base = ctx.base_url("arxiv", arxiv.DEFAULT_URL)
    for u in remaining:
        if u in seen_urls:
            continue
        seen_urls.add(u)
        is_arxiv_oa = base.is_arxiv_host(u) or u == arxiv_ctx_base or u.startswith(arxiv_ctx_base + "/")
        candidates.append(("arxiv" if is_arxiv_oa else "publisher", u, "pdf"))

    def attempt(provider: str, url: str, ext: str) -> Path | None:
        filename = fulltext_filename(rec["doi"], ext)
        try:
            path = ctx.download(provider, url, filename, timeout=60, target=f"{rec['doi']} full text")
        except NotFound:
            return None
        except ProviderUnavailable:
            if ctx.offline:
                raise
            return None
        payload = path.read_bytes()
        head = payload[:64].lstrip()
        refusal = ""
        if not any(head.startswith(sig) for sig in _DOC_START[ext]):
            refusal = "the response is not a PDF or XML document (a landing page or a cookie wall?)"
        elif ext == "xml" and not _xml_ok(payload):
            refusal = "the XML document contains an ENTITY declaration and was refused"
        if refusal:
            path.unlink()
            _drop_download_row(ctx.appendix, filename)
            local_data.append_attempt(
                ctx.appendix / "data_attempts.csv", f"{rec['doi']} full text", provider, f"GET {base.redact(url, ctx.env)}", "rejected",
                failure_reason=refusal,
            )
            return None
        digest = hashlib.sha256(payload).hexdigest()
        with _locked(ctx.appendix):
            rows = read_papers(ctx.appendix)
            exact_match = any(row["doi"] == rec["doi"] for row in rows)
            for row in rows:
                if row["doi"] == rec["doi"] or (not exact_match and rec["doi"] in base.all_record_keys(row)):
                    row["fulltext_file"], row["fulltext_sha256"] = f"appendix/data/{filename}", digest
            _write_atomic(ctx.appendix / "papers.csv", PAPER_COLS, rows)
        return path

    for provider, url, ext in candidates:
        saved = attempt(provider, url, ext)
        if saved is not None:
            return saved
    if base.normalize_doi(rec["doi"]):
        if not ctx.mailto:
            ctx.warn("unpaywall was skipped: set HEURISMA_MAILTO to a contact address you choose to let it look for an open-access copy")
        else:
            try:
                loc = unpaywall.oa_location(ctx, rec["doi"])
            except NotFound:
                return None
            except ProviderUnavailable as exc:
                if ctx.offline:
                    raise
                ctx.warn(f"unpaywall could not be asked ({base.redact(str(exc), ctx.env)})")
                return None
            if loc and loc["pdf_url"] not in seen_urls:
                return attempt("publisher", loc["pdf_url"], "pdf")
    return None



# ``cite`` takes a ``fulltext: bool`` argument that shadows the function inside it, so it calls it by this second name
fulltext_for = fulltext


# ------------------------------------------------------------------------------------------------ verify / import / replay
def verify(ctx: Context) -> list[str]:
    """Look every DOI or arXiv link cited in ``sources.csv`` up again and report what does not hold: a work no database knows,
    a title that does not match, a retracted work, and any reference that could not be checked because a provider was down.
    Local files and own computations are skipped. Raises when offline."""
    problems: list[str] = []
    for row in _read(ctx.appendix / "sources.csv"):
        if row.get("kind") == "own-computation":
            continue
        key = base.key_from_row(row)
        if not key or not (base.normalize_doi(key) or key.startswith("arxiv:")):
            continue  # a local file, or a work known only by its database id: there is nothing to look up
        cid = row.get("claim_id", "?")
        try:
            rec = lookup(ctx, key)
        except ProviderUnavailable as exc:
            if ctx.offline:
                raise
            problems.append(f"{cid} ({key}): could not be checked, so it is not verified ({base.redact(str(exc), ctx.env)})")
            continue
        if rec is None:
            problems.append(f"{cid} ({key}): not found in {'arXiv' if key.startswith('arxiv:') else 'OpenAlex or Crossref'}, so it cannot be verified; a reference that does not resolve is not evidence")
            continue
        if rec["is_retracted"] == "true":
            problems.append(f"{cid} ({key}): the work is retracted")
        overlap = base.title_overlap(row.get("source_title", ""), rec["title"])
        if overlap < 0.6:
            problems.append(f"{cid} ({key}): the title in sources.csv does not match the databases' title ('{rec['title'][:70]}'; word overlap {overlap:.2f})")
    return problems


def import_json(ctx: Context, provider: str, path: Path) -> list[Record]:
    """Record a provider response that was fetched by some other tool (a web tool, a browser): validate its shape, keep a hashed copy.

    The records are marked ``via=import``: the connector did not retrieve them, so the validator treats them as attested by the agent."""
    if provider not in IMPORTABLE:
        raise ProviderUnavailable(f"cannot import '{provider}'; use one of {', '.join(IMPORTABLE)}")
    try:
        if path.stat().st_size > MAX_IMPORT_BYTES:
            raise ProviderUnavailable(f"{path.name} is larger than {MAX_IMPORT_BYTES} bytes")
        payload = path.read_bytes()
    except OSError as exc:
        raise ProviderUnavailable(f"cannot read {path}: {exc}") from exc
    records = [r for r in PROVIDERS[provider].parse(payload) if r["doi"]]
    if not records:
        raise ProviderUnavailable(f"{path.name} holds no work with a DOI or identifier, so there is nothing to import")
    for rec in records:
        rec["via"] = "import"
    ext = "xml" if provider == "arxiv" else "json"
    with _locked(ctx.appendix):
        raw = ctx.store(f"import_{provider}", payload, ext, f"import:{provider}")
        qid = next_query_id(ctx.appendix)
        upsert(ctx.appendix, records, qid)
        log = _read(ctx.appendix / "search_log.csv")
        log.append({
            "query_id": qid, "provider": f"import:{provider}", "query": "(imported file)", "filters": "{}", "n_hits": str(len(records)),
            "retrieved_utc": local_data.utc_now(), "raw_file": raw,
        })
        _write_atomic(ctx.appendix / "search_log.csv", SEARCH_LOG_COLS, log)
    return records


def _provider_of(cache_name: str) -> tuple[str, bool] | None:
    stem = cache_name.split("-", 1)[0]
    imported = stem.startswith("import_")
    name = stem[len("import_"):] if imported else stem
    return (name, imported) if name in PROVIDERS else None


def _utc(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# a registry row is stamped when its response is parsed, a moment after fetch_lib logged the download
RETRIEVAL_SLACK_SECONDS = 120
_DESCRIPTIVE = ("title", "first_author", "n_authors", "year", "venue", "abstract_sha256")


def _view_keys(v: Record, extra_view_keys: dict[int, set[str]]) -> set[str]:
    keys = base.all_record_keys(v) | extra_view_keys.get(id(v), set())
    doi = (v.get("doi") or "").strip()
    if doi:
        keys.add(base.record_key(doi) or doi.lower())
    return keys


def replay(ctx: Context) -> list[str]:
    """Rebuild what ``papers.csv`` should contain from the cached raw responses alone (no network) and report every row it
    cannot account for: a hand-edited field, a hand-added row, a cache file that went missing, or a response that is not the
    one the connector logged (its SHA-256 must match ``download_log.csv``, so a file dropped into the cache explains nothing)."""
    problems: list[str] = []
    raw_dir = ctx.appendix / "data" / "papers" / "raw"
    ledger = {r.get("file", ""): r for r in _read(ctx.appendix / "download_log.csv")}  # the newest row of a file wins
    # every raw cache the connector fetched is in download_log.csv (search, lookup, verify and import alike), so a
    # missing raw file is detected from that ledger instead of search_log.csv (which lookup/verify never wrote).
    for rel in sorted(ledger):
        if rel.startswith("papers/raw/") and not (ctx.appendix / "data" / rel).is_file():
            problems.append(f"{rel}: the cache file listed in download_log.csv is missing")
    exact_expected: dict[str, list[Record]] = {}
    key_expected: dict[str, list[Record]] = {}
    extra_view_keys: dict[int, set[str]] = {}
    arxiv_views: dict[str, list[Record]] = {}
    for cache in sorted(raw_dir.glob("*")) if raw_dir.is_dir() else []:
        found = _provider_of(cache.name)
        if not found:
            continue
        name, imported = found
        try:
            payload = cache.read_bytes()
        except OSError:
            continue
        logged = ledger.get(f"papers/raw/{cache.name}")
        if not logged or logged.get("sha256", "").lower() != hashlib.sha256(payload).hexdigest():
            problems.append(
                f"{cache.name}: no matching SHA-256 in download_log.csv (a response the connector did not fetch, or one edited since); "
                f"it explains no row"
            )
            continue
        try:
            records = PROVIDERS[name].parse(payload)
        except ProviderUnavailable:
            continue  # an unreadable or malformed body supports no row; a row that needed it is reported below
        logged_url = unquote(logged.get("url", ""))
        logged_aid = base.arxiv_id_from_doi(logged_url) if "10.48550/arxiv." in logged_url.lower() else None
        for rec in records:
            if imported:
                rec["via"] = "import"
            rec["retrieved_utc"] = logged.get("retrieved_utc", "")
            if rec["doi"]:
                exact_expected.setdefault(rec["doi"], []).append(rec)
                rec_doi_norm = base.record_key(rec["doi"]) or rec["doi"].lower()
                if rec_doi_norm != rec["doi"]:
                    exact_expected.setdefault(rec_doi_norm, []).append(rec)
            keys_for_rec = base.all_record_keys(rec)
            if logged_aid:
                extra = {f"arxiv:{logged_aid}", f"10.48550/arxiv.{logged_aid}"}
                keys_for_rec |= extra
                extra_view_keys[id(rec)] = extra
            for k in keys_for_rec:
                key_expected.setdefault(k, []).append(rec)
            if name == "arxiv":
                aid = base.arxiv_id_from_doi(rec.get("doi", "")) or base.arxiv_id_from_doi(rec.get("oa_url", ""))
                if aid:
                    arxiv_views.setdefault(aid, []).append(rec)
    rows = read_papers(ctx.appendix)
    row_dois = {
        (base.record_key(r["doi"]) or r["doi"].strip().lower())
        for r in rows
        if (r.get("doi") or "").strip()
    }
    for row in rows:
        row_doi = (row.get("doi") or "").strip()
        row_doi_norm = (base.record_key(row_doi) or row_doi.lower()) if row_doi else ""
        row_providers = {p for p in row.get("providers", "").split(";") if p}
        views: list[Record] = []
        seen_ids: set[int] = set()

        def _attach(candidates: list[Record]) -> None:
            for v in candidates:
                if id(v) in seen_ids:
                    continue
                v_provs = {p for p in v.get("providers", "").split(";") if p}
                v_doi = (v.get("doi") or "").strip()
                v_doi_norm = (base.record_key(v_doi) or v_doi.lower()) if v_doi else ""
                if views and v_doi_norm != row_doi_norm and v_doi_norm in row_dois and not (v_provs <= row_providers):
                    continue
                seen_ids.add(id(v))
                views.append(v)

        if row_doi:
            _attach(exact_expected.get(row_doi, []))
            if row_doi_norm != row_doi:
                _attach(exact_expected.get(row_doi_norm, []))
            _attach(key_expected.get(row_doi_norm, []))
            # Preserve legacy DataCite fallback for rows without alt_ids that came from lookup/arxiv merge
            if row_doi_norm.startswith("10.48550/arxiv.") and (
                row.get("query_id") == "lookup"
                or "arxiv" in row_providers
                or not views
            ):
                aid = base.arxiv_id_from_doi(row_doi)
                if aid:
                    _attach(arxiv_views.get(aid, []))
            # Fixed-point expansion strictly over keys on cached views (never untrusted row columns)
            idx = 0
            while idx < len(views):
                v = views[idx]
                idx += 1
                for k in sorted(_view_keys(v, extra_view_keys)):
                    _attach(key_expected.get(k, []))
        if not views:
            problems.append(f"{row['doi'] or '(empty)'}: no cached response supports this row (added by hand, or its cache file is missing)")
            continue
        view_keys = {k for v in views for k in _view_keys(v, extra_view_keys)}
        if not row_doi_norm or row_doi_norm not in view_keys:
            problems.append(f"{row['doi'] or '(empty)'}: doi '{row_doi[:60]}' differs from every cached response")
        for col in ("title", "first_author", "n_authors", "year", "venue", "abstract_sha256", "pmcid"):
            if row[col] and row[col] not in {v[col] for v in views}:
                problems.append(f"{row['doi']}: {col} '{row[col][:60]}' differs from every cached response")
        candidate_oa_urls = {
            u.strip()
            for v in views
            for u in [v.get("oa_url", ""), *(v.get("oa_urls") or "").split(";")]
            if u.strip()
        }
        if row["oa_url"] and row["oa_url"] not in candidate_oa_urls:
            problems.append(f"{row['doi']}: oa_url '{row['oa_url'][:60]}' differs from every cached response")
        row_oa_urls = {u.strip() for u in (row.get("oa_urls") or "").split(";") if u.strip()}
        if row_oa_urls - candidate_oa_urls:
            bad_oa = sorted(row_oa_urls - candidate_oa_urls)[0]
            problems.append(f"{row['doi']}: oa_urls '{bad_oa[:60]}' differs from every cached response")
        row_alt_ids = {
            k
            for tok in (row.get("alt_ids") or "").split(";")
            if tok.strip() and (k := base.record_key(tok.strip()) or tok.strip().lower())
        }
        if row_alt_ids - view_keys:
            bad_alt = sorted(row_alt_ids - view_keys)[0]
            problems.append(f"{row['doi']}: alt_ids '{bad_alt[:60]}' differs from every cached response")
        for col in _DESCRIPTIVE:
            given = next((v[col] for v in views if v[col]), "")
            if not row[col] and given:
                problems.append(f"{row['doi']}: {col} is empty but the cached responses give '{given[:60]}'")
        want = merge(views)
        for col in ("work_type", "is_retracted", "is_oa", "via"):
            if row[col] != want[col]:
                problems.append(f"{row['doi']}: {col} is '{row[col]}' but the cached responses give '{want[col]}'")
        if {p for p in row["providers"].split(";") if p} != {p for p in want["providers"].split(";") if p}:
            problems.append(f"{row['doi']}: providers is '{row['providers']}' but the cached responses come from '{want['providers']}'")
        stamped, newest = _utc(row["retrieved_utc"]), _utc(want["retrieved_utc"])
        if stamped is None or newest is None or (stamped - newest).total_seconds() > RETRIEVAL_SLACK_SECONDS:
            problems.append(f"{row['doi']}: retrieved_utc is '{row['retrieved_utc']}' but the newest cached response was logged at '{want['retrieved_utc']}'")
    return problems


# ------------------------------------------------------------------------------------------------ CLI
def _print_records(records: list[Record]) -> None:
    for r in records:
        flags = ",".join(f for f in (r["work_type"], "RETRACTED" if r["is_retracted"] == "true" else "", "" if r["abstract_sha256"] else "no-abstract") if f)
        print(f"{r['doi']} | {r['year']} | {flags} | {r['first_author']} | {r['title'][:80]}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Search paper databases and cite what you find, with every request cached and hashed.")
    parser.add_argument("--version", action="version", version=f"papers.py {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--appendix", type=Path, default=Path("appendix"), help="The report's appendix folder (default: appendix).")

    s = sub.add_parser("search", help="Search one provider and record every result.")
    common(s)
    s.add_argument("--provider", choices=SEARCHABLE, required=True)
    s.add_argument("--query", required=True)
    s.add_argument("--limit", type=int, default=25)
    s.add_argument("--filter", action="append", default=[], metavar="KEY=VALUE", help="Provider filter, repeatable (openalex: language=en; europepmc: open_access=true).")
    lk = sub.add_parser("lookup", help="Fetch one work by DOI or arxiv:<id> from OpenAlex, Crossref, and arXiv.")
    common(lk)
    lk.add_argument("doi", help="DOI or arxiv:<id> identifier.")
    vf = sub.add_parser("verify", help="Look up every DOI cited in sources.csv again; report the ones that do not hold.")
    common(vf)
    rp = sub.add_parser("replay", help="Rebuild papers.csv from the cached responses (offline) and report what it cannot account for.")
    common(rp)
    im = sub.add_parser("import", help="Record a provider response saved by another tool (marked as attested, not retrieved).")
    common(im)
    im.add_argument("--provider", choices=IMPORTABLE, required=True)
    im.add_argument("--file", type=Path, required=True)
    c = sub.add_parser("cite", help="Write the sources.csv row for a recorded work.")
    common(c)
    c.add_argument("doi")
    c.add_argument("--tier", required=True, help='Exactly "Tier 1", "Tier 2" or "Tier 3": your call from the discipline\'s evidence hierarchy.')
    c.add_argument("--claim", help="Claim id for the row (default: the next free C<n>).")
    c.add_argument("--fulltext", action="store_true", help="Also save the open-access full text.")
    args = parser.parse_args(argv)
    ctx = Context(args.appendix)
    try:
        if args.command == "search":
            filters = parse_filters(args.filter, args.provider)
            qid, records = search(ctx, args.provider, args.query, limit=args.limit, filters=filters)
            print(f"{qid}: {len(records)} result(s) from {args.provider}, recorded in {args.appendix}/papers.csv")
            _print_records(records)
        elif args.command == "lookup":
            rec = lookup(ctx, args.doi)
            if rec is None:
                src_label = "arXiv" if args.doi.strip().lower().startswith("arxiv:") else "OpenAlex or Crossref"
                print(f"{args.doi}: not found in {src_label} (an identifier that does not resolve is not evidence)", file=sys.stderr)
                return 1
            _print_records([rec])
        elif args.command == "verify":
            problems = verify(ctx)
            for line in problems:
                print(line)
            print(f"verify: {len(problems)} problem(s) in appendix/sources.csv" if problems else "verify: every DOI in appendix/sources.csv resolves, matches its title and is not retracted")
            return 1 if problems else 0
        elif args.command == "replay":
            problems = replay(ctx)
            for line in problems:
                print(line)
            print(f"replay: {len(problems)} discrepancy(ies) between papers.csv and the cached responses" if problems else "replay: papers.csv is fully explained by the cached responses")
            return 1 if problems else 0
        elif args.command == "import":
            records = import_json(ctx, args.provider, args.file)
            print(f"imported {len(records)} record(s) from {args.file.name} as {args.provider} (via=import: attested, not retrieved by the connector)")
            _print_records(records)
        else:
            row = cite(ctx, args.doi, tier=args.tier, claim_id=args.claim, fulltext=args.fulltext)
            print(f"{row['claim_id']}: {row['source_title']} -> {args.appendix}/sources.csv ({row['tier']})")
    except (ProviderUnavailable, CiteError, FilterError, ValueError, OSError) as exc:
        print(f"Error: {base.redact(str(exc), ctx.env)}", file=sys.stderr)
        return 1
    finally:
        for warning in ctx.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
