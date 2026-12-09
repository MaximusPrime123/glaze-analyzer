"""
The Materials Database tab as a user reaches it: open the tab, add a material
with its button, edit one from its row, and delete with both outcomes.

The cache, table and dialog bodies are real; only the add/edit dialog's
blocking exec() is stubbed (it still calls Qt's own), so the tab's buttons are
what start each operation. Each case selects the Materials Database side tab
first, then clicks the control the tab shows. What can go wrong here is the
tab not reaching the dialog, a save not refreshing the table, a delete that
should be blocked by a saved recipe, or an inventory row surviving its
material.

Run: python tests/verify_materials_browser_ui.py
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

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMessageBox as RealQMessageBox,
    QPushButton,
)

import ui.materials_browser as materials_browser_module
from ui_dialog_support import table_state
from core.database import init_db
from core.models import (
    Recipe,
    RecipeItem,
    add_recipe,
    get_material_by_name,
    upsert_inventory,
)
from core.seed import seed_materials
from ui.add_material_dialog import AddMaterialDialog
from ui.main_window import MainWindow
from ui.materials_browser import COL_COST, COL_DELETE, COL_EDIT, COL_NAME, COL_OXIDES
from ui.settings import AppSettings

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


def button_starting_with(widget, prefix: str):
    return next(
        (
            button
            for button in widget.findChildren(QPushButton)
            if button.text().startswith(prefix)
        ),
        None,
    )


class BoxRecorder:
    """Records the questions/warnings the browser would show modally."""

    StandardButton = RealQMessageBox.StandardButton
    questions: list[tuple[str, str]] = []
    answers: list = []
    warnings: list[tuple[str, str]] = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.questions = []
        cls.answers = list(answers or [])
        cls.warnings = []

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.Yes

    @classmethod
    def warning(cls, _parent, title, text, *_args, **_kwargs):
        cls.warnings.append((title, text))
        return cls.StandardButton.Ok


class RecordedAddDialog(AddMaterialDialog):
    """The real add/edit dialog; exec() queues the requested drive."""

    instances: list["RecordedAddDialog"] = []
    driver = None

    def __init__(
        self,
        cache,
        initial_name: str = "",
        existing_material=None,
        parent=None,
    ):
        super().__init__(cache, initial_name, existing_material, parent)
        self.requested_existing = existing_material
        RecordedAddDialog.instances.append(self)

    def exec(self) -> int:
        def drive() -> None:
            try:
                RecordedAddDialog.driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_materials_browser_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"

    conn = init_db(db_path)
    seed_materials(conn)
    custer = get_material_by_name(conn, "Custer Feldspar")
    epk = get_material_by_name(conn, "EPK Kaolin")
    add_recipe(
        conn,
        Recipe(
            id=None,
            name="Custer Test",
            items=[
                RecipeItem(
                    id=None,
                    recipe_id=0,
                    material_id=custer.id,
                    amount=100.0,
                )
            ],
        ),
    )
    upsert_inventory(conn, epk.id, 7.5, "lb")
    conn.close()

    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    browser = window.materials_browser
    original_dialog = materials_browser_module.AddMaterialDialog
    original_boxes = materials_browser_module.QMessageBox
    materials_browser_module.AddMaterialDialog = RecordedAddDialog
    materials_browser_module.QMessageBox = BoxRecorder

    def row_for(name: str) -> int:
        for row in range(browser.table.rowCount()):
            item = browser.table.item(row, COL_NAME)
            if item is not None and item.text() == name:
                return row
        return -1

    def open_dialog(action) -> "RecordedAddDialog | None":
        before = len(RecordedAddDialog.instances)
        action()
        if len(RecordedAddDialog.instances) == before:
            check("the tab opened the material dialog", False, "no dialog was created")
            return None
        return RecordedAddDialog.instances[-1]

    try:
        print("== the Materials tab ==")
        tab_index = window.side_tabs.indexOf(browser)
        window.side_tabs.setCurrentIndex(tab_index)
        tab_text = window.side_tabs.tabText(tab_index) if tab_index >= 0 else ""
        check(
            "the side tabs offer the Materials Database tab",
            tab_index >= 0
            and tab_text == "Materials Database"
            and window.side_tabs.currentWidget() is browser,
            f"index={tab_index} tab={tab_text!r}",
        )
        check(
            "the tab lists every cached material",
            browser.table.rowCount() == len(window.cache.materials)
            and browser.count_label.text() == f"{len(window.cache.materials)} materials",
            f"rows={browser.table.rowCount()} "
            f"cache={len(window.cache.materials)} label={browser.count_label.text()!r}",
        )
        browser_layout = table_state(browser.table)
        check(
            "the materials table keeps one-line rows with every cell readable",
            browser.table.rowCount() > 0
            and len(browser_layout["row_heights"]) == 1
            and not browser.table.wordWrap()
            and browser_layout["cells"] == browser.table.rowCount() * 5
            and browser_layout["tooltips"],
            str(browser_layout),
        )

        print("== adding a material from the tab ==")
        add_button = button_starting_with(browser, "+ Add material")
        every_row_has_actions = all(
            browser.table.cellWidget(row, COL_EDIT) is not None
            and browser.table.cellWidget(row, COL_DELETE) is not None
            for row in range(browser.table.rowCount())
        )
        check(
            "the tab offers its Add, Edit and Delete actions",
            add_button is not None and every_row_has_actions,
            f"add={add_button is not None} row_actions={every_row_has_actions}",
        )

        def add(dialog):
            dialog.name_edit.setText("Test Ball Clay")
            dialog.category_combo.setCurrentText("clay")
            dialog._on_accept()

        RecordedAddDialog.driver = add
        dialog = open_dialog(add_button.click) if add_button is not None else None
        if dialog is not None:
            check(
                "the Add button opens a blank material dialog",
                dialog.windowTitle() == "Add New Material"
                and dialog.requested_existing is None,
                f"title={dialog.windowTitle()!r} "
                f"existing={dialog.requested_existing!r}",
            )
            added = get_material_by_name(window.conn, "Test Ball Clay")
            cached_added = (
                window.cache.by_id(added.id) if added is not None else None
            )
            check(
                "saving in that dialog stores the material",
                dialog.created_material is not None
                and added is not None
                and added.category == "clay",
                f"created={dialog.created_material!r}",
            )
            row = row_for("Test Ball Clay")
            check(
                "the new material appears in the tab without reopening it",
                row >= 0
                and cached_added is not None
                and cached_added.name == "Test Ball Clay"
                and browser.table.item(row, COL_OXIDES).text() == "\u2014 none entered"
                and browser.table.item(row, COL_COST).text() == "\u2014"
                and browser.count_label.text()
                == f"{len(window.cache.materials)} materials",
                f"row={row} label={browser.count_label.text()!r}",
            )

        print("== editing a material from its row ==")
        grolleg = get_material_by_name(window.conn, "Grolleg Kaolin")
        grolleg_id = grolleg.id if grolleg is not None else None
        edit_row = row_for("Grolleg Kaolin")
        edit_button = (
            browser.table.cellWidget(edit_row, COL_EDIT) if edit_row >= 0 else None
        )

        def edit(dialog):
            dialog.name_edit.setText("Grolleg Kaolin (edited)")
            dialog._on_accept()

        RecordedAddDialog.driver = edit
        dialog = open_dialog(edit_button.click) if edit_button is not None else None
        if dialog is not None:
            check(
                "the row's Edit button opens that material",
                dialog.windowTitle() == "Edit Material"
                and dialog.requested_existing is not None
                and dialog.requested_existing.id == grolleg_id,
                f"title={dialog.windowTitle()!r} "
                f"existing={getattr(dialog.requested_existing, 'name', None)!r}",
            )
            renamed = get_material_by_name(window.conn, "Grolleg Kaolin (edited)")
            check(
                "saving the edit stores the new name",
                dialog.created_material is not None
                and renamed is not None
                and renamed.id == grolleg_id
                and get_material_by_name(window.conn, "Grolleg Kaolin") is None,
                f"created={dialog.created_material!r}",
            )
            cached_edited = (
                window.cache.by_id(grolleg_id) if grolleg_id is not None else None
            )
            check(
                "the edited name replaces the row's old name",
                row_for("Grolleg Kaolin (edited)") >= 0
                and row_for("Grolleg Kaolin") < 0
                and cached_edited is not None
                and cached_edited.name == "Grolleg Kaolin (edited)",
                f"rows={browser.table.rowCount()}",
            )

        print("== deleting a material a recipe uses ==")
        BoxRecorder.reset()
        custer_row = row_for("Custer Feldspar")
        custer_delete = (
            browser.table.cellWidget(custer_row, COL_DELETE)
            if custer_row >= 0
            else None
        )
        if custer_delete is not None:
            custer_delete.click()
        check(
            "a material used in a saved recipe is not deleted",
            len(BoxRecorder.warnings) == 1
            and BoxRecorder.warnings[0][0] == "Can't delete"
            and '"Custer Feldspar" is used in 1 saved recipe(s): Custer Test'
            in BoxRecorder.warnings[0][1]
            and BoxRecorder.questions == []
            and get_material_by_name(window.conn, "Custer Feldspar") is not None
            and row_for("Custer Feldspar") >= 0,
            str(BoxRecorder.warnings),
        )

        print("== deleting a material tracked in inventory ==")
        BoxRecorder.reset(answers=[RealQMessageBox.StandardButton.Yes])
        epk_row = row_for("EPK Kaolin")
        epk_delete = (
            browser.table.cellWidget(epk_row, COL_DELETE) if epk_row >= 0 else None
        )
        if epk_delete is not None:
            epk_delete.click()
        check(
            "the delete question names the inventory it will remove",
            len(BoxRecorder.questions) == 1
            and BoxRecorder.questions[0][0] == "Delete material"
            and BoxRecorder.questions[0][1]
            == 'Delete "EPK Kaolin"? This cannot be undone.'
            "\n\nThis will also remove it from your inventory (7.5 lb on hand).",
            str(BoxRecorder.questions),
        )
        # Query the table itself: get_inventory_item() joins materials, so an
        # orphaned inventory row would look absent through it.
        leftover_inventory = window.conn.execute(
            "SELECT 1 FROM inventory WHERE material_id = ?", (epk.id,)
        ).fetchone()
        check(
            "confirming removes the material and its inventory row",
            get_material_by_name(window.conn, "EPK Kaolin") is None
            and leftover_inventory is None
            and window.cache.by_id(epk.id) is None
            and row_for("EPK Kaolin") < 0
            and browser.table.rowCount() == len(window.cache.materials),
            f"rows={browser.table.rowCount()} cache={len(window.cache.materials)}",
        )

        print("== a delete that fails ==")
        BoxRecorder.reset(answers=[RealQMessageBox.StandardButton.Yes])
        whiting_row = row_for("Whiting")
        whiting_delete = (
            browser.table.cellWidget(whiting_row, COL_DELETE)
            if whiting_row >= 0
            else None
        )
        original_delete = materials_browser_module.delete_material

        def fail_delete(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        materials_browser_module.delete_material = fail_delete
        try:
            if whiting_delete is not None:
                whiting_delete.click()
        finally:
            materials_browser_module.delete_material = original_delete
        check(
            "a failed delete is reported and keeps the material",
            len(BoxRecorder.questions) == 1
            and len(BoxRecorder.warnings) == 1
            and BoxRecorder.warnings[0][0] == "Could not delete"
            and 'Could not delete "Whiting": database is locked'
            in BoxRecorder.warnings[0][1]
            and get_material_by_name(window.conn, "Whiting") is not None
            and row_for("Whiting") >= 0,
            str(BoxRecorder.warnings),
        )

        print("== declining a delete ==")
        BoxRecorder.reset(answers=[RealQMessageBox.StandardButton.No])
        silica_row = row_for("Silica")
        silica_delete = (
            browser.table.cellWidget(silica_row, COL_DELETE)
            if silica_row >= 0
            else None
        )
        if silica_delete is not None:
            silica_delete.click()
        check(
            "declining the question keeps the material",
            len(BoxRecorder.questions) == 1
            and BoxRecorder.questions[0][1]
            == 'Delete "Silica"? This cannot be undone.'
            and get_material_by_name(window.conn, "Silica") is not None
            and row_for("Silica") >= 0,
            str(BoxRecorder.questions),
        )
    finally:
        materials_browser_module.AddMaterialDialog = original_dialog
        materials_browser_module.QMessageBox = original_boxes
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
