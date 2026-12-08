"""
Variants tab: one recipe's whole derivation family in one table.

A studio develops a glaze by firing a series -- a line blend, a triaxial
grid, then an edited step of one of those -- and after a few rounds the
library holds a dozen near-identical recipes whose differences are exactly
the interesting part. This screen answers "show me every variant descended
from this recipe, with its chemistry and how its last firing went", which is
otherwise a manual hunt through the sidebar for names that look related.

Lineage itself is recorded by the recipe that generated a variant
(`recipes.parent_recipe_id`, set by the line/triaxial blend dialogs and by
"Set parent…" here); core.models.recipe_family() walks the whole tree from
the root. Family members with no parent recorded simply show as steps of the
root they are opened under -- the tree is best-effort, never invented.

The chemistry columns deliberately call the same
`ui.recipe_comparison_logic.compute_snapshot` and
`ui.chemistry_formatting.format_*` helpers the Compare Recipes tab uses, so a
value here can never disagree with the same recipe opened there.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import (
    Recipe,
    get_recipe,
    list_firing_tests,
    list_recipes,
    recipe_children,
    recipe_family,
    set_recipe_parent,
)
from ui.chemistry_formatting import (
    format_coe_summary,
    format_si_al_ratio,
    format_stull_summary,
)
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import compute_snapshot, RecipeChemSnapshot

COL_NAME = 0
COL_RELATION = 1
COL_PARENT = 2
COL_CONE = 3
COL_COE = 4
COL_SI_AL = 5
COL_STULL = 6
COL_FIRINGS = 7
COL_LAST_FIRED = 8
COL_LAST_SURFACE = 9
COL_LAST_DEFECTS = 10
COL_OPEN = 11

PLACEHOLDER = "—"


def descendant_ids(conn: sqlite3.Connection, recipe_id: int) -> set[int]:
    """Every recipe below `recipe_id` in the lineage tree (not including it)."""
    found: set[int] = set()
    queue = [recipe_id]
    while queue:
        current = queue.pop(0)
        for child in recipe_children(conn, current):
            if child.id not in found:
                found.add(child.id)
                queue.append(child.id)
    return found


def valid_parent_choices(conn: sqlite3.Connection, recipe_id: int) -> list[Recipe]:
    """Recipes that may be set as `recipe_id`'s parent.

    Everything except the recipe itself and its own descendants: choosing one
    of those would turn the lineage into a loop, which recipe_family()'s
    cycle guard would then hide most of.
    """
    blocked = descendant_ids(conn, recipe_id) | {recipe_id}
    return [recipe for recipe in list_recipes(conn) if recipe.id not in blocked]


def stull_region_label(snapshot: Optional[RecipeChemSnapshot]) -> str:
    """Just the region part of the shared Stull caption.

    `format_stull_summary` returns coordinates and region in one sentence;
    the table has a separate column for the numbers' company, so the label
    is used alone here (the full caption becomes the cell's tooltip).
    """
    if snapshot is None:
        return PLACEHOLDER
    summary = format_stull_summary(snapshot.stull)
    marker = " — "
    return summary.rsplit(marker, 1)[-1] if marker in summary else summary


class VariantsScreen(QWidget):
    recipeOpenRequested = Signal(int)  # recipe_id

    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache

        self.recipe_combo = QComboBox(self)
        self.recipe_combo.currentIndexChanged.connect(self._rebuild)

        self.set_parent_btn = QPushButton("Set parent…", self)
        self.set_parent_btn.setToolTip(
            "Record which recipe this variant was derived from (blend dialogs do this "
            "automatically; use this for a hand-made variant)"
        )
        self.set_parent_btn.clicked.connect(self._on_set_parent_clicked)

        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Recipe:", self))
        picker_row.addWidget(self.recipe_combo, stretch=1)
        picker_row.addWidget(self.set_parent_btn)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 12, self)
        self.table.setHorizontalHeaderLabels(
            [
                "Name",
                "Relation",
                "Parent",
                "Cone",
                "COE (estimate)",
                "Si:Al",
                "Stull region",
                "Firings",
                "Last fired",
                "Last surface",
                "Last defects",
                "",
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        for column, width in (
            (COL_RELATION, 70),
            (COL_PARENT, 130),
            (COL_CONE, 70),
            (COL_COE, 130),
            (COL_SI_AL, 90),
            (COL_STULL, 190),
            (COL_FIRINGS, 60),
            (COL_LAST_FIRED, 95),
            (COL_LAST_SURFACE, 90),
            (COL_LAST_DEFECTS, 130),
            (COL_OPEN, 55),
        ):
            self.table.setColumnWidth(column, width)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # One line per row: wrapping stretched a row to fit a long recipe name,
        # so a full family pushed its last members out of view. Single-line
        # cells may elide, so every cell without a richer caption tooltips its
        # own text (the Stull and defects cells keep their longer caption).
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)

        layout = QVBoxLayout(self)
        layout.addLayout(picker_row)
        layout.addWidget(self.status_label)
        layout.addWidget(self.table)

        self.refresh()

    # -- selection ---------------------------------------------------------------

    def current_recipe_id(self) -> Optional[int]:
        return self.recipe_combo.currentData()

    def set_recipe(self, recipe_id: Optional[int]) -> None:
        """Show a specific recipe's family (used when a recipe is opened)."""
        index = self.recipe_combo.findData(recipe_id) if recipe_id is not None else 0
        if index >= 0:
            self.recipe_combo.setCurrentIndex(index)

    def refresh(self) -> None:
        """Reload the recipe picker and rebuild, keeping the current choice."""
        previous = self.recipe_combo.currentData()
        self.recipe_combo.blockSignals(True)
        self.recipe_combo.clear()
        self.recipe_combo.addItem("(select a recipe)", None)
        for recipe in list_recipes(self._conn):
            self.recipe_combo.addItem(recipe.name, recipe.id)
        index = self.recipe_combo.findData(previous)
        self.recipe_combo.setCurrentIndex(index if index >= 0 else 0)
        self.recipe_combo.blockSignals(False)
        self._rebuild()

    # -- table -------------------------------------------------------------------

    def _snapshot(self, recipe: Recipe) -> Optional[RecipeChemSnapshot]:
        materials_by_id = self._cache.as_dict()
        items = [
            (materials_by_id[item.material_id], item.amount)
            for item in recipe.items
            if item.material_id in materials_by_id and item.amount > 0
        ]
        return compute_snapshot(items)

    def _rebuild(self) -> None:
        recipe_id = self.current_recipe_id()
        self.table.setRowCount(0)
        if recipe_id is None:
            self.status_label.setText("Pick a recipe to see its variants.")
            return

        family = recipe_family(self._conn, recipe_id)
        if not family:
            self.status_label.setText("That recipe no longer exists.")
            return
        root = family[0]
        if len(family) == 1:
            self.status_label.setText(
                "No variants yet — this recipe is a root with no blend steps or children "
                "recorded. Line and triaxial blends fill this in automatically."
            )
        else:
            self.status_label.setText(
                f"{len(family)} recipes in this family (root: {root.name})."
            )

        parent_names = {recipe.id: recipe.name for recipe in family}
        for recipe in family:
            parent_id = recipe.parent_recipe_id
            if parent_id is not None and parent_id not in parent_names:
                parent = get_recipe(self._conn, parent_id)
                parent_names[parent_id] = parent.name if parent else PLACEHOLDER

        self.table.setRowCount(len(family))
        for row, recipe in enumerate(family):
            snapshot = self._snapshot(recipe)
            tests = list_firing_tests(self._conn, recipe.id)
            latest = tests[0] if tests else None

            name_item = QTableWidgetItem(recipe.name)
            name_item.setData(Qt.ItemDataRole.UserRole, recipe.id)
            self.table.setItem(row, COL_NAME, name_item)
            self.table.setItem(
                row, COL_RELATION, QTableWidgetItem("root" if recipe.id == root.id else "step")
            )
            parent_name = parent_names.get(recipe.parent_recipe_id) if recipe.parent_recipe_id else PLACEHOLDER
            self.table.setItem(row, COL_PARENT, QTableWidgetItem(parent_name or PLACEHOLDER))
            self.table.setItem(row, COL_CONE, QTableWidgetItem(recipe.target_cone or PLACEHOLDER))

            coe_item = QTableWidgetItem(
                format_coe_summary(snapshot.coe) if snapshot else PLACEHOLDER
            )
            si_al_item = QTableWidgetItem(
                format_si_al_ratio(snapshot.umf) if snapshot else PLACEHOLDER
            )
            stull_item = QTableWidgetItem(stull_region_label(snapshot))
            if snapshot is not None:
                stull_item.setToolTip(format_stull_summary(snapshot.stull))
            self.table.setItem(row, COL_COE, coe_item)
            self.table.setItem(row, COL_SI_AL, si_al_item)
            self.table.setItem(row, COL_STULL, stull_item)

            self.table.setItem(row, COL_FIRINGS, QTableWidgetItem(str(len(tests))))
            self.table.setItem(
                row,
                COL_LAST_FIRED,
                QTableWidgetItem((latest.date_fired if latest and latest.date_fired else PLACEHOLDER)),
            )
            self.table.setItem(
                row,
                COL_LAST_SURFACE,
                QTableWidgetItem(
                    latest.surface_result if latest and latest.surface_result else PLACEHOLDER
                ),
            )
            defects = ", ".join(latest.defects) if latest and latest.defects else PLACEHOLDER
            defects_item = QTableWidgetItem(defects)
            defects_item.setToolTip(defects)
            self.table.setItem(row, COL_LAST_DEFECTS, defects_item)

            open_btn = QPushButton("Open", self.table)
            open_btn.clicked.connect(
                lambda checked=False, rid=recipe.id: self.recipeOpenRequested.emit(rid)
            )
            self.table.setCellWidget(row, COL_OPEN, open_btn)

        self.table.resizeRowsToContents()
        for row in range(self.table.rowCount()):
            for column in range(self.table.columnCount()):
                cell = self.table.item(row, column)
                if cell is not None and not cell.toolTip():
                    cell.setToolTip(cell.text())

    # -- lineage editing ---------------------------------------------------------

    def set_parent_for_current(self, parent_id: Optional[int]) -> None:
        """Set the shown recipe's parent, refusing anything that makes a loop.

        Raises ValueError for an unsaved recipe, a self-parent, or a
        descendant -- the UI catches these and says so; keeping the check here
        (rather than only in the dialog) makes it testable without clicking.
        """
        recipe_id = self.current_recipe_id()
        if recipe_id is None:
            raise ValueError("Select a saved recipe first.")
        if parent_id is not None:
            if parent_id == recipe_id:
                raise ValueError("A recipe cannot be its own parent.")
            if parent_id in descendant_ids(self._conn, recipe_id):
                raise ValueError(
                    "That recipe is a variant of this one, so making it the parent "
                    "would create a loop."
                )
        set_recipe_parent(self._conn, recipe_id, parent_id)
        self._rebuild()

    def _on_set_parent_clicked(self) -> None:
        recipe_id = self.current_recipe_id()
        if recipe_id is None:
            QMessageBox.information(self, "Nothing selected", "Select a recipe first.")
            return
        choices = valid_parent_choices(self._conn, recipe_id)
        if not choices:
            QMessageBox.information(
                self,
                "No possible parent",
                "Every other recipe is a variant of this one, so none can be its parent.",
            )
            return
        names = ["(no parent — make it a root)"] + [recipe.name for recipe in choices]
        from PySide6.QtWidgets import QInputDialog

        chosen, accepted = QInputDialog.getItem(
            self, "Set parent", "Derived from:", names, editable=False
        )
        if not accepted:
            return
        parent_id = None if names.index(chosen) == 0 else choices[names.index(chosen) - 1].id
        try:
            self.set_parent_for_current(parent_id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't set that parent", exc)
            return

    # -- opening -----------------------------------------------------------------

    def _on_row_double_clicked(self, row: int, _column: int) -> None:
        name_item = self.table.item(row, COL_NAME)
        if name_item is None:
            return
        self.recipeOpenRequested.emit(name_item.data(Qt.ItemDataRole.UserRole))
