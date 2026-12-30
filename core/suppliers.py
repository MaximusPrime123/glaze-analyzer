"""
Suppliers for inventory: the shops the studio buys a material from.

One preferred supplier per inventory row -- the usual case is "I buy silica
from them", not a quote comparison. Deleting a supplier does not touch stock:
the link clears (ON DELETE SET NULL) and the row keeps its quantity.

No Qt and no UI strings here; ui/suppliers_dialog.py is the editor.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional


@dataclass
class Supplier:
    id: Optional[int]
    name: str
    notes: str = ""

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Supplier":
        return cls(id=row["id"], name=row["name"], notes=row["notes"])


def _clean(supplier: Supplier) -> None:
    """Trim the fields in place, and refuse a blank name."""
    name = (supplier.name or "").strip()
    if not name:
        raise ValueError("A supplier needs a name.")
    supplier.name = name
    supplier.notes = (supplier.notes or "").strip()


def list_suppliers(conn: sqlite3.Connection) -> list[Supplier]:
    rows = conn.execute("SELECT * FROM suppliers ORDER BY name COLLATE NOCASE").fetchall()
    return [Supplier.from_row(row) for row in rows]


def supplier_names(conn: sqlite3.Connection) -> dict[int, str]:
    """id -> name, for showing a stock row's supplier without a second query."""
    return {supplier.id: supplier.name for supplier in list_suppliers(conn)}


def add_supplier(conn: sqlite3.Connection, supplier: Supplier) -> int:
    _clean(supplier)
    try:
        cursor = conn.execute(
            "INSERT INTO suppliers (name, notes) VALUES (?, ?)", (supplier.name, supplier.notes)
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f'A supplier named "{supplier.name}" already exists.') from exc
    conn.commit()
    supplier.id = int(cursor.lastrowid)
    return supplier.id


def update_supplier(conn: sqlite3.Connection, supplier: Supplier) -> None:
    if supplier.id is None:
        raise ValueError("That supplier has not been saved yet.")
    _clean(supplier)
    try:
        cursor = conn.execute(
            "UPDATE suppliers SET name = ?, notes = ?, updated_at = datetime('now') WHERE id = ?",
            (supplier.name, supplier.notes, supplier.id),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f'A supplier named "{supplier.name}" already exists.') from exc
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError("That supplier is no longer in the database.")


def delete_supplier(conn: sqlite3.Connection, supplier_id: int) -> None:
    """Remove a supplier; stock rows that used it keep their quantity."""
    conn.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
    conn.commit()


def set_material_supplier(
    conn: sqlite3.Connection, material_id: int, supplier_id: Optional[int]
) -> None:
    """Point one inventory row at a supplier, or at none."""
    cursor = conn.execute(
        "UPDATE inventory SET supplier_id = ?, updated_at = datetime('now') WHERE material_id = ?",
        (supplier_id, material_id),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError("That material is not tracked in inventory.")
