"""Preparing a template's reference image: replace it, or straighten it.

The Template Designer draws a template over a *reference image* - a scan of
the sheet. Two lab requests for 0.1.1-alpha.3 change that image during an
edit, without touching the zones already drawn:

* **Change background image.** A different scan of the same sheet replaces the
  current one. When the template's four registration markers are known and the
  new scan's markers are found, the scan is warped so its markers land exactly
  on the template's - every zone then sits over the same printing as before.
  Otherwise it is resized to the template's page size.
* **Straighten (tilt).** The reference scan was fed slightly rotated. The angle
  is measured from the four detected corner markers, or set by hand, and the
  image is rotated about its centre.

Either way the result is written as a **new** PNG - the operator's original
scan is never modified - and the designer points the template at it.

The GUI layer may not import OpenCV or NumPy; this module is where that work
happens for it.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

import cv2
import numpy as np

from omr_scanner.services.alignment_service import load_scan_image, save_image
from omr_scanner.services.marker_detection_service import (
    MarkerSearchConfig,
    detect_registration_markers,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence
    from pathlib import Path

    from numpy.typing import NDArray

_LOGGER = logging.getLogger(__name__)

CORNER_ORDER = ("top_left", "top_right", "bottom_right", "bottom_left")
"""Corner roles, in the order marker targets are given and detections read."""

MAX_STRAIGHTEN_DEGREES = 10.0
"""Largest tilt :func:`measure_tilt` reports; a bigger one is not a feed skew
but a wrong detection, and is refused rather than applied."""

_PAPER = 255


class PreparationMethod(StrEnum):
    """How a replacement reference image was fitted to the template's page."""

    ALIGNED = "aligned"
    """Warped so its four detected markers land on the template's markers."""
    RESIZED = "resized"
    """Scaled to the template's page size; markers were not used."""
    UNCHANGED = "unchanged"
    """Already the template's page size, and no markers to align with."""


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """A reference image written for the designer.

    Attributes:
        path: The new PNG.
        width: Its width in pixels.
        height: Its height in pixels.
        method: How it was fitted (replacement only; ``UNCHANGED`` for a
            rotation, which keeps the size).
        detail: One plain sentence for the operator: what was done and, when
            it fell back, why.
    """

    path: Path
    width: int
    height: int
    method: PreparationMethod
    detail: str


def prepare_replacement(
    source: Path,
    destination: Path,
    *,
    page_size: tuple[int, int],
    marker_targets: Sequence[tuple[float, float]] | None = None,
    config: MarkerSearchConfig | None = None,
) -> PreparedImage:
    """Fit a new scan to an existing template's page and write it.

    Args:
        source: The new scan.
        destination: Where to write the result (PNG). Must not exist.
        page_size: The template's canonical ``(width, height)`` in pixels.
        marker_targets: The template's four marker centres in canonical
            pixels, in :data:`CORNER_ORDER`; ``None`` when the template's
            markers are not placed yet.
        config: Marker search tuning for the new scan.

    Raises:
        ImageValidationError: ``source`` could not be read.
        FileExistsError: ``destination`` exists.
    """
    image = load_scan_image(source, color=True)
    width, height = page_size
    found = _detected_centres(source, config) if marker_targets else None

    if marker_targets is not None and found is not None:
        matrix, _ = cv2.findHomography(
            np.asarray(found, dtype=np.float64).reshape(-1, 1, 2),
            np.asarray(tuple(marker_targets), dtype=np.float64).reshape(-1, 1, 2),
            method=0,
        )
        if matrix is not None and np.all(np.isfinite(matrix)):
            warped = cv2.warpPerspective(
                image,
                matrix,
                (width, height),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=(_PAPER, _PAPER, _PAPER),
            )
            return _write(
                np.asarray(warped, dtype=np.uint8),
                destination,
                PreparationMethod.ALIGNED,
                "Aligned to the template's registration markers; every zone stays "
                "over the same printing.",
            )

    reason = (
        "the template's markers are not placed yet"
        if marker_targets is None
        else "its four corner markers were not all found"
    )
    source_height, source_width = int(image.shape[0]), int(image.shape[1])
    if (source_width, source_height) == (width, height):
        return _write(
            image,
            destination,
            PreparationMethod.UNCHANGED,
            f"Used as it is ({reason}); it is already the template's page size. "
            "Check that the zones still sit over the printing.",
        )
    resized = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    aspect_change = abs((source_width / source_height) / (width / height) - 1.0)
    warning = (
        f" Its proportions differ from the template's by {aspect_change:.0%}, so "
        "it is stretched."
        if aspect_change > 0.02
        else ""
    )
    return _write(
        np.asarray(resized, dtype=np.uint8),
        destination,
        PreparationMethod.RESIZED,
        f"Resized from {source_width}x{source_height} to {width}x{height} ({reason})."
        f"{warning} Check that the zones still sit over the printing.",
    )


def measure_tilt(path: Path, *, config: MarkerSearchConfig | None = None) -> float | None:
    """The rotation, in degrees, that levels ``path``, or ``None`` if unknown.

    Measured from the detected corner markers: the slope of the top and bottom
    edges and of the left and right edges (less 90 degrees), averaged over the
    edges whose two markers were found. Positive means rotate
    counter-clockwise, the convention :func:`rotate_reference` takes.

    ``None`` when fewer than two markers sharing an edge were found, or the
    angle is larger than :data:`MAX_STRAIGHTEN_DEGREES` - a tilt that large is
    a wrong detection, not a skewed feed.
    """
    outcome = detect_registration_markers(path, config=config)
    points = {
        role: (marker.x, marker.y)
        for role in CORNER_ORDER
        if (marker := outcome.markers.get(role)) is not None and marker.found
    }
    angles: list[float] = []
    for start, end in (("top_left", "top_right"), ("bottom_left", "bottom_right")):
        if start in points and end in points:
            (x0, y0), (x1, y1) = points[start], points[end]
            angles.append(math.degrees(math.atan2(y1 - y0, x1 - x0)))
    for start, end in (("top_left", "bottom_left"), ("top_right", "bottom_right")):
        if start in points and end in points:
            (x0, y0), (x1, y1) = points[start], points[end]
            angles.append(-math.degrees(math.atan2(x1 - x0, y1 - y0)))
    if not angles:
        return None
    angle = sum(angles) / len(angles)
    if abs(angle) > MAX_STRAIGHTEN_DEGREES:
        _LOGGER.info("Measured tilt %.2f deg on %s is implausible; ignored", angle, path.name)
        return None
    return angle


def rotate_reference(source: Path, destination: Path, *, degrees: float) -> PreparedImage:
    """Rotate ``source`` about its centre and write it, keeping its size.

    Args:
        source: The current reference image.
        destination: Where to write the result (PNG). Must not exist.
        degrees: Counter-clockwise rotation; :func:`measure_tilt`'s value
            levels the image. Corners uncovered by the rotation are paper
            white.

    Raises:
        ImageValidationError: ``source`` could not be read.
        FileExistsError: ``destination`` exists.
    """
    image = load_scan_image(source, color=True)
    height, width = int(image.shape[0]), int(image.shape[1])
    matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), degrees, 1.0)
    rotated = cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(_PAPER, _PAPER, _PAPER),
    )
    return _write(
        np.asarray(rotated, dtype=np.uint8),
        destination,
        PreparationMethod.UNCHANGED,
        f"Rotated {degrees:+.2f} degrees.",
    )


def _detected_centres(
    path: Path, config: MarkerSearchConfig | None
) -> tuple[tuple[float, float], ...] | None:
    outcome = detect_registration_markers(path, config=config)
    centres: list[tuple[float, float]] = []
    for role in CORNER_ORDER:
        marker = outcome.markers.get(role)
        if marker is None or not marker.found:
            return None
        centres.append((marker.x, marker.y))
    return tuple(centres)


def _write(
    image: NDArray[np.uint8], destination: Path, method: PreparationMethod, detail: str
) -> PreparedImage:
    if destination.exists():
        raise FileExistsError(f"{destination} already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    save_image(image, destination)
    return PreparedImage(
        path=destination,
        width=int(image.shape[1]),
        height=int(image.shape[0]),
        method=method,
        detail=detail,
    )


__all__ = [
    "CORNER_ORDER",
    "MAX_STRAIGHTEN_DEGREES",
    "PreparationMethod",
    "PreparedImage",
    "measure_tilt",
    "prepare_replacement",
    "rotate_reference",
]
