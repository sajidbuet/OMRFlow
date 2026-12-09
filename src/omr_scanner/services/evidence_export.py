"""The exam-day evidence package.

Purpose:
    Gather, in one folder or ZIP, everything the development computer needs
    to understand an exam day: a consistent copy of the project (database,
    templates, keys, rosters, exports, the evidence folder), the scanned
    images, the application and project logs, freeze reports, and a generated
    ``SUMMARY.md`` - each file listed with its SHA-256 in ``manifest.json``.

**This package contains candidate data** (rolls, answers, scans). It is meant
to be carried by hand to the development computer, never attached to a public
issue. Unlike :mod:`omr_scanner.services.diagnostics`'s privacy-safe support
bundle, it excludes nothing examination-related on purpose.

Responsibilities:
    * :func:`export_evidence_package` - the one entry point.
    * :func:`build_summary` - the human-readable overview, from a database
      snapshot and the evidence folder.

Invariants:
    * The source project is only read. The database is copied with SQLite's
      online backup API (a consistent snapshot even while it is open), never
      by copying the live file.
    * A scan a batch references but that is missing on disk is reported in
      ``scan_map.csv`` and the manifest, never fatal.
    * Nothing is sent anywhere.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import logging
import shutil
import sqlite3
import tempfile
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from omr_scanner import __version__
from omr_scanner.domain.project import DATABASE_FILE_NAME, ProjectDirectory
from omr_scanner.errors import OMRScannerError
from omr_scanner.services import operator_report, sheet_notes
from omr_scanner.services.diagnostics import environment_info
from omr_scanner.services.evidence_store import EVIDENCE_DIR_NAME, EvidenceLayout, read_records

_LOGGER = logging.getLogger(__name__)

PACKAGE_FORMAT = 1

CANDIDATE_DATA_WARNING = (
    "This evidence package contains candidate data: roll numbers, recognised "
    "answers, scores and scanned answer sheets. Carry it to the development "
    "computer on a drive you control. Never attach it to a public issue or "
    "send it to anyone else."
)

_SKIPPED_PROJECT_ENTRIES = frozenset(
    {
        DATABASE_FILE_NAME,  # copied as a consistent snapshot instead
        DATABASE_FILE_NAME + "-journal",
        DATABASE_FILE_NAME + "-wal",
        DATABASE_FILE_NAME + "-shm",
        ProjectDirectory.SCANS_ALIGNED.value,  # derived; regenerated on demand
        "backups",  # older database copies; the snapshot supersedes them
        ".omrflow.lock",
    }
)

ProgressCallback = Callable[[int, int, str], None]
"""``(files done, files total, current item)``."""


class EvidenceExportError(OMRScannerError):
    """The package could not be written."""


class ExportCancelledError(EvidenceExportError):
    """The operator cancelled the export."""


@dataclass(frozen=True, slots=True)
class EvidenceExportResult:
    """What was written."""

    path: Path
    file_count: int
    total_bytes: int
    missing_scans: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass
class _Entry:
    arcname: str
    size: int
    sha256: str


@dataclass
class _Plan:
    """Files to copy: ``(source, arcname)``."""

    files: list[tuple[Path, str]] = field(default_factory=list)
    missing_scans: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scan_map: list[dict[str, Any]] = field(default_factory=list)


# ----------------------------------------------------------------------
# Sinks: a folder or a ZIP, both hashing what they write
# ----------------------------------------------------------------------
class _Sink:
    def __init__(self) -> None:
        self.entries: list[_Entry] = []

    def add_file(self, source: Path, arcname: str) -> None:
        raise NotImplementedError

    def add_bytes(self, data: bytes, arcname: str, *, listed: bool = True) -> None:
        raise NotImplementedError

    def close(self) -> None:
        """Finish writing."""

    def abort(self) -> None:
        """Remove what was written."""


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class _FolderSink(_Sink):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        root.mkdir(parents=True, exist_ok=False)

    def add_file(self, source: Path, arcname: str) -> None:
        target = self.root / arcname
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        self.entries.append(_Entry(arcname, target.stat().st_size, _hash_file(target)))

    def add_bytes(self, data: bytes, arcname: str, *, listed: bool = True) -> None:
        target = self.root / arcname
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if listed:
            self.entries.append(_Entry(arcname, len(data), hashlib.sha256(data).hexdigest()))

    def abort(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


class _ZipSink(_Sink):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        if path.exists():
            raise EvidenceExportError(
                f"{path} already exists", user_message=f"{path.name} already exists."
            )
        self._zip = zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True)

    def add_file(self, source: Path, arcname: str) -> None:
        # Images are already compressed; deflating them only costs time.
        compress = (
            zipfile.ZIP_STORED
            if source.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".zip"}
            else zipfile.ZIP_DEFLATED
        )
        self._zip.write(source, arcname, compress_type=compress)
        self.entries.append(_Entry(arcname, source.stat().st_size, _hash_file(source)))

    def add_bytes(self, data: bytes, arcname: str, *, listed: bool = True) -> None:
        self._zip.writestr(arcname, data)
        if listed:
            self.entries.append(_Entry(arcname, len(data), hashlib.sha256(data).hexdigest()))

    def close(self) -> None:
        self._zip.close()

    def abort(self) -> None:
        with contextlib.suppress(Exception):
            self._zip.close()
        self.path.unlink(missing_ok=True)


# ----------------------------------------------------------------------
# Planning
# ----------------------------------------------------------------------
def _walk(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True


def _plan_project(project_root: Path, include_scans: bool, plan: _Plan) -> None:
    scans_dir = ProjectDirectory.SCANS_ORIGINAL.value
    for entry in sorted(project_root.iterdir()):
        if entry.name in _SKIPPED_PROJECT_ENTRIES:
            continue
        if entry.name == scans_dir and not include_scans:
            continue
        if entry.is_file():
            plan.files.append((entry, f"project/{entry.name}"))
        elif entry.is_dir():
            for path in _walk(entry):
                relative = path.relative_to(project_root).as_posix()
                plan.files.append((path, f"project/{relative}"))


def _plan_scans(
    snapshot: Path, project_root: Path, include_scans: bool, plan: _Plan
) -> None:
    """Map every scan row to where it is in the package; copy outside files."""
    connection = sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT scan_id, batch_id, source_path, filename, content_sha256, status "
            "FROM batch_scan ORDER BY scan_id"
        ).fetchall()
    except sqlite3.Error as exc:
        plan.warnings.append(f"scan list unavailable: {exc}")
        rows = []
    finally:
        connection.close()

    copied: dict[str, str] = {}
    for scan_id, batch_id, source_path, filename, sha256, status in rows:
        source = Path(str(source_path))
        if not source.is_absolute():
            source = project_root / source
        location = ""
        if not include_scans:
            location = "not included"
        elif not source.is_file():
            location = "missing"
            plan.missing_scans.append(str(source_path))
        elif _is_within(source, project_root):
            location = "project/" + source.resolve().relative_to(project_root.resolve()).as_posix()
        else:
            key = str(source.resolve())
            if key not in copied:
                copied[key] = f"scans/external/{scan_id:06d}_{source.name}"
                plan.files.append((source, copied[key]))
            location = copied[key]
        plan.scan_map.append(
            {
                "scan_id": scan_id,
                "batch_id": batch_id,
                "file_name": filename,
                "status": status,
                "content_sha256": sha256,
                "original_path": source_path,
                "in_package": location,
            }
        )


def _plan_app_logs(app_log_dir: Path | None, plan: _Plan) -> None:
    if app_log_dir is None or not app_log_dir.is_dir():
        return
    for path in sorted(app_log_dir.iterdir()):
        if path.is_file() and (path.name.startswith("omrflow") and (
            ".log" in path.name or path.suffix == ".txt"
        )):
            plan.files.append((path, f"logs/app/{path.name}"))


# ----------------------------------------------------------------------
# Database snapshot and readable extracts
# ----------------------------------------------------------------------
def _snapshot_database(database_path: Path, destination: Path) -> None:
    source = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _audit_csv(snapshot: Path) -> bytes:
    connection = sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True)
    try:
        cursor = connection.execute("SELECT * FROM audit_event ORDER BY event_id")
        header = [column[0] for column in cursor.description]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(header)
        writer.writerows(cursor.fetchall())
    except sqlite3.Error:
        return b""
    finally:
        connection.close()
    return buffer.getvalue().encode("utf-8")


def _scan_map_csv(rows: list[dict[str, Any]]) -> bytes:
    buffer = io.StringIO()
    fields = ["scan_id", "batch_id", "file_name", "status", "content_sha256",
              "original_path", "in_package"]
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


# ----------------------------------------------------------------------
# Summary
# ----------------------------------------------------------------------
def _query(connection: sqlite3.Connection, sql: str) -> list[tuple[Any, ...]]:
    try:
        return connection.execute(sql).fetchall()
    except sqlite3.Error:
        return []


def _table(rows: list[tuple[Any, ...]], header: tuple[str, str]) -> list[str]:
    if not rows:
        return ["_None._", ""]
    lines = [f"| {header[0]} | {header[1]} |", "|---|---|"]
    lines += [f"| {key or '(blank)'} | {value} |" for key, value in rows]
    return [*lines, ""]


def build_summary(snapshot: Path, project_root: Path) -> str:
    """A Markdown overview of the exam day, for the developer who opens the package."""
    lines = [
        "# OMRFlow evidence summary",
        "",
        f"Generated {datetime.now(UTC).isoformat()} by OMRFlow {__version__}.",
        "",
        "> " + CANDIDATE_DATA_WARNING,
        "",
    ]
    connection = sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True)
    try:
        lines += ["## Sheets", ""]
        lines += _table(
            _query(connection, "SELECT status, count(*) FROM batch_scan GROUP BY status "
                   "ORDER BY count(*) DESC"),
            ("Status", "Sheets"),
        )
        lines += ["## Sessions and batches", ""]
        sessions = _query(connection, "SELECT count(*) FROM scan_session")
        batches = _query(connection, "SELECT count(*) FROM scan_batch")
        lines += [
            f"- Scan sessions: {sessions[0][0] if sessions else 'unknown'}",
            f"- Batches: {batches[0][0] if batches else 'unknown'}",
            "",
        ]
        timing = _query(
            connection,
            "SELECT count(*), avg(duration_seconds), max(duration_seconds) "
            "FROM batch_scan WHERE duration_seconds > 0",
        )
        if timing and timing[0][0]:
            count, mean, worst = timing[0]
            lines += [
                f"- Read time per sheet: mean {mean:.2f} s, slowest {worst:.2f} s "
                f"({count} sheets timed)",
                "",
            ]
        lines += ["## Review conflicts", ""]
        lines += _table(
            _query(connection, "SELECT conflict_type || ' / ' || state, count(*) "
                   "FROM review_conflict GROUP BY conflict_type, state "
                   "ORDER BY count(*) DESC"),
            ("Type / state", "Conflicts"),
        )
        lines += ["## Operator actions (audit ledger)", ""]
        lines += _table(
            _query(connection,
                   "SELECT coalesce(nullif(reviewer, ''), '(system)') || ': ' || action, "
                   "count(*) FROM audit_event GROUP BY reviewer, action "
                   "ORDER BY count(*) DESC"),
            ("Operator: action", "Events"),
        )
    finally:
        connection.close()

    notes = sheet_notes.current_notes(project_root)
    lines += ["## Sheet notes (latest per sheet)", ""]
    counts = Counter(note.category for note in notes.values())
    lines += _table(
        [(category.label, counts[category]) for category in sheet_notes.NoteCategory
         if counts[category]],
        ("Category", "Sheets"),
    )
    verified = counts[sheet_notes.NoteCategory.VERIFIED_CORRECT]
    wrong = (counts[sheet_notes.NoteCategory.MACHINE_WRONG]
             + counts[sheet_notes.NoteCategory.IDENTITY_WRONG])
    if verified + wrong:
        # No percentage on purpose: wrong readings are flagged when noticed
        # and correct ones when someone chooses to check, so the ratio of the
        # two is not an accuracy rate.
        lines += [
            f"Operator-flagged sheets: {verified} verified correct by hand, {wrong} with a "
            "wrong reading. Chosen by the operator, not sampled at random - not an "
            "accuracy rate.",
            "",
        ]

    reports = operator_report.load_reports(project_root)
    lines += ["## Operator reports", ""]
    if not reports:
        lines += ["_None._", ""]
    def stated(value: object) -> str:
        return "not stated" if value is None else str(value)

    for report in reports:
        contact = ", ".join(
            value for value in (report.operator_email, report.operator_phone) if value
        )
        lines += [
            f"- {report.created_at} by {report.operator}"
            f"{f' ({contact})' if contact else ''}: scanner "
            f"{report.scanner_model or 'not stated'}, confidence: {report.confidence}; "
            f"hand-checked {stated(report.sheets_hand_checked)}, "
            f"mismatches {stated(report.hand_check_mismatches)}",
        ]
    lines.append("")

    layout = EvidenceLayout.for_project(project_root)
    activity = read_records(layout.activity_log)
    lines += ["## Operator activity", ""]
    if not activity:
        lines += ["_No activity recorded (evidence collection was off)._", ""]
    else:
        stage_seconds: dict[str, float] = {}
        for record in activity:
            if record.get("event") == "stage_left":
                stage = str(record.get("stage"))
                stage_seconds[stage] = stage_seconds.get(stage, 0.0) + float(
                    record.get("seconds") or 0
                )
        events = Counter(str(record.get("event")) for record in activity)
        lines += [f"- Events recorded: {len(activity)}, from {activity[0].get('t')} to "
                  f"{activity[-1].get('t')}", ""]
        ordered = sorted(stage_seconds.items(), key=lambda item: -item[1])
        lines += _table(
            [(stage, f"{seconds / 60:.1f} min") for stage, seconds in ordered],
            ("Stage", "Time shown"),
        )
        lines += _table(events.most_common(), ("Event", "Count"))
        if events.get("error") or events.get("freeze"):
            lines += [f"**Errors: {events.get('error', 0)}, freezes: "
                      f"{events.get('freeze', 0)}** - see `operator/activity` lines and "
                      "`logs/app/`.", ""]
    telemetry_dir = layout.telemetry_dir
    telemetry = sorted(telemetry_dir.glob("*.jsonl")) if telemetry_dir.is_dir() else []
    diagnostics = layout.diagnostics_dir
    image_count = sum(1 for _ in diagnostics.rglob("*.png")) if diagnostics.is_dir() else 0
    lines += [
        "## Diagnostics",
        "",
        f"- Telemetry files: {len(telemetry)}",
        f"- Staged recognition images: {image_count}",
        "",
    ]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------
def default_package_name(project_name: str, moment: datetime | None = None) -> str:
    """``OMRFlow-evidence-<project>-<UTC time>``, safe as a file name."""
    moment = moment or datetime.now(UTC)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in project_name)[:60]
    return f"OMRFlow-evidence-{safe or 'project'}-{moment.strftime('%Y%m%dT%H%M%SZ')}"


def export_evidence_package(
    project_root: Path,
    destination: Path,
    *,
    as_zip: bool,
    include_scans: bool = True,
    app_log_dir: Path | None = None,
    operator: str = "",
    operator_email: str = "",
    operator_phone: str = "",
    settings: Mapping[str, Any] | None = None,
    extra_environment: Mapping[str, str] | None = None,
    progress: ProgressCallback | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> EvidenceExportResult:
    """Write the evidence package for ``project_root``.

    Args:
        project_root: The project to export. Only read.
        destination: The package to create - a folder, or a ``.zip`` file when
            ``as_zip``. Must not exist and must not be inside the project.
        as_zip: Write one ZIP instead of a folder.
        include_scans: Include the scanned images (the project's own copies
            and any files batches only reference).
        app_log_dir: The application log folder (rotated logs, freeze reports).
        operator: Who made the export, recorded in the manifest.
        operator_email: Their email, recorded in the manifest.
        operator_phone: Their phone number, recorded in the manifest.
        settings: The evidence settings in force, recorded in the manifest.
        extra_environment: Facts this layer cannot know (Qt's version).
        progress: Called after each file.
        cancelled: Polled between files; returning ``True`` stops the export
            and removes what was written.

    Raises:
        EvidenceExportError: Bad destination, or a write failed.
        ExportCancelledError: ``cancelled`` returned ``True``.
    """
    project_root = project_root.expanduser().resolve()
    destination = destination.expanduser().resolve()
    database_path = project_root / DATABASE_FILE_NAME
    if not database_path.is_file():
        raise EvidenceExportError(
            f"{project_root} has no database",
            user_message="This folder is not an OMRFlow project (no database).",
        )
    if _is_within(destination, project_root):
        raise EvidenceExportError(
            "destination inside project",
            user_message="Choose a location outside the project folder.",
        )
    if destination.exists():
        raise EvidenceExportError(
            f"{destination} exists", user_message=f"{destination.name} already exists."
        )
    started = datetime.now(UTC)

    with tempfile.TemporaryDirectory(prefix="omrflow-evidence-") as scratch:
        snapshot = Path(scratch) / DATABASE_FILE_NAME
        try:
            _snapshot_database(database_path, snapshot)
        except sqlite3.Error as exc:
            raise EvidenceExportError(
                f"database snapshot failed: {exc}",
                user_message="The project database could not be copied.",
            ) from exc

        plan = _Plan()
        _plan_project(project_root, include_scans, plan)
        _plan_scans(snapshot, project_root, include_scans, plan)
        _plan_app_logs(app_log_dir, plan)
        total = len(plan.files) + 4

        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            sink: _Sink = _ZipSink(destination) if as_zip else _FolderSink(destination)
        except OSError as exc:
            raise EvidenceExportError(
                str(exc), user_message=f"Could not create {destination.name}: {exc}"
            ) from exc
        try:
            done = 0

            def step(label: str) -> None:
                nonlocal done
                done += 1
                if progress is not None:
                    progress(done, total, label)
                if cancelled is not None and cancelled():
                    raise ExportCancelledError("cancelled", user_message="Export cancelled.")

            sink.add_file(snapshot, f"project/{DATABASE_FILE_NAME}")
            step(DATABASE_FILE_NAME)
            for source, arcname in plan.files:
                try:
                    sink.add_file(source, arcname)
                except OSError as exc:
                    plan.warnings.append(f"{arcname}: {exc}")
                step(arcname)
            sink.add_bytes(_scan_map_csv(plan.scan_map), "scans/scan_map.csv")
            audit = _audit_csv(snapshot)
            if audit:
                sink.add_bytes(audit, "operator/audit_events.csv")
            step("scan map and audit")
            sink.add_bytes(build_summary(snapshot, project_root).encode("utf-8"), "SUMMARY.md")
            step("SUMMARY.md")
            sink.add_bytes(
                CANDIDATE_DATA_WARNING.encode("utf-8") + b"\n", "README-CONFIDENTIAL.txt"
            )

            manifest = {
                "format": PACKAGE_FORMAT,
                "application": "OMRFlow",
                "application_version": __version__,
                "created_at": datetime.now(UTC).isoformat(),
                "export_started_at": started.isoformat(),
                "operator": operator,
                "operator_email": operator_email,
                "operator_phone": operator_phone,
                "project_name": project_root.name,
                "includes_scans": include_scans,
                "evidence_settings": dict(settings or {}),
                "environment": environment_info(extra_environment),
                "confidential": CANDIDATE_DATA_WARNING,
                "layout": {
                    "project/": "consistent copy of the project; database by SQLite backup; "
                    f"evidence in project/{EVIDENCE_DIR_NAME}/",
                    "scans/": "scan_map.csv; scans/external/ holds files batches only referenced",
                    "logs/app/": "application logs and freeze reports",
                    "operator/": "audit_events.csv (readable copy of the audit ledger)",
                },
                "missing_scans": plan.missing_scans,
                "warnings": plan.warnings,
                "files": [
                    {"path": entry.arcname, "bytes": entry.size, "sha256": entry.sha256}
                    for entry in sink.entries
                ],
            }
            sink.add_bytes(
                json.dumps(manifest, indent=2, default=str).encode("utf-8"),
                "manifest.json",
                listed=False,
            )
            step("manifest.json")
            sink.close()
        except BaseException:
            sink.abort()
            raise

    total_bytes = sum(entry.size for entry in sink.entries)
    _LOGGER.info(
        "Wrote evidence package %s: %d files, %d bytes, %d missing scans",
        destination.name, len(sink.entries), total_bytes, len(plan.missing_scans),
    )
    return EvidenceExportResult(
        path=destination,
        file_count=len(sink.entries),
        total_bytes=total_bytes,
        missing_scans=tuple(plan.missing_scans),
        warnings=tuple(plan.warnings),
    )


__all__ = [
    "CANDIDATE_DATA_WARNING",
    "EvidenceExportError",
    "EvidenceExportResult",
    "ExportCancelledError",
    "build_summary",
    "default_package_name",
    "export_evidence_package",
]
