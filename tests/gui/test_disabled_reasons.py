"""Disabled buttons say why; small targets and unnamed inputs (quick-wins round)."""

from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.gui.scan.page import ScanPage
from omr_scanner.gui.theme import MIN_TARGET_SIZE
from omr_scanner.gui.ui_scale import current_scale
from omr_scanner.gui.widgets.buttons import UNAVAILABLE_PREFIX, set_available


def test_set_available_keeps_the_tooltip_and_adds_the_reason(qtbot):
    button = QPushButton("Go")
    qtbot.addWidget(button)
    button.setToolTip("Do the thing")
    set_available(button, False, "Add scans first.")
    assert not button.isEnabled()
    assert button.toolTip() == f"Do the thing\n\n{UNAVAILABLE_PREFIX}Add scans first."
    set_available(button, True, "Add scans first.")
    assert button.isEnabled()
    assert button.toolTip() == "Do the thing"


def test_set_available_without_a_base_tooltip(qtbot):
    button = QPushButton("Go")
    qtbot.addWidget(button)
    set_available(button, False, "Open a project first.")
    assert button.toolTip() == f"{UNAVAILABLE_PREFIX}Open a project first."


def _scan_page(qtbot) -> ScanPage:
    spec = next(item for item in WORKFLOW_PAGES if item.key == "scan")
    page = ScanPage(spec)
    qtbot.addWidget(page)
    return page


def test_the_scan_stage_explains_its_disabled_buttons(qtbot):
    page = _scan_page(qtbot)
    page._refresh_controls()
    for button in (
        page.process_all_button,
        page.process_selected_button,
        page.clear_scans_button,
        page.cancel_button,
        page.export_csv_button,
    ):
        assert not button.isEnabled()
        assert UNAVAILABLE_PREFIX in button.toolTip(), button.objectName()
    assert "template" in page.process_all_button.toolTip().lower()
    assert page.status_filter_combo.accessibleName()


def test_min_target_size_is_the_wcag_minimum():
    assert MIN_TARGET_SIZE == 24
    assert current_scale().px(MIN_TARGET_SIZE) >= 24


def test_the_empty_scan_preview_says_what_to_do(qtbot):
    page = _scan_page(qtbot)
    page._refresh_controls()
    assert "template" in page.preview._placeholder.text().lower()


def test_the_empty_calibration_preview_says_what_to_do(qtbot):
    from omr_scanner.gui.calibration.page import CalibrationPage

    spec = next(item for item in WORKFLOW_PAGES if item.key == "calibration")
    page = CalibrationPage(spec)
    qtbot.addWidget(page)
    page._refresh_controls()
    assert "template" in page.preview._placeholder.text().lower()
    assert UNAVAILABLE_PREFIX in page.run_all_button.toolTip()
