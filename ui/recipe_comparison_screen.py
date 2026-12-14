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
charts sit in their own scroll areas, because three of them are wider than
the tab.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import get_recipe, list_recipes, Material
from ui.materials_cache import MaterialsCache
from ui.recipe_comparison_logic import compute_snapshot, build_comparison_rows, RecipeChemSnapshot
from ui.stull_chart_widget import StullChartWidget
from ui.durability_triangle_widget import DurabilityTriangleWidget

MIN_RECIPES = 2
MAX_RECIPES = 3


def _table_height_needed(table: QTableWidget) -> int:
    """The height that shows every row, with no inner scroll bar."""
    return (
        table.verticalHeader().length()
        + table.horizontalHeader().height()
        + 2 * table.frameWidth()
        + 2
    )


class _ChartRowArea(QScrollArea):
    """A chart row that scrolls sideways instead of making the tab wider.

    The charts keep their own minimum widths; without this, three of them
    would set a minimum width for the whole window."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(0)
        return hint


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
        header = self.recipe_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.recipe_table.itemChanged.connect(self._on_recipe_ticked)
        layout.addWidget(self.recipe_table)

        self.hint_label = QLabel("", body)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.table = QTableWidget(0, 0, body)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # One line per cell: the summary sentences are long, and wrapped into
        # a third of the tab they make every row many lines tall. The full
        # text is in each cell's tooltip, and under each chart.
        self.table.setWordWrap(False)
        # The page already scrolls, so the table grows to its rows instead of
        # showing a second scroll bar.
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVisible(False)
        layout.addWidget(self.table)

        layout.addWidget(QLabel("<b>Stull chart</b>", body))
        (
            stull_area,
            self._stull_columns,
            self._stull_charts,
            self._stull_captions,
        ) = self._chart_row(StullChartWidget, body)
        layout.addWidget(stull_area)

        layout.addWidget(QLabel("<b>Durability triangle</b>", body))
        (
            triangle_area,
            self._triangle_columns,
            self._triangle_charts,
            self._triangle_captions,
        ) = self._chart_row(DurabilityTriangleWidget, body)
        layout.addWidget(triangle_area)

        self.refresh_recipe_list()

    def _chart_row(self, chart_class, parent):
        """One scrolling row of chart columns, three wide."""
        area = _ChartRowArea(parent)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setFixedHeight(320)
        inner = QWidget(area)
        row = QHBoxLayout(inner)
        row.setContentsMargins(0, 0, 0, 0)
        columns, charts, captions = [], [], []
        for _ in range(MAX_RECIPES):
            column = QWidget(inner)
            box = QVBoxLayout(column)
            box.setContentsMargins(0, 0, 0, 0)
            chart = chart_class(column)
            caption = QLabel(column)
            caption.setWordWrap(True)
            box.addWidget(chart)
            box.addWidget(caption)
            row.addWidget(column)
            columns.append(column)
            charts.append(chart)
            captions.append(caption)
        area.setWidget(inner)
        return area, columns, charts, captions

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
                self.recipe_table.setItem(row, 0, tick)
                self.recipe_table.setItem(row, 1, name)
        finally:
            self._filling = False
        self.recipe_table.resizeRowsToContents()
        # Show every row while they fit, then scroll: no tall empty box above
        # a short library.
        self.recipe_table.setFixedHeight(max(90, min(170, _table_height_needed(self.recipe_table))))
        self._refresh()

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

    def _fit_table_height(self) -> None:
        """Give the table the height its rows need, so the page's scroll bar
        is the only one in view."""
        self.table.resizeRowsToContents()
        needed = _table_height_needed(self.table)
        if self.table.height() != needed:
            self.table.setFixedHeight(needed)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "table", None) is not None and self.table.isVisible():
            self._fit_table_height()

    def _refresh(self) -> None:
        """Fill the table and the charts from the recipes whose boxes are on."""
        ids = self._chosen_ids()
        snaps = [self._snapshot_for_recipe_id(recipe_id) for recipe_id in ids]
        if len(ids) < MIN_RECIPES:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.table.setVisible(False)
            self._show_charts([])
            self._show_hint(len(ids))
            return

        rows = build_comparison_rows(*snaps)
        self.table.setColumnCount(len(ids))
        self.table.setRowCount(len(rows))
        self.table.setHorizontalHeaderLabels([self._names.get(recipe_id, "") for recipe_id in ids])
        self.table.setVerticalHeaderLabels([row[0] for row in rows])
        for line, values in enumerate(rows):
            for column, text in enumerate(values[1:]):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.table.setItem(line, column, cell)
        self.table.setVisible(True)
        self._fit_table_height()
        self._show_charts(snaps, rows)
        self._show_hint(len(ids))
