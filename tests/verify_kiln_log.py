"""
Validation suite for the Kiln Log tab (ui/kiln_log_screen.py).

Offscreen Qt, throwaway seeded database. Covers ordering (the SQL layer's
newest-first promise, undated last), both filters, the "not measured" vs "zero"
distinction, the schedule summary, the open signal, and refresh picking up a
firing added elsewhere.

Run: python tests/verify_kiln_log.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from core.layering import TOP_FIRST
from core.models import (
    ClayBody,
    FiringTest,
    Recipe,
    RecipeItem,
    add_clay_body,
    add_firing_test,
    add_recipe,
    get_firing_test,
    get_material_by_name,
)
from support import seeded_conn
from ui_dialog_support import table_state
from ui.kiln_log_screen import KilnLogScreen, format_measurement, format_schedule

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))


def make_recipe(conn, name: str, cone: str) -> int:
    # Real materials, so a layered tile has a combined chemistry to report.
    materials = [
        get_material_by_name(conn, "Custer Feldspar"),
        get_material_by_name(conn, "Silica"),
        get_material_by_name(conn, "Whiting"),
    ]
    items = [
        RecipeItem(None, 0, material.id, amount)
        for material, amount in zip(materials, (40.0, 35.0, 25.0))
    ]
    return add_recipe(conn, Recipe(id=None, name=name, target_cone=cone, items=items))


def main() -> int:
    app = QApplication.instance() or QApplication([])

    print("== pure formatting ==")
    check("a measured shrinkage reads as a percentage", format_measurement(5.2) == "5.2%")
    check("an unmeasured value is an em dash, not 0", format_measurement(None) == "\u2014")
    check("a genuine zero is still shown as zero", format_measurement(0.0) == "0%")
    schedule = [
        {"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20},
        {"rate_c_per_hour": 60, "target_c": 1100, "hold_min": 0},
    ]
    summary = format_schedule(schedule)
    check("schedule names the rate, target and hold", "120\u00b0C/h" in summary and "to 600\u00b0C" in summary and "hold 20 min" in summary, summary)
    check("a zero hold is omitted rather than shown", "hold 0" not in summary, summary)
    check("segments are separated", summary.count("\u00b7") >= 1, summary)
    check("an empty schedule says so", format_schedule([]) == "No schedule recorded.")
    check(
        "a partial segment keeps what it has and invents nothing",
        format_schedule([{"target_c": 1000}]) == "to 1000\u00b0C",
        format_schedule([{"target_c": 1000}]),
    )

    conn = seeded_conn("kiln_log")
    body_id = add_clay_body(conn, ClayBody(id=None, name="Test Stoneware", coe=60.0))
    recipe_a = make_recipe(conn, "Floating Blue", "cone 6")
    recipe_b = make_recipe(conn, "Tenmoku Test", "cone 10")
    top_recipe = make_recipe(conn, "Iron Tenmoku", "cone 6")

    newest = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_a,
            date_fired="2026-03-01",
            cone_fired="6",
            atmosphere="Reduction",
            surface_result="Satin",
            defects=["Crazing"],
            notes="Second try, slower cool",
            clay_body_id=body_id,
            application="Dip",
            coats=2,
            top_recipe_id=top_recipe,
            base_coats=2,
            top_coats=1,
            layer_order=TOP_FIRST,
            specific_gravity=1.42,
            shrinkage_percent=5.2,
            water_absorption_percent=None,
            schedule=[
                {"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20},
                {"rate_c_per_hour": 60, "target_c": 1200, "hold_min": 10},
            ],
        ),
    )
    middle = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_b,
            date_fired="2026-02-01",
            cone_fired="10",
            atmosphere="Oxidation",
            surface_result="Glossy",
            defects=[],
            notes="",
        ),
    )
    oldest = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_a,
            date_fired="2026-01-01",
            cone_fired="6",
            atmosphere="Oxidation",
            surface_result="Matte",
            defects=["Pinholing"],
        ),
    )
    undated = add_firing_test(
        conn,
        FiringTest(id=None, recipe_id=recipe_b, date_fired=None, cone_fired=None, atmosphere="", notes="undated test"),
    )

    print("== ordering ==")
    screen = KilnLogScreen(conn)
    order = [entry.firing_test.id for entry in screen.visible_entries()]
    check("newest fired date comes first", order[0] == newest, str(order))
    check("the middle date follows", order[1] == middle, str(order))
    check("the oldest dated firing follows that", order[2] == oldest, str(order))
    check("an undated firing sorts last", order[-1] == undated, str(order))
    check("every firing is listed", len(order) == 4, str(len(order)))
    check("the count label reports the total", "4 firings" in screen.count_label.text(), screen.count_label.text())

    log_layout = table_state(screen.table)
    check(
        "the kiln log table keeps one-line rows with every cell readable",
        screen.table.rowCount() > 0
        and len(log_layout["row_heights"]) == 1
        and not screen.table.wordWrap()
        and log_layout["cells"] == screen.table.rowCount() * screen.table.columnCount()
        and log_layout["tooltips"],
        str(log_layout),
    )

    print("== table contents ==")
    row_for_newest = order.index(newest)
    check("the recipe name is shown, not just its id", screen.table.item(row_for_newest, 1).text() == "Floating Blue")
    check("recipe cone and fired cone are separate columns", screen.table.item(row_for_newest, 2).text() == "cone 6" and screen.table.item(row_for_newest, 3).text() == "6")
    body_text = screen.table.item(row_for_newest, 5).text()
    check("the clay body is resolved to its name", body_text.startswith("Test Stoneware"), body_text)
    check("the coats are shown beside the body", "2 coats" in body_text, body_text)
    check("a layered firing names its top glaze", "over Iron Tenmoku" in body_text, body_text)
    check("defects are listed", "Crazing" in screen.table.item(row_for_newest, 7).text())
    check("specific gravity is shown", screen.table.item(row_for_newest, 8).text() == "1.42")

    undated_row = order.index(undated)
    check("an unmeasured shrinkage is an em dash, not zero", screen.table.item(row_for_newest, 9).text() == "5.2%")
    check("a missing absorption is an em dash, not zero", screen.table.item(row_for_newest, 10).text() == "\u2014")
    check("an undated row shows an em dash for the date", screen.table.item(undated_row, 0).text() == "\u2014")

    print("== text filter ==")
    screen.search_edit.setText("reduction")
    filtered = [entry.firing_test.id for entry in screen.visible_entries()]
    check("atmosphere is searchable", filtered == [newest], str(filtered))

    screen.search_edit.setText("pinholing")
    filtered = [entry.firing_test.id for entry in screen.visible_entries()]
    check("a defect tag is searchable", filtered == [oldest], str(filtered))

    screen.search_edit.setText("tenmoku")
    filtered = {entry.firing_test.id for entry in screen.visible_entries()}
    check(
        "a recipe name or a top glaze name is searchable",
        filtered == {newest, middle, undated},
        str(filtered),
    )

    screen.search_edit.setText("slower cool")
    filtered = [entry.firing_test.id for entry in screen.visible_entries()]
    check("notes are searchable", filtered == [newest], str(filtered))

    screen.search_edit.setText("")
    check("clearing the search restores every firing", len(screen.visible_entries()) == 4)

    print("== cone filter ==")
    check("the cone combo offers 'all cones' first", screen.cone_combo.itemData(0) == "")
    index_6 = screen.cone_combo.findData("6")
    check("cone 6 is offered once", index_6 > 0)
    screen.cone_combo.setCurrentIndex(index_6)
    cones = {screen.table.item(row, 3).text() for row in range(screen.table.rowCount())}
    check("filtering by cone 6 keeps only cone-6 firings", cones == {"6"}, str(cones))
    check("the filtered count says how many of the total", "of 4" in screen.count_label.text(), screen.count_label.text())
    check(
        "the recipe's target cone also satisfies the cone filter",
        {entry.firing_test.id for entry in screen.visible_entries()} == {newest, oldest},
    )
    screen.cone_combo.setCurrentIndex(0)
    check("resetting the cone filter restores every firing", len(screen.visible_entries()) == 4)

    print("== details pane ==")
    screen.table.setCurrentCell(0, 0)
    details = screen.details_box.toPlainText()
    check("the selected firing's schedule is summarized", "120\u00b0C/h to 600\u00b0C hold 20 min" in details, details)
    check("the tile measurements are summarized", "shrinkage 5.2%" in details, details)
    check("the application details are summarized", "Dip" in details and "2 coats" in details, details)
    check("the layered tile is named in the details", "Layered tile" in details, details)
    check(
        "the layered details name both glazes and their coats in order",
        "Iron Tenmoku (1 coat) first" in details
        and "Floating Blue (2 coats) over it" in details,
        details,
    )
    check("the layered details show the combined chemistry", "Si:Al" in details, details)
    check("notes are shown", "Second try" in details, details)

    print("== open signal ==")
    opened: list[int] = []
    screen.recipeOpenRequested.connect(opened.append)
    screen.table.setCurrentCell(0, 0)
    screen._on_open_clicked()
    check("the open button emits the selected recipe", opened == [recipe_a], str(opened))
    screen._on_row_double_clicked(1, 0)
    check("double-clicking emits that row's recipe", opened == [recipe_a, recipe_b], str(opened))

    print("== refresh ==")
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_b,
            date_fired="2026-04-01",
            cone_fired="10",
            shrinkage_percent=0.0,
        ),
    )
    screen.refresh()
    check("refresh picks up a firing added elsewhere", len(screen.visible_entries()) == 5)
    check("a measured zero is still shown as zero after refresh", screen.table.item(0, 9).text() == "0%")

    print("== round-trip through the database ==")
    stored = get_firing_test(conn, newest)
    check("the schedule survives the database", len(stored.schedule) == 2 and stored.schedule[0]["hold_min"] == 20, str(stored.schedule))
    check("shrinkage survives the database", stored.shrinkage_percent == 5.2)
    check("a missing absorption stays None, not 0", stored.water_absorption_percent is None)

    screen.deleteLater()
    app.processEvents()

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print("  - " + failure)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
