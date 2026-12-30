"""
UMF (Unity Molecular Formula) calculator.

Converts a weight-percent (or weight-in-grams -- units cancel out, only
ratios matter) glaze recipe into the standard flux-normalized unity
molecular formula, plus the Si:Al molar ratio and a reusable oxide
weight-percent breakdown that the other chemistry modules (COE, cone,
Stull, durability triangle, solver) build on.

No UI imports. Depends only on core.models.Material (Phase 1) and
core.chemistry.reference_data.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from core.models import Material
from core.chemistry import reference_data as ref


@dataclass
class UMFResult:
    # UMF values keyed by oxide symbol, split by role. `flux` sums to
    # 1.0 by construction (that's the definition of "unity").
    flux: dict[str, float] = field(default_factory=dict)
    r2o3: dict[str, float] = field(default_factory=dict)
    ro2: dict[str, float] = field(default_factory=dict)
    minor: dict[str, float] = field(default_factory=dict)

    # As-fired oxide weight-% composition (volatiles/LOI excluded,
    # renormalized to sum to 100). Used by COE (weight-fraction basis)
    # and by the solver (target reconstruction).
    fired_oxide_wt_pct: dict[str, float] = field(default_factory=dict)

    si_al_ratio: Optional[float] = None
    total_flux_moles: float = 0.0
    warnings: list[str] = field(default_factory=list)

    def umf(self, oxide: str) -> float:
        """UMF value for any oxide regardless of which bucket it's in."""
        return self.flux.get(oxide, self.r2o3.get(oxide, self.ro2.get(oxide, self.minor.get(oxide, 0.0))))

    def all_oxides(self) -> dict[str, float]:
        merged: dict[str, float] = {}
        merged.update(self.flux)
        merged.update(self.r2o3)
        merged.update(self.ro2)
        merged.update(self.minor)
        return merged

    def flux_breakdown_pct(self) -> dict[str, float]:
        """Each flux oxide's share of total flux, as a percentage of the
        unity-normalized flux=1.0 total (i.e. flux dict values * 100,
        since flux already sums to 1.0)."""
        return {ox: val * 100.0 for ox, val in self.flux.items()}


def compute_umf(items: list[tuple[Material, float]]) -> UMFResult:
    """Compute the UMF for a weight-percent (or weight-in-grams) recipe.

    `items` is a list of (Material, amount) pairs. Amounts just need to
    be in a consistent unit across the list (percent OR grams) -- UMF is
    scale- and unit-invariant, so we normalize internally.
    """
    result = UMFResult()

    # Drop rows whose amount cannot describe a weight: zero, negative,
    # NaN or infinite. One bad row would otherwise turn every oxide value
    # into NaN and hide the rest of the recipe.
    usable_items = [
        (material, amount)
        for material, amount in items
        if isinstance(amount, (int, float)) and math.isfinite(amount) and amount > 0
    ]
    total_amount = sum(amount for _, amount in usable_items)
    if total_amount <= 0:
        result.warnings.append(
            "Recipe has zero or negative total weight -- cannot compute UMF."
        )
        return result

    # Step 1: weight of each oxide per 100 parts of the RAW recipe
    # (before firing). oxide_analysis is already net of LOI (see Phase 1
    # seed_data docstring: oxide wt% + LOI wt% ~= 100 for raw materials),
    # so no separate LOI adjustment is needed here.
    raw_oxide_wt: dict[str, float] = defaultdict(float)
    unrecognized_oxides: set[str] = set()
    bad_oxide_values: set[str] = set()
    for material, amount in usable_items:
        weight_fraction = amount / total_amount
        for oxide, wt_pct in material.oxide_analysis.items():
            if (
                not isinstance(wt_pct, (int, float))
                or not math.isfinite(wt_pct)
                or wt_pct < 0
            ):
                bad_oxide_values.add(oxide)
                continue
            share = weight_fraction * wt_pct
            components = ref.COMPOUND_OXIDE_COMPONENTS.get(oxide)
            if components is not None:
                # A data sheet wrote a compound where an oxide belongs (most
                # often Zircopax quoted as ZrSiO4). Split it into its real
                # oxides: counting the whole thing as one unknown minor oxide
                # would drop both its ZrO2 and its SiO2 from the UMF, skewing
                # the Si:Al ratio and the COE without saying so.
                for component, mass_fraction in components.items():
                    raw_oxide_wt[component] += share * mass_fraction
                continue
            raw_oxide_wt[oxide] += share
            if oxide not in ref.ALL_CLASSIFIED_OXIDES:
                unrecognized_oxides.add(oxide)

    if bad_oxide_values:
        result.warnings.append(
            "Ignored oxide value(s) that are not non-negative finite numbers: "
            f"{', '.join(sorted(bad_oxide_values))}. Fix the material analysis."
        )

    if unrecognized_oxides:
        result.warnings.append(
            "Unrecognized oxide(s) found in recipe materials, treated as "
            f"untracked minor oxides (not molecular-weight-converted, not "
            f"included in UMF): {', '.join(sorted(unrecognized_oxides))}. "
            "Add them to reference_data.MOLECULAR_WEIGHTS to include them."
        )
        # Drop anything we have no molecular weight for so downstream
        # math doesn't KeyError -- keep the recipe's other oxides usable.
        for ox in unrecognized_oxides:
            raw_oxide_wt.pop(ox, None)

    # Step 2: as-fired oxide weight-% composition (renormalize to 100,
    # excluding the mass lost as LOI/volatiles during firing).
    fired_basis_total = sum(raw_oxide_wt.values())
    if fired_basis_total <= 0:
        result.warnings.append(
            "Recipe's materials have no recognized oxide content -- "
            "cannot compute UMF."
        )
        return result
    result.fired_oxide_wt_pct = {
        ox: (wt / fired_basis_total) * 100.0 for ox, wt in raw_oxide_wt.items()
    }

    # Step 3: convert oxide weight to moles.
    moles: dict[str, float] = {}
    for oxide, wt in raw_oxide_wt.items():
        mw = ref.MOLECULAR_WEIGHTS.get(oxide)
        if mw is None:
            continue  # already warned above
        moles[oxide] = wt / mw

    # Step 4: normalize so total flux (RO + R2O) moles = 1.0 (the
    # definition of "unity" in unity molecular formula).
    flux_moles_sum = sum(m for ox, m in moles.items() if ref.oxide_role(ox) == "flux")
    result.total_flux_moles = flux_moles_sum
    if flux_moles_sum <= 0:
        result.warnings.append(
            "Recipe contains no flux oxides (Li2O/Na2O/K2O/CaO/MgO/SrO/"
            "BaO/ZnO/PbO) -- UMF cannot be normalized (division by zero "
            "flux). This recipe cannot melt as formulated; UMF is "
            "undefined."
        )
        return result

    for oxide, m in moles.items():
        role = ref.oxide_role(oxide)
        umf_val = m / flux_moles_sum
        if role == "flux":
            result.flux[oxide] = umf_val
        elif role == "r2o3":
            result.r2o3[oxide] = umf_val
        elif role == "ro2":
            result.ro2[oxide] = umf_val
        else:
            result.minor[oxide] = umf_val

    # Step 5: Si:Al molar ratio.
    sio2 = result.ro2.get("SiO2", 0.0)
    al2o3 = result.r2o3.get("Al2O3", 0.0)
    if al2o3 > 0:
        result.si_al_ratio = sio2 / al2o3
    else:
        result.si_al_ratio = None
        if sio2 > 0:
            result.warnings.append(
                "Recipe has no Al2O3 -- Si:Al ratio is undefined "
                "(glaze is very likely to be under-stabilized/runny)."
            )

    return result


def umf_from_recipe(
    recipe_items: list,
    materials_by_id: dict[int, Material],
) -> UMFResult:
    """Convenience wrapper for Phase 1's Recipe/RecipeItem objects.

    `recipe_items` is a list of core.models.RecipeItem (or anything with
    .material_id and .amount). `materials_by_id` maps material_id ->
    Material, e.g. built once via {m.id: m for m in list_materials(conn)}.
    Recipe items using amount_unit='grams' work fine alongside 'percent'
    items *only if the whole recipe uses one unit consistently* -- UMF
    doesn't care which unit, but mixing percent and grams in the same
    recipe would silently misweight it, so we check for that.
    """
    units_used = {getattr(ri, "amount_unit", "percent") for ri in recipe_items}
    if len(units_used) > 1:
        raise ValueError(
            f"Recipe mixes amount units ({units_used}) -- UMF requires a "
            "single consistent unit (all percent or all grams) across "
            "the whole recipe."
        )

    items: list[tuple[Material, float]] = []
    missing: list[int] = []
    for ri in recipe_items:
        material = materials_by_id.get(ri.material_id)
        if material is None:
            missing.append(ri.material_id)
            continue
        items.append((material, ri.amount))

    if missing:
        raise KeyError(
            f"materials_by_id is missing material_id(s) {missing} "
            "referenced by this recipe."
        )

    return compute_umf(items)
