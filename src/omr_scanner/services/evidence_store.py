"""Where exam-day evidence lives, and the one way it is written.

Purpose:
    Every piece of evidence the exam computer keeps - the operator activity
    log, per-sheet notes, operator reports, staged recognition images, run
    telemetry - lives under ``<project>/evidence/``. Copying the project
    folder carries it; nothing is sent anywhere.

Responsibilities:
    * The directory layout (:class:`EvidenceLayout`).
    * :func:`append_record` - one JSON object per line, appended, flushed and
      fsynced, so a killed process never leaves a half-written earlier record.
    * :func:`read_records` - reads such a file back, skipping (and counting) a
      torn last line rather than failing.

What does NOT belong here:
    * The database. Evidence is deliberately kept outside it: no migration, so
      a project opened in this build still opens in the previous release.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

EVIDENCE_DIR_NAME = "evidence"

_WRITE_LOCK = threading.Lock()
"""One lock for every append: records come from the GUI thread, run threads
and the freeze watchdog, and a line must never interleave with another."""


@dataclass(frozen=True, slots=True)
class EvidenceLayout:
    """The evidence folder of one project."""

    root: Path

    @classmethod
    def for_project(cls, project_root: Path) -> EvidenceLayout:
        """The layout under ``project_root``; nothing is created."""
        return cls(project_root / EVIDENCE_DIR_NAME)

    @property
    def activity_log(self) -> Path:
        """The operator activity log."""
        return self.root / "activity.jsonl"

    @property
    def sheet_notes(self) -> Path:
        """The per-sheet notes."""
        return self.root / "sheet_notes.jsonl"

    @property
    def reports_dir(self) -> Path:
        """Operator reports, one JSON file each."""
        return self.root / "reports"

    @property
    def diagnostics_dir(self) -> Path:
        """Staged recognition images."""
        return self.root / "diagnostics"

    @property
    def telemetry_dir(self) -> Path:
        """Run telemetry, one JSON-lines file per run."""
        return self.root / "telemetry"


def utc_now() -> str:
    """The current time as an ISO 8601 UTC string, the format every record uses."""
    return datetime.now(UTC).isoformat()


def append_record(path: Path, record: dict[str, Any]) -> None:
    """Append ``record`` as one JSON line, durably.

    Args:
        path: The JSON-lines file; its folder is created if missing.
        record: A JSON-serialisable mapping. Values that are not (a ``Path``,
            a ``datetime``) are written as their string form.
    """
    line = json.dumps(record, ensure_ascii=False, default=str)
    if "\n" in line:  # pragma: no cover - json.dumps never emits a raw newline
        raise ValueError("a record must serialise to one line")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK, path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_records(path: Path) -> list[dict[str, Any]]:
    """Every record in a JSON-lines file, oldest first.

    A missing file is an empty list. A line that does not parse - the torn
    tail a kill can leave, or a hand edit - is skipped with a log line.
    """
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for number, raw in enumerate(handle, start=1):
            text = raw.strip()
            if not text:
                continue
            try:
                value = json.loads(text)
            except ValueError:
                _LOGGER.warning("Skipped unreadable line %d of %s", number, path.name)
                continue
            if isinstance(value, dict):
                records.append(value)
    return records


__all__ = [
    "EVIDENCE_DIR_NAME",
    "EvidenceLayout",
    "append_record",
    "read_records",
    "utc_now",
]
