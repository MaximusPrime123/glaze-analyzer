"""
The Line Blend dialog as a user reaches it: the sidebar's Line Blend button,
two recipe pickers, the preview, Generate & Save, and Close.

core.blends has its own suite for the ratio math. What can go wrong here is the
path around it: a same-recipe or gram-unit selection not explaining itself, the
endpoint toggle not changing the series, a declined confirmation still saving,
a lineage failure losing the saved recipes, or Close adding a blend. Each case
clicks the real sidebar button; only the dialog's blocking exec() is stubbed
(it still calls Qt's own), so the driver can work its controls.

Run: python tests/verify_line_blend_ui.py
"""

from __future__ import annotations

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

import ui.line_blend_dialog as line_blend_dialog_module
import ui.main_window as main_window_module
from core.database import init_db
from core.models import (
    Recipe,
    add_recipe,
    get_material_by_name,
    list_recipes,
    save_recipe,
)
from core.seed import seed_materials
from ui.line_blend_dialog import LineBlendDialog
from ui.main_window import MainWindow
from ui.settings import AppSettings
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


class RecordedLineBlendDialog(RecordedDialogMixin, LineBlendDialog):
    """The real dialog; exec() queues the requested drive."""

    instances: list["RecordedLineBlendDialog"] = []
    driver = None


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_line_blend_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"

    conn = init_db(db_path)
    seed_materials(conn)
    silica = get_material_by_name(conn, "Silica")
    epk = get_material_by_name(conn, "EPK Kaolin")
    custer = get_material_by_name(conn, "Custer Feldspar")
    whiting = get_material_by_name(conn, "Whiting")
    recipe_a = save_recipe(
        conn,
        Recipe(id=None, name="Base A"),
        [(silica.id, 50.0, "percent", False), (epk.id, 50.0, "percent", False)],
    )
    recipe_b = save_recipe(
        conn,
        Recipe(id=None, name="Base B"),
        [(custer.id, 60.0, "percent", False), (whiting.id, 40.0, "percent", False)],
    )
    recipe_alt = save_recipe(
        conn,
        Recipe(id=None, name="Base C"),
        [(silica.id, 30.0, "percent", False), (custer.id, 70.0, "percent", False)],
    )
    doomed_recipe = save_recipe(
        conn,
        Recipe(id=None, name="Doomed Recipe"),
        [(silica.id, 100.0, "percent", False)],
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
    original_dialog = main_window_module.LineBlendDialog
    original_boxes = line_blend_dialog_module.QMessageBox
    original_report = line_blend_dialog_module.report_write_failure
    main_window_module.LineBlendDialog = RecordedLineBlendDialog
    line_blend_dialog_module.QMessageBox = BoxRecorder
    write_failures: list[tuple[str, str, str]] = []

    def report_failure(_parent, title, exc, **kwargs):
        write_failures.append((title, str(exc), kwargs.get("summary", "")))

    def recipe_count() -> int:
        return window.conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]

    generate_button = find_generate_button

    def choose(dialog, combo, recipe_id: int) -> None:
        index = combo.findData(recipe_id)
        combo.setCurrentIndex(index)

    button = find_sidebar_button(window, "Line Blend\u2026")

    def run(driver, answers=None) -> "RecordedLineBlendDialog | None":
        dialog = run_dialog(button, RecordedLineBlendDialog, driver, answers)
        if dialog is None:
            check("the Line Blend button opens the dialog", False, "no dialog")
        return dialog

    def select_pair(dialog, first_id: int, second_id: int) -> None:
        choose(dialog, dialog.combo_a, first_id)
        choose(dialog, dialog.combo_b, second_id)

    try:
        check(
            "the sidebar offers the Line Blend action",
            button is not None,
            str([b.text() for b in window.findChildren(QPushButton)]),
        )

        if button is None:
            return reporter.finish()

        print("== the Line Blend button opens the dialog ==")
        dialog = run(lambda _dialog: None)
        check(
            "the real Line Blend dialog opens",
            dialog is not None
            and dialog.windowTitle() == "Line Blend"
            and dialog.combo_a.count() == 7
            and dialog.combo_b.count() == 7
            and dialog.table.rowCount() == 0,
            f"title={getattr(dialog, 'windowTitle', lambda: None)()!r}",
        )

        print("== selections that cannot blend ==")
        count_before = recipe_count()

        def no_selection(dialog):
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )

        dialog = run(no_selection)
        check(
            "Generate with no recipes asks for a selection",
            dialog.recorded_error
            == ("Select two recipes to blend first.", True)
            and dialog.table.rowCount() == 0
            and BoxRecorder.questions == [],
            str(dialog.recorded_error),
        )

        def same_recipe(dialog):
            select_pair(dialog, recipe_a, recipe_a)
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )

        dialog = run(same_recipe)
        check(
            "the same recipe twice is refused",
            dialog.recorded_error
            == ("Pick two different recipes to blend.", True)
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def gram_recipe(dialog):
            select_pair(dialog, recipe_a, grams_recipe)
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )

        dialog = run(gram_recipe)
        check(
            "a gram-unit recipe is refused by name",
            dialog.recorded_error[1]
            and '"Gram Recipe" has amount(s) in grams -- only Percent-unit '
            "recipes can be blended." in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def gram_recipe_in_slot_a(dialog):
            select_pair(dialog, grams_recipe, recipe_a)
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )

        dialog = run(gram_recipe_in_slot_a)
        check(
            "a gram-unit recipe in the first slot is refused too",
            dialog.recorded_error[1]
            and '"Gram Recipe" has amount(s) in grams' in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )

        def empty_recipe_selection(dialog):
            select_pair(dialog, recipe_a, empty_recipe)
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )

        dialog = run(empty_recipe_selection)
        check(
            "a recipe with no materials is refused by name",
            dialog.recorded_error[1]
            and '"Empty Recipe" has no materials to blend.'
            in dialog.recorded_error[0]
            and dialog.table.rowCount() == 0,
            str(dialog.recorded_error),
        )
        check(
            "no refused selection writes a recipe",
            recipe_count() == count_before,
            str(recipe_count()),
        )

        def stale_selection(dialog):
            select_pair(dialog, recipe_a, doomed_recipe)
            window.conn.execute(
                "DELETE FROM recipes WHERE id = ?", (doomed_recipe,)
            )
            window.conn.commit()
            dialog.count_after_delete = recipe_count()
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )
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

        print("== preview and endpoints ==")

        def preview(dialog):
            select_pair(dialog, recipe_a, recipe_b)

        dialog = run(preview)
        check(
            "two percent recipes preview five blend steps",
            dialog.table.rowCount() == 5
            and dialog.table.item(0, 0).text() == "100/0"
            and dialog.table.item(4, 0).text() == "0/100"
            and dialog.table.item(2, 1).text() not in ("", "\u2014")
            and dialog.error_label.isHidden(),
            f"rows={dialog.table.rowCount()}",
        )

        def without_endpoints(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            dialog.include_endpoints_check.setChecked(False)

        dialog = run(without_endpoints)
        check(
            "unchecking endpoints previews only the interior ratios",
            dialog.table.rowCount() == 3
            and dialog.table.item(0, 0).text() == "75/25"
            and dialog.table.item(2, 0).text() == "25/75",
            f"rows={dialog.table.rowCount()}",
        )

        def compact_rows(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            QApplication.processEvents()
            table = dialog.table
            row_heights = {table.rowHeight(row) for row in range(table.rowCount())}
            cells = [
                table.item(row, column)
                for row in range(table.rowCount())
                for column in range(table.columnCount())
            ]
            dialog.row_fit = {
                "row_heights": sorted(row_heights),
                "visible_rows": table.viewport().height() // max(min(row_heights), 1),
                "cells": len(cells),
                # Single-line rows can elide, so a cell whose tooltip isn't its
                # text would be hiding a value the user can't hover to read.
                "tooltips": all(
                    cell is not None and cell.toolTip() == cell.text()
                    for cell in cells
                ),
                "widths": [
                    table.columnWidth(column)
                    for column in range(table.columnCount())
                ],
            }

        dialog = run(compact_rows)
        check(
            "the five-step preview uses compact single-line tooltipped rows",
            len(dialog.row_fit["row_heights"]) == 1
            and dialog.row_fit["visible_rows"] >= 5
            and dialog.row_fit["cells"] == 20
            and dialog.row_fit["tooltips"],
            str(dialog.row_fit),
        )

        def tallest_series(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            dialog.steps_spin.setValue(11)
            QApplication.processEvents()
            table = dialog.table
            scrollbar = table.verticalScrollBar()
            generate = generate_button(dialog)
            close = dialog.findChild(QDialogButtonBox).button(
                QDialogButtonBox.StandardButton.Close
            )

            def buttons_inside() -> bool:
                return (
                    generate.isVisible()
                    and close.isVisible()
                    and generate.mapTo(dialog, generate.rect().bottomRight()).y()
                    < dialog.height()
                    and close.mapTo(dialog, close.rect().bottomRight()).y()
                    < dialog.height()
                )

            row_heights = [table.rowHeight(row) for row in range(table.rowCount())]
            at_default = {
                "dialog": (dialog.width(), dialog.height()),
                "points": table.rowCount(),
                "row_heights": sorted(set(row_heights)),
                "rows_fit": sum(row_heights) <= table.viewport().height(),
                "scroll_max": scrollbar.maximum(),
                "buttons_inside": buttons_inside(),
            }

            # Squeeze to the smallest size the layout allows, so the same
            # series has to scroll rather than clip.
            dialog.resize(560, dialog.minimumSizeHint().height())
            QApplication.processEvents()
            last = table.rowCount() - 1
            scrollbar.setValue(scrollbar.maximum())
            QApplication.processEvents()
            squeezed = {
                "dialog": (dialog.width(), dialog.height()),
                "viewport": table.viewport().height(),
                "scroll_visible": scrollbar.isVisible(),
                "scroll_max": scrollbar.maximum(),
                # After scrolling to the end, the last row has to sit inside
                # the viewport -- a row below it would be clipped for good.
                "last_row_bottom": table.rowViewportPosition(last)
                + table.rowHeight(last),
                "buttons_inside": buttons_inside(),
            }
            dialog.tallest_state = {"default": at_default, "squeezed": squeezed}

        dialog = run(tallest_series)
        check(
            "the 11-step series fits at the default size and scrolls unclipped "
            "when squeezed",
            dialog.tallest_state["default"]["points"] == 11
            and len(dialog.tallest_state["default"]["row_heights"]) == 1
            and dialog.tallest_state["default"]["rows_fit"]
            and dialog.tallest_state["default"]["buttons_inside"]
            and dialog.tallest_state["squeezed"]["scroll_visible"]
            and dialog.tallest_state["squeezed"]["scroll_max"] > 0
            and dialog.tallest_state["squeezed"]["last_row_bottom"]
            <= dialog.tallest_state["squeezed"]["viewport"]
            and dialog.tallest_state["squeezed"]["buttons_inside"],
            str(dialog.tallest_state),
        )

        def missing_cache(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            original_as_dict = dialog._cache.as_dict
            dialog._cache.as_dict = lambda: {}
            dialog._update_preview()
            dialog.snapshot_cells = [
                dialog.table.item(row, column).text()
                for row in range(dialog.table.rowCount())
                for column in (1, 2, 3)
            ]
            dialog._cache.as_dict = original_as_dict

        dialog = run(missing_cache)
        check(
            "a stale cache shows dashes instead of crashing the preview",
            len(dialog.snapshot_cells) == 15
            and set(dialog.snapshot_cells) == {"\u2014"},
            str(set(dialog.snapshot_cells)),
        )

        print("== keyboard reachability ==")
        count_before = recipe_count()

        def keyboard_save(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            generate = generate_button(dialog)
            reached = False
            widget = dialog.combo_a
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
            select_pair(dialog, recipe_a, recipe_b)
            generate_button(dialog).click()
            dialog.still_open_after_decline = dialog.isVisible()

        dialog = run(decline, answers=[RealQMessageBox.StandardButton.No])
        check(
            "the save question names both parents and the step count",
            len(BoxRecorder.questions) == 1
            and BoxRecorder.questions[0][0] == "Generate line blend"
            and 'Save 5 new recipe(s) blending "Base A" and "Base B"?'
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

        print("== saving a line blend ==")

        window.open_recipe_by_id(recipe_a)
        window.recipe_search.setText("Base")
        selected_before = window.current_recipe_id

        def save(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            generate_button(dialog).click()

        dialog = run(save, answers=[RealQMessageBox.StandardButton.Yes])
        saved_rows = window.conn.execute(
            "SELECT id, name, notes, parent_recipe_id FROM recipes "
            "WHERE name LIKE 'Base A / Base B%' ORDER BY id"
        ).fetchall()
        check(
            "a confirmed save adds every blend recipe",
            recipe_count() == count_before + 5
            and len(saved_rows) == 5
            and saved_rows[0]["notes"]
            == 'Line blend: 100% "Base A" + 0% "Base B".'
            and saved_rows[-1]["notes"]
            == 'Line blend: 0% "Base A" + 100% "Base B".',
            f"count={recipe_count()} names={[row['name'] for row in saved_rows]}",
        )
        middle_id = saved_rows[2]["id"] if len(saved_rows) > 2 else None
        saved_items = (
            window.conn.execute(
                "SELECT amount_unit FROM recipe_items WHERE recipe_id = ?",
                (middle_id,),
            ).fetchall()
            if middle_id is not None
            else []
        )
        check(
            "the saved blend rows stay in percent",
            len(saved_items) > 0
            and all(row["amount_unit"] == "percent" for row in saved_items),
            str([row["amount_unit"] for row in saved_items]),
        )
        check(
            "every saved blend is linked to the first parent",
            all(row["parent_recipe_id"] == recipe_a for row in saved_rows),
            str([row["parent_recipe_id"] for row in saved_rows]),
        )
        check(
            "the save emits once, reports it, and closes the dialog",
            dialog.saved_count == 1
            and BoxRecorder.infos == [("Line blend saved", "Saved 5 new recipe(s).")]
            and dialog.result() == QDialog.DialogCode.Accepted,
            f"saved={dialog.saved_count} infos={BoxRecorder.infos}",
        )
        expected_visible = sum(
            1 for recipe in list_recipes(window.conn) if "base" in recipe.name.lower()
        )
        current_item = window.recipe_list.currentItem()
        check(
            "the window keeps the search filter and open recipe after a save",
            window.recipe_search.text() == "Base"
            and window.recipe_list.count() == expected_visible
            and window.current_recipe_id == selected_before
            and current_item is not None
            and current_item.data(Qt.ItemDataRole.UserRole) == selected_before,
            f"filter={window.recipe_search.text()!r} list={window.recipe_list.count()} "
            f"expected={expected_visible} current={window.current_recipe_id}",
        )
        window.recipe_search.setText("")

        print("== repeating the same save ==")
        count_before = recipe_count()

        def repeat_save(dialog):
            select_pair(dialog, recipe_a, recipe_b)
            generate_button(dialog).click()
            dialog.recorded_error = (
                dialog.error_label.text(),
                dialog.error_label.isVisible(),
            )
            dialog.still_open = dialog.isVisible()

        dialog = run(repeat_save)
        check(
            "a repeat blend is refused before the confirmation",
            dialog.recorded_error[1]
            and "already exist" in dialog.recorded_error[0]
            and BoxRecorder.questions == []
            and recipe_count() == count_before
            and dialog.saved_count == 0
            and dialog.still_open,
            str(dialog.recorded_error),
        )

        print("== a batch save that fails ==")
        count_before = recipe_count()
        write_failures.clear()
        original_add = line_blend_dialog_module.add_recipes

        def fail_add(*_args, **_kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        line_blend_dialog_module.add_recipes = fail_add
        line_blend_dialog_module.report_write_failure = report_failure
        try:

            def save_failure(dialog):
                select_pair(dialog, recipe_a, recipe_alt)
                generate_button(dialog).click()

            dialog = run(
                save_failure, answers=[RealQMessageBox.StandardButton.Yes]
            )
        finally:
            line_blend_dialog_module.add_recipes = original_add
            line_blend_dialog_module.report_write_failure = original_report
        check(
            "a failed batch save is reported as all-or-nothing",
            len(write_failures) == 1
            and write_failures[0][0] == "Couldn't save the line blend"
            and "disk I/O error" in write_failures[0][1]
            and "all-or-nothing" in write_failures[0][2],
            str(write_failures),
        )
        check(
            "a failed batch save adds nothing and does not close or signal",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.infos == []
            and dialog.result() != QDialog.DialogCode.Accepted,
            f"recipes={recipe_count()} saved={dialog.saved_count}",
        )

        print("== saving without recording lineage ==")
        count_before = recipe_count()
        write_failures.clear()
        original_parent = line_blend_dialog_module.set_recipe_parent

        def fail_parent(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        line_blend_dialog_module.set_recipe_parent = fail_parent
        line_blend_dialog_module.report_write_failure = report_failure
        try:

            def save_no_lineage(dialog):
                select_pair(dialog, recipe_a, recipe_alt)
                generate_button(dialog).click()

            dialog = run(
                save_no_lineage, answers=[RealQMessageBox.StandardButton.Yes]
            )
        finally:
            line_blend_dialog_module.set_recipe_parent = original_parent
            line_blend_dialog_module.report_write_failure = original_report
        unlinked = window.conn.execute(
            "SELECT id, parent_recipe_id FROM recipes "
            "WHERE name LIKE 'Base A / Base C%' AND parent_recipe_id IS NULL"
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
            "the recipes still save and the dialog still reports success",
            recipe_count() == count_before + 5
            and len(unlinked) == 5
            and dialog.saved_count == 1
            and BoxRecorder.infos == [("Line blend saved", "Saved 5 new recipe(s).")]
            and dialog.result() == QDialog.DialogCode.Accepted,
            f"count={recipe_count()} unlinked={len(unlinked)}",
        )

        print("== closing without generating ==")
        count_before = recipe_count()

        def close_without_saving(dialog):
            select_pair(dialog, recipe_a, recipe_b)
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
            select_pair(dialog, recipe_a, recipe_b)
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
            select_pair(dialog, recipe_a, recipe_b)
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
            select_pair(dialog, recipe_a, recipe_b)

            def press_escape():
                modal = QApplication.activeModalWidget()
                if modal is not None:
                    QTest.keyClick(modal, Qt.Key.Key_Escape)

            QTimer.singleShot(50, press_escape)
            generate_button(dialog).click()
            dialog.still_open = dialog.isVisible()

        line_blend_dialog_module.QMessageBox = original_boxes
        try:
            dialog = run(escape_confirmation)
        finally:
            line_blend_dialog_module.QMessageBox = BoxRecorder
        check(
            "Escape at the save question means no and keeps the dialog open",
            recipe_count() == count_before
            and dialog.saved_count == 0
            and BoxRecorder.infos == []
            and dialog.still_open,
            f"recipes={recipe_count()} saved={dialog.saved_count} open={dialog.still_open}",
        )
    finally:
        main_window_module.LineBlendDialog = original_dialog
        line_blend_dialog_module.QMessageBox = original_boxes
        line_blend_dialog_module.report_write_failure = original_report
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    return reporter.finish()


if __name__ == "__main__":
    sys.exit(main())
