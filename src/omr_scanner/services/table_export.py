"""Write a table the operator is looking at to CSV or Excel.

What is exported is exactly what is shown - the same columns, the same rows,
in the same order - so the file can be handed to whoever must chase the
exceptions without anyone re-deriving them.

Cell text is written as *text*: a value beginning with ``=`` is never turned
into a spreadsheet formula, in either format.
"""

from __future__ import annotations

import csv
import logging
from typing import TYPE_CHECKING

from omr_scanner.errors import ReportingError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence
    from pathlib import Path

_LOGGER = logging.getLogger(__name__)

CSV_SUFFIX = ".csv"
EXCEL_SUFFIX = ".xlsx"
SUPPORTED_SUFFIXES = (CSV_SUFFIX, EXCEL_SUFFIX)

_FORMULA_PREFIXES = ("=", "+", "@")
"""A CSV cell starting with one of these is read as a formula by Excel. ``-``
is left alone: it starts negative numbers and the ``-`` placeholder."""

MAX_COLUMN_WIDTH = 60


def _csv_safe(value: str) -> str:
    """Keep a spreadsheet from evaluating a CSV cell as a formula."""
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


def export_table(
    path: Path,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    sheet_title: str = "Attendance",
) -> Path:
    """Write ``headers`` and ``rows`` to ``path`` as CSV or XLSX.

    Args:
        path: Destination. Its suffix chooses the format; no suffix means CSV.
        headers: The column headings.
        rows: The cells, row by row, as display text.
        sheet_title: The worksheet name, for Excel.

    Returns:
        The path written.

    Raises:
        ReportingError: The suffix is unsupported or the file could not be
            written (open in Excel, read-only folder, ...).
    """
    destination = path if path.suffix else path.with_suffix(CSV_SUFFIX)
    suffix = destination.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ReportingError(
            f"Unsupported export suffix {suffix!r}",
            user_message="Choose a .csv or .xlsx file name.",
        )
    try:
        if suffix == CSV_SUFFIX:
            # UTF-8 with a BOM so Excel shows Bengali names and the status
            # glyphs correctly when the file is double-clicked.
            with destination.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(list(headers))
                writer.writerows([_csv_safe(cell) for cell in row] for row in rows)
        else:
            _write_xlsx(destination, headers, rows, sheet_title)
    except OSError as exc:
        raise ReportingError(
            f"Table export failed: {exc}",
            user_message=(
                f"'{destination.name}' could not be written. If it is open in "
                "Excel, close it and try again; otherwise choose another folder."
            ),
        ) from exc
    _LOGGER.info("Table exported: rows=%d format=%s", len(rows), suffix.lstrip("."))
    return destination


def _write_xlsx(
    path: Path,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    sheet_title: str,
) -> None:
    """One worksheet: bold frozen heading row, filters, sensible widths."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (sheet_title or "Sheet")[:31]
    for column, heading in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=column, value=heading)
        cell.font = Font(bold=True)
    widths = [len(heading) for heading in headers]
    for row_index, row in enumerate(rows, start=2):
        for column, value in enumerate(row, start=1):
            cell = sheet.cell(row=row_index, column=column, value=value)
            cell.data_type = "s"  # text, never a formula
            if column <= len(widths):
                widths[column - 1] = max(widths[column - 1], len(value))
    for column, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = min(
            width + 2, MAX_COLUMN_WIDTH
        )
    sheet.freeze_panes = "A2"
    if headers:
        sheet.auto_filter.ref = (
            f"A1:{get_column_letter(len(headers))}{max(len(rows) + 1, 1)}"
        )
    workbook.save(path)


__all__ = ["CSV_SUFFIX", "EXCEL_SUFFIX", "SUPPORTED_SUFFIXES", "export_table"]
