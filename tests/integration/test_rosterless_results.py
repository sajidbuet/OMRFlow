"""Results with the candidate list ignored (roster mode ``none``).

Every effective sheet is marked on its own and listed in a generated
workbook per set - including unread and duplicate Roll Nos. - with no roster
imported at all.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import openpyxl
import pytest
from tests.conftest import build_answer_sheet_template

from omr_scanner.services import (
    batch_store,
    create_project,
    reconciliation_store,
    roster_mode,
    rosterless_results,
    scoring_store,
)
from omr_scanner.services.answer_key import plan_for, read_key
from omr_scanner.services.recognition_models import (
    AnswerView,
    FieldView,
    RecognitionOutcome,
    RegistrationStatus,
    ScanResult,
)

if TYPE_CHECKING:
    from pathlib import Path

OPERATOR = "Dr. Rahman"

# (roll as read, set code, correct answers)
SHEETS: tuple[tuple[str, str, int], ...] = (
    ("1001", "A", 5),
    ("1002", "A", 3),
    ("1003", "A", 5),
    ("1004", "B", 2),
    ("1004", "B", 4),  # a duplicate Roll No.: both kept
    ("10?5", "B", 1),  # an unread Roll No.: still marked
    ("1006", "", 2),  # no set read: listed, not marked
)


def register(database, tmp_path: Path, numbers) -> str:
    from omr_scanner.database.models import BatchScan, ScanBatch

    numbers = list(numbers)
    now = datetime.now(UTC)
    batch_id = batch_store.new_batch_id()
    with database.session() as session:
        session.add(
            ScanBatch(
                batch_id=batch_id, created_at=now, updated_at=now,
                source_folder=str(tmp_path), status="completed", total_scans=len(SHEETS),
            )
        )
        session.flush()
        for index, (roll, code, correct) in enumerate(SHEETS):
            name = f"sheet_{index:03d}.png"
            result = ScanResult(
                source_path=tmp_path / name,
                outcome=RecognitionOutcome.COMPLETE,
                registration=RegistrationStatus.REGISTERED,
                fields=(
                    FieldView(
                        zone_id="roll_number", label="Roll", field_type="numeric",
                        value=roll, status="complete", needs_review=False, characters=(),
                    ),
                    FieldView(
                        zone_id="set_code", label="Set", field_type="set_code",
                        value=code, status="complete", needs_review=False, characters=(),
                    ),
                ),
                answers=tuple(
                    AnswerView(
                        number=number, zone_id="q",
                        value="A" if position < correct else "B",
                        status="resolved", needs_review=False,
                        top_fill=0.9, margin=0.4, confidence=0.9,
                    )
                    for position, number in enumerate(numbers)
                ),
                identifier_zone_id="roll_number", set_code_zone_id="set_code",
            )
            session.add(
                BatchScan(
                    batch_id=batch_id, batch_index=index, source_path=str(tmp_path / name),
                    filename=name, status="completed", identifier_value=roll,
                    set_code_value=code, result_json=json.dumps(result.to_dict()),
                )
            )
    return batch_id


@pytest.fixture
def exam(workspace: Path, tmp_path: Path):
    session = create_project(workspace, "Rosterless", exam_name="Quiz 1")
    try:
        template = build_answer_sheet_template()
        plan = plan_for(template)
        roster_mode.set_roster_mode(session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR)
        batch_id = register(session.database, tmp_path, plan.numbers)
        for code in ("A", "B"):
            key = scoring_store.save_key(
                session.database, read_key("A" * plan.question_count, plan, code).to_key()
            )
            scoring_store.verify_key(session.database, key.key_id, verified_by=OPERATOR)
        yield session, template, batch_id
    finally:
        if not session.is_closed:
            session.close()


def test_mode_is_stored_and_audited(exam) -> None:
    session, _template, _batch = exam
    assert roster_mode.roster_mode(session.database) is roster_mode.RosterMode.NONE
    assert roster_mode.is_ignored(session.database)
    assert not roster_mode.set_roster_mode(
        session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR
    )


def test_every_sheet_is_marked_without_a_roster(exam) -> None:
    session, template, batch_id = exam
    assert reconciliation_store.list_rosters(session.database) == ()
    marked = rosterless_results.compute(session.database, batch_id, template)
    assert len(marked.sheets) == len(SHEETS)
    assert marked.set_codes() == ("A", "B", rosterless_results.UNKNOWN_SET_CODE)
    by_set = {code: marked.of_set(code) for code in marked.set_codes()}
    assert [item.roll for item in by_set["A"]] == ["1001", "1002", "1003"]
    assert all(item.score is not None for item in by_set["A"])
    rolls_b = [item.roll for item in by_set["B"]]
    assert rolls_b[:2] == ["1004", "1004"]
    assert rolls_b[2].startswith(rosterless_results.UNREAD_ROLL_PREFIX)
    assert all(item.score is not None for item in by_set["B"])
    assert "Duplicate Roll No." in by_set["B"][0].remarks
    assert "not read" in by_set["B"][2].remarks
    (unknown,) = by_set[rosterless_results.UNKNOWN_SET_CODE]
    assert unknown.score is None and unknown.reason


def test_workbooks_list_every_sheet_with_rank_formulas(exam, tmp_path: Path) -> None:
    session, template, batch_id = exam
    outcomes = rosterless_results.generate(
        session.database, batch_id, template, project_name="Rosterless",
        exam_name="Quiz 1", output_dir=tmp_path / "exports", computed_by=OPERATOR,
    )
    assert [item.set_code for item in outcomes] == ["A", "B", "Unknown"]
    assert all(item.ok for item in outcomes)
    workbook = openpyxl.load_workbook(outcomes[1].output_path)
    try:
        sheet = workbook[rosterless_results.RESULT_SHEET_NAME]
        assert [cell.value for cell in sheet[4]][:6] == list(rosterless_results.HEADERS)
        rolls = [sheet.cell(row=row, column=2).value for row in range(5, 8)]
        assert rolls[:2] == ["1004", "1004"]
        assert str(sheet.cell(row=5, column=4).value).startswith("=IF(")
        assert "meritwise" in workbook.sheetnames
        assert "Answer Key" in workbook.sheetnames
        merit = workbook["meritwise"]
        marks = [merit.cell(row=row, column=3).value for row in range(5, 8)]
        assert marks == sorted(marks, reverse=True)
    finally:
        workbook.close()


# ----------------------------------------------------------------------
# A common candidate list for every set
# ----------------------------------------------------------------------
COMMON_ROLLS = ("1001", "1002", "1003", "1004", "1006", "1099")
"""1099 is absent; 1004 has two scripts (a duplicate to settle); 10?5 is unread."""


def write_common_list(path: Path) -> Path:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Attendance"
    sheet.cell(row=1, column=1, value="Common attendance")
    for column, text in enumerate(("Sl.No.", "Roll No.", "Name", "Total", "Merit"), start=1):
        sheet.cell(row=3, column=column, value=text)
    for offset, roll in enumerate(COMMON_ROLLS):
        row = 4 + offset
        sheet.cell(row=row, column=1, value=offset + 1)
        sheet.cell(row=row, column=2, value=roll)
        sheet.cell(row=row, column=3, value=f"CANDIDATE {roll}")
        if roll == "1099":
            sheet.cell(row=row, column=4, value="ABSENT")
    workbook.save(path)
    workbook.close()
    return path


@pytest.fixture
def common_exam(workspace: Path, tmp_path: Path):
    from omr_scanner.services import candidate_import, project_sets, set_attendance

    session = create_project(workspace, "Common", exam_name="Quiz 2")
    try:
        template = build_answer_sheet_template()
        plan = plan_for(template)
        for code in ("A", "B"):
            project_sets.add_set(session.database, code, f"Set {code}")
        roster_mode.set_roster_mode(
            session.database, roster_mode.RosterMode.COMMON, set_by=OPERATOR
        )
        path = write_common_list(tmp_path / "common.xlsx")
        assignment = set_attendance.assign_common_attendance(
            session.database, path, candidate_import.read_roster(path), imported_by=OPERATOR
        )
        batch_id = register(session.database, tmp_path, plan.numbers)
        for code in ("A", "B"):
            key = scoring_store.save_key(
                session.database, read_key("A" * plan.question_count, plan, code).to_key()
            )
            scoring_store.verify_key(session.database, key.key_id, verified_by=OPERATOR)
        reconciliation_store.reconcile_batch(session.database, assignment.roster_id, batch_id)
        scoring_store.score_batch(
            session.database, assignment.roster_id, batch_id, template, computed_by=OPERATOR
        )
        yield session, template, batch_id, assignment
    finally:
        if not session.is_closed:
            session.close()


def test_common_list_is_the_only_scoring_roster(common_exam) -> None:
    session, _template, _batch, assignment = common_exam
    assert assignment.template_adopted, assignment.template_blocker
    assert scoring_store.scoring_rosters(session.database) == (assignment.roster_id,)


def test_combined_result_lists_every_set_with_its_own_mark(common_exam, tmp_path: Path) -> None:
    from omr_scanner.reporting.excel import write_set_column  # noqa: F401 - API exists
    from omr_scanner.services import report_store

    session, template, batch_id, assignment = common_exam
    outcome = report_store.generate_xlsx(
        session.database, assignment.roster_id, batch_id, template,
        roster_mode.COMMON_SET_CODE, project_name="Common",
        output_dir=tmp_path / "exports", computed_by=OPERATOR, final=False,
    )
    assert outcome.ok, outcome.warnings
    assert not any("scored against Set" in text for text in outcome.warnings)
    workbook = openpyxl.load_workbook(outcome.output_path)
    try:
        sheet = workbook["Attendance"]
        headers = [cell.value for cell in sheet[3]]
        assert headers[5] == "Set"
        rows = {
            sheet.cell(row=row, column=2).value: (
                sheet.cell(row=row, column=4).value, sheet.cell(row=row, column=6).value
            )
            for row in range(4, 4 + len(COMMON_ROLLS))
        }
        assert rows["1001"][1] == "A" and isinstance(rows["1001"][0], (int, float))
        assert rows["1002"][1] == "A"
        assert rows["1099"] == ("ABSENT", None)
        assert "Answer Key - Set A" in workbook.sheetnames
        assert "Answer Key - Set B" in workbook.sheetnames
        assert "Question Stats - Set A" in workbook.sheetnames
    finally:
        workbook.close()


def _scan_id(session, batch_id: str, index: int) -> int:
    from sqlalchemy import select

    from omr_scanner.database.models import BatchScan

    with session.database.session() as db:
        return int(
            db.scalar(
                select(BatchScan.scan_id)
                .where(BatchScan.batch_id == batch_id)
                .where(BatchScan.batch_index == index)
            )
        )


def test_an_expelled_candidate_is_shown_expelled_not_absent(
    common_exam, tmp_path: Path
) -> None:
    from omr_scanner.domain.scan_lifecycle import RejectionReason
    from omr_scanner.services import report_store, scan_lifecycle

    session, template, batch_id, assignment = common_exam
    scan_lifecycle.exclude_scan(
        session.database, _scan_id(session, batch_id, 1),  # Roll 1002
        reviewer=OPERATOR, reason=RejectionReason.EXPELLED,
    )
    assert scan_lifecycle.expelled_candidates(session.database, batch_id) == {"1002"}
    scoring_store.score_batch(
        session.database, assignment.roster_id, batch_id, template, computed_by=OPERATOR
    )
    readiness = report_store.check_readiness(
        session.database, assignment.roster_id, batch_id, template,
        roster_mode.COMMON_SET_CODE, for_final_export=False,
    )
    assert not [issue for issue in readiness.issues if issue.roll == "1002"]

    outcome = report_store.generate_xlsx(
        session.database, assignment.roster_id, batch_id, template,
        roster_mode.COMMON_SET_CODE, project_name="Common",
        output_dir=tmp_path / "exports", computed_by=OPERATOR, final=False,
    )
    assert outcome.ok, outcome.warnings
    workbook = openpyxl.load_workbook(outcome.output_path)
    try:
        sheet = workbook["Attendance"]
        marks = {
            sheet.cell(row=row, column=2).value: sheet.cell(row=row, column=4).value
            for row in range(4, 4 + len(COMMON_ROLLS))
        }
        assert marks["1002"] == "EXPELLED"
        assert marks["1099"] == "ABSENT"
    finally:
        workbook.close()


def test_expelling_needs_an_identity_when_the_roll_was_not_read(qtbot) -> None:
    from omr_scanner.domain.scan_lifecycle import RejectionReason
    from omr_scanner.gui.review.rescan import RejectScanDialog

    dialog = RejectScanDialog("sheet.png", "10?5", "B", ("A", "B"))
    qtbot.addWidget(dialog)
    dialog.reason_combo.setCurrentIndex(
        dialog.reason_combo.findData(RejectionReason.EXPELLED.value)
    )
    assert dialog.expels and "Expel" in dialog.reject_button.text()
    dialog._accept_if_valid()
    assert dialog.result() == 0 and "Student ID" in dialog.problem_label.text()
    dialog.identity_edit.setText("1005")
    dialog._accept_if_valid()
    assert dialog.result() == 1
    assert dialog.values()[2] == "1005"


def test_every_set_combined_into_one_merit_list(exam, tmp_path: Path) -> None:
    from omr_scanner.domain.scan_lifecycle import RejectionReason
    from omr_scanner.services import scan_lifecycle

    session, template, batch_id = exam
    scan_lifecycle.exclude_scan(
        session.database, _scan_id(session, batch_id, 1),  # Roll 1002, Set A
        reviewer=OPERATOR, reason=RejectionReason.EXPELLED,
    )
    (outcome,) = rosterless_results.generate(
        session.database, batch_id, template, project_name="Rosterless",
        exam_name="Quiz 1", output_dir=tmp_path / "exports", computed_by=OPERATOR,
        combine_sets=True,
    )
    assert outcome.ok and outcome.set_code == rosterless_results.COMBINED_CODE
    workbook = openpyxl.load_workbook(outcome.output_path)
    try:
        sheet = workbook[rosterless_results.RESULT_SHEET_NAME]
        assert [cell.value for cell in sheet[4]][:7] == list(rosterless_results.COMBINED_HEADERS)
        rows = {
            sheet.cell(row=row, column=2).value: (
                sheet.cell(row=row, column=3).value, sheet.cell(row=row, column=4).value
            )
            for row in range(5, 5 + len(SHEETS))
        }
        assert rows["1002"] == ("A", rosterless_results.EXPELLED_TEXT)
        assert rows["1001"][0] == "A" and rows["1004"][0] == "B"
        merit = workbook[rosterless_results.MERIT_SHEET_NAME]
        sets = {merit.cell(row=row, column=3).value for row in range(5, 10)}
        assert {"A", "B"} <= sets  # one merit list across the sets
        marks = [merit.cell(row=row, column=4).value for row in range(5, 10)]
        assert marks == sorted(marks, reverse=True)
        assert "1002" not in {merit.cell(row=row, column=2).value for row in range(5, 10)}
        assert "Answer Key - Set A" in workbook.sheetnames
        assert "Answer Key - Set B" in workbook.sheetnames
    finally:
        workbook.close()
