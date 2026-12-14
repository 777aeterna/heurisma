"""Preregistration checks: sealing, files added after sealing, and HARKing."""

from __future__ import annotations

import csv
import json
import math
import operator
import re
from pathlib import Path
from typing import Any, Callable

from contracts import ALL_TAGS, MANIFEST_SUFFIX, STRONG_TAGS, WITHHELD_MANIFEST, manifest_filename
from checks.common import (
    _declared_sha,
    _extract_section_slice,
    _file_sha256,
    _is_separator_row,
    _load_sources_rows,
    _local_source_path,
    _norm_text,
    _parse_utc,
    _split_md_table_row,
    is_confined,
    walk_confined,
)
from checks.provenance import (
    _download_proof,
    _manifest_member_pairs,
)


def _manifest_files_accounted_for(
    manifest_path: Path,
    report_dir: Path,
    known: dict[str, Any],
    saved_names: set[str],
    saved_shas: set[str],
    intake: str,
) -> bool:
    """True when ``manifest_path`` is a valid manifest whose listed members are already proven post-prereg."""
    parsed = _manifest_member_pairs(manifest_path)
    if parsed is None:
        return False
    cid, _, pairs = parsed
    if not cid or manifest_path.name != manifest_filename(cid):
        return False
    sources_rows, _ = _load_sources_rows(report_dir)
    if not any((r.get("claim_id") or "").strip() == cid for r in sources_rows):
        return False
    for rel_data, member_sha in pairs:
        member_rel = f"data/{rel_data}"
        member_sha12 = member_sha[:12]
        in_known = member_rel in known
        in_dl = Path(rel_data).name in saved_names or member_sha12 in saved_shas
        in_intake = bool(intake) and (Path(rel_data).name in intake or member_sha12 in intake)
        if not (in_known or in_dl or in_intake):
            return False
    return True


def _files_added_after_prereg(report_dir: Path, rec: dict[str, Any]) -> list[str]:
    """Files in appendix/data/ absent from the sealed ``known_artifacts`` and from download_log.csv / intake.md."""
    known = rec.get("known_artifacts")
    data_dir = report_dir / "appendix" / "data"
    if not isinstance(known, dict) or not is_confined(data_dir, report_dir) or not data_dir.is_dir():
        return []  # a preregistration sealed before known_artifacts existed has nothing to compare against
    _, saved_names, saved_shas = _download_proof(report_dir, include_attempts=False)
    intake_path = report_dir / "appendix" / "intake.md"
    try:
        intake = intake_path.read_text(encoding="utf-8") if is_confined(intake_path, report_dir) else ""
    except OSError:
        intake = ""
    docs_csv = report_dir / "appendix" / "documents.csv"
    doc_pages_prefixes: list[str] = []
    if is_confined(docs_csv, report_dir) and docs_csv.is_file():
        try:
            with docs_csv.open(encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    pdir = (r.get("pages_dir") or "").strip().replace("\\", "/").removeprefix("appendix/").rstrip("/")
                    if pdir:
                        doc_pages_prefixes.append(pdir + "/")
        except (OSError, csv.Error, UnicodeDecodeError):
            pass
    out: list[str] = []
    confined_data, _ = walk_confined(data_dir, report_dir)
    for fp in confined_data:
        if not fp.is_file() or "__pycache__" in fp.parts or fp.suffix == ".pyc":
            continue
        rel = fp.relative_to(report_dir / "appendix").as_posix()
        if rel == WITHHELD_MANIFEST:
            continue  # written when a copy is prepared for redistribution, not research data
        if any(rel.startswith(pref) for pref in doc_pages_prefixes):
            continue
        digest = _file_sha256(fp)[:12]
        if rel in known or fp.name in saved_names or digest in saved_shas:
            continue
        if intake and (fp.name in intake or digest in intake):
            continue
        if fp.name.endswith(MANIFEST_SUFFIX) and _manifest_files_accounted_for(
            fp, report_dir, known, saved_names, saved_shas, intake
        ):
            continue
        out.append(rel)
    return out


_NUM_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)*")
_DATE_VALUE_RE = re.compile(r"\d{4}-\d{2}(?:-\d{2})?")
_HARK_IGNORED = {"0.01", "0.05", "0.1", "1", "5", "95", "99", "100"}  # conventional thresholds, never a finding


def _plain_readings(token: str) -> set[str]:
    """The numeric values (as plain ``1234.5`` strings) a token may mean: a single comma is a decimal point or,
    when grouping three digits, a thousands separator; >=2 commas/dots are strictly thousands separators;
    with both separators the last one is the decimal."""
    if "," in token and "." in token:
        cand = token.replace(".", "").replace(",", ".") if token.rfind(",") > token.rfind(".") else token.replace(",", "")
        return {cand} if cand.count(".") <= 1 else set()
    if "," in token:
        if token.count(",") == 1:
            out = {token.replace(",", ".")}
            if re.fullmatch(r"\d{1,3},\d{3}", token):
                out.add(token.replace(",", ""))
            return out
        return {token.replace(",", "")} if re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}", token) else set()
    if token.count(".") > 1:
        return {token.replace(".", "")} if re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", token) else set()
    return {token}


_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ",
    "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ",
    "phi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
}
_GREEK_RE = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted(_GREEK, key=len, reverse=True)) + r")(?![A-Za-z])", re.IGNORECASE)
_SYMBOLS = (("<->", "↔"), ("->", "→"), ("<-", "←"), ("<=", "≤"), (">=", "≥"), ("!=", "≠"), ("+/-", "±"), ("−", "-"))


def _norm_hypothesis(text: str) -> str:
    """A hypothesis' wording with notation normalised, so an ASCII preregistration (``N->inf``, ``chi_max``, ``<=``) and
    the Unicode of Section 2 (``N→∞``, ``χ_max``, ``≤``) compare equal; words that merely contain a Greek name stay as they are."""
    out = text
    for ascii_form, symbol in _SYMBOLS:
        out = out.replace(ascii_form, symbol)
    out = re.sub(r"(?<![A-Za-z])(?:infinity|inf)(?![A-Za-z])", "∞", out, flags=re.IGNORECASE)
    out = _GREEK_RE.sub(lambda m: _GREEK[m.group(1).lower()], out)  # before _norm_text, which drops the "_" of chi_max
    return re.sub(r"\s*([→←↔≤≥≠±])\s*", r" \1 ", _norm_text(out)).strip()


def _canon_number(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


def _rounded_forms(value: Any) -> set[str]:
    """Every way an author may quote a computed value: exact, and rounded to 0, 1 and 2 decimals (sign and unit
    dropped, ``.`` as the decimal mark). A bare integer (a count such as 16 sites) has no forms: it is not a result."""
    forms: set[str] = set()
    for token in _NUM_TOKEN_RE.findall(str(value).replace("−", "-")):
        if token.isdigit():
            continue
        for reading in _plain_readings(token):
            try:
                x = float(reading)
            except ValueError:
                continue
            forms.add(_canon_number(reading))
            for places in (0, 1, 2):
                forms.add(_canon_number(f"{round(x, places):.{places}f}"))
    return forms


def _hypothesis_number_hits(hyp_text: str, numbers_data: dict[str, Any]) -> list[str]:
    """Figures of a hypothesis that equal (exactly or rounded) a computed value of numbers.json.

    Needs two distinct figures, at least one non-integer: one threshold ("below 5%") or two round numbers
    ("30% and 10%") are legitimate predictions. Years, conventional thresholds and date values are ignored."""
    forms: set[str] = set()
    for value in numbers_data.values():
        if not _DATE_VALUE_RE.fullmatch(str(value).strip()):
            forms |= _rounded_forms(value)
    hits: set[str] = set()
    for token in _NUM_TOKEN_RE.findall(hyp_text.replace("−", "-")):
        if re.fullmatch(r"(?:19|20)\d\d", token):
            continue
        for reading in _plain_readings(token):
            norm = _canon_number(reading)
            if norm not in _HARK_IGNORED and norm in forms:
                hits.add(norm)
    return sorted(hits) if len(hits) >= 2 and any("." in h for h in hits) else []


_CRITERION_OPS: dict[str, Callable[[float, float], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}
_NUMERIC_STR_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_REFUTE_VERB_RE = (
    r"refut(?:e|ed|es|a|an|amos|ad[oa])|"
    r"falsif(?:y|ied|ies)|fals(?:a|an|amos|ad[oa])|falsific(?:a|an|amos|ad[oa])|"
    r"reject(?:s|ed)?|rechaz(?:a|an|amos|ad[oa]|[oó])|"
    r"disprov(?:e|es|ed|en)"
)
_NO_SUPPORT_RE = (
    r"not\s+supported|does\s+not\s+support|do\s+not\s+support|did\s+not\s+support|"
    r"fails?\s+to\s+support|failed\s+to\s+support|no\s+respaldad[oa]|no\s+respalda(?:n)?"
)
_NULL_TARGET_RE = r"(?:the\s+)?(?:null(?:\s+hypothesis)?|h_?0|h₀|hip[oó]tesis\s+nula|nula)"
_NULL_ACTIVE_RE = re.compile(
    rf"\b(?:{_REFUTE_VERB_RE}|{_NO_SUPPORT_RE})\s+{_NULL_TARGET_RE}\b",
    re.IGNORECASE,
)
_NULL_PASSIVE_RE = re.compile(
    rf"\b{_NULL_TARGET_RE}\s+(?:is|was|are|were|remains?|appears?|fue|es|qued[oó]|est[aá])?\s*"
    rf"(?:refuted|falsified|rejected|disproved|not\s+supported|refutad[oa]|falsad[oa]|rechazad[oa]|no\s+respaldad[oa])\b",
    re.IGNORECASE,
)
_NEGATED_REFUTATION_RE = re.compile(
    rf"\b(?:not|never|hardly|scarcely|cannot|can\s+not|could\s+not|did\s+not|does\s+not|do\s+not|"
    rf"fails?\s+to|failed\s+to|unable\s+to|without|no|tampoco|sin)\s+"
    rf"(?:be\s+|been\s+|is\s+|was\s+|were\s+|are\s+|fue\s+|es\s+|est[aá]\s+|qued[oó]\s+)?"
    rf"(?:{_REFUTE_VERB_RE})\b",
    re.IGNORECASE,
)
_REFUTED_VERDICT_RE = re.compile(
    rf"\b(?:{_REFUTE_VERB_RE}|{_NO_SUPPORT_RE})\b",
    re.IGNORECASE,
)
_NEGATED_SUPPORT_RE = re.compile(
    r"\b(?:not\s+supported|does\s+not\s+support|do\s+not\s+support|did\s+not\s+support|"
    r"fails?\s+to\s+support|failed\s+to\s+support|not\s+confirmed|no\s+respaldad[oa]|"
    r"no\s+respalda|no\s+confirmad[oa]|no\s+confirma|no\s+apoya)\b",
    re.IGNORECASE,
)
_POSITIVE_SUPPORT_RE = re.compile(
    r"\b(?:support(?:ed|s)?|confirm(?:ed|s)?|corroborat(?:ed|es)|validat(?:ed|es)|"
    r"respaldad[oa]s?|respalda|confirmad[oa]s?|confirma|apoyad[oa]s?|apoya)\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(
    r";\s*|[.!?]+\s+|,\s*(?:whereas|while|but|however|though|although|yet|"
    r"mientras(?:\s+que)?|pero|sin\s+embargo|aunque)\b\s*|"
    r"\s+(?:whereas|while|mientras(?:\s+que)?)\s+",
    re.IGNORECASE,
)
_DISTINCT_HYP_SEP_RE = re.compile(r",\s*(?:(?:and|y|pero)\s+)?|\s+(?:and|y|pero)\s+", re.IGNORECASE)
_HYP_IDENT_CHARS = r"A-Za-z0-9₀₁₂₃₄₅₆₇₈₉"
_HYP_LEFT_BOUNDARY = rf"(?<![{_HYP_IDENT_CHARS}])(?<![{_HYP_IDENT_CHARS}]_)(?<![{_HYP_IDENT_CHARS}]__)"
_HYP_RIGHT_BOUNDARY = rf"(?![{_HYP_IDENT_CHARS}])(?!_+[{_HYP_IDENT_CHARS}])"
_ALL_HYP_ID_RE = re.compile(
    rf"{_HYP_LEFT_BOUNDARY}(?:H_?\d+|H[₀₁₂₃₄₅₆₇₈₉]+){_HYP_RIGHT_BOUNDARY}",
    re.IGNORECASE,
)
_BARE_HYP_FILLERS_RE = re.compile(
    r"\b(?:hypothesis|hypotheses|hip[oó]tesis|both|ambas|ambos|neither|either|"
    r"for|on|in|to|of|regarding|about|para|en|de|sobre|with|con|and|or|nor|y|o|ni)\b",
    re.IGNORECASE,
)


def _lookup_metric(numbers_data: dict[str, Any], metric: str) -> float | None:
    """Resolve flat or dotted ``metric`` in ``numbers_data`` to a finite float, or ``None`` if absent/non-numeric."""
    raw: Any
    if metric in numbers_data:
        raw = numbers_data[metric]
    elif "." in metric:
        cur: Any = numbers_data
        for part in metric.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return None
        raw = cur
    else:
        return None
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    if isinstance(raw, str):
        s = raw.strip().replace("−", "-")
        if _DATE_VALUE_RE.fullmatch(s) or not _NUMERIC_STR_RE.fullmatch(s):
            return None
        try:
            val = float(s)
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    return None


def _hypothesis_pattern(hypothesis_id: str) -> re.Pattern[str]:
    """Match ``H2``, ``H_2``, ``$H_2$``, ``_H2_``, or ``H₂`` as an isolated hypothesis identifier."""
    hid = hypothesis_id.strip()
    m = re.fullmatch(r"H_?(\d+)", hid, re.IGNORECASE)
    if m:
        digits = m.group(1)
        sub = digits.translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))
        core = rf"(?:H_?{re.escape(digits)}|H{re.escape(sub)})"
    else:
        core = re.escape(hid)
    return re.compile(rf"{_HYP_LEFT_BOUNDARY}{core}{_HYP_RIGHT_BOUNDARY}", re.IGNORECASE)


def _matching_matrix_targets(
    clean_text: str, section_positions: dict[str, int], hyp_pat: re.Pattern[str]
) -> list[str]:
    """Non-falsifier text of Section 6 matrix rows matching ``hyp_pat`` (claim/hypothesis columns first)."""
    matrix_block = _extract_section_slice(clean_text, section_positions, "Claim-Evidence Matrix")
    if not matrix_block:
        return []
    table_lines = [
        ln.strip()
        for ln in matrix_block.splitlines()
        if ln.strip().startswith("|") and ln.strip().endswith("|")
    ]
    if len(table_lines) < 3:
        return []
    header_cells = _split_md_table_row(table_lines[0])
    falsifier_cols = {
        i
        for i, h in enumerate(header_cells)
        if re.search(
            r"\b(?:falsifiers?|falsificador(?:es)?|refutation\s+criteri(?:on|a)|"
            r"falsification\s+criteri(?:on|a)|criterios?\s+de\s+(?:refutaci[oó]n|falsificaci[oó]n|falsaci[oó]n))\b",
            h,
            re.IGNORECASE,
        )
    }
    claim_cols = {0} | {
        i
        for i, h in enumerate(header_cells)
        if re.search(r"\b(?:hypothesis|hip[oó]tesis|claim|afirmaci[oó]n)\b", h, re.IGNORECASE)
    }
    data_rows = [row for row in table_lines[1:] if not _is_separator_row(_split_md_table_row(row))]
    prefix_pat = re.compile(rf"^\s*(?:[*_`$\s])*({hyp_pat.pattern})", re.IGNORECASE)
    prefix_hits: list[str] = []
    primary_hits: list[str] = []
    body_hits: list[str] = []
    for row in data_rows:
        cells = _split_md_table_row(row)
        non_falsifier = [c for i, c in enumerate(cells) if i not in falsifier_cols]
        body_text = " ".join(non_falsifier)
        primary_text = " ".join(cells[i] for i in sorted(claim_cols) if i < len(cells) and i not in falsifier_cols)
        if any(i < len(cells) and prefix_pat.match(cells[i]) for i in claim_cols if i not in falsifier_cols):
            prefix_hits.append(body_text)
        elif hyp_pat.search(primary_text):
            primary_hits.append(body_text)
        elif hyp_pat.search(body_text):
            body_hits.append(body_text)
    return prefix_hits or primary_hits or body_hits


def _clause_has_predicate(chunk: str, hyp_pat: re.Pattern[str]) -> bool:
    """True when ``chunk`` contains claim/verdict wording beyond a bare hypothesis reference."""
    stripped = _BARE_HYP_FILLERS_RE.sub(" ", hyp_pat.sub(" ", _ALL_HYP_ID_RE.sub(" ", chunk)))
    return bool(re.search(r"[A-Za-zÀ-ÿ]{2,}", stripped)) or any(tag in chunk for tag in ALL_TAGS)


def _split_clause_for_hypotheses(clause: str, hyp_pat: re.Pattern[str]) -> list[str]:
    """Split top-level comma/conjunction clauses when left and right sides reference distinct hypotheses."""
    for m in _DISTINCT_HYP_SEP_RE.finditer(clause):
        left = clause[: m.start()].strip()
        right = clause[m.end() :].strip()
        if not left or not right or left.count("(") != left.count(")"):
            continue
        left_has_target = bool(hyp_pat.search(left))
        right_has_target = bool(hyp_pat.search(right))
        has_id_left = left_has_target or bool(_ALL_HYP_ID_RE.search(left))
        has_id_right = right_has_target or bool(_ALL_HYP_ID_RE.search(right))
        if (
            has_id_left
            and has_id_right
            and left_has_target != right_has_target
            and _clause_has_predicate(left, hyp_pat)
            and _clause_has_predicate(right, hyp_pat)
        ):
            return _split_clause_for_hypotheses(left, hyp_pat) + _split_clause_for_hypotheses(right, hyp_pat)
    return [clause]


def _section1_verdict_targets(
    clean_text: str, section_positions: dict[str, int], hyp_pat: re.Pattern[str]
) -> list[str]:
    """Section 1 Calibrated Verdict (scoped to clauses naming ``hyp_pat`` when multiple hypotheses appear)."""
    sec1 = _extract_section_slice(clean_text, section_positions, "Executive Summary")
    vm = re.search(
        r"(?:Calibrated Verdict|Veredicto calibrado)\s*:?\**\s*:?\**\s*(.+)",
        sec1 or clean_text,
        re.IGNORECASE,
    )
    verdict_text = vm.group(1).strip() if vm else sec1.strip()
    if not verdict_text:
        return [""]
    if hyp_pat.search(verdict_text):
        clauses = [
            sub
            for part in _CLAUSE_SPLIT_RE.split(verdict_text)
            if part.strip()
            for sub in _split_clause_for_hypotheses(part.strip(), hyp_pat)
        ]
        matched = [c for c in clauses if hyp_pat.search(c)]
        if matched:
            return matched
    return [verdict_text]


def _text_declares_refutation(text: str, hypothesis_id: str) -> tuple[bool, bool]:
    """Return ``(declares_refutation, has_contradictory_strong_support)`` for ``text``."""
    scrubbed = text
    if hypothesis_id.strip().lower() not in ("h0", "h_0", "h₀", "null"):
        scrubbed = _NULL_ACTIVE_RE.sub(" ", scrubbed)
        scrubbed = _NULL_PASSIVE_RE.sub(" ", scrubbed)
    ref_scan = _NEGATED_REFUTATION_RE.sub(" ", scrubbed)
    has_refutation = bool(_REFUTED_VERDICT_RE.search(ref_scan))
    has_strong_tag = any(tag in text for tag in STRONG_TAGS)
    if has_strong_tag and has_refutation:
        sup_scan = _NEGATED_SUPPORT_RE.sub(" ", scrubbed)
        has_contradictory_strong = bool(_POSITIVE_SUPPORT_RE.search(sup_scan))
    else:
        has_contradictory_strong = False
    return has_refutation, has_contradictory_strong


def evaluate_refutation_criteria(
    criteria: list[dict[str, Any]],
    numbers_data: dict[str, Any] | None,
    clean_text: str,
    section_positions: dict[str, int],
) -> list[str]:
    """Verify that every triggered preregistered refutation criterion is declared refuted in Section 6 or Section 1."""
    if not criteria or not isinstance(numbers_data, dict):
        return []
    errors: list[str] = []
    for item in criteria:
        if not isinstance(item, dict) or item.get("meaning") != "refutes":
            continue
        hid = str(item.get("hypothesis_id") or "").strip()
        metric = str(item.get("metric") or "").strip()
        op = str(item.get("op") or "").strip()
        raw_thresh = item.get("threshold")
        if (
            not hid
            or not metric
            or op not in _CRITERION_OPS
            or isinstance(raw_thresh, bool)
            or not isinstance(raw_thresh, (int, float))
            or not math.isfinite(float(raw_thresh))
        ):
            continue
        actual = _lookup_metric(numbers_data, metric)
        if actual is None:
            continue
        threshold = float(raw_thresh)
        if not _CRITERION_OPS[op](actual, threshold):
            continue

        hyp_pat = _hypothesis_pattern(hid)
        targets = _matching_matrix_targets(clean_text, section_positions, hyp_pat)
        source_label = "Claim-Evidence Matrix (Section 6)"
        if not targets:
            targets = _section1_verdict_targets(clean_text, section_positions, hyp_pat)
            source_label = "Section 1 verdict"
        for target_text in targets:
            has_ref, has_strong_sup = _text_declares_refutation(target_text, hid)
            if not has_ref or has_strong_sup:
                errors.append(
                    f"Preregistered refutation criterion triggered for {hid} ({metric}={actual:g} {op} {threshold:g}), "
                    f"but {source_label} does not explicitly declare {hid} refuted/falsified without an "
                    f"unqualified [Strong] support claim (P4-PREREG-VERDICT)."
                )
                break
    return errors


def check_preregistration(
    report_dir: Path,
    clean_text: str,
    section_positions: dict[str, int],
    level: int = 2,
    run_start: Any = None,
    numbers_data: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    path = report_dir / "appendix" / "preregistration.json"
    if not is_confined(path, report_dir):
        if path.is_symlink() or path.exists():
            return [
                "appendix/preregistration.json is a symlink or resolves outside the report directory and cannot be trusted."
            ], []
        return [], []
    if not path.is_file():
        if level == 3:
            return [
                "Level 3 report requires appendix/preregistration.json sealed before analysis "
                "(run `local_data.py prereg` in Stage 1)."
            ], []
        return [], []
    import hashlib

    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        for req_k in ("sealed_utc", "hypotheses", "plan"):
            _ = rec[req_k]
        body = {
            k: rec[k]
            for k in ("sealed_utc", "hypotheses", "plan", "known_artifacts", "post_hoc", "refutation_criteria")
            if k in rec
        }
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        return [f"appendix/preregistration.json is unreadable ({exc})."], []
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    if digest != rec.get("sha256"):
        return ["appendix/preregistration.json was edited after sealing (sha256 mismatch); a preregistration is sealed once."], []
    errors: list[str] = []
    warnings: list[str] = []
    sink = errors if level == 3 else warnings
    if rec.get("post_hoc"):
        sink.append(
            "appendix/preregistration.json is marked post_hoc=true (sealed after analysis outputs already existed)."
        )
    sealed_dt = _parse_utc(str(rec.get("sealed_utc") or ""))
    if run_start is not None and sealed_dt is not None and sealed_dt < run_start:
        sink.append(
            f"appendix/preregistration.json sealed_utc ({rec['sealed_utc']}) precedes run_started_utc "
            f"({run_start.strftime('%Y-%m-%dT%H:%M:%SZ')})."
        )
    if sealed_dt is not None:
        app_dir = report_dir / "appendix"
        if is_confined(app_dir, report_dir) and app_dir.is_dir():
            for conj_path in sorted(app_dir.glob("*conjecture*.json")):
                if not is_confined(conj_path, report_dir) or not conj_path.is_file():
                    continue
                try:
                    conj_rec = json.loads(conj_path.read_text(encoding="utf-8", errors="replace"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(conj_rec, dict):
                    continue
                conj_sealed = str(conj_rec.get("sealed_utc") or "").strip()
                conj_dt = _parse_utc(conj_sealed)
                if conj_dt is not None and conj_dt < sealed_dt:
                    sink.append(
                        f"appendix/preregistration.json sealed_utc ({rec['sealed_utc']}) is later than "
                        f"appendix/{conj_path.name} sealed_utc ({conj_sealed}); preregistration must be sealed before discovery."
                    )
    sec3 = _extract_section_slice(clean_text, section_positions, "Methodology & Evidence Standards")
    _, dl_names, dl_shas = _download_proof(report_dir, include_attempts=False)
    has_downloads = bool(dl_names or dl_shas)
    sources_rows, _ = _load_sources_rows(report_dir)

    def _registered_post_prereg(rel_path: str) -> bool:
        if not sources_rows:
            return False
        target_rel = f"appendix/{rel_path}"
        fp = report_dir / "appendix" / rel_path
        if not is_confined(fp, report_dir):
            return False
        fp_resolved = fp.resolve()
        actual_sha = _file_sha256(fp) if fp.is_file() else ""
        for srow in sources_rows:
            sel = (srow.get("selection") or "").strip().lower()
            kind = (srow.get("kind") or "").strip().lower()
            if sel != "agent-fetched" and kind != "own-computation":
                continue
            url = (srow.get("url") or "").strip()
            if url and not url.startswith(("http://", "https://")):
                url_norm = re.sub(r"^(?:\./)+", "", url.replace("\\", "/"))
                if url_norm == target_rel or _local_source_path(url, report_dir) == fp_resolved:
                    return True
            declared = _declared_sha(srow)
            if declared and actual_sha and actual_sha.startswith(declared):
                return True
        return False

    for rel in _files_added_after_prereg(report_dir, rec):
        documented = rel in sec3 or f"appendix/{rel}" in sec3 or Path(rel).name in sec3
        if documented and (has_downloads or _registered_post_prereg(rel)):
            continue
        warnings.append(
            f"appendix/{rel} was added after preregistration sealing (appendix/preregistration.json) without accepted "
            f"provenance (an entry in appendix/download_log.csv or appendix/intake.md, or registered in "
            f"appendix/sources.csv as agent-fetched/own-computation AND documented in Section 3); document its "
            f"provenance in Section 3 and register it, or run `local_data.py intake` before `prereg`."
        )
    sec2 = _norm_hypothesis(_extract_section_slice(clean_text, section_positions, "Framing & Hypotheses"))
    for key, text in (body["hypotheses"] or {}).items():
        if _norm_hypothesis(str(text)) not in sec2:
            warnings.append(
                f"{key} in Section 2 differs from appendix/preregistration.json (sealed {body['sealed_utc']}); keep the "
                f"sealed wording or say in Section 3 what changed after sealing and why."
            )
    # HARKing check: flag hypotheses that state >= 2 computed results from numbers.json, exact or rounded
    if numbers_data:
        hyp_text = " ".join(str(v) for v in (body["hypotheses"] or {}).values())
        hits = _hypothesis_number_hits(hyp_text, numbers_data)
        if hits:
            sink.append(
                f"appendix/preregistration.json hypothesis contains computed result figures from "
                f"appendix/numbers.json, exact or rounded ({', '.join(hits[:4])}; possible HARKing); state directional "
                f"or threshold predictions before running analysis.py."
            )
    raw_criteria = rec.get("refutation_criteria")
    if "refutation_criteria" in rec:
        if not isinstance(raw_criteria, list):
            errors.append("appendix/preregistration.json refutation_criteria must be a JSON list.")
        elif raw_criteria:
            errors.extend(evaluate_refutation_criteria(raw_criteria, numbers_data, clean_text, section_positions))
    return errors, warnings
