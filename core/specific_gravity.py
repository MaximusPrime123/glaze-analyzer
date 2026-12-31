"""
Specific gravity (SG) helpers for mixing a glaze slurry -- a studio-
practice tool, not a chemistry estimate: SG isn't derived from a
recipe's oxide chemistry at all, just from how much water is mixed into
a known dry weight. Most potters check SG with a simple weighed-sample
method (fill a known volume, e.g. 100 mL or a "pint cup," and weigh it)
or want to know how much water to add to a dry batch to land on a
target SG for dipping/pouring/spraying.

Four calculations, the last three solving the same underlying model
(SG = (dry + water) / (dry/dry_material_sg + water)) in different
directions:

- `sg_from_weight_volume`: SG = weight / volume directly, since 1 mL of
  water weighs 1 g by definition -- this is exactly the weighed-sample
  method described above, no assumptions needed.
- `water_to_add_for_target_sg`: predicts water needed from a dry batch
  weight and a target SG, which DOES require assuming an average
  specific gravity for the dry glaze materials themselves (real
  materials vary -- feldspars/silica/clays commonly run ~2.5-2.7,
  fritted materials somewhat lower). `DEFAULT_DRY_MATERIAL_SG` is a
  single round approximation across that range, not a per-recipe
  computed value (this app doesn't track a per-material particle
  density) -- treat this prediction as a starting point, then verify
  with an actual weighed sample once mixed, same "estimate, not a
  substitute for a real measurement" posture as the rest of this app's
  more chemistry-flavored estimates.
- `dry_weight_for_target_volume`: the other common starting point --
  "I want to end up with N mL of slurry at this SG" (e.g. a fixed test-
  cup size) rather than "I already have this much dry material" --
  predicts the dry weight needed, meant to be paired with
  `water_to_add_for_target_sg` to get the water half of the same batch.
  `dry_weight_for_finished_volume` is the same calculation for a studio
  batch measured in US pints, quarts or gallons (or mL).
- `top_up_for_target_sg`: the other direction, starting from a mixed
  bucket. Given its measured SG and the weight of slurry in it, says how
  much dry material (when SG is too low) or water (when SG is too high)
  brings it to a target SG, under the same average dry-material SG
  assumption -- again a starting point to confirm with a weighed sample.
"""

from __future__ import annotations

from typing import Optional

DEFAULT_DRY_MATERIAL_SG = 2.5  # rough average across common glaze raw materials -- see module docstring

# Commonly cited as a typical dipping/pouring range for a glaze slurry
# (varies by application method, glaze, and personal preference) --
# shown as reference context in the UI, not a pass/fail judgment.
TYPICAL_DIPPING_SG_RANGE = (1.40, 1.50)

# Starting target SG for the batch-from-volume dialog and for water estimates
# on printed sheets and bench mode when no bucket SG is recorded.
DEFAULT_TARGET_SG = 1.45

# A top-up smaller than this rounds to 0 g on screen and is not worth adding.
MIN_TOP_UP_G = 0.5

# Bounds for the target SG and dry-material SG fields.
MIN_TARGET_SG = 1.01
MAX_TARGET_SG = 3.0
MIN_DRY_MATERIAL_SG = 1.5
MAX_DRY_MATERIAL_SG = 4.0

# US liquid measure, in millilitres, for a finished glaze volume.
US_PINT_ML = 473.176473
US_QUART_ML = 946.352946
US_GALLON_ML = 3785.411784
VOLUME_UNITS_ML = {
    "mL": 1.0,
    "pint": US_PINT_ML,
    "quart": US_QUART_ML,
    "gallon": US_GALLON_ML,
}


def sg_from_weight_volume(weight_g: float, volume_ml: float) -> Optional[float]:
    """Specific gravity of a weighed slurry sample. None if the weight or the
    volume isn't positive (can't divide by zero, and a sample cannot weigh
    less than nothing)."""
    if weight_g <= 0 or volume_ml <= 0:
        return None
    return weight_g / volume_ml


def water_to_add_for_target_sg(
    dry_weight_g: float,
    target_sg: float,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
) -> Optional[float]:
    """Grams of water to mix into `dry_weight_g` of dry glaze material to
    reach `target_sg`, assuming the dry material's own average specific
    gravity is `dry_material_sg`. Derived from
    SG = (dry + water) / (dry/dry_material_sg + water) solved for water
    (1 mL water = 1 g, so "water volume" and "water weight" are the same
    number). Returns None for a target SG that isn't physically
    achievable this way: below 1.0 (thinner than water itself) or at/
    above `dry_material_sg` (would require zero or negative water)."""
    if dry_weight_g <= 0:
        return None
    if target_sg <= 1.0 or target_sg >= dry_material_sg:
        return None
    return dry_weight_g * (1.0 - target_sg / dry_material_sg) / (target_sg - 1.0)


def target_sg_limit_note(
    target_sg: float, dry_material_sg: float
) -> Optional[str]:
    """The note shown when the target SG is at or above the dry-material SG."""
    if target_sg < dry_material_sg:
        return None
    return f"Target SG must be below the dry-material SG {dry_material_sg:g}."


def top_up_for_target_sg(
    current_sg: float,
    slurry_weight_g: float,
    target_sg: float = DEFAULT_TARGET_SG,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
) -> Optional[tuple[str, float]]:
    """How to top up a mixed bucket to `target_sg`, using the same model.

    `slurry_weight_g` is the weight of mixed glaze in the bucket now.
    Returns ("dry", grams) when the measured SG is too low (add dry
    material), ("water", grams) when it is too high (add water), or
    ("at_target", 0.0) when it is already at `target_sg`. Returns None
    when the numbers cannot be solved: a slurry weight that is not
    positive, a current SG the model cannot produce (at or below 1.0, or
    at/above `dry_material_sg`), or an unachievable target SG.
    """
    if slurry_weight_g <= 0:
        return None
    if target_sg <= 1.0 or target_sg >= dry_material_sg:
        return None
    if current_sg <= 1.0 or current_sg >= dry_material_sg:
        return None
    if abs(current_sg - target_sg) < 1e-9:
        return ("at_target", 0.0)
    if current_sg < target_sg:
        dry_g = (
            slurry_weight_g
            * (target_sg / current_sg - 1.0)
            / (1.0 - target_sg / dry_material_sg)
        )
        return ("dry", dry_g)
    water_g = slurry_weight_g * (1.0 - target_sg / current_sg) / (target_sg - 1.0)
    return ("water", water_g)


def volume_to_ml(amount: float, unit: str) -> Optional[float]:
    """Millilitres for `amount` of mL, US pint, US quart or US gallon.

    None when the unit is unknown or the amount is not positive.
    """
    factor = VOLUME_UNITS_ML.get(unit)
    if factor is None or amount <= 0:
        return None
    return amount * factor


def dry_weight_for_finished_volume(
    amount: float,
    unit: str,
    target_sg: float,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
) -> Optional[float]:
    """Dry glaze weight (g) that makes `amount` of finished slurry at `target_sg`.

    `unit` is mL, pint, quart or gallon (US liquid measure). Uses the same
    model as dry_weight_for_target_volume, so water_to_add_for_target_sg on
    the result gives the water half of the same batch.
    """
    ml = volume_to_ml(amount, unit)
    if ml is None:
        return None
    return dry_weight_for_target_volume(ml, target_sg, dry_material_sg)


def dry_weight_for_target_volume(
    volume_ml: float,
    target_sg: float,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
) -> Optional[float]:
    """Grams of dry glaze material needed to make `volume_ml` of slurry
    at `target_sg` -- the same model as water_to_add_for_target_sg,
    solved for dry weight given a target *finished volume* instead
    (e.g. "50 mL per test cup") rather than a starting dry weight.
    Pass the result to water_to_add_for_target_sg(result, target_sg,
    dry_material_sg) to get the water half of the same batch -- the two
    together reproduce `volume_ml` at `target_sg` exactly, same
    round-trip identity water_to_add_for_target_sg is derived from.
    Returns None for the same unachievable inputs
    water_to_add_for_target_sg rejects (target SG at or below 1.0, or
    at/above dry_material_sg) or a non-positive volume."""
    if volume_ml <= 0:
        return None
    if target_sg <= 1.0 or target_sg >= dry_material_sg:
        return None
    return volume_ml * (target_sg - 1.0) * dry_material_sg / (dry_material_sg - 1.0)
