"""
Validation suite for core/blends.py -- line blend generation. Pure
logic, no Qt, no database.

Run: python tests/verify_blends.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.blends import (
    BlendItem,
    generate_line_blend,
    blend_recipe_name,
    blend_recipe_notes,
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


def amounts_by_id(step_items: list[BlendItem]) -> dict[int, float]:
    return {it.material_id: it.amount for it in step_items}


def run():
    # Recipe A: material 1 @ 60%, material 2 @ 40% (a "material 2" shared with B).
    # Recipe B: material 2 @ 30%, material 3 @ 70% (material 1 unique to A, material 3 unique to B).
    items_a = [BlendItem(material_id=1, amount=60.0), BlendItem(material_id=2, amount=40.0)]
    items_b = [BlendItem(material_id=2, amount=30.0), BlendItem(material_id=3, amount=70.0)]

    print("== ratio spacing ==")
    steps5 = generate_line_blend(items_a, items_b, 5)
    check("5 steps produces 5 blend steps", len(steps5) == 5)
    check(
        "ratios are evenly spaced 100/75/50/25/0",
        [s.ratio_a for s in steps5] == [100.0, 75.0, 50.0, 25.0, 0.0],
        str([s.ratio_a for s in steps5]),
    )
    check(
        "ratio_a + ratio_b always sums to 100 at every step",
        all(close(s.ratio_a + s.ratio_b, 100.0) for s in steps5),
    )
    check("steps < 2 raises ValueError", _raises_value_error(items_a, items_b, 1))
    check("steps = 0 raises ValueError", _raises_value_error(items_a, items_b, 0))

    print("== endpoints reproduce the parent recipes exactly ==")
    endpoint_100 = amounts_by_id(steps5[0].items)  # 100% A / 0% B
    check("100% A endpoint matches recipe A's own amounts", endpoint_100 == {1: 60.0, 2: 40.0}, str(endpoint_100))
    endpoint_0 = amounts_by_id(steps5[-1].items)  # 0% A / 100% B
    check("0% A (100% B) endpoint matches recipe B's own amounts", endpoint_0 == {2: 30.0, 3: 70.0}, str(endpoint_0))

    print("== shared material blends as a weighted sum, unique materials scale proportionally ==")
    midpoint = amounts_by_id(steps5[2].items)  # 50/50
    check(
        "shared material (id=2) at 50/50 is the average of both parents' amounts",
        close(midpoint[2], (40.0 * 0.5) + (30.0 * 0.5)),
        str(midpoint.get(2)),
    )
    check(
        "material unique to A (id=1) at 50/50 is half of its original amount",
        close(midpoint[1], 30.0),
        str(midpoint.get(1)),
    )
    check(
        "material unique to B (id=3) at 50/50 is half of its original amount",
        close(midpoint[3], 35.0),
        str(midpoint.get(3)),
    )

    quarter = amounts_by_id(steps5[1].items)  # 75% A / 25% B
    check(
        "at 75/25, a material unique to A scales to 75% of its original amount",
        close(quarter[1], 45.0),
        str(quarter.get(1)),
    )
    check(
        "at 75/25, a material unique to B scales to 25% of its original amount",
        close(quarter[3], 17.5),
        str(quarter.get(3)),
    )

    print("== zero-amount results are dropped, not kept as 0% rows ==")
    check(
        "material unique to B is entirely absent at the pure-A endpoint (not a 0.0 row)",
        3 not in endpoint_100,
    )
    check(
        "material unique to A is entirely absent at the pure-B endpoint (not a 0.0 row)",
        1 not in endpoint_0,
    )

    print("== colorant/addition rows blend the same way, independently of base rows ==")
    items_a_with_addition = [BlendItem(material_id=1, amount=90.0), BlendItem(material_id=5, amount=2.0, is_addition=True)]
    items_b_with_addition = [BlendItem(material_id=1, amount=90.0), BlendItem(material_id=6, amount=4.0, is_addition=True)]
    steps3 = generate_line_blend(items_a_with_addition, items_b_with_addition, 3)
    mid_items = {it.material_id: it for it in steps3[1].items}
    check("shared base material stays a base row (is_addition False) after blending", mid_items[1].is_addition is False)
    check("colorant unique to A scales down and stays a colorant row", mid_items[5].is_addition is True and close(mid_items[5].amount, 1.0))
    check("colorant unique to B scales down and stays a colorant row", mid_items[6].is_addition is True and close(mid_items[6].amount, 2.0))

    print("== collision: same material_id is a base ingredient in one parent, a colorant in the other ==")
    items_a_collide = [BlendItem(material_id=9, amount=50.0, is_addition=False)]
    items_b_collide = [BlendItem(material_id=9, amount=10.0, is_addition=True)]
    steps_collide = generate_line_blend(items_a_collide, items_b_collide, 2)
    mid_collide = steps_collide[0].items  # 100% A / 0% B -- only the base contribution
    check("pure-A endpoint of a colliding material is base-only, no duplicate row", len(mid_collide) == 1 and mid_collide[0].is_addition is False)
    steps_collide_mid = generate_line_blend(items_a_collide, items_b_collide, 3)[1]  # 50/50
    check(
        "a 50/50 blend never produces two rows for the same material_id (respects the one-row-per-material rule)",
        len({it.material_id for it in steps_collide_mid.items}) == len(steps_collide_mid.items),
    )
    combined = next(it for it in steps_collide_mid.items if it.material_id == 9)
    check(
        "colliding material's amount is the sum of both weighted contributions",
        close(combined.amount, 25.0 + 5.0),
        str(combined.amount),
    )

    print("== naming/notes formatting ==")
    name = blend_recipe_name("Cone 6 Clear", 75.0, "Gerstley Heavy", 25.0)
    check("blend_recipe_name includes both parent names and ratios", name == "Cone 6 Clear / Gerstley Heavy (75/25)", name)
    notes = blend_recipe_notes("Cone 6 Clear", 75.0, "Gerstley Heavy", 25.0)
    check("blend_recipe_notes mentions both parent names and their percentages", "75%" in notes and "25%" in notes and "Cone 6 Clear" in notes and "Gerstley Heavy" in notes)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for f in FAIL:
            print(f"  - {f}")
    return len(FAIL) == 0


def _raises_value_error(items_a, items_b, steps) -> bool:
    try:
        generate_line_blend(items_a, items_b, steps)
        return False
    except ValueError:
        return True


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
