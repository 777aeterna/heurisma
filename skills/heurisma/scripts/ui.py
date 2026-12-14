"""Compact stdlib-only terminal banner & session header for Heurisma (safe for TTY, pipes, and API)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import TextIO

from contracts import __version__

_ESC = chr(27)
_ANSI_CYAN = f"{_ESC}[36;1m"
_ANSI_BLUE = f"{_ESC}[34;1m"
_ANSI_DIM = f"{_ESC}[2m"
_ANSI_RESET = f"{_ESC}[0m"

_ASCII_LOGO = (
    " _   _ _____ _   _ ____  ___ ____  __  __    _   ",
    "| | | | ____| | | |  _ \\|_ _/ ___||  \\/  |  / \\  ",
    "| |_| |  _| | | | | |_) || |\\___ \\| |\\/| | / _ \\ ",
    "|  _  | |___| |_| |  _ < | | ___) | |  | |/ ___ \\",
    "|_| |_|_____|\\___/|_| \\_\\___|____/|_|  |_/_/   \\_\\",
)


def _supports_color(stream: TextIO, *, no_color: bool = False) -> bool:
    if no_color:
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    if (os.environ.get("TERM") or "").lower() == "dumb":
        return False
    return bool(hasattr(stream, "isatty") and stream.isatty())


def format_banner(
    *,
    level: int | None = None,
    topic: str = "",
    command: str = "",
    color: bool = False,
) -> str:
    """Return a clean multi-line ASCII banner for terminal sessions."""
    meta_parts = [f"v{__version__}", "Scientific-Method Protocol"]
    if level is not None:
        meta_parts.append(f"Level {level}")
    if command:
        meta_parts.append(command)
    subtitle = " · ".join(meta_parts)
    rule = "─" * max(len(_ASCII_LOGO[0]), len(subtitle))

    if color:
        logo_lines = [f"{_ANSI_CYAN}{ln}{_ANSI_RESET}" for ln in _ASCII_LOGO]
        sub_line = f"{_ANSI_BLUE}{subtitle}{_ANSI_RESET}"
        rule_line = f"{_ANSI_DIM}{rule}{_ANSI_RESET}"
    else:
        logo_lines = list(_ASCII_LOGO)
        sub_line = subtitle
        rule_line = rule

    lines = ["", *logo_lines, rule_line, sub_line]
    if topic.strip():
        clean_topic = " ".join(topic.strip().split())[:100]
        lines.append(f"Topic: {clean_topic}")
    lines.append(rule_line)
    return "\n".join(lines) + "\n"


def maybe_banner(
    command: str = "",
    *,
    level: int | None = None,
    topic: str = "",
    quiet: bool = False,
    force: bool = False,
    no_color: bool = False,
    stream: TextIO | None = None,
) -> bool:
    """Print banner to stderr only on interactive TTY (or when ``force=True``); never pollutes stdout/JSON/CI."""
    out = sys.stderr if stream is None else stream
    if quiet:
        return False
    if not force:
        if os.environ.get("HEURISMA_NO_BANNER") in ("1", "true", "yes"):
            return False
        if os.environ.get("CI") in ("1", "true", "TRUE"):
            return False
        if not (hasattr(out, "isatty") and out.isatty()):
            return False
    use_color = _supports_color(out, no_color=no_color)
    out.write(format_banner(level=level, topic=topic, command=command, color=use_color))
    out.flush()
    return True


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Display the Heurisma session banner (or JSON metadata for API hosts).")
    parser.add_argument("--version", action="version", version=f"ui.py {__version__}")
    parser.add_argument("--level", type=int, choices=(0, 1, 2, 3), default=None, help="Adaptive depth level (0-3).")
    parser.add_argument("--topic", default="", help="Optional study topic summary.")
    parser.add_argument("--command", default="", help="Optional active command label.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color escapes.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON session header to stdout (for API hosts).")
    args = parser.parse_args(argv)

    if args.json:
        payload = {
            "tool": "heurisma",
            "version": __version__,
            "level": args.level,
            "topic": args.topic.strip(),
            "command": args.command.strip(),
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    use_color = _supports_color(sys.stdout, no_color=args.no_color)
    sys.stdout.write(format_banner(level=args.level, topic=args.topic, command=args.command, color=use_color))
    return 0


if __name__ == "__main__":
    sys.exit(main())
