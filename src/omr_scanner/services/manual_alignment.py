"""Re-read a sheet whose registration markers an operator placed or approved.

Purpose:
    A folded or torn sheet often hides or distorts one corner marker, and the
    engine refuses to guess (``REGISTRATION_FAILED``). A person looking at the
    original scan can see where the four markers are - or where the fourth one
    must be - so this module lets the Resolve stage hand those positions to the
    engine and store what it reads.

Two ways to get the points:
    * The operator clicks all four markers and says which edge of the scan is
      the top of the sheet (:func:`canonical_points`).
    * :func:`estimate_markers` detects what it can, corner by corner, and when
      exactly three are found completes the parallelogram for the fourth. The
      operator sees the result and approves (or corrects) it before anything
      is read.

What approval does (the operator's choice, recorded here):
    The sheet is re-read with the approved points and its answers count
    normally, but the result carries ``MANUAL_MARKERS`` - so Resolve keeps an
    alignment-warning item on it - and the audit ledger records who approved
    it and whether a point was estimated. The superseded result is archived
    first (:func:`~omr_scanner.services.batch_store.mark_for_reprocessing`),
    as for every other re-read.

The GUI calls only this module; nothing here is a Qt type, and the GUI never
imports the imaging layer (``docs/ARCHITECTURE.md``).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from omr_scanner.errors import OMRScannerError
from omr_scanner.services.alignment_service import alignment_config_from_template
from omr_scanner.services.marker_detection_service import (
    MarkerSearchConfig,
    detect_registration_markers,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence

    from omr_scanner.domain.template import OmrTemplate
    from omr_scanner.services import ProjectDatabase
    from omr_scanner.services.recognition_models import ScanResult

_LOGGER = logging.getLogger(__name__)

IMAGE_CORNERS: tuple[str, ...] = ("top_left", "top_right", "bottom_right", "bottom_left")
"""Corners of the *scan image*, clockwise - the order points are reported in."""


class ManualAlignmentError(OMRScannerError):
    """The placed markers could not be used; ``user_message`` says why."""


class TopSide(StrEnum):
    """Which edge of the scan image the top of the sheet is at."""

    UP = "up"
    RIGHT = "right"
    DOWN = "down"
    LEFT = "left"

    @property
    def quarter_turns(self) -> int:
        """Clockwise quarter turns the sheet lies at, relative to upright.

        A sheet whose top is at the image's right edge was turned 90 degrees
        clockwise, so its top-left marker sits at the image's top-right corner
        - index 1 in :data:`IMAGE_CORNERS`.
        """
        return {TopSide.UP: 0, TopSide.RIGHT: 1, TopSide.DOWN: 2, TopSide.LEFT: 3}[self]

    @property
    def label(self) -> str:
        """Operator-facing wording."""
        return {
            TopSide.UP: "Top of sheet is up",
            TopSide.RIGHT: "Top of sheet is on the right",
            TopSide.DOWN: "Top of sheet is down (upside down)",
            TopSide.LEFT: "Top of sheet is on the left",
        }[self]


@dataclass(frozen=True, slots=True)
class MarkerEstimate:
    """What automatic detection found on the original scan.

    Attributes:
        points: Marker centres in source pixels, keyed by image corner
            (:data:`IMAGE_CORNERS`). Missing corners are absent.
        detected: The corners that were actually detected.
        estimated: The corner that was computed from the other three, or ``""``.
        top_side: The top side under which the page reads cleanly, or ``None``
            when no side did (or the four points were not all available).
    """

    points: dict[str, tuple[float, float]]
    detected: tuple[str, ...]
    estimated: str = ""
    top_side: TopSide | None = None

    @property
    def complete(self) -> bool:
        """Whether all four corners have a point."""
        return all(corner in self.points for corner in IMAGE_CORNERS)

    def message(self) -> str:
        """One sentence for the operator."""
        side = (
            f" The page reads cleanly with: {self.top_side.label.lower()}."
            if self.top_side is not None
            else " Choose which edge is the top of the sheet."
        )
        if self.estimated:
            return (
                f"Three markers were found; the {self.estimated.replace('_', ' ')} "
                "marker was estimated from them. Check it on the scan before approving."
                + side
            )
        if self.complete:
            return (
                "All four markers were found. Check them on the scan before approving."
                + side
            )
        found = len(self.detected)
        if found == 0:
            return (
                "No alignment markers could be found on this scan. If the sheet has "
                "them, click all four; if it was printed without them, reject it "
                "for a rescan."
            )
        return (
            f"Only {found} marker{'s' if found != 1 else ''} could be found, so the "
            "rest cannot be estimated. Click the missing markers on the scan."
        )


def order_by_image_corner(
    points: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], ...]:
    """Sort four clicked points into :data:`IMAGE_CORNERS` order.

    By angle around their centroid, so the operator may click them in any
    order. With ``y`` pointing down, the top-left point has the smallest angle
    from ``-pi`` and the rest follow clockwise.

    Raises:
        ManualAlignmentError: Not exactly four points, or two coincide.
    """
    if len(points) != 4:
        raise ManualAlignmentError(
            f"expected 4 points, got {len(points)}",
            user_message="Place all four markers before re-reading the sheet.",
        )
    cx = sum(p[0] for p in points) / 4.0
    cy = sum(p[1] for p in points) / 4.0
    ordered = tuple(sorted(points, key=lambda p: math.atan2(p[1] - cy, p[0] - cx)))
    if len({(round(x), round(y)) for x, y in ordered}) != 4:
        raise ManualAlignmentError(
            "two points coincide",
            user_message="Two of the markers are on the same spot. Place four distinct markers.",
        )
    return ordered


def canonical_points(
    points: Sequence[tuple[float, float]], top_side: TopSide
) -> tuple[float, ...]:
    """The engine's ``manual_markers``: eight numbers in canonical corner order.

    ``points`` are four marker centres in source pixels, in any order; the
    sheet's top-left marker is whichever image corner ``top_side`` implies.
    """
    by_corner = order_by_image_corner(points)
    turns = top_side.quarter_turns
    flat: list[float] = []
    for index in range(4):
        x, y = by_corner[(index + turns) % 4]
        flat.extend((float(x), float(y)))
    return tuple(flat)


def estimate_markers(path: Path, template: OmrTemplate) -> MarkerEstimate:
    """Detect each corner marker independently, and complete a missing fourth.

    Each corner is searched on its own (unlike registration, which needs all
    four at once), so a folded corner costs only that corner. With exactly
    three found, the fourth is placed where it completes the parallelogram:
    ``missing = neighbour_a + neighbour_b - opposite``. That is exact for an
    affine scan and a good starting point for a perspective one; the operator
    confirms it either way.

    Raises:
        ImageValidationError: The file could not be decoded.
    """
    detection = alignment_config_from_template(template).marker_detection
    outcome = detect_registration_markers(
        path,
        config=MarkerSearchConfig(
            expected_marker_width=detection.expected_marker_width,
            expected_marker_height=detection.expected_marker_height,
            corner_search_fraction=max(
                detection.corner_search_width, detection.corner_search_height
            ),
            min_candidate_score=detection.min_candidate_score,
        ),
    )
    points = {
        corner: (marker.x, marker.y)
        for corner, marker in outcome.markers.items()
        if marker.found and corner in IMAGE_CORNERS
    }
    detected = tuple(corner for corner in IMAGE_CORNERS if corner in points)
    estimated = ""
    if len(detected) == 3:
        missing = next(i for i, corner in enumerate(IMAGE_CORNERS) if corner not in points)
        a = points[IMAGE_CORNERS[(missing + 1) % 4]]
        b = points[IMAGE_CORNERS[(missing + 3) % 4]]
        opposite = points[IMAGE_CORNERS[(missing + 2) % 4]]
        points[IMAGE_CORNERS[missing]] = (a[0] + b[0] - opposite[0], a[1] + b[1] - opposite[1])
        estimated = IMAGE_CORNERS[missing]
    elif len(detected) != 4:
        return MarkerEstimate(points=points, detected=detected)
    return MarkerEstimate(
        points=points,
        detected=detected,
        estimated=estimated,
        top_side=suggest_top_side(path, template, [points[c] for c in IMAGE_CORNERS]),
    )


def suggest_top_side(
    path: Path, template: OmrTemplate, points: Sequence[tuple[float, float]]
) -> TopSide | None:
    """The top side under which the sheet registers and its printing checks out.

    Each side is tried in turn; the right one is the side under which the
    page-geometry check finds the template's own printing where it belongs
    (on the scanned sheets this was written against, only one side ever
    does). ``None`` when no side passes - the operator then chooses.
    """
    from omr_scanner.domain.scan_quality import ScanQualityStatus
    from omr_scanner.services.recognition_models import RegistrationStatus
    from omr_scanner.services.recognition_service import recognise_scan
    from omr_scanner.services.recognition_settings import RecognitionOptions

    base = RecognitionOptions(
        with_preview=False, keep_bubble_measurements=False, keep_quality_metrics=False
    )
    for side in TopSide:
        try:
            flat = canonical_points(points, side)
        except ManualAlignmentError:
            return None
        result = recognise_scan(
            path, template, options=base.with_manual_markers(flat, side.quarter_turns)
        )
        if result.registration is RegistrationStatus.FAILED:
            continue
        quality = result.scan_quality
        if quality is not None and quality.status is ScanQualityStatus.PASS:
            return side
    return None


def stored_manual_markers(database: ProjectDatabase, scan_id: int) -> tuple[float, ...]:
    """The operator-placed markers a scan's current result was read with, or ``()``."""
    from omr_scanner.services import batch_store

    payload = batch_store.result_payload(database, scan_id)
    if not payload:
        return ()
    values = payload.get("manual_markers") or ()
    return tuple(float(item or 0.0) for item in values) if len(values) == 8 else ()


def manual_markers_by_path(database: ProjectDatabase) -> dict[str, tuple[float, ...]]:
    """Every sheet's operator-placed markers, by source path (``str(path)``).

    For a run that reads sheets again (Reprocess All, a rescan of the same
    file): a sheet aligned by hand is read with its markers rather than
    failing registration a second time. When a file was aligned in more than
    one batch, its newest record wins. The SQL keeps only results that carry
    markers, so a cohort of thousands costs one quick scan, not a decode each.
    """
    from sqlalchemy import select

    from omr_scanner.database.models import BatchScan

    with database.session() as session:
        rows = session.execute(
            select(BatchScan.source_path, BatchScan.result_json)
            .where(BatchScan.result_json.like('%"manual_markers":[%'))
            .where(BatchScan.result_json.not_like('%"manual_markers":[]%'))
            .order_by(BatchScan.scan_id)
        ).all()
    found: dict[str, tuple[float, ...]] = {}
    for source_path, payload in rows:
        try:
            values = json.loads(payload).get("manual_markers") or ()
        except (ValueError, AttributeError):
            continue
        if len(values) == 8:
            found[str(Path(source_path))] = tuple(float(item or 0.0) for item in values)
    return found


def reread_with_markers(
    database: ProjectDatabase,
    *,
    scan_id: int,
    template: OmrTemplate,
    points: Sequence[tuple[float, float]],
    top_side: TopSide,
    reviewer: str,
    estimated_corner: str = "",
) -> ScanResult:
    """Re-read one sheet aligned to ``points`` and store the result.

    Args:
        database: The open project database.
        scan_id: The sheet.
        template: The template its batch was read with.
        points: Four marker centres in source pixels, any order.
        top_side: Which edge of the scan the sheet's top is at.
        reviewer: Who approved the points; recorded in the audit ledger.
        estimated_corner: The image corner whose point was estimated rather
            than seen, or ``""``.

    Returns:
        The new result.

    Raises:
        ManualAlignmentError: The points do not describe a page, or the sheet
            still could not be read; nothing is stored.
        omr_scanner.services.review_store.ReviewError: No reviewer.
    """
    from omr_scanner.services import (
        batch_store,
        review_store,
        scan_lifecycle,
        scan_recovery,
    )
    from omr_scanner.services.batch_processor import ProcessedScan
    from omr_scanner.services.recognition_models import RegistrationStatus
    from omr_scanner.services.recognition_service import recognise_scan
    from omr_scanner.services.recognition_settings import RecognitionOptions

    name = review_store.validate_reviewer(reviewer)
    row = batch_store.scan_row_facts(database, scan_id)
    if row is None:
        raise ManualAlignmentError(
            f"scan {scan_id} not found", user_message="This sheet is no longer in the project."
        )
    flat = canonical_points(points, top_side)
    options = RecognitionOptions(with_preview=False).with_manual_markers(
        flat, top_side.quarter_turns
    )
    result = recognise_scan(Path(row.source_path), template, options=options)
    if result.registration is RegistrationStatus.FAILED:
        raise ManualAlignmentError(
            "manual registration failed",
            user_message=(
                "The sheet could not be read with these markers: "
                f"{result.registration_message or 'they do not outline a page'}"
            ),
        )

    reason = (
        "Operator-approved markers (one estimated)"
        if estimated_corner
        else "Operator-placed markers"
    )
    batch_store.mark_for_reprocessing(
        database, row.batch_id, [scan_id], reason=reason, requested_by=name
    )
    batch_store.record_results(
        database,
        row.batch_id,
        [
            ProcessedScan(
                result=result,
                output_name=row.output_name,
                output_path=Path(row.output_path) if row.output_path else None,
                copied=row.copied,
            )
        ],
        template=template,
    )
    scan_recovery.complete_batch_review_state(database, row.batch_id)
    detail = f"Top of sheet: {top_side.value}. " + (
        f"The {estimated_corner.replace('_', ' ')} marker was estimated from the other three."
        if estimated_corner
        else "All four markers were placed or confirmed by the operator."
    )
    scan_lifecycle.record_manual_alignment(
        database,
        scan_id,
        batch_id=row.batch_id,
        reviewer=name,
        points=json.dumps([round(value, 1) for value in flat]),
        detail=detail,
    )
    _LOGGER.info(
        "Scan %d re-read with operator-placed markers (estimated: %s)",
        scan_id,
        estimated_corner or "none",
    )
    return result


__all__ = [
    "IMAGE_CORNERS",
    "ManualAlignmentError",
    "MarkerEstimate",
    "TopSide",
    "canonical_points",
    "estimate_markers",
    "manual_markers_by_path",
    "order_by_image_corner",
    "reread_with_markers",
    "stored_manual_markers",
    "suggest_top_side",
]
