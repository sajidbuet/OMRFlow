"""Real-scan mode of the stress dataset and the Phase 10 campaign.

The "real" scans here are synthetic sheets written to files first - what is
under test is the plumbing (which file each logical sheet is, damaged copies,
hard links into the chunk folders, the originals left untouched, the campaign
configuration carrying the pool through a resume), not recognition of any
particular examination.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from tests.conftest import build_answer_sheet_template

from omr_scanner.database.engine import open_project_database
from omr_scanner.database.models import ScanBatch
from omr_scanner.evaluation import qualification, stress_dataset, stress_runner
from omr_scanner.evaluation.real_scan_pool import (
    DAMAGED_PREFIX_BYTES,
    RealScanPool,
)
from omr_scanner.evaluation.stress_dataset import StressCaseKind, StressDatasetSpec
from omr_scanner.services import batch_store


@pytest.fixture
def template():
    return build_answer_sheet_template(roll_digits=7)


@pytest.fixture
def scan_folder(tmp_path: Path, template) -> Path:
    """Seven sheet images, plus a file that is not a scan."""
    folder = tmp_path / "scans"
    folder.mkdir()
    spec = StressDatasetSpec(seed=11, sheet_count=7, distribution={StressCaseKind.CLEAN: 1.0})
    for index in range(7):
        rendered = stress_dataset.render_sheet_for_index(spec, template, index)
        assert rendered.png_bytes is not None
        (folder / f"sheet_{index:02d}.png").write_bytes(rendered.png_bytes)
    (folder / "notes.txt").write_text("not a scan", encoding="utf-8")
    return folder


def _digest(folder: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.iterdir())
    }


class TestThePool:
    def test_only_images_are_taken_in_name_order(self, scan_folder: Path):
        pool = RealScanPool.from_directory(scan_folder)
        assert [path.name for path in pool.paths] == [f"sheet_{i:02d}.png" for i in range(7)]

    def test_an_empty_folder_is_refused(self, tmp_path: Path):
        with pytest.raises(ValueError, match="No scan images"):
            RealScanPool.from_directory(tmp_path)

    def test_every_scan_is_used_evenly_and_the_mapping_repeats(self, scan_folder: Path):
        pool = RealScanPool.from_directory(scan_folder)
        used = Counter(pool.source_for_index(5, index) for index in range(70))
        assert set(used) == set(pool.paths)
        assert set(used.values()) == {10}
        again = RealScanPool.from_directory(scan_folder)
        assert all(
            pool.source_for_index(5, i) == again.source_for_index(5, i) for i in range(70)
        )

    def test_consecutive_sheets_come_from_different_scans(self, scan_folder: Path):
        pool = RealScanPool.from_directory(scan_folder)
        assert all(
            pool.source_for_index(1, i) != pool.source_for_index(1, i + 1) for i in range(50)
        )

    def test_about_one_percent_are_damaged_and_truncated(self, scan_folder: Path):
        damaged = [i for i in range(20_000) if RealScanPool.is_damaged(3, i)]
        assert 150 < len(damaged) < 250
        pool = RealScanPool.from_directory(scan_folder)
        payload = pool.damaged_bytes(3, damaged[0])
        whole = pool.source_for_index(3, damaged[0]).read_bytes()
        assert payload == whole[: min(DAMAGED_PREFIX_BYTES, len(whole) // 2)]
        assert len(payload) < len(whole)

    def test_the_fingerprint_follows_the_files(self, scan_folder: Path):
        before = RealScanPool.from_directory(scan_folder).fingerprint()
        (scan_folder / "sheet_99.png").write_bytes(b"x")
        assert RealScanPool.from_directory(scan_folder).fingerprint() != before


class TestTheDataset:
    def test_a_real_sheet_is_the_scan_itself(self, scan_folder: Path, template):
        pool = RealScanPool.from_directory(scan_folder)
        spec = StressDatasetSpec(seed=2, sheet_count=100, real_scans=pool)
        kinds = {spec.kind_for_index(index) for index in range(2_000)}
        assert kinds == {StressCaseKind.CLEAN, StressCaseKind.MALFORMED}
        clean = next(i for i in range(100) if not pool.is_damaged(2, i))
        rendered = stress_dataset.render_sheet_for_index(spec, template, clean)
        assert rendered.real_source == pool.source_for_index(2, clean)
        assert rendered.png_bytes is None and not rendered.is_malformed


class TestARealScanRun:
    def test_every_sheet_is_read_and_the_scans_are_untouched(
        self, scan_folder: Path, template, tmp_path: Path
    ):
        before = _digest(scan_folder)
        pool = RealScanPool.from_directory(scan_folder)
        spec = StressDatasetSpec(seed=4, sheet_count=30, real_scans=pool)
        database = open_project_database(tmp_path / "database.sqlite", create=True)
        try:
            batch_id = stress_runner.create_stress_batch(database, spec, template)
            recorder = batch_store.BatchRecorder(database=database, batch_id=batch_id)
            scratch = tmp_path / "scratch"
            scratch.mkdir()
            stress_runner.run_stress_batch(
                database, batch_id, template, spec,
                workers=1, scratch_root=scratch, on_result=recorder.record,
            )
            recorder.flush()
            summary = batch_store.load_summary(database, batch_id)
            assert summary.pending == 0
            assert summary.completed + summary.warning + summary.failed == 30
            with database.session() as session:
                settings = json.loads(session.get(ScanBatch, batch_id).settings_json)
        finally:
            database.close()
        assert settings["stress_real_scan_count"] == 7
        assert settings["stress_real_scan_fingerprint"] == pool.fingerprint()
        assert list(scratch.iterdir()) == []  # every chunk folder removed
        assert _digest(scan_folder) == before


class TestTheCampaignConfiguration:
    def test_the_pool_survives_a_resume(self, scan_folder: Path, tmp_path: Path):
        config = qualification.QualificationConfig(
            output_dir=tmp_path / "out",
            template_path=tmp_path / "t.omrt",
            sheets=1_000,
            real_scans=scan_folder,
        )
        again = qualification.QualificationConfig.from_json(config.to_json())
        assert again.real_scans == scan_folder
        assert again.dataset_spec().real_scans is not None
        assert "real scans" in qualification.dataset_description(again)

    def test_a_synthetic_campaign_says_so(self, tmp_path: Path):
        config = qualification.QualificationConfig(
            output_dir=tmp_path / "out", template_path=tmp_path / "t.omrt"
        )
        again = qualification.QualificationConfig.from_json(config.to_json())
        assert again.real_scans is None
        assert qualification.dataset_description(again) == "synthetic, deterministic"

    def test_real_scans_have_their_own_estimate(self, scan_folder: Path, tmp_path: Path):
        common = {"output_dir": tmp_path, "template_path": tmp_path / "t.omrt"}
        synthetic = qualification.QualificationConfig(**common)
        real = qualification.QualificationConfig(**common, real_scans=scan_folder)
        assert qualification.estimate_runtime_seconds(
            real
        ) < qualification.estimate_runtime_seconds(synthetic)
