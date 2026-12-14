#!/usr/bin/env python3
"""Zero-dependency publication-grade SVG charting engine for Heurisma working papers.

Supports Heckbert nice-number ticks on both Y and numeric X axes, locale-aware
number/percent/currency formatting (en/es), horizontal gridlines, date & numeric
X-axes, multi-series line/scatter charts with Okabe-Ito colorblind-safe palette
& print-safe dash styles, automatic marker hiding for dense (>30 pt) or smooth
series, staggered non-overlapping vertical event annotations with right-edge flip
and truncation, white-halo reference labels, scatter y=0 lines & highlighted points,
shaded policy bands, localized 3-layer fan projection charts (P10-P90 / P25-P75 / P50),
grouped bar charts, optional log Y-scale, and <title>/<desc> accessibility.
"""

from __future__ import annotations

import datetime as _dt
import html
import math
from pathlib import Path
import re
import sys
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from contracts import __version__ as __version__  # noqa: E402

# Okabe-Ito colorblind-safe palette + neutral slate for context
OKABE_ITO: tuple[str, ...] = (
    "#0072B2",  # Blue
    "#D55E00",  # Vermilion
    "#009E73",  # Bluish green
    "#E69F00",  # Orange
    "#CC79A7",  # Reddish purple
    "#56B4E9",  # Sky blue
    "#475569",  # Neutral slate
)

DASH_STYLES: tuple[str, ...] = ("", "6,3", "2,3", "8,3,2,3", "10,4")

CHART_I18N: dict[str, dict[str, str]] = {
    "en": {
        "median": "Median (P50)",
        "no_data": "no data",
        "no_data_desc": "No data available for this figure.",
        "axis_truncated": "Truncated axis (does not start at 0)",
        "diff_vs": "Difference vs. {ref}",
        "last_data": "Last data: {x}",
    },
    "es": {
        "median": "Mediana (P50)",
        "no_data": "sin datos",
        "no_data_desc": "No hay datos disponibles para esta figura.",
        "axis_truncated": "Eje truncado (no parte de 0)",
        "diff_vs": "Diferencia vs. {ref}",
        "last_data": "Último dato: {x}",
    },
}

HALO_STYLE = "paint-order: stroke; stroke: #ffffff; stroke-width: 3px; stroke-linejoin: round;"


def _lang_dict(lang: str) -> dict[str, str]:
    return CHART_I18N.get((lang or "en").lower()[:2], CHART_I18N["en"])


_PRETTIFY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\blog10\b"), "log₁₀"),
    (re.compile(r"\blog2\b"), "log₂"),
    (re.compile(r"\bSpearman rho\b"), "Spearman ρ"),
)


def _prettify_chart_text(text: str) -> str:
    """Format standalone math/stat tokens (log10, log2, Spearman rho) with clean Unicode typography."""
    if not text:
        return ""
    out = text
    for pat, repl in _PRETTIFY_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _nice_num(val: float, round_val: bool) -> float:
    if val <= 0:
        return 1.0
    exp = math.floor(math.log10(val))
    frac = val / (10.0 ** exp)
    if round_val:
        if frac < 1.5:
            nf = 1.0
        elif frac < 3.0:
            nf = 2.0
        elif frac < 7.0:
            nf = 5.0
        else:
            nf = 10.0
    else:
        if frac <= 1.0:
            nf = 1.0
        elif frac <= 2.0:
            nf = 2.0
        elif frac <= 5.0:
            nf = 5.0
        else:
            nf = 10.0
    return nf * (10.0 ** exp)


def nice_ticks(min_v: float, max_v: float, max_ticks: int = 5) -> list[float]:
    """Heckbert's algorithm for clean axis tick values (1, 2, 5 x 10^n)."""
    if not math.isfinite(min_v) or not math.isfinite(max_v):
        return [0.0, 1.0]
    if min_v == max_v:
        pad = abs(min_v) * 0.1 or 1.0
        min_v, max_v = min_v - pad, max_v + pad
    rng = _nice_num(max_v - min_v, round_val=False)
    step = _nice_num(rng / max(1, max_ticks - 1), round_val=True)
    graph_min = math.floor(min_v / step) * step
    graph_max = math.ceil(max_v / step) * step
    ticks: list[float] = []
    cur = graph_min
    guard = 0
    while cur <= graph_max + 0.5 * step and guard < 20:
        ticks.append(0.0 if abs(cur) < 1e-12 else round(cur, 10))
        cur += step
        guard += 1
    return ticks or [min_v, max_v]


_ES_NUM_TRANS = str.maketrans({",": ".", ".": ","})


def _apply_locale(num_str: str, lang: str) -> str:
    if (lang or "en").lower().startswith("es"):
        return num_str.translate(_ES_NUM_TRANS)
    return num_str


def _typographic_minus_svg(s: str) -> str:
    if s.startswith("$-"):
        return "−$" + s[2:]
    if s.startswith("-"):
        return "−" + s[1:]
    return s


def _format_num(v: float, fmt: str = "", lang: str = "en") -> str:
    fmt_l = (fmt or "").lower().strip()
    if fmt_l == "percent":
        pct = v * 100.0
        if abs(pct - round(pct)) < 1e-6:
            s = f"{int(round(pct)):,}%"
        else:
            s = f"{pct:,.1f}%"
        return _typographic_minus_svg(_apply_locale(s, lang))

    if fmt_l == "currency":
        if abs(v) >= 1000 or abs(v - round(v)) < 1e-6:
            s = f"${v:,.0f}"
        else:
            s = f"${v:,.2f}"
        return _typographic_minus_svg(_apply_locale(s, lang))

    if fmt_l == "thousands" or abs(v) >= 1000:
        if abs(v - round(v)) < 1e-6 or abs(v) >= 100:
            s = f"{v:,.0f}"
        else:
            s = f"{v:,.1f}"
        return _typographic_minus_svg(_apply_locale(s, lang))

    if abs(v) >= 10 or v == int(v):
        s = f"{v:.4g}"
    else:
        s = f"{v:.3g}"
    return _typographic_minus_svg(_apply_locale(s, lang))


def _parse_x(val: Any, is_date: bool) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if is_date or (len(s) >= 7 and s[4:5] == "-"):
        parts = s.split("-")
        try:
            year = int(parts[0])
            month = int(parts[1]) if len(parts) > 1 else 1
            day = int(parts[2][:2]) if len(parts) > 2 else 1
            return float(_dt.date(year, max(1, min(12, month)), max(1, min(28, day))).toordinal())
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        return 0.0


def _format_date_ordinal(ord_val: float, span_days: float) -> str:
    d = _dt.date.fromordinal(max(1, int(round(ord_val))))
    if span_days > 730:
        return f"{d.year}"
    return f"{d.year}-{d.month:02d}"


def _to_float(value: Any) -> float | None:
    """A finite float from a number or an unambiguous numeric string ("3.5", "3,5"); None otherwise (never raises)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", ".") if re.fullmatch(r"[+-]?\d+(?:,\d+)?(?:\.\d+)?", value.strip()) else value.strip()
        try:
            value = float(text)
        except ValueError:
            return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _extract_xy_points(raw_points: list[Any], is_date: bool) -> list[tuple[float, float, str]]:
    """(x, y, label) triples; points whose y is missing, non-numeric or non-finite are dropped, never rendered."""
    out: list[tuple[float, float, str]] = []
    for idx, pt in enumerate(raw_points):
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            xv, yv, lbl = pt[0], pt[1], str(pt[0])
        elif isinstance(pt, dict):
            xv = pt.get("x", idx)
            yv = pt.get("y", pt.get("value", 0.0))
            lbl = str(pt.get("label", xv))
        else:
            continue
        y = _to_float(yv)
        x = _parse_x(xv, is_date)
        if y is None or not math.isfinite(x):
            continue
        out.append((x, y, lbl))
    return out


def _y_transform(v: float, is_log: bool, min_pos: float) -> float:
    if not is_log:
        return v
    return math.log10(max(v, min_pos))


def _render_axes_and_grid(
    width: int,
    height: int,
    pad_l: int,
    pad_r: int,
    pad_t: int,
    pad_b: int,
    y_ticks: list[float],
    y_min_t: float,
    y_max_t: float,
    is_log: bool,
    min_pos: float,
    y_label: str,
    y_fmt: str = "",
    lang: str = "en",
) -> tuple[list[str], Any]:
    plot_h = height - pad_t - pad_b
    span_y = (y_max_t - y_min_t) or 1.0

    def y_px(v: float) -> float:
        vt = _y_transform(v, is_log, min_pos)
        return pad_t + (y_max_t - vt) / span_y * plot_h

    els: list[str] = []
    for tv in y_ticks:
        yp = y_px(tv)
        if yp < pad_t - 4 or yp > height - pad_b + 4:
            continue
        els.append(
            f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{width - pad_r}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-width="1"/>'
        )
        els.append(
            f'<text x="{pad_l - 8}" y="{yp + 3.5:.1f}" text-anchor="end" '
            f'font-size="11" fill="#475569">{html.escape(_format_num(tv, y_fmt, lang))}</text>'
        )

    els.append(
        f'<line x1="{pad_l}" y1="{height - pad_b}" x2="{width - pad_r}" y2="{height - pad_b}" '
        f'stroke="#334155" stroke-width="1.2"/>'
    )
    if y_label:
        els.append(
            f'<text x="{pad_l}" y="{pad_t - 10}" text-anchor="start" font-size="11" '
            f'font-weight="600" fill="#334155">{html.escape(_prettify_chart_text(y_label))}</text>'
        )
    return els, y_px


def _truncate_label(text: str, max_len: int = 16) -> str:
    s = text.strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def _wrap_label(text: str, max_chars: int = 18) -> list[str]:
    """Greedy word wrap for category labels. Words are never split, so an overlong word yields an overlong line."""
    lines: list[str] = []
    cur = ""
    for word in str(text).split():
        cand = f"{cur} {word}".strip()
        if cur and len(cand) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [""]


def _clip_points(
    pts: list[tuple[float, float, str]], lo: float | None, hi: float | None, interpolate: bool = False
) -> list[tuple[float, float, str]]:
    """Keep points inside [lo, hi]; with ``interpolate`` also insert the boundary crossing (used for bands)."""
    if lo is None and hi is None:
        return pts
    out: list[tuple[float, float, str]] = []
    for i, p in enumerate(pts):
        if (lo is None or p[0] >= lo) and (hi is None or p[0] <= hi):
            out.append(p)
        if interpolate and i + 1 < len(pts):
            q = pts[i + 1]
            for bound in (lo, hi):
                if bound is not None and (p[0] - bound) * (q[0] - bound) < 0:
                    t = (bound - p[0]) / (q[0] - p[0])
                    out.append((bound, p[1] + t * (q[1] - p[1]), ""))
    out.sort(key=lambda item: item[0])
    return out


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")


def _last_data_position(
    x_cfg: dict[str, Any],
    parsed_series: list[tuple[str, list[tuple[float, float, str]], bool]],
    is_date: bool,
    synthetic: bool = False,
) -> tuple[float, str] | None:
    """Where the "last data" marker goes: (x value, label text), or None when it must not be drawn.

    ``x.last_label`` may be a date (the marker sits there), ``true`` plus ``x.observed_until`` (sits there), or
    ``true``/a text alone (sits on the last observed point). A fan chart's only series is the projected median,
    so without a date it has no observed point to mark (``synthetic``).
    """
    opt = x_cfg.get("last_label")
    if not opt:
        return None
    until = x_cfg.get("observed_until")
    if isinstance(opt, str) and _ISO_DATE_RE.match(opt.strip()):
        return _parse_x(opt.strip(), is_date), opt.strip()
    if until:
        label = opt if isinstance(opt, str) else str(until)
        return _parse_x(until, is_date), label
    if synthetic or not parsed_series:
        return None
    last_pt = max((p for _, pts, _ in parsed_series for p in pts), key=lambda p: p[0])
    return last_pt[0], (opt if isinstance(opt, str) else last_pt[2])


def _layout_legend_rows(
    items: list[tuple[str, str, str, str, float]],
    pad_l: int,
    right_edge: int,
) -> list[list[tuple[float, tuple[str, str, str, str, float]]]]:
    """Pack legend items into rows within [pad_l, right_edge], guaranteeing every item has lx >= pad_l."""
    avail_w = max(float(right_edge - pad_l), 120.0)
    rows: list[list[tuple[tuple[str, str, str, str, float], float]]] = []
    cur_row: list[tuple[tuple[str, str, str, str, float], float]] = []
    cur_w = 0.0
    for item in items:
        kind, s_name = item[0], item[1]
        w_est = max(65.0, len(s_name) * 6.5 + 22.0) if kind == "bar" else max(58.0, len(s_name) * 6.2 + 24.0)
        if cur_row and cur_w + w_est > avail_w:
            rows.append(cur_row)
            cur_row = [(item, w_est)]
            cur_w = w_est
        else:
            cur_row.append((item, w_est))
            cur_w += w_est
    if cur_row:
        rows.append(cur_row)
    positioned: list[list[tuple[float, tuple[str, str, str, str, float]]]] = []
    for row in rows:
        row_w = sum(w for _, w in row)
        x = max(float(pad_l), float(right_edge) - row_w)
        pos_row: list[tuple[float, tuple[str, str, str, str, float]]] = []
        for item, w in row:
            pos_row.append((x, item))
            x += w
        positioned.append(pos_row)
    return positioned


def _compute_xy_scales(
    all_x: list[float],
    all_y: list[float],
    *,
    is_date: bool,
    is_log: bool,
    lim_lo: float | None,
    lim_hi: float | None,
) -> tuple[float, float, float, list[float], list[float], float, float, float]:
    min_x, max_x = min(all_x), max(all_x)
    if lim_lo is not None:
        min_x = lim_lo
    if lim_hi is not None:
        max_x = lim_hi

    if is_date:
        span_x = (max_x - min_x) or 1.0
        if span_x > 730:
            start_y = _dt.date.fromordinal(max(1, int(round(min_x)))).year
            end_y = _dt.date.fromordinal(max(1, int(round(max_x)))).year
            step_y = max(1, int(round(_nice_num((end_y - start_y) / 5.0, round_val=True))))
            first_y = start_y if start_y % step_y == 0 else start_y + (step_y - start_y % step_y)
            x_ticks = [
                float(_dt.date(y, 1, 1).toordinal())
                for y in range(first_y, end_y + 1, step_y)
                if min_x <= _dt.date(y, 1, 1).toordinal() <= max_x
            ]
            if len(x_ticks) < 2:
                x_ticks = [min_x, max_x]
        else:
            n_x_ticks = min(6, max(2, len(set(all_x))))
            x_ticks = [min_x + i * (max_x - min_x) / max(1, n_x_ticks - 1) for i in range(n_x_ticks)]
    else:
        raw_span_x = max_x - min_x
        if raw_span_x == 0:
            x_pad = abs(min_x) * 0.05 or 1.0
            dom_lo, dom_hi = min_x - x_pad, max_x + x_pad
        else:
            x_pad = raw_span_x * 0.04
            dom_lo = min_x - x_pad
            if min_x >= 0.0 and dom_lo < 0.0:
                dom_lo = 0.0
            dom_hi = max_x + x_pad
        min_x = lim_lo if lim_lo is not None else dom_lo
        max_x = lim_hi if lim_hi is not None else dom_hi
        raw_x_ticks = nice_ticks(min_x, max_x, max_ticks=5)
        x_ticks = [t for t in raw_x_ticks if min_x - 1e-12 <= t <= max_x + 1e-12]
        if len(x_ticks) < 2:
            x_ticks = [min_x, max_x]
        span_x = (max_x - min_x) or 1.0

    pos_ys = [v for v in all_y if v > 0]
    min_pos = min(pos_ys) if pos_ys else 1.0
    if is_log:
        min_exp = math.floor(math.log10(min_pos))
        max_exp = math.ceil(math.log10(max(pos_ys) if pos_ys else 10.0))
        if min_exp == max_exp:
            max_exp += 1
        y_ticks = [10.0 ** e for e in range(min_exp, max_exp + 1)]
        y_min_t, y_max_t = float(min_exp), float(max_exp)
    else:
        raw_min_y, raw_max_y = min(all_y), max(all_y)
        y_ticks = nice_ticks(raw_min_y, raw_max_y, max_ticks=5)
        y_min_t, y_max_t = y_ticks[0], y_ticks[-1]
    return min_x, max_x, span_x, x_ticks, y_ticks, y_min_t, y_max_t, min_pos


def _render_xy_bands_and_annotations(
    chart: dict[str, Any],
    parsed_bands: list[tuple[str, list[tuple[float, float, str]], list[tuple[float, float, str]], float]],
    x_px: Any,
    y_px: Any,
    *,
    min_x: float,
    max_x: float,
    is_date: bool,
    is_scatter: bool,
    is_log: bool,
    y_min_t: float,
    y_max_t: float,
    width: int,
    height: int,
    pad_l: int,
    pad_r: int,
    pad_t: int,
    pad_b: int,
) -> list[str]:
    els: list[str] = []
    for _b_name, lo_pts, hi_pts, opacity in parsed_bands:
        poly_pts = [(x_px(p[0]), y_px(p[1])) for p in hi_pts] + [
            (x_px(p[0]), y_px(p[1])) for p in reversed(lo_pts)
        ]
        coord_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in poly_pts)
        els.append(f'<polygon points="{coord_str}" fill="#0072B2" fill-opacity="{opacity:.2f}" stroke="none"/>')

    if is_scatter and not is_log and y_min_t < 0.0 < y_max_t:
        zy = y_px(0.0)
        els.append(
            f'<line data-zero-line="y" x1="{pad_l}" y1="{zy:.1f}" x2="{width - pad_r}" y2="{zy:.1f}" '
            f'stroke="#64748b" stroke-dasharray="4,3" stroke-width="1.1"/>'
        )

    raw_anns: list[tuple[float, str]] = []
    for ann in chart.get("annotations") or []:
        ax = _parse_x(ann.get("x", 0), is_date)
        if min_x <= ax <= max_x:
            raw_anns.append((x_px(ax), _truncate_label(str(ann.get("label", "")), 16)))
    raw_anns.sort(key=lambda item: item[0])

    level_ys = (pad_t + 12, pad_t + 25, pad_t + 38)
    level_spans: list[list[tuple[float, float]]] = [[], [], []]
    for xp, albl in raw_anns:
        est_w = max(24.0, len(albl) * 6.0 + 4.0)
        if xp + 4.0 + est_w > width - pad_r:
            anchor = "end"
            tx = xp - 4.0
            span = (tx - est_w, tx)
        else:
            anchor = "start"
            tx = xp + 4.0
            span = (tx, tx + est_w)

        chosen_level = 0
        for lvl_idx in range(len(level_ys)):
            if all(span[1] + 4.0 < lo or span[0] - 4.0 > hi for lo, hi in level_spans[lvl_idx]):
                chosen_level = lvl_idx
                break
        else:
            chosen_level = min(
                range(len(level_ys)),
                key=lambda idx: max((hi for _, hi in level_spans[idx]), default=-1e9),
            )
        level_spans[chosen_level].append(span)
        ty = level_ys[chosen_level]
        els.append(
            f'<line x1="{xp:.1f}" y1="{pad_t}" x2="{xp:.1f}" y2="{height - pad_b}" '
            f'stroke="#64748b" stroke-dasharray="3,3" stroke-width="1"/>'
            f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="{anchor}" font-size="10" fill="#334155" '
            f'style="{HALO_STYLE}">{html.escape(albl)}</text>'
        )
    return els


def _render_xy_series_paths(
    parsed_series: list[tuple[str, list[tuple[float, float, str]], bool]],
    ref_lines: list[dict[str, Any]],
    highlight: Any,
    legend_rows: list[list[tuple[float, tuple[str, str, str, str, float]]]],
    x_px: Any,
    y_px: Any,
    *,
    is_scatter: bool,
    is_date: bool,
    width: int,
    pad_l: int,
    pad_r: int,
) -> list[str]:
    els: list[str] = []
    for idx, (_s_name, pts, hide_markers) in enumerate(parsed_series):
        color = OKABE_ITO[idx % len(OKABE_ITO)]
        dash = DASH_STYLES[idx % len(DASH_STYLES)]
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""

        if not is_scatter and len(pts) > 1:
            poly = " ".join(f"{x_px(p[0]):.1f},{y_px(p[1]):.1f}" for p in pts)
            els.append(
                f'<polyline fill="none" stroke="{color}" stroke-width="2.2"{dash_attr} points="{poly}"/>'
            )

        if (is_scatter or len(pts) <= 30) and not hide_markers:
            radius = 4.0 if is_scatter else 3.0
            for p in pts:
                els.append(
                    f'<circle cx="{x_px(p[0]):.1f}" cy="{y_px(p[1]):.1f}" r="{radius}" '
                    f'fill="{color}" stroke="#ffffff" stroke-width="0.8"/>'
                )

    for rl in ref_lines:
        if "value" in rl:
            ry = y_px(float(rl["value"]))
            raw_name = _prettify_chart_text(str(rl.get("name", "")))
            rname = html.escape(raw_name)
            label_svg = ""
            if raw_name:
                box_w = len(raw_name) * 5.6 + 6.0
                box_x = width - pad_r - 4 - box_w + 3.0
                label_svg = (
                    f'<rect class="ref-label-bg" x="{box_x:.1f}" y="{ry - 15:.1f}" width="{box_w:.1f}" height="13" '
                    f'rx="2" fill="#ffffff" fill-opacity="0.85"/>'
                    f'<text x="{width - pad_r - 4}" y="{ry - 4:.1f}" text-anchor="end" font-size="10" '
                    f'fill="#334155" style="{HALO_STYLE}">{rname}</text>'
                )
            els.append(
                f'<line x1="{pad_l}" y1="{ry:.1f}" x2="{width - pad_r}" y2="{ry:.1f}" '
                f'stroke="#64748b" stroke-dasharray="4,4" stroke-width="1.2"/>' + label_svg
            )

    if isinstance(highlight, dict) and "x" in highlight and "y" in highlight:
        hx = x_px(_parse_x(highlight["x"], is_date))
        hy = y_px(float(highlight["y"]))
        hlbl = _prettify_chart_text(str(highlight.get("label", "")).strip())
        els.append(
            f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="5.5" fill="#D55E00" stroke="#ffffff" stroke-width="1.5"/>'
        )
        if hlbl:
            est_w = len(hlbl) * 6.2 + 8.0
            if hx + 8.0 + est_w > width - pad_r:
                h_anchor, htx = "end", hx - 8.0
            else:
                h_anchor, htx = "start", hx + 8.0
            els.append(
                f'<text x="{htx:.1f}" y="{hy + 3.5:.1f}" text-anchor="{h_anchor}" font-size="10.5" '
                f'font-weight="600" fill="#D55E00" style="{HALO_STYLE}">{html.escape(hlbl)}</text>'
            )

    for row_idx, row in enumerate(legend_rows):
        ly = 16 + row_idx * 16
        for lx, (kind, s_name, color, dash, opacity) in row:
            lbl = html.escape(s_name)
            if kind == "band":
                els.append(
                    f'<rect x="{lx:.1f}" y="{ly - 8}" width="14" height="9" rx="1.5" '
                    f'fill="{color}" fill-opacity="{opacity:.2f}" stroke="{color}" stroke-opacity="0.45" stroke-width="0.6"/>'
                    f'<text x="{lx + 18:.1f}" y="{ly}" font-size="10.5" fill="#1e293b">{lbl}</text>'
                )
            else:
                dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
                els.append(
                    f'<line x1="{lx:.1f}" y1="{ly - 3}" x2="{lx + 16:.1f}" y2="{ly - 3}" '
                    f'stroke="{color}" stroke-width="2.2"{dash_attr}/>'
                    f'<text x="{lx + 20:.1f}" y="{ly}" font-size="10.5" fill="#1e293b">{lbl}</text>'
                )
    return els


def _render_line_or_scatter(chart: dict[str, Any], is_scatter: bool = False, lang: str = "en") -> str:
    x_cfg = chart.get("x") or {}
    y_cfg = chart.get("y") or {}
    is_date = str(x_cfg.get("type", "")).lower() == "date"
    is_log = str(y_cfg.get("scale", "linear")).lower() == "log"
    x_label = _prettify_chart_text(str(x_cfg.get("label", chart.get("x_label", ""))).strip())
    y_label = _prettify_chart_text(str(y_cfg.get("label", chart.get("y_label", ""))).strip())
    x_fmt = str(x_cfg.get("format", ""))
    y_fmt = str(y_cfg.get("format", ""))

    width = 680
    pad_l, pad_r, pad_t = 68, 26, 38
    pad_b = 48 if x_label else 30
    height = 330 if x_label else 312
    plot_w = width - pad_l - pad_r

    raw_series = chart.get("series") or []
    if not raw_series and chart.get("points"):
        raw_series = [{"name": chart.get("title", "Series"), "points": chart["points"]}]

    parsed_series: list[tuple[str, list[tuple[float, float, str]], bool]] = []
    all_x: list[float] = []
    all_y: list[float] = []
    lim_lo = _parse_x(x_cfg["min"], is_date) if x_cfg.get("min") is not None else None
    lim_hi = _parse_x(x_cfg["max"], is_date) if x_cfg.get("max") is not None else None

    for s in raw_series:
        pts = _clip_points(_extract_xy_points(s.get("points") or [], is_date), lim_lo, lim_hi)
        if pts:
            parsed_series.append((_prettify_chart_text(str(s.get("name", "Series"))), pts, bool(s.get("hide_markers", False))))
            all_x.extend(p[0] for p in pts)
            all_y.extend(p[1] for p in pts)

    parsed_bands: list[tuple[str, list[tuple[float, float, str]], list[tuple[float, float, str]], float]] = []
    for b_idx, b in enumerate(chart.get("bands") or []):
        lo_pts = _clip_points(_extract_xy_points(b.get("lower") or [], is_date), lim_lo, lim_hi, interpolate=True)
        hi_pts = _clip_points(_extract_xy_points(b.get("upper") or [], is_date), lim_lo, lim_hi, interpolate=True)
        if lo_pts and hi_pts:
            opacity = float(b.get("opacity", 0.16 if b_idx == 0 else 0.30))
            parsed_bands.append((_prettify_chart_text(str(b.get("name", "Band"))), lo_pts, hi_pts, opacity))
            all_x.extend(p[0] for p in lo_pts + hi_pts)
            all_y.extend(p[1] for p in lo_pts + hi_pts)

    ref_lines = chart.get("reference_lines") or []
    for rl in ref_lines:
        if "value" in rl:
            all_y.append(float(rl["value"]))

    highlight = chart.get("highlight")
    if isinstance(highlight, dict) and "x" in highlight and "y" in highlight:
        all_x.append(_parse_x(highlight["x"], is_date))
        all_y.append(float(highlight["y"]))

    if not all_x or not all_y:
        return _empty_svg(chart, lang=lang)

    legend_items: list[tuple[str, str, str, str, float]] = [
        ("line", s_name, OKABE_ITO[idx % len(OKABE_ITO)], DASH_STYLES[idx % len(DASH_STYLES)], 1.0)
        for idx, (s_name, _, _) in enumerate(parsed_series)
    ] + [("band", b_name, "#0072B2", "", opacity) for b_name, _, _, opacity in parsed_bands]
    legend_rows: list[list[tuple[float, tuple[str, str, str, str, float]]]] = []
    if len(legend_items) > 1 or parsed_bands:
        legend_rows = _layout_legend_rows(legend_items, pad_l, width - pad_r)
        extra_legend_h = 16 * max(0, len(legend_rows) - 1)
        pad_t += extra_legend_h
        height += extra_legend_h

    min_x, max_x, span_x, x_ticks, y_ticks, y_min_t, y_max_t, min_pos = _compute_xy_scales(
        all_x, all_y, is_date=is_date, is_log=is_log, lim_lo=lim_lo, lim_hi=lim_hi
    )
    els, y_px = _render_axes_and_grid(
        width, height, pad_l, pad_r, pad_t, pad_b, y_ticks, y_min_t, y_max_t,
        is_log, min_pos, y_label, y_fmt=y_fmt, lang=lang,
    )

    def x_px(xv: float) -> float:
        return pad_l + plot_w / 2.0 if span_x == 0 else pad_l + (xv - min_x) / span_x * plot_w

    for tx in x_ticks:
        xp = x_px(tx)
        lbl = _format_date_ordinal(tx, span_x) if is_date else _format_num(tx, x_fmt, lang)
        els.append(
            f'<line x1="{xp:.1f}" y1="{height - pad_b}" x2="{xp:.1f}" y2="{height - pad_b + 5}" stroke="#334155"/>'
            f'<text x="{xp:.1f}" y="{height - pad_b + 18}" text-anchor="middle" font-size="11" fill="#475569">{html.escape(lbl)}</text>'
        )
    if x_label:
        els.append(
            f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 8}" text-anchor="middle" font-size="11" fill="#334155">{html.escape(x_label)}</text>'
        )

    last_pos = _last_data_position(x_cfg, parsed_series, is_date, synthetic=bool(chart.get("_fan")))
    if last_pos is not None and min_x - span_x * 1e-9 <= last_pos[0] <= max_x + span_x * 1e-9:
        lx = x_px(last_pos[0])
        txt = _lang_dict(lang)["last_data"].format(x=last_pos[1])
        tx_pos, anchor = (lx - 4, "end") if (lx - 4 - len(txt) * 5.3 >= pad_l) else (lx + 4, "start")
        els.append(
            f'<line data-last-data="x" x1="{lx:.1f}" y1="{pad_t}" x2="{lx:.1f}" y2="{height - pad_b}" '
            f'stroke="#94a3b8" stroke-dasharray="1,3" stroke-width="1"/>'
            f'<text x="{tx_pos:.1f}" y="{height - pad_b - 6}" text-anchor="{anchor}" font-size="9.5" '
            f'fill="#475569" style="{HALO_STYLE}">{html.escape(txt)}</text>'
        )

    els.extend(
        _render_xy_bands_and_annotations(
            chart, parsed_bands, x_px, y_px,
            min_x=min_x, max_x=max_x, is_date=is_date, is_scatter=is_scatter,
            is_log=is_log, y_min_t=y_min_t, y_max_t=y_max_t,
            width=width, height=height, pad_l=pad_l, pad_r=pad_r, pad_t=pad_t, pad_b=pad_b,
        )
    )
    els.extend(
        _render_xy_series_paths(
            parsed_series, ref_lines, highlight, legend_rows, x_px, y_px,
            is_scatter=is_scatter, is_date=is_date, width=width, pad_l=pad_l, pad_r=pad_r,
        )
    )
    return _wrap_svg(chart, width, height, els)


def _render_fan(chart: dict[str, Any], lang: str = "en") -> str:
    """Render fan chart (P10-P90 outer band, P25-P75 inner band, localized P50 median line without markers)."""
    q = chart.get("quantiles") or {}
    if not q or "p50" not in q:
        return _empty_svg(chart, lang=lang)

    i18n = _lang_dict(lang)
    synth = dict(chart)
    synth["type"] = "line"
    synth["series"] = [{"name": i18n["median"], "points": q["p50"], "hide_markers": True}]
    synth["_fan"] = True  # the only series is the projected median: last_label needs observed_until
    bands = list(chart.get("bands") or [])
    if "p10" in q and "p90" in q:
        bands.append({"name": "P10–P90", "lower": q["p10"], "upper": q["p90"], "opacity": 0.14})
    if "p25" in q and "p75" in q:
        bands.append({"name": "P25–P75", "lower": q["p25"], "upper": q["p75"], "opacity": 0.28})
    synth["bands"] = bands
    return _render_line_or_scatter(synth, is_scatter=False, lang=lang)


def _parse_bar_data(chart: dict[str, Any]) -> tuple[list[str], list[tuple[str, list[float]]], bool] | None:
    """Return (group_labels, [(series_name, values)], is_flat) for v2 grouped or v1 flat bar charts, or None."""
    groups = chart.get("groups")
    raw_series = chart.get("series") or []
    if groups and raw_series and "values" in raw_series[0]:
        group_labels = [str(g) for g in groups]
        series_list: list[tuple[str, list[float]]] = [
            (str(s.get("name", f"S{i + 1}")), [(f if (f := _to_float(v)) is not None else 0.0) for v in s.get("values") or []])
            for i, s in enumerate(raw_series)
        ]
        return group_labels, series_list, False
    if raw_series and "value" in raw_series[0]:
        group_labels = [str(s.get("label", f"#{i + 1}")) for i, s in enumerate(raw_series)]
        return group_labels, [("", [(_to_float(s.get("value", 0.0)) or 0.0) for s in raw_series])], True
    return None


def _to_relative_diff(
    group_labels: list[str], series_list: list[tuple[str, list[float]]], flat: bool
) -> tuple[list[str], list[tuple[str, list[float]]], str] | None:
    """Relative difference vs. the first bar (flat) or vs. the first series within each group (grouped)."""
    if flat:
        vals = series_list[0][1]
        if not vals or vals[0] == 0:
            return None
        return group_labels, [("", [(v - vals[0]) / vals[0] for v in vals])], group_labels[0]
    if len(series_list) < 2:
        return None
    ref_name, ref_vals = series_list[0]
    rel = [
        (name, [((v - ref_vals[g]) / ref_vals[g]) if g < len(ref_vals) and ref_vals[g] else 0.0 for g, v in enumerate(vals)])
        for name, vals in series_list[1:]
    ]
    return group_labels, rel, ref_name


def _spread_is_negligible(vals: list[float], *, overall_max: float = 0.0) -> bool:
    biggest = max((abs(v) for v in vals), default=0.0)
    if biggest < 1e-6:
        return False
    if overall_max > 0.0 and biggest < 0.01 * overall_max:
        return False
    return len(vals) >= 2 and (max(vals) - min(vals)) < 0.01 * biggest


def _fan_value_at(points: Any, x: str) -> float | None:
    """y of the point whose x equals ``x`` in a fan quantile series, else None."""
    for pt in points if isinstance(points, list) else []:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2 and str(pt[0]).strip() == x:
            return _to_float(pt[1])
    return None


def _fan_value_after(points: Any, x: str) -> float | None:
    """y of the point that follows the one at ``x`` in a fan quantile series, else None."""
    pts = points if isinstance(points, list) else []
    for i, pt in enumerate(pts):
        if isinstance(pt, (list, tuple)) and len(pt) >= 2 and str(pt[0]).strip() == x:
            nxt = pts[i + 1] if i + 1 < len(pts) else None
            return _to_float(nxt[1]) if isinstance(nxt, (list, tuple)) and len(nxt) >= 2 else None
    return None


def chart_warnings(chart: dict[str, Any], lang: str = "en") -> list[str]:
    """Design warnings for a chart dict (the validator surfaces them): near-identical bars (G2), a fan chart
    whose "last data" marker has no date to sit on (C6), or a fan chart whose quantiles diverge at observed_until."""
    ctype = str(chart.get("type", "")).lower()
    warns: list[str] = []
    if ctype == "fan":
        x_cfg = chart.get("x") or {}
        opt = x_cfg.get("last_label")
        has_date = isinstance(opt, str) and bool(_ISO_DATE_RE.match(opt.strip()))
        obs_until = str(x_cfg.get("observed_until") or "").strip()
        if opt and not has_date and not obs_until:
            warns.append(
                f"Chart '{chart.get('id', '?')}': fan chart has last_label but no observed_until; add "
                f"x.observed_until (the last observed date) or give last_label as a date."
            )
        if obs_until:
            quantiles = chart.get("quantiles") or {}
            anchor_vals: list[float] = []
            for qk in FAN_ORDER:
                pts = quantiles.get(qk)
                if not isinstance(pts, list):
                    continue
                for pt in pts:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2 and str(pt[0]).strip() == obs_until:
                        fv = _to_float(pt[1])
                        if fv is not None:
                            anchor_vals.append(fv)
            if len(anchor_vals) >= 2 and (max(anchor_vals) - min(anchor_vals)) > 1e-6:
                warns.append(
                    f"Chart '{chart.get('id', '?')}': fan chart quantiles diverge at observed_until anchor "
                    f"'{obs_until}' ({min(anchor_vals):g} to {max(anchor_vals):g}); anchor all quantiles to the "
                    f"last observed value."
                )
            quantiles_d = chart.get("quantiles") or {}
            observed_p50 = _fan_value_at(quantiles_d.get("p50"), obs_until)
            first_p10 = _fan_value_after(quantiles_d.get("p10"), obs_until)
            if observed_p50 is not None and first_p10 is not None and first_p10 > observed_p50 + 1e-9:
                warns.append(
                    f"Chart '{chart.get('id', '?')}': fan chart first projected p10 ({first_p10:g}) is above the last "
                    f"observed value ({observed_p50:g}), so no quantile allows a decline or stagnation; widen the lower "
                    f"tail or state in the caption why a decline is excluded."
                )
        if re.search(r"calibrad|calibrat", f"{chart.get('title') or ''} {chart.get('caption') or ''}", re.IGNORECASE):
            cal = chart.get("calibration")
            if not (
                isinstance(cal, dict)
                and all(isinstance(cal.get(k), str) and cal[k].strip() for k in ("method", "source_id"))
            ):
                warns.append(
                    f"Chart '{chart.get('id', '?')}': fan chart is described as calibrated but has no calibration block; "
                    f"add \"calibration\": {{\"method\": ..., \"source_id\": ...}} naming how the quantiles were "
                    f"calibrated, or drop the word (parametric scenario bands are not calibrated)."
                )
        return warns
    if ctype != "bar":
        return []
    parsed = _parse_bar_data(chart)
    if parsed is not None and not (chart.get("diff") or (chart.get("y") or {}).get("baseline") is not None):
        group_labels, series_list, flat = parsed
        if flat:
            clusters = [series_list[0][1]]
        else:
            clusters = [
                [vals[g] for _, vals in series_list if g < len(vals)] for g in range(len(group_labels))
            ]
        overall_max = max((abs(v) for _, vals in series_list for v in vals), default=0.0)
        if any(_spread_is_negligible(c, overall_max=overall_max) for c in clusters):
            warns.append(
                f"Chart '{chart.get('id', '?')}': near-identical bars (spread < 1% of the largest value) show no visible "
                f"difference; set y.baseline (a truncated-axis notice is drawn) or diff: true."
            )
    svg = render_chart_svg(chart, lang=lang)
    m_vb = re.search(r'viewBox="0 0 \d+ (\d+)"', svg)
    if m_vb:
        height = int(m_vb.group(1))
        if height > 650:
            warns.append(
                f"Chart '{chart.get('id', '?')}': rendered height {height}px exceeds 650px; "
                f"consider splitting or reducing groups."
            )
    return warns


def _bar_legend_layout(
    series_list: list[tuple[str, list[float]]], pad_l: int, width: int, pad_r: int
) -> list[list[tuple[float, tuple[str, str, str, str, float]]]]:
    if len(series_list) <= 1:
        return []
    items = [
        ("bar", _prettify_chart_text(s_name), OKABE_ITO[idx % len(OKABE_ITO)], "", 1.0)
        for idx, (s_name, _) in enumerate(series_list)
    ]
    return _layout_legend_rows(items, pad_l, width - pad_r)


def _bar_legend_elements(rows: list[list[tuple[float, tuple[str, str, str, str, float]]]]) -> list[str]:
    els: list[str] = []
    for row_idx, row in enumerate(rows):
        ly = 16 + row_idx * 16
        for lx, (_, s_name, color, _, _) in row:
            els.append(
                f'<rect x="{lx:.1f}" y="{ly - 9}" width="11" height="11" rx="2" fill="{color}"/>'
                f'<text x="{lx + 15:.1f}" y="{ly}" font-size="10.5" fill="#1e293b">{html.escape(s_name)}</text>'
            )
    return els


def _bar_legend(series_list: list[tuple[str, list[float]]], width: int, pad_r: int, pad_l: int = 68) -> list[str]:
    return _bar_legend_elements(_bar_legend_layout(series_list, pad_l, width, pad_r))


def _bar_color(n_series: int, s_idx: int, v: float) -> str:
    return OKABE_ITO[s_idx % len(OKABE_ITO)] if n_series > 1 else (OKABE_ITO[0] if v >= 0 else OKABE_ITO[1])


def _axis_warning(width: int, pad_r: int, y: float, text: str) -> str:
    return (
        f'<text class="axis-warning" x="{width - pad_r}" y="{y:.1f}" text-anchor="end" font-size="10" '
        f'fill="#b45309">⚠ {html.escape(text)}</text>'
    )


_NEG_HEADROOM = 0.12  # extra axis room (fraction of the range) below negative bars so value labels stay clear
_WARN_ROW = 16  # extra bottom padding for the truncated-axis notice


def _padded_low(min_v: float, max_v: float, base_val: float) -> float:
    return min_v - _NEG_HEADROOM * (max_v - min_v) if min_v < base_val else min_v


def _render_bar_horizontal(
    chart: dict[str, Any],
    group_labels: list[str],
    series_list: list[tuple[str, list[float]]],
    y_label: str,
    y_fmt: str,
    base_val: float,
    truncated: bool,
    lang: str,
) -> str:
    """Horizontal bars: category labels sit on the left (wrapped), so long labels never collide."""
    i18n = _lang_dict(lang)
    all_vals = [v for _, vals in series_list for v in vals]
    max_val_len = max((len(_format_num(v, y_fmt, lang)) for v in all_vals), default=4)
    width, pad_t, pad_b = 680, 38, 30
    pad_r = int(max(48, min(140, max_val_len * 6.5 + 16)))
    wrapped = []
    for g in group_labels:
        lines = _wrap_label(g, 30)[:3]
        wrapped.append([_truncate_label(ln, 30) if len(ln) > 30 else ln for ln in lines])
    longest = max(len(ln) for w in wrapped for ln in w)
    pad_l = int(max(90, min(250, longest * 6.2 + 16)))
    legend_rows = _bar_legend_layout(series_list, pad_l, width, pad_r)
    pad_t += 16 * max(0, len(legend_rows) - 1)
    plot_w = width - pad_l - pad_r
    n_series = len(series_list)
    compact = len(group_labels) > 8 and n_series >= 2
    if compact:
        bar_h, gap, slot_pad, val_font = 8.5, 1.5, 5.0, 9
        slot_h = max(22.0, max(len(w) for w in wrapped) * 12.0 + 4.0, n_series * (bar_h + gap) + slot_pad)
    else:
        bar_h, gap, val_font = 14.0, 3.0, 10
        slot_h = max(26.0, max(len(w) for w in wrapped) * 13.0 + 6.0, n_series * (bar_h + gap) + 10.0)
    height = int(pad_t + slot_h * len(group_labels) + pad_b + (_WARN_ROW if truncated else 0))

    all_vals = [v for _, vals in series_list for v in vals]
    lo_v, hi_v = min(base_val, min(all_vals)), max(base_val, max(all_vals))
    ticks = nice_ticks(_padded_low(lo_v, hi_v, base_val), hi_v, max_ticks=5)
    lo, hi = ticks[0], ticks[-1]
    span = (hi - lo) or 1.0

    def x_px(v: float) -> float:
        return pad_l + (v - lo) / span * plot_w

    plot_bottom = height - pad_b - (_WARN_ROW if truncated else 0)
    els: list[str] = ['<g data-bar-layout="horizontal"></g>']
    for tv in ticks:
        xp = x_px(tv)
        els.append(
            f'<line x1="{xp:.1f}" y1="{pad_t}" x2="{xp:.1f}" y2="{plot_bottom}" stroke="#e2e8f0" stroke-width="1"/>'
            f'<text x="{xp:.1f}" y="{plot_bottom + 16}" text-anchor="middle" font-size="11" fill="#475569">'
            f'{html.escape(_format_num(tv, y_fmt, lang))}</text>'
        )
    x0 = x_px(base_val)
    els.append(f'<line x1="{x0:.1f}" y1="{pad_t}" x2="{x0:.1f}" y2="{plot_bottom}" stroke="#334155" stroke-width="1.2"/>')
    if y_label:
        els.append(
            f'<text x="{pad_l}" y="{pad_t - 10}" text-anchor="start" font-size="11" font-weight="600" '
            f'fill="#334155">{html.escape(_prettify_chart_text(y_label))}</text>'
        )
    if truncated:
        els.append(_axis_warning(width, pad_r, height - 5, i18n["axis_truncated"]))

    val_y_offset = 1.5 if compact else 3.0
    for g_idx, lines in enumerate(wrapped):
        cy = pad_t + (g_idx + 0.5) * slot_h
        first_y = cy - (len(lines) - 1) * 6.5 + 4.0
        for li, ln in enumerate(lines):
            els.append(
                f'<text class="cat-label" data-group="{g_idx}" x="{pad_l - 8}" y="{first_y + li * 13.0:.1f}" '
                f'text-anchor="end" font-size="11" fill="#334155">{html.escape(_prettify_chart_text(ln))}</text>'
            )
        total_h = n_series * bar_h + (n_series - 1) * gap
        for s_idx, (_, vals) in enumerate(series_list):
            if g_idx >= len(vals):
                continue
            v = vals[g_idx]
            xv = x_px(v)
            by = cy - total_h / 2.0 + s_idx * (bar_h + gap)
            bx = min(xv, x0)
            bw = abs(xv - x0)
            color = _bar_color(n_series, s_idx, v)
            text_x = xv + 5 if v >= base_val else xv - 5
            anchor = "start" if v >= base_val else "end"
            els.append(
                f'<rect class="bar" data-value="{v}" x="{bx:.1f}" y="{by:.1f}" width="{max(1.5, bw):.1f}" '
                f'height="{bar_h:.1f}" rx="2" fill="{color}"/>'
                f'<text x="{text_x:.1f}" y="{by + bar_h - val_y_offset:.1f}" text-anchor="{anchor}" font-size="{val_font}" fill="#1e293b">'
                f'{html.escape(_format_num(v, y_fmt, lang))}</text>'
            )
    if legend_rows:
        els.extend(_bar_legend_elements(legend_rows))
    return _wrap_svg(chart, width, height, els)


def _render_bar(chart: dict[str, Any], lang: str = "en") -> str:
    i18n = _lang_dict(lang)
    y_cfg = chart.get("y") or {}
    y_label = str(y_cfg.get("label", chart.get("y_label", ""))).strip()
    y_fmt = str(y_cfg.get("format", ""))

    parsed = _parse_bar_data(chart)
    if parsed is None:
        return _empty_svg(chart, lang=lang)
    group_labels, series_list, flat = parsed
    if not [v for _, vals in series_list for v in vals]:
        return _empty_svg(chart, lang=lang)

    base_val = 0.0
    truncated = False
    if chart.get("diff"):
        rel = _to_relative_diff(group_labels, series_list, flat)
        if rel is not None:
            group_labels, series_list, ref_label = rel
            y_fmt = "percent"
            y_label = i18n["diff_vs"].format(ref=ref_label)
    elif y_cfg.get("baseline") is not None:
        base_val = float(y_cfg["baseline"])
        truncated = base_val != 0.0

    all_vals = [v for _, vals in series_list for v in vals]
    n_groups = len(group_labels)
    n_series = len(series_list)

    width = 680
    pad_l, pad_r, pad_t = 68, 24, 38
    plot_w = width - pad_l - pad_r
    slot_w = plot_w / max(1, n_groups)
    max_chars = max(6, int((slot_w - 6.0) // 6.2))
    wrapped = [_wrap_label(g, max_chars) for g in group_labels]
    fits = all(len(w) <= 3 and all(len(ln) <= max_chars for ln in w) for w in wrapped)
    if not fits:
        return _render_bar_horizontal(chart, group_labels, series_list, y_label, y_fmt, base_val, truncated, lang)

    extra_lines = max(len(w) for w in wrapped) - 1
    warn_row = _WARN_ROW if truncated else 0
    legend_rows = _bar_legend_layout(series_list, pad_l, width, pad_r)
    extra_legend_h = 16 * max(0, len(legend_rows) - 1)
    pad_t += extra_legend_h
    pad_b = 36 + 13 * extra_lines + warn_row
    height = 304 + 13 * extra_lines + warn_row + extra_legend_h

    min_v = min(base_val, min(all_vals))
    max_v = max(base_val, max(all_vals))
    y_ticks = nice_ticks(_padded_low(min_v, max_v, base_val), max_v, max_ticks=5)
    els, y_px = _render_axes_and_grid(
        width, height, pad_l, pad_r, pad_t, pad_b, y_ticks, y_ticks[0], y_ticks[-1],
        False, 1.0, y_label, y_fmt=y_fmt, lang=lang,
    )
    els.insert(0, '<g data-bar-layout="vertical"></g>')
    if truncated:
        els.append(_axis_warning(width, pad_r, height - 5, i18n["axis_truncated"]))

    zero_y = y_px(base_val)
    els.append(
        f'<line x1="{pad_l}" y1="{zero_y:.1f}" x2="{width - pad_r}" y2="{zero_y:.1f}" '
        f'stroke="#334155" stroke-width="1.2"/>'
    )

    cluster_w = slot_w * 0.72
    bar_w = max(10.0, min(56.0, cluster_w / max(1, n_series) - 3.0))

    for g_idx, g_lines in enumerate(wrapped):
        g_center = pad_l + (g_idx + 0.5) * slot_w
        total_w = n_series * bar_w + max(0, n_series - 1) * 3.0
        start_x = g_center - total_w / 2.0
        for s_idx, (_, vals) in enumerate(series_list):
            if g_idx >= len(vals):
                continue
            v = vals[g_idx]
            bx = start_x + s_idx * (bar_w + 3.0)
            by = y_px(v)
            top = min(by, zero_y)
            bh = max(1.5, abs(by - zero_y))
            color = _bar_color(n_series, s_idx, v - base_val)
            val_y = top - 5 if v >= base_val else top + bh + 12
            els.append(
                f'<rect class="bar" data-value="{v}" x="{bx:.1f}" y="{top:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                f'rx="2" fill="{color}"/>'
                f'<text x="{bx + bar_w / 2:.1f}" y="{val_y:.1f}" text-anchor="middle" font-size="10" fill="#1e293b">'
                f'{html.escape(_format_num(v, y_fmt, lang))}</text>'
            )
        for li, ln in enumerate(g_lines):
            els.append(
                f'<text class="cat-label" data-group="{g_idx}" x="{g_center:.1f}" '
                f'y="{height - pad_b + 18 + 13 * li}" text-anchor="middle" font-size="11" fill="#334155">'
                f'{html.escape(_prettify_chart_text(ln))}</text>'
            )

    if legend_rows:
        els.extend(_bar_legend_elements(legend_rows))

    return _wrap_svg(chart, width, height, els)


def _svg_a11y_ids(chart: dict[str, Any]) -> tuple[str, str]:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", str(chart.get("id") or "fig")).strip("-") or "fig"
    return f"svg-title-{slug}", f"svg-desc-{slug}"


_SVG_FONT_STACK = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"


def _empty_svg(chart: dict[str, Any], lang: str = "en") -> str:
    i18n = _lang_dict(lang)
    title = html.escape(_prettify_chart_text(str(chart.get("title", "Figure"))))
    title_id, desc_id = _svg_a11y_ids(chart)
    return (
        f'<svg viewBox="0 0 680 120" width="100%" role="img" aria-labelledby="{title_id}" aria-describedby="{desc_id}" '
        f'style="font-family: {_SVG_FONT_STACK}; display: block;">'
        f'<title id="{title_id}">{title}</title><desc id="{desc_id}">{html.escape(i18n["no_data_desc"])}</desc>'
        f'<text x="340" y="64" text-anchor="middle" font-size="12" fill="#64748b">{title} ({html.escape(i18n["no_data"])})</text>'
        f"</svg>"
    )


def _wrap_svg(chart: dict[str, Any], width: int, height: int, elements: list[str]) -> str:
    title = html.escape(_prettify_chart_text(str(chart.get("title", "Figure"))))
    desc = html.escape(_prettify_chart_text(str(chart.get("caption") or chart.get("title") or "Scientific figure")))
    title_id, desc_id = _svg_a11y_ids(chart)
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-labelledby="{title_id}" aria-describedby="{desc_id}" '
        f'style="font-family: {_SVG_FONT_STACK}; display: block;">'
        f'<title id="{title_id}">{title}</title><desc id="{desc_id}">{desc}</desc>'
        + "".join(elements)
        + "</svg>"
    )


CHART_TYPES = ("line", "scatter", "bar", "fan")
CHART_KEYS = (
    "id", "type", "title", "caption", "source", "x", "y", "series", "groups", "bands", "annotations",
    "reference_lines", "quantiles", "highlight", "diff", "points", "x_label", "y_label", "calibration",
)
X_KEYS = ("type", "label", "format", "min", "max", "last_label", "observed_until")
Y_KEYS = ("label", "format", "scale", "baseline")
FAN_ORDER = ("p10", "p25", "p50", "p75", "p90")
KEY_ALIASES = {  # frequent mistakes, mapped to the real key before falling back to fuzzy matching
    "categories": "groups", "category": "groups", "labels": "groups", "datasets": "series", "data": "series",
    "xlabel": "x_label", "ylabel": "y_label", "quantile": "quantiles", "reference_line": "reference_lines",
    "refs": "reference_lines", "annotation": "annotations", "band": "bands",
}


def _valid_date(value: Any) -> bool:
    import calendar

    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", str(value).strip())
    if not m:
        return False
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12 or year < 1:
        return False
    return m.group(3) is None or 1 <= int(m.group(3)) <= calendar.monthrange(year, month)[1]


def validate_charts_schema(chart: dict[str, Any], as_of_date: str | None = None) -> list[str]:
    """Schema problems of one chart dict (empty list = fine): unknown/typo'd keys, wrong types, non-finite or string
    numbers, group/value length mismatches, invalid dates, unordered fan quantiles, or line points after As-Of Date."""
    import difflib

    if not isinstance(chart, dict):
        return ["Chart entry is not an object."]
    cid = chart.get("id", "?")
    out: list[str] = []

    def add(msg: str) -> None:
        out.append(f"Chart '{cid}': {msg}")

    ctype = str(chart.get("type", "line")).lower()
    if ctype not in CHART_TYPES:
        add(f"unknown type '{ctype}' (use {', '.join(CHART_TYPES)}).")
    for key in chart:
        if key not in CHART_KEYS:
            close = [KEY_ALIASES[key]] if key in KEY_ALIASES else difflib.get_close_matches(key, CHART_KEYS, n=1, cutoff=0.5)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            add(f"unknown key '{key}'{hint}.")
    if "calibration" in chart and not isinstance(chart["calibration"], dict):
        add("'calibration' must be an object with 'method' and 'source_id'.")
    x_cfg, y_cfg = chart.get("x") or {}, chart.get("y") or {}
    for name, cfg, allowed in (("x", x_cfg, X_KEYS), ("y", y_cfg, Y_KEYS)):
        if not isinstance(cfg, dict):
            add(f"'{name}' must be an object.")
            continue
        for key in cfg:
            if key not in allowed:
                close = difflib.get_close_matches(key, allowed, n=1, cutoff=0.5)
                add(f"unknown key '{name}.{key}'" + (f" (did you mean '{name}.{close[0]}'?)." if close else "."))
    is_date = isinstance(x_cfg, dict) and str(x_cfg.get("type", "")).lower() == "date"
    has_observed_until = isinstance(x_cfg, dict) and bool(str(x_cfg.get("observed_until") or "").strip())
    as_of_norm = as_of_date.strip() if isinstance(as_of_date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of_date.strip()) else None

    def check_number(value: Any, where: str) -> None:
        if isinstance(value, str):
            add(f"{value!r} is a string, not a number (at {where}); write it as a number.")
        elif isinstance(value, bool) or not isinstance(value, (int, float)):
            add(f"value {value!r} at {where} is not a number.")
        elif not math.isfinite(value):
            add(f"non-finite value {value} at {where}; drop the point or fix the computation (strict JSON has no NaN).")

    def check_points(points: Any, where: str) -> None:
        if not isinstance(points, list):
            add(f"{where} must be a list of [x, y] points.")
            return
        for i, pt in enumerate(points):
            loc = f"{where}[{i}]"
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                xv, yv = pt[0], pt[1]
            elif isinstance(pt, dict) and ("y" in pt or "value" in pt):
                xv, yv = pt.get("x", i), pt.get("y", pt.get("value"))
            else:
                add(f"{loc} must be [x, y] (or an object with x and y).")
                continue
            check_number(yv, loc)
            if is_date and not isinstance(xv, (int, float)) and not _valid_date(xv):
                add(f"invalid date {str(xv)!r} at {loc} (use YYYY-MM or YYYY-MM-DD).")
            elif is_date and ctype == "line" and not has_observed_until and as_of_norm and not isinstance(xv, (int, float)):
                xs = str(xv).strip()
                pt_norm = f"{xs}-01" if len(xs) == 7 else xs
                if pt_norm > as_of_norm:
                    add(f"line chart series point date '{xs}' is after the report As-Of Date '{as_of_norm}'.")
            elif not is_date and not isinstance(xv, (int, float, str)):
                add(f"x value {xv!r} at {loc} is not a number or label.")
            elif isinstance(xv, float) and not math.isfinite(xv):
                add(f"non-finite x value at {loc}.")

    if ctype in ("line", "scatter"):
        series = chart.get("series") or []
        points = chart.get("points")
        if not series and not points:
            add("no data: 'series' (or v1 'points') is empty.")
        for si, s in enumerate(series):
            check_points(s.get("points") if isinstance(s, dict) else None, f"series[{si}].points")
        if points:
            check_points(points, "points")
        for bi, b in enumerate(chart.get("bands") or []):
            check_points(b.get("lower"), f"bands[{bi}].lower")
            check_points(b.get("upper"), f"bands[{bi}].upper")
    elif ctype == "bar":
        series, groups = chart.get("series") or [], chart.get("groups")
        if not series:
            add("no data: 'series' is empty.")
        elif groups:
            for si, s in enumerate(series):
                values = s.get("values") if isinstance(s, dict) else None
                if not isinstance(values, list):
                    add(f"series[{si}] needs 'values' (one per group).")
                    continue
                if len(values) != len(groups):
                    add(f"{len(groups)} groups but series[{si}] has {len(values)} values.")
                for vi, v in enumerate(values):
                    check_number(v, f"series[{si}].values[{vi}]")
        else:
            for si, s in enumerate(series):
                if not isinstance(s, dict) or "value" not in s:
                    add(f"series[{si}] needs 'value' (flat bar chart) or define 'groups' with 'values'.")
                else:
                    check_number(s["value"], f"series[{si}].value")
    elif ctype == "fan":
        quantiles = chart.get("quantiles") or {}
        if "p50" not in quantiles:
            add("fan chart needs a p50 (median) series in 'quantiles'.")
        for key in quantiles:
            if key not in FAN_ORDER:
                add(f"unknown quantile '{key}' (use {', '.join(FAN_ORDER)}).")
            else:
                check_points(quantiles[key], f"quantiles.{key}")
        present = [k for k in FAN_ORDER if k in quantiles and isinstance(quantiles[k], list)]
        for lo, hi in zip(present, present[1:]):
            by_x = {str(p[0]): p[1] for p in quantiles[hi] if isinstance(p, (list, tuple)) and len(p) >= 2}
            for p in quantiles[lo]:
                if isinstance(p, (list, tuple)) and len(p) >= 2 and str(p[0]) in by_x:
                    a, b = _to_float(p[1]), _to_float(by_x[str(p[0])])
                    if a is not None and b is not None and a > b:
                        add(f"quantile {lo} exceeds {hi} at {p[0]} ({a:g} > {b:g}); quantiles must be ordered.")
                        break
    return out


def render_chart_svg(chart: dict[str, Any], lang: str = "en") -> str:
    """Dispatch chart dict (v2 or v1 schema) to the appropriate SVG renderer; bad data renders as an empty figure."""
    try:
        return _render_chart_svg(chart, lang)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ZeroDivisionError, OverflowError):
        return _empty_svg(chart, lang=lang)


def _render_chart_svg(chart: dict[str, Any], lang: str) -> str:
    ctype = str(chart.get("type", "line")).lower()
    if ctype == "bar":
        return _render_bar(chart, lang=lang)
    if ctype == "fan":
        return _render_fan(chart, lang=lang)
    if ctype == "scatter":
        return _render_line_or_scatter(chart, is_scatter=True, lang=lang)
    return _render_line_or_scatter(chart, is_scatter=False, lang=lang)
