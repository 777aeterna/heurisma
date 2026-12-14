#!/usr/bin/env python3
"""Zero-dependency structural, content, provenance, localization, and epistemic validator for Heurisma reports."""

from __future__ import annotations

import argparse
import contextlib
import io
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from contracts import (  # noqa: E402
    ALL_TAGS as ALL_TAGS,
    CANONICAL_DATA_ATTEMPTS_COLS as CANONICAL_DATA_ATTEMPTS_COLS,
    DOCUMENT_KINDS as DOCUMENT_KINDS,
    GATE_FILES as GATE_FILES,
    HTML_SECTION_PATTERNS as HTML_SECTION_PATTERNS,
    REQUIRED_SECTIONS as REQUIRED_SECTIONS,
    STRONG_TAGS as STRONG_TAGS,
    TAG_TO_CANONICAL as TAG_TO_CANONICAL,
    VALID_KINDS as VALID_KINDS,
    VALID_SELECTIONS as VALID_SELECTIONS,
    VALID_TIERS as VALID_TIERS,
    WEAK_KINDS as WEAK_KINDS,
    WEB_SUMMARY_LABELS as WEB_SUMMARY_LABELS,
    WITHHELD_MANIFEST as WITHHELD_MANIFEST,
    __version__ as __version__,
    read_withheld as read_withheld,
)

# Rule families live in checks/; they are re-exported here so validate_report stays the single public API.
from checks.context import ValidationContext, build_validation_context
from checks.documents import check_documents
from checks.common import (  # noqa: E402
    FORMAL_NOT_REPLAYED as FORMAL_NOT_REPLAYED,
    NOT_RUN_PREFIX as NOT_RUN_PREFIX,
    NOTICE_PREFIX as NOTICE_PREFIX,
    redact_home as redact_home,
    LOW_TIER_SOURCE_RE as LOW_TIER_SOURCE_RE,
    FENCED_CODE_RE as FENCED_CODE_RE,
    FIG_MARKER_RE as FIG_MARKER_RE,
    NUM_MARKER_RE as NUM_MARKER_RE,
    LEFTOVER_BRACES_RE as LEFTOVER_BRACES_RE,
    CITE_GROUP_RE as CITE_GROUP_RE,
    NUMERIC_CITE_RE as NUMERIC_CITE_RE,
    UNCONVERTED_LATEX_RE as UNCONVERTED_LATEX_RE,
    SHA_HEX_RE as SHA_HEX_RE,
    SPANISH_LEAKED_CHROME as SPANISH_LEAKED_CHROME,
    _strip_fenced_code_blocks as _strip_fenced_code_blocks,
    _split_md_table_row as _split_md_table_row,
    _is_separator_row as _is_separator_row,
    _extract_section_slice as _extract_section_slice,
    _load_sources_rows as _load_sources_rows,
    _declared_sha as _declared_sha,
    _local_source_path as _local_source_path,
    _file_sha256 as _file_sha256,
    _norm_text as _norm_text,
    _extract_citation_ids as _extract_citation_ids,
    _find_charts_json as _find_charts_json,
    _lexically_under as _lexically_under,
    HARDCODED_NUM_RE as HARDCODED_NUM_RE,
    MIN_TYPED_NUMBERS as MIN_TYPED_NUMBERS,
    MIN_MARKER_SHARE as MIN_MARKER_SHARE,
    MIN_TYPED_SUMMARY as MIN_TYPED_SUMMARY,
    SUMMARY_NUM_RE as SUMMARY_NUM_RE,
    SECTION_REF_RE as SECTION_REF_RE,
    LIMITATION_FALLBACKS as LIMITATION_FALLBACKS,
    HOME_PATH_RE as HOME_PATH_RE,
    GATE_MIN_CHARS as GATE_MIN_CHARS,
    SELECTION_LABEL_RE as SELECTION_LABEL_RE,
    MAX_SNAPSHOT_AGE_DAYS as MAX_SNAPSHOT_AGE_DAYS,
    VERDICT_MAX_SENTENCES as VERDICT_MAX_SENTENCES,
    VERDICT_MAX_NUMBERS as VERDICT_MAX_NUMBERS,
    _VERDICT_SENTENCE_RE as _VERDICT_SENTENCE_RE,
    _VERDICT_NUMBER_RE as _VERDICT_NUMBER_RE,
    _WEAK_TITLE_RE as _WEAK_TITLE_RE,
    _REVIEWER_CATEGORIES as _REVIEWER_CATEGORIES,
    GATE_MARKERS as GATE_MARKERS,
    DATE_RE as DATE_RE,
    _NAME_STOPWORDS as _NAME_STOPWORDS,
    _name_tokens as _name_tokens,
    _named_in_any as _named_in_any,
    _parse_utc as _parse_utc,
    AS_OF_RE as AS_OF_RE,
    _as_of_date as _as_of_date,
    _resolve_run_start as _resolve_run_start,
    _resolve_run_since as _resolve_run_since,
    assert_confined as assert_confined,
    is_confined as is_confined,
    walk_confined as walk_confined,
)
from checks.structure import (  # noqa: E402
    _TAG_WORD_RE as _TAG_WORD_RE,
    _noncanonical_tags as _noncanonical_tags,
    _canonical_spelling as _canonical_spelling,
)
from checks.gates import (  # noqa: E402
    GATE_HASH_FILES as GATE_HASH_FILES,
    GATE_HEADER_FIELDS as GATE_HEADER_FIELDS,
    GATE_MIN_QUOTES as GATE_MIN_QUOTES,
    QA_FAIL_REASON_CODES as QA_FAIL_REASON_CODES,
    _QUOTE_RE as _QUOTE_RE,
    _SELF_REVIEW_DECLARED_RE as _SELF_REVIEW_DECLARED_RE,
    _gate_files as _gate_files,
    gate_hash as gate_hash,
    disposition_entries as disposition_entries,
    disposition_rows as disposition_rows,
    qa_gate_consistency_errors as qa_gate_consistency_errors,
    reviewer_item_numbers as reviewer_item_numbers,
    reviewer_items as reviewer_items,
    sv_gate_consistency_errors as sv_gate_consistency_errors,
    _sv_target_justified as _sv_target_justified,
    executable_anchor as executable_anchor,
    qa_disclosure_errors as qa_disclosure_errors,
    sv_unjustified_targets as sv_unjustified_targets,
    _POST_REVIEW_RE as _POST_REVIEW_RE,
    _analysis_anchor as _analysis_anchor,
    _formal_anchor as _formal_anchor,
    _check_analysis_anchor as _check_analysis_anchor,
    _check_formal_anchor as _check_formal_anchor,
    _check_gate_binding as _check_gate_binding,
    check_gate_draft as check_gate_draft,
)
from checks.numeric import (  # noqa: E402
    _TABLE_SKIP_RE as _TABLE_SKIP_RE,
    _TABLE_STAT_RE as _TABLE_STAT_RE,
    _closure_haystack as _closure_haystack,
    _untraced_in as _untraced_in,
    check_caption_closure as check_caption_closure,
    check_numeric_closure as check_numeric_closure,
    _verdict_stats as _verdict_stats,
)
from checks.provenance import (  # noqa: E402
    _is_weak_source as _is_weak_source,
    _local_table_worst_tier as _local_table_worst_tier,
    _registered_data_files as _registered_data_files,
    PRESS_DOMAINS as PRESS_DOMAINS,
    _AS_OF_PART_RE as _AS_OF_PART_RE,
    _data_as_of_after as _data_as_of_after,
    _catalogue_column as _catalogue_column,
    check_source_metadata as check_source_metadata,
    check_source_domains as check_source_domains,
    _curated_only_ids as _curated_only_ids,
    _intake_user_curated_hashes as _intake_user_curated_hashes,
    _OK_OUTCOMES as _OK_OUTCOMES,
    _download_proof as _download_proof,
    _attempt_proof as _attempt_proof,
    _strip_url as _strip_url,
    _literature_proven as _literature_proven,
    check_selection as check_selection,
    _INTAKE_FILE_RE as _INTAKE_FILE_RE,
    _intake_listed_paths as _intake_listed_paths,
    check_inbox as check_inbox,
    verify_manifest_row as verify_manifest_row,
)
from checks.papers import (  # noqa: E402
    check_papers as check_papers,
)
from checks.conjecture import (  # noqa: E402
    check_conjectures as check_conjectures,
)
from checks.formal import (  # noqa: E402
    check_formal_proofs as check_formal_proofs,
)
from checks.prereg import (  # noqa: E402
    _files_added_after_prereg as _files_added_after_prereg,
    _NUM_TOKEN_RE as _NUM_TOKEN_RE,
    _DATE_VALUE_RE as _DATE_VALUE_RE,
    _HARK_IGNORED as _HARK_IGNORED,
    _plain_readings as _plain_readings,
    _canon_number as _canon_number,
    _rounded_forms as _rounded_forms,
    _hypothesis_number_hits as _hypothesis_number_hits,
    check_preregistration as check_preregistration,
    evaluate_refutation_criteria as evaluate_refutation_criteria,
)
from checks.html import (  # noqa: E402
    validate_html_full as validate_html_full,
    validate_html as validate_html,
    SOURCE_HASH_RE as SOURCE_HASH_RE,
    _load_render_module as _load_render_module,
    check_html_freshness as check_html_freshness,
)
from checks.codes import (  # noqa: E402
    CODE_RULES as CODE_RULES,
    classify_message as classify_message,
)
from providers import base as provider_base  # noqa: E402
from textsafe import plain_cell  # noqa: E402


APPENDIX_LINK_MESSAGE = "appendix is a symlink and is ignored"

_ABSTRACT_ONLY_RE = re.compile(r"\((?:abstract[\s-]+only|solo\s+resumen)\)", re.IGNORECASE)
_FULLTEXT_ATTEMPT_TAG_RE = re.compile(r"full[\s_-]?text|texto[\s_-]?completo|\bpdf\b|\bxml\b", re.IGNORECASE)
_OK_ATTEMPT_OUTCOMES = frozenset({"used", "ok", "success", "succeeded", "retrieved", "http 200"})


def _read_csv_dict(path: Path, root: Path | None = None) -> list[dict[str, str]]:
    if (root is not None and not is_confined(path, root)) or not path.is_file():
        return []
    try:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as fh:
            return list(csv.DictReader(fh))
    except (OSError, csv.Error, UnicodeDecodeError):
        return []


def _has_failed_fulltext_attempt(
    cid: str,
    work_keys: set[str],
    pmcids: list[str],
    arxiv_ids: list[str],
    oa_urls: set[str],
    failed_attempts: list[dict[str, str]],
) -> bool:
    cid_low = cid.lower()
    for arow in failed_attempts:
        t_cell = plain_cell((arow.get("target_series") or "").strip()).lower()
        q_cell = (arow.get("query_or_endpoint") or "").strip().lower()
        s_cell = (arow.get("source_tried") or "").strip().lower()
        if any(re.search(rf"(?<![a-z0-9./_-]){re.escape(k)}(?![a-z0-9./_-])", t_cell) for k in work_keys):
            return True
        if _FULLTEXT_ATTEMPT_TAG_RE.search(t_cell) and (
            (cid_low and cid_low != "?" and re.search(rf"(?<![a-z0-9]){re.escape(cid_low)}(?![a-z0-9])", t_cell))
            or any(re.search(rf"(?<![a-z0-9./_-]){re.escape(k)}(?![a-z0-9./_-])", q_cell) for k in work_keys)
        ):
            return True
        if q_cell:
            q_stripped = _strip_url(q_cell)
            if any(needle in q_stripped for needle in oa_urls):
                return True
            if any(re.search(rf"(?<![a-z0-9]){re.escape(p.lower())}(?![0-9])", q_cell) for p in pmcids):
                return True
            if any(
                ("arxiv" in q_cell or "arxiv" in s_cell)
                and re.search(rf"/(?:pdf|abs|html)/{re.escape(a.lower())}(?:v\d+)?(?:\.pdf)?(?:$|[?#\s])", q_cell)
                for a in arxiv_ids
            ):
                return True
    return False


def _warn_unattempted_oa_fulltext(
    appendix_dir: Path, sources_rows: list[dict[str, str]], warnings: list[str]
) -> None:
    """Warn (P3-PAPER) when an (abstract only) literature row has unattempted OA arXiv/PMC full text."""
    papers_csv = appendix_dir / "papers.csv"
    if not sources_rows or not is_confined(papers_csv, appendix_dir) or not papers_csv.is_file():
        return
    paper_rows = _read_csv_dict(papers_csv, appendix_dir)
    if not paper_rows:
        return
    papers_by_key: dict[str, dict[str, str]] = {}
    for prow in paper_rows:
        for k in provider_base.all_record_keys(prow):
            papers_by_key.setdefault(k, prow)
        p_doi = (prow.get("doi") or "").strip()
        if p_doi:
            norm = provider_base.normalize_doi(p_doi) or provider_base.record_key(p_doi) or p_doi.lower()
            papers_by_key[norm] = prow

    failed_attempts = [
        arow
        for arow in _read_csv_dict(appendix_dir / "data_attempts.csv", appendix_dir)
        if (out := (arow.get("outcome") or "").strip().lower())
        and out not in _OK_ATTEMPT_OUTCOMES
        and not out.startswith("http 2")
    ]

    for srow in sources_rows:
        if (srow.get("kind") or "").strip().lower() != "literature":
            continue
        if not _ABSTRACT_ONLY_RE.search(srow.get("source_title") or ""):
            continue
        doi_key = provider_base.key_from_row(srow) or provider_base.normalize_doi(srow.get("url") or "")
        if not doi_key:
            continue
        matched_paper = papers_by_key.get(doi_key)
        if matched_paper is None or (matched_paper.get("is_oa") or "").strip().lower() != "true":
            continue
        pmc_direct = (matched_paper.get("pmcid") or "").strip()
        tokens = [
            tok.strip()
            for field in (
                matched_paper.get("doi") or "",
                matched_paper.get("oa_url") or "",
                matched_paper.get("oa_urls") or "",
                matched_paper.get("alt_ids") or "",
            )
            for tok in field.split(";")
            if tok.strip()
        ]
        pmcids = [p for p in (provider_base.normalize_pmcid(t) for t in [pmc_direct, *tokens]) if p]
        arxiv_ids = [a for a in (provider_base.arxiv_id_from_doi(t) for t in tokens) if a]
        if not (pmc_direct or pmcids or arxiv_ids):
            continue
        oa_urls = {
            _strip_url(u)
            for u in tokens
            if u.startswith(("http://", "https://"))
            and (provider_base.normalize_pmcid(u) or provider_base.arxiv_id_from_doi(u))
        }
        work_keys = provider_base.all_record_keys(matched_paper) | {doi_key.lower()}
        cid = (srow.get("claim_id") or "?").strip()
        if _has_failed_fulltext_attempt(cid, work_keys, pmcids, arxiv_ids, oa_urls, failed_attempts):
            continue
        doi_label = provider_base.normalize_doi(matched_paper.get("doi")) or doi_key
        warnings.append(
            f"Source '{cid}' ({doi_label}) is marked '(abstract only)' despite open-access arXiv/PMC availability "
            f"with no failed full-text attempt logged in appendix/data_attempts.csv."
        )


def _warn_post_output_limitation_attempts(
    report_dir: Path, appendix_dir: Path, sources_rows: list[dict[str, str]], warnings: list[str]
) -> None:
    """Warn (P0-DATA) when a limitation-style attempt is logged after output.txt with no prior attempt."""
    from datetime import timezone

    attempts_csv = appendix_dir / "data_attempts.csv"
    output_txt = appendix_dir / "output.txt"
    if not sources_rows or not is_confined(attempts_csv, report_dir) or not attempts_csv.is_file():
        return
    if not is_confined(output_txt, report_dir):
        return
    output_resolved = output_txt.resolve()
    out_dt = None
    for srow in sources_rows:
        if (srow.get("kind") or "").strip().lower() != "own-computation":
            continue
        surl = (srow.get("url") or "").strip().replace("\\", "/")
        if not surl or not (surl.startswith("file://") or "://" not in surl):
            continue
        if _local_source_path(surl, report_dir) != output_resolved:
            continue
        dt = _parse_utc((srow.get("retrieved_utc") or "").strip())
        if dt is not None and (out_dt is None or dt > out_dt):
            out_dt = dt
    if out_dt is None:
        return
    out_utc = out_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    groups: dict[str, dict[str, Any]] = {}
    for arow in _read_csv_dict(attempts_csv, report_dir):
        target_display = plain_cell((arow.get("target_series") or "").strip())
        norm_target = re.sub(r"\s+", " ", target_display).strip().lower()
        if not norm_target:
            continue
        att_dt = _parse_utc((arow.get("attempted_utc") or "").strip())
        if att_dt is None:
            continue
        grp = groups.setdefault(norm_target, {"has_prior": False, "post_lim": []})
        if att_dt <= out_dt:
            grp["has_prior"] = True
        elif (arow.get("outcome") or "").strip().lower() in {"not found", "not used"}:
            grp["post_lim"].append((att_dt, target_display))

    for norm_target in sorted(groups):
        grp = groups[norm_target]
        if grp["has_prior"] or not grp["post_lim"]:
            continue
        first_dt, first_display = min(grp["post_lim"], key=lambda item: item[0])
        att_utc = first_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        warnings.append(
            f"Data attempt for '{first_display}' in appendix/data_attempts.csv was logged after output.txt "
            f"({att_utc} > {out_utc}) with no prior attempt."
        )



def _check_header_and_verdict(ctx: ValidationContext) -> None:
    markdown_text = ctx.markdown_text
    clean_text = ctx.clean_text
    report_dir = ctx.report_dir
    errors = ctx.errors
    if HOME_PATH_RE.search(markdown_text):
        errors.append(
            "report.md contains a home-directory path (e.g. /home/<user>/…); remove it so the report does not leak "
            "the author's machine."
        )
    as_of = _as_of_date(markdown_text)
    if as_of:
        from datetime import datetime, timedelta, timezone

        as_of_dt = _parse_utc(as_of)
        if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(days=1):
            errors.append(f"As-Of Date {as_of} is in the future.")
        if report_dir is not None and as_of_dt is not None:
            start_dt, start_src = _resolve_run_start(report_dir, None, "")
            if start_src == "appendix/run.json" and as_of_dt.date() < start_dt.date():
                errors.append(
                    f"As-Of Date {as_of} is earlier than the run start {start_dt.strftime('%Y-%m-%dT%H:%M:%SZ')} "
                    f"(appendix/run.json)."
                )
    verdict_match = re.search(r"(?:Calibrated Verdict|Veredicto calibrado)\s*:?\**\s*:?\**\s*(.+)", clean_text, re.IGNORECASE)
    if verdict_match:
        n_sent, n_num = _verdict_stats(verdict_match.group(1))
        if n_sent > VERDICT_MAX_SENTENCES:
            errors.append(
                f"Calibrated Verdict has {n_sent} sentences (maximum {VERDICT_MAX_SENTENCES}); keep it abstract-style "
                f"and move detail to Section 4."
            )
        if n_num > VERDICT_MAX_NUMBERS:
            errors.append(
                f"Calibrated Verdict has {n_num} numbers (maximum {VERDICT_MAX_NUMBERS}, counting {{{{num:key}}}} "
                f"placeholders); move the rest to Section 4 tables."
            )

    ctx.as_of = as_of


def _check_sections_and_tags(ctx: ValidationContext) -> None:
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    errors = ctx.errors
    warnings = ctx.warnings
    # 1. Check all 7 required top-level section headings in order (EN or ES)
    last_pos = -1
    section_positions: dict[str, int] = {}
    for label, pattern in REQUIRED_SECTIONS:
        match = re.search(pattern, clean_text, flags=re.MULTILINE | re.IGNORECASE)
        if not match:
            errors.append(f"Missing required section: '## {label}'")
        else:
            pos = match.start()
            section_positions[label] = pos
            if pos < last_pos:
                errors.append(f"Section out of order: '## {label}' must appear after preceding sections.")
            last_pos = max(last_pos, pos)

    # 2. Check minimum substance across required sections (rejects empty/filler stubs)
    min_words_by_section = {
        "Executive Summary": 30,
        "Findings": 30,
        "Counter-Evidence & Alternative Explanations": 12,
        "Limitations & Open Questions": 12,
    }
    for label, min_words in min_words_by_section.items():
        sec_text = _extract_section_slice(clean_text, section_positions, label)
        if sec_text:
            body_lines = [ln.strip() for ln in sec_text.splitlines()[1:] if ln.strip()]
            body_words = sum(len(ln.split()) for ln in body_lines)
            if body_words < min_words:
                errors.append(
                    f"Section '## {label}' lacks substantive content "
                    f"({body_words} words; minimum {min_words} words required)."
                )

    # 3. Check global presence of canonical/localized epistemic calibration tags
    tag_count = sum(clean_text.count(tag) for tag in ALL_TAGS)
    if tag_count == 0:
        wrong = _noncanonical_tags(clean_text)
        if wrong:
            errors.append(
                f"Missing epistemic calibration tags: the report writes {', '.join(repr(w) for w in wrong[:4])}, but tags are "
                f"case-sensitive; write exactly {', '.join(repr(_canonical_spelling(w)) for w in wrong[:4])}."
            )
        else:
            errors.append(
                "Missing epistemic calibration tags: report must include canonical tags "
                "([Strong]/[Fuerte], [Moderate]/[Moderada], [Preliminary]/[Preliminar], or [Speculative]/[Especulativa])."
            )

    # 4. Check hypotheses ($H_0$ / H0 / H₀ and $H_1$ / H1 / H₁) strictly inside Section 2
    if "Framing & Hypotheses" in section_positions:
        sec2 = _extract_section_slice(clean_text, section_positions, "Framing & Hypotheses")
        has_h0 = bool(re.search(r"(\$H_0\$|\bH_0\b|\bH0\b|H₀|Null Hypothesis|Hip[oó]tesis nula)", sec2, re.IGNORECASE))
        has_h1 = bool(re.search(r"(\$H_1\$|\bH_1\b|\bH1\b|H₁|Alternative Hypothesis|Hip[oó]tesis alternativa)", sec2, re.IGNORECASE))
        if not (has_h0 and has_h1):
            errors.append(
                "Missing explicit null and alternative hypotheses (H_0 and H_1) inside Section 2 (Framing & Hypotheses)."
            )

    sources_rows, sources_cols = _load_sources_rows(report_dir)
    source_by_id = {(r.get("claim_id") or "").strip(): r for r in sources_rows if (r.get("claim_id") or "").strip()}
    tier3_titles = [
        (row.get("source_title") or "").strip().lower()
        for row in sources_rows
        if re.search(r"\bTier\s*3\b", (row.get("tier") or ""), re.IGNORECASE)
        and len((row.get("source_title") or "").strip()) >= 4
    ]

    # 5. Validate Claim-Evidence Matrix structure, column count, >=2 rows, per-row tags, and Strong+Tier3/press ban
    if "Claim-Evidence Matrix" in section_positions:
        matrix_block = _extract_section_slice(clean_text, section_positions, "Claim-Evidence Matrix")
        table_lines = [
            line.strip()
            for line in matrix_block.splitlines()
            if line.strip().startswith("|") and line.strip().endswith("|")
        ]
        if len(table_lines) < 3:
            errors.append(
                "Claim-Evidence Matrix section must contain a populated Markdown table "
                "(header, separator, and at least 2 claim-evidence rows)."
            )
        else:
            header_cells = _split_md_table_row(table_lines[0])
            if len(header_cells) < 4:
                errors.append(
                    f"Claim-Evidence Matrix table must have at least 4 columns "
                    f"(Claim, Discipline, Evidence/Tier, Confidence Tag); found {len(header_cells)}."
                )
            data_rows = [
                row
                for row in table_lines[1:]
                if not _is_separator_row(_split_md_table_row(row))
            ]
            if len(data_rows) < 2:
                errors.append(
                    f"Claim-Evidence Matrix table must contain at least 2 substantive claim rows; found {len(data_rows)}."
                )
            for row_idx, row in enumerate(data_rows, start=1):
                if not any(tag in row for tag in ALL_TAGS):
                    wrong_tags = _noncanonical_tags(row)
                    if wrong_tags:
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} writes {', '.join(repr(w) for w in wrong_tags)}; write the "
                            f"tag exactly as {', '.join(repr(_canonical_spelling(w)) for w in wrong_tags)} (tags are case-sensitive)."
                        )
                    else:
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} is missing a canonical confidence tag "
                            f"([Strong], [Moderate], [Preliminary], or [Speculative])."
                        )
                if source_by_id and any(st in row for st in STRONG_TAGS):
                    # P0-3: decided from sources.csv by claim_id, so relabelling a source in prose cannot hide it
                    row_ids = _extract_citation_ids(row)
                    known = [cid for cid in row_ids if cid in source_by_id]
                    if not row_ids:
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} is [Strong] but has no [@id] citation: "
                            f"a strong claim must cite the evidence that carries it."
                        )
                    elif known and all(_is_weak_source(source_by_id[cid]) for cid in known):
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} is [Strong] resting only on weak source(s) "
                            f"{', '.join(known)} (Tier 3, press, own-computation or abstract-only in "
                            f"appendix/sources.csv); cite an independent Tier 1/2 source or lower the tag."
                        )
                    else:
                        inherited = [
                            cid for cid in known
                            if not _is_weak_source(source_by_id[cid])
                            and _local_table_worst_tier(report_dir, source_by_id[cid]) == "Tier 3"
                        ]
                        if inherited and all(
                            _is_weak_source(source_by_id[cid]) or cid in inherited for cid in known
                        ):
                            errors.append(
                                f"Claim-Evidence Matrix row {row_idx} is [Strong] resting only on weak source(s) "
                                f"{', '.join(known)}: local table(s) {', '.join(inherited)} inherit Tier 3 through "
                                f"primary_source_id in appendix/data/sources_metadata.csv; cite an independent Tier 1/2 "
                                f"source or lower the tag."
                            )
                curated = _curated_only_ids(row, source_by_id)
                if curated:
                    limits = _extract_section_slice(clean_text, section_positions, "Limitations & Open Questions")
                    if any(st in row for st in STRONG_TAGS):
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} rests only on user-curated source(s) {', '.join(curated)}; "
                            f"a claim supported only by documents the user chose is capped at [Moderate] and labelled "
                            f"'Selection bias: user-curated corpus'."
                        )
                    elif not (SELECTION_LABEL_RE.search(row) or SELECTION_LABEL_RE.search(limits)):
                        (errors if level == 3 else warnings).append(
                            f"Claim-Evidence Matrix row {row_idx} rests only on user-curated source(s) {', '.join(curated)}; "
                            f"label it 'Selection bias: user-curated corpus' in the row or in Section 7."
                        )
                if any(st in row for st in STRONG_TAGS):
                    row_lower = row.lower()
                    is_low_tier = bool(LOW_TIER_SOURCE_RE.search(row)) or any(
                        title in row_lower for title in tier3_titles
                    )
                    if is_low_tier:
                        errors.append(
                            f"Claim-Evidence Matrix row {row_idx} pairs [Strong] with Tier 3 / press evidence, "
                            f"which violates the epistemic calibration scale."
                        )

    ctx.section_positions = section_positions
    ctx.sources_rows = sources_rows
    ctx.sources_cols = sources_cols


def _check_appendix_presence(ctx: ValidationContext) -> tuple[Path, Path]:
    appendix_dir = ctx.appendix_dir
    assert appendix_dir is not None
    report_dir = ctx.report_dir
    assert report_dir is not None
    level = ctx.level
    errors = ctx.errors
    py_files = [p for p in appendix_dir.glob("*.py") if is_confined(p, report_dir)]
    if not py_files:
        errors.append(f"Level {level} report requires at least one reproducible Python script in {appendix_dir}.")
    output_txt_path = appendix_dir / "output.txt"
    if not is_confined(output_txt_path, report_dir):
        if output_txt_path.is_symlink() or output_txt_path.exists():
            errors.append("appendix/output.txt is a symlink or resolves outside the report directory and is ignored.")
        else:
            errors.append(f"Level {level} report requires 'appendix/output.txt' with executed script output.")
    elif not output_txt_path.is_file():
        errors.append(f"Level {level} report requires 'appendix/output.txt' with executed script output.")
    sources_csv_path = appendix_dir / "sources.csv"
    if not is_confined(sources_csv_path, report_dir):
        if sources_csv_path.is_symlink() or sources_csv_path.exists():
            errors.append("appendix/sources.csv is a symlink or resolves outside the report directory and is ignored.")
        else:
            errors.append(f"Level {level} report requires 'appendix/sources.csv' logging sources and access dates.")
    elif not sources_csv_path.is_file():
        errors.append(f"Level {level} report requires 'appendix/sources.csv' logging sources and access dates.")
    else:
        raw_sources_lines = sources_csv_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        for s_lineno, s_raw_line in enumerate(raw_sources_lines, start=1):
            if not s_raw_line.strip() or not s_raw_line.replace(",", "").strip():
                errors.append(
                    f"appendix/sources.csv contains a blank row at line {s_lineno}; remove empty lines."
                )

    return output_txt_path, sources_csv_path


def _check_charts_and_numbers(ctx: ValidationContext) -> None:
    markdown_text = ctx.markdown_text
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    appendix_dir = ctx.appendix_dir
    assert level is not None and report_dir is not None and appendix_dir is not None
    charts_path = ctx.charts_path
    errors = ctx.errors
    warnings = ctx.warnings
    # V1: {{fig:id}} <-> charts.json consistency (W1: charts.json lives in the report root)
    charts_json = _find_charts_json(report_dir, appendix_dir, charts_path)
    if charts_json is None:
        # P1-6: a table-only study needs no charts.json; it is required only when the report places figures
        if FIG_MARKER_RE.search(clean_text) or charts_path is not None:
            where = charts_path if charts_path is not None else f"{report_dir / 'charts.json'} or {appendix_dir / 'charts.json'}"
            errors.append(f"Level {level} report requires charts.json: charts.json not found ({where}).")
    else:
        try:
            charts_data = json.loads(charts_json.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError) as exc:
            errors.append(f"Invalid JSON in {charts_json}: {exc}")
            charts_data = []
        if re.search(r"(?<![\w\"])-?(?:NaN|Infinity)(?![\w\"])", charts_json.read_text(encoding="utf-8", errors="replace")):
            errors.append(
                f"{charts_json.name} is not strict JSON: it contains NaN/Infinity (write with allow_nan=False and "
                f"drop or fix the non-finite values)."
            )
        if isinstance(charts_data, list) and charts_data:
            try:
                from svg_charts import validate_charts_schema

                as_of_for_charts = _as_of_date(markdown_text) or None
                for ch in charts_data:
                    errors.extend(validate_charts_schema(ch, as_of_date=as_of_for_charts))
            except ImportError:  # validator run in isolation from svg_charts.py
                pass
            try:
                from svg_charts import chart_warnings
            except ImportError:  # validator run in isolation from svg_charts.py
                chart_warnings = None  # type: ignore[assignment]
            if chart_warnings is not None:
                for ch in charts_data:
                    if isinstance(ch, dict):
                        warnings.extend(chart_warnings(ch))
            chart_ids = {str(ch.get("id") or f"fig_{i + 1}") for i, ch in enumerate(charts_data)}
            placed_figs = FIG_MARKER_RE.findall(clean_text)
            if not placed_figs:
                errors.append(
                    f"Level >= 2 report with {charts_json.name} must place figures inline using {{{{fig:id}}}} markers."
                )
            for fid in placed_figs:
                if fid not in chart_ids:
                    errors.append(f"Unknown figure marker '{{{{fig:{fid}}}}}' not found in {charts_json.name}.")
            for cid in sorted(chart_ids - set(placed_figs)):
                warnings.append(
                    f"Chart '{cid}' in {charts_json.name} is not placed inline via {{{{fig:{cid}}}}} (will render in Additional Figures)."
                )

    # W2: every {{num:key}} marker must resolve against appendix/numbers.json
    used_num_keys = sorted(set(NUM_MARKER_RE.findall(clean_text)))
    if used_num_keys:
        known_keys: set[str] = set()
        numbers_json = appendix_dir / "numbers.json"
        if not is_confined(numbers_json, report_dir):
            if numbers_json.is_symlink() or numbers_json.exists():
                errors.append("appendix/numbers.json is a symlink or resolves outside the report directory and is ignored.")
        elif numbers_json.is_file():
            try:
                loaded_nums = json.loads(numbers_json.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded_nums, dict):
                    known_keys = {str(k) for k in loaded_nums}
            except (OSError, ValueError) as exc:
                errors.append(f"Invalid JSON in appendix/numbers.json: {exc}")
        for key in used_num_keys:
            if key not in known_keys:
                errors.append(
                    f"Unresolved marker '{{{{num:{key}}}}}': key '{key}' not found in appendix/numbers.json."
                )

    _nums_data_for_checks: dict[str, Any] | None = None
    _nums_path = appendix_dir / "numbers.json"
    if is_confined(_nums_path, report_dir) and _nums_path.is_file():
        try:
            _loaded_n = json.loads(_nums_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(_loaded_n, dict):
                _nums_data_for_checks = _loaded_n
        except (OSError, ValueError):
            pass

    ctx.numbers_data = _nums_data_for_checks


def _check_sources_and_hashes(ctx: ValidationContext, sources_csv_path: Path) -> None:
    markdown_text = ctx.markdown_text
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    appendix_dir = ctx.appendix_dir
    assert level is not None and report_dir is not None and appendix_dir is not None
    run_since = ctx.run_since
    section_positions = ctx.section_positions
    _nums_data_for_checks = ctx.numbers_data
    errors = ctx.errors
    warnings = ctx.warnings
    sources_rows = ctx.sources_rows
    sources_cols = ctx.sources_cols
    # V2: In-text citations [@id] <-> sources.csv
    if sources_rows:
        valid_claim_ids = {(r.get("claim_id") or "").strip() for r in sources_rows if (r.get("claim_id") or "").strip()}
        sec4 = _extract_section_slice(clean_text, section_positions, "Findings")
        all_cited_ids = _extract_citation_ids(clean_text)
        sec4_cited_ids = _extract_citation_ids(sec4)
        sec4_has_numeric_cite = bool(NUMERIC_CITE_RE.search(sec4))
        if not sec4_cited_ids and not sec4_has_numeric_cite:
            errors.append(
                "Level >= 2 report must include in-text citations (e.g. [@C1]) in Section 4 (Findings)."
            )
        for cid in sorted(set(all_cited_ids) - valid_claim_ids):
            errors.append(f"In-text citation '[@{cid}]' does not match any claim_id in appendix/sources.csv.")
        for uncited in sorted(valid_claim_ids - set(all_cited_ids)):
            msg = f"Source '{uncited}' in appendix/sources.csv is never cited in the report text."
            (errors if level >= 3 else warnings).append(msg)

        # SRC-TIER: every tier rule matches "Tier N"; any other spelling would slip past all of them
        _canonical_tiers = {re.sub(r"\s+", " ", v).lower() for v in VALID_TIERS}
        for srow in sources_rows:
            tier_value = (srow.get("tier") or "").strip()
            if re.sub(r"\s+", " ", tier_value).lower() not in _canonical_tiers:
                errors.append(
                    f"Source '{(srow.get('claim_id') or '?').strip()}' in appendix/sources.csv has tier "
                    f"'{tier_value}'; write exactly {', '.join(VALID_TIERS)} (any other spelling bypasses the tier checks)."
                )
        # P1-5: every source row carries a valid kind
        if sources_rows and "kind" not in [c.strip() for c in sources_cols]:
            errors.append(
                "appendix/sources.csv has no kind column: add kind (data | literature | press | own-computation) "
                "to every row."
            )
        else:
            for srow in sources_rows:
                cid = (srow.get("claim_id") or "?").strip()
                kind_value = (srow.get("kind") or "").strip().lower()
                if not kind_value:
                    errors.append(f"Source '{cid}' in appendix/sources.csv has no kind.")
                elif kind_value not in VALID_KINDS:
                    errors.append(
                        f"Source '{cid}' in appendix/sources.csv has kind '{kind_value}'; "
                        f"use one of: {', '.join(VALID_KINDS)}."
                    )

        warnings.extend(check_source_domains(sources_rows))
        meta_err, meta_warn = check_source_metadata(report_dir, _as_of_date(markdown_text), level)
        errors.extend(meta_err)
        warnings.extend(meta_warn)
        _resolved_start, _run_src = _resolve_run_start(report_dir, run_since, markdown_text)
        _run_start_dt = _resolved_start if (_resolved_start is not None and "run.json" in _run_src) else None
        sel_err, sel_warn = check_selection(
            sources_rows, sources_cols, _as_of_date(markdown_text), level,
            report_dir=report_dir, run_start=_run_start_dt,
        )
        errors.extend(sel_err)
        warnings.extend(sel_warn)
        warnings.extend(check_inbox(report_dir, sources_rows))
        pre_err, pre_warn = check_preregistration(
            report_dir, clean_text, section_positions,
            level=level, run_start=_run_start_dt, numbers_data=_nums_data_for_checks,
        )
        errors.extend(pre_err)
        warnings.extend(pre_warn)
        paper_err, paper_warn = check_papers(report_dir, sources_rows, set(_extract_citation_ids(clean_text)), level, _run_start_dt)
        errors.extend(paper_err)
        warnings.extend(paper_warn)
        conj_err, conj_warn = check_conjectures(report_dir, clean_text, section_positions, sources_rows, level)
        errors.extend(conj_err)
        warnings.extend(conj_warn)
        formal_err, formal_warn = check_formal_proofs(
            report_dir, sources_rows, clean_text, section_positions, level, _run_start_dt
        )
        errors.extend(formal_err)
        warnings.extend(formal_warn)

        # V5a: manifest rows and file:// / local rows in sources.csv must verify against on-disk SHA-256
        _, saved_dl_names, saved_dl_shas = _download_proof(report_dir, include_attempts=False)
        for row_idx, srow in enumerate(sources_rows, start=1):
            is_manifest, manifest_errs = verify_manifest_row(
                report_dir, srow, saved_dl_shas, saved_dl_names
            )
            if is_manifest:
                for merr in manifest_errs:
                    if merr not in errors:
                        errors.append(merr)
                continue
            url = (srow.get("url") or "").strip()
            is_own = (srow.get("kind") or "").strip().lower() == "own-computation"
            if url and (url.startswith("file://") or "://" not in url):  # file:// or scheme-less local path
                title = srow.get("source_title") or ""
                sha_col = (srow.get("sha256") or "").strip()
                has_hash = bool(SHA_HEX_RE.search(sha_col)) or (
                    "sha256" in title.lower() and bool(SHA_HEX_RE.search(title))
                )
                if not has_hash:
                    if not is_own or sha_col:
                        errors.append(
                            f"Local source row {row_idx} ('{url}') in appendix/sources.csv must include a SHA-256 hash "
                            f"(in source_title or sha256 column)."
                        )
                else:
                    # P0-1: recompute the hash; a declared hash that no longer matches the file is an error
                    declared = _declared_sha(srow)
                    local_file = _local_source_path(url, report_dir)
                    if declared and not local_file.is_file():
                        (errors if level >= 3 else warnings).append(
                            f"'{url}' is registered in appendix/sources.csv with sha256 {declared} but was not found "
                            f"on disk."
                        )
                    elif declared:
                        actual = _file_sha256(local_file)
                        if not actual.startswith(declared):
                            errors.append(
                                f"'{url}' changed since it was registered in appendix/sources.csv: "
                                f"SHA-256 {actual[:12]} != declared {declared}."
                            )
    else:
        _resolved_start, _run_src = _resolve_run_start(report_dir, run_since, markdown_text)
        _run_start_dt = _resolved_start if (_resolved_start is not None and "run.json" in _run_src) else None
        _pre_path = appendix_dir / "preregistration.json"
        if _pre_path.is_symlink() or _pre_path.exists():
            pre_err, pre_warn = check_preregistration(
                report_dir, clean_text, section_positions,
                level=level, run_start=_run_start_dt, numbers_data=_nums_data_for_checks,
            )
            errors.extend(pre_err)
            warnings.extend(pre_warn)
        paper_err, paper_warn = check_papers(
            report_dir, sources_rows, set(_extract_citation_ids(clean_text)), level, _run_start_dt
        )
        errors.extend(paper_err)
        warnings.extend(paper_warn)
        conj_err, conj_warn = check_conjectures(report_dir, clean_text, section_positions, sources_rows, level)
        errors.extend(conj_err)
        warnings.extend(conj_warn)
        formal_err, formal_warn = check_formal_proofs(
            report_dir, sources_rows, clean_text, section_positions, level, _run_start_dt
        )
        errors.extend(formal_err)
        warnings.extend(formal_warn)

    ctx.sources_rows = sources_rows
    ctx.sources_cols = sources_cols


def _check_data_and_provenance(ctx: ValidationContext) -> tuple[Path, bool]:
    report_dir = ctx.report_dir
    appendix_dir = ctx.appendix_dir
    assert report_dir is not None and appendix_dir is not None
    sources_rows = ctx.sources_rows
    errors = ctx.errors
    warnings = ctx.warnings
    # P0-1 & R3: hashes logged by fetch_data.py are recomputed; missing logged files are flagged
    dl_csv = appendix_dir / "download_log.csv"
    if not is_confined(dl_csv, report_dir):
        if dl_csv.is_symlink() or dl_csv.exists():
            errors.append("appendix/download_log.csv is a symlink or resolves outside the report directory and is ignored.")
    elif dl_csv.is_file():
        try:
            with dl_csv.open(encoding="utf-8-sig", errors="replace", newline="") as fh:
                dl_rows = list(csv.DictReader(fh))
        except (OSError, csv.Error, UnicodeDecodeError):
            dl_rows = []
        latest_dl: dict[str, str] = {}
        for dl in dl_rows:
            fname = (dl.get("file") or "").strip()
            declared_dl = SHA_HEX_RE.search((dl.get("sha256") or "").strip())
            if fname and declared_dl:
                norm_fname = fname.replace("\\", "/")
                latest_dl[norm_fname] = declared_dl.group(0).lower()
        withheld_path = appendix_dir / WITHHELD_MANIFEST
        withheld = read_withheld(appendix_dir) if is_confined(withheld_path, report_dir) else {}
        for norm_fname, declared_sha in latest_dl.items():
            target = appendix_dir / "data" / norm_fname
            if is_confined(target, report_dir) and target.is_file():
                actual = _file_sha256(target)
                if not actual.startswith(declared_sha):
                    errors.append(
                        f"appendix/download_log.csv: '{norm_fname}' changed since it was logged: "
                        f"SHA-256 {actual[:12]} != declared {declared_sha[:12]}."
                    )
            elif (
                not norm_fname.startswith("papers/raw/")
                and withheld.get(f"data/{norm_fname}") != declared_sha
            ):
                warnings.append(
                    f"appendix/download_log.csv: '{norm_fname}' was logged as downloaded "
                    f"(SHA-256 {declared_sha[:12]}) but the file is missing from appendix/data/ "
                    f"(re-fetch it or declare withheld publisher PDFs in appendix/data/papers/EXCLUDED.csv)."
                )

    # V5b (P1-2): every file in appendix/data/ must be registered by exact relative path or declared hash
    data_dir = appendix_dir / "data"
    if is_confined(data_dir, report_dir) and data_dir.is_dir():
        registered_paths, registered_hashes = _registered_data_files(report_dir, appendix_dir, sources_rows)
        confined_data, _ = walk_confined(data_dir, report_dir)
        for fp in confined_data:
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            rel = fp.relative_to(data_dir).as_posix()
            if rel in registered_paths or f"data/{rel}" == WITHHELD_MANIFEST:
                continue
            actual = _file_sha256(fp)
            if any(actual.startswith(h) for h in registered_hashes):
                continue
            warnings.append(
                f"Orphan data file 'appendix/data/{rel}' is not logged in "
                f"appendix/download_log.csv or appendix/sources.csv."
            )

    # V5c: data_attempts.csv canonical columns check (D2)
    attempts_csv = appendix_dir / "data_attempts.csv"
    attempts_confined = is_confined(attempts_csv, report_dir)
    if not attempts_confined and (attempts_csv.is_symlink() or attempts_csv.exists()):
        errors.append("appendix/data_attempts.csv is a symlink or resolves outside the report directory and is ignored.")
    elif attempts_confined and attempts_csv.is_file():
        try:
            with attempts_csv.open(encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.reader(fh)
                header = [c.strip() for c in next(reader, [])]
            missing_cols = [c for c in CANONICAL_DATA_ATTEMPTS_COLS if c not in header]
            if missing_cols:
                errors.append(
                    f"appendix/data_attempts.csv is missing canonical column(s): {', '.join(missing_cols)}."
                )
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"Unable to read appendix/data_attempts.csv: {exc}")

    # F2: an own computation (the report's own code) can never be Tier 1 evidence
    for srow in sources_rows:
        if (srow.get("kind") or "").strip().lower() == "own-computation" and re.search(
            r"\bTier\s*1\b", srow.get("tier") or "", re.IGNORECASE
        ):
            errors.append(
                f"Source '{(srow.get('claim_id') or '?').strip()}' has kind=own-computation but tier Tier 1; "
                f"the report's own computation is not independent evidence (use Tier 2/3 or a different kind)."
            )

    # F1: source described as retrieved/full text although data_attempts.csv logs a failed attempt for its URL
    if attempts_confined and attempts_csv.is_file():
        try:
            with attempts_csv.open(encoding="utf-8", errors="replace", newline="") as fh:
                attempt_rows = list(csv.DictReader(fh))
        except (OSError, UnicodeDecodeError):
            attempt_rows = []
        ok_outcomes = {"used", "ok", "success", "succeeded", "retrieved"}
        for srow in sources_rows:
            surl = (srow.get("url") or "").strip()
            stitle = (srow.get("source_title") or "").lower()
            if not surl or not re.search(r"full[\s-]?text|open[\s-]access|retrieved", stitle):
                continue
            for arow in attempt_rows:
                outcome = (arow.get("outcome") or "").strip().lower()
                touches = surl in (arow.get("query_or_endpoint") or "") or surl in (arow.get("source_tried") or "")
                if touches and outcome and outcome not in ok_outcomes:
                    warnings.append(
                        f"Source '{(srow.get('claim_id') or '?').strip()}' is described as full text/retrieved but "
                        f"appendix/data_attempts.csv logs a failed attempt for the same URL ({surl}): "
                        f"'{arow.get('outcome')}'."
                    )
                    break

    # R6: opt-in provenance warnings for unattempted OA full text and post-output limitation attempts
    _warn_unattempted_oa_fulltext(appendix_dir, sources_rows, warnings)
    _warn_post_output_limitation_attempts(report_dir, appendix_dir, sources_rows, warnings)

    return attempts_csv, attempts_confined


def _check_gates_phase(ctx: ValidationContext) -> None:
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    appendix_dir = ctx.appendix_dir
    assert report_dir is not None and appendix_dir is not None
    section_positions = ctx.section_positions
    errors = ctx.errors
    warnings = ctx.warnings
    # P2: every subagent gate leaves a trace in appendix/gates/ (a manual record when no subagents exist)
    gates_dir = appendix_dir / "gates"
    gate_sink = errors if level == 3 else warnings
    rv_path = gates_dir / "reviewer.md"
    if is_confined(rv_path, report_dir) and rv_path.is_file():  # a reviewer gate that exists is bound to analysis.py and Challenge.lean at any level
        rv_text = rv_path.read_text(encoding="utf-8", errors="replace")
        _check_analysis_anchor(rv_text, report_dir, clean_text, section_positions, gate_sink, warnings)
        _check_formal_anchor(rv_text, report_dir, clean_text, section_positions, gate_sink)
    for gate in GATE_FILES:
        if gate == "reviewer" and level != 3:  # Reviewer #2 is dispatched at Level 3 only
            continue
        gpath = gates_dir / f"{gate}.md"
        confined_gate = is_confined(gpath, report_dir)
        readable = confined_gate and gpath.is_file()
        if not confined_gate and (gpath.is_symlink() or gpath.exists()):
            errors.append(
                f"Confinement violation: appendix/gates/{gate}.md is a symlink or resolves outside the report directory and is ignored."
            )
        gtext = gpath.read_text(encoding="utf-8", errors="replace") if readable else ""
        if not gtext.strip():
            gate_sink.append(
                f"appendix/gates/{gate}.md is missing or empty; save the {gate.replace('_', '-')} gate output "
                f"(or the manual checks that replaced it) there."
            )
            continue
        if len(gtext.strip()) < GATE_MIN_CHARS:
            gate_sink.append(
                f"appendix/gates/{gate}.md is under {GATE_MIN_CHARS} characters; save the gate's full answer, "
                f"not a placeholder."
            )
        missing = [label for label, pattern in GATE_MARKERS[gate] if not re.search(pattern, gtext, re.MULTILINE | re.IGNORECASE)]
        if missing:
            gate_sink.append(
                f"appendix/gates/{gate}.md is missing marker(s) its prompt requires: {', '.join(missing)} "
                f"(see references/agents/{gate.replace('_', '-')}.md, Output section)."
            )
        _check_gate_binding(gate, gtext, report_dir, clean_text, section_positions, gate_sink, warnings, errors=errors)
        sec7_text = _extract_section_slice(clean_text, section_positions, "Limitations & Open Questions")
        if gate == "qa":
            consistency_errs = qa_gate_consistency_errors(gtext)
            gate_sink.extend(consistency_errs)
            has_qa_pass = bool(re.search(r"^\s*QA:\s*PASS\b", gtext, re.MULTILINE | re.IGNORECASE))
            if has_qa_pass and not consistency_errs:
                if "qa-disclosure" in sec7_text:
                    gate_sink.append(
                        "Section 7 has a qa-disclosure block although appendix/gates/qa.md says QA: PASS; remove it."
                    )
            else:
                # Failed checks are accepted only through the Section 7 qa-disclosure block, which the QA
                # hash ignores, so accepting them does not make the gate stale.
                qa_failed = {
                    m.group(1)
                    for m in re.finditer(r"^\s*(\d+)[.)]?\s+FAIL\b", gtext, re.MULTILINE | re.IGNORECASE)
                }
                problems = qa_disclosure_errors(sec7_text, qa_failed)
                if problems:
                    gate_sink.append(
                        "appendix/gates/qa.md has no 'QA: PASS' line; fix the failed checks and re-run QA, or "
                        "accept them in a Section 7 <!-- qa-disclosure --> block: " + " ".join(problems)
                    )
                elif not consistency_errs:
                    warnings.append(
                        NOTICE_PREFIX + f"QA accepted with {len(qa_failed)} failed checks "
                        f"({', '.join(sorted(qa_failed))}); see appendix/gates/qa.md and Section 7."
                    )
        if gate == "source_verifier":
            gate_sink.extend(sv_gate_consistency_errors(gtext))
        if (
            gate == "source_verifier"
            and re.search(r"^\s*SOURCE-VERIFIER:\s*FAIL\b", gtext, re.MULTILINE | re.IGNORECASE)
        ):
            has_sv_cite_in_sec7 = "gates/source_verifier.md" in sec7_text
            # Each problem line `<check #> · <target_id> · ...` (with or without its own list number) must have
            # its target_id named with substantive justification in Section 7.
            sv_targets = [
                m.group(2).strip()
                for m in re.finditer(
                    r"^\s*(?:\d+[.)]\s+)?(\d+)\s*·\s*([^·\n]+?)\s*·", gtext, re.MULTILINE
                )
                if m.group(2).strip()
            ]
            unjustified = sv_unjustified_targets(sec7_text, sv_targets)
            if not (has_sv_cite_in_sec7 and sv_targets and not unjustified):
                pending = f" Missing a line for: {'; '.join(unjustified)}." if unjustified else ""
                gate_sink.append(
                    "appendix/gates/source_verifier.md ends in SOURCE-VERIFIER: FAIL; fix the problems and re-run the gate, or "
                    "cite appendix/gates/source_verifier.md in Section 7 and give each accepted problem its own line naming it, "
                    f"with a [reason-code] ({', '.join(QA_FAIL_REASON_CODES)}) and a justification.{pending}"
                )
            else:
                warnings.append(
                    NOTICE_PREFIX + f"source-verifier FAIL accepted for {len(sv_targets)} problem(s) in Section 7; "
                    f"see appendix/gates/source_verifier.md."
                )

    # C8: gate files are embedded in report.html, so they must not quote home paths or literal markers
    if is_confined(gates_dir, report_dir) and gates_dir.is_dir():
        for gpath in sorted(gates_dir.glob("*.md")):
            if not is_confined(gpath, report_dir):
                continue
            gtext = gpath.read_text(encoding="utf-8", errors="replace")
            if HOME_PATH_RE.search(gtext):
                gate_sink_any = errors if level == 3 else warnings
                gate_sink_any.append(
                    f"appendix/gates/{gpath.name} quotes a home-directory path; it is embedded in report.html, "
                    f"so report counts instead (e.g. 'home-directory paths in report.html: 0')."
                )
            non_quote_text = "\n".join(
                ln for ln in gtext.splitlines() if not re.match(r"^\s*QUOTE:", ln)
            )
            if re.search(r"\{\{(?:num|fig):", non_quote_text):
                (errors if level == 3 else warnings).append(
                    f"appendix/gates/{gpath.name} contains a literal {{{{num:…}}}}/{{{{fig:…}}}} marker; write "
                    f"'number placeholder' or 'figure marker' instead."
                )



def _check_hygiene_and_verdict_numbers(
    ctx: ValidationContext,
    output_txt_path: Path,
    attempts_csv: Path,
    attempts_confined: bool,
) -> None:
    markdown_text = ctx.markdown_text
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    appendix_dir = ctx.appendix_dir
    assert level is not None and report_dir is not None and appendix_dir is not None
    charts_path = ctx.charts_path
    run_since = ctx.run_since
    section_positions = ctx.section_positions
    errors = ctx.errors
    warnings = ctx.warnings
    # P1: a limitation cannot rest on attempts inherited from an earlier run (needs attempted_utc column)
    if attempts_confined and attempts_csv.is_file():
        try:
            with attempts_csv.open(encoding="utf-8-sig", errors="replace", newline="") as fh:
                att_reader = csv.DictReader(fh)
                att_cols = [c.strip() for c in (att_reader.fieldnames or [])]
                att_rows = list(att_reader)
        except (OSError, UnicodeDecodeError):
            att_cols, att_rows = [], []
        start, start_src = _resolve_run_start(report_dir, run_since, markdown_text)
        since = start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else ""
        if start is not None and start_src == "report date":
            warnings.append(
                "no appendix/run.json: the run start is taken from the report date (day granularity), so a failure "
                "logged earlier the same day counts as fresh; stamp the run with `local_data.py run-start` in Stage 0."
            )
        inherit_sink = errors if level == 3 else warnings
        if "attempted_utc" not in att_cols:
            inherit_sink.append(
                "appendix/data_attempts.csv has no attempted_utc column: every attempt is treated as inherited; "
                "add the column and re-run the rungs behind each limitation."
            )
        elif not since:
            warnings.append("cannot determine run start; pass --run-since YYYY-MM-DD")
        else:
            ok_out = {"used", "ok", "success", "succeeded", "retrieved"}
            limits_text = _extract_section_slice(clean_text, section_positions, "Limitations & Open Questions")
            leaning_lines = [ln for ln in limits_text.splitlines() if ln.strip()] + [
                ln for ln in clean_text.splitlines() if re.search(r"\b(?:Deferred|Diferida)\b", ln, re.IGNORECASE)
            ]
            fresh_targets: set[str] = set()
            stale_targets: dict[str, str] = {}
            for arow in att_rows:
                outcome = (arow.get("outcome") or "").strip().lower()
                if not outcome or outcome in ok_out:
                    continue
                att_target = plain_cell((arow.get("target_series") or arow.get("source_tried") or "?").strip())
                stamp = (arow.get("attempted_utc") or "").strip()
                stamp_dt = _parse_utc(stamp)
                if stamp_dt is not None and stamp_dt >= start:
                    fresh_targets.add(att_target)
                    continue
                # C3: only failures that end in a limitation (no real fallback) or that the report leans on
                fallback = (arow.get("fallback_used") or "").strip().lower()
                ends_in_limitation = not fallback or fallback.startswith(LIMITATION_FALLBACKS)
                named = _named_in_any(att_target, leaning_lines)
                if ends_in_limitation or named:
                    stale_targets.setdefault(att_target, stamp or "no date")
            for att_target, stamp in sorted(stale_targets.items()):
                if att_target in fresh_targets:
                    continue
                inherit_sink.append(
                    f"Data attempt for '{att_target}' in appendix/data_attempts.csv is inherited from an earlier run "
                    f"({stamp} < run start {since}); re-run the rung in this session before relying on the limitation."
                )

    # V6: Hygiene warnings (__pycache__, .pyc, .lake, 0-byte files)
    pycache_found = False
    lake_found = False
    confined_app, unconfined_app = walk_confined(appendix_dir, report_dir)
    for fp in unconfined_app:
        rel_app = "appendix" if fp == appendix_dir else f"appendix/{fp.relative_to(appendix_dir).as_posix()}"
        msg = (
            f"{rel_app} is a symlink and is ignored"
            if fp.is_symlink()
            else f"{rel_app} resolves outside the report directory and is ignored"
        )
        if rel_app.startswith("appendix/gates/"):
            warnings.append(msg)
        elif not any(
            m.startswith(f"{rel_app} ") and ("symlink" in m or "resolves outside" in m)
            for m in errors
        ):
            errors.append(msg)
    for fp in confined_app:
        if "__pycache__" in fp.parts or fp.suffix == ".pyc":
            pycache_found = True
            continue
        if ".lake" in fp.parts:
            lake_found = True
            continue
        if fp.is_file() and fp.stat().st_size == 0:
            warnings.append(f"0-byte file detected in appendix: 'appendix/{fp.relative_to(appendix_dir).as_posix()}'.")
    if pycache_found:
        warnings.append(
            "Python bytecode artifacts (__pycache__ / .pyc) found in appendix/; run scripts with 'python3 -B'."
        )
    if lake_found:
        warnings.append(
            "Lean build cache (.lake/) found in appendix/; remove it or re-run formal_math.py check."
        )

    # P11: Optional verdict-number cross-check against appendix/output.txt
    output_txt = appendix_dir / "output.txt"
    output_confined = is_confined(output_txt, report_dir)
    if output_confined and output_txt.is_file() and "{{num:" not in markdown_text:
        vm = re.search(r"(?:Calibrated Verdict|Veredicto calibrado)\s*:\**\s*(.+)", clean_text, re.IGNORECASE)
        if vm:
            out_text = output_txt.read_text(encoding="utf-8", errors="replace")
            verdict_nums = re.findall(r"\b\d+(?:[.,]\d+)?\b", vm.group(1))
            missing_nums = [
                n for n in verdict_nums
                if len(n) >= 2 and n not in out_text and n.replace(",", ".") not in out_text
            ]
            if missing_nums:
                warnings.append(
                    f"Calibrated Verdict number(s) not found literally in appendix/output.txt: {', '.join(missing_nums[:5])}."
                )

    # P3/C5: figures that come from output.txt should come through {{num:key}} (numbers.json), not be retyped
    if output_confined and output_txt.is_file():
        out_txt = output_txt.read_text(encoding="utf-8", errors="replace")

        def _typed_from_output(section_text: str, pattern: re.Pattern[str]) -> set[str]:
            body = re.sub(r"^#{1,6}\s.*$|\[@[^\]]+\]|\{\{[^}]+\}\}", "", section_text, flags=re.MULTILINE)
            body = SECTION_REF_RE.sub("", body)
            return {
                t
                for t in pattern.findall(body)
                if not re.fullmatch(r"(?:19|20)\d\d", t)
                and re.search(rf"(?<![\d.,]){re.escape(t)}(?!\d)", out_txt)
            }

        summary = _extract_section_slice(clean_text, section_positions, "Executive Summary")
        typed_summary = _typed_from_output(summary, SUMMARY_NUM_RE)
        if len(typed_summary) >= MIN_TYPED_SUMMARY and not NUM_MARKER_RE.search(summary):
            (errors if level == 3 else warnings).append(
                f"Calibrated Verdict / Section 1 retypes {len(typed_summary)} figure(s) from appendix/output.txt "
                f"({', '.join(sorted(typed_summary)[:4])}) and uses no {{{{num:key}}}} placeholder; export them to "
                f"appendix/numbers.json and write {{{{num:key}}}}."
            )

        findings = _extract_section_slice(clean_text, section_positions, "Findings")
        typed = _typed_from_output(findings, HARDCODED_NUM_RE)
        used = len(NUM_MARKER_RE.findall(markdown_text))
        if len(typed) >= MIN_TYPED_NUMBERS and used / (used + len(typed)) < MIN_MARKER_SHARE:
            warnings.append(
                f"numbers.json coverage is low: {len(typed)} number(s) in Section 4 appear in appendix/output.txt "
                f"but only {used} {{{{num:key}}}} marker(s) are used (e.g. {', '.join(sorted(typed)[:3])}); "
                f"write them as {{{{num:key}}}} so the text follows the analysis."
            )

        # M25: numeric closure on Section 4 tables (catch fabricated stats absent from output.txt/numbers.json)
        _nums_for_closure: dict[str, Any] | None = None
        _nf = appendix_dir / "numbers.json"
        if is_confined(_nf, report_dir) and _nf.is_file():
            try:
                _ln = json.loads(_nf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(_ln, dict):
                    _nums_for_closure = _ln
            except (OSError, ValueError):
                pass
        nc_err, nc_warn = check_numeric_closure(clean_text, section_positions, out_txt, _nums_for_closure, level)
        errors.extend(nc_err)
        warnings.extend(nc_warn)
        _charts_file = _find_charts_json(report_dir, appendix_dir, charts_path)
        if _charts_file is not None:
            try:
                _charts_loaded = json.loads(_charts_file.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                _charts_loaded = None  # reported by the charts.json checks above
            cc_err, cc_warn = check_caption_closure(_charts_loaded, out_txt, _nums_for_closure, level)
            errors.extend(cc_err)
            warnings.extend(cc_warn)



def _check_epistemic_closures(ctx: ValidationContext) -> None:
    clean_text = ctx.clean_text
    level = ctx.level
    report_dir = ctx.report_dir
    section_positions = ctx.section_positions
    errors = ctx.errors
    # 7. Level 3 Reviewer #2 Disposition Table & Deferred -> Data Attempts cross-check
    if level == 3:
        has_r2_heading = bool(
            re.search(
                r"(?:Reviewer\s*#?2|Revisor\s*#?2|Disposition|Disposici[oó]n)",
                clean_text,
                re.IGNORECASE,
            )
        )
        has_r2_action = bool(
            re.search(
                r"\|\s*[`*]{0,2}(?:Fixed|Refuted|Deferred|Corregida|Refutada|Diferida)[`*]{0,2}\b",
                clean_text,
                re.IGNORECASE,
            )
        )
        if not (has_r2_heading and has_r2_action):
            errors.append(
                "Level 3 report requires a Reviewer #2 Disposition table recording each critique "
                "and its action (Fixed / Refuted / Deferred)."
            )
        reviewer_gate = report_dir / "appendix" / "gates" / "reviewer.md" if report_dir is not None else None
        if reviewer_gate is not None and report_dir is not None and is_confined(reviewer_gate, report_dir) and reviewer_gate.is_file():
            rv_text = reviewer_gate.read_text(encoding="utf-8", errors="replace")
            expected_nums = reviewer_item_numbers(rv_text)
            sec5_text = _extract_section_slice(clean_text, section_positions, "Counter-Evidence & Alternative Explanations")
            entries = disposition_entries(sec5_text)  # count action rows only in Section 5, where the table belongs
            if expected_nums:
                if len(entries) != len(expected_nums):
                    errors.append(
                        f"Reviewer #2 raised {len(expected_nums)} item(s) in appendix/gates/reviewer.md but the Disposition Table has "
                        f"{len(entries)} row(s) with an action; give every critique its own row (Fixed / Refuted / Deferred)."
                    )
                if entries:
                    unnumbered = sum(1 for n, _ in entries if n is None)
                    got_nums = [n for n, _ in entries if n is not None]
                    dups = sorted({n for n in got_nums if got_nums.count(n) > 1})
                    missing_nums = sorted(set(expected_nums) - set(got_nums))
                    extra_nums = sorted(set(got_nums) - set(expected_nums))
                    if unnumbered or dups or sorted(got_nums) != sorted(expected_nums):
                        parts: list[str] = []
                        if unnumbered:
                            parts.append(f"unnumbered row(s): {unnumbered}")
                        if dups:
                            parts.append(f"duplicate critique(s): {', '.join(str(x) for x in dups)}")
                        if missing_nums:
                            parts.append(f"missing critique(s): {', '.join(str(x) for x in missing_nums)}")
                        if extra_nums:
                            parts.append(f"unexpected critique(s): {', '.join(str(x) for x in extra_nums)}")
                        errors.append(
                            f"Reviewer #2 Disposition Table does not match critique numbers 1-to-1 ({'; '.join(parts)}); "
                            f"give every critique in appendix/gates/reviewer.md its own numbered row."
                        )
                    empty_ev = [
                        f"#{n}" if n is not None else f"row {idx}"
                        for idx, (n, ev) in enumerate(entries, start=1)
                        if sum(ch.isalnum() for ch in ev) < 3
                    ]
                    if empty_ev:
                        errors.append(
                            f"Reviewer #2 Disposition Table has empty evidence/resolution for critique(s): "
                            f"{', '.join(empty_ev)}; explain what changed or why each critique was refuted/deferred."
                        )

        has_deferred = bool(
            re.search(
                r"\|\s*[`*]{0,2}(?:Deferred|Diferida)[`*]{0,2}\b",
                clean_text,
                re.IGNORECASE,
            )
        )
        if has_deferred:
            has_attempts_file = (
                report_dir is not None
                and is_confined(report_dir / "appendix" / "data_attempts.csv", report_dir)
                and (report_dir / "appendix" / "data_attempts.csv").is_file()
            )
            sec3 = _extract_section_slice(clean_text, section_positions, "Methodology & Evidence Standards")
            has_attempts_table = bool(
                re.search(r"(?:Data\s+Attempts|Intentos\s+de\s+datos|Source\s+Tried|Fuente\s+probada)", sec3, re.IGNORECASE)
            )
            if not (has_attempts_file or has_attempts_table):
                errors.append(
                    "Level 3 report marks Reviewer #2 critique(s) as Deferred/Diferida without a logged "
                    "'appendix/data_attempts.csv' or Data Attempts table in Section 3."
                )



def validate_report_full(
    markdown_text: str,
    *,
    level: int | None = None,
    report_dir: Path | None = None,
    charts_path: Path | None = None,
    run_since: str | None = None,
) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a Heurisma markdown report."""
    if not markdown_text or not markdown_text.strip():
        return ["Report is empty. All 7 required Heurisma sections must be present."], []

    ctx = build_validation_context(
        markdown_text,
        level=level,
        report_dir=report_dir,
        charts_path=charts_path,
        run_since=run_since,
    )
    _check_header_and_verdict(ctx)
    _check_sections_and_tags(ctx)

    if ctx.level is not None and ctx.level >= 2 and ctx.report_dir is not None and ctx.appendix_dir is not None:
        if not ctx.appendix_dir.is_dir():
            ctx.errors.append(f"Level {ctx.level} report requires an 'appendix/' directory at {ctx.appendix_dir}.")
        else:
            output_txt_path, sources_csv_path = _check_appendix_presence(ctx)
            _check_charts_and_numbers(ctx)
            _check_sources_and_hashes(ctx, sources_csv_path)
            attempts_csv, attempts_confined = _check_data_and_provenance(ctx)
            _check_gates_phase(ctx)
            _check_hygiene_and_verdict_numbers(ctx, output_txt_path, attempts_csv, attempts_confined)

    doc_errs, doc_warns = check_documents(ctx.report_dir, ctx.clean_text, ctx.sources_rows, ctx.level)
    ctx.errors.extend(doc_errs)
    ctx.warnings.extend(doc_warns)

    _check_epistemic_closures(ctx)
    return ctx.errors, ctx.warnings


def validate_report(
    markdown_text: str,
    *,
    level: int | None = None,
    report_dir: Path | None = None,
    charts_path: Path | None = None,
    run_since: str | None = None,
) -> list[str]:
    """Return a list of validation error strings for a Heurisma markdown report (empty list = valid)."""
    errors, _ = validate_report_full(
        markdown_text, level=level, report_dir=report_dir, charts_path=charts_path, run_since=run_since
    )
    return errors


REPRODUCED_FILES = ("appendix/output.txt", "appendix/numbers.json")
# Sealed artifacts that analysis.py must NOT rewrite: --reproduce compares them unchanged so a re-seal on every run
# (e.g. re-running `conjecture.py discover` inside analysis.py) is detected.
SEALED_ARTIFACTS = (
    "appendix/conjectures.json",
    "appendix/preregistration.json",
    "appendix/formal_proofs.csv",
)


def _extract_analysis_command(raw: str) -> str:
    """Extract the ``python* … analysis.py`` command from a README line or an inline code span.

    Stops right after ``analysis.py`` plus at most a bounded run of option/path arguments and an optional
    ``> target`` redirect, so trailing prose is never captured as arguments. Double-backtick and
    single-backtick code spans are treated the same.
    """
    line = re.sub(r"^(?:(?:[-*+]|\d+[.)])\s+)?(?:\$\s*)?", "", raw.strip())
    tokens = line.split()
    if not tokens or not tokens[0].startswith("python"):
        return ""
    try:
        script_idx = next(i for i, t in enumerate(tokens) if t.endswith("analysis.py"))
    except StopIteration:
        return ""
    out = tokens[: script_idx + 1]
    rest = tokens[script_idx + 1 :]
    redirect = None
    if ">" in rest:
        gi = rest.index(">")
        redirect = rest[gi:]
        rest = rest[:gi]
    for t in rest[:4]:
        if t.startswith("-") or "/" in t or re.search(r"\.(?:py|csv|json|xlsx|txt)$", t):
            out.append(t)
        else:
            break
    if redirect:
        out.extend(redirect[:2])
    return " ".join(out)


def _readme_analysis_command(report_dir: Path) -> str:
    readme = report_dir / "appendix" / "README.md"
    if not is_confined(readme, report_dir) or not readme.is_file():
        return ""
    text = readme.read_text(encoding="utf-8", errors="replace")
    # 1. Prefer inline code spans (single or double backticks) anywhere in a line (including numbered lists)
    for line in text.splitlines():
        if line.strip().startswith("```"):
            continue
        for span in re.findall(r"`{1,2}([^`\n]+?)`{1,2}", line):
            cmd = _extract_analysis_command(span)
            if cmd:
                return cmd
    # 2. Fallback: bare/list-prefixed lines without backticks
    for line in text.splitlines():
        if line.strip().startswith("```"):
            continue
        cmd = _extract_analysis_command(line)
        if cmd:
            return cmd
    return ""


# Host variables report code may see under --reproduce (plus HEURISMA_OFFLINE=1); everything else is dropped.
# SYSTEMROOT/COMSPEC/WINDIR keep Windows interpreters (including nested multiprocessing children) able to start;
# USERPROFILE and PATHEXT let Path.home() and shutil.which() work on Windows.
REPRODUCE_ENV_ALLOW = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "PYTHONUTF8",
    "PYTHONHASHSEED",
    "USERPROFILE",
    "PATHEXT",
)


def _reproduce_env() -> dict[str, str]:
    """The reduced environment for --reproduce: the allowlisted host variables that are set, plus offline mode."""
    import os

    env: dict[str, str] = {}
    for key in REPRODUCE_ENV_ALLOW:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["HEURISMA_OFFLINE"] = "1"
    return env


def _reproduce_worker(
    work_str: str,
    script_rel: str,
    script_args: list[str],
    out_file: str,
    err_file: str,
    scripts_dir: str,
    env: dict[str, str],
) -> None:
    """Execute a verified appendix/analysis.py inside a child Python process (compatible with fork, spawn, and -I).

    The child's environment is replaced by ``env`` before any report code runs. Popping keys also unsets them at
    the OS level, so processes the script starts itself (e.g. a nested ``multiprocessing.Pool``) inherit only
    ``env``. This is environment hygiene, not a sandbox: the script keeps the user's file and network access.
    """
    import importlib.util
    import io
    import os

    # Bounded exception to the bare os.environ rule (see tests/test_security_scanner_guard.py).
    for key in list(os.environ.keys()):
        os.environ.pop(key, None)
    os.environ.update(env)
    os.chdir(work_str)
    sys.dont_write_bytecode = True
    script_path = Path(work_str) / script_rel
    sys.path[:] = [str(script_path.parent), scripts_dir, *[p for p in sys.path if p]]
    sys.argv[:] = [script_rel, *script_args]
    out_buf = io.BytesIO()
    err_buf = io.BytesIO()
    sys.stdout = io.TextIOWrapper(out_buf, encoding="utf-8", write_through=True)
    sys.stderr = io.TextIOWrapper(err_buf, encoding="utf-8", write_through=True)
    code = 0
    try:
        spec = importlib.util.spec_from_file_location("__main__", str(script_path))
        if spec is None or spec.loader is None:
            sys.stderr.write(f"cannot load {script_rel}\n")
            code = 1
        else:
            mod = importlib.util.module_from_spec(spec)
            mod.__spec__ = None  # allows nested multiprocessing.Pool under spawn to resolve __main__.__file__
            sys.modules["__main__"] = mod
            spec.loader.exec_module(mod)
    except SystemExit as exc:
        if exc.code is None or exc.code == 0:
            code = 0
        elif isinstance(exc.code, int):
            code = exc.code
        else:
            sys.stderr.write(f"{exc.code}\n")
            code = 1
    except BaseException as exc:  # noqa: BLE001
        sys.stderr.write(f"{type(exc).__name__}: {exc}\n")
        code = 1
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except OSError:
            pass
        Path(out_file).write_bytes(out_buf.getvalue())
        Path(err_file).write_bytes(err_buf.getvalue())
    raise SystemExit(code)


def _parse_reproduce_command(
    cmd: str, *, allow_any_appendix_script: bool
) -> tuple[str, list[str], str | None] | str:
    """Parse and statically validate one reproduction step command; return ``(script_rel, args, redirect)`` or error."""
    import shlex

    try:
        tokens = shlex.split(cmd)
    except ValueError as exc:
        return f"reproduce: cannot parse the command ({exc})."
    redirect: str | None = None
    if ">" in tokens:
        if tokens.count(">") > 1:
            return "reproduce: at most one '>' redirect is allowed per command."
        i = tokens.index(">")
        after = tokens[i + 1 :]
        if not after or len(after) > 1:
            return "reproduce: redirect '>' must be followed by a single relative output path."
        redirect = after[0]
        tokens = tokens[:i]
        redir = Path(redirect)
        if redir.is_absolute() or redirect.startswith(("/", "\\")) or ".." in redir.parts:
            return "reproduce: the redirect target must stay inside the report folder (relative path, no '..')."
    if not tokens or not tokens[0].startswith("python"):
        return "reproduce: unsupported command; use 'python3 -B appendix/analysis.py [args] [> appendix/output.txt]'."
    idx = 1
    while idx < len(tokens) and tokens[idx] == "-B":
        idx += 1
    if idx >= len(tokens) or tokens[idx].startswith("-"):
        return "reproduce: unsupported command; use 'python3 -B appendix/analysis.py [args] [> appendix/output.txt]'."
    script_rel = tokens[idx].replace("\\", "/")
    script_args = tokens[idx + 1 :]
    script_p = Path(script_rel)
    if script_p.is_absolute() or script_rel.startswith(("/", "\\")) or ".." in script_p.parts:
        return f"reproduce: script path '{script_rel}' must stay inside appendix/."
    if allow_any_appendix_script:
        if not script_rel.endswith(".py"):
            return f"reproduce: pipeline step '{script_rel}' must run a Python (.py) script inside appendix/."
    elif not script_rel.endswith("analysis.py"):
        return "reproduce: the command does not run an analysis.py script."
    return script_rel, script_args, redirect


def _load_reproduce_pipeline(report_dir: Path) -> tuple[list[str], list[str]] | str:
    """Parse and validate opt-in ``appendix/reproduce.json``; return ``(steps, outputs)`` or an error string."""
    repro_path = report_dir / "appendix" / "reproduce.json"
    if repro_path.is_symlink():
        return "reproduce: appendix/reproduce.json cannot be a symlink."
    if not is_confined(repro_path, report_dir):
        return "reproduce: appendix/reproduce.json must stay inside appendix/."
    try:
        data = json.loads(repro_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return f"reproduce: cannot parse appendix/reproduce.json ({exc})."
    if not isinstance(data, dict):
        return "reproduce: appendix/reproduce.json must be a JSON object with a 'steps' list."
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps or not all(isinstance(s, str) and s.strip() for s in raw_steps):
        return "reproduce: appendix/reproduce.json 'steps' must be a non-empty list of command strings."
    raw_outputs = data.get("outputs", [])
    if raw_outputs is None:
        raw_outputs = []
    if not isinstance(raw_outputs, list) or not all(isinstance(o, str) and o.strip() for o in raw_outputs):
        return "reproduce: appendix/reproduce.json 'outputs' must be a list of relative paths under appendix/."
    outputs: list[str] = []
    for item in raw_outputs:
        raw = item.strip().replace("\\", "/")
        p = Path(raw)
        if p.is_absolute() or raw.startswith(("/", "\\")) or ".." in p.parts:
            return f"reproduce: appendix/reproduce.json output '{item}' must be a relative path under appendix/ (no '..')."
        norm = p.as_posix()
        if not norm.startswith("appendix/") or len(p.parts) < 2:
            return f"reproduce: appendix/reproduce.json output '{item}' must stay inside appendix/."
        if norm not in outputs:
            outputs.append(norm)
    return [s.strip() for s in raw_steps], outputs


def reproduce(report_dir: Path, command: str | None = None, timeout: int = 300) -> list[str]:
    """Re-run appendix/analysis.py (or opt-in appendix/reproduce.json pipeline) in a temporary copy and compare artifacts.

    When ``command`` is None and ``appendix/reproduce.json`` exists, every step in ``steps`` is executed in order
    through the confined ``_reproduce_worker`` (``multiprocessing.Process`` + ``importlib``, no subprocess), and any
    declared ``outputs`` are compared alongside ``appendix/output.txt``, ``appendix/numbers.json``, ``charts.json``,
    and all sealed artifacts (``conjectures*.json``, ``preregistration.json``, ``formal_proofs.csv``, and
    ``formal/*/verify.json``). Otherwise the single command from ``appendix/README.md`` or ``command`` is run.
    NOTE: this executes the report's own scripts; use it on reports you trust.
    """
    import hashlib
    import multiprocessing
    import shutil
    import tempfile

    orig_appendix = report_dir / "appendix"
    if orig_appendix.is_symlink():
        return [f"reproduce: {APPENDIX_LINK_MESSAGE}"]
    if orig_appendix.exists() and not is_confined(orig_appendix, report_dir):
        return ["reproduce: appendix resolves outside the report directory and is ignored"]
    repro_json = orig_appendix / "reproduce.json"
    use_pipeline = command is None and (repro_json.is_file() or repro_json.is_symlink())
    declared_outputs: list[str] = []
    parsed_steps: list[tuple[str, list[str], str | None]] = []

    if use_pipeline:
        loaded = _load_reproduce_pipeline(report_dir)
        if isinstance(loaded, str):
            return [loaded]
        step_cmds, declared_outputs = loaded
        for step_cmd in step_cmds:
            parsed = _parse_reproduce_command(step_cmd, allow_any_appendix_script=True)
            if isinstance(parsed, str):
                return [parsed]
            parsed_steps.append(parsed)
    else:
        cmd = command or _readme_analysis_command(report_dir)
        if not cmd:
            return ["reproduce: no analysis.py command found in appendix/README.md (pass --reproduce-cmd '…')."]
        parsed = _parse_reproduce_command(cmd, allow_any_appendix_script=False)
        if isinstance(parsed, str):
            return [parsed]
        parsed_steps.append(parsed)

    for script_rel, _, _ in parsed_steps:
        orig_script = report_dir / script_rel
        if orig_script.is_symlink() or not is_confined(orig_script, report_dir):
            return [f"reproduce: {script_rel} is a symlink escaping the report directory."]
        if not is_confined(orig_script, orig_appendix):
            return [f"reproduce: script path '{script_rel}' must stay inside appendix/."]

    # copytree(symlinks=True) would carry links into the workspace, where report code could follow them to
    # host files. Refuse every symlink or junction anywhere under report_dir before copying.
    _, unconfined_entries = walk_confined(report_dir, report_dir)
    if unconfined_entries:
        bad = unconfined_entries[0]
        if bad == report_dir:
            return ["reproduce: report directory is a symlink or resolves outside the confined root directory."]
        rel_fp = bad.relative_to(report_dir).as_posix()
        if bad.is_symlink():
            return [f"{rel_fp} is a symlink; --reproduce refuses it."]
        return [f"{rel_fp} resolves outside the confined root directory; --reproduce refuses it."]

    errors: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        work = tmp_path / "run"
        shutil.copytree(report_dir, work, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        work_appendix = work / "appendix"

        validated_steps: list[tuple[str, list[str], Path | None]] = []
        for script_rel, script_args, redirect in parsed_steps:
            script_path = work / script_rel
            if not is_confined(script_path, work_appendix):
                return [f"reproduce: script path '{script_rel}' must stay inside appendix/."]
            resolved_script = script_path.resolve()
            if not resolved_script.is_file():
                return [f"reproduce: script '{script_rel}' not found inside appendix/."]
            if use_pipeline:
                if resolved_script.suffix != ".py":
                    return [f"reproduce: script '{script_rel}' must be a .py file inside appendix/."]
            elif resolved_script.name != "analysis.py":
                return [f"reproduce: script '{script_rel}' not found inside appendix/."]

            redirect_target: Path | None = None
            if redirect:
                candidate = work / redirect
                if candidate.is_symlink():
                    return [f"reproduce: redirect path '{redirect}' cannot be a symlink."]
                if not is_confined(candidate, work):
                    return [f"reproduce: redirect path '{redirect}' escapes the temporary workspace."]
                redirect_target = candidate
            validated_steps.append((script_rel, script_args, redirect_target))

        for out_rel in declared_outputs:
            orig_out = report_dir / out_rel
            work_out = work / out_rel
            if orig_out.is_symlink() or work_out.is_symlink():
                return [f"reproduce: declared output '{out_rel}' cannot be a symlink."]
            if orig_out.is_dir() or work_out.is_dir():
                return [f"reproduce: declared output '{out_rel}' must be a file, not a directory."]
            if not is_confined(work_out, work_appendix):
                return [f"reproduce: declared output '{out_rel}' must stay inside appendix/."]

        reproduced = list(REPRODUCED_FILES)
        charts_json = _find_charts_json(report_dir, report_dir / "appendix")
        if charts_json is not None:
            charts_rel = charts_json.relative_to(report_dir).as_posix()
            if charts_rel not in reproduced:
                reproduced.append(charts_rel)
        for rel in reproduced + [o for o in declared_outputs if o not in reproduced]:
            target = work / rel
            if target.is_file() or target.is_symlink():
                target.unlink(missing_ok=True)

        scripts_dir = str(Path(__file__).resolve().parent)
        child_env = _reproduce_env()
        for step_idx, (script_rel, script_args, redirect_target) in enumerate(validated_steps):
            out_file = tmp_path / f"repro_stdout_{step_idx}.bin"
            err_file = tmp_path / f"repro_stderr_{step_idx}.bin"
            proc = multiprocessing.Process(
                target=_reproduce_worker,
                args=(str(work), script_rel, script_args, str(out_file), str(err_file), scripts_dir, child_env),
            )
            proc.start()
            proc.join(timeout)
            if proc.is_alive():
                proc.terminate()
                proc.join(5)
                if proc.is_alive() and hasattr(proc, "kill"):
                    proc.kill()
                    proc.join(5)
                return [f"reproduce: {script_rel} failed (timed out after {timeout}s)."]

            stdout_bytes = out_file.read_bytes() if out_file.is_file() else b""
            stderr_bytes = err_file.read_bytes() if err_file.is_file() else b""
            if proc.exitcode != 0:
                err_text = (stderr_bytes or stdout_bytes).decode("utf-8", errors="replace").strip()
                tail = err_text.splitlines()[-1:] or [""]
                return [f"reproduce: {script_rel} failed (exit {proc.exitcode}): {tail[0][:200]}"]
            if redirect_target is not None:
                if redirect_target.is_symlink():
                    return [
                        f"reproduce: redirect path '{redirect_target.relative_to(work).as_posix()}' "
                        f"cannot be a symlink."
                    ]
                if not is_confined(redirect_target, work):
                    return [
                        f"reproduce: redirect path '{redirect_target.relative_to(work).as_posix()}' "
                        f"escapes the temporary workspace."
                    ]
                redirect_target.parent.mkdir(parents=True, exist_ok=True)
                redirect_target.write_bytes(stdout_bytes.replace(b"\r\n", b"\n"))

        def _norm_sha(p: Path) -> str:
            return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

        repro_label = "appendix/reproduce.json" if use_pipeline else "appendix/analysis.py"
        for rel in reproduced:
            original = report_dir / rel
            if not is_confined(original, report_dir) or not original.is_file():
                continue
            regenerated = work / rel
            if not is_confined(regenerated, work) or not regenerated.is_file():
                errors.append(f"reproduce: {rel} was not regenerated by the command (add its output flag or redirect).")
                continue
            a, b = _norm_sha(original), _norm_sha(regenerated)
            if a != b:
                errors.append(f"reproduce: {rel} differs after re-running {repro_label} (sha256 {a[:12]} != {b[:12]}).")

        for rel in declared_outputs:
            if rel in reproduced:
                continue
            original = report_dir / rel
            if not is_confined(original, report_dir) or not original.is_file():
                errors.append(f"reproduce: declared output {rel} does not exist in the report directory.")
                continue
            regenerated = work / rel
            if not is_confined(regenerated, work) or not regenerated.is_file():
                errors.append(f"reproduce: {rel} was not regenerated by appendix/reproduce.json.")
                continue
            a, b = _norm_sha(original), _norm_sha(regenerated)
            if a != b:
                errors.append(f"reproduce: {rel} differs after re-running appendix/reproduce.json (sha256 {a[:12]} != {b[:12]}).")

        sealed = list(SEALED_ARTIFACTS)
        app_dir = report_dir / "appendix"
        if is_confined(app_dir, report_dir) and app_dir.is_dir():
            for conj_fp in sorted(app_dir.glob("*conjecture*.json")):
                if is_confined(conj_fp, report_dir) and conj_fp.is_file():
                    conj_rel = conj_fp.relative_to(report_dir).as_posix()
                    if conj_rel not in sealed:
                        sealed.append(conj_rel)
        formal_dir = app_dir / "formal"
        if is_confined(formal_dir, report_dir) and formal_dir.is_dir():
            confined_formal, _ = walk_confined(formal_dir, report_dir)
            for fp in confined_formal:
                if fp.name == "verify.json" and fp.is_file():
                    f_rel = fp.relative_to(report_dir).as_posix()
                    if f_rel not in sealed:
                        sealed.append(f_rel)
        for rel in sealed:
            original = report_dir / rel
            if not is_confined(original, report_dir) or not original.is_file():
                continue
            regenerated = work / rel
            if not is_confined(regenerated, work) or not regenerated.is_file() or _norm_sha(original) != _norm_sha(regenerated):
                errors.append(f"reproduce: {rel} was re-written by the command; sealed artifacts must not change on re-run.")
    return errors


def reproduce_lean(
    report_dir: Path,
    *,
    timeout: int | None = None,
    env: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """Replay kernel-verified Lean 4 proofs in a temporary copy (--reproduce-lean, or --reproduce at --level 3).

    NOTE: Executes local `lake build` (including Lean macros/lakefile); invoke only on trusted reports.
    """
    import shutil
    import tempfile

    from contracts import FORMAL_PROOFS_CSV
    import formal_math

    app_path = report_dir / "appendix"
    if app_path.is_symlink():
        return [f"reproduce: {APPENDIX_LINK_MESSAGE}"], []
    if app_path.exists() and not is_confined(app_path, report_dir):
        return ["reproduce: appendix resolves outside the report directory and is ignored"], []
    reg_path = app_path / FORMAL_PROOFS_CSV
    if not is_confined(reg_path, report_dir):
        return [f"reproduce: appendix/{FORMAL_PROOFS_CSV} is a symlink or resolves outside the report directory."], []
    if not reg_path.is_file():
        return [], []
    try:
        with reg_path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        return [f"reproduce: formal_math could not read appendix/{FORMAL_PROOFS_CSV} ({exc})."], []

    verified_by_slug: dict[str, str] = {}
    for r in rows:
        st = (r.get("status") or "").strip()
        sl = (r.get("slug") or "").strip()
        if st in ("kernel-verified", "comparator-verified") and sl and sl not in verified_by_slug:
            verified_by_slug[sl] = st
    if not verified_by_slug:
        return [], []

    formal_dir = app_path / "formal"
    if not is_confined(formal_dir, report_dir) and (formal_dir.is_symlink() or formal_dir.exists()):
        return ["reproduce: appendix/formal is a symlink or resolves outside the report directory."], []
    for slug in verified_by_slug:
        if "/" in slug or "\\" in slug or slug in (".", ".."):
            return [f"reproduce: invalid formal proof slug {slug!r} in appendix/{FORMAL_PROOFS_CSV}."], []
        proj_dir = formal_dir / slug
        for label_path in (proj_dir, proj_dir / ".lake", proj_dir / ".lake" / "build"):
            if not is_confined(label_path, report_dir) and (label_path.is_symlink() or label_path.exists()):
                rel_p = label_path.relative_to(report_dir).as_posix()
                return [f"reproduce: {rel_p} is a symlink or resolves outside the report directory."], []
        _, unconfined_proj = walk_confined(proj_dir, report_dir)
        if unconfined_proj:
            rel_p = unconfined_proj[0].relative_to(report_dir).as_posix()
            return [f"reproduce: {rel_p} is a symlink or resolves outside the report directory."], []

    eff_env = formal_math.formal_env() if env is None else dict(env)
    eff_timeout = formal_math._resolve_lean_timeout(eff_env, timeout)
    lake_bin, _ = formal_math.find_lake(eff_env)
    if lake_bin is None:
        return [], [
            f"{FORMAL_NOT_REPLAYED}: reproduce: formal_math kernel replay skipped because local `lake`/`lean` "
            "is not installed (SHA-256 and Lean AST hazard checks still ran)."
        ]

    errors: list[str] = []
    warnings: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "run"
        shutil.copytree(report_dir, work, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for slug, expected_status in verified_by_slug.items():
            # Never trust pre-built .lake/build/*.olean shipped with the report; force fresh kernel compilation.
            prebuilt = work / "appendix" / "formal" / slug / ".lake" / "build"
            if not is_confined(prebuilt, work):
                return [f"reproduce: appendix/formal/{slug}/.lake/build is a symlink or resolves outside the report directory."], []
            if prebuilt.exists():
                shutil.rmtree(prebuilt)
            try:
                res = formal_math.check_project(work / "appendix", slug, timeout=eff_timeout, env=eff_env)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"reproduce: formal_math check failed for '{slug}': {exc}")
                continue
            got_status = res.get("status")
            if got_status not in ("kernel-verified", "comparator-verified"):
                errors.append(
                    f"reproduce: formal_math check failed for '{slug}' (status={got_status!r})."
                )
            elif expected_status == "comparator-verified" and got_status != "comparator-verified":
                warnings.append(
                    f"reproduce: formal_math proof '{slug}' was registered as comparator-verified but replayed as "
                    f"{got_status!r} because `comparator` is not installed locally."
                )
    return errors, warnings


def _verdict_line(report_md: Path) -> str:
    text = report_md.read_text(encoding="utf-8", errors="replace") if report_md.is_file() else ""
    m = re.search(r"(?:Calibrated Verdict|Veredicto calibrado)\s*:?\**\s*:?\**\s*(.+)", text, re.IGNORECASE)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def diff_runs(a_dir: Path, b_dir: Path) -> list[str]:
    """Human-readable differences between two runs of the same brief: data files, numbers.json and the verdict."""
    lines: list[str] = []

    def data_map(root: Path) -> dict[str, str]:
        d = root / "appendix" / "data"
        confined_data, _ = walk_confined(d, root)
        return {
            fp.relative_to(d).as_posix(): _file_sha256(fp)
            for fp in confined_data
            if fp.is_file()
        }

    da, db = data_map(a_dir), data_map(b_dir)
    data_lines = [f"  changed  {k}  ({da[k][:12]} -> {db[k][:12]})" for k in sorted(da.keys() & db.keys()) if da[k] != db[k]]
    data_lines += [f"  added    {k}" for k in sorted(db.keys() - da.keys())]
    data_lines += [f"  removed  {k}" for k in sorted(da.keys() - db.keys())]
    if data_lines:
        lines += ["data files:"] + data_lines

    def numbers(root: Path) -> dict[str, object]:
        f = root / "appendix" / "numbers.json"
        if not is_confined(f, root):
            return {}
        try:
            data = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        except json.JSONDecodeError:
            data = {}
        return data if isinstance(data, dict) else {}

    na, nb = numbers(a_dir), numbers(b_dir)
    num_lines = [f"  {k}: {na[k]} -> {nb[k]}" for k in sorted(na.keys() & nb.keys()) if na[k] != nb[k]]
    num_lines += [f"  added    {k} = {nb[k]}" for k in sorted(nb.keys() - na.keys())]
    num_lines += [f"  removed  {k} (was {na[k]})" for k in sorted(na.keys() - nb.keys())]
    if num_lines:
        lines += ["numbers.json:"] + num_lines

    va, vb = _verdict_line(a_dir / "report.md"), _verdict_line(b_dir / "report.md")
    if va != vb:
        lines += ["verdict changed:", f"  - {va}", f"  + {vb}"]
    return lines or ["no differences between the two runs (data files, numbers.json, verdict)."]


def _json_items(messages: list[str], severity: str) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for msg in messages:
        code, file = classify_message(msg)
        items.append({"severity": severity, "code": code, "file": file, "line": None, "message": msg})
    return items


def _blocking(warnings: list[str]) -> list[str]:
    """Warnings that fail --strict: all but a recorded acceptance or a check the run could not perform."""
    return [w for w in warnings if not w.startswith((NOTICE_PREFIX, NOT_RUN_PREFIX))]


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Validate a Heurisma scientific inquiry report against structural, content, provenance, and epistemic gates."
    )
    parser.add_argument("--version", action="version", version=f"validate_report.py {__version__}")
    parser.add_argument("report_path", type=Path, help="Path to the Markdown report file to validate.")
    parser.add_argument(
        "--level",
        type=int,
        choices=(1, 2, 3),
        default=None,
        help="Optional depth level (2 checks appendix/, figures, citations, provenance; 3 also checks Reviewer #2 disposition table).",
    )
    parser.add_argument(
        "--html",
        type=Path,
        default=None,
        help="Optional path to rendered report.html to verify alongside the Markdown report.",
    )
    parser.add_argument(
        "--charts",
        type=Path,
        default=None,
        help="Optional explicit path to charts.json (default: <report dir>/charts.json, then appendix/charts.json).",
    )
    parser.add_argument(
        "--gate-hash",
        choices=GATE_FILES,
        default=None,
        help="Print the hash a gate must declare as REVIEWED-SHA256 for the current files, and exit.",
    )
    parser.add_argument(
        "--gate-header",
        choices=GATE_FILES,
        default=None,
        help="Print the gate binding header (MODE, REVIEWED-SHA256, real REVIEWED-UTC; plus ANALYSIS-SHA256 for reviewer) and exit.",
    )
    parser.add_argument(
        "--check-gate",
        choices=GATE_FILES,
        default=None,
        help="Verify format, binding hash, quotes, markers, and privacy of a single gate draft file and exit.",
    )
    parser.add_argument(
        "--gate-file",
        type=Path,
        default=None,
        help="Optional gate draft path used with --check-gate (default: appendix/gates/<gate>.md).",
    )
    parser.add_argument(
        "--mode",
        choices=("subagent", "self-review"),
        default="subagent",
        help="Gate mode used with --gate-header (default: subagent).",
    )
    parser.add_argument(
        "--run-since",
        default=None,
        metavar="YYYY-MM-DD",
        help="Start date of this run; data_attempts.csv failures older than it count as inherited "
        "(default: first ISO date in the report's first 20 lines).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat validation warnings as hard errors (exit code 1).",
    )
    parser.add_argument(
        "--reproduce",
        action="store_true",
        help="Re-run appendix/analysis.py in a temporary copy (command from appendix/README.md) and compare output.txt, "
        "numbers.json, charts.json, and the sealed artifacts (conjectures.json, preregistration.json, formal_proofs.csv, "
        "verify.json). At --level 3 it also replays registered Lean proofs (`lake build` runs the project's Lean "
        "code); see --no-reproduce-lean. Executes the report's own code: use on reports you trust.",
    )
    parser.add_argument("--reproduce-cmd", default=None, help="Override the command used by --reproduce.")
    lean_group = parser.add_mutually_exclusive_group()
    lean_group.add_argument(
        "--reproduce-lean",
        action="store_true",
        help="Replay kernel-verified Lean 4 projects via local `lake`/`lean` in a temporary copy "
        "(runs Lean build/macros). Implied by --reproduce at --level 3.",
    )
    lean_group.add_argument(
        "--no-reproduce-lean",
        action="store_true",
        help="Do not replay Lean proofs when --reproduce --level 3 would.",
    )
    parser.add_argument(
        "--diff",
        type=Path,
        default=None,
        metavar="OTHER_RUN",
        help="Compare this report folder with another run (folder or its report.md): data files, numbers.json, verdict.",
    )
    parser.add_argument(
        "--redact-home",
        action="store_true",
        help="Replace home-directory paths with ~ in everything printed (no shell filtering needed).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON object {version, passed, errors, warnings} (items: severity, code, file, line, message).",
    )
    args = parser.parse_args(argv)

    if args.redact_home:  # run on the parsed arguments: re-parsing raw argv would recurse on an abbreviation
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = _run(args)
        sys.stdout.write(redact_home(out.getvalue()))
        sys.stderr.write(redact_home(err.getvalue()))
        return code
    return _run(args)


def _run(args: argparse.Namespace) -> int:
    """Execute the command line parsed by ``main``."""
    if not args.report_path.is_file():
        print(f"Error: File not found: {args.report_path}", file=sys.stderr)
        return 1

    if args.gate_hash or args.gate_header or args.check_gate or args.diff is not None:
        run_dirs = [args.report_path.parent]
        if args.diff is not None:
            run_dirs.append(args.diff.parent if args.diff.is_file() else args.diff)
        for d in run_dirs:
            app_d = d / "appendix"
            if app_d.is_symlink():
                print(f"Error: {APPENDIX_LINK_MESSAGE}", file=sys.stderr)
                return 1
            if app_d.exists() and not is_confined(app_d, d):
                print("Error: appendix resolves outside the report directory and is ignored", file=sys.stderr)
                return 1

    if args.gate_hash:
        print(gate_hash(args.report_path.parent, args.gate_hash))
        return 0

    if args.gate_header:
        from datetime import datetime, timezone

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"MODE: {args.mode}")
        print(f"REVIEWED-SHA256: {gate_hash(args.report_path.parent, args.gate_header)}")
        print(f"REVIEWED-UTC: {now_utc}")
        if args.gate_header == "reviewer":
            anchor = executable_anchor(args.report_path.parent / "appendix")
            if anchor:
                print(f"ANALYSIS-SHA256: {anchor}")
                print("ANCHOR-SCOPE: code")
            f_anchor = _formal_anchor(args.report_path.parent)
            if f_anchor:
                print(f"FORMAL-SHA256: {f_anchor}")
        return 0

    if args.check_gate:
        gate_path = (
            args.gate_file
            if args.gate_file is not None
            else args.report_path.parent / "appendix" / "gates" / f"{args.check_gate}.md"
        )
        if args.gate_file is None and not is_confined(gate_path, args.report_path.parent):
            print(f"Error: appendix/gates/{args.check_gate}.md is a symlink or escapes the report directory.", file=sys.stderr)
            return 1
        if args.gate_file is not None:
            if gate_path.is_symlink():
                print(f"Error: {gate_path} is a symlink and is refused.", file=sys.stderr)
                return 1
            report_dir_cli = args.report_path.parent
            in_report_dir = _lexically_under(gate_path, report_dir_cli) or (
                not report_dir_cli.is_symlink() and _lexically_under(gate_path, report_dir_cli.resolve())
            )
            if in_report_dir and not is_confined(gate_path, report_dir_cli):
                print(f"Error: {gate_path} traverses a symlink or escapes the report directory.", file=sys.stderr)
                return 1
        if not gate_path.is_file():
            print(f"Error: Gate file not found: {gate_path}", file=sys.stderr)
            return 1
        draft_text = gate_path.read_text(encoding="utf-8", errors="replace")
        issues = check_gate_draft(args.report_path.parent, args.check_gate, draft_text)
        if issues:
            print(f"Gate format FAILED ({len(issues)} issue(s)) for {args.check_gate}:", file=sys.stderr)
            for idx, msg in enumerate(issues, start=1):
                print(f"  {idx}. {msg}", file=sys.stderr)
            return 1
        print(f"Gate format OK: {args.check_gate}")
        return 0

    if args.diff is not None:
        other = args.diff.parent if args.diff.is_file() else args.diff
        if not (other / "report.md").is_file():
            print(f"Error: {args.diff} is not a Heurisma run folder (no report.md).", file=sys.stderr)
            return 1
        print(f"Comparing {args.report_path.parent} with {other}")
        print("\n".join(diff_runs(args.report_path.parent, other)))
        return 0

    content = args.report_path.read_text(encoding="utf-8")
    errors, warnings = validate_report_full(
        content, level=args.level, report_dir=args.report_path.parent, charts_path=args.charts, run_since=args.run_since
    )
    if args.reproduce or args.reproduce_cmd:
        errors.extend(reproduce(args.report_path.parent, args.reproduce_cmd))
    implied_lean = bool(
        (args.reproduce or args.reproduce_cmd) and args.level == 3
        and not args.reproduce_lean and not args.no_reproduce_lean
    )
    if args.reproduce_lean or implied_lean:
        rl_err, rl_warn = reproduce_lean(args.report_path.parent)
        if implied_lean:  # nobody asked for Lean: a missing toolchain is shown, but does not fail --strict
            rl_warn = [NOT_RUN_PREFIX + w if w.startswith(FORMAL_NOT_REPLAYED) else w for w in rl_warn]
        errors.extend(rl_err)
        warnings.extend(rl_warn)
    if args.html is not None:
        report_dir_cli = args.report_path.parent
        if args.html.is_symlink() or (
            _lexically_under(args.html, report_dir_cli) and not is_confined(args.html, report_dir_cli)
        ):
            errors.append(f"{args.html.name} is a symlink or resolves outside the report directory and is ignored.")
        else:
            html_errors, html_warnings = validate_html_full(args.html)
            errors.extend(html_errors)
            warnings.extend(html_warnings)
            warnings.extend(check_html_freshness(args.html, args.report_path, args.charts))

    if args.json:
        failed = bool(errors) or (args.strict and bool(_blocking(warnings)))
        print(
            json.dumps(
                {
                    "version": __version__,
                    "passed": not failed,
                    "strict": bool(args.strict),
                    "errors": _json_items(errors, "error"),
                    "warnings": _json_items(warnings, "warning"),
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return 1 if failed else 0

    if warnings:
        print(f"Heurisma report warnings ({len(warnings)}):", file=sys.stderr)
        for idx, warn in enumerate(warnings, start=1):
            print(f"  [WARN {idx}] {warn}", file=sys.stderr)

    if errors or (args.strict and _blocking(warnings)):
        violations = list(errors) + ([f"[strict warning] {w}" for w in _blocking(warnings)] if args.strict else [])
        print(f"Heurisma report validation FAILED ({len(violations)} violation(s)):", file=sys.stderr)
        for idx, err in enumerate(violations, start=1):
            print(f"  {idx}. {err}", file=sys.stderr)
        return 1

    print(f"Heurisma report validation PASSED: {args.report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
