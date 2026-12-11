"""The Resolve workflow stage: conflict queue and review workspace (Phase 6).

Purpose:
    Put a human in front of every value that decides **which record a sheet
    is** - the student ID, the set code, and sheets that could not be read at
    all - with enough of what the machine saw to decide it properly, and record
    that decision so the final value can always be traced back to a named
    person and a reason.

    An ambiguous or multiply-marked *answer* is not listed here. It is a
    recognition result, it appears in the results and the export as the sheet
    was marked, and nobody has to decide it before the batch can go on. See
    :attr:`~omr_scanner.domain.review.ConflictType.requires_resolution`.

Responsibilities:
    * :class:`ResolvePage` - the queue, the workspace and the actions.

What does NOT belong here:
    * Deciding *what* is a conflict (:mod:`omr_scanner.services.conflict_policy`)
      or *storing* a decision (:mod:`omr_scanner.services.review_store`). This
      page calls those and draws the result; it contains no resolution logic of
      its own, and in particular there is no code path here that writes a
      recognised value anywhere.
    * ``cv2``, ``numpy``, ``omr_scanner.imaging`` or ``omr_scanner.recognition``
      imports - enforced by ``tests/unit/test_architecture.py`` exactly as for
      every other page.

Why the queue holds value objects and pages its reads:
    A ten-thousand-sheet batch can carry thousands of conflicts. The queue
    therefore asks the database for one page at a time, already filtered and
    ordered in SQL, and holds detached
    :class:`~omr_scanner.services.review_store.ConflictRecord` values rather
    than attached ORM rows. Nothing here loads an image for a row that is not
    being looked at: the sheet is fetched by
    :class:`~omr_scanner.gui.review.worker.SheetWorker` only when a conflict is
    selected, and only when that conflict is on a different sheet from the last
    one - so walking a sheet's ten conflicts decodes the image once.
"""

from __future__ import annotations

import contextlib
import html
import logging
import sys
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QKeySequence,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.domain.review import (
    RESOLUTION_TYPES,
    ConflictScope,
    ConflictState,
    ConflictType,
    FieldKind,
    MachineObservation,
    ReasonCode,
    ReviewAction,
    ValueSource,
)
from omr_scanner.domain.scan_lifecycle import (
    FileState,
    LifecycleState,
    RejectionReason,
    RescanCase,
)
from omr_scanner.domain.scan_quality import issue_label
from omr_scanner.domain.scan_sessions import ScanSessionState
from omr_scanner.errors import OMRScannerError
from omr_scanner.gui.error_reporting import report_error
from omr_scanner.gui.file_actions import copy_text, reveal_in_file_manager
from omr_scanner.gui.icons import load_icon
from omr_scanner.gui.pages.base_page import WorkflowPage
from omr_scanner.gui.review import original_overlay
from omr_scanner.gui.review.borderline_dialog import BorderlineDialog
from omr_scanner.gui.review.history_dialog import HistoryDialog
from omr_scanner.gui.review.lanes import (
    bounds_of,
    build_lanes,
    context_bubbles,
    group_bubbles,
)
from omr_scanner.gui.review.live_queue import (
    LiveQueueData,
    LiveQueueReader,
    LiveQueueRequest,
    QueueSummary,
    summary_counts,
)
from omr_scanner.gui.review.marker_placement import MarkerPlacementBar
from omr_scanner.gui.review.operational import (
    ConfirmSuggestionDialog,
    FilePanel,
    SuggestionPanel,
    file_state_text,
    suggestion_details_html,
    suggestion_issue,
)
from omr_scanner.gui.review.provenance_label import ProvenanceLabel
from omr_scanner.gui.review.rescan import (
    LifecycleHistoryDialog,
    NoRescanDialog,
    RejectScanDialog,
    RescanPanel,
    SheetPanel,
)
from omr_scanner.gui.review.worker import (
    ManualRereadWorker,
    MarkerEstimateWorker,
    OriginalImageWorker,
    SheetBundle,
    SheetWorker,
)
from omr_scanner.gui.scan.preview import ScanPreviewView
from omr_scanner.gui.session_context import read_session, session_context_html
from omr_scanner.gui.theme import (
    CANDIDATE_CHOSEN,
    CANDIDATE_MACHINE,
    CANDIDATE_STATE_PROPERTY,
    MIN_TARGET_SIZE,
    VARIANT_PRIMARY,
    VARIANT_PROPERTY,
    Color,
    Spacing,
)
from omr_scanner.gui.ui_scale import scale_layout, scale_widget, set_floor, set_scaled_stylesheet
from omr_scanner.gui.widgets.empty_state import EmptyStateOverlay
from omr_scanner.services import (
    BatchSummary,
    ConflictFilter,
    ConflictOrder,
    ConflictRecord,
    FieldEdit,
    FieldShape,
    MarkerView,
    ReviewError,
    UndoTarget,
    accept_machine_value,
    borderline,
    correct_value,
    count_conflicts_for_scan,
    defer,
    field_shape,
    group_labels,
    history_for,
    intake_decisions,
    join_field_value,
    last_decision,
    last_resolved_sheet,
    list_conflicts,
    load_summary,
    load_template,
    manual_alignment,
    map_canonical_to_source,
    project_sets,
    provenance_for,
    provenance_for_scan,
    quality_decisions,
    reopen,
    resolve_active_template,
    review_store,
    scan_lifecycle,
    scan_sessions,
    scan_source_path,
    session_population,
    session_sheets,
    set_identity,
    split_field_value,
    split_marks,
    undo_decision,
    undo_field_edit,
    undo_resolved_sheet,
)
from omr_scanner.services.field_edit import (
    UNKNOWN_POSITION,
    FieldEditPlan,
    commit_field_edit,
    machine_characters,
    machine_observation_at,
    override_warning_text,
    plan_field_edit,
    validate_field_value,
)
from omr_scanner.services.field_edit import (
    current_field_values as field_values_now,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Collection, Iterator, Sequence

    from omr_scanner.domain.review import Provenance
    from omr_scanner.domain.scan_lifecycle import ReplacementCandidate
    from omr_scanner.domain.scan_quality import ScanQualityAssessment
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.gui.pages.catalog import WorkflowPageSpec
    from omr_scanner.gui.scan.preview import FieldLane
    from omr_scanner.services import (
        BubbleView,
        ProjectDatabase,
        ProjectSession,
    )
    from omr_scanner.services.intake_decisions import FileDecision, PendingFile
    from omr_scanner.services.quality_decisions import QualitySuggestion
    from omr_scanner.services.review_store import SheetUndo
    from omr_scanner.services.scan_lifecycle import ProcessedSheet

_LOGGER = logging.getLogger(__name__)


class _FlagFacts(NamedTuple):
    """The sheet a note is about (exam-day evidence)."""

    scan_id: int
    batch_id: str
    file_name: str
    image_sha256: str
    detail: str

QUEUE_STRETCH = 29
WORKSPACE_STRETCH = 71
"""How the window's width is divided between the queue and the workspace.

Stretch factors, not pixels: the operator resizes the splitter, and the ratio
has to hold at 1366 and at 2560 alike. Just under a third for the queue is
what makes its five columns readable without eliding the conflict type, and
the workspace is where the evidence and the decision live."""

PREVIEW_STRETCH = 70
RESOLUTION_STRETCH = 30
"""How the workspace's height is divided between the sheet and the decision.

The image is what a reviewer decides *from*, so it gets the larger share and
keeps it: the resolution panel is a fixed set of controls, and letting a long
diagnostic paragraph push the preview upward is how the evidence ends up
smaller than the prose about it."""

MACHINE_PANEL_STRETCH = 37
DECISION_PANEL_STRETCH = 63
"""How the resolution row is divided. See :meth:`ResolvePage._build_decision_panel`."""

QUEUE_MIN_WIDTH = 320
WORKSPACE_MIN_WIDTH = 520
PREVIEW_MIN_HEIGHT = 220
RESOLUTION_MIN_HEIGHT = 190
"""Floors, so that dragging a splitter cannot collapse a pane into a sliver.

``RESOLUTION_MIN_HEIGHT`` is measured rather than guessed: the heading, the
value buttons, the reason row, the comparison strip and the action row, at the
spacing this page uses."""

ZOOM_TAB_INDEX = 0
NORMALISED_TAB_INDEX = 1
ORIGINAL_TAB_INDEX = 2
"""The three preview tabs, in the order :meth:`ResolvePage._build_views` adds
them. Named so that "switch to the original scan" does not read as ``2``."""

QUEUE_MIN_SECTION_PX = 56
"""How narrow a queue column may get before it stops being readable at all."""

NOTE_HEIGHT_PX = 30
ACTION_BUTTON_HEIGHT_PX = 32
CHOICE_BUTTON_MIN_WIDTH = 38
CHOICE_BUTTON_HEIGHT = 34
"""Value-button metrics. Large enough to hit repeatedly at speed, small enough
that eleven of them fit a 1366-pixel display beside everything else."""

QUEUE_PANEL_WIDTH = 460
"""The queue's resting width, used only as the ceiling below. The split itself
is a ratio - see :data:`QUEUE_STRETCH`."""

QUEUE_PAGE_SIZE = 500
"""How many conflicts the queue holds at once.

A page rather than the whole batch: thousands of conflicts is a realistic
number, and building thousands of table rows on every filter change is the
difference between a queue that responds and one that stutters. The filters do
the narrowing in SQL; this bounds what reaches Qt."""

WORKER_SHUTDOWN_TIMEOUT_MS = 30_000
"""How long the page waits for the sheet loader when it closes."""

FILTER_ALL = "All"
FILTER_OPEN = "Unresolved"
FILTER_RESOLVED = "Resolved"
FILTER_DEFERRED = "Deferred"
FILTER_WITHDRAWN = "Withdrawn"
FILTER_RESCAN = "Rejected / Rescan"
"""The queue view listing Reject & Rescan cases instead of conflicts.

Part of the ordinary status filter rather than a panel of its own: the same
queue, the same search box, the same Ctrl+Up / Ctrl+Down - which here walk the
cases still awaiting a rescan, passing over the completed ones."""

FILTER_SUGGESTED = "Suggested rescans"
"""The quality decision layer's unanswered *rescan required* suggestions
(0.1.1 revised phase 8): confirm (a named rejection) or dismiss each."""

FILTER_FILES = "Files awaiting decision"
"""Held, unreadable and unsupported intake files of the scan session (revised
phase 8): release, read again or dismiss each - the intake service's options."""

FILTER_SHEETS = "All processed sheets"
ORDER_WORST_FIRST = "Worst first"
ORDER_STUDENT_ID = "Student ID"
ID_COLUMN = 1
"""The queue column holding the Student ID read from the sheet."""
"""The inspection view: every read sheet of the batch, conflict or not.

The way to a sheet recognition had no doubt about, so it can be rejected when
the paper says otherwise. It lists sheets, not problems: nothing in it counts
as unresolved, and unresolved navigation does not walk it."""

REJECT_KEY = Qt.Key.Key_R

ACCEPT_ALL_TOOLTIP = (
    "Operator override: accept what the machine read for every open conflict of "
    "this scan session, so it can be closed and results calculated without "
    "reviewing each one. Recorded against your name; each can be reopened."
)
"""The key that opens *Reject / Rescan* for the sheet being reviewed. Free on
this page: digits choose values, ``B`` blank, ``D`` defer, ``E`` edit."""

_STATE_FILTERS: dict[str, tuple[ConflictState, ...]] = {
    FILTER_OPEN: (ConflictState.OPEN,),
    FILTER_RESOLVED: (ConflictState.RESOLVED,),
    FILTER_DEFERRED: (ConflictState.DEFERRED,),
    FILTER_WITHDRAWN: (ConflictState.WITHDRAWN,),
}
"""``FILTER_ALL`` is absent on purpose: "no filter" is the absence of an entry,
so a state added later cannot be quietly left out of the unfiltered view."""

ALL_TYPES = "All types"
ALL_BATCHES = "All batches of the session"
ALL_SOURCES = "All sources"

LIVE_MIN_INTERVAL_S = 2.0
"""A live queue refresh is asked for at most this often while counts keep changing."""

_UNREAD: object = object()
"""Marks a value a caller did not read (so the page reads it itself)."""

QUEUE_SIGNATURE_FIELDS = ("conflicts", "rescans", "outstanding_suggestions", "pending_decisions")
"""What a session snapshot must change in for an open Resolve queue to re-read
itself while scanning continues (revised phase 8) - plus the partition."""

_STATE_COLORS: dict[ConflictState, QColor] = {
    ConflictState.OPEN: QColor(255, 244, 214),
    ConflictState.RESOLVED: QColor(226, 245, 229),
    ConflictState.DEFERRED: QColor(226, 236, 250),
    ConflictState.WITHDRAWN: QColor(238, 238, 238),
}

_RESCAN_PENDING_COLOR = QColor(252, 226, 224)
_RESCAN_DONE_COLOR = QColor(238, 238, 238)
"""Row tints in the Rejected / Rescan view - the third way of saying what the
State column already says in words and a glyph."""

SHEET_CONTINUATION = "⤷"
"""Drawn instead of the file name on a sheet's second and later queue rows.

Eight identical file names in a column read as eight unrelated problems. One
name, then seven continuations, reads as one script with eight things wrong -
which is what it is, and what decides how the operator works it. The full name
stays in every cell's tooltip."""

BLANK_BUTTON_TEXT = "Blank"
"""What the "no mark here" button says.

The word, not ``(blank)``: the parenthesised form reads as an absence of a
choice in a row of digits, and it is a choice. The stored value is still the
empty string and :data:`BLANK_CHOICE` is still the internal name, so nothing
downstream is affected by the wording."""

BLANK_CHOICE = "(blank)"
"""The label for "this position carries no mark".

A real choice, not the absence of one: a reviewer deciding that a candidate
left a question empty is making a decision, and it has to be recordable."""

BLANK_KEY = Qt.Key.Key_B
"""The key that chooses "no mark here" when a numeric position is active.

``B`` for blank. Deliberately not the space bar, which every Qt widget on the
page already uses for something, and not ``0`` - a roll-number column has a
zero, and a reviewer who meant the digit must never get the blank."""


FIELD_EDIT_APPLY_TEXT = "Apply"
"""The whole-field editor's commit button, when nothing it writes overrides a
confident reading. It reads "Apply override..." when something does."""


@dataclass
class ResolvePageState:
    """Everything the page knows that is not a widget.

    Attributes:
        session: The open project, or ``None``.
        batch_id: The batch being reviewed, or ``None``.
        template: The template that batch was read with.
        conflicts: The current queue page, in display order.
        reviewer: Who is reviewing - supplied by the main window from the
            application configuration, and required before any decision.
        bundle: The sheet currently loaded into the workspace.
        sheet_conflicts: Every conflict on the loaded sheet, whatever its
            state and whatever the queue filters say. The queue is what a
            reviewer is working through; this is what the *page* is showing,
            and a position filtered out of the queue is still a position on the
            paper that somebody has to be told about.
        sheet_provenance: Where each of those conflicts' values currently comes
            from, keyed by conflict id. Read once per refresh so the overlay
            does not ask the database per lane.
        redo: Decisions taken back in this sitting, newest last, ready to be
            re-issued. Session-only on purpose: re-deciding writes a new
            decision to the ledger, so a redo stack that survived a restart
            would offer to repeat commands whose context nobody remembers.
        auto_advance: Whether resolving the active conflict moves to the next
            unresolved one by itself.
        pending: ``conflict_id -> value`` for the choices the reviewer has made
            and not yet committed. ``""`` is a real choice - *this position is
            blank* - so membership, not truthiness, is what "picked" means.

            Nothing is written while this holds anything. It exists so that
            choosing a value and committing it are two separate acts: the
            reviewer picks, sees the ring land on the bubble they meant, and
            then commits. A **map** rather than one value because a whole-field
            edit stages every position it will change at once, and all of them
            have to be visible on the sheet before any of them is written.
        editing_field: The field the whole-field editor is open on, or
            ``None``. Held so that the editor survives the refreshes a
            selection change causes.
        editing_scan_id: The sheet it was opened on. Moving to another sheet
            closes it, so a value typed for one script is never applied to the
            next.
        editing_kind: Which identity field that is - the Student ID or the
            set code - so an override is recorded against the field being
            edited, not against whichever record happens to be selected.
        last_field_edit: The most recent whole-field correction, so undo can
            take back the operator's *action* rather than the last of the
            several positions it happened to write.
        rescan_cases: The *Rejected / Rescan* view's rows, when it is shown.
        rescan_candidates: Possible rescans per outstanding case, read once
            with the view.
        showing_replacement: Whether the image view shows a completed case's
            replacement rather than its rejected original.
    """

    session: ProjectSession | None = None
    batch_id: str | None = None
    template: OmrTemplate | None = None
    conflicts: list[ConflictRecord] = field(default_factory=list)
    reviewer: str = ""
    bundle: SheetBundle | None = None
    sheet_conflicts: list[ConflictRecord] = field(default_factory=list)
    sheet_provenance: dict[int, Provenance] = field(default_factory=dict)
    redo: list[UndoTarget] = field(default_factory=list)
    auto_advance: bool = True
    pending: dict[int, str] = field(default_factory=dict)
    editing_field: FieldShape | None = None
    editing_scan_id: int | None = None
    editing_kind: FieldKind | None = None
    last_field_edit: FieldEdit | None = None
    rescan_cases: list[RescanCase] = field(default_factory=list)
    sheet_rows: list[ProcessedSheet] = field(default_factory=list)
    rescan_candidates: dict[int, tuple[ReplacementCandidate, ...]] = field(
        default_factory=dict
    )
    showing_replacement: bool = False
    scan_session_id: str = ""
    """The scan session the queue belongs to (revised phase 8)."""
    suggestions: list[QualitySuggestion] = field(default_factory=list)
    """The *Suggested rescans* view's rows."""
    pending_files: list[PendingFile] = field(default_factory=list)
    """The *Files awaiting decision* view's rows."""
    live: bool = False
    """Whether session snapshots arrive for this session (continuous scanning):
    the queue then refreshes itself as conflicts and suggestions appear."""


class ResolvePage(WorkflowPage):
    """Review and resolve what recognition could not decide.

    Signals:
        conflict_selected: ``int`` conflict id whenever the shown conflict
            changes; ``-1`` when the selection is cleared.
        sheet_ready: emitted once a selected conflict's sheet has finished
            loading. GUI tests wait on this instead of sleeping.
        resolution_recorded: ``int`` conflict id after a decision is stored,
            taken back, or made again - anything that changes what a value is.
        auto_advance_changed: ``bool`` when the reviewer turns auto-advance on
            or off, so the window can remember it in their own settings. The
            page never writes a configuration file itself.
        lifecycle_changed: ``int`` scan id after a Reject & Rescan action -
            reject, undo, replacement confirmed or removed - so the window can
            tell the Attendance, Results and Reports stages to re-read.
        rescan_import_requested: ``(batch id, [paths])`` when the operator
            asks to read rescan files into this batch. The window routes it to
            the Scan stage, which owns processing.

    Args:
        spec: The "resolve" workflow stage description.
        parent: Optional Qt parent.
    """

    conflict_selected = Signal(int)
    sheet_ready = Signal()
    resolution_recorded = Signal(int)
    auto_advance_changed = Signal(bool)
    lifecycle_changed = Signal(int)
    rescan_import_requested = Signal(str, list)
    manual_alignment_applied = Signal(int)
    """A sheet was re-read with operator-placed markers (its scan id)."""

    def __init__(self, spec: WorkflowPageSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent, expand=True, show_summary=False, compact=True)
        self.setObjectName("resolvePage")
        set_scaled_stylesheet(self, "template_designer", "resolve_stage")

        self.state = ResolvePageState()
        self._worker: SheetWorker | OriginalImageWorker | None = None
        self._workers: list[
            SheetWorker | OriginalImageWorker | MarkerEstimateWorker | ManualRereadWorker
        ] = []
        self._estimated_point: tuple[float, float] | None = None
        # The file the newest sheet loader was started for: a bundle for any
        # other file is stale and is not drawn.
        self._loading_path: Path | None = None
        self._loaded_scan_id: int | None = None
        self._overlay_conflict: ConflictRecord | None = None
        """The conflict the views were last drawn for; an overlay toggle redraws it."""
        self._suppress_selection = False
        self._batch_unresolved = 0
        self._preferred_tab = ZOOM_TAB_INDEX
        self._suppress_tab_memory = False
        self._live_signature: tuple[object, ...] | None = None
        self._live_dirty = False
        self._live_generation = 0
        self._last_live_request = 0.0
        self.last_live_read_ms = 0.0
        """How long the last live read took in its thread - evidence."""
        self._live_reader = LiveQueueReader(self)
        self._live_reader.ready.connect(self._apply_live)
        self._undo_key: object = None
        self._undo_target: UndoTarget | None = None
        self._undo_sheet: SheetUndo | None = None
        """The last undo lookups and the ledger state they were read at -
        see ``_refresh_undo_controls``."""

        # Ratios rather than pixel sizes, and floors rather than nothing: the
        # proportion has to survive a 1366-pixel laptop and a 2560-pixel
        # desktop, and neither pane may be dragged into a sliver the operator
        # then has to fish back out.
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setObjectName("resolveMainSplitter")
        self.main_splitter.setChildrenCollapsible(False)
        queue_panel = self._build_queue_panel()
        set_floor(queue_panel, minimum_width=QUEUE_MIN_WIDTH)
        workspace = self._build_workspace()
        set_floor(workspace, minimum_width=WORKSPACE_MIN_WIDTH)
        self.main_splitter.addWidget(queue_panel)
        self.main_splitter.addWidget(workspace)
        self.main_splitter.setStretchFactor(0, QUEUE_STRETCH)
        self.main_splitter.setStretchFactor(1, WORKSPACE_STRETCH)
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        self.body.addWidget(self.main_splitter, stretch=1)
        self._splitters_adjusted = False

        self._install_shortcuts()
        self._refresh_controls()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_queue_panel(self) -> QWidget:
        """Build the left-hand queue, its filters and the batch summary."""
        panel = QWidget()
        panel.setObjectName("conflictQueuePanel")
        scale_widget(panel, maximum_width=QUEUE_PANEL_WIDTH + 200)
        layout = QVBoxLayout(panel)
        scale_layout(layout, margins=(0, 0, 6, 0), spacing=6)

        self.batch_label = QLabel("No batch selected")
        self.batch_label.setObjectName("reviewBatchLabel")
        self.batch_label.setWordWrap(True)
        layout.addWidget(self.batch_label)

        filters = QWidget()
        filter_layout = QHBoxLayout(filters)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(filter_layout, spacing=Spacing.XS)

        # Labelled, on one row. Two bare combo boxes reading "Unresolved" and
        # "All types" look like values of something unnamed; an operator should
        # not have to open one to find out what it filters.
        filter_layout.addWidget(QLabel("Status"))
        self.state_filter = QComboBox()
        self.state_filter.setObjectName("conflictStateFilter")
        self.state_filter.setAccessibleName("Status filter")
        self.state_filter.addItems(
            [
                FILTER_OPEN,
                FILTER_ALL,
                FILTER_RESOLVED,
                FILTER_DEFERRED,
                FILTER_WITHDRAWN,
                FILTER_RESCAN,
                FILTER_SHEETS,
                FILTER_SUGGESTED,
                FILTER_FILES,
            ]
        )
        self.state_filter.setToolTip(
            "Show conflicts in this review state - or, under Rejected / Rescan, "
            "the sheets rejected as unusable and their rescans"
        )
        self.state_filter.currentIndexChanged.connect(self.refresh_queue)
        filter_layout.addWidget(self.state_filter, stretch=1)

        filter_layout.addWidget(QLabel("Type"))
        self.type_filter = QComboBox()
        self.type_filter.setObjectName("conflictTypeFilter")
        self.type_filter.setAccessibleName("Conflict type filter")
        self.type_filter.addItem(ALL_TYPES, userData="")
        # Only the types this stage can actually hold. Offering "Multiple
        # answers marked" in a queue that never contains one would advertise a
        # filter that always returns nothing.
        for conflict_type in RESOLUTION_TYPES:
            self.type_filter.addItem(conflict_type.label, userData=conflict_type.value)
        self.type_filter.setToolTip("Show only one kind of conflict")
        self.type_filter.currentIndexChanged.connect(self.refresh_queue)
        filter_layout.addWidget(self.type_filter, stretch=1)
        layout.addWidget(filters)

        # A diagnostic view (0.1.1 phase 4): which batch a sheet was read in.
        # It narrows what is listed only - the queue is the session's, and a
        # duplicate-ID group spans every batch it spans whatever is selected.
        batch_row = QHBoxLayout()
        batch_row.setContentsMargins(0, 0, 0, 0)
        batch_row.addWidget(QLabel("Batch"))
        self.batch_filter = QComboBox()
        self.batch_filter.setObjectName("conflictBatchFilter")
        self.batch_filter.setAccessibleName("Batch filter")
        self.batch_filter.addItem(ALL_BATCHES, userData="")
        self.batch_filter.setToolTip(
            "Diagnostic view: show only sheets read in one batch of the scan session"
        )
        self.batch_filter.currentIndexChanged.connect(self.refresh_queue)
        batch_row.addWidget(self.batch_filter, stretch=1)
        # Which scanner a sheet arrived from (revised phase 8) - a view of the
        # session's queue, never its scope. Shown only for a session that has
        # intake sources, so a finite project's queue looks as it did.
        self.source_filter_label = QLabel("Source")
        batch_row.addWidget(self.source_filter_label)
        self.source_filter = QComboBox()
        self.source_filter.setObjectName("conflictSourceFilter")
        self.source_filter.addItem(ALL_SOURCES, userData="")
        self.source_filter.setToolTip(
            "Show only sheets that arrived through one scanner source. The queue stays the "
            "scan session's: this narrows what is listed, nothing else."
        )
        self.source_filter.currentIndexChanged.connect(self.refresh_queue)
        batch_row.addWidget(self.source_filter, stretch=1)
        self.source_filter_label.setVisible(False)
        self.source_filter.setVisible(False)
        # Optional checking: values decided close to a
        # threshold are listed on request, never queued unless ticked.
        self.borderline_button = QPushButton("Borderline...")
        self.borderline_button.setObjectName("borderlineButton")
        scale_widget(self.borderline_button, minimum_height=MIN_TARGET_SIZE)
        self.borderline_button.setToolTip(
            "List answers, Student ID and set-code positions read close to a threshold, "
            "and sheets whose printing was nearly far enough off its markers to be "
            "re-registered; add the ones you want to check to this queue"
        )
        self.borderline_button.clicked.connect(self.show_borderline)
        batch_row.addWidget(self.borderline_button)
        layout.addLayout(batch_row)

        self.search_box = QLineEdit()
        self.search_box.setObjectName("conflictSearchBox")
        self.search_box.setPlaceholderText("Search by student ID or file name...")
        self.search_box.setClearButtonEnabled(True)
        # `editingFinished` rather than `textChanged`: a query per keystroke
        # would re-run a filtered query over thousands of rows on every letter.
        self.search_box.editingFinished.connect(self.refresh_queue)
        self.search_box.returnPressed.connect(self.refresh_queue)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        scale_layout(search_row, spacing=Spacing.XS)
        search_row.addWidget(self.search_box, stretch=1)
        search_row.addWidget(QLabel("Sort"))
        # Which sheets come first. The queue stays sheet by sheet either way;
        # by Student ID is for working through a pile of paper in roll order.
        self.order_combo = QComboBox()
        self.order_combo.setObjectName("conflictOrderCombo")
        self.order_combo.setAccessibleName("Sort order")
        self.order_combo.addItem(ORDER_WORST_FIRST, userData=ConflictOrder.WORST_SHEET_FIRST.value)
        self.order_combo.addItem(ORDER_STUDENT_ID, userData=ConflictOrder.STUDENT_ID.value)
        self.order_combo.setToolTip(
            "Worst sheet first, or by the Student ID read from each sheet (sheets "
            "without one last). Clicking the Student ID column header switches too."
        )
        self.order_combo.currentIndexChanged.connect(self._on_order_changed)
        search_row.addWidget(self.order_combo)
        layout.addLayout(search_row)

        # Four columns, not five. "Field" and "Conflict" were two narrow
        # columns whose text was elided in both - "Student ID - ..." beside
        # "Student ID ..." - which is two truncations of one fact. Joined, the
        # row reads as a sentence: *Student ID - position 5 - More than one
        # mark*, and there is room for it.
        self.queue_table = QTableWidget(0, 4)
        self.queue_table.setObjectName("conflictQueueTable")
        self.queue_table.setHorizontalHeaderLabels(
            ["Sheet", "Student ID", "Issue", "State"]
        )
        self.queue_table.verticalHeader().setVisible(False)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.queue_table.setWordWrap(False)
        self.queue_table.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        # Every column is given a mode, because Qt's default - an equal fixed
        # width for each - put the five of them past the panel's edge and left
        # the **State** column off-screen behind a horizontal scrollbar. A
        # reviewer cannot use a state cue they have to scroll to find.
        #
        # Only the two short columns take their own width: the identifier,
        # which is what a reviewer searches by, and the state, which is the
        # cue this column exists for. The file name, the field and the
        # conflict type share what is left and elide - all three are long, all
        # three repeat down the column, and all three are shown in full in the
        # workspace the moment a row is selected. Sizing any of them to content
        # is what pushed the state off the edge.
        header = self.queue_table.horizontalHeader()
        for column, mode in (
            (0, QHeaderView.ResizeMode.Stretch),
            (1, QHeaderView.ResizeMode.ResizeToContents),
            (2, QHeaderView.ResizeMode.Stretch),
            (3, QHeaderView.ResizeMode.ResizeToContents),
        ):
            header.setSectionResizeMode(column, mode)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(QUEUE_MIN_SECTION_PX)
        self.queue_table.itemSelectionChanged.connect(self._on_queue_selection_changed)
        header.sectionClicked.connect(self._on_queue_header_clicked)
        # Right-click a row: copy the scan's file name or path, or show it in
        # Explorer - to find the paper sheet, rescan it, or send it on.
        self.queue_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.queue_table.customContextMenuRequested.connect(self._on_queue_context_menu)
        layout.addWidget(self.queue_table, stretch=1)
        self.queue_empty_state = EmptyStateOverlay(
            self.queue_table, self._empty_queue_message, self._on_empty_state_link
        )

        # Two lines, not six. The counters an operator watches go on the first;
        # the per-type breakdown, which is a report rather than a control, goes
        # on the second in smaller type. This is a workstation, not a
        # dashboard - the queue above is what the space belongs to.
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("reviewSummaryLabel")
        self.summary_label.setTextFormat(Qt.TextFormat.RichText)
        # A live session adds suggested-rescan and waiting-file counts: wrap
        # rather than clip them in a narrow queue column (revised phase 8).
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.summary_breakdown = QLabel("")
        self.summary_breakdown.setObjectName("reviewSummaryBreakdown")
        self.summary_breakdown.setWordWrap(True)
        self.summary_breakdown.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.summary_breakdown)

        self.navigation_note = QLabel("")
        self.navigation_note.setObjectName("queueNavigationNote")
        self.navigation_note.setStyleSheet(f"color: {Color.STATUS_BUSY};")
        self.navigation_note.setVisible(False)
        layout.addWidget(self.navigation_note)
        return panel

    def _build_workspace(self) -> QWidget:
        """Build the right-hand review workspace."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=4)

        layout.addWidget(self._build_toolbar())

        # Says in words, above the image, when the sheet on screen is a
        # rejected one - never left to a colour or to the queue beside it.
        self.lifecycle_banner = QLabel("")
        self.lifecycle_banner.setObjectName("lifecycleBanner")
        self.lifecycle_banner.setTextFormat(Qt.TextFormat.RichText)
        self.lifecycle_banner.setWordWrap(True)
        self.lifecycle_banner.setVisible(False)
        layout.addWidget(self.lifecycle_banner)

        # Where the sheet on screen came from (revised phase 8): scanner,
        # batch, the operator's own file name, arrival - so a duplicate across
        # two scanners reads as two sheets from two places, not two ids. It sits
        # beside the evidence tabs, so the decision panel loses no height, and
        # shortens to the room the tabs leave - never widening the page.
        self.provenance_context_label = ProvenanceLabel()
        self.provenance_context_label.setVisible(False)
        self._provenance_names = ("", "")  # (stored copy, arrived as)

        self.workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter.setObjectName("resolveWorkspaceSplitter")
        self.workspace_splitter.setChildrenCollapsible(False)
        views = self._build_views()
        self.view_tabs.setCornerWidget(self.provenance_context_label, Qt.Corner.TopRightCorner)
        set_floor(views, minimum_height=PREVIEW_MIN_HEIGHT)
        # The conflict decision panel, or - for a Rejected / Rescan case - the
        # case panel, in the same place and at the same size.
        self.decision_stack = QStackedWidget()
        self.decision_stack.setObjectName("resolveDecisionStack")
        self.decision_stack.addWidget(self._build_decision_panel())
        self.rescan_panel = RescanPanel()
        self.rescan_panel.use_replacement.connect(self.confirm_replacement_for_case)
        self.rescan_panel.undo_requested.connect(self.undo_reject_for_case)
        self.rescan_panel.no_rescan_requested.connect(self.prompt_no_rescan_for_case)
        self.rescan_panel.unlink_requested.connect(self.remove_replacement_for_case)
        self.rescan_panel.import_requested.connect(self.prompt_import_rescan)
        self.rescan_panel.compare_toggled.connect(self.show_replacement_image)
        self.rescan_panel.history_requested.connect(self.show_case_history)
        self.rescan_panel.show_all_button.toggled.connect(self._on_show_all_scans)
        self.rescan_panel.search_changed.connect(self._on_association_search)
        self.decision_stack.addWidget(self.rescan_panel)
        self.sheet_panel = SheetPanel()
        self.sheet_panel.reject_requested.connect(self.prompt_reject_current_sheet)
        self.decision_stack.addWidget(self.sheet_panel)
        self.suggestion_panel = SuggestionPanel()
        self.suggestion_panel.confirm_requested.connect(self.prompt_confirm_suggestion)
        self.suggestion_panel.dismiss_requested.connect(self.prompt_dismiss_suggestion)
        self.decision_stack.addWidget(self.suggestion_panel)
        self.file_panel = FilePanel()
        self.file_panel.decision_requested.connect(self.prompt_decide_file)
        self.decision_stack.addWidget(self.file_panel)
        decisions = self.decision_stack
        set_floor(decisions, minimum_height=RESOLUTION_MIN_HEIGHT)
        self.workspace_splitter.addWidget(views)
        self.workspace_splitter.addWidget(decisions)
        self.workspace_splitter.setStretchFactor(0, PREVIEW_STRETCH)
        self.workspace_splitter.setStretchFactor(1, RESOLUTION_STRETCH)
        self.workspace_splitter.splitterMoved.connect(self._on_splitter_moved)
        layout.addWidget(self.workspace_splitter, stretch=1)
        return container

    def _on_splitter_moved(self, *_args: int) -> None:
        """Stop imposing the default proportions once the operator sets their own."""
        self._splitters_adjusted = True

    def _apply_split_ratios(self) -> None:
        """Divide the window in the proportions this stage is designed around.

        Applied on every resize **until the operator drags a splitter**, after
        which their sizes are theirs and a window resize must not take them
        back.

        Done here rather than left to ``setStretchFactor`` alone because a
        stretch factor governs how *extra* space is shared, not what the panes
        start at - and the starting point came from size hints, which handed
        the queue a third more width than the design calls for. Setting the
        sizes against a viewport that exists is the difference between a ratio
        that is documented and one that is true.
        """
        if self._splitters_adjusted:
            return
        for splitter, ratios in (
            (self.main_splitter, (QUEUE_STRETCH, WORKSPACE_STRETCH)),
            (self.workspace_splitter, (PREVIEW_STRETCH, RESOLUTION_STRETCH)),
        ):
            extent = (
                splitter.width()
                if splitter.orientation() is Qt.Orientation.Horizontal
                else splitter.height()
            )
            if extent <= 0:
                continue
            total = sum(ratios)
            splitter.setSizes([round(extent * share / total) for share in ratios])

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the designed proportions as the window changes size."""
        super().resizeEvent(event)
        self._apply_split_ratios()

    def showEvent(self, event: QShowEvent) -> None:
        """Apply the proportions once the page has a real size."""
        super().showEvent(event)
        self._apply_split_ratios()
        # A queue that changed while another stage was on screen catches up
        # now (revised phase 8).
        self._catch_up_on_show()

    def _build_toolbar(self) -> QToolBar:
        """Build the undo, navigation and zoom toolbar above the views.

        The two curved arrows in the previous build were **not** undo and redo,
        despite looking exactly like them: they were bound to "previous
        conflict" and "next conflict", so the one control an operator would
        reach for to take a mistaken correction back moved the selection
        instead. They now mean what they look like, and navigation wears
        chevrons.
        """
        toolbar = QToolBar("Review")
        toolbar.setObjectName("reviewToolbar")
        scale_widget(toolbar, icon_size=18)
        toolbar.setMovable(False)

        self.undo_action = QAction(load_icon("undo-2"), "Undo decision", self)
        self.undo_action.setObjectName("undoDecisionButton")
        self.undo_action.triggered.connect(self.undo_last_decision)
        toolbar.addAction(self.undo_action)

        self.redo_action = QAction(load_icon("redo-2"), "Redo decision", self)
        self.redo_action.setObjectName("redoDecisionButton")
        self.redo_action.triggered.connect(self.redo_last_decision)
        toolbar.addAction(self.redo_action)

        self.undo_sheet_action = QAction(
            load_icon("rotate-ccw"), "Undo resolved sheet", self
        )
        self.undo_sheet_action.setObjectName("undoResolvedSheetButton")
        self.undo_sheet_action.triggered.connect(self.undo_last_resolved_sheet)
        toolbar.addAction(self.undo_sheet_action)
        toolbar.addSeparator()

        self.previous_action = QAction(load_icon("chevron-left"), "Previous", self)
        self.previous_action.setObjectName("previousConflictButton")
        self.previous_action.setToolTip("Previous conflict (Left arrow)")
        self.previous_action.triggered.connect(self.select_previous)
        toolbar.addAction(self.previous_action)

        self.next_action = QAction(load_icon("chevron-right"), "Next", self)
        self.next_action.setObjectName("nextConflictButton")
        self.next_action.setToolTip("Next conflict (Right arrow)")
        self.next_action.triggered.connect(self.select_next)
        toolbar.addAction(self.next_action)

        self.previous_open_action = QAction(
            load_icon("circle-dot"), "Previous unresolved", self
        )
        self.previous_open_action.setObjectName("previousUnresolvedConflictButton")
        self.previous_open_action.setToolTip(
            "Back to the previous conflict nobody has decided in this view "
            "(Ctrl+Up or Shift+Enter)"
        )
        self.previous_open_action.triggered.connect(self.select_previous_unresolved)
        toolbar.addAction(self.previous_open_action)

        self.next_open_action = QAction(load_icon("list-checks"), "Next unresolved", self)
        self.next_open_action.setObjectName("nextUnresolvedConflictButton")
        self.next_open_action.setToolTip(
            "Skip to the next conflict nobody has decided in this view "
            "(Ctrl+Down or Ctrl+Enter)"
        )
        self.next_open_action.triggered.connect(self.select_next_unresolved)
        toolbar.addAction(self.next_open_action)

        self.auto_advance_action = QAction(load_icon("check-check"), "Auto-advance", self)
        self.auto_advance_action.setObjectName("autoAdvanceToggle")
        self.auto_advance_action.setCheckable(True)
        self.auto_advance_action.setChecked(self.state.auto_advance)
        self.auto_advance_action.setToolTip(
            "Move to the next unresolved conflict as soon as this one is decided"
        )
        self.auto_advance_action.toggled.connect(self._on_auto_advance_toggled)
        toolbar.addAction(self.auto_advance_action)
        toolbar.addSeparator()

        self.zoom_out_action = QAction(load_icon("zoom-out"), "Zoom Out", self)
        self.zoom_out_action.setObjectName("reviewZoomOutButton")
        self.zoom_out_action.setToolTip("Zoom the visible view out")
        self.zoom_out_action.triggered.connect(lambda: self._current_view().zoom_out())
        toolbar.addAction(self.zoom_out_action)

        self.zoom_in_action = QAction(load_icon("zoom-in"), "Zoom In", self)
        self.zoom_in_action.setObjectName("reviewZoomInButton")
        self.zoom_in_action.setToolTip("Zoom the visible view in")
        self.zoom_in_action.triggered.connect(lambda: self._current_view().zoom_in())
        toolbar.addAction(self.zoom_in_action)

        self.fit_action = QAction(load_icon("maximize"), "Fit", self)
        self.fit_action.setObjectName("reviewFitButton")
        self.fit_action.setToolTip("Fit the whole sheet in the visible view")
        self.fit_action.triggered.connect(lambda: self._current_view().fit_to_window())
        toolbar.addAction(self.fit_action)

        self.recentre_action = QAction(load_icon("scan"), "Re-centre", self)
        self.recentre_action.setObjectName("reviewRecentreButton")
        self.recentre_action.setToolTip("Return the zoomed view to the disputed field")
        self.recentre_action.setToolTip(
            "Frame the disputed position again, with its neighbouring columns"
        )
        self.recentre_action.triggered.connect(self._focus_zoom_on_conflict)
        toolbar.addAction(self.recentre_action)
        toolbar.addSeparator()

        self.history_button = QPushButton(load_icon("file-text"), "History...")
        self.history_button.setObjectName("conflictHistoryButton")
        self.history_button.setToolTip("Every decision recorded for this conflict")
        self.history_button.clicked.connect(self.show_history)
        toolbar.addWidget(self.history_button)

        # A sheet action, like the field editors: the scan on screen is
        # unusable, whichever of its conflicts is selected.
        self.reject_button = QPushButton(load_icon("triangle-alert"), "Reject / Rescan...")
        self.reject_button.setObjectName("rejectRescanButton")
        self.reject_button.setToolTip(
            "This scan is unusable - folded, clipped, skewed, the wrong page. "
            "Reject it pending a rescan (R). Nothing is deleted."
        )
        self.reject_button.clicked.connect(self.prompt_reject_current_sheet)
        toolbar.addWidget(self.reject_button)

        # Exam-day evidence: a note for the development team,
        # never a change to the reading.
        self.flag_button = QPushButton(load_icon("file-text"), "Flag Sheet...")
        self.flag_button.setObjectName("flagSheetButton")
        self.flag_button.setToolTip(
            "Note this sheet for the development team: checked by hand and correct, "
            "or read wrongly. Changes nothing in the results."
        )
        self.flag_button.clicked.connect(self.prompt_flag_current_sheet)
        toolbar.addWidget(self.flag_button)

        # Operator override: settle every open conflict with what was read,
        # so the session can close and results run without reviewing each.
        self.accept_all_button = QPushButton(load_icon("circle-check"), "Accept All as Read...")
        self.accept_all_button.setObjectName("acceptAllAsReadButton")
        self.accept_all_button.setToolTip(ACCEPT_ALL_TOOLTIP)
        self.accept_all_button.clicked.connect(self.prompt_accept_all_as_read)
        toolbar.addWidget(self.accept_all_button)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)

        self.sheet_progress_label = QLabel("")
        self.sheet_progress_label.setObjectName("sheetConflictProgressLabel")
        self.sheet_progress_label.setTextFormat(Qt.TextFormat.RichText)
        toolbar.addWidget(self.sheet_progress_label)
        return toolbar

    def _build_views(self) -> QWidget:
        """Build the three image views, as tabs.

        Tabs rather than three panes side by side: on a laptop, three images
        across is three unusable thumbnails, and the zoomed field is what a
        reviewer actually decides from. It is therefore first and selected by
        default; the whole sheet and the original are a click away for the
        cases where the surrounding context is the question.
        """
        self.view_tabs = QTabWidget()
        self.view_tabs.setObjectName("reviewViewTabs")

        self.zoom_view = ScanPreviewView()
        self.zoom_view.setObjectName("conflictZoomView")
        self.view_tabs.addTab(self.zoom_view, "Zoomed field")

        self.normalised_view = ScanPreviewView()
        self.normalised_view.setObjectName("normalisedSheetView")
        self.view_tabs.addTab(self.normalised_view, "Normalised sheet")

        original_tab = QWidget()
        original_layout = QVBoxLayout(original_tab)
        original_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(original_layout, spacing=2)
        self.original_view = ScanPreviewView()
        self.original_view.setObjectName("originalSheetView")
        original_layout.addWidget(self.original_view, stretch=1)
        self.original_note = QLabel("")
        self.original_note.setObjectName("originalSheetNote")
        self.original_note.setWordWrap(True)
        original_layout.addWidget(self.original_note)
        # Folded sheets: place (or approve an estimate of) the four alignment
        # markers here and re-read the sheet with them.
        self.marker_bar = MarkerPlacementBar()
        self.marker_bar.points_changed.connect(self._draw_original_overlay)
        self.marker_bar.placing_changed.connect(self._start_from_detected_markers)
        self.marker_bar.estimate_requested.connect(self._estimate_markers)
        self.marker_bar.apply_requested.connect(self._apply_placed_markers)
        self.original_view.clicked_scene_point.connect(self.marker_bar.add_point)
        original_layout.addWidget(self.marker_bar)
        self.view_tabs.addTab(original_tab, "Original scan")

        # What the rectified views draw besides the disputed field: the four
        # alignment markers as detected (and where the template expects
        # them), and every mark the engine read on the sheet - for checking a
        # sheet whose registration or reading looks wrong. Off by default:
        # the disputed group is what a decision is made from.
        overlay_bar = QWidget()
        overlay_bar.setObjectName("reviewOverlayToggles")
        overlay_layout = QHBoxLayout(overlay_bar)
        overlay_layout.setContentsMargins(0, 0, 4, 0)
        scale_layout(overlay_layout, spacing=Spacing.SM)
        self.markers_toggle = QCheckBox("Show markers")
        self.markers_toggle.setObjectName("reviewMarkersToggle")
        self.markers_toggle.setStyleSheet("QCheckBox { font-weight: 600; }")
        self.markers_toggle.setToolTip(
            "Show the alignment markers as detected (green = where expected, red = "
            "displaced) and where the template expects them (blue cross). On the "
            "Original scan tab: the four markers and the orientation mark as the "
            "engine found them, which way up the sheet was, and the template's "
            "bubbles drawn where those markers put them."
        )
        self.all_marks_toggle = QCheckBox("All marks")
        self.all_marks_toggle.setObjectName("reviewAllMarksToggle")
        self.all_marks_toggle.setToolTip(
            "Show every mark the engine read on the sheet, not only the disputed field's"
        )
        for toggle in (self.markers_toggle, self.all_marks_toggle):
            toggle.toggled.connect(self._refresh_view_overlays)
            overlay_layout.addWidget(toggle)
        self.view_tabs.setCornerWidget(overlay_bar, Qt.Corner.TopRightCorner)

        self.view_tabs.currentChanged.connect(self._on_view_tab_changed)
        return self.view_tabs

    def _overlay_bubbles(self, conflict: ConflictRecord) -> tuple[BubbleView, ...]:
        """The disputed group's bubbles, plus every marked bubble when *All marks* is on."""
        group = self._conflict_bubbles(conflict)
        bundle = self.state.bundle
        if not self.all_marks_toggle.isChecked() or bundle is None or bundle.result is None:
            return group
        shown = {(item.zone_id, item.row, item.column) for item in group}
        marked = tuple(
            item
            for item in bundle.result.bubbles
            if item.selected and (item.zone_id, item.row, item.column) not in shown
        )
        return group + marked

    def _apply_rectified_overlay(self, view: ScanPreviewView, conflict: ConflictRecord) -> None:
        """Give one rectified view its zones, bubbles and - if asked - markers."""
        bundle = self.state.bundle
        if bundle is None or bundle.result is None:
            return
        markers_on = self.markers_toggle.isChecked()
        view.set_overlay(
            bundle.result.zones,
            self._overlay_bubbles(conflict),
            bundle.result.markers if markers_on else (),
        )
        # `status_symbols=False`: the `?` beside the bubble the engine
        # nearly chose is what the lane outline replaced. Leaving both
        # on would say the same thing twice, in two places, and point
        # at one bubble of a group the reviewer has to read as a whole.
        view.set_overlay_visible(
            zones=True,
            bubbles=True,
            empty=True,
            markers=markers_on,
            centers=True,
            status_symbols=False,
            # See NEUTRAL_OUTLINE: on this stage amber means "the
            # machine read this mark" and red means "a person decided
            # this", and a zone outlined red because its status is
            # `multiple` would be a third meaning for the same colour
            # inside the same rectangle.
            status_colors=False,
        )

    def _refresh_view_overlays(self) -> None:
        """Redraw the rectified views' overlays after a toggle; no re-read, no re-fit."""
        conflict = self._overlay_conflict
        bundle = self.state.bundle
        if conflict is None or bundle is None or bundle.result is None:
            return
        if bundle.result.preview is None:
            return
        for view in (self.normalised_view, self.zoom_view):
            self._apply_rectified_overlay(view, conflict)
        self._draw_original_overlay()

    def _build_decision_panel(self) -> QWidget:
        """Build the evidence display and the action controls.

        Two logical sections on one surface rather than two boxed panels, and
        split **37/63** rather than evenly. What the machine saw is four short
        facts; what the reviewer does is eleven buttons, a reason, a note, a
        comparison strip and the commit. Giving them half the width each left
        the decision cramped beside a mostly empty box.
        """
        panel = QWidget()
        panel.setObjectName("conflictDecisionPanel")
        layout = QHBoxLayout(panel)
        scale_layout(
            layout,
            margins=(Spacing.SM, Spacing.XS, Spacing.SM, Spacing.XS),
            spacing=Spacing.MD,
        )

        layout.addWidget(self._build_machine_panel(), stretch=MACHINE_PANEL_STRETCH)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setFrameShadow(QFrame.Shadow.Plain)
        layout.addWidget(divider)

        layout.addWidget(self._build_action_box(), stretch=DECISION_PANEL_STRETCH)
        return panel

    def _build_machine_panel(self) -> QWidget:
        """Build the compact statement of what recognition read.

        Four lines a reviewer reads at a glance, and everything else behind
        **Details**. The long paragraph explaining that per-bubble fill scores
        were not kept for this batch is true, is worth having, and is not what
        somebody deciding a digit needs in front of them on every sheet.
        """
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XXS)

        heading = QLabel("MACHINE OBSERVATION")
        heading.setObjectName("resolveSectionHeading")
        layout.addWidget(heading)

        self.machine_summary_label = QLabel("Select a conflict from the queue.")
        self.machine_summary_label.setObjectName("machineSummaryLabel")
        self.machine_summary_label.setWordWrap(True)
        self.machine_summary_label.setTextFormat(Qt.TextFormat.RichText)
        self.machine_summary_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.machine_summary_label)

        self.details_button = QToolButton()
        self.details_button.setObjectName("machineDetailsToggle")
        self.details_button.setText("Details")
        self.details_button.setCheckable(True)
        self.details_button.setArrowType(Qt.ArrowType.DownArrow)
        self.details_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.details_button.setToolTip(
            "Per-bubble fill scores, decision scores and scan-quality findings"
        )
        self.details_button.toggled.connect(self._on_details_toggled)
        layout.addWidget(self.details_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.evidence_label = QLabel("")
        self.evidence_label.setObjectName("machineEvidenceLabel")
        self.evidence_label.setWordWrap(True)
        self.evidence_label.setTextFormat(Qt.TextFormat.RichText)
        self.evidence_label.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Scrolled, because this panel's height is fixed by the splitter and
        # its content is not: a scan-quality finding lists every displaced
        # region, and a group with per-bubble evidence lists a fill score per
        # option. Without this the panel simply stopped mid-sentence - the
        # evidence a reviewer is being asked to decide from, silently cut off.
        self.evidence_scroll = QScrollArea()
        self.evidence_scroll.setObjectName("machineEvidenceScroll")
        self.evidence_scroll.setWidgetResizable(True)
        self.evidence_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.evidence_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.evidence_scroll.setWidget(self.evidence_label)
        self.evidence_scroll.setVisible(False)
        layout.addWidget(self.evidence_scroll, stretch=1)
        layout.addStretch(0)
        return panel

    def _on_details_toggled(self, shown: bool) -> None:
        """Show or hide the full machine evidence."""
        self.evidence_scroll.setVisible(shown)
        self.details_button.setArrowType(
            Qt.ArrowType.UpArrow if shown else Qt.ArrowType.DownArrow
        )

    def _build_action_box(self) -> QWidget:
        """Build the resolution controls - the thing the stage exists for."""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XS)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.choice_heading = QLabel("YOUR DECISION")
        self.choice_heading.setObjectName("resolveSectionHeading")
        self.choice_heading.setWordWrap(False)
        header_layout.addWidget(self.choice_heading, stretch=1)
        # The operator's name is audit metadata, not a decision control. It has
        # to be visible - a reviewer must never record a decision believing
        # somebody else's name is on it - but it does not need a full row of
        # the panel, which is what it had.
        self.reviewer_label = QLabel("")
        self.reviewer_label.setObjectName("resolveOperatorBadge")
        self.reviewer_label.setTextFormat(Qt.TextFormat.RichText)
        header_layout.addWidget(self.reviewer_label, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(header)

        self.choice_row = QWidget()
        self.choice_layout = QHBoxLayout(self.choice_row)
        self.choice_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(self.choice_layout, spacing=Spacing.XS)
        layout.addWidget(self.choice_row)
        self._choice_buttons: list[QPushButton] = []

        # A free-text row for the conflicts whose value is not one of a fixed
        # set of printed symbols - a whole identifier, or a duplicate roll
        # number where the correct answer is a number nobody printed on this
        # sheet. Buttons cannot express those, and offering only "(blank)" for
        # them, as an earlier build did, gives a reviewer no way to say what
        # they mean.
        self.free_value_row = QWidget()
        free_layout = QHBoxLayout(self.free_value_row)
        free_layout.setContentsMargins(0, 0, 0, 0)
        self.free_value_edit = QLineEdit()
        self.free_value_edit.setObjectName("correctedValueEdit")
        self.free_value_edit.setPlaceholderText("Corrected value...")
        self.free_value_edit.returnPressed.connect(self._correct_from_text)
        free_layout.addWidget(self.free_value_edit, stretch=1)
        self.free_value_button = QPushButton("Save value")
        self.free_value_button.setObjectName("saveCorrectedValueButton")
        self.free_value_button.clicked.connect(self._correct_from_text)
        free_layout.addWidget(self.free_value_button)
        layout.addWidget(self.free_value_row)
        self.free_value_row.setVisible(False)

        layout.addWidget(self._build_field_editor())
        layout.addWidget(self._build_reason_row())
        # Slack goes here, between the controls and the commit, so a taller
        # panel gives the reviewer room rather than stretching the buttons.
        layout.addStretch(1)
        layout.addWidget(self._build_provenance_strip())
        layout.addWidget(self._build_button_row())
        return box

    def _build_field_editor(self) -> QWidget:
        """Build the "correct the whole field in one go" control.

        A student who leaves four digits of their roll number blank produces
        four separate position conflicts, and the operator knows the whole
        number - it is written on the script, or the candidate is standing
        there. Making them visit four positions to type four digits, each with
        its own reason, is the workflow this removes.

        An **inline expander**, not a dialog: the sheet stays visible while the
        value is being typed, which is the whole point - the operator is
        reading the number off the paper in the pane above. It occupies one
        line when shut.

        **Sheet actions, not conflict actions.** One small button per identity
        field the sheet carries - Student ID, Set Code - offered whatever
        record is selected, because a field belongs to the sheet: a roll
        number whose conflicts are all settled, or one read confidently with no
        conflict at all, is still one an operator may need to correct.
        """
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.XXS)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        scale_layout(actions, spacing=Spacing.SM)
        self.field_edit_buttons: dict[FieldKind, QToolButton] = {}
        for kind, name in (
            (FieldKind.IDENTIFIER, "editFullFieldButton"),
            (FieldKind.SET_CODE, "editFullSetCodeButton"),
        ):
            button = QToolButton()
            button.setObjectName(name)
            button.setCheckable(True)
            button.setArrowType(Qt.ArrowType.RightArrow)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setText("Edit field...")
            button.toggled.connect(partial(self._on_field_editor_toggled, kind))
            button.setVisible(False)
            actions.addWidget(button)
            self.field_edit_buttons[kind] = button
        actions.addStretch(1)
        layout.addLayout(actions)

        self.field_edit_row = QWidget()
        row = QHBoxLayout(self.field_edit_row)
        row.setContentsMargins(0, 0, 0, 0)
        scale_layout(row, spacing=Spacing.SM)

        self.field_edit_label = QLabel("Correct value")
        row.addWidget(self.field_edit_label)

        self.field_edit_input = QLineEdit()
        self.field_edit_input.setObjectName("fullFieldValueEdit")
        self.field_edit_input.textChanged.connect(self._on_field_edit_typed)
        self.field_edit_input.returnPressed.connect(self.apply_field_edit)
        row.addWidget(self.field_edit_input, stretch=1)

        self.field_edit_status = QLabel("")
        self.field_edit_status.setObjectName("fullFieldStatusLabel")
        self.field_edit_status.setTextFormat(Qt.TextFormat.RichText)
        # Takes its stretch share and no more, so a long preview never squeezes
        # the box being typed into; the full text is also its tooltip.
        self.field_edit_status.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        row.addWidget(self.field_edit_status, stretch=4)

        self.field_edit_apply = QPushButton(FIELD_EDIT_APPLY_TEXT)
        self.field_edit_apply.setObjectName("applyFullFieldButton")
        self.field_edit_apply.setProperty(VARIANT_PROPERTY, VARIANT_PRIMARY)
        self.field_edit_apply.clicked.connect(self.apply_field_edit)
        row.addWidget(self.field_edit_apply)

        self.field_edit_cancel = QPushButton("Cancel")
        self.field_edit_cancel.setObjectName("cancelFullFieldButton")
        self.field_edit_cancel.clicked.connect(self.close_field_editor)
        row.addWidget(self.field_edit_cancel)

        layout.addWidget(self.field_edit_row)
        self.field_edit_row.setVisible(False)
        return holder

    def _build_reason_row(self) -> QWidget:
        """Build the reason and note controls, on one row.

        Both are secondary - they qualify a decision rather than make one - so
        they share a row instead of taking one each. The validation is
        untouched: 'Other' still refuses to commit without an explanation.
        """
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.SM)

        layout.addWidget(QLabel("Reason"))
        self.reason_combo = QComboBox()
        self.reason_combo.setObjectName("correctionReasonCombo")
        self.reason_combo.setAccessibleName("Reason for the correction")
        for code in ReasonCode:
            if code is ReasonCode.MACHINE_CONFIRMED:
                continue  # Recorded automatically when accepting; never chosen.
            self.reason_combo.addItem(code.label, userData=code.value)
        layout.addWidget(self.reason_combo, stretch=3)

        layout.addWidget(QLabel("Note"))
        self.reason_text = QTextEdit()
        self.reason_text.setObjectName("correctionReasonText")
        self.reason_text.setPlaceholderText("Optional; required for 'Other'")
        # One line high. A note is a sentence, not a paragraph, and the three
        # rows this control used to take were three rows the preview did not
        # get. It is still a QTextEdit, so nothing that reads or writes it
        # changes.
        scale_widget(self.reason_text, fixed_height=NOTE_HEIGHT_PX)
        self.reason_text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.reason_text.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        layout.addWidget(self.reason_text, stretch=4)
        return row

    def _build_provenance_strip(self) -> QWidget:
        """Build the machine / manual / effective comparison strip.

        Three columns, always all three, because the question a reviewer is
        answering - *is the value this script will carry the machine's or
        mine?* - has to be answerable by looking at one place. The effective
        column says **Pending** while a choice has been made and not committed,
        so an uncommitted selection is never displayed as a stored result.
        """
        strip = QFrame()
        strip.setObjectName("conflictProvenanceStrip")
        layout = QHBoxLayout(strip)
        scale_layout(
            layout,
            margins=(Spacing.SM, Spacing.XXS, Spacing.SM, Spacing.XXS),
            spacing=Spacing.MD,
        )

        self.summary_machine = QLabel("")
        self.summary_machine.setObjectName("provenanceMachineValue")
        self.summary_manual = QLabel("")
        self.summary_manual.setObjectName("provenanceManualValue")
        self.summary_effective = QLabel("")
        self.summary_effective.setObjectName("provenanceEffectiveValue")
        for label in (self.summary_machine, self.summary_manual, self.summary_effective):
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(False)
            layout.addWidget(label, stretch=1)
        return strip

    def _build_button_row(self) -> QWidget:
        """Build the primary and secondary actions.

        State-aware, and only ever showing what can be done now. An unresolved
        conflict offers a commit and a deferral; a decided one offers to reopen
        it. A permanently disabled third button taught an operator to ignore a
        third of the action area.
        """
        buttons = QWidget()
        layout = QHBoxLayout(buttons)
        layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(layout, spacing=Spacing.SM)

        self.confirm_button = QPushButton(load_icon("circle-check"), "Confirm resolution")
        self.confirm_button.setObjectName("confirmResolutionButton")
        self.confirm_button.setProperty(VARIANT_PROPERTY, VARIANT_PRIMARY)
        scale_widget(self.confirm_button, minimum_height=ACTION_BUTTON_HEIGHT_PX)
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.confirm_resolution)
        layout.addWidget(self.confirm_button, stretch=3)

        self.defer_button = QPushButton("Defer")
        self.defer_button.setObjectName("deferConflictButton")
        self.defer_button.setToolTip("Postpone this decision (D)")
        scale_widget(self.defer_button, minimum_height=ACTION_BUTTON_HEIGHT_PX)
        self.defer_button.clicked.connect(self.defer_conflict)
        layout.addWidget(self.defer_button, stretch=1)

        self.reopen_button = QPushButton(load_icon("rotate-ccw"), "Reopen")
        self.reopen_button.setObjectName("reopenConflictButton")
        scale_widget(self.reopen_button, minimum_height=ACTION_BUTTON_HEIGHT_PX)
        self.reopen_button.setToolTip(
            "Discard every decision on this conflict and put it back in the queue. "
            "Nothing is erased - the earlier corrections stay in the history. "
            "To step back one decision instead, use Undo (Ctrl+Z)."
        )
        self.reopen_button.clicked.connect(self.reopen_conflict)
        layout.addWidget(self.reopen_button, stretch=1)
        return buttons

    def _install_shortcuts(self) -> None:
        """Bind the keys a reviewer working through hundreds of conflicts needs.

        A sitting is hundreds of sheets, so the whole loop - look, choose,
        move on - has to be reachable without the mouse. A **digit chooses the
        digit it prints**; there is no separate keyboard code path, because
        every key below calls exactly the public method its button calls, and a
        correction made by typing carries the same reviewer, reason and audit
        event as one made by clicking.

        Two things keep that from being the accidental destructive edit this
        stage exists to prevent. A value key acts only when the active conflict
        genuinely offers that symbol - the labels come from the template, so a
        key nothing is printed for does nothing at all - and every handler
        refuses while the focus is in a text box, so typing a roll number into
        the search field cannot decide the conflict behind it.

        ``Qt.WidgetWithChildrenShortcut`` scopes the lot to this page, so none
        of it can fire while another stage is on screen.
        """
        bindings: list[tuple[QKeySequence, Callable[[], object]]] = [
            (QKeySequence(Qt.Key.Key_Left), self.select_previous),
            (QKeySequence(Qt.Key.Key_Right), self.select_next),
            # Enter confirms whatever the comparison strip says the effective
            # value would be - a picked value, or the machine's reading when
            # that is one this field could carry. One key for one idea.
            (QKeySequence(Qt.Key.Key_Return), self.confirm_resolution),
            (QKeySequence(Qt.Key.Key_Enter), self.confirm_resolution),
            (QKeySequence(Qt.Key.Key_D), self.defer_conflict),
            (QKeySequence(Qt.Key.Key_E), self.open_field_editor),
            (QKeySequence(REJECT_KEY), self.prompt_reject_current_sheet),
            (QKeySequence(Qt.Key.Key_Escape), self.close_field_editor),
            (QKeySequence(BLANK_KEY), lambda: self.choose_label(BLANK_CHOICE)),
            (
                QKeySequence(Qt.Modifier.SHIFT | Qt.Key.Key_Return),
                self.select_previous_unresolved,
            ),
            (
                QKeySequence(Qt.Modifier.SHIFT | Qt.Key.Key_Enter),
                self.select_previous_unresolved,
            ),
            (
                QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Return),
                self.select_next_unresolved,
            ),
            # Ctrl+Up / Ctrl+Down: the same two commands, on the keys a queue
            # of thousands is walked with. Nothing else in the application
            # binds them; the table's own Ctrl+arrow (move without selecting)
            # is meaningless in a single-selection queue.
            (
                QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Down),
                self.select_next_unresolved,
            ),
            (
                QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Up),
                self.select_previous_unresolved,
            ),
            (
                QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Enter),
                self.select_next_unresolved,
            ),
            # Spelled out rather than taken from `QKeySequence.StandardKey`:
            # that maps Redo to *both* Ctrl+Y and Ctrl+Shift+Z on Windows, and
            # Ctrl+Shift+Z is the sheet-level undo here. An ambiguous shortcut
            # fires neither.
            (QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Z), self.undo_last_decision),
            (QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_Y), self.redo_last_decision),
            (
                QKeySequence(Qt.Modifier.CTRL | Qt.Modifier.SHIFT | Qt.Key.Key_Z),
                self.undo_last_resolved_sheet,
            ),
        ]
        # 0-9 choose the symbol they print. Bound to the *label*, not to a
        # position in the stack: a set code whose options are "10", "11", "12"
        # is not addressed by its digits, and `choose_label` simply finds
        # nothing to do there.
        bindings.extend(
            (QKeySequence(str(digit)), partial(self.choose_label, str(digit)))
            for digit in range(10)
        )

        self._shortcuts: list[QShortcut] = []
        for keys, slot in bindings:
            shortcut = QShortcut(keys, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    def _editing_text(self) -> bool:
        """Whether the keyboard currently belongs to a text field.

        Qt's own shortcut override usually keeps a typed character inside the
        widget being typed into, but "usually" is not a guarantee a reviewer's
        roll-number search should depend on - a search box that silently
        recorded ``1`` as somebody's corrected student ID is precisely the
        accidental edit this stage exists to prevent. Every keyboard action
        therefore asks here first, so the rule is explicit and testable rather
        than inherited from event-dispatch order.
        """
        widget = self.focusWidget()
        return isinstance(widget, QLineEdit | QTextEdit)

    # ------------------------------------------------------------------
    # Project and batch
    # ------------------------------------------------------------------
    def on_project_changed(self, session: ProjectSession | None) -> None:
        """Adopt the open project, forgetting any batch from the previous one."""
        self.state.session = session
        self.state.batch_id = None
        self.state.conflicts = []
        self.state.bundle = None
        self.state.sheet_conflicts = []
        self.state.sheet_provenance = {}
        # A redo entry names a conflict id, which means nothing in a different
        # project's database. Carrying one across would eventually re-issue a
        # decision onto whatever conflict happened to have that number.
        self.state.redo = []
        self.state.rescan_cases = []
        self.state.rescan_candidates = {}
        self.state.scan_session_id = ""
        self.state.suggestions = []
        self.state.pending_files = []
        self.state.live = False
        self._live_signature = None
        self._live_dirty = False
        self._loaded_scan_id = None
        self.queue_table.setRowCount(0)
        self._clear_views()
        self._refresh_summary()
        self._refresh_controls()

    @property
    def database(self) -> ProjectDatabase | None:
        """The open project's database, or ``None``."""
        return self.state.session.database if self.state.session is not None else None

    def set_reviewer(self, name: str) -> None:
        """Adopt the reviewer identity the application is configured with."""
        self.state.reviewer = name.strip()
        self._refresh_reviewer_label()
        self._refresh_controls()

    def load_batch(self, batch_id: str, template: OmrTemplate | None = None) -> bool:
        """Show one batch's conflicts.

        Args:
            batch_id: The batch to review.
            template: The template it was read with. Without it the page still
                lists conflicts and records decisions - it simply cannot offer
                the template's own answer labels, and says so.

        Returns:
            Whether the batch was found.
        """
        database = self.database
        if database is None:
            return False
        summary = load_summary(database, batch_id)
        if summary is None:
            return False

        self.state.batch_id = batch_id
        found_session = scan_sessions.session_of_batch(database, batch_id)
        if found_session != self.state.scan_session_id:
            self.state.live = False
            self._live_signature = None
        self.state.scan_session_id = found_session or ""
        self._fill_batch_filter()
        self._fill_source_filter()
        self.state.template = template
        self.state.bundle = None
        self.state.sheet_conflicts = []
        self.state.sheet_provenance = {}
        self.state.redo = []
        self._loaded_scan_id = None
        self._refresh_batch_label()
        self.refresh_queue()
        _LOGGER.info("Review page opened batch %s", batch_id)
        return True

    def _project_template(self) -> OmrTemplate | None:
        """The open project's active template, or ``None`` (none set, or unreadable)."""
        project = self.state.session
        if project is None:
            return None
        active = resolve_active_template(project.project)
        if active is None:
            return None
        try:
            return load_template(active)
        except OMRScannerError:
            return None  # the Template stage reports the file; Resolve shows no images

    def load_session(self, scan_session_id: str, template: OmrTemplate | None = None) -> bool:
        """Show a scan session's queues (revised phase 8).

        The queue is the session's whichever batch anchors it: the session's
        first live batch is handed to :meth:`load_batch`, whose conflict reads
        are session-wide. A session with no batch yet still shows its
        suggested rescans and files awaiting a decision.
        """
        database = self.database
        if database is None or not scan_session_id:
            return False
        batches = [
            item for item in session_sheets.session_batches(database, scan_session_id)
            if not item.superseded
        ]
        # Anchored by a live session rather than by Scan handing over a batch,
        # no template comes with the call: the project's own one re-reads the
        # sheets (the project-template rule), or no evidence could be shown.
        template = template or self.state.template or self._project_template()
        if batches:
            return self.load_batch(batches[0].batch_id, template)
        self.state.batch_id = None
        self.state.scan_session_id = scan_session_id
        self.state.template = template
        self._fill_batch_filter()
        self._fill_source_filter()
        self._refresh_batch_label()
        self.refresh_queue()
        return True

    def _refresh_batch_label(self) -> None:
        """Name the scan session (and its state) above the queue - or the one batch."""
        database = self.database
        batch_id = self.state.batch_id
        if database is None or (batch_id is None and not self.state.scan_session_id):
            self.batch_label.setText("No batch selected")
            return
        if batch_id is None:
            self.batch_label.setText(
                f"{self._session_context_html()}<b>Scan session</b><br>No batch read yet"
            )
            return
        population = session_population.population(database, batch_id)
        self._render_batch_label(
            session_population.describe(population), multi=len(population.batch_ids) > 1
        )

    def _session_context_html(self, info: object = _UNREAD) -> str:
        """``Scan session <name> · open · results provisional`` (or closed / reopened).

        ``info``: the session as already read (a live refresh); read here otherwise.
        """
        if info is _UNREAD:
            info = read_session(self.database, self.state.scan_session_id)
        if not isinstance(info, scan_sessions.ScanSessionInfo):
            return ""
        # The same words the Answer Key stage uses.
        context = session_context_html(info)
        return f"{context}<br>" if context else ""

    def _render_batch_label(
        self,
        population_text: str,
        *,
        multi: bool,
        info: object = _UNREAD,
        summary: object = _UNREAD,
    ) -> None:
        """Write the heading from a population description already read.

        ``info`` / ``summary``: the session and the batch summary as already
        read (a live refresh - then nothing here touches the database).
        """
        database, batch_id = self.database, self.state.batch_id
        if database is None or batch_id is None:
            return
        context = self._session_context_html(info)
        if multi:
            # A session of several batches is reviewed as one population.
            # The context line already names the session; without it, say so.
            self.batch_label.setText(
                f"{context}{population_text}"
                if context
                else f"<b>Scan session</b><br>{population_text}"
            )
            return
        if summary is _UNREAD:
            summary = load_summary(database, batch_id)
        if not isinstance(summary, BatchSummary):
            return
        if summary is not None:
            self.batch_label.setText(
                f"{context}<b>Batch {batch_id[:8]}</b><br>{summary.total} scan(s) from "
                f"{summary.source_folder or '(files)'}"
            )

    def _fill_source_filter(self, sources: object = _UNREAD) -> None:
        """List the session's scanner sources - shown only when it has any.

        ``sources``: as already read (a live refresh); read here otherwise.
        """
        database = self.database
        if sources is _UNREAD:
            sources = (
                session_sheets.session_sources(database, self.state.scan_session_id)
                if database is not None and self.state.scan_session_id
                else ()
            )
        offered = cast("tuple[session_sheets.SourceOption, ...]", sources)
        watched = [item for item in offered if item.kind == "watched"]
        current = self.source_filter.currentData()
        self.source_filter.blockSignals(True)
        self.source_filter.clear()
        self.source_filter.addItem(ALL_SOURCES, userData="")
        for item in watched:
            self.source_filter.addItem(item.label, userData=item.source_id)
        index = self.source_filter.findData(current) if current else 0
        self.source_filter.setCurrentIndex(max(0, index))
        self.source_filter.blockSignals(False)
        self.source_filter.setVisible(bool(watched))
        self.source_filter_label.setVisible(bool(watched))

    # ------------------------------------------------------------------
    # Queue
    # ------------------------------------------------------------------
    def conflict_order(self) -> ConflictOrder:
        """The order the queue is listed in."""
        return ConflictOrder(self.order_combo.currentData())

    def set_conflict_order(self, order: ConflictOrder) -> None:
        """List the queue in ``order`` (re-reads it when that changes the order)."""
        index = self.order_combo.findData(order.value)
        if index >= 0:
            self.order_combo.setCurrentIndex(index)

    def _on_order_changed(self) -> None:
        """Show the order on the header, then re-read the queue in it."""
        header = self.queue_table.horizontalHeader()
        by_id = self.conflict_order() is ConflictOrder.STUDENT_ID
        header.setSortIndicatorShown(by_id)
        if by_id:
            header.setSortIndicator(ID_COLUMN, Qt.SortOrder.AscendingOrder)
        self.refresh_queue()

    def _on_queue_header_clicked(self, column: int) -> None:
        """Clicking *Student ID* toggles between that order and worst-first."""
        if column != ID_COLUMN or not self._conflict_view():
            return
        self.set_conflict_order(
            ConflictOrder.WORST_SHEET_FIRST
            if self.conflict_order() is ConflictOrder.STUDENT_ID
            else ConflictOrder.STUDENT_ID
        )

    def _conflict_view(self) -> bool:
        """Whether the queue is listing conflicts (not sheets, rescans or files)."""
        return not (
            self.rescan_mode or self.sheets_mode or self.suggestions_mode or self.files_mode
        )

    def _current_filter(self) -> ConflictFilter:
        """Build the filter the controls currently describe."""
        states = _STATE_FILTERS.get(self.state_filter.currentText(), ())
        type_value = self.type_filter.currentData()
        types = (ConflictType(type_value),) if type_value else ()
        batch_value = self.batch_filter.currentData()
        batch_ids: tuple[str, ...] = (str(batch_value),) if batch_value else ()
        source_value = self.source_filter.currentData()
        database = self.database
        if source_value and database is not None and self.state.scan_session_id:
            # A source is a set of batches of this session - a view filter.
            of_source = session_sheets.batches_of_source(
                database, self.state.scan_session_id, str(source_value)
            )
            batch_ids = (
                tuple(item for item in batch_ids if item in of_source)
                if batch_ids
                else of_source
            ) or ("(none)",)
        return ConflictFilter(
            states=states,
            conflict_types=types,
            search=self.search_box.text().strip(),
            include_withdrawn=self.state_filter.currentText() == FILTER_WITHDRAWN,
            batch_ids=batch_ids,
            order=self.conflict_order(),
        )

    def _fill_batch_filter(self) -> None:
        """List the session's batches in the diagnostic batch filter."""
        database = self.database
        self.batch_filter.blockSignals(True)
        self.batch_filter.clear()
        self.batch_filter.addItem(ALL_BATCHES, userData="")
        if database is not None and self.state.batch_id is not None:
            population = session_population.population(database, self.state.batch_id)
            for position, batch_id in enumerate(population.batch_ids, start=1):
                state = "" if batch_id in population.live_batch_ids else " · superseded"
                self.batch_filter.addItem(
                    f"Batch {position} · {batch_id[:8]}{state}", userData=batch_id
                )
        self.batch_filter.setEnabled(self.batch_filter.count() > 2)
        self.batch_filter.blockSignals(False)

    @property
    def rescan_mode(self) -> bool:
        """Whether the queue is showing *Rejected / Rescan* cases."""
        return self.state_filter.currentText() == FILTER_RESCAN

    @property
    def sheets_mode(self) -> bool:
        """Whether the queue is showing *All processed sheets*."""
        return self.state_filter.currentText() == FILTER_SHEETS

    @property
    def suggestions_mode(self) -> bool:
        """Whether the queue is showing *Suggested rescans* (revised phase 8)."""
        return self.state_filter.currentText() == FILTER_SUGGESTED

    @property
    def files_mode(self) -> bool:
        """Whether the queue is showing *Files awaiting decision* (revised phase 8)."""
        return self.state_filter.currentText() == FILTER_FILES

    def show_view(self, view: str) -> bool:
        """Switch the queue to a named view (a finish-blocker destination).

        ``conflicts``, ``suggestions``, ``rescans`` or ``files``.
        """
        target = {
            "conflicts": FILTER_OPEN,
            "suggestions": FILTER_SUGGESTED,
            "rescans": FILTER_RESCAN,
            "files": FILTER_FILES,
        }.get(view)
        if target is None:
            return False
        if self.state_filter.currentText() == target:
            self.refresh_queue()
        else:
            self.state_filter.setCurrentText(target)
        return True

    def refresh_queue(self) -> None:
        """Re-read the queue from the database and rebuild the table."""
        database = self.database
        session_views = self.suggestions_mode or self.files_mode
        if database is None or (
            self.state.batch_id is None
            and not (session_views and self.state.scan_session_id)
        ):
            self.queue_table.setRowCount(0)
            self.state.conflicts = []
            self.state.rescan_cases = []
            self.state.sheet_rows = []
            self.state.suggestions = []
            self.state.pending_files = []
            self._refresh_summary()
            self._refresh_controls()
            return
        if self.suggestions_mode:
            self._refresh_suggestion_queue()
            return
        if self.files_mode:
            self._refresh_file_queue()
            return
        if self.rescan_mode:
            self._refresh_rescan_queue()
            return
        if self.sheets_mode:
            self._refresh_sheet_queue()
            return
        if self.decision_stack.currentIndex() != 0:
            # Back from the Rejected / Rescan or sheet view: the conflict
            # workspace returns, and the banner about a rejected sheet goes
            # with it.
            self.decision_stack.setCurrentIndex(0)
            self.lifecycle_banner.setVisible(False)
            self.state.rescan_cases = []
            self.state.sheet_rows = []
            self.state.suggestions = []
            self.state.pending_files = []
            self._loaded_scan_id = None
            self.state.bundle = None

        batch_id = self.state.batch_id
        if batch_id is None:  # pragma: no cover - the guard above returned
            return
        selected = self.current_conflict()
        scrollbar = self.queue_table.verticalScrollBar()
        scrolled_to = scrollbar.value()
        self.state.conflicts = session_sheets.with_original_names(
            database,
            list_conflicts(
                database,
                batch_id,
                filters=self._current_filter(),
                limit=QUEUE_PAGE_SIZE,
                session_wide=True,
            ),
            ("scan_id", "scan_name"),
        )
        self._rebuild_queue_table()
        self._refresh_summary()
        self._restore_selection(selected, scrolled_to)
        self._refresh_controls()

    def _restore_selection(
        self, selected: ConflictRecord | None, scrolled_to: int
    ) -> None:
        """Put the selection back where it belongs after the queue changed.

        The subtle case this exists for: resolving a conflict removes it from
        the default "Unresolved" view. The table keeps its row *index*, so
        without this the page would go on showing the decided conflict's
        evidence while :meth:`current_conflict` returned whichever different
        conflict had slid into that row - and the next click would decide *that*
        one. Selection is therefore cleared before every rebuild and re-applied
        explicitly here, so the workspace and the queue can never disagree
        about which conflict is being reviewed.

        **Nothing is restored by row number.** Rows disappear as they are
        decided, so an index means a different conflict after every rebuild -
        which is how the queue came to jump. What is restored is, in order: the
        conflict that was selected, the sheet it was on, and finally the
        scrollbar, so a reviewer working halfway down a long queue stays there
        instead of being returned to the top.
        """
        if not self.state.conflicts:
            self.queue_table.clearSelection()
            self._clear_views()
            self.conflict_selected.emit(-1)
            return

        if selected is not None and self.select_conflict_by_id(selected.conflict_id):
            return

        # The conflict that was being reviewed has left this view - almost
        # always because it was just decided. Stay on its sheet if it still has
        # work; that is where the reviewer is looking and what they are holding.
        if selected is not None and self.select_next_on_sheet(selected.scan_id):
            return

        row = self._row_near(selected, scrolled_to)
        self.queue_table.selectRow(row)
        self.queue_table.verticalScrollBar().setValue(
            min(scrolled_to, self.queue_table.verticalScrollBar().maximum())
        )
        # `selectRow` emits nothing when the index is unchanged, and the index
        # very often *is* unchanged here even though the conflict at it is not.
        if self.queue_table.currentRow() == row:
            self._on_queue_selection_changed()

    def _row_near(self, selected: ConflictRecord | None, scrolled_to: int) -> int:
        """The row to fall back to when the selected conflict has gone.

        The first row of the sheet that was being worked on, when that sheet is
        still in the queue - the reviewer's place in a ten-thousand-row batch
        is which *sheet* they had reached, not which row number. Otherwise the
        first row currently on screen, which at least leaves the scrollbar
        where they put it.
        """
        if selected is not None:
            same_sheet = next(
                (
                    index
                    for index, item in enumerate(self.state.conflicts)
                    if item.scan_id == selected.scan_id
                ),
                None,
            )
            if same_sheet is not None:
                return same_sheet
        visible = self.queue_table.rowAt(0)
        if 0 <= visible < len(self.state.conflicts):
            return visible
        if scrolled_to and self.state.conflicts:
            return min(scrolled_to, len(self.state.conflicts) - 1)
        return 0

    @contextlib.contextmanager
    def _bulk_queue_fill(self) -> Iterator[None]:
        """Fill the queue table without re-measuring its columns for every cell.

        ``setItem`` on a ``ResizeToContents`` column re-measures the column
        each time - quadratic in the rows, seconds for a 500-row page (found
        by the revised phase 8 responsiveness test). The columns are fixed
        while the rows are written and measured once afterwards.
        """
        header = self.queue_table.horizontalHeader()
        modes = [header.sectionResizeMode(index) for index in range(header.count())]
        for index, mode in enumerate(modes):
            if mode == QHeaderView.ResizeMode.ResizeToContents:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
        try:
            yield
        finally:
            for index, mode in enumerate(modes):
                header.setSectionResizeMode(index, mode)

    def _rebuild_queue_table(self) -> None:
        """Rebuild the table from :attr:`ResolvePageState.conflicts`."""
        with self._bulk_queue_fill():
            self._fill_queue_table()

    def _fill_queue_table(self) -> None:
        self._suppress_selection = True
        self.queue_table.setUpdatesEnabled(False)
        try:
            # Cleared first so that re-selecting afterwards always emits, even
            # when the row index happens to be the same as before. See
            # `_restore_selection`.
            self.queue_table.clearSelection()
            self.queue_table.setCurrentCell(-1, -1)
            self.queue_table.setRowCount(len(self.state.conflicts))
            for row, conflict in enumerate(self.state.conflicts):
                # The state cell carries a glyph *and* the word. The row tint
                # stays, but it is now the third way of saying the same thing
                # rather than the only one - a reviewer with a colour-vision
                # deficiency, or reading a printed screenshot, sees the state
                # either way. "Reopened" is a conflict that is open because
                # somebody put it back, which the tint alone cannot show.
                # One sheet's conflicts are contiguous (see `list_conflicts`),
                # so the file name is written once per sheet and the rows
                # beneath it are indented instead. Eight identical file names
                # in a column read as eight unrelated problems; one name with
                # seven continuations reads as one script with eight.
                previous = self.state.conflicts[row - 1] if row else None
                starts_sheet = previous is None or previous.scan_id != conflict.scan_id
                sheet_text = (
                    conflict.scan_name
                    if starts_sheet
                    else f"{SHEET_CONTINUATION} {conflict.identifier_value}".rstrip()
                )
                values = (
                    sheet_text,
                    conflict.identifier_value,
                    _issue_text(conflict),
                    f"{conflict.state_marker} {conflict.state_label}",
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setBackground(_STATE_COLORS[conflict.state])
                    # Every cell can elide, so every cell carries its full
                    # value where the operator can reach it.
                    item.setToolTip(
                        _state_tooltip(conflict)
                        if column == 3
                        else _sheet_tooltip(conflict, self.state.conflicts)
                        if column == 0
                        else text
                    )
                    if starts_sheet and row:
                        # A hairline above the first row of each sheet, so the
                        # groups are visible without a heavier treatment.
                        font = item.font()
                        font.setOverline(True)
                        item.setFont(font)
                    self.queue_table.setItem(row, column, item)
        finally:
            self.queue_table.setUpdatesEnabled(True)
            self._suppress_selection = False

    def _refresh_summary(self) -> None:
        """Update the batch-level counts under the queue."""
        database = self.database
        if database is None or self.state.batch_id is None:
            self.summary_label.setText("")
            self.summary_breakdown.setText("")
            self._batch_unresolved = 0
            return
        self._render_summary(
            summary_counts(database, self.state.batch_id, self.state.scan_session_id)
        )

    def _render_summary(self, summary: QueueSummary) -> None:
        """Write the counts under the queue (no database work here)."""
        counts, rescans = summary.counts, summary.rescans
        self._batch_unresolved = counts.unresolved
        # Outstanding rescans are physical work, not decisions, so they are
        # counted beside the conflicts rather than in them - and said in
        # words, so the count is there whichever view the queue is showing.
        rescan_text = (
            f" &nbsp; <b>{rescans.outstanding}</b> rescan required"
            if rescans.outstanding or rescans.superseded
            else ""
        )
        # Revised phase 8: the session's unanswered suggestions and files
        # awaiting a decision - counted by their own services, said only when
        # there are any.
        if summary.suggested:
            rescan_text += f" &nbsp; <b>{summary.suggested}</b> suggested rescan"
        if summary.waiting:
            rescan_text += f" &nbsp; <b>{summary.waiting}</b> file(s) awaiting decision"
        self.summary_label.setText(
            f"<b>{counts.total}</b> total &nbsp; "
            f"<b>{counts.unresolved}</b> unresolved &nbsp; "
            f"<b>{counts.resolved}</b> resolved{rescan_text}"
        )
        self.summary_label.setToolTip(
            f"{counts.open_count} never looked at, {counts.deferred} deferred, "
            f"{counts.resolved} decided, {counts.withdrawn} withdrawn by a re-read."
            + (
                f" {rescans.outstanding} rejected sheet(s) awaiting a rescan, "
                f"{rescans.superseded} replaced by a confirmed rescan - see "
                "Rejected / Rescan."
                if rescans.total
                else ""
            )
        )
        biggest = sorted(counts.by_type.items(), key=lambda item: -item[1])[:3]
        breakdown = " &middot; ".join(
            f"{ConflictType(kind).label}: {count}" for kind, count in biggest
        )
        text = (
            f"<span style='color:{Color.TEXT_TERTIARY};font-size:9pt;'>{breakdown}</span>"
            if breakdown
            else ""
        )
        # The queue lists one page. Sorted by Student ID, for instance, sheets
        # with no ID (registration failures) fall past it, so say the list is
        # cut short rather than let it look complete.
        if (
            not self.files_mode
            and self.state_filter.currentText() != FILTER_RESCAN
            and len(self.state.conflicts) >= QUEUE_PAGE_SIZE
        ):
            text += (
                f"<br><span style='color:{Color.STATUS_BUSY};'>Listing the first "
                f"{QUEUE_PAGE_SIZE} in this order - narrow the list with Type or "
                "search to see the rest.</span>"
            )
        self.summary_breakdown.setText(text)

    def source_path_at_row(self, row: int) -> Path | None:
        """The scan file behind queue row ``row``, in whichever view is showing."""
        database = self.database
        if database is None or row < 0:
            return None
        if self.files_mode:
            files = self.state.pending_files
            return Path(files[row].absolute_path) if row < len(files) else None
        if self.suggestions_mode:
            scan_ids = [item.scan_id for item in self.state.suggestions]
        elif self.rescan_mode:
            scan_ids = [item.scan_id for item in self.state.rescan_cases]
        elif self.sheets_mode:
            scan_ids = [item.scan_id for item in self.state.sheet_rows]
        else:
            scan_ids = [item.scan_id for item in self.state.conflicts]
        if row >= len(scan_ids):
            return None
        source = scan_source_path(database, scan_ids[row])
        return Path(source) if source else None

    def queue_context_menu(self, row: int) -> QMenu | None:
        """The right-click menu for queue row ``row``; ``None`` for no scan file."""
        path = self.source_path_at_row(row)
        if path is None:
            return None
        menu = QMenu(self)
        menu.setObjectName("conflictQueueContextMenu")
        copy_name = menu.addAction("Copy File Name")
        copy_name.setObjectName("copyFileNameAction")
        copy_name.triggered.connect(lambda: copy_text(path.name))
        copy_path = menu.addAction("Copy Full Path")
        copy_path.setObjectName("copyFullPathAction")
        copy_path.triggered.connect(lambda: copy_text(str(path)))
        menu.addSeparator()
        reveal = menu.addAction(
            "Show in Explorer" if sys.platform == "win32" else "Show in Folder"
        )
        reveal.setObjectName("revealFileAction")
        reveal.setEnabled(path.exists() or path.parent.exists())
        reveal.triggered.connect(lambda: reveal_in_file_manager(path))
        return menu

    def _on_queue_context_menu(self, position: QPoint) -> None:
        """Open the queue's right-click menu at ``position``."""
        row = self.queue_table.rowAt(position.y())
        menu = self.queue_context_menu(row)
        if menu is not None:
            menu.exec(self.queue_table.viewport().mapToGlobal(position))

    def current_conflict(self) -> ConflictRecord | None:
        """The conflict currently selected, or ``None``."""
        row = self.queue_table.currentRow()
        if 0 <= row < len(self.state.conflicts):
            return self.state.conflicts[row]
        return None

    def select_conflict_by_id(self, conflict_id: int) -> bool:
        """Select the row carrying ``conflict_id``, if it is in the queue."""
        for row, conflict in enumerate(self.state.conflicts):
            if conflict.conflict_id == conflict_id:
                self.queue_table.selectRow(row)
                return True
        return False

    def select_previous(self) -> None:
        """Move to the previous conflict in the queue."""
        row = self.queue_table.currentRow()
        if row > 0:
            self.queue_table.selectRow(row - 1)

    def select_next(self) -> None:
        """Move to the next conflict in the queue."""
        row = self.queue_table.currentRow()
        if row + 1 < self._row_count():
            self.queue_table.selectRow(row + 1)

    def _row_count(self) -> int:
        """How many rows the queue holds, in whichever view it is showing."""
        if self.rescan_mode:
            return len(self.state.rescan_cases)
        if self.sheets_mode:
            return len(self.state.sheet_rows)
        if self.suggestions_mode:
            return len(self.state.suggestions)
        if self.files_mode:
            return len(self.state.pending_files)
        return len(self.state.conflicts)

    def select_next_unresolved(self) -> bool:
        """Skip forward to the next conflict nobody has decided.

        Wraps to the start, so working through a queue ends by returning to
        whatever was skipped rather than stopping silently at the bottom.

        Returns:
            Whether an undecided conflict was found and selected.
        """
        return self._select_unresolved(step=1)

    def select_previous_unresolved(self) -> bool:
        """Step back to the previous conflict nobody has decided."""
        return self._select_unresolved(step=-1)

    def _select_unresolved(self, *, step: int) -> bool:
        """Move to the nearest undecided conflict in one direction.

        **Within the current view.** The queue already holds only what the
        filters show, so a reviewer working one conflict type is never taken
        into another.

        Deferred conflicts are passed over as well as decided ones: deferring
        is a reviewer saying "not this one, not now", and walking them back
        round on the next pass would make the button useless on a queue where
        somebody has postponed a few.

        At the end of the view it **wraps** - this stage's convention, so a
        pass ends by returning to whatever was skipped - and says so under
        the queue rather than doing it silently. With nothing undecided in
        view the selection stays put and that is said too.
        """
        if self._editing_text():
            return False
        if self.suggestions_mode or self.files_mode:
            # Every row of these views is still waiting for an answer: walk
            # them in order, wrapping, like the others.
            total = self._row_count()
            if not total:
                self._note_navigation("Nothing is waiting in this view.")
                return False
            start = self.queue_table.currentRow()
            row = (start + step) % total if start >= 0 else 0
            self.queue_table.selectRow(row)
            return True
        if self.sheets_mode:
            # Sheets are not problems: this view has nothing "unresolved" to
            # walk. The arrow keys move through it as through any list.
            self._note_navigation(
                "This view lists every read sheet; nothing in it is unresolved. "
                "Use the arrow keys, or a conflict view to walk what is left."
            )
            return False
        rescan = self.rescan_mode
        total = self._row_count()
        # In the Rejected / Rescan view "unresolved" means a sheet still
        # awaiting its rescan; a completed case is passed over like a decided
        # conflict. Same keys, same wrap, same notes - one navigation system.
        nothing = (
            "No rejected sheet is still awaiting a rescan in this view."
            if rescan
            else "Nothing is left undecided in this view."
        )
        if not total:
            self._note_navigation(nothing)
            return False
        start = self.queue_table.currentRow()
        for offset in range(1, total + 1):
            row = (start + step * offset) % total
            if (
                self.state.rescan_cases[row].is_outstanding
                if rescan
                else self.state.conflicts[row].state is ConflictState.OPEN
            ):
                wrapped = (row <= start) if step > 0 else (row >= start)
                self.queue_table.selectRow(row)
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
        self._note_navigation(nothing)
        return False

    def _note_navigation(self, text: str) -> None:
        """Say, under the queue, what the last unresolved-navigation did."""
        self.navigation_note.setText(text)
        self.navigation_note.setVisible(bool(text))

    def _on_queue_selection_changed(self) -> None:
        """React to the queue selection moving."""
        if self._suppress_selection:
            return
        if self.rescan_mode:
            self._show_case(self.current_case())
            return
        if self.sheets_mode:
            self._show_sheet(self.current_sheet())
            return
        if self.suggestions_mode:
            self._show_suggestion(self.current_suggestion())
            return
        if self.files_mode:
            self._show_file(self.current_file())
            return
        conflict = self.current_conflict()
        if conflict is None:
            self._clear_views()
            self.conflict_selected.emit(-1)
            self._refresh_controls()
            return
        self._show_conflict(conflict)
        self.conflict_selected.emit(conflict.conflict_id)

    # ------------------------------------------------------------------
    # Showing one conflict
    # ------------------------------------------------------------------
    def _show_conflict(self, conflict: ConflictRecord) -> None:
        """Display one conflict: its evidence, its actions and its sheet."""
        # A choice belongs to the position it was made on. Carrying one across
        # a selection change would leave a ring on a bubble of a sheet the
        # reviewer has left, and arm the confirm button with it.
        self.clear_pending()
        self._show_provenance(conflict.scan_id)
        self._reload_sheet_conflicts(conflict.scan_id)
        self._refresh_evidence(conflict)
        self._refresh_choices(conflict)
        self._refresh_provenance(conflict)
        self._refresh_sheet_progress(conflict)
        self._refresh_controls()

        # The sheet is loaded only when it is a different one. Walking the ten
        # conflicts on one sheet therefore decodes and re-reads it once, which
        # is the difference between a usable queue and one that pauses on every
        # arrow key.
        if conflict.scan_id == self._loaded_scan_id and self.state.bundle is not None:
            self._apply_bundle_to_views(conflict)
            return
        self._load_sheet_for(conflict)

    def _load_sheet_for(self, conflict: ConflictRecord) -> None:
        """Start loading the conflict's sheet in the background."""
        database = self.database
        if database is None or self.state.template is None:
            self._clear_views()
            self.original_note.setText(
                "The template for this batch is not loaded, so the sheet cannot "
                "be re-read. Load it on the Scan page to see the images."
            )
            return
        source = scan_source_path(database, conflict.scan_id)
        # Markers placed on the previous sheet must never be applied to this
        # one: the bar is cleared and stays off until this sheet has loaded.
        self.marker_bar.reset()
        self.marker_bar.setEnabled(False)
        # Matches no file until this sheet's own loader starts.
        self._loading_path = Path(source) if source else Path()
        if not source:
            self._clear_views()
            return
        if self._worker is not None and self._worker.isRunning():
            # The previous sheet is still loading; it will be superseded when
            # this one arrives, and cancelling a decode mid-flight buys nothing.
            self._worker.ready.disconnect()
        worker = SheetWorker(
            Path(source),
            self.state.template,
            self,
            manual_markers=manual_alignment.stored_manual_markers(database, conflict.scan_id),
        )
        worker.ready.connect(self._on_sheet_ready)
        self._worker = worker
        self._loading_path = Path(source)
        # Tracked until it finishes. A superseded loader is still a running
        # thread, and one alive when its parent is destroyed aborts the
        # process - which looks like a crashed test suite rather than a
        # forgotten join. (Found while building the Phase 7 page, which
        # supersedes workers far more often.)
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()

    def _on_sheet_ready(self, bundle: SheetBundle) -> None:
        """Adopt a freshly loaded sheet. Runs on the GUI thread."""
        if self._loading_path is not None and bundle.path != self._loading_path:
            # A loader that finished just before the operator moved on still
            # delivers its sheet (only a running one is disconnected). Drawn,
            # it would show one candidate's page under another's conflict.
            return
        conflict = self.current_conflict()
        self.state.bundle = bundle
        self.marker_bar.reset()
        self.marker_bar.setEnabled(bundle.original is not None)
        if bundle.original is not None:
            self.marker_bar.set_image_extent(bundle.original.width, bundle.original.height)
        self._loaded_scan_id = conflict.scan_id if conflict is not None else None
        if conflict is not None:
            self._apply_bundle_to_views(conflict)
            # Everything that needs the sheet's own geometry is re-read here,
            # because it was computed before the sheet existed. The whole-field
            # editor is the case that made this visible: it may only be offered
            # once the page has rectified, so a panel built while the loader
            # was still running hid it and never brought it back.
            self._refresh_evidence(conflict)
            self._refresh_controls()
        self.sheet_ready.emit()

    def _apply_bundle_to_views(self, conflict: ConflictRecord) -> None:
        """Draw the loaded sheet into the three views."""
        bundle = self.state.bundle
        if bundle is None:
            return
        self._overlay_conflict = conflict

        result = bundle.result
        if result is not None and result.preview is not None:
            lanes = self._lanes_for(conflict)
            for view in (self.normalised_view, self.zoom_view):
                view.set_page(
                    result.preview,
                    canonical_width=result.canonical_width,
                    canonical_height=result.canonical_height,
                    preview_scale=result.preview_scale,
                )
                view.set_lanes(lanes)
                view.set_scan_quality(result.scan_quality)
                self._apply_rectified_overlay(view, conflict)
            self.normalised_view.fit_to_window()
            self._focus_zoom_on_conflict()
        else:
            # There is no rectified page, which for a registration failure is
            # not a fault but the finding itself. Say so in the view: an
            # unexplained grey rectangle is the one thing this stage must never
            # hand a reviewer, and the original scan - which does exist - is a
            # tab away.
            message = _no_rectified_page_message(bundle)
            for view in (self.normalised_view, self.zoom_view):
                view.clear()
                view.set_placeholder(message)
        self._offer_the_useful_tab(registered=result is not None and result.preview is not None)

        if bundle.original is not None:
            self.original_view.set_placeholder("")
            self.original_view.set_page(
                bundle.original,
                canonical_width=bundle.original.width,
                canonical_height=bundle.original.height,
            )
            self.original_view.set_overlay((), (), ())
            self.original_view.set_scan_quality(None)
            self.original_view.set_overlay_visible(zones=False, bubbles=False, empty=False)
            self.original_view.fit_to_window()
            self._draw_original_overlay()
            self._describe_original_location(conflict)
            detected = self._detected_alignment()
            if detected is not None:
                self.original_note.setText(
                    f"Read as: {detected.top_side.label.lower()}. "
                    + self.original_note.text()
                )
            if result is not None and result.manual_markers:
                self.original_note.setText(
                    "Manually aligned: this sheet was read with alignment markers an "
                    "operator placed or approved. " + self.original_note.text()
                )
        else:
            self.original_view.clear()
            reason = bundle.error or "The original scan could not be decoded."
            self.original_view.set_placeholder(reason)
            self.original_note.setText(reason)

        if bundle.error:
            self.evidence_label.setText(
                f"{self.evidence_label.text()}<br><br><b>This sheet could not be "
                f"read for review:</b> {bundle.error}"
            )

    def _offer_the_useful_tab(self, *, registered: bool) -> None:
        """Show the tab that has something on it, and disable the ones that do not.

        A sheet that would not align has no rectified page and no field to zoom
        into - those two tabs are empty *by definition of the conflict* - while
        the original scan is exactly what the reviewer has to look at to decide
        whether to re-scan it. Leaving all three enabled invites them to click
        through two blank panes to reach the only one that helps.

        **And it switches back.** Forcing the tab without restoring it means
        one registration failure in a queue silently moves every later sheet to
        the original scan, so the zoomed field - the view the stage is built
        around - is never seen again. What is restored is the reviewer's own
        last deliberate choice, tracked in :attr:`_preferred_tab`, so somebody
        who prefers the whole normalised sheet keeps it.
        """
        # The whole method is guarded, not just the explicit switch: disabling
        # the tab that is currently shown makes Qt move to another one and emit
        # `currentChanged` itself, and that move is this page's doing rather
        # than the reviewer's. Guarding only `setCurrentIndex` let Qt's own
        # switch be recorded as a preference, which is how one registration
        # failure came to pin every later sheet to the original scan.
        self._suppress_tab_memory = True
        try:
            for index in (ZOOM_TAB_INDEX, NORMALISED_TAB_INDEX):
                self.view_tabs.setTabEnabled(index, registered)
                self.view_tabs.setTabToolTip(
                    index,
                    ""
                    if registered
                    else "This sheet could not be aligned, so there is no "
                    "rectified page.",
                )
            wanted = self._preferred_tab if registered else ORIGINAL_TAB_INDEX
            if self.view_tabs.currentIndex() != wanted:
                self.view_tabs.setCurrentIndex(wanted)
        finally:
            self._suppress_tab_memory = False

    def _on_view_tab_changed(self, index: int) -> None:
        """Remember a tab the *reviewer* chose, ignoring one this page forced."""
        if not self._suppress_tab_memory and self.view_tabs.isTabEnabled(index):
            self._preferred_tab = index

    def _conflict_bubbles(self, conflict: ConflictRecord) -> tuple[BubbleView, ...]:
        """Return just the bubbles belonging to the disputed group.

        Everything else on the sheet is drawn as a zone rectangle only, so the
        disputed field is unmistakable rather than one ringed group among five
        hundred. The bubbles come straight from the fresh result - the engine's
        own measured geometry, never a recomputed guess.
        """
        bundle = self.state.bundle
        if bundle is None or bundle.result is None or self.state.template is None:
            return ()
        return group_bubbles(bundle.result, self.state.template, conflict)

    def _sheet_batch(self, scan_id: int) -> str:
        """The batch one sheet was read into; the stage's batch if unknown."""
        database = self.database
        found = scan_lifecycle.batch_of(database, scan_id) if database is not None else None
        return found or self.state.batch_id or ""

    def _reload_sheet_conflicts(self, scan_id: int) -> None:
        """Re-read every conflict on one sheet, and where its value comes from.

        Deliberately unfiltered. The queue shows what the reviewer chose to
        work through; the *sheet* shows what is on the paper, and a position
        hidden by a "Unresolved only" filter is still a position somebody
        corrected. An overlay that honoured the queue's filters would make a
        reviewer's own corrections disappear from the preview the moment they
        made them.
        """
        database = self.database
        if database is None or self.state.batch_id is None:
            self.state.sheet_conflicts = []
            self.state.sheet_provenance = {}
            return
        # A sheet's records live in the batch it was read into, which in a
        # session of several batches need not be the one the stage holds.
        sheet_batch = self._sheet_batch(scan_id)
        self.state.sheet_conflicts = list(
            list_conflicts(
                database,
                sheet_batch,
                filters=ConflictFilter(scan_id=scan_id, include_withdrawn=True),
            )
        )
        self.state.sheet_provenance = provenance_for_scan(database, sheet_batch, scan_id)

    def _lanes_for(self, conflict: ConflictRecord) -> tuple[FieldLane, ...]:
        """Build the lane rectangles this sheet should show."""
        bundle = self.state.bundle
        if bundle is None or bundle.result is None or self.state.template is None:
            return ()
        return build_lanes(
            bundle.result,
            self.state.template,
            self.state.sheet_conflicts,
            self.state.sheet_provenance,
            active_conflict_id=conflict.conflict_id,
            pending=self.state.pending,
        )

    def _refresh_lanes(self) -> None:
        """Redraw the lane overlay for the conflict currently shown.

        Called after every decision, so the outline turns red - or back to
        amber - the instant it is recorded. Nothing is reloaded: the sheet's
        image and its measured geometry have not changed, only what people have
        said about them.
        """
        conflict = self.current_conflict()
        lanes = self._lanes_for(conflict) if conflict is not None else ()
        for view in (self.normalised_view, self.zoom_view):
            view.set_lanes(lanes)

    def _focus_zoom_on_conflict(self) -> None:
        """Frame the disputed group, with its neighbours, in the zoomed view.

        Two changes from the arithmetic this replaces, both of which the
        operator sees. The region now includes the neighbouring printed
        positions (:func:`~omr_scanner.gui.review.lanes.context_bubbles`),
        because a faint mark is judged against the columns beside it, filled by
        the same candidate in the same pencil - framing the disputed column
        alone removes the only comparison available. And the framing is handed
        to the view as a *rectangle to keep in frame* rather than as a
        magnification computed once: the old version ran before the tab had
        been shown, so it sized the image against a viewport that did not exist
        yet and left a small page pinned to the corner of a large empty canvas.
        """
        conflict = self.current_conflict()
        bundle = self.state.bundle
        if (
            conflict is None
            or bundle is None
            or bundle.result is None
            or self.state.template is None
        ):
            self.zoom_view.fit_to_window()
            return
        bubbles = context_bubbles(bundle.result, self.state.template, conflict)
        if not bubbles:
            self.zoom_view.fit_to_window()
            return
        left, top, right, bottom = bounds_of(bubbles)
        self.zoom_view.focus_on(QRectF(left, top, right - left, bottom - top))

    # ------------------------------------------------------------------
    # Borderline readings (optional checking)
    # ------------------------------------------------------------------
    def show_borderline(self) -> int:
        """Open the borderline list; return how many items were added to the queue."""
        database = self.database
        batch_id = self.state.batch_id
        template = self.state.template
        if database is None or batch_id is None or template is None:
            QMessageBox.information(
                self, "Borderline readings", "Open a scan session's queue first."
            )
            return 0
        reviewer = self.state.reviewer
        if not reviewer:
            QMessageBox.information(
                self,
                "Borderline readings",
                "Set the reviewer first (File > Set Reviewer): items you add are "
                "recorded against your name.",
            )
            return 0
        dialog = self._borderline_dialog(database, batch_id, template, reviewer)
        dialog.exec()
        if dialog.queued:
            self.refresh_queue()
            self.lifecycle_changed.emit(0)
        return dialog.queued

    def _borderline_dialog(
        self,
        database: ProjectDatabase,
        batch_id: str,
        template: OmrTemplate,
        reviewer: str,
    ) -> BorderlineDialog:
        """Build the dialog. Separate so tests can drive it without ``exec``."""

        def search(settings: borderline.BorderlineSettings) -> tuple[
            borderline.BorderlineSheet, ...
        ]:
            return borderline.find_borderline(database, batch_id, template, settings)

        def queue(
            chosen: list[tuple[borderline.BorderlineSheet, borderline.BorderlineItem]],
        ) -> int:
            return borderline.queue_for_review(database, chosen, reviewer=reviewer)

        return BorderlineDialog(search=search, queue=queue, parent=self)

    # ------------------------------------------------------------------
    # Manual alignment of a folded sheet
    # ------------------------------------------------------------------
    def _detected_alignment(self) -> manual_alignment.DetectedAlignment | None:
        """The markers and top side the loaded sheet was read with, if registered."""
        bundle = self.state.bundle
        if bundle is None or bundle.result is None or bundle.original is None:
            return None
        return manual_alignment.detected_alignment(bundle.result)

    def _draw_original_overlay(self) -> None:
        """Draw markers, orientation mark and template fit on the original scan.

        While markers are being placed: the points, and once there are four the
        template projected through them - the live preview of the adjustment.
        Otherwise, with *Show markers* on: what the engine detected.
        """
        bar = self.marker_bar
        view = self.original_view
        template = self.state.template
        bubbles: tuple[BubbleView, ...] = ()
        markers: tuple[MarkerView, ...] = ()
        if bar.placing:
            points = bar.points
            if len(points) == 4 and template is not None:
                side = bar.top_side()
                with contextlib.suppress(manual_alignment.ManualAlignmentError):
                    bubbles, markers = original_overlay.projected_overlay(
                        manual_alignment.project_template(template, points, side),
                        estimated_role=_canonical_role(bar.estimated_corner, side),
                    )
            if not markers:
                markers = original_overlay.numbered_points(points, self._estimated_point)
        elif self.markers_toggle.isChecked() and template is not None:
            detected = self._detected_alignment()
            if detected is not None:
                with contextlib.suppress(manual_alignment.ManualAlignmentError):
                    bubbles, markers = original_overlay.projected_overlay(
                        manual_alignment.project_template(
                            template, detected.ordered(), detected.top_side
                        )
                    )
        view.set_overlay((), bubbles, markers)
        view.set_overlay_visible(
            zones=False,
            bubbles=bool(bubbles),
            empty=bool(bubbles),
            markers=bool(markers),
            status_symbols=False,
            status_colors=False,
        )

    def _start_from_detected_markers(self, placing: bool) -> None:
        """Entering placement on a registered sheet: start from what was detected.

        The operator then moves only the marker that is wrong, watching the
        template's bubbles follow, rather than clicking all four again.
        """
        bar = self.marker_bar
        if not placing or bar.points:
            return
        detected = self._detected_alignment()
        if detected is None:
            return
        self._estimated_point = None
        bar.set_top_side(detected.top_side)
        bar.set_points(list(detected.ordered()))
        bar.set_status(
            "Starting from the detected markers. Click near a marker to move it, or "
            "change which edge is the top; the bubbles follow. Approve to re-read."
        )

    def _current_source_path(self) -> Path | None:
        """The loaded sheet's file, when it is the selected conflict's sheet and on screen."""
        bundle = self.state.bundle
        if bundle is None or bundle.original is None or self.current_conflict() is None:
            return None
        return bundle.path if bundle.path == self._loading_path else None

    def _estimate_markers(self) -> None:
        """Detect the visible markers in the background and complete a fourth."""
        path = self._current_source_path()
        if path is None or self.state.template is None:
            return
        worker = MarkerEstimateWorker(path, self.state.template, self)
        worker.ready.connect(lambda outcome: self._on_markers_estimated(outcome, path))
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        self.marker_bar.set_busy(True, "Looking for the alignment markers...")
        worker.start()

    def _on_markers_estimated(self, outcome: object, source: Path | None = None) -> None:
        """Show an automatic estimate for the operator to check."""
        self.marker_bar.set_busy(False)
        if source is not None and self._current_source_path() != source:
            return  # the operator has moved to another sheet since asking
        if isinstance(outcome, str):
            self.marker_bar.set_status(outcome)
            return
        if not isinstance(outcome, manual_alignment.MarkerEstimate):
            return
        corners = [c for c in manual_alignment.IMAGE_CORNERS if c in outcome.points]
        estimated = outcome.points.get(outcome.estimated) if outcome.estimated else None
        self._estimated_point = estimated
        if outcome.top_side is not None:
            self.marker_bar.set_top_side(outcome.top_side)
        self.marker_bar.set_points(
            [outcome.points[c] for c in corners],
            estimated=estimated,
            estimated_corner=outcome.estimated,
        )
        self.marker_bar.set_status(outcome.message())

    def _apply_placed_markers(self) -> None:
        """Confirm, then re-read the sheet with the placed markers."""
        conflict = self.current_conflict()
        bar = self.marker_bar
        database = self.database
        template = self.state.template
        if conflict is None or database is None or template is None or len(bar.points) != 4:
            return
        if self._current_source_path() is None:
            bar.set_status("Wait for this sheet to load before approving its markers.")
            return
        if not self.state.reviewer:
            bar.set_status("Set the operator name first: the approval is recorded against it.")
            return
        if not self._confirm_placed_markers():
            return

        scan_id = conflict.scan_id
        points = bar.points
        top_side = bar.top_side()
        reviewer = self.state.reviewer
        estimated = bar.estimated_corner

        def reread() -> object:
            return manual_alignment.reread_with_markers(
                database,
                scan_id=scan_id,
                template=template,
                points=points,
                top_side=top_side,
                reviewer=reviewer,
                estimated_corner=estimated,
            )

        worker = ManualRereadWorker(reread, self)
        worker.done.connect(lambda message: self._on_manual_reread(scan_id, message))
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        bar.set_busy(True, "Re-reading the sheet with the placed markers...")
        worker.start()

    def _confirm_placed_markers(self) -> bool:
        """Ask the operator to approve the re-read. Separate so tests can answer it."""
        bar = self.marker_bar
        box = QMessageBox(self)
        box.setObjectName("approveMarkersDialog")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Re-read with these markers?")
        box.setText(
            "Re-read this sheet aligned to the four markers shown? "
            f"{bar.top_side().label}."
        )
        box.setInformativeText(
            ("One marker was estimated from the other three. " if bar.estimated_corner else "")
            + "The answers will count, but the sheet stays flagged as manually "
            f"aligned and the approval is recorded against {self.state.reviewer}."
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        approve = box.addButton("Approve and re-read", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        return box.clickedButton() is approve

    def _on_manual_reread(self, scan_id: int, message: str) -> None:
        """Adopt the re-read: refresh the queue, or say why nothing changed."""
        self.marker_bar.set_busy(False)
        if message:
            self.marker_bar.set_status(message)
            return
        self.marker_bar.reset()
        self._loaded_scan_id = None
        self.state.bundle = None
        self.refresh_queue()
        self.marker_bar.set_status(
            "Re-read with the placed markers. The sheet stays flagged as manually aligned."
        )
        self.manual_alignment_applied.emit(scan_id)
        # Its values changed, so every stage that reads them redraws.
        self.lifecycle_changed.emit(scan_id)

    def _describe_original_location(self, conflict: ConflictRecord) -> None:
        """Say where on the *original* scan the disputed field sits.

        The original is in the scanner's own pixels, not the canonical page, so
        the overlay coordinates every other view uses do not apply to it -
        drawing them here would put the highlight in the wrong place while
        looking perfectly plausible. Instead the disputed centre is mapped back
        through the engine's own inverse transform and reported as a
        coordinate, so a reviewer can find it without being misled.
        """
        bundle = self.state.bundle
        bubbles = self._conflict_bubbles(conflict)
        if bundle is None or bundle.result is None or not bubbles:
            self.original_note.setText(
                "The original scan, exactly as it arrived. Field overlays are drawn "
                "on the rectified page, not here."
            )
            return
        centre = (
            sum(item.x for item in bubbles) / len(bubbles),
            sum(item.y for item in bubbles) / len(bubbles),
        )
        mapped = map_canonical_to_source(bundle.result, [centre])
        if not mapped:
            self.original_note.setText(
                "The original scan, exactly as it arrived. This sheet has no usable "
                "transform, so the disputed field cannot be located on it."
            )
            return
        x, y = mapped[0]
        self.original_note.setText(
            f"The original scan, exactly as it arrived (never modified). "
            f"{conflict.field.describe()} sits near x={x:.0f}, y={y:.0f} in this "
            f"image's own pixels."
        )

    def _clear_views(self) -> None:
        """Empty every view and the evidence panel."""
        for view in (self.zoom_view, self.normalised_view, self.original_view):
            view.clear()
        self.original_note.setText("")
        self.machine_summary_label.setText("Select a conflict from the queue.")
        self.evidence_label.setText("")
        self.choice_heading.setText("YOUR DECISION")
        self._set_provenance_strip("", "", "")
        self.sheet_progress_label.setText("")
        self.clear_pending()
        self._clear_choices()

    def _current_view(self) -> ScanPreviewView:
        """The image view the visible tab is showing."""
        index = self.view_tabs.currentIndex()
        if index == NORMALISED_TAB_INDEX:
            return self.normalised_view
        if index == ORIGINAL_TAB_INDEX:
            return self.original_view
        return self.zoom_view

    # ------------------------------------------------------------------
    # Evidence, choices, provenance
    # ------------------------------------------------------------------
    def _refresh_evidence(self, conflict: ConflictRecord) -> None:
        """Render what the machine saw, in summary and in full."""
        bundle = self.state.bundle
        result = bundle.result if bundle is not None else None
        assessment = result.scan_quality if result is not None else None
        shape = self._field_shape_for(conflict)
        current = join_field_value(self.current_field_values(shape)) if shape is not None else ""
        self.machine_summary_label.setText(
            _machine_summary_html(conflict, self._machine_marks(conflict), current)
        )
        evidence = _evidence_html(conflict, assessment)
        if conflict.field.kind is FieldKind.SET_CODE:
            evidence += self._set_reading_html(current or conflict.observation.value)
        self.evidence_label.setText(evidence)

    def describe_set_reading(self, paper_value: str) -> str:
        """``"Set 10 (A on sheet)"`` for a set code read or corrected on the paper.

        The logical set the paper's mark names, through
        :mod:`omr_scanner.services.set_identity`; ``""`` when no project is
        open, the value is empty, or it names no defined set.
        """
        database = self.database
        if database is None or not paper_value:
            return ""
        identity = set_identity.load(database)
        found = identity.for_reading(paper_value)
        if found is None:
            return ""
        return identity.describe(found.code, as_read=paper_value)

    def _set_reading_html(self, paper_value: str) -> str:
        """One evidence line naming the logical set a set-code reading means."""
        label = self.describe_set_reading(paper_value)
        if not label:
            return ""
        return f"Reads as: <b>{html.escape(label)}</b><br>"

    def _refresh_sheet_progress(self, conflict: ConflictRecord) -> None:
        """Say where in this sheet the reviewer is, and how much is left.

        ``Conflict 3 of 8 - 5 unresolved`` rather than the previous
        ``This sheet: 8 conflict(s), 8 unresolved``. The old wording answered a
        question nobody was asking: a reviewer part-way through a sheet needs
        to know how far through it they are, and a count that did not move as
        they worked told them nothing about that.

        The ordinal counts the sheet's conflicts **in the queue's own order**,
        because that is the order the reviewer is walking them in, while the
        unresolved figure comes from the database - so a filtered queue cannot
        make a sheet look finished when it is not.
        """
        database = self.database
        if database is None or self.state.batch_id is None:
            self.sheet_progress_label.setText("")
            return
        counts = count_conflicts_for_scan(
            database, self._sheet_batch(conflict.scan_id), conflict.scan_id
        )
        # Counted over **the sheet**, not over the filtered queue. A
        # denominator taken from the queue shrinks as the reviewer works -
        # "1 of 1" on the last conflict of eight - which reads as though the
        # sheet had one problem rather than as progress through eight.
        on_sheet = [
            item
            for item in self.state.sheet_conflicts
            if item.scan_id == conflict.scan_id
            and item.state is not ConflictState.WITHDRAWN
        ]
        position = next(
            (
                index + 1
                for index, item in enumerate(on_sheet)
                if item.conflict_id == conflict.conflict_id
            ),
            0,
        )
        # Every number says what it counts. The header used to read
        # "1 of 1 - 1 unresolved" beside a summary reading "157 unresolved",
        # which are both true of different things and read as a contradiction.
        self.sheet_progress_label.setText(
            f"Conflict <b>{position}</b> of {len(on_sheet)} on this sheet "
            f"&middot; <b>{counts.unresolved}</b> left here "
            f"&middot; <b>{self._batch_unresolved}</b> left in batch"
        )
        self.sheet_progress_label.setToolTip(
            f"Conflict {position} of {len(on_sheet)} on this sheet. "
            f"{counts.open_count} open, {counts.deferred} deferred, "
            f"{counts.resolved} resolved, {counts.withdrawn} withdrawn here. "
            f"The batch has {self._batch_unresolved} unresolved altogether."
        )

    def _clear_choices(self) -> None:
        """Empty the choice row completely, whatever is in it.

        **Every item, not just the buttons.** The row also holds the "this is
        not a value that can be corrected" note and a trailing stretch, and an
        earlier version of this method removed neither - so each visit to a
        sheet-scope conflict appended another copy of the note, and each visit
        to any conflict appended another spacer. After a reviewer had walked
        thirty registration failures the decision panel was thirty slivers of
        wrapped text reading "This is not a", and the value buttons of the next
        conflict were squeezed to nothing by the accumulated stretches.

        Draining the layout is what makes that impossible to reintroduce: there
        is no list of widget kinds to remember to extend.
        """
        while (item := self.choice_layout.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._choice_buttons = []

    def _refresh_choices(self, conflict: ConflictRecord) -> None:
        """Rebuild the value buttons from the *template's own* symbols.

        Never a hard-coded ``A``-``E``. The labels come from
        :func:`~omr_scanner.services.conflict_policy.group_labels`, which reads
        the same ``zone_groups`` recognition itself used - so a six-option
        paper, or a set code whose symbols are ``"10"``, ``"11"``, ``"12"``,
        offers exactly those and nothing else.
        """
        self._clear_choices()
        self.free_value_row.setVisible(False)
        self.free_value_edit.clear()
        # Names the position being edited, so a reviewer choosing a digit does
        # not have to look back at the machine panel to remember which of six
        # roll-number columns they are deciding.
        self.choice_heading.setText(
            f"CHOOSE VALUE FOR {conflict.field.describe().upper()}"
            if conflict.allows_value_correction
            else "YOUR DECISION"
        )

        if not conflict.allows_value_correction:
            note = QLabel(
                "This is not a value that can be corrected. Acknowledge it or "
                "defer it."
            )
            note.setObjectName("choiceUnavailableNote")
            note.setWordWrap(True)
            self.choice_layout.addWidget(note, stretch=1)
            return
        if self.state.template is None:
            return

        labels = group_labels(
            self.state.template, conflict.field.zone_id, conflict.field.group_key
        )
        if not labels:
            # No fixed alphabet for this conflict: a whole identifier, or a
            # duplicate roll number. Free text is the only honest control.
            self.free_value_row.setVisible(True)
            self.free_value_edit.setText(conflict.observation.value)
            return

        for label in (*labels, BLANK_CHOICE):
            button = QPushButton(BLANK_BUTTON_TEXT if label == BLANK_CHOICE else label)
            button.setObjectName(f"choiceButton_{label}")
            # The key is named on the button that does the same thing, because
            # the two are one command - `choose_label` - and a reviewer who
            # never reads the documentation still learns the shortcut.
            key = "B" if label == BLANK_CHOICE else label
            button.setToolTip(
                f"Choose '{label}' for this position"
                + (f" (press {key})" if len(key) == 1 else "")
            )
            button.setAccessibleName(f"Choose {label}")
            scale_widget(
                button, fixed_height=CHOICE_BUTTON_HEIGHT, minimum_width=CHOICE_BUTTON_MIN_WIDTH
            )
            button.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
            )
            button.clicked.connect(
                lambda _checked=False, item=label: self.choose_label(item)
            )
            # "Blank" is a word among symbols, so it is allowed the width one
            # needs; the rest stay a uniform numeric row.
            self.choice_layout.addWidget(button, stretch=2 if label == BLANK_CHOICE else 1)
            self._choice_buttons.append(button)
        self._refresh_choice_states()

    def _refresh_choice_states(self) -> None:
        """Repaint the value buttons in the three states they can be in.

        ============================ =====================================
        state                        what it means
        ============================ =====================================
        plain                        a symbol nobody has said anything about
        amber, outlined              the engine read *this* mark on the paper
        accent, filled               the reviewer has picked it
        ============================ =====================================

        Without the middle one, a position the machine read as ``0-5`` showed
        eleven identical buttons and made the reviewer carry "it was 0 and 5"
        in their head from the panel beside it. The state is set as a dynamic
        property and the appearance comes from the stage's stylesheet, so
        eleven buttons rebuilt on every selection do not each carry a palette.
        """
        conflict = self.current_conflict()
        machine = self._machine_marks(conflict) if conflict is not None else frozenset()
        pending = self.pending
        for button in self._choice_buttons:
            label = button.objectName().removeprefix("choiceButton_")
            value = "" if label == BLANK_CHOICE else label
            if pending is not None and value == pending:
                state = CANDIDATE_CHOSEN
            elif label != BLANK_CHOICE and label in machine:
                state = CANDIDATE_MACHINE
            else:
                state = ""
            if button.property(CANDIDATE_STATE_PROPERTY) == state:
                continue
            button.setProperty(CANDIDATE_STATE_PROPERTY, state)
            # Qt does not re-evaluate a property selector on its own.
            button.style().unpolish(button)
            button.style().polish(button)

    def _refresh_provenance(self, conflict: ConflictRecord) -> None:
        """Say where this conflict's current value comes from.

        Three labelled lines, always in the same order and always all three:

        .. code-block:: text

            Machine result:   (blank)
            Manual decision:  1
            Effective result: 1

        A manual decision changes what a script is worth, so which of the two
        readings is in force has to be answerable at a glance rather than
        inferred from a sentence. Writing the machine's value only when it was
        overridden - which the previous wording did - meant the one case where
        the distinction matters was the one case it was easy to misread.
        """
        database = self.database
        if database is None:
            self._set_provenance_strip("", "", "")
            return
        found = provenance_for(database, conflict.conflict_id)
        machine = found.machine_value or "(blank)"
        picked = self.pending
        if picked is not None:
            manual = picked or "(blank)"
            # "Pending", not the value: nothing has been written, and a strip
            # that showed the chosen value as the effective result would be
            # claiming a decision the ledger does not carry.
            effective = "Pending"
            self.summary_effective.setToolTip(
                "Chosen but not recorded. Confirm to make this the effective value."
            )
        elif found.source is ValueSource.HUMAN:
            manual = found.value or "(blank)"
            effective = found.value or "(blank)"
            self.summary_effective.setToolTip(
                f"Recorded by {found.reviewer} at {found.decided_at}."
            )
        else:
            manual = "—"
            effective = found.value or "(blank)"
            self.summary_effective.setToolTip("The machine's reading; not yet reviewed.")
        self._set_provenance_strip(machine, manual, effective)

    def _set_provenance_strip(self, machine: str, manual: str, effective: str) -> None:
        """Write the three columns of the comparison strip."""
        for label, caption, value in (
            (self.summary_machine, "MACHINE", machine),
            (self.summary_manual, "MANUAL", manual),
            (self.summary_effective, "EFFECTIVE", effective),
        ):
            label.setText(
                f"<span style='color:{Color.TEXT_TERTIARY};font-size:9pt;'>"
                f"{caption}</span><br><b>{value or '&mdash;'}</b>"
            )

    def provenance_summary(self) -> tuple[str, str, str]:
        """The strip's three values as plain text, for a test or a reader.

        The strip is rich text in three widgets; this is the one place that
        says what it currently claims, so an assertion does not have to parse
        markup to find out.
        """
        return tuple(  # type: ignore[return-value]
            label.text().split("<br>")[-1].removeprefix("<b>").removesuffix("</b>")
            for label in (
                self.summary_machine,
                self.summary_manual,
                self.summary_effective,
            )
        )

    def _refresh_reviewer_label(self) -> None:
        """Show who decisions will be recorded against.

        A badge rather than a sentence with a row to itself. It still has to be
        visible - nobody may record a decision believing somebody else's name
        is on it - but it is audit metadata, not a control, and it was taking
        prime space in the panel the reviewer works in.
        """
        if self.state.reviewer:
            self.reviewer_label.setText(f"Operator: <b>{self.state.reviewer}</b>")
            self.reviewer_label.setToolTip(
                f"Every decision here is recorded against {self.state.reviewer}. "
                "Change it in File > Settings."
            )
        else:
            self.reviewer_label.setText(
                f"<span style='color:{Color.DESTRUCTIVE};'>No operator set</span>"
            )
            self.reviewer_label.setToolTip(
                "Set your reviewer name in File > Settings. A correction cannot "
                "be saved without one."
            )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _selected_reason(self) -> ReasonCode:
        """The reason code the combo currently shows."""
        value = self.reason_combo.currentData()
        try:
            return ReasonCode(value)
        except ValueError:  # pragma: no cover - the combo is built from the enum
            return ReasonCode.OTHER

    def accept_machine(self) -> bool:
        """Record that the reviewer inspected this conflict and agreed."""
        if self._editing_text():
            return False
        return self._act(
            lambda database, conflict: accept_machine_value(
                database, conflict.conflict_id, reviewer=self.state.reviewer
            ),
            "accept",
            advance=True,
        )

    def choose_label(self, label: str) -> bool:
        """Pick the value one of the offered symbols stands for.

        Args:
            label: A symbol the template prints for this group, or
                :data:`BLANK_CHOICE`.

        Returns:
            Whether the choice was accepted.

        **Picks; does not commit.** The ring lands on the bubble, the
        comparison strip shows what the effective value *would* become, and
        nothing is written until :meth:`confirm_resolution`. A correction
        changes what a script is worth, and a single mis-click deciding it -
        with no moment in between to see that the ring landed on the bubble the
        reviewer meant - is the accidental edit this stage exists to prevent.

        **The one path a value takes, whether it arrived from a button or a
        key.** The buttons call this, the digit keys call this, and there is no
        second implementation for either to drift from.

        Refuses silently when the active conflict does not offer ``label``. A
        reviewer pressing ``7`` on a set-code position printed ``A``-``D`` has
        typed something this sheet has no answer to.
        """
        if self._editing_text():
            return False
        conflict = self.current_conflict()
        if conflict is None or not conflict.allows_value_correction:
            return False
        if label != BLANK_CHOICE and label not in self._offered_labels(conflict):
            return False
        self.state.pending = {
            conflict.conflict_id: "" if label == BLANK_CHOICE else label
        }
        self._refresh_pending_display()
        return True

    @property
    def pending(self) -> str | None:
        """The value picked for the conflict on screen, or ``None``."""
        conflict = self.current_conflict()
        if conflict is None:
            return None
        return self.state.pending.get(conflict.conflict_id)

    def clear_pending(self) -> None:
        """Forget every uncommitted choice."""
        self.state.pending = {}

    def _refresh_pending_display(self) -> None:
        """Show an uncommitted choice everywhere it has to be visible."""
        conflict = self.current_conflict()
        self._refresh_choice_states()
        self._refresh_lanes()
        if conflict is not None:
            self._refresh_provenance(conflict)
        self._refresh_controls()

    def confirm_resolution(self) -> bool:
        """Commit whatever the comparison strip says the effective value is.

        One button for the two things a reviewer can be confirming, because
        from their side it is one act - *this is the value, record it*:

        * a value they picked, which is recorded as a correction;
        * the machine's own reading, when it is a value this field could
          carry and they have inspected it and agree.

        Returns ``False`` without writing anything when neither applies - which
        is exactly the multiply-marked case §10 is about, where there is no
        machine reading to confirm and no choice has been made yet.
        """
        if self._editing_text():
            return False
        conflict = self.current_conflict()
        if conflict is None:
            return False
        picked = self.pending
        if picked is not None:
            return self.correct(picked)
        if self._machine_value_is_confirmable(conflict):
            return self.accept_machine()
        return False

    def _machine_value_is_confirmable(self, conflict: ConflictRecord) -> bool:
        """Whether the machine's reading is a value this field could carry.

        **The distinction the old wording hid.** "Accept machine value" was
        offered for every conflict, including a roll-number position the engine
        read as ``0-5``. Accepting that recorded ``0-5`` as the human-decided
        value of one printed digit, which
        :func:`~omr_scanner.services.review_store._substitute_position` then
        substitutes into the identifier - producing a candidate ID no roster
        will ever match, from a button that said the machine was right.

        The backend is unchanged and still able to store it; what changes is
        that the interface no longer offers it as a resolution. A reading is
        confirmable when it is one of the symbols the template prints for this
        group, or a blank - a reviewer confirming "this position really is
        empty" is making a legitimate decision. Where the group has no fixed
        alphabet at all (a whole identifier, a duplicate roll number) the
        machine's value is a whole field value and is confirmable as it stands.
        """
        if not conflict.allows_value_correction:
            # A sheet-scope conflict has no value; acknowledging it is what
            # "confirm" means there, and that is what the backend records.
            return True
        value = conflict.observation.value
        labels = self._offered_labels(conflict)
        if not labels:
            return True
        return value == "" or value in labels

    def _offered_labels(self, conflict: ConflictRecord) -> tuple[str, ...]:
        """The symbols the template prints for this conflict's group."""
        if self.state.template is None:
            return ()
        return group_labels(
            self.state.template, conflict.field.zone_id, conflict.field.group_key
        )

    # ------------------------------------------------------------------
    # Correcting a whole field in one action
    # ------------------------------------------------------------------
    @property
    def field_edit_toggle(self) -> QToolButton:
        """The field-editor button for the selected record's own field.

        The Student ID button unless a set-code record is selected. Both are
        offered at once (:attr:`field_edit_buttons`); this names the one ``E``
        opens.
        """
        return self.field_edit_buttons[self._contextual_field_kind()]

    def _contextual_field_kind(self) -> FieldKind:
        """Which identity field ``E`` and the machine panel refer to."""
        conflict = self.current_conflict()
        if conflict is not None and conflict.field.kind is FieldKind.SET_CODE:
            return FieldKind.SET_CODE
        return FieldKind.IDENTIFIER

    def sheet_field_shape(self, kind: FieldKind) -> FieldShape | None:
        """The shape of one identity field on the sheet being reviewed, or ``None``.

        **A property of the sheet, not of the selected record.** It does not
        ask whether that field has a conflict: a Student ID read confidently in
        every position, or one whose conflicts are all settled, is still one an
        operator may need to correct. The zone is the one recognition itself
        read the field from, and the shape comes from the template.

        ``None`` when the loaded sheet never rectified - with no trustworthy
        association between the template's positions and the paper, a typed
        field value could not be mapped onto bubbles honestly - or when the
        sheet is still loading, or the template has no such field.
        """
        conflict = self.current_conflict()
        if self.state.template is None or conflict is None:
            return None
        bundle = self.state.bundle
        if bundle is None or bundle.result is None or bundle.result.preview is None:
            return None
        if self._loaded_scan_id != conflict.scan_id:
            return None
        result = bundle.result
        zone_id = (
            result.identifier_zone_id
            if kind is FieldKind.IDENTIFIER
            else result.set_code_zone_id
        )
        if not zone_id:
            return None
        return field_shape(self.state.template, zone_id)

    def _field_shape_for(self, conflict: ConflictRecord | None) -> FieldShape | None:
        """The identity field one record is about, on its sheet, or ``None``.

        ``None`` for a record that is not about the Student ID or the set code.
        A duplicate-ID record and a whole-field record *are* about the Student
        ID, so they get its shape like any position of it.
        """
        if conflict is None or not conflict.field.kind.is_record_identity:
            return None
        return self.sheet_field_shape(conflict.field.kind)

    def _sheet_records(self) -> list[ConflictRecord]:
        """The review records of the sheet being worked, in every state."""
        conflict = self.current_conflict()
        scan_id = conflict.scan_id if conflict is not None else -1
        return [item for item in self.state.sheet_conflicts if item.scan_id == scan_id]

    def current_field_values(self, shape: FieldShape) -> list[str]:
        """The field as it currently reads, one entry per printed position.

        See :func:`~omr_scanner.services.field_edit.current_field_values`,
        which the Attendance stage's script inspector uses too.
        """
        return field_values_now(
            shape,
            self._sheet_records(),
            self.state.sheet_provenance,
            self._machine_characters(shape),
        )

    def _machine_characters(self, shape: FieldShape) -> dict[int, str]:
        """What the engine read at each position of one field, freshly re-read."""
        bundle = self.state.bundle
        return machine_characters(bundle.result if bundle is not None else None, shape)

    def _split_field_value(self, shape: FieldShape, text: str) -> list[str] | None:
        """Split typed text into one symbol per printed position, or ``None``.

        Delegates to :func:`~omr_scanner.services.conflict_policy.split_field_value`,
        the one parser every field consumer shares, so the editor, the preview
        and the stored effective value agree on what a position is.
        """
        return split_field_value(shape, text)

    def _field_edit_text(self) -> str:
        """What the field editor holds, as the value to write on the *paper*.

        For the set code, a typed **logical** code of a set printed as another
        mark is translated to that mark - typing ``10`` for a Set 10 printed as
        ``A`` records ``A``, because the review ledger keeps what the paper
        says and the template's set field offers ``A``, not ``10``. The
        translation is set identity's
        (:meth:`~omr_scanner.domain.set_identity.SetIdentity.physical_for_logical`);
        anything else is passed through unchanged.
        """
        text = self.field_edit_input.text()
        database = self.database
        if self.state.editing_kind is not FieldKind.SET_CODE or database is None:
            return text
        identity = set_identity.load(database)
        found = identity.logical(text)
        if found is None or not found.physical_mark:
            return text
        return identity.physical_for_logical(found.code)

    def _validate_field_value(
        self, shape: FieldShape, text: str
    ) -> tuple[list[str] | None, str]:
        """Check typed text against the template; see ``validate_field_value``."""
        return validate_field_value(shape, text)

    def _field_edit_plan(self, shape: FieldShape, values: Sequence[str]) -> FieldEditPlan:
        """Decide which positions a typed value would change, and how.

        See :func:`~omr_scanner.services.field_edit.plan_field_edit`: disputed
        positions, earlier decisions, and confident readings - the last kept
        apart as overrides the operator is warned about.
        """
        return plan_field_edit(
            shape,
            values,
            self._sheet_records(),
            self.state.sheet_provenance,
            self._machine_characters(shape),
        )

    def _machine_observation_at(self, shape: FieldShape, position: int) -> MachineObservation:
        """What the engine read at one position, as an override record keeps it."""
        bundle = self.state.bundle
        return machine_observation_at(
            bundle.result if bundle is not None else None, shape, position
        )

    def _confirm_override(
        self, shape: FieldShape, overrides: dict[int, tuple[str, str]]
    ) -> bool:
        """Ask before a typed value overrules a confident machine reading.

        Only ever shown when :attr:`FieldEditPlan.overrides` is non-empty:
        correcting positions that were already in dispute is what Apply means,
        and warning about it would teach the operator to click through this.
        Cancel is the default, so a stray Enter changes nothing.
        """
        box = QMessageBox(self)
        box.setObjectName("fieldOverrideConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Manual field override")
        box.setText(override_warning_text(shape.label, overrides))
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        apply = box.addButton("Apply override", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is apply

    def open_field_editor(self, kind: FieldKind | None = None) -> bool:
        """Open the whole-field editor on one of the sheet's identity fields.

        Args:
            kind: Which field; the selected record's own field when omitted
                (the Student ID unless a set-code record is selected).

        Refuses while the keyboard belongs to a text box, so that typing ``e``
        into the search field does not open an editor behind it.
        """
        if self._editing_text():
            return False
        chosen = kind or self._contextual_field_kind()
        shape = self.sheet_field_shape(chosen)
        conflict = self.current_conflict()
        if shape is None or conflict is None:
            return False
        self.state.editing_field = shape
        self.state.editing_scan_id = conflict.scan_id
        self.state.editing_kind = chosen
        self.field_edit_label.setText(f"Correct {shape.label}")
        self.field_edit_input.setText(join_field_value(self.current_field_values(shape)))
        self.field_edit_row.setVisible(True)
        for item, button in self.field_edit_buttons.items():
            opened = item is chosen
            button.blockSignals(True)
            button.setChecked(opened)
            button.blockSignals(False)
            button.setArrowType(
                Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow
            )
        self.field_edit_input.setFocus()
        # Select-all, because the reviewer is almost always replacing the whole
        # value rather than editing one character of a reading they already
        # know is wrong.
        self.field_edit_input.selectAll()
        self._refresh_field_edit_status()
        return True

    def close_field_editor(self) -> None:
        """Shut the whole-field editor, discarding anything staged in it.

        Hands the keyboard back to the queue. Qt moves focus to the next widget
        in the chain when the focused one is hidden, which landed it in the
        note box - where every shortcut on this page refuses to fire, so the
        reviewer's next keystroke, including ``Ctrl+Z``, did nothing at all.
        """
        self.state.editing_field = None
        self.state.editing_scan_id = None
        self.state.editing_kind = None
        self.field_edit_row.setVisible(False)
        for button in self.field_edit_buttons.values():
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            button.setArrowType(Qt.ArrowType.RightArrow)
        self.clear_pending()
        self._refresh_pending_display()
        self.queue_table.setFocus()

    def _on_field_editor_toggled(self, kind: FieldKind, shown: bool) -> None:
        """Open or shut the editor from one field's own button."""
        if shown:
            if not self.open_field_editor(kind):
                button = self.field_edit_buttons[kind]
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
            return
        if self.state.editing_field is not None:
            self.close_field_editor()

    def _on_field_edit_typed(self, _text: str) -> None:
        """Re-validate and re-stage as the reviewer types."""
        self._refresh_field_edit_status()

    def _refresh_field_edit_status(self) -> None:
        """Validate what is typed, stage it on the sheet, and say what it does.

        Staging as they type is what keeps a field-level correction from being
        an opaque text operation: the positions the value would change light up
        on the paper in the pane above, so the operator can see that the number
        they typed lands on the bubbles they meant before anything is written.
        """
        shape = self.state.editing_field
        if shape is None:
            return
        values, problem = self._validate_field_value(shape, self._field_edit_text())
        self.field_edit_status.setToolTip("")
        self.field_edit_apply.setText(FIELD_EDIT_APPLY_TEXT)
        if values is None:
            self.clear_pending()
            self._refresh_pending_display()
            self.field_edit_status.setText(
                f"<span style='color:{Color.DESTRUCTIVE};'>{problem}</span>"
            )
            self.field_edit_apply.setEnabled(False)
            return

        plan = self._field_edit_plan(shape, values)
        self.state.pending = dict(plan.changes)
        self._refresh_pending_display()

        if plan.is_empty:
            self.field_edit_status.setText(
                f"<span style='color:{Color.TEXT_TERTIARY};'>Already recorded; "
                "nothing to change.</span>"
            )
            self.field_edit_apply.setEnabled(False)
            return

        # Current -> proposed, then which positions move, then - in the
        # warning colour - any confident reading this would overrule.
        before = html.escape(join_field_value(plan.current))
        after = html.escape(join_field_value(plan.proposed))
        positions = ", ".join(str(item + 1) for item in plan.positions)
        # One line: the editor row is one line high, and a second line was
        # clipped. The override warning comes straight after the values, so
        # it is the last thing a narrow row cuts off, not the first.
        parts = [f"<b>{before}</b> &rarr; <b>{after}</b>"]
        parts.extend(
            f"<span style='color:{Color.STATUS_BUSY};'>Position {position + 1} "
            f"&mdash; confident machine read ({html.escape(machine or '(blank)')} "
            f"&rarr; {html.escape(typed or '(blank)')})</span>"
            for position, (machine, typed) in sorted(plan.overrides.items())
        )
        parts.append(f"Changed positions: <b>{positions}</b>")
        if self.state.editing_kind is FieldKind.SET_CODE:
            # Straight after the values, so a narrow row clips it last.
            meaning = self.describe_set_reading(join_field_value(plan.proposed))
            if meaning:
                parts[0] += f" = <b>{html.escape(meaning)}</b>"
        text = (
            f"<span style='color:{Color.TEXT_TERTIARY};'>"
            + " &middot; ".join(parts)
            + "</span>"
        )
        self.field_edit_status.setText(text)
        self.field_edit_status.setToolTip(text)
        # The button says what it will do: an override asks first.
        self.field_edit_apply.setText(
            "Apply override..." if plan.overrides else FIELD_EDIT_APPLY_TEXT
        )
        self.field_edit_apply.setEnabled(bool(self.state.reviewer))

    def _position_of(self, conflict_id: int) -> int:
        """The printed position one conflict is about."""
        record = next(
            (
                item
                for item in self.state.sheet_conflicts
                if item.conflict_id == conflict_id
            ),
            None,
        )
        return record.field.group_key if record is not None else -1

    def apply_field_edit(self) -> bool:
        """Record the typed field value across the positions it settles.

        One transaction, one reason, one note, one operator action - and, under
        it, one ordinary correction per position with the audit event a
        single-digit correction would have had. See
        :func:`~omr_scanner.services.review_store.correct_field`.
        """
        shape = self.state.editing_field
        database = self.database
        conflict = self.current_conflict()
        if shape is None or database is None or conflict is None:
            return False
        if self.state.batch_id is None or not self.field_edit_apply.isEnabled():
            return False
        values, problem = self._validate_field_value(shape, self._field_edit_text())
        if values is None:
            _LOGGER.info("Field edit refused: %s", problem)
            return False
        plan = self._field_edit_plan(shape, values)
        if plan.is_empty:
            return False
        # Asked before anything is written, so Cancel leaves the database, the
        # editor and what is staged on the sheet exactly as they were.
        if plan.overrides and not self._confirm_override(shape, plan.overrides):
            _LOGGER.info(
                "Field edit cancelled at the override warning (%d position(s))",
                len(plan.overrides),
            )
            return False

        scan_id = conflict.scan_id
        bundle = self.state.bundle
        try:
            edit = commit_field_edit(
                database,
                batch_id=self._sheet_batch(scan_id),
                scan_id=scan_id,
                shape=shape,
                # The field being edited - not the selected record, which may
                # belong to the other field on this sheet.
                kind=self.state.editing_kind or conflict.field.kind,
                plan=plan,
                records=self._sheet_records(),
                result=bundle.result if bundle is not None else None,
                reviewer=self.state.reviewer,
                reason=self._selected_reason(),
                reason_text=self.reason_text.toPlainText(),
            )
        except (ReviewError, OMRScannerError) as exc:
            report_error(self, exc, context="Conflict review (field edit)")
            return False

        self.state.last_field_edit = edit
        # A field edit is one action, so it supersedes anything that could have
        # been redone - exactly as a single decision does.
        self.state.redo.clear()
        self.clear_pending()
        self.close_field_editor()
        self.reason_text.clear()
        self._settle(scan_id)
        self.resolution_recorded.emit(conflict.conflict_id)
        self._advance_after(scan_id)
        _LOGGER.info(
            "Scan %d: %s set to %r across %d position(s) by %s",
            scan_id,
            shape.label,
            edit.value,
            edit.conflict_count,
            self.state.reviewer,
        )
        return True

    def _machine_marks(self, conflict: ConflictRecord) -> frozenset[str]:
        """The symbols the engine read as marked in this group.

        Read from the stored observation through
        :func:`~omr_scanner.services.conflict_policy.split_marks`, so the
        interface does not have its own idea of how ``"0-5"`` is written down.
        """
        return frozenset(split_marks(conflict.observation.value))

    def _correct_from_text(self) -> bool:
        """Record the free-text field's value as the correction."""
        return self.correct(self.free_value_edit.text().strip())

    def correct(self, value: str) -> bool:
        """Record a replacement value for the selected conflict."""
        reason = self._selected_reason()
        text = self.reason_text.toPlainText()
        return self._act(
            lambda database, conflict: correct_value(
                database,
                conflict.conflict_id,
                value=value,
                reviewer=self.state.reviewer,
                reason=reason,
                reason_text=text,
            ),
            "correct",
            advance=True,
        )

    def defer_conflict(self) -> bool:
        """Postpone the selected conflict."""
        if self._editing_text():
            return False
        return self._act(
            lambda database, conflict: defer(
                database,
                conflict.conflict_id,
                reviewer=self.state.reviewer,
                reason_text=self.reason_text.toPlainText(),
            ),
            "defer",
        )

    def reopen_conflict(self) -> bool:
        """Reopen a decided conflict so it can be decided again.

        The earlier decision is not removed - it stays in the history with its
        own reviewer, reason and timestamp.
        """
        return self._act(
            lambda database, conflict: reopen(
                database,
                conflict.conflict_id,
                reviewer=self.state.reviewer,
                reason_text=self.reason_text.toPlainText(),
            ),
            "reopen",
        )

    def _act(
        self,
        operation: Callable[[ProjectDatabase, ConflictRecord], object],
        what: str,
        *,
        advance: bool = False,
    ) -> bool:
        """Run one review action, then refresh what it changed.

        Every action goes through here so that the reviewer check, the error
        handling and the refresh are written once. The action itself is one
        transaction inside the service; this function does no persistence of
        its own, and there is deliberately no other path in this page that
        writes a value anywhere.
        """
        database = self.database
        conflict = self.current_conflict()
        if database is None or conflict is None:
            return False
        try:
            operation(database, conflict)
        except (ReviewError, OMRScannerError) as exc:
            report_error(self, exc, context=f"Conflict review ({what})")
            return False

        _LOGGER.info(
            "Conflict %d: %s recorded by %s", conflict.conflict_id, what, self.state.reviewer
        )
        # A fresh decision makes anything previously undone unrepeatable, which
        # is what every undo stack does and what stops a stale redo putting a
        # value back onto a conflict somebody has since decided differently.
        self.state.redo.clear()
        self.reason_text.clear()
        self._settle(conflict.scan_id)
        self.resolution_recorded.emit(conflict.conflict_id)
        if advance:
            self._advance_after(conflict.scan_id)
        return True

    def _settle(self, scan_id: int) -> None:
        """Re-read everything one write changed, without reloading the sheet.

        The order matters. The sheet's conflicts and their provenance are read
        back *before* the queue is rebuilt, so that the overlay is already
        correct when rebuilding moves the selection - otherwise the decision
        just made would flash away and reappear, or, on the last conflict of a
        sheet, never appear at all.
        """
        self._reload_sheet_conflicts(scan_id)
        self._refresh_lanes()
        self.refresh_queue()

    def _advance_after(self, scan_id: int) -> None:
        """Move to the next thing needing a decision, if that is wanted.

        **The sheet is finished before the next one is started.** An operator
        holds one script; making them settle a digit on it and then sending
        them to a different sheet - which is what advancing purely by queue
        order did - means picking the same paper up again later for every
        other problem on it.

        The order is:

        1. the next unresolved conflict on **this sheet**, after the one just
           decided, wrapping to its first;
        2. failing that, the next unresolved conflict in queue order, which is
           the next sheet that needs work;
        3. failing that, nothing - the queue is clear, and
           :meth:`_restore_selection` has already emptied the workspace.

        Called only by the commands that **settle** a conflict. Deferring and
        reopening deliberately do not advance: both are a reviewer saying "come
        back to this", and skipping past it would make the thing they asked to
        see again the thing they cannot find.
        """
        if not self.state.auto_advance:
            return
        if self.select_next_on_sheet(scan_id):
            return
        self.select_next_unresolved()

    def select_next_on_sheet(self, scan_id: int) -> bool:
        """Select the next conflict still needing a decision on one sheet.

        Args:
            scan_id: The sheet to stay on.

        Returns:
            Whether one was found. ``False`` means the sheet is finished, and
            is what sends the reviewer to the next one.

        Deferred conflicts are passed over for the same reason
        :meth:`_select_unresolved` passes over them: deferring is "not this
        one, not now", and looping back to it would make finishing a sheet
        impossible.
        """
        rows = [
            index
            for index, item in enumerate(self.state.conflicts)
            if item.scan_id == scan_id and item.state is ConflictState.OPEN
        ]
        if not rows:
            return False
        current = self.queue_table.currentRow()
        row = next((item for item in rows if item > current), rows[0])
        self.queue_table.selectRow(row)
        return True

    # ------------------------------------------------------------------
    # Undo, redo, and taking a whole sheet back
    # ------------------------------------------------------------------
    def undo_last_decision(self) -> bool:
        """Take back the most recent decision recorded anywhere in this batch.

        Batch-wide rather than "whatever is selected", because with
        auto-advance on the conflict just decided is no longer the one on
        screen. The page follows the undo to wherever it landed, so the
        reviewer sees what changed instead of being told that something did.

        Not a visual gesture: the reversal is a persisted, attributed audit
        event, the effective value and the conflict's state are re-derived from
        the ledger, and closing and reopening the project shows the undone
        state, not the decision.
        """
        if self._editing_text():
            return False
        database = self.database
        if database is None or self.state.batch_id is None:
            return False
        target = last_decision(database, self.state.batch_id, session_wide=True)
        if target is None:
            return False
        try:
            # A whole-field edit was one action from where the operator was
            # sitting - they typed one roll number - so one press takes it
            # back, rather than one press per position it happened to write.
            if target.group:
                reversed_commands = undo_field_edit(
                    database,
                    batch_id=self._sheet_batch(target.scan_id),
                    group=target.group,
                    reviewer=self.state.reviewer,
                    reason_text=self.reason_text.toPlainText(),
                )
                if not reversed_commands:
                    return False
                self.state.redo.extend(reversed_commands)
                undone = reversed_commands[-1]
            else:
                undone = undo_decision(
                    database,
                    target.conflict_id,
                    reviewer=self.state.reviewer,
                    reason_text=self.reason_text.toPlainText(),
                )
                self.state.redo.append(undone)
        except (ReviewError, OMRScannerError) as exc:
            report_error(self, exc, context="Conflict review (undo)")
            return False

        _LOGGER.info(
            "Conflict %d: %s undone by %s",
            undone.conflict_id,
            undone.action.value,
            self.state.reviewer,
        )
        self._settle(undone.scan_id)
        self._show_after_undo(undone.conflict_id)
        self.resolution_recorded.emit(undone.conflict_id)
        return True

    def redo_last_decision(self) -> bool:
        """Make again the decision that was most recently taken back.

        Re-issued through the ordinary decision path, so it is recorded as what
        it is: a decision, by whoever is reviewing now, at the time they made
        it. There is no "redo" event in the ledger, because a history that
        claimed a value had been restored rather than chosen would describe
        something nobody did.
        """
        if self._editing_text() or not self.state.redo:
            return False
        database = self.database
        if database is None:
            return False
        entry = self.state.redo[-1]
        try:
            self._reissue(database, entry)
        except (ReviewError, OMRScannerError) as exc:
            report_error(self, exc, context="Conflict review (redo)")
            return False

        self.state.redo.pop()
        self._settle(entry.scan_id)
        self._show_after_undo(entry.conflict_id)
        self.resolution_recorded.emit(entry.conflict_id)
        return True

    def _reissue(self, database: ProjectDatabase, entry: UndoTarget) -> None:
        """Perform one undone command again, with its original value and reason."""
        if entry.action is ReviewAction.ACCEPTED:
            accept_machine_value(
                database, entry.conflict_id, reviewer=self.state.reviewer
            )
        elif entry.action is ReviewAction.CORRECTED:
            correct_value(
                database,
                entry.conflict_id,
                value=entry.value,
                reviewer=self.state.reviewer,
                reason=_reason_or_other(entry.reason),
                reason_text=entry.reason_text,
            )
        elif entry.action is ReviewAction.DEFERRED:
            defer(
                database,
                entry.conflict_id,
                reviewer=self.state.reviewer,
                reason_text=entry.reason_text,
            )
        else:
            reopen(
                database,
                entry.conflict_id,
                reviewer=self.state.reviewer,
                reason_text=entry.reason_text,
            )

    def undo_last_resolved_sheet(self) -> bool:
        """Put the most recently finished sheet back the way it was.

        Every decision of that sheet's last working session is reversed in one
        transaction and the page navigates back to it, so an operator who
        realises on the next sheet that they were looking at the wrong column
        can return to the whole sheet rather than picking its conflicts out of
        the queue one at a time.

        Decisions made on that sheet in an *earlier* sitting are left alone -
        see :func:`~omr_scanner.services.review_store.undo_resolved_sheet`.
        """
        if self._editing_text():
            return False
        database = self.database
        if database is None or self.state.batch_id is None:
            return False
        try:
            found = undo_resolved_sheet(
                database,
                self.state.batch_id,
                reviewer=self.state.reviewer,
                reason_text=self.reason_text.toPlainText(),
                session_wide=True,
            )
        except (ReviewError, OMRScannerError) as exc:
            report_error(self, exc, context="Conflict review (undo sheet)")
            return False
        if found is None:
            return False

        self.state.redo = list(found.reversed_commands)
        _LOGGER.info(
            "Sheet %d: %d decision(s) undone by %s",
            found.scan_id,
            found.decisions,
            self.state.reviewer,
        )
        self._settle(found.scan_id)
        if found.conflict_ids:
            self._show_after_undo(found.conflict_ids[0])
        return True

    def _show_after_undo(self, conflict_id: int) -> None:
        """Select the conflict an undo acted on, widening the filter if needed.

        A conflict that has just been put back is normally in the default
        "Unresolved" view already. A *reopening* that was undone is not - it
        has returned to resolved - so rather than leave the reviewer looking at
        an unrelated row, the state filter is widened once to show them what
        they changed.
        """
        if self.select_conflict_by_id(conflict_id):
            return
        self.state_filter.setCurrentText(FILTER_ALL)
        self.select_conflict_by_id(conflict_id)

    def _on_auto_advance_toggled(self, enabled: bool) -> None:
        """Adopt the auto-advance toggle and tell the window to remember it."""
        self.state.auto_advance = enabled
        self.auto_advance_changed.emit(enabled)

    def set_auto_advance(self, enabled: bool) -> None:
        """Adopt the stored auto-advance preference."""
        self.state.auto_advance = enabled
        # `setChecked` would emit `toggled` and bounce the preference straight
        # back to the window that just supplied it.
        self.auto_advance_action.blockSignals(True)
        self.auto_advance_action.setChecked(enabled)
        self.auto_advance_action.blockSignals(False)

    def show_history(self) -> bool:
        """Open the provenance dialog for the selected conflict."""
        database = self.database
        conflict = self.current_conflict()
        if database is None or conflict is None:
            return False
        dialog = HistoryDialog(conflict, history_for(database, conflict.conflict_id), self)
        dialog.exec()
        return True

    # ------------------------------------------------------------------
    # Enablement
    # ------------------------------------------------------------------
    def _empty_queue_message(self) -> str:
        """Why the queue is empty, and the obvious next step."""
        if self.database is None:
            return "Open a project to review its sheets."
        if self.state.batch_id is None and not self.state.scan_session_id:
            return "No scan session yet. Process scans on the Scan stage first."
        view = self.state_filter.currentText()
        searched = self.search_box.text().strip()
        if searched:
            return (
                f"Nothing in <b>{html.escape(view)}</b> matches "
                f"\u201c{html.escape(searched)}\u201d. "
                "<a href='clear-search'>Clear the search</a>"
            )
        narrowed = bool(self.type_filter.currentData()) or bool(
            self.batch_filter.currentData()
        )
        if view == FILTER_OPEN and not narrowed and not getattr(self, "_batch_unresolved", 0):
            return (
                "<b>Nothing to resolve.</b><br>Every conflict in this session has "
                "been decided. <a href='show-all'>Show all conflicts</a>"
            )
        if narrowed:
            return (
                f"Nothing in <b>{html.escape(view)}</b> for these filters. "
                "<a href='clear-filters'>Clear the Type and Batch filters</a>"
            )
        return f"Nothing in <b>{html.escape(view)}</b>."

    def _on_empty_state_link(self, href: str) -> None:
        """Do what an empty-queue link offers."""
        if href == "show-all":
            self.state_filter.setCurrentText(FILTER_ALL)
        elif href == "clear-search":
            self.search_box.clear()
            self.refresh_queue()
        elif href == "clear-filters":
            self.type_filter.setCurrentIndex(0)
            self.batch_filter.setCurrentIndex(0)
            self.refresh_queue()

    def _refresh_controls(self, *, undo: bool = True) -> None:
        """Enable exactly the controls that can do something right now.

        ``undo=False`` (a live refresh, revised phase 8): the undo / redo
        controls are left as they are - arrivals change nothing the operator
        could take back, and their session-wide lookups are the expensive part.
        """
        if hasattr(self, "queue_empty_state"):
            self.queue_empty_state.refresh()
        conflict = self.current_conflict()
        has_conflict = conflict is not None
        named = bool(self.state.reviewer)
        can_decide = has_conflict and named

        self._refresh_primary_action(conflict, can_decide=can_decide)
        # An operator override is not an open question, so there is nothing to
        # postpone; undo or reopen it instead.
        self.defer_button.setEnabled(
            can_decide
            and conflict is not None
            and not conflict.conflict_type.is_operator_override
        )
        decided = conflict is not None and conflict.state.is_human_touched
        # Shown only when there is something to reopen. A permanently disabled
        # button teaches an operator to stop seeing a third of the action area.
        self.reopen_button.setVisible(decided)
        self.reopen_button.setEnabled(can_decide and decided)
        for button in self._choice_buttons:
            button.setEnabled(can_decide)
        self.free_value_edit.setEnabled(can_decide)
        self.free_value_button.setEnabled(can_decide)
        self._refresh_field_edit_controls(conflict, can_decide=can_decide)
        self.history_button.setEnabled(has_conflict)
        for action in (
            self.previous_action,
            self.next_action,
            self.previous_open_action,
            self.next_open_action,
        ):
            action.setEnabled(bool(self._row_count()))
        rescan = self.rescan_mode
        operational = self.suggestions_mode or self.files_mode
        # The type filter names conflict types, which the Rejected / Rescan
        # view does not list (nor do the suggested-rescan and file views).
        self.type_filter.setEnabled(not rescan and not operational)
        self.reject_button.setEnabled(
            named and not rescan and not operational and self._reject_target() is not None
        )
        self.reject_button.setToolTip(
            "This scan is unusable - folded, clipped, skewed, the wrong page. "
            "Reject it pending a rescan (R). Nothing is deleted."
            if named
            else "Set your reviewer name in File > Settings before rejecting a scan."
        )
        self.flag_button.setEnabled(
            named and not operational and self._reject_target() is not None
        )
        self.accept_all_button.setEnabled(named and self.state.batch_id is not None)
        if undo:
            self._refresh_undo_controls(named=named)
        self._refresh_reviewer_label()

    def _refresh_field_edit_controls(
        self, conflict: ConflictRecord | None, *, can_decide: bool
    ) -> None:
        """Offer each of the sheet's identity-field editors where it can work.

        Per **sheet**, whatever record is selected - see
        :meth:`sheet_field_shape`. Hidden only when the sheet has no such field
        or never rectified: then there is no trustworthy association between
        the template's positions and the paper, and typing an identifier would
        be asserting where bubbles are rather than reading them.
        """
        for kind, button in self.field_edit_buttons.items():
            shape = self.sheet_field_shape(kind)
            button.setVisible(shape is not None)
            button.setEnabled(shape is not None and can_decide)
            if shape is None:
                continue
            button.setText(f"Edit full {shape.label}...")
            button.setToolTip(
                f"Type the whole {shape.label} once ({shape.length} positions). "
                "Settles every disputed position; changing a position the "
                "machine read confidently is an audited override and asks first"
            )
        editing = self.state.editing_field
        if editing is None:
            return
        still_offered = any(
            (shape := self.sheet_field_shape(kind)) is not None
            and shape.zone_id == editing.zone_id
            for kind in self.field_edit_buttons
        )
        moved = conflict is None or conflict.scan_id != self.state.editing_scan_id
        if moved or not still_offered:
            # A value typed for one script is never carried to another.
            self.close_field_editor()

    def _refresh_primary_action(
        self, conflict: ConflictRecord | None, *, can_decide: bool
    ) -> None:
        """Say what the primary button would do, and whether it can do it.

        Three different sentences, because they are three different acts and
        an operator working at speed reads the button rather than reasoning
        about the state behind it:

        * **Confirm 5** - a value has been picked and will be recorded;
        * **Confirm machine reading** - the engine's value is one this field
          could carry, and confirming it says a person checked;
        * **Choose a value first** - disabled, for the multiply-marked case
          where there is nothing to confirm yet. See
          :meth:`_machine_value_is_confirmable`.
        """
        if conflict is None:
            self.confirm_button.setVisible(True)
            self.confirm_button.setEnabled(False)
            self.confirm_button.setText("Confirm resolution")
            self.confirm_button.setToolTip(
                "Unavailable: select a conflict in the list first."
            )
            return

        picked = self.pending
        if picked is not None:
            shown = picked or BLANK_BUTTON_TEXT.lower()
            self.confirm_button.setVisible(True)
            self.confirm_button.setText(f"Confirm '{shown}'")
            self.confirm_button.setToolTip(
                f"Record '{shown}' as this position's value, against your name "
                "and the reason below (Enter)"
            )
            self.confirm_button.setEnabled(can_decide)
            return

        # Already decided, and nothing new picked. There is nothing to confirm,
        # and Reopen - which is now visible - is the action that applies. A
        # button reading "Choose a value first" here would be telling the
        # operator to fix something that is not broken.
        if conflict.state.is_human_touched:
            self.confirm_button.setVisible(False)
            self.confirm_button.setEnabled(False)
            return
        self.confirm_button.setVisible(True)

        if not conflict.allows_value_correction:
            # A page that would not rectify or a file that would not decode is
            # not a value, so "confirm the machine reading" would be confirming
            # nothing. Acknowledging is what the backend records here, and it
            # is what the button should say.
            self.confirm_button.setText("Acknowledge")
            self.confirm_button.setToolTip(
                "Record that you have seen this. It settles the conflict "
                "without changing any value (Enter)"
            )
            self.confirm_button.setEnabled(can_decide)
            return

        if self._machine_value_is_confirmable(conflict):
            self.confirm_button.setText("Confirm machine reading")
            self.confirm_button.setToolTip(
                "Record that you inspected this and the machine was right (Enter)"
            )
            self.confirm_button.setEnabled(can_decide)
            return

        # The multiply-marked case. There is no single value to confirm, so the
        # button says what is missing rather than offering to store a reading
        # the field cannot carry.
        self.confirm_button.setText("Choose a value first")
        self.confirm_button.setToolTip(
            f"The machine read '{conflict.observation.value}', which is not one "
            "value this position can hold. Choose one of the values above, "
            "choose Blank, or defer."
        )
        self.confirm_button.setEnabled(False)

    def _refresh_undo_controls(self, *, named: bool) -> None:
        """Enable and describe the three reversal controls.

        Each one says what it would actually take back. "Undo decision" with no
        idea what it would undo is how an operator ends up pressing it to find
        out - on a stage where finding out means changing what a script is
        worth.
        """
        database = self.database
        batch = self.state.batch_id
        # The two session-wide lookups below cost a session population each
        # (most of a second at 10,000 sheets). They change only when the audit
        # ledger does, so they are recomputed only then (revised phase 8) -
        # not on every selection change.
        key = (
            (id(database), batch, review_store.history_watermark(database))
            if database is not None and batch is not None
            else None
        )
        if database is None or batch is None:
            self._undo_key, self._undo_target, self._undo_sheet = None, None, None
        elif self._undo_key != key:
            self._undo_key = key
            self._undo_target = last_decision(database, batch, session_wide=True)
            self._undo_sheet = last_resolved_sheet(database, batch, session_wide=True)
        target = self._undo_target
        self.undo_action.setEnabled(named and target is not None)
        self.undo_action.setToolTip(
            f"Undo {target.describe} (Ctrl+Z)"
            if target is not None
            else "Undo the last decision (Ctrl+Z) - nothing to undo yet"
        )

        entry = self.state.redo[-1] if self.state.redo else None
        self.redo_action.setEnabled(named and entry is not None)
        self.redo_action.setToolTip(
            f"Redo {entry.describe} (Ctrl+Y)"
            if entry is not None
            else "Redo the decision you last undid (Ctrl+Y) - nothing to redo"
        )

        sheet = self._undo_sheet
        self.undo_sheet_action.setEnabled(named and sheet is not None)
        self.undo_sheet_action.setToolTip(
            f"Undo all {sheet.decisions} decision(s) on "
            f"{sheet.scan_name or 'the last sheet you finished'} (Ctrl+Shift+Z)"
            if sheet is not None
            else "Undo the last sheet you finished (Ctrl+Shift+Z) - none yet"
        )

    # ------------------------------------------------------------------
    # Reject & Rescan
    # ------------------------------------------------------------------
    def prompt_reject_current_sheet(self) -> bool:
        """Ask why the sheet on screen is unusable, then reject it.

        Owns the modal :class:`~omr_scanner.gui.review.rescan.RejectScanDialog`
        and nothing else; :meth:`reject_current_sheet` does the work and is
        what a test drives.
        """
        if self._editing_text() or self.rescan_mode:
            return False
        target = self._reject_target()
        database = self.database
        if target is None or database is None or self.state.batch_id is None:
            return False
        scan_id, scan_name = target
        if not self.state.reviewer:
            QMessageBox.information(
                self,
                "Reviewer needed",
                "Set your reviewer name in File > Settings. A rejection is "
                "recorded against the person who made it.",
            )
            return False
        identity = scan_lifecycle.current_identity(database, scan_id)
        sets = project_sets.list_sets(database)
        dialog = RejectScanDialog(
            scan_name,
            identity[0],
            identity[1],
            [item.code for item in sets],
            self,
            set_labels={item.code: item.label_with_mark for item in sets},
        )
        if dialog.exec() != RejectScanDialog.DialogCode.Accepted:
            return False
        reason, note, declared_id, declared_set = dialog.values()
        return self.reject_current_sheet(
            reason, note=note, declared_candidate_id=declared_id, declared_set_code=declared_set
        )

    def reject_current_sheet(
        self,
        reason: RejectionReason,
        *,
        note: str = "",
        declared_candidate_id: str = "",
        declared_set_code: str = "",
    ) -> bool:
        """Reject the sheet on screen, pending a rescan - or expel its candidate.

        :attr:`RejectionReason.EXPELLED` excludes the sheet instead (no rescan);
        the results then show the candidate ``EXPELLED``.

        The sheet the selected conflict is on - or, in *All processed sheets*,
        the selected sheet, which need have no conflict at all. Either way it
        is one rule and one service call.

        The sheet leaves the working queue at once - its conflicts are kept,
        not withdrawn, and come back exactly as they were if the rejection is
        undone - and, with auto-advance on, the next unresolved conflict is
        selected as after any decision that settles a sheet. In the sheet view
        the selection stays on the sheet just rejected, which now says so.
        """
        target = self._reject_target()
        database = self.database
        if target is None or database is None or self.state.batch_id is None:
            return False
        scan_id = target[0]
        try:
            if reason is RejectionReason.EXPELLED:
                # Expelled: the script is cancelled for good - excluded, never
                # rescanned, and the candidate shown EXPELLED in the results.
                scan_lifecycle.exclude_scan(
                    database,
                    scan_id,
                    reviewer=self.state.reviewer,
                    reason=reason,
                    note=note,
                    declared_candidate_id=declared_candidate_id,
                )
            else:
                scan_lifecycle.reject_scan(
                    database,
                    scan_id,
                    reviewer=self.state.reviewer,
                    reason=reason,
                    note=note,
                    declared_candidate_id=declared_candidate_id,
                    declared_set_code=declared_set_code,
                )
        except OMRScannerError as exc:
            report_error(self, exc, context="Reject scan")
            return False
        _LOGGER.info("Scan %d rejected on the Resolve stage by %s", scan_id, self.state.reviewer)
        self.close_field_editor()
        self.clear_pending()
        self.refresh_queue()
        if self.sheets_mode:
            self.select_sheet(scan_id)
        elif self.state.auto_advance:
            # The rejected sheet's rows are gone, and the selection has moved
            # to what now occupies their place. Stay there when that is work
            # to do; otherwise go on to the next unresolved conflict.
            current = self.current_conflict()
            if current is None or current.state is not ConflictState.OPEN:
                self.select_next_unresolved()
        self.lifecycle_changed.emit(scan_id)
        return True

    # ------------------------------------------------------------------
    # Override: accept every open conflict as read
    # ------------------------------------------------------------------
    def prompt_accept_all_as_read(self) -> bool:
        """Confirm, then accept the machine reading of every open conflict.

        Owns the confirmation; :meth:`accept_all_as_read` does the work and is
        what a test drives.
        """
        database = self.database
        if database is None or self.state.batch_id is None:
            return False
        if not self.state.reviewer:
            QMessageBox.information(
                self,
                "Reviewer needed",
                "Set your reviewer name in File > Settings. The override is "
                "recorded against the person who made it.",
            )
            return False
        count = review_store.open_conflict_count(database, self.state.batch_id)
        if not count:
            QMessageBox.information(
                self, "Nothing to accept", "This scan session has no open conflicts."
            )
            return False
        if not self.confirm_accept_all(count):
            return False
        return self.accept_all_as_read() > 0

    def confirm_accept_all(self, count: int) -> bool:
        """Ask before the override. Cancel is the default."""
        box = QMessageBox(self)
        box.setObjectName("acceptAllAsReadConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Accept all as read")
        box.setText(
            f"Accept what the machine read for all {count} open conflict(s) of this "
            "scan session, without reviewing them?"
        )
        box.setInformativeText(
            "Each is resolved with its machine reading: an unclear or double-marked "
            "answer is marked by the scoring rules, an unread or duplicate Roll No. "
            "stays as read, and a sheet that could not be read at all is kept with "
            "no mark. Every decision is recorded against your name and can be "
            "reopened one by one."
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        accept = box.addButton(
            f"Accept {count} as read", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def accept_all_as_read(self) -> int:
        """Accept every open conflict of the session as read. Returns how many."""
        database = self.database
        if database is None or self.state.batch_id is None:
            return 0
        try:
            count = review_store.accept_all_as_read(
                database, self.state.batch_id, reviewer=self.state.reviewer
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="Accept all as read")
            return 0
        self.close_field_editor()
        self.clear_pending()
        self.refresh_queue()
        # Like a rejection, it changes what every later stage reads.
        self.lifecycle_changed.emit(0)
        return count

    def prompt_flag_current_sheet(self) -> bool:
        """Ask what to note about the sheet on screen, then record it.

        Owns the modal :class:`~omr_scanner.gui.evidence_dialogs.SheetNoteDialog`;
        :meth:`flag_current_sheet` records without one and is what tests drive.
        """
        from omr_scanner.gui.evidence_dialogs import SheetNoteDialog

        facts = self._flag_facts()
        if facts is None or self.state.session is None:
            return False
        dialog = SheetNoteDialog(
            self.state.session.root, operator=self.state.reviewer, parent=self,
            scan_id=facts.scan_id, batch_id=facts.batch_id, file_name=facts.file_name,
            image_sha256=facts.image_sha256, detail=facts.detail,
        )
        return dialog.exec() == SheetNoteDialog.DialogCode.Accepted

    def flag_current_sheet(self, category: str, *, detail: str = "", text: str = "") -> bool:
        """Record a note about the sheet on screen. No modal.

        Args:
            category: A :class:`~omr_scanner.services.sheet_notes.NoteCategory` value.
            detail: Where on the sheet; defaults to the selected conflict's field.
            text: The operator's words.

        Returns:
            Whether a note was recorded.
        """
        from omr_scanner.services import sheet_notes

        facts = self._flag_facts()
        if facts is None or self.state.session is None:
            return False
        try:
            sheet_notes.add_note(
                self.state.session.root,
                scan_id=facts.scan_id,
                batch_id=facts.batch_id,
                file_name=facts.file_name,
                image_sha256=facts.image_sha256,
                category=sheet_notes.NoteCategory(category),
                operator=self.state.reviewer,
                detail=detail or facts.detail,
                text=text,
            )
        except OMRScannerError as exc:
            _LOGGER.warning("Sheet note not recorded: %s", exc)
            return False
        return True

    def _flag_facts(self) -> _FlagFacts | None:
        """The sheet a note would be about: ids, file name, hash, default detail."""
        target = self._reject_target()
        database = self.database
        if target is None or database is None:
            return None
        scan_id, file_name = target
        from omr_scanner.services.sheet_notes import sheet_identity

        identity = sheet_identity(database, scan_id)
        batch_id, sha256 = identity if identity is not None else (self.state.batch_id or "", "")
        conflict = None if self.sheets_mode else self.current_conflict()
        detail = ""
        if conflict is not None:
            question = getattr(conflict, "question_number", None)
            detail = f"Q{question}" if question else str(getattr(conflict, "field_label", ""))
        return _FlagFacts(scan_id, str(batch_id), file_name, str(sha256), detail)

    def _reject_target(self) -> tuple[int, str] | None:
        """``(scan id, file name)`` of the sheet *Reject / Rescan* would act on."""
        if self.sheets_mode:
            sheet = self.current_sheet()
            if sheet is None or not sheet.state.is_result_eligible:
                return None
            return sheet.scan_id, sheet.filename
        conflict = self.current_conflict()
        if conflict is None:
            return None
        return conflict.scan_id, conflict.scan_name

    def show_processed_sheets(self) -> None:
        """Switch the queue to the *All processed sheets* inspection view."""
        self.state_filter.setCurrentText(FILTER_SHEETS)

    def current_sheet(self) -> ProcessedSheet | None:
        """The sheet selected in *All processed sheets*, or ``None``."""
        if not self.sheets_mode:
            return None
        row = self.queue_table.currentRow()
        if 0 <= row < len(self.state.sheet_rows):
            return self.state.sheet_rows[row]
        return None

    def select_sheet(self, scan_id: int) -> bool:
        """Select one sheet in the sheet view, if it is listed."""
        for row, sheet in enumerate(self.state.sheet_rows):
            if sheet.scan_id == scan_id:
                self.queue_table.selectRow(row)
                return True
        return False

    def _refresh_sheet_queue(self) -> None:
        """Re-read *All processed sheets*: one SQL page, filtered by the search box.

        The same page size as the conflict queue, and the same "filter in SQL,
        hold detached values" rule: a batch of a hundred thousand sheets costs
        one indexed query per refresh, and no image is loaded until a row is
        selected.
        """
        database = self.database
        batch_id = self.state.batch_id
        if database is None or batch_id is None:  # pragma: no cover - checked by caller
            return
        selected = self.current_sheet()
        self.state.conflicts = []
        self.state.sheet_rows = list(
            scan_lifecycle.processed_sheets(
                database,
                batch_id,
                search=self.search_box.text(),
                limit=QUEUE_PAGE_SIZE,
                session_wide=True,
            )
        )
        self._suppress_selection = True
        self.queue_table.setUpdatesEnabled(False)
        try:
            self.queue_table.clearSelection()
            self.queue_table.setCurrentCell(-1, -1)
            self.queue_table.setRowCount(len(self.state.sheet_rows))
            for row, sheet in enumerate(self.state.sheet_rows):
                issue = (
                    f"{sheet.open_conflicts} awaiting a decision"
                    if sheet.open_conflicts
                    else "No open conflict"
                )
                values = (
                    sheet.filename or f"scan {sheet.scan_id}",
                    sheet.identifier,
                    issue,
                    f"{sheet.state.marker} {sheet.state.label}",
                )
                colour = (
                    _RESCAN_PENDING_COLOR
                    if sheet.state.is_outstanding
                    else _RESCAN_DONE_COLOR
                    if not sheet.state.is_result_eligible
                    else QColor(255, 255, 255)
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setBackground(colour)
                    item.setToolTip(text)
                    self.queue_table.setItem(row, column, item)
        finally:
            self.queue_table.setUpdatesEnabled(True)
            self._suppress_selection = False
        self._refresh_summary()
        if self.decision_stack.currentWidget() is not self.sheet_panel:
            self.decision_stack.setCurrentWidget(self.sheet_panel)
            self._loaded_scan_id = None
            self._note_navigation("")
        if not self.state.sheet_rows:
            self._show_sheet(None)
        else:
            # Select quietly, then show once: one image load per refresh.
            self._suppress_selection = True
            try:
                if selected is None or not self.select_sheet(selected.scan_id):
                    self.queue_table.selectRow(0)
            finally:
                self._suppress_selection = False
            self._on_queue_selection_changed()
        self._refresh_controls()

    def _show_sheet(self, sheet: ProcessedSheet | None) -> None:
        """Show one processed sheet: as it arrived, what it reads as, where it stands."""
        self.clear_pending()
        database = self.database
        if sheet is None or database is None:
            self.sheet_panel.show_sheet(None)
            self.lifecycle_banner.setVisible(False)
            self._clear_views()
            self._refresh_controls()
            return
        effective_id, effective_set = scan_lifecycle.current_identity(database, sheet.scan_id)
        self.sheet_panel.show_sheet(
            sheet,
            effective_id=effective_id,
            effective_set=effective_set,
            can_decide=bool(self.state.reviewer),
        )
        if sheet.state.is_result_eligible:
            self.lifecycle_banner.setVisible(False)
        else:
            colour = Color.DESTRUCTIVE if sheet.state.is_outstanding else Color.TEXT_TERTIARY
            self.lifecycle_banner.setText(
                f"<span style='color:{colour};'><b>{sheet.state.marker} "
                f"{html.escape(sheet.state.label)}</b> &mdash; "
                f"{html.escape(sheet.filename)} does not count towards any result</span>"
            )
            self.lifecycle_banner.setVisible(True)
        self._load_image(Path(scan_source_path(database, sheet.scan_id)))
        self._refresh_controls()

    def show_rejected_rescans(self) -> None:
        """Switch the queue to the *Rejected / Rescan* view."""
        self.state_filter.setCurrentText(FILTER_RESCAN)

    def current_case(self) -> RescanCase | None:
        """The Reject & Rescan case selected in that view, or ``None``."""
        if not self.rescan_mode:
            return None
        row = self.queue_table.currentRow()
        if 0 <= row < len(self.state.rescan_cases):
            return self.state.rescan_cases[row]
        return None

    def select_case(self, scan_id: int) -> bool:
        """Select the case of one rejected scan, if it is in the view."""
        for row, case in enumerate(self.state.rescan_cases):
            if case.scan_id == scan_id:
                self.queue_table.selectRow(row)
                return True
        return False

    def _refresh_rescan_queue(self) -> None:
        """Re-read the *Rejected / Rescan* view: outstanding cases, then completed."""
        database = self.database
        batch_id = self.state.batch_id
        if database is None or batch_id is None:  # pragma: no cover - checked by caller
            return
        selected = self.current_case()
        scrolled_to = self.queue_table.verticalScrollBar().value()
        self.state.conflicts = []
        # Watched-source sheets by the names they arrived with, not their
        # content-addressed copies' (revised phase 8).
        cases = session_sheets.with_original_names(
            database,
            [
                *scan_lifecycle.list_cases(
                    database, batch_id, include_completed=True, session_wide=True
                ),
                # Rejected / excluded sheets (wrong document, expelled, ...) are
                # listed too, after the rescan cases: no rescan is awaited, but
                # an operator looking for "the rejected sheets" must find them,
                # and Restore them from here.
                *scan_lifecycle.list_dispositions(
                    database, batch_id, states=(LifecycleState.EXCLUDED,)
                ),
            ],
            ("scan_id", "source_name"),
            ("replacement_scan_id", "replacement_name"),
        )
        search = self.search_box.text().strip().casefold()
        if search:
            cases = [
                case
                for case in cases
                if search in (case.source_name or "").casefold()
                or search in case.identity.casefold()
                or search in (case.replacement_name or "").casefold()
            ]
        self.state.rescan_cases = cases
        if self.state.live and self.state.scan_session_id:
            # A continuous session: candidates from any scanner of the session,
            # ranked (set agrees, arrived after the rejection, newest), each
            # with its provenance (revised phase 7's matcher).
            candidates = scan_lifecycle.session_possible_rescans(
                database, self.state.scan_session_id
            )
        else:
            candidates = scan_lifecycle.possible_rescans(database, batch_id)
        flat = [(case_id, item) for case_id, found in candidates.items() for item in found]
        shown = session_sheets.with_original_names(
            database, [item for _, item in flat], ("scan_id", "source_name")
        )
        renamed: dict[int, list[ReplacementCandidate]] = {case_id: [] for case_id in candidates}
        for (case_id, _), item in zip(flat, shown, strict=True):
            renamed[case_id].append(item)
        self.state.rescan_candidates = {
            case_id: tuple(found) for case_id, found in renamed.items()
        }
        self._rebuild_rescan_table()
        self._refresh_summary()
        if self.decision_stack.currentWidget() is not self.rescan_panel:
            self.decision_stack.setCurrentWidget(self.rescan_panel)
            self._loaded_scan_id = None
            # A note about the conflict queue says nothing about this view.
            self._note_navigation("")
        if not cases:
            self.queue_table.clearSelection()
            self._show_case(None)
        elif selected is None or not self.select_case(selected.scan_id):
            first = next((i for i, case in enumerate(cases) if case.is_outstanding), 0)
            self.queue_table.selectRow(first)
            self.queue_table.verticalScrollBar().setValue(
                min(scrolled_to, self.queue_table.verticalScrollBar().maximum())
            )
            if self.queue_table.currentRow() == first:
                self._on_queue_selection_changed()
        self._refresh_controls()

    def _rebuild_rescan_table(self) -> None:
        """Rebuild the table from :attr:`ResolvePageState.rescan_cases`."""
        with self._bulk_queue_fill():
            self._fill_rescan_table()

    def _fill_rescan_table(self) -> None:
        self._suppress_selection = True
        self.queue_table.setUpdatesEnabled(False)
        try:
            self.queue_table.clearSelection()
            self.queue_table.setCurrentCell(-1, -1)
            self.queue_table.setRowCount(len(self.state.rescan_cases))
            for row, case in enumerate(self.state.rescan_cases):
                issue = case.reason_label or "Rejected"
                if case.set_code:
                    issue += f" · Set {case.set_code}"
                values = (
                    case.source_name or f"scan {case.scan_id}",
                    case.identity or "(unknown)",
                    issue,
                    f"{case.state.marker} {case.status_text}",
                )
                tip = (
                    f"{case.source_name}\nRejected "
                    + (f"{case.rejected_at:%Y-%m-%d %H:%M}" if case.rejected_at else "")
                    + f" by {case.rejected_by or '-'}"
                    + (
                        f"\nReplaced by {case.replacement_name}"
                        if case.replacement_name
                        else ""
                    )
                    + f"\n{case.file_state.label}"
                )
                colour = (
                    _RESCAN_PENDING_COLOR if case.is_outstanding else _RESCAN_DONE_COLOR
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setBackground(colour)
                    item.setToolTip(tip if column in (0, 3) else text)
                    self.queue_table.setItem(row, column, item)
        finally:
            self.queue_table.setUpdatesEnabled(True)
            self._suppress_selection = False

    def _candidates_for_case(self, case: RescanCase) -> tuple[ReplacementCandidate, ...]:
        """The scans the case panel offers: suggestions, or every scan on request."""
        database = self.database
        if database is None or not case.is_outstanding:
            return ()
        if self.rescan_panel.show_all_button.isChecked():
            # Project-wide, filtered in SQL by the search box and capped.
            return scan_lifecycle.association_choices(
                database,
                case.scan_id,
                search=self.rescan_panel.association_search.text(),
            )
        return self.state.rescan_candidates.get(case.scan_id, ())

    def _on_association_search(self, _text: str) -> None:
        """Re-query the manual association list for what was typed."""
        self._on_show_all_scans(True)

    def _on_show_all_scans(self, _shown: bool) -> None:
        case = self.current_case()
        if case is not None:
            self.rescan_panel.show_case(
                case, self._candidates_for_case(case), can_decide=bool(self.state.reviewer)
            )

    def _show_case(self, case: RescanCase | None) -> None:
        """Display one case in the workspace: its image, its state, its actions."""
        self.state.showing_replacement = False
        self.clear_pending()
        if case is None:
            self.rescan_panel.show_case(None)
            self.lifecycle_banner.setVisible(False)
            self._clear_views()
            self._refresh_controls()
            return
        self.rescan_panel.show_case(
            case, self._candidates_for_case(case), can_decide=bool(self.state.reviewer)
        )
        self._set_banner(case, replacement=False)
        self._load_case_image(case, replacement=False)
        self._refresh_controls()

    def _set_banner(self, case: RescanCase, *, replacement: bool) -> None:
        """Say above the image which scan is on screen and what it is."""
        if replacement:
            text = (
                f"<b>Showing the replacement</b> {html.escape(case.replacement_name)} "
                f"&mdash; the confirmed rescan of {html.escape(case.source_name)}"
            )
            colour = Color.TEXT_TERTIARY
        else:
            text = (
                f"<b>{case.state.marker} {html.escape(case.state.label)}</b> &mdash; "
                f"{html.escape(case.source_name)} does not count towards any result"
            )
            colour = (
                Color.DESTRUCTIVE if case.is_outstanding else Color.TEXT_TERTIARY
            )
        self.lifecycle_banner.setText(f"<span style='color:{colour};'>{text}</span>")
        self.lifecycle_banner.setVisible(True)

    def _load_case_image(self, case: RescanCase, *, replacement: bool) -> None:
        """Decode the rejected original, or its replacement, for inspection."""
        database = self.database
        if database is None:
            return
        for view in (self.zoom_view, self.normalised_view, self.original_view):
            view.clear()
        if not replacement and case.file_state is not FileState.PRESENT:
            when = f" on {case.file_action_at:%Y-%m-%d}" if case.file_action_at else ""
            message = (
                f"{case.file_state.label}{when}. The scan's record, its rejection, "
                "its replacement link and its history are kept."
            )
            self.original_view.set_placeholder(message)
            self.original_note.setText(message)
            self._offer_the_useful_tab(registered=False)
            return
        source = (
            scan_source_path(database, case.replacement_scan_id)
            if replacement and case.replacement_scan_id is not None
            else case.source_path or scan_source_path(database, case.scan_id)
        )
        if not source:
            return
        self._load_image(Path(source))

    def _load_image(self, path: Path) -> None:
        """Decode one scan for inspection, off the GUI thread.

        No template and no re-read: the Rejected / Rescan and sheet views show
        a scan as it arrived. Supersedes any loader still running.
        """
        if not str(path) or str(path) == ".":
            return
        for view in (self.zoom_view, self.normalised_view, self.original_view):
            view.clear()
        if self._worker is not None and self._worker.isRunning():
            self._worker.ready.disconnect()
        worker = OriginalImageWorker(path, self)
        worker.ready.connect(self._on_case_image_ready)
        self._worker = worker
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()

    def _on_case_image_ready(self, bundle: SheetBundle) -> None:
        """Draw a decoded case image. Runs on the GUI thread."""
        shown = self.current_case() if self.rescan_mode else self.current_sheet()
        if shown is None:
            self.sheet_ready.emit()
            return
        message = (
            "A rejected sheet is inspected as it arrived - see the Original scan tab."
            if self.rescan_mode
            else "Shown as it arrived - see the Original scan tab. Its conflicts, if "
            "any, are in the conflict views."
        )
        for view in (self.normalised_view, self.zoom_view):
            view.clear()
            view.set_placeholder(message)
        self._offer_the_useful_tab(registered=False)
        if bundle.original is not None:
            self.original_view.set_placeholder("")
            self.original_view.set_page(
                bundle.original,
                canonical_width=bundle.original.width,
                canonical_height=bundle.original.height,
            )
            self.original_view.set_overlay((), (), ())
            self.original_view.set_scan_quality(None)
            self.original_view.set_overlay_visible(zones=False, bubbles=False, empty=False)
            self.original_view.fit_to_window()
            self.original_note.setText(
                f"{self._arrival_name(bundle.path)}, exactly as it arrived (never modified)."
            )
        else:
            reason = bundle.error or "The image could not be decoded."
            self.original_view.set_placeholder(reason)
            self.original_note.setText(reason)
        self.sheet_ready.emit()

    def show_replacement_image(self, shown: bool) -> None:
        """Compare: show a completed case's replacement, or its original."""
        case = self.current_case()
        if case is None or case.replacement_scan_id is None:
            return
        self.state.showing_replacement = shown
        self._set_banner(case, replacement=shown)
        self._load_case_image(case, replacement=shown)

    def confirm_replacement_for_case(self, replacement_scan_id: int) -> bool:
        """Confirm, explicitly, which scan is the selected case's rescan."""
        case = self.current_case()
        database = self.database
        if case is None or database is None:
            return False
        try:
            scan_lifecycle.confirm_replacement(
                database, case.scan_id, replacement_scan_id, reviewer=self.state.reviewer
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="Confirm replacement")
            return False
        self._after_lifecycle_action(case.scan_id)
        return True

    def undo_reject_for_case(self) -> bool:
        """Undo the selected case's rejection.

        Refused by the service once a replacement is linked - see
        :func:`~omr_scanner.services.scan_lifecycle.undo_reject`.
        """
        case = self.current_case()
        database = self.database
        if case is None or database is None:
            return False
        try:
            if case.state is LifecycleState.EXCLUDED:
                scan_lifecycle.restore_scan(
                    database, case.scan_id, reviewer=self.state.reviewer
                )
            else:
                scan_lifecycle.undo_reject(
                    database, case.scan_id, reviewer=self.state.reviewer
                )
        except OMRScannerError as exc:
            report_error(self, exc, context="Undo reject")
            return False
        self._after_lifecycle_action(case.scan_id)
        return True

    def ask_no_rescan(self, case: RescanCase) -> tuple[RejectionReason, str, str] | None:
        """Ask why no rescan will come. A method so a test can answer it.

        Returns:
            ``(reason, note, expelled Student ID)``, or ``None`` when cancelled.
        """
        dialog = NoRescanDialog(case, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.values()

    def prompt_no_rescan_for_case(self) -> bool:
        """*No Rescan Coming*: exclude the selected outstanding case for good.

        For a sheet rejected for a rescan that will never arrive - or rejected
        under the wrong category. See
        :func:`~omr_scanner.services.scan_lifecycle.exclude_rejected_scan`.
        """
        case = self.current_case()
        database = self.database
        if (
            case is None
            or database is None
            or case.state is not LifecycleState.REJECTED_PENDING_RESCAN
        ):
            return False
        answer = self.ask_no_rescan(case)
        if answer is None:
            return False
        reason, note, candidate_id = answer
        try:
            scan_lifecycle.exclude_rejected_scan(
                database,
                case.scan_id,
                reviewer=self.state.reviewer,
                reason=reason,
                note=note,
                declared_candidate_id=candidate_id,
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="No rescan coming")
            return False
        self._after_lifecycle_action(case.scan_id)
        return True

    def remove_replacement_for_case(self) -> bool:
        """Withdraw a confirmed replacement link, after asking."""
        case = self.current_case()
        database = self.database
        if case is None or database is None:
            return False
        if not self.confirm_remove_replacement(case):
            return False
        try:
            scan_lifecycle.remove_replacement(database, case.scan_id, reviewer=self.state.reviewer)
        except OMRScannerError as exc:
            report_error(self, exc, context="Remove replacement link")
            return False
        self._after_lifecycle_action(case.scan_id)
        return True

    def confirm_remove_replacement(self, case: RescanCase) -> bool:
        """Ask before withdrawing a replacement link. Cancel is the default.

        A method of its own so that a test can answer it instead of a person.
        """
        box = QMessageBox(self)
        box.setObjectName("removeReplacementConfirmation")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Remove replacement link")
        box.setText(
            f"{case.replacement_name or 'The replacement'} will no longer be recorded "
            f"as the rescan of {case.source_name}. The rejected scan goes back to "
            "awaiting a rescan - it is not reactivated. Continue?"
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        remove = box.addButton("Remove link", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is remove

    def prompt_import_rescan(self) -> bool:
        """Ask for rescan image files, then hand them to the Scan stage."""
        if self.state.batch_id is None:
            return False
        patterns = "Scanned sheets (*.png *.jpg *.jpeg *.tif *.tiff *.bmp)"
        paths, _filter = QFileDialog.getOpenFileNames(self, "Import rescan", "", patterns)
        if not paths:
            return False
        return self.request_rescan_import([Path(item) for item in paths])

    def request_rescan_import(self, paths: Sequence[Path]) -> bool:
        """Ask the window to read rescan files into this batch.

        The files are processed like any other scan; nothing links them to a
        rejected sheet until the operator confirms it in this view.
        """
        if self.state.batch_id is None or not paths:
            return False
        self.rescan_import_requested.emit(self.state.batch_id, list(paths))
        return True

    def show_case_history(self) -> bool:
        """Show the selected case's lifecycle history."""
        case = self.current_case()
        database = self.database
        if case is None or database is None:
            return False
        LifecycleHistoryDialog(
            case, scan_lifecycle.lifecycle_history(database, case.scan_id), self
        ).exec()
        return True

    def _after_lifecycle_action(self, scan_id: int) -> None:
        """Re-read the view after a lifecycle write, and tell the window."""
        self.refresh_queue()
        self.lifecycle_changed.emit(scan_id)

    # ------------------------------------------------------------------
    # Provenance of the sheet on screen (revised phase 8)
    # ------------------------------------------------------------------
    def _show_provenance(self, scan_id: int | None) -> None:
        """Say which scanner, batch and original file the sheet on screen came from."""
        database = self.database
        found = (
            session_sheets.sheet_provenance(database, scan_id)
            if database is not None and scan_id is not None
            else None
        )
        self._provenance_names = (
            (found.stored_name, found.original_name) if found is not None else ("", "")
        )
        # A long line is shortened to fit; the tooltip always has all of it.
        self.provenance_context_label.set_provenance(found)

    def _arrival_name(self, path: Path) -> str:
        """The file name an image arrived with - not its content-addressed copy's."""
        stored, original = self._provenance_names
        return original if original and path.name == stored else path.name

    # ------------------------------------------------------------------
    # Suggested rescans (revised phase 8)
    # ------------------------------------------------------------------
    def current_suggestion(self) -> QualitySuggestion | None:
        """The suggested rescan selected in that view, or ``None``."""
        if not self.suggestions_mode:
            return None
        row = self.queue_table.currentRow()
        if 0 <= row < len(self.state.suggestions):
            return self.state.suggestions[row]
        return None

    def select_suggestion(self, scan_id: int) -> bool:
        """Select a suggested rescan by its sheet id (stable across refreshes)."""
        for row, item in enumerate(self.state.suggestions):
            if item.scan_id == scan_id:
                self.queue_table.selectRow(row)
                return True
        return False

    def _refresh_suggestion_queue(self) -> None:
        """Re-read the session's unanswered suggested rescans (one SQL page)."""
        database = self.database
        session_id = self.state.scan_session_id
        if database is None or not session_id:  # pragma: no cover - checked by caller
            return
        selected = self.current_suggestion()
        self.state.conflicts = []
        self.state.rescan_cases = []
        self.state.sheet_rows = []
        self.state.pending_files = []
        found = session_sheets.with_original_names(
            database,
            quality_decisions.outstanding_suggestions(
                database, session_id, limit=QUEUE_PAGE_SIZE
            ),
            ("scan_id", "source_name"),
        )
        allowed = set(self._current_filter().batch_ids)
        if allowed:
            found = [item for item in found if item.batch_id in allowed]
        search = self.search_box.text().strip().casefold()
        if search:
            found = [item for item in found if search in item.source_name.casefold()]
        self.state.suggestions = found
        self._rebuild_rows(
            [
                (
                    item.source_name,
                    "",
                    suggestion_issue(item),
                    "⚠ Suggested rescan",
                )
                for item in found
            ],
            QColor(255, 236, 214),
        )
        self._refresh_summary()
        if self.decision_stack.currentWidget() is not self.suggestion_panel:
            self.decision_stack.setCurrentWidget(self.suggestion_panel)
            self.lifecycle_banner.setVisible(False)
            self._loaded_scan_id = None
            self._note_navigation("")
        if not found:
            self.queue_table.clearSelection()
            self._show_suggestion(None)
        elif selected is None or not self.select_suggestion(selected.scan_id):
            self.queue_table.selectRow(0)
            if self.queue_table.currentRow() == 0:
                self._on_queue_selection_changed()
        self._refresh_controls()

    def _rebuild_rows(self, rows: list[tuple[str, str, str, str]], colour: QColor) -> None:
        """Fill the queue table with plain rows (the operational views)."""
        self._suppress_selection = True
        self.queue_table.setUpdatesEnabled(False)
        try:
            with self._bulk_queue_fill():
                self.queue_table.clearSelection()
                self.queue_table.setCurrentCell(-1, -1)
                self.queue_table.setRowCount(len(rows))
                for row, values in enumerate(rows):
                    for column, text in enumerate(values):
                        item = QTableWidgetItem(text)
                        item.setBackground(colour)
                        item.setToolTip(text)
                        self.queue_table.setItem(row, column, item)
        finally:
            self.queue_table.setUpdatesEnabled(True)
            self._suppress_selection = False

    def _show_suggestion(self, item: QualitySuggestion | None) -> None:
        """Show one suggestion: its evidence, provenance, the policy, and the sheet."""
        self.clear_pending()
        if item is None:
            self.suggestion_panel.show_suggestion(None)
            self._show_provenance(None)
            self._clear_views()
            self._refresh_controls()
            return
        database = self.database
        provenance = (
            session_sheets.sheet_provenance(database, item.scan_id) if database else None
        )
        policy = (
            quality_decisions.session_policy(database, self.state.scan_session_id)
            if database is not None and self.state.scan_session_id
            else None
        )
        self.suggestion_panel.show_suggestion(
            item,
            details=suggestion_details_html(
                item,
                provenance,
                policy,
                student_id=provenance.student_id if provenance is not None else "",
                set_code=provenance.set_code if provenance is not None else "",
            ),
            can_decide=bool(self.state.reviewer),
        )
        self._show_provenance(item.scan_id)
        self._load_for_inspection(item.scan_id)
        self._refresh_controls()

    def _load_for_inspection(self, scan_id: int) -> None:
        """Re-read one sheet to show it with the quality overlay (the existing views)."""
        database = self.database
        if database is None:
            return
        source = scan_source_path(database, scan_id)
        if not source:
            self._clear_views()
            return
        if self.state.template is None:
            # No template: show the scan as it arrived.
            self._load_image(Path(source))
            return
        for view in (self.zoom_view, self.normalised_view, self.original_view):
            view.clear()
        if self._worker is not None and self._worker.isRunning():
            self._worker.ready.disconnect()
        worker = SheetWorker(Path(source), self.state.template, self)
        worker.ready.connect(self._on_inspection_ready)
        self._worker = worker
        self._workers = [running for running in self._workers if running.isRunning()]
        self._workers.append(worker)
        worker.start()

    def _on_inspection_ready(self, bundle: SheetBundle) -> None:
        """Draw a re-read sheet with its scan-quality evidence. GUI thread."""
        result = bundle.result
        if result is not None and result.preview is not None:
            for view in (self.normalised_view, self.zoom_view):
                view.set_page(
                    result.preview,
                    canonical_width=result.canonical_width,
                    canonical_height=result.canonical_height,
                    preview_scale=result.preview_scale,
                )
                view.set_overlay(result.zones, (), ())
                view.set_lanes(())
                # The stored evidence's geometry, where recognition measured
                # one - never an outline invented for a reason without one.
                view.set_scan_quality(result.scan_quality)
                view.set_overlay_visible(zones=True, bubbles=False, empty=False)
                view.fit_to_window()
        else:
            message = _no_rectified_page_message(bundle)
            for view in (self.normalised_view, self.zoom_view):
                view.clear()
                view.set_placeholder(message)
        self._offer_the_useful_tab(registered=result is not None and result.preview is not None)
        if bundle.original is not None:
            self.original_view.set_placeholder("")
            self.original_view.set_page(
                bundle.original,
                canonical_width=bundle.original.width,
                canonical_height=bundle.original.height,
            )
            self.original_view.set_overlay((), (), ())
            self.original_view.set_scan_quality(None)
            self.original_view.set_overlay_visible(zones=False, bubbles=False, empty=False)
            self.original_view.fit_to_window()
            self.original_note.setText(
                f"{self._arrival_name(bundle.path)}, exactly as it arrived (never modified)."
            )
        else:
            reason = bundle.error or "The original scan could not be decoded."
            self.original_view.set_placeholder(reason)
            self.original_note.setText(reason)
        self.sheet_ready.emit()

    def confirm_suggestion(
        self, scan_id: int, *, reason: RejectionReason | None = None, note: str = ""
    ) -> bool:
        """Confirm a suggested rescan: reject the sheet (named, audited). No dialog."""
        database = self.database
        if database is None:
            return False
        try:
            quality_decisions.confirm_suggestion(
                database, scan_id, reviewer=self.state.reviewer, reason=reason, note=note
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="Confirm rescan required")
            return False
        self._after_lifecycle_action(scan_id)
        return True

    def dismiss_suggestion(self, scan_id: int, *, note: str = "") -> bool:
        """Decline a suggested rescan: the sheet is kept as read (named, audited). No dialog."""
        database = self.database
        if database is None:
            return False
        try:
            quality_decisions.dismiss_suggestion(
                database, scan_id, reviewer=self.state.reviewer, note=note
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="Dismiss suggested rescan")
            return False
        self.refresh_queue()
        self.lifecycle_changed.emit(scan_id)
        return True

    def prompt_confirm_suggestion(self) -> bool:
        """Ask for the reason and note, then confirm. Cancel is the default."""
        item = self.current_suggestion()
        if item is None or not self.state.reviewer:
            return False
        dialog = ConfirmSuggestionDialog(item, reviewer=self.state.reviewer, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        return self.confirm_suggestion(item.scan_id, reason=dialog.reason(), note=dialog.note())

    def prompt_dismiss_suggestion(self) -> bool:
        """Ask before declining a suggestion (it stays on record). Cancel is the default."""
        item = self.current_suggestion()
        if item is None or not self.state.reviewer:
            return False
        note, accepted = QInputDialog.getText(
            self,
            "Dismiss suggested rescan",
            f"Keep {item.source_name} exactly as it was read? The suggestion and its evidence "
            f"stay on record; this is recorded against {self.state.reviewer}.\n\n"
            "Note (optional):",
        )
        if not accepted:
            return False
        return self.dismiss_suggestion(item.scan_id, note=note)

    # ------------------------------------------------------------------
    # Files awaiting a decision (revised phase 8)
    # ------------------------------------------------------------------
    def current_file(self) -> PendingFile | None:
        """The waiting file selected in that view, or ``None``."""
        if not self.files_mode:
            return None
        row = self.queue_table.currentRow()
        if 0 <= row < len(self.state.pending_files):
            return self.state.pending_files[row]
        return None

    def select_file(self, intake_file_id: int) -> bool:
        """Select a waiting file by its ledger id."""
        for row, item in enumerate(self.state.pending_files):
            if item.intake_file_id == intake_file_id:
                self.queue_table.selectRow(row)
                return True
        return False

    def _refresh_file_queue(self) -> None:
        """Re-read the session's held, unreadable and unsupported files (one SQL page)."""
        database = self.database
        session_id = self.state.scan_session_id
        if database is None or not session_id:  # pragma: no cover - checked by caller
            return
        selected = self.current_file()
        self.state.conflicts = []
        self.state.rescan_cases = []
        self.state.sheet_rows = []
        self.state.suggestions = []
        found = list(
            intake_decisions.pending_decisions(database, session_id, limit=QUEUE_PAGE_SIZE)
        )
        source = self.source_filter.currentData()
        if source:
            found = [item for item in found if item.source_id == source]
        search = self.search_box.text().strip().casefold()
        if search:
            found = [item for item in found if search in item.file_name.casefold()]
        self.state.pending_files = found
        self._rebuild_rows(
            [
                (item.file_name, item.source_label, item.why, file_state_text(item))
                for item in found
            ],
            QColor(238, 238, 238),
        )
        self._refresh_summary()
        if self.decision_stack.currentWidget() is not self.file_panel:
            self.decision_stack.setCurrentWidget(self.file_panel)
            self.lifecycle_banner.setVisible(False)
            self._loaded_scan_id = None
            self._note_navigation("")
        if not found:
            self.queue_table.clearSelection()
            self._show_file(None)
        elif selected is None or not self.select_file(selected.intake_file_id):
            self.queue_table.selectRow(0)
            if self.queue_table.currentRow() == 0:
                self._on_queue_selection_changed()
        self._refresh_controls()

    def _show_file(self, item: PendingFile | None) -> None:
        """Show one waiting file and exactly the service's options for its state."""
        self.clear_pending()
        self._show_provenance(None)
        session_open = True
        database = self.database
        if item is not None and database is not None and item.scan_session_id:
            info = scan_sessions.get_scan_session(database, item.scan_session_id)
            session_open = info is not None and info.state is ScanSessionState.OPEN
        self.file_panel.show_file(
            item, can_decide=bool(self.state.reviewer), session_open=session_open
        )
        if item is None:
            self._clear_views()
        else:
            self._load_image(Path(item.absolute_path))
        self._refresh_controls()

    def decide_file(self, intake_file_id: int, decision: FileDecision, *, note: str = "") -> bool:
        """Apply the operator's decision to a waiting file (named, audited). No dialog."""
        database = self.database
        if database is None:
            return False
        try:
            intake_decisions.decide_file(
                database, intake_file_id, decision, reviewer=self.state.reviewer, note=note
            )
        except OMRScannerError as exc:
            report_error(self, exc, context="File decision")
            return False
        self.refresh_queue()
        return True

    def prompt_decide_file(self, decision: object) -> bool:
        """Confirm a dismissal (it is final for this file); other decisions act at once."""
        item = self.current_file()
        chosen = decision if isinstance(decision, intake_decisions.FileDecision) else None
        if item is None or chosen is None or not self.state.reviewer:
            return False
        note = ""
        if chosen is intake_decisions.FileDecision.DISMISS:
            note, accepted = QInputDialog.getText(
                self,
                "Dismiss file",
                f"Do not process {item.file_name}? The file is left on disk untouched and its "
                f"record is kept; recorded against {self.state.reviewer}.\n\nNote (optional):",
            )
            if not accepted:
                return False
        return self.decide_file(item.intake_file_id, chosen, note=note)

    # ------------------------------------------------------------------
    # Live refresh while scanning (revised phase 8)
    # ------------------------------------------------------------------
    def on_session_view(self, view: object) -> None:
        """A new session snapshot arrived: refresh the queue if its work changed.

        Never on every tick: only when the snapshot's counts that this stage
        lists changed, and at most every :data:`LIVE_MIN_INTERVAL_S`. Never on
        the GUI thread: the reads run in :class:`LiveQueueReader`'s thread and
        the page only applies them. Never under the operator: a choice being
        staged, the whole-field editor, text being typed or a dialog open defer
        the refresh - and the selected item is kept by its id, so the
        workspace does not jump.
        """
        snapshot = getattr(view, "snapshot", None)
        database = self.database
        if snapshot is None or database is None:
            return
        session_id = str(getattr(snapshot, "scan_session_id", ""))
        if self.state.batch_id is None and not self.state.scan_session_id:
            # Nothing anchored yet (continuous scanning started on an empty
            # session): anchor to it, so new conflicts appear without visiting Scan.
            self.load_session(session_id)
        if session_id != self.state.scan_session_id:
            return
        self.state.live = True
        if (
            self.state.batch_id is None
            and snapshot.running_batches + snapshot.partition.total
            # Possibly the first batch of a session that had none (one cheap
            # query until it exists): anchor the queue to it.
            and session_sheets.session_batches(database, session_id)
        ):
            self.load_session(session_id)
        signature = (
            tuple(snapshot.partition.as_dict().values()),
            *(getattr(snapshot, name) for name in QUEUE_SIGNATURE_FIELDS),
            snapshot.session_state,
        )
        if signature == self._live_signature and not self._live_dirty:
            return
        self._live_signature = signature
        if not self.isVisible() or self._operator_busy():
            self._live_dirty = True
            return
        self._request_live_refresh()

    def _request_live_refresh(self) -> None:
        """Ask the live reader for the queue as it is now (throttled)."""
        database, batch_id = self.database, self.state.batch_id
        if database is None:
            return
        if self.suggestions_mode or self.files_mode:
            # One bounded page query each, no session population: immediate.
            self._live_dirty = False
            self.refresh_queue()
            return
        if batch_id is None:
            return
        now = time.monotonic()
        if now - self._last_live_request < LIVE_MIN_INTERVAL_S:
            self._live_dirty = True  # the next snapshot asks again
            return
        self._last_live_request = now
        self._live_dirty = False
        self._live_generation += 1
        conflict_view = not (self.rescan_mode or self.sheets_mode)
        self._live_reader.request(
            LiveQueueRequest(
                database=database,
                batch_id=batch_id,
                scan_session_id=self.state.scan_session_id,
                view=self.state_filter.currentText(),
                conflict_filter=self._current_filter() if conflict_view else None,
                limit=QUEUE_PAGE_SIZE,
                generation=self._live_generation,
            )
        )

    def _apply_live(self, data: object) -> None:
        """Show a live read - unless it is stale or the operator is busy now. No DB work."""
        if not isinstance(data, LiveQueueData):
            return
        if (
            data.generation != self._live_generation
            or data.view != self.state_filter.currentText()
            or self.database is None
            or self.state.batch_id is None
        ):
            return
        if self._operator_busy():
            self._live_dirty = True
            return
        self.last_live_read_ms = data.elapsed_ms
        self._apply_batch_options(data.batch_options, data.sources)
        self._render_batch_label(
            data.population_text,
            multi=data.multi_batch,
            info=data.session,
            summary=data.batch_summary,
        )
        self._render_summary(data.summary)
        if data.conflicts is None or self.rescan_mode or self.sheets_mode:
            return
        shown = self.current_conflict()
        scrolled_to = self.queue_table.verticalScrollBar().value()
        self._suppress_selection = True
        try:
            self.state.conflicts = list(data.conflicts)
            self._rebuild_queue_table()
            self._restore_selection(shown, scrolled_to)
        finally:
            self._suppress_selection = False
        current = self.current_conflict()
        if current is None:
            if self.state.conflicts:
                self._on_queue_selection_changed()
            # else `_restore_selection` already cleared the workspace
        elif shown is None or current.conflict_id != shown.conflict_id:
            # What was on screen has left this view (decided elsewhere, or
            # withdrawn by a re-read): show deliberately what took its place.
            self._on_queue_selection_changed()
        else:
            self._refresh_controls(undo=False)

    def _apply_batch_options(
        self, options: tuple[tuple[str, str], ...], sources: tuple[object, ...]
    ) -> None:
        """Rebuild the batch (and source) filter only when the session gained a batch."""
        current = tuple(
            str(self.batch_filter.itemData(index)) for index in range(1, self.batch_filter.count())
        )
        if current == tuple(batch for _label, batch in options):
            return
        chosen = self.batch_filter.currentData()
        self.batch_filter.blockSignals(True)
        self.batch_filter.clear()
        self.batch_filter.addItem(ALL_BATCHES, userData="")
        for label, batch in options:
            self.batch_filter.addItem(label, userData=batch)
        index = self.batch_filter.findData(chosen) if chosen else 0
        self.batch_filter.setCurrentIndex(max(0, index))
        self.batch_filter.setEnabled(self.batch_filter.count() > 2)
        self.batch_filter.blockSignals(False)
        self._fill_source_filter(sources)

    def _operator_busy(self) -> bool:
        """Whether a refresh now could disturb what the operator is doing."""
        if self.state.pending or self.state.editing_field is not None:
            return True
        if self._editing_text():
            return True
        app = QApplication.instance()
        return isinstance(app, QApplication) and app.activeModalWidget() is not None

    def _catch_up_on_show(self) -> None:
        """Apply a live refresh that arrived while the stage was hidden."""
        if self._live_dirty and not self._operator_busy():
            self._last_live_request = 0.0
            self._request_live_refresh()

    # ------------------------------------------------------------------
    # Qt overrides
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """Wait for the sheet loader, so no thread outlives the window.

        A ``QThread`` still running when the interpreter tears down makes Qt
        abort the process - on Windows with a bare ``0xC0000409`` and no
        traceback. Decoding a sheet cannot usefully be interrupted part-way, so
        this waits rather than trying to cancel it; it is at most the time one
        image takes to read.

        **Every** loader, not just the most recent: a superseded one is still a
        running thread.
        """
        workers = self._workers
        self._worker = None
        self._workers = []
        for worker in workers:
            if worker.isRunning():
                worker.wait(WORKER_SHUTDOWN_TIMEOUT_MS)
        # The live queue reader (revised phase 8) reads the project database:
        # it is joined before the window releases it.
        self._live_generation += 1
        self._live_reader.shutdown()

    def closeEvent(self, event: object) -> None:
        """Stop the sheet loader before the page disappears."""
        self.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]


def _describe_marks(marks: Sequence[str]) -> str:
    """Render the symbols a group carries the way a person would say them.

    ``0-5`` is how recognition writes a doubly-marked position down, and it is
    what the ledger and the export keep. It is not what an operator reads: at
    a glance it is as easily a range, a hyphenated code or a minus sign. This
    says *0 and 5*, and changes nothing that is stored.
    """
    if not marks:
        return "nothing"
    if len(marks) == 1:
        return marks[0]
    return f"{', '.join(marks[:-1])} and {marks[-1]}"


_ISSUE_WORDING: dict[ConflictType, str] = {
    ConflictType.IDENTIFIER_BLANK: "No mark anywhere in this field",
    ConflictType.IDENTIFIER_INCOMPLETE: "This position is blank",
    ConflictType.IDENTIFIER_MULTIPLE: "More than one mark",
    ConflictType.IDENTIFIER_UNCERTAIN: "Too faint, or too close to call",
    ConflictType.IDENTIFIER_UNREADABLE: "Could not be measured",
    ConflictType.IDENTIFIER_LOW_CONFIDENCE: "Below the template's confidence floor",
    ConflictType.IDENTIFIER_DUPLICATE: "Another sheet has this student ID",
    ConflictType.SET_CODE_BLANK: "This position is blank",
    ConflictType.SET_CODE_MULTIPLE: "More than one mark",
    ConflictType.SET_CODE_UNCERTAIN: "Too faint, or too close to call",
    ConflictType.SET_CODE_UNREADABLE: "Could not be measured",
    ConflictType.SET_CODE_LOW_CONFIDENCE: "Below the template's confidence floor",
    ConflictType.SET_CODE_UNDEFINED: "Not one of this project's sets",
    ConflictType.MANUAL_OVERRIDE: "Confident reading overridden by an operator",
    ConflictType.BORDERLINE: "Read, but close to a threshold; added for checking",
    ConflictType.BORDERLINE_ALIGNMENT: (
        "Printing almost far enough off its markers to re-register; added for checking"
    ),
}
"""What each conflict means, in a reviewer's words rather than the taxonomy's.

The type's own :attr:`~omr_scanner.domain.review.ConflictType.label` names the
*category* - "Student ID multiple marks" - which is right for a queue column
and repeats the field name in a panel that has just said it. Anything not
listed falls back to the label, so a type added later is described rather than
blank."""


def _machine_summary_html(
    conflict: ConflictRecord, marks: Collection[str], field_value: str = ""
) -> str:
    """Render the four facts a reviewer needs before choosing.

    What position, what is wrong with it, what was on the paper, and which
    sheet. Everything else recognition recorded - the decision score, the
    per-bubble fill scores, the scan-quality measurements - is behind
    **Details**, because it answers a question nobody asks on most sheets and
    it was taking more of the panel than all four of these together.
    """
    rows: list[tuple[str, str]] = []
    if field_value:
        # The whole field, not only the position in dispute: a reviewer
        # deciding the third digit of a roll number is deciding it *as part of*
        # a number, and the other five are what tells them whether they have
        # the right script in front of them.
        rows.append(("Current field", field_value))
    rows.append(
        ("Issue", _ISSUE_WORDING.get(conflict.conflict_type, conflict.conflict_type.label))
    )
    if conflict.conflict_type.allows_value_correction:
        rows.append(("Detected", _describe_marks(sorted(marks))))
    rows.append(("Sheet", conflict.scan_name or "(unknown)"))
    if conflict.related_scan_ids:
        rows.append(("Also on", f"{len(conflict.related_scan_ids)} other sheet(s)"))

    body = "".join(
        f"<tr><td style='color:{Color.TEXT_TERTIARY};padding-right:10px;'>{name}</td>"
        f"<td><b>{value}</b></td></tr>"
        for name, value in rows
    )
    return (
        f"<div style='font-size:11pt;'><b>{conflict.field.describe()}</b></div>"
        f"<table style='margin-top:2px;'>{body}</table>"
    )


def _no_rectified_page_message(bundle: SheetBundle) -> str:
    """Say why a sheet has no normalised page to show.

    Three genuinely different situations, and a reviewer decides differently in
    each: a file that would not decode is a scanning problem, a page that would
    not register is a geometry problem, and a page that registered but produced
    no preview is a limitation of how it was read. Collapsing them into "no
    image" would hide the one thing this stage exists to surface.
    """
    if bundle.result is None:
        return (
            "This sheet could not be read.\n\n"
            + (bundle.error or "The file could not be decoded.")
        )
    if not bundle.registered:
        return (
            "This sheet has no normalised page, because it could not be "
            "aligned to the template.\n\n"
            "That is the conflict, not a display problem. Use the "
            "Original scan tab to see the page as it arrived."
        )
    return "No preview was produced for this sheet."


def _reason_or_other(stored: str) -> ReasonCode:
    """Return a stored reason code, falling back to ``OTHER``.

    A code written by a later build is not a reason to refuse to repeat a
    decision; it is a reason not to claim to know what it meant.
    """
    try:
        return ReasonCode(stored)
    except ValueError:
        return ReasonCode.OTHER


def _sheet_tooltip(
    conflict: ConflictRecord, queue: Sequence[ConflictRecord]
) -> str:
    """Name the sheet in full, and say how much of the queue belongs to it."""
    same = sum(1 for item in queue if item.scan_id == conflict.scan_id)
    return (
        f"{conflict.scan_name or '(unknown)'}\n"
        f"{same} conflict(s) from this sheet in the queue"
    )


def _issue_text(conflict: ConflictRecord) -> str:
    """Render one queue row's problem as a phrase rather than two fragments.

    ``Student ID - position 5 . More than one mark``. The field and the
    conflict type used to be two narrow columns, each eliding its own half of
    that sentence; joined, they fit and they read.

    A sheet-scope conflict is about the page rather than a position on it, so
    it is named by its type alone - "Registration failed" - without a "Sheet"
    prefix that would repeat the column beside it.
    """
    wording = _ISSUE_WORDING.get(conflict.conflict_type, conflict.conflict_type.label)
    if conflict.conflict_type.scope is ConflictScope.SHEET:
        return conflict.conflict_type.label
    return f"{conflict.field.describe()} · {wording}"


def _state_tooltip(conflict: ConflictRecord) -> str:
    """Explain a queue row's state in a sentence."""
    if conflict.state is ConflictState.OPEN and conflict.reversed_before:
        return (
            "Open again: somebody decided this and then reopened or undid the "
            "decision. The earlier one is still in the history."
        )
    if conflict.conflict_type.is_operator_override:
        if conflict.state is ConflictState.WITHDRAWN:
            return (
                "The operator override was undone or reopened; the machine's "
                "confident reading stands again. Kept in the history."
            )
        return (
            "An operator overrode a value the machine read confidently. "
            "Recognition raised no conflict here."
        )
    return {
        ConflictState.OPEN: "Nobody has decided this yet.",
        ConflictState.RESOLVED: "A named reviewer decided this.",
        ConflictState.DEFERRED: (
            "A named reviewer postponed this. It still counts as unresolved."
        ),
        ConflictState.WITHDRAWN: (
            "Re-reading the sheet no longer produces this conflict. Kept as "
            "evidence; not in any count."
        ),
    }[conflict.state]


def _provenance_html(found: Provenance) -> str:
    """Render the machine's reading, the human decision and what is in force.

    All three lines always, even when two of them say the same thing. The
    question a reviewer is answering - "is this value the machine's or
    somebody's?" - has to be answerable by looking at one place, and a panel
    whose shape changed with the answer made the important case the unusual
    one.
    """
    machine = found.machine_value or "(blank)"
    effective = found.value or "(blank)"
    if found.source is not ValueSource.HUMAN:
        return (
            f"Machine result: <b>{machine}</b><br>"
            "Manual decision: &mdash;<br>"
            f"Effective result: <b>{effective}</b> "
            "<i>(machine result, not yet reviewed)</i>"
        )
    verb = "corrected" if found.was_corrected else "confirmed"
    return (
        f"Machine result: <b>{machine}</b> <i>(kept)</i><br>"
        f"Manual decision: <b>{effective}</b> &mdash; {verb} by "
        f"<b>{found.reviewer}</b> at {found.decided_at}<br>"
        f"Effective result: <b>{effective}</b>"
    )


def _scan_quality_html(assessment: ScanQualityAssessment) -> str:
    """Render the page-geometry diagnostics behind a scan-quality conflict.

    Shown only for that conflict type, and only the numbers a person can act
    on. The full measurement - every probe, its displacement and its
    correlation peak - stays in the stored result for a developer to read; a
    reviewer deciding whether to re-scan a sheet needs to know *where* and *how
    bad*, not the contents of a correlation surface.
    """
    lines = [
        "<br><b>Scan quality</b><br>",
        f"Verdict: <b>{assessment.status.value.upper()}</b><br>",
    ]
    for issue in assessment.issues:
        where = issue.area_label or "across the page"
        lines.append(f"&nbsp;&nbsp;&bull; {issue_label(issue.code)} &mdash; {where}")
        if issue.question_range:
            lines.append(f" (questions {issue.question_range})")
        lines.append("<br>")
        if issue.zone_labels:
            lines.append(
                f"&nbsp;&nbsp;&nbsp;&nbsp;<i>{', '.join(issue.zone_labels)}</i><br>"
            )
    if assessment.evaluated:
        lines.append(
            "<br>Printed areas checked: "
            f"{assessment.matched_count}/{assessment.probe_count} located, "
            f"{assessment.affected_count} displaced<br>"
            "Displacement (95th percentile): "
            f"{assessment.displacement_p95_pitch:.2f} bubble pitches<br>"
            "Unexplained by a flat page: "
            f"{assessment.nonprojective_p95_pitch:.2f}<br>"
        )
    else:
        lines.append(
            "<br><i>The page geometry could not be verified; this is not a "
            "confirmation that it is sound.</i><br>"
        )
    return "".join(lines)


def _evidence_html(
    conflict: ConflictRecord, assessment: ScanQualityAssessment | None = None
) -> str:
    """Render one conflict's machine evidence.

    Fill ratios are labelled **fill score**, never "probability" or
    "confidence": the engine measures what fraction of a sampled bubble is ink,
    and presenting 0.71 as a calibrated likelihood would invent a statistic
    nobody has produced. ``confidence`` *is* shown where the engine genuinely
    computes one, and is described as a decision score.
    """
    observation = conflict.observation
    lines = [
        f"<b>{conflict.field.describe()}</b> &mdash; {conflict.conflict_type.label}<br>",
        f"Sheet: {conflict.scan_name or '(unknown)'}<br>",
        f"Machine value: <b>{observation.value or '(blank)'}</b>"
        f" &middot; status <b>{observation.status or 'n/a'}</b><br>",
    ]
    if conflict.field.kind is not FieldKind.OTHER:
        lines.append(
            f"Decision score: {observation.confidence:.2f} &middot; "
            f"top fill {observation.top_fill:.2f} &middot; "
            f"margin {observation.margin:.2f}<br>"
        )
    if observation.detail:
        lines.append(f"<i>{observation.detail}</i><br>")

    if conflict.conflict_type is ConflictType.SCAN_QUALITY and assessment is not None:
        lines.append(_scan_quality_html(assessment))
        return "".join(lines)

    if observation.candidates:
        lines.append("<br><b>Measured fill scores</b><br>")
        for candidate in observation.candidates:
            mark = " &check;" if candidate.selected else ""
            lines.append(
                f"&nbsp;&nbsp;{candidate.label}: {candidate.fill_ratio:.3f}{mark}<br>"
            )
    else:
        lines.append(
            "<br><i>Per-bubble fill scores were not kept for this batch. The "
            "sheet is re-read when you select it, so the scores above come from "
            "the stored result and the overlay from a fresh reading.</i><br>"
        )

    if conflict.related_scan_ids:
        lines.append(
            f"<br><b>Also on {len(conflict.related_scan_ids)} other sheet(s)</b> in "
            "this batch - search the queue by this student ID to see them.<br>"
        )
    return "".join(lines)



def _canonical_role(image_corner: str, side: manual_alignment.TopSide) -> str:
    """The sheet's corner role for a point at ``image_corner`` of the scan."""
    if image_corner not in manual_alignment.IMAGE_CORNERS:
        return ""
    index = manual_alignment.IMAGE_CORNERS.index(image_corner)
    return manual_alignment.IMAGE_CORNERS[(index - side.quarter_turns) % 4]

__all__ = [
    "UNKNOWN_POSITION",
    "FieldEditPlan",
    "ResolvePage",
    "ResolvePageState",
    "override_warning_text",
]
