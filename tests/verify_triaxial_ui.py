"""
The Triaxial Blend dialog as a user reaches it: the sidebar's Triaxial Blend
button, three recipe pickers, row count and batch settings, the grid preview,
Generate & Save, and Close.

core.triaxial and core.triaxial_batch cover the math. What can go wrong here is
the path around it: a duplicate or gram-unit selection not explaining itself,
the row count not changing the test count, an impossible batch setting not
surfacing, a declined confirmation saving anyway, a failed batch half-writing,
or Close adding a grid. Each case clicks the real sidebar button; only the
dialog's blocking exec() is stubbed (it still calls Qt's own).

Run: python tests/verify_triaxial_ui.py
"""

from __future__ import annotations

import math
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QMessageBox as RealQMessageBox,
    QPushButton,
)

import ui.main_window as main_window_module
import ui.triaxial_dialog as triaxial_dialog_module
from core.database import init_db
from core.models import (
    Recipe,
    add_recipe,
    get_material_by_name,
    list_recipes,
    save_recipe,
)
from core.seed import seed_materials
from ui.main_window import MainWindow
from ui.settings import AppSettings
from ui.triaxial_dialog import TriaxialDialog
from ui_dialog_support import (
    BoxRecorder,
    RecordedDialogMixin,
    Reporter,
    find_generate_button,
    find_sidebar_button,
    run_dialog,
)

reporter = Reporter()
check = reporter.check


class RecordedTriaxialDialog(RecordedDialogMixin, TriaxialDialog):
    """The real dialog; exec() queues the requested drive."""

    instances: list["RecordedTriaxialDialog"] = []
    driver = None


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_triaxial_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"

    conn = init_db(db_path)
    seed_materials(conn)
    silica = get_material_by_name(conn, "Silica")
    epk = get_material_by_name(conn, "EPK Kaolin")
    custer = get_material_by_name(conn, "Custer Feldspar")
    whiting = get_material_by_name(conn, "Whiting")
    cobalt = get_material_by_name(conn, "Cobalt Carbonate")
    recipe_1 = save_recipe(
        conn,
        Recipe(id=None, name="Base 1"),
        [(silica.id, 50.0, "percent", False), (epk.id, 50.0, "percent", False)],
    )
    recipe_2 = save_recipe(
        conn,
        Recipe(id=None, name="Base 2"),
        [(custer.id, 60.0, "percent", False), (whiting.id, 40.0, "percent", False)],
    )
    recipe_3 = save_recipe(
        conn,
        Recipe(id=None, name="Base 3"),
        [
            (silica.id, 39.0, "percent", False),
            (custer.id, 59.0, "percent", False),
            (cobalt.id, 2.0, "percent", True),
        ],
    )
    recipe_alt = save_recipe(
        conn,
        Recipe(id=None, name="Base 4"),
        [(epk.id, 70.0, "percent", False), (whiting.id, 30.0, "percent", False)],
    )
    doomed_recipe = save_recipe(
        conn,
        Recipe(id=None, name="Doomed Recipe"),
        [(silica.id, 100.0, "percent", False)],
    )
    long_name = (
        "A Very Long Base Glaze Name With Many Words And A Quoted "
        '"Test" That Keeps Going Across The Combo Box'
    )
    long_recipe = save_recipe(
        conn,
        Recipe(id=None, name=long_name),
        [(silica.id, 45.0, "percent", False), (epk.id, 55.0, "percent", False)],
    )
    grams_recipe = save_recipe(
        conn,
        Recipe(id=None, name="Gram Recipe"),
        [(silica.id, 500.0, "grams", False)],
    )
    empty_recipe = add_recipe(conn, Recipe(id=None, name="Empty Recipe"))
    conn.close()

    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    original_dialog = main_window_module.TriaxialDialog
    original_boxes = triaxial_dialog_module.QMessageBox
    original_report = triaxial_dialog_module.report_write_failure
    main_window_module.TriaxialDialog = RecordedTriaxialDialog
    triaxial_dialog_module.QMessageBox = BoxRecorder
    write_failures: list[tuple[str, str, str]] = []

    def report_failure(_parent, title, exc, **kwargs):
        write_failures.append((title, str(exc), kwargs.get("summary", "")))

    def recipe_count() -> int:
        return window.conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]

    generate_button = find_generate_button

    def choose(dialog, combo, recipe_id: int) -> None:
        combo.setCurrentIndex(combo.findData(recipe_id))

    def select_triple(dialog, first: int, second: int, third: int) -> None:
        choose(dialog, dialog.combo_1, first)
        choose(dialog, dialog.combo_2, second)
        choose(dialog, dialog.combo_3, third)

    def record_error(dialog) -> None:
        dialog.recorded_error = (
            dialog.error_label.text(),
            dialog.error_label.isVisible(),
        )

    button = find_sidebar_button(window, "Triaxial Blend\u2026")

    def run(driver, answers=None) -> "RecordedTriaxialDialog | None":
        dialog = run_dialog(button, RecordedTriaxialDialog, driver, answers)
        if dialog is None:
            check("the Triaxial Blend button opens the dialog", False, "no dialog")
        return dialog

    try:
        check(
            "the sidebar offers the Triaxial Blend action",
            button is not None,
            str([b.text() for b in window.findChildren(QPushButton)]),
        )
        if button is None:
            return reporter.finish()

        print("== the Triaxial Blend button opens the dialog ==")
        dialog = run(lambda _dialog: None)
        check(
            "the real Triaxial Blend dialog opens",
            dialog is not None
            and dialog.windowTitle() == "Triaxial Blend"
            and dialog.combo_1.count() == 9
            and dialog.combo_2.count() == 9
            and dialog.combo_3.count() == 9
            and dialog.table.rowCount() == 0,
            f"title={dialog.windowTitle() if dialog else None!r}",
        )

        print("== selections that cannot blend ==")
        count_before = recipe_count()

        def no_selection(dialog):
            generate_button(dialog).click()
            record_error(dialog)

        dialog = run(no_selection)
        check(
            "Generate with no recipes asks for a selection",
            dialog.recorded_error
            == ("Select three recipes to blend first.", True)
            and dialog.table.rowCount() == 0
            and BoxRecorder.questions == [],
            str(dialog.recorded_error),
        )

        def duplicate_recipes(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_2)
            generate_button(dialog).click()
            record_error(dialog)

        dialog = run(duplicate_recipes)
        check(
            "the same recipe twice is refused",
            dialog.recorded_error
            == ("Pick three different recipes to blend.", True)
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def gram_recipe(dialog):
            select_triple(dialog, recipe_1, grams_recipe, recipe_3)
            generate_button(dialog).click()
            record_error(dialog)

        dialog = run(gram_recipe)
        check(
            "a gram-unit recipe is refused by name",
            dialog.recorded_error[1]
            and '"Gram Recipe" has amount(s) in grams' in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def gram_recipe_in_slot_one(dialog):
            select_triple(dialog, grams_recipe, recipe_2, recipe_3)
            generate_button(dialog).click()
            record_error(dialog)

        dialog = run(gram_recipe_in_slot_one)
        check(
            "a gram-unit recipe in the first slot is refused too",
            dialog.recorded_error[1]
            and '"Gram Recipe" has amount(s) in grams' in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def empty_recipe_selection(dialog):
            select_triple(dialog, recipe_1, recipe_2, empty_recipe)
            generate_button(dialog).click()
            record_error(dialog)

        dialog = run(empty_recipe_selection)
        check(
            "a recipe with no materials is refused by name",
            dialog.recorded_error[1]
            and '"Empty Recipe" has no materials to blend.' in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )
        check(
            "no refused selection writes a recipe",
            recipe_count() == count_before,
            str(recipe_count()),
        )

        def stale_selection(dialog):
            select_triple(dialog, recipe_1, recipe_2, doomed_recipe)
            window.conn.execute(
                "DELETE FROM recipes WHERE id = ?", (doomed_recipe,)
            )
            window.conn.commit()
            dialog.count_after_delete = recipe_count()
            generate_button(dialog).click()
            record_error(dialog)
            dialog.still_open = dialog.isVisible()

        count_before = recipe_count()
        dialog = run(stale_selection)
        check(
            "a selection deleted while the dialog is open is explained",
            dialog.recorded_error[1]
            and "no longer exists" in dialog.recorded_error[0]
            and recipe_count() == dialog.count_after_delete
            and dialog.saved_count == 0
            and dialog.still_open,
            str(dialog.recorded_error),
        )

        print("== preview, row count and batch settings ==")

        def preview(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)

        dialog = run(preview)
        check(
            "three percent recipes preview a 4-row, 10-test grid",
            dialog.table.rowCount() == 10
            and dialog.test_count_label.text() == "(4 rows = 10 tests)"
            and dialog.table.item(0, 0).text() == "100/0/0"
            and dialog.table.item(9, 0).text() == "0/100/0"
            and dialog.table.item(5, 2).text() not in ("", "\u2014")
            and dialog.error_label.isHidden(),
            f"rows={dialog.table.rowCount()} label={dialog.test_count_label.text()!r}",
        )
        check(
            "the whole-grid batch and materials breakdown are shown",
            dialog.summary_label.text().startswith("10 test cups -- total dry material")
            and dialog.materials_table.rowCount() > 0
            and dialog.materials_table.item(0, 1).text() != ""
            and any(
                " (addition)" in dialog.materials_table.item(row, 0).text()
                for row in range(dialog.materials_table.rowCount())
            ),
            dialog.summary_label.text(),
        )

        def default_grid_fits(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            QApplication.processEvents()
            table = dialog.table
            row_heights = {table.rowHeight(row) for row in range(table.rowCount())}
            cells = [
                table.item(row, column)
                for row in range(table.rowCount())
                for column in range(table.columnCount())
            ]
            widths = [table.columnWidth(column) for column in range(table.columnCount())]
            dialog.grid_fit = {
                "dialog": (dialog.width(), dialog.height()),
                "row_heights": sorted(row_heights),
                "visible_rows": table.viewport().height() // max(min(row_heights), 1),
                "cells": len(cells),
                # Single-line rows can elide, so a cell whose tooltip isn't its
                # text would be hiding a value the user can't hover to read.
                "tooltips": all(
                    cell is not None and cell.toolTip() == cell.text()
                    for cell in cells
                ),
                "widths": widths,
            }

        dialog = run(default_grid_fits)
        check(
            "the default 10-point grid shows compact single-line rows at 680x760",
            dialog.grid_fit["dialog"][0] >= 680
            and dialog.grid_fit["dialog"][1] == 760
            and len(dialog.grid_fit["row_heights"]) == 1
            and dialog.grid_fit["visible_rows"] >= 6
            and dialog.grid_fit["cells"] == 70
            and dialog.grid_fit["tooltips"]
            and dialog.grid_fit["widths"][3] > dialog.grid_fit["widths"][1]
            and dialog.grid_fit["widths"][4] > dialog.grid_fit["widths"][1],
            str(dialog.grid_fit),
        )

        def fewer_rows(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            dialog.rows_spin.setValue(3)

        dialog = run(fewer_rows)
        check(
            "changing the row count updates the test count and grid",
            dialog.table.rowCount() == 6
            and dialog.test_count_label.text() == "(3 rows = 6 tests)",
            f"rows={dialog.table.rowCount()} label={dialog.test_count_label.text()!r}",
        )

        def impossible_batch(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            dialog.target_sg_spin.setValue(3.0)
            dialog.dry_material_sg_spin.setValue(2.0)

        dialog = run(impossible_batch)
        check(
            "an impossible target/dry SG explains itself instead of listing cups",
            "isn't achievable with a dry-material SG" in dialog.summary_label.text()
            and dialog.materials_table.rowCount() == 0,
            dialog.summary_label.text(),
        )

        def missing_cache(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            original_as_dict = dialog._cache.as_dict
            dialog._cache.as_dict = lambda: {}
            dialog._update_preview()
            dialog.snapshot_cells = [
                dialog.table.item(row, column).text()
                for row in range(dialog.table.rowCount())
                for column in (2, 3, 4)
            ]
            dialog._cache.as_dict = original_as_dict

        dialog = run(missing_cache)
        check(
            "a stale cache shows dashes instead of crashing the grid",
            len(dialog.snapshot_cells) == 30
            and set(dialog.snapshot_cells) == {"\u2014"},
            str(set(dialog.snapshot_cells)),
        )

        def maximum_grid_layout(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            dialog.rows_spin.setValue(8)
            dialog.combo_1.setCurrentIndex(dialog.combo_1.findData(long_recipe))
            QApplication.processEvents()
            generate = generate_button(dialog)
            close_box = dialog.findChild(QDialogButtonBox)
            close = close_box.button(QDialogButtonBox.StandardButton.Close)
            generate_bottom = generate.mapTo(
                dialog, generate.rect().bottomRight()
            ).y()
            close_bottom = close.mapTo(dialog, close.rect().bottomRight()).y()
            dialog.layout_state = {
                "rows": dialog.table.rowCount(),
                "scroll_max": dialog.table.verticalScrollBar().maximum(),
                "table_height": dialog.table.height(),
                "row_heights": sorted(
                    {
                        dialog.table.rowHeight(row)
                        for row in range(dialog.table.rowCount())
                    }
                ),
                "generate_visible": generate.isVisible(),
                "close_visible": close.isVisible(),
                "buttons_inside": generate_bottom < dialog.height()
                and close_bottom < dialog.height(),
                "long_name": dialog.combo_1.currentText(),
            }

        dialog = run(maximum_grid_layout)
        check(
            "the 8-row grid fits with scrolling and visible actions",
            dialog.layout_state["rows"] == 36
            and dialog.layout_state["scroll_max"] > 0
            and dialog.layout_state["table_height"] >= 100
            and len(dialog.layout_state["row_heights"]) == 1
            and dialog.layout_state["generate_visible"]
            and dialog.layout_state["close_visible"]
            and dialog.layout_state["buttons_inside"],
            str(dialog.layout_state),
        )
        check(
            "a long recipe name is kept intact in the picker",
            dialog.layout_state["long_name"] == long_name,
            dialog.layout_state["long_name"],
        )

        def extremes(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            dialog.test_volume_spin.setValue(5.0)
            dialog.spare_spin.setValue(100.0)
            dialog.target_sg_spin.setValue(1.01)
            dialog.dry_material_sg_spin.setValue(4.0)
            dialog.extreme_cells = [
                float(dialog.table.item(row, column).text())
                for row in range(dialog.table.rowCount())
                for column in (5, 6)
            ]

        dialog = run(extremes)
        check(
            "extreme batch settings still produce finite positive weights",
            len(dialog.extreme_cells) == 20
            and all(math.isfinite(value) and value > 0 for value in dialog.extreme_cells)
            and dialog.summary_label.text().startswith("10 test cups"),
            f"first={dialog.extreme_cells[:4]} summary={dialog.summary_label.text()!r}",
        )

        print("== keyboard reachability ==")
        count_before = recipe_count()

        def keyboard_save(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            generate = generate_button(dialog)
            reached = False
            widget = dialog.combo_1
            for _ in range(200):
                widget = widget.nextInFocusChain()
                if widget is generate:
                    reached = True
                    break
            dialog.keyboard_reached = reached
            QTest.keyClick(generate, Qt.Key.Key_Space)
            dialog.still_open = dialog.isVisible()

        dialog = run(keyboard_save, answers=[RealQMessageBox.StandardButton.No])
        check(
            "Generate is reachable and activatable from the keyboard",
            dialog.keyboard_reached
            and len(BoxRecorder.questions) == 1
            and recipe_count() == count_before
            and dialog.saved_count == 0
            and dialog.still_open,
            f"reached={dialog.keyboard_reached} questions={len(BoxRecorder.questions)}",
        )

        print("== declining the save ==")
        count_before = recipe_count()

        def decline(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            generate_button(dialog).click()
            dialog.still_open_after_decline = dialog.isVisible()

        dialog = run(decline, answers=[RealQMessageBox.StandardButton.No])
        check(
            "the save question names all three parents and the point count",
            len(BoxRecorder.questions) == 1
            and BoxRecorder.questions[0][0] == "Generate triaxial blend"
            and 'Save 10 new recipe(s) blending "Base 1", "Base 2", and "Base 3"?'
            in BoxRecorder.questions[0][1],
            str(BoxRecorder.questions),
        )
        check(
            "declining the save keeps the dialog open and writes nothing",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.infos == []
            and dialog.still_open_after_decline,
            f"recipes={recipe_count()} saved={dialog.saved_count}",
        )

        print("== saving a triaxial grid ==")

        window.open_recipe_by_id(recipe_1)
        window.recipe_search.setText("Base")
        selected_before = window.current_recipe_id

        def save(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            generate_button(dialog).click()

        dialog = run(save, answers=[RealQMessageBox.StandardButton.Yes])
        saved_rows = window.conn.execute(
            "SELECT id, name, notes, parent_recipe_id FROM recipes "
            "WHERE name LIKE 'Base 1/Base 2/Base 3%' ORDER BY id"
        ).fetchall()
        check(
            "a confirmed save adds every grid point",
            recipe_count() == count_before + 10
            and len(saved_rows) == 10
            and saved_rows[0]["notes"]
            == 'Triaxial blend: 100% "Base 1" + 0% "Base 2" + 0% "Base 3".'
            and saved_rows[-1]["notes"]
            == 'Triaxial blend: 0% "Base 1" + 100% "Base 2" + 0% "Base 3".',
            f"count={recipe_count()} names={[row['name'] for row in saved_rows]}",
        )
        middle_id = saved_rows[5]["id"] if len(saved_rows) > 5 else None
        saved_items = (
            window.conn.execute(
                "SELECT amount_unit FROM recipe_items WHERE recipe_id = ?",
                (middle_id,),
            ).fetchall()
            if middle_id is not None
            else []
        )
        check(
            "the saved grid points stay in percent",
            len(saved_items) > 0
            and all(row["amount_unit"] == "percent" for row in saved_items),
            str([row["amount_unit"] for row in saved_items]),
        )
        check(
            "every grid point is linked to the first corner",
            len(saved_rows) == 10
            and all(row["parent_recipe_id"] == recipe_1 for row in saved_rows),
            str([row["parent_recipe_id"] for row in saved_rows]),
        )
        check(
            "the save emits once, reports it, and closes the dialog",
            dialog.saved_count == 1
            and BoxRecorder.infos == [("Triaxial blend saved", "Saved 10 new recipe(s).")]
            and dialog.result() == QDialog.DialogCode.Accepted,
            f"saved={dialog.saved_count} infos={BoxRecorder.infos}",
        )
        expected_visible = sum(
            1 for recipe in list_recipes(window.conn) if "base" in recipe.name.lower()
        )
        current_item = window.recipe_list.currentItem()
        check(
            "the window keeps the filter, open recipe and status after a save",
            window.recipe_search.text() == "Base"
            and window.recipe_list.count() == expected_visible
            and window.current_recipe_id == selected_before
            and current_item is not None
            and current_item.data(Qt.ItemDataRole.UserRole) == selected_before
            and window.statusBar().currentMessage() == "Triaxial blend recipes saved.",
            f"filter={window.recipe_search.text()!r} list={window.recipe_list.count()} "
            f"expected={expected_visible} current={window.current_recipe_id}",
        )
        window.recipe_search.setText("")

        print("== repeating the same save ==")
        count_before = recipe_count()

        def repeat_save(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            generate_button(dialog).click()
            record_error(dialog)
            dialog.still_open = dialog.isVisible()

        dialog = run(repeat_save)
        check(
            "a repeat grid is refused before the confirmation",
            dialog.recorded_error[1]
            and "already exist" in dialog.recorded_error[0]
            and BoxRecorder.questions == []
            and recipe_count() == count_before
            and dialog.saved_count == 0
            and dialog.still_open,
            str(dialog.recorded_error),
        )

        print("== a grid save that fails ==")
        count_before = recipe_count()
        write_failures.clear()
        original_add = triaxial_dialog_module.add_recipes

        def fail_add(*_args, **_kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        triaxial_dialog_module.add_recipes = fail_add
        triaxial_dialog_module.report_write_failure = report_failure
        try:

            def save_failure(dialog):
                select_triple(dialog, recipe_1, recipe_2, recipe_alt)
                generate_button(dialog).click()

            dialog = run(
                save_failure, answers=[RealQMessageBox.StandardButton.Yes]
            )
        finally:
            triaxial_dialog_module.add_recipes = original_add
            triaxial_dialog_module.report_write_failure = original_report
        check(
            "a failed grid save is reported as all-or-nothing",
            len(write_failures) == 1
            and write_failures[0][0] == "Couldn't save the triaxial blend"
            and "disk I/O error" in write_failures[0][1]
            and "all-or-nothing" in write_failures[0][2],
            str(write_failures),
        )
        check(
            "a failed grid save adds nothing and does not close or signal",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.infos == []
            and dialog.result() != QDialog.DialogCode.Accepted,
            f"recipes={recipe_count()} saved={dialog.saved_count}",
        )

        print("== saving without recording lineage ==")
        count_before = recipe_count()
        write_failures.clear()
        original_parent = triaxial_dialog_module.set_recipe_parent

        def fail_parent(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        triaxial_dialog_module.set_recipe_parent = fail_parent
        triaxial_dialog_module.report_write_failure = report_failure
        try:

            def save_no_lineage(dialog):
                select_triple(dialog, recipe_1, recipe_2, recipe_alt)
                generate_button(dialog).click()

            dialog = run(
                save_no_lineage, answers=[RealQMessageBox.StandardButton.Yes]
            )
        finally:
            triaxial_dialog_module.set_recipe_parent = original_parent
            triaxial_dialog_module.report_write_failure = original_report
        unlinked = window.conn.execute(
            "SELECT id FROM recipes WHERE name LIKE 'Base 1/Base 2/Base 4%' "
            "AND parent_recipe_id IS NULL"
        ).fetchall()
        check(
            "a lineage failure is reported without claiming the save failed",
            len(write_failures) == 1
            and write_failures[0][0] == "Blend saved, but its lineage wasn't recorded"
            and "database is locked" in write_failures[0][1]
            and "only the parent link" in write_failures[0][2],
            str(write_failures),
        )
        check(
            "the grid still saves and the dialog still reports success",
            recipe_count() == count_before + 10
            and len(unlinked) == 10
            and dialog.saved_count == 1
            and BoxRecorder.infos == [("Triaxial blend saved", "Saved 10 new recipe(s).")]
            and dialog.result() == QDialog.DialogCode.Accepted,
            f"count={recipe_count()} unlinked={len(unlinked)}",
        )

        print("== closing without generating ==")
        count_before = recipe_count()

        def close_without_saving(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            box = dialog.findChild(QDialogButtonBox)
            box.button(QDialogButtonBox.StandardButton.Close).click()

        dialog = run(close_without_saving)
        check(
            "Close adds nothing and emits no save",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.questions == []
            and BoxRecorder.infos == [],
            f"recipes={recipe_count()} saved={dialog.saved_count}",
        )

        print("== Escape and the window close button ==")
        count_before = recipe_count()

        def escape_close(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
            dialog.closed = not dialog.isVisible()

        dialog = run(escape_close)
        check(
            "Escape closes the dialog without a save",
            dialog.closed
            and recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.questions == [],
            f"closed={dialog.closed} saved={dialog.saved_count}",
        )

        def window_close(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)
            dialog.close()
            dialog.closed = not dialog.isVisible()

        dialog = run(window_close)
        check(
            "the title-bar close rejects without a save",
            dialog.closed
            and recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.questions == [],
            f"closed={dialog.closed} saved={dialog.saved_count}",
        )

        def escape_confirmation(dialog):
            select_triple(dialog, recipe_1, recipe_2, recipe_3)

            def press_escape():
                modal = QApplication.activeModalWidget()
                if modal is not None:
                    QTest.keyClick(modal, Qt.Key.Key_Escape)

            QTimer.singleShot(50, press_escape)
            generate_button(dialog).click()
            dialog.still_open = dialog.isVisible()

        triaxial_dialog_module.QMessageBox = original_boxes
        try:
            dialog = run(escape_confirmation)
        finally:
            triaxial_dialog_module.QMessageBox = BoxRecorder
        check(
            "Escape at the save question means no and keeps the dialog open",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.infos == []
            and dialog.still_open,
            f"recipes={recipe_count()} saved={dialog.saved_count} open={dialog.still_open}",
        )
    finally:
        main_window_module.TriaxialDialog = original_dialog
        triaxial_dialog_module.QMessageBox = original_boxes
        triaxial_dialog_module.report_write_failure = original_report
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    return reporter.finish()


if __name__ == "__main__":
    sys.exit(main())
