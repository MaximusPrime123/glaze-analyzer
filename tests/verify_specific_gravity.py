"""
Validation suite for core/specific_gravity.py. Pure logic, no Qt, no
database.

Run: python tests/verify_specific_gravity.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.specific_gravity import (
    sg_from_weight_volume,
    water_to_add_for_target_sg,
    dry_weight_for_target_volume,
    DEFAULT_DRY_MATERIAL_SG,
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
    print("== sg_from_weight_volume ==")
    check("100g in 100mL is pure water, SG 1.0", sg_from_weight_volume(100.0, 100.0) == 1.0)
    check("145g in 100mL is a typical dipping-range SG (1.45)", sg_from_weight_volume(145.0, 100.0) == 1.45)
    check("zero volume returns None (can't divide by it)", sg_from_weight_volume(100.0, 0.0) is None)
    check("negative volume returns None", sg_from_weight_volume(100.0, -5.0) is None)
    check("negative weight returns None", sg_from_weight_volume(-5.0, 100.0) is None)
    check("scale-invariant -- doubling both weight and volume doesn't change SG", sg_from_weight_volume(200.0, 200.0) == sg_from_weight_volume(100.0, 100.0))

    print("== water_to_add_for_target_sg ==")
    water = water_to_add_for_target_sg(1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG)
    check("water_to_add_for_target_sg returns a positive amount for a normal target", water is not None and water > 0, str(water))

    # Round-trip: mixing the predicted water back in via sg_from_weight_volume
    # (weight = dry + water, volume = dry/dry_material_sg + water, since
    # water's own volume in mL == its weight in g) should reproduce the
    # target SG exactly -- this is the same algebraic identity the
    # function is derived from, checked numerically rather than trusted
    # by inspection.
    dry, target, material_sg = 1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG
    water = water_to_add_for_target_sg(dry, target, material_sg)
    total_weight = dry + water
    total_volume = dry / material_sg + water
    check(
        "predicted water reproduces the exact target SG when mixed back in",
        close(sg_from_weight_volume(total_weight, total_volume), target, tol=1e-9),
        f"got {sg_from_weight_volume(total_weight, total_volume)}",
    )

    check(
        "a higher target SG (thicker slurry) needs less water than a lower one",
        water_to_add_for_target_sg(1000.0, 1.50, DEFAULT_DRY_MATERIAL_SG)
        < water_to_add_for_target_sg(1000.0, 1.40, DEFAULT_DRY_MATERIAL_SG),
    )
    check(
        "target SG at or above the dry material's own SG is unachievable -- returns None",
        water_to_add_for_target_sg(1000.0, DEFAULT_DRY_MATERIAL_SG, DEFAULT_DRY_MATERIAL_SG) is None
        and water_to_add_for_target_sg(1000.0, DEFAULT_DRY_MATERIAL_SG + 0.1, DEFAULT_DRY_MATERIAL_SG) is None,
    )
    check(
        "target SG at or below 1.0 (thinner than water) is unachievable -- returns None",
        water_to_add_for_target_sg(1000.0, 1.0, DEFAULT_DRY_MATERIAL_SG) is None
        and water_to_add_for_target_sg(1000.0, 0.9, DEFAULT_DRY_MATERIAL_SG) is None,
    )
    check("zero or negative dry weight returns None", water_to_add_for_target_sg(0.0, 1.45) is None and water_to_add_for_target_sg(-5.0, 1.45) is None)
    check(
        "water_to_add_for_target_sg scales linearly with dry batch weight",
        close(
            water_to_add_for_target_sg(2000.0, 1.45, DEFAULT_DRY_MATERIAL_SG),
            2 * water_to_add_for_target_sg(1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG),
        ),
    )

    print("== dry_weight_for_target_volume ==")
    dry_for_volume = dry_weight_for_target_volume(1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG)
    check("dry_weight_for_target_volume returns a positive amount for a normal target", dry_for_volume is not None and dry_for_volume > 0, str(dry_for_volume))

    # Round-trip through water_to_add_for_target_sg: mixing the predicted
    # dry weight with its predicted water should reproduce the original
    # target volume at the target SG exactly -- same algebraic identity
    # as the water_to_add_for_target_sg round-trip above, checked the
    # other direction (starting from a target volume instead of a
    # starting dry weight).
    volume, target, material_sg = 1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG
    dry = dry_weight_for_target_volume(volume, target, material_sg)
    water = water_to_add_for_target_sg(dry, target, material_sg)
    total_weight = dry + water
    total_volume = dry / material_sg + water
    check(
        "dry weight + its predicted water reproduces the original target volume",
        close(total_volume, volume),
        f"got {total_volume}",
    )
    check(
        "dry weight + its predicted water reproduces the exact target SG when mixed back in",
        close(sg_from_weight_volume(total_weight, total_volume), target, tol=1e-9),
        f"got {sg_from_weight_volume(total_weight, total_volume)}",
    )

    check(
        "a higher target SG (thicker slurry) needs more dry material for the same volume",
        dry_weight_for_target_volume(1000.0, 1.50, DEFAULT_DRY_MATERIAL_SG)
        > dry_weight_for_target_volume(1000.0, 1.40, DEFAULT_DRY_MATERIAL_SG),
    )
    check(
        "target SG at or above the dry material's own SG is unachievable -- returns None",
        dry_weight_for_target_volume(1000.0, DEFAULT_DRY_MATERIAL_SG, DEFAULT_DRY_MATERIAL_SG) is None
        and dry_weight_for_target_volume(1000.0, DEFAULT_DRY_MATERIAL_SG + 0.1, DEFAULT_DRY_MATERIAL_SG) is None,
    )
    check(
        "target SG at or below 1.0 (thinner than water) is unachievable -- returns None",
        dry_weight_for_target_volume(1000.0, 1.0, DEFAULT_DRY_MATERIAL_SG) is None
        and dry_weight_for_target_volume(1000.0, 0.9, DEFAULT_DRY_MATERIAL_SG) is None,
    )
    check("zero or negative volume returns None", dry_weight_for_target_volume(0.0, 1.45) is None and dry_weight_for_target_volume(-5.0, 1.45) is None)
    check(
        "dry_weight_for_target_volume scales linearly with target volume",
        close(
            dry_weight_for_target_volume(2000.0, 1.45, DEFAULT_DRY_MATERIAL_SG),
            2 * dry_weight_for_target_volume(1000.0, 1.45, DEFAULT_DRY_MATERIAL_SG),
        ),
    )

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
