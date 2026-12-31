"""
UI wiring the pure-logic suites can't reach, verified offscreen: every
save/delete path reports a failed write through
ui.error_reporting.report_write_failure instead of letting the exception escape
into the Qt event loop; MainWindow debounces the editor's recipeChanged signal
instead of recomputing chemistry on every keystroke; edits are not thrown away
when switching recipes, starting a new one or closing the window; and the
backup/restore menu actions write a usable copy and rebuild the window after a
restore.

No display needed: QT_QPA_PLATFORM is forced to "offscreen" before PySide6 is
imported, and QMessageBox is replaced by a recorder, so nothing blocks on a
modal dialog. Every handler is driven into its failure branch by pointing the
model function it calls at one that raises -- the handlers, their `except`
clauses and the dialog text are the real thing.

Run: python tests/verify_ui_write_handlers.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox as RealQMessageBox

from core import recipe_files
from core.backup import inspect_backup, list_backups
from core.database import get_connection
from ui_dialog_support import table_state
from core.models import (
    ClayBody,
    FiringTest,
    Material,
    Recipe,
    RecipeItem,
    add_clay_body,
    add_firing_test,
    add_material,
    add_recipe,
    apply_tag,
    get_firing_test,
    get_material,
    get_material_by_name,
    get_recipe,
    list_clay_bodies,
    list_firing_tests,
    list_inventory,
    list_recipes,
    remove_tag_from_recipes,
    save_recipe,
    set_recipe_hero_photo,
    upsert_inventory,
)
from ui.materials_cache import MaterialsCache
from ui.unit_conversion import convert

import ui.add_material_dialog as add_material_dialog
import ui.clay_bodies_screen as clay_bodies_screen
import ui.clay_body_dialog as clay_body_dialog
import ui.error_reporting as error_reporting
import ui.firing_history_panel as firing_history_panel
import ui.firing_test_dialog as firing_test_dialog
import ui.inventory_panel as inventory_panel
import ui.inventory_screen as inventory_screen
import ui.line_blend_dialog as line_blend_dialog
import ui.main_window as main_window
import ui.material_merge_dialog as material_merge_dialog
import ui.receive_stock_dialog as receive_stock_dialog
import ui.revision_history_dialog as revision_history_dialog
import ui.tag_manager_dialog as tag_manager_dialog
import ui.recipe_editor as recipe_editor
import ui.triaxial_dialog as triaxial_dialog

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


# =======================================================================
# Test doubles
# =======================================================================

class FakeMessageBox:
    """Records boxes instead of showing them; answers confirmations with Yes.

    Swapped in for QMessageBox wherever a handler could open one, so a handler
    can't block on a modal dialog and a box it shows is recorded rather than
    drawn. Severity/title/text are kept verbatim, so checks can assert on what
    the user would actually read.
    """

    StandardButton = RealQMessageBox.StandardButton
    boxes: list[tuple[str, str, str]] = []

    @classmethod
    def critical(cls, _parent, title, text, *_a, **_k):
        cls.boxes.append(("critical", title, text))

    @classmethod
    def warning(cls, _parent, title, text, *_a, **_k):
        cls.boxes.append(("warning", title, text))

    @classmethod
    def information(cls, _parent, title, text, *_a, **_k):
        cls.boxes.append(("information", title, text))

    @classmethod
    def question(cls, *_a, **_k):
        return RealQMessageBox.StandardButton.Yes

    @classmethod
    def reset(cls):
        cls.boxes.clear()

    @classmethod
    def last(cls) -> tuple[str, str, str]:
        return cls.boxes[-1] if cls.boxes else ("", "", "")


_MISSING = object()
_PATCHES: list[tuple[object, str, object]] = []


def patch(obj, name: str, value) -> None:
    """Set obj.name = value, remembering the original for restore_all().

    Unlike setattr this also handles a module that does not currently define
    the attribute -- a dialog that only reports through the helper no longer
    imports QMessageBox, but the same loop should keep covering it if it ever
    opens a box directly again.
    """
    original = getattr(obj, name, _MISSING)
    _PATCHES.append((obj, name, original))
    setattr(obj, name, value)


def restore_all() -> None:
    for obj, name, original in reversed(_PATCHES):
        if original is _MISSING:
            delattr(obj, name)
        else:
            setattr(obj, name, original)
    _PATCHES.clear()


def raising(factory):
    """A stand-in for a model function that always fails."""
    return lambda *_a, **_k: (_ for _ in ()).throw(factory())


def escaped_by(fn):
    """Run fn; return the exception it leaked, or None (the expected case)."""
    try:
        fn()
        return None
    except Exception as exc:  # noqa: BLE001 - leaking is exactly what we test for
        return exc


def check_write_failure(
    name: str, action, title: str, body: str | tuple[str, ...]
) -> tuple[str, str, str]:
    """`action` must fail cleanly and report through one critical box.

    Both halves of the contract every write handler shares, in one check: the
    exception must not escape, the box severity and title must match, and the
    text must be `body` -- either the exact expected string (handlers that pass
    only the reason) or a tuple of fragments that must all appear (handlers
    that compose a summary with the reason). Returns the box for the caller's
    own state checks.
    """
    FakeMessageBox.reset()
    leaked = escaped_by(action)
    box = FakeMessageBox.last()
    if isinstance(body, str):
        body_ok, problem = box[2] == body, f"body={box[2]!r} != {body!r}"
    else:
        missing = [fragment for fragment in body if fragment not in box[2]]
        body_ok, problem = not missing, f"body={box[2]!r} missing={missing}"
    check(
        f"{name} fails cleanly and reports {title!r}",
        leaked is None and box[0] == "critical" and box[1] == title and body_ok,
        f"leaked={leaked!r} box={box} {problem}",
    )
    return box


class StubEditor:
    """Stands in for RecipeEditor in the main-window save/delete checks.

    Only the members those two handlers touch; a handler that starts needing
    more will fail loudly here rather than silently using a real widget.
    """

    def __init__(self):
        self.items: list[tuple[int, float, str, bool]] = []
        self.name_edit = types.SimpleNamespace(text=lambda: "Base")
        self.modified = False

    def confirm_and_get_errors(self):
        return None

    def to_recipe(self, existing_id=None):
        return Recipe(id=existing_id, name="Nope", target_cone="cone 6", notes="", items=[])

    def db_items(self):
        return list(self.items)

    def dry_material_sg_value(self):
        return None

    def is_modified(self):
        return self.modified

    def mark_clean(self):
        self.modified = False


# =======================================================================
# Suite
# =======================================================================

def run() -> bool:
    tmpdir = Path(tempfile.mkdtemp(prefix="glaze_ui_handlers_"))
    db_path = tmpdir / "ui.db"

    conn = get_connection(db_path)
    custer = add_material(conn, Material(id=None, name="Custer Feldspar"))
    silica = add_material(conn, Material(id=None, name="Silica"))
    whiting = add_material(conn, Material(id=None, name="Whiting"))
    rid = add_recipe(
        conn,
        Recipe(
            id=None,
            name="Base",
            target_cone="cone 6",
            notes="",
            items=[
                RecipeItem(
                    id=None,
                    recipe_id=0,
                    material_id=custer,
                    amount=100.0,
                    amount_unit="percent",
                    is_addition=False,
                )
            ],
        ),
    )
    firing_test_id = add_firing_test(
        conn, FiringTest(id=None, recipe_id=rid, date_fired="2026-01-01", photo_paths=[])
    )
    upsert_inventory(conn, custer, 5.0, "lb", None)
    clay_body_id = add_clay_body(conn, ClayBody(id=None, name="B-Mix 5"))

    _app = QApplication.instance() or QApplication([])
    cache = MaterialsCache(conn)
    # MainWindow owns its own sqlite connection and Windows refuses to delete a
    # file that is still open, so every window is closed before cleanup.
    windows: list = []

    try:
        for module in (
            error_reporting,
            main_window,
            recipe_editor,
            line_blend_dialog,
            triaxial_dialog,
            firing_test_dialog,
            firing_history_panel,
            inventory_screen,
            inventory_panel,
            receive_stock_dialog,
            revision_history_dialog,
            clay_body_dialog,
            clay_bodies_screen,
            add_material_dialog,
        ):
            patch(module, "QMessageBox", FakeMessageBox)

        # ===============================================================
        # report_write_failure: the box shape every path relies on
        # ===============================================================
        print("== report_write_failure: box shape ==")

        FakeMessageBox.reset()
        error_reporting.report_write_failure(
            None, "Couldn't save thing", sqlite3.OperationalError("database is locked")
        )
        check(
            "without a summary the body is the reason alone",
            FakeMessageBox.last() == ("critical", "Couldn't save thing", "database is locked"),
            f"got {FakeMessageBox.last()}",
        )

        FakeMessageBox.reset()
        error_reporting.report_write_failure(None, "T", RuntimeError("boom"), summary="State.")
        check(
            "with a summary the box is: state, blank line, reason",
            FakeMessageBox.last() == ("critical", "T", "State.\n\nboom"),
            f"got {FakeMessageBox.last()}",
        )

        FakeMessageBox.reset()
        error_reporting.report_write_failure(None, "T", sqlite3.IntegrityError())
        check(
            "an exception with no message falls back to its type name",
            FakeMessageBox.last()[2] == "IntegrityError",
            f"got {FakeMessageBox.last()}",
        )

        # ===============================================================
        # Main window: recipe save and delete
        # ===============================================================
        print("== main window: recipe save / delete ==")

        window = main_window.MainWindow(db_path=db_path)
        windows.append(window)
        window.editor = StubEditor()
        # Startup auto-selects the newest recipe; these checks are about saving
        # a brand-new one, so start from the blank "New recipe" state.
        window.current_recipe_id = None

        recipes_before = len(list_recipes(conn))
        window.editor.items = [(custer, 60.0, "percent", False), (custer, 40.0, "cups", False)]
        check_write_failure(
            "a failed recipe save",
            window._on_save_recipe,
            "Couldn't save recipe",
            ('"Nope" was not saved', "nothing in the database was changed", "amount_unit"),
        )
        check("a failed recipe save creates no recipe", len(list_recipes(conn)) == recipes_before)
        check("a failed recipe save leaves no recipe selected", window.current_recipe_id is None)

        window.editor.items = [(custer, 60.0, "percent", False)]
        FakeMessageBox.reset()
        leaked = escaped_by(window._on_save_recipe)
        check(
            "a good save after a failed one still works, with no dialog",
            leaked is None and FakeMessageBox.boxes == [] and window.current_recipe_id is not None,
            f"leaked={leaked!r} boxes={FakeMessageBox.boxes}",
        )

        selected_id = window.current_recipe_id
        patch(main_window, "delete_recipe", raising(lambda: sqlite3.OperationalError("database is locked")))
        check_write_failure(
            "a failed recipe delete",
            window._on_delete_recipe,
            "Couldn't delete recipe",
            (f'"Base" was not deleted', "nothing in the database was changed", "database is locked"),
        )
        check(
            "a failed recipe delete leaves the recipe in the database",
            get_recipe(conn, selected_id) is not None,
        )
        check(
            "a failed recipe delete keeps the window on that recipe",
            window.current_recipe_id == selected_id,
        )

        # ===============================================================
        # Main window: recipe-change debounce
        # ===============================================================
        print("== main window: recipe-change debounce ==")

        # A fresh window with the real RecipeEditor, so the signal under test is
        # the one the editor itself emits.
        debounce_window = main_window.MainWindow(db_path=db_path)
        windows.append(debounce_window)
        timer = debounce_window._recipe_changed_timer
        interval = timer.interval()

        check(
            "the recipe-change timer is single-shot with a real interval",
            timer.isSingleShot() and interval > 0,
            f"single_shot={timer.isSingleShot()} interval={interval}",
        )

        chem_calls: list[int] = []
        inventory_calls: list[int] = []
        patch(debounce_window.chem_panel, "update_from_items", lambda *_a, **_k: chem_calls.append(1))
        patch(debounce_window.inventory_panel, "refresh", lambda *_a, **_k: inventory_calls.append(1))

        debounce_window.editor.recipeChanged.emit()
        debounce_window.editor.recipeChanged.emit()
        check(
            "two rapid edits do not recompute synchronously",
            chem_calls == [] and inventory_calls == [],
            f"chem={len(chem_calls)} inventory={len(inventory_calls)}",
        )

        QTest.qWait(interval + 250)
        check(
            "exactly one recompute lands after the pause",
            chem_calls == [1] and inventory_calls == [1],
            f"chem={len(chem_calls)} inventory={len(inventory_calls)}",
        )

        chem_calls.clear()
        inventory_calls.clear()
        debounce_window._schedule_recipe_changed()
        debounce_window._on_recipe_changed()
        check(
            "the direct call used by load/New/Delete recomputes immediately",
            chem_calls == [1] and inventory_calls == [1],
            f"chem={len(chem_calls)} inventory={len(inventory_calls)}",
        )
        QTest.qWait(interval + 250)
        check(
            "an immediate recompute cancels the pending debounce",
            chem_calls == [1],
            f"chem={len(chem_calls)} (a stale second recompute fired)",
        )

        # ===============================================================
        # Blend dialogs: the whole batch is all-or-nothing
        # ===============================================================
        print("== blend dialogs: batch save failures ==")

        step = types.SimpleNamespace(
            ratio_a=75.0,
            ratio_b=25.0,
            items=[types.SimpleNamespace(material_id=custer, amount=100.0, is_addition=False)],
        )
        blend_dialog = line_blend_dialog.LineBlendDialog(window.conn, window.cache)
        blend_dialog._current_steps = lambda: [step, step, step]
        blend_dialog._selected_recipe = lambda _combo: types.SimpleNamespace(name="Base")

        patch(line_blend_dialog, "add_recipes", raising(lambda: sqlite3.OperationalError("disk I/O error")))
        recipes_before = len(list_recipes(conn))
        check_write_failure(
            "a failed line blend",
            blend_dialog._on_generate_clicked,
            "Couldn't save the line blend",
            ("None of the 3 recipe(s) were saved", "all-or-nothing", "disk I/O error"),
        )
        check(
            "a failed line blend saves none of the batch",
            len(list_recipes(conn)) == recipes_before,
            f"{recipes_before} -> {len(list_recipes(conn))}",
        )
        check(
            "a failed line blend leaves the dialog open",
            blend_dialog.result() != QDialog.DialogCode.Accepted,
        )

        point = types.SimpleNamespace(
            ratio_1=50.0,
            ratio_2=25.0,
            ratio_3=25.0,
            items=[types.SimpleNamespace(material_id=custer, amount=100.0, is_addition=False)],
        )
        triaxial = triaxial_dialog.TriaxialDialog(window.conn, window.cache)
        triaxial._current_points = lambda: [point, point]
        triaxial._selected_recipe = lambda _combo: types.SimpleNamespace(name="Base")

        patch(
            triaxial_dialog,
            "add_recipes",
            raising(lambda: sqlite3.IntegrityError("FOREIGN KEY constraint failed")),
        )
        recipes_before = len(list_recipes(conn))
        check_write_failure(
            "a failed triaxial blend",
            triaxial._on_generate_clicked,
            "Couldn't save the triaxial blend",
            ("None of the 2 recipe(s) were saved", "FOREIGN KEY constraint failed"),
        )
        check(
            "a failed triaxial blend saves none of the batch",
            len(list_recipes(conn)) == recipes_before,
            f"{recipes_before} -> {len(list_recipes(conn))}",
        )
        check(
            "a failed triaxial blend leaves the dialog open",
            triaxial.result() != QDialog.DialogCode.Accepted,
        )

        # ===============================================================
        # Firing tests: save, photos, delete
        # ===============================================================
        print("== firing tests: save / photos / delete ==")

        # Success first: the guard must not change what a good save does.
        good_firing = firing_test_dialog.FiringTestDialog(conn, rid)
        good_firing.date_edit.setText("2026-03-03")
        good_firing.cone_edit.setText("6")
        FakeMessageBox.reset()
        good_firing._on_accept()
        saved_test = good_firing.saved_test
        check(
            "a good firing-test save stores the record and closes with no dialog",
            saved_test is not None
            and saved_test.id is not None
            and good_firing.result() == QDialog.DialogCode.Accepted
            and FakeMessageBox.boxes == [],
            f"saved={saved_test!r} result={good_firing.result()} boxes={FakeMessageBox.boxes}",
        )
        check(
            "the saved firing test is in the recipe's history",
            saved_test is not None
            and any(test.id == saved_test.id for test in list_firing_tests(conn, rid)),
        )

        firing_dialog = firing_test_dialog.FiringTestDialog(conn, rid)

        patch(firing_test_dialog, "add_firing_test", raising(lambda: sqlite3.OperationalError("disk I/O error")))
        check_write_failure(
            "a failed firing-test save",
            firing_dialog._on_accept,
            "Couldn't save firing test",
            "disk I/O error",
        )
        check("a failed firing-test save keeps the dialog open", firing_dialog.saved_test is None)

        patch(
            firing_test_dialog,
            "QFileDialog",
            types.SimpleNamespace(getOpenFileName=lambda *_a, **_k: ("C:/nope.jpg", "")),
        )
        patch(recipe_files, "store_photo", raising(lambda: OSError("permission denied")))
        check_write_failure(
            "a failed photo attach",
            firing_dialog._on_add_photo,
            "Couldn't attach photo",
            "permission denied",
        )
        check("a failed photo attach adds nothing to the list", firing_dialog._photo_paths == [])

        staged_folder = recipe_files.recipe_folder(conn, rid)
        staged_folder.mkdir(parents=True, exist_ok=True)
        (staged_folder / "a.jpg").write_bytes(b"staged")
        staged_photo = f"recipe_files/{rid}/a.jpg"
        firing_dialog._photo_paths = [staged_photo]
        firing_dialog._refresh_photo_list()
        firing_dialog.photo_list.setCurrentRow(0)
        firing_dialog._on_remove_photo()
        check(
            "removing a photo from the dialog list keeps the file until Save",
            firing_dialog._photo_paths == [] and (staged_folder / "a.jpg").is_file(),
            f"paths={firing_dialog._photo_paths} file={(staged_folder / 'a.jpg').is_file()}",
        )

        history_panel = firing_history_panel.FiringHistoryPanel(conn)
        history_panel.set_recipe(rid)
        patch(
            firing_history_panel,
            "delete_firing_test",
            raising(lambda: sqlite3.OperationalError("database is locked")),
        )
        check_write_failure(
            "a failed firing-test delete",
            lambda: history_panel._on_delete_clicked(firing_test_id),
            "Couldn't delete firing test",
            "database is locked",
        )
        check(
            "a failed firing-test delete leaves the record in place",
            any(test.id == firing_test_id for test in list_firing_tests(conn, rid)),
        )

        # ===============================================================
        # Inventory: row save, row remove, add
        # ===============================================================
        print("== inventory: save / remove / add ==")

        inventory = inventory_screen.InventoryScreen(conn, cache)
        changed: list[int] = []
        inventory.inventoryChanged.connect(lambda: changed.append(1))

        # Success paths first: editing a cell, adding a material, removing one.
        FakeMessageBox.reset()
        changed.clear()
        quantity_spin = inventory.table.cellWidget(0, inventory.COL_QUANTITY)
        quantity_spin.setValue(7.5)  # the widget's own signal saves the row
        stored = next(item for item in list_inventory(conn) if item.material_id == custer)
        check(
            "editing a quantity saves it and signals the change",
            stored.quantity == 7.5 and changed == [1] and FakeMessageBox.boxes == [],
            f"quantity={stored.quantity} signals={len(changed)} boxes={FakeMessageBox.boxes}",
        )

        inventory.new_material_field.current_material_id = lambda: whiting
        inventory.new_material_field.line_edit.setText("Whiting")
        inventory.new_quantity_spin.setValue(3.0)
        FakeMessageBox.reset()
        changed.clear()
        inventory._on_add_clicked()
        added_rows = [item for item in list_inventory(conn) if item.material_id == whiting]
        check(
            "adding a material stores it, clears the form and signals the change",
            len(added_rows) == 1
            and added_rows[0].quantity == 3.0
            and inventory.new_material_field.line_edit.text() == ""
            and changed == [1]
            and FakeMessageBox.boxes == [],
            f"rows={added_rows} signals={len(changed)} boxes={FakeMessageBox.boxes}",
        )

        whiting_row = next(
            row
            for row in range(inventory.table.rowCount())
            if inventory._material_id_of_row(row) == whiting
        )
        FakeMessageBox.reset()
        changed.clear()
        inventory._remove_row(whiting_row)
        check(
            "removing a material deletes the row and signals the change",
            not any(item.material_id == whiting for item in list_inventory(conn))
            and inventory.table.rowCount() == 1
            and changed == [1]
            and FakeMessageBox.boxes == [],
            f"row_count={inventory.table.rowCount()} signals={len(changed)}",
        )

        # The Inventory screen now writes through the ledger helper, so that
        # is the call that has to fail for this path to be exercised.
        patch(inventory_screen, "record_stock_edit", raising(lambda: sqlite3.OperationalError("database is locked")))
        changed.clear()
        check_write_failure(
            "a failed inventory row save",
            lambda: inventory._save_row(0),
            "Couldn't save inventory",
            "database is locked",
        )
        check("a failed inventory row save emits no change signal", changed == [], f"got {changed}")

        patch(
            inventory_screen,
            "remove_inventory_item",
            raising(lambda: sqlite3.IntegrityError("constraint failed")),
        )
        rows_before = inventory.table.rowCount()
        check_write_failure(
            "a failed inventory remove",
            lambda: inventory._remove_row(0),
            "Couldn't remove from inventory",
            ('"Custer Feldspar" is still in your inventory.',),
        )
        check(
            "a failed inventory remove leaves the row in the table",
            inventory.table.rowCount() == rows_before,
            f"{rows_before} -> {inventory.table.rowCount()}",
        )

        # A material with no inventory row yet, so the add path reaches the write.
        inventory.new_material_field.current_material_id = lambda: silica
        inventory.new_material_field.line_edit.setText("Silica")
        patch(inventory_screen, "record_stock_edit", raising(lambda: sqlite3.OperationalError("disk I/O error")))
        check_write_failure(
            "a failed inventory add",
            inventory._on_add_clicked,
            "Couldn't add to inventory",
            "disk I/O error",
        )
        check(
            "a failed inventory add keeps the typed material",
            inventory.new_material_field.line_edit.text() == "Silica",
            f"got {inventory.new_material_field.line_edit.text()!r}",
        )

        # ===============================================================
        # Clay bodies and materials: save / delete
        # ===============================================================
        print("== clay bodies and materials: save / delete ==")

        good_clay = clay_body_dialog.ClayBodyDialog(conn)
        good_clay.name_edit.setText("Fresh Body")
        good_clay.cone_range_edit.setText("cone 5-6")
        FakeMessageBox.reset()
        good_clay._on_accept()
        check(
            "a good clay-body save stores it and closes with no dialog",
            good_clay.saved_clay_body is not None
            and good_clay.result() == QDialog.DialogCode.Accepted
            and FakeMessageBox.boxes == [],
            f"saved={good_clay.saved_clay_body!r} boxes={FakeMessageBox.boxes}",
        )
        check(
            "the saved clay body is in the list",
            any(body.name == "Fresh Body" for body in list_clay_bodies(conn)),
        )

        clay_dialog = clay_body_dialog.ClayBodyDialog(conn)
        clay_dialog.name_edit.setText("Mystery Clay")
        patch(
            clay_body_dialog,
            "add_clay_body",
            raising(lambda: sqlite3.IntegrityError("UNIQUE constraint failed")),
        )
        check_write_failure(
            "a failed clay-body save",
            clay_dialog._on_accept,
            "Couldn't save clay body",
            "UNIQUE constraint failed",
        )
        check("a failed clay-body save keeps the dialog open", clay_dialog.saved_clay_body is None)

        clay_screen = clay_bodies_screen.ClayBodiesScreen(conn)
        clay_screen.resize(760, 420)
        clay_screen.show()
        _app.processEvents()
        clay_layout = table_state(clay_screen.table)
        clay_screen.close()
        check(
            "the clay bodies table keeps one-line rows with every cell readable",
            clay_screen.table.rowCount() > 0
            and len(clay_layout["row_heights"]) == 1
            and not clay_screen.table.wordWrap()
            and clay_layout["tooltips"],
            str(clay_layout),
        )
        patch(
            clay_bodies_screen,
            "delete_clay_body",
            raising(lambda: sqlite3.OperationalError("database is locked")),
        )
        check_write_failure(
            "a failed clay-body delete",
            lambda: clay_screen._on_delete_clicked(clay_body_id, "B-Mix 5"),
            "Couldn't delete clay body",
            ('"B-Mix 5" is still in your clay bodies.',),
        )
        check(
            "a failed clay-body delete leaves the body in the database",
            any(body.id == clay_body_id for body in list_clay_bodies(conn)),
        )

        good_material_dialog = add_material_dialog.AddMaterialDialog(cache)
        good_material_dialog.name_edit.setText("Brand New Material")
        FakeMessageBox.reset()
        good_material_dialog._on_accept()
        created_material = good_material_dialog.created_material
        check(
            "a good material save stores it and closes with no dialog",
            created_material is not None
            and good_material_dialog.result() == QDialog.DialogCode.Accepted
            and FakeMessageBox.boxes == [],
            f"created={created_material!r} boxes={FakeMessageBox.boxes}",
        )
        check(
            "the saved material is reachable through the cache and the database",
            created_material is not None
            and cache.by_id(created_material.id) is not None
            and get_material_by_name(conn, "Brand New Material") is not None,
        )

        material_dialog = add_material_dialog.AddMaterialDialog(cache)
        material_dialog.name_edit.setText("Mystery Clay")
        patch(
            add_material_dialog,
            "add_material",
            raising(lambda: sqlite3.IntegrityError("UNIQUE constraint failed: materials.name")),
        )
        check_write_failure(
            "a failed material save",
            material_dialog._on_accept,
            "Couldn't save material",
            "UNIQUE constraint failed: materials.name",
        )
        check(
            "a failed material save keeps the dialog open",
            material_dialog.created_material is None,
        )

        # ===============================================================
        # Unsaved changes: switching recipes, New, and closing
        # ===============================================================
        print("== unsaved changes guard ==")

        guard_win = main_window.MainWindow(db_path=db_path)
        windows.append(guard_win)
        loaded_id = guard_win.current_recipe_id
        editor = guard_win.editor
        check("a recipe loaded at startup counts as unmodified", editor.is_modified() is False)

        editor.name_edit.setText("Unsaved Base")
        check("editing the name marks the recipe modified", editor.is_modified() is True)
        editor.name_edit.setText(get_recipe(conn, loaded_id).name)
        check(
            "typing and undoing it reads as unmodified again",
            editor.is_modified() is False,
            f"name={editor.name_edit.text()!r}",
        )

        prompts: list[str] = []
        answer = [main_window.UNSAVED_CANCEL]

        def fake_ask(_parent, name):
            prompts.append(name)
            return answer[0]

        patch(main_window, "ask_unsaved_changes", fake_ask)

        def sidebar_item(window, recipe_id):
            for i in range(window.recipe_list.count()):
                item = window.recipe_list.item(i)
                if item.data(Qt.ItemDataRole.UserRole) == recipe_id:
                    return item
            return None

        # Whichever recipe startup did NOT select -- switching to the one
        # already open is a no-op and would never prompt. Which of the two
        # gets selected at startup depends on the list's ordering, so the
        # expected text has to come from the database too, not a literal.
        other_id = next(r.id for r in list_recipes(conn) if r.id != loaded_id)
        other_name = get_recipe(conn, other_id).name

        editor.name_edit.setText("Unsaved Base")
        answer[0] = main_window.UNSAVED_CANCEL
        guard_win.recipe_list.setCurrentItem(sidebar_item(guard_win, other_id))
        check(
            "Cancel keeps the edited recipe open",
            guard_win.current_recipe_id == loaded_id and editor.name_edit.text() == "Unsaved Base",
            f"id={guard_win.current_recipe_id} name={editor.name_edit.text()!r}",
        )
        check(
            "Cancel puts the sidebar selection back where it was",
            guard_win.recipe_list.currentItem() is not None
            and guard_win.recipe_list.currentItem().data(Qt.ItemDataRole.UserRole) == loaded_id,
        )
        check("the prompt names the recipe being left", prompts[-1:] == ["Unsaved Base"], repr(prompts))

        answer[0] = main_window.UNSAVED_DISCARD
        guard_win.recipe_list.setCurrentItem(sidebar_item(guard_win, other_id))
        check(
            "Don't save switches to the clicked recipe",
            guard_win.current_recipe_id == other_id and editor.name_edit.text() == other_name,
            f"id={guard_win.current_recipe_id} name={editor.name_edit.text()!r} expected={other_name!r}",
        )
        check("the newly loaded recipe starts unmodified again", editor.is_modified() is False)

        prompts.clear()
        guard_win.recipe_list.setCurrentItem(sidebar_item(guard_win, loaded_id))
        check("switching away from an untouched recipe asks nothing", prompts == [], repr(prompts))

        answer[0] = main_window.UNSAVED_SAVE
        editor.name_edit.setText("Saved On Switch")
        guard_win.recipe_list.setCurrentItem(sidebar_item(guard_win, other_id))
        stored = get_recipe(conn, loaded_id)
        check(
            "choosing Save writes the edits before leaving",
            stored is not None and stored.name == "Saved On Switch",
            f"stored={stored.name if stored else None!r}",
        )
        check(
            "choosing Save then completes the switch",
            guard_win.current_recipe_id == other_id
            and guard_win.recipe_list.currentItem().data(Qt.ItemDataRole.UserRole) == other_id,
            f"id={guard_win.current_recipe_id}",
        )

        answer[0] = main_window.UNSAVED_SAVE
        FakeMessageBox.reset()
        editor.name_edit.setText("")
        safe_to_leave = guard_win._confirm_editor_not_lost()
        check(
            "a save the editor refuses does not count as saving",
            safe_to_leave is False
            and FakeMessageBox.boxes
            and FakeMessageBox.boxes[-1][0] == "warning",
            f"safe={safe_to_leave} boxes={FakeMessageBox.boxes}",
        )

        answer[0] = main_window.UNSAVED_CANCEL
        editor.name_edit.setText("Draft")
        before_new = guard_win.current_recipe_id
        guard_win._on_new_recipe()
        check(
            "Cancel on New keeps the draft and the recipe",
            guard_win.current_recipe_id == before_new and editor.name_edit.text() == "Draft",
            f"id={guard_win.current_recipe_id} name={editor.name_edit.text()!r}",
        )

        answer[0] = main_window.UNSAVED_DISCARD
        guard_win._on_new_recipe()
        check(
            "Don't save on New clears the editor",
            guard_win.current_recipe_id is None
            and editor.name_edit.text() == ""
            and editor.is_modified() is False,
            f"id={guard_win.current_recipe_id} name={editor.name_edit.text()!r} mod={editor.is_modified()}",
        )

        guard_win.show()
        editor.name_edit.setText("Untitled draft")
        answer[0] = main_window.UNSAVED_CANCEL
        closed = guard_win.close()
        check(
            "Cancel on close keeps the window open with the draft intact",
            closed is False and guard_win.isVisible() is True and editor.name_edit.text() == "Untitled draft",
            f"closed={closed} visible={guard_win.isVisible()}",
        )
        answer[0] = main_window.UNSAVED_DISCARD
        check("Don't save lets the window close", guard_win.close() is True)

        # ===============================================================
        # Database backups: the File-menu actions
        # ===============================================================
        # ===============================================================
        # Recipe batch size, firing-test body, batch deduction
        # ===============================================================
        print("== recipe batch size persists with the recipe ==")

        def select_recipe(win, recipe_id: int) -> None:
            """Click a recipe in the sidebar, the way the user loads one."""
            win._reload_recipe_list()
            win.recipe_list.setCurrentItem(win._find_recipe_item(recipe_id))

        spare_id = add_recipe(
            conn,
            Recipe(
                id=None,
                name="Spare",
                target_cone=None,
                notes="",
                items=[
                    RecipeItem(
                        id=None,
                        recipe_id=0,
                        material_id=silica,
                        amount=10.0,
                        amount_unit="grams",
                        is_addition=False,
                    )
                ],
            ),
        )

        batch_win = main_window.MainWindow(db_path=db_path)
        windows.append(batch_win)
        batch_win.editor.mark_clean()
        select_recipe(batch_win, rid)
        batch_win.editor.batch_weight_spin.setValue(2500.0)
        batch_win.editor.batch_weight_unit_combo.setCurrentIndex(
            batch_win.editor.batch_weight_unit_combo.findData("lb")
        )
        FakeMessageBox.reset()
        batch_win._on_save_recipe()
        stored_batch = get_recipe(conn, rid)
        check(
            "the editor saves the batch weight and unit with the recipe",
            stored_batch.batch_weight == 2500.0 and stored_batch.batch_weight_unit == "lb",
            f"{stored_batch.batch_weight} {stored_batch.batch_weight_unit}",
        )

        select_recipe(batch_win, spare_id)
        select_recipe(batch_win, rid)
        check(
            "reopening a recipe shows its saved batch size",
            batch_win.editor.batch_weight_spin.value() == 2500.0
            and batch_win.editor.batch_weight_unit_combo.currentData() == "lb",
            f"{batch_win.editor.batch_weight_spin.value()} "
            f"{batch_win.editor.batch_weight_unit_combo.currentData()}",
        )
        check(
            "the inventory tab follows the recipe's batch size",
            batch_win.inventory_panel.batch_size_spin.value() == 2500.0
            and batch_win.inventory_panel.batch_unit_combo.currentText() == "lb",
            f"{batch_win.inventory_panel.batch_size_spin.value()} "
            f"{batch_win.inventory_panel.batch_unit_combo.currentText()}",
        )

        print("== firing test records what it was tested on ==")

        tested_body_id = add_clay_body(conn, ClayBody(id=None, name="Firing Body"))
        # The earlier failure-path checks deliberately left this module's
        # add_firing_test pointing at a raiser (restore_all() only runs at the
        # end of the suite); put the real one back for a successful save.
        patch(firing_test_dialog, "add_firing_test", add_firing_test)
        dialog = firing_test_dialog.FiringTestDialog(conn, rid)
        dialog.date_edit.setText("2026-03-01")
        dialog.clay_body_combo.setCurrentIndex(dialog.clay_body_combo.findData(tested_body_id))
        dialog.application_combo.setCurrentText("Dip")
        dialog.coats_spin.setValue(2)
        dialog.sg_spin.setValue(1.42)
        FakeMessageBox.reset()
        dialog._on_accept()
        saved_ft = getattr(dialog, "saved_test", None)
        check(
            "the firing dialog stores the body and how it was applied",
            saved_ft is not None
            and saved_ft.clay_body_id == tested_body_id
            and saved_ft.application == "Dip"
            and saved_ft.coats == 2
            and abs((saved_ft.specific_gravity or 0.0) - 1.42) < 1e-9,
            str(FakeMessageBox.boxes),
        )
        stored_ft = get_firing_test(conn, saved_ft.id) if saved_ft is not None else None
        check(
            "those details survive a reload from the database",
            stored_ft is not None
            and stored_ft.clay_body_id == tested_body_id
            and stored_ft.application == "Dip"
            and stored_ft.coats == 2
            and abs((stored_ft.specific_gravity or 0.0) - 1.42) < 1e-9,
        )
        dialog.close()

        history = batch_win.firing_history_panel
        history.set_recipe(rid)
        check(
            "the firing history shows the body it was tested on",
            any(
                "Firing Body" in history.table.item(row, firing_history_panel.COL_BODY).text()
                for row in range(history.table.rowCount())
                if history.table.item(row, firing_history_panel.COL_BODY) is not None
            ),
            f"rows={history.table.rowCount()}",
        )

        print("== subtracting a batch from stock ==")

        deduct_win = main_window.MainWindow(db_path=db_path)
        windows.append(deduct_win)
        deduct_win.editor.mark_clean()
        select_recipe(deduct_win, rid)
        panel = deduct_win.inventory_panel
        panel.batch_unit_combo.setCurrentIndex(panel.batch_unit_combo.findText("g"))
        panel.batch_size_spin.setValue(100.0)
        deduct_win._on_recipe_changed()
        need = next((n for n in panel._last_needs if n.material_id == custer), None)
        check("the inventory tab has needs for the loaded recipe", need is not None)
        check(
            "the subtract button is available when there is stock to subtract",
            panel.deduct_btn.isEnabled(),
        )

        before_qty = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        emitted: list[bool] = []
        panel.inventoryChanged.connect(lambda: emitted.append(True))
        FakeMessageBox.reset()
        panel._on_deduct_clicked()
        after_qty = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        expected_qty = convert(
            max(0.0, convert(before_qty, "lb", "g") - (need.needed_g if need is not None else 0.0)),
            "g",
            "lb",
        )
        check(
            "subtracting a batch reduces on-hand stock",
            abs(after_qty - expected_qty) < 1e-3,
            f"{before_qty} -> {after_qty}, expected {expected_qty}",
        )
        check("the deduction announces the change so other inventory views reload", emitted == [True])
        check("a working deduction shows no dialog", FakeMessageBox.boxes == [], str(FakeMessageBox.boxes))

        # The panel is fed on a debounce, so a click straight after an edit can
        # land before the panel has been refreshed. It must still deduct the
        # amounts the editor holds now, not the ones from before the edit.
        # A grams recipe is used here because its needed grams are the row
        # amounts as typed; percent recipes are normalised to a full batch, so
        # a one-row change would keep the same total and hide the difference.
        grams_recipe_id = add_recipe(
            conn,
            Recipe(
                id=None,
                name="Gram Batch",
                target_cone=None,
                notes="",
                amount_unit="grams",
                items=[
                    RecipeItem(
                        id=None,
                        recipe_id=0,
                        material_id=custer,
                        amount=200.0,
                        amount_unit="grams",
                        is_addition=False,
                    )
                ],
            ),
        )
        stale_win = main_window.MainWindow(db_path=db_path)
        windows.append(stale_win)
        stale_win.editor.mark_clean()
        select_recipe(stale_win, grams_recipe_id)
        stale_panel = stale_win.inventory_panel
        stale_win._on_recipe_changed()
        stale_need = next((n for n in stale_panel._last_needs if n.material_id == custer), None)
        check(
            "a grams recipe's needs start at its typed amounts",
            stale_need is not None and abs(stale_need.needed_g - 200.0) < 1e-9,
            str(stale_need.needed_g) if stale_need is not None else "no need",
        )

        stale_win.editor.base_table.cellWidget(0, stale_win.editor.COL_AMOUNT).setValue(20.0)
        stale_before = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        FakeMessageBox.reset()
        stale_panel._on_deduct_clicked()
        stale_after = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        stale_expected = convert(max(0.0, convert(stale_before, "lb", "g") - 20.0), "g", "lb")
        check(
            "a deduction inside the debounce window uses the edited rows, not the stale ones",
            abs(stale_after - stale_expected) < 1e-3,
            f"{stale_before} -> {stale_after}, expected {stale_expected}",
        )

        empty_win = main_window.MainWindow(db_path=db_path)
        windows.append(empty_win)
        empty_win.editor.mark_clean()
        no_stock_id = add_recipe(
            conn,
            Recipe(
                id=None,
                name="No Stock",
                target_cone=None,
                notes="",
                items=[
                    RecipeItem(
                        id=None,
                        recipe_id=0,
                        material_id=whiting,
                        amount=100.0,
                        amount_unit="percent",
                        is_addition=False,
                    )
                ],
            ),
        )
        select_recipe(empty_win, no_stock_id)
        empty_win._on_recipe_changed()
        FakeMessageBox.reset()
        empty_win.inventory_panel._on_deduct_clicked()
        check(
            "subtracting a batch of untracked stock explains why nothing happened",
            bool(FakeMessageBox.boxes) and FakeMessageBox.boxes[-1][1] == "Nothing to subtract",
            str(FakeMessageBox.boxes),
        )
        print("== database backups ==")

        backup_win = main_window.MainWindow(db_path=db_path)
        windows.append(backup_win)
        backup_win.editor.mark_clean()  # startup loaded the newest recipe

        # The restored database has to keep this note: the photo's file is
        # not on disk, and the reference is inside the copy being restored.
        set_recipe_hero_photo(conn, rid, "gone-from-restore-suite.png")

        FakeMessageBox.reset()
        # Count the change, not the total: closing the guard window earlier in
        # this suite now takes the automatic copy a stale backup gets on exit,
        # so a fixed "exactly one file exists" would be asserting the wrong
        # thing. What this check is about is that the action itself writes one
        # copy and asks nothing.
        before = len(list_backups(db_path))
        backup_win._on_backup_now()
        made = list_backups(db_path)
        check(
            "the backup action writes a copy with no dialog",
            len(made) == before + 1 and FakeMessageBox.boxes == [],
            f"{len(made)} copies (before={before}), boxes={FakeMessageBox.boxes}",
        )
        check(
            "the copy it wrote is a usable database",
            inspect_backup(made[0]) == [],
            str(inspect_backup(made[0])) if made else "no copy",
        )

        class FakeFileDialog:
            chosen = ("", "")

            @classmethod
            def getOpenFileName(cls, *_a, **_k):
                return cls.chosen

        patch(main_window, "QFileDialog", FakeFileDialog)
        current_before = backup_win.current_recipe_id
        FakeMessageBox.reset()
        backup_win._on_restore_from_backup()
        check(
            "cancelling the file picker changes nothing",
            backup_win.current_recipe_id == current_before and FakeMessageBox.boxes == [],
        )

        add_recipe(conn, Recipe(id=None, name="Made After Backup", target_cone=None, notes="", items=[]))
        add_clay_body(conn, ClayBody(id=None, name="After Backup Clay"))
        backup_win._reload_recipe_list()
        FakeFileDialog.chosen = (str(made[0]), "")
        backup_win._on_restore_from_backup()
        check(
            "restore replaces the database's contents",
            not any(r.name == "Made After Backup" for r in list_recipes(conn)),
            str([r.name for r in list_recipes(conn)]),
        )
        check(
            "restore clears the editor and the selection",
            backup_win.current_recipe_id is None and backup_win.editor.name_edit.text() == "",
            f"id={backup_win.current_recipe_id} name={backup_win.editor.name_edit.text()!r}",
        )
        check(
            "restore reloads the sidebar without the removed recipe",
            all(
                backup_win.recipe_list.item(i).text() != "Made After Backup"
                for i in range(backup_win.recipe_list.count())
            ),
        )
        restored_copies = list_backups(db_path)
        safety_name = restored_copies[0].name if restored_copies else ""
        restore_status = backup_win.statusBar().currentMessage()
        check(
            "restore keeps the replaced state, names it and keeps the notes",
            len(restored_copies) >= 2
            and safety_name in restore_status
            and "restored" in restore_status.lower()
            and "photo file(s) referenced but missing" in backup_win.notes_label.text(),
            f"{len(restored_copies)} copies, newest={safety_name!r}, "
            f"status={restore_status!r} notes={backup_win.notes_label.text()!r}",
        )
        clay_table = backup_win.clay_bodies_screen.table
        check(
            "restore refreshes the clay bodies list",
            clay_table.rowCount() == len(list_clay_bodies(conn))
            and not any(
                clay_table.item(row, 0).text() == "After Backup Clay" for row in range(clay_table.rowCount())
            ),
            f"rows={clay_table.rowCount()} bodies={len(list_clay_bodies(conn))}",
        )

        junk = tmpdir / "not-a-database.db"
        junk.write_bytes(b"definitely not a sqlite database" * 50)
        FakeFileDialog.chosen = (str(junk), "")
        check_write_failure(
            "a restore from a file that isn't a backup",
            backup_win._on_restore_from_backup,
            "Couldn't restore that backup",
            ("Nothing in the database was changed.",),
        )
        # ===============================================================
        # Tags, sidebar search, duplicate, export, history, offsite copy,
        # receiving stock, firing advice
        # ===============================================================
        print("== tags, search and duplicate ==")

        library_win = main_window.MainWindow(db_path=db_path)
        windows.append(library_win)
        library_win.editor.mark_clean()
        select_recipe(library_win, rid)
        library_win.editor.tags_edit.setText("Matte, Cone 6")
        library_win._on_save_recipe()
        check(
            "the editor saves tags with the recipe",
            get_recipe(conn, rid).tags == "matte,cone 6",
            get_recipe(conn, rid).tags,
        )
        check(
            "the editor shows the tags as they were stored",
            library_win.editor.tags_edit.text() == "matte,cone 6"
            and not library_win.editor.is_modified(),
            f"tags={library_win.editor.tags_edit.text()!r} "
            f"modified={library_win.editor.is_modified()}",
        )
        tag_dialog = tag_manager_dialog.TagManagerDialog(conn)
        tag_dialog.refresh()
        listed_tags = [
            tag_dialog.tag_table.item(row, 0).text()
            for row in range(tag_dialog.tag_table.rowCount())
        ]
        check(
            "the tag manager lists the tags that save added",
            "matte" in listed_tags and "cone 6" in listed_tags,
            str(listed_tags),
        )
        tag_dialog.close()

        library_win.recipe_search.setText("matte")
        listed = [
            library_win.recipe_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(library_win.recipe_list.count())
        ]
        check("the sidebar filter finds a recipe by tag", rid in listed, str(listed))
        library_win.recipe_search.setText("nothing-matches-this")
        check("the filter hides everything that doesn't match", library_win.recipe_list.count() == 0)
        library_win.recipe_search.clear()
        check(
            "clearing the filter brings the whole library back",
            library_win.recipe_list.count() == len(list_recipes(conn)),
        )

        names_before = {r.name for r in list_recipes(conn)}
        FakeMessageBox.reset()
        library_win._on_duplicate_recipe()
        duplicate = get_recipe(conn, library_win.current_recipe_id)
        check(
            "duplicate creates and opens a copy",
            duplicate is not None and duplicate.name not in names_before and "(copy)" in duplicate.name,
            duplicate.name if duplicate else "none",
        )
        check("the duplicate carries the tags", duplicate is not None and duplicate.tags == "matte,cone 6")

        print("== tag manager syncs saved tags into a dirty editor ==")

        tag_sync_win = main_window.MainWindow(db_path=db_path)
        windows.append(tag_sync_win)
        tag_sync_win.editor.mark_clean()
        select_recipe(tag_sync_win, rid)
        tag_sync_win.editor.notes_edit.setPlainText("Unsaved note kept by the editor")
        check("the editor is dirty before the tag manager opens", tag_sync_win.editor.is_modified())

        class FakeTagManager:
            def __init__(self, conn, parent=None):
                self.conn = conn

            def exec(self) -> int:
                apply_tag(self.conn, [rid], "studio")
                return 1

        patch(main_window, "TagManagerDialog", FakeTagManager)
        tag_sync_win._on_open_tag_manager()
        check(
            "the dirty editor takes the tags the tag manager saved",
            "studio" in tag_sync_win.editor.tags_edit.text(),
            tag_sync_win.editor.tags_edit.text(),
        )
        check(
            "syncing tags keeps the other unsaved edit",
            tag_sync_win.editor.notes_edit.toPlainText() == "Unsaved note kept by the editor",
            tag_sync_win.editor.notes_edit.toPlainText(),
        )
        check("the dirty editor stays dirty after syncing tags", tag_sync_win.editor.is_modified())

        FakeMessageBox.reset()
        tag_sync_win._on_save_recipe()
        saved_recipe = get_recipe(conn, rid)
        check(
            "saving the dirty editor keeps both the synced tags and the note",
            saved_recipe is not None
            and "studio" in saved_recipe.tags
            and saved_recipe.notes == "Unsaved note kept by the editor",
            f"tags={saved_recipe.tags if saved_recipe else None!r} "
            f"notes={saved_recipe.notes if saved_recipe else None!r}",
        )
        remove_tag_from_recipes(conn, [rid], "studio")
        conn.execute("UPDATE recipes SET notes = '' WHERE id = ?", (rid,))
        conn.commit()

        print("== export, history and off-machine backup ==")

        class FakeExportDialog:
            chosen = ""
            selected = ""

            @classmethod
            def getSaveFileName(cls, *_a, **_k):
                return (cls.chosen, cls.selected)

        patch(main_window, "QFileDialog", FakeExportDialog)
        html_path = tmpdir / "bench sheet.html"
        FakeExportDialog.chosen = str(html_path)
        FakeExportDialog.selected = "Recipe sheet (*.html)"
        FakeMessageBox.reset()
        library_win._on_save_recipe()  # clean editor state for the export
        library_win._on_export_recipe()
        html_text = html_path.read_text(encoding="utf-8") if html_path.exists() else ""
        check(
            "export writes a printable sheet",
            html_path.exists() and "<html" in html_text.lower() and "Custer Feldspar" in html_text,
            f"exists={html_path.exists()} len={len(html_text)}",
        )
        check("exporting shows no dialog", FakeMessageBox.boxes == [], str(FakeMessageBox.boxes))

        csv_path = tmpdir / "sheet.csv"
        FakeExportDialog.chosen = str(csv_path)
        FakeExportDialog.selected = "Spreadsheet (*.csv)"
        library_win._on_export_recipe()
        csv_text = csv_path.read_text(encoding="utf-8") if csv_path.exists() else ""
        check(
            "export writes a CSV when that is what was asked for",
            csv_text.splitlines()[0].startswith("material,") and "Custer Feldspar" in csv_text,
            csv_text[:80],
        )

        from datetime import date

        check(
            "the suggested export name carries the date",
            date.today().isoformat()
            in library_win._suggested_export_path(
                get_recipe(conn, rid), " bench sheet.html"
            ).name,
        )

        pdf_path = tmpdir / "sheet.pdf"
        FakeExportDialog.chosen = str(pdf_path)
        FakeExportDialog.selected = "PDF (*.pdf)"
        FakeMessageBox.reset()
        library_win._on_export_recipe()
        check(
            "export writes a PDF when that is what was asked for",
            pdf_path.exists() and pdf_path.stat().st_size > 1000,
            f"exists={pdf_path.exists()}",
        )

        from support import pdf_page_count

        book_path = tmpdir / "recipe book.pdf"
        FakeExportDialog.chosen = str(book_path)
        FakeExportDialog.selected = "PDF (*.pdf)"
        library_win._on_export_recipe_book()
        saved = len(list_recipes(conn))
        check(
            "the recipe book has a cover and a page for each recipe",
            book_path.exists()
            and pdf_page_count(book_path.read_bytes()) >= saved + 1,
            f"pages={pdf_page_count(book_path.read_bytes()) if book_path.exists() else 0} "
            f"recipes={saved}",
        )

        from ui.pdf_export import document_page_counts, write_pdf as write_single_pdf

        book_recipes = list_recipes(conn)
        sheets = [library_win._bench_sheet_page(recipe) for recipe in book_recipes]
        sheet_pages = []
        for index, sheet in enumerate(sheets):
            one_path = tmpdir / f"book sheet {index}.pdf"
            write_single_pdf(sheet, one_path, footer="Recipe book")
            sheet_pages.append(pdf_page_count(one_path.read_bytes()))
        contents, _bookmarks = library_win._book_contents(book_recipes, sheets)
        contents_path = tmpdir / "book contents.pdf"
        write_single_pdf(contents, contents_path, footer="Recipe book")
        contents_pages = document_page_counts([contents], footers=["Recipe book"])[0]
        starts = []
        number = 2 + contents_pages
        for count in sheet_pages:
            starts.append(number)
            number += count
        check(
            "the contents gives each recipe the page it starts on",
            all(f">{start}</td>" in contents for start in starts),
            f"starts={starts}",
        )

        from support import pdf_outline_entries

        marks = pdf_outline_entries(book_path.read_bytes())
        check(
            "the outline starts with the cover and the contents",
            marks[:2] == [("Cover", 1), ("Contents", 2)],
            repr(marks[:2]),
        )
        check(
            "each recipe is a bookmark on the page the contents gives it",
            marks[2:] == [(recipe.name, page) for recipe, page in zip(book_recipes, starts)],
            repr(marks),
        )

        import ui.pdf_export as pdf_export_module

        original_outline = pdf_export_module.add_outline

        def fail_outline(*_args, **_kwargs):
            raise ValueError("outline not supported")

        pdf_export_module.add_outline = fail_outline
        try:
            second_book = tmpdir / "book without bookmarks.pdf"
            FakeExportDialog.chosen = str(second_book)
            FakeExportDialog.selected = "PDF (*.pdf)"
            library_win._on_export_recipe_book()
        finally:
            pdf_export_module.add_outline = original_outline
        check(
            "a book whose bookmarks fail is saved, and the status bar says so",
            second_book.exists()
            and pdf_page_count(second_book.read_bytes()) >= saved + 2
            and "without bookmarks" in library_win.statusBar().currentMessage(),
            library_win.statusBar().currentMessage(),
        )
        check(
            "the warned book has no outline",
            pdf_outline_entries(second_book.read_bytes()) == [],
        )
        check(
            "the contents page numbers assume the pages it really takes",
            pdf_page_count(contents_path.read_bytes()) == contents_pages,
            f"measured {contents_pages}, painted {pdf_page_count(contents_path.read_bytes())}",
        )
        check(
            "the contents names every recipe",
            all(recipe.name in contents for recipe in book_recipes),
        )
        check(
            "the recipe book is a cover, a contents page and each sheet",
            pdf_page_count(book_path.read_bytes())
            == 1 + pdf_page_count(contents_path.read_bytes()) + sum(sheet_pages),
            f"book={pdf_page_count(book_path.read_bytes())} "
            f"contents={pdf_page_count(contents_path.read_bytes())} "
            f"sheets={sheet_pages}",
        )
        check(
            "the sheet page counts come from the same layout as the book",
            document_page_counts(sheets, footers=["Recipe book"] * len(sheets))
            == sheet_pages,
        )
        from support import pdf_page_size

        width, height = pdf_page_size(pdf_path.read_bytes())
        check(
            "the bench sheet PDF is 8.5 x 11 inches",
            round(width) == 612 and round(height) == 792,
            f"{width:g} x {height:g} pt",
        )

        # A change gives the history at least two entries to compare.
        library_win.editor.base_table.cellWidget(0, library_win.editor.COL_AMOUNT).setValue(90.0)
        library_win._on_save_recipe()
        material_names = {m.id: m.name for m in library_win.cache.as_dict().values()}
        history_dialog = revision_history_dialog.RevisionHistoryDialog(conn, rid, material_names)
        check(
            "the history dialog lists every recorded save",
            history_dialog.list_widget.count() >= 2,
            str(history_dialog.list_widget.count()),
        )
        history_dialog.list_widget.setCurrentRow(history_dialog.list_widget.count() - 1)
        check(
            "picking an old version shows a diff",
            bool(history_dialog.diff_view.toPlainText().strip()),
            history_dialog.diff_view.toPlainText()[:80],
        )
        FakeMessageBox.reset()
        history_dialog._on_restore_clicked()
        restored_amount = next(i.amount for i in get_recipe(conn, rid).items if i.material_id == custer)
        check(
            "restoring an old version writes it back",
            history_dialog.restored and restored_amount == 100.0,
            f"restored={history_dialog.restored} amount={restored_amount}",
        )
        check("restoring shows no error dialog", FakeMessageBox.boxes == [], str(FakeMessageBox.boxes))
        history_dialog.close()

        offsite = tmpdir / "offsite copy.db"
        FakeExportDialog.chosen = str(offsite)
        FakeExportDialog.selected = "Database (*.db)"
        library_win._on_copy_backup()
        check(
            "copying a backup writes a usable database elsewhere",
            offsite.exists() and inspect_backup(offsite) == [],
            str(inspect_backup(offsite)) if offsite.exists() else "missing",
        )

        print("== the merge dialog previews before deleting anything ==")

        keep_id = add_material(
            conn, Material(id=None, name="Preview keep", oxide_analysis={"SiO2": 100.0})
        )
        fold_id = add_material(
            conn, Material(id=None, name="Preview fold", oxide_analysis={"SiO2": 100.0})
        )
        moved_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Uses the folded row", target_cone="cone 6"),
            [(fold_id, 50.0, "percent", False)],
        )
        both_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Uses both rows", target_cone="cone 6"),
            [(keep_id, 60.0, "percent", False), (fold_id, 40.0, "percent", False)],
        )

        merge_dialog = material_merge_dialog.MaterialMergeDialog(MaterialsCache(conn))
        merge_dialog.target_combo.setCurrentIndex(merge_dialog.target_combo.findData(keep_id))
        merge_dialog.source_combo.setCurrentIndex(merge_dialog.source_combo.findData(fold_id))
        preview_text = merge_dialog.preview.toPlainText()
        check(
            "the merge preview counts the recipes it will re-point",
            "Recipes re-pointed to Preview keep: 1" in preview_text,
            preview_text,
        )
        check(
            "the merge preview counts the row a recipe would drop",
            "Rows dropped (recipe already used Preview keep): 1" in preview_text,
            preview_text,
        )
        check(
            "the merge preview says which row disappears",
            '"Preview fold" will be deleted' in preview_text,
            preview_text,
        )
        check(
            "the merge preview lists the alias the survivor gains",
            "Aliases added: Preview fold" in preview_text,
            preview_text,
        )
        check("a different pair enables the merge button", merge_dialog.merge_btn.isEnabled())

        preselect_dialog = material_merge_dialog.MaterialMergeDialog(
            MaterialsCache(conn), preselect=("Preview keep", "Preview fold")
        )
        check(
            "a merge opened from a check row starts on that pair",
            preselect_dialog.target_combo.currentText() == "Preview keep"
            and preselect_dialog.source_combo.currentText() == "Preview fold",
            f"{preselect_dialog.target_combo.currentText()} / "
            f"{preselect_dialog.source_combo.currentText()}",
        )
        check(
            "the preselected pair is previewed at once",
            "Recipes re-pointed to Preview keep: 1"
            in preselect_dialog.preview.toPlainText(),
            preselect_dialog.preview.toPlainText(),
        )
        preselect_dialog.close()

        # Swapping which side is kept must swap the counts, not just the text:
        # the "keep" side is the one the recipe rows move onto.
        merge_dialog.target_combo.setCurrentIndex(merge_dialog.target_combo.findData(fold_id))
        merge_dialog.source_combo.setCurrentIndex(merge_dialog.source_combo.findData(keep_id))
        swapped_text = merge_dialog.preview.toPlainText()
        check(
            "swapping the two sides swaps the counts",
            "Recipes re-pointed to Preview fold: 0" in swapped_text
            and '"Preview keep" will be deleted' in swapped_text,
            swapped_text,
        )

        merge_dialog.target_combo.setCurrentIndex(merge_dialog.target_combo.findData(fold_id))
        merge_dialog.source_combo.setCurrentIndex(merge_dialog.source_combo.findData(fold_id))
        check(
            "merging a material into itself is disabled",
            not merge_dialog.merge_btn.isEnabled()
            and "Choose two different materials" in merge_dialog.preview.toPlainText(),
            merge_dialog.preview.toPlainText()[:80],
        )
        # Put the pair back, then drive the real merge path: the boxes are
        # recorded rather than shown, and the answer is chosen per call.
        class MergeConfirmBox(FakeMessageBox):
            answer = RealQMessageBox.StandardButton.Yes

            @classmethod
            def question(cls, _parent, title, text, *_a, **_k):
                cls.boxes.append(("question", title, text))
                return cls.answer

        merge_dialog.target_combo.setCurrentIndex(merge_dialog.target_combo.findData(keep_id))
        merge_dialog.source_combo.setCurrentIndex(merge_dialog.source_combo.findData(fold_id))
        merge_box_original = material_merge_dialog.QMessageBox
        material_merge_dialog.QMessageBox = MergeConfirmBox
        try:
            MergeConfirmBox.reset()
            MergeConfirmBox.answer = RealQMessageBox.StandardButton.No
            merge_dialog._on_merge()
            # last()/the empty fallback keep a missing box a named failure
            # rather than an IndexError that takes the whole suite down.
            kind, title, text = FakeMessageBox.boxes[0] if FakeMessageBox.boxes else ("", "", "")
            check(
                "the confirmation names both sides and warns about the delete",
                len(FakeMessageBox.boxes) == 1
                and kind == "question"
                and title == "Merge materials"
                and 'Merge "Preview fold" into "Preview keep"?' in text
                and "will be deleted" in text,
                f"{kind} {title} {text}",
            )
            check(
                "declining the confirmation merges nothing",
                not merge_dialog.merged and get_material(conn, fold_id) is not None,
                str(get_material(conn, fold_id)),
            )

            MergeConfirmBox.reset()
            MergeConfirmBox.answer = RealQMessageBox.StandardButton.Yes
            merge_dialog._on_merge()
            check(
                "confirming deletes the folded row",
                merge_dialog.merged and get_material(conn, fold_id) is None,
            )
            check(
                "confirming moves the recipes onto the kept row",
                [item.material_id for item in get_recipe(conn, moved_recipe).items] == [keep_id]
                and keep_id in [item.material_id for item in get_recipe(conn, both_recipe).items],
            )
            check(
                "the dialog's cache is refreshed after the merge",
                merge_dialog._cache.by_id(fold_id) is None
                and merge_dialog._cache.by_id(keep_id) is not None,
            )
            check(
                "the dialog keeps the report it merged",
                merge_dialog.last_report is not None
                and merge_dialog.last_report.source_name == "Preview fold",
            )
            info_kind, info_title, info_text = FakeMessageBox.last()
            check(
                "the summary box says what moved",
                info_kind == "information" and "now use Preview keep" in info_text,
                f"{info_kind} {info_title} {info_text}",
            )
            check(
                "the dialog accepts itself so its caller knows it merged",
                merge_dialog.result() == QDialog.Accepted,
                str(merge_dialog.result()),
            )
        finally:
            material_merge_dialog.QMessageBox = merge_box_original
        merge_dialog.close()

        print("== receiving stock ==")

        receive_dialog = receive_stock_dialog.ReceiveStockDialog(conn, library_win.cache)
        receive_dialog.material_field.select_material(library_win.cache.as_dict()[custer])
        receive_dialog.quantity_spin.setValue(2.0)
        receive_dialog.unit_combo.setCurrentText("lb")
        before_receive = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        FakeMessageBox.reset()
        receive_dialog._on_accept()
        after_receive = next(i.quantity for i in list_inventory(conn) if i.material_id == custer)
        check(
            "receiving stock adds it to what is on hand",
            abs(after_receive - (before_receive + 2.0)) < 1e-6
            and receive_dialog.received_material_id == custer,
            f"{before_receive} -> {after_receive}",
        )
        check("receiving shows no dialog", FakeMessageBox.boxes == [], str(FakeMessageBox.boxes))
        receive_dialog.close()

        print("== firing advice ==")

        add_firing_test(
            conn,
            FiringTest(
                id=None,
                recipe_id=rid,
                date_fired="2026-09-01",
                surface_result="Glossy",
                defects=["Crazing"],
            ),
        )
        advice_win = main_window.MainWindow(db_path=db_path)
        windows.append(advice_win)
        advice_win.editor.mark_clean()
        select_recipe(advice_win, rid)
        advice_win.firing_history_panel.set_recipe(rid)
        advice_win.firing_history_panel.table.selectRow(0)
        advice_text = advice_win.firing_history_panel.advice_box.toPlainText()
        check(
            "selecting a firing with crazing shows suggestions",
            not advice_win.firing_history_panel.advice_box.isHidden() and len(advice_text.strip()) > 0,
            advice_text[:120],
        )
        check(
            "the suggestion names the recorded defect or the missing body",
            "craz" in advice_text.lower() or "body" in advice_text.lower(),
            advice_text[:160],
        )
    finally:
        restore_all()
        for window in windows:
            # Cleanup is not a user action: closing an editor that still holds
            # the test's edits must not put a modal prompt in the way.
            window.editor.mark_clean()
            window.close()
            window.conn.close()
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
