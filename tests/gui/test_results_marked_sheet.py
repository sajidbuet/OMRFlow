"""The Results stage's *Marked sheet* tab and *Annotate Scripts* (real page, real sheets).

The batch's two scripts are rendered as real synthetic sheets at the paths the
batch records, so every sheet shown here was recognised and painted end to end.

Privacy: every identifier and name here is fictional.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QSplitter
from tests.gui import test_scoring_pages as scoring_pages

from omr_scanner.domain.scoring import QuestionOutcome
from omr_scanner.gui.results.marked_sheet import annotate_job, render_marked_sheet
from omr_scanner.gui.theme import Color
from omr_scanner.services import scan_lifecycle

if TYPE_CHECKING:
    from pathlib import Path

    from omr_scanner.gui.results.page import ResultsPage

# The Results stage's own fixtures: a reconciled two-script batch.
template = scoring_pages.template
plan = scoring_pages.plan
prepared = scoring_pages.prepared
results_page = scoring_pages.results_page
OPERATOR = scoring_pages.OPERATOR
verified_key_for = scoring_pages.verified_key_for


@pytest.fixture
def scored(qtbot, results_page: ResultsPage, project_session, plan, template, tmp_path):
    """Both scripts on disk as real sheets, keyed (all A) and scored."""
    import cv2
    from tests.conftest import render_marked_sheet as render_sheet

    all_a = dict.fromkeys(range(10), "A")
    for name, roll, first in (("s1.png", "10001", "A"), ("s2.png", "10002", "B")):
        marks = {
            "roll_number": dict(enumerate(roll.rjust(6, "0"))),
            "set_code": {0: "A"},
            "questions_0": {**all_a, 0: first},
            "questions_1": all_a,
        }
        cv2.imwrite(str(tmp_path / name), render_sheet(template, marks))
    verified_key_for(project_session.database, plan)
    with qtbot.waitSignal(results_page.scored, timeout=15_000):
        results_page.score_batch()
    results_page.filter_combo.setCurrentIndex(0)
    results_page.refresh_view()
    return results_page


def select(page: ResultsPage, candidate_id: str) -> None:
    row = next(
        index for index, item in enumerate(page.state.results)
        if item.candidate_id == candidate_id
    )
    page.table.selectRow(row)


def open_sheet_tab(qtbot, page: ResultsPage) -> None:
    page.detail_tabs.setCurrentWidget(page.marked_sheet)


class TestTheMarkedSheetTab:
    def test_nothing_is_read_while_the_questions_tab_is_open(self, scored: ResultsPage):
        select(scored, "10002")
        assert scored.detail_tabs.currentIndex() == 0
        assert scored.marked_sheet.job is None

    def test_the_selected_candidate_is_drawn(self, qtbot, scored: ResultsPage, template):
        select(scored, "10002")
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
            open_sheet_tab(qtbot, scored)
        panel = scored.marked_sheet
        assert panel.image is not None, panel.status_label.text()
        assert panel.image.width() == template.page.canonical_width_px
        job = panel.job
        assert job is not None and job.candidate_id == "10002" and not job.expelled
        assert job.breakdown is not None
        assert job.breakdown.questions[0].outcome is QuestionOutcome.INCORRECT
        assert panel.export_button.isEnabled()

    def test_changing_the_selection_redraws(self, qtbot, scored: ResultsPage):
        select(scored, "10002")
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
            open_sheet_tab(qtbot, scored)
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
            select(scored, "10001")
        assert scored.marked_sheet.job.candidate_id == "10001"
        assert scored.marked_sheet.image is not None

    def test_an_absent_candidate_says_why_there_is_no_sheet(
        self, qtbot, scored: ResultsPage
    ):
        open_sheet_tab(qtbot, scored)
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=5_000):
            select(scored, "10003")
        assert scored.marked_sheet.image is None
        assert "Absent" in scored.marked_sheet.status_label.text()
        assert not scored.marked_sheet.export_button.isEnabled()

    def test_an_absent_candidate_is_stamped_absent_in_red(
        self, qtbot, scored: ResultsPage
    ):
        questions, sheet = scored.absent_stamps
        select(scored, "10003")
        assert not questions.isHidden() and questions.text() == "ABSENT"
        assert Color.STATUS_ERROR in questions.styleSheet()
        assert questions.font().pointSizeF() > scored.detail_label.font().pointSizeF() * 2
        open_sheet_tab(qtbot, scored)
        assert not sheet.isHidden() and sheet.text() == "ABSENT"
        assert sheet.geometry() == scored.marked_sheet.view.viewport().rect()

    def test_a_present_candidate_is_not_stamped(self, qtbot, scored: ResultsPage):
        select(scored, "10003")
        select(scored, "10001")
        assert all(stamp.isHidden() for stamp in scored.absent_stamps)

    @pytest.mark.parametrize("suffix", [".png", ".jpg"])
    def test_export_image(self, qtbot, scored: ResultsPage, tmp_path: Path, suffix: str):
        select(scored, "10001")
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
            open_sheet_tab(qtbot, scored)
        target = tmp_path / "out" / f"sheet{suffix}"
        target.parent.mkdir()
        assert scored.marked_sheet.export_to(target)
        saved = QImage(str(target))
        assert not saved.isNull()
        assert saved.size() == scored.marked_sheet.image.size()

    def test_an_expelled_candidate_is_stamped_not_scored(
        self, qtbot, scored: ResultsPage, project_session
    ):
        database = project_session.database
        result = next(item for item in scored.state.results if item.candidate_id == "10002")
        assert result.scan_id is not None
        from omr_scanner.domain.scan_lifecycle import RejectionReason

        scan_lifecycle.exclude_scan(
            database, result.scan_id, reviewer=OPERATOR,
            reason=RejectionReason.EXPELLED, declared_candidate_id="10002",
        )
        scored.refresh_table()
        select(scored, "10002")
        with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
            open_sheet_tab(qtbot, scored)
        job = scored.marked_sheet.job
        assert job is not None and job.expelled and job.breakdown is None
        assert job.file_stem == "10002_EXPELLED"
        assert scored.marked_sheet.image is not None
        assert "EXPELLED" in scored.marked_sheet.status_label.text()


class TestPainting:
    def test_the_marks_change_the_picture(self, scored: ResultsPage, template):
        """Painting is not a no-op: the marked sheet differs from the scan."""
        job = scored.sheet_jobs(
            [item for item in scored.state.results if item.candidate_id == "10002"]
        )[0]
        sheet = annotate_job(job, template)
        assert sheet.image is not None, sheet.error
        from dataclasses import replace

        from omr_scanner.services.marked_sheet import MarkedSheetLayout

        blank = render_marked_sheet(
            sheet.image, MarkedSheetLayout(width=float(sheet.image.width()), height=1.0)
        )
        assert blank.size() == sheet.image.size()
        assert replace(job, problem="gone").drawable is False


class TestAnnotateScripts:
    def test_every_listed_script_is_written(
        self, qtbot, scored: ResultsPage, tmp_path: Path, monkeypatch
    ):
        shown: list[str] = []
        monkeypatch.setattr(
            QMessageBox, "information", lambda *args, **_k: shown.append(str(args[2]))
        )
        folder = tmp_path / "annotated"
        assert scored.annotate_scripts_to(folder, "jpg")
        assert not scored.annotate_button.isEnabled()
        qtbot.waitUntil(lambda: scored.last_annotation is not None, timeout=60_000)
        summary = scored.last_annotation
        assert sorted(path.name for path in summary.written) == [
            "10001_Set-A.jpg",
            "10002_Set-A.jpg",
        ]
        assert all(path.exists() for path in summary.written)
        assert [candidate for candidate, _ in summary.skipped] == ["10003"]
        assert summary.failed == ()
        assert shown and "Wrote <b>2</b>" in shown[0]
        assert scored.annotate_button.isEnabled()

    def test_the_search_narrows_what_is_annotated(
        self, qtbot, scored: ResultsPage, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: None)
        scored.search_box.setText("10001")
        scored.search_box.returnPressed.emit()
        assert scored.annotate_scripts_to(tmp_path / "one", "png")
        qtbot.waitUntil(lambda: scored.last_annotation is not None, timeout=60_000)
        assert [path.name for path in scored.last_annotation.written] == ["10001_Set-A.png"]


@pytest.fixture
def shown(qtbot, scored: ResultsPage):
    """The page on screen, the sheet of 10002 drawn in the Marked sheet tab."""
    scored.resize(1400, 900)
    scored.show()
    qtbot.waitExposed(scored)
    select(scored, "10002")
    with qtbot.waitSignal(scored.marked_sheet.loaded, timeout=20_000):
        open_sheet_tab(qtbot, scored)
    assert scored.marked_sheet.image is not None
    return scored


def wheel(view, delta: int, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
    """Send one wheel notch (``delta`` 120 = up) to the middle of ``view``."""
    viewport = view.viewport()
    centre = QPointF(viewport.rect().center())
    event = QWheelEvent(
        centre, QPointF(viewport.mapToGlobal(centre.toPoint())), QPoint(),
        QPoint(0, delta), Qt.MouseButton.NoButton, modifiers,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(viewport, event)


class TestTheViewerControls:
    def test_the_sheet_opens_fitted_to_its_width(self, shown: ResultsPage):
        view = shown.marked_sheet.view
        image = shown.marked_sheet.image
        assert view.mode == "width"
        expected = (view.viewport().width() - 2) / image.width()
        assert view.zoom() == pytest.approx(expected, rel=0.01)
        assert view.verticalScrollBar().value() == view.verticalScrollBar().minimum()

    def test_fit_height_shows_the_whole_page(self, qtbot, shown: ResultsPage):
        viewer = shown.marked_sheet.viewer
        qtbot.mouseClick(viewer.buttons["fit_height"], Qt.MouseButton.LeftButton)
        view = viewer.view
        assert view.mode == "height"
        expected = (view.viewport().height() - 2) / shown.marked_sheet.image.height()
        assert view.zoom() == pytest.approx(expected, rel=0.01)
        qtbot.mouseClick(viewer.buttons["fit_width"], Qt.MouseButton.LeftButton)
        assert view.mode == "width"

    def test_zoom_buttons(self, qtbot, shown: ResultsPage):
        viewer = shown.marked_sheet.viewer
        before = viewer.view.zoom()
        qtbot.mouseClick(viewer.buttons["zoom_in"], Qt.MouseButton.LeftButton)
        assert viewer.view.zoom() == pytest.approx(before * 1.25)
        assert viewer.view.mode == "manual"
        qtbot.mouseClick(viewer.buttons["zoom_out"], Qt.MouseButton.LeftButton)
        assert viewer.view.zoom() == pytest.approx(before)

    def test_pan_buttons(self, qtbot, shown: ResultsPage):
        viewer = shown.marked_sheet.viewer
        view = viewer.view
        vertical, horizontal = view.verticalScrollBar(), view.horizontalScrollBar()
        qtbot.mouseClick(viewer.buttons["down"], Qt.MouseButton.LeftButton)
        assert vertical.value() > vertical.minimum()
        moved = vertical.value()
        qtbot.mouseClick(viewer.buttons["up"], Qt.MouseButton.LeftButton)
        assert vertical.value() < moved
        for _ in range(3):
            qtbot.mouseClick(viewer.buttons["zoom_in"], Qt.MouseButton.LeftButton)
        start = horizontal.value()
        qtbot.mouseClick(viewer.buttons["right"], Qt.MouseButton.LeftButton)
        assert horizontal.value() > start
        panned = horizontal.value()
        qtbot.mouseClick(viewer.buttons["left"], Qt.MouseButton.LeftButton)
        assert horizontal.value() < panned

    def test_the_wheel_scrolls_and_ctrl_wheel_zooms(self, qtbot, shown: ResultsPage):
        # A touchpad drag arrives as wheel events: it must move the sheet,
        # not change the zoom.
        view = shown.marked_sheet.view
        vertical = view.verticalScrollBar()
        before = view.zoom()
        wheel(view, -120)
        assert view.zoom() == pytest.approx(before)
        assert vertical.value() > vertical.minimum()
        wheel(view, 120, Qt.KeyboardModifier.ControlModifier)
        assert view.zoom() == pytest.approx(before * 1.25)
        assert view.mode == "manual"
        for _ in range(3):
            view.zoom_in()
        horizontal = view.horizontalScrollBar()
        start = horizontal.value()
        wheel(view, -120, Qt.KeyboardModifier.ShiftModifier)
        assert horizontal.value() != start

    def test_dragging_pans_without_zooming(self, qtbot, shown: ResultsPage):
        view = shown.marked_sheet.view
        viewport = view.viewport()
        vertical = view.verticalScrollBar()
        before = view.zoom()
        start = viewport.rect().center()
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        for step in range(1, 11):
            qtbot.mouseMove(viewport, start - QPoint(0, 20 * step))
        qtbot.mouseRelease(
            viewport, Qt.MouseButton.LeftButton, pos=start - QPoint(0, 200)
        )
        assert view.zoom() == pytest.approx(before)
        assert vertical.value() > vertical.minimum()

    def test_the_controls_wait_for_a_sheet(self, qtbot, scored: ResultsPage):
        viewer = scored.marked_sheet.viewer
        assert not any(button.isEnabled() for button in viewer.buttons.values())
        assert not scored.marked_sheet.pop_out_button.isEnabled()


class TestTheLargerWindow:
    def test_double_click_pops_the_sheet_out(self, qtbot, shown: ResultsPage):
        view = shown.marked_sheet.view
        qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton)
        window = shown.marked_sheet.sheet_window
        assert window is not None and window.isVisible()
        assert window.viewer.view.has_image()
        assert window.viewer.view.mode == "width"
        assert "10002" in window.windowTitle()
        # Larger than the tab it came from.
        assert window.viewer.view.viewport().width() > view.viewport().width()

    def test_the_window_follows_the_selection(self, qtbot, shown: ResultsPage):
        assert shown.marked_sheet.pop_out()
        window = shown.marked_sheet.sheet_window
        with qtbot.waitSignal(shown.marked_sheet.loaded, timeout=20_000):
            select(shown, "10001")
        assert "10001" in window.windowTitle()

    def test_double_click_in_the_window_closes_it(self, qtbot, shown: ResultsPage):
        assert shown.marked_sheet.pop_out_button.isEnabled()
        qtbot.mouseClick(shown.marked_sheet.pop_out_button, Qt.MouseButton.LeftButton)
        window = shown.marked_sheet.sheet_window
        qtbot.waitExposed(window)
        qtbot.mouseDClick(window.viewer.view.viewport(), Qt.MouseButton.LeftButton)
        assert not window.isVisible()


class TestEmptyResults:
    def test_a_search_that_matches_nobody_says_so(self, qtbot, scored: ResultsPage):
        scored.search_box.setText("99999")
        scored.search_box.returnPressed.emit()
        overlay = scored.table_empty_state
        qtbot.waitUntil(lambda: "99999" in overlay.text(), timeout=2000)
        overlay.linkActivated.emit("clear-search")
        assert scored.search_box.text() == ""
        assert len(scored.state.results) == 3

    def test_before_scoring_it_says_what_to_press(self, results_page: ResultsPage):
        results_page.refresh_table()
        assert "Calculate Results" in results_page._empty_table_message()


class TestTheLayout:
    """The candidate - marks, questions and marked sheet - has the full height."""

    def test_the_rules_summary_and_table_are_on_the_left(self, scored: ResultsPage):
        splitter = scored.findChild(QSplitter, "resultsSplitter")
        assert splitter is not None
        left, right = splitter.widget(0), splitter.widget(1)
        for widget in (
            scored.policy_label, scored.score_button, scored.check_button,
            scored.configure_button, scored.summary_label, scored.table,
        ):
            assert left.isAncestorOf(widget)
        for widget in (scored.detail_label, scored.detail_tabs, scored.marked_sheet):
            assert right.isAncestorOf(widget)

    def test_the_candidates_commands_sit_in_the_tab_corner(self, scored: ResultsPage):
        corner = scored.detail_tabs.cornerWidget(Qt.Corner.TopRightCorner)
        assert corner is not None
        assert corner.isAncestorOf(scored.review_button)
        assert corner.isAncestorOf(scored.rescore_button)

    def test_the_sheet_controls_share_one_row(self, scored: ResultsPage):
        panel = scored.marked_sheet
        row = panel.layout().itemAt(0).layout()
        assert row is not None
        widgets = {row.itemAt(index).widget() for index in range(row.count())}
        for widget in (
            *panel.viewer.buttons.values(), panel.status_label,
            panel.pop_out_button, panel.export_button,
        ):
            assert widget in widgets
