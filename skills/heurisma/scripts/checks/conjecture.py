"""Opt-in validator checks for data-driven symbolic conjectures (appendix/conjectures.json, code P4-CONJECTURE).

Level semantics (DIS-14): these are *opt-in* epistemic checks. At validation level 3 the
holdout-split and M59 epistemic-ceiling violations are reported as errors; at lower levels (or no
level) they are downgraded to warnings so the same checks stay informative without blocking a
shallower pass.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from checks.common import (
    _declared_sha,
    _extract_citation_ids,
    _extract_section_slice,
    _file_sha256,
    _is_separator_row,
    _split_md_table_row,
    is_confined,
)
from contracts import CONJECTURES_JSON, STRONG_TAGS

_ABOVE_PRELIMINARY_TAGS = ("[Strong]", "[Fuerte]", "[Moderate]", "[Moderada]", "[Moderado]")
_CONJECTURE_PROSE_RE = re.compile(
    r"\b(?:conjectures?\.json|conjectur(?:e|ed|al)|conjetura(?:da|do)?|"
    r"(?:discovered|conjectured|symbolic|fitted)\s+(?:scaling\s+)?(?:law|relation|equation|monomial|formula)|"
    r"(?:ley|relaci[oó]n|ecuaci[oó]n|f[oó]rmula)\s+(?:descubierta|conjeturada|simb[oó]lica))\b",
    re.IGNORECASE,
)


def _norm_path(path: str) -> str:
    """Lexically normalize a path: collapse slashes and resolve '.'/'..' segments."""
    parts: list[str] = []
    for seg in path.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            else:
                parts.append("..")
        else:
            parts.append(seg)
    return "/".join(parts)


def _location_parts(raw: str) -> tuple[str, str, str] | None:
    """Split a URL or local path into (scheme, host, path); query strings and fragments are dropped.

    scheme is '' for a plain local path; 'file', 'http', or 'https' otherwise. Returns None for
    blank input. The path is kept in full (never reduced to a basename).
    """
    s = (raw or "").strip().replace("\\", "/")
    if not s:
        return None
    s = s.split("#", 1)[0].split("?", 1)[0]
    if "://" in s:
        scheme, _, rest = s.partition("://")
        scheme = scheme.lower()
        host, _, path = rest.partition("/")
        # Drop userinfo and port from the host for a stable comparison key.
        host = host.rsplit("@", 1)[-1].split(":", 1)[0].lower()
        return (scheme, host, _norm_path(path))
    return ("", "", _norm_path(s))


def _same_discovery_data(source_row: dict[str, str], rec: dict[str, Any]) -> bool:
    cid = (source_row.get("claim_id") or "").strip()
    decl_source_ids = {str(s).strip() for s in (rec.get("source_ids") or []) if str(s).strip()}
    if cid and cid in decl_source_ids:
        return True

    # Full 64-hex SHA-256 equality (DIS-13); a prefix fallback is kept only for legacy rows that
    # declare a truncated (< 64 hex) hash.
    data_sha = str(rec.get("data_sha256") or "").strip().lower()
    src_sha = _declared_sha(source_row)
    if data_sha and src_sha:
        if len(data_sha) == 64 and len(src_sha) == 64:
            if data_sha == src_sha:
                return True
        else:
            short = src_sha if len(src_sha) < len(data_sha) else data_sha
            if short and (data_sha.startswith(short) or src_sha.startswith(short)):
                return True

    # Location comparison: same host+path (no query string) for URLs, full path (not basename)
    # for local paths.
    data_loc = _location_parts(str(rec.get("data_file") or ""))
    url_loc = _location_parts(str(source_row.get("url") or ""))
    if data_loc and url_loc:
        d_scheme, d_host, d_path = data_loc
        u_scheme, u_host, u_path = url_loc
        if d_scheme or u_scheme:
            if d_scheme == u_scheme and d_host == u_host and d_path == u_path:
                return True
        else:
            if d_path == u_path:
                return True
    return False


def _emit_independence_violation(
    target_list: list[str],
    where: str,
    kind: str,
    file_label: str,
    disc_tuple: tuple[str, ...],
) -> None:
    if kind == "own_data":
        target_list.append(
            f"{where} tags an unproved symbolic conjecture as [Strong] ({file_label}) but its only backing "
            f"is the discovery data itself ({', '.join(disc_tuple)}); cap data-driven "
            f"conjectures at [Moderate] or [Preliminary] unless backed by a kernel-verified Tier 1 "
            f"formal proof or independent Tier 1 replication data."
        )
    elif kind == "no_replication":
        target_list.append(
            f"{where} tags an unproved symbolic conjecture as [Strong] ({file_label}) without a "
            f"kernel-verified Tier 1 formal proof or independent Tier 1 replication data."
        )
    else:
        target_list.append(
            f"{where} tags an unproved symbolic conjecture as [Strong] ({file_label}); independence of the "
            f"cited data from the discovery dataset could not be verified. Re-run `conjecture.py discover` "
            f"with --source-ids to distinguish discovery sources from replication, or cap the claim at "
            f"[Moderate]/[Preliminary]."
        )


def _load_falsifier_evaluations(app_dir: Path, report_dir: Path | None = None) -> list[dict[str, Any]]:
    """Read valid JSON object lines from appendix/falsifier_evaluations.jsonl."""
    eval_path = app_dir / "falsifier_evaluations.jsonl"
    if not is_confined(eval_path, report_dir if report_dir is not None else app_dir) or not eval_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        lines = eval_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict) and obj:
            entries.append(obj)
    return entries


def _matching_evaluations(
    eval_entries: list[dict[str, Any]],
    conj_path: Path,
    rel_name: str,
    declared_sha: Any,
) -> list[dict[str, Any]]:
    """Return evaluation entries matching a sealed conjecture file by sealed_sha256 or sealed_file."""
    norm_sha = declared_sha.strip().lower() if isinstance(declared_sha, str) else ""
    matches: list[dict[str, Any]] = []
    for entry in eval_entries:
        entry_sha = str(entry.get("sealed_sha256") or "").strip().lower()
        entry_file = str(entry.get("sealed_file") or "").strip().replace("\\", "/")
        if entry_file.startswith("./"):
            entry_file = entry_file[2:]
        if (norm_sha and entry_sha and entry_sha == norm_sha) or entry_file in (conj_path.name, rel_name):
            matches.append(entry)
    return matches


def _audit_one_conjecture_file(
    report_dir: Path,
    conj_path: Path,
    rel_name: str,
    clean_text: str,
    section_positions: dict[str, int],
    sources_rows: list[dict[str, str]],
    level: int,
    errors: list[str],
    warnings: list[str],
    pending_indep: dict[tuple[str, int | None, str, tuple[str, ...]], dict[str, Any]] | None = None,
    eval_entries: list[dict[str, Any]] | None = None,
    has_multiple_conjectures: bool = False,
) -> None:
    if not is_confined(conj_path, report_dir):
        errors.append(f"{rel_name} is a symlink or resolves outside the report directory and is ignored.")
        return
    raw_text = conj_path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"(?<![\w\"])-?(?:NaN|Infinity)(?![\w\"])", raw_text):
        errors.append(
            f"{rel_name}: file is not strict JSON (contains NaN/Infinity; seal via conjecture.py with allow_nan=False)."
        )
        return

    try:
        rec = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        errors.append(f"{rel_name}: invalid JSON ({exc}).")
        return

    if not isinstance(rec, dict):
        errors.append(f"{rel_name}: root value must be a JSON object.")
        return

    declared_sha = rec.get("sha256")
    body = {k: v for k, v in rec.items() if k != "sha256"}
    expected_sha = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    if not isinstance(declared_sha, str) or declared_sha != expected_sha:
        errors.append(
            f"{rel_name}: file was edited after sealing (sha256 mismatch); re-run conjecture.py discover instead of hand-editing."
        )

    n_cand = rec.get("n_candidates_evaluated")
    if isinstance(n_cand, int) and not isinstance(n_cand, bool) and n_cand <= 1:
        warnings.append(
            f"{rel_name}: only {n_cand} non-null candidate model was evaluated; symbolic discovery comparison is uninformative."
        )

    if eval_entries:
        matched_evals = _matching_evaluations(eval_entries, conj_path, rel_name, declared_sha)
        if rec.get("beats_null") is False and any(e.get("verdict") == "passes" for e in matched_evals):
            warnings.append(
                f"{rel_name}: falsifier_evaluations.jsonl records verdict='passes' although beats_null is false."
            )
        if has_multiple_conjectures and not matched_evals:
            warnings.append(
                f"{rel_name}: sealed conjecture has no entry in appendix/falsifier_evaluations.jsonl (abandoned or unevaluated seal)."
            )

    train_count = rec.get("train_count")
    holdout_count = rec.get("holdout_count")
    sink = errors if level == 3 else warnings
    if not isinstance(holdout_count, int) or holdout_count <= 0:
        sink.append(
            f"{rel_name}: holdout_count is {holdout_count!r} (fitting on 100% of rows with no holdout validation is forbidden; require holdout_count >= 2)."
        )
    elif holdout_count < 2 or not isinstance(train_count, int) or train_count < 4:
        sink.append(
            f"{rel_name}: insufficient train/holdout split (train_count={train_count!r}, holdout_count={holdout_count!r}; require train_count >= 4 and holdout_count >= 2)."
        )

    # R1: verify sealed data_sha256 against the local data_file currently on disk
    raw_data_file = str(rec.get("data_file") or "").strip()
    data_sha = str(rec.get("data_sha256") or "").strip().lower()
    if (
        raw_data_file
        and not raw_data_file.lower().startswith(("http://", "https://"))
        and re.fullmatch(r"[0-9a-f]{64}", data_sha)
    ):
        norm_df = raw_data_file.replace("\\", "/")
        is_abs_or_drive = (
            norm_df.startswith("/")
            or norm_df.lower().startswith("file://")
            or re.match(r"^[A-Za-z]:", norm_df) is not None
            or Path(norm_df).is_absolute()
        )
        if is_abs_or_drive or ".." in Path(norm_df).parts:
            sink.append(f"{rel_name}: data_file '{raw_data_file}' escapes the report directory.")
        else:
            candidate = report_dir / norm_df
            if not is_confined(candidate, report_dir):
                sink.append(f"{rel_name}: data_file '{raw_data_file}' escapes the report directory.")
            else:
                target = candidate.resolve()
                escaped = False
                if not target.is_file() and "/appendix/" in f"/{norm_df}":
                    _, suffix = f"/{norm_df}".split("/appendix/", 1)
                    alt_rel = f"appendix/{suffix}"
                    alt_candidate = report_dir / alt_rel
                    if not is_confined(alt_candidate, report_dir):
                        sink.append(f"{rel_name}: data_file '{raw_data_file}' escapes the report directory.")
                        escaped = True
                    else:
                        alt_target = alt_candidate.resolve()
                        if alt_target.is_file():
                            target = alt_target
                if not escaped:
                    if not target.is_file():
                        sink.append(
                            f"{rel_name}: data_file '{raw_data_file}' does not exist on disk to verify data_sha256."
                        )
                    else:
                        actual = _file_sha256(target)
                        if actual != data_sha:
                            sink.append(
                                f"{rel_name}: data_file '{raw_data_file}' changed since conjecture was sealed "
                                f"(SHA-256 {actual[:12]} != sealed {data_sha[:12]}); re-run conjecture.py discover."
                            )

    raw_cands = rec.get("candidates")
    candidates: list[Any] = raw_cands if isinstance(raw_cands, list) else []
    cand_ids = [
        str(c.get("id")).strip()
        for c in candidates
        if isinstance(c, dict) and str(c.get("id") or "").strip()
    ]
    cand_exprs = [
        str(c.get("expr")).strip()
        for c in candidates
        if isinstance(c, dict) and len(str(c.get("expr") or "").strip()) >= 6
    ]
    cand_rhs_list: list[str] = []
    for expr in cand_exprs:
        if "=" in expr:
            rhs = expr.split("=", 1)[1].strip()
            if len(rhs) >= 4:
                cand_rhs_list.append(rhs)
    cand_id_re = (
        re.compile(r"\b(?:" + "|".join(re.escape(cid) for cid in cand_ids) + r")\b")
        if cand_ids
        else None
    )
    target_var = str(rec.get("target") or "").strip()
    pred_vars = [str(p).strip() for p in (rec.get("predictors") or []) if str(p).strip()]
    decl_source_ids = {str(s).strip() for s in (rec.get("source_ids") or []) if str(s).strip()}
    formula_re = (
        re.compile(
            rf"(?<![\w-]){re.escape(target_var)}(?![\w-])\s*(?:=|∝|~|\\propto)"
            r"(?![^|.;]*\b[A-Za-z]{2,}\s+[A-Za-z]{2,}\s+[A-Za-z]{2,}\b)"
            r"[^|.;]{0,45}?(?<!\w)(?:"
            + "|".join(re.escape(p) for p in pred_vars) + r")(?!\w)"
        )
        if target_var and pred_vars
        else None
    )

    def mentions_conjecture(text: str) -> bool:
        if _CONJECTURE_PROSE_RE.search(text):
            return True
        if cand_id_re is not None and cand_id_re.search(text):
            return True
        if any(expr in text for expr in cand_exprs) or any(rhs in text for rhs in cand_rhs_list):
            return True
        # D13: the variable names count only as a formula (``target = ... predictor`` or ``target ∝ ...``), never as
        # loose words in prose ("the worst observed run ... at N = 10000"). Names are case-sensitive.
        return formula_re is not None and formula_re.search(re.sub(r"\s+", " ", text)) is not None

    source_by_id = {(r.get("claim_id") or "").strip(): r for r in sources_rows if (r.get("claim_id") or "").strip()}
    any_source_matches_discovery = any(_same_discovery_data(r, rec) for r in sources_rows)
    discovery_known = bool(decl_source_ids) or any_source_matches_discovery

    def _is_t1_formal(cid: str) -> bool:
        return (
            (source_by_id[cid].get("kind") or "").strip().lower() == "formal-proof"
            and re.search(r"\bTier\s*1\b", source_by_id[cid].get("tier") or "", re.IGNORECASE) is not None
        )

    def _is_t1_data(cid: str) -> bool:
        return (
            (source_by_id[cid].get("kind") or "").strip().lower() == "data"
            and re.search(r"\bTier\s*1\b", source_by_id[cid].get("tier") or "", re.IGNORECASE) is not None
        )

    def _row_refers_to_discovery(text: str) -> bool:
        """Source-driven detection: the row cites a declared discovery source or a source whose
        data matches the discovery dataset by host/path/hash."""
        row_cids = _extract_citation_ids(text)
        if any(cid in decl_source_ids for cid in row_cids):
            return True
        return any(_same_discovery_data(source_by_id[cid], rec) for cid in row_cids if cid in source_by_id)

    def _check_independence(text: str, where: str, line_key: int | None = None) -> None:
        row_cids = [cid for cid in _extract_citation_ids(text) if cid in source_by_id]
        has_formal_t1 = any(_is_t1_formal(cid) for cid in row_cids)
        discovery_data_ids = sorted(
            cid for cid in row_cids if _is_t1_data(cid) and _same_discovery_data(source_by_id[cid], rec)
        )
        indep_data_t1_ids = [
            cid for cid in row_cids if _is_t1_data(cid) and not _same_discovery_data(source_by_id[cid], rec)
        ]
        if has_formal_t1 or indep_data_t1_ids:
            return
        if discovery_data_ids and discovery_known:
            # VAL-8: known non-independence — the only backing is the discovery data itself.
            kind = "own_data"
            is_sink = True
        elif discovery_known:
            kind = "no_replication"
            is_sink = True
        else:
            # VAL-8: unknown independence — we cannot confirm the cited data differs from the
            # discovery, so this is a soft downgrade (warning), never a hard error.
            kind = "unknown_independence"
            is_sink = False
        disc_tuple = tuple(discovery_data_ids)
        if pending_indep is None:
            _emit_independence_violation(sink if is_sink else warnings, where, kind, rel_name, disc_tuple)
            return
        key = (where, line_key, kind, disc_tuple)
        bucket = pending_indep.setdefault(key, {"files": [], "is_sink": is_sink})
        if rel_name not in bucket["files"]:
            bucket["files"].append(rel_name)

    if "Claim-Evidence Matrix" in section_positions:
        matrix_block = _extract_section_slice(clean_text, section_positions, "Claim-Evidence Matrix")
        table_lines = [
            ln.strip()
            for ln in matrix_block.splitlines()
            if ln.strip().startswith("|") and ln.strip().endswith("|")
        ]
        data_rows = [
            row
            for row in table_lines[1:]
            if not _is_separator_row(_split_md_table_row(row))
        ]
        for row_idx, row in enumerate(data_rows, start=1):
            if not any(st in row for st in STRONG_TAGS):
                continue
            # DIS-5: flag a [Strong] row source-driven (cites the discovery) even if the prose
            # does not mention the formula verbatim.
            if not (mentions_conjecture(row) or _row_refers_to_discovery(row)):
                continue
            _check_independence(row, f"Claim-Evidence Matrix row {row_idx}")

    # DIS-6: scan Findings (Section 4) for conjecture/invariant claims without cross-contaminating
    # unrelated empirical findings that merely share the same raw source_id (e.g. a NASA catalog).
    if "Findings" in section_positions:
        sec4 = _extract_section_slice(clean_text, section_positions, "Findings")
        for line_idx, line in enumerate(sec4.splitlines(), start=1):
            if not (mentions_conjecture(line) or conj_path.name in line):
                continue
            has_strong = any(tag in line for tag in STRONG_TAGS)
            has_above = any(tag in line for tag in _ABOVE_PRELIMINARY_TAGS)
            if has_strong:
                _check_independence(line, "Findings (Section 4)", line_key=line_idx)
            if rec.get("beats_null") is False and has_above:
                sink.append(
                    f"Section 4 presents conjectured formula above [Preliminary] although {rel_name} "
                    f"records beats_null=false; downgrade to [Preliminary] or report that no candidate beat the null baseline."
                )
                break


def check_conjectures(
    report_dir: Path | None,
    clean_text: str,
    section_positions: dict[str, int],
    sources_rows: list[dict[str, str]],
    level: int,
) -> tuple[list[str], list[str]]:
    """Validate appendix/conjectures.json (and any appendix/*conjecture*.json) integrity, holdout split, and epistemic ceilings (opt-in)."""
    errors: list[str] = []
    warnings: list[str] = []
    if report_dir is None:
        return errors, warnings
    app_dir = report_dir / "appendix"
    if not is_confined(app_dir, report_dir):
        if app_dir.is_symlink() or app_dir.exists():
            errors.append("appendix is a symlink or resolves outside the report directory and is ignored.")
        return errors, warnings
    if not app_dir.is_dir():
        return errors, warnings

    primary = app_dir / CONJECTURES_JSON
    extra = sorted(
        p for p in app_dir.glob("*conjecture*.json")
        if p.name != CONJECTURES_JSON and (p.is_file() or p.is_symlink())
    )
    raw_targets = ([primary] if (primary.is_file() or primary.is_symlink()) else []) + extra
    targets: list[Path] = []
    for conj_path in raw_targets:
        if not is_confined(conj_path, report_dir):
            errors.append(f"appendix/{conj_path.name} is a symlink or resolves outside the report directory and is ignored.")
        elif conj_path.is_file():
            targets.append(conj_path)

    eval_path = app_dir / "falsifier_evaluations.jsonl"
    if (eval_path.is_symlink() or eval_path.exists()) and not is_confined(eval_path, report_dir):
        errors.append("appendix/falsifier_evaluations.jsonl is a symlink or resolves outside the report directory and is ignored.")
    eval_entries = _load_falsifier_evaluations(app_dir, report_dir)
    has_multiple_conjectures = len(targets) > 1
    pending_indep: dict[tuple[str, int | None, str, tuple[str, ...]], dict[str, Any]] = {}
    for conj_path in targets:
        rel_name = f"appendix/{conj_path.name}"
        _audit_one_conjecture_file(
            report_dir,
            conj_path,
            rel_name,
            clean_text,
            section_positions,
            sources_rows,
            level,
            errors,
            warnings,
            pending_indep=pending_indep,
            eval_entries=eval_entries,
            has_multiple_conjectures=has_multiple_conjectures,
        )
    sink = errors if level == 3 else warnings
    for (where, _line_key, kind, disc_tuple), info in pending_indep.items():
        files: list[str] = info["files"]
        file_label = (
            files[0]
            if len(files) == 1
            else f"{files[0]} (+{len(files) - 1} other sealed conjecture file(s))"
        )
        target_list = sink if info["is_sink"] else warnings
        _emit_independence_violation(target_list, where, kind, file_label, disc_tuple)
    return errors, warnings
