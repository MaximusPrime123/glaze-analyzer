"""
Validation suite for the recipe variants/lineage feature.

Covers core.models' family walk (parents, children, root, breadth-first order),
the screen's cycle refusal helpers, the table's contents (including that its
chemistry columns match the Compare Recipes helper exactly), firing-result
summary columns, the "no variants yet" state, and the open signal.

Run: python tests/verify_variants.py   (offscreen Qt; uses a throwaway db)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from support import seeded_conn
from ui_dialog_support import table_state

from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    get_material_by_name,
    get_recipe,
    recipe_children,
    recipe_family,
    recipe_root,
    save_recipe,
    set_recipe_parent,
)
from ui.chemistry_formatting import format_coe_summary, format_si_al_ratio, format_stull_summary
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import compute_snapshot
from ui.variants_screen import (
    COL_COE,
    COL_FIRINGS,
    COL_LAST_DEFECTS,
    COL_LAST_FIRED,
    COL_LAST_SURFACE,
    COL_NAME,
    COL_PARENT,
    COL_RELATION,
    COL_SI_AL,
    COL_STULL,
    PLACEHOLDER,
    VariantsScreen,
    descendant_ids,
    stull_region_label,
    valid_parent_choices,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_recipe(conn, name: str, specs, cone: str = "cone 6") -> int:
    items = []
    for material_name, amount in specs:
        material = get_material_by_name(conn, material_name)
        if material is None:
            raise AssertionError(f"seed material missing: {material_name}")
        items.append((material.id, amount, "percent", False))
    return save_recipe(
        conn,
        Recipe(id=None, name=name, target_cone=cone, amount_unit="percent"),
        items,
    )


CLEAR = [("Ferro Frit 3124", 30), ("Custer Feldspar", 25), ("Silica", 20), ("EPK Kaolin", 15), ("Wollastonite", 10)]
MATTE = [("Ferro Frit 3124", 20), ("Custer Feldspar", 30), ("Silica", 25), ("EPK Kaolin", 20), ("Wollastonite", 5)]
HIGH_FLUX = [("Gerstley Borate", 40), ("Silica", 30), ("EPK Kaolin", 30)]


def row_for(screen: VariantsScreen, name: str) -> int:
    for row in range(screen.table.rowCount()):
        item = screen.table.item(row, COL_NAME)
        if item is not None and item.text() == name:
            return row
    raise AssertionError(f"{name!r} is not in the variants table")


def run() -> None:
    app = QApplication.instance() or QApplication([])

    conn = seeded_conn("variants")
    cache = MaterialsCache(conn)

    print("== lineage recording ==")
    root_id = make_recipe(conn, "Root Clear", CLEAR)
    a_id = make_recipe(conn, "A Step 25", CLEAR)
    b_id = make_recipe(conn, "B Step 50", MATTE)
    child_id = make_recipe(conn, "A Step child", HIGH_FLUX)
    lonely_id = make_recipe(conn, "Lonely Recipe", CLEAR)

    set_recipe_parent(conn, a_id, root_id)
    set_recipe_parent(conn, b_id, root_id)
    set_recipe_parent(conn, child_id, a_id)

    check("a parent link is stored and read back", get_recipe(conn, a_id).parent_recipe_id == root_id)
    check("recipe_root follows two levels up", recipe_root(conn, child_id) == root_id)
    check("recipe_children lists only direct children", {r.id for r in recipe_children(conn, root_id)} == {a_id, b_id})
    check("a recipe with no parent is its own root", recipe_root(conn, lonely_id) == lonely_id)

    family = recipe_family(conn, b_id)
    check(
        "family starts at the root and walks breadth-first by name",
        [r.name for r in family] == ["Root Clear", "A Step 25", "B Step 50", "A Step child"],
        str([r.name for r in family]),
    )
    check("family is read from any member, not just the root", recipe_family(conn, child_id)[0].id == root_id)

    refused_self = False
    try:
        set_recipe_parent(conn, a_id, a_id)
    except ValueError:
        refused_self = True
    check("a recipe cannot be made its own parent", refused_self)

    print("== cycle-avoidance helpers ==")
    check("descendant_ids finds children and grandchildren", descendant_ids(conn, root_id) == {a_id, b_id, child_id})
    check("descendant_ids of a leaf is empty", descendant_ids(conn, child_id) == set())
    root_choices = {r.id for r in valid_parent_choices(conn, root_id)}
    check("the root has no valid parent among its family", root_choices == {lonely_id}, str(root_choices))
    child_choices = {r.id for r in valid_parent_choices(conn, child_id)}
    check("a step may pick an ancestor as parent", root_id in child_choices)
    check("a step may not pick itself", child_id not in child_choices)

    print("== screen: table contents ==")
    screen = VariantsScreen(conn, cache)
    screen.set_recipe(root_id)
    check("one row per family member", screen.table.rowCount() == 4, str(screen.table.rowCount()))
    check("the root is labelled root", screen.table.item(0, COL_RELATION).text() == "root")
    check("the root's parent cell is a placeholder", screen.table.item(0, COL_PARENT).text() == PLACEHOLDER)
    check("a child is labelled step", screen.table.item(row_for(screen, "A Step 25"), COL_RELATION).text() == "step")
    check(
        "a child names its parent",
        screen.table.item(row_for(screen, "A Step 25"), COL_PARENT).text() == "Root Clear",
    )

    expected = compute_snapshot([(cache.as_dict()[i.material_id], i.amount) for i in get_recipe(conn, root_id).items])
    check("COE column matches the comparison helper", screen.table.item(0, COL_COE).text() == format_coe_summary(expected.coe))
    check("Si:Al column matches the comparison helper", screen.table.item(0, COL_SI_AL).text() == format_si_al_ratio(expected.umf))
    check("Stull column uses the shared region label", screen.table.item(0, COL_STULL).text() == stull_region_label(expected))
    check(
        "Stull tooltip carries the full shared caption",
        screen.table.item(0, COL_STULL).toolTip() == format_stull_summary(expected.stull),
    )
    check("different chemistry produces a different COE cell", screen.table.item(0, COL_COE).text() != screen.table.item(row_for(screen, "B Step 50"), COL_COE).text())

    screen.resize(1200, 400)
    screen.show()
    app.processEvents()
    variants_layout = table_state(screen.table)
    screen.close()
    check(
        "the variants table keeps one-line rows with every cell readable",
        len(variants_layout["row_heights"]) == 1
        # 12 columns, but COL_OPEN holds a button and no item.
        and variants_layout["cells"] == screen.table.rowCount() * 11
        and variants_layout["tooltips_present"],
        str(variants_layout),
    )

    print("== screen: firing summary ==")
    check("a recipe with no firings shows 0", screen.table.item(row_for(screen, "A Step 25"), COL_FIRINGS).text() == "0")
    check("undated/no-result cells are placeholders, not blanks", screen.table.item(row_for(screen, "A Step 25"), COL_LAST_FIRED).text() == PLACEHOLDER)
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=a_id,
            date_fired="2026-01-05",
            cone_fired="6",
            surface_result="Glossy",
            defects=["Crazing"],
        ),
    )
    screen._rebuild()
    a_row = row_for(screen, "A Step 25")
    check("firing count reflects the added test", screen.table.item(a_row, COL_FIRINGS).text() == "1")
    check("last fired date is shown", screen.table.item(a_row, COL_LAST_FIRED).text() == "2026-01-05")
    check("last surface is shown", screen.table.item(a_row, COL_LAST_SURFACE).text() == "Glossy")
    check("last defects are shown", screen.table.item(a_row, COL_LAST_DEFECTS).text() == "Crazing")

    print("== screen: states and signals ==")
    screen.set_recipe(lonely_id)
    check("a lone recipe explains there are no variants", "No variants yet" in screen.status_label.text())
    check("a lone recipe still shows its own row", screen.table.rowCount() == 1)
    screen.set_recipe(root_id)
    check("status names the family size", "4 recipes" in screen.status_label.text())

    opened: list[int] = []
    screen.recipeOpenRequested.connect(opened.append)
    screen._on_row_double_clicked(row_for(screen, "B Step 50"), 0)
    check("double-clicking a row emits its recipe id", opened == [b_id], str(opened))

    print("== screen: parent editing ==")
    parent_before = get_recipe(conn, root_id).parent_recipe_id
    refused = False
    try:
        screen.set_parent_for_current(child_id)
    except ValueError:
        refused = True
    check("setting a descendant as parent is refused", refused)
    check("a refused parent leaves the stored parent alone", get_recipe(conn, root_id).parent_recipe_id == parent_before)

    screen.set_recipe(b_id)
    screen.set_parent_for_current(lonely_id)
    check("a valid parent is stored", get_recipe(conn, b_id).parent_recipe_id == lonely_id)
    check("clearing the parent makes the recipe a root", (screen.set_parent_for_current(None) or True) and get_recipe(conn, b_id).parent_recipe_id is None)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        for failure in FAIL:
            print(f"[FAIL] {failure}")
        sys.exit(1)


if __name__ == "__main__":
    run()
