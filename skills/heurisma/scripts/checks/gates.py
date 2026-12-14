"""Gate files: the hash a gate is bound to, its header and quotes, and the reviewer's analysis anchor."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from checks.common import (
    FENCED_CODE_RE,
    GATE_MARKERS,
    GATE_MIN_CHARS,
    HOME_PATH_RE,
    NOTICE_PREFIX,
    _extract_section_slice,
    _file_sha256,
    _is_separator_row,
    _split_md_table_row,
    is_confined,
    walk_confined,
)
from contracts import ALL_TAGS, GATE_HASH_VERSION, REQUIRED_SECTIONS, WITHHELD_MANIFEST, read_withheld


# P0-2: a gate is bound to the files it reviewed (hash), quotes them verbatim, and says who wrote it (MODE)
GATE_HASH_FILES: dict[str, tuple[str, ...]] = {
    "source_verifier": ("appendix/sources.csv", "appendix/data_attempts.csv"),
    "reviewer": ("appendix/output.txt", "charts.json", "appendix/sources.csv", "appendix/data_attempts.csv"),
}
GATE_HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("MODE:", r"^\s*MODE:\s*(?:subagent|self-review)\b"),
    ("REVIEWED-SHA256:", r"^\s*REVIEWED-SHA256:\s*[0-9a-fA-F]{64}\b"),
    ("REVIEWED-UTC:", r"^\s*REVIEWED-UTC:\s*\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z"),
)
GATE_MIN_QUOTES = 2
_QUOTE_RE = re.compile(r'^\s*QUOTE:\s*(\S+?):(\d+):\s*"(.+)"\s*$', re.MULTILINE)
_SELF_REVIEW_DECLARED_RE = re.compile(r"self-review|auto-?revisi[oó]n|autorrevisi[oó]n", re.IGNORECASE)


QA_FAIL_REASON_CODES: tuple[str, ...] = (
    "permission-denied",
    "tool-unavailable",
    "external-outage",
    "known-limitation",
    "upstream-blocked",
    "environment-limit",
)
_QA_REASON_TAG_RE = re.compile(
    r"\[\s*(?:reason\s*:\s*)?(?:" + "|".join(re.escape(c) for c in QA_FAIL_REASON_CODES) + r")\s*\]",
    re.IGNORECASE,
)


_DISCLOSURE_OPEN_RE = re.compile(r"^[ \t]*<!--\s*qa-disclosure\s*-->[ \t]*$", re.MULTILINE | re.IGNORECASE)
_DISCLOSURE_CLOSE_RE = re.compile(r"^[ \t]*<!--\s*/qa-disclosure\s*-->[ \t]*$", re.MULTILINE | re.IGNORECASE)
_SV_DISCLOSURE_OPEN_RE = re.compile(r"^[ \t]*<!--\s*sv-disclosure\s*-->[ \t]*$", re.MULTILINE | re.IGNORECASE)
_SV_DISCLOSURE_CLOSE_RE = re.compile(r"^[ \t]*<!--\s*/sv-disclosure\s*-->[ \t]*$", re.MULTILINE | re.IGNORECASE)
_DISCLOSURE_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?check[ \t]+(\d+)[ \t]*\[[ \t]*(" + "|".join(re.escape(c) for c in QA_FAIL_REASON_CODES)
    + r")[ \t]*\][ \t]*:[ \t]*(\S.*)$",
    re.IGNORECASE,
)
_TAG_WORDS = "|".join(sorted({re.escape(t.strip("[]")) for t in ALL_TAGS}, key=len, reverse=True))
# Numbers are allowed (check numbers, section numbers, years): the line shape and the hash rules keep claims out.
_DISCLOSURE_FORBIDDEN_RE = re.compile(
    r"\{\{|\||\[@|\[\s*(?:" + _TAG_WORDS + r")\s*\]|(?:\*\*|__)\s*\[?\s*(?:" + _TAG_WORDS + r")\s*\]?\s*(?:\*\*|__)",
    re.IGNORECASE,
)
_CODE_SUFFIXES = (".py", ".c", ".lean")


def _section_slice_raw(md: str, label: str) -> tuple[int, int]:
    """(start, end) offsets of a required section in the raw Markdown; headings inside code fences are ignored."""
    masked = FENCED_CODE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), md)
    positions: dict[str, int] = {}
    for name, pattern in REQUIRED_SECTIONS:
        m = re.search(pattern, masked, flags=re.MULTILINE | re.IGNORECASE)
        if m:
            positions[name] = m.start()
    if label not in positions:
        return (0, 0)
    start = positions[label]
    later = [pos for pos in positions.values() if pos > start]
    return start, min(later) if later else len(md)


def _find_marker_blocks(
    text: str, open_re: re.Pattern[str], close_re: re.Pattern[str]
) -> tuple[list[tuple[int, int, str]], bool]:
    """((start, end, inner text) per closed block, True when an opening marker has no closing one)."""
    blocks: list[tuple[int, int, str]] = []
    pos = 0
    while True:
        opening = open_re.search(text, pos)
        if not opening:
            return blocks, False
        closing = close_re.search(text, opening.end())
        if not closing:
            return blocks, True
        blocks.append((opening.start(), closing.end(), text[opening.end():closing.start()]))
        pos = closing.end()


def _disclosure_blocks(text: str) -> tuple[list[tuple[int, int, str]], bool]:
    """((start, end, inner text) per closed qa-disclosure block, True when unclosed)."""
    return _find_marker_blocks(text, _DISCLOSURE_OPEN_RE, _DISCLOSURE_CLOSE_RE)


def _strip_valid_disclosure_blocks(
    section: str,
    open_re: re.Pattern[str],
    close_re: re.Pattern[str],
    line_ok: Callable[[str], bool],
) -> str:
    """Remove closed disclosure blocks whose non-blank lines all pass ``line_ok``; unclosed/dirty blocks stay."""
    blocks, _ = _find_marker_blocks(section, open_re, close_re)
    for b_start, b_end, inner in reversed(blocks):
        lines = [ln for ln in inner.splitlines() if ln.strip()]
        if lines and all(line_ok(ln) for ln in lines):
            section = section[:b_start] + section[b_end:]
    return section


def _disclosure_line_ok(line: str) -> bool:
    m = _DISCLOSURE_LINE_RE.match(line)
    if m is None or _DISCLOSURE_FORBIDDEN_RE.search(line):
        return False
    return _has_substantive_justification(m.group(3))


def _sv_disclosure_line_ok(line: str) -> bool:
    """True for one accepted source-verifier line carrying a [reason-code] and substantive justification without forbidden tokens."""
    if _DISCLOSURE_FORBIDDEN_RE.search(line):
        return False
    if _QA_REASON_TAG_RE.search(line) is None:
        return False
    residual = _SV_GATE_REF_RE.sub(" ", _QA_REASON_TAG_RE.sub(" ", line))
    return _has_substantive_justification(residual)


def normalized_report_for_qa(md: str) -> str:
    """The report text the QA gate hash covers: Section 7's well-formed disclosure block and blank lines removed.

    A block is removed only when every line in it is a well-formed `check <n> [reason-code]: why` line, so anything
    else smuggled between the markers stays in the hash and marks the QA gate stale.
    """
    start, end = _section_slice_raw(md, "Limitations & Open Questions")
    section = _strip_valid_disclosure_blocks(
        md[start:end], _DISCLOSURE_OPEN_RE, _DISCLOSURE_CLOSE_RE, _disclosure_line_ok
    )
    full = md[:start] + section + md[end:]
    return "\n".join(ln.rstrip() for ln in full.splitlines() if ln.strip()) + "\n"


def normalized_section7_for_sv(md: str) -> str:
    """Section 7 without blank lines or well-formed ``qa-disclosure`` / ``sv-disclosure`` blocks (source_verifier v3 hash)."""
    start, end = _section_slice_raw(md, "Limitations & Open Questions")
    section = _strip_valid_disclosure_blocks(
        md[start:end], _DISCLOSURE_OPEN_RE, _DISCLOSURE_CLOSE_RE, _disclosure_line_ok
    )
    section = _strip_valid_disclosure_blocks(
        section, _SV_DISCLOSURE_OPEN_RE, _SV_DISCLOSURE_CLOSE_RE, _sv_disclosure_line_ok
    )
    return "\n".join(ln.rstrip() for ln in section.splitlines() if ln.strip()) + "\n"


def qa_disclosure_errors(sec7_text: str, failed_checks: set[str]) -> list[str]:
    """Problems that stop Section 7's qa-disclosure block from accepting the failed QA checks (empty list: accepted)."""
    blocks, unterminated = _disclosure_blocks(sec7_text)
    reasons = ", ".join(QA_FAIL_REASON_CODES)
    shape = f"'check <n> [reason-code]: justification' lines (reason codes: {reasons})"
    if unterminated:
        return ["Section 7 qa-disclosure block is not closed with <!-- /qa-disclosure -->."]
    if len(blocks) != 1:
        return [
            f"Section 7 needs exactly one <!-- qa-disclosure --> … <!-- /qa-disclosure --> block with {shape}; "
            f"found {len(blocks)}."
        ]
    errs: list[str] = []
    listed: set[str] = set()
    lines = [ln for ln in blocks[0][2].splitlines() if ln.strip()]
    for line in lines:
        if not _disclosure_line_ok(line):
            errs.append(
                f"Section 7 qa-disclosure line is not allowed ({line.strip()[:60]!r}); only {shape}, each with at least "
                f"three words of justification and no number placeholder, table, citation or confidence tag."
            )
            continue
        m = _DISCLOSURE_LINE_RE.match(line)
        assert m is not None
        listed.add(m.group(1))
    extra = sorted(listed - failed_checks)
    if extra:
        errs.append(f"Section 7 qa-disclosure lists check(s) {', '.join(extra)} that appendix/gates/qa.md does not mark FAIL.")
    missing = sorted(failed_checks - listed)
    if missing or not failed_checks:
        errs.append(f"Section 7 qa-disclosure does not cover failed check(s) {', '.join(missing) or '(none listed in qa.md)'}.")
    return errs


def sv_sections_text(md: str) -> str:
    """Sections 4 (Findings) and 6 (Claim-Evidence Matrix) without blank lines: what the source verifier audits."""
    out: list[str] = []
    for label in ("Findings", "Claim-Evidence Matrix"):
        start, end = _section_slice_raw(md, label)
        out.extend(ln.rstrip() for ln in md[start:end].splitlines() if ln.strip())
    return "\n".join(out) + "\n"


def executable_files(appendix: Path) -> list[Path]:
    """Code under appendix/ (``*.py``, ``*.c``, ``*.lean`` and files named by reproduce.json), outside data/ and gates/."""
    appendix = Path(appendix)
    if not is_confined(appendix, appendix) or not appendix.is_dir():
        return []
    named: set[str] = set()
    repro = appendix / "reproduce.json"
    if is_confined(repro, appendix) and repro.is_file():
        try:
            raw = json.loads(repro.read_text(encoding="utf-8"))
            steps = raw.get("steps") if isinstance(raw, dict) else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            steps = None
        for step in steps if isinstance(steps, list) else []:
            for token in str(step).replace("\\", "/").split():
                named.add(token[len("appendix/"):] if token.startswith("appendix/") else token)
    out: list[Path] = []
    confined_app, _ = walk_confined(appendix, appendix)
    for fp in confined_app:
        rel = fp.relative_to(appendix)
        if not fp.is_file() or rel.parts[0] in ("data", "gates"):
            continue
        if "__pycache__" in rel.parts or ".lake" in rel.parts:
            continue
        if fp.suffix in _CODE_SUFFIXES or rel.as_posix() in named:
            out.append(fp)
    return sorted(out, key=lambda p: p.relative_to(appendix).as_posix())


def executable_anchor(appendix: Path) -> str:
    """SHA-256 over every executable file under appendix/ ('' when there is none)."""
    import hashlib

    files = executable_files(appendix)
    if not files:
        return ""
    h = hashlib.sha256()
    for fp in files:
        h.update(f"{fp.relative_to(appendix).as_posix()}\t{_file_sha256(fp)}\n".encode("utf-8"))
    return h.hexdigest()


def _gate_files(report_dir: Path, gate: str) -> list[tuple[str, Path]]:
    """(path relative to the report folder, file) pairs a gate reviews; relative paths keep the hash location-free."""
    if gate in GATE_HASH_FILES:
        return [(rel, report_dir / rel) for rel in GATE_HASH_FILES[gate]]
    files = [("report.md", report_dir / "report.md"), ("charts.json", report_dir / "charts.json")]
    appendix = report_dir / "appendix"
    if is_confined(appendix, report_dir) and appendix.is_dir():
        confined_app, _ = walk_confined(appendix, report_dir)
        for fp in confined_app:
            rel = fp.relative_to(appendix)
            if (
                fp.is_file()
                and rel.parts[0] != "gates"
                and "__pycache__" not in fp.parts
                and ".lake" not in fp.parts
                and fp.suffix != ".pyc"
            ):
                if rel.as_posix() != WITHHELD_MANIFEST:  # a distribution artifact, not something the gate reviewed
                    files.append(("appendix/" + rel.as_posix(), fp))
    return files


def _gate_hash_with_version(report_dir: str | Path, gate: str, *, version: int) -> str:
    """Compute gate SHA-256 at explicit format ``version`` (1: files only; 2: +§4/6 & QA-norm; 3: +SV-§7)."""
    import hashlib

    report_dir = Path(report_dir)
    entries = [
        (rel, _file_sha256(fp) if is_confined(fp, report_dir) and fp.is_file() else "-")
        for rel, fp in _gate_files(report_dir, gate)
    ]
    papers_csv = report_dir / "appendix" / "papers.csv"
    withheld_manifest = report_dir / "appendix" / WITHHELD_MANIFEST
    if (
        gate not in GATE_HASH_FILES
        and is_confined(papers_csv, report_dir)
        and papers_csv.is_file()
        and is_confined(withheld_manifest, report_dir)
    ):  # qa covers the whole appendix: a withheld full text counts with its recorded hash
        withheld = read_withheld(report_dir / "appendix")
        present = {rel for rel, _ in entries}
        entries += [("appendix/" + rel, sha) for rel, sha in withheld.items() if "appendix/" + rel not in present]
        head, tail = entries[:2], entries[2:]
        entries = head + sorted(tail, key=lambda e: Path(e[0][len("appendix/"):]).parts)
    if version >= 2:
        report = report_dir / "report.md"
        text = report.read_text(encoding="utf-8", errors="replace") if (is_confined(report, report_dir) and report.is_file()) else None
        if gate == "source_verifier":
            digest = "-" if text is None else hashlib.sha256(sv_sections_text(text).encode("utf-8")).hexdigest()
            entries.append(("report.md#sections-4-6", digest))
            if version >= 3:
                sec7_digest = "-" if text is None else hashlib.sha256(normalized_section7_for_sv(text).encode("utf-8")).hexdigest()
                entries.append(("report.md#section-7", sec7_digest))
        elif gate == "qa" and text is not None:
            digest = hashlib.sha256(normalized_report_for_qa(text).encode("utf-8")).hexdigest()
            entries = [(rel, digest if rel == "report.md" else d) for rel, d in entries]
    h = hashlib.sha256()
    for rel, digest in entries:
        h.update(f"{rel}\t{digest}\n".encode("utf-8"))
    return h.hexdigest()


def _gate_hash_v2(report_dir: str | Path, gate: str) -> str:
    """Compute the legacy GATE_HASH_VERSION=2 digest for backwards-compatible verification."""
    return _gate_hash_with_version(report_dir, gate, version=2)


def gate_hash(report_dir: str | Path, gate: str, *, legacy: bool = False) -> str:
    """SHA-256 over the files a gate reviews (content + relative path; missing files count as absent).

    source_verifier: sources.csv + data_attempts.csv · reviewer: output.txt + charts.json + sources.csv +
    data_attempts.csv · qa: report.md + charts.json + every appendix file except appendix/gates/.

    Format v3: source_verifier covers Sections 4, 6, and Section 7 without qa-disclosure/sv-disclosure blocks;
    QA hashes report.md without the Section 7 qa-disclosure block. ``legacy=True`` computes v1.
    """
    return _gate_hash_with_version(report_dir, gate, version=1 if legacy else GATE_HASH_VERSION)


_POST_REVIEW_RE = re.compile(r"post-review\s+changes|cambios\s+posteriores\s+a\s+la\s+revisi[oó]n", re.IGNORECASE)
_POST_REVIEW_ITEM_RE = re.compile(
    r"^[ \t]*(?:(#{1,6})[ \t]+|[-*+][ \t]+[*`_]*)(?:post-review\s+changes|cambios\s+posteriores\s+a\s+la\s+revisi[oó]n)\b",
    re.IGNORECASE | re.MULTILINE,
)
_HEADING_LINE_RE = re.compile(r"^[ \t]*(#{1,6})[ \t]+")


def _post_review_slice(sec5: str) -> str:
    """Extract the Section 5 text from 'Post-review changes' to the next heading of same/higher level."""
    m = _POST_REVIEW_ITEM_RE.search(sec5)
    heading_level: int | None = None
    if m:
        start = m.start()
        if m.group(1):
            heading_level = len(m.group(1))
    else:
        m2 = _POST_REVIEW_RE.search(sec5)
        if not m2:
            return ""
        start = sec5.rfind("\n", 0, m2.start()) + 1
        line_end = sec5.find("\n", m2.start())
        first_line = sec5[start : (line_end if line_end >= 0 else len(sec5))]
        hm = _HEADING_LINE_RE.match(first_line)
        if hm:
            heading_level = len(hm.group(1))
    first_nl = sec5.find("\n", start)
    if first_nl < 0:
        return sec5[start:]
    pos = first_nl + 1
    while pos < len(sec5):
        nxt_nl = sec5.find("\n", pos)
        line_end = nxt_nl if nxt_nl >= 0 else len(sec5)
        line = sec5[pos:line_end]
        hm = _HEADING_LINE_RE.match(line)
        if hm and (heading_level is None or len(hm.group(1)) <= heading_level):
            return sec5[start:pos]
        pos = line_end + 1 if nxt_nl >= 0 else len(sec5)
    return sec5[start:]


def _analysis_anchor(report_dir: Path) -> str:
    """SHA-256 of appendix/analysis.py ('' when absent): what the reviewer's code reading is bound to."""
    fp = report_dir / "appendix" / "analysis.py"
    return _file_sha256(fp) if is_confined(fp, report_dir) and fp.is_file() else ""


def _formal_challenge_paths(report_dir: Path) -> list[Path]:
    """Confined ``appendix/formal/*/Challenge.lean`` files sorted by relative path."""
    formal_dir = report_dir / "appendix" / "formal"
    if not is_confined(formal_dir, report_dir) or not formal_dir.is_dir():
        return []
    out: list[Path] = []
    for sub in formal_dir.iterdir():
        if not is_confined(sub, report_dir) or not sub.is_dir():
            continue
        chal = sub / "Challenge.lean"
        if is_confined(chal, report_dir) and chal.is_file():
            out.append(chal)
    return sorted(out, key=lambda p: p.relative_to(formal_dir).as_posix())


def _formal_challenge_hashes(report_dir: Path) -> list[str]:
    """Per-file SHA-256 digests of every appendix/formal/*/Challenge.lean sorted by relative path."""
    return [_file_sha256(fp) for fp in _formal_challenge_paths(report_dir)]


def _formal_anchor(report_dir: Path) -> str:
    """SHA-256 over appendix/formal/*/Challenge.lean ('' when absent): binds Reviewer #2 statement fidelity."""
    import hashlib

    challenges = _formal_challenge_paths(report_dir)
    if not challenges:
        return ""
    h = hashlib.sha256()
    for fp in challenges:
        rel = fp.relative_to(report_dir).as_posix()
        h.update(f"{rel}\t{_file_sha256(fp)}\n".encode("utf-8"))
    return h.hexdigest()


def _check_code_anchor(
    declared: str,
    report_dir: Path,
    clean_text: str,
    section_positions: dict[str, int],
    sink: list[str],
) -> None:
    """ANCHOR-SCOPE: code. The recorded hash covers all executable code; a change needs its current prefix disclosed."""
    current = executable_anchor(report_dir / "appendix")
    if not current or current == declared:
        return
    sec5 = _extract_section_slice(clean_text, section_positions, "Counter-Evidence & Alternative Explanations")
    if _POST_REVIEW_RE.search(sec5) and current[:12] in _post_review_slice(sec5).lower():
        return
    sink.append(
        f"appendix/gates/reviewer.md records code anchor {declared[:12]} but the executable code under appendix/ is now "
        f"{current[:12]}: list what changed in a 'Post-review changes' subsection of Section 5 together with {current[:12]}, "
        f"or run Reviewer #2 again."
    )


def _check_analysis_anchor(
    gtext: str,
    report_dir: Path,
    clean_text: str,
    section_positions: dict[str, int],
    sink: list[str],
    warnings: list[str] | None = None,
) -> None:
    """reviewer.md may record ANALYSIS-SHA256; code edited after that needs a 'Post-review changes' subsection with its current hash."""
    declared = re.search(r"^\s*ANALYSIS-SHA256:\s*([0-9a-fA-F]{64})\b", gtext, re.MULTILINE)
    if declared and re.search(r"^\s*ANCHOR-SCOPE:\s*code\b", gtext, re.MULTILINE | re.IGNORECASE):
        _check_code_anchor(declared.group(1).lower(), report_dir, clean_text, section_positions, sink)
        return
    current = _analysis_anchor(report_dir)
    if declared and warnings is not None and len(executable_files(report_dir / "appendix")) > 1:
        warnings.append(
            NOTICE_PREFIX + "appendix/gates/reviewer.md records a legacy ANALYSIS-SHA256 that covers only "
            "appendix/analysis.py; later changes to other code are not tracked (a new Reviewer #2 run records all code)."
        )
    if not declared or not current or current == declared.group(1).lower():
        return
    sec5 = _extract_section_slice(clean_text, section_positions, "Counter-Evidence & Alternative Explanations")
    if _POST_REVIEW_RE.search(sec5):
        pr_slice = _post_review_slice(sec5).lower()
        if current[:12].lower() in pr_slice:
            return
        sink.append(
            f"appendix/gates/reviewer.md records ANALYSIS-SHA256 {declared.group(1)[:12]} but appendix/analysis.py is now "
            f"{current[:12]}: Section 5 has a 'Post-review changes' subsection without the current analysis.py SHA-256 "
            f"prefix ({current[:12]}); list {current[:12]} there, or run Reviewer #2 again."
        )
        return
    sink.append(
        f"appendix/gates/reviewer.md records ANALYSIS-SHA256 {declared.group(1)[:12]} but appendix/analysis.py is now "
        f"{current[:12]}: analysis.py changed after the reviewer saw it; list what changed in a 'Post-review changes' "
        f"subsection of Section 5, or run Reviewer #2 again."
    )


def _check_formal_anchor(
    gtext: str,
    report_dir: Path,
    clean_text: str,
    section_positions: dict[str, int],
    sink: list[str],
) -> None:
    """reviewer.md may record FORMAL-SHA256; Challenge.lean edited after review needs a 'Post-review changes' subsection with its current hash."""
    declared = re.search(r"^\s*FORMAL-SHA256:\s*([0-9a-fA-F]{64})\b", gtext, re.MULTILINE)
    current = _formal_anchor(report_dir)
    if not declared or not current or current == declared.group(1).lower():
        return
    sec5 = _extract_section_slice(clean_text, section_positions, "Counter-Evidence & Alternative Explanations")
    file_shas = _formal_challenge_hashes(report_dir)
    if _POST_REVIEW_RE.search(sec5):
        pr_slice = _post_review_slice(sec5).lower()
        has_agg = current[:12].lower() in pr_slice
        has_all_files = bool(file_shas) and all(sha[:12].lower() in pr_slice for sha in file_shas)
        if has_agg or has_all_files:
            return
        sink.append(
            f"appendix/gates/reviewer.md records FORMAL-SHA256 {declared.group(1)[:12]} but appendix/formal/*/Challenge.lean "
            f"has formal anchor {current[:12]}: Section 5 has a 'Post-review changes' subsection without the current "
            f"formal anchor ({current[:12]}); list that anchor (or every Challenge.lean SHA-256 prefix) there, or run Reviewer #2 again."
        )
        return
    sink.append(
        f"appendix/gates/reviewer.md records FORMAL-SHA256 {declared.group(1)[:12]} but appendix/formal/*/Challenge.lean "
        f"is now {current[:12]}: Challenge.lean changed after Reviewer #2 audited statement fidelity; disclose in a "
        f"'Post-review changes' subsection of Section 5, or run Reviewer #2 again."
    )


def _closed_disposition(clean_text: str, section_positions: dict[str, int]) -> bool:
    """Section 5 holds a Reviewer #2 Disposition Table with at least one action (the review loop was closed)."""
    sec5 = _extract_section_slice(clean_text, section_positions, "Counter-Evidence & Alternative Explanations")
    return bool(
        re.search(r"(?:Reviewer\s*#?2|Revisor\s*#?2|Disposition|Disposici[oó]n)", sec5, re.IGNORECASE)
        and re.search(r"\|\s*[`*]{0,2}(?:Fixed|Refuted|Deferred|Corregida|Refutada|Diferida)[`*]{0,2}\b", sec5, re.IGNORECASE)
    )


def _quote_matches_line(quoted: str, line: str) -> bool:
    """Match a gate QUOTE: substring against a file line, tolerating JSON-escaped double quotes (\\")."""
    norm_line = re.sub(r"\s+", " ", line).strip()
    norm_q = re.sub(r"\s+", " ", quoted).strip()
    if not norm_q:
        return False
    if norm_q in norm_line:
        return True
    if '\\"' in quoted:
        norm_unesc = re.sub(r"\s+", " ", quoted.replace('\\"', '"')).strip()
        if norm_unesc and norm_unesc in norm_line:
            return True
    return False


def _check_quote_targets(
    gate: str,
    quotes: list[tuple[str, str, str]],
    report_dir: Path,
    sink: list[str],
    exempt_targets: set[Path] | None = None,
) -> None:
    """Verify each gate ``QUOTE: <file>:<line>: "..."`` resolves inside ``report_dir`` without symlinks and matches."""
    for rel, line_no, quoted in quotes:
        rel_posix = rel.replace("\\", "/")
        rel_path = Path(rel_posix)
        if rel_path.is_absolute() or rel_posix.startswith(("/", "\\")):
            sink.append(f"appendix/gates/{gate}.md quotes '{rel}', which is outside the report folder.")
            continue
        candidate = report_dir / rel_posix
        if not is_confined(candidate, report_dir):
            if candidate.is_symlink():
                sink.append(f"appendix/gates/{gate}.md quotes '{rel}', which is a symlink (outside the report folder).")
            else:
                sink.append(f"appendix/gates/{gate}.md quotes '{rel}', which is outside the report folder.")
            continue
        target = candidate.resolve()
        if exempt_targets and target in exempt_targets:
            continue
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines() if target.is_file() else []
        idx = int(line_no) - 1
        if not (0 <= idx < len(lines)) or not _quote_matches_line(quoted, lines[idx]):
            sink.append(
                f"appendix/gates/{gate}.md quotes {rel}:{line_no} but that line does not contain \"{quoted[:60]}\"."
            )


def _check_gate_binding(
    gate: str,
    gtext: str,
    report_dir: Path,
    clean_text: str,
    section_positions: dict[str, int],
    gate_sink: list[str],
    warnings: list[str],
    errors: list[str] | None = None,
) -> None:
    headers = len(re.findall(r"^\s*REVIEWED-SHA256:", gtext, re.MULTILINE))
    if headers >= 2:  # the validator reads the first header, so an appended pass would be judged by the stale one
        (gate_sink if errors is None else errors).append(
            f"appendix/gates/{gate}.md has {headers} REVIEWED-SHA256 lines; a later pass must replace the file, not append."
        )
    missing = [label for label, pattern in GATE_HEADER_FIELDS if not re.search(pattern, gtext, re.MULTILINE)]
    quotes = _QUOTE_RE.findall(gtext)
    if len(quotes) < GATE_MIN_QUOTES:
        missing.append(f"QUOTE: <file>:<line>: \"…\" (at least {GATE_MIN_QUOTES})")
    if missing:
        gate_sink.append(
            f"appendix/gates/{gate}.md is missing header field(s): {', '.join(missing)}; the gate must say who wrote it, "
            f"which version it reviewed (validate_report.py --gate-hash {gate}) and quote what it read."
        )
    declared = re.search(r"^\s*REVIEWED-SHA256:\s*([0-9a-fA-F]{64})\b", gtext, re.MULTILINE)
    if declared:
        declared_sha = declared.group(1).lower()
        current = gate_hash(report_dir, gate)
        if current != declared_sha:
            if gate == "source_verifier" and declared_sha == _gate_hash_v2(report_dir, gate):
                warnings.append(
                    NOTICE_PREFIX
                    + "Legacy GATE_HASH_VERSION=2 source_verifier hash — re-stamp with --gate-header source_verifier to upgrade to v3."
                )
                current = declared_sha
            elif gate != "reviewer" and declared_sha == gate_hash(report_dir, gate, legacy=True):
                gate_sink.append(
                    f"appendix/gates/{gate}.md uses gate hash format v1; re-run gate on the current files "
                    f"(format v{GATE_HASH_VERSION} also binds what this gate audits in report.md)."
                )
                current = declared_sha
        if current != declared_sha:
            msg = (
                f"appendix/gates/{gate}.md reviewed an earlier version: REVIEWED-SHA256 {declared.group(1)[:16]} != current "
                f"{current[:16]}; re-run the gate on the current files."
            )
            if gate == "reviewer":  # fixes made after Reviewer #2 legitimately change what it read
                if not _closed_disposition(clean_text, section_positions):
                    warnings.append(
                        msg + " (Expected after Reviewer #2 fixes: every critique must be closed in the Disposition Table.)"
                    )
            else:
                gate_sink.append(msg)
    root = report_dir.resolve()
    # Reviewer #2 quotes the draft and the files its hash covers. Once its critiques are closed in the Disposition
    # Table, the author has legitimately re-run analysis.py, so report.md, sources.csv, data_attempts.csv, output.txt
    # and charts.json all change by design (B4 / VAL-5) and those QUOTE: targets are exempt. Quotes of other appendix
    # files (e.g. preregistration.json) still have to match unless the quoted line itself changed to fix a critique.
    reviewed_draft_fixed = gate == "reviewer" and _closed_disposition(clean_text, section_positions)
    reviewer_exempt_targets = (
        {
            root / "report.md",
            root / "appendix" / "sources.csv",
            root / "appendix" / "data_attempts.csv",
            root / "appendix" / "output.txt",
            root / "charts.json",
            root / "appendix" / "charts.json",
        }
        if reviewed_draft_fixed
        else None
    )
    _check_quote_targets(gate, quotes, report_dir, gate_sink, exempt_targets=reviewer_exempt_targets)
    if re.search(r"^\s*MODE:\s*self-review\b", gtext, re.MULTILINE):
        method = _extract_section_slice(clean_text, section_positions, "Methodology & Evidence Standards")
        if not _SELF_REVIEW_DECLARED_RE.search(method):
            warnings.append(
                f"appendix/gates/{gate}.md is a self-review (MODE: self-review), not an independent subagent; say so in "
                f"Section 3 (e.g. 'gates run as self-review: no subagent tool available')."
            )


def check_gate_draft(
    report_dir: Path,
    gate: str,
    draft_text: str,
    gate_markers: Mapping[str, Any] = GATE_MARKERS,
    min_chars: int = GATE_MIN_CHARS,
    home_path_re: re.Pattern[str] = HOME_PATH_RE,
) -> list[str]:
    """Run all format, binding, quote, marker, and privacy checks on a single gate draft."""
    if gate not in gate_markers:
        return [f"Unknown gate '{gate}'."]
    issues: list[str] = []
    if not draft_text or not draft_text.strip():
        return [f"appendix/gates/{gate}.md is missing or empty."]
    if len(draft_text.strip()) < min_chars:
        issues.append(
            f"appendix/gates/{gate}.md is under {min_chars} characters; save the gate's full answer, not a placeholder."
        )
    headers = len(re.findall(r"^\s*REVIEWED-SHA256:", draft_text, re.MULTILINE))
    if headers >= 2:
        issues.append(
            f"appendix/gates/{gate}.md has {headers} REVIEWED-SHA256 lines; a later pass must replace the file, not append."
        )
    missing_hdr = [label for label, pattern in GATE_HEADER_FIELDS if not re.search(pattern, draft_text, re.MULTILINE)]
    quotes = _QUOTE_RE.findall(draft_text)
    if len(quotes) < GATE_MIN_QUOTES:
        missing_hdr.append(f'QUOTE: <file>:<line>: "…" (at least {GATE_MIN_QUOTES})')
    if missing_hdr:
        issues.append(
            f"appendix/gates/{gate}.md is missing header field(s): {', '.join(missing_hdr)}; "
            f"generate the header with validate_report.py --gate-header {gate}."
        )
    declared = re.search(r"^\s*REVIEWED-SHA256:\s*([0-9a-fA-F]{64})\b", draft_text, re.MULTILINE)
    if declared:
        current = gate_hash(report_dir, gate)
        if current != declared.group(1).lower():
            issues.append(
                f"appendix/gates/{gate}.md reviewed an earlier version: REVIEWED-SHA256 {declared.group(1)[:16]} != current "
                f"{current[:16]}; re-run the gate on the current files."
            )
    _check_quote_targets(gate, quotes, report_dir, issues)
    missing_markers = [
        label for label, pattern in gate_markers[gate] if not re.search(pattern, draft_text, re.MULTILINE | re.IGNORECASE)
    ]
    if missing_markers:
        issues.append(
            f"appendix/gates/{gate}.md is missing marker(s) its prompt requires: {', '.join(missing_markers)} "
            f"(see references/agents/{gate.replace('_', '-')}.md, Output section)."
        )
    if home_path_re.search(draft_text):
        issues.append(
            f"appendix/gates/{gate}.md quotes a home-directory path; it is embedded in report.html, "
            f"so report counts instead (e.g. 'home-directory paths in report.html: 0')."
        )
    non_quote_text = "\n".join(
        ln for ln in draft_text.splitlines() if not re.match(r"^\s*QUOTE:", ln)
    )
    if re.search(r"\{\{(?:num|fig):", non_quote_text):
        issues.append(
            f"appendix/gates/{gate}.md contains a literal {{{{num:…}}}}/{{{{fig:…}}}} marker; write "
            f"'number placeholder' or 'figure marker' instead."
        )
    if gate == "qa":
        issues.extend(qa_gate_consistency_errors(draft_text))
    elif gate == "source_verifier":
        issues.extend(sv_gate_consistency_errors(draft_text))
    return issues


def qa_gate_consistency_errors(gtext: str) -> list[str]:
    """Flag internal contradictions in appendix/gates/qa.md (QA: PASS with FAIL lines/count, dual headlines, or count mismatch)."""
    errs: list[str] = []
    qa_failed = [m.group(1) for m in re.finditer(r"^\s*(\d+)[.)]?\s+FAIL\b", gtext, re.MULTILINE | re.IGNORECASE)]
    fail_count_m = re.search(r"^\s*FAIL\s+count:\s*(\d+)\b", gtext, re.MULTILINE | re.IGNORECASE)
    declared_fail_count = int(fail_count_m.group(1)) if fail_count_m else None
    has_qa_pass = bool(re.search(r"^\s*QA:\s*PASS\b", gtext, re.MULTILINE | re.IGNORECASE))
    has_qa_fail = bool(re.search(r"^\s*QA:\s*FAIL\b", gtext, re.MULTILINE | re.IGNORECASE))
    if has_qa_pass and has_qa_fail:
        errs.append(
            "appendix/gates/qa.md contradicts itself: cannot declare both QA: PASS and QA: FAIL headlines."
        )
    if has_qa_pass and (len(qa_failed) > 0 or (declared_fail_count is not None and declared_fail_count > 0)):
        errs.append(
            "appendix/gates/qa.md contradicts itself: QA: PASS cannot appear alongside "
            f"FAIL check line(s) ({', '.join(qa_failed) or 'none'}) or FAIL count > 0 ({declared_fail_count}); "
            "fix the failures and re-run QA, or record QA: FAIL."
        )
    if declared_fail_count is not None and declared_fail_count != len(qa_failed):
        errs.append(
            f"appendix/gates/qa.md contradicts itself: FAIL count: {declared_fail_count} disagrees with "
            f"{len(qa_failed)} '<#> FAIL' check line(s)."
        )
    if not has_qa_pass and len(qa_failed) == 0 and (declared_fail_count is None or declared_fail_count == 0):
        errs.append(
            "appendix/gates/qa.md contradicts itself: no 'QA: PASS' line yet zero '<#> FAIL' check lines "
            "(and FAIL count is missing or 0); record QA: PASS or list the failed checks."
        )
    return errs


def sv_gate_consistency_errors(gtext: str) -> list[str]:
    """Flag internal contradictions in appendix/gates/source_verifier.md (dual headlines or PASS with FAIL lines)."""
    errs: list[str] = []
    has_sv_pass = bool(re.search(r"^\s*SOURCE-VERIFIER:\s*PASS\b", gtext, re.MULTILINE | re.IGNORECASE))
    has_sv_fail = bool(re.search(r"^\s*SOURCE-VERIFIER:\s*FAIL\b", gtext, re.MULTILINE | re.IGNORECASE))
    sv_failed = [m.group(1) for m in re.finditer(r"^\s*(\d+)[.)]?\s+FAIL\b", gtext, re.MULTILINE | re.IGNORECASE)]
    if has_sv_pass and has_sv_fail:
        errs.append(
            "appendix/gates/source_verifier.md contradicts itself: cannot declare both SOURCE-VERIFIER: PASS "
            "and SOURCE-VERIFIER: FAIL headlines."
        )
    if has_sv_pass and sv_failed:
        errs.append(
            "appendix/gates/source_verifier.md contradicts itself: SOURCE-VERIFIER: PASS cannot appear "
            f"alongside FAIL check line(s) ({', '.join(sv_failed)}); record SOURCE-VERIFIER: FAIL or resolve the checks."
        )
    return errs


_REVIEWER_ITEM = re.compile(r"^\s*(?:UNVERIFIED:\s*)?(\d+)\.\s+\[", re.MULTILINE)
_DISPOSITION_ACTIONS = {"fixed", "refuted", "deferred", "corregida", "refutada", "diferida"}
_DISP_ITEM_NUM_RE = re.compile(
    r"^(?:(?:item|critique|cr[ií]tica|flaw|issue|point|r)\s*)?#?\s*(\d+)\.?$",
    re.IGNORECASE,
)

_QA_GATE_REF_RE = re.compile(r"(?:appendix/)?gates/qa\.md", re.IGNORECASE)
_SV_GATE_REF_RE = re.compile(r"(?:appendix/)?gates/source_verifier\.md", re.IGNORECASE)
_QA_ANY_CHECK_RE = re.compile(r"\b(?:check|chequeo|control|verificaci[oó]n)\s*#?\s*\d+\b", re.IGNORECASE)
_SV_TOKEN_STOPWORDS = frozenset({
    "of", "in", "on", "to", "by", "at", "is", "as", "or", "an", "be", "no", "de", "la", "el", "en", "un",
    "row", "line", "the", "and", "for", "not", "are", "was", "has", "see", "csv", "url", "tier", "source",
    "sources", "claim", "problem", "problems", "check", "item", "file", "data",
    "matrix", "matriz", "fila", "appendix", "gates", "section", "report", "table", "tabla", "json", "md",
})
_SV_ID_TOKEN_RE = re.compile(r"^[A-Za-z]+\d+[A-Za-z0-9_-]*$")


def _has_substantive_justification(residual: str) -> bool:
    """True when residual prose after stripping matched tokens/gate refs has >= 15 non-ws chars and >= 3 words."""
    cleaned = re.sub(r"[`*_~#>\-\[\](){}|:;,.!?/\\'\"·—–•]+", " ", residual)
    non_ws = re.sub(r"\s+", "", cleaned)
    words = re.findall(r"[^\W\d_]+", cleaned)
    return len(non_ws) >= 15 and len(words) >= 3


def _sv_target_justified(sec7_text: str, target: str) -> bool:
    """True when a line in Section 7 names ``target`` (exact or core identifier token, word-bounded) + justification."""
    tgt = target.strip()
    if not tgt:
        return False
    exact_re = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(tgt)}(?![A-Za-z0-9_])", re.IGNORECASE)
    raw_tokens = re.findall(r"[A-Za-z0-9_-]+", tgt)
    id_tokens = [tok for tok in raw_tokens if _SV_ID_TOKEN_RE.match(tok)]
    if id_tokens:
        core_tokens = id_tokens
    else:
        core_tokens = [
            tok for tok in raw_tokens
            if len(tok) >= 3 and tok.lower() not in _SV_TOKEN_STOPWORDS and not tok.isdigit()
        ]
    core_res = [
        re.compile(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])")
        for tok in core_tokens
    ]
    for line in sec7_text.splitlines():
        clean_line = _SV_GATE_REF_RE.sub(" ", line)
        matched_re: re.Pattern[str] | None = None
        if exact_re.search(clean_line):
            matched_re = exact_re
        else:
            for pat in core_res:
                if pat.search(clean_line):
                    matched_re = pat
                    break
        if matched_re is None:
            continue
        residual = matched_re.sub(" ", clean_line)
        if _has_substantive_justification(residual):
            return True
    return False


def sv_unjustified_targets(sec7_text: str, targets: list[str]) -> list[str]:
    """Targets of a failed source verifier that lack their own Section 7 line (``[reason-code]`` + justification).

    Every problem needs a separate line: a single line naming several targets can accept only one of them.
    """
    lines = [ln for ln in sec7_text.splitlines() if _QA_REASON_TAG_RE.search(ln)]
    candidates = [
        [i for i, ln in enumerate(lines) if _sv_target_justified(_QA_REASON_TAG_RE.sub(" ", ln), tgt)]
        for tgt in targets
    ]
    owner: dict[int, int] = {}

    def assign(idx: int, seen: set[int]) -> bool:
        for line_no in candidates[idx]:
            if line_no in seen:
                continue
            seen.add(line_no)
            if line_no not in owner or assign(owner[line_no], seen):
                owner[line_no] = idx
                return True
        return False

    return [tgt for idx, tgt in enumerate(targets) if not assign(idx, set())]


def reviewer_item_numbers(text: str) -> list[int]:
    """Critique numbers in a Reviewer #2 answer: leading integers of numbered lines opening with ``[category]``."""
    return [int(m.group(1)) for m in _REVIEWER_ITEM.finditer(text)]


def reviewer_items(text: str) -> int:
    """Critiques in a Reviewer #2 answer: numbered lines that open with a ``[category]`` (the coverage block does not)."""
    return len(reviewer_item_numbers(text))


def disposition_entries(section5: str) -> list[tuple[int | None, str]]:
    """Parse Section 5 Disposition Table action rows into ``(item_number_or_None, evidence_text)`` pairs."""
    entries: list[tuple[int | None, str]] = []
    for raw_line in section5.splitlines():
        line = raw_line.strip()
        if not line.startswith("|"):
            continue
        cells = _split_md_table_row(line)
        if _is_separator_row(cells):
            continue
        action_idx: int | None = None
        for idx, cell in enumerate(cells):
            if cell.strip().strip("`*").strip().lower() in _DISPOSITION_ACTIONS:
                action_idx = idx
                break
        if action_idx is None:
            continue
        first = cells[0].strip().strip("`*").strip() if cells else ""
        num_match = _DISP_ITEM_NUM_RE.match(first)
        item_num = int(num_match.group(1)) if num_match else None
        if len(cells) >= 4:
            if action_idx + 1 < len(cells):
                ev_cells = cells[action_idx + 1 :]
            else:
                ev_cells = [c for i, c in enumerate(cells) if i not in (0, 1, action_idx)]
        else:
            ev_cells = [c for i, c in enumerate(cells) if i not in (0, action_idx)]
        evidence = " ".join(c.strip() for c in ev_cells if c.strip())
        entries.append((item_num, evidence))
    return entries


def disposition_rows(section5: str) -> int:
    """Table rows in Section 5 with a cell that is exactly one of the six actions (backticks and asterisks ignored)."""
    return len(disposition_entries(section5))
