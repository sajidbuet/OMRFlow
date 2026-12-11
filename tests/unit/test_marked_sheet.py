"""The marked sheet's drawing plan (:mod:`omr_scanner.services.marked_sheet`).

A real synthetic sheet is recognised, so every ring and cross is checked
against where the template's bubbles actually are - not against coordinates
the test made up.

Privacy: every identifier here is fictional.
"""

from __future__ import annotations

from fractions import Fraction
from typing import TYPE_CHECKING

import pytest

from omr_scanner.domain.scoring import (
    AnswerKey,
    NegativeMarking,
    QuestionOutcome,
    ScoringPolicy,
    score_answers,
)
from omr_scanner.services import RecognitionOptions, recognise_scan
from omr_scanner.services.marked_sheet import (
    MINUS,
    TIMES,
    build_layout,
    calculation_text,
    compact_mark,
    expelled_layout,
    question_geometry,
    safe_stem,
    total_text,
)

if TYPE_CHECKING:
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services.recognition_models import ScanResult

HALF_OFF = ScoringPolicy(
    incorrect_penalty=Fraction(1, 2), mode=NegativeMarking.FIXED, clamp_minimum=True
)
NO_NEGATIVE = ScoringPolicy()
# Questions 1-10 in block questions_0; 11-20 in questions_1 (all A-D).
KEY = AnswerKey(set_code="A", answers="ACBD" + "A" * 16)
# Q1 right, Q2 wrong (B for C), Q3 multiple (A and C), Q4 blank, rest A.
ANSWERS = "AB?_" + "A" * 16


class TestNumbers:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (Fraction(1), "1"),
            (Fraction(1, 2), "0.5"),
            (Fraction(1, 3), "0.33"),
            (Fraction(-1, 4), "-0.25"),
            (Fraction(0), "0"),
        ],
    )
    def test_compact_mark(self, value: Fraction, text: str):
        assert compact_mark(value) == text

    def test_a_total_keeps_one_decimal(self):
        assert total_text(Fraction(29)) == "29.0"
        assert total_text(Fraction(57, 2)) == "28.5"

    def test_a_file_name_is_safe(self):
        assert safe_stem("170504_Set-A") == "170504_Set-A"
        assert safe_stem("12/34 x:y") == "12_34_x_y"
        assert safe_stem("///") == "sheet"


class TestTheCalculation:
    def test_correct_and_wrong_answers_add_up(self):
        breakdown = score_answers("ABAA", AnswerKey(set_code="A", answers="AAAA"), HALF_OFF)
        assert calculation_text(breakdown) == (
            f"3 correct {TIMES} 1 {MINUS} 1 wrong {TIMES} 0.5 = 2.5",
        )

    def test_a_multiple_mark_is_its_own_term(self):
        breakdown = score_answers("A?B_", AnswerKey(set_code="A", answers="AAAA"), HALF_OFF)
        (line,) = calculation_text(breakdown)
        assert line == (
            f"1 correct {TIMES} 1 {MINUS} 1 wrong {TIMES} 0.5 "
            f"{MINUS} 1 multiple {TIMES} 0.5 = 0.0"
        )

    def test_no_negative_marking_shows_no_deduction(self):
        breakdown = score_answers("ABAA", AnswerKey(set_code="A", answers="AAAA"), NO_NEGATIVE)
        assert calculation_text(breakdown) == (f"3 correct {TIMES} 1 = 3.0",)

    def test_a_total_raised_to_the_minimum_says_so(self):
        breakdown = score_answers("BBBB", AnswerKey(set_code="A", answers="AAAA"), HALF_OFF)
        lines = calculation_text(breakdown)
        assert lines[0].endswith("= -2.0")
        assert lines[1] == "Raised to the minimum: 0.0"

    def test_an_invalid_question_is_full_credit(self):
        key = AnswerKey(set_code="A", answers="AAAA", wrong_questions=frozenset({2}))
        breakdown = score_answers("ABAA", key, HALF_OFF)
        assert calculation_text(breakdown) == (
            f"3 correct {TIMES} 1 + 1 invalid Q {TIMES} 1 = 4.0",
        )

    def test_nothing_right(self):
        breakdown = score_answers("____", AnswerKey(set_code="A", answers="AAAA"), HALF_OFF)
        assert calculation_text(breakdown) == ("0 correct = 0.0",)


@pytest.fixture(scope="module")
def sheet(tmp_path_factory) -> tuple[OmrTemplate, ScanResult]:
    import cv2
    from tests.conftest import build_answer_sheet_template, render_marked_sheet

    template = build_answer_sheet_template()
    image = render_marked_sheet(
        template,
        {
            "roll_number": dict(enumerate("170504")),
            "set_code": {0: "A"},
            "questions_0": {0: "A", 1: "B", 2: ("A", "C"), 4: "A"},
        },
    )
    path = tmp_path_factory.mktemp("marked") / "sheet.png"
    cv2.imwrite(str(path), image)
    result = recognise_scan(
        path,
        template,
        options=RecognitionOptions(
            with_preview=True, preview_max_dimension=None, keep_bubble_measurements=True
        ),
    )
    assert result.preview is not None
    return template, result


class TestTheDrawingPlan:
    def test_every_question_is_located(self, sheet):
        template, result = sheet
        geometry = question_geometry(template, result)
        assert sorted(geometry) == list(range(1, 21))
        assert set(geometry[1].options) == {"A", "B", "C", "D"}
        # Options run left to right; the label sits to their right.
        xs = [geometry[1].options[label].x for label in "ABCD"]
        assert xs == sorted(xs)
        assert geometry[1].label_at[0] > geometry[1].options["D"].right
        assert geometry[1].label_width > 0

    def test_rings_crosses_and_marks(self, sheet):
        template, result = sheet
        breakdown = score_answers(ANSWERS, KEY, HALF_OFF)
        geometry = question_geometry(template, result)
        layout = build_layout(
            template, result, breakdown, answer_string=ANSWERS, first_question=1,
            heading="170504 - Set A", corrected=(2,),
        )
        questions = {item.number: item for item in layout.questions}
        assert len(questions) == 20

        right = questions[1]
        assert right.outcome is QuestionOutcome.CORRECT and right.correct
        assert right.key_bubbles == (geometry[1].options["A"],)
        assert right.crossed == () and not right.dashed
        assert right.mark_text == "+1"

        wrong = questions[2]
        assert wrong.outcome is QuestionOutcome.INCORRECT
        assert wrong.key_bubbles == (geometry[2].options["C"],)
        assert wrong.crossed == (geometry[2].options["B"],)
        assert wrong.mark_text == "-0.5"
        assert wrong.corrected

        multiple = questions[3]
        assert multiple.outcome is QuestionOutcome.MULTIPLE
        # The two bubbles the candidate filled, read from the sheet itself.
        assert set(multiple.crossed) == {geometry[3].options["A"], geometry[3].options["C"]}
        assert multiple.key_bubbles == (geometry[3].options["B"],)

        blank = questions[4]
        assert blank.outcome is QuestionOutcome.BLANK
        assert blank.dashed and blank.crossed == ()
        assert blank.key_bubbles == (geometry[4].options["D"],)
        assert blank.mark_text == "0"

    def test_markers_and_the_calculation_box(self, sheet):
        template, result = sheet
        breakdown = score_answers(ANSWERS, KEY, HALF_OFF)
        layout = build_layout(
            template, result, breakdown, answer_string=ANSWERS, first_question=1,
            heading="170504 - Set A",
        )
        assert len(layout.markers) == 4
        assert layout.heading == "170504 - Set A"
        assert layout.calculation == calculation_text(breakdown)
        box = layout.summary_box
        assert box is not None
        assert box.x >= 0 and box.right <= layout.width
        assert box.y >= 0 and box.bottom <= layout.height
        # Beside the set code, not on top of it.
        zone = next(item for item in result.zones if item.zone_id == result.set_code_zone_id)
        overlaps = (
            box.x < zone.x + zone.width and zone.x < box.right
            and box.y < zone.y + zone.height and zone.y < box.bottom
        )
        assert not overlaps

    def test_an_expelled_script_has_no_marks(self, sheet):
        template, result = sheet
        layout = expelled_layout(template, result, heading="170504")
        assert layout.expelled
        assert layout.questions == () and layout.calculation == ()
        assert len(layout.markers) == 4
