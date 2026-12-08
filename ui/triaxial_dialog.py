"""
Triaxial Blend dialog: pick three saved recipes and a row count, preview
the generated grid's chemistry (reusing ui.recipe_comparison_logic.
compute_snapshot -- the same functions/formatters the Chemistry and
Compare Recipes tabs use, so the preview can't disagree with what you'd
see opening a saved triaxial point individually) and its raw-materials
breakdown (core.triaxial_batch -- how many grams of each material and
how much water each test cup needs, plus the shopping-list total across
the whole grid), then save all the grid points as new recipes in one
go. core.triaxial.py does the actual blend-ratio math; this dialog is
Qt plumbing + the save step, same split line_blend_dialog.py uses for
the two-recipe case.

Only "percent"-unit recipes can be blended -- a % ratio triaxial blend
isn't a coherent operation on a recipe entered in grams (a fixed batch
weight, not a normalized formulation), so all three recipes are
required to use Percent throughout before Generate will produce a grid.

Lineage is recorded twice: a plain-text note in each generated recipe
(e.g. 'Triaxial blend: 50% "A" + 25% "B" + 25% "C".') and the structural
link `recipes.parent_recipe_id`, set to the first corner recipe so the
Variants tab can group the whole grid into one family -- same split as
line_blend_dialog.py.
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
    QDoubleSpinBox,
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
from core.blends import BlendItem
from core.triaxial import (
    MIN_ROWS,
    generate_triaxial_blend,
    triaxial_test_count,
    triaxial_recipe_name,
    triaxial_recipe_notes,
)
from core.specific_gravity import DEFAULT_DRY_MATERIAL_SG
from core.triaxial_batch import (
    compute_triaxial_batch,
    aggregate_materials,
    total_dry_weight_g,
    total_water_g,
)

MAX_ROWS = 8  # 36 tests -- well past the 4-6 rows (10-21 tests) a studio batch typically uses
DEFAULT_ROWS = 4
DEFAULT_TEST_VOLUME_ML = 50.0
DEFAULT_TARGET_SG = 1.45
DEFAULT_SPARE_PERCENT = 5.0


class TriaxialDialog(QDialog):
    blendsSaved = Signal()

    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self.setWindowTitle("Triaxial Blend")
        self.resize(680, 760)

        self.combo_1 = QComboBox(self)
        self.combo_2 = QComboBox(self)
        self.combo_3 = QComboBox(self)
        for combo in (self.combo_1, self.combo_2, self.combo_3):
            combo.addItem("(select a recipe)", None)
            for r in list_recipes(conn):
                combo.addItem(r.name, r.id)
            combo.currentIndexChanged.connect(self._update_preview)

        self.rows_spin = QSpinBox(self)
        self.rows_spin.setRange(MIN_ROWS, MAX_ROWS)
        self.rows_spin.setValue(DEFAULT_ROWS)
        self.rows_spin.valueChanged.connect(self._update_preview)

        self.test_count_label = QLabel(self)
        self.test_count_label.setStyleSheet("color: #666;")

        rows_row = QHBoxLayout()
        rows_row.addWidget(self.rows_spin)
        rows_row.addWidget(self.test_count_label)
        rows_row.addStretch(1)

        form = QFormLayout()
        form.addRow("Recipe 1 (corner)", self.combo_1)
        form.addRow("Recipe 2 (corner)", self.combo_2)
        form.addRow("Recipe 3 (corner)", self.combo_3)
        form.addRow("Rows", rows_row)

        # -- batch settings: how much of each test point to actually mix --------------

        self.test_volume_spin = QDoubleSpinBox(self)
        self.test_volume_spin.setRange(1.0, 10_000.0)
        self.test_volume_spin.setDecimals(1)
        self.test_volume_spin.setSuffix(" mL")
        self.test_volume_spin.setValue(DEFAULT_TEST_VOLUME_ML)
        self.test_volume_spin.valueChanged.connect(self._update_preview)

        self.target_sg_spin = QDoubleSpinBox(self)
        self.target_sg_spin.setRange(1.01, 3.0)
        self.target_sg_spin.setDecimals(3)
        self.target_sg_spin.setSingleStep(0.01)
        self.target_sg_spin.setValue(DEFAULT_TARGET_SG)
        self.target_sg_spin.valueChanged.connect(self._update_preview)

        self.spare_spin = QDoubleSpinBox(self)
        self.spare_spin.setRange(0.0, 100.0)
        self.spare_spin.setDecimals(1)
        self.spare_spin.setSuffix(" %")
        self.spare_spin.setValue(DEFAULT_SPARE_PERCENT)
        self.spare_spin.valueChanged.connect(self._update_preview)

        self.dry_material_sg_spin = QDoubleSpinBox(self)
        self.dry_material_sg_spin.setRange(1.5, 4.0)
        self.dry_material_sg_spin.setDecimals(2)
        self.dry_material_sg_spin.setSingleStep(0.05)
        self.dry_material_sg_spin.setValue(DEFAULT_DRY_MATERIAL_SG)
        self.dry_material_sg_spin.valueChanged.connect(self._update_preview)

        batch_form = QFormLayout()
        batch_form.addRow("Finished glaze per test cup", self.test_volume_spin)
        batch_form.addRow("Target specific gravity", self.target_sg_spin)
        batch_form.addRow("Spare / wastage allowance", self.spare_spin)
        batch_form.addRow("Dry material SG (advanced)", self.dry_material_sg_spin)

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ["Ratio (1/2/3)", "Row", "Si:Al ratio", "COE (estimate)", "Cone (estimate)", "Dry (g)", "Water (g)"]
        )
        header = self.table.horizontalHeader()
        # The short columns take only the width their values need; the two
        # estimate columns share the rest. Without this the counts sat in
        # 100 px cells while Stretch squeezed "Cone" into the leftovers.
        for column in (0, 1, 2, 5, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        # One line per row: with wrapping on (QTableView's default), a narrow
        # "Si:Al 1.23" stacked into three lines and every row grew to 50-145
        # px, so only two of the ten default grid points fit. Single-line
        # cells that elide still need their full text, hence the tooltips
        # _update_preview() puts on every cell.
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.summary_label = QLabel(self)
        self.summary_label.setStyleSheet("font-weight: bold;")
        self.summary_label.setWordWrap(True)

        self.materials_table = QTableWidget(0, 2, self)
        self.materials_table.setHorizontalHeaderLabels(["Material", "Total needed (g)"])
        self.materials_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.materials_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.materials_table.verticalHeader().setVisible(False)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        self.batch_note_label = QLabel(
            "Dry weight and water are estimates from Target SG and a rough dry-material "
            "SG (see \"advanced\" above) -- the same studio-practice model as the "
            "Specific Gravity Calculator, not derived from these recipes' chemistry. "
            "Confirm with an actual weighed sample once mixed.",
            self,
        )
        self.batch_note_label.setWordWrap(True)
        self.batch_note_label.setStyleSheet("color: #666; font-size: 11px;")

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
        layout.addWidget(QLabel("<b>Batch & test settings</b>", self))
        layout.addLayout(batch_form)
        layout.addWidget(QLabel("<b>Preview</b>", self))
        layout.addWidget(self.table, stretch=2)
        layout.addWidget(self.error_label)
        layout.addWidget(QLabel("<b>Raw materials needed (whole grid)</b>", self))
        layout.addWidget(self.summary_label)
        layout.addWidget(self.materials_table, stretch=1)
        layout.addWidget(self.batch_note_label)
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

    def _current_points(self) -> list:
        """Returns the list of core.triaxial.TriaxialPoint to
        preview/save, or [] with self.error_label set if the current
        selection can't be blended yet."""
        self.error_label.setVisible(False)
        recipe_1 = self._selected_recipe(self.combo_1)
        recipe_2 = self._selected_recipe(self.combo_2)
        recipe_3 = self._selected_recipe(self.combo_3)
        if any(
            combo.currentData() is not None and recipe is None
            for combo, recipe in (
                (self.combo_1, recipe_1),
                (self.combo_2, recipe_2),
                (self.combo_3, recipe_3),
            )
        ):
            self._show_error(
                "One of the selected recipes no longer exists. "
                "Reopen the dialog to refresh the recipe list."
            )
            return []
        if recipe_1 is None or recipe_2 is None or recipe_3 is None:
            return []
        ids = {recipe_1.id, recipe_2.id, recipe_3.id}
        if len(ids) < 3:
            self._show_error("Pick three different recipes to blend.")
            return []

        items_1, err_1 = self._blend_items_and_error(recipe_1)
        if err_1:
            self._show_error(err_1)
            return []
        items_2, err_2 = self._blend_items_and_error(recipe_2)
        if err_2:
            self._show_error(err_2)
            return []
        items_3, err_3 = self._blend_items_and_error(recipe_3)
        if err_3:
            self._show_error(err_3)
            return []

        return generate_triaxial_blend(items_1, items_2, items_3, self.rows_spin.value())

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    # -- preview -----------------------------------------------------------------

    def _update_preview(self) -> None:
        rows = self.rows_spin.value()
        self.test_count_label.setText(f"({rows} rows = {triaxial_test_count(rows)} tests)")

        points = self._current_points()
        materials_by_id = self._cache.as_dict()

        cups, batch_notes = compute_triaxial_batch(
            points,
            test_volume_ml=self.test_volume_spin.value(),
            target_sg=self.target_sg_spin.value(),
            spare_percent=self.spare_spin.value(),
            dry_material_sg=self.dry_material_sg_spin.value(),
        )
        # compute_triaxial_batch() preserves `points`' order one-for-one
        # (skipping only a point with a zero-percent recipe, which
        # shouldn't happen for valid corner recipes), so pairing by
        # position is safe -- point.row isn't unique per point, it
        # groups a whole triangle row.
        self.table.setRowCount(len(points))
        for row, point in enumerate(points):
            self.table.setItem(row, 0, QTableWidgetItem(f"{point.ratio_1:.0f}/{point.ratio_2:.0f}/{point.ratio_3:.0f}"))
            self.table.setItem(row, 1, QTableWidgetItem(str(point.row)))
            items = [(materials_by_id[it.material_id], it.amount) for it in point.items if it.material_id in materials_by_id]
            snap = compute_snapshot(items)
            if snap is None:
                self.table.setItem(row, 2, QTableWidgetItem("—"))
                self.table.setItem(row, 3, QTableWidgetItem("—"))
                self.table.setItem(row, 4, QTableWidgetItem("—"))
            else:
                self.table.setItem(row, 2, QTableWidgetItem(format_si_al_ratio(snap.umf)))
                self.table.setItem(row, 3, QTableWidgetItem(format_coe_summary(snap.coe)))
                self.table.setItem(row, 4, QTableWidgetItem(format_cone_summary(snap.cone)))
            if row < len(cups):
                cup = cups[row]
                self.table.setItem(row, 5, QTableWidgetItem(f"{cup.dry_weight_g:.1f}"))
                self.table.setItem(row, 6, QTableWidgetItem(f"{cup.water_g:.1f}"))
            else:
                self.table.setItem(row, 5, QTableWidgetItem("—"))
                self.table.setItem(row, 6, QTableWidgetItem("—"))
        self.table.resizeRowsToContents()
        # Rows are single-line and may elide a long COE/Cone estimate, so every
        # cell carries its full text as a tooltip rather than hiding it.
        for row in range(self.table.rowCount()):
            for column in range(self.table.columnCount()):
                item = self.table.item(row, column)
                if item is not None:
                    item.setToolTip(item.text())

        if batch_notes:
            self.summary_label.setText(batch_notes[0])
            self.materials_table.setRowCount(0)
        elif not cups:
            self.summary_label.setText("Select three recipes to see the raw-materials breakdown.")
            self.materials_table.setRowCount(0)
        else:
            self.summary_label.setText(
                f"{len(cups)} test cups -- total dry material {total_dry_weight_g(cups):.1f} g, "
                f"total water {total_water_g(cups):.1f} g"
            )
            totals = aggregate_materials(cups)
            self.materials_table.setRowCount(len(totals))
            for row, amt in enumerate(totals):
                material = materials_by_id.get(amt.material_id)
                name = material.name if material else f"Material #{amt.material_id}"
                if amt.is_addition:
                    name += " (addition)"
                self.materials_table.setItem(row, 0, QTableWidgetItem(name))
                self.materials_table.setItem(row, 1, QTableWidgetItem(f"{amt.grams:.1f}"))
            self.materials_table.resizeRowsToContents()

    # -- save -----------------------------------------------------------------

    def _on_generate_clicked(self) -> None:
        points = self._current_points()
        if not points:
            if not self.error_label.isVisible():
                self._show_error("Select three recipes to blend first.")
            return

        recipe_1 = self._selected_recipe(self.combo_1)
        recipe_2 = self._selected_recipe(self.combo_2)
        recipe_3 = self._selected_recipe(self.combo_3)
        recipes = [
            Recipe(
                id=None,
                name=triaxial_recipe_name(recipe_1.name, point.ratio_1, recipe_2.name, point.ratio_2, recipe_3.name, point.ratio_3),
                notes=triaxial_recipe_notes(recipe_1.name, point.ratio_1, recipe_2.name, point.ratio_2, recipe_3.name, point.ratio_3),
                items=[
                    RecipeItem(
                        id=None, recipe_id=0, material_id=it.material_id,
                        amount=it.amount, amount_unit="percent", is_addition=it.is_addition,
                    )
                    for it in point.items
                ],
            )
            for point in points
        ]
        duplicate_names = recipe_names_in_use(
            self._conn, (recipe.name for recipe in recipes)
        )
        if duplicate_names:
            self._show_error(
                f"{len(duplicate_names)} of the {len(recipes)} grid recipe(s) "
                "already exist. Delete or rename them before generating this "
                "grid again."
            )
            return

        confirm = QMessageBox.question(
            self,
            "Generate triaxial blend",
            f"Save {len(points)} new recipe(s) blending \"{recipe_1.name}\", \"{recipe_2.name}\", and \"{recipe_3.name}\"?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            new_ids = add_recipes(self._conn, recipes)
        except (ValueError, sqlite3.Error) as exc:
            # add_recipes() is one transaction over the whole grid, so a
            # failure means none of these recipes were saved -- nothing to
            # refresh. Report it and keep the dialog open rather than raising
            # into the Qt event loop.
            report_write_failure(
                self,
                "Couldn't save the triaxial blend",
                exc,
                summary=(
                    f"None of the {len(recipes)} recipe(s) were saved -- the batch is "
                    f"all-or-nothing, so the recipe list is unchanged."
                ),
            )
            return

        # Lineage: every grid point is a variant of the first corner recipe.
        # The grid is already committed, so a lineage failure is reported as
        # exactly that rather than as a failed save.
        try:
            for new_id in new_ids:
                set_recipe_parent(self._conn, new_id, recipe_1.id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Blend saved, but its lineage wasn't recorded",
                exc,
                summary=(
                    f"The {len(points)} recipe(s) were saved; only the parent link to "
                    f'"{recipe_1.name}" is missing, which the Variants tab uses.'
                ),
            )

        self.blendsSaved.emit()
        QMessageBox.information(self, "Triaxial blend saved", f"Saved {len(points)} new recipe(s).")
        self.accept()
