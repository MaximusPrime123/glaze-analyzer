"""
Glazy interchange: read what Glazy exports, and write text Glazy can import.

Glazy (glazy.org) is the public ceramic recipe database. A recipe page can
export YAML (its own dump format) or GlazeChem text, and Glazy can build a
recipe from pasted text. This module covers all three:

    parse_glazy(text)         any of the three -> list[ParsedRecipe]
    glazy_text(recipe, rows)  text for Glazy's "Show Recipe Import" box

The YAML reader is narrow on purpose: it reads the documented shape (`key:
value` lines, `-` items, `Ingredients:` holding a list) and ignores everything
else, which is what the format asks of readers. No new dependency, and no
database or Qt, so it is tested headlessly (tests/verify_glazy.py).
"""

from __future__ import annotations

import re
from typing import Optional

from core.recipe_import import PERCENT, GRAMS, ParsedRecipe, ParsedRow, parse_recipe_text

# GlazeChem text, which Glazy exports for older glaze software.
_GLAZECHEM_RE = re.compile(r"^\s*component\s*=", re.IGNORECASE | re.MULTILINE)

# Glazy's YAML dump: a recipe is the only object with an Ingredients list.
_YAML_RE = re.compile(r"^\s*Ingredients\s*:", re.MULTILINE)

_TRUE_WORDS = {"true", "yes", "1"}


def _scalar(text: str) -> str:
    """A YAML value with its quotes removed, or the text as written."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        quote = text[0]
        return text[1:-1].replace(quote * 2, quote)
    return text


def _put(target: dict, text: str) -> None:
    """Store one `key: value` line in a dict."""
    key, _, value = text.partition(":")
    if key.strip():
        target[key.strip()] = _scalar(value)


def _yaml_items(text: str) -> list[dict]:
    """The top-level objects of a Glazy YAML file, as plain dicts.

    A list-valued key (`Ingredients:`) holds dicts; every other value stays a
    string. Unknown fields are kept but never read, so a newer Glazy export
    still imports.
    """
    items: list[dict] = []
    current: Optional[dict] = None
    list_key: Optional[str] = None
    list_indent = -1
    entry: Optional[dict] = None

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        body = raw.strip()

        if body == "-" or body.startswith("- "):
            rest = body[1:].strip()
            # A block list may sit at the same indent as its key ("Ingredients:"\n"- Name: ..."), not only deeper.
            if list_key is not None and current is not None and indent >= list_indent:
                entry = {}
                current[list_key].append(entry)
            else:
                current = {}
                items.append(current)
                list_key = None
                entry = None
            if rest:
                _put(entry if entry is not None else current, rest)
            continue

        key, sep, value = body.partition(":")
        if not sep or current is None:
            continue
        key = key.strip()
        value = _scalar(value)
        if entry is not None and indent > list_indent:
            entry[key] = value
        elif not value:
            current[key] = []
            list_key = key
            list_indent = indent
            entry = None
        else:
            current[key] = value
            list_key = None
            entry = None
    return items


def _recipe_from_item(item: dict) -> Optional[ParsedRecipe]:
    """One YAML object as a recipe, or None when it is a material or analysis."""
    kind = str(item.get("Type", "")).strip().lower()
    if kind and kind != "recipe":
        return None
    ingredients = item.get("Ingredients") or []
    if not isinstance(ingredients, list) or not ingredients:
        return None

    parsed = ParsedRecipe(
        name=str(item.get("Name", "")).strip() or None,
        cone=str(item.get("Cone", "")).strip() or None,
    )
    for ingredient in ingredients:
        if not isinstance(ingredient, dict):
            continue
        name = str(ingredient.get("Name", "")).strip()
        amount_text = str(ingredient.get("Percentage", "")).strip()
        if not name or not amount_text:
            continue
        try:
            amount = float(amount_text)
        except ValueError:
            continue
        parsed.rows.append(
            ParsedRow(
                line_no=len(parsed.rows) + 1,
                raw=f"{name} {amount_text}",
                material_name=name,
                amount=amount,
                unit=PERCENT,
                is_addition=str(ingredient.get("Additional", "")).strip().lower()
                in _TRUE_WORDS,
            )
        )
    return parsed if parsed.rows else None


def parse_glazy_yaml(text: str) -> list[ParsedRecipe]:
    """Every recipe in a Glazy YAML file, in file order."""
    text = (text or "").lstrip("\ufeff")
    recipes = (_recipe_from_item(item) for item in _yaml_items(text))
    return [recipe for recipe in recipes if recipe is not None]


def parse_glazechem(text: str) -> ParsedRecipe:
    """GlazeChem text (`component =` / `amount =` pairs) as one recipe."""
    parsed = ParsedRecipe()
    text = (text or "").lstrip("\ufeff")
    component: Optional[str] = None
    for raw in text.splitlines():
        key, sep, value = raw.partition("=")
        if not sep:
            continue
        key = key.strip().lower()
        value = value.strip()
        if key == "name":
            parsed.name = value or None
        elif key == "range":
            parsed.cone = value or None
        elif key == "component":
            component = value
        elif key == "amount" and component:
            try:
                amount = float(value)
            except ValueError:
                component = None
                continue
            addition = component.startswith("+")
            name = component[1:].strip() if addition else component
            parsed.rows.append(
                ParsedRow(
                    line_no=len(parsed.rows) + 1,
                    raw=f"{component} = {value}",
                    material_name=name,
                    amount=amount,
                    unit=PERCENT,
                    is_addition=addition,
                )
            )
            component = None
    return parsed


def parse_glazy(text: str) -> list[ParsedRecipe]:
    """Recipes in a Glazy export, or in pasted text.

    GlazeChem and YAML are recognized by their own markers; anything else goes
    to the paste parser, so a recipe copied from a Glazy page still works.
    """
    text = (text or "").lstrip("\ufeff")
    if _GLAZECHEM_RE.search(text):
        return [parse_glazechem(text)]
    if _YAML_RE.search(text):
        recipes = parse_glazy_yaml(text)
        if recipes:
            return recipes
    return [parse_recipe_text(text)]


def _amount(row) -> str:
    """A row's stored amount, without a percent sign: Glazy reads plain numbers."""
    if row.amount_unit == GRAMS:
        return f"{row.amount:g} g"
    return f"{row.amount:g}"


def glazy_text(recipe, rows) -> str:
    """Text for Glazy's "Show Recipe Import" box.

    The name is the first line, marked `Recipe:` so a name that ends in a
    number ("Leach 4321") is not read back as a material row. Then the cone,
    then one material per line with its stored amount (percent, or grams for a
    grams-basis recipe). Additions are prefixed with `+`, which is how Glazy
    marks them. No batch line and no notes: Glazy's importer reads every line
    as a material, so anything else would be misread as one.
    """
    name = str(getattr(recipe, "name", "") or "Untitled recipe").strip()
    # The cone is free text ("6", "cone 6", "Cone 6 reduction"), so drop any
    # wording of its own before adding ours, or the line reads "Cone cone 6".
    cone = re.sub(
        r"^cone\s*", "", str(getattr(recipe, "target_cone", "") or ""), flags=re.IGNORECASE
    ).strip()
    lines = [f"Recipe: {name}"]
    if cone:
        lines.append(f"Cone {cone}")
    lines.extend(f"{row.material_name} {_amount(row)}" for row in rows if not row.is_addition)
    lines.extend(f"+ {row.material_name} {_amount(row)}" for row in rows if row.is_addition)
    return "\n".join(lines) + "\n"
