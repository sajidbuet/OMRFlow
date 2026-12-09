"""Resolve > Borderline...: list readings close to a threshold, queue chosen ones.

Optional checking (0.1.1-alpha.3). The operator sets how close counts and
what to look at, presses *Find*, ticks the items worth a look, and adds them to
the queue as *Borderline (requested)* items - resolved like any other.

The dialog holds no database: the page hands it a ``search`` and a ``queue``
callable (:mod:`omr_scanner.services.borderline` behind them). The search runs
on a worker thread, because it decodes every stored result of the session.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.gui.ui_scale import scale_layout
from omr_scanner.services.borderline import (
    DEFAULT_MARGIN,
    DEFAULT_OFFSET_FROM,
    BorderlineItem,
    BorderlineSettings,
    BorderlineSheet,
)
from omr_scanner.services.recognition_settings import DEFAULT_REFINE_THRESHOLD_PITCH

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence

_LOGGER = logging.getLogger(__name__)

COLUMNS = ("File", "Student ID", "Where", "Read as", "Why")
MAX_ROWS = 5000
"""Rows listed at most; a margin wide enough to exceed it is not a short list."""

class _SearchWorker(QThread):
    """Runs the search off the GUI thread."""

    found = Signal(object)

    def __init__(
        self,
        search: Callable[[BorderlineSettings], Sequence[BorderlineSheet]],
        settings: BorderlineSettings,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._search = search
        self._settings = settings

    def run(self) -> None:
        try:
            self.found.emit(tuple(self._search(self._settings)))
        except Exception as exc:
            _LOGGER.exception("Borderline search failed")
            self.found.emit(f"The search failed: {exc}")


class BorderlineDialog(QDialog):
    """Find borderline readings in the session, and queue the ones ticked."""

    def __init__(
        self,
        *,
        search: Callable[[BorderlineSettings], Sequence[BorderlineSheet]],
        queue: Callable[[list[tuple[BorderlineSheet, BorderlineItem]]], int],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("borderlineDialog")
        self.setWindowTitle("Borderline readings")
        self._search = search
        self._queue = queue
        self._rows: list[tuple[BorderlineSheet, BorderlineItem]] = []
        self._worker: _SearchWorker | None = None
        self.queued = 0

        layout = QVBoxLayout(self)
        scale_layout(layout, spacing=8)
        intro = QLabel(
            "Values the machine decided, but close to a threshold. Nothing here "
            "is in the queue until you tick it and press <b>Add to queue</b>; "
            "added items are resolved like any other."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.margin_spin = QDoubleSpinBox()
        self.margin_spin.setObjectName("borderlineMargin")
        self.margin_spin.setRange(0.01, 0.20)
        self.margin_spin.setSingleStep(0.01)
        self.margin_spin.setDecimals(2)
        self.margin_spin.setValue(DEFAULT_MARGIN)
        self.margin_spin.setToolTip(
            "How close, in fill ratio, to the template's fill, blank or separation "
            "threshold a reading must be to be listed"
        )
        form.addRow("Margin (fill ratio)", self.margin_spin)
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setObjectName("borderlineOffsetFrom")
        self.offset_spin.setRange(0.0, DEFAULT_REFINE_THRESHOLD_PITCH)
        self.offset_spin.setSingleStep(0.01)
        self.offset_spin.setDecimals(2)
        self.offset_spin.setValue(DEFAULT_OFFSET_FROM)
        self.offset_spin.setToolTip(
            "List sheets whose printing was offset from its markers by at least this "
            f"many bubble pitches (from {DEFAULT_REFINE_THRESHOLD_PITCH:.2f} the sheet "
            "is re-registered automatically)"
        )
        form.addRow("Print offset from (pitch)", self.offset_spin)
        layout.addLayout(form)

        kinds = QHBoxLayout()
        self.answers_check = QCheckBox("Answers")
        self.identity_check = QCheckBox("Student ID and set code")
        self.offset_check = QCheckBox("Print offset")
        for box in (self.answers_check, self.identity_check, self.offset_check):
            box.setChecked(True)
            kinds.addWidget(box)
        kinds.addStretch(1)
        self.find_button = QPushButton("Find")
        self.find_button.setObjectName("borderlineFindButton")
        self.find_button.clicked.connect(self.search)
        kinds.addWidget(self.find_button)
        layout.addLayout(kinds)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("borderlineTable")
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.itemChanged.connect(lambda _item: self._refresh_buttons())
        layout.addWidget(self.table, stretch=1)

        picks = QHBoxLayout()
        self.all_button = QPushButton("Tick all")
        self.all_button.clicked.connect(lambda: self._tick_all(True))
        self.none_button = QPushButton("Tick none")
        self.none_button.clicked.connect(lambda: self._tick_all(False))
        picks.addWidget(self.all_button)
        picks.addWidget(self.none_button)
        self.status_label = QLabel("Press Find to search this scan session.")
        self.status_label.setObjectName("borderlineStatus")
        self.status_label.setWordWrap(True)
        picks.addWidget(self.status_label, stretch=1)
        layout.addLayout(picks)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.queue_button = QPushButton("Add to queue")
        self.queue_button.setObjectName("borderlineQueueButton")
        buttons.addButton(self.queue_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.queue_button.clicked.connect(self.add_ticked)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(900, 600)
        self._refresh_buttons()

    # ------------------------------------------------------------------
    def settings(self) -> BorderlineSettings:
        """What the controls ask for."""
        return BorderlineSettings(
            margin=self.margin_spin.value(),
            offset_from=self.offset_spin.value(),
            answers=self.answers_check.isChecked(),
            identity=self.identity_check.isChecked(),
            print_offset=self.offset_check.isChecked(),
        )

    def search(self) -> None:
        """Search in the background; the table fills when it finishes."""
        if self._worker is not None and self._worker.isRunning():
            return
        self.find_button.setEnabled(False)
        self.status_label.setText("Searching the scan session...")
        worker = _SearchWorker(self._search, self.settings(), self)
        worker.found.connect(self.show_results)
        self._worker = worker
        worker.start()

    def show_results(self, outcome: object) -> None:
        """Fill the table with the search's sheets (or show why it failed)."""
        self.find_button.setEnabled(True)
        if isinstance(outcome, str):
            self.status_label.setText(outcome)
            return
        sheets: Sequence[BorderlineSheet] = outcome  # type: ignore[assignment]
        rows = [(sheet, item) for sheet in sheets for item in sheet.items]
        shown = rows[:MAX_ROWS]
        self._rows = shown
        self.table.blockSignals(True)
        self.table.setRowCount(len(shown))
        for row, (sheet, item) in enumerate(shown):
            first = QTableWidgetItem(sheet.filename)
            first.setFlags(first.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            first.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, first)
            self.table.setItem(row, 1, QTableWidgetItem(sheet.identifier))
            self.table.setItem(row, 2, QTableWidgetItem(item.where))
            self.table.setItem(row, 3, QTableWidgetItem(item.value or "(blank)"))
            self.table.setItem(row, 4, QTableWidgetItem(item.reason))
        self.table.blockSignals(False)
        more = (
            f" Showing the closest {MAX_ROWS}; narrow the margin to see the rest."
            if len(rows) > MAX_ROWS
            else ""
        )
        self.status_label.setText(
            f"{len(rows)} reading(s) on {len(sheets)} sheet(s), closest first.{more}"
            if rows
            else "Nothing borderline with these settings."
        )
        self._refresh_buttons()

    def ticked(self) -> list[tuple[BorderlineSheet, BorderlineItem]]:
        """The rows the operator ticked."""
        return [
            self._rows[row]
            for row in range(self.table.rowCount())
            if (cell := self.table.item(row, 0)) is not None
            and cell.checkState() == Qt.CheckState.Checked
        ]

    def add_ticked(self) -> None:
        """Queue the ticked items and close."""
        chosen = self.ticked()
        if not chosen:
            return
        self.queued = self._queue(chosen)
        self.accept()

    def _tick_all(self, on: bool) -> None:
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            if cell is not None:
                cell.setCheckState(state)
        self.table.blockSignals(False)
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        count = len(self.ticked())
        self.queue_button.setEnabled(count > 0)
        self.queue_button.setText(f"Add {count} to queue" if count else "Add to queue")
        has_rows = self.table.rowCount() > 0
        self.all_button.setEnabled(has_rows)
        self.none_button.setEnabled(has_rows)

    def done(self, result: int) -> None:
        """Wait for a running search before closing, so no thread outlives us."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait()
        super().done(result)


__all__ = ["BorderlineDialog"]
