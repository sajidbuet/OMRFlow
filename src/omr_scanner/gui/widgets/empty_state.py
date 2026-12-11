"""A message shown inside an empty table: why it is empty, and what to do.

A blank list reads as "broken" or "still loading". This overlay sits in the
table's viewport whenever the model has no rows and says, in a sentence, what
the emptiness means - "Nothing to resolve", "No candidate matches '1100'" -
optionally with a link that does the obvious next thing.

The message is asked for when it is needed (a *provider* callable), so the
owning page never has to remember to update it: whatever filled or emptied the
table, the overlay re-reads the model and the provider.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QLabel, QSizePolicy

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable


class EmptyStateOverlay(QLabel):
    """Centred, word-wrapped text over an item view while it has no rows.

    Args:
        view: The table or list to watch.
        provider: Returns the message (rich text allowed) for the current
            state, or ``""`` to show nothing.
        on_link: Called with a link's ``href`` when one in the message is
            clicked.
    """

    def __init__(
        self,
        view: QAbstractItemView,
        provider: Callable[[], str],
        on_link: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(view.viewport())
        self.setObjectName(f"{view.objectName() or 'view'}EmptyState")
        self._view = view
        self._provider = provider
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                     | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("color: palette(placeholder-text); padding: 24px;")
        if on_link is not None:
            self.linkActivated.connect(on_link)
        view.viewport().installEventFilter(self)
        # Re-read once the page has finished what it was doing: a table is
        # emptied *before* the state that explains why is updated.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.refresh)
        model = view.model()
        for signal in (
            model.rowsInserted,
            model.rowsRemoved,
            model.modelReset,
            model.layoutChanged,
        ):
            signal.connect(self._schedule)
        self.refresh()

    def _schedule(self, *_args: object) -> None:
        """Refresh once control returns to the event loop."""
        with contextlib.suppress(RuntimeError):  # torn down with its view
            self._timer.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Follow the viewport's size."""
        if watched is self._view.viewport() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._view.viewport().rect())
        return False

    def refresh(self, *_args: object) -> None:
        """Show the provider's message if the view is empty, else hide."""
        try:
            self._view.model()
        except RuntimeError:  # the view is gone
            return
        empty = self._view.model().rowCount() == 0
        text = self._provider() if empty else ""
        self.setText(text)
        self.setAccessibleName(self.text())
        self.setGeometry(self._view.viewport().rect())
        self.setVisible(bool(text))
