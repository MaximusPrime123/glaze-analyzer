"""
The stock ledger: an append-only explanation of `inventory.quantity`.

`inventory` keeps one mutable number per material, which is cheap to read but
answers no questions: a batch deduction and a typo look identical, and a
reorder threshold can't tell "bought 50 lb" from "corrected the count". Every
write now records a movement as well, so the balance has a history and a
reason. `inventory.quantity` stays the balance (the rest of the app already
reads it); this table is the provenance.

Units are enforced per material rather than converted: silently mixing lb and
kg into one balance is worse than refusing, and the app has no density or
packing assumptions that would make conversion honest.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

REASONS: tuple[str, ...] = ("opening", "purchase", "mixed", "adjustment", "correction")


@dataclass
class Movement:
    id: int
    material_id: int
    delta: float
    unit: str
    reason: str
    note: str
    created_at: str


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def _current(conn: sqlite3.Connection, material_id: int) -> tuple[float, str] | None:
    row = conn.execute(
        "SELECT quantity, unit FROM inventory WHERE material_id = ?", (material_id,)
    ).fetchone()
    return (row["quantity"], row["unit"]) if row else None


def _record_movement_in_transaction(
    conn: sqlite3.Connection,
    material_id: int,
    delta: float,
    unit: str,
    reason: str,
    note: str,
) -> int:
    """Write one movement and its balance change inside the caller's transaction."""
    current = _current(conn, material_id)
    if current is not None and current[1] != unit:
        raise ValueError(
            f"Material {material_id} is tracked in {current[1]}, not {unit} -- "
            "convert the amount before recording it."
        )
    cursor = conn.execute(
        """
        INSERT INTO inventory_movements (material_id, delta, unit, reason, note)
        VALUES (?, ?, ?, ?, ?)
        """,
        (material_id, delta, unit, reason, note),
    )
    movement_id = int(cursor.lastrowid)
    # Deliberately not an INSERT ... ON CONFLICT upsert: SQLite runs a
    # BEFORE INSERT trigger before it resolves the conflict, so the inventory
    # non-negative trigger would see the raw negative delta and reject a
    # perfectly valid deduction. Existing rows take the UPDATE path, where the
    # trigger sees the resulting balance.
    if current is None:
        if delta < 0:
            raise ValueError(
                f"Material {material_id} has no stock record, so it cannot be deducted from."
            )
        conn.execute(
            "INSERT INTO inventory (material_id, quantity, unit, updated_at) VALUES (?, ?, ?, datetime('now'))",
            (material_id, delta, unit),
        )
    else:
        conn.execute(
            "UPDATE inventory SET quantity = quantity + ?, unit = ?, updated_at = datetime('now') WHERE material_id = ?",
            (delta, unit, material_id),
        )
    return movement_id


def record_movement(
    conn: sqlite3.Connection,
    material_id: int,
    delta: float,
    unit: str,
    reason: str = "adjustment",
    note: str = "",
) -> int:
    """Apply `delta` to a material's stock and log why; returns the movement id.

    Refuses a unit that differs from the balance's own unit. The inventory
    triggers refuse a negative balance, so a deduction larger than what is on
    hand raises sqlite3.IntegrityError rather than going negative -- callers
    that want to clamp must do so before calling.
    """
    with _transaction(conn):
        return _record_movement_in_transaction(
            conn, material_id, delta, unit, reason, note
        )


def record_purchase(
    conn: sqlite3.Connection,
    material_id: int,
    quantity: float,
    unit: str,
    cost_per_unit: float | None = None,
    note: str = "",
) -> int:
    """Record stock arriving, optionally at the price actually paid.

    A recorded purchase price becomes the material's current cost, which is
    what the batch-cost estimate uses -- so cost tracks what was paid rather
    than a number remembered from setup. The stock change and the cost update
    commit together.
    """
    if quantity <= 0:
        raise ValueError("A purchase quantity must be greater than 0")
    with _transaction(conn):
        movement_id = _record_movement_in_transaction(
            conn, material_id, quantity, unit, "purchase", note
        )
        if cost_per_unit is not None and cost_per_unit >= 0:
            conn.execute(
                "UPDATE materials SET cost_per_unit = ?, cost_unit = ? WHERE id = ?",
                (cost_per_unit, unit, material_id),
            )
    return movement_id


def record_stock_edit(
    conn: sqlite3.Connection,
    material_id: int,
    quantity: float,
    unit: str,
    reorder_threshold: float | None = None,
    reason: str = "adjustment",
    note: str = "",
) -> float | None:
    """Set an absolute balance (creating the stock row if needed) and log the delta.

    The Inventory screen and "Receive stock" already know the new absolute
    quantity; routing them here keeps the audit trail complete so their edits
    don't show up later as unexplained differences. Returns the logged delta,
    or None when nothing changed. A unit change is logged as a reset movement
    in the new unit that sets the balance again: the old and new numbers are
    not comparable, and pretending they were would corrupt the balance. The
    balance and its movement commit together.
    """
    current = _current(conn, material_id)
    movement_unit = unit
    if current is None:
        delta: float | None = float(quantity)
    elif current[1] != unit:
        delta = float(quantity)
        note = (note + " " if note else "") + f"Unit changed from {current[1]} to {unit}."
    else:
        delta = float(quantity) - float(current[0])

    with _transaction(conn):
        conn.execute(
            """
            INSERT INTO inventory (material_id, quantity, unit, reorder_threshold, updated_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            ON CONFLICT(material_id) DO UPDATE SET
                quantity = excluded.quantity,
                unit = excluded.unit,
                reorder_threshold = excluded.reorder_threshold,
                updated_at = excluded.updated_at
            """,
            (material_id, quantity, unit, reorder_threshold),
        )
        if delta == 0.0 and current is not None and current[1] == unit:
            return None
        conn.execute(
            """
            INSERT INTO inventory_movements (material_id, delta, unit, reason, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (material_id, delta or 0.0, movement_unit, reason, note),
        )
    return delta


def inventory_history(
    conn: sqlite3.Connection, material_id: int, limit: int = 200
) -> list[Movement]:
    rows = conn.execute(
        """
        SELECT * FROM inventory_movements
        WHERE material_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (material_id, limit),
    ).fetchall()
    return [
        Movement(
            id=row["id"],
            material_id=row["material_id"],
            delta=row["delta"],
            unit=row["unit"],
            reason=row["reason"],
            note=row["note"],
            created_at=row["created_at"],
        )
        for row in rows
    ]


def _current_epoch_total(conn: sqlite3.Connection, material_id: int) -> float | None:
    """Sum movements since the last unit change, in the balance's own unit.

    A unit change writes a reset movement with the new balance in the new
    unit. Earlier movements are in the old unit and are not comparable, so
    the ledger total starts at the first movement after the last movement in
    another unit.
    """
    rows = conn.execute(
        "SELECT delta, unit FROM inventory_movements WHERE material_id = ? ORDER BY id",
        (material_id,),
    ).fetchall()
    if not rows:
        return None
    current = _current(conn, material_id)
    current_unit = current[1] if current is not None else rows[-1]["unit"]
    start = 0
    for index, row in enumerate(rows):
        if row["unit"] != current_unit:
            start = index + 1
    return sum(float(row["delta"]) for row in rows[start:] if row["unit"] == current_unit)


def ledger_balance(conn: sqlite3.Connection, material_id: int) -> float | None:
    """What the movements say the balance is; None when there are none."""
    return _current_epoch_total(conn, material_id)


def reconcile(conn: sqlite3.Connection) -> list[tuple[int, float, float]]:
    """(material_id, stored balance, ledger total) for every mismatch.

    An empty list means every tracked balance is explained by its history.
    Since `set_inventory_quantities` and `record_movement` write both sides
    together this should stay empty; it is here so a hand-edited database, an
    older backup, or a future bug can be reported instead of trusted.
    """
    mismatches: list[tuple[int, float, float]] = []
    rows = conn.execute(
        "SELECT material_id, quantity FROM inventory ORDER BY material_id"
    ).fetchall()
    for row in rows:
        ledger = _current_epoch_total(conn, int(row["material_id"]))
        ledger = 0.0 if ledger is None else ledger
        if abs(float(row["quantity"]) - ledger) > 1e-6:
            mismatches.append((int(row["material_id"]), float(row["quantity"]), ledger))
    return mismatches
