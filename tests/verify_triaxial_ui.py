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

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, QTimer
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
    save_recipe,
)
from core.seed import seed_materials
from ui.main_window import MainWindow
from ui.settings import AppSettings
from ui.triaxial_dialog import TriaxialDialog

passed: list[str] = []
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


class BoxRecorder:
    StandardButton = RealQMessageBox.StandardButton
    questions: list[tuple[str, str]] = []
    infos: list[tuple[str, str]] = []
    answers: list = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.questions = []
        cls.infos = []
        cls.answers = list(answers or [])

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.No

    @classmethod
    def information(cls, _parent, title, text, *_args, **_kwargs):
        cls.infos.append((title, text))
        return cls.StandardButton.Ok


class RecordedTriaxialDialog(TriaxialDialog):
    """The real dialog; exec() queues the requested drive."""

    instances: list["RecordedTriaxialDialog"] = []
    driver = None

    def __init__(self, conn, cache, parent=None):
        super().__init__(conn, cache, parent)
        self.saved_count = 0
        self.blendsSaved.connect(self._count_save)
        RecordedTriaxialDialog.instances.append(self)

    def _count_save(self) -> None:
        self.saved_count += 1

    def exec(self) -> int:
        def drive() -> None:
            try:
                RecordedTriaxialDialog.driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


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

    def generate_button(dialog):
        return next(
            button
            for button in dialog.findChildren(QPushButton)
            if button.text().startswith("Generate")
        )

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

    button = next(
        (
            candidate
            for candidate in window.findChildren(QPushButton)
            if candidate.text() == "Triaxial Blend\u2026"
        ),
        None,
    )

    def finish() -> int:
        print()
        print(f"{len(passed)} passed, {len(failures)} failed")
        for name in failures:
            print(f"  FAILED: {name}")
        return 0 if not failures else 1

    def run(driver, answers=None) -> "RecordedTriaxialDialog | None":
        BoxRecorder.reset(answers)
        RecordedTriaxialDialog.driver = driver
        before = len(RecordedTriaxialDialog.instances)
        button.click()
        if len(RecordedTriaxialDialog.instances) == before:
            check("the Triaxial Blend button opens the dialog", False, "no dialog")
            return None
        return RecordedTriaxialDialog.instances[-1]

    try:
        check(
            "the sidebar offers the Triaxial Blend action",
            button is not None,
            str([b.text() for b in window.findChildren(QPushButton)]),
        )
        if button is None:
            return finish()

        print("== the Triaxial Blend button opens the dialog ==")
        dialog = run(lambda _dialog: None)
        check(
            "the real Triaxial Blend dialog opens",
            dialog is not None
            and dialog.windowTitle() == "Triaxial Blend"
            and dialog.combo_1.count() == 6
            and dialog.combo_2.count() == 6
            and dialog.combo_3.count() == 6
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
        check(
            "the window rebuilds its list and says the grid saved",
            window.recipe_list.count() == recipe_count()
            and window.statusBar().currentMessage() == "Triaxial blend recipes saved.",
            f"list={window.recipe_list.count()} recipes={recipe_count()} "
            f"status={window.statusBar().currentMessage()!r}",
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
                select_triple(dialog, recipe_1, recipe_2, recipe_3)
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
                select_triple(dialog, recipe_1, recipe_2, recipe_3)
                generate_button(dialog).click()

            dialog = run(
                save_no_lineage, answers=[RealQMessageBox.StandardButton.Yes]
            )
        finally:
            triaxial_dialog_module.set_recipe_parent = original_parent
            triaxial_dialog_module.report_write_failure = original_report
        unlinked = window.conn.execute(
            "SELECT id FROM recipes WHERE name LIKE 'Base 1/Base 2/Base 3%' "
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
    finally:
        main_window_module.TriaxialDialog = original_dialog
        triaxial_dialog_module.QMessageBox = original_boxes
        triaxial_dialog_module.report_write_failure = original_report
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    return finish()


if __name__ == "__main__":
    sys.exit(main())
