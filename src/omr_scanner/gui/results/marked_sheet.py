"""The marked sheet: a candidate's score worked out on their own answer sheet.

Purpose:
    Paint a :class:`~omr_scanner.services.marked_sheet.MarkedSheetLayout` onto
    the straightened scan, show it in the Results stage's *Marked sheet* tab,
    and write it to image files - one candidate, or every listed one.

Responsibilities:
    * :func:`render_marked_sheet` - the one painter, used on screen and for
      every exported file alike, so the two never disagree.
    * :func:`annotate_job` - re-read one sheet and paint it (any thread).
    * :class:`MarkedSheetWorker` - one sheet, in the background.
    * :class:`AnnotateWorker` - many sheets to a folder, in the background.
    * :class:`MarkedSheetPanel` - the zoomable view with *Export Image...*.

What does NOT belong here:
    * What to draw, which is :mod:`omr_scanner.services.marked_sheet`.
    * The database. Jobs are gathered on the GUI thread
      (:func:`~omr_scanner.services.marked_sheet.jobs_for`); the workers here
      only read image files and paint.
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QRectF, Qt, QThread, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from omr_scanner.gui.icons import load_icon
from omr_scanner.services import RecognitionOptions, decode_image_file, recognise_scan
from omr_scanner.services.marked_sheet import (
    EXPELLED_TEXT,
    Box,
    MarkedSheetLayout,
    layout_for,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence

    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services import DecodedImage
    from omr_scanner.services.marked_sheet import SheetJob

_LOGGER = logging.getLogger(__name__)

IMAGE_FORMATS: tuple[tuple[str, str], ...] = (("PNG", "png"), ("JPEG", "jpg"))
"""The formats an annotated sheet can be saved in: label, extension."""

JPEG_QUALITY = 90
"""JPEG quality for exported sheets: small files, legible text."""

GREEN = QColor(0, 150, 60)
GREEN_FILL = QColor(40, 200, 90, 70)
RED = QColor(210, 30, 30)
RED_FILL = QColor(230, 40, 40, 45)
GREY = QColor(110, 110, 110)
ORANGE = QColor(200, 110, 0)
MARKER = QColor(0, 110, 220)
MARKER_FILL = QColor(0, 110, 220, 55)
PAPER = QColor(255, 255, 255, 215)
TICK = "✓"
CROSS = "✗"
DASH = chr(0x2013)


# ----------------------------------------------------------------------
# Painting
# ----------------------------------------------------------------------
def page_image(image: DecodedImage) -> QImage:
    """A decoded page as an RGB ``QImage`` (a copy, safe to keep)."""
    qt_format = (
        QImage.Format.Format_BGR888 if image.channels == 3 else QImage.Format.Format_Grayscale8
    )
    decoded = QImage(image.data, image.width, image.height, image.stride, qt_format)
    return decoded.convertToFormat(QImage.Format.Format_RGB32)


def _rect(box: Box, scale: float) -> QRectF:
    return QRectF(box.x * scale, box.y * scale, box.width * scale, box.height * scale)


FONT_FAMILIES = ["Segoe UI", "Arial", "Helvetica", "DejaVu Sans", "Segoe UI Symbol"]
"""Families tried in order; the symbol font supplies the tick and cross."""


def _font(pixels: float, *, bold: bool = True) -> QFont:
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPixelSize(max(int(pixels), 6))
    font.setBold(bold)
    return font


def _fit_font(text: str, pixels: float, width: float, *, bold: bool = True) -> QFont:
    """The largest font up to ``pixels`` high in which ``text`` fits ``width``."""
    font = _font(pixels, bold=bold)
    measured = QFontMetricsF(font).horizontalAdvance(text)
    while measured > width > 0 and font.pixelSize() > 6:
        font = _font(min(pixels * width / measured * 0.97, font.pixelSize() - 1), bold=bold)
        measured = QFontMetricsF(font).horizontalAdvance(text)
    return font


def _draw_label(
    painter: QPainter,
    text: str,
    colour: QColor,
    x: float,
    y: float,
    pixels: float,
    *,
    width: float = 0.0,
    edged: QColor | None = None,
) -> float:
    """Write ``text`` at ``x``, centred on ``y``, on a white chip; return its right edge.

    The font is ``pixels`` high, shrunk until the chip fits ``width`` when one
    is given; ``edged`` borders the chip (an answer an operator corrected).
    """
    font = _fit_font(text, pixels, width / 1.15) if width > 0 else _font(pixels)
    pixels = float(font.pixelSize())
    metrics = QFontMetricsF(font)
    width = metrics.horizontalAdvance(text)
    height = metrics.height()
    chip = QRectF(x - pixels * 0.15, y - height / 2, width + pixels * 0.3, height)
    if edged is None:
        painter.setPen(Qt.PenStyle.NoPen)
    else:
        painter.setPen(QPen(edged, max(pixels * 0.12, 1.0)))
    painter.setBrush(QBrush(QColor(255, 255, 255, 200)))
    painter.drawRoundedRect(chip, pixels * 0.2, pixels * 0.2)
    painter.setFont(font)
    painter.setPen(colour)
    painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
    return chip.right()


def _draw_cross(painter: QPainter, rect: QRectF, width: float) -> None:
    painter.setBrush(QBrush(RED_FILL))
    painter.setPen(QPen(RED, width * 0.6))
    painter.drawEllipse(rect)
    inset = rect.width() * 0.12
    inner = rect.adjusted(inset, inset, -inset, -inset)
    pen = QPen(RED, width * 1.3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(inner.topLeft(), inner.bottomRight())
    painter.drawLine(inner.topRight(), inner.bottomLeft())


def _draw_summary(painter: QPainter, layout: MarkedSheetLayout, scale: float) -> None:
    box = layout.summary_box
    if box is None:
        return
    lines: list[tuple[str, QColor, bool]] = []
    if layout.heading:
        lines.append((layout.heading, QColor(30, 30, 30), False))
    if layout.expelled:
        lines.append((EXPELLED_TEXT, RED, True))
    else:
        lines.extend((text, QColor(10, 10, 10), True) for text in layout.calculation)
    if layout.note:
        lines.append((layout.note, RED, False))
    if not lines:
        return
    rect = _rect(box, scale)
    painter.setPen(QPen(QColor(90, 90, 90, 200), max(scale * 2, 1.0)))
    painter.setBrush(QBrush(PAPER))
    painter.drawRoundedRect(rect, rect.height() * 0.08, rect.height() * 0.08)
    padding = rect.height() * 0.3 / (len(lines) + 0.6)
    line_height = (rect.height() - 2 * padding) / len(lines)
    for index, (text, colour, bold) in enumerate(lines):
        row = QRectF(
            rect.left() + padding * 2,
            rect.top() + padding + index * line_height,
            rect.width() - padding * 4,
            line_height,
        )
        painter.setFont(_fit_font(text, line_height * 0.72, row.width(), bold=bold))
        painter.setPen(colour)
        painter.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


def _draw_expelled_stamp(painter: QPainter, width: float, height: float) -> None:
    """EXPELLED across the middle of the sheet."""
    painter.save()
    painter.translate(width / 2, height / 2)
    painter.rotate(-25)
    font = _fit_font(EXPELLED_TEXT, height * 0.12, width * 0.8)
    metrics = QFontMetricsF(font)
    text_width = metrics.horizontalAdvance(EXPELLED_TEXT)
    text_height = metrics.height()
    rect = QRectF(-text_width / 2 - text_height * 0.3, -text_height / 2, text_width
                  + text_height * 0.6, text_height)
    painter.setBrush(QBrush(QColor(255, 255, 255, 170)))
    painter.setPen(QPen(RED, text_height * 0.06))
    painter.drawRoundedRect(rect, text_height * 0.1, text_height * 0.1)
    painter.setFont(font)
    painter.setPen(QColor(200, 20, 20, 230))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, EXPELLED_TEXT)
    painter.restore()


def render_marked_sheet(page: QImage, layout: MarkedSheetLayout) -> QImage:
    """Paint ``layout`` over a copy of ``page``.

    Args:
        page: The straightened sheet. May be smaller or larger than the
            canonical page; the layout is scaled to it.
        layout: What to draw, in canonical pixels.
    """
    image = page.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    scale = image.width() / layout.width if layout.width else 1.0
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    try:
        stroke = max(image.width() / 900.0, 1.0)
        for marker in layout.markers:
            painter.setPen(QPen(MARKER, stroke * 1.5))
            painter.setBrush(QBrush(MARKER_FILL))
            painter.drawRect(_rect(marker, scale))
        if layout.expelled:
            _draw_expelled_stamp(painter, image.width(), image.height())
            _draw_summary(painter, layout, scale)
            return image
        for question in layout.questions:
            boxes = question.key_bubbles or question.crossed
            size = max((box.height for box in boxes), default=layout.height * 0.012) * scale
            for box in question.key_bubbles:
                pen = QPen(GREEN, stroke * 1.6)
                if question.dashed:
                    pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    painter.setBrush(QBrush(GREEN_FILL))
                painter.setPen(pen)
                painter.drawEllipse(_rect(box, scale))
            for box in question.crossed:
                _draw_cross(painter, _rect(box, scale), stroke * 1.6)
            if question.correct:
                text, colour = f"{TICK} {question.mark_text}", GREEN
            elif question.mark < 0 or question.crossed:
                text, colour = f"{CROSS} {question.mark_text}", RED
            else:
                text, colour = f"{DASH} {question.mark_text}", GREY
            x, y = question.label_at[0] * scale, question.label_at[1] * scale
            _draw_label(
                painter,
                text,
                colour,
                x,
                y,
                size * 0.72,
                width=question.label_width * scale,
                edged=ORANGE if question.corrected else None,
            )
        _draw_summary(painter, layout, scale)
    finally:
        painter.end()
    return image


# ----------------------------------------------------------------------
# Re-reading and painting a sheet (any thread)
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class AnnotatedSheet:
    """One painted sheet, or why there is none."""

    job: SheetJob
    image: QImage | None = None
    error: str = ""


def annotate_job(job: SheetJob, template: OmrTemplate) -> AnnotatedSheet:
    """Re-read one job's sheet and paint its marks. Safe on a worker thread."""
    if not job.drawable or job.path is None:
        return AnnotatedSheet(job, error=job.problem or "There is no sheet to show.")
    try:
        result = recognise_scan(
            job.path,
            template,
            options=RecognitionOptions(
                with_preview=True,
                preview_max_dimension=None,
                keep_bubble_measurements=True,
                manual_markers=job.manual_markers,
            ),
        )
    except Exception as exc:  # a moved or unreadable file is reported, not raised
        _LOGGER.info("Sheet %s could not be re-read: %s", job.path.name, exc)
        return AnnotatedSheet(job, error=f"The scan could not be read: {exc}")
    if job.expelled and (result.preview is None or not result.canonical_width):
        # An expelled script need not register: stamp the scan as it is.
        return _expelled_original(job)
    if result.preview is None or not result.canonical_width:
        return AnnotatedSheet(
            job,
            error=result.registration_message
            or "The sheet did not register, so its marks cannot be placed.",
        )
    layout = layout_for(job, template, result)
    return AnnotatedSheet(job, image=render_marked_sheet(page_image(result.preview), layout))


def _expelled_original(job: SheetJob) -> AnnotatedSheet:
    """EXPELLED over the unaligned scan, for a script that did not register."""
    assert job.path is not None
    try:
        original = decode_image_file(job.path)
    except Exception as exc:
        return AnnotatedSheet(job, error=f"The scan could not be read: {exc}")
    width, height = float(original.width), float(original.height)
    margin = width * 0.03
    layout = MarkedSheetLayout(
        width=width,
        height=height,
        heading=job.heading,
        summary_box=Box(margin, margin, width * 0.6, max(height * 0.05, 40.0)),
        expelled=True,
    )
    return AnnotatedSheet(job, image=render_marked_sheet(page_image(original), layout))


def save_image(image: QImage, path: Path) -> bool:
    """Write ``image`` as PNG or JPEG, by ``path``'s extension."""
    if path.suffix.lower() in (".jpg", ".jpeg"):
        # Format inferred from the suffix (PySide6's stubs and runtime
        # disagree on the format argument's type).
        return bool(
            image.convertToFormat(QImage.Format.Format_RGB32).save(
                str(path), quality=JPEG_QUALITY
            )
        )
    return bool(image.convertToFormat(QImage.Format.Format_RGB888).save(str(path)))


class MarkedSheetWorker(QThread):
    """Re-reads and paints one sheet in the background.

    Signals:
        ready: :class:`AnnotatedSheet`.
    """

    ready = Signal(object)

    def __init__(
        self, job: SheetJob, template: OmrTemplate, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.job = job
        self._template = template

    def run(self) -> None:
        """Runs on the worker thread."""
        self.ready.emit(annotate_job(self.job, self._template))


@dataclass(frozen=True, slots=True)
class AnnotateSummary:
    """What an *Annotate Scripts* run wrote."""

    folder: Path
    written: tuple[Path, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()
    failed: tuple[tuple[str, str], ...] = ()
    cancelled: bool = False


def annotation_workers() -> int:
    """How many sheets to re-read at once: most cores, leaving one free."""
    return max(1, min(8, (os.cpu_count() or 2) - 1))


class AnnotateWorker(QThread):
    """Writes every job's marked sheet into a folder, in the background.

    Signals:
        progress: ``(done, total)``.
        finished_run: :class:`AnnotateSummary`.
    """

    progress = Signal(int, int)
    finished_run = Signal(object)

    def __init__(
        self,
        jobs: Sequence[SheetJob],
        template: OmrTemplate,
        folder: Path,
        extension: str,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._jobs = tuple(jobs)
        self._template = template
        self._folder = folder
        self._extension = extension
        self._stop = threading.Event()

    def cancel(self) -> None:
        """Stop after the sheets already being read."""
        self._stop.set()

    def _one(self, job: SheetJob) -> tuple[SheetJob, Path | None, str]:
        if self._stop.is_set():
            return job, None, "cancelled"
        sheet = annotate_job(job, self._template)
        if sheet.image is None:
            return job, None, sheet.error
        target = self._folder / f"{job.file_stem}.{self._extension}"
        if not save_image(sheet.image, target):
            return job, None, f"Could not write {target.name}."
        return job, target, ""

    def run(self) -> None:
        """Runs on the worker thread."""
        self._folder.mkdir(parents=True, exist_ok=True)
        drawable = [job for job in self._jobs if job.drawable]
        skipped = tuple(
            (job.candidate_id, job.problem) for job in self._jobs if not job.drawable
        )
        written: list[Path] = []
        failed: list[tuple[str, str]] = []
        total = len(drawable)
        self.progress.emit(0, total)
        done = 0
        with ThreadPoolExecutor(max_workers=annotation_workers()) as pool:
            for job, target, error in pool.map(self._one, drawable):
                done += 1
                if target is not None:
                    written.append(target)
                elif error != "cancelled":
                    failed.append((job.candidate_id, error))
                self.progress.emit(done, total)
        self.finished_run.emit(
            AnnotateSummary(
                folder=self._folder,
                written=tuple(written),
                skipped=skipped,
                failed=tuple(failed),
                cancelled=self._stop.is_set(),
            )
        )


# ----------------------------------------------------------------------
# The tab
# ----------------------------------------------------------------------
class FitMode:
    """How the view keeps the sheet sized as it is resized."""

    WIDTH = "width"
    HEIGHT = "height"
    MANUAL = "manual"


ZOOM_STEP = 1.25
"""How much one zoom click (or wheel notch) magnifies."""

PAN_FRACTION = 0.25
"""How far one pan click moves, as a fraction of the visible area."""


class _ZoomView(QGraphicsView):
    """A picture that zooms and pans; fits the sheet's width by default.

    Signals:
        double_clicked: The picture was double-clicked.
    """

    double_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self._item)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        # Always room for the vertical bar, so fitting the width never makes a
        # bar appear that then needs a horizontal one.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.mode = FitMode.WIDTH

    def set_image(self, image: QImage | None) -> None:
        """Show ``image`` (or nothing), fitted to the width."""
        self._item.setPixmap(QPixmap.fromImage(image) if image is not None else QPixmap())
        self.scene().setSceneRect(self._item.boundingRect())
        self.fit_width()

    def has_image(self) -> bool:
        """Whether a picture is on show."""
        return not self._item.pixmap().isNull()

    def zoom(self) -> float:
        """Screen pixels per sheet pixel."""
        return float(self.transform().m11())

    def _set_zoom(self, factor: float) -> None:
        self.resetTransform()
        self.scale(factor, factor)

    def fit_width(self) -> None:
        """Make the sheet's width fill the view; show its top."""
        self.mode = FitMode.WIDTH
        width = self._item.pixmap().width()
        if not width:
            return
        self._set_zoom(max(self.viewport().width() - 2, 1) / width)
        self.verticalScrollBar().setValue(self.verticalScrollBar().minimum())

    def fit_height(self) -> None:
        """Make the sheet's height fill the view - the whole page at once."""
        self.mode = FitMode.HEIGHT
        height = self._item.pixmap().height()
        if not height:
            return
        self._set_zoom(max(self.viewport().height() - 2, 1) / height)
        self.centerOn(self._item)

    def zoom_by(self, factor: float, *, under_mouse: bool = False) -> None:
        """Magnify by ``factor`` about the centre (or the mouse)."""
        if not self.has_image():
            return
        self.mode = FitMode.MANUAL
        anchor = (
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
            if under_mouse
            else QGraphicsView.ViewportAnchor.AnchorViewCenter
        )
        self.setTransformationAnchor(anchor)
        self.scale(factor, factor)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def zoom_in(self) -> None:
        """One step closer."""
        self.zoom_by(ZOOM_STEP)

    def zoom_out(self) -> None:
        """One step further away."""
        self.zoom_by(1 / ZOOM_STEP)

    def pan(self, horizontal: int, vertical: int) -> None:
        """Move the view a quarter of a screen per step (``-1``, ``0`` or ``1``)."""
        for bar, direction, extent in (
            (self.horizontalScrollBar(), horizontal, self.viewport().width()),
            (self.verticalScrollBar(), vertical, self.viewport().height()),
        ):
            if direction:
                bar.setValue(bar.value() + int(direction * extent * PAN_FRACTION))

    def wheelEvent(self, event: QWheelEvent) -> None:
        """The wheel - or a touchpad's two-finger drag - scrolls; Ctrl zooms.

        Zooming on every wheel event made a touchpad drag (which Windows
        delivers as wheel events) change the zoom instead of moving the sheet.
        A touchpad pinch arrives as Ctrl+wheel, so it still zooms.
        """
        if not self.has_image():
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                step = ZOOM_STEP if delta > 0 else 1 / ZOOM_STEP
                self.zoom_by(step, under_mouse=True)
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            # Sideways; Qt leaves Shift+wheel on the vertical bar.
            delta = event.angleDelta().y() or event.angleDelta().x()
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - int(delta / 120 * bar.singleStep() * 3))
            event.accept()
            return
        super().wheelEvent(event)

    def mouseDoubleClickEvent(self, _event: object) -> None:
        self.double_clicked.emit()

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)  # type: ignore[arg-type]
        if self.mode == FitMode.WIDTH:
            self.fit_width()
        elif self.mode == FitMode.HEIGHT:
            self.fit_height()


SHEET_HELP = (
    "Green: the right answer. Red cross: the candidate's wrong mark. Dashed "
    "green: the answer to a question left blank. Orange-edged label: an answer "
    "corrected on Resolve. Blue boxes: the alignment markers. Zoom with the "
    "buttons, Ctrl+wheel or a pinch; move the sheet by dragging it, with the "
    "wheel (Shift+wheel sideways) or with the arrows."
)


class SheetViewer(QWidget):
    """A marked sheet with buttons to fit, zoom and pan - no wheel needed.

    Signals:
        double_clicked: The sheet was double-clicked.
    """

    double_clicked = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        name: str = "markedSheet",
        toolbar: QHBoxLayout | None = None,
    ) -> None:
        """Build the view and its buttons.

        Args:
            parent: The owning widget.
            name: The prefix of the view's and buttons' object names.
            toolbar: A row to put the buttons on - an owner's row of its own
                controls, so they share one line - or ``None`` for a row of
                the viewer's own above the sheet.
        """
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        own_toolbar = toolbar is None
        self.toolbar = QHBoxLayout() if toolbar is None else toolbar
        self.view = _ZoomView()
        self.view.setObjectName(f"{name}View")
        self.view.setToolTip(SHEET_HELP)
        self.view.double_clicked.connect(self.double_clicked)
        self.buttons: dict[str, QToolButton] = {}
        for key, text, icon, tip, action in (
            ("fit_width", "Fit Width", "", "Make the sheet as wide as the view.",
             self.view.fit_width),
            ("fit_height", "Fit Height", "", "Show the whole height of the sheet.",
             self.view.fit_height),
            ("zoom_in", "", "zoom-in", "Zoom in.", self.view.zoom_in),
            ("zoom_out", "", "zoom-out", "Zoom out.", self.view.zoom_out),
            ("left", "\u2190", "", "Pan left.", lambda: self.view.pan(-1, 0)),
            ("up", "\u2191", "", "Pan up.", lambda: self.view.pan(0, -1)),
            ("down", "\u2193", "", "Pan down.", lambda: self.view.pan(0, 1)),
            ("right", "\u2192", "", "Pan right.", lambda: self.view.pan(1, 0)),
        ):
            button = QToolButton()
            button.setObjectName(f"{name}_{key}")
            if icon:
                button.setIcon(load_icon(icon))
            else:
                button.setText(text)
            button.setToolTip(tip)
            button.setAutoRepeat(key in ("zoom_in", "zoom_out", "left", "up", "down", "right"))
            button.clicked.connect(action)
            self.toolbar.addWidget(button)
            self.buttons[key] = button
        if own_toolbar:
            self.toolbar.addStretch(1)
            layout.addLayout(self.toolbar)
        layout.addWidget(self.view, stretch=1)
        self.set_image(None)

    def set_image(self, image: QImage | None) -> None:
        """Show ``image`` fitted to the width, or nothing."""
        self.view.set_image(image)
        for button in self.buttons.values():
            button.setEnabled(image is not None)


class MarkedSheetWindow(QDialog):
    """The marked sheet in its own large window. Double-click closes it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markedSheetWindow")
        self.setWindowTitle("Marked sheet")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        self.viewer = SheetViewer(self, name="markedSheetWindow")
        self.viewer.view.setToolTip(SHEET_HELP + " Double-click to close this window.")
        self.viewer.double_clicked.connect(self.close)
        layout.addWidget(self.viewer)
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            self.resize(int(screen.width() * 0.7), int(screen.height() * 0.9))
        else:
            self.resize(1100, 1000)

    def show_sheet(self, image: QImage | None, title: str) -> None:
        """Show ``image``, titled ``title``."""
        self.setWindowTitle(f"Marked sheet - {title}" if title else "Marked sheet")
        self.viewer.set_image(image)


class MarkedSheetPanel(QWidget):
    """A candidate's marked sheet, zoomable, with *Export Image...*.

    Signals:
        loaded: The sheet on show was painted (or found impossible to paint).
    """

    loaded = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markedSheetPanel")
        self._template: OmrTemplate | None = None
        self._job: SheetJob | None = None
        self._image: QImage | None = None
        self._worker: MarkedSheetWorker | None = None
        self._workers: list[MarkedSheetWorker] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # One row: the viewer's fit / zoom / pan buttons, what is on show,
        # then the larger window and the export - the sheet gets the rest.
        row = QHBoxLayout()
        row.setSpacing(2)
        self.viewer = SheetViewer(self, toolbar=row)
        self.status_label = QLabel("Select a candidate to see their marked sheet.")
        self.status_label.setObjectName("markedSheetStatus")
        self.status_label.setWordWrap(True)
        row.addSpacing(6)
        row.addWidget(self.status_label, stretch=1)
        self.pop_out_button = QToolButton()
        self.pop_out_button.setObjectName("markedSheetPopOutButton")
        self.pop_out_button.setIcon(load_icon("maximize"))
        self.pop_out_button.setText("Larger Window")
        self.pop_out_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.pop_out_button.setToolTip(
            "Larger window: open the sheet in a window of its own (or "
            "double-click the sheet)."
        )
        self.pop_out_button.clicked.connect(self.pop_out)
        row.addWidget(self.pop_out_button)
        self.export_button = QPushButton(load_icon("save"), "Export Image...")
        self.export_button.setObjectName("exportMarkedSheetButton")
        self.export_button.setToolTip("Save this marked sheet as a PNG or JPEG image.")
        self.export_button.clicked.connect(self.prompt_export)
        row.addWidget(self.export_button)
        layout.addLayout(row)
        self.viewer.view.setToolTip(SHEET_HELP + " Double-click for a larger window.")
        self.viewer.double_clicked.connect(self.pop_out)
        self.view = self.viewer.view
        layout.addWidget(self.viewer, stretch=1)
        self.sheet_window: MarkedSheetWindow | None = None
        self._refresh_enabled()

    @property
    def image(self) -> QImage | None:
        """The painted sheet on show, if any."""
        return self._image

    @property
    def job(self) -> SheetJob | None:
        """The candidate on show."""
        return self._job

    def set_template(self, template: OmrTemplate | None) -> None:
        """The template sheets are read with."""
        self._template = template

    def clear(self, message: str = "Select a candidate to see their marked sheet.") -> None:
        """Show nothing, with ``message``."""
        self._job = None
        self._image = None
        if self._worker is not None:
            self._worker = None
        self.viewer.set_image(None)
        self.status_label.setText(message)
        self._refresh_enabled()

    def show_job(self, job: SheetJob) -> bool:
        """Re-read and paint ``job``'s sheet in the background.

        Returns:
            Whether painting started.
        """
        if self._job is not None and self._job == job and self._image is not None:
            return False
        self._job = job
        self._image = None
        self.viewer.set_image(None)
        if self._template is None:
            self.status_label.setText("Load the project's template to draw the sheet.")
            self._refresh_enabled()
            self.loaded.emit()
            return False
        if not job.drawable:
            self.status_label.setText(f"<b>{job.candidate_id}</b>: {job.problem}")
            self._refresh_enabled()
            self.loaded.emit()
            return False
        self.status_label.setText(f"Marking <b>{job.candidate_id}</b>'s sheet...")
        worker = MarkedSheetWorker(job, self._template, self)
        worker.ready.connect(self._on_ready)
        self._worker = worker
        self._workers = [item for item in self._workers if item.isRunning()]
        self._workers.append(worker)
        worker.start()
        self._refresh_enabled()
        return True

    def _on_ready(self, sheet: AnnotatedSheet) -> None:
        if self._worker is None or sheet.job != self._job:
            return  # superseded by a later selection
        self._worker = None
        self._image = sheet.image
        self.viewer.set_image(sheet.image)
        if self.sheet_window is not None and self.sheet_window.isVisible():
            self.sheet_window.show_sheet(sheet.image, self._title())
        if sheet.image is None:
            self.status_label.setText(f"<b>{sheet.job.candidate_id}</b>: {sheet.error}")
        else:
            self.status_label.setText(
                f"<b>{sheet.job.candidate_id}</b>"
                + (" - EXPELLED" if sheet.job.expelled else "")
            )
        self._refresh_enabled()
        self.loaded.emit()

    def _title(self) -> str:
        job = self._job
        if job is None:
            return ""
        return job.heading + (" - EXPELLED" if job.expelled else "")

    def pop_out(self, _checked: bool = False) -> bool:
        """Show the sheet in a larger window, which follows the selection."""
        if self._image is None:
            return False
        if self.sheet_window is None:
            self.sheet_window = MarkedSheetWindow(self)
        self.sheet_window.show_sheet(self._image, self._title())
        self.sheet_window.show()
        self.sheet_window.raise_()
        self.sheet_window.activateWindow()
        return True

    def _refresh_enabled(self) -> None:
        self.export_button.setEnabled(self._image is not None)
        self.pop_out_button.setEnabled(self._image is not None)

    def prompt_export(self, _checked: bool = False) -> bool:
        """Ask where to save the sheet on show, and save it."""
        if self._image is None or self._job is None:
            return False
        path, chosen = QFileDialog.getSaveFileName(
            self,
            "Export Marked Sheet",
            str(Path.home() / f"{self._job.file_stem}.png"),
            "PNG image (*.png);;JPEG image (*.jpg *.jpeg)",
        )
        if not path:
            return False
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".jpg" if "JPEG" in chosen else ".png")
        return self.export_to(target)

    def export_to(self, target: Path) -> bool:
        """Save the sheet on show to ``target`` (PNG, or JPEG by extension)."""
        if self._image is None:
            return False
        if not save_image(self._image, target):
            QMessageBox.warning(self, "Export failed", f"Could not write {target}.")
            return False
        self.status_label.setText(f"Saved <b>{target.name}</b>.")
        return True

    def shutdown(self) -> None:
        """Wait for background reads before the window closes."""
        for worker in self._workers:
            worker.wait(5000)
