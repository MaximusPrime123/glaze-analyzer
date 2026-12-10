"""
Suppliers and reorder points: who to buy from, and what to buy next.

Why this suite exists: the reorder threshold already existed but nothing
answered "what should I order?". The new parts are the supplier records, the
link from a stock row to one, and the buy list built from both. The risk is a
deleted supplier taking stock with it, or a buy line that invents a supplier.

Run: python tests/verify_suppliers.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from core.database import SCHEMA_VERSION, get_connection
from core.export import shopping_list_html, shopping_list_text
from core.models import (
    get_inventory_item,
    get_material_by_name,
    list_inventory,
    list_low_stock,
    upsert_inventory,
)
from core.reorder import buy_lines, without_supplier
from core.suppliers import (
    Supplier,
    add_supplier,
    delete_supplier,
    list_suppliers,
    set_material_supplier,
    supplier_names,
    update_supplier,
)

from support import seeded_conn

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def expect_error(name: str, action, message_part: str = "") -> None:
    try:
        action()
    except ValueError as exc:
        check(name, message_part.lower() in str(exc).lower(), str(exc))
    except Exception as exc:  # noqa: BLE001 - the type is the point
        check(name, False, f"{type(exc).__name__}: {exc}")
    else:
        check(name, False, "no error raised")


def run_core_checks() -> None:
    conn = seeded_conn("suppliers")
    print("== schema ==")
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    check("a fresh database has a suppliers table", "suppliers" in tables, str(sorted(tables)))
    check("the schema version covers suppliers", SCHEMA_VERSION >= 7, str(SCHEMA_VERSION))
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(inventory)")}
    check("an inventory row can name a supplier", "supplier_id" in columns, str(sorted(columns)))

    print("== supplier records ==")
    pottery = add_supplier(conn, Supplier(id=None, name="  Pottery Supply House  ", notes=" account 12 "))
    digitalfire = add_supplier(conn, Supplier(id=None, name="Digitalfire", notes=""))
    names = [supplier.name for supplier in list_suppliers(conn)]
    check("names are trimmed on save", "Pottery Supply House" in names, str(names))
    check("suppliers list by name", names == ["Digitalfire", "Pottery Supply House"], str(names))
    check("notes are trimmed too", list_suppliers(conn)[1].notes == "account 12")

    expect_error("a blank name is refused", lambda: add_supplier(conn, Supplier(id=None, name="  ")), "name")
    expect_error(
        "a duplicate name is refused",
        lambda: add_supplier(conn, Supplier(id=None, name="Digitalfire")),
        "already exists",
    )

    supplier = list_suppliers(conn)[0]
    supplier.name = "Digitalfire Reference"
    update_supplier(conn, supplier)
    check(
        "a rename sticks",
        any(s.name == "Digitalfire Reference" for s in list_suppliers(conn)),
        str([s.name for s in list_suppliers(conn)]),
    )
    expect_error(
        "a rename to an existing name is refused",
        lambda: update_supplier(conn, Supplier(id=supplier.id, name="Pottery Supply House")),
        "already exists",
    )
    expect_error(
        "a supplier that is gone cannot be saved",
        lambda: update_supplier(conn, Supplier(id=9999, name="Nobody")),
        "no longer",
    )

    print("== the link from stock to supplier ==")
    silica = get_material_by_name(conn, "Silica")
    upsert_inventory(conn, silica.id, quantity=4.0, unit="lb", reorder_threshold=10.0)
    set_material_supplier(conn, silica.id, pottery)
    item = get_inventory_item(conn, silica.id)
    check("the row points at the supplier", item.supplier_id == pottery, str(item.supplier_id))
    check("the row carries the supplier name", item.supplier_name == "Pottery Supply House", str(item.supplier_name))
    check("the name map agrees", supplier_names(conn)[pottery] == "Pottery Supply House")
    expect_error(
        "a material outside inventory cannot be given a supplier",
        lambda: set_material_supplier(conn, 99999, pottery),
        "not tracked",
    )

    print("== the buy list ==")
    lines = buy_lines(conn)
    check("a row below its reorder point is listed", len(lines) == 1, str(len(lines)))
    line = lines[0]
    check("the line names the material", line.material_name == "Silica", line.material_name)
    check("it shows what is on hand and the reorder point", (line.on_hand, line.reorder_at) == (4.0, 10.0), str(line))
    check("it says how much to buy to reach the point", line.buy_at_least == 6.0, str(line.buy_at_least))
    check("it names the supplier", line.supplier == "Pottery Supply House", line.supplier)
    check("no line is missing a supplier", without_supplier(lines) == 0)

    upsert_inventory(conn, silica.id, quantity=10.0, unit="lb", reorder_threshold=10.0)
    check("a row exactly at its reorder point is listed", len(buy_lines(conn)) == 1)
    upsert_inventory(conn, silica.id, quantity=11.0, unit="lb", reorder_threshold=10.0)
    check("a row above its reorder point is not", buy_lines(conn) == [])
    check("an empty buy list has no missing suppliers", without_supplier([]) == 0)

    upsert_inventory(conn, silica.id, quantity=1.0, unit="lb", reorder_threshold=5.0)
    set_material_supplier(conn, silica.id, None)
    check("a row with no supplier says so", buy_lines(conn)[0].supplier == "")
    check("and is counted", without_supplier(buy_lines(conn)) == 1)

    print("== deleting a supplier keeps the stock ==")
    set_material_supplier(conn, silica.id, pottery)
    delete_supplier(conn, pottery)
    kept = get_inventory_item(conn, silica.id)
    check("the stock row survives", kept is not None and kept.quantity == 1.0, str(kept))
    check("its supplier link is cleared", kept.supplier_id is None and kept.supplier_name is None)
    check("the other supplier is untouched", len(list_suppliers(conn)) == 1)


def run_shopping_list_checks() -> None:
    from ui.inventory_logic import MaterialNeed

    print("== the shopping list says who to order from ==")
    with_supplier = MaterialNeed(
        material_id=1,
        material_name="Silica",
        needed_g=800.0,
        on_hand_g=500.0,
        on_hand_display="500 g",
        has_inventory_record=True,
        unit_convertible=True,
        sufficient=False,
        shortfall_g=300.0,
        supplier="Pottery Supply House",
    )
    without = MaterialNeed(
        material_id=2,
        material_name="Whiting",
        needed_g=100.0,
        on_hand_g=0.0,
        on_hand_display="0 g",
        has_inventory_record=True,
        unit_convertible=True,
        sufficient=False,
        shortfall_g=100.0,
    )
    text = shopping_list_text([with_supplier, without])
    check(
        "the text names the supplier after the amount",
        "300 g to buy, from Pottery Supply House" in text,
        text,
    )
    check("a row with no supplier adds no 'from'", "Whiting: 100 g needed, 0 g on hand, 100 g to buy\n" in text, text)

    listing = shopping_list_html([with_supplier, without])
    check("the printed list has a From column", "<th>From</th>" in listing)
    check("it prints the supplier", "Pottery Supply House" in listing)
    check("an unset supplier prints a dash", "<td>\u2014</td>" in listing)
    check("the empty-list row spans the new column", "colspan='5'" in shopping_list_html([]))


def run_ui_checks() -> None:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        from ui.buy_list_dialog import BuyListDialog
        from ui.inventory_screen import InventoryScreen
        from ui.materials_cache import MaterialsCache
        from ui.suppliers_dialog import SuppliersDialog
    except Exception as exc:  # pragma: no cover - Qt missing
        check("the supplier dialogs import", False, str(exc))
        return

    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive

    conn = seeded_conn("suppliers_ui")
    cache = MaterialsCache(conn)
    silica = get_material_by_name(conn, "Silica")
    upsert_inventory(conn, silica.id, quantity=2.0, unit="lb", reorder_threshold=8.0)
    supplier_id = add_supplier(conn, Supplier(id=None, name="Pottery Supply House"))

    print("== the inventory screen ==")
    screen = InventoryScreen(conn, cache)
    combo = screen.table.cellWidget(0, screen.COL_SUPPLIER)
    check("the supplier column has a combo", combo is not None)
    check(
        "it lists the supplier plus a blank choice",
        combo.count() == 2 and combo.itemText(1) == "Pottery Supply House",
        str([combo.itemText(i) for i in range(combo.count())]),
    )
    combo.setCurrentIndex(1)
    check(
        "choosing a supplier saves it",
        get_inventory_item(conn, silica.id).supplier_id == supplier_id,
        str(get_inventory_item(conn, silica.id).supplier_id),
    )
    combo.setCurrentIndex(0)
    check("choosing the blank choice clears it", get_inventory_item(conn, silica.id).supplier_id is None)

    print("== the buy list dialog ==")
    set_material_supplier(conn, silica.id, supplier_id)
    dialog = BuyListDialog(conn)
    check("it lists the low row", dialog.table.rowCount() == 1, str(dialog.table.rowCount()))
    check(
        "it shows the amount to buy and the supplier",
        dialog.table.item(0, 3).text() == "6 lb" and dialog.table.item(0, 4).text() == "Pottery Supply House",
        str([dialog.table.item(0, c).text() for c in range(5)]),
    )
    check("the count line says one material", "1 material to buy" in dialog.count_label.text(), dialog.count_label.text())

    print("== the suppliers dialog ==")
    suppliers = SuppliersDialog(conn)
    suppliers.name_edit.setText("Digitalfire")
    suppliers.notes_edit.setText("reference site")
    suppliers._on_save()
    check("adding a supplier from the dialog works", len(list_suppliers(conn)) == 2)
    check("the form clears after a save", suppliers.name_edit.text() == "")

    suppliers._begin_edit(supplier_id)
    check("edit loads the row into the form", suppliers.name_edit.text() == "Pottery Supply House")
    suppliers.name_edit.setText("Pottery Supply Co")
    suppliers._on_save()
    check(
        "the rename is saved",
        any(s.name == "Pottery Supply Co" for s in list_suppliers(conn)),
        str([s.name for s in list_suppliers(conn)]),
    )

    with patch(
        "ui.suppliers_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        suppliers._on_delete(supplier_id, "Pottery Supply Co")
    check("deleting from the dialog works", len(list_suppliers(conn)) == 1)
    check(
        "the stock row is still there after the delete",
        get_inventory_item(conn, silica.id) is not None,
    )


def main() -> int:
    run_core_checks()
    run_shopping_list_checks()
    run_ui_checks()
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
