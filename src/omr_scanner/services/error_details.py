"""What a failure may say in a log file.

Purpose:
    Give the GUI a log-safe description of a failure without the GUI touching
    SQLAlchemy (``docs/ARCHITECTURE.md``: the GUI layer reaches the database
    only through services).

Privacy:
    Logs must never carry candidate data. SQLAlchemy's rendering of an error
    appends the SQL statement and its bound ``[parameters: ...]``, which can
    quote candidate IDs and names; the database driver's own message
    (``.orig``) names the failing constraint, table and columns but never the
    values. Only the latter is used.
"""

from __future__ import annotations

from sqlalchemy.exc import DBAPIError


def loggable_cause(exc: BaseException) -> str:
    """The error's type, plus the database driver's own message when there is one.

    For example ``DatabaseError (IntegrityError: UNIQUE constraint failed:
    reconciliation_entry.entry_key)``. Never ``str()`` of the SQLAlchemy error
    or of a ``DatabaseError`` wrapping it, which carry the bound values.
    """
    detail = type(exc).__name__
    cause = exc if isinstance(exc, DBAPIError) else exc.__cause__
    if isinstance(cause, DBAPIError) and cause.orig is not None:
        orig = cause.orig
        detail += f" ({type(orig).__name__}: {orig})"
    elif cause is not None:
        detail += f" (caused by {type(cause).__name__})"
    return detail


__all__ = ["loggable_cause"]
