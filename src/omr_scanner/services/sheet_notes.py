"""Per-sheet operator notes.

Purpose:
    Let the operator flag a sheet - "I checked this one by hand and the
    machine was right", "the machine read question 14 wrongly", "the roll
    number is wrong" - so the development computer receives a labelled sample
    of where recognition is and is not trustworthy. *Verified correct* against
    *Machine read wrong* is the hand-checked accuracy sample that removing
    OMRFlow's "not validated" wording will need.

Responsibilities:
    * :class:`SheetNote` and :class:`NoteCategory`.
    * :func:`add_note` - append a note to ``<project>/evidence/sheet_notes.jsonl``.
    * :func:`load_notes` / :func:`current_notes` - every note, and the latest
      note per sheet (a later note supersedes an earlier one; nothing is
      rewritten or deleted).

What does NOT belong here:
    * Any change to a reading, a score or a conflict. A note is commentary for
      the developers; corrections stay in Resolve and its audit ledger.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from omr_scanner.errors import OMRScannerError
from omr_scanner.services.evidence_store import (
    EvidenceLayout,
    append_record,
    read_records,
    utc_now,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from omr_scanner.database.engine import ProjectDatabase


class NoteCategory(StrEnum):
    """What the operator is saying about the sheet."""

    VERIFIED_CORRECT = "verified_correct"
    MACHINE_WRONG = "machine_wrong"
    IDENTITY_WRONG = "identity_wrong"
    ALIGNMENT = "alignment"
    SCAN_QUALITY = "scan_quality"
    OTHER = "other"

    @property
    def label(self) -> str:
        """Plain-language label for the dialog and the summary."""
        return _LABELS[self]


_LABELS = {
    NoteCategory.VERIFIED_CORRECT: "Verified correct (hand-checked)",
    NoteCategory.MACHINE_WRONG: "Machine read an answer wrongly",
    NoteCategory.IDENTITY_WRONG: "Roll number / ID or set read wrongly",
    NoteCategory.ALIGNMENT: "Alignment or registration problem",
    NoteCategory.SCAN_QUALITY: "Scan quality problem",
    NoteCategory.OTHER: "Other",
}


class SheetNoteError(OMRScannerError):
    """A note could not be recorded."""


@dataclass(frozen=True, slots=True)
class SheetNote:
    """One note about one sheet.

    Attributes:
        note_id: Unique id of this note.
        scan_id: The sheet's durable scan id.
        batch_id: The batch that sheet belongs to.
        file_name: The scan's file name, for a human reading the file.
        image_sha256: The scan's content hash, so the note still finds its
            image if file names change.
        category: See :class:`NoteCategory`.
        detail: Where on the sheet - a question number, "Roll", "Set" - or "".
        text: The operator's own words.
        operator: Who wrote it.
        recorded_at: When (UTC, ISO 8601).
    """

    note_id: str
    scan_id: int
    batch_id: str
    file_name: str
    image_sha256: str
    category: NoteCategory
    detail: str
    text: str
    operator: str
    recorded_at: str

    def to_record(self) -> dict[str, Any]:
        """The note as a JSON-ready mapping."""
        record = asdict(self)
        record["category"] = self.category.value
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> SheetNote:
        """Read a stored note."""
        return cls(
            note_id=str(record["note_id"]),
            scan_id=int(record["scan_id"]),
            batch_id=str(record.get("batch_id", "")),
            file_name=str(record.get("file_name", "")),
            image_sha256=str(record.get("image_sha256", "")),
            category=NoteCategory(record["category"]),
            detail=str(record.get("detail", "")),
            text=str(record.get("text", "")),
            operator=str(record.get("operator", "")),
            recorded_at=str(record.get("recorded_at", "")),
        )


def add_note(
    project_root: Path,
    *,
    scan_id: int,
    batch_id: str,
    file_name: str,
    image_sha256: str,
    category: NoteCategory,
    operator: str,
    detail: str = "",
    text: str = "",
) -> SheetNote:
    """Record a note about a sheet.

    Raises:
        SheetNoteError: No operator name (a note must be attributable), or
            the note could not be written.
    """
    operator = operator.strip()
    if not operator:
        raise SheetNoteError(
            "A sheet note needs an operator name",
            user_message="Enter your name in Settings before flagging a sheet.",
        )
    note = SheetNote(
        note_id=uuid.uuid4().hex,
        scan_id=int(scan_id),
        batch_id=batch_id,
        file_name=file_name,
        image_sha256=image_sha256,
        category=category,
        detail=detail.strip(),
        text=text.strip(),
        operator=operator,
        recorded_at=utc_now(),
    )
    try:
        append_record(EvidenceLayout.for_project(project_root).sheet_notes, note.to_record())
    except OSError as exc:
        raise SheetNoteError(
            f"Could not write the sheet note: {exc}",
            user_message="The note could not be saved (is the disk full or read-only?).",
        ) from exc
    return note


def sheet_identity(database: ProjectDatabase, scan_id: int) -> tuple[str, str] | None:
    """``(batch id, content SHA-256)`` of a scan, or ``None`` when it is unknown."""
    from omr_scanner.database.models import BatchScan

    with database.session() as session:
        row = session.get(BatchScan, scan_id)
        if row is None:
            return None
        return str(row.batch_id), str(row.content_sha256 or "")


def load_notes(project_root: Path) -> list[SheetNote]:
    """Every note, oldest first. Unreadable records are skipped."""
    notes: list[SheetNote] = []
    for record in read_records(EvidenceLayout.for_project(project_root).sheet_notes):
        try:
            notes.append(SheetNote.from_record(record))
        except (KeyError, ValueError, TypeError):
            continue
    return notes


def current_notes(project_root: Path) -> dict[int, SheetNote]:
    """The latest note for each sheet, keyed by scan id."""
    latest: dict[int, SheetNote] = {}
    for note in load_notes(project_root):
        latest[note.scan_id] = note
    return latest


__all__ = [
    "NoteCategory",
    "SheetNote",
    "SheetNoteError",
    "add_note",
    "current_notes",
    "load_notes",
    "sheet_identity",
]
