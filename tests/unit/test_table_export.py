"""The Attendance view export: CSV and Excel, text kept as text."""

from __future__ import annotations

import csv

import openpyxl
import pytest

from omr_scanner.errors import ReportingError
from omr_scanner.services.table_export import export_table

HEADERS = ("Status", "Candidate ID", "Name")
ROWS = [("! Absent but script found", "170504", "=HYPERLINK(1)"), ("⚠ Missing", "0012", "")]


def test_csv_round_trips_and_neutralises_formulas(tmp_path):
    path = export_table(tmp_path / "view.csv", HEADERS, ROWS)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == list(HEADERS)
    assert rows[1] == ["! Absent but script found", "170504", "'=HYPERLINK(1)"]
    assert rows[2][1] == "0012"  # leading zero kept


def test_xlsx_keeps_text_as_text(tmp_path):
    path = export_table(tmp_path / "view.xlsx", HEADERS, ROWS)
    sheet = openpyxl.load_workbook(path).active
    assert [c.value for c in sheet[1]] == list(HEADERS)
    assert sheet["C2"].value == "=HYPERLINK(1)"
    assert sheet["C2"].data_type == "s"
    assert sheet["B3"].value == "0012"
    assert sheet.freeze_panes == "A2"


def test_no_suffix_means_csv(tmp_path):
    assert export_table(tmp_path / "view", HEADERS, ROWS).suffix == ".csv"


def test_other_suffixes_are_refused(tmp_path):
    with pytest.raises(ReportingError):
        export_table(tmp_path / "view.pdf", HEADERS, ROWS)
