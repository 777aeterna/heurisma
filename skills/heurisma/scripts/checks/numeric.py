"""Numeric closure (Section 4 tables, chart text) and the calibrated-verdict size check."""

from __future__ import annotations

import functools
import math
import re
from typing import Any

from checks.common import (
    NUM_MARKER_RE,
    _VERDICT_NUMBER_RE,
    _VERDICT_SENTENCE_RE,
    _extract_section_slice,
)
from checks.prereg import _canon_number, _plain_readings

_HAY_NUMBER_RE = re.compile(r"[+\-−]?\d+(?:[.,]\d+)*")
_HAY_FLOAT_TOKEN_RE = re.compile(r"[+\-−]?\d+(?:[.,]\d+)*%?")


def _signed_values(token: str) -> set[str]:
    """Every value a number may mean, canonical (``1,024`` -> {1.024, 1024}; ``2.00`` -> 2; ``−0.50`` -> -0.5; ``−0.00`` -> 0)."""
    token = token.replace("−", "-").rstrip("%")
    sign = "-" if token.startswith("-") else ""
    digits = token.lstrip("+-")
    return {("0" if c == "0" else sign + c) for r in _plain_readings(digits) for c in (_canon_number(r),)} if digits else set()


@functools.lru_cache(maxsize=8)
def _hay_values(hay_raw: str) -> frozenset[str]:
    return frozenset(v for m in _HAY_NUMBER_RE.finditer(hay_raw) for v in _signed_values(m.group(0)))


def _parse_decimal_candidates(token: str) -> tuple[list[tuple[float, int]], bool, str] | None:
    """Return ``([(value, decimal_places), ...], is_pct, sign)`` for a numeric token, or ``None``."""
    s = token.strip().replace("−", "-")
    is_pct = s.endswith("%")
    if is_pct:
        s = s[:-1]
    sign = "-" if s.startswith("-") else ("+" if s.startswith("+") else "")
    digits = s.lstrip("+-")
    if not digits:
        return None
    parsed: list[tuple[float, int]] = []
    for reading in _plain_readings(digits):
        frac_len = len(reading.split(".", 1)[1]) if "." in reading else 0
        try:
            val = float(sign + reading)
        except ValueError:
            continue
        if math.isfinite(val):
            parsed.append((val, frac_len))
    return (parsed, is_pct, sign) if parsed else None


def _sign_matches(val: float, sign: str, h: float) -> bool:
    if val > 0.0:
        return h > 0.0
    if val < 0.0:
        return h < 0.0
    if sign == "-":
        return h <= 0.0
    if sign == "+":
        return h >= 0.0
    return True


def _matches_with_rounding(token: str, hay_floats: tuple[float, ...]) -> bool:
    """Accept a decimal/percentage token (d >= 1 displayed decimals) within +/-0.5 ULP of any haystack float."""
    info = _parse_decimal_candidates(token)
    if info is None:
        return False
    parsed, is_pct, sign = info
    for val, decimals in parsed:
        if decimals < 1:
            continue
        tol = 0.5 * (10 ** (-decimals)) + 1e-12
        for h in hay_floats:
            if not math.isfinite(h):
                continue
            if _sign_matches(val, sign, h) and abs(val - h) <= tol:
                return True
            if is_pct:
                h_pct = h * 100.0
                if _sign_matches(val, sign, h_pct) and abs(val - h_pct) <= tol:
                    return True
    return False


@functools.lru_cache(maxsize=8)
def _hay_floats_split(hay_raw: str) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Extract ``(plain_and_fraction_floats, explicit_pct_floats)`` from ``hay_raw``."""
    plain_vals: list[float] = []
    pct_vals: list[float] = []
    for m in _HAY_FLOAT_TOKEN_RE.finditer(hay_raw):
        info = _parse_decimal_candidates(m.group(0))
        if info is None:
            continue
        parsed, tok_is_pct, _ = info
        for val, _ in parsed:
            if tok_is_pct:
                pct_vals.append(val)
                plain_vals.append(val / 100.0)
            else:
                plain_vals.append(val)
    return tuple(plain_vals), tuple(pct_vals)


_TABLE_SKIP_RE = re.compile(
    r"\{\{[^}]+\}\}|\[@[^\]]+\]|(?:Section|Secci[oó]n|§)\s*\d+(?:\.\d+)*"
    r"|\bTier\s*[123]\b|\bN-[12]\b|\b\d+(?:/\d+)?\s*(?:kV|MW|GW|MWh|GWh|Hz)\b"
    r"|\b\d{4}-\d{2}(?:-\d{2})?\b",
    re.IGNORECASE,
)
_TABLE_STAT_RE = re.compile(r"(?<![\w.])(?:[+\-−]\d+(?:[.,]\d+)*%?|\d+(?:[.,]\d+)+%?|\d+%)")


def _closure_haystack(output_text: str, numbers_data: dict[str, Any] | None) -> tuple[str, str]:
    """(raw, normalised) text of output.txt plus the numbers.json values, the only places a figure may come from."""
    hay_parts = [output_text]
    if numbers_data:
        hay_parts.extend(str(v) for v in numbers_data.values())
    hay_raw = "\n".join(hay_parts)
    return hay_raw, hay_raw.replace("−", "-").replace(",", ".")


def _untraced_in(text: str, hay_raw: str, hay_norm: str, seen: set[str]) -> list[str]:
    """Statistical-looking figures of ``text`` found in neither haystack (years, dates, tiers, section refs and
    engineering constants are skipped; a bare ``1,00×`` is the trivial baseline of a ratio and needs no source)."""
    found: list[str] = []
    cleaned = _TABLE_SKIP_RE.sub(" ", text)
    for m in _TABLE_STAT_RE.finditer(cleaned):
        tok = m.group(0)
        norm = tok.replace("−", "-").replace(",", ".")
        bare = norm.lstrip("+-").rstrip("%")
        if re.fullmatch(r"(?:19|20)\d\d", bare):
            continue
        if cleaned[m.end():m.end() + 1] in ("×", "x", "X") and re.fullmatch(r"\+?1(?:\.0+)?", norm):
            continue
        if norm in seen:
            continue
        candidates = {tok, norm, bare, bare.replace(".", ",")}
        if _signed_values(tok) & _hay_values(hay_raw):  # the same value, formatted differently (1,024 = 1024; 2.00 = 2.0000)
            continue
        plain_floats, pct_floats = _hay_floats_split(hay_raw)
        if _matches_with_rounding(tok, plain_floats) or (
            tok.endswith("%") and pct_floats and _matches_with_rounding(tok[:-1], pct_floats)
        ):
            continue
        if any(
            re.search(rf"(?<![\d.,]){re.escape(c)}(?!\d)", hay_raw) or re.search(rf"(?<![\d.,]){re.escape(c)}(?!\d)", hay_norm)
            for c in candidates
            if c
        ):
            continue
        seen.add(norm)
        found.append(tok)
    return found


def check_caption_closure(
    charts: Any,
    output_text: str,
    numbers_data: dict[str, Any] | None,
    level: int,
) -> tuple[list[str], list[str]]:
    """Flag figures in the title/caption/source of a chart that appear in neither output.txt nor numbers.json."""
    if not isinstance(charts, list):
        return [], []
    hay_raw, hay_norm = _closure_haystack(output_text, numbers_data)
    msgs: list[str] = []
    for i, ch in enumerate(charts):
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or f"fig_{i + 1}")
        for field in ("title", "caption", "source"):
            value = ch.get(field)
            if not isinstance(value, str):
                continue
            untraced = _untraced_in(value, hay_raw, hay_norm, set())
            if untraced:
                msgs.append(
                    f"Chart '{cid}' {field} contains untraced numeric figure(s) not found in appendix/output.txt or "
                    f"appendix/numbers.json: {', '.join(untraced[:5])}; build the {field} from the analysis output instead "
                    f"of typing the figure."
                )
    return (msgs, []) if level == 3 else ([], msgs)


def check_numeric_closure(
    clean_text: str,
    section_positions: dict[str, int],
    output_text: str,
    numbers_data: dict[str, Any] | None,
    level: int,
) -> tuple[list[str], list[str]]:
    """Flag statistical numbers hand-typed in Section 4 tables that appear in neither output.txt nor numbers.json."""
    findings = _extract_section_slice(clean_text, section_positions, "Findings")
    if not findings:
        return [], []
    hay_raw, hay_norm = _closure_haystack(output_text, numbers_data)

    untraced: list[str] = []
    seen: set[str] = set()
    lines = findings.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        # Skip header and separator rows
        if re.fullmatch(r"\|[\s:\-|]+\|", stripped):
            continue
        if idx + 1 < len(lines) and re.fullmatch(r"\|[\s:\-|]+\|", lines[idx + 1].strip()):
            continue
        untraced.extend(_untraced_in(stripped, hay_raw, hay_norm, seen))
    if not untraced:
        return [], []
    msg = (
        f"Section 4 table contains untraced numeric figure(s) not found in appendix/output.txt or "
        f"appendix/numbers.json: {', '.join(untraced[:5])}; compute them in appendix/analysis.py and reference via "
        f"{{{{num:key}}}}."
    )
    return ([msg], []) if level == 3 else ([], [msg])


_VERDICT_EXPONENT_RE = re.compile(
    r"\^\s*(?:\([^)\n]{1,24}\)|\{[^}\n]{1,24}\}|[+\-−]?\d+(?:[.,]\d+)?(?:/\d+)?)"
)
_VERDICT_COMPOUND_RE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?[-–][^\W\d_][\w-]*")
_VERDICT_FUNC_INDEX_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*\(\s*[A-Za-z][A-Za-z0-9_]*\s*[+\-−]\s*\d+\s*\)")
_VERDICT_LABEL_RE = re.compile(
    r"(?:\b(?:Lean|Python|Stage|Level|Tier|Section|Secci[oó]n|Nivel|Etapa|Phase|Fase|Step|Check|Table|Tabla|Figure|Figura|Reviewer)\s*#?\s*|§\s*)\d+(?:\.\d+)*\b",
    re.IGNORECASE,
)
_VERDICT_MATH_CONST_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?\s*(?:[*·×]\s*)?)?(?<![A-Za-z0-9_])(?:ln|log(?:_?(?:2|10)|₂|₁₀)?|sqrt)\s*(?:\(\s*\d+(?:[.,]\d+)?\s*\)|\s+\d+(?:[.,]\d+)?\b)",
    re.IGNORECASE,
)


def _verdict_stats(verdict: str) -> tuple[int, int]:
    """(sentences, numbers) of a calibrated verdict, ignoring citations, tags, years, exponents, compound modifiers, algebraic indices, version/section labels, and log/sqrt constants."""
    body = re.sub(r"\[@[^\]]+\]", "", verdict)
    body = re.sub(r"`?\[(?:Strong|Moderate|Preliminary|Speculative|Fuerte|Moderada|Preliminar|Especulativa)\]`?", "", body)
    markers = len(NUM_MARKER_RE.findall(body))
    plain = NUM_MARKER_RE.sub(" ", body)
    plain_for_nums = _VERDICT_EXPONENT_RE.sub("", plain)
    plain_for_nums = _VERDICT_COMPOUND_RE.sub("", plain_for_nums)
    plain_for_nums = _VERDICT_FUNC_INDEX_RE.sub("", plain_for_nums)
    plain_for_nums = _VERDICT_LABEL_RE.sub(" ", plain_for_nums)
    plain_for_nums = _VERDICT_MATH_CONST_RE.sub(" ", plain_for_nums)
    numbers = [n for n in _VERDICT_NUMBER_RE.findall(plain_for_nums) if not re.fullmatch(r"(?:19|20)\d\d", n)]
    sentences = [x for x in _VERDICT_SENTENCE_RE.split(plain.strip()) if x.strip()]
    return len(sentences), len(numbers) + markers
