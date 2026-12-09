"""Borderline readings: found on request, queued only when an operator picks them.

0.1.1-alpha.3. Recognition is not changed; these tests check what is listed,
that nothing reaches the queue unasked, and that a queued item is resolved
like any other - a corrected answer reaching the effective answers.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import cv2
import pytest
from sqlalchemy import select
from tests.conftest import build_answer_sheet_template, marked_sheet_spec

from omr_scanner.database.models import AuditEvent
from omr_scanner.domain.review import ConflictType, ReasonCode
from omr_scanner.imaging.synthetic import render_sheet
from omr_scanner.services import batch_store, review_store
from omr_scanner.services.batch_processor import process_batch
from omr_scanner.services.borderline import (
    BorderlineKind,
    BorderlineSettings,
    find_borderline,
    items_in_result,
    queue_for_review,
)
from omr_scanner.services.recognition_service import recognise_scan

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.services import ProjectSession
    from omr_scanner.services.recognition_models import ScanResult

REVIEWER = "Borderline Tester"
MARKS = {
    "roll_number": dict(enumerate("204517")),
    "set_code": {0: "A"},
    "questions_0": dict.fromkeys(range(10), "B"),
    "questions_1": dict.fromkeys(range(10), "C"),
}


@pytest.fixture(scope="module")
def template():
    return build_answer_sheet_template()


@pytest.fixture(scope="module")
def sheet(tmp_path_factory: pytest.TempPathFactory, template) -> Path:
    path = tmp_path_factory.mktemp("borderline") / "sheet.png"
    cv2.imwrite(str(path), render_sheet(marked_sheet_spec(template, MARKS)).image)
    return path


@pytest.fixture(scope="module")
def result(sheet: Path, template):
    return recognise_scan(sheet, template)


def _with_answer(result: ScanResult, number: int, **changes: object) -> ScanResult:
    answers = tuple(
        dataclasses.replace(answer, **changes) if answer.number == number else answer
        for answer in result.answers
    )
    return dataclasses.replace(result, answers=answers)


class TestWhatIsBorderline:
    def test_a_clean_sheet_has_nothing_borderline(self, result, template):
        assert items_in_result(result, template, BorderlineSettings()) == ()

    def test_a_mark_just_above_the_fill_threshold(self, result, template):
        rules = template.effective_recognition(template.zones[0])
        changed = _with_answer(
            result, 1, status="resolved", value="B",
            top_fill=rules.fill_ratio_threshold + 0.01, margin=0.5,
        )
        (item,) = items_in_result(changed, template, BorderlineSettings(margin=0.03))
        assert item.kind is BorderlineKind.ANSWER
        assert item.where == "Q1"
        assert "fill threshold" in item.reason

    def test_a_runner_up_nearly_dark_enough(self, result, template):
        rules = template.effective_recognition(template.zones[0])
        top = 0.9
        runner_up = rules.fill_ratio_threshold - 0.01
        changed = _with_answer(
            result, 2, status="resolved", value="B", top_fill=top, margin=top - runner_up
        )
        (item,) = items_in_result(changed, template, BorderlineSettings(margin=0.03))
        assert "next bubble" in item.reason

    def test_a_blank_just_below_the_blank_threshold(self, result, template):
        rules = template.effective_recognition(template.zones[0])
        changed = _with_answer(
            result, 3, status="blank", value="",
            top_fill=rules.blank_ratio_threshold - 0.01, margin=0.0,
        )
        (item,) = items_in_result(changed, template, BorderlineSettings(margin=0.03))
        assert "blank threshold" in item.reason
        assert items_in_result(changed, template, BorderlineSettings(margin=0.005)) == ()

    def test_kinds_can_be_left_out(self, result, template):
        rules = template.effective_recognition(template.zones[0])
        changed = _with_answer(
            result, 1, status="resolved", top_fill=rules.fill_ratio_threshold + 0.01,
            margin=0.5,
        )
        assert items_in_result(changed, template, BorderlineSettings(answers=False)) == ()

    @pytest.mark.parametrize(
        ("offset", "refined", "listed"),
        [(0.12, False, True), (0.09, False, False), (0.15, False, False), (0.12, True, False)],
    )
    def test_a_print_offset_just_below_re_registration(
        self, result, template, offset, refined, listed
    ):
        changed = dataclasses.replace(
            result, print_offset_pitch=offset, refined_to_print=refined
        )
        items = items_in_result(changed, template, BorderlineSettings())
        assert (BorderlineKind.PRINT_OFFSET in {item.kind for item in items}) is listed


@pytest.fixture
def batch(project_session: ProjectSession, template, sheet: Path):
    database = project_session.database
    batch_id = batch_store.create_batch(
        database, [sheet], identity=batch_store.BatchIdentity.of(template)
    )
    report = process_batch([sheet], template, workers=1)
    batch_store.record_results(database, batch_id, report.processed, template=template)
    batch_store.finalise_batch(database, batch_id)
    return batch_id


def _types(database, batch_id) -> list[ConflictType]:
    return [item.conflict_type for item in review_store.list_conflicts(database, batch_id)]


class TestQueueing:
    # The synthetic marks are far cleaner than any scan; a margin this wide
    # lists them, which makes the sheet usable here without a doctored image.
    WIDE = BorderlineSettings(margin=0.6, offset_from=0.0)

    def test_finding_queues_nothing(self, project_session, template, batch):
        database = project_session.database
        before = _types(database, batch)
        sheets = find_borderline(database, batch, template, self.WIDE)
        assert sheets
        assert _types(database, batch) == before

    def test_a_queued_answer_is_resolved_like_any_other(
        self, project_session, template, batch
    ):
        database = project_session.database
        (sheet,) = find_borderline(database, batch, template, self.WIDE)
        item = next(entry for entry in sheet.items if entry.kind is BorderlineKind.ANSWER)

        assert queue_for_review(database, [(sheet, item)], reviewer=REVIEWER) == 1
        conflict = next(
            entry
            for entry in review_store.list_conflicts(database, batch)
            if entry.conflict_type is ConflictType.BORDERLINE
        )
        assert conflict.field.question_number == item.question_number

        # Listed again, it is no longer offered: it is in the queue already.
        (again,) = find_borderline(database, batch, template, self.WIDE)
        assert item.key not in {entry.key for entry in again.items}
        assert queue_for_review(database, [(sheet, item)], reviewer=REVIEWER) == 0

        review_store.correct_value(
            database,
            conflict.conflict_id,
            value="D",
            reviewer=REVIEWER,
            reason=ReasonCode.CLEAR_VISUAL_MARK,
        )
        answers = review_store.effective_answers(database, batch, template)
        assert answers[sheet.scan_id].decided[item.question_number] == "D"

        with database.session() as session:
            details = session.scalars(
                select(AuditEvent.detail).where(AuditEvent.conflict_id == conflict.conflict_id)
            ).all()
        assert any(review_store.REQUESTED_MARKER in detail for detail in details)

    def test_queueing_needs_a_reviewer(self, project_session, template, batch):
        database = project_session.database
        (sheet,) = find_borderline(database, batch, template, self.WIDE)
        with pytest.raises(ValueError, match="reviewer"):
            queue_for_review(database, [(sheet, sheet.items[0])], reviewer=" ")

    def test_re_reading_the_sheet_withdraws_it(self, project_session, template, batch):
        database = project_session.database
        (sheet,) = find_borderline(database, batch, template, self.WIDE)
        queue_for_review(database, [(sheet, sheet.items[0])], reviewer=REVIEWER)
        assert ConflictType.BORDERLINE in _types(database, batch) or (
            ConflictType.BORDERLINE_ALIGNMENT in _types(database, batch)
        )
        fresh = recognise_scan(sheet_path(database, sheet.scan_id), template)
        with database.session() as session:
            review_store.sync_conflicts_in_session(
                session, batch_id=batch, scan_id=sheet.scan_id, result=fresh, template=template
            )
            session.commit()
        types = _types(database, batch)
        assert ConflictType.BORDERLINE not in types
        assert ConflictType.BORDERLINE_ALIGNMENT not in types


def sheet_path(database, scan_id: int):
    from pathlib import Path

    return Path(review_store.scan_source_path(database, scan_id))
