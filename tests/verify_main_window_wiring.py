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
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QMenu,
    QMessageBox as RealQMessageBox,
    QPushButton,
    QWidget,
)

import ui.firing_history_panel as firing_history_panel_module
import ui.main_window as main_window_module
import ui.recipe_editor as recipe_editor
from core import phone_import
from core.buckets import Bucket, add_bucket, bucket_choice_dry_sg_note, bucket_choice_label, delete_bucket, list_buckets_for_recipe
from core.database import init_db
from core.specific_gravity import DEFAULT_TARGET_SG
from core.library_health import (
    DUPLICATE_MATERIALS,
    LOW_STOCK,
    MATERIALS_AUDIT,
    STARTER_ALIASES,
    STALE_BACKUP,
    UNUSED_PHOTOS,
)
from ui_dialog_support import table_state
from core.material_merge import merge_materials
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
    delete_recipe,
    duplicate_recipe,
    get_material_by_name,
    get_recipe,
    save_recipe,
    set_recipe_dry_material_sg,
    set_recipe_hero_photo,
)
from core.projects import add_project, set_recipe_project
from core.recipe_import import PERCENT
from core.seed import seed_materials
from core.undo_journal import list_undo_points, record_undo_point, restore_point
from ui.editor_history import clear_draft, draft_payload, read_draft, write_draft
from ui.inventory_logic import MaterialNeed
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


def menu_action(window, text: str):
    """The action carrying this label, as the menu bar actually holds it."""
    for menu in window.findChildren(QMenu):
        for action in menu.actions():
            if action.text().replace("&", "") == text:
                return action
    return None


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_main_window_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    recipe_id = add_recipe(conn, Recipe(id=None, name="Wiring clear", target_cone="cone 6"))
    add_recipe(conn, Recipe(id=None, name="Never fired matte", target_cone="cone 6"))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-08-20"))
    add_bucket(
        conn,
        Bucket(
            recipe_id=recipe_id,
            mixed_on="2026-08-19",
            batch_grams=2000,
            specific_gravity=1.43,
            grams_left=800,
        ),
    )
    add_bucket(
        conn,
        Bucket(
            recipe_id=recipe_id,
            mixed_on="2026-08-01",
            batch_grams=1000,
            specific_gravity=1.30,
            grams_left=500,
        ),
    )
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
        for label in (
            "Kiln Log",
            "Variants",
            "Materials Audit",
            "Firing History",
            "Glaze Buckets",
        ):
            check(f"tab present: {label}", label in labels, str(labels))

        from ui.screen_fit import screen_room

        room_width, room_height = screen_room()
        check(
            "the main window opens inside the screen",
            window.width() <= room_width and window.height() <= room_height,
            f"{window.width()}x{window.height()} in {room_width}x{room_height}",
        )

        print("== a library check row opens the place that fixes it ==")
        kaolin = get_material_by_name(window.conn, "EPK Kaolin")
        with patch.object(
            window.materials_audit_screen, "select_material", return_value=True
        ) as select:
            window._open_library_fix(MATERIALS_AUDIT, "EPK Kaolin")
        check(
            "the audit row opens the Materials Audit tab",
            window.side_tabs.currentWidget() is window.materials_audit_screen,
            "wrong tab",
        )
        check(
            "the audit row selects that material",
            select.called and select.call_args.args[0] == kaolin.id,
            str(select.call_args),
        )

        screen = MagicMock(name="inventory screen")
        window.inventory_screen = screen
        try:
            with patch.object(window, "_on_open_inventory") as open_inventory:
                window._open_library_fix(LOW_STOCK, "EPK Kaolin")
            check("the low-stock row opens Inventory", open_inventory.called, "not opened")
            check(
                "the low-stock row selects that material",
                screen.select_material.called
                and screen.select_material.call_args.args[0] == kaolin.id,
                str(screen.select_material.call_args),
            )
        finally:
            window.inventory_screen = None

        with patch.object(window, "_merge_materials") as merge:
            window._open_library_fix(DUPLICATE_MATERIALS, "Frit 3134 / Frit-3134")
        check(
            "the duplicate row opens the merge window on that pair",
            merge.called and merge.call_args.args[0] == ("Frit 3134", "Frit-3134"),
            str(merge.call_args),
        )

        with patch.object(window, "_photo_cleanup") as cleanup:
            window._open_library_fix(UNUSED_PHOTOS, "recipe_files/1/orphan.jpg")
        check(
            "the photo row opens Photo cleanup on that file",
            cleanup.called and cleanup.call_args.args[0] == "recipe_files/1/orphan.jpg",
            str(cleanup.call_args),
        )

        with patch.object(window, "_on_backup_now") as backup_now, patch(
            "ui.main_window.QMessageBox.question",
            return_value=RealQMessageBox.StandardButton.No,
        ):
            window._open_library_fix(STALE_BACKUP, "Database backup")
        check(
            "the backup row asks before it writes",
            not backup_now.called,
            "backed up without asking",
        )

        with patch.object(window, "_on_backup_now") as backup_now, patch(
            "ui.main_window.QMessageBox.question",
            return_value=RealQMessageBox.StandardButton.Yes,
        ):
            window._open_library_fix(STALE_BACKUP, "Database backup")
        check("the backup row backs up when the user agrees", backup_now.called, "not backed up")

        with patch.object(window, "_on_add_seed_aliases") as aliases:
            window._open_library_fix(STARTER_ALIASES, "Silica")
        check("the alias row opens the starter-alias command", aliases.called, "not opened")

        window._update_library_state()
        check(
            "the status bar carries the library count",
            not window.check_label.isHidden()
            and "library" in window.check_label.text().lower(),
            window.check_label.text(),
        )
        check(
            "the title carries the library count too",
            "library" in window.windowTitle().lower(),
            window.windowTitle(),
        )

        print("== bucket numbers reach the bench sheet ==")
        # The one seam between the new tab and the printed sheet: the sheet
        # reads the recipe's newest bucket record, not the editor's fields.
        page = window._bench_sheet_page(get_recipe(window.conn, recipe_id))
        check(
            "the bench sheet carries the bucket's specific gravity",
            "Bucket SG" in page and "1.43" in page,
            "Bucket SG missing",
        )
        check(
            "the bench sheet carries the amount left",
            "Left in bucket" in page and "800 g" in page,
            "amount left missing",
        )

        print("== choosing which bucket to print ==")
        buckets = list_buckets_for_recipe(window.conn, recipe_id)
        check("the recipe has two buckets", len(buckets) == 2, str(len(buckets)))
        older = buckets[-1]
        with patch(
            "ui.main_window.QInputDialog.getItem",
            return_value=(bucket_choice_label(older), True),
        ) as ask:
            picked, proceed = window._choose_bucket(get_recipe(window.conn, recipe_id))
        check(
            "the picker returns the bucket the user chose",
            proceed and picked is not None and picked.id == older.id,
            "None" if picked is None else str(picked.id),
        )
        dry_note = bucket_choice_dry_sg_note(None)
        check(
            "the picker question holds the dry-material SG note when the recipe has none",
            ask.called and dry_note is not None and dry_note in ask.call_args.args[2],
            str(ask.call_args.args[2]) if ask.called else "not called",
        )
        with patch("ui.main_window.QInputDialog.getItem", return_value=("", False)):
            picked, proceed = window._choose_bucket(get_recipe(window.conn, recipe_id))
        check(
            "cancelling the picker does not print",
            not proceed and picked is None,
            f"proceed={proceed}, picked={picked}",
        )
        set_recipe_dry_material_sg(window.conn, recipe_id, 1.5)
        try:
            with patch(
                "ui.main_window.bucket_choice_label", wraps=bucket_choice_label
            ) as labeler, patch(
                "ui.main_window.QInputDialog.getItem",
                return_value=(bucket_choice_label(older, 1.5), True),
            ) as ask_dry:
                window._choose_bucket(get_recipe(window.conn, recipe_id))
            check(
                "the picker compares each bucket with the recipe's dry-material SG",
                labeler.called
                and labeler.call_args.kwargs.get("dry_material_sg") == 1.5,
                str(labeler.call_args) if labeler.called else "not called",
            )
            check(
                "the picker question leaves the note out once the recipe has its own dry-material SG",
                ask_dry.called and dry_note is not None and dry_note not in ask_dry.call_args.args[2],
                str(ask_dry.call_args.args[2]) if ask_dry.called else "not called",
            )
        finally:
            set_recipe_dry_material_sg(window.conn, recipe_id, None)
        older_page = window._bench_sheet_page(get_recipe(window.conn, recipe_id), older)
        check(
            "the sheet names the chosen bucket, not the newest",
            "2026-08-01" in older_page and "1.30" in older_page and "2026-08-19" not in older_page,
            "chosen bucket not named",
        )

        print("== Water to add limit note ==")
        material_ids = sorted(window.cache.as_dict())[:2]
        unreachable_recipe = Recipe(
            id=None,
            name="Unreachable sheet",
            target_cone="cone 6",
            items=[
                RecipeItem(id=None, recipe_id=0, material_id=material_ids[0], amount=60.0),
                RecipeItem(id=None, recipe_id=0, material_id=material_ids[1], amount=40.0),
            ],
            dry_material_sg=2.0,
        )
        reachable_bucket = Bucket(
            recipe_id=0, mixed_on="2026-08-24", batch_grams=1000, specific_gravity=1.42, target_sg=1.5
        )
        reachable_page = window._bench_sheet_page(unreachable_recipe, reachable_bucket)
        check(
            "the sheet shows Water to add when the bucket target SG is below the dry-material SG",
            "Water to add" in reachable_page and "Target SG must be below" not in reachable_page,
            "Water to add missing" if "Water to add" not in reachable_page else "limit note shown",
        )
        unreachable_bucket = Bucket(
            recipe_id=0, mixed_on="2026-08-25", batch_grams=1000, specific_gravity=1.42, target_sg=2.0
        )
        unreachable_page = window._bench_sheet_page(unreachable_recipe, unreachable_bucket)
        check(
            "the sheet shows the limit note instead of Water to add when the bucket target SG cannot be reached",
            "Water to add" not in unreachable_page
            and "Target SG must be below the dry-material SG 2." in unreachable_page,
            "limit note missing" if "Target SG must be below the dry-material SG 2." not in unreachable_page else "water row shown",
        )

        print("== menus ==")
        menus = [action.text().replace("&", "") for action in window.menuBar().actions()]
        check("Edit menu exists", "Edit" in menus, str(menus))
        check("Tools menu exists", "Tools" in menus, str(menus))
        check("Help menu exists", "Help" in menus, str(menus))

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

        print("== firing tests refresh the sidebar badge at once ==")

        def sidebar_state(recipe_id: int) -> tuple[str, str]:
            for index in range(window.recipe_list.count()):
                item = window.recipe_list.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == recipe_id:
                    return item.text(), item.toolTip()
            return "", ""

        def current_sidebar_id():
            current = window.recipe_list.currentItem()
            return (
                current.data(Qt.ItemDataRole.UserRole)
                if current is not None
                else None
            )

        never_item = next(
            window.recipe_list.item(index)
            for index in range(window.recipe_list.count())
            if window.recipe_list.item(index).text().startswith("Never fired matte")
        )
        never_id = never_item.data(Qt.ItemDataRole.UserRole)
        selected_before = current_sidebar_id()
        original_panel_recipe = window.firing_history_panel._recipe_id

        class _SavingFiringDialog:
            saved_id = None

            def __init__(self, conn, recipe_id, parent=None, existing_test=None):
                self.conn = conn
                self.recipe_id = recipe_id
                self.existing_test = existing_test

            def exec(self) -> int:
                if self.existing_test is None:
                    _SavingFiringDialog.saved_id = add_firing_test(
                        self.conn,
                        FiringTest(
                            id=None,
                            recipe_id=self.recipe_id,
                            date_fired="2026-09-01",
                            cone_fired="6",
                        ),
                    )
                else:
                    self.conn.execute(
                        "UPDATE firing_tests SET date_fired = ? WHERE id = ?",
                        ("2026-09-02", self.existing_test.id),
                    )
                    self.conn.commit()
                return 1

        class _YesBox:
            StandardButton = RealQMessageBox.StandardButton

            @staticmethod
            def question(*_args, **_kwargs):
                return RealQMessageBox.StandardButton.Yes

        original_firing_dialog = firing_history_panel_module.FiringTestDialog
        original_firing_box = firing_history_panel_module.QMessageBox
        try:
            panel = window.firing_history_panel
            panel.set_recipe(never_id)
            firing_history_panel_module.FiringTestDialog = _SavingFiringDialog
            firing_history_panel_module.QMessageBox = _YesBox
            before_text, _before_tip = sidebar_state(never_id)

            panel._on_add_clicked()
            added_id = _SavingFiringDialog.saved_id
            add_text, add_tip = sidebar_state(never_id)
            check(
                "saving a firing test clears its never-fired badge at once",
                "never fired" in before_text
                and added_id is not None
                and add_text.startswith("Never fired matte")
                and "never fired" not in add_text
                and "1 firing test(s); last fired 2026-09-01" in add_tip
                and current_sidebar_id() == selected_before,
                f"text={add_text!r} tip={add_tip!r} "
                f"selected={current_sidebar_id()}/{selected_before}",
            )

            panel._on_edit_clicked(added_id)
            edit_text, edit_tip = sidebar_state(never_id)
            check(
                "editing a firing test refreshes its sidebar tooltip at once",
                "never fired" not in edit_text
                and "1 firing test(s); last fired 2026-09-02" in edit_tip
                and current_sidebar_id() == selected_before,
                f"text={edit_text!r} tip={edit_tip!r} "
                f"selected={current_sidebar_id()}/{selected_before}",
            )

            panel._on_delete_clicked(added_id)
            delete_text, delete_tip = sidebar_state(never_id)
            check(
                "deleting a firing test restores its never-fired badge at once",
                delete_text == "Never fired matte  ·  never fired"
                and delete_tip == "No firing tests recorded yet"
                and current_sidebar_id() == selected_before,
                f"text={delete_text!r} tip={delete_tip!r} "
                f"selected={current_sidebar_id()}/{selected_before}",
            )
        finally:
            firing_history_panel_module.FiringTestDialog = original_firing_dialog
            firing_history_panel_module.QMessageBox = original_firing_box
            if _SavingFiringDialog.saved_id is not None:
                window.conn.execute(
                    "DELETE FROM firing_tests WHERE id = ?",
                    (_SavingFiringDialog.saved_id,),
                )
                window.conn.commit()
            window.firing_history_panel.set_recipe(original_panel_recipe)
            window._reload_recipe_list(select_id=window.current_recipe_id)

        print("== the project filter narrows the sidebar ==")
        project_recipe = window.recipe_list.item(0).data(Qt.ItemDataRole.UserRole)
        wiring_project = add_project(window.conn, "Wiring project")
        set_recipe_project(window.conn, project_recipe, wiring_project)
        window._refresh_project_filter()
        project_index = window.project_filter.findData(wiring_project)
        check("the project filter lists a new project", project_index >= 0, str(project_index))
        window.project_filter.setCurrentIndex(project_index)
        shown = [
            window.recipe_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(window.recipe_list.count())
        ]
        check("choosing a project narrows the sidebar to it", shown == [project_recipe], str(shown))
        window.project_filter.setCurrentIndex(window.project_filter.findData("unfiled"))
        shown = [
            window.recipe_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(window.recipe_list.count())
        ]
        check("unfiled leaves the assigned recipe out", project_recipe not in shown, str(shown))
        window.project_filter.setCurrentIndex(0)
        shown = [
            window.recipe_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(window.recipe_list.count())
        ]
        check("all recipes shows it again", project_recipe in shown, str(shown))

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
        log_layout = table_state(window.recipe_log_screen.table)
        check(
            "the recipe log table keeps one-line rows with every cell readable",
            window.recipe_log_screen.table.rowCount() > 0
            and len(log_layout["row_heights"]) == 1
            and not window.recipe_log_screen.table.wordWrap()
            and log_layout["tooltips"],
            str(log_layout),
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

        print("== a phone import is one undoable change ==")

        class _FakeSignal:
            def __init__(self) -> None:
                self._slots = []

            def connect(self, slot) -> None:
                self._slots.append(slot)

            def emit(self, value) -> None:
                for slot in self._slots:
                    slot(value)

        class _PhoneDialog:
            """Writes a recipe, as the real dialog would, and reports it."""

            changed = True
            asked: list[str] = []

            def __init__(self, conn, *_args):
                self.conn = conn
                self.imported = _FakeSignal()

            def load_newest_when_shown(self) -> None:
                _PhoneDialog.asked.append("newest")

            def load_file(self, path) -> bool:
                _PhoneDialog.asked.append(f"file {Path(path).name}")
                return True

            def exec(self) -> int:
                save_recipe(
                    self.conn,
                    Recipe(
                        id=None,
                        name="From the phone",
                        target_cone="cone 6",
                        amount_unit="percent",
                    ),
                    [(target_id, 50.0, "percent", False)],
                )
                self.imported.emit("Phone recipes: 1 added.")
                return 1

        # Through the File menu action, not the handler: bound straight to a
        # handler that takes an optional path, the action handed it its checked
        # flag and the item did nothing. The handler call would hide that.
        phone_menu_action = menu_action(window, "Import phone recipes…")
        check(
            "the File menu holds the phone import entry",
            phone_menu_action is not None,
            "no such action",
        )
        original_phone_dialog = main_window_module.PhoneImportDialog
        main_window_module.PhoneImportDialog = _PhoneDialog
        phone_history_calls: list = []
        original_phone_history = window.firing_history_panel.set_recipe

        def _record_phone_history(recipe_id):
            phone_history_calls.append(recipe_id)
            original_phone_history(recipe_id)

        window.firing_history_panel.set_recipe = _record_phone_history
        try:
            phone_menu_action.trigger()
        finally:
            main_window_module.PhoneImportDialog = original_phone_dialog
            window.firing_history_panel.set_recipe = original_phone_history

        check(
            "a phone import refreshes the Firing History tab",
            phone_history_calls == [window.current_recipe_id],
            str(phone_history_calls),
        )
        check(
            "the window asks for the newest file in Downloads",
            _PhoneDialog.asked == ["newest"],
            str(_PhoneDialog.asked),
        )
        check(
            "the import wrote its recipe",
            window.conn.execute(
                "SELECT id FROM recipes WHERE name = 'From the phone'"
            ).fetchone()
            is not None,
        )
        phone_labels = [point.label for point in list_undo_points(window.conn)]
        check(
            "the import left one undo point named for it, newest first",
            phone_labels == ["Phone import", "Merge materials"],
            str(phone_labels),
        )
        check(
            "the import reports what it did",
            window.statusBar().currentMessage() == "Phone recipes: 1 added.",
            window.statusBar().currentMessage(),
        )

        restore_point(window.conn, list_undo_points(window.conn)[0].id)
        check(
            "undo takes the imported recipe back",
            window.conn.execute(
                "SELECT id FROM recipes WHERE name = 'From the phone'"
            ).fetchone()
            is None,
        )
        before_noop = [point.label for point in list_undo_points(window.conn)]

        class _NothingToDoDialog(_PhoneDialog):
            changed = False

            def exec(self) -> int:
                self.imported.emit("Phone recipes: 1 already in your library.")
                return 1

        main_window_module.PhoneImportDialog = _NothingToDoDialog
        try:
            phone_menu_action.trigger()
        finally:
            main_window_module.PhoneImportDialog = original_phone_dialog
        leftovers = [point.label for point in list_undo_points(window.conn)]
        check(
            "an import that wrote nothing leaves no undo point",
            leftovers == before_noop,
            str(leftovers),
        )

        class _TwoFileDialog(_PhoneDialog):
            """Two files in one window: two history lines, one undo point."""

            def exec(self) -> int:
                for number in (1, 2):
                    save_recipe(
                        self.conn,
                        Recipe(
                            id=None,
                            name=f"Multi {number}",
                            amount_unit="percent",
                        ),
                        [(target_id, 10.0 * number, "percent", False)],
                    )
                    phone_import.record_import(
                        self.conn,
                        phone_import.PhoneExport(
                            made="2026-12-16",
                            path=Path(f"phone-recipes-{number}.json"),
                        ),
                        phone_import.ImportSummary(added=1),
                    )
                self.imported.emit("Two files: 2 added.")
                return 1

        main_window_module.PhoneImportDialog = _TwoFileDialog
        try:
            phone_menu_action.trigger()
        finally:
            main_window_module.PhoneImportDialog = original_phone_dialog
        runs = [
            (row["file_name"], row["undo_point"])
            for row in window.conn.execute(
                "SELECT file_name, undo_point FROM phone_import_runs ORDER BY id"
            ).fetchall()
        ]
        check(
            "both files' lines share the one undo point",
            len(runs) == 2
            and bool(runs[0][1])
            and runs[0][1] == runs[1][1],
            str(runs),
        )
        restore_point(window.conn, list_undo_points(window.conn)[0].id)
        names = sorted(
            row["name"]
            for row in window.conn.execute("SELECT name FROM recipes").fetchall()
        )
        check(
            "one undo takes both files back",
            "Multi 1" not in names and "Multi 2" not in names,
            str(names),
        )
        undone = [
            bool(row["undone_at"])
            for row in window.conn.execute(
                "SELECT undone_at FROM phone_import_runs ORDER BY id"
            ).fetchall()
        ]
        check(
            "and both history lines say undone",
            len(undone) == 2 and all(undone),
            str(undone),
        )

        class _CopiesDialog:
            shown = 0
            chosen = None

            def __init__(self, conn, *_args):
                self.conn = conn

            def exec(self) -> int:
                _CopiesDialog.shown += 1
                return 1

        file_menu = next(
            menu for menu in window.findChildren(QMenu) if "File" in menu.title()
        )
        file_actions = file_menu.actions()
        labels = [action.text() for action in file_actions]
        check(
            "the File menu shows the copies kept from phone files",
            "Phone import copies…" in labels,
            str(labels),
        )
        original_copies = main_window_module.PhoneCopiesDialog
        main_window_module.PhoneCopiesDialog = _CopiesDialog
        try:
            [
                action
                for action in file_actions
                if action.text() == "Phone import copies…"
            ][0].trigger()
        finally:
            main_window_module.PhoneCopiesDialog = original_copies
        check("and it opens the window", _CopiesDialog.shown == 1, str(_CopiesDialog.shown))

        # Bringing a copy in from that window opens the import on that file,
        # with no file picker.
        kept = Path("C:/Users/jdbur/AppData/Local/Temp/phone_imports/phone-recipes-2026-12-10.json")

        class _CopyPicked(_CopiesDialog):
            chosen = kept

        main_window_module.PhoneCopiesDialog = _CopyPicked
        main_window_module.PhoneImportDialog = _PhoneDialog
        _PhoneDialog.asked.clear()
        before_pick = [point.label for point in list_undo_points(window.conn)]
        try:
            window._on_show_phone_copies()
        finally:
            main_window_module.PhoneCopiesDialog = original_copies
            main_window_module.PhoneImportDialog = original_phone_dialog
        check(
            "the copy you picked is the file the import window loads",
            _PhoneDialog.asked == ["file phone-recipes-2026-12-10.json"],
            str(_PhoneDialog.asked),
        )
        labels_now = [point.label for point in list_undo_points(window.conn)]
        check(
            "and it came in as one undoable change",
            labels_now.count("Phone import") == before_pick.count("Phone import") + 1,
            f"{before_pick} -> {labels_now}",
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
            "Check my library…",
            "Filter recipes by chemistry…",
            "Prediction vs outcome…",
            "Defect guide…",
            "Photo cleanup…",
            "Library archive…",
            "Glaze limits…",
            "Solve from target UMF…",
            "Kiln schedules…",
            "Physical tests…",
            "Projects…",
        ):
            check(f"Tools offers {label}", label in tool_texts, str(tool_texts))
        for label in ("Export recipe card…", "Export recipe as text…"):
            check(f"File offers {label}", label in file_texts, str(file_texts))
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
            "Import phone recipes…": "_on_import_phone_recipes",
            "Undo bulk change…": "_on_undo_bulk_change",
            "Preferences…": "_on_preferences",
            "Search everything…": "_on_global_search",
            "Bench mode…": "_on_open_bench_mode",
            "Substitute a material…": "_on_open_substitution",
            "Import materials from a file…": "_on_import_materials",
            "Import the bundled material list…": "_on_import_bundled_materials",
            "Add missing starter materials…": "_on_add_seed_materials",
            "Add starter aliases to existing materials…": "_on_add_seed_aliases",
            "Merge duplicate materials…": "_on_merge_materials",
            "Tag manager…": "_on_open_tag_manager",
            "Cone and temperature…": "_on_cone_converter",
            "New kiln load…": "_on_new_kiln_load",
            "Filter recipes by chemistry…": "_on_chemistry_filter",
            "Prediction vs outcome…": "_on_fit_history",
            "Defect guide…": "_on_defect_guide",
            "Check my library…": "_on_check_library",
            "Photo cleanup…": "_on_photo_cleanup",
            "Library archive…": "_on_library_archive",
            "Glaze limits…": "_on_open_glaze_limits",
            "Solve from target UMF…": "_on_open_target_solver",
            "Kiln schedules…": "_on_open_schedule_library",
            "Physical tests…": "_on_open_physical_tests",
            "Projects…": "_on_open_projects",
            "Export recipe card…": "_on_export_recipe_card",
            "Export recipe as text…": "_on_export_recipe_text",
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

            # The phone import handler takes an optional path, so Qt hands it
            # the action's checked flag unless the menu binds a call with no
            # argument. Bound straight to the handler, the item did nothing:
            # the path arrived as False and the window failed on it.
            phone_recorder = recorders["_on_import_phone_recipes"]
            check(
                "the phone import menu action hands over no checked flag",
                phone_recorder.call_args is not None
                and phone_recorder.call_args.args == ()
                and phone_recorder.call_args.kwargs == {},
                str(phone_recorder.call_args),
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
        window.editor.name_edit.setText("Unsaved edit")
        opened_journals: list = []

        class _NoJournal:
            def __init__(self, *_a, **_k):
                opened_journals.append(1)
                self.undone = _FakeSignal()
                self.points_changed = _FakeSignal()

            def exec(self) -> int:
                return 0

        original_ask = main_window_module.ask_unsaved_changes
        original_journal = main_window_module.UndoJournalDialog
        main_window_module.ask_unsaved_changes = (
            lambda _parent, _name: main_window_module.UNSAVED_CANCEL
        )
        main_window_module.UndoJournalDialog = _NoJournal
        try:
            window._on_undo_bulk_change()
        finally:
            main_window_module.ask_unsaved_changes = original_ask
            main_window_module.UndoJournalDialog = original_journal
        check(
            "undo bulk change does not discard unsaved editor edits",
            opened_journals == [] and window.editor.name_edit.text() == "Unsaved edit",
            f"opened={opened_journals} name={window.editor.name_edit.text()!r}",
        )
        window.editor.name_edit.setText("Journal check")
        window.editor.mark_clean()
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
                self.testRecordSelected = _FakeSignal()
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

        test_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Search physical test target", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 30.0, "percent", False)],
        )
        window._refresh_library_views()

        class _RecordingTestRecords:
            """Records the record it was asked to select, without a modal dialog."""

            created: list = []

            def __init__(self, _conn, recipe_id, _parent=None):
                self.recipe_id = recipe_id
                self.selected = None
                self.opened = False
                _RecordingTestRecords.created.append(self)

            def select_record(self, record_id):
                self.selected = record_id

            def exec(self):
                self.opened = True
                return 1

        original_records = main_window_module.TestRecordsDialog
        refresh_log = MagicMock()
        original_refresh = window.recipe_log_screen.refresh
        main_window_module.TestRecordsDialog = _RecordingTestRecords
        window.recipe_log_screen.refresh = refresh_log
        try:
            window.editor.mark_clean()
            search_dialog.testRecordSelected.emit(7, test_recipe)
        finally:
            main_window_module.TestRecordsDialog = original_records
            window.recipe_log_screen.refresh = original_refresh

        check(
            "a search physical test opens its recipe",
            window.current_recipe_id == test_recipe,
            str(window.current_recipe_id),
        )
        check(
            "a search physical test opens the tests dialog",
            _RecordingTestRecords.created
            and _RecordingTestRecords.created[-1].opened
            and _RecordingTestRecords.created[-1].recipe_id == test_recipe,
            str(_RecordingTestRecords.created[-1].__dict__) if _RecordingTestRecords.created else "none",
        )
        check(
            "a search physical test selects the matching record",
            _RecordingTestRecords.created and _RecordingTestRecords.created[-1].selected == 7,
            str(_RecordingTestRecords.created[-1].selected) if _RecordingTestRecords.created else "none",
        )
        check(
            "closing the tests dialog refreshes the Recipe Log",
            refresh_log.call_count == 1,
            str(refresh_log.call_count),
        )

        cancel_recipe = save_recipe(
            window.conn,
            Recipe(id=None, name="Search test cancel target", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 20.0, "percent", False)],
        )
        window._refresh_library_views()
        window.editor.name_edit.setText("Unsaved search edit")
        before_cancel = len(_RecordingTestRecords.created)
        original_ask = main_window_module.ask_unsaved_changes
        main_window_module.ask_unsaved_changes = (
            lambda _parent, _name: main_window_module.UNSAVED_CANCEL
        )
        try:
            search_dialog.testRecordSelected.emit(8, cancel_recipe)
        finally:
            main_window_module.ask_unsaved_changes = original_ask
            window.editor.mark_clean()
        check(
            "a cancelled recipe switch leaves the tests dialog closed",
            len(_RecordingTestRecords.created) == before_cancel,
            str(len(_RecordingTestRecords.created)),
        )
        check(
            "a cancelled recipe switch keeps the open recipe",
            window.current_recipe_id == test_recipe,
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

        print("== Check my library and the chemistry panel use the window's settings ==")
        check(
            "the chemistry panel uses the window's settings",
            window.chem_panel._settings is window.settings,
            repr(window.chem_panel._settings),
        )

        class _LibraryCheckRecorder:
            created: list = []

            def __init__(
                self, conn, db_path, parent=None, backup_stale_days=None, now=None
            ):
                self.conn = conn
                self.db_path = db_path
                self.backup_stale_days = backup_stale_days
                self.requested = None
                _LibraryCheckRecorder.created.append(self)

            def exec(self) -> int:
                return 1

        original_check_dialog = main_window_module.LibraryCheckDialog
        original_check_function = main_window_module.check_library
        seen_age_days: list = []

        def _check_spy(conn, db_path, now=None, max_age_days=None):
            seen_age_days.append(max_age_days)
            return original_check_function(
                conn, db_path, now=now, max_age_days=max_age_days
            )

        window.settings.set_backup_stale_days(21)
        main_window_module.LibraryCheckDialog = _LibraryCheckRecorder
        main_window_module.check_library = _check_spy
        try:
            window._on_check_library()
        finally:
            main_window_module.LibraryCheckDialog = original_check_dialog
            main_window_module.check_library = original_check_function
        check(
            "Check my library opens with the Warn after days",
            bool(_LibraryCheckRecorder.created)
            and _LibraryCheckRecorder.created[-1].backup_stale_days == 21,
            str([entry.backup_stale_days for entry in _LibraryCheckRecorder.created]),
        )
        check(
            "the library count uses the Warn after days",
            seen_age_days == [21],
            str(seen_age_days),
        )
        window.settings.set_backup_stale_days(7)

        print("== the tools' bodies run, not just their menu entries ==")
        # The recorder table proves each action calls a method of the right
        # name. Nothing ran the method: these eight had never been constructed
        # from the window, so a body that stopped reading the editor, or
        # stopped acting on what its dialog returned, would go unnoticed.
        # Each one is driven through its real menu action.
        tool_actions = {
            label: menu_action(window, label)
            for label in (
                "Bench mode…",
                "Substitute a material…",
                "Tag manager…",
                "Print bucket label…",
                "Export shopping list…",
                "Prediction vs outcome…",
                "Defect guide…",
                "New kiln load…",
            )
        }
        check(
            "every tool action under test is in the menu bar",
            all(tool_actions.values()),
            str([label for label, action in tool_actions.items() if action is None]),
        )

        class _SaveDialog:
            """Stands in for QFileDialog's save pickers."""

            chosen = ""

            @classmethod
            def getSaveFileName(cls, *_args, **_kwargs):
                return (cls.chosen, "")

        original_file_dialog = main_window_module.QFileDialog

        # -- Bench mode: the editor's recipe, not a blank panel ---------------
        class _BenchRecorder:
            created: list = []

            def __init__(self, name, cone, rows, unit, grams, target_sg=None, dry_material_sg=None, bucket_label=None, parent=None):
                self.name = name
                self.cone = cone
                self.rows = list(rows)
                self.unit = unit
                self.grams = grams
                self.target_sg = target_sg
                self.dry_material_sg = dry_material_sg
                self.bucket_label = bucket_label
                _BenchRecorder.created.append(self)

            def exec(self) -> int:
                return 1

        bench_bucket_ids = [
            add_bucket(
                window.conn,
                Bucket(
                    recipe_id=window.current_recipe_id,
                    mixed_on="2031-01-01",
                    batch_grams=1000,
                    specific_gravity=1.41,
                    grams_left=600,
                    target_sg=1.35,
                ),
            ),
            add_bucket(
                window.conn,
                Bucket(
                    recipe_id=window.current_recipe_id,
                    mixed_on="2031-01-02",
                    batch_grams=1000,
                    specific_gravity=1.29,
                    grams_left=500,
                ),
            ),
        ]
        # The older of the two added buckets, so the check would fail if
        # bench mode just used the newest bucket's SG.
        chosen_bucket = next(
            b
            for b in list_buckets_for_recipe(window.conn, window.current_recipe_id)
            if b.id == bench_bucket_ids[0]
        )
        newest_bucket = next(
            b
            for b in list_buckets_for_recipe(window.conn, window.current_recipe_id)
            if b.id == bench_bucket_ids[1]
        )
        check(
            "the bench mode test picked a bucket that is not the newest",
            chosen_bucket.id
            != list_buckets_for_recipe(window.conn, window.current_recipe_id)[0].id,
            str(chosen_bucket.id),
        )
        window.editor.dry_material_sg_edit.setText("9.0")
        dry_errors = [
            error
            for error in window.editor.validate_for_save()
            if "Dry material SG" in error
        ]
        check(
            "the recipe editor refuses an impossible dry-material SG",
            bool(dry_errors),
            str(window.editor.validate_for_save()),
        )
        window.editor.dry_material_sg_edit.setText("2.2")
        window._on_save_recipe()
        check(
            "saving the recipe editor stores its dry-material SG",
            get_recipe(window.conn, window.current_recipe_id).dry_material_sg == 2.2,
            str(get_recipe(window.conn, window.current_recipe_id).dry_material_sg),
        )
        original_bench = main_window_module.BenchModeDialog
        main_window_module.BenchModeDialog = _BenchRecorder
        try:
            with patch(
                "ui.main_window.QInputDialog.getItem",
                return_value=(bucket_choice_label(chosen_bucket), True),
            ):
                if tool_actions["Bench mode…"] is not None:
                    tool_actions["Bench mode…"].trigger()
        finally:
            main_window_module.BenchModeDialog = original_bench
        bench = _BenchRecorder.created[-1] if _BenchRecorder.created else None
        check(
            "bench mode opens on the open recipe's name",
            bench is not None and bench.name == window.editor.name_edit.text().strip(),
            bench.name if bench is not None else "no dialog",
        )
        check(
            "bench mode opens with the recipe's rows",
            bench is not None and len(bench.rows) == len(window.editor.row_states()),
            str(len(bench.rows)) if bench is not None else "no dialog",
        )
        check(
            "bench mode opens with the recipe's saved dry-material SG",
            bench is not None and bench.dry_material_sg == 2.2,
            str(bench.dry_material_sg) if bench is not None else "no dialog",
        )
        check(
            "bench mode asks which bucket and uses that bucket's target SG",
            bench is not None and bench.target_sg == chosen_bucket.target_sg,
            str(bench.target_sg) if bench is not None else "no dialog",
        )
        check(
            "bench mode shows the chosen bucket's mix date and batch",
            bench is not None
            and bench.bucket_label is not None
            and "mixed 2031-01-01" in bench.bucket_label
            and "1,000 g batch" in bench.bucket_label,
            str(bench.bucket_label) if bench is not None else "no dialog",
        )
        check(
            "bench mode bucket line names the target SG value",
            bench is not None
            and bench.bucket_label is not None
            and f"target SG {chosen_bucket.target_sg:g}" in bench.bucket_label,
            str(bench.bucket_label) if bench is not None else "no dialog",
        )
        main_window_module.BenchModeDialog = _BenchRecorder
        try:
            with patch(
                "ui.main_window.QInputDialog.getItem",
                return_value=(bucket_choice_label(newest_bucket), True),
            ):
                if tool_actions["Bench mode…"] is not None:
                    tool_actions["Bench mode…"].trigger()
        finally:
            main_window_module.BenchModeDialog = original_bench
        fallback_bench = _BenchRecorder.created[-1] if _BenchRecorder.created else None
        check(
            "bench mode falls back to the bucket's measured SG when it has no target SG",
            fallback_bench is not None
            and fallback_bench.target_sg == newest_bucket.specific_gravity,
            str(fallback_bench.target_sg) if fallback_bench is not None else "no dialog",
        )
        check(
            "bench mode bucket line names the recorded SG value",
            fallback_bench is not None
            and fallback_bench.bucket_label is not None
            and f"recorded SG {newest_bucket.specific_gravity:g}" in fallback_bench.bucket_label,
            str(fallback_bench.bucket_label) if fallback_bench is not None else "no dialog",
        )
        opened = len(_BenchRecorder.created)
        main_window_module.BenchModeDialog = _BenchRecorder
        try:
            with patch("ui.main_window.QInputDialog.getItem", return_value=("", False)):
                if tool_actions["Bench mode…"] is not None:
                    tool_actions["Bench mode…"].trigger()
        finally:
            main_window_module.BenchModeDialog = original_bench
        check(
            "cancelling the bucket question does not open bench mode",
            len(_BenchRecorder.created) == opened,
            str(len(_BenchRecorder.created)),
        )
        current_buckets = list_buckets_for_recipe(window.conn, window.current_recipe_id)
        saved_bucket_sg = [
            (b.id, b.specific_gravity, b.target_sg) for b in current_buckets
        ]
        for bucket_id, _sg, _target in saved_bucket_sg:
            window.conn.execute(
                "UPDATE buckets SET specific_gravity = NULL, target_sg = NULL WHERE id = ?",
                (bucket_id,),
            )
        window.conn.commit()
        before_skip = len(_BenchRecorder.created)
        main_window_module.BenchModeDialog = _BenchRecorder
        try:
            with patch("ui.main_window.QInputDialog.getItem", return_value=("", False)):
                if tool_actions["Bench mode…"] is not None:
                    tool_actions["Bench mode…"].trigger()
        finally:
            main_window_module.BenchModeDialog = original_bench
        skip_bench = (
            _BenchRecorder.created[-1]
            if len(_BenchRecorder.created) > before_skip
            else None
        )
        check(
            "bench mode skips the bucket question when no bucket has an SG",
            skip_bench is not None
            and skip_bench.target_sg == DEFAULT_TARGET_SG
            and skip_bench.bucket_label is None,
            (
                f"{skip_bench.target_sg} / {skip_bench.bucket_label}"
                if skip_bench is not None
                else "no dialog"
            ),
        )
        for bucket_id, sg, target in saved_bucket_sg:
            window.conn.execute(
                "UPDATE buckets SET specific_gravity = ?, target_sg = ? WHERE id = ?",
                (sg, target, bucket_id),
            )
        window.conn.commit()
        window.editor.dry_material_sg_edit.setText("")
        window._on_save_recipe()
        check(
            "clearing the recipe editor dry-material SG removes it",
            get_recipe(window.conn, window.current_recipe_id).dry_material_sg is None,
            str(get_recipe(window.conn, window.current_recipe_id).dry_material_sg),
        )
        for bucket_id in bench_bucket_ids:
            delete_bucket(window.conn, bucket_id)

        # -- Substitute a material: the swap lands in the editor --------------
        class _SwappedRow:
            def __init__(self, material_id: int, amount: float) -> None:
                self.material_id = material_id
                self.amount = amount
                self.is_addition = False

        class _SubstitutionRecorder:
            created: list = []

            def __init__(self, _conn, _materials, _rows, amount_unit=None, parent=None):
                self.applied_rows = None
                _SubstitutionRecorder.created.append(self)

            def exec(self) -> int:
                self.applied_rows = [_SwappedRow(kaolin_id, 60.0)]
                return 1

        original_substitution = main_window_module.SubstituteMaterialDialog
        main_window_module.SubstituteMaterialDialog = _SubstitutionRecorder
        try:
            if tool_actions["Substitute a material…"] is not None:
                tool_actions["Substitute a material…"].trigger()
        finally:
            main_window_module.SubstituteMaterialDialog = original_substitution
        editor_rows = [
            (state.material_id, state.amount) for state in window.editor.row_states()
        ]
        check(
            "a substitution lands in the editor",
            editor_rows == [(kaolin_id, 60.0)],
            str(editor_rows),
        )
        check(
            "a substitution says it is only in the editor",
            "Substitution is in the editor" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # -- Tag manager: the view it left behind is rebuilt -------------------
        class _TagRecorder:
            def __init__(self, conn, parent=None):
                self.conn = conn

            def exec(self) -> int:
                self.conn.execute(
                    "UPDATE recipes SET name = ? WHERE id = ?",
                    ("Tag renamed", firing_recipe),
                )
                self.conn.commit()
                return 1

        original_tag = main_window_module.TagManagerDialog
        main_window_module.TagManagerDialog = _TagRecorder
        try:
            if tool_actions["Tag manager…"] is not None:
                tool_actions["Tag manager…"].trigger()
        finally:
            main_window_module.TagManagerDialog = original_tag
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "closing the tag manager rebuilds the sidebar",
            any(name.startswith("Tag renamed") for name in sidebar_names),
            str(sidebar_names),
        )

        tags_before = window.editor.tags_edit.text()
        window.editor.tags_edit.setText("unsaved tag")

        class _TagNoop:
            def __init__(self, conn, parent=None):
                pass

            def exec(self) -> int:
                return 1

        original_tag = main_window_module.TagManagerDialog
        main_window_module.TagManagerDialog = _TagNoop
        try:
            if tool_actions["Tag manager…"] is not None:
                tool_actions["Tag manager…"].trigger()
        finally:
            main_window_module.TagManagerDialog = original_tag
        check(
            "the tag manager keeps unsaved tag edits",
            window.editor.tags_edit.text() == "unsaved tag"
            and window.editor.is_modified(),
            f"tags={window.editor.tags_edit.text()!r} "
            f"modified={window.editor.is_modified()}",
        )
        window.editor.tags_edit.setText(tags_before)
        window.editor.mark_clean()

        # -- Export recipe card: the status names the file actually written --
        card_path = workdir / "card without suffix"
        _SaveDialog.chosen = str(card_path)
        main_window_module.QFileDialog = _SaveDialog
        try:
            window._on_export_recipe_card()
        finally:
            main_window_module.QFileDialog = original_file_dialog
        check(
            "the exported card is saved as PNG and named in the status",
            (workdir / "card without suffix.png").exists()
            and "Exported card to card without suffix.png"
            in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # -- Print bucket label: a PDF, and the date remembered ----------------
        class _DateDialog:
            date_text = "2026-12-07"

            @classmethod
            def getText(cls, *_args, **_kwargs):
                return (cls.date_text, True)

        label_path = workdir / "bucket label.pdf"
        _SaveDialog.chosen = str(label_path)
        original_input_dialog = main_window_module.QInputDialog
        main_window_module.QFileDialog = _SaveDialog
        main_window_module.QInputDialog = _DateDialog
        try:
            if tool_actions["Print bucket label…"] is not None:
                tool_actions["Print bucket label…"].trigger()
        finally:
            main_window_module.QFileDialog = original_file_dialog
            main_window_module.QInputDialog = original_input_dialog
        check(
            "the bucket label writes a PDF",
            label_path.exists() and label_path.stat().st_size > 0,
            str(label_path.exists()),
        )
        check(
            "the bucket label remembers the mix date",
            get_recipe(window.conn, firing_recipe).mixed_on == "2026-12-07",
            str(get_recipe(window.conn, firing_recipe).mixed_on),
        )

        # -- Export shopping list: the shortfall, as a file --------------------
        window.inventory_panel.current_needs = lambda: [
            MaterialNeed(
                material_id=kaolin_id,
                material_name="EPK Kaolin",
                needed_g=500.0,
                on_hand_g=0.0,
                on_hand_display="0 g",
                has_inventory_record=True,
                unit_convertible=True,
                sufficient=False,
                shortfall_g=500.0,
            )
        ]
        shopping_path = workdir / "shopping list.txt"
        _SaveDialog.chosen = str(shopping_path)
        main_window_module.QFileDialog = _SaveDialog
        try:
            if tool_actions["Export shopping list…"] is not None:
                tool_actions["Export shopping list…"].trigger()
        finally:
            main_window_module.QFileDialog = original_file_dialog
        check(
            "the shopping list is written with its shortfall",
            shopping_path.exists()
            and "EPK Kaolin" in shopping_path.read_text(encoding="utf-8"),
            str(shopping_path.exists()),
        )

        # -- Prediction vs outcome: built for the open recipe ------------------
        class _FitPanelRecorder(QWidget):
            calls: list = []

            def __init__(self, parent=None):
                super().__init__(parent)

            def set_context(self, _conn, recipe_id) -> None:
                _FitPanelRecorder.calls.append(recipe_id)

        class _PlainDialog(QWidget):
            """A QDialog that closes immediately instead of running a loop."""

            def __init__(self, parent=None):
                super().__init__(parent)

            def setWindowTitle(self, _title) -> None:
                pass

            def accept(self) -> None:
                pass

            def exec(self) -> int:
                return 0

        original_fit_panel = main_window_module.FitRecordPanel
        original_dialog = main_window_module.QDialog
        main_window_module.FitRecordPanel = _FitPanelRecorder
        main_window_module.QDialog = _PlainDialog
        try:
            if tool_actions["Prediction vs outcome…"] is not None:
                tool_actions["Prediction vs outcome…"].trigger()
        finally:
            main_window_module.QDialog = original_dialog
            main_window_module.FitRecordPanel = original_fit_panel
        check(
            "prediction vs outcome follows the open recipe",
            _FitPanelRecorder.calls == [firing_recipe],
            str(_FitPanelRecorder.calls),
        )

        # -- Defect guide: all three of its requests ---------------------------
        class _GuideDialog:
            created: list = []

            def __init__(self, parent=None):
                self.scheduleRequested = _FakeSignal()
                self.chemistryRequested = _FakeSignal()
                self.firingDialogRequested = _FakeSignal()
                _GuideDialog.created.append(self)

            def exec(self) -> int:
                self.scheduleRequested.emit()
                return 1

        original_guide = main_window_module.DefectGuideDialog
        main_window_module.DefectGuideDialog = _GuideDialog
        try:
            if tool_actions["Defect guide…"] is not None:
                tool_actions["Defect guide…"].trigger()
        finally:
            main_window_module.DefectGuideDialog = original_guide
        guide = _GuideDialog.created[-1] if _GuideDialog.created else None
        check(
            "the defect guide's schedule request focuses firing history",
            window.side_tabs.currentWidget() is window.firing_history_scroll,
            str(window.side_tabs.currentIndex()),
        )
        open_new_firing = MagicMock(name="open_new_firing_test")
        if guide is not None:
            window.firing_history_panel.open_new_firing_test = open_new_firing
            guide.firingDialogRequested.emit()
        check(
            "the defect guide's firing request opens a firing test",
            open_new_firing.call_count == 1,
            f"{open_new_firing.call_count} call(s)",
        )
        if guide is not None:
            guide.chemistryRequested.emit()
        check(
            "the defect guide's chemistry request shows chemistry",
            window.side_tabs.currentWidget() is window.chem_scroll,
            str(window.side_tabs.currentIndex()),
        )

        # -- New kiln load: both views that show firings -----------------------
        class _SavedFiring:
            date_fired = "2026-12-01"

        class _LoadRecorder:
            def __init__(self, _conn, existing_firing=None, parent=None):
                self.saved_firing = _SavedFiring()

            def exec(self) -> int:
                return 1

        kiln_refresh = MagicMock(name="kiln_log_refresh")
        history_refresh = MagicMock(name="firing_history_refresh")
        original_load = main_window_module.FiringLoadDialog
        original_kiln_refresh = window.kiln_log_screen.refresh
        original_history_refresh = window.firing_history_panel.refresh
        main_window_module.FiringLoadDialog = _LoadRecorder
        window.kiln_log_screen.refresh = kiln_refresh
        window.firing_history_panel.refresh = history_refresh
        try:
            if tool_actions["New kiln load…"] is not None:
                tool_actions["New kiln load…"].trigger()
        finally:
            main_window_module.FiringLoadDialog = original_load
            window.kiln_log_screen.refresh = original_kiln_refresh
            window.firing_history_panel.refresh = original_history_refresh
        check(
            "a new kiln load refreshes both firing views",
            kiln_refresh.call_count == 1 and history_refresh.call_count == 1,
            f"kiln={kiln_refresh.call_count} history={history_refresh.call_count}",
        )
        check(
            "a new kiln load says what was saved",
            "2026-12-01" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )
        # The substitution above deliberately left the editor modified (that
        # is the point of it); this window is closed further down, and a real
        # guard prompt there would block the suite.
        window.editor.mark_clean()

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
            # A crash never runs closeEvent: the draft the timer wrote is
            # simply left on disk. Save its bytes, close the window normally
            # ("Don't save" now drops the draft), then put the draft back.
            crash_draft = draft.read_bytes() if draft.exists() else None
            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_DISCARD
            )
            draft_win.close()
            main_window_module.ask_unsaved_changes = original_ask
            if crash_draft is not None:
                draft.write_bytes(crash_draft)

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

        print("== a first save points the next draft at the saved recipe ==")
        if draft.exists():
            draft.unlink()
        first_win = MainWindow(
            db_path,
            settings=AppSettings(
                QSettings(str(workdir / "first-save-settings.ini"), QSettings.Format.IniFormat)
            ),
        )
        first_recipe_id = None
        try:
            first_win._on_new_recipe()
            first_win.editor.set_draft_interval_ms(250)
            first_win.editor.name_edit.setText("First save probe")
            first_win.editor.target_cone_edit.setText("cone 6")
            kaolin_first = get_material_by_name(first_win.conn, "EPK Kaolin")
            material_field = first_win.editor.base_table.cellWidget(
                0, first_win.editor.COL_MATERIAL
            )
            material_field.select_material(kaolin_first)
            amount_spin = first_win.editor.base_table.cellWidget(
                0, first_win.editor.COL_AMOUNT
            )
            amount_spin.setValue(100.0)
            first_win.editor.flush_history()

            class _SilentFirstSave:
                """Records a validation warning instead of opening one."""

                boxes: list[tuple[str, str]] = []

                @classmethod
                def warning(cls, _parent, title, text, *_a, **_k):
                    cls.boxes.append((title, text))

            box_before = recipe_editor.QMessageBox
            recipe_editor.QMessageBox = _SilentFirstSave
            try:
                first_win._on_save_recipe()
            finally:
                recipe_editor.QMessageBox = box_before
            first_recipe_id = first_win.current_recipe_id
            check(
                "the new recipe was saved as a new row",
                first_recipe_id is not None
                and not _SilentFirstSave.boxes
                and get_recipe(first_win.conn, first_recipe_id) is not None,
                f"id={first_recipe_id} boxes={_SilentFirstSave.boxes}",
            )
            check(
                "the saved recipe becomes the editor's draft target",
                first_win.editor.draft_recipe_id == first_recipe_id,
                f"draft id={first_win.editor.draft_recipe_id} saved id={first_recipe_id}",
            )
            first_win.editor.name_edit.setText("First save probe edited")
            QTest.qWait(600)  # let the debounce timer write the next draft
            payload = read_draft(draft)
            check(
                "the draft after a first save names the saved recipe",
                payload is not None
                and payload.get("recipe_id") == first_recipe_id
                and (payload.get("state") or {}).get("name") == "First save probe edited",
                str(payload),
            )
        finally:
            crash_draft = draft.read_bytes() if draft.exists() else None
            main_window_module.ask_unsaved_changes = (
                lambda _parent, _name: main_window_module.UNSAVED_DISCARD
            )
            first_win.close()
            main_window_module.ask_unsaved_changes = original_ask
            if crash_draft is not None:
                draft.write_bytes(crash_draft)

        _RecoveryBox.answer = "Recover"
        _RecoveryBox.created.clear()
        main_window_module.QMessageBox = _RecoveryBox
        first_recover = None
        try:
            first_recover = MainWindow(
                db_path,
                settings=AppSettings(
                    QSettings(
                        str(workdir / "first-recover-settings.ini"),
                        QSettings.Format.IniFormat,
                    )
                ),
            )
            check(
                "a draft after a first save opens the saved recipe",
                first_recover.current_recipe_id == first_recipe_id,
                f"opened={first_recover.current_recipe_id} saved={first_recipe_id}",
            )
            check(
                "the recovered edits sit on that saved recipe",
                first_recover.editor.name_edit.text() == "First save probe edited"
                and first_recover.editor.draft_recipe_id == first_recipe_id,
                f"name={first_recover.editor.name_edit.text()!r} "
                f"draft id={first_recover.editor.draft_recipe_id}",
            )
            check("recovering clears the first-save draft", not draft.exists())
        finally:
            main_window_module.QMessageBox = original_box
            if first_recover is not None:
                first_recover.editor.mark_clean()
                first_recover.close()

        print("== the remaining entry points do their own work ==")
        # Same complaint as the tools above, for the library and the file
        # dialogs: the recorder table saw the menu fire and stopped there.
        # Inventory, line and triaxial blends are sidebar buttons, not menu
        # entries, so they are clicked as the buttons they are.
        sidebar_button = {
            button.text(): button for button in window.findChildren(QPushButton)
        }
        menu_entries = (
            "Import recipe from text…",
            "Import materials from a file…",
            "Cone and temperature…",
            "Photo cleanup…",
            "Library archive…",
        )
        button_entries = ("Inventory…", "Line Blend…", "Triaxial Blend…")
        check(
            "every library and file entry point is in the window",
            all(text in sidebar_button for text in button_entries)
            and all(menu_action(window, entry) is not None for entry in menu_entries),
            str(
                [text for text in button_entries if text not in sidebar_button]
                + [entry for entry in menu_entries if menu_action(window, entry) is None]
            ),
        )

        # -- Inventory: built once, then reloaded ------------------------------
        class _InventoryRecorder(QDialog):
            """Stands in for the whole inventory window (`InventoryScreen` is a
            QDialog shown modelessly, so this one is too)."""

            created: list = []

            def __init__(self, conn, cache, parent=None):
                super().__init__(parent)
                self.conn = conn
                self.cache = cache
                self.inventoryChanged = _FakeSignal()
                self.reloads = 0
                _InventoryRecorder.created.append(self)

            def reload(self) -> None:
                self.reloads += 1

        on_inventory_changed = MagicMock(name="inventory_panel.on_inventory_changed")
        original_screen = main_window_module.InventoryScreen
        original_panel_handler = window.inventory_panel.on_inventory_changed
        main_window_module.InventoryScreen = _InventoryRecorder
        window.inventory_panel.on_inventory_changed = on_inventory_changed
        try:
            if "Inventory…" in sidebar_button:
                sidebar_button["Inventory…"].click()
            screen = _InventoryRecorder.created[-1] if _InventoryRecorder.created else None
            if screen is not None:
                screen.inventoryChanged.emit()
            if "Inventory…" in sidebar_button:
                sidebar_button["Inventory…"].click()
        finally:
            main_window_module.InventoryScreen = original_screen
            window.inventory_panel.on_inventory_changed = original_panel_handler
            window.inventory_screen = None
        check(
            "opening inventory builds the screen on the window's data",
            screen is not None
            and screen.conn is window.conn
            and screen.cache is window.cache,
            "no screen" if screen is None else "built",
        )
        check(
            "the inventory screen's changes reach the shopping panel",
            on_inventory_changed.call_count == 1,
            f"{on_inventory_changed.call_count} call(s)",
        )
        check(
            "reopening inventory reloads instead of rebuilding it",
            len(_InventoryRecorder.created) == 1
            and _InventoryRecorder.created[0].reloads == 1,
            f"{len(_InventoryRecorder.created)} screen(s), "
            f"{_InventoryRecorder.created[0].reloads if _InventoryRecorder.created else 0} reload(s)",
        )

        # -- Line blend: the recipes it saved reach the sidebar -----------------
        class _LineBlendRecorder:
            def __init__(self, conn, _cache, parent=None):
                self.conn = conn
                self.blendsSaved = _FakeSignal()

            def exec(self) -> int:
                duplicate_recipe(self.conn, firing_recipe, "Line blend A")
                self.blendsSaved.emit()
                return 1

        original_line_blend = main_window_module.LineBlendDialog
        main_window_module.LineBlendDialog = _LineBlendRecorder
        try:
            if "Line Blend…" in sidebar_button:
                sidebar_button["Line Blend…"].click()
        finally:
            main_window_module.LineBlendDialog = original_line_blend
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "a saved line blend shows up in the sidebar",
            any(name.startswith("Line blend A") for name in sidebar_names),
            str(sidebar_names),
        )

        # -- Triaxial blend: the same, and it says so ---------------------------
        class _TriaxialRecorder:
            def __init__(self, conn, _cache, parent=None):
                self.conn = conn
                self.blendsSaved = _FakeSignal()

            def exec(self) -> int:
                duplicate_recipe(self.conn, firing_recipe, "Triaxial A")
                self.blendsSaved.emit()
                return 1

        original_triaxial = main_window_module.TriaxialDialog
        main_window_module.TriaxialDialog = _TriaxialRecorder
        try:
            if "Triaxial Blend…" in sidebar_button:
                sidebar_button["Triaxial Blend…"].click()
        finally:
            main_window_module.TriaxialDialog = original_triaxial
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "a saved triaxial blend shows up in the sidebar",
            any(name.startswith("Triaxial A") for name in sidebar_names),
            str(sidebar_names),
        )
        check(
            "a saved triaxial blend says it saved",
            "Triaxial blend recipes saved." in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # -- Cone and temperature: seeded with the open recipe's cone -----------
        class _ConeRecorder:
            seeded: list = []

            def __init__(self, cone_text, parent=None):
                _ConeRecorder.seeded.append(cone_text)

            def exec(self) -> int:
                return 0

        cone_in_editor = window.editor.target_cone_edit.text()
        original_cone = main_window_module.ConeConverterDialog
        main_window_module.ConeConverterDialog = _ConeRecorder
        try:
            cone_entry = menu_action(window, "Cone and temperature…")
            if cone_entry is not None:
                cone_entry.trigger()
        finally:
            main_window_module.ConeConverterDialog = original_cone
        # The editor holds a recipe with a real cone, so this is not the
        # tautology it looks like: a handler passing "" or a constant fails.
        check(
            "the cone converter opens on the editor's cone",
            cone_in_editor == "cone 6" and _ConeRecorder.seeded == [cone_in_editor],
            f"editor={cone_in_editor!r} seeded={_ConeRecorder.seeded!r}",
        )

        # -- Photo cleanup: the notes it leaves behind refresh ------------------
        class _PhotoRecorder:
            def __init__(self, conn, parent=None):
                self.conn = conn

            def exec(self) -> int:
                return 0

        set_recipe_hero_photo(window.conn, firing_recipe, "gone-from-the-photo-suite.png")
        # The note has to be written by this handler, not left over from
        # whatever the notes label showed before it.
        notes_before = window.notes_label.text()
        original_photo = main_window_module.PhotoCleanupDialog
        main_window_module.PhotoCleanupDialog = _PhotoRecorder
        try:
            photo_entry = menu_action(window, "Photo cleanup…")
            if photo_entry is not None:
                photo_entry.trigger()
        finally:
            main_window_module.PhotoCleanupDialog = original_photo
            set_recipe_hero_photo(window.conn, firing_recipe, "")
        notes_after = window.notes_label.text()
        check(
            "closing photo cleanup refreshes the missing-photo notes",
            "photo file(s) referenced but missing" in notes_after
            and notes_after != notes_before
            and not window.notes_label.isHidden(),
            f"before={notes_before!r} after={notes_after!r}",
        )

        # -- Library archive: an import reaches the cache and the notes ---------
        class _ArchiveRecorder:
            def __init__(self, conn, _db_path, parent=None):
                self.conn = conn
                self.imported = _FakeSignal()

            def exec(self) -> int:
                duplicate_recipe(self.conn, firing_recipe, "Archived import")
                self.imported.emit()
                return 1

        notes_refresh = MagicMock(name="_refresh_notes")
        original_archive = main_window_module.ArchiveDialog
        original_notes = window._refresh_notes
        main_window_module.ArchiveDialog = _ArchiveRecorder
        window._refresh_notes = notes_refresh
        try:
            archive_entry = menu_action(window, "Library archive…")
            if archive_entry is not None:
                archive_entry.trigger()
        finally:
            main_window_module.ArchiveDialog = original_archive
            window._refresh_notes = original_notes
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "an archive import rebuilds the library views",
            any(name.startswith("Archived import") for name in sidebar_names),
            str(sidebar_names),
        )
        check(
            "an archive import refreshes the notes",
            notes_refresh.call_count == 1,
            f"{notes_refresh.call_count} call(s)",
        )

        # -- Import materials: undo label passed, and its summary reported -----
        class _MaterialImportRecorder:
            created: list = []

            def __init__(
                self, cache, parent=None, fill_stock=False, undo_label="Import materials"
            ):
                self.cache = cache
                self.fill_stock = fill_stock
                self.undo_label = undo_label
                self.result_summary = ""
                self.imported_any = False
                _MaterialImportRecorder.created.append(self)

            def exec(self) -> int:
                self.result_summary = "Imported 3 materials."
                self.imported_any = True
                return 1

        undo_before = len(list_undo_points(window.conn))
        original_material_import = main_window_module.MaterialImportDialog
        main_window_module.MaterialImportDialog = _MaterialImportRecorder
        try:
            import_materials_entry = menu_action(window, "Import materials from a file…")
            if import_materials_entry is not None:
                import_materials_entry.trigger()
        finally:
            main_window_module.MaterialImportDialog = original_material_import
        undo_points = list_undo_points(window.conn)
        built = _MaterialImportRecorder.created[0] if _MaterialImportRecorder.created else None
        check(
            "an import runs on the window's cache with its undo label and reports the summary",
            window.statusBar().currentMessage() == "Imported 3 materials."
            and built is not None
            and built.cache is window.cache
            and built.undo_label == "Import materials",
            f"status={window.statusBar().currentMessage()!r} "
            f"dialog={'built' if built else 'missing'} "
            f"cache={'window' if built and built.cache is window.cache else 'other'} "
            f"label={getattr(built, 'undo_label', None)!r}",
        )
        check(
            "opening the material import dialog does not record an undo point",
            len(undo_points) == undo_before,
            str([point.label for point in undo_points]),
        )

        # -- Import recipe from text: into a new, unsaved recipe ----------------
        class _ImportRecipeRecorder:
            def __init__(self, cache, parent=None):
                self.cache = cache
                # Empty until exec(), like the real dialog: a window that read
                # these before showing it would import nothing.
                self.rows = []
                self.unit_mode = PERCENT
                self.suggested_name = ""
                self.suggested_cone = ""

            def exec(self) -> int:
                self.rows = [(self.cache.as_dict()[kaolin_id], 25.0, False)]
                self.unit_mode = PERCENT
                self.suggested_name = "Pasted glaze"
                self.suggested_cone = "cone 6"
                return 1

        window.editor.mark_clean()  # the guard is not what this check is about
        original_recipe_import = main_window_module.ImportRecipeDialog
        main_window_module.ImportRecipeDialog = _ImportRecipeRecorder
        try:
            import_recipe_entry = menu_action(window, "Import recipe from text…")
            if import_recipe_entry is not None:
                import_recipe_entry.trigger()
        finally:
            main_window_module.ImportRecipeDialog = original_recipe_import
        imported_rows = [
            (state.material_id, state.amount) for state in window.editor.row_states()
        ]
        check(
            "an imported recipe's rows land in the editor",
            imported_rows == [(kaolin_id, 25.0)],
            str(imported_rows),
        )
        check(
            "an imported recipe uses the dialog's suggested name and cone",
            window.editor.name_edit.text() == "Pasted glaze"
            and window.editor.target_cone_edit.text() == "cone 6",
            f"name={window.editor.name_edit.text()!r} "
            f"cone={window.editor.target_cone_edit.text()!r}",
        )
        check(
            "an imported recipe is left unsaved for review",
            window.current_recipe_id is None
            and "review, then Save" in window.statusBar().currentMessage(),
            f"id={window.current_recipe_id} status={window.statusBar().currentMessage()}",
        )
        window.editor.mark_clean()

        print("== the last entry points, and the restored database ==")
        # The recorder table names these menus already; nothing had run their
        # bodies. Same treatment again: the real menu action, the dialog
        # replaced, and every claim made about what the window then does.
        late_actions = {
            label: menu_action(window, label)
            for label in (
                "Filter recipes by chemistry…",
                "Recipe history…",
                "Copy latest backup to…",
                "Verify backups…",
            )
        }
        check(
            "every last entry point is in the menu bar",
            all(late_actions.values()),
            str([label for label, action in late_actions.items() if action is None]),
        )

        # -- Chemistry filter: a result opens its own recipe --------------------
        chem_target = save_recipe(
            window.conn,
            Recipe(
                id=None,
                name="Chemistry target",
                target_cone="cone 8",
                amount_unit="percent",
            ),
            [(kaolin_id, 30.0, "percent", False)],
        )
        window._refresh_library_views()

        class _ChemistryFilterRecorder:
            created: list = []

            def __init__(self, conn, parent=None):
                self.conn = conn
                self.open_recipe_requested = _FakeSignal()
                _ChemistryFilterRecorder.created.append(self)

            def exec(self) -> int:
                # What the real dialog does when a result row is opened.
                self.open_recipe_requested.emit(chem_target)
                return 1

        original_chem_filter = main_window_module.ChemistryFilterDialog
        main_window_module.ChemistryFilterDialog = _ChemistryFilterRecorder
        try:
            filter_entry = late_actions["Filter recipes by chemistry…"]
            if filter_entry is not None:
                filter_entry.trigger()
        finally:
            main_window_module.ChemistryFilterDialog = original_chem_filter
        filter_dialog = (
            _ChemistryFilterRecorder.created[-1] if _ChemistryFilterRecorder.created else None
        )
        check(
            "the chemistry filter runs on the window's connection",
            filter_dialog is not None and filter_dialog.conn is window.conn,
            "never built" if filter_dialog is None else "built on another connection",
        )
        check(
            "the chemistry filter opens the recipe it reports",
            window.current_recipe_id == chem_target
            and window.editor.name_edit.text() == "Chemistry target",
            f"id={window.current_recipe_id} name={window.editor.name_edit.text()!r}",
        )

        # -- Recipe history: a restore reloads, a plain close does not ---------
        history_victim = save_recipe(
            window.conn,
            Recipe(id=None, name="History victim", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 45.0, "percent", False)],
        )
        window._refresh_library_views()
        window.open_recipe_by_id(history_victim)
        check(
            "the recipe whose history is about to be shown is open",
            window.current_recipe_id == history_victim,
            str(window.current_recipe_id),
        )

        class _HistoryRecorder:
            """Puts an older version back when it is told to, then closes."""

            answer = True
            created: list = []

            def __init__(self, conn, recipe_id, material_names=None, parent=None):
                self.conn = conn
                self.recipe_id = recipe_id
                self.material_names = dict(material_names or {})
                self.restored = False
                _HistoryRecorder.created.append(self)

            def exec(self) -> int:
                self.restored = _HistoryRecorder.answer
                if self.restored:
                    self.conn.execute(
                        "UPDATE recipes SET name = ? WHERE id = ?",
                        ("History restored", self.recipe_id),
                    )
                    self.conn.commit()
                return 1

        original_history = main_window_module.RevisionHistoryDialog
        main_window_module.RevisionHistoryDialog = _HistoryRecorder
        try:
            history_entry = late_actions["Recipe history…"]
            if history_entry is not None:
                history_entry.trigger()
        finally:
            main_window_module.RevisionHistoryDialog = original_history
        history_dialog = _HistoryRecorder.created[-1] if _HistoryRecorder.created else None
        check(
            "the history dialog is given the open recipe and the cache's material names",
            history_dialog is not None
            and history_dialog.recipe_id == history_victim
            and history_dialog.material_names.get(kaolin_id) == "EPK Kaolin",
            "never built"
            if history_dialog is None
            else f"recipe={history_dialog.recipe_id} "
            f"materials={history_dialog.material_names.get(kaolin_id)!r}",
        )
        check(
            "a restored revision reaches the editor",
            window.editor.name_edit.text() == "History restored",
            window.editor.name_edit.text(),
        )
        sidebar_names = [
            window.recipe_list.item(i).text() for i in range(window.recipe_list.count())
        ]
        check(
            "a restored revision rebuilds the sidebar",
            any(name.startswith("History restored") for name in sidebar_names),
            str(sidebar_names),
        )
        check(
            "a restored revision says so",
            "Restored an earlier version" in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        # The same dialog, restored = False: the window must leave the editor
        # holding what it had, even though the database moved on meanwhile.
        _HistoryRecorder.answer = False
        window.conn.execute(
            "UPDATE recipes SET name = ? WHERE id = ?",
            ("History changed elsewhere", history_victim),
        )
        window.conn.commit()
        window.statusBar().clearMessage()
        main_window_module.RevisionHistoryDialog = _HistoryRecorder
        try:
            history_entry = late_actions["Recipe history…"]
            if history_entry is not None:
                history_entry.trigger()
        finally:
            main_window_module.RevisionHistoryDialog = original_history
        _HistoryRecorder.answer = True
        check(
            "closing history without a restore leaves the editor alone",
            window.editor.name_edit.text() == "History restored"
            and "Restored an earlier version" not in window.statusBar().currentMessage(),
            f"name={window.editor.name_edit.text()!r} "
            f"status={window.statusBar().currentMessage()!r}",
        )

        # -- Copy backup: a real snapshot on disk, and nothing on cancel -------
        copied_path = workdir / "copied-backup.db"
        _SaveDialog.chosen = str(copied_path)
        main_window_module.QFileDialog = _SaveDialog
        try:
            copy_entry = late_actions["Copy latest backup to…"]
            if copy_entry is not None:
                copy_entry.trigger()
        finally:
            main_window_module.QFileDialog = original_file_dialog
        copied_names: list[str] = []
        copy_error = ""
        if copied_path.exists():
            copy_conn = sqlite3.connect(copied_path)
            try:
                copied_names = [
                    row[0] for row in copy_conn.execute("SELECT name FROM recipes ORDER BY name")
                ]
            except sqlite3.DatabaseError as exc:
                # A file that is not a usable database is a failed copy, and
                # this check should say so rather than take the suite down.
                copy_error = str(exc)
            finally:
                copy_conn.close()  # Windows would otherwise keep the temp folder locked
        live_names = [
            row[0] for row in window.conn.execute("SELECT name FROM recipes ORDER BY name")
        ]
        check(
            "the copy is a snapshot of the whole library",
            copied_names == live_names and bool(live_names),
            f"copy={len(copied_names)} database={len(live_names)}"
            + (f" ({copy_error})" if copy_error else ""),
        )
        check(
            "the copy says where it went",
            copied_path.name in window.statusBar().currentMessage(),
            window.statusBar().currentMessage(),
        )

        dbs_before_cancel = {path.name for path in workdir.glob("*.db")}
        _SaveDialog.chosen = ""  # the user pressed Cancel in the file picker
        window.statusBar().clearMessage()
        main_window_module.QFileDialog = _SaveDialog
        try:
            copy_entry = late_actions["Copy latest backup to…"]
            if copy_entry is not None:
                copy_entry.trigger()
        finally:
            main_window_module.QFileDialog = original_file_dialog
        dbs_after_cancel = {path.name for path in workdir.glob("*.db")}
        check(
            "cancelling the copy writes nothing and claims nothing",
            dbs_after_cancel == dbs_before_cancel
            and window.statusBar().currentMessage() == "",
            f"new={sorted(dbs_after_cancel - dbs_before_cancel)} "
            f"status={window.statusBar().currentMessage()!r}",
        )

        # -- A verified restore: every panel, and the note naming the copy ----
        restore_victim = save_recipe(
            window.conn,
            Recipe(id=None, name="Restore victim", target_cone="cone 6", amount_unit="percent"),
            [(kaolin_id, 35.0, "percent", False)],
        )
        window._refresh_library_views()
        window.open_recipe_by_id(restore_victim)
        # The variants picker only lists the recipes it was built with, so it
        # has to be rebuilt before it can show this one. Without that,
        # set_recipe finds no match, the panel is already empty, and the check
        # below would pass with the restore doing nothing at all.
        window.variants_screen.refresh()
        window.variants_screen.set_recipe(restore_victim)
        window.firing_history_panel.set_recipe(restore_victim)
        showing_in_history = window.firing_history_panel._recipe_id
        showing_in_variants = window.variants_screen.current_recipe_id()

        class _VerifyRestoreRecorder:
            """Replaces the database's content, then emits the safety copy.

            The restored copy still holds the recipe, as a real backup would --
            only its earlier name comes back. Deleting it instead would clear
            the panels by itself and prove nothing about the window telling
            them to let go.
            """

            def __init__(self, conn, _db_path, parent=None):
                self.conn = conn
                self.restored = _FakeSignal()

            def exec(self) -> int:
                self.conn.execute(
                    "UPDATE recipes SET name = ? WHERE id = ?",
                    ("Restore victim (from backup)", restore_victim),
                )
                self.conn.commit()
                self.restored.emit(str(workdir / "backup-before-verify.db"))
                return 1

        # A note the restore's own refresh has to report: this photo file does
        # not exist, so it must survive into the status line the restore shows.
        set_recipe_hero_photo(window.conn, restore_victim, "gone-from-restore-suite.png")

        # Open the inventory screen the way the user does, so the restore is
        # refreshing the screen this window built, not a stand-in handed to it.
        inventory_button = sidebar_button.get("Inventory…")
        screens_before = len(_InventoryRecorder.created)
        real_inventory_screen = main_window_module.InventoryScreen
        main_window_module.InventoryScreen = _InventoryRecorder
        try:
            if inventory_button is not None:
                inventory_button.click()
        finally:
            main_window_module.InventoryScreen = real_inventory_screen
        open_screen = (
            _InventoryRecorder.created[-1]
            if len(_InventoryRecorder.created) > screens_before
            else None
        )

        window.statusBar().clearMessage()  # so the line read below is this restore's
        original_verify_dialog = main_window_module.BackupVerifyDialog
        main_window_module.BackupVerifyDialog = _VerifyRestoreRecorder
        try:
            verify_entry = late_actions["Verify backups…"]
            if verify_entry is not None:
                verify_entry.trigger()
        finally:
            main_window_module.BackupVerifyDialog = original_verify_dialog
        check(
            "a restored database clears the firing history panel",
            showing_in_history == restore_victim
            and window.firing_history_panel._recipe_id is None,
            f"was {showing_in_history}, now {window.firing_history_panel._recipe_id}",
        )
        check(
            "a restored database clears the variants panel",
            showing_in_variants == restore_victim
            and window.variants_screen.current_recipe_id() is None,
            f"was {showing_in_variants}, now {window.variants_screen.current_recipe_id()}",
        )
        check(
            "a restored database reloads an open inventory screen",
            open_screen is not None and open_screen.reloads == 1,
            "no screen opened" if open_screen is None else f"{open_screen.reloads} reload(s)",
        )
        # The message names the restore; the notes have their own permanent
        # surface, so a message that arrives later cannot erase them.
        restore_message = window.statusBar().currentMessage()
        check(
            "a restored database says where the replaced state went",
            "Restored from a verified backup" in restore_message
            and "backup-before-verify.db" in restore_message,
            restore_message,
        )
        restore_notes = window.notes_label.text()
        check(
            "a restored database keeps its notes beside that message",
            "photo file(s) referenced but missing" in restore_notes
            and not window.notes_label.isHidden(),
            f"notes={restore_notes!r}",
        )
        window.editor.mark_clean()
    finally:
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
