"""
A short, cited playbook for the defects the firing log records.

Why this exists: the firing test has always had checkboxes for Crazing,
Crawling, Pinholing and Running, and the app knows which controls bear on each
(schedule, glaze/body COE, application, chemistry) -- but it stopped at
recording the symptom. This is the missing "so what do I try?" step.

Deliberately modest. It is a checklist of the causes that most often explain
each symptom, in rough order of frequency, each with one concrete check the
potter can run. It is NOT a diagnosis: defects routinely have more than one
contributor, and the same symptom can come from opposite directions (crazing
from a high-expansion glaze *and* from rapid cooling). Change one variable per
firing and record it, so the next result means something.

Sources are named, not footnoted: the fit and firing guidance follows
Hesselberth & Roy, "Mastering Cone 6 Glazes", and the Digitalfire glossary
entries for each defect, both of which the app's chemistry modules already
reference.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

# Controls a guide entry can point at. The UI maps these to actions; keeping
# them as keys (not labels) means core stays free of UI wording decisions.
CONTROL_LABELS: dict[str, str] = {
    "schedule": "Kiln schedule",
    "coe": "Glaze/body COE comparison",
    "body": "Clay body",
    "application": "Application (thickness, coats, SG)",
    "chemistry": "Recipe chemistry",
}

CAVEAT = (
    "A checklist of common causes, not a diagnosis. Most defects have more "
    "than one contributor, and the same symptom can come from opposite "
    "directions (a high-expansion glaze, or rapid cooling, or both). Change "
    "one thing per firing and record it, so the next result tells you "
    "something."
)


@dataclass(frozen=True)
class DefectGuide:
    defect: str
    summary: str
    causes: tuple[str, ...]  # most common first
    check: str  # one concrete thing to try/measure
    controls: tuple[str, ...]  # keys from CONTROL_LABELS
    sources: tuple[str, ...]


_GUIDES: tuple[DefectGuide, ...] = (
    DefectGuide(
        defect="Crazing",
        summary=(
            "A network of fine cracks in the glaze, often appearing hours or "
            "days after firing. The glaze is under tension because it shrank "
            "more than the body did on cooling."
        ),
        causes=(
            "The glaze's thermal expansion is higher than the clay body's (a fit mismatch) -- the usual answer.",
            "Glaze applied too thickly; thicker layers carry more tension.",
            "Underfired body or glaze, or fast cooling, adding stress the fit can't absorb.",
            "A boron- or soda-heavy glaze whose real expansion curve is steeper than the linear estimate suggests.",
        ),
        check=(
            "Let a glazed tile cool completely, then draw a straight edge "
            "across it or wipe ink over the surface to make cracks visible; "
            "re-check the same tile a day later. Compare the glaze's estimated "
            "COE with the body's in the chemistry panel."
        ),
        controls=("coe", "body", "application", "schedule"),
        sources=(
            'Hesselberth & Roy, "Mastering Cone 6 Glazes" (fit and crazing)',
            'Digitalfire glossary: "Crazing"',
        ),
    ),
    DefectGuide(
        defect="Crawling",
        summary=(
            "The glaze pulls back during firing, leaving bare clay islands "
            "with thickened, rounded edges -- usually a surface or "
            "application problem rather than the recipe."
        ),
        causes=(
            "Bisque dust, oil from handling, or a contaminant on the surface.",
            "Glaze applied too thickly, especially at edges and rims.",
            "A raw glaze with a lot of plastic clay, so the dried layer shrinks and cracks before it melts.",
            "A very fluid melt (low Al2O3) or overfiring letting the glaze bead up.",
        ),
        check=(
            "Look at the edges of a bare patch: a clean, bare circle points to "
            "contamination; a thick rounded bead points to application. Wipe "
            "the bisque with a damp sponge, fire one tile with a thinner coat, "
            "and compare."
        ),
        controls=("application", "chemistry", "schedule"),
        sources=(
            'Digitalfire glossary: "Crawling"',
            'Hesselberth & Roy, "Mastering Cone 6 Glazes" (application)',
        ),
    ),
    DefectGuide(
        defect="Pinholing",
        summary=(
            "Small holes or pits in the fired surface, sometimes with a raised "
            "crater rim, where gas escaped through the glaze after it began to "
            "seal."
        ),
        causes=(
            "Firing too fast near the top, or too little soak, so gas is still escaping as the glaze seals.",
            "Glaze too thick, trapping gas under the surface.",
            "Dust, oil, or an underglaze/engobe layer that is outgassing beneath the glaze.",
            "An overfired, highly fluid glaze, or a body releasing organics or sulfur.",
        ),
        check=(
            "Fire one tile with a 20-30 minute soak at peak and a slower final "
            "climb, and one with a thinner coat. If the soak closes the holes, "
            "it was the schedule rather than the recipe."
        ),
        controls=("schedule", "application"),
        sources=(
            'Digitalfire glossary: "Pinholing"',
            'Hesselberth & Roy, "Mastering Cone 6 Glazes" (firing and soaking)',
        ),
    ),
    DefectGuide(
        defect="Running",
        summary=(
            "The glaze melts fluid enough to run down the piece and pool at the "
            "foot, sometimes sticking to the shelf -- a melt-fluidity problem, "
            "made worse by thickness or extra heat work."
        ),
        causes=(
            "Applied too thickly -- the most common cause by far.",
            "Overfired: more heat work than the recipe was formulated for.",
            "Low Al2O3 or high flux (especially boron or soda) for the firing range.",
            "A long hold or slow climb giving the melt time to flow.",
        ),
        check=(
            "Fire one test tile on a waster with a catch cup under it at the "
            "intended cone and note where the glaze stops. Check the recipe's "
            "Al2O3 and flux levels in the chemistry panel before changing the "
            "recipe at all."
        ),
        controls=("application", "schedule", "chemistry"),
        sources=(
            'Digitalfire glossary: "Running"',
            'Hesselberth & Roy, "Mastering Cone 6 Glazes" (fluxes and Al2O3)',
        ),
    ),
)

GUIDES: dict[str, DefectGuide] = {guide.defect: guide for guide in _GUIDES}
ALL_DEFECTS: tuple[str, ...] = tuple(GUIDES)

# Free-text entries people actually type. Deliberately explicit: a stemmer
# would happily turn "crackle" into a match for the wrong entry, and guessing
# wrong about a defect is worse than saying "no entry for this".
_ALIASES: dict[str, str] = {
    "craze": "Crazing",
    "crazed": "Crazing",
    "crackle": "Crazing",
    "crackled": "Crazing",
    "crawl": "Crawling",
    "crawled": "Crawling",
    "pin hole": "Pinholing",
    "pinhole": "Pinholing",
    "pinholes": "Pinholing",
    "pin holes": "Pinholing",
    "run": "Running",
    "runs": "Running",
    "runner": "Running",
    "runners": "Running",
}


def _normalized(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def guide_for(defect: str) -> Optional[DefectGuide]:
    """The entry for `defect`, matching the checkbox label or a common variant.

    Returns None rather than a generic entry for anything unrecognized: an
    "it's probably thickness" shrug aimed at the wrong defect wastes a firing.
    """
    key = _normalized(defect)
    if not key:
        return None
    for name, guide in GUIDES.items():
        if _normalized(name) == key:
            return guide
    alias = _ALIASES.get(key)
    if alias is not None:
        return GUIDES[alias]
    # A plural of a checkbox label ("pinholings") is a near miss, not a guess:
    # only strip a trailing s and require an exact match after that.
    if key.endswith("s") and key[:-1] in {_normalized(name) for name in GUIDES}:
        for name, guide in GUIDES.items():
            if _normalized(name) == key[:-1]:
                return guide
    return None


def guide_coverage(defects: Iterable[str]) -> tuple[list[str], list[str]]:
    """Split `defects` into (those with an entry, those without), de-duplicated."""
    covered: list[str] = []
    missing: list[str] = []
    seen: set[str] = set()
    for defect in defects:
        label = (defect or "").strip()
        if not label or label.lower() in seen:
            continue
        seen.add(label.lower())
        if guide_for(label) is not None:
            covered.append(label)
        else:
            missing.append(label)
    return covered, missing
