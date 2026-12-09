"""The File > Settings dialog.

Purpose:
    Let a user change the preferences that belong to *them and their machine*
    rather than to an examination - currently how much of the computer OMRFlow
    is allowed to use while it reads a batch of sheets.

Responsibilities:
    * Present :class:`~omr_scanner.config.processing.ProcessingSettings` in
      plain language, and show what the current choice actually amounts to on
      this machine ("Detected CPU threads: 16 / Parallel workers: 8").
    * Return the edited configuration. Saving it is the main window's job, which
      already owns the configuration file.

What does NOT belong here:
    * The worker-count rules. Every number shown here comes from
      :meth:`ProcessingSettings.configured_worker_count`, the same function the
      batch processor calls, so the label and the run can never disagree.
    * Any processing. A settings dialog starts nothing.

Vocabulary:
    The user interface says "parallel workers" and "CPU threads". It never says
    "process pool", "spawn" or "multiprocessing": the person setting this is an
    examination officer deciding how much of their computer to lend OMRFlow, not
    a Python programmer.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.config import AppConfig
from omr_scanner.config.evidence import DiagnosticImages, EvidenceSettings
from omr_scanner.config.processing import (
    MAX_CONFIGURABLE_OPENCV_THREADS,
    ProcessingMode,
    ProcessingSettings,
    detected_cpu_count,
)
from omr_scanner.gui.ui_scale import scale_layout

MODE_LABELS: tuple[tuple[ProcessingMode, str], ...] = (
    (ProcessingMode.AUTOMATIC, "Automatic"),
    (ProcessingMode.SINGLE_CORE, "Single core"),
    (ProcessingMode.CUSTOM, "Custom"),
)
"""The offered modes, in the order they appear in the combo box."""

EVIDENCE_IMAGE_LABELS: tuple[tuple[DiagnosticImages, str], ...] = (
    (DiagnosticImages.FLAGGED, "Failed sheets and sheets needing review"),
    (DiagnosticImages.ALL, "Every sheet (3-4 full-page images each - large)"),
    (DiagnosticImages.OFF, "None"),
)

MODE_EXPLANATIONS: dict[ProcessingMode, str] = {
    ProcessingMode.AUTOMATIC: (
        "OMRFlow chooses how many sheets to read at once: enough to use the "
        "computer well, never so many that the window stops responding or "
        "memory runs short."
    ),
    ProcessingMode.SINGLE_CORE: (
        "One sheet at a time. Slower, but the least demanding on memory and the "
        "easiest to follow when investigating a problem."
    ),
    ProcessingMode.CUSTOM: (
        "Read this many sheets at once. More workers need more memory; there is "
        "no benefit in more workers than there are sheets."
    ),
}


class SettingsDialog(QDialog):
    """Edit the per-user application settings.

    Args:
        config: The configuration to edit. It is never modified; the edited copy
            is available from :meth:`result_config` after the dialog is
            accepted.
        parent: Owning widget, typically the main window.
        cpu_count: Logical CPUs to present. Defaults to this machine's; tests
            pass a fixed number so that the dialog behaves identically on a
            two-core runner and a thirty-two-core workstation.
    """

    def __init__(
        self,
        config: AppConfig,
        parent: QWidget | None = None,
        *,
        cpu_count: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Settings")
        self.setModal(True)

        self._config = config
        self._cpu_count = max(cpu_count if cpu_count is not None else detected_cpu_count(), 1)

        self._diagnostics_dir: Path | None = config.processing.diagnostics_dir

        layout = QVBoxLayout(self)
        # The sections scroll, the buttons do not: with the evidence section
        # the dialog is taller than a 1366x768 laptop at 175% scaling offers.
        sections = QWidget()
        sections.setObjectName("settingsSections")
        sections_layout = QVBoxLayout(sections)
        sections_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout(sections_layout, spacing=10)
        sections_layout.addWidget(self._build_processing_group())
        sections_layout.addWidget(self._build_advanced_group())
        sections_layout.addWidget(self._build_diagnostics_group())
        sections_layout.addWidget(self._build_evidence_group())
        sections_layout.addWidget(self._build_reviewer_group())
        self.sections_scroll = QScrollArea()
        self.sections_scroll.setObjectName("settingsScrollArea")
        self.sections_scroll.setWidgetResizable(True)
        self.sections_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sections_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sections_scroll.setWidget(sections)
        layout.addWidget(self.sections_scroll, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.setObjectName("settingsButtonBox")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self._load(config.processing)
        self._fit_to_screen(sections)

    def _fit_to_screen(self, sections: QWidget) -> None:
        """Open as tall as the sections need, but never taller than the screen."""
        hint = sections.sizeHint()
        width = hint.width() + self.sections_scroll.verticalScrollBar().sizeHint().width() + 24
        height = hint.height() + self.buttons.sizeHint().height() + 40
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            height = min(height, int(available.height() * 0.9))
            width = min(width, int(available.width() * 0.9))
        self.resize(width, height)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_processing_group(self) -> QGroupBox:
        """Build the Processing section."""
        box = QGroupBox("Processing")
        box.setObjectName("processingSettingsGroup")
        form = QFormLayout(box)

        self.mode_combo = QComboBox()
        self.mode_combo.setObjectName("processingModeCombo")
        for mode, label in MODE_LABELS:
            self.mode_combo.addItem(label, mode.value)
        self.mode_combo.setToolTip(
            "How many scanned sheets OMRFlow reads at the same time."
        )
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("Processing mode:", self.mode_combo)

        self.worker_spin = QSpinBox()
        self.worker_spin.setObjectName("workerCountSpinBox")
        # The offered range is this machine's: asking for more workers than the
        # computer has logical CPUs cannot make it faster, and a spin box that
        # refuses the value is clearer than one that accepts it and quietly
        # clamps it later.
        self.worker_spin.setRange(1, self._cpu_count)
        self.worker_spin.setToolTip(
            "How many sheets to read at the same time when the mode is Custom."
        )
        self.worker_spin.valueChanged.connect(self._on_worker_count_changed)
        form.addRow("Parallel workers:", self.worker_spin)

        self.detected_label = QLabel(str(self._cpu_count))
        self.detected_label.setObjectName("detectedCpuLabel")
        form.addRow("Detected CPU threads:", self.detected_label)

        self.active_label = QLabel("")
        self.active_label.setObjectName("activeWorkersLabel")
        form.addRow("Workers this setting uses:", self.active_label)

        self.explanation_label = QLabel("")
        self.explanation_label.setObjectName("processingExplanationLabel")
        self.explanation_label.setWordWrap(True)
        form.addRow(self.explanation_label)
        return box

    def _build_advanced_group(self) -> QGroupBox:
        """Build the Advanced section: OpenCV threads and worker recycling.

        Phase 10, §16/§18. Deliberately its own, collapsed-looking section
        below the everyday "Parallel workers" choice: these two numbers tune
        *how* a worker process behaves, not *how many* run, and a normal
        operator never needs to touch either - the defaults are chosen from
        measurement (``development/PHASE_10_HANDOFF.md``), not left to guess.
        """
        box = QGroupBox("Advanced (production hardening)")
        box.setObjectName("advancedSettingsGroup")
        form = QFormLayout(box)

        self.opencv_threads_spin = QSpinBox()
        self.opencv_threads_spin.setObjectName("opencvThreadsSpinBox")
        self.opencv_threads_spin.setRange(1, MAX_CONFIGURABLE_OPENCV_THREADS)
        self.opencv_threads_spin.setToolTip(
            "OpenCV's own internal thread count inside each worker process. "
            "Leave at 1 unless you have measured a benefit on this machine - "
            "the parallel workers above are what OMRFlow uses for speed."
        )
        form.addRow("OpenCV threads per worker:", self.opencv_threads_spin)

        self.worker_recycle_spin = QSpinBox()
        self.worker_recycle_spin.setObjectName("workerRecycleSpinBox")
        self.worker_recycle_spin.setRange(0, 100_000)
        self.worker_recycle_spin.setSpecialValueText("Disabled")
        self.worker_recycle_spin.setToolTip(
            "Replace every worker process after this many sheets, pool-wide, "
            "to bound native-library memory growth on a very long run. "
            "0 disables recycling."
        )
        form.addRow("Recycle workers after (sheets):", self.worker_recycle_spin)
        return box

    def _build_reviewer_group(self) -> QGroupBox:
        """Build the Reviewer section (Phase 6).

        A name, not an account. The exit criterion for conflict review is that
        a final value can be traced to a *named* correction, which needs
        attribution rather than authentication - and a desktop application used
        by one examination office should not grow a login screen to provide it.
        The field is shaped so a real identity system could supply it later
        without changing anything that reads it.
        """
        box = QGroupBox("Reviewer")
        box.setObjectName("reviewerSettingsGroup")
        layout = QVBoxLayout(box)

        self._reviewer = (
            self._config.reviewer_name,
            self._config.reviewer_email,
            self._config.reviewer_phone,
        )
        row = QHBoxLayout()
        self.reviewer_summary = QLabel()
        self.reviewer_summary.setObjectName("reviewerSummaryLabel")
        self.reviewer_summary.setWordWrap(True)
        row.addWidget(self.reviewer_summary, 1)
        self.reviewer_change_button = QPushButton("Change...")
        self.reviewer_change_button.setObjectName("reviewerChangeButton")
        self.reviewer_change_button.clicked.connect(self._change_reviewer)
        row.addWidget(self.reviewer_change_button)
        layout.addLayout(row)
        self._show_reviewer()

        note = QLabel(
            "Recorded against every conflict you resolve, so a corrected value "
            "can always be traced back to the person who decided it. Name, email "
            "and phone are required; also under File > Set Reviewer..."
        )
        note.setObjectName("reviewerNameNote")
        note.setWordWrap(True)
        layout.addWidget(note)
        return box

    def _show_reviewer(self) -> None:
        name, email, phone = self._reviewer
        self.reviewer_summary.setText(
            f"<b>{escape(name)}</b><br>{escape(email)} &middot; {escape(phone)}"
            if name
            else "<i>Not set</i>"
        )

    def _change_reviewer(self) -> None:
        from omr_scanner.gui.reviewer_dialog import ReviewerDialog

        dialog = ReviewerDialog(*self._reviewer, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._reviewer = dialog.details()
            self._show_reviewer()

    def reviewer_details(self) -> tuple[str, str, str]:
        """The reviewer ``(name, email, phone)`` the dialog currently holds."""
        return self._reviewer

    def reviewer_name(self) -> str:
        """The reviewer name the dialog currently holds."""
        return self._reviewer[0]

    def _build_diagnostics_group(self) -> QGroupBox:
        """Build the Diagnostics section.

        Deliberately a second, smaller section rather than another row in
        Processing: how much of the computer to use is an everyday choice, and
        writing several full-page images per sheet is a troubleshooting one.
        """
        box = QGroupBox("Diagnostics")
        box.setObjectName("diagnosticsSettingsGroup")
        layout = QVBoxLayout(box)

        self.diagnostics_checkbox = QCheckBox(
            "Save diagnostic images while processing"
        )
        self.diagnostics_checkbox.setObjectName("diagnosticsCheckBox")
        self.diagnostics_checkbox.setToolTip(
            "Writes the corrected page and an annotated overlay for every sheet. "
            "Useful when investigating a misread; large, so leave it off otherwise."
        )
        self.diagnostics_checkbox.toggled.connect(self._on_diagnostics_toggled)
        layout.addWidget(self.diagnostics_checkbox)

        self.diagnostics_folder_button = QPushButton("Diagnostics Folder...")
        self.diagnostics_folder_button.setObjectName("diagnosticsFolderButton")
        self.diagnostics_folder_button.clicked.connect(self._prompt_diagnostics_folder)
        layout.addWidget(self.diagnostics_folder_button)

        self.diagnostics_folder_label = QLabel("")
        self.diagnostics_folder_label.setObjectName("diagnosticsFolderLabel")
        self.diagnostics_folder_label.setWordWrap(True)
        layout.addWidget(self.diagnostics_folder_label)
        return box

    def _build_evidence_group(self) -> QGroupBox:
        """Build the Evidence collection section.

        For an exam day whose record goes back to the development computer:
        detailed logs, recognition images, run telemetry and what the
        operator did, kept in the project's ``evidence`` folder. Nothing is
        sent anywhere; the operator exports it with Tools > Export Evidence
        Package.
        """
        box = QGroupBox("Evidence collection (exam day)")
        box.setObjectName("evidenceSettingsGroup")
        layout = QVBoxLayout(box)
        evidence = self._config.evidence

        self.evidence_checkbox = QCheckBox(
            "Collect detailed diagnostics and operator activity"
        )
        self.evidence_checkbox.setObjectName("evidenceCheckBox")
        self.evidence_checkbox.setChecked(evidence.enabled)
        self.evidence_checkbox.setToolTip(
            "Keeps a detailed record in the project's evidence folder so the "
            "development team can improve OMRFlow. Nothing leaves this computer."
        )
        layout.addWidget(self.evidence_checkbox)

        form = QFormLayout()
        self.evidence_images_combo = QComboBox()
        self.evidence_images_combo.setObjectName("evidenceImagesCombo")
        for value, label in EVIDENCE_IMAGE_LABELS:
            self.evidence_images_combo.addItem(label, value.value)
        self.evidence_images_combo.setCurrentIndex(
            max(self.evidence_images_combo.findData(evidence.diagnostic_images.value), 0)
        )
        form.addRow("Recognition images:", self.evidence_images_combo)
        layout.addLayout(form)

        self.evidence_debug_checkbox = QCheckBox("Detailed (debug) logs")
        self.evidence_debug_checkbox.setObjectName("evidenceDebugCheckBox")
        self.evidence_debug_checkbox.setChecked(evidence.debug_logging)
        layout.addWidget(self.evidence_debug_checkbox)

        self.evidence_telemetry_checkbox = QCheckBox(
            "Performance samples during runs (speed, CPU, memory)"
        )
        self.evidence_telemetry_checkbox.setObjectName("evidenceTelemetryCheckBox")
        self.evidence_telemetry_checkbox.setChecked(evidence.telemetry)
        layout.addWidget(self.evidence_telemetry_checkbox)

        note = QLabel(
            "Recorded in the project's <i>evidence</i> folder: what you do in "
            "OMRFlow (stages, commands, timings - never candidate data), sheet "
            "notes and reports you write, and the images and logs above. Use "
            "<b>Tools &gt; Export Evidence Package</b> to take it to the "
            "development team. The package contains candidate data."
        )
        note.setObjectName("evidenceNote")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.evidence_checkbox.toggled.connect(self._refresh_evidence)
        self._refresh_evidence()
        return box

    def _refresh_evidence(self, _checked: bool = False) -> None:
        enabled = self.evidence_checkbox.isChecked()
        for widget in (
            self.evidence_images_combo,
            self.evidence_debug_checkbox,
            self.evidence_telemetry_checkbox,
        ):
            widget.setEnabled(enabled)

    def evidence_settings(self) -> EvidenceSettings:
        """The evidence settings the dialog currently describes."""
        return EvidenceSettings(
            enabled=self.evidence_checkbox.isChecked(),
            diagnostic_images=DiagnosticImages(self.evidence_images_combo.currentData()),
            debug_logging=self.evidence_debug_checkbox.isChecked(),
            telemetry=self.evidence_telemetry_checkbox.isChecked(),
        )

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def set_diagnostics_directory(self, directory: Path | None) -> None:
        """Set - or clear - the folder diagnostic images are written to.

        Separate from the file dialog for the reason every command in this
        application is: the dialog cannot be driven offscreen, the behaviour
        can.
        """
        self._diagnostics_dir = directory
        self._refresh()

    def _prompt_diagnostics_folder(self) -> None:
        """Ask for the diagnostics folder, then set it."""
        start = self._diagnostics_dir or Path.home()
        directory = QFileDialog.getExistingDirectory(
            self, "Select the diagnostics folder", str(start)
        )
        if directory:
            self.set_diagnostics_directory(Path(directory))

    def _on_diagnostics_toggled(self, _checked: bool) -> None:
        self._refresh()

    def _load(self, processing: ProcessingSettings) -> None:
        """Put a stored setting into the widgets."""
        index = self.mode_combo.findData(processing.mode.value)
        self.mode_combo.setCurrentIndex(max(index, 0))
        self.diagnostics_checkbox.setChecked(processing.diagnostics_enabled)
        # A stored count from a machine with more CPUs than this one is clamped
        # into range rather than rejected - the configuration file travels with
        # the user, the hardware does not.
        self.worker_spin.setValue(min(processing.worker_count, self._cpu_count))
        self.opencv_threads_spin.setValue(processing.opencv_threads)
        self.worker_recycle_spin.setValue(processing.worker_recycle_after)
        self._refresh()

    @property
    def selected_mode(self) -> ProcessingMode:
        """The mode currently chosen in the combo box."""
        return ProcessingMode(self.mode_combo.currentData())

    def processing_settings(self) -> ProcessingSettings:
        """The processing settings the dialog currently describes.

        Deliberately the *section* rather than a whole rebuilt
        :class:`~omr_scanner.config.app_config.AppConfig`: the dialog holds a
        snapshot taken when it opened, and returning that snapshot with one
        field changed would quietly undo anything else - a newly opened project
        landing in the recent list, say - that changed meanwhile. The window
        merges this into whatever the current configuration is.
        """
        return ProcessingSettings(
            mode=self.selected_mode,
            worker_count=self.worker_spin.value(),
            diagnostics_enabled=self.diagnostics_checkbox.isChecked(),
            diagnostics_dir=self._diagnostics_dir,
            opencv_threads=self.opencv_threads_spin.value(),
            worker_recycle_after=self.worker_recycle_spin.value(),
        )

    # ------------------------------------------------------------------
    # Reactions
    # ------------------------------------------------------------------
    def _on_mode_changed(self, _index: int) -> None:
        self._refresh()

    def _on_worker_count_changed(self, _value: int) -> None:
        self._refresh()

    def _refresh(self) -> None:
        """Keep the enabled state and the two computed labels truthful."""
        mode = self.selected_mode
        # The number only means anything in Custom mode; showing it greyed out
        # in the others keeps the dialog's shape stable while making clear that
        # OMRFlow, not the user, is deciding.
        self.worker_spin.setEnabled(mode is ProcessingMode.CUSTOM)
        active = self.processing_settings().configured_worker_count(self._cpu_count)
        self.active_label.setText(str(active))
        self.explanation_label.setText(MODE_EXPLANATIONS[mode])

        wants_diagnostics = self.diagnostics_checkbox.isChecked()
        self.diagnostics_folder_button.setEnabled(wants_diagnostics)
        if self._diagnostics_dir is not None:
            self.diagnostics_folder_label.setText(str(self._diagnostics_dir))
        elif wants_diagnostics:
            # Switched on with nowhere to write is a real state a user can
            # reach, and saying so beats silently writing nothing.
            self.diagnostics_folder_label.setText(
                "Choose a folder - diagnostics stay off until you do."
            )
        else:
            self.diagnostics_folder_label.setText("No diagnostics folder selected")


__all__ = ["EVIDENCE_IMAGE_LABELS", "MODE_EXPLANATIONS", "MODE_LABELS", "SettingsDialog"]
