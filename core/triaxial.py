"""
Triaxial blend generation: the three-recipe extension of the line blend
in blends.py -- instead of a line between two recipes, a triangular grid
of test points between three "corner" recipes, each point a weighted mix
of all three. Pure logic, no Qt, no database -- operates on plain
(material_id, amount, is_addition) items and returns plain data, the
same split blends.py uses so a future ui/triaxial_dialog.py can stay a
thin Qt wrapper.

Grid size is expressed as "rows" the way potters usually describe a
triaxial blend (a triangle, not a square): `rows` points along each edge,
giving rows*(rows+1)/2 test points total -- 2 rows = 3 tests (the pure
corners only), 3 rows = 6, 4 rows = 10, 5 rows = 15, 6 rows = 21.

Base-glaze rows and colorant/addition rows are blended by the same
ratio at each point (same rationale as blends.py: a material present in
only one corner recipe scales down proportionally rather than
disappearing outright below 100%), treating the three corners as whole
formulations being blended rather than base and colorants independently.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.blends import BlendItem

MIN_ROWS = 2  # 3 tests: the three pure corner recipes, no interior blends


@dataclass
class TriaxialPoint:
    row: int  # 1-indexed row from the Recipe 1 corner (row 1 = ratio_1=100 point)
    ratio_1: float  # 0-100, this point's share of recipe 1 (the "row" corner)
    ratio_2: float  # 0-100, share of recipe 2
    ratio_3: float  # 0-100, share of recipe 3 -- ratio_1 + ratio_2 + ratio_3 == 100
    items: list[BlendItem] = field(default_factory=list)


def generate_triaxial_blend(
    items_1: list[BlendItem],
    items_2: list[BlendItem],
    items_3: list[BlendItem],
    rows: int,
) -> list[TriaxialPoint]:
    """`rows` points per edge -> rows*(rows+1)/2 triaxial test points,
    each a weighted blend of all three corner recipes. Ordered row by
    row from the Recipe 1 corner (row 1: 100% recipe 1) down to the
    opposite edge (row `rows`: pure recipe 2 / recipe 3 line blend),
    left to right within each row (recipe 2's share increasing).
    Raises ValueError for rows < MIN_ROWS (need at least the three pure
    corners for this to be a triangle at all)."""
    if rows < MIN_ROWS:
        raise ValueError(f"rows must be at least {MIN_ROWS} (the three pure corner recipes)")

    resolution = rows - 1
    result = []
    for i in range(resolution, -1, -1):  # recipe 1's integer share, corner down to 0
        row_number = resolution - i + 1
        for j in range(resolution - i + 1):  # recipe 2's integer share, left to right
            k = resolution - i - j  # recipe 3's integer share
            ratio_1 = 100.0 * i / resolution
            ratio_2 = 100.0 * j / resolution
            ratio_3 = 100.0 * k / resolution
            result.append(
                TriaxialPoint(
                    row=row_number,
                    ratio_1=ratio_1,
                    ratio_2=ratio_2,
                    ratio_3=ratio_3,
                    items=_merge_items(
                        (items_1, ratio_1), (items_2, ratio_2), (items_3, ratio_3)
                    ),
                )
            )
    return result


def _merge_items(*items_and_ratios: tuple[list[BlendItem], float]) -> list[BlendItem]:
    base_amounts: dict[int, float] = {}
    addition_amounts: dict[int, float] = {}
    order: list[int] = []
    seen: set[int] = set()
    for items, ratio in items_and_ratios:
        for it in items:
            if it.material_id not in seen:
                seen.add(it.material_id)
                order.append(it.material_id)
            bucket = addition_amounts if it.is_addition else base_amounts
            bucket[it.material_id] = bucket.get(it.material_id, 0.0) + it.amount * ratio / 100.0

    merged: list[BlendItem] = []
    for mid in order:
        base_amt = base_amounts.get(mid, 0.0)
        add_amt = addition_amounts.get(mid, 0.0)
        if base_amt > 0 and add_amt > 0:
            # Same material used as a base ingredient in one corner recipe
            # and as a colorant in another -- can't be two rows (a recipe
            # can only list a given material once), so combine into a
            # single row, keeping it in whichever bucket contributed more
            # (an unusual coincidence regardless of which corner it came
            # from).
            merged.append(BlendItem(material_id=mid, amount=base_amt + add_amt, is_addition=add_amt > base_amt))
        elif base_amt > 0:
            merged.append(BlendItem(material_id=mid, amount=base_amt, is_addition=False))
        elif add_amt > 0:
            merged.append(BlendItem(material_id=mid, amount=add_amt, is_addition=True))
    return merged


def triaxial_test_count(rows: int) -> int:
    """Number of test points a given row count produces -- exposed
    separately so a UI can show "rows=4 -> 10 tests" before generating
    anything, same as the studio convention it mirrors."""
    return rows * (rows + 1) // 2


def triaxial_recipe_name(name_1: str, ratio_1: float, name_2: str, ratio_2: float, name_3: str, ratio_3: float) -> str:
    return f"{name_1}/{name_2}/{name_3} ({ratio_1:.0f}/{ratio_2:.0f}/{ratio_3:.0f})"


def triaxial_recipe_notes(name_1: str, ratio_1: float, name_2: str, ratio_2: float, name_3: str, ratio_3: float) -> str:
    return (
        f'Triaxial blend: {ratio_1:.0f}% "{name_1}" + {ratio_2:.0f}% "{name_2}" '
        f'+ {ratio_3:.0f}% "{name_3}".'
    )
