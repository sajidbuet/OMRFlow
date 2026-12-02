"""Small file actions an operator reaches from a right-click menu.

Copying a scan's name or path, and showing the file in the system's file
manager. Shared, so every list that offers them behaves the same way.

Why ``explorer /select,`` on Windows: opening the folder alone leaves the
operator hunting for one file among thousands of near-identical names
(``sheet_00a1eb7c6f9d.png``); selecting it is the whole point. Elsewhere the
containing folder is opened, which is what the platforms offer portably.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

_LOGGER = logging.getLogger(__name__)


def copy_text(text: str) -> None:
    """Put ``text`` on the clipboard."""
    QGuiApplication.clipboard().setText(text)


def reveal_in_file_manager(path: Path) -> bool:
    """Show ``path`` in the file manager, selected where the platform allows.

    Returns:
        Whether a file manager was asked to open. ``False`` when neither the
        file nor its folder exists any more.
    """
    if sys.platform == "win32" and path.exists():
        # Explorer returns 1 even on success, so its exit code says nothing;
        # it is started detached and not waited for.
        subprocess.Popen(["explorer", f"/select,{path}"])
        return True
    folder = path.parent
    if not folder.exists():
        _LOGGER.info("Cannot show %s: its folder no longer exists", path.name)
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


__all__ = ["copy_text", "reveal_in_file_manager"]
