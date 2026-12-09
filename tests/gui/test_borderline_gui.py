"""Resolve > Borderline...: list on request, queue only what is ticked."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from tests.conftest import build_answer_sheet_template, marked_sheet_spec

from omr_scanner.domain.review import ConflictType
from omr_scanner.gui.pages import WORKFLOW_PAGES
from omr_scanner.gui.review.page import ResolvePage
from omr_scanner.imaging.synthetic import render_sheet
from omr_scanner.services import batch_store
from omr_scanner.services.batch_processor import process_batch
from omr_scanner.services.borderline import BorderlineSettings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.services import ProjectSession

TIMEOUT_MS = 120_000
REVIEWER = "Borderline Reviewer"
MARKS = {
    "roll_number": dict(enumerate("170502")),
    "set_code": {0: "A"},
    "questions_0": dict.fromkeys(range(10), "B"),
    "questions_1": dict.fromkeys(range(10), "C"),
}


@pytest.fixture(autouse=True)
def no_blocking_message_boxes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", staticmethod(lambda _p, _t, text, *_a: shown.append(text))
    )
    return shown


@pytest.fixture
def template():
    return build_answer_sheet_template()


@pytest.fixture
def page(qtbot, project_session: ProjectSession, template, tmp_path: Path):
    sheet = tmp_path / "sheet.png"
    cv2.imwrite(str(sheet), render_sheet(marked_sheet_spec(template, MARKS)).image)
    database = project_session.database
    batch_id = batch_store.create_batch(
        database, [sheet], identity=batch_store.BatchIdentity.of(template)
    )
    report = process_batch([sheet], template, workers=1)
    batch_store.record_results(database, batch_id, report.processed, template=template)
    batch_store.finalise_batch(database, batch_id)

    spec = next(item for item in WORKFLOW_PAGES if item.key == "resolve")
    review_page = ResolvePage(spec)
    qtbot.addWidget(review_page)
    review_page.on_project_changed(project_session)
    assert review_page.load_batch(batch_id, template) is True
    yield review_page
    review_page.close()


def test_the_reviewer_must_be_set_first(page: ResolvePage, no_blocking_message_boxes):
    page.set_reviewer("")
    assert page.show_borderline() == 0
    assert "reviewer" in no_blocking_message_boxes[-1].casefold()


def test_ticked_items_are_added_to_the_queue(qtbot, page: ResolvePage, template):
    page.set_reviewer(REVIEWER)
    before = len(page.state.conflicts)
    dialog = page._borderline_dialog(page.database, page.state.batch_id, template, REVIEWER)
    qtbot.addWidget(dialog)
    # The synthetic marks are far cleaner than any scan: widen the margin so
    # the sheet's readings are listed at all.
    dialog.margin_spin.setMaximum(0.6)
    dialog.margin_spin.setValue(0.6)
    assert dialog.settings() == BorderlineSettings(margin=0.6)
    assert not dialog.queue_button.isEnabled()

    dialog.search()
    qtbot.waitUntil(lambda: dialog.table.rowCount() > 0, timeout=TIMEOUT_MS)
    assert len(page.state.conflicts) == before, "finding adds nothing to the queue"

    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert dialog.queue_button.text() == "Add 1 to queue"
    dialog.add_ticked()
    assert dialog.queued == 1

    page.refresh_queue()
    qtbot.waitUntil(lambda: len(page.state.conflicts) == before + 1, timeout=TIMEOUT_MS)
    added = [
        item
        for item in page.state.conflicts
        if item.conflict_type
        in (ConflictType.BORDERLINE, ConflictType.BORDERLINE_ALIGNMENT)
    ]
    assert len(added) == 1

    # It opens like any other item.
    row = page.state.conflicts.index(added[0])
    with qtbot.waitSignal(page.sheet_ready, timeout=TIMEOUT_MS):
        page.queue_table.selectRow(row)
    assert page.current_conflict() == added[0]


def test_the_button_is_on_the_queue_panel(page: ResolvePage):
    assert page.borderline_button.text() == "Borderline..."
    assert page.borderline_button.isVisibleTo(page)
