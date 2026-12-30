"""
Stock ledger UI: history, purchases, batch reasons, and the unexplained-
balance warning.

Why this suite exists: the ledger only earns trust if the screens write to it
and show it. A purchase must record WHY the balance moved (and at what price),
a batch deduction must name itself, and a balance no movement explains must be
surfaced instead of quietly believed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QMessageBox

from support import seeded_conn

from core.inventory_ledger import Movement, inventory_history, record_movement, record_purchase, reconcile
from core.models import get_inventory_item, list_inventory, list_materials, upsert_inventory
from ui.inventory_history_dialog import InventoryHistoryDialog
from ui.inventory_logic import history_rows
from ui.inventory_panel import InventoryPanel
from ui.inventory_screen import InventoryScreen
from ui.materials_cache import MaterialsCache
from ui.purchase_dialog import PurchaseStockDialog
from ui.unit_conversion import convert
from ui.recipe_editor_logic import PERCENT, RowState
from ui_dialog_support import table_state

app = QApplication.instance() or QApplication([])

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


def _movement(mid: int, delta: float, reason: str, unit: str = "lb", note: str = "") -> Movement:
    return Movement(
        id=mid,
        material_id=1,
        delta=delta,
        unit=unit,
        reason=reason,
        note=note,
        created_at="2026-01-01 00:00:00",
    )


print("== history rows carry a running balance ==")
rows = history_rows([
    _movement(2, -12.5, "mixed", note="Cone 6 batch"),
    _movement(1, 50.0, "purchase"),
])
check("newest movement is first", rows[0].movement.id == 2, str([r.movement.id for r in rows]))
check("the newest balance is the total", rows[0].balance_after == 37.5, str(rows[0].balance_after))
check("the older balance is the running total up to it", rows[1].balance_after == 50.0, str(rows[1].balance_after))
check("reasons are shown in words", rows[0].reason_label == "Batch mixed", rows[0].reason_label)
truncated = history_rows([_movement(2, -12.5, "mixed")], truncated=True)
check("a truncated window withholds balances", truncated[0].balance_after is None, str(truncated[0].balance_after))

print("== the history dialog explains the balance ==")
conn = seeded_conn("inventory_ui")
try:
    cache = MaterialsCache(conn)
    materials = {m.name: m for m in cache.as_dict().values()}
    custer = materials["Custer Feldspar"]
    epk = materials["EPK Kaolin"]
    silica = materials["Silica"]
    whiting = materials["Whiting"]

    record_purchase(conn, custer.id, 50.0, "lb", cost_per_unit=2.5, note="50 lb bag")
    record_movement(conn, custer.id, -12.5, "lb", "mixed", "Cone 6 batch")
    dialog = InventoryHistoryDialog(conn, custer.id, custer.name)
    check("one row per movement", dialog.table.rowCount() == 2, str(dialog.table.rowCount()))
    check(
        "the newest row shows the balance left",
        dialog.table.item(0, 2).text() == "37.5 lb",
        dialog.table.item(0, 2).text(),
    )
    check(
        "the deduction is named as a batch",
        dialog.table.item(0, 3).text() == "Batch mixed",
        dialog.table.item(0, 3).text(),
    )
    check(
        "an explained balance says so",
        "explained by 2 recorded movements" in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )

    dialog.show()
    app.processEvents()
    history_layout = table_state(dialog.table)
    dialog.close()
    check(
        "the history table keeps one-line rows with every cell readable",
        len(history_layout["row_heights"]) == 1
        and history_layout["visible_rows"] >= 2
        and history_layout["cells"] == 10
        and history_layout["tooltips"],
        str(history_layout),
    )

    # A hand edit (the Inventory screen still writes the number only) must be
    # reported rather than hidden. Checked on its own database so the panel
    # section below still starts from a reconciled ledger.
    edit_conn = seeded_conn("inventory_ui_edit")
    try:
        record_purchase(edit_conn, custer.id, 50.0, "lb", 2.5, "50 lb bag")
        record_movement(edit_conn, custer.id, -12.5, "lb", "mixed", "Cone 6 batch")
        upsert_inventory(edit_conn, custer.id, 40.0, "lb", None)
        mismatch_dialog = InventoryHistoryDialog(edit_conn, custer.id, custer.name)
        check(
            "a balance with no matching movements is called out",
            "no recorded reason" in mismatch_dialog.summary_label.text(),
            mismatch_dialog.summary_label.text(),
        )
        check(
            "the mismatch shows both numbers",
            "40" in mismatch_dialog.summary_label.text()
            and "37.5" in mismatch_dialog.summary_label.text(),
            mismatch_dialog.summary_label.text(),
        )
    finally:
        edit_conn.close()

    untouched = InventoryHistoryDialog(conn, silica.id, silica.name)
    check(
        "a material with no movements says so",
        "No movements recorded yet" in untouched.summary_label.text(),
        untouched.summary_label.text(),
    )

    print("== a purchase records why and what it cost ==")
    purchase = PurchaseStockDialog(conn, whiting.id, whiting.name)
    check("an untracked material can pick a unit", purchase.unit() == "lb", purchase.unit())
    purchase.quantity_spin.setValue(5.0)
    purchase.cost_enabled.setChecked(True)
    purchase.cost_spin.setValue(3.2)
    purchase.note_edit.setText("5 lb tub")
    purchase._on_accept()
    item = get_inventory_item(conn, whiting.id)
    check("the purchase adds stock", item is not None and item.quantity == 5.0, str(item))
    check("the dialog reports that it recorded", purchase.recorded, "")
    from core.models import get_material

    check(
        "the price paid becomes the material cost",
        get_material(conn, whiting.id).cost_per_unit == 3.2,
        str(get_material(conn, whiting.id).cost_per_unit),
    )
    history = inventory_history(conn, whiting.id)
    check("the movement is a purchase", history and history[0].reason == "purchase", str(history))
    check("the movement keeps the note", history and history[0].note == "5 lb tub", str(history))

    fixed = PurchaseStockDialog(conn, custer.id, custer.name, unit="lb")
    check("a tracked material's unit is fixed", fixed.unit() == "lb", fixed.unit())
    check(
        "the fixed unit is shown, not offered as a choice",
        fixed._unit_combo is None and "lb" in fixed.unit_widget.text(),
        fixed.unit_widget.text() if hasattr(fixed.unit_widget, "text") else "",
    )

    with patch.object(QMessageBox, "information") as info:
        empty_purchase = PurchaseStockDialog(conn, epk.id, epk.name, unit="g")
        empty_purchase.quantity_spin.setValue(0.0)
        empty_purchase._on_accept()
        check("a zero purchase is refused", not empty_purchase.recorded and info.called, "")
    check(
        "a refused purchase writes no movement",
        len(inventory_history(conn, epk.id)) == 0,
        str(len(inventory_history(conn, epk.id))),
    )

    print("== the panel records batches and surfaces mismatches ==")
    # Custer is already tracked in lb from the history section, and the ledger
    # refuses to mix units, so each setup purchase uses its own row's unit.
    for material, quantity, unit in (
        (custer, 20.0, "lb"),
        (epk, 100.0, "g"),
        (silica, 907.0, "g"),
    ):
        record_purchase(conn, material.id, quantity, unit, None, "setup")
    panel_rows = [
        RowState(material_id=custer.id, material_name=custer.name, amount=40.0),
        RowState(material_id=epk.id, material_name=epk.name, amount=20.0),
        RowState(material_id=silica.id, material_name=silica.name, amount=40.0),
    ]
    panel = InventoryPanel(conn, cache)
    panel.set_recipe_context("Celadon")
    panel.refresh(panel_rows, PERCENT)

    check("the first need is selected for the stock actions", panel._selected_need() is not None, "")
    check("the history action is available", panel.stock_history_btn.isEnabled(), "")
    check("the add-stock action is available", panel.add_stock_btn.isEnabled(), "")
    panel.needs_table.selectRow(1)
    check(
        "selecting a row targets that material",
        panel._selected_need().material_name == epk.name,
        str(panel._selected_need()),
    )
    check("a clean ledger shows no warning", panel.reconcile_label.isHidden(), "")

    panel.resize(760, 560)
    panel.show()
    app.processEvents()
    needs_layout = table_state(panel.needs_table)
    panel.close()
    check(
        "the needs table keeps one-line rows with every cell readable",
        len(needs_layout["row_heights"]) == 1
        and needs_layout["visible_rows"] >= 3
        and needs_layout["cells"] == 12
        and needs_layout["tooltips_present"],
        str(needs_layout),
    )

    before = get_inventory_item(conn, custer.id).quantity
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        panel._on_deduct_clicked()
    after = get_inventory_item(conn, custer.id).quantity
    check("the batch was deducted", after < before, f"{before} -> {after}")
    newest = inventory_history(conn, custer.id)[0]
    check("the deduction is recorded as a batch", newest.reason == "mixed", newest.reason)
    check(
        "the deduction names the recipe",
        "Celadon" in newest.note,
        newest.note,
    )
    check("a recorded deduction stays reconciled", reconcile(conn) == [], str(reconcile(conn)))

    print("== one material on two rows shows one summed need ==")
    untracked = next(
        material
        for material in cache.as_dict().values()
        if get_inventory_item(conn, material.id) is None
    )
    doubled = [
        RowState(material_id=untracked.id, material_name=untracked.name, amount=50.0),
        RowState(material_id=untracked.id, material_name=untracked.name, amount=50.0),
    ]
    panel.refresh(doubled, PERCENT)
    check(
        "two rows of one material make one needs row",
        panel.needs_table.rowCount() == 1,
        str(panel.needs_table.rowCount()),
    )
    check(
        "the needs row carries the summed amount",
        panel.needs_table.item(0, 1).text() == "1,000.0 g",
        panel.needs_table.item(0, 1).text(),
    )
    check(
        "the need reports the full summed shortfall",
        "short 1,000.0 g" in panel.needs_table.item(0, 3).text(),
        panel.needs_table.item(0, 3).text(),
    )
    check(
        "the shopping list shows one summed line",
        panel.shopping_table.rowCount() == 1
        and panel.shopping_table.item(0, 1).text() == "1,000.0 g",
        f"rows={panel.shopping_table.rowCount()} "
        + (
            panel.shopping_table.item(0, 1).text()
            if panel.shopping_table.rowCount()
            else ""
        ),
    )

    doubled_custer = [
        RowState(material_id=custer.id, material_name=custer.name, amount=50.0),
        RowState(material_id=custer.id, material_name=custer.name, amount=50.0),
    ]
    panel.refresh(doubled_custer, PERCENT)
    before_doubled = get_inventory_item(conn, custer.id).quantity
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        panel._on_deduct_clicked()
    after_doubled = get_inventory_item(conn, custer.id).quantity
    expected_drop = convert(1000.0, "g", "lb")
    check(
        "the deduction takes the summed amount once",
        expected_drop is not None
        and abs((before_doubled - after_doubled) - expected_drop) < 1e-3,
        f"{before_doubled} -> {after_doubled}, expected drop {expected_drop}",
    )

    # Simulate the Inventory screen's number-only edit.
    upsert_inventory(conn, silica.id, 900.0, "g", None)
    panel.refresh(panel_rows, PERCENT)
    # isVisible() is False for any widget whose window was never shown (these
    # run offscreen), so the explicit hidden flag is what the UI actually sets.
    check(
        "an unexplained balance raises the warning",
        not panel.reconcile_label.isHidden(),
        panel.reconcile_label.text(),
    )
    check(
        "the warning counts the material",
        "1 material" in panel.reconcile_label.text(),
        f"{panel.reconcile_label.text()} / {reconcile(conn)}",
    )
    check("the details action appears", not panel.reconcile_details_btn.isHidden(), "")
    with patch.object(QMessageBox, "information") as info:
        panel._on_reconcile_details()
        detail_text = info.call_args[0][2] if info.called else ""
    check("the details name the material", "Silica" in detail_text, detail_text)
    check("the details explain why it happens", "Inventory screen" in detail_text, detail_text)

    panel.refresh([], PERCENT)
    check(
        "the stock audit survives an empty recipe",
        not panel.reconcile_label.isHidden(),
        panel.reconcile_label.text(),
    )

    print("== the inventory screen keeps one line per material ==")
    screen = InventoryScreen(conn, cache)
    screen.resize(760, 500)
    screen.show()
    app.processEvents()
    screen_layout = table_state(screen.table)
    screen.close()
    check(
        "the inventory table keeps one-line rows with every material readable",
        screen.table.rowCount() > 0
        and len(screen_layout["row_heights"]) == 1
        and not screen.table.wordWrap()
        and screen_layout["tooltips"],
        str(screen_layout),
    )

    print("== adding stock clears the chosen material ==")
    add_screen = InventoryScreen(conn, cache)
    add_screen.new_material_field.select_material(untracked)
    add_screen.new_quantity_spin.setValue(2.0)
    add_screen._on_add_clicked()
    check(
        "the added material becomes a stock row",
        get_inventory_item(conn, untracked.id) is not None,
        str(untracked.name),
    )
    check(
        "the add form clears the chosen material",
        add_screen.new_material_field.current_material_id() is None
        and add_screen.new_material_field.current_text() == "",
        f"id={add_screen.new_material_field.current_material_id()} "
        f"text={add_screen.new_material_field.current_text()!r}",
    )
    with patch.object(QMessageBox, "information") as info:
        add_screen._on_add_clicked()
    check(
        "a second Add with the cleared form asks for a material",
        info.called and info.call_args.args[1] == "Pick a material",
        str(info.call_args),
    )
    add_screen.close()
    app.processEvents()
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)
