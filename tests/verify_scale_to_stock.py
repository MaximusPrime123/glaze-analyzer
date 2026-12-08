"""
"Scale this batch to use up what I have left" validation suite.

Covers the pure math in ui.inventory_logic (scale_to_stock /
limiting_stock_plan) and the dialog + panel wiring on top of it. The point of
the feature is that the resulting batch really does consume the leftover stock
exactly, so the central checks are algebraic rather than cosmetic: the limiting
material's need at the new batch equals the quantity entered, and every other
row moved by the same factor.

Run: python tests/verify_scale_to_stock.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from core.models import InventoryItem, Material, list_inventory, upsert_inventory
from support import seeded_conn
from ui.inventory_logic import (
    MaterialNeed,
    compute_batch_needs,
    limiting_stock_plan,
    plan_summary,
    scale_to_stock,
)
from ui.recipe_editor_logic import RowState, GRAMS, PERCENT
from ui.scale_to_stock_dialog import ScaleToStockDialog
from ui.unit_conversion import convert
from ui_dialog_support import table_state

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
    else:
        FAIL.append(name + (f" -- {detail}" if detail else ""))


def close_to(a: float | None, b: float, tolerance: float = 1e-6) -> bool:
    return a is not None and abs(a - b) <= tolerance


def build_case():
    """Three base materials at 1000 g: Custer 500 g on hand, EPK 100 g, silica 2 lb."""
    custer = Material(id=1, name="Custer Feldspar")
    epk = Material(id=2, name="EPK Kaolin")
    silica = Material(id=3, name="Silica")
    materials = {1: custer, 2: epk, 3: silica}
    rows = [
        RowState(material_id=1, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=2, material_name="EPK Kaolin", amount=20.0),
        RowState(material_id=3, material_name="Silica", amount=40.0),
    ]
    inventory = {
        1: InventoryItem(id=1, material_id=1, quantity=500.0, unit="g"),
        2: InventoryItem(id=2, material_id=2, quantity=100.0, unit="g"),
        3: InventoryItem(id=3, material_id=3, quantity=2.0, unit="lb"),
    }
    needs, notes = compute_batch_needs(rows, PERCENT, 1000.0, materials, inventory)
    return materials, rows, inventory, needs, notes


def run() -> bool:
    materials, rows, inventory, needs, notes = build_case()

    # ===================================================================
    # scale_to_stock -- the core promise
    # ===================================================================
    print("== scale_to_stock ==")

    check("needs were computed for all three materials", len(needs) == 3, str(notes))
    custer_need = next(n for n in needs if n.material_id == 1)
    check("Custer needs 400 g at a 1000 g batch", close_to(custer_need.needed_g, 400.0))

    plan = scale_to_stock(needs, 1, 500.0, 1000.0)
    check("a plan is produced for a percent recipe", plan is not None)
    check("factor is stock / current need", close_to(plan.factor, 1.25))
    check("new batch weight is batch * factor", close_to(plan.batch_weight_g, 1250.0))
    limiting = next(s for s in plan.scaled if s.material_id == 1)
    check(
        "the chosen material's need at the new batch equals the stock exactly",
        close_to(limiting.needed_g, 500.0),
    )
    check(
        "every other row scaled by the same factor",
        close_to(next(s for s in plan.scaled if s.material_id == 2).needed_g, 250.0)
        and close_to(next(s for s in plan.scaled if s.material_id == 3).needed_g, 500.0),
    )
    check("the scaled base rows add up to the new batch", close_to(
        sum(s.needed_g for s in plan.scaled), 1250.0
    ))
    check(
        "a material that is still short after scaling is reported",
        [s.material_id for s in plan.shortfalls()] == [2],
        str([s.material_id for s in plan.shortfalls()]),
    )
    check(
        "scaling by the remaining stock of a different material gives its batch",
        close_to(scale_to_stock(needs, 2, 100.0, 1000.0).batch_weight_g, 500.0),
    )
    check(
        "batch weight converts to other units",
        close_to(plan.batch_weight_in("lb"), convert(1250.0, "g", "lb")),
    )
    check("an unknown unit returns None rather than a guess", plan.batch_weight_in("bag") is None)

    # Refusals
    check("grams recipes are refused", scale_to_stock(needs, 1, 500.0, 1000.0, GRAMS) is None)
    check("zero stock is refused", scale_to_stock(needs, 1, 0.0, 1000.0) is None)
    check("negative stock is refused", scale_to_stock(needs, 1, -5.0, 1000.0) is None)
    check("a material not in the recipe is refused", scale_to_stock(needs, 999, 500.0, 1000.0) is None)
    check("a non-positive batch is refused", scale_to_stock(needs, 1, 500.0, 0.0) is None)

    # ===================================================================
    # limiting_stock_plan
    # ===================================================================
    print("== limiting_stock_plan ==")

    limiting_need, limiting_plan = limiting_stock_plan(needs, inventory, 1000.0)
    check("the limiting material is the one with the smallest stock ratio", limiting_need is not None and limiting_need.material_id == 2)
    check("the limiting plan uses that material's stock exactly", limiting_plan is not None and close_to(limiting_plan.batch_weight_g, 500.0))
    check("the plan names the limiting material", limiting_plan.limiting_material_name == "EPK Kaolin")

    generous = {
        material_id: InventoryItem(id=material_id, material_id=material_id, quantity=10.0, unit="kg")
        for material_id in (1, 2, 3)
    }
    need_none, plan_none = limiting_stock_plan(needs, generous, 1000.0)
    check("nothing is limiting when everything is covered", need_none is None and plan_none is None)

    # A material with no inventory row counts as zero on hand: it is the
    # blocker, but there is no batch that uses "none" exactly.
    missing_stock = dict(inventory)
    missing_stock.pop(3)
    need_blocked, plan_blocked = limiting_stock_plan(needs, missing_stock, 1000.0)
    check("a material with no stock record blocks the batch", need_blocked is not None and need_blocked.material_id == 3)
    check("no plan is offered when the limiting stock is zero", plan_blocked is None)

    unconvertible = dict(inventory)
    unconvertible[2] = InventoryItem(id=2, material_id=2, quantity=1.0, unit="bag")
    need_skip, plan_skip = limiting_stock_plan(needs, unconvertible, 1000.0)
    # EPK's unit can't be read, so it cannot be named the limit; the other two
    # cover the batch, which leaves nothing limiting (rather than a wrong pick).
    check(
        "an unconvertible unit is never called the limit",
        need_skip is None and plan_skip is None,
        f"got {need_skip and need_skip.material_name}",
    )

    # Deterministic tie-breaking.
    tied = [
        MaterialNeed(10, "Zeta", 100.0, 50.0, "50 g", True, True, False, 50.0),
        MaterialNeed(11, "Alpha", 100.0, 50.0, "50 g", True, True, False, 50.0),
    ]
    tie_inventory = {
        10: InventoryItem(id=10, material_id=10, quantity=50.0, unit="g"),
        11: InventoryItem(id=11, material_id=11, quantity=50.0, unit="g"),
    }
    tie_need, _tie_plan = limiting_stock_plan(tied, tie_inventory, 1000.0)
    check("a tie is broken by material name", tie_need is not None and tie_need.material_name == "Alpha")
    check("grams recipes have no limiting plan", limiting_stock_plan(needs, inventory, 1000.0, GRAMS) == (None, None))

    check("plan_summary names the material and the batch", "EPK Kaolin" in plan_summary(limiting_plan))
    check("plan_summary of no plan says so", "No batch size" in plan_summary(None))

    # ===================================================================
    # Dialog
    # ===================================================================
    print("== ScaleToStockDialog ==")

    app = QApplication.instance() or QApplication([])

    dialog = ScaleToStockDialog(needs, inventory, 1000.0, PERCENT)
    check("the dialog defaults to the limiting material", dialog.selected_material_id == 2)
    check("the default amount is that material's on-hand quantity", close_to(dialog.use_up_spin.value(), 100.0))
    check("the preview states the new batch", "500" in dialog.preview_label.text(), dialog.preview_label.text())
    check("the preview can be accepted", dialog.chosen_plan is not None and close_to(dialog.chosen_plan.batch_weight_g, 500.0))
    check("every row is previewed", dialog.table.rowCount() == 3)

    dialog.show()
    app.processEvents()
    scale_layout = table_state(dialog.table)
    check(
        "the scale table keeps one-line rows with every cell readable",
        len(scale_layout["row_heights"]) == 1
        and scale_layout["visible_rows"] >= 3
        and scale_layout["cells"] == 12
        and scale_layout["tooltips"],
        str(scale_layout),
    )
    check(
        "the apply button is enabled when a plan exists",
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled(),
    )

    dialog.use_up_spin.setValue(200.0)
    check("changing the amount left changes the batch", close_to(dialog.current_plan().batch_weight_g, 1000.0))

    dialog.select_material(1)
    check("choosing a material updates the preview", close_to(dialog.current_plan().batch_weight_g, 1250.0))
    check("choosing a material loads its on-hand amount", close_to(dialog.use_up_spin.value(), 500.0))

    # Refusal state: grams recipe.
    grams_dialog = ScaleToStockDialog(needs, inventory, 1000.0, GRAMS)
    check("a grams recipe offers no plan", grams_dialog.current_plan() is None)
    check(
        "the refusal is explained",
        not grams_dialog.reason_label.isHidden()
        and "grams" in grams_dialog.reason_label.text().lower(),
    )
    check(
        "apply is disabled when there is no plan",
        not grams_dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled(),
    )

    zero_dialog = ScaleToStockDialog(needs, inventory, 1000.0, PERCENT)
    zero_dialog.use_up_spin.setValue(0.0)
    check("zero amount left offers no plan", zero_dialog.current_plan() is None and "Enter how much" in zero_dialog.reason_label.text())

    accepted = ScaleToStockDialog(needs, inventory, 1000.0, PERCENT)
    accepted._on_accept()
    check("accepting stores the chosen plan", accepted.chosen_plan is not None)
    check("accepting closes with Accepted", accepted.result() == QDialog.DialogCode.Accepted)

    # ===================================================================
    # Panel wiring
    # ===================================================================
    print("== InventoryPanel ==")

    from ui.inventory_panel import InventoryPanel
    from ui.materials_cache import MaterialsCache

    conn = seeded_conn("scale_to_stock")
    custer_row = next(m for m in MaterialsCache(conn).as_dict().values() if m.name == "Custer Feldspar")
    epk_row = next(m for m in MaterialsCache(conn).as_dict().values() if m.name == "EPK Kaolin")
    silica_row = next(m for m in MaterialsCache(conn).as_dict().values() if m.name == "Silica")

    panel_rows = [
        RowState(material_id=custer_row.id, material_name=custer_row.name, amount=40.0),
        RowState(material_id=epk_row.id, material_name=epk_row.name, amount=20.0),
        RowState(material_id=silica_row.id, material_name=silica_row.name, amount=40.0),
    ]
    for row, quantity in ((custer_row, 500.0), (epk_row, 100.0), (silica_row, 907.0)):
        upsert_inventory(conn, row.id, quantity, "g")

    panel = InventoryPanel(conn, MaterialsCache(conn))
    emitted: list[tuple[float, str]] = []
    panel.batchWeightSuggested.connect(lambda value, unit: emitted.append((value, unit)))
    panel.refresh(panel_rows, PERCENT)

    check("the panel names the limiting material", "EPK Kaolin" in panel.limit_label.text(), panel.limit_label.text())
    check("the scale button is available for a percent recipe", panel.scale_btn.isEnabled())

    panel_need, panel_plan = limiting_stock_plan(
        panel._last_needs,
        {item.material_id: item for item in list_inventory(conn)},
        1000.0,
    )
    check("the panel computed a limiting plan", panel_plan is not None)

    panel.batch_unit_combo.setCurrentText("lb")
    panel.apply_scale_plan(panel_plan)
    check("applying emits the chosen batch", len(emitted) == 1, str(emitted))
    expected_lb = convert(panel_plan.batch_weight_g, "g", "lb")
    check("the signal carries the panel's unit", emitted and emitted[0][1] == "lb")
    check("the signal's value is the converted batch", emitted and close_to(emitted[0][0], expected_lb))
    check(
        "the panel's own batch control follows",
        abs(panel.batch_size_spin.value() - expected_lb) <= 0.05,  # spin shows 1 decimal
        f"spin={panel.batch_size_spin.value()} expected={expected_lb}",
    )

    panel.refresh(panel_rows, GRAMS)
    check("the scale button is disabled for a grams recipe", not panel.scale_btn.isEnabled())
    check("no limiting hint is shown for a grams recipe", panel.limit_label.isHidden())

    panel._set_empty_state("nothing here")
    check("an empty recipe disables the scale button", not panel.scale_btn.isEnabled())

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
