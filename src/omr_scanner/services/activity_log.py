"""The operator activity log.

Purpose:
    While evidence collection is on, record what the operator did and how long
    it took - stages entered and left, commands used, dialogs answered, runs
    started and finished, errors and freezes - so the development computer
    can see where an exam day went smoothly and where it did not.

Responsibilities:
    * :class:`ActivityLog` - appends one event per line to
      ``<project>/evidence/activity.jsonl``, stamped with the time, the
      operator name, the application version and this process's run id.
    * :class:`StageTimer` - turns "stage X is now shown" into enter/leave
      events with the time spent.

Privacy:
    The activity log follows the same rule as every OMRFlow log: no candidate
    names, roll numbers, answers or keys. It records control names, stage
    names, counts and durations. Callers pass only such values; the operator's
    own name is recorded because attribution is the point.

What does NOT belong here:
    * Review decisions in detail. The audit ledger already holds them; a
      decision appears here only as a pointer (its conflict id).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from omr_scanner import __version__
from omr_scanner.services.evidence_store import append_record, utc_now

_LOGGER = logging.getLogger(__name__)

_SCALARS = (str, int, float, bool, type(None))


def _clean(value: Any) -> Any:
    """A JSON-friendly copy: scalars as they are, containers recursively."""
    if isinstance(value, _SCALARS):
        return value
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(item) for item in value]
    return str(value)


class ActivityLog:
    """Appends operator activity events; a no-op until it has a file.

    One instance lives as long as the window. :meth:`attach` points it at an
    open project's evidence folder; :meth:`detach` stops writing when the
    project closes or collection is switched off. Writing never raises: a full
    disk must not stop an exam, so a failed write is logged once and dropped.
    """

    def __init__(self, operator: Callable[[], str]) -> None:
        self._operator = operator
        self._path: Path | None = None
        self.run_id = uuid.uuid4().hex[:12]
        self._failed = False

    @property
    def path(self) -> Path | None:
        """The file being written, or ``None`` while detached."""
        return self._path

    @property
    def active(self) -> bool:
        """Whether events are being written."""
        return self._path is not None

    def attach(self, path: Path) -> None:
        """Write events to ``path`` from now on."""
        self._path = path
        self._failed = False

    def detach(self) -> None:
        """Stop writing events."""
        self._path = None

    def record(self, event: str, **fields: Any) -> None:
        """Append one event. Does nothing while detached."""
        path = self._path
        if path is None:
            return
        record = {
            "t": utc_now(),
            "event": event,
            "operator": self._operator(),
            "version": __version__,
            "run": self.run_id,
            **{key: _clean(value) for key, value in fields.items()},
        }
        try:
            append_record(path, record)
        except OSError:
            if not self._failed:
                _LOGGER.exception("Could not write the activity log; events are dropped")
            self._failed = True


class StageTimer:
    """Records ``stage_entered`` / ``stage_left`` with the time spent."""

    def __init__(self, log: ActivityLog, clock: Callable[[], float] = time.monotonic) -> None:
        self._log = log
        self._clock = clock
        self._stage: str | None = None
        self._since = 0.0

    @property
    def current(self) -> str | None:
        """The stage being timed, if any."""
        return self._stage

    def enter(self, stage: str) -> None:
        """The stage now shown; the previous one is left first."""
        if stage == self._stage:
            return
        self.leave()
        self._stage = stage
        self._since = self._clock()
        self._log.record("stage_entered", stage=stage)

    def leave(self) -> None:
        """The current stage is no longer shown (or the project closed)."""
        if self._stage is None:
            return
        seconds = round(self._clock() - self._since, 3)
        self._log.record("stage_left", stage=self._stage, seconds=seconds)
        self._stage = None


__all__ = ["ActivityLog", "StageTimer"]
