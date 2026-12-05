"""Durable batch state: what survives closing the window (Phase 5).

Purpose:
    Give every scan in a batch a record that outlives the process that read it,
    so a run interrupted after nine thousand of ten thousand sheets resumes
    rather than restarts.

Responsibilities:
    * :func:`create_batch` / :func:`register_scans` - enumerate the work once.
    * :func:`record_results` - commit finished sheets incrementally.
    * :func:`recover_interrupted` - repair state left behind by a crash.
    * :func:`resumable_scans` / :func:`failed_scans` - what is left to do.
    * :func:`check_compatibility` - refuse to mix results produced under
      different rules.
    * :func:`load_summary` / :func:`list_batches` - what the GUI reads.

What does NOT belong here:
    * Recognition, naming, copying or progress semantics. Those are
      :mod:`omr_scanner.services.batch_processor`, which knows nothing about
      this module - persistence is attached to it through its existing
      ``on_result`` hook, so a caller with no project (a test, a command line
      tool, the benchmark) runs exactly the code path it always did.
    * Qt. Everything here runs on whichever thread the coordinator is on.

Who writes, and why that matters:
    Only the coordinating process ever writes these tables, one thread at a
    time. Worker processes return recognition results and nothing else - they
    never open the database, never assign an output name and never touch shared
    state. SQLite is a single-writer store and the architecture keeps it that
    way by construction rather than by locking discipline.

Why results are committed in groups:
    One transaction per sheet is one fsync per sheet. On a spinning disk or a
    synchronised folder that dominates the run, and the work it protects is a
    few hundred milliseconds of recognition. Results are therefore buffered by
    :class:`BatchRecorder` and flushed on whichever of
    :data:`FLUSH_EVERY_SCANS` or :data:`FLUSH_INTERVAL_SECONDS` comes first, so
    an abrupt termination costs at most a second or two of finished work
    instead of the whole run. The bound is a documented trade, not an accident.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import CursorResult, delete, func, insert, select, update

from omr_scanner.database.models import (
    BatchScan,
    BatchScanHistory,
    BatchStatus,
    ScanBatch,
    ScanJobStatus,
)
from omr_scanner.errors import OMRScannerError
from omr_scanner.services.recognition_models import (
    ENGINE_VERSION,
    RecognitionOutcome,
    ScanResult,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence

    from sqlalchemy.orm import Session

    from omr_scanner.database.engine import ProjectDatabase
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services.batch_processor import ProcessedScan
    from omr_scanner.services.conflict_policy import ConflictPolicy

_LOGGER = logging.getLogger(__name__)


class BatchSealedError(OMRScannerError):
    """A scan was added to a sealed batch, whose membership is final."""


_IN_CLAUSE_CHUNK = 900
"""Scan ids per ``IN (...)`` query: under SQLite's bound-parameter limit."""


FLUSH_EVERY_SCANS = 25
"""How many finished sheets a recorder buffers before committing.

Twenty-five sheets is a few seconds of work on any machine this runs on, and
one transaction per twenty-five sheets keeps the cost of durability under a
percent of the run. See the module docstring."""

FLUSH_INTERVAL_SECONDS = 2.0
"""Longest a finished sheet may sit unpersisted, however slow the batch.

Without this, a batch of very slow sheets would hold results in memory for
minutes - the count-based rule alone is not enough when the count rises slowly."""

OUTCOME_TO_STATUS: dict[str, ScanJobStatus] = {
    RecognitionOutcome.COMPLETE.value: ScanJobStatus.COMPLETED,
    RecognitionOutcome.REVIEW.value: ScanJobStatus.WARNING,
    RecognitionOutcome.REGISTRATION_FAILED.value: ScanJobStatus.FAILED,
    RecognitionOutcome.ERROR.value: ScanJobStatus.FAILED,
}
"""Recognition outcome to durable job status.

A table rather than branching, and one that covers every outcome a *finished*
sheet can have. ``PENDING`` is deliberately absent: it is not an outcome, and a
result carrying it would mean the pipeline handed back something it had not
actually read."""


class ErrorCategory:
    """Coarse, stable groupings for why a sheet failed.

    Deliberately few and deliberately derived from the engine's own
    :class:`~omr_scanner.services.recognition_models.StatusCode` rather than
    from message text: an operator triaging four hundred failures needs to know
    whether they are looking at one bad scanner batch or four hundred different
    problems, and a category parsed out of English prose would stop being true
    the first time a sentence was reworded.
    """

    NONE = ""
    IMAGE = "image"
    """The file could not be decoded at all."""
    REGISTRATION = "registration"
    """The page could not be rectified - markers or orientation."""
    TEMPLATE = "template"
    """The template cannot describe this sheet."""
    PROCESSING = "processing"
    """An unexpected failure inside recognition."""


_STATUS_CODE_CATEGORY: tuple[tuple[str, str], ...] = (
    ("IMAGE_LOAD_ERROR", ErrorCategory.IMAGE),
    ("MARKER_NOT_FOUND", ErrorCategory.REGISTRATION),
    ("ORIENTATION_FAILED", ErrorCategory.REGISTRATION),
    ("ALIGNMENT_FAILED", ErrorCategory.REGISTRATION),
    ("INVALID_TEMPLATE", ErrorCategory.TEMPLATE),
    ("PROCESSING_ERROR", ErrorCategory.PROCESSING),
)
"""Checked in order; the first status code a result carries decides. Ordered
most-specific first, so a result that both failed to load *and* failed to
align is reported as the load failure that caused it."""


def categorise_error(result: ScanResult) -> str:
    """Return the :class:`ErrorCategory` for a failed result, or ``""``.

    Args:
        result: The recognition result to classify.

    Returns:
        The category, or an empty string for a result that did not fail.
    """
    if result.outcome not in (
        RecognitionOutcome.ERROR,
        RecognitionOutcome.REGISTRATION_FAILED,
    ):
        return ErrorCategory.NONE
    for code, category in _STATUS_CODE_CATEGORY:
        if code in result.status_codes:
            return category
    return ErrorCategory.PROCESSING


@dataclass(frozen=True, slots=True)
class BatchIdentity:
    """What a batch was run with, for the compatibility check on resume.

    Attributes:
        template_id: The template's stable id.
        template_name: Its display name, for a message a human reads.
        template_path: Where it was loaded from.
        geometry_fingerprint: Hash of the template's page, markers and zones.
        recognition_fingerprint: Hash of its recognition settings, template
            level and per zone.
        engine_version: The recognition engine's behaviour version.
    """

    template_id: str = ""
    template_name: str = ""
    template_path: str = ""
    geometry_fingerprint: str = ""
    recognition_fingerprint: str = ""
    engine_version: str = ENGINE_VERSION

    @classmethod
    def of(cls, template: OmrTemplate, template_path: Path | None = None) -> BatchIdentity:
        """Capture the identity of ``template`` as it stands right now."""
        return cls(
            template_id=template.template_id,
            template_name=template.name,
            template_path=str(template_path) if template_path is not None else "",
            geometry_fingerprint=template.geometry_fingerprint(),
            recognition_fingerprint=template.recognition_fingerprint(),
            engine_version=ENGINE_VERSION,
        )


@dataclass(frozen=True, slots=True)
class CompatibilityVerdict:
    """Whether a stored batch may be resumed with the current configuration.

    Attributes:
        compatible: ``True`` when nothing material has changed.
        differences: One plain sentence per difference found, worst first.
            Empty when ``compatible``.
    """

    compatible: bool
    differences: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        """Every difference as one paragraph, for a dialog."""
        return " ".join(self.differences)


@dataclass(frozen=True, slots=True)
class BatchSummary:
    """Counts describing one stored batch, for a list or a header.

    Attributes:
        batch_id: The batch's stable id.
        created_at: When it was first registered.
        updated_at: When it last changed.
        source_folder: Where its scans came from.
        template_name: The template it was run with.
        status: Its :class:`~omr_scanner.database.models.BatchStatus` value.
        total: How many scans it contains.
        completed: Read cleanly.
        warning: Read, needing review.
        failed: Could not be read.
        pending: Never attempted, or left over from a cancelled run.
    """

    batch_id: str
    created_at: datetime
    updated_at: datetime
    source_folder: str
    template_name: str
    status: str
    total: int
    completed: int = 0
    warning: int = 0
    failed: int = 0
    pending: int = 0

    @property
    def processed(self) -> int:
        """Scans that reached a terminal state.

        The definition the progress bar uses (``completed + warning + failed``):
        a sheet that failed is still a sheet that finished.
        """
        return self.completed + self.warning + self.failed

    @property
    def is_finished(self) -> bool:
        """Whether nothing remains to process."""
        return self.pending == 0 and self.total > 0

    @property
    def resume_label(self) -> str:
        """One line describing what resuming this batch would do."""
        if self.is_finished:
            return f"{self.total} scan(s), all processed"
        return f"{self.processed} of {self.total} processed - {self.pending} remaining"


def _now() -> datetime:
    """Current UTC time. One place, so every timestamp agrees."""
    return datetime.now(UTC)


def new_batch_id() -> str:
    """Return a fresh batch identifier.

    A UUID4 hex string rather than an auto-increment integer: a batch id
    travels into log lines, file names and (later) report headers, and it must
    not collide when two projects are merged or a database is copied.
    """
    return uuid.uuid4().hex


def create_batch(
    database: ProjectDatabase,
    paths: Sequence[Path],
    *,
    identity: BatchIdentity,
    source_folder: Path | None = None,
    settings: dict[str, Any] | None = None,
    batch_id: str | None = None,
) -> str:
    """Register a batch and every scan in it, all in one transaction.

    Args:
        database: The open project database.
        paths: The scans, in batch order. That order is stored and is what a
            resumed run replays, so duplicate-identifier suffixes stay stable
            across an interruption.
        identity: The template and engine this batch is bound to.
        source_folder: The folder the operator chose, for the batch list.
        settings: Batch options as plain JSON-safe data, recorded so a resume
            can tell the operator what the original run was configured to do.
        batch_id: Override the generated id; for tests.

    Returns:
        The batch id.

    Every scan starts :attr:`~omr_scanner.database.models.ScanJobStatus.PENDING`.
    Nothing is marked processing until a run actually claims it.

    **Every batch belongs to a scan session** (0.1.1 phase 2). This
    lower-level entry point attaches the batch to the project's *active* scan
    session, creating one implicitly when there is none, and never seals
    another batch. The Scan stage uses
    :func:`omr_scanner.services.scan_sessions.start_batch` instead, which also
    seals the session's previous open batch and asks before a template change.
    See :func:`omr_scanner.services.scan_sessions.attach_new_batch` for how a
    template that differs from the session's pin is handled here.
    """
    from omr_scanner.services import scan_sessions

    return scan_sessions.attach_new_batch(
        database,
        paths,
        identity=identity,
        source_folder=source_folder,
        settings=settings,
        batch_id=batch_id,
    )


def insert_batch(
    session: Session,
    paths: Sequence[Path],
    *,
    identity: BatchIdentity,
    source_folder: Path | None = None,
    settings: dict[str, Any] | None = None,
    batch_id: str | None = None,
    scan_session_id: str | None = None,
    role: str = "scan",
) -> str:
    """Add a batch and its scan rows to an open transaction; return its id.

    The single place a ``scan_batch`` row is constructed, so the session
    service can create, attach and audit a batch in **one** transaction.
    """
    identifier = batch_id if batch_id is not None else new_batch_id()
    moment = _now()
    session.add(
        ScanBatch(
            batch_id=identifier,
            created_at=moment,
            updated_at=moment,
            source_folder=str(source_folder) if source_folder is not None else "",
            template_id=identity.template_id,
            template_name=identity.template_name,
            template_path=identity.template_path,
            geometry_fingerprint=identity.geometry_fingerprint,
            recognition_fingerprint=identity.recognition_fingerprint,
            engine_version=identity.engine_version,
            settings_json=json.dumps(settings or {}, sort_keys=True),
            status=BatchStatus.NEW.value,
            total_scans=len(paths),
            scan_session_id=scan_session_id,
            role=role,
        )
    )
    # Flush the parent before adding the children. `batch_scan.batch_id`
    # is a real foreign key and SQLite enforces it immediately (the engine
    # turns `PRAGMA foreign_keys` on), so the batch row has to be on disk
    # inside this transaction before any scan row can reference it.
    session.flush()
    known = _stat_by_listing(paths)
    if paths:
        # One executemany rather than one ORM object (and one INSERT) per
        # scan: registering 6,400 scans held the GUI thread for most of a
        # second when Process All started.
        session.execute(
            insert(BatchScan),
            [
                _scan_values(identifier, index, path, known.get(str(path)))
                for index, path in enumerate(paths)
            ],
        )
    _LOGGER.info(
        "Batch %s registered: %d scan(s) from %s with template '%s' (%s)",
        identifier,
        len(paths),
        source_folder or "(files)",
        identity.template_name,
        role,
    )
    return identifier


def _stat_by_listing(paths: Sequence[Path]) -> dict[str, tuple[int, float]]:
    """Size and modification time of ``paths``, one directory listing per folder.

    ``Path.stat()`` per file costs a system call each - 4.5 s for 6,400 scans
    on a slow drive, all on the GUI thread when Process All registers a batch.
    ``os.scandir`` returns the same two values for a whole folder in one pass
    (on Windows without any per-file call). Folders holding only a few of the
    batch's files are left to the per-file fallback in :func:`_scan_row`, so a
    hand-picked handful from a 50,000-file folder does not list all of it.
    """
    by_folder: dict[Path, set[str]] = {}
    for path in paths:
        by_folder.setdefault(path.parent, set()).add(path.name)
    found: dict[str, tuple[int, float]] = {}
    for folder, names in by_folder.items():
        if len(names) < _LISTING_THRESHOLD:
            continue
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name not in names:
                        continue
                    try:
                        stat = entry.stat()
                    except OSError:
                        continue
                    found[str(folder / entry.name)] = (int(stat.st_size), float(stat.st_mtime))
        except OSError:
            continue
    return found


_LISTING_THRESHOLD = 32
"""Fewer of a batch's files than this in one folder are stat'ed one by one."""


def _scan_row(
    batch_id: str, index: int, path: Path, known: tuple[int, float] | None = None
) -> BatchScan:
    """Build one PENDING scan row (see :func:`_scan_values`)."""
    return BatchScan(**_scan_values(batch_id, index, path, known))


def _scan_values(
    batch_id: str, index: int, path: Path, known: tuple[int, float] | None = None
) -> dict[str, Any]:
    """One PENDING scan row's columns, recording what the file looked like now.

    Size and modification time are captured rather than a content hash: they
    are what a file system already knows, so enumerating ten thousand scans
    stays instant, and they are enough to notice that a source file was
    replaced between the original run and a resume. Hashing every scan would
    read every byte of the batch twice for a check that almost never fires.
    ``known`` carries both from a directory listing (:func:`_stat_by_listing`).
    """
    if known is not None:
        size, modified = known
    else:
        try:
            stat = path.stat()
            size, modified = int(stat.st_size), float(stat.st_mtime)
        except OSError:
            # A file that vanished between the folder listing and now is still
            # a legitimate batch member - it will fail when it is read, with a
            # message that says so, rather than being silently dropped here.
            size, modified = 0, 0.0
    return {
        "batch_id": batch_id,
        "batch_index": index,
        "source_path": str(path),
        "filename": path.name,
        "file_size": size,
        "modified_at": modified,
        "status": ScanJobStatus.PENDING.value,
    }


def add_scans_to_batch(
    database: ProjectDatabase, batch_id: str, paths: Sequence[Path]
) -> int:
    """Register further scans in an existing batch, after the ones it has.

    Args:
        database: The open project database.
        batch_id: The batch to extend.
        paths: Files to add. One already in the batch - by its recorded source
            path - is skipped, so adding the same folder twice changes nothing.

    Returns:
        How many scans were registered.

    Why it exists: before it, a file added to a batch that had already been
    registered was processed but silently never stored - :func:`record_results`
    only updates rows that exist. It extends only an **open** batch - the one
    the Scan stage is building, including a rescan read in the same sitting. A
    rescan for a sheet in a *sealed* batch goes into a new ``rescan`` batch of
    the same session instead, and still counts in the original's batch through
    its confirmed Reject & Rescan link.

    New rows are appended at the end of the batch order and start
    :attr:`~omr_scanner.database.models.ScanJobStatus.PENDING`, exactly as
    :func:`create_batch` registers them, so resume, retry and reprocessing
    treat them like any other scan.

    Raises:
        BatchSealedError: The batch is **sealed** (0.1.1 phase 2): its
            membership is final, so a rescan or a late file belongs in a new
            batch of the same scan session instead. Raised only when ``paths``
            contains a file that is not already a member: offering a sealed
            batch its own members (a resume of its unfinished sheets) is fine.
    """
    if not paths:
        return 0
    moment = _now()
    with database.session() as session:
        batch = session.get(ScanBatch, batch_id)
        if batch is None:
            return 0
        known = set(
            session.scalars(
                select(BatchScan.source_path).where(BatchScan.batch_id == batch_id)
            ).all()
        )
        newcomers = [path for path in paths if str(path) not in known]
        sealed_at = session.scalar(
            select(ScanBatch.sealed_at).where(ScanBatch.batch_id == batch_id)
        )
        if newcomers and sealed_at is not None:
            raise BatchSealedError(
                f"Batch {batch_id} is sealed; {len(newcomers)} new scan(s) refused",
                user_message=(
                    "This batch is sealed: its list of scans is final. New scans "
                    "go into a new batch of the same scan session."
                ),
            )
        highest = session.scalar(
            select(func.max(BatchScan.batch_index)).where(BatchScan.batch_id == batch_id)
        )
        index = int(highest) + 1 if highest is not None else 0
        added = 0
        listed = _stat_by_listing(newcomers)
        for path in paths:
            if str(path) in known:
                continue
            known.add(str(path))
            session.add(_scan_row(batch_id, index, path, listed.get(str(path))))
            index += 1
            added += 1
        if added:
            batch.total_scans = len(known)
            batch.updated_at = moment
    if added:
        _LOGGER.info("Batch %s extended by %d scan(s)", batch_id, added)
    return added


def set_batch_status(database: ProjectDatabase, batch_id: str, status: BatchStatus) -> None:
    """Record a batch's lifecycle state."""
    with database.session() as session:
        session.execute(
            update(ScanBatch)
            .where(ScanBatch.batch_id == batch_id)
            .values(status=status.value, updated_at=_now())
        )


def mark_queued(database: ProjectDatabase, batch_id: str, paths: Sequence[Path]) -> None:
    """Mark the scans a run is about to attempt as queued.

    Called once, before the pool starts. Anything left QUEUED or PROCESSING
    afterwards is what :func:`recover_interrupted` repairs.
    """
    if not paths:
        return
    wanted = {str(path) for path in paths}
    moment = _now()
    with database.session() as session:
        # Plain (id, path) pairs and set-based updates: loading and dirtying
        # one ORM object per scan cost about 0.3 s at 6,400 scans, on the GUI
        # thread, as Process All started.
        ids = [
            scan_id
            for scan_id, source_path in session.execute(
                select(BatchScan.scan_id, BatchScan.source_path).where(
                    BatchScan.batch_id == batch_id
                )
            )
            if source_path in wanted
        ]
        for start in range(0, len(ids), _IN_CLAUSE_CHUNK):
            session.execute(
                update(BatchScan)
                .where(BatchScan.scan_id.in_(ids[start : start + _IN_CLAUSE_CHUNK]))
                .values(status=ScanJobStatus.QUEUED.value, started_at=moment)
            )


def record_results(
    database: ProjectDatabase,
    batch_id: str,
    outcomes: Sequence[ProcessedScan],
    *,
    template: OmrTemplate | None = None,
    policy: ConflictPolicy | None = None,
    claimed_only: bool = False,
) -> int:
    """Persist a group of finished scans in one transaction.

    Args:
        database: The open project database.
        batch_id: The batch the results belong to.
        outcomes: Finished sheets, in any order.
        template: The template the sheets were read with. When given, each
            sheet's **own** conflicts are synchronised in the same transaction
            as its result (0.1.1 phase 3, ADR-0006): the durable work unit is
            "recognition result + the review state it implies", so a sheet can
            never be committed as read while its conflicts are missing. Omitted
            only by recognition-only callers with no Resolve stage (the
            headless stress tool, the benchmark).
        policy: Conflict policy; defaults apply when omitted.
        claimed_only: Compare-and-set (0.1.1 revised phase 6): only rows the
            continuous engine has durably **claimed** (``processing``) are
            written; any other row - already completed, released, or never
            claimed - is left exactly as it is. A result can therefore never
            overwrite a committed sheet or count a second attempt. Off for
            the finite Scan stage, whose rows are ``queued`` (unchanged).

    Returns:
        How many rows were written.

    Raises:
        omr_scanner.errors.DatabaseError: The transaction failed. The caller
            must treat every scan in ``outcomes`` as **not** durably recorded -
            see :class:`BatchRecorder`, which is what surfaces that to the
            operator rather than letting a run report success it cannot back up.
    """
    if not outcomes:
        return 0
    from omr_scanner.services import quality_decisions

    # Asked before the transaction opens: the answer may need a read of its own.
    record_quality = template is not None and quality_decisions.stores_decisions(database)
    moment = _now()
    by_path = {str(item.source_path): item for item in outcomes}
    with database.session() as session:
        statement = (
            select(BatchScan)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.source_path.in_(list(by_path)))
        )
        if claimed_only:
            statement = statement.where(BatchScan.status == ScanJobStatus.PROCESSING.value)
        rows = session.scalars(statement).all()
        for row in rows:
            outcome = by_path.get(row.source_path)
            if outcome is not None:
                _apply_outcome(row, outcome, moment)
        if template is not None:
            from omr_scanner.services import review_store

            session.flush()
            decided: dict[int, ScanResult] = {}
            for row in rows:
                outcome = by_path.get(row.source_path)
                if outcome is None:
                    continue
                review_store.sync_conflicts_in_session(
                    session,
                    batch_id=batch_id,
                    scan_id=row.scan_id,
                    result=outcome.result,
                    template=template,
                    policy=policy,
                )
                decided[row.scan_id] = outcome.result
            # 0.1.1 revised phase 7: the sheet's scan-quality decision is part
            # of the same work unit, so a committed sheet always has one.
            if record_quality:
                quality_decisions.record_decisions_in_session(session, batch_id, decided)
        session.execute(
            update(ScanBatch)
            .where(ScanBatch.batch_id == batch_id)
            .values(updated_at=moment)
        )
    return len(rows)


def _apply_outcome(row: BatchScan, outcome: ProcessedScan, moment: datetime) -> None:
    """Copy one finished sheet's outcome onto its durable row."""
    result = outcome.result
    row.status = OUTCOME_TO_STATUS.get(
        result.outcome.value, ScanJobStatus.FAILED
    ).value
    row.attempt_count += 1
    row.outcome = result.outcome.value
    row.registration = result.registration.value
    row.identifier_value = result.identifier_value
    row.set_code_value = result.set_code_value
    row.output_name = outcome.output_name
    row.output_path = str(outcome.output_path) if outcome.output_path else ""
    row.copied = outcome.copied
    row.error_code = result.error_code
    row.error_category = categorise_error(result)
    row.error_message = result.registration_message or outcome.message
    # The engine's own serialisation, not a hand-rolled projection: it is
    # versioned, round-trips, and gains fields without a migration here.
    row.result_json = json.dumps(result.to_dict(), separators=(",", ":"))
    row.finished_at = moment
    row.duration_seconds = result.elapsed_seconds


def _rows_changed(result: object) -> int:
    """Return how many rows a bulk UPDATE touched.

    ``Session.execute`` is typed as returning the generic ``Result``, which does
    not declare ``rowcount``; every UPDATE actually returns a ``CursorResult``,
    which does. One narrowing here rather than a cast at each call site.
    """
    return int(cast("CursorResult[Any]", result).rowcount or 0)


def mark_cancelled(database: ProjectDatabase, batch_id: str) -> int:
    """Return every unfinished scan to a resumable state after a cancel.

    Returns:
        How many rows were changed.

    A cancelled scan is ``CANCELLED`` rather than ``PENDING`` so the batch list
    can distinguish "never started" from "the operator stopped this"; both are
    resumable (:meth:`~omr_scanner.database.models.ScanJobStatus.is_resumable`).
    """
    with database.session() as session:
        result = session.execute(
            update(BatchScan)
            .where(BatchScan.batch_id == batch_id)
            .where(
                BatchScan.status.in_(
                    [
                        ScanJobStatus.QUEUED.value,
                        ScanJobStatus.PROCESSING.value,
                        ScanJobStatus.PENDING.value,
                    ]
                )
            )
            .values(status=ScanJobStatus.CANCELLED.value)
        )
        session.execute(
            update(ScanBatch)
            .where(ScanBatch.batch_id == batch_id)
            .values(status=BatchStatus.CANCELLED.value, updated_at=_now())
        )
        return _rows_changed(result)


def recover_interrupted(database: ProjectDatabase) -> tuple[int, int]:
    """Repair state left behind by a run that never finished.

    Called when a project is opened. A row can only be ``QUEUED`` or
    ``PROCESSING`` while some process owns it; if this application is starting
    up, no process does, so those rows are stale by definition and nothing else
    would ever move them on. They become ``PENDING`` - never ``FAILED``, because
    "we do not know what happened to this sheet" is not the same as "this sheet
    is bad", and marking it failed would quietly exclude it from a resume.

    Returns:
        ``(batches_repaired, scans_repaired)``.
    """
    stale_states = [ScanJobStatus.QUEUED.value, ScanJobStatus.PROCESSING.value]
    with database.session() as session:
        scans = session.execute(
            update(BatchScan)
            .where(BatchScan.status.in_(stale_states))
            .values(status=ScanJobStatus.PENDING.value, started_at=None)
        )
        batches = session.execute(
            update(ScanBatch)
            .where(ScanBatch.status == BatchStatus.RUNNING.value)
            .values(status=BatchStatus.INTERRUPTED.value, updated_at=_now())
        )
        repaired = (_rows_changed(batches), _rows_changed(scans))
    if repaired[1]:
        _LOGGER.info(
            "Recovered %d scan(s) in %d interrupted batch(es) left mid-processing",
            repaired[1],
            repaired[0],
        )
    return repaired


@dataclass(frozen=True, slots=True)
class ReprocessingRecord:
    """One archived, superseded recognition result (Phase 10, §12/§13).

    Attributes:
        scan_id: The scan this history entry belongs to.
        previous_status: What :class:`~omr_scanner.database.models.ScanJobStatus`
            the row carried immediately before this reprocessing.
        previous_outcome: The superseded recognition outcome.
        previous_attempt_count: How many attempts the row had recorded.
        reason: Why reprocessing was requested.
        requested_by: Who requested it, if known.
        archived_at: When this record was written.
    """

    scan_id: int
    previous_status: str
    previous_outcome: str
    previous_attempt_count: int
    reason: str
    requested_by: str
    archived_at: datetime


def _scan_ids_with_status(
    database: ProjectDatabase, batch_id: str, statuses: Sequence[str]
) -> tuple[int, ...]:
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan.scan_id)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.status.in_(list(statuses)))
            .order_by(BatchScan.batch_index)
        ).all()
    return tuple(int(row) for row in rows)


def mark_for_reprocessing(
    database: ProjectDatabase,
    batch_id: str,
    scan_ids: Sequence[int],
    *,
    reason: str,
    requested_by: str = "",
) -> int:
    """Return the named scans to ``pending``, archiving their current result first.

    Args:
        database: The open project database.
        batch_id: The batch the scans belong to. A scan id that does not
            belong to this batch is silently skipped rather than treated as
            an error - reprocessing is always scoped to one batch, like
            every other batch operation.
        scan_ids: Which scans to reprocess. Duplicates are harmless.
        reason: Why reprocessing was requested (§12: "template edited",
            "answer key changed", an operator's own note, ...). Recorded
            verbatim in the archived history row.
        requested_by: Who asked, if known.

    Returns:
        How many scans were actually changed. A scan already ``pending``
        with no recorded result is left alone and not counted - there is
        nothing to archive and nothing to change, so re-requesting it is a
        harmless no-op rather than a fabricated history entry.

    This is the one primitive "reprocess one sheet", "reprocess selected
    sheets", "reprocess failed sheets" and "reprocess the whole batch" (§12)
    are all built from - see :func:`reprocess_failed_scans` and
    :func:`reprocess_batch` below. It touches nothing else: not
    ``scan_batch``'s own status (recomputed by :func:`finalise_batch` once
    processing actually runs again, never set here), and not Phase 6's or
    Phase 7's own audit ledgers, which record human decisions about a value -
    a different question from "recognition was asked to run again on this
    sheet", which is what :class:`~omr_scanner.database.models.BatchScanHistory`
    exists to answer instead.
    """
    moment = _now()
    wanted = set(scan_ids)
    if not wanted:
        return 0
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.scan_id.in_(wanted))
        ).all()
        changed = 0
        for row in rows:
            if row.status == ScanJobStatus.PENDING.value and not row.result_json:
                continue
            session.add(
                BatchScanHistory(
                    scan_id=row.scan_id,
                    batch_id=batch_id,
                    previous_status=row.status,
                    previous_outcome=row.outcome,
                    previous_attempt_count=row.attempt_count,
                    previous_result_json=row.result_json,
                    previous_content_sha256=row.content_sha256,
                    reason=reason,
                    requested_by=requested_by,
                    archived_at=moment,
                )
            )
            row.status = ScanJobStatus.PENDING.value
            row.started_at = None
            row.finished_at = None
            changed += 1
        if changed:
            session.execute(
                update(ScanBatch).where(ScanBatch.batch_id == batch_id).values(updated_at=moment)
            )
    if changed:
        _LOGGER.info(
            "Marked %d scan(s) in batch %s for reprocessing (%s)", changed, batch_id, reason
        )
    return changed


def reprocess_failed_scans(
    database: ProjectDatabase, batch_id: str, *, reason: str, requested_by: str = ""
) -> int:
    """Reprocess every currently-``failed`` scan in a batch. See :func:`mark_for_reprocessing`."""
    ids = _scan_ids_with_status(database, batch_id, [ScanJobStatus.FAILED.value])
    return mark_for_reprocessing(database, batch_id, ids, reason=reason, requested_by=requested_by)


def reprocess_batch(
    database: ProjectDatabase, batch_id: str, *, reason: str, requested_by: str = ""
) -> int:
    """Reprocess every scan in a batch, whatever its current state.

    See :func:`mark_for_reprocessing`. Used for "reprocess the complete
    batch" (§12) - after, for instance, a template's geometry has changed
    and every previously-completed result is no longer trustworthy.
    """
    with database.session() as session:
        ids = session.scalars(
            select(BatchScan.scan_id).where(BatchScan.batch_id == batch_id)
        ).all()
    return mark_for_reprocessing(
        database, batch_id, [int(item) for item in ids], reason=reason, requested_by=requested_by
    )


def reprocessing_history(database: ProjectDatabase, scan_id: int) -> tuple[ReprocessingRecord, ...]:
    """Return every superseded result archived for one scan, oldest first.

    This is what preserves §13's guarantee for the recognition stage itself:
    reprocessing a sheet twice leaves two records here, not one overwritten
    row, so "what did the machine read the first time, and why was it asked
    to look again" always has an answer.
    """
    with database.session() as session:
        rows = session.scalars(
            select(BatchScanHistory)
            .where(BatchScanHistory.scan_id == scan_id)
            .order_by(BatchScanHistory.archived_at)
        ).all()
    return tuple(
        ReprocessingRecord(
            scan_id=row.scan_id,
            previous_status=row.previous_status,
            previous_outcome=row.previous_outcome,
            previous_attempt_count=row.previous_attempt_count,
            reason=row.reason,
            requested_by=row.requested_by,
            archived_at=row.archived_at,
        )
        for row in rows
    )


def resumable_scans(
    database: ProjectDatabase, batch_id: str, *, include_failed: bool = False
) -> tuple[Path, ...]:
    """Return the scans a resume should process, in batch order.

    Args:
        database: The open project database.
        batch_id: The batch to inspect.
        include_failed: Also return scans that failed, for an explicit retry.
            Off by default: a resume repeats what was never done, and silently
            re-reading a sheet that has already failed twice wastes the
            operator's time without telling them anything new.

    Returns:
        Source paths, ordered by :attr:`~omr_scanner.database.models.BatchScan.batch_index`
        so that duplicate-identifier suffixes come out the same way they would
        have in an uninterrupted run.
    """
    wanted = [
        ScanJobStatus.PENDING.value,
        ScanJobStatus.QUEUED.value,
        ScanJobStatus.PROCESSING.value,
        ScanJobStatus.CANCELLED.value,
    ]
    if include_failed:
        wanted.append(ScanJobStatus.FAILED.value)
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan.source_path)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.status.in_(wanted))
            .order_by(BatchScan.batch_index)
        ).all()
    return tuple(Path(item) for item in rows)


def resumable_scans_window(
    database: ProjectDatabase,
    batch_id: str,
    *,
    after_batch_index: int = -1,
    limit: int,
    include_failed: bool = False,
) -> tuple[tuple[int, Path], ...]:
    """Return up to ``limit`` resumable scans after ``after_batch_index``.

    Args:
        database: The open project database.
        batch_id: The batch to inspect.
        after_batch_index: Only rows with a strictly greater
            :attr:`~omr_scanner.database.models.BatchScan.batch_index` are
            returned - the cursor from a caller's previous call, or ``-1``
            for the first window.
        limit: How many rows to return at most.
        include_failed: As :func:`resumable_scans`.

    Returns:
        ``(batch_index, source_path)`` pairs, ordered by ``batch_index``, so
        a caller's next call resumes exactly where this one left off by
        passing back the last index it saw - never more than ``limit`` rows
        old at once.

    The bounded counterpart to :func:`resumable_scans`, which returns the
    *entire* remaining work list in one Python tuple. For an ordinary batch
    that is harmless; for a 100,000-sheet stress run it means the database,
    not a Python list, stays the authoritative queue -
    :mod:`omr_scanner.evaluation.stress_runner` uses this function, one
    bounded window at a time, for exactly that reason. Kept as a separate
    function rather than changing :func:`resumable_scans` itself: every
    other caller (the Scan page's own "Resume Batch") reads an ordinary,
    much smaller batch in one screen-worth of rows, and changing that
    already-tested contract for a benefit only the stress harness needs
    would be change for its own sake.
    """
    wanted = [
        ScanJobStatus.PENDING.value,
        ScanJobStatus.QUEUED.value,
        ScanJobStatus.PROCESSING.value,
        ScanJobStatus.CANCELLED.value,
    ]
    if include_failed:
        wanted.append(ScanJobStatus.FAILED.value)
    with database.session() as session:
        rows = session.execute(
            select(BatchScan.batch_index, BatchScan.source_path)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.status.in_(wanted))
            .where(BatchScan.batch_index > after_batch_index)
            .order_by(BatchScan.batch_index)
            .limit(limit)
        ).all()
    return tuple((int(index), Path(str(path))) for index, path in rows)


@dataclass(frozen=True, slots=True)
class ScanRowFacts:
    """The parts of one scan's row a single-sheet re-read needs to keep."""

    scan_id: int
    batch_id: str
    source_path: str
    output_name: str
    output_path: str
    copied: bool


def scan_row_facts(database: ProjectDatabase, scan_id: int) -> ScanRowFacts | None:
    """Return one scan's batch, source and output facts, or ``None``."""
    with database.session() as session:
        row = session.get(BatchScan, scan_id)
        if row is None:
            return None
        return ScanRowFacts(
            scan_id=row.scan_id,
            batch_id=row.batch_id,
            source_path=row.source_path,
            output_name=row.output_name or "",
            output_path=row.output_path or "",
            copied=bool(row.copied),
        )


def result_payload(database: ProjectDatabase, scan_id: int) -> dict[str, Any] | None:
    """Return one scan's stored result as plain data, or ``None`` when it has none."""
    with database.session() as session:
        row = session.get(BatchScan, scan_id)
        text = row.result_json if row is not None else ""
    if not text:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def scan_paths(database: ProjectDatabase, batch_id: str) -> tuple[Path, ...]:
    """Return every scan in the batch, in batch order.

    The order matters as much as the contents: it is the order a resumed run
    replays, and therefore the order that decides which of two sheets sharing
    a roll number keeps the plain file name.
    """
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan.source_path)
            .where(BatchScan.batch_id == batch_id)
            .order_by(BatchScan.batch_index)
        ).all()
    return tuple(Path(item) for item in rows)


def scan_ids_by_path(database: ProjectDatabase, batch_id: str) -> dict[Path, int]:
    """Map each of a batch's source paths to its durable scan id.

    What a caller holding :class:`ProcessedScan` results needs in order to
    attach anything to the right row - Phase 6's conflict detection, above all,
    which works from a finished :class:`BatchReport` and has only paths.
    """
    with database.session() as session:
        rows = session.execute(
            select(BatchScan.source_path, BatchScan.scan_id).where(
                BatchScan.batch_id == batch_id
            )
        ).all()
    return {Path(str(path)): int(scan_id) for path, scan_id in rows}


def failed_scans(database: ProjectDatabase, batch_id: str) -> tuple[Path, ...]:
    """Return every failed scan in the batch, in batch order."""
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan.source_path)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.status == ScanJobStatus.FAILED.value)
            .order_by(BatchScan.batch_index)
        ).all()
    return tuple(Path(item) for item in rows)


def completed_results(
    database: ProjectDatabase, batch_id: str
) -> tuple[ScanResult, ...]:
    """Rebuild every finished scan's recognition result from the database.

    This is what makes "resume" honest rather than cosmetic: the results a
    previous run produced come back as real
    :class:`~omr_scanner.services.recognition_models.ScanResult` objects, so a
    CSV exported after resuming covers the whole batch and not just the part
    this session happened to read.

    A row whose stored JSON cannot be decoded is skipped with a log line rather
    than raising - one unreadable record must not cost the other 9,999.
    """
    with database.session() as session:
        rows = session.scalars(
            select(BatchScan)
            .where(BatchScan.batch_id == batch_id)
            .where(BatchScan.result_json != "")
            .order_by(BatchScan.batch_index)
        ).all()
        payloads = [(row.filename, row.result_json) for row in rows]

    results: list[ScanResult] = []
    for filename, payload in payloads:
        try:
            results.append(ScanResult.from_dict(json.loads(payload)))
        except (ValueError, TypeError, KeyError):
            _LOGGER.exception("Stored result for %s could not be decoded", filename)
    return tuple(results)


def results_by_scan(
    database: ProjectDatabase,
    batch_id: str,
    scan_ids: frozenset[int] | set[int] | None = None,
) -> dict[int, ScanResult]:
    """Rebuild every finished scan's result, keyed by its durable scan id.

    The sibling of :func:`completed_results`, which keys by nothing: scoring
    needs to go from a candidate's script to what was read off it, and pairing
    the two lists by position would be a silent mismatch waiting for the first
    batch with an undecodable row in it.

    A row whose stored JSON cannot be decoded is skipped with a log line rather
    than raising - one unreadable record must not cost the other 9,999.
    """
    # Reading and decoding the JSON is the whole cost: a caller wanting some
    # sheets (``scan_ids``) does not pay for the rest of the batch.
    columns = (BatchScan.scan_id, BatchScan.filename, BatchScan.result_json)
    payloads: list[tuple[int, str, str]] = []
    with database.session() as session:
        if scan_ids is None:
            chunks: list[list[int] | None] = [None]
        else:
            ordered = sorted(scan_ids)
            chunks = [
                ordered[start : start + _IN_CLAUSE_CHUNK]
                for start in range(0, len(ordered), _IN_CLAUSE_CHUNK)
            ]
        for chunk in chunks:
            statement = (
                select(*columns)
                .where(BatchScan.batch_id == batch_id)
                .where(BatchScan.result_json != "")
                .order_by(BatchScan.batch_index)
            )
            if chunk is not None:
                statement = statement.where(BatchScan.scan_id.in_(chunk))
            payloads.extend(
                (scan_id, filename, payload)
                for scan_id, filename, payload in session.execute(statement)
            )

    found: dict[int, ScanResult] = {}
    for scan_id, filename, payload in payloads:
        try:
            found[scan_id] = ScanResult.from_dict(json.loads(payload))
        except (ValueError, TypeError, KeyError):
            _LOGGER.exception("Stored result for %s could not be decoded", filename)
    return found


def check_compatibility(
    database: ProjectDatabase, batch_id: str, identity: BatchIdentity
) -> CompatibilityVerdict:
    """Say whether ``identity`` may be used to continue a stored batch.

    Args:
        database: The open project database.
        batch_id: The batch to check.
        identity: What the *current* configuration would run with.

    Returns:
        The verdict. Incompatibility is never resolved here - the operator is
        told what changed and decides, because "resume with the original
        settings" and "reprocess everything with the new ones" are both
        legitimate answers and only they know which one they meant.
    """
    with database.session() as session:
        batch = session.get(ScanBatch, batch_id)
        if batch is None:
            return CompatibilityVerdict(
                compatible=False, differences=("This batch is no longer in the project.",)
            )
        stored = BatchIdentity(
            template_id=batch.template_id,
            template_name=batch.template_name,
            template_path=batch.template_path,
            geometry_fingerprint=batch.geometry_fingerprint,
            recognition_fingerprint=batch.recognition_fingerprint,
            engine_version=batch.engine_version,
        )

    differences: list[str] = []
    if stored.template_id != identity.template_id:
        differences.append(
            f"The batch was processed with template '{stored.template_name}' and the "
            f"loaded template is '{identity.template_name}'."
        )
    elif stored.geometry_fingerprint != identity.geometry_fingerprint:
        differences.append(
            "The template's geometry has been edited since this batch was started, "
            "so bubbles would be sampled from different positions than the scans "
            "already processed."
        )
    if stored.recognition_fingerprint != identity.recognition_fingerprint:
        differences.append(
            "The recognition thresholds have changed since this batch was started, "
            "so the remaining scans would be judged by different rules than the "
            "ones already processed."
        )
    if stored.engine_version != identity.engine_version:
        differences.append(
            f"This batch was processed by recognition engine {stored.engine_version} "
            f"and this build is {identity.engine_version}."
        )
    return CompatibilityVerdict(
        compatible=not differences, differences=tuple(differences)
    )


def _status_counts(session: Session, batch_id: str) -> dict[str, int]:
    """Return ``{status: count}`` for one batch, in a single grouped query.

    Counting in SQL rather than loading every row: a ten-thousand-scan batch's
    summary is four integers, and fetching ten thousand objects to add them up
    would make opening the batch list slower than processing a sheet.
    """
    rows = session.execute(
        select(BatchScan.status, func.count())
        .where(BatchScan.batch_id == batch_id)
        .group_by(BatchScan.status)
    ).all()
    return {str(status): int(count) for status, count in rows}


def load_summary(database: ProjectDatabase, batch_id: str) -> BatchSummary | None:
    """Return one batch's counts, or ``None`` when it does not exist."""
    with database.session() as session:
        batch = session.get(ScanBatch, batch_id)
        if batch is None:
            return None
        return _summary_from(batch, _status_counts(session, batch_id))


def list_batches(database: ProjectDatabase, *, limit: int = 50) -> tuple[BatchSummary, ...]:
    """Return stored batches, most recently updated first."""
    with database.session() as session:
        batches = session.scalars(
            select(ScanBatch).order_by(ScanBatch.updated_at.desc()).limit(limit)
        ).all()
        summaries = [
            _summary_from(batch, _status_counts(session, batch.batch_id))
            for batch in batches
        ]
    return tuple(summaries)


def _summary_from(batch: ScanBatch, counts: dict[str, int]) -> BatchSummary:
    """Build a summary from a batch row and its status histogram."""
    pending = sum(
        counts.get(status.value, 0)
        for status in ScanJobStatus
        if status.is_resumable
    )
    return BatchSummary(
        batch_id=batch.batch_id,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        source_folder=batch.source_folder,
        template_name=batch.template_name,
        status=batch.status,
        total=batch.total_scans,
        completed=counts.get(ScanJobStatus.COMPLETED.value, 0),
        warning=counts.get(ScanJobStatus.WARNING.value, 0),
        failed=counts.get(ScanJobStatus.FAILED.value, 0),
        pending=pending,
    )


def finalise_batch(database: ProjectDatabase, batch_id: str) -> BatchSummary | None:
    """Record the batch's terminal status from what its scans actually say.

    Derived from the rows rather than from "the loop ended": a run that
    finished with thirty-six unreadable sheets is
    :attr:`~omr_scanner.database.models.BatchStatus.COMPLETED_WITH_ERRORS`, and
    reporting it as a plain success is exactly the overclaim this phase exists
    to prevent.
    """
    summary = load_summary(database, batch_id)
    if summary is None:
        return None
    if summary.pending:
        status = BatchStatus.INTERRUPTED
    elif summary.failed:
        status = BatchStatus.COMPLETED_WITH_ERRORS
    else:
        status = BatchStatus.COMPLETED
    set_batch_status(database, batch_id, status)
    # A run boundary: record what the batch was run with (defect 6 of
    # 0.1.0-alpha.2 - the manifest table existed and nothing wrote it).
    from omr_scanner.services import processing_manifest

    processing_manifest.record(database, batch_id, trigger="run_finished")
    return load_summary(database, batch_id)


def delete_batch(database: ProjectDatabase, batch_id: str) -> None:
    """Remove a batch and its scans. Used by tests and housekeeping."""
    with database.session() as session:
        session.execute(delete(BatchScan).where(BatchScan.batch_id == batch_id))
        session.execute(delete(ScanBatch).where(ScanBatch.batch_id == batch_id))


@dataclass
class BatchRecorder:
    """Buffers finished sheets and commits them in groups.

    Attach to a run through
    :func:`~omr_scanner.services.batch_processor.process_batch`'s existing
    ``on_result`` hook - the batch processor itself stays unaware that a
    database exists, which is what keeps it usable with no project open.

    Attributes:
        database: Where to write.
        batch_id: The batch being recorded.
        flush_every: Buffered sheets that trigger a commit.
        flush_interval: Seconds after which a partial buffer is committed.
        persisted: How many sheets have been committed successfully.
        failure: The first persistence failure's message, or ``""``. Non-empty
            means results have been produced that are **not** durably stored,
            which the caller must report rather than quietly finishing (see
            "Persistence failure" in ``docs/scan_workflow.md``).
    """

    database: ProjectDatabase
    batch_id: str
    flush_every: int = FLUSH_EVERY_SCANS
    flush_interval: float = FLUSH_INTERVAL_SECONDS
    persisted: int = 0
    failure: str = ""
    template: OmrTemplate | None = None
    """When set, each sheet's conflicts are committed with its result - the
    durable Scan work unit (ADR-0006). The Scan stage always sets it."""
    policy: ConflictPolicy | None = None
    commit_when_idle: bool = False
    """Commit each sheet on its own whenever the writer is keeping up
    (ADR-0006). A sheet is committed as soon as it arrives unless less time
    has passed since the previous commit finished than that commit took - only
    then does it wait to share the next one. Results arriving slower than a
    commit takes are therefore committed one by one; a backlog coalesces, and
    :attr:`flush_every` / :attr:`flush_interval` still bound any group. The
    Scan stage turns this on; recognition-only callers keep plain grouping."""
    on_commit: Callable[[Sequence[ProcessedScan]], None] | None = None
    """Called, on the recording thread, with the sheets of each successful
    commit - and only then. What the Scan stage counts as *processed* (S3:
    a sheet is never shown done before its work unit is durable)."""
    _buffer: list[ProcessedScan] = field(default_factory=list, repr=False)
    _last_flush: float = field(default_factory=time.monotonic, repr=False)
    _last_commit_seconds: float = field(default=0.0, repr=False)

    @property
    def healthy(self) -> bool:
        """Whether every result so far has been durably recorded."""
        return not self.failure

    @property
    def unsaved(self) -> int:
        """How many finished sheets are buffered but not yet committed."""
        return len(self._buffer)

    def record(self, outcome: ProcessedScan) -> None:
        """Buffer one finished sheet, flushing when the buffer is due."""
        self._buffer.append(outcome)
        since = time.monotonic() - self._last_flush
        due = (
            len(self._buffer) >= self.flush_every
            or since >= self.flush_interval
            or (self.commit_when_idle and since >= self._last_commit_seconds)
        )
        if due:
            self.flush()

    def flush(self) -> bool:
        """Commit whatever is buffered.

        Returns:
            ``True`` when the buffer is now empty and durable. ``False`` when
            the write failed; the buffer is kept so a later flush can retry it,
            and :attr:`failure` records why.
        """
        if not self._buffer:
            self._last_flush = time.monotonic()
            return True
        started = time.monotonic()
        try:
            record_results(
                self.database,
                self.batch_id,
                self._buffer,
                template=self.template,
                policy=self.policy,
            )
        except Exception as exc:
            # Deliberately broad: any storage failure - a full disk, a revoked
            # network share, a locked file - must become a reported condition
            # rather than an exception that ends the run and loses the results
            # still held in memory.
            _LOGGER.exception("Could not persist %d batch result(s)", len(self._buffer))
            if not self.failure:
                self.failure = str(exc)
            return False
        committed = tuple(self._buffer)
        self.persisted += len(committed)
        self._buffer.clear()
        self._last_flush = time.monotonic()
        self._last_commit_seconds = self._last_flush - started
        if self.on_commit is not None:
            self.on_commit(committed)
        return True

    def unsaved_results(self) -> tuple[ProcessedScan, ...]:
        """The finished sheets still buffered because a commit failed.

        Read once a run has ended with :attr:`failure` set, so the page can
        still show (and export) what was read - marked as *not saved*, never
        as processed.
        """
        return tuple(self._buffer)


__all__ = [
    "FLUSH_EVERY_SCANS",
    "FLUSH_INTERVAL_SECONDS",
    "OUTCOME_TO_STATUS",
    "BatchIdentity",
    "BatchRecorder",
    "BatchSealedError",
    "BatchStatus",
    "BatchSummary",
    "CompatibilityVerdict",
    "ErrorCategory",
    "ReprocessingRecord",
    "ScanJobStatus",
    "add_scans_to_batch",
    "categorise_error",
    "check_compatibility",
    "completed_results",
    "create_batch",
    "delete_batch",
    "failed_scans",
    "finalise_batch",
    "insert_batch",
    "list_batches",
    "load_summary",
    "mark_cancelled",
    "mark_for_reprocessing",
    "mark_queued",
    "new_batch_id",
    "record_results",
    "recover_interrupted",
    "reprocess_batch",
    "reprocess_failed_scans",
    "reprocessing_history",
    "resumable_scans",
    "resumable_scans_window",
    "scan_ids_by_path",
    "scan_paths",
    "set_batch_status",
]
