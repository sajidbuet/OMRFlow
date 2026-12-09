"""Re-reading a folded sheet with operator-placed or estimated markers.

A sheet whose top-right marker is missing must fail registration on its own
(the engine never extrapolates by itself), and must read correctly once an
operator supplies - or approves an estimate of - the fourth marker. The result
stays flagged and the approval is audited.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import pytest
from sqlalchemy import select
from tests.conftest import build_answer_sheet_template, marked_sheet_spec

from omr_scanner.database.models import AuditEvent
from omr_scanner.domain.review import ConflictType
from omr_scanner.domain.scan_lifecycle import LifecycleAction
from omr_scanner.domain.template import MarkerRole
from omr_scanner.imaging.models import AlignmentWarning
from omr_scanner.imaging.synthetic import SyntheticSheetSpec, render_sheet
from omr_scanner.services import (
    batch_store,
    create_project,
    review_store,
    save_template,
)
from omr_scanner.services.batch_processor import BatchOptions, process_batch
from omr_scanner.services.manual_alignment import (
    ManualAlignmentError,
    TopSide,
    canonical_points,
    detected_alignment,
    estimate_markers,
    manual_markers_by_path,
    order_by_image_corner,
    project_template,
    reread_with_markers,
    stored_manual_markers,
)
from omr_scanner.services.recognition_models import RegistrationStatus
from omr_scanner.services.recognition_service import recognise_scan
from omr_scanner.services.recognition_settings import RecognitionOptions

if TYPE_CHECKING:  # pragma: no cover - typing only
    from omr_scanner.domain.template import OmrTemplate

REVIEWER = "Alignment Tester"
MARKS = {
    "roll_number": dict(enumerate("204517")),
    "set_code": {0: "A"},
    "questions_0": dict.fromkeys(range(10), "B"),
    "questions_1": dict.fromkeys(range(10), "C"),
}


@pytest.fixture(scope="module")
def template() -> OmrTemplate:
    return build_answer_sheet_template()


def _write(
    directory: Path, name: str, template: OmrTemplate, *, omit=frozenset(), roll="204517"
) -> Path:
    marks = {**MARKS, "roll_number": dict(enumerate(roll))}
    spec = marked_sheet_spec(template, marks, base=SyntheticSheetSpec(omit_markers=omit))
    path = directory / name
    cv2.imwrite(str(path), render_sheet(spec).image)
    return path


@pytest.fixture(scope="module")
def sheets(tmp_path_factory: pytest.TempPathFactory, template: OmrTemplate) -> dict[str, Path]:
    directory = tmp_path_factory.mktemp("manual_alignment")
    return {
        "clean": _write(directory, "clean.png", template, roll="300001"),
        "folded": _write(
            directory, "folded.png", template, omit=frozenset({MarkerRole.TOP_RIGHT})
        ),
    }


@pytest.fixture(scope="module")
def true_markers(sheets: dict[str, Path], template: OmrTemplate) -> list[tuple[float, float]]:
    """Where the four markers really are, from the clean copy of the same page."""
    result = recognise_scan(sheets["clean"], template)
    assert result.registration is not RegistrationStatus.FAILED
    return [(marker.x, marker.y) for marker in result.markers]


class TestOrdering:
    def test_clicks_in_any_order_are_sorted_clockwise_from_top_left(self):
        clicks = [(900, 1200), (100, 100), (100, 1200), (900, 100)]
        assert order_by_image_corner(clicks) == (
            (100, 100), (900, 100), (900, 1200), (100, 1200),
        )

    @pytest.mark.parametrize(
        ("side", "first"),
        [(TopSide.UP, (100, 100)), (TopSide.RIGHT, (900, 100)),
         (TopSide.DOWN, (900, 1200)), (TopSide.LEFT, (100, 1200))],
    )
    def test_the_top_side_picks_the_sheets_top_left(self, side, first):
        clicks = [(100, 100), (900, 100), (900, 1200), (100, 1200)]
        assert canonical_points(clicks, side)[:2] == first

    def test_three_points_are_refused(self):
        with pytest.raises(ManualAlignmentError):
            order_by_image_corner([(0, 0), (1, 0), (1, 1)])


class TestEngine:
    def test_the_folded_sheet_fails_on_its_own(self, sheets, template):
        assert recognise_scan(sheets["folded"], template).registration is (
            RegistrationStatus.FAILED
        )

    def test_placed_markers_read_the_folded_sheet_and_keep_it_flagged(
        self, sheets, template, true_markers
    ):
        options = RecognitionOptions().with_manual_markers(
            canonical_points(true_markers, TopSide.UP)
        )
        result = recognise_scan(sheets["folded"], template, options=options)
        assert result.registration is RegistrationStatus.REGISTERED_WITH_WARNING
        assert AlignmentWarning.MANUAL_MARKERS.value in result.warnings
        assert result.identifier_value == "204517"
        assert len(result.manual_markers) == 8

    def test_the_manual_markers_survive_serialisation(self, sheets, template, true_markers):
        options = RecognitionOptions().with_manual_markers(
            canonical_points(true_markers, TopSide.UP)
        )
        result = recognise_scan(sheets["folded"], template, options=options)
        restored = type(result).from_dict(result.to_dict())
        assert restored.manual_markers == result.manual_markers


class TestEstimate:
    def test_a_clean_sheet_finds_all_four(self, sheets, template):
        estimate = estimate_markers(sheets["clean"], template)
        assert estimate.complete
        assert estimate.estimated == ""

    def test_the_missing_corner_is_completed_from_the_other_three(
        self, sheets, template, true_markers
    ):
        estimate = estimate_markers(sheets["folded"], template)
        assert estimate.estimated == "top_right"
        assert estimate.complete
        assert estimate.top_side is TopSide.UP
        x, y = estimate.points["top_right"]
        tx, ty = true_markers[1]
        assert abs(x - tx) < 5 and abs(y - ty) < 5


    def test_a_sideways_sheet_suggests_its_top_side(self, sheets, template, tmp_path):
        image = cv2.imread(str(sheets["folded"]))
        turned = tmp_path / "turned.png"
        cv2.imwrite(str(turned), cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE))
        estimate = estimate_markers(turned, template)
        assert estimate.complete
        assert estimate.top_side is TopSide.RIGHT
        options = RecognitionOptions().with_manual_markers(
            canonical_points(list(estimate.points.values()), estimate.top_side), 1
        )
        assert recognise_scan(turned, template, options=options).identifier_value == "204517"


class TestReread:
    @pytest.fixture
    def project(self, workspace: Path, template: OmrTemplate, sheets):  # type: ignore[no-untyped-def]
        session = create_project(workspace, "Manual Alignment")
        path = session.project.layout.templates_dir / "sheet.omrt"
        path.parent.mkdir(parents=True, exist_ok=True)
        save_template(template, path)
        database = session.database
        paths = [sheets["clean"], sheets["folded"]]
        batch_id = batch_store.create_batch(
            database, paths, identity=batch_store.BatchIdentity.of(template, path)
        )
        report = process_batch(paths, template, options=BatchOptions(), workers=1)
        batch_store.record_results(database, batch_id, report.processed, template=template)
        ids = batch_store.scan_ids_by_path(database, batch_id)
        try:
            yield database, batch_id, ids[sheets["folded"]]
        finally:
            session.close()

    def _types(self, database, batch_id, scan_id) -> set[ConflictType]:
        conflicts = review_store.list_conflicts(
            database, batch_id, filters=review_store.ConflictFilter(scan_id=scan_id)
        )
        return {item.conflict_type for item in conflicts}

    def test_an_approved_estimate_replaces_the_failure_and_is_audited(
        self, project, sheets, template
    ):
        database, batch_id, scan_id = project
        assert ConflictType.REGISTRATION_FAILED in self._types(database, batch_id, scan_id)

        estimate = estimate_markers(sheets["folded"], template)
        result = reread_with_markers(
            database,
            scan_id=scan_id,
            template=template,
            points=list(estimate.points.values()),
            top_side=TopSide.UP,
            reviewer=REVIEWER,
            estimated_corner=estimate.estimated,
        )

        assert result.identifier_value == "204517"
        types = self._types(database, batch_id, scan_id)
        assert ConflictType.REGISTRATION_FAILED not in types
        assert ConflictType.ALIGNMENT_WARNING in types
        assert len(stored_manual_markers(database, scan_id)) == 8
        assert len(batch_store.reprocessing_history(database, scan_id)) == 1
        with database.session() as session:
            events = session.scalars(
                select(AuditEvent).where(
                    AuditEvent.scan_id == scan_id,
                    AuditEvent.action == LifecycleAction.MANUALLY_ALIGNED.value,
                )
            ).all()
            assert len(events) == 1
            assert events[0].reviewer == REVIEWER
            assert "estimated" in events[0].detail

    def test_points_that_bound_no_page_store_nothing(self, project, template):
        database, _batch_id, scan_id = project
        with pytest.raises(ManualAlignmentError):
            reread_with_markers(
                database,
                scan_id=scan_id,
                template=template,
                points=[(10, 10), (30, 10), (30, 30), (10, 30)],
                top_side=TopSide.UP,
                reviewer=REVIEWER,
            )
        assert stored_manual_markers(database, scan_id) == ()
        assert batch_store.reprocessing_history(database, scan_id) == ()

    def test_a_batch_read_again_keeps_the_hand_placed_markers(
        self, project, sheets, template
    ):
        """Reprocess All, sequential and parallel: the folded sheet stays readable."""
        database, _batch_id, scan_id = project
        estimate = estimate_markers(sheets["folded"], template)
        reread_with_markers(
            database,
            scan_id=scan_id,
            template=template,
            points=list(estimate.points.values()),
            top_side=TopSide.UP,
            reviewer=REVIEWER,
        )
        markers = manual_markers_by_path(database)
        assert set(markers) == {str(sheets["folded"])}
        assert markers[str(sheets["folded"])] == stored_manual_markers(database, scan_id)

        paths = [sheets["clean"], sheets["folded"]]
        for workers in (1, 2):
            report = process_batch(
                paths, template, options=BatchOptions(manual_markers=markers), workers=workers
            )
            by_path = {item.result.source_path: item.result for item in report.processed}
            assert [item.result.source_path for item in report.processed] == paths
            folded = by_path[sheets["folded"]]
            assert folded.registration is not RegistrationStatus.FAILED
            assert folded.identifier_value == "204517"
            assert folded.manual_markers == markers[str(sheets["folded"])]
            assert AlignmentWarning.MANUAL_MARKERS in folded.warnings
            assert by_path[sheets["clean"]].manual_markers == ()

        # Without them, the folded sheet fails exactly as it did at first.
        plain = process_batch(paths, template, options=BatchOptions(), workers=1)
        assert plain.processed[1].result.registration is RegistrationStatus.FAILED


class TestDetectedAlignment:
    """What Resolve draws on the original scan for a registered sheet."""

    @pytest.mark.parametrize(
        ("rotation", "side"),
        [
            (None, TopSide.UP),
            (cv2.ROTATE_180, TopSide.DOWN),
            (cv2.ROTATE_90_CLOCKWISE, TopSide.RIGHT),
            (cv2.ROTATE_90_COUNTERCLOCKWISE, TopSide.LEFT),
        ],
    )
    def test_the_top_side_is_read_from_the_markers(
        self, sheets, template, tmp_path: Path, rotation, side
    ):
        path = sheets["clean"]
        if rotation is not None:
            path = tmp_path / "turned.png"
            cv2.imwrite(str(path), cv2.rotate(cv2.imread(str(sheets["clean"])), rotation))
        result = recognise_scan(path, template)
        detected = detected_alignment(result)
        assert detected is not None
        assert detected.top_side is side

    def test_the_projection_puts_the_template_on_the_printing(self, sheets, template):
        result = recognise_scan(sheets["clean"], template)
        detected = detected_alignment(result)
        assert detected is not None
        projected = project_template(template, detected.ordered(), detected.top_side)
        # The template's markers land on the detected ones ...
        for (x, y), (px, py) in zip(projected.markers, detected.ordered(), strict=True):
            assert (x, y) == pytest.approx((px, py), abs=0.5)
        # ... and every template bubble is projected.
        assert len(projected.bubbles) == template_bubble_count(template)

    def test_an_unregistered_sheet_has_no_detected_alignment(self, sheets, template):
        result = recognise_scan(sheets["folded"], template)
        assert detected_alignment(result) is None


def template_bubble_count(template: OmrTemplate) -> int:
    return sum(zone.bubble_count for zone in template.zones if zone.grid is not None)
