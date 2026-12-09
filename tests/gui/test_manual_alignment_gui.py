"""Resolve: aligning a folded sheet by hand from the Original-scan tab.

The sheet's top-right marker is missing, so it arrives as a registration
failure. The reviewer either asks for an estimate of the fourth marker or
clicks all four, approves, and the sheet is re-read and stays flagged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
import pytest
from tests.conftest import build_answer_sheet_template, marked_sheet_spec

from omr_scanner.domain.review import ConflictType
from omr_scanner.domain.template import MarkerRole
from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.gui.review.page import ResolvePage
from omr_scanner.imaging.synthetic import SyntheticSheetSpec, render_sheet
from omr_scanner.services import batch_store, review_store
from omr_scanner.services.batch_processor import process_batch
from omr_scanner.services.recognition_service import recognise_scan

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.services import ProjectSession

SHEET_TIMEOUT_MS = 120_000
REVIEWER = "Alignment Reviewer"


def _marks(roll: str) -> dict:
    return {
        "roll_number": dict(enumerate(roll)),
        "set_code": {0: "A"},
        "questions_0": dict.fromkeys(range(10), "B"),
        "questions_1": dict.fromkeys(range(10), "C"),
    }


@pytest.fixture
def template():
    return build_answer_sheet_template()


@pytest.fixture
def folded_batch(project_session: ProjectSession, template, tmp_path: Path):
    scans = tmp_path / "scans"
    scans.mkdir()
    clean = scans / "clean.png"
    folded = scans / "folded.png"
    cv2.imwrite(str(clean), render_sheet(marked_sheet_spec(template, _marks("170502"))).image)
    spec = marked_sheet_spec(
        template,
        _marks("170503"),
        base=SyntheticSheetSpec(omit_markers=frozenset({MarkerRole.TOP_RIGHT})),
    )
    cv2.imwrite(str(folded), render_sheet(spec).image)
    database = project_session.database
    paths = [clean, folded]
    batch_id = batch_store.create_batch(
        database, paths, identity=batch_store.BatchIdentity.of(template)
    )
    report = process_batch(paths, template, workers=1)
    batch_store.record_results(database, batch_id, report.processed, template=template)
    batch_store.finalise_batch(database, batch_id)
    true_markers = [(m.x, m.y) for m in recognise_scan(clean, template).markers]
    return batch_id, true_markers


@pytest.fixture
def page(qtbot, project_session: ProjectSession, template, folded_batch, monkeypatch):
    spec = next(item for item in WORKFLOW_PAGES if item.key == "resolve")
    review_page = ResolvePage(spec)
    qtbot.addWidget(review_page)
    review_page.on_project_changed(project_session)
    review_page.set_reviewer(REVIEWER)
    assert review_page.load_batch(folded_batch[0], template) is True
    monkeypatch.setattr(review_page, "_confirm_placed_markers", lambda: True)
    yield review_page
    review_page.close()


def _select_registration_failure(qtbot, page: ResolvePage) -> None:
    for row, conflict in enumerate(page.state.conflicts):
        if conflict.conflict_type is ConflictType.REGISTRATION_FAILED:
            with qtbot.waitSignal(page.sheet_ready, timeout=SHEET_TIMEOUT_MS):
                page.queue_table.selectRow(row)
            return
    raise AssertionError("no registration failure in the queue")


def _types(page: ResolvePage, batch_id: str) -> set[ConflictType]:
    return {
        item.conflict_type for item in review_store.list_conflicts(page.database, batch_id)
    }


class TestManualAlignment:
    def test_placement_is_hidden_until_asked_for(self, qtbot, page: ResolvePage):
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        assert bar.isEnabled()
        assert not bar.placing
        assert bar.apply_button.isHidden()

    def test_an_approved_estimate_re_reads_the_sheet(
        self, qtbot, page: ResolvePage, folded_batch
    ):
        batch_id, _true = folded_batch
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        bar.estimate_button.click()
        qtbot.waitUntil(lambda: len(bar.points) == 4, timeout=SHEET_TIMEOUT_MS)

        assert bar.placing
        assert bar.estimated_corner == "top_right"
        assert page.original_view._overlay.show_markers is True
        # The four markers, the orientation mark, and the template's bubbles
        # projected through them: the live preview of the alignment.
        roles = [marker.role for marker in page.original_view._overlay._markers]
        assert len(roles) == 5
        assert "top_right estimated" in roles
        assert "orientation mark" in roles
        assert page.original_view._overlay._bubbles
        assert bar.apply_button.isEnabled()

        with qtbot.waitSignal(page.manual_alignment_applied, timeout=SHEET_TIMEOUT_MS):
            bar.apply_button.click()

        types = _types(page, batch_id)
        assert ConflictType.REGISTRATION_FAILED not in types
        assert ConflictType.ALIGNMENT_WARNING in types

        # Opening it again reuses the stored markers: rectified, and flagged.
        row = next(
            index
            for index, item in enumerate(page.state.conflicts)
            if item.conflict_type is ConflictType.ALIGNMENT_WARNING
        )
        page.queue_table.clearSelection()
        with qtbot.waitSignal(page.sheet_ready, timeout=SHEET_TIMEOUT_MS):
            page.queue_table.selectRow(row)
        assert page.state.bundle.result.preview is not None
        assert page.original_note.text().startswith("Manually aligned")

    def test_clicked_markers_in_any_order_re_read_the_sheet(
        self, qtbot, page: ResolvePage, folded_batch
    ):
        batch_id, true_markers = folded_batch
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        bar.place_button.click()
        for x, y in reversed(true_markers):
            page.original_view.clicked_scene_point.emit(x, y)
        assert len(bar.points) == 4
        assert bar.estimated_corner == ""

        with qtbot.waitSignal(page.manual_alignment_applied, timeout=SHEET_TIMEOUT_MS):
            bar.apply_button.click()
        assert ConflictType.REGISTRATION_FAILED not in _types(page, batch_id)

    def test_a_click_near_a_point_moves_it(self, qtbot, page: ResolvePage, folded_batch):
        _batch_id, true_markers = folded_batch
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        bar.place_button.click()
        x, y = true_markers[0]
        page.original_view.clicked_scene_point.emit(x, y)
        page.original_view.clicked_scene_point.emit(x + 5, y + 5)
        assert bar.points == ((x + 5, y + 5),)

    def test_wrong_points_are_refused_and_nothing_changes(
        self, qtbot, page: ResolvePage, folded_batch
    ):
        batch_id, _true = folded_batch
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        bar.place_button.click()
        for x, y in ((10, 10), (400, 10), (400, 400), (10, 400)):
            page.original_view.clicked_scene_point.emit(x, y)
        bar.apply_button.click()
        qtbot.waitUntil(lambda: bar.apply_button.isEnabled(), timeout=SHEET_TIMEOUT_MS)
        qtbot.waitUntil(lambda: "could not" in bar.status_label.text(), timeout=SHEET_TIMEOUT_MS)
        assert ConflictType.REGISTRATION_FAILED in _types(page, batch_id)


def _approve_estimate(qtbot, page: ResolvePage) -> None:
    """Hand-align the folded sheet, then open its alignment warning (registered)."""
    _select_registration_failure(qtbot, page)
    bar = page.marker_bar
    bar.estimate_button.click()
    qtbot.waitUntil(lambda: len(bar.points) == 4, timeout=SHEET_TIMEOUT_MS)
    with qtbot.waitSignal(page.manual_alignment_applied, timeout=SHEET_TIMEOUT_MS):
        bar.apply_button.click()
    row = next(
        index
        for index, item in enumerate(page.state.conflicts)
        if item.conflict_type is ConflictType.ALIGNMENT_WARNING
    )
    page.queue_table.clearSelection()
    with qtbot.waitSignal(page.sheet_ready, timeout=SHEET_TIMEOUT_MS):
        page.queue_table.selectRow(row)


class TestDetectedAlignmentOnTheOriginal:
    def test_show_markers_draws_the_detected_markers_and_template_fit(
        self, qtbot, page: ResolvePage
    ):
        _approve_estimate(qtbot, page)
        overlay = page.original_view._overlay
        page.markers_toggle.setChecked(False)
        assert not overlay._markers
        page.markers_toggle.setChecked(True)
        roles = {marker.role for marker in overlay._markers}
        assert roles == {"top_left", "top_right", "bottom_right", "bottom_left",
                         "orientation mark"}
        assert overlay.show_markers and overlay.show_bubbles
        assert page.original_note.text().startswith("Manually aligned")
        assert "read as: top of sheet is up" in page.original_note.text().casefold()

    def test_adjusting_starts_from_the_detected_markers(
        self, qtbot, page: ResolvePage, folded_batch
    ):
        _batch_id, true_markers = folded_batch
        _approve_estimate(qtbot, page)
        bar = page.marker_bar
        bar.place_button.click()
        assert len(bar.points) == 4
        for (x, y), (tx, ty) in zip(sorted(bar.points), sorted(true_markers), strict=True):
            assert abs(x - tx) < 15 and abs(y - ty) < 15
        assert bar.apply_button.isEnabled()

        # Moving one marker moves the projected bubbles with it.
        before = page.original_view._overlay._bubbles[0]
        x, y = bar.points[0]
        page.original_view.clicked_scene_point.emit(x + 6, y + 6)
        after = page.original_view._overlay._bubbles[0]
        assert (after.x, after.y) != (before.x, before.y)


class TestStaleSheetLoads:
    def test_a_sheet_loaded_for_another_conflict_is_not_drawn(
        self, qtbot, page: ResolvePage, tmp_path: Path
    ):
        """A loader that finished as the operator moved on must not show its page."""
        from dataclasses import replace

        _select_registration_failure(qtbot, page)
        shown = page.state.bundle
        assert shown is not None
        stale = replace(shown, path=tmp_path / "scans" / "clean.png")
        emitted: list[int] = []
        page.sheet_ready.connect(lambda: emitted.append(1))

        page._on_sheet_ready(stale)

        assert page.state.bundle is shown
        assert emitted == []

    def test_markers_are_not_applied_while_another_sheet_is_on_screen(
        self, qtbot, page: ResolvePage, folded_batch, tmp_path: Path
    ):
        """Points placed on one sheet never re-read a different sheet's record."""
        from dataclasses import replace

        batch_id, true_markers = folded_batch
        _select_registration_failure(qtbot, page)
        bar = page.marker_bar
        bar.place_button.click()
        for x, y in true_markers:
            page.original_view.clicked_scene_point.emit(x, y)
        assert len(bar.points) == 4
        shown = page.state.bundle
        assert shown is not None
        page.state.bundle = replace(shown, path=tmp_path / "scans" / "clean.png")

        bar.apply_button.click()

        assert "Wait for this sheet" in bar.status_label.text()
        assert ConflictType.REGISTRATION_FAILED in _types(page, batch_id)


class TestQueuePageNotice:
    def test_a_cut_short_queue_says_so(self, page: ResolvePage, monkeypatch):
        """Sorted by Student ID, sheets with no ID can fall past the page."""
        import omr_scanner.gui.review.page as page_module

        page.refresh_queue()
        assert "Listing the first" not in page.summary_breakdown.text()
        monkeypatch.setattr(page_module, "QUEUE_PAGE_SIZE", 1)
        page.refresh_queue()
        assert len(page.state.conflicts) == 1
        assert "Listing the first 1 " in page.summary_breakdown.text()


class TestScanPreview:
    def test_a_hand_aligned_sheet_previews_with_its_markers(
        self, qtbot, template, folded_batch, tmp_path: Path
    ):
        from omr_scanner.gui.scan.worker import PreviewWorker
        from omr_scanner.services.manual_alignment import (
            TopSide,
            canonical_points,
            estimate_markers,
        )

        folded = tmp_path / "scans" / "folded.png"
        estimate = estimate_markers(folded, template)
        markers = canonical_points(list(estimate.points.values()), TopSide.UP)
        results: list[object] = []

        for expected, lookup in enumerate((None, lambda: markers), start=1):
            worker = PreviewWorker(folded, template, manual_markers=lookup)
            worker.ready.connect(results.append)
            worker.failed.connect(results.append)
            worker.start()
            qtbot.waitUntil(lambda n=expected: len(results) >= n, timeout=SHEET_TIMEOUT_MS)
            worker.wait()

        plain, aligned = results
        assert plain.preview is None or plain.identifier_value != "170503"
        assert aligned.identifier_value == "170503"
        assert aligned.preview is not None
