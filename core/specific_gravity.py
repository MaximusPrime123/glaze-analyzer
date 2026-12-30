"""
Specific gravity (SG) helpers for mixing a glaze slurry -- a studio-
practice tool, not a chemistry estimate: SG isn't derived from a
recipe's oxide chemistry at all, just from how much water is mixed into
a known dry weight. Most potters check SG with a simple weighed-sample
method (fill a known volume, e.g. 100 mL or a "pint cup," and weigh it)
or want to know how much water to add to a dry batch to land on a
target SG for dipping/pouring/spraying.

Three calculations, the last two solving the same underlying model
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
"""

from __future__ import annotations

from typing import Optional

DEFAULT_DRY_MATERIAL_SG = 2.5  # rough average across common glaze raw materials -- see module docstring

# Commonly cited as a typical dipping/pouring range for a glaze slurry
# (varies by application method, glaze, and personal preference) --
# shown as reference context in the UI, not a pass/fail judgment.
TYPICAL_DIPPING_SG_RANGE = (1.40, 1.50)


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
