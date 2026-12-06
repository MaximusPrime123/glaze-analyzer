"""
Boron ("boron adequacy") chart plotting data -- a rule of thumb
popularized by Matthew Katz (Ceramic Materials Workshop): roughly 0.1
UMF B2O3 should be added for every 50 degC drop in firing temperature
below a natural cone-10 melt (~1300 degC), because lower-temperature
firings need proportionally more of a strong, low-temperature flux like
boron to reach a full glass melt. Source: Katz/CMW's published rule of
thumb, as relayed by the user, stated at three checkpoints (used
directly here, not independently re-derived or cross-checked against a
second source):

    cone 10 (~1305 degC): ~0.0-0.05 UMF B2O3
    cone 6  (~1222 degC): ~0.15 UMF B2O3
    cone 04 (~1060 degC): ~0.45-0.50 UMF B2O3

All three checkpoints fall almost exactly on one straight line:
target_b2o3_umf = max(0, (1300 - temp_c) / 500). That's the formula used
here. This is a single-source, three-point rule of thumb -- NOT
independently cross-checked against multiple tabulations the way most
of this engine's other reference numbers are (see reference_data.py's
sourcing notes). Treat it as a rough starting guide, not a requirement:
needing little or no extra boron at cone 6 and above is completely
normal, since plenty of glazes melt fine on standard alkali/alkaline-
earth fluxes alone.

Firing temperatures for cones OTHER than the three checkpoints above are
not separately sourced -- they're linearly interpolated between exactly
those three checkpoints, positioned by this engine's own CONE_ORDER
sequence (reference_data.py), and extrapolated past cone 10 using the
cone 6-10 segment's slope. Treat any non-checkpoint cone's plotted
temperature as approximate, not a precision figure.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult
from core.chemistry.cone import ConeRecommendation

# The three published checkpoints (cone label -> degC), used both as the
# target line's sourced anchors and, via approx_temp_c_for_cone(), to
# interpolate every other cone's approximate firing temperature.
_ANCHOR_CONES = ("04", "6", "10")
_ANCHOR_TEMPS_C: dict[str, float] = {"04": 1060.0, "6": 1222.0, "10": 1305.0}

REFERENCE_TEMP_C = 1300.0       # "a natural cone 10 melt" baseline, per the rule of thumb
UMF_PER_DEGREE_C = 0.1 / 50.0   # 0.002 UMF B2O3 per degC below REFERENCE_TEMP_C

DEFAULT_PLOT_BOUNDS = {"x_min": 0.0, "x_max": 0.5, "y_min": 1000.0, "y_max": 1340.0}

UNDER_TARGET_WARNING_THRESHOLD = -0.05  # actual - target UMF, below this -> "may need more boron"
OVER_TARGET_WARNING_THRESHOLD = 0.10    # actual - target UMF, above this -> "heavy boron" note


def target_b2o3_umf(temp_c: float) -> float:
    """Katz/CMW's target B2O3 UMF for a given firing temperature (degC)
    -- a straight line through the three published checkpoints, clipped
    at 0 (there's no such thing as a negative boron 'need')."""
    return max(0.0, (REFERENCE_TEMP_C - temp_c) * UMF_PER_DEGREE_C)


def approx_temp_c_for_cone(cone_label: Optional[str]) -> Optional[float]:
    """Approximate firing temperature for any cone in
    reference_data.CONE_ORDER, linearly interpolated between the three
    published checkpoints (positioned by cone ORDER, not a separately-
    sourced per-cone temperature table -- see module docstring).
    Returns None for a cone label this engine doesn't know."""
    if not cone_label or cone_label not in ref.CONE_ORDER:
        return None
    if cone_label in _ANCHOR_TEMPS_C:
        return _ANCHOR_TEMPS_C[cone_label]

    idx = ref.CONE_ORDER.index(cone_label)
    anchor_indices = [ref.CONE_ORDER.index(c) for c in _ANCHOR_CONES]

    if idx < anchor_indices[0]:
        lo_i, hi_i = anchor_indices[0], anchor_indices[1]
    elif idx > anchor_indices[-1]:
        lo_i, hi_i = anchor_indices[-2], anchor_indices[-1]
    else:
        lo_i, hi_i = next(
            (anchor_indices[i], anchor_indices[i + 1])
            for i in range(len(anchor_indices) - 1)
            if anchor_indices[i] <= idx <= anchor_indices[i + 1]
        )
    lo_c, hi_c = ref.CONE_ORDER[lo_i], ref.CONE_ORDER[hi_i]
    lo_t, hi_t = _ANCHOR_TEMPS_C[lo_c], _ANCHOR_TEMPS_C[hi_c]
    frac = (idx - lo_i) / (hi_i - lo_i)
    return lo_t + frac * (hi_t - lo_t)


def checkpoint_temp_range() -> tuple[float, float]:
    """(min, max) firing temperature actually covered by this rule's
    three published checkpoints (cone 04 to cone 10) -- used by the
    chart widget to draw the target line solid inside this range and
    dashed (an extrapolation, not a sourced value) outside it."""
    return _ANCHOR_TEMPS_C["04"], _ANCHOR_TEMPS_C["10"]


def anchor_cone_temps() -> dict[str, float]:
    """The three sourced checkpoints as {cone label: degC}, for the
    chart widget to draw as labeled reference lines (the same three
    cones the rule of thumb was actually checkpointed at -- see module
    docstring)."""
    return dict(_ANCHOR_TEMPS_C)


@dataclass
class BoronChartPosition:
    temp_c: Optional[float]
    actual_b2o3_umf: float
    target_b2o3_umf: Optional[float] = None
    cone_used: Optional[str] = None
    extrapolated: bool = False
    plot_bounds: dict = field(default_factory=lambda: dict(DEFAULT_PLOT_BOUNDS))
    warnings: list[str] = field(default_factory=list)


def boron_chart_position(umf: UMFResult, cone: ConeRecommendation) -> BoronChartPosition:
    """Where this recipe's actual B2O3 UMF sits relative to Katz/CMW's
    target line, at its own estimated firing temperature
    (`cone.closest_cone`, the single nearest-cone estimate `recommend_
    cone()` always sets when it has enough data to estimate at all)."""
    b2o3 = umf.r2o3.get("B2O3", 0.0)
    cone_label = cone.closest_cone if cone else None
    temp_c = approx_temp_c_for_cone(cone_label)

    pos = BoronChartPosition(temp_c=temp_c, actual_b2o3_umf=b2o3, cone_used=cone_label)

    if temp_c is None:
        pos.warnings.append(
            "Could not estimate a firing temperature for this recipe -- "
            "cannot place it on the boron chart."
        )
        return pos

    pos.target_b2o3_umf = target_b2o3_umf(temp_c)
    pos.extrapolated = temp_c > _ANCHOR_TEMPS_C["10"] or temp_c < _ANCHOR_TEMPS_C["04"]

    # Heavily-fluxed recipes (e.g. Gerstley-Borate-heavy low-fire glazes)
    # can run well past the default 0.5 UMF ceiling -- stretch the plot
    # rather than silently drawing the point off-canvas past the chart's
    # edge.
    x_max_needed = math.ceil(b2o3 * 1.15 * 10) / 10.0
    if x_max_needed > pos.plot_bounds["x_max"]:
        pos.plot_bounds = {**pos.plot_bounds, "x_max": x_max_needed}

    if pos.extrapolated:
        pos.warnings.append(
            f"Estimated firing temperature (~{temp_c:.0f}°C) is outside "
            "the cone 04-10 range this rule of thumb was checkpointed "
            "against -- treat the target line out here as an "
            "extrapolation, not a sourced value."
        )

    diff = pos.actual_b2o3_umf - pos.target_b2o3_umf
    if diff < UNDER_TARGET_WARNING_THRESHOLD:
        pos.warnings.append(
            f"Actual B2O3 ({pos.actual_b2o3_umf:.2f} UMF) is noticeably "
            f"below this rule's target (~{pos.target_b2o3_umf:.2f} UMF) for "
            "its estimated firing temperature -- may need more boron (or "
            "another strong flux) to melt fully at this temperature, "
            "though plenty of well-tested glazes run leaner than this "
            "rule of thumb suggests."
        )
    elif diff > OVER_TARGET_WARNING_THRESHOLD:
        pos.warnings.append(
            f"Actual B2O3 ({pos.actual_b2o3_umf:.2f} UMF) is well above "
            f"this rule's target (~{pos.target_b2o3_umf:.2f} UMF) -- heavy "
            "boron can mean a very fluid melt and an unstable/anomalous "
            "expansion contribution (see the COE estimate's B2O3 "
            "caveat), and in some formulations a cloudy \"boron blue\" "
            "opalescence."
        )

    pos.warnings.append(
        "This target line is a single-source rule of thumb (Matthew Katz "
        "/ Ceramic Materials Workshop), checkpointed at cone 04/6/10, not "
        "independently cross-checked the way most of this engine's other "
        "reference numbers are -- treat it as a rough starting guide, not "
        "a requirement. Needing little or no extra boron at cone 6 and "
        "above is completely normal."
    )

    return pos
