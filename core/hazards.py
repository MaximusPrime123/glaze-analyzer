"""
Hazard flags for the materials in a glaze.

Four materials carry a warning every potter should see while weighing: silica
(the dust damages lungs), lead, barium and cobalt. This module names them by
material name, with the words a supplier or a potter actually writes on a
bucket ("Quartz", "Flint", "Litharge", "Cobalt Carbonate").

This is a prompt, not a safety data sheet: names are matched, not chemistry or
SDS text, and a material missing from the list below is not thereby safe. Each
flag carries one short care line, shown beside the weigh-out and printed on
the bench sheet.

Pure: no Qt, no database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

SILICA = "silica"
LEAD = "lead"
BARIUM = "barium"
COBALT = "cobalt"


@dataclass(frozen=True)
class Hazard:
    code: str
    label: str
    care: str
    words: tuple[str, ...]  # whole words in a material name that mean this hazard


# Checked in this order, and each name only once per hazard, so a name with
# two of a hazard's words (a lead frit) still returns one lead flag.
HAZARDS: tuple[Hazard, ...] = (
    Hazard(
        SILICA,
        "Silica",
        "Silica dust damages the lungs. Wear a respirator and do not sweep it dry.",
        ("silica", "quartz", "flint", "cristobalite", "tridymite"),
    ),
    Hazard(
        LEAD,
        "Lead",
        "Lead is toxic. Wear gloves, keep it off food and wash your hands afterwards.",
        ("lead", "litharge", "galena", "massicot"),
    ),
    Hazard(
        BARIUM,
        "Barium",
        "Barium dust is toxic. Wear gloves and a dust mask and keep it away from food.",
        ("barium",),
    ),
    Hazard(
        COBALT,
        "Cobalt",
        "Cobalt dust can sensitise the lungs and skin. Wear gloves and a dust mask.",
        ("cobalt",),
    ),
)

# Frit and stain names often say "lead-free" or "cobalt-free". That is the
# opposite of a warning, so those names must not raise the flag -- the word
# "lead" or "cobalt" is still there.
LEAD_NEGATIONS: tuple[str, ...] = ("lead-free", "lead free", "no lead", "non-lead")
COBALT_NEGATIONS: tuple[str, ...] = (
    "cobalt-free",
    "cobalt free",
    "no cobalt",
    "non-cobalt",
)
NEGATIONS: dict[str, tuple[str, ...]] = {
    LEAD: LEAD_NEGATIONS,
    COBALT: COBALT_NEGATIONS,
}

# Whole words only: the silicate in "Lead Bisilicate" or "Zinc Silicate" is
# not the free silica this flag is about.
_PATTERNS = {
    hazard.code: re.compile(
        r"\b(?:" + "|".join(re.escape(word) for word in hazard.words) + r")\b"
    )
    for hazard in HAZARDS
}


@dataclass(frozen=True)
class FlaggedMaterial:
    material_name: str
    hazard: Hazard


def hazards_for_name(name: str) -> list[Hazard]:
    """Every hazard a material name points to, in HAZARDS order."""
    text = str(name or "").lower()
    found = []
    for hazard in HAZARDS:
        if any(phrase in text for phrase in NEGATIONS.get(hazard.code, ())):
            continue
        if _PATTERNS[hazard.code].search(text):
            found.append(hazard)
    return found


def flag_materials(names: Iterable[str]) -> list[FlaggedMaterial]:
    """(material name, hazard) pairs for whichever names carry a flag.

    Material order is kept as given, so the list reads in weigh-out order.
    """
    flags = []
    for name in names:
        cleaned = str(name or "").strip()
        if not cleaned:
            continue
        for hazard in hazards_for_name(cleaned):
            flags.append(FlaggedMaterial(cleaned, hazard))
    return flags


def hazards_present(flags: Iterable[FlaggedMaterial]) -> list[Hazard]:
    """The hazards these flags mention, once each and in HAZARDS order."""
    found = {flag.hazard.code for flag in flags}
    return [hazard for hazard in HAZARDS if hazard.code in found]
