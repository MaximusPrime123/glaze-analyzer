"""
A small, storable chemistry summary for one formulation.

`recipe_revisions` keeps a denormalized copy of a recipe so history cannot
change when the material library does (see core.revisions). This module
computes the few numbers worth freezing beside that copy: the COE estimate,
Si:Al, the Stull region/surface, and the durability-triangle zone. Freezing
them means "what did this look like when it was fired" keeps its answer after
a supplier analysis is corrected, renamed, or deleted.

The chemistry imports are deliberately function-local. core.models imports
core.revisions at module load, revisions calls this on save, and every
chemistry module imports core.models.Material -- so a module-level import here
would close that loop at import time. Keeping them inside the function makes
the cycle impossible rather than merely unlikely.
"""

from __future__ import annotations

from typing import Any, Optional

# Bumped if the keys or their meaning change. Stored with each summary so a
# reader can tell an old frozen result from a new one instead of guessing.
SUMMARY_VERSION = 1


def summary_line(summary: dict[str, Any]) -> str:
    """One printable line for a bench sheet: Si:Al, COE and durability."""
    parts: list[str] = []
    if summary.get("si_al") is not None:
        parts.append(f"Si:Al {float(summary['si_al']):.2f} : 1")
    if summary.get("coe_x10_7") is not None:
        parts.append(f"COE {float(summary['coe_x10_7']):.1f} \u00d710\u207b\u2077/\u00b0C")
    if summary.get("durability_zone"):
        parts.append(f"Durability: {summary['durability_zone']}")
    return " \u00b7 ".join(parts)


def summarize_chemistry(items: list[Any], target_cone: Optional[str] = None) -> dict[str, Any]:
    """The storable summary for `items` (a list of (Material, amount) pairs).

    Returns an empty dict when the recipe cannot produce a UMF at all (no
    items, zero total weight, no recognised oxides) -- an empty summary is
    honest about "we could not predict this", where a row of zeros would read
    as a real prediction of zero.
    """
    if not items:
        return {}

    from core.chemistry.coe import estimate_coe
    from core.chemistry.durability_triangle import durability_triangle_position
    from core.chemistry.stull import stull_chart_position
    from core.chemistry.umf import compute_umf

    umf = compute_umf(items)
    if not umf.fired_oxide_wt_pct:
        return {}

    coe = estimate_coe(umf)
    stull = stull_chart_position(umf, target_cone)
    triangle = durability_triangle_position(umf)

    return {
        "version": SUMMARY_VERSION,
        "coe_x10_7": round(coe.coe_x10_7_per_c, 2),
        "si_al": round(umf.si_al_ratio, 3) if umf.si_al_ratio is not None else None,
        "stull_region": stull.region,
        "surface": stull.surface_prediction,
        "durability_zone": triangle.risk_zone,
    }
