#!/usr/bin/env python3
"""Lean 4 / Lake formal-verification adapter modeled on anthropics/formal-math (Python >= 3.9, stdlib only)."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Mapping
from urllib.parse import urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from contracts import (  # noqa: E402
    CONJECTURES_JSON as CONJECTURES_JSON,
    FORMAL_PROOFS_CSV as FORMAL_PROOFS_CSV,
    FORMAL_PROOF_COLS as FORMAL_PROOF_COLS,
    SOURCE_COLS as SOURCE_COLS,
    STANDARD_LEAN_AXIOMS as STANDARD_LEAN_AXIOMS,
    VALID_TIERS as VALID_TIERS,
    __version__ as __version__,
)
import fetch_lib  # noqa: E402
import local_data  # noqa: E402

DEFAULT_TOOLCHAIN = "leanprover/lean4:v4.16.0"
DEFAULT_REF_FILES: tuple[str, ...] = ("README.md", "lean-toolchain", "lakefile.toml", "Challenge.lean")
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*$")


class FormalError(ValueError):
    """Raised when formal project scaffolding, verification, or registration fails."""


def _validate_slug(slug: str) -> str:
    s = (slug or "").strip()
    if not _SLUG_RE.fullmatch(s):
        raise FormalError(f"Invalid formal project slug {slug!r}; use 1..64 ASCII letters, digits, '_' or '-'.")
    return s


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_executable(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        return path.suffix.lower() in (".exe", ".cmd", ".bat", ".com")
    return os.access(path, os.X_OK)


# Explicit allowlist of host variables the Lean/Lake toolchain lookup and `lake build` need; nothing else is read.
FORMAL_ENV_KEYS: tuple[str, ...] = (
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "COMSPEC", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL",
    "ELAN_HOME", "ELAN_TOOLCHAIN", "LAKE_HOME", "GIT_SSL_CAINFO", "SSL_CERT_FILE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "HEURISMA_LAKE", "HEURISMA_LEAN", "HEURISMA_COMPARATOR", "HEURISMA_LANDRUN",
    "HEURISMA_OFFLINE", "HEURISMA_GITHUB_RAW_URL", "HEURISMA_LEAN_TIMEOUT",
)


def _resolve_lean_timeout(env: Mapping[str, str], explicit: int | None) -> int:
    """Resolve Lean build timeout in seconds, clamped to [30, 1800] (default 300)."""
    raw: int | None = explicit
    if raw is None:
        env_val = (env.get("HEURISMA_LEAN_TIMEOUT") or "").strip()
        if env_val:
            try:
                raw = int(env_val)
            except ValueError:
                raw = None
    if raw is None:
        return 300
    return max(30, min(1800, int(raw)))


def formal_env() -> dict[str, str]:
    """Read only the explicit allowlist of variables the formal-verification adapter needs from the host environment."""
    out: dict[str, str] = {}
    for key in FORMAL_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            out[key] = val
    return out


def _find_tool(name: str, env_key: str, env: Mapping[str, str], *, check_elan: bool = False) -> Path | None:
    override = (env.get(env_key) or "").strip()
    if override:
        cand = Path(override)
        if _is_executable(cand):
            return cand

    path_var = env.get("PATH")
    if path_var:
        found = shutil.which(name, path=path_var)
        if found:
            return Path(found)

    if check_elan:
        home_raw = env.get("HOME") or env.get("USERPROFILE")
        if home_raw is None and "PATH" not in env:
            home_raw = str(Path.home())
        if home_raw:
            elan_bin = Path(home_raw) / ".elan" / "bin"
            suffixes = (".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
            for sfx in suffixes:
                cand_elan = elan_bin / f"{name}{sfx}"
                if _is_executable(cand_elan):
                    return cand_elan
    return None


def find_lake(env: Mapping[str, str] | None = None) -> tuple[Path | None, Path | None]:
    """Locate optional local (lake, lean) binaries without ever installing anything."""
    env = formal_env() if env is None else env
    lake_bin = _find_tool("lake", "HEURISMA_LAKE", env, check_elan=True)
    lean_bin = _find_tool("lean", "HEURISMA_LEAN", env, check_elan=True)
    if lake_bin is not None and lean_bin is None:
        suffixes = (".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
        for sfx in suffixes:
            sibling = lake_bin.parent / f"lean{sfx}"
            if _is_executable(sibling):
                lean_bin = sibling
                break
    if lake_bin is None:
        return None, None
    return lake_bin, lean_bin


def find_comparator(env: Mapping[str, str] | None = None) -> Path | None:
    """Locate optional `leanprover/comparator` binary if installed."""
    env = formal_env() if env is None else env
    return _find_tool("comparator", "HEURISMA_COMPARATOR", env, check_elan=True)


def find_landrun(env: Mapping[str, str] | None = None) -> Path | None:
    """Locate optional `landrun` sandbox binary if installed."""
    env = formal_env() if env is None else env
    return _find_tool("landrun", "HEURISMA_LANDRUN", env, check_elan=False)


# System directories readable inside the sandbox. Without read access to /dev (/dev/null) `lake build` fails.
_SANDBOX_SYSTEM_DIRS: tuple[str, ...] = ("/usr", "/lib", "/lib64", "/bin", "/etc", "/dev")


def landrun_args(
    work_proj: Path,
    tmp_lean: str,
    lake_bin: Path,
    *,
    extra_bins: tuple[Path, ...] = (),
    env: Mapping[str, str] | None = None,
) -> list[str]:
    """Return the `landrun` flags: read-only system and toolchain directories, read-write temporary workspace.

    Each tool grants its own directory and that of its symlink target, plus the directory above when it holds
    ``lib/lean`` (a Lean toolchain root). The elan home and ``LAKE_HOME`` are added too. A toolchain path that is
    a filesystem root, a home directory or an ancestor of one is never granted; missing paths are skipped.
    """
    env = formal_env() if env is None else env
    env_home = env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
    homes = [os.path.realpath(h) for h in (env_home, str(Path.home()))]

    toolchain: list[str] = []
    for tool in (lake_bin, *extra_bins):
        for spelled in (os.path.abspath(tool), os.path.realpath(tool)):
            bin_dir = os.path.dirname(spelled)
            toolchain.append(bin_dir)
            root = os.path.dirname(bin_dir)
            if os.path.isdir(os.path.join(root, "lib", "lean")):
                toolchain.append(root)
    toolchain.append(env.get("ELAN_HOME") or os.path.join(env_home, ".elan"))
    toolchain.append(env.get("LAKE_HOME") or "")

    def too_broad(path: str) -> bool:
        real = os.path.realpath(path)
        prefix = os.path.join(real, "")
        return os.path.dirname(real) == real or any(h == real or h.startswith(prefix) for h in homes)

    read_only = list(_SANDBOX_SYSTEM_DIRS) + [os.path.abspath(p) for p in toolchain if p and not too_broad(p)]
    args: list[str] = []
    for path in dict.fromkeys(read_only):
        if os.path.exists(path):
            args += ["--ro", path]
    return args + ["--rw", str(work_proj), "--rw", tmp_lean]


def _strip_with_state(source: str, *, strip_strings: bool = True) -> tuple[str, bool]:
    """Strip nested Lean block comments (/- ... -/), line comments (-- ...), and optionally string/char literals.

    Returns ``(stripped, balanced)`` where ``balanced`` is False when a block comment or
    string/char literal is left unterminated at end of input.
    """
    out: list[str] = []
    n = len(source)
    i = 0
    block_depth = 0
    in_line = False
    unterminated = False
    _IDENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_'")

    def emit(ch: str) -> None:
        out.append(ch)

    def blank(ch: str) -> None:
        out.append("\n" if ch == "\n" else " ")

    def skip_escape() -> None:
        nonlocal i
        if strip_strings:
            out.append(" ")
            i += 1
            if i < n:
                blank(source[i])
                i += 1
        else:
            emit(source[i])
            i += 1
            if i < n:
                emit(source[i])
                i += 1

    def strip_char_literal() -> None:
        nonlocal i, unterminated
        emit("'")
        i += 1
        while i < n:
            ch = source[i]
            if ch == "\\":
                skip_escape()
            elif ch == "'":
                emit("'")
                i += 1
                return
            else:
                if strip_strings:
                    blank(ch)
                else:
                    emit(ch)
                i += 1
        unterminated = True

    def strip_string(interp: bool) -> None:
        nonlocal i, unterminated
        emit('"')
        i += 1
        while i < n:
            ch = source[i]
            if ch == "\\":
                skip_escape()
            elif ch == '"':
                emit('"')
                i += 1
                return
            elif interp and ch == "{":
                if strip_strings:
                    emit(" ")
                    i += 1
                    strip_code(1)
                else:
                    emit(ch)
                    i += 1
                    strip_code(1)
            else:
                if strip_strings:
                    blank(ch)
                else:
                    emit(ch)
                i += 1
        unterminated = True

    def strip_block_comment() -> None:
        nonlocal i, block_depth
        while i < n:
            if source[i] == "/" and i + 1 < n and source[i + 1] == "-":
                block_depth += 1
                emit("  ")
                i += 2
            elif source[i] == "-" and i + 1 < n and source[i + 1] == "/":
                block_depth -= 1
                emit("  ")
                i += 2
                if block_depth == 0:
                    return
            else:
                blank(source[i])
                i += 1

    def strip_line_comment() -> None:
        nonlocal i
        while i < n:
            if source[i] == "\n":
                emit("\n")
                i += 1
                return
            emit(" ")
            i += 1

    def strip_code(interp_depth: int) -> None:
        nonlocal i, block_depth, in_line
        while i < n:
            ch = source[i]
            nxt = source[i + 1] if i + 1 < n else ""
            if block_depth > 0:
                strip_block_comment()
                continue
            if in_line:
                strip_line_comment()
                in_line = False
                continue
            if ch == "/" and nxt == "-":
                block_depth = 1
                emit("  ")
                i += 2
            elif ch == "-" and nxt == "-":
                in_line = True
                emit("  ")
                i += 2
            elif ch == '"':
                if i >= 2 and source[i - 2 : i] in ("s!", "f!"):
                    strip_string(True)
                else:
                    strip_string(False)
            elif ch == "'" and (i == 0 or source[i - 1] not in _IDENT_CHARS):
                strip_char_literal()
            elif interp_depth >= 1 and ch == "{":
                emit(" ")
                i += 1
                strip_code(interp_depth + 1)
            elif interp_depth >= 1 and ch == "}":
                emit(" ")
                i += 1
                return
            else:
                emit(ch)
                i += 1

    strip_code(0)
    balanced = block_depth == 0 and not unterminated
    return "".join(out), balanced


def strip_lean_comments_and_strings(source: str) -> str:
    """Return Lean 4 source with nested block comments, line comments, and string contents blanked out."""
    stripped, _ = _strip_with_state(source)
    return stripped


# Forbidden in Solution.lean (all) and Challenge.lean (all EXCEPT `sorry`, which is allowed as statement stub per P-07)
_SOLUTION_HAZARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sorry", re.compile(r"\bsorry\b")),
    ("admit", re.compile(r"\badmit\b")),
    ("axiom", re.compile(r"\baxiom\b")),
    ("opaque", re.compile(r"\bopaque\b")),
    ("extern_or_implemented_by", re.compile(r"@\[[^\]]*\b(?:extern|implemented_by)\b")),
    ("native_decide", re.compile(r"\bnative_decide\b")),
    ("Lean.ofReduceBool", re.compile(r"\bLean\.ofReduceBool\b")),
    ("debug_option", re.compile(r"\bset_option\s+debug(?:\.[A-Za-z0-9_.']+)?\b")),
    ("import_lean_meta", re.compile(r"\bimport\s+Lean(?:\.[A-Za-z0-9_.']+)?\b")),
    (
        "metaprogramming",
        re.compile(r"\b(?:elab_rules|elab|run_elab|run_cmd|macro_rules|macro|syntax|declare_syntax_cat)\b"),
    ),
    ("initializer", re.compile(r"\b(?:builtin_initialize|initialize)\b")),
    ("unsafe", re.compile(r"\bunsafe\b")),
)

_CHALLENGE_HAZARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (lbl, pat) for lbl, pat in _SOLUTION_HAZARD_PATTERNS if lbl != "sorry"
)

_VACUOUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("vacuous_false_premise", re.compile(r"\(\s*[A-Za-z0-9_']+\s*:\s*False\s*\)|\bFalse\s*(?:->|→)")),
    (
        "trivial_true_target",
        re.compile(
            r"\b(?:theorem|lemma)\b(?:(?!:=|\bdef\b|\bstructure\b|\bclass\b|\binductive\b|\btheorem\b|\blemma\b).)*?:\s*True\s*(?::=|\bby\b|\bwhere\b|$)",
            re.DOTALL | re.MULTILINE,
        ),
    ),
)

# Lean identifiers: any run of non-separator characters (Unicode letters, subscripts, dots) or «guillemet» atoms.
# Early warnings only: the kernel replay reads declaration names from the compiled environment, not from text.
_LEAN_IDENT = r"(?:«[^»\n]*»|[^\s:(){}\[\]«»,⦃⦄])+"
_THEOREM_DECL_RE = re.compile(rf"\b(?:theorem|lemma)\s+({_LEAN_IDENT})")
_PROP_DEF_DECL_RE = re.compile(
    rf"\bdef\s+({_LEAN_IDENT})\b(?:(?!:=|\btheorem\b|\blemma\b|\bdef\b).)*?:\s*Prop\s*:="
    r"(?:(?!\btheorem\b|\blemma\b|\bdef\b|\bend\b).)*?\bsorry\b",
    re.DOTALL,
)
_THEOREM_HEADER_RE = re.compile(
    rf"\b(?:theorem|lemma)\s+({_LEAN_IDENT})\s*(.*?)(?::=|\bwhere\b)",
    re.DOTALL,
)
_THEOREM_FULL_RE = re.compile(
    rf"\b(?:theorem|lemma)\s+({_LEAN_IDENT})\s*(.*?)(?::=|\bwhere\b)\s*(.*?)(?=\b(?:theorem|lemma|def|abbrev|end\s+[A-Za-z_]|namespace\s+[A-Za-z_])\b|\Z)",
    re.DOTALL,
)
_WHERE_BOUNDARY_RE = re.compile(r"(?<![\w'])where\b")
_TRIVIAL_CLOSING_TACTICS = frozenset(
    {
        "ring_nf", "ring", "simp", "simp_all", "simpa", "rfl", "norm_num", "norm_num1",
        "decide", "linarith", "nlinarith", "omega", "tauto", "aesop", "positivity",
        "noncomm_ring", "abel", "group", "field_simp",
    }
)
_PROP_TYPE_OP_RE = re.compile(r"(?:>=|<=|!=|≠|≥|≤|>|<|=|->|→|\bProp\b)")
_RESTATEMENT_HEADS = frozenset(
    {
        "by", "exact", "And.intro", "Or.inl", "Or.inr",
        "Iff.intro", "Exists.intro", "Prod.mk", "Subtype.mk",
    }
)
_RESTATEMENT_PROJS = frozenset({"1", "2", "left", "right", "mp", "mpr"})
_RESTATEMENT_CHARS_RE = re.compile(r"^[A-Za-z0-9_.'⟨⟩(),\s]+$")
_LEAN_IDENT_EXPR = r"[A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*"
_ZERO_LIT_EXPR = r"(?:0|\(\s*0\s*:\s*[A-Za-z_][A-Za-z0-9_.']*\s*\))"
_SELF_INEQ_RE = re.compile(rf"^({_LEAN_IDENT_EXPR})\s*(?:<|>|≠|!=)\s*\1$")
_POS_ATOM_RES: tuple[re.Pattern[str], ...] = (
    re.compile(rf"^{_ZERO_LIT_EXPR}\s*<\s*({_LEAN_IDENT_EXPR})$"),
    re.compile(rf"^({_LEAN_IDENT_EXPR})\s*>\s*{_ZERO_LIT_EXPR}$"),
    re.compile(rf"^({_LEAN_IDENT_EXPR})\s*(?:≠|!=)\s*{_ZERO_LIT_EXPR}$"),
    re.compile(rf"^{_ZERO_LIT_EXPR}\s*(?:≠|!=)\s*({_LEAN_IDENT_EXPR})$"),
)
_ZERO_ATOM_RES: tuple[re.Pattern[str], ...] = (
    re.compile(rf"^({_LEAN_IDENT_EXPR})\s*=\s*{_ZERO_LIT_EXPR}$"),
    re.compile(rf"^{_ZERO_LIT_EXPR}\s*=\s*({_LEAN_IDENT_EXPR})$"),
)


def _extract_single_trivial_tactic(body: str) -> str | None:
    s = body.strip()
    if re.match(r"^by\b", s):
        s = s[2:].strip()
    steps = [st.strip() for st in re.split(r"<;>|[;\n·.]", s) if st.strip()]
    if not steps:
        return None
    for st in steps[:-1]:
        if not re.match(r"^(?:intro|intros|rintro|subst)\b", st):
            return None
    last_tok = steps[-1].split()[0]
    return last_tok if last_tok in _TRIVIAL_CLOSING_TACTICS else None


def _extract_hyp_binders(sig_text: str) -> list[tuple[str, str, int]]:
    """Return ``(name, type, end_index)`` for each named binder in a Lean signature fragment.

    Handles explicit ``(h : P)``, implicit ``{h : P}``, instance ``[h : P]``, and
    forall-bound ``∀ h : P`` binders. ``end_index`` is the offset just past the binder, so
    callers can search the remainder of the signature for uses of the bound name.
    """
    out: list[tuple[str, str, int]] = []
    n = len(sig_text)
    i = 0
    ident_re = re.compile(r"[A-Za-z_][A-Za-z0-9_']*")
    closers = {"(": ")", "[": "]", "{": "}"}
    while i < n:
        if sig_text[i] in "([{":
            open_ch = sig_text[i]
            m = ident_re.match(sig_text, i + 1)
            if m:
                pos = m.end()
                while pos < n and sig_text[pos].isspace():
                    pos += 1
                if pos < n and sig_text[pos] == ":":
                    name = m.group(0)
                    j = pos + 1
                    while j < n and sig_text[j].isspace():
                        j += 1
                    depth = 1
                    k = j
                    while k < n:
                        c = sig_text[k]
                        if c == open_ch:
                            depth += 1
                        elif c == closers[open_ch]:
                            depth -= 1
                            if depth == 0:
                                break
                        k += 1
                    ty = sig_text[j:k].strip()
                    if name and ty:
                        out.append((name, ty, k + 1))
                    i = k + 1
                    continue
            i += 1
            continue
        if sig_text[i] == "∀":
            m = re.match(r"∀\s*[\(\{\[]?\s*([A-Za-z_][A-Za-z0-9_']*)\s*:\s*", sig_text[i:])
            if m:
                name = m.group(1)
                start = i + m.end()
                j = start
                depth = 0
                while j < n:
                    c = sig_text[j]
                    if c in "([{":
                        depth += 1
                    elif c in ")]}":
                        if depth == 0:
                            break
                        depth -= 1
                    elif depth == 0 and (c == "," or c == "→" or (c == "-" and j + 1 < n and sig_text[j + 1] == ">")):
                        break
                    j += 1
                ty = sig_text[start:j].strip()
                if name and ty:
                    out.append((name, ty, j))
                i = j if j > i else i + 1
                continue
            i += 1
            continue
        i += 1
    return out


def _extract_all_binder_names(sig_text: str) -> set[str]:
    """Return all identifier names bound in single/multi-name and forall binders before the return colon."""
    names: set[str] = {name for name, _ty, _end in _extract_hyp_binders(sig_text)}
    n = len(sig_text)
    i = 0
    closers = {"(": ")", "[": "]", "{": "}"}
    while i < n:
        ch = sig_text[i]
        if ch == ":":
            break  # top-level return-type separator reached
        if ch in "([{":
            open_ch = ch
            depth = 1
            k = i + 1
            while k < n and depth > 0:
                c = sig_text[k]
                if c == open_ch:
                    depth += 1
                elif c == closers[open_ch]:
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            inner = sig_text[i + 1 : k]
            # Find top-level ':' inside this binder group
            sub_depth = 0
            colon_pos = -1
            for j, c in enumerate(inner):
                if c in "([{":
                    sub_depth += 1
                elif c in ")]}":
                    sub_depth = max(0, sub_depth - 1)
                elif c == ":" and sub_depth == 0:
                    colon_pos = j
                    break
            if colon_pos > 0:
                for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_']*", inner[:colon_pos]):
                    names.add(tok)
            i = k + 1
            continue
        i += 1
    return names


def _is_hypothesis_restatement(body: str, binder_names: set[str]) -> bool:
    """True when proof body only returns/re-packages bound hypothesis identifiers without computation/lemmas."""
    s = body.strip()
    if not s or not binder_names or not _RESTATEMENT_CHARS_RE.fullmatch(s):
        return False
    tokens = re.findall(r"[A-Za-z0-9_.']+", s)
    if not tokens:
        return False
    used_binder = False
    for tok in tokens:
        if tok in _RESTATEMENT_HEADS:
            continue
        if tok in binder_names:
            used_binder = True
            continue
        if "." in tok:
            parts = tok.split(".")
            if parts[0] in binder_names and parts[1:] and all(p in _RESTATEMENT_PROJS for p in parts[1:]):
                used_binder = True
                continue
        return False
    return used_binder


def _strip_outer_parens(expr: str) -> str:
    s = expr.strip()
    while len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        depth = 0
        matched_end = -1
        for idx, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    matched_end = idx
                    break
        if matched_end == len(s) - 1:
            s = s[1:-1].strip()
        else:
            break
    return s


def _split_top_conjunctions(expr: str) -> list[str]:
    """Split a binder proposition on top-level conjunction operators (`∧` or `/\\`)."""
    parts: list[str] = []
    depth = 0
    i = 0
    start = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0:
            if ch == "∧":
                parts.append(_strip_outer_parens(expr[start:i]))
                start = i + 1
            elif expr[i : i + 2] == "/\\":
                parts.append(_strip_outer_parens(expr[start:i]))
                start = i + 2
                i += 1
        i += 1
    parts.append(_strip_outer_parens(expr[start:]))
    return [p for p in parts if p]


def _scan_vacuous_theorems(ch_clean: str) -> list[str]:
    """Detect direct self-inequalities and zero-vs-positivity contradictions inside each Challenge theorem's binders."""
    findings: list[str] = []
    seen: set[str] = set()
    decl_re = re.compile(r"\b(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_']*)")
    decls = list(decl_re.finditer(ch_clean))
    for idx, dm in enumerate(decls):
        thm_name = dm.group(1)
        next_decl = decls[idx + 1].start() if idx + 1 < len(decls) else len(ch_clean)
        span = ch_clean[dm.end() : next_decl]
        depth = 0
        assign_idx = -1
        i = 0
        while i < len(span):
            ch = span[i]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif depth == 0:
                if span[i : i + 2] == ":=" or _WHERE_BOUNDARY_RE.match(span, i):
                    assign_idx = i
                    break
            i += 1
        sig = span[:assign_idx] if assign_idx >= 0 else span
        nonzero_vars: set[str] = set()
        zero_vars: set[str] = set()
        for _bname, ty, _end in _extract_hyp_binders(sig):
            for atom in _split_top_conjunctions(ty):
                if _SELF_INEQ_RE.fullmatch(atom):
                    tag = f"vacuous_self_contradiction:{thm_name}"
                    if tag not in seen:
                        seen.add(tag)
                        findings.append(tag)
                for pat in _POS_ATOM_RES:
                    m_pos = pat.fullmatch(atom)
                    if m_pos:
                        nonzero_vars.add(m_pos.group(1))
                for pat in _ZERO_ATOM_RES:
                    m_zero = pat.fullmatch(atom)
                    if m_zero:
                        zero_vars.add(m_zero.group(1))
        if nonzero_vars & zero_vars:
            tag = f"vacuous_contradictory_hypotheses:{thm_name}"
            if tag not in seen:
                seen.add(tag)
                findings.append(tag)
    return findings


def _scan_trivial_proofs(sol_clean: str) -> list[str]:
    """Return single-tactic / hypothesis-restatement warnings for Solution.lean.

    There is deliberately no unused-hypothesis signal: a text scan cannot see that ``omega`` or ``linarith``
    consumed a premise, and every report of it was a false positive.
    """
    tactic_warnings: list[str] = []
    decl_re = re.compile(r"\b(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_']*)")
    decls = list(decl_re.finditer(sol_clean))
    end_marker_re = re.compile(
        r"\b(?:end|namespace)\s+[A-Za-z_][A-Za-z0-9_']*\b"
        r"|^(?:def|abbrev|private|protected|noncomputable|inductive|structure|class|instance|axiom|section)\b",
        re.MULTILINE,
    )
    for idx, dm in enumerate(decls):
        thm_name = dm.group(1)
        next_decl = decls[idx + 1].start() if idx + 1 < len(decls) else len(sol_clean)
        span = sol_clean[dm.end() : next_decl]
        # Find the theorem definition ':=' or 'where' at parenthesis depth 0
        depth = 0
        assign_idx = -1
        assign_len = 0
        i = 0
        while i < len(span):
            ch = span[i]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif depth == 0:
                if span[i : i + 2] == ":=":
                    assign_idx = i
                    assign_len = 2
                    break
                if _WHERE_BOUNDARY_RE.match(span, i):
                    assign_idx = i
                    assign_len = 5
                    break
            i += 1
        if assign_idx < 0:
            continue
        sig = span[:assign_idx]
        raw_body = span[assign_idx + assign_len :]
        end_m = end_marker_re.search(raw_body)
        body = (raw_body[: end_m.start()] if end_m else raw_body).strip()

        hyp_binders = _extract_hyp_binders(sig)
        hyp_names: list[str] = []
        for name, ty, _end in hyp_binders:
            if not name.startswith("_") and _PROP_TYPE_OP_RE.search(ty):
                hyp_names.append(name)

        closing_tactic = _extract_single_trivial_tactic(body)
        if closing_tactic and hyp_names:
            tactic_warnings.append(f"single_tactic_proof:{thm_name}:{closing_tactic}")
        else:
            all_binders = _extract_all_binder_names(sig)
            if _is_hypothesis_restatement(body, all_binders):
                tactic_warnings.append(f"hypothesis_restatement:{thm_name}")

    return tactic_warnings


def _norm_lean_sig(sig: str) -> str:
    s = sig.replace("forall ", "∀ ").replace("->", "→")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*:\s*", ": ", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    s = re.sub(r"\s*→\s*", " → ", s)
    return s


def _normalize_sig_for_hash(sig: str) -> str:
    """Canonical normalized theorem header string used to compute verify.json signature_sha256."""
    return _norm_lean_sig(sig)


def extract_theorem_signatures(stripped_src: str) -> dict[str, str]:
    """Map declared theorem/lemma short names to normalized type signatures."""
    out: dict[str, str] = {}
    for m in _THEOREM_HEADER_RE.finditer(stripped_src):
        out[m.group(1)] = _norm_lean_sig(m.group(2))
    return out


_NS_OPEN_RE = re.compile(rf"\bnamespace\s+({_LEAN_IDENT})")
_NS_END_RE = re.compile(rf"\bend\s+({_LEAN_IDENT})?")


def _split_lean_name(qual: str) -> list[str]:
    """Split a dotted Lean name into atoms, keeping dots inside «guillemet» atoms."""
    parts: list[str] = []
    buf = ""
    depth = False
    for ch in qual:
        if ch == "«":
            depth = True
            buf += ch
        elif ch == "»":
            depth = False
            buf += ch
        elif ch == "." and not depth:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    return parts


def _theorem_decl_list(stripped_src: str, *, include_prop_defs: bool = False) -> list[tuple[str, str]]:
    """Declared theorem/lemma ``(short_name, qualified_name)`` pairs in source order (nested namespaces supported)."""
    out: list[tuple[str, str]] = []
    stack: list[str] = []
    events: list[tuple[int, int, str]] = []
    for m in _NS_OPEN_RE.finditer(stripped_src):
        events.append((m.start(), 0, m.group(1)))
    for m in _NS_END_RE.finditer(stripped_src):
        events.append((m.start(), 1, m.group(1) or ""))
    for m in _THEOREM_DECL_RE.finditer(stripped_src):
        events.append((m.start(), 2, m.group(1)))
    if include_prop_defs:
        for m in _PROP_DEF_DECL_RE.finditer(stripped_src):
            events.append((m.start(), 2, m.group(1)))
    events.sort(key=lambda e: e[0])
    for _pos, kind, val in events:
        if kind == 0:  # namespace open
            stack.extend(seg for seg in _split_lean_name(val) if seg)
        elif kind == 1:  # end
            if val:
                for _ in [seg for seg in _split_lean_name(val) if seg]:
                    if stack:
                        stack.pop()
            elif stack:
                stack.pop()
        else:  # theorem/lemma
            out.append((val, ".".join(stack + [val]) if stack else val))
    return out


def _qualified_theorem_names(stripped_src: str) -> dict[str, str]:
    """Map theorem/lemma short names to their namespace-qualified names (last declaration wins; display only)."""
    return dict(_theorem_decl_list(stripped_src))


def _qualified_signatures(stripped_src: str) -> dict[str, str]:
    """Map qualified theorem names to normalized signatures (first declaration of a qualified name wins)."""
    sig_at = {m.start(): _norm_lean_sig(m.group(2)) for m in _THEOREM_HEADER_RE.finditer(stripped_src)}
    decl_at = [m.start() for m in _THEOREM_DECL_RE.finditer(stripped_src)]
    out: dict[str, str] = {}
    for pos, (_short, qual) in zip(decl_at, _theorem_decl_list(stripped_src)):
        if pos in sig_at:
            out.setdefault(qual, sig_at[pos])
    return out


def _solution_candidates(ch_qual: str) -> list[str]:
    """Solution names that may prove a Challenge declaration: swap the leading Challenge segment, or a `_proof` suffix."""
    parts = _split_lean_name(ch_qual)
    rest = parts[1:] if parts and parts[0] == "Challenge" else parts
    base = ".".join(["Solution"] + rest)
    cands = [base, base + "_proof"]
    if parts and parts[0] != "Challenge":  # un-namespaced fragments (static checks only)
        cands += [ch_qual, ch_qual + "_proof"]
    return cands


def resolve_theorem_pairs(ch_clean: str, sol_clean: str) -> tuple[bool, list[str], list[str], list[tuple[str, str]]]:
    """Match every theorem declared in Challenge.lean to its proof theorem in Solution.lean by qualified name.

    Returns ``(paired_ok, missing_errors, signature_warnings, pairs)`` where ``pairs`` holds
    ``(qualified_challenge_thm, qualified_solution_thm)`` tuples. Pairing uses the full name
    (``Challenge.X.y`` <-> ``Solution.X.y`` or ``Solution.X.y_proof``), never the short name, so two
    Challenge theorems that share a short name in different namespaces are checked separately, and a
    duplicated qualified name is an explicit error. A static signature difference is demoted to
    ``signature_warnings`` because the Lean kernel definitional-equality witness is authoritative (FMT-9).
    """
    ch_decls = _theorem_decl_list(ch_clean, include_prop_defs=True)
    if not ch_decls:
        return True, [], [], []
    sol_decls = _theorem_decl_list(sol_clean)
    sol_names = {q for _s, q in sol_decls}
    ch_sigs = _qualified_signatures(ch_clean)
    sol_sigs = _qualified_signatures(sol_clean)
    missing: list[str] = []
    sig_warnings: list[str] = []
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for _short, ch_qual in ch_decls:
        if ch_qual in seen:
            missing.append(f"duplicate qualified name {ch_qual} in Challenge.lean")
            continue
        seen.add(ch_qual)
        sol_qual = next((c for c in _solution_candidates(ch_qual) if c in sol_names), None)
        if sol_qual is None:
            missing.append(
                f"Challenge theorem '{ch_qual}' has no matching proof theorem in Solution.lean "
                f"(expected {_solution_candidates(ch_qual)[0]})"
            )
            continue
        ch_sig = ch_sigs.get(ch_qual)
        sol_sig = sol_sigs.get(sol_qual)
        if ch_sig is not None and sol_sig is not None and ch_sig != sol_sig:
            sig_warnings.append(
                f"theorem '{sol_qual}' signature differs from Challenge '{ch_qual}': Challenge '{ch_sig}' vs Solution '{sol_sig}'"
            )
        pairs.append((ch_qual, sol_qual))
    return len(missing) == 0, missing, sig_warnings, pairs


def check_statement_pairing(ch_clean: str, sol_clean: str) -> tuple[bool, list[str]]:
    """Verify that Solution.lean proves every theorem stated in Challenge.lean with a matching signature."""
    ok, errs, _sig_warns, _ = resolve_theorem_pairs(ch_clean, sol_clean)
    return ok, errs


def scan_lean_hazards(challenge_src: str, solution_src: str) -> dict[str, Any]:
    """Deterministically scan Challenge.lean and Solution.lean for escape hatches and vacuous statements."""
    ch_clean, ch_bal = _strip_with_state(challenge_src)
    sol_clean, sol_bal = _strip_with_state(solution_src)

    sol_hazards: list[str] = []
    ch_hazards: list[str] = []
    if not ch_bal:
        ch_hazards.append("unterminated_comment_or_string")
    if not sol_bal:
        sol_hazards.append("unterminated_comment_or_string")

    for label, pat in _SOLUTION_HAZARD_PATTERNS:
        if pat.search(sol_clean):
            sol_hazards.append(label)
    for label, pat in _CHALLENGE_HAZARD_PATTERNS:
        if pat.search(ch_clean):
            ch_hazards.append(label)

    vacuous: list[str] = []
    for label, pat in _VACUOUS_PATTERNS:
        if pat.search(ch_clean):
            vacuous.append(label)
    for vac_lbl in _scan_vacuous_theorems(ch_clean):
        if vac_lbl not in vacuous:
            vacuous.append(vac_lbl)

    sol_sorries = len(re.findall(r"\bsorry\b", sol_clean))
    ch_sorries = len(re.findall(r"\bsorry\b", ch_clean))
    ch_theorems = list(dict.fromkeys(_THEOREM_DECL_RE.findall(ch_clean) + _PROP_DEF_DECL_RE.findall(ch_clean)))
    sol_theorems = _THEOREM_DECL_RE.findall(sol_clean)

    # P-07: If Challenge.lean uses `sorry` on a theorem, Solution.lean may never reference `Challenge.<thm>`
    if ch_sorries > 0:
        for thm in ch_theorems:
            if re.search(rf"\bChallenge\.{re.escape(thm)}\b", sol_clean):
                sol_hazards.append(f"references_challenge_sorry:{thm}")

    all_theorems = list(dict.fromkeys(ch_theorems + sol_theorems))
    tactic_warnings = _scan_trivial_proofs(sol_clean)
    clean = not sol_hazards and not ch_hazards and not vacuous
    return {
        "theorem_names": all_theorems,
        "challenge_theorems": ch_theorems,
        "solution_theorems": sol_theorems,
        "sorries": sol_sorries,
        "challenge_sorries": ch_sorries,
        "solution_hazards": sol_hazards,
        "challenge_hazards": ch_hazards,
        "vacuous_or_trivial": vacuous,
        "trivial_proof_warnings": tactic_warnings,
        "clean": clean,
    }


_TOML_HAZARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("debug_option", re.compile(r"\bdebug\.")),
    ("skipKernelTC", re.compile(r"\bskipKernelTC\b")),
    ("moreLeanArgs", re.compile(r"\bmoreLeanArgs\b")),
    ("weakLeanArgs", re.compile(r"\bweakLeanArgs\b")),
    ("leanOptions_debug", re.compile(r"\bleanOptions\s*=[^\n]*\bdebug\b")),
    ("leanOptions_debug", re.compile(r"^\s*\[leanOptions\](?:(?!^\[)[\s\S])*?\bdebug\b", re.MULTILINE)),
)

_LAKEFILE_LEAN_ARG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("debug_option", re.compile(r"\bdebug\.")),
    ("skipKernelTC", re.compile(r"\bskipKernelTC\b")),
    ("moreLeanArgs", re.compile(r"\bmoreLeanArgs\b")),
    ("weakLeanArgs", re.compile(r"\bweakLeanArgs\b")),
    ("leanOptions_debug", re.compile(r"\bleanOptions\b[^\n]*\bdebug\b")),
    ("leanOptions_debug", re.compile(r"\bleanOptions\s*:=\s*#\[[^\]]*\bdebug\b", re.DOTALL)),
)

_LAKEFILE_LEAN_IO_RE = re.compile(r"\b(?:IO|System\.Process|Process\.spawn)\b")


def _strip_toml_comments(source: str) -> str:
    """Blank TOML ``# ...`` comments outside quoted strings."""
    out: list[str] = []
    i = 0
    n = len(source)
    quote: str | None = None
    while i < n:
        ch = source[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
        elif ch == "#":
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _is_within_dir(path: Path, root_resolved: Path) -> bool:
    try:
        path.resolve().relative_to(root_resolved)
        return True
    except (ValueError, RuntimeError, OSError):
        return False


def _classify_symlink(path: Path, root_resolved: Path) -> str:
    """Return a deterministic hazard label for any symlink entry."""
    if not _is_within_dir(path, root_resolved):
        return "symlink_escape"
    if not path.exists():
        return "dangling_symlink"
    return "symlink"


def scan_project_hazards(proj: Path) -> dict[str, Any]:
    """Scan Challenge.lean, Solution.lean, all auxiliary *.lean files, and lakefile.{toml,lean}."""
    proj = Path(proj)
    proj_resolved = proj.resolve()
    ch_path = proj / "Challenge.lean"
    sol_path = proj / "Solution.lean"
    ch_confined = not ch_path.is_symlink() and _is_within_dir(ch_path, proj_resolved)
    sol_confined = not sol_path.is_symlink() and _is_within_dir(sol_path, proj_resolved)
    ch_src = ch_path.read_text(encoding="utf-8", errors="replace") if (ch_confined and ch_path.is_file()) else ""
    sol_src = sol_path.read_text(encoding="utf-8", errors="replace") if (sol_confined and sol_path.is_file()) else ""
    result = scan_lean_hazards(ch_src, sol_src)
    if not ch_confined:
        result["challenge_hazards"].append(_classify_symlink(ch_path, proj_resolved))
    if not sol_confined:
        result["solution_hazards"].append(_classify_symlink(sol_path, proj_resolved))

    aux_hazards: list[str] = []
    if not proj.is_symlink() and proj.is_dir():
        for dirpath_str, dirnames, filenames in os.walk(proj, followlinks=False):
            dirpath = Path(dirpath_str)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname == ".lake":
                    continue
                sub = dirpath / dname
                rel_dir = sub.relative_to(proj).as_posix()
                if sub.is_symlink() or not _is_within_dir(sub, proj_resolved):
                    tag = (
                        f"{rel_dir}:symlink_dir"
                        if (sub.is_symlink() and _is_within_dir(sub, proj_resolved))
                        else f"{rel_dir}:symlink_escape"
                    )
                    aux_hazards.append(tag)
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                fp = dirpath / fname
                rel_posix = fp.relative_to(proj).as_posix()
                if fp.name.startswith("_Heurisma"):
                    continue
                if rel_posix in ("Challenge.lean", "Solution.lean", "lakefile.lean", "lakefile.toml"):
                    continue
                if fp.is_symlink() or not _is_within_dir(fp, proj_resolved):
                    aux_hazards.append(f"{rel_posix}:{_classify_symlink(fp, proj_resolved)}")
                    continue
                if fp.suffix != ".lean" or not fp.is_file():
                    continue
                aux_src = fp.read_text(encoding="utf-8", errors="replace")
                aux_clean, aux_bal = _strip_with_state(aux_src)
                if not aux_bal:
                    aux_hazards.append(f"{rel_posix}:unterminated_comment_or_string")
                for label, pat in _SOLUTION_HAZARD_PATTERNS:
                    if pat.search(aux_clean):
                        aux_hazards.append(f"{rel_posix}:{label}")

    lakefile_hazards: list[str] = []
    toml_path = proj / "lakefile.toml"
    if toml_path.is_symlink() or not _is_within_dir(toml_path, proj_resolved):
        lakefile_hazards.append(f"lakefile.toml:{_classify_symlink(toml_path, proj_resolved)}")
    elif toml_path.is_file():
        toml_clean = _strip_toml_comments(toml_path.read_text(encoding="utf-8", errors="replace"))
        for label, pat in _TOML_HAZARD_PATTERNS:
            if pat.search(toml_clean):
                tag = f"lakefile.toml:{label}"
                if tag not in lakefile_hazards:
                    lakefile_hazards.append(tag)

    llean_path = proj / "lakefile.lean"
    if llean_path.is_symlink() or not _is_within_dir(llean_path, proj_resolved):
        lakefile_hazards.append(f"lakefile.lean:{_classify_symlink(llean_path, proj_resolved)}")
    elif llean_path.is_file():
        llean_src = llean_path.read_text(encoding="utf-8", errors="replace")
        llean_nocomment, llean_bal = _strip_with_state(llean_src, strip_strings=False)
        llean_code, _ = _strip_with_state(llean_src, strip_strings=True)
        if not llean_bal:
            lakefile_hazards.append("lakefile.lean:unterminated_comment_or_string")
        for label, pat in _LAKEFILE_LEAN_ARG_PATTERNS:
            if pat.search(llean_nocomment):
                tag = f"lakefile.lean:{label}"
                if tag not in lakefile_hazards:
                    lakefile_hazards.append(tag)
        for label, pat in _SOLUTION_HAZARD_PATTERNS:
            if pat.search(llean_code):
                tag = f"lakefile.lean:{label}"
                if tag not in lakefile_hazards:
                    lakefile_hazards.append(tag)
        if _LAKEFILE_LEAN_IO_RE.search(llean_code):
            lakefile_hazards.append("lakefile.lean:lakefile_io")

    result["aux_hazards"] = aux_hazards
    result["lakefile_hazards"] = lakefile_hazards
    result["clean"] = bool(
        not result["solution_hazards"]
        and not result["challenge_hazards"]
        and not result["vacuous_or_trivial"]
        and not aux_hazards
        and not lakefile_hazards
    )
    return result


def _sanitize_lean_fragment(text: str, field: str) -> str:
    """Refuse ``-/`` (closes a block comment) and ``--`` (starts a line comment) in interpolated text.

    These sequences, if interpolated into a generated Lean artifact, can close a block comment
    or comment out the rest of a line and inject arbitrary Lean (FMT-10). Newlines are also
    refused so a single-line scaffold cannot be split into injected declarations.
    """
    s = str(text)
    if "-/" in s or "--" in s or "\n" in s or "\r" in s:
        raise FormalError(f"{field} contains a forbidden `-/`, `--`, or newline sequence; refusing to scaffold.")
    return s


def init_project(
    appendix: Path,
    slug: str,
    *,
    theorem_name: str = "main_claim",
    statement: str = "(n : Nat) : n + 0 = n",
    from_conjecture: str | None = None,
    toolchain: str = DEFAULT_TOOLCHAIN,
    mathlib: bool = False,
) -> Path:
    """Create appendix/formal/<slug>/ in the anthropics/formal-math Challenge/Solution layout."""
    clean_slug = _validate_slug(slug)
    if not _IDENT_RE.fullmatch(theorem_name):
        raise FormalError(f"Invalid Lean theorem identifier {theorem_name!r}.")

    appendix = Path(appendix)
    proj = appendix / "formal" / clean_slug
    proj.mkdir(parents=True, exist_ok=True)

    conj_comment = ""
    if from_conjecture is not None:
        conj_file = appendix / CONJECTURES_JSON
        if not conj_file.is_file():
            raise FormalError(f"Cannot bridge --from-conjecture={from_conjecture!r}: {conj_file} not found.")
        try:
            conj_data = json.loads(conj_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FormalError(f"Unreadable {conj_file}: {exc}") from exc
        cands = conj_data.get("candidates") if isinstance(conj_data, dict) else []
        chosen = None
        if isinstance(cands, list) and cands:
            chosen = (
                cands[0]
                if from_conjecture == "top"
                else next((c for c in cands if isinstance(c, dict) and c.get("id") == from_conjecture), None)
            )
        if not isinstance(chosen, dict):
            raise FormalError(f"Conjecture {from_conjecture!r} not found in {conj_file}.")
        expr = _sanitize_lean_fragment(chosen.get("expr") or "", "conjecture expr")
        cid = _sanitize_lean_fragment(chosen.get("id") or "", "conjecture id")
        exps = json.dumps(chosen.get("exponents") or {}, sort_keys=True)
        conj_comment = (
            f"/- Bridged from appendix/conjectures.json candidate {cid}\n"
            f"   Conjectured law: {expr}\n"
            f"   Exponents: {exps}\n"
            f"   State the deductive theorem under explicit domain hypotheses in Challenge.{theorem_name},\n"
            f"   then prove the identical statement without `sorry` in Solution.{theorem_name}.\n"
            f"-/\n\n"
        )

    (proj / "lean-toolchain").write_text(toolchain.strip() + "\n", encoding="utf-8")
    mathlib_block = (
        '\n[[require]]\nname = "mathlib"\ngit = "https://github.com/leanprover-community/mathlib4.git"\n'
        if mathlib
        else ""
    )
    lakefile = (
        f'name = "{clean_slug}"\n'
        'defaultTargets = ["Challenge", "Solution"]\n\n'
        "[[lean_lib]]\n"
        'name = "Challenge"\n\n'
        "[[lean_lib]]\n"
        f'name = "Solution"\n{mathlib_block}'
    )
    (proj / "lakefile.toml").write_text(lakefile, encoding="utf-8")

    sig = _sanitize_lean_fragment(statement.strip(), "statement")
    if not sig.startswith(("(", "{", "[", ":")):
        sig = f": {sig}"

    challenge_lean = (
        f"{conj_comment}"
        "-- Target theorem statement (`sorry` is permitted ONLY here in Challenge.lean as the open problem stub)\n"
        "namespace Challenge\n\n"
        f"theorem {theorem_name} {sig} := by sorry\n\n"
        "end Challenge\n"
    )
    default_proof = "Nat.add_zero n" if sig == "(n : Nat) : n + 0 = n" else "by rfl"
    solution_lean = (
        "import Challenge\n\n"
        "-- Machine-checked proof (`0` `sorry`, standard axioms only; verified for type equality against Challenge)\n"
        "namespace Solution\n\n"
        f"theorem {theorem_name} {sig} :=\n"
        f"  {default_proof}\n\n"
        "end Solution\n"
    )
    readme_md = (
        f"# Formal Verification Workspace: `{clean_slug}`\n\n"
        "Layout modeled on `anthropics/formal-math`:\n"
        "- `Challenge.lean`: formal target statement (`namespace Challenge`; `sorry` permitted only as problem placeholder).\n"
        "- `Solution.lean`: machine-checked proof (`namespace Solution`; `0` `sorry`, standard axioms only, kernel-checked to inhabit `Challenge`'s exact theorem type).\n"
        f"- Toolchain: `{toolchain.strip()}` ({'with Mathlib dependency' if mathlib else 'standalone Core/Std; pass --mathlib when Mathlib4 is required'}).\n"
        f"- Verify locally: `python3 -B <skill-dir>/scripts/formal_math.py check {clean_slug}`\n"
    )
    (proj / "Challenge.lean").write_text(challenge_lean, encoding="utf-8")
    (proj / "Solution.lean").write_text(solution_lean, encoding="utf-8")
    (proj / "README.md").write_text(readme_md, encoding="utf-8")
    return proj


_REPLAY_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.']*$")
_THM_AXIOMS_LINE_RE = re.compile(r"^HEURISMA_THM_AXIOMS\s+(.+?)\s+(\S+)\s*$")
VACUITY_HEARTBEATS = 20000  # bounded search per statement (Lean's default limit is 200000)
TRIVIAL_HEARTBEATS = 10000
_REPLAY_MARKER_KEYS = {
    "HEURISMA_CH_DECL": "decls",
    "HEURISMA_CH_SORRY": "sorry_decls",
    "HEURISMA_PAIR": "pairs",
    "HEURISMA_CH_UNPROVED": "unproved",
    "HEURISMA_VACUOUS": "vacuous",
    "HEURISMA_TRIVIAL_STMT": "trivial_statements",
}


def _replay_name_lit(qual: str) -> str:
    """Render a dotted Lean name as a Lean expression ``nameOf ["A", "b c"]`` safe to embed in the replay script."""
    if qual.count("«") != qual.count("»"):
        raise FormalError(f"Unsafe Lean name in replay pair: {qual!r}")
    atoms: list[str] = []
    for part in _split_lean_name(qual):
        atom = part[1:-1] if part.startswith("«") and part.endswith("»") else part
        if not atom or "«" in atom or "»" in atom or '"' in atom or "\\" in atom or not atom.isprintable():
            raise FormalError(f"Unsafe Lean name in replay pair: {qual!r}")
        atoms.append(atom)
    return "nameOf [" + ", ".join(f'"{a}"' for a in atoms) + "]"


def _parse_replay_markers(stdout: str) -> dict[str, list[Any]]:
    """Collect tab-separated HEURISMA_* audit lines the replay script prints from the compiled environment."""
    out: dict[str, list[Any]] = {key: [] for key in _REPLAY_MARKER_KEYS.values()}
    for line in stdout.splitlines():
        fields = line.rstrip("\r").split("\t")
        key = _REPLAY_MARKER_KEYS.get(fields[0])
        if key is None:
            continue
        if key in ("decls", "pairs") and len(fields) == 3:
            out[key].append((fields[1], fields[2]))
        elif key in ("sorry_decls", "unproved", "vacuous", "trivial_statements") and len(fields) == 2:
            if fields[1]:
                out[key].append(fields[1])
    return out


def _strip_guillemets(name: str) -> str:
    return name.replace("«", "").replace("»", "")
_REPLAY_UNAVAILABLE_RE = re.compile(
    r"(?:Lean\.Replay.*(?:does not exist|not found|unknown|bad import)"
    r"|(?:unknown|bad import|file not found|does not exist).*Lean\.Replay"
    r"|unknown (?:identifier|constant) '?(?:Lean\.)?Environment\.replay'?)",
    re.IGNORECASE | re.DOTALL,
)


def _collect_local_lean_modules(proj: Path) -> list[str]:
    """Collect dotted Lean module names for all non-lakefile *.lean files under proj."""
    modules: list[str] = ["Challenge", "Solution"]
    if not proj.is_dir():
        return modules
    for dirpath_str, dirnames, filenames in os.walk(proj, followlinks=False):
        dirpath = Path(dirpath_str)
        dirnames[:] = sorted(d for d in dirnames if d != ".lake" and not (dirpath / d).is_symlink())
        for fname in sorted(filenames):
            fp = dirpath / fname
            if fp.is_symlink() or fp.suffix != ".lean" or fname.startswith("_Heurisma"):
                continue
            rel = fp.relative_to(proj)
            if rel.as_posix() == "lakefile.lean":
                continue
            mod_name = ".".join(rel.with_suffix("").parts)
            if _REPLAY_IDENT_RE.fullmatch(mod_name) and mod_name not in modules:
                modules.append(mod_name)
    return modules


def _build_replay_script(thm_pairs: list[tuple[str, str]], local_modules: list[str] | None = None) -> str:
    """Build an isolated Lean 4 replay script that replays only local modules against trusted base imports.

    Besides re-checking the expected ``thm_pairs`` (from the source text), the script audits the compiled
    environment itself: every constant of a local non-Solution module that depends on ``sorryAx`` must be a
    proposition proved by ``Solution.<same path>`` (or ``..._proof``; a ``private`` name pairs by its user
    name). Internal names are never exempt: a sorry body is discarded, so "used by a paired root" proves
    nothing (a ``private def helper : False := sorry`` used inside one would otherwise slip). Anything else is printed as
    ``HEURISMA_CH_UNPROVED`` and the script fails, so a hidden or mis-parsed Challenge statement can never be
    left unproved while the project reports ``kernel-verified``.
    """
    pair_items = [f"({_replay_name_lit(ch_qual)}, {_replay_name_lit(sol_qual)})" for ch_qual, sol_qual in thm_pairs]
    pairs_lit = ", ".join(pair_items)

    mod_list: list[str] = ["Challenge", "Solution"]
    for mod in local_modules or []:
        if not _REPLAY_IDENT_RE.fullmatch(mod):
            raise FormalError(f"Unsafe module identifier in replay list: {mod!r}")
        if mod not in mod_list:
            mod_list.append(mod)
    local_mods_lit = ", ".join(f'parseDottedName "{m}"' for m in mod_list)

    lines = [
        "import Lean",
        "import Lean.Replay",
        "",
        "open Lean",
        "",
        "private def parseDottedName (s : String) : Name :=",
        '  (s.splitOn ".").foldl (fun acc seg => if seg.isEmpty then acc else Name.str acc seg) Name.anonymous',
        "",
        "private def nameOf (segs : List String) : Name :=",
        "  segs.foldl Name.str Name.anonymous",
        "",
        "private def toSolutionName (c : Name) : Name :=",
        "  let comps := c.components",
        "  let rest := match comps with",
        "    | hd :: tl => if hd == `Challenge then tl else comps",
        "    | [] => []",
        "  rest.foldl Name.append `Solution",
        "",
        "private def kindOf : ConstantInfo → String",
        '  | .thmInfo _ => "theorem"',
        '  | .defnInfo _ => "def"',
        '  | .axiomInfo _ => "axiom"',
        '  | .opaqueInfo _ => "opaque"',
        '  | .inductInfo _ => "inductive"',
        '  | .ctorInfo _ => "constructor"',
        '  | .recInfo _ => "recursor"',
        '  | .quotInfo _ => "quot"',
        "",
        "/-- The statement's own binders are contradictory: `omega` closes `hyps → False` (bounded heartbeats).",
        "    Only binders written in the statement count: the conclusion is never unfolded (`a ≠ b`, `¬ P` and a",
        "    Prop-valued `def` stay conclusions), and a statement whose conclusion is `False` asserts the contradiction. -/",
        "private def vacuousHyps (ty : Expr) : MetaM Bool :=",
        "  Lean.Meta.forallTelescope ty fun xs body => do",
        "    if body.consumeMData.isConstOf ``False then",
        "      return false",
        "    let mut hyps : List Expr := []",
        "    for x in xs do",
        "      if ← Lean.Meta.isProp (← Lean.Meta.inferType x) then",
        "        hyps := hyps ++ [x]",
        "    if hyps.isEmpty then",
        "      return false",
        "    let g ← Lean.Meta.mkFreshExprMVar (mkConst ``False)",
        "    try",
        "      Lean.Elab.Tactic.Omega.omega hyps g.mvarId!",
        "      return true",
        "    catch _ =>",
        "      return false",
        "",
        "/-- Semantic trivial-statement probe: statement closes automatically via `intros; subst_vars; (first | rfl | omega | simp)`.",
        "    Never fails or aborts replay; returns `false` on non-Prop types or any tactic/heartbeat error. -/",
        "private def trivialStmt (ty : Expr) : MetaM Bool := do",
        "  try",
        "    let isP ← Lean.Meta.isProp ty",
        "    if !isP then",
        "      return false",
        "    let g ← Lean.Meta.mkFreshExprMVar ty",
        "    let (goals, _) ← Lean.Elab.Term.TermElabM.run",
        "      (Lean.Elab.Tactic.run g.mvarId! <| Lean.Elab.Tactic.withoutRecover do",
        "        let stxIntros ← `(tactic| intros)",
        "        Lean.Elab.Tactic.evalTactic stxIntros",
        "        let stxSubst ← `(tactic| subst_vars)",
        "        Lean.Elab.Tactic.evalTactic stxSubst",
        "        let rem ← Lean.Elab.Tactic.getUnsolvedGoals",
        "        if !rem.isEmpty then",
        "          let stxClose ← `(tactic| first | rfl | omega | simp)",
        "          Lean.Elab.Tactic.evalTactic stxClose)",
        "      { errToSorry := false } {}",
        "    return goals.isEmpty",
        "  catch _ =>",
        "    return false",
        "",
        "private def isLocalModule (localModNames : List Name) (buildPrefix : String) (modName : Name) : IO Bool := do",
        "  if localModNames.contains modName then",
        "    return true",
        "  try",
        "    let oleanPath ← findOLean modName",
        "    let realPath ← IO.FS.realPath oleanPath",
        "    return realPath.toString.startsWith buildPrefix",
        "  catch _ =>",
        "    return false",
        "",
        "private def checkTypeCompat (env : Environment) (chName solName : Name) : IO Unit := do",
        "  let some chInfo := env.find? chName",
        '    | throw <| IO.userError s!"HEURISMA_REPLAY_ERR: missing Challenge declaration {chName}"',
        "  let some solInfo := env.find? solName",
        '    | throw <| IO.userError s!"HEURISMA_REPLAY_ERR: missing Solution declaration {solName}"',
        "  match solInfo with",
        "  | .thmInfo _ => pure ()",
        "  | .defnInfo d =>",
        "    match d.safety with",
        "    | DefinitionSafety.safe => pure ()",
        '    | _ => throw <| IO.userError s!"HEURISMA_REPLAY_ERR: unsafe or partial declaration {solName}"',
        '  | _ => throw <| IO.userError s!"HEURISMA_REPLAY_ERR: non-proof declaration {solName}"',
        "  if chInfo.levelParams.length != solInfo.levelParams.length then",
        '    throw <| IO.userError s!"HEURISMA_REPLAY_ERR: universe parameter arity mismatch for {chName} vs {solName}"',
        "  let chLvls := chInfo.levelParams.map Level.param",
        "  let solType := solInfo.instantiateTypeLevelParams chLvls",
        "  match Kernel.isDefEq env {} chInfo.type solType with",
        "  | .ok true => pure ()",
        "  | .ok false =>",
        '    throw <| IO.userError s!"HEURISMA_REPLAY_ERR: type mismatch between {chName} and {solName}"',
        "  | .error _ =>",
        '    throw <| IO.userError s!"HEURISMA_REPLAY_ERR: kernel error checking type equality for {chName} and {solName}"',
        "",
        "def main : IO Unit := do",
        "  initSearchPath (← findSysroot)",
        "  let cwdReal ← IO.FS.realPath (← IO.currentDir)",
        '  let buildPrefix := (cwdReal / ".lake" / "build").toString',
        f"  let localModNames : List Name := [{local_mods_lit}]",
        "  let imports : Array Import := #[{ module := `Challenge }, { module := `Solution }]",
        "  let loadedEnv ← Lean.importModules imports {} 0 false",
        "  let mut localConsts : Std.HashMap Name ConstantInfo := {}",
        "  let mut challengeSide : Array Name := #[]",
        "  let mut baseImports : Array Import := #[]",
        "  for modName in loadedEnv.header.moduleNames, modData in loadedEnv.header.moduleData do",
        "    let isLocal ← isLocalModule localModNames buildPrefix modName",
        "    if isLocal then",
        "      for cName in modData.constNames, cInfo in modData.constants do",
        "        localConsts := localConsts.insert cName cInfo",
        "        if modName != `Solution then",
        "          challengeSide := challengeSide.push cName",
        "    else",
        "      baseImports := baseImports.push { module := modName }",
        "  if localConsts.isEmpty then",
        '    throw <| IO.userError "HEURISMA_REPLAY_ERR: no local declarations found to replay"',
        "  let baseEnv ←",
        "    if baseImports.isEmpty then",
        "      mkEmptyEnvironment 0",
        "    else",
        "      Lean.importModules baseImports {} 0 false",
        "  let replayedEnv ← Lean.Environment.replay localConsts baseEnv",
        '  let coreCtx : Lean.Core.Context := { fileName := "<heurisma-replay>", fileMap := default, options := {} }',
        "  let coreState : Lean.Core.State := { env := replayedEnv }",
        f"  let expected : List (Name × Name) := [{pairs_lit}]",
        "  let mut userToConst : Std.HashMap Name Name := {}",
        "  for c in challengeSide do",
        "    userToConst := userToConst.insert ((privateToUserName? c).getD c) c",
        "  let mut pairs : Array (Name × Name) := #[]",
        "  for (chUser, solName) in expected do",
        "    let p := (userToConst.getD chUser chUser, solName)",
        "    if !pairs.contains p then",
        "      pairs := pairs.push p",
        "  let mut unproved : Array Name := #[]",
        "  for c in challengeSide do",
        "    let some info := replayedEnv.find? c | continue",
        "    let user := (privateToUserName? c).getD c",
        "    if !user.isInternal then",
        '      IO.println s!"HEURISMA_CH_DECL\t{user}\t{kindOf info}"',
        "    let (chAx, _) ← Lean.Core.CoreM.toIO (Lean.collectAxioms c) coreCtx coreState",
        "    if chAx.contains ``sorryAx then",
        '      IO.println s!"HEURISMA_CH_SORRY\t{user}"',
        "      let (isP, _) ← Lean.Core.CoreM.toIO ((Lean.Meta.isProp info.type).run' {} {}) coreCtx coreState",
        "      let s1 := toSolutionName user",
        '      let s2 := s1.appendAfter "_proof"',
        "      if !isP || user.isInternal then",
        "        unproved := unproved.push user",
        "      else if pairs.any (·.1 == c) then",
        "        pure ()",
        "      else if replayedEnv.contains s1 then",
        "        if !pairs.contains (c, s1) then",
        "          pairs := pairs.push (c, s1)",
        "      else if replayedEnv.contains s2 then",
        "        if !pairs.contains (c, s2) then",
        "          pairs := pairs.push (c, s2)",
        "      else",
        "        unproved := unproved.push user",
        "  if !unproved.isEmpty then",
        "    for u in unproved do",
        '      IO.println s!"HEURISMA_CH_UNPROVED\t{u}"',
        '    throw <| IO.userError s!"HEURISMA_REPLAY_ERR: unproved Challenge declaration(s): {unproved.toList}"',
        f'  let vacCtx : Lean.Core.Context := {{ fileName := "<heurisma-vacuity>", fileMap := default, options := {{}}, maxHeartbeats := {VACUITY_HEARTBEATS} * 1000 }}',
        "  let mut vacuous : Array Name := #[]",
        "  for (chName, _) in pairs do",
        "    if let some chInfo := replayedEnv.find? chName then",
        "      let r ← try",
        "          let (v, _) ← Lean.Core.CoreM.toIO ((vacuousHyps chInfo.type).run' {} {}) vacCtx coreState",
        "          pure v",
        "        catch _ => pure false",
        "      if r then",
        "        let user := (privateToUserName? chName).getD chName",
        '        IO.println s!"HEURISMA_VACUOUS\t{user}"',
        "        vacuous := vacuous.push user",
        "  if !vacuous.isEmpty then",
        '    throw <| IO.userError s!"HEURISMA_REPLAY_ERR: vacuous hypotheses in {vacuous.toList}"',
        "  for (chName, solName) in pairs do",
        "    checkTypeCompat replayedEnv chName solName",
        "    let chUser := (privateToUserName? chName).getD chName",
        '    IO.println s!"HEURISMA_PAIR\t{chUser}\t{solName}"',
        "    let (axArr, _) ← Lean.Core.CoreM.toIO (Lean.collectAxioms solName) coreCtx coreState",
        "    let axStrs := axArr.toList.map (fun n => n.toString)",
        '    let axJoined := if axStrs.isEmpty then "NONE" else String.intercalate "," axStrs',
        '    IO.println s!"HEURISMA_THM_AXIOMS\t{solName}\t{axJoined}"',
        "    if let some chInfo := replayedEnv.find? chName then",
        "      let trivHb ← IO.getNumHeartbeats",
        f'      let trivCtx : Lean.Core.Context := {{ fileName := "<heurisma-trivial>", fileMap := default, options := {{}}, initHeartbeats := trivHb, maxHeartbeats := {TRIVIAL_HEARTBEATS} * 1000 }}',
        "      let isTriv ← try",
        "          let (t, _) ← Lean.Core.CoreM.toIO ((trivialStmt chInfo.type).run' {} {}) trivCtx coreState",
        "          pure t",
        "        catch _ => pure false",
        "      if isTriv then",
        '        IO.println s!"HEURISMA_TRIVIAL_STMT\t{chUser}"',
        '  IO.println "HEURISMA_REPLAY_OK"',
    ]
    return "\n".join(lines) + "\n"


def _run_independent_kernel_replay(
    work_proj: Path,
    *,
    lake_bin: Path,
    lean_bin: Path | None,
    thm_pairs: list[tuple[str, str]],
    sandbox: list[str],
    run_env: Mapping[str, str],
    timeout: int,
) -> dict[str, Any]:
    """Replay Challenge/Solution .olean modules in a clean kernel environment without running user macros/initializers."""
    replay_file = work_proj / "_HeurismaKernelReplay.lean"
    local_modules = _collect_local_lean_modules(work_proj)
    replay_file.write_text(_build_replay_script(thm_pairs, local_modules=local_modules), encoding="utf-8")
    try:
        lean_arg = str(lean_bin) if lean_bin is not None else "lean"
        cmd = sandbox + [str(lake_bin), "env", lean_arg, "--run", str(replay_file.name)]
        proc = subprocess.run(
            cmd,
            cwd=work_proj,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=min(timeout, 120),
            env=dict(run_env),
            check=False,
        )
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "failed_kernel_replay",
            "axioms_used": [],
            "thm_axioms": {},
            "trivial_statements": [],
            "diagnostics": f"kernel replay subprocess failed: {exc}",
        }
    finally:
        replay_file.unlink(missing_ok=True)

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    combined_out = (stdout + "\n" + stderr).strip()

    if proc.returncode != 0 and "HEURISMA_REPLAY_OK" not in stdout and _REPLAY_UNAVAILABLE_RE.search(combined_out):
        return {
            "status": "unverified_replay_unavailable",
            "axioms_used": [],
            "thm_axioms": {},
            "trivial_statements": [],
            "diagnostics": combined_out[-400:],
        }

    replay_ok = False
    thm_axioms: dict[str, list[str]] = {}
    for line in stdout.splitlines():
        sline = line.strip()
        if sline == "HEURISMA_REPLAY_OK":
            replay_ok = True
            continue
        m_ax = _THM_AXIOMS_LINE_RE.match(sline)
        if m_ax:
            sol_q = m_ax.group(1)
            raw_ax = m_ax.group(2)
            parsed = [] if raw_ax == "NONE" else [t.strip() for t in raw_ax.split(",") if t.strip()]
            existing = thm_axioms.setdefault(sol_q, [])
            for ax in parsed:
                if ax not in existing:
                    existing.append(ax)

    markers = _parse_replay_markers(stdout)
    trivial_statements = list(dict.fromkeys(str(n) for n in markers.get("trivial_statements") or [] if n))
    accounted = {_strip_guillemets(k) for k in thm_axioms}
    expected_sols = [sol_q for _, sol_q in thm_pairs]
    all_accounted = bool(expected_sols) and all(_strip_guillemets(sq) in accounted for sq in expected_sols)
    if markers["vacuous"]:
        return {
            "status": "failed_vacuous_hypotheses",
            "axioms_used": [],
            "thm_axioms": thm_axioms,
            "markers": markers,
            "trivial_statements": trivial_statements,
            "diagnostics": "; ".join(
                f"vacuous hypotheses in {n}: omega derives False from its premises" for n in markers["vacuous"]
            ),
        }
    if markers["unproved"]:
        return {
            "status": "failed_kernel_replay",
            "axioms_used": [],
            "thm_axioms": thm_axioms,
            "markers": markers,
            "trivial_statements": trivial_statements,
            "diagnostics": "; ".join(f"unproved Challenge declaration {n}" for n in markers["unproved"]),
        }
    if proc.returncode != 0 or not replay_ok or not all_accounted:
        return {
            "status": "failed_kernel_replay",
            "axioms_used": [],
            "thm_axioms": thm_axioms,
            "markers": markers,
            "trivial_statements": trivial_statements,
            "diagnostics": combined_out[-400:],
        }

    axioms_used: list[str] = []
    for axs in thm_axioms.values():
        for ax in axs:
            if ax not in axioms_used:
                axioms_used.append(ax)
    return {
        "status": "ok",
        "axioms_used": axioms_used,
        "thm_axioms": thm_axioms,
        "markers": markers,
        "trivial_statements": trivial_statements,
        "diagnostics": "",
    }


def _run_comparator(
    work_proj: Path,
    *,
    comp_bin: Path,
    theorem_names: list[str],
    sandbox: list[str],
    run_env: Mapping[str, str],
    timeout: int,
) -> tuple[str, str, str]:
    _write_comparator_config(work_proj, theorem_names)
    try:
        c_cmd = sandbox + [str(comp_bin), str(work_proj / "comparator.json")]
        c_proc = subprocess.run(
            c_cmd,
            cwd=work_proj,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=min(timeout, 120),
            env=dict(run_env),
            check=False,
        )
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        return "failed_comparator", "comparator", f"comparator subprocess failed: {exc}"
    if c_proc.returncode == 0:
        return "comparator-verified", "comparator", ""
    diag = (c_proc.stderr or c_proc.stdout or "").strip()[-400:]
    return "failed_comparator", "comparator", diag


def _upsert_formal_proofs_csv(csv_path: Path, row: dict[str, str]) -> None:
    existing: list[dict[str, str]] = []
    if csv_path.is_file():
        try:
            with csv_path.open(encoding="utf-8-sig", newline="") as fh:
                existing = list(csv.DictReader(fh))
        except (OSError, csv.Error, UnicodeDecodeError):
            existing = []
    replaced = False
    out_rows: list[dict[str, str]] = []
    for r in existing:
        if (r.get("slug") or "").strip() == row["slug"]:
            if not row.get("proof_id") and r.get("proof_id"):
                row["proof_id"] = r["proof_id"]
            out_rows.append(row)
            replaced = True
        else:
            out_rows.append(r)
    if not replaced:
        if not row.get("proof_id"):
            max_num = 0
            for r in existing:
                m = re.match(r"^F(\d+)$", (r.get("proof_id") or "").strip())
                if m:
                    max_num = max(max_num, int(m.group(1)))
            row["proof_id"] = f"F{max_num + 1}"
        out_rows.append(row)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(FORMAL_PROOF_COLS), extrasaction="ignore", restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(out_rows)
    fetch_lib.write_atomic(csv_path, buf.getvalue().encode("utf-8"))


def _write_comparator_config(proj: Path, theorem_names: list[str]) -> None:
    """Write a `leanprover/comparator` config file for optional manual comparator verification."""
    config = {
        "challenge_module": "Challenge",
        "solution_module": "Solution",
        "theorem_names": list(dict.fromkeys(t for t in theorem_names if t)),
        "permitted_axioms": sorted(STANDARD_LEAN_AXIOMS),
    }
    (proj / "comparator.json").write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def check_project(
    appendix: Path,
    slug: str,
    *,
    proof_id: str = "",
    timeout: int | None = None,
    env: Mapping[str, str] | None = None,
    register_tier: str | None = None,
) -> dict[str, Any]:
    """Audit Challenge/Solution hazards, verify statement equivalence, and run Lean kernel or comparator."""
    env = formal_env() if env is None else env
    timeout = _resolve_lean_timeout(env, timeout)
    clean_slug = _validate_slug(slug)
    appendix = Path(appendix)
    proj = appendix / "formal" / clean_slug
    ch_path = proj / "Challenge.lean"
    sol_path = proj / "Solution.lean"
    if not ch_path.is_file() or not sol_path.is_file():
        raise FormalError(f"Formal project {proj} must contain both Challenge.lean and Solution.lean.")

    ch_src = ch_path.read_text(encoding="utf-8")
    sol_src = sol_path.read_text(encoding="utf-8")
    ch_sha = _sha256_file(ch_path)
    sol_sha = _sha256_file(sol_path)
    tc_path = proj / "lean-toolchain"
    toolchain = tc_path.read_text(encoding="utf-8").strip() if tc_path.is_file() else "unknown"

    ch_clean, _ = _strip_with_state(ch_src)
    sol_clean, _ = _strip_with_state(sol_src)
    hazards = scan_project_hazards(proj)
    paired_ok, pair_errors, sig_warnings, thm_pairs = resolve_theorem_pairs(ch_clean, sol_clean)

    target_theorems = hazards["challenge_theorems"] or hazards["solution_theorems"]
    primary_thm = target_theorems[0] if target_theorems else "main_claim"
    csv_theorem_name = ";".join(target_theorems) if target_theorems else primary_thm

    lake_bin, lean_bin = find_lake(env)
    comp_bin = find_comparator(env)
    landrun_bin = find_landrun(env)

    lean_version = ""
    verification_mode = "none"
    axioms_used: list[str] = []
    thm_axioms_map: dict[str, list[str]] = {}
    replay_markers: dict[str, list[Any]] = {}
    sorries = int(hazards["sorries"])
    build_stderr = ""

    if not paired_ok:
        status = "failed_statement_mismatch"
        build_stderr = "; ".join(pair_errors)
    elif not hazards["clean"]:
        status = "failed_hazards"
    elif not hazards["challenge_theorems"]:
        status = "failed_no_theorem"
        build_stderr = "Challenge.lean declares no theorem or lemma to verify."
    elif lake_bin is None:
        status = "unverified_no_toolchain"
    else:
        run_env = dict(env)
        run_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        if os.name == "nt":
            for _win_key in ("SYSTEMROOT", "COMSPEC"):
                if _win_key not in run_env:
                    _win_val = os.environ.get(_win_key)
                    if _win_val:
                        run_env[_win_key] = _win_val
        # P-05: Block git network fetches inside `lake build` when HEURISMA_OFFLINE=1
        is_offline = str(env.get("HEURISMA_OFFLINE", os.environ.get("HEURISMA_OFFLINE", ""))).strip().lower() in ("1", "true", "yes")
        if is_offline:
            run_env["GIT_TERMINAL_PROMPT"] = "0"
            run_env["GIT_CONFIG_COUNT"] = "1"
            run_env["GIT_CONFIG_KEY_0"] = "protocol.allow"
            run_env["GIT_CONFIG_VALUE_0"] = "never"

        def _ignore_copy_entries(directory: str, names: list[str]) -> set[str]:
            dir_path = Path(directory)
            return {
                name
                for name in names
                if name in (".lake", "__pycache__") or name.endswith(".pyc") or (dir_path / name).is_symlink()
            }

        with tempfile.TemporaryDirectory() as tmp_lean:
            work_proj = Path(tmp_lean) / clean_slug
            shutil.copytree(proj, work_proj, symlinks=True, ignore=_ignore_copy_entries)
            run_env["TMPDIR"] = tmp_lean

            if lean_bin is not None:
                try:
                    ver_proc = subprocess.run(
                        [str(lean_bin), "--version"],
                        cwd=work_proj,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=15,
                        env=run_env,
                        check=False,
                    )
                    ver_out = (ver_proc.stdout or ver_proc.stderr).strip()
                    lean_version = ver_out.splitlines()[0] if ver_out else "unknown"
                except (OSError, subprocess.SubprocessError):
                    lean_version = "unknown"
            else:
                lean_version = "unknown"

            sandbox: list[str] = []
            if landrun_bin is not None:
                extra_bins = tuple(b for b in (lean_bin, comp_bin) if b is not None)
                sandbox = [str(landrun_bin)] + landrun_args(
                    work_proj, tmp_lean, lake_bin, extra_bins=extra_bins, env=run_env
                )
            build_cmd = sandbox + [str(lake_bin), "build"]
            try:
                b_proc = subprocess.run(
                    build_cmd,
                    cwd=work_proj,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=timeout,
                    env=run_env,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                b_proc = None
                status = "failed_timeout"
                build_stderr = f"lake build timed out after {timeout}s"
            except (OSError, subprocess.SubprocessError) as exc:
                b_proc = None
                status = "failed_build"
                build_stderr = f"lake build subprocess failed: {exc}"

            if b_proc is not None:
                if b_proc.returncode != 0:
                    status = "failed_build"
                    build_stderr = "\n".join(
                        part for part in ((b_proc.stderr or "").strip(), (b_proc.stdout or "").strip()) if part
                    )[-1500:]
                else:
                    replay_res = _run_independent_kernel_replay(
                        work_proj,
                        lake_bin=lake_bin,
                        lean_bin=lean_bin,
                        thm_pairs=thm_pairs,
                        sandbox=sandbox,
                        run_env=run_env,
                        timeout=timeout,
                    )
                    r_status = replay_res["status"]
                    replay_markers = dict(replay_res.get("markers") or {})
                    for name in replay_res.get("trivial_statements") or []:
                        warn_msg = (
                            f"{name}: statement closes automatically by subst/rfl/omega/simp "
                            f"regardless of Solution.lean length"
                        )
                        if warn_msg not in hazards["trivial_proof_warnings"]:
                            hazards["trivial_proof_warnings"].append(warn_msg)
                    if r_status in ("failed_kernel_replay", "failed_vacuous_hypotheses"):
                        status = r_status
                        build_stderr = replay_res["diagnostics"] or "Independent Lean kernel replay did not succeed."
                    elif r_status == "unverified_replay_unavailable":
                        if comp_bin is not None:
                            status, verification_mode, build_stderr = _run_comparator(
                                work_proj,
                                comp_bin=comp_bin,
                                theorem_names=hazards["challenge_theorems"],
                                sandbox=sandbox,
                                run_env=run_env,
                                timeout=timeout,
                            )
                            if status == "comparator-verified":
                                _write_comparator_config(proj, hazards["challenge_theorems"])
                        else:
                            status = "unverified_replay_unavailable"
                            build_stderr = replay_res["diagnostics"]
                    else:
                        axioms_used = list(replay_res["axioms_used"])
                        thm_axioms_map = dict(replay_res["thm_axioms"])
                        if "sorryAx" in axioms_used:
                            sorries = max(sorries, 1)
                        non_std = [a for a in axioms_used if a not in STANDARD_LEAN_AXIOMS]
                        if non_std:
                            status = "failed_axioms"
                        elif comp_bin is not None:
                            status, verification_mode, build_stderr = _run_comparator(
                                work_proj,
                                comp_bin=comp_bin,
                                theorem_names=hazards["challenge_theorems"],
                                sandbox=sandbox,
                                run_env=run_env,
                                timeout=timeout,
                            )
                            if status == "comparator-verified":
                                _write_comparator_config(proj, hazards["challenge_theorems"])
                        else:
                            verification_mode = "kernel-defeq"
                            status = "kernel-verified"
                            _write_comparator_config(proj, hazards["challenge_theorems"])

    # FMT-13: enforce the tier/status ceiling BEFORE any registry side effect so `--register` is atomic.
    if register_tier is not None:
        if register_tier not in VALID_TIERS:
            raise FormalError(f"Invalid tier {register_tier!r}; use one of {', '.join(VALID_TIERS)}.")
        if status not in ("kernel-verified", "comparator-verified") and register_tier != "Tier 3":
            raise FormalError(
                f"Formal project '{clean_slug}' has status={status!r} and cannot be registered as {register_tier}; "
                f"only 'kernel-verified' or 'comparator-verified' proofs (0 sorry in Solution.lean, standard axioms) can exceed Tier 3 ([Preliminary])."
            )

    ch_quals = _qualified_theorem_names(ch_clean)
    sol_quals = _qualified_theorem_names(sol_clean)
    ch_sigs = extract_theorem_signatures(ch_clean)
    pair_by_ch = dict(thm_pairs)
    theorems_meta: list[dict[str, Any]] = []
    env_pairs = [(str(c), str(s)) for c, s in replay_markers.get("pairs") or []]
    env_kinds = {str(c): str(k) for c, k in replay_markers.get("decls") or []}
    ch_sigs_q = _qualified_signatures(ch_clean)
    if env_pairs:  # names from the compiled Lean environment are authoritative (D1/D2/D3)
        for ch_q, sol_q in env_pairs:
            entry: dict[str, Any] = {
                "name": _split_lean_name(ch_q)[-1],
                "challenge_name": ch_q,
                "qualified_name": sol_q,
                "kind": env_kinds.get(ch_q, "theorem"),
                "axioms": list(thm_axioms_map.get(sol_q, [])),
                "paired": True,
            }
            sig = ch_sigs_q.get(ch_q) or ch_sigs_q.get(_strip_guillemets(ch_q))
            if sig is not None:
                entry["signature_sha256"] = hashlib.sha256(_normalize_sig_for_hash(sig).encode("utf-8")).hexdigest()
            theorems_meta.append(entry)
    elif hazards["challenge_theorems"]:
        for ch_short in hazards["challenge_theorems"]:
            ch_q = ch_quals.get(ch_short, ch_short)
            sol_q = pair_by_ch.get(ch_q, "")
            is_paired = bool(sol_q)
            entry = {
                "name": ch_short,
                "qualified_name": sol_q,
                "axioms": list(thm_axioms_map.get(sol_q, [])) if is_paired else [],
                "paired": is_paired,
            }
            if ch_short in ch_sigs:
                entry["signature_sha256"] = hashlib.sha256(
                    _normalize_sig_for_hash(ch_sigs[ch_short]).encode("utf-8")
                ).hexdigest()
            theorems_meta.append(entry)
    else:
        for sol_short in hazards["solution_theorems"]:
            sol_q = sol_quals.get(sol_short, sol_short)
            theorems_meta.append(
                {
                    "name": sol_short,
                    "qualified_name": sol_q,
                    "axioms": list(thm_axioms_map.get(sol_q, [])),
                    "paired": False,
                }
            )

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    verify_record: dict[str, Any] = {
        "slug": clean_slug,
        "theorem_name": primary_thm,
        "theorems": theorems_meta,
        "challenge_sha256": ch_sha,
        "solution_sha256": sol_sha,
        "toolchain": toolchain,
        "lean_version": lean_version,
        "verification_mode": verification_mode,
        "status": status,
        "sorries": sorries,
        "challenge_sorries": int(hazards["challenge_sorries"]),
        "axioms": axioms_used,
        "statement_paired": paired_ok,
        "signature_warnings": sig_warnings,
        "hazards": {
            "solution_hazards": hazards["solution_hazards"],
            "challenge_hazards": hazards["challenge_hazards"],
            "aux_hazards": hazards["aux_hazards"],
            "lakefile_hazards": hazards["lakefile_hazards"],
            "vacuous_or_trivial": hazards["vacuous_or_trivial"],
            "trivial_proof_warnings": hazards["trivial_proof_warnings"],
        },
        "verified_utc": now_utc,
    }
    if replay_markers:
        verify_record["challenge_sorry_decls"] = len(replay_markers.get("sorry_decls") or [])
        verify_record["unproved_challenge_decls"] = [str(n) for n in replay_markers.get("unproved") or []]
    if build_stderr:
        verify_record["diagnostics"] = build_stderr

    (proj / "verify.json").write_text(
        json.dumps(verify_record, indent=1, allow_nan=False, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    csv_row = {
        "proof_id": proof_id,
        "slug": clean_slug,
        "theorem_name": csv_theorem_name,
        "challenge_file": f"appendix/formal/{clean_slug}/Challenge.lean",
        "challenge_sha256": ch_sha,
        "solution_file": f"appendix/formal/{clean_slug}/Solution.lean",
        "solution_sha256": sol_sha,
        "toolchain": toolchain,
        "lean_version": lean_version,
        "verification_mode": verification_mode,
        "status": status,
        "sorries": str(sorries),
        "axioms": ";".join(axioms_used),
        "verified_utc": now_utc,
    }
    _upsert_formal_proofs_csv(appendix / FORMAL_PROOFS_CSV, csv_row)
    verify_record["proof_id"] = csv_row["proof_id"]
    return verify_record


def _utc_today() -> str:
    """Today's date in UTC, the clock every other Heurisma tool stamps rows with."""
    return datetime.now(timezone.utc).date().isoformat()


def register_formal_source(
    appendix: Path,
    slug: str,
    *,
    sources_csv: Path,
    claim_id: str = "F1",
    tier: str = "Tier 1",
    selection: str | None = None,
    as_of: str | None = None,
) -> dict[str, str]:
    """Register a verified formal proof into appendix/sources.csv (enforcing kernel/comparator ceiling)."""
    clean_slug = _validate_slug(slug)
    if tier not in VALID_TIERS:
        raise FormalError(f"Invalid tier {tier!r}; use one of {', '.join(VALID_TIERS)}.")
    appendix = Path(appendix)
    proj = appendix / "formal" / clean_slug
    verify_path = proj / "verify.json"
    sol_path = proj / "Solution.lean"
    ch_path = proj / "Challenge.lean"
    if not verify_path.is_file() or not sol_path.is_file() or not ch_path.is_file():
        raise FormalError(f"Run `formal_math.py check {clean_slug}` before registering in sources.csv.")

    verify_data = json.loads(verify_path.read_text(encoding="utf-8"))
    if _sha256_file(sol_path) != verify_data.get("solution_sha256") or _sha256_file(ch_path) != verify_data.get("challenge_sha256"):
        raise FormalError(f"Challenge.lean or Solution.lean changed since verify.json was stamped; re-run `formal_math.py check {clean_slug}`.")

    status = str(verify_data.get("status") or "")
    if status not in ("kernel-verified", "comparator-verified") and tier != "Tier 3":
        raise FormalError(
            f"Formal project '{clean_slug}' has status={status!r} and cannot be registered as {tier}; "
            f"only 'kernel-verified' or 'comparator-verified' proofs (0 sorry in Solution.lean, standard axioms) can exceed Tier 3 ([Preliminary])."
        )

    reg_csv = appendix / FORMAL_PROOFS_CSV
    if reg_csv.is_file():
        try:
            with reg_csv.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            raise FormalError(f"Could not read {reg_csv}: {exc}") from exc
        for r in rows:
            if (r.get("slug") or "").strip() == clean_slug:
                r["proof_id"] = claim_id
                _upsert_formal_proofs_csv(reg_csv, r)
                break

    sol_sha_full = str(verify_data["solution_sha256"])
    sol_sha12 = sol_sha_full[:12]
    today = as_of or _utc_today()
    now_utc = str(verify_data.get("verified_utc") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    rel_url = f"appendix/formal/{clean_slug}/Solution.lean"
    mode_tag = str(verify_data.get("verification_mode") or "kernel-defeq")
    raw_theorems = verify_data.get("theorems")
    thm_names = (
        [str(t.get("name") or "").strip() for t in raw_theorems if isinstance(t, dict) and str(t.get("name") or "").strip()]
        if isinstance(raw_theorems, list)
        else []
    )
    if len(thm_names) > 1:
        joined = ", ".join(thm_names)
        thm_label = joined if (len(thm_names) <= 4 and len(joined) <= 80) else f"{thm_names[0]} +{len(thm_names) - 1} more"
    elif len(thm_names) == 1:
        thm_label = thm_names[0]
    else:
        thm_label = str(verify_data.get("theorem_name") or "main_claim")
    row_out: dict[str, str] = {
        "claim_id": claim_id,
        "source_title": f"Lean 4 formal proof {clean_slug} ({thm_label}, {mode_tag}, sha256 {sol_sha12})",
        "url": rel_url,
        "tier": tier,
        "accessed_date": today[:10],
        "data_as_of": today[:7],
        "kind": "formal-proof",
        "sha256": sol_sha_full,
        "selection": selection or "agent-fetched",
        "retrieved_utc": now_utc,
    }

    existing_src: list[dict[str, str]] = []
    cols = list(SOURCE_COLS)
    if sources_csv.is_file() and sources_csv.stat().st_size > 0:
        try:
            with sources_csv.open(encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                cols = list(reader.fieldnames or SOURCE_COLS)
                for req_c in ("kind", "sha256"):
                    if req_c not in cols:
                        cols.append(req_c)
                existing_src = list(reader)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            raise FormalError(f"Could not read {sources_csv}: {exc}") from exc
    replaced = False
    out_src: list[dict[str, str]] = []
    for r in existing_src:
        if (r.get("claim_id") or "").strip() == claim_id:
            if not replaced:
                out_src.append(row_out)
                replaced = True
        else:
            out_src.append(r)
    if not replaced:
        out_src.append(row_out)

    sources_csv.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", restval="", lineterminator="\n")
    w.writeheader()
    w.writerows(out_src)
    fetch_lib.write_atomic(sources_csv, buf.getvalue().encode("utf-8"))
    return row_out


def fetch_reference(
    appendix: Path,
    ref_spec: str,
    *,
    branch: str = "main",
    files: tuple[str, ...] = DEFAULT_REF_FILES,
    env: Mapping[str, str] | None = None,
) -> list[Path]:
    """Fetch read-only reference files (e.g. 'anthropics/formal-math/eth') via fetch_lib with SHA-256 logging."""
    env = formal_env() if env is None else env
    spec = (ref_spec or "").strip().strip("/")
    parts = [p for p in spec.split("/") if p]
    if len(parts) < 2 or any(p in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in parts):
        raise FormalError(
            f"Invalid reference spec {ref_spec!r}; expected '<owner>/<repo>[/<subpath>]' (e.g. 'anthropics/formal-math/eth')."
        )
    owner, repo = parts[0], parts[1]
    subpath = "/".join(parts[2:])
    ref_slug = "_".join(parts[2:]) if len(parts) > 2 else f"{owner}_{repo}"

    branch = (branch or "").strip()
    if not branch or not re.fullmatch(r"[A-Za-z0-9_.-]+", branch):
        raise FormalError(f"Invalid branch/tag {branch!r}; use only ASCII letters, digits, '_', '.', or '-'.")

    raw_override = (env.get("HEURISMA_GITHUB_RAW_URL") or "").strip().rstrip("/")
    base_url = raw_override or "https://raw.githubusercontent.com"
    allowed_hosts: tuple[str, ...] = ()
    if raw_override:
        parsed = urlparse(raw_override)
        parsed_host = parsed.hostname
        if parsed.scheme not in ("http", "https"):
            raise FormalError(f"HEURISMA_GITHUB_RAW_URL must use http(s); got {raw_override!r}.")
        if not parsed_host:
            raise FormalError(f"HEURISMA_GITHUB_RAW_URL has no host: {raw_override!r}.")
        if fetch_lib._is_private_host(parsed_host):
            raise FormalError(f"HEURISMA_GITHUB_RAW_URL host {parsed_host!r} is private/loopback; refused.")
        allowed_hosts = (parsed_host,)

    appendix = Path(appendix)
    offline_in_env = str(env.get("HEURISMA_OFFLINE", "")).strip().lower() in ("1", "true", "yes")
    saved_paths: list[Path] = []

    for fname in files:
        if "/" in fname or "\\" in fname or fname in ("", ".", ".."):
            raise FormalError(f"Invalid reference file name {fname!r}.")
        rel_dest = f"formal_refs/{ref_slug}/{fname}"
        url_tail = f"{subpath}/{fname}" if subpath else fname
        url = f"{base_url}/{owner}/{repo}/{branch}/{url_tail}"
        if offline_in_env and not local_data.offline_enabled():
            local_data.append_attempt(
                appendix / "data_attempts.csv",
                f"formal-ref:{spec}/{fname}",
                f"{owner}/{repo}",
                f"GET {fetch_lib.scrub_url(url)}",
                "offline mode",
                failure_reason="network disabled by HEURISMA_OFFLINE=1",
            )
            continue
        dest = fetch_lib.fetch(
            f"formal-ref:{spec}/{fname}",
            f"{owner}/{repo}",
            url,
            rel_dest,
            appendix,
            retries=1,
            backoff=0.2,
            allow_private=False,
            allowed_hosts=allowed_hosts,
        )
        if dest is not None:
            saved_paths.append(dest)
    return saved_paths


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Scaffold, verify, and register Lean 4 / Lake formal proofs (anthropics/formal-math layout)."
    )
    parser.add_argument("--version", action="version", version=f"formal_math.py {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_init = sub.add_parser("init", help="Initialize appendix/formal/<slug>/ Lake project.")
    p_init.add_argument("slug", help="Project directory slug under appendix/formal/.")
    p_init.add_argument("--appendix", type=Path, default=Path("appendix"), help="Appendix directory.")
    p_init.add_argument("--theorem-name", default="main_claim", help="Primary theorem identifier.")
    p_init.add_argument("--statement", default="(n : Nat) : n + 0 = n", help="Formal signature stub.")
    p_init.add_argument("--from-conjecture", default=None, help="Conjecture ID in appendix/conjectures.json (or 'top').")
    p_init.add_argument("--toolchain", default=DEFAULT_TOOLCHAIN, help="Lean toolchain string.")
    p_init.add_argument("--mathlib", action="store_true", help="Add Mathlib4 dependency block to lakefile.toml.")

    p_chk = sub.add_parser("check", help="Scan Lean hazards and run optional local lake/lean/comparator verification.")
    p_chk.add_argument("slug", help="Project slug under appendix/formal/.")
    p_chk.add_argument("--appendix", type=Path, default=Path("appendix"), help="Appendix directory.")
    p_chk.add_argument("--timeout", type=int, default=300, help="Build timeout in seconds.")
    p_chk.add_argument("--require-kernel", action="store_true", help="Exit non-zero (2) if lake/lean is not installed.")
    p_chk.add_argument("--register", action="store_true", help="Also register the proof in sources.csv.")
    p_chk.add_argument("--sources", type=Path, default=None, help="Path to sources.csv (default: <appendix>/sources.csv).")
    p_chk.add_argument("--claim", default="F1", help="claim_id for sources.csv registration.")
    p_chk.add_argument(
        "--tier",
        default=None,
        help="Tier for sources.csv registration (default: 'Tier 1' if kernel-verified, 'Tier 3' if unverified_no_toolchain).",
    )
    p_chk.add_argument("--json", action="store_true", help="Emit verify.json payload to stdout.")

    p_ref = sub.add_parser("fetch-ref", help="Download read-only reference files (e.g. anthropics/formal-math/eth).")
    p_ref.add_argument("ref_spec", help="Repository spec '<owner>/<repo>[/<subpath>]'.")
    p_ref.add_argument("--appendix", type=Path, default=Path("appendix"), help="Appendix directory.")
    p_ref.add_argument("--branch", default="main", help="Git branch or tag.")
    p_ref.add_argument("--files", default=",".join(DEFAULT_REF_FILES), help="Comma-separated filenames to fetch.")

    args = parser.parse_args(argv)
    try:
        if args.subcommand == "init":
            proj = init_project(
                args.appendix,
                args.slug,
                theorem_name=args.theorem_name,
                statement=args.statement,
                from_conjecture=args.from_conjecture,
                toolchain=args.toolchain,
                mathlib=args.mathlib,
            )
            print(f"Initialized formal workspace: {proj}")
            return 0

        if args.subcommand == "check":
            if args.timeout <= 0:
                raise FormalError("--timeout must be a positive number of seconds.")
            res = check_project(
                args.appendix,
                args.slug,
                proof_id=args.claim if args.register else "",
                timeout=args.timeout,
                register_tier=args.tier if args.register else None,
            )
            if args.register:
                eff_tier = args.tier
                if eff_tier is None:
                    eff_tier = "Tier 3" if res["status"] == "unverified_no_toolchain" else "Tier 1"
                src_csv = args.sources or (args.appendix / "sources.csv")
                register_formal_source(args.appendix, args.slug, sources_csv=src_csv, claim_id=args.claim, tier=eff_tier)
            if args.json:
                print(json.dumps(res, indent=1, allow_nan=False, ensure_ascii=False))
            else:
                print(
                    f"formal_math check '{args.slug}': status={res['status']} mode={res['verification_mode']} "
                    f"sorries={res['sorries']} axioms={res['axioms']}"
                )
                if str(res.get("status") or "").startswith("failed_"):
                    if res.get("diagnostics"):
                        print(f"Diagnostics: {res['diagnostics']}", file=sys.stderr)
                    print(
                        f"Details saved to: {args.appendix / 'formal' / res['slug'] / 'verify.json'}",
                        file=sys.stderr,
                    )
            if res["status"] == "unverified_no_toolchain":
                print(
                    "Note: Lean 4 (`lake`/`lean`) is not installed locally; recorded status='unverified_no_toolchain' (capped at Tier 3 / [Preliminary]).",
                    file=sys.stderr,
                )
                return 2
            return 0 if res["status"] in ("kernel-verified", "comparator-verified") else 1

        if args.subcommand == "fetch-ref":
            flist = tuple(f.strip() for f in args.files.split(",") if f.strip())
            saved = fetch_reference(args.appendix, args.ref_spec, branch=args.branch, files=flist)
            print(f"Fetched {len(saved)} reference file(s) under {args.appendix / 'data' / 'formal_refs'}.")
            return 0
    except (FormalError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
