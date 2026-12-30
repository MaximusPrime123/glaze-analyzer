"""
Formulation/adjustment solver + substitution suggester.

Given a target UMF and a pool of available materials (typically the
user's Phase 1 inventory), solves for the weight-percent recipe that
best approximates the target, subject to: every material's weight
percent >= 0, and all weight percents sum to 100.

Why this is a nonlinear least-squares problem, not plain linear
least-squares / NNLS:
  UMF -> oxide weight-percent is a RATIO (oxide weight / total oxide
  weight after firing off LOI), and different materials carry different
  LOI, so the achieved fired-basis oxide composition is a nonlinear
  (rational) function of the material weight fractions -- not a linear
  one. Rather than approximate that away, we optimize directly against
  the real forward model (the same compute_umf-style math used
  everywhere else in this engine) using SciPy's SLSQP, which handles a
  smooth nonlinear objective with linear equality/bound constraints
  comfortably at the problem sizes involved here (a studio inventory is
  rarely more than a few dozen materials). Multiple restarts are used
  to reduce the chance of landing in a poor local minimum.

No UI imports.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.optimize import minimize

from core.models import Material
from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult, compute_umf

# Oxides central to how a glaze looks/behaves get full weight in the
# solver's objective; minor colorant/opacifier oxides get partial weight
# so the solver doesn't over-fixate on, e.g., a trace Fe2O3 mismatch at
# the expense of the flux/Al2O3/SiO2 backbone. Colorants are usually
# dosed deliberately by the potter anyway.
DEFAULT_OXIDE_WEIGHT_PRIMARY = 1.0
DEFAULT_OXIDE_WEIGHT_MINOR = 0.3

TINY_WEIGHT_PCT_CUTOFF = 0.05  # weight-% below which a material is dropped from the reported recipe
UNREACHABLE_RELATIVE_ERROR = 0.25  # 25% relative miss on a supplied oxide is flagged as a poor match

# Combined targets the published limit tables and potters use. KNaO is the
# shared R2O bucket: its target is the sum of the K2O and Na2O UMF values, so
# any mix of potassium and sodium sources can meet it.
KNAO = "KNaO"
COMPOSITE_OXIDES: dict[str, tuple[str, ...]] = {KNAO: ("K2O", "Na2O")}


def _target_molecular_weight(oxide: str) -> Optional[float]:
    """Molar mass for a target oxide; combined targets use the mean of their parts."""
    components = COMPOSITE_OXIDES.get(oxide)
    if components is None:
        return ref.MOLECULAR_WEIGHTS.get(oxide)
    weights = [
        ref.MOLECULAR_WEIGHTS[part]
        for part in components
        if part in ref.MOLECULAR_WEIGHTS
    ]
    return sum(weights) / len(weights) if weights else None


def _target_is_supplied(oxide: str, supplied_oxides: set[str]) -> bool:
    components = COMPOSITE_OXIDES.get(oxide)
    if components is not None:
        return any(part in supplied_oxides for part in components)
    return oxide in supplied_oxides


def _default_oxide_weight(oxide: str) -> float:
    flux_like = oxide in COMPOSITE_OXIDES or ref.oxide_role(oxide) in (
        "flux",
        "r2o3",
        "ro2",
    )
    return DEFAULT_OXIDE_WEIGHT_PRIMARY if flux_like else DEFAULT_OXIDE_WEIGHT_MINOR


def _is_flux_target(oxide: str) -> bool:
    components = COMPOSITE_OXIDES.get(oxide)
    if components is not None:
        return any(ref.oxide_role(part) == "flux" for part in components)
    return ref.oxide_role(oxide) == "flux"


@dataclass
class OxideFit:
    oxide: str
    target: float
    achieved: float
    diff: float
    pct_error: Optional[float]  # None if target is 0


@dataclass
class SolverResult:
    weight_pct: dict[str, float] = field(default_factory=dict)  # material name -> weight %
    achieved_umf: Optional[UMFResult] = None
    per_oxide_fit: list[OxideFit] = field(default_factory=list)
    overall_fit_score: float = 0.0  # 0-100, 100 = exact match on weighted oxides
    unreachable_oxides: list[str] = field(default_factory=list)
    poorly_matched_oxides: list[str] = field(default_factory=list)
    success: bool = False
    warnings: list[str] = field(default_factory=list)


def _target_wt_pct_from_umf(target_umf: dict[str, float]) -> dict[str, float]:
    """Reconstruct a target as-fired oxide weight-% composition (sums to
    100) from a target UMF. Exact inverse of the forward UMF math: since
    oxide_weight is proportional to UMF_value * molecular_weight (the
    proportionality constant -- flux moles -- cancels out on
    normalization), this recovers the correct relative composition."""
    weighted = {}
    for oxide, umf_val in target_umf.items():
        mw = _target_molecular_weight(oxide)
        if mw is None or not math.isfinite(umf_val) or umf_val <= 0:
            continue
        weighted[oxide] = umf_val * mw
    total = sum(weighted.values())
    if total <= 0:
        return {}
    return {ox: v / total * 100.0 for ox, v in weighted.items()}


def _effective_oxides(material: Material) -> dict[str, float]:
    """Oxide wt% as compute_umf sees it: split quoted compounds, drop unknowns."""
    effective: dict[str, float] = defaultdict(float)
    for oxide, pct in material.oxide_analysis.items():
        if not isinstance(pct, (int, float)) or not math.isfinite(pct) or pct <= 0:
            continue
        components = ref.COMPOUND_OXIDE_COMPONENTS.get(oxide)
        if components is not None:
            for component, mass_fraction in components.items():
                effective[component] += pct * mass_fraction
        elif oxide in ref.ALL_CLASSIFIED_OXIDES:
            effective[oxide] += pct
    return dict(effective)


def _achieved_wt_pct(
    w_pct: np.ndarray,
    materials: list[Material],
    effective_oxides: Optional[list[dict[str, float]]] = None,
) -> dict[str, float]:
    raw: dict[str, float] = defaultdict(float)
    if effective_oxides is None:
        effective_oxides = [_effective_oxides(material) for material in materials]
    for j, oxides in enumerate(effective_oxides):
        wf = w_pct[j] / 100.0
        if wf <= 0:
            continue
        for oxide, pct in oxides.items():
            raw[oxide] += wf * pct
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {ox: v / total * 100.0 for ox, v in raw.items()}


def solve_formulation(
    target_umf: dict[str, float],
    available_materials: list[Material],
    oxide_weights: Optional[dict[str, float]] = None,
    n_restarts: int = 6,
    seed: int = 0,
) -> SolverResult:
    """Solve for a weight-percent recipe (from `available_materials`,
    typically the user's inventory) that best approximates `target_umf`
    (a dict of oxide -> UMF value, flux-normalized to 1.0)."""
    result = SolverResult()

    if not available_materials:
        result.warnings.append("No available materials supplied -- nothing to solve with.")
        return result

    # Keep only finite positive targets: a NaN, infinity or negative value
    # cannot be matched and would poison the fit score.
    cleaned_targets: dict[str, float] = {}
    dropped_targets: list[str] = []
    for oxide, value in target_umf.items():
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value > 0
        ):
            cleaned_targets[oxide] = float(value)
        elif value != 0:
            dropped_targets.append(str(oxide))
    target_umf = cleaned_targets
    if dropped_targets:
        result.warnings.append(
            "Ignored target value(s) that are zero, negative, NaN or infinite: "
            f"{', '.join(sorted(dropped_targets))}"
        )
    for composite, components in COMPOSITE_OXIDES.items():
        if composite in target_umf:
            separate = [oxide for oxide in components if oxide in target_umf]
            if separate:
                result.warnings.append(
                    f"{composite} already combines {' + '.join(components)}; "
                    f"ignored the separate {', '.join(separate)} target(s)."
                )
                for oxide in separate:
                    target_umf.pop(oxide, None)

    target_wt_pct = _target_wt_pct_from_umf(target_umf)
    if not target_wt_pct:
        result.warnings.append(
            "Target UMF has no oxides with known molecular weights -- "
            "cannot reconstruct a target composition to solve toward."
        )
        return result

    n = len(available_materials)
    effective_oxides = [_effective_oxides(m) for m in available_materials]
    oxide_universe = set(target_wt_pct) | {
        ox for oxides in effective_oxides for ox in oxides
    }

    weights = dict(oxide_weights) if oxide_weights else {}
    for ox in oxide_universe:
        weights.setdefault(ox, _default_oxide_weight(ox))

    # Flag oxides the target wants that literally no available material
    # supplies -- the solver can't invent them, so surface this up front
    # rather than let it show up only as silent residual error.
    supplied_oxides = {
        ox for oxides in effective_oxides for ox, pct in oxides.items() if pct > 0
    }
    for ox, target_pct in target_wt_pct.items():
        if target_pct > 0.5 and not _target_is_supplied(ox, supplied_oxides):
            result.unreachable_oxides.append(ox)

    if any(ox in COMPOSITE_OXIDES for ox in target_umf):
        # The weight-% approximation cannot express a combined KNaO target:
        # K2O and Na2O carry different masses per mole, so their sum has no
        # single weight target until a recipe picks the K/Na split. Compare
        # flux-normalized UMF values instead; then K2O + Na2O is exact.
        target_flux_total = sum(
            value
            for oxide, value in target_umf.items()
            if _is_flux_target(oxide)
        )
        normalizer = target_flux_total if target_flux_total > 0 else 1.0
        target_umf_scaled = {
            oxide: value / normalizer for oxide, value in target_umf.items()
        }
        component_oxides = {
            part
            for oxide in target_umf
            if oxide in COMPOSITE_OXIDES
            for part in COMPOSITE_OXIDES[oxide]
        }
        oxide_mw = {ox: ref.MOLECULAR_WEIGHTS.get(ox) for ox in oxide_universe}
        flux_universe = {
            ox for ox in oxide_universe if ref.oxide_role(ox) == "flux"
        }

        def achieved_umf_values(w_pct: np.ndarray) -> Optional[dict[str, float]]:
            raw: dict[str, float] = defaultdict(float)
            for j, oxides in enumerate(effective_oxides):
                wf = w_pct[j] / 100.0
                if wf <= 0:
                    continue
                for oxide, pct in oxides.items():
                    raw[oxide] += wf * pct
            moles = {
                oxide: mass / oxide_mw[oxide]
                for oxide, mass in raw.items()
                if oxide_mw.get(oxide)
            }
            flux_total = sum(moles.get(oxide, 0.0) for oxide in flux_universe)
            if flux_total <= 0:
                return None
            values = {
                oxide: moles.get(oxide, 0.0) / flux_total
                for oxide in oxide_universe
            }
            for composite, components in COMPOSITE_OXIDES.items():
                if composite in values:
                    values[composite] = sum(
                        values.get(part, 0.0) for part in components
                    )
            return values

        def objective(w_pct: np.ndarray) -> float:
            achieved = achieved_umf_values(w_pct)
            if achieved is None:
                return 1e12
            err = 0.0
            for ox in oxide_universe:
                if ox in component_oxides:
                    continue
                diff = achieved.get(ox, 0.0) - target_umf_scaled.get(ox, 0.0)
                err += weights[ox] * diff * diff
            return err
    else:

        def objective(w_pct: np.ndarray) -> float:
            achieved = _achieved_wt_pct(w_pct, available_materials, effective_oxides)
            err = 0.0
            for ox in oxide_universe:
                diff = achieved.get(ox, 0.0) - target_wt_pct.get(ox, 0.0)
                err += weights[ox] * diff * diff
            return err

    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 100.0}]
    bounds = [(0.0, 100.0)] * n

    rng = np.random.default_rng(seed)
    best = None
    best_obj = math.inf

    # Restart pool: equal-weight start, a target-proportional-ish start
    # (materials that supply more of the wanted oxides get more initial
    # weight), and several random simplex draws -- cheap insurance
    # against SLSQP settling into a poor local minimum.
    init_guesses = [np.full(n, 100.0 / n)]

    affinity = np.zeros(n)
    for j, oxides in enumerate(effective_oxides):
        score = sum(oxides.get(ox, 0.0) * weights.get(ox, 0.0) * target_wt_pct.get(ox, 0.0) for ox in oxide_universe)
        for composite, components in COMPOSITE_OXIDES.items():
            if composite in target_wt_pct:
                supplied = sum(oxides.get(part, 0.0) for part in components)
                score += supplied * weights.get(composite, 0.0) * target_wt_pct[composite]
        affinity[j] = max(score, 0.0)
    if affinity.sum() > 0:
        init_guesses.append(affinity / affinity.sum() * 100.0)

    for _ in range(max(n_restarts - len(init_guesses), 0)):
        draw = rng.dirichlet(np.ones(n)) * 100.0
        init_guesses.append(draw)

    for x0 in init_guesses:
        try:
            res = minimize(
                objective,
                x0,
                method="SLSQP",
                bounds=bounds,
                constraints=constraints,
                options={"maxiter": 300, "ftol": 1e-10},
            )
        except Exception as exc:  # pragma: no cover - defensive
            result.warnings.append(f"Solver restart failed: {exc}")
            continue
        if res.success and res.fun < best_obj:
            best_obj = res.fun
            best = res.x

    if best is None:
        result.warnings.append(
            "Optimizer did not converge from any starting point -- "
            "target may be infeasible with these materials, or try "
            "again with a larger/more diverse inventory."
        )
        return result

    # Clean up: zero out negligible weights, rescale remainder to sum
    # exactly 100, then recompute the achieved UMF using the real
    # compute_umf machinery (not the optimizer's internal numerics) so
    # everything reported is self-consistent with the rest of the engine.
    best = np.where(best < TINY_WEIGHT_PCT_CUTOFF, 0.0, best)
    if best.sum() <= 0:
        result.warnings.append("Solved recipe collapsed to all-zero weights -- infeasible target.")
        return result
    best = best / best.sum() * 100.0

    items = [(m, float(w)) for m, w in zip(available_materials, best) if w > 0]
    achieved_umf = compute_umf(items)
    result.achieved_umf = achieved_umf
    for warning in achieved_umf.warnings:
        if warning not in result.warnings:
            result.warnings.append(warning)
    if not achieved_umf.flux:
        result.warnings.append(
            "The solved mixture has no usable flux-normalized UMF, so its fit "
            "cannot be scored or saved. Add a flux-bearing material and solve again."
        )
        return result
    result.weight_pct = {m.name: round(w, 2) for m, w in items}
    result.success = True

    all_achieved = achieved_umf.all_oxides()
    for oxide, target_val in sorted(target_umf.items()):
        if oxide in COMPOSITE_OXIDES:
            achieved_val = sum(
                all_achieved.get(part, 0.0) for part in COMPOSITE_OXIDES[oxide]
            )
        else:
            achieved_val = all_achieved.get(oxide, 0.0)
        diff = achieved_val - target_val
        pct_error = (diff / target_val * 100.0) if target_val else None
        result.per_oxide_fit.append(
            OxideFit(oxide=oxide, target=target_val, achieved=achieved_val, diff=diff, pct_error=pct_error)
        )
        if pct_error is not None and abs(pct_error) / 100.0 > UNREACHABLE_RELATIVE_ERROR and oxide not in result.unreachable_oxides:
            result.poorly_matched_oxides.append(oxide)

    # Overall fit score: weighted RMS relative error on oxides with a
    # meaningful target value, mapped to a 0-100 "closeness" score.
    sq_errs = []
    for fit in result.per_oxide_fit:
        if fit.target and fit.target > 0.01:
            w = weights.get(fit.oxide, _default_oxide_weight(fit.oxide))
            rel_err = fit.diff / fit.target
            sq_errs.append(w * rel_err * rel_err)
    if sq_errs:
        rms_rel_err = math.sqrt(sum(sq_errs) / len(sq_errs))
        result.overall_fit_score = round(max(0.0, 100.0 * (1.0 - min(rms_rel_err, 1.0))), 1)

    if result.unreachable_oxides:
        result.warnings.append(
            "Target calls for "
            + ", ".join(sorted(result.unreachable_oxides))
            + " but no available material supplies any of it -- these "
            "cannot be reached regardless of proportions. Add a source "
            "material to inventory or drop them from the target."
        )
    if result.poorly_matched_oxides:
        result.warnings.append(
            "Solved recipe is off by more than "
            f"{int(UNREACHABLE_RELATIVE_ERROR*100)}% (relative) on: "
            + ", ".join(sorted(result.poorly_matched_oxides))
            + " -- inventory may lack a strong-enough source for these "
            "even though something contributes a little."
        )
    result.warnings.append(
        "Least-squares fit against the target UMF -- always run a test "
        "tile on the solved recipe before trusting it; solver fit "
        "quality doesn't guarantee real-world glaze behavior."
    )

    return result


# =======================================================================
# Substitution suggester
# =======================================================================

@dataclass
class SubstituteSuggestion:
    material_name: str
    similarity: float  # 0-1, cosine similarity over shared oxide space
    notable_differences: list[str] = field(default_factory=list)


def suggest_substitutes(
    target_material: Material,
    available_materials: list[Material],
    top_n: int = 3,
    min_similarity: float = 0.5,
) -> list[SubstituteSuggestion]:
    """Suggest in-inventory materials with the most similar oxide
    contribution to `target_material` (e.g. a recipe calls for a
    material the user doesn't have on hand). Similarity is cosine
    similarity over the union of oxide keys (weight-% analysis basis,
    missing oxides treated as 0)."""
    target_oxides_map = _effective_oxides(target_material)
    target_oxides = set(target_oxides_map)
    candidates = [
        m for m in available_materials
        if m.id != target_material.id and m.name != target_material.name
    ]
    if not candidates or not target_oxides:
        return []

    suggestions: list[SubstituteSuggestion] = []
    for candidate in candidates:
        candidate_oxides = _effective_oxides(candidate)
        oxide_union = target_oxides | set(candidate_oxides)
        if not oxide_union:
            continue
        t_vec = np.array([target_oxides_map.get(ox, 0.0) for ox in oxide_union])
        c_vec = np.array([candidate_oxides.get(ox, 0.0) for ox in oxide_union])
        t_norm = np.linalg.norm(t_vec)
        c_norm = np.linalg.norm(c_vec)
        if t_norm == 0 or c_norm == 0:
            continue
        similarity = float(np.dot(t_vec, c_vec) / (t_norm * c_norm))
        if similarity < min_similarity:
            continue

        diffs = []
        for ox in sorted(oxide_union, key=lambda o: -abs(target_oxides_map.get(o, 0.0) - candidate_oxides.get(o, 0.0))):
            t_val = target_oxides_map.get(ox, 0.0)
            c_val = candidate_oxides.get(ox, 0.0)
            delta = c_val - t_val
            if abs(delta) < 0.5:
                continue
            sign = "+" if delta > 0 else ""
            diffs.append(f"{ox} {sign}{delta:.1f}")
            if len(diffs) >= 4:
                break

        suggestions.append(
            SubstituteSuggestion(
                material_name=candidate.name,
                similarity=round(similarity, 3),
                notable_differences=diffs,
            )
        )

    suggestions.sort(key=lambda s: -s.similarity)
    return suggestions[:top_n]
