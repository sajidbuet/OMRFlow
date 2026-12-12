"""A large coloured word stamped across a view: "ABSENT" over an empty sheet.

The stamp is a label laid over another widget (a table's viewport, a sheet
viewer), centred, and transparent to the mouse, so the view below keeps its
scrolling, selection and context menus. It follows the host's size, and its
font follows the interface zoom, because it is sized by
:func:`~omr_scanner.gui.ui_scale.set_relative_font` like every other title.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QLabel, QWidget

from omr_scanner.gui.theme import Color, FontWeight
from omr_scanner.gui.ui_scale import set_relative_font

STAMP_FONT_DELTA = 30
"""Points above the body text: about four times its height, legible from a
step back from the screen."""


class StampOverlay(QLabel):
    """``text`` in large, bold, theme-red letters over ``host``; hidden by default.

    Args:
        host: The widget to cover. Pass a scroll area's viewport, not the
            scroll area, so the stamp stays put while the content scrolls.
        text: The word to stamp.
        name: The object name, for tests and the stylesheet.
    """

    def __init__(self, host: QWidget, text: str, *, name: str) -> None:
        super().__init__(text, host)
        self.setObjectName(name)
        self._host = host
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet(f"color: {Color.STATUS_ERROR}; background: transparent;")
        set_relative_font(self, STAMP_FONT_DELTA, weight=FontWeight.BOLD)
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.hide()

    def set_shown(self, shown: bool) -> None:
        """Show or hide the stamp, on top of everything else in the host."""
        if shown:
            self.setGeometry(self._host.rect())
            self.raise_()
        self.setVisible(shown)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Keep covering the host as it is resized."""
        if watched is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
        return False
