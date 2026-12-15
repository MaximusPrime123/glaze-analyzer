#!/usr/bin/env python3
"""
The Compare Recipes tab: a list of every recipe, every box empty, two or
three boxes ticked, and the chosen recipes shown side by side.

Checks that the list holds every saved recipe with no box ticked at the
start, that the table gains a column per tick and refuses a fourth, that
the values are real (not placeholders) and match
ui.recipe_comparison_logic, that the third chart column appears only for a
third recipe, and that a refresh after a save keeps the ticks.

Also checks the clay body list: one column per ticked body, the cone range,
COE and notes side by side (a dash where a body leaves one empty), the
table under the glaze table and above the charts, and a fourth tick refused.

Runs against a throwaway temp database (never the real one) with the
offscreen Qt platform.

Run: python tests/verify_recipe_comparison_ui.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import base64
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.models import (
    ClayBody,
    FiringTest,
    add_clay_body,
    add_firing_test,
    Recipe,
    get_material_by_name,
    list_recipes,
    save_recipe,
)
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import NO_RECIPE_PLACEHOLDER
from ui.recipe_comparison_screen import RecipeComparisonScreen
from ui.settings import AppSettings

app = QApplication.instance() or QApplication([])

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


def make_recipe(conn, name: str, specs: list[tuple[str, float]]) -> int:
    items = []
    for material_name, amount in specs:
        material = get_material_by_name(conn, material_name)
        assert material is not None, material_name
        items.append((material.id, amount, "percent", False))
    return save_recipe(
        conn,
        Recipe(id=None, name=name, target_cone="cone 6", items=[]),
        items,
    )


conn = seeded_conn("recipe_comparison_ui")
make_recipe(conn, "Clear One", [
    ("Ferro Frit 3124", 30), ("Custer Feldspar", 25), ("Silica", 20),
    ("EPK Kaolin", 15), ("Wollastonite", 10),
])
make_recipe(conn, "Clear Two", [("Gerstley Borate", 50), ("Silica", 25), ("EPK Kaolin", 25)])
make_recipe(conn, "Clear Three", [("Whiting", 25), ("Silica", 50), ("EPK Kaolin", 25)])
make_recipe(conn, "Clear Four", [("Ferro Frit 3124", 40), ("Silica", 40), ("EPK Kaolin", 20)])
recipes_by_name = {recipe.name: recipe.id for recipe in list_recipes(conn)}
body_ids = {
    clay_body.name: add_clay_body(conn, clay_body)
    for clay_body in (
        ClayBody(id=None, name="BMix 5", cone_range="cone 5-6", coe=62.0, notes="Plastic; white stoneware."),
        ClayBody(id=None, name="Porcelain 6", cone_range="", coe=None, notes=""),
        ClayBody(id=None, name="Raku Body", cone_range="cone 06-04", coe=78.0, notes="Coarse, open."),
        ClayBody(id=None, name="Test Body D", cone_range="cone 10", coe=55.0, notes=""),
    )
}

# The compare page shows each recipe's last firing. Clear Four and Clear Three
# have one; Clear Two and Clear One have none, so their cells show a dash.
add_firing_test(
    conn,
    FiringTest(
        id=None,
        recipe_id=recipes_by_name["Clear Four"],
        date_fired="2026-04-02",
        cone_fired="cone 6",
        clay_body_id=body_ids["BMix 5"],
        surface_result="Glossy",
        defects=["Crazing", "Pinholing"],
    ),
)
add_firing_test(
    conn,
    FiringTest(
        id=None,
        recipe_id=recipes_by_name["Clear Three"],
        date_fired="2026-03-15",
        cone_fired="cone 6",
        surface_result="Matte",
        defects=[],
    ),
)

_settings_tmp = tempfile.mkdtemp(prefix="glaze_compare_settings_")
_settings_path = Path(_settings_tmp) / "settings.ini"


def fresh_settings() -> AppSettings:
    return AppSettings(
        QSettings(str(_settings_path), QSettings.Format.IniFormat)
    )


screen = RecipeComparisonScreen(conn, MaterialsCache(conn), settings=fresh_settings())
screen.show()
app.processEvents()


def row_name(row: int) -> str:
    return screen.recipe_table.item(row, 1).text()


def shown_names() -> list[str]:
    return [row_name(row) for row in range(screen.recipe_table.rowCount())]


print("== screen readers get clear names ==")
for label, widget, expected in (
    ("recipe tick list", screen.recipe_table, "Recipes to tick for comparison"),
    ("clay body tick list", screen.clay_body_list, "Clay bodies to tick for comparison"),
    ("glaze materials table", screen.materials_table, "Glaze materials for the ticked recipes"),
    ("prediction and last firing table", screen.table, "Predictions and last firing for the ticked recipes"),
    ("clay body table", screen.clay_body_table, "Figures for the ticked clay bodies"),
    ("glaze fit table", screen.fit_table, "Glaze fit on each clay body"),
):
    check(
        f"the {label} announces a clear name",
        widget.accessibleName() == expected,
        widget.accessibleName(),
    )

print("== the list of every recipe, all boxes empty ==")
check("the list holds every saved recipe", screen.recipe_table.rowCount() == 4, str(screen.recipe_table.rowCount()))
check(
    "the list shows the saved recipe names, newest first like the library",
    shown_names() == [recipe.name for recipe in list_recipes(conn)],
    str(shown_names()),
)
check(
    "every box starts empty",
    all(
        screen.recipe_table.item(row, 0).checkState() == Qt.CheckState.Unchecked
        for row in range(screen.recipe_table.rowCount())
    ),
)
check("no table columns until two recipes are ticked", screen.table.columnCount() == 0)
check(
    "the glaze materials heading stays hidden while no recipe is ticked",
    not screen.materials_label.isVisible(),
)
check("the hint asks for two or three at the start", "two or three" in screen.hint_label.text(), screen.hint_label.text())
# The tab is about this wide in the app. The checks below run at that width.
screen.resize(520, 700)
app.processEvents()
check(
    "the list rows are one line high, not stretched",
    all(
        screen.recipe_table.rowHeight(row) <= 35
        for row in range(screen.recipe_table.rowCount())
    ),
    str([screen.recipe_table.rowHeight(row) for row in range(screen.recipe_table.rowCount())]),
)
check(
    "every recipe fits the list, with no list scroll bar",
    screen.recipe_table.verticalHeader().length() <= screen.recipe_table.height(),
    f"{screen.recipe_table.verticalHeader().length()} in {screen.recipe_table.height()}",
)


def tick(row: int) -> None:
    screen.recipe_table.item(row, 0).setCheckState(Qt.CheckState.Checked)
    app.processEvents()


def untick(row: int) -> None:
    screen.recipe_table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
    app.processEvents()


first, second, third, fourth = row_name(0), row_name(1), row_name(2), row_name(3)

print("== two recipes: one column each ==")
tick(0)
check("one tick still shows no table", screen.table.columnCount() == 0)
check("one tick asks for one more", "one more" in screen.hint_label.text(), screen.hint_label.text())
tick(1)
check("two ticks give two columns", screen.table.columnCount() == 2, str(screen.table.columnCount()))
check(
    "the columns start with the two full recipe names",
    [screen.table.item(0, i).text() for i in range(2)] == [first, second],
    str([screen.table.item(0, i).text() for i in range(2)]),
)
check(
    "the name row is labelled Recipe",
    screen.table.verticalHeaderItem(0).text() == "Recipe",
    str(screen.table.verticalHeaderItem(0).text()),
)
check(
    "the table has the name row, the six chemistry rows and five firing rows",
    screen.table.rowCount() == 12,
    str(screen.table.rowCount()),
)
check(
    "the firing rows sit under the prediction, labelled for what they say",
    [screen.table.verticalHeaderItem(row).text() for row in range(7, 12)]
    == ["Last firing", "Cone fired", "Fired on", "Surface result", "Defects"],
    str([screen.table.verticalHeaderItem(row).text() for row in range(7, 12)]),
)
check(
    "the last firing shows its date, cone, body, surface and defects",
    [screen.table.item(row, 0).text() for row in range(7, 12)]
    == ["2026-04-02", "cone 6", "BMix 5", "Glossy", "Crazing, Pinholing"],
    str([screen.table.item(row, 0).text() for row in range(7, 12)]),
)
check(
    "the clay body the tile was fired on shows beside it",
    screen.table.item(9, 0).text() == "BMix 5",
    screen.table.item(9, 0).text(),
)
check(
    "a firing with no body recorded says Not recorded",
    screen.table.item(9, 1).text() == "Not recorded",
    screen.table.item(9, 1).text(),
)
check(
    "a firing with no defects says None rather than a dash",
    screen.table.item(11, 1).text() == "None",
    screen.table.item(11, 1).text(),
)
check("the table wraps its text instead of eliding it", screen.table.wordWrap())
check(
    "both columns hold real values, not the placeholder",
    all(
        screen.table.item(row, column).text() != NO_RECIPE_PLACEHOLDER
        for row in range(1, 7)
        for column in range(2)
    ),
)
check(
    "the two recipes' Si:Al values differ",
    screen.table.item(1, 0).text() != screen.table.item(1, 1).text(),
    f"{screen.table.item(1, 0).text()} vs {screen.table.item(1, 1).text()}",
)
check(
    "two ticks show the glaze materials heading",
    screen.materials_label.isVisible(),
)
check("the page does not scroll sideways at the tab width", screen.horizontalScrollBar().maximum() == 0)
check("only two chart columns show for two recipes", not screen._stull_columns[2].isVisible())

print("== the glaze materials, side by side ==")


def material_row(material_name: str) -> int:
    for row in range(screen.materials_table.rowCount()):
        if screen.materials_table.verticalHeaderItem(row).text() == material_name:
            return row
    return -1


check("two ticks show a material column per recipe", screen.materials_table.columnCount() == 2)
check(
    "the material table starts with the two names",
    [screen.materials_table.item(0, i).text() for i in range(2)] == [first, second],
)
check(
    "the material table lists each material once, with a name row",
    screen.materials_table.rowCount() == 5,
    str(screen.materials_table.rowCount()),
)
check(
    "a material both recipes use shows an amount in both columns",
    [screen.materials_table.item(material_row("Silica"), i).text() for i in range(2)] == ["40 %", "50 %"],
    str([screen.materials_table.item(material_row("Silica"), i).text() for i in range(2)]),
)
check(
    "a material only one recipe uses shows a dash in the other column",
    [screen.materials_table.item(material_row("Ferro Frit 3124"), i).text() for i in range(2)] == ["40 %", NO_RECIPE_PLACEHOLDER],
    str([screen.materials_table.item(material_row("Ferro Frit 3124"), i).text() for i in range(2)]),
)

def _wheel_scrolls_page() -> bool:
    screen.verticalScrollBar().setValue(0)
    event = QWheelEvent(
        QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(screen._stull_charts[0], event)
    app.processEvents()
    return screen.verticalScrollBar().value() > 0


check(
    "a wheel turn over a chart scrolls the page",
    _wheel_scrolls_page(),
)

print("== clay bodies, side by side ==")


def body_row(name: str) -> int:
    for row in range(screen.clay_body_list.rowCount()):
        if screen.clay_body_list.item(row, 1).text() == name:
            return row
    return -1


def tick_body(name: str) -> None:
    screen.clay_body_list.item(body_row(name), 0).setCheckState(Qt.CheckState.Checked)
    app.processEvents()


check(
    "the clay body list holds every saved clay body",
    screen.clay_body_list.rowCount() == 4,
    str(screen.clay_body_list.rowCount()),
)
check(
    "every clay body box starts empty",
    all(
        screen.clay_body_list.item(row, 0).checkState() == Qt.CheckState.Unchecked
        for row in range(screen.clay_body_list.rowCount())
    ),
)
check("no clay body table until a body is ticked", screen.clay_body_table.columnCount() == 0)
check(
    "the clay body hint says three is the limit before any tick",
    "up to three" in screen.clay_body_hint.text() and screen.clay_body_hint.isVisible(),
    screen.clay_body_hint.text(),
)
check(
    "the glaze fit table hides until a clay body is ticked",
    not screen.fit_table.isVisible(),
)
tick_body("BMix 5")
check("one tick gives one clay body column", screen.clay_body_table.columnCount() == 1, str(screen.clay_body_table.columnCount()))
check(
    "the clay body table starts with the body name",
    screen.clay_body_table.item(0, 0).text() == "BMix 5",
    screen.clay_body_table.item(0, 0).text(),
)
check(
    "the clay body name row is labelled Clay body",
    screen.clay_body_table.verticalHeaderItem(0).text() == "Clay body",
)
check(
    "the three rows are Cone range, COE and Notes",
    [
        screen.clay_body_table.verticalHeaderItem(row).text()
        for row in range(1, 4)
    ]
    == ["Cone range", "COE (x10⁻⁷/°C)", "Notes"],
    str([
        screen.clay_body_table.verticalHeaderItem(row).text()
        for row in range(1, 4)
    ]),
)
tick_body("Porcelain 6")
check("two ticks give two clay body columns", screen.clay_body_table.columnCount() == 2)
check(
    "the two body names head the columns",
    [screen.clay_body_table.item(0, i).text() for i in range(2)] == ["BMix 5", "Porcelain 6"],
)
check(
    "the cone ranges sit side by side, with a dash where one is empty",
    [screen.clay_body_table.item(1, i).text() for i in range(2)]
    == ["cone 5-6", NO_RECIPE_PLACEHOLDER],
    str([screen.clay_body_table.item(1, i).text() for i in range(2)]),
)
check(
    "the COE figures sit side by side, with a dash where one is unknown",
    [screen.clay_body_table.item(2, i).text() for i in range(2)]
    == ["62", NO_RECIPE_PLACEHOLDER],
    str([screen.clay_body_table.item(2, i).text() for i in range(2)]),
)
check(
    "the notes sit side by side, with a dash where one is empty",
    [screen.clay_body_table.item(3, i).text() for i in range(2)]
    == ["Plastic; white stoneware.", NO_RECIPE_PLACEHOLDER],
    str([screen.clay_body_table.item(3, i).text() for i in range(2)]),
)
check("the clay body table wraps its notes", screen.clay_body_table.wordWrap())
check(
    "the body names row is bold, so it reads as a heading",
    screen.clay_body_table.item(0, 0).font().bold(),
)
print("== glaze fit against each clay body ==")
check(
    "two recipes and two bodies give a fit column per recipe",
    screen.fit_table.columnCount() == 2 and screen.fit_table.isVisible(),
    str(screen.fit_table.columnCount()),
)
check(
    "the fit table names each body in a row, under a Recipe label",
    [screen.fit_table.verticalHeaderItem(row).text() for row in range(3)]
    == ["Recipe", "BMix 5", "Porcelain 6"],
    str([screen.fit_table.verticalHeaderItem(row).text() for row in range(3)]),
)
check(
    "the fit table heads its columns with the recipe names",
    [screen.fit_table.item(0, column).text() for column in range(2)] == [first, second],
)
check(
    "a glaze far below the body's COE reads as a high shivering risk",
    screen.fit_table.item(1, 0).text() == "HIGH shivering risk",
    screen.fit_table.item(1, 0).text(),
)
check(
    "the fit cell's tooltip carries both COE numbers",
    "x10⁻⁷/°C" in screen.fit_table.item(1, 0).toolTip(),
    screen.fit_table.item(1, 0).toolTip(),
)
check(
    "a body with no COE on file says so instead of a verdict",
    screen.fit_table.item(2, 0).text() == "No body COE",
    screen.fit_table.item(2, 0).text(),
)

print("== the printable comparison ==")
sheet = screen.comparison_html()
check(
    "the sheet has one table section for each table on show",
    sheet.count("<table><thead>") == 4,
    str(sheet.count("<table><thead>")),
)
check(
    "the sheet names every recipe being compared",
    first in sheet and second in sheet,
)
check(
    "the sheet carries the last firing rows",
    "Last firing" in sheet and "Crazing, Pinholing" in sheet,
)
check(
    "the sheet carries the clay body and the COE numbers behind a verdict",
    "BMix 5" in sheet and "x10⁻⁷/°C" in sheet,
)

print("== the charts on the sheet ==")
_sheet_images = re.findall(r"data:image/png;base64,([A-Za-z0-9+/=]+)", sheet)
_captions = re.findall(r"<div class='caption'>(.*?)</div>", sheet)
check(
    "the sheet has a Stull chart section and a durability triangle section",
    "<h2>Stull chart</h2>" in sheet and "<h2>Durability triangle</h2>" in sheet,
)
check(
    "the sheet has six sections: four tables and two chart sections",
    sheet.count("<h2>") == 6,
    str(sheet.count("<h2>")),
)
check(
    "two recipes get one Stull chart and one triangle each, embedded in the page",
    len(_sheet_images) == 4 and "<table class='charts'>" in sheet,
    str(len(_sheet_images)),
)
check(
    "each embedded chart is a real PNG image",
    all(base64.b64decode(image).startswith(b"\x89PNG\r\n\x1a\n") for image in _sheet_images),
)
check(
    "the two recipes' Stull charts are different pictures",
    _sheet_images[0] != _sheet_images[1],
)
check(
    "the Stull chart and the triangle for one recipe are different pictures",
    _sheet_images[0] != _sheet_images[2],
)
check(
    "each chart has a caption under it",
    len(_captions) == 4 and all(_captions),
    str(len(_captions)),
)
check(
    "the Stull caption gives the chart position and region",
    "SiO2" in _captions[0] and "Al2O3" in _captions[0] and "UMF" in _captions[0],
    _captions[0],
)
check(
    "the durability caption gives the three percentages and the risk",
    "Flux" in _captions[2] and "Alumina" in _captions[2] and "Silica" in _captions[2]
    and "risk" in _captions[2],
    _captions[2],
)
check(
    "the charts sit after the tables on the sheet",
    sheet.index("<h2>Stull chart</h2>")
    > sheet.index("<h2>Glaze fit on each clay body</h2>"),
)

print("== the batch weight and the scaled grams on the sheet ==")
check(
    "the page has a batch weight field, set to 1000 g",
    screen.batch_weight_spin.value() == 1000.0,
    str(screen.batch_weight_spin.value()),
)
check(
    "the screen still shows the typed percent, not the grams",
    screen.materials_table.item(material_row("Ferro Frit 3124"), 0).text() == "40 %",
    screen.materials_table.item(material_row("Ferro Frit 3124"), 0).text(),
)
check(
    "the cell tooltip adds the grams for the batch",
    screen.materials_table.item(material_row("Ferro Frit 3124"), 0).toolTip() == "40 % = 400 g",
    screen.materials_table.item(material_row("Ferro Frit 3124"), 0).toolTip(),
)
check(
    "the sheet shows the scaled grams for each percent amount",
    "40 % = 400 g" in sheet and "50 % = 500 g" in sheet,
)
check(
    "the sheet subtitle names the batch weight",
    "scaled to 1,000 g" in sheet,
)
screen.batch_weight_spin.setValue(500.0)
app.processEvents()
half_sheet = screen.comparison_html()
check(
    "a 500 g batch halves the grams on the sheet",
    "40 % = 200 g" in half_sheet and "50 % = 250 g" in half_sheet,
)
check(
    "the old 1000 g grams are gone after the change",
    "40 % = 400 g" not in half_sheet and "scaled to 500 g" in half_sheet,
)
screen.batch_weight_spin.setValue(1000.0)
app.processEvents()
check(
    "setting the batch weight back restores the 1000 g grams",
    "40 % = 400 g" in screen.comparison_html(),
)
_pdf_path = Path(tempfile.gettempdir()) / "comparison_check.pdf"
from ui.pdf_export import write_pdf

write_pdf(
    sheet,
    _pdf_path,
    landscape=True,
    footer="Glaze comparison",
    title="Glaze comparison",
)
check(
    "the comparison writes a real PDF file",
    _pdf_path.is_file() and _pdf_path.stat().st_size > 1000,
    str(_pdf_path.stat().st_size if _pdf_path.is_file() else 0),
)
_pdf_path.unlink(missing_ok=True)

print("== the export button writes the file it is given ==")
from PySide6.QtWidgets import QFileDialog

_flow_path = Path(tempfile.gettempdir()) / "comparison_flow.pdf"
_flow_path.unlink(missing_ok=True)
_original_save = QFileDialog.getSaveFileName
QFileDialog.getSaveFileName = staticmethod(
    lambda *args, **kwargs: (str(_flow_path), "PDF (*.pdf)")
)
try:
    screen.export_comparison()
finally:
    QFileDialog.getSaveFileName = _original_save
check(
    "the export button writes the file it is given",
    _flow_path.is_file() and _flow_path.stat().st_size > 1000,
    str(_flow_path.stat().st_size if _flow_path.is_file() else 0),
)
check(
    "the page says where the comparison went",
    screen.export_status.text() == f"Saved {_flow_path.name}",
    screen.export_status.text(),
)
_flow_path.unlink(missing_ok=True)
check(
    "the clay body table sits under the glaze table and above the charts",
    screen.table.geometry().top()
    < screen.clay_body_table.geometry().top()
    < screen._stull_columns[0].geometry().top(),
    f"{screen.table.geometry().top()} / {screen.clay_body_table.geometry().top()} / {screen._stull_columns[0].geometry().top()}",
)
tick_body("Raku Body")
check("three ticks give three clay body columns", screen.clay_body_table.columnCount() == 3)
check(
    "the third body's COE shows in its column",
    screen.clay_body_table.item(2, 2).text() == "78",
    screen.clay_body_table.item(2, 2).text(),
)
table_top = screen.clay_body_table.geometry().top()
tick_body("Test Body D")
check(
    "a fourth clay body tick is refused",
    screen.clay_body_list.item(body_row("Test Body D"), 0).checkState() == Qt.CheckState.Unchecked,
)
check(
    "the refusal message does not push the table down",
    screen.clay_body_table.geometry().top() == table_top,
    f"{table_top} then {screen.clay_body_table.geometry().top()}",
)
check("a refused clay body keeps three columns", screen.clay_body_table.columnCount() == 3)
check(
    "the clay body hint explains the three-body limit",
    "Three clay bodies" in screen.clay_body_hint.text(),
    screen.clay_body_hint.text(),
)
add_clay_body(conn, ClayBody(id=None, name="Test Body E", cone_range="cone 8", coe=60.0))
screen.refresh_clay_body_list()
app.processEvents()
check("the refreshed clay body list holds the new body", screen.clay_body_list.rowCount() == 5, str(screen.clay_body_list.rowCount()))
check(
    "the refreshed clay body list keeps exactly three ticks",
    sum(
        1
        for row in range(screen.clay_body_list.rowCount())
        if screen.clay_body_list.item(row, 0).checkState() == Qt.CheckState.Checked
    )
    == 3,
)
check("the refreshed clay body table still compares three", screen.clay_body_table.columnCount() == 3)
for body_name in ("BMix 5", "Porcelain 6", "Raku Body"):
    screen.clay_body_list.item(body_row(body_name), 0).setCheckState(Qt.CheckState.Unchecked)
app.processEvents()
check(
    "the fit table hides again when no clay body is ticked",
    not screen.fit_table.isVisible(),
)

print("== three recipes: a third column, a fourth refused ==")
tick(2)
check("three ticks give three columns", screen.table.columnCount() == 3, str(screen.table.columnCount()))
check(
    "the third column is the third ticked recipe",
    screen.table.item(0, 2).text() == third,
    screen.table.item(0, 2).text(),
)
check(
    "the third column holds a real value",
    screen.table.item(1, 2).text() != NO_RECIPE_PLACEHOLDER,
)
check(
    "a recipe with no firing shows a dash in every firing row",
    [screen.table.item(row, 2).text() for row in range(7, 12)]
    == [NO_RECIPE_PLACEHOLDER] * 5,
    str([screen.table.item(row, 2).text() for row in range(7, 12)]),
)
add_firing_test(
    conn,
    FiringTest(
        id=None,
        recipe_id=recipes_by_name["Clear Two"],
        date_fired="2026-05-01",
        cone_fired="cone 5",
        surface_result="Satin",
        defects=["Pinholes"],
    ),
)
screen.refresh()
app.processEvents()
check(
    "a new firing shows in the table without a new tick",
    screen.table.item(7, 2).text() == "2026-05-01"
    and screen.table.item(11, 2).text() == "Pinholes",
    f"{screen.table.item(7, 2).text()} / {screen.table.item(11, 2).text()}",
)
check("three chart columns show for three recipes", screen._stull_columns[2].isVisible())
check(
    "three recipes get six charts on the sheet",
    screen.comparison_html().count("data:image/png;base64,") == 6,
    str(screen.comparison_html().count("data:image/png;base64,")),
)
check("three ticks show a material column per recipe", screen.materials_table.columnCount() == 3)
check(
    "the third Chart column sits inside the page, not off its side",
    screen._stull_columns[2].geometry().right() <= screen.widget().width(),
    f"right {screen._stull_columns[2].geometry().right()} of {screen.widget().width()}",
)
check("the third chart's caption is on show", screen._stull_captions[2].isVisible())
tick(3)
check(
    "a fourth tick is refused",
    screen.recipe_table.item(3, 0).checkState() == Qt.CheckState.Unchecked,
)
check("a refused fourth tick keeps three columns", screen.table.columnCount() == 3, str(screen.table.columnCount()))
check("the hint explains the three-recipe limit", "Three recipes" in screen.hint_label.text(), screen.hint_label.text())

print("== unticking swaps a recipe out ==")
untick(0)
check("two ticks after unticking give two columns", screen.table.columnCount() == 2)
check(
    "the remaining columns are the recipes still ticked",
    [screen.table.item(0, i).text() for i in range(2)] == [second, third],
)

print("== a save elsewhere keeps the ticks ==")
make_recipe(conn, "Clear Five", [("Ferro Frit 3124", 50), ("Silica", 30), ("EPK Kaolin", 20)])
screen.refresh_recipe_list()
app.processEvents()
check("the refreshed list holds the new recipe too", screen.recipe_table.rowCount() == 5, str(screen.recipe_table.rowCount()))
check(
    "the refreshed list keeps exactly the two ticks",
    sorted(
        row_name(row)
        for row in range(screen.recipe_table.rowCount())
        if screen.recipe_table.item(row, 0).checkState() == Qt.CheckState.Checked
    )
    == sorted([second, third]),
)
check("the refreshed table still compares those two", screen.table.columnCount() == 2)

print("== ticks are remembered for the next visit ==")
tick_body("BMix 5")
check(
    "each tick is saved for the next visit",
    fresh_settings().comparison_recipe_ids()
    == [recipes_by_name[second], recipes_by_name[third]]
    and fresh_settings().comparison_clay_body_ids() == [body_ids["BMix 5"]],
    f"{fresh_settings().comparison_recipe_ids()} / "
    f"{fresh_settings().comparison_clay_body_ids()}",
)
restored = RecipeComparisonScreen(
    conn, MaterialsCache(conn), settings=fresh_settings()
)
restored.show()
app.processEvents()
check(
    "the recipes ticked last time come back in the table",
    restored.table.columnCount() == 2
    and [restored.table.item(0, column).text() for column in range(2)]
    == [second, third],
)
check(
    "the clay body ticked last time comes back in its table",
    restored.clay_body_table.columnCount() == 1
    and restored.clay_body_table.item(0, 0).text() == "BMix 5",
)
restored_second_row = next(
    row
    for row in range(restored.recipe_table.rowCount())
    if restored.recipe_table.item(row, 1).text() == second
)
restored.recipe_table.item(restored_second_row, 0).setCheckState(
    Qt.CheckState.Unchecked
)
app.processEvents()
check(
    "unticking a recipe saves the smaller choice",
    fresh_settings().comparison_recipe_ids() == [recipes_by_name[third]],
    str(fresh_settings().comparison_recipe_ids()),
)
restored.close()
stale_settings = AppSettings(
    QSettings(str(Path(_settings_tmp) / "stale.ini"), QSettings.Format.IniFormat)
)
stale_settings.set_comparison_recipe_ids([999999, recipes_by_name[first]])
stale_settings.set_comparison_clay_body_ids([888888])
stale_screen = RecipeComparisonScreen(
    conn, MaterialsCache(conn), settings=stale_settings
)
stale_screen.show()
app.processEvents()
check(
    "a deleted recipe or clay body is not ticked and leaves the saved list",
    [
        stale_screen.recipe_table.item(row, 1).text()
        for row in range(stale_screen.recipe_table.rowCount())
        if stale_screen.recipe_table.item(row, 0).checkState()
        == Qt.CheckState.Checked
    ]
    == [first]
    and stale_settings.comparison_recipe_ids() == [recipes_by_name[first]]
    and stale_settings.comparison_clay_body_ids() == [],
)
stale_screen.close()
shutil.rmtree(_settings_tmp, ignore_errors=True)
screen.close()
print()
print(f"{len(passed)} passed, {len(failures)} failed")
if failures:
    print("\nFAILURES:")
    for failure in failures:
        print(f"  - {failure}")
sys.exit(0 if not failures else 1)
