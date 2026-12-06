"""
COE (coefficient of thermal expansion) ESTIMATE.

*** This is an estimate, not a substitute for physical testing/dilatometry. ***
Real thermal expansion depends on the full fired microstructure (crystal
content, phase separation, cooling rate, interactions between oxides)
in ways a linear per-oxide additive model cannot capture. Use this to
narrow down likely fit problems (obvious craze/shiver risk) before
testing, not to certify a glaze/body pairing. Always confirm with a
test tile and, ideally, a dilatometer reading before committing a glaze
to production use.

Method: English & Turner (1927), weight-fraction basis (per the
project's chosen convention -- see reference_data.py module docstring
for the full sourcing/cross-validation notes and known limitations,
especially the B2O3 "boric oxide anomaly" and Li2O's documented
non-linearity above ~5 mol%).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult


@dataclass
class COEResult:
    coe_x10_6_per_c: float  # x10^-6 /degC (ppm/K), ~20-300degC range
    coe_x10_7_per_c: float  # same value x10, the unit more commonly quoted in US studio-pottery contexts
    contributions: dict[str, float] = field(default_factory=dict)  # per-oxide contribution, x10^-6/degC
    confidence: str = "estimate"  # always -- see warnings for specifics
    warnings: list[str] = field(default_factory=list)


def estimate_coe(umf: UMFResult) -> COEResult:
    """Estimate glaze COE from a computed UMFResult's as-fired oxide
    weight-percent composition, using English & Turner weight-fraction
    factors. ESTIMATE ONLY -- see module docstring."""
    result = COEResult(coe_x10_6_per_c=0.0, coe_x10_7_per_c=0.0)

    if not umf.fired_oxide_wt_pct:
        result.warnings.append(
            "No oxide composition available (UMF calculation failed) -- "
            "cannot estimate COE."
        )
        return result

    total = 0.0
    low_confidence_oxides: list[str] = []

    for oxide, wt_pct in umf.fired_oxide_wt_pct.items():
        weight_fraction = wt_pct / 100.0

        if oxide in ref.COE_FACTORS_HIGH_CONFIDENCE:
            factor = ref.COE_FACTORS_HIGH_CONFIDENCE[oxide]
        elif oxide == "B2O3":
            factor = ref.COE_FACTOR_B2O3
            low_confidence_oxides.append(oxide)
        elif oxide in ref.COE_FACTORS_SUPPLEMENTARY:
            factor = ref.COE_FACTORS_SUPPLEMENTARY[oxide]
            low_confidence_oxides.append(oxide)
        else:
            # Colorants/opacifiers/unclassified: treated as ~0 contribution.
            factor = 0.0

        contribution = weight_fraction * factor
        if abs(contribution) > 1e-9:
            result.contributions[oxide] = contribution
        total += contribution

    result.coe_x10_6_per_c = total
    result.coe_x10_7_per_c = total * 10.0

    # Colorant/opacifier oxides carry a flat 0 factor (see reference_data).
    # That is a deliberate simplification, but it is invisible in the number
    # unless it is said out loud -- a glaze with 8% tin or zirconia is not
    # the same as one with a trace of cobalt, and only one of those has an
    # expansion contribution worth knowing about.
    excluded_colorants = sorted(
        (
            (oxide, umf.fired_oxide_wt_pct[oxide])
            for oxide in umf.fired_oxide_wt_pct
            if oxide in ref.COE_ZERO_CONTRIBUTION_OXIDES
            and umf.fired_oxide_wt_pct[oxide] >= ref.COE_COLORANT_NOTE_MIN_WT_PCT
        ),
        key=lambda pair: pair[1],
        reverse=True,
    )
    if excluded_colorants:
        listed = ", ".join(f"{oxide} {wt_pct:.1f}%" for oxide, wt_pct in excluded_colorants[:4])
        if len(excluded_colorants) > 4:
            listed += f" and {len(excluded_colorants) - 4} more"
        result.warnings.append(
            "COE treats colorant/opacifier oxides as contributing ~0 (their "
            "expansion data is sparse and they are usually used in small "
            f"amounts), so their share is not in this number: {listed}. "
            "With that much of the recipe in them, treat this estimate as "
            "looser than usual."
        )

    if low_confidence_oxides:
        result.warnings.append(
            "COE contribution from "
            f"{', '.join(sorted(set(low_confidence_oxides)))} uses "
            "lower-confidence factors (B2O3's expansion behavior is "
            "genuinely non-linear/disputed in the literature; Li2O/SrO "
            "fall outside the original English & Turner oxide set). "
            "Treat this estimate as looser than usual if these oxides "
            "make up a large share of the recipe."
        )

    li2o_umf_pct = umf.flux.get("Li2O", 0.0) * 100.0
    if li2o_umf_pct > ref.LI2O_UNRELIABLE_THRESHOLD_MOL_PCT:
        result.warnings.append(
            f"UMF Li2O is {li2o_umf_pct:.1f}% of flux, above the ~"
            f"{ref.LI2O_UNRELIABLE_THRESHOLD_MOL_PCT:.0f}% level where "
            "lithium's expansion contribution is documented to stop "
            "behaving linearly (high ionic mobility can cause crazing "
            "even when the calculated COE looks safe). Treat this "
            "estimate with extra caution."
        )

    b2o3_umf = umf.r2o3.get("B2O3", 0.0)
    if b2o3_umf > ref.B2O3_LOWER_CONFIDENCE_THRESHOLD_UMF:
        result.warnings.append(
            f"UMF B2O3 is {b2o3_umf:.2f} (flux=1 basis), a high-boron "
            "glaze. The boric oxide anomaly means this estimate is "
            "particularly unreliable here -- prioritize a physical test "
            "tile / dilatometer reading for this recipe."
        )

    result.warnings.append(
        "COE is an ESTIMATE from an additive oxide model -- it does not "
        "account for crystal content, phase separation, or firing/"
        "cooling schedule, and is not a substitute for a dilatometer "
        "reading or a real crazing/shivering test on your clay body."
    )

    return result
