"""
Glazy import and export: recipes move between this app and glazy.org.

Why this suite exists: Glazy exports YAML and GlazeChem text, and it builds a
recipe from pasted text. Reading those files is new, and a reader that quietly
drops a material or turns an addition into a base material would change a
recipe without saying so. The export side must also stay readable by Glazy's
import box: name, cone, one material per line, `+` for additions.

Run: python tests/verify_glazy.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from core.export import BenchSheetRow, recipe_as_text
from core.glazy import glazy_text, parse_glazechem, parse_glazy, parse_glazy_yaml
from core.recipe_import import PERCENT

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


# A small Glazy YAML file: one recipe, one material and one analysis, which is
# what a dump of a few objects looks like.
YAML = """\
-
  ID: 240
  Name: 'Celadon Leach 4321'
  Type: 'Recipe'
  Cone: '10'
  Description: 'The classic Leach clear plus iron.'
  Ingredients:
    -
      ID: 15142
      Name: 'Feldspar'
      Percentage: 40
    -
      ID: 15400
      Name: 'Silica'
      Percentage: 30
    -
      ID: 15457
      Name: 'Whiting'
      Percentage: 20
    -
      ID: 15288
      Name: 'Kaolin'
      Percentage: 10
    -
      ID: 15387
      Name: 'Red Iron Oxide'
      Percentage: 4
      Additional: true
  Percent Analysis:
    SiO2: 58.3003
    Al2O3: 10.9119
-
  ID: 15131
  Name: 'Custer Feldspar'
  Type: 'Material'
  Subtype: 'Feldspar'
  Percent Analysis:
    SiO2: 68.5
    Al2O3: 17
-
  ID: 9001
  Name: 'Song celadon analysis'
  Type: 'Analysis'
  Percent Analysis:
    SiO2: 60
"""

GLAZECHEM = """\
name   = Pebble Sculpture Glaze
index  =
date   = 12/16/2012
range  = 03
firetype     = Oxidation
component = Magnesium carbonate
amount    = 35.7
component = Lithium carbonate
amount    = 7.1
component = + copper carb
amount    = 2.9
note = |Tested by Rhonda Chan.
"""


def main() -> int:
    print("== Glazy YAML ==")
    recipes = parse_glazy_yaml(YAML)
    check("only the recipe is read, not the material or analysis", len(recipes) == 1, str(len(recipes)))
    recipe = recipes[0]
    check("the recipe name is read", recipe.name == "Celadon Leach 4321", str(recipe.name))
    check("the cone is read", recipe.cone == "10", str(recipe.cone))
    check("every ingredient is a row", len(recipe.rows) == 5, str(len(recipe.rows)))
    check(
        "the amounts are the percentages Glazy wrote",
        [row.amount for row in recipe.rows] == [40, 30, 20, 10, 4],
        str([row.amount for row in recipe.rows]),
    )
    check(
        "the material names keep their spaces",
        recipe.rows[4].material_name == "Red Iron Oxide",
        recipe.rows[4].material_name,
    )
    check("an Additional ingredient is an addition", recipe.rows[4].is_addition)
    check("a plain ingredient is not an addition", not recipe.rows[0].is_addition)
    check("YAML rows are percentages", all(row.unit == PERCENT for row in recipe.rows))
    check("the analysis block is not read as an ingredient", len(recipe.rows) == 5)

    print("== Glazy YAML, other shapes ==")
    two = parse_glazy_yaml(YAML + YAML)
    check("a file with two recipes gives two", len(two) == 2, str(len(two)))
    inline = "-\n  Name: 'One'\n  Type: 'Recipe'\n  Ingredients:\n    - Name: 'Silica'\n      Percentage: 50\n"
    one = parse_glazy_yaml(inline)
    check("an item written on the dash line is read", len(one) == 1 and len(one[0].rows) == 1, str(one))
    check("its amount is read", one and one[0].rows[0].amount == 50)
    check(
        "a recipe with no Type is still a recipe",
        len(parse_glazy_yaml("-\n  Name: 'X'\n  Ingredients:\n    - Name: 'Silica'\n      Percentage: 10\n")) == 1,
    )
    check(
        "a recipe with no ingredients is not a recipe",
        parse_glazy_yaml("-\n  Name: 'X'\n  Type: 'Recipe'\n") == [],
    )
    check(
        "an unreadable amount is left out, not guessed",
        len(
            parse_glazy_yaml(
                "-\n  Name: 'X'\n  Type: 'Recipe'\n  Ingredients:\n"
                "    - Name: 'Silica'\n      Percentage: lots\n"
                "    - Name: 'Whiting'\n      Percentage: 20\n"
            )[0].rows
        )
        == 1,
    )
    check(
        "comments and blank lines are ignored",
        len(parse_glazy_yaml("# a comment\n\n" + inline)) == 1,
    )
    check(
        "a quoted value with a doubled quote is unescaped",
        parse_glazy_yaml(
            "-\n  Name: 'Bob''s glaze'\n  Type: 'Recipe'\n  Ingredients:\n"
            "    - Name: 'Silica'\n      Percentage: 100\n"
        )[0].name
        == "Bob's glaze",
    )

    print("== GlazeChem text ==")
    chem = parse_glazechem(GLAZECHEM)
    check("the name is read", chem.name == "Pebble Sculpture Glaze", str(chem.name))
    check("the range becomes the cone", chem.cone == "03", str(chem.cone))
    check("each component/amount pair is a row", len(chem.rows) == 3, str(len(chem.rows)))
    check("the first amount is read", chem.rows[0].amount == 35.7, str(chem.rows[0].amount))
    check(
        "the component name is read",
        chem.rows[0].material_name == "Magnesium carbonate",
        chem.rows[0].material_name,
    )
    check("a component starting with + is an addition", chem.rows[2].is_addition)
    check(
        "the + is not part of the material name",
        chem.rows[2].material_name == "copper carb",
        chem.rows[2].material_name,
    )
    check("a note line is not a row", all("Tested" not in row.raw for row in chem.rows))
    check(
        "an amount with no component is ignored",
        len(parse_glazechem("amount = 5\ncomponent = Silica\namount = 10\n").rows) == 1,
    )
    check(
        "a component with no amount is ignored",
        len(parse_glazechem("component = Silica\n").rows) == 0,
    )

    print("== choosing the format ==")
    check("YAML is recognized", parse_glazy(YAML)[0].name == "Celadon Leach 4321")
    check("GlazeChem is recognized", parse_glazy(GLAZECHEM)[0].name == "Pebble Sculpture Glaze")
    pasted = parse_glazy("Silica 25\nWhiting 20\n+ Cobalt Oxide 2\n")
    check("pasted text still goes to the paste parser", len(pasted[0].rows) == 3, str(len(pasted[0].rows)))
    check("the paste parser keeps the addition", pasted[0].rows[2].is_addition)
    check("empty text gives one empty recipe", len(parse_glazy("")) == 1)
    check("empty text has no rows", parse_glazy("")[0].rows == [])

    print("== export for Glazy ==")
    class FakeRecipe:
        name = "Celadon Leach 4321"
        target_cone = "10"

    rows = [
        BenchSheetRow("Feldspar", 40, PERCENT, 400, False),
        BenchSheetRow("Silica", 30, PERCENT, 300, False),
        BenchSheetRow("Red Iron Oxide", 4, PERCENT, 40, True),
    ]
    text = glazy_text(FakeRecipe(), rows)
    lines = text.splitlines()
    check("the name is the first line", lines[0] == "Recipe: Celadon Leach 4321", lines[0])
    check("the cone follows the name", lines[1] == "Cone 10", lines[1])
    check("one line per material", len(lines) == 5, str(len(lines)))
    check("a base material is name and amount", lines[2] == "Feldspar 40", lines[2])
    check("an addition starts with +", lines[4] == "+ Red Iron Oxide 4", lines[4])
    check("no batch line is written", "Batch" not in text)
    check("no notes are written", "Notes" not in text)
    check("the text ends with a newline", text.endswith("\n"))

    grams = glazy_text(FakeRecipe(), [BenchSheetRow("Silica", 250, "grams", 250, False)])
    check("a grams recipe keeps its unit", grams.splitlines()[2] == "Silica 250 g", grams.splitlines()[2])

    for stored, wanted in (("cone 6", "Cone 6"), ("Cone 6", "Cone 6"), ("6", "Cone 6")):
        written = glazy_text(type("R", (), {"name": "X", "target_cone": stored})(), rows[:1])
        check(
            f"a cone stored as {stored!r} is written once",
            written.splitlines()[1] == wanted,
            written.splitlines()[1],
        )

    no_cone = glazy_text(type("R", (), {"name": "Plain", "target_cone": ""})(), rows[:1])
    check(
        "a recipe with no cone writes no cone line",
        no_cone.splitlines() == ["Recipe: Plain", "Feldspar 40"],
        no_cone,
    )

    print("== round trip ==")
    back = parse_glazy(text)[0]
    check("the exported name comes back", back.name == "Celadon Leach 4321", str(back.name))
    check("the exported cone comes back", back.cone == "Cone 10", str(back.cone))
    check("every exported row comes back", len(back.rows) == 3, str(len(back.rows)))
    check(
        "the amounts come back unchanged",
        [row.amount for row in back.rows] == [40, 30, 4],
        str([row.amount for row in back.rows]),
    )
    check("the addition comes back as an addition", back.rows[2].is_addition)

    plain = recipe_as_text(FakeRecipe(), rows)
    check(
        "the older text export still reads its material lines",
        any(row.material_name == "Feldspar" and row.amount == 40 for row in parse_glazy(plain)[0].rows),
        str([(row.material_name, row.amount) for row in parse_glazy(plain)[0].rows]),
    )

    print("== the import dialog reads a file ==")
    from PySide6.QtWidgets import QApplication

    from ui.import_recipe_dialog import ImportRecipeDialog
    from ui.materials_cache import MaterialsCache
    from support import seeded_conn

    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("glazy")
    cache = MaterialsCache(conn)
    dialog = ImportRecipeDialog(cache)
    dialog.text_edit.setPlainText(YAML)
    dialog._rebuild_preview()
    check("the preview shows the YAML rows", dialog.preview.rowCount() == 5, str(dialog.preview.rowCount()))
    check("the name is suggested", dialog.suggested_name == "Celadon Leach 4321", str(dialog.suggested_name))
    check("the cone is suggested", dialog.suggested_cone == "10", str(dialog.suggested_cone))
    check(
        "no extra recipes are reported for one",
        "more recipe" not in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )
    dialog.text_edit.setPlainText(YAML + YAML)
    dialog._rebuild_preview()
    check(
        "a second recipe is reported",
        "1 more recipe" in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )
    dialog.text_edit.setPlainText(GLAZECHEM)
    dialog._rebuild_preview()
    check("the preview shows the GlazeChem rows", dialog.preview.rowCount() == 3, str(dialog.preview.rowCount()))
    check("the GlazeChem cone is suggested", dialog.suggested_cone == "03", str(dialog.suggested_cone))
    dialog.deleteLater()
    conn.close()

    print()
    if failures:
        print(f"{len(passed)} passed, {len(failures)} failed")
        for name in failures:
            print(f"  FAILED: {name}")
        return 1
    print(f"{len(passed)} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
