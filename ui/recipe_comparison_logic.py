"""
Pure logic for the Recipe Comparison screen: computes a full chemistry
snapshot for one recipe's (Material, amount) items and assembles the
two-recipe comparison table's rows. No Qt imports -- fully unit-
testable.

Deliberately reuses core.chemistry's existing functions and ui.
chemistry_formatting's existing format_* functions rather than
recomputing or re-formatting anything -- a side-by-side comparison is
only trustworthy if it's guaranteed to show the exact same numbers
you'd see opening each recipe individually in the Chemistry tab, not a
second, possibly-drifting implementation of the same math.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.models import Material
from core.chemistry import (
    compute_umf,
    estimate_coe,
    recommend_cone,
    stull_chart_position,
    durability_triangle_position,
    boron_chart_position,
)
from core.chemistry.umf import UMFResult
from core.chemistry.coe import COEResult
from core.chemistry.cone import ConeRecommendation
from core.chemistry.stull import StullPosition
from core.chemistry.durability_triangle import TrianglePosition
from core.chemistry.boron_chart import BoronChartPosition
from ui.chemistry_formatting import (
    format_si_al_ratio,
    format_coe_summary,
    format_cone_summary,
    format_stull_summary,
    format_triangle_summary,
    format_boron_summary,
)

NO_RECIPE_PLACEHOLDER = "—"


@dataclass
class RecipeChemSnapshot:
    umf: UMFResult
    coe: COEResult
    cone: ConeRecommendation
    stull: StullPosition
    tri: TrianglePosition
    boron: BoronChartPosition


def compute_snapshot(items: list[tuple[Material, float]]) -> Optional[RecipeChemSnapshot]:
    """Full chemistry snapshot for a recipe's items, or None if there's
    nothing usable to compute from (no items, or UMF came back
    undefined) -- callers show a placeholder in that case rather than a
    broken/empty chart."""
    if not items:
        return None
    umf = compute_umf(items)
    if not umf.flux and not umf.r2o3 and not umf.ro2:
        return None
    coe = estimate_coe(umf)
    cone = recommend_cone(umf)
    stull = stull_chart_position(umf, target_cone=cone.closest_cone)
    tri = durability_triangle_position(umf)
    boron = boron_chart_position(umf, cone)
    return RecipeChemSnapshot(umf=umf, coe=coe, cone=cone, stull=stull, tri=tri, boron=boron)


def build_comparison_rows(
    snap_a: Optional[RecipeChemSnapshot],
    snap_b: Optional[RecipeChemSnapshot],
) -> list[tuple[str, str, str]]:
    """(metric label, recipe A value, recipe B value) rows -- either
    snapshot may be None (no recipe selected yet, or nothing computable
    for it), in which case that column just shows the placeholder."""

    def col(snap: Optional[RecipeChemSnapshot], formatter, attr: str) -> str:
        return formatter(getattr(snap, attr)) if snap is not None else NO_RECIPE_PLACEHOLDER

    return [
        ("Si:Al ratio", col(snap_a, format_si_al_ratio, "umf"), col(snap_b, format_si_al_ratio, "umf")),
        ("COE (estimate)", col(snap_a, format_coe_summary, "coe"), col(snap_b, format_coe_summary, "coe")),
        ("Cone (estimate)", col(snap_a, format_cone_summary, "cone"), col(snap_b, format_cone_summary, "cone")),
        ("Stull region", col(snap_a, format_stull_summary, "stull"), col(snap_b, format_stull_summary, "stull")),
        (
            "Durability triangle",
            col(snap_a, format_triangle_summary, "tri"),
            col(snap_b, format_triangle_summary, "tri"),
        ),
        ("Boron vs. target", col(snap_a, format_boron_summary, "boron"), col(snap_b, format_boron_summary, "boron")),
    ]
