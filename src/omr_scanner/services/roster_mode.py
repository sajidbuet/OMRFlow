"""How an examination uses its candidate list (roster).

Three modes, chosen in *File > Project Configuration*:

* :attr:`RosterMode.PER_SET` (default) - each set has its own attendance
  workbook, which is also that set's result template. Unchanged behaviour.
* :attr:`RosterMode.COMMON` - one candidate list for every set. It is the
  project's *unscoped* roster: reconciliation reads every sheet of the
  session against it, and the result is one combined workbook built from it
  (each candidate's mark from their own set's key, a Set column, merit
  across all sets). See :func:`omr_scanner.services.report_store.generate_combined_xlsx`.
* :attr:`RosterMode.NONE` - no candidate list at all. Attendance and
  reconciliation are skipped and every effective scanned sheet is marked and
  reported on its own. See :mod:`omr_scanner.services.rosterless_results`.

The choice is stored in the project database (:class:`ProjectSetting`), so it
needs neither a migration nor a ``project.json`` format change, and every
change is recorded in the audit ledger. Changing it never deletes an imported
list: switching back finds the lists exactly as they were.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from omr_scanner.database.models import AuditEvent, ProjectSetting, SettingKey

if TYPE_CHECKING:  # pragma: no cover - typing only
    from omr_scanner.database.engine import ProjectDatabase

COMMON_SET_CODE = "ALL-SETS"
"""The report code of the combined (common-roster) result: its template
association, its file names and its audit rows."""

COMMON_SET_LABEL = "All sets"


class RosterMode(StrEnum):
    """How the examination's candidate list is used."""

    PER_SET = "per_set"
    COMMON = "common"
    NONE = "none"

    @property
    def label(self) -> str:
        """What the configuration dialog shows."""
        return {
            RosterMode.PER_SET: "One candidate list per set",
            RosterMode.COMMON: "One common candidate list for all sets",
            RosterMode.NONE: "Ignore the candidate list - result for every scanned sheet",
        }[self]


def roster_mode(database: ProjectDatabase) -> RosterMode:
    """The project's roster mode (default :attr:`RosterMode.PER_SET`)."""
    with database.session() as session:
        row = session.get(ProjectSetting, SettingKey.ROSTER_MODE)
        value = row.value if row is not None else ""
    try:
        return RosterMode(value) if value else RosterMode.PER_SET
    except ValueError:
        return RosterMode.PER_SET


def set_roster_mode(database: ProjectDatabase, mode: RosterMode, *, set_by: str = "") -> bool:
    """Store the roster mode, audited. Returns whether it changed."""
    previous = roster_mode(database)
    if previous is mode:
        return False
    moment = datetime.now(UTC)
    with database.session() as session:
        row = session.get(ProjectSetting, SettingKey.ROSTER_MODE)
        if row is None:
            session.add(
                ProjectSetting(key=SettingKey.ROSTER_MODE, value=mode.value, updated_at=moment)
            )
        else:
            row.value = mode.value
            row.updated_at = moment
        session.add(
            AuditEvent(
                occurred_at=moment, batch_id="", scan_id=0, conflict_id=0,
                entity_type="project_setting", entity_id=SettingKey.ROSTER_MODE,
                action="roster_mode_changed", reviewer=set_by.strip(),
                previous_value=previous.value, new_value=mode.value,
                detail=f"Candidate list: {mode.label}.",
            )
        )
    return True


def is_common(database: ProjectDatabase) -> bool:
    """Whether one candidate list serves every set."""
    return roster_mode(database) is RosterMode.COMMON


def is_ignored(database: ProjectDatabase) -> bool:
    """Whether the candidate list is ignored altogether."""
    return roster_mode(database) is RosterMode.NONE


__all__ = [
    "COMMON_SET_CODE",
    "COMMON_SET_LABEL",
    "RosterMode",
    "is_common",
    "is_ignored",
    "roster_mode",
    "set_roster_mode",
]
