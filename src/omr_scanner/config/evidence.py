"""Exam-day evidence collection settings.

Purpose:
    One switch, kept with the person at this machine, that turns on the
    detailed record an exam computer keeps so the development computer can
    later refine OMRFlow: DEBUG logs, per-sheet recognition images, run
    telemetry and the operator activity log.

What does NOT belong here:
    * Where the evidence is written (``<project>/evidence/``, see
      :mod:`omr_scanner.services.evidence_store`) - that follows the project.
    * Anything that changes what a sheet says. Evidence collection observes;
      recognition, scoring and results are identical with it on or off.

Why application config and not the project file:
    A setting that lives in ``project.json`` would change the project format,
    and a project opened in this build must still open in the previous release.
    The evidence itself lives in the project, so it travels with it.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class DiagnosticImages(StrEnum):
    """Which sheets get the recognition engine's staged images."""

    OFF = "off"
    FLAGGED = "flagged"
    """Failed sheets and every sheet that raised a review conflict - the ones a
    developer will open. The default: a full dump is gigabytes per exam."""
    ALL = "all"
    """Every sheet: three or four full-page PNGs each."""


class EvidenceSettings(BaseModel):
    """What evidence collection records while it is on.

    Attributes:
        enabled: The switch. Off by default; nothing below applies while off.
        diagnostic_images: Which sheets get staged recognition images.
        debug_logging: Application and project logs at DEBUG (per-stage
            recognition timings are logged only at that level).
        telemetry: Throughput, CPU, memory and disk sampled during runs.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    diagnostic_images: DiagnosticImages = DiagnosticImages.FLAGGED
    debug_logging: bool = True
    telemetry: bool = True

    @property
    def writes_diagnostic_images(self) -> bool:
        """Whether runs write staged recognition images at all."""
        return self.enabled and self.diagnostic_images is not DiagnosticImages.OFF

    @property
    def wants_debug_logging(self) -> bool:
        """Whether the log handlers should be at DEBUG."""
        return self.enabled and self.debug_logging

    @property
    def wants_telemetry(self) -> bool:
        """Whether runs should sample telemetry."""
        return self.enabled and self.telemetry


__all__ = ["DiagnosticImages", "EvidenceSettings"]
