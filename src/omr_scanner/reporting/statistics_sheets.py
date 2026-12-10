"""Question-wise statistics and the mark distribution, as live Excel formulas.

Purpose:
    Two sheets added to every generated result workbook:

    * **Question Statistics** - one row per scored candidate with the mark
      each question contributed, and above it the Mean, Median and Mode of
      every question (and of the final mark) as formulas over those rows.
    * **Mark Distribution** - summary statistics of the final marks, a
      frequency table whose counts are ``COUNTIFS`` formulas, and a native
      Excel column chart (histogram) drawn from that table.

Why formulas rather than numbers:
    An office may correct a mark by hand after export; formulas keep every
    statistic in step with the cells they summarise. Only the per-candidate
    inputs (each question's mark and the final mark) are values - they come
    from the same stored results and scoring function as the Rollwise marks.

Excel compatibility:
    Only functions Microsoft Excel 2010 and later evaluate natively are used:
    ``COUNT``, ``AVERAGE``, ``MEDIAN``, ``MIN``, ``MAX``, ``IF``, ``IFERROR``,
    ``COUNTIFS``, and the Excel 2010 functions ``MODE.SNGL`` and ``STDEV.S``.
    The latter two are stored as ``_xlfn.MODE.SNGL`` / ``_xlfn.STDEV.S``,
    which is how the file format spells functions newer than Excel 2007 -
    see :data:`omr_scanner.domain.reporting.EXCEL_2010_FUNCTION_PREFIX`. No
    dynamic-array function (``FILTER``, ``SORT``, ``UNIQUE``, ``LET``) is used.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from omr_scanner.domain.reporting import EXCEL_2010_FUNCTION_PREFIX, safe_cell_text
from omr_scanner.domain.scoring import format_mark

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

QUESTION_STATISTICS_SHEET_NAME = "Question Statistics"
MARK_DISTRIBUTION_SHEET_NAME = "Mark Distribution"

_MARK_FORMAT = "0.00"
_TARGET_BIN_COUNT = 10
_XLFN = EXCEL_2010_FUNCTION_PREFIX

# Question Statistics layout (1-based rows / columns).
_STAT_LABELS = ("Candidates (N)", "Mean", "Median", "Mode")
_STAT_FIRST_ROW = 4
_MATRIX_HEADER_ROW = _STAT_FIRST_ROW + len(_STAT_LABELS) + 1
_MATRIX_FIRST_ROW = _MATRIX_HEADER_ROW + 1
_FIRST_QUESTION_COLUMN = 3  # A: Roll No., B: Name


@dataclass(frozen=True, slots=True)
class CandidateQuestionMarks:
    """One scored candidate: each question's signed contribution and the final mark."""

    roll: str
    name: str
    question_marks: dict[int, Fraction]
    final_score: Fraction


@dataclass(frozen=True, slots=True)
class StatisticsData:
    """Everything the two sheets are built from, already decided by the caller."""

    set_code: str
    question_numbers: tuple[int, ...]
    candidates: tuple[CandidateQuestionMarks, ...]
    maximum_score: Fraction | None = None


def _range_formulas(cells: str) -> tuple[str, str, str, str]:
    """``(N, mean, median, mode)`` formulas over ``cells``, blank when empty."""
    return (
        f"=COUNT({cells})",
        f'=IF(COUNT({cells})=0,"",AVERAGE({cells}))',
        f'=IF(COUNT({cells})=0,"",MEDIAN({cells}))',
        f'=IFERROR({_XLFN}MODE.SNGL({cells}),"No mode")',
    )


def mark_bins(
    marks: Sequence[Fraction], maximum: Fraction | None
) -> tuple[tuple[Fraction, Fraction], ...]:
    """Equal-width bins covering every mark, about ten of them, with round edges.

    The range runs from ``min(0, lowest mark)`` to the maximum possible score
    (or the highest mark, when that is higher or the maximum is unknown); the
    width is the smallest 1, 2 or 5 x 10^k giving at most ten bins. Each bin
    is ``[lower, upper)`` except the last, which also holds its upper edge.
    """
    if not marks:
        return ()
    low = Fraction(math.floor(min(Fraction(0), min(marks))))
    high = max(marks)
    if maximum is not None and maximum > high:
        high = maximum
    if high <= low:
        high = low + 1
    span = high - low
    raw = span / _TARGET_BIN_COUNT
    exponent = math.floor(math.log10(raw)) if raw > 0 else 0
    width = Fraction(10) ** exponent
    for factor in (1, 2, 5, 10):
        candidate = Fraction(10) ** exponent * factor
        if span / candidate <= _TARGET_BIN_COUNT:
            width = candidate
            break
    low = Fraction(math.floor(low / width)) * width
    count = max(1, math.ceil((high - low) / width))
    return tuple((low + width * index, low + width * (index + 1)) for index in range(count))


def _edge(value: Fraction) -> str:
    """A bin edge for a label: ``20``, not ``20.00``; fractions as marks."""
    return str(value.numerator) if value.denominator == 1 else format_mark(value)


def _number(value: Fraction) -> float | int:
    return int(value) if value.denominator == 1 else float(value)


def add_statistics_sheets(
    output_path: Path,
    data: StatisticsData,
    *,
    question_sheet_name: str = QUESTION_STATISTICS_SHEET_NAME,
    distribution_sheet_name: str = MARK_DISTRIBUTION_SHEET_NAME,
) -> None:
    """Add (or replace) the Question Statistics and Mark Distribution sheets.

    The names can be given so a combined (all-sets) result carries one pair per set.
    """
    from omr_scanner.reporting.excel import (
        _bold_font,
        _open_for_writing,
        force_recalculation_on_load,
    )

    workbook = _open_for_writing(output_path)
    try:
        for name in (question_sheet_name, distribution_sheet_name):
            if name in workbook.sheetnames:
                del workbook[name]
        final_range = _write_question_statistics(
            workbook.create_sheet(question_sheet_name), data, _bold_font
        )
        _write_mark_distribution(
            workbook.create_sheet(distribution_sheet_name), data, final_range, _bold_font
        )
        force_recalculation_on_load(workbook)
        workbook.save(output_path)
    finally:
        workbook.close()


def _write_question_statistics(sheet: Any, data: StatisticsData, bold: Any) -> str | None:
    """Fill the Question Statistics sheet; return the final-mark range, if any."""
    from openpyxl.utils import get_column_letter

    sheet.cell(
        row=1, column=1, value=f"Question-wise statistics - Set {data.set_code}"
    ).font = bold(size=13)
    sheet.cell(
        row=2, column=1,
        value=(
            "Each question's mark per scored candidate (negative = penalty). "
            "Statistics are formulas over the rows below. Absent and unscored "
            "candidates are not included."
        ),
    )
    if not data.candidates or not data.question_numbers:
        sheet.cell(row=_STAT_FIRST_ROW, column=1, value="No scored candidates.")
        return None

    last_row = _MATRIX_FIRST_ROW + len(data.candidates) - 1
    final_column = _FIRST_QUESTION_COLUMN + len(data.question_numbers)

    # Matrix header and rows.
    headers = ["Roll No.", "Name", *(f"Q{n}" for n in data.question_numbers), "Final mark"]
    for column, text in enumerate(headers, start=1):
        sheet.cell(row=_MATRIX_HEADER_ROW, column=column, value=text).font = bold()
    for offset, candidate in enumerate(data.candidates):
        row = _MATRIX_FIRST_ROW + offset
        sheet.cell(row=row, column=1, value=candidate.roll)
        sheet.cell(row=row, column=2, value=safe_cell_text(candidate.name))
        for index, number in enumerate(data.question_numbers):
            mark = candidate.question_marks.get(number)
            if mark is not None:
                cell = sheet.cell(
                    row=row, column=_FIRST_QUESTION_COLUMN + index, value=_number(mark)
                )
                cell.number_format = _MARK_FORMAT
        cell = sheet.cell(row=row, column=final_column, value=_number(candidate.final_score))
        cell.number_format = _MARK_FORMAT

    # Statistic rows: one formula per question column and the final mark.
    sheet.cell(row=_STAT_FIRST_ROW - 1, column=1, value="Statistic").font = bold()
    for column in range(_FIRST_QUESTION_COLUMN, final_column + 1):
        sheet.cell(
            row=_STAT_FIRST_ROW - 1, column=column,
            value=sheet.cell(row=_MATRIX_HEADER_ROW, column=column).value,
        ).font = bold()
        letter = get_column_letter(column)
        cells = f"{letter}{_MATRIX_FIRST_ROW}:{letter}{last_row}"
        for offset, formula in enumerate(_range_formulas(cells)):
            cell = sheet.cell(row=_STAT_FIRST_ROW + offset, column=column, value=formula)
            if offset:
                cell.number_format = _MARK_FORMAT
    for offset, label in enumerate(_STAT_LABELS):
        sheet.cell(row=_STAT_FIRST_ROW + offset, column=1, value=label).font = bold()

    sheet.column_dimensions["A"].width = 16
    sheet.column_dimensions["B"].width = 28
    for column in range(_FIRST_QUESTION_COLUMN, final_column):
        sheet.column_dimensions[get_column_letter(column)].width = 8
    sheet.column_dimensions[get_column_letter(final_column)].width = 12
    sheet.freeze_panes = sheet.cell(row=_MATRIX_FIRST_ROW, column=_FIRST_QUESTION_COLUMN)

    letter = get_column_letter(final_column)
    title = str(sheet.title).replace("'", "''")
    return f"'{title}'!${letter}${_MATRIX_FIRST_ROW}:${letter}${last_row}"


def _write_mark_distribution(
    sheet: Any, data: StatisticsData, marks: str | None, bold: Any
) -> None:
    """Fill the Mark Distribution sheet: statistics, frequency table, histogram."""
    from openpyxl.chart import BarChart, Reference

    sheet.cell(
        row=1, column=1, value=f"Mark distribution - Set {data.set_code}"
    ).font = bold(size=13)
    if marks is None:
        sheet.cell(row=3, column=1, value="No scored candidates.")
        return

    statistics: list[tuple[str, str | float | int | None]] = [
        ("Candidates (N)", f"=COUNT({marks})"),
        ("Mean", f"=AVERAGE({marks})"),
        ("Median", f"=MEDIAN({marks})"),
        ("Mode", f'=IFERROR({_XLFN}MODE.SNGL({marks}),"No mode")'),
        ("Standard deviation", f'=IF(COUNT({marks})>1,{_XLFN}STDEV.S({marks}),"")'),
        ("Lowest", f"=MIN({marks})"),
        ("Highest", f"=MAX({marks})"),
        (
            "Maximum possible",
            _number(data.maximum_score) if data.maximum_score is not None else "N/A",
        ),
    ]
    first_stat = 3
    for offset, (label, value) in enumerate(statistics):
        sheet.cell(row=first_stat + offset, column=1, value=label).font = bold()
        cell = sheet.cell(row=first_stat + offset, column=2, value=value)
        if offset:
            cell.number_format = _MARK_FORMAT
    count_cell = f"$B${first_stat}"

    header_row = first_stat + len(statistics) + 1
    for column, text in enumerate(
        ("From (>=)", "To (<)", "Marks", "Candidates", "Percent"), start=1
    ):
        sheet.cell(row=header_row, column=column, value=text).font = bold()

    bins = mark_bins([item.final_score for item in data.candidates], data.maximum_score)
    first_bin = header_row + 1
    for index, (lower, upper) in enumerate(bins):
        row = first_bin + index
        last = index == len(bins) - 1
        sheet.cell(row=row, column=1, value=_number(lower))
        sheet.cell(row=row, column=2, value=_number(upper))
        sheet.cell(
            row=row, column=3,
            value=f"{_edge(lower)} to {_edge(upper)}"
            if last
            else f"{_edge(lower)} to <{_edge(upper)}",
        )
        upper_test = '"<="' if last else '"<"'
        sheet.cell(
            row=row, column=4,
            value=f'=COUNTIFS({marks},">="&A{row},{marks},{upper_test}&B{row})',
        )
        percent = sheet.cell(
            row=row, column=5, value=f'=IF({count_cell}=0,"",D{row}/{count_cell})'
        )
        percent.number_format = "0.0%"
    last_bin = first_bin + len(bins) - 1
    sheet.cell(
        row=last_bin + 1, column=1,
        value=(
            "Each range includes its lower edge and excludes its upper edge; "
            "the last range includes both."
        ),
    )

    chart = BarChart()
    chart.type = "col"
    chart.title = f"Mark distribution - Set {data.set_code}"
    chart.y_axis.title = "Candidates"
    chart.x_axis.title = "Marks"
    # Titles beside the plot, not drawn over it (openpyxl leaves overlay unset).
    for title in (chart.title, chart.y_axis.title, chart.x_axis.title):
        title.overlay = False
    chart.gapWidth = 10
    chart.varyColors = False  # one colour for every bar - it is one series
    chart.legend = None
    # openpyxl marks axes deleted unless told otherwise; Excel then hides them.
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    # Counts are whole numbers: no 0.5 ticks on a small cohort.
    chart.y_axis.scaling.min = 0
    chart.y_axis.number_format = "0"
    chart.y_axis.majorUnit = max(1, math.ceil(len(data.candidates) / 10))
    chart.add_data(
        Reference(sheet, min_col=4, min_row=header_row, max_row=last_bin), titles_from_data=True
    )
    chart.set_categories(Reference(sheet, min_col=3, min_row=first_bin, max_row=last_bin))
    chart.width = 18
    chart.height = 9
    sheet.add_chart(chart, "G3")

    for letter, width in (("A", 20), ("B", 12), ("C", 14), ("D", 12), ("E", 10)):
        sheet.column_dimensions[letter].width = width
