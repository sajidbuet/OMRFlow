"""Reading some sheets' stored results does not decode the whole batch."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
from tests.conftest import build_answer_sheet_template, marked_sheet_spec

from omr_scanner.imaging.synthetic import render_sheet
from omr_scanner.services import batch_store, session_population
from omr_scanner.services.batch_processor import process_batch

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path

    from omr_scanner.services import ProjectSession


def _marks(roll: str) -> dict:
    return {
        "roll_number": dict(enumerate(roll)),
        "set_code": {0: "A"},
        "questions_0": dict.fromkeys(range(10), "B"),
        "questions_1": dict.fromkeys(range(10), "C"),
    }


def test_only_the_asked_for_results_are_returned(
    project_session: ProjectSession, tmp_path: Path
):
    template = build_answer_sheet_template()
    paths = []
    for index, roll in enumerate(("170601", "170602", "170603")):
        path = tmp_path / f"sheet_{index}.png"
        cv2.imwrite(str(path), render_sheet(marked_sheet_spec(template, _marks(roll))).image)
        paths.append(path)
    database = project_session.database
    batch_id = batch_store.create_batch(
        database, paths, identity=batch_store.BatchIdentity.of(template)
    )
    report = process_batch(paths, template, workers=1)
    batch_store.record_results(database, batch_id, report.processed, template=template)
    batch_store.finalise_batch(database, batch_id)

    every = batch_store.results_by_scan(database, batch_id)
    assert len(every) == 3
    first, *_rest, last = sorted(every)

    some = batch_store.results_by_scan(database, batch_id, {first, last})
    assert set(some) == {first, last}
    assert some[first].to_dict() == every[first].to_dict()
    assert batch_store.results_by_scan(database, batch_id, set()) == {}

    population = session_population.population(database, batch_id)
    assert set(session_population.results_by_scan(database, population, [last])) == {last}
