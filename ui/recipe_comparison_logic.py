"""
Pure logic for the Recipe Comparison screen: computes a full chemistry
snapshot for one recipe's (Material, amount) items and assembles the
comparison table's rows. Also assembles the clay body rows (cone range,
COE, notes), which need no chemistry: a clay body has no ingredient rows,
and the firing rows, which report what the last firing actually did.
No Qt imports -- fully unit-testable.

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

from core.models import (
    ClayBody,
    FiringTest,
    Material,
    clay_body_coe_conversion_note,
    clay_body_coe_in_app_unit,
)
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
from core.chemistry.compatibility import check_glaze_body_compatibility
from ui.chemistry_formatting import (
    format_compatibility_short,
    format_compatibility_summary,
    format_si_al_ratio,
    format_coe_summary,
    format_cone_summary,
    format_stull_summary,
    format_triangle_summary,
    format_boron_summary,
)

NO_RECIPE_PLACEHOLDER = "—"


@dataclass
class FitVerdict:
    """One cell of the glaze-on-body table: a few words, and the full
    sentence for the tooltip."""

    text: str
    detail: str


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
    *snaps: Optional[RecipeChemSnapshot],
) -> list[tuple[str, ...]]:
    """(metric label, one value per recipe) rows, for two or three recipes.

    Either snapshot may be None (no recipe chosen for that column, or
    nothing computable for it), in which case its column shows the
    placeholder. The first value is the label, so a two-recipe call gives
    (label, value_a, value_b)."""

    def col(snap: Optional[RecipeChemSnapshot], formatter, attr: str) -> str:
        return formatter(getattr(snap, attr)) if snap is not None else NO_RECIPE_PLACEHOLDER

    metrics = (
        ("Si:Al ratio", format_si_al_ratio, "umf"),
        ("COE (estimate)", format_coe_summary, "coe"),
        ("Cone (estimate)", format_cone_summary, "cone"),
        ("Stull region", format_stull_summary, "stull"),
        ("Durability triangle", format_triangle_summary, "tri"),
        ("Boron vs. target", format_boron_summary, "boron"),
    )
    return [
        (label,) + tuple(col(snap, formatter, attr) for snap in snaps)
        for label, formatter, attr in metrics
    ]


def build_clay_body_rows(*bodies: Optional[ClayBody]) -> list[tuple[str, ...]]:
    """(metric label, one value per body) rows for one to three clay bodies.

    A clay body holds no materials, so there is nothing to compute: these are
    the figures the user typed on the Clay Bodies tab. An empty value shows
    the placeholder, so two bodies still line up row for row."""

    def show(text: str) -> str:
        """The typed figure, or the placeholder when it is blank."""
        return text.strip() or NO_RECIPE_PLACEHOLDER

    cone, coe, notes = [], [], []
    for body in bodies:
        if body is None:
            cone.append(NO_RECIPE_PLACEHOLDER)
            coe.append(NO_RECIPE_PLACEHOLDER)
            notes.append(NO_RECIPE_PLACEHOLDER)
            continue
        cone.append(show(body.cone_range))
        body_coe = clay_body_coe_in_app_unit(body)
        coe.append(f"{body_coe:g}" if body_coe is not None else NO_RECIPE_PLACEHOLDER)
        notes.append(show(body.notes))
    return [("Cone range", *cone), ("COE (x10⁻⁷/°C)", *coe), ("Notes", *notes)]


def build_fit_rows(
    bodies: list[ClayBody],
    *snaps: Optional[RecipeChemSnapshot],
) -> list[tuple[str, list[FitVerdict]]]:
    """(body name, one verdict per recipe) rows: how each recipe's estimated
    COE sits against each clay body.

    The check is core.chemistry.compatibility's, the same one the Chemistry
    tab's "Compare to clay body" picker calls, so the verdict here cannot
    disagree with the one you see there. The body without a COE, and the
    recipe with nothing computable, get words rather than a verdict.
    """
    rows: list[tuple[str, list[FitVerdict]]] = []
    for body in bodies:
        verdicts: list[FitVerdict] = []
        for snap in snaps:
            if snap is None:
                verdicts.append(
                    FitVerdict(
                        text=NO_RECIPE_PLACEHOLDER,
                        detail="This recipe has no chemistry to compare.",
                    )
                )
                continue
            body_coe = clay_body_coe_in_app_unit(body)
            result = check_glaze_body_compatibility(snap.coe.coe_x10_7_per_c, body_coe)
            if body_coe is None:
                verdicts.append(
                    FitVerdict(
                        text=format_compatibility_short(result),
                        detail=(
                            f"{body.name} has no COE on file, so there is nothing "
                            "to compare. Add its COE on the Clay Bodies tab."
                        ),
                    )
                )
            else:
                detail = format_compatibility_summary(result)
                coe_note = clay_body_coe_conversion_note(body)
                if coe_note:
                    detail = f"{detail} {coe_note}"
                verdicts.append(
                    FitVerdict(
                        text=format_compatibility_short(result),
                        detail=detail,
                    )
                )
        rows.append((body.name, verdicts))
    return rows


def build_firing_rows(
    *firings: Optional[FiringTest],
    body_names: Optional[dict[int, str]] = None,
) -> list[tuple[str, ...]]:
    """(label, one value per recipe) rows for each recipe's last firing.

    A recipe with no firing yet shows the placeholder in every cell, so the
    prediction rows above still line up with the outcome rows below. A firing
    with no defects recorded says "None", which reads as a clean tile rather
    than a missing record. `body_names` maps a clay body id to its name, so
    the table can say which body the tile was fired on -- a defect is only
    readable next to the body it happened on. A firing with no body recorded
    says so in words, because that is the case where crazing cannot be read.
    """
    names = body_names or {}

    def show(text: Optional[str]) -> str:
        return (text or "").strip() or NO_RECIPE_PLACEHOLDER

    def fired_on(firing: Optional[FiringTest]) -> str:
        if firing is None:
            return NO_RECIPE_PLACEHOLDER
        if firing.clay_body_id is None:
            return "Not recorded"
        return names.get(firing.clay_body_id) or "Not recorded"

    dates, cones, bodies, surfaces, defects = [], [], [], [], []
    for firing in firings:
        if firing is None:
            dates.append(NO_RECIPE_PLACEHOLDER)
            cones.append(NO_RECIPE_PLACEHOLDER)
            bodies.append(NO_RECIPE_PLACEHOLDER)
            surfaces.append(NO_RECIPE_PLACEHOLDER)
            defects.append(NO_RECIPE_PLACEHOLDER)
            continue
        dates.append(show(firing.date_fired))
        cones.append(show(firing.cone_fired))
        bodies.append(fired_on(firing))
        surfaces.append(show(firing.surface_result))
        defects.append(
            ", ".join(d.strip() for d in firing.defects if d.strip()) or "None"
        )
    return [
        ("Last firing", *dates),
        ("Cone fired", *cones),
        ("Fired on", *bodies),
        ("Surface result", *surfaces),
        ("Defects", *defects),
    ]
