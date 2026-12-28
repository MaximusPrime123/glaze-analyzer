"""
Recipe Log tab (Phase 5 spec item 2): a browsable, searchable list of
saved recipes, filterable by cone, material used, result tags (surface
result / defect notes), physical test type, and physical test result. Opening a row loads that recipe into
the main editor exactly like clicking it in the sidebar --
main_window.py wires recipeOpenRequested to the same selection path
used there, so the Chemistry / Inventory & Shopping List / Firing
History tabs all immediately reflect whatever gets opened here too
("see everything together", per the brief) -- this tab is just a
richer, filterable way to pick *which* recipe, alongside the plain
sidebar list.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QComboBox,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from core.models import list_recipe_log_entries
from ui.table_cells import compact_table, tooltip_cells
from ui.recipe_log_logic import (
    filter_entries,
    distinct_cones,
    distinct_materials,
    distinct_result_tags,
    distinct_test_results,
    distinct_test_types,
    latest_firing_test,
)

COL_NAME = 0
COL_TARGET_CONE = 1
COL_FIRINGS = 2
COL_LAST_FIRED_CONE = 3
COL_LAST_SURFACE = 4
COL_LAST_DEFECTS = 5
COL_OPEN = 6

ALL_FILTER = ""  # sentinel stored as each filter combo's "no filter" entry


class RecipeLogScreen(QWidget):
    recipeOpenRequested = Signal(int)  # recipe_id

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._entries = []

        self.search_edit = QLineEdit(self)
        self.search_edit.setAccessibleName("Search recipes in the recipe log")
        self.search_edit.setPlaceholderText("Search by recipe name…")
        self.search_edit.textChanged.connect(self._apply_filters)

        self.cone_combo = QComboBox(self)
        self.cone_combo.setAccessibleName("Filter recipe log by cone")
        self.cone_combo.currentIndexChanged.connect(self._apply_filters)
        self.material_combo = QComboBox(self)
        self.material_combo.setAccessibleName("Filter recipe log by material")
        self.material_combo.currentIndexChanged.connect(self._apply_filters)
        self.tag_combo = QComboBox(self)
        self.tag_combo.setAccessibleName("Filter recipe log by result tag")
        self.tag_combo.currentIndexChanged.connect(self._apply_filters)
        self.test_type_combo = QComboBox(self)
        self.test_type_combo.setAccessibleName("Filter recipe log by test type")
        self.test_type_combo.currentIndexChanged.connect(self._apply_filters)
        self.test_result_combo = QComboBox(self)
        self.test_result_combo.setAccessibleName("Filter recipe log by test result")
        self.test_result_combo.currentIndexChanged.connect(self._apply_filters)

        filters_row = QHBoxLayout()
        filters_row.addWidget(QLabel("Cone:", self))
        filters_row.addWidget(self.cone_combo)
        filters_row.addWidget(QLabel("Material:", self))
        filters_row.addWidget(self.material_combo)
        filters_row.addWidget(QLabel("Result tag:", self))
        filters_row.addWidget(self.tag_combo)
        filters_row.addStretch(1)

        test_filters_row = QHBoxLayout()
        test_filters_row.addWidget(QLabel("Test:", self))
        test_filters_row.addWidget(self.test_type_combo)
        test_filters_row.addWidget(QLabel("Test result:", self))
        test_filters_row.addWidget(self.test_result_combo)
        test_filters_row.addStretch(1)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 7, self)
        self.table.setAccessibleName("Recipe log")
        self.table.setHorizontalHeaderLabels(
            ["Recipe", "Target Cone", "Firings", "Last Fired Cone", "Last Surface", "Last Defects", ""]
        )
        compact_table(self.table, stretch_columns=(COL_NAME,))
        self.table.setColumnWidth(COL_TARGET_CONE, 80)
        self.table.setColumnWidth(COL_FIRINGS, 55)
        self.table.setColumnWidth(COL_LAST_FIRED_CONE, 100)
        self.table.setColumnWidth(COL_LAST_SURFACE, 90)
        self.table.setColumnWidth(COL_LAST_DEFECTS, 130)
        self.table.setColumnWidth(COL_OPEN, 55)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)

        layout = QVBoxLayout(self)
        layout.addWidget(self.search_edit)
        layout.addLayout(filters_row)
        layout.addLayout(test_filters_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)

        self.refresh()

    def refresh(self) -> None:
        """Call whenever recipes/firing tests change elsewhere in the
        app (save, delete, add/edit/delete a firing test) -- this
        screen has no live cache of its own to invalidate automatically
        the way MaterialsCache does."""
        self._entries = list_recipe_log_entries(self._conn)
        self._repopulate_filter_combo(self.cone_combo, distinct_cones(self._entries), "All cones")
        self._repopulate_filter_combo(self.material_combo, distinct_materials(self._entries), "All materials")
        self._repopulate_filter_combo(self.tag_combo, distinct_result_tags(self._entries), "All result tags")
        self._repopulate_filter_combo(
            self.test_type_combo, distinct_test_types(self._entries), "All test types"
        )
        self._repopulate_filter_combo(
            self.test_result_combo, distinct_test_results(self._entries), "All test results"
        )
        self._apply_filters()

    def _repopulate_filter_combo(self, combo: QComboBox, values: list[str], all_label: str) -> None:
        # Preserve the current selection across a refresh if it's still
        # a valid choice (e.g. saving an unrelated recipe shouldn't
        # silently reset an in-progress filter).
        current = combo.currentData() if combo.count() else ALL_FILTER
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(all_label, ALL_FILTER)
        for v in values:
            combo.addItem(v, v)
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _apply_filters(self) -> None:
        filtered = filter_entries(
            self._entries,
            search_text=self.search_edit.text(),
            cone=self.cone_combo.currentData() or "",
            material=self.material_combo.currentData() or "",
            result_tag=self.tag_combo.currentData() or "",
            test_type=self.test_type_combo.currentData() or "",
            test_result=self.test_result_combo.currentData() or "",
        )
        self.count_label.setText(f"Showing {len(filtered)} of {len(self._entries)} recipes")

        self.table.setRowCount(len(filtered))
        for row, entry in enumerate(filtered):
            name_item = QTableWidgetItem(entry.recipe.name)
            name_item.setData(Qt.ItemDataRole.UserRole, entry.recipe.id)
            self.table.setItem(row, COL_NAME, name_item)
            self.table.setItem(row, COL_TARGET_CONE, QTableWidgetItem(entry.recipe.target_cone or "—"))
            self.table.setItem(row, COL_FIRINGS, QTableWidgetItem(str(len(entry.firing_tests))))

            last = latest_firing_test(entry)
            self.table.setItem(
                row, COL_LAST_FIRED_CONE, QTableWidgetItem(last.cone_fired if last and last.cone_fired else "—")
            )
            self.table.setItem(
                row, COL_LAST_SURFACE, QTableWidgetItem(last.surface_result if last and last.surface_result else "—")
            )
            defects_text = ", ".join(last.defects) if last and last.defects else "—"
            self.table.setItem(row, COL_LAST_DEFECTS, QTableWidgetItem(defects_text))

            open_btn = QPushButton("Open", self.table)
            open_btn.setAccessibleName(f"Open {entry.recipe.name}")
            open_btn.clicked.connect(lambda checked=False, rid=entry.recipe.id: self.recipeOpenRequested.emit(rid))
            self.table.setCellWidget(row, COL_OPEN, open_btn)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

    def _on_row_double_clicked(self, row: int, _col: int) -> None:
        name_item = self.table.item(row, COL_NAME)
        if name_item is None:
            return
        recipe_id = name_item.data(Qt.ItemDataRole.UserRole)
        self.recipeOpenRequested.emit(recipe_id)
