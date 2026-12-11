"""What a marked answer sheet shows: the score worked out on the paper itself.

Purpose:
    Turn one candidate's stored result into a drawing plan on the straightened
    (canonical) page - which bubbles to ring in green, which marks to cross
    out, what to write beside each question, where the corner markers are, and
    the one-line calculation that adds up to the mark.

Responsibilities:
    * :func:`build_layout` - the plan for a scored sheet.
    * :func:`expelled_layout` - the plan for an expelled candidate's script:
      the word EXPELLED and nothing else.
    * :func:`calculation_text` - "N correct x p - M wrong x q = T".

What does NOT belong here:
    * Pixels. Nothing here paints; :mod:`omr_scanner.gui.results.marked_sheet`
      draws the plan, on screen and into exported images alike, so the two can
      never disagree.
    * Scoring. Every number comes from the stored result's regenerated
      breakdown (:func:`~omr_scanner.services.scoring_store.breakdown_for`), so
      the sheet adds up to exactly what the Results table says.

Which answers are drawn:
    The answers that were *scored* - the effective answer string, operator
    corrections included - not a fresh reading. A fresh recognition supplies
    only geometry (where each bubble is) and, for a confirmed multiple mark,
    which bubbles were filled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from omr_scanner.domain.scoring import BLANK, MULTIPLE, QuestionOutcome
from omr_scanner.domain.template import QuestionBlockFieldDefinition, SymbolAxis

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from omr_scanner.database.engine import ProjectDatabase
    from omr_scanner.domain.scoring import QuestionScore, ScoreBreakdown
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services.recognition_models import BubbleView, ScanResult
    from omr_scanner.services.scoring_store import StoredResult

TIMES = chr(0x00D7)
"""The multiplication sign of the calculation."""

MINUS = chr(0x2212)
"""The minus sign of the calculation."""

EXPELLED_TEXT = "EXPELLED"
"""What an expelled candidate's script says instead of a mark."""


@dataclass(frozen=True, slots=True)
class Box:
    """An axis-aligned rectangle on the canonical page, in pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        """Right edge."""
        return self.x + self.width

    @property
    def bottom(self) -> float:
        """Bottom edge."""
        return self.y + self.height

    @property
    def center_y(self) -> float:
        """Vertical centre."""
        return self.y + self.height / 2


@dataclass(frozen=True, slots=True)
class QuestionMarkup:
    """Everything drawn for one question.

    Attributes:
        number: Printed question number.
        outcome: How it was scored.
        mark: Its exact, signed contribution.
        key_bubbles: The right answer's bubbles, ringed in green.
        crossed: The candidate's wrong marks, crossed out.
        dashed: Whether the green ring is dashed - a blank question, where the
            ring shows the answer rather than anything the candidate did.
        label_at: Where the mark and its tick or cross are written: the left
            edge and vertical centre of the label.
        corrected: Whether an operator changed this answer on Resolve.
        label_width: How wide the label may be before it reaches the next
            column's printed question numbers, in canonical pixels.
    """

    number: int
    outcome: QuestionOutcome
    mark: Fraction
    key_bubbles: tuple[Box, ...]
    crossed: tuple[Box, ...]
    dashed: bool
    label_at: tuple[float, float]
    corrected: bool = False
    label_width: float = 0.0

    @property
    def correct(self) -> bool:
        """Whether the question earned its mark (an invalid question does)."""
        return self.outcome in (QuestionOutcome.CORRECT, QuestionOutcome.WRONG_QUESTION)

    @property
    def mark_text(self) -> str:
        """``+1``, ``0`` or ``-0.5``."""
        text = compact_mark(self.mark)
        return f"+{text}" if self.mark > 0 else text


@dataclass(frozen=True, slots=True)
class MarkedSheetLayout:
    """A complete drawing plan for one sheet, in canonical pixels.

    Attributes:
        width: Canonical page width.
        height: Canonical page height.
        markers: The detected corner markers.
        questions: One entry per scored question.
        heading: Who and which set, for the top of the calculation box.
        calculation: The calculation, one line per row of the box.
        summary_box: Where the calculation box goes.
        expelled: Whether this is an expelled script: then only
            :data:`EXPELLED_TEXT` is drawn, with no marks or calculation.
        note: Anything the viewer must know, such as a stale mark.
    """

    width: float
    height: float
    markers: tuple[Box, ...] = ()
    questions: tuple[QuestionMarkup, ...] = ()
    heading: str = ""
    calculation: tuple[str, ...] = ()
    summary_box: Box | None = None
    expelled: bool = False
    note: str = ""


def compact_mark(value: Fraction) -> str:
    """A mark without trailing zeros: ``1``, ``0.5``, ``0.33``, ``-0.25``."""
    if value.denominator == 1:
        return str(value.numerator)
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def total_text(value: Fraction) -> str:
    """A total with at least one decimal place: ``29.0``, ``28.75``."""
    text = compact_mark(value)
    return text if "." in text else f"{text}.0"


def _grouped(questions: Iterable[QuestionScore], outcome: QuestionOutcome) -> list[Fraction]:
    return [item.mark for item in questions if item.outcome is outcome]


def _term(count: int, marks: Sequence[Fraction], word: str) -> tuple[str, Fraction]:
    """``"12 wrong x 0.5"`` and its (unsigned) magnitude."""
    total = sum(marks, Fraction(0))
    magnitude = abs(total)
    each = {abs(item) for item in marks}
    if len(each) == 1:
        return f"{count} {word} {TIMES} {compact_mark(next(iter(each)))}", magnitude
    return f"{count} {word} ({compact_mark(magnitude)})", magnitude


def calculation_text(
    breakdown: ScoreBreakdown, *, final_score: Fraction | None = None, clamped: bool = False
) -> tuple[str, ...]:
    """The mark worked out: ``35 correct x 1 - 10 wrong x 0.5 = 30.0``.

    Built from the breakdown's own per-question marks, so it adds up to the
    stored total by construction. Blank questions appear only when they carry
    a mark; a total raised to the minimum says so on a second line.
    """
    questions = breakdown.questions
    plus: list[str] = []
    minus: list[str] = []
    for outcome, word in (
        (QuestionOutcome.CORRECT, "correct"),
        (QuestionOutcome.WRONG_QUESTION, "invalid Q"),
        (QuestionOutcome.INCORRECT, "wrong"),
        (QuestionOutcome.MULTIPLE, "multiple"),
        (QuestionOutcome.BLANK, "blank"),
    ):
        marks = _grouped(questions, outcome)
        if not marks or not any(marks):
            if outcome is QuestionOutcome.CORRECT:
                plus.append("0 correct")
            continue
        text, _ = _term(len(marks), marks, word)
        (plus if sum(marks, Fraction(0)) > 0 else minus).append(text)
    expression = " + ".join(plus)
    for item in minus:
        expression += f" {MINUS} {item}"
    raw = breakdown.raw_score
    final = breakdown.final_score if final_score is None else final_score
    lines = [f"{expression} = {total_text(raw)}"]
    if clamped or final != raw:
        lines.append(f"Raised to the minimum: {total_text(final)}")
    return tuple(lines)


def _bubble_index(bubbles: Iterable[BubbleView]) -> dict[tuple[str, int, int], BubbleView]:
    return {(item.zone_id, item.row, item.column): item for item in bubbles}


def _box(bubble: BubbleView, pad: float = 1.25) -> Box:
    width = bubble.width * pad
    height = bubble.height * pad
    return Box(bubble.x - width / 2, bubble.y - height / 2, width, height)


@dataclass(frozen=True, slots=True)
class _Question:
    """Where one question's options sit on the page."""

    options: dict[str, Box]
    selected: tuple[str, ...]
    label_at: tuple[float, float]
    label_width: float = 0.0


def question_geometry(
    template: OmrTemplate, result: ScanResult
) -> dict[int, _Question]:
    """Each printed question number's option bubbles, from a fresh reading."""
    index = _bubble_index(result.bubbles)
    page_width = float(result.canonical_width)
    page_height = float(result.canonical_height)
    regions = [
        (
            zone.bounds.x * page_width,
            zone.bounds.y * page_height,
            (zone.bounds.x + zone.bounds.width) * page_width,
            (zone.bounds.y + zone.bounds.height) * page_height,
        )
        for zone in template.zones
    ]
    # What recognition read per question: "B", or "A-C" for a double mark,
    # whose bubbles are not individually flagged as selected.
    read = {item.number: item.value for item in result.answers}
    found: dict[int, _Question] = {}
    for zone in template.zones:
        field = zone.field
        if not isinstance(field, QuestionBlockFieldDefinition):
            continue
        top = zone.bounds.y * page_height
        bottom = (zone.bounds.y + zone.bounds.height) * page_height
        for offset in range(field.question_count):
            options: dict[str, Box] = {}
            selected: list[str] = []
            for position, label in enumerate(field.answer_labels):
                row, column = (
                    (offset, position)
                    if field.symbol_axis is SymbolAxis.HORIZONTAL
                    else (position, offset)
                )
                bubble = index.get((zone.id, row, column))
                if bubble is None:
                    continue
                options[label] = _box(bubble)
                if bubble.selected:
                    selected.append(label)
            if not options:
                continue
            for label in read.get(field.first_question + offset, "").split("-"):
                if label in options and label not in selected:
                    selected.append(label)
            boxes = list(options.values())
            height = max(item.height for item in boxes)
            if field.symbol_axis is SymbolAxis.HORIZONTAL:
                right = max(item.right for item in boxes)
                label_at = (right + height * 0.3, sum(b.center_y for b in boxes) / len(boxes))
                # Up to about half the gap to the next region on the same
                # rows: the rest of that gap is the next column's printed
                # question numbers. The last column may use the margin.
                beside = [
                    left
                    for left, region_top, _, region_bottom in regions
                    if left > right and region_top < bottom and region_bottom > top
                ]
                width = (
                    (min(beside) - right) * 0.55
                    if beside
                    else (page_width * 0.995 - right)
                ) - height * 0.3
            else:
                lowest = max(item.bottom for item in boxes)
                left = min(item.x for item in boxes)
                label_at = (left, lowest + height * 0.6)
                width = max(item.right for item in boxes) - left
            found[field.first_question + offset] = _Question(
                options=options,
                selected=tuple(selected),
                label_at=label_at,
                label_width=max(width, height),
            )
    return found


def _labels(text: str, options: dict[str, Box]) -> list[str]:
    """The option labels in an answer or key string (``"B"``, ``"B-D"``, ``"BD"``)."""
    if text in options:
        return [text]
    return [char for char in text if char in options]


def _markup(
    score: QuestionScore,
    where: _Question,
    *,
    effective: str,
    corrected: bool,
) -> QuestionMarkup:
    key_labels = _labels(score.key, where.options)
    key_boxes = tuple(where.options[label] for label in key_labels)
    crossed: tuple[Box, ...] = ()
    if score.outcome is QuestionOutcome.INCORRECT:
        crossed = tuple(
            where.options[label]
            for label in _labels(effective, where.options)
            if label not in key_labels
        )
    elif score.outcome is QuestionOutcome.MULTIPLE:
        marked = where.selected if effective == MULTIPLE else _labels(effective, where.options)
        crossed = tuple(where.options[label] for label in marked)
    elif score.outcome is QuestionOutcome.WRONG_QUESTION and effective not in (BLANK, ""):
        # Withdrawn: full credit; the candidate's mark is ringed, not judged.
        key_boxes = tuple(where.options[label] for label in _labels(effective, where.options))
    return QuestionMarkup(
        number=score.number,
        outcome=score.outcome,
        mark=score.mark,
        key_bubbles=key_boxes,
        crossed=crossed,
        dashed=score.outcome is QuestionOutcome.BLANK,
        label_at=where.label_at,
        corrected=corrected,
        label_width=where.label_width,
    )


def _markers(result: ScanResult, template: OmrTemplate) -> tuple[Box, ...]:
    """The four detected corner markers, as rectangles on the canonical page."""
    width = float(result.canonical_width)
    height = float(result.canonical_height)
    sizes = {
        str(marker.role): (marker.size.width * width, marker.size.height * height)
        for marker in template.registration_markers
    }
    boxes = []
    for marker in result.markers:
        if marker.canonical_x == 0 and marker.canonical_y == 0:
            continue
        size = sizes.get(str(marker.role))
        if size is None:
            continue
        w, h = size[0] * 1.3, size[1] * 1.3
        boxes.append(Box(marker.canonical_x - w / 2, marker.canonical_y - h / 2, w, h))
    return tuple(boxes)


def summary_box(result: ScanResult, *, lines: int) -> Box:
    """Where the calculation goes: beside the set-code field, else at the top.

    Prefers the free space to the right of the set code, then to its left; on
    a sheet with no set code (or no room beside it) it spans the top margin.
    """
    width = float(result.canonical_width)
    height = float(result.canonical_height)
    line_height = max(height * 0.022, 18.0)
    box_height = line_height * (lines + 0.6)
    margin = width * 0.02
    wanted = width * 0.42
    zone = next(
        (item for item in result.zones if item.zone_id == result.set_code_zone_id), None
    )
    if zone is not None:
        right_room = width - margin - (zone.x + zone.width + margin)
        left_room = zone.x - 2 * margin
        top = max(zone.y + zone.height / 2 - box_height / 2, margin)
        if right_room >= width * 0.25:
            return Box(zone.x + zone.width + margin, top, min(wanted, right_room), box_height)
        if left_room >= width * 0.25:
            span = min(wanted, left_room)
            return Box(zone.x - margin - span, top, span, box_height)
        return Box(margin, zone.y + zone.height + margin, width - 2 * margin, box_height)
    return Box(margin, height * 0.06, width - 2 * margin, box_height)


def build_layout(
    template: OmrTemplate,
    result: ScanResult,
    breakdown: ScoreBreakdown,
    *,
    answer_string: str,
    first_question: int,
    heading: str = "",
    final_score: Fraction | None = None,
    clamped: bool = False,
    corrected: Iterable[int] = (),
    note: str = "",
) -> MarkedSheetLayout:
    """The drawing plan for one scored sheet.

    Args:
        template: The template the sheet was read with.
        result: A fresh reading of the sheet, with bubble geometry.
        breakdown: The stored result's regenerated per-question marks.
        answer_string: The effective answers that were scored.
        first_question: The printed number of the first answer character.
        heading: Candidate and set, for the calculation box.
        final_score: The stored total, when it differs from the raw sum.
        clamped: Whether the stored total was raised to the minimum.
        corrected: Questions an operator corrected.
        note: Anything to add under the calculation, such as a stale mark.
    """
    geometry = question_geometry(template, result)
    changed = set(corrected)
    questions = []
    for score in breakdown.questions:
        where = geometry.get(score.number)
        if where is None:
            continue
        position = score.number - first_question
        effective = answer_string[position] if 0 <= position < len(answer_string) else ""
        questions.append(
            _markup(score, where, effective=effective, corrected=score.number in changed)
        )
    calculation = calculation_text(breakdown, final_score=final_score, clamped=clamped)
    rows = len(calculation) + (1 if heading else 0) + (1 if note else 0)
    return MarkedSheetLayout(
        width=float(result.canonical_width),
        height=float(result.canonical_height),
        markers=_markers(result, template),
        questions=tuple(questions),
        heading=heading,
        calculation=calculation,
        summary_box=summary_box(result, lines=rows),
        note=note,
    )


def expelled_layout(
    template: OmrTemplate, result: ScanResult, *, heading: str = ""
) -> MarkedSheetLayout:
    """An expelled candidate's script: markers and EXPELLED, nothing scored."""
    return MarkedSheetLayout(
        width=float(result.canonical_width),
        height=float(result.canonical_height),
        markers=_markers(result, template),
        heading=heading,
        summary_box=summary_box(result, lines=2 if heading else 1),
        expelled=True,
    )


# ----------------------------------------------------------------------
# Which sheets to draw, and with what
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SheetJob:
    """One candidate's sheet to draw, gathered on the GUI thread.

    Everything the drawing needs from the database is read here, so the
    background thread that re-reads and paints the sheet never touches it.

    Attributes:
        candidate_id: Student ID.
        heading: Candidate, name and set, for the calculation box.
        file_stem: A safe file name (no extension) for an exported image.
        path: The scan to draw, or ``None`` when there is none.
        manual_markers: Operator-placed markers the sheet was aligned to.
        expelled: Whether to stamp EXPELLED instead of marking.
        breakdown: The per-question marks, for a scored sheet.
        answer_string: The effective answers that were scored.
        first_question: Printed number of the first answer character.
        final_score: The stored total.
        clamped: Whether that total was raised to the minimum.
        corrected: Questions an operator corrected.
        note: A warning printed under the calculation (a stale mark).
        problem: Why this sheet cannot be drawn; ``""`` when it can.
    """

    candidate_id: str
    heading: str
    file_stem: str
    path: Path | None = None
    manual_markers: tuple[float, ...] = ()
    expelled: bool = False
    breakdown: ScoreBreakdown | None = None
    answer_string: str = ""
    first_question: int = 1
    final_score: Fraction | None = None
    clamped: bool = False
    corrected: frozenset[int] = field(default_factory=frozenset)
    note: str = ""
    problem: str = ""

    @property
    def drawable(self) -> bool:
        """Whether there is a sheet to draw."""
        return not self.problem and self.path is not None


_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_stem(text: str) -> str:
    """``text`` as a file name: anything but letters, digits, ``.-_`` becomes ``_``."""
    return _UNSAFE.sub("_", text).strip("._") or "sheet"


def _heading(result: StoredResult) -> str:
    parts = [result.candidate_id]
    if result.display_name:
        parts.append(result.display_name)
    if result.set_code:
        parts.append(f"Set {result.set_code}")
    return " \u00b7 ".join(parts)


def jobs_for(
    database: ProjectDatabase,
    results: Sequence[StoredResult],
    *,
    expelled: Collection[str] = (),
    expelled_scans: Mapping[str, Sequence[int]] | None = None,
) -> list[SheetJob]:
    """What to draw for each listed result.

    Args:
        database: The project.
        results: The results to draw, in order.
        expelled: Student IDs recorded as expelled.
        expelled_scans: Their cancelled scripts
            (:func:`~omr_scanner.services.scan_lifecycle.expelled_scans`).
    """
    from omr_scanner.domain.scoring import ResultStatus, score_answers
    from omr_scanner.services import manual_alignment, scoring_store
    from omr_scanner.services.review_store import scan_source_path

    keys: dict[int, object] = {}
    policies: dict[int, object] = {}
    cancelled = expelled_scans or {}
    jobs: list[SheetJob] = []
    for result in results:
        heading = _heading(result)
        stem = safe_stem(
            result.candidate_id + (f"_Set-{result.set_code}" if result.set_code else "")
        )
        if result.candidate_id in expelled or result.candidate_id in cancelled:
            scans = tuple(cancelled.get(result.candidate_id, ()))
            source = scan_source_path(database, scans[0]) if scans else ""
            jobs.append(
                SheetJob(
                    candidate_id=result.candidate_id,
                    heading=heading,
                    file_stem=safe_stem(f"{result.candidate_id}_EXPELLED"),
                    path=Path(source) if source else None,
                    manual_markers=(
                        manual_alignment.stored_manual_markers(database, scans[0])
                        if scans
                        else ()
                    ),
                    expelled=True,
                    problem="" if source else "Expelled - no script is on file to show.",
                )
            )
            continue
        problem = ""
        breakdown = None
        if result.status is ResultStatus.ABSENT:
            problem = "Absent - there is no script to mark."
        elif result.status is not ResultStatus.SCORED or result.final_score is None:
            problem = "Not scored: " + (result.describe_blocks() or result.status.label)
        elif result.scan_id is None:
            problem = "No script is on file for this result."
        elif result.answer_key_id is None or result.policy_id is None:
            problem = "The answer key or scoring configuration is missing."
        else:
            if result.answer_key_id not in keys:
                keys[result.answer_key_id] = scoring_store.get_key(
                    database, result.answer_key_id
                )
            if result.policy_id not in policies:
                policies[result.policy_id] = scoring_store.get_policy(
                    database, result.policy_id
                )
            stored_key = keys[result.answer_key_id]
            stored_policy = policies[result.policy_id]
            try:
                breakdown = score_answers(
                    result.answer_string,
                    stored_key.key,  # type: ignore[attr-defined]
                    stored_policy.policy,  # type: ignore[attr-defined]
                    first_question=result.first_question,
                )
            except (AttributeError, ValueError):
                problem = "The stored answers no longer match the answer key."
        source = (
            scan_source_path(database, result.scan_id)
            if not problem and result.scan_id is not None
            else ""
        )
        if not problem and not source:
            problem = "The scan's file is not recorded."
        jobs.append(
            SheetJob(
                candidate_id=result.candidate_id,
                heading=heading,
                file_stem=stem,
                path=Path(source) if source else None,
                manual_markers=(
                    manual_alignment.stored_manual_markers(database, result.scan_id)
                    if source and result.scan_id is not None
                    else ()
                ),
                breakdown=breakdown,
                answer_string=result.answer_string,
                first_question=result.first_question,
                final_score=result.final_score,
                clamped=result.clamped,
                corrected=frozenset(result.corrected_questions),
                note=(
                    "Needs recalculating - this mark is from earlier inputs."
                    if result.is_stale
                    else ""
                ),
                problem=problem,
            )
        )
    return jobs


def layout_for(job: SheetJob, template: OmrTemplate, result: ScanResult) -> MarkedSheetLayout:
    """The drawing plan for one job, given a fresh reading of its sheet."""
    if job.expelled:
        return expelled_layout(template, result, heading=job.heading)
    assert job.breakdown is not None
    return build_layout(
        template,
        result,
        job.breakdown,
        answer_string=job.answer_string,
        first_question=job.first_question,
        heading=job.heading,
        final_score=job.final_score,
        clamped=job.clamped,
        corrected=job.corrected,
        note=job.note,
    )
