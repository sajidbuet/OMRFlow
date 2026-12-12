"""Reconcile scanned scripts against the registered candidates (Phase 7).

The stage where an examination office satisfies itself that every script
belongs to somebody and everybody who sat the paper handed one in - and, when
the two disagree, looks at the paper to find out why.

Shape of the page:

    ┌───────────────────────────────────────────────────────────────┐
    │ ATTENDANCE BY SET   Exam: ...                                 │
    │ set · description · file · candidates · present · absent · …  │
    │ Choose/Replace Attendance File · Sample             Reconcile │
    │ Set 10 · file.xlsx · 100 candidates · 95 present · 5 absent   │
    ├───────────────────────────────────────────────────────────────┤
    │ [Matched 93] [Missing script 2] [Absent + script 1] [...]     │
    ├──────────────────────────────┬────────────────────────────────┤
    │ filters · search             │ (scrolls)                      │
    │ exception / candidate table  │ the problem, in sentences      │
    │ (the main work area)         │ related scripts · Inspect      │
    │                              │ where to look                  │
    │                              │ scan + Student ID / set editor │
    │                              │ other decisions · history      │
    └──────────────────────────────┴────────────────────────────────┘

The rules the page is arranged around:

* **Attendance belongs to a Set, and the pairing is unmistakable.** Each
  defined Set has its own row, its own attendance file and its own candidate
  list; selecting a Set is what decides whose reconciliation is below. One
  Set's workbook is never offered to another (§3, §15).
* **Every problem is visible, and so is the evidence.** An entry shows all its
  issues, and any script behind one can be opened - the original scan, the
  bubbles as read - without leaving the stage.
* **A disagreement is shown, never settled by the machine.** Attendance saying
  a candidate was absent does not change what their script says, and a similar
  roll number does not reassign a script. The page *suggests* where to look;
  a person decides.
* **A correction is the real correction.** Correcting a Student ID here goes
  through the same review ledger the Resolve stage writes
  (:mod:`omr_scanner.services.field_edit`): the machine's value is kept, the
  operator's becomes effective for every later stage, and the change is
  audited and undoable. Reconciliation is then recomputed at once.
* **No destructive shortcut exists.** Nothing drops a script, picks a
  duplicate or edits the imported roster.
* **Every sheet gets an explicit disposition.** A duplicate is settled by
  inspecting each copy and choosing *Keep This Script*; an unwanted sheet is
  *Rejected / Excluded*; an undecided one is *Deferred*; either is *Restored*.
  All four go through the Reject & Rescan lifecycle
  (:mod:`omr_scanner.services.scan_lifecycle`) - the one authority on whether
  a scan may contribute to a result - so reconciliation, duplicate detection,
  scoring and every export agree, across restarts. Nothing is deleted.

A project with no Sets defined yet still works: attendance is then *unscoped*
(one list for the project, ``set_id`` NULL), exactly as before Sets existed.

Candidate names and IDs are shown here - reconciliation would be impossible
otherwise - and are never written to a log line.
"""

from __future__ import annotations

import html
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.config.app_config import MAX_SPLIT_RATIO, MIN_SPLIT_RATIO
from omr_scanner.domain.reconciliation import (
    AttendanceSource,
    AttendanceState,
    ReconciliationEntry,
    ReconciliationIssue,
    ReconciliationReason,
    ReconciliationStatus,
    ResolutionState,
)
from omr_scanner.domain.review import FieldKind, ReasonCode
from omr_scanner.domain.scan_lifecycle import (
    EXCLUSION_REASONS,
    STATE_EXPLANATIONS,
    LifecycleState,
    RejectionReason,
    RescanCase,
)
from omr_scanner.errors import OMRScannerError
from omr_scanner.gui.attendance.import_dialog import RosterImportDialog
from omr_scanner.gui.attendance.worker import ReconcileResult, ReconcileWorker
from omr_scanner.gui.icons import load_icon
from omr_scanner.gui.pages.base_page import WorkflowPage
from omr_scanner.gui.review.inspector import ScriptInspector
from omr_scanner.gui.theme import (
    MIN_TARGET_SIZE,
    VARIANT_PRIMARY,
    VARIANT_PROPERTY,
    Color,
    Spacing,
    UiScale,
)
from omr_scanner.gui.ui_scale import (
    current_scale,
    scale_layout,
    scale_widget,
    set_scaled_stylesheet,
)
from omr_scanner.gui.widgets import CollapsibleSection
from omr_scanner.gui.widgets.buttons import set_available
from omr_scanner.gui.widgets.empty_state import EmptyStateOverlay
from omr_scanner.services import (
    load_template,
    reconciliation_store,
    report_store,
    resolve_active_template,
    review_store,
    roster_mode,
    scan_lifecycle,
    scan_sessions,
    session_population,
    session_scope,
    set_attendance,
    table_export,
)
from omr_scanner.services.candidate_import import (
    CandidateImportError,
    save_sample_template,
)
from omr_scanner.services.reconciliation_leads import (
    InvestigationLead,
    OutOfSetScript,
    owner_leads,
    script_leads,
)
from omr_scanner.services.set_identity import same_set

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Iterator

    from omr_scanner.domain.exam_sets import ExamSet
    from omr_scanner.domain.reconciliation import ScriptView
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.gui.pages.catalog import WorkflowPageSpec
    from omr_scanner.services import ProjectDatabase, ProjectSession
    from omr_scanner.services.reconciliation_store import RosterSummary
    from omr_scanner.services.scan_lifecycle import SheetFacts
    from omr_scanner.services.set_attendance import SetAttendanceStatus

_LOGGER = logging.getLogger(__name__)

SAMPLE_FILENAME = "candidate_attendance_sample.xlsx"

DEFAULT_SPLIT_RATIO = 0.6
"""The table's share of the work area until the operator moves the divider."""

SPLIT_SETTLE_MS = 400
"""How long the divider must be still before its position is remembered."""

TABLE_COLUMNS: tuple[str, ...] = (
    "Status",
    "Candidate ID",
    "Name",
    "Room",
    "Attendance",
    "Scripts",
    "Recognised ID",
    "Issue",
    "Review",
)

STATUS_COLUMN = 0
ROOM_COLUMN = 3
ISSUE_COLUMN = 7


def _natural_key(text: str) -> tuple[int, float, str]:
    """Sort key: numbers numerically and before words, words case-blind."""
    stripped = text.strip()
    try:
        return (0, float(stripped), "")
    except ValueError:
        return (1, 0.0, stripped.casefold())

SET_COLUMNS: tuple[str, ...] = (
    "Set",
    "Description",
    "Attendance file",
    "Candidates",
    "Present",
    "Absent",
    "Status",
)
"""The per-Set table's columns.

The result template is **not** a column. It looked like a second attendance
file - the same kind of workbook name in the same kind of cell - and it is
not something an operator reconciling attendance acts on. It is shown in the
selected set's detail line and in the Status cell's tooltip instead, and the
Reports stage is where it is chosen."""

SET_STATUS_COLUMN = 6

SET_TABLE_VISIBLE_ROWS = 4
"""How many set rows are shown before the set table scrolls. Most projects
have one to three sets; a fifty-set project scrolls rather than pushing the
work area off the screen."""

NO_SETS_TEXT = (
    "No sets are defined for this project yet. Attendance below applies to the "
    "whole project. To give each post or paper its own attendance file, define "
    "the sets in File > Project Configuration..."
)

COMMON_LIST_TEXT = (
    "This examination uses <b>one common candidate list for all sets</b>. The "
    "list below is reconciled against every scanned sheet whatever its set, and "
    "the result is one combined workbook. Change this in File > Project "
    "Configuration..."
)

ROSTER_IGNORED_TEXT = (
    "This examination <b>ignores the candidate list</b>: no attendance is "
    "reconciled, and the Reports stage prepares a result for every scanned "
    "sheet. Change this in File > Project Configuration..."
)

NO_ATTENDANCE_CELL = "None assigned"

UNASSIGNED_ROSTER_TEXT = (
    "This project has a candidate list from before attendance was per-set. It "
    "has deliberately not been attached to any set - choose which set it "
    "belongs to, or import a fresh list for each set."
)

_ID_SUSPECT: frozenset[ReconciliationStatus] = frozenset(
    {
        ReconciliationStatus.ABSENT_WITH_SCRIPT,
        ReconciliationStatus.UNKNOWN_ID,
        ReconciliationStatus.UNRESOLVED_CANDIDATE_ID,
    }
)
"""Rows whose script most likely carries a wrong Student ID: selecting one
opens the scan with the Student ID box ready."""

UNRECOGNISED: tuple[ReconciliationStatus, ...] = (
    ReconciliationStatus.UNKNOWN_ID,
    ReconciliationStatus.UNRESOLVED_CANDIDATE_ID,
)

ALL_CANDIDATES = "All candidates"
EXCEPTIONS_ONLY = "Exceptions only"
REJECTED_SHEETS = "Rejected / excluded sheets"
"""Lists every sheet out of play: excluded, and awaiting a rescan."""
RESIZE_PRECISION_ROWS = 200
"""Rows sampled when sizing columns to their contents (Qt's default is 1000)."""

SEARCH_DELAY_MS = 300
"""How long typing in the search box must pause before the table is searched."""

CHANGED_BY_OPERATOR = "Changed by operator"
EXPELLED_STATUS = "✖ Expelled"
"""Rows with a script whose Student ID or set an operator corrected, or that
a reviewer assigned to a candidate."""
DEFERRED_SHEETS = "Deferred sheets"
EXPELLED_CANDIDATES = "Expelled candidates"
"""Candidates recorded as expelled: the *Expelled* chip's view."""
MARK_EXPELLED_TEXT = "Mark Expelled..."

REJECTED_FOR_RESCAN_GUIDE = (
    "Awaiting a rescan, so the results wait for it. Wrong category chosen? "
    "Undo Reject puts the sheet back exactly as it was. No rescan will come "
    "(candidate expelled, wrong document, duplicate)? Expel Candidate... or "
    "Reject / Exclude... records that instead. A rescan has arrived? Link it "
    "under Resolve > Rejected / Rescan."
)
"""What the operator may do with a sheet rejected for a rescan."""

_EXCLUDABLE = frozenset(
    {LifecycleState.ACTIVE, LifecycleState.DEFERRED, LifecycleState.REJECTED_PENDING_RESCAN}
)
"""States *Reject / Exclude* and *Expel Candidate* accept. A sheet awaiting a
rescan has its rejection taken back first (no rescan is coming)."""


def _restorable(state: LifecycleState) -> bool:
    """Whether *Restore* / *Undo Reject* applies to a sheet in ``state``."""
    return state.is_disposition or state is LifecycleState.REJECTED_PENDING_RESCAN


_DISPOSITION_VIEWS: dict[str, LifecycleState] = {
    REJECTED_SHEETS: LifecycleState.EXCLUDED,
    DEFERRED_SHEETS: LifecycleState.DEFERRED,
}
"""Views that list *sheets* by disposition rather than reconciliation entries.

A rejected / excluded sheet takes part in no reconciliation, and a deferred
one only when it reads as a registered candidate - so neither could be found
through the entry filters. These views are where every one of them stays
visible."""

_STATUS_FILTERS: tuple[tuple[str, tuple[ReconciliationStatus, ...]], ...] = (
    (ALL_CANDIDATES, ()),
    (EXCEPTIONS_ONLY, ()),
    ("Missing script", (ReconciliationStatus.PRESENT_WITHOUT_SCRIPT,)),
    (
        "Script found — set unresolved",
        (ReconciliationStatus.SCRIPT_SET_UNRESOLVED,),
    ),
    (
        "Rejected — rescan required",
        (ReconciliationStatus.RESCAN_REQUIRED,),
    ),
    ("Absent but script found", (ReconciliationStatus.ABSENT_WITH_SCRIPT,)),
    ("Unrecognised ID", UNRECOGNISED),
    ("Duplicate scripts", (ReconciliationStatus.DUPLICATE_SCRIPT,)),
    ("Script deferred", (ReconciliationStatus.SCRIPT_DEFERRED,)),
    ("Matched", (ReconciliationStatus.MATCHED,)),
    ("Absent, confirmed", (ReconciliationStatus.ABSENT_CONFIRMED,)),
    (CHANGED_BY_OPERATOR, ()),
    (EXPELLED_CANDIDATES, ()),
    (REJECTED_SHEETS, ()),
    (DEFERRED_SHEETS, ()),
)

_RESOLUTION_FILTERS: tuple[tuple[str, tuple[ResolutionState, ...]], ...] = (
    ("Any review state", ()),
    ("Needs review", (ResolutionState.OPEN,)),
    ("Resolved", (ResolutionState.RESOLVED,)),
    ("Accepted as-is", (ResolutionState.DISMISSED,)),
    ("Deferred", (ResolutionState.DEFERRED,)),
)

_SERIOUS: frozenset[ReconciliationStatus] = frozenset(
    {ReconciliationStatus.ABSENT_WITH_SCRIPT, ReconciliationStatus.DUPLICATE_SCRIPT}
)
"""Contradictions - two records that cannot both be true. Drawn in the error
colour; everything else that needs review is amber."""

_MARKERS: dict[ReconciliationStatus, str] = {
    ReconciliationStatus.MATCHED: "✓",
    ReconciliationStatus.ABSENT_CONFIRMED: "○",
    ReconciliationStatus.PRESENT_WITHOUT_SCRIPT: "⚠",
    ReconciliationStatus.UNKNOWN_ID: "⚠",
    ReconciliationStatus.UNRESOLVED_CANDIDATE_ID: "⚠",
    ReconciliationStatus.ABSENT_WITH_SCRIPT: "!",
    ReconciliationStatus.DUPLICATE_SCRIPT: "!",
    ReconciliationStatus.RESCAN_REQUIRED: "✖",
    ReconciliationStatus.SCRIPT_SET_UNRESOLVED: "◐",
    ReconciliationStatus.SCRIPT_DEFERRED: "⏸",
}
"""A glyph beside every status word, so the state is never colour alone."""

_EXPLANATIONS: dict[ReconciliationStatus, str] = {
    ReconciliationStatus.PRESENT_WITHOUT_SCRIPT: (
        "The sheet may never have been scanned, its Student ID may be unread "
        "or incomplete, or the candidate may have filled in another roll "
        "number. The scripts under <b>Where to look</b> are the likeliest "
        "places it is filed; nothing is reassigned automatically."
    ),
    ReconciliationStatus.ABSENT_WITH_SCRIPT: (
        "Another candidate may have filled in this roll number by mistake. "
        "Inspect the script: if the roll number on it is not this candidate's, "
        "correct the Student ID; if this candidate really did attend, override "
        "the attendance instead. Attendance is never changed to match the scan, "
        "nor the scan to match attendance."
    ),
    ReconciliationStatus.UNKNOWN_ID: (
        "The roll number read is not on this set's candidate list. It may have "
        "been misread, mistyped by the candidate, or belong to another set. "
        "Inspect the script and correct the Student ID if it is wrong. If the "
        "sheet should never have been part of this exam - an accidental scan, "
        "the wrong form, a blank page - <b>Reject / Exclude</b> it; if you are "
        "not sure yet, <b>Defer</b> it. No fake candidate ID is needed."
    ),
    ReconciliationStatus.UNRESOLVED_CANDIDATE_ID: (
        "Part of this script's Student ID could not be read. Inspect the "
        "script and type the complete ID - the same correction the Resolve "
        "stage records."
    ),
    ReconciliationStatus.DUPLICATE_SCRIPT: (
        "More than one script reads as this ID. If the same sheet was scanned "
        "twice, inspect each copy (<b>Script 1 of N</b> below), select the one "
        "to keep and choose <b>Keep This Script</b>: every other copy is "
        "rejected / excluded - kept in the project, never deleted, and "
        "restorable. If a copy is another candidate's sheet, correct its "
        "Student ID instead. Nothing is chosen for you."
    ),
    ReconciliationStatus.RESCAN_REQUIRED: (
        "This candidate's script <b>was received</b>, but it was rejected as "
        "unusable on the Resolve stage and does not count. Rescan the sheet, "
        "then confirm the rescan under <b>Resolve &gt; Rejected / Rescan</b>. "
        "This is not the same as no script having arrived."
    ),
    ReconciliationStatus.SCRIPT_SET_UNRESOLVED: (
        "A script with exactly this Student ID exists, but its set code is not "
        "settled (or names no defined set), so no set reconciles it yet. "
        "Settle its set code on the Resolve stage; it will then appear here."
    ),
    ReconciliationStatus.SCRIPT_DEFERRED: (
        "You deferred the decision about this candidate's script. You can carry "
        "on with the rest of Attendance, but until you <b>Restore</b> it (or "
        "<b>Reject / Exclude</b> it) the candidate is not scored and the "
        "Results stage says the results are incomplete."
    ),
}


_LOOK_FOR_SCRIPT: tuple[ReconciliationStatus, ...] = (
    ReconciliationStatus.PRESENT_WITHOUT_SCRIPT,
    ReconciliationStatus.SCRIPT_SET_UNRESOLVED,
)
"""A candidate with no valid script here whose sheet may exist elsewhere - the
entries *Where to look* searches scripts for. A rejected sheet's candidate is
not among them: their script is known, and its rescan is found on Resolve."""


_CHIP_FILTERS: dict[str, str] = {
    "matched": "Matched",
    "missing": "Missing script",
    "absent": "Absent but script found",
    "unrecognised": "Unrecognised ID",
    "duplicate": "Duplicate scripts",
    "rejected": REJECTED_SHEETS,
    "expelled": EXPELLED_CANDIDATES,
    "deferred": DEFERRED_SHEETS,
}
"""Which status filter each summary chip selects."""


@dataclass
class AttendancePageState:
    """Everything the page is currently looking at.

    Attributes:
        session: The open project, or ``None``.
        sets: Every defined set's attendance state, in the operator's order.
        selected_set_id: Which set the reconciliation below belongs to.
            ``None`` means the project's unscoped list, never "whichever set
            happened to be imported last".
        roster: The selected set's candidate list, or ``None``. **Never
            another set's.**
        template: The project's template, which the script inspector needs to
            re-read a sheet. ``None`` until one is known.
        entries: The rows the table shows, in order.
        all_entries: Every entry of the current reconciliation, unfiltered -
            what the investigation leads are drawn from. Re-read whenever the
            reconciliation changes, not on every filter change.
        scope: How the batch's scripts divide around the selected set - in
            it, in other sets, or with a set code still to settle. Cached on
            the same terms as :attr:`all_entries`.
    """

    session: ProjectSession | None = None
    sets: tuple[SetAttendanceStatus, ...] = ()
    selected_set_id: str | None = None
    roster: RosterSummary | None = None
    batch_id: str | None = None
    """The selected session's downstream **store** - derived from
    :attr:`scan_session_id` (0.1.1 phase 4)."""
    scan_session_id: str | None = None
    """The scan session being reconciled: the authoritative selection
    (default: the active session)."""
    operator: str = ""
    template: OmrTemplate | None = None
    entries: list[ReconciliationEntry] = field(default_factory=list)
    all_entries: list[ReconciliationEntry] | None = None
    scope: reconciliation_store.SetScriptScope | None = None
    outside: tuple[OutOfSetScript, ...] | None = None
    dispositions: list[RescanCase] = field(default_factory=list)
    """The rows of a *Rejected / excluded* or *Deferred* sheet view."""

    facts: dict[int, SheetFacts] = field(default_factory=dict)
    """Identifying facts for the scripts the detail panel is showing."""

    @property
    def has_sets(self) -> bool:
        """Whether this project defines any sets at all."""
        return bool(self.sets)

    def status_for(self, set_id: str | None) -> SetAttendanceStatus | None:
        """The status row for one set id, if it is still in the list."""
        if set_id is None:
            return None
        return next(
            (item for item in self.sets if item.exam_set.set_id == set_id), None
        )


def _section_heading(text: str) -> QLabel:
    """A small uppercase heading - a group box's title without the box."""
    label = QLabel(text.upper())
    label.setObjectName("attendanceSectionHeading")
    return label


class AttendancePage(WorkflowPage):
    """Import a candidate list, reconcile it, and investigate what disagrees."""

    roster_imported = Signal(int)
    """Emitted with the new roster's id after an import."""

    reconciled = Signal()
    """Emitted whenever the reconciliation table has been rebuilt."""

    resolution_recorded = Signal()
    """Emitted after an operator decision has been stored - including a
    Student ID or set code corrected from the inspector."""

    lifecycle_changed = Signal(int)
    """Emitted with a scan id after a sheet was kept, rejected / excluded,
    deferred or restored here - every stage that depends on script validity
    re-reads."""

    split_ratio_changed = Signal(float)
    """Emitted, settled, after the operator moves the work-area divider: the
    table's share of the width. The window persists it; the page never writes
    a configuration file."""

    def __init__(self, spec: WorkflowPageSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent, expand=True, show_summary=False, compact=True)
        set_scaled_stylesheet(self, "attendance_stage")
        self.state = AttendancePageState()
        self.last_template_blocker = ""
        """Why the last assigned file did not become the set's result template."""
        self._worker: ReconcileWorker | None = None
        self._workers: list[ReconcileWorker] = []
        self._after_correction: tuple[str, int, int] | None = None
        self._expelled: frozenset[str] = frozenset()
        """Student IDs expelled in this session - shown *Expelled*."""
        self._offer_id: str | None = None
        """A Student ID to put in the inspector's box once the scan loads -
        ``""`` focuses the box without a suggestion, ``None`` does nothing."""
        """``(candidate_id, row, scan_id)`` of the entry an inspector correction
        was made from, while the reconciliation it triggered is running."""
        # Set while an import redraws before its reconciliation finishes.
        self._defer_scope = False
        self._chips: dict[str, QPushButton] = {}
        self._filling_scripts = False
        self._last_disposition: tuple[str, tuple[int, ...]] | None = None
        """``(what was done, scans it took out of play)`` - what *Undo Last
        Disposition* restores."""

        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(top_layout, spacing=Spacing.XS)
        top_layout.addWidget(self._build_roster_bar())
        top_layout.addWidget(self._build_summary())

        work = QSplitter(Qt.Orientation.Horizontal)
        work.setObjectName("reconciliationSplitter")
        work.setChildrenCollapsible(False)
        work.addWidget(self._build_table_panel())
        work.addWidget(self._build_detail_panel())
        work.setStretchFactor(0, 3)
        work.setStretchFactor(1, 2)
        work.setSizes([600, 400])
        self.work_splitter = work
        self._split_ratio: float | None = None
        # The ratio is re-applied whenever the splitter itself is resized, so
        # it holds from the first real layout and across window resizes.
        work.installEventFilter(self)
        # Dragging the divider emits a stream of moves; the preference is
        # written once, when the operator lets go.
        self._split_timer = QTimer(self)
        self._split_timer.setSingleShot(True)
        self._split_timer.setInterval(SPLIT_SETTLE_MS)
        self._split_timer.timeout.connect(self._emit_split_ratio)
        work.splitterMoved.connect(self._on_splitter_moved)

        # The set section takes exactly the height it needs and no more; every
        # remaining pixel goes to the work area, which is where the work is.
        top.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.body.addWidget(top)
        self.body.addWidget(work, stretch=1)

        self._install_shortcuts()
        self._update_enabled()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_roster_bar(self) -> QWidget:
        """The exam, one row per Set, and the commands that change them."""
        box = QWidget()
        box.setObjectName("candidateRosterBox")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)

        heading = QHBoxLayout()
        scale_layout(heading, spacing=Spacing.MD)
        heading.addWidget(_section_heading("Attendance by set"))
        self.exam_label = QLabel("")
        self.exam_label.setObjectName("attendanceExamNameLabel")
        self.exam_label.setTextFormat(Qt.TextFormat.RichText)
        heading.addWidget(self.exam_label, stretch=1)
        # Which batch is reconciled - the Results stage names the one it marks,
        # so the two can be compared at a glance.
        self.batch_label = QLabel("")
        self.batch_label.setObjectName("attendanceBatchLabel")
        self.batch_label.setTextFormat(Qt.TextFormat.RichText)
        heading.addWidget(self.batch_label)
        layout.addLayout(heading)

        self.no_sets_label = QLabel(NO_SETS_TEXT)
        self.no_sets_label.setObjectName("attendanceNoSetsLabel")
        self.no_sets_label.setWordWrap(True)
        layout.addWidget(self.no_sets_label)

        self.set_table = QTableWidget(0, len(SET_COLUMNS))
        self.set_table.setObjectName("setAttendanceTable")
        self.set_table.setHorizontalHeaderLabels(list(SET_COLUMNS))
        self.set_table.verticalHeader().setVisible(False)
        self.set_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.set_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.set_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.set_table.setAlternatingRowColors(True)
        header = self.set_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.set_table.itemSelectionChanged.connect(self._on_set_selection_changed)
        layout.addWidget(self.set_table)

        self.unassigned_label = QLabel(UNASSIGNED_ROSTER_TEXT)
        self.unassigned_label.setObjectName("unassignedRosterLabel")
        self.unassigned_label.setWordWrap(True)
        self.unassigned_label.setStyleSheet(f"color: {Color.DESTRUCTIVE};")
        self.unassigned_label.setVisible(False)
        layout.addWidget(self.unassigned_label)

        buttons = QHBoxLayout()
        scale_layout(buttons, spacing=Spacing.SM)
        self.import_button = QPushButton(
            load_icon("file-plus"), "Choose / Replace Attendance File..."
        )
        self.import_button.setObjectName("importRosterButton")
        self.import_button.setToolTip(
            "Import candidates and attendance for the selected set, from a CSV "
            "file or an Excel workbook. An Excel workbook also becomes that "
            "set's result template."
        )
        self.import_button.clicked.connect(self.prompt_import)
        buttons.addWidget(self.import_button)

        self.assign_existing_button = QPushButton("Assign Existing List To Set...")
        self.assign_existing_button.setObjectName("assignExistingRosterButton")
        self.assign_existing_button.setToolTip(
            "Attach the project's pre-existing candidate list to the selected "
            "set. Nothing is attached automatically, because nothing in the "
            "old data says which set it was for."
        )
        self.assign_existing_button.clicked.connect(self.assign_existing_roster)
        self.assign_existing_button.setVisible(False)
        buttons.addWidget(self.assign_existing_button)

        self.sample_button = QPushButton(load_icon("save"), "Download Sample Template...")
        self.sample_button.setObjectName("downloadSampleTemplateButton")
        self.sample_button.setToolTip(
            "Save an example candidate list showing the columns OMRFlow "
            "understands. Your own file does not have to match it exactly - "
            "you map the columns when you import."
        )
        self.sample_button.clicked.connect(self.prompt_save_sample)
        buttons.addWidget(self.sample_button)
        buttons.addStretch(1)

        self.reconcile_button = QPushButton(load_icon("rotate-ccw"), "Reconcile")
        self.reconcile_button.setObjectName("reconcileButton")
        self.reconcile_button.setProperty(VARIANT_PROPERTY, VARIANT_PRIMARY)
        self.reconcile_button.setToolTip(
            "Match the scripts in the current batch against the selected set's "
            "candidate list."
        )
        self.reconcile_button.clicked.connect(self.reconcile)
        buttons.addWidget(self.reconcile_button)
        layout.addLayout(buttons)

        self.roster_label = QLabel("No candidate list imported")
        self.roster_label.setObjectName("activeRosterLabel")
        self.roster_label.setTextFormat(Qt.TextFormat.RichText)
        self.roster_label.setWordWrap(True)
        layout.addWidget(self.roster_label)

        self.template_label = QLabel("")
        self.template_label.setObjectName("setTemplateLabel")
        self.template_label.setTextFormat(Qt.TextFormat.RichText)
        self.template_label.setWordWrap(True)
        self.template_label.setStyleSheet(f"color: {Color.TEXT_TERTIARY};")
        layout.addWidget(self.template_label)
        return box

    def _build_summary(self) -> QWidget:
        """The counts, as chips that filter the table, and one line of verdict."""
        bar = QWidget()
        bar.setObjectName("reconciliationSummaryBox")
        # The verdict goes under the chips: beside eight of them it was
        # squeezed to a narrow, tall column that took the table's height.
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(0, 0, 0, 0)
        scale_layout(outer, spacing=Spacing.XS)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)
        outer.addLayout(layout)
        for key, label, tooltip in (
            ("matched", "Matched", "Expected present, exactly one script."),
            ("missing", "Missing script", "Expected present, no script found."),
            (
                "absent",
                "Absent + script",
                "Marked absent, yet a script reads as this candidate.",
            ),
            (
                "unrecognised",
                "Unrecognised",
                "A script whose ID is not on the list, or not yet fully read.",
            ),
            ("duplicate", "Duplicates", "More than one script under one ID."),
            (
                "rejected",
                "Rejected",
                "Sheets rejected / excluded from this exam's results, or "
                "awaiting a rescan - kept, never deleted, not counted as "
                "scripts. A rejection made by mistake is undone from here. "
                "An expelled candidate's cancelled sheet is counted here too.",
            ),
            (
                "expelled",
                "Expelled",
                "Candidates recorded as expelled (students, not sheets). Their "
                "scripts are cancelled and the results show EXPELLED instead of "
                "a mark. Record one with Mark Expelled... above the table.",
            ),
            (
                "deferred",
                "Deferred",
                "Sheets whose decision is postponed. Not scored while deferred; "
                "still an open item.",
            ),
        ):
            chip = QPushButton(f"{label}  -")
            chip.setObjectName("attendanceCountChip")
            chip.setProperty("chipKey", key)
            chip.setCheckable(True)
            chip.setToolTip(tooltip + " Click to show only these.")
            scale_widget(chip, minimum_height=MIN_TARGET_SIZE)
            chip.clicked.connect(lambda _checked=False, k=key: self.filter_by_chip(k))
            layout.addWidget(chip)
            self._chips[key] = chip
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("reconciliationSummaryLabel")
        self.summary_label.setTextFormat(Qt.TextFormat.RichText)
        self.summary_label.setWordWrap(True)
        layout.addStretch(1)
        outer.addWidget(self.summary_label)
        return bar

    def _build_table_panel(self) -> QWidget:
        """The filter row and the reconciliation table - the main work area."""
        panel = QWidget()
        panel.setObjectName("reconciliationTablePanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)

        filters = QHBoxLayout()
        scale_layout(filters, spacing=Spacing.SM)
        self.status_filter = QComboBox()
        self.status_filter.setObjectName("reconciliationStatusFilter")
        self.status_filter.setAccessibleName("Show candidates")
        for label, _ in _STATUS_FILTERS:
            self.status_filter.addItem(label)
        self.status_filter.setCurrentIndex(1)  # Exceptions first: that is the work.
        self.status_filter.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.status_filter, stretch=2)

        self.resolution_filter = QComboBox()
        self.resolution_filter.setObjectName("reconciliationResolutionFilter")
        self.resolution_filter.setAccessibleName("Review state filter")
        for label, _ in _RESOLUTION_FILTERS:
            self.resolution_filter.addItem(label)
        self.resolution_filter.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.resolution_filter, stretch=1)

        self.search_box = QLineEdit()
        self.search_box.setObjectName("reconciliationSearchBox")
        self.search_box.setPlaceholderText("Search ID, name or recognised ID  (Ctrl+F)")
        self.search_box.setClearButtonEnabled(True)
        # Searched once typing pauses, not on every keystroke: a search that
        # matches thousands of candidates re-reads and refills the table.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self.refresh_table)
        self.search_box.textChanged.connect(lambda _text: self._search_timer.start())
        self.search_box.returnPressed.connect(self._search_now)
        filters.addWidget(self.search_box, stretch=3)
        # Here, always in view: the same command lower in the detail panel
        # ("Candidate was expelled") sits below the scan and was not found.
        self.mark_expelled_button = QPushButton(MARK_EXPELLED_TEXT)
        self.mark_expelled_button.setObjectName("markExpelledButton")
        self.mark_expelled_button.setToolTip(
            "Record a candidate as expelled: the selected one, or - with none "
            "selected - any candidate by Student ID. Every script of theirs is "
            "cancelled (a sheet rejected for a rescan is taken back first), the "
            "results show EXPELLED instead of a mark, and the Expelled count "
            "above goes up. You are asked to confirm."
        )
        self.mark_expelled_button.clicked.connect(self.mark_expelled_by_id)
        filters.addWidget(self.mark_expelled_button)
        scale_widget(self.mark_expelled_button, minimum_height=MIN_TARGET_SIZE)
        layout.addLayout(filters)

        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setObjectName("reconciliationTable")
        self.table.setHorizontalHeaderLabels(list(TABLE_COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # The issue sentence takes what is left and elides; its full text is
        # the cell's tooltip. Everything before it is short and fixed.
        header.setSectionResizeMode(ISSUE_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(48)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        # Sorted by OMRFlow, not by the view: the page maps a table row to
        # ``state.entries[row]``, so the list itself is put in order. No
        # indicator means file order; each click on a heading toggles it.
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setToolTip("Click a column heading to sort by it; click again to reverse.")
        header.sortIndicatorChanged.connect(self._on_sort_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.doubleClicked.connect(lambda _index: self.inspect_primary())
        layout.addWidget(self.table, stretch=1)
        self.table_empty_state = EmptyStateOverlay(
            self.table, self._empty_table_message, self._on_empty_state_link
        )

        footer = QHBoxLayout()
        scale_layout(footer, spacing=Spacing.SM)
        self.table_count_label = QLabel("")
        self.table_count_label.setObjectName("reconciliationCountLabel")
        self.table_count_label.setTextFormat(Qt.TextFormat.RichText)
        self.table_count_label.setWordWrap(True)
        footer.addWidget(self.table_count_label, stretch=1)
        self.previous_unresolved_button = QPushButton("Previous unresolved")
        self.previous_unresolved_button.setObjectName("previousUnresolvedEntryButton")
        self.previous_unresolved_button.setToolTip(
            "Back to the previous row in this view that still needs review (Ctrl+Up)"
        )
        self.previous_unresolved_button.clicked.connect(self.select_previous_unresolved)
        footer.addWidget(self.previous_unresolved_button)
        self.next_unresolved_button = QPushButton("Next unresolved")
        self.next_unresolved_button.setObjectName("nextUnresolvedEntryButton")
        self.next_unresolved_button.setToolTip(
            "On to the next row in this view that still needs review (Ctrl+Down)"
        )
        self.next_unresolved_button.clicked.connect(self.select_next_unresolved)
        footer.addWidget(self.next_unresolved_button)
        self.export_view_button = QPushButton("Export View...")
        self.export_view_button.setObjectName("exportAttendanceViewButton")
        self.export_view_button.setToolTip(
            "Save the rows shown - this filter and search, in this order - as "
            "a CSV or Excel file."
        )
        self.export_view_button.clicked.connect(self.prompt_export_view)
        footer.addWidget(self.export_view_button)
        for button in (
            self.previous_unresolved_button,
            self.next_unresolved_button,
            self.export_view_button,
        ):
            # 24 px: the smallest comfortable pointer target (WCAG 2.2 2.5.8).
            scale_widget(button, minimum_height=MIN_TARGET_SIZE)
        layout.addLayout(footer)
        self.navigation_note = QLabel("")
        self.navigation_note.setObjectName("reconciliationNavigationNote")
        self.navigation_note.setStyleSheet(f"color: {Color.STATUS_BUSY};")
        self.navigation_note.setVisible(False)
        layout.addWidget(self.navigation_note)
        return panel

    def _build_detail_panel(self) -> QWidget:
        """The selected entry: what is wrong, its scripts, the evidence, and what to do.

        Scrolls as a whole, and nothing else on the page does, so however
        short the window every control needed to finish a correction is one
        scroll away - never clipped below the bottom edge.
        """
        scroll = QScrollArea()
        scroll.setObjectName("reconciliationDetailScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        panel = QWidget()
        panel.setObjectName("reconciliationDetailPanel")
        layout = QVBoxLayout(panel)
        scale_layout(layout, margins=(Spacing.SM, 0, Spacing.SM, Spacing.SM), spacing=Spacing.XS)

        self.detail_label = QLabel("Select a row to see what needs attention.")
        self.detail_label.setObjectName("reconciliationDetailLabel")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.detail_label)

        layout.addWidget(_section_heading("Scripts"))
        self.scripts_list = QListWidget()
        self.scripts_list.setObjectName("entryScriptsList")
        self.scripts_list.setToolTip(
            "Every script attributed to this entry, including any set aside. "
            "Nothing here is ever deleted."
        )
        self.scripts_list.currentRowChanged.connect(self._on_script_row_changed)
        self.scripts_list.itemActivated.connect(lambda _item: self.inspect_selected_script())
        layout.addWidget(self.scripts_list)
        layout.addWidget(self._build_disposition_box())

        # Folded by default: the scan and its Student ID box are what the
        # operator needs first; the suggestions are there when wanted.
        leads_box = QWidget()
        leads_layout = QVBoxLayout(leads_box)
        leads_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(leads_layout, spacing=Spacing.XS)
        self.leads_heading = CollapsibleSection(
            "Where to look", leads_box, expanded=False
        )
        self.leads_heading.setObjectName("investigationLeadsSection")
        layout.addWidget(self.leads_heading)
        self.leads_list = QListWidget()
        self.leads_list.setObjectName("investigationLeadsList")
        self.leads_list.setToolTip(
            "Suggestions only, ranked by how many digits differ. Nothing is "
            "reassigned until you inspect a script and correct it."
        )
        self.leads_list.currentRowChanged.connect(lambda _row: self._update_enabled())
        self.leads_list.itemActivated.connect(lambda _item: self.follow_selected_lead())
        leads_layout.addWidget(self.leads_list)
        lead_actions = QHBoxLayout()
        self.lead_button = QPushButton("Inspect Script")
        self.lead_button.setObjectName("followLeadButton")
        self.lead_button.clicked.connect(self.follow_selected_lead)
        lead_actions.addWidget(self.lead_button)
        lead_actions.addStretch(1)
        leads_layout.addLayout(lead_actions)
        self.leads_empty_label = QLabel("")
        self.leads_empty_label.setObjectName("investigationLeadsEmptyLabel")
        self.leads_empty_label.setWordWrap(True)
        self.leads_empty_label.setStyleSheet(f"color: {Color.TEXT_TERTIARY};")
        leads_layout.addWidget(self.leads_empty_label)

        self.inspector_heading = _section_heading("Scan")
        layout.addWidget(self.inspector_heading)
        self.inspector = ScriptInspector()
        self.inspector.corrected.connect(self._on_script_corrected)
        self.inspector.enlarge_toggled.connect(self.set_scan_enlarged)
        # Once the sheet has been read, bring it into view: the operator asked
        # to see the evidence, and it may be below the fold.
        self.inspector.loaded.connect(self._show_loaded_scan)
        layout.addWidget(self.inspector)

        layout.addWidget(_section_heading("Other decisions"))
        layout.addWidget(self._build_actions())

        self.history_label = QLabel("")
        self.history_label.setObjectName("reconciliationHistoryLabel")
        self.history_label.setWordWrap(True)
        self.history_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.history_label)
        layout.addStretch(1)

        scroll.setWidget(panel)
        scroll.setMinimumWidth(360)
        self.detail_scroll = scroll
        return scroll

    def _build_disposition_box(self) -> QWidget:
        """The selected script: which copy, what identifies it, and what to do with it.

        Context-sensitive - a button is shown only when its action applies to
        the selected script - so the operator is never offered *Keep* for a
        single script or *Restore* for an active one.
        """
        box = QWidget()
        box.setObjectName("sheetDispositionBox")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)

        navigator = QHBoxLayout()
        scale_layout(navigator, spacing=Spacing.SM)
        self.previous_script_button = QPushButton("◀ Previous")
        self.previous_script_button.setObjectName("previousScriptButton")
        self.previous_script_button.setToolTip("Show the previous script of this entry.")
        self.previous_script_button.clicked.connect(lambda: self.step_script(-1))
        navigator.addWidget(self.previous_script_button)
        self.script_position_label = QLabel("")
        self.script_position_label.setObjectName("scriptPositionLabel")
        self.script_position_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        navigator.addWidget(self.script_position_label, stretch=1)
        self.next_script_button = QPushButton("Next ▶")
        self.next_script_button.setObjectName("nextScriptButton")
        self.next_script_button.setToolTip("Show the next script of this entry.")
        self.next_script_button.clicked.connect(lambda: self.step_script(1))
        navigator.addWidget(self.next_script_button)
        layout.addLayout(navigator)

        self.script_facts_label = QLabel("")
        self.script_facts_label.setObjectName("scriptFactsLabel")
        self.script_facts_label.setTextFormat(Qt.TextFormat.RichText)
        self.script_facts_label.setWordWrap(True)
        self.script_facts_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.script_facts_label)

        first = QHBoxLayout()
        scale_layout(first, spacing=Spacing.SM)
        self.inspect_button = QPushButton(load_icon("scan-line"), "Inspect / Correct ID / Set")
        self.inspect_button.setObjectName("inspectScriptButton")
        self.inspect_button.setProperty(VARIANT_PROPERTY, VARIANT_PRIMARY)
        self.inspect_button.setToolTip(
            "Open the selected script's original scan and its Student ID and "
            "set code, here, to check and correct them. (Enter)"
        )
        self.inspect_button.clicked.connect(self.inspect_selected_script)
        first.addWidget(self.inspect_button)
        self.keep_button = QPushButton("Keep This Script")
        self.keep_button.setObjectName("keepScriptButton")
        self.keep_button.setProperty(VARIANT_PROPERTY, VARIANT_PRIMARY)
        self.keep_button.setToolTip(
            "Keep the selected copy as this candidate's script and reject / "
            "exclude every other copy of the duplicate. You are asked to "
            "confirm, with each copy named. Nothing is deleted; Restore brings "
            "a rejected copy back."
        )
        self.keep_button.clicked.connect(self.keep_selected_script)
        first.addWidget(self.keep_button)
        first.addStretch(1)
        layout.addLayout(first)

        second = QHBoxLayout()
        scale_layout(second, spacing=Spacing.SM)
        self.exclude_sheet_button = QPushButton("Reject / Exclude...")
        self.exclude_sheet_button.setObjectName("excludeSheetButton")
        self.exclude_sheet_button.setToolTip(STATE_EXPLANATIONS[LifecycleState.EXCLUDED])
        self.exclude_sheet_button.clicked.connect(self.exclude_selected_script)
        second.addWidget(self.exclude_sheet_button)
        self.expel_button = QPushButton("Expel Candidate...")
        self.expel_button.setObjectName("expelCandidateButton")
        self.expel_button.setToolTip(
            "Cancel this candidate's script: it is excluded for good (no rescan) "
            "and the results show the candidate as EXPELLED instead of absent."
        )
        self.expel_button.clicked.connect(self.expel_selected_candidate)
        second.addWidget(self.expel_button)
        self.defer_button = QPushButton("Defer")
        self.defer_button.setObjectName("deferSheetButton")
        self.defer_button.setToolTip(STATE_EXPLANATIONS[LifecycleState.DEFERRED])
        self.defer_button.clicked.connect(self.defer_selected_script)
        second.addWidget(self.defer_button)
        self.restore_button = QPushButton("Restore")
        self.restore_button.setObjectName("restoreSheetButton")
        self.restore_button.setToolTip(
            "Return this sheet to active review, exactly as it was. If that "
            "makes a duplicate again, it is reported again."
        )
        self.restore_button.clicked.connect(self.restore_selected_script)
        second.addWidget(self.restore_button)
        self.undo_disposition_button = QPushButton("Undo Last Disposition")
        self.undo_disposition_button.setObjectName("undoDispositionButton")
        self.undo_disposition_button.setToolTip(
            "Restore the sheet(s) your last Keep, Reject / Exclude or Defer on "
            "this stage took out of play."
        )
        self.undo_disposition_button.clicked.connect(self.undo_last_disposition)
        second.addWidget(self.undo_disposition_button)
        second.addStretch(1)
        layout.addLayout(second)

        self.disposition_note_label = QLabel("")
        self.disposition_note_label.setObjectName("dispositionNoteLabel")
        self.disposition_note_label.setWordWrap(True)
        self.disposition_note_label.setTextFormat(Qt.TextFormat.RichText)
        self.disposition_note_label.setStyleSheet(f"color: {Color.TEXT_TERTIARY};")
        layout.addWidget(self.disposition_note_label)
        return box

    def _build_actions(self) -> QWidget:
        """The reconciliation decisions an operator can record."""
        box = QWidget()
        box.setObjectName("reconciliationActionBox")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)

        self.operator_label = QLabel("")
        self.operator_label.setObjectName("reconciliationOperatorLabel")
        self.operator_label.setWordWrap(True)
        layout.addWidget(self.operator_label)

        assign_row = QHBoxLayout()
        self.assign_edit = QLineEdit()
        self.assign_edit.setObjectName("assignCandidateEdit")
        self.assign_edit.setPlaceholderText("Candidate ID to attribute the script to...")
        assign_row.addWidget(self.assign_edit, stretch=1)
        self.assign_button = QPushButton("Confirm Script Assignment")
        self.assign_button.setObjectName("assignScriptButton")
        self.assign_button.setToolTip(
            "Attribute the selected script to this candidate without changing "
            "its Student ID - for a sheet whose roll number is right but belongs "
            "elsewhere. To fix a wrongly filled or misread roll number, correct "
            "the Student ID under Scan instead."
        )
        self.assign_button.clicked.connect(self.assign_selected_script)
        assign_row.addWidget(self.assign_button)
        layout.addLayout(assign_row)

        buttons = QHBoxLayout()
        # Kept for scripts set aside by an earlier build: Keep This Script and
        # Reject / Exclude replace setting aside, and this button is shown only
        # to bring such a script back.
        self.exclude_button = QPushButton("Bring Script Back")
        self.exclude_button.setObjectName("excludeScriptButton")
        self.exclude_button.setToolTip(
            "This script was set aside by an earlier version of OMRFlow. Bring "
            "it back into this candidate's count."
        )
        self.exclude_button.clicked.connect(self.toggle_selected_exclusion)
        buttons.addWidget(self.exclude_button)

        self.attendance_button = QPushButton("Override Attendance")
        self.attendance_button.setObjectName("overrideAttendanceButton")
        self.attendance_button.setToolTip(
            "Record that this candidate's real attendance differs from the "
            "imported list. The imported value is kept."
        )
        self.attendance_button.clicked.connect(self.toggle_attendance)
        buttons.addWidget(self.attendance_button)

        self.dismiss_button = QPushButton("Accept As-Is")
        self.dismiss_button.setObjectName("dismissEntryButton")
        self.dismiss_button.setToolTip(
            "Record that this has been investigated and nothing more can be done "
            "- for example, no scan was found. It stays visible but stops "
            "counting as outstanding work."
        )
        self.dismiss_button.clicked.connect(self.toggle_dismissed)
        buttons.addWidget(self.dismiss_button)

        self.expelled_button = QPushButton("Candidate was expelled")
        self.expelled_button.setObjectName("candidateExpelledButton")
        self.expelled_button.setToolTip(
            "Record that this candidate was expelled. Every script of theirs is "
            "cancelled (excluded for good - a sheet rejected for a rescan is "
            "taken back first), and the results show EXPELLED instead of ABS. "
            "You are asked to confirm."
        )
        self.expelled_button.clicked.connect(self.mark_candidate_expelled)
        buttons.addWidget(self.expelled_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        reason_row = QHBoxLayout()
        reason_row.addWidget(QLabel("Reason"))
        self.reason_combo = QComboBox()
        self.reason_combo.setObjectName("reconciliationReasonCombo")
        self.reason_combo.setAccessibleName("Reason for the decision")
        for reason in ReconciliationReason:
            self.reason_combo.addItem(reason.label, reason.value)
        reason_row.addWidget(self.reason_combo, stretch=1)
        self.reason_text = QLineEdit()
        self.reason_text.setObjectName("reconciliationReasonText")
        self.reason_text.setPlaceholderText("Optional note; required for 'Other'.")
        reason_row.addWidget(self.reason_text, stretch=1)
        layout.addLayout(reason_row)
        return box

    def _install_shortcuts(self) -> None:
        """Ctrl+F finds; Enter on the table inspects. Nothing the window uses."""
        find = QShortcut(QKeySequence.StandardKey.Find, self)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find.activated.connect(self.focus_search)
        # The same keys as the Resolve stage's next/previous unresolved.
        for keys, slot in (
            (QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Down), self.select_next_unresolved),
            (QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Up), self.select_previous_unresolved),
        ):
            shortcut = QShortcut(keys, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        # Enter is taken from the table's own key events rather than a
        # shortcut: a QTableWidget consumes Return itself, and a shortcut only
        # fires in an active window.
        self.table.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Enter on the table inspects; a resized work area keeps its divider."""
        if watched is self.work_splitter and event.type() == QEvent.Type.Resize:
            handled = super().eventFilter(watched, event)
            # Only a change of *width* re-divides: a height change (the status
            # line wrapping, say) must not reset a divider just dragged.
            if (
                isinstance(event, QResizeEvent)
                and event.size().width() != event.oldSize().width()
            ):
                handle = self.work_splitter.handleWidth()
                self._apply_split_ratio(max(event.size().width() - handle, 0))
            return handled
        if (
            watched is self.table
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self.inspect_primary()
            return True
        return super().eventFilter(watched, event)

    # ------------------------------------------------------------------
    # The work-area divider
    # ------------------------------------------------------------------
    def split_ratio(self) -> float | None:
        """The table's current share of the work area, or ``None`` before layout."""
        sizes = self.work_splitter.sizes()
        total = sum(sizes)
        return sizes[0] / total if total > 0 else None

    def set_split_ratio(self, ratio: float | None) -> None:
        """Adopt a remembered divider position; the default when there is none.

        Clamped to :data:`~omr_scanner.config.app_config.MIN_SPLIT_RATIO` -
        :data:`~omr_scanner.config.app_config.MAX_SPLIT_RATIO`, and applied once
        the page has a width, so a ratio saved on a wide monitor still leaves
        the detail pane its minimum on a narrow one.
        """
        self._split_ratio = (
            None if ratio is None else max(MIN_SPLIT_RATIO, min(MAX_SPLIT_RATIO, ratio))
        )
        self._apply_split_ratio()

    def _apply_split_ratio(self, total: int | None = None) -> None:
        """Divide the work area by the remembered ratio - the default if none."""
        width = total if total is not None else sum(self.work_splitter.sizes())
        if width <= 0:
            return
        ratio = self._split_ratio if self._split_ratio is not None else DEFAULT_SPLIT_RATIO
        right = max(width - int(width * ratio), self.detail_scroll.minimumWidth())
        self.work_splitter.setSizes([max(width - right, 0), right])

    def _on_splitter_moved(self, *_args: object) -> None:
        """Adopt the dragged position at once; persist it once it settles.

        Adopted immediately so that a resize before the save (which is
        debounced) re-divides by the operator's ratio, not the old one.
        """
        ratio = self.split_ratio()
        if ratio is not None:
            self._split_ratio = ratio
        self._split_timer.start()

    def _emit_split_ratio(self) -> None:
        ratio = self.split_ratio()
        if ratio is not None:
            self._split_ratio = ratio
            self.split_ratio_changed.emit(ratio)

    # ------------------------------------------------------------------
    # Next / previous unresolved
    # ------------------------------------------------------------------
    def select_next_unresolved(self) -> bool:
        """Select the next row in this view that still needs review."""
        return self._select_unresolved(step=1)

    def select_previous_unresolved(self) -> bool:
        """Select the previous row in this view that still needs review."""
        return self._select_unresolved(step=-1)

    def _select_unresolved(self, *, step: int) -> bool:
        """Move to the nearest row needing review, within the current filter.

        The same rules as the Resolve stage: only rows the current filter and
        search show are visited; a row whose exception has been dealt with
        (resolved, or accepted as-is) is passed over; at the end of the view
        the selection wraps and the page says so; with nothing left it stays
        put and says that.
        """
        total = len(self.state.entries)
        start = self.table.currentRow()
        for offset in range(1, total + 1):
            row = (start + step * offset) % total
            if self.state.entries[row].needs_attention:
                wrapped = (row <= start) if step > 0 else (row >= start)
                self.table.selectRow(row)
                self._note_navigation(
                    (
                        "Reached the end of this view - continued from the top."
                        if step > 0
                        else "Reached the top of this view - continued from the end."
                    )
                    if wrapped and start >= 0 and row != start
                    else ""
                )
                return True
        self._note_navigation("Nothing in this view still needs review.")
        return False

    def _note_navigation(self, text: str) -> None:
        self.navigation_note.setText(text)
        self.navigation_note.setVisible(bool(text))

    def focus_search(self) -> None:
        """Put the keyboard in the search box, selecting what is there."""
        self.search_box.setFocus()
        self.search_box.selectAll()

    # ------------------------------------------------------------------
    # Project lifecycle
    # ------------------------------------------------------------------
    def on_project_changed(self, session: ProjectSession | None) -> None:
        """Adopt an opened project, or clear everything when one closes."""
        self.state.session = session
        self.state.sets = ()
        self.state.selected_set_id = None
        self.state.roster = None
        self.state.batch_id = None
        self.state.entries = []
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.state.template = None
        self.state.scan_session_id = None
        if session is not None:
            self.state.batch_id = self._latest_batch()
            self.state.template = self._project_template(session)
        self.inspector.clear()
        self._refresh_inspector_context()
        self.refresh_sets()
        self.refresh_table()
        self._update_enabled()

    @staticmethod
    def _project_template(session: ProjectSession) -> OmrTemplate | None:
        """The project's own template, for re-reading a sheet on inspection."""
        try:
            path = resolve_active_template(session.project)
            return load_template(path) if path is not None else None
        except (OMRScannerError, OSError) as exc:  # pragma: no cover - defensive
            _LOGGER.info("Project template not available for inspection: %s", exc)
            return None

    def set_template(self, template: OmrTemplate | None) -> None:
        """Adopt the template the batch was read with (from the window)."""
        if template is not None:
            self.state.template = template
            self._refresh_inspector_context()

    def _refresh_inspector_context(self) -> None:
        self.inspector.set_context(
            self.database, self.state.batch_id, self.state.template, self.state.operator
        )
        batch_id = self.state.batch_id
        database = self.database
        scope = (
            scan_sessions.describe_downstream(database, batch_id)
            if database is not None and batch_id
            else ""
        )
        # A session of several batches is reconciled as one population (0.1.1
        # phase 4): name the session, not the batch its state is stored under.
        multi = (
            database is not None
            and batch_id is not None
            and len(session_population.population(database, batch_id).batch_ids) > 1
        )
        context = ""
        if database is not None and batch_id:
            # Which examination's session this is, and whether its results are
            # still provisional (0.1.1 revised phase 8).
            owner = report_store.session_scope(database, batch_id)
            if owner.scan_session_id is not None:
                state = "open - provisional" if owner.provisional else "closed"
                context = f" · scan session <b>{html.escape(owner.name)}</b> ({state})"
        self.batch_label.setText(
            (("Scan session" if multi else f"Batch: <b>{batch_id[:8]}</b>") + context)
            if batch_id
            else ""
        )
        self.batch_label.setToolTip(scope)

    # ------------------------------------------------------------------
    # Sets
    # ------------------------------------------------------------------
    def refresh_sets(self) -> tuple[SetAttendanceStatus, ...]:
        """Re-read every set's attendance state and rebuild the set table.

        The previously selected set is kept **by id**: a set may have been
        renamed, reordered or removed since, and a remembered row index would
        silently move the reconciliation below onto somebody else's
        candidates.
        """
        database = self.database
        wanted = self.state.selected_set_id
        self._roster_mode = (
            roster_mode.roster_mode(database)
            if database is not None
            else roster_mode.RosterMode.PER_SET
        )
        # A common list, or no list at all, is the project's one unscoped
        # list: the per-set table does not apply.
        self.state.sets = (
            set_attendance.attendance_overview(database)
            if database is not None and self._roster_mode is roster_mode.RosterMode.PER_SET
            else ()
        )
        self._rebuild_set_table()

        if self.state.has_sets:
            chosen = wanted if self.state.status_for(wanted) is not None else None
            if chosen is None:
                chosen = self.state.sets[0].exam_set.set_id
            self.select_set(chosen)
        else:
            self.state.selected_set_id = None
            self._adopt_selected_roster()

        self._refresh_unassigned_banner()
        return self.state.sets

    def _rebuild_set_table(self) -> None:
        """Fill the set table from :attr:`AttendancePageState.sets`."""
        session = self.state.session
        self.exam_label.setText(
            f"Exam: <b>{html.escape(session.exam_name)}</b>" if session is not None else ""
        )
        mode = getattr(self, "_roster_mode", roster_mode.RosterMode.PER_SET)
        self.no_sets_label.setText(
            {
                roster_mode.RosterMode.COMMON: COMMON_LIST_TEXT,
                roster_mode.RosterMode.NONE: ROSTER_IGNORED_TEXT,
            }.get(mode, NO_SETS_TEXT)
        )
        self.no_sets_label.setVisible(session is not None and not self.state.has_sets)
        self.set_table.setVisible(self.state.has_sets)

        self.set_table.blockSignals(True)
        self.set_table.setRowCount(len(self.state.sets))
        for row, status in enumerate(self.state.sets):
            roster = status.roster
            values = (
                status.exam_set.display_label,
                status.exam_set.description,
                status.attendance_file or NO_ATTENDANCE_CELL,
                str(status.candidate_count) if status.has_attendance else "",
                str(roster.expected_present) if roster is not None else "",
                str(roster.expected_absent) if roster is not None else "",
                status.describe(),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, status.exam_set.set_id)
                    item.setToolTip(f"Internal id: {status.exam_set.set_id}")
                if column == 2:
                    if not status.has_attendance:
                        item.setToolTip(
                            "This set has no attendance file. Choose one for it - "
                            "another set's file is never used in its place."
                        )
                    elif roster is not None:
                        # The name is what fits; the path is what tells two
                        # files of the same name apart.
                        item.setToolTip(roster.source_path or roster.source_name)
                if column == SET_STATUS_COLUMN:
                    item.setToolTip(self._template_sentence(status, rich=False))
                self.set_table.setItem(row, column, item)
        self.set_table.blockSignals(False)
        self._fit_set_table()

    def _fit_set_table(self) -> None:
        """Size the set table to its rows, up to a few, then let it scroll."""
        rows = max(1, min(self.set_table.rowCount(), SET_TABLE_VISIBLE_ROWS))
        px = current_scale().px
        header = self.set_table.horizontalHeader().sizeHint().height() or px(24)
        row_height = self.set_table.verticalHeader().defaultSectionSize()
        frame = self.set_table.frameWidth() * 2
        self.set_table.setFixedHeight(header + rows * row_height + frame + px(2))

    def apply_ui_scale(self, _scale: UiScale) -> None:
        """Re-fit the tables and lists whose heights are measured from their rows."""
        self._fit_set_table()
        for widget in (self.scripts_list, self.leads_list):
            _fit_list(widget)

    @staticmethod
    def _template_sentence(status: SetAttendanceStatus, *, rich: bool) -> str:
        """Say which workbook the set's result will be built on, and why."""
        if status.association is not None:
            name = status.template_file
            origin = (
                "the attendance file"
                if status.association.source_kind == set_attendance.SOURCE_KIND_ATTENDANCE
                else "chosen on the Reports stage"
            )
            shown = f"<b>{html.escape(name)}</b>" if rich else name
            return f"Result template: {shown} ({origin})."
        if status.template_blocker:
            return status.template_blocker
        return ""

    def selected_set(self) -> ExamSet | None:
        """The set whose attendance the page is showing, or ``None``."""
        status = self.state.status_for(self.state.selected_set_id)
        return status.exam_set if status is not None else None

    def selected_set_status(self) -> SetAttendanceStatus | None:
        """The selected set's attendance state, or ``None``."""
        return self.state.status_for(self.state.selected_set_id)

    def select_set(self, set_id: str) -> bool:
        """Show one set's attendance and reconciliation. No dialog."""
        for row, status in enumerate(self.state.sets):
            if status.exam_set.set_id == set_id:
                changed = set_id != self.state.selected_set_id
                self.state.selected_set_id = set_id
                # Re-adopted unconditionally: importing a file for the set
                # already selected changes that set's roster without changing
                # which set is selected.
                self._adopt_selected_roster()
                if changed:
                    self.state.all_entries = None
                    self.state.scope = None
                    self.state.outside = None
                    self.inspector.clear()
                self.set_table.blockSignals(True)
                self.set_table.selectRow(row)
                self.set_table.blockSignals(False)
                return True
        return False

    def _on_set_selection_changed(self) -> None:
        """Adopt whichever set the operator clicked."""
        row = self.set_table.currentRow()
        if not 0 <= row < len(self.state.sets):
            return
        set_id = self.state.sets[row].exam_set.set_id
        if set_id == self.state.selected_set_id:
            return
        self.state.selected_set_id = set_id
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.inspector.clear()
        self._adopt_selected_roster()
        self.refresh_table()
        self._update_enabled()

    def _adopt_selected_roster(self) -> None:
        """Point the page at the selected set's candidate list, and only that."""
        status = self.state.status_for(self.state.selected_set_id)
        if status is not None:
            self.state.roster = status.roster
        else:
            database = self.database
            self.state.roster = (
                reconciliation_store.active_roster(database, None)
                if database is not None and not self._roster_ignored()
                else None
            )
        self._refresh_roster_label()

    def _refresh_unassigned_banner(self) -> None:
        """Offer a pre-Part-2 list for explicit assignment, never silently."""
        database = self.database
        pending = (
            reconciliation_store.unassigned_rosters(database)
            if database is not None and self.state.has_sets
            else ()
        )
        show = bool(pending)
        self.unassigned_label.setVisible(show)
        self.assign_existing_button.setVisible(show)

    def assign_existing_roster(self) -> bool:
        """Attach the project's unscoped candidate list to the selected set."""
        database = self.database
        exam_set = self.selected_set()
        if database is None or exam_set is None:
            return False
        pending = reconciliation_store.unassigned_rosters(database)
        if not pending:
            return False
        try:
            reconciliation_store.assign_roster_to_set(
                database, pending[0].roster_id, exam_set.set_id
            )
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Candidate list not assigned", exc.user_message or str(exc)
            )
            return False
        self.refresh_sets()
        self.refresh_table()
        self._update_enabled()
        self.roster_imported.emit(pending[0].roster_id)
        return True

    @property
    def database(self) -> ProjectDatabase | None:
        """The open project's database, or ``None``."""
        return self.state.session.database if self.state.session is not None else None

    def set_operator(self, name: str) -> None:
        """Adopt the configured reviewer name; the same person reconciles."""
        self.state.operator = name.strip()
        self._refresh_operator_label()
        self._refresh_inspector_context()

    def _latest_batch(self) -> str | None:
        """Select the active scan session and return its downstream store.

        The session is the selection (0.1.1 phase 4):
        :func:`omr_scanner.services.scan_sessions.downstream_session_id` -
        never "the most recently updated batch", which a retry or a project
        reopen could change silently. The store is resolved from the session.
        """
        database = self.database
        if database is None:
            return None
        self.state.scan_session_id = scan_sessions.downstream_session_id(database)
        return self._store_of(self.state.scan_session_id)

    def _store_of(self, scan_session_id: str | None) -> str | None:
        database = self.database
        if database is None or scan_session_id is None:
            return None
        try:
            return session_scope.store(database, scan_session_id)
        except session_scope.SessionScopeError:
            return None

    def _scope_id(self) -> str | None:
        """The selected session id (derived from the store for a direct caller)."""
        database = self.database
        if self.state.scan_session_id is not None:
            return self.state.scan_session_id
        if database is not None and self.state.batch_id is not None:
            return session_scope.session_of(database, self.state.batch_id)
        return None

    def set_session(self, scan_session_id: str | None) -> None:
        """Reconcile one scan session (the authoritative selection)."""
        self.state.scan_session_id = scan_session_id
        self._adopt_store(self._store_of(scan_session_id))

    def set_batch(self, batch_id: str) -> None:
        """Compatibility: reconcile the scan session ``batch_id`` belongs to."""
        database = self.database
        if database is None:
            self._adopt_store(batch_id)
            return
        self.state.scan_session_id = session_scope.session_of(database, batch_id)
        self._adopt_store(self._store_of(self.state.scan_session_id) or batch_id)

    def _adopt_store(self, batch_id: str | None) -> None:
        self.state.batch_id = batch_id
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.inspector.clear()
        self._refresh_inspector_context()
        self.refresh_table()
        self._update_enabled()

    # ------------------------------------------------------------------
    # Exporting the view
    # ------------------------------------------------------------------
    def view_rows(self) -> list[tuple[str, ...]]:
        """The cells of every row shown, in the order shown."""
        if self._disposition_view() is not None:
            return [self._disposition_values(case) for case in self.state.dispositions]
        return [self._entry_values(entry) for entry in self.state.entries]

    def _default_export_name(self) -> str:
        """``Attendance - <set> - <filter>``, safe as a file name."""
        parts = ["Attendance"]
        exam_set = self.selected_set()
        if exam_set is not None:
            parts.append(exam_set.display_label)
        parts.append(self.status_filter.currentText())
        name = " - ".join(part for part in parts if part)
        return "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in name)

    def prompt_export_view(self) -> None:
        """Ask where to save the rows shown, then write them."""
        session = self.state.session
        folder = (
            session.project.layout.exports_dir if session is not None else Path.home()
        )
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Attendance View",
            str(Path(folder) / f"{self._default_export_name()}.xlsx"),
            "Excel Workbook (*.xlsx);;CSV (*.csv)",
        )
        if not chosen:
            return
        path = Path(chosen)
        if not path.suffix:
            path = path.with_suffix(".csv" if "csv" in selected_filter.lower() else ".xlsx")
        self.export_view_to(path)

    def export_view_to(self, path: Path) -> Path | None:
        """Write the rows shown to ``path`` (.csv or .xlsx)."""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            written = table_export.export_table(
                path, TABLE_COLUMNS, self.view_rows(), sheet_title="Attendance"
            )
        except (OMRScannerError, OSError) as exc:
            message = getattr(exc, "user_message", "") or str(exc)
            QMessageBox.warning(self, "Export failed", message)
            return None
        self.table_count_label.setText(
            f"{len(self.view_rows())} row(s) exported to "
            f"<b>{html.escape(written.name)}</b>."
        )
        return written

    # ------------------------------------------------------------------
    # Sample template
    # ------------------------------------------------------------------
    def prompt_save_sample(self) -> None:
        """Ask where to put the sample candidate list, then write it."""
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save Sample Candidate List",
            str(Path.home() / SAMPLE_FILENAME),
            "Excel Workbook (*.xlsx)",
        )
        if not chosen:
            return
        self.save_sample_to(Path(chosen))

    def save_sample_to(self, destination: Path) -> bool:
        """Write the packaged sample to ``destination``."""
        if destination.exists():
            answer = QMessageBox.question(
                self,
                "Replace file?",
                f"'{destination.name}' already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            save_sample_template(destination, overwrite=True)
        except CandidateImportError as exc:
            QMessageBox.warning(
                self, "Sample not saved", exc.user_message or str(exc)
            )
            return False
        QMessageBox.information(
            self,
            "Sample saved",
            f"The sample candidate list was saved as '{destination.name}'.\n\n"
            "It shows the columns OMRFlow understands. Your own list does not "
            "have to match it - you map the columns when you import.",
        )
        return True

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------
    def prompt_import(self) -> None:
        """Ask for a candidate list for the selected set, then map its columns."""
        exam_set = self.selected_set()
        title = (
            f"Choose Attendance File for {exam_set.display_label}"
            if exam_set is not None
            else "Import Candidate List"
        )
        roster = self.state.roster
        start = str(Path(roster.source_path).parent) if roster and roster.source_path else ""
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            title,
            start,
            "Candidate lists (*.csv *.xlsx);;CSV (*.csv);;Excel Workbook (*.xlsx)",
        )
        if not chosen:
            return
        self.import_from(Path(chosen))

    def import_from(self, path: Path) -> bool:
        """Open the mapping dialog for ``path`` and import what it confirms.

        The file is imported **for the selected set**, or for the project as a
        whole when no sets are defined.
        """
        if not self._confirm_replacement():
            return False
        dialog = RosterImportDialog(path, self)
        if dialog.exec() != RosterImportDialog.DialogCode.Accepted:
            return False
        validation = dialog.validation
        if validation is None:
            return False
        stored = self.commit_roster(validation, source_path=path)
        if stored and self.last_template_blocker:
            QMessageBox.information(
                self, "Result template not set", self.last_template_blocker
            )
        return stored

    def _confirm_replacement(self) -> bool:
        """Warn before a second roster supersedes the selected set's."""
        if self.state.roster is None:
            return True
        exam_set = self.selected_set()
        whose = (
            f"{exam_set.display_label} already uses"
            if exam_set is not None
            else "This project already uses"
        )
        scope = "this set's active one" if exam_set is not None else "the active one"
        answer = QMessageBox.question(
            self,
            "Replace the candidate list?",
            f"{whose} '{self.state.roster.source_name}' "
            f"({self.state.roster.candidate_count} candidates).\n\n"
            f"Importing another list makes it {scope} and reconciliation "
            "is recomputed against it. The existing list and every decision "
            "already recorded are kept, not merged or deleted."
            + ("\n\nNo other set is affected." if exam_set is not None else "")
            + "\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def commit_roster(self, validation: object, source_path: Path | None = None) -> bool:
        """Store a validated roster for the selected set and reconcile.

        Args:
            validation: The confirmed
                :class:`~omr_scanner.services.candidate_import.RosterValidation`.
            source_path: The file it was read from - recorded in full, and what
                lets an ``.xlsx`` also become the set's result template.

        Returns:
            Whether it was stored.
        """
        database = self.database
        if database is None:
            return False
        exam_set = self.selected_set()
        if self._roster_ignored():
            return False
        try:
            if (
                exam_set is None
                and source_path is not None
                and roster_mode.is_common(database)
            ):
                assignment = set_attendance.assign_common_attendance(
                    database,
                    source_path,
                    validation,  # type: ignore[arg-type]
                    imported_by=self.state.operator,
                )
                roster_id = assignment.roster_id
                blocker = assignment.template_blocker
            elif exam_set is not None and source_path is not None:
                assignment = set_attendance.assign_attendance_workbook(
                    database,
                    exam_set.set_id,
                    source_path,
                    validation,  # type: ignore[arg-type]
                    imported_by=self.state.operator,
                )
                roster_id = assignment.roster_id
                blocker = assignment.template_blocker
            else:
                roster_id = reconciliation_store.import_roster(
                    database,
                    validation,  # type: ignore[arg-type]
                    imported_by=self.state.operator,
                    set_id=exam_set.set_id if exam_set is not None else None,
                    source_path=source_path,
                )
                blocker = ""
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Candidate list not imported", exc.user_message or str(exc)
            )
            return False

        # A new list is a new reconciliation: nothing from the previous one may
        # stand in for it, on screen or in the leads.
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.state.entries = []
        self.inspector.clear()
        self.refresh_sets()
        if exam_set is not None:
            self.select_set(exam_set.set_id)
        # The reconciliation started below re-reads how the batch divides
        # around this set (off the GUI thread); reading it here as well cost
        # most of a second per import on a large cohort, for a sentence
        # replaced moments later.
        self._defer_scope = True
        try:
            self.refresh_table()
        finally:
            self._defer_scope = False
        self._update_enabled()
        # Recorded, not shown in a modal here (`import_from` shows it). It is
        # shown on its own line - never in place of the file's name, which is
        # what hid a successful replacement behind a template message.
        self.last_template_blocker = blocker
        self.roster_imported.emit(roster_id)
        self.reconcile()
        return True

    # ------------------------------------------------------------------
    # Reconciliation
    # ------------------------------------------------------------------
    def reconcile(self) -> bool:
        """Match the current batch against the active roster, off the GUI thread."""
        database = self.database
        roster = self.state.roster
        if database is None or roster is None or self._roster_ignored():
            return False
        if self.state.batch_id is None:
            self.state.batch_id = self._latest_batch()
            self._refresh_inspector_context()
        if self.state.batch_id is None:
            self.summary_label.setText(
                "No batch has been processed in this project yet. Run a batch "
                "on the <b>Scan</b> stage, then reconcile."
            )
            return False

        self.reconcile_button.setEnabled(False)
        if self._worker is not None and self._worker.isRunning():
            self._worker.ready.disconnect()
        worker = ReconcileWorker(database, roster.roster_id, self.state.batch_id, self)
        worker.ready.connect(self._on_reconciled)
        self._worker = worker
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()
        return True

    def _on_reconciled(self, result: ReconcileResult) -> None:
        """Adopt a finished reconciliation. Runs on the GUI thread."""
        self.reconcile_button.setEnabled(True)
        if not result.ok:
            self._after_correction = None
            QMessageBox.warning(self, "Reconciliation failed", result.error)
            return
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        roster = self.state.roster
        if (
            result.scope is not None
            and roster is not None
            and result.roster_id == roster.roster_id
            and result.batch_id == self.state.batch_id
        ):
            # Read on the worker thread: it reads the whole session.
            self.state.scope = result.scope  # type: ignore[assignment]
        pending = self._after_correction
        self._after_correction = None
        if pending is None:
            self.refresh_table()
        else:
            self._settle_after_correction(*pending)
        self.reconciled.emit()

    def _settle_after_correction(self, candidate_id: str, row: int, scan_id: int) -> None:
        """Rebuild the table after a correction without losing the operator's place.

        The entry stays selected if it is still shown. If the correction
        settled it - the exception has gone, which is the point - the row that
        took its place is selected instead: the next exception, not the top of
        the table. The script being inspected stays on screen either way.
        """
        self.refresh_table(keep=candidate_id, fallback_row=row, keep_inspector=True)
        home = next(
            (
                entry
                for entry in self._entries_for_leads()
                if any(view.script.scan_id == scan_id for view in entry.scripts)
            ),
            None,
        )
        if home is not None:
            # Say where the script went: the row it came from has often just
            # left the filter, and "nothing matches" alone would read as loss.
            self.table_count_label.setText(
                f"{self.table_count_label.text()}<br>"
                f"<span style='color:{Color.STATUS_READY};'>The corrected script is "
                f"now filed under <b>{html.escape(home.candidate_id or '(not read)')}"
                f"</b> ({home.status.label}).</span>"
            )

    def _refresh_summary(self) -> None:
        """Show the counts from the last reconciliation, as chips and one line."""
        database = self.database
        roster = self.state.roster
        scope_id = self._scope_id()
        counts = (
            session_scope.stored_counts(database, roster.roster_id, scope_id)
            if database is not None and roster is not None and scope_id is not None
            else None
        )
        scope = self._script_scope()
        values = {
            "matched": counts.matched if counts else None,
            "missing": counts.present_without_script if counts else None,
            "absent": counts.absent_with_script if counts else None,
            "unrecognised": (
                counts.unknown_id + counts.unresolved_candidate_id if counts else None
            ),
            "duplicate": counts.duplicate_script if counts else None,
            # Sheets, not entries: a rejected sheet is in no entry at all.
            # Excluded and awaiting a rescan: both are listed under the chip.
            "rejected": scope.excluded + scope.rescan_required if counts and scope else None,
            "expelled": len(self._expelled) if counts else None,
            "deferred": scope.deferred if counts and scope else None,
        }
        for key, chip in self._chips.items():
            name = chip.text().rsplit("  ", 1)[0]
            value = values[key]
            chip.setText(f"{name}  {value if value is not None else '-'}")
            chip.setEnabled(value is not None)
            _paint_chip(chip, key, value or 0)
        self._sync_chips()

        if counts is None:
            if roster is None:
                self.summary_label.setText("")
            elif self.state.batch_id is None:
                self.summary_label.setText(
                    "No batch has been processed yet. Run a batch on the <b>Scan</b> "
                    "stage, then reconcile."
                )
            else:
                self.summary_label.setText(
                    "Attendance loaded. Click <b>Reconcile</b> to compare attendance "
                    "against scanned scripts."
                )
            return

        deferred = scope.deferred if scope is not None else 0
        if counts.is_clear and deferred:
            # Every exception has a disposition, so the operator may move on -
            # but a deferred sheet is not a reviewed one, and must not read so.
            verdict = (
                f"<span style='color:{Color.STATUS_BUSY};'><b>No attendance "
                f"exceptions need review, but {deferred} sheet(s) are deferred "
                "and will not be included in scoring or results.</b></span>"
            )
        elif counts.is_clear:
            verdict = (
                f"<span style='color:{Color.STATUS_READY};'><b>Reconciliation "
                "complete. No attendance exceptions need review.</b></span>"
            )
        else:
            verdict = (
                f"<span style='color:{Color.STATUS_ERROR};'><b>{counts.outstanding} "
                "attendance exception(s) still need review.</b></span>"
            )
            if deferred:
                verdict += (
                    f" <span style='color:{Color.STATUS_BUSY};'><b>{deferred} "
                    "sheet(s) are deferred and will not be included in scoring or "
                    "results.</b></span>"
                )
        self.summary_label.setText(
            f"{verdict}<br><span style='color:{Color.TEXT_TERTIARY};'>"
            f"Registered <b>{counts.registered}</b> · "
            f"Expected present <b>{counts.expected_present}</b> · "
            f"Marked absent <b>{counts.expected_absent}</b> · "
            f"Scripts <b>{counts.scripts}</b>"
            + (f" ({counts.scripts_excluded} set aside)" if counts.scripts_excluded else "")
            + f" · Absent confirmed <b>{counts.absent_confirmed}</b>"
            f" · Resolved <b>{counts.resolved}</b>"
            f" · Accepted as-is <b>{counts.dismissed}</b>"
            + (
                f" · Rejected / excluded <b>{scope.excluded}</b>"
                f" · Deferred <b>{scope.deferred}</b>"
                if scope is not None and (scope.excluded or scope.deferred)
                else ""
            )
            + "</span>"
            + self._scope_sentence()
        )
        self._refresh_roster_label(counts.outstanding)

    def _script_scope(self) -> reconciliation_store.SetScriptScope | None:
        """How the batch divides around the selected set, read once per change."""
        database = self.database
        roster = self.state.roster
        if database is None or roster is None or self.state.batch_id is None:
            return None
        if self.state.scope is None and self._defer_scope:
            return None
        if self.state.scope is None:
            self.state.scope = reconciliation_store.script_scope(
                database, roster.roster_id, self.state.batch_id
            )
        return self.state.scope

    def _scope_sentence(self) -> str:
        """Say which of the batch's scripts this set's reconciliation left out, and why.

        Nothing disappears silently: a script of another set is simply not
        this set's, and a script whose set code is not settled is named, with
        where to settle it.
        """
        scope = self._script_scope()
        if scope is None or not scope.set_code:
            return ""
        parts = [f"This set reconciles <b>{scope.in_set}</b> script(s) of the batch"]
        if scope.other_set_total:
            others = ", ".join(
                f"set {html.escape(code)}: {count}" for code, count in scope.other_sets.items()
            )
            parts.append(f"{scope.other_set_total} belong to other sets ({others})")
        if scope.needs_attention:
            waiting = []
            if scope.unresolved:
                waiting.append(f"{scope.unresolved} with a set code not yet resolved")
            if scope.undefined:
                waiting.append(f"{scope.undefined} whose set code is not a defined set")
            parts.append(
                f"<span style='color:{Color.STATUS_BUSY};'><b>"
                + " and ".join(waiting)
                + "</b> - settle them on the <b>Resolve</b> stage</span>"
            )
        if scope.rescan_required:
            parts.append(
                f"<span style='color:{Color.DESTRUCTIVE};'><b>{scope.rescan_required} "
                "rejected - rescan required</b> (not counted; see Resolve &gt; "
                "Rejected / Rescan)</span>"
            )
        if scope.superseded:
            parts.append(f"{scope.superseded} superseded by a confirmed rescan (not counted)")
        if scope.excluded:
            parts.append(f"{scope.excluded} rejected / excluded (not counted)")
        if scope.deferred:
            parts.append(
                f"<span style='color:{Color.STATUS_BUSY};'><b>{scope.deferred} "
                "deferred</b> (not counted or scored while deferred)</span>"
            )
        return f"<br><span style='color:{Color.TEXT_TERTIARY};'>{' · '.join(parts)}.</span>"

    # ------------------------------------------------------------------
    # Filters
    # ------------------------------------------------------------------
    def filter_by_chip(self, key: str) -> None:
        """Show only one category - or, clicked again, every exception."""
        wanted = _CHIP_FILTERS[key]
        target = wanted if self.status_filter.currentText() != wanted else EXCEPTIONS_ONLY
        self.status_filter.setCurrentIndex(self.status_filter.findText(target))

    def _sync_chips(self) -> None:
        """Check the chip whose category the table is showing, if any."""
        current = self.status_filter.currentText()
        for key, chip in self._chips.items():
            chip.blockSignals(True)
            chip.setChecked(_CHIP_FILTERS[key] == current)
            chip.blockSignals(False)

    def _on_filter_changed(self) -> None:
        self._sync_chips()
        self.refresh_table()

    def _disposition_view(self) -> LifecycleState | None:
        """The disposition a sheet view lists, or ``None`` for the entry table."""
        return _DISPOSITION_VIEWS.get(self.status_filter.currentText())

    def _current_filter(self) -> reconciliation_store.EntryFilter:
        """Build a filter from the three controls."""
        label, statuses = _STATUS_FILTERS[max(0, self.status_filter.currentIndex())]
        _, resolutions = _RESOLUTION_FILTERS[
            max(0, self.resolution_filter.currentIndex())
        ]
        return reconciliation_store.EntryFilter(
            statuses=statuses,
            resolutions=resolutions,
            exceptions_only=label == EXCEPTIONS_ONLY,
            search=self.search_box.text(),
        )

    # ------------------------------------------------------------------
    # The table
    # ------------------------------------------------------------------
    def _empty_table_message(self) -> str:
        """Why the candidate table is empty, and the obvious next step."""
        if self.database is None:
            return "Open a project to see its candidates."
        if self.state.roster is None:
            return (
                "No candidate list yet. Choose it with <b>Choose / Replace "
                "Attendance File...</b> above."
            )
        searched = self.search_box.text().strip()
        if searched:
            return (
                f"No candidate matches \u201c{html.escape(searched)}\u201d in this view. "
                "<a href='clear-search'>Clear the search</a>"
            )
        view = self.status_filter.currentText()
        narrowed = self.resolution_filter.currentIndex() > 0
        if view == EXCEPTIONS_ONLY and not narrowed:
            return (
                "<b>No exceptions.</b><br>Every candidate is accounted for. "
                "<a href='show-all'>Show all candidates</a>"
            )
        return (
            f"Nothing in <b>{html.escape(view)}</b>"
            + (f" that is <b>{html.escape(self.resolution_filter.currentText())}</b>"
               if narrowed else "")
            + ". <a href='show-all'>Show all candidates</a>"
        )

    def _on_empty_state_link(self, href: str) -> None:
        """Do what an empty-table link offers."""
        if href == "clear-search":
            self.search_box.clear()
            self.refresh_table()
        elif href == "show-all":
            self.resolution_filter.setCurrentIndex(0)
            self.status_filter.setCurrentIndex(0)

    def refresh_table(
        self,
        *_args: object,
        keep: str | None = None,
        fallback_row: int | None = None,
        keep_inspector: bool = False,
        advance: bool = False,
    ) -> None:
        """Re-read the reconciliation from the database and rebuild the table.

        Args:
            keep: The candidate to re-select; the current selection by default.
            fallback_row: The row to select when ``keep`` is no longer shown -
                so settling an exception moves to the next one, not the top.
            keep_inspector: Leave the script inspector showing what it shows.
            advance: Use ``fallback_row`` even without ``keep_inspector`` -
                after a disposition, which usually settles the row it was
                made from.
        """
        database = self.database
        roster = self.state.roster
        selected = self._selected_entry()
        wanted = keep if keep is not None else (selected.candidate_id if selected else None)
        row = fallback_row if fallback_row is not None else self.table.currentRow()

        # Before any early return: the Expelled chip counts it in every view.
        self._expelled = (
            scan_lifecycle.expelled_candidates(database, self.state.batch_id)
            if database is not None and self.state.batch_id is not None
            else frozenset()
        )
        view = self._disposition_view()
        self.state.dispositions = []
        if database is None or roster is None or self.state.batch_id is None:
            self.state.entries = []
        elif view is not None:
            self.state.entries = []
            self.state.dispositions = self._read_dispositions(view)
            self._rebuild_disposition_table()
            self._restore_disposition(keep if keep is not None else None, row)
            self._refresh_summary()
            return
        else:
            self.state.entries = list(
                session_scope.entries(
                    database,
                    roster.roster_id,
                    self._scope_id() or "",
                    filters=self._current_filter(),
                )
            )
            if self.status_filter.currentText() == CHANGED_BY_OPERATOR:
                self.state.entries = self._changed_by_operator(self.state.entries)
        if self.status_filter.currentText() == EXPELLED_CANDIDATES:
            self.state.entries = [
                entry for entry in self.state.entries if entry.candidate_id in self._expelled
            ]
        self._rebuild_table()
        self._restore_selection(
            wanted, row if keep_inspector or advance else None, keep_inspector
        )
        self._refresh_summary()

    def _search_now(self) -> None:
        """Enter in the search box: search at once."""
        self._search_timer.stop()
        self.refresh_table()

    def _changed_by_operator(
        self, entries: list[ReconciliationEntry]
    ) -> list[ReconciliationEntry]:
        """The entries with a script an operator corrected or assigned."""
        database = self.database
        set_corrected: set[int] = set()
        if database is not None and self.state.batch_id is not None:
            set_corrected = {
                scan_id
                for scan_id, value in review_store.effective_set_codes(
                    database, self.state.batch_id
                ).items()
                if value.was_corrected
            }
        return [
            entry
            for entry in entries
            if any(
                view.script.corrected_by_human
                or view.assignment.value == "human"
                or view.script.scan_id in set_corrected
                for view in entry.scripts
            )
        ]

    def _read_dispositions(self, state: LifecycleState) -> list[RescanCase]:
        """This set's excluded or deferred sheets, searched like the table."""
        database = self.database
        if database is None or self.state.batch_id is None:
            return []
        scope = self._script_scope()
        set_code = scope.set_code if scope is not None else ""
        text = self.search_box.text().strip().casefold()
        found = []
        # Sheets awaiting a rescan are listed with the rejected ones: a
        # rescan rejection chosen by mistake is put right from here too.
        states = (
            (state, LifecycleState.REJECTED_PENDING_RESCAN)
            if state is LifecycleState.EXCLUDED
            else (state,)
        )
        for case in scan_lifecycle.list_dispositions(
            database, self.state.batch_id, states=states
        ):
            if set_code and case.set_code and not same_set(case.set_code, set_code):
                continue  # another set's sheet
            haystack = " ".join(
                (case.source_name, case.identity, case.recognised_candidate_id)
            ).casefold()
            if text and text not in haystack:
                continue
            found.append(case)
        return found

    def _on_sort_changed(self, _column: int, _order: Qt.SortOrder) -> None:
        """Re-order the rows shown, keeping the selected one selected."""
        if self._disposition_view() is not None:
            selected_case = self._selected_disposition()
            self._rebuild_disposition_table()
            self._restore_disposition(
                f"#scan:{selected_case.scan_id}" if selected_case else None, 0
            )
            return
        selected = self._selected_entry()
        self._rebuild_table()
        if selected is None:
            return
        for row, entry in enumerate(self.state.entries):
            if entry is selected:
                self.table.blockSignals(True)
                self.table.selectRow(row)
                self.table.blockSignals(False)
                break

    def _sort_rows[T](self, rows: list[T], values: Callable[[T], tuple[str, ...]]) -> None:
        """Order ``rows`` in place by the heading the operator chose, if any."""
        header = self.table.horizontalHeader()
        column = header.sortIndicatorSection()
        if not 0 <= column < len(TABLE_COLUMNS):
            return
        rows.sort(
            key=lambda item: _natural_key(values(item)[column]),
            reverse=header.sortIndicatorOrder() is Qt.SortOrder.DescendingOrder,
        )

    def _room_for(self, candidate_id: str) -> str:
        """The room the candidate list gives ``candidate_id``, if any."""
        for entry in self.state.all_entries or ():
            if entry.candidate_id == candidate_id and entry.candidate is not None:
                return entry.candidate.room
        return ""

    def _disposition_values(self, case: RescanCase) -> tuple[str, ...]:
        """One rejected / excluded or deferred sheet's cells."""
        when = f"{case.rejected_at:%Y-%m-%d %H:%M}" if case.rejected_at else ""
        return (
            f"{case.state.marker} {case.state.label}",
            case.identity or "(not read)",
            "",
            self._room_for(case.identity) if case.identity else "",
            "",
            case.source_name or f"scan {case.scan_id}",
            case.recognised_candidate_id or "(not read)",
            case.reason_label or "Decision postponed",
            f"{case.rejected_by} {when}".strip(),
        )

    def _rebuild_disposition_table(self) -> None:
        """Fill the table with rejected / excluded or deferred sheets."""
        self._sort_rows(self.state.dispositions, self._disposition_values)
        with self._bulk_fill():
            self._fill_disposition_rows()
        kind = self._disposition_view()
        noun = "deferred" if kind is LifecycleState.DEFERRED else "rejected / excluded"
        self.table_count_label.setText(
            f"{len(self.state.dispositions)} {noun} sheet(s) shown · nothing here "
            "counts towards any result; Restore returns a sheet to active review"
            if self.state.dispositions
            else f"No {noun} sheets in this set."
        )

    def _fill_disposition_rows(self) -> None:
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self.state.dispositions))
        for row, case in enumerate(self.state.dispositions):
            values = self._disposition_values(case)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == STATUS_COLUMN:
                    item.setToolTip(STATE_EXPLANATIONS.get(case.state, ""))
                    item.setForeground(
                        QColor(
                            Color.STATUS_BUSY
                            if case.state is LifecycleState.DEFERRED
                            else Color.TEXT_TERTIARY
                        )
                    )
                if column == ISSUE_COLUMN:
                    item.setToolTip(value)
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)

    def _restore_disposition(self, scan_key: str | None, fallback_row: int) -> None:
        """Re-select a sheet row by scan id, else by position."""
        target = -1
        if scan_key is not None and scan_key.startswith("#scan:"):
            wanted = int(scan_key.split(":", 1)[1])
            target = next(
                (
                    row
                    for row, case in enumerate(self.state.dispositions)
                    if case.scan_id == wanted
                ),
                -1,
            )
        if target < 0 and self.state.dispositions:
            target = min(max(fallback_row, 0), len(self.state.dispositions) - 1)
        if target >= 0:
            self.table.blockSignals(True)
            self.table.selectRow(target)
            self.table.blockSignals(False)
            self._show_disposition(self.state.dispositions[target])
            return
        self._show_entry(None)

    def _selected_disposition(self) -> RescanCase | None:
        """The sheet row a disposition view has selected, if any."""
        row = self.table.currentRow()
        if self._disposition_view() is not None and 0 <= row < len(self.state.dispositions):
            return self.state.dispositions[row]
        return None

    def _is_expelled(self, entry: ReconciliationEntry) -> bool:
        """Whether this row's candidate was expelled (their script cancelled)."""
        return bool(entry.candidate_id) and entry.candidate_id in self._expelled

    def _entry_values(self, entry: ReconciliationEntry) -> tuple[str, ...]:
        """One reconciliation row's cells, in :data:`TABLE_COLUMNS` order."""
        if self._is_expelled(entry) and entry.script_count == 0:
            return (
                EXPELLED_STATUS,
                entry.candidate_id,
                entry.display_name,
                entry.candidate.room if entry.candidate is not None else "",
                self._attendance_text(entry),
                self._script_text(entry),
                self._recognised_text(entry),
                "Candidate expelled; script cancelled",
                "",
            )
        return (
            self._status_text(entry),
            entry.candidate_id or "(not read)",
            entry.display_name,
            entry.candidate.room if entry.candidate is not None else "",
            self._attendance_text(entry),
            self._script_text(entry),
            self._recognised_text(entry),
            self._issue_text(entry),
            entry.resolution.label if entry.status.is_exception else "",
        )

    @contextmanager
    def _bulk_fill(self) -> Iterator[None]:
        """Fill the table without re-measuring every column on every cell.

        With *Resize to contents* on, each ``setItem`` re-measured its whole
        column, so filling thousands of rows took minutes - the page froze on
        a search matching most of a large cohort. Columns are sized once, at
        the end, from what is visible.
        """
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setUpdatesEnabled(False)
        try:
            yield
        finally:
            self.table.setUpdatesEnabled(True)
            header.setResizeContentsPrecision(RESIZE_PRECISION_ROWS)
            self.table.resizeColumnsToContents()
            header.setSectionResizeMode(ISSUE_COLUMN, QHeaderView.ResizeMode.Stretch)

    def _rebuild_table(self) -> None:
        """Fill the table from :attr:`AttendancePageState.entries`."""
        self._sort_rows(self.state.entries, self._entry_values)
        with self._bulk_fill():
            self._fill_entry_rows()
        outstanding = sum(
            1
            for entry in self.state.entries
            if entry.needs_attention
            and not (self._is_expelled(entry) and entry.script_count == 0)
        )
        self.table_count_label.setText(self._empty_or_count(outstanding))

    def _fill_entry_rows(self) -> None:
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self.state.entries))
        for row, entry in enumerate(self.state.entries):
            expelled = self._is_expelled(entry) and entry.script_count == 0
            colour = Color.TEXT_TERTIARY if expelled else _status_colour(entry)
            values = self._entry_values(entry)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == STATUS_COLUMN:
                    item.setToolTip(self._status_tooltip(entry))
                    if colour is not None:
                        item.setForeground(QColor(colour))
                if column == ISSUE_COLUMN:
                    item.setToolTip(value)
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)

    def _empty_or_count(self, outstanding: int) -> str:
        """The line under the table: a count, or why there is nothing in it."""
        exam_set = self.selected_set()
        if self.state.roster is None:
            if exam_set is not None:
                label = html.escape(exam_set.display_label)
                return (
                    f"No attendance file has been assigned to {label}. Choose one above."
                )
            return "No candidate list imported. Choose an attendance file above."
        if not self.state.entries:
            if self.database is not None and self.state.batch_id is not None and (
                self.state.roster is not None
                and session_scope.stored_counts(
                    self.database, self.state.roster.roster_id, self._scope_id() or ""
                )
                is not None
            ):
                if self._current_filter().exceptions_only and not self.search_box.text():
                    return "Reconciliation complete. No attendance exceptions found."
                return "Nothing matches this filter."
            return (
                "Attendance loaded. Click <b>Reconcile</b> to compare attendance "
                "against scanned scripts."
            )
        text = f"{len(self.state.entries)} row(s) shown"
        if outstanding:
            text += f" · <b>{outstanding}</b> needing review"
        return text

    @staticmethod
    def _status_text(entry: ReconciliationEntry) -> str:
        """The status word, its glyph, and any co-occurring issues."""
        marker = _MARKERS.get(entry.status, "")
        text = f"{marker} {entry.status.label}".strip()
        if len(entry.issues) > 1:
            others = ", ".join(
                sorted(
                    issue.label for issue in entry.issues if issue.status is not entry.status
                )
            )
            text += f"  (+ {others})"
        return text

    @staticmethod
    def _status_tooltip(entry: ReconciliationEntry) -> str:
        tip = entry.status.description
        if len(entry.issues) > 1:
            others = ", ".join(
                sorted(
                    issue.label for issue in entry.issues if issue.status is not entry.status
                )
            )
            tip += f"\n\nAlso: {others}"
        return tip

    def _issue_text(self, entry: ReconciliationEntry) -> str:
        """One short sentence saying what is wrong with this row."""
        status = entry.status
        if status is ReconciliationStatus.PRESENT_WITHOUT_SCRIPT:
            return "Expected present; no script matched"
        if status is ReconciliationStatus.ABSENT_WITH_SCRIPT:
            ids = self._recognised_text(entry) or entry.candidate_id
            return f"Marked absent; a script reads as {ids}"
        if status is ReconciliationStatus.DUPLICATE_SCRIPT:
            return f"{entry.script_count} scripts read as this ID"
        if status is ReconciliationStatus.UNKNOWN_ID:
            return "Read ID is not on this set's list"
        if status is ReconciliationStatus.UNRESOLVED_CANDIDATE_ID:
            return "Student ID not fully read"
        if status is ReconciliationStatus.RESCAN_REQUIRED:
            return "Script received but rejected; rescan required"
        if status is ReconciliationStatus.SCRIPT_SET_UNRESOLVED:
            return "Script exists; its set assignment is unresolved"
        if status is ReconciliationStatus.SCRIPT_DEFERRED:
            return "Script deferred; not scored until restored or rejected"
        return ""

    def _attendance_text(self, entry: ReconciliationEntry) -> str:
        """Describe attendance, showing an override beside what was imported."""
        if entry.candidate is None:
            return ""
        if entry.attendance_source is AttendanceSource.HUMAN:
            return (
                f"{entry.effective_attendance.label} "
                f"(list said {entry.candidate.imported_attendance.label.lower()})"
            )
        return entry.effective_attendance.label

    def _script_text(self, entry: ReconciliationEntry) -> str:
        """How many scripts count, and how many are set aside or rejected."""
        aside = sum(1 for item in entry.scripts if item.excluded)
        rejected = sum(1 for item in entry.scripts if item.script.rejected)
        deferred = sum(1 for item in entry.scripts if item.script.deferred)
        extras = []
        if aside:
            extras.append(f"+{aside} set aside")
        if rejected:
            extras.append(f"+{rejected} rejected")
        if deferred:
            extras.append(f"+{deferred} deferred")
        if extras:
            return f"{entry.script_count} ({', '.join(extras)})"
        return str(entry.script_count)

    def _recognised_text(self, entry: ReconciliationEntry) -> str:
        """What recognition read for this entry's scripts, and any correction."""
        values = []
        for view in entry.scripts:
            machine = view.script.machine_candidate_id or "(not read)"
            if view.script.deferred:
                values.append(f"{machine} (deferred)")
            elif view.script.rejected:
                # For a rejected script the second value is the case's
                # identity, which may be the operator's declaration - not a
                # correction of the scan's Student ID, so it is not shown as one.
                case = view.script.effective_candidate_id
                values.append(
                    f"{machine} (rejected; case {case})" if case and case != machine
                    else f"{machine} (rejected)"
                )
            elif view.script.effective_candidate_id != machine:
                values.append(f"{machine} → {view.script.effective_candidate_id}")
            else:
                values.append(machine)
        return ", ".join(dict.fromkeys(values))

    def _restore_selection(
        self, candidate_id: str | None, fallback_row: int | None, keep_inspector: bool
    ) -> None:
        """Re-select by identity, falling back to a row position when asked.

        By identity first: after a decision the entry may have moved or left
        the filter, and a stale index would show one entry while the detail
        panel described another. The positional fallback is used only after a
        correction, where it means "the next one".
        """
        target = -1
        if candidate_id is not None:
            target = next(
                (
                    row
                    for row, entry in enumerate(self.state.entries)
                    if entry.candidate_id == candidate_id
                ),
                -1,
            )
        if target < 0 and fallback_row is not None and self.state.entries:
            target = min(max(fallback_row, 0), len(self.state.entries) - 1)
        if target >= 0:
            self.table.blockSignals(True)
            self.table.selectRow(target)
            self.table.blockSignals(False)
            self._show_entry(self.state.entries[target], keep_inspector=keep_inspector)
            return
        self._show_entry(None, keep_inspector=keep_inspector)

    def _selected_entry(self) -> ReconciliationEntry | None:
        """The entry the table has selected, if any."""
        row = self.table.currentRow()
        if 0 <= row < len(self.state.entries):
            return self.state.entries[row]
        return None

    def select_candidate(self, candidate_id: str) -> bool:
        """Select one entry by its ID, widening the filter if it is hidden."""
        for row, entry in enumerate(self.state.entries):
            if entry.candidate_id == candidate_id:
                self.table.selectRow(row)
                return True
        self.search_box.blockSignals(True)
        self.search_box.clear()
        self.search_box.blockSignals(False)
        self.status_filter.setCurrentIndex(0)
        for row, entry in enumerate(self.state.entries):
            if entry.candidate_id == candidate_id:
                self.table.selectRow(row)
                return True
        return False

    def _on_selection_changed(self) -> None:
        """Show whatever the table now has selected."""
        if self._disposition_view() is not None:
            case = self._selected_disposition()
            if case is not None:
                self._show_disposition(case)
            else:
                self._show_entry(None)
            return
        self._show_entry(self._selected_entry())

    # ------------------------------------------------------------------
    # The detail panel
    # ------------------------------------------------------------------
    def _outside_scripts(self) -> tuple[OutOfSetScript, ...]:
        """Scripts this set's reconciliation left out, read once per change."""
        if self.state.outside is None:
            database = self.database
            roster = self.state.roster
            self.state.outside = (
                reconciliation_store.out_of_set_scripts(
                    database, roster.roster_id, self.state.batch_id
                )
                if database is not None and roster is not None and self.state.batch_id
                else ()
            )
        return self.state.outside

    def _entries_for_leads(self) -> list[ReconciliationEntry]:
        """Every entry of the current reconciliation, read once per change."""
        if self.state.all_entries is None:
            database = self.database
            roster = self.state.roster
            self.state.all_entries = (
                list(
                    session_scope.entries(database, roster.roster_id, self._scope_id() or "")
                )
                if database is not None and roster is not None and self.state.batch_id
                else []
            )
        return self.state.all_entries

    def _show_entry(
        self, entry: ReconciliationEntry | None, *, keep_inspector: bool = False
    ) -> None:
        """Describe one entry: the problem, its scripts, where to look, its history."""
        self._filling_scripts = True
        self.scripts_list.clear()
        self._filling_scripts = False
        self.leads_list.clear()
        if not keep_inspector:
            self.inspector.clear()
        if entry is None:
            self.state.facts = {}
            self.detail_label.setText(
                "Select a row to see what needs attention."
                if self.state.entries or self.state.dispositions
                else ""
            )
            self.history_label.setText("")
            self._show_leads(None, ())
            self._update_enabled()
            return

        database = self.database
        self.state.facts = (
            scan_lifecycle.sheet_facts(database, [view.script.scan_id for view in entry.scripts])
            if database is not None
            else {}
        )
        self.detail_label.setText(self._describe(entry))
        self._filling_scripts = True
        for view in entry.scripts:
            script = view.script
            bits = [script.source_name or f"scan {script.scan_id}"]
            bits.append(f"read as {script.machine_candidate_id or '(not read)'}")
            if script.corrected_by_human:
                bits.append(f"corrected to {script.effective_candidate_id}")
            if view.assignment.value == "human":
                bits.append("assigned by reviewer")
            if view.primary:
                bits.append("working script")
            if view.excluded:
                bits.append("SET ASIDE")
            if script.deferred:
                bits.append("DEFERRED")
            elif script.rejected:
                bits.append("REJECTED — RESCAN REQUIRED")
            item = QListWidgetItem(" · ".join(bits))
            item.setData(Qt.ItemDataRole.UserRole, script.scan_id)
            if view.excluded:
                item.setToolTip(
                    "Set aside as an accidental re-scan. The scan, its "
                    "recognition result and this decision are all kept."
                )
            if script.deferred:
                item.setToolTip(STATE_EXPLANATIONS[LifecycleState.DEFERRED])
            elif script.rejected:
                item.setToolTip(
                    "Rejected as unusable on the Resolve stage. It is kept, but "
                    "it does not count until its rescan is confirmed there."
                )
            self.scripts_list.addItem(item)
        if self.scripts_list.count():
            self.scripts_list.setCurrentRow(0)
        self._filling_scripts = False
        _fit_list(self.scripts_list)
        if (
            not keep_inspector
            and ReconciliationIssue.DUPLICATE_SCRIPT in entry.issues
            and self.scripts_list.count()
        ):
            # A duplicate is settled by comparing the copies: open the first
            # at once, and each other one as it is selected.
            self.inspect_selected_script()

        entries = self._entries_for_leads()
        if entry.status in _LOOK_FOR_SCRIPT:
            leads = script_leads(entry, entries, outside=self._outside_scripts())
        elif entry.status in (
            ReconciliationStatus.ABSENT_WITH_SCRIPT,
            ReconciliationStatus.UNKNOWN_ID,
            ReconciliationStatus.UNRESOLVED_CANDIDATE_ID,
            ReconciliationStatus.DUPLICATE_SCRIPT,
        ):
            leads = owner_leads(entry, entries)
        else:
            leads = ()
        self._show_leads(entry, leads)
        self._offer_id = None
        if (
            not keep_inspector
            and entry.status in _ID_SUSPECT
            and ReconciliationIssue.DUPLICATE_SCRIPT not in entry.issues
            and self.scripts_list.count()
        ):
            # Most likely a misread or miswritten Student ID: open the scan
            # with its ID box at once, offering the closest expected-present
            # candidate when one stands out. Nothing is stored until Apply.
            top = next((lead for lead in leads if lead.scan_id is None), None)
            self._offer_id = (
                top.candidate_id if top is not None and not top.tied else ""
            )
            self.inspect_selected_script()
        self.inspector.set_reason_context(
            f"Made from the Attendance stage while investigating "
            f"{entry.candidate_id or 'an unread ID'} ({entry.status.label})."
        )
        if entry.status is ReconciliationStatus.ABSENT_WITH_SCRIPT:
            self.inspector.select_reason(ReasonCode.WRONG_ID_ENTERED)
        elif entry.status in UNRECOGNISED:
            self.inspector.select_reason(ReasonCode.MISCLASSIFICATION)
        self._refresh_history(entry)
        self._update_enabled()

    def _describe(self, entry: ReconciliationEntry) -> str:
        """The problem, in labelled sentences - Candidate, Attendance, Script, Problem."""
        lines: list[str] = []
        heading = (
            f"<b>{html.escape(entry.candidate_id)}</b>"
            + (f" — {html.escape(entry.display_name)}" if entry.display_name else "")
            if entry.candidate_id
            else "<b>A script whose ID was not read</b>"
        )
        colour = _status_colour(entry) or Color.TEXT_PRIMARY
        lines.append(
            f"{heading}<br><span style='color:{colour};'><b>"
            f"{html.escape(_MARKERS.get(entry.status, ''))} {entry.status.label}</b></span>"
            + (
                f" · <i>{entry.resolution.label}</i>"
                if entry.status.is_exception and entry.resolution is not ResolutionState.OPEN
                else ""
            )
        )
        if len(entry.issues) > 1:
            others = ", ".join(
                sorted(
                    issue.label for issue in entry.issues if issue.status is not entry.status
                )
            )
            lines.append(f"<b>This entry also has:</b> {others}")
        if entry.candidate is not None:
            lines.append(
                f"<b>Attendance:</b> <b>{entry.effective_attendance.label}</b> "
                "on the candidate list"
                + (
                    f" <span style='color:{Color.TEXT_TERTIARY};'>(cell read "
                    f"'{html.escape(entry.candidate.imported_value)}')</span>"
                    if entry.candidate.imported_value
                    else ""
                )
            )
            if entry.attendance_was_overridden:
                lines.append(
                    f"A reviewer recorded <b>{entry.effective_attendance.label}</b>"
                    + (f" - {html.escape(entry.reason_text)}" if entry.reason_text else "")
                    + (f" ({html.escape(entry.reviewer)})" if entry.reviewer else "")
                    + f"; the list said {entry.candidate.imported_attendance.label.lower()}, "
                    "and that is kept."
                )
        else:
            lines.append("<b>Attendance:</b> not on this set's candidate list")
        count = entry.script_count
        rejected = sum(1 for view in entry.scripts if view.script.rejected)
        deferred = sum(1 for view in entry.scripts if view.script.deferred)
        if count == 0 and deferred and not rejected:
            lines.append(
                f"<b>Script:</b> received, but <b>deferred — decision postponed</b> "
                f"({deferred} deferred sheet(s); none counts while deferred)"
            )
        elif count == 0 and rejected:
            lines.append(
                f"<b>Script:</b> received, but <b>rejected — rescan required</b> "
                f"({rejected} rejected scan(s); none counts)"
            )
        elif count == 0:
            lines.append("<b>Script:</b> none matched")
        else:
            plural = "script" if count == 1 else "scripts"
            lines.append(
                f"<b>Script:</b> {count} scanned {plural} recognised as "
                f"{html.escape(self._recognised_text(entry) or entry.candidate_id)}"
            )
        if ReconciliationIssue.DUPLICATE_SCRIPT in entry.issues:
            lines.append(
                f"<b>{count} copies:</b> select each under <b>Scripts</b> to see "
                "it below, then keep the right one."
            )
        if self._is_expelled(entry):
            lines.append(
                "<b>Expelled:</b> this candidate's script was cancelled. The results "
                "show EXPELLED; Restore the sheet (Rejected / excluded sheets) to undo."
            )
        lines.append(f"<b>Problem:</b> {entry.status.description}")
        explanation = _EXPLANATIONS.get(entry.status)
        if explanation:
            lines.append(f"<b>Possible explanation:</b> {explanation}")
        return "<br>".join(lines)

    def _show_leads(
        self, entry: ReconciliationEntry | None, leads: tuple[InvestigationLead, ...]
    ) -> None:
        """Fill *Where to look*, or say why it is empty."""
        relevant = entry is not None and entry.status in (
            *_LOOK_FOR_SCRIPT,
            ReconciliationStatus.ABSENT_WITH_SCRIPT,
            ReconciliationStatus.UNKNOWN_ID,
            ReconciliationStatus.UNRESOLVED_CANDIDATE_ID,
            ReconciliationStatus.DUPLICATE_SCRIPT,
        )
        self.leads_heading.setVisible(relevant)
        self.leads_list.setVisible(relevant and bool(leads))
        self.lead_button.setVisible(relevant and bool(leads))
        self.leads_empty_label.setVisible(relevant and not leads)
        for lead in leads:
            item = QListWidgetItem(lead.describe)
            item.setData(Qt.ItemDataRole.UserRole, lead)
            self.leads_list.addItem(item)
        if leads:
            self.leads_list.setCurrentRow(0)
        _fit_list(self.leads_list)
        if entry is not None and relevant and not leads:
            self.leads_empty_label.setText(
                "No likely script found: nothing unread, unknown or duplicated "
                "is within two digits of this ID. Search the table, or review "
                "unread sheets on the Resolve stage."
                if entry.status in _LOOK_FOR_SCRIPT
                else "No candidate expected present without a script has a "
                "similar ID."
            )
        self.leads_heading.set_title(
            "Where to look"
            if entry is None or entry.status in _LOOK_FOR_SCRIPT
            else "Who else might have written this ID"
        )
        self.leads_heading.set_summary(
            f"{len(leads)} suggestion(s) - expand to see them"
            if leads
            else "No suggestions"
        )

    def _refresh_history(self, entry: ReconciliationEntry) -> None:
        """Show every decision recorded about this entry."""
        database = self.database
        if database is None:
            self.history_label.setText("")
            return
        records = reconciliation_store.history_for_entry(database, entry)
        sheets = self._sheet_history([view.script.scan_id for view in entry.scripts])
        if not records:
            self.history_label.setText(
                f"<span style='color:{Color.TEXT_TERTIARY};'><i>No reconciliation "
                "decisions have been recorded for this entry.</i></span>" + sheets
            )
            return
        lines = ["<b>History</b>"]
        for record in records:
            when = record.occurred_at.strftime("%Y-%m-%d %H:%M")
            change = (
                f" {html.escape(record.previous_value or '(none)')} &rarr; "
                f"{html.escape(record.new_value)}"
                if record.new_value and record.new_value != record.previous_value
                else ""
            )
            reason = f" - {html.escape(record.reason)}" if record.reason else ""
            lines.append(
                f"{when} · <b>{record.action.label}</b> by "
                f"{html.escape(record.reviewer or '(unnamed)')}{change}{reason}"
            )
        self.history_label.setText("<br>".join(lines) + sheets)

    def _sheet_history(self, scan_ids: list[int]) -> str:
        """Every disposition recorded about these sheets, as rich text lines."""
        database = self.database
        if database is None or not scan_ids:
            return ""
        names = {
            scan_id: facts.filename for scan_id, facts in self.state.facts.items()
        }
        lines: list[str] = []
        for scan_id in scan_ids:
            for event in scan_lifecycle.lifecycle_history(database, scan_id):
                reason = f" - {html.escape(event.reason_text)}" if event.reason_text else ""
                lines.append(
                    f"{event.occurred_at:%Y-%m-%d %H:%M} · "
                    f"{html.escape(names.get(scan_id) or f'scan {scan_id}')}: "
                    f"<b>{html.escape(event.action.label)}</b> by "
                    f"{html.escape(event.reviewer or 'OMRFlow')}{reason}"
                )
        if not lines:
            return ""
        return "<br><b>Sheet history</b><br>" + "<br>".join(lines)

    # ------------------------------------------------------------------
    # One sheet: the disposition views, the navigator and the facts
    # ------------------------------------------------------------------
    def _show_disposition(self, case: RescanCase) -> None:
        """Describe one rejected / excluded or deferred sheet, and open its scan."""
        database = self.database
        self._filling_scripts = True
        self.scripts_list.clear()
        self._filling_scripts = False
        self.leads_list.clear()
        self.inspector.clear()
        self._show_leads(None, ())
        self.state.facts = (
            scan_lifecycle.sheet_facts(database, [case.scan_id]) if database else {}
        )
        colour = Color.STATUS_BUSY if case.state is LifecycleState.DEFERRED else Color.TEXT_TERTIARY
        when = f"{case.rejected_at:%Y-%m-%d %H:%M}" if case.rejected_at else "-"
        self.detail_label.setText(
            f"<b>{html.escape(case.source_name or f'scan {case.scan_id}')}</b><br>"
            f"<span style='color:{colour};'><b>{html.escape(case.state.marker)} "
            f"{html.escape(case.state.label)}</b></span><br>"
            f"<b>Recognised as:</b> {html.escape(case.recognised_candidate_id or '(not read)')}"
            f" · set {html.escape(case.recognised_set_code or '(not read)')}<br>"
            f"<b>Reason:</b> {html.escape(case.reason_label or 'Decision postponed')}<br>"
            f"<b>Decided:</b> {when} by {html.escape(case.rejected_by or '-')}<br>"
            f"<b>What this means:</b> {html.escape(STATE_EXPLANATIONS.get(case.state, ''))}"
        )
        self._filling_scripts = True
        item = QListWidgetItem(
            f"{case.source_name or f'scan {case.scan_id}'} · read as "
            f"{case.recognised_candidate_id or '(not read)'} · {case.state.label}"
        )
        item.setData(Qt.ItemDataRole.UserRole, case.scan_id)
        self.scripts_list.addItem(item)
        self.scripts_list.setCurrentRow(0)
        self._filling_scripts = False
        _fit_list(self.scripts_list)
        self.history_label.setText(self._sheet_history([case.scan_id]).removeprefix("<br>"))
        self.inspect_scan(case.scan_id, title=case.source_name or f"Scan {case.scan_id}")
        self._update_enabled()

    def _on_script_row_changed(self, _row: int) -> None:
        """A different script is selected: say which, and show it."""
        if not self._filling_scripts and self._selected_scan_id() is not None:
            self.inspect_selected_script()
        self._update_enabled()

    def step_script(self, step: int) -> bool:
        """Show the previous (``-1``) or next (``1``) script of this entry."""
        count = self.scripts_list.count()
        row = self.scripts_list.currentRow() + step
        if count < 2 or not 0 <= row < count:
            return False
        self.scripts_list.setCurrentRow(row)
        return True

    def _selected_view(self) -> ScriptView | None:
        """The selected script's view inside the selected entry, if any."""
        scan_id = self._selected_scan_id()
        entry = self._selected_entry()
        if scan_id is None or entry is None:
            return None
        return next((item for item in entry.scripts if item.script.scan_id == scan_id), None)

    def _selected_state(self) -> LifecycleState | None:
        """The selected script's lifecycle state, or ``None`` with none selected."""
        scan_id = self._selected_scan_id()
        if scan_id is None:
            return None
        facts = self.state.facts.get(scan_id)
        if facts is not None:
            return facts.state
        case = self._selected_disposition()
        return case.state if case is not None else None

    def _facts_html(self, facts: SheetFacts | None) -> str:
        """The selected script, identified: file, batch, scan number, IDs, set, state."""
        if facts is None:
            return ""

        def value(text: str) -> str:
            return f"<b>{html.escape(text)}</b>" if text else "<i>not read</i>"

        read = f" · read {facts.read_at:%Y-%m-%d %H:%M}" if facts.read_at else ""
        lines = [
            f"<b>{html.escape(facts.filename or f'scan {facts.scan_id}')}</b> · "
            f"{html.escape(facts.batch_label)} · scan #{facts.scan_number}{read}",
            f"Student ID: recognised {value(facts.machine_id)} · effective "
            f"{value(facts.effective_id)}",
            f"Set: recognised {value(facts.machine_set)} · effective "
            f"{value(facts.effective_set)}",
        ]
        colour = (
            Color.STATUS_READY
            if facts.state is LifecycleState.ACTIVE
            else Color.STATUS_BUSY
            if facts.state is LifecycleState.DEFERRED
            else Color.DESTRUCTIVE
        )
        label = html.escape(facts.state.label)
        disposition = f"<span style='color:{colour};'><b>{label}</b></span>"
        if facts.decided_by:
            disposition += f" by {html.escape(facts.decided_by)}"
        if facts.reason_label:
            disposition += f" - {html.escape(facts.reason_label)}"
        lines.append(f"Disposition: {disposition}")
        if facts.replacement_of:
            lines.append(
                f"Confirmed rescan of <b>{html.escape(facts.replacement_of)}</b> "
                "(Reject &amp; Rescan)"
            )
        if facts.replaced_by:
            lines.append(f"Replaced by rescan <b>{html.escape(facts.replaced_by)}</b>")
        return "<br>".join(lines)

    # ------------------------------------------------------------------
    # Dispositions: Keep This Script, Reject / Exclude, Defer, Restore
    # ------------------------------------------------------------------
    def _describe_sheet(self, scan_id: int) -> str:
        """One plain line naming a sheet unmistakably, for a confirmation."""
        facts = self.state.facts.get(scan_id)
        if facts is None:
            return f"scan {scan_id}"
        return (
            f"{facts.filename or f'scan {scan_id}'} — {facts.batch_label}, "
            f"scan #{facts.scan_number}, read as {facts.machine_id or '(not read)'}"
            + (
                f" (now {facts.effective_id})"
                if facts.effective_id and facts.effective_id != facts.machine_id
                else ""
            )
            + f", set {facts.effective_set or facts.machine_set or '(not read)'}"
        )

    def confirm_keep(self, text: str) -> bool:
        """Ask before keeping one copy and rejecting the others. No is the default.

        Separate so a test can answer it; every modal on this page follows
        the same split.
        """
        box = QMessageBox(self)
        box.setObjectName("keepScriptConfirmation")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Keep this script?")
        box.setText(text)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        keep = box.addButton("Keep And Reject Others", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is keep

    def ask_exclusion(self, text: str) -> tuple[RejectionReason, str] | None:
        """Ask why a sheet is rejected / excluded. ``None`` when cancelled."""
        dialog = ExclusionDialog(text, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.values()

    def keep_selected_script(self) -> bool:
        """Keep the selected copy of a duplicate; reject / exclude every other one."""
        entry = self._selected_entry()
        view = self._selected_view()
        if entry is None or view is None or not view.counts_as_a_script:
            return False
        others = [
            item.script.scan_id
            for item in entry.scripts
            if item.counts_as_a_script and item.script.scan_id != view.script.scan_id
        ]
        if not others:
            return False
        who = entry.candidate_id or "this unread ID"
        plural = "copy" if len(others) == 1 else "copies"
        text = (
            f"Keep this script for candidate {who} and reject {len(others)} "
            f"duplicate {plural}?\n\n"
            f"KEEP:\n  {self._describe_sheet(view.script.scan_id)}\n\n"
            "REJECT / EXCLUDE:\n"
            + "\n".join(f"  {self._describe_sheet(item)}" for item in others)
            + (
                "\n\nThe rejected copy stays in the project with its image and "
                "history, takes no part in scoring or results, and can be "
                "restored at any time."
                if len(others) == 1
                else "\n\nThe rejected copies stay in the project with their "
                "images and history, take no part in scoring or results, and "
                "can be restored at any time."
            )
        )
        if not self.confirm_keep(text):
            return False
        database = self.database
        if database is None:
            return False
        return self._dispose(
            lambda: scan_lifecycle.keep_script(
                database,
                view.script.scan_id,
                others,
                reviewer=self.state.operator,
                candidate_id=entry.candidate_id,
                note=self.reason_text.text(),
            ),
            kind="keep",
            affected=tuple(others),
            done=(
                f"Kept {self._describe_sheet(view.script.scan_id).split(' — ')[0]} for "
                f"{who}; {len(others)} duplicate {plural} rejected / excluded."
            ),
            keep=entry.candidate_id,
        )

    def exclude_selected_script(self) -> bool:
        """Reject / exclude the selected sheet, with a reason."""
        scan_id = self._selected_scan_id()
        state = self._selected_state()
        if scan_id is None or state not in _EXCLUDABLE:
            return False
        answer = self.ask_exclusion(
            f"Reject / exclude this sheet from the examination's results?\n\n"
            f"  {self._describe_sheet(scan_id)}\n\n"
            + STATE_EXPLANATIONS[LifecycleState.EXCLUDED]
        )
        if answer is None:
            return False
        reason, note = answer
        database = self.database
        if database is None:
            return False
        entry = self._selected_entry()
        declared = ""
        if reason is RejectionReason.EXPELLED:
            declared = self._expelled_id(scan_id) or ""
            if not declared:
                return False
        exclude = (
            scan_lifecycle.exclude_rejected_scan
            if state is LifecycleState.REJECTED_PENDING_RESCAN
            else scan_lifecycle.exclude_scan
        )
        return self._dispose(
            lambda: exclude(
                database,
                scan_id,
                reviewer=self.state.operator,
                reason=reason,
                note=note,
                declared_candidate_id=declared,
            ),
            kind="exclude",
            affected=(scan_id,),
            done=f"{self._describe_sheet(scan_id).split(' — ')[0]} rejected / excluded "
            f"({reason.label}).",
            keep=entry.candidate_id if entry is not None else None,
        )

    def _expelled_id(self, scan_id: int) -> str | None:
        """The Student ID an expulsion of ``scan_id`` is recorded against.

        The selected row's candidate when it has one; otherwise the script's
        reliable reading; otherwise the operator is asked. ``None`` when they
        cancel.
        """
        entry = self._selected_entry()
        if entry is not None and entry.candidate_id and entry.is_registered:
            return entry.candidate_id
        database = self.database
        if database is not None:
            read = scan_lifecycle.current_identity(database, scan_id)[0]
            unread = entry is not None and (
                entry.status is ReconciliationStatus.UNRESOLVED_CANDIDATE_ID
            )
            if read and not unread and not any(mark in read for mark in "?_"):
                return read
        return self.ask_expelled_id(self._describe_sheet(scan_id))

    def ask_expelled_id(self, sheet: str) -> str | None:
        """Ask for the expelled candidate's Student ID. ``None`` when cancelled."""
        from PySide6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(
            self,
            "Expelled candidate's Student ID",
            f"The Student ID on this sheet was not read:\n\n  {sheet}\n\n"
            "Type the expelled candidate's Student ID so the results can show "
            "them as EXPELLED.",
        )
        value = text.strip()
        return value if ok and value else None

    def confirm_expel(self, candidate_id: str, sheet: str) -> bool:
        """Ask before expelling. A method so a test can answer it."""
        answer = QMessageBox.question(
            self,
            "Expel candidate",
            f"Expel candidate {candidate_id} and cancel their script?\n\n"
            f"  {sheet}\n\n"
            "The script is excluded for good - no rescan is expected - and the "
            "results show EXPELLED instead of absent. Nothing is deleted; "
            "Restore undoes it.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def expel_selected_candidate(self) -> bool:
        """Expel the selected candidate: cancel the selected script."""
        scan_id = self._selected_scan_id()
        state = self._selected_state()
        database = self.database
        if database is None or scan_id is None or state not in _EXCLUDABLE:
            return False
        sheet = self._describe_sheet(scan_id)
        candidate_id = self._expelled_id(scan_id)
        if not candidate_id or not self.confirm_expel(candidate_id, sheet):
            return False
        note = self.reason_text.text().strip()
        exclude = (
            scan_lifecycle.exclude_rejected_scan
            if state is LifecycleState.REJECTED_PENDING_RESCAN
            else scan_lifecycle.exclude_scan
        )
        return self._dispose(
            lambda: exclude(
                database,
                scan_id,
                reviewer=self.state.operator,
                reason=RejectionReason.EXPELLED,
                note=note,
                declared_candidate_id=candidate_id,
            ),
            kind="exclude",
            affected=(scan_id,),
            done=f"Candidate {candidate_id} expelled; their script is cancelled "
            "and the results will show EXPELLED.",
            keep=candidate_id,
        )

    def defer_selected_script(self) -> bool:
        """Defer the decision about the selected sheet. Nothing is lost."""
        scan_id = self._selected_scan_id()
        if scan_id is None or self._selected_state() is not LifecycleState.ACTIVE:
            return False
        database = self.database
        if database is None:
            return False
        entry = self._selected_entry()
        return self._dispose(
            lambda: scan_lifecycle.defer_scan(
                database, scan_id, reviewer=self.state.operator, note=self.reason_text.text()
            ),
            kind="defer",
            affected=(scan_id,),
            done=f"{self._describe_sheet(scan_id).split(' — ')[0]} deferred - listed "
            "under Deferred; not scored until restored.",
            keep=entry.candidate_id if entry is not None else None,
        )

    def restore_selected_script(self) -> bool:
        """Return the selected sheet to active review: *Restore* / *Undo Reject*.

        An excluded or deferred sheet is restored; one awaiting a rescan has
        its rejection taken back - each exactly as it was.
        """
        scan_id = self._selected_scan_id()
        state = self._selected_state()
        if scan_id is None or state is None or not _restorable(state):
            return False
        database = self.database
        if database is None:
            return False
        entry = self._selected_entry()
        return self._dispose(
            lambda: scan_lifecycle.undo_reject(
                database, scan_id, reviewer=self.state.operator, note=self.reason_text.text()
            ),
            kind="restore",
            affected=(),
            done=f"{self._describe_sheet(scan_id).split(' — ')[0]} restored to active "
            "review.",
            keep=entry.candidate_id if entry is not None else f"#scan:{scan_id}",
        )

    def undo_last_disposition(self) -> bool:
        """Restore every sheet the last Keep, Reject / Exclude or Defer took out of play."""
        last = self._last_disposition
        database = self.database
        if last is None or database is None:
            return False
        _kind, scan_ids = last

        def restore_all() -> None:
            for scan_id in scan_ids:
                if scan_lifecycle.state_of(database, scan_id).is_disposition:
                    scan_lifecycle.restore_scan(
                        database, scan_id, reviewer=self.state.operator,
                        note="Undo last disposition",
                    )

        restored = self._dispose(
            restore_all,
            kind="restore",
            affected=(),
            done=f"Last disposition undone: {len(scan_ids)} sheet(s) restored to active review.",
            keep=None,
        )
        return restored

    def _dispose(
        self,
        action: object,
        *,
        kind: str,
        affected: tuple[int, ...],
        done: str,
        keep: str | None,
    ) -> bool:
        """Run one disposition, report a refusal, then redraw every consequence.

        The service has already committed the decision and re-run the stored
        reconciliation before this returns; nothing here waits for the end of
        the stage to save anything.
        """
        entry_row = max(self.table.currentRow(), 0)
        try:
            action()  # type: ignore[operator]
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Disposition not recorded", exc.user_message or str(exc)
            )
            return False
        self._last_disposition = (kind, affected) if affected else None
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.refresh_table(keep=keep, fallback_row=entry_row, advance=True)
        home = next(
            (
                item
                for item in self._entries_for_leads()
                if keep is not None and item.candidate_id == keep
            ),
            None,
        )
        if home is not None:
            done += f" {home.candidate_id or '(not read)'} now reads: {home.status.label}."
        self.table_count_label.setText(
            f"{self.table_count_label.text()}<br><span style='color:"
            f"{Color.STATUS_READY};'>{html.escape(done)}</span>"
        )
        self.resolution_recorded.emit()
        scan_id = affected[0] if affected else (self._selected_scan_id() or 0)
        self.lifecycle_changed.emit(scan_id)
        self.reconciled.emit()
        return True

    def _selected_scan_id(self) -> int | None:
        """The scan id of the script selected in the detail list."""
        row = self.scripts_list.currentRow()
        if row < 0:
            return None
        value = self.scripts_list.item(row).data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def _selected_lead(self) -> InvestigationLead | None:
        row = self.leads_list.currentRow()
        if row < 0:
            return None
        value = self.leads_list.item(row).data(Qt.ItemDataRole.UserRole)
        return value if isinstance(value, InvestigationLead) else None

    # ------------------------------------------------------------------
    # Inspecting
    # ------------------------------------------------------------------
    def inspect_primary(self) -> bool:
        """Enter: inspect this entry's script, or the first lead's."""
        if self._selected_scan_id() is not None:
            return self.inspect_selected_script()
        lead = self._selected_lead()
        if lead is not None and lead.scan_id is not None:
            return self.follow_selected_lead()
        return False

    def inspect_selected_script(self) -> bool:
        """Open the selected script in the inspector below."""
        scan_id = self._selected_scan_id()
        if scan_id is None:
            return False
        case = self._selected_disposition()
        if case is not None:
            return self.inspect_scan(scan_id, title=case.source_name or f"Scan {scan_id}")
        entry = self._selected_entry()
        if entry is None:
            return False
        view = next((item for item in entry.scripts if item.script.scan_id == scan_id), None)
        name = view.script.source_name if view is not None else ""
        position = (
            f" (script {self.scripts_list.currentRow() + 1} of {self.scripts_list.count()})"
            if self.scripts_list.count() > 1
            else ""
        )
        return self.inspect_scan(scan_id, title=(name or f"Scan {scan_id}") + position)

    def follow_selected_lead(self) -> bool:
        """Inspect a suggested script, or go to a suggested candidate."""
        lead = self._selected_lead()
        if lead is None:
            return False
        if lead.scan_id is not None:
            return self.inspect_scan(
                lead.scan_id,
                title=f"{lead.source_name or f'Scan {lead.scan_id}'} "
                f"(filed under {lead.candidate_id or 'an unread ID'})",
            )
        return self.select_candidate(lead.candidate_id)

    def inspect_scan(self, scan_id: int, *, title: str = "") -> bool:
        """Load any script of this batch into the inspector."""
        self._refresh_inspector_context()
        started = self.inspector.show_script(scan_id, title=title)
        # Bring the evidence into view in the detail pane.
        self.detail_scroll.ensureWidgetVisible(self.inspector_heading, 0, 0)
        return started

    def set_scan_enlarged(self, enlarged: bool) -> None:
        """Show the scan as tall as the detail panel, or back at its small size."""
        if enlarged:
            height = self.detail_scroll.viewport().height() - 8
            self.inspector.set_view_height(height)
            QTimer.singleShot(
                0,
                lambda: self.detail_scroll.ensureWidgetVisible(
                    self.inspector.view_tabs, 0, 0
                ),
            )
        else:
            self.inspector.set_view_height(None)

    def _show_loaded_scan(self) -> None:
        """Scroll the freshly loaded scan into view in the detail pane."""
        self.detail_scroll.ensureWidgetVisible(self.inspector.view_tabs, 0, 0)
        offer, self._offer_id = self._offer_id, None
        if offer is not None:
            box = self.inspector.editor(FieldKind.IDENTIFIER)
            # Focus moves to the box only if the operator is not stepping
            # through the table with the keyboard.
            self.inspector.offer_value(
                FieldKind.IDENTIFIER, offer, focus=not self.table.hasFocus()
            )
            self.detail_scroll.ensureWidgetVisible(box, 0, 0)

    def _on_script_corrected(self, scan_id: int) -> None:
        """A Student ID or set code was corrected: reconcile again, keep our place."""
        entry = self._selected_entry()
        self._after_correction = (
            entry.candidate_id if entry is not None else "",
            max(self.table.currentRow(), 0),
            scan_id,
        )
        _LOGGER.info("Scan %d corrected from Attendance; reconciling again", scan_id)
        self.resolution_recorded.emit()
        if not self.reconcile():
            self._after_correction = None

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------
    def _reason(self) -> ReconciliationReason:
        """The reason code currently chosen."""
        return ReconciliationReason(self.reason_combo.currentData())

    def _act(self, operation: str, *args: object, **kwargs: object) -> bool:
        """Run one store operation, reporting a refusal rather than raising."""
        database = self.database
        roster = self.state.roster
        if database is None or roster is None or self.state.batch_id is None:
            return False
        function = getattr(reconciliation_store, operation)
        try:
            function(database, roster.roster_id, self.state.batch_id, *args, **kwargs)
        except OMRScannerError as exc:
            QMessageBox.warning(
                self, "Decision not recorded", exc.user_message or str(exc)
            )
            return False
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.refresh_table()
        self.resolution_recorded.emit()
        return True

    def assign_selected_script(self) -> bool:
        """Attribute the selected script to the candidate ID that was typed."""
        scan_id = self._selected_scan_id()
        if scan_id is None:
            QMessageBox.information(
                self, "No script selected", "Select a script to assign."
            )
            return False
        return self._act(
            "assign_script",
            scan_id,
            candidate_id=self.assign_edit.text(),
            operator=self.state.operator,
            reason=self._reason(),
            reason_text=self.reason_text.text(),
        )

    def toggle_selected_exclusion(self) -> bool:
        """Set the selected script aside, or bring it back."""
        scan_id = self._selected_scan_id()
        entry = self._selected_entry()
        if scan_id is None or entry is None:
            return False
        view = next(
            (item for item in entry.scripts if item.script.scan_id == scan_id), None
        )
        if view is None:
            return False
        return self._act(
            "set_script_excluded",
            scan_id,
            excluded=not view.excluded,
            operator=self.state.operator,
            reason=self._reason(),
            reason_text=self.reason_text.text(),
        )

    def toggle_attendance(self) -> bool:
        """Override this candidate's attendance, or withdraw the override."""
        entry = self._selected_entry()
        if entry is None or entry.candidate is None:
            QMessageBox.information(
                self,
                "Not a registered candidate",
                "Attendance can only be overridden for a candidate on the "
                "imported list.",
            )
            return False
        if entry.attendance_was_overridden:
            target = AttendanceState.UNKNOWN
        elif entry.effective_attendance is AttendanceState.ABSENT:
            target = AttendanceState.PRESENT
        else:
            target = AttendanceState.ABSENT
        return self._act(
            "override_attendance",
            entry.candidate_id,
            attendance=target,
            operator=self.state.operator,
            reason=self._reason(),
            reason_text=self.reason_text.text(),
        )

    def confirm_candidate_expelled(self, candidate_id: str, name: str, scripts: int) -> bool:
        """Ask before recording an expulsion. A method so a test can answer it."""
        who = f"{candidate_id}" + (f" ({name})" if name else "")
        what = (
            f"Their {scripts} script(s) will be cancelled - excluded for good, no "
            "rescan expected. Nothing is deleted; Restore undoes it.\n\n"
            if scripts
            else "No script of theirs is in this session; the expulsion is recorded "
            "against their Student ID.\n\n"
        )
        answer = QMessageBox.question(
            self,
            "Candidate was expelled",
            f"Record candidate {who} as EXPELLED?\n\n{what}"
            "The results will show EXPELLED instead of ABS.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def ask_candidate_to_expel(self) -> str | None:
        """Ask which candidate to expel. ``None`` when cancelled. A test answers it."""
        from PySide6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(
            self,
            "Mark a candidate expelled",
            "Student ID of the candidate to record as EXPELLED:\n\n"
            "(Any candidate on the list - shown in this view or not. You are "
            "asked to confirm next.)",
        )
        value = text.strip()
        return value if ok and value else None

    def _entry_for_candidate(self, candidate_id: str) -> ReconciliationEntry | None:
        """This session's entry for one registered candidate, whatever the filter."""
        database = self.database
        roster = self.state.roster
        if database is None or roster is None or self._scope_id() is None:
            return None
        found = session_scope.entries(
            database,
            roster.roster_id,
            self._scope_id() or "",
            filters=reconciliation_store.EntryFilter(search=candidate_id),
        )
        return next(
            (e for e in found if e.candidate_id == candidate_id and e.is_registered), None
        )

    def _can_expel(self, entry: ReconciliationEntry | None) -> bool:
        return (
            bool(entry and entry.candidate_id and entry.is_registered)
            and not (entry is not None and self._is_expelled(entry))
        )

    def mark_expelled_by_id(self) -> bool:
        """*Mark Expelled...*: the selected candidate, else one typed in.

        So a candidate who is not in the current view - a matched candidate
        under *Exceptions only* - can be expelled without hunting for the row.
        """
        entry = self._selected_entry()
        if self._can_expel(entry):
            return self.mark_candidate_expelled()
        candidate_id = self.ask_candidate_to_expel()
        if candidate_id is None:
            return False
        found = self._entry_for_candidate(candidate_id)
        if found is None:
            QMessageBox.warning(
                self,
                "Candidate not found",
                f"{candidate_id} is not on this examination's candidate list. Check "
                "the Student ID; to expel a sheet whose ID was not read, select "
                "it under Rejected / Unrecognised and use Expel Candidate...",
            )
            return False
        if self._is_expelled(found):
            QMessageBox.information(
                self, "Already expelled", f"{candidate_id} is already recorded as expelled."
            )
            return False
        return self.mark_candidate_expelled(found)

    def mark_candidate_expelled(self, entry: ReconciliationEntry | None = None) -> bool:
        """*Candidate was expelled*: cancel every script of theirs, then record it."""
        if entry is None:
            entry = self._selected_entry()
        database = self.database
        roster = self.state.roster
        if (
            entry is None
            or database is None
            or roster is None
            or self.state.batch_id is None
            or not entry.candidate_id
        ):
            return False
        candidate_id = entry.candidate_id
        scan_ids = [view.script.scan_id for view in entry.scripts]
        # A sheet of theirs rejected for a rescan is in no entry - rejected
        # sheets take no part in reconciliation - but no rescan will come for
        # it now, so it is cancelled with the rest.
        scan_ids += [
            case.scan_id
            for case in scan_lifecycle.list_cases(
                database, self.state.batch_id, include_completed=False, session_wide=True
            )
            if case.is_outstanding
            and case.identity == candidate_id
            and case.scan_id not in scan_ids
        ]
        states = {scan_id: scan_lifecycle.state_of(database, scan_id) for scan_id in scan_ids}
        cancellable = [
            scan_id
            for scan_id, state in states.items()
            if state
            in (
                LifecycleState.ACTIVE,
                LifecycleState.DEFERRED,
                LifecycleState.REJECTED_PENDING_RESCAN,
            )
        ]
        if not self.confirm_candidate_expelled(
            candidate_id, entry.display_name, len(cancellable)
        ):
            return False
        note = self.reason_text.text().strip()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._record_expulsion(entry.candidate_id, roster.roster_id, cancellable, states, note)
        except OMRScannerError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Expulsion not recorded", exc.user_message or str(exc))
            self.refresh_table(keep=candidate_id)
            return False
        QApplication.restoreOverrideCursor()
        self._after_expulsion(candidate_id, cancellable)
        return True

    def _record_expulsion(
        self,
        candidate_id: str,
        roster_id: int,
        cancellable: list[int],
        states: dict[int, LifecycleState],
        note: str,
    ) -> None:
        """Cancel the scripts and record the decision; one refresh for all of it."""
        database = self.database
        assert database is not None and self.state.batch_id is not None
        operator = self.state.operator
        with scan_lifecycle.one_refresh():
            for scan_id in cancellable:
                if states[scan_id] is LifecycleState.REJECTED_PENDING_RESCAN:
                    # Rejected for a rescan by mistake: take that back first,
                    # then cancel the script.
                    scan_lifecycle.undo_reject(database, scan_id, reviewer=operator)
                scan_lifecycle.exclude_scan(
                    database,
                    scan_id,
                    reviewer=operator,
                    reason=RejectionReason.EXPELLED,
                    note=note,
                    declared_candidate_id=candidate_id,
                )
        reconciliation_store.dismiss_entry(
            database,
            roster_id,
            self.state.batch_id,
            candidate_id,
            operator=operator,
            reason=ReconciliationReason.EXPELLED,
            reason_text=note or "Candidate expelled - script cancelled",
        )

    def _after_expulsion(self, candidate_id: str, cancellable: list[int]) -> None:
        """Redraw everything an expulsion changed, and say what was done."""
        _LOGGER.info(
            "Candidate expelled from Attendance: scripts cancelled=%d", len(cancellable)
        )
        self.state.all_entries = None
        self.state.scope = None
        self.state.outside = None
        self.refresh_table(keep=candidate_id)
        self.table_count_label.setText(
            f"Candidate <b>{html.escape(candidate_id)}</b> recorded as expelled"
            + (f"; {len(cancellable)} script(s) cancelled." if cancellable else ".")
        )
        self.resolution_recorded.emit()
        if cancellable:
            self.lifecycle_changed.emit(cancellable[0])
        self.reconciled.emit()

    def toggle_dismissed(self) -> bool:
        """Accept this exception as-is, or put it back on the list."""
        entry = self._selected_entry()
        if entry is None:
            return False
        if entry.resolution is ResolutionState.DISMISSED:
            return self._act(
                "reopen_entry", entry.candidate_id, operator=self.state.operator
            )
        return self._act(
            "dismiss_entry",
            entry.candidate_id,
            operator=self.state.operator,
            reason=self._reason(),
            reason_text=self.reason_text.text(),
        )

    # ------------------------------------------------------------------
    # Labels and enablement
    # ------------------------------------------------------------------
    def _refresh_roster_label(self, outstanding: int | None = None) -> None:
        """One line: which list is in force, for whom, and how it stands."""
        roster = self.state.roster
        exam_set = self.selected_set()
        status = self.selected_set_status()
        self.template_label.setText(
            self._template_sentence(status, rich=True) if status is not None else ""
        )
        self.template_label.setVisible(bool(self.template_label.text()))
        whose = f"<b>{html.escape(exam_set.display_label)}</b> · " if exam_set else ""
        if roster is None:
            self.roster_label.setText(
                f"{whose}no candidate list imported. Choose an attendance file for "
                "this set to reconcile its scripts against."
                if exam_set is not None
                else "No candidate list imported. Import one to reconcile the "
                "scripts against it."
            )
            self.roster_label.setToolTip("")
            return
        attendance = (
            f" · {roster.expected_present} expected present · "
            f"{roster.expected_absent} absent"
            if roster.has_attendance_column
            else " · no attendance column mapped"
        )
        tail = ""
        if outstanding is not None:
            tail = (
                f" · Reconciled: <b>{outstanding}</b> exception(s)"
                if outstanding
                else " · Reconciled: no exceptions"
            )
        self.roster_label.setText(
            f"{whose}<b>{html.escape(roster.source_name)}</b>"
            + (f" ({html.escape(roster.source_sheet)})" if roster.source_sheet else "")
            + f" · {roster.candidate_count} candidate(s){attendance}{tail}"
        )
        self.roster_label.setToolTip(roster.source_path or roster.source_name)

    def _refresh_operator_label(self) -> None:
        """Say who decisions will be recorded as."""
        if self.state.operator:
            self.operator_label.setText(
                f"Decisions are recorded as: <b>{html.escape(self.state.operator)}</b>"
            )
            self.operator_label.setTextFormat(Qt.TextFormat.RichText)
            self.operator_label.setStyleSheet("")
            return
        self.operator_label.setText(
            "No reviewer name is set. Add one in File > Settings > Reviewer - "
            "a decision cannot be recorded without a name."
        )
        self.operator_label.setStyleSheet(f"color: {Color.DESTRUCTIVE};")

    def _roster_ignored(self) -> bool:
        """Whether this examination ignores its candidate list (roster mode ``none``)."""
        return (
            self.database is not None
            and getattr(self, "_roster_mode", None) is roster_mode.RosterMode.NONE
        )

    def _update_enabled(self) -> None:
        """Enable only what the current state allows."""
        session = self.state.session
        has_project = self.database is not None
        writable = has_project and not (session is not None and session.read_only)
        has_roster = self.state.roster is not None
        entry = self._selected_entry()
        has_scripts = bool(entry and entry.scripts)
        registered = bool(entry and entry.is_registered)
        if self._disposition_view() is not None:
            # A sheet row, not an entry: only the sheet's own actions apply.
            has_scripts = False

        can_choose = (
            writable
            and not self._roster_ignored()
            and (not self.state.has_sets or self.selected_set() is not None)
        )
        self.import_button.setEnabled(can_choose)
        self.assign_existing_button.setEnabled(can_choose)
        self.export_view_button.setEnabled(self.table.rowCount() > 0)
        self.reconcile_button.setEnabled(
            has_project and has_roster and not self._roster_ignored()
        )
        self.assign_button.setEnabled(has_scripts)
        self.assign_edit.setEnabled(has_scripts)
        self.exclude_button.setEnabled(has_scripts and writable)
        self.attendance_button.setEnabled(registered)
        self.dismiss_button.setEnabled(bool(entry and entry.status.is_exception))
        self.expelled_button.setEnabled(
            self._can_expel(entry) and writable and bool(self.state.operator)
        )
        # Available with no selection too: it then asks for a Student ID.
        can_mark = (
            writable
            and bool(self.state.operator)
            and has_roster
            and self.state.batch_id is not None
            and not self._roster_ignored()
        )
        if not self.state.operator:
            why = "Set the reviewer's name first (the footer's Reviewer)."
        elif not has_roster or self.state.batch_id is None:
            why = "Import the candidate list and reconcile a batch first."
        else:
            why = "This view is read-only."
        set_available(self.mark_expelled_button, can_mark, why)
        self.inspect_button.setEnabled(self._selected_scan_id() is not None)
        lead = self._selected_lead()
        self.lead_button.setEnabled(lead is not None)
        self.lead_button.setText(
            "Go To Candidate" if lead is not None and lead.scan_id is None else "Inspect Script"
        )

        if entry is not None and entry.resolution is ResolutionState.DISMISSED:
            self.dismiss_button.setText("Put Back On The List")
        else:
            self.dismiss_button.setText("Accept As-Is")

        scan_id = self._selected_scan_id()
        scripts = entry.scripts if entry else ()
        view = (
            next((item for item in scripts if item.script.scan_id == scan_id), None)
            if scan_id is not None
            else None
        )
        # Setting aside is superseded by Keep / Reject; the button remains only
        # to bring back a script an earlier build set aside.
        self.exclude_button.setVisible(view is not None and view.excluded)
        self._refresh_dispositions(entry, view, writable=writable)
        self._refresh_operator_label()

    def _refresh_dispositions(
        self,
        entry: ReconciliationEntry | None,
        view: ScriptView | None,
        *,
        writable: bool,
    ) -> None:
        """Show only the disposition actions that apply to the selected script."""
        count = self.scripts_list.count()
        row = self.scripts_list.currentRow()
        many = count > 1
        for widget in (self.previous_script_button, self.next_script_button):
            widget.setVisible(many)
        self.script_position_label.setVisible(many)
        self.script_position_label.setText(
            f"<b>Script {row + 1} of {count}</b>" if many and row >= 0 else ""
        )
        self.previous_script_button.setEnabled(many and row > 0)
        self.next_script_button.setEnabled(many and 0 <= row < count - 1)

        scan_id = self._selected_scan_id()
        state = self._selected_state()
        facts = self.state.facts.get(scan_id) if scan_id is not None else None
        self.script_facts_label.setText(self._facts_html(facts))
        self.script_facts_label.setVisible(facts is not None)

        can_decide = writable and bool(self.state.operator)
        counted = [item for item in entry.scripts if item.counts_as_a_script] if entry else []
        duplicate = entry is not None and len(counted) > 1
        keepable = duplicate and view is not None and view.counts_as_a_script
        self.keep_button.setVisible(duplicate)
        self.keep_button.setEnabled(keepable and can_decide)
        if duplicate:
            others = len(counted) - 1 if keepable else len(counted)
            self.keep_button.setText(
                f"Keep This Script (reject {others} other{'s' if others != 1 else ''})"
                if keepable
                else "Keep This Script"
            )
        active = state is LifecycleState.ACTIVE and not (view is not None and view.excluded)
        self.exclude_sheet_button.setVisible(state in _EXCLUDABLE)
        self.exclude_sheet_button.setEnabled(can_decide)
        self.expel_button.setVisible(state in _EXCLUDABLE)
        self.expel_button.setEnabled(can_decide)
        self.defer_button.setVisible(active)
        self.defer_button.setEnabled(can_decide)
        restorable = state is not None and _restorable(state)
        awaiting = state is LifecycleState.REJECTED_PENDING_RESCAN
        self.restore_button.setText("Undo Reject" if awaiting else "Restore")
        self.restore_button.setToolTip(
            "Take back the rejection: the sheet is active again, exactly as it "
            "was, and no rescan is expected."
            if awaiting
            else "Return this sheet to active review, exactly as it was. If that "
            "makes a duplicate again, it is reported again."
        )
        self.restore_button.setVisible(restorable)
        self.restore_button.setEnabled(can_decide)
        self.undo_disposition_button.setVisible(self._last_disposition is not None)
        self.undo_disposition_button.setEnabled(can_decide)

        note = ""
        if state is LifecycleState.REJECTED_PENDING_RESCAN:
            note = REJECTED_FOR_RESCAN_GUIDE
        elif state is LifecycleState.SUPERSEDED_BY_REPLACEMENT:
            note = "Replaced by a confirmed rescan; it cannot be kept or restored here."
        elif state is not None and not state.is_result_eligible and not restorable:
            note = "Not active; managed on the Resolve stage under Rejected / Rescan."
        elif facts is not None and facts.replacement_of and state is LifecycleState.ACTIVE:
            note = (
                "This scan is a confirmed rescan: it cannot be rejected or deferred "
                "while that link stands. Keep it, or remove the link on Resolve first."
            )
        elif state is not None and not self.state.operator:
            note = "Set a reviewer name (File > Settings > Reviewer) to record a disposition."
        self.disposition_note_label.setText(html.escape(note))
        self.disposition_note_label.setVisible(bool(note))

    # ------------------------------------------------------------------
    # Lifetime
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """Wait for every reconciliation and sheet loader this page started."""
        workers = self._workers
        self._worker = None
        self._workers = []
        for worker in workers:
            if worker.isRunning():
                worker.wait(5000)
        self.inspector.shutdown()

    def closeEvent(self, event: object) -> None:
        """Join the workers before the page goes away."""
        self.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]


class ExclusionDialog(QDialog):
    """Ask why a sheet is rejected / excluded: a reason and an optional note."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("exclusionDialog")
        self.setWindowTitle("Reject / Exclude Sheet")
        layout = QVBoxLayout(self)
        message = QLabel(text)
        message.setWordWrap(True)
        message.setObjectName("exclusionDialogMessage")
        layout.addWidget(message)
        form = QFormLayout()
        self.reason_combo = QComboBox()
        self.reason_combo.setObjectName("exclusionReasonCombo")
        for reason in EXCLUSION_REASONS:
            self.reason_combo.addItem(reason.label, reason.value)
        form.addRow("Reason", self.reason_combo)
        self.note_edit = QLineEdit()
        self.note_edit.setObjectName("exclusionNoteEdit")
        self.note_edit.setPlaceholderText("Optional note; required for 'Other'.")
        form.addRow("Note", self.note_edit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.confirm_button = buttons.addButton(
            "Reject / Exclude", QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(current_scale().px(520), self.sizeHint().height())

    def values(self) -> tuple[RejectionReason, str]:
        """The chosen reason and note."""
        return RejectionReason(self.reason_combo.currentData()), self.note_edit.text()


def _status_colour(entry: ReconciliationEntry) -> str | None:
    """The status cell's colour, always beside a word - never instead of one.

    Red for a contradiction, amber for something unread or missing, green for
    matched; a decision already recorded is drawn neutral, because it no
    longer needs anybody.
    """
    if entry.resolution is ResolutionState.DEFERRED:
        return Color.STATUS_BUSY  # a disposition, but visibly not a reviewed one
    if entry.status.is_exception and entry.resolution is not ResolutionState.OPEN:
        return Color.TEXT_TERTIARY
    if entry.status in _SERIOUS:
        return Color.STATUS_ERROR
    if entry.status.is_exception:
        return Color.STATUS_BUSY
    if entry.status is ReconciliationStatus.MATCHED:
        return Color.STATUS_READY
    return None


LIST_VISIBLE_ROWS = 4
"""How many rows a detail list shows before it scrolls."""


def _fit_list(widget: QListWidget) -> None:
    """Size a short list to its rows - one to four - rather than a fixed box."""
    px = current_scale().px
    rows = max(1, min(widget.count(), LIST_VISIBLE_ROWS))
    row_height = widget.sizeHintForRow(0) if widget.count() else px(24)
    widget.setFixedHeight(rows * max(row_height, px(20)) + widget.frameWidth() * 2 + px(6))


def _paint_chip(chip: QPushButton, key: str, value: int) -> None:
    """Tint a chip's text by what it counts, and only when it counts something."""
    colour = {
        "matched": Color.STATUS_READY,
        "missing": Color.STATUS_BUSY,
        "unrecognised": Color.STATUS_BUSY,
        "absent": Color.STATUS_ERROR,
        "duplicate": Color.STATUS_ERROR,
        "rejected": Color.TEXT_SECONDARY,
        "expelled": Color.STATUS_ERROR,
        "deferred": Color.STATUS_BUSY,
    }[key]
    chip.setStyleSheet(f"color: {colour};" if value else f"color: {Color.TEXT_TERTIARY};")
    chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)


__all__ = ["AttendancePage", "AttendancePageState", "ExclusionDialog"]
