"""Question Statistics and Mark Distribution sheets (reporting.statistics_sheets)."""

from __future__ import annotations

import re
from fractions import Fraction
from typing import TYPE_CHECKING

import openpyxl
import pytest

from omr_scanner.reporting.statistics_sheets import (
    MARK_DISTRIBUTION_SHEET_NAME,
    QUESTION_STATISTICS_SHEET_NAME,
    CandidateQuestionMarks,
    StatisticsData,
    add_statistics_sheets,
    mark_bins,
)

if TYPE_CHECKING:
    from pathlib import Path

# Functions newer than Excel 2007 must be stored with this prefix, or Excel
# shows #NAME? (verified against Excel for RANK.EQ).
_EXCEL_2010_FUNCTIONS = ("RANK.EQ", "MODE.SNGL", "STDEV.S")
_ALLOWED_FUNCTIONS = {
    "COUNT", "AVERAGE", "MEDIAN", "MIN", "MAX", "IF", "IFERROR", "COUNTIFS",
    "_xlfn.MODE.SNGL", "_xlfn.STDEV.S",
}


def _data(marks: list[tuple[str, list[int], int]], maximum: int | None = 4) -> StatisticsData:
    return StatisticsData(
        set_code="A",
        question_numbers=(1, 2, 3, 4),
        candidates=tuple(
            CandidateQuestionMarks(
                roll=roll, name=f"Name {roll}",
                question_marks={n + 1: Fraction(value) for n, value in enumerate(row)},
                final_score=Fraction(total),
            )
            for roll, row, total in marks
        ),
        maximum_score=Fraction(maximum) if maximum is not None else None,
    )


@pytest.fixture
def workbook_path(tmp_path: Path) -> Path:
    path = tmp_path / "report.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "Rollwise"
    book.save(path)
    return path


def _formulas(sheet) -> list[str]:
    return [
        cell.value for row in sheet.iter_rows() for cell in row
        if isinstance(cell.value, str) and cell.value.startswith("=")
    ]


class TestMarkBins:
    def test_covers_zero_to_maximum_in_round_steps(self):
        bins = mark_bins([Fraction(37), Fraction(26), Fraction(100)], Fraction(100))
        assert bins[0] == (0, 10)
        assert bins[-1] == (90, 100)
        assert len(bins) == 10

    def test_negative_marks_extend_the_range_below_zero(self):
        bins = mark_bins([Fraction(-14), Fraction(100)], Fraction(100))
        assert bins[0][0] <= -14
        assert bins[-1][1] >= 100
        assert len(bins) <= 10

    def test_every_mark_falls_in_exactly_one_bin(self):
        marks = [Fraction(value, 4) for value in range(-10, 41)]
        bins = mark_bins(marks, Fraction(10))
        for mark in marks:
            hits = [
                index for index, (low, high) in enumerate(bins)
                if low <= mark < high or (index == len(bins) - 1 and mark == high)
            ]
            assert len(hits) == 1, mark

    def test_no_marks_no_bins(self):
        assert mark_bins([], Fraction(10)) == ()


class TestSheets:
    def test_both_sheets_are_added_with_a_chart(self, workbook_path: Path):
        add_statistics_sheets(
            workbook_path,
            _data([("1", [1, 1, 0, 1], 3), ("2", [1, 0, 0, 1], 2), ("3", [1, 1, 1, 1], 4)]),
        )
        book = openpyxl.load_workbook(workbook_path)
        try:
            assert QUESTION_STATISTICS_SHEET_NAME in book.sheetnames
            assert MARK_DISTRIBUTION_SHEET_NAME in book.sheetnames
            assert len(book[MARK_DISTRIBUTION_SHEET_NAME]._charts) == 1
        finally:
            book.close()

    def test_question_statistics_are_formulas_over_the_candidate_rows(
        self, workbook_path: Path
    ):
        add_statistics_sheets(
            workbook_path, _data([("1", [1, 1, 0, 1], 3), ("2", [1, 0, 0, 1], 2)])
        )
        book = openpyxl.load_workbook(workbook_path)
        try:
            sheet = book[QUESTION_STATISTICS_SHEET_NAME]
            labels = [sheet.cell(row=row, column=1).value for row in range(4, 8)]
            assert labels == ["Candidates (N)", "Mean", "Median", "Mode"]
            # Q1 is column C; the candidate rows follow the header at row 9.
            assert sheet["C5"].value == '=IF(COUNT(C10:C11)=0,"",AVERAGE(C10:C11))'
            assert sheet["C6"].value == '=IF(COUNT(C10:C11)=0,"",MEDIAN(C10:C11))'
            assert sheet["C7"].value == '=IFERROR(_xlfn.MODE.SNGL(C10:C11),"No mode")'
            assert sheet["C10"].value == 1
            assert sheet["G10"].value == 3  # final mark
        finally:
            book.close()

    def test_only_excel_supported_functions_are_used(self, workbook_path: Path):
        add_statistics_sheets(
            workbook_path, _data([("1", [1, 1, 0, 1], 3), ("2", [1, 0, 0, 1], 2)])
        )
        book = openpyxl.load_workbook(workbook_path)
        try:
            formulas = _formulas(book[QUESTION_STATISTICS_SHEET_NAME]) + _formulas(
                book[MARK_DISTRIBUTION_SHEET_NAME]
            )
        finally:
            book.close()
        assert formulas
        for formula in formulas:
            for name in re.findall(r"([A-Za-z_][A-Za-z0-9_.]*)\(", formula):
                assert name in _ALLOWED_FUNCTIONS, (name, formula)
            for name in _EXCEL_2010_FUNCTIONS:
                assert re.search(rf"(?<!_xlfn\.){re.escape(name)}\(", formula) is None, formula

    def test_frequency_counts_reference_the_final_marks(self, workbook_path: Path):
        add_statistics_sheets(
            workbook_path, _data([("1", [1, 1, 0, 1], 3), ("2", [1, 0, 0, 1], 2)])
        )
        book = openpyxl.load_workbook(workbook_path)
        try:
            counts = [
                formula for formula in _formulas(book[MARK_DISTRIBUTION_SHEET_NAME])
                if formula.startswith("=COUNTIFS(")
            ]
        finally:
            book.close()
        assert counts
        assert all("'Question Statistics'!$G$10:$G$11" in formula for formula in counts)
        assert '"<="' in counts[-1]  # the last bin includes its upper edge
        assert all('"<"&' in formula for formula in counts[:-1])

    def test_no_scored_candidates_writes_a_note_not_formulas(self, workbook_path: Path):
        add_statistics_sheets(workbook_path, _data([]))
        book = openpyxl.load_workbook(workbook_path)
        try:
            assert not _formulas(book[QUESTION_STATISTICS_SHEET_NAME])
            assert not _formulas(book[MARK_DISTRIBUTION_SHEET_NAME])
        finally:
            book.close()
