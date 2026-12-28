"""
Out-of-stock / material-substitution preview.

When a recipe calls for something that isn't on the shelf (a discontinued
frit, an empty bucket of Gerstley), the honest question is not "which material
is most similar on paper" but "what happens to *this recipe's* chemistry if I
swap it". So this module does the swap for real: it substitutes candidate
materials 1:1 by weight into the recipe and runs the same engine the Chemistry
tab uses (UMF -> COE -> cone -> Stull -> durability triangle), reporting the
before/after numbers and their deltas.

Similarity comes from core.chemistry.solver's existing substitution suggester
rather than a second cosine implementation. Ranking blends that similarity with
how little the estimated COE moves: a chemically similar material that shifts
expansion by 10 points is not a good out-of-stock answer for a glaze that was
already crazing.

Deliberate limitation: a swap keeps the original amount, so the recipe's own
percent total is preserved rather than renormalized. If the base read 97%
before, it still reads 97% after -- the proposal reports that total instead of
quietly rescaling the whole recipe around the substitution.

No Qt imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.models import Material
from core.chemistry import (
    compute_umf,
    durability_triangle_position,
    estimate_coe,
    recommend_cone,
    stull_chart_position,
)
from core.chemistry.solver import suggest_substitutes

# A COE shift at or above this (x10^-7/degC) is worth calling out in the notes:
# it is in the range where a glaze/body pair can move from "fits" to "crazes".
COE_DELTA_NOTE_THRESHOLD = 5.0

# How much of the rank is similarity vs. chemistry staying put. Similarity
# leads (it is the only signal about the material itself rather than this one
# recipe), but a large COE move is a real reason to prefer the next option.
SIMILARITY_WEIGHT = 0.7
COE_STABILITY_WEIGHT = 0.3
COE_SCALE_FOR_RANKING = 30.0

DEFAULT_MAX_PROPOSALS = 8

Item = tuple[int, float, str, bool]  # (material_id, amount, amount_unit, is_addition)


@dataclass
class SubstitutionProposal:
    """One candidate material swapped into the recipe, with its chemistry."""

    candidate: Material
    similarity: float  # 0-1, cosine over oxide analyses (solver's suggester)
    substituted_items: list[Item]  # the recipe as it would read after the swap
    status: str  # 'ready' / 'no analysis' / 'no flux' / 'chemistry undefined'
    # Before -> after. Values are x10^-7/degC for COE (the unit the UI shows).
    coe_before: Optional[float] = None
    coe_after: Optional[float] = None
    cone_before: Optional[str] = None
    cone_after: Optional[str] = None
    si_al_before: Optional[float] = None
    si_al_after: Optional[float] = None
    region_before: str = "undefined"
    region_after: str = "undefined"
    risk_before: str = "unknown"
    risk_after: str = "unknown"
    base_total_before: float = 0.0
    base_total_after: float = 0.0
    total_before: float = 0.0
    total_after: float = 0.0
    rank_score: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def coe_delta(self) -> Optional[float]:
        if self.coe_before is None or self.coe_after is None:
            return None
        return self.coe_after - self.coe_before


@dataclass
class _Chemistry:
    coe: Optional[float] = None
    cone: Optional[str] = None
    si_al: Optional[float] = None
    region: str = "undefined"
    risk: str = "unknown"

    @property
    def usable(self) -> bool:
        return self.coe is not None


def _amounts_for(items: list[Item], materials_by_id: dict[int, Material], candidate: Optional[Material], replace_id: int):
    """(Material, amount) pairs for the engine, with `candidate` swapped in."""
    pairs: list[tuple[Material, float]] = []
    for material_id, amount, _unit, _addition in items:
        if amount <= 0:
            continue
        material = materials_by_id.get(material_id)
        if material is None:
            continue
        if material_id == replace_id and candidate is not None:
            material = candidate
        pairs.append((material, amount))
    return pairs


def _chemistry(pairs: list[tuple[Material, float]]) -> _Chemistry:
    """The same forward chain the Chemistry tab and Compare Recipes use."""
    if not pairs:
        return _Chemistry()
    umf = compute_umf(pairs)
    if not umf.flux and not umf.r2o3 and not umf.ro2:
        return _Chemistry(si_al=umf.si_al_ratio)
    coe = estimate_coe(umf)
    cone = recommend_cone(umf)
    stull = stull_chart_position(umf, target_cone=cone.closest_cone)
    tri = durability_triangle_position(umf)
    return _Chemistry(
        coe=coe.coe_x10_7_per_c,
        cone=cone.closest_cone,
        si_al=umf.si_al_ratio,
        region=stull.region,
        risk=tri.risk_zone,
    )


def _totals(items: list[Item]) -> tuple[float, float]:
    """(base total, combined total) as the recipe stores its amounts."""
    base = sum(amount for _id, amount, _unit, addition in items if amount > 0 and not addition)
    combined = sum(amount for _id, amount, _unit, _addition in items if amount > 0)
    return base, combined


def recipe_materials(
    items: list[Item], materials_by_id: dict[int, Material]
) -> list[tuple[Material, float, bool]]:
    """(Material, amount, is_addition) for the rows a substitution can target."""
    seen: set[int] = set()
    rows: list[tuple[Material, float, bool]] = []
    for material_id, amount, _unit, addition in items:
        material = materials_by_id.get(material_id)
        if material is None or amount <= 0 or material_id in seen:
            continue
        seen.add(material_id)
        rows.append((material, amount, addition))
    return rows


def _similarity_map(target: Material, candidates: list[Material]) -> dict[str, float]:
    """Cosine similarity per candidate name, from the solver's own suggester."""
    if not target.oxide_analysis:
        return {}
    suggestions = suggest_substitutes(
        target, candidates, top_n=max(len(candidates), 1), min_similarity=0.0
    )
    return {suggestion.material_name: suggestion.similarity for suggestion in suggestions}


def _status_and_notes(
    proposal: SubstitutionProposal, candidate: Material, unit: str
) -> None:
    if not candidate.oxide_analysis:
        proposal.status = "no analysis"
        proposal.notes.append(
            "No oxide analysis on file -- this app cannot predict what the swap does; "
            "the amounts are still valid."
        )
        return
    if proposal.coe_after is None:
        proposal.status = "no flux"
        proposal.notes.append(
            "The recipe as swapped has no usable flux for a UMF, so COE/cone cannot be "
            "estimated. That is itself a warning about the swap."
        )
        return
    if proposal.coe_before is None:
        proposal.status = "chemistry undefined"
        proposal.notes.append(
            "The original recipe has no usable chemistry, so this swap cannot be "
            "compared with it. That is itself a warning about the swap."
        )
        return
    proposal.status = "ready"
    delta = proposal.coe_delta
    if delta is not None and abs(delta) >= COE_DELTA_NOTE_THRESHOLD:
        direction = "more expansion (more crazing risk)" if delta > 0 else "less expansion (more shivering risk)"
        proposal.notes.append(f"COE moves {delta:+.1f} (x10^-7/K) -- {direction}.")
    if proposal.region_before != proposal.region_after:
        proposal.notes.append(
            f"Stull region: {proposal.region_before.replace('_', ' ')} -> "
            f"{proposal.region_after.replace('_', ' ')}."
        )
    if proposal.risk_before != proposal.risk_after:
        proposal.notes.append(
            f"Durability risk: {proposal.risk_before} -> {proposal.risk_after}."
        )
    if unit == "percent" and abs(proposal.base_total_after - 100.0) > 0.5:
        proposal.notes.append(
            f"Base totals {proposal.base_total_after:g}% after the swap (unchanged by it) -- "
            "the substitution does not renormalize the recipe."
        )


def _rank_score(proposal: SubstitutionProposal) -> float:
    if proposal.coe_delta is None:
        stability = 0.0
    else:
        stability = 1.0 - min(abs(proposal.coe_delta) / COE_SCALE_FOR_RANKING, 1.0)
    return SIMILARITY_WEIGHT * proposal.similarity + COE_STABILITY_WEIGHT * stability


def propose_material_substitutions(
    items: list[Item],
    replace_material_id: int,
    candidates: list[Material],
    materials_by_id: dict[int, Material],
    max_proposals: int = DEFAULT_MAX_PROPOSALS,
) -> list[SubstitutionProposal]:
    """Rank candidate materials as 1:1 weight-for-weight replacements.

    `items` is the recipe as stored: (material_id, amount, amount_unit,
    is_addition). `candidates` is the pool to propose from (typically every
    material in the library); the material being replaced and any material the
    recipe already uses are excluded. Returns at most `max_proposals` proposals,
    best first; an empty list means there is nothing to suggest (the material
    isn't in the recipe, it has no analysis to compare against, or the pool is
    empty).
    """
    target = materials_by_id.get(replace_material_id)
    if target is None or max_proposals <= 0 or not target.oxide_analysis:
        return []
    if not any(material_id == replace_material_id and amount > 0 for material_id, amount, _u, _a in items):
        return []

    used_ids = {material_id for material_id, _a, _u, _ad in items}
    pool = [
        candidate
        for candidate in candidates
        if candidate.id is not None
        and candidate.id != replace_material_id
        and candidate.id not in used_ids
    ]
    if not pool:
        return []

    unit = next((item[2] for item in items if item[0] == replace_material_id), "percent")
    base_before, total_before = _totals(items)
    before = _chemistry(_amounts_for(items, materials_by_id, None, replace_material_id))
    similarities = _similarity_map(target, pool)

    proposals: list[SubstitutionProposal] = []
    for candidate in pool:
        substituted = [
            (
                candidate.id if material_id == replace_material_id else material_id,
                amount,
                item_unit,
                addition,
            )
            for material_id, amount, item_unit, addition in items
        ]
        after = _chemistry(_amounts_for(items, materials_by_id, candidate, replace_material_id))
        base_after, total_after = _totals(substituted)
        proposal = SubstitutionProposal(
            candidate=candidate,
            similarity=similarities.get(candidate.name, 0.0),
            substituted_items=substituted,
            status="ready",
            coe_before=before.coe,
            coe_after=after.coe,
            cone_before=before.cone,
            cone_after=after.cone,
            si_al_before=before.si_al,
            si_al_after=after.si_al,
            region_before=before.region,
            region_after=after.region,
            risk_before=before.risk,
            risk_after=after.risk,
            base_total_before=base_before,
            base_total_after=base_after,
            total_before=total_before,
            total_after=total_after,
        )
        _status_and_notes(proposal, candidate, unit)
        proposal.rank_score = _rank_score(proposal)
        proposals.append(proposal)

    proposals.sort(key=lambda p: (-p.rank_score, -p.similarity, p.candidate.name.lower()))
    return proposals[:max_proposals]
