"""Make a value safe to append to a CSV that a person may open in a spreadsheet (formula injection, Trojan Source).

``providers.base.clean_text`` is the stricter cleaner for text taken from a database response (it also truncates and
collapses whitespace). This one is for the provenance logs, whose values are read back and compared: it never
truncates and leaves numbers and ``-`` placeholders as they are.
"""

from __future__ import annotations

import re
from typing import Any

# A tab or a line break inside a cell becomes a space; every other C0/C1 control and bidirectional mark is removed.
_BREAKS = (9, 10, 11, 12, 13, 0x85, 0x2028, 0x2029)
_CONTROLS = (*range(32), *range(127, 160), 0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))
_CLEAN = {**dict.fromkeys(_CONTROLS), **dict.fromkeys(_BREAKS, " ")}
_FORMULA_START = ("=", "+", "-", "@")
_HARMLESS = re.compile(r"-+|[+-]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?%?")


def _is_formula(raw: str, cleaned: str) -> bool:
    if raw.startswith((chr(9), chr(13))):
        return True
    text = cleaned.strip()
    return text.startswith(_FORMULA_START) and not _HARMLESS.fullmatch(text)


def safe_cell(value: Any) -> Any:
    """``value`` without control and bidi characters, with an apostrophe before anything a spreadsheet would run as a
    formula (a leading ``=``, ``+``, ``-``, ``@``, tab or carriage return). A value that is not text is returned as is."""
    if not isinstance(value, str):
        return value
    cleaned = value.translate(_CLEAN)
    if not _is_formula(value, cleaned):
        return cleaned
    if value.startswith((chr(9), chr(13))):
        cleaned = cleaned[1:]  # the leading break itself is dropped, not turned into a space
    return "'" + cleaned


def safe_path_cell(value: str) -> str:
    """``safe_cell`` for a relative path that is later opened or matched: ``./`` neutralises it and still names the file."""
    cleaned = value.translate(_CLEAN)
    return "./" + cleaned if _is_formula(value, cleaned) else cleaned


def plain_cell(value: str) -> str:
    """``value`` without the apostrophe ``safe_cell`` put before a formula, to compare it with a row written without one."""
    return value[1:] if value.startswith("'") and value[1:].lstrip().startswith(_FORMULA_START) else value
