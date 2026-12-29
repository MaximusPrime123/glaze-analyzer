"""
Undo for bulk and destructive operations.

The editor has undo; the database did not. Material merge, spreadsheet
import, bulk tag changes and material deletion are single-shot and otherwise
irreversible -- a merge re-points rows across the whole library, and the only
recovery was restoring a backup and losing the day's work. This module takes a
full copy of the user's tables just before such an operation and can put it
back.

Deliberately NOT snapshotted: `recipe_revisions`. It is an append-only
historical record, and rolling it back would delete the record of changes made
since the point -- the opposite of what it is for. `phone_import_runs` is left
out too: it is the history of the imports, and its own columns say which lines
an undo has taken back. The journal also never touches photo files; merges
and imports don't move them.

`phone_imports` IS snapshotted. It says which phone recipe is which copy here,
and what that copy looked like when the phone last wrote it. An undo that put
the recipe back but left that record alone made the next import of the same
file report an older copy, so the record travels with the library.
`phone_name_matches` is snapshotted too: a material merge points saved phone
name answers at the kept material, so undo must move them back with it.

Restoring upserts by id instead of blanket-deleting, so a recipe that exists
in both the snapshot and the present keeps its rows -- and therefore keeps its
ON DELETE CASCADE revision history -- instead of being dropped and reinserted.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

# Parent tables first: restore inserts in this order, and deletes in reverse.
JOURNAL_TABLES: tuple[str, ...] = (
    "materials",
    "phone_name_matches",
    "recipes",
    "clay_bodies",
    "clay_body_tests",
    "firings",
    "recipe_items",
    "phone_imports",
    "firing_tests",
    "phone_firings",
    "recipe_photos",
    "inventory",
    "inventory_movements",
)

# How many operations stay undoable. Each point is a full copy of the user's
# tables (small -- text and numbers, no photo bytes), so a handful is cheap.
KEEP_POINTS = 5

PAYLOAD_VERSION = 1


@dataclass
class UndoPoint:
    id: int
    created_at: str
    label: str
    row_count: int


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One atomic unit of work; rolls everything back on any exception."""
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def _table_rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    return [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]


def record_undo_point(
    conn: sqlite3.Connection,
    label: str,
    keep: int = KEEP_POINTS,
) -> int:
    """Snapshot the user's tables and return the new point's id.

    Call this immediately before a bulk operation, inside the same flow that
    performs it -- an undo point taken after a partial failure is worth
    nothing, so take it first and let the operation fail into the history.
    """
    payload = {
        "version": PAYLOAD_VERSION,
        "tables": {table: _table_rows(conn, table) for table in JOURNAL_TABLES},
    }
    with _transaction(conn):
        cursor = conn.execute(
            "INSERT INTO undo_journal (label, payload) VALUES (?, ?)",
            (label, json.dumps(payload)),
        )
        point_id = int(cursor.lastrowid)
        conn.execute(
            """
            DELETE FROM undo_journal
            WHERE id NOT IN (SELECT id FROM undo_journal ORDER BY id DESC LIMIT ?)
            """,
            (keep,),
        )
    return point_id


def list_undo_points(conn: sqlite3.Connection, limit: int = KEEP_POINTS) -> list[UndoPoint]:
    rows = conn.execute(
        "SELECT id, created_at, label, payload FROM undo_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    points: list[UndoPoint] = []
    for row in rows:
        try:
            tables = json.loads(row["payload"]).get("tables", {})
        except (ValueError, AttributeError):
            tables = {}
        points.append(
            UndoPoint(
                id=row["id"],
                created_at=row["created_at"],
                label=row["label"],
                row_count=sum(len(rows) for rows in tables.values()),
            )
        )
    return points


def _allowed_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _clear_table(conn: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    """Delete rows the snapshot does not have (rows it does have are upserted)."""
    snapshot_ids = [row["id"] for row in rows if "id" in row]
    if snapshot_ids:
        placeholders = ",".join("?" for _ in snapshot_ids)
        conn.execute(
            f"DELETE FROM {table} WHERE id NOT IN ({placeholders})",
            snapshot_ids,
        )
    else:
        conn.execute(f"DELETE FROM {table}")


def _insert_rows(conn: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    allowed = _allowed_columns(conn, table)
    if not allowed:
        return
    for row in rows:
        columns = [column for column in row if column in allowed]
        if not columns:
            continue
        column_list = ",".join(columns)
        placeholders = ",".join("?" for _ in columns)
        updates = ",".join(f"{column}=excluded.{column}" for column in columns if column != "id")
        if "id" in columns:
            sql = (
                f"INSERT INTO {table} ({column_list}) VALUES ({placeholders}) "
                f"ON CONFLICT(id) DO UPDATE SET {updates}"
            )
            # Without an id there is nothing to conflict on; the plain insert
            # below covers that case.
            if not updates:
                sql = f"INSERT INTO {table} ({column_list}) VALUES ({placeholders})"
        else:
            sql = f"INSERT INTO {table} ({column_list}) VALUES ({placeholders})"
        conn.execute(sql, tuple(row[column] for column in columns))


def restore_point(conn: sqlite3.Connection, point_id: int) -> str:
    """Put the journalled state back and return the point's label.

    Also drops this point and any newer ones: older snapshots describe a
    world that never happened once you roll back past them, and replaying one
    would undo work silently. Raises ValueError for a missing point.
    """
    row = conn.execute(
        "SELECT id, label, payload FROM undo_journal WHERE id = ?", (point_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"Undo point {point_id} does not exist")
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError) as exc:
        raise ValueError("This undo point is unreadable") from exc
    if not isinstance(payload, dict):
        raise ValueError("This undo point is unreadable")
    if payload.get("version") != PAYLOAD_VERSION:
        raise ValueError(
            "This undo point uses a format this version of the app cannot restore."
        )
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("This undo point is unreadable")

    with _transaction(conn):
        # Children first when clearing (a row the snapshot lacks may be
        # referenced), parents first when inserting. A single reversed loop
        # would insert firing_tests before the recipe it points at.
        for table in reversed(JOURNAL_TABLES):
            if table in tables:
                _clear_table(conn, table, tables[table])
        for table in JOURNAL_TABLES:
            if table in tables:
                try:
                    _insert_rows(conn, table, tables[table])
                except sqlite3.IntegrityError as exc:
                    # Name the table: a bare IntegrityError from a multi-table
                    # restore is impossible to act on.
                    raise sqlite3.IntegrityError(
                        f"Could not restore {table}: {exc}"
                    ) from exc
        conn.execute("DELETE FROM undo_journal WHERE id >= ?", (point_id,))
        # A phone import writes a history line for the work it did. The line is
        # not part of the snapshot (this table is not journalled), so the undo
        # has to mark it, or the history keeps claiming recipes that are gone.
        from core.phone_import import mark_runs_undone  # local: no import cycle

        mark_runs_undone(conn, point_id)
        # This restore also drops every newer point, so imports tied to those
        # points were taken back too; their history lines must say so.
        conn.execute(
            "UPDATE phone_import_runs SET undone_at = datetime('now') "
            "WHERE undo_point > ? AND undone_at = ''",
            (point_id,),
        )
    return row["label"]


def undo_last(conn: sqlite3.Connection) -> Optional[str]:
    """Restore the newest point; returns its label, or None if there is none."""
    row = conn.execute("SELECT id FROM undo_journal ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    return restore_point(conn, row["id"])
