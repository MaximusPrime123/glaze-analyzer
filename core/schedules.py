"""
Saved kiln schedules: named ramp/hold programs the studio reuses.

A firing test and a kiln load each keep the schedule they actually ran, but
before this the same program had to be retyped for every firing. A
`kiln_schedules` row is the reusable copy: name, kind (bisque, glaze, custom),
notes and the same JSON step list the firing dialogs already use.

The step rules live in `core.schedule_steps` (no Qt, no database), so this
module only adds storage and the name rules. Every write validates before it
touches the table; a refused save leaves the existing row unchanged.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from core.schedule_steps import normalize_schedule, schedule_summary, validate_schedule


@dataclass
class KilnSchedule:
    """One saved ramp/hold program."""

    id: Optional[int]
    name: str
    kind: str = ""
    notes: str = ""
    steps: list[dict] = field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "KilnSchedule":
        return KilnSchedule(
            id=row["id"],
            name=row["name"],
            kind=row["kind"] or "",
            notes=row["notes"] or "",
            steps=json.loads(row["steps_json"] or "[]"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


def _clean_name(name: str) -> str:
    return str(name or "").strip()


def _name_taken(conn: sqlite3.Connection, name: str, exclude_id: Optional[int] = None) -> bool:
    """Case-insensitive lookup: two schedules differing only in case would
    read as the same program in the picker."""
    sql = "SELECT 1 FROM kiln_schedules WHERE name = ? COLLATE NOCASE"
    params: list = [name]
    if exclude_id is not None:
        sql += " AND id != ?"
        params.append(exclude_id)
    return conn.execute(sql, params).fetchone() is not None


def _validated(name: str, steps) -> tuple[str, list[dict]]:
    """The cleaned name and normalized steps, or a ValueError to show."""
    cleaned = _clean_name(name)
    if not cleaned:
        raise ValueError("Enter a name for this schedule.")
    if not steps:
        raise ValueError("Add at least one ramp step.")
    problems = validate_schedule(steps)
    if problems:
        raise ValueError("\n".join(problems))
    return cleaned, normalize_schedule(steps)


def list_schedules(conn: sqlite3.Connection) -> list[KilnSchedule]:
    """Every saved schedule, alphabetical (case-insensitive)."""
    rows = conn.execute(
        "SELECT * FROM kiln_schedules ORDER BY name COLLATE NOCASE ASC, id ASC"
    ).fetchall()
    return [KilnSchedule.from_row(row) for row in rows]


def get_schedule(conn: sqlite3.Connection, schedule_id: int) -> Optional[KilnSchedule]:
    row = conn.execute(
        "SELECT * FROM kiln_schedules WHERE id = ?", (schedule_id,)
    ).fetchone()
    return KilnSchedule.from_row(row) if row else None


def add_schedule(conn: sqlite3.Connection, schedule: KilnSchedule) -> int:
    name, steps = _validated(schedule.name, schedule.steps)
    if _name_taken(conn, name):
        raise ValueError(f'A schedule called "{name}" already exists.')
    cursor = conn.execute(
        """
        INSERT INTO kiln_schedules (name, kind, notes, steps_json)
        VALUES (?, ?, ?, ?)
        """,
        (name, str(schedule.kind or "").strip(), str(schedule.notes or "").strip(), json.dumps(steps)),
    )
    conn.commit()
    return int(cursor.lastrowid)


def update_schedule(conn: sqlite3.Connection, schedule: KilnSchedule) -> None:
    if schedule.id is None:
        raise ValueError("KilnSchedule.id is required to update a saved schedule.")
    name, steps = _validated(schedule.name, schedule.steps)
    if _name_taken(conn, name, exclude_id=schedule.id):
        raise ValueError(f'A schedule called "{name}" already exists.')
    cursor = conn.execute(
        """
        UPDATE kiln_schedules SET
            name = ?, kind = ?, notes = ?, steps_json = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (
            name,
            str(schedule.kind or "").strip(),
            str(schedule.notes or "").strip(),
            json.dumps(steps),
            schedule.id,
        ),
    )
    if cursor.rowcount == 0:
        raise ValueError("That schedule no longer exists.")
    conn.commit()


def delete_schedule(conn: sqlite3.Connection, schedule_id: int) -> None:
    conn.execute("DELETE FROM kiln_schedules WHERE id = ?", (schedule_id,))
    conn.commit()


_COPY_SUFFIX = re.compile(r" \(copy(?: \d+)?\)$")


def _unused_copy_name(conn: sqlite3.Connection, base: str) -> str:
    """'X' -> 'X (copy)', then 'X (copy 2)', without stacking suffixes."""
    base = _COPY_SUFFIX.sub("", base.strip()) or "Schedule"
    candidate = f"{base} (copy)"
    number = 2
    while _name_taken(conn, candidate):
        candidate = f"{base} (copy {number})"
        number += 1
    return candidate


def duplicate_schedule(
    conn: sqlite3.Connection, schedule_id: int, name: Optional[str] = None
) -> int:
    """Copy a saved schedule. A missing name gets a collision-free "(copy)"."""
    original = get_schedule(conn, schedule_id)
    if original is None:
        raise ValueError("That schedule no longer exists.")
    if name is None:
        copy_name = _unused_copy_name(conn, original.name)
    else:
        copy_name = _clean_name(name)
        if not copy_name:
            raise ValueError("Enter a name for the copy.")
        if _name_taken(conn, copy_name):
            raise ValueError(f'A schedule called "{copy_name}" already exists.')
    return add_schedule(
        conn,
        KilnSchedule(
            id=None,
            name=copy_name,
            kind=original.kind,
            notes=original.notes,
            steps=list(original.steps),
        ),
    )


def format_schedule(schedule: KilnSchedule) -> str:
    """The one-line program summary used in the picker and the list."""
    return schedule_summary(schedule.steps)
