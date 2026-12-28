"""
Line blend generation: the standard glaze-testing technique of firing a
series of recipes that blend two existing ones at different ratios
(e.g. 100/0, 75/25, 50/50, 25/75, 0/100) to find a sweet spot between
them. Pure logic, no Qt, no database -- operates on plain (material_id,
amount, is_addition) items and returns plain data; ui/line_blend_dialog.py
is the thin Qt wrapper that saves the results as new Recipe rows.

Both base-glaze rows and colorant/addition rows are blended by the same
ratio at each step (a material present in only one parent recipe scales
down proportionally rather than disappearing outright at a ratio below
100%) -- this treats the two parent recipes as whole formulations being
blended, matching how a physical line blend is actually mixed (X grams
of batch A plus Y grams of batch B), rather than blending the base and
colorants as if they were independent decisions.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BlendItem:
    material_id: int
    amount: float
    is_addition: bool = False


@dataclass
class BlendStep:
    ratio_a: float  # 0-100, this step's share of recipe A
    ratio_b: float  # 100 - ratio_a, this step's share of recipe B
    items: list[BlendItem] = field(default_factory=list)


def generate_line_blend(
    items_a: list[BlendItem],
    items_b: list[BlendItem],
    steps: int,
) -> list[BlendStep]:
    """`steps` evenly-spaced blend recipes from 100% A / 0% B down to 0%
    A / 100% B inclusive (steps=5 -> ratios 100,75,50,25,0). Raises
    ValueError for steps < 2 (need at least both endpoints to be a line
    blend at all)."""
    if steps < 2:
        raise ValueError("steps must be at least 2 (the 100%/0% endpoints)")
    result = []
    for i in range(steps):
        ratio_a = 100.0 * (steps - 1 - i) / (steps - 1)
        ratio_b = 100.0 - ratio_a
        result.append(BlendStep(ratio_a=ratio_a, ratio_b=ratio_b, items=_merge_items(items_a, ratio_a, items_b, ratio_b)))
    return result


def _merge_items(
    items_a: list[BlendItem],
    ratio_a: float,
    items_b: list[BlendItem],
    ratio_b: float,
) -> list[BlendItem]:
    base_amounts: dict[int, float] = {}
    addition_amounts: dict[int, float] = {}
    order: list[int] = []
    seen: set[int] = set()
    for items, ratio in ((items_a, ratio_a), (items_b, ratio_b)):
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
            # Same material used as a base ingredient in one parent
            # recipe and as a colorant in the other -- can't be two rows
            # (a recipe can only list a given material once), so combine
            # into a single row, keeping it in whichever bucket
            # contributed more (an unusual coincidence either way).
            merged.append(BlendItem(material_id=mid, amount=base_amt + add_amt, is_addition=add_amt > base_amt))
        elif base_amt > 0:
            merged.append(BlendItem(material_id=mid, amount=base_amt, is_addition=False))
        elif add_amt > 0:
            merged.append(BlendItem(material_id=mid, amount=add_amt, is_addition=True))
    return merged


def blend_recipe_name(name_a: str, ratio_a: float, name_b: str, ratio_b: float) -> str:
    return f"{name_a} / {name_b} ({ratio_a:.0f}/{ratio_b:.0f})"


def blend_recipe_notes(name_a: str, ratio_a: float, name_b: str, ratio_b: float) -> str:
    return f'Line blend: {ratio_a:.0f}% "{name_a}" + {ratio_b:.0f}% "{name_b}".'
