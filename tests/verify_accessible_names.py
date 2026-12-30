"""
Accessible names on the screens that already carry them.

The accessibility pass named the controls on the kiln log, the bench view and
the newer dialogs; nothing checked that afterwards, so a control added later
could arrive unnamed and only a screen-reader user would notice. This walks
each of those widgets and asks Qt for the name it would announce, which is the
same value a screen reader reads -- no display and no reader needed.

Scope: the screens and dialogs the pass covered, plus the main window's
older panels (recipe editor, inventory, chemistry, recipe log) that a later
pass named.

Run: python tests/verify_accessible_names.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTextEdit,
    QWidget,
)

from core.database import init_db
from core.models import Recipe, save_recipe
from core.seed import seed_materials
from ui.backup_verify_dialog import BackupVerifyDialog
from ui.batch_volume_dialog import BatchVolumeDialog
from ui.bench_mode_dialog import BenchModeDialog
from ui.chemistry_filter_dialog import ChemistryFilterDialog
from ui.chemistry_panel import ChemistryPanel
from ui.defect_guide_dialog import DefectGuideDialog
from ui.fit_record_panel import FitRecordPanel
from ui.global_search_dialog import GlobalSearchDialog
from ui.inventory_panel import InventoryPanel
from ui.kiln_log_screen import KilnLogScreen
from ui.main_window import MainWindow
from ui.materials_browser import MaterialsBrowser
from ui.materials_cache import MaterialsCache
from ui.photo_cleanup_dialog import PhotoCleanupDialog
from ui.recipe_editor import RecipeEditor
from ui.recipe_log_screen import RecipeLogScreen
from ui.settings import AppSettings

passed: list[str] = []
failures: list[str] = []

# The widget types a screen reader can land on. Decorative labels are not
# included: a name on a heading is good practice, not something a control
# needs in order to be usable.
INTERACTIVE = (
    QLineEdit,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QPlainTextEdit,
    QTextEdit,
    QTableWidget,
    QListWidget,
)


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def is_spin_internal(widget) -> bool:
    """QSpinBox keeps a QLineEdit of its own; that one has no name by design."""
    return isinstance(widget, QLineEdit) and isinstance(
        widget.parent(), (QSpinBox, QDoubleSpinBox)
    )


def unnamed_inputs(root: QWidget) -> list[str]:
    missing = []
    for widget in root.findChildren(QWidget):
        if not isinstance(widget, INTERACTIVE) or is_spin_internal(widget):
            continue
        if not (widget.accessibleName() or "").strip():
            missing.append(type(widget).__name__)
    return missing


def unnamed_buttons(root: QWidget) -> list[str]:
    return [
        button.text()
        for button in root.findChildren(QPushButton)
        if not (button.accessibleName() or "").strip()
    ]


def check_names(panel_label: str, named: dict[str, tuple[QWidget, str]]) -> None:
    for label, (widget, expected) in named.items():
        check(
            f"{panel_label}: the {label} announces its name",
            widget.accessibleName() == expected,
            widget.accessibleName(),
        )


def check_controls(label: str, widget: QWidget, minimum: int, buttons: bool = False) -> None:
    controls = [
        child
        for child in widget.findChildren(QWidget)
        if isinstance(child, INTERACTIVE) and not is_spin_internal(child)
    ]
    check(
        f"{label} still builds its controls",
        len(controls) >= minimum,
        f"{len(controls)} found, expected at least {minimum}",
    )
    missing = unnamed_inputs(widget)
    check(
        f"{label}: every control announces a name",
        missing == [],
        f"{len(missing)} unnamed: {', '.join(missing[:6])}",
    )
    if buttons:
        unnamed = unnamed_buttons(widget)
        check(
            f"{label}: every button announces a name",
            unnamed == [],
            ", ".join(unnamed),
        )


def row_names(editor: RecipeEditor, table: QTableWidget, row: int) -> tuple[str, ...]:
    field = table.cellWidget(row, editor.COL_MATERIAL)
    return (
        field.line_edit.accessibleName(),
        field.add_button.accessibleName(),
        table.cellWidget(row, editor.COL_AMOUNT).accessibleName(),
        table.cellWidget(row, editor.COL_REMOVE).accessibleName(),
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_accessible_names_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)

    # (label, factory, fewest controls this screen is expected to build)
    screens = [
        ("the kiln log", lambda: KilnLogScreen(conn), 4),
        ("the chemistry filter", lambda: ChemistryFilterDialog(conn), 3),
        ("the backup verifier", lambda: BackupVerifyDialog(conn, db_path), 3),
        ("the photo cleanup dialog", lambda: PhotoCleanupDialog(conn, data_dir_override=workdir), 1),
        ("the defect guide", lambda: DefectGuideDialog(), 2),
        ("the prediction-versus-outcome panel", lambda: FitRecordPanel(), 1),
        ("the global search", lambda: GlobalSearchDialog(conn), 2),
        ("the bench view", lambda: BenchModeDialog("Cone 6 Clear", "cone 6", [], "percent", 1000.0), 1),
        ("the batch-from-volume dialog", lambda: BatchVolumeDialog(), 3),
    ]

    built = []
    try:
        for label, factory, minimum in screens:
            widget = factory()
            built.append(widget)
            check_controls(label, widget, minimum)

        print()
        print("== the recipe sidebar ==")
        window = MainWindow(
            db_path,
            settings=AppSettings(
                QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
            ),
        )
        try:
            check_names("the recipe sidebar", {
                "list": (window.recipe_list, "Recipes"),
                "search box": (window.recipe_search, "Search recipes by name or tag"),
            })
        finally:
            window.close()
            window.deleteLater()

        print()
        print("== the main-window panels ==")
        cache = MaterialsCache(conn)

        editor = RecipeEditor(cache)
        built.append(editor)
        check_controls("the recipe editor", editor, 8, buttons=True)
        check_names("the recipe editor", {
            "recipe name": (editor.name_edit, "Recipe name"),
            "target cone": (editor.target_cone_edit, "Target cone"),
            "tags": (editor.tags_edit, "Tags"),
            "amount unit": (editor.unit_combo, "Amount unit"),
            "batch weight": (editor.batch_weight_spin, "Batch weight"),
            "batch weight unit": (editor.batch_weight_unit_combo, "Batch weight unit"),
            "notes": (editor.notes_edit, "Notes"),
            "glaze materials table": (editor.base_table, "Glaze materials"),
            "colorants table": (editor.addition_table, "Colorants"),
        })
        check(
            "the recipe editor: the first row is named by row number",
            row_names(editor, editor.base_table, 0)
            == ("Material, row 1", "Add new material from row 1", "Amount, row 1", "Remove row 1"),
            str(row_names(editor, editor.base_table, 0)),
        )
        editor.add_row(editor.base_table)
        check(
            "the recipe editor: a new row gets its own row number",
            row_names(editor, editor.base_table, 1)
            == ("Material, row 2", "Add new material from row 2", "Amount, row 2", "Remove row 2"),
            str(row_names(editor, editor.base_table, 1)),
        )
        editor._remove_row(editor.base_table, editor.base_table.cellWidget(0, editor.COL_REMOVE))
        check(
            "the recipe editor: removing a row renumbers the rows below it",
            editor.base_table.rowCount() == 1
            and row_names(editor, editor.base_table, 0)
            == ("Material, row 1", "Add new material from row 1", "Amount, row 1", "Remove row 1"),
            str(row_names(editor, editor.base_table, 0)),
        )

        inventory = InventoryPanel(conn, cache)
        built.append(inventory)
        check_controls("the inventory panel", inventory, 4, buttons=True)
        check_names("the inventory panel", {
            "batch size": (inventory.batch_size_spin, "Batch size"),
            "batch size unit": (inventory.batch_unit_combo, "Batch size unit"),
            "needs table": (inventory.needs_table, "Materials on hand versus needed"),
            "shopping table": (inventory.shopping_table, "Shopping list"),
        })

        chemistry = ChemistryPanel(conn)
        built.append(chemistry)
        check_controls("the chemistry panel", chemistry, 3, buttons=True)
        check_names("the chemistry panel", {
            "clay body picker": (chemistry.clay_body_combo, "Compare to clay body"),
            "limit set picker": (chemistry.limits_combo, "Glaze limit set"),
            "UMF table": (chemistry.umf_table, "UMF oxide table"),
            "warnings box": (chemistry.warnings_text, "Estimate warnings"),
            "Stull chart": (chemistry.stull_chart, "Stull chart"),
            "durability triangle": (chemistry.triangle_chart, "Durability triangle chart"),
            "boron chart": (chemistry.boron_chart, "Boron chart"),
        })

        browser = MaterialsBrowser(cache)
        built.append(browser)
        check_controls("the materials browser", browser, 2, buttons=True)
        check_names("the materials browser", {
            "search box": (browser.search_edit, "Search materials by name or alias"),
            "table": (browser.table, "Materials database"),
            "count label": (browser.count_label, "Count of materials shown"),
        })
        first_name = browser.table.item(0, 0).text()
        edit_button = browser.table.cellWidget(0, 1)
        delete_button = browser.table.cellWidget(0, 2)
        check(
            "the materials browser: row buttons name their material",
            first_name != ""
            and edit_button.accessibleName() == f"Edit {first_name}"
            and delete_button.accessibleName() == f"Delete {first_name}",
            f"{first_name}: {edit_button.accessibleName()} / {delete_button.accessibleName()}",
        )

        save_recipe(conn, Recipe(id=None, name="Accessible Log Glaze", target_cone="cone 6"), [])
        recipe_log = RecipeLogScreen(conn)
        built.append(recipe_log)
        check_controls("the recipe log", recipe_log, 5, buttons=True)
        check_names("the recipe log", {
            "search box": (recipe_log.search_edit, "Search recipes in the recipe log"),
            "cone filter": (recipe_log.cone_combo, "Filter recipe log by cone"),
            "material filter": (recipe_log.material_combo, "Filter recipe log by material"),
            "result tag filter": (recipe_log.tag_combo, "Filter recipe log by result tag"),
            "test type filter": (recipe_log.test_type_combo, "Filter recipe log by test type"),
            "test result filter": (recipe_log.test_result_combo, "Filter recipe log by test result"),
            "table": (recipe_log.table, "Recipe log"),
        })
        open_button = recipe_log.table.cellWidget(0, 6)
        check(
            "the recipe log: each row's Open button names its recipe",
            open_button is not None and open_button.accessibleName() == "Open Accessible Log Glaze",
            "" if open_button is None else open_button.accessibleName(),
        )
    finally:
        for widget in built:
            widget.deleteLater()
        conn.close()

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
