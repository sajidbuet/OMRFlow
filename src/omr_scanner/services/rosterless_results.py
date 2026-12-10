"""Results for an examination that ignores its candidate list.

Purpose:
    When the project's roster mode is :attr:`~omr_scanner.services.roster_mode.RosterMode.NONE`
    there is no attendance list and no reconciliation: every **effective**
    sheet of the scan session is marked on its own and listed in a generated
    result workbook, one per set.

Rules (the examination office's choice when the option was added):
    * Every sheet appears, including one whose Roll No. could not be read
      (listed as ``UNREAD-<sheet id>``, with what was read in Remarks) and
      sheets sharing a Roll No. (each keeps its own row; Remarks says how
      many sheets share it). Nothing about a Roll No. blocks a mark.
    * A mark still needs what any mark needs: a set read from the sheet, a
      verified answer key for that set and no answer still under review.
      A sheet without them is listed with a blank mark and the reason, never
      a guessed one. A sheet with no set at all goes into a separate
      ``SetUnknown`` workbook.
    * Answers, set codes and Roll Nos. are the post-review values
      (:mod:`omr_scanner.services.session_population`), exactly as in the
      roster workflow; nothing is written back to the database except the
      generation's own :class:`~omr_scanner.database.models.GeneratedReport`
      audit row.

What does NOT belong here:
    Qt, and anything about rosters - this module never reads one.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fractions import Fraction
from statistics import median
from typing import TYPE_CHECKING

from sqlalchemy import select

from omr_scanner._version import __version__
from omr_scanner.database.models import BatchScan, GeneratedReport
from omr_scanner.domain.reporting import column_letter, rank_formula, safe_cell_text
from omr_scanner.domain.scoring import ResultStatus
from omr_scanner.recognition.models import UNRESOLVED_CHARACTER
from omr_scanner.services import scoring_store, session_population
from omr_scanner.services.answer_key import plan_for
from omr_scanner.services.scoring import build_candidate_answers, score_sheet
from omr_scanner.services.set_identity import distinct_codes, same_set

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from omr_scanner.database.engine import ProjectDatabase
    from omr_scanner.domain.scoring import ScoreBreakdown
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services.report_store import GenerationOutcome

_LOGGER = logging.getLogger(__name__)

REPORT_CODE = "ALL-SHEETS"
"""The Reports stage's row (and job) code for this kind of result."""
UNREAD_ROLL_PREFIX = "UNREAD-"
UNKNOWN_SET_CODE = "Unknown"
RESULT_SHEET_NAME = "Rollwise"
MERIT_SHEET_NAME = "meritwise"
HEADERS = ("Sl.No.", "Roll No.", "Marks", "Merit", "Remarks", "Scan File")
_MARKS_COLUMN = 3
_MERIT_COLUMN = 4
_HEADER_ROW = 4
_MARK_FORMAT = "0.00"
_CHUNK = 500


@dataclass(frozen=True, slots=True)
class SheetResult:
    """One scanned sheet's mark, or why it has none."""

    scan_id: int
    file_name: str
    roll: str
    """The Roll No. to print: the post-review value, or ``UNREAD-<scan id>``."""
    roll_note: str
    set_code: str
    status: ResultStatus
    score: Fraction | None = None
    reason: str = ""
    breakdown: ScoreBreakdown | None = None
    order: tuple[int, int] = (0, 0)
    """``(batch position in the session, sheet position in its batch)``."""

    @property
    def remarks(self) -> str:
        """Everything an office needs to know about this row, in one cell."""
        return "; ".join(part for part in (self.roll_note, self.reason) if part)


@dataclass(frozen=True, slots=True)
class RosterlessResults:
    """Every effective sheet of a session, marked."""

    sheets: tuple[SheetResult, ...]
    keys: dict[str, scoring_store.StoredKey] = field(default_factory=dict)
    policy: scoring_store.StoredPolicy | None = None

    def set_codes(self) -> tuple[str, ...]:
        """The sets read from the sheets (``UNKNOWN_SET_CODE`` last, if any)."""
        known = distinct_codes(sorted({item.set_code for item in self.sheets if item.set_code}))
        unknown = any(not item.set_code for item in self.sheets)
        return (*known, UNKNOWN_SET_CODE) if unknown else tuple(known)

    def of_set(self, set_code: str) -> tuple[SheetResult, ...]:
        """The sheets of one set, in Roll No. order (unread Roll Nos. last)."""
        if set_code == UNKNOWN_SET_CODE:
            chosen = [item for item in self.sheets if not item.set_code]
        else:
            chosen = [
                item for item in self.sheets
                if item.set_code and same_set(item.set_code, set_code)
            ]
        return tuple(sorted(chosen, key=_roll_order))

    @property
    def scored_count(self) -> int:
        """How many sheets have a mark."""
        return sum(1 for item in self.sheets if item.score is not None)


def _roll_order(item: SheetResult) -> tuple[int, str, tuple[int, int]]:
    unread = item.roll.startswith(UNREAD_ROLL_PREFIX)
    return (1 if unread else 0, item.roll, item.order)


def _sheet_facts(
    database: ProjectDatabase, scan_ids: Sequence[int], batch_order: Sequence[str]
) -> dict[int, tuple[str, tuple[int, int]]]:
    """``scan id -> (file name, order)`` read in bounded chunks."""
    position = {batch: index for index, batch in enumerate(batch_order)}
    found: dict[int, tuple[str, tuple[int, int]]] = {}
    ids = list(scan_ids)
    with database.session() as session:
        for start in range(0, len(ids), _CHUNK):
            rows = session.execute(
                select(
                    BatchScan.scan_id, BatchScan.filename, BatchScan.source_path,
                    BatchScan.batch_id, BatchScan.batch_index,
                ).where(BatchScan.scan_id.in_(ids[start:start + _CHUNK]))
            ).all()
            for scan_id, filename, source, batch_id, index in rows:
                name = filename or (source.replace("\\", "/").rsplit("/", 1)[-1] if source else "")
                found[int(scan_id)] = (name, (position.get(batch_id, len(position)), int(index)))
    return found


def compute(database: ProjectDatabase, batch_id: str, template: OmrTemplate) -> RosterlessResults:
    """Mark every effective sheet of the session ``batch_id`` belongs to."""
    population = session_population.population(database, batch_id)
    effective = population.effective
    plan = plan_for(template)
    results = session_population.results_by_scan(database, population, effective)
    decisions = session_population.effective_answers(database, population, template, effective)
    set_codes = session_population.effective_set_codes(database, population, effective)
    identifiers = session_population.effective_identifiers(database, population, effective)
    keys = scoring_store.verified_keys(database)
    policy = scoring_store.active_policy(database)
    facts = _sheet_facts(database, sorted(effective), population.batch_ids)

    rolls: dict[int, tuple[str, str]] = {}
    for scan_id in effective:
        ident = identifiers.get(scan_id)
        value = (ident.value if ident else "").strip()
        if not value or (ident is not None and ident.unresolved) or UNRESOLVED_CHARACTER in value:
            as_read = (ident.machine_value if ident else "").strip()
            note = (
                f"Roll No. not read (read as '{as_read}')" if as_read else "Roll No. not read"
            )
            rolls[scan_id] = (f"{UNREAD_ROLL_PREFIX}{scan_id}", note)
        else:
            rolls[scan_id] = (value, "")
    shared = Counter(roll for roll, note in rolls.values() if not note)

    sheets: list[SheetResult] = []
    for scan_id in sorted(effective):
        roll, note = rolls[scan_id]
        if not note and shared[roll] > 1:
            note = f"Duplicate Roll No. ({shared[roll]} sheets)"
        found = set_codes.get(scan_id)
        set_code = found.value if found else ""
        result = results.get(scan_id)
        answers = None
        if result is not None:
            decided = decisions.get(scan_id)
            answers = build_candidate_answers(
                result, plan, scan_id=scan_id,
                decided=decided.decided if decided else None,
                unresolved=decided.unresolved_questions if decided else (),
                set_code=set_code,
            )
        stored = keys.get(set_code) if set_code else None
        outcome = score_sheet(roll, answers, stored.key if stored else None, policy.policy, plan)
        name, order = facts.get(scan_id, ("", (0, 0)))
        sheets.append(
            SheetResult(
                scan_id=scan_id, file_name=name, roll=roll, roll_note=note,
                set_code=set_code, status=outcome.status,
                score=outcome.breakdown.final_score if outcome.breakdown else None,
                reason=outcome.describe_blocks() if not outcome.is_scored else "",
                breakdown=outcome.breakdown, order=order,
            )
        )
    by_code = {code: keys[code] for code in keys}
    return RosterlessResults(sheets=tuple(sheets), keys=by_code, policy=policy)


# ----------------------------------------------------------------------
# The workbook
# ----------------------------------------------------------------------
def _write_table(sheet: object, rows: Sequence[SheetResult], title: str, subtitle: str) -> None:
    from omr_scanner.reporting.excel import _bold_font

    ws = sheet
    ws.cell(row=1, column=1, value=safe_cell_text(title)).font = _bold_font(size=13)  # type: ignore[attr-defined]
    ws.cell(row=2, column=1, value=safe_cell_text(subtitle))  # type: ignore[attr-defined]
    for column, header in enumerate(HEADERS, start=1):
        ws.cell(row=_HEADER_ROW, column=column, value=header).font = _bold_font()  # type: ignore[attr-defined]
    first = _HEADER_ROW + 1
    last = max(first, _HEADER_ROW + len(rows))
    marks_letter = column_letter(_MARKS_COLUMN)
    for offset, item in enumerate(rows):
        row = first + offset
        ws.cell(row=row, column=1, value=offset + 1)  # type: ignore[attr-defined]
        ws.cell(row=row, column=2, value=safe_cell_text(item.roll))  # type: ignore[attr-defined]
        if item.score is not None:
            cell = ws.cell(row=row, column=_MARKS_COLUMN, value=float(item.score))  # type: ignore[attr-defined]
            cell.number_format = _MARK_FORMAT
        ws.cell(  # type: ignore[attr-defined]
            row=row, column=_MERIT_COLUMN,
            value=rank_formula(
                marks_column=marks_letter, first_data_row=first, last_data_row=last, row=row
            ),
        )
        ws.cell(row=row, column=5, value=safe_cell_text(item.remarks))  # type: ignore[attr-defined]
        ws.cell(row=row, column=6, value=safe_cell_text(item.file_name))  # type: ignore[attr-defined]
    for column, width in zip(range(1, 7), (8, 16, 10, 10, 60, 32), strict=True):
        ws.column_dimensions[column_letter(column)].width = width  # type: ignore[attr-defined]
    ws.freeze_panes = ws.cell(row=first, column=1)  # type: ignore[attr-defined]


def _merit_order(rows: Sequence[SheetResult]) -> list[SheetResult]:
    scored = [item for item in rows if item.score is not None]
    return sorted(scored, key=lambda item: (-(item.score or 0), item.roll, item.order))


def _write_workbook(
    output_path: Path,
    rows: Sequence[SheetResult],
    *,
    exam_title: str,
    set_code: str,
    provisional: bool,
) -> None:
    from openpyxl import Workbook

    from omr_scanner.reporting.excel import force_recalculation_on_load

    label = f"Set {set_code}" if set_code != UNKNOWN_SET_CODE else "Sheets with no set read"
    note = "candidate list not used - every scanned sheet is listed"
    if provisional:
        note = "PROVISIONAL - " + note
    workbook = Workbook()
    try:
        rollwise = workbook.active
        rollwise.title = RESULT_SHEET_NAME
        _write_table(rollwise, rows, exam_title, f"{label}: {note}")
        merit = workbook.create_sheet(MERIT_SHEET_NAME)
        _write_table(merit, _merit_order(rows), exam_title, f"{label}: merit list ({note})")
        force_recalculation_on_load(workbook)
        workbook.save(output_path)
    finally:
        workbook.close()


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate(
    database: ProjectDatabase,
    batch_id: str,
    template: OmrTemplate,
    *,
    project_name: str,
    exam_name: str = "",
    output_dir: Path,
    computed_by: str = "",
    output_label: str | None = None,
    moment: datetime | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[GenerationOutcome, ...]:
    """Write one result workbook per set read from the session's sheets.

    Every workbook is recorded as a :class:`GeneratedReport` row (success or
    failure), like a roster-based result.
    """
    from omr_scanner.reporting import excel as rx
    from omr_scanner.reporting import statistics_sheets
    from omr_scanner.services import report_store

    moment = moment or datetime.now(UTC)
    scope = report_store.session_scope(database, batch_id)
    marked = compute(database, batch_id, template)
    label = output_label or ("Result_Provisional" if scope.provisional else "Result")
    title = exam_name or project_name
    policy = marked.policy or scoring_store.active_policy(database)

    outcomes: list[GenerationOutcome] = []
    if not marked.sheets:
        return (
            report_store.GenerationOutcome(
                report_id=0, set_code="", report_type="xlsx", status="blocked",
                warnings=("This scan session has no scanned sheets to report on.",),
            ),
        )
    for set_code in marked.set_codes():
        if should_cancel is not None and should_cancel():
            break
        rows = marked.of_set(set_code)
        stored_key = marked.keys.get(set_code) if set_code != UNKNOWN_SET_CODE else None
        if stored_key is None and set_code != UNKNOWN_SET_CODE:
            stored_key = next(
                (value for code, value in marked.keys.items() if same_set(code, set_code)), None
            )
        warnings: list[str] = []
        if scope.provisional:
            warnings.append(report_store.provisional_notice(scope))
        unscored = sum(1 for item in rows if item.score is None)
        if unscored:
            warnings.append(f"{unscored} sheet(s) of this set have no mark; see Remarks.")
        try:
            stem = report_store.timestamped_stem(
                report_store.default_output_stem(project_name, set_code, label), moment
            )
            output_path = report_store.unique_output_path(output_dir, stem, ".xlsx")
            _write_workbook(
                output_path, rows, exam_title=title, set_code=set_code,
                provisional=scope.provisional,
            )
            marks = [item.score for item in rows if item.score is not None]
            maximum = (
                policy.policy.correct_mark * stored_key.key.question_count
                if stored_key is not None else None
            )
            summary = rx.SummaryData(
                project_name=title, set_code=set_code, registered=len(rows),
                present=len(rows), absent=0, scored=len(marks), unresolved=unscored,
                maximum_score=maximum,
                highest_score=max(marks) if marks else None,
                lowest_score=min(marks) if marks else None,
                mean_score=Fraction(sum(marks), len(marks)) if marks else None,
                median_score=Fraction(median(marks)) if marks else None,
                scoring_policy_summary=policy.policy.describe(),
                answer_key_revision=stored_key.revision if stored_key else None,
                generated_at=moment, application_version=__version__,
            )
            rx.add_summary_sheet(output_path, summary)
            if stored_key is not None:
                rx.add_answer_key_sheet(
                    output_path, set_code=set_code, key=stored_key.key,
                    key_id=stored_key.key_id,
                )
            if marks:
                candidates = tuple(
                    statistics_sheets.CandidateQuestionMarks(
                        roll=item.roll, name="",
                        question_marks=(
                            {q.number: q.mark for q in item.breakdown.questions}
                            if item.breakdown else {}
                        ),
                        final_score=item.score,
                    )
                    for item in rows if item.score is not None
                )
                numbers = sorted({n for c in candidates for n in c.question_marks})
                statistics_sheets.add_statistics_sheets(
                    output_path,
                    statistics_sheets.StatisticsData(
                        set_code=set_code, question_numbers=tuple(numbers),
                        candidates=candidates, maximum_score=maximum,
                    ),
                )
            rx.add_processing_log_sheet(
                output_path,
                [
                    rx.ProcessingLogEntry("Candidate list", "Not used (ignored for this exam)"),
                    rx.ProcessingLogEntry("Set", set_code),
                    rx.ProcessingLogEntry("Sheets listed", str(len(rows))),
                    rx.ProcessingLogEntry("Sheets scored", str(len(marks))),
                    rx.ProcessingLogEntry("Sheets without a mark", str(unscored)),
                    rx.ProcessingLogEntry(
                        "Answer key revision", str(stored_key.revision) if stored_key else "-"
                    ),
                    rx.ProcessingLogEntry("Scoring policy revision", str(policy.revision)),
                    rx.ProcessingLogEntry("Generated by", computed_by.strip() or "-"),
                    rx.ProcessingLogEntry("Generated at", moment.isoformat()),
                    rx.ProcessingLogEntry("Application version", __version__),
                    *(rx.ProcessingLogEntry("Warning", text) for text in warnings),
                ],
            )
            digest = _hash(output_path)
        except Exception as exc:
            message = getattr(exc, "user_message", "") or str(exc)
            _LOGGER.warning(
                "Rosterless result failed: set=%s error_type=%s", set_code, type(exc).__name__
            )
            report_id = _record(
                database, set_code=set_code, status="failed", moment=moment,
                computed_by=computed_by, error=message,
            )
            outcomes.append(
                report_store.GenerationOutcome(
                    report_id=report_id, set_code=set_code, report_type="xlsx",
                    status="failed", warnings=(message,),
                )
            )
            continue
        report_id = _record(
            database, set_code=set_code, status="success", moment=moment,
            computed_by=computed_by, output_path=output_path, digest=digest,
            listed=len(rows), scored=len(marks), unresolved=unscored, warnings=warnings,
            key_revision=stored_key.revision if stored_key else 0,
            policy_revision=policy.revision, scope=scope,
        )
        outcomes.append(
            report_store.GenerationOutcome(
                report_id=report_id, set_code=set_code, report_type="xlsx",
                status="success", output_path=output_path, warnings=tuple(warnings),
            )
        )
    _LOGGER.info(
        "Rosterless results generated: sheets=%d scored=%d files=%d",
        len(marked.sheets), marked.scored_count, sum(1 for item in outcomes if item.ok),
    )
    return tuple(outcomes)


def _record(
    database: ProjectDatabase,
    *,
    set_code: str,
    status: str,
    moment: datetime,
    computed_by: str,
    error: str = "",
    output_path: Path | None = None,
    digest: str = "",
    listed: int = 0,
    scored: int = 0,
    unresolved: int = 0,
    warnings: Sequence[str] = (),
    key_revision: int = 0,
    policy_revision: int = 0,
    scope: object | None = None,
) -> int:
    from omr_scanner.services import report_store

    with database.session() as session:
        row = GeneratedReport(
            set_code=set_code[:32], report_type="xlsx", status=status,
            error_message=error, template_path="",
            answer_key_revision=key_revision, policy_revision=policy_revision,
            candidate_count=listed, present_count=listed, scored_count=scored,
            unresolved_count=unresolved,
            warnings_json=json.dumps(list(warnings), ensure_ascii=False),
            output_path=str(output_path) if output_path else "", output_sha256=digest,
            generated_at=moment, generated_by=computed_by.strip(),
            application_version=__version__,
        )
        if status == "success":
            report_store._stamp_scope(database, row, scope, final=False)  # type: ignore[arg-type]
        session.add(row)
        session.flush()
        return int(row.report_id)


__all__ = [
    "HEADERS",
    "REPORT_CODE",
    "UNKNOWN_SET_CODE",
    "UNREAD_ROLL_PREFIX",
    "RosterlessResults",
    "SheetResult",
    "compute",
    "generate",
]
