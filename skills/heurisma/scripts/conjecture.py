#!/usr/bin/env python3
"""Zero-dependency dimensional analysis (Buckingham Pi) and symbolic law discovery engine (Python >= 3.9, stdlib only)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import statistics
import sys
from typing import Any, Callable

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from contracts import (  # noqa: E402
    CONJECTURES_JSON as CONJECTURES_JSON,
    __version__ as __version__,
)

DIMENSIONS: tuple[str, ...] = ("M", "L", "T", "Theta", "I", "N")


class UnitError(ValueError):
    """Raised when a physical unit expression is invalid or dimensionally inconsistent."""


class ConjectureError(ValueError):
    """Raised when symbolic law discovery inputs are degenerate or malformed."""


# Exact exponent vectors over DIMENSIONS = (M, L, T, Theta, I, N)
_UNIT_TABLE: dict[str, tuple[int, int, int, int, int, int]] = {
    "1": (0, 0, 0, 0, 0, 0),
    "dimensionless": (0, 0, 0, 0, 0, 0),
    "none": (0, 0, 0, 0, 0, 0),
    "rad": (0, 0, 0, 0, 0, 0),
    "sr": (0, 0, 0, 0, 0, 0),
    "%": (0, 0, 0, 0, 0, 0),
    "deg": (0, 0, 0, 0, 0, 0),
    # Mass (M)
    "kg": (1, 0, 0, 0, 0, 0),
    "g": (1, 0, 0, 0, 0, 0),
    "mg": (1, 0, 0, 0, 0, 0),
    "t": (1, 0, 0, 0, 0, 0),
    # Length (L)
    "m": (0, 1, 0, 0, 0, 0),
    "cm": (0, 1, 0, 0, 0, 0),
    "mm": (0, 1, 0, 0, 0, 0),
    "um": (0, 1, 0, 0, 0, 0),
    "nm": (0, 1, 0, 0, 0, 0),
    "km": (0, 1, 0, 0, 0, 0),
    "au": (0, 1, 0, 0, 0, 0),
    "pc": (0, 1, 0, 0, 0, 0),
    # Time (T)
    "s": (0, 0, 1, 0, 0, 0),
    "ms": (0, 0, 1, 0, 0, 0),
    "us": (0, 0, 1, 0, 0, 0),
    "ns": (0, 0, 1, 0, 0, 0),
    "min": (0, 0, 1, 0, 0, 0),
    "h": (0, 0, 1, 0, 0, 0),
    "hr": (0, 0, 1, 0, 0, 0),
    "d": (0, 0, 1, 0, 0, 0),
    "day": (0, 0, 1, 0, 0, 0),
    "yr": (0, 0, 1, 0, 0, 0),
    # Temperature (Theta)
    "K": (0, 0, 0, 1, 0, 0),
    # Electric current (I)
    "A": (0, 0, 0, 0, 1, 0),
    "mA": (0, 0, 0, 0, 1, 0),
    # Amount of substance (N)
    "mol": (0, 0, 0, 0, 0, 1),
    "mmol": (0, 0, 0, 0, 0, 1),
    # Derived SI units
    "Hz": (0, 0, -1, 0, 0, 0),
    "kHz": (0, 0, -1, 0, 0, 0),
    "MHz": (0, 0, -1, 0, 0, 0),
    "GHz": (0, 0, -1, 0, 0, 0),
    "N": (1, 1, -2, 0, 0, 0),
    "kN": (1, 1, -2, 0, 0, 0),
    "dyn": (1, 1, -2, 0, 0, 0),
    "J": (1, 2, -2, 0, 0, 0),
    "kJ": (1, 2, -2, 0, 0, 0),
    "MJ": (1, 2, -2, 0, 0, 0),
    "eV": (1, 2, -2, 0, 0, 0),
    "erg": (1, 2, -2, 0, 0, 0),
    "W": (1, 2, -3, 0, 0, 0),
    "kW": (1, 2, -3, 0, 0, 0),
    "MW": (1, 2, -3, 0, 0, 0),
    "GW": (1, 2, -3, 0, 0, 0),
    "Pa": (1, -1, -2, 0, 0, 0),
    "kPa": (1, -1, -2, 0, 0, 0),
    "MPa": (1, -1, -2, 0, 0, 0),
    "GPa": (1, -1, -2, 0, 0, 0),
    "bar": (1, -1, -2, 0, 0, 0),
    "atm": (1, -1, -2, 0, 0, 0),
    "C": (0, 0, 1, 0, 1, 0),
    "V": (1, 2, -3, 0, -1, 0),
    "kV": (1, 2, -3, 0, -1, 0),
    "mV": (1, 2, -3, 0, -1, 0),
    "F": (-1, -2, 4, 0, 2, 0),
    "Ohm": (1, 2, -3, 0, -2, 0),
    "ohm": (1, 2, -3, 0, -2, 0),
    "Wb": (1, 2, -2, 0, -1, 0),
    "T": (1, 0, -2, 0, -1, 0),
    "H": (1, 2, -2, 0, -2, 0),
}

_TOKEN_RE = re.compile(
    r"\s*(?:(\*\*|\^|\*|/|·|\(|\))|([+-]?\d+(?:\.\d+)?)|([A-Za-z%][A-Za-z0-9_]*))"
)


def _tokenize_unit(expr: str) -> list[tuple[str, str]]:
    pos = 0
    tokens: list[tuple[str, str]] = []
    while pos < len(expr):
        if expr[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(expr, pos)
        if not m:
            raise UnitError(f"Invalid syntax in unit expression {expr!r} near {expr[pos:]!r}.")
        op, num, ident = m.groups()
        if op is not None:
            tokens.append(("OP", "^" if op == "**" else ("*" if op == "·" else op)))
        elif num is not None:
            tokens.append(("NUM", num))
        elif ident is not None:
            tokens.append(("ID", ident))
        pos = m.end()
    return tokens


class _UnitParser:
    def __init__(self, tokens: list[tuple[str, str]], raw: str) -> None:
        self.tokens = tokens
        self.pos = 0
        self.raw = raw

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self) -> tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise UnitError(f"Unexpected end of unit expression {self.raw!r}.")
        self.pos += 1
        return tok

    def parse_expr(self) -> tuple[Fraction, ...]:
        vec = self.parse_term()
        while True:
            nxt = self.peek()
            if nxt is None or nxt == ("OP", ")"):
                break
            if nxt == ("OP", "*") or nxt == ("OP", "/"):
                op = self.consume()[1]
                rhs = self.parse_term()
                sign = Fraction(1) if op == "*" else Fraction(-1)
                vec = tuple(a + sign * b for a, b in zip(vec, rhs))
            elif nxt[0] in ("ID", "NUM") or nxt == ("OP", "("):
                rhs = self.parse_term()
                vec = tuple(a + b for a, b in zip(vec, rhs))
            else:
                raise UnitError(f"Unexpected token {nxt[1]!r} in unit expression {self.raw!r}.")
        return vec

    def parse_term(self) -> tuple[Fraction, ...]:
        base = self.parse_factor()
        nxt = self.peek()
        if nxt == ("OP", "^"):
            self.consume()
            exp = self.parse_exponent()
            base = tuple(v * exp for v in base)
        return base

    def parse_factor(self) -> tuple[Fraction, ...]:
        nxt = self.peek()
        if nxt is None:
            raise UnitError(f"Expected unit factor in {self.raw!r}.")
        if nxt == ("OP", "("):
            self.consume()
            inner = self.parse_expr()
            if self.peek() != ("OP", ")"):
                raise UnitError(f"Unclosed parenthesis in unit expression {self.raw!r}.")
            self.consume()
            return inner
        if nxt[0] == "NUM":
            val = self.consume()[1]
            if val in ("1", "+1"):
                return (Fraction(0),) * len(DIMENSIONS)
            raise UnitError(f"Unexpected numeric factor {val!r} in unit expression {self.raw!r}.")
        if nxt[0] == "ID":
            ident = self.consume()[1]
            if ident not in _UNIT_TABLE:
                raise UnitError(f"Unknown unit {ident!r} in expression {self.raw!r}.")
            return tuple(Fraction(x) for x in _UNIT_TABLE[ident])
        raise UnitError(f"Unexpected token {nxt[1]!r} in unit expression {self.raw!r}.")

    def parse_exponent(self) -> Fraction:
        nxt = self.peek()
        if nxt is None:
            raise UnitError(f"Missing exponent after '^' in {self.raw!r}.")
        if nxt == ("OP", "("):
            self.consume()
            num = self._parse_signed_rational()
            if self.peek() != ("OP", ")"):
                raise UnitError(f"Unclosed exponent parenthesis in {self.raw!r}.")
            self.consume()
            return num
        return self._parse_signed_rational(allow_slash=False)

    def _parse_signed_rational(self, allow_slash: bool = True) -> Fraction:
        sign = Fraction(1)
        nxt = self.peek()
        if nxt is not None and nxt[0] == "OP" and nxt[1] in ("+", "-"):
            if self.consume()[1] == "-":
                sign = Fraction(-1)
        tok = self.consume()
        if tok[0] != "NUM":
            raise UnitError(f"Invalid exponent {tok[1]!r} in {self.raw!r}.")
        try:
            val = sign * Fraction(tok[1])
        except (ValueError, ZeroDivisionError) as exc:
            raise UnitError(f"Invalid rational exponent {tok[1]!r} in {self.raw!r}.") from exc
        if allow_slash and self.peek() == ("OP", "/"):
            self.consume()
            den_tok = self.consume()
            if den_tok[0] != "NUM":
                raise UnitError(f"Invalid exponent denominator {den_tok[1]!r} in {self.raw!r}.")
            try:
                den = Fraction(den_tok[1])
                if den == 0:
                    raise UnitError(f"Zero denominator in exponent of {self.raw!r}.")
                val = val / den
            except ZeroDivisionError as exc:
                raise UnitError(f"Zero denominator in exponent of {self.raw!r}.") from exc
        return val


def parse_unit(expr: str) -> tuple[Fraction, ...]:
    """Parse a physical unit expression into a 6-tuple of exact rational exponents over DIMENSIONS."""
    if not isinstance(expr, str) or not expr.strip():
        raise UnitError("Unit expression must be a non-empty string.")
    tokens = _tokenize_unit(expr.strip())
    if not tokens:
        raise UnitError("Unit expression must be a non-empty string.")
    parser = _UnitParser(tokens, expr)
    vec = parser.parse_expr()
    if parser.peek() is not None:
        raise UnitError(f"Trailing token {parser.peek()} in unit expression {expr!r}.")
    return vec


def check_dimensional_homogeneity(lhs_unit: str, rhs_unit: str) -> bool:
    """Return True if and only if lhs_unit and rhs_unit have identical base dimensions."""
    return parse_unit(lhs_unit) == parse_unit(rhs_unit)


def _rref_fraction(matrix: list[list[Fraction]]) -> tuple[list[list[Fraction]], list[int]]:
    """Compute exact Reduced Row Echelon Form over Q; return (rref_matrix, pivot_columns)."""
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    mat = [[Fraction(x) for x in row] for row in matrix]
    pivots: list[int] = []
    r = 0
    for c in range(cols):
        if r >= rows:
            break
        pivot_row = next((i for i in range(r, rows) if mat[i][c] != 0), None)
        if pivot_row is None:
            continue
        mat[r], mat[pivot_row] = mat[pivot_row], mat[r]
        piv_val = mat[r][c]
        mat[r] = [v / piv_val for v in mat[r]]
        for i in range(rows):
            if i != r and mat[i][c] != 0:
                factor = mat[i][c]
                mat[i] = [mat[i][j] - factor * mat[r][j] for j in range(cols)]
        pivots.append(c)
        r += 1
    return mat, pivots


def _lcm_int(a: int, b: int) -> int:
    return abs(a * b) // math.gcd(a, b) if a and b else max(abs(a), abs(b), 1)


def _format_monomial(order: list[str], exponents: dict[str, Fraction]) -> str:
    parts: list[str] = []
    for name in order:
        exp = exponents[name]
        if exp == 0:
            continue
        if exp == 1:
            parts.append(name)
        elif exp.denominator == 1:
            parts.append(f"{name}^{exp.numerator}")
        else:
            parts.append(f"{name}^({exp.numerator}/{exp.denominator})")
    return " * ".join(parts) if parts else "1"


def buckingham_pi(
    variables: dict[str, str],
    target: str | None = None,
) -> list[dict[str, Any]]:
    """Compute exact rational Buckingham Pi dimensionless groups over Q."""
    if not variables and not (target and "=" in target):
        raise UnitError("buckingham_pi requires at least one variable.")
    vars_map: dict[str, str] = dict(variables)
    target_name: str | None = None
    if target is not None:
        raw_t = target.strip()
        if not raw_t:
            raise UnitError("target cannot be blank.")
        if "=" in raw_t:
            t_name, t_unit = raw_t.split("=", 1)
            t_name, t_unit = t_name.strip(), t_unit.strip()
            if not t_name or not t_unit:
                raise UnitError(f"Malformed target specification {target!r}; expected 'name=unit'.")
            vars_map[t_name] = t_unit
            target_name = t_name
        else:
            if raw_t not in vars_map:
                raise UnitError(f"Target variable {raw_t!r} not found in variables.")
            target_name = raw_t

    if not vars_map:
        raise UnitError("buckingham_pi requires at least one variable.")

    parsed: dict[str, tuple[Fraction, ...]] = {name: parse_unit(unit) for name, unit in vars_map.items()}

    if target_name is not None:
        pred_names = [k for k in vars_map if k != target_name]
        t_vec = parsed[target_name]
        for dim_idx, dim_name in enumerate(DIMENSIONS):
            if t_vec[dim_idx] != 0 and all(parsed[p][dim_idx] == 0 for p in pred_names):
                raise UnitError(
                    f"No dimensionless combination can cancel base dimension '{dim_name}' of target '{target_name}'."
                )
        col_names = pred_names + [target_name]
        display_order = [target_name] + pred_names
    else:
        col_names = list(vars_map.keys())
        display_order = list(col_names)

    n_cols = len(col_names)
    dim_matrix: list[list[Fraction]] = [
        [parsed[col_names[c]][r] for c in range(n_cols)]
        for r in range(len(DIMENSIONS))
    ]
    rref, pivot_cols = _rref_fraction(dim_matrix)
    pivot_set = set(pivot_cols)
    free_cols = [c for c in range(n_cols) if c not in pivot_set]

    if target_name is not None:
        target_col = n_cols - 1
        if target_col in pivot_set:
            raise UnitError(
                f"No dimensionless combination of predictors can cancel the dimensions of target '{target_name}'."
            )
        free_cols = [target_col] + [c for c in free_cols if c != target_col]

    groups: list[dict[str, Any]] = []
    for idx, f_col in enumerate(free_cols, start=1):
        vec = [Fraction(0)] * n_cols
        vec[f_col] = Fraction(1)
        for row_idx, p_col in enumerate(pivot_cols):
            vec[p_col] = -rref[row_idx][f_col]

        is_target_group = target_name is not None and f_col == n_cols - 1
        if not is_target_group:
            denom_lcm = 1
            for val in vec:
                denom_lcm = _lcm_int(denom_lcm, val.denominator)
            vec = [val * denom_lcm for val in vec]
            num_gcd = 0
            for val in vec:
                num_gcd = math.gcd(num_gcd, abs(val.numerator))
            if num_gcd > 1:
                vec = [val / num_gcd for val in vec]
            first_nz = next((val for val in vec if val != 0), Fraction(1))
            if first_nz < 0:
                vec = [-val for val in vec]

        exp_by_name = {col_names[c]: vec[c] for c in range(n_cols)}
        exponents_str = {name: str(exp_by_name[name]) for name in display_order}
        groups.append(
            {
                "name": f"pi_{idx}",
                "exponents": exponents_str,
                "expr": _format_monomial(display_order, exp_by_name),
            }
        )
    return groups


# ---------------------------------------------------------------- symbolic discovery engine
def _solve_linear(
    design: list[list[float]],
    rhs: list[float],
    ridge: float = 1e-10,
    weights: list[float] | None = None,
) -> list[float] | None:
    """Solve normal equations (X^T W X + ridge*I) beta = X^T W y via partial-pivoting Gaussian elimination."""
    n = len(design)
    if n == 0 or len(rhs) != n:
        return None
    if weights is not None and len(weights) != n:
        return None
    p = len(design[0])
    ata = [[0.0] * p for _ in range(p)]
    aty = [0.0] * p
    for idx, (row, y_val) in enumerate(zip(design, rhs)):
        w = 1.0 if weights is None else weights[idx]
        for i in range(p):
            wri = w * row[i]
            aty[i] += wri * y_val
            for j in range(i, p):
                ata[i][j] += wri * row[j]
    for i in range(p):
        for j in range(i):
            ata[i][j] = ata[j][i]
        ata[i][i] += ridge * max(1.0, ata[i][i])

    aug = [ata[i] + [aty[i]] for i in range(p)]
    for col in range(p):
        piv = max(range(col, p), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-15:
            return None
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        for j in range(col, p + 1):
            aug[col][j] /= div
        for r in range(p):
            if r != col and aug[r][col] != 0.0:
                fac = aug[r][col]
                for j in range(col, p + 1):
                    aug[r][j] -= fac * aug[col][j]
    sol = [aug[i][p] for i in range(p)]
    if any(not math.isfinite(v) for v in sol):
        return None
    return sol


def _bic(
    y_true: list[float],
    y_pred: list[float],
    k_eff: float,
    weights: list[float] | None = None,
) -> float:
    """Additive Gaussian likelihood BIC evaluated strictly on the original target y-scale."""
    n = len(y_true)
    if weights is None:
        rss = sum((a - b) ** 2 for a, b in zip(y_true, y_pred))
        mse = max(rss / max(n, 1), 1e-30)
    else:
        w_sum = max(sum(weights), 1e-30)
        wrss = sum(w * (a - b) ** 2 for w, a, b in zip(weights, y_true, y_pred))
        mse = max(wrss / w_sum, 1e-30)
    return n * math.log(mse) + k_eff * math.log(max(n, 2))


def _rmse(
    y_true: list[float],
    y_pred: list[float],
    weights: list[float] | None = None,
) -> float:
    n = len(y_true)
    if weights is None:
        return math.sqrt(sum((a - b) ** 2 for a, b in zip(y_true, y_pred)) / max(n, 1))
    w_sum = max(sum(weights), 1e-30)
    return math.sqrt(sum(w * (a - b) ** 2 for w, a, b in zip(weights, y_true, y_pred)) / w_sum)


def _r2_detailed(y_true: list[float], y_pred: list[float]) -> tuple[float, float, bool]:
    """Return (clipped_r2, raw_r2, was_clipped) with clipped_r2 clamped to [-10.0, 1.0]."""
    if not y_true:
        return 0.0, 0.0, False
    mean_y = sum(y_true) / len(y_true)
    ss_tot = sum((y - mean_y) ** 2 for y in y_true)
    ss_res = sum((a - b) ** 2 for a, b in zip(y_true, y_pred))
    if ss_tot <= 1e-30:
        val = 1.0 if ss_res <= 1e-30 else 0.0
        return val, val, False
    raw = 1.0 - ss_res / ss_tot
    if not math.isfinite(raw):
        return -10.0, raw, True
    clipped = max(-10.0, min(1.0, raw))
    return clipped, raw, clipped != raw


def _r2(y_true: list[float], y_pred: list[float]) -> float:
    clipped, _, _ = _r2_detailed(y_true, y_pred)
    return clipped


def _make_log_affine_fn(c0: float, c1: float, col: str) -> Callable[[dict[str, float]], float]:
    """Typed predictor for y = c0 + c1 * ln(col) with non-positive domain guard."""
    def _predict(row: dict[str, float]) -> float:
        val = row[col]
        if val <= 0.0:
            return float("nan")
        return c0 + c1 * math.log(val)
    return _predict


def _make_iterated_log_fn(c0: float, c1: float, col: str) -> Callable[[dict[str, float]], float]:
    """Typed predictor for y = c0 + c1 * ln(ln(col)) with col <= 1.0 domain guard."""
    def _predict(row: dict[str, float]) -> float:
        val = row[col]
        if val <= 1.0:
            return float("nan")
        lv = math.log(val)
        if lv <= 0.0:
            return float("nan")
        return c0 + c1 * math.log(lv)
    return _predict


_POWER_AFFINE_FLOOR = 0.05
_POWER_AFFINE_CEIL = 2.0
_POWER_AFFINE_GRID: tuple[float, ...] = (
    -2.0, -1.5, -1.0, -0.75, -0.5, -0.33, -0.25, -0.15, -0.1,
    0.1, 0.15, 0.2, 0.25, 0.33, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0,
)


def _make_power_affine_fn(
    c0: float, c1: float, exp_p: float, col: str
) -> Callable[[dict[str, float]], float]:
    """Typed predictor for y = c0 + c1 * col^exp_p with non-positive and overflow guards."""
    def _predict(row: dict[str, float]) -> float:
        val = row[col]
        if val <= 0.0:
            return float("nan")
        try:
            p_val = val ** exp_p
        except (ValueError, ZeroDivisionError, OverflowError):
            return float("nan")
        if not math.isfinite(p_val):
            return float("nan")
        out = c0 + c1 * p_val
        return out if math.isfinite(out) else float("nan")
    return _predict


def _fit_power_affine_given_p(
    xs: list[float], ys: list[float], exp_p: float
) -> tuple[float, float, float] | None:
    """Solve 1D OLS (c0, c1) for y = c0 + c1 * x^exp_p; return (sse, c0, c1) or None."""
    n = len(xs)
    if n < 2 or len(ys) != n or abs(exp_p) < 0.05:
        return None
    zs: list[float] = []
    for x in xs:
        if x <= 0.0:
            return None
        try:
            z = x ** exp_p
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
        if not math.isfinite(z):
            return None
        zs.append(z)
    try:
        mz = sum(zs) / n
        if not math.isfinite(mz):
            return None
        szz = sum((z - mz) ** 2 for z in zs)
    except OverflowError:
        return None
    if not math.isfinite(szz) or szz <= 0.0 or szz <= 1e-24 * max(mz * mz * n, 1e-300):
        return None
    max_abs_z = max(abs(z) for z in zs)
    if max_abs_z >= 1e-4:
        # Match _solve_linear regularization on normal-scale predictors so p=1.0 never beats linear (k_eff=2.0).
        b = _solve_linear([[1.0, z] for z in zs], ys)
        if b is None:
            return None
        c0, c1 = b
    else:
        my = sum(ys) / n
        szy = sum((z - mz) * (y - my) for z, y in zip(zs, ys))
        c1 = szy / szz
        c0 = my - c1 * mz
    if not (math.isfinite(c0) and math.isfinite(c1)):
        return None
    try:
        sse = sum((y - (c0 + c1 * z)) ** 2 for z, y in zip(zs, ys))
    except OverflowError:
        return None
    if not math.isfinite(sse):
        return None
    return sse, c0, c1


def _search_power_affine_exponent(
    xs: list[float],
    ys: list[float],
    *,
    snap_rationals: bool,
    max_denom: int,
) -> tuple[float, float, float, Fraction | None] | None:
    """Coarse-grid + bounded 15-iteration golden-section search for exponent p in [-2, 2], |p| >= 0.05."""
    best_idx = -1
    best_p = 0.0
    best_c0 = 0.0
    best_c1 = 0.0
    best_sse = float("inf")
    for idx, p_cand in enumerate(_POWER_AFFINE_GRID):
        fit = _fit_power_affine_given_p(xs, ys, p_cand)
        if fit is not None and fit[0] < best_sse:
            best_sse, best_c0, best_c1 = fit
            best_p, best_idx = p_cand, idx
    if best_idx < 0:
        return None

    if best_p < 0.0:
        lo = _POWER_AFFINE_GRID[best_idx - 1] if best_idx > 0 and _POWER_AFFINE_GRID[best_idx - 1] < 0.0 else best_p
        hi = (
            _POWER_AFFINE_GRID[best_idx + 1]
            if best_idx + 1 < len(_POWER_AFFINE_GRID) and _POWER_AFFINE_GRID[best_idx + 1] < 0.0
            else -0.05
        )
    else:
        lo = _POWER_AFFINE_GRID[best_idx - 1] if best_idx > 0 and _POWER_AFFINE_GRID[best_idx - 1] > 0.0 else 0.05
        hi = (
            _POWER_AFFINE_GRID[best_idx + 1]
            if best_idx + 1 < len(_POWER_AFFINE_GRID) and _POWER_AFFINE_GRID[best_idx + 1] > 0.0
            else best_p
        )

    if hi > lo:
        phi_inv = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = lo, hi
        x1 = b - phi_inv * (b - a)
        x2 = a + phi_inv * (b - a)
        f1 = _fit_power_affine_given_p(xs, ys, x1)
        f2 = _fit_power_affine_given_p(xs, ys, x2)
        sse1 = f1[0] if f1 is not None else float("inf")
        sse2 = f2[0] if f2 is not None else float("inf")
        if f1 is not None and sse1 < best_sse:
            best_sse, best_p, best_c0, best_c1 = sse1, x1, f1[1], f1[2]
        if f2 is not None and sse2 < best_sse:
            best_sse, best_p, best_c0, best_c1 = sse2, x2, f2[1], f2[2]
        for _ in range(15):
            if sse1 <= sse2:
                b = x2
                x2, sse2, f2 = x1, sse1, f1
                x1 = b - phi_inv * (b - a)
                f1 = _fit_power_affine_given_p(xs, ys, x1)
                sse1 = f1[0] if f1 is not None else float("inf")
                if f1 is not None and sse1 < best_sse:
                    best_sse, best_p, best_c0, best_c1 = sse1, x1, f1[1], f1[2]
            else:
                a = x1
                x1, sse1, f1 = x2, sse2, f2
                x2 = a + phi_inv * (b - a)
                f2 = _fit_power_affine_given_p(xs, ys, x2)
                sse2 = f2[0] if f2 is not None else float("inf")
                if f2 is not None and sse2 < best_sse:
                    best_sse, best_p, best_c0, best_c1 = sse2, x2, f2[1], f2[2]

    snapped_q: Fraction | None = None
    if snap_rationals:
        q = Fraction(best_p).limit_denominator(max_denom)
        if q != 0 and abs(float(q)) >= 0.05 and abs(float(q) - best_p) <= 5e-4:
            q_fit = _fit_power_affine_given_p(xs, ys, float(q))
            if q_fit is not None:
                y_energy = sum(y * y for y in ys)
                if math.isfinite(y_energy) and q_fit[0] <= best_sse * (1.0 + 1e-5) + 1e-24 * max(y_energy, 1e-300):
                    snapped_q = q
                    best_p = float(q)
                    best_c0, best_c1 = q_fit[1], q_fit[2]
    return best_p, best_c0, best_c1, snapped_q


def _fit_1d_slope_for_drift(
    half: list[dict[str, float]], col: str, target: str, family: str
) -> float | None:
    """Refit a 1D slope or power-law exponent on a train half-window if well-conditioned."""
    if len(half) < 3:
        return None
    xs: list[float] = []
    ys: list[float] = []
    for r in half:
        x = r[col]
        y = r[target]
        if family == "linear":
            xs.append(x)
            ys.append(y)
        elif family == "log_affine":
            if x <= 0.0:
                return None
            xs.append(math.log(x))
            ys.append(y)
        elif family == "iterated_log":
            if x <= 1.0 + 1e-12:
                return None
            xs.append(math.log(math.log(x)))
            ys.append(y)
        elif family == "power_law":
            if x <= 0.0 or y <= 0.0:
                return None
            xs.append(math.log(x))
            ys.append(math.log(y))
        else:
            return None
    n = len(xs)
    mx = sum(xs) / n
    sxx = sum((v - mx) ** 2 for v in xs)
    if sxx <= 0.0 or sxx <= 1e-24 * max(mx * mx * n, 1e-300):
        return None
    my = sum(ys) / n
    sxy = sum((v - mx) * (y - my) for v, y in zip(xs, ys))
    slope = sxy / sxx
    if not math.isfinite(slope):
        return None
    return float(slope)


def _fit_power_affine_slope(half: list[dict[str, float]], col: str, target: str, exp_p: float) -> float | None:
    """Slope c1 of y = c0 + c1 * x^p on a train half-window with the winning exponent held fixed."""
    if len(half) < 3:
        return None
    fit = _fit_power_affine_given_p([r[col] for r in half], [r[target] for r in half], exp_p)
    return None if fit is None else float(fit[2])


_DRIFT_FAMILIES = ("linear", "log_affine", "iterated_log", "power_law", "power_affine")


def _compute_windowed_drift(
    train: list[dict[str, float]],
    sort_col: str,
    target: str,
    cand: dict[str, Any] | None,
) -> dict[str, Any]:
    """Half-window slope drift on sorted train for a one-predictor candidate, or ``{"value": None, "reason": ...}``."""

    def missing(reason: str) -> dict[str, Any]:
        return {"value": None, "reason": reason}

    if cand is None:
        return missing("no such candidate was evaluated")
    fam = str(cand.get("family") or "")
    if fam not in _DRIFT_FAMILIES:
        return missing(f"family {fam!r} has no single slope to compare between halves")
    if len(train) < 12:
        return missing(f"needs at least 12 training rows (got {len(train)})")
    involved = cand.get("_involved_predictors") or list((cand.get("exponents") or {}).keys())
    if len(involved) != 1:
        return missing(f"needs exactly one predictor (candidate uses {len(involved)})")
    col = str(involved[0])
    ordered = sorted(train, key=lambda r: r[sort_col])
    mid = len(ordered) // 2
    halves = (ordered[:mid], ordered[mid:])
    if fam == "power_affine":
        exp_p = float((cand.get("parameters") or {}).get("p", 0.0))
        s1, s2 = (_fit_power_affine_slope(h, col, target, exp_p) for h in halves)
    else:
        s1, s2 = (_fit_1d_slope_for_drift(h, col, target, fam) for h in halves)
    if s1 is None or s2 is None:
        return missing("a half-window refit was not well conditioned")
    rel_pct = 100.0 * (s2 - s1) / max(abs(s1), 1e-30)
    if not math.isfinite(rel_pct):
        return missing("the relative drift is not finite")
    return {
        "predictor": col,
        "family": fam,
        "first_half_slope": _num(s1),
        "second_half_slope": _num(s2),
        "relative_drift_pct": _num(rel_pct),
    }


def _same_predictions(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when a linear fit on a transformed column and a logarithmic family are the same model.

    Other pairs with equal predictions (e.g. a free power law and a dimensional monomial) stay listed: they are
    different hypotheses that happen to agree on this data.
    """
    families = {str(a.get("family")), str(b.get("family"))}
    if "linear" not in families or not families & {"log_affine", "iterated_log"}:
        return False
    pa, pb = a.get("_pred_tr"), b.get("_pred_tr")
    if not pa or not pb or len(pa) != len(pb):
        return False
    scale = max(max(abs(v) for v in pa), 1e-30)
    return all(math.isclose(x, y, rel_tol=1e-7, abs_tol=1e-9 * scale) for x, y in zip(pa, pb))


def _clean_rows(rows: list[dict[str, Any]], cols: list[str]) -> list[dict[str, float]]:
    if len(rows) < 8:
        raise ConjectureError(
            f"Symbolic discovery requires at least 8 rows for a valid train/holdout split (got {len(rows)})."
        )
    cleaned: list[dict[str, float]] = []
    for idx, row in enumerate(rows, start=1):
        out: dict[str, float] = {}
        for col in cols:
            if col not in row or row[col] is None:
                raise ConjectureError(f"Row {idx} is missing value for column {col!r}.")
            try:
                val = float(row[col])
            except (TypeError, ValueError) as exc:
                raise ConjectureError(f"Row {idx} column {col!r} is non-numeric ({row[col]!r}).") from exc
            if not math.isfinite(val):
                raise ConjectureError(f"Row {idx} column {col!r} contains non-finite value ({row[col]!r}).")
            out[col] = val
        cleaned.append(out)
    return cleaned


def _split_train_holdout(
    rows: list[dict[str, float]],
    *,
    holdout_mode: str,
    holdout_fraction: float,
    sort_by: str | None,
    default_sort: str,
    seed: int,
) -> tuple[list[dict[str, float]], list[dict[str, float]], str]:
    if holdout_mode not in ("tail", "random"):
        raise ConjectureError(f"Unsupported holdout_mode {holdout_mode!r}; use 'tail' or 'random'.")
    if not (0.1 <= holdout_fraction <= 0.5):
        raise ConjectureError(f"holdout_fraction must lie in [0.1, 0.5], got {holdout_fraction}.")
    n = len(rows)
    n_hold = max(2, int(round(n * holdout_fraction)))
    n_train = n - n_hold
    if n_train < 4 or n_hold < 2:
        raise ConjectureError(
            f"Insufficient train/holdout split (train={n_train}, holdout={n_hold}); need at least 8 rows."
        )
    sort_col = sort_by or default_sort
    if holdout_mode == "tail":
        if sort_col not in rows[0]:
            raise ConjectureError(f"sort_by column {sort_col!r} not found in rows.")
        ordered = sorted(rows, key=lambda r: r[sort_col])
        return ordered[:n_train], ordered[n_train:], sort_col
    shuffled = list(rows)
    random.Random(seed).shuffle(shuffled)
    return shuffled[:n_train], shuffled[n_train:], sort_col


def _fmt_num(x: float) -> str:
    """Format a coefficient for expression text without silently collapsing small values.

    A tiny but real coefficient (e.g. 5.454e-10) must never be rendered as "0": values
    below 1e-6 are emitted in scientific notation so the magnitude survives in the text.
    """
    if x == 0.0:
        return "0"
    if abs(x) < 1e-6:
        return f"{x:.6e}"
    return f"{x:.6g}"


def _num(x: float) -> float:
    """Lossless JSON-friendly float via a round-trip through the shortest repr.

    Unlike round(x, ndigits), this preserves small coefficients such as 5.454e-10 exactly
    (Python's repr is guaranteed to round-trip), so sealed artifacts never collapse a
    meaningful parameter or metric to 0.0.
    """
    return float(repr(x))


def _pareto_frontier_internal(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Non-dominated candidates over (complexity_k, val_rmse) computed strictly inside train (never holdout)."""
    ordered = sorted(candidates, key=lambda c: (c["complexity_k"], c["val_rmse"]))
    frontier: list[dict[str, Any]] = []
    best_rmse = float("inf")
    for cand in ordered:
        if cand["val_rmse"] < best_rmse - 1e-12:
            frontier.append(
                {
                    "id": cand["id"],
                    "complexity_k": cand["complexity_k"],
                    "val_rmse": cand["val_rmse"],
                    "holdout_rmse": cand["holdout_rmse"],
                    "expr": cand["expr"],
                }
            )
            best_rmse = cand["val_rmse"]
    return frontier


def _invariant_constant(candidate: dict[str, Any]) -> float | None:
    params = candidate.get("parameters")
    try:
        value = float(params["constant"]) if isinstance(params, dict) else None
    except (KeyError, TypeError, ValueError):
        return None
    return _num(value) if value is not None and math.isfinite(value) else None


def _validate_falsifier_tolerance(falsifier_tolerance: float | None) -> float | None:
    if falsifier_tolerance is None:
        return None
    if isinstance(falsifier_tolerance, bool):
        raise ConjectureError(f"falsifier_tolerance must be a finite positive number, got {falsifier_tolerance!r}.")
    try:
        tol_val = float(falsifier_tolerance)
    except (TypeError, ValueError) as exc:
        raise ConjectureError(f"falsifier_tolerance must be a finite positive number, got {falsifier_tolerance!r}.") from exc
    if not (math.isfinite(tol_val) and tol_val > 0.0):
        raise ConjectureError(f"falsifier_tolerance must be finite and > 0, got {falsifier_tolerance!r}.")
    return tol_val


def _invariant_surrogate_null(
    cleaned: list[dict[str, float]],
    train_len: int,
    predictors: list[str],
    anchor: str,
    others: list[str],
    best: dict[str, Any],
    seed: int,
    eval_invariant: Callable[[list[dict[str, float]], Callable[[dict[str, float]], float], float], tuple[float, float]],
    make_mono_fn: Callable[[dict[str, float]], Any],
    make_lin_fn: Callable[[dict[str, float]], Any],
    anchor_scale: float,
) -> float:
    rng = random.Random(seed)
    surrogate_cvs: list[float] = []
    for _ in range(20):
        shuffled_rows = [dict(r) for r in cleaned]
        for p in others:
            col_vals = [r[p] for r in cleaned]
            rng.shuffle(col_vals)
            for i, val in enumerate(col_vals):
                shuffled_rows[i][p] = val
        s_tr, s_ho = shuffled_rows[:train_len], shuffled_rows[train_len:]
        if best["family"] == "monomial_invariant":
            exps = {p: float(Fraction(best["exponents"][p])) for p in predictors}
            cv_s, _ = eval_invariant(s_ho, make_mono_fn(exps), 1e-12)
            if math.isfinite(cv_s):
                surrogate_cvs.append(cv_s)
        else:
            s_des = [[1.0] + [r[p] for p in others] for r in s_tr]
            s_rhs = [-r[anchor] for r in s_tr]
            s_b = _solve_linear(s_des, s_rhs)
            if s_b is not None:
                w_s = {anchor: 1.0, **{p: s_b[i + 1] for i, p in enumerate(others)}}
                cv_s, _ = eval_invariant(s_ho, make_lin_fn(w_s), anchor_scale)
                if math.isfinite(cv_s):
                    surrogate_cvs.append(cv_s)
    return statistics.median(surrogate_cvs) if surrogate_cvs else 1.0


def _build_invariant_payload(
    *,
    cleaned: list[dict[str, float]],
    train: list[dict[str, float]],
    holdout: list[dict[str, float]],
    predictors: list[str],
    units: dict[str, str] | None,
    source_ids: list[str] | None,
    sort_col: str,
    holdout_mode: str,
    raw_candidates: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    all_candidates: list[dict[str, Any]],
    best: dict[str, Any],
    null_cv: float,
    beats_null: bool,
    falsifier_at: dict[str, float] | None,
    falsifier_tolerance: float | None,
) -> dict[str, Any]:
    inv_warnings: list[str] = []
    ho_rmse = float(best["holdout_rmse"])
    explicit_tol = _validate_falsifier_tolerance(falsifier_tolerance)
    if explicit_tol is not None:
        falsifier_tol = explicit_tol
        tolerance_source = "explicit"
    else:
        falsifier_tol = max(ho_rmse * 3.0, 1e-6)
        tolerance_source = "auto"
    const_abs = 1.0
    best_params = best.get("parameters")
    if isinstance(best_params, dict):
        try:
            c = float(best_params.get("constant", 0.0))
        except (TypeError, ValueError):
            c = 0.0
        if c != 0.0 and math.isfinite(c):
            const_abs = abs(c)
    if const_abs > 0.0:
        ulp_rel = 100.0 * math.ulp(const_abs) / const_abs
        if falsifier_tol < ulp_rel:
            inv_warnings.append(
                f"Invariant falsifier tolerance {falsifier_tol:.3g} (relative SD) is below ~100 ULP of the "
                f"invariant constant ({const_abs:.6g}); the tolerance is at machine precision."
            )

    sort_min = min(r[sort_col] for r in cleaned)
    sort_max = max(r[sort_col] for r in cleaned)
    falsifier_point: dict[str, float] = {
        p: float(statistics.median(r[p] for r in train)) for p in predictors
    }
    falsifier_point[sort_col] = float(sort_max * 1.5 if sort_max > 0 else sort_max + 1.0)
    if falsifier_at:
        for fk, fv in falsifier_at.items():
            if fk not in predictors:
                raise ConjectureError(f"falsifier_at column {fk!r} is not in predictors {predictors!r}.")
            falsifier_point[fk] = float(fv)
    point_str = ", ".join(f"{p}={falsifier_point[p]:.4g}" for p in predictors)

    return {
        "target": "__invariant__",
        "predictors": list(predictors),
        "units": dict(units) if units is not None else None,
        "source_ids": [str(s).strip() for s in (source_ids or []) if str(s).strip()],
        "likelihood_scale": "invariant_relative_sd",
        "n_candidates_evaluated": len(raw_candidates),
        "sort_by": sort_col,
        "holdout_mode": holdout_mode,
        "train_count": len(train),
        "holdout_count": len(holdout),
        "null_holdout_rmse": _num(float(null_cv)),
        "beats_null": beats_null,
        "warnings": inv_warnings,
        "candidates": candidates,
        "all_candidates": all_candidates,
        "pareto_frontier": _pareto_frontier_internal(candidates),
        "falsifier_point": falsifier_point,
        "falsifier_struct": {
            "at": dict(falsifier_point),
            "predicted": _invariant_constant(best),
            "tolerance": _num(falsifier_tol),
            "tolerance_source": tolerance_source,
            "relative": True,
        },
        "falsifier_prediction": (
            f"Along an independent trajectory outside {sort_col} in [{sort_min:.4g}, {sort_max:.4g}] "
            f"(falsifier point: {point_str}), "
            f"invariant '{best['expr']}' must hold within relative SD <= {falsifier_tol:.4g}."
        ),
    }


def _discover_invariants(
    rows: list[dict[str, Any]],
    predictors: list[str],
    *,
    holdout_mode: str,
    holdout_fraction: float,
    sort_by: str | None,
    snap_rationals: bool,
    max_denom: int,
    seed: int,
    units: dict[str, str] | None = None,
    source_ids: list[str] | None = None,
    falsifier_at: dict[str, float] | None = None,
    falsifier_tolerance: float | None = None,
) -> dict[str, Any]:
    if len(predictors) < 2:
        raise ConjectureError("Invariant discovery (__invariant__) requires at least 2 predictor columns.")
    cleaned = _clean_rows(rows, predictors)
    train, holdout, sort_col = _split_train_holdout(
        cleaned,
        holdout_mode=holdout_mode,
        holdout_fraction=holdout_fraction,
        sort_by=sort_by,
        default_sort=predictors[0],
        seed=seed,
    )
    n_val = max(2, len(train) // 4) if len(train) >= 6 else 1
    train_sub, val_sub = train[: len(train) - n_val], train[len(train) - n_val :]

    def eval_invariant(
        dataset: list[dict[str, float]], fn: Callable[[dict[str, float]], float], scale_floor: float
    ) -> tuple[float, float]:
        vals = [fn(r) for r in dataset]
        if any(not math.isfinite(v) for v in vals):
            return float("inf"), 0.0
        mean_v = sum(vals) / len(vals)
        sd_v = math.sqrt(sum((v - mean_v) ** 2 for v in vals) / max(len(vals), 1))
        denom = max(abs(mean_v), scale_floor, 1e-12)
        return sd_v / denom, mean_v

    col_sds = [
        math.sqrt(sum((r[p] - sum(x[p] for x in train) / len(train)) ** 2 for r in train) / len(train))
        for p in predictors
    ]
    if max(col_sds) <= 1e-12:
        raise ConjectureError("All predictor columns have zero variance; no non-trivial invariant exists.")
    anchor_scale = max(col_sds[0], 1e-12)

    linear_dim_ok = True
    if units:
        parsed_dims = [parse_unit(units[p]) for p in predictors if p in units]
        if len(parsed_dims) == len(predictors) and len(set(parsed_dims)) > 1:
            linear_dim_ok = False

    raw_candidates: list[dict[str, Any]] = []
    # DIS-15 (documented anchor limitation): the linear and power-law invariant searches fix
    # predictors[0]'s weight at 1.0 (anchor), so only invariants that involve the first column are
    # discovered. Relations among the *other* columns (e.g. x2 + x3 = const with x1 unrelated) are
    # out of scope for this cheap pass; exponents are point estimates without a bootstrap CI.
    anchor = predictors[0]
    others = predictors[1:]

    # 1. Linear conservation fitted on train_sub for internal validation, refitted on full train for sealed holdout
    # Skipped when --units proves predictors have heterogeneous SI base dimensions (adding incompatible units is illegal).
    if linear_dim_ok:
        design_sub = [[1.0] + [r[p] for p in others] for r in train_sub]
        rhs_sub = [-r[anchor] for r in train_sub]
        beta_sub = _solve_linear(design_sub, rhs_sub)
        design_lin = [[1.0] + [r[p] for p in others] for r in train]
        rhs_lin = [-r[anchor] for r in train]
        beta_lin = _solve_linear(design_lin, rhs_lin)
    else:
        beta_sub = None
        beta_lin = None
    def _make_lin_fn(weights: dict[str, float]) -> Any:
        def _fn(row: dict[str, float]) -> float:
            return sum(weights[p] * row[p] for p in predictors)
        return _fn

    def _make_mono_fn(exps_f: dict[str, float]) -> Any:
        def _fn(row: dict[str, float]) -> float:
            return math.prod(row[p] ** exps_f[p] for p in predictors)
        return _fn

    if beta_sub is not None and beta_lin is not None:
        w_sub = {anchor: 1.0, **{p: beta_sub[i + 1] for i, p in enumerate(others)}}
        val_cv, _ = eval_invariant(val_sub, _make_lin_fn(w_sub), anchor_scale)
        weights_free = {anchor: 1.0, **{p: beta_lin[i + 1] for i, p in enumerate(others)}}
        tr_cv, tr_mean = eval_invariant(train, _make_lin_fn(weights_free), anchor_scale)
        ho_cv, _ = eval_invariant(holdout, _make_lin_fn(weights_free), anchor_scale)
        terms = [f"{_fmt_num(weights_free[p])} * {p}" if weights_free[p] != 1.0 else p for p in predictors if abs(weights_free[p]) > 1e-9]
        raw_candidates.append(
            {
                "family": "linear_invariant",
                "expr": f"{' + '.join(terms)} = {_fmt_num(tr_mean)}",
                "exponents": {},
                "parameters": {**{f"w_{p}": _num(weights_free[p]) for p in predictors}, "constant": _num(tr_mean)},
                "complexity_k": len(predictors),
                "_k_eff": float(len(predictors)),
                "train_bic": len(train) * math.log(max(tr_cv ** 2, 1e-30)) + len(predictors) * math.log(len(train)),
                "val_rmse": _num(val_cv),
                "holdout_rmse": _num(ho_cv),
                "holdout_r2": _num(max(0.0, 1.0 - ho_cv ** 2)),
            }
        )
        if snap_rationals:
            snapped_w: dict[str, Fraction] = {anchor: Fraction(1)}
            for i, p in enumerate(others):
                snapped_w[p] = Fraction(beta_lin[i + 1]).limit_denominator(max_denom)
            if any(snapped_w[p] != 0 for p in others):
                snapped_w_f = {p: float(snapped_w[p]) for p in predictors}
                val_cv_s, _ = eval_invariant(val_sub, _make_lin_fn(snapped_w_f), anchor_scale)
                tr_cv_s, tr_mean_s = eval_invariant(train, _make_lin_fn(snapped_w_f), anchor_scale)
                ho_cv_s, _ = eval_invariant(holdout, _make_lin_fn(snapped_w_f), anchor_scale)
                s_terms = [p if snapped_w[p] == 1 else f"({snapped_w[p]}) * {p}" for p in predictors if snapped_w[p] != 0]
                raw_candidates.append(
                    {
                        "family": "linear_invariant_rational",
                        "expr": f"{' + '.join(s_terms)} = {_fmt_num(tr_mean_s)}",
                        "exponents": {p: str(snapped_w[p]) for p in predictors},
                        "parameters": {"constant": _num(tr_mean_s)},
                        "complexity_k": 2,
                        "_k_eff": 1.5,
                        "train_bic": len(train) * math.log(max(tr_cv_s ** 2, 1e-30)) + 1.5 * math.log(len(train)),
                        "val_rmse": _num(val_cv_s),
                        "holdout_rmse": _num(ho_cv_s),
                        "holdout_r2": _num(max(0.0, 1.0 - ho_cv_s ** 2)),
                    }
                )

    # 2. Power-law product invariant on positive columns
    if all(r[p] > 0.0 for r in cleaned for p in predictors):
        seen_monomial_exps: set[tuple[tuple[str, str], ...]] = set()

        def _append_monomial(exps: dict[str, Fraction]) -> None:
            sig = tuple((p, str(exps[p])) for p in predictors)
            if sig in seen_monomial_exps or not any(exps[p] != 0 for p in others):
                return
            seen_monomial_exps.add(sig)
            exps_f = {p: float(exps[p]) for p in predictors}
            mono_fn = _make_mono_fn(exps_f)
            val_cv_p, _ = eval_invariant(val_sub, mono_fn, 1e-12)
            tr_cv_p, tr_mean_p = eval_invariant(train, mono_fn, 1e-12)
            ho_cv_p, _ = eval_invariant(holdout, mono_fn, 1e-12)
            if math.isfinite(tr_cv_p) and math.isfinite(ho_cv_p):
                raw_candidates.append(
                    {
                        "family": "monomial_invariant",
                        "expr": f"{_format_monomial(predictors, exps)} = {_fmt_num(tr_mean_p)}",
                        "exponents": {p: str(exps[p]) for p in predictors},
                        "parameters": {"constant": _num(tr_mean_p)},
                        "complexity_k": 2,
                        "_k_eff": 1.5,
                        "train_bic": len(train) * math.log(max(tr_cv_p ** 2, 1e-30)) + 1.5 * math.log(len(train)),
                        "val_rmse": _num(val_cv_p),
                        "holdout_rmse": _num(ho_cv_p),
                        "holdout_r2": _num(max(0.0, 1.0 - ho_cv_p ** 2)),
                    }
                )

        if units and all(p in units for p in predictors):
            try:
                pi_groups = buckingham_pi({p: units[p] for p in predictors}, target=anchor)
            except ConjectureError:
                pi_groups = []
            for grp in pi_groups:
                g_exps = {p: Fraction(grp["exponents"].get(p, "0")) for p in predictors}
                if g_exps.get(anchor, Fraction(0)) != 0:
                    norm_e = {p: g_exps[p] / g_exps[anchor] for p in predictors}
                    _append_monomial(norm_e)

        design_log = [[1.0] + [math.log(r[p]) for p in others] for r in train]
        rhs_log = [-math.log(r[anchor]) for r in train]
        beta_log = _solve_linear(design_log, rhs_log)
        if beta_log is not None and snap_rationals:
            snapped_e: dict[str, Fraction] = {anchor: Fraction(1)}
            for i, p in enumerate(others):
                snapped_e[p] = Fraction(beta_log[i + 1]).limit_denominator(max_denom)
            _append_monomial(snapped_e)

    if not raw_candidates:
        raise ConjectureError("No finite candidate invariants could be fitted on the supplied columns.")

    # Rank strictly by internal (val_rmse, train_bic, complexity_k) — never holdout!
    raw_candidates.sort(key=lambda c: (c["val_rmse"], c["train_bic"], c["complexity_k"]))
    all_candidates: list[dict[str, Any]] = []
    for i, cand in enumerate(raw_candidates, start=1):
        cand_clean = {k: v for k, v in cand.items() if not k.startswith("_")}
        cand_clean["id"] = f"C_INV_{i}"
        cand_clean["train_bic"] = _num(float(cand_clean["train_bic"]))
        all_candidates.append(cand_clean)
    candidates = all_candidates[:6]

    best = candidates[0]
    null_cv = _invariant_surrogate_null(
        cleaned, len(train), predictors, anchor, others, best, seed,
        eval_invariant, _make_mono_fn, _make_lin_fn, anchor_scale,
    )
    beats_null = bool(best["holdout_rmse"] < min(0.15, 0.2 * null_cv))
    return _build_invariant_payload(
        cleaned=cleaned,
        train=train,
        holdout=holdout,
        predictors=predictors,
        units=units,
        source_ids=source_ids,
        sort_col=sort_col,
        holdout_mode=holdout_mode,
        raw_candidates=raw_candidates,
        candidates=candidates,
        all_candidates=all_candidates,
        best=best,
        null_cv=null_cv,
        beats_null=beats_null,
        falsifier_at=falsifier_at,
        falsifier_tolerance=falsifier_tolerance,
    )


def _is_candidate_dimensionally_consistent(
    family: str,
    exps: dict[str, str],
    target: str,
    predictors: list[str],
    parsed_units: dict[str, tuple[Fraction, ...]] | None,
    involved_predictors: list[str] | None = None,
) -> bool | None:
    """Dimensional consistency for a fitted candidate, or None when the family has no
    dimensionless-exponent interpretation to evaluate (``not evaluated``, distinct from ``False``)."""
    if parsed_units is None:
        return None
    if family in ("buckingham_pi_monomial", "buckingham_pi_power"):
        return True
    t_vec = parsed_units[target]
    zero_vec = (Fraction(0),) * len(DIMENSIONS)
    if family == "null_constant":
        return t_vec == zero_vec

    # Monomial families: prod(p^e_p) must have exactly the target's base dimension (so the
    # leading constant is a pure dimensionless scale). shifted_power carries a real exponent
    # {col: -a}, so it is checked the same way as power_law.
    if family in ("power_law", "power_law_rational", "shifted_power", "power_affine"):
        if not exps:
            return False
        rhs_vec = list(zero_vec)
        for p, raw_e in exps.items():
            if p not in parsed_units:
                return False
            try:
                q_e = Fraction(raw_e)
            except (ValueError, ZeroDivisionError):
                return False
            p_vec = parsed_units[p]
            for d_idx in range(len(DIMENSIONS)):
                rhs_vec[d_idx] += q_e * p_vec[d_idx]
        return tuple(rhs_vec) == t_vec

    # Additive linear laws y = c0 + sum(c_i * x_i) are dimensionally homogeneous only when every
    # involved predictor carries the same base dimension as the target (add like quantities).
    if family in ("linear", "linear_2var"):
        involved = [p for p in exps if p in parsed_units]
        if not involved:
            return None
        return all(parsed_units[p] == t_vec for p in involved)

    # Logarithmic and quadratic polynomial families require dimensionless predictors: taking a
    # logarithm or summing x + x^2 of a dimensional quantity is dimensionally inconsistent.
    # When the predictor is dimensionless, return True if target is also dimensionless, else None.
    if family in ("log_affine", "iterated_log", "quadratic"):
        involved = [p for p in (involved_predictors or list(exps.keys())) if p in parsed_units]
        if not involved:
            return None
        if any(parsed_units[p] != zero_vec for p in involved):
            return False
        return True if t_vec == zero_vec else None

    # Families with no dimensionless-exponent interpretation (inverse_log, exponential,
    # rational_ratio) are genuinely "not evaluated" rather than "known inconsistent".
    return None


def _fit_log10_c0_from_exps(
    ds: list[dict[str, float]], ys: list[float], exps_map: dict[str, float]
) -> float | None:
    """Fit positive multiplicative constant c0 in log10 space for y = c0 * prod(x_p^e_p)."""
    if not ds or len(ys) != len(ds):
        return None
    if any(r[p] <= 0.0 for r in ds for p in exps_map) or any(y <= 0.0 for y in ys):
        return None
    total = 0.0
    for r, y in zip(ds, ys):
        log_z = sum(e * math.log10(r[p]) for p, e in exps_map.items())
        total += math.log10(y) - log_z
    mean_log_c0 = total / len(ds)
    try:
        c0 = 10.0 ** mean_log_c0
    except OverflowError:
        return None
    if not (math.isfinite(c0) and c0 > 0.0):
        return None
    return c0


def _make_log_scale_mono_pred(
    c0: float, exps_map: dict[str, float]
) -> Callable[[dict[str, float]], float]:
    """Predictor for y = c0 * prod(x_p^e_p) with positive domain guard and log10 overflow fallback."""
    log_c0 = math.log10(c0)

    def _pred(r: dict[str, float]) -> float:
        if any(r[p] <= 0.0 for p in exps_map):
            return float("nan")
        try:
            out = c0 * math.prod(r[p] ** e for p, e in exps_map.items())
        except OverflowError:
            out = float("inf")
        if math.isfinite(out) and out > 0.0:
            return out
        try:
            log_out = log_c0 + sum(e * math.log10(r[p]) for p, e in exps_map.items())
            return 10.0 ** log_out
        except OverflowError:
            return float("nan")

    return _pred



def _add_pi_candidates(
    *,
    pi_groups: list[dict[str, Any]] | None,
    cleaned: list[dict[str, float]],
    train: list[dict[str, float]],
    y_tr: list[float],
    target: str,
    predictors: list[str],
    is_log_scale: bool,
    snap_rationals: bool,
    max_denom: int,
    warnings_list: list[str],
    _row_weights: Callable[[list[dict[str, float]]], list[float] | None],
    evaluate_and_add: Callable[..., None],
) -> None:
    if pi_groups is not None:
        g0 = pi_groups[0]
        base_exps = {p: -Fraction(g0["exponents"][p]) for p in predictors}
        pi_required = [p for p in predictors if base_exps[p] != 0]
        # DIS-9: skip (never raise) the Pi families when a dimensionally required predictor has
        # non-positive values. The guard covers the full dataset (train + holdout) so non-positive
        # holdout rows are handled explicitly rather than surfacing later as a complex/ValueError.
        skip_pi = not all(r[p] > 0.0 for r in cleaned for p in pi_required)
        if skip_pi:
            warnings_list.append(
                "Dimensionally required predictor(s) contain non-positive values in train or holdout; "
                f"skipping Buckingham Pi families (required positive for {pi_required!r}). "
                "Other data-driven families are still evaluated."
            )

        def _fit_pi_mono(
            ds: list[dict[str, float]], ys: list[float]
        ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
            mono_str = _format_monomial(predictors, base_exps)
            if is_log_scale:
                exps_nz = {p: float(base_exps[p]) for p in predictors if base_exps[p] != 0}
                c0 = _fit_log10_c0_from_exps(ds, ys, exps_nz)
                if c0 is None:
                    return None
                pred_fn = _make_log_scale_mono_pred(c0, exps_nz)
            else:
                zs = [math.prod((r[p] ** float(base_exps[p])) if base_exps[p] != 0 else 1.0 for p in predictors) for r in ds]
                den = sum(z * z for z in zs)
                if den <= 1e-30:
                    return None
                c0 = sum(z * y for z, y in zip(zs, ys)) / den

                def _pi_mono_pred(r: dict[str, float], _c: float = c0) -> float:
                    return _c * math.prod((r[p] ** float(base_exps[p])) if base_exps[p] != 0 else 1.0 for p in predictors)

                pred_fn = _pi_mono_pred
            expr = f"{target} = {_fmt_num(c0)} * {mono_str}" if mono_str != "1" else f"{target} = {_fmt_num(c0)}"
            return (
                expr,
                pred_fn,
                {p: str(base_exps[p]) for p in predictors},
                {"c0": _num(c0)},
            )

        if not skip_pi:
            evaluate_and_add("buckingham_pi_monomial", _fit_pi_mono, complexity_k=2, k_eff=1.5)

        if not skip_pi and len(pi_groups) >= 2 and all(r[p] > 0.0 for r in train for p in predictors) and all(y > 0.0 for y in y_tr):
            pi_exps_list: list[dict[str, Fraction]] = []
            for g in pi_groups[1:]:
                ge = {p: Fraction(g["exponents"][p]) for p in predictors}
                # Only include pi groups whose log varies across train rows
                g_vals = [math.log(math.prod((r[p] ** float(ge[p])) if ge[p] != 0 else 1.0 for p in predictors)) for r in train]
                if max(g_vals) - min(g_vals) > 1e-12:
                    pi_exps_list.append(ge)

            if pi_exps_list:
                def _fit_pi_power(
                    ds: list[dict[str, float]], ys: list[float]
                ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
                    z_base = [math.prod((r[p] ** float(base_exps[p])) if base_exps[p] != 0 else 1.0 for p in predictors) for r in ds]
                    des = [
                        [1.0] + [math.log(math.prod((r[p] ** float(ge[p])) if ge[p] != 0 else 1.0 for p in predictors)) for ge in pi_exps_list]
                        for r in ds
                    ]
                    rhs = [math.log(y / z) for y, z in zip(ys, z_base)]
                    beta = _solve_linear(des, rhs, weights=_row_weights(ds))
                    if beta is None:
                        return None
                    tot: dict[str, Fraction] = dict(base_exps)
                    for gi, ge in enumerate(pi_exps_list):
                        qb = Fraction(beta[gi + 1]).limit_denominator(max_denom) if snap_rationals else Fraction(beta[gi + 1])
                        for p in predictors:
                            tot[p] += qb * ge[p]
                    if is_log_scale:
                        tot_nz = {p: float(tot[p]) for p in predictors if tot[p] != 0}
                        c0 = _fit_log10_c0_from_exps(ds, ys, tot_nz)
                        if c0 is None:
                            return None
                        pred_fn = _make_log_scale_mono_pred(c0, tot_nz)
                    else:
                        zt = [math.prod((r[p] ** float(tot[p])) if tot[p] != 0 else 1.0 for p in predictors) for r in ds]
                        d2 = sum(z * z for z in zt)
                        if d2 <= 1e-30:
                            return None
                        c0 = sum(z * y for z, y in zip(zt, ys)) / d2

                        def _pi_power_pred(
                            r: dict[str, float], _c: float = c0, _te: dict[str, Fraction] = tot
                        ) -> float:
                            return _c * math.prod((r[p] ** float(_te[p])) if _te[p] != 0 else 1.0 for p in predictors)

                        pred_fn = _pi_power_pred
                    mono2 = _format_monomial(predictors, tot)
                    return (
                        f"{target} = {_fmt_num(c0)} * {mono2}",
                        pred_fn,
                        {p: str(tot[p]) for p in predictors},
                        {"c0": _num(c0)},
                    )

                evaluate_and_add("buckingham_pi_power", _fit_pi_power, complexity_k=2, k_eff=2.0)



def _add_linear_quad_power_candidates(
    *,
    train: list[dict[str, float]],
    y_tr: list[float],
    target: str,
    predictors: list[str],
    free_predictors: list[str],
    is_log_scale: bool,
    snap_rationals: bool,
    max_denom: int,
    _row_weights: Callable[[list[dict[str, float]]], list[float] | None],
    evaluate_and_add: Callable[..., None],
) -> None:
    # B1 fix: ALWAYS evaluate data-driven families on varying predictors alongside Buckingham Pi families
    # 1. Linear models
    for p_col in free_predictors:
        def _make_lin(col: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
            def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                b = _solve_linear([[1.0, r[col]] for r in ds], ys, weights=_row_weights(ds))
                if b is None:
                    return None
                c0, c1 = b
                return (
                    f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * {col}",
                    (lambda r, a=c0, m=c1, k=col: a + m * r[k]),
                    {col: "1"},
                    {"c0": _num(c0), "c1": _num(c1)},
                )
            return _fit

        evaluate_and_add(
            "linear",
            _make_lin(p_col),
            complexity_k=2,
            k_eff=2.0,
            involved_predictors=[p_col],
        )

    if len(free_predictors) >= 2:
        for i in range(len(free_predictors)):
            for j in range(i + 1, min(len(free_predictors), i + 4)):
                p1, p2 = free_predictors[i], free_predictors[j]

                def _make_lin2(c_a: str, c_b: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
                    def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                        b = _solve_linear([[1.0, r[c_a], r[c_b]] for r in ds], ys, weights=_row_weights(ds))
                        if b is None:
                            return None
                        b0, b1, b2 = b
                        return (
                            f"{target} = {_fmt_num(b0)} + {_fmt_num(b1)} * {c_a} + {_fmt_num(b2)} * {c_b}",
                            (lambda r, x0=b0, x1=b1, x2=b2, ka=c_a, kb=c_b: x0 + x1 * r[ka] + x2 * r[kb]),
                            {c_a: "1", c_b: "1"},
                            {"c0": _num(b0), "c1": _num(b1), "c2": _num(b2)},
                        )
                    return _fit

                evaluate_and_add("linear_2var", _make_lin2(p1, p2), complexity_k=3, k_eff=3.0)

    # 1b. Quadratic models y = c0 + c1 * x + c2 * x^2 (valid for any finite predictor, including negative)
    if len(train) >= 12:
        for p_col in free_predictors:
            if len({r[p_col] for r in train}) < 4:
                continue

            def _make_quad(col: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
                def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                    if len({r[col] for r in ds}) < 3:
                        return None
                    try:
                        design = [[1.0, r[col], r[col] ** 2] for r in ds]
                    except OverflowError:
                        return None
                    b = _solve_linear(design, ys, weights=_row_weights(ds))
                    if b is None:
                        return None
                    c0, c1, c2 = b

                    def _pred(
                        r: dict[str, float],
                        a0: float = c0,
                        a1: float = c1,
                        a2: float = c2,
                        k: str = col,
                    ) -> float:
                        x_val = r[k]
                        return a0 + a1 * x_val + a2 * (x_val ** 2)

                    return (
                        f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * {col} + {_fmt_num(c2)} * {col}^2",
                        _pred,
                        {col: "2"},
                        {"c0": _num(c0), "c1": _num(c1), "c2": _num(c2)},
                    )

                return _fit

            evaluate_and_add(
                "quadratic",
                _make_quad(p_col),
                complexity_k=3,
                k_eff=3.0,
                involved_predictors=[p_col],
            )

    # 2. Power laws (positive domain on train — never peeks at holdout!)
    pos_y = all(y > 0.0 for y in y_tr)
    pos_preds = [p for p in free_predictors if all(r[p] > 0.0 for r in train)]
    if pos_y and pos_preds:
        subsets: list[list[str]] = [[p] for p in pos_preds]
        if len(pos_preds) >= 2:
            # DIS-15 (documented truncation): the multi-variable power law is limited to the first
            # 4 positive predictors to bound the combinatorial search for wide tables.
            subsets.append(pos_preds[:4])
        for sub_p in subsets:
            def _make_pl_free(cols: list[str]) -> Callable[[list[dict[str, float]], list[float]], Any]:
                def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                    b = _solve_linear(
                        [[1.0] + [math.log(r[p]) for p in cols] for r in ds],
                        [math.log(y) for y in ys],
                        weights=_row_weights(ds),
                    )
                    if b is None:
                        return None
                    alphas = [b[idx + 1] for idx in range(len(cols))]
                    if any(abs(a) > 12.0 for a in alphas):
                        return None
                    if is_log_scale:
                        exps_map = dict(zip(cols, alphas))
                        c0 = _fit_log10_c0_from_exps(ds, ys, exps_map)
                        if c0 is None:
                            return None
                        pred_fn = _make_log_scale_mono_pred(c0, exps_map)
                    else:
                        zs = [math.prod(r[p] ** a for p, a in zip(cols, alphas)) for r in ds]
                        den = sum(z * z for z in zs)
                        if den <= 1e-30:
                            return None
                        c0 = sum(z * y for z, y in zip(zs, ys)) / den

                        def _pl_free_pred(
                            r: dict[str, float], _c: float = c0, _cs: list[str] = cols, _al: list[float] = alphas
                        ) -> float:
                            return _c * math.prod(r[p] ** a for p, a in zip(_cs, _al))

                        pred_fn = _pl_free_pred
                    exp_terms = " * ".join(f"{p}^{_fmt_num(a)}" for p, a in zip(cols, alphas))
                    return (
                        f"{target} = {_fmt_num(c0)} * {exp_terms}",
                        pred_fn,
                        {p: _fmt_num(a) for p, a in zip(cols, alphas)},
                        {"c0": _num(c0)},
                    )
                return _fit

            k_free = 1 + len(sub_p)
            evaluate_and_add(
                "power_law",
                _make_pl_free(sub_p),
                complexity_k=k_free,
                k_eff=float(k_free),
                involved_predictors=list(sub_p),
            )

            if snap_rationals:
                b_tr_pl = _solve_linear(
                    [[1.0] + [math.log(r[p]) for p in sub_p] for r in train],
                    [math.log(y) for y in y_tr],
                    weights=_row_weights(train),
                )
                if b_tr_pl is not None:
                    seen_q: set[tuple[Fraction, ...]] = set()
                    denoms = sorted({min(4, max_denom), max_denom})
                    for d_lim in denoms:
                        q_vec = tuple(Fraction(b_tr_pl[idx + 1]).limit_denominator(d_lim) for idx in range(len(sub_p)))
                        if q_vec in seen_q:
                            continue
                        seen_q.add(q_vec)
                        snapped_map = {p: q for p, q in zip(sub_p, q_vec)}
                        active_map = {p: q for p, q in snapped_map.items() if q != 0 and abs(q) <= 12}
                        if not active_map:
                            continue

                        def _make_fixed_rational(
                            cols: list[str],
                            s_map: dict[str, Fraction],
                            act: dict[str, Fraction],
                        ) -> Callable[[list[dict[str, float]], list[float]], Any]:
                            full_exps = {p: s_map.get(p, Fraction(0)) for p in predictors}
                            mono_s = _format_monomial(list(act.keys()), act)
                            exp_dict = {p: str(full_exps[p]) for p in predictors if full_exps[p] != 0 or p in cols}

                            def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                                if is_log_scale:
                                    exps_map = {p: float(q) for p, q in act.items()}
                                    c0 = _fit_log10_c0_from_exps(ds, ys, exps_map)
                                    if c0 is None:
                                        return None
                                    pred_fn = _make_log_scale_mono_pred(c0, exps_map)
                                else:
                                    zs = [math.prod(r[p] ** float(q) for p, q in act.items()) for r in ds]
                                    den = sum(z * z for z in zs)
                                    if den <= 1e-30:
                                        return None
                                    c0 = sum(z * y for z, y in zip(zs, ys)) / den

                                    def _pl_rat_pred(
                                        r: dict[str, float], _c: float = c0, _a: dict[str, Fraction] = act
                                    ) -> float:
                                        return _c * math.prod(r[p] ** float(q) for p, q in _a.items())

                                    pred_fn = _pl_rat_pred
                                return (
                                    f"{target} = {_fmt_num(c0)} * {mono_s}",
                                    pred_fn,
                                    exp_dict,
                                    {"c0": _num(c0)},
                                )

                            return _fit

                        evaluate_and_add(
                            "power_law_rational",
                            _make_fixed_rational(sub_p, snapped_map, active_map),
                            complexity_k=2,
                            k_eff=2.0,
                        )



def _add_asymptotic_and_rational_candidates(
    *,
    train: list[dict[str, float]],
    target: str,
    free_predictors: list[str],
    pos_y: bool,
    is_log_scale: bool,
    snap_rationals: bool,
    max_denom: int,
    _row_weights: Callable[[list[dict[str, float]]], list[float] | None],
    evaluate_and_add: Callable[..., None],
) -> None:
    # 3. Shifted asymptotic, inverse-log, and exponential forms (checked on train/ds only!)
    for p_col in free_predictors:
        if all(r[p_col] > 0.0 for r in train):
            for alpha_q in (Fraction(1, 2), Fraction(1), Fraction(2)):
                def _make_shift(col: str, aq: Fraction) -> Callable[[list[dict[str, float]], list[float]], Any]:
                    af = float(aq)
                    lbl = f"-({aq})" if aq.denominator != 1 else f"-{aq.numerator}"

                    def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                        b = _solve_linear([[1.0, r[col] ** (-af)] for r in ds], ys, weights=_row_weights(ds))
                        if b is None:
                            return None
                        c0, c1 = b
                        return (
                            f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * {col}^{lbl}",
                            (lambda r, a=c0, m=c1, k=col, e=af: a + m * ((r[k] ** (-e)) if r[k] > 0.0 else float("nan"))),
                            {col: str(-aq)},
                            {"c0": _num(c0), "c1": _num(c1)},
                        )
                    return _fit

                evaluate_and_add("shifted_power", _make_shift(p_col, alpha_q), complexity_k=3, k_eff=2.5)

            def _make_power_affine(
                col: str,
            ) -> Callable[[list[dict[str, float]], list[float]], tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None]:
                def _fit(
                    ds: list[dict[str, float]], ys: list[float]
                ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
                    fitted = _search_power_affine_exponent(
                        [r[col] for r in ds],
                        ys,
                        snap_rationals=snap_rationals,
                        max_denom=max_denom,
                    )
                    if fitted is None:
                        return None
                    exp_p, c0, c1, snapped_q = fitted
                    exp_lbl = str(snapped_q) if snapped_q is not None else f"{exp_p:.4g}"
                    exp_dict_val = str(snapped_q) if snapped_q is not None else _fmt_num(exp_p)
                    return (
                        f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * {col}^({exp_lbl})",
                        _make_power_affine_fn(c0, c1, exp_p, col),
                        {col: exp_dict_val},
                        {"c0": _num(c0), "c1": _num(c1), "p": _num(exp_p)},
                    )
                return _fit

            evaluate_and_add(
                "power_affine",
                _make_power_affine(p_col),
                complexity_k=3,
                k_eff=3.5,
                involved_predictors=[p_col],
            )

        if all(r[p_col] > 1.05 for r in train):
            def _make_invlog(col: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
                def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                    b = _solve_linear([[1.0, 1.0 / math.log(r[col])] for r in ds], ys, weights=_row_weights(ds))
                    if b is None:
                        return None
                    c0, c1 = b
                    return (
                        f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} / ln({col})",
                        (lambda r, a=c0, m=c1, k=col: a + m / math.log(r[k]) if r[k] > 1.0 else float("nan")),
                        {},
                        {"c0": _num(c0), "c1": _num(c1)},
                    )
                return _fit

            evaluate_and_add("inverse_log", _make_invlog(p_col), complexity_k=2, k_eff=2.25)

        if all(r[p_col] > 0.0 for r in train):
            log_tr = [math.log(r[p_col]) for r in train]
            mean_log_tr = sum(log_tr) / len(log_tr)
            var_log_tr = sum((v - mean_log_tr) ** 2 for v in log_tr) / len(log_tr)
            if var_log_tr > 1e-12:
                def _make_log_affine(
                    col: str,
                ) -> Callable[[list[dict[str, float]], list[float]], tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None]:
                    def _fit(
                        ds: list[dict[str, float]], ys: list[float]
                    ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
                        if any(r[col] <= 0.0 for r in ds):
                            return None
                        lvals = [math.log(r[col]) for r in ds]
                        ml = sum(lvals) / len(lvals)
                        if sum((v - ml) ** 2 for v in lvals) / len(lvals) <= 1e-12:
                            return None
                        b = _solve_linear([[1.0, lv] for lv in lvals], ys, weights=_row_weights(ds))
                        if b is None:
                            return None
                        c0, c1 = b
                        return (
                            f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * ln({col})",
                            _make_log_affine_fn(c0, c1, col),
                            {},
                            {"c0": _num(c0), "c1": _num(c1)},
                        )
                    return _fit

                evaluate_and_add(
                    "log_affine",
                    _make_log_affine(p_col),
                    complexity_k=2,
                    k_eff=2.25,
                    involved_predictors=[p_col],
                )

        if all(r[p_col] > 1.0 + 1e-12 for r in train):
            ll_tr = [math.log(math.log(r[p_col])) for r in train]
            mean_ll_tr = sum(ll_tr) / len(ll_tr)
            var_ll_tr = sum((v - mean_ll_tr) ** 2 for v in ll_tr) / len(ll_tr)
            if var_ll_tr > 1e-12:
                def _make_iterated_log(
                    col: str,
                ) -> Callable[[list[dict[str, float]], list[float]], tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None]:
                    def _fit(
                        ds: list[dict[str, float]], ys: list[float]
                    ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
                        if any(r[col] <= 1.0 + 1e-12 for r in ds):
                            return None
                        llvals = [math.log(math.log(r[col])) for r in ds]
                        mll = sum(llvals) / len(llvals)
                        if sum((v - mll) ** 2 for v in llvals) / len(llvals) <= 1e-12:
                            return None
                        b = _solve_linear([[1.0, llv] for llv in llvals], ys, weights=_row_weights(ds))
                        if b is None:
                            return None
                        c0, c1 = b
                        return (
                            f"{target} = {_fmt_num(c0)} + {_fmt_num(c1)} * ln(ln({col}))",
                            _make_iterated_log_fn(c0, c1, col),
                            {},
                            {"c0": _num(c0), "c1": _num(c1)},
                        )
                    return _fit

                evaluate_and_add(
                    "iterated_log",
                    _make_iterated_log(p_col),
                    complexity_k=2,
                    k_eff=2.25,
                    involved_predictors=[p_col],
                )

        if pos_y:
            def _make_exp(col: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
                def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                    b = _solve_linear([[1.0, r[col]] for r in ds], [math.log(y) for y in ys], weights=_row_weights(ds))
                    if b is None:
                        return None
                    c1 = b[1]
                    if any(abs(c1 * r[col]) > 50.0 for r in ds):
                        return None
                    if is_log_scale:
                        c0_log = sum(math.log(y) - c1 * r[col] for r, y in zip(ds, ys)) / len(ds)
                        try:
                            c0 = math.exp(c0_log)
                        except OverflowError:
                            return None
                        if not (math.isfinite(c0) and c0 > 0.0):
                            return None
                    else:
                        zs = [math.exp(c1 * r[col]) for r in ds]
                        de = sum(z * z for z in zs)
                        if de <= 1e-30:
                            return None
                        c0 = sum(z * y for z, y in zip(zs, ys)) / de
                    return (
                        f"{target} = {_fmt_num(c0)} * exp({_fmt_num(c1)} * {col})",
                        (lambda r, a=c0, m=c1, k=col: a * math.exp(m * r[k]) if abs(m * r[k]) < 300.0 else float("inf")),
                        {},
                        {"c0": _num(c0), "c1": _num(c1)},
                    )
                return _fit

            evaluate_and_add("exponential", _make_exp(col=p_col), complexity_k=2, k_eff=2.25)

    # 4. Rational ratios y = (c0 + c1 * x_i) / (1 + c2 * x_j) (checked on ds only!)
    # DIS-15 (documented truncation): restricted to the first 3 predictors to bound the O(P^2) search.
    for p1 in free_predictors[:3]:
        for p2 in free_predictors[:3]:
            def _make_rat(ca: str, cb: str) -> Callable[[list[dict[str, float]], list[float]], Any]:
                def _fit(ds: list[dict[str, float]], ys: list[float]) -> Any:
                    b = _solve_linear([[1.0, r[ca], -y * r[cb]] for r, y in zip(ds, ys)], ys, weights=_row_weights(ds))
                    if b is None:
                        return None
                    c0, c1, c2 = b
                    # M5: reject the degenerate denominator (1 + 0*x) so a ~0 c2 never yields a
                    # nominally "rational" law that is really just a linear numerator.
                    if abs(c2) < 1e-12:
                        return None
                    if any(abs(1.0 + c2 * r[cb]) <= 0.15 for r in ds):
                        return None
                    return (
                        f"{target} = ({_fmt_num(c0)} + {_fmt_num(c1)} * {ca}) / (1 + {_fmt_num(c2)} * {cb})",
                        (lambda r, x0=c0, x1=c1, x2=c2, ka=ca, kb=cb: (x0 + x1 * r[ka]) / (1.0 + x2 * r[kb]) if abs(1.0 + x2 * r[kb]) > 1e-12 else float("inf")),
                        {},
                        {"c0": _num(c0), "c1": _num(c1), "c2": _num(c2)},
                    )
                return _fit

            evaluate_and_add("rational_ratio", _make_rat(p1, p2), complexity_k=3, k_eff=3.0, denom_col=p2)



def _select_and_diagnose_candidates(
    *,
    raw_candidates: list[dict[str, Any]],
    cleaned: list[dict[str, float]],
    train: list[dict[str, float]],
    target: str,
    predictors: list[str],
    sort_col: str,
    holdout_mode: str,
    is_log_scale: bool,
    score_y_all: list[float],
    null_val_bic: float,
    null_val_rmse: float,
    null_holdout_rmse: float,
    falsifier_at: dict[str, float] | None,
    warnings_list: list[str],
) -> dict[str, Any]:
    raw_non_null = [c for c in raw_candidates if c["family"] != "null_constant"]
    n_candidates_evaluated = len(raw_non_null)
    if n_candidates_evaluated <= 1:
        warnings_list.append(
            f"Only {n_candidates_evaluated} non-null candidate model was evaluated; multiplicity penalty is uninformative."
        )

    # Rank strictly using out-of-fold cross-validation BIC inside train — NEVER holdout (P-02)!
    # When --units is given, prefer dimensionally_consistent=True among tied/near-tied complexity models.
    seen_expr: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for c in sorted(
        raw_candidates,
        key=lambda item: (
            item["_val_bic"],
            0 if item.get("dimensionally_consistent") else 1,
            item["complexity_k"],
            item["train_bic"],
        ),
    ):
        if c["expr"] in seen_expr or any(_same_predictions(c, kept) for kept in deduped):
            continue  # the same model written twice (e.g. linear on lnN and log_affine on N) is ranked once
        seen_expr.add(c["expr"])
        deduped.append(c)

    non_null_ranked = [c for c in deduped if c["family"] != "null_constant"]
    # Multiplicity-adjusted threshold: Kass-Raftery 6.0 + 2 * ln(M_evaluated), evaluated ONLY on the #1 blind winner.
    # DIS-7: the BIC margin is applied to the out-of-fold `_val_bic` (the quantity the winner is
    # actually ranked on), not the in-sample `train_bic` (which is systematically lower/optimistic).
    bic_margin = 6.0 + 2.0 * math.log(max(1, n_candidates_evaluated))
    beats_null = False
    if non_null_ranked:
        winner = non_null_ranked[0]
        if (
            bool(winner.get("holdout_valid", True))
            and (null_val_bic - float(winner["_val_bic"])) >= bic_margin
            and float(winner["val_rmse"]) < null_val_rmse
            and float(winner["holdout_rmse"]) < 0.95 * null_holdout_rmse
            and float(winner["holdout_r2"]) > 0.10
        ):
            beats_null = True

    ordered_final = (
        ([non_null_ranked[0]] + [c for c in deduped if c is not non_null_ranked[0]])
        if beats_null and non_null_ranked
        else deduped
    )

    top_pred_fn = ordered_final[0].get("_pred_fn")
    top_denom_col = ordered_final[0].get("_denom_col")
    all_candidates: list[dict[str, Any]] = []
    for idx, c in enumerate(ordered_final, start=1):
        clean_c = {k: v for k, v in c.items() if not k.startswith("_")}
        clean_c["id"] = f"C_LAW_{idx}"
        all_candidates.append(clean_c)
    candidates = all_candidates[:8]

    top = candidates[0]
    for cand in candidates:
        if cand["family"] != "power_affine":
            continue
        size = abs(float((cand.get("parameters") or {}).get("p", 0.0)))
        edge = next((b for b in (_POWER_AFFINE_FLOOR, _POWER_AFFINE_CEIL) if abs(size - b) < 1e-3), None)
        if edge is not None:
            cand["boundary_exponent"] = True  # every such candidate is marked; only a winner raises the warning
        if edge is not None and cand["id"] == top["id"]:
            warnings_list.append(
                f"boundary_exponent: {cand['id']} ('{cand['expr']}') has |p| = {size:.4g} on the search limit {edge:g}; "
                "the exponent is not identified. Compare the logarithmic family (ln(x) or ln(ln(x))) instead of "
                "reading it as a power law."
            )

    windowed_drift = _compute_windowed_drift(train, sort_col, target, ordered_final[0])
    log_fits = [c for c in raw_candidates if c["family"] in ("log_affine", "iterated_log")]
    best_log = min(log_fits, key=lambda c: c["_val_bic"], default=None)
    windowed_drift_log = _compute_windowed_drift(train, sort_col, target, best_log)
    if "relative_drift_pct" in windowed_drift and abs(float(windowed_drift["relative_drift_pct"])) >= 5.0:
        warnings_list.append(
            f"Winning {windowed_drift['family']} slope drifts by {windowed_drift['relative_drift_pct']:+.1f}% "
            f"between first half ({windowed_drift['first_half_slope']:.4g}) and second half "
            f"({windowed_drift['second_half_slope']:.4g}) of training data; asymptotic constant may not have converged."
        )

    mean_abs_score_y = sum(abs(v) for v in score_y_all) / len(score_y_all)
    # Warn if another evaluated candidate beats the CV-selected winner on holdout without leaking holdout into ranking.
    valid_others = [
        c for c in candidates
        if c["id"] != top["id"] and bool(c.get("holdout_valid", True))
    ]
    if valid_others and float(top["holdout_rmse"]) > 1e-12 * max(mean_abs_score_y, 1e-30):
        best_ho = min(valid_others, key=lambda c: float(c["holdout_rmse"]))
        if float(best_ho["holdout_rmse"]) < float(top["holdout_rmse"]) * 0.99:
            warnings_list.append(
                f"Selected winner {top['id']} ({top['family']}) has holdout_rmse={float(top['holdout_rmse']):.4g}, "
                f"worse than {best_ho['id']} ({best_ho['family']}, holdout_rmse={float(best_ho['holdout_rmse']):.4g}); "
                "ranking remains fixed by training CV BIC without holdout leakage."
            )

    # D1: a holdout RMSE at machine precision relative to the target scale means the model
    # memorized the data (circular discovery), not a real generalization.
    if float(top["holdout_rmse"]) / max(mean_abs_score_y, 1e-30) < 1e-10:
        scale_lbl = "mean|log10(y)|" if is_log_scale else "mean|y|"
        warnings_list.append(
            f"Top candidate holdout RMSE ({top['holdout_rmse']:.3g}) is below 1e-10 of the target scale "
            f"({scale_lbl}={mean_abs_score_y:.3g}); this is a machine-precision fit and likely circular discovery."
        )
    min_sort = min(r[sort_col] for r in cleaned)
    max_sort = max(r[sort_col] for r in cleaned)
    next_regime = max_sort * 1.5 if max_sort > 0 else max_sort + 1.0
    falsifier_point: dict[str, float] = {
        p: float(statistics.median(r[p] for r in train)) for p in predictors
    }
    falsifier_point[sort_col] = float(next_regime)
    if falsifier_at:
        for fk, fv in falsifier_at.items():
            if fk not in predictors:
                raise ConjectureError(f"falsifier_at column {fk!r} is not in predictors {predictors!r}.")
            falsifier_point[fk] = float(fv)

    # Warn if a winning rational_ratio candidate has a finite pole inside/near the observed range or above observed min.
    if top["family"] == "rational_ratio" and isinstance(top_denom_col, str) and top_denom_col in cleaned[0]:
        c2_val = float(top["parameters"].get("c2", 0.0))
        if abs(c2_val) > 1e-12:
            x_pole = -1.0 / c2_val
            x_obs_min = min(r[top_denom_col] for r in cleaned)
            x_obs_max = max(r[top_denom_col] for r in cleaned)
            x_span = max(x_obs_max - x_obs_min, 1e-12)
            falsifier_x = falsifier_point.get(top_denom_col, x_obs_max)
            lo_bound = min(x_obs_min - 2.0 * x_span, falsifier_x)
            hi_bound = max(x_obs_max + 2.0 * x_span, falsifier_x)
            if lo_bound <= x_pole <= hi_bound or x_pole > 0.0:
                if x_pole > 0.0:
                    pole_note = (
                        f"(positive pole above observed min {x_obs_min:.4g})"
                        if x_pole > x_obs_min
                        else "(positive pole)"
                    )
                    warnings_list.append(
                        f"Winning rational_ratio candidate {top['id']} has a finite pole at "
                        f"{top_denom_col} = {x_pole:.4g} {pole_note}, "
                        "which can diverge on extrapolation and limits asymptotic extrapolation."
                    )
                else:
                    warnings_list.append(
                        f"Winning rational_ratio candidate {top['id']} has a finite pole at "
                        f"{top_denom_col} = {x_pole:.4g}, which can diverge on extrapolation."
                    )

    second_best_family: str | None = str(candidates[1]["family"]) if len(candidates) >= 2 else None
    delta_bic_vs_second: float | None = None
    if len(ordered_final) >= 2:
        raw_delta = float(ordered_final[1]["_val_bic"]) - float(ordered_final[0]["_val_bic"])
        if math.isfinite(raw_delta):
            delta_bic_vs_second = _num(raw_delta)

    monotone_tail_baseline_note: str | None = None
    if holdout_mode == "tail" and beats_null and len(candidates) >= 2:
        ordered_cleaned = sorted(cleaned, key=lambda r: r[sort_col])
        y_sorted = [r[target] for r in ordered_cleaned]
        if len(set(y_sorted)) >= 8:
            y_inc = all(y_sorted[i] <= y_sorted[i + 1] for i in range(len(y_sorted) - 1))
            y_dec = all(y_sorted[i] >= y_sorted[i + 1] for i in range(len(y_sorted) - 1))
            if y_inc or y_dec:
                delta_str = f"{delta_bic_vs_second:.4g}" if delta_bic_vs_second is not None else "n/a"
                monotone_tail_baseline_note = (
                    f"Note: beats_null against a constant mean is a weak baseline on a monotone tail; "
                    f"compare runner-up {second_best_family} (delta_bic={delta_str})."
                )
                warnings_list.append(monotone_tail_baseline_note)

    return {
        "n_candidates_evaluated": n_candidates_evaluated,
        "beats_null": beats_null,
        "ordered_final": ordered_final,
        "top_pred_fn": top_pred_fn,
        "all_candidates": all_candidates,
        "candidates": candidates,
        "top": top,
        "windowed_drift": windowed_drift,
        "windowed_drift_log": windowed_drift_log,
        "second_best_family": second_best_family,
        "delta_bic_vs_second": delta_bic_vs_second,
        "monotone_tail_baseline_note": monotone_tail_baseline_note,
        "falsifier_point": falsifier_point,
        "min_sort": min_sort,
        "max_sort": max_sort,
    }


def _build_discovery_payload(
    *,
    sel: dict[str, Any],
    train: list[dict[str, float]],
    holdout: list[dict[str, float]],
    target: str,
    predictors: list[str],
    units: dict[str, str] | None,
    source_ids: list[str] | None,
    sort_col: str,
    holdout_mode: str,
    is_log_scale: bool,
    score_y_all: list[float],
    null_train_bic: float,
    null_val_rmse: float,
    null_holdout_rmse: float,
    explicit_tol: float | None,
    se_col: str | None,
    noise_floor_se: float | None,
    warnings_list: list[str],
) -> dict[str, Any]:
    n_candidates_evaluated = sel["n_candidates_evaluated"]
    beats_null = sel["beats_null"]
    top_pred_fn = sel["top_pred_fn"]
    all_candidates = sel["all_candidates"]
    candidates = sel["candidates"]
    top = sel["top"]
    windowed_drift = sel["windowed_drift"]
    windowed_drift_log = sel["windowed_drift_log"]
    second_best_family = sel["second_best_family"]
    delta_bic_vs_second = sel["delta_bic_vs_second"]
    monotone_tail_baseline_note = sel["monotone_tail_baseline_note"]
    falsifier_point = sel["falsifier_point"]
    min_sort = sel["min_sort"]
    max_sort = sel["max_sort"]
    point_str = ", ".join(f"{p}={falsifier_point[p]:.4g}" for p in predictors)
    pred_note = ""
    predicted: float | None = None
    tolerance_source = "explicit" if explicit_tol is not None else "auto"
    if explicit_tol is not None:
        falsifier_tol = explicit_tol
    else:
        falsifier_tol = max(float(top["holdout_rmse"]) * 3.0, 1e-6) if is_log_scale else float(top["holdout_rmse"]) * 3.0
    if callable(top_pred_fn):
        try:
            y_f = float(top_pred_fn(falsifier_point))
            if math.isfinite(y_f) and (not is_log_scale or y_f > 0.0):
                pred_note = f"{target} ≈ {y_f:.6g} with "
                predicted = y_f
                if is_log_scale:
                    log_y_f = math.log10(y_f)
                    if abs(log_y_f) > 0.0 and falsifier_tol < 100.0 * math.ulp(abs(log_y_f)):
                        warnings_list.append(
                            f"Falsifier tolerance {falsifier_tol:.3g} is below ~100 ULP of log10({y_f:.6g}); "
                            "the tolerance is at machine precision."
                        )
                else:
                    if tolerance_source == "auto":
                        # N3: RELATIVE tolerance floor scaled by the predicted magnitude, never an absolute
                        # 1e-4 (unit-dependent and physically meaningless).
                        falsifier_tol = max(float(top["holdout_rmse"]) * 3.0, 1e-6 * abs(y_f))
                    if abs(y_f) > 0.0 and falsifier_tol < 100.0 * math.ulp(abs(y_f)):
                        warnings_list.append(
                            f"Falsifier tolerance {falsifier_tol:.3g} is below ~100 ULP of the predicted value "
                            f"({y_f:.6g}); the tolerance is at machine precision."
                        )
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            pred_note = ""
    if tolerance_source == "auto" and len(score_y_all) >= 2:
        q1, _, q3 = statistics.quantiles(score_y_all, n=4)
        iqr_y = q3 - q1
        if math.isfinite(iqr_y) and iqr_y > 0.0 and falsifier_tol > iqr_y:
            warnings_list.append(
                f"Auto-computed falsifier tolerance ({falsifier_tol:.4g}) exceeds the target interquartile range "
                f"({iqr_y:.4g}); pass --tolerance to seal a domain-meaningful threshold."
            )
    f_sort_val = falsifier_point[sort_col]
    if min_sort <= f_sort_val <= max_sort:
        regime_note = f"(within observed {sort_col} range [{min_sort:.4g}, {max_sort:.4g}])"
    elif f_sort_val < min_sort:
        regime_note = f"(below observed {sort_col} min {min_sort:.4g})"
    else:
        regime_note = f"(beyond observed {sort_col} max {max_sort:.4g})"
    tol_label = "max_log10_abs_error" if is_log_scale else "max_abs_error"
    falsifier = (
        f"At ({point_str}) {regime_note}, "
        f"candidate {top['id']} ('{top['expr']}') must predict {pred_note}"
        f"{tol_label} <= {falsifier_tol:.4g}."
    )
    falsifier_struct: dict[str, Any] = {
        "at": dict(falsifier_point),
        "predicted": None if predicted is None else _num(predicted),
        "tolerance": _num(falsifier_tol),
        "tolerance_source": tolerance_source,
        "relative": False,
    }
    if is_log_scale:
        falsifier_struct["scale"] = "log10"
    clean_source_ids = [str(s).strip() for s in (source_ids or []) if str(s).strip()]
    out_payload: dict[str, Any] = {
        "target": target,
        "predictors": list(predictors),
        "units": dict(units) if units is not None else None,
        "source_ids": clean_source_ids,
        "likelihood_scale": "multiplicative_log10_y" if is_log_scale else "additive_gaussian_y",
        "n_candidates_evaluated": n_candidates_evaluated,
        "sort_by": sort_col,
        "holdout_mode": holdout_mode,
        "train_count": len(train),
        "holdout_count": len(holdout),
        "null_train_bic": _num(null_train_bic),
        "null_val_rmse": _num(null_val_rmse),
        "null_holdout_rmse": _num(null_holdout_rmse),
        "beats_null": beats_null,
        "windowed_drift": windowed_drift,
        "windowed_drift_log": windowed_drift_log,
        "second_best_family": second_best_family,
        "delta_bic_vs_second": delta_bic_vs_second,
        "monotone_tail_baseline_note": monotone_tail_baseline_note,
        "warnings": warnings_list,
        "candidates": candidates,
        "all_candidates": all_candidates,
        "pareto_frontier": _pareto_frontier_internal(candidates),
        "falsifier_point": falsifier_point,
        "falsifier_prediction": falsifier,
        "falsifier_struct": falsifier_struct,
    }
    if se_col is not None:
        out_payload["se_col"] = se_col
        out_payload["noise_floor_se"] = _num(noise_floor_se) if noise_floor_se is not None else None
    return out_payload


def discover_laws(
    rows: list[dict[str, float]],
    target: str,
    predictors: list[str],
    *,
    units: dict[str, str] | None = None,
    holdout_mode: str = "tail",
    holdout_fraction: float = 0.25,
    sort_by: str | None = None,
    snap_rationals: bool = True,
    max_denom: int = 8,
    seed: int = 0,
    source_ids: list[str] | None = None,
    falsifier_at: dict[str, float] | None = None,
    scale: str = "linear",
    falsifier_tolerance: float | None = None,
    se_col: str | None = None,
) -> dict[str, Any]:
    """Discover parsimonious candidate laws using internal validation inside train and a single sealed holdout check."""
    if scale not in ("linear", "log"):
        raise ConjectureError(f"Unsupported scale {scale!r}; use 'linear' or 'log'.")
    explicit_tol = _validate_falsifier_tolerance(falsifier_tolerance)
    if not predictors:
        raise ConjectureError("predictors must contain at least one column name.")
    if target == "__invariant__":
        if scale != "linear":
            raise ConjectureError("Cannot use --scale log with __invariant__ discovery.")
        return _discover_invariants(
            rows,
            predictors,
            holdout_mode=holdout_mode,
            holdout_fraction=holdout_fraction,
            sort_by=sort_by,
            snap_rationals=snap_rationals,
            max_denom=max_denom,
            seed=seed,
            units=units,
            source_ids=source_ids,
            falsifier_at=falsifier_at,
            falsifier_tolerance=explicit_tol,
        )
    if target in predictors:
        raise ConjectureError(f"target {target!r} cannot also appear in predictors.")
    if se_col is not None:
        if se_col == target or se_col in predictors:
            raise ConjectureError(f"se_col {se_col!r} cannot equal target or appear in predictors.")

    all_cols = list(predictors) + [target]
    clean_cols = list(all_cols)
    if sort_by and sort_by not in clean_cols:
        clean_cols.append(sort_by)
    if se_col and se_col not in clean_cols:
        clean_cols.append(se_col)
    cleaned = _clean_rows(rows, clean_cols)
    noise_floor_se: float | None = None
    if se_col is not None:
        se_vals = [r[se_col] for r in cleaned]
        if any(not math.isfinite(v) or v <= 0.0 for v in se_vals):
            raise ConjectureError(f"se_col {se_col!r} must contain strictly positive finite standard errors.")
        noise_floor_se = float(statistics.median(se_vals))

    def _row_weights(ds: list[dict[str, float]]) -> list[float] | None:
        if se_col is None:
            return None
        return [1.0 / (r[se_col] ** 2) for r in ds]
    is_log_scale = scale == "log"
    if is_log_scale and not all(r[target] > 0.0 for r in cleaned):
        raise ConjectureError("Cannot use --scale log when target contains non-positive values.")
    y_all = [r[target] for r in cleaned]
    # DIS-12: use the same RELATIVE zero-variance threshold as the predictor guard below.
    if max(y_all) - min(y_all) <= 1e-15 * max(1.0, abs(y_all[0])):
        raise ConjectureError(f"Target column {target!r} has zero variance.")

    pi_groups: list[dict[str, Any]] | None = None
    parsed_units: dict[str, tuple[Fraction, ...]] | None = None
    if units is not None:
        missing_u = [c for c in all_cols if c not in units]
        if missing_u:
            raise UnitError(f"Missing unit specification for column(s): {', '.join(missing_u)}.")
        parsed_units = {c: parse_unit(units[c]) for c in all_cols}
        pred_units = {p: units[p] for p in predictors}
        pi_groups = buckingham_pi(pred_units, target=f"{target}={units[target]}")

    train, holdout, sort_col = _split_train_holdout(
        cleaned,
        holdout_mode=holdout_mode,
        holdout_fraction=holdout_fraction,
        sort_by=sort_by,
        default_sort=predictors[0],
        seed=seed,
    )
    warnings_list: list[str] = []
    if holdout_mode == "random" and sort_col in cleaned[0]:
        sort_seq = [r[sort_col] for r in cleaned]
        n_distinct_sort = len(set(sort_seq))
        is_mono_inc = all(sort_seq[i] <= sort_seq[i + 1] for i in range(len(sort_seq) - 1))
        is_mono_dec = all(sort_seq[i] >= sort_seq[i + 1] for i in range(len(sort_seq) - 1))
        if (is_mono_inc or is_mono_dec) and n_distinct_sort >= 8:
            warnings_list.append(
                f"holdout_mode='random' on monotonically ordered data ('{sort_col}') "
                "interpolates within the observed range and can accept wrong scaling laws; "
                "use --holdout-mode tail to test extrapolation."
            )
    if len(train) < 10:
        warnings_list.append(
            f"Small training partition (train_count={len(train)}, fewer than 10 rows; holdout_count={len(holdout)}); "
            f"cross-validation and holdout metrics have high sampling variance."
        )

    varying_predictors: list[str] = []
    for p in predictors:
        p_vals = [r[p] for r in train]
        if max(p_vals) - min(p_vals) <= 1e-15 * max(1.0, abs(p_vals[0])):
            warnings_list.append(
                f"Predictor {p!r} has zero variance on the training partition; its exponent cannot be identified from data alone (only by dimensional constraint)."
            )
        else:
            varying_predictors.append(p)
    # DIS-3: never re-include constant predictors. If nothing varies, fit only the null model
    # (and the dimensional Pi families when --units is given) instead of emitting spurious slopes.
    if not varying_predictors:
        warnings_list.append(
            "All predictors have zero variance on the training partition; only the null model "
            "(and dimensional Pi families, if --units is given) will be fitted."
        )
    free_predictors = list(varying_predictors)

    n_folds = min(5, max(2, len(train) // 2))
    folds: list[tuple[list[dict[str, float]], list[float], list[dict[str, float]], list[int]]] = []
    for fi in range(n_folds):
        lo = (fi * len(train)) // n_folds
        hi = ((fi + 1) * len(train)) // n_folds
        if hi <= lo:
            continue
        f_tr = train[:lo] + train[hi:]
        f_va = train[lo:hi]
        if len(f_tr) >= 3 and len(f_va) >= 1:
            folds.append((f_tr, [r[target] for r in f_tr], f_va, list(range(lo, hi))))

    y_tr = [r[target] for r in train]
    y_ho = [r[target] for r in holdout]
    score_y_all = [math.log10(v) for v in y_all] if is_log_scale else y_all
    score_y_tr = [math.log10(v) for v in y_tr] if is_log_scale else y_tr
    score_y_ho = [math.log10(v) for v in y_ho] if is_log_scale else y_ho
    mean_tr_init = sum(score_y_tr) / len(score_y_tr)
    ho_fallback_rmse = max(_rmse(score_y_ho, [mean_tr_init] * len(score_y_ho)) * 1e6, 1.0)

    # DIS-1: with train_count 4-5 the k-fold loop above can silently skip folds (len(f_tr) < 3),
    # leaving oof_preds at 0.0 sentinels for uncovered rows. Fall back to leave-one-out so every
    # training row receives exactly one out-of-fold prediction; never rank against an all-zero vector.
    covered = {idx for _, _, _, idxs in folds for idx in idxs}
    if covered != set(range(len(train))):
        warnings_list.append(
            f"k-fold cross-validation could not cover all {len(train)} training rows "
            f"(covered {len(covered)}); falling back to leave-one-out so out-of-fold metrics stay well-defined."
        )
        folds = [
            (train[:i] + train[i + 1 :], y_tr[:i] + y_tr[i + 1 :], [train[i]], [i])
            for i in range(len(train))
        ]

    raw_candidates: list[dict[str, Any]] = []

    def evaluate_and_add(
        family: str,
        fit_fn: Callable[[list[dict[str, float]], list[float]], tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None],
        complexity_k: int,
        k_eff: float,
        *,
        involved_predictors: list[str] | None = None,
        denom_col: str | None = None,
    ) -> None:
        full_fit = fit_fn(train, y_tr)
        if full_fit is None:
            return
        expr, pred_fn_full, exps, params = full_fit
        oof_preds = [0.0] * len(train)
        for f_tr, f_y, f_va, idxs in folds:
            fold_fit = fit_fn(f_tr, f_y)
            if fold_fit is None:
                return
            _, fn_fold, _, _ = fold_fit
            try:
                for idx_local, row_va in zip(idxs, f_va):
                    oof_preds[idx_local] = fn_fold(row_va)
            except (ValueError, ZeroDivisionError, OverflowError):
                return
        try:
            pred_tr = [pred_fn_full(r) for r in train]
        except (ValueError, ZeroDivisionError, OverflowError):
            return
        if any(isinstance(v, complex) or not math.isfinite(v) for v in oof_preds) or any(
            isinstance(v, complex) or not math.isfinite(v) for v in pred_tr
        ):
            return
        if is_log_scale and (any(v <= 0.0 for v in oof_preds) or any(v <= 0.0 for v in pred_tr)):
            return
        score_oof = [math.log10(v) for v in oof_preds] if is_log_scale else oof_preds
        score_pred_tr = [math.log10(v) for v in pred_tr] if is_log_scale else pred_tr

        # Holdout is evaluated AFTER candidate admissibility is decided solely on train/oof (never filters raw_candidates!)
        holdout_valid = True
        score_pred_ho: list[float] = []
        try:
            pred_ho = [pred_fn_full(r) for r in holdout]
            if any(
                isinstance(v, complex) or not math.isfinite(v) or (is_log_scale and v <= 0.0)
                for v in pred_ho
            ):
                holdout_valid = False
            elif is_log_scale:
                score_pred_ho = [math.log10(v) for v in pred_ho]
            else:
                score_pred_ho = pred_ho
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            holdout_valid = False

        tr_w = _row_weights(train)
        ho_w = _row_weights(holdout)
        tr_bic = _bic(score_y_tr, score_pred_tr, k_eff, weights=tr_w)
        val_bic = _bic(score_y_tr, score_oof, k_eff, weights=tr_w)
        val_rmse = _rmse(score_y_tr, score_oof, weights=tr_w)
        ho_r2_clipped = False
        ho_r2_raw: float | None = None
        if holdout_valid:
            try:
                ho_rmse = _rmse(score_y_ho, score_pred_ho, weights=ho_w)
                ho_r2, raw_r2, ho_r2_clipped = _r2_detailed(score_y_ho, score_pred_ho)
                if not math.isfinite(ho_rmse):
                    holdout_valid = False
                    ho_rmse = ho_fallback_rmse
                    ho_r2 = -10.0
                    ho_r2_clipped = False
                    ho_r2_raw = None
                else:
                    ho_r2_raw = _num(raw_r2) if math.isfinite(raw_r2) else None
            except OverflowError:
                holdout_valid = False
                ho_rmse = ho_fallback_rmse
                ho_r2 = -10.0
                ho_r2_clipped = False
                ho_r2_raw = None
        else:
            ho_rmse = ho_fallback_rmse
            ho_r2 = -10.0
            ho_r2_clipped = False
            ho_r2_raw = None

        dim_ok = _is_candidate_dimensionally_consistent(
            family,
            exps,
            target,
            predictors,
            parsed_units,
            involved_predictors=involved_predictors,
        )
        cand_entry: dict[str, Any] = {
            "family": family,
            "expr": expr,
            "exponents": exps,
            "parameters": params,
            "complexity_k": complexity_k,
            "dimensionally_consistent": dim_ok,
            "_k_eff": k_eff,
            "_val_bic": val_bic,
            "_pred_fn": pred_fn_full,
            "_pred_tr": pred_tr,
            "_denom_col": denom_col,
            "_involved_predictors": list(involved_predictors) if involved_predictors else [],
            "train_bic": _num(tr_bic),
            "val_rmse": _num(val_rmse),
            "holdout_valid": holdout_valid,
            "holdout_rmse": _num(ho_rmse),
            "holdout_r2": _num(ho_r2),
            "holdout_r2_clipped": ho_r2_clipped,
            "holdout_r2_raw": ho_r2_raw,
        }
        raw_candidates.append(cand_entry)

    # Null constant model y = c0 (arithmetic mean for linear scale, geometric mean for log scale)
    def _fit_null(
        ds: list[dict[str, float]], ys: list[float]
    ) -> tuple[str, Callable[[dict[str, float]], float], dict[str, str], dict[str, float]] | None:
        if is_log_scale:
            if any(y <= 0.0 for y in ys):
                return None
            m_log = sum(math.log10(y) for y in ys) / len(ys)
            try:
                m = 10.0 ** m_log
            except OverflowError:
                return None
            if not (math.isfinite(m) and m > 0.0):
                return None
        else:
            w_ds = _row_weights(ds)
            if w_ds is None:
                m = sum(ys) / len(ys)
            else:
                m = sum(w * y for w, y in zip(w_ds, ys)) / max(sum(w_ds), 1e-30)
        return f"{target} = {_fmt_num(m)}", (lambda _r, c=m: c), {}, {"c0": _num(m)}

    evaluate_and_add("null_constant", _fit_null, complexity_k=1, k_eff=1.0)
    null_cand = raw_candidates[0]
    null_train_bic = float(null_cand["train_bic"])
    null_val_bic = float(null_cand["_val_bic"])
    null_val_rmse = float(null_cand["val_rmse"])
    null_holdout_rmse = float(null_cand["holdout_rmse"])

    _add_pi_candidates(
        pi_groups=pi_groups,
        cleaned=cleaned,
        train=train,
        y_tr=y_tr,
        target=target,
        predictors=predictors,
        is_log_scale=is_log_scale,
        snap_rationals=snap_rationals,
        max_denom=max_denom,
        warnings_list=warnings_list,
        _row_weights=_row_weights,
        evaluate_and_add=evaluate_and_add,
    )
    _add_linear_quad_power_candidates(
        train=train,
        y_tr=y_tr,
        target=target,
        predictors=predictors,
        free_predictors=free_predictors,
        is_log_scale=is_log_scale,
        snap_rationals=snap_rationals,
        max_denom=max_denom,
        _row_weights=_row_weights,
        evaluate_and_add=evaluate_and_add,
    )
    _add_asymptotic_and_rational_candidates(
        train=train,
        target=target,
        free_predictors=free_predictors,
        pos_y=all(y > 0.0 for y in y_tr),
        is_log_scale=is_log_scale,
        snap_rationals=snap_rationals,
        max_denom=max_denom,
        _row_weights=_row_weights,
        evaluate_and_add=evaluate_and_add,
    )
    sel = _select_and_diagnose_candidates(
        raw_candidates=raw_candidates,
        cleaned=cleaned,
        train=train,
        target=target,
        predictors=predictors,
        sort_col=sort_col,
        holdout_mode=holdout_mode,
        is_log_scale=is_log_scale,
        score_y_all=score_y_all,
        null_val_bic=null_val_bic,
        null_val_rmse=null_val_rmse,
        null_holdout_rmse=null_holdout_rmse,
        falsifier_at=falsifier_at,
        warnings_list=warnings_list,
    )
    return _build_discovery_payload(
        sel=sel,
        train=train,
        holdout=holdout,
        target=target,
        predictors=predictors,
        units=units,
        source_ids=source_ids,
        sort_col=sort_col,
        holdout_mode=holdout_mode,
        is_log_scale=is_log_scale,
        score_y_all=score_y_all,
        null_train_bic=null_train_bic,
        null_val_rmse=null_val_rmse,
        null_holdout_rmse=null_holdout_rmse,
        explicit_tol=explicit_tol,
        se_col=se_col,
        noise_floor_se=noise_floor_se,
        warnings_list=warnings_list,
    )


def compute_conjectures_sha256(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "sha256"}
    canonical = json.dumps(body, sort_keys=True, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def seal_conjectures(
    report_dir: Path,
    payload: dict[str, Any],
    *,
    out_path: Path | None = None,
    force: bool = False,
) -> Path:
    """Seal candidate conjectures to appendix/conjectures.json with strict JSON and SHA-256."""
    dest = out_path if out_path is not None else (Path(report_dir) / "appendix" / CONJECTURES_JSON)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not force:
        raise ConjectureError(
            f"Refusing to overwrite existing sealed conjecture file {dest}; "
            "pass --force to replace it (previous seal will be archived in conjecture_history.jsonl) "
            "or choose a distinct --out path."
        )

    record: dict[str, Any] = dict(payload)
    record.setdefault("sealed_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    record.pop("sha256", None)
    record["sha256"] = compute_conjectures_sha256(record)
    serialized = json.dumps(record, indent=1, allow_nan=False, ensure_ascii=False) + "\n"

    if dest.exists():
        prev_raw = dest.read_text(encoding="utf-8", errors="replace")
        prev_data: dict[str, Any] = {}

        def _reject_non_finite_constant(token: str) -> Any:
            raise ValueError(f"Non-finite JSON constant: {token}")

        try:
            parsed_prev = json.loads(prev_raw, parse_constant=_reject_non_finite_constant)
            if isinstance(parsed_prev, dict):
                prev_data = parsed_prev
        except (json.JSONDecodeError, ValueError):
            prev_data = {}
        prev_cands = prev_data.get("candidates")
        top_expr: str | None = None
        if isinstance(prev_cands, list) and prev_cands and isinstance(prev_cands[0], dict):
            raw_expr = prev_cands[0].get("expr")
            if isinstance(raw_expr, str):
                top_expr = raw_expr
        prev_sha = prev_data.get("sha256")
        if not isinstance(prev_sha, str) or not prev_sha:
            prev_sha = hashlib.sha256(prev_raw.encode("utf-8")).hexdigest()
        history_entry: dict[str, Any] = {
            "out_file": dest.name,
            "replaced_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "previous_sha256": prev_sha,
            "sealed_utc": prev_data.get("sealed_utc"),
            "target": prev_data.get("target"),
            "predictors": prev_data.get("predictors"),
            "holdout_mode": prev_data.get("holdout_mode"),
            "train_count": prev_data.get("train_count"),
            "holdout_count": prev_data.get("holdout_count"),
            "beats_null": prev_data.get("beats_null"),
            "expr": top_expr,
        }
        history_path = dest.parent / "conjecture_history.jsonl"
        with history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(history_entry, allow_nan=False, ensure_ascii=False) + "\n")

    dest.write_text(serialized, encoding="utf-8")
    return dest


def _cmd_units(args: argparse.Namespace) -> int:
    variables: dict[str, str] = {}
    target: str | None = args.target
    if args.spec is not None:
        try:
            spec_data = json.loads(args.spec.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: Invalid units spec {args.spec}: {exc}", file=sys.stderr)
            return 1
        if isinstance(spec_data, dict):
            raw_vars = spec_data.get("variables")
            if isinstance(raw_vars, dict):
                variables.update({str(k): str(v) for k, v in raw_vars.items()})
            elif all(isinstance(v, str) for v in spec_data.values()):
                variables.update({str(k): str(v) for k, v in spec_data.items()})
            if target is None and spec_data.get("target"):
                target = str(spec_data["target"])
    for item in args.var or []:
        if "=" not in item:
            print(f"Error: --var expects NAME=UNIT, got {item!r}.", file=sys.stderr)
            return 1
        k, v = item.split("=", 1)
        variables[k.strip()] = v.strip()

    try:
        groups = buckingham_pi(variables, target=target)
    except UnitError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    payload = {"variables": variables, "target": target, "groups": groups}
    if args.json:
        print(json.dumps(payload, indent=1, allow_nan=False, ensure_ascii=False))
    else:
        if not groups:
            print("No dimensionless groups exist for the supplied variables.")
        for g in groups:
            print(f"{g['name']}: {g['expr']}  exponents={g['exponents']}")
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    """Compare an observed value with a sealed falsifier; the sealed file is read, never rewritten."""
    path: Path = args.sealed
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"Error: Unable to read {path}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(payload, dict) or payload.get("sha256") != compute_conjectures_sha256(payload):
        print(f"Error: {path} does not match its sha256 seal; it was edited after sealing.", file=sys.stderr)
        return 1
    struct = payload.get("falsifier_struct")
    if not isinstance(struct, dict) or struct.get("predicted") is None:
        print(f"Error: {path} has no usable falsifier_struct (sealed by an older version or without a finite "
              "prediction); re-run discover.", file=sys.stderr)
        return 1
    if not math.isfinite(args.observed) or (args.se is not None and not (math.isfinite(args.se) and args.se > 0)):
        print("Error: --observed must be finite and --se a positive number.", file=sys.stderr)
        return 1
    predicted, tolerance = float(struct["predicted"]), float(struct["tolerance"])
    if not math.isfinite(predicted) or not math.isfinite(tolerance):
        print("Error: sealed predicted and tolerance must be finite.", file=sys.stderr)
        return 1
    scale_mode = struct.get("scale")
    if scale_mode == "log10":
        if args.observed <= 0.0 or predicted <= 0.0:
            print(
                "Error: log10 falsifier requires --observed > 0 and sealed predicted > 0.",
                file=sys.stderr,
            )
            return 1
        error = abs(math.log10(args.observed) - math.log10(predicted))
        kind = "log10 abs error"
    else:
        error = abs(args.observed - predicted)
        if struct.get("relative"):
            error /= max(abs(predicted), 1e-30)
            kind = "relative error"
        else:
            kind = "absolute error"
    eff_tolerance = tolerance
    if (
        args.se is not None
        and scale_mode != "log10"
        and not struct.get("relative")
        and struct.get("tolerance_source") != "explicit"
    ):
        eff_tolerance = max(tolerance, 2.0 * args.se)
    passes = error <= eff_tolerance
    null_not_beaten = payload.get("beats_null") is False
    verdict = "inconclusive_null_not_beaten" if null_not_beaten else ("passes" if passes else "fails")
    record: dict[str, Any] = {
        "evaluated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sealed_file": path.name,
        "sealed_sha256": payload["sha256"],
        "at": struct.get("at"),
        "predicted": predicted,
        "observed": args.observed,
        "tolerance": tolerance,
        "relative": bool(struct.get("relative")),
        "error": _num(error),
        "verdict": verdict,
    }
    if eff_tolerance != tolerance:
        record["effective_tolerance"] = _num(eff_tolerance)
    if scale_mode == "log10":
        record["scale"] = "log10"
    if args.se is not None:
        record["se"] = args.se
        record["deviation_in_se"] = _num(abs(args.observed - predicted) / args.se)
    log = path.parent / "falsifier_evaluations.jsonl"
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, allow_nan=False, ensure_ascii=False) + "\n")
    extra = f", {record['deviation_in_se']:.3g} SE from the prediction" if args.se is not None else ""
    if null_not_beaten:
        print(
            f"{verdict}: underlying conjecture did not beat the null model (beats_null=false); "
            f"{kind} {error:.6g} vs tolerance {tolerance:.6g} (predicted {predicted:.6g}, "
            f"observed {args.observed:.6g}{extra}); recorded in {log.name}"
        )
        return 3
    print(f"{verdict}: {kind} {error:.6g} vs tolerance {tolerance:.6g} (predicted {predicted:.6g}, "
          f"observed {args.observed:.6g}{extra}); recorded in {log.name}")
    return 0 if passes else 3


def _cmd_discover(args: argparse.Namespace) -> int:
    import local_data  # noqa: PLC0415

    if not args.csv_path.is_file():
        print(f"Error: Data file not found: {args.csv_path}", file=sys.stderr)
        return 1
    try:
        table_rows = local_data.read_table(args.csv_path)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: Unable to read {args.csv_path}: {exc}", file=sys.stderr)
        return 1

    predictors = [c.strip() for c in args.predictors.split(",") if c.strip()]
    units_map: dict[str, str] | None = None
    if args.units:
        units_map = {}
        for part in args.units.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                print(f"Error: --units expects k=u pairs, got {part!r}.", file=sys.stderr)
                return 1
            uk, uv = part.split("=", 1)
            units_map[uk.strip()] = uv.strip()

    source_ids: list[str] = []
    if args.source_ids:
        source_ids = [s.strip() for s in args.source_ids.split(",") if s.strip()]
    falsifier_at: dict[str, float] | None = None
    if args.falsifier_at:
        falsifier_at = {}
        for part in args.falsifier_at.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                print(f"Error: --falsifier-at expects col=float pairs, got {part!r}.", file=sys.stderr)
                return 1
            fk, fv = part.split("=", 1)
            try:
                val = float(fv.strip())
            except ValueError:
                print(f"Error: --falsifier-at expects numeric value for {fk.strip()!r}, got {fv!r}.", file=sys.stderr)
                return 1
            if not math.isfinite(val):
                print(f"Error: --falsifier-at value for {fk.strip()!r} must be finite (not nan/inf), got {fv!r}.", file=sys.stderr)
                return 1
            falsifier_at[fk.strip()] = val

    try:
        result = discover_laws(
            table_rows,
            target=args.target,
            predictors=predictors,
            units=units_map,
            holdout_mode=args.holdout_mode,
            holdout_fraction=args.holdout_fraction,
            sort_by=args.sort_by,
            snap_rationals=not args.no_snap,
            max_denom=args.max_denom,
            seed=args.seed,
            source_ids=source_ids,
            falsifier_at=falsifier_at,
            scale=getattr(args, "scale", "linear"),
            falsifier_tolerance=getattr(args, "tolerance", None),
            se_col=getattr(args, "se_col", None),
        )
        # DIS-11: store data_file as a report-relative path (relative to cwd, the report_dir used
        # by seal_conjectures) instead of an absolute path, to avoid leaking local paths and to keep
        # the sealed artifact reproducible across machines.
        try:
            rel_data = os.path.relpath(args.csv_path, Path.cwd()).replace(os.sep, "/")
            if rel_data == ".." or rel_data.startswith("../"):
                # The same folder spelled through a symlink (macOS /var -> /private/var): compare real paths.
                rel_data = os.path.relpath(args.csv_path.resolve(), Path.cwd().resolve()).replace(os.sep, "/")
        except ValueError:
            rel_data = args.csv_path.name
        result["data_file"] = rel_data
        result["data_sha256"] = hashlib.sha256(args.csv_path.read_bytes()).hexdigest()
        sealed = seal_conjectures(Path.cwd(), result, out_path=args.out, force=args.force)
    except (ConjectureError, UnitError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for w in result.get("warnings") or []:
        print(f"Warning: {w}", file=sys.stderr)
    if args.json:
        print(sealed.read_text(encoding="utf-8"), end="")
    else:
        top = result["candidates"][0]
        print(
            f"Sealed {len(result['candidates'])} candidate(s) to {sealed} "
            f"(evaluated={result['n_candidates_evaluated']}, train={result['train_count']}, holdout={result['holdout_count']}, "
            f"beats_null={result['beats_null']}, top: {top['id']} '{top['expr']}', holdout_rmse={top['holdout_rmse']})"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Dimensional analysis (Buckingham Pi) and data-driven symbolic conjecture engine."
    )
    parser.add_argument("--version", action="version", version=f"conjecture.py {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_units = sub.add_parser("units", help="Compute exact rational Buckingham Pi dimensionless groups.")
    p_units.add_argument("--spec", type=Path, default=None, help="JSON file with {'variables': {...}, 'target': '...'}.")
    p_units.add_argument("--var", action="append", default=[], metavar="NAME=UNIT", help="Predictor variable unit.")
    p_units.add_argument("--target", default=None, metavar="NAME[=UNIT]", help="Target variable (isolated in pi_1).")
    p_units.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_disc = sub.add_parser("discover", help="Discover candidate symbolic laws from a data table and seal conjectures.json.")
    p_disc.add_argument("csv_path", type=Path, help="Input CSV/TSV/XLSX/JSON table path.")
    p_disc.add_argument("--target", required=True, help="Target column name (or '__invariant__' for conservation scan).")
    p_disc.add_argument("--predictors", required=True, help="Comma-separated predictor column names.")
    p_disc.add_argument(
        "--units",
        default=None,
        help="Optional comma-separated NAME=UNIT definitions (adds Buckingham Pi candidates and tags dimensionally_consistent on all data-driven candidates).",
    )
    p_disc.add_argument(
        "--source-ids",
        default=None,
        help="Optional comma-separated sources.csv claim_ids from which csv_path was derived (e.g. C5,C6) so the validator excludes them from counting as replication data.",
    )
    p_disc.add_argument(
        "--falsifier-at",
        default=None,
        help="Optional comma-separated col=value predictor point for the out-of-domain falsifier prediction.",
    )
    p_disc.add_argument("--sort-by", default=None, help="Column used to order tail holdout split.")
    p_disc.add_argument("--holdout-mode", choices=("tail", "random"), default="tail", help="Holdout split strategy.")
    p_disc.add_argument("--holdout-fraction", type=float, default=0.25, help="Fraction of rows held out (0.1..0.5).")
    p_disc.add_argument(
        "--scale",
        choices=("linear", "log"),
        default="linear",
        help="Target likelihood/residual scale ('linear' for additive Gaussian y; 'log' for multiplicative log10(y)).",
    )
    p_disc.add_argument(
        "--tolerance",
        type=float,
        default=None,
        help="Optional finite positive falsifier tolerance overriding the auto 3*holdout_rmse threshold.",
    )
    p_disc.add_argument(
        "--se-col",
        default=None,
        help="Optional column name of positive observation standard errors for WLS weighting (w_i = 1/se_i^2).",
    )
    p_disc.add_argument("--max-denom", type=int, default=8, help="Maximum denominator when snapping rational exponents.")
    p_disc.add_argument("--no-snap", action="store_true", help="Disable rational exponent snapping.")
    p_disc.add_argument("--seed", type=int, default=0, help="Deterministic PRNG seed.")
    p_disc.add_argument("--out", type=Path, default=Path("appendix") / CONJECTURES_JSON, help="Output JSON path.")
    p_disc.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing sealed output file (archives previous seal metadata to conjecture_history.jsonl).",
    )
    p_disc.add_argument("--json", action="store_true", help="Print sealed JSON to stdout.")

    p_eval = sub.add_parser("evaluate", help="Check an observed value against a sealed falsifier (exit 0 passes, 3 fails).")
    p_eval.add_argument("sealed", type=Path, help="Sealed conjectures*.json file.")
    p_eval.add_argument("--observed", type=float, required=True, help="Observed target value at the sealed point.")
    p_eval.add_argument("--se", type=float, default=None, help="Standard error of the observation (widens auto linear tolerance to max(tolerance, 2*se)).")

    args = parser.parse_args(argv)
    if args.subcommand == "evaluate":
        return _cmd_evaluate(args)
    if args.subcommand == "units":
        return _cmd_units(args)
    if args.subcommand == "discover":
        return _cmd_discover(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
