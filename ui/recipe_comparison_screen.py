"""
Compare Recipes tab: tick two or three recipes in a list of every saved
recipe and see their chemistry side by side -- a metrics table (Si:Al,
COE, cone estimate, Stull region, durability triangle risk, boron vs.
target) plus a Stull chart and durability triangle for each, reusing the
same widgets/formatters the Chemistry tab uses (ui.recipe_comparison_logic
computes the snapshots through the same core.chemistry functions) so this
can never show a number that disagrees with what you'd see opening either
recipe individually.

The list starts with every box empty. Three recipes are the most that can
be shown side by side; a fourth tick is refused and the hint says why. The
table wraps its text instead of eliding it, and the charts sit two to a
row so a third one is below the first, never off the side of the tab.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import get_recipe, list_recipes, Material
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import (
    NO_RECIPE_PLACEHOLDER,
    RecipeChemSnapshot,
    build_comparison_rows,
    compute_snapshot,
)
from ui.stull_chart_widget import StullChartWidget
from ui.durability_triangle_widget import DurabilityTriangleWidget

MIN_RECIPES = 2
MAX_RECIPES = 3


def _table_height_needed(table: QTableWidget) -> int:
    """The height that shows every row, with no inner scroll bar."""
    header = table.horizontalHeader()
    header_height = header.height() if header.isVisible() else 0
    return (
        table.verticalHeader().length()
        + header_height
        + 2 * table.frameWidth()
        + 2
    )


class RecipeComparisonScreen(QScrollArea):
    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self._names: dict[int, str] = {}
        # True while the list is being filled: a box set there is not a tick.
        self._filling = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget(self)
        self.setWidget(body)

        layout = QVBoxLayout(body)
        layout.addWidget(QLabel("<b>Tick two or three recipes</b>", body))

        self.recipe_table = QTableWidget(0, 2, body)
        self.recipe_table.setHorizontalHeaderLabels(["Compare", "Recipe"])
        self.recipe_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.recipe_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.recipe_table.verticalHeader().setVisible(False)
        # One line per recipe. The name is also the tooltip, so a very long
        # name is elided in the list but still readable on hover.
        self.recipe_table.setWordWrap(False)
        header = self.recipe_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.recipe_table.itemChanged.connect(self._on_recipe_ticked)
        layout.addWidget(self.recipe_table)

        self.hint_label = QLabel("", body)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        layout.addWidget(QLabel("<b>Glaze materials</b>", body))
        self.materials_table = QTableWidget(0, 0, body)
        self.materials_table.horizontalHeader().setVisible(False)
        self.materials_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.materials_table.setWordWrap(True)
        self.materials_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.materials_table.setVisible(False)
        layout.addWidget(self.materials_table)

        self.table = QTableWidget(0, 0, body)
        self.table.horizontalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # Wrap, never elide: the recipe names and the summary sentences must
        # be readable, and the page already scrolls down.
        self.table.setWordWrap(True)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVisible(False)
        layout.addWidget(self.table)

        layout.addWidget(QLabel("<b>Stull chart</b>", body))
        stull_grid = QGridLayout()
        (
            self._stull_columns,
            self._stull_charts,
            self._stull_captions,
        ) = self._chart_grid(StullChartWidget, body, stull_grid)
        layout.addLayout(stull_grid)

        layout.addWidget(QLabel("<b>Durability triangle</b>", body))
        triangle_grid = QGridLayout()
        (
            self._triangle_columns,
            self._triangle_charts,
            self._triangle_captions,
        ) = self._chart_grid(DurabilityTriangleWidget, body, triangle_grid)
        layout.addLayout(triangle_grid)

        self.refresh_recipe_list()

    def _chart_grid(self, chart_class, parent, grid: QGridLayout):
        """One chart per cell, two cells to a row."""
        columns, charts, captions = [], [], []
        for index in range(MAX_RECIPES):
            column = QWidget(parent)
            box = QVBoxLayout(column)
            box.setContentsMargins(0, 0, 0, 0)
            chart = chart_class(column)
            # A little narrower than the chart's own minimum, so two fit the
            # tab without a sideways scroll bar.
            chart.setMinimumWidth(240)
            # The wheel must scroll the page, not stop at the chart.
            chart.installEventFilter(self)
            caption = QLabel(column)
            caption.setWordWrap(True)
            box.addWidget(chart)
            box.addWidget(caption)
            grid.addWidget(column, index // 2, index % 2)
            columns.append(column)
            charts.append(chart)
            captions.append(caption)
        return columns, charts, captions

    def refresh_recipe_list(self) -> None:
        """Fill the list with every saved recipe, keeping the ticks.

        Called after any save or delete elsewhere (main_window.py wires this
        up), so a new recipe shows in the list without losing the choice.
        """
        chosen = set(self._chosen_ids())
        recipes = list_recipes(self._conn)
        self._names = {recipe.id: recipe.name for recipe in recipes}
        self._filling = True
        try:
            self.recipe_table.setRowCount(len(recipes))
            for row, recipe in enumerate(recipes):
                tick = QTableWidgetItem("")
                tick.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                tick.setCheckState(
                    Qt.CheckState.Checked
                    if recipe.id in chosen
                    else Qt.CheckState.Unchecked
                )
                tick.setToolTip("Tick this recipe to compare it")
                name = QTableWidgetItem(recipe.name)
                name.setData(Qt.ItemDataRole.UserRole, recipe.id)
                name.setToolTip(recipe.name)
                self.recipe_table.setItem(row, 0, tick)
                self.recipe_table.setItem(row, 1, name)
        finally:
            self._filling = False
        self._fit_list_height()
        self._refresh()

    def _fit_list_height(self) -> None:
        """Show every row while they fit, then scroll: no tall empty box above
        a short library. Runs again on a resize, when the header and the rows
        have their real heights."""
        self.recipe_table.resizeRowsToContents()
        self.recipe_table.setFixedHeight(
            max(90, min(170, _table_height_needed(self.recipe_table)))
        )

    def _chosen_ids(self) -> list[int]:
        """The recipes whose boxes are ticked, in list order."""
        chosen: list[int] = []
        for row in range(self.recipe_table.rowCount()):
            tick = self.recipe_table.item(row, 0)
            name = self.recipe_table.item(row, 1)
            if tick is None or name is None:
                continue
            if tick.checkState() == Qt.CheckState.Checked:
                chosen.append(name.data(Qt.ItemDataRole.UserRole))
        return chosen

    def _on_recipe_ticked(self, item: QTableWidgetItem) -> None:
        if self._filling or item is None or item.column() != 0:
            return
        if item.checkState() == Qt.CheckState.Checked and len(self._chosen_ids()) > MAX_RECIPES:
            # Three columns are the most the page compares. Keep the answer
            # off, and say how to swap one out.
            self._filling = True
            item.setCheckState(Qt.CheckState.Unchecked)
            self._filling = False
            self.hint_label.setText(
                "Three recipes are the most you can compare. Untick one first."
            )
            self.hint_label.setVisible(True)
            return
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

    def _show_hint(self, count: int) -> None:
        if count == 0:
            text = "Tick two or three recipes to compare them."
        elif count == 1:
            text = "Tick one more recipe to compare."
        else:
            text = ""
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))

    def _fill_materials(self, recipes, names: list[str]) -> None:
        """The same material list for every recipe, one amount column each."""
        materials = self._cache.as_dict()
        order: list[str] = []
        columns: list[dict[str, str]] = []
        for recipe in recipes:
            cells: dict[str, str] = {}
            for item in recipe.items:
                material = materials.get(item.material_id)
                if material is None or item.amount <= 0:
                    continue
                if material.name not in order:
                    order.append(material.name)
                unit = "%" if item.amount_unit == "percent" else "g"
                cells[material.name] = f"{item.amount:g} {unit}"
            columns.append(cells)

        table = self.materials_table
        table.setColumnCount(len(recipes))
        table.setRowCount(len(order) + 1)
        table.setVerticalHeaderLabels(["Recipe"] + order)
        for column, name in enumerate(names):
            cell = QTableWidgetItem(name)
            cell.setToolTip(name)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            table.setItem(0, column, cell)
        for row, material_name in enumerate(order, start=1):
            for column, cells in enumerate(columns):
                text = cells.get(material_name, NO_RECIPE_PLACEHOLDER)
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                table.setItem(row, column, cell)
        table.setVisible(True)
        self._fit_table_height(table)

    def _show_charts(
        self,
        snaps: list[Optional[RecipeChemSnapshot]],
        rows: Optional[list[tuple[str, ...]]] = None,
    ) -> None:
        for index in range(MAX_RECIPES):
            shown = index < max(MIN_RECIPES, len(snaps))
            self._stull_columns[index].setVisible(shown)
            self._triangle_columns[index].setVisible(shown)
            snap = snaps[index] if index < len(snaps) else None
            self._stull_charts[index].set_position(snap.stull if snap else None)
            self._triangle_charts[index].set_position(snap.tri if snap else None)
            has_value = bool(rows) and index < len(snaps)
            self._stull_captions[index].setText(rows[3][1 + index] if has_value else "")
            self._triangle_captions[index].setText(rows[4][1 + index] if has_value else "")

    def _fit_table_height(self, table: QTableWidget) -> None:
        """Give the table the height its rows need, so the page's scroll bar
        is the only one in view."""
        table.resizeRowsToContents()
        needed = _table_height_needed(table)
        if table.height() != needed:
            table.setFixedHeight(needed)

    def eventFilter(self, watched, event) -> bool:
        """A wheel turn over a chart scrolls the page, like it does elsewhere."""
        if event.type() == QEvent.Type.Wheel:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y())
            return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "recipe_table", None) is not None:
            self._fit_list_height()
        for table in (getattr(self, "table", None), getattr(self, "materials_table", None)):
            if table is not None and table.isVisible():
                self._fit_table_height(table)

    def _refresh(self) -> None:
        """Fill the table and the charts from the recipes whose boxes are on."""
        ids = self._chosen_ids()
        snaps = [self._snapshot_for_recipe_id(recipe_id) for recipe_id in ids]
        if len(ids) < MIN_RECIPES:
            for table in (self.table, self.materials_table):
                table.setRowCount(0)
                table.setColumnCount(0)
                table.setVisible(False)
            self._show_charts([])
            self._show_hint(len(ids))
            return

        names = [self._names.get(recipe_id, "") for recipe_id in ids]
        recipes = [get_recipe(self._conn, recipe_id) for recipe_id in ids]
        self._fill_materials(recipes, names)
        rows = build_comparison_rows(*snaps)
        self.table.setColumnCount(len(ids))
        self.table.setRowCount(len(rows) + 1)
        self.table.setVerticalHeaderLabels(["Recipe"] + [row[0] for row in rows])
        # The recipe names sit in the table's own first row, where they can
        # wrap to the column width. As column headers they were clipped.
        for column, name in enumerate(names):
            cell = QTableWidgetItem(name)
            cell.setToolTip(name)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            self.table.setItem(0, column, cell)
        for line, values in enumerate(rows, start=1):
            for column, text in enumerate(values[1:]):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.table.setItem(line, column, cell)
        self.table.setVisible(True)
        self._fit_table_height(self.table)
        self._show_charts(snaps, rows)
        self._show_hint(len(ids))
