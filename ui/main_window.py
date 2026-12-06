"""
Main window: recipe list sidebar + recipe editor + chemistry panel.
Ties together core.models (Phase 1 CRUD, including this phase's new
save_recipe) and core.chemistry (Phase 2) with the
widgets in this package. This is the only module that owns the
database connection and top-level save/load/delete flow.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QPushButton,
    QLabel,
    QMessageBox,
    QScrollArea,
    QFileDialog,
)

from core.backup import (
    create_backup,
    export_backup,
    integrity_problems,
    list_backups,
    restore_backup,
    stale_backup_note,
)
from core.chemistry.advice import firing_advice
from core.database import DEFAULT_DB_PATH, get_connection
from core.export import bench_sheet_html, bench_sheet_rows, recipe_csv
from core.models import (
    delete_recipe,
    duplicate_recipe,
    get_recipe,
    list_clay_bodies,
    list_firing_tests,
    list_low_stock,
    list_recipes,
    save_recipe,
    split_tags,
)
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.recipe_editor import RecipeEditor
from ui.chemistry_panel import ChemistryPanel
from ui.inventory_panel import InventoryPanel
from ui.inventory_screen import InventoryScreen
from ui.materials_browser import MaterialsBrowser
from ui.firing_history_panel import FiringHistoryPanel
from ui.recipe_log_screen import RecipeLogScreen
from ui.clay_bodies_screen import ClayBodiesScreen
from ui.recipe_comparison_screen import RecipeComparisonScreen
from ui.line_blend_dialog import LineBlendDialog
from ui.triaxial_dialog import TriaxialDialog
from ui.recipe_editor_logic import build_umf_items
from ui.revision_history_dialog import RevisionHistoryDialog
from ui.import_recipe_dialog import ImportRecipeDialog
from ui.unit_conversion import convert

# Answers ask_unsaved_changes() can return. Anything else counts as Cancel, so
# the safe outcome is what happens when nobody chose.
UNSAVED_SAVE = "save"
UNSAVED_DISCARD = "discard"
UNSAVED_CANCEL = "cancel"


def ask_unsaved_changes(parent, recipe_name: str) -> str:
    """Ask what to do with edits that are only in the widget.

    A QMessageBox with three explicit buttons rather than question(): the
    Yes/No pair doesn't say which answer throws work away, and "Don't save"
    needs to be the destructive, clearly-labelled choice. Cancel is the
    default and the escape action.
    """
    box = QMessageBox(parent)
    box.setWindowTitle("Unsaved changes")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(f'"{recipe_name}" has unsaved changes.')
    box.setInformativeText("Save them before moving on?")
    save_btn = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
    discard_btn = box.addButton("Don't save", QMessageBox.ButtonRole.DestructiveRole)
    cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)
    box.setEscapeButton(cancel_btn)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save_btn:
        return UNSAVED_SAVE
    if clicked is discard_btn:
        return UNSAVED_DISCARD
    return UNSAVED_CANCEL


class MainWindow(QMainWindow):
    def __init__(self, db_path=None):
        super().__init__()
        self.setWindowTitle("Ceramic Glaze Analyzer")
        self.resize(1200, 760)

        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.conn = get_connection(self.db_path)
        # Before any of the file is read and re-saved: a damaged database is
        # worth knowing about now, with the repair path (restore a backup)
        # one menu item away, rather than on the first failed save.
        self._warn_if_database_is_damaged()
        self.cache = MaterialsCache(self.conn)
        self.current_recipe_id: Optional[int] = None
        self.inventory_screen: Optional[InventoryScreen] = None  # lazily created, reused, non-modal

        # -- recipe list sidebar -----------------------------------------------
        self.recipe_list = QListWidget(self)
        self.recipe_list.currentItemChanged.connect(self._on_recipe_selected)

        new_btn = QPushButton("New recipe", self)
        new_btn.clicked.connect(self._on_new_recipe)
        duplicate_btn = QPushButton("Duplicate", self)
        duplicate_btn.setToolTip("Copy this recipe as a starting point for a new one")
        duplicate_btn.clicked.connect(self._on_duplicate_recipe)
        delete_btn = QPushButton("Delete", self)
        delete_btn.clicked.connect(self._on_delete_recipe)

        sidebar_buttons = QHBoxLayout()
        sidebar_buttons.addWidget(new_btn)
        sidebar_buttons.addWidget(duplicate_btn)
        sidebar_buttons.addWidget(delete_btn)

        inventory_btn = QPushButton("Inventory…", self)
        inventory_btn.clicked.connect(self._on_open_inventory)

        line_blend_btn = QPushButton("Line Blend…", self)
        line_blend_btn.clicked.connect(self._on_open_line_blend)

        triaxial_btn = QPushButton("Triaxial Blend…", self)
        triaxial_btn.clicked.connect(self._on_open_triaxial)

        self.recipe_search = QLineEdit(self)
        self.recipe_search.setPlaceholderText("Search name or tag…")
        self.recipe_search.setClearButtonEnabled(True)
        self.recipe_search.textChanged.connect(self._on_recipe_filter_changed)

        sidebar = QWidget(self)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.addWidget(QLabel("<b>Recipes</b>", self))
        sidebar_layout.addWidget(self.recipe_search)
        sidebar_layout.addWidget(self.recipe_list)
        sidebar_layout.addLayout(sidebar_buttons)
        sidebar_layout.addWidget(inventory_btn)
        sidebar_layout.addWidget(line_blend_btn)
        sidebar_layout.addWidget(triaxial_btn)

        # -- editor + chemistry panel -----------------------------------------
        self.editor = RecipeEditor(self.cache, self)
        # recipeChanged fires on every keystroke, row add and unit change, and
        # each firing used to run the full chemistry recompute plus an
        # inventory refresh. Coalesce a burst of edits into one recompute
        # once the user pauses; _on_recipe_changed itself stays immediate for
        # the load / New / Delete paths, which must not lag behind the editor.
        self._recipe_changed_timer = QTimer(self)
        self._recipe_changed_timer.setSingleShot(True)
        self._recipe_changed_timer.setInterval(200)  # ms
        self._recipe_changed_timer.timeout.connect(self._on_recipe_changed)
        self.editor.recipeChanged.connect(self._schedule_recipe_changed)

        save_btn = QPushButton("Save recipe", self)
        save_btn.clicked.connect(self._on_save_recipe)

        editor_container = QWidget(self)
        editor_layout = QVBoxLayout(editor_container)
        editor_layout.addWidget(self.editor)
        editor_layout.addWidget(save_btn)

        # A recipe with more than a handful of material rows could
        # outgrow the pane's height with nowhere to go -- the table's
        # own scrollbar only helps once something above it constrains
        # its height, and nothing did. Wrapping the whole editor in a
        # scroll area (same pattern as chem_scroll/inventory_scroll
        # below) guarantees every row and the Save button stay reachable
        # regardless of how long the recipe gets.
        editor_scroll = QScrollArea(self)
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setWidget(editor_container)

        self.chem_panel = ChemistryPanel(self.conn, self)
        chem_scroll = QScrollArea(self)
        chem_scroll.setWidgetResizable(True)
        chem_scroll.setWidget(self.chem_panel)

        self.inventory_panel = InventoryPanel(self.conn, self.cache, self)
        # The panel is fed on a debounce; a deduction has to read the editor's
        # rows directly so it can't plan from the pre-edit state.
        self.inventory_panel.set_rows_provider(
            lambda: (self.editor.row_states(), self.editor.amount_unit)
        )
        # Mixing a batch deducts stock from the panel itself; the Inventory
        # screen (when open) holds its own table and needs to reload.
        self.inventory_panel.inventoryChanged.connect(self._on_inventory_deducted)
        inventory_scroll = QScrollArea(self)
        inventory_scroll.setWidgetResizable(True)
        inventory_scroll.setWidget(self.inventory_panel)

        self.materials_browser = MaterialsBrowser(self.cache, self)

        self.firing_history_panel = FiringHistoryPanel(self.conn, self)
        # The firing-tests table plus the photo gallery below it can
        # outgrow the tab's height (same reasoning as editor_scroll) --
        # wrapped so nothing there becomes unreachable.
        firing_history_scroll = QScrollArea(self)
        firing_history_scroll.setWidgetResizable(True)
        firing_history_scroll.setWidget(self.firing_history_panel)

        self.recipe_log_screen = RecipeLogScreen(self.conn, self)
        self.recipe_log_screen.recipeOpenRequested.connect(self.open_recipe_by_id)
        # A firing test add/edit/delete changes what the log's "last
        # fired cone/surface/defects" columns should show -- keep them
        # in sync without the log needing its own live cache.
        self.firing_history_panel.firingTestsChanged.connect(self.recipe_log_screen.refresh)
        # Suggestions for a recorded defect come from the chemistry of the
        # recipe that is loaded (the firing history always belongs to it).
        self.firing_history_panel.set_advice_provider(self._advice_for_firing)

        self.clay_bodies_screen = ClayBodiesScreen(self.conn, self)
        # The Chemistry tab's "Compare to clay body" picker has its own
        # snapshot of the clay_bodies list (see ChemistryPanel.
        # refresh_clay_bodies) -- keep it in sync on add/edit/delete the
        # same way the firing-tests -> recipe-log wiring above does.
        self.clay_bodies_screen.changed.connect(self.chem_panel.refresh_clay_bodies)

        self.recipe_comparison_screen = RecipeComparisonScreen(self.conn, self.cache, self)

        side_tabs = QTabWidget(self)
        side_tabs.addTab(chem_scroll, "Chemistry")
        side_tabs.addTab(inventory_scroll, "Inventory && Shopping List")
        side_tabs.addTab(self.materials_browser, "Materials Database")
        side_tabs.addTab(self.clay_bodies_screen, "Clay Bodies")
        side_tabs.addTab(firing_history_scroll, "Firing History")
        side_tabs.addTab(self.recipe_log_screen, "Recipe Log")
        side_tabs.addTab(self.recipe_comparison_screen, "Compare Recipes")

        main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        main_splitter.addWidget(sidebar)
        main_splitter.addWidget(editor_scroll)
        main_splitter.addWidget(side_tabs)
        main_splitter.setStretchFactor(0, 0)
        main_splitter.setStretchFactor(1, 2)
        main_splitter.setStretchFactor(2, 2)
        main_splitter.setSizes([220, 560, 420])

        self.setCentralWidget(main_splitter)

        # -- File menu: backups ---------------------------------------------------
        file_menu = self.menuBar().addMenu("&File")
        backup_action = file_menu.addAction("Back up database now")
        backup_action.setShortcut("Ctrl+B")
        backup_action.triggered.connect(self._on_backup_now)
        restore_action = file_menu.addAction("Restore from backup…")
        restore_action.triggered.connect(self._on_restore_from_backup)
        copy_backup_action = file_menu.addAction("Copy latest backup to…")
        copy_backup_action.setToolTip(
            "Write a consistent copy of the database somewhere else (a USB stick, "
            "a synced folder) so losing this machine doesn't lose the records"
        )
        copy_backup_action.triggered.connect(self._on_copy_backup)

        file_menu.addSeparator()
        export_action = file_menu.addAction("Export recipe sheet…")
        export_action.setToolTip("Printable bench sheet (HTML) or spreadsheet (CSV) for the loaded recipe")
        export_action.triggered.connect(self._on_export_recipe)
        history_action = file_menu.addAction("Recipe history…")
        history_action.setToolTip("Every saved version of this recipe, with diffs and restore")
        history_action.triggered.connect(self._on_open_recipe_history)

        file_menu.addSeparator()
        import_action = file_menu.addAction("Import recipe from text…")
        import_action.setShortcut("Ctrl+I")
        import_action.setToolTip(
            "Paste a recipe from a book, a handout or a website into a new recipe "
            "instead of retyping it row by row"
        )
        import_action.triggered.connect(self._on_import_recipe_text)

        self.statusBar().showMessage("Ready", 3000)

        self._reload_recipe_list()
        # Deliberate, not the accident it used to be: QListWidget auto-
        # promotes row 0 to "current" once the widget is actually shown
        # (deferred past _reload_recipe_list()'s blockSignals(True)
        # window, confirmed directly -- currentRow() stayed -1 immediately
        # after adding items, even unblocked, and only became 0 once
        # show()+processEvents() ran), which was silently loading
        # whichever recipe happened to be first the moment any recipe
        # existed at startup -- invisible through Phase 4 since every
        # verification ran against an empty database. Since
        # list_recipes() already orders most-recently-created first,
        # "whichever recipe is first" is actually the most recent one,
        # so rather than fight Qt's timing to force a blank start,
        # this selects it outright and makes that the real behavior:
        # reopen to whatever you were last working on.
        if self.recipe_list.count() > 0:
            self.recipe_list.setCurrentRow(0)  # fires currentItemChanged -> _on_recipe_selected, which loads it
        else:
            self._on_recipe_changed()  # populate chemistry panel for the blank initial state
        self._refresh_notes()

    # -- database health / backups ------------------------------------------------

    def _warn_if_database_is_damaged(self) -> None:
        """Report a failed integrity check once, at startup.

        Only reached when something is actually wrong: a healthy file makes
        PRAGMA integrity_check return a single "ok".
        """
        try:
            problems = integrity_problems(self.conn)
        except sqlite3.Error as exc:
            problems = [str(exc)]
        if not problems:
            return
        QMessageBox.warning(
            self,
            "Database problem",
            "The database failed its integrity check:\n\n"
            + "\n".join(f"• {problem}" for problem in problems[:5])
            + "\n\nRestore a backup from File → Restore from backup… before saving more work.",
        )

    def _on_backup_now(self) -> None:
        try:
            copy = create_backup(self.conn, self.db_path)
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't back up the database", exc)
            return
        self.statusBar().showMessage(f"Backed up to {copy.name}", 6000)

    def _on_restore_from_backup(self) -> None:
        existing = list_backups(self.db_path)
        chosen, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Restore from backup",
            str(existing[0].parent if existing else self.db_path.parent),
            "Database backups (*.db);;All files (*)",
        )
        if not chosen:
            return
        if not self._confirm_editor_not_lost():
            return

        confirm = QMessageBox.question(
            self,
            "Restore from backup",
            f'Replace everything currently in the database with "{Path(chosen).name}"?\n\n'
            "The current database is copied into the backups folder first, so "
            "this can be undone by restoring that copy.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            safety_path = restore_backup(self.conn, self.db_path, Path(chosen))
        except (OSError, ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Couldn't restore that backup",
                exc,
                summary="Nothing in the database was changed.",
            )
            return
        self._show_restored_database(safety_path)

    def _show_restored_database(self, safety_path: Path) -> None:
        """Bring every widget back in line with the replaced database."""
        self.current_recipe_id = None
        self.editor.clear()  # also marks the editor clean
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        # The materials browser refreshes from this cache signal; clay bodies
        # aren't in the cache, so they need telling separately.
        self.cache.refresh()
        self.clay_bodies_screen.refresh()
        self.chem_panel.refresh_clay_bodies()
        self._refresh_library_views()
        self.firing_history_panel.set_recipe(None)
        if self.inventory_screen is not None:
            self.inventory_screen.reload()
        self._on_recipe_changed()
        self.statusBar().showMessage(
            f"Database restored. The replaced state was saved as {safety_path.name}.", 8000
        )

    # -- recipe list -------------------------------------------------------------

    def _recipe_matches(self, recipe, needle: str) -> bool:
        """True when the sidebar filter should show this recipe.

        Matches the name and any tag; the material list is not searched here --
        that is the Recipe Log tab's job, and keeping this cheap means the
        filter can run on every keystroke.
        """
        if not needle:
            return True
        if needle in recipe.name.lower():
            return True
        return any(needle in tag for tag in split_tags(getattr(recipe, "tags", "")))

    def _on_recipe_filter_changed(self, _text: str = "") -> None:
        """Re-filter the sidebar; the recipe that is open stays open."""
        self._reload_recipe_list()
        self._select_recipe_silently(self.current_recipe_id)

    def _reload_recipe_list(self, select_id: Optional[int] = None) -> None:
        self.recipe_list.blockSignals(True)
        self.recipe_list.clear()
        needle = self.recipe_search.text().strip().lower()
        for recipe in list_recipes(self.conn):
            if not self._recipe_matches(recipe, needle):
                continue
            item = QListWidgetItem(recipe.name)
            item.setData(Qt.ItemDataRole.UserRole, recipe.id)
            self.recipe_list.addItem(item)
            if select_id is not None and recipe.id == select_id:
                self.recipe_list.setCurrentItem(item)
        self.recipe_list.blockSignals(False)

    def _refresh_library_views(self, select_id: Optional[int] = None) -> None:
        """Rebuild every view that keeps its own copy of the recipe list.

        A save, delete, duplicate, blend or restore all change that list; this
        is the one place that knows which views have to follow.
        """
        self._reload_recipe_list(select_id=select_id)
        self.recipe_log_screen.refresh()
        self.recipe_comparison_screen.refresh_recipe_list()

    def open_recipe_by_id(self, recipe_id: int) -> None:
        """Selects the given recipe in the sidebar, which fires
        currentItemChanged -> _on_recipe_selected and does the actual
        loading -- shared entry point for the sidebar's own clicks and
        for the Recipe Log tab's "Open"/double-click actions, so both
        paths load a recipe exactly the same way."""
        item = self._find_recipe_item(recipe_id)
        if item is None:
            self.statusBar().showMessage(f"Recipe {recipe_id} not found.", 4000)
            return
        self.recipe_list.setCurrentItem(item)

    def _confirm_editor_not_lost(self) -> bool:
        """True when it is safe to replace what the editor is showing.

        Edits live only in the widgets until Save writes them, so switching
        recipes, pressing New or closing the window used to throw them away
        silently. Saving counts as safe only if the save actually went
        through -- a validation refusal leaves the editor modified, and that
        aborts the switch rather than dropping the edits the user just chose
        to keep.
        """
        if not self.editor.is_modified():
            return True
        name = self.editor.name_edit.text().strip() or "This recipe"
        choice = ask_unsaved_changes(self, name)
        if choice == UNSAVED_DISCARD:
            return True
        if choice == UNSAVED_SAVE:
            self._on_save_recipe()
            return not self.editor.is_modified()
        return False

    def _find_recipe_item(self, recipe_id: Optional[int]) -> Optional[QListWidgetItem]:
        for i in range(self.recipe_list.count()):
            item = self.recipe_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == recipe_id:
                return item
        return None

    def _select_recipe_silently(self, recipe_id: Optional[int]) -> None:
        """Select `recipe_id` (None = nothing) without firing the load path.

        Used to put the sidebar back after Cancel and, after a save made from
        inside a switch, to re-select the row the user clicked -- saving
        rebuilds the list, so the item object from before no longer exists.
        """
        self.recipe_list.blockSignals(True)
        try:
            item = self._find_recipe_item(recipe_id) if recipe_id is not None else None
            if item is None:
                self.recipe_list.setCurrentRow(-1)
            else:
                self.recipe_list.setCurrentItem(item)
        finally:
            self.recipe_list.blockSignals(False)

    def _on_recipe_selected(self, current: Optional[QListWidgetItem], previous) -> None:
        if current is None:
            return
        recipe_id = current.data(Qt.ItemDataRole.UserRole)
        if not self._confirm_editor_not_lost():
            # The clicked row must not look selected while the editor still
            # shows the recipe the user decided to keep.
            self._select_recipe_silently(previous.data(Qt.ItemDataRole.UserRole) if previous else None)
            return
        # A save from inside the guard rebuilt the list and re-selected the
        # saved recipe; put the row the user actually clicked back in front.
        self._select_recipe_silently(recipe_id)
        recipe = get_recipe(self.conn, recipe_id)
        if recipe is None:
            self.statusBar().showMessage(f"Recipe {recipe_id} no longer exists.", 4000)
            self._reload_recipe_list()
            return
        self.current_recipe_id = recipe.id
        self.editor.load_recipe(recipe)
        # Start the inventory cross-reference from the batch size this recipe
        # is actually mixed at, rather than whatever the tab last showed.
        self.inventory_panel.adopt_batch_weight(recipe.batch_weight, recipe.batch_weight_unit)
        self.firing_history_panel.set_recipe(self.current_recipe_id)
        self._on_recipe_changed()

    def _on_new_recipe(self) -> None:
        if not self._confirm_editor_not_lost():
            return
        self.current_recipe_id = None
        self.editor.clear()
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        # Set current to nothing rather than clearSelection(): Qt distinguishes
        # "selected" from "current", and clearSelection() alone leaves the
        # previous item as "current" -- meaning a click back onto that same
        # recipe right after "New" wouldn't re-fire currentItemChanged (it only
        # fires when current *changes*) and the editor would stay stuck on the
        # blank new-recipe state. Signals are blocked because the rest of this
        # handler already does what a load would do.
        self._select_recipe_silently(None)
        self.firing_history_panel.set_recipe(None)
        self.statusBar().showMessage("New recipe -- not yet saved.", 3000)
        self._on_recipe_changed()

    def _on_duplicate_recipe(self) -> None:
        if self.current_recipe_id is None:
            QMessageBox.information(
                self, "Nothing to duplicate", "No saved recipe is currently selected."
            )
            return
        if not self._confirm_editor_not_lost():
            return
        try:
            new_id = duplicate_recipe(self.conn, self.current_recipe_id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self, "Couldn't duplicate recipe", exc, summary="Nothing was added to the database."
            )
            return
        copy = get_recipe(self.conn, new_id)
        self._refresh_library_views()
        self.open_recipe_by_id(new_id)
        self.statusBar().showMessage(
            f'Duplicated as "{copy.name}".' if copy else "Recipe duplicated.", 5000
        )

    def _on_delete_recipe(self) -> None:
        if self.current_recipe_id is None:
            QMessageBox.information(self, "Nothing to delete", "No saved recipe is currently selected.")
            return
        recipe_name = self.editor.name_edit.text()
        confirm = QMessageBox.question(
            self,
            "Delete recipe",
            f'Delete "{recipe_name}"? This also deletes its test-firing '
            "history and any attached photos. This cannot be undone.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_recipe(self.conn, self.current_recipe_id)
        except (ValueError, sqlite3.Error) as exc:
            # Same reasoning as _on_save_recipe: delete_recipe runs its DELETE
            # inside one transaction, so a failure means the recipe, its items
            # and its firing tests are all still there. Report it and stay on
            # the recipe the window is showing rather than clearing the editor
            # and pointing at an id we could not remove.
            report_write_failure(
                self,
                "Couldn't delete recipe",
                exc,
                summary=f'"{recipe_name}" was not deleted, and nothing in the database was changed.',
            )
            return
        self.current_recipe_id = None
        self.editor.clear()
        self.firing_history_panel.set_recipe(None)
        self._refresh_library_views()
        self.statusBar().showMessage("Recipe deleted.", 3000)
        self._on_recipe_changed()

    def _on_save_recipe(self) -> None:
        if self.editor.confirm_and_get_errors() is not None:
            return  # editor already showed the message box

        recipe = self.editor.to_recipe(existing_id=self.current_recipe_id)
        db_items = self.editor.db_items()

        # One transaction for the recipe's own fields AND its item list: a
        # failure in either half leaves the stored recipe exactly as it was,
        # never renamed with the previous formulation still attached.
        is_new = self.current_recipe_id is None
        try:
            self.current_recipe_id = save_recipe(self.conn, recipe, db_items)
        except (ValueError, sqlite3.Error) as exc:
            # save_recipe is atomic, so a failure here means nothing was
            # written: the stored recipe is exactly as it was and the user
            # can fix the offending row and press Save again. Say so rather
            # than letting the exception escape into the Qt event loop,
            # where it would abort this handler with no visible message.
            report_write_failure(
                self,
                "Couldn't save recipe",
                exc,
                summary=f'"{recipe.name}" was not saved, and nothing in the database was changed.',
            )
            return
        if is_new:
            # A firing test needs a real recipe_id to attach to -- this
            # is the moment a brand-new recipe first gets one, so the
            # Firing History tab's "save first" placeholder can now
            # switch to the real add-firing-test UI.
            self.firing_history_panel.set_recipe(self.current_recipe_id)

        self.editor.mark_clean()
        self._refresh_library_views(select_id=self.current_recipe_id)
        self.statusBar().showMessage(f'Saved "{recipe.name}".', 3000)

    def _on_import_recipe_text(self) -> None:
        """Paste a recipe into a NEW recipe (File -> Import recipe from text)."""
        dialog = ImportRecipeDialog(self.cache, parent=self)
        if not dialog.exec():
            return
        # Asked only after the paste has been accepted, so cancelling the
        # dialog never touches the recipe that is currently open.
        if not self._confirm_editor_not_lost():
            return
        self.current_recipe_id = None
        self.editor.clear()
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        self._select_recipe_silently(None)
        self.firing_history_panel.set_recipe(None)
        self.editor.replace_rows(dialog.rows, dialog.unit_mode)
        if dialog.suggested_name and not self.editor.name_edit.text().strip():
            self.editor.name_edit.setText(dialog.suggested_name)
        if dialog.suggested_cone and not self.editor.target_cone_edit.text().strip():
            self.editor.target_cone_edit.setText(dialog.suggested_cone)
        self._on_recipe_changed()
        self.statusBar().showMessage(
            f"Imported {len(dialog.rows)} row(s) into a new recipe -- review, then Save.",
            8000,
        )

    # -- chemistry panel -----------------------------------------------------------

    def _schedule_recipe_changed(self) -> None:
        """Debounce entry point for the editor's recipeChanged signal.

        Restarting the timer on every edit pushes the recompute out until
        the user actually pauses, so typing "Custer" costs one chemistry +
        inventory update rather than six.
        """
        self._recipe_changed_timer.start()

    def _on_recipe_changed(self) -> None:
        # An immediate recompute supersedes a debounced one still pending
        # (load / New / Delete call this directly).
        self._recipe_changed_timer.stop()
        rows = self.editor.row_states()
        items, skipped = build_umf_items(rows, self.cache.as_dict())
        self.chem_panel.update_from_items(items)
        if skipped:
            self.statusBar().showMessage(skipped[-1], 4000)
        self.inventory_panel.refresh(rows, self.editor.amount_unit)

    # -- inventory -----------------------------------------------------------------

    def _on_inventory_deducted(self) -> None:
        if self.inventory_screen is not None:
            self.inventory_screen.reload()
        self._refresh_notes()

    # -- export / history / off-machine backup -------------------------------------

    def _advice_for_firing(self, firing_test):
        """Ranked suggestions for one recorded firing (core.chemistry.advice)."""
        return firing_advice(
            firing_test.defects,
            self.chem_panel.current_compatibility,
            self.chem_panel.current_coe,
        )

    def _refresh_notes(self) -> None:
        """Backup age and low stock, in one status-bar line.

        Shown at startup and after stock changes; deliberately not a modal --
        it should be easy to notice and easy to ignore.
        """
        notes = []
        stale = stale_backup_note(self.db_path)
        if stale:
            notes.append(stale)
        low = list_low_stock(self.conn)
        if low:
            notes.append(f"{len(low)} material(s) at or below their reorder threshold.")
        if notes:
            self.statusBar().showMessage(" ".join(notes))

    def _on_export_recipe(self) -> None:
        """Write a printable bench sheet (HTML) or a CSV of the loaded recipe."""
        if self.current_recipe_id is None:
            QMessageBox.information(self, "Nothing to export", "No saved recipe is currently selected.")
            return
        recipe = get_recipe(self.conn, self.current_recipe_id)
        if recipe is None:
            QMessageBox.information(self, "Nothing to export", "That recipe no longer exists.")
            return
        safe_name = "".join(
            ch if ch.isalnum() or ch in " -_" else "_" for ch in recipe.name
        ).strip() or "recipe"
        suggested = self.db_path.parent / f"{safe_name} bench sheet.html"
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export recipe sheet",
            str(suggested),
            "Recipe sheet (*.html);;Spreadsheet (*.csv)",
        )
        if not chosen:
            return
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        wants_csv = str(chosen).lower().endswith(".csv") or "csv" in (selected_filter or "").lower()
        try:
            if wants_csv:
                text = recipe_csv(rows)
            else:
                text = bench_sheet_html(
                    recipe,
                    rows,
                    list_firing_tests(self.conn, recipe.id),
                    {body.id: body.name for body in list_clay_bodies(self.conn)},
                )
            Path(chosen).write_text(text, encoding="utf-8")
        except OSError as exc:
            report_write_failure(self, "Couldn't export the recipe", exc)
            return
        self.statusBar().showMessage(f"Exported to {Path(chosen).name}", 6000)

    def _on_open_recipe_history(self) -> None:
        """Show every saved version of the loaded recipe, with restore."""
        if self.current_recipe_id is None:
            QMessageBox.information(
                self, "Nothing to show", "No saved recipe is currently selected."
            )
            return
        if not self._confirm_editor_not_lost():
            return
        material_names = {m.id: m.name for m in self.cache.as_dict().values()}
        dialog = RevisionHistoryDialog(self.conn, self.current_recipe_id, material_names, self)
        dialog.exec()
        if not dialog.restored:
            return
        recipe = get_recipe(self.conn, self.current_recipe_id)
        if recipe is not None:
            self.editor.load_recipe(recipe)
            self.inventory_panel.adopt_batch_weight(recipe.batch_weight, recipe.batch_weight_unit)
            self._on_recipe_changed()
        self._refresh_library_views()
        self._select_recipe_silently(self.current_recipe_id)
        self.statusBar().showMessage("Restored an earlier version of this recipe.", 6000)

    def _on_copy_backup(self) -> None:
        """Write a consistent copy of the database outside the app's folder."""
        suggested = self.db_path.parent / "glaze_analyzer-export.db"
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Copy a backup to",
            str(suggested),
            "Database (*.db);;All files (*)",
        )
        if not chosen:
            return
        try:
            export_backup(self.conn, Path(chosen))
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't copy the backup", exc)
            return
        self.statusBar().showMessage(f"Backup copied to {Path(chosen).name}", 6000)

    def _on_open_inventory(self) -> None:
        if self.inventory_screen is None:
            self.inventory_screen = InventoryScreen(self.conn, self.cache, self)
            self.inventory_screen.inventoryChanged.connect(self.inventory_panel.on_inventory_changed)
        else:
            self.inventory_screen.reload()
        self.inventory_screen.show()
        self.inventory_screen.raise_()
        self.inventory_screen.activateWindow()

    # -- line blends -----------------------------------------------------------------

    def _on_open_line_blend(self) -> None:
        dialog = LineBlendDialog(self.conn, self.cache, self)
        dialog.blendsSaved.connect(self._on_line_blend_saved)
        dialog.exec()

    def _on_line_blend_saved(self) -> None:
        # New recipes were added directly to the database -- every
        # widget with its own snapshot of the recipe list needs telling,
        # same set of refreshes _on_save_recipe/_on_delete_recipe do
        # (including Compare Recipes' own recipe list, which a line blend
        # just added to).
        self._refresh_library_views()

    # -- triaxial blends -----------------------------------------------------------------

    def _on_open_triaxial(self) -> None:
        dialog = TriaxialDialog(self.conn, self.cache, self)
        dialog.blendsSaved.connect(self._on_triaxial_saved)
        dialog.exec()

    def _on_triaxial_saved(self) -> None:
        # Same reasoning as _on_line_blend_saved: new recipes were added
        # directly to the database, so every widget with its own
        # snapshot of the recipe list needs telling.
        self._refresh_library_views()
        self.statusBar().showMessage("Triaxial blend recipes saved.", 3000)

    # -- window lifecycle ----------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        """Without this the last unsaved recipe dies with the process."""
        if not self._confirm_editor_not_lost():
            event.ignore()
            return
        super().closeEvent(event)
