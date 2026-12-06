"""
Cross-module batch-scaling regression suite.

The recipe editor's "Weight (g)" column (ui.recipe_editor_logic.
row_weight_grams) and the Inventory & Shopping List tab's "Needed"
column (ui.inventory_logic.compute_batch_needs) both answer the same
question -- "how many grams of this material does a <batch size> batch
need?" -- so they must never disagree. They did: compute_batch_needs
normalized against the recipe's combined base+colorant total, so a
recipe with a 3% colorant reported 970.9 g of a 100% base ingredient
for a "1000 g" batch where the editor's weight column correctly said
1000 g. The colorant diluted every base row.

This suite exists specifically because it spans TWO modules that are
each individually well covered (verify_phase3_logic.py tests
row_weight_grams, verify_phase4_logic.py tests compute_batch_needs) --
which is exactly why the disagreement survived both of them.

Run: python tests/verify_batch_scaling.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import Material

from ui.recipe_editor_logic import RowState, PERCENT, GRAMS, row_weight_grams
from ui.inventory_logic import compute_batch_needs

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_material(id_, name) -> Material:
    return Material(id=id_, name=name)


def editor_grams(rows: list[RowState], amount_unit: str, batch_g: float) -> dict[str, float]:
    """What the recipe editor's read-only Weight (g) column shows, per row."""
    return {r.material_name: row_weight_grams(r.amount, amount_unit, batch_g) for r in rows}


def inventory_grams(rows: list[RowState], amount_unit: str, batch_g):
    """What the Inventory & Shopping List tab's Needed column shows, per row."""
    materials_by_id = {r.material_id: make_material(r.material_id, r.material_name) for r in rows}
    needs, _ = compute_batch_needs(rows, amount_unit, batch_g, materials_by_id, {})
    return {n.material_name: n.needed_g for n in needs}


def assert_columns_match(label: str, rows: list[RowState], amount_unit: str, batch_g, tol: float = 1e-9):
    """The actual invariant: every row, both panels, same number."""
    editor = editor_grams(rows, amount_unit, batch_g if batch_g else 0.0)
    inventory = inventory_grams(rows, amount_unit, batch_g)
    for name, expected in editor.items():
        if name not in inventory:
            check(f"{label}: inventory has a row for {name}", False, f"missing from {sorted(inventory)}")
            continue
        check(
            f"{label}: {name} matches ({expected:.4f} g)",
            abs(inventory[name] - expected) <= tol,
            f"editor={expected:.6f} inventory={inventory[name]:.6f}",
        )


def run():
    # ===================================================================
    # The reported case: 100% base + colorant additions
    # ===================================================================
    print("== base 100% + colorants: both panels agree ==")

    base_with_colorants = [
        RowState(1, "Custer Feldspar", 40.0, False),
        RowState(2, "EPK Kaolin", 20.0, False),
        RowState(3, "Silica", 40.0, False),
        RowState(4, "Cobalt Oxide", 3.0, True),
        RowState(5, "Red Iron Oxide", 1.5, True),
    ]
    assert_columns_match("1000 g batch", base_with_colorants, PERCENT, 1000.0)

    inv = inventory_grams(base_with_colorants, PERCENT, 1000.0)
    check("base row is NOT diluted by the colorant (40% of 1000 g = 400 g)", abs(inv["Custer Feldspar"] - 400.0) < 1e-9, f"got {inv['Custer Feldspar']}")
    check("colorant scales off the same base reference (3% of 1000 g = 30 g)", abs(inv["Cobalt Oxide"] - 30.0) < 1e-9, f"got {inv['Cobalt Oxide']}")
    check("second colorant also matches (1.5% of 1000 g = 15 g)", abs(inv["Red Iron Oxide"] - 15.0) < 1e-9, f"got {inv['Red Iron Oxide']}")
    check("base rows sum to exactly the entered batch size", abs(sum(v for k, v in inv.items() if k not in ("Cobalt Oxide", "Red Iron Oxide")) - 1000.0) < 1e-9)
    check("colorants ride on top of that (batch total > batch size)", abs(sum(inv.values()) - 1045.0) < 1e-9, f"got {sum(inv.values())}")

    # "A 1000 g batch" of this recipe weighs out 1000 g of base plus 45 g
    # of colorants -- exactly what the editor's weight column says.
    check(
        "the two panels' whole-recipe totals agree too",
        abs(sum(editor_grams(base_with_colorants, PERCENT, 1000.0).values()) - sum(inv.values())) < 1e-9,
    )

    # ===================================================================
    # Other batch sizes / unit conversions feed through unchanged
    # ===================================================================
    print("== other batch sizes ==")

    for batch_g in (250.0, 500.0, 2000.0, 4535.9237):  # includes 10 lb, an awkward non-round number
        assert_columns_match(f"{batch_g:g} g batch", base_with_colorants, PERCENT, batch_g)

    check(
        "scaling is linear in batch size (2000 g is exactly 2x 1000 g)",
        abs(inventory_grams(base_with_colorants, PERCENT, 2000.0)["Custer Feldspar"] - 800.0) < 1e-9,
    )
    check(
        "a 10 lb batch (4535.9237 g) matches the editor on the base row",
        abs(inventory_grams(base_with_colorants, PERCENT, 4535.9237)["Custer Feldspar"] - row_weight_grams(40.0, PERCENT, 4535.9237)) < 1e-9,
    )

    # ===================================================================
    # Recipes with no additions: unchanged, still agree
    # ===================================================================
    print("== no-additions recipe (regression guard) ==")

    base_only = [
        RowState(1, "Custer Feldspar", 40.0, False),
        RowState(2, "EPK Kaolin", 20.0, False),
        RowState(3, "Silica", 40.0, False),
    ]
    assert_columns_match("base only, 1000 g", base_only, PERCENT, 1000.0)
    base_only_inv = inventory_grams(base_only, PERCENT, 1000.0)
    check("no-additions recipe is unaffected by the fix (40% -> 400 g)", abs(base_only_inv["Custer Feldspar"] - 400.0) < 1e-9)
    check("no-additions recipe still totals the batch size", abs(sum(base_only_inv.values()) - 1000.0) < 1e-9)

    # A 100% total built from awkward decimals (rounding at the edges of
    # the editor's 0.5% "balanced" tolerance) must still agree exactly.
    rounded_base = [
        RowState(1, "Custer Feldspar", 33.3, False),
        RowState(2, "EPK Kaolin", 33.3, False),
        RowState(3, "Silica", 33.4, False),
        RowState(4, "Cobalt Oxide", 2.0, True),
    ]
    assert_columns_match("decimal-rounded base, 1000 g", rounded_base, PERCENT, 1000.0)

    # ===================================================================
    # Degenerate case: colorants only, no base rows
    # ===================================================================
    print("== all-additions recipe (no base rows) ==")

    additions_only = [
        RowState(4, "Cobalt Oxide", 3.0, True),
        RowState(5, "Tin Oxide", 2.0, True),
    ]
    # No base to scale against -> falls back to the base-100 reference,
    # which is what the editor's weight column uses for every percent row.
    assert_columns_match("additions only, 1000 g", additions_only, PERCENT, 1000.0)
    additions_inv = inventory_grams(additions_only, PERCENT, 1000.0)
    check("additions-only recipe still produces needs (no division by zero)", len(additions_inv) == 2)
    check("additions-only: 3% of 1000 g = 30 g", abs(additions_inv["Cobalt Oxide"] - 30.0) < 1e-9)

    # ===================================================================
    # Unbalanced base: documented, deliberate behavior
    # ===================================================================
    print("== unbalanced base (base does not sum to 100) ==")

    short_base = [
        RowState(1, "Custer Feldspar", 50.0, False),
        RowState(2, "EPK Kaolin", 47.0, False),  # base totals 97, not 100
        RowState(4, "Cobalt Oxide", 3.0, True),
    ]
    short_inv = inventory_grams(short_base, PERCENT, 1000.0)
    # Base-only scaling maps the base's own percentages onto the requested
    # batch weight, so the base rows weigh out to exactly the batch size
    # (the editor's fixed base-100 column says 970 g of base for the same
    # batch; here it's 1000 g). Everything -- colorants included -- scales
    # by that one factor, which is what keeps the recipe's own proportions
    # intact: 3% on top of a 97% base is 3/97 of it, so 30.93 g.
    #
    # This is also the one place the two panels deliberately do NOT agree:
    # the editor's weight column scales every percent row against a fixed
    # 100, so colorants there read 30 g. Exact agreement is a guarantee for
    # a base that sums to 100 -- the case every validated recipe is in --
    # not for an unbalanced one. Pinned here so it's a documented choice
    # rather than an accident.
    check("unbalanced base: base rows still total the entered batch size", abs(sum(v for k, v in short_inv.items() if k != "Cobalt Oxide") - 1000.0) < 1e-9, f"got {short_inv}")
    check("unbalanced base: colorant scales by the same factor as the base (3/97 -> 30.93 g)", abs(short_inv["Cobalt Oxide"] - (3.0 / 97.0 * 1000.0)) < 1e-9, f"got {short_inv['Cobalt Oxide']}")
    check("unbalanced base: proportions are preserved exactly (base:colorant unchanged)", abs((1000.0 / short_inv["Cobalt Oxide"]) - (97.0 / 3.0)) < 1e-9)

    # ===================================================================
    # Grams-basis recipes are untouched by all of this
    # ===================================================================
    print("== grams-basis recipe ==")

    grams_rows = [
        RowState(1, "Custer Feldspar", 500.0, False),
        RowState(4, "Cobalt Oxide", 15.0, True),
    ]
    assert_columns_match("grams basis ignores batch size", grams_rows, GRAMS, None)
    grams_inv = inventory_grams(grams_rows, GRAMS, None)
    check("grams basis: needed equals the row's own absolute amount", grams_inv["Custer Feldspar"] == 500.0)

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
