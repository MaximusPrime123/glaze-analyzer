"""
Plain-language analysis and formulation advice for a clay body that has
been placed on the Fabbri & Fiori diagram.

Everything here is a STARTING GUIDE from the fired oxide analysis. It is
not a test result. Real vitrification, colour, strength and glaze fit
depend on raw materials, particle size, firing schedule and kiln
atmosphere. Always fire test bars or test tiles before changing a working
body.

No Qt imports: the chemistry tests and the Clay Bodies tab use this
module directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from core.chemistry.coe import estimate_coe
from core.chemistry.compatibility import check_glaze_body_compatibility
from core.chemistry.fabbri_fiori import (
    FabbriFioriPosition,
    fabbri_fiori_for_recipe,
    fabbri_fiori_position,
)
from core.chemistry.umf import compute_umf

# Section keys and headings shared with the Clay Bodies tab.
ANALYSIS_SECTION_TITLES: tuple[tuple[str, str], ...] = (
    ("vitrification", "Vitrification"),
    ("fired_colour", "Fired colour"),
    ("structural_stability", "Structural stability"),
    ("strength", "Strength"),
    ("firing_window", "Firing window"),
    ("atmosphere", "Firing atmosphere"),
)

ANALYSIS_CAVEAT = (
    "These notes are a starting guide from the oxide analysis. They are not a "
    "test result. Fire test bars before you change a working body."
)

# Oxides that colour a fired body even in small amounts.
COLOURING_OXIDES: tuple[str, ...] = (
    "CoO",
    "Co3O4",
    "CuO",
    "Cr2O3",
    "MnO2",
    "MnO",
    "NiO",
    "V2O5",
)


@dataclass(frozen=True)
class AdviceSection:
    key: str
    title: str
    text: str


@dataclass
class ClayBodyAdvice:
    sections: list[AdviceSection] = field(default_factory=list)
    cone6_advice: str = ""
    cone10_advice: str = ""
    whiteness_advice: Optional[str] = None


@dataclass(frozen=True)
class FitTrialSuggestion:
    """One clickable fit suggestion for the trial change preview."""

    label: str
    target: str
    material_id: int
    amount_pct: float
    replace_material_id: Optional[int] = None


@dataclass
class GlazeFitAdvice:
    glaze_coe: Optional[float] = None
    body_coe: Optional[float] = None
    body_coe_estimated: bool = False
    diff: Optional[float] = None
    risk_zone: str = "unknown"
    direction: Optional[str] = None
    summary: str = ""
    suggestions: list[str] = field(default_factory=list)
    trials: list[FitTrialSuggestion] = field(default_factory=list)
    caveat: str = ""


def _oxide(position: FabbriFioriPosition, oxide: str) -> float:
    return float(position.oxide_wt_pct.get(oxide, 0.0))


def _iron_pct(position: FabbriFioriPosition) -> float:
    return _oxide(position, "Fe2O3") + _oxide(position, "FeO")


def _pct(value: float) -> str:
    return f"{value:.1f}%"


def _other_colorants(position: FabbriFioriPosition) -> list[str]:
    return [
        f"{name} {position.oxide_wt_pct[name]:.1f}%"
        for name in COLOURING_OXIDES
        if position.oxide_wt_pct.get(name, 0.0) >= 0.1
    ]


def _range_at_least(value: float, threshold: float) -> bool:
    """Compare with 0.1% tolerance so a tiny mix shift keeps the same band."""
    return value >= threshold - 0.1


def _range_below(value: float, threshold: float) -> bool:
    """Compare with 0.1% tolerance so a tiny mix shift keeps the same band."""
    return value < threshold + 0.1


def estimated_cone_range(position: FabbriFioriPosition) -> str:
    """Rough firing range from the Fabbri components, as a guide only."""
    other = position.other_pct
    al = position.al2o3_pct
    keys = position.region_keys
    if "red" in keys:
        if _range_at_least(other, 22.0) or _range_below(al, 17.0):
            return "cone 4-7"
        if _range_at_least(other, 18.0):
            return "cone 5-8"
        return "cone 6-8"
    if "structural" in keys:
        if _range_at_least(other, 19.0) or _range_below(al, 20.0):
            return "cone 5-8"
        if _range_at_least(other, 13.0):
            return "cone 6-9"
        return "cone 7-10"
    if "white" in keys:
        if _range_at_least(other, 11.0):
            return "cone 7-9"
        if _range_at_least(other, 8.0):
            return "cone 8-10"
        return "cone 9-10 or higher"
    if _range_at_least(other, 20.0):
        return "cone 5-7"
    if _range_at_least(other, 12.0):
        return "cone 6-9"
    if _range_at_least(other, 8.0):
        return "cone 8-10"
    return "cone 9-10 or higher"


def _vitrification_text(position: FabbriFioriPosition) -> str:
    other = position.other_pct
    al = position.al2o3_pct
    keys = position.region_keys
    if "white" in keys:
        text = (
            "White stoneware field: high alumina and low other oxides. "
            "This mix is refractory and usually matures near cone 9-10. "
            "At cone 6 it can stay porous and weak."
        )
        if other < 9.5:
            text += (
                f" Other oxides are {_pct(other)}, below the level that usually "
                "seals a clay body by cone 6."
            )
        else:
            text += (
                f" Other oxides are {_pct(other)}, enough to help it densify at cone 6-8."
            )
    elif "red" in keys:
        text = (
            f"Red stoneware field: iron-rich and higher in other oxides ({_pct(other)}). "
            "Iron acts as a flux, so this body usually vitrifies by cone 6-8."
        )
        if other >= 20.0 or al < 18.0:
            text += " The flux load is high. Check for bloating or warping near cone 8 and above."
    elif "structural" in keys:
        text = (
            f"Structural ceramic field: moderate alumina and {_pct(other)} other oxides. "
            "These bodies usually mature at cone 6-9, earlier than white stoneware."
        )
        if other >= 19.0:
            text += " With this much other oxide, the body can soften quickly above cone 8."
    else:
        text = (
            f"Outside the named fields. Other oxides are {_pct(other)} and Al2O3 is {_pct(al)}. "
            "Use the cone advice below to judge how easily it should densify."
        )
    return text


def _fired_colour_text(position: FabbriFioriPosition) -> str:
    fe = _iron_pct(position)
    ti = _oxide(position, "TiO2")
    if fe < 0.5:
        text = f"Very low iron (Fe2O3 {_pct(fe)}). Likely white to off-white in oxidation."
    elif fe < 1.5:
        text = (
            f"Low iron (Fe2O3 {_pct(fe)}). Likely cream or off-white in oxidation "
            "and light grey in reduction."
        )
    elif fe < 3.5:
        text = (
            f"Moderate iron (Fe2O3 {_pct(fe)}). Likely buff, tan or light brown in "
            "oxidation and grey-brown in reduction."
        )
    elif fe < 6.5:
        text = (
            f"Iron-rich (Fe2O3 {_pct(fe)}). Likely red-brown or terracotta in oxidation "
            "and darker brown in reduction."
        )
    else:
        text = (
            f"Very iron-rich (Fe2O3 {_pct(fe)}). Likely red to dark red-brown in oxidation "
            "and dark brown to purple-black in reduction."
        )
    if ti >= 0.8:
        text += (
            f" TiO2 is {_pct(ti)}. It adds a cream or yellow cast in oxidation and "
            "can give grey-blue tones with iron in reduction."
        )
    elif ti >= 0.3:
        text += f" TiO2 is {_pct(ti)}, which can add a slight cream cast in oxidation."
    colorants = _other_colorants(position)
    if colorants:
        text += " Other colouring oxides present: " + ", ".join(colorants) + "."
    text += " Raw material impurities and the kiln atmosphere also change the fired colour."
    return text


def _stability_text(position: FabbriFioriPosition) -> str:
    al = position.al2o3_pct
    other = position.other_pct
    ratio = (other / al) if al > 0 else 0.0
    if al < 18.0 or ratio > 0.95 or other >= 22.0:
        text = (
            f"Lower stability at high temperature. Al2O3 is {_pct(al)} against "
            f"{_pct(other)} other oxides. The body can slump or warp when overfired. "
            "Stay in the lower half of its range and support thin forms."
        )
    elif ratio < 0.36 or other < 7.0 or ("white" in position.region_keys and other < 9.0):
        text = (
            f"Very stable and refractory. Al2O3 is {_pct(al)} against {_pct(other)} "
            "other oxides. It resists slumping, but it may not seal at cone 6."
        )
    else:
        text = (
            f"Good stability. Al2O3 is {_pct(al)} against {_pct(other)} other oxides. "
            "This is a normal balance for a stoneware body. It should hold shape through "
            "its estimated range."
        )
    if al >= 28.0:
        text += " Very high alumina makes the body stiff and raises the temperature it needs to mature."
    return text


def _strength_text(position: FabbriFioriPosition) -> str:
    al = position.al2o3_pct
    sio2 = position.sio2_pct
    if al >= 22.0:
        text = (
            f"Good fired strength. Al2O3 is {_pct(al)}, which forms a strong mullite "
            "network. The body must still reach vitrification to be strong."
        )
    elif al >= 18.0:
        text = (
            f"Normal stoneware strength. Al2O3 is {_pct(al)}. Strength rises as the "
            "body densifies."
        )
    else:
        text = (
            f"Lower fired strength. Al2O3 is only {_pct(al)}, so the body can chip or "
            "warp more easily. Add kaolin or ball clay to raise alumina if you need a "
            "stronger body."
        )
    if sio2 < 55.0:
        text += (
            f" SiO2 is low ({_pct(sio2)}), so there is less glass former and the body "
            "may need more flux to densify."
        )
    elif sio2 > 75.0:
        text += (
            f" SiO2 is high ({_pct(sio2)}). High free silica can cause cooling cracks if "
            "the kiln cools fast."
        )
    return text


def _firing_window_text(position: FabbriFioriPosition) -> str:
    other = position.other_pct
    al = position.al2o3_pct
    cone_range = estimated_cone_range(position)
    if other >= 20.0 or (other >= 17.0 and al < 19.0) or al < 18.0:
        shape = (
            "Narrow. High flux or low alumina makes the body soften and warp quickly "
            "once it matures."
        )
    elif other < 6.5:
        shape = (
            "Broad on the high side, but the body can stay porous below the top of the range."
        )
    elif "white" in position.region_keys:
        shape = (
            "Fairly narrow. Low flux makes the body slow to densify, then it softens "
            "over a short span."
        )
    else:
        shape = "Moderate. Check test bars below and above your target cone."
    return (
        f"Estimated firing range from the oxide mix: {cone_range}. {shape} "
        "This is a guide, not a limit."
    )


def _atmosphere_text(position: FabbriFioriPosition) -> str:
    fe = _iron_pct(position)
    if fe < 1.0:
        text = (
            "Oxidation keeps the body cream or white. Reduction turns trace iron grey "
            "or blue-grey and can look uneven."
        )
    elif fe < 3.5:
        text = (
            "Oxidation gives buff or tan. Reduction gives grey to grey-brown, often "
            "darker and mottled."
        )
    elif fe < 6.5:
        text = (
            "Oxidation gives red-brown. Reduction gives darker brown, and the iron helps "
            "the body mature earlier."
        )
    else:
        text = (
            "Oxidation gives red or terracotta. Reduction gives dark brown to "
            "purple-black. Iron acts as a strong flux in reduction, so watch for "
            "bloating and warping near cone 9-10."
        )
    text += (
        " Reduction usually makes fluxes work at a lower temperature than oxidation. "
        "Test at the lower end of the range if you reduce."
    )
    return text


def _cone6_advice(position: FabbriFioriPosition) -> str:
    other = position.other_pct
    al = position.al2o3_pct
    fe = _iron_pct(position)
    if other < 9.5:
        text = (
            f"At cone 6 this body is likely under-vitrified: other oxides are only "
            f"{_pct(other)}. Raise the flux share. Add nepheline syenite or feldspar "
            "(K2O/Na2O) in small steps, for example 3-5% of the dry mix, or add 2-3% "
            "wollastonite/whiting (CaO) or talc (MgO). "
        )
        if al > 26.0:
            text += "Al2O3 is high, so you can also lower the kaolin or ball clay a little. "
        text += "Aim for about 10-18% other oxides with Al2O3 about 18-26%."
    elif other > 20.0:
        text = (
            f"At cone 6 this body is already flux-rich: other oxides are {_pct(other)}. "
            "Do not add more flux. Raise the alumina or silica share to widen the range: "
            "add 3-5% kaolin or ball clay (Al2O3) and/or silica, and reduce feldspar, "
            "whiting or talc. Aim for about 10-18% other oxides and Al2O3 about 18-26%."
        )
    else:
        text = (
            f"At cone 6 the flux share is workable: other oxides are {_pct(other)}. "
            "Keep the ratio near this level. "
        )
        if al > 26.0:
            text += (
                f"Al2O3 is high ({_pct(al)}), so replacing a little kaolin with feldspar "
                "can help it densify at cone 6. "
            )
        elif al < 18.0:
            text += (
                f"Al2O3 is low ({_pct(al)}), so add kaolin or ball clay to strengthen "
                "the body and widen the range. "
            )
        else:
            text += (
                "If test bars stay porous, raise flux by about 1-2% (nepheline syenite "
                "or whiting) at a time. If they warp, raise alumina with kaolin. "
            )
        text += "Aim for Al2O3 about 18-26%."
    if fe >= 6.5:
        text += " The iron content also acts as a flux at cone 6."
    return text


def _cone10_advice(position: FabbriFioriPosition) -> str:
    other = position.other_pct
    al = position.al2o3_pct
    fe = _iron_pct(position)
    if other > 14.0:
        text = (
            f"At cone 10 this body is too flux-rich: other oxides are {_pct(other)}. "
            "It may bloat, warp or stick to the shelf. Lower the flux share and raise "
            "alumina: add kaolin or ball clay (Al2O3) and silica, and cut back feldspar, "
            "nepheline syenite, whiting, talc or iron-rich clay. Aim for about 6-13% "
            "other oxides with Al2O3 about 21-29%."
        )
    elif other < 5.5:
        text = (
            f"At cone 10 this body is very refractory: other oxides are only {_pct(other)}. "
            "It may stay porous. Raise the flux share a little: start with 1-3% feldspar "
            "or nepheline syenite (K2O/Na2O) or 1-2% whiting/talc (CaO/MgO), and test. "
            "Aim for about 6-13% other oxides with Al2O3 about 21-29%."
        )
    else:
        text = (
            f"At cone 10 the flux share is workable: other oxides are {_pct(other)}. "
            "Keep it low and hold Al2O3 high enough for shape. "
        )
        if al < 21.0:
            text += (
                f"Al2O3 is low ({_pct(al)}) for cone 10; add kaolin or ball clay to "
                "reduce warping. "
            )
        elif al > 29.0:
            text += (
                f"Al2O3 is high ({_pct(al)}); a test bar will show whether it seals at "
                "cone 10 or needs a little more flux. "
            )
        text += "Aim for Al2O3 about 21-29%."
    if fe >= 6.5:
        text += " The iron content adds flux; at cone 10 this raises the risk of bloating."
    return text


def _whiteness_advice(position: FabbriFioriPosition) -> Optional[str]:
    if "white" not in position.region_keys:
        return None
    fe = _iron_pct(position)
    ti = _oxide(position, "TiO2")
    lines = [
        "This clay body lands in the white stoneware field, so you can aim for a white fired body."
    ]
    if fe >= 1.0:
        lines.append(
            f"Iron is the main colouring oxide here: Fe2O3 is {_pct(fe)}. Reduce iron-bearing "
            "materials (red or buff clay, high-iron ball clay) and use low-iron kaolin "
            "(for example Grolleg or EPK), low-iron ball clay and white-firing feldspar. "
            "Keep Fe2O3 below about 1% for white in oxidation and below about 0.5% for "
            "the whitest body."
        )
    elif fe >= 0.5:
        lines.append(
            f"Fe2O3 is {_pct(fe)}, already fairly low. To get a whiter body, replace any "
            "remaining iron-bearing clay with low-iron kaolin or ball clay and aim below "
            "about 0.5% Fe2O3."
        )
    else:
        lines.append(f"Fe2O3 is very low ({_pct(fe)}), which is good for whiteness.")
    if ti >= 0.7:
        lines.append(
            f"TiO2 is {_pct(ti)}. Titanium gives a cream or yellow cast in oxidation and "
            "grey-blue tones with iron in reduction. Check supplier analyses and pick "
            "kaolins and ball clays with less TiO2."
        )
    elif ti >= 0.3:
        lines.append(
            f"TiO2 is {_pct(ti)}; a lower-titanium kaolin or ball clay can reduce a slight "
            "cream cast."
        )
    else:
        lines.append(f"TiO2 is low ({_pct(ti)}), which helps whiteness.")
    colorants = _other_colorants(position)
    if colorants:
        lines.append("Other colouring oxides present: " + ", ".join(colorants) + ".")
    lines.append(
        "Fire in oxidation with a clean kiln. Reduction turns trace iron grey or blue. "
        "Keep the body well vitrified but do not overfire, because overfiring can grey "
        "or darken the fired colour. Lowering iron and titanium matters more for colour "
        "than shifting the silica/alumina ratio. Test small tiles beside your current mix."
    )
    return " ".join(lines)


def analyze_clay_body(position: FabbriFioriPosition) -> ClayBodyAdvice:
    """Build the analysis and suggestion text for a placed clay body."""
    advice = ClayBodyAdvice()
    if not position.in_triangle:
        return advice
    texts = {
        "vitrification": _vitrification_text(position),
        "fired_colour": _fired_colour_text(position),
        "structural_stability": _stability_text(position),
        "strength": _strength_text(position),
        "firing_window": _firing_window_text(position),
        "atmosphere": _atmosphere_text(position),
    }
    advice.sections = [
        AdviceSection(key=key, title=title, text=texts[key])
        for key, title in ANALYSIS_SECTION_TITLES
    ]
    advice.cone6_advice = _cone6_advice(position)
    advice.cone10_advice = _cone10_advice(position)
    advice.whiteness_advice = _whiteness_advice(position)
    return advice


def _recipe_pairs(conn, recipe_id: int):
    """Return (recipe, [(Material, amount), ...]) for a saved recipe."""
    from core.models import get_material, get_recipe  # local: avoid import cycles at module load

    recipe = get_recipe(conn, recipe_id)
    if recipe is None:
        return None, []
    items = []
    for item in recipe.items:
        material = get_material(conn, item.material_id)
        if material is not None and item.amount > 0:
            items.append((material, item.amount))
    return recipe, items


def _recipe_umf(conn, recipe_id: int):
    """Return (recipe, UMFResult) for a saved recipe, or (None, None)."""
    recipe, items = _recipe_pairs(conn, recipe_id)
    if recipe is None:
        return None, None
    return recipe, compute_umf(items)


def _fit_suggestions(
    position: FabbriFioriPosition,
    risk_zone: str,
    direction: Optional[str],
) -> list[str]:
    if risk_zone == "low":
        return [
            "No large COE change is needed. To tune a small gap, raise the body COE with "
            "1-2% nepheline syenite or feldspar, or lower it with 1-2% silica and less "
            "feldspar. Fire a test tile."
        ]
    if direction == "crazing":
        suggestions = [
            "To raise the estimated COE of the clay body, add flux and take the same amount "
            "out of kaolin or silica. For example, add 1-3% nepheline syenite or feldspar "
            "(Na2O/K2O) or 1-2% whiting (CaO). You can also lower the glaze COE by adding "
            "silica to the glaze."
        ]
        if position.other_pct >= 20.0:
            suggestions.append(
                "This body is already flux-rich, so a glaze change may be safer. More flux "
                "can make the body warp or bloat."
            )
        suggestions.append(
            "Watch test bars for warping, and fire a glazed tile on each new body mix."
        )
        return suggestions
    if direction == "shivering":
        suggestions = [
            "To lower the estimated COE of the clay body, cut alkali flux and raise silica. "
            "For example, cut nepheline syenite or feldspar by 1-3% and add silica to replace "
            "it. You can also raise the glaze COE by adding feldspar to the glaze."
        ]
        if position.other_pct < 9.0:
            suggestions.append(
                "This body is already low in flux, so a glaze change may be safer. Less "
                "flux can leave the body porous."
            )
        suggestions.append(
            "Keep enough flux for vitrification, and fire a glazed tile on each new body mix."
        )
        return suggestions
    return [
        "Fire a glazed test tile, then adjust the glaze or body in small steps."
    ]


def _trial_material(conn, *names: str):
    """Return the first named saved material with oxide analysis."""
    from core.models import get_material_by_name

    for name in names:
        material = get_material_by_name(conn, name)
        if material is not None and material.oxide_analysis:
            return material
    return None


def _trial_add(
    target: str, side_name: str, material, amount_pct: float
) -> Optional[FitTrialSuggestion]:
    if material is None or not material.oxide_analysis:
        return None
    return FitTrialSuggestion(
        label=f"Try in preview: add {amount_pct:.1f}% {material.name} to the {side_name}",
        target=target,
        material_id=material.id,
        amount_pct=amount_pct,
    )


def _trial_swap(
    target: str,
    side_name: str,
    pairs: list[tuple[object, float]],
    source,
    new_material,
    amount_pct: float,
) -> Optional[FitTrialSuggestion]:
    """Build an equal-weight swap trial when the source is in the recipe."""
    if source is None or new_material is None or source.id == new_material.id:
        return None
    if not new_material.oxide_analysis:
        return None
    total = sum(amount for _material, amount in pairs)
    source_amount = next((amount for m, amount in pairs if m.id == source.id), 0.0)
    if total <= 0 or source_amount <= 0:
        return None
    share = source_amount / total * 100.0
    amount = min(amount_pct, int(share * 10.0 + 1e-9) / 10.0)
    if amount < 0.1:
        return None
    return FitTrialSuggestion(
        label=(
            f"Try in preview: swap {amount:.1f}% {source.name} for "
            f"{new_material.name} in the {side_name}"
        ),
        target=target,
        material_id=new_material.id,
        amount_pct=amount,
        replace_material_id=source.id,
    )


def _fit_trials(
    conn,
    body_recipe_id: int,
    glaze_id: int,
    position: FabbriFioriPosition,
    risk_zone: str,
    direction: Optional[str],
    diff: Optional[float],
) -> list[FitTrialSuggestion]:
    """Build a safe, ready-to-preview trial from the first fit suggestion."""
    if risk_zone not in ("low", "moderate", "high"):
        return []
    _, body_pairs = _recipe_pairs(conn, body_recipe_id)
    if not body_pairs:
        return []
    flux = _trial_material(conn, "Nepheline Syenite", "Custer Feldspar")
    silica = _trial_material(conn, "Silica")
    body_silica = next(
        (
            material
            for material, _amount in body_pairs
            if material.category == "silica"
        ),
        None,
    )
    body_kaolin = next(
        (
            material
            for material, _amount in body_pairs
            if material.category == "clay" and "kaolin" in material.name.lower()
        ),
        None,
    )
    body_flux = next(
        (
            material
            for material, _amount in body_pairs
            if material.category == "feldspar"
            or material.name in ("Nepheline Syenite", "Custer Feldspar")
        ),
        None,
    )

    if risk_zone == "low":
        if not diff:
            return []
        if diff > 0:
            source, new_material = body_silica or body_kaolin, flux
        else:
            source, new_material = body_flux, silica
        trial = _trial_swap(
            TRIAL_TARGET_BODY,
            "clay body",
            body_pairs,
            source,
            new_material,
            1.0,
        )
        if trial is None:
            trial = _trial_add(TRIAL_TARGET_BODY, "clay body", new_material, 1.0)
        return [trial] if trial else []

    if direction == "crazing":
        if position.other_pct < 20.0 and flux is not None:
            trial = _trial_swap(
                TRIAL_TARGET_BODY,
                "clay body",
                body_pairs,
                body_silica or body_kaolin,
                flux,
                2.0,
            )
            if trial is not None:
                return [trial]
        trial = _trial_add(TRIAL_TARGET_GLAZE, "glaze", silica, 2.0)
        return [trial] if trial else []

    if direction == "shivering":
        if position.other_pct >= 9.0:
            trial = _trial_swap(
                TRIAL_TARGET_BODY,
                "clay body",
                body_pairs,
                body_flux,
                silica,
                2.0,
            )
            if trial is not None:
                return [trial]
        trial = _trial_add(TRIAL_TARGET_GLAZE, "glaze", flux, 2.0)
        return [trial] if trial else []

    return []


def glaze_fit_advice(
    conn,
    body_recipe_id: int,
    body_coe: Optional[float],
    glaze_id: int,
    position: Optional[FabbriFioriPosition] = None,
) -> GlazeFitAdvice:
    """Compare a selected glaze with a clay body and suggest fit changes.

    `body_coe` is the user-entered COE (supplier sheet or dilatometer
    value). When it is None, the estimate from the body recipe's oxide
    analysis is used and the result says so.
    """
    from core.models import get_recipe

    glaze_recipe = get_recipe(conn, glaze_id)
    if glaze_recipe is None:
        return GlazeFitAdvice(summary="The selected glaze was not found.")
    result = GlazeFitAdvice()

    _, glaze_umf = _recipe_umf(conn, glaze_id)
    if glaze_umf is None or not glaze_umf.fired_oxide_wt_pct:
        result.summary = (
            f"{glaze_recipe.name} has no usable oxide analysis, so it cannot be compared."
        )
        return result
    result.glaze_coe = estimate_coe(glaze_umf).coe_x10_7_per_c

    if position is None:
        position = fabbri_fiori_for_recipe(conn, body_recipe_id)

    if body_coe is None:
        _, body_umf = _recipe_umf(conn, body_recipe_id)
        if body_umf is None or not body_umf.fired_oxide_wt_pct:
            result.summary = (
                "This clay body has no COE and its linked recipe has no usable oxide "
                "analysis, so fit cannot be estimated."
            )
            return result
        body_coe = estimate_coe(body_umf).coe_x10_7_per_c
        result.body_coe_estimated = True

    result.body_coe = body_coe
    compat = check_glaze_body_compatibility(result.glaze_coe, body_coe)
    result.diff = compat.diff
    result.risk_zone = compat.risk_zone
    result.direction = compat.direction
    diff = compat.diff if compat.diff is not None else 0.0
    source = (
        "estimated from the linked recipe"
        if result.body_coe_estimated
        else "the value entered for the clay body"
    )
    if compat.risk_zone == "low":
        verdict = "The estimated COE gap is small, so the risk is low."
    elif compat.direction == "crazing":
        verdict = (
            f"The glaze is estimated to expand more than the body. "
            f"The risk of crazing is {compat.risk_zone}."
        )
    else:
        verdict = (
            f"The glaze is estimated to expand less than the body. "
            f"The risk of shivering is {compat.risk_zone}."
        )
    result.summary = (
        f"{glaze_recipe.name}: glaze COE about {result.glaze_coe:.1f}, body COE about "
        f"{body_coe:.1f} ({source}). Glaze minus body: {diff:+.1f} x10⁻⁷/°C. {verdict}"
    )
    result.suggestions = _fit_suggestions(position, compat.risk_zone, compat.direction)
    result.trials = _fit_trials(
        conn,
        body_recipe_id,
        glaze_id,
        position,
        compat.risk_zone,
        compat.direction,
        compat.diff,
    )
    if result.body_coe_estimated:
        result.caveat = (
            "Both COE numbers are estimates from oxide analysis, not dilatometer readings. "
            "The estimate counts iron oxide as zero expansion, so it is less reliable for "
            "iron-rich bodies. Confirm glaze fit with a fired test tile."
        )
    else:
        result.caveat = (
            "The body COE is your entered value. The glaze COE is an estimate from oxide "
            "analysis. Confirm glaze fit with a fired test tile."
        )
    return result


TRIAL_TARGET_BODY = "body"
TRIAL_TARGET_GLAZE = "glaze"
TRIAL_SWAP = "swap"

FIT_PREVIEW_CAVEAT = (
    "Preview only: the recipe is not changed. COE values are estimates from oxide "
    "analysis unless marked as entered. Confirm fit with a fired test tile."
)


@dataclass
class FitPreview:
    """Before-and-after result for a trial material change in one recipe."""

    ok: bool = False
    glaze_before: Optional[float] = None
    glaze_after: Optional[float] = None
    body_before: Optional[float] = None
    body_after: Optional[float] = None
    diff_before: Optional[float] = None
    diff_after: Optional[float] = None
    risk_before: str = "unknown"
    risk_after: str = "unknown"
    summary: str = ""
    caveat: str = ""


def fit_risk_label(risk_zone: str, direction: Optional[str]) -> str:
    """Short readable fit risk, for example 'high crazing risk'."""
    if risk_zone == "low":
        return "low risk"
    if risk_zone in ("moderate", "high") and direction:
        return f"{risk_zone} {direction} risk"
    return "unknown risk"


def _fabbri_field_text(position: FabbriFioriPosition) -> str:
    """Readable Fabbri & Fiori field for one body position."""
    if not position.in_triangle:
        return "outside the diagram"
    return ", ".join(position.regions) or "outside the named fields"


def _body_shift_lines(
    before: FabbriFioriPosition, after: FabbriFioriPosition
) -> list[str]:
    """Before-and-after oxide shares, field, and firing range for a body trial."""
    return [
        "Body analysis: "
        f"SiO2 {before.sio2_pct:.1f}% -> {after.sio2_pct:.1f}% "
        f"({after.sio2_pct - before.sio2_pct:+.1f}), "
        f"Al2O3 {before.al2o3_pct:.1f}% -> {after.al2o3_pct:.1f}% "
        f"({after.al2o3_pct - before.al2o3_pct:+.1f}), "
        f"other oxides {before.other_pct:.1f}% -> {after.other_pct:.1f}% "
        f"({after.other_pct - before.other_pct:+.1f})",
        f"Fabbri & Fiori field: {_fabbri_field_text(before)} -> "
        f"{_fabbri_field_text(after)}",
        f"Estimated firing range: {estimated_cone_range(before)} -> "
        f"{estimated_cone_range(after)}",
    ]


def _apply_trial_change(
    pairs: list[tuple[object, float]], material, signed_amount_pct: float
) -> tuple[Optional[list[tuple[object, float]]], str]:
    """Return the trial recipe rows, or an error message if the change is invalid."""
    total = sum(amount for _material, amount in pairs)
    if total <= 0:
        return None, "the recipe has no materials to change."
    delta = total * abs(signed_amount_pct) / 100.0
    trial = [(m, amount) for m, amount in pairs]
    index = next((i for i, (m, _amount) in enumerate(trial) if m.id == material.id), None)

    if signed_amount_pct > 0:
        if index is None:
            trial.append((material, delta))
        else:
            existing_material, existing_amount = trial[index]
            trial[index] = (existing_material, existing_amount + delta)
        return trial, ""

    if index is None:
        return None, f"{material.name} is not in this recipe, so it cannot be removed."
    existing_material, existing_amount = trial[index]
    if delta > existing_amount + 1e-9:
        share = existing_amount / total * 100.0
        return (
            None,
            f"cannot remove {abs(signed_amount_pct):.1f}% {material.name}: "
            f"only {share:.1f}% of the recipe is {material.name}.",
        )
    remaining = existing_amount - delta
    if remaining <= 1e-9:
        trial.pop(index)
    else:
        trial[index] = (existing_material, remaining)
    if not trial:
        return None, "the trial would leave the recipe empty."
    return trial, ""


def _apply_trial_swap(
    pairs: list[tuple[object, float]], material, replace_material_id: int, amount_pct: float
) -> tuple[Optional[list[tuple[object, float]]], str]:
    """Swap equal weight from one recipe material to another, or return an error."""
    total = sum(amount for _material, amount in pairs)
    if total <= 0:
        return None, "the recipe has no materials to change."
    if replace_material_id == material.id:
        return None, "choose a different material to swap in."
    delta = total * amount_pct / 100.0
    trial = [(m, amount) for m, amount in pairs]
    source_index = next(
        (i for i, (m, _amount) in enumerate(trial) if m.id == replace_material_id), None
    )
    if source_index is None:
        return None, "the material to replace is not in this recipe."
    source_material, source_amount = trial[source_index]
    if delta > source_amount + 1e-9:
        share = source_amount / total * 100.0
        return (
            None,
            f"cannot replace {amount_pct:.1f}% {source_material.name}: "
            f"only {share:.1f}% of the recipe is {source_material.name}.",
        )
    remaining = source_amount - delta
    if remaining <= 1e-9:
        trial.pop(source_index)
    else:
        trial[source_index] = (source_material, remaining)
    target_index = next((i for i, (m, _amount) in enumerate(trial) if m.id == material.id), None)
    if target_index is None:
        trial.append((material, delta))
    else:
        target_material, target_amount = trial[target_index]
        trial[target_index] = (target_material, target_amount + delta)
    return trial, ""


def preview_fit_change(
    conn,
    body_recipe_id: int,
    body_coe: Optional[float],
    glaze_id: int,
    target: str,
    material_id: int,
    amount_pct: float,
    *,
    replace_material_id: Optional[int] = None,
) -> FitPreview:
    """Recalculate estimated COE and fit risk for a trial recipe change.

    `amount_pct` is a signed share of the recipe total: positive adds the
    material, negative removes it. When `replace_material_id` is given, the
    amount is swapped in for that material at equal weight, so the recipe
    total stays the same. The saved recipes are never modified.
    """
    from core.models import get_material

    if target not in (TRIAL_TARGET_BODY, TRIAL_TARGET_GLAZE):
        raise ValueError(f"Unknown trial target: {target!r}")
    if not math.isfinite(amount_pct):
        raise ValueError("Trial amount must be a finite number.")
    if amount_pct == 0:
        raise ValueError("Trial amount must not be zero.")
    if replace_material_id is not None and amount_pct < 0:
        raise ValueError("Swap amount must be greater than zero.")

    material = get_material(conn, material_id)
    if material is None:
        return FitPreview(summary="The trial material was not found.")
    if not material.oxide_analysis:
        return FitPreview(
            summary=f"{material.name} has no oxide analysis on file, so the trial cannot be estimated."
        )

    body_recipe, body_pairs = _recipe_pairs(conn, body_recipe_id)
    if body_recipe is None:
        return FitPreview(summary="The clay body has no linked recipe for a trial change.")
    glaze_recipe, glaze_pairs = _recipe_pairs(conn, glaze_id)
    if glaze_recipe is None:
        return FitPreview(summary="The selected glaze was not found.")

    is_body = target == TRIAL_TARGET_BODY
    side_recipe, side_pairs = (body_recipe, body_pairs) if is_body else (glaze_recipe, glaze_pairs)
    if replace_material_id is None:
        trial_pairs, change_error = _apply_trial_change(side_pairs, material, amount_pct)
    else:
        trial_pairs, change_error = _apply_trial_swap(
            side_pairs, material, replace_material_id, amount_pct
        )
    if change_error:
        return FitPreview(summary=f"Cannot preview this change: {change_error}")

    glaze_umf = compute_umf(glaze_pairs)
    if not glaze_umf.fired_oxide_wt_pct:
        return FitPreview(
            summary=(
                f"{glaze_recipe.name} has no usable oxide analysis, so the trial "
                "cannot be compared."
            )
        )
    base_glaze = estimate_coe(glaze_umf).coe_x10_7_per_c

    base_body = body_coe
    if is_body or body_coe is None:
        body_umf = compute_umf(body_pairs)
        if not body_umf.fired_oxide_wt_pct:
            if is_body:
                message = (
                    "The clay body recipe has no usable oxide analysis, so the trial "
                    "cannot be estimated."
                )
            else:
                message = (
                    "This clay body has no COE and its linked recipe has no usable "
                    "oxide analysis, so the trial fit cannot be estimated."
                )
            return FitPreview(summary=message)
        base_body = estimate_coe(body_umf).coe_x10_7_per_c

    trial_umf = compute_umf(trial_pairs)
    if not trial_umf.fired_oxide_wt_pct:
        return FitPreview(
            summary=(
                "Cannot preview this change: the recipe has no usable oxide "
                "analysis after the trial."
            )
        )
    trial_coe = estimate_coe(trial_umf).coe_x10_7_per_c

    note = ""
    if is_body:
        glaze_before = glaze_after = base_glaze
        body_before, body_after = base_body, trial_coe
        body_source = "estimated"
        if body_coe is not None:
            note = (
                f"This clay body has an entered COE of {body_coe:.1f}. The fit above uses "
                "that value. This preview estimates the body COE from the recipe before "
                "and after the trial."
            )
    else:
        glaze_before, glaze_after = base_glaze, trial_coe
        body_before = body_after = base_body
        body_source = "estimated" if body_coe is None else "entered"

    before = check_glaze_body_compatibility(glaze_before, body_before)
    after = check_glaze_body_compatibility(glaze_after, body_after)
    side = "clay body" if is_body else "glaze"
    if replace_material_id is not None:
        source_name = next(
            (m.name for m, _amount in side_pairs if m.id == replace_material_id), "material"
        )
        trial_line = (
            f"Trial: swap {amount_pct:.1f}% {source_name} for {material.name} in the "
            f"{side} recipe ({side_recipe.name}). The recipe total stays the same."
        )
    else:
        action = "add" if amount_pct > 0 else "remove"
        preposition = "to" if amount_pct > 0 else "from"
        trial_line = (
            f"Trial: {action} {abs(amount_pct):.1f}% {material.name} {preposition} the "
            f"{side} recipe ({side_recipe.name})."
        )
    lines = [
        trial_line,
        f"Glaze COE (estimated): {glaze_before:.1f} -> {glaze_after:.1f} "
        f"({glaze_after - glaze_before:+.1f})",
        f"Body COE ({body_source}): {body_before:.1f} -> {body_after:.1f} "
        f"({body_after - body_before:+.1f})",
        f"Glaze minus body: {before.diff:+.1f} -> {after.diff:+.1f}",
        f"Fit risk: {fit_risk_label(before.risk_zone, before.direction)} -> "
        f"{fit_risk_label(after.risk_zone, after.direction)}",
    ]
    if is_body:
        lines.extend(
            _body_shift_lines(
                fabbri_fiori_position(body_umf), fabbri_fiori_position(trial_umf)
            )
        )
    if note:
        lines.append(note)
    return FitPreview(
        ok=True,
        glaze_before=glaze_before,
        glaze_after=glaze_after,
        body_before=body_before,
        body_after=body_after,
        diff_before=before.diff,
        diff_after=after.diff,
        risk_before=before.risk_zone,
        risk_after=after.risk_zone,
        summary="\n".join(lines),
        caveat=FIT_PREVIEW_CAVEAT,
    )
