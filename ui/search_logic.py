"""
Pure filtering/matching logic for the material search field. No Qt
imports -- fully unit-testable headlessly (see tests/verify_phase3_logic.py).

Kept separate from the Qt widget (material_search_field.py) so the
"does this query match this material" and "is this text a known
material" rules can be verified without a display, and so the widget
itself stays a thin wiring layer.
"""

from __future__ import annotations

from typing import Optional

from core.models import Material


def _search_blob(material: Material) -> str:
    """Lowercased name + aliases, the text a query is matched against."""
    parts = [material.name] + list(material.aliases)
    return " | ".join(p.lower() for p in parts)


def filter_materials(materials: list[Material], query: str) -> list[Material]:
    """Substring-filter `materials` by `query` against name OR any
    alias, case-insensitive. Preserves the input list's ordering (the
    caller is expected to pass a list already sorted by usage/name, per
    Phase 3's "most-used first" requirement) -- filtering never re-sorts.
    An empty/whitespace-only query returns the full list unchanged,
    which is what powers the empty-input, click-to-show-all dropdown.
    """
    q = query.strip().lower()
    if not q:
        return list(materials)
    return [m for m in materials if q in _search_blob(m)]


def find_exact_match(materials: list[Material], text: str) -> Optional[Material]:
    """Case-insensitive exact match of `text` against a material's name
    or any of its aliases. Used to decide whether the current field text
    resolves to a real, selectable material (vs. needing the "not found"
    flag) -- e.g. after the user types a full name instead of picking
    from the dropdown, or after a dropdown selection has filled the
    field verbatim."""
    t = text.strip().lower()
    if not t:
        return None
    for m in materials:
        if m.name.strip().lower() == t:
            return m
        if any(a.strip().lower() == t for a in m.aliases):
            return m
    return None


def best_match(materials: list[Material], text: str) -> Optional[Material]:
    """The most plausible material for pasted text that isn't an exact match.

    Used by the paste-in recipe importer, where a recipe says "Custer" or
    "silica" and the database stores "Custer Feldspar"/"Silica". An exact
    name or alias still wins; otherwise a prefix beats a substring, and the
    shortest matching string wins so "Silica" is preferred over "Silica
    Sand - Fine". Returns None rather than guessing when nothing contains
    the text -- an unmatched row is visible in the import preview, which is
    safer than silently picking an unrelated material.
    """
    exact = find_exact_match(materials, text)
    if exact is not None:
        return exact

    needle = " ".join(text.lower().split())
    if not needle:
        return None

    best: Optional[Material] = None
    best_score = -1
    for m in materials:
        for candidate in [m.name, *m.aliases]:
            c = " ".join(candidate.lower().split())
            if c.startswith(needle):
                score = 1000 - len(c)
            elif needle in c:
                score = 500 - len(c)
            else:
                continue
            if score > best_score:
                best, best_score = m, score
    return best
