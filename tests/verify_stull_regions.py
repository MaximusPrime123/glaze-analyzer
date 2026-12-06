"""
Validation suite for core/chemistry/stull.py's classify_stull_region()
and highest_gloss_ratio() -- the region model behind the Stull chart's
colored background (added when the chart moved from a plain scatter
plot to a full colored region map with named zones: underfired, crazed,
devitrification, unfused, matte/satin/glossy, outside-mapped-range).

Pure logic, no Qt, no database -- classify_stull_region() takes raw
(SiO2, Al2O3) UMF numbers directly.

Run: python tests/verify_stull_regions.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.stull import (
    classify_stull_region,
    highest_gloss_ratio,
    UNDERFIRED_SIO2_THRESHOLD,
    DEVITRIFICATION_AL2O3_THRESHOLD,
    DEVITRIFICATION_SIO2_THRESHOLD,
    CRAZING_SIGNAL_AL2O3_THRESHOLD,
    UNFUSED_SIO2_THRESHOLD,
    UNFUSED_AL2O3_THRESHOLD,
)
from core.chemistry import reference_data as ref

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def run():
    print("== One representative point per named region ==")

    region, surface = classify_stull_region(1.0, 0.20)
    check("very low SiO2 -> underfired", region == "underfired", region)
    check("underfired has no surface prediction", surface is None)

    region, _ = classify_stull_region(6.0, 0.05)
    check(
        "high SiO2 + very low Al2O3 -> devitrification",
        region == "devitrification",
        region,
    )

    region, _ = classify_stull_region(6.5, 0.65)
    check(
        "SiO2 AND Al2O3 both past the cone-11 window -> unfused",
        region == "unfused",
        region,
    )

    region, _ = classify_stull_region(3.0, 0.08)
    check(
        "moderate SiO2 + very low Al2O3 (not the devitrification corner) -> crazed",
        region == "crazed",
        region,
    )

    region, surface = classify_stull_region(5.5, 0.30, "mid_range")
    check("high Si:Al ratio inside a cone window -> mature_glossy", region == "mature_glossy", region)
    check("surface_prediction matches region", surface == "glossy")

    region, _ = classify_stull_region(2.5, 0.135, "mid_range")
    check(
        "Al2O3 just above the crazing threshold but below every cone window's floor -> outside_mapped_range",
        region == "outside_mapped_range",
        region,
    )

    print("== Real-recipe regression: a legitimate high-Al2O3 matte must not be called 'unfused' ==")
    # This is the actual UMF this app computes for the "Magnesia Matte"
    # reference glaze used elsewhere in the test suite (Nepheline
    # Syenite/Silica/Whiting/EPK/Dolomite) -- Al2O3 UMF ~0.657, just
    # over the old (OR-based) unfused threshold's Al2O3 side, but SiO2
    # UMF ~2.10 is completely unremarkable. A real, commonly-fired matte
    # glaze must never be classified "too refractory to melt" just for
    # running high in Al2O3 alone -- that's how mattes are supposed to
    # look. This is exactly the case that caught the OR-vs-AND bug
    # during manual verification, kept here so it can't silently regress.
    region, _ = classify_stull_region(2.10, 0.657, "mid_range")
    check(
        "high-Al2O3 matte (SiO2 ~2.10, Al2O3 ~0.657) is NOT classified 'unfused'",
        region != "unfused",
        region,
    )
    check(
        "Al2O3 alone above UNFUSED_AL2O3_THRESHOLD does not trigger 'unfused' without SiO2 also exceeding its threshold",
        classify_stull_region(3.0, UNFUSED_AL2O3_THRESHOLD + 0.05, "mid_range")[0] != "unfused",
    )
    check(
        "SiO2 alone above UNFUSED_SIO2_THRESHOLD does not trigger 'unfused' without Al2O3 also exceeding its threshold",
        classify_stull_region(UNFUSED_SIO2_THRESHOLD + 0.2, 0.30, "mid_range")[0] != "unfused",
    )
    check(
        "SiO2 and Al2O3 both above their unfused thresholds together DOES trigger 'unfused'",
        classify_stull_region(UNFUSED_SIO2_THRESHOLD + 0.2, UNFUSED_AL2O3_THRESHOLD + 0.05, "mid_range")[0]
        == "unfused",
    )

    print("== Priority ordering / mutual exclusivity ==")
    check(
        "underfired wins over every other check regardless of Al2O3",
        classify_stull_region(1.0, 0.65)[0] == "underfired",
    )
    check(
        "devitrification wins over the general crazed check at the same Al2O3",
        classify_stull_region(DEVITRIFICATION_SIO2_THRESHOLD + 0.1, DEVITRIFICATION_AL2O3_THRESHOLD - 0.01)[0]
        == "devitrification",
    )

    print("== UNFUSED thresholds are sourced from CONE_UMF_RANGES['11'], not separately invented ==")
    check(
        "UNFUSED_SIO2_THRESHOLD matches cone 11's published SiO2 upper bound",
        UNFUSED_SIO2_THRESHOLD == ref.CONE_UMF_RANGES["11"]["SiO2"][1],
    )
    check(
        "UNFUSED_AL2O3_THRESHOLD matches cone 11's published Al2O3 upper bound",
        UNFUSED_AL2O3_THRESHOLD == ref.CONE_UMF_RANGES["11"]["Al2O3"][1],
    )

    print("== highest_gloss_ratio ==")
    for fire_range in ("low_fire", "mid_range", "high_fire"):
        check(
            f"highest_gloss_ratio('{fire_range}') matches the glossy threshold used by classify_stull_region",
            highest_gloss_ratio(fire_range) == ref.SURFACE_THRESHOLDS_BY_FIRE_RANGE[fire_range]["glossy"],
        )
    check(
        "gloss ratio increases from low-fire to high-fire (more silica needed for gloss at higher temp)",
        highest_gloss_ratio("low_fire") < highest_gloss_ratio("mid_range") < highest_gloss_ratio("high_fire"),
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
