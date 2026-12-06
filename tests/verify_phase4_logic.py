"""
Phase 4 logic validation suite.

Covers the non-Qt parts of the inventory/shopping-list feature --
ui/unit_conversion.py and ui/inventory_logic.py -- the same way
verify_phase3_logic.py covers Phase 3's *_logic.py modules. All test
data here is synthetic (plain Material/InventoryItem/RowState objects
constructed in-line) rather than pulled from the real database, since
none of this logic touches sqlite -- it's pure functions over
dataclasses. The Qt widgets built on top of it (inventory_screen.py,
inventory_panel.py) need a real run of the app to confirm, same
disclaimer as Phase 3's widgets.

Run: python tests/verify_phase4_logic.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import Material, InventoryItem

from ui.unit_conversion import normalize_unit, convert
from ui.recipe_editor_logic import RowState, PERCENT, GRAMS
from ui.inventory_logic import (
    compute_batch_needs,
    deduction_plan,
    receive_plan,
    shopping_list_items,
    needs_review_items,
    estimate_batch_cost,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_material(id_, name, cost_per_unit=None, cost_unit="lb") -> Material:
    return Material(id=id_, name=name, cost_per_unit=cost_per_unit, cost_unit=cost_unit)


def run():
    # ===================================================================
    # unit_conversion
    # ===================================================================
    print("== unit_conversion ==")

    check("normalize_unit recognizes common spellings", normalize_unit("Pounds") == "lb")
    check("normalize_unit recognizes abbreviations", normalize_unit("kg") == "kg")
    check("normalize_unit rejects unknown units", normalize_unit("bag") is None)

    check("convert kg->g", convert(1, "kg", "g") == 1000.0)
    check("convert lb->g is the standard conversion factor", abs(convert(1, "lb", "g") - 453.59237) < 1e-6)
    check("convert g->g is identity", convert(250, "g", "g") == 250.0)
    check("convert round-trips lb->oz->lb", abs(convert(convert(5, "lb", "oz"), "oz", "lb") - 5.0) < 1e-9)
    check("convert returns None for an unrecognized unit", convert(5, "bag", "g") is None)

    # ===================================================================
    # inventory_logic.compute_batch_needs
    # ===================================================================
    print("== inventory_logic.compute_batch_needs ==")

    custer = make_material(1, "Custer Feldspar")
    epk = make_material(2, "EPK Kaolin")
    silica = make_material(3, "Silica")
    materials_by_id = {1: custer, 2: epk, 3: silica}

    percent_rows = [
        RowState(material_id=1, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=2, material_name="EPK Kaolin", amount=20.0),
        RowState(material_id=3, material_name="Silica", amount=40.0),
    ]

    # Plenty of custer (in lb), a little short on EPK (in g), none of silica.
    inventory = {
        1: InventoryItem(id=1, material_id=1, quantity=2.0, unit="lb"),  # 2 lb ~= 907.18 g
        2: InventoryItem(id=2, material_id=2, quantity=50.0, unit="g"),
    }

    needs, notes = compute_batch_needs(percent_rows, PERCENT, 1000.0, materials_by_id, inventory)
    check("compute_batch_needs (percent) resolves all 3 rows", len(needs) == 3, f"notes={notes}")
    check("compute_batch_needs (percent) has no blocking notes when batch size is set", notes == [])

    by_name = {n.material_name: n for n in needs}
    check("percent basis: 40% of 1000g batch needs 400g of Custer", abs(by_name["Custer Feldspar"].needed_g - 400.0) < 1e-9)
    check("percent basis: 20% of 1000g batch needs 200g of EPK", abs(by_name["EPK Kaolin"].needed_g - 200.0) < 1e-9)
    check("2 lb on hand (~907g) is enough for a 400g need", by_name["Custer Feldspar"].sufficient is True)
    check("50g on hand is NOT enough for a 200g EPK need", by_name["EPK Kaolin"].sufficient is False)
    check("EPK shortfall is needed minus on-hand", abs(by_name["EPK Kaolin"].shortfall_g - 150.0) < 1e-9)
    check("silica has no inventory record -> treated as 0 on hand, insufficient", by_name["Silica"].sufficient is False)
    check("silica shortfall equals the full needed amount", abs(by_name["Silica"].shortfall_g - 400.0) < 1e-9)

    no_batch_size_needs, no_batch_size_notes = compute_batch_needs(percent_rows, PERCENT, None, materials_by_id, inventory)
    check("percent recipe with no batch size entered yields no needs", no_batch_size_needs == [])
    check("percent recipe with no batch size entered explains why", len(no_batch_size_notes) == 1)

    empty_needs, empty_notes = compute_batch_needs([], PERCENT, 1000.0, materials_by_id, inventory)
    check("no rows at all yields no needs", empty_needs == [])
    check("no rows at all explains why", len(empty_notes) == 1)

    # Grams-basis recipe: amounts are already absolute, batch_size_grams ignored.
    grams_rows = [
        RowState(material_id=1, material_name="Custer Feldspar", amount=500.0),
        RowState(material_id=2, material_name="EPK Kaolin", amount=250.0),
    ]
    grams_needs, grams_notes = compute_batch_needs(grams_rows, GRAMS, None, materials_by_id, inventory)
    check("grams basis ignores batch_size_grams and uses row amounts directly", grams_notes == [] and len(grams_needs) == 2)
    grams_by_name = {n.material_name: n for n in grams_needs}
    check("grams basis: needed_g equals the row's own amount", grams_by_name["Custer Feldspar"].needed_g == 500.0)

    # Unrecognized inventory unit -> "can't tell" rather than a wrong comparison.
    weird_unit_inventory = {1: InventoryItem(id=1, material_id=1, quantity=10.0, unit="bag")}
    weird_needs, _ = compute_batch_needs(
        [RowState(material_id=1, material_name="Custer Feldspar", amount=100.0)],
        PERCENT, 1000.0, materials_by_id, weird_unit_inventory,
    )
    check("unrecognized inventory unit yields sufficient=None (can't compare)", weird_needs[0].sufficient is None)
    check("unrecognized inventory unit is not unit_convertible", weird_needs[0].unit_convertible is False)

    # ===================================================================
    # inventory_logic.shopping_list_items / needs_review_items
    # ===================================================================
    print("== inventory_logic.shopping_list_items / needs_review_items ==")

    shortfalls = shopping_list_items(needs)
    check("shopping list includes exactly the insufficient materials", {n.material_name for n in shortfalls} == {"EPK Kaolin", "Silica"})
    check("shopping list excludes materials with enough on hand", "Custer Feldspar" not in {n.material_name for n in shortfalls})

    review = needs_review_items(weird_needs)
    check("needs_review_items surfaces the unconvertible-unit material", len(review) == 1 and review[0].material_name == "Custer Feldspar")
    check("shopping_list_items does NOT include an unconvertible (sufficient=None) material", shopping_list_items(weird_needs) == [])

    # ===================================================================
    # inventory_logic.estimate_batch_cost
    # ===================================================================
    print("== inventory_logic.estimate_batch_cost ==")

    priced_materials = {
        1: make_material(1, "Custer Feldspar", cost_per_unit=2.00, cost_unit="lb"),
        2: make_material(2, "EPK Kaolin", cost_per_unit=1.00, cost_unit="kg"),
        3: make_material(3, "Silica", cost_per_unit=None),  # no cost entered
    }
    estimate = estimate_batch_cost(needs, priced_materials)
    # Custer: 400g / 453.59237 g/lb * $2.00/lb
    expected_custer_cost = (400.0 / 453.59237) * 2.00
    # EPK: 200g / 1000 g/kg * $1.00/kg
    expected_epk_cost = (200.0 / 1000.0) * 1.00
    check(
        "estimate_batch_cost sums priced materials converted into their own cost_unit",
        abs(estimate.total_cost - (expected_custer_cost + expected_epk_cost)) < 1e-6,
        f"got {estimate.total_cost}",
    )
    check("estimate_batch_cost counts 2 priced materials", estimate.priced_material_count == 2)
    check("estimate_batch_cost lists silica as unpriced", estimate.unpriced_materials == ["Silica"])

    all_unpriced = estimate_batch_cost(needs, {1: make_material(1, "Custer Feldspar"), 2: make_material(2, "EPK Kaolin"), 3: make_material(3, "Silica")})
    check("estimate_batch_cost returns None total when nothing is priced", all_unpriced.total_cost is None)

    unconvertible_cost_unit = {1: make_material(1, "Custer Feldspar", cost_per_unit=5.0, cost_unit="bag")}
    weird_cost_estimate = estimate_batch_cost(
        [n for n in needs if n.material_name == "Custer Feldspar"], unconvertible_cost_unit
    )
    check("estimate_batch_cost flags an unconvertible cost_unit instead of miscalculating", weird_cost_estimate.total_cost is None)
    check("estimate_batch_cost names the unconvertible material", weird_cost_estimate.unconvertible_cost_unit_materials == ["Custer Feldspar"])

    # ===================================================================
    # inventory_logic.deduction_plan
    # ===================================================================
    print("== inventory_logic.deduction_plan ==")

    deductions, skipped = deduction_plan(needs, inventory)
    deducted = {d.material_name: d for d in deductions}
    check(
        "deduction_plan covers every material with a comparable stock record",
        set(deducted) == {"Custer Feldspar", "EPK Kaolin"},
        str(sorted(deducted)),
    )
    check("deduction_plan skips a material that has no inventory record", skipped == ["Silica"], str(skipped))
    check(
        "deduction_plan subtracts the needed grams and keeps the stored unit",
        abs(
            deducted["Custer Feldspar"].new_quantity
            - convert(convert(2, "lb", "g") - 400.0, "g", "lb")
        )
        < 1e-3
        and deducted["Custer Feldspar"].unit == "lb",
        repr(deducted["Custer Feldspar"]),
    )
    check(
        "deduction_plan floors a shortfall at zero instead of going negative",
        deducted["EPK Kaolin"].new_quantity == 0.0,
    )
    check("deduction_plan keeps the material's own stock unit", deducted["EPK Kaolin"].unit == "g")

    weird_deductions, weird_skipped = deduction_plan(weird_needs, weird_unit_inventory)
    check(
        "deduction_plan skips a stock unit it cannot convert rather than guessing",
        weird_deductions == [] and weird_skipped == ["Custer Feldspar"],
        str(weird_skipped),
    )

    none_deductions, none_skipped = deduction_plan([], {})
    check("deduction_plan on no needs writes nothing", none_deductions == [] and none_skipped == [])

    # ===================================================================
    # inventory_logic.receive_plan
    # ===================================================================
    print("== inventory_logic.receive_plan ==")

    new_quantity, new_unit = receive_plan(None, 25.0, "lb")
    check("receiving an untracked material starts its stock at the shipment", (new_quantity, new_unit) == (25.0, "lb"))

    stock = InventoryItem(id=1, material_id=1, quantity=2.0, unit="lb")
    quantity, unit = receive_plan(stock, 1.0, "lb")
    check("receiving in the stock's own unit adds directly", (quantity, unit) == (3.0, "lb"))

    quantity, unit = receive_plan(stock, 1.0, "kg")
    check(
        "receiving kg into stock kept in lb converts the shipment",
        abs(quantity - 2.0 - 2.2046226218) < 1e-3 and unit == "lb",
        f"{quantity} {unit}",
    )
    check("receiving never rewrites the row's unit", unit == "lb")

    try:
        receive_plan(stock, -1.0, "lb")
        negative_refused = False
    except ValueError:
        negative_refused = True
    check("a negative delivery is refused", negative_refused)

    try:
        receive_plan(stock, 1.0, "bag")
        bad_unit_refused = False
    except ValueError:
        bad_unit_refused = True
    check("an unrecognized delivery unit is refused rather than guessed", bad_unit_refused)

    weird_stock = InventoryItem(id=2, material_id=2, quantity=1.0, unit="bag")
    try:
        receive_plan(weird_stock, 1.0, "lb")
        weird_refused = False
    except ValueError:
        weird_refused = True
    check("a stock row in an unconvertible unit refuses the delivery", weird_refused)

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for f in FAIL:
            print(f"  - {f}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
