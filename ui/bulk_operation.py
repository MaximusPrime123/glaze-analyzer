"""
One-line safety net for a bulk database operation.

The pieces already exist (`core.undo_journal`); this is the call shape that
makes them hard to use wrongly: take the point, run the work, and if the work
raises, put the library back before re-raising. A bulk operation that fails
halfway is exactly the case where a user needs the undo point, so leaving that
to each caller to remember is not good enough.

Photo files are deliberately out of scope -- merges and imports don't move
them, and a failed operation that did would need its own handling rather than
a silent half-rollback.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, TypeVar

from core.undo_journal import record_undo_point, restore_point

T = TypeVar("T")


class BulkOperationError(RuntimeError):
    """The operation failed and the library could not be put back.

    Carries both halves: the rollback error is chained as `__cause__`, and the
    message names the original failure and the rollback failure too, because
    "your merge failed" and "your merge failed and I could not undo it" are
    very different news.
    """


def discard_undo_point(conn: sqlite3.Connection, point_id: int) -> None:
    """Drop a point whose operation never happened (the user cancelled).

    `run_bulk_operation` cannot tell a cancelled dialog from a successful one
    when the work is a modal `exec()`, so callers that learn the operation
    changed nothing should call this instead of leaving an undo point that
    claims otherwise. Deleting a missing id is harmless.
    """
    conn.execute("DELETE FROM undo_journal WHERE id = ?", (point_id,))
    conn.commit()


def run_bulk_operation(
    conn: sqlite3.Connection,
    label: str,
    action: Callable[[], T],
) -> tuple[int, T]:
    """Record `label`, run `action`, and roll the library back if it raises.

    Returns (undo point id, action's result). On failure the original
    exception propagates after the restore, so callers keep their own error
    reporting; the undo point is consumed by the restore, since the state it
    described is the state the library is back in.
    """
    point_id = record_undo_point(conn, label)
    try:
        result = action()
    except BaseException as exc:
        try:
            restore_point(conn, point_id)
        except Exception as restore_error:  # noqa: BLE001 - reported, not hidden
            raise BulkOperationError(
                f"{label} failed ({type(exc).__name__}: {exc}), and the library "
                f"could not be rolled back: {restore_error}"
            ) from restore_error
        raise exc
    return point_id, result
