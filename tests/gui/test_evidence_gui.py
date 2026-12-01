"""Exam-day evidence collection through the real widgets (0.1.1-alpha.1).

* the Settings dialog's Evidence collection group round-trips;
* the window: switching collection on shows the chip, attaches the activity
  log, records stages, commands and runs, routes recognition images to the
  project's evidence folder; switching it off stops all of that;
* Resolve's Flag Sheet records a note and changes no reading;
* the operator report dialog saves a report;
* the export dialog writes a package on its worker thread;
* recognition results are identical with evidence collection on (every
  sheet's images, DEBUG) and off.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import cv2
import pytest
from tests.conftest import build_answer_sheet_template, render_marked_sheet

from omr_scanner.config import AppConfig, DiagnosticImages, EvidenceSettings
from omr_scanner.config.processing import ProcessingSettings
from omr_scanner.database.models import BatchScan
from omr_scanner.gui.evidence_dialogs import EvidenceExportDialog, OperatorReportDialog
from omr_scanner.gui.main_window import MainWindow
from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.gui.review.page import ResolvePage
from omr_scanner.gui.scan.page import ScanPage
from omr_scanner.gui.settings_dialog import SettingsDialog
from omr_scanner.services import save_template
from omr_scanner.services.evidence_store import EvidenceLayout, read_records
from omr_scanner.services.operator_report import load_reports
from omr_scanner.services.sheet_notes import NoteCategory, current_notes

pytestmark = pytest.mark.gui

TIMEOUT_MS = 120_000
OPERATOR = "Dr. Rahman"
ON = EvidenceSettings(enabled=True, diagnostic_images=DiagnosticImages.ALL)


def marks(roll: str, *, double_first: bool = False) -> dict:
    found = {
        "roll_number": dict(enumerate(roll)),
        "set_code": {0: "A"},
        "questions_0": dict.fromkeys(range(10), "B"),
        "questions_1": dict.fromkeys(range(10), "C"),
    }
    if double_first:
        found["roll_number"] = {**found["roll_number"], 0: ["1", "7"]}
    return found


@pytest.fixture
def template():
    return build_answer_sheet_template()


@pytest.fixture
def sheets(tmp_path: Path, template) -> list[Path]:
    folder = tmp_path / "scanner"
    folder.mkdir()
    made = []
    for name, roll, double in (("damaged.png", "170503", True), ("clean.png", "170504", False)):
        path = folder / name
        cv2.imwrite(str(path), render_marked_sheet(template, marks(roll, double_first=double)))
        made.append(path)
    return made


def scan_page_for(qtbot, session, template) -> ScanPage:
    path = session.project.layout.templates_dir / "sheet.omrt"
    path.parent.mkdir(parents=True, exist_ok=True)
    save_template(template, path)
    spec = next(item for item in WORKFLOW_PAGES if item.key == "scan")
    page = ScanPage(spec)
    qtbot.addWidget(page)
    page.on_project_changed(session)
    assert page.load_template_from(path) is True
    return page


def process(qtbot, page: ScanPage, paths: list[Path]) -> str:
    page.add_scan_paths(paths)
    with qtbot.waitSignal(page.batch_finished, timeout=TIMEOUT_MS):
        assert page.process_all() is True
    assert page.state.batch_id is not None
    return page.state.batch_id


def readings(session, batch_id: str) -> dict[str, tuple[str, str, str]]:
    with session.database.session() as db:
        rows = db.query(BatchScan).filter(BatchScan.batch_id == batch_id).all()
        return {
            Path(row.source_path).name: (row.status, row.identifier_value,
                                         json.loads(row.result_json or "{}").get("answers", ""))
            for row in rows
        }


# ----------------------------------------------------------------------
class TestSettingsDialog:
    def test_the_evidence_group_round_trips(self, qtbot):
        config = AppConfig().with_evidence(
            EvidenceSettings(enabled=True, diagnostic_images=DiagnosticImages.ALL,
                             telemetry=False)
        )
        dialog = SettingsDialog(config, cpu_count=4)
        qtbot.addWidget(dialog)
        assert dialog.evidence_settings() == config.evidence
        dialog.evidence_checkbox.setChecked(False)
        assert not dialog.evidence_images_combo.isEnabled()
        assert dialog.evidence_settings().enabled is False

    def test_off_by_default(self, qtbot):
        dialog = SettingsDialog(AppConfig(), cpu_count=4)
        qtbot.addWidget(dialog)
        assert dialog.evidence_settings() == EvidenceSettings()


# ----------------------------------------------------------------------
class TestWindow:
    def test_collection_on_and_off(self, qtbot, tmp_path):
        window = MainWindow(config=AppConfig(reviewer_name=OPERATOR),
                            config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        assert window.create_project_at(tmp_path, "Exam") is True
        root = window.session.root
        log = EvidenceLayout.for_project(root).activity_log
        assert window.evidence.chip.isHidden() and not log.exists()

        window.apply_config(window.config.with_evidence(ON))
        assert not window.evidence.chip.isHidden()
        assert window.evidence.collecting
        window.show_page("scan")
        window.show_page("resolve")
        window.project_health_action.setEnabled(False)  # no modal: trigger a safe action
        window.zoom_in_action.trigger()
        scan = window._scan_page()
        processing = scan.state.processing
        assert processing.diagnostics_enabled
        assert processing.diagnostics_dir == EvidenceLayout.for_project(root).diagnostics_dir
        assert processing.diagnostics_failures_only is False  # "all"

        window.apply_config(window.config.with_evidence(EvidenceSettings()))
        assert window.evidence.chip.isHidden() and not window.evidence.collecting
        assert scan.state.processing == window.config.processing  # the stored preference
        window.show_page("scan")  # not recorded any more

        events = [record["event"] for record in read_records(log)]
        assert events[0] == "collection_started"
        assert "stage_entered" in events and "stage_left" in events
        assert "command" in events
        assert events[-1] == "collection_stopped"
        assert all(record["operator"] == OPERATOR for record in read_records(log))
        stages = [r["stage"] for r in read_records(log) if r["event"] == "stage_entered"]
        assert stages[-1] == "resolve"
        window.close()

    def test_a_run_is_recorded_without_candidate_data(self, qtbot, tmp_path, template, sheets):
        window = MainWindow(config=AppConfig(reviewer_name=OPERATOR),
                            config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        assert window.create_project_at(tmp_path / "projects", "Exam")
        window.apply_config(window.config.with_evidence(ON))
        scan = window._scan_page()
        path = window.session.project.layout.templates_dir / "sheet.omrt"
        path.parent.mkdir(parents=True, exist_ok=True)
        save_template(template, path)
        assert scan.load_template_from(path)
        process(qtbot, scan, sheets)
        qtbot.waitUntil(lambda: not scan.is_processing, timeout=TIMEOUT_MS)
        layout = EvidenceLayout.for_project(window.session.root)
        window.close()

        text = layout.activity_log.read_text("utf-8")
        events = [record["event"] for record in read_records(layout.activity_log)]
        assert {"run_started", "run_finished", "run_stopped", "telemetry_started",
                "application_closed"} <= set(events)
        for roll in ("170503", "170504"):  # the candidates on the sheets
            assert roll not in text
        assert list(layout.telemetry_dir.glob("run_*.jsonl"))
        assert list(layout.diagnostics_dir.rglob("*.png"))  # "all" images

    def test_flagged_choice_writes_failures_only(self, qtbot, tmp_path):
        window = MainWindow(config=AppConfig(reviewer_name=OPERATOR),
                            config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        assert window.create_project_at(tmp_path, "Exam")
        window.apply_config(window.config.with_evidence(EvidenceSettings(enabled=True)))
        assert window._scan_page().state.processing.diagnostics_failures_only is True
        window.close()


# ----------------------------------------------------------------------
class TestInvariance:
    def test_results_are_identical_with_evidence_on(
        self, qtbot, project_session, template, sheets, tmp_path
    ):
        plain = scan_page_for(qtbot, project_session, template)
        off = process(qtbot, plain, sheets)

        from omr_scanner.services import create_project

        other = create_project(tmp_path / "second", "Second")
        try:
            page = scan_page_for(qtbot, other, template)
            diagnostics = EvidenceLayout.for_project(other.root).diagnostics_dir
            page.set_processing_settings(ProcessingSettings(
                diagnostics_enabled=True, diagnostics_dir=diagnostics,
            ))
            on = process(qtbot, page, sheets)
            assert readings(other, on) == readings(project_session, off)
            assert len(list(diagnostics.rglob("*.png"))) >= 2 * len(sheets)
            page.close()
        finally:
            other.close()
        plain.close()


# ----------------------------------------------------------------------
class TestFlagSheet:
    def test_a_note_is_recorded_and_no_reading_changes(
        self, qtbot, project_session, template, sheets
    ):
        page = scan_page_for(qtbot, project_session, template)
        batch_id = process(qtbot, page, sheets)
        before = readings(project_session, batch_id)
        spec = next(item for item in WORKFLOW_PAGES if item.key == "resolve")
        resolve = ResolvePage(spec)
        qtbot.addWidget(resolve)
        resolve.on_project_changed(project_session)
        resolve.set_reviewer(OPERATOR)
        assert resolve.load_batch(batch_id, template)
        with qtbot.waitSignal(resolve.sheet_ready, timeout=TIMEOUT_MS):
            resolve.queue_table.selectRow(0)
        assert resolve.flag_button.isEnabled()
        assert resolve.flag_current_sheet(NoteCategory.MACHINE_WRONG.value,
                                          text="roll digit 1 is a 1")
        notes = current_notes(project_session.root)
        (note,) = notes.values()
        assert note.file_name == "damaged.png" and note.operator == OPERATOR
        assert note.batch_id == batch_id and note.image_sha256
        assert readings(project_session, batch_id) == before
        resolve.close()
        page.close()

    def test_needs_a_named_operator(self, qtbot, project_session, template, sheets):
        page = scan_page_for(qtbot, project_session, template)
        batch_id = process(qtbot, page, sheets)
        spec = next(item for item in WORKFLOW_PAGES if item.key == "resolve")
        resolve = ResolvePage(spec)
        qtbot.addWidget(resolve)
        resolve.on_project_changed(project_session)
        assert resolve.load_batch(batch_id, template)
        with qtbot.waitSignal(resolve.sheet_ready, timeout=TIMEOUT_MS):
            resolve.queue_table.selectRow(0)
        assert not resolve.flag_button.isEnabled()
        assert not resolve.flag_current_sheet(NoteCategory.OTHER.value)
        resolve.close()
        page.close()


# ----------------------------------------------------------------------
class TestDialogs:
    def test_operator_report_saves(self, qtbot, tmp_path):
        dialog = OperatorReportDialog(tmp_path, operator=OPERATOR, exam="EEE 101")
        qtbot.addWidget(dialog)
        dialog.scanner_edit.setText("Fujitsu fi-7160")
        dialog.checked_spin.setValue(40)
        dialog.mismatch_spin.setValue(1)
        dialog.problems_edit.setPlainText("Paper jam twice")
        stage, minutes, ease, _notes = dialog.stage_rows[2]
        minutes.setValue(45)
        ease.setValue(4)
        path = dialog.save()
        assert path.is_file()
        (report,) = load_reports(tmp_path)
        assert report.operator == OPERATOR and report.exam == "EEE 101"
        assert report.sheets_hand_checked == 40 and report.hand_check_mismatches == 1
        assert report.scan_dpi is None  # not stated
        assert [(s.stage, s.minutes, s.ease) for s in report.stages] == [(stage, 45, 4)]

    def test_export_dialog_writes_a_zip(self, qtbot, project_session, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        dialog = EvidenceExportDialog(
            project_session.root, project_name="Exam", operator=OPERATOR,
            settings={"enabled": True}, app_log_dir=None, start_dir=out,
        )
        qtbot.addWidget(dialog)
        dialog.start_export()
        dialog.wait()
        qtbot.waitUntil(lambda: dialog.result_path is not None, timeout=TIMEOUT_MS)
        assert dialog.result_path.suffix == ".zip" and dialog.result_path.parent == out
        with zipfile.ZipFile(dialog.result_path) as archive:
            assert "manifest.json" in archive.namelist()
        assert dialog.export_button.isEnabled()
