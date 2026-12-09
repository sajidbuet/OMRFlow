"""The operator's end-of-session report.

Purpose:
    What only the person at the scanner knows - which scanner and settings,
    what went wrong with the paper, how long each stage took and how hard it
    was, how many sheets were checked by hand and how many disagreed, how much
    they trust the results - recorded in a fixed structure the development
    computer can compare across exams.

Responsibilities:
    * :class:`OperatorReport` and :class:`StageExperience`.
    * :func:`save_report` - writes ``<project>/evidence/reports/<time>.json``
      (a new file each time; a report is never overwritten).
    * :func:`load_reports`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from omr_scanner import __version__
from omr_scanner.errors import OMRScannerError
from omr_scanner.services.evidence_store import EvidenceLayout, utc_now
from omr_scanner.utils.json_io import write_json_atomic

REPORT_STAGES: tuple[str, ...] = (
    "Template",
    "Calibrate",
    "Scan",
    "Resolve",
    "Attendance",
    "Answer Key",
    "Results",
    "Reports",
)
"""The stages a report asks about, in workflow order."""

CONFIDENCE_LEVELS: tuple[str, ...] = (
    "Not stated",
    "Low - results need a full manual check",
    "Medium - spot checks found some problems",
    "High - spot checks found no problems",
)

REPORT_FORMAT = 1


class OperatorReportError(OMRScannerError):
    """A report could not be saved."""


@dataclass(frozen=True, slots=True)
class StageExperience:
    """One stage, as the operator experienced it."""

    stage: str
    minutes: float | None = None
    """Approximate time spent, or ``None`` when not stated / not used."""
    ease: int | None = None
    """1 (very hard) to 5 (very easy), or ``None``."""
    notes: str = ""


@dataclass(frozen=True, slots=True)
class OperatorReport:
    """A structured end-of-session report."""

    operator: str
    helpers: str = ""
    operator_email: str = ""
    operator_phone: str = ""
    exam: str = ""
    scanner_model: str = ""
    scan_dpi: int | None = None
    colour_mode: str = ""
    paper_issues: str = ""
    stages: tuple[StageExperience, ...] = ()
    problems: str = ""
    sheets_hand_checked: int | None = None
    hand_check_mismatches: int | None = None
    confidence: str = CONFIDENCE_LEVELS[0]
    workarounds: str = ""
    """Anything done outside OMRFlow to get the job finished."""
    other_comments: str = ""
    created_at: str = field(default_factory=utc_now)
    app_version: str = __version__
    format: int = REPORT_FORMAT

    def to_record(self) -> dict[str, Any]:
        """The report as a JSON-ready mapping."""
        return asdict(self)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> OperatorReport:
        """Read a saved report; unknown keys are ignored."""
        data = dict(record)
        data["stages"] = tuple(StageExperience(**item) for item in data.get("stages", ()))
        known = set(cls.__dataclass_fields__)
        return cls(**{key: value for key, value in data.items() if key in known})


def save_report(project_root: Path, report: OperatorReport) -> Path:
    """Write ``report`` as a new file and return its path.

    Raises:
        OperatorReportError: No operator name, or the file could not be written.
    """
    if not report.operator.strip():
        raise OperatorReportError(
            "An operator report needs an operator name",
            user_message="Enter your name before saving the report.",
        )
    directory = EvidenceLayout.for_project(project_root).reports_dir
    stem = "report_" + report.created_at.replace(":", "").replace("-", "")[:15]
    path = directory / f"{stem}.json"
    counter = 1
    while path.exists():
        counter += 1
        path = directory / f"{stem}_{counter}.json"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, report.to_record())
    except OSError as exc:
        raise OperatorReportError(
            f"Could not write the operator report: {exc}",
            user_message="The report could not be saved (is the disk full or read-only?).",
        ) from exc
    return path


def load_reports(project_root: Path) -> list[OperatorReport]:
    """Every saved report, oldest first. Unreadable files are skipped."""
    directory = EvidenceLayout.for_project(project_root).reports_dir
    if not directory.is_dir():
        return []
    reports: list[OperatorReport] = []
    for path in sorted(directory.glob("report_*.json")):
        try:
            reports.append(OperatorReport.from_record(json.loads(path.read_text("utf-8"))))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return reports


__all__ = [
    "CONFIDENCE_LEVELS",
    "REPORT_STAGES",
    "OperatorReport",
    "OperatorReportError",
    "StageExperience",
    "load_reports",
    "save_report",
]
