"""Template Designer: change the reference image, and straighten it.

Lab requests for 0.1.1-alpha.3: replace the background scan while editing a
template without losing its zones, and level a reference scan that was fed at
a slight angle (automatically from the corner markers, or by hand).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from omr_scanner.domain.template import MarkerRole
from omr_scanner.domain.template_authoring import build_blank_template
from omr_scanner.gui.pages.catalog import WORKFLOW_PAGES
from omr_scanner.gui.template_designer.dialogs import StraightenImageDialog
from omr_scanner.gui.template_designer.page import TemplateDesignerPage
from omr_scanner.gui.template_designer.state import MISSING, DesignerState
from omr_scanner.imaging.synthetic import SyntheticSheetSpec, render_sheet
from omr_scanner.services import decode_image_file, detect_registration_markers, save_image
from omr_scanner.services.reference_image import (
    CORNER_ORDER,
    PreparationMethod,
    measure_tilt,
    rotate_reference,
)

TEMPLATE_SPEC = next(spec for spec in WORKFLOW_PAGES if spec.key == "template")


@pytest.fixture(autouse=True)
def no_blocking_message_boxes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_a, **_k: None))
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Cancel)
    )


@pytest.fixture
def sheet(tmp_path: Path) -> Path:
    path = tmp_path / "sheet.png"
    save_image(render_sheet(SyntheticSheetSpec()).image, path)
    return path


def rotated(source: Path, destination: Path, degrees: float) -> Path:
    return rotate_reference(source, destination, degrees=degrees).path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def marker_centres(path: Path) -> dict[str, tuple[float, float]]:
    outcome = detect_registration_markers(path)
    return {
        role: (outcome.markers[role].x, outcome.markers[role].y)
        for role in CORNER_ORDER
        if outcome.markers[role].found
    }


@pytest.fixture
def page(qtbot, sheet: Path) -> TemplateDesignerPage:
    widget = TemplateDesignerPage(TEMPLATE_SPEC)
    qtbot.addWidget(widget)
    decoded = decode_image_file(sheet)
    template = build_blank_template(
        name="Reference fixture",
        canonical_width_px=decoded.width,
        canonical_height_px=decoded.height,
    )
    widget._designer_state = DesignerState(
        template, template_path=None, reference_image_path=sheet
    )
    widget._decoded_image = decoded
    widget.canvas.set_reference_image(decoded)
    widget.properties.set_image_size(decoded.width, decoded.height)
    widget._set_document_controls_enabled(True)
    widget._refresh_all()
    widget.detect_markers()
    return widget


class TestMeasuringTilt:
    @pytest.mark.parametrize("degrees", [1.5, -2.0, 0.6])
    def test_it_measures_the_rotation_that_levels_the_sheet(
        self, sheet: Path, tmp_path: Path, degrees: float
    ) -> None:
        tilted = rotated(sheet, tmp_path / "tilted.png", degrees)
        measured = measure_tilt(tilted)
        assert measured is not None
        assert measured == pytest.approx(-degrees, abs=0.1)

    def test_rotating_by_the_measurement_levels_it(self, sheet: Path, tmp_path: Path) -> None:
        tilted = rotated(sheet, tmp_path / "tilted.png", 2.0)
        level = rotated(tilted, tmp_path / "level.png", measure_tilt(tilted) or 0.0)
        assert measure_tilt(level) == pytest.approx(0.0, abs=0.1)

    def test_an_image_without_markers_has_no_measurement(self, tmp_path: Path) -> None:
        blank = tmp_path / "blank.png"
        save_image(np.full((1000, 800), 255, dtype=np.uint8), blank)
        assert measure_tilt(blank) is None

    def test_a_written_file_is_never_overwritten(self, sheet: Path, tmp_path: Path) -> None:
        target = tmp_path / "taken.png"
        target.write_bytes(b"x")
        with pytest.raises(FileExistsError):
            rotate_reference(sheet, target, degrees=1.0)


class TestChangingTheBackground:
    def test_a_moved_scan_is_aligned_to_the_template_markers(
        self, page: TemplateDesignerPage, sheet: Path, tmp_path: Path
    ) -> None:
        image = cv2.imread(str(sheet), cv2.IMREAD_GRAYSCALE)
        height, width = image.shape
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), 1.2, 0.97)
        matrix[:, 2] += (25, -18)
        moved = cv2.warpAffine(image, matrix, (width, height), borderValue=255)
        new_scan = tmp_path / "rescanned.png"
        cv2.imwrite(str(new_scan), moved)
        before = digest(new_scan)
        zones_before = page._designer_state.template.zones

        prepared = page.replace_background_from(new_scan)

        assert prepared is not None
        assert prepared.method is PreparationMethod.ALIGNED
        assert page._designer_state.reference_image_path == prepared.path
        assert prepared.path != new_scan
        assert digest(new_scan) == before, "the operator's scan must not be modified"
        assert page._designer_state.template.zones == zones_before
        assert page._designer_state.is_dirty
        template = page._designer_state.template
        expected = {
            marker.role.value: (
                marker.center.x * template.page.canonical_width_px,
                marker.center.y * template.page.canonical_height_px,
            )
            for marker in template.registration_markers
        }
        found = marker_centres(prepared.path)
        for role in CORNER_ORDER:
            assert found[role] == pytest.approx(expected[role], abs=3.0)

    def test_without_placed_markers_the_scan_is_resized(
        self, page: TemplateDesignerPage, sheet: Path, tmp_path: Path
    ) -> None:
        state = page._designer_state
        state.marker_status = dict.fromkeys(MarkerRole, MISSING)
        image = cv2.imread(str(sheet))
        smaller = tmp_path / "smaller.png"
        cv2.imwrite(str(smaller), cv2.resize(image, None, fx=0.5, fy=0.5))

        prepared = page.replace_background_from(smaller)

        assert prepared is not None
        assert prepared.method is PreparationMethod.RESIZED
        assert (prepared.width, prepared.height) == (
            state.template.page.canonical_width_px,
            state.template.page.canonical_height_px,
        )

    def test_undo_brings_the_previous_image_back(
        self, page: TemplateDesignerPage, sheet: Path, tmp_path: Path
    ) -> None:
        other = rotated(sheet, tmp_path / "other.png", 0.5)
        prepared = page.replace_background_from(other)
        assert prepared is not None
        page.undo()
        assert page._designer_state.reference_image_path == sheet
        page.redo()
        assert page._designer_state.reference_image_path == prepared.path

    def test_saving_keeps_a_new_image_beside_the_template(
        self, page: TemplateDesignerPage, sheet: Path, tmp_path: Path
    ) -> None:
        other = rotated(sheet, tmp_path / "other.png", 0.5)
        page.replace_background_from(other)
        destination = tmp_path / "saved" / "fixture.omrt"
        destination.parent.mkdir()
        assert page._save_to(destination)
        reference = page._designer_state.reference_image_path
        assert reference is not None and reference.parent == destination.parent
        from omr_scanner.services import load_template

        assert not Path(load_template(destination).reference_image or "").is_absolute()


class TestStraightening:
    def test_straightening_levels_the_reference_and_redetects_markers(
        self, qtbot, tmp_path: Path, sheet: Path
    ) -> None:
        tilted = rotated(sheet, tmp_path / "tilted.png", 1.8)
        widget = TemplateDesignerPage(TEMPLATE_SPEC)
        qtbot.addWidget(widget)
        decoded = decode_image_file(tilted)
        template = build_blank_template(
            name="Tilted", canonical_width_px=decoded.width, canonical_height_px=decoded.height
        )
        widget._designer_state = DesignerState(
            template, template_path=None, reference_image_path=tilted
        )
        widget._decoded_image = decoded
        widget.canvas.set_reference_image(decoded)
        widget._set_document_controls_enabled(True)
        widget._refresh_all()

        prepared = widget.straighten_background_by(measure_tilt(tilted) or 0.0)

        assert prepared is not None
        assert measure_tilt(prepared.path) == pytest.approx(0.0, abs=0.1)
        state = widget._designer_state
        found = marker_centres(prepared.path)
        for marker in state.template.registration_markers:
            x = marker.center.x * decoded.width
            y = marker.center.y * decoded.height
            assert (x, y) == pytest.approx(found[marker.role.value], abs=3.0)

    def test_a_zero_angle_changes_nothing(self, page: TemplateDesignerPage) -> None:
        before = page._designer_state.template
        assert page.straighten_background_by(0.0) is None
        assert page._designer_state.template == before


class TestTheStraightenDialog:
    def test_auto_sets_the_measured_angle_and_previews_it(self, qtbot) -> None:
        previews: list[float] = []
        dialog = StraightenImageDialog(
            measure=lambda: 1.23, on_preview=previews.append, has_zones=False
        )
        qtbot.addWidget(dialog)
        dialog.measure_automatically()
        assert dialog.angle() == pytest.approx(1.25)
        assert previews[-1] == pytest.approx(1.25)
        dialog.reject()
        assert previews[-1] == 0.0, "closing removes the preview"

    def test_it_says_when_the_tilt_cannot_be_measured(self, qtbot) -> None:
        dialog = StraightenImageDialog(measure=lambda: None, on_preview=lambda _a: None,
                                       has_zones=True)
        qtbot.addWidget(dialog)
        dialog.measure_automatically()
        assert "by hand" in dialog.status_label.text()
        assert dialog.findChild(type(dialog.status_label), "straightenZonesWarning") is not None

    def test_the_canvas_preview_turns_the_picture_only(self, page: TemplateDesignerPage) -> None:
        page.canvas.preview_background_rotation(2.0)
        assert page.canvas._scene.background_item.rotation() == pytest.approx(-2.0)
        page.canvas.preview_background_rotation(0.0)
        assert page.canvas._scene.background_item.rotation() == 0.0
