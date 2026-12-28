"""
Safety/durability triangle data.

*** Not a certified food-safety test. *** This flags well-documented risk
PATTERNS from published ceramics-safety guidance -- it cannot tell you
whether a specific fired glaze actually leaches. If a glaze is going on
a food or drink contact surface, get it leach-tested (a certified lab,
or at minimum a home vinegar/lemon-juice soak screening test) before
trusting it for daily use, regardless of what this module reports.

Convention (per user selection): Flux : Alumina : Silica three-corner
ternary. Total flux (RO + R2O, unity=1 from the UMF calculation) is
combined with B2O3 for this chart specifically -- i.e. B2O3 is grouped
with the flux corner here, NOT with the R2O3 corner it occupies in the
standard UMF table computed by umf.py. This is a different, purpose-
specific grouping for this one chart (matches how most studio-pottery
food-safety discussions treat B2O3 -- as an active flux/melter -- even
though the standard unity molecular formula classifies it as R2O3).
Alumina here means Al2O3 only (not the full R2O3 column); Silica means
SiO2 only.

Rationale for the risk-zone thresholds: a small set of representative
UMF combinations (typical durable stoneware/cone-6 frit glazes vs.
thin, high-flux, low-fire-style glazes) were used to check where flux%/
alumina%/silica% naturally cluster in this normalization -- durable
glazes land in the ~20-30% flux / 65-70% silica range, while thin
high-flux glazes cluster around 45-55% flux / 40-50% silica. The
thresholds below sit between those clusters. This is pattern-matching
against typical formulations, not a calibrated safety boundary -- see
the module-level warning always attached to the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult

# Thresholds derived by comparing representative "typical durable" vs
# "thin/high-flux/low-fire-style" UMF combinations (see module
# docstring) -- not a calibrated regulatory boundary.
HIGH_RISK_FLUX_PCT = 45.0
HIGH_RISK_SILICA_PCT = 50.0
MODERATE_RISK_FLUX_PCT = 35.0
MODERATE_RISK_SILICA_PCT = 58.0
LOW_ALUMINA_PCT_FLAG = 4.0

# Minimum UMF presence (flux=1 basis) before we bother flagging a
# specific safety-flagged oxide -- avoids flagging trace contamination-
# level amounts.
MIN_UMF_FOR_OXIDE_FLAG = 0.01


@dataclass
class SafetyOxideFlag:
    oxide: str
    umf_value: float
    risk_level: str
    note: str


@dataclass
class TrianglePosition:
    convention: str = "flux_alumina_silica"
    flux_pct: float = 0.0
    alumina_pct: float = 0.0
    silica_pct: float = 0.0
    risk_zone: str = "unknown"  # 'unknown' / 'low' / 'moderate' / 'high'
    risk_reasons: list[str] = field(default_factory=list)
    oxide_flags: list[SafetyOxideFlag] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def durability_triangle_position(umf: UMFResult) -> TrianglePosition:
    pos = TrianglePosition()

    al2o3 = umf.r2o3.get("Al2O3", 0.0)
    b2o3 = umf.r2o3.get("B2O3", 0.0)
    sio2 = umf.ro2.get("SiO2", 0.0)
    flux_total = sum(umf.flux.values())  # == 1.0 whenever UMF succeeded

    if flux_total <= 0 or (al2o3 <= 0 and sio2 <= 0):
        pos.warnings.append(
            "UMF calculation didn't produce usable flux/Al2O3/SiO2 "
            "values -- cannot place this recipe on the durability "
            "triangle."
        )
        return pos

    triangle_flux = flux_total + b2o3  # B2O3 folded into flux per chosen convention
    total = triangle_flux + al2o3 + sio2
    if total <= 0:
        pos.warnings.append("Degenerate composition -- cannot compute triangle position.")
        return pos

    pos.flux_pct = triangle_flux / total * 100.0
    pos.alumina_pct = al2o3 / total * 100.0
    pos.silica_pct = sio2 / total * 100.0
    pos.risk_zone = "low"

    if pos.flux_pct >= HIGH_RISK_FLUX_PCT and pos.silica_pct <= HIGH_RISK_SILICA_PCT:
        pos.risk_zone = "high"
        pos.risk_reasons.append(
            f"High flux ({pos.flux_pct:.0f}%) with low silica "
            f"({pos.silica_pct:.0f}%) -- thin, heavily-fluxed glass "
            "network, a pattern associated with elevated leaching risk "
            "especially if underfired or if colorant oxides (copper, "
            "manganese) are also present."
        )
    elif pos.flux_pct >= MODERATE_RISK_FLUX_PCT and pos.silica_pct <= MODERATE_RISK_SILICA_PCT:
        pos.risk_zone = "moderate"
        pos.risk_reasons.append(
            f"Moderately high flux ({pos.flux_pct:.0f}%) relative to "
            f"silica ({pos.silica_pct:.0f}%) -- worth a closer look, "
            "particularly for food-contact use."
        )

    if pos.alumina_pct < LOW_ALUMINA_PCT_FLAG and pos.risk_zone != "low":
        pos.risk_reasons.append(
            f"Alumina is also low ({pos.alumina_pct:.1f}%), giving the "
            "glass little structural stabilization -- compounds the "
            "flux/silica signal above."
        )

    if b2o3 > ref.HIGH_B2O3_UMF_RISK_THRESHOLD and pos.risk_zone != "low":
        pos.risk_reasons.append(
            f"B2O3 UMF is {b2o3:.2f}, a high-boron formulation -- boron "
            "glazes with insufficient silica/alumina have documented "
            "durability and leaching concerns independent of total "
            "flux amount."
        )

    for oxide, meta in ref.SAFETY_FLAGGED_OXIDES.items():
        val = umf.all_oxides().get(oxide, 0.0)
        if val >= MIN_UMF_FOR_OXIDE_FLAG:
            pos.oxide_flags.append(
                SafetyOxideFlag(
                    oxide=oxide,
                    umf_value=val,
                    risk_level=meta["risk_level"],
                    note=meta["note"],
                )
            )

    if pos.oxide_flags:
        critical = [f for f in pos.oxide_flags if f.risk_level == "critical"]
        high = [f for f in pos.oxide_flags if f.risk_level == "high"]
        if critical or high:
            pos.risk_zone = "high"
            groups = []
            if critical:
                groups.append(
                    "a CRITICAL-risk oxide (" + ", ".join(f.oxide for f in critical) + ")"
                )
            if high:
                groups.append(
                    "a HIGH-risk oxide (" + ", ".join(f.oxide for f in high) + ")"
                )
            pos.risk_reasons.insert(
                0,
                "Contains "
                + " and ".join(groups)
                + " -- see oxide_flags for details.",
            )

    pos.warnings.append(
        "This is a heuristic pattern check against typical formulations, "
        "NOT a certified food-safety test. Any glaze intended for food or "
        "drink contact surfaces should be leach-tested (certified lab, or "
        "at minimum a vinegar/lemon-juice soak screening test) regardless "
        "of what this flags."
    )

    return pos
