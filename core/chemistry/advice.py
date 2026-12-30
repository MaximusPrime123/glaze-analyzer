"""
Turn a firing test's recorded outcomes into ranked, concrete next steps.

The engine can already say what a glaze *is* (UMF, COE, Stull zone) and
whether its estimated COE sits far from a clay body's. What it could not
do is close the loop: a tile came back crazed, so what should change?
This module is that bridge, and it is deliberately plain, UI-free and
sceptical:

- Advice is keyed off the defect strings the firing test actually
  records (see ui/firing_test_dialog.py's preset list -- "Crazing",
  "Crawling", "Pinholing", "Running", plus free text prefixed "Other:"),
  and off core.chemistry.compatibility.CompatibilityResult when a body
  with a known COE was selected.
- Every suggestion names the *direction* to move the formulation and
  why, not a precise number. The COE figure is an additive-model
  estimate (see coe.py), so a suggestion is a hypothesis to test on a
  tile, never a guaranteed fix. That caveat is in the notes on every
  result.
- Contradictory records (crazing *and* shivering, which are opposite
  failures) are reported as a data-entry problem rather than turned
  into confident advice -- the alternative would be recommending two
  opposite formulation changes at once.

Suggestions come out sorted high -> medium -> info so a caller can show
them in order without knowing the ranking.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.chemistry.coe import COEResult
from core.chemistry.compatibility import CompatibilityResult

SEVERITIES = ("high", "medium", "info")
_SEVERITY_RANK = {"high": 0, "medium": 1, "info": 2}


@dataclass(frozen=True)
class Suggestion:
    title: str
    detail: str
    severity: str  # one of SEVERITIES


@dataclass
class FiringAdvice:
    suggestions: list[Suggestion] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _matched(lowered: list[str], *keys: str) -> bool:
    return any(key in text for text in lowered for key in keys)


def firing_advice(
    defects: list[str],
    compatibility: Optional[CompatibilityResult],
    coe: Optional[COEResult] = None,
) -> FiringAdvice:
    """Advice for one firing test.

    `compatibility` is the glaze/body COE comparison for the body this
    test was fired on, or None when no body (or no body COE) is known.
    `coe` is optional and only used to sharpen wording -- never required.
    """
    advice = FiringAdvice()

    texts = [d.strip() for d in (defects or []) if d and d.strip()]
    lowered = [text.lower() for text in texts]

    crazing = _matched(lowered, "craz")
    shivering = _matched(lowered, "shiver", "dunt")
    pinholing = _matched(lowered, "pinhol", "pitting")
    crawling = _matched(lowered, "crawl", "bead")
    custom = [text for text in texts if text.lower().startswith("other:")]

    diff = compatibility.diff if compatibility is not None else None
    body_known = compatibility is not None and compatibility.body_coe is not None
    mismatch = compatibility is not None and compatibility.direction is not None

    # Match the two high-content warnings by their opening words. The
    # low-confidence warning also names B2O3, Li2O and SrO whenever they are
    # present at all, so a plain substring test would call a trace of boron
    # "high boron".
    high_boron_or_lithium = False
    if coe is not None:
        high_boron_or_lithium = any(
            warning.startswith("UMF B2O3 is ") or warning.startswith("UMF Li2O is ")
            for warning in coe.warnings
        )

    # -- crazing / shivering: opposite failures, same pair of numbers ------
    if crazing and shivering:
        advice.suggestions.append(
            Suggestion(
                title="Crazing and shivering are both recorded",
                detail=(
                    "Those are opposite failures -- crazing means the glaze "
                    "contracted more than the body, shivering means it "
                    "contracted less. One of the two is almost certainly a "
                    "mis-click or a note about a different tile. Re-check the "
                    "tile and correct the record before changing the recipe: "
                    "the COE estimate cannot be validated against "
                    "contradictory symptoms."
                ),
                severity="medium",
            )
        )
    else:
        if crazing:
            if diff is not None and diff > 0:
                advice.suggestions.append(
                    Suggestion(
                        title="Lower the glaze's expansion to stop the crazing",
                        detail=(
                            f"Recorded crazing with the estimated COE about "
                            f"{diff:.0f} x10⁻⁷/°C above the body's is the "
                            "textbook tension failure: the glaze contracts "
                            "more than the body on cooling and cracks. Move "
                            "the formulation toward lower expansion -- raise "
                            "silica relative to the fluxes (more flint, "
                            "proportionally less feldspar), and trim the "
                            "high-expansion fluxes (B2O3, Na2O, K2O) first. "
                            "Change one variable at a time and refire a tile; "
                            "the COE figure is an estimate, the fired tile is "
                            "the test."
                        ),
                        severity="high",
                    )
                )
            elif body_known and diff is not None and diff < 0:
                detail_extra = (
                    " If the recipe is high in boron or lithium, those oxides "
                    "are known to craze even when the calculated COE looks "
                    "safe."
                    if high_boron_or_lithium
                    else ""
                )
                advice.suggestions.append(
                    Suggestion(
                        title="Crazing despite an estimated COE below the body's",
                        detail=(
                            f"The estimate puts this glaze about "
                            f"{abs(diff):.0f} x10⁻⁷/°C *below* the body, "
                            "which should favour shivering rather than "
                            "crazing -- so treat the estimate as the suspect "
                            "part. Check application first (a thick coat "
                            "crazes on its own), then re-check the body's COE "
                            "figure. If both are right, the additive COE model "
                            "is missing something here." + detail_extra
                        ),
                        severity="medium",
                    )
                )
            elif body_known and diff is not None:
                detail_extra = (
                    " High boron or lithium is one reason the estimate can "
                    "look safe while the fired tile still crazes."
                    if high_boron_or_lithium
                    else ""
                )
                advice.suggestions.append(
                    Suggestion(
                        title="Crazing at an estimated COE match",
                        detail=(
                            "The estimate puts this glaze at about the same "
                            "COE as the body, so the fit estimate does not "
                            "explain the crazing by itself. Check application "
                            "first (a heavy coat can craze on its own), then "
                            "re-check the body's COE figure. If both are right, "
                            "the additive COE model is missing something here."
                            + detail_extra
                        ),
                        severity="medium",
                    )
                )
            else:
                advice.suggestions.append(
                    Suggestion(
                        title="Record the clay body to interpret this crazing",
                        detail=(
                            "Crazing is a glaze/body mismatch, so it cannot be "
                            "read without the body: pick the body (with its "
                            "COE) on the firing test and the estimated "
                            "difference will say which way to move. Until "
                            "then, the usual non-formulation causes are worth "
                            "ruling out -- a heavy application, or very high "
                            "boron/lithium, both craze with a 'safe' COE."
                        ),
                        severity="medium",
                    )
                )

        if shivering:
            if diff is not None and diff < 0:
                advice.suggestions.append(
                    Suggestion(
                        title="Raise the glaze's expansion to stop the shivering",
                        detail=(
                            f"Shivering with the estimated COE about "
                            f"{abs(diff):.0f} x10⁻⁷/°C below the body's means "
                            "the body contracts more than the glaze, putting "
                            "the glaze under compression until it flakes off "
                            "at edges and rims -- a safety issue on functional "
                            "ware, not a cosmetic one. Move the other way from "
                            "crazing: increase the fluxes (boron and the "
                            "alkalis) relative to silica, or add a "
                            "higher-expansion flux. Refire a tile and check "
                            "rims over the following days."
                        ),
                        severity="high",
                    )
                )
            else:
                advice.suggestions.append(
                    Suggestion(
                        title="Shivering recorded without an estimated compression mismatch",
                        detail=(
                            "The recorded symptom is compression failure "
                            "(glaze flaking at rims), but the COE comparison "
                            "does not show the glaze below the body -- either "
                            "no body COE is on file or the estimate disagrees "
                            "with the tile. A very thick application and "
                            "sharp rims make shivering worse at the same COE, "
                            "so check those first, then the body's COE figure."
                        ),
                        severity="medium",
                    )
                )

    # -- a mismatch with no matching defect is still worth surfacing ------
    if not (crazing or shivering) and mismatch:
        advice.suggestions.append(
            Suggestion(
                title="The estimated COE still points at a fit risk",
                detail=(
                    "No crazing or shivering was recorded, but the estimate "
                    f"puts the glaze about {abs(diff or 0.0):.0f} "
                    "x10⁻⁷/°C "
                    + ("above" if (diff or 0.0) > 0 else "below")
                    + " the body's COE, i.e. toward "
                    + ("crazing" if (diff or 0.0) > 0 else "shivering")
                    + ". Keep the tile and watch it over the next days (crazing "
                    "often shows up late), and note that a thin application "
                    "can hide a mismatch. The estimate is the reason to keep "
                    "an eye on it, not proof of a problem."
                ),
                severity="medium",
            )
        )

    # -- application/firing problems that are not COE mismatches ----------
    if pinholing:
        advice.suggestions.append(
            Suggestion(
                title="Pinholing: slow the firing down and apply thinner",
                detail=(
                    "Pinholes are gas escaping through a glaze that sealed "
                    "too early. A slower bisque (or a longer bisque hold) "
                    "burns off organics and carbonates sooner; a drop-and-hold "
                    "at the top of the glaze fire lets bubbles surface and "
                    "heal. On the application side, a thinner coat and a slip "
                    "specific gravity around 1.40-1.45 for dipping both help "
                    "-- thick slip traps air and skins over."
                ),
                severity="medium",
            )
        )

    if crawling:
        advice.suggestions.append(
            Suggestion(
                title="Crawling: thinner application on a cleaner bisque",
                detail=(
                    "Crawling is the glaze pulling away from the body, which "
                    "is a surface-tension problem. Apply thinner, dust and "
                    "degrease the bisque before glazing, and look at "
                    "high-surface-tension additions (clay/bentonite, CMC) -- "
                    "reduce them if they are only there for suspension. "
                    "Crawling can also follow a fit problem (tension or "
                    "compression at the edges), so keep the COE comparison in "
                    "view."
                ),
                severity="medium",
            )
        )

    # -- free-text defects: carry them through rather than guessing -------
    for text in custom:
        label = text.split(":", 1)[1].strip() if ":" in text else text
        advice.suggestions.append(
            Suggestion(
                title=f"Recorded: {label}",
                detail=(
                    "This is a custom defect note, so there is no automatic "
                    "reading for it -- it is carried through so it stays "
                    "visible next to the standard advice. If it recurs, "
                    "compare it against the standard symptoms (crazing, "
                    "shivering, pinholing, crawling) to pick a direction."
                ),
                severity="info",
            )
        )

    # -- nothing recorded: say something useful either way ----------------
    # (a recorded mismatch already produced its own suggestion above)
    if not texts and not mismatch:
        if body_known:
            advice.suggestions.append(
                Suggestion(
                    title="No defects recorded and the estimates agree",
                    detail=(
                        "This firing came back clean and the estimated glaze "
                        "COE is within the tolerance band of the body's, so "
                        "there is nothing to change on the chemistry side. "
                        "Keep the tile and look at it again in a few days -- "
                        "crazing sometimes appears late -- and record the next "
                        "firing so the history stays useful."
                    ),
                    severity="info",
                )
            )
        else:
            advice.suggestions.append(
                Suggestion(
                    title="No defects recorded, but no body to judge fit against",
                    detail=(
                        "A clean tile is good news, but crazing and shivering "
                        "are judged against the clay body. Record the body (and "
                        "its COE) on this firing test to get a fit check, and "
                        "keep looking at the tile for late crazing."
                    ),
                    severity="info",
                )
            )
    elif texts and not (crazing or shivering or pinholing or crawling or custom):
        advice.suggestions.append(
            Suggestion(
                title="Recorded defects that need a human eye",
                detail=(
                    "None of the recorded defects match the standard symptoms "
                    "(crazing, shivering, pinholing, crawling), so no "
                    "direction is suggested automatically: "
                    + "; ".join(texts)
                    + "."
                ),
                severity="info",
            )
        )

    # -- caveats, always ------------------------------------------------
    advice.notes.append(
        "These are starting points to test on tiles, not guarantees -- the "
        "COE figure is an estimate from an additive oxide model, and the "
        "fired result is what counts."
    )
    if compatibility is None:
        advice.notes.append(
            "No glaze/body COE comparison was available for this firing: "
            "record a clay body with a known COE to get fit advice."
        )
    else:
        advice.notes.extend(compatibility.warnings)
    if coe is not None and high_boron_or_lithium:
        advice.notes.append(
            "This recipe's COE estimate carries high-boron or high-lithium "
            "caveats (see the Chemistry tab) -- treat its number as looser "
            "than usual."
        )

    advice.suggestions.sort(key=lambda s: _SEVERITY_RANK.get(s.severity, len(SEVERITIES)))
    return advice
