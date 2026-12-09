"""Re-registering a sheet whose form was printed off its corner markers.

Lab finding #2 (``development/LAB_TEST_FINDINGS.md``): on 239 of 6,384 real
sheets the coloured form sat 0.25-0.42 of a bubble pitch off the black corner
markers - a print-registration fault - so every zone was read from the wrong
place. The engine now measures that offset with the geometry probe and, when
it is large, re-registers the scan onto the printing itself.

The fault is reproduced on the committed real sample sheet: the whole page is
moved, then the four corner markers are put back exactly where they were. That
is what such a sheet is - markers in one place, printing in another.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from numpy.typing import NDArray

from omr_scanner.domain.template import OmrTemplate
from omr_scanner.imaging.alignment import align_sheet
from omr_scanner.services.alignment_service import alignment_config_from_template
from omr_scanner.services.recognition_models import ScanResult
from omr_scanner.services.recognition_service import recognise_scan
from omr_scanner.services.recognition_settings import RecognitionOptions
from omr_scanner.services.scan_quality import build_probe_sites

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_SHEET = REPOSITORY_ROOT / "examples" / "ECE-0000.png"
SAMPLE_TEMPLATE = REPOSITORY_ROOT / "examples" / "templates" / "ece_0000_sample.omrt"

pytestmark = pytest.mark.skipif(
    not SAMPLE_SHEET.exists() or not SAMPLE_TEMPLATE.exists(),
    reason="the committed sample sheet or its template is missing",
)

OFFSET_PITCH = 0.35
"""How far the printing is moved, in row pitches: inside the 0.25-0.42 band the
real misprinted sheets showed."""


@pytest.fixture(scope="module")
def template() -> OmrTemplate:
    return OmrTemplate.model_validate_json(SAMPLE_TEMPLATE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def scan() -> NDArray[np.uint8]:
    image = cv2.imread(str(SAMPLE_SHEET), cv2.IMREAD_GRAYSCALE)
    assert image is not None
    return np.asarray(image, dtype=np.uint8)


def misprint(
    image: NDArray[np.uint8], template: OmrTemplate, *, dx_pitch: float, dy_pitch: float
) -> NDArray[np.uint8]:
    """Move the printing by the given pitches and leave the corner markers put."""
    alignment = align_sheet(image, config=alignment_config_from_template(template))
    site = build_probe_sites(template)[0]
    # Canonical pitch to scan pixels: the page's own scale.
    scale = image.shape[1] / alignment.canonical_width
    dx = dx_pitch * site.column_pitch_px * scale
    dy = dy_pitch * site.row_pitch_px * scale
    shift = np.float32([[1, 0, dx], [0, 1, dy]])
    moved = cv2.warpAffine(
        image, shift, (image.shape[1], image.shape[0]), flags=cv2.INTER_CUBIC,
        borderValue=255,
    )
    for marker in alignment.corner_markers:
        box = marker.candidate.bounding_box
        margin = int(abs(dx) + abs(dy)) + 6
        x0 = max(int(box.x) - margin, 0)
        y0 = max(int(box.y) - margin, 0)
        x1 = min(int(box.x + box.width) + margin, image.shape[1])
        y1 = min(int(box.y + box.height) + margin, image.shape[0])
        moved[y0:y1, x0:x1] = image[y0:y1, x0:x1]
    return np.asarray(moved, dtype=np.uint8)


@pytest.fixture(scope="module")
def files(
    scan: NDArray[np.uint8], template: OmrTemplate, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("print_registration")
    paths = {
        "clean": folder / "clean.png",
        "misprinted": folder / "misprinted.png",
    }
    cv2.imwrite(str(paths["clean"]), scan)
    cv2.imwrite(
        str(paths["misprinted"]),
        misprint(scan, template, dx_pitch=-0.12, dy_pitch=-OFFSET_PITCH),
    )
    return paths


def values(result: ScanResult) -> tuple[str, str, tuple[str, ...]]:
    return (
        result.identifier_value,
        result.set_code_value,
        tuple(answer.value for answer in result.answers),
    )


class TestAMisprintedSheet:
    def test_the_offset_is_measured_before_anything_is_done(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        result = recognise_scan(
            files["misprinted"], template, options=RecognitionOptions(refine_to_print=False)
        )
        assert not result.refined_to_print
        assert result.print_offset_pitch >= 0.25
        assert result.print_offset_after_pitch == result.print_offset_pitch

    def test_it_is_re_registered_onto_its_printing(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        result = recognise_scan(files["misprinted"], template)
        assert result.refined_to_print
        assert result.print_offset_after_pitch < 0.15
        assert result.print_offset_after_pitch < result.print_offset_pitch

    def test_it_reads_what_the_clean_sheet_reads(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        clean = recognise_scan(files["clean"], template)
        refined = recognise_scan(files["misprinted"], template)
        assert values(refined) == values(clean)

    def test_the_markers_are_still_reported_where_they_were_found(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        """The markers did not move; the printing did. The result says so."""
        plain = recognise_scan(
            files["misprinted"], template, options=RecognitionOptions(refine_to_print=False)
        )
        refined = recognise_scan(files["misprinted"], template)
        for before, after in zip(plain.markers, refined.markers, strict=True):
            assert (after.x, after.y) == (before.x, before.y)

    def test_an_approved_manual_alignment_is_left_alone(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        plain = recognise_scan(
            files["misprinted"], template, options=RecognitionOptions(refine_to_print=False)
        )
        markers = tuple(value for marker in plain.markers for value in (marker.x, marker.y))
        manual = recognise_scan(
            files["misprinted"], template, options=RecognitionOptions(manual_markers=markers)
        )
        assert not manual.refined_to_print

    def test_the_re_registration_survives_the_project_file(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        result = recognise_scan(files["misprinted"], template)
        restored = ScanResult.from_dict(json.loads(json.dumps(result.to_dict())))
        assert restored.refined_to_print
        assert restored.print_offset_pitch == pytest.approx(result.print_offset_pitch)
        assert restored.print_offset_after_pitch == pytest.approx(
            result.print_offset_after_pitch
        )
        assert restored.source_transform == result.source_transform


class TestACleanSheet:
    def test_is_not_re_registered(self, files: dict[str, Path], template: OmrTemplate) -> None:
        result = recognise_scan(files["clean"], template)
        assert not result.refined_to_print
        assert result.print_offset_pitch < 0.15

    def test_reads_the_same_with_the_refinement_on_or_off(
        self, files: dict[str, Path], template: OmrTemplate
    ) -> None:
        on = recognise_scan(files["clean"], template)
        off = recognise_scan(
            files["clean"], template, options=RecognitionOptions(refine_to_print=False)
        )
        assert values(on) == values(off)
        assert on.source_transform == off.source_transform

    def test_an_older_result_loads_as_not_refined(self) -> None:
        restored = ScanResult.from_dict({"source_path": "old.png", "outcome": "complete"})
        assert not restored.refined_to_print
        assert restored.print_offset_pitch == 0.0
