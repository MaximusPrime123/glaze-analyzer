"""
Raw-materials breakdown for a triaxial blend: given the dry-percent
grid core.triaxial.generate_triaxial_blend() produces, how many grams
of each material (and how much water) are needed to actually mix one
test cup of each -- plus the running total across the whole grid, for a
shopping list before you start weighing anything out.

Pure logic, no Qt, no database, same split as core/triaxial.py and
ui/inventory_logic.py. Deliberately its own module rather than living in
core/triaxial.py: triaxial.py only knows dry-material ratios (a
formulation question), while this module answers a batch-weight
question (how much of that formulation to physically mix) -- the same
separation the rest of this app already keeps between ratio math
(core/blends.py) and batch-weight math (core/specific_gravity.py,
ui/inventory_logic.py).

Each test cup's dry weight comes from
core.specific_gravity.dry_weight_for_target_volume: you say how much
finished glaze you want per cup and at what specific gravity, and an
optional spare/wastage allowance inflates the mixed volume above that
(accounting for what's lost to the mixing container, brush, dipping
tongs, etc.) -- the same two-step "target volume+SG -> dry weight and
water" chain the studio calculators this was modeled on use, just
applied once per test cup instead of once for a whole batch.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    dry_weight_for_target_volume,
    water_to_add_for_target_sg,
)
from core.triaxial import TriaxialPoint


@dataclass
class MaterialAmount:
    material_id: int
    grams: float
    is_addition: bool = False


@dataclass
class TestCupBatch:
    row: int
    ratio_1: float
    ratio_2: float
    ratio_3: float
    dry_weight_g: float  # total dry material for this one test cup, spare allowance included
    water_g: float
    materials: list[MaterialAmount] = field(default_factory=list)


def compute_triaxial_batch(
    points: list[TriaxialPoint],
    test_volume_ml: float,
    target_sg: float,
    spare_percent: float = 0.0,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
) -> tuple[list[TestCupBatch], list[str]]:
    """One TestCupBatch per triaxial grid point, each scaled to
    `test_volume_ml` of finished glaze at `target_sg` (inflated by
    `spare_percent` before the dry/water split, so the allowance covers
    loss during mixing rather than shrinking the usable amount).
    Returns ([], [explanation]) instead of raising for the same "can't
    tell" situations core.specific_gravity's functions return None for,
    mirroring compute_batch_needs' (needs, notes) shape."""
    if not points:
        return [], ["Generate the triaxial grid first."]
    if test_volume_ml <= 0:
        return [], ["Enter a finished glaze volume per test cup (in mL) greater than zero."]
    if spare_percent < 0:
        return [], ["Spare/wastage allowance can't be negative."]

    effective_volume_ml = test_volume_ml * (1.0 + spare_percent / 100.0)
    dry_weight_g = dry_weight_for_target_volume(effective_volume_ml, target_sg, dry_material_sg)
    if dry_weight_g is None:
        return [], [
            f"Target SG {target_sg:g} isn't achievable with a dry-material SG of "
            f"{dry_material_sg:g} -- pick a target SG between 1.0 and {dry_material_sg:g}."
        ]
    water_g = water_to_add_for_target_sg(dry_weight_g, target_sg, dry_material_sg)

    cups: list[TestCupBatch] = []
    for point in points:
        total_percent = sum(it.amount for it in point.items)
        if total_percent <= 0:
            continue  # an empty grid point (shouldn't happen for valid corner recipes) -- nothing to weigh out
        materials = [
            MaterialAmount(
                material_id=it.material_id,
                grams=(it.amount / total_percent) * dry_weight_g,
                is_addition=it.is_addition,
            )
            for it in point.items
        ]
        cups.append(
            TestCupBatch(
                row=point.row,
                ratio_1=point.ratio_1,
                ratio_2=point.ratio_2,
                ratio_3=point.ratio_3,
                dry_weight_g=dry_weight_g,
                water_g=water_g,
                materials=materials,
            )
        )
    return cups, []


def aggregate_materials(cups: list[TestCupBatch]) -> list[MaterialAmount]:
    """Total grams of each material across every test cup -- the
    shopping-list view: how much of each raw material to actually weigh
    out before mixing the whole grid, rather than cup by cup."""
    totals: dict[int, float] = {}
    is_addition_by_id: dict[int, bool] = {}
    for cup in cups:
        for m in cup.materials:
            totals[m.material_id] = totals.get(m.material_id, 0.0) + m.grams
            # If a material is a base ingredient in any cup, list it as a
            # base ingredient in the shopping total rather than as an addition.
            is_addition_by_id[m.material_id] = (
                is_addition_by_id.get(m.material_id, True) and m.is_addition
            )
    return [
        MaterialAmount(material_id=mid, grams=grams, is_addition=is_addition_by_id[mid])
        for mid, grams in sorted(totals.items())
    ]


def total_dry_weight_g(cups: list[TestCupBatch]) -> float:
    return sum(c.dry_weight_g for c in cups)


def total_water_g(cups: list[TestCupBatch]) -> float:
    return sum(c.water_g for c in cups)
