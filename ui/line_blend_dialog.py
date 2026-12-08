"""
Line Blend dialog: pick two saved recipes and a step count, preview the
generated blend series' chemistry (reusing ui.recipe_comparison_logic.
compute_snapshot -- the same functions/formatters the Chemistry and
Compare Recipes tabs use, so the preview can't disagree with what
you'd see opening a saved blend individually), then save all of them as
new recipes in one go. core.blends.py does the actual blend-ratio math;
this dialog is Qt plumbing + the save step.

Only "percent"-unit recipes can be blended -- a % ratio line blend
isn't a coherent operation on a recipe entered in grams (a fixed batch
weight, not a normalized formulation), so both recipes are required to
use Percent throughout before Generate will produce a series.

Lineage is recorded twice: a plain-text note in each generated recipe
(e.g. "Line blend: 75% "Recipe A" + 25% "Recipe B".") and the structural
link `recipes.parent_recipe_id`, set to the first parent recipe so the
Variants tab can group the whole series into one family. The note keeps the
full ratio; the parent link is what makes the family browsable.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QComboBox,
    QSpinBox,
    QCheckBox,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPushButton,
    QDialogButtonBox,
    QMessageBox,
    QWidget,
)

from core.models import (
    Recipe,
    RecipeItem,
    add_recipes,
    get_recipe,
    list_recipes,
    recipe_names_in_use,
    set_recipe_parent,
)
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import compute_snapshot
from ui.chemistry_formatting import format_si_al_ratio, format_coe_summary, format_cone_summary
from core.blends import BlendItem, generate_line_blend, blend_recipe_name, blend_recipe_notes

MIN_STEPS = 2
MAX_STEPS = 11
DEFAULT_STEPS = 5


class LineBlendDialog(QDialog):
    blendsSaved = Signal()

    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self.setWindowTitle("Line Blend")
        self.resize(560, 480)

        self.combo_a = QComboBox(self)
        self.combo_b = QComboBox(self)
        for combo in (self.combo_a, self.combo_b):
            combo.addItem("(select a recipe)", None)
            for r in list_recipes(conn):
                combo.addItem(r.name, r.id)
            combo.currentIndexChanged.connect(self._update_preview)

        self.steps_spin = QSpinBox(self)
        self.steps_spin.setRange(MIN_STEPS, MAX_STEPS)
        self.steps_spin.setValue(DEFAULT_STEPS)
        self.steps_spin.valueChanged.connect(self._update_preview)

        self.include_endpoints_check = QCheckBox("Include 100%/0% endpoints (the two pure parent recipes)", self)
        self.include_endpoints_check.setChecked(True)
        self.include_endpoints_check.toggled.connect(self._update_preview)

        form = QFormLayout()
        form.addRow("Recipe A", self.combo_a)
        form.addRow("Recipe B", self.combo_b)
        form.addRow("Steps", self.steps_spin)
        form.addRow("", self.include_endpoints_check)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Ratio (A/B)", "Si:Al ratio", "COE (estimate)", "Cone (estimate)"])
        header = self.table.horizontalHeader()
        # The ratio column takes only the width its values need; the three
        # chemistry estimates share the rest (same split as the triaxial
        # dialog's preview).
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        # One line per row: QTableView wraps by default, which stacked a
        # narrow "Si:Al 1.23" over three lines and made every row 50-145 px.
        # Single-line cells may elide, so each one carries its full text as a
        # tooltip (set in _update_preview) instead of hiding it.
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        generate_btn = QPushButton("Generate && Save", self)
        generate_btn.clicked.connect(self._on_generate_clicked)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)

        bottom_row = QHBoxLayout()
        bottom_row.addWidget(generate_btn)
        bottom_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("<b>Preview</b>", self))
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self.error_label)
        layout.addLayout(bottom_row)
        layout.addWidget(buttons)

        self._update_preview()

    # -- helpers -----------------------------------------------------------------

    def _selected_recipe(self, combo: QComboBox) -> Optional[Recipe]:
        recipe_id = combo.currentData()
        return get_recipe(self._conn, recipe_id) if recipe_id is not None else None

    def _blend_items_and_error(self, recipe: Optional[Recipe]) -> tuple[list[BlendItem], Optional[str]]:
        if recipe is None:
            return [], None
        non_percent = [i for i in recipe.items if i.amount_unit != "percent"]
        if non_percent:
            return [], f'"{recipe.name}" has amount(s) in grams -- only Percent-unit recipes can be blended.'
        if not recipe.items:
            return [], f'"{recipe.name}" has no materials to blend.'
        items = [BlendItem(material_id=i.material_id, amount=i.amount, is_addition=i.is_addition) for i in recipe.items]
        return items, None

    def _current_steps(self) -> list:
        """Returns the list of core.blends.BlendStep to preview/save, or
        [] with self.error_label set if the current selection can't be
        blended yet."""
        self.error_label.setVisible(False)
        recipe_a = self._selected_recipe(self.combo_a)
        recipe_b = self._selected_recipe(self.combo_b)
        if (
            self.combo_a.currentData() is not None
            and recipe_a is None
        ) or (
            self.combo_b.currentData() is not None
            and recipe_b is None
        ):
            self._show_error(
                "One of the selected recipes no longer exists. "
                "Reopen the dialog to refresh the recipe list."
            )
            return []
        if recipe_a is None or recipe_b is None:
            return []
        if recipe_a.id == recipe_b.id:
            self._show_error("Pick two different recipes to blend.")
            return []

        items_a, err_a = self._blend_items_and_error(recipe_a)
        if err_a:
            self._show_error(err_a)
            return []
        items_b, err_b = self._blend_items_and_error(recipe_b)
        if err_b:
            self._show_error(err_b)
            return []

        steps = generate_line_blend(items_a, items_b, self.steps_spin.value())
        if not self.include_endpoints_check.isChecked():
            steps = steps[1:-1]
        return steps

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    # -- preview -----------------------------------------------------------------

    def _update_preview(self) -> None:
        steps = self._current_steps()
        self.table.setRowCount(len(steps))
        materials_by_id = self._cache.as_dict()
        for row, step in enumerate(steps):
            self.table.setItem(row, 0, QTableWidgetItem(f"{step.ratio_a:.0f}/{step.ratio_b:.0f}"))
            items = [(materials_by_id[it.material_id], it.amount) for it in step.items if it.material_id in materials_by_id]
            snap = compute_snapshot(items)
            if snap is None:
                self.table.setItem(row, 1, QTableWidgetItem("—"))
                self.table.setItem(row, 2, QTableWidgetItem("—"))
                self.table.setItem(row, 3, QTableWidgetItem("—"))
            else:
                self.table.setItem(row, 1, QTableWidgetItem(format_si_al_ratio(snap.umf)))
                self.table.setItem(row, 2, QTableWidgetItem(format_coe_summary(snap.coe)))
                self.table.setItem(row, 3, QTableWidgetItem(format_cone_summary(snap.cone)))
        self.table.resizeRowsToContents()
        # Rows are single-line and may elide a long estimate, so every cell
        # carries its full text as a tooltip rather than hiding it.
        for row in range(self.table.rowCount()):
            for column in range(self.table.columnCount()):
                item = self.table.item(row, column)
                if item is not None:
                    item.setToolTip(item.text())

    # -- save -----------------------------------------------------------------

    def _on_generate_clicked(self) -> None:
        steps = self._current_steps()
        if not steps:
            if not self.error_label.isVisible():
                self._show_error("Select two recipes to blend first.")
            return

        recipe_a = self._selected_recipe(self.combo_a)
        recipe_b = self._selected_recipe(self.combo_b)
        recipes = [
            Recipe(
                id=None,
                name=blend_recipe_name(recipe_a.name, step.ratio_a, recipe_b.name, step.ratio_b),
                notes=blend_recipe_notes(recipe_a.name, step.ratio_a, recipe_b.name, step.ratio_b),
                items=[
                    RecipeItem(
                        id=None, recipe_id=0, material_id=it.material_id,
                        amount=it.amount, amount_unit="percent", is_addition=it.is_addition,
                    )
                    for it in step.items
                ],
            )
            for step in steps
        ]
        duplicate_names = recipe_names_in_use(
            self._conn, (recipe.name for recipe in recipes)
        )
        if duplicate_names:
            self._show_error(
                f"{len(duplicate_names)} of the {len(recipes)} blend recipe(s) "
                "already exist. Delete or rename them before generating this "
                "blend again."
            )
            return

        confirm = QMessageBox.question(
            self,
            "Generate line blend",
            f"Save {len(steps)} new recipe(s) blending \"{recipe_a.name}\" and \"{recipe_b.name}\"?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            new_ids = add_recipes(self._conn, recipes)
        except (ValueError, sqlite3.Error) as exc:
            # add_recipes() is one transaction over the whole batch, so a
            # failure means none of these recipes were saved -- nothing to
            # refresh. Report it and leave the dialog open (unaccepted) rather
            # than letting the exception escape into the Qt event loop.
            report_write_failure(
                self,
                "Couldn't save the line blend",
                exc,
                summary=(
                    f"None of the {len(recipes)} recipe(s) were saved -- the batch is "
                    f"all-or-nothing, so the recipe list is unchanged."
                ),
            )
            return

        # Lineage: every step is a variant of recipe A (the first parent). The
        # recipes are already committed, so a failure here must not report the
        # save as failed -- it is recorded separately and named for what it is.
        try:
            for new_id in new_ids:
                set_recipe_parent(self._conn, new_id, recipe_a.id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Blend saved, but its lineage wasn't recorded",
                exc,
                summary=(
                    f"The {len(steps)} recipe(s) were saved; only the parent link to "
                    f'"{recipe_a.name}" is missing, which the Variants tab uses.'
                ),
            )

        self.blendsSaved.emit()
        QMessageBox.information(self, "Line blend saved", f"Saved {len(steps)} new recipe(s).")
        self.accept()
