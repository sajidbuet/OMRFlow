"""Exam-day evidence dialogs.

* :class:`OperatorReportDialog` - the end-of-session operator report.
* :class:`SheetNoteDialog` - flag one sheet ("verified correct", "machine
  read wrong", ...).
* :class:`EvidenceExportDialog` - write the evidence package on a worker
  thread, with progress and cancel.

Each dialog's work is done by a service in :mod:`omr_scanner.services`; the
dialogs only collect input. Each exposes a method that performs the action
without a modal (``save()``, ``start_export()``), so tests drive them
offscreen.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.errors import OMRScannerError
from omr_scanner.services import evidence_export, sheet_notes
from omr_scanner.services.operator_report import (
    CONFIDENCE_LEVELS,
    REPORT_STAGES,
    OperatorReport,
    StageExperience,
    save_report,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

_NOT_STATED = -1
"""Spin-box value meaning "not stated"; shown with the special-value text."""


def _optional(value: int | float) -> Any:
    return None if value == _NOT_STATED else value


def _text_box(placeholder: str, height: int = 60) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setFixedHeight(height)
    return box


# ----------------------------------------------------------------------
# Operator report
# ----------------------------------------------------------------------
class OperatorReportDialog(QDialog):
    """Collect and save an :class:`~omr_scanner.services.operator_report.OperatorReport`."""

    def __init__(
        self,
        project_root: Path,
        *,
        operator: str = "",
        operator_email: str = "",
        operator_phone: str = "",
        exam: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("operatorReportDialog")
        self.setWindowTitle("Operator Report")
        self._project_root = project_root
        self.saved_path: Path | None = None

        content = QWidget()
        form = QFormLayout(content)
        self.operator_edit = QLineEdit(operator)
        self.operator_edit.setObjectName("reportOperatorEdit")
        form.addRow("Operator:", self.operator_edit)
        self.operator_email_edit = QLineEdit(operator_email)
        self.operator_email_edit.setObjectName("reportOperatorEmailEdit")
        form.addRow("Email:", self.operator_email_edit)
        self.operator_phone_edit = QLineEdit(operator_phone)
        self.operator_phone_edit.setObjectName("reportOperatorPhoneEdit")
        form.addRow("Phone:", self.operator_phone_edit)
        self.helpers_edit = QLineEdit()
        self.helpers_edit.setPlaceholderText("Others who helped (optional)")
        form.addRow("Helpers:", self.helpers_edit)
        self.exam_edit = QLineEdit(exam)
        form.addRow("Exam:", self.exam_edit)
        self.scanner_edit = QLineEdit()
        self.scanner_edit.setObjectName("reportScannerEdit")
        self.scanner_edit.setPlaceholderText("Make and model, e.g. Fujitsu fi-7160")
        form.addRow("Scanner:", self.scanner_edit)
        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(_NOT_STATED, 1200)
        self.dpi_spin.setSpecialValueText("Not stated")
        self.dpi_spin.setValue(_NOT_STATED)
        form.addRow("Scan resolution (dpi):", self.dpi_spin)
        self.colour_combo = QComboBox()
        self.colour_combo.addItems(["Not stated", "Colour", "Greyscale", "Black and white"])
        form.addRow("Colour mode:", self.colour_combo)
        self.paper_edit = _text_box("Printing or paper problems: faint print, folds, "
                                    "stains, wrong sheets...")
        form.addRow("Paper and printing:", self.paper_edit)

        stages = QGroupBox("Time and ease per stage (leave blank if not used)")
        grid = QGridLayout(stages)
        grid.addWidget(QLabel("Stage"), 0, 0)
        grid.addWidget(QLabel("Minutes"), 0, 1)
        grid.addWidget(QLabel("Ease (1 hard - 5 easy)"), 0, 2)
        grid.addWidget(QLabel("Notes"), 0, 3)
        self.stage_rows: list[tuple[str, QDoubleSpinBox, QSpinBox, QLineEdit]] = []
        for row, stage in enumerate(REPORT_STAGES, start=1):
            minutes = QDoubleSpinBox()
            minutes.setRange(_NOT_STATED, 10_000)
            minutes.setDecimals(0)
            minutes.setSpecialValueText("-")
            minutes.setValue(_NOT_STATED)
            ease = QSpinBox()
            ease.setRange(0, 5)
            ease.setSpecialValueText("-")
            notes = QLineEdit()
            grid.addWidget(QLabel(stage), row, 0)
            grid.addWidget(minutes, row, 1)
            grid.addWidget(ease, row, 2)
            grid.addWidget(notes, row, 3)
            self.stage_rows.append((stage, minutes, ease, notes))
        form.addRow(stages)

        self.problems_edit = _text_box("What went wrong, error messages, freezes, anything "
                                       "confusing", 80)
        self.problems_edit.setObjectName("reportProblemsEdit")
        form.addRow("Problems:", self.problems_edit)
        self.checked_spin = QSpinBox()
        self.checked_spin.setObjectName("reportCheckedSpin")
        self.checked_spin.setRange(_NOT_STATED, 1_000_000)
        self.checked_spin.setSpecialValueText("Not stated")
        self.checked_spin.setValue(_NOT_STATED)
        form.addRow("Sheets checked by hand:", self.checked_spin)
        self.mismatch_spin = QSpinBox()
        self.mismatch_spin.setObjectName("reportMismatchSpin")
        self.mismatch_spin.setRange(_NOT_STATED, 1_000_000)
        self.mismatch_spin.setSpecialValueText("Not stated")
        self.mismatch_spin.setValue(_NOT_STATED)
        form.addRow("...of which disagreed with OMRFlow:", self.mismatch_spin)
        self.confidence_combo = QComboBox()
        self.confidence_combo.setObjectName("reportConfidenceCombo")
        self.confidence_combo.addItems(list(CONFIDENCE_LEVELS))
        form.addRow("Confidence in the results:", self.confidence_combo)
        self.workarounds_edit = _text_box("Anything done outside OMRFlow to finish the job")
        form.addRow("Workarounds:", self.workarounds_edit)
        self.comments_edit = _text_box("Suggestions, anything else")
        form.addRow("Other comments:", self.comments_edit)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "This report stays in the project's evidence folder and goes to the "
            "development team with the evidence package."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        layout.addWidget(scroll, 1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self._on_save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.resize(760, 680)

    def report(self) -> OperatorReport:
        """The report the form currently describes."""
        stages = []
        for stage, minutes, ease, notes in self.stage_rows:
            minute_value = _optional(minutes.value())
            ease_value = ease.value() or None
            if minute_value is None and ease_value is None and not notes.text().strip():
                continue
            stages.append(StageExperience(stage, minutes=minute_value, ease=ease_value,
                                          notes=notes.text().strip()))
        colour = self.colour_combo.currentText()
        return OperatorReport(
            operator=self.operator_edit.text().strip(),
            operator_email=self.operator_email_edit.text().strip(),
            operator_phone=self.operator_phone_edit.text().strip(),
            helpers=self.helpers_edit.text().strip(),
            exam=self.exam_edit.text().strip(),
            scanner_model=self.scanner_edit.text().strip(),
            scan_dpi=_optional(self.dpi_spin.value()),
            colour_mode="" if colour == "Not stated" else colour,
            paper_issues=self.paper_edit.toPlainText().strip(),
            stages=tuple(stages),
            problems=self.problems_edit.toPlainText().strip(),
            sheets_hand_checked=_optional(self.checked_spin.value()),
            hand_check_mismatches=_optional(self.mismatch_spin.value()),
            confidence=self.confidence_combo.currentText(),
            workarounds=self.workarounds_edit.toPlainText().strip(),
            other_comments=self.comments_edit.toPlainText().strip(),
        )

    def save(self) -> Path:
        """Save the report; raises the service's error. No modal."""
        self.saved_path = save_report(self._project_root, self.report())
        return self.saved_path

    def _on_save(self) -> None:
        try:
            self.save()
        except OMRScannerError as exc:
            QMessageBox.warning(self, "Operator Report", exc.user_message)
            return
        self.accept()


# ----------------------------------------------------------------------
# Sheet note
# ----------------------------------------------------------------------
class SheetNoteDialog(QDialog):
    """Flag one sheet for the development team."""

    def __init__(
        self,
        project_root: Path,
        *,
        scan_id: int,
        batch_id: str,
        file_name: str,
        image_sha256: str,
        operator: str,
        detail: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sheetNoteDialog")
        self.setWindowTitle("Flag Sheet")
        self._project_root = project_root
        self._scan_id = scan_id
        self._sheet: dict[str, str] = {"batch_id": batch_id, "file_name": file_name,
                       "image_sha256": image_sha256}
        self._operator = operator
        self.saved: sheet_notes.SheetNote | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Sheet: <b>{file_name}</b>"))
        form = QFormLayout()
        self.category_combo = QComboBox()
        self.category_combo.setObjectName("sheetNoteCategoryCombo")
        for category in sheet_notes.NoteCategory:
            self.category_combo.addItem(category.label, category.value)
        form.addRow("What is it?", self.category_combo)
        self.detail_edit = QLineEdit(detail)
        self.detail_edit.setObjectName("sheetNoteDetailEdit")
        self.detail_edit.setPlaceholderText("Where: a question number, Roll, Set... (optional)")
        form.addRow("Where:", self.detail_edit)
        self.text_edit = _text_box("What you saw, e.g. 'bubble B is clearly filled, "
                                   "OMRFlow read C' (optional)", 80)
        self.text_edit.setObjectName("sheetNoteTextEdit")
        form.addRow("Note:", self.text_edit)
        layout.addLayout(form)
        hint = QLabel(
            "Checked a sheet by hand and OMRFlow was right? Choose <i>Verified correct</i> "
            "- those checks are as valuable as the mistakes."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self._on_save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def save(self) -> sheet_notes.SheetNote:
        """Record the note; raises the service's error. No modal."""
        self.saved = sheet_notes.add_note(
            self._project_root,
            category=sheet_notes.NoteCategory(self.category_combo.currentData()),
            detail=self.detail_edit.text(),
            text=self.text_edit.toPlainText(),
            operator=self._operator,
            scan_id=self._scan_id,
            batch_id=self._sheet["batch_id"],
            file_name=self._sheet["file_name"],
            image_sha256=self._sheet["image_sha256"],
        )
        return self.saved

    def _on_save(self) -> None:
        try:
            self.save()
        except OMRScannerError as exc:
            QMessageBox.warning(self, "Flag Sheet", exc.user_message)
            return
        self.accept()


# ----------------------------------------------------------------------
# Evidence export
# ----------------------------------------------------------------------
class _ExportThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, arguments: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("evidenceExportThread")
        self._arguments = arguments
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            result = evidence_export.export_evidence_package(
                **self._arguments,
                progress=lambda done, total, label: self.progress.emit(done, total, label),
                cancelled=self._cancel.is_set,
            )
        except OMRScannerError as exc:
            self.failed.emit(exc.user_message)
        except Exception as exc:  # report, never crash the window
            _LOGGER.exception("Evidence export failed")
            self.failed.emit(f"The export failed: {exc}")
        else:
            self.done.emit(result)


class EvidenceExportDialog(QDialog):
    """Choose where and how, then write the evidence package with progress."""

    def __init__(
        self,
        project_root: Path,
        *,
        project_name: str,
        operator: str,
        operator_email: str = "",
        operator_phone: str = "",
        settings: dict[str, Any],
        app_log_dir: Path | None,
        start_dir: Path,
        on_report_requested: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("evidenceExportDialog")
        self.setWindowTitle("Export Evidence Package")
        self._project_root = project_root
        self._operator = operator
        self._operator_email = operator_email
        self._operator_phone = operator_phone
        self._settings = settings
        self._app_log_dir = app_log_dir
        self._thread: _ExportThread | None = None
        self.result_path: Path | None = None
        self.result_files = 0
        self.as_zip = True

        layout = QVBoxLayout(self)
        warning = QLabel("<b>This package contains candidate data</b> - roll numbers, "
                         "answers, scores and scanned sheets. Carry it to the development "
                         "team on a drive you control; never attach it to a public issue.")
        warning.setObjectName("evidenceWarningLabel")
        warning.setWordWrap(True)
        layout.addWidget(warning)

        form = QFormLayout()
        row = QHBoxLayout()
        self.location_edit = QLineEdit(str(start_dir))
        self.location_edit.setObjectName("evidenceLocationEdit")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        row.addWidget(self.location_edit, 1)
        row.addWidget(browse)
        form.addRow("Save in:", row)
        self.name_edit = QLineEdit(evidence_export.default_package_name(project_name))
        self.name_edit.setObjectName("evidenceNameEdit")
        form.addRow("Name:", self.name_edit)
        layout.addLayout(form)

        self.zip_radio = QRadioButton("One ZIP file (easiest to carry)")
        self.zip_radio.setObjectName("evidenceZipRadio")
        self.zip_radio.setChecked(True)
        self.folder_radio = QRadioButton("A folder")
        self.folder_radio.setObjectName("evidenceFolderRadio")
        layout.addWidget(self.zip_radio)
        layout.addWidget(self.folder_radio)
        self.scans_checkbox = QCheckBox("Include the scanned answer sheets")
        self.scans_checkbox.setObjectName("evidenceScansCheckBox")
        self.scans_checkbox.setChecked(True)
        layout.addWidget(self.scans_checkbox)

        if on_report_requested is not None:
            report = QPushButton("Write an Operator Report first...")
            report.setObjectName("evidenceReportButton")
            report.clicked.connect(on_report_requested)
            layout.addWidget(report)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("evidenceProgressBar")
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        self.status_label = QLabel("")
        self.status_label.setObjectName("evidenceStatusLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.buttons = QDialogButtonBox()
        self.export_button = self.buttons.addButton(
            "Export", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.export_button.setObjectName("evidenceExportButton")
        self.close_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.export_button.clicked.connect(self.start_export)
        self.close_button.clicked.connect(self._on_close)
        layout.addWidget(self.buttons)
        self.resize(620, 360)

    @property
    def running(self) -> bool:
        """Whether an export is in progress."""
        return self._thread is not None and self._thread.isRunning()

    def destination(self) -> Path:
        """Where the package will be written."""
        name = self.name_edit.text().strip() or "OMRFlow-evidence"
        if self.zip_radio.isChecked() and not name.lower().endswith(".zip"):
            name += ".zip"
        return Path(self.location_edit.text().strip()) / name

    def start_export(self) -> None:
        """Start writing the package on a worker thread."""
        if self.running:
            return
        self.as_zip = self.zip_radio.isChecked()
        arguments = {
            "project_root": self._project_root,
            "destination": self.destination(),
            "as_zip": self.as_zip,
            "include_scans": self.scans_checkbox.isChecked(),
            "app_log_dir": self._app_log_dir,
            "operator": self._operator,
            "operator_email": self._operator_email,
            "operator_phone": self._operator_phone,
            "settings": self._settings,
            "extra_environment": {"qt_version": _qt_version()},
        }
        self._thread = _ExportThread(arguments, self)
        self._thread.progress.connect(self._on_progress)
        self._thread.done.connect(self._on_done)
        self._thread.failed.connect(self._on_failed)
        self.export_button.setEnabled(False)
        self.close_button.setText("Cancel")
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText("Preparing...")
        self._thread.start()

    def wait(self, milliseconds: int = 600_000) -> None:
        """Block until the export thread ends (tests)."""
        if self._thread is not None:
            self._thread.wait(milliseconds)

    def _on_progress(self, done: int, total: int, label: str) -> None:
        self.progress_bar.setMaximum(max(total, 1))
        self.progress_bar.setValue(done)
        self.status_label.setText(f"Copying {done} of {total}: {label}")

    def _on_done(self, result: evidence_export.EvidenceExportResult) -> None:
        self.result_path = result.path
        self.result_files = result.file_count
        size_mb = result.total_bytes / (1024 * 1024)
        text = f"Saved {result.file_count} files ({size_mb:,.1f} MB) to {result.path}."
        if result.missing_scans:
            text += (f" {len(result.missing_scans)} scan(s) could not be found and are "
                     "listed in scans/scan_map.csv.")
        if result.warnings:
            text += f" {len(result.warnings)} file(s) could not be copied (see manifest.json)."
        self.status_label.setText(text)
        self._finish()

    def _on_failed(self, message: str) -> None:
        self.status_label.setText(message)
        self._finish()

    def _finish(self) -> None:
        self.export_button.setEnabled(True)
        self.close_button.setText("Close")

    def _browse(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Where to save the evidence package", self.location_edit.text()
        )
        if directory:
            self.location_edit.setText(directory)

    def _on_close(self) -> None:
        if self.running and self._thread is not None:
            self._thread.cancel()
            self._thread.wait()
            return
        self.reject()

    def reject(self) -> None:
        """Cancel a running export (and wait for it) before closing."""
        if self.running and self._thread is not None:
            self._thread.cancel()
            self._thread.wait()
        super().reject()


def _qt_version() -> str:
    from PySide6.QtCore import qVersion

    return str(qVersion())


__all__ = ["EvidenceExportDialog", "OperatorReportDialog", "SheetNoteDialog"]
