"""
Main window: recipe list sidebar + recipe editor + chemistry panel.
Ties together core.models (Phase 1 CRUD, including this phase's new
save_recipe) and core.chemistry (Phase 2) with the
widgets in this package. This is the only module that owns the
database connection and top-level save/load/delete flow.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QInputDialog,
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
    QComboBox,
)

from core.about import APP_NAME, about_text
from core.backup import (
    create_backup,
    export_backup,
    integrity_problems,
    list_backups,
    restore_backup,
    stale_backup_note,
)
from core.chemistry.advice import firing_advice
from core.chemistry.summary import summarize_chemistry, summary_line
from core.database import DEFAULT_DB_PATH, get_connection
from core.glazy import glazy_text
from core.hazards import flag_materials
from core import phone_import
from core.seed import (
    add_missing_seed_aliases,
    add_missing_seed_materials,
    missing_seed_aliases,
    missing_seed_materials,
)
from core.material_import import bundled_materials_path
from core.layering import layered_details
from core.export import (
    recipe_book_cover_html,
    recipe_book_contents_html,
    bench_sheet_html,
    bench_sheet_rows,
    bucket_label_html,
    recipe_as_text,
    recipe_csv,
    shopping_list_html,
    shopping_list_text,
)
from core.library_health import (
    DUPLICATE_MATERIALS,
    LOW_STOCK,
    MATERIALS_AUDIT,
    STARTER_ALIASES,
    STALE_BACKUP,
    UNUSED_PHOTOS,
    check_library,
)
from core.models import (
    delete_recipe,
    duplicate_recipe,
    get_material_by_name,
    get_recipe,
    list_clay_bodies,
    list_firing_tests,
    list_low_stock,
    list_recipes,
    normalize_tags,
    save_recipe,
    set_recipe_dry_material_sg,
    set_recipe_mixed_on,
    split_tags,
)
from core.projects import list_projects, recipe_ids_for_project
from core.recipe_files import missing_photos, resolve_photo_path
from ui.error_reporting import report_write_failure
from ui.guide import open_user_guide
from ui.screen_fit import fit_window_to_screen, screen_room
from ui.materials_cache import MaterialsCache
from ui.recipe_editor import RecipeEditor
from ui.chemistry_panel import ChemistryPanel
from ui.inventory_panel import InventoryPanel
from ui.inventory_screen import InventoryScreen
from ui.materials_browser import MaterialsBrowser
from ui.firing_history_panel import FiringHistoryPanel
from ui.glaze_lookbook_screen import GlazeLookbookScreen
from ui.recipe_log_screen import RecipeLogScreen
from ui.clay_bodies_screen import ClayBodiesScreen
from ui.buckets_screen import BucketsScreen
from core.buckets import (
    BUCKET_SG_DEFAULT_SOURCE,
    Bucket,
    bucket_choice_dry_sg_note,
    bucket_choice_label,
    bucket_estimate_sg,
    bucket_sheet_label,
    latest_bucket,
    list_buckets_for_recipe,
    update_bucket,
)
from ui.recipe_comparison_screen import RecipeComparisonScreen
from ui.line_blend_dialog import LineBlendDialog
from ui.triaxial_dialog import TriaxialDialog
from ui.recipe_editor_logic import PERCENT, build_umf_items
from ui.revision_history_dialog import RevisionHistoryDialog
from ui.import_recipe_dialog import ImportRecipeDialog
from ui.unit_conversion import convert
from ui.bench_mode_dialog import BenchModeDialog
from ui.cone_converter_dialog import ConeConverterDialog
from ui.editor_history import clear_draft, read_draft
from ui.global_search_dialog import GlobalSearchDialog
from ui.kiln_log_screen import KilnLogScreen
from ui.material_import_dialog import MaterialImportDialog
from ui.material_merge_dialog import MaterialMergeDialog
from ui.materials_audit_screen import MaterialsAuditScreen
from ui.pdf_export import document_page_counts, write_pdf, write_pdf_pages
from ui.pdf_preview import show_preview
from ui.substitute_material_dialog import SubstituteMaterialDialog
from ui.tag_manager_dialog import TagManagerDialog
from ui.variants_screen import VariantsScreen
from ui.stull_chart_view import StullChartView
from ui.durability_triangle_view import DurabilityTriangleView
from ui.inventory_logic import shopping_list_items
from ui.archive_dialog import ArchiveDialog
from ui.phone_import_dialog import PhoneImportDialog
from ui.phone_copies_dialog import PhoneCopiesDialog
from ui.backup_verify_dialog import BackupVerifyDialog
from ui.bulk_operation import discard_undo_point, run_bulk_operation
from ui.chemistry_filter_dialog import ChemistryFilterDialog
from ui.defect_guide_dialog import DefectGuideDialog
from ui.firing_load_dialog import FiringLoadDialog
from ui.fit_record_panel import FitRecordPanel
from ui.photo_cleanup_dialog import PhotoCleanupDialog
from ui.library_check_dialog import LibraryCheckDialog
from ui.preferences_dialog import PreferencesDialog
from ui.settings import AppSettings, restore_window, save_window
from ui.undo_journal_dialog import UndoJournalDialog
from ui.limits_dialog import LimitsDialog
from ui.projects_dialog import ProjectsDialog
from ui.recipe_card import render_recipe_card, save_recipe_card
from ui.schedule_library_dialog import ScheduleLibraryDialog
from ui.target_solver_dialog import TargetSolverDialog
from ui.test_records_dialog import TestRecordsDialog
from ui.test_curves_dialog import TestCurvesDialog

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


# The standing notes share the status bar with operation messages. The cap
# keeps a long list of warnings from crowding the message off the bar; the
# label can also shrink below its text width, so it never widens the window.
NOTES_MAX_WIDTH = 700
# On a narrow window the notes give way, so the operation message keeps this
# much of the bar instead of being pushed off it.
MESSAGE_MIN_ROOM = 400


class _StatusNotesLabel(QLabel):
    """A status-bar label that yields width to the message beside it."""

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())


class MainWindow(QMainWindow):
    def __init__(self, db_path=None, settings=None):
        super().__init__()
        # Injected by the settings suite so preferences round-trip against a
        # throwaway INI file instead of the user's real settings store.
        self.settings = settings if settings is not None else AppSettings()
        self.setWindowTitle("Ceramic Glaze Analyzer")
        # A laptop at 150% display scaling has less room than 1200x760.
        room_width, room_height = screen_room()
        self.resize(min(1200, room_width), min(760, room_height))

        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.conn = get_connection(self.db_path)
        # Before any of the file is read and re-saved: a damaged database is
        # worth knowing about now, with the repair path (restore a backup)
        # one menu item away, rather than on the first failed save.
        self._warn_if_database_is_damaged()
        self.cache = MaterialsCache(self.conn)
        self.current_recipe_id: Optional[int] = None
        self.inventory_screen: Optional[InventoryScreen] = None  # lazily created, reused, non-modal
        # Standing notes (backup age, missing photos, low stock) live in the
        # status bar's permanent corner, not in the transient message: an
        # operation result would otherwise erase them the moment it appeared.
        self.notes_label = _StatusNotesLabel(self)
        self.notes_label.setMaximumWidth(NOTES_MAX_WIDTH)
        self.notes_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.notes_label.setVisible(False)
        self.statusBar().addPermanentWidget(self.notes_label)
        # The library check answer, once a check has run. A permanent corner
        # label keeps it from being erased by the next operation's message.
        self.check_label = QLabel(self)
        self.check_label.setVisible(False)
        self.statusBar().addPermanentWidget(self.check_label)

        # -- recipe list sidebar -----------------------------------------------
        self.recipe_list = QListWidget(self)
        self.recipe_list.setAccessibleName("Recipes")
        self.recipe_list.setIconSize(QSize(30, 30))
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
        self.recipe_search.setAccessibleName("Search recipes by name or tag")
        self.recipe_search.setPlaceholderText("Search name or tag…")
        self.recipe_search.setClearButtonEnabled(True)
        self.recipe_search.textChanged.connect(self._on_recipe_filter_changed)

        self.project_filter = QComboBox(self)
        self.project_filter.setAccessibleName("Project filter")
        self.project_filter.setToolTip("Show all recipes, unfiled recipes, or one project")
        self.project_filter.currentIndexChanged.connect(self._on_recipe_filter_changed)

        sidebar = QWidget(self)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.addWidget(QLabel("<b>Recipes</b>", self))
        sidebar_layout.addWidget(self.recipe_search)
        sidebar_layout.addWidget(self.project_filter)
        sidebar_layout.addWidget(self.recipe_list)
        sidebar_layout.addLayout(sidebar_buttons)
        sidebar_layout.addWidget(inventory_btn)
        sidebar_layout.addWidget(line_blend_btn)
        sidebar_layout.addWidget(triaxial_btn)

        # -- editor + chemistry panel -----------------------------------------
        self.editor = RecipeEditor(self.cache, self)
        # Crash-safe drafts: every edit is also written here on a short debounce
        # and offered back at the next start, so a power cut cannot take an
        # hour of row entry with it.
        self.editor.set_draft_path_provider(self._draft_path)
        self.editor.set_draft_interval_ms(self.settings.draft_autosave_ms())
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

        self.chem_panel = ChemistryPanel(
            self.conn, self, settings=self.settings, cache=self.cache
        )
        self.chem_scroll = chem_scroll = QScrollArea(self)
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
        # "Scale the batch to use up this material" lives in the panel; the
        # editor owns the batch-weight controls.
        self.inventory_panel.batchWeightSuggested.connect(self._on_batch_weight_suggested)
        inventory_scroll = QScrollArea(self)
        inventory_scroll.setWidgetResizable(True)
        inventory_scroll.setWidget(self.inventory_panel)

        self.materials_browser = MaterialsBrowser(self.cache, self)

        self.firing_history_panel = FiringHistoryPanel(self.conn, self)
        # The firing-tests table plus the photo gallery below it can
        # outgrow the tab's height (same reasoning as editor_scroll) --
        # wrapped so nothing there becomes unreachable.
        self.firing_history_scroll = firing_history_scroll = QScrollArea(self)
        firing_history_scroll.setWidgetResizable(True)
        firing_history_scroll.setWidget(self.firing_history_panel)

        self.recipe_log_screen = RecipeLogScreen(self.conn, self)
        self.recipe_log_screen.recipeOpenRequested.connect(self.open_recipe_by_id)
        self.glaze_lookbook_screen = GlazeLookbookScreen(self.conn, self)
        self.glaze_lookbook_screen.recipeOpenRequested.connect(self.open_recipe_by_id)
        self.glaze_lookbook_screen.heroPhotoChanged.connect(self._on_hero_photo_changed)
        # A firing test add/edit/delete changes what the log's "last
        # fired cone/surface/defects" columns should show -- keep them
        # in sync without the log needing its own live cache.
        self.firing_history_panel.firingTestsChanged.connect(self.recipe_log_screen.refresh)
        self.firing_history_panel.firingTestsChanged.connect(self.glaze_lookbook_screen.refresh)
        # Keep the sidebar's "never fired" badge and tooltip current too.
        self.firing_history_panel.firingTestsChanged.connect(
            self._on_firing_tests_changed
        )
        # Suggestions for a recorded defect come from the chemistry of the
        # recipe that is loaded (the firing history always belongs to it).
        self.firing_history_panel.set_advice_provider(self._advice_for_firing)
        self.firing_history_panel.heroPhotoChanged.connect(self._on_hero_photo_changed)

        self.clay_bodies_screen = ClayBodiesScreen(self.conn, self)
        # The analysis and fit suggestions under the diagram can outgrow the
        # tab's height (same reasoning as chem_scroll above) -- wrap so every
        # section stays reachable.
        self.clay_bodies_scroll = clay_bodies_scroll = QScrollArea(self)
        clay_bodies_scroll.setWidgetResizable(True)
        clay_bodies_scroll.setWidget(self.clay_bodies_screen)
        # The Chemistry tab's "Compare to clay body" picker has its own
        # snapshot of the clay_bodies list (see ChemistryPanel.
        # refresh_clay_bodies) -- keep it in sync on add/edit/delete the
        # same way the firing-tests -> recipe-log wiring above does.
        self.clay_bodies_screen.changed.connect(self.chem_panel.refresh_clay_bodies)

        # Buckets of mixed glaze: what is in them and how much is left. They
        # follow the recipe list (a bucket names a recipe), so a save or delete
        # refreshes this tab with the rest (see _refresh_library_views).
        self.buckets_screen = BucketsScreen(self.conn, self, settings=self.settings)

        self.recipe_comparison_screen = RecipeComparisonScreen(
            self.conn, self.cache, self, settings=self.settings
        )
        # A clay body added, edited or deleted elsewhere shows in the Compare
        # tab's clay body list without a restart.
        self.clay_bodies_screen.changed.connect(
            self.recipe_comparison_screen.refresh_clay_body_list
        )
        # A firing test added, edited or deleted changes the outcome rows the
        # Compare tab shows beside the prediction.
        self.firing_history_panel.firingTestsChanged.connect(
            self.recipe_comparison_screen.refresh
        )

        self.kiln_log_screen = KilnLogScreen(self.conn, self)
        self.kiln_log_screen.recipeOpenRequested.connect(self.open_recipe_by_id)
        # A new/edited/deleted firing test changes the kiln log too.
        self.firing_history_panel.firingTestsChanged.connect(self.kiln_log_screen.refresh)
        self.variants_screen = VariantsScreen(self.conn, self.cache, self)
        self.variants_screen.recipeOpenRequested.connect(self.open_recipe_by_id)
        self.materials_audit_screen = MaterialsAuditScreen(self.conn, self.cache, self)
        self.materials_audit_screen.changed.connect(self._on_materials_changed)
        self.stull_chart_screen = StullChartView(self)
        self.durability_triangle_screen = DurabilityTriangleView(self)
        self.chem_panel.chemistryChanged.connect(self._update_chart_views)
        self._update_chart_views()

        side_tabs = QTabWidget(self)
        side_tabs.addTab(chem_scroll, "Chemistry")
        side_tabs.addTab(inventory_scroll, "Inventory && Shopping List")
        side_tabs.addTab(self.materials_browser, "Materials Database")
        side_tabs.addTab(self.materials_audit_screen, "Materials Audit")
        side_tabs.addTab(self.clay_bodies_scroll, "Clay Bodies")
        side_tabs.addTab(self.buckets_screen, "Glaze Buckets")
        side_tabs.addTab(firing_history_scroll, "Firing History")
        side_tabs.addTab(self.kiln_log_screen, "Kiln Log")
        side_tabs.addTab(self.recipe_log_screen, "Recipe Log")
        side_tabs.addTab(self.recipe_comparison_screen, "Compare Recipes")
        side_tabs.addTab(self.variants_screen, "Variants")
        side_tabs.addTab(self.glaze_lookbook_screen, "Glaze Lookbook")
        side_tabs.addTab(self.stull_chart_screen, "Stull Chart")
        side_tabs.addTab(self.durability_triangle_screen, "Durability Triangle")
        self.side_tabs = side_tabs
        self.side_tabs.currentChanged.connect(self._on_side_tab_changed)
        saved_tab = self.settings.last_tab()
        if 0 <= saved_tab < side_tabs.count():
            side_tabs.setCurrentIndex(saved_tab)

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
        verify_backup_action = file_menu.addAction("Verify backups…")
        verify_backup_action.setToolTip(
            "Check a copy's integrity, hashes and photos, and restore it to a scratch folder before trusting it"
        )
        verify_backup_action.triggered.connect(self._on_verify_backups)

        file_menu.addSeparator()
        export_action = file_menu.addAction("Export recipe sheet…")
        export_action.setToolTip(
            "Printable bench sheet (HTML or PDF) or spreadsheet (CSV) for the loaded recipe"
        )
        export_action.triggered.connect(self._on_export_recipe)
        book_action = file_menu.addAction("Export recipe book…")
        book_action.setToolTip(
            "Every saved recipe as one PDF, a page for each, for the studio shelf"
        )
        book_action.triggered.connect(self._on_export_recipe_book)
        card_action = file_menu.addAction("Export recipe card…")
        card_action.setToolTip("A shareable PNG of the recipe with its result photo")
        card_action.triggered.connect(self._on_export_recipe_card)
        text_action = file_menu.addAction("Export recipe as text…")
        text_action.setToolTip("Plain text that can be pasted into Glazy, Insight or HyperGlaze")
        text_action.triggered.connect(self._on_export_recipe_text)
        glazy_action = file_menu.addAction("Export for Glazy…")
        glazy_action.setToolTip(
            "Text for Glazy's recipe import box: name, cone and one material per line"
        )
        glazy_action.triggered.connect(self._on_export_for_glazy)
        label_action = file_menu.addAction("Print bucket label…")
        label_action.setToolTip(
            "A 4x3 in label for the bucket: name, cone, batch, date mixed, "
            "specific gravity and amount left from its Glaze Buckets record"
        )
        label_action.triggered.connect(self._on_print_bucket_label)
        shopping_action = file_menu.addAction("Export shopping list…")
        shopping_action.setToolTip("What this batch is short of, as a printable page or plain text")
        shopping_action.triggered.connect(self._on_export_shopping_list)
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
        phone_action = file_menu.addAction("Import phone recipes…")
        phone_action.setToolTip(
            "Bring in the recipes made on the phone: choose its "
            "phone-recipes-YYYY-MM-DD.json file"
        )
        # The handler takes an optional path, for the copies window's "bring
        # this one in" button. Bound straight to the action, Qt hands it the
        # action's checked flag as that path, so the menu entry did nothing.
        # Bind a call that drops the flag instead.
        phone_handler = self._on_import_phone_recipes
        phone_action.triggered.connect(lambda _checked=False: phone_handler())
        copies_action = file_menu.addAction("Phone import copies…")
        copies_action.setToolTip(
            "See the copies kept from each phone file, and delete all but the "
            "newest few"
        )
        copies_action.triggered.connect(self._on_show_phone_copies)

        # -- Edit menu: the editor's own undo history -----------------------------
        edit_menu = self.menuBar().addMenu("&Edit")
        self.undo_action = edit_menu.addAction("Undo")
        self.undo_action.setEnabled(False)
        self.undo_action.triggered.connect(self.editor.undo)
        self.redo_action = edit_menu.addAction("Redo")
        self.redo_action.setEnabled(False)
        self.redo_action.triggered.connect(self.editor.redo)
        self.editor.undoAvailable.connect(self.undo_action.setEnabled)
        self.editor.redoAvailable.connect(self.redo_action.setEnabled)
        edit_menu.addSeparator()
        find_action = edit_menu.addAction("Search recipes…")
        find_action.setShortcut("Ctrl+F")
        find_action.triggered.connect(lambda: self.recipe_search.setFocus())
        edit_menu.addSeparator()
        bulk_undo_action = edit_menu.addAction("Undo bulk change…")
        bulk_undo_action.setToolTip(
            "Roll back the last material merge, import or similar bulk operation"
        )
        bulk_undo_action.triggered.connect(self._on_undo_bulk_change)
        preferences_action = edit_menu.addAction("Preferences…")
        preferences_action.triggered.connect(self._on_preferences)

        # -- Tools menu -----------------------------------------------------------
        tools_menu = self.menuBar().addMenu("&Tools")
        library_check_action = tools_menu.addAction("Check my library…")
        library_check_action.setToolTip(
            "One list of what needs a fix: the materials audit, duplicate materials, "
            "an old backup, unused photo files, low stock and missing starter names"
        )
        library_check_action.triggered.connect(self._on_check_library)
        tools_menu.addSeparator()
        search_action = tools_menu.addAction("Search everything…")
        search_action.setShortcut("Ctrl+K")
        search_action.triggered.connect(self._on_global_search)
        limits_action = tools_menu.addAction("Glaze limits…")
        limits_action.setToolTip("Check this recipe against low/high oxide ranges")
        limits_action.triggered.connect(self._on_open_glaze_limits)
        solver_action = tools_menu.addAction("Solve from target UMF…")
        solver_action.setToolTip("Build a recipe that matches a target unity formula")
        solver_action.triggered.connect(self._on_open_target_solver)
        schedules_action = tools_menu.addAction("Kiln schedules…")
        schedules_action.setToolTip("Save and reuse named firing programs")
        schedules_action.triggered.connect(self._on_open_schedule_library)
        tests_action = tools_menu.addAction("Physical tests…")
        tests_action.setToolTip("Record leach, thermal-shock, dishwasher and other tests")
        tests_action.triggered.connect(self._on_open_physical_tests)
        curves_action = tools_menu.addAction("Test curves…")
        curves_action.setToolTip(
            "Plot shrinkage and absorption against cone, for a recipe or a clay body"
        )
        curves_action.triggered.connect(self._on_open_test_curves)
        projects_action = tools_menu.addAction("Projects…")
        projects_action.setToolTip("Group recipes into a development series, class or product line")
        projects_action.triggered.connect(self._on_open_projects)
        bench_action = tools_menu.addAction("Bench mode…")
        bench_action.setToolTip("Large weigh-out view for standing at the scale")
        bench_action.triggered.connect(self._on_open_bench_mode)
        substitute_action = tools_menu.addAction("Substitute a material…")
        substitute_action.setToolTip("Preview the chemistry if one material were swapped for another")
        substitute_action.triggered.connect(self._on_open_substitution)
        tools_menu.addSeparator()
        import_materials_action = tools_menu.addAction("Import materials from a file…")
        import_materials_action.triggered.connect(self._on_import_materials)
        bundled_action = tools_menu.addAction("Import the bundled material list…")
        bundled_action.setToolTip(
            "Open the Ceramic_materials.xlsx file that comes with the app; "
            "check the preview, then choose Import"
        )
        bundled_action.triggered.connect(self._on_import_bundled_materials)
        top_up_action = tools_menu.addAction("Add missing starter materials…")
        top_up_action.setToolTip(
            "Add the starter materials this library is missing, after a backup copy; "
            "nothing already in the library is changed"
        )
        top_up_action.triggered.connect(self._on_add_seed_materials)
        alias_action = tools_menu.addAction("Add starter aliases to existing materials…")
        alias_action.setToolTip(
            "Give the starter materials in this library the extra names the app "
            "ships with; only the alias lists change"
        )
        alias_action.triggered.connect(self._on_add_seed_aliases)
        merge_action = tools_menu.addAction("Merge duplicate materials…")
        merge_action.triggered.connect(self._on_merge_materials)
        tag_action = tools_menu.addAction("Tag manager…")
        tag_action.triggered.connect(self._on_open_tag_manager)
        cone_action = tools_menu.addAction("Cone and temperature…")
        cone_action.triggered.connect(self._on_cone_converter)
        tools_menu.addSeparator()
        load_action = tools_menu.addAction("New kiln load…")
        load_action.setToolTip("One firing that holds several test recipes")
        load_action.triggered.connect(self._on_new_kiln_load)
        filter_action = tools_menu.addAction("Filter recipes by chemistry…")
        filter_action.setToolTip("Cone, COE, material must/must-not-contain, durability zone")
        filter_action.triggered.connect(self._on_chemistry_filter)
        fit_action = tools_menu.addAction("Prediction vs outcome…")
        fit_action.setToolTip("What the chemistry predicted against what this recipe's firings recorded")
        fit_action.triggered.connect(self._on_fit_history)
        guide_action = tools_menu.addAction("Defect guide…")
        guide_action.setToolTip("Common causes and one check per recorded defect")
        guide_action.triggered.connect(self._on_defect_guide)
        tools_menu.addSeparator()
        photo_action = tools_menu.addAction("Photo cleanup…")
        photo_action.setToolTip("Find unreferenced and duplicate firing photos")
        photo_action.triggered.connect(self._on_photo_cleanup)
        archive_action = tools_menu.addAction("Library archive…")
        archive_action.setToolTip("Export or import the whole library as one file")
        archive_action.triggered.connect(self._on_library_archive)

        # -- Help menu ------------------------------------------------------------
        help_menu = self.menuBar().addMenu("&Help")
        guide_action = help_menu.addAction("User Guide")
        guide_action.setShortcut("F1")
        guide_action.setToolTip(
            "The whole guide: USER_GUIDE.pdf beside the program, or USER_GUIDE.md in the source folder"
        )
        guide_action.triggered.connect(self._on_open_user_guide)

        help_menu.addSeparator()
        about_action = help_menu.addAction("About")
        about_action.setToolTip("The version of this copy, and the folder that holds your data")
        about_action.triggered.connect(self._on_about)

        self.statusBar().showMessage("Ready", 3000)

        self._refresh_project_filter()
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
        # Offered before anything loads: loading a recipe marks the editor
        # clean, and that deletes the recovery draft -- so asking afterwards
        # only ever found a draft on an empty library.
        reopened = self._offer_draft_recovery()
        if not reopened and self.settings.remember_last_recipe():
            last_id = self.settings.last_recipe_id()
            last_item = self._find_recipe_item(last_id) if last_id is not None else None
            if last_item is not None:
                self.recipe_list.setCurrentItem(last_item)  # restores the last session's recipe
                reopened = True
        if not reopened:
            if self.recipe_list.count() > 0:
                self.recipe_list.setCurrentRow(0)  # fires currentItemChanged -> _on_recipe_selected, which loads it
            else:
                if read_draft(self._draft_path()) is None:
                    self.editor.clear(self.settings.default_amount_unit())
                self._on_recipe_changed()  # populate chemistry panel for the blank initial state
        self._refresh_notes()
        restore_window(self, self.settings)
        self._fit_restored_window()

    def showEvent(self, event) -> None:
        """Fit the window when it first appears, after any restored geometry."""
        super().showEvent(event)
        if not getattr(self, "_screen_fitted", False):
            self._screen_fitted = True
            self._fit_restored_window()

    def _fit_restored_window(self) -> None:
        """Bring a saved window back inside the screen it opens on.

        The window may have been saved on a larger screen, or at a different
        display scale. Left alone, its bottom edge lands under the task bar
        and the status bar cannot be read. On a short screen the content also
        goes in a scroll area, because the tabs alone need more height than
        the screen gives (fit_window_to_screen explains the rest).
        """
        fit_window_to_screen(self)
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        frame = self.frameGeometry()
        x = min(max(frame.left(), area.left()), area.right() - frame.width() + 1)
        y = min(max(frame.top(), area.top()), area.bottom() - frame.height() + 1)
        if (x, y) != (frame.left(), frame.top()):
            self.move(x, y)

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
            copy = create_backup(self.conn, self.db_path, keep=self.settings.backup_keep())
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't back up the database", exc)
            return
        self._refresh_notes()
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

    def _show_restored_database(
        self, safety_path: Path, headline: str = "Database restored"
    ) -> None:
        """Bring every widget back in line with the replaced database.

        `headline` opens the status message; the refreshed notes sit beside it.
        """
        self.current_recipe_id = None
        self.editor.clear(self.settings.default_amount_unit())  # also marks the editor clean
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        self.inventory_panel.set_recipe_context("")
        # The materials browser refreshes from this cache signal; clay bodies
        # aren't in the cache, so they need telling separately.
        self.cache.refresh()
        self.clay_bodies_screen.refresh()
        self.chem_panel.refresh_clay_bodies()
        self.chem_panel.refresh_limits()
        self.recipe_comparison_screen.refresh_clay_body_list()
        self._refresh_library_views()
        self.firing_history_panel.set_recipe(None)
        self.variants_screen.set_recipe(None)
        if self.inventory_screen is not None:
            self.inventory_screen.reload()
        self._on_recipe_changed()
        self._refresh_notes()
        self.statusBar().showMessage(
            f"{headline}; the replaced state was saved as {safety_path.name}.",
            8000,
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

    def _refresh_project_filter(self) -> None:
        """Rebuild the sidebar's project choices, keeping the current one."""
        current = self.project_filter.currentData()
        self.project_filter.blockSignals(True)
        try:
            self.project_filter.clear()
            self.project_filter.addItem("All recipes", "all")
            self.project_filter.addItem("Unfiled", "unfiled")
            for project in list_projects(self.conn):
                self.project_filter.addItem(project.name, project.id)
            index = self.project_filter.findData(current)
            self.project_filter.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.project_filter.blockSignals(False)

    def _on_projects_changed(self) -> None:
        """A project was added, renamed, deleted or had recipes assigned."""
        self._refresh_project_filter()
        self._reload_recipe_list()
        self._select_recipe_silently(self.current_recipe_id)
        self.glaze_lookbook_screen.refresh()

    def _on_open_projects(self) -> None:
        dialog = ProjectsDialog(self.conn, self)
        dialog.projectsChanged.connect(self._on_projects_changed)
        dialog.exec()
        # The dialog emits after each write; this also covers a cancel after an
        # earlier write, so the sidebar can never keep a stale project name.
        self._on_projects_changed()

    def _on_open_glaze_limits(self) -> None:
        LimitsDialog(self.conn, recipe_id=self.current_recipe_id, parent=self).exec()
        self.chem_panel.refresh_limits()

    def _on_open_target_solver(self) -> None:
        dialog = TargetSolverDialog(self.conn, self)
        if dialog.exec() and dialog.saved_recipe_id:
            self._refresh_library_views(select_id=dialog.saved_recipe_id)
            self.open_recipe_by_id(dialog.saved_recipe_id)

    def _on_open_schedule_library(self) -> None:
        ScheduleLibraryDialog(self.conn, self).exec()

    def _on_open_test_curves(self) -> None:
        # Not tied to the open recipe: the dialog lists every recipe and clay
        # body that has measurements, and opening from a recipe just selects it.
        TestCurvesDialog(self.conn, self.current_recipe_id, self).exec()

    def _on_open_physical_tests(self) -> None:
        if self.current_recipe_id is None:
            QMessageBox.information(
                self, "Physical tests", "Open or save a recipe before adding tests."
            )
            return
        self._open_physical_tests(self.current_recipe_id)

    def _open_physical_tests(
        self, recipe_id: int, record_id: Optional[int] = None
    ) -> None:
        """Open the tests dialog, then refresh the Recipe Log's test filters."""
        dialog = TestRecordsDialog(self.conn, recipe_id, self)
        if record_id is not None:
            dialog.select_record(record_id)
        dialog.exec()
        self.recipe_log_screen.refresh()

    def _reload_recipe_list(self, select_id: Optional[int] = None) -> None:
        self.recipe_list.blockSignals(True)
        self.recipe_list.clear()
        needle = self.recipe_search.text().strip().lower()
        project_choice = self.project_filter.currentData()
        allowed: Optional[set[int]] = None
        if project_choice not in (None, "all"):
            project_id = None if project_choice == "unfiled" else int(project_choice)
            allowed = set(recipe_ids_for_project(self.conn, project_id))
        firing_stats = {
            row["recipe_id"]: (row["n"], row["last"])
            for row in self.conn.execute(
                "SELECT recipe_id, COUNT(*) AS n, MAX(date_fired) AS last "
                "FROM firing_tests GROUP BY recipe_id"
            ).fetchall()
        }
        for recipe in list_recipes(self.conn):
            if allowed is not None and recipe.id not in allowed:
                continue
            if not self._recipe_matches(recipe, needle):
                continue
            count, last_fired = firing_stats.get(recipe.id, (0, None))
            item = QListWidgetItem(recipe.name if count else f"{recipe.name}  ·  never fired")
            item.setData(Qt.ItemDataRole.UserRole, recipe.id)
            if recipe.hero_photo:
                photo = resolve_photo_path(self.conn, recipe.hero_photo)
                if photo.is_file():
                    item.setIcon(QIcon(str(photo)))
            item.setToolTip(
                f"{count} firing test(s); last fired {last_fired}" if count
                else "No firing tests recorded yet"
            )
            self.recipe_list.addItem(item)
            if select_id is not None and recipe.id == select_id:
                self.recipe_list.setCurrentItem(item)
        self.recipe_list.blockSignals(False)

    def _on_firing_tests_changed(self) -> None:
        """Refresh the sidebar after a firing test is added, edited or deleted."""
        self._reload_recipe_list(select_id=self.current_recipe_id)

    def _refresh_library_views(self, select_id: Optional[int] = None) -> None:
        """Rebuild every view that keeps its own copy of the recipe list.

        A save, delete, duplicate, blend or restore all change that list; this
        is the one place that knows which views have to follow.
        """
        self._reload_recipe_list(select_id=select_id)
        self.recipe_log_screen.refresh()
        self.glaze_lookbook_screen.refresh()
        self.recipe_comparison_screen.refresh_recipe_list()
        self.kiln_log_screen.refresh()
        self.materials_audit_screen.refresh()
        self.buckets_screen.refresh()
        # Clay body diagrams, recipe names and glaze-fit advice all read the
        # saved recipes and materials, so they follow a library change too.
        self.clay_bodies_screen.refresh()
        # Variants follows whichever recipe its picker is showing; refresh()
        # reloads the picker, so put that recipe back afterwards.
        shown = self.variants_screen.current_recipe_id()
        self.variants_screen.refresh()
        if shown is not None:
            self.variants_screen.set_recipe(shown)

    def _apply_sidebar_filters(self, search_text: str, project_choice) -> None:
        """Set the sidebar search and project filter, then reload its list."""
        self.recipe_search.blockSignals(True)
        self.recipe_search.setText(search_text)
        self.recipe_search.blockSignals(False)
        self.project_filter.blockSignals(True)
        index = self.project_filter.findData(project_choice)
        self.project_filter.setCurrentIndex(index if index >= 0 else 0)
        self.project_filter.blockSignals(False)
        self._reload_recipe_list()
        self._select_recipe_silently(self.current_recipe_id)

    def open_recipe_by_id(self, recipe_id: int) -> None:
        """Selects the given recipe in the sidebar, which fires
        currentItemChanged -> _on_recipe_selected and does the actual
        loading -- shared entry point for the sidebar's own clicks and
        for the Recipe Log tab's "Open"/double-click actions, so both
        paths load a recipe exactly the same way."""
        item = self._find_recipe_item(recipe_id)
        restore_search: Optional[str] = None
        restore_project = None
        if item is None:
            if get_recipe(self.conn, recipe_id) is None:
                self.statusBar().showMessage(f"Recipe {recipe_id} not found.", 4000)
                return
            # The recipe exists, but the sidebar's search or project filter
            # hides it. Clear both so the requested recipe can be selected.
            restore_search = self.recipe_search.text()
            restore_project = self.project_filter.currentData()
            self._apply_sidebar_filters("", "all")
            item = self._find_recipe_item(recipe_id)
            if item is None:
                self._apply_sidebar_filters(restore_search, restore_project)
                self.statusBar().showMessage(f"Recipe {recipe_id} not found.", 4000)
                return
        self.recipe_list.setCurrentItem(item)
        if restore_search is not None and self.current_recipe_id != recipe_id:
            # The unsaved-changes prompt cancelled the switch. Put the
            # sidebar filters back as they were.
            self._apply_sidebar_filters(restore_search, restore_project)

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
            self.current_recipe_id = None
            self.editor.clear(self.settings.default_amount_unit())
            self.inventory_panel.adopt_batch_weight(1000.0, "g")
            self.inventory_panel.set_recipe_context("")
            self.firing_history_panel.set_recipe(None)
            self.variants_screen.set_recipe(None)
            self._refresh_library_views()
            self._refresh_notes()
            self.statusBar().showMessage(f"Recipe {recipe_id} no longer exists.", 4000)
            self._on_recipe_changed()
            return
        self.current_recipe_id = recipe.id
        self.editor.load_recipe(recipe)
        # Start the inventory cross-reference from the batch size this recipe
        # is actually mixed at, rather than whatever the tab last showed.
        self.inventory_panel.adopt_batch_weight(recipe.batch_weight, recipe.batch_weight_unit)
        self.firing_history_panel.set_recipe(self.current_recipe_id)
        self.variants_screen.set_recipe(self.current_recipe_id)
        # Name the recipe in batch-deduction notes, not "this recipe".
        self.inventory_panel.set_recipe_context(recipe.name)
        if self.settings.remember_last_recipe():
            self.settings.set_last_recipe_id(recipe.id)
        self._on_recipe_changed()

    def _on_new_recipe(self) -> None:
        if not self._confirm_editor_not_lost():
            return
        self.current_recipe_id = None
        self.editor.clear(self.settings.default_amount_unit())
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        self.inventory_panel.set_recipe_context("")
        # Set current to nothing rather than clearSelection(): Qt distinguishes
        # "selected" from "current", and clearSelection() alone leaves the
        # previous item as "current" -- meaning a click back onto that same
        # recipe right after "New" wouldn't re-fire currentItemChanged (it only
        # fires when current *changes*) and the editor would stay stuck on the
        # blank new-recipe state. Signals are blocked because the rest of this
        # handler already does what a load would do.
        self._select_recipe_silently(None)
        self.firing_history_panel.set_recipe(None)
        self.variants_screen.set_recipe(None)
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
        self.editor.clear(self.settings.default_amount_unit())
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        self.inventory_panel.set_recipe_context("")
        self.firing_history_panel.set_recipe(None)
        self.variants_screen.set_recipe(None)
        self._refresh_library_views()
        self._refresh_notes()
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
        previous_dry = None
        if not is_new:
            stored = get_recipe(self.conn, self.current_recipe_id)
            if stored is not None:
                previous_dry = stored.dry_material_sg
        try:
            dry_sg = self.editor.dry_material_sg_value()
            self.current_recipe_id = save_recipe(self.conn, recipe, db_items)
            if dry_sg != previous_dry:
                set_recipe_dry_material_sg(self.conn, self.current_recipe_id, dry_sg)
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

        if hasattr(self.editor, "sync_saved_tags"):
            self.editor.sync_saved_tags(normalize_tags(recipe.tags))
        self.editor.mark_clean()
        if is_new and hasattr(self.editor, "set_draft_recipe"):
            self.editor.set_draft_recipe(self.current_recipe_id)
        self.inventory_panel.set_recipe_context(recipe.name)
        self._refresh_library_views(select_id=self.current_recipe_id)
        if is_new:
            # The variants picker has just been rebuilt, so it can show the
            # newly saved recipe now.
            self.variants_screen.set_recipe(self.current_recipe_id)
        else:
            # The saved revision changed, so the firing panel's "what changed
            # since this firing" lines have to be recomputed.
            self.firing_history_panel.refresh()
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
        self.editor.clear(self.settings.default_amount_unit())
        self.inventory_panel.adopt_batch_weight(1000.0, "g")
        self.inventory_panel.set_recipe_context("")
        self._select_recipe_silently(None)
        self.firing_history_panel.set_recipe(None)
        self.variants_screen.set_recipe(None)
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

    def _update_chart_views(self) -> None:
        """Show the open recipe's chart positions in the dedicated chart tabs."""
        name = self.editor.name_edit.text().strip() or "Untitled recipe"
        self.stull_chart_screen.set_recipe(self.chem_panel.current_stull, name)
        self.durability_triangle_screen.set_recipe(
            self.chem_panel.current_triangle, name
        )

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
        """Backup age, missing photos and low stock, beside the status message.

        Shown at startup and after stock changes, in the bar's permanent
        corner: these describe the library rather than one action, so an
        operation message ("Backed up to ...") must not erase them. The label
        is capped at NOTES_MAX_WIDTH, and the full text is its tooltip.
        """
        notes = []
        stale = stale_backup_note(
            self.db_path, max_age_days=self.settings.backup_stale_days()
        )
        if stale:
            notes.append(stale)
        missing = missing_photos(self.conn)
        if missing:
            notes.append(
                f"{len(missing)} photo file(s) referenced but missing -- "
                "restore a backup or re-attach them."
            )
        low = list_low_stock(self.conn)
        if low:
            notes.append(f"{len(low)} material(s) at or below their reorder threshold.")
        self._fit_notes_width()
        self.notes_label.setText(" · ".join(notes))
        self.notes_label.setToolTip("\n".join(notes))
        self.notes_label.setVisible(bool(notes))

    def _fit_notes_width(self) -> None:
        """Cap the notes to the room the window has, after the message's share."""
        bar_width = self.statusBar().width() or self.width()
        # 40 px covers the bar's own margins, so the message's share is real.
        room = bar_width - MESSAGE_MIN_ROOM - 40
        self.notes_label.setMaximumWidth(max(0, min(NOTES_MAX_WIDTH, room)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "notes_label"):
            self._fit_notes_width()

    def _on_export_recipe_card(self) -> None:
        """Write a shareable PNG card with the recipe and its hero photo."""
        recipe = self._loaded_recipe_for_export()
        if recipe is None:
            return
        suggested = self._suggested_export_path(recipe, " card.png")
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export recipe card", str(suggested), "PNG image (*.png)"
        )
        if not chosen:
            return
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        photo = resolve_photo_path(self.conn, recipe.hero_photo) if recipe.hero_photo else None
        layer = next(iter(layered_details(self.conn, recipe.id).values()), None)
        try:
            pixmap = render_recipe_card(
                recipe,
                rows,
                photo_path=str(photo) if photo is not None and photo.is_file() else None,
                layer=layer,
            )
            written = save_recipe_card(pixmap, chosen)
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't export the recipe card", exc)
            return
        self.statusBar().showMessage(f"Exported card to {written.name}", 6000)

    def _on_export_recipe_text(self) -> None:
        """Write plain text that other glaze software can accept."""
        recipe = self._loaded_recipe_for_export()
        if recipe is None:
            return
        suggested = self._suggested_export_path(recipe, ".txt")
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export recipe as text", str(suggested), "Text file (*.txt)"
        )
        if not chosen:
            return
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        try:
            Path(chosen).write_text(recipe_as_text(recipe, rows), encoding="utf-8")
        except OSError as exc:
            report_write_failure(self, "Couldn't export the recipe", exc)
            return
        self.statusBar().showMessage(f"Exported text to {Path(chosen).name}", 6000)

    def _on_export_for_glazy(self) -> None:
        """Write text for Glazy's recipe import box (File -> Export for Glazy)."""
        recipe = self._loaded_recipe_for_export()
        if recipe is None:
            return
        suggested = self._suggested_export_path(recipe, " glazy.txt")
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export for Glazy", str(suggested), "Text file (*.txt)"
        )
        if not chosen:
            return
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        try:
            Path(chosen).write_text(glazy_text(recipe, rows), encoding="utf-8")
        except OSError as exc:
            report_write_failure(self, "Couldn't export the recipe", exc)
            return
        self.statusBar().showMessage(
            f"Exported Glazy text to {Path(chosen).name}", 6000
        )

    def _suggested_export_path(self, recipe, suffix: str) -> Path:
        """A safe, dated file name for an export, in the database's folder."""
        stem = "".join(
            ch if ch.isalnum() or ch in " -_" else "_" for ch in recipe.name
        ).strip() or "recipe"
        return self.db_path.parent / f"{stem} {date.today().isoformat()}{suffix}"

    def _loaded_recipe_for_export(self):
        """The open saved recipe, or a message and None."""
        if self.current_recipe_id is None:
            QMessageBox.information(self, "Nothing to export", "No saved recipe is currently selected.")
            return None
        recipe = get_recipe(self.conn, self.current_recipe_id)
        if recipe is None:
            QMessageBox.information(self, "Nothing to export", "That recipe no longer exists.")
            return None
        return recipe

    def _choose_bucket(
        self, recipe, question: str = "Print for which one?"
    ) -> tuple[Optional[Bucket], bool]:
        """Which bucket a label, sheet or bench session describes: (bucket, may_continue).

        No record means None and the caller uses no bucket. One record is used
        without asking. Several records are a real choice -- "the newest" is a
        guess when two buckets of one glaze are in the studio -- so the user
        picks, and cancelling stops the action.
        """
        buckets = list_buckets_for_recipe(self.conn, recipe.id)
        if not buckets:
            return None, True
        if len(buckets) == 1:
            return buckets[0], True
        labels = [
            bucket_choice_label(bucket, dry_material_sg=recipe.dry_material_sg)
            for bucket in buckets
        ]
        prompt = f"{recipe.name} is in {len(buckets)} buckets. {question}"
        dry_sg_note = bucket_choice_dry_sg_note(recipe.dry_material_sg)
        if dry_sg_note is not None:
            prompt = f"{prompt}\n{dry_sg_note}"
        choice, ok = QInputDialog.getItem(
            self,
            "Which bucket?",
            prompt,
            labels,
            0,
            False,
        )
        if not ok or not choice:
            return None, False
        return buckets[labels.index(choice)], True

    def _on_export_recipe(self) -> None:
        """Write a printable bench sheet (HTML) or a CSV of the loaded recipe."""
        if self.current_recipe_id is None:
            QMessageBox.information(self, "Nothing to export", "No saved recipe is currently selected.")
            return
        recipe = self._loaded_recipe_for_export()
        if recipe is None:
            return
        suggested = self._suggested_export_path(recipe, " bench sheet.html")
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export recipe sheet",
            str(suggested),
            "Recipe sheet (*.html);;PDF (*.pdf);;Spreadsheet (*.csv)",
        )
        if not chosen:
            return
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        lower = str(chosen).lower()
        filter_text = (selected_filter or "").lower()
        wants_csv = lower.endswith(".csv") or "csv" in filter_text
        wants_pdf = lower.endswith(".pdf") or "pdf" in filter_text
        try:
            if wants_csv:
                text = recipe_csv(rows)
                Path(chosen).write_text(text, encoding="utf-8")
            else:
                bucket, ok = self._choose_bucket(recipe)
                if not ok:
                    return
                page = self._bench_sheet_page(recipe, bucket)
                if wants_pdf:
                    write_pdf(
                        page,
                        chosen,
                        footer=recipe.name,
                        title=recipe.name,
                    )
                    show_preview(self, chosen, "Bench sheet preview")
                else:
                    Path(chosen).write_text(page, encoding="utf-8")
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't export the recipe", exc)
            return
        self.statusBar().showMessage(f"Exported to {Path(chosen).name}", 6000)

    def _bench_sheet_page(self, recipe, bucket=None) -> str:
        """The bench sheet for one recipe, with its chemistry and tile photo.

        `bucket` is the record the sheet should describe; None means the newest
        one, which is what the recipe book uses -- one page per recipe cannot
        stop to ask per page.
        """
        if bucket is None:
            bucket = latest_bucket(self.conn, recipe.id)
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        materials = self.cache.as_dict()
        rows = bench_sheet_rows(recipe, materials, batch_grams)
        firing_tests = list_firing_tests(self.conn, recipe.id)
        items = [
            (materials[item.material_id], item.amount)
            for item in recipe.items
            if item.material_id in materials
        ]
        chemistry = summary_line(summarize_chemistry(items, recipe.target_cone))
        photo = None
        for test in firing_tests:
            for relative in test.photo_paths or []:
                candidate = resolve_photo_path(self.conn, relative)
                if candidate is not None and Path(candidate).is_file():
                    photo = candidate
                    break
            if photo is not None:
                break
        return bench_sheet_html(
            recipe,
            rows,
            firing_tests,
            {body.id: body.name for body in list_clay_bodies(self.conn)},
            layered_details(self.conn, recipe.id, firing_tests),
            chemistry,
            str(photo) if photo is not None else None,
            bucket,
            flag_materials(row.material_name for row in rows),
        )

    def _on_export_recipe_book(self) -> None:
        """Write every saved recipe as one PDF, a page for each."""
        recipes = list_recipes(self.conn)
        if not recipes:
            QMessageBox.information(
                self, "No recipes", "There are no saved recipes to put in a book yet."
            )
            return
        chosen, _selected = QFileDialog.getSaveFileName(
            self,
            "Export recipe book",
            str(self.db_path.parent / f"recipe book {date.today().isoformat()}.pdf"),
            "PDF (*.pdf)",
        )
        if not chosen:
            return
        try:
            cover = recipe_book_cover_html("Recipe book", len(recipes))
            pages = [self._bench_sheet_page(recipe) for recipe in recipes]
            contents, recipes_marks = self._book_contents(recipes, pages)
            bookmarks = [("Cover", 1), ("Contents", 2), *recipes_marks]
            warnings: list[str] = []
            write_pdf_pages(
                [cover, contents, *pages],
                chosen,
                footers=["", "Recipe book", *["Recipe book"] * len(pages)],
                title="Recipe book",
                bookmarks=bookmarks,
                warnings=warnings,
            )
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't write the recipe book", exc)
            return
        show_preview(self, chosen, "Recipe book preview")
        if warnings:
            message = f"Saved {Path(chosen).name} without bookmarks: {warnings[0]}"
        else:
            message = f"Exported a book of {len(pages)} recipes to {Path(chosen).name}"
        self.statusBar().showMessage(message, 6000)

    def _book_contents(self, recipes, pages) -> tuple[str, list[tuple[str, int]]]:
        """The contents HTML, and the (name, page) pairs printed on it.

        The same pairs become the book's bookmarks, so the outline panel and
        the printed contents cannot disagree.

        The sheet pages are fixed, but the contents can itself run to more
        than one page, so build it, measure it, and build it again if the
        count changed. Three tries are plenty: each try can only add pages.
        """
        sheet_pages = document_page_counts(pages, footers=["Recipe book"] * len(pages))
        contents_pages = 1
        for _attempt in range(3):
            number = 2 + contents_pages  # the cover is page 1
            entries = []
            for recipe, count in zip(recipes, sheet_pages):
                entries.append((recipe.name, number))
                number += count
            contents = recipe_book_contents_html(entries)
            measured = document_page_counts([contents], footers=["Recipe book"])[0]
            if measured == contents_pages:
                return contents, entries
            contents_pages = measured
        return contents, entries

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
        self._reload_open_recipe()
        self._on_recipe_changed()
        self._refresh_library_views()
        self._select_recipe_silently(self.current_recipe_id)
        self.firing_history_panel.refresh()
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
            self.inventory_screen.inventoryChanged.connect(self._refresh_notes)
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
        # just added to). Keep the open recipe selected across the rebuild
        # so saving a blend doesn't move the user.
        self._refresh_library_views(select_id=self.current_recipe_id)

    # -- triaxial blends -----------------------------------------------------------------

    def _on_open_triaxial(self) -> None:
        dialog = TriaxialDialog(self.conn, self.cache, self)
        dialog.blendsSaved.connect(self._on_triaxial_saved)
        dialog.exec()

    def _on_triaxial_saved(self) -> None:
        # Same reasoning as _on_line_blend_saved: new recipes were added
        # directly to the database, so every widget with its own
        # snapshot of the recipe list needs telling. Keep the open recipe
        # selected across the rebuild so saving a blend doesn't move the user.
        self._refresh_library_views(select_id=self.current_recipe_id)
        self.statusBar().showMessage("Triaxial blend recipes saved.", 3000)

    # -- bench mode, substitution and the materials tools -------------------------

    def _draft_path(self) -> Path:
        """Where the editor's crash-safety draft lives (beside the database)."""
        return self.db_path.parent / "drafts" / "recipe_draft.json"

    def _offer_draft_recovery(self) -> bool:
        """Offer edits a previous session did not get to save.

        Asked only when a draft exists; the alternative (silently discarding
        it, or restoring it without asking) would either lose work or replace
        the recipe the user expected to see. Returns True when the edits were
        restored, so startup knows not to load a different recipe over them.
        """
        path = self._draft_path()
        payload = read_draft(path)
        if payload is None:
            return False
        state = payload.get("state") or {}
        name = str(state.get("name") or "").strip() or "an untitled recipe"
        saved_at = str(payload.get("saved_at") or "").replace("T", " ")

        box = QMessageBox(self)
        box.setWindowTitle("Recover unsaved edits")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f'Edits to "{name}" were not saved when the app last closed.')
        box.setInformativeText(f"Draft from {saved_at}. Recover it?")
        recover = box.addButton("Recover", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(recover)
        box.exec()
        clicked = box.clickedButton()
        if clicked is discard:
            clear_draft(path)
            return False
        if clicked is not recover:
            # Closing the box without choosing keeps the draft for next time
            # and does not put its edits over the current session.
            return False

        recipe_id = payload.get("recipe_id")
        if recipe_id is not None and get_recipe(self.conn, recipe_id) is not None:
            self.open_recipe_by_id(recipe_id)
        else:
            self.current_recipe_id = None
            self.editor.clear(self.settings.default_amount_unit())
            self._select_recipe_silently(None)
            self.firing_history_panel.set_recipe(None)
            self.variants_screen.set_recipe(None)
            self.inventory_panel.set_recipe_context("")
        self.editor.restore_state(state)
        clear_draft(path)
        self._on_recipe_changed()
        self.statusBar().showMessage("Recovered unsaved edits from the last session.", 8000)
        return True

    def _on_open_bench_mode(self) -> None:
        rows = self.editor.row_states()
        if not rows:
            QMessageBox.information(
                self, "Nothing to weigh out", "This recipe has no material rows yet."
            )
            return
        target_sg = None
        dry_material_sg = None
        bucket_label = None
        if self.current_recipe_id is not None:
            recipe = get_recipe(self.conn, self.current_recipe_id)
            if recipe is not None:
                dry_material_sg = recipe.dry_material_sg
                bucket = None
                buckets = list_buckets_for_recipe(self.conn, recipe.id)
                if len(buckets) == 1:
                    bucket = buckets[0]
                elif any(
                    b.target_sg is not None or b.specific_gravity is not None
                    for b in buckets
                ):
                    bucket, ok = self._choose_bucket(recipe, "Use for which bucket?")
                    if not ok:
                        return
                target_sg, sg_source = bucket_estimate_sg(bucket)
                if bucket is not None and sg_source != BUCKET_SG_DEFAULT_SOURCE:
                    bucket_label = (
                        f"{bucket_sheet_label(bucket)} \u00b7 {sg_source} {target_sg:g}"
                    )
        BenchModeDialog(
            self.editor.name_edit.text().strip() or "Untitled recipe",
            self.editor.target_cone_edit.text().strip(),
            rows,
            self.editor.amount_unit,
            self.editor.target_batch_weight_grams(),
            target_sg=target_sg,
            dry_material_sg=dry_material_sg,
            bucket_label=bucket_label,
            parent=self,
        ).exec()

    def _on_open_substitution(self) -> None:
        rows = self.editor.row_states()
        if not rows:
            QMessageBox.information(
                self, "Nothing to substitute", "This recipe has no material rows yet."
            )
            return
        try:
            dialog = SubstituteMaterialDialog(
                self.conn,
                self.cache.as_dict(),
                rows,
                amount_unit=self.editor.amount_unit,
                parent=self,
            )
        except (ValueError, KeyError) as exc:
            report_write_failure(self, "Couldn't open the substitution preview", exc)
            return
        if not dialog.exec() or not dialog.applied_rows:
            return
        materials = self.cache.as_dict()
        replacement_rows = [
            (materials[state.material_id], state.amount, state.is_addition)
            for state in dialog.applied_rows
            if state.material_id is not None and state.material_id in materials
        ]
        self.editor.replace_rows(replacement_rows, self.editor.amount_unit)
        self._on_recipe_changed()
        self.statusBar().showMessage(
            "Substitution is in the editor -- review it, then Save to keep it.", 8000
        )

    def _on_add_seed_materials(self) -> None:
        """Top up the library with the starter materials it is missing.

        The starter list grows as the app gains materials, and a database made
        earlier never picks the new rows up. This adds only names the library
        does not have, so a material that is already there -- including one
        whose analysis was edited -- is left exactly as it is, and a backup
        copy is written before anything changes.
        """
        missing = missing_seed_materials(self.conn)
        if not missing:
            QMessageBox.information(
                self,
                "Starter materials",
                "Your library already has every starter material.",
            )
            return

        count = len(missing)
        noun = "material" if count == 1 else "materials"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Add missing starter materials")
        box.setText(f"Your library does not have {count} starter {noun}.")
        box.setInformativeText(
            "A backup copy of the library is made first. Nothing already in "
            "the library is changed, including an analysis you edited."
        )
        box.setDetailedText("\n".join(entry["name"] for entry in missing))
        add_button = box.addButton(f"Add {count}", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not add_button:
            return

        try:
            added, backup = add_missing_seed_materials(self.conn, self.db_path)
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't add starter materials", exc)
            return
        self._on_materials_changed()
        QMessageBox.information(
            self,
            "Starter materials",
            f"Added {added}.\n\nThe library now has every starter material.\n\n"
            f"A backup copy is in:\n{backup}",
        )

    def _on_add_seed_aliases(self) -> None:
        """Give the materials already in the library the starter names they lack.

        A library made before a starter gained a name keeps the old alias
        list, so a name such as "Silica 400 mesh" misses the row. This adds
        only names, and a backup copy comes first; an analysis is read and
        written back unchanged.
        """
        plan = missing_seed_aliases(self.conn)
        if not plan:
            QMessageBox.information(
                self,
                "Starter aliases",
                "Every material already answers to its starter names.",
            )
            return

        count = sum(len(extra) for _material, extra in plan)
        noun = "name" if count == 1 else "names"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Add starter aliases")
        box.setText(f"Your materials can answer to {count} more starter {noun}.")
        box.setInformativeText(
            "Only the alias lists change, so an analysis you edited stays as it "
            "is. A backup copy of the library is made first."
        )
        box.setDetailedText(
            "\n".join(f"{m.name}: {', '.join(extra)}" for m, extra in plan)
        )
        add_button = box.addButton(f"Add {count}", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not add_button:
            return

        try:
            rows, added, backup = add_missing_seed_aliases(self.conn, self.db_path)
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't add starter aliases", exc)
            return
        self._on_materials_changed()
        QMessageBox.information(
            self,
            "Starter aliases",
            f"Added {added} names to {rows} materials.\n\n"
            f"A backup copy is in:\n{backup}",
        )

    def _on_import_materials(self) -> None:
        self._run_material_import("Import materials")

    def _on_import_bundled_materials(self) -> None:
        """Open the bundled Ceramic_materials.xlsx in the normal import dialog.

        Optional: nothing happens until this menu action is used, and the
        dialog still shows the preview and mapping before Import writes.
        """
        path = bundled_materials_path()
        if not path.is_file():
            QMessageBox.information(
                self,
                "Bundled material list",
                "This copy of the app does not include Ceramic_materials.xlsx.",
            )
            return
        self._run_material_import("Import bundled materials", path, fill_stock=True)

    def _run_material_import(
        self,
        label: str,
        path: Optional[Path] = None,
        fill_stock: bool = False,
    ) -> None:
        # Each Import press records its own undo point in the dialog, so a
        # later import can be undone without the earlier ones.
        dialog = self._run_material_import_dialog(path, fill_stock, undo_label=label)
        if dialog.result_summary:
            self.statusBar().showMessage(dialog.result_summary, 8000)
        if dialog.imported_any:
            self._on_materials_changed()

    def _run_material_import_dialog(
        self,
        path: Optional[Path] = None,
        fill_stock: bool = False,
        undo_label: str = "Import materials",
    ):
        dialog = MaterialImportDialog(
            self.cache, self, fill_stock=fill_stock, undo_label=undo_label
        )
        if path is not None:
            dialog.load_file(path)
        dialog.exec()
        return dialog

    def _on_import_phone_recipes(self, path: Optional[Path] = None) -> None:
        """Bring in the recipes made on the phone, as one undoable change.

        The journal point is taken before the dialog opens, so a wrong copy or
        a wrong update can be put back in one step from Edit -> Undo bulk
        change. A dialog that writes nothing discards its point instead of
        offering an undo that would change nothing.
        """
        if not self._confirm_editor_not_lost():
            return
        # Several files can come in from one window, each with a history line
        # of its own; note the newest line now so every new one gets the same
        # point, and one undo takes them all back together.
        before = phone_import.newest_run_id(self.conn)
        point_id, dialog = run_bulk_operation(
            self.conn, "Phone import", lambda: self._run_phone_import_dialog(path)
        )
        if not dialog.changed:
            discard_undo_point(self.conn, point_id)
            return
        # Tie the history lines to this point, so an undo can say they were undone.
        phone_import.link_runs_since(self.conn, point_id, before)
        # The import may have written the recipe the editor is holding.
        self._reload_open_recipe()

    def _run_phone_import_dialog(self, path: Optional[Path] = None) -> PhoneImportDialog:
        dialog = PhoneImportDialog(self.conn, self)
        dialog.imported.connect(self._on_phone_recipes_imported)
        if path is not None:
            # Came from the copies window: that file is the one to look at.
            dialog.load_file(Path(path))
        else:
            # The file the phone just sent is usually the newest one in
            # Downloads; loading it saves the trip to the picker. Choosing by
            # hand stays. The look waits for the window to be on screen: the
            # scan walks a few folders deep, and a very large Downloads folder
            # held the window back for seconds.
            dialog.load_newest_when_shown()
        dialog.exec()
        return dialog

    def _on_show_phone_copies(self) -> None:
        """Show the kept copies: clear the old ones, or bring one back in."""
        dialog = PhoneCopiesDialog(self.conn, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.chosen is None:
            return
        # The copies window has closed, so the import window is not hidden
        # behind it. It takes the same undo point and history as any import.
        self._on_import_phone_recipes(dialog.chosen)

    def _on_phone_recipes_imported(self, summary: str) -> None:
        self.statusBar().showMessage(summary, 8000)
        # An import can change the open recipe, and the window's own Undo can
        # remove it, so re-read it rather than showing a stale copy.
        self._reload_open_recipe()
        self._on_materials_changed()
        self.firing_history_panel.set_recipe(self.current_recipe_id)

    def _on_merge_materials(self) -> None:
        self._merge_materials()

    def _merge_materials(self, preselect: tuple[str, str] | None = None) -> None:
        """Open the merge window, on a pair of rows if one was chosen for it."""
        if not self._confirm_editor_not_lost():
            return
        point_id, dialog = run_bulk_operation(
            self.conn,
            "Merge materials",
            lambda: self._run_merge_materials_dialog(preselect),
        )
        if not dialog.merged:
            discard_undo_point(self.conn, point_id)
            return
        # The open recipe may have referenced the material that was removed.
        self._reload_open_recipe()
        self._on_materials_changed()  # refreshes the cache and the library views
        self.statusBar().showMessage("Materials merged.", 6000)

    def _run_merge_materials_dialog(self, preselect: tuple[str, str] | None = None):
        dialog = MaterialMergeDialog(self.cache, self, preselect)
        dialog.exec()
        return dialog

    def _reload_open_recipe(self) -> None:
        """Re-read the open recipe after something rewrote the library.

        A merge, an undo or a revision restore can change or remove rows the
        editor is holding, so patching those rows in place would show a recipe
        that never existed. Reading it back is the only honest way.
        """
        if self.current_recipe_id is None:
            return
        recipe = get_recipe(self.conn, self.current_recipe_id)
        if recipe is None:
            self.current_recipe_id = None
            self.editor.clear(self.settings.default_amount_unit())
            self._select_recipe_silently(None)
            self.firing_history_panel.set_recipe(None)
            self.variants_screen.set_recipe(None)
            self.inventory_panel.adopt_batch_weight(1000.0, "g")
            self.inventory_panel.set_recipe_context("")
            self._on_recipe_changed()
            return
        self.editor.load_recipe(recipe)
        self.inventory_panel.adopt_batch_weight(
            recipe.batch_weight, recipe.batch_weight_unit
        )
        self.inventory_panel.set_recipe_context(recipe.name)

    def _on_materials_changed(self) -> None:
        """A material was added, edited or merged: everything that reads it."""
        self.cache.refresh()
        self._on_recipe_changed()
        self._refresh_library_views(self.current_recipe_id)

    def _on_open_tag_manager(self) -> None:
        # Modal, so one rebuild after it closes is enough; the dialog refreshes
        # its own tag table after each write.
        TagManagerDialog(self.conn, self).exec()
        if self.current_recipe_id is not None:
            recipe = get_recipe(self.conn, self.current_recipe_id)
            if recipe is not None and not self.editor.is_modified():
                # Tag edits can change the open recipe's tag field; reload a
                # clean editor so a later save does not overwrite them.
                self._reload_open_recipe()
                self._on_recipe_changed()
            elif recipe is not None:
                # Keep unsaved edits, but take the tags the Tag Manager just
                # wrote so a later save cannot put the old tags back. When the
                # saved tags did not change, keep the editor's unsaved ones.
                saved_tags = self.editor.saved_tags()
                if saved_tags is None or recipe.tags.strip() != saved_tags:
                    self.editor.sync_saved_tags(recipe.tags)
                self._on_recipe_changed()
        self._refresh_library_views(self.current_recipe_id)

    def _on_global_search(self) -> None:
        dialog = GlobalSearchDialog(self.conn, self)
        dialog.recipeOpenRequested.connect(self.open_recipe_by_id)
        dialog.firingSelected.connect(
            lambda _firing_id, recipe_id: self.open_recipe_by_id(recipe_id)
        )
        dialog.testRecordSelected.connect(self._on_search_test_record)
        dialog.materialSelected.connect(self._on_search_material)
        dialog.exec()

    def _on_search_material(self, material_id: int) -> None:
        self.side_tabs.setCurrentWidget(self.materials_browser)
        material = self.cache.as_dict().get(material_id)
        self.statusBar().showMessage(
            f"Material: {material.name}" if material else "Material selected", 6000
        )

    def _on_search_test_record(self, record_id: int, recipe_id: int) -> None:
        """Open the owning recipe, then the Physical Tests dialog on the record."""
        self.open_recipe_by_id(recipe_id)
        if self.current_recipe_id != recipe_id:
            # The unsaved-changes guard kept the previous recipe open.
            return
        self._open_physical_tests(recipe_id, record_id)

    def _on_cone_converter(self) -> None:
        ConeConverterDialog(self.editor.target_cone_edit.text(), self).exec()

    # -- the follow-up tools ------------------------------------------------------

    def _on_preferences(self) -> None:
        dialog = PreferencesDialog(self.settings, self)
        dialog.saved.connect(self._apply_preferences)
        dialog.exec()

    def _apply_preferences(self) -> None:
        self.editor.set_draft_interval_ms(self.settings.draft_autosave_ms())
        self._refresh_notes()
        self.statusBar().showMessage("Preferences saved.", 4000)

    def _on_side_tab_changed(self, index: int) -> None:
        self.settings.set_last_tab(index)

    def _on_verify_backups(self) -> None:
        dialog = BackupVerifyDialog(self.conn, self.db_path, self)
        dialog.before_restore = self._confirm_editor_not_lost
        dialog.restored.connect(self._on_backup_restored)
        dialog.exec()

    def _on_backup_restored(self, safety_path: str) -> None:
        # A message of its own here would erase the notes the restore just
        # recomputed, so the wording rides on the helper's line instead.
        self._show_restored_database(
            Path(safety_path), headline="Restored from a verified backup"
        )

    def _on_new_kiln_load(self) -> None:
        dialog = FiringLoadDialog(self.conn, parent=self)
        if not dialog.exec() or dialog.saved_firing is None:
            return
        self.kiln_log_screen.refresh()
        self.firing_history_panel.refresh()
        self.statusBar().showMessage(
            f'Kiln load for {dialog.saved_firing.date_fired or "no date"} saved.', 6000
        )

    def _on_chemistry_filter(self) -> None:
        dialog = ChemistryFilterDialog(self.conn, self)
        dialog.open_recipe_requested.connect(self.open_recipe_by_id)
        dialog.exec()

    def _on_fit_history(self) -> None:
        if self.current_recipe_id is None:
            QMessageBox.information(
                self,
                "No recipe selected",
                "Open a recipe to compare its predicted fit with what its firings recorded.",
            )
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Prediction vs outcome")
        dialog.resize(780, 520)
        layout = QVBoxLayout(dialog)
        panel = FitRecordPanel(dialog)
        panel.set_context(self.conn, self.current_recipe_id)
        layout.addWidget(panel)
        close_button = QPushButton("Close", dialog)
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.exec()

    def _on_defect_guide(self) -> None:
        dialog = DefectGuideDialog(parent=self)
        dialog.scheduleRequested.connect(self._focus_firing_history)
        dialog.firingDialogRequested.connect(self._open_new_firing_from_guide)
        dialog.chemistryRequested.connect(
            lambda: self.side_tabs.setCurrentWidget(self.chem_scroll)
        )
        dialog.exec()

    def _focus_firing_history(self) -> None:
        self.side_tabs.setCurrentWidget(self.firing_history_scroll)

    def _open_new_firing_from_guide(self) -> None:
        if self.current_recipe_id is None:
            self.statusBar().showMessage(
                "Open a recipe first, then add the firing test.", 6000
            )
            return
        self._focus_firing_history()
        self.firing_history_panel.open_new_firing_test()

    def _on_undo_bulk_change(self) -> None:
        if not self._confirm_editor_not_lost():
            return
        dialog = UndoJournalDialog(self.conn, self)
        # `undone` carries the label; `points_changed` is a bare refresh signal
        # that also fires when nothing was restored, so listening to it both
        # dropped the label and would reload the editor for a no-op.
        dialog.undone.connect(self._on_bulk_undone)
        dialog.exec()

    def _on_bulk_undone(self, label: str = "") -> None:
        # The journal can put rows back that the editor is holding stale
        # copies of, so re-read the open recipe rather than patching rows.
        self._reload_open_recipe()
        self._on_materials_changed()  # an undo can restore stock and materials
        self.chem_panel.refresh_clay_bodies()
        self.chem_panel.refresh_limits()
        self.firing_history_panel.set_recipe(self.current_recipe_id)
        if self.inventory_screen is not None:
            self.inventory_screen.reload()
        self._refresh_notes()
        if label:
            self.statusBar().showMessage(f"Rolled back: {label}", 8000)

    def _on_check_library(self) -> None:
        """Show the six health checks in one list. Nothing is changed."""
        dialog = LibraryCheckDialog(
            self.conn,
            self.db_path,
            self,
            backup_stale_days=self.settings.backup_stale_days(),
        )
        dialog.exec()
        if dialog.requested is not None:
            self._open_library_fix(*dialog.requested)
        self._update_library_state()

    def _update_library_state(self) -> None:
        """Show the number of problems the six checks find, in the status bar."""
        problems = sum(
            len(check.rows)
            for check in check_library(
                self.conn,
                self.db_path,
                max_age_days=self.settings.backup_stale_days(),
            )
        )
        noun = "problem" if problems == 1 else "problems"
        self.check_label.setText(
            "Library check: all clear" if problems == 0 else f"{problems} library {noun}"
        )
        self.check_label.setToolTip("Tools -> Check my library opens the list.")
        self.check_label.setVisible(True)
        # The status bar can sit under the task bar on a short screen, so the
        # title carries the count too.
        self.setWindowTitle(
            "Ceramic Glaze Analyzer"
            if problems == 0
            else f"Ceramic Glaze Analyzer -- {problems} library {noun}"
        )

    def _open_library_fix(self, key: str, item: str) -> None:
        """Go to the place that can fix one row of the check list.

        The check list itself never writes; this only opens the screen,
        dialog or command that owns the fix, with the item chosen.
        """
        if key == STALE_BACKUP:
            answer = QMessageBox.question(
                self,
                "Back up database",
                "Back up the database now?\n\n"
                "The copy goes in the backups folder beside the library.",
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._on_backup_now()
            return
        if key == STARTER_ALIASES:
            # Shows the plan and writes nothing unless the user confirms.
            self._on_add_seed_aliases()
            return
        if key == UNUSED_PHOTOS:
            self._photo_cleanup(item)
            return
        if key == DUPLICATE_MATERIALS:
            names = tuple(part.strip() for part in item.split(" / "))
            self._merge_materials(names if len(names) == 2 else None)
            return
        material = get_material_by_name(self.conn, item)
        if material is None:
            return
        if key == MATERIALS_AUDIT:
            self.side_tabs.setCurrentWidget(self.materials_audit_screen)
            self.materials_audit_screen.refresh()
            self.materials_audit_screen.select_material(material.id)
        elif key == LOW_STOCK:
            self._on_open_inventory()
            if self.inventory_screen is not None:
                self.inventory_screen.select_material(material.id)

    def _on_photo_cleanup(self) -> None:
        self._photo_cleanup()

    def _photo_cleanup(self, select: str | None = None) -> None:
        """Open Photo cleanup, on one file if a check row named it."""
        dialog = PhotoCleanupDialog(self.conn, self)
        if select:
            dialog.select_file(select)
        dialog.exec()
        self._refresh_notes()

    def _on_archive_imported(self) -> None:
        """Refresh every view an archive import can add rows to."""
        self._on_materials_changed()  # cache, chemistry, and the library views
        self.chem_panel.refresh_clay_bodies()
        self.chem_panel.refresh_limits()
        if self.inventory_screen is not None:
            self.inventory_screen.reload()
        self.firing_history_panel.set_recipe(self.current_recipe_id)
        self._refresh_notes()

    def _on_library_archive(self) -> None:
        dialog = ArchiveDialog(self.conn, self.db_path, self)
        dialog.imported.connect(self._on_archive_imported)
        dialog.exec()

    def _on_open_user_guide(self) -> None:
        """Open the guide with whatever program the system uses for that file."""
        open_user_guide(self)

    def _on_about(self) -> None:
        """Name this copy and say where it keeps its data."""
        QMessageBox.about(self, f"About {APP_NAME}", about_text(self.db_path.parent))

    def _on_hero_photo_changed(self, _recipe_id: int) -> None:
        self._refresh_library_views(self.current_recipe_id)
        self.firing_history_panel.photo_gallery.refresh()
        self.statusBar().showMessage("Recipe photo updated.", 5000)

    def _on_batch_weight_suggested(self, grams: float, unit: str) -> None:
        index = self.editor.batch_weight_unit_combo.findData(unit)
        if index >= 0:
            self.editor.batch_weight_unit_combo.setCurrentIndex(index)
        self.editor.batch_weight_spin.setValue(grams)
        self.statusBar().showMessage(f"Batch weight set to {grams:g} {unit}.", 6000)

    def _on_print_bucket_label(self) -> None:
        if self.current_recipe_id is None:
            QMessageBox.information(
                self, "Nothing to label", "No saved recipe is currently selected."
            )
            return
        recipe = get_recipe(self.conn, self.current_recipe_id)
        if recipe is None:
            return
        # The chosen bucket supplies the specific gravity and the amount left,
        # so the label and the Glaze Buckets tab cannot disagree. Without a
        # record the label prints dashes, as before.
        bucket, ok = self._choose_bucket(recipe)
        if not ok:
            return
        default_date = (
            (bucket.mixed_on if bucket is not None else "")
            or recipe.mixed_on
            or date.today().isoformat()
        )
        mixed_on, ok = QInputDialog.getText(
            self, "Bucket label", "Date mixed (shown on the label):", text=default_date
        )
        if not ok:
            return
        mixed_on = mixed_on.strip()
        try:
            if bucket is not None:
                # The typed date belongs to the bucket, not only the recipe:
                # the tab lists buckets by mix date.
                bucket.mixed_on = mixed_on
                update_bucket(self.conn, bucket)
            set_recipe_mixed_on(self.conn, recipe.id, mixed_on)
        except ValueError as exc:
            QMessageBox.warning(self, "Date not saved", str(exc))
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't remember the mix date", exc)
            return
        self.buckets_screen.refresh()
        batch_grams = convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
        rows = bench_sheet_rows(recipe, self.cache.as_dict(), batch_grams)
        page = bucket_label_html(
            recipe,
            rows,
            mixed_on=mixed_on,
            specific_gravity=bucket.specific_gravity if bucket is not None else None,
            grams_left=bucket.grams_left if bucket is not None else None,
        )
        safe_name = "".join(
            ch if ch.isalnum() or ch in " -_" else "_" for ch in recipe.name
        ).strip() or "recipe"
        chosen, _selected = QFileDialog.getSaveFileName(
            self,
            "Save bucket label",
            str(self.db_path.parent / f"{safe_name} label.pdf"),
            "PDF (*.pdf)",
        )
        if not chosen:
            return
        try:
            write_pdf(page, chosen, page_size_mm=(101.6, 76.2), margin_mm=4)
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't write the label", exc)
            return
        if bucket is None:
            message = (
                f"Label written to {Path(chosen).name}; no Glaze Buckets record, "
                "so SG and amount left are blank."
            )
        else:
            message = f"Label written to {Path(chosen).name}"
        self.statusBar().showMessage(message, 6000)

    def _on_export_shopping_list(self) -> None:
        # Flush any edit still waiting on the debounce so the exported list is
        # the batch the editor and Inventory tab are showing now.
        self._on_recipe_changed()
        entries = shopping_list_items(self.inventory_panel.current_needs())
        if not entries:
            QMessageBox.information(
                self,
                "Nothing to buy",
                "Either inventory covers this batch or no recipe is loaded.",
            )
            return
        if self.editor.amount_unit == PERCENT:
            batch = self.inventory_panel.batch_size_spin.value()
            unit = self.inventory_panel.batch_unit_combo.currentText()
            note = f"For a {batch:g} {unit} batch of this recipe."
        else:
            note = "For this recipe's amounts in grams."
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export shopping list",
            str(self.db_path.parent / "shopping list.html"),
            "Printable page (*.html);;Text (*.txt)",
        )
        if not chosen:
            return
        wants_text = str(chosen).lower().endswith(".txt") or "txt" in (
            selected_filter or ""
        ).lower()
        try:
            if wants_text:
                text = shopping_list_text(entries)
            else:
                text = shopping_list_html(entries, note=note)
            Path(chosen).write_text(text, encoding="utf-8")
        except OSError as exc:
            report_write_failure(self, "Couldn't export the shopping list", exc)
            return
        self.statusBar().showMessage(f"Exported to {Path(chosen).name}", 6000)

    # -- window lifecycle ----------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        """Without this the last unsaved recipe dies with the process."""
        if not self._confirm_editor_not_lost():
            event.ignore()
            return
        if self.editor.is_modified():
            # "Don't save" was chosen: drop the recovery draft so the next
            # start does not offer back the edits that were just discarded.
            self.editor.discard_draft()
        self._auto_backup_on_exit()
        if self.settings.remember_last_recipe():
            self.settings.set_last_recipe_id(self.current_recipe_id)
        save_window(self, self.settings)
        self.settings.sync()
        super().closeEvent(event)

    def _auto_backup_on_exit(self) -> None:
        """Take a safety copy when the newest one is missing or stale.

        The app already reminds the user to back up; doing it on the way out is
        the difference between a reminder and a habit. A failure here must
        never block closing, so it is swallowed -- the reminder still stands.
        """
        if stale_backup_note(self.db_path, max_age_days=self.settings.backup_stale_days()) is None:
            return
        try:
            create_backup(self.conn, self.db_path, keep=self.settings.backup_keep())
        except (OSError, sqlite3.Error):
            pass
