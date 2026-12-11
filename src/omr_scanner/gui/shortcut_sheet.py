"""The keyboard shortcut sheet (F1).

One non-modal window listing every key the application binds, grouped by
where it works. The list is written out here rather than collected from the
`QShortcut` objects, because those carry no description - but every entry
below names a binding that exists in the code (Resolve page, Template
Designer page). The window-wide menu shortcuts are read from the actions.
"""

from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget

ShortcutGroup = tuple[str, tuple[tuple[str, str], ...]]

STAGE_STEPPING = ("Ctrl+PgUp / Ctrl+PgDn", "Previous / next workflow stage")

RESOLVE: tuple[tuple[str, str], ...] = (
    ("0 - 9", "Choose the value printed with that digit"),
    ("B", "Choose blank"),
    ("Enter", "Confirm the value shown in the comparison strip"),
    ("D", "Defer the conflict"),
    ("E", "Edit the field directly"),
    ("R", "Reject the sheet (rescan required)"),
    ("Esc", "Close the field editor"),
    ("Left / Right", "Previous / next conflict in the list"),
    ("Ctrl+Down / Ctrl+Enter", "Next unresolved conflict"),
    ("Ctrl+Up / Shift+Enter", "Previous unresolved conflict"),
    ("Ctrl+Z / Ctrl+Y", "Undo / redo the last decision"),
    ("Ctrl+Shift+Z", "Undo the last sheet's decisions"),
)

TEMPLATE: tuple[tuple[str, str], ...] = (
    ("Ctrl+Shift+N", "New template from an image"),
    ("Ctrl+Shift+O", "Open a template"),
    ("Ctrl+S / Ctrl+Shift+S", "Save / save as"),
    ("Ctrl+Z / Ctrl+Y", "Undo / redo"),
    ("Delete", "Delete the selected region"),
    ("Ctrl+D", "Duplicate the selected region"),
    ("Ctrl++ / Ctrl+-", "Zoom the sheet in / out"),
    ("Ctrl+0", "Fit the sheet in the view"),
)

RESULTS: tuple[tuple[str, str], ...] = (
    ("Double-click the marked sheet", "Open it in a larger window (double-click again to close)"),
    ("Drag the marked sheet", "Move (pan) it"),
    ("Wheel / two-finger scroll", "Scroll the sheet; Shift+wheel scrolls sideways"),
    ("Ctrl+wheel / pinch", "Zoom the sheet; the toolbar buttons do the same"),
)


def stage_group(stage_titles: list[str]) -> ShortcutGroup:
    """``Ctrl+1`` ... for each stage, by its title."""
    return (
        "Go to a stage",
        tuple(
            (f"Ctrl+{index}", title) for index, title in enumerate(stage_titles, start=1)
        ),
    )


def sheet_html(stage_titles: list[str], anywhere: list[tuple[str, str]]) -> str:
    """The whole sheet as one HTML document.

    Args:
        stage_titles: The workflow stages, in order.
        anywhere: The window-wide menu shortcuts, read from the actions
            themselves (some standard keys have no binding on Windows).
    """
    groups: list[ShortcutGroup] = [
        ("Anywhere", (STAGE_STEPPING, *anywhere)),
        stage_group(stage_titles),
        ("Resolve (while the queue or the sheet has the focus, not a text box)", RESOLVE),
        ("Template Designer", TEMPLATE),
        ("Results", RESULTS),
    ]
    parts = []
    for heading, rows in groups:
        parts.append(f"<h3>{html.escape(heading)}</h3><table cellspacing='0' cellpadding='3'>")
        for keys, meaning in rows:
            parts.append(
                f"<tr><td width='210'><b>{html.escape(keys)}</b></td>"
                f"<td>{html.escape(meaning)}</td></tr>"
            )
        parts.append("</table>")
    return "".join(parts)


class ShortcutSheet(QDialog):
    """A non-modal window listing the keyboard shortcuts."""

    def __init__(
        self,
        stage_titles: list[str],
        anywhere: list[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("shortcutSheet")
        self.setWindowTitle("Keyboard Shortcuts")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, on=False)
        layout = QVBoxLayout(self)
        self.browser = QTextBrowser(self)
        self.browser.setObjectName("shortcutSheetText")
        self.browser.setAccessibleName("Keyboard shortcuts")
        self.browser.setHtml(sheet_html(stage_titles, anywhere))
        layout.addWidget(self.browser)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
        self.resize(620, 640)
