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
    dry_weight_for_finished_volume,
    top_up_for_target_sg,
    volume_to_ml,
    US_PINT_ML,
    US_QUART_ML,
    US_GALLON_ML,
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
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

    print("== top_up_for_target_sg ==")
    dry, material_sg, target = 1000.0, DEFAULT_DRY_MATERIAL_SG, DEFAULT_TARGET_SG
    measured_water = water_to_add_for_target_sg(dry, 1.40, material_sg)
    thin_weight = dry + measured_water
    thin = top_up_for_target_sg(1.40, thin_weight, target, material_sg)
    check(
        "a measured SG below the target says to add dry material",
        thin is not None and thin[0] == "dry" and abs(thin[1] - 178.57) < 0.05,
        str(thin),
    )
    dry_added = thin[1] if thin is not None else 0.0
    check(
        "adding that dry material reaches the exact target SG",
        close(
            sg_from_weight_volume(
                thin_weight + dry_added,
                (dry + dry_added) / material_sg + measured_water,
            ),
            target,
            tol=1e-9,
        ),
    )
    measured_water = water_to_add_for_target_sg(dry, 1.50, material_sg)
    thick_weight = dry + measured_water
    thick = top_up_for_target_sg(1.50, thick_weight, target, material_sg)
    check(
        "a measured SG above the target says to add water",
        thick is not None and thick[0] == "water" and abs(thick[1] - 133.33) < 0.05,
        str(thick),
    )
    water_added = thick[1] if thick is not None else 0.0
    check(
        "adding that water reaches the exact target SG",
        close(
            sg_from_weight_volume(
                thick_weight + water_added,
                dry / material_sg + measured_water + water_added,
            ),
            target,
            tol=1e-9,
        ),
    )
    check(
        "a bucket already at the target needs no top-up",
        top_up_for_target_sg(target, 1000.0, target, material_sg) == ("at_target", 0.0),
    )
    check(
        "top-up returns None for numbers the model cannot solve",
        top_up_for_target_sg(1.40, 0.0) is None
        and top_up_for_target_sg(1.40, -5.0) is None
        and top_up_for_target_sg(1.0, 1000.0) is None
        and top_up_for_target_sg(2.8, 1000.0) is None
        and top_up_for_target_sg(1.40, 1000.0, 1.0) is None
        and top_up_for_target_sg(1.40, 1000.0, material_sg) is None,
    )
    check(
        "top-up scales linearly with the slurry weight left",
        thick is not None
        and close(top_up_for_target_sg(1.50, 2 * thick_weight, target, material_sg)[1], 2 * thick[1]),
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

    print("== finished volume in pints, quarts, gallons or mL ==")
    check("a quart is two US pints", close(US_QUART_ML, 2 * US_PINT_ML))
    check("a gallon is four US quarts", close(US_GALLON_ML, 4 * US_QUART_ML))
    check("mL passes through unchanged", volume_to_ml(250.0, "mL") == 250.0)
    check("one pint is 473.176 mL", close(US_PINT_ML, 473.176473, tol=1e-6))
    check("an unknown volume unit returns None", volume_to_ml(1.0, "cup") is None)
    check(
        "zero or negative volume returns None",
        volume_to_ml(0.0, "pint") is None and volume_to_ml(-1.0, "gallon") is None,
    )

    pint_dry = dry_weight_for_finished_volume(1.0, "pint", 1.45, DEFAULT_DRY_MATERIAL_SG)
    check(
        "a pint at SG 1.45 matches the same volume in mL",
        pint_dry is not None
        and close(pint_dry, dry_weight_for_target_volume(US_PINT_ML, 1.45, DEFAULT_DRY_MATERIAL_SG)),
        str(pint_dry),
    )
    check(
        "a pint at SG 1.45 needs about 355 g dry",
        pint_dry is not None and abs(pint_dry - 354.88) < 0.05,
        str(pint_dry),
    )
    check(
        "a quart needs twice a pint and a gallon eight times",
        close(
            dry_weight_for_finished_volume(1.0, "quart", 1.45),
            2 * pint_dry,
        )
        and close(
            dry_weight_for_finished_volume(1.0, "gallon", 1.45),
            8 * pint_dry,
        ),
    )
    pint_water = water_to_add_for_target_sg(pint_dry, 1.45, DEFAULT_DRY_MATERIAL_SG)
    check(
        "the pint's dry weight plus its water reproduces the pint volume",
        pint_water is not None
        and close(pint_dry / DEFAULT_DRY_MATERIAL_SG + pint_water, US_PINT_ML),
        str(pint_dry / DEFAULT_DRY_MATERIAL_SG + pint_water),
    )
    check(
        "an unachievable target SG or unknown unit returns None",
        dry_weight_for_finished_volume(1.0, "pint", 1.0) is None
        and dry_weight_for_finished_volume(1.0, "pint", DEFAULT_DRY_MATERIAL_SG) is None
        and dry_weight_for_finished_volume(1.0, "cup", 1.45) is None,
    )
    check(
        "a gallon at SG 1.45 needs about 2839 g dry",
        abs(dry_weight_for_finished_volume(1.0, "gallon", 1.45) - 2839.06) < 0.05,
        str(dry_weight_for_finished_volume(1.0, "gallon", 1.45)),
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
