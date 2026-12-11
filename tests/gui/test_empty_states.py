"""Empty tables say why they are empty (quick-wins round)."""

from __future__ import annotations

from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from omr_scanner.gui.widgets.empty_state import EmptyStateOverlay


def test_the_message_shows_only_while_the_table_is_empty(qtbot):
    table = QTableWidget(0, 2)
    qtbot.addWidget(table)
    table.resize(400, 300)
    table.show()
    clicked: list[str] = []
    overlay = EmptyStateOverlay(
        table, lambda: "Nothing here. <a href='go'>Do it</a>", clicked.append
    )
    assert overlay.isVisible()
    assert "Nothing here" in overlay.text()
    assert overlay.geometry() == table.viewport().rect()
    table.setRowCount(1)
    table.setItem(0, 0, QTableWidgetItem("x"))
    qtbot.waitUntil(lambda: not overlay.isVisible(), timeout=2000)
    table.setRowCount(0)
    qtbot.waitUntil(overlay.isVisible, timeout=2000)
    overlay.linkActivated.emit("go")
    assert clicked == ["go"]


def test_an_empty_message_shows_nothing(qtbot):
    table = QTableWidget(0, 1)
    qtbot.addWidget(table)
    table.show()
    overlay = EmptyStateOverlay(table, lambda: "")
    assert not overlay.isVisible()
