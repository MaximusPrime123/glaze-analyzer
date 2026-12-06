"""
Small weight-unit conversion helper for Phase 4 (inventory/shopping
list). No Qt imports -- fully unit-testable.

Nothing elsewhere in this app has needed real unit conversion before now
-- Phase 1's `cost_unit` and Phase 3's recipe `amount_unit` are both just
free-form/enum labels attached to a number, never converted against each
other. Phase 4 is the first feature that has to compare two numbers that
may legitimately be in different units (a recipe needs "340 g" of
something, the shed has "2 lb" of it on the shelf) -- hence this module.

Deliberately covers only common studio weight units. An unrecognized
unit (typos, "bag", "box", volume units, etc.) is reported as
unconvertible rather than guessed at -- see `convert()`.
"""

from __future__ import annotations

from typing import Optional

# Grams per 1 unit.
GRAMS_PER_UNIT: dict[str, float] = {
    "g": 1.0,
    "kg": 1000.0,
    "lb": 453.59237,
    "oz": 28.349523125,
}

# Accepted spellings/abbreviations that map onto the canonical keys above.
_ALIASES: dict[str, str] = {
    "g": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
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


def normalize_unit(unit: str) -> Optional[str]:
    """Canonical unit key ("g"/"kg"/"lb"/"oz") for a free-typed unit
    string, or None if it isn't one of the units this module knows how
    to convert."""
    return _ALIASES.get(unit.strip().lower())


def convert(amount: float, from_unit: str, to_unit: str) -> Optional[float]:
    """Convert `amount` from `from_unit` to `to_unit`. Returns None
    (rather than raising) if either unit isn't recognized -- callers
    treat that as "can't compare, say so" rather than a crash, matching
    this codebase's existing pattern of degrading to warnings/skip
    reasons instead of failing outright (see recipe_editor_logic.py's
    build_umf_items)."""
    from_key = normalize_unit(from_unit)
    to_key = normalize_unit(to_unit)
    if from_key is None or to_key is None:
        return None
    grams = amount * GRAMS_PER_UNIT[from_key]
    return grams / GRAMS_PER_UNIT[to_key]
