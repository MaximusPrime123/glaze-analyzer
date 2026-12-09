#!/usr/bin/env python3
"""
Verification suite for out-of-stock / material-substitution previews.

Run: python tests/verify_substitution.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from support import seeded_conn  # noqa: E402

from core.chemistry import (  # noqa: E402
    compute_umf,
    durability_triangle_position,
    estimate_coe,
    recommend_cone,
    stull_chart_position,
)
from core.chemistry.substitution import (  # noqa: E402
    propose_material_substitutions,
    recipe_materials,
)
from core.models import Material, list_materials  # noqa: E402
from ui.recipe_editor_logic import RowState  # noqa: E402
from ui.substitute_material_dialog import SubstituteMaterialDialog  # noqa: E402
from ui_dialog_support import table_state  # noqa: E402

passed = 0
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global passed
    if condition:
        passed += 1
        print(f"[PASS] {name}")
    else:
        failures.append(name)
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))


def main() -> int:
    conn = seeded_conn("substitution")
    materials = list_materials(conn)
    by_name = {m.name: m for m in materials}
    by_id = {m.id: m for m in materials}

    custer = by_name["Custer Feldspar"]
    silica = by_name["Silica"]
    whiting = by_name["Whiting"]
    epk = by_name["EPK Kaolin"]

    rows = [
        RowState(custer.id, custer.name, 40.0, False),
        RowState(silica.id, silica.name, 30.0, False),
        RowState(whiting.id, whiting.name, 20.0, False),
        RowState(epk.id, epk.name, 10.0, False),
    ]
    items = [(r.material_id, r.amount, "percent", r.is_addition) for r in rows]
    used_ids = {custer.id, silica.id, whiting.id, epk.id}

    print("== proposals ==")
    proposals = propose_material_substitutions(items, custer.id, materials, by_id)
    check("proposals come back for an in-recipe material", len(proposals) > 0)
    check("proposals are capped at eight", len(proposals) <= 8, str(len(proposals)))
    check(
        "the replaced material is never its own candidate",
        all(p.candidate.id != custer.id for p in proposals),
    )
    check(
        "materials already in the recipe are excluded",
        all(p.candidate.id not in used_ids for p in proposals),
    )
    check(
        "similarity scores are in 0..1",
        all(0.0 <= p.similarity <= 1.0 for p in proposals),
    )
    check(
        "proposals are ranked best-first",
        all(proposals[i].rank_score >= proposals[i + 1].rank_score for i in range(len(proposals) - 1)),
    )

    print("== the swap itself ==")
    first = proposals[0]
    amounts_before = sorted(amount for _id, amount, _u, _a in items)
    amounts_after = sorted(amount for _id, amount, _u, _a in first.substituted_items)
    check("the recipe keeps the same number of rows", len(first.substituted_items) == len(items))
    check("amounts are preserved by weight", amounts_before == amounts_after)
    check(
        "the replaced material is gone from the substituted list",
        all(mid != custer.id for mid, _a, _u, _ad in first.substituted_items),
    )
    check(
        "the candidate appears once in the substituted list",
        sum(1 for mid, _a, _u, _ad in first.substituted_items if mid == first.candidate.id) == 1,
    )
    check("the base total is preserved, not renormalized", abs(first.base_total_after - 100.0) < 1e-9,
          str(first.base_total_after))
    check("the combined total is preserved too", abs(first.total_after - first.total_before) < 1e-9)

    print("== chemistry numbers match a direct recompute ==")
    pairs_after = []
    for material_id, amount, _unit, _addition in items:
        material = by_id[material_id]
        if material_id == custer.id:
            material = first.candidate
        pairs_after.append((material, amount))
    umf = compute_umf(pairs_after)
    coe = estimate_coe(umf)
    cone = recommend_cone(umf)
    stull = stull_chart_position(umf, target_cone=cone.closest_cone)
    tri = durability_triangle_position(umf)

    check("COE after matches the engine",
          abs((first.coe_after or 0.0) - coe.coe_x10_7_per_c) < 1e-9,
          f"{first.coe_after} vs {coe.coe_x10_7_per_c}")
    check("cone after matches the engine", first.cone_after == cone.closest_cone)
    check("Si:Al after matches the engine",
          (first.si_al_after is None and umf.si_al_ratio is None)
          or abs(first.si_al_after - umf.si_al_ratio) < 1e-9)
    check("Stull region after matches the engine", first.region_after == stull.region)
    check("durability risk after matches the engine", first.risk_after == tri.risk_zone)
    check("COE before is reported", first.coe_before is not None)

    print("== edge cases ==")
    check(
        "a material not in the recipe has nothing to propose",
        propose_material_substitutions(items, by_name["Gerstley Borate"].id, materials, by_id) == [],
    )
    two = propose_material_substitutions(items, custer.id, materials, by_id, max_proposals=2)
    check("max_proposals is honoured", len(two) == 2)

    mystery = Material(id=999_999, name="Mystery Unanalysed Stain", oxide_analysis={})
    pool = dict(by_id)
    pool[mystery.id] = mystery
    lonely = propose_material_substitutions(items, custer.id, [mystery], pool)
    check("an unanalysed candidate is still listed once", len(lonely) == 1)
    check("its status says there is no analysis", lonely[0].status == "no analysis")
    check(
        "its note explains the missing analysis",
        any("No oxide analysis" in note for note in lonely[0].notes),
    )
    check("its similarity is zero", lonely[0].similarity == 0.0)

    gram_items = [(r.material_id, r.amount, "grams", r.is_addition) for r in rows]
    gram_proposals = propose_material_substitutions(gram_items, custer.id, materials, by_id)
    check("grams recipes are supported", len(gram_proposals) > 0)
    check("grams totals are preserved", abs(gram_proposals[0].total_after - 100.0) < 1e-9)

    check("recipe_materials lists the four rows", len(recipe_materials(items, by_id)) == 4)
    check(
        "recipe_materials skips an unresolved row",
        len(recipe_materials(items + [(None, 5.0, "percent", False)], by_id)) == 4,
    )

    print("== dialog ==")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    dialog = SubstituteMaterialDialog(conn, by_id, rows, replace_material_id=custer.id)
    check("the dialog finds proposals on open", len(dialog.proposals) > 0)
    check("the table has a row per proposal", dialog.table.rowCount() == len(dialog.proposals))

    dialog.resize(980, 520)
    dialog.show()
    app.processEvents()
    substitute_layout = table_state(dialog.table)
    dialog.hide()
    check(
        "the proposal table keeps one-line rows with every cell readable",
        dialog.table.rowCount() > 0
        and len(substitute_layout["row_heights"]) == 1
        and not dialog.table.wordWrap()
        and substitute_layout["cells"] == dialog.table.rowCount() * 9
        and substitute_layout["tooltips"],
        str(substitute_layout),
    )
    check("the first proposal is selected", dialog.selected_proposal() is not None)
    check("the detail names the candidate", dialog.proposals[0].candidate.name in dialog.detail.text())
    check("the total line says it does not renormalize", "renormalizing" in dialog.totals_label.text())

    check("choosing another replacement works", dialog.select_replacement(silica.id))
    check("choosing an absent material is refused", not dialog.select_replacement(999_998))
    check(
        "candidates never include what the recipe already uses",
        all(p.candidate.id not in used_ids for p in dialog.proposals),
    )

    dialog.select_proposal(0)
    chosen = dialog.proposals[0]
    check("apply accepts the selected proposal", dialog.apply_selected() is True)
    check("apply returns one row per original row", len(dialog.applied_rows) == len(rows))
    swapped_row = next(r for r in dialog.applied_rows if r.material_id == chosen.candidate.id)
    check("the swapped row keeps its amount", swapped_row.amount == 30.0)
    check("the swapped row keeps its section", swapped_row.is_addition is False)
    check(
        "the other rows are untouched",
        {r.material_id for r in dialog.applied_rows}
        == {custer.id, whiting.id, epk.id, chosen.candidate.id},
    )
    app.processEvents()
    dialog.deleteLater()

    conn.close()
    print(f"\n{passed} passed, {len(failures)} failed")
    if failures:
        for failure in failures:
            print(f"  FAILED: {failure}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
