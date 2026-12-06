"""
Validation suite for core/triaxial_batch.py -- per-test-cup raw
materials breakdown for a triaxial grid. Pure logic, no Qt, no
database.

Run: python tests/verify_triaxial_batch.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.blends import BlendItem
from core.triaxial import generate_triaxial_blend
from core.specific_gravity import DEFAULT_DRY_MATERIAL_SG, water_to_add_for_target_sg
from core.triaxial_batch import (
    compute_triaxial_batch,
    aggregate_materials,
    total_dry_weight_g,
    total_water_g,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(a - b) < tol


def run():
    # Recipe 1: material 1 @ 100%. Recipe 2: material 2 @ 100%.
    # Recipe 3: material 3 @ 90% base + material 9 @ 5% addition.
    items_1 = [BlendItem(material_id=1, amount=100.0)]
    items_2 = [BlendItem(material_id=2, amount=100.0)]
    items_3 = [BlendItem(material_id=3, amount=90.0), BlendItem(material_id=9, amount=5.0, is_addition=True)]
    points = generate_triaxial_blend(items_1, items_2, items_3, 4)  # 10 points

    print("== basic shape ==")
    cups, notes = compute_triaxial_batch(points, test_volume_ml=50.0, target_sg=1.45)
    check("no explanatory notes for a normal request", notes == [], str(notes))
    check("one TestCupBatch per triaxial grid point", len(cups) == len(points), str(len(cups)))
    check("row numbers carried over from the grid points", [c.row for c in cups] == [p.row for p in points])

    print("== input validation ==")
    empty_cups, empty_notes = compute_triaxial_batch([], test_volume_ml=50.0, target_sg=1.45)
    check("no grid points yields no cups and explains why", empty_cups == [] and len(empty_notes) == 1)
    zero_vol_cups, zero_vol_notes = compute_triaxial_batch(points, test_volume_ml=0.0, target_sg=1.45)
    check("zero test-cup volume yields no cups and explains why", zero_vol_cups == [] and len(zero_vol_notes) == 1)
    neg_spare_cups, neg_spare_notes = compute_triaxial_batch(points, test_volume_ml=50.0, target_sg=1.45, spare_percent=-1.0)
    check("negative spare percent yields no cups and explains why", neg_spare_cups == [] and len(neg_spare_notes) == 1)
    unachievable_cups, unachievable_notes = compute_triaxial_batch(points, test_volume_ml=50.0, target_sg=3.0, dry_material_sg=DEFAULT_DRY_MATERIAL_SG)
    check("an unachievable target SG yields no cups and explains why", unachievable_cups == [] and len(unachievable_notes) == 1)

    print("== dry/water split matches core.specific_gravity's own model ==")
    no_spare_cups, _ = compute_triaxial_batch(points, test_volume_ml=50.0, target_sg=1.45, spare_percent=0.0)
    dry_g = no_spare_cups[0].dry_weight_g
    water_g = no_spare_cups[0].water_g
    check(
        "predicted dry weight + water reproduce the target volume at the target SG",
        close(dry_g / DEFAULT_DRY_MATERIAL_SG + water_g, 50.0),
        f"got {dry_g / DEFAULT_DRY_MATERIAL_SG + water_g}",
    )
    check(
        "water matches water_to_add_for_target_sg for the same dry weight",
        close(water_g, water_to_add_for_target_sg(dry_g, 1.45, DEFAULT_DRY_MATERIAL_SG)),
    )
    check("every cup in a run shares the same dry weight and water (same volume/SG target throughout)", all(close(c.dry_weight_g, dry_g) and close(c.water_g, water_g) for c in no_spare_cups))

    print("== spare/wastage allowance inflates the mixed amount, not the finished amount ==")
    spared_cups, _ = compute_triaxial_batch(points, test_volume_ml=50.0, target_sg=1.45, spare_percent=20.0)
    check(
        "20% spare needs about 20% more dry material than no spare",
        close(spared_cups[0].dry_weight_g, no_spare_cups[0].dry_weight_g * 1.2),
        f"{spared_cups[0].dry_weight_g} vs {no_spare_cups[0].dry_weight_g * 1.2}",
    )

    print("== per-cup material amounts respect each corner recipe's own percentages ==")
    pure_1 = no_spare_cups[0]  # row 1: 100% recipe 1
    check("pure recipe-1 cup contains only material 1", {m.material_id for m in pure_1.materials} == {1})
    check("pure recipe-1 cup's material 1 equals the full dry weight (recipe 1 is 100% material 1)", close(pure_1.materials[0].grams, pure_1.dry_weight_g))

    pure_3 = next(c for c in no_spare_cups if c.ratio_3 == 100.0)  # pure recipe 3: base + addition
    by_id = {m.material_id: m for m in pure_3.materials}
    check("pure recipe-3 cup carries both the base material and its addition", set(by_id) == {3, 9})
    check("pure recipe-3 base material is base material 3's share of the dry weight (90/95 of it)", close(by_id[3].grams, pure_3.dry_weight_g * 90.0 / 95.0))
    check("pure recipe-3 addition keeps is_addition True", by_id[9].is_addition is True)
    check("pure recipe-3 base material keeps is_addition False", by_id[3].is_addition is False)

    print("== aggregate_materials sums grams across every cup ==")
    totals = aggregate_materials(no_spare_cups)
    totals_by_id = {t.material_id: t.grams for t in totals}
    expected_1 = sum(m.grams for c in no_spare_cups for m in c.materials if m.material_id == 1)
    check("aggregate total for material 1 matches summing it by hand across cups", close(totals_by_id[1], expected_1))
    check("aggregate_materials covers every material that appears anywhere in the grid", set(totals_by_id) == {1, 2, 3, 9})

    print("== total_dry_weight_g / total_water_g sum across every cup ==")
    check("total_dry_weight_g equals dry weight per cup times the number of cups (uniform target throughout)", close(total_dry_weight_g(no_spare_cups), dry_g * len(no_spare_cups)))
    check("total_water_g equals water per cup times the number of cups", close(total_water_g(no_spare_cups), water_g * len(no_spare_cups)))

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
