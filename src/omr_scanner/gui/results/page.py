"""Mark a reconciled batch, and explain every mark it produced.

    ┌───────────────────────────────────────────────────────────────┐
    │ policy summary · Scoring Configuration… · Check · Calculate   │
    ├───────────────────────────────────────────────────────────────┤
    │ registered / scored / absent / cannot score / stale           │
    ├──────────────────────────────┬────────────────────────────────┤
    │ results table                │ candidate detail:              │
    │ (filter: all / scored /      │  answer string, key revision,  │
    │  absent / blocked / stale)   │  policy revision, question     │
    │                              │  table with every contribution │
    └──────────────────────────────┴────────────────────────────────┘

Three rules the page is arranged around:

* **A stale number is never shown as current.** A result whose key, policy,
  answers or reconciliation has changed since it was computed keeps its mark -
  it is a true record of what the old inputs produced - but says so, loudly,
  and the batch summary counts it.
* **Recalculating is a recomputation.** The button runs the scorer again over
  the stored inputs. Nothing here adjusts an existing mark by a delta.
* **Nothing that cannot be scored is hidden.** A blocked candidate is a row
  with a reason, not an absence from the list.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.domain.scoring import (
    BLANK,
    MULTIPLE,
    QuestionOutcome,
    ResultStatus,
    format_mark,
)
from omr_scanner.errors import OMRScannerError
from omr_scanner.gui.icons import load_icon
from omr_scanner.gui.pages.base_page import WorkflowPage
from omr_scanner.gui.reports.worker import (
    ReportGenerationWorker,
    ReportJob,
    ReportRunResult,
)
from omr_scanner.gui.results.dashboard import DashboardInputs, ResultsDashboard
from omr_scanner.gui.results.marked_sheet import (
    IMAGE_FORMATS,
    AnnotateSummary,
    AnnotateWorker,
    MarkedSheetPanel,
)
from omr_scanner.gui.results.policy_dialog import ScoringPolicyDialog
from omr_scanner.gui.results.worker import ScoringResult, ScoringWorker
from omr_scanner.gui.table_fill import bulk_fill
from omr_scanner.gui.theme import Spacing
from omr_scanner.gui.ui_scale import scale_layout
from omr_scanner.gui.widgets.empty_state import EmptyStateOverlay
from omr_scanner.gui.widgets.stamp_overlay import StampOverlay
from omr_scanner.services import (
    batch_store,
    marked_sheet,
    project_sets,
    report_store,
    result_analytics,
    roster_mode,
    rosterless_results,
    scan_lifecycle,
    scan_sessions,
    scoring,
    scoring_store,
    session_population,
    session_scope,
)
from omr_scanner.services.answer_key import AnswerKeyError, QuestionPlan, plan_for
from omr_scanner.services.marked_sheet import SheetJob

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Collection, Sequence

    from omr_scanner.domain.scoring import ResultCounts
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.gui.pages.catalog import WorkflowPageSpec
    from omr_scanner.services import ProjectDatabase, ProjectSession
    from omr_scanner.services.scoring_store import StoredResult, UnreconciledRoster

_LOGGER = logging.getLogger(__name__)


def plan_or_none(template: OmrTemplate | None) -> QuestionPlan | None:
    """The template's question plan, or ``None`` when it has no usable one."""
    if template is None:
        return None
    try:
        return plan_for(template)
    except AnswerKeyError:
        return None


SEARCH_DELAY_MS = 300
"""How long typing in the search box must pause before the table is searched."""

RESULT_COLUMNS: tuple[str, ...] = (
    "Candidate",
    "Name",
    "Set",
    "Status",
    "Score",
    "Correct",
    "Wrong",
    "Blank",
    "Multiple",
    "Key rev.",
    "Needs attention",
)

DETAIL_COLUMNS: tuple[str, ...] = ("Q", "Machine", "Effective", "Key", "Evaluation", "Mark")

_FILTERS: tuple[tuple[str, tuple[ResultStatus, ...], bool], ...] = (
    ("Everything", (), False),
    ("Needs attention", (), True),
    ("Scored", (ResultStatus.SCORED,), False),
    ("Absent", (ResultStatus.ABSENT,), False),
    ("Cannot be scored", (ResultStatus.BLOCKED,), False),
)


ROSTER_IGNORED_TEXT = (
    "This examination ignores the candidate list (File > Project Configuration). "
    "Calculate Results writes a result workbook for every scanned sheet - one per "
    "set, and every set combined into a single merit list - into the project's "
    "exports folder."
)

@dataclass
class ResultsPageState:
    """Everything the page is currently looking at."""

    session: ProjectSession | None = None
    template: OmrTemplate | None = None
    roster_ids: tuple[int, ...] = ()
    """Every active candidate list: one per defined set, then any unscoped one.

    See :func:`~omr_scanner.services.scoring_store.scoring_rosters`. Re-read on
    every refresh rather than held from when the project opened, so a list
    imported on the Attendance stage during this session is scored without
    closing and reopening the project."""
    batch_id: str | None = None
    """The selected session's downstream **store** - derived from
    :attr:`scan_session_id`, never chosen on its own (0.1.1 phase 4)."""
    scan_session_id: str | None = None
    """The scan session being marked: the authoritative selection (default:
    the active session)."""
    reviewer: str = ""
    unreconciled: tuple[UnreconciledRoster, ...] = ()
    """Active lists never reconciled against :attr:`batch_id`, as of the last
    refresh. Scoring them would find no candidates, so they stop the run."""
    results: list[StoredResult] = field(default_factory=list)
    every_result: tuple[StoredResult, ...] = ()
    """The whole batch, unfiltered, from the same read as :attr:`results` -
    what the summary counts and the Dashboard tab analyses."""
    counts: ResultCounts | None = None
    """The whole batch's summary, from the same read that filled :attr:`results`.

    Kept rather than asked for again: counting a batch means listing it, and
    listing a ten-thousand-candidate batch twice per refresh - once for the
    table, once for the line above it - is the batch's work done twice for one
    label.
    """


class ResultsPage(WorkflowPage):
    """Configure marking, score a batch, and explain the marks."""

    scored = Signal()
    """Emitted whenever the results table has been rebuilt."""

    policy_changed = Signal(int)
    """Emitted with the new policy revision after a configuration change."""

    def __init__(self, spec: WorkflowPageSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent, expand=True, show_summary=False, compact=True)
        self.state = ResultsPageState()
        self._worker: ScoringWorker | None = None
        self._workers: list[ScoringWorker | ReportGenerationWorker] = []
        self._closing = False
        self._annotator: AnnotateWorker | None = None
        self._expelled_cache: tuple[frozenset[str], dict[str, tuple[int, ...]]] | None = None
        self.last_annotation: AnnotateSummary | None = None

        # The existing stage, unchanged, is the first tab; the analytics
        # dashboard is a second, read-only one beside it. Nothing on the
        # Results tab depends on the dashboard.
        self.tabs = QTabWidget()
        self.tabs.setObjectName("resultsTabs")
        results_tab = QWidget()
        results_tab.setObjectName("resultsMainTab")
        results_layout = QVBoxLayout(results_tab)
        scale_layout(results_layout, margins=(Spacing.SM, Spacing.SM, Spacing.SM, Spacing.SM))

        # Left: the rules, the batch's counts and the table. Right, the full
        # height: the selected candidate - their marks, questions and the
        # marked sheet, which needs every pixel of height it can get.
        left = QWidget()
        left.setObjectName("resultsLeftPanel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self._build_policy_bar())
        left_layout.addWidget(self._build_summary())
        left_layout.addWidget(self._build_table_panel(), stretch=1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("resultsSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(left)
        splitter.addWidget(self._build_detail_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        results_layout.addWidget(splitter, stretch=1)
        self.tabs.addTab(results_tab, load_icon("list-checks"), "Results")

        self.dashboard = ResultsDashboard()
        self.dashboard.set_provider(self.dashboard_inputs)
        self.tabs.addTab(self.dashboard, load_icon("chart-column"), "Dashboard")
        self.tabs.setTabToolTip(
            1,
            "Statistics and charts for the scored results: marks, questions, sets "
            "and reliability. Read-only.",
        )
        self.body.addWidget(self.tabs, stretch=1)

        self._update_enabled()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_policy_bar(self) -> QWidget:
        """The rules in force, and the three commands that act on them."""
        box = QGroupBox("Scoring")
        box.setObjectName("scoringPolicyBox")
        outer = QVBoxLayout(box)
        layout = QHBoxLayout()

        self.policy_label = QLabel("No project open.")
        self.policy_label.setObjectName("scoringPolicyLabel")
        self.policy_label.setWordWrap(True)
        self.policy_label.setTextFormat(Qt.TextFormat.RichText)
        outer.addWidget(self.policy_label)
        outer.addLayout(layout)

        self.configure_button = QPushButton(load_icon("pencil"), "Scoring Configuration...")
        self.configure_button.setObjectName("configureScoringButton")
        self.configure_button.setToolTip(
            "Change how the paper is marked. Changing any rule makes existing "
            "results stale until they are recalculated."
        )
        self.configure_button.clicked.connect(self.configure_policy)
        layout.addWidget(self.configure_button)

        self.check_button = QPushButton(load_icon("list-checks"), "Check Before Scoring")
        self.check_button.setObjectName("checkBeforeScoringButton")
        self.check_button.setToolTip(
            "Show the rules and the verified keys, and list everything that "
            "would stop a candidate being marked."
        )
        self.check_button.clicked.connect(self.show_preflight)
        layout.addWidget(self.check_button)
        layout.addStretch(1)

        self.score_button = QPushButton(load_icon("circle-check"), "Calculate Results")
        self.score_button.setObjectName("calculateResultsButton")
        self.score_button.setToolTip(
            "Mark every candidate from the stored answers, the verified key "
            "for their set and the current configuration."
        )
        # Its own handler, never `score_batch` directly: `clicked` emits a
        # bool, which a slot with an optional first parameter receives - and
        # `score_batch(False)` once reached the scorer as the candidate list
        # (`set(False)`: "'bool' object is not iterable").
        self.score_button.clicked.connect(self._on_calculate_clicked)
        layout.addWidget(self.score_button)
        return box

    def _build_summary(self) -> QWidget:
        """The counts an operator reads before trusting the marks."""
        box = QGroupBox("Summary")
        box.setObjectName("resultsSummaryBox")
        layout = QVBoxLayout(box)

        # Which batch is being marked. Without it, a Results stage holding a
        # different batch from the Attendance stage looks exactly like one
        # with nothing to mark.
        self.batch_label = QLabel("")
        self.batch_label.setObjectName("resultsBatchLabel")
        self.batch_label.setWordWrap(True)
        self.batch_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.batch_label)

        self.summary_label = QLabel("Nothing scored yet.")
        self.summary_label.setObjectName("resultsSummaryLabel")
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextFormat(Qt.TextFormat.RichText)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.summary_label.linkActivated.connect(self._on_summary_link)
        layout.addWidget(self.summary_label)

        self.progress = QProgressBar()
        self.progress.setObjectName("scoringProgressBar")
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        return box

    def _build_table_panel(self) -> QWidget:
        """The filter row and the results table."""
        panel = QWidget()
        panel.setObjectName("resultsTablePanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        filters = QHBoxLayout()
        self.filter_combo = QComboBox()
        self.filter_combo.setObjectName("resultsFilterCombo")
        self.filter_combo.setAccessibleName("Show results")
        for label, _, _ in _FILTERS:
            self.filter_combo.addItem(label)
        self.filter_combo.currentIndexChanged.connect(self.refresh_view)
        filters.addWidget(self.filter_combo, stretch=1)

        self.search_box = QLineEdit()
        self.search_box.setObjectName("resultsSearchBox")
        self.search_box.setPlaceholderText("Search by candidate ID or name...")
        self.search_box.setClearButtonEnabled(True)
        # Searched once typing pauses (Enter searches at once): a search that
        # matches thousands of candidates re-reads and refills the table.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self.refresh_view)
        self.search_box.textChanged.connect(lambda _text: self._search_timer.start())
        self.search_box.returnPressed.connect(self._search_now)
        filters.addWidget(self.search_box, stretch=1)
        layout.addLayout(filters)

        self.table = QTableWidget(0, len(RESULT_COLUMNS))
        self.table.setObjectName("resultsTable")
        self.table.setHorizontalHeaderLabels(list(RESULT_COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, stretch=1)
        self.table_empty_state = EmptyStateOverlay(
            self.table, self._empty_table_message, self._on_empty_state_link
        )

        footer = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setObjectName("resultsCountLabel")
        footer.addWidget(self.count_label, stretch=1)
        self.annotate_button = QPushButton(load_icon("save"), "Annotate Scripts...")
        self.annotate_button.setObjectName("annotateScriptsButton")
        self.annotate_button.setToolTip(
            "Save every listed candidate's marked sheet - the score worked out on "
            "the scan - as a PNG or JPEG file in a folder. Narrow the list with the "
            "filter or search first to annotate only some. Expelled candidates' "
            "scripts are stamped EXPELLED; absent candidates have no sheet."
        )
        self.annotate_button.clicked.connect(self.prompt_annotate)
        footer.addWidget(self.annotate_button)
        layout.addLayout(footer)
        return panel

    def _build_detail_panel(self) -> QWidget:
        """One candidate's mark, and how it was arrived at."""
        panel = QWidget()
        panel.setObjectName("resultsDetailPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        self.detail_label = QLabel("Select a candidate to see their marks.")
        self.detail_label.setObjectName("resultsDetailLabel")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.detail_label)

        self.detail_table = QTableWidget(0, len(DETAIL_COLUMNS))
        self.detail_table.setObjectName("resultDetailTable")
        self.detail_table.setHorizontalHeaderLabels(list(DETAIL_COLUMNS))
        self.detail_table.verticalHeader().setVisible(False)
        self.detail_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.detail_table.horizontalHeader().setStretchLastSection(True)

        # The questions as a table, and the same marks drawn on the sheet.
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setObjectName("resultDetailTabs")
        self.detail_tabs.addTab(self.detail_table, "Questions")
        self.marked_sheet = MarkedSheetPanel()
        self.detail_tabs.addTab(self.marked_sheet, "Marked sheet")
        self.detail_tabs.setTabToolTip(
            1,
            "The candidate's straightened answer sheet with the score worked out "
            "on it: right answers ringed green, wrong marks crossed, each "
            "question's mark beside it and the calculation beside the set code.",
        )
        self.detail_tabs.currentChanged.connect(lambda _index: self._refresh_marked_sheet())
        layout.addWidget(self.detail_tabs, stretch=1)

        # An absent candidate has no answers and no sheet: both views say so
        # in one word rather than by being empty.
        self.absent_stamps = (
            StampOverlay(self.detail_table.viewport(), ABSENT_STAMP, name="questionsAbsentStamp"),
            StampOverlay(
                self.marked_sheet.view.viewport(), ABSENT_STAMP, name="markedSheetAbsentStamp"
            ),
        )

        # The candidate's commands sit in the tab bar's corner, not on a row
        # of their own, so the sheet below keeps that height.
        corner = QWidget()
        corner.setObjectName("resultDetailCommands")
        buttons = QHBoxLayout(corner)
        buttons.setContentsMargins(0, 0, 0, Spacing.XS)
        self.review_button = QPushButton(load_icon("list-checks"), "Review Sheet...")
        self.review_button.setObjectName("reviewAnswersButton")
        self.review_button.setToolTip(
            "Open this candidate's sheet on the Resolve stage, where the "
            "student ID and set code are settled. A correction there never "
            "overwrites what the machine read, and makes this result stale "
            "until it is recalculated."
        )
        self.review_button.clicked.connect(self.review_selected)
        buttons.addWidget(self.review_button)

        self.rescore_button = QPushButton(load_icon("rotate-ccw"), "Recalculate This Candidate")
        self.rescore_button.setObjectName("recalculateCandidateButton")
        self.rescore_button.setToolTip(
            "Run the scorer again over this candidate's stored answers, key "
            "revision and the current configuration."
        )
        self.rescore_button.clicked.connect(self.rescore_selected)
        buttons.addWidget(self.rescore_button)
        self.detail_tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        return panel

    # ------------------------------------------------------------------
    # Project lifecycle
    # ------------------------------------------------------------------
    def on_project_changed(self, session: ProjectSession | None) -> None:
        """Adopt an opened project, or clear everything when one closes."""
        self.state.session = session
        self.state.results = []
        self.state.roster_ids = ()
        self.state.batch_id = None
        self.state.scan_session_id = None
        if session is not None:
            self.state.roster_ids = scoring_store.scoring_rosters(session.database)
            # The active scan session - never "the most recently updated
            # batch" (0.1.1 phase 4: the session is the selection).
            self._select_session(scan_sessions.downstream_session_id(session.database))
            # The project's own template, so Results can mark a reopened
            # project without the Scan stage having been visited. A template
            # the Scan stage loads later still arrives through set_template.
            from omr_scanner.services.project_template import load_project_template

            found = load_project_template(session.project).template
            if found is not None:
                self.state.template = found
        self._refresh_policy_label()
        self.refresh_table()
        self._update_enabled()

    @property
    def database(self) -> ProjectDatabase | None:
        """The open project's database, or ``None``."""
        return self.state.session.database if self.state.session is not None else None

    def set_reviewer(self, name: str) -> None:
        """Adopt the configured reviewer name."""
        self.state.reviewer = name.strip()

    def set_template(self, template: OmrTemplate | None) -> None:
        """Adopt the template the batch was read with."""
        self.state.template = template
        self.refresh_table()
        self._update_enabled()

    def set_session(self, scan_session_id: str | None, *, refresh: bool = True) -> None:
        """Mark one scan session (the authoritative selection).

        ``refresh=False`` adopts the session without rebuilding the table, for
        a caller that redraws it later (the main window, when the stage is
        next shown: the rebuild reads every result of the session).
        """
        self._select_session(scan_session_id)
        if refresh:
            self.refresh_table()
        self._update_enabled()

    def set_batch(self, batch_id: str) -> None:
        """Compatibility: mark the scan session ``batch_id`` belongs to."""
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

    # ------------------------------------------------------------------
    # Policy
    # ------------------------------------------------------------------
    def configure_policy(self) -> bool:
        """Edit the marking rules, and warn if results go stale."""
        database = self.database
        if database is None:
            return False
        current = scoring_store.active_policy(database)
        dialog = ScoringPolicyDialog(current.policy, self)
        if dialog.exec() != ScoringPolicyDialog.DialogCode.Accepted:
            return False
        return self.apply_policy(dialog.policy())

    def apply_policy(self, policy: object) -> bool:
        """Store a policy, creating a revision only if a rule changed."""
        database = self.database
        if database is None:
            return False
        try:
            stored = scoring_store.save_policy(
                database, policy, created_by=self.state.reviewer  # type: ignore[arg-type]
            )
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Configuration not saved", exc.user_message or str(exc)
            )
            return False
        self._refresh_policy_label()
        self.refresh_table()
        self.policy_changed.emit(stored.revision)
        return True

    def _refresh_policy_label(self) -> None:
        """Show the rules in force."""
        database = self.database
        if database is None:
            self.policy_label.setText("No project open.")
            return
        stored = scoring_store.active_policy(database)
        keys = scoring_store.verified_keys(database)
        verified = (
            ", ".join(
                f"{code} rev {item.revision}" for code, item in sorted(keys.items())
            )
            or "none"
        )
        self.policy_label.setText(
            f"<b>Rules (revision {stored.revision}):</b> "
            + " · ".join(_short_rule(line) for line in stored.policy.describe())
            + f"<br><b>Verified answer keys:</b> {verified}"
        )

    # ------------------------------------------------------------------
    # Pre-scoring check
    # ------------------------------------------------------------------
    def preflight(self) -> tuple[str, ...]:
        """Everything that would stop a candidate being marked.

        Returned as lines so they can be shown together - an operator who has
        to discover blocking issues one dialog at a time will fix them one at a
        time, and the batch will fail five times.
        """
        database = self.database
        if database is not None:
            self.state.roster_ids = scoring_store.scoring_rosters(database)
        if database is not None and roster_mode.is_ignored(database):
            return (ROSTER_IGNORED_TEXT,)
        if database is None or not self.state.roster_ids:
            return ("No project or candidate list is open.",)
        if self.state.batch_id is None:
            return ("No batch has been processed in this project yet.",)
        if self.state.template is None:
            return (
                "This project does not yet have an active OMR template. Create or "
                "load one on the Template stage.",
            )

        batch_id = self.state.batch_id
        unreconciled = scoring_store.unreconciled_rosters(
            database, self.state.roster_ids, batch_id
        )
        issues: list[str] = [item.describe(batch_id) for item in unreconciled]
        skipped = {item.roster_id for item in unreconciled}
        missing: set[str] = set()
        for roster_id in self.state.roster_ids:
            if roster_id in skipped:
                continue
            try:
                data = scoring_store.gather_inputs(
                    database, roster_id, self.state.batch_id, self.state.template
                )
            except OMRScannerError as exc:
                return (exc.user_message or str(exc),)
            needed = {
                answers.set_code
                for answers in data.answers.values()
                if answers.set_code
            }
            # `data.keys` compares set codes canonically; a set difference on
            # its spellings would not.
            missing |= {code for code in needed if code not in data.keys}
            for entry in data.entries:
                outcome = scoring.score_candidate(
                    scoring_store.inputs_for_candidate(data, entry)
                )
                if outcome.status is ResultStatus.BLOCKED:
                    issues.append(
                        f"Candidate {entry.candidate_id or '(unknown)'}: "
                        f"{outcome.describe_blocks()}"
                    )
        # Say *why* each set has no usable key - missing, draft only, or a key
        # for a different paper - rather than "invalid".
        overview = {
            item.set_code: item
            for item in scoring_store.key_overview(
                database, sorted(missing), plan_or_none(self.state.template)
            )
        }
        reasons = {
            scoring_store.SetKeyState.MISSING: "no key has been entered",
            scoring_store.SetKeyState.DRAFT: "a key is saved but not verified",
            scoring_store.SetKeyState.STALE: "its key does not fit the active template",
            scoring_store.SetKeyState.VERIFIED: "",
        }
        return (
            *(
                f"Set {code} has no verified answer key"
                + (
                    f" ({reasons[overview[code].state]})."
                    if code in overview and reasons[overview[code].state]
                    else "."
                )
                for code in sorted(missing)
            ),
            *issues,
        )

    def show_preflight(self) -> None:
        """Show the rules and everything blocking, in one dialog."""
        database = self.database
        issues = self.preflight()
        rules = (
            "\n".join(scoring_store.active_policy(database).policy.describe())
            if database is not None
            else ""
        )
        if not issues:
            QMessageBox.information(
                self,
                "Ready to score",
                f"{rules}\n\nEvery candidate can be marked.",
            )
            return
        shown = issues[:12]
        more = "" if len(issues) <= 12 else f"\n...and {len(issues) - 12} more."
        QMessageBox.warning(
            self,
            "Some candidates cannot be scored",
            f"{rules}\n\n{len(issues)} issue(s) require attention:\n\n• "
            + "\n• ".join(shown)
            + more
            + "\n\nScoring will still run: these candidates are recorded as "
            "'cannot be scored', with the reason, rather than being skipped.",
        )

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    def _on_calculate_clicked(self, _checked: bool = False) -> None:
        """*Calculate Results*: the whole batch, every roster."""
        self.score_batch(candidates=None)

    def score_batch(self, *, candidates: tuple[str, ...] | None = None) -> bool:
        """Mark the batch - or the named candidates - off the GUI thread.

        ``candidates`` is keyword-only so that no signal argument (a button's
        ``checked`` bool) can ever be taken for a candidate list.
        """
        database = self.database
        if database is not None and roster_mode.is_ignored(database):
            return self.make_rosterless_workbooks()
        if database is not None:
            self.state.roster_ids = scoring_store.scoring_rosters(database)
        if (
            database is None
            or not self.state.roster_ids
            or self.state.batch_id is None
            or self.state.template is None
        ):
            QMessageBox.information(
                self,
                "Not ready to score",
                ROSTER_IGNORED_TEXT
                if database is not None and roster_mode.is_ignored(database)
                else (
                    "Scoring needs an open project with a candidate list, a "
                    "processed batch and the template it was read with."
                ),
            )
            return False
        reconcile_first = False
        if candidates is None:
            # A whole-batch run over a list never reconciled against this
            # batch would "finish" having marked nobody. Refused, with the
            # sets named, rather than reported as an empty success.
            unreconciled = scoring_store.unreconciled_rosters(
                database, self.state.roster_ids, self.state.batch_id
            )
            if unreconciled:
                # Override: reconcile them now with the Attendance stage's
                # defaults, then mark - after the operator says so.
                if not self.state.reviewer:
                    QMessageBox.warning(
                        self,
                        "Not ready to score",
                        "\n\n".join(
                            item.describe(self.state.batch_id) for item in unreconciled
                        )
                        + "\n\nTo reconcile automatically instead, set your name in "
                        "File > Settings first.",
                    )
                    self.refresh_table()
                    return False
                if not self.confirm_auto_reconcile(
                    [item.describe(self.state.batch_id) for item in unreconciled]
                ):
                    self.refresh_table()
                    return False
                reconcile_first = True

        self.score_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        if self._worker is not None and self._worker.isRunning():
            self._worker.ready.disconnect()
        worker = ScoringWorker(
            database,
            self.state.roster_ids,
            self.state.batch_id,
            self.state.template,
            computed_by=self.state.reviewer,
            candidates=candidates,
            reconcile_first=reconcile_first,
            parent=self,
        )
        worker.ready.connect(self._on_scored)
        worker.progressed.connect(self._on_progress)
        self._worker = worker
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()
        return True

    def confirm_auto_reconcile(self, pending: list[str]) -> bool:
        """Ask before reconciling automatically. Cancel is the default."""
        box = QMessageBox(self)
        box.setObjectName("autoReconcileConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Attendance not reconciled")
        box.setText("\n\n".join(pending))
        box.setInformativeText(
            "Reconcile automatically and score? Each candidate list is matched "
            "to the scanned sheets exactly as on the Attendance stage, without "
            "reviewing its exceptions: a candidate with an unresolved exception "
            "(unknown or duplicate Roll No., absent with a script) is recorded as "
            "'cannot be scored', with the reason. The choice is recorded against "
            "your name."
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        accept = box.addButton(
            "Reconcile automatically and score", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def make_rosterless_workbooks(self) -> bool:
        """*Calculate Results* with the candidate list ignored: write the workbooks.

        Every scanned sheet is marked and written - one workbook per set, and
        every set combined into one with a single merit list - into the
        project's exports folder, which is opened when the run finishes. The
        same generation the Reports stage's ALL-SHEETS rows run.
        """
        database, project = self.database, self.state.session
        if (
            database is None
            or project is None
            or self.state.batch_id is None
            or self.state.template is None
        ):
            QMessageBox.information(
                self,
                "Not ready",
                "Results need a processed scan session and the template it was read with.",
            )
            return False
        from omr_scanner.reporting.pdf import detect_exporter

        self.score_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        worker = ReportGenerationWorker(
            database, None, self.state.batch_id, self.state.template,
            [
                ReportJob(rosterless_results.REPORT_CODE, "xlsx"),
                ReportJob(rosterless_results.COMBINED_CODE, "xlsx"),
            ],
            project_name=project.name, exam_name=project.exam_name,
            output_dir=project.project.layout.exports_dir,
            pdf_exporter=detect_exporter(),  # unused: these jobs are XLSX only
            computed_by=self.state.reviewer, final=True, parent=self,
        )
        worker.ready.connect(self._on_workbooks_made)
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()
        return True

    def _on_workbooks_made(self, result: ReportRunResult) -> None:
        """Say what was written (as text, never a modal box) and open the folder."""
        if self._closing:
            return
        self.progress.setVisible(False)
        self._update_enabled()
        lines = []
        if result.error:
            lines.append(
                "<span style='color:#a4262c'><b>Result preparation failed:</b> "
                f"{html.escape(result.error)}</span>"
            )
        folder = None
        for outcome in result.outcomes:
            if outcome.ok and outcome.output_path is not None:
                folder = outcome.output_path.parent
                lines.append(f"Saved {html.escape(outcome.output_path.name)}")
            else:
                reason = outcome.warnings[0] if outcome.warnings else outcome.status
                lines.append(
                    f"<span style='color:#a4262c'>{html.escape(outcome.set_code)}: "
                    f"{html.escape(reason)}</span>"
                )
        if folder is not None:
            lines.append(f"In {html.escape(str(folder))}")
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        self.summary_label.setText("<br>".join(lines) or "Nothing was written.")
        if result.ok:
            self.scored.emit()

    def _on_progress(self, done: int, total: int) -> None:
        """Show how far a run has got."""
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)

    def _on_scored(self, result: ScoringResult) -> None:
        """Adopt a finished run. Runs on the GUI thread.

        A run that finishes *after* the stage has been asked to shut down is
        dropped: its signal is delivered while the page is being torn down, and
        redrawing a table whose widgets are on their way out is how a clean
        close turns into a crash.
        """
        if self._closing:
            return
        self.progress.setVisible(False)
        self.score_button.setEnabled(True)
        if result.error:
            QMessageBox.warning(self, "Scoring failed", result.error)
            return
        self.refresh_table()
        if result.cancelled:
            # A cancelled run deliberately writes nothing, so the marks on
            # screen are the previous ones. Saying so is the difference between
            # a coherent state and a coherent state that looks, to the person
            # who stopped it, like a finished run.
            #
            # Said in the summary rather than in a modal box: this arrives on
            # the GUI thread whenever the run happens to end, including while
            # the stage is being torn down, and a dialog opened then blocks a
            # window that is halfway closed.
            self.summary_label.setText(
                self.summary_label.text()
                + "<br><span style='color:#a4262c'><b>Scoring was cancelled, so "
                "nothing was written.</b> The marks above are from the previous "
                "run.</span>"
            )
            return
        self.scored.emit()

    def rescore_selected(self, _checked: bool = False) -> bool:
        """Recompute one candidate from their stored inputs.

        Connected to *Recalculate This Candidate*; the button's ``checked``
        argument is accepted and ignored, never passed on.
        """
        selected = self.selected_result()
        if selected is None:
            return False
        return self.score_batch(candidates=(selected.candidate_id,))

    def review_selected(self) -> None:
        """Ask the window to open this candidate's sheet on the Resolve stage."""
        selected = self.selected_result()
        if selected is None or selected.scan_id is None:
            QMessageBox.information(
                self,
                "No sheet to review",
                "This candidate has no script attributed to them, so there is "
                "nothing to review. Deal with it on the Attendance stage.",
            )
            return
        window = self.window()
        opened = False
        if hasattr(window, "review_batch") and self.state.batch_id:
            opened = bool(window.review_batch(self.state.batch_id))
        if not opened:
            QMessageBox.information(
                self,
                "Open the Resolve stage",
                "Open the Resolve stage to review this candidate's student ID "
                "and set code. A correction there is recorded beside the "
                "machine's reading, and makes this result stale until it is "
                "recalculated.",
            )

    # ------------------------------------------------------------------
    # The table
    # ------------------------------------------------------------------
    def _on_summary_link(self, href: str) -> bool:
        """Follow a link in the summary: the sheets awaiting a rescan, on Resolve."""
        window = self.window()
        if href != RESCANS_LINK or not self.state.batch_id or not hasattr(
            window, "review_rescans"
        ):
            return False
        return bool(window.review_rescans(self.state.batch_id))

    def _search_now(self) -> None:
        self._search_timer.stop()
        self.refresh_view()

    @staticmethod
    def _filtered(
        everything: Sequence[StoredResult],
        statuses: Collection[ResultStatus],
        attention: bool,
        text: str,
    ) -> list[StoredResult]:
        return [
            item
            for item in everything
            if (not statuses or item.status in statuses)
            and (not attention or item.is_stale or item.status is ResultStatus.BLOCKED)
            and (
                not text
                or text in item.candidate_id.casefold()
                or text in item.display_name.casefold()
            )
        ]

    def refresh_view(self) -> None:
        """Apply the filter and search to the results already read.

        Reading the results re-derives every sheet's answers to judge whether
        a mark is stale - seconds for thousands of sheets - so a search or a
        filter change only filters what :meth:`refresh_table` last read.
        """
        if not self.state.every_result:
            self.refresh_table()
            return
        selected = self.selected_result()
        keep = selected.candidate_id if selected else None
        _, statuses, attention = _FILTERS[max(0, self.filter_combo.currentIndex())]
        self.state.results = self._filtered(
            self.state.every_result,
            statuses,
            attention,
            self.search_box.text().strip().casefold(),
        )
        self._rebuild_table()
        self._restore_selection(keep)

    def refresh_table(self) -> None:
        """Re-read the results and rebuild the table."""
        database = self.database
        self._expelled_cache = None
        selected = self.selected_result()
        keep = selected.candidate_id if selected else None

        if database is not None:
            self.state.roster_ids = scoring_store.scoring_rosters(database)
        if database is None or not self.state.roster_ids or self.state.batch_id is None:
            self.state.results = []
            self.state.every_result = ()
            self.state.counts = None
            self.state.unreconciled = ()
        else:
            self.state.unreconciled = scoring_store.unreconciled_rosters(
                database, self.state.roster_ids, self.state.batch_id
            )
            _, statuses, attention = _FILTERS[max(0, self.filter_combo.currentIndex())]
            text = self.search_box.text().strip().casefold()
            scan_session_id = self.state.scan_session_id or session_scope.session_of(
                database, self.state.batch_id
            )
            # The session's rows, once - the Dashboard analyses exactly these
            # (`state.every_result`), never a second read.
            everything = [
                item
                for roster_id in self.state.roster_ids
                for item in session_scope.results(
                    database, roster_id, scan_session_id, self.state.template
                )
            ]
            # The summary describes the whole batch, not the filtered view, so
            # it is taken before filtering and from this same read.
            self.state.counts = scoring_store.summarise(everything)
            self.state.every_result = tuple(everything)
            self.state.results = self._filtered(everything, statuses, attention, text)
        self._rebuild_table()
        self._restore_selection(keep)
        self._refresh_summary()
        # The policy bar lists the verified keys, and verifying one happens on
        # another stage - so it is refreshed whenever the table is, not only
        # when the policy itself changes.
        self._refresh_policy_label()
        # Only marks the dashboard out of date; it reads its inputs when it is
        # next shown (or now, if it is showing), and recomputes only if the
        # results actually changed.
        self.dashboard.invalidate()

    # ------------------------------------------------------------------
    # The Dashboard tab
    # ------------------------------------------------------------------
    def dashboard_inputs(self) -> DashboardInputs | None:
        """What the Dashboard tab analyses: this page's own unfiltered results.

        The same rows the Results table was built from, so the dashboard's
        counts reconcile with the summary above the table.
        """
        database = self.database
        if database is None or not self.state.every_result:
            return None
        plan = plan_or_none(self.state.template)
        policy = scoring_store.active_policy(database).policy
        set_codes = tuple(item.code for item in project_sets.list_sets(database))
        notes = {
            item.set_code: item.describe()
            for item in scoring_store.key_overview(database, set_codes, plan)
            if not item.is_ready
        }
        notices: list[str] = [
            html.escape(item.describe(self.state.batch_id or ""))
            for item in self.state.unreconciled
        ]
        incomplete = self._incomplete_warning().removeprefix("<br>")
        if incomplete:
            notices.append(incomplete)
        return DashboardInputs(
            database=database,
            results=self.state.every_result,
            set_codes=set_codes,
            labels=plan.labels if plan is not None else (),
            maximum_possible=(
                result_analytics.maximum_mark(plan.question_count, policy)
                if plan is not None
                else None
            ),
            notices=tuple(notices),
            set_notes=notes,
        )

    def _rebuild_table(self) -> None:
        """Fill the table from the current results."""
        with bulk_fill(self.table):
            self._fill_rows()
        outstanding = sum(
            1
            for item in self.state.results
            if item.is_stale or item.status is ResultStatus.BLOCKED
        )
        self._after_fill(outstanding)

    def _fill_rows(self) -> None:
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self.state.results))
        for row, item in enumerate(self.state.results):
            attention = (
                item.describe_stale()
                if item.is_stale
                else (item.describe_blocks() if item.status is ResultStatus.BLOCKED else "")
            )
            values = (
                item.candidate_id or "(unknown)",
                item.display_name,
                item.set_code,
                item.status.label,
                _mark_text(item.final_score) if item.has_mark else "-",
                str(item.correct_count) if item.has_mark else "",
                str(item.incorrect_count) if item.has_mark else "",
                str(item.blank_count) if item.has_mark else "",
                str(item.multiple_count) if item.has_mark else "",
                str(item.answer_key_revision) if item.answer_key_revision else "",
                attention,
            )
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == len(values) - 1 and attention:
                    cell.setToolTip(attention)
                self.table.setItem(row, column, cell)
        self.table.blockSignals(False)

    def _empty_table_message(self) -> str:
        """Why the results table is empty, and the obvious next step."""
        state = getattr(self, "state", None)
        if state is None or self.database is None:
            return "Open a project to see its results."
        if not state.every_result:
            return (
                "<b>No results yet.</b><br>Verify the answer keys, then press "
                "<b>Calculate Results</b>."
            )
        searched = self.search_box.text().strip()
        if searched:
            return (
                f"No candidate matches \u201c{html.escape(searched)}\u201d. "
                "<a href='clear-search'>Clear the search</a>"
            )
        return (
            f"No result is <b>{html.escape(self.filter_combo.currentText())}</b>. "
            "<a href='show-all'>Show everything</a>"
        )

    def _on_empty_state_link(self, href: str) -> None:
        """Do what an empty-table link offers."""
        if href == "clear-search":
            self.search_box.clear()
            self.refresh_view()
        elif href == "show-all":
            self.filter_combo.setCurrentIndex(0)

    def _after_fill(self, outstanding: int) -> None:
        self.table_empty_state.refresh()
        self.count_label.setText(
            f"{len(self.state.results)} row(s) shown"
            + (f" · {outstanding} needing attention" if outstanding else "")
        )

    def _restore_selection(self, candidate_id: str | None) -> None:
        """Re-select by identity, never by row index."""
        if candidate_id is not None:
            for row, item in enumerate(self.state.results):
                if item.candidate_id == candidate_id:
                    self.table.selectRow(row)
                    return
        self._show_result(None)

    def selected_result(self) -> StoredResult | None:
        """The result the table has selected, if any."""
        row = self.table.currentRow()
        if 0 <= row < len(self.state.results):
            return self.state.results[row]
        return None

    def _on_selection_changed(self) -> None:
        """Show whatever the table now has selected."""
        self._show_result(self.selected_result())
        self._refresh_marked_sheet()

    # ------------------------------------------------------------------
    # Marked sheets
    # ------------------------------------------------------------------
    def _expelled(self) -> tuple[frozenset[str], dict[str, tuple[int, ...]]]:
        """Who was expelled in this session, and their cancelled scripts (cached)."""
        database = self.database
        if database is None or self.state.batch_id is None:
            return frozenset(), {}
        if self._expelled_cache is None:
            self._expelled_cache = (
                scan_lifecycle.expelled_candidates(database, self.state.batch_id),
                scan_lifecycle.expelled_scans(database, self.state.batch_id),
            )
        return self._expelled_cache

    def sheet_jobs(self, results: Sequence[StoredResult]) -> list[SheetJob]:
        """What to draw for each of ``results``."""
        database = self.database
        if database is None:
            return []
        expelled, scans = self._expelled()
        return marked_sheet.jobs_for(
            database, results, expelled=expelled, expelled_scans=scans
        )

    def _refresh_marked_sheet(self) -> None:
        """Draw the selected candidate's sheet, when the *Marked sheet* tab is open."""
        if self.detail_tabs.currentWidget() is not self.marked_sheet:
            return
        self.marked_sheet.set_template(self.state.template)
        result = self.selected_result()
        if result is None:
            self.marked_sheet.clear()
            return
        jobs = self.sheet_jobs([result])
        if jobs:
            self.marked_sheet.show_job(jobs[0])

    def prompt_annotate(self, _checked: bool = False) -> bool:
        """Ask for a folder and a format, then annotate every listed script."""
        results = list(self.state.results)
        if not results or self.state.template is None:
            QMessageBox.information(
                self,
                "Nothing to annotate",
                "List some results first (and make sure the template is loaded).",
            )
            return False
        dialog = QDialog(self)
        dialog.setObjectName("annotateScriptsDialog")
        dialog.setWindowTitle("Annotate Scripts")
        form = QFormLayout(dialog)
        intro = QLabel(
            f"Save the marked sheet of each of the <b>{len(results)}</b> listed "
            "candidate(s). Absent candidates and results that cannot be scored "
            "have no sheet and are skipped."
        )
        intro.setWordWrap(True)
        form.addRow(intro)
        folder_row = QHBoxLayout()
        folder_edit = QLineEdit(str(self._annotate_folder_default()))
        folder_edit.setObjectName("annotateFolderEdit")
        folder_row.addWidget(folder_edit, stretch=1)
        browse = QPushButton("Browse...")

        def _browse() -> None:
            chosen = QFileDialog.getExistingDirectory(
                dialog, "Folder for the marked sheets", folder_edit.text()
            )
            if chosen:
                folder_edit.setText(chosen)

        browse.clicked.connect(_browse)
        folder_row.addWidget(browse)
        form.addRow("Folder:", folder_row)
        format_combo = QComboBox()
        format_combo.setObjectName("annotateFormatCombo")
        for label, extension in IMAGE_FORMATS:
            format_combo.addItem(
                f"{label} (.{extension})"
                + (" - lossless, about 6 MB a sheet" if extension == "png"
                   else " - about 1.5 MB a sheet"),
                extension,
            )
        form.addRow("Format:", format_combo)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted or not folder_edit.text().strip():
            return False
        return self.annotate_scripts_to(
            Path(folder_edit.text().strip()), str(format_combo.currentData())
        )

    def _annotate_folder_default(self) -> Path:
        session = self.state.session
        base = Path(session.project.root) if session is not None else Path.home()
        return base / "marked_sheets"

    def annotate_scripts_to(self, folder: Path, extension: str = "png") -> bool:
        """Write every listed candidate's marked sheet into ``folder``, in the background."""
        if self._annotator is not None and self._annotator.isRunning():
            return False
        template = self.state.template
        if template is None:
            return False
        jobs = self.sheet_jobs(list(self.state.results))
        if not jobs:
            return False
        worker = AnnotateWorker(jobs, template, folder, extension, self)
        progress = QProgressDialog("Annotating scripts...", "Cancel", 0, 0, self)
        progress.setObjectName("annotateProgress")
        progress.setWindowTitle("Annotate Scripts")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(300)
        progress.canceled.connect(worker.cancel)

        def _progress(done: int, total: int) -> None:
            progress.setMaximum(max(total, 1))
            progress.setValue(done)
            progress.setLabelText(f"Annotating scripts... {done} of {total}")

        worker.progress.connect(_progress)
        worker.finished_run.connect(lambda summary: self._on_annotated(summary, progress))
        self._annotator = worker
        self.annotate_button.setEnabled(False)
        worker.start()
        return True

    def _on_annotated(self, summary: AnnotateSummary, progress: QProgressDialog) -> None:
        """Say what an *Annotate Scripts* run wrote."""
        progress.reset()
        progress.deleteLater()
        self.last_annotation = summary
        self._update_enabled()
        if self._closing:
            return
        lines = [
            f"Wrote <b>{len(summary.written)}</b> marked sheet(s) to<br>"
            f"<code>{html.escape(str(summary.folder))}</code>."
        ]
        if summary.cancelled:
            lines.append("Stopped before the end, as asked.")
        if summary.skipped:
            lines.append(
                f"Skipped <b>{len(summary.skipped)}</b> with no sheet to mark "
                "(absent, not scored, or no script on file)."
            )
        if summary.failed:
            shown = "".join(
                f"<br>{html.escape(candidate)}: {html.escape(reason)}"
                for candidate, reason in summary.failed[:8]
            )
            more = len(summary.failed) - 8
            lines.append(
                f"<b>{len(summary.failed)}</b> could not be drawn:{shown}"
                + (f"<br>... and {more} more." if more > 0 else "")
            )
        QMessageBox.information(self, "Annotate Scripts", "<br><br>".join(lines))

    def _refresh_batch_label(self) -> None:
        """Name the batch being marked."""
        database = self.database
        batch_id = self.state.batch_id
        summary = (
            batch_store.load_summary(database, batch_id)
            if database is not None and batch_id is not None
            else None
        )
        if summary is None or batch_id is None or database is None:
            self.batch_label.setText("")
            self.batch_label.setToolTip("")
            return
        scope = scan_sessions.describe_downstream(database, batch_id)
        population = session_population.population(database, batch_id)
        if len(population.batch_ids) > 1:
            # 0.1.1 phase 4: the session is marked as one population.
            what = html.escape(session_population.describe(population))
        else:
            what = (
                f"Batch <b>{batch_id[:8]}</b> · {summary.total} scan(s) from "
                f"{html.escape(summary.source_folder or '(files)')}"
            )
        session_scope = report_store.session_scope(database, batch_id)
        name = html.escape(session_scope.name)
        if session_scope.provisional:
            # While the session is open its results are provisional (§8.2).
            reopened = ""
            if session_scope.scan_session_id is not None:
                info = scan_sessions.get_scan_session(database, session_scope.scan_session_id)
                if info is not None and info.final_outputs_stale_since is not None:
                    # Reopened (revised phase 8): what was exported while it
                    # was closed no longer stands - the session's own record.
                    reopened = "; reopened, so its earlier final exports are stale"
            text = (
                f"<span style='color:#8a5a00'><b>PROVISIONAL</b> - session '{name}' "
                f"is open{reopened}.</span> {what}"
            )
        elif session_scope.scan_session_id is not None:
            text = f"Session '{name}' <b>closed</b> (final). {what}"
        else:
            text = what
        self.batch_label.setText(text)
        self.batch_label.setToolTip(scope)

    def _refresh_summary(self) -> None:
        """Show the batch counts, from the read that filled the table."""
        self._refresh_batch_label()
        counts = self.state.counts
        if counts is None:
            self.summary_label.setText("Nothing scored yet.")
            return
        if self.state.unreconciled and self.state.batch_id is not None:
            batch_id = self.state.batch_id
            lines = "<br>".join(
                html.escape(item.describe(batch_id)) for item in self.state.unreconciled
            )
            self.summary_label.setText(
                "<span style='color:#a4262c'><b>Not ready to score.</b></span><br>"
                + lines
                + ("<br>" + self._counts_text(counts) if counts.registered else "")
                + self._incomplete_warning()
            )
            return
        if not counts.registered:
            self.summary_label.setText(
                "Nothing scored yet. Reconcile the batch on the "
                "<b>Attendance</b> stage, verify an answer key, then "
                "<b>Calculate Results</b>."
            )
            return
        verdict = (
            " · <span style='color:#1b7f3b'><b>every candidate accounted for</b></span>"
            if counts.is_clear
            else ""
        )
        self.summary_label.setText(
            self._counts_text(counts) + verdict + self._incomplete_warning()
        )

    @staticmethod
    def _counts_text(counts: ResultCounts) -> str:
        """One line of counts; the problem counts only when there are any, in red."""
        by_set = ", ".join(
            f"Set {code}: {total}" for code, total in sorted(counts.by_set.items())
        )
        parts = [
            f"Candidates <b>{counts.registered}</b>",
            f"Scored <b>{counts.scored}</b>" + (f" ({by_set})" if by_set else ""),
            f"Absent <b>{counts.absent}</b>",
        ]
        parts.extend(
            f"<span style='color:#a4262c'>{label} <b>{value}</b></span>"
            for label, value in (
                ("Cannot be scored", counts.blocked),
                ("Need recalculating", counts.stale),
            )
            if value
        )
        return " · ".join(parts)

    def _incomplete_warning(self) -> str:
        """Say, when it is true, that these results may be incomplete.

        Results stay viewable while rejected sheets await their rescan - a
        rescan may take days - but they must not look finished. Final export
        of such a set asks for an explicit *Export incomplete results* on the
        Reports stage.
        """
        session = self.state.session
        if session is None or not self.state.batch_id:
            return ""
        cases = scan_lifecycle.count_cases(session.database, self.state.batch_id)
        text = ""
        if cases.outstanding:
            text += (
                f"<br><span style='color:#a4262c'><b>May be incomplete:</b> "
                f"{cases.outstanding} rejected sheet(s) awaiting rescan.</span> "
                f"<a href='{RESCANS_LINK}'>Settle on Resolve</a> - link the "
                "rescan, undo the reject, or mark <i>No Rescan Coming</i>."
            )
        if cases.deferred:
            # A deferred sheet is an open decision, not a reviewed one: the
            # results must not read as a completely reviewed dataset.
            text += (
                f"<br><span style='color:#a4262c'><b>{cases.deferred} deferred "
                "sheet(s) left out of the results.</b></span> Restore or reject "
                "them on the <b>Attendance</b> stage."
            )
        return text

    # ------------------------------------------------------------------
    # The detail panel
    # ------------------------------------------------------------------
    def _show_result(self, result: StoredResult | None) -> None:
        """Explain one candidate's mark question by question."""
        self.detail_table.setRowCount(0)
        absent = result is not None and result.status is ResultStatus.ABSENT
        for stamp in self.absent_stamps:
            stamp.set_shown(absent)
        if result is None:
            self.detail_label.setText("Select a candidate to see their marks.")
            self._update_enabled()
            return

        parts = [
            f"<b>{result.candidate_id}</b>"
            + (f" - {result.display_name}" if result.display_name else "")
            + f" · Set <b>{result.set_code or '(not read)'}</b> · "
            f"<b>{result.status.label}</b>"
        ]
        if result.has_mark:
            parts.append(
                f" · Total <b>{_mark_text(result.final_score)}</b>"
                + (
                    f" (raw {format_mark(result.raw_score)}, raised to the "
                    "minimum)"
                    if result.clamped and result.raw_score is not None
                    else ""
                )
            )
            parts.append(f"<br>{result.describe_provenance()}")
            parts.append(f"<br>Answers: <code>{result.answer_string}</code>")
            if result.corrected_questions:
                parts.append(
                    "<br>Corrected on the Resolve stage: Q"
                    + ", Q".join(str(n) for n in sorted(result.corrected_questions))
                    + " - the machine's reading is kept."
                )
        if result.status is ResultStatus.BLOCKED:
            parts.append(f"<br><b>{result.describe_blocks()}</b>")
        if result.is_stale:
            parts.append(
                f"<br><span style='color:#a4262c'><b>{result.describe_stale()}."
                "</b> The mark below is what the earlier inputs produced.</span>"
            )
        self.detail_label.setText("".join(parts))

        database = self.database
        breakdown = (
            scoring_store.breakdown_for(database, result) if database else None
        )
        if breakdown is None:
            self._update_enabled()
            return

        self.detail_table.setRowCount(len(breakdown.questions))
        for row, item in enumerate(breakdown.questions):
            machine = _readable(
                result.machine_answer_string,
                item.number - result.first_question,
            )
            values = (
                str(item.number),
                machine,
                _readable(result.answer_string, item.number - result.first_question),
                item.key,
                item.outcome.label,
                item.display_mark,
            )
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == 4 and item.outcome is QuestionOutcome.WRONG_QUESTION:
                    cell.setToolTip(
                        "Withdrawn for this set: full credit whatever was "
                        "marked, and never a deduction."
                    )
                if column == 1 and machine != values[2]:
                    cell.setToolTip(
                        "Recognition read this; a reviewer decided otherwise. "
                        "Both are kept."
                    )
                self.detail_table.setItem(row, column, cell)
        self._update_enabled()

    # ------------------------------------------------------------------
    # Enablement and lifetime
    # ------------------------------------------------------------------
    def _update_enabled(self) -> None:
        """Enable only what the current state allows."""
        database = self.database
        ready = (
            database is not None
            and bool(self.state.roster_ids)
            and self.state.batch_id is not None
            and self.state.template is not None
        )
        if database is not None and roster_mode.is_ignored(database):
            # No candidate list: Calculate Results writes the workbooks of
            # every scanned sheet (make_rosterless_workbooks).
            ready = self.state.batch_id is not None and self.state.template is not None
            self.configure_button.setEnabled(True)
            self.check_button.setEnabled(True)
            self.score_button.setEnabled(ready)
            self.rescore_button.setEnabled(False)
            self.review_button.setEnabled(False)
            return
        selected = self.selected_result()
        self.annotate_button.setEnabled(
            bool(self.state.results)
            and self.state.template is not None
            and not (self._annotator is not None and self._annotator.isRunning())
        )
        self.configure_button.setEnabled(database is not None)
        self.check_button.setEnabled(ready)
        self.score_button.setEnabled(ready)
        self.rescore_button.setEnabled(ready and selected is not None)
        self.review_button.setEnabled(
            selected is not None and selected.scan_id is not None
        )

    def shutdown(self) -> None:
        """Wait for every scoring run this page started."""
        self._closing = True
        workers = self._workers
        self._worker = None
        self._workers = []
        for worker in workers:
            if worker.isRunning():
                worker.cancel()
                worker.wait(10_000)
        if self._annotator is not None and self._annotator.isRunning():
            self._annotator.cancel()
            self._annotator.wait(30_000)
        self.marked_sheet.shutdown()
        self.dashboard.shutdown()

    def closeEvent(self, event: object) -> None:
        """Join the workers before the page goes away."""
        self.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]


RESCANS_LINK = "rescans"
"""The summary's link to the Resolve stage's *Rejected / Rescan* view."""

ABSENT_STAMP = "ABSENT"
"""Stamped across the Questions and Marked sheet views for an absent candidate."""


def _short_rule(line: str) -> str:
    """One rule of :meth:`ScoringPolicy.describe`, compacted for a single line.

    ``"Correct answer:   +1.00"`` becomes ``"Correct +1.00"``, and the
    negative-marking rule keeps only its wording.
    """
    key, _, value = line.partition(":")
    value = " ".join(value.split())
    if key == "Negative marking":
        return value
    return f"{key.removesuffix(' answer')} {value}".strip()


def _mark_text(value: Fraction | None) -> str:
    """Render a mark that may be absent.

    An absent candidate has no mark, not a mark of zero, so this shows a dash
    rather than inventing one.
    """
    return format_mark(value) if value is not None else "-"


def _readable(answers: str, offset: int) -> str:
    """Render one position of an answer string for a table cell."""
    if not 0 <= offset < len(answers):
        return ""
    character = answers[offset]
    if character == BLANK:
        return "(blank)"
    if character == MULTIPLE:
        return "(multiple)"
    return character
