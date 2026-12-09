"""The Original-scan tab's tool for aligning a folded sheet by hand.

A sheet whose corner is folded over a registration marker cannot be read: the
engine needs all four. The reviewer, looking at the original scan, can see
where they are - or where the hidden one must be - so this bar lets them:

1. say which edge of the scan is the top of the sheet;
2. click the four markers, in any order (a click near a placed point moves
   it), or ask for an automatic estimate - three detected markers complete the
   parallelogram for the fourth - and check it;
3. approve, which re-reads the sheet with those points
   (:func:`omr_scanner.services.manual_alignment.reread_with_markers`).

The sheet then stays flagged as manually aligned and the approval is audited.

This widget only holds the points and the operator's choices; the page owns
the view, the workers and the database.
"""

from __future__ import annotations

import math

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.gui.ui_scale import scale_layout
from omr_scanner.services.manual_alignment import TopSide

MOVE_RADIUS_FRACTION = 0.04
"""A click within this fraction of the image's longer side moves the nearest
point instead of adding one."""


class MarkerPlacementBar(QWidget):
    """Placement mode, top side, estimate, clear and approve - for one sheet.

    Signals:
        points_changed: The placed points changed; redraw them.
        estimate_requested: The operator asked for an automatic estimate.
        apply_requested: The operator approved the four points.
        placing_changed(bool): Placement mode was switched on or off.
    """

    points_changed = Signal()
    estimate_requested = Signal()
    apply_requested = Signal()
    placing_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markerPlacementBar")
        self._points: list[tuple[float, float]] = []
        self._estimated: tuple[float, float] | None = None
        self._estimated_corner = ""
        self._extent = 1.0
        self._busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scale_layout(outer, spacing=2)
        row = QHBoxLayout()
        scale_layout(row, spacing=6)
        outer.addLayout(row)

        self.place_button = QPushButton("Adjust alignment...")
        self.place_button.setObjectName("placeMarkersButton")
        self.place_button.setCheckable(True)
        self.place_button.setToolTip(
            "Place or move the four alignment markers on the original scan, and "
            "say which edge is the top of the sheet, watching the template's "
            "bubbles follow; then re-read the sheet with them. Starts from the "
            "detected markers when the sheet registered; for a folded or damaged "
            "sheet, click them or estimate the hidden one."
        )
        self.place_button.toggled.connect(self._on_place_toggled)
        row.addWidget(self.place_button)

        self.top_combo = QComboBox()
        self.top_combo.setObjectName("markerTopSideCombo")
        for side in TopSide:
            self.top_combo.addItem(side.label, side.value)
        self.top_combo.setToolTip("Which edge of the scan the top of the sheet is at")
        self.top_combo.currentIndexChanged.connect(lambda _index: self.points_changed.emit())
        row.addWidget(self.top_combo)

        self.estimate_button = QPushButton("Estimate 4th marker")
        self.estimate_button.setObjectName("estimateMarkersButton")
        self.estimate_button.setToolTip(
            "Detect the markers that are visible; when exactly three are found, "
            "compute where the fourth must be. Check the result before approving."
        )
        self.estimate_button.clicked.connect(self.estimate_requested)
        row.addWidget(self.estimate_button)

        self.clear_button = QPushButton("Clear")
        self.clear_button.setObjectName("clearMarkersButton")
        self.clear_button.clicked.connect(self.clear_points)
        row.addWidget(self.clear_button)

        self.apply_button = QPushButton("Approve && re-read")
        self.apply_button.setObjectName("applyMarkersButton")
        self.apply_button.setToolTip(
            "Re-read the sheet aligned to these four markers. Its answers count, "
            "but it stays flagged as manually aligned and the approval is recorded."
        )
        self.apply_button.clicked.connect(self.apply_requested)
        row.addWidget(self.apply_button)
        row.addStretch(1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("markerPlacementStatus")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)
        self._refresh()

    # ------------------------------------------------------------------
    @property
    def placing(self) -> bool:
        """Whether clicks on the original scan place markers."""
        return self.place_button.isChecked()

    @property
    def points(self) -> tuple[tuple[float, float], ...]:
        """The placed points, in source pixels, in the order placed."""
        return tuple(self._points)

    @property
    def estimated_corner(self) -> str:
        """The image corner whose point is still the unmodified estimate, or ``""``."""
        if self._estimated is not None and self._estimated in self._points:
            return self._estimated_corner
        return ""

    def top_side(self) -> TopSide:
        """The operator's choice of which edge is the top of the sheet."""
        return TopSide(self.top_combo.currentData())

    def set_top_side(self, side: TopSide) -> None:
        """Select ``side`` in the combo."""
        self.top_combo.setCurrentIndex(self.top_combo.findData(side.value))

    def set_image_extent(self, width: int, height: int) -> None:
        """Tell the bar how big the scan is, for the move-a-point radius."""
        self._extent = float(max(width, height, 1))

    def set_busy(self, busy: bool, message: str = "") -> None:
        """Disable the controls while a worker runs."""
        self._busy = busy
        if message:
            self.status_label.setText(message)
        self._refresh()

    def set_status(self, message: str) -> None:
        """Show one sentence under the controls."""
        self.status_label.setText(message)

    def reset(self) -> None:
        """Leave placement mode and forget the points (a different sheet)."""
        self._points.clear()
        self._estimated = None
        self._estimated_corner = ""
        self.place_button.setChecked(False)
        self.set_top_side(TopSide.UP)
        self.status_label.setText("")
        self._refresh()

    def clear_points(self) -> None:
        """Forget every placed point."""
        self._points.clear()
        self._estimated = None
        self._estimated_corner = ""
        self._refresh()
        self.points_changed.emit()

    def add_point(self, x: float, y: float) -> None:
        """Place a point, or move the nearest one when the click is close to it.

        With four already placed, a click always moves the nearest.
        """
        if not self.placing or self._busy:
            return
        if self._points:
            nearest = min(
                range(len(self._points)),
                key=lambda i: math.hypot(self._points[i][0] - x, self._points[i][1] - y),
            )
            px, py = self._points[nearest]
            close = math.hypot(px - x, py - y) <= self._extent * MOVE_RADIUS_FRACTION
            if close or len(self._points) >= 4:
                self._points[nearest] = (x, y)
                self._refresh()
                self.points_changed.emit()
                return
        self._points.append((x, y))
        self._refresh()
        self.points_changed.emit()

    def set_points(
        self,
        points: list[tuple[float, float]],
        *,
        estimated: tuple[float, float] | None = None,
        estimated_corner: str = "",
    ) -> None:
        """Replace the points (an automatic estimate), and enter placement mode."""
        self._points = list(points)[:4]
        self._estimated = estimated
        self._estimated_corner = estimated_corner if estimated is not None else ""
        if not self.placing:
            self.place_button.setChecked(True)
        self._refresh()
        self.points_changed.emit()

    # ------------------------------------------------------------------
    def _on_place_toggled(self, on: bool) -> None:
        self._refresh()
        self.placing_changed.emit(on)
        self.points_changed.emit()

    def _refresh(self) -> None:
        placing = self.placing
        for widget in (self.top_combo, self.estimate_button, self.clear_button):
            widget.setVisible(placing)
            widget.setEnabled(not self._busy)
        self.apply_button.setVisible(placing)
        self.apply_button.setEnabled(not self._busy and len(self._points) == 4)
        self.place_button.setEnabled(not self._busy)
        if placing and not self._busy:
            count = len(self._points)
            if count < 4:
                self.status_label.setText(
                    f"Click the alignment markers on the scan ({count} of 4 placed). "
                    "Choose which edge is the top of the sheet."
                )
            else:
                note = (
                    " The highlighted point is estimated; click near it to correct it."
                    if self.estimated_corner
                    else ""
                )
                self.status_label.setText(
                    "Four markers placed. Click near one to move it, or approve to "
                    "re-read the sheet." + note
                )
        elif not placing and not self._busy:
            self.status_label.setText("")


__all__ = ["MarkerPlacementBar"]
