"""
Kiln loads: one firing that held many glazes.

A kiln is usually fired full of different tests; before this, every
`firing_tests` row carried its own copy of the date, cone, atmosphere and
schedule, so one load looked like eight unrelated firings that happened to
share a date. A `firings` row is the load itself, and `firing_tests.firing_id`
says which load a test came out of.

Deliberately tolerant of history: tests recorded before loads existed have
`firing_id` NULL and are shown as standalone firings, not guessed into groups
(two loads on the same day at the same cone are perfectly normal). A load can
therefore be empty, which is a real state: it was logged, the results were
never written down.

The link is written here rather than through core.models because
`add_firing_test`/`update_firing_test` have fixed column lists that predate the
column; keeping the link in one small module means those writes stay untouched
and an ordinary edit can never silently re-point a test at a different load.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from core.models import FiringTest


@dataclass
class Firing:
    """One kiln load."""

    id: Optional[int]
    date_fired: str = ""
    cone_fired: str = ""
    atmosphere: str = ""
    kiln: str = ""
    notes: str = ""
    schedule: list[dict] = field(default_factory=list)
    created_at: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "Firing":
        try:
            schedule = json.loads(row["schedule_json"] or "[]")
        except (TypeError, ValueError):
            schedule = []
        if not isinstance(schedule, list):
            schedule = []
        return Firing(
            id=row["id"],
            date_fired=row["date_fired"] or "",
            cone_fired=row["cone_fired"] or "",
            atmosphere=row["atmosphere"] or "",
            kiln=row["kiln"] or "",
            notes=row["notes"] or "",
            schedule=schedule,
            created_at=row["created_at"],
        )


def add_firing(conn: sqlite3.Connection, firing: Firing) -> int:
    cursor = conn.execute(
        """
        INSERT INTO firings (date_fired, cone_fired, atmosphere, kiln, notes, schedule_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            firing.date_fired or "",
            firing.cone_fired or "",
            firing.atmosphere or "",
            firing.kiln or "",
            firing.notes or "",
            json.dumps(firing.schedule),
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def update_firing(conn: sqlite3.Connection, firing: Firing) -> None:
    if firing.id is None:
        raise ValueError("Firing.id is required for update_firing")
    conn.execute(
        """
        UPDATE firings SET
            date_fired = ?, cone_fired = ?, atmosphere = ?, kiln = ?,
            notes = ?, schedule_json = ?
        WHERE id = ?
        """,
        (
            firing.date_fired or "",
            firing.cone_fired or "",
            firing.atmosphere or "",
            firing.kiln or "",
            firing.notes or "",
            json.dumps(firing.schedule),
            firing.id,
        ),
    )
    conn.commit()


def delete_firing(conn: sqlite3.Connection, firing_id: int) -> None:
    """Delete a load; its tests stay, unlinked (the FK is ON DELETE SET NULL).

    That is the honest outcome: the test results are still real, we just no
    longer know which load they came out of.
    """
    conn.execute("DELETE FROM firings WHERE id = ?", (firing_id,))
    conn.commit()


def get_firing(conn: sqlite3.Connection, firing_id: int) -> Optional[Firing]:
    row = conn.execute("SELECT * FROM firings WHERE id = ?", (firing_id,)).fetchone()
    return Firing.from_row(row) if row else None


def list_firings(conn: sqlite3.Connection) -> list[Firing]:
    """Newest load first, undated last -- the order the kiln log reads in."""
    rows = conn.execute(
        "SELECT * FROM firings ORDER BY date_fired DESC, created_at DESC, id DESC"
    ).fetchall()
    return [Firing.from_row(row) for row in rows]


def firings_by_id(conn: sqlite3.Connection) -> dict[int, Firing]:
    return {firing.id: firing for firing in list_firings(conn) if firing.id is not None}


def tests_for_firing(conn: sqlite3.Connection, firing_id: int) -> list[FiringTest]:
    rows = conn.execute(
        """
        SELECT * FROM firing_tests
        WHERE firing_id = ?
        ORDER BY date_fired DESC, created_at DESC, id DESC
        """,
        (firing_id,),
    ).fetchall()
    return [FiringTest.from_row(row) for row in rows]


def firing_for_test(conn: sqlite3.Connection, firing_test_id: int) -> Optional[Firing]:
    row = conn.execute(
        """
        SELECT f.* FROM firings f
        JOIN firing_tests ft ON ft.firing_id = f.id
        WHERE ft.id = ?
        """,
        (firing_test_id,),
    ).fetchone()
    return Firing.from_row(row) if row else None


def firing_ids_for_tests(conn: sqlite3.Connection) -> dict[int, int]:
    """{firing_test_id: firing_id} for every linked test, in one query."""
    rows = conn.execute(
        "SELECT id, firing_id FROM firing_tests WHERE firing_id IS NOT NULL"
    ).fetchall()
    return {row["id"]: row["firing_id"] for row in rows}


def test_counts_by_firing(conn: sqlite3.Connection) -> dict[int, int]:
    rows = conn.execute(
        """
        SELECT firing_id, COUNT(*) AS total FROM firing_tests
        WHERE firing_id IS NOT NULL
        GROUP BY firing_id
        """
    ).fetchall()
    return {row["firing_id"]: int(row["total"]) for row in rows}


def attach_test(conn: sqlite3.Connection, firing_test_id: int, firing_id: int) -> None:
    if get_firing(conn, firing_id) is None:
        raise ValueError(f"Load {firing_id} does not exist")
    if conn.execute("SELECT 1 FROM firing_tests WHERE id = ?", (firing_test_id,)).fetchone() is None:
        raise ValueError(f"Firing test {firing_test_id} does not exist")
    conn.execute(
        "UPDATE firing_tests SET firing_id = ? WHERE id = ?",
        (firing_id, firing_test_id),
    )
    conn.commit()


def detach_test(conn: sqlite3.Connection, firing_test_id: int) -> None:
    conn.execute("UPDATE firing_tests SET firing_id = NULL WHERE id = ?", (firing_test_id,))
    conn.commit()


def repeat_last_firing(conn: sqlite3.Connection, recipe_id: int) -> dict:
    """Defaults for "again, same setup" from this recipe's newest firing test.

    Returns the setup fields worth repeating -- cone, atmosphere, body,
    application, coat count, slip SG, schedule, and the load it was in -- or an
    empty dict when the recipe has never been fired. The date is today (it is
    a new firing) and the recipe version is NOT carried over: the saved
    formulation may have changed, and linking the old revision to a new
    firing would claim something untrue.
    """
    row = conn.execute(
        """
        SELECT * FROM firing_tests
        WHERE recipe_id = ?
        ORDER BY date_fired DESC, created_at DESC, id DESC
        LIMIT 1
        """,
        (recipe_id,),
    ).fetchone()
    if row is None:
        return {}
    test = FiringTest.from_row(row)
    return {
        "date_fired": date.today().isoformat(),
        "cone_fired": test.cone_fired or "",
        "atmosphere": test.atmosphere or "",
        "clay_body_id": test.clay_body_id,
        "application": test.application or "",
        "coats": test.coats,
        "specific_gravity": test.specific_gravity,
        "top_recipe_id": test.top_recipe_id,
        "base_coats": test.base_coats,
        "top_coats": test.top_coats,
        "layer_order": test.layer_order,
        "schedule": list(test.schedule),
        "firing_id": row["firing_id"],
    }


def format_load(firing: Firing) -> str:
    """A one-line label: date, cone, atmosphere -- whichever are recorded."""
    parts = [firing.date_fired or "undated"]
    if firing.cone_fired:
        parts.append(f"cone {firing.cone_fired}")
    if firing.atmosphere:
        parts.append(firing.atmosphere)
    if firing.kiln:
        parts.append(firing.kiln)
    return " · ".join(parts)
