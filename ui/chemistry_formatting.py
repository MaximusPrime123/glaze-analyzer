"""
Pure formatting logic: turns Phase 2's chemistry-engine result
dataclasses (UMFResult, COEResult, ConeRecommendation, StullPosition,
TrianglePosition) into plain, display-ready data (strings / row tuples)
for the Qt chemistry panel. No Qt imports -- fully unit-testable.

Deliberately returns simple types (str, list[tuple]) rather than
anything Qt-flavored, so chemistry_panel.py just has to drop these
into labels/tables without doing its own formatting decisions.
"""

from __future__ import annotations

from core.chemistry.umf import UMFResult
from core.chemistry.coe import COEResult
from core.chemistry.cone import ConeRecommendation
from core.chemistry.stull import StullPosition
from core.chemistry.durability_triangle import TrianglePosition
from core.chemistry.boron_chart import BoronChartPosition
from core.chemistry.compatibility import CompatibilityResult

NO_MATERIALS_MESSAGE = "Add materials to this recipe to see its chemistry."
UMF_UNDEFINED_MESSAGE = "UMF could not be computed for this recipe -- see warnings below."


def format_umf_rows(umf: UMFResult) -> list[tuple[str, str, str]]:
    """(role, oxide, formatted UMF value) rows, grouped flux/R2O3/RO2/
    minor, each group sorted by value descending -- ready to drop
    straight into a 3-column table."""
    rows: list[tuple[str, str, str]] = []
    groups = [
        ("Flux (RO/R2O)", umf.flux),
        ("R2O3", umf.r2o3),
        ("RO2", umf.ro2),
        ("Minor/colorant", umf.minor),
    ]
    for label, oxide_dict in groups:
        for oxide, value in sorted(oxide_dict.items(), key=lambda kv: -kv[1]):
            rows.append((label, oxide, f"{value:.3f}"))
    return rows


def format_si_al_ratio(umf: UMFResult) -> str:
    if umf.si_al_ratio is None:
        return "undefined (no Al2O3 in recipe)"
    return f"{umf.si_al_ratio:.2f} : 1"


def format_coe_summary(coe: COEResult) -> str:
    return f"~{coe.coe_x10_7_per_c:.0f} x10⁻⁷/°C (estimate)"


def format_cone_summary(cone: ConeRecommendation) -> str:
    if not cone.estimated_range:
        return "Not enough data to estimate a firing range."
    if cone.compatible_range and cone.compatible_range != cone.estimated_range:
        return (
            f"Best estimate: {cone.estimated_range}  "
            f"(chemistry-compatible with a wider {cone.compatible_range} too)"
        )
    return f"Best estimate: {cone.estimated_range}"


def format_stull_summary(stull: StullPosition) -> str:
    if stull.region == "undefined":
        return "Not enough data to place on the Stull chart."
    region_labels = {
        "underfired": "Underfired (too little glass former, insufficient melt)",
        "devitrification": "Devitrification / dry-surface risk (excess silica, too little alumina)",
        "unfused": "Unfused (SiO2 and Al2O3 both too refractory to melt)",
        "crazed": "Crazing risk (very low Al2O3, weak glass network)",
        "outside_mapped_range": "Outside all standard cone windows (unpredictable from chemistry alone)",
        "mature_matte": "Mature, matte",
        "mature_satin": "Mature, satin/semi-matte",
        "mature_glossy": "Mature, glossy",
    }
    label = region_labels.get(stull.region, stull.region)
    return f"SiO2 {stull.x_sio2:.2f} / Al2O3 {stull.y_al2o3:.2f} (UMF) — {label}"


def format_boron_summary(boron: BoronChartPosition) -> str:
    if boron.temp_c is None or boron.target_b2o3_umf is None:
        return "Not enough data to place on the boron chart."
    cone_note = f" (cone {boron.cone_used} est.)" if boron.cone_used else ""
    extrapolated_note = " [extrapolated]" if boron.extrapolated else ""
    return (
        f"Actual B2O3 {boron.actual_b2o3_umf:.2f} UMF at ~{boron.temp_c:.0f}°C{cone_note} "
        f"vs. target ~{boron.target_b2o3_umf:.2f} UMF{extrapolated_note}"
    )


def format_compatibility_summary(result: CompatibilityResult) -> str:
    if result.body_coe is None:
        return "Select a clay body to check crazing/shivering compatibility."
    if result.risk_zone == "low":
        return f"Glaze {result.glaze_coe:.0f} vs. body {result.body_coe:.0f} x10⁻⁷/°C — compatible (low risk)."
    direction_label = "Crazing risk" if result.direction == "crazing" else "Shivering risk"
    severity = "HIGH" if result.risk_zone == "high" else "Moderate"
    return (
        f"Glaze {result.glaze_coe:.0f} vs. body {result.body_coe:.0f} x10⁻⁷/°C "
        f"(Δ{result.diff:+.0f}) — {severity} {direction_label}."
    )


def format_compatibility_short(result: CompatibilityResult) -> str:
    """A few words for a table cell where several are side by side.

    `format_compatibility_summary` keeps the full sentence with both COE
    numbers, so a cell can show this and put that sentence in a tooltip.
    """
    if result.body_coe is None:
        return "No body COE"
    if result.risk_zone == "low":
        return "Compatible (low risk)"
    direction = "crazing" if result.direction == "crazing" else "shivering"
    severity = "HIGH" if result.risk_zone == "high" else "Moderate"
    return f"{severity} {direction} risk"


def format_triangle_summary(tri: TrianglePosition) -> str:
    if tri.flux_pct == 0 and tri.alumina_pct == 0 and tri.silica_pct == 0:
        return "Not enough data to place on the durability triangle."
    risk_label = {"low": "Low risk", "moderate": "Moderate risk", "high": "HIGH RISK"}.get(
        tri.risk_zone, tri.risk_zone
    )
    return (
        f"Flux {tri.flux_pct:.0f}% / Alumina {tri.alumina_pct:.0f}% / "
        f"Silica {tri.silica_pct:.0f}%  —  {risk_label}"
    )


def collect_all_warnings(
    umf: UMFResult,
    coe: COEResult | None,
    cone: ConeRecommendation | None,
    stull: StullPosition | None,
    tri: TrianglePosition | None,
    boron: BoronChartPosition | None = None,
    compat: CompatibilityResult | None = None,
) -> list[str]:
    """Flatten every warning from every Phase 2 result into one ordered
    list, de-duplicated (the same disclaimer sentence often repeats
    across modules), for a single "Warnings" panel. `compat` (crazing/
    shivering check) is only meaningfully populated once a clay body is
    selected -- its "no body selected" placeholder warning is
    deliberately omitted here (harmless but not useful clutter in a
    warnings list) if no body has actually been picked."""
    seen: set[str] = set()
    ordered: list[str] = []
    compat_warnings = compat.warnings if (compat and compat.body_coe is not None) else []
    for w in umf.warnings + (coe.warnings if coe else []) + (cone.warnings if cone else []) + (
        stull.warnings if stull else []
    ) + (tri.warnings if tri else []) + (boron.warnings if boron else []) + compat_warnings:
        if w not in seen:
            seen.add(w)
            ordered.append(w)
    return ordered
