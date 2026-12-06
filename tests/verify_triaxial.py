"""
Validation suite for core/triaxial.py -- triaxial blend generation. Pure
logic, no Qt, no database.

Run: python tests/verify_triaxial.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.blends import BlendItem
from core.triaxial import (
    generate_triaxial_blend,
    triaxial_test_count,
    triaxial_recipe_name,
    triaxial_recipe_notes,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) < tol


def amounts_by_id(point_items: list[BlendItem]) -> dict[int, float]:
    return {it.material_id: it.amount for it in point_items}


def run():
    # Recipe 1: material 1 @ 60%, material 2 @ 40% (material 2 shared with recipe 2).
    # Recipe 2: material 2 @ 30%, material 3 @ 70% (material 3 shared with recipe 3).
    # Recipe 3: material 3 @ 50%, material 4 @ 50% (material 4 unique to recipe 3).
    items_1 = [BlendItem(material_id=1, amount=60.0), BlendItem(material_id=2, amount=40.0)]
    items_2 = [BlendItem(material_id=2, amount=30.0), BlendItem(material_id=3, amount=70.0)]
    items_3 = [BlendItem(material_id=3, amount=50.0), BlendItem(material_id=4, amount=50.0)]

    print("== test counts match the studio convention (triangular numbers) ==")
    check("3 rows -> 6 tests", triaxial_test_count(3) == 6)
    check("4 rows -> 10 tests", triaxial_test_count(4) == 10)
    check("5 rows -> 15 tests", triaxial_test_count(5) == 15)
    check("6 rows -> 21 tests", triaxial_test_count(6) == 21)
    check("rows < 2 raises ValueError", _raises_value_error(items_1, items_2, items_3, 1))
    check("rows = 0 raises ValueError", _raises_value_error(items_1, items_2, items_3, 0))

    print("== grid shape ==")
    points4 = generate_triaxial_blend(items_1, items_2, items_3, 4)
    check("4 rows produces 10 points", len(points4) == 10, str(len(points4)))
    check(
        "every point's ratios sum to 100",
        all(close(p.ratio_1 + p.ratio_2 + p.ratio_3, 100.0) for p in points4),
    )
    check(
        "row numbers run 1..4, with triangular-number counts per row",
        [p.row for p in points4] == [1, 2, 2, 3, 3, 3, 4, 4, 4, 4],
        str([p.row for p in points4]),
    )

    print("== corners reproduce the parent recipes exactly ==")
    corner_1 = points4[0]  # row 1: pure recipe 1
    check("corner 1 ratios are (100, 0, 0)", (corner_1.ratio_1, corner_1.ratio_2, corner_1.ratio_3) == (100.0, 0.0, 0.0))
    check("corner 1 items match recipe 1's own amounts", amounts_by_id(corner_1.items) == {1: 60.0, 2: 40.0})

    # Row 4 (the base edge, i=0) runs j=0..3 (k=3-j) left to right: j=0 is
    # pure recipe 3 (k=3), j=3 is pure recipe 2 (k=0) -- so within that
    # row, recipe 3's corner comes first and recipe 2's corner comes last.
    corner_3 = points4[6]  # row 4, first point: pure recipe 3
    check("corner 3 ratios are (0, 0, 100)", (corner_3.ratio_1, corner_3.ratio_2, corner_3.ratio_3) == (0.0, 0.0, 100.0))
    check("corner 3 items match recipe 3's own amounts", amounts_by_id(corner_3.items) == {3: 50.0, 4: 50.0})

    corner_2 = points4[-1]  # row 4, last point: pure recipe 2
    check("corner 2 ratios are (0, 100, 0)", (corner_2.ratio_1, corner_2.ratio_2, corner_2.ratio_3) == (0.0, 100.0, 0.0))
    check("corner 2 items match recipe 2's own amounts", amounts_by_id(corner_2.items) == {2: 30.0, 3: 70.0})

    print("== interior point blends as a weighted sum of all three corners ==")
    # row 3, middle point (index 4): i=1,j=1,k=1 out of resolution=3 -> ratios 33.3/33.3/33.3
    center = points4[4]
    check(
        "center-ish point has roughly equal thirds",
        close(center.ratio_1, 100 / 3) and close(center.ratio_2, 100 / 3) and close(center.ratio_3, 100 / 3),
        f"{center.ratio_1}, {center.ratio_2}, {center.ratio_3}",
    )
    center_amounts = amounts_by_id(center.items)
    expected_2 = 40.0 * (100 / 3) / 100 + 30.0 * (100 / 3) / 100  # material 2: in recipe 1 and 2
    expected_3 = 70.0 * (100 / 3) / 100 + 50.0 * (100 / 3) / 100  # material 3: in recipe 2 and 3
    check("shared material 2 (recipes 1+2) is the weighted sum of both contributions", close(center_amounts[2], expected_2), str(center_amounts.get(2)))
    check("shared material 3 (recipes 2+3) is the weighted sum of both contributions", close(center_amounts[3], expected_3), str(center_amounts.get(3)))
    check("material 1 (recipe 1 only) scales to a third of its original amount", close(center_amounts[1], 20.0), str(center_amounts.get(1)))
    check("material 4 (recipe 3 only) scales to a third of its original amount", close(center_amounts[4], 50.0 / 3), str(center_amounts.get(4)))

    print("== zero-amount results are dropped, not kept as 0% rows ==")
    check("material unique to recipe 3 (id=4) is absent at the pure recipe-1 corner", 4 not in amounts_by_id(corner_1.items))
    check("material unique to recipe 1 (id=1) is absent at the pure recipe-3 corner", 1 not in amounts_by_id(corner_3.items))

    print("== colorant/addition rows blend the same way, independently of base rows ==")
    items_1_add = [BlendItem(material_id=1, amount=90.0), BlendItem(material_id=5, amount=3.0, is_addition=True)]
    items_2_add = [BlendItem(material_id=1, amount=90.0), BlendItem(material_id=6, amount=6.0, is_addition=True)]
    items_3_add = [BlendItem(material_id=1, amount=90.0), BlendItem(material_id=7, amount=9.0, is_addition=True)]
    points_add = generate_triaxial_blend(items_1_add, items_2_add, items_3_add, 4)
    center_add = {it.material_id: it for it in points_add[4].items}  # equal thirds
    check("shared base material stays a base row after blending", center_add[1].is_addition is False and close(center_add[1].amount, 90.0))
    check("colorant unique to recipe 1 scales to a third and stays a colorant row", center_add[5].is_addition is True and close(center_add[5].amount, 1.0))
    check("colorant unique to recipe 2 scales to a third and stays a colorant row", center_add[6].is_addition is True and close(center_add[6].amount, 2.0))
    check("colorant unique to recipe 3 scales to a third and stays a colorant row", center_add[7].is_addition is True and close(center_add[7].amount, 3.0))

    print("== collision: same material_id is a base ingredient in one corner, a colorant in another ==")
    items_1_collide = [BlendItem(material_id=9, amount=50.0, is_addition=False)]
    items_2_collide = [BlendItem(material_id=9, amount=10.0, is_addition=True)]
    items_3_collide = [BlendItem(material_id=9, amount=20.0, is_addition=True)]
    collide_points = generate_triaxial_blend(items_1_collide, items_2_collide, items_3_collide, 4)
    pure_1 = collide_points[0].items  # 100% recipe 1 -- base-only
    check("pure recipe-1 corner of a colliding material is base-only, no duplicate row", len(pure_1) == 1 and pure_1[0].is_addition is False)
    center_collide = collide_points[4].items  # equal thirds of all three
    check(
        "an interior point never produces two rows for the same material_id",
        len({it.material_id for it in center_collide}) == len(center_collide),
    )
    combined = next(it for it in center_collide if it.material_id == 9)
    check(
        "colliding material's amount is the sum of all three weighted contributions",
        close(combined.amount, 50.0 / 3 + 10.0 / 3 + 20.0 / 3),
        str(combined.amount),
    )

    print("== naming/notes formatting ==")
    name = triaxial_recipe_name("Cone 6 Clear", 50.0, "Gerstley Heavy", 25.0, "Custer Base", 25.0)
    check(
        "triaxial_recipe_name includes all three parent names and ratios",
        name == "Cone 6 Clear/Gerstley Heavy/Custer Base (50/25/25)",
        name,
    )
    notes = triaxial_recipe_notes("Cone 6 Clear", 50.0, "Gerstley Heavy", 25.0, "Custer Base", 25.0)
    check(
        "triaxial_recipe_notes mentions all three parent names and their percentages",
        "50%" in notes and "25%" in notes and "Cone 6 Clear" in notes and "Gerstley Heavy" in notes and "Custer Base" in notes,
    )

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for f in FAIL:
            print(f"  - {f}")
    return len(FAIL) == 0


def _raises_value_error(items_1, items_2, items_3, rows) -> bool:
    try:
        generate_triaxial_blend(items_1, items_2, items_3, rows)
        return False
    except ValueError:
        return True


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
