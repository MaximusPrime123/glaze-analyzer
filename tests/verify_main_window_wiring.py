"""
Main-window wiring: the tabs, menus and cross-panel signals the post-Phase-5
feature set added.

The individual features have their own suites; this one is about the seams --
that the window can be built at all against a real (throwaway) database, that
every new tab is present, that a firing change refreshes the kiln log, that the
scale-to-stock signal reaches the editor, and that a save does not throw while
rebuilding every library view. It also drives the three paths that rewrite the
library behind the editor (a material merge, a bulk undo and a revision
restore) through the window's own handlers, because the shared reload is only
worth anything if it really runs, the quit path's unsaved-edits guard, because
that is the one that decides whether work survives the process, every menu
action against a recorder, because a menu that opens nothing looks exactly like
a menu that works, the editor's draft round trip from the timer that writes it
to the startup prompt that offers it back, and the results the tools report
back -- a verified restore, a journal rollback and a search hit -- because a
dialog that emits into a window that is not listening behaves like one that
never opened.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox as RealQMessageBox,
    QPushButton,
)

import ui.main_window as main_window_module
import ui.recipe_editor as recipe_editor
from core.database import init_db
from core.material_merge import merge_materials
from core.models import (
    ClayBody,
    FiringTest,
    Material,
    Recipe,
    add_clay_body,
    add_firing_test,
    add_material,
    add_recipe,
    delete_recipe,
    get_material_by_name,
    get_recipe,
    save_recipe,
)
from core.seed import seed_materials
from core.undo_journal import list_undo_points, record_undo_point, restore_point
from ui.editor_history import clear_draft, draft_payload, read_draft, write_draft
from ui.main_window import MainWindow
from ui.settings import AppSettings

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


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_main_window_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    recipe_id = add_recipe(conn, Recipe(id=None, name="Wiring clear", target_cone="cone 6"))
    add_recipe(conn, Recipe(id=None, name="Never fired matte", target_cone="cone 6"))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-08-20"))
    conn.close()

    app = QApplication.instance() or QApplication([])
    # Injected settings, so closing this window at the end of the run writes
    # its geometry and last recipe to a temp ini rather than the real one.
    main_settings = AppSettings(
        QSettings(str(workdir / "main-settings.ini"), QSettings.Format.IniFormat)
    )
    window = MainWindow(db_path, settings=main_settings)
    try:
        print("== tabs ==")
        labels = [window.side_tabs.tabText(i) for i in range(window.side_tabs.count())]
        for label in ("Kiln Log", "Variants", "Materials Audit", "Firing History"):
            check(f"tab present: {label}", label in labels, str(labels))

        print("== menus ==")
        menus = [action.text().replace("&", "") for action in window.menuBar().actions()]
        check("Edit menu exists", "Edit" in menus, str(menus))
        check("Tools menu exists", "Tools" in menus, str(menus))

        print("== sidebar badges ==")
        texts = [window.recipe_list.item(i).text() for i in range(window.recipe_list.count())]
        check(
            "a recipe with no firing says so",
            any("Never fired matte" in text and "never fired" in text for text in texts),
            str(texts),
        )
        check(
            "a fired recipe has no never-fired badge",
            any(text.startswith("Wiring clear") and "never fired" not in text for text in texts),
            str(texts),
        )
        check(
            "fired recipes have a firing tooltip",
            any(
                "firing test" in (window.recipe_list.item(i).toolTip() or "")
                for i in range(window.recipe_list.count())
            ),
        )

        print("== scale-to-stock reaches the editor ==")
        window._on_batch_weight_suggested(2500.0, "g")
        check("batch weight set", abs(window.editor.batch_weight_spin.value() - 2500.0) < 0.01)
        check(
            "batch unit set",
            window.editor.batch_weight_unit_combo.currentData() == "g",
            str(window.editor.batch_weight_unit_combo.currentData()),
        )

        print("== undo availability is wired to the menu ==")
        window.editor.add_row(window.editor.base_table)
        # Undo snapshots are debounced so typing is one step; flush first.
        window.editor.flush_history()
        check("editing enables Undo", window.undo_action.isEnabled())
        check("undo is applied through the editor", window.editor.undo() is True)
        window.editor.flush_history()
        check("undoing enables Redo", window.redo_action.isEnabled())

        print("== a real save shows the new name where the user looks ==")
        # After the undo section on purpose: undo walks the history back past
        # the saved state, which would leave the editor modified and trip the
        # guard the merge section's open goes through.
        epk_id = get_material_by_name(window.conn, "EPK Kaolin").id
        save_check_id = save_recipe(
            window.conn,
            Recipe(id=None, name="Save check", target_cone="cone 6", amount_unit="percent"),
            [(epk_id, 100.0, "percent", False)],
        )
        window._refresh_library_views()
        window.open_recipe_by_id(save_check_id)
        window.editor.name_edit.setText("Save check (saved)")

        class _SilentBox:
            """Records a validation warning instead of opening one."""

            boxes: list[tuple[str, str]] = []

            @classmethod
            def warning(cls, _parent, title, text, *_a, **_k):
                cls.boxes.append((title, text))

        recipe_editor_box = recipe_editor.QMessageBox
        recipe_editor.QMessageBox = _SilentBox
        try:
            rows_before = window.recipe_list.count()
            window._on_save_recipe()
        finally:
            recipe_editor.QMessageBox = recipe_editor_box
        check("the save was accepted with no warning", not _SilentBox.boxes, str(_SilentBox.boxes))
        refreshed_texts = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "the sidebar shows the saved name",
            any(text.startswith("Save check (saved)") for text in refreshed_texts),
            str(refreshed_texts),
        )
        check(
            "saving an existing recipe adds no second sidebar row",
            window.recipe_list.count() == rows_before,
            f"{rows_before} -> {window.recipe_list.count()}",
        )
        check(
            "the save keeps the recipe selected",
            window.recipe_list.currentItem() is not None
            and window.recipe_list.currentItem().data(Qt.ItemDataRole.UserRole) == save_check_id,
            str(window.recipe_list.currentRow()),
        )
        log_names = [
            window.recipe_log_screen.table.item(row, 0).text()
            for row in range(window.recipe_log_screen.table.rowCount())
            if window.recipe_log_screen.table.item(row, 0) is not None
        ]
        check(
            "the recipe log shows the saved name",
            "Save check (saved)" in log_names,
            str(log_names),
        )
        check("kiln log shows the one firing", len(window.kiln_log_screen.visible_entries()) == 1)

        print("== a library rewrite reloads the open recipe ==")

        def open_recipe(recipe_id: int) -> None:
            """Reload the list, then open: refresh(select_id) selects silently."""
            window._refresh_library_views()
            window.open_recipe_by_id(recipe_id)

        # Two throwaway materials, so the merge removes a row the open recipe
        # really uses without disturbing the seeded library.
        target_id = add_material(
            window.conn,
            Material(id=None, name="Reload target", oxide_analysis={"SiO2": 100.0}),
        )
        source_id = add_material(
            window.conn,
            Material(id=None, name="Reload source", oxide_analysis={"SiO2": 100.0}),
        )
        # The window's material cache predates these rows, and the editor
        # resolves a recipe row through it -- without this the row loads blank.
        window.cache.refresh()
        merge_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Merge check", target_cone="cone 6", amount_unit="percent"),
            [(source_id, 100.0, "percent", False)],
        )
        open_recipe(merge_recipe)
        row_ids = [state.material_id for state in window.editor.row_states()]
        check(
            "the open recipe starts on the material that will be merged away",
            source_id in row_ids and target_id not in row_ids,
            str(row_ids),
        )

        class _MergingDialog:
            """Performs the merge for real; only the preview UI is skipped."""

            def __init__(self, *_args):
                self.merged = False

            def exec(self) -> int:
                merge_materials(window.conn, target_id, source_id)
                self.merged = True
                return 1

        original_dialog = main_window_module.MaterialMergeDialog
        main_window_module.MaterialMergeDialog = _MergingDialog
        try:
            window._on_merge_materials()
        finally:
            main_window_module.MaterialMergeDialog = original_dialog

        stored = [
            row["material_id"]
            for row in window.conn.execute(
                "SELECT material_id FROM recipe_items WHERE recipe_id = ?", (merge_recipe,)
            )
        ]
        check("the merge re-pointed the stored row", stored == [target_id], str(stored))
        row_ids = [state.material_id for state in window.editor.row_states()]
        check(
            "the merge re-read the open recipe instead of keeping its copy",
            target_id in row_ids and source_id not in row_ids,
            str(row_ids),
        )
        browser_names = [
            window.materials_browser.table.item(row, 0).text()
            for row in range(window.materials_browser.table.rowCount())
        ]
        check(
            "the materials screen drops the merged row and keeps the survivor",
            "Reload source" not in browser_names and "Reload target" in browser_names,
            str(browser_names),
        )
        labels = [point.label for point in list_undo_points(window.conn)]
        check(
            "the merge left one undo point labelled for it",
            labels == ["Merge materials"],
            str(labels),
        )
        check(
            "the merge reports what it did",
            window.statusBar().currentMessage() == "Materials merged.",
            window.statusBar().currentMessage(),
        )

        class _CancelledMergeDialog:
            merged = False

            def __init__(self, *_args):
                pass

            def exec(self) -> int:
                return 0

        main_window_module.MaterialMergeDialog = _CancelledMergeDialog
        try:
            window._on_merge_materials()
        finally:
            main_window_module.MaterialMergeDialog = original_dialog
        after = [point.label for point in list_undo_points(window.conn)]
        check(
            "a merge the user cancelled leaves no undo point",
            after == labels,
            str(after),
        )

        print("== a bulk undo reloads the open recipe ==")
        undo_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Undo check", target_cone="cone 6", amount_unit="percent"),
            [(target_id, 100.0, "percent", False)],
        )
        open_recipe(undo_recipe)
        # Behind the editor: rename, journal that state, rename again -- so the
        # undo has a name to put back that the editor has never seen.
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?", ("Undo check v2", undo_recipe)
        )
        window.conn.commit()
        point_id = record_undo_point(window.conn, "Bulk tag change")
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?", ("Undo check v3", undo_recipe)
        )
        window.conn.commit()
        restore_point(window.conn, point_id)
        check(
            "the editor still shows the name it loaded",
            window.editor.name_edit.text() == "Undo check",
            window.editor.name_edit.text(),
        )
        window._on_bulk_undone("Bulk tag change")
        check(
            "the undo re-read the recipe from the database",
            window.editor.name_edit.text() == "Undo check v2",
            window.editor.name_edit.text(),
        )
        check(
            "the batch-note recipe name follows the re-read",
            window.inventory_panel._recipe_name == "Undo check v2",
            window.inventory_panel._recipe_name,
        )
        check(
            "the undo says what it rolled back",
            "Rolled back: Bulk tag change" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # The journal can outlive the recipe it names (deleted, then undone).
        window.current_recipe_id = 999_999
        detail = ""
        try:
            window._on_bulk_undone("gone")
        except Exception as exc:  # noqa: BLE001 - any raise is the failure
            detail = repr(exc)
        check("an undo whose recipe no longer exists is ignored", not detail, detail)

        print("== restoring a revision reloads the open recipe ==")
        kaolin_id = get_material_by_name(window.conn, "EPK Kaolin").id
        history_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="History check", target_cone="cone 6", amount_unit="percent"),
            [(target_id, 100.0, "percent", False)],
        )
        open_recipe(history_recipe)
        row_ids = [state.material_id for state in window.editor.row_states()]
        check(
            "the recipe opens on the material it was saved with",
            target_id in row_ids,
            str(row_ids),
        )

        class _RestoringHistoryDialog:
            """Restores an older formulation for real; the history UI is skipped."""

            def __init__(self, _conn, recipe_id, _material_names, _parent):
                self._recipe_id = recipe_id
                self.restored = False

            def exec(self) -> int:
                window.conn.execute(
                    "UPDATE recipes SET name = ?, batch_weight = ? WHERE id = ?",
                    ("History check restored", 750.0, self._recipe_id),
                )
                window.conn.execute(
                    "UPDATE recipe_items SET material_id = ? WHERE recipe_id = ?",
                    (kaolin_id, self._recipe_id),
                )
                window.conn.commit()
                self.restored = True
                return 1

        original_history = main_window_module.RevisionHistoryDialog
        main_window_module.RevisionHistoryDialog = _RestoringHistoryDialog
        try:
            window._on_open_recipe_history()
        finally:
            main_window_module.RevisionHistoryDialog = original_history

        check(
            "the restore re-read the recipe's name",
            window.editor.name_edit.text() == "History check restored",
            window.editor.name_edit.text(),
        )
        row_ids = [state.material_id for state in window.editor.row_states()]
        check(
            "the restore re-read the recipe's rows",
            kaolin_id in row_ids and target_id not in row_ids,
            str(row_ids),
        )
        check(
            "the restore re-read the saved batch size",
            abs(window.editor.batch_weight_spin.value() - 750.0) < 0.01,
            str(window.editor.batch_weight_spin.value()),
        )
        check(
            "the restore reports what it did",
            "Restored an earlier version" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        print("== variants follows the open recipe ==")
        window.open_recipe_by_id(recipe_id)
        check("variants shows the opened recipe", window.variants_screen.current_recipe_id() == recipe_id)

        print("== the follow-up tools are reachable ==")
        # findChildren rather than action.menu(): the wrapper QMenu returned by
        # action.menu() is a temporary that PySide can collect between calls,
        # which made this check fail with "Internal C++ object already deleted"
        # while the menus themselves were fine.
        by_name = {
            menu.title().replace("&", ""): [a.text().replace("&", "") for a in menu.actions()]
            for menu in window.findChildren(QMenu)
        }
        file_texts = by_name["File"]
        edit_texts = by_name["Edit"]
        tool_texts = by_name["Tools"]
        check("File offers backup verification", "Verify backups…" in file_texts, str(file_texts))
        for label in (
            "New kiln load…",
            "Filter recipes by chemistry…",
            "Prediction vs outcome…",
            "Defect guide…",
            "Photo cleanup…",
            "Library archive…",
        ):
            check(f"Tools offers {label}", label in tool_texts, str(tool_texts))
        for label in ("Undo bulk change…", "Preferences…"):
            check(f"Edit offers {label}", label in edit_texts, str(edit_texts))

        print("== settings restore the last session ==")
        ini_path = workdir / "settings.ini"
        injected = AppSettings(QSettings(str(ini_path), QSettings.Format.IniFormat))
        injected.set_last_tab(3)
        injected.set_last_recipe_id(recipe_id)
        injected.sync()
        window2 = MainWindow(db_path, settings=injected)
        try:
            check("the injected settings are the ones used", window2.settings is injected)
            check(
                "the saved tab is restored",
                window2.side_tabs.currentIndex() == 3,
                str(window2.side_tabs.currentIndex()),
            )
            check(
                "the saved recipe is reopened",
                window2.current_recipe_id == recipe_id,
                str(window2.current_recipe_id),
            )
            check(
                "the draft autosave interval follows preferences",
                window2.editor._draft_timer.interval() == injected.draft_autosave_ms(),
                str(window2.editor._draft_timer.interval()),
            )
        finally:
            window2.close()

        print("== the quit path consults the unsaved-edits guard ==")
        # A dedicated window with its own temp settings: closing persists
        # geometry and the last recipe, and a suite must not write the
        # machine's real QSettings.
        draft = workdir / "drafts" / "recipe_draft.json"
        if draft.exists():
            draft.unlink()  # a stray draft would make construction prompt
        quit_settings = AppSettings(
            QSettings(str(workdir / "quit-settings.ini"), QSettings.Format.IniFormat)
        )
        quit_win = MainWindow(db_path, settings=quit_settings)
        original_ask = main_window_module.ask_unsaved_changes
        try:
            quit_win._refresh_library_views()
            quit_win.open_recipe_by_id(merge_recipe)
            stored_name = get_recipe(quit_win.conn, merge_recipe).name
            quit_win.editor.name_edit.setText("Quit check edited")

            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_CANCEL
            )
            event = QCloseEvent()
            quit_win.closeEvent(event)
            check("Cancel keeps the window open", not event.isAccepted())
            check(
                "Cancel leaves the edits in the editor",
                quit_win.editor.name_edit.text() == "Quit check edited"
                and quit_win.editor.is_modified(),
            )
            check(
                "Cancel writes nothing to the database",
                get_recipe(quit_win.conn, merge_recipe).name == stored_name,
                get_recipe(quit_win.conn, merge_recipe).name,
            )

            # Clicking another recipe while modified must put the row back, or
            # the sidebar would point at a recipe the editor is not showing.
            other_id = add_recipe(
                quit_win.conn, Recipe(id=None, name="Quit bystander", target_cone="cone 6")
            )
            quit_win._refresh_library_views()
            quit_win._select_recipe_silently(merge_recipe)
            quit_win.open_recipe_by_id(other_id)
            shown = quit_win.recipe_list.currentItem()
            check(
                "a cancelled switch puts the list selection back",
                shown is not None and shown.data(Qt.ItemDataRole.UserRole) == merge_recipe,
                str(shown.data(Qt.ItemDataRole.UserRole)) if shown else "no row",
            )
            check(
                "a cancelled switch keeps the open recipe",
                quit_win.current_recipe_id == merge_recipe,
                str(quit_win.current_recipe_id),
            )
            check(
                "a cancelled switch leaves the editor's edits alone",
                quit_win.editor.name_edit.text() == "Quit check edited",
                quit_win.editor.name_edit.text(),
            )

            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_SAVE
            )
            event = QCloseEvent()
            quit_win.closeEvent(event)
            check("Save closes the window", event.isAccepted())
            check(
                "Save wrote the edits before closing",
                get_recipe(quit_win.conn, merge_recipe).name == "Quit check edited",
                get_recipe(quit_win.conn, merge_recipe).name,
            )
            check("Save leaves the editor clean", not quit_win.editor.is_modified())

            quit_win.editor.name_edit.setText("Quit check discarded")
            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_DISCARD
            )
            event = QCloseEvent()
            quit_win.closeEvent(event)
            check("Discard closes the window", event.isAccepted())
            check(
                "Discard does not write the abandoned edits",
                get_recipe(quit_win.conn, merge_recipe).name == "Quit check edited",
                get_recipe(quit_win.conn, merge_recipe).name,
            )
        finally:
            # The editor is still modified after Discard; answer the prompt on
            # the way out rather than letting a real dialog block the suite.
            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_DISCARD
            )
            quit_win.close()
            main_window_module.ask_unsaved_changes = original_ask
        print("== every menu action reaches its handler ==")
        # A scratch window whose slot methods are replaced by recorders before
        # it is built: the menu binds whatever the attribute holds at
        # construction, so triggering an action names the exact method it is
        # wired to. Nothing else about the window is stubbed.
        wired = {
            "Back up database now": "_on_backup_now",
            "Restore from backup…": "_on_restore_from_backup",
            "Copy latest backup to…": "_on_copy_backup",
            "Verify backups…": "_on_verify_backups",
            "Export recipe sheet…": "_on_export_recipe",
            "Print bucket label…": "_on_print_bucket_label",
            "Export shopping list…": "_on_export_shopping_list",
            "Recipe history…": "_on_open_recipe_history",
            "Import recipe from text…": "_on_import_recipe_text",
            "Undo bulk change…": "_on_undo_bulk_change",
            "Preferences…": "_on_preferences",
            "Search everything…": "_on_global_search",
            "Bench mode…": "_on_open_bench_mode",
            "Substitute a material…": "_on_open_substitution",
            "Import materials from a file…": "_on_import_materials",
            "Merge duplicate materials…": "_on_merge_materials",
            "Tag manager…": "_on_open_tag_manager",
            "Cone and temperature…": "_on_cone_converter",
            "New kiln load…": "_on_new_kiln_load",
            "Filter recipes by chemistry…": "_on_chemistry_filter",
            "Prediction vs outcome…": "_on_fit_history",
            "Defect guide…": "_on_defect_guide",
            "Photo cleanup…": "_on_photo_cleanup",
            "Library archive…": "_on_library_archive",
        }
        recorders = {name: MagicMock(name=name) for name in wired.values()}
        originals = {name: getattr(MainWindow, name) for name in recorders}
        for name, recorder in recorders.items():
            setattr(MainWindow, name, recorder)
        try:
            if draft.exists():
                draft.unlink()  # a stray draft would make construction prompt
            menu_window = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(str(workdir / "menu-settings.ini"), QSettings.Format.IniFormat)
                ),
            )
        finally:
            for name, original in originals.items():
                setattr(MainWindow, name, original)

        try:
            actions = {
                action.text().replace("&", ""): action
                for menu in menu_window.findChildren(QMenu)
                for action in menu.actions()
                if action.text()
            }
            for text, handler in wired.items():
                action = actions.get(text)
                if action is None:
                    check(f"the menu action reaches its handler: {text}", False, "no such action")
                    continue
                action.trigger()
                check(
                    f"the menu action reaches its handler: {text}",
                    recorders[handler].call_count == 1,
                    f"{handler} ran {recorders[handler].call_count} time(s)",
                )

            # Offscreen never grants focus, so watch the call the action's
            # lambda makes rather than asking where focus ended up.
            focus_recorder = MagicMock(name="setFocus")
            menu_window.recipe_search.setFocus = focus_recorder
            actions["Search recipes…"].trigger()
            check(
                "the menu action reaches its handler: Search recipes…",
                focus_recorder.call_count == 1,
                f"setFocus ran {focus_recorder.call_count} time(s)",
            )

            # Undo and Redo are wired to the editor's own history rather than a
            # window slot, so they are checked by effect.
            menu_window.editor.name_edit.setText("menu undo probe")
            menu_window.editor.flush_history()  # edits are coalesced until then
            menu_window.undo_action.trigger()
            check(
                "the menu action reaches its handler: Undo",
                menu_window.editor.name_edit.text() != "menu undo probe",
                menu_window.editor.name_edit.text(),
            )
            menu_window.redo_action.trigger()
            check(
                "the menu action reaches its handler: Redo",
                menu_window.editor.name_edit.text() == "menu undo probe",
                menu_window.editor.name_edit.text(),
            )
        finally:
            menu_window.editor.mark_clean()  # the undo probe left it modified
            menu_window.close()

        print("== the Save and sidebar buttons reach their handlers ==")
        # The menu table above stops at the menu bar. These buttons are wired
        # with their own clicked.connect lines, and save_btn is a local in
        # __init__ with no attribute to reach -- findChildren is the only way
        # to address it, which is exactly why its connection went unchecked.
        button_slots = {
            "New recipe": "_on_new_recipe",
            "Duplicate": "_on_duplicate_recipe",
            "Delete": "_on_delete_recipe",
            "Save recipe": "_on_save_recipe",
            "Inventory…": "_on_open_inventory",
            "Line Blend…": "_on_open_line_blend",
            "Triaxial Blend…": "_on_open_triaxial",
        }
        button_recorders = {name: MagicMock(name=name) for name in button_slots.values()}
        button_originals = {name: getattr(MainWindow, name) for name in button_recorders}
        for name, recorder in button_recorders.items():
            setattr(MainWindow, name, recorder)
        try:
            if draft.exists():
                draft.unlink()  # a stray draft would make construction prompt
            button_window = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(str(workdir / "button-settings.ini"), QSettings.Format.IniFormat)
                ),
            )
        finally:
            for name, original in button_originals.items():
                setattr(MainWindow, name, original)

        try:
            buttons: dict[str, QPushButton] = {}
            for button in button_window.findChildren(QPushButton):
                buttons.setdefault(button.text().replace("&", ""), button)
            for text, handler in button_slots.items():
                button = buttons.get(text)
                if button is None:
                    check(f"the button reaches its handler: {text}", False, "no such button")
                    continue
                button.click()
                check(
                    f"the button reaches its handler: {text}",
                    button_recorders[handler].call_count == 1,
                    f"{handler} ran {button_recorders[handler].call_count} time(s)",
                )
        finally:
            button_window.editor.mark_clean()
            button_window.close()

        print("== a dialog's result reaches the window ==")
        # Each dialog below has its own suite proving it emits. What no suite
        # proved is that the window connects to it -- so these fakes emit what
        # the real dialogs emit, after doing what the real dialogs do.

        class _FakeSignal:
            """A Qt signal stand-in: records slots, then calls them on emit."""

            def __init__(self) -> None:
                self.slots: list = []

            def connect(self, slot) -> None:
                self.slots.append(slot)

            def emit(self, *args) -> None:
                for slot in self.slots:
                    slot(*args)

        # -- Verify backups: restored(safety_path) -----------------------------
        verify_recipe = save_recipe(
            window.conn,
            Recipe(
                id=None,
                name="Verify restore victim",
                target_cone="cone 6",
                amount_unit="percent",
            ),
            [(kaolin_id, 100.0, "percent", False)],
        )
        window._refresh_library_views()
        window.open_recipe_by_id(verify_recipe)
        check(
            "the recipe is open before the verified restore",
            window.current_recipe_id == verify_recipe,
            str(window.current_recipe_id),
        )

        class _RestoringVerifyDialog:
            """Replaces the database, then emits the safety copy it kept."""

            def __init__(self, conn, _db_path, _parent=None):
                self.conn = conn
                self.restored = _FakeSignal()

            def exec(self) -> int:
                delete_recipe(self.conn, verify_recipe)
                self.restored.emit(str(workdir / "backup-before-restore.db"))
                return 1

        original_verify = main_window_module.BackupVerifyDialog
        main_window_module.BackupVerifyDialog = _RestoringVerifyDialog
        try:
            window._on_verify_backups()
        finally:
            main_window_module.BackupVerifyDialog = original_verify

        check(
            "a verified restore reaches the window",
            window.current_recipe_id is None,
            str(window.current_recipe_id),
        )
        check(
            "a verified restore clears the editor",
            window.editor.name_edit.text() == "",
            repr(window.editor.name_edit.text()),
        )
        check(
            "a verified restore says what happened",
            "Restored from a verified backup" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "a verified restore drops the replaced recipe from the sidebar",
            not any("Verify restore victim" in name for name in sidebar_names),
            str(sidebar_names),
        )

        # -- Undo bulk change: points_changed(label) ----------------------------
        journal_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Journal check", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 100.0, "percent", False)],
        )
        window._refresh_library_views()
        window.open_recipe_by_id(journal_recipe)
        # Rename behind the editor and journal that state, then rename again, so
        # the rollback has a name the editor has never seen.
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?", ("Journal check v2", journal_recipe)
        )
        window.conn.commit()
        journal_point = record_undo_point(window.conn, "Journal rollback")
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?", ("Journal check v3", journal_recipe)
        )
        window.conn.commit()

        class _RollingBackJournal:
            """Rolls the point back the way the real dialog does, then emits."""

            def __init__(self, conn, _parent=None):
                self.conn = conn
                self.undone = _FakeSignal()
                # Declared as well: if the window regresses to the wrong
                # signal, the check fails instead of raising at connect time.
                self.points_changed = _FakeSignal()

            def exec(self) -> int:
                restore_point(self.conn, journal_point)
                self.undone.emit("Journal rollback")
                return 1

        original_journal = main_window_module.UndoJournalDialog
        main_window_module.UndoJournalDialog = _RollingBackJournal
        try:
            window._on_undo_bulk_change()
        finally:
            main_window_module.UndoJournalDialog = original_journal

        check(
            "the journal's rollback reaches the reload",
            window.editor.name_edit.text() == "Journal check v2",
            window.editor.name_edit.text(),
        )
        check(
            "the journal's rollback says what it undid",
            "Rolled back: Journal rollback" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # -- Global search: recipeOpenRequested(recipe_id) ----------------------
        found_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Search target", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 50.0, "percent", False)],
        )
        window._refresh_library_views()

        class _OpeningSearchDialog:
            """Emits the recipe the user accepted, as the real dialog does."""

            created: list = []

            def __init__(self, _conn, _parent=None):
                self.recipeOpenRequested = _FakeSignal()
                self.firingSelected = _FakeSignal()
                self.materialSelected = _FakeSignal()
                _OpeningSearchDialog.created.append(self)

            def exec(self) -> int:
                self.recipeOpenRequested.emit(found_recipe)
                return 1

        original_search = main_window_module.GlobalSearchDialog
        main_window_module.GlobalSearchDialog = _OpeningSearchDialog
        try:
            window.editor.mark_clean()  # so a real guard prompt can never block this
            window._on_global_search()
        finally:
            main_window_module.GlobalSearchDialog = original_search

        check(
            "a search result opens its recipe",
            window.current_recipe_id == found_recipe,
            str(window.current_recipe_id),
        )
        check(
            "a search result opens the recipe in the editor",
            window.editor.name_edit.text() == "Search target",
            window.editor.name_edit.text(),
        )

        # The other two signals the dialog offers, on the same handler.
        search_dialog = _OpeningSearchDialog.created[-1]
        search_dialog.materialSelected.emit(kaolin_id)
        check(
            "a search material switches to the materials tab",
            window.side_tabs.currentWidget() is window.materials_browser,
            str(window.side_tabs.currentIndex()),
        )

        firing_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Search firing target", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 40.0, "percent", False)],
        )
        window._refresh_library_views()
        # (firing_test_id, recipe_id), the order the dialog emits them in.
        search_dialog.firingSelected.emit(1, firing_recipe)
        check(
            "a search firing opens its recipe",
            window.current_recipe_id == firing_recipe,
            str(window.current_recipe_id),
        )

        print("== the panels report back to the window ==")
        # Real widgets and their real signals: every one of these connects was
        # made in __init__ and no suite had ever fired it.

        # -- firing_history_panel.heroPhotoChanged(int) ------------------------
        # Open it first: a hero photo belongs to the recipe the panel is
        # showing, which is the open one, so the emit names a real association.
        window.open_recipe_by_id(found_recipe)
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?", ("Photo renamed", found_recipe)
        )
        window.conn.commit()
        window.firing_history_panel.heroPhotoChanged.emit(found_recipe)
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "a hero photo change rebuilds the sidebar",
            any(name.startswith("Photo renamed") for name in sidebar_names),
            str(sidebar_names),
        )
        check(
            "a hero photo change says so",
            "Recipe photo updated" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # -- clay_bodies_screen.changed() --------------------------------------
        add_clay_body(window.conn, ClayBody(id=None, name="Panel clay"))
        window.clay_bodies_screen.changed.emit()
        combo_texts = [
            window.chem_panel.clay_body_combo.itemText(i)
            for i in range(window.chem_panel.clay_body_combo.count())
        ]
        check(
            "a clay-body change reaches the chemistry panel",
            any(text.startswith("Panel clay") for text in combo_texts),
            str(combo_texts),
        )

        # -- recipe_log_screen.recipeOpenRequested(int) ------------------------
        # A different recipe than the one the hero check left open, so the
        # switch is observable rather than already satisfied.
        window.recipe_log_screen.recipeOpenRequested.emit(firing_recipe)
        check(
            "the recipe log's open request opens that recipe",
            window.current_recipe_id == firing_recipe,
            str(window.current_recipe_id),
        )

        # -- PreferencesDialog.saved() -----------------------------------------
        class _SavingPreferences:
            """Writes the setting then emits, as the real dialog's OK does."""

            def __init__(self, settings, _parent=None):
                self._settings = settings
                self.saved = _FakeSignal()

            def exec(self) -> int:
                self._settings.set_draft_autosave_seconds(4)
                self.saved.emit()
                return 1

        original_prefs = main_window_module.PreferencesDialog
        main_window_module.PreferencesDialog = _SavingPreferences
        try:
            window._on_preferences()
        finally:
            main_window_module.PreferencesDialog = original_prefs
        check(
            "saving preferences applies the draft interval",
            window.editor._draft_timer.interval()
            == window.settings.draft_autosave_ms()
            == 4000,
            f"timer={window.editor._draft_timer.interval()} "
            f"settings={window.settings.draft_autosave_ms()}",
        )

        print("== the draft autosave round trip ==")
        if draft.exists():
            draft.unlink()
        draft_settings = AppSettings(
            QSettings(str(workdir / "draft-settings.ini"), QSettings.Format.IniFormat)
        )
        draft_win = MainWindow(db_path, settings=draft_settings)
        try:
            draft_win.open_recipe_by_id(recipe_id)
            draft_win.editor.set_draft_interval_ms(250)
            draft_win.editor.name_edit.setText("Draft probe")
            QTest.qWait(600)  # let the debounce timer fire on its own
            payload = read_draft(draft)
            check("the debounce timer writes a draft without a flush", payload is not None, str(draft))
            state = (payload or {}).get("state") or {}
            check(
                "the draft carries the unsaved edit and its recipe",
                state.get("name") == "Draft probe"
                and (payload or {}).get("recipe_id") == recipe_id,
                str(payload),
            )
        finally:
            # Not mark_clean(): that is the editor's "this was saved, drop the
            # draft" signal, and the draft is exactly what the next window
            # needs to find.
            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_DISCARD
            )
            draft_win.close()
            main_window_module.ask_unsaved_changes = original_ask

        class _RecoveryBox:
            """Stands in for the recovery dialog; `answer` chooses the click."""

            answer = "Recover"
            Icon = RealQMessageBox.Icon
            ButtonRole = RealQMessageBox.ButtonRole
            created: list["_RecoveryBox"] = []

            def __init__(self, _parent=None):
                self.texts: dict[str, str] = {}
                self.buttons: dict[str, object] = {}
                self.clicked = None
                _RecoveryBox.created.append(self)

            def setWindowTitle(self, title):
                self.texts["title"] = title

            def setIcon(self, _icon):
                pass

            def setText(self, text):
                self.texts["text"] = text

            def setInformativeText(self, text):
                self.texts["info"] = text

            def addButton(self, label, _role):
                self.buttons[label] = object()
                return self.buttons[label]

            def setDefaultButton(self, _button):
                pass

            def exec(self):
                self.clicked = self.buttons.get(_RecoveryBox.answer)

            def clickedButton(self):
                return self.clicked

        original_box = main_window_module.QMessageBox
        main_window_module.QMessageBox = _RecoveryBox
        recover_win = None
        try:
            recover_win = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(str(workdir / "recover-settings.ini"), QSettings.Format.IniFormat)
                ),
            )
            check("a draft at startup is offered back", bool(_RecoveryBox.created))
            offered = _RecoveryBox.created[0].texts if _RecoveryBox.created else {}
            check(
                "the offer names the recipe the draft belongs to",
                "Draft probe" in offered.get("text", ""),
                str(offered),
            )
            check(
                "recovering opens the recipe the draft belongs to",
                recover_win.current_recipe_id == recipe_id,
                str(recover_win.current_recipe_id),
            )
            check(
                "recovering restores the draft's edits",
                recover_win.editor.name_edit.text() == "Draft probe",
                recover_win.editor.name_edit.text(),
            )
            check("recovering clears the draft", not draft.exists())
            check("recovered edits still count as unsaved", recover_win.editor.is_modified())
        finally:
            main_window_module.QMessageBox = original_box
            if recover_win is not None:
                recover_win.editor.mark_clean()  # recovery leaves it modified
                recover_win.close()

        write_draft(draft, draft_payload({"name": "Draft discarded"}, recipe_id, "2026-12-07T09:00:00"))
        _RecoveryBox.answer = "Discard"
        _RecoveryBox.created.clear()
        main_window_module.QMessageBox = _RecoveryBox
        discard_win = None
        try:
            discard_win = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(str(workdir / "discard-settings.ini"), QSettings.Format.IniFormat)
                ),
            )
            check("discarding clears the draft", not draft.exists())
            check(
                "discarding does not put the draft's edits in the editor",
                discard_win.editor.name_edit.text() != "Draft discarded",
                discard_win.editor.name_edit.text(),
            )
        finally:
            main_window_module.QMessageBox = original_box
            if discard_win is not None:
                discard_win.editor.mark_clean()
                discard_win.close()

        print("== a draft whose recipe was deleted still comes back ==")
        write_draft(
            draft,
            draft_payload({"name": "Orphan draft"}, 999_999, "2026-12-07T09:30:00"),
        )
        _RecoveryBox.answer = "Recover"
        _RecoveryBox.created.clear()
        main_window_module.QMessageBox = _RecoveryBox
        orphan_win = None
        try:
            orphan_win = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(str(workdir / "orphan-settings.ini"), QSettings.Format.IniFormat)
                ),
            )
            check("a draft for a deleted recipe is still offered", bool(_RecoveryBox.created))
            check(
                "the orphan draft's edits come back",
                orphan_win.editor.name_edit.text() == "Orphan draft",
                orphan_win.editor.name_edit.text(),
            )
            check(
                "an orphan draft opens no recipe",
                orphan_win.current_recipe_id is None,
                str(orphan_win.current_recipe_id),
            )
            check(
                "an orphan draft leaves the sidebar empty",
                orphan_win.recipe_list.currentItem() is None,
                str(orphan_win.recipe_list.currentRow()),
            )
            check(
                "an orphan draft does not leave the firing panel on a recipe",
                orphan_win.firing_history_panel._recipe_id is None,
                str(orphan_win.firing_history_panel._recipe_id),
            )
            check("recovering an orphan draft clears it", not draft.exists())
        finally:
            main_window_module.QMessageBox = original_box
            if orphan_win is not None:
                orphan_win.editor.mark_clean()
                orphan_win.close()
    finally:
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
