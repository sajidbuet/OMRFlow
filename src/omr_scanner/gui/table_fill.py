"""Fill a large ``QTableWidget`` without freezing the window.

``setItem`` on a column whose header is *Resize to contents* re-measures that
column every time - quadratic in the rows. Five thousand candidates took
minutes and looked like a hang. :func:`bulk_fill` fixes the columns while rows
are written and measures them once afterwards, from a sample of rows.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QHeaderView, QTableWidget

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterator

RESIZE_PRECISION_ROWS = 200
"""Rows sampled when sizing a column to its contents (Qt's default is 1000)."""


@contextmanager
def bulk_fill(table: QTableWidget) -> Iterator[None]:
    """Write many rows into ``table``; its columns are sized once, at the end.

    Each column's resize mode is restored afterwards, so a table that sizes
    its columns to their contents still does - measured once, not per cell.
    """
    header = table.horizontalHeader()
    modes = [header.sectionResizeMode(index) for index in range(header.count())]
    for index, mode in enumerate(modes):
        if mode == QHeaderView.ResizeMode.ResizeToContents:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
    header.setResizeContentsPrecision(RESIZE_PRECISION_ROWS)
    table.setUpdatesEnabled(False)
    try:
        yield
    finally:
        table.setUpdatesEnabled(True)
        for index, mode in enumerate(modes):
            header.setSectionResizeMode(index, mode)


__all__ = ["RESIZE_PRECISION_ROWS", "bulk_fill"]
