"""
Phase 2 chemistry engine.

Pure calculation modules built on top of Phase 1's data model
(core.models.Material / Recipe / RecipeItem). No UI imports anywhere in
this package -- see each module's docstring for the specific ceramic-
chemistry conventions and sourcing used (UMF role classification, COE
factor system, cone/Stull/durability-triangle heuristics).

    umf                 -- Unity Molecular Formula + Si:Al ratio
    coe                 -- thermal expansion ESTIMATE (English & Turner)
    cone                -- firing-range ESTIMATE
    stull               -- Stull chart plotting data + region estimate
    durability_triangle -- Flux:Alumina:Silica durability/safety data
    solver              -- formulation solver + substitution suggester

Every estimate-producing function returns its own `warnings` list rather
than raising on uncertain results -- callers (eventually the desktop UI)
should surface those warnings alongside the numbers, not just the numbers.
"""

from __future__ import annotations

from core.chemistry.umf import UMFResult, compute_umf, umf_from_recipe
from core.chemistry.coe import COEResult, estimate_coe
from core.chemistry.cone import ConeRecommendation, recommend_cone
from core.chemistry.stull import StullPosition, stull_chart_position
from core.chemistry.durability_triangle import TrianglePosition, durability_triangle_position
from core.chemistry.boron_chart import BoronChartPosition, boron_chart_position
from core.chemistry.compatibility import CompatibilityResult, check_glaze_body_compatibility
from core.chemistry.solver import (
    SolverResult,
    OxideFit,
    solve_formulation,
    SubstituteSuggestion,
    suggest_substitutes,
)

__all__ = [
    "UMFResult",
    "compute_umf",
    "umf_from_recipe",
    "COEResult",
    "estimate_coe",
    "ConeRecommendation",
    "recommend_cone",
    "StullPosition",
    "stull_chart_position",
    "TrianglePosition",
    "durability_triangle_position",
    "BoronChartPosition",
    "boron_chart_position",
    "CompatibilityResult",
    "check_glaze_body_compatibility",
    "SolverResult",
    "OxideFit",
    "solve_formulation",
    "SubstituteSuggestion",
    "suggest_substitutes",
]
