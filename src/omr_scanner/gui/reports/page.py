"""Result Management: per-set templates, readiness, and report generation.

    ┌───────────────────────────────────────────────────────────────┐
    │ Select/Change Template · Layout... · Preview                   │
    │ Generate XLSX · Generate PDF (Rollwise/Meritwise) · Generate All│
    ├───────────────────────────────┬────────────────────────────────┤
    │ set table                     │ export readiness of the         │
    │ (Set, candidates, key,        │ selected set: one verdict line, │
    │  template, status)            │ then every issue, blocking first│
    └───────────────────────────────┴────────────────────────────────┘

Three rules the page is arranged around, matching Phase 8's Results page:

* **Nothing is generated on the GUI thread.** Every generation runs in
  :class:`~omr_scanner.gui.reports.worker.ReportGenerationWorker`.
* **A blocked set is a row with a reason**, not an absence from the list -
  the same "nothing that cannot be scored is hidden" rule Phase 8 follows.
* **Generating one set is independent of every other.** "Generate All Sets"
  reports each set's own outcome; one failure never hides another's success.
"""

from __future__ import annotations

import html
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.domain.reporting import ReadinessIssueKind
from omr_scanner.errors import OMRScannerError
from omr_scanner.gui import session_close
from omr_scanner.gui.icons import load_icon
from omr_scanner.gui.pages.base_page import WorkflowPage
from omr_scanner.gui.reports.layout_dialog import ReportLayoutDialog
from omr_scanner.gui.reports.template_dialog import TemplateMappingDialog
from omr_scanner.gui.reports.worker import ReportGenerationWorker, ReportJob, ReportRunResult
from omr_scanner.gui.ui_scale import scale_layout
from omr_scanner.gui.widgets.buttons import set_available
from omr_scanner.services import (
    project_sets,
    reconciliation_store,
    report_store,
    roster_mode,
    rosterless_results,
    scan_sessions,
    scoring_store,
    session_finish,
    session_scope,
    set_attendance,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from omr_scanner.domain.reporting import ReadinessIssue, ReadinessReport
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.gui.pages.catalog import WorkflowPageSpec
    from omr_scanner.reporting.excel import LayoutSettings
    from omr_scanner.services import ProjectDatabase, ProjectSession
    from omr_scanner.services.report_store import SetOverview, StoredTemplateAssociation
    from omr_scanner.services.report_template import ReportColumnMapping

_LOGGER = logging.getLogger(__name__)

SET_COLUMNS: tuple[str, ...] = (
    "Set", "Description", "Attendance / template", "Candidates",
    "Scripts", "Scored", "Answer key", "Status",
)
"""The §14 columns: which set, what it is for, where its layout comes from,
how many candidates it has, and whether it can be generated."""

NO_SETS_TEXT = (
    "This project defines no examination sets. Add them in "
    "<b>File &gt; Project Configuration...</b>, then assign each one an "
    "attendance workbook on the <b>Attendance</b> stage."
)

NO_ATTENDANCE_STATUS = "No attendance file"
NO_TEMPLATE_STATUS = "No result template"

# ----------------------------------------------------------------------
# Export readiness, shown permanently beside the set table
# ----------------------------------------------------------------------
ISSUE_COLUMNS: tuple[str, ...] = ("Effect", "Issue", "Fix on")

BLOCKS_EXPORT = "Blocks export"
EXPORT_AS_INCOMPLETE = "Incomplete"
CLOSES_ON_EXPORT = "Session open"
WARNING_ONLY = "Warning"

BLOCKED_COLOUR = "#a4262c"
CAUTION_COLOUR = "#8a5a00"
READY_COLOUR = "#1b7f3b"

EFFECT_COLOURS: dict[str, str] = {
    BLOCKS_EXPORT: BLOCKED_COLOUR,
    EXPORT_AS_INCOMPLETE: CAUTION_COLOUR,
    CLOSES_ON_EXPORT: CAUTION_COLOUR,
    WARNING_ONLY: CAUTION_COLOUR,
}
EFFECT_HELP: dict[str, str] = {
    BLOCKS_EXPORT: "Final export is refused until this is fixed. Preview still works.",
    EXPORT_AS_INCOMPLETE: (
        "Final export is possible, but only after you confirm "
        "'Export incomplete results'; the workbook is then marked INCOMPLETE."
    ),
    CLOSES_ON_EXPORT: (
        "Final export offers to close the scan session first; nothing else is needed."
    ),
    WARNING_ONLY: "Worth checking, but it does not stop final export.",
}
ISSUES_TABLE_HELP = (
    "Everything that affects this set's final export, blocking issues first. "
    "Double-click an issue to go to where it is fixed."
)

RESCANS_DESTINATION = "resolve:rescans"
RESOLVE_DESTINATION = "resolve:batch"


@dataclass(frozen=True, slots=True)
class FixLocation:
    """Where a readiness issue is usually fixed."""

    label: str
    stage: str | None
    """A stage key for ``show_page``, one of the two Resolve destinations,
    or ``None`` when it is fixed on this page (nothing to go to)."""
    help: str = ""


_HERE_TEMPLATE = FixLocation(
    "This page", None, "Use Select Template... for the selected set."
)
_ATTENDANCE = FixLocation(
    "Attendance", "attendance", "Double-click to open the Attendance stage."
)
_RESULTS = FixLocation(
    "Results", "results", "Double-click to open Results, then score or recalculate."
)
FIX_LOCATIONS: dict[ReadinessIssueKind | None, FixLocation] = {
    ReadinessIssueKind.NO_TEMPLATE: _HERE_TEMPLATE,
    ReadinessIssueKind.TEMPLATE_UNREADABLE: _HERE_TEMPLATE,
    ReadinessIssueKind.TEMPLATE_MAPPING_AMBIGUOUS: _HERE_TEMPLATE,
    ReadinessIssueKind.DUPLICATE_ROLL_IN_TEMPLATE: _HERE_TEMPLATE,
    ReadinessIssueKind.RANK_MISMATCH: FixLocation(
        "This page", None, "Check Report Layout... and the template's rank column."
    ),
    ReadinessIssueKind.NO_VERIFIED_KEY: FixLocation(
        "Answer Key", "answer_key", "Double-click to open the Answer Key stage."
    ),
    ReadinessIssueKind.SESSION_OPEN: FixLocation(
        "Generate", None, "Generating a final export offers to close the session."
    ),
    ReadinessIssueKind.SCORING_INCOMPLETE: _RESULTS,
    ReadinessIssueKind.STALE_RESULT: _RESULTS,
    ReadinessIssueKind.PRESENT_WITHOUT_SCORE: _RESULTS,
    ReadinessIssueKind.RECONCILIATION_INCOMPLETE: _ATTENDANCE,
    ReadinessIssueKind.CANDIDATE_NOT_IN_PROJECT: _ATTENDANCE,
    ReadinessIssueKind.CANDIDATE_MISSING_FROM_TEMPLATE: _ATTENDANCE,
    ReadinessIssueKind.DUPLICATE_REGISTERED_CANDIDATE: _ATTENDANCE,
    ReadinessIssueKind.ABSENTEE_STATUS_MISMATCH: _ATTENDANCE,
    ReadinessIssueKind.ABSENT_WITH_UNRESOLVED_SCRIPT: _ATTENDANCE,
    ReadinessIssueKind.UNRESOLVED_EXCEPTION: _ATTENDANCE,
    ReadinessIssueKind.SHEET_DEFERRED: _ATTENDANCE,
    ReadinessIssueKind.SET_MISMATCH: FixLocation(
        "Resolve", RESOLVE_DESTINATION, "Double-click to review the set codes on Resolve."
    ),
    ReadinessIssueKind.RESCAN_OUTSTANDING: FixLocation(
        "Resolve - Rescans", RESCANS_DESTINATION,
        "Double-click to settle it: link the rescan, undo the reject, "
        "or mark No Rescan Coming.",
    ),
}


def issue_effect(issue: ReadinessIssue) -> str:
    """What ``issue`` does to a final export, as the table's *Effect* cell."""
    if not issue.blocking:
        return WARNING_ONLY
    if issue.kind is ReadinessIssueKind.SESSION_OPEN:
        return CLOSES_ON_EXPORT
    if issue.kind.is_acknowledgeable:
        return EXPORT_AS_INCOMPLETE
    return BLOCKS_EXPORT


_EFFECT_ORDER = (BLOCKS_EXPORT, EXPORT_AS_INCOMPLETE, CLOSES_ON_EXPORT, WARNING_ONLY)


def _issue_order(issue: ReadinessIssue) -> int:
    return _EFFECT_ORDER.index(issue_effect(issue))


def readiness_verdict(report: ReadinessReport) -> str:
    """One line saying whether the set can be finally exported, and what stops it."""
    effects = [issue_effect(issue) for issue in report.issues]
    hard = effects.count(BLOCKS_EXPORT)
    incomplete = effects.count(EXPORT_AS_INCOMPLETE)
    session_open = CLOSES_ON_EXPORT in effects
    warnings = effects.count(WARNING_ONLY)
    warned = f" · {warnings} warning(s) below do not block it." if warnings else ""
    if hard:
        return (
            f"<span style='color:{BLOCKED_COLOUR}'><b>Not ready for final export:</b> "
            f"{hard} issue(s) must be fixed first.</span> Preview still works. "
            "Double-click an issue to go to where it is fixed."
        )
    if incomplete:
        return (
            f"<span style='color:{CAUTION_COLOUR}'><b>Can be exported only as "
            f"INCOMPLETE:</b> {incomplete} sheet issue(s) remain.</span> Settle them, "
            "or confirm <i>Export incomplete results</i> when generating." + warned
        )
    if session_open:
        return (
            f"<span style='color:{CAUTION_COLOUR}'><b>Ready once the scan session "
            "closes.</b></span> Generating a final export offers to close it." + warned
        )
    return f"<span style='color:{READY_COLOUR}'><b>Ready for final export.</b></span>" + warned


@dataclass(frozen=True, slots=True)
class SetRow:
    """One row of the set table: a defined set, or a legacy evidence-only one.

    Carries the attributes the Phase 9 page already exposed
    (:attr:`set_code`, :attr:`template`, :attr:`report_readiness_label`,
    :attr:`key_revision`) so that everything reading a row keeps working,
    plus what Part 2 needs to generate each set independently.

    :attr:`set_id` is the persistent identity (§3): empty **only** for a set
    this project knows about from evidence alone - a code found on scored
    scripts or an answer key in a project that has never had sets defined.
    Such a row is generated the pre-Part-2 way; a defined set never is.
    """

    set_id: str
    set_code: str
    description: str = ""
    attendance_file: str = ""
    template_file: str = ""
    candidate_count: int = 0
    blocker: str = ""
    overview: SetOverview | None = None
    rosterless: bool = False
    """The one row of an examination that ignores its candidate list: a
    generated result for every scanned sheet, needing no template."""
    key_summary: str = ""
    """The answer-key column's text when one revision cannot describe the row
    (the combined result of a common list: one verified key per set)."""

    @property
    def is_defined(self) -> bool:
        """Whether this row is a set the project actually defines."""
        return bool(self.set_id)

    @property
    def template(self) -> StoredTemplateAssociation | None:
        """The associated result template, if any."""
        return self.overview.template if self.overview is not None else None

    @property
    def key_revision(self) -> int:
        """The verified answer key's revision, or ``0``."""
        return self.overview.key_revision if self.overview is not None else 0

    @property
    def has_verified_key(self) -> bool:
        """Whether this set has a verified answer key."""
        return self.overview.has_verified_key if self.overview is not None else False

    @property
    def script_count(self) -> int:
        """How many scripts were read as this set."""
        return self.overview.script_count if self.overview is not None else 0

    @property
    def scored_count(self) -> int:
        """How many of them were scored."""
        return self.overview.scored_count if self.overview is not None else 0

    @property
    def can_generate(self) -> bool:
        """Whether this set has everything a result needs."""
        if self.rosterless:
            return True
        if not self.is_defined:
            return self.template is not None
        return not self.blocker and self.template is not None

    @property
    def report_readiness_label(self) -> str:
        """A one-word status for the "Status" column.

        A defined set answers "what is missing" from its *own* attendance and
        template first: a set nobody has given a workbook to is not
        "Template required" in the abstract, it has no attendance file yet,
        and saying so is what §15 asks for.
        """
        if self.rosterless:
            return "Ready"
        if self.is_defined and self.blocker:
            return (
                NO_ATTENDANCE_STATUS
                if not self.attendance_file
                else NO_TEMPLATE_STATUS
            )
        if self.overview is not None:
            return self.overview.report_readiness_label
        return NO_TEMPLATE_STATUS


@dataclass
class ReportsPageState:
    """Everything the page is currently looking at."""

    session: ProjectSession | None = None
    template: OmrTemplate | None = None
    roster_id: int | None = None
    """The project's single *unscoped* roster, for legacy evidence-only sets.

    A defined set never reads this: its roster is resolved from its own
    ``set_id`` (§19). ``None`` in a project whose attendance is entirely
    per-set, which is the ordinary Part 2 state."""
    batch_id: str | None = None
    """The selected session's downstream **store** - derived from
    :attr:`scan_session_id` (0.1.1 phase 4)."""
    scan_session_id: str | None = None
    """The scan session reported on: the authoritative selection (default:
    the active session)."""
    reviewer: str = ""
    project_name: str = ""
    exam_name: str = ""
    sets: list[SetRow] = field(default_factory=list)


class ReportsPage(WorkflowPage):
    """Associate templates, check readiness, and generate result reports."""

    reports_generated = Signal()
    """Emitted whenever a generation run finishes."""

    def __init__(self, spec: WorkflowPageSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent, expand=True, show_summary=False, compact=True)
        self.setObjectName("reportsPage")
        self.state = ReportsPageState()
        self._worker: ReportGenerationWorker | None = None
        self._workers: list[ReportGenerationWorker] = []
        self._closing = False
        # The selected set's readiness issues, in the order the table shows them.
        self._shown_issues: list[ReadinessIssue] = []
        # Earlier exports the operator chose to replace, per set code; removed
        # once that set's new outputs exist (see _on_generated).
        self._pending_replace: dict[str, tuple[Path, ...]] = {}
        # Whether the finished run is a preview to open for the operator.
        self._open_on_finish = False

        self.body.addWidget(self._build_exam_heading())
        self.body.addWidget(self._build_command_bar())
        self.body.addWidget(self._build_progress_bar())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_set_table())
        splitter.addWidget(self._build_detail_panel())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        self.body.addWidget(splitter, stretch=1)

        self._update_enabled()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_exam_heading(self) -> QWidget:
        """The examination this project is reporting on, named once (§14).

        Distinct from the project's folder name, which is what the output
        files are named after - see
        :attr:`ReportsPageState.project_name`.
        """
        panel = QWidget()
        panel.setObjectName("reportsExamHeading")
        layout = QVBoxLayout(panel)
        scale_layout(layout, margins=(0, 0, 0, 4))

        self.exam_name_label = QLabel("")
        self.exam_name_label.setObjectName("reportsExamNameLabel")
        self.exam_name_label.setWordWrap(True)
        self.exam_name_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.exam_name_label)
        return panel

    def _build_command_bar(self) -> QWidget:
        box = QGroupBox("Result Management")
        box.setObjectName("reportsCommandBar")
        layout = QHBoxLayout(box)

        self.select_template_button = QPushButton(
            load_icon("folder-open"), "Select Template..."
        )
        self.select_template_button.setObjectName("selectTemplateButton")
        self.select_template_button.setToolTip(
            "Choose the result/absentee workbook for the selected set."
        )
        self.select_template_button.clicked.connect(self.prompt_select_template)
        layout.addWidget(self.select_template_button)

        self.layout_button = QPushButton(load_icon("pencil"), "Report Layout...")
        self.layout_button.setObjectName("reportLayoutButton")
        self.layout_button.clicked.connect(self.configure_layout)
        layout.addWidget(self.layout_button)

        self.preview_button = QPushButton(load_icon("scan"), "Preview")
        self.preview_button.setObjectName("previewResultButton")
        self.preview_button.setToolTip(
            "Open a draft of the selected set's workbook in your spreadsheet "
            "application. Every readiness issue is shown as a warning rather "
            "than blocking - a preview may look incomplete. Drafts are kept in "
            "a temporary folder, not in the project's exports."
        )
        self.preview_button.clicked.connect(self.preview_selected)
        layout.addWidget(self.preview_button)

        self.generate_xlsx_button = QPushButton(load_icon("save"), "Generate XLSX")
        self.generate_xlsx_button.setObjectName("generateXlsxButton")
        self.generate_xlsx_button.clicked.connect(self.generate_selected_xlsx)
        layout.addWidget(self.generate_xlsx_button)

        self.generate_pdf_button = QPushButton(load_icon("save"), "Generate PDF")
        self.generate_pdf_button.setObjectName("generatePdfButton")
        self.generate_pdf_button.setToolTip(
            "Generate the selected set's Rollwise and Meritwise PDFs "
            "(requires LibreOffice)."
        )
        self.generate_pdf_button.clicked.connect(self.generate_selected_pdf)
        layout.addWidget(self.generate_pdf_button)

        self.generate_all_button = QPushButton(load_icon("circle-check"), "Generate All Sets")
        self.generate_all_button.setObjectName("generateAllSetsButton")
        self.generate_all_button.clicked.connect(self.generate_all_sets)
        layout.addWidget(self.generate_all_button)
        return box

    def _build_progress_bar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("reportsProgressPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setObjectName("reportsProgressBar")
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.generation_status_label = QLabel("")
        self.generation_status_label.setObjectName("generationStatusLabel")
        self.generation_status_label.setWordWrap(True)
        self.generation_status_label.setTextFormat(Qt.TextFormat.RichText)
        self.generation_status_label.setOpenExternalLinks(True)
        self.generation_status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        layout.addWidget(self.generation_status_label)
        return panel

    def _build_set_table(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("reportsSetTablePanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        self.set_table = QTableWidget(0, len(SET_COLUMNS))
        self.set_table.setObjectName("reportsSetTable")
        self.set_table.setHorizontalHeaderLabels(list(SET_COLUMNS))
        self.set_table.verticalHeader().setVisible(False)
        self.set_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.set_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.set_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.set_table.setAlternatingRowColors(True)
        self.set_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.set_table.horizontalHeader().setStretchLastSection(True)
        self.set_table.itemSelectionChanged.connect(self._on_set_selected)
        layout.addWidget(self.set_table, stretch=1)
        return panel

    def _build_detail_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("reportsDetailPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        self.detail_label = QLabel("Select a set to see its readiness.")
        self.detail_label.setObjectName("reportsDetailLabel")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.detail_label)

        self.readiness_label = QLabel("")
        self.readiness_label.setObjectName("reportsReadinessLabel")
        self.readiness_label.setWordWrap(True)
        self.readiness_label.setTextFormat(Qt.TextFormat.RichText)
        self.readiness_label.setVisible(False)
        layout.addWidget(self.readiness_label)

        self.issues_table = QTableWidget(0, len(ISSUE_COLUMNS))
        self.issues_table.setObjectName("reportsIssuesTable")
        self.issues_table.setHorizontalHeaderLabels(list(ISSUE_COLUMNS))
        self.issues_table.verticalHeader().setVisible(False)
        self.issues_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.issues_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.issues_table.setWordWrap(True)
        header = self.issues_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.issues_table.setToolTip(ISSUES_TABLE_HELP)
        self.issues_table.cellDoubleClicked.connect(self._on_issue_activated)
        layout.addWidget(self.issues_table, stretch=1)
        return panel

    # ------------------------------------------------------------------
    # Project lifecycle
    # ------------------------------------------------------------------
    def on_project_changed(self, session: ProjectSession | None) -> None:
        """Adopt an opened project, or clear everything when one closes."""
        self.state.session = session
        self.state.sets = []
        self.state.roster_id = None
        self.state.batch_id = None
        self.state.scan_session_id = None
        self.state.project_name = session.name if session is not None else ""
        self.state.exam_name = session.exam_name if session is not None else ""
        if session is not None:
            # The project's *unscoped* roster, used only by a legacy
            # evidence-only set. A defined set resolves its own from its
            # set_id, and passing `None` here asks for exactly the unscoped
            # one rather than "whichever roster is active".
            roster = reconciliation_store.active_roster(session.database, None)
            self.state.roster_id = roster.roster_id if roster else None
            # The active scan session - never "the most recently updated
            # batch" (0.1.1 phase 4: the session is the selection).
            self._select_session(scan_sessions.downstream_session_id(session.database))
        self.refresh_table()
        self._update_enabled()

    @property
    def database(self) -> ProjectDatabase | None:
        """The open project's database, or ``None``."""
        return self.state.session.database if self.state.session is not None else None

    def set_reviewer(self, name: str) -> None:
        """Adopt the configured reviewer name - who generation is attributed to."""
        self.state.reviewer = name.strip()

    def set_template(self, template: OmrTemplate | None) -> None:
        """Adopt the template the batch was read with."""
        self.state.template = template
        self.refresh_table()
        self._update_enabled()

    def set_session(self, scan_session_id: str | None, *, refresh: bool = True) -> None:
        """Report on one scan session (the authoritative selection).

        ``refresh=False`` adopts the session without rebuilding the table, for
        a caller that redraws it later (the main window, when the stage is
        next shown: the rebuild reads every result of the session).
        """
        self._select_session(scan_session_id)
        if refresh:
            self.refresh_table()
        self._update_enabled()

    def set_batch(self, batch_id: str) -> None:
        """Compatibility: report on the scan session ``batch_id`` belongs to."""
        database = self.database
        self.set_session(
            session_scope.session_of(database, batch_id) if database is not None else None
        )

    def _select_session(self, scan_session_id: str | None) -> None:
        database = self.database
        self.state.scan_session_id = scan_session_id
        self.state.batch_id = None
        if database is not None and scan_session_id is not None:
            try:
                self.state.batch_id = session_scope.store(database, scan_session_id)
            except session_scope.SessionScopeError:
                self.state.scan_session_id = None

    def _scope_id(self) -> str | None:
        """The selected session id (derived from the store for a direct caller)."""
        database = self.database
        if self.state.scan_session_id is not None:
            return self.state.scan_session_id
        if database is not None and self.state.batch_id is not None:
            return session_scope.session_of(database, self.state.batch_id)
        return None

    # ------------------------------------------------------------------
    # The set table
    # ------------------------------------------------------------------
    def refresh_table(self) -> None:
        """Re-read the project's sets and rebuild the table.

        Rows are **every defined set** (§14), each carrying its own
        attendance file, its own result template and its own candidate count,
        followed by any set code this project knows about from evidence alone
        that no defined set covers.

        That second group is what keeps a project made before sets existed
        working (§29): its results, answer keys and templates are still
        reachable and still generate exactly as they did. A project that has
        defined its sets sees the first group and, normally, nothing else.
        """
        database = self.database
        selected = self.selected_set_code()

        if database is None:
            self.state.sets = []
        else:
            # Re-read every time: a candidate list imported (or re-imported)
            # on the Attendance stage after the project was opened must be
            # seen here, not the one - or the none - there was at opening.
            roster = reconciliation_store.active_roster(database, None)
            self.state.roster_id = roster.roster_id if roster else None
            self.state.sets = self._build_rows(database)
        self._rebuild_table()
        self._restore_selection(selected)
        self._refresh_exam_heading()

    def _build_rows(self, database: ProjectDatabase) -> list[SetRow]:
        """Assemble one row per defined set, then per uncovered legacy code.

        An examination with a common candidate list has one row (the combined
        result); one that ignores its list has two (every scanned sheet per set,
        and every set combined into a single merit list).
        """
        mode = roster_mode.roster_mode(database)
        if mode is roster_mode.RosterMode.NONE:
            return [
                SetRow(
                    set_id="", set_code=rosterless_results.REPORT_CODE,
                    description=(
                        "Candidate list ignored - a result for every scanned sheet, "
                        "one workbook per set"
                    ),
                    rosterless=True,
                ),
                SetRow(
                    set_id="", set_code=rosterless_results.COMBINED_CODE,
                    description=(
                        "Candidate list ignored - every set combined into one "
                        "workbook with a single merit list"
                    ),
                    rosterless=True,
                ),
            ]
        if mode is roster_mode.RosterMode.COMMON:
            return [self._common_row(database)]
        overviews: dict[str, SetOverview] = {}
        scope_id = self._scope_id()
        if self.state.roster_id is not None and scope_id is not None:
            overviews = {
                item.set_code: item
                for item in session_scope.overview(database, self.state.roster_id, scope_id)
            }

        rows: list[SetRow] = []
        covered: set[str] = set()
        for status in set_attendance.attendance_overview(database):
            exam_set = status.exam_set
            covered.add(exam_set.code)
            overview = overviews.get(exam_set.code)
            if overview is None and self.state.batch_id is not None:
                overview = self._overview_for_defined_set(database, status)
            rows.append(
                SetRow(
                    set_id=exam_set.set_id,
                    set_code=exam_set.code,
                    description=exam_set.description,
                    attendance_file=status.attendance_file,
                    template_file=status.template_file,
                    candidate_count=status.candidate_count,
                    blocker=self._blocker_for(status),
                    overview=overview,
                )
            )

        for code, overview in sorted(overviews.items()):
            if code in covered:
                continue
            rows.append(SetRow(set_id="", set_code=code, overview=overview))
        if sum(1 for row in rows if row.is_defined) > 1:
            # Every set's candidates in one workbook, with one merit list.
            rows.append(
                SetRow(
                    set_id="", set_code=rosterless_results.COMBINED_CODE,
                    description=(
                        "All sets combined - one merit list from every set's "
                        "candidate list (calculate results first)"
                    ),
                    rosterless=True,
                )
            )
        return rows

    def _common_row(self, database: ProjectDatabase) -> SetRow:
        """The combined result's row: every set, read against the common list."""
        scope_id = self._scope_id()
        parts: tuple[SetOverview, ...] = ()
        if self.state.roster_id is not None and scope_id is not None:
            parts = session_scope.overview(database, self.state.roster_id, scope_id)
        scripted = [item for item in parts if item.script_count]
        template = report_store.get_template_association(
            database, roster_mode.COMMON_SET_CODE
        )
        overview = report_store.SetOverview(
            set_code=roster_mode.COMMON_SET_CODE,
            script_count=sum(item.script_count for item in parts),
            scored_count=sum(item.scored_count for item in parts),
            blocked_count=sum(item.blocked_count for item in parts),
            has_verified_key=bool(scripted) and all(item.has_verified_key for item in scripted),
            policy_revision=parts[0].policy_revision if parts else 0,
            template=template,
        )
        roster = (
            reconciliation_store.active_roster(database, None)
            if self.state.roster_id is not None
            else None
        )
        blocker = ""
        if roster is None:
            blocker = (
                "No common candidate list has been imported. Choose it on the "
                "Attendance stage."
            )
        elif template is None:
            blocker = (
                "The common candidate list has no result template (a CSV has no "
                "layout, and a workbook needs a marks column). Choose one with "
                "Select Template."
            )
        keys = scoring_store.verified_keys(database)
        verified = [
            f"Set {item.set_code} rev {keys[item.set_code].revision}"
            for item in scripted
            if item.has_verified_key and keys.get(item.set_code) is not None
        ]
        if verified and overview.has_verified_key:
            key_summary = "Verified (" + ", ".join(verified) + ")"
        elif scripted:
            missing = [f"Set {item.set_code}" for item in scripted if not item.has_verified_key]
            key_summary = "Not verified: " + ", ".join(missing)
        else:
            key_summary = "Not verified"
        return SetRow(
            set_id="", set_code=roster_mode.COMMON_SET_CODE,
            key_summary=key_summary,
            description="All sets - one common candidate list, one combined result",
            attendance_file=roster.source_name if roster is not None else "",
            template_file=template.template_path if template is not None else "",
            candidate_count=roster.candidate_count if roster is not None else 0,
            blocker=blocker,
            overview=overview,
        )

    def _overview_for_defined_set(
        self, database: ProjectDatabase, status: set_attendance.SetAttendanceStatus
    ) -> SetOverview | None:
        """Counts for a defined set, read against **its own** roster.

        The project-wide overview is computed from the unscoped roster and so
        says nothing about a set whose candidates live in its own. Reading it
        again per set is the only way those counts can be about the right
        candidates (§19).
        """
        scope_id = self._scope_id()
        if status.roster is None or scope_id is None:
            return None
        for item in session_scope.overview(database, status.roster.roster_id, scope_id):
            if item.set_code == status.exam_set.code:
                return item
        return None

    def _blocker_for(self, status: set_attendance.SetAttendanceStatus) -> str:
        """Why this defined set cannot be generated yet, or ``""``.

        Deliberately the service's own wording - the same sentence the
        generation refusal carries - so the table and the failure an operator
        eventually sees cannot disagree (§15).
        """
        if not status.has_attendance:
            return (
                "No attendance/template workbook has been assigned to "
                f"Set {status.exam_set.code}."
            )
        if status.association is None:
            return (
                f"Set {status.exam_set.code} has no result template. "
                f"{status.template_blocker}"
            ).strip()
        return ""

    def _refresh_exam_heading(self) -> None:
        if not self.state.exam_name:
            self.exam_name_label.setText("")
            return
        # The project's sets, not the table's rows: an examination with one
        # common candidate list has a single combined row and still two sets.
        database = self.database
        defined = len(project_sets.list_sets(database)) if database is not None else 0
        suffix = (
            f" · {defined} set(s) defined"
            if defined
            else " · no sets defined - see File &gt; Project Configuration..."
        )
        scope_text = ""
        if database is not None and self.state.batch_id is not None:
            scope = report_store.session_scope(database, self.state.batch_id)
            if scope.provisional:
                stale = ""
                if scope.scan_session_id is not None:
                    info = scan_sessions.get_scan_session(database, scope.scan_session_id)
                    if info is not None and info.final_outputs_stale_since is not None:
                        # Reopened (revised phase 8): the per-set Final Export
                        # column says which outputs are stale.
                        stale = " It was reopened: final exports made while closed are stale."
                scope_text = (
                    f"<br><span style='color:#8a5a00'><b>Provisional</b> - scan session "
                    f"'{html.escape(scope.name)}' is open; Final Export closes it first."
                    f"{stale}</span>"
                )
            elif scope.scan_session_id is not None:
                scope_text = f"<br>Scan session '{html.escape(scope.name)}' · closed"
        self.exam_name_label.setText(
            f"<b>Exam:</b> {self.state.exam_name}{suffix}{scope_text}"
        )

    def _rebuild_table(self) -> None:
        self.set_table.blockSignals(True)
        self.set_table.setRowCount(len(self.state.sets))
        for row, item in enumerate(self.state.sets):
            key_status = item.key_summary or (
                f"Verified (rev {item.key_revision})"
                if item.has_verified_key
                else "Not verified"
            )
            source = item.template_file or (
                item.template.sheet_name if item.template else "Not selected"
            )
            values = (
                item.set_code,
                item.description,
                source,
                str(item.candidate_count) if item.is_defined or item.candidate_count else "-",
                str(item.script_count),
                str(item.scored_count),
                key_status,
                item.report_readiness_label + self._final_export_suffix(item),
            )
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == 0:
                    # The row's identity travels with it: every action reads
                    # `set_id` from here rather than inferring the set from a
                    # row position or the displayed code (§3).
                    cell.setData(Qt.ItemDataRole.UserRole, item.set_id)
                if item.blocker:
                    cell.setToolTip(item.blocker)
                self.set_table.setItem(row, column, cell)
        self.set_table.blockSignals(False)

    def final_export_status(self, row: SetRow) -> report_store.FinalExportStatus | None:
        """The state of ``row``'s latest Final Export from this session."""
        database = self.database
        if database is None or self.state.batch_id is None:
            return None
        return report_store.final_export_status(database, self.state.batch_id, row.set_code)

    def _final_export_suffix(self, row: SetRow) -> str:
        status = self.final_export_status(row)
        if status is None or status.state == "none":
            return ""
        return f" · {status.label}"

    def _restore_selection(self, set_code: str | None) -> None:
        """Reselect a set by code, which is unique across every row.

        A defined set's code is unique by construction (Part 1), and a legacy
        row is only ever added for a code no defined set already covers - so
        no two rows can share one.
        """
        if set_code is not None:
            for row, item in enumerate(self.state.sets):
                if item.set_code == set_code:
                    self.set_table.selectRow(row)
                    self._show_detail(item)
                    return
        self._show_detail(None)

    def _on_set_selected(self) -> None:
        """Show the newly selected set's readiness (which also updates the buttons)."""
        self._show_detail(self.selected_overview())

    def selected_overview(self) -> SetRow | None:
        """The set the table has selected, if any."""
        row = self.set_table.currentRow()
        if 0 <= row < len(self.state.sets):
            return self.state.sets[row]
        return None

    def selected_set_code(self) -> str | None:
        """The set code currently selected, if any."""
        overview = self.selected_overview()
        return overview.set_code if overview else None

    def selected_set_id(self) -> str | None:
        """The selected row's persistent set id, or ``None``.

        ``""`` for a legacy evidence-only row, which is a meaningful value -
        it says "this row names a set the project does not define" - so the
        absence of a selection is ``None`` rather than an empty string.
        """
        overview = self.selected_overview()
        return overview.set_id if overview is not None else None

    # ------------------------------------------------------------------
    # Template association
    # ------------------------------------------------------------------
    def prompt_select_template(self) -> bool:
        """Ask for a workbook, then let the operator confirm its mapping.

        Owns two modal dialogs (the native file picker and
        :class:`~omr_scanner.gui.reports.template_dialog.TemplateMappingDialog`)
        and contains no logic of its own - the same split every other
        command on this window follows, so that :meth:`associate_template`
        is what a test drives instead of a dialog neither Qt's offscreen
        platform nor a headless test runner can click through.
        """
        set_code = self.selected_set_code()
        database = self.database
        if set_code is None or database is None:
            return False
        chosen, _ = QFileDialog.getOpenFileName(
            self, f"Select Result Template for Set {set_code}", "", "Excel Workbooks (*.xlsx)"
        )
        if not chosen:
            return False
        from pathlib import Path

        dialog = TemplateMappingDialog(Path(chosen), set_code, self)
        if dialog.exec() != TemplateMappingDialog.DialogCode.Accepted:
            return False
        mapping = dialog.current_mapping()
        if mapping is None:
            return False
        return self.associate_template(set_code, Path(chosen), mapping, dialog.sheet_name)

    def associate_template(
        self, set_code: str, path: Path, mapping: ReportColumnMapping, sheet_name: str
    ) -> bool:
        """Store ``path``/``mapping`` as ``set_code``'s result template.

        Contains no dialog and no modal loop, which is precisely why it is
        split from :meth:`prompt_select_template`: a test supplies an
        already-decided mapping (from
        :func:`~omr_scanner.services.report_template.preview_template` or a
        driven, never-``exec``'d
        :class:`~omr_scanner.gui.reports.template_dialog.TemplateMappingDialog`)
        instead of one a person chose by hand.
        """
        database = self.database
        if database is None:
            return False
        # Bind the template to the defined set, not only to its code, so a
        # later correction to the code cannot orphan it (§3). A legacy
        # evidence-only row has no set to bind to and passes ``None``.
        row = next(
            (item for item in self.state.sets if item.set_code == set_code), None
        )
        try:
            report_store.associate_template(
                database, set_code, path, mapping,
                sheet_name=sheet_name, updated_by=self.state.reviewer,
                set_id=row.set_id if row is not None and row.is_defined else None,
                source_kind="manual",
            )
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Template not associated", exc.user_message or str(exc)
            )
            return False
        self.refresh_table()
        return True

    def configure_layout(self) -> bool:
        """Edit the project (or per-set) layout configuration.

        Owns the modal :class:`~omr_scanner.gui.reports.layout_dialog.
        ReportLayoutDialog`; :meth:`apply_layout_settings` is what a test
        drives instead.
        """
        database = self.database
        if database is None:
            return False
        set_code = self.selected_set_code() or ""
        stored = report_store.get_layout_config(database, set_code)
        dialog = ReportLayoutDialog(stored.settings, self)
        if dialog.exec() != ReportLayoutDialog.DialogCode.Accepted:
            return False
        return self.apply_layout_settings(set_code, dialog.settings())

    def apply_layout_settings(self, set_code: str, settings: LayoutSettings) -> bool:
        """Persist ``settings`` for ``set_code`` (``""`` for the project default)."""
        database = self.database
        if database is None:
            return False
        report_store.save_layout_config(
            database, set_code, settings, updated_by=self.state.reviewer
        )
        return True

    # ------------------------------------------------------------------
    # Readiness
    # ------------------------------------------------------------------
    def _readiness_for(
        self, row: SetRow | None, *, for_final_export: bool
    ) -> ReadinessReport | None:
        """Readiness for one row, read against **that row's** roster.

        A defined set is checked against its own attendance list; only a
        legacy evidence-only row falls back to the project's unscoped roster,
        because that is the only roster it has.
        """
        database = self.database
        if row is None or database is None or self.state.batch_id is None:
            return None
        if self.state.template is None or row.rosterless:
            return None

        roster_id = self.state.roster_id
        if row.is_defined:
            try:
                roster_id = report_store.resolve_set_sources(database, row.set_id).roster_id
            except report_store.SetGenerationRefusedError:
                return None
        if roster_id is None:
            return None
        scope_id = self._scope_id()
        assert scope_id is not None  # batch_id was checked above
        return session_scope.readiness(
            database, roster_id, scope_id, self.state.template,
            row.set_code, for_final_export=for_final_export,
        )

    def _show_detail(self, overview: SetRow | None) -> None:
        self.issues_table.setRowCount(0)
        self._shown_issues = []
        self._set_readiness_text("")
        if overview is None:
            self.detail_label.setText(
                NO_SETS_TEXT
                if self.database is not None and not self.state.sets
                else "Select a set to see its readiness."
            )
            self._update_enabled()
            return

        heading = (
            f"<b>Set {overview.set_code}</b> · {overview.report_readiness_label}"
            f"{self._final_export_suffix(overview)}"
        )
        if overview.description:
            heading += f"<br>{overview.description}"
        if overview.attendance_file:
            heading += f"<br><i>Attendance/template:</i> {overview.attendance_file}"
        self.detail_label.setText(heading)

        if overview.blocker:
            # §15: the reason is the whole detail for a set that cannot run.
            self._set_readiness_text(
                f"<span style='color:{BLOCKED_COLOUR}'><b>Cannot be exported yet.</b></span>"
            )
            self._fill_issue_rows([(BLOCKS_EXPORT, overview.blocker, None)])
            self._update_enabled()
            return

        report = self._readiness_for(overview, for_final_export=True)
        if report is not None:
            self._set_readiness_text(readiness_verdict(report))
            ordered = sorted(report.issues, key=_issue_order)
            self._shown_issues = ordered
            self._fill_issue_rows(
                [(issue_effect(issue), issue.message, issue.kind) for issue in ordered]
            )
        self._update_enabled()

    def _set_readiness_text(self, text: str) -> None:
        self.readiness_label.setText(text)
        self.readiness_label.setVisible(bool(text))

    def _fill_issue_rows(
        self, rows: list[tuple[str, str, ReadinessIssueKind | None]]
    ) -> None:
        self.issues_table.setRowCount(len(rows))
        for index, (effect, message, kind) in enumerate(rows):
            where = FIX_LOCATIONS.get(kind) if kind is not None else None
            cells = (effect, message, where.label if where is not None else "")
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(
                    message if column == 1
                    else EFFECT_HELP.get(effect, "") if column == 0
                    else (where.help if where is not None else "")
                )
                if column == 0:
                    item.setForeground(QColor(EFFECT_COLOURS.get(effect, BLOCKED_COLOUR)))
                self.issues_table.setItem(index, column, item)
        self.issues_table.resizeRowsToContents()

    def _on_issue_activated(self, row: int, _column: int = 0) -> bool:
        """Go to where the issue in ``row`` is fixed. Returns whether it went."""
        if not 0 <= row < len(self._shown_issues):
            return False
        where = FIX_LOCATIONS.get(self._shown_issues[row].kind)
        if where is None or where.stage is None:
            return False
        window = self.window()
        batch_id = self.state.batch_id
        if where.stage == RESCANS_DESTINATION:
            if batch_id and hasattr(window, "review_rescans"):
                return bool(window.review_rescans(batch_id))
            return False
        if where.stage == RESOLVE_DESTINATION:
            if batch_id and hasattr(window, "review_batch"):
                return bool(window.review_batch(batch_id))
            return False
        if hasattr(window, "show_page"):
            return bool(window.show_page(where.stage))
        return False

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------
    def _output_dir(self) -> Path:
        assert self.state.session is not None
        return self.state.session.project.layout.exports_dir

    def _incomplete_sets(self, rows: list[SetRow]) -> list[tuple[str, str]]:
        """Sets blocked for final export **only** by rescans or deferrals.

        ``(set code, what is incomplete)`` for each. A set blocked by anything
        else is not offered the acknowledgement - it stays blocked, and its
        readiness issues say why.
        """
        found: list[tuple[str, str]] = []
        for row in rows:
            if row.blocker:
                continue
            report = self._readiness_for(row, for_final_export=True)
            if (
                report is not None
                and report.incomplete_count
                and report.only_acknowledgeable_blocks
            ):
                found.append(
                    (
                        row.set_code,
                        report_store.incomplete_phrase(
                            report.outstanding_rescans, report.deferred_sheets
                        ),
                    )
                )
        return found

    def _acknowledge_if_needed(self, rows: list[SetRow]) -> bool | None:
        """Ask before a final export that would be incomplete.

        Returns:
            ``False`` when nothing needs acknowledging, ``True`` when the
            operator chose *Export incomplete results*, and ``None`` when they
            cancelled - in which case nothing is generated.

        **Never a silent export.** A final export while rejected sheets still
        await their rescan must look like what it is; the acknowledgement is
        recorded in the audit ledger against the operator and written into
        the workbook's Processing Log by the service.
        """
        pending = self._incomplete_sets(rows)
        if not pending:
            return False
        summary = "\n".join(f"• Set {code}: {what}" for code, what in pending)
        return True if self.confirm_incomplete_export(summary) else None

    def confirm_incomplete_export(self, summary: str) -> bool:
        """Show the *Export incomplete results* confirmation. Cancel is the default.

        Separate from :meth:`_acknowledge_if_needed` so a test can replace the
        modal question with an answer, the same split every other dialog on
        this page follows.
        """
        box = QMessageBox(self)
        box.setObjectName("incompleteExportConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Results are incomplete")
        box.setText(
            "Some sheets were rejected as unusable and their rescans have not "
            "been confirmed, or were deferred on the Attendance stage and are "
            f"excluded from scoring:\n\n{summary}\n\nThose sheets have no mark. "
            "Exporting now produces a final report marked as INCOMPLETE, and "
            "the decision is recorded against your name."
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        export = box.addButton(
            "Export incomplete results", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is export

    def _ensure_closed_for_final(self, rows: list[SetRow] | None = None) -> str | None:
        """Final Export needs a CLOSED session: offer to close it in one step.

        Returns:
            ``"closed"`` when the session is (now) closed, ``"acknowledged"``
            when it was just closed with incomplete results the operator
            accepted, or ``None`` when nothing may be exported - the operator
            declined, or a closure blocker remains (listed, nothing changed).

        ARCHITECTURE_NOTES §8.2 / §14.3 (decided, §16 Q4): on an open session
        Final Export offers *Close session and generate final export*, which
        either lists the blockers and closes nothing, or closes the session
        (sealing its batches, audited) and then generates from the
        now-authoritative state.

        Two questions, answered separately. *Can these reports be generated?*
        is this page's own readiness check, asked first - closing for an
        export that then could not run would leave the session closed with
        nothing exported. *May the session close?* has one answer:
        :func:`omr_scanner.services.session_finish.finish_scan_session` (final
        source reconciliation and every phase 7 blocker), through
        :mod:`omr_scanner.gui.session_close`. The page never re-derives it.
        """
        database, project = self.database, self.state.session
        if database is None or project is None or self.state.batch_id is None:
            return None
        scope = report_store.session_scope(database, self.state.batch_id)
        if not scope.provisional or scope.scan_session_id is None:
            return "closed"
        if not self.confirm_close_and_export(scope.name):
            return None
        report_blockers = self._report_blockers(rows or [])
        if report_blockers:
            # Nothing is closed: list the session's own blockers too, from
            # stored state (the read-only preview of the same policy).
            preview = session_finish.finish_blockers(database, scope.scan_session_id)
            self.show_closure_blockers(
                scope.name, report_blockers + session_close.blocker_messages(preview)
            )
            return None
        reason = "Close session and generate final export"
        try:
            outcome = session_close.finish(
                project, scope.scan_session_id, operator=self.state.reviewer, reason=reason
            )
            if not outcome.closed and outcome.blockers and all(
                item.acknowledgeable for item in outcome.blockers
            ):
                soft = session_close.blocker_messages(outcome.blockers)
                if not self.confirm_incomplete_close(scope.name, soft):
                    return None
                outcome = session_close.finish(
                    project,
                    scope.scan_session_id,
                    operator=self.state.reviewer,
                    reason=reason,
                    accept_incomplete=True,
                )
        except OMRScannerError as exc:
            QMessageBox.warning(self, "Scan session not closed", exc.user_message or str(exc))
            return None
        if not outcome.closed:
            self.show_closure_blockers(scope.name, session_close.refusal_messages(outcome))
            return None
        _LOGGER.info("Scan session %s closed for Final Export", scope.scan_session_id)
        self.refresh_table()
        return "acknowledged" if outcome.accepted else "closed"

    def _report_blockers(self, rows: list[SetRow]) -> list[str]:
        """Why the chosen sets' final export could not run even once the session closed.

        Each set's own blocking readiness issues, other than the open session
        and the acknowledgeable rescans / deferrals (those are the session's
        question, answered by the finish policy).
        """
        hard: list[str] = []
        for row in rows:
            if row.blocker:
                hard.append(f"Set {row.set_code}: {row.blocker}")
                continue
            report = self._readiness_for(row, for_final_export=True)
            if report is None:
                continue
            hard.extend(
                f"Set {row.set_code}: {issue.message}"
                for issue in report.issues
                if issue.blocking
                and issue.kind is not ReadinessIssueKind.SESSION_OPEN
                and not issue.kind.is_acknowledgeable
            )
        return hard

    def confirm_close_and_export(self, session_name: str) -> bool:
        """Ask whether to close the open session and generate the final export."""
        box = QMessageBox(self)
        box.setObjectName("closeAndExportConfirmation")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Scan session is open")
        box.setText(
            f"Scan session '{session_name}' is still open, so its results are "
            "provisional. A final export is made from a closed session.\n\n"
            "Close the session now - its batches are sealed and it accepts no new "
            "scans until it is reopened - and generate the final export?"
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        close = box.addButton(
            "Close session and generate final export", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is close

    def show_closure_blockers(self, session_name: str, blockers: list[str]) -> None:
        """List why the session cannot be closed; nothing was changed."""
        shown = blockers[:15]
        more = f"\n• ...and {len(blockers) - len(shown)} more" if len(blockers) > len(shown) else ""
        QMessageBox.information(
            self,
            "Scan session cannot be closed yet",
            f"Scan session '{session_name}' was not closed and nothing was exported:\n\n"
            + "\n".join(f"• {item}" for item in shown)
            + more,
        )

    def confirm_incomplete_close(self, session_name: str, incomplete: list[str]) -> bool:
        """Ask before closing with outstanding rescans or deferred sheets. Cancel by default."""
        box = QMessageBox(self)
        box.setObjectName("incompleteCloseConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Results are incomplete")
        box.setText(
            f"Scan session '{session_name}' can only be closed with incomplete results:"
            "\n\n" + "\n".join(f"• {item}" for item in incomplete) + "\n\nClosing now "
            "and exporting produces final reports marked as INCOMPLETE, and the "
            "decision is recorded against your name."
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        accept = box.addButton(
            "Close and export incomplete results", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def _final_acknowledgement(self, rows: list[SetRow]) -> bool | None:
        """Close the session if needed, then ask about incomplete results if needed.

        Generation's own preconditions are checked **first**: closing the
        session for a final export that then could not run would leave it
        closed with nothing exported.
        """
        if (
            self.database is None
            or self.state.batch_id is None
            or self.state.template is None
            or not rows
            # Only a legacy row needs the unscoped roster: a defined set has
            # its own, and the rosterless row (candidate list ignored) none.
            or (
                self.state.roster_id is None
                and any(not row.set_id and not row.rosterless for row in rows)
            )
        ):
            return None
        closed = self._ensure_closed_for_final(rows)
        if closed is None:
            return None
        if closed == "acknowledged":
            return True
        return self._acknowledge_if_needed(rows)

    def _run_jobs(
        self,
        jobs: list[ReportJob],
        *,
        final: bool,
        acknowledge_incomplete: bool = False,
        output_dir: Path | None = None,
        output_label: str | None = None,
        replace: dict[str, tuple[Path, ...]] | None = None,
        open_result: bool = False,
    ) -> bool:
        database = self.database
        if database is None or self.state.batch_id is None or self.state.template is None:
            return False
        if not jobs:
            return False
        # A run needs the project's unscoped roster only if it contains a
        # legacy job; a run made entirely of defined sets resolves each set's
        # roster for itself.
        if self.state.roster_id is None and any(
            not job.set_id and job.set_code not in rosterless_results.ROSTERLESS_CODES
            for job in jobs
        ):
            return False
        from omr_scanner.reporting.pdf import detect_exporter

        self.generate_xlsx_button.setEnabled(False)
        self.generate_pdf_button.setEnabled(False)
        self.generate_all_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, max(len(jobs), 1))
        self.progress.setValue(0)

        if self._worker is not None and self._worker.isRunning():
            self._worker.ready.disconnect()
        self._pending_replace = dict(replace or {})
        self._open_on_finish = open_result
        self.generation_status_label.setText("Generating...")
        worker = ReportGenerationWorker(
            database, self.state.roster_id, self.state.batch_id, self.state.template, jobs,
            project_name=self.state.project_name,
            exam_name=self.state.exam_name,
            output_dir=output_dir or self._output_dir(),
            pdf_exporter=detect_exporter(), computed_by=self.state.reviewer, final=final,
            acknowledge_incomplete=acknowledge_incomplete, output_label=output_label,
            parent=self,
        )
        worker.ready.connect(self._on_generated)
        worker.progressed.connect(self._on_progress)
        self._worker = worker
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()
        return True

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)

    def _on_generated(self, result: ReportRunResult) -> None:
        """Adopt a finished run. Runs on the GUI thread.

        Deliberately never opens a modal dialog here. This slot fires
        whenever the worker happens to finish - which, for "Generate All
        Sets" run against a large project, is routine, and a `QMessageBox`
        raised from an automatic callback blocks the whole interface (and
        any automated driver, GUI test or smoke script) until a human clicks
        it, whether or not anyone is watching at that moment. The same
        problem, and the same fix, as Phase 8's ``ResultsPage._on_scored``.
        A genuine failure (an unexpected exception inside the worker, as
        opposed to an ordinary blocked/failed job) is still worth an
        operator's attention, so it is shown too - as status text, not a box
        that has to be dismissed before the page is usable again.
        """
        if self._closing:
            return
        self.progress.setVisible(False)
        self.generate_xlsx_button.setEnabled(True)
        self.generate_pdf_button.setEnabled(True)
        self.generate_all_button.setEnabled(True)
        self.refresh_table()
        replaced = self._remove_replaced(result)
        self.generation_status_label.setText(
            self._generation_summary_text(result, replaced)
        )
        if self._open_on_finish:
            self._open_on_finish = False
            opened = next((item for item in result.outcomes if item.ok), None)
            if opened is not None and opened.output_path is not None:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(opened.output_path)))
        if result.ok:
            self.reports_generated.emit()

    def _remove_replaced(
        self, result: ReportRunResult
    ) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        """Delete the earlier exports of every set whose new outputs all exist.

        A set with any failed or blocked job keeps its earlier files - the
        operator asked to *replace* them, which a failed run did not do.
        Returns ``(removed, not_removed)``.
        """
        pending, self._pending_replace = self._pending_replace, {}
        if not pending:
            return (), ()
        by_set: dict[str, list[bool]] = {}
        produced = set()
        for outcome in result.outcomes:
            by_set.setdefault(outcome.set_code, []).append(outcome.ok)
            if outcome.output_path is not None:
                produced.add(Path(outcome.output_path).resolve())
        doomed = [
            path
            for code, paths in pending.items()
            if by_set.get(code) and all(by_set[code])
            for path in paths
            if path.resolve() not in produced
        ]
        return report_store.remove_outputs(doomed)

    _REPORT_TYPE_LABELS = {  # noqa: RUF012 - read-only lookup
        "xlsx": "XLSX",
        "pdf_rollwise": "PDF Rollwise",
        "pdf_meritwise": "PDF Meritwise",
    }

    @staticmethod
    def _file_link(path: Path, text: str | None = None) -> str:
        url = QUrl.fromLocalFile(str(path)).toString()
        label = html.escape(text if text is not None else path.name)
        return f"<a href='{html.escape(url, quote=True)}'>{label}</a>"

    def _generation_summary_text(
        self,
        result: ReportRunResult,
        replaced: tuple[tuple[Path, ...], tuple[Path, ...]] = ((), ()),
    ) -> str:
        """One line per job - its file, or why there is none - then warnings."""
        red = "<span style='color:#a4262c'>{}</span>"
        lines = []
        if not result.ok:
            lines.append(
                red.format(f"<b>Report generation failed:</b> {html.escape(result.error)}")
            )
        folders: list[Path] = []
        for outcome in result.outcomes:
            kind = self._REPORT_TYPE_LABELS.get(outcome.report_type, outcome.report_type)
            head = f"Set {html.escape(outcome.set_code)} ({kind})"
            if outcome.ok and outcome.output_path is not None:
                path = Path(outcome.output_path)
                lines.append(f"{head}: saved {self._file_link(path)}")
                if path.parent not in folders:
                    folders.append(path.parent)
                lines.extend(
                    f"&nbsp;&nbsp;&#9888; {html.escape(warning)}"
                    for warning in outcome.warnings
                )
            elif outcome.status == "blocked":
                # §15: the refusal already names the set and what is missing,
                # so show it rather than a generic "not ready".
                reason = outcome.warnings[0] if outcome.warnings else "not ready"
                lines.append(red.format(f"{head}: blocked - {html.escape(reason)}"))
            elif outcome.status == "cancelled":
                lines.append(f"{head}: cancelled")
            else:
                reason = outcome.warnings[0] if outcome.warnings else "unknown error"
                lines.append(red.format(f"{head}: failed - {html.escape(reason)}"))
        lines.extend(
            f"Saved in {self._file_link(folder, str(folder))}" for folder in folders
        )
        removed, kept = replaced
        if removed:
            lines.append(f"Replaced {len(removed)} earlier file(s).")
        if kept:
            names = ", ".join(html.escape(path.name) for path in kept)
            lines.append(
                red.format(
                    f"Could not remove {len(kept)} earlier file(s) - close them in "
                    f"other programs and delete them by hand: {names}"
                )
            )
        return "<br>".join(lines)

    def _jobs_for(self, row: SetRow, kinds: tuple[str, ...]) -> list[ReportJob]:
        """One job per kind, carrying the row's own set identity (§13)."""
        return [ReportJob(row.set_code, kind, set_id=row.set_id) for kind in kinds]

    def _preview_dir(self) -> Path:
        """Where previews go: a temporary folder, never the project's exports."""
        directory = Path(tempfile.gettempdir()) / "OMRFlow-previews"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def preview_selected(self) -> bool:
        """Generate a non-blocking draft of the selected set and open it."""
        row = self.selected_overview()
        if row is None:
            return False
        return self._run_jobs(
            self._jobs_for(row, ("xlsx",)), final=False,
            output_dir=self._preview_dir(), output_label="Preview", open_result=True,
        )

    def _pdf_engine_available(self) -> bool:
        """Whether PDF export can run; tells the operator how to fix it if not."""
        from omr_scanner.reporting.pdf import detect_exporter

        if detect_exporter().is_available():
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("LibreOffice required")
        box.setText("PDF export needs LibreOffice, which was not found on this computer.")
        box.setInformativeText(
            "Install LibreOffice, then restart OMRFlow. In PowerShell:\n\n"
            "winget install --id TheDocumentFoundation.LibreOffice -e\n\n"
            "or download it from https://www.libreoffice.org/download/\n\n"
            "Until then, use Generate XLSX and print or save as PDF from your "
            "spreadsheet application."
        )
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.exec()
        return False

    def _prompt_existing_outputs(self, existing: dict[str, tuple[Path, ...]]) -> str:
        """Ask what to do with earlier exports: ``replace``, ``keep`` or ``cancel``."""
        count = sum(len(paths) for paths in existing.values())
        listing = "\n".join(
            f"Set {code}: {path.name}" for code, paths in existing.items() for path in paths
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Earlier exports exist")
        box.setText(
            f"{count} earlier export file(s) already exist for "
            f"{'this set' if len(existing) == 1 else 'these sets'}."
        )
        box.setInformativeText(
            "Replace deletes them once the new files have been generated. "
            "Keep both leaves them in place beside the new, date-stamped files."
        )
        box.setDetailedText(listing)
        replace = box.addButton("Replace", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep both", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace:
            return "replace"
        if clicked is keep:
            return "keep"
        return "cancel"

    def _resolve_existing_outputs(
        self, rows: list[SetRow], report_types: tuple[str, ...]
    ) -> dict[str, tuple[Path, ...]] | None:
        """Ask about earlier exports of ``rows``; ``None`` means cancel.

        Returns the files to replace - empty when there are none, or when the
        operator keeps both. *Replace* is refused while any of those files is
        open in another program, rather than leaving it half done.
        """
        if self.database is None or self.state.session is None:
            return {}
        existing = report_store.existing_outputs(
            self.database, [row.set_code for row in rows], report_types, self._output_dir()
        )
        if not existing:
            return {}
        choice = self._prompt_existing_outputs(existing)
        if choice == "cancel":
            return None
        if choice == "keep":
            return {}
        locked = report_store.locked_outputs(
            [path for paths in existing.values() for path in paths]
        )
        if locked:
            QMessageBox.warning(
                self,
                "Files are open",
                "These files are open in another program (for example Excel) and "
                "cannot be replaced. Close them and try again:\n\n"
                + "\n".join(path.name for path in locked),
            )
            return None
        return existing

    def generate_selected_xlsx(self) -> bool:
        """Generate the selected set's final XLSX report."""
        row = self.selected_overview()
        if row is None:
            return False
        replace = self._resolve_existing_outputs([row], ("xlsx",))
        if replace is None:
            return False
        acknowledged = self._final_acknowledgement([row])
        if acknowledged is None:
            return False
        return self._run_jobs(
            self._jobs_for(row, ("xlsx",)), final=True,
            acknowledge_incomplete=acknowledged, replace=replace,
        )

    def generate_selected_pdf(self) -> bool:
        """Generate both Rollwise and Meritwise PDFs for the selected set.

        Both come from one freshly generated workbook, which is itself kept
        as the set's XLSX export. Without LibreOffice nothing is generated and
        the operator is told how to install it.
        """
        row = self.selected_overview()
        if row is None:
            return False
        if not self._pdf_engine_available():
            return False
        replace = self._resolve_existing_outputs(
            [row], ("xlsx", "pdf_rollwise", "pdf_meritwise")
        )
        if replace is None:
            return False
        acknowledged = self._final_acknowledgement([row])
        if acknowledged is None:
            return False
        return self._run_jobs(
            self._jobs_for(row, ("pdf",)),
            final=True,
            acknowledge_incomplete=acknowledged,
            replace=replace,
        )

    def generate_all_sets(self) -> bool:
        """Generate the final XLSX report for every set, each independently.

        One workbook per set (§13). A set that cannot be generated still gets
        a job, so that the run's summary names it and says why, rather than
        quietly producing fewer files than there are sets.
        """
        jobs = [
            job for row in self.state.sets for job in self._jobs_for(row, ("xlsx",))
        ]
        replace = self._resolve_existing_outputs(list(self.state.sets), ("xlsx",))
        if replace is None:
            return False
        acknowledged = self._final_acknowledgement(list(self.state.sets))
        if acknowledged is None:
            return False
        return self._run_jobs(
            jobs, final=True, acknowledge_incomplete=acknowledged, replace=replace
        )

    # ------------------------------------------------------------------
    # Enablement and lifetime
    # ------------------------------------------------------------------
    def _update_enabled(self) -> None:
        database = self.database
        row = self.selected_overview()
        base = (
            database is not None
            and self.state.batch_id is not None
            and self.state.template is not None
        )
        # A defined set needs no project-wide roster; a legacy row does,
        # because the unscoped roster is the only one it has.
        has_roster = self.state.roster_id is not None
        rosterless = row is not None and row.rosterless
        ready = base and (
            has_roster if row is None or not (row.is_defined or rosterless) else True
        )
        selected = row is not None
        if database is None:
            why = "Open a project first."
        elif self.state.batch_id is None:
            why = "Process scans on the Scan stage first."
        elif self.state.template is None:
            why = "Load the sheet template first."
        elif not selected:
            why = "Select a set in the list first."
        elif not ready:
            why = "Choose the attendance file on the Attendance stage first."
        else:
            why = ""
        no_list = "Not used for a candidate list without an attendance file."
        set_available(
            self.select_template_button,
            base and selected and not rosterless,
            no_list if base and selected else why,
        )
        set_available(self.layout_button, database is not None, "Open a project first.")
        set_available(self.preview_button, ready and selected, why)
        set_available(self.generate_xlsx_button, ready and selected, why)
        set_available(
            self.generate_pdf_button,
            ready and selected and not rosterless,
            no_list if ready and selected else why,
        )
        self.generate_all_button.setEnabled(
            base and bool(self.state.sets)
            and (
                has_roster
                or all(item.is_defined or item.rosterless for item in self.state.sets)
            )
        )

    def shutdown(self) -> None:
        """Wait for every generation run this page started."""
        self._closing = True
        workers = self._workers
        self._worker = None
        self._workers = []
        for worker in workers:
            if worker.isRunning():
                worker.cancel()
                worker.wait(10_000)

    def closeEvent(self, event: object) -> None:
        """Join the workers before the page goes away."""
        self.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]
