"""Investigating an attendance exception from the scan itself (Step 6).

Scope:
    The Attendance stage as an operator reconciliation workstation: the two
    contradictions that most often mean a roll number was written or read
    wrongly, the evidence behind them, and a correction that goes through the
    same review ledger the Resolve stage writes.

The sheets are real: rendered, read by the real engine, stored by the real
batch recorder, so the inspector re-reads a genuine scan exactly as it would
for an operator.

    SYN_000001  170501  - its own candidate, present           -> Matched
    SYN_000002  170502  - its own candidate, present           -> Matched
    SYN_000003  170504  - written by 170503; 170504 was absent  -> the case
    SYN_000004  17050_  - last digit left blank                 -> unread ID

    Roster: 170501 P, 170502 P, 170503 P, 170504 ABSENT, 170505 P
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import cv2
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from sqlalchemy import select as sql_select
from tests.conftest import build_answer_sheet_template, render_marked_sheet
from tests.gui.test_resolve_page import sheet_marks

from omr_scanner.config import AppConfig
from omr_scanner.config.app_config import (
    MAX_SPLIT_RATIO,
    MIN_SPLIT_RATIO,
    load_app_config,
)
from omr_scanner.database.models import AuditEvent, ReviewConflict
from omr_scanner.domain.reconciliation import ReconciliationStatus
from omr_scanner.domain.review import ConflictType, FieldKind, ReasonCode, ValueSource
from omr_scanner.domain.scan_lifecycle import RejectionReason
from omr_scanner.gui.attendance.page import DEFAULT_SPLIT_RATIO, AttendancePage
from omr_scanner.gui.main_window import MainWindow
from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.services import (
    batch_store,
    open_project,
    project_sets,
    reconciliation_store,
    review_store,
    scan_lifecycle,
)
from omr_scanner.services.batch_processor import process_batch
from omr_scanner.services.candidate_import import read_roster

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.services import ProjectSession

pytestmark = pytest.mark.gui

OPERATOR = "Dr. A. Rahman"
TIMEOUT_MS = 120_000

ROSTER = (
    "Roll No.,Name,Total\n"
    "170501,KARIM A,55\n"
    "170502,RAHIM B,60\n"
    "170503,SALMA C,48\n"
    "170504,NADIA D,ABSENT\n"
    "170505,FARID E,51\n"
)

SHEETS = (
    ("SYN_000001.png", "170501"),
    ("SYN_000002.png", "170502"),
    ("SYN_000003.png", "170504"),
    ("SYN_000004.png", "17050"),
)


@pytest.fixture
def template():
    return build_answer_sheet_template()


@pytest.fixture
def batch(project_session: ProjectSession, template, tmp_path: Path) -> str:
    """Render, read, store and conflict-check the four sheets."""
    scans = tmp_path / "scans"
    scans.mkdir()
    paths = []
    for name, roll in SHEETS:
        path = scans / name
        cv2.imwrite(str(path), render_marked_sheet(template, sheet_marks(roll)))
        paths.append(path)
    database = project_session.database
    batch_id = batch_store.create_batch(
        database, paths, identity=batch_store.BatchIdentity.of(template)
    )
    recorder = batch_store.BatchRecorder(database=database, batch_id=batch_id)
    report = process_batch(paths, template, on_result=recorder.record, workers=1)
    recorder.flush()
    batch_store.finalise_batch(database, batch_id)
    ids = batch_store.scan_ids_by_path(database, batch_id)
    for item in report.processed:
        review_store.sync_conflicts(
            database,
            batch_id=batch_id,
            scan_id=ids[item.source_path],
            result=item.result,
            template=template,
        )
    return batch_id


def _page(qtbot, project_session, template, batch) -> AttendancePage:
    spec = next(item for item in WORKFLOW_PAGES if item.key == "attendance")
    page = AttendancePage(spec)
    qtbot.addWidget(page)
    page.on_project_changed(project_session)
    page.set_template(template)
    page.set_operator(OPERATOR)
    page.set_batch(batch)
    return page


@pytest.fixture
def roster_path(tmp_path: Path) -> Path:
    path = tmp_path / "attendance.csv"
    path.write_text(ROSTER, encoding="utf-8")
    return path


@pytest.fixture
def page(qtbot, project_session, template, batch, roster_path):
    """The Attendance page with the roster imported and reconciled."""
    attendance = _page(qtbot, project_session, template, batch)
    with qtbot.waitSignal(attendance.reconciled, timeout=TIMEOUT_MS):
        assert attendance.commit_roster(read_roster(roster_path), source_path=roster_path)
    yield attendance
    attendance.close()


@pytest.fixture
def confirmed(monkeypatch, page: AttendancePage) -> list[dict]:
    """Record every override warning, and confirm it."""
    seen: list[dict] = []

    def confirm(_shape: object, overrides: dict) -> bool:
        seen.append(dict(overrides))
        return True

    monkeypatch.setattr(page.inspector, "confirm_override", confirm)
    return seen


def select(page: AttendancePage, candidate_id: str) -> None:
    for row, entry in enumerate(page.state.entries):
        if entry.candidate_id == candidate_id:
            page.table.selectRow(row)
            return
    raise AssertionError(f"{candidate_id} is not shown")


def status_of(page: AttendancePage, candidate_id: str) -> ReconciliationStatus:
    entries = reconciliation_store.list_entries(
        page.database, page.state.roster.roster_id, page.state.batch_id
    )
    return next(item.status for item in entries if item.candidate_id == candidate_id)


def inspect(qtbot, page: AttendancePage) -> None:
    with qtbot.waitSignal(page.inspector.loaded, timeout=TIMEOUT_MS):
        assert page.inspect_selected_script() is True


def correct_id(qtbot, page: AttendancePage, value: str) -> None:
    page.inspector.editor(FieldKind.IDENTIFIER).setText(value)
    with qtbot.waitSignal(page.reconciled, timeout=TIMEOUT_MS):
        assert page.inspector.apply_correction(FieldKind.IDENTIFIER) is True


class TestTheStatesAreDistinguished:
    def test_the_chips_count_each_kind(self, page: AttendancePage):
        chips = {key: chip.text() for key, chip in page._chips.items()}
        assert chips["matched"] == "Matched  2"
        assert chips["missing"] == "Missing script  2"
        assert chips["absent"] == "Absent + script  1"
        assert chips["unrecognised"] == "Unrecognised  1"
        assert chips["duplicate"] == "Duplicates  0"

    def test_expected_present_with_no_script_is_missing(self, page: AttendancePage):
        assert status_of(page, "170503") is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT
        select(page, "170503")
        row = page.table.currentRow()
        assert page.table.item(row, 0).text() == "⚠ Missing script"
        assert "no script matched" in page.table.item(row, 7).text()

    def test_absent_with_a_script_is_its_own_contradiction(self, page: AttendancePage):
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_WITH_SCRIPT
        select(page, "170504")
        row = page.table.currentRow()
        assert page.table.item(row, 0).text() == "! Absent but script found"
        assert page.table.item(row, 6).text() == "170504"

    def test_the_problem_is_stated_in_the_detail_panel(self, page: AttendancePage):
        select(page, "170504")
        text = page.detail_label.text()
        assert "NADIA D" in text
        assert "Marked absent" in text
        assert "1 scanned script recognised as 170504" in text
        assert "Another candidate may have filled in this roll number" in text


class TestWhereToLook:
    def test_an_absent_candidates_script_suggests_who_wrote_it(self, page: AttendancePage):
        select(page, "170504")
        assert page.scripts_list.count() == 1
        assert "SYN_000003.png" in page.scripts_list.item(0).text()
        leads = [page.leads_list.item(i).text() for i in range(page.leads_list.count())]
        assert any(text.startswith("170503") and "1 edit away" in text for text in leads)
        # 170505 also differs by one digit; both are suggestions, neither is chosen.
        assert status_of(page, "170503") is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT

    def test_a_missing_script_points_at_the_misfiled_sheet(
        self, qtbot, page: AttendancePage
    ):
        select(page, "170503")
        leads = [page.leads_list.item(i).text() for i in range(page.leads_list.count())]
        assert any("SYN_000003.png" in text and "absent" in text for text in leads)
        row = next(i for i, text in enumerate(leads) if "SYN_000003.png" in text)
        page.leads_list.setCurrentRow(row)
        with qtbot.waitSignal(page.inspector.loaded, timeout=TIMEOUT_MS):
            assert page.follow_selected_lead() is True
        assert page.inspector.effective_value(FieldKind.IDENTIFIER) == "170504"

    def test_nothing_is_reassigned_by_a_lead(self, page: AttendancePage):
        select(page, "170503")
        select(page, "170504")
        assert status_of(page, "170503") is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_WITH_SCRIPT


class TestInspectingTheScan:
    def test_the_original_scan_and_the_read_sheet_are_shown(
        self, qtbot, page: AttendancePage
    ):
        select(page, "170504")
        inspect(qtbot, page)
        inspector = page.inspector
        assert inspector.view_tabs.currentIndex() == 0, "the original scan first"
        assert inspector.view_tabs.tabText(0) == "Original scan"
        assert inspector.original_view.has_page is True
        assert inspector.read_view.has_page is True
        assert inspector.machine_value(FieldKind.IDENTIFIER) == "170504"
        assert inspector.editor(FieldKind.IDENTIFIER).text() == "170504"
        assert inspector.editor(FieldKind.SET_CODE).text() == "A"

    def test_enter_on_the_table_inspects(self, qtbot, page: AttendancePage):
        select(page, "170504")
        page.table.setFocus()
        with qtbot.waitSignal(page.inspector.loaded, timeout=TIMEOUT_MS):
            QTest.keyClick(page.table, Qt.Key.Key_Return)
        assert page.inspector.scan_id is not None

    def test_ctrl_f_focuses_the_search(self, qtbot, page: AttendancePage):
        from PySide6.QtWidgets import QApplication

        # A real key press, delivered only to an active window - as in the
        # Resolve stage's keyboard tests.
        page.show()
        page.activateWindow()
        page.raise_()
        page.table.setFocus()
        QApplication.processEvents()
        if not page.isActiveWindow():
            pytest.skip("this Qt platform plugin never activates a window")
        QTest.keyClick(page.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert page.focusWidget() is page.search_box

    def test_without_a_template_the_sheet_is_not_reread(
        self, qtbot, project_session, batch, roster_path
    ):
        attendance = _page(qtbot, project_session, None, batch)
        try:
            attendance.state.template = None
            with qtbot.waitSignal(attendance.reconciled, timeout=TIMEOUT_MS):
                attendance.commit_roster(read_roster(roster_path), source_path=roster_path)
            select(attendance, "170504")
            assert attendance.inspect_selected_script() is False
            assert attendance.inspector.editor(FieldKind.IDENTIFIER).isEnabled() is False
        finally:
            attendance.close()


class TestCorrectingTheWholeStudentId:
    def test_the_script_moves_to_the_candidate_who_wrote_it(
        self, qtbot, page: AttendancePage, confirmed
    ):
        select(page, "170504")
        inspect(qtbot, page)
        correct_id(qtbot, page, "170503")

        # Every position was read confidently, so the change is an override,
        # and the operator was asked first.
        assert confirmed == [{5: ("4", "3")}]
        assert status_of(page, "170503") is ReconciliationStatus.MATCHED
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_CONFIRMED
        chips = {key: chip.text() for key, chip in page._chips.items()}
        assert chips["matched"] == "Matched  3"
        assert chips["absent"] == "Absent + script  0"
        # ...and the operator is told where it went.
        assert "now filed under <b>170503</b> (Matched)" in page.table_count_label.text()

    def test_downstream_stages_read_the_corrected_id(
        self, qtbot, page: AttendancePage, confirmed
    ):
        select(page, "170504")
        inspect(qtbot, page)
        scan_id = page.inspector.scan_id
        correct_id(qtbot, page, "170503")
        found = review_store.effective_identifiers(page.database, page.state.batch_id)[scan_id]
        assert (found.machine_value, found.value) == ("170504", "170503")
        assert found.source is ValueSource.HUMAN
        scripts = {
            item.scan_id: item
            for item in reconciliation_store.batch_scripts(page.database, page.state.batch_id)
        }
        assert scripts[scan_id].effective_candidate_id == "170503"
        assert scripts[scan_id].machine_candidate_id == "170504"

    def test_the_ledger_keeps_the_machine_value_and_says_why(
        self, qtbot, page: AttendancePage, confirmed
    ):
        select(page, "170504")
        inspect(qtbot, page)
        scan_id = page.inspector.scan_id
        correct_id(qtbot, page, "170503")
        (record,) = [
            item
            for item in review_store.list_conflicts(
                page.database,
                page.state.batch_id,
                filters=review_store.ConflictFilter(scan_id=scan_id, include_withdrawn=True),
            )
            if item.conflict_type is ConflictType.MANUAL_OVERRIDE
        ]
        (event,) = review_store.history_for(page.database, record.conflict_id)
        assert event.machine_value == "4"
        assert (event.previous_value, event.new_value) == ("4", "3")
        assert event.reviewer == OPERATOR
        assert event.reason_code == ReasonCode.WRONG_ID_ENTERED.value
        assert review_store.is_override(event.detail)
        assert "Attendance stage" in event.detail
        assert "170504 (Absent but script found)" in event.detail

    def test_the_selection_does_not_jump_to_the_top(
        self, qtbot, page: AttendancePage, confirmed
    ):
        select(page, "170504")
        before = page.table.currentRow()
        assert before > 0
        inspect(qtbot, page)
        scan_id = page.inspector.scan_id
        correct_id(qtbot, page, "170503")
        # 170504 is settled and has left the exceptions; the row that took its
        # place is selected, and the sheet being inspected stays on screen.
        assert page.table.currentRow() == min(before, len(page.state.entries) - 1)
        assert page.inspector.scan_id == scan_id

    def test_the_correction_survives_reopening_the_project(
        self, qtbot, page: AttendancePage, project_session, confirmed
    ):
        select(page, "170504")
        inspect(qtbot, page)
        scan_id = page.inspector.scan_id
        correct_id(qtbot, page, "170503")
        root = project_session.root
        page.close()
        project_session.close()
        with open_project(root) as reopened:
            found = review_store.effective_identifiers(reopened.database, page.state.batch_id)
            assert found[scan_id].value == "170503"
            assert found[scan_id].machine_value == "170504"

    def test_cancelling_the_override_changes_nothing(
        self, qtbot, monkeypatch, page: AttendancePage
    ):
        monkeypatch.setattr(page.inspector, "confirm_override", lambda *_a: False)
        select(page, "170504")
        inspect(qtbot, page)
        page.inspector.editor(FieldKind.IDENTIFIER).setText("170503")
        assert page.inspector.apply_correction(FieldKind.IDENTIFIER) is False
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_WITH_SCRIPT
        assert review_store.effective_identifiers(page.database, page.state.batch_id)[
            page.inspector.scan_id
        ].source is ValueSource.MACHINE

    def test_one_undo_puts_it_back(self, qtbot, page: AttendancePage, confirmed):
        select(page, "170504")
        inspect(qtbot, page)
        correct_id(qtbot, page, "170503")
        with qtbot.waitSignal(page.reconciled, timeout=TIMEOUT_MS):
            assert page.inspector.undo_last() is True
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_WITH_SCRIPT
        assert status_of(page, "170503") is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT

    def test_an_invalid_id_is_refused(self, qtbot, page: AttendancePage):
        select(page, "170504")
        inspect(qtbot, page)
        page.inspector.editor(FieldKind.IDENTIFIER).setText("1705")
        assert page.inspector.apply_button(FieldKind.IDENTIFIER).isEnabled() is False
        assert "6 position" in page.inspector.preview_label.text()


class TestCompletingAnUnreadId:
    def test_an_incomplete_id_is_completed_without_an_override(
        self, qtbot, page: AttendancePage, confirmed
    ):
        page.status_filter.setCurrentIndex(page.status_filter.findText("Unrecognised ID"))
        assert len(page.state.entries) == 1
        page.table.selectRow(0)
        inspect(qtbot, page)
        assert page.inspector.editor(FieldKind.IDENTIFIER).text() == "17050?"
        correct_id(qtbot, page, "170505")
        assert confirmed == [], "the blank position was in dispute; nothing overridden"
        assert status_of(page, "170505") is ReconciliationStatus.MATCHED


def read_batch(project_session, template, folder: Path, sheets) -> str:
    """Render, read, store and conflict-check a batch - as the ``batch`` fixture."""
    folder.mkdir()
    paths = []
    for name, roll in sheets:
        path = folder / name
        cv2.imwrite(str(path), render_marked_sheet(template, sheet_marks(roll)))
        paths.append(path)
    database = project_session.database
    batch_id = batch_store.create_batch(
        database, paths, identity=batch_store.BatchIdentity.of(template)
    )
    recorder = batch_store.BatchRecorder(database=database, batch_id=batch_id)
    report = process_batch(paths, template, on_result=recorder.record, workers=1)
    recorder.flush()
    batch_store.finalise_batch(database, batch_id)
    ids = batch_store.scan_ids_by_path(database, batch_id)
    for item in report.processed:
        review_store.sync_conflicts(
            database, batch_id=batch_id, scan_id=ids[item.source_path],
            result=item.result, template=template,
        )
    scan_lifecycle.sync_reimports(database, batch_id)
    review_store.sync_duplicate_identifiers(database, batch_id)
    return batch_id


def ledger(database, **where: object) -> list[AuditEvent]:
    """The review ledger's conflict events matching ``where``."""
    query = sql_select(AuditEvent).where(AuditEvent.conflict_id != 0)
    for column, value in where.items():
        query = query.where(getattr(AuditEvent, column) == value)
    with database.session() as session:
        return list(session.scalars(query.order_by(AuditEvent.event_id)).all())


class TestCorrectingACrossBatchReplacement:
    """A cross-batch rescan corrected from its original's Attendance.

    Read in batch B, confirmed for an original of batch A, corrected from batch
    A's Attendance: the correction belongs to the rescan, in batch B.
    """

    def test_the_correction_is_filed_under_the_rescan_and_its_own_batch(
        self, qtbot, page: AttendancePage, project_session, template, batch, tmp_path,
        confirmed,
    ):
        database = project_session.database
        original = scan_id_of(database, batch, "SYN_000001.png")
        scan_lifecycle.reject_scan(
            database, original, reviewer=OPERATOR, reason=RejectionReason.FOLDED,
            declared_candidate_id="170501",
        )
        # Another day, another scanner: two roll positions left blank.
        later = read_batch(
            project_session, template, tmp_path / "scanner_b", [("SCN_000913.png", "1705")]
        )
        rescan = scan_id_of(database, later, "SCN_000913.png")
        scan_lifecycle.confirm_replacement(database, original, rescan, reviewer=OPERATOR)
        batch_a_rows = [event.event_id for event in ledger(database, batch_id=batch)]
        others_before = {
            scan: len(ledger(database, scan_id=scan))
            for scan in batch_store.scan_ids_by_path(database, batch).values()
        }

        # From batch A's Attendance: the rescan's entry, its script, the inspector.
        with qtbot.waitSignal(page.reconciled, timeout=TIMEOUT_MS):
            assert page.reconcile()
        page.status_filter.setCurrentIndex(0)
        row = next(
            index for index, entry in enumerate(page.state.entries)
            if any(view.script.scan_id == rescan for view in entry.scripts)
        )
        page.table.selectRow(row)
        page.scripts_list.setCurrentRow(next(
            index for index in range(page.scripts_list.count())
            if page.scripts_list.item(index).data(Qt.ItemDataRole.UserRole) == rescan
        ))
        inspect(qtbot, page)
        assert page.inspector.scan_id == rescan
        assert page.inspector.editor(FieldKind.IDENTIFIER).text() == "1705??"
        correct_id(qtbot, page, "170501")
        assert confirmed == [], "the blank positions were in dispute; nothing overridden"

        # Stored against the rescan, in batch B - where its ledger is.
        corrections = ledger(database, scan_id=rescan, action="corrected")
        assert corrections and {event.batch_id for event in corrections} == {later}
        assert {event.reviewer for event in corrections} == {OPERATOR}
        with database.session() as session:
            filed = session.scalars(
                sql_select(ReviewConflict.batch_id).where(ReviewConflict.scan_id == rescan)
            ).all()
        assert set(filed) == {later}
        effective = review_store.effective_identifiers(database, later)[rescan]
        assert effective.value == "170501" and effective.source is ValueSource.HUMAN
        # Nothing written in batch A, nor to the original or any other scan.
        assert [event.event_id for event in ledger(database, batch_id=batch)] == batch_a_rows
        assert ledger(database, batch_id=batch, scan_id=rescan) == []
        assert rescan not in review_store.effective_identifiers(database, batch)
        assert {
            scan: len(ledger(database, scan_id=scan)) for scan in others_before
        } == others_before
        assert review_store.effective_identifiers(database, batch)[original].value == "170501"
        # And Attendance agrees: 170501 is matched by the rescan alone.
        entry = next(
            item for item in reconciliation_store.list_entries(
                database, page.state.roster.roster_id, batch
            ) if item.candidate_id == "170501"
        )
        assert entry.status is ReconciliationStatus.MATCHED
        assert [view.script.scan_id for view in entry.scripts] == [rescan]

        # Close and reopen: still the rescan's, still batch B's.
        root, roster = project_session.root, page.state.roster.roster_id
        page.close()
        project_session.close()
        with open_project(root) as reopened:
            assert review_store.effective_identifiers(reopened.database, later)[rescan].value == (
                "170501"
            )
            assert rescan not in review_store.effective_identifiers(reopened.database, batch)
            assert {
                event.batch_id
                for event in ledger(reopened.database, scan_id=rescan, action="corrected")
            } == {later}
            reconciliation_store.reconcile_batch(reopened.database, roster, batch)
            again = next(
                item for item in reconciliation_store.list_entries(
                    reopened.database, roster, batch
                ) if item.candidate_id == "170501"
            )
            assert [view.script.scan_id for view in again.scripts] == [rescan]


def scan_id_of(database, batch_id: str, name: str) -> int:
    return next(
        scan_id
        for path, scan_id in batch_store.scan_ids_by_path(database, batch_id).items()
        if path.name == name
    )


class TestFindingThings:
    def test_a_chip_filters_the_table_and_a_second_click_clears_it(
        self, page: AttendancePage
    ):
        page._chips["missing"].click()
        assert {entry.candidate_id for entry in page.state.entries} == {"170503", "170505"}
        assert page._chips["missing"].isChecked() is True
        page._chips["missing"].click()
        assert page.status_filter.currentText() == "Exceptions only"
        assert page._chips["missing"].isChecked() is False

    def test_search_finds_a_recognised_id(self, qtbot, page: AttendancePage, confirmed):
        page.status_filter.setCurrentIndex(0)
        page.search_box.setText("170504")
        page.refresh_table()
        assert [entry.candidate_id for entry in page.state.entries] == ["170504"]
        select(page, "170504")
        inspect(qtbot, page)
        correct_id(qtbot, page, "170503")
        # What the machine read still finds the script, under its new owner.
        page.search_box.setText("")
        page.refresh_table()
        page.status_filter.setCurrentIndex(0)
        page.search_box.setText("170504")
        page.refresh_table()
        found = {entry.candidate_id for entry in page.state.entries}
        assert found == {"170503", "170504"}


class TestSmallScreens:
    @pytest.mark.parametrize("size", [(1920, 1080), (1600, 900), (1366, 768)])
    def test_every_control_needed_to_finish_a_correction_is_reachable(
        self, qtbot, page: AttendancePage, size
    ):
        width, height = size
        # The page gets what the window leaves after its title bar and ribbon.
        page.resize(width - 40, height - 180)
        page.show()
        qtbot.waitExposed(page)
        select(page, "170504")
        inspect(qtbot, page)
        assert page.minimumSizeHint().height() <= height - 180
        for widget in (
            page.inspect_button,
            page.inspector.apply_button(FieldKind.IDENTIFIER),
            page.inspector.editor(FieldKind.IDENTIFIER),
            page.dismiss_button,
            page.attendance_button,
        ):
            page.detail_scroll.ensureWidgetVisible(widget)
            qtbot.wait(20)
            top_left = widget.mapTo(page.detail_scroll.viewport(), widget.rect().topLeft())
            viewport = page.detail_scroll.viewport().rect()
            assert viewport.contains(top_left), (size, widget.objectName())
        assert page.table.isVisible()
        assert page.table.height() > 100, "the exception table stays the main area"


class TestSets:
    @pytest.fixture
    def two_sets(self, qtbot, project_session, template, batch, tmp_path):
        database = project_session.database
        # The sets are coded "A" and "B" because the rendered sheets carry set
        # code A: a set reconciles only the scripts whose set code is its own,
        # so these four sheets belong to the first set and none to the second.
        ten = project_sets.add_set(database, "A", "Assistant Engineer (Electrical)")
        eleven = project_sets.add_set(database, "B", "Assistant Engineer (Civil)")
        attendance = _page(qtbot, project_session, template, batch)
        first = tmp_path / "set10.csv"
        first.write_text(ROSTER, encoding="utf-8")
        second = tmp_path / "set11.csv"
        second.write_text("Roll No.,Name,Total\n170504,OTHER PERSON,40\n", encoding="utf-8")
        for exam_set, path in ((ten, first), (eleven, second)):
            attendance.select_set(exam_set.set_id)
            with qtbot.waitSignal(attendance.reconciled, timeout=TIMEOUT_MS):
                attendance.commit_roster(read_roster(path), source_path=path)
        yield attendance, ten, eleven
        attendance.close()

    def test_a_correction_in_one_set_does_not_touch_the_other(
        self, qtbot, monkeypatch, two_sets
    ):
        page, ten, eleven = two_sets
        monkeypatch.setattr(page.inspector, "confirm_override", lambda *_a: True)
        database = page.database
        roster_11 = reconciliation_store.active_roster(database, eleven.set_id)
        before = reconciliation_store.stored_counts(
            database, roster_11.roster_id, page.state.batch_id
        )
        page.select_set(ten.set_id)
        page.refresh_table()
        select(page, "170504")
        inspect(qtbot, page)
        correct_id(qtbot, page, "170503")

        after = reconciliation_store.stored_counts(
            database, roster_11.roster_id, page.state.batch_id
        )
        assert after == before, "set 11's reconciliation was not recomputed or altered"
        assert reconciliation_store.active_roster(database, eleven.set_id) == roster_11

    def test_switching_sets_clears_the_inspector_and_the_rows(self, qtbot, two_sets):
        page, ten, eleven = two_sets
        page.select_set(ten.set_id)
        page.refresh_table()
        select(page, "170504")
        inspect(qtbot, page)
        page.set_table.selectRow(1)
        assert page.selected_set().set_id == eleven.set_id
        assert page.inspector.scan_id is None
        page.status_filter.setCurrentIndex(0)
        names = {entry.display_name for entry in page.state.entries}
        assert "OTHER PERSON" in names
        assert "NADIA D" not in names


# ----------------------------------------------------------------------
# Next / previous unresolved, and the remembered divider
# ----------------------------------------------------------------------
def _activate(widget) -> None:
    """Give a real key press somewhere to land, or skip on a headless plugin."""
    widget.show()
    widget.activateWindow()
    widget.raise_()
    QApplication.processEvents()
    if not widget.isActiveWindow():
        pytest.skip("this Qt platform plugin never activates a window")


class TestAttendanceNavigation:
    def outstanding(self, page: AttendancePage) -> list[str]:
        return [entry.candidate_id for entry in page.state.entries if entry.needs_attention]

    def test_next_walks_the_rows_needing_review_in_order(self, page: AttendancePage):
        wanted = self.outstanding(page)
        assert len(wanted) == 4
        page.table.clearSelection()
        page.table.setCurrentCell(-1, -1)
        seen = []
        for _ in wanted:
            assert page.select_next_unresolved() is True
            seen.append(page._selected_entry().candidate_id)
        assert seen == wanted

    def test_wrapping_is_announced_not_silent(self, page: AttendancePage):
        wanted = self.outstanding(page)
        select(page, wanted[-1])
        assert page.select_next_unresolved() is True
        assert page._selected_entry().candidate_id == wanted[0]
        assert "continued from the top" in page.navigation_note.text()
        assert page.navigation_note.isVisibleTo(page)
        # An ordinary step clears the note.
        assert page.select_next_unresolved() is True
        assert page.navigation_note.text() == ""

    def test_previous_from_the_first_wraps_to_the_last(self, page: AttendancePage):
        wanted = self.outstanding(page)
        select(page, wanted[0])
        assert page.select_previous_unresolved() is True
        assert page._selected_entry().candidate_id == wanted[-1]
        assert "continued from the end" in page.navigation_note.text()

    def test_it_stays_within_the_current_filter(self, page: AttendancePage):
        page._chips["missing"].click()
        visited = set()
        for _ in range(6):
            page.select_next_unresolved()
            visited.add(page._selected_entry().candidate_id)
        assert visited == {"170503", "170505"}

    def test_a_row_already_dealt_with_is_passed_over(self, qtbot, page: AttendancePage):
        select(page, "170505")
        page.reason_combo.setCurrentIndex(page.reason_combo.findData("script_missing"))
        with qtbot.waitSignal(page.resolution_recorded, timeout=TIMEOUT_MS):
            assert page.toggle_dismissed() is True
        page.resolution_filter.setCurrentIndex(0)
        page.status_filter.setCurrentIndex(0)
        visited = set()
        for _ in range(8):
            page.select_next_unresolved()
            visited.add(page._selected_entry().candidate_id)
        assert "170505" not in visited

    def test_nothing_left_is_said_and_the_selection_stays(self, page: AttendancePage):
        page.status_filter.setCurrentIndex(page.status_filter.findText("Matched"))
        select(page, "170501")
        assert page.select_next_unresolved() is False
        assert page._selected_entry().candidate_id == "170501"
        assert "Nothing in this view" in page.navigation_note.text()

    def test_the_buttons_name_their_shortcuts(self, page: AttendancePage):
        assert "Ctrl+Down" in page.next_unresolved_button.toolTip()
        assert "Ctrl+Up" in page.previous_unresolved_button.toolTip()

    def test_ctrl_down_and_ctrl_up(self, page: AttendancePage):
        wanted = self.outstanding(page)
        select(page, wanted[0])
        _activate(page)
        page.table.setFocus()
        QTest.keyClick(page.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        assert page._selected_entry().candidate_id == wanted[1]
        QTest.keyClick(page.table, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
        assert page._selected_entry().candidate_id == wanted[0]


class TestTheDividerIsRemembered:
    def test_the_config_clamps_rather_than_rejects(self):
        assert AppConfig().attendance_split_ratio is None
        assert AppConfig().with_attendance_split_ratio(0.5).attendance_split_ratio == 0.5
        assert AppConfig().with_attendance_split_ratio(0.99).attendance_split_ratio == (
            MAX_SPLIT_RATIO
        )
        assert AppConfig().with_attendance_split_ratio(0.01).attendance_split_ratio == (
            MIN_SPLIT_RATIO
        )

    def test_an_older_config_file_still_loads(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"config_version": 1, "reviewer_name": "X"}), "utf-8")
        loaded = load_app_config(path, strict=True)
        assert loaded.reviewer_name == "X"
        assert loaded.attendance_split_ratio is None

    def test_the_default_applies_when_nothing_is_saved(self, qtbot, page: AttendancePage):
        page.resize(1400, 700)
        page.show()
        qtbot.waitExposed(page)
        assert page.split_ratio() == pytest.approx(DEFAULT_SPLIT_RATIO, abs=0.03)

    def test_an_unsuitable_ratio_leaves_the_detail_pane_its_minimum(
        self, qtbot, page: AttendancePage
    ):
        page.set_split_ratio(5.0)
        page.resize(900, 700)
        page.show()
        qtbot.waitExposed(page)
        right = page.work_splitter.sizes()[1]
        assert right >= page.detail_scroll.minimumWidth() - 2

    def test_moving_the_divider_is_saved_and_restored_by_the_window(
        self, qtbot, tmp_path
    ):
        config_path = tmp_path / "config.json"
        window = MainWindow(AppConfig(), config_path=config_path)
        qtbot.addWidget(window)
        try:
            window.resize(1500, 900)
            window.show()
            window.show_page("attendance")
            attendance = window._attendance_page()
            qtbot.waitExposed(attendance)
            total = sum(attendance.work_splitter.sizes())
            attendance.work_splitter.setSizes([int(total * 0.45), total - int(total * 0.45)])
            attendance.work_splitter.splitterMoved.emit(int(total * 0.45), 1)
            with qtbot.waitSignal(attendance.split_ratio_changed, timeout=5_000):
                pass
            qtbot.waitUntil(lambda: config_path.exists(), timeout=5_000)
        finally:
            window.close()

        saved = load_app_config(config_path, strict=True).attendance_split_ratio
        assert saved == pytest.approx(0.45, abs=0.02)

        reopened = MainWindow(load_app_config(config_path), config_path=config_path)
        qtbot.addWidget(reopened)
        try:
            reopened.resize(1500, 900)
            reopened.show()
            reopened.show_page("attendance")
            attendance = reopened._attendance_page()
            qtbot.waitExposed(attendance)
            qtbot.waitUntil(lambda: attendance.split_ratio() is not None, timeout=5_000)
            assert attendance.split_ratio() == pytest.approx(0.45, abs=0.03)
        finally:
            reopened.close()


class TestTheStudentIdBoxIsReadyAtOnce:
    def test_selecting_absent_but_script_found_opens_the_scan_and_offers_an_id(
        self, qtbot, page: AttendancePage
    ):
        with qtbot.waitSignal(page.inspector.loaded, timeout=TIMEOUT_MS):
            select(page, "170504")
        box = page.inspector.editor(FieldKind.IDENTIFIER)
        assert page.inspector.scan_id is not None
        assert box.isEnabled()
        # 170503 and 170505 are equally close, so no ID is guessed.
        assert box.text() == "170504"
        page.inspector.offer_value(FieldKind.IDENTIFIER, "170503", focus=False)
        assert box.text() == "170503"
        assert page.inspector.apply_button(FieldKind.IDENTIFIER).isEnabled()
        # Offered, not stored.
        assert page.inspector.effective_value(FieldKind.IDENTIFIER) == "170504"
        assert status_of(page, "170504") is ReconciliationStatus.ABSENT_WITH_SCRIPT

    def test_a_matched_row_does_not_open_the_scan(self, page: AttendancePage):
        page.status_filter.setCurrentIndex(0)  # Everything
        select(page, "170501")
        assert page.inspector.scan_id is None


class TestChangedByOperatorFilter:
    def test_a_corrected_script_is_listed(self, qtbot, page: AttendancePage, confirmed):
        index = page.status_filter.findText("Changed by operator")
        assert index >= 0
        page.status_filter.setCurrentIndex(index)
        assert page.state.entries == []
        page.status_filter.setCurrentIndex(1)
        select(page, "170504")
        inspect(qtbot, page)
        correct_id(qtbot, page, "170503")
        page.status_filter.setCurrentIndex(index)
        assert [e.candidate_id for e in page.state.entries] == ["170503"]


class TestEnlargingTheScan:
    def test_double_click_toggles_panel_size(self, qtbot, page: AttendancePage):
        from omr_scanner.gui.review.inspector import SMALL_VIEW_HEIGHT

        page.resize(1400, 900)
        page.show()
        with qtbot.waitSignal(page.inspector.loaded, timeout=TIMEOUT_MS):
            select(page, "170504")
        viewport = page.inspector.original_view.viewport()
        QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton)
        assert page.inspector.enlarged is True
        assert page.inspector.view_tabs.minimumHeight() >= SMALL_VIEW_HEIGHT
        assert page.inspector.view_tabs.minimumHeight() >= (
            page.detail_scroll.viewport().height() - 8
        )
        QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton)
        assert page.inspector.enlarged is False
        assert page.inspector.view_tabs.minimumHeight() == SMALL_VIEW_HEIGHT


class TestExpellingFromAttendance:
    def test_expel_records_the_candidate_and_shows_expelled(
        self, qtbot, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "confirm_expel", lambda *_a: True)
        select(page, "170504")
        assert page.expel_button.isVisible() or page.expel_button.isEnabled()
        with qtbot.waitSignal(page.reconciled, timeout=TIMEOUT_MS):
            assert page.expel_selected_candidate() is True
        assert "170504" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )
        page.status_filter.setCurrentIndex(0)
        statuses = {
            page.table.item(r, 1).text(): page.table.item(r, 0).text()
            for r in range(page.table.rowCount())
        }
        assert statuses["170504"] == "✖ Expelled"

    def test_an_unread_id_is_asked_for(self, qtbot, page: AttendancePage, monkeypatch):
        from omr_scanner.services import scan_lifecycle

        asked: list[str] = []
        monkeypatch.setattr(page, "confirm_expel", lambda *_a: True)
        monkeypatch.setattr(
            page, "ask_expelled_id", lambda sheet: asked.append(sheet) or "170505"
        )
        unread = next(
            e.candidate_id for e in page.state.entries
            if e.status is ReconciliationStatus.UNRESOLVED_CANDIDATE_ID
        )
        select(page, unread)
        with qtbot.waitSignal(page.reconciled, timeout=TIMEOUT_MS):
            assert page.expel_selected_candidate() is True
        assert asked
        assert "170505" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )


class TestMarkExpelledInView:
    """The expel command in view, and an *Expelled* count beside *Rejected*.

    Reported 2026-12-12: the expel option could not be found, and the number
    of expelled students was not shown. The chip counts students, not sheets.
    """

    def test_the_button_is_under_the_table_and_expels_the_selection(
        self, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        button = page.mark_expelled_button
        assert button.text() == "Mark Expelled..."
        assert button.isEnabled()
        button.click()
        assert "170504" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )

    def test_with_nothing_selected_it_asks_for_a_student_id(
        self, page: AttendancePage, monkeypatch
    ):
        """A matched candidate is not listed under *Exceptions only*."""
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        monkeypatch.setattr(page, "ask_candidate_to_expel", lambda: "170504")
        page.status_filter.setCurrentIndex(1)  # Exceptions only
        page.table.clearSelection()
        page.table.setCurrentCell(-1, -1)
        page._update_enabled()
        assert page.mark_expelled_button.isEnabled()
        page.mark_expelled_button.click()
        assert "170504" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )

    def test_an_unknown_student_id_is_refused(self, page: AttendancePage, monkeypatch):
        from PySide6.QtWidgets import QMessageBox

        from omr_scanner.services import scan_lifecycle

        warned: list[object] = []
        monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: warned.append(a))
        monkeypatch.setattr(page, "ask_candidate_to_expel", lambda: "999999")
        page.table.clearSelection()
        page.table.setCurrentCell(-1, -1)
        assert page.mark_expelled_by_id() is False
        assert warned
        assert not scan_lifecycle.expelled_candidates(page.database, page.state.batch_id)

    def test_cancelling_the_question_changes_nothing(
        self, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "ask_candidate_to_expel", lambda: None)
        page.table.clearSelection()
        page.table.setCurrentCell(-1, -1)
        assert page.mark_expelled_by_id() is False
        assert not scan_lifecycle.expelled_candidates(page.database, page.state.batch_id)

    def test_the_expelled_chip_counts_students_beside_rejected(
        self, page: AttendancePage, monkeypatch
    ):
        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        keys = list(page._chips)
        assert keys.index("expelled") == keys.index("rejected") + 1
        assert page._chips["expelled"].text().endswith("  0")
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        assert page.mark_candidate_expelled() is True
        assert page._chips["expelled"].text() == "Expelled  1"
        assert page._chips["rejected"].text() == "Rejected  1"  # the cancelled sheet

    def test_the_chip_lists_only_expelled_candidates(
        self, page: AttendancePage, monkeypatch
    ):
        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        assert page.mark_candidate_expelled() is True
        page.filter_by_chip("expelled")
        assert [e.candidate_id for e in page.state.entries] == ["170504"]
        assert page._chips["expelled"].isChecked()

    def test_the_show_dropdown_offers_expelled_candidates_and_search_narrows_it(
        self, page: AttendancePage, monkeypatch
    ):
        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        assert page.mark_candidate_expelled() is True
        index = page.status_filter.findText("Expelled candidates")
        assert index >= 0
        page.status_filter.setCurrentIndex(index)
        assert [e.candidate_id for e in page.state.entries] == ["170504"]
        page.search_box.setText("170504")
        page._search_now()
        assert [e.candidate_id for e in page.state.entries] == ["170504"]
        page.search_box.setText("170501")
        page._search_now()
        assert page.state.entries == []


class TestCandidateWasExpelledButton:
    def test_confirm_cancels_the_script_and_records_it(
        self, qtbot, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.domain.scan_lifecycle import LifecycleState
        from omr_scanner.services import scan_lifecycle

        asked: list[tuple] = []
        monkeypatch.setattr(
            page, "confirm_candidate_expelled", lambda *a: asked.append(a) or True
        )
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        scan_id = next(e for e in page.state.entries if e.candidate_id == "170504").scripts[
            0
        ].script.scan_id
        assert page.expelled_button.isEnabled()
        assert page.mark_candidate_expelled() is True
        assert asked and asked[0][0] == "170504" and asked[0][2] == 1
        assert scan_lifecycle.state_of(page.database, scan_id) is LifecycleState.EXCLUDED
        assert "170504" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )
        statuses = {
            page.table.item(r, 1).text(): page.table.item(r, 0).text()
            for r in range(page.table.rowCount())
        }
        assert statuses["170504"] == "✖ Expelled"

    def test_cancel_changes_nothing(self, page: AttendancePage, monkeypatch):
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: False)
        select(page, "170504")
        assert page.mark_candidate_expelled() is False
        assert not scan_lifecycle.expelled_candidates(page.database, page.state.batch_id)

    def test_a_script_rejected_for_a_rescan_is_taken_back_and_cancelled(
        self, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.domain.scan_lifecycle import LifecycleState, RejectionReason
        from omr_scanner.services import scan_lifecycle

        entry = next(e for e in page.state.all_entries or page.state.entries
                     if e.candidate_id == "170504")
        scan_id = entry.scripts[0].script.scan_id
        scan_lifecycle.reject_scan(
            page.database, scan_id, reviewer="Dr. A. Rahman",
            reason=RejectionReason.POOR_QUALITY,
        )
        page.refresh_table()
        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        page.status_filter.setCurrentIndex(0)
        select(page, "170504")
        assert page.mark_candidate_expelled() is True
        assert scan_lifecycle.state_of(page.database, scan_id) is LifecycleState.EXCLUDED
        assert "170504" in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )

    def test_a_candidate_without_a_script_can_be_expelled(
        self, page: AttendancePage, monkeypatch
    ):
        from omr_scanner.services import scan_lifecycle

        monkeypatch.setattr(page, "confirm_candidate_expelled", lambda *_a: True)
        page.status_filter.setCurrentIndex(0)
        missing = next(
            e.candidate_id for e in page.state.entries
            if e.is_registered and not e.scripts
        )
        select(page, missing)
        assert page.mark_candidate_expelled() is True
        assert missing in scan_lifecycle.expelled_candidates(
            page.database, page.state.batch_id
        )

    def test_several_changes_refresh_once(self, page: AttendancePage, monkeypatch):
        from omr_scanner.domain.scan_lifecycle import RejectionReason
        from omr_scanner.services import reconciliation_store, scan_lifecycle

        calls: list[object] = []
        original = reconciliation_store.reconcile_batch
        monkeypatch.setattr(
            reconciliation_store,
            "reconcile_batch",
            lambda *a, **k: calls.append(a) or original(*a, **k),
        )
        scans = [
            view.script.scan_id
            for entry in page.state.all_entries or page.state.entries
            for view in entry.scripts
        ][:2]
        with scan_lifecycle.one_refresh():
            for scan_id in scans:
                scan_lifecycle.exclude_scan(
                    page.database, scan_id, reviewer=OPERATOR,
                    reason=RejectionReason.WRONG_DOCUMENT,
                )
            assert calls == []  # held back until the block ends
        assert len(calls) == 1  # one roster, one refresh
