"""Shared validation context for Heurisma report validation phases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from checks.common import _strip_fenced_code_blocks, is_confined

APPENDIX_LINK_MESSAGE = "appendix is a symlink and is ignored"


@dataclass
class ValidationContext:
    """Mutable state shared across the ordered phases of ``validate_report_full``."""

    markdown_text: str
    clean_text: str
    level: int | None
    report_dir: Path | None
    appendix_dir: Path | None
    charts_path: Path | None
    run_since: str | None
    section_positions: dict[str, int] = field(default_factory=dict)
    sources_rows: list[dict[str, str]] = field(default_factory=list)
    sources_cols: list[str] = field(default_factory=list)
    output_text: str = ""
    numbers_data: dict[str, Any] | None = None
    charts_data: Any = None
    run_start: datetime | None = None
    as_of: str | None = None
    data_attempts_rows: list[dict[str, str]] = field(default_factory=list)
    data_attempts_cols: set[str] = field(default_factory=set)
    data_attempts_text: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def build_validation_context(
    markdown_text: str,
    *,
    level: int | None = None,
    report_dir: Path | None = None,
    charts_path: Path | None = None,
    run_since: str | None = None,
) -> ValidationContext:
    """Initialize a ``ValidationContext``, enforcing top-level appendix/charts confinement."""
    errors: list[str] = []
    warnings: list[str] = []
    eff_report_dir = report_dir

    if eff_report_dir is not None:
        app_path = eff_report_dir / "appendix"
        if app_path.is_symlink():
            (errors if level is not None and level >= 2 else warnings).append(APPENDIX_LINK_MESSAGE)
            eff_report_dir = None  # nothing behind the link is read
        elif app_path.exists() and not is_confined(app_path, eff_report_dir):
            (errors if level is not None and level >= 2 else warnings).append(
                "appendix resolves outside the report directory (directory junction/symlink) and is ignored"
            )
            eff_report_dir = None
        else:
            root_charts = eff_report_dir / "charts.json"
            if not is_confined(root_charts, eff_report_dir) and (root_charts.is_symlink() or root_charts.exists()):
                (errors if level is not None and level >= 2 else warnings).append(
                    "charts.json is a symlink or resolves outside the report directory and is ignored."
                )

    clean_text = _strip_fenced_code_blocks(markdown_text)
    appendix_dir = (eff_report_dir / "appendix") if eff_report_dir is not None else None
    return ValidationContext(
        markdown_text=markdown_text,
        clean_text=clean_text,
        level=level,
        report_dir=eff_report_dir,
        appendix_dir=appendix_dir,
        charts_path=charts_path,
        run_since=run_since,
        errors=errors,
        warnings=warnings,
    )
