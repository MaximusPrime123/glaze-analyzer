"""
What to buy: the inventory rows at or below their reorder point.

The threshold and the stock number were already stored; this turns them into
a buying line with a supplier name, so the answer to "what should I order?"
does not mean reading the whole inventory table.

No Qt: ui/buy_list_dialog.py shows these lines.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable

from core.models import list_low_stock
from core.suppliers import supplier_names


@dataclass(frozen=True)
class BuyLine:
    material_name: str
    on_hand: float
    unit: str
    reorder_at: float
    buy_at_least: float
    supplier: str = ""


def buy_lines(conn: sqlite3.Connection) -> list[BuyLine]:
    """One line per row at or below its reorder point, in material order.

    `buy_at_least` is how far below the threshold the row sits, which is the
    amount that brings it back to the reorder point -- not a guess at a bag
    size. A supplier that was never set prints blank rather than inventing one.
    """
    names = supplier_names(conn)
    lines = []
    for item in list_low_stock(conn):
        reorder_at = float(item.reorder_threshold or 0.0)
        lines.append(
            BuyLine(
                material_name=item.material_name or f"Material {item.material_id}",
                on_hand=item.quantity,
                unit=item.unit,
                reorder_at=reorder_at,
                buy_at_least=round(max(reorder_at - item.quantity, 0.0), 2),
                supplier=names.get(item.supplier_id, ""),
            )
        )
    return lines


def without_supplier(lines: Iterable[BuyLine]) -> int:
    """How many lines have no supplier -- the dialog names this, not hides it."""
    return sum(1 for line in lines if not line.supplier)
