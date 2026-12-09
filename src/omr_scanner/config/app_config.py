"""The per-user application configuration document.

Purpose:
    Define, load and save ``omrflow.config.json`` - the small set of settings
    that follow the *user*, not the examination: log verbosity, the list of
    recently opened projects and the folder new projects default to.

Responsibilities:
    * Validate the document with Pydantic so a hand-edited file fails loudly.
    * Survive a damaged configuration file: a broken preferences file must never
      stop the application from starting.

What does NOT belong here:
    * Project or template settings (see :mod:`omr_scanner.config`).
    * Recognition thresholds. Those are tuned per sheet design and therefore
      live in the template.

Invariants:
    * ``config_version`` is bumped whenever a field is renamed or removed, and
      the migration is documented in ``docs/DEVELOPMENT_GUIDE.md``.
    * :class:`AppConfig` is immutable; "changing" a setting produces a new
      instance, which keeps configuration out of the global mutable state the
      project forbids.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from omr_scanner.config.evidence import EvidenceSettings
from omr_scanner.config.paths import app_config_file
from omr_scanner.config.processing import ProcessingSettings
from omr_scanner.errors import ConfigurationError
from omr_scanner.utils.json_io import read_json, write_json_atomic

logger = logging.getLogger(__name__)

CONFIG_VERSION = 1
"""Current application-configuration format version."""

DEFAULT_MAX_RECENT_PROJECTS = 10

MIN_RIBBON_DENSITY = 0
MAX_RIBBON_DENSITY = 4
DEFAULT_RIBBON_DENSITY = 1
"""The stored range of the workflow ribbon's density preference.

Written here rather than imported from
:class:`omr_scanner.gui.theme.Density`, because this package must not depend
on the user interface - a stored preference has to validate in a process with
no Qt in it at all. The two therefore have to agree, and
``tests/unit/test_theme_tokens.py`` asserts that they do rather than leaving
it to a comment: a design system that added a sixth density level without
widening this range would silently refuse to save it.
"""

MIN_UI_ZOOM_PERCENT = 80
MAX_UI_ZOOM_PERCENT = 200
DEFAULT_UI_ZOOM_PERCENT = 100
UI_ZOOM_STEP_PERCENT = 10
"""The interface zoom's range and step, in percent of the canonical design.

Here rather than in the user interface for the same reason as the ribbon
density range above: the stored preference has to validate in a process with
no Qt in it. The floor stops short of the size at which the smallest secondary
text stops being legible; the ceiling is where a 1366x768 display still has a
usable workspace below the chrome row. A stored value outside the range is
clamped when it is read, never rejected - see
:meth:`AppConfig._clamp_ui_zoom`.
"""

MIN_SPLIT_RATIO = 0.3
MAX_SPLIT_RATIO = 0.8
"""The share of the Attendance work area the exception table may be given.

A stored ratio outside this range is clamped when it is applied, never
rejected when the file is read: a preference file that failed validation would
reset every *other* preference with it."""

LogLevelName = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED = re.compile(r"^\+?[0-9 ()\-]+$")
MIN_PHONE_DIGITS = 6


def reviewer_problems(name: str, email: str, phone: str) -> list[str]:
    """What is missing or malformed in a reviewer's details, in field order.

    Empty when all three are acceptable. The checks are deliberately loose -
    an email needs one ``@`` and a dot after it, a phone number at least six
    digits with only ``+``, spaces, brackets and dashes beside them - because
    the point is to be able to reach the person, not to validate a format.
    """
    problems: list[str] = []
    if not name.strip():
        problems.append("Enter your name.")
    if not _EMAIL_PATTERN.match(email.strip()):
        problems.append("Enter a valid email address, e.g. name@example.com.")
    cleaned = phone.strip()
    digits = sum(char.isdigit() for char in cleaned)
    if not cleaned or not _PHONE_ALLOWED.match(cleaned) or digits < MIN_PHONE_DIGITS:
        problems.append(
            f"Enter a phone number with at least {MIN_PHONE_DIGITS} digits, e.g. +880 1712 345678."
        )
    return problems


class AppConfig(BaseModel):
    """User-level application preferences.

    Attributes:
        config_version: Format version of the stored document.
        log_level: Threshold applied to the root logger at startup.
        recent_projects: Most recently opened project directories, newest first.
        default_projects_root: Folder the "New project" dialog starts in.
        max_recent_projects: Upper bound on ``recent_projects``.
        processing: How many CPU workers batch recognition may use. A machine
            property rather than an examination property, which is why it
            belongs to the per-user document and not to a project or a template.
        reviewer_name: Who is sitting at this machine, recorded against every
            conflict resolution they make (Phase 6). Remembered here rather
            than asked for on every correction, because a reviewer works
            through hundreds of them in a sitting.

            Deliberately a name and not an account: Phase 6 requires
            *attribution*, not authentication, and the field is shaped so that
            a real identity system could later supply it without changing
            anything that reads it. An empty value is normal - it simply means
            nobody has said who they are yet, and
            :func:`~omr_scanner.services.review_store.validate_reviewer`
            refuses corrections until somebody does.
        reviewer_email: The reviewer's email address, so the development team
            can reach whoever made a decision. Asked for with the name at
            start-up (*File > Set Reviewer...*), never written into the audit
            ledger - which records the name - but carried in the operator
            report and the evidence package. Empty in a file written before
            this field existed.
        reviewer_phone: The reviewer's phone number; as :attr:`reviewer_email`.
        resolve_auto_advance: Whether the Resolve stage moves to the next
            unresolved conflict as soon as the current one is decided. A
            working habit rather than an examination rule - some reviewers want
            to look at what they just did before moving on - so it follows the
            person, like :attr:`reviewer_name`, and no project file gains a
            field. A project written before this existed opens unchanged and
            gets the default.
        ribbon_density: How much room the workflow ribbon's steps take, 0
            (tightest) to 4 (roomiest). A display preference and nothing more:
            it changes padding, not which stages exist or what they do, so it
            belongs to the person sitting at this machine rather than to any
            examination. Stored here rather than in a project for exactly that
            reason - no project file gains a field, and every project opened
            in a previous build still loads unchanged.
        attendance_split_ratio: The share of the Attendance stage's work area
            the exception table takes, beside the detail pane. ``None`` until
            the operator first moves the divider. A layout preference, kept
            with the person like :attr:`ribbon_density`, not with a project.
        ui_zoom_percent: How large the whole interface is drawn - text,
            controls, icons, chrome, spacing - as a percentage of the
            canonical design, :data:`MIN_UI_ZOOM_PERCENT` to
            :data:`MAX_UI_ZOOM_PERCENT`. An accessibility and display
            preference that follows the person at this machine, so it lives
            here and in no project, template or result file. Independent of
            every sheet and image zoom in the stages, which are views of a
            document rather than of the interface. A file written before this
            field existed loads at 100%, which is why adding it needed no
            :data:`CONFIG_VERSION` bump.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    config_version: int = CONFIG_VERSION
    log_level: LogLevelName = "INFO"
    recent_projects: tuple[Path, ...] = ()
    default_projects_root: Path | None = None
    max_recent_projects: int = Field(default=DEFAULT_MAX_RECENT_PROJECTS, ge=1, le=50)
    processing: ProcessingSettings = ProcessingSettings()
    reviewer_name: str = ""
    reviewer_email: str = ""
    reviewer_phone: str = ""
    resolve_auto_advance: bool = True
    ribbon_density: int = Field(
        default=DEFAULT_RIBBON_DENSITY, ge=MIN_RIBBON_DENSITY, le=MAX_RIBBON_DENSITY
    )
    attendance_split_ratio: float | None = None
    ui_zoom_percent: int = DEFAULT_UI_ZOOM_PERCENT
    evidence: EvidenceSettings = EvidenceSettings()
    """Exam-day evidence collection. A file written before this
    field existed loads with collection off, so no :data:`CONFIG_VERSION` bump."""

    @field_validator("ui_zoom_percent", mode="after")
    @classmethod
    def _clamp_ui_zoom(cls, value: int) -> int:
        """Bring a stored zoom inside the supported range.

        Clamped rather than rejected, unlike :attr:`ribbon_density`'s bounds:
        a value of 250 typed into the file by hand should give the largest
        interface, not discard the recent-project list and every other
        preference along with it, which is what a validation error does.
        """
        return max(MIN_UI_ZOOM_PERCENT, min(MAX_UI_ZOOM_PERCENT, value))

    def log_level_value(self) -> int:
        """Return :attr:`log_level` as a :mod:`logging` numeric level."""
        return logging.getLevelNamesMapping()[self.log_level]

    def with_recent_project(self, project_dir: Path) -> AppConfig:
        """Return a copy with ``project_dir`` promoted to the head of the list.

        Existing entries for the same directory are removed first, so the list
        holds no duplicates and the most recent project is always index 0.

        Args:
            project_dir: Directory of a project that was just created or opened.

        Returns:
            A new :class:`AppConfig`; the receiver is unchanged.
        """
        resolved = project_dir.resolve()
        remaining = [path for path in self.recent_projects if path != resolved]
        trimmed = tuple([resolved, *remaining][: self.max_recent_projects])
        return self.model_copy(
            update={"recent_projects": trimmed, "default_projects_root": resolved.parent}
        )

    def without_recent_project(self, project_dir: Path) -> AppConfig:
        """Return a copy with ``project_dir`` removed from the recent list.

        Used when a remembered project has been moved or deleted on disk.
        """
        resolved = project_dir.resolve()
        remaining = tuple(path for path in self.recent_projects if path != resolved)
        return self.model_copy(update={"recent_projects": remaining})

    def with_processing(self, processing: ProcessingSettings) -> AppConfig:
        """Return a copy carrying ``processing``; the receiver is unchanged."""
        return self.model_copy(update={"processing": processing})

    def with_evidence(self, evidence: EvidenceSettings) -> AppConfig:
        """Return a copy carrying ``evidence``; the receiver is unchanged."""
        return self.model_copy(update={"evidence": evidence})

    def with_ribbon_density(self, level: int) -> AppConfig:
        """Return a copy remembering the ribbon density; the receiver is unchanged.

        Args:
            level: The requested level. Clamped rather than rejected - this is
                a display preference arriving from a button press, and a
                preference that raised on the last click of the ``+`` button
                would be a crash in place of a no-op.
        """
        clamped = max(MIN_RIBBON_DENSITY, min(MAX_RIBBON_DENSITY, level))
        return self.model_copy(update={"ribbon_density": clamped})

    def with_ui_zoom_percent(self, percent: int) -> AppConfig:
        """Return a copy remembering the interface zoom; the receiver is unchanged.

        Args:
            percent: The requested zoom. Clamped rather than rejected, for the
                reason :meth:`with_ribbon_density` gives: this arrives from a
                button press, and the last press of ``+`` must be a no-op, not
                an exception.
        """
        clamped = max(MIN_UI_ZOOM_PERCENT, min(MAX_UI_ZOOM_PERCENT, int(percent)))
        return self.model_copy(update={"ui_zoom_percent": clamped})

    def with_attendance_split_ratio(self, ratio: float) -> AppConfig:
        """Return a copy remembering the Attendance divider; clamped, never rejected."""
        clamped = max(MIN_SPLIT_RATIO, min(MAX_SPLIT_RATIO, float(ratio)))
        return self.model_copy(update={"attendance_split_ratio": round(clamped, 4)})

    def with_reviewer_name(self, name: str) -> AppConfig:
        """Return a copy remembering who is reviewing; the receiver is unchanged.

        Whitespace is trimmed, because a name of three spaces would satisfy a
        non-empty check while naming nobody.
        """
        return self.model_copy(update={"reviewer_name": name.strip()})

    def with_reviewer(self, name: str, email: str, phone: str) -> AppConfig:
        """Return a copy remembering the reviewer's name and contact details."""
        return self.model_copy(
            update={
                "reviewer_name": name.strip(),
                "reviewer_email": email.strip(),
                "reviewer_phone": phone.strip(),
            }
        )

    @property
    def reviewer_complete(self) -> bool:
        """Whether name, email and phone are all present and well formed."""
        return not reviewer_problems(
            self.reviewer_name, self.reviewer_email, self.reviewer_phone
        )

    def with_resolve_auto_advance(self, enabled: bool) -> AppConfig:
        """Return a copy remembering the Resolve stage's auto-advance setting."""
        return self.model_copy(update={"resolve_auto_advance": enabled})


def load_app_config(path: Path | None = None, *, strict: bool = False) -> AppConfig:
    """Load the application configuration.

    Args:
        path: Configuration file. Defaults to
            :func:`omr_scanner.config.paths.app_config_file`.
        strict: When ``True``, a missing, unreadable or invalid file raises
            instead of falling back to defaults. Used by tests and by any future
            command line tooling where silence would hide a real problem.

    Returns:
        The stored configuration, or :class:`AppConfig` defaults when the file is
        absent or unusable and ``strict`` is ``False``.

    Raises:
        ConfigurationError: ``strict`` is ``True`` and the file is missing,
            unreadable or invalid.
    """
    config_path = path if path is not None else app_config_file()

    if not config_path.is_file():
        if strict:
            raise ConfigurationError(
                f"Configuration file not found: {config_path}",
                user_message="The OMRFlow settings file could not be found.",
            )
        logger.debug("No configuration file at %s; using defaults", config_path)
        return AppConfig()

    try:
        payload = read_json(config_path)
        return AppConfig.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        if strict:
            raise ConfigurationError(
                f"Invalid configuration file {config_path}: {exc}",
                user_message="The OMRFlow settings file is damaged and could not be read.",
            ) from exc
        # A damaged preferences file is never a reason to refuse to start; the
        # user loses preferences, not data.
        logger.warning("Ignoring damaged configuration file %s (%s)", config_path, exc)
        return AppConfig()


def save_app_config(config: AppConfig, path: Path | None = None) -> Path:
    """Persist the application configuration.

    Args:
        config: Configuration to store.
        path: Destination file. Defaults to
            :func:`omr_scanner.config.paths.app_config_file`.

    Returns:
        The path written.

    Raises:
        ConfigurationError: The file could not be written.
    """
    config_path = path if path is not None else app_config_file()
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(config_path, config.model_dump(mode="json"))
    except OSError as exc:
        raise ConfigurationError(
            f"Could not write configuration file {config_path}: {exc}",
            user_message="OMRFlow could not save your settings.",
        ) from exc
    logger.debug("Configuration saved to %s", config_path)
    return config_path
