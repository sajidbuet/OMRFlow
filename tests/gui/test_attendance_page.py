"""The Attendance stage: importing a roster and reconciling it (Phase 7).

Scope:
    The real page, a real project, a real database and the real reconciliation
    services. The dialogs that own a native file chooser are never exercised;
    the methods behind them (:meth:`AttendancePage.import_from`,
    :meth:`AttendancePage.save_sample_to`) are, which is where the behaviour
    lives.

Privacy:
    Every identifier and name here is fictional.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QMessageBox, QPushButton

from omr_scanner.config import AppConfig
from omr_scanner.domain.reconciliation import (
    AttendanceState,
    ReconciliationReason,
    ReconciliationStatus,
    ResolutionState,
)
from omr_scanner.gui.attendance.import_dialog import RosterImportDialog
from omr_scanner.gui.attendance.page import AttendancePage
from omr_scanner.gui.main_window import MainWindow
from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.services import (
    batch_store,
    open_project,
    project_sets,
    reconciliation_store,
    set_attendance,
)
from omr_scanner.services.candidate_import import (
    ColumnMapping,
    read_roster,
    sample_template_bytes,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from omr_scanner.services import ProjectSession

OPERATOR = "Dr. A. Rahman"

ROSTER_CSV = (
    "Sl.No.,Roll No.,Name,Total (90),Merit\n"
    "1,100001,CANDIDATE A,55,1\n"
    "2,100002,CANDIDATE B,60,2\n"
    "3,100003,CANDIDATE C,ABSENT,---\n"
    "4,100004,CANDIDATE D,,---\n"
    "5,100005,CANDIDATE E, abs ,---\n"
)


@pytest.fixture
def roster_file(tmp_path: Path) -> Path:
    path = tmp_path / "candidates.csv"
    path.write_text(ROSTER_CSV, encoding="utf-8")
    return path


@pytest.fixture
def batch(project_session: ProjectSession, tmp_path: Path) -> str:
    """A batch whose scans carry the acceptance scenario's roll numbers.

    Written straight into `batch_scan`: this module tests the Attendance page,
    and running real recognition for it would make every test ten seconds
    slower to prove something `tests/integration/` already proves.
    """
    from datetime import UTC, datetime

    from omr_scanner.database.models import BatchScan, ScanBatch

    database = project_session.database
    batch_id = batch_store.new_batch_id()
    now = datetime.now(UTC)
    scripts = [
        ("s1.png", "100001"),
        ("s2a.png", "100002"),
        ("s2b.png", "100002"),
        ("s3.png", "100005"),
        ("s4.png", "999999"),
    ]
    with database.session() as session:
        session.add(
            ScanBatch(
                batch_id=batch_id,
                created_at=now,
                updated_at=now,
                source_folder=str(tmp_path),
                status="completed",
                total_scans=len(scripts),
            )
        )
        session.flush()
        for index, (name, identifier) in enumerate(scripts):
            session.add(
                BatchScan(
                    batch_id=batch_id,
                    batch_index=index,
                    source_path=str(tmp_path / name),
                    filename=name,
                    status="completed",
                    identifier_value=identifier,
                    result_json="",
                )
            )
    return batch_id


@pytest.fixture
def page(qtbot, project_session: ProjectSession, batch):
    """An Attendance page on an open project, shut down deterministically."""
    spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
    attendance = AttendancePage(spec)
    qtbot.addWidget(attendance)
    attendance.on_project_changed(project_session)
    attendance.set_operator(OPERATOR)
    attendance.set_batch(batch)
    yield attendance
    attendance.close()


def import_roster(qtbot, page: AttendancePage, path: Path) -> None:
    """Import a roster through the page, awaiting the reconciliation."""
    validation = read_roster(path)
    with qtbot.waitSignal(page.reconciled, timeout=10_000):
        assert page.commit_roster(validation) is True


@pytest.fixture
def imported(qtbot, page: AttendancePage, roster_file: Path) -> AttendancePage:
    """A page with the acceptance roster imported and reconciled."""
    import_roster(qtbot, page, roster_file)
    return page


def entries(page: AttendancePage) -> dict[str, object]:
    return {entry.candidate_id: entry for entry in page.state.entries}


# Named stand-ins for the modal dialogs. Named rather than lambdas because a
# `QMessageBox` static method is called positionally with (parent, title, text)
# and the message is the third argument - which is the thing worth asserting.
def _capture(sink: list[str]) -> Callable[..., None]:
    """Return a QMessageBox stand-in that records the message it was given."""

    def recorded(*args: object, **_kwargs: object) -> None:
        sink.append(str(args[2]) if len(args) > 2 else "")

    return recorded


def _ignore(*_args: object, **_kwargs: object) -> None:
    """A QMessageBox stand-in that does nothing."""


def _answer_no(*_args: object, **_kwargs: object) -> QMessageBox.StandardButton:
    """A QMessageBox.question stand-in that declines."""
    return QMessageBox.StandardButton.No


def select(page: AttendancePage, candidate_id: str) -> None:
    """Select the row filed under ``candidate_id``."""
    for row, entry in enumerate(page.state.entries):
        if entry.candidate_id == candidate_id:
            page.table.selectRow(row)
            return
    raise AssertionError(f"{candidate_id} is not in the current table")


# ----------------------------------------------------------------------
class TestEmptyState:
    def test_the_page_says_no_list_has_been_imported(self, page: AttendancePage):
        assert "No candidate list" in page.roster_label.text()

    def test_reconciling_is_unavailable_without_a_roster(self, page: AttendancePage):
        assert page.reconcile_button.isEnabled() is False
        assert page.reconcile() is False

    def test_importing_is_available_with_a_project_open(self, page: AttendancePage):
        assert page.import_button.isEnabled() is True

    def test_the_operator_name_reaches_the_page(self, page: AttendancePage):
        assert OPERATOR in page.operator_label.text()

    def test_no_reviewer_name_is_said_plainly(self, page: AttendancePage):
        page.set_operator("")
        assert "cannot be recorded without a name" in page.operator_label.text()


class TestImport:
    def test_importing_a_roster_makes_it_active(self, imported: AttendancePage):
        assert "candidates.csv" in imported.roster_label.text()
        assert "5 candidate(s)" in imported.roster_label.text()

    def test_importing_reconciles_at_once(self, imported: AttendancePage):
        assert imported.state.entries
        assert "Registered" in imported.summary_label.text()

    def test_the_summary_reports_every_count(self, imported: AttendancePage):
        # The totals are one line; the categories are chips that filter.
        text = imported.summary_label.text()
        for label in (
            "Registered", "Expected present", "Marked absent", "Scripts",
            "Absent confirmed", "Resolved", "Accepted as-is",
        ):
            assert label in text
        chips = {key: chip.text() for key, chip in imported._chips.items()}
        assert chips == {
            "matched": "Matched  1",
            "missing": "Missing script  1",
            "absent": "Absent + script  1",
            "unrecognised": "Unrecognised  1",
            "duplicate": "Duplicates  1",
            # Sheets by disposition, counted apart from the entries.
            "rejected": "Rejected  0",
            "expelled": "Expelled  0",
            "deferred": "Deferred  0",
        }

    def test_the_summary_says_work_remains(self, imported: AttendancePage):
        assert "still need review" in imported.summary_label.text()

    def test_a_second_import_asks_before_replacing(
        self, qtbot, imported: AttendancePage, tmp_path, monkeypatch
    ):
        asked: list[str] = []

        def refuse(*args: object, **_kwargs: object) -> QMessageBox.StandardButton:
            asked.append(str(args[2]) if len(args) > 2 else "")
            return QMessageBox.StandardButton.No

        monkeypatch.setattr(QMessageBox, "question", refuse)
        other = tmp_path / "other.csv"
        other.write_text("Roll No.,Name\n200001,CANDIDATE Z\n", encoding="utf-8")
        assert imported.import_from(other) is False
        assert asked and "already uses" in asked[0]
        # ...and the original roster is still in force.
        assert "candidates.csv" in imported.roster_label.text()


class TestReconciliationTable:
    def test_the_table_opens_on_the_exceptions(self, imported: AttendancePage):
        # The default filter is the work, not the whole cohort.
        assert imported.status_filter.currentText() == "Exceptions only"
        assert all(e.status.is_exception for e in imported.state.entries)

    def test_every_classification_is_reachable(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)  # Everything
        found = {entry.status for entry in imported.state.entries}
        assert found == {
            ReconciliationStatus.MATCHED,
            ReconciliationStatus.DUPLICATE_SCRIPT,
            ReconciliationStatus.ABSENT_CONFIRMED,
            ReconciliationStatus.PRESENT_WITHOUT_SCRIPT,
            ReconciliationStatus.ABSENT_WITH_SCRIPT,
            ReconciliationStatus.UNKNOWN_ID,
        }

    def test_the_status_column_uses_operator_language(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)
        texts = {
            imported.table.item(row, 0).text()
            for row in range(imported.table.rowCount())
        }
        assert "! Absent but script found" in texts
        assert "⚠ Missing script" in texts
        # ...and never the enum value.
        assert not any("_" in text for text in texts)

    def test_filtering_by_one_status_narrows_the_table(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(
            [imported.status_filter.itemText(i) for i in range(
                imported.status_filter.count()
            )].index("Unrecognised ID")
        )
        assert [e.candidate_id for e in imported.state.entries] == ["999999"]
        assert imported.table.rowCount() == 1

    def test_searching_by_candidate_id(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)
        imported.search_box.setText("100004")
        imported.refresh_table()
        assert [e.candidate_id for e in imported.state.entries] == ["100004"]

    def test_searching_by_name(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)
        imported.search_box.setText("CANDIDATE D")
        imported.refresh_table()
        assert [e.candidate_id for e in imported.state.entries] == ["100004"]

    def test_the_row_count_reports_outstanding_work(self, imported: AttendancePage):
        assert "needing review" in imported.table_count_label.text()

    def test_attendance_is_shown_in_words(self, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)
        select(imported, "100003")
        row = imported.table.currentRow()
        assert imported.table.item(row, 4).text() == "Marked absent"


class TestCoOccurringIssues:
    def test_a_second_issue_is_shown_beside_the_headline(
        self, qtbot, imported: AttendancePage
    ):
        # Give 100005 (marked absent, one script) a second script, so it is
        # both absent-with-script and duplicated. Driven through the page, so
        # this also covers the route an operator actually takes.
        select(imported, "999999")
        imported.assign_edit.setText("100005")
        imported.reason_combo.setCurrentText(ReconciliationReason.SHEET_SWAPPED.label)
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.assign_selected_script() is True
        select(imported, "100005")
        row = imported.table.currentRow()
        text = imported.table.item(row, 0).text()
        assert "Absent but script found" in text
        assert "Duplicate scripts" in text, "the second problem must stay visible"

    def test_the_detail_panel_lists_every_issue(
        self, qtbot, imported: AttendancePage
    ):
        database = imported.database
        roster = imported.state.roster
        scan = _scan_id(imported, "s4.png")
        reconciliation_store.assign_script(
            database, roster.roster_id, imported.state.batch_id, scan,
            candidate_id="100005", operator=OPERATOR,
            reason=ReconciliationReason.SHEET_SWAPPED,
        )
        imported.refresh_table()
        select(imported, "100005")
        assert "This entry also has" in imported.detail_label.text()


def _scan_id(page: AttendancePage, filename: str) -> int:
    from sqlalchemy import select as sa_select

    from omr_scanner.database.models import BatchScan

    with page.database.session() as session:
        return session.scalars(
            sa_select(BatchScan.scan_id)
            .where(BatchScan.batch_id == page.state.batch_id)
            .where(BatchScan.filename == filename)
        ).first()


class TestDetailPanel:
    def test_selecting_an_entry_describes_it(self, imported: AttendancePage):
        select(imported, "100004")
        text = imported.detail_label.text()
        assert "Missing script" in text
        assert "may be missing" in text
        # Labelled sections, as the operator reads them.
        for heading in ("Attendance:", "Script:", "Problem:", "Possible explanation:"):
            assert heading in text

    def test_the_imported_attendance_is_shown_verbatim(self, imported: AttendancePage):
        select(imported, "100005")
        text = imported.detail_label.text()
        assert "on the candidate list" in text
        assert "Marked absent" in text
        # The raw cell, spacing trimmed - so an operator can see what was written.
        assert "cell read 'abs'" in text

    def test_every_script_is_listed(self, imported: AttendancePage):
        select(imported, "100002")
        assert imported.scripts_list.count() == 2
        assert "read as 100002" in imported.scripts_list.item(0).text()

    def test_an_entry_with_no_scripts_lists_none(self, imported: AttendancePage):
        select(imported, "100004")
        assert imported.scripts_list.count() == 0

    def test_a_fresh_entry_says_no_decisions_yet(self, imported: AttendancePage):
        select(imported, "100004")
        assert "No reconciliation decisions" in imported.history_label.text()


class TestResolution:
    def test_assigning_an_unknown_script_to_a_candidate(
        self, qtbot, imported: AttendancePage
    ):
        select(imported, "999999")
        imported.assign_edit.setText("100004")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.MISREAD_IDENTIFIER.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.assign_selected_script() is True

        imported.status_filter.setCurrentIndex(0)
        found = entries(imported)
        assert found["100004"].status is ReconciliationStatus.MATCHED
        assert "999999" not in found
        # The machine's reading is kept.
        assert found["100004"].scripts[0].script.machine_candidate_id == "999999"

    def test_assigning_to_a_candidate_who_already_has_one_shows_the_duplicate(
        self, qtbot, imported: AttendancePage
    ):
        select(imported, "999999")
        imported.assign_edit.setText("100001")
        imported.reason_combo.setCurrentText(ReconciliationReason.SHEET_SWAPPED.label)
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.assign_selected_script() is True
        imported.status_filter.setCurrentIndex(0)
        assert entries(imported)["100001"].status is (
            ReconciliationStatus.DUPLICATE_SCRIPT
        )

    def test_assigning_to_an_unregistered_candidate_is_refused(
        self, imported: AttendancePage, monkeypatch
    ):
        warned: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            _capture(warned),
        )
        select(imported, "999999")
        imported.assign_edit.setText("nobody")
        assert imported.assign_selected_script() is False
        assert warned and "not on the imported candidate list" in warned[0]

    def test_a_decision_without_a_name_is_refused(
        self, imported: AttendancePage, monkeypatch
    ):
        warned: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            _capture(warned),
        )
        imported.set_operator("")
        select(imported, "999999")
        imported.assign_edit.setText("100004")
        assert imported.assign_selected_script() is False
        assert warned and "Settings" in warned[0]
        assert entries(imported)["999999"].status is ReconciliationStatus.UNKNOWN_ID

    def test_setting_a_duplicate_script_aside(self, qtbot, imported: AttendancePage):
        select(imported, "100002")
        imported.scripts_list.setCurrentRow(1)
        imported.reason_combo.setCurrentText(
            ReconciliationReason.ACCIDENTAL_RESCAN.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.toggle_selected_exclusion() is True

        imported.status_filter.setCurrentIndex(0)
        entry = entries(imported)["100002"]
        assert entry.status is ReconciliationStatus.MATCHED
        assert entry.script_count == 1
        assert len(entry.scripts) == 2, "set aside, never deleted"

    def test_a_set_aside_script_is_still_shown(self, qtbot, imported: AttendancePage):
        select(imported, "100002")
        imported.scripts_list.setCurrentRow(1)
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_selected_exclusion()
        imported.status_filter.setCurrentIndex(0)
        select(imported, "100002")
        texts = [
            imported.scripts_list.item(i).text()
            for i in range(imported.scripts_list.count())
        ]
        assert any("SET ASIDE" in text for text in texts)

    def test_overriding_attendance_keeps_the_imported_value(
        self, qtbot, imported: AttendancePage
    ):
        select(imported, "100005")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.CANDIDATE_ATTENDED.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.toggle_attendance() is True

        imported.status_filter.setCurrentIndex(0)
        entry = entries(imported)["100005"]
        assert entry.effective_attendance is AttendanceState.PRESENT
        assert entry.candidate.imported_attendance is AttendanceState.ABSENT
        assert entry.status is ReconciliationStatus.MATCHED

    def test_an_override_is_shown_beside_what_was_imported(
        self, qtbot, imported: AttendancePage
    ):
        select(imported, "100005")
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_attendance()
        imported.status_filter.setCurrentIndex(0)
        select(imported, "100005")
        row = imported.table.currentRow()
        assert "list said marked absent" in imported.table.item(row, 4).text()

    def test_attendance_cannot_be_overridden_for_an_unknown_script(
        self, imported: AttendancePage, monkeypatch
    ):
        told: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            _capture(told),
        )
        select(imported, "999999")
        assert imported.toggle_attendance() is False
        assert told and "candidate on the imported list" in told[0]

    def test_accepting_an_exception_as_is(self, qtbot, imported: AttendancePage):
        select(imported, "100004")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.SCRIPT_MISSING.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            assert imported.toggle_dismissed() is True
        imported.status_filter.setCurrentIndex(0)
        entry = entries(imported)["100004"]
        assert entry.resolution is ResolutionState.DISMISSED
        # ...and it keeps its classification rather than looking fixed.
        assert entry.status is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT

    def test_an_accepted_exception_can_be_put_back(
        self, qtbot, imported: AttendancePage
    ):
        select(imported, "100004")
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_dismissed()
        imported.status_filter.setCurrentIndex(0)
        select(imported, "100004")
        assert imported.dismiss_button.text() == "Put Back On The List"
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_dismissed()
        assert entries(imported)["100004"].resolution is ResolutionState.OPEN

    def test_other_without_an_explanation_is_refused(
        self, imported: AttendancePage, monkeypatch
    ):
        warned: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            _capture(warned),
        )
        select(imported, "100004")
        imported.reason_combo.setCurrentText(ReconciliationReason.OTHER.label)
        imported.reason_text.setText("")
        assert imported.toggle_dismissed() is False
        assert warned and "explanation" in warned[0]

    def test_the_counts_update_after_a_decision(
        self, qtbot, imported: AttendancePage
    ):
        before = imported.summary_label.text()
        select(imported, "100004")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.SCRIPT_MISSING.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_dismissed()
        assert imported.summary_label.text() != before
        assert "Accepted as-is <b>1</b>" in imported.summary_label.text()


class TestHistory:
    def test_a_decision_appears_in_the_history(self, qtbot, imported: AttendancePage):
        select(imported, "999999")
        imported.assign_edit.setText("100004")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.MISREAD_IDENTIFIER.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.assign_selected_script()

        imported.status_filter.setCurrentIndex(0)
        select(imported, "100004")
        text = imported.history_label.text()
        assert "Script assigned" in text
        assert OPERATOR in text
        assert "999999" in text and "100004" in text
        assert "misread" in text.lower()


class TestSampleTemplate:
    def test_saving_the_sample_writes_the_packaged_bytes(
        self, page: AttendancePage, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(QMessageBox, "information", _ignore)
        destination = tmp_path / "sample.xlsx"
        assert page.save_sample_to(destination) is True
        assert destination.read_bytes() == sample_template_bytes()

    def test_the_saved_sample_can_be_imported_straight_back(
        self, qtbot, page: AttendancePage, tmp_path, monkeypatch
    ):
        # The whole point of offering it.
        monkeypatch.setattr(QMessageBox, "information", _ignore)
        destination = tmp_path / "sample.xlsx"
        page.save_sample_to(destination)
        import_roster(qtbot, page, destination)
        assert page.state.roster is not None
        assert page.state.roster.candidate_count > 0

    def test_replacing_an_existing_file_is_confirmed_first(
        self, page: AttendancePage, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            QMessageBox, "question", _answer_no
        )
        destination = tmp_path / "sample.xlsx"
        destination.write_bytes(b"mine")
        assert page.save_sample_to(destination) is False
        assert destination.read_bytes() == b"mine"


class TestImportDialog:
    def test_the_dialog_previews_and_maps_a_csv(
        self, qtbot, roster_file: Path
    ):
        dialog = RosterImportDialog(roster_file)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda: dialog.validation is not None, timeout=10_000)
        assert dialog.preview_table.rowCount() == 5
        assert dialog.current_mapping() == ColumnMapping(
            candidate_id=1, name=2, attendance=3
        )
        assert dialog.import_button.isEnabled() is True
        assert "5 candidate(s)" in dialog.validation_label.text()
        dialog.close()

    def test_a_worksheet_chooser_appears_only_for_a_workbook(
        self, qtbot, roster_file: Path
    ):
        dialog = RosterImportDialog(roster_file)
        qtbot.addWidget(dialog)
        assert dialog.sheet_combo.isVisibleTo(dialog) is False
        dialog.close()

    def test_changing_the_mapping_re_reads_the_file(
        self, qtbot, roster_file: Path
    ):
        dialog = RosterImportDialog(roster_file)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda: dialog.validation is not None, timeout=10_000)
        # Map Sl.No. as the candidate ID instead.
        dialog.id_combo.setCurrentIndex(dialog.id_combo.findData(0))
        qtbot.waitUntil(
            lambda: dialog.validation is not None
            and dialog.validation.mapping.candidate_id == 0,
            timeout=10_000,
        )
        assert [i.candidate_id for i in dialog.validation.candidates] == [
            "1", "2", "3", "4", "5",
        ]
        dialog.close()

    def test_a_duplicate_roster_cannot_be_imported(self, qtbot, tmp_path):
        path = tmp_path / "dupes.csv"
        path.write_text(
            "Roll No.,Name\n100001,CANDIDATE A\n100001,CANDIDATE B\n",
            encoding="utf-8",
        )
        dialog = RosterImportDialog(path)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(
            lambda: "cannot be imported" in dialog.validation_label.text(),
            timeout=10_000,
        )
        assert dialog.import_button.isEnabled() is False
        assert "100001" in dialog.validation_label.text()
        dialog.close()

    def test_an_ambiguous_id_column_asks_the_operator(self, qtbot, tmp_path):
        path = tmp_path / "ambiguous.csv"
        path.write_text(
            "Roll No.,Candidate ID,Name\n1,X-1,A\n2,X-2,B\n", encoding="utf-8"
        )
        dialog = RosterImportDialog(path)
        qtbot.addWidget(dialog)
        assert "More than one column" in dialog.validation_label.text()
        assert dialog.import_button.isEnabled() is False
        dialog.close()

    def test_an_unreadable_file_says_what_is_wrong(self, qtbot, tmp_path):
        path = tmp_path / "broken.xlsx"
        path.write_bytes(b"not a workbook")
        dialog = RosterImportDialog(path)
        qtbot.addWidget(dialog)
        assert "could not be opened" in dialog.validation_label.text()
        assert dialog.import_button.isEnabled() is False
        dialog.close()

    def test_a_roster_with_no_attendance_column_warns(self, qtbot, tmp_path):
        path = tmp_path / "ids_only.csv"
        path.write_text("Roll No.,Name\n100001,CANDIDATE A\n", encoding="utf-8")
        dialog = RosterImportDialog(path)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda: dialog.validation is not None, timeout=10_000)
        assert "No marks/attendance column" in dialog.validation_label.text()
        assert dialog.import_button.isEnabled() is True, "still importable"
        dialog.close()


class TestResponsiveness:
    def test_the_event_loop_keeps_running_while_reconciliation_runs(
        self, qtbot, page: AttendancePage, roster_file: Path
    ):
        # A QTimer that could not tick if reconciliation were happening on the
        # GUI thread is the honest form of "the window stayed responsive".
        ticks: list[int] = []
        heartbeat = QTimer()
        heartbeat.setInterval(5)
        heartbeat.timeout.connect(lambda: ticks.append(1))
        heartbeat.start()
        try:
            import_roster(qtbot, page, roster_file)
        finally:
            heartbeat.stop()
        assert ticks, "the GUI thread was blocked while reconciliation ran"

    def test_an_import_reads_the_set_scope_off_the_gui_thread(
        self, qtbot, page: AttendancePage, roster_file: Path, monkeypatch
    ):
        """It reads the whole session: once per import cost seconds at 6,400 sheets."""
        import threading

        from omr_scanner.services import reconciliation_store

        original = reconciliation_store.script_scope
        on_gui: list[int] = []

        def counted(*args: object, **kwargs: object) -> object:
            if threading.current_thread() is threading.main_thread():
                on_gui.append(1)
            return original(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(reconciliation_store, "script_scope", counted)
        import_roster(qtbot, page, roster_file)
        page.refresh_table()

        assert on_gui == []
        assert page.state.scope is not None


class TestPersistenceAcrossPages:
    def test_decisions_are_still_there_on_a_fresh_page(
        self, qtbot, imported: AttendancePage, project_session, batch
    ):
        select(imported, "100004")
        imported.reason_combo.setCurrentText(
            ReconciliationReason.SCRIPT_MISSING.label
        )
        with qtbot.waitSignal(imported.resolution_recorded, timeout=10_000):
            imported.toggle_dismissed()

        spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
        fresh = AttendancePage(spec)
        qtbot.addWidget(fresh)
        try:
            fresh.on_project_changed(project_session)
            fresh.set_operator(OPERATOR)
            fresh.set_batch(batch)
            fresh.status_filter.setCurrentIndex(0)
            found = {e.candidate_id: e for e in fresh.state.entries}
            assert found["100004"].resolution is ResolutionState.DISMISSED
            assert found["100004"].reviewer == OPERATOR
        finally:
            fresh.close()


class TestWindowIntegration:
    def test_the_attendance_stage_is_no_longer_a_placeholder(self, qtbot, tmp_path):
        window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        try:
            page = window._attendance_page()
            assert isinstance(page, AttendancePage)
            assert window.show_page("attendance") is True
        finally:
            window.close()

    def test_the_reviewer_name_reaches_the_page(self, qtbot, tmp_path):
        config = AppConfig().with_reviewer_name("Dr. Configured")
        window = MainWindow(config, config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        try:
            page = window._attendance_page()
            assert page is not None
            assert page.state.operator == "Dr. Configured"
        finally:
            window.close()

    def test_the_window_can_open_a_batch_for_reconciliation(self, qtbot, tmp_path):
        window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
        qtbot.addWidget(window)
        try:
            assert window.reconcile_batch("abc") is True
            page = window._attendance_page()
            assert page is not None and page.state.batch_id == "abc"
        finally:
            window.close()


# ----------------------------------------------------------------------
# Per-Set attendance (Part 2)
# ----------------------------------------------------------------------
SET_ROSTERS: dict[str, str] = {
    # Roll 100001 is deliberately in *both* sets: two different people who
    # happen to share a roll number across two independent posts.
    "10": (
        "Roll No.,Name,Total,Merit\n"
        "100001,ELECTRICAL A,55,1\n"
        "100002,ELECTRICAL B,ABSENT,---\n"
    ),
    "11": (
        "Roll No.,Name,Total,Merit\n"
        "100001,CIVIL A,70,1\n"
        "200002,CIVIL B,60,2\n"
        "200003,CIVIL C,abs,---\n"
    ),
}


def _set_roster_file(tmp_path: Path, code: str) -> Path:
    """A candidate list for one set, named after it so the pairing is visible."""
    path = tmp_path / f"set{code}_attendance.csv"
    path.write_text(SET_ROSTERS[code], encoding="utf-8")
    return path


def _assign(page: AttendancePage, code: str, path: Path, qtbot=None) -> object:
    """Assign an attendance file to a set through the page's own method.

    Pass ``qtbot`` when the test goes on to read reconciliation results:
    ``commit_roster`` reconciles on a worker thread, so ``state.entries`` is
    not populated until the ``reconciled`` signal arrives - the same reason
    the module-level :func:`import_roster` helper waits for it.
    """
    exam_set = next(
        item.exam_set for item in page.state.sets if item.exam_set.code == code
    )
    assert page.select_set(exam_set.set_id) is True
    validation = read_roster(path)
    if qtbot is None:
        assert page.commit_roster(validation, source_path=path) is True
    else:
        with qtbot.waitSignal(page.reconciled, timeout=10_000):
            assert page.commit_roster(validation, source_path=path) is True
    return exam_set


@pytest.fixture
def three_sets(project_session: ProjectSession):
    """The brief's own example: one exam, three posts."""
    database = project_session.database
    return [
        project_sets.add_set(database, "10", "Name of Post: Assistant Engineer (Electrical)"),
        project_sets.add_set(database, "11", "Name of Post: Assistant Engineer (Civil)"),
        project_sets.add_set(database, "12", "Name of Post: Assistant Engineer (Mechanical)"),
    ]


@pytest.fixture
def set_page(qtbot, project_session: ProjectSession, batch, three_sets):
    """An Attendance page on a project that defines three sets."""
    spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
    attendance = AttendancePage(spec)
    qtbot.addWidget(attendance)
    attendance.on_project_changed(project_session)
    attendance.set_operator(OPERATOR)
    attendance.set_batch(batch)
    yield attendance
    attendance.close()


class TestSetsAreListed:
    def test_every_defined_set_has_a_row(self, set_page: AttendancePage):
        assert set_page.set_table.rowCount() == 3
        codes = [
            set_page.set_table.item(row, 0).text()
            for row in range(set_page.set_table.rowCount())
        ]
        assert codes == ["Set 10", "Set 11", "Set 12"]

    def test_each_row_shows_its_description(self, set_page: AttendancePage):
        descriptions = [
            set_page.set_table.item(row, 1).text()
            for row in range(set_page.set_table.rowCount())
        ]
        assert descriptions[0] == "Name of Post: Assistant Engineer (Electrical)"
        assert descriptions[2] == "Name of Post: Assistant Engineer (Mechanical)"

    def test_the_exam_name_is_shown(self, set_page: AttendancePage, project_session):
        assert project_session.exam_name in set_page.exam_label.text()

    def test_a_set_without_attendance_says_so(self, set_page: AttendancePage):
        assert set_page.set_table.item(0, 2).text() == "None assigned"
        assert "No attendance file assigned" in set_page.set_table.item(0, 6).text()

    def test_the_first_set_is_selected_to_begin_with(self, set_page: AttendancePage):
        chosen = set_page.selected_set()
        assert chosen is not None
        assert chosen.code == "10"

    def test_the_row_carries_the_stable_id_not_its_position(
        self, set_page: AttendancePage, three_sets
    ):
        stored = set_page.set_table.item(1, 0).data(Qt.ItemDataRole.UserRole)
        assert stored == three_sets[1].set_id
        assert stored not in {"0", "1", "2"}

    def test_the_no_sets_notice_is_hidden_when_sets_exist(
        self, set_page: AttendancePage
    ):
        assert set_page.no_sets_label.isVisibleTo(set_page) is False


class TestProjectWithoutSets:
    def test_the_page_points_at_project_configuration(self, page: AttendancePage):
        assert page.no_sets_label.isVisibleTo(page) is True
        assert "Project Configuration" in page.no_sets_label.text()

    def test_the_set_table_is_hidden(self, page: AttendancePage):
        assert page.set_table.isVisibleTo(page) is False

    def test_attendance_still_works_unscoped(self, imported: AttendancePage):
        # The 56 tests above already prove this in depth; this states it.
        assert imported.selected_set() is None
        assert imported.state.roster is not None
        assert imported.state.roster.set_id is None


class TestAssigningPerSet:
    def test_each_set_takes_its_own_file(self, set_page: AttendancePage, tmp_path):
        for code in ("10", "11"):
            _assign(set_page, code, _set_roster_file(tmp_path, code))
        files = {
            set_page.set_table.item(row, 0).text(): set_page.set_table.item(row, 2).text()
            for row in range(set_page.set_table.rowCount())
        }
        assert files["Set 10"] == "set10_attendance.csv"
        assert files["Set 11"] == "set11_attendance.csv"
        assert files["Set 12"] == "None assigned"

    def test_the_candidate_count_is_per_set(self, set_page: AttendancePage, tmp_path):
        for code in ("10", "11"):
            _assign(set_page, code, _set_roster_file(tmp_path, code))
        counts = {
            set_page.set_table.item(row, 0).text(): set_page.set_table.item(row, 3).text()
            for row in range(set_page.set_table.rowCount())
        }
        assert counts["Set 10"] == "2"
        assert counts["Set 11"] == "3"

    def test_assigning_one_set_leaves_the_others_alone(
        self, set_page: AttendancePage, tmp_path, three_sets
    ):
        _assign(set_page, "10", _set_roster_file(tmp_path, "10"))
        _assign(set_page, "11", _set_roster_file(tmp_path, "11"))
        database = set_page.database
        first = reconciliation_store.active_roster(database, three_sets[0].set_id)
        second = reconciliation_store.active_roster(database, three_sets[1].set_id)
        assert first is not None and second is not None
        assert first.roster_id != second.roster_id
        assert first.source_name == "set10_attendance.csv"
        assert second.source_name == "set11_attendance.csv"

    def test_a_set_with_no_file_still_has_no_roster(
        self, set_page: AttendancePage, tmp_path, three_sets
    ):
        """§15: nothing is borrowed from a neighbouring set."""
        _assign(set_page, "10", _set_roster_file(tmp_path, "10"))
        third = reconciliation_store.active_roster(
            set_page.database, three_sets[2].set_id
        )
        assert third is None
        assert set_page.select_set(three_sets[2].set_id) is True
        assert set_page.state.roster is None
        assert "no candidate list imported" in set_page.roster_label.text()

    def test_selecting_a_set_shows_only_its_candidates(
        self, qtbot, set_page: AttendancePage, tmp_path, three_sets
    ):
        for code in ("10", "11"):
            _assign(set_page, code, _set_roster_file(tmp_path, code), qtbot)

        set_page.select_set(three_sets[0].set_id)
        set_page.refresh_table()
        set_page.status_filter.setCurrentIndex(0)
        names = {entry.display_name for entry in set_page.state.entries}
        assert "ELECTRICAL A" in names
        assert not any(name.startswith("CIVIL") for name in names)

        set_page.select_set(three_sets[1].set_id)
        set_page.refresh_table()
        set_page.status_filter.setCurrentIndex(0)
        names = {entry.display_name for entry in set_page.state.entries}
        assert "CIVIL A" in names
        assert not any(name.startswith("ELECTRICAL") for name in names)

    def test_the_same_roll_in_two_sets_does_not_collide(
        self, qtbot, set_page: AttendancePage, tmp_path, three_sets
    ):
        """Roll 100001 exists in both sets and means two different people."""
        for code in ("10", "11"):
            _assign(set_page, code, _set_roster_file(tmp_path, code), qtbot)

        set_page.select_set(three_sets[0].set_id)
        set_page.refresh_table()
        set_page.status_filter.setCurrentIndex(0)
        electrical = {e.candidate_id: e.display_name for e in set_page.state.entries}

        set_page.select_set(three_sets[1].set_id)
        set_page.refresh_table()
        set_page.status_filter.setCurrentIndex(0)
        civil = {e.candidate_id: e.display_name for e in set_page.state.entries}

        assert electrical["100001"] == "ELECTRICAL A"
        assert civil["100001"] == "CIVIL A"

    def test_replacing_one_sets_file_is_confirmed_and_scoped(
        self, set_page: AttendancePage, tmp_path, monkeypatch
    ):
        asked: list[str] = []

        def refuse(*args: object, **_kwargs: object) -> QMessageBox.StandardButton:
            asked.append(str(args[2]) if len(args) > 2 else "")
            return QMessageBox.StandardButton.No

        _assign(set_page, "10", _set_roster_file(tmp_path, "10"))
        monkeypatch.setattr(QMessageBox, "question", refuse)
        other = tmp_path / "replacement.csv"
        other.write_text("Roll No.,Name\n300001,SOMEBODY\n", encoding="utf-8")
        assert set_page.import_from(other) is False
        assert asked and "Set 10 already uses" in asked[0]
        assert "No other set is affected" in asked[0]


class TestPerSetPersistence:
    def test_the_association_survives_close_and_reopen(
        self, set_page: AttendancePage, project_session, tmp_path
    ):
        for code in ("10", "11"):
            _assign(set_page, code, _set_roster_file(tmp_path, code))
        root = project_session.root
        set_page.close()
        project_session.close()

        with open_project(root) as reopened:
            overview = {
                status.exam_set.code: status
                for status in set_attendance.attendance_overview(reopened.database)
            }
        assert overview["10"].attendance_file == "set10_attendance.csv"
        assert overview["11"].attendance_file == "set11_attendance.csv"
        assert overview["12"].has_attendance is False

    def test_a_fresh_page_shows_the_same_pairing(
        self, qtbot, set_page: AttendancePage, project_session, batch, tmp_path
    ):
        _assign(set_page, "11", _set_roster_file(tmp_path, "11"))

        spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
        fresh = AttendancePage(spec)
        qtbot.addWidget(fresh)
        try:
            fresh.on_project_changed(project_session)
            fresh.set_batch(batch)
            files = {
                fresh.set_table.item(row, 0).text(): fresh.set_table.item(row, 2).text()
                for row in range(fresh.set_table.rowCount())
            }
            assert files["Set 11"] == "set11_attendance.csv"
            assert files["Set 10"] == "None assigned"
        finally:
            fresh.close()


class TestManySets:
    def test_thirty_sets_stay_listed_and_selectable(
        self, qtbot, project_session: ProjectSession, batch
    ):
        database = project_session.database
        created = [
            project_sets.add_set(database, f"S{index:02d}", f"Post number {index}")
            for index in range(30)
        ]
        spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
        page = AttendancePage(spec)
        qtbot.addWidget(page)
        try:
            page.on_project_changed(project_session)
            assert page.set_table.rowCount() == 30
            # The last one is reachable by its own id, not by scrolling luck.
            assert page.select_set(created[-1].set_id) is True
            chosen = page.selected_set()
            assert chosen is not None and chosen.code == "S29"
        finally:
            page.close()


class TestReadOnlyProject:
    def test_choosing_a_file_is_disabled(self, qtbot, project_session, batch, tmp_path):
        database = project_session.database
        project_sets.add_set(database, "10", "Electrical")
        root = project_session.root
        project_session.close()

        with open_project(root, read_only=True) as reader:
            spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
            page = AttendancePage(spec)
            qtbot.addWidget(page)
            try:
                page.on_project_changed(reader)
                assert page.set_table.rowCount() == 1
                assert page.import_button.isEnabled() is False
                assert page.assign_existing_button.isEnabled() is False
            finally:
                page.close()


class TestLegacyRosterAssignment:
    def test_an_unassigned_list_is_offered_but_never_attached_automatically(
        self, qtbot, project_session: ProjectSession, batch, roster_file: Path
    ):
        """§29: migration left it unassigned; only an operator resolves it."""
        database = project_session.database
        reconciliation_store.import_roster(database, read_roster(roster_file))
        exam_set = project_sets.add_set(database, "10", "Electrical")

        spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
        page = AttendancePage(spec)
        qtbot.addWidget(page)
        try:
            page.on_project_changed(project_session)
            page.set_operator(OPERATOR)
            page.set_batch(batch)
            # Offered...
            assert page.assign_existing_button.isVisibleTo(page) is True
            # ...and until it is taken up, the set genuinely has nothing.
            assert reconciliation_store.active_roster(database, exam_set.set_id) is None
            assert page.state.roster is None

            assert page.assign_existing_roster() is True
            attached = reconciliation_store.active_roster(database, exam_set.set_id)
            assert attached is not None
            assert attached.source_name == "candidates.csv"
            assert page.assign_existing_button.isVisibleTo(page) is False
        finally:
            page.close()


class TestStableObjectNames:
    def test_the_widgets_can_be_found_by_name(self, page: AttendancePage):
        for name in (
            "attendanceExamNameLabel",
            "attendanceNoSetsLabel",
            "setAttendanceTable",
            "unassignedRosterLabel",
            "assignExistingRosterButton",
            "activeRosterLabel",
            "importRosterButton",
            "downloadSampleTemplateButton",
            "reconcileButton",
            "reconciliationSummaryLabel",
            "reconciliationStatusFilter",
            "reconciliationResolutionFilter",
            "reconciliationSearchBox",
            "reconciliationTable",
            "reconciliationCountLabel",
            "reconciliationDetailLabel",
            "entryScriptsList",
            "assignCandidateEdit",
            "assignScriptButton",
            "excludeScriptButton",
            "overrideAttendanceButton",
            "dismissEntryButton",
            "reconciliationReasonCombo",
            "reconciliationReasonText",
            "reconciliationHistoryLabel",
            "reconciliationOperatorLabel",
        ):
            assert page.findChild(object, name) is not None, name

    def test_the_import_dialog_names_its_widgets(self, qtbot, roster_file: Path):
        dialog = RosterImportDialog(roster_file)
        qtbot.addWidget(dialog)
        try:
            for name in (
                "rosterFileLabel",
                "rosterSheetCombo",
                "candidateIdColumnCombo",
                "candidateNameColumnCombo",
                "attendanceColumnCombo",
                "rosterPreviewTable",
                "rosterValidationLabel",
                "confirmRosterImportButton",
            ):
                assert dialog.findChild(object, name) is not None, name
            assert isinstance(
                dialog.findChild(QPushButton, "confirmRosterImportButton"),
                QPushButton,
            )
        finally:
            dialog.close()


# ----------------------------------------------------------------------
# Choose / Replace Attendance File - the reported defect
# ----------------------------------------------------------------------
def _accept_every_prompt(qtbot, monkeypatch) -> None:
    """Drive `import_from` end to end: confirm, map, accept."""

    def exec_(dialog: RosterImportDialog) -> int:
        qtbot.waitUntil(lambda: dialog.validation is not None, timeout=10_000)
        return RosterImportDialog.DialogCode.Accepted

    monkeypatch.setattr(RosterImportDialog, "exec", exec_)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes),
    )
    monkeypatch.setattr(QMessageBox, "information", staticmethod(_ignore))


def _workbook(path: Path, first_roll: int) -> Path:
    """A sample attendance workbook whose roll numbers start at ``first_roll``."""
    import openpyxl

    from omr_scanner.services.candidate_import import save_sample_template

    path.parent.mkdir(parents=True, exist_ok=True)
    save_sample_template(path, overwrite=True)
    book = openpyxl.load_workbook(path)
    offset = 0
    for row in book.active.iter_rows():
        for cell in row:
            text = str(cell.value) if cell.value is not None else ""
            if text.isdigit() and len(text) >= 5:
                cell.value = str(first_roll + offset)
                offset += 1
    book.save(path)
    return path


def _csv(path: Path, rolls: tuple[str, ...]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "Roll No.,Name,Total\n" + "".join(f"{roll},NAME {roll},50\n" for roll in rolls),
        encoding="utf-8",
    )
    return path


def _registered(page: AttendancePage) -> set[str]:
    page.status_filter.setCurrentIndex(0)
    return {entry.candidate_id for entry in page.state.entries if entry.is_registered}


class TestReplacingAnAttendanceFile:
    def test_the_replacement_is_shown_and_used_at_once(
        self, qtbot, monkeypatch, set_page: AttendancePage, tmp_path, three_sets
    ):
        _accept_every_prompt(qtbot, monkeypatch)
        first = _csv(tmp_path / "a" / "first.csv", ("100001", "100002"))
        second = _csv(tmp_path / "b" / "second.csv", ("200001", "200002", "200003"))
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            assert set_page.import_from(first) is True
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            assert set_page.import_from(second) is True

        assert set_page.set_table.item(0, 2).text() == "second.csv"
        assert set_page.set_table.item(0, 3).text() == "3"
        assert "second.csv" in set_page.roster_label.text()
        assert set_page.state.roster.source_name == "second.csv"
        active = reconciliation_store.active_roster(set_page.database, three_sets[0].set_id)
        assert active.roster_id == set_page.state.roster.roster_id

    def test_no_candidate_of_the_old_file_is_kept(
        self, qtbot, monkeypatch, set_page: AttendancePage, tmp_path
    ):
        _accept_every_prompt(qtbot, monkeypatch)
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_csv(tmp_path / "first.csv", ("100003", "100004")))
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_csv(tmp_path / "second.csv", ("200001",)))
        assert _registered(set_page) == {"200001"}

    def test_a_same_named_file_from_another_folder_is_told_apart(
        self, qtbot, monkeypatch, set_page: AttendancePage, tmp_path
    ):
        _accept_every_prompt(qtbot, monkeypatch)
        first = _workbook(tmp_path / "morning" / "attendance.xlsx", 300001)
        second = _workbook(tmp_path / "evening" / "attendance.xlsx", 400001)
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(first)
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(second)

        # The name is the same; the stored path, and so the tooltip, is not.
        assert set_page.set_table.item(0, 2).text() == "attendance.xlsx"
        assert set_page.set_table.item(0, 2).toolTip() == str(second)
        assert set_page.state.roster.source_path == str(second)
        registered = _registered(set_page)
        assert registered
        assert all(roll.startswith("4000") for roll in registered)
        association = set_page.selected_set_status().association
        assert association is not None
        assert association.template_path == str(second)

    def test_a_superseded_attendance_workbook_stops_being_the_template(
        self, qtbot, monkeypatch, set_page: AttendancePage, tmp_path
    ):
        # The root cause: an .xlsx replaced by a file that cannot be a template
        # left the old workbook as the set's template - shown beside the new
        # file, and used to build the set's result.
        _accept_every_prompt(qtbot, monkeypatch)
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_workbook(tmp_path / "first.xlsx", 300001))
        assert set_page.selected_set_status().association is not None

        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_csv(tmp_path / "second.csv", ("200001",)))

        assert set_page.selected_set_status().association is None
        assert "first.xlsx" not in set_page.template_label.text()
        assert "CSV" in set_page.template_label.text()
        # ...and the new file's name is not hidden behind that message.
        assert "second.csv" in set_page.roster_label.text()

    def test_a_template_chosen_on_reports_is_kept(
        self, qtbot, monkeypatch, set_page: AttendancePage, tmp_path, three_sets
    ):
        from omr_scanner.services import report_store
        from omr_scanner.services.report_template import preview_template

        _accept_every_prompt(qtbot, monkeypatch)
        chosen = _workbook(tmp_path / "result_layout.xlsx", 500001)
        preview = preview_template(chosen)
        report_store.associate_template(
            set_page.database,
            "10",
            chosen,
            preview.suggestion.to_mapping(),
            sheet_name=preview.sheet,
            set_id=three_sets[0].set_id,
            source_kind=set_attendance.SOURCE_KIND_MANUAL,
        )
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_csv(tmp_path / "list.csv", ("200001",)))
        association = set_page.selected_set_status().association
        assert association is not None
        assert association.template_path == str(chosen)

    def test_the_replacement_survives_reopening_the_project(
        self, qtbot, monkeypatch, set_page: AttendancePage, project_session, tmp_path
    ):
        _accept_every_prompt(qtbot, monkeypatch)
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(_csv(tmp_path / "first.csv", ("100001",)))
        second = _csv(tmp_path / "other" / "first.csv", ("200001", "200002"))
        with qtbot.waitSignal(set_page.reconciled, timeout=10_000):
            set_page.import_from(second)
        root = project_session.root
        set_page.close()
        project_session.close()

        with open_project(root) as reopened:
            overview = {
                status.exam_set.code: status
                for status in set_attendance.attendance_overview(reopened.database)
            }
        assert overview["10"].roster.source_path == str(second)
        assert overview["10"].candidate_count == 2
        assert overview["11"].has_attendance is False

    def test_the_result_template_is_not_a_set_table_column(self, set_page: AttendancePage):
        headers = [
            set_page.set_table.horizontalHeaderItem(column).text()
            for column in range(set_page.set_table.columnCount())
        ]
        assert "Result template" not in headers
        assert headers == [
            "Set", "Description", "Attendance file", "Candidates", "Present",
            "Absent", "Status",
        ]


class TestRoomAndSorting:
    @pytest.fixture
    def with_rooms(self, qtbot, page: AttendancePage, tmp_path: Path) -> AttendancePage:
        path = tmp_path / "rooms.csv"
        path.write_text(
            "Roll No.,Name,Room,Total\n"
            "100001,CANDIDATE A,R-2,55\n"
            "100002,CANDIDATE B,R-10,60\n"
            "100003,CANDIDATE C,R-1,ABSENT\n",
            encoding="utf-8",
        )
        import_roster(qtbot, page, path)
        page.status_filter.setCurrentIndex(0)  # Everything
        return page

    def test_the_room_column_shows_the_list_s_room(self, with_rooms: AttendancePage):
        assert with_rooms.table.horizontalHeaderItem(3).text() == "Room"
        rooms = {
            with_rooms.table.item(row, 1).text(): with_rooms.table.item(row, 3).text()
            for row in range(with_rooms.table.rowCount())
        }
        assert rooms["100001"] == "R-2"
        assert rooms["100003"] == "R-1"

    def test_clicking_a_heading_sorts_and_reverses(self, with_rooms: AttendancePage):
        header = with_rooms.table.horizontalHeader()
        header.setSortIndicator(1, Qt.SortOrder.DescendingOrder)
        ids = [with_rooms.table.item(r, 1).text() for r in range(with_rooms.table.rowCount())]
        assert ids == sorted(ids, reverse=True)
        assert [e.candidate_id for e in with_rooms.state.entries] == ids
        header.setSortIndicator(1, Qt.SortOrder.AscendingOrder)
        ids = [with_rooms.table.item(r, 1).text() for r in range(with_rooms.table.rowCount())]
        assert ids == sorted(ids)

    def test_sorting_survives_a_refresh(self, with_rooms: AttendancePage):
        with_rooms.table.horizontalHeader().setSortIndicator(
            3, Qt.SortOrder.AscendingOrder
        )
        with_rooms.refresh_table()
        rooms = [
            with_rooms.table.item(r, 3).text() for r in range(with_rooms.table.rowCount())
        ]
        present = [room for room in rooms if room]
        assert present == sorted(present, key=str.casefold)


class TestExportView:
    def test_the_rows_shown_are_exported(self, imported: AttendancePage, tmp_path: Path):
        import openpyxl

        assert imported.export_view_button.isEnabled()
        written = imported.export_view_to(tmp_path / "view.xlsx")
        assert written is not None
        sheet = openpyxl.load_workbook(written).active
        assert [c.value for c in sheet[1]][:4] == ["Status", "Candidate ID", "Name", "Room"]
        exported = [sheet.cell(row=r, column=2).value for r in range(2, sheet.max_row + 1)]
        assert exported == [
            imported.table.item(r, 1).text() for r in range(imported.table.rowCount())
        ]
        assert "exported to" in imported.table_count_label.text()

    def test_csv_follows_the_filter(self, imported: AttendancePage, tmp_path: Path):
        import csv

        imported.status_filter.setCurrentIndex(0)  # Everything
        written = imported.export_view_to(tmp_path / "all.csv")
        assert written is not None
        with written.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        assert len(rows) - 1 == imported.table.rowCount()


class TestSearchIsDebounced:
    def test_typing_waits_for_a_pause(self, qtbot, imported: AttendancePage):
        imported.status_filter.setCurrentIndex(0)
        before = len(imported.state.entries)
        imported.search_box.setText("100004")
        assert len(imported.state.entries) == before  # not yet
        qtbot.waitUntil(
            lambda: [e.candidate_id for e in imported.state.entries] == ["100004"],
            timeout=3000,
        )
