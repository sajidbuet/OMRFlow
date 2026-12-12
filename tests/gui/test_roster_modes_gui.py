"""The candidate-list modes in the GUI: one per set, common, or ignored."""
# ruff: noqa: F811 - pytest fixtures imported from test_reports_page

from __future__ import annotations

from typing import TYPE_CHECKING

import openpyxl
import pytest
from tests.gui.test_reports_page import (  # noqa: F401 - fixtures
    OPERATOR,
    associate,
    plan,
    prepared,
    reports_page,
    result_template_path,
    template,
)

from omr_scanner.gui.project_config_dialog import ProjectConfigDialog
from omr_scanner.services import reconciliation_store, roster_mode, rosterless_results

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.gui.reports.page import ReportsPage
    from omr_scanner.services import ProjectSession

pytestmark = pytest.mark.gui


def test_the_mode_is_chosen_in_project_configuration(
    qtbot, project_session: ProjectSession
) -> None:
    dialog = ProjectConfigDialog(project_session, operator=OPERATOR)
    qtbot.addWidget(dialog)
    combo = dialog.roster_mode_combo
    assert combo.currentData() == roster_mode.RosterMode.PER_SET.value
    combo.setCurrentIndex(combo.findData(roster_mode.RosterMode.COMMON.value))
    assert roster_mode.is_common(project_session.database)

    reopened = ProjectConfigDialog(project_session, operator=OPERATOR)
    qtbot.addWidget(reopened)
    assert reopened.roster_mode_combo.currentData() == roster_mode.RosterMode.COMMON.value


def test_ignored_list_gives_one_row_that_generates_every_sheet(
    qtbot, project_session: ProjectSession, reports_page: ReportsPage
) -> None:
    roster_mode.set_roster_mode(
        project_session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR
    )
    reports_page.refresh_table()
    row, combined = reports_page.state.sets
    assert row.rosterless and row.set_code == rosterless_results.REPORT_CODE
    assert combined.rosterless and combined.set_code == rosterless_results.COMBINED_CODE
    reports_page.set_table.selectRow(0)
    assert reports_page.generate_xlsx_button.isEnabled()
    assert not reports_page.generate_pdf_button.isEnabled()

    with qtbot.waitSignal(reports_page.reports_generated, timeout=15_000):
        assert reports_page.generate_selected_xlsx()
    (path,) = reports_page._output_dir().glob("*.xlsx")
    workbook = openpyxl.load_workbook(path)
    try:
        sheet = workbook[rosterless_results.RESULT_SHEET_NAME]
        assert {sheet.cell(row=5, column=2).value, sheet.cell(row=6, column=2).value} == {
            "10001", "10002",
        }
    finally:
        workbook.close()


def test_ignored_list_generates_without_any_unscoped_roster(
    qtbot, project_session: ProjectSession, reports_page: ReportsPage
) -> None:
    """A project whose lists are all per set has no unscoped roster: still generates."""
    roster_mode.set_roster_mode(
        project_session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR
    )
    reports_page.state.roster_id = None
    reports_page.refresh_table()
    reports_page.set_table.selectRow(0)
    assert reports_page.generate_xlsx_button.isEnabled()
    assert reports_page.generate_all_button.isEnabled()

    with qtbot.waitSignal(reports_page.reports_generated, timeout=15_000):
        assert reports_page.generate_selected_xlsx()
    assert list(reports_page._output_dir().glob("*.xlsx"))


def test_results_stage_points_to_reports_when_the_list_is_ignored(
    qtbot, project_session: ProjectSession, template, prepared
) -> None:
    from omr_scanner.gui.pages.catalog import WORKFLOW_PAGES
    from omr_scanner.gui.results.page import ROSTER_IGNORED_TEXT, ResultsPage

    roster_mode.set_roster_mode(
        project_session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR
    )
    spec = next(item for item in WORKFLOW_PAGES if item.key == "results")
    page = ResultsPage(spec)
    qtbot.addWidget(page)
    page.on_project_changed(project_session)
    assert page.preflight() == (ROSTER_IGNORED_TEXT,)


def test_calculate_results_writes_the_workbooks_when_the_list_is_ignored(
    qtbot, monkeypatch, project_session: ProjectSession, template, prepared
) -> None:
    from PySide6.QtGui import QDesktopServices

    from omr_scanner.gui.pages.catalog import WORKFLOW_PAGES
    from omr_scanner.gui.results.page import ResultsPage

    opened: list[object] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url))
    roster_mode.set_roster_mode(
        project_session.database, roster_mode.RosterMode.NONE, set_by=OPERATOR
    )
    spec = next(item for item in WORKFLOW_PAGES if item.key == "results")
    page = ResultsPage(spec)
    qtbot.addWidget(page)
    page.on_project_changed(project_session)
    page.set_template(template)
    assert page.score_button.isEnabled()

    with qtbot.waitSignal(page.scored, timeout=15_000):
        page.score_button.click()
    names = sorted(
        path.name for path in project_session.project.layout.exports_dir.glob("*.xlsx")
    )
    assert any(rosterless_results.COMBINED_CODE in name for name in names), names
    assert len(names) >= 2
    assert opened
    assert "Saved" in page.summary_label.text()


def test_common_list_gives_one_combined_row(
    qtbot,
    project_session: ProjectSession,
    reports_page: ReportsPage,
    result_template_path: Path,
) -> None:
    roster_mode.set_roster_mode(
        project_session.database, roster_mode.RosterMode.COMMON, set_by=OPERATOR
    )
    reports_page.refresh_table()
    (row,) = reports_page.state.sets
    assert row.set_code == roster_mode.COMMON_SET_CODE
    reports_page.set_table.selectRow(0)
    associate(reports_page, roster_mode.COMMON_SET_CODE, result_template_path)
    assert reports_page.selected_overview().can_generate

    with qtbot.waitSignal(reports_page.reports_generated, timeout=15_000):
        assert reports_page.generate_selected_xlsx()
    (path,) = reports_page._output_dir().glob("*.xlsx")
    assert roster_mode.COMMON_SET_CODE in path.name
    workbook = openpyxl.load_workbook(path)
    try:
        sheet = workbook.worksheets[0]
        cells = [cell.value for row in sheet.iter_rows() for cell in row]
        assert "Set" in cells
        assert "Answer Key - Set A" in workbook.sheetnames
    finally:
        workbook.close()


def test_the_common_row_names_the_sets_their_keys_and_the_candidates(
    project_session: ProjectSession, reports_page: ReportsPage
) -> None:
    from omr_scanner.services import project_sets

    database = project_session.database
    project_sets.add_set(database, "A")
    project_sets.add_set(database, "B")
    roster_mode.set_roster_mode(database, roster_mode.RosterMode.COMMON, set_by=OPERATOR)
    reports_page.refresh_table()
    heading = reports_page.exam_name_label.text()
    assert "no sets defined" not in heading
    assert "2 set(s) defined" in heading
    (row,) = reports_page.state.sets
    cells = [
        reports_page.set_table.item(0, column).text()
        for column in range(reports_page.set_table.columnCount())
    ]
    # One verified key, for the one set scripts were read as - named, with
    # its own revision (not "rev 0").
    assert "Verified (Set A rev 1)" in cells
    assert row.candidate_count == 3
    assert "3" in cells


def test_a_common_list_imported_after_opening_is_seen(
    project_session: ProjectSession, reports_page: ReportsPage
):
    """The page read no list when the project opened; one was imported since.

    Reported on 2026-12-12: export was blocked with "No common candidate list
    has been imported" while the list was imported and active, because the
    page read the list only when the project was opened.
    """
    database = project_session.database
    roster_mode.set_roster_mode(database, roster_mode.RosterMode.COMMON, set_by=OPERATOR)
    active = reconciliation_store.active_roster(database, None)
    assert active is not None
    reports_page.state.roster_id = None  # as read before the import
    reports_page.refresh_table()
    (row,) = reports_page.state.sets
    assert "No common candidate list" not in row.blocker
    assert reports_page.state.roster_id == active.roster_id


def test_a_re_imported_list_replaces_the_one_read_at_opening(
    project_session: ProjectSession, reports_page: ReportsPage
):
    database = project_session.database
    roster_mode.set_roster_mode(database, roster_mode.RosterMode.COMMON, set_by=OPERATOR)
    active = reconciliation_store.active_roster(database, None)
    assert active is not None
    reports_page.state.roster_id = active.roster_id + 1_000  # an old, replaced list
    reports_page.refresh_table()
    assert reports_page.state.roster_id == active.roster_id
