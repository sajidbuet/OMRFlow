"""Stage shortcuts, the A-/A+ interface zoom and the F1 sheet (quick-wins round)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

from omr_scanner.config import AppConfig
from omr_scanner.gui.main_window import MainWindow
from omr_scanner.gui.pages import WORKFLOW_PAGES


@pytest.fixture
def window(qtbot, tmp_path: Path) -> MainWindow:
    main_window = MainWindow(config=AppConfig(), config_path=tmp_path / "config.json")
    qtbot.addWidget(main_window)
    main_window.resize(1400, 900)
    main_window.show()
    QApplication.processEvents()
    assert main_window.create_project_at(tmp_path / "project", "Shortcut Project")
    return main_window


def _current_key(window: MainWindow) -> str | None:
    return window.ribbon.current_key()


class TestStageShortcuts:
    def test_ctrl_digits_are_bound_to_the_stages_in_order(self, window: MainWindow):
        keys = [shortcut.key().toString() for shortcut in window.stage_shortcuts]
        assert keys[:9] == [f"Ctrl+{index}" for index in range(1, 10)]
        assert len(WORKFLOW_PAGES) >= 9

    def test_ctrl_digit_opens_that_stage(self, window: MainWindow):
        window.stage_shortcuts[0].activated.emit()
        assert _current_key(window) == WORKFLOW_PAGES[0].key
        window.stage_shortcuts[1].activated.emit()
        assert _current_key(window) == WORKFLOW_PAGES[1].key

    def test_ctrl_page_keys_step_along(self, window: MainWindow):
        window.stage_shortcuts[0].activated.emit()
        by_key = {s.key().toString(): s for s in window.stage_shortcuts}
        by_key[QKeySequence("Ctrl+PgDown").toString()].activated.emit()
        assert _current_key(window) == WORKFLOW_PAGES[1].key
        by_key[QKeySequence("Ctrl+PgUp").toString()].activated.emit()
        assert _current_key(window) == WORKFLOW_PAGES[0].key

    def test_the_hints_are_in_the_tooltips(self, window: MainWindow):
        step = window.ribbon.step(WORKFLOW_PAGES[2].key)
        assert step is not None
        assert "Ctrl+3" in step.toolTip()
        window.stage_shortcuts[1].activated.emit()
        assert "Ctrl+PgDn" in window.chrome.next_button.toolTip()
        assert "Ctrl+PgUp" in window.chrome.previous_button.toolTip()


class TestInterfaceZoomLabels:
    def test_the_title_bar_buttons_read_a_minus_and_a_plus(self, window: MainWindow):
        assert window.chrome.zoom_in_button.text() == "A+"
        assert window.chrome.zoom_out_button.text() == "A" + chr(0x2212)
        assert window.chrome.zoom_in_button.icon().isNull()
        assert (
            window.chrome.zoom_in_button.toolButtonStyle()
            is Qt.ToolButtonStyle.ToolButtonTextOnly
        )


class TestShortcutSheet:
    def test_f1_opens_the_sheet_listing_real_bindings(self, window: MainWindow):
        assert window.shortcuts_action.shortcut() == QKeySequence(Qt.Key.Key_F1)
        window.shortcuts_action.trigger()
        sheet = window._shortcut_sheet
        assert sheet.isVisible()
        assert not sheet.isModal()
        text = sheet.browser.toPlainText()
        for needle in ("Ctrl+1", "Ctrl+PgUp", "Ctrl+O", "Ctrl+Shift+R", "F1", "Defer"):
            assert needle in text
        assert WORKFLOW_PAGES[0].title in text
        # Standard keys with no Windows binding are not invented.
        if window.exit_action.shortcut().isEmpty():
            assert "Exit" not in text
        assert window.show_shortcut_sheet() is sheet
