"""Persist report configuration, and generate reports from canonical data.

Purpose:
    The repository and orchestration layer for Phase 9: which template and
    layout an operator chose for each set, the append-only generation audit,
    and the top-level "generate this set's report" operation that reads
    Phase 7's reconciliation and Phase 8's scoring - **never re-deriving
    either** - and drives :mod:`omr_scanner.reporting.excel`.

Scope:
    Database access and orchestration. The spreadsheet mechanics are
    :mod:`omr_scanner.reporting.excel`'s; the readiness rules are
    :mod:`omr_scanner.services.report_readiness`'s; this module wires them
    together and is where the safe-output-naming and never-silently-
    overwrite rules (§24, §25) live.

**Regenerate, never patch** (§23, following Phase 8's own rule exactly): a
report is an output. Every generation reads the roster, the reconciliation
state and the scoring results fresh from the database and rebuilds the whole
workbook; nothing here opens a previously generated report and edits a cell.

Privacy:
    No candidate ID, name, answer string or mark is logged. The processing
    log this module builds for the generated workbook is not a log line - it
    is examination-report content the operator asked for - but it still
    carries counts and hashes only, never a name (§21, §49).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fractions import Fraction
from typing import TYPE_CHECKING

from sqlalchemy import select

from omr_scanner import __version__
from omr_scanner.database.models import (
    GeneratedReport,
    ReportLayoutConfig,
    ReportTemplateAssociation,
)
from omr_scanner.domain.reconciliation import AttendanceState
from omr_scanner.domain.reporting import (
    ReadinessIssueKind,
    ReadinessReport,
    header_matches_maximum,
    safe_filename_component,
    total_header_for,
)
from omr_scanner.domain.scoring import ResultStatus
from omr_scanner.domain.session_population import SheetDisposition
from omr_scanner.domain.set_identity import canonical_code
from omr_scanner.errors import OMRScannerError
from omr_scanner.reporting import excel as rx
from omr_scanner.services import (
    reconciliation_store,
    scan_lifecycle,
    scoring_store,
    session_population,
    set_identity,
)
from omr_scanner.services.answer_key import plan_for
from omr_scanner.services.report_readiness import (
    acknowledge_incomplete_results,
    block_stale_results_for_final_export,
)
from omr_scanner.services.report_readiness import evaluate as evaluate_readiness_report
from omr_scanner.services.report_template import (
    ReportColumnMapping,
    ReportTemplateError,
    TemplateRoster,
    read_template,
)
from omr_scanner.services.roster_mode import COMMON_SET_CODE
from omr_scanner.services.set_identity import (
    SetCodeMap,
    distinct_codes,
    group_by_set,
    same_set,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy.orm import Session

    from omr_scanner.database.engine import ProjectDatabase
    from omr_scanner.domain.reconciliation import ReconciliationEntry
    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.reporting import statistics_sheets
    from omr_scanner.reporting.pdf import PdfExporter
    from omr_scanner.services.scoring_store import StoredResult

_LOGGER = logging.getLogger(__name__)


class ReportStoreError(OMRScannerError):
    """A report operation was refused. Always carries a ``user_message``."""


def _now() -> datetime:
    return datetime.now(UTC)


# ----------------------------------------------------------------------
# Sets known to this project
# ----------------------------------------------------------------------
def known_sets(database: ProjectDatabase, roster_id: int, batch_id: str) -> tuple[str, ...]:
    """Every set code this project has evidence of.

    The union of sets with a verified key, sets a script was actually read
    as, and sets an operator has already associated a template with - a
    template associated *before* any script of that set was scanned is still
    a set worth listing (an operator preparing report templates ahead of
    scoring).
    """
    batch_id = session_population.population_key(database, batch_id)
    from_keys = set(scoring_store.known_set_codes(database))
    from_results = {
        item.set_code
        for item in scoring_store.list_results(database, roster_id, batch_id)
        if item.set_code
    }
    from_associations = set(list_template_associations(database))
    # One entry per logical set: "a" from an old key and "A" from a result
    # are the same set.
    return distinct_codes(sorted(from_keys | from_results | from_associations))


@dataclass(frozen=True, slots=True)
class SetOverview:
    """One set's row in the Result Management set list (§6).

    Attributes:
        set_code: The set.
        script_count: How many scripts were read as this set - always
            knowable from Phase 8 alone, even before a template exists.
        scored_count / blocked_count: From the same scripts.
        has_verified_key / key_revision: Answer-key status.
        policy_revision: The active scoring-policy revision.
        template: The associated template, if any.

    **What this deliberately does not claim:** a true absentee has no
    script and therefore no set code anywhere in Phase 1-8's data - "who was
    assigned Set A" is knowable only from that set's own result template
    (§3, §8), which is exactly why the phase brief makes associating one
    mandatory before a set's *candidate roster* (as opposed to its script
    count) is known. See ``docs/reporting.md`` "Where a set's roster comes
    from".
    """

    set_code: str
    script_count: int = 0
    scored_count: int = 0
    blocked_count: int = 0
    has_verified_key: bool = False
    key_revision: int = 0
    policy_revision: int = 0
    template: StoredTemplateAssociation | None = None

    @property
    def report_readiness_label(self) -> str:
        """A one-word status for the set list's "Report readiness" column."""
        if self.template is None:
            return "Template required"
        if not self.has_verified_key:
            return "Key not verified"
        return "Ready"


def set_overview(
    database: ProjectDatabase, roster_id: int, batch_id: str
) -> tuple[SetOverview, ...]:
    """Build the Result Management set list, cheaply (§6).

    One read of the batch's results, grouped in Python - deliberately not
    one query per set, so the page costs the same whether the project has
    two sets or twenty.
    """
    batch_id = session_population.population_key(database, batch_id)
    results = scoring_store.list_results(database, roster_id, batch_id)
    keys = scoring_store.verified_keys(database)
    policy = scoring_store.active_policy(database)
    associations = list_template_associations(database)

    by_set = group_by_set((item.set_code, item) for item in results if item.set_code)

    # Grouped by logical set (canonically), one row per set.
    codes = distinct_codes(sorted({*by_set, *keys, *associations}))
    overviews = []
    for code in codes:
        rows = by_set.get(code, ())
        stored_key = keys.get(code)
        overviews.append(
            SetOverview(
                set_code=code,
                script_count=len(rows),
                scored_count=sum(1 for r in rows if r.status is ResultStatus.SCORED),
                blocked_count=sum(1 for r in rows if r.status is ResultStatus.BLOCKED),
                has_verified_key=stored_key is not None,
                key_revision=stored_key.revision if stored_key else 0,
                policy_revision=policy.revision,
                template=associations.get(code),
            )
        )
    return tuple(overviews)


# ----------------------------------------------------------------------
# Template association
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class StoredTemplateAssociation:
    """One set's chosen result template, as stored."""

    association_id: int
    set_code: str
    template_path: str
    template_sha256: str
    sheet_name: str
    mapping: ReportColumnMapping
    updated_at: datetime
    updated_by: str = ""
    set_id: str | None = None
    source_kind: str = "manual"
    """``"attendance"`` when this workbook is also the set's attendance list."""


def _to_association(row: ReportTemplateAssociation) -> StoredTemplateAssociation:
    return StoredTemplateAssociation(
        association_id=row.association_id,
        set_code=row.set_code,
        set_id=row.set_id,
        source_kind=row.source_kind,
        template_path=row.template_path,
        template_sha256=row.template_sha256,
        sheet_name=row.sheet_name,
        mapping=ReportColumnMapping(
            roll=row.roll_column,
            marks=row.marks_column,
            serial=row.serial_column,
            name=row.name_column,
            rank=row.rank_column,
        ),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def associate_template(
    database: ProjectDatabase,
    set_code: str,
    template_path: Path,
    mapping: ReportColumnMapping,
    *,
    sheet_name: str,
    updated_by: str = "",
    set_id: str | None = None,
    source_kind: str = "manual",
) -> StoredTemplateAssociation:
    """Record (or replace) the result template for one set.

    Args:
        database: The open project database.
        set_code: The code this template belongs to.
        template_path: The workbook. Never modified - generation copies it.
        mapping: Which column holds what.
        sheet_name: The worksheet the roster is read from.
        updated_by: Who chose it.
        set_id: The defined set's stable identifier, when the code names one.
            Stored alongside ``set_code`` so a later correction to the code
            cannot orphan the template.
        source_kind: ``"attendance"`` when this workbook is also the set's
            attendance list, ``"manual"`` when it was chosen separately.

    Raises:
        ReportStoreError: The template cannot be hashed (typically: it has
            disappeared since it was chosen).

    Not revisioned (see :class:`~omr_scanner.database.models.
    ReportTemplateAssociation`'s own docstring): this updates the one row for
    ``set_code`` in place. Every *generation* still records its own snapshot
    on :class:`GeneratedReport`, which is where reproducibility actually
    lives.
    """
    digest = _hash_file(template_path)
    moment = _now()
    with database.session() as session:
        row = _association_row(session, set_code)
        if row is None:
            row = ReportTemplateAssociation(set_code=set_code, created_at=moment)
            session.add(row)
        if set_id is not None:
            row.set_id = set_id
        row.source_kind = source_kind
        row.template_path = str(template_path)
        row.template_sha256 = digest
        row.sheet_name = sheet_name
        row.header_row = 0  # informational only; the roster is re-read fresh each time
        row.roll_column = mapping.roll
        row.marks_column = mapping.marks
        row.serial_column = mapping.serial
        row.name_column = mapping.name
        row.rank_column = mapping.rank
        row.updated_at = moment
        row.updated_by = updated_by.strip()
        session.flush()
        stored = _to_association(row)
    _LOGGER.info("Report template associated: set=%s sheet=%r", set_code, sheet_name)
    return stored


def release_attendance_template(database: ProjectDatabase, set_id: str) -> bool:
    """Forget a set's result template **if it arrived as its attendance file**.

    Args:
        database: The open project database.
        set_id: The defined set.

    Returns:
        Whether an association was removed.

    Called when that set's attendance file is replaced by one that cannot
    itself serve as a template. The old workbook was adopted *because* it was
    the attendance list; once another list replaces it, keeping it would build
    the set's result on a superseded file - and the Attendance screen went on
    showing the old file's name beside the new one, which is how the defect was
    reported. A template an operator chose deliberately (``source_kind``
    ``"manual"``) is left alone: it was never tied to the attendance file.
    """
    with database.session() as session:
        row = session.scalars(
            select(ReportTemplateAssociation).where(
                ReportTemplateAssociation.set_id == set_id
            )
        ).first()
        if row is None or row.source_kind != "attendance":
            return False
        session.delete(row)
    _LOGGER.info("Superseded attendance template released for set %s", set_id)
    return True


def release_attendance_template_for_code(database: ProjectDatabase, set_code: str) -> bool:
    """:func:`release_attendance_template` for a report code with no defined set.

    Used for the combined result of a common candidate list
    (:data:`~omr_scanner.services.roster_mode.COMMON_SET_CODE`).
    """
    with database.session() as session:
        row = _association_row(session, set_code)
        if row is None or row.source_kind != "attendance":
            return False
        session.delete(row)
    return True


def _hash_file(path: Path) -> str:
    """Return the SHA-256 of a file's bytes.

    Used both to record and to later verify that a template was not
    modified between association and generation.
    """
    import hashlib

    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError as exc:
        raise ReportStoreError(
            f"Could not read template to hash it: {exc}",
            user_message=f"'{path.name}' could not be read.",
        ) from exc


def _association_row(
    session: Session, set_code: str, *, unlinked_only: bool = False
) -> ReportTemplateAssociation | None:
    """The association row for one set, compared canonically.

    ``report_template_association.set_code`` is stored as it was written; a
    template associated under ``"a"`` is Set ``A``'s. Exact matches are
    preferred, so a legacy pair of rows ``A`` / ``a`` still finds its own.
    """
    statement = select(ReportTemplateAssociation).order_by(
        ReportTemplateAssociation.association_id
    )
    if unlinked_only:
        statement = statement.where(ReportTemplateAssociation.set_id.is_(None))
    rows = [row for row in session.scalars(statement).all() if same_set(row.set_code, set_code)]
    # set-identity: exact - prefer the row stored under this very spelling.
    exact = [row for row in rows if row.set_code == set_code]
    found = exact or rows
    return found[0] if found else None


def get_template_association(
    database: ProjectDatabase, set_code: str
) -> StoredTemplateAssociation | None:
    """Return the stored template association for one set, or ``None``."""
    with database.session() as session:
        row = _association_row(session, set_code)
        return _to_association(row) if row is not None else None


def list_template_associations(
    database: ProjectDatabase,
) -> SetCodeMap[StoredTemplateAssociation]:
    """Every set's template association, keyed by set code (compared canonically)."""
    with database.session() as session:
        rows = session.scalars(
            select(ReportTemplateAssociation).order_by(ReportTemplateAssociation.association_id)
        ).all()
        return SetCodeMap((row.set_code, _to_association(row)) for row in rows)


def get_template_association_for_set(
    database: ProjectDatabase, set_id: str, set_code: str
) -> StoredTemplateAssociation | None:
    """Return the template belonging to one defined set, or ``None``.

    Resolution is by :attr:`set_id` first - the persistent link - and only
    then by ``set_code``, which covers a template associated before sets were
    defined. A row matched by code while carrying a *different* ``set_id`` is
    deliberately **not** returned: it belongs to another set, and handing it
    over is exactly the cross-set substitution §15 forbids.
    """
    with database.session() as session:
        row = session.scalars(
            select(ReportTemplateAssociation).where(
                ReportTemplateAssociation.set_id == set_id
            )
        ).first()
        if row is not None:
            return _to_association(row)

        row = _association_row(session, set_code, unlinked_only=True)
        return _to_association(row) if row is not None else None


def load_roster_for_set(
    database: ProjectDatabase, set_code: str, set_id: str | None = None
) -> TemplateRoster:
    """Read the associated template fresh, for validation or generation.

    Args:
        database: The open project database.
        set_code: The set's code.
        set_id: The defined set's stable identifier, when there is one. Given,
            the template is resolved by it - so a template belonging to a
            *different* set that happens to share a code is never read.

    Raises:
        ReportStoreError: No template is associated with ``set_code``.
        ReportTemplateError: The template cannot be read (moved, corrupted,
            or its mapped columns no longer fit the sheet).

    Always reads the file again rather than trusting a cached roster -
    consistent with "regenerate, never patch": if the operator has edited
    their own template since associating it, the next validation or
    generation sees the current file, not a snapshot of the day it was
    chosen.
    """
    from pathlib import Path as _Path

    association = (
        get_template_association_for_set(database, set_id, set_code)
        if set_id is not None
        else get_template_association(database, set_code)
    )
    if association is None:
        raise ReportStoreError(
            f"No template associated with set {set_code}",
            user_message=f"Select a result template for Set {set_code} first.",
        )
    return read_template(
        _Path(association.template_path), association.mapping, sheet=association.sheet_name
    )


# ----------------------------------------------------------------------
# Layout configuration
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class StoredLayoutConfig:
    """One layout configuration row, with its settings and provenance."""

    config_id: int
    set_code: str
    settings: rx.LayoutSettings
    updated_at: datetime
    updated_by: str = ""


_LAYOUT_COLUMNS: tuple[str, ...] = (
    "title_text", "subtitle_text", "examination_name", "footer_text",
    "auto_update_marks_header", "logo_path", "logo_max_width_px",
    "logo_max_height_px", "font_family", "title_font_size", "header_font_size",
    "body_font_size", "bold_headers", "page_size", "orientation",
    "margin_top_mm", "margin_bottom_mm", "margin_left_mm", "margin_right_mm",
    "fit_to_width", "scale_percent", "center_horizontally", "repeat_header_row",
)


def _to_layout_settings(row: ReportLayoutConfig) -> rx.LayoutSettings:
    import json

    overrides = json.loads(row.column_header_overrides_json or "{}")
    return rx.LayoutSettings(
        title_text=row.title_text,
        subtitle_text=row.subtitle_text,
        examination_name=row.examination_name,
        footer_text=row.footer_text,
        column_header_overrides=overrides,
        auto_update_marks_header=row.auto_update_marks_header,
        logo_path=row.logo_path,
        logo_max_width_px=row.logo_max_width_px,
        logo_max_height_px=row.logo_max_height_px,
        font_family=row.font_family,
        title_font_size=row.title_font_size,
        header_font_size=row.header_font_size,
        body_font_size=row.body_font_size,
        bold_headers=row.bold_headers,
        page_size=row.page_size,
        orientation=row.orientation,
        margin_top_mm=row.margin_top_mm,
        margin_bottom_mm=row.margin_bottom_mm,
        margin_left_mm=row.margin_left_mm,
        margin_right_mm=row.margin_right_mm,
        fit_to_width=row.fit_to_width,
        scale_percent=row.scale_percent,
        center_horizontally=row.center_horizontally,
        repeat_header_row=row.repeat_header_row,
    )


def _layout_row(session: Session, set_code: str) -> ReportLayoutConfig | None:
    """One set's layout row (``""`` is the project default), compared canonically."""
    rows = [
        row
        for row in session.scalars(
            select(ReportLayoutConfig).order_by(ReportLayoutConfig.config_id)
        ).all()
        if same_set(row.set_code, set_code)
    ]
    # set-identity: exact - prefer the row stored under this very spelling.
    exact = [row for row in rows if row.set_code == set_code]
    found = exact or rows
    return found[0] if found else None


def get_layout_config(database: ProjectDatabase, set_code: str = "") -> StoredLayoutConfig:
    """Return one set's layout configuration, falling back to the project default.

    Creates the project-wide default row (``set_code=""``) with the class
    defaults the first time it is asked for - the same "conservative
    default, created on first read" pattern
    :func:`omr_scanner.services.scoring_store.active_policy` uses - so a
    project that has never configured anything still generates a report
    using sensible, explicit settings rather than an implicit absence of
    configuration.
    """
    with database.session() as session:
        row = _layout_row(session, set_code)
        if row is not None:
            return StoredLayoutConfig(
                config_id=row.config_id, set_code=row.set_code,
                settings=_to_layout_settings(row), updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
        if set_code:
            # No per-set override - fall back to the project default without
            # creating a redundant duplicate row for this set.
            default = get_layout_config(database, "")
            return StoredLayoutConfig(
                config_id=default.config_id, set_code=set_code,
                settings=default.settings, updated_at=default.updated_at,
                updated_by=default.updated_by,
            )
        moment = _now()
        if database.read_only:
            # Phase 10, §42: never write from a read-only session, including
            # this function's own "create the project default on first read"
            # behaviour. The unpersisted default (`config_id=0`) is what a
            # freshly-created project would show anyway.
            return StoredLayoutConfig(
                config_id=0, set_code="", settings=rx.LayoutSettings(), updated_at=moment,
            )
        created = ReportLayoutConfig(set_code="", created_at=moment, updated_at=moment)
        session.add(created)
        session.flush()
        return StoredLayoutConfig(
            config_id=created.config_id, set_code="",
            settings=_to_layout_settings(created), updated_at=moment,
        )


def save_layout_config(
    database: ProjectDatabase,
    set_code: str,
    settings: rx.LayoutSettings,
    *,
    updated_by: str = "",
) -> StoredLayoutConfig:
    """Store layout settings for the project (``set_code=""``) or one set.

    Updated in place - layout is presentation, not a score-affecting input,
    so it does not need Phase 8's revision-and-stale machinery. What matters
    for reproducibility is captured at generation time, on
    :class:`GeneratedReport`.
    """
    import json

    moment = _now()
    with database.session() as session:
        row = _layout_row(session, set_code)
        if row is None:
            row = ReportLayoutConfig(set_code=set_code, created_at=moment)
            session.add(row)
        row.title_text = settings.title_text
        row.subtitle_text = settings.subtitle_text
        row.examination_name = settings.examination_name
        row.footer_text = settings.footer_text
        row.column_header_overrides_json = json.dumps(dict(settings.column_header_overrides))
        row.auto_update_marks_header = settings.auto_update_marks_header
        row.logo_path = settings.logo_path
        row.logo_max_width_px = settings.logo_max_width_px
        row.logo_max_height_px = settings.logo_max_height_px
        row.font_family = settings.font_family
        row.title_font_size = settings.title_font_size
        row.header_font_size = settings.header_font_size
        row.body_font_size = settings.body_font_size
        row.bold_headers = settings.bold_headers
        row.page_size = settings.page_size
        row.orientation = settings.orientation
        row.margin_top_mm = settings.margin_top_mm
        row.margin_bottom_mm = settings.margin_bottom_mm
        row.margin_left_mm = settings.margin_left_mm
        row.margin_right_mm = settings.margin_right_mm
        row.fit_to_width = settings.fit_to_width
        row.scale_percent = settings.scale_percent
        row.center_horizontally = settings.center_horizontally
        row.repeat_header_row = settings.repeat_header_row
        row.updated_at = moment
        row.updated_by = updated_by.strip()
        session.flush()
        return StoredLayoutConfig(
            config_id=row.config_id, set_code=set_code, settings=settings,
            updated_at=moment, updated_by=row.updated_by,
        )


# ----------------------------------------------------------------------
# Safe output naming (§24, §25)
# ----------------------------------------------------------------------
def unique_output_path(directory: Path, stem: str, suffix: str) -> Path:
    """Return a path in ``directory`` guaranteed not to already exist.

    Tries ``stem.suffix`` first, then ``stem_1.suffix``, ``stem_2.suffix``,
    ... - the incremented-filename half of §25's no-silent-overwrite rule.
    An explicit overwrite (the operator confirming "replace it") is a
    separate, deliberate caller decision - see :func:`generate_xlsx`'s
    ``allow_overwrite`` - never this function's default.
    """
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    counter = 1
    while True:
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


OUTPUT_TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"
"""Local date and time appended to every generated file name, e.g.
``Exam_Set2_Result_20261129-153647.xlsx``."""


def timestamped_stem(stem: str, moment: datetime) -> str:
    """``stem`` followed by ``moment`` in **local** time, filename-safe.

    The timestamp makes each export identifiable at a glance and sorts
    chronologically in a file browser; :func:`unique_output_path` still
    guarantees no overwrite if two exports land in the same second.
    """
    return f"{stem}_{moment.astimezone().strftime(OUTPUT_TIMESTAMP_FORMAT)}"


def existing_outputs(
    database: ProjectDatabase,
    set_codes: Sequence[str],
    report_types: Sequence[str],
    output_dir: Path,
) -> dict[str, tuple[Path, ...]]:
    """Files earlier successful generations wrote for these sets, still on disk.

    Only files inside ``output_dir`` are returned - a path recorded
    elsewhere (a preview in the temporary folder, a project moved from
    another machine) is never offered for replacement.

    Returns:
        ``{set_code: (path, ...)}`` for every requested set that has at
        least one such file, oldest first.
    """
    from pathlib import Path as _Path

    wanted = {canonical_code(code): code for code in set_codes}
    root = _Path(output_dir).resolve()
    with database.session() as session:
        rows = session.execute(
            select(GeneratedReport.set_code, GeneratedReport.output_path)
            .where(GeneratedReport.status == "success")
            .where(GeneratedReport.report_type.in_(list(report_types)))
            .where(GeneratedReport.output_path != "")
            .order_by(GeneratedReport.generated_at, GeneratedReport.report_id)
        ).all()
    found: dict[str, list[Path]] = {}
    seen: set[Path] = set()
    for code, recorded in rows:
        key = canonical_code(str(code))
        if key not in wanted:
            continue
        path = _Path(str(recorded))
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file() or not resolved.is_relative_to(root):
            continue
        seen.add(resolved)
        found.setdefault(wanted[key], []).append(resolved)
    return {code: tuple(paths) for code, paths in found.items()}


def locked_outputs(paths: Sequence[Path]) -> tuple[Path, ...]:
    """Those of ``paths`` another program holds open for writing.

    Excel opens a workbook denying write access to everyone else, so
    opening it for update fails while it is open there - the case that
    would otherwise make *Replace* half-succeed.
    """
    locked = []
    for path in paths:
        try:
            with path.open("r+b"):
                pass
        except PermissionError:
            locked.append(path)
        except OSError:
            continue
    return tuple(locked)


def remove_outputs(paths: Sequence[Path]) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Delete replaced export files. Returns ``(removed, not_removed)``.

    The audit rows that recorded them are kept: the history of what was
    generated stays complete even after the file itself is replaced.
    """
    removed, failed = [], []
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            removed.append(path)
        except OSError as exc:
            _LOGGER.warning("Could not remove replaced report %s: %s", path.name, exc)
            failed.append(path)
        else:
            _LOGGER.info("Replaced report removed: %s", path.name)
            removed.append(path)
    return tuple(removed), tuple(failed)


def default_output_stem(project_name: str, set_code: str, report_label: str) -> str:
    """``<Project>_<Set>_<Label>``, every component sanitised for a filename."""
    parts = (
        safe_filename_component(project_name, fallback="Project"),
        safe_filename_component(f"Set{set_code}", fallback="Set"),
        safe_filename_component(report_label, fallback="Result"),
    )
    return "_".join(parts)


# ----------------------------------------------------------------------
# Gathering canonical inputs (never re-derived)
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SetGenerationInputs:
    """Every canonical fact one set's generation reads, gathered once."""

    entries: tuple[ReconciliationEntry, ...]
    results_by_candidate: dict[str, StoredResult]
    verified_key: scoring_store.StoredKey | None
    policy: scoring_store.StoredPolicy
    question_plan_count: int
    unattached_rescans: tuple[str, ...] = ()
    """File names of outstanding rescans that may belong to this set but are
    filed under no candidate - see :func:`_unattached_rescans`."""
    unattached_deferred: tuple[str, ...] = ()
    """File names of deferred sheets that may belong to this set but are
    filed under no candidate - see :func:`_unattached_deferred`."""
    expelled: frozenset[str] = frozenset()
    """Candidates whose script was excluded as *Candidate expelled*: written
    ``EXPELLED`` and never reported as missing a mark."""


def gather_set_inputs(
    database: ProjectDatabase, roster_id: int, batch_id: str, template: OmrTemplate, set_code: str
) -> SetGenerationInputs:
    """Read every Phase 7/8 fact one set's report needs, in one pass.

    This, and only this, is where Phase 9 is allowed to look at Phase 7/8
    state - every later step in generation works from what this function
    returned, never from a second, possibly inconsistent read.
    """
    batch_id = session_population.population_key(database, batch_id)
    entries = reconciliation_store.list_entries(database, roster_id, batch_id)
    results = scoring_store.list_results(database, roster_id, batch_id, template)
    results_by_candidate = {item.candidate_id: item for item in results}
    keys = scoring_store.verified_keys(database)
    policy = scoring_store.active_policy(database)
    plan = plan_for(template)
    return SetGenerationInputs(
        entries=entries,
        results_by_candidate=results_by_candidate,
        verified_key=keys.get(set_code),
        policy=policy,
        question_plan_count=plan.question_count,
        unattached_rescans=_unattached_rescans(database, batch_id, set_code, entries),
        unattached_deferred=_unattached_deferred(database, batch_id, set_code, entries),
        expelled=scan_lifecycle.expelled_candidates(database, batch_id),
    )


def _unattached_rescans(
    database: ProjectDatabase,
    batch_id: str,
    set_code: str,
    entries: Sequence[ReconciliationEntry],
) -> tuple[str, ...]:
    """Outstanding rescans relevant to a set that no candidate row accounts for.

    A rejected sheet filed under a candidate already produces that
    candidate's own readiness issue. One whose Student ID or set is unknown
    does not - and a report that ignored it would look complete while a paper
    that might belong to it is still waiting to be rescanned.
    """
    attached = {
        view.script.scan_id
        for entry in entries
        for view in entry.scripts
        if view.script.rejected
    }
    return tuple(
        case.source_name
        for case in scan_lifecycle.outstanding_for_set(database, batch_id, set_code)
        if case.scan_id not in attached
    )


def _unattached_deferred(
    database: ProjectDatabase,
    batch_id: str,
    set_code: str,
    entries: Sequence[ReconciliationEntry],
) -> tuple[str, ...]:
    """Deferred sheets relevant to a set that no candidate row accounts for."""
    attached = {
        view.script.scan_id
        for entry in entries
        for view in entry.scripts
        if view.script.deferred
    }
    return tuple(
        case.source_name
        for case in scan_lifecycle.deferred_for_set(database, batch_id, set_code)
        if case.scan_id not in attached
    )


def incomplete_phrase(rescans: int, deferred: int) -> str:
    """Name what makes results incomplete, e.g. ``2 rejected sheet(s) ...``."""
    parts = []
    if rescans:
        parts.append(f"{rescans} rejected sheet(s) awaiting rescan")
    if deferred:
        parts.append(f"{deferred} deferred sheet(s) excluded from scoring")
    return " and ".join(parts)


def _decisions_for(
    roster: TemplateRoster, inputs: SetGenerationInputs
) -> dict[str, rx.CandidateReportRow]:
    """Turn canonical Phase 7/8 state into per-roll Rollwise decisions.

    The one place attendance/score facts become "what goes in this cell" -
    every rule here is read from :class:`~omr_scanner.domain.reconciliation.
    ReconciliationEntry` and :class:`~omr_scanner.services.scoring_store.
    StoredResult` directly, never guessed from the template's own leftover
    marks column.
    """
    entries_by_id = {entry.candidate_id: entry for entry in inputs.entries}
    decisions: dict[str, rx.CandidateReportRow] = {}
    for row in roster.rows:
        if not row.roll:
            continue
        if row.roll in inputs.expelled:
            decisions[row.roll] = rx.CandidateReportRow(
                roll=row.roll, is_absent=True, expelled=True
            )
            continue
        entry = entries_by_id.get(row.roll)
        if entry is None or not entry.is_registered:
            continue  # reported by readiness; nothing to decide here
        if entry.effective_attendance is AttendanceState.ABSENT:
            decisions[row.roll] = rx.CandidateReportRow(roll=row.roll, is_absent=True)
            continue
        result = inputs.results_by_candidate.get(row.roll)
        score = result.final_score if result and result.has_mark else None
        decisions[row.roll] = rx.CandidateReportRow(
            roll=row.roll, is_absent=False, final_score=score
        )
    return decisions


def _statistics_data(
    database: ProjectDatabase,
    roster: TemplateRoster,
    decisions: Mapping[str, rx.CandidateReportRow],
    inputs: SetGenerationInputs,
    set_code: str,
    maximum: Fraction | None,
) -> statistics_sheets.StatisticsData:
    """Per-question marks of every scored candidate, in the template's order.

    Each candidate's breakdown is regenerated with the key and policy
    revisions *their own result* was computed with - the same pure function
    that produced the mark, as the Results detail panel and dashboard do.
    A candidate whose breakdown cannot be regenerated still contributes the
    final mark, with blank question cells.
    """
    from omr_scanner.domain.scoring import score_answers
    from omr_scanner.reporting import statistics_sheets
    from omr_scanner.services.result_analytics import load_keys_and_policies

    scored = []
    for row in roster.rows:
        decision = decisions.get(row.roll)
        result = inputs.results_by_candidate.get(row.roll)
        if decision is None or decision.is_absent or decision.final_score is None:
            continue
        scored.append((row, decision.final_score, result))
    keys, policies = load_keys_and_policies(
        database, [result for _row, _mark, result in scored if result is not None]
    )
    numbers: set[int] = set()
    candidates = []
    for row, final_score, result in scored:
        marks: dict[int, Fraction] = {}
        if result is not None and result.answer_key_id is not None:
            key = keys.get(result.answer_key_id)
            policy = policies.get(result.policy_id) if result.policy_id is not None else None
            if key is not None and policy is not None:
                try:
                    breakdown = score_answers(
                        result.answer_string, key, policy,
                        first_question=result.first_question,
                    )
                except ValueError:
                    breakdown = None
                if breakdown is not None:
                    marks = {item.number: item.mark for item in breakdown.questions}
        numbers.update(marks)
        candidates.append(
            statistics_sheets.CandidateQuestionMarks(
                roll=row.roll, name=row.name, question_marks=marks,
                final_score=final_score,
            )
        )
    return statistics_sheets.StatisticsData(
        set_code=set_code,
        question_numbers=tuple(sorted(numbers)),
        candidates=tuple(candidates),
        maximum_score=maximum,
    )


def _add_combined_set_sheets(
    database: ProjectDatabase,
    output_path: Path,
    roster: TemplateRoster,
    decisions: Mapping[str, rx.CandidateReportRow],
    inputs: SetGenerationInputs,
    set_by_roll: Mapping[str, str],
) -> None:
    """One answer-key sheet and one statistics pair per set of a combined result.

    Question statistics are per set because each set's paper has its own key:
    question 5 of Set A and question 5 of Set B are different questions.
    """
    from dataclasses import replace as _replace

    from omr_scanner.reporting import statistics_sheets

    keys = scoring_store.verified_keys(database)
    read_as = {item.set_code for item in inputs.results_by_candidate.values() if item.set_code}
    for code in distinct_codes(sorted(read_as | set(set_by_roll.values()))):
        stored = keys.get(code)
        if stored is not None:
            rx.add_answer_key_sheet(
                output_path, set_code=code, key=stored.key, key_id=stored.key_id,
                sheet_name=f"Answer Key - Set {code}"[:31],
            )
        mine = {
            roll: item for roll, item in decisions.items()
            if same_set(set_by_roll.get(roll, ""), code)
        }
        if not mine:
            continue
        per_set = _replace(inputs, verified_key=stored)
        statistics_sheets.add_statistics_sheets(
            output_path,
            _statistics_data(database, roster, mine, per_set, code, _maximum_score(per_set)),
            question_sheet_name=f"Question Stats - Set {code}"[:31],
            distribution_sheet_name=f"Mark Dist - Set {code}"[:31],
        )


def _maximum_score(inputs: SetGenerationInputs) -> Fraction | None:
    """The best score a candidate could obtain on this set's paper."""
    if inputs.verified_key is None:
        return None
    return inputs.policy.policy.correct_mark * inputs.verified_key.key.question_count


# ----------------------------------------------------------------------
# Readiness (public entry point)
# ----------------------------------------------------------------------
def check_readiness(
    database: ProjectDatabase,
    roster_id: int,
    batch_id: str,
    template: OmrTemplate,
    set_code: str,
    *,
    for_final_export: bool,
) -> ReadinessReport:
    """The full readiness report for one set (§32).

    Args:
        database: The open project database.
        roster_id: The active candidate roster.
        batch_id: The batch whose scores are being reported on.
        template: The template the batch was read with.
        set_code: The set to check.
        for_final_export: When ``True``, a stale result becomes a blocking
            issue rather than a warning - the distinction §8 draws between
            what a preview may show and what a final export must never
            present as finished.
    """
    batch_id = session_population.population_key(database, batch_id)
    try:
        roster = load_roster_for_set(database, set_code)
    except (ReportStoreError, ReportTemplateError) as exc:
        kind = (
            ReadinessIssueKind.NO_TEMPLATE
            if isinstance(exc, ReportStoreError)
            else ReadinessIssueKind.TEMPLATE_UNREADABLE
        )
        from omr_scanner.domain.reporting import ReadinessIssue

        return ReadinessReport(
            set_code=set_code,
            issues=(ReadinessIssue(kind, exc.user_message or str(exc)),),
        )

    inputs = gather_set_inputs(database, roster_id, batch_id, template, set_code)
    report = evaluate_readiness_report(
        set_code=set_code,
        roster=roster,
        entries=inputs.entries,
        results_by_candidate=inputs.results_by_candidate,
        has_verified_key=inputs.verified_key is not None,
        unattached_rescans=inputs.unattached_rescans,
        unattached_deferred=inputs.unattached_deferred,
        # set-identity: exact - a reserved sentinel code, never a printed set.
        all_sets=set_code == COMMON_SET_CODE,
        expelled=inputs.expelled,
    )
    report = with_session_issues(report, database, batch_id, final=for_final_export)
    return block_stale_results_for_final_export(report) if for_final_export else report


# ----------------------------------------------------------------------
# Session scope: provisional while open, final only once closed (0.1.1 phase 4)
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SessionScope:
    """The scan session a report is generated from.

    Attributes:
        scan_session_id: The session, or ``None`` for a batch belonging to no
            session (only before the upgrade backfill).
        name: Its name, for labels.
        is_open: Whether it is OPEN - its results are then provisional.
        closed_at: The ``closed_at`` of its current close (``None`` while open).
    """

    scan_session_id: str | None
    name: str = ""
    is_open: bool = False
    closed_at: datetime | None = None

    @property
    def provisional(self) -> bool:
        """Whether results from this scope are provisional (an open session)."""
        return self.scan_session_id is not None and self.is_open


def session_scope(database: ProjectDatabase, batch_id: str) -> SessionScope:
    """The scan session ``batch_id`` (any batch of it, or its store) belongs to."""
    from omr_scanner.domain.scan_sessions import ScanSessionState
    from omr_scanner.services import scan_sessions

    scan_session_id = session_population.session_of_batch(database, batch_id)
    if scan_session_id.startswith(session_population.LONE_BATCH_PREFIX):
        return SessionScope(scan_session_id=None)
    info = scan_sessions.get_scan_session(database, scan_session_id)
    if info is None or info.virtual:
        return SessionScope(scan_session_id=None)
    return SessionScope(
        scan_session_id=scan_session_id,
        name=info.name,
        is_open=info.state is not ScanSessionState.CLOSED,
        closed_at=info.closed_at if info.state is ScanSessionState.CLOSED else None,
    )


def provisional_notice(scope: SessionScope) -> str:
    """The sentence every provisional screen and export carries."""
    return (
        f"PROVISIONAL RESULTS: scan session '{scope.name}' is still open; these "
        "results may change. Final Export closes the session first."
    )


def with_session_issues(
    report: ReadinessReport, database: ProjectDatabase, batch_id: str, *, final: bool
) -> ReadinessReport:
    """Add the session-level readiness issues one set's rows cannot show.

    * Sheets of the session not read yet (a batch still running, or
      interrupted): results could still change - blocking for Final Export.
    * For a Final Export, an OPEN session: :attr:`ReadinessIssueKind.SESSION_OPEN`,
      blocking and not acknowledgeable - Final Export requires a CLOSED session.
    """
    from dataclasses import replace as _replace

    from omr_scanner.domain.reporting import ReadinessIssue

    extra: list[ReadinessIssue] = []
    unread = len(
        session_population.population(database, batch_id).with_disposition(
            SheetDisposition.NOT_READ
        )
    )
    if unread:
        extra.append(
            ReadinessIssue(
                ReadinessIssueKind.SCORING_INCOMPLETE,
                f"{unread} sheet(s) of this scan session have not been read yet. "
                "Finish or resume the batch on the Scan stage first.",
            )
        )
    scope = session_scope(database, batch_id)
    if final and scope.provisional:
        extra.append(
            ReadinessIssue(
                ReadinessIssueKind.SESSION_OPEN,
                f"Scan session '{scope.name}' is open, so its results are provisional. "
                "Final Export requires a closed session - choose Close session and "
                "generate final export.",
            )
        )
    if not extra:
        return report
    return _replace(report, issues=(*report.issues, *extra))


@dataclass(frozen=True, slots=True)
class FinalExportStatus:
    """Whether a set's latest Final Export still stands.

    Attributes:
        state: ``none`` (never exported finally from this session),
            ``current`` (generated from the session's present close) or
            ``stale`` (the session was reopened since - re-closing does not
            revive it; only regeneration does).
        report_id / generated_at / output_path: The latest final output.
    """

    state: str
    report_id: int = 0
    generated_at: datetime | None = None
    output_path: str = ""

    @property
    def label(self) -> str:
        """Operator-facing wording."""
        return {
            "none": "No final export yet",
            "current": "Final export current",
            "stale": "Final export STALE - session reopened; regenerate",
        }[self.state]


def _same_moment(first: datetime | None, second: datetime | None) -> bool:
    if first is None or second is None:
        return False
    return first.replace(tzinfo=None) == second.replace(tzinfo=None)


def final_export_status(
    database: ProjectDatabase, batch_id: str, set_code: str
) -> FinalExportStatus:
    """The state of ``set_code``'s latest Final Export from ``batch_id``'s session."""
    from omr_scanner.services import scan_sessions

    scope = session_scope(database, batch_id)
    if scope.scan_session_id is None or not scan_sessions.has_scope_schema(database):
        return FinalExportStatus(state="none")
    wanted = canonical_code(set_code)
    with database.session() as session:
        rows = session.execute(
            select(
                GeneratedReport.report_id,
                GeneratedReport.set_code,
                GeneratedReport.generated_at,
                GeneratedReport.output_path,
                GeneratedReport.session_closed_at,
            )
            .where(GeneratedReport.scan_session_id == scope.scan_session_id)
            .where(GeneratedReport.is_final.is_(True))
            .where(GeneratedReport.status == "success")
            .order_by(GeneratedReport.generated_at.desc(), GeneratedReport.report_id.desc())
        ).all()
    for report_id, code, generated_at, output_path, closed_at in rows:
        if canonical_code(str(code)) != wanted:
            continue
        current = not scope.is_open and _same_moment(closed_at, scope.closed_at)
        return FinalExportStatus(
            state="current" if current else "stale",
            report_id=int(report_id),
            generated_at=generated_at,
            output_path=str(output_path),
        )
    return FinalExportStatus(state="none")


class SetGenerationRefusedError(ReportStoreError):
    """A set cannot be generated because something it needs is missing.

    Raised *before* any file is written, and never satisfied by substituting
    another set's data - see :func:`resolve_set_sources`.
    """


@dataclass(frozen=True, slots=True)
class SetSources:
    """Which roster and which template one defined set's report comes from.

    Distinct from :class:`SetGenerationInputs`, which holds the Phase 7/8
    *facts* a report is built from. This holds the two things that decide
    **whose** facts those are - and both are resolved from the set, which is
    what makes cross-set contamination impossible by construction rather than
    by care: there is no project-wide roster or template to fall back to.
    """

    set_id: str
    set_code: str
    set_description: str
    roster_id: int
    association: StoredTemplateAssociation


def resolve_set_sources(database: ProjectDatabase, set_id: str) -> SetSources:
    """Resolve one set's roster and template, or refuse with a reason.

    The §15 guard, in one place. A set with no attendance workbook, or with
    attendance but no usable result template, stops here with a message that
    **names the set**. Nothing falls back to another set's workbook, to the
    most recently imported roster, or to a project-wide default, because no
    such fallback is reachable from this function: the roster is looked up by
    ``set_id``, and the template by ``set_id`` first (see
    :func:`get_template_association_for_set`).

    Raises:
        SetGenerationRefused: No such set, no attendance, or no template.
    """
    from omr_scanner.services import project_sets, reconciliation_store

    exam_set = project_sets.get_set(database, set_id)
    if exam_set is None:
        raise SetGenerationRefusedError(
            f"No set with id {set_id!r}",
            user_message="That set no longer exists in this project.",
        )
    identity = set_identity.load(database)
    if identity.is_colliding(exam_set.code):
        found = tuple(
            item for item in identity.collisions if same_set(item.canonical, exam_set.code)
        )
        raise SetGenerationRefusedError(
            f"Set {exam_set.code} collides with another set's code",
            user_message=(
                f"Set {exam_set.code}'s result cannot be generated yet. "
                + set_identity.describe_collisions(found)
            ),
        )

    roster = reconciliation_store.active_roster(database, set_id)
    if roster is None:
        raise SetGenerationRefusedError(
            f"Set {exam_set.code} has no attendance roster",
            user_message=(
                "No attendance/template workbook has been assigned to "
                f"Set {exam_set.code}."
            ),
        )

    association = get_template_association_for_set(database, set_id, exam_set.code)
    if association is None:
        raise SetGenerationRefusedError(
            f"Set {exam_set.code} has no result template",
            user_message=(
                f"Set {exam_set.code} has no result template workbook. Its "
                "attendance file cannot supply one (a CSV has no layout, and "
                "a workbook needs a marks column), so choose a template for "
                "this set before generating its result."
            ),
        )

    return SetSources(
        set_id=set_id,
        set_code=exam_set.code,
        set_description=exam_set.description,
        roster_id=roster.roster_id,
        association=association,
    )


# ----------------------------------------------------------------------
# Generation
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenerationOutcome:
    """What one generation attempt produced (or why it did not)."""

    report_id: int
    set_code: str
    report_type: str
    status: str
    output_path: Path | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    readiness: ReadinessReport | None = None

    @property
    def ok(self) -> bool:
        """Whether a report was actually written."""
        return self.status == "success" and self.output_path is not None


def generate_xlsx(
    database: ProjectDatabase,
    roster_id: int,
    batch_id: str,
    template: OmrTemplate,
    set_code: str,
    *,
    project_name: str,
    output_dir: Path,
    computed_by: str = "",
    final: bool = True,
    should_cancel: Callable[[], bool] | None = None,
    set_id: str | None = None,
    acknowledge_incomplete: bool = False,
    output_label: str | None = None,
    moment: datetime | None = None,
) -> GenerationOutcome:
    """Generate one set's XLSX report from canonical stored data.

    Args:
        database: The open project database.
        roster_id: The active candidate roster.
        batch_id: The batch whose scores are being reported on.
        template: The template the batch was read with.
        set_code: The set to generate a report for.
        project_name: The open project's display name, used in the output
            filename and the Summary sheet.
        output_dir: Where the workbook is written - typically the project's
            ``exports`` directory.
        computed_by: Who ran the generation, if known - recorded on the
            audit row and in the Processing Log.
        final: When ``True`` (Final Export), a blocking readiness issue
            refuses generation outright. When ``False`` (Preview), generation
            proceeds and every issue - including ones that would block a
            final export - is returned as a warning, so an operator can see
            what a candidate row will look like *and* what needs fixing
            before it is official (§8).
        should_cancel: Polled once before the (fast, in-memory) work begins;
            reporting has no long per-candidate loop worth checking mid-way,
            unlike Phase 8's batch scoring.
        set_id: The defined set this report belongs to, when there is one.
            Given, both the result template and the roster are resolved by it,
            so a project whose sets share a code - or whose sets share roll
            numbers - cannot have one set's template or candidates reached
            from another's generation. Prefer :func:`generate_for_set`, which
            resolves it and refuses missing inputs up front.
        acknowledge_incomplete: The operator's explicit *Export incomplete
            results*. Demotes outstanding-rescan issues - and only those - so
            a final export may proceed while rejected sheets still await
            their rescan. The acknowledgement is recorded in the audit ledger
            against ``computed_by`` (which is then required) and written into
            the workbook's Processing Log, so the file says it is incomplete.
        output_label: The file-name label in place of ``Result`` /
            ``Result_Provisional`` - ``Preview`` for a preview.
        moment: The generation time (also the file-name timestamp); now when
            omitted. A PDF run passes its own so its files share one stamp.

    Returns:
        The outcome, always backed by a :class:`GeneratedReport` audit row -
        including on failure, so "we tried to generate Set C and it failed
        because X" is itself part of the permanent record (§33: one set's
        failure must be diagnosable without corrupting anything else's).
    """
    batch_id = session_population.population_key(database, batch_id)
    moment = moment or _now()
    if should_cancel is not None and should_cancel():
        return GenerationOutcome(
            report_id=0, set_code=set_code, report_type="xlsx", status="cancelled"
        )

    try:
        roster = load_roster_for_set(database, set_code, set_id)
    except (ReportStoreError, ReportTemplateError) as exc:
        return _record_failure(database, set_code, "xlsx", exc, moment)

    from omr_scanner.services.roster_mode import COMMON_SET_LABEL

    # The combined result of a common candidate list: one workbook, every
    # set's candidates, each marked against their own set's key.
    # set-identity: exact - a reserved sentinel code, never a printed set.
    combined = set_code == COMMON_SET_CODE
    inputs = gather_set_inputs(database, roster_id, batch_id, template, set_code)
    readiness = evaluate_readiness_report(
        set_code=set_code,
        roster=roster,
        entries=inputs.entries,
        results_by_candidate=inputs.results_by_candidate,
        has_verified_key=inputs.verified_key is not None,
        unattached_rescans=inputs.unattached_rescans,
        unattached_deferred=inputs.unattached_deferred,
        all_sets=combined,
        expelled=inputs.expelled,
    )
    readiness = with_session_issues(readiness, database, batch_id, final=final)
    scope = session_scope(database, batch_id)
    outstanding = readiness.outstanding_rescans
    deferred = readiness.deferred_sheets
    incomplete = incomplete_phrase(outstanding, deferred)
    acknowledged = bool(final and acknowledge_incomplete and (outstanding or deferred))
    if acknowledged and not computed_by.strip():
        return GenerationOutcome(
            report_id=0, set_code=set_code, report_type="xlsx", status="blocked",
            warnings=(
                "Exporting incomplete results must be acknowledged by a named "
                "operator. Set your name in File > Settings first.",
            ),
            readiness=readiness,
        )
    if final:
        readiness = block_stale_results_for_final_export(readiness)
        if acknowledged:
            readiness = acknowledge_incomplete_results(readiness)
        if not readiness.is_ready:
            return GenerationOutcome(
                report_id=0, set_code=set_code, report_type="xlsx", status="blocked",
                warnings=readiness.describe(), readiness=readiness,
            )

    warnings: list[str] = list(readiness.describe()) if readiness.has_warnings else []
    if incomplete:
        # First, so that nobody reading the Processing Log can miss it.
        warnings.insert(
            0,
            (
                f"INCOMPLETE RESULTS: exported with {incomplete} - acknowledged by "
                f"{computed_by.strip()}."
            )
            if acknowledged
            else f"Results incomplete: {incomplete}.",
        )
    if scope.provisional:
        # Every export of an open session says so, first of all.
        warnings.insert(0, provisional_notice(scope))

    try:
        association = (
            get_template_association_for_set(database, set_id, set_code)
            if set_id is not None
            else get_template_association(database, set_code)
        )
        assert association is not None  # load_roster_for_set already required this
        layout = get_layout_config(database, set_code).settings

        decisions = _decisions_for(roster, inputs)
        maximum = _maximum_score(inputs)
        header_override = None
        if layout.auto_update_marks_header and maximum is not None:
            current_header = _current_marks_header(roster)
            if not header_matches_maximum(current_header, maximum):
                header_override = total_header_for(maximum)

        label = output_label or (
            "Result_Provisional" if scope.provisional else "Result"
        )
        stem = timestamped_stem(default_output_stem(project_name, set_code, label), moment)
        output_path = unique_output_path(output_dir, stem, ".xlsx")

        rx.copy_into(association_path(association), output_path)
        rollwise_result = rx.populate_rollwise(
            output_path, roster, decisions, marks_header_override=header_override
        )
        warnings.extend(
            f"Roll {roll} could not be resolved to a decision and was left unchanged."
            for roll in rollwise_result.unresolved_rows
        )
        set_by_roll: dict[str, str] = {}
        if combined:
            set_by_roll = {
                roll: result.set_code
                for roll, result in inputs.results_by_candidate.items()
                if result.set_code
                and roll in decisions
                and not decisions[roll].is_absent
            }
            rx.write_set_column(output_path, roster, set_by_roll)

        scored_marks = [
            item.final_score
            for item in decisions.values()
            if not item.is_absent and item.final_score is not None
        ]
        meritwise = rx.build_meritwise_from_rollwise(
            output_path,
            roster,
            _meritwise_order(roster, decisions),
            serial_column=(
                association.mapping.serial + 1
                if association.mapping.serial is not None
                else None
            ),
            rank_column=(
                association.mapping.rank + 1
                if association.mapping.rank is not None
                else None
            ),
            marks_column=association.mapping.marks + 1,
            scratch_dir=output_dir,
        )
        warnings.extend(meritwise.warnings)

        present_count = sum(1 for item in decisions.values() if not item.is_absent)
        absent_count = sum(1 for item in decisions.values() if item.is_absent)
        summary = rx.SummaryData(
            project_name=project_name,
            set_code=COMMON_SET_LABEL if combined else set_code,
            registered=len(roster.rows),
            present=present_count, absent=absent_count, scored=len(scored_marks),
            unresolved=len(rollwise_result.unresolved_rows), maximum_score=maximum,
            highest_score=max(scored_marks) if scored_marks else None,
            lowest_score=min(scored_marks) if scored_marks else None,
            mean_score=(
                Fraction(sum(scored_marks), len(scored_marks)) if scored_marks else None
            ),
            median_score=_median(scored_marks),
            scoring_policy_summary=inputs.policy.policy.describe(),
            answer_key_revision=inputs.verified_key.revision if inputs.verified_key else None,
            generated_at=moment, application_version=__version__,
        )
        rx.add_summary_sheet(output_path, summary)

        from omr_scanner.reporting import statistics_sheets

        if combined:
            _add_combined_set_sheets(database, output_path, roster, decisions, inputs, set_by_roll)
        else:
            if inputs.verified_key is not None:
                rx.add_answer_key_sheet(
                    output_path, set_code=set_code, key=inputs.verified_key.key,
                    key_id=inputs.verified_key.key_id,
                )
            statistics_sheets.add_statistics_sheets(
                output_path,
                _statistics_data(database, roster, decisions, inputs, set_code, maximum),
            )

        log_entries = _processing_log_entries(
            set_code=set_code, association=association, summary=summary,
            policy_revision=inputs.policy.revision,
            answer_key_revision=inputs.verified_key.revision if inputs.verified_key else 0,
            warnings=warnings, computed_by=computed_by,
        )
        rx.add_processing_log_sheet(output_path, log_entries)

        layout_warnings = rx.apply_layout(
            output_path, [roster.sheet, rx.MERITWISE_SHEET_NAME], layout,
            primary_header_row=roster.header_row_number,
        )
        warnings.extend(layout_warnings)

        output_hash = _hash_file(output_path)
    except Exception as exc:
        return _record_failure(database, set_code, "xlsx", exc, moment)

    report_id = _record_success(
        database, set_code=set_code, report_type="xlsx", association=association,
        policy_revision=inputs.policy.revision,
        answer_key_revision=inputs.verified_key.revision if inputs.verified_key else 0,
        layout=layout, summary=summary, output_path=output_path,
        output_hash=output_hash, warnings=warnings, moment=moment, computed_by=computed_by,
        scope=scope, final=final,
    )
    if acknowledged:
        scan_lifecycle.record_incomplete_export(
            database,
            batch_id=batch_id,
            set_code=set_code,
            reviewer=computed_by,
            outstanding=outstanding + deferred,
            detail=(
                f"Final export of set {set_code} (report {report_id}, "
                f"{output_path.name}) produced with {incomplete}; acknowledged as "
                "incomplete results."
            ),
        )
    _LOGGER.info(
        "Report generated: set=%s type=xlsx status=success candidates=%d",
        set_code, len(roster.rows),
    )
    return GenerationOutcome(
        report_id=report_id, set_code=set_code, report_type="xlsx", status="success",
        output_path=output_path, warnings=tuple(warnings), readiness=readiness,
    )


def generate_for_set(
    database: ProjectDatabase,
    set_id: str,
    batch_id: str,
    template: OmrTemplate,
    *,
    project_name: str,
    output_dir: Path,
    computed_by: str = "",
    final: bool = True,
    should_cancel: Callable[[], bool] | None = None,
    acknowledge_incomplete: bool = False,
    output_label: str | None = None,
) -> GenerationOutcome:
    """Generate one **defined set's** result workbook.

    Args:
        database: The open project database.
        set_id: The set to report on - the persistent key, not its code.
        batch_id: The batch whose scores are being reported on.
        template: The OMR template the batch was read with.
        project_name: Used in the output filename and the Summary sheet.
        output_dir: Where the workbook is written.
        computed_by: Who ran it.
        final: Final export (blocked by readiness issues) or preview.
        should_cancel: Polled before the work begins.
        acknowledge_incomplete: See :func:`generate_xlsx`.
        output_label: See :func:`generate_xlsx`.

    Returns:
        The outcome. A set that cannot be generated returns a ``"blocked"``
        outcome carrying the reason, rather than a workbook built from
        something that does not belong to it.

    This is the entry point an interface should use. It resolves the set's
    own attendance roster and its own result template
    (:func:`resolve_set_sources`) and refuses before writing anything if
    either is missing - which is what makes "one Set = one attendance
    template = one independently generated result workbook" an invariant of
    the code rather than a rule somebody has to remember.
    """
    batch_id = session_population.population_key(database, batch_id)
    from omr_scanner.services import project_sets

    try:
        sources = resolve_set_sources(database, set_id)
    except SetGenerationRefusedError as exc:
        exam_set = project_sets.get_set(database, set_id)
        return GenerationOutcome(
            report_id=0,
            set_code=exam_set.code if exam_set is not None else "",
            report_type="xlsx",
            status="blocked",
            warnings=(exc.user_message,),
        )

    return generate_xlsx(
        database,
        sources.roster_id,
        batch_id,
        template,
        sources.set_code,
        project_name=project_name,
        output_dir=output_dir,
        computed_by=computed_by,
        final=final,
        should_cancel=should_cancel,
        set_id=set_id,
        acknowledge_incomplete=acknowledge_incomplete,
        output_label=output_label,
    )


def _meritwise_order(
    roster: TemplateRoster, decisions: Mapping[str, rx.CandidateReportRow]
) -> tuple[rx.MeritwiseRow, ...]:
    """Decide which Rollwise rows appear on Meritwise, and in what order.

    Absentees and anyone without a decided mark are dropped (§10); everyone
    else is ordered by **descending final score, then ascending Roll No.** -
    the same rule the Meritwise sheet has always used, and the same tie
    handling as the ``RANK.EQ`` formula written into the rank column, so the
    row order and the printed merit never disagree (§12).

    The tie-break decides only *which row is printed first*. Two candidates
    on the same mark still receive the same rank from ``RANK.EQ``, which is
    why the rank is a formula over the marks rather than the row's position.
    """
    eligible: list[tuple[Fraction, str, int]] = []
    for row in roster.rows:
        decision = decisions.get(row.roll)
        if decision is None or decision.is_absent or decision.final_score is None:
            continue
        eligible.append((decision.final_score, row.roll, row.sheet_row_number))
    eligible.sort(key=lambda item: (-item[0], item[1]))
    return tuple(
        rx.MeritwiseRow(source_row_number=source_row, roll=roll)
        for _score, roll, source_row in eligible
    )


def _current_marks_header(roster: TemplateRoster) -> str:
    """Best-effort read of the template's own current marks-column header.

    Falls back to an empty string (never matches, so an override is always
    offered) if the header cell cannot be read for any reason - a defensive
    read, since this only affects whether an already-correct header is left
    alone or rewritten to the exact same text.
    """
    try:
        import openpyxl

        workbook = openpyxl.load_workbook(roster.path, read_only=True, data_only=True)
        try:
            sheet = workbook[roster.sheet]
            value = sheet.cell(
                row=roster.header_row_number, column=roster.mapping.marks + 1
            ).value
            return str(value) if value is not None else ""
        finally:
            workbook.close()
    except Exception:
        # A display nicety only - never worth failing a whole generation.
        return ""


def association_path(association: StoredTemplateAssociation) -> Path:
    """The template file an association points to, as a ``Path``."""
    from pathlib import Path as _Path

    return _Path(association.template_path)


def _median(values: Sequence[Fraction]) -> Fraction | None:
    """Exact median of a list of exact marks - never a float approximation."""
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _processing_log_entries(
    *,
    set_code: str,
    association: StoredTemplateAssociation,
    summary: rx.SummaryData,
    policy_revision: int,
    answer_key_revision: int,
    warnings: Sequence[str],
    computed_by: str,
) -> list[rx.ProcessingLogEntry]:
    """Build the Processing Log's rows: counts and hashes, never a name."""
    entries = [
        rx.ProcessingLogEntry("Operation", "Generate result report"),
        rx.ProcessingLogEntry("Set", set_code),
        rx.ProcessingLogEntry("Timestamp", summary.generated_at.isoformat()),
        rx.ProcessingLogEntry("Source template hash (SHA-256)", association.template_sha256),
        rx.ProcessingLogEntry("Scoring policy revision", str(policy_revision)),
        rx.ProcessingLogEntry("Answer-key revision", str(answer_key_revision or "N/A")),
        rx.ProcessingLogEntry("Candidate count", str(summary.registered)),
        rx.ProcessingLogEntry("Present", str(summary.present)),
        rx.ProcessingLogEntry("Absent", str(summary.absent)),
        rx.ProcessingLogEntry("Scored", str(summary.scored)),
        rx.ProcessingLogEntry("Unresolved", str(summary.unresolved)),
        rx.ProcessingLogEntry("Application version", summary.application_version),
        rx.ProcessingLogEntry("Generated by", computed_by or "N/A"),
        rx.ProcessingLogEntry("Warning count", str(len(warnings))),
    ]
    entries.extend(rx.ProcessingLogEntry("Warning", text) for text in warnings)
    return entries


def _record_success(
    database: ProjectDatabase,
    *,
    set_code: str,
    report_type: str,
    association: StoredTemplateAssociation,
    policy_revision: int,
    answer_key_revision: int,
    layout: rx.LayoutSettings,
    summary: rx.SummaryData,
    output_path: Path,
    output_hash: str,
    warnings: Sequence[str],
    moment: datetime,
    computed_by: str,
    scope: SessionScope | None = None,
    final: bool = False,
) -> int:
    import json

    with database.session() as session:
        row = GeneratedReport(
            set_code=set_code, report_type=report_type,
            template_path=association.template_path,
            template_sha256=association.template_sha256,
            answer_key_revision=answer_key_revision, policy_revision=policy_revision,
            layout_config_snapshot_json=layout.to_json(),
            candidate_count=summary.registered, present_count=summary.present,
            absent_count=summary.absent, scored_count=summary.scored,
            unresolved_count=summary.unresolved,
            warnings_json=json.dumps(list(warnings), ensure_ascii=False),
            output_path=str(output_path), output_sha256=output_hash,
            status="success", generated_at=moment, generated_by=computed_by.strip(),
            application_version=__version__,
        )
        _stamp_scope(database, row, scope, final=final)
        session.add(row)
        session.flush()
        return row.report_id


def _stamp_scope(
    database: ProjectDatabase, row: GeneratedReport, scope: SessionScope | None, *, final: bool
) -> None:
    """Record an output's session, finality and the close it came from (migration 15)."""
    from omr_scanner.services import scan_sessions

    if scope is None or not scan_sessions.has_scope_schema(database):
        return
    row.scan_session_id = scope.scan_session_id
    row.is_final = bool(final and scope.scan_session_id is not None and not scope.is_open)
    row.session_closed_at = scope.closed_at if row.is_final else None


def _record_failure(
    database: ProjectDatabase,
    set_code: str,
    report_type: str,
    exc: Exception,
    moment: datetime,
) -> GenerationOutcome:
    """Write a failed :class:`GeneratedReport` row and return the outcome.

    The failure is recorded either way (§33: a set's failure must be
    diagnosable), but the *message* returned to the caller is the
    ``user_message`` an :class:`~omr_scanner.errors.OMRScannerError` carries
    when there is one - never a bare Python exception string reaching an
    operator's screen.
    """
    message = getattr(exc, "user_message", "") or str(exc)
    with database.session() as session:
        row = GeneratedReport(
            set_code=set_code, report_type=report_type, status="failed",
            error_message=message, generated_at=moment,
            application_version=__version__,
        )
        session.add(row)
        session.flush()
        report_id = row.report_id
    _LOGGER.warning(
        "Report generation failed: set=%s type=%s error_type=%s",
        set_code, report_type, type(exc).__name__,
    )
    return GenerationOutcome(
        report_id=report_id, set_code=set_code, report_type=report_type,
        status="failed", warnings=(message,),
    )


# ----------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------
def generate_pdf(
    database: ProjectDatabase,
    roster_id: int,
    batch_id: str,
    template: OmrTemplate,
    set_code: str,
    *,
    project_name: str,
    output_dir: Path,
    sheet_name: str,
    report_label: str,
    pdf_exporter: PdfExporter,
    computed_by: str = "",
    final: bool = True,
    acknowledge_incomplete: bool = False,
) -> GenerationOutcome:
    """Generate a fresh XLSX, then export one of its sheets to PDF.

    The single-sheet form of :func:`generate_pdfs`; see there.
    """
    return generate_pdfs(
        database, roster_id, batch_id, template, set_code,
        project_name=project_name, output_dir=output_dir,
        sheets=((report_label, sheet_name),), pdf_exporter=pdf_exporter,
        computed_by=computed_by, final=final,
        acknowledge_incomplete=acknowledge_incomplete,
    )[0]


def generate_pdfs(
    database: ProjectDatabase,
    roster_id: int,
    batch_id: str,
    template: OmrTemplate,
    set_code: str,
    *,
    project_name: str,
    output_dir: Path,
    sheets: Sequence[tuple[str, str]],
    pdf_exporter: PdfExporter,
    computed_by: str = "",
    final: bool = True,
    acknowledge_incomplete: bool = False,
) -> tuple[GenerationOutcome, ...]:
    """Generate one fresh XLSX, then export each requested sheet to its own PDF.

    Args:
        database: The open project database.
        roster_id: The active candidate roster.
        batch_id: The batch whose scores are being reported on.
        template: The template the batch was read with.
        set_code: The set to generate a report for.
        project_name: The open project's display name.
        output_dir: Where both the workbook and the PDFs are written.
        sheets: ``(report_label, sheet_name)`` pairs - the label names the
            PDF ("Rollwise", "Meritwise"); the sheet is the one of the
            *freshly generated* workbook to export.
        pdf_exporter: Injected so this is testable without a real PDF engine
            (§44) - see :func:`omr_scanner.reporting.pdf.detect_exporter`.
        computed_by: Who ran the generation, if known.
        final: Forwarded to the XLSX generation this performs first - see
            :func:`generate_xlsx`.
        acknowledge_incomplete: Likewise forwarded.

    Returns:
        One outcome per requested sheet, in order.

    The engine is checked **before** anything is written: without one, each
    PDF is recorded as failed with the reason and no workbook is produced, so
    a machine without LibreOffice does not accumulate stray ``.xlsx`` files
    every time *Generate PDF* is pressed.

    PDF export always regenerates the XLSX first (§23: never patch an old
    file) - once for all requested sheets, so the PDFs of one run come from
    the same workbook - then converts a temporary single-sheet copy of it, so
    a multi-sheet workbook never leaks Meritwise data into a Rollwise PDF or
    vice versa.
    """
    batch_id = session_population.population_key(database, batch_id)
    import tempfile
    from pathlib import Path as _Path

    moment = _now()
    if not pdf_exporter.is_available():
        return tuple(
            _record_failure(
                database, set_code, f"pdf_{label.lower()}",
                _pdf_unavailable_error(pdf_exporter), moment,
            )
            for label, _sheet in sheets
        )

    xlsx_outcome = generate_xlsx(
        database, roster_id, batch_id, template, set_code,
        project_name=project_name, output_dir=output_dir, computed_by=computed_by,
        final=final, acknowledge_incomplete=acknowledge_incomplete, moment=moment,
    )
    if not xlsx_outcome.ok:
        return tuple(
            GenerationOutcome(
                report_id=xlsx_outcome.report_id, set_code=set_code,
                report_type=f"pdf_{label.lower()}", status=xlsx_outcome.status,
                warnings=xlsx_outcome.warnings, readiness=xlsx_outcome.readiness,
            )
            for label, _sheet in sheets
        )

    assert xlsx_outcome.output_path is not None
    scope = session_scope(database, batch_id)
    association = get_template_association(database, set_code)
    outcomes = []
    for report_label, sheet_name in sheets:
        report_type = f"pdf_{report_label.lower()}"
        try:
            with tempfile.TemporaryDirectory(prefix="omrflow_pdf_src_") as scratch:
                single_sheet = _Path(scratch) / "sheet.xlsx"
                _extract_single_sheet(xlsx_outcome.output_path, sheet_name, single_sheet)
                label = f"{report_label}_Provisional" if scope.provisional else report_label
                stem = timestamped_stem(
                    default_output_stem(project_name, set_code, label), moment
                )
                output_pdf = unique_output_path(output_dir, stem, ".pdf")
                pdf_exporter.export(single_sheet, output_pdf)
            output_hash = _hash_file(output_pdf)
        except Exception as exc:
            outcomes.append(_record_failure(database, set_code, report_type, exc, moment))
            continue

        with database.session() as session:
            row = GeneratedReport(
                set_code=set_code, report_type=report_type,
                template_path=association.template_path if association else "",
                template_sha256=association.template_sha256 if association else "",
                output_path=str(output_pdf), output_sha256=output_hash,
                status="success", generated_at=moment, generated_by=computed_by.strip(),
                application_version=__version__,
            )
            _stamp_scope(database, row, scope, final=final)
            session.add(row)
            session.flush()
            report_id = row.report_id

        outcomes.append(
            GenerationOutcome(
                report_id=report_id, set_code=set_code, report_type=report_type,
                status="success", output_path=output_pdf,
                readiness=xlsx_outcome.readiness,
            )
        )
    return tuple(outcomes)


def _pdf_unavailable_error(exporter: PdfExporter) -> OMRScannerError:
    from omr_scanner.reporting.pdf import PdfExportError

    return PdfExportError(
        f"PDF exporter {exporter.name!r} is not available",
        user_message=(
            "PDF export requires LibreOffice, which was not found on this "
            "computer. Install it (for example: winget install --id "
            "TheDocumentFoundation.LibreOffice) and restart OMRFlow. Nothing "
            "was generated."
        ),
    )


def _extract_single_sheet(source: Path, sheet_name: str, destination: Path) -> None:
    """Copy ``source`` and delete every sheet except ``sheet_name``.

    Guarantees a Rollwise PDF cannot contain Meritwise rows or vice versa -
    the PDF converter renders whatever sheets a workbook has, so this is
    where "export only this sheet" is actually enforced.
    """
    import shutil

    import openpyxl

    shutil.copyfile(source, destination)
    workbook = openpyxl.load_workbook(destination)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ReportStoreError(
                f"Sheet {sheet_name!r} not found for PDF export",
                user_message=f"'{sheet_name}' could not be found in the generated report.",
            )
        for name in list(workbook.sheetnames):
            if name != sheet_name:
                del workbook[name]
        workbook.save(destination)
    finally:
        workbook.close()
