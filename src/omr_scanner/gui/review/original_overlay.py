"""What the Original-scan tab draws: markers, orientation mark and template fit.

The original view's scene is the scan's own pixels, so every item here is
given in source pixels, with its source position as both its "detected" and
"expected" point (the view draws markers by comparing the two; here they agree
by construction).

The template's bubbles are projected onto the scan through the four marker
points (:func:`omr_scanner.services.manual_alignment.project_template`): drawn
from the detected markers they show how the engine registered the sheet, and
drawn from markers being moved they are the live preview of an adjustment.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from omr_scanner.services import BubbleView, MarkerView
from omr_scanner.services.manual_alignment import IMAGE_CORNERS

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence

    from omr_scanner.services.manual_alignment import ProjectedTemplate

ORIENTATION_ROLE = "orientation mark"
"""The label drawn beside the template's orientation mark."""


def point_marker(role: str, x: float, y: float) -> MarkerView:
    """One labelled point on the original scan."""
    return MarkerView(
        role=role,
        x=x,
        y=y,
        score=1.0,
        canonical_x=x,
        canonical_y=y,
        expected_x=x,
        expected_y=y,
    )


def projected_overlay(
    projected: ProjectedTemplate, *, estimated_role: str = ""
) -> tuple[tuple[BubbleView, ...], tuple[MarkerView, ...]]:
    """Bubbles and labelled markers for a template projected onto the scan.

    Args:
        projected: The template mapped through four marker points.
        estimated_role: The canonical role whose point was estimated, labelled
            so the operator checks it.
    """
    bubbles = tuple(
        BubbleView(
            zone_id="",
            row=index,
            column=0,
            label="",
            x=x,
            y=y,
            width=width,
            height=height,
            fill_ratio=0.0,
            selected=False,
            leading=False,
            group_status="",
        )
        for index, (x, y, width, height) in enumerate(projected.bubbles)
    )
    markers = [
        point_marker(
            role + (" estimated" if role == estimated_role else ""), point[0], point[1]
        )
        for role, point in zip(IMAGE_CORNERS, projected.markers, strict=True)
    ]
    markers.append(point_marker(ORIENTATION_ROLE, *projected.orientation_mark))
    return bubbles, tuple(markers)


def numbered_points(
    points: Sequence[tuple[float, float]], estimated: tuple[float, float] | None
) -> tuple[MarkerView, ...]:
    """Points still being placed (fewer than four), numbered in click order."""
    return tuple(
        point_marker(
            f"{index + 1} estimated" if estimated is not None and point == estimated
            else str(index + 1),
            point[0],
            point[1],
        )
        for index, point in enumerate(points)
    )


__all__ = ["ORIENTATION_ROLE", "numbered_points", "point_marker", "projected_overlay"]
