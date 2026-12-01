"""Exam-day evidence collection services (0.1.1-alpha.1).

* the evidence settings and their defaults (collection off);
* the JSON-lines store: durable appends, a torn last line is skipped;
* the activity log and stage timer;
* sheet notes: attribution required, later notes supersede earlier ones;
* operator reports: round trip, never overwritten;
* the evidence package: consistent database copy, scans inside and outside
  the project, a missing scan reported not fatal, manifest hashes match the
  files, the source project left unchanged, folder and ZIP forms;
* logging: DEBUG can be switched on for every managed handler.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import zipfile
from pathlib import Path

import pytest

from omr_scanner.config import AppConfig, DiagnosticImages, EvidenceSettings
from omr_scanner.services import batch_store, scan_sessions
from omr_scanner.services.activity_log import ActivityLog, StageTimer
from omr_scanner.services.evidence_export import (
    EvidenceExportError,
    ExportCancelledError,
    default_package_name,
    export_evidence_package,
)
from omr_scanner.services.evidence_store import EvidenceLayout, append_record, read_records
from omr_scanner.services.operator_report import (
    OperatorReport,
    OperatorReportError,
    StageExperience,
    load_reports,
    save_report,
)
from omr_scanner.services.sheet_notes import (
    NoteCategory,
    SheetNoteError,
    add_note,
    current_notes,
    load_notes,
)
from omr_scanner.utils import logging_setup


# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------
class TestSettings:
    def test_collection_is_off_by_default_and_old_configs_load(self):
        config = AppConfig.model_validate({"config_version": 1})
        assert config.evidence.enabled is False
        assert not config.evidence.writes_diagnostic_images
        assert not config.evidence.wants_debug_logging
        assert not config.evidence.wants_telemetry

    def test_switching_on_turns_on_its_parts(self):
        settings = EvidenceSettings(enabled=True)
        assert settings.diagnostic_images is DiagnosticImages.FLAGGED
        assert settings.writes_diagnostic_images
        assert settings.wants_debug_logging and settings.wants_telemetry
        off = EvidenceSettings(enabled=True, diagnostic_images=DiagnosticImages.OFF)
        assert not off.writes_diagnostic_images

    def test_round_trips_through_the_config_document(self):
        config = AppConfig().with_evidence(
            EvidenceSettings(enabled=True, diagnostic_images=DiagnosticImages.ALL)
        )
        again = AppConfig.model_validate(json.loads(config.model_dump_json()))
        assert again.evidence == config.evidence


# ----------------------------------------------------------------------
# Store, activity log
# ----------------------------------------------------------------------
class TestStore:
    def test_append_and_read_back_skipping_a_torn_line(self, tmp_path):
        path = tmp_path / "evidence" / "x.jsonl"
        append_record(path, {"a": 1, "where": Path("C:/x")})
        append_record(path, {"a": 2})
        with path.open("a", encoding="utf-8") as handle:
            handle.write('{"a": 3, "torn')  # what a kill mid-write leaves
        assert [record["a"] for record in read_records(path)] == [1, 2]
        assert read_records(tmp_path / "missing.jsonl") == []


class TestActivityLog:
    def test_nothing_is_written_until_attached(self, tmp_path):
        log = ActivityLog(lambda: "Op")
        log.record("ignored")
        path = tmp_path / "activity.jsonl"
        log.attach(path)
        log.record("project_opened", sheets=3, tags=("a", "b"), where=tmp_path)
        log.detach()
        log.record("ignored again")
        records = read_records(path)
        assert [record["event"] for record in records] == ["project_opened"]
        record = records[0]
        assert record["operator"] == "Op" and record["sheets"] == 3
        assert record["tags"] == ["a", "b"] and record["where"] == str(tmp_path)
        assert record["run"] == log.run_id and record["version"]

    def test_stage_timer_records_time_per_stage(self, tmp_path):
        clock = iter([0.0, 5.0, 5.0, 12.5]).__next__
        log = ActivityLog(lambda: "Op")
        log.attach(tmp_path / "a.jsonl")
        timer = StageTimer(log, clock=clock)
        timer.enter("Scan")
        timer.enter("Scan")  # no change, nothing recorded
        timer.enter("Resolve")
        timer.leave()
        events = [(r["event"], r["stage"], r.get("seconds")) for r in read_records(log.path)]
        assert events == [
            ("stage_entered", "Scan", None),
            ("stage_left", "Scan", 5.0),
            ("stage_entered", "Resolve", None),
            ("stage_left", "Resolve", 7.5),
        ]

    def test_a_failed_write_never_raises(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("x")
        log = ActivityLog(lambda: "Op")
        log.attach(blocker / "activity.jsonl")  # parent is a file: cannot be created
        log.record("still fine")
        log.record("still fine")


# ----------------------------------------------------------------------
# Notes and reports
# ----------------------------------------------------------------------
class TestSheetNotes:
    def test_a_note_needs_an_operator(self, tmp_path):
        with pytest.raises(SheetNoteError):
            add_note(tmp_path, scan_id=1, batch_id="b", file_name="a.png", image_sha256="",
                     category=NoteCategory.OTHER, operator="  ")
        assert load_notes(tmp_path) == []

    def test_later_notes_supersede_and_nothing_is_rewritten(self, tmp_path):
        first = add_note(tmp_path, scan_id=7, batch_id="b", file_name="a.png",
                         image_sha256="ab", category=NoteCategory.MACHINE_WRONG,
                         detail="Q14", text="read C, sheet says B", operator="Op")
        add_note(tmp_path, scan_id=8, batch_id="b", file_name="b.png", image_sha256="cd",
                 category=NoteCategory.VERIFIED_CORRECT, operator="Op")
        second = add_note(tmp_path, scan_id=7, batch_id="b", file_name="a.png",
                          image_sha256="ab", category=NoteCategory.VERIFIED_CORRECT,
                          operator="Op2")
        assert load_notes(tmp_path)[0].note_id == first.note_id
        latest = current_notes(tmp_path)
        assert latest[7] == second and latest[7].operator == "Op2"
        assert latest[8].category is NoteCategory.VERIFIED_CORRECT
        assert first.detail == "Q14"
        assert all(category.label for category in NoteCategory)


class TestOperatorReport:
    def test_round_trip_and_never_overwritten(self, tmp_path):
        report = OperatorReport(
            operator="Op", exam="EEE 101", scanner_model="Fujitsu fi-7160", scan_dpi=200,
            stages=(StageExperience("Scan", minutes=45, ease=4, notes="jam twice"),),
            sheets_hand_checked=40, hand_check_mismatches=1,
            created_at="2026-12-10T10:00:00+00:00",
        )
        one = save_report(tmp_path, report)
        two = save_report(tmp_path, report)
        assert one != two and one.is_file() and two.is_file()
        loaded = load_reports(tmp_path)
        assert loaded == [report, report]

    def test_a_report_needs_an_operator(self, tmp_path):
        with pytest.raises(OperatorReportError):
            save_report(tmp_path, OperatorReport(operator=""))


# ----------------------------------------------------------------------
# Logging
# ----------------------------------------------------------------------
def test_debug_logging_reaches_every_managed_handler(tmp_path):
    root = logging.getLogger()
    before = root.level
    try:
        logging_setup.configure_logging(level=logging.INFO, log_file=tmp_path / "app.log")
        logging_setup.set_log_level(logging.DEBUG)
        project = logging_setup.attach_log_file(tmp_path / "project.log")
        assert project.level == logging.DEBUG
        managed = [h for h in root.handlers if getattr(h, "_omrflow_managed", False)]
        assert managed and all(h.level == logging.DEBUG for h in managed)
        logging_setup.detach_log_file(project)
        logging_setup.set_log_level(logging.INFO)
        project = logging_setup.attach_log_file(tmp_path / "project.log")
        assert project.level == logging.INFO
        logging_setup.detach_log_file(project)
    finally:
        for handler in list(root.handlers):
            if getattr(handler, "_omrflow_managed", False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(before)


# ----------------------------------------------------------------------
# Evidence package
# ----------------------------------------------------------------------
def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.name.startswith(".omrflow.lock")
    }


@pytest.fixture
def exam_project(project_session, answer_sheet_template, tmp_path):
    """A project with one batch: two scans inside it, one outside, one missing."""
    root = project_session.root
    inside = root / "scans_original" / "intake" / "ab"
    inside.mkdir(parents=True)
    (inside / "s1.png").write_bytes(b"png-one")
    (inside / "s2.png").write_bytes(b"png-two")
    outside = tmp_path / "scanner-folder"
    outside.mkdir()
    (outside / "o1.png").write_bytes(b"png-outside")
    paths = [inside / "s1.png", inside / "s2.png", outside / "o1.png", outside / "gone.png"]
    session_id = scan_sessions.create_scan_session(
        project_session.database, name="Exam", created_by="op"
    ).scan_session_id
    scan_sessions.start_batch(
        project_session.database, paths,
        identity=batch_store.BatchIdentity.of(answer_sheet_template),
        scan_session_id=session_id,
    )
    add_note(root, scan_id=1, batch_id="b", file_name="s1.png", image_sha256="",
             category=NoteCategory.VERIFIED_CORRECT, operator="Op")
    add_note(root, scan_id=2, batch_id="b", file_name="s2.png", image_sha256="",
             category=NoteCategory.MACHINE_WRONG, detail="Q3", operator="Op")
    log = ActivityLog(lambda: "Op")
    log.attach(EvidenceLayout.for_project(root).activity_log)
    StageTimer(log, clock=iter([0.0, 90.0]).__next__).enter("Scan")
    log.record("stage_left", stage="Scan", seconds=90.0)
    save_report(root, OperatorReport(operator="Op", sheets_hand_checked=2,
                                     hand_check_mismatches=1))
    return project_session


class TestEvidencePackage:
    def test_folder_package_is_complete_and_the_project_unchanged(self, exam_project, tmp_path):
        root = exam_project.root
        app_logs = tmp_path / "applogs"
        app_logs.mkdir()
        (app_logs / "omrflow.log").write_text("log line\n")
        (app_logs / "omrflow-hang-20261201-101010.txt").write_text("stack\n")
        (app_logs / "unrelated.dat").write_text("x")
        before = _tree_hashes(root)
        seen: list[tuple[int, int]] = []

        result = export_evidence_package(
            root, tmp_path / "out" / "pkg", as_zip=False, app_log_dir=app_logs,
            operator="Op", settings={"enabled": True},
            progress=lambda done, total, _label: seen.append((done, total)),
        )

        assert _tree_hashes(root) == before  # only read
        package = result.path
        manifest = json.loads((package / "manifest.json").read_text("utf-8"))
        assert manifest["operator"] == "Op" and manifest["includes_scans"] is True
        # Every listed file exists with the hash the manifest gives it.
        for item in manifest["files"]:
            data = (package / item["path"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == item["sha256"]
            assert len(data) == item["bytes"]
        listed = {item["path"] for item in manifest["files"]}
        assert {"project/database.sqlite", "project/project.json", "SUMMARY.md",
                "scans/scan_map.csv", "operator/audit_events.csv",
                "logs/app/omrflow.log", "logs/app/omrflow-hang-20261201-101010.txt",
                "project/evidence/sheet_notes.jsonl",
                "project/evidence/activity.jsonl",
                "project/scans_original/intake/ab/s1.png"} <= listed
        assert "logs/app/unrelated.dat" not in listed
        assert not any(path.startswith("project/backups/") for path in listed)
        # The outside scan is copied; the missing one is reported, not fatal.
        assert any(path.startswith("scans/external/") and path.endswith("o1.png")
                   for path in listed)
        assert len(result.missing_scans) == 1 and "gone.png" in result.missing_scans[0]
        scan_map = (package / "scans" / "scan_map.csv").read_text("utf-8")
        assert "missing" in scan_map and "project/scans_original/intake/ab/s2.png" in scan_map
        # The database copy is a consistent, readable SQLite file.
        copy = sqlite3.connect(package / "project" / "database.sqlite")
        try:
            assert copy.execute("SELECT count(*) FROM batch_scan").fetchone()[0] == 4
        finally:
            copy.close()
        summary = (package / "SUMMARY.md").read_text("utf-8")
        assert "Operator-flagged sheets: 1 verified correct by hand, 1 with a wrong" in summary
        assert "Scan | 1.5 min" in summary
        assert "candidate data" in summary
        assert seen[-1][0] == seen[-1][1]

    def test_zip_package_without_scans(self, exam_project, tmp_path):
        result = export_evidence_package(
            exam_project.root, tmp_path / "pkg.zip", as_zip=True, include_scans=False
        )
        with zipfile.ZipFile(result.path) as archive:
            names = set(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
            for item in manifest["files"]:
                assert hashlib.sha256(archive.read(item["path"])).hexdigest() == item["sha256"]
        assert "project/database.sqlite" in names and "README-CONFIDENTIAL.txt" in names
        assert not any(name.startswith(("project/scans_original/", "scans/external/"))
                       for name in names)
        assert result.missing_scans == ()

    def test_bad_destinations_are_refused(self, exam_project, tmp_path):
        with pytest.raises(EvidenceExportError):
            export_evidence_package(exam_project.root, exam_project.root / "pkg", as_zip=False)
        existing = tmp_path / "exists"
        existing.mkdir()
        with pytest.raises(EvidenceExportError):
            export_evidence_package(exam_project.root, existing, as_zip=False)
        with pytest.raises(EvidenceExportError):
            export_evidence_package(tmp_path, tmp_path / "x", as_zip=False)

    def test_cancelling_removes_the_partial_package(self, exam_project, tmp_path):
        target = tmp_path / "cancelled"
        with pytest.raises(ExportCancelledError):
            export_evidence_package(exam_project.root, target, as_zip=False,
                                    cancelled=lambda: True)
        assert not target.exists()
        zipped = tmp_path / "cancelled.zip"
        with pytest.raises(ExportCancelledError):
            export_evidence_package(exam_project.root, zipped, as_zip=True,
                                    cancelled=lambda: True)
        assert not zipped.exists()

    def test_default_name_is_file_safe(self):
        name = default_package_name("EEE 101: Final/A")
        assert name.startswith("OMRFlow-evidence-EEE_101__Final_A-")
