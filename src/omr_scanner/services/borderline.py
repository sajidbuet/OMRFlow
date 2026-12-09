"""Find readings close to a threshold, and queue the ones an operator picks.

Lab request for 0.1.1-alpha.3: let an operator see, and optionally check, the
values the machine decided but only just - without putting them in everyone's
queue. Recognition is unchanged: nothing here re-reads a sheet or alters a
result.

What counts as borderline (each with an adjustable ``margin``, in fill ratio):

* **Answers, Student ID and set-code positions** the machine *decided*
  (resolved or blank) whose evidence sits within ``margin`` of the zone's own
  thresholds (:meth:`~omr_scanner.domain.template.OmrTemplate.effective_recognition`):

  - a chosen bubble only just darker than the fill threshold;
  - a runner-up only just lighter than it (nearly a double mark);
  - a separation only just wider than the ambiguity margin;
  - a blank whose darkest bubble only just stays below the blank threshold.

* **Sheets whose printing was offset** from its markers by
  ``offset_from``-``offset_to`` pitch: close to, but below, the point at which
  recognition re-registers the sheet onto its printing
  (:data:`~omr_scanner.services.recognition_settings.DEFAULT_REFINE_THRESHOLD_PITCH`).

Positions that already carry a conflict are left out: they are in the queue
already. Only sheets that count in the session are searched.

:func:`queue_for_review` turns the operator's choice into ordinary conflicts
(:attr:`~omr_scanner.domain.review.ConflictType.BORDERLINE` and
:attr:`~omr_scanner.domain.review.ConflictType.BORDERLINE_ALIGNMENT`), opened
with a ``DETECTED`` event that names who asked for them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import select

from omr_scanner.database.models import ReviewConflict
from omr_scanner.domain.review import (
    WHOLE_FIELD,
    ConflictState,
    ConflictType,
    FieldKind,
)
from omr_scanner.domain.template import QuestionBlockFieldDefinition
from omr_scanner.recognition.models import MarkStatus
from omr_scanner.services import batch_store, session_population
from omr_scanner.services.recognition_settings import DEFAULT_REFINE_THRESHOLD_PITCH

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable

    from omr_scanner.domain.template import OmrTemplate, RecognitionSettings, Zone
    from omr_scanner.services import ProjectDatabase
    from omr_scanner.services.recognition_models import ScanResult

DEFAULT_MARGIN = 0.03
"""How close to a threshold, in fill ratio, a reading must be to be listed."""

DEFAULT_OFFSET_FROM = 0.10
"""The smallest print offset, in bubble pitch, listed as borderline."""

_DECIDED = frozenset({MarkStatus.RESOLVED.value, MarkStatus.BLANK.value})


class BorderlineKind(StrEnum):
    """What part of the sheet a borderline item is about."""

    ANSWER = "answer"
    IDENTIFIER = "identifier"
    SET_CODE = "set_code"
    PRINT_OFFSET = "print_offset"

    @property
    def label(self) -> str:
        """Operator-facing wording."""
        return {
            BorderlineKind.ANSWER: "Answer",
            BorderlineKind.IDENTIFIER: "Student ID",
            BorderlineKind.SET_CODE: "Set code",
            BorderlineKind.PRINT_OFFSET: "Print offset",
        }[self]


@dataclass(frozen=True, slots=True)
class BorderlineSettings:
    """What to search for.

    Attributes:
        margin: Fill-ratio distance from a threshold that counts as close.
        offset_from: Smallest print offset (pitch) listed.
        offset_to: Print offsets from here up are re-registered, not listed.
        answers: Search answers.
        identity: Search Student ID and set-code positions.
        print_offset: Search sheets' print offsets.
    """

    margin: float = DEFAULT_MARGIN
    offset_from: float = DEFAULT_OFFSET_FROM
    offset_to: float = DEFAULT_REFINE_THRESHOLD_PITCH
    answers: bool = True
    identity: bool = True
    print_offset: bool = True


@dataclass(frozen=True, slots=True)
class BorderlineItem:
    """One reading close to a threshold.

    Attributes:
        kind: Which part of the sheet.
        zone_id: The template zone; ``""`` for a print offset.
        group_key: Character position or question offset; :data:`WHOLE_FIELD`
            for a print offset.
        label: The zone's name (``"Sheet"`` for a print offset).
        question_number: The printed question number, for an answer.
        value: What the machine read.
        status: Its :class:`~omr_scanner.recognition.models.MarkStatus` value.
        top_fill: Darkest bubble's fill ratio.
        margin: Separation from the runner-up.
        confidence: The engine's decision score.
        reason: Why it is listed, in an operator's words.
        closeness: How far inside the margin it is, ``0`` (at the edge) to
            ``1`` (on the threshold) - for sorting the closest first.
    """

    kind: BorderlineKind
    zone_id: str
    group_key: int
    label: str
    question_number: int | None
    value: str
    status: str
    top_fill: float
    margin: float
    confidence: float
    reason: str
    closeness: float

    @property
    def key(self) -> tuple[str, int]:
        """``(zone_id, group_key)`` - the conflict identity on its sheet."""
        return (self.zone_id, self.group_key)

    @property
    def where(self) -> str:
        """``"Q12"``, ``"Student ID, position 3"``, or ``"Sheet"``."""
        if self.kind is BorderlineKind.ANSWER and self.question_number is not None:
            return f"Q{self.question_number}"
        if self.kind is BorderlineKind.PRINT_OFFSET:
            return "Sheet"
        return f"{self.label}, position {self.group_key + 1}"


@dataclass(frozen=True, slots=True)
class BorderlineSheet:
    """One sheet with at least one borderline item."""

    scan_id: int
    batch_id: str
    filename: str
    identifier: str
    items: tuple[BorderlineItem, ...]

    @property
    def closest(self) -> float:
        """The highest closeness of its items."""
        return max((item.closeness for item in self.items), default=0.0)


def _closeness(distance: float, margin: float) -> float:
    return max(0.0, min(1.0, 1.0 - distance / margin)) if margin > 0 else 1.0


def _group_reason(
    status: str, top_fill: float, separation: float, rules: RecognitionSettings, margin: float
) -> tuple[str, float] | None:
    """Why a decided group is borderline, and how close; ``None`` when it is not."""
    if status == MarkStatus.BLANK.value:
        distance = rules.blank_ratio_threshold - top_fill
        if 0.0 <= distance < margin:
            return (
                f"blank, but its darkest bubble ({top_fill:.2f}) is close to the "
                f"blank threshold ({rules.blank_ratio_threshold:.2f})",
                _closeness(distance, margin),
            )
        return None
    if status != MarkStatus.RESOLVED.value:
        return None
    found: list[tuple[str, float]] = []
    distance = top_fill - rules.fill_ratio_threshold
    if 0.0 <= distance < margin:
        found.append(
            (
                f"the mark ({top_fill:.2f}) is only just above the fill threshold "
                f"({rules.fill_ratio_threshold:.2f})",
                _closeness(distance, margin),
            )
        )
    runner_up = top_fill - separation
    distance = rules.fill_ratio_threshold - runner_up
    if 0.0 < distance < margin:
        found.append(
            (
                f"the next bubble ({runner_up:.2f}) is nearly dark enough to count "
                f"too ({rules.fill_ratio_threshold:.2f})",
                _closeness(distance, margin),
            )
        )
    distance = separation - rules.ambiguity_margin
    if 0.0 <= distance < margin:
        found.append(
            (
                f"it is only just clear of the next bubble ({separation:.2f}; "
                f"needed {rules.ambiguity_margin:.2f})",
                _closeness(distance, margin),
            )
        )
    if not found:
        return None
    reason, closeness = max(found, key=lambda pair: pair[1])
    return reason, closeness


def items_in_result(
    result: ScanResult, template: OmrTemplate, settings: BorderlineSettings
) -> tuple[BorderlineItem, ...]:
    """Every borderline reading on one sheet, closest first."""
    zones: dict[str, Zone] = {zone.id: zone for zone in template.zones}
    found: list[BorderlineItem] = []

    if settings.answers:
        offsets = _question_offsets(template)
        for answer in result.answers:
            zone = zones.get(answer.zone_id)
            if zone is None or answer.status not in _DECIDED:
                continue
            why = _group_reason(
                answer.status,
                answer.top_fill,
                answer.margin,
                template.effective_recognition(zone),
                settings.margin,
            )
            offset = offsets.get((answer.zone_id, answer.number))
            if why is None or offset is None:
                continue
            found.append(
                BorderlineItem(
                    kind=BorderlineKind.ANSWER,
                    zone_id=answer.zone_id,
                    group_key=offset,
                    label=zone.label,
                    question_number=answer.number,
                    value=answer.value,
                    status=answer.status,
                    top_fill=answer.top_fill,
                    margin=answer.margin,
                    confidence=answer.confidence,
                    reason=why[0],
                    closeness=why[1],
                )
            )

    if settings.identity:
        for item in result.fields:
            if item.zone_id == result.identifier_zone_id:
                kind = BorderlineKind.IDENTIFIER
            elif item.zone_id == result.set_code_zone_id:
                kind = BorderlineKind.SET_CODE
            else:
                continue
            zone = zones.get(item.zone_id)
            if zone is None:
                continue
            rules = template.effective_recognition(zone)
            for character in item.characters:
                if character.status not in _DECIDED or character.confidence < rules.min_confidence:
                    continue  # undecided or low-confidence: already a conflict
                why = _group_reason(
                    character.status,
                    character.top_fill,
                    character.margin,
                    rules,
                    settings.margin,
                )
                if why is None:
                    continue
                found.append(
                    BorderlineItem(
                        kind=kind,
                        zone_id=item.zone_id,
                        group_key=character.position,
                        label=item.label,
                        question_number=None,
                        value=character.value,
                        status=character.status,
                        top_fill=character.top_fill,
                        margin=character.margin,
                        confidence=character.confidence,
                        reason=why[0],
                        closeness=why[1],
                    )
                )

    shift = result.print_offset_pitch
    if (
        settings.print_offset
        and not result.refined_to_print
        and settings.offset_from <= shift < settings.offset_to
    ):
        span = settings.offset_to - settings.offset_from
        found.append(
            BorderlineItem(
                kind=BorderlineKind.PRINT_OFFSET,
                zone_id="",
                group_key=WHOLE_FIELD,
                label="Sheet",
                question_number=None,
                value="",
                status="",
                top_fill=0.0,
                margin=0.0,
                confidence=0.0,
                reason=(
                    f"the printing sits {shift:.2f} bubble pitch off its markers "
                    f"(re-registered from {settings.offset_to:.2f})"
                ),
                closeness=_closeness(settings.offset_to - shift, span) if span > 0 else 1.0,
            )
        )

    found.sort(key=lambda entry: -entry.closeness)
    return tuple(found)


def find_borderline(
    database: ProjectDatabase,
    batch_id: str,
    template: OmrTemplate,
    settings: BorderlineSettings | None = None,
) -> tuple[BorderlineSheet, ...]:
    """Every counting sheet of ``batch_id``'s session with a borderline reading.

    Positions that already carry a conflict (of any state but withdrawn) are
    left out. Sheets come closest-first.
    """
    rules = settings or BorderlineSettings()
    population = session_population.population(database, batch_id)
    effective = population.effective
    by_batch: dict[str, set[int]] = {}
    for scan_id in effective:
        owner = population.batch_of.get(scan_id)
        if owner is not None:
            by_batch.setdefault(owner, set()).add(scan_id)

    taken = _conflicted_keys(database, effective)
    sheets: list[BorderlineSheet] = []
    for owner, scan_ids in sorted(by_batch.items()):
        results = batch_store.results_by_scan(database, owner, scan_ids)
        for scan_id, result in results.items():
            items = tuple(
                item
                for item in items_in_result(result, template, rules)
                if (scan_id, *_conflict_key(item)) not in taken
            )
            if items:
                sheets.append(
                    BorderlineSheet(
                        scan_id=scan_id,
                        batch_id=owner,
                        filename=result.source_path.name,
                        identifier=result.identifier_value,
                        items=items,
                    )
                )
    sheets.sort(key=lambda sheet: (-sheet.closest, sheet.filename))
    return tuple(sheets)


def queue_for_review(
    database: ProjectDatabase,
    chosen: Iterable[tuple[BorderlineSheet, BorderlineItem]],
    *,
    reviewer: str,
) -> int:
    """Open a conflict for each chosen item; return how many were opened.

    An item whose position gained a conflict since it was listed is skipped,
    and a withdrawn borderline record on the same position is opened again
    rather than duplicated (the identity ``(batch, scan, type, zone, group)``
    is unique).
    """
    from omr_scanner.services import review_store

    if not reviewer.strip():
        raise ValueError("A reviewer name is required to queue borderline items")
    opened = 0
    with database.session() as session:
        for sheet, item in chosen:
            conflict_type, zone_id, group_key = _conflict_key(item)
            live = session.scalars(
                select(ReviewConflict)
                .where(ReviewConflict.scan_id == sheet.scan_id)
                .where(ReviewConflict.zone_id == zone_id)
                .where(ReviewConflict.group_key == group_key)
                .where(ReviewConflict.state != ConflictState.WITHDRAWN.value)
            ).first()
            if live is not None:
                continue
            row = session.scalars(
                select(ReviewConflict)
                .where(ReviewConflict.batch_id == sheet.batch_id)
                .where(ReviewConflict.scan_id == sheet.scan_id)
                .where(ReviewConflict.conflict_type == conflict_type)
                .where(ReviewConflict.zone_id == zone_id)
                .where(ReviewConflict.group_key == group_key)
            ).first()
            review_store.open_requested_conflict(
                session,
                row,
                batch_id=sheet.batch_id,
                scan_id=sheet.scan_id,
                conflict_type=ConflictType(conflict_type),
                zone_id=zone_id,
                group_key=group_key,
                kind=_field_kind(item),
                label=item.label,
                question_number=item.question_number,
                value=item.value,
                status=item.status,
                confidence=item.confidence,
                top_fill=item.top_fill,
                margin=item.margin,
                detail=f"Borderline: {item.reason}.",
                reviewer=reviewer,
            )
            opened += 1
        session.commit()
    return opened


def _conflict_key(item: BorderlineItem) -> tuple[str, str, int]:
    if item.kind is BorderlineKind.PRINT_OFFSET:
        return (ConflictType.BORDERLINE_ALIGNMENT.value, "", WHOLE_FIELD)
    return (ConflictType.BORDERLINE.value, item.zone_id, item.group_key)


def _field_kind(item: BorderlineItem) -> FieldKind:
    return {
        BorderlineKind.ANSWER: FieldKind.QUESTION,
        BorderlineKind.IDENTIFIER: FieldKind.IDENTIFIER,
        BorderlineKind.SET_CODE: FieldKind.SET_CODE,
        BorderlineKind.PRINT_OFFSET: FieldKind.OTHER,
    }[item.kind]


def _question_offsets(template: OmrTemplate) -> dict[tuple[str, int], int]:
    """``(zone_id, question number) -> group key`` for every question block."""
    offsets: dict[tuple[str, int], int] = {}
    for zone in template.zones:
        field_def = zone.field
        if isinstance(field_def, QuestionBlockFieldDefinition):
            for offset in range(field_def.question_count):
                offsets[(zone.id, field_def.first_question + offset)] = offset
    return offsets


def _conflicted_keys(
    database: ProjectDatabase, scan_ids: frozenset[int]
) -> set[tuple[int, str, str, int]]:
    """``(scan, type, zone, group)`` of every live conflict, mapped to borderline keys.

    A position with *any* live conflict is taken, whatever its type, and so
    is a sheet with a live sheet-scope one (for the print offset).
    """
    taken: set[tuple[int, str, str, int]] = set()
    if not scan_ids:
        return taken
    ordered = sorted(scan_ids)
    with database.session() as session:
        for start in range(0, len(ordered), 500):
            chunk = ordered[start : start + 500]
            rows = session.execute(
                select(
                    ReviewConflict.scan_id,
                    ReviewConflict.conflict_type,
                    ReviewConflict.zone_id,
                    ReviewConflict.group_key,
                )
                .where(ReviewConflict.scan_id.in_(chunk))
                .where(ReviewConflict.state != ConflictState.WITHDRAWN.value)
            ).all()
            for scan_id, conflict_type, zone_id, group_key in rows:
                if ConflictType(conflict_type).scope.value == "sheet":
                    taken.add((scan_id, ConflictType.BORDERLINE_ALIGNMENT.value, "", WHOLE_FIELD))
                else:
                    taken.add((scan_id, ConflictType.BORDERLINE.value, zone_id, group_key))
    return taken


__all__ = [
    "DEFAULT_MARGIN",
    "DEFAULT_OFFSET_FROM",
    "BorderlineItem",
    "BorderlineKind",
    "BorderlineSettings",
    "BorderlineSheet",
    "find_borderline",
    "items_in_result",
    "queue_for_review",
]
