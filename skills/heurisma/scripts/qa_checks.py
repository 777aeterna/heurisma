#!/usr/bin/env python3
"""Run the deterministic Stage 6 QA checks (1-8) in one command and print JSON.

The QA agent runs this once, then does only the judgement work (reading figures, prose, quotes). Statuses are
``PASS``, ``FAIL`` or ``REVIEW`` (a candidate a reader must judge). Every printed string has home-directory
paths replaced with ``~``. The report's own code runs only inside check 4, in a temporary copy.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import formal_math  # noqa: E402
import validate_report as vr  # noqa: E402
from checks.common import HOME_PATH_RE, _find_charts_json, is_confined, redact_home, walk_confined  # noqa: E402
from contracts import __version__  # noqa: E402

QA_OWN_GATE = "appendix/gates/qa.md"
_VERDICT_RE = re.compile(r"(?:Calibrated Verdict|Veredicto calibrado)\s*:?\**\s*:?\**\s*(.+)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"(?<![\w.])[-−]?\d+(?:[.,]\d+)*(?![\w])")
_MARKUP_RE = re.compile(r"\{\{[^}]*\}\}|\[@[^\]]*\]|`[^`]*`|\$[^$]*\$")
_VOICE_RE = re.compile(r"(?<![\w'’-])(I|my|yo|mi|hice|no pude)(?![\w'’-])")
_FIG_RE = re.compile(r"\{\{fig:([A-Za-z0-9_-]+)\}\}")


def _canonical_number(token: str) -> set[str]:
    """Spellings under which a number may appear in the outputs (decimal comma, unicode minus, thousands commas)."""
    base = token.replace("−", "-")
    out = {base, base.replace(",", "."), base.replace(",", "")}
    return {s.rstrip(".") for s in out}


def _output_numbers(appendix: Path, report_dir: Path | None = None) -> set[str]:
    root = report_dir if report_dir is not None else appendix
    found: set[str] = set()
    if not is_confined(appendix, root):
        return found
    for name in ("output.txt", "numbers.json"):
        path = appendix / name
        if is_confined(path, root) and path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").replace("−", "-")
            for token in _NUMBER_RE.findall(text):
                found |= _canonical_number(token)
    return found


def _as_float(spelling: str) -> float | None:
    try:
        return float(spelling)
    except ValueError:
        return None


def _untraced(text: str, known: set[str]) -> list[str]:
    values = [v for v in (_as_float(k) for k in known) if v is not None]
    missing: list[str] = []
    for token in _NUMBER_RE.findall(_MARKUP_RE.sub(" ", text)):
        spellings = _canonical_number(token)
        if spellings & known:
            continue
        rounded = False
        for spelling in spellings:
            value = _as_float(spelling)
            if value is None:
                continue
            digits = len(spelling.partition(".")[2])
            if any(round(v, digits) == value for v in values):  # the text rounds a recorded value
                rounded = True
                break
        if not rounded:
            missing.append(token)
    return missing


def _check(number: int, status: str, evidence: list[str]) -> dict[str, Any]:
    return {"n": number, "status": status, "evidence": [redact_home(e) for e in evidence]}


def _progress(message: str) -> None:
    """One progress line on the real stderr (stdout carries only the result, so --json stays parseable)."""
    stream = sys.__stderr__ or sys.stderr
    print(f"qa_checks: {message}", file=stream, flush=True)


def _verdict(passed: bool) -> str:
    return "PASS" if passed else "FAIL"


def run_checks(report: Path, level: int, *, reproduce: bool = True, reproduce_lean: bool = True) -> list[dict[str, Any]]:
    report_dir = report.parent
    appendix = report_dir / "appendix"
    appendix_confined = is_confined(appendix, report_dir)
    markdown = report.read_text(encoding="utf-8")
    _progress("checks 1-3: validator, HTML freshness, verdict numbers")
    html = report_dir / "report.html"
    errors, warnings = vr.validate_report_full(markdown, level=level, report_dir=report_dir)
    freshness: list[str] = []
    if is_confined(report, report_dir) and is_confined(html, report_dir) and html.is_file():
        h_err, h_warn = vr.validate_html_full(html)
        errors += h_err
        warnings += h_warn
        freshness = vr.check_html_freshness(html, report, None)
    blocking = [w for w in warnings + freshness if not w.startswith(vr.NOTICE_PREFIX)]
    problems = errors + blocking
    checks: list[dict[str, Any]] = []

    other = [m for m in problems if QA_OWN_GATE not in m]
    if not appendix_confined and (appendix.is_symlink() or appendix.exists()) and not any(
        vr.classify_message(m)[0] == "P0-SYMLINK" for m in other
    ):
        other.append("appendix is a symlink or resolves outside the report directory and is ignored")
    private = [m for m in other if HOME_PATH_RE.search(m)]
    shown = [m for m in other if m not in private]
    evidence = shown + ([f"home-directory paths: {len(private)}"] if private else [])
    notices = [w for w in warnings if w.startswith(vr.NOTICE_PREFIX)]
    checks.append(_check(1, _verdict(not other), evidence + notices or ["validator: no errors or warnings"]))

    stale = [m for m in freshness if re.search(r"stale|no source hash", m, re.IGNORECASE)]
    if not is_confined(html, report_dir) or not html.is_file():
        stale = ["report.html is missing; render it before QA."]
    checks.append(_check(2, _verdict(not stale), stale or ["report.html matches its sources"]))

    known = _output_numbers(appendix, report_dir)
    match = _VERDICT_RE.search(markdown)
    if not match:
        checks.append(_check(3, "FAIL", ["no Calibrated Verdict line found"]))
    else:
        missing = _untraced(match.group(1), known)
        # a setting, a year or a falsifier point (10^6) is legitimate: the agent judges each candidate
        checks.append(_check(3, "REVIEW" if missing else "PASS", [
            f"not in output.txt or numbers.json (judge each: a setting, year or stated bound is fine; a result that "
            f"should come from the analysis is not): {', '.join(missing)}" if missing
            else "every literal verdict number is recorded; placeholders resolve from numbers.json"]))

    if not reproduce:
        checks.append(_check(4, "FAIL", ["--no-reproduce: the reproduction was not run"]))
    else:
        _progress("check 4: re-running the analysis in a temporary copy (this can take minutes)")
        out = io.StringIO()
        lean_skipped = False
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            found = list(vr.reproduce(report_dir, None))
            notes: list[str] = []
            formal_csv = appendix / "formal_proofs.csv"
            if reproduce_lean and appendix_confined and is_confined(formal_csv, report_dir) and formal_csv.is_file():
                if formal_math.find_lake(formal_math.formal_env())[0] is not None:
                    _progress("check 4: replaying the registered Lean proofs with lake build")
                    lean_errors, lean_warnings = vr.reproduce_lean(report_dir)
                    found += lean_errors + lean_warnings
                    notes.append("Lean replay ran")
                else:
                    lean_skipped = True
                    notes.append("Lean replay not run: lake is not installed")
        status = "FAIL" if found else ("REVIEW" if lean_skipped else "PASS")
        checks.append(_check(4, status, found + notes or ["reproduced identically"]))

    _progress("checks 5-8: figures, privacy, voice, gate traces")
    figure_issues: list[str] = []
    to_judge: list[str] = []
    charts_path = _find_charts_json(report_dir, appendix)
    charts: list[Any] = []
    if charts_path:
        try:
            loaded = json.loads(charts_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            figure_issues.append(f"charts.json cannot be read: {exc}")
        else:
            charts = loaded if isinstance(loaded, list) else loaded.get("charts", []) if isinstance(loaded, dict) else []
    placed = set(_FIG_RE.findall(markdown))
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        chart_id = str(chart.get("id") or "")
        if chart_id not in placed:
            figure_issues.append(f"chart '{chart_id}' is not placed with a figure marker")
        for field in ("title", "caption", "source"):
            missing = _untraced(str(chart.get(field) or ""), known)
            if missing:
                to_judge.append(f"chart '{chart_id}' {field}: number(s) not found in the outputs: {', '.join(missing)}")
    figure_issues += [m for m in problems if vr.classify_message(m)[0] == "FIG-DESIGN"]
    status = "FAIL" if figure_issues else "REVIEW" if to_judge else "PASS"
    checks.append(_check(5, status, figure_issues + to_judge
                         or [f"{len(charts)} chart(s) placed and traced; judge titles and labels"]))

    private_all = [m for m in problems if vr.classify_message(m)[0] in ("PRIV-HOME", "GATE-PRIVACY")]
    confined_app, _ = walk_confined(appendix, report_dir) if (appendix_confined and appendix.is_dir()) else ([], [])
    litter = [
        p.relative_to(report_dir).as_posix()
        for p in confined_app
        if p.name == "__pycache__" or p.suffix == ".pyc" or (p.is_file() and not p.is_symlink() and p.stat().st_size == 0)
    ]
    checks.append(_check(6, _verdict(not private_all and not litter),
                         [f"home-directory paths: {len(private_all)}"]
                         + ([f"cache or empty files: {', '.join(sorted(litter))}"] if litter else [])))

    prose = re.sub(r"(?ms)^```.*?^```[ \t]*$", "", markdown)
    prose = re.sub(r"\"[^\"\n]*\"|“[^”\n]*”|`[^`\n]*`", " ", prose)
    hits = [f"report.md:{i}: '{m.group(1)}' in: {line.strip()[:80]}"
            for i, line in enumerate(prose.splitlines(), 1) for m in _VOICE_RE.finditer(line)]
    checks.append(_check(7, "REVIEW" if hits else "PASS",
                         hits[:20] or ["no first-person singular token found; check labels for a Spanish report"]))

    gate_issues = []
    for gate in ("source_verifier",) + (("reviewer",) if level == 3 else ()):
        path = appendix / "gates" / f"{gate}.md"
        if (
            not appendix_confined
            or not is_confined(path, report_dir)
            or not path.is_file()
            or not path.read_text(encoding="utf-8", errors="replace").strip()
        ):
            gate_issues.append(f"appendix/gates/{gate}.md is missing or empty")
    gate_issues += [m for m in errors + warnings if "inherited" in m.lower()]
    checks.append(_check(8, _verdict(not gate_issues), gate_issues or ["gate files present; no inherited attempts"]))
    return checks


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Run the deterministic Heurisma QA checks and print the results.")
    parser.add_argument("--version", action="version", version=f"qa_checks.py {__version__}")
    parser.add_argument("--report", type=Path, required=True, help="Path to report.md.")
    parser.add_argument("--level", type=int, choices=(2, 3), required=True)
    parser.add_argument("--json", action="store_true", help="Print one JSON object (default: one line per check).")
    parser.add_argument("--no-reproduce", action="store_true",
                        help="Skip check 4's re-run (it is then reported as FAIL, never as PASS).")
    parser.add_argument("--no-reproduce-lean", action="store_true", help="Skip the Lean replay inside check 4.")
    args = parser.parse_args(argv)
    report = args.report.resolve()
    if not report.is_file():
        print(f"Error: File not found: {redact_home(str(report))}", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = ["MODE: subagent", f"REVIEWED-SHA256: {vr.gate_hash(report.parent, 'qa')}", f"REVIEWED-UTC: {now}"]
    checks = run_checks(report, args.level, reproduce=not args.no_reproduce,
                        reproduce_lean=not args.no_reproduce_lean)
    failed = [c["n"] for c in checks if c["status"] == "FAIL"]
    if args.json:
        print(json.dumps({"version": __version__, "gate_header": header, "checks": checks, "failed": failed},
                         ensure_ascii=False, indent=1))
    else:
        print("\n".join(header))
        for c in checks:
            print(f"{c['n']} {c['status']} — {' | '.join(c['evidence'])}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
