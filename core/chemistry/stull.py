"""
Stull chart plotting data.

R.T. Stull's 1912 chart plots glazes by SiO2 (x-axis) vs Al2O3 (y-axis)
UMF values (flux normalized to 1.0) and empirically regions the result
into zones: unfused/underfired in the low-SiO2 corner, dry/devitrified
in the low-Al2O3-high-SiO2 corner, and a "mature" band in between that
further splits into matte/semi-matte/glossy by SiO2:Al2O3 ratio. See
digitalfire.com/glossary/stull+chart and wiki.glazy.org's "Understanding
the Stull chart" for the underlying description; stullatlas.app is a
modern example of plotting UMF points this same way.

This module does NOT digitize Stull's original hand-drawn empirical
region boundaries (no reliably reproducible numeric digitization of the
1912 tile-test chart appears to be publicly published) -- instead it
builds an approximate boundary model from the same published per-cone
Al2O3/SiO2 target windows used by cone.py (a "mature zone" = falls
inside at least one published cone's window) plus documented SiO2:Al2O3
surface thresholds for the matte/satin/glossy split within that zone.
Treat region boundaries as illustrative guidance, not a substitute for
a physical test tile -- this is explicitly a simplification of the
classical relationship, consistent with the rest of this engine's
estimate-only outputs.

We build the ACTUAL PLOTTING DATA here (x/y coordinates + region label
+ suggested axis bounds); rendering the chart itself is a later UI-phase
concern.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult

# Suggested default plot bounds, roughly spanning the practical range
# covered by CONE_UMF_RANGES across all cones (SiO2 ~1.5-6.5, Al2O3
# ~0.1-0.65), with a little padding so edge points aren't clipped.
DEFAULT_PLOT_BOUNDS = {"x_min": 0.0, "x_max": 7.0, "y_min": 0.0, "y_max": 0.75}

UNDERFIRED_SIO2_THRESHOLD = 1.5       # UMF units; below this, insufficient glass former to form a continuous melt
DEVITRIFICATION_AL2O3_THRESHOLD = 0.12  # UMF units; below this + high SiO2, dry/devitrified/crawly
DEVITRIFICATION_SIO2_THRESHOLD = 5.5
CRAZING_SIGNAL_AL2O3_THRESHOLD = 0.12   # thin/weak glass network -> elevated craze/durability risk signal

# "Too refractory to melt regardless of firing" -- outside the highest
# published cone-11 window on the high side. Derived from CONE_UMF_RANGES
# itself (not a separately-invented number) so it can never drift out of
# sync with the cone-window data it's meant to sit just outside of.
UNFUSED_SIO2_THRESHOLD = ref.CONE_UMF_RANGES["11"]["SiO2"][1]
UNFUSED_AL2O3_THRESHOLD = ref.CONE_UMF_RANGES["11"]["Al2O3"][1]


@dataclass
class StullPosition:
    x_sio2: float
    y_al2o3: float
    si_al_ratio: Optional[float]
    region: str = "unknown"
    surface_prediction: Optional[str] = None  # 'glossy' / 'satin' / 'matte', only set inside the mature zone
    fire_range_used: Optional[str] = None
    plot_bounds: dict = field(default_factory=lambda: dict(DEFAULT_PLOT_BOUNDS))
    warnings: list[str] = field(default_factory=list)


def _in_any_cone_window(al2o3: float, sio2: float) -> list[str]:
    hits = []
    for cone, window in ref.CONE_UMF_RANGES.items():
        lo_a, hi_a = window["Al2O3"]
        lo_s, hi_s = window["SiO2"]
        if lo_a <= al2o3 <= hi_a and lo_s <= sio2 <= hi_s:
            hits.append(cone)
    return hits


def highest_gloss_ratio(fire_range: str) -> float:
    """The SiO2:Al2O3 molar ratio at which this model's mature band
    reaches its glossiest tier for a given firing range -- the same
    threshold `classify_stull_region` uses for its glossy/satin split,
    exposed separately so the chart widget can draw it as a reference
    line ("Highest Gloss") without duplicating the number."""
    return ref.SURFACE_THRESHOLDS_BY_FIRE_RANGE[fire_range]["glossy"]


def classify_stull_region(sio2: float, al2o3: float, fire_range: str = "mid_range") -> tuple[str, Optional[str]]:
    """Classify a raw (SiO2, Al2O3) UMF pair into an approximate Stull-
    chart region, returning (region, surface_prediction) -- surface_
    prediction ('glossy'/'satin'/'matte') is only set for the mature
    bands, None otherwise. `fire_range` ('low_fire'/'mid_range'/
    'high_fire') selects which Si:Al ratio thresholds apply to the
    matte/satin/glossy split; pass a specific recipe's own fire range
    when known, or 'mid_range' as a reasonable default (e.g. when
    painting a chart's background regions with no specific recipe in
    context).

    Regions, checked in priority order (first match wins) so every point
    in the plot gets exactly one region -- built from the same threshold
    constants the rest of this module already used for point-by-point
    warnings, just promoted to full mutually-exclusive zones instead of
    only a pass/fail check on one specific recipe's point:

    - underfired: SiO2 too low to form a continuous melt at all.
    - devitrification: high SiO2 + very low Al2O3 -- excess free silica,
      too little stabilizer; classic dry/crawly corner.
    - unfused: SiO2 AND Al2O3 both beyond the highest published cone-11
      window at once -- too refractory to melt regardless of firing.
      (Deliberately AND, not OR: Al2O3 alone running high is completely
      normal for matte glazes -- mattes are typically higher-Al2O3 than
      glossy glazes at the same cone -- so a high Al2O3 by itself isn't
      evidence of anything unfireable, only the combination is.)
    - crazed: very low Al2O3 outside the devitrification corner -- thin,
      weak glass network, elevated crazing/durability risk.
    - mature_glossy / mature_satin / mature_matte: inside a published
      per-cone window, split by Si:Al ratio.
    - outside_mapped_range: none of the above -- behavior unpredictable
      from chemistry alone.
    """
    if sio2 < UNDERFIRED_SIO2_THRESHOLD:
        return "underfired", None
    if al2o3 < DEVITRIFICATION_AL2O3_THRESHOLD and sio2 > DEVITRIFICATION_SIO2_THRESHOLD:
        return "devitrification", None
    if sio2 > UNFUSED_SIO2_THRESHOLD and al2o3 > UNFUSED_AL2O3_THRESHOLD:
        return "unfused", None
    if al2o3 < CRAZING_SIGNAL_AL2O3_THRESHOLD:
        return "crazed", None
    if _in_any_cone_window(al2o3, sio2):
        thresholds = ref.SURFACE_THRESHOLDS_BY_FIRE_RANGE[fire_range]
        ratio = sio2 / al2o3
        if ratio >= thresholds["glossy"]:
            surface = "glossy"
        elif ratio >= thresholds["satin"]:
            surface = "satin"
        else:
            surface = "matte"
        return f"mature_{surface}", surface
    return "outside_mapped_range", None


def stull_chart_position(umf: UMFResult, target_cone: Optional[str] = None) -> StullPosition:
    """Compute the (SiO2, Al2O3) UMF coordinate for plotting on a Stull
    chart and classify it into an approximate region. `target_cone`
    (e.g. "6") is optional context used only to pick which fire-range
    surface thresholds (low/mid/high-fire) to apply when the point falls
    in the mature zone spanning multiple cones."""
    sio2 = umf.ro2.get("SiO2", 0.0)
    al2o3 = umf.r2o3.get("Al2O3", 0.0)

    pos = StullPosition(x_sio2=sio2, y_al2o3=al2o3, si_al_ratio=umf.si_al_ratio)

    if sio2 <= 0 or al2o3 <= 0:
        pos.region = "undefined"
        pos.warnings.append(
            "Recipe is missing SiO2 and/or Al2O3 in its UMF -- cannot "
            "place it on a Stull chart."
        )
        return pos

    matching_cones = _in_any_cone_window(al2o3, sio2)
    if target_cone and target_cone in matching_cones:
        fire_range = ref.fire_range_for_cone(target_cone)
    elif matching_cones:
        fire_range = ref.fire_range_for_cone(matching_cones[len(matching_cones) // 2])
    else:
        fire_range = "mid_range"  # unused fallback -- classify_stull_region only consults fire_range for mature bands, and matching_cones is empty here

    pos.region, pos.surface_prediction = classify_stull_region(sio2, al2o3, fire_range)
    if pos.region.startswith("mature"):
        pos.fire_range_used = fire_range

    if pos.region == "underfired":
        pos.warnings.append(
            "Very low SiO2 (UMF < 1.5) -- likely too little glass former "
            "to develop a continuous melt; expect a dry, unfused, or "
            "powdery surface regardless of Al2O3."
        )
    elif pos.region == "devitrification":
        pos.warnings.append(
            "High SiO2 with very low Al2O3 -- classic devitrification/"
            "dry-surface corner; excess free silica with too little "
            "stabilizer to hold a stable glass. Often crawly or matte-"
            "by-accident rather than durable."
        )
        pos.warnings.append(
            "Al2O3 UMF is quite low (< 0.12) -- thin/weak glass network, "
            "an additional elevated crazing/durability risk signal "
            "independent of the region classification above."
        )
    elif pos.region == "unfused":
        pos.warnings.append(
            "SiO2 AND Al2O3 UMF both exceed the highest published cone-11 "
            "window at once -- likely too refractory to fully melt at any "
            "commonly-used stoneware/porcelain temperature, regardless of "
            "how it's fired. Expect a dry, underfired-looking surface even "
            "at a high cone."
        )
    elif pos.region == "crazed":
        pos.warnings.append(
            "Al2O3 UMF is very low (< 0.12) -- thin, weak glass network. "
            "Elevated risk of crazing and reduced durability even where "
            "SiO2 alone looks reasonable."
        )
    elif pos.region == "outside_mapped_range":
        pos.warnings.append(
            "This point doesn't fall inside any published cone's "
            "Al2O3/SiO2 window and isn't clearly in the underfired or "
            "devitrification corners either -- treat its behavior as "
            "unpredictable from chemistry alone and test it."
        )

    pos.warnings.append(
        "Region boundaries are an approximate, illustrative simplification "
        "of the classical Stull relationship (not a digitization of the "
        "original 1912 empirical chart) -- a starting estimate, not a "
        "substitute for a physical test tile."
    )

    return pos
