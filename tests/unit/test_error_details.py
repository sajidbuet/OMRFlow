"""What the attendance workers write to the log when the database refuses.

Scope:
    :func:`omr_scanner.services.error_details.loggable_cause`, as the
    attendance workers use it.

Why:
    A reconciliation failure was logged as only ``DatabaseError``, which gave
    no way to tell a constraint violation from a locked or damaged file. The
    log must now carry the driver's message - and still never the bound
    values, which can be candidate IDs.

Privacy:
    The identifier below is fictional.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from omr_scanner.database import open_project_database
from omr_scanner.errors import DatabaseError
from omr_scanner.services.error_details import loggable_cause

if TYPE_CHECKING:
    from pathlib import Path

SECRET_ID = "20269999"


def _constraint_failure(tmp_path: Path) -> DatabaseError:
    database = open_project_database(tmp_path / "database.sqlite", create=True)
    try:
        with database.session() as session:
            session.execute(text("CREATE TABLE t (k TEXT UNIQUE)"))
        with pytest.raises(DatabaseError) as caught, database.session() as session:
            session.execute(text("INSERT INTO t VALUES (:k)"), {"k": SECRET_ID})
            session.execute(text("INSERT INTO t VALUES (:k)"), {"k": SECRET_ID})
        return caught.value
    finally:
        database.close()


def test_the_driver_message_is_logged(tmp_path):
    detail = loggable_cause(_constraint_failure(tmp_path))
    assert detail.startswith("DatabaseError (IntegrityError: ")
    assert "UNIQUE constraint failed: t.k" in detail


def test_bound_values_are_not_logged(tmp_path):
    error = _constraint_failure(tmp_path)
    # The wrapped error's own text does quote the value - which is the reason
    # it must not be what is logged.
    assert SECRET_ID in str(error)
    assert SECRET_ID not in loggable_cause(error)


def test_an_error_without_a_database_cause_logs_its_type():
    assert loggable_cause(DatabaseError("boom")) == "DatabaseError"
