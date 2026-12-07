"""
Validation suite for core/material_merge.py -- folding duplicate material rows
into one without losing recipes, stock or aliases.

Covers: alias union and dedupe, analysis adoption when the survivor had none,
recipe re-pointing, the both-rows-in-one-recipe collapse (target kept, source
amount reported), inventory summing only on matching units, the refusals that
must leave everything untouched, and duplicate detection.

Run: python tests/verify_material_merge.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import get_connection
from core.material_merge import (
    duplicate_candidates,
    merge_materials,
    preview_merge,
)
from core.models import (
    Material,
    Recipe,
    RecipeItem,
    add_material,
    add_recipe,
    get_material,
    get_material_by_name,
    get_recipe,
    list_recipes,
    upsert_inventory,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def recipe_item(material_id: int, amount: float) -> RecipeItem:
    return RecipeItem(id=None, recipe_id=0, material_id=material_id, amount=amount, amount_unit="percent")


def run() -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="glaze_merge_test_"))
    conn = get_connection(tmp / "data" / "app.db")
    try:
        print("== merging two rows ==")
        target_id = add_material(
            conn,
            Material(id=None, name="Ferro Frit 3134", aliases=[], verified=True, usage_count=4, cost_per_unit=2.0),
        )
        source_id = add_material(
            conn,
            Material(
                id=None,
                name="Frit 3134",
                aliases=["F3134"],
                verified=False,
                oxide_analysis={"B2O3": 10.0, "SiO2": 45.0},
                loi=1.0,
            ),
        )
        silica_id = add_material(conn, Material(id=None, name="Silica"))

        only_source = add_recipe(
            conn, Recipe(id=None, name="Uses old row", items=[recipe_item(source_id, 5.0)])
        )
        both_rows = add_recipe(
            conn,
            Recipe(
                id=None,
                name="Uses both rows",
                items=[recipe_item(source_id, 3.0), recipe_item(target_id, 7.0)],
            ),
        )
        only_target = add_recipe(
            conn, Recipe(id=None, name="Untouched", items=[recipe_item(target_id, 9.0), recipe_item(silica_id, 91.0)])
        )

        upsert_inventory(conn, target_id, 100.0, "g")
        upsert_inventory(conn, source_id, 50.0, "g")

        preview = preview_merge(conn, target_id, source_id)
        check("preview counts the recipe that only uses the source", preview.moved_recipe_ids == [only_source], str(preview.moved_recipe_ids))
        check("preview counts the row that will be dropped", len(preview.dropped_rows) == 1, str(preview.dropped_rows))
        check("preview does not write anything", get_material(conn, source_id) is not None)

        report = merge_materials(conn, target_id, source_id)

        merged = get_material(conn, target_id)
        check("the target row survives", merged is not None)
        check("the source row is deleted", get_material(conn, source_id) is None)
        check("the target's name is kept", merged.name == "Ferro Frit 3134", merged.name)
        check("the target's verified flag is kept", merged.verified is True)
        check("the target's usage ranking is kept", merged.usage_count == 4, str(merged.usage_count))
        check("the source's name becomes an alias", "Frit 3134" in merged.aliases, str(merged.aliases))
        check("the source's aliases come along", "F3134" in merged.aliases, str(merged.aliases))
        check("the target's own name is not duplicated as an alias", "Ferro Frit 3134" not in merged.aliases, str(merged.aliases))
        check("an empty target adopts the source analysis", merged.oxide_analysis.get("B2O3") == 10.0, str(merged.oxide_analysis))
        check("the adopted analysis brings its LOI", merged.loi == 1.0)

        repointed = get_recipe(conn, only_source)
        check(
            "a recipe that only used the source now uses the target",
            [item.material_id for item in repointed.items] == [target_id],
            str([item.material_id for item in repointed.items]),
        )
        check("its amount is unchanged", repointed.items[0].amount == 5.0)

        collapsed = get_recipe(conn, both_rows)
        check(
            "a recipe that used both keeps exactly one row",
            len(collapsed.items) == 1 and collapsed.items[0].material_id == target_id,
            str([(i.material_id, i.amount) for i in collapsed.items]),
        )
        check("the kept row is the target's amount", collapsed.items[0].amount == 7.0, str(collapsed.items[0].amount))
        check("the dropped amount is reported", report.dropped_rows == [(both_rows, 3.0, "percent")], str(report.dropped_rows))

        untouched = get_recipe(conn, only_target)
        check("an unrelated recipe is left alone", len(untouched.items) == 2)

        inventory = conn.execute(
            "SELECT quantity, unit FROM inventory WHERE material_id = ?", (target_id,)
        ).fetchone()
        check("same-unit inventory is added together", inventory["quantity"] == 150.0, str(inventory["quantity"]))
        check("the source's inventory row is gone", conn.execute(
            "SELECT COUNT(*) AS c FROM inventory WHERE material_id = ?", (source_id,)
        ).fetchone()["c"] == 0)

        print("== refusals ==")
        for label, action in (
            ("merging a material into itself is refused", lambda: merge_materials(conn, target_id, target_id)),
            ("a missing target is refused", lambda: merge_materials(conn, 99999, target_id)),
            ("a missing source is refused", lambda: merge_materials(conn, target_id, 99999)),
        ):
            try:
                action()
                check(label, False)
            except ValueError:
                check(label, True)
        check("refusals leave the target intact", get_material(conn, target_id) is not None)

        print("== inventory with different units ==")
        grams_id = add_material(conn, Material(id=None, name="Grams Material"))
        pounds_id = add_material(conn, Material(id=None, name="Pounds Material"))
        upsert_inventory(conn, grams_id, 100.0, "g")
        upsert_inventory(conn, pounds_id, 2.0, "lb")
        unit_report = merge_materials(conn, grams_id, pounds_id)
        kept = conn.execute("SELECT quantity, unit FROM inventory WHERE material_id = ?", (grams_id,)).fetchone()
        check("mismatched units keep the target's quantity", kept["quantity"] == 100.0 and kept["unit"] == "g", str(dict(kept)))
        check("the report explains that inventory was not combined", "NOT combined" in unit_report.inventory_note, unit_report.inventory_note)
        check("the other row's inventory is still removed", conn.execute(
            "SELECT COUNT(*) AS c FROM inventory WHERE material_id = ?", (pounds_id,)
        ).fetchone()["c"] == 0)

        print("== duplicate detection ==")
        custer_id = add_material(
            conn, Material(id=None, name="Custer Feldspar", aliases=["Custer Spar"])
        )
        spar_id = add_material(conn, Material(id=None, name="Custer Spar"))
        distinct_id = add_material(conn, Material(id=None, name="Whiting"))
        groups = duplicate_candidates(conn)
        group_ids = {frozenset(m.id for m in group) for group in groups}
        check(
            "an alias that became its own material is flagged",
            frozenset({custer_id, spar_id}) in group_ids,
            str([sorted(m.name for m in group) for group in groups]),
        )
        check(
            "an unrelated material is not flagged",
            not any(distinct_id in group for group in group_ids),
        )
        add_material(conn, Material(id=None, name="Frit-3134"))
        add_material(conn, Material(id=None, name="Frit 3134"))
        groups = duplicate_candidates(conn)
        normalized_pair = {
            frozenset(m.name for m in group)
            for group in groups
            if {"Frit-3134", "Frit 3134"} <= {m.name for m in group}
        }
        check("punctuation-only name differences are flagged", bool(normalized_pair), str([sorted(m.name for m in g) for g in groups]))
    finally:
        conn.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
