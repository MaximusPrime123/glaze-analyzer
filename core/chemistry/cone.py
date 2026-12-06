"""
Cone / firing-range recommendation -- a STARTING ESTIMATE, not a
guarantee. Matches the recipe's UMF (Al2O3, SiO2, B2O3) against
published per-cone target windows derived from Stull's original 1912
chart and its later digital extensions (see reference_data.py for full
sourcing). Real maturation also depends on soak time, kiln atmosphere,
particle size, and specific eutectics between materials that a simple
UMF-window match cannot see -- always confirm with an actual test
firing across a cone or two of range.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult


@dataclass
class ConeRecommendation:
    best_estimate_cones: list[str] = field(default_factory=list)  # 1-3 cones closest to their window CENTER -- the actual recommendation
    compatible_cones: list[str] = field(default_factory=list)  # every cone where Al2O3+SiO2 technically land inside the published window (often a much wider, less useful span)
    closest_cone: Optional[str] = None  # single nearest cone even if nothing matches exactly
    estimated_range: Optional[str] = None  # human-readable, e.g. "cone 5-6"
    compatible_range: Optional[str] = None  # human-readable span of `compatible_cones`
    flux_summary: str = ""
    confidence: str = "estimate"
    warnings: list[str] = field(default_factory=list)


def _distance_to_range(value: float, lo: float, hi: float) -> float:
    """0 if value is inside [lo, hi]; otherwise normalized distance to
    the nearest edge (as a fraction of the window width)."""
    if lo <= value <= hi:
        return 0.0
    width = hi - lo if hi > lo else 1.0
    if value < lo:
        return (lo - value) / width
    return (value - hi) / width


def _distance_from_center(value: float, lo: float, hi: float) -> float:
    """0 at the window's midpoint, 1 at either edge, >1 outside --
    used only as a tiebreaker among cones the point is already inside,
    so the single 'best estimate' cone is the one this recipe looks most
    typical for, not just any cone it's technically compatible with."""
    width = hi - lo if hi > lo else 1.0
    mid = (lo + hi) / 2.0
    return abs(value - mid) / (width / 2.0)


def recommend_cone(umf: UMFResult) -> ConeRecommendation:
    result = ConeRecommendation()

    al2o3 = umf.r2o3.get("Al2O3", 0.0)
    sio2 = umf.ro2.get("SiO2", 0.0)
    b2o3 = umf.r2o3.get("B2O3", 0.0)

    if al2o3 <= 0 or sio2 <= 0:
        result.warnings.append(
            "Recipe has no Al2O3 and/or SiO2 in its UMF -- cannot "
            "estimate a firing range from flux/glass-former chemistry."
        )
        return result

    scored: list[tuple[str, float, float, bool]] = []  # (cone, edge_distance, center_distance, inside_window)
    for cone in ref.CONE_ORDER:
        window = ref.CONE_UMF_RANGES[cone]
        al_edge = _distance_to_range(al2o3, *window["Al2O3"])
        si_edge = _distance_to_range(sio2, *window["SiO2"])
        b_edge = _distance_to_range(b2o3, *window["B2O3"])
        # Al2O3/SiO2 are the primary signal for whether a cone is even
        # plausible; B2O3's window is advisory there too (glazes commonly
        # use more/less boron than "typical" for a cone).
        edge_distance = al_edge + si_edge + 0.25 * b_edge
        inside_window = al_edge == 0.0 and si_edge == 0.0

        # Centering tiebreaker: among cones the point is inside, prefer
        # the one it sits most centrally within. Al2O3/SiO2 use a
        # width-normalized distance (their acceptable range genuinely
        # widens at higher cones). B2O3 deliberately uses the RAW
        # (non-normalized) distance from its window's midpoint instead:
        # width-normalizing it would let the wider high-cone B2O3 window
        # swallow the signal, but boron content is one of the strongest
        # real-world indicators of intended firing range (frit/boron-
        # heavy recipes are typically low/mid-fire) and its window
        # midpoint itself already shifts down monotonically as cone
        # increases -- that raw-distance signal is worth preserving.
        al_center = _distance_from_center(al2o3, *window["Al2O3"])
        si_center = _distance_from_center(sio2, *window["SiO2"])
        b_lo, b_hi = window["B2O3"]
        b_center_raw = abs(b2o3 - (b_lo + b_hi) / 2.0)
        center_distance = al_center + si_center + 6.0 * b_center_raw

        scored.append((cone, edge_distance, center_distance, inside_window))

    result.compatible_cones = [c for c, _, _, inside in scored if inside]

    # Best estimate: rank primarily by whether it's inside the window at
    # all (edge_distance), secondarily by how centrally it sits
    # (center_distance) -- this is what turns "technically compatible
    # with 8 cones" into a specific, actionable best guess.
    ranked = sorted(scored, key=lambda t: (t[1], t[2]))
    result.closest_cone = ranked[0][0]
    best_score = (ranked[0][1], ranked[0][2])
    # Cones within a small margin of the top score are reported together
    # as the best-estimate cluster (usually 1-2 adjacent cones).
    result.best_estimate_cones = [
        c for c, ed, cd, _ in ranked
        if ed <= best_score[0] + 1e-9 and cd <= best_score[1] + 0.35
    ]
    # Keep best-estimate cones in firing-order, not score-order.
    result.best_estimate_cones = [c for c in ref.CONE_ORDER if c in result.best_estimate_cones]

    if result.best_estimate_cones:
        lo, hi = result.best_estimate_cones[0], result.best_estimate_cones[-1]
        result.estimated_range = f"cone {lo}" if lo == hi else f"cone {lo}-{hi}"

    if result.compatible_cones:
        lo, hi = result.compatible_cones[0], result.compatible_cones[-1]
        result.compatible_range = f"cone {lo}" if lo == hi else f"cone {lo}-{hi}"
        interpolated = [c for c in result.compatible_cones if c in ref.CONE_INTERPOLATED]
        if interpolated:
            result.warnings.append(
                f"Cone(s) {', '.join(interpolated)} in the compatible "
                "range are interpolated/estimated between Stull's "
                "directly-tested cones, not from original empirical "
                "data -- treat the edges of that range with extra "
                "skepticism."
            )
        if result.compatible_cones != result.best_estimate_cones:
            result.warnings.append(
                f"This UMF is technically inside the published window for "
                f"a wider span too ({result.compatible_range}) -- those "
                "windows are intentionally generous guidance zones, not "
                f"narrow bands. {result.estimated_range} is the closest-"
                "centered estimate; the wider span is where it's merely "
                "plausible."
            )
    else:
        result.estimated_range = f"~cone {result.closest_cone} (no exact match)"
        result.warnings.append(
            "This UMF doesn't land cleanly inside any published per-cone "
            f"window; cone {result.closest_cone} is the closest fit, but "
            "the mismatch itself is informative -- it usually means the "
            "glaze is under-fluxed for its Al2O3/SiO2 load (will look "
            "dry/underfired) or over-fluxed (may run/craze) relative to "
            "typical recipes at nearby cones. Bracket it with test tiles."
        )

    # Human-readable flux summary for context.
    flux_pct = umf.flux_breakdown_pct()
    if flux_pct:
        dominant = sorted(flux_pct.items(), key=lambda kv: -kv[1])[:3]
        parts = [f"{ox} {pct:.0f}%" for ox, pct in dominant if pct > 1.0]
        b2o3_note = f", B2O3 {b2o3:.2f} UMF" if b2o3 > 0 else ""
        result.flux_summary = (
            f"Flux is mostly {', '.join(parts)} (of total flux){b2o3_note}."
        )

    result.warnings.append(
        "Cone estimate is based on where this recipe's Al2O3/SiO2/B2O3 "
        "UMF values fall relative to Stull-chart-derived per-cone "
        "windows -- it is a STARTING ESTIMATE, not a guarantee. Kiln "
        "atmosphere, soak time, particle size, and material-specific "
        "eutectics all affect real maturation. Always confirm with a "
        "test firing."
    )

    return result
