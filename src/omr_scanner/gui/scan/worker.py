"""Running scan recognition off the GUI thread.

Purpose:
    Keep the window responsive while a batch runs, and deliver each result to
    the main thread the only way Qt permits: through a signal.

Responsibilities:
    * :class:`BatchWorker` - runs
      :func:`~omr_scanner.services.batch_processor.process_batch` in a
      `QThread` and re-emits its callbacks as signals.
    * :class:`PreviewWorker` - recognises one scan to obtain its preview image,
      for when the user selects a row whose preview was not kept.

What does NOT belong here:
    * Widget access. Nothing in this module touches a widget: a worker thread
      that paints is the classic Qt crash, and the whole point of the signal
      boundary is that the page decides what to do on the main thread.
    * Recognition logic, which belongs to the services this wraps.

Cancellation:
    Cooperative, by a flag the worker polls between files. A batch cannot be
    interrupted mid-file - OpenCV will not be stopped part-way through a warp -
    so "cancel" means "stop after the sheets currently being read", which is the
    honest behaviour and takes at most a second or two.

Threads and processes:
    This thread is the GUI's bridge to the batch, not the thing that does the
    reading. When the user's settings ask for more than one worker, the batch
    itself starts a pool of worker *processes* and this thread simply waits on
    it - so the pool belongs to a background thread, the signals still arrive on
    the main thread, and closing the page still shuts everything down through
    the same cancel-and-wait path.

Progress, and why it is *pulled* rather than pushed:
    A ten-thousand-sheet batch finishing eleven sheets a second would emit
    eleven progress signals a second per worker if each completion were pushed
    to the window. Instead this thread keeps the counts itself, in a
    :class:`~omr_scanner.services.batch_progress.BatchProgressTracker`, and the
    page reads a snapshot from it on its own timer, a few times a second. The
    counting stays exact - every completion is recorded - while the number of
    cross-thread events stops depending on how fast the machine is.

    The tracker is thread-safe, which is what makes that safe: this thread
    writes to it, the GUI thread reads from it, and neither waits for the other
    for longer than an integer increment.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QThread, Signal

from omr_scanner.services import (
    BatchOptions,
    BatchProgress,
    BatchProgressTracker,
    FilenameAllocator,
    JobStatus,
    ProcessedScan,
    RecognitionOutcome,
    ScanResult,
    intake,
    process_batch,
    recognise_scan,
    scan_lifecycle,
    scan_provenance,
)
from omr_scanner.services.batch_processor import BatchStage
from omr_scanner.services.recognition_settings import RecognitionOptions

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services import BatchRecorder, ProgressSnapshot
    from omr_scanner.services.run_hooks import RunHooks

_LOGGER = logging.getLogger(__name__)

TERMINAL_OUTCOMES: dict[str, JobStatus] = {
    RecognitionOutcome.COMPLETE.value: JobStatus.SUCCESS,
    RecognitionOutcome.REVIEW.value: JobStatus.WARNING,
    RecognitionOutcome.REGISTRATION_FAILED.value: JobStatus.FAILED,
    RecognitionOutcome.ERROR.value: JobStatus.FAILED,
}
"""Which recognition outcomes count as which kind of finished job.

A table rather than branching, and one that covers *every* outcome a finished
sheet can have: a sheet that failed is still a sheet that finished, and if it
were missing from here the progress bar would stall on a batch full of
unreadable files - which is exactly the batch a user most wants to watch."""


class BatchWorker(QThread):
    """Processes a list of scans in the background.

    Signals:
        progress: ``BatchProgress`` as each file starts and finishes.
        scan_done: ``ProcessedScan`` as soon as one file's outcome is known, so
            the list fills in progressively.
        finished_report: ``BatchReport`` once the run ends, cancelled or not.
        failed: ``str`` when the run itself could not start or crashed outright,
            as opposed to one file failing, which is a normal result.

    Args:
        paths: Scans to process, in order.
        template: The template to read them with.
        options: What the user chose in the Scan page.
        allocator: Name allocator; pass the page's own so that names stay unique
            across several runs in one session.
        workers: How many sheets to read at once. ``1`` keeps everything in this
            thread; more starts that many worker processes.
        parent: Optional Qt parent.
        tracker: Progress tracker to count into. One is created when omitted;
            a test passes its own with a fake clock and a short warm-up.
        recorder: Durable store for finished sheets (Phase 5), or ``None`` to
            run without persistence - which is what happens with no project
            open, and what the benchmark and most tests do. The recorder is
            driven from *this* thread, one result at a time, which is what
            keeps SQLite's single-writer assumption true without a lock.
        hooks: Observation points at the run's durable boundaries
            (:class:`~omr_scanner.services.run_hooks.RunHooks`); ``None`` in
            the application, set by the real-process crash harness.

    What counts as done (0.1.1 phase 3, S3):
        With a recorder, a sheet is counted, and ``scan_done`` is emitted for
        it, only once its durable work unit has **committed** - the recorder's
        ``on_commit``. A sheet a worker has read but the store has not yet
        committed is *in flight* (:attr:`ProgressSnapshot.in_flight`), never
        processed. Should the store fail, the sheets it could not save are
        emitted when the run ends so they can still be exported, and are
        still not counted.
    """

    progress = Signal(object)
    scan_done = Signal(object)
    duplicates_linked = Signal(object)
    """``tuple[DuplicateImage, ...]``: files of this run left unread because the
    scan session already holds their exact bytes (0.1.1 phase 4)."""
    finished_report = Signal(object)
    failed = Signal(str)
    stage = Signal(str)
    """``str``: what the run is doing *before* the first sheet is read -
    fingerprinting the files, starting the worker processes - so the page can
    say so instead of showing a bar that does not move. ``""`` once the first
    sheet is done."""
    finishing = Signal(str)
    """``str``: what the run is doing after the last sheet - saving, the
    batch-wide review pass. Separate from :attr:`stage` so a start-up message
    that arrives late can be told apart from one about the end of the run."""

    def __init__(
        self,
        paths: list[Path],
        template: OmrTemplate,
        options: BatchOptions,
        allocator: FilenameAllocator | None = None,
        parent: QObject | None = None,
        *,
        workers: int = 1,
        tracker: BatchProgressTracker | None = None,
        recorder: BatchRecorder | None = None,
        hooks: RunHooks | None = None,
    ) -> None:
        super().__init__(parent)
        self._paths = list(paths)
        self._template = template
        self._options = options
        self._allocator = allocator
        self._workers = max(1, workers)
        self._cancelled = False
        self._tracker = tracker if tracker is not None else BatchProgressTracker()
        self._tracker.start(len(self._paths), workers=self._workers)
        self._recorder = recorder
        self._hooks = hooks
        self._reading = False
        self.review_state_completed = False
        """Whether :meth:`run` completed the batch-scope review state itself."""
        self.review_state_failed = False
        """Whether that pass raised; the page then says the queue was not written."""
        self.review_duplicates = 0
        """Duplicate identifiers the pass found."""
        if recorder is not None:
            recorder.on_commit = self._on_committed

    def cancel(self) -> None:
        """Ask the run to stop after the sheets currently being read."""
        self._cancelled = True
        self._tracker.request_cancel()

    @property
    def tracker(self) -> BatchProgressTracker:
        """The run's progress tracker, safe to read from the GUI thread."""
        return self._tracker

    def progress_snapshot(self) -> ProgressSnapshot:
        """Return the current progress, for the page's refresh timer."""
        return self._tracker.snapshot()

    @property
    def cancelled(self) -> bool:
        """Whether cancellation has been requested."""
        return self._cancelled

    @property
    def workers(self) -> int:
        """How many sheets this run reads at once."""
        return self._workers

    @property
    def recorder(self) -> BatchRecorder | None:
        """The durable store this run is writing to, if any."""
        return self._recorder

    @property
    def persistence_failure(self) -> str:
        """Why results could not be stored, or ``""``.

        Read by the page when the run ends: a batch whose results were computed
        but not written is **not** a successful batch, and saying so is the
        whole point of tracking it separately from recognition failures.
        """
        return self._recorder.failure if self._recorder is not None else ""

    def run(self) -> None:
        """Process the batch. Runs on the worker thread; touches no widget."""
        count = f"{len(self._paths):,}"
        if self._recorder is not None:
            self.stage.emit(f"Fingerprinting {count} scan file(s)...")
        self._hash_sources_for_provenance()
        if self._recorder is not None:
            self.stage.emit("Checking for exact duplicate images...")
        self._leave_exact_duplicates_unread()
        if self._hooks is not None:
            self._hooks.submitted(self._batch_id, tuple(self._paths))
        self.stage.emit(
            f"Starting {self._workers} recognition worker(s)..."
            if self._workers > 1
            else "Starting recognition..."
        )
        try:
            report = process_batch(
                self._paths,
                self._template,
                options=self._options,
                allocator=self._allocator,
                on_progress=self._emit_progress,
                on_result=self._emit_result,
                should_cancel=lambda: self._cancelled,
                workers=self._workers,
            )
        except Exception as exc:
            self._tracker.fail()
            self._flush_recorder()
            self.failed.emit(str(exc))
            return
        # Flush before announcing the run is over. Anything still buffered is
        # finished work, and the page reports completion off the back of this
        # signal - so the last few sheets must be durable before it does.
        self.finishing.emit("Saving the last results...")
        self._flush_recorder()
        self._complete_review_state()
        self._tracker.finish(cancelled=report.cancelled)
        self.finished_report.emit(report)

    def _complete_review_state(self) -> None:
        """Run the batch-scope review pass here, not on the GUI thread.

        Duplicate identifiers and undefined set codes depend on the whole
        batch (ADR-0006), so they are completed once every sheet has
        committed - by this thread, which already owns the run's writes. On
        6,400 sheets the pass takes seconds; on the GUI thread that froze the
        window just as the run reported success. The run hooks fire in the
        same order as before: recognised, then review state completed.
        """
        if self._recorder is None:
            return
        from omr_scanner.errors import OMRScannerError
        from omr_scanner.services import scan_recovery

        batch_id = self._recorder.batch_id
        if self._hooks is not None:
            self._hooks.run_recognised(batch_id)
        self.finishing.emit("Checking duplicate IDs and set codes across the batch...")
        try:
            self.review_duplicates = scan_recovery.complete_batch_review_state(
                self._recorder.database, batch_id
            )
        except OMRScannerError:
            _LOGGER.exception("Conflicts could not be recorded for batch %s", batch_id)
            self.review_state_failed = True
        self.review_state_completed = True
        if self._hooks is not None:
            self._hooks.review_state_completed(batch_id)

    @property
    def _batch_id(self) -> str | None:
        return self._recorder.batch_id if self._recorder is not None else None

    def _hash_sources_for_provenance(self) -> None:
        """Fingerprint this batch's source files, off the GUI thread (Phase 10, §9/§10).

        Since 0.1.1 revised phase 5 the files are also recorded in the project's
        built-in **manual intake source**
        (:func:`~omr_scanner.services.intake.record_manual_batch`), through the
        same hashing routine - so *Add Folder -> Process All* and a watched
        source share one content identity and one ledger.

        A no-op with no project open (no recorder, nothing to persist a hash
        into) - which is exactly the benchmark and headless-tool situation.
        Never allowed to fail the run: provenance is a safety net, not a
        precondition for reading a sheet.
        """
        if self._recorder is None:
            return
        try:
            intake.record_manual_batch(self._recorder.database, self._recorder.batch_id)
        except Exception:
            _LOGGER.exception("Manual intake recording failed; hashing without the ledger")
            try:
                scan_provenance.compute_hashes_for_batch(
                    self._recorder.database, self._recorder.batch_id
                )
            except Exception:
                _LOGGER.exception("Content-hash provenance pass failed; processing continues")

    def _leave_exact_duplicates_unread(self) -> None:
        """Take the run's exact-duplicate images out of the work list, unread.

        The last step of registering the run's files, once their hashes are
        recorded and before any sheet is read: a byte-identical copy of a sheet
        the scan session already holds is linked to it
        (:func:`~omr_scanner.services.scan_lifecycle.link_exact_duplicates`)
        and never recognised. Like hashing, never allowed to fail the run.
        """
        if self._recorder is None:
            return
        try:
            linked = scan_lifecycle.link_exact_duplicates(
                self._recorder.database, self._recorder.batch_id, self._paths
            )
        except Exception:
            _LOGGER.exception("Exact-duplicate check failed; every file will be read")
            return
        try:
            intake.mirror_duplicates(self._recorder.database, self._recorder.batch_id)
        except Exception:
            _LOGGER.exception("Could not mirror duplicate links into the intake ledger")
        if not linked:
            return
        skipped = {str(item.path) for item in linked}
        self._paths = [path for path in self._paths if str(path) not in skipped]
        self._tracker.start(len(self._paths), workers=self._workers)
        self.duplicates_linked.emit(linked)

    def _flush_recorder(self) -> None:
        """Commit whatever the recorder still holds, if there is one.

        A store that still cannot commit leaves sheets that were read and not
        saved. They are handed to the page now - so the list can show them
        and the CSV can carry them - but they were never counted, because
        they are not done.
        """
        if self._recorder is None:
            return
        if not self._recorder.flush():
            for processed in self._recorder.unsaved_results():
                self.scan_done.emit(processed)

    def _emit_progress(self, update: BatchProgress) -> None:
        """Count the completion, then pass the event on.

        Counting happens here, in the parent process, on one thread, under the
        tracker's lock - never in a worker. That is what keeps the totals right
        when eight sheets finish at the same instant. With a store, a read
        sheet is only *in flight* here; it is counted when it commits.
        """
        status = TERMINAL_OUTCOMES.get(update.outcome)
        if status is not None and not self._reading:
            # The first finished sheet: the start-up stages are over.
            self._reading = True
            self.stage.emit("")
        if status is not None:
            if self._recorder is not None:
                self._tracker.note_read()
            else:
                self._tracker.record(status)
        elif self._hooks is not None and update.stage is BatchStage.STARTED:
            self._hooks.started(update.path)
        self.progress.emit(update)

    def _emit_result(self, processed: ProcessedScan) -> None:
        """Offer one finished sheet to the store; without one, hand it on now.

        With a store, the page hears about the sheet from :meth:`_on_committed`
        - after its work unit is durable - so a row is never shown done, nor
        counted, before it is saved (S3). A storage failure does not stop the
        batch: the remaining sheets are still worth reading, the failure is
        remembered on the recorder and reported when the run ends.
        """
        if self._recorder is not None:
            self._recorder.record(processed)
            return
        self.scan_done.emit(processed)

    def _on_committed(self, outcomes: Sequence[ProcessedScan]) -> None:
        """Count, and hand to the page, the sheets one commit made durable."""
        for processed in outcomes:
            status = TERMINAL_OUTCOMES.get(processed.outcome.value)
            if status is not None:
                self._tracker.record_committed(status)
            self.scan_done.emit(processed)
        if self._hooks is not None:
            self._hooks.committed(self._batch_id, outcomes)


class ScanCollectWorker(QThread):
    """Expands an Add Folder / Add Scans selection into scan files, off the GUI thread.

    Listing a folder of thousands of scans on a slow or network drive takes
    seconds; on the GUI thread that froze the window right after the folder
    dialog closed. This thread only *finds* files - it touches no widget and
    no database - and hands back ``(path, resolved)`` pairs from
    :func:`~omr_scanner.services.scan_import.collect_scan_files_resolved`.

    Signals:
        ready: ``tuple[tuple[Path, Path], ...]`` when the walk finishes.
        failed: ``str`` when the selection could not be read at all.
    """

    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, selection: Sequence[Path], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._selection = tuple(selection)

    def run(self) -> None:
        """Walk the selection. Runs on the worker thread."""
        from omr_scanner.services.scan_import import collect_scan_files_resolved

        try:
            found = collect_scan_files_resolved(self._selection)
        except OSError as exc:
            self.failed.emit(str(exc))
            return
        self.ready.emit(found)


class PreviewWorker(QThread):
    """Recognises one scan to obtain its rectified preview image.

    Batch runs deliberately discard previews (a hundred rectified pages is most
    of a gigabyte); when the user selects a row, this recreates the one they are
    looking at. Recognition is deterministic, so the values shown alongside the
    preview are the same ones the batch recorded.

    Signals:
        ready: ``ScanResult`` including its preview.
        failed: ``str`` when the scan could not be re-read at all.

    Args:
        path: The scan to preview.
        template: The template to read it with.
        parent: Optional Qt parent.
        manual_markers: Looks up the markers an operator placed for this sheet
            on the Resolve stage (``()`` when none). Called on the worker
            thread, so the lookup costs the GUI nothing; a sheet aligned by
            hand previews the way it was read rather than failing again.
    """

    ready = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        path: Path,
        template: OmrTemplate,
        parent: QObject | None = None,
        *,
        manual_markers: Callable[[], tuple[float, ...]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._path = path
        self._template = template
        self._manual_markers = manual_markers

    @property
    def path(self) -> Path:
        """The scan this worker is rendering."""
        return self._path

    def run(self) -> None:
        """Recognise the scan with a preview. Runs on the worker thread."""
        try:
            markers = self._manual_markers() if self._manual_markers is not None else ()
            if markers:
                result: ScanResult = recognise_scan(
                    self._path,
                    self._template,
                    options=RecognitionOptions(with_preview=True).with_manual_markers(markers),
                )
            else:
                result = recognise_scan(self._path, self._template, with_preview=True)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.ready.emit(result)


__all__ = ["BatchWorker", "PreviewWorker"]
