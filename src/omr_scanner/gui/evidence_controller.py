"""Exam-day evidence collection in the window.

Purpose:
    Turn :class:`~omr_scanner.config.evidence.EvidenceSettings` into
    behaviour while the application runs: DEBUG logging, the status-bar chip,
    the operator activity log (stages, commands, dialogs, runs, errors), run
    telemetry, and where the Scan stage writes recognition images.

What does NOT belong here:
    * Storage formats - :mod:`omr_scanner.services.activity_log`,
      :mod:`omr_scanner.services.evidence_store`.
    * Anything that changes a reading. Evidence collection only observes.

Privacy:
    The activity log records control *names* (Qt object names, menu command
    text, dialog titles), stage names, counts and durations - never a field's
    contents, so no candidate data reaches it.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog, QLabel, QStatusBar

from omr_scanner.config.evidence import DiagnosticImages, EvidenceSettings
from omr_scanner.services.activity_log import ActivityLog, StageTimer
from omr_scanner.services.evidence_store import EvidenceLayout
from omr_scanner.utils import logging_setup

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Iterable

    from omr_scanner.config.processing import ProcessingSettings
    from omr_scanner.services.telemetry import TelemetryRecorder

_LOGGER = logging.getLogger(__name__)

CHIP_TEXT = "● Evidence collection on"
CHIP_TOOLTIP = (
    "OMRFlow is keeping a detailed record in this project's evidence folder "
    "(Settings > Evidence collection). Export it with Tools > Export Evidence "
    "Package. Nothing leaves this computer."
)

_ERROR_MESSAGE_LIMIT = 300


class _ActivityErrorHandler(logging.Handler):
    """Copies ERROR log records into the activity log as ``error`` events.

    Log records already follow OMRFlow's no-candidate-data rule, so their
    text may be recorded (shortened). The freeze watchdog's ERROR becomes a
    ``freeze`` event.
    """

    def __init__(self, log: ActivityLog) -> None:
        super().__init__(level=logging.ERROR)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()[:_ERROR_MESSAGE_LIMIT]
            event = "freeze" if record.name.endswith("hang_watchdog") else "error"
            self._log.record(event, logger=record.name, message=message,
                             exception=bool(record.exc_info))
        except Exception:  # pragma: no cover - a handler must never raise
            self.handleError(record)


class EvidenceController(QObject):
    """Owns evidence collection for one main window.

    Args:
        operator: Returns the current operator (reviewer) name.
        base_log_level: Returns the configured log level, restored when DEBUG
            logging is switched off.
        status_bar: Where the "evidence collection on" chip is shown.
    """

    def __init__(
        self,
        *,
        operator: Callable[[], str],
        base_log_level: Callable[[], int],
        status_bar: QStatusBar,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("evidenceController")
        self._settings = EvidenceSettings()
        self._project_root: Path | None = None
        self._base_log_level = base_log_level
        self.activity = ActivityLog(operator)
        self.stages = StageTimer(self.activity)
        self._error_handler = _ActivityErrorHandler(self.activity)
        self._filter_installed = False
        self._debug_applied = False
        self._level_before_debug = logging.INFO
        self._telemetry: TelemetryRecorder | None = None
        self._run_started: datetime | None = None
        self.chip = QLabel(CHIP_TEXT)
        self.chip.setObjectName("evidenceChip")
        self.chip.setToolTip(CHIP_TOOLTIP)
        self.chip.setVisible(False)
        status_bar.addPermanentWidget(self.chip)

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    @property
    def settings(self) -> EvidenceSettings:
        """The settings in force."""
        return self._settings

    @property
    def collecting(self) -> bool:
        """Whether evidence is being written (collection on and a project open)."""
        return self._settings.enabled and self._project_root is not None

    def apply(self, settings: EvidenceSettings, project_root: Path | None) -> None:
        """Adopt new settings and/or a newly opened (or closed) project."""
        was = (self._settings, self._project_root)
        if project_root != self._project_root and self.activity.active:
            self.stages.leave()
            self.activity.record("project_closed")
        self._settings = settings
        self._project_root = project_root

        # Only on a change: the window re-applies its configuration for every
        # preference (zoom, density), and the log level is not this module's
        # to reassert each time.
        if settings.wants_debug_logging != self._debug_applied:
            self._set_debug(settings.wants_debug_logging)
        self.chip.setVisible(settings.enabled)

        root_logger = logging.getLogger()
        if self.collecting and project_root is not None:
            self.activity.attach(EvidenceLayout.for_project(project_root).activity_log)
            if self._error_handler not in root_logger.handlers:
                root_logger.addHandler(self._error_handler)
            self._install_filter()
            if was != (settings, project_root):
                if was[1] != project_root:
                    event = "project_opened"
                elif not was[0].enabled:
                    event = "collection_started"
                else:
                    event = "collection_settings"
                self.activity.record(
                    event, settings=settings.model_dump(mode="json"), project=project_root.name
                )
        else:
            if self.activity.active and not settings.enabled:
                self.activity.record("collection_stopped")
            self.stop_run()
            self.activity.detach()
            root_logger.removeHandler(self._error_handler)
            self._remove_filter()

    def _set_debug(self, on: bool) -> None:
        """Switch DEBUG logging on, or restore the level that was in force before."""
        self._debug_applied = on
        if on:
            self._level_before_debug = logging.getLogger().level or self._base_log_level()
            logging_setup.set_log_level(logging.DEBUG)
        else:
            logging_setup.set_log_level(self._level_before_debug)

    def effective_processing(self, processing: ProcessingSettings) -> ProcessingSettings:
        """``processing`` with recognition images routed to the evidence folder.

        Unchanged unless collection is on with images and a project is open;
        an operator's own diagnostics folder setting is left alone otherwise.
        """
        if not (self.collecting and self._settings.writes_diagnostic_images):
            return processing
        assert self._project_root is not None
        return processing.model_copy(
            update={
                "diagnostics_enabled": True,
                "diagnostics_dir": EvidenceLayout.for_project(self._project_root).diagnostics_dir,
                "diagnostics_failures_only": (
                    self._settings.diagnostic_images is DiagnosticImages.FLAGGED
                ),
            }
        )

    # ------------------------------------------------------------------
    # Events the window reports
    # ------------------------------------------------------------------
    def stage_shown(self, key: str | None) -> None:
        """A workflow stage came to the front."""
        if key is None or not self.activity.active:
            return
        self.stages.enter(key)

    def watch_actions(self, actions: Iterable[QAction]) -> None:
        """Record every trigger of these menu commands."""
        for action in actions:
            action.triggered.connect(lambda _checked=False, a=action: self._on_action(a))

    def _on_action(self, action: QAction) -> None:
        name = action.objectName() or action.text().replace("&", "")
        self.activity.record("command", name=name)

    def run_changed(self, running: bool) -> None:
        """The Scan stage started or stopped processing."""
        if not self.activity.active:
            return
        if running:
            self._run_started = datetime.now(UTC)
            self.activity.record("run_started")
            self._start_telemetry()
        else:
            self.stop_run()

    def run_finished(self, report: object) -> None:
        """A finite batch ended; record its outcome counts."""
        self.activity.record(
            "run_finished",
            total=int(getattr(report, "total", 0) or 0),
            cancelled=bool(getattr(report, "cancelled", False)),
        )

    def stop_run(self) -> None:
        """End a run's telemetry and record how long it ran."""
        if self._run_started is not None:
            seconds = (datetime.now(UTC) - self._run_started).total_seconds()
            self.activity.record("run_stopped", seconds=round(seconds, 1))
            self._run_started = None
        if self._telemetry is not None:
            telemetry, self._telemetry = self._telemetry, None
            try:
                telemetry.stop()
            except Exception:
                _LOGGER.exception("Could not finish run telemetry")

    def shutdown(self) -> None:
        """The window is closing."""
        self.stages.leave()
        self.stop_run()
        if self.activity.active:
            self.activity.record("application_closed")
        self.activity.detach()
        logging.getLogger().removeHandler(self._error_handler)
        self._remove_filter()
        if self._debug_applied:
            self._set_debug(False)

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------
    def _start_telemetry(self) -> None:
        if not self._settings.wants_telemetry or self._project_root is None:
            return
        if self._telemetry is not None:
            return
        from omr_scanner.domain.project import DATABASE_FILE_NAME
        from omr_scanner.services.telemetry import TelemetryRecorder

        database = self._project_root / DATABASE_FILE_NAME
        name = datetime.now(UTC).strftime("run_%Y%m%dT%H%M%SZ.jsonl")
        path = EvidenceLayout.for_project(self._project_root).telemetry_dir / name
        try:
            recorder = TelemetryRecorder(path, lambda: _sheet_counts(database),
                                         database_path=database)
            recorder.start()
        except Exception:
            _LOGGER.exception("Could not start run telemetry")
            return
        self._telemetry = recorder
        self.activity.record("telemetry_started", file=name)

    # ------------------------------------------------------------------
    # Application-wide event filter: buttons pressed, dialogs shown
    # ------------------------------------------------------------------
    def _install_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and not self._filter_installed:
            app.installEventFilter(self)
            self._filter_installed = True

    def _remove_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and self._filter_installed:
            app.removeEventFilter(self)
            self._filter_installed = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Observe, never consume: button releases and dialogs shown."""
        with contextlib.suppress(Exception):
            kind = event.type()
            if kind == QEvent.Type.MouseButtonRelease and isinstance(watched, QAbstractButton):
                if watched.isEnabled() and watched.underMouse():
                    self.activity.record(
                        "button", name=watched.objectName() or type(watched).__name__,
                        window=_window_name(watched),
                    )
            elif kind == QEvent.Type.Show and isinstance(watched, QDialog):
                self.activity.record(
                    "dialog", name=watched.objectName() or type(watched).__name__,
                    title=watched.windowTitle(),
                )
        return False


def _window_name(widget: QAbstractButton) -> str:
    window = widget.window()
    return window.objectName() or type(window).__name__


def _sheet_counts(database: Path) -> tuple[int, int, int]:
    """``(completed, pending, failed)`` over every batch, read-only."""
    try:
        connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return (0, 0, 0)
    try:
        rows = dict(
            connection.execute(
                "SELECT status, count(*) FROM batch_scan GROUP BY status"
            ).fetchall()
        )
    except sqlite3.Error:
        return (0, 0, 0)
    finally:
        connection.close()
    completed = int(rows.get("completed", 0)) + int(rows.get("warning", 0))
    failed = int(rows.get("failed", 0))
    pending = sum(int(rows.get(key, 0)) for key in ("pending", "queued", "processing"))
    return (completed + failed, pending, failed)


__all__ = ["CHIP_TEXT", "EvidenceController"]
