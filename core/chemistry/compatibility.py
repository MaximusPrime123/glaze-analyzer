"""
Glaze/clay-body thermal-expansion compatibility check: crazing and
shivering are the two classic failure modes of a COE (coefficient of
thermal expansion) mismatch between a glaze and the clay body it's
fired on, and unlike some of this engine's other estimates, the
underlying physics here is standard, non-controversial ceramics
knowledge (see e.g. Hesselberth & Roy, "Mastering Cone 6 Glazes";
digitalfire.com's "Crazing"/"Shivering" glossary entries):

- Glaze COE noticeably HIGHER than the body's: the glaze wants to
  contract more than the body as both cool, but it's already rigid and
  bonded to the body -- it ends up under TENSION, which shows as fine
  crack lines (CRAZING), often not until hours or days after firing.
- Glaze COE noticeably LOWER than the body's: the glaze wants to
  contract less than the body, so the body squeezes it as it cools --
  the glaze ends up under COMPRESSION, which can cause it to flake off
  at edges/rims (SHIVERING) -- a genuine safety concern on functional
  ware (sharp flakes in food).

What IS a simplification here: this only compares two single COE
numbers. Real compatibility also depends on glaze thickness, body
compression strength, glaze layering/engobes, and how accurately either
COE number is actually known (this app's own glaze-side number is
itself an ESTIMATE -- see coe.py). Always confirm with a real fired
test (a straight edge across a glazed, cooled test tile for crazing; a
listen/look for edge flaking over the following days for shivering) --
this is a heads-up on where to look, not a certification either way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# Mismatch thresholds, in x10^-7/degC (same units as coe.py's
# COEResult.coe_x10_7_per_c) -- generally-cited ballpark figures for
# when a COE difference starts to matter, not a precise cutoff (real
# tolerance varies by body strength and glaze thickness).
MODERATE_MISMATCH_THRESHOLD = 10.0
HIGH_MISMATCH_THRESHOLD = 20.0


@dataclass
class CompatibilityResult:
    glaze_coe: float
    body_coe: Optional[float] = None
    diff: Optional[float] = None  # glaze_coe - body_coe; positive leans toward crazing, negative toward shivering
    risk_zone: str = "unknown"  # "unknown" / "low" / "moderate" / "high"
    direction: Optional[str] = None  # "crazing" / "shivering" / None
    warnings: list[str] = field(default_factory=list)


def check_glaze_body_compatibility(
    glaze_coe: float,
    body_coe: Optional[float],
    *,
    coe_is_estimate: bool = True,
) -> CompatibilityResult:
    """Compare glaze and body expansion.

    `coe_is_estimate` is False when the glaze COE is a measured value, so the
    caveat does not incorrectly call a dilatometer reading an estimate.
    """
    result = CompatibilityResult(glaze_coe=glaze_coe, body_coe=body_coe)

    if body_coe is None:
        result.warnings.append(
            "No clay body selected (or the selected body has no COE on "
            "file) -- pick one with a known COE to check crazing/"
            "shivering compatibility."
        )
        return result

    diff = glaze_coe - body_coe
    result.diff = diff
    abs_diff = abs(diff)

    if abs_diff <= MODERATE_MISMATCH_THRESHOLD:
        result.risk_zone = "low"
    else:
        result.direction = "crazing" if diff > 0 else "shivering"
        result.risk_zone = "high" if abs_diff > HIGH_MISMATCH_THRESHOLD else "moderate"

    if result.direction == "crazing":
        result.warnings.append(
            f"Glaze COE is ~{diff:.0f} x10⁻⁷/°C higher than this body -- "
            "the glaze wants to contract more than the body on cooling, "
            "putting it under tension. Elevated crazing risk (fine crack "
            "lines, sometimes not visible until hours or days after "
            "firing) -- check a cooled test tile against a straight edge."
        )
    elif result.direction == "shivering":
        result.warnings.append(
            f"Glaze COE is ~{-diff:.0f} x10⁻⁷/°C lower than this body -- "
            "the glaze wants to contract less than the body on cooling, "
            "putting it under compression. Elevated shivering risk "
            "(glaze flaking off at edges/rims) -- a genuine safety "
            "concern on functional ware, not just cosmetic."
        )

    if coe_is_estimate:
        result.warnings.append(
            "This compares two single COE numbers (this recipe's own COE is "
            "itself an estimate -- see its own caveats) -- real compatibility "
            "also depends on glaze thickness, body strength, and how "
            "accurately either number is actually known. Always confirm with "
            "a real fired test, not this comparison alone."
        )
    else:
        result.warnings.append(
            "This compares the measured glaze COE with the body's COE -- real "
            "compatibility also depends on glaze thickness, body strength, and "
            "how accurately the body's number is known. Always confirm with "
            "a real fired test, not this comparison alone."
        )

    return result
