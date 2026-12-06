"""
Paste-in recipe parsing (File -> Import recipe from text...).

Turns text copied from a book, a workshop handout, glazy.org or a spreadsheet
into rows the recipe editor can fill in, so a recipe doesn't have to be
retyped a material at a time. Parsing only: no database, no Qt, so it is
tested headlessly (tests/verify_recipe_import.py).

Line shapes understood:

    Silica 25            Silica 25%          Silica: 25
    Silica, 25           Silica   25         Silica 250 g
    Silica 0.25 kg       Silica 8.8 oz       Silica 0.5 lb
    + Cobalt Oxide 2     Cobalt Oxide +2     25 Silica

A leading "+" (or a "+" on the amount) marks a colorant/addition, which goes
in the editor's Colorants section instead of the base recipe.

Headings and metadata are not rows:

    "Colorants" / "Additions" switches the lines below to additions;
    "Glaze materials" / "Base" switches back. "Cone 6" is reported as the
    target cone, "Recipe: Name" and a first line with no amount become the
    recipe's name, and "Total 100" / column headers are ignored.

Amounts keep the unit they were written in ("percent", "g", "kg", "lb", "oz")
so the caller can convert them with ui.unit_conversion once it knows whether
the recipe is being entered as percentages or as weights.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

PERCENT = "percent"
GRAMS = "grams"

# Canonical units this parser recognizes, keyed by every spelling it accepts.
# Mass units are not converted here -- the import dialog does that once the
# recipe's own unit is decided.
_UNIT_WORDS: dict[str, str] = {
    "%": PERCENT,
    "pct": PERCENT,
    "percent": PERCENT,
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
}

# Longest first, so "grams" is not read as "g" followed by leftover text.
_UNIT_ALTERNATION = "|".join(
    sorted((re.escape(unit) for unit in _UNIT_WORDS), key=len, reverse=True)
)

# "Name .. amount [unit]" -- the amount must end the line, which is what keeps
# material names containing digits ("Frit 3124", "Kona F-4") intact.
_ROW_RE = re.compile(
    rf"^(?P<name>.*?[^\s,;:–—-])[\s,;:–—-]+"
    rf"(?P<amount>[+]?\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_ALTERNATION})?$",
    re.IGNORECASE,
)

# "amount [unit] .. name", e.g. "250 g Silica".
_ROW_REVERSED_RE = re.compile(
    rf"^(?P<amount>[+]?\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_ALTERNATION})?[\s,;:–—-]+"
    rf"(?P<name>.*\S)$",
    re.IGNORECASE,
)

_CONE_RE = re.compile(
    r"^cone\s*[-+]?\d+(?:\s*(?:-|to|–|—)\s*\d+)?(?P<rest>.*)$", re.IGNORECASE
)

# What may follow a cone and still make the line a cone line, rather than a
# recipe name that happens to start with one ("Cone 6 Clear" is a name).
_CONE_TAILS = {
    "",
    "reduction",
    "oxidation",
    "ox",
    "ox.",
    "neutral",
    "slow cool",
    "slow",
    "cool",
    "down",
}

_ADDITION_HEADINGS = {
    "colorant",
    "colorants",
    "addition",
    "additions",
    "stain",
    "stains",
    "oxides",
}
_BASE_HEADINGS = {
    "glaze",
    "glaze materials",
    "base",
    "base glaze",
    "materials",
    "ingredients",
}
_IGNORED_HEADERS = {
    "material",
    "material amount",
    "amount",
    "amounts",
    "name",
    "ingredient",
    "ingredients",
    "weight",
    "weight %",
    "%",
}


@dataclass(frozen=True)
class SkippedLine:
    """A pasted line that is not a material row, and why."""

    line_no: int
    text: str
    reason: str


@dataclass(frozen=True)
class ParsedRow:
    """One material + amount read out of the pasted text."""

    line_no: int
    raw: str
    material_name: str
    amount: float
    unit: str  # PERCENT, or "g"/"kg"/"lb"/"oz"
    is_addition: bool = False


@dataclass
class ParsedRecipe:
    rows: list[ParsedRow] = field(default_factory=list)
    skipped: list[SkippedLine] = field(default_factory=list)
    name: Optional[str] = None
    cone: Optional[str] = None

    @property
    def unit_mode(self) -> str:
        """The unit the recipe was written in.

        "mixed" when the paste combines percentages and actual weights: there
        is no single correct interpretation of that, so the dialog makes the
        caller decide row by row instead of guessing.
        """
        units = {row.unit for row in self.rows}
        has_percent = PERCENT in units
        has_mass = any(unit != PERCENT for unit in units)
        if has_percent and has_mass:
            return "mixed"
        return GRAMS if has_mass else PERCENT


def percent_total(rows: list[ParsedRow]) -> float:
    """Sum of the rows written as percentages (the base-recipe total)."""
    return sum(row.amount for row in rows if row.unit == PERCENT)


def _clean_name(name: str) -> str:
    name = name.strip(" \t\"'")
    name = re.sub(r"^\d+[.)]\s+", "", name)  # "1. Silica" -> "Silica"
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name)  # leftover trailing "(...)"
    return name.strip(" :-–—,;")


def _parse_row(line_no: int, line: str, addition_mode: bool) -> ParsedRow | SkippedLine:
    is_addition = addition_mode
    body = line
    if body.startswith("+"):
        is_addition = True
        body = body[1:].strip()

    # Bracketed notes are the most common thing a pasted recipe carries that
    # is not part of the name ("Custer Feldspar (200 mesh) 35").
    cleaned = re.sub(r"\([^)]*\)", " ", body)
    cleaned = " ".join(cleaned.split())
    match = _ROW_RE.match(cleaned) or _ROW_REVERSED_RE.match(cleaned)
    if match is None:
        return SkippedLine(line_no, line, "couldn't read an amount")

    amount_text = match.group("amount")
    if amount_text.startswith("+"):
        is_addition = True
        amount_text = amount_text[1:]

    name = _clean_name(match.group("name"))
    if not name:
        return SkippedLine(line_no, line, "no material name")

    amount = float(amount_text)
    if amount <= 0:
        return SkippedLine(line_no, line, "amount is zero")

    unit = _UNIT_WORDS.get((match.group("unit") or "").lower(), PERCENT)
    return ParsedRow(
        line_no=line_no,
        raw=line,
        material_name=name,
        amount=amount,
        unit=unit,
        is_addition=is_addition,
    )


def parse_recipe_text(text: str) -> ParsedRecipe:
    """Parse pasted recipe text into rows, a suggested name and cone."""
    parsed = ParsedRecipe()
    addition_mode = False

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue

        lowered = line.lower().strip(" :")

        # -- headings, name and cone -----------------------------------------
        if lowered.startswith("recipe:"):
            remainder = line.split(":", 1)[1].strip()
            if remainder and parsed.name is None:
                parsed.name = remainder
            continue
        cone_match = _CONE_RE.match(lowered)
        if cone_match and " ".join(cone_match.group("rest").split()) in _CONE_TAILS:
            if parsed.cone is None:
                parsed.cone = line
            continue
        if lowered.startswith("total"):
            parsed.skipped.append(SkippedLine(line_no, line, "total line"))
            continue
        if lowered in _ADDITION_HEADINGS:
            addition_mode = True
            continue
        if lowered in _BASE_HEADINGS:
            addition_mode = False
            continue
        if lowered in _IGNORED_HEADERS or (
            "amount" in lowered and ("material" in lowered or "ingredient" in lowered)
        ):
            continue

        row = _parse_row(line_no, line, addition_mode)
        if isinstance(row, ParsedRow):
            parsed.rows.append(row)
        elif (
            row.reason == "couldn't read an amount"
            and parsed.name is None
            and len(line) <= 80
        ):
            # The first line that isn't a row is the recipe's title -- which
            # is usually its name ("Cone 6 Clear"), even though that contains
            # a digit that looks like it could be an amount. A line that WAS
            # readable but wrong (a zero amount, say) is reported, not
            # adopted as a title.
            parsed.name = line.strip(" :-–—")
        else:
            parsed.skipped.append(row)

    return parsed
