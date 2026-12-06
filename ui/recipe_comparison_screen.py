"""
Compare Recipes tab: pick any two saved recipes and see their chemistry
side by side -- a metrics table (Si:Al, COE, cone estimate, Stull
region, durability triangle risk, boron vs. target) plus the Stull
chart and durability triangle plotted for each, reusing the exact same
widgets/formatters the Chemistry tab uses (ui.recipe_comparison_logic
computes both snapshots through the same core.chemistry functions) so
this can never show a number that disagrees with what you'd see opening
either recipe individually.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
)

from core.models import get_recipe, list_recipes, Material
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import compute_snapshot, build_comparison_rows, RecipeChemSnapshot
from ui.stull_chart_widget import StullChartWidget
from ui.durability_triangle_widget import DurabilityTriangleWidget

NO_RECIPE_TEXT = "(select a recipe)"


class RecipeComparisonScreen(QWidget):
    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache

        self.combo_a = QComboBox(self)
        self.combo_b = QComboBox(self)
        self.combo_a.currentIndexChanged.connect(self._refresh)
        self.combo_b.currentIndexChanged.connect(self._refresh)

        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Recipe A:", self))
        picker_row.addWidget(self.combo_a, stretch=1)
        picker_row.addWidget(QLabel("Recipe B:", self))
        picker_row.addWidget(self.combo_b, stretch=1)

        self.table = QTableWidget(6, 2, self)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)

        self.stull_a = StullChartWidget(self)
        self.stull_caption_a = QLabel(self)
        self.stull_caption_a.setWordWrap(True)
        self.stull_b = StullChartWidget(self)
        self.stull_caption_b = QLabel(self)
        self.stull_caption_b.setWordWrap(True)
        stull_col_a = QVBoxLayout()
        stull_col_a.addWidget(self.stull_a)
        stull_col_a.addWidget(self.stull_caption_a)
        stull_col_b = QVBoxLayout()
        stull_col_b.addWidget(self.stull_b)
        stull_col_b.addWidget(self.stull_caption_b)
        stull_row = QHBoxLayout()
        stull_row.addLayout(stull_col_a)
        stull_row.addLayout(stull_col_b)

        self.triangle_a = DurabilityTriangleWidget(self)
        self.triangle_caption_a = QLabel(self)
        self.triangle_caption_a.setWordWrap(True)
        self.triangle_b = DurabilityTriangleWidget(self)
        self.triangle_caption_b = QLabel(self)
        self.triangle_caption_b.setWordWrap(True)
        triangle_col_a = QVBoxLayout()
        triangle_col_a.addWidget(self.triangle_a)
        triangle_col_a.addWidget(self.triangle_caption_a)
        triangle_col_b = QVBoxLayout()
        triangle_col_b.addWidget(self.triangle_b)
        triangle_col_b.addWidget(self.triangle_caption_b)
        triangle_row = QHBoxLayout()
        triangle_row.addLayout(triangle_col_a)
        triangle_row.addLayout(triangle_col_b)

        layout = QVBoxLayout(self)
        layout.addLayout(picker_row)
        layout.addWidget(self.table)
        layout.addWidget(QLabel("<b>Stull chart</b>", self))
        layout.addLayout(stull_row)
        layout.addWidget(QLabel("<b>Durability triangle</b>", self))
        layout.addLayout(triangle_row)
        layout.addStretch(1)

        self.refresh_recipe_list()

    def refresh_recipe_list(self) -> None:
        """Reloads both recipe pickers, keeping each combo's current
        selection if that recipe still exists. Call after any save/
        delete elsewhere (main_window.py wires this up), same pattern
        as ChemistryPanel.refresh_clay_bodies."""
        for combo in (self.combo_a, self.combo_b):
            previous_id = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(NO_RECIPE_TEXT, None)
            for r in list_recipes(self._conn):
                combo.addItem(r.name, r.id)
            restore_index = combo.findData(previous_id)
            combo.setCurrentIndex(restore_index if restore_index >= 0 else 0)
            combo.blockSignals(False)
        self._refresh()

    def _snapshot_for_recipe_id(self, recipe_id: Optional[int]) -> Optional[RecipeChemSnapshot]:
        if recipe_id is None:
            return None
        recipe = get_recipe(self._conn, recipe_id)
        if recipe is None:
            return None
        materials_by_id = self._cache.as_dict()
        items: list[tuple[Material, float]] = []
        for ri in recipe.items:
            material = materials_by_id.get(ri.material_id)
            if material is not None and ri.amount > 0:
                items.append((material, ri.amount))
        return compute_snapshot(items)

    def _refresh(self) -> None:
        id_a = self.combo_a.currentData()
        id_b = self.combo_b.currentData()
        snap_a = self._snapshot_for_recipe_id(id_a)
        snap_b = self._snapshot_for_recipe_id(id_b)

        name_a = self.combo_a.currentText() if id_a is not None else "Recipe A"
        name_b = self.combo_b.currentText() if id_b is not None else "Recipe B"
        self.table.setHorizontalHeaderLabels([name_a, name_b])

        rows = build_comparison_rows(snap_a, snap_b)
        self.table.setVerticalHeaderLabels([r[0] for r in rows])
        for i, (_label, val_a, val_b) in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(val_a))
            self.table.setItem(i, 1, QTableWidgetItem(val_b))
        self.table.resizeRowsToContents()

        self.stull_a.set_position(snap_a.stull if snap_a else None)
        self.stull_caption_a.setText(rows[3][1])
        self.stull_b.set_position(snap_b.stull if snap_b else None)
        self.stull_caption_b.setText(rows[3][2])

        self.triangle_a.set_position(snap_a.tri if snap_a else None)
        self.triangle_caption_a.setText(rows[4][1])
        self.triangle_b.set_position(snap_b.tri if snap_b else None)
        self.triangle_caption_b.setText(rows[4][2])
