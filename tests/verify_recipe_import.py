"""
Paste-in recipe import validation suite (core/recipe_import.py and the fuzzy
match it leans on, ui.search_logic.best_match).

Covers parsing and matching only: what a pasted recipe turns into, and which
material a pasted name is matched to. The Qt preview dialog itself is not
exercised here.

Run: python tests/verify_recipe_import.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import Material
from core.recipe_import import (
    GRAMS,
    PERCENT,
    parse_recipe_text,
    percent_total,
)
from ui.search_logic import best_match

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


BASIC = "Silica 25\nEPK Kaolin 20\nCuster Feldspar 35\nWhiting 20"


def main() -> int:
    print("== recipe_import: the basic shapes ==")
    parsed = parse_recipe_text(BASIC)
    check("four rows are read", len(parsed.rows) == 4, str(parsed.rows))
    check(
        "names and amounts are exact",
        [(r.material_name, r.amount) for r in parsed.rows]
        == [("Silica", 25.0), ("EPK Kaolin", 20.0), ("Custer Feldspar", 35.0), ("Whiting", 20.0)],
        str([(r.material_name, r.amount) for r in parsed.rows]),
    )
    check("a bare number means percent", all(r.unit == PERCENT for r in parsed.rows))
    check("nothing is marked as an addition", not any(r.is_addition for r in parsed.rows))
    check("the unit mode is percent", parsed.unit_mode == PERCENT)
    check("percent rows add up", percent_total(parsed.rows) == 100.0)
    check("line numbers are kept", [r.line_no for r in parsed.rows] == [1, 2, 3, 4])
    check("the raw text is kept", parsed.rows[0].raw == "Silica 25")

    shapes = {
        "percent sign": ("Silica 25%", "Silica", 25.0, PERCENT),
        "space before the percent sign": ("Silica 25 %", "Silica", 25.0, PERCENT),
        "colon": ("Silica: 25", "Silica", 25.0, PERCENT),
        "comma": ("Silica, 25", "Silica", 25.0, PERCENT),
        "tab": ("Silica\t25", "Silica", 25.0, PERCENT),
        "decimal": ("Silica 25.50", "Silica", 25.5, PERCENT),
        "amount first": ("25 Silica", "Silica", 25.0, PERCENT),
        "numbering": ("1. Silica 25", "Silica", 25.0, PERCENT),
        "bracketed note": ("Custer Feldspar (200 mesh) 35", "Custer Feldspar", 35.0, PERCENT),
        "name containing a number": ("Frit 3124 20", "Frit 3124", 20.0, PERCENT),
        "uppercase unit": ("Silica 250 G", "Silica", 250.0, "g"),
    }
    for label, (line, expected_name, expected_amount, expected_unit) in shapes.items():
        row = parse_recipe_text(line).rows
        ok = (
            len(row) == 1
            and row[0].material_name == expected_name
            and row[0].amount == expected_amount
            and row[0].unit == expected_unit
        )
        check(f"reads {label}", ok, str([(r.material_name, r.amount, r.unit) for r in row]))

    print("== recipe_import: weights and units ==")
    grams = parse_recipe_text("Silica 250 g\nEPK 0.5 kg\nCuster 8 oz\nWhiting 1 lb")
    check("four weight rows are read", len(grams.rows) == 4, str(grams.rows))
    check(
        "each weight keeps its own unit",
        [r.unit for r in grams.rows] == ["g", "kg", "oz", "lb"],
        str([r.unit for r in grams.rows]),
    )
    check("weights make the unit mode grams", grams.unit_mode == GRAMS)
    check("weights are not turned into percentages", percent_total(grams.rows) == 0.0)
    mixed = parse_recipe_text("Silica 25\nEPK 250 g")
    check("mixing % and weights is reported as mixed", mixed.unit_mode == "mixed")

    print("== recipe_import: titles, cone, headings ==")
    titled = parse_recipe_text("Cone 6 Clear\nSilica 25")
    check("a first line that isn't a row becomes the name", titled.name == "Cone 6 Clear", str(titled.name))
    check("a name that starts with a cone is not read as a cone", titled.cone is None, str(titled.cone))
    coned = parse_recipe_text("Cone 6\nSilica 25")
    check("a cone line is read as the cone", coned.cone == "Cone 6", str(coned.cone))
    check("a cone line is not a row", len(coned.rows) == 1)
    reduction = parse_recipe_text("Cone 10 reduction\nSilica 25")
    check("cone wording is kept verbatim", reduction.cone == "Cone 10 reduction", str(reduction.cone))
    named = parse_recipe_text("Recipe: Matte Base\nSilica 25")
    check("a 'Recipe:' line names the recipe", named.name == "Matte Base", str(named.name))

    additions = parse_recipe_text("Silica 25\nColorants\nCobalt Oxide 2\nGlaze materials\nWhiting 10")
    check("a Colorants heading switches to additions", len(additions.rows) == 3, str(additions.rows))
    check(
        "only the row under Colorants is an addition",
        [r.is_addition for r in additions.rows] == [False, True, False],
        str([r.is_addition for r in additions.rows]),
    )
    plus_prefixed = parse_recipe_text("+ Cobalt Oxide 2")
    check("a leading + marks an addition", plus_prefixed.rows[0].is_addition is True)
    check("the leading + is not part of the name", plus_prefixed.rows[0].material_name == "Cobalt Oxide")
    plus_amount = parse_recipe_text("Cobalt Oxide +2")
    check("a + on the amount marks an addition", plus_amount.rows[0].is_addition is True)
    check("the + is not part of the amount", plus_amount.rows[0].amount == 2.0)

    print("== recipe_import: what is ignored ==")
    ignored = parse_recipe_text("Material Amount\nSilica 25\nTotal 100\n")
    check("a column header is not a row", len(ignored.rows) == 1, str(ignored.rows))
    check(
        "a Total line is reported as ignored",
        [(s.text, s.reason) for s in ignored.skipped] == [("Total 100", "total line")],
        str([(s.text, s.reason) for s in ignored.skipped]),
    )
    check("the ignored line keeps its line number", ignored.skipped[0].line_no == 3)
    quiet = parse_recipe_text("# my notes\n\nSilica 25\n// another note")
    check("comments and blank lines are skipped silently", len(quiet.rows) == 1 and not quiet.skipped)
    zero = parse_recipe_text("Silica 0")
    check("a zero amount is rejected", not zero.rows and zero.skipped[0].reason == "amount is zero")
    unreadable = parse_recipe_text("My Glaze\nSilica 25\nCuster 35 g extra")
    check(
        "an unreadable amount is reported",
        len(unreadable.rows) == 1
        and bool(unreadable.skipped)
        and unreadable.skipped[-1].reason == "couldn't read an amount",
        str(unreadable.skipped),
    )
    stray = parse_recipe_text("My Glaze\nSilica 25\nstray text")
    check("a stray line after the name is ignored", stray.name == "My Glaze" and len(stray.rows) == 1)
    check("the stray line is listed as skipped", stray.skipped[0].text == "stray text")
    empty = parse_recipe_text("   \n\n")
    check("empty text parses to nothing", not empty.rows and empty.name is None and empty.cone is None)

    print("== search_logic.best_match ==")
    materials = [
        Material(id=1, name="Silica"),
        Material(id=2, name="Custer Feldspar", aliases=["Custer Spar"]),
        Material(id=3, name="Silica Sand - Fine"),
        Material(id=4, name="Whiting"),
    ]
    check("an exact name matches", getattr(best_match(materials, "Silica"), "id", None) == 1)
    check("an exact alias matches", getattr(best_match(materials, "custer spar"), "id", None) == 2)
    check("a prefix matches", getattr(best_match(materials, "custer"), "id", None) == 2)
    check("a substring matches", getattr(best_match(materials, "sand"), "id", None) == 3)
    check("case and extra spaces are ignored", getattr(best_match(materials, "  CUSTER   "), "id", None) == 2)
    check("nothing known returns None", best_match(materials, "unobtainium") is None)
    check("empty text returns None", best_match(materials, "   ") is None)
    shortest = [Material(id=5, name="Silica Fume"), Material(id=6, name="Silica")]
    check("the shortest candidate wins a tie", getattr(best_match(shortest, "sili"), "id", None) == 6)

    print()
    for failure in FAIL:
        print(f"[FAIL] {failure}")
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
