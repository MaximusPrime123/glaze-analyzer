"""
Compare Recipes tab: tick two or three recipes in a list of every saved
recipe and see their chemistry side by side -- a metrics table (Si:Al,
COE, cone estimate, Stull region, durability triangle risk, boron vs.
target) plus a Stull chart and durability triangle for each, reusing the
same widgets/formatters the Chemistry tab uses (ui.recipe_comparison_logic
computes the snapshots through the same core.chemistry functions) so this
can never show a number that disagrees with what you'd see opening either
recipe individually.

The list starts with every box empty on first use. Later visits restore the
ticked recipes and clay bodies from the saved settings, and each tick is
saved at once. Three recipes are the most that can be shown side by side; a
fourth tick is refused and the hint says why. The table wraps its text
instead of eliding it, and the charts sit two to a row so a third one is
below the first, never off the side of the tab.

A second tick list compares clay bodies, just under the glaze table. A clay
body holds no materials, so it shows the figures you typed on the Clay
Bodies tab -- cone range, COE and notes -- side by side instead.

Under the clay body table, a second table crosses each ticked recipe with
each ticked body: the estimated glaze COE against the body's COE, and the
crazing or shivering risk that follows. It calls the same check the
Chemistry tab's "Compare to clay body" picker calls.

Under the predicted numbers, five rows report each recipe's last firing:
its date, the cone it reached, the clay body it was fired on, the surface
result and any defects. The firing data is the same the Recipe Log reads.

A batch weight field, set to 1000 g, scales each percent amount in the
materials table to the grams to weigh. The page still shows the typed
amount; the exported sheet shows both, for example "40 % = 400 g".

**Export…** saves every table on show -- glaze materials, the prediction and
last firing, the clay bodies and the glaze fit -- as a PDF or a printable
page, so the comparison can go to the bench or to a class. It also puts a
Stull chart and a durability triangle for each recipe under the tables,
drawn by the same chart widgets and embedded as images.
"""

from __future__ import annotations

import base64
from datetime import date
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.export import ComparisonChart, ComparisonTable, comparison_sheet_html
from core.models import (
    FiringTest,
    get_clay_body,
    get_recipe,
    list_clay_bodies,
    list_firing_tests,
    list_recipes,
    Material,
)
from core.recipe_files import data_dir
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.pdf_export import write_pdf
from ui.pdf_preview import show_preview
from ui.settings import MAX_COMPARISON_IDS, AppSettings
from ui.recipe_editor_logic import row_weight_grams
from ui.recipe_comparison_logic import (
    NO_RECIPE_PLACEHOLDER,
    RecipeChemSnapshot,
    build_clay_body_rows,
    build_comparison_rows,
    build_firing_rows,
    build_fit_rows,
    compute_snapshot,
)
from ui.stull_chart_widget import StullChartWidget
from ui.durability_triangle_widget import DurabilityTriangleWidget

MIN_RECIPES = 2
MAX_RECIPES = MAX_COMPARISON_IDS
DEFAULT_BATCH_WEIGHT_G = 1000.0
# Chart pictures are drawn twice the size they print, so the points stay
# sharp in a PDF; the sheet shows each at 240 x 220.
CHART_RENDER_WIDTH = 480
CHART_RENDER_HEIGHT = 440


def _grams_text(value: float) -> str:
    """Grams with no more than two decimals and a thousands comma."""
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{text} g"


def _chart_data_uri(chart_class, position) -> str:
    """One chart drawn to a PNG, as a data URI for the printable sheet.

    The chart is painted by its own widget, so the picture on the sheet
    matches the chart on the screen. A missing position draws the widget's
    own "No data" chart.
    """
    widget = chart_class()
    try:
        widget.resize(CHART_RENDER_WIDTH, CHART_RENDER_HEIGHT)
        widget.set_position(position)
        image = QImage(
            CHART_RENDER_WIDTH, CHART_RENDER_HEIGHT, QImage.Format.Format_ARGB32
        )
        image.fill(QColor("white"))
        widget.render(image)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        encoded = base64.b64encode(bytes(buffer.data())).decode("ascii")
    finally:
        widget.close()
        widget.deleteLater()
    return f"data:image/png;base64,{encoded}"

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
    def __init__(
        self,
        conn,
        cache: MaterialsCache,
        parent: Optional[QWidget] = None,
        settings: Optional[AppSettings] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        # No settings means the ticks live only on this page (used by tests).
        self._settings = settings
        self._saved_recipe_ids: Optional[list[int]] = (
            settings.comparison_recipe_ids() if settings is not None else None
        )
        self._saved_clay_body_ids: Optional[list[int]] = (
            settings.comparison_clay_body_ids() if settings is not None else None
        )
        self._names: dict[int, str] = {}
        # True while a tick list is being filled: a box set there is not a tick.
        self._filling = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget(self)
        self.setWidget(body)

        layout = QVBoxLayout(body)
        # The heading wraps and the button is short, so this row never needs
        # more width than the narrowest tab and never forces a sideways scroll.
        title_row = QHBoxLayout()
        title = QLabel("<b>Tick two or three recipes</b>", body)
        title.setWordWrap(True)
        title_row.addWidget(title)
        title_row.addStretch(1)
        self.export_status = QLabel("", body)
        self.export_status.setStyleSheet("color: #666;")
        self.export_status.setWordWrap(True)
        title_row.addWidget(self.export_status)
        self.export_button = QPushButton("Export…", body)
        self.export_button.setToolTip(
            "Save these tables and charts as a PDF or a printable page for the bench"
        )
        self.export_button.clicked.connect(self.export_comparison)
        title_row.addWidget(self.export_button)
        layout.addLayout(title_row)

        batch_row = QHBoxLayout()
        batch_row.addWidget(QLabel("Batch weight (g)", body))
        self.batch_weight_spin = QDoubleSpinBox(body)
        self.batch_weight_spin.setRange(0.0, 1_000_000.0)
        self.batch_weight_spin.setDecimals(1)
        self.batch_weight_spin.setValue(DEFAULT_BATCH_WEIGHT_G)
        self.batch_weight_spin.setAccessibleName("Batch weight in grams")
        self.batch_weight_spin.setToolTip(
            "The exported sheet shows the grams to weigh for this batch"
        )
        self.batch_weight_spin.valueChanged.connect(self._on_batch_weight_changed)
        batch_row.addWidget(self.batch_weight_spin)
        self.batch_weight_hint = QLabel(
            "The exported sheet shows grams to weigh for this batch.", body
        )
        self.batch_weight_hint.setWordWrap(True)
        self.batch_weight_hint.setStyleSheet("color: #666;")
        batch_row.addWidget(self.batch_weight_hint)
        batch_row.addStretch(1)
        layout.addLayout(batch_row)

        self.recipe_table = self._make_tick_list("Recipe", body)
        self.recipe_table.setAccessibleName("Recipes to tick for comparison")
        self.recipe_table.itemChanged.connect(self._on_recipe_ticked)
        layout.addWidget(self.recipe_table)

        self.hint_label = QLabel("", body)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.materials_label = QLabel("<b>Glaze materials</b>", body)
        self.materials_label.setVisible(False)
        layout.addWidget(self.materials_label)
        self.materials_table = QTableWidget(0, 0, body)
        self.materials_table.setAccessibleName(
            "Glaze materials for the ticked recipes"
        )
        self.materials_table.horizontalHeader().setVisible(False)
        self.materials_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.materials_table.setWordWrap(True)
        self.materials_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.materials_table.setVisible(False)
        layout.addWidget(self.materials_table)

        self.table = QTableWidget(0, 0, body)
        self.table.setAccessibleName(
            "Predictions and last firing for the ticked recipes"
        )
        self.table.horizontalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # Wrap, never elide: the recipe names and the summary sentences must
        # be readable, and the page already scrolls down.
        self.table.setWordWrap(True)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVisible(False)
        layout.addWidget(self.table)

        self.clay_body_label = QLabel("<b>Clay bodies</b>", body)
        layout.addWidget(self.clay_body_label)
        self.clay_body_list = self._make_tick_list("Clay body", body)
        self.clay_body_list.setAccessibleName("Clay bodies to tick for comparison")
        self.clay_body_list.itemChanged.connect(self._on_clay_body_ticked)
        layout.addWidget(self.clay_body_list)
        # Always on show, so the refusal message swaps the text in place
        # instead of pushing the table below it down.
        self.clay_body_hint = QLabel("", body)
        self.clay_body_hint.setWordWrap(True)
        layout.addWidget(self.clay_body_hint)

        self.clay_body_table = QTableWidget(0, 0, body)
        self.clay_body_table.setAccessibleName("Figures for the ticked clay bodies")
        self.clay_body_table.horizontalHeader().setVisible(False)
        self.clay_body_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.clay_body_table.setWordWrap(True)
        self.clay_body_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.clay_body_table.setVisible(False)
        layout.addWidget(self.clay_body_table)

        self.fit_label = QLabel("<b>Glaze fit on each clay body</b>", body)
        self.fit_label.setVisible(False)
        layout.addWidget(self.fit_label)
        self.fit_table = QTableWidget(0, 0, body)
        self.fit_table.setAccessibleName("Glaze fit on each clay body")
        self.fit_table.horizontalHeader().setVisible(False)
        self.fit_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.fit_table.setWordWrap(True)
        self.fit_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.fit_table.setVisible(False)
        layout.addWidget(self.fit_table)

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

        self.refresh_clay_body_list()
        self.refresh_recipe_list()

    @staticmethod
    def _stretch_columns(table: QTableWidget) -> None:
        """Share the table's width between its columns, so no blank strip is
        left at the right edge and every recipe gets the same room."""
        header = table.horizontalHeader()
        for column in range(table.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)

    def _make_tick_list(self, name_header: str, parent) -> QTableWidget:
        """A tick list: one box and one name per line, nothing editable.

        The name is also the tooltip, so a very long name is elided in the
        list but still readable on hover."""
        table = QTableWidget(0, 2, parent)
        table.setHorizontalHeaderLabels(["Compare", name_header])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        table.verticalHeader().setVisible(False)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        return table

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
        recipes = list_recipes(self._conn)
        self._names = {recipe.id: recipe.name for recipe in recipes}
        saved = self._saved_recipe_ids
        self._saved_recipe_ids = None
        self._fill_tick_list(
            self.recipe_table, recipes, "recipe", saved_ids=saved
        )
        self._fit_list_height(self.recipe_table)
        self._save_recipe_ticks()
        self._refresh()

    def refresh_clay_body_list(self) -> None:
        """Fill the clay body list, keeping the ticks.

        Called after a clay body is added, edited or deleted on the Clay
        Bodies tab (main_window.py wires this up).
        """
        bodies = list_clay_bodies(self._conn)
        saved = self._saved_clay_body_ids
        self._saved_clay_body_ids = None
        self._fill_tick_list(
            self.clay_body_list, bodies, "clay body", saved_ids=saved
        )
        self._save_clay_body_ticks()
        # With no clay bodies saved, the whole section stays out of the way.
        for widget in (self.clay_body_label, self.clay_body_list, self.clay_body_hint):
            widget.setVisible(bool(bodies))
        self._show_clay_body_hint()
        self._fit_clay_body_hint()
        self._fit_list_height(self.clay_body_list)
        self._refresh_clay_bodies()

    def _show_clay_body_hint(self, over_limit: bool = False) -> None:
        """Say the limit up front, and repeat it when a fourth tick is refused."""
        self.clay_body_hint.setText(
            "Three clay bodies are the most you can compare. Untick one first."
            if over_limit
            else "Tick up to three clay bodies to compare them."
        )

    def _fit_clay_body_hint(self) -> None:
        """Hold enough lines for the longer hint text, so swapping the text
        on a refused fourth tick never moves the table below it down."""
        width = self.clay_body_hint.width()
        if width <= 0:
            width = self.viewport().width()
        metrics = self.clay_body_hint.fontMetrics()
        needed = max(
            metrics.boundingRect(
                QRect(0, 0, width, 10000), Qt.TextFlag.TextWordWrap, text
            ).height()
            for text in (
                "Tick up to three clay bodies to compare them.",
                "Three clay bodies are the most you can compare. Untick one first.",
            )
        )
        self.clay_body_hint.setFixedHeight(needed + 4)

    def _fill_tick_list(
        self,
        table: QTableWidget,
        entries,
        kind: str,
        saved_ids: Optional[list[int]] = None,
    ) -> None:
        """One tickable line per entry, keeping the boxes that are already on.

        `saved_ids` is passed only on the first fill, so a saved choice comes
        back. Later fills keep the boxes as they are now.
        """
        chosen = (
            set(saved_ids)
            if saved_ids is not None
            else set(self._chosen_ids(table))
        )
        self._filling = True
        try:
            table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                tick = QTableWidgetItem("")
                tick.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                tick.setCheckState(
                    Qt.CheckState.Checked
                    if entry.id in chosen
                    else Qt.CheckState.Unchecked
                )
                tick.setToolTip(f"Tick this {kind} to compare it")
                name = QTableWidgetItem(entry.name)
                name.setData(Qt.ItemDataRole.UserRole, entry.id)
                name.setToolTip(entry.name)
                table.setItem(row, 0, tick)
                table.setItem(row, 1, name)
        finally:
            self._filling = False

    def _fit_list_height(self, table: QTableWidget) -> None:
        """Show every row while they fit, then scroll: no tall empty box above
        a short list. Runs again on a resize, when the header and the rows
        have their real heights."""
        table.resizeRowsToContents()
        table.setFixedHeight(max(90, min(170, _table_height_needed(table))))

    def _table_snapshot(
        self, table: QTableWidget, title: str
    ) -> Optional[ComparisonTable]:
        """One table as it is showing, for the printed sheet.

        A cell's tooltip is used when it says more than the cell itself: the
        glaze fit cells keep both COE numbers there, and the sheet should
        carry them.
        """
        if not table.isVisible() or table.columnCount() == 0 or table.rowCount() < 2:
            return None
        columns = [
            table.item(0, column).text() for column in range(table.columnCount())
        ]
        rows: list[tuple[str, ...]] = []
        for row in range(1, table.rowCount()):
            label = table.verticalHeaderItem(row)
            cells = []
            for column in range(table.columnCount()):
                item = table.item(row, column)
                text = item.text() if item is not None else ""
                detail = item.toolTip() if item is not None else ""
                cells.append(detail if detail and detail != text else text)
            rows.append((label.text() if label is not None else "", *cells))
        return ComparisonTable(title=title, columns=columns, rows=rows)

    def batch_weight_grams(self) -> float:
        """The batch weight the exported sheet scales its grams to."""
        return float(self.batch_weight_spin.value())

    def _on_batch_weight_changed(self) -> None:
        """Refill the materials table with the new grams in its tooltips."""
        ids = self._chosen_ids(self.recipe_table)
        if len(ids) < MIN_RECIPES:
            return
        names = [self._names.get(recipe_id, "") for recipe_id in ids]
        recipes = [get_recipe(self._conn, recipe_id) for recipe_id in ids]
        self._fill_materials(recipes, names)

    def _comparison_charts(self) -> list[ComparisonChart]:
        """A Stull chart and a durability triangle for each ticked recipe.

        The pictures come from the same widgets the page shows, and each
        caption is the same summary the prediction table carries.
        """
        ids = self._chosen_ids(self.recipe_table)
        if len(ids) < MIN_RECIPES:
            return []
        names = [self._names.get(recipe_id, "") for recipe_id in ids]
        snaps = [self._snapshot_for_recipe_id(recipe_id) for recipe_id in ids]
        rows = build_comparison_rows(*snaps)
        return [
            ComparisonChart(
                title="Stull chart",
                columns=names,
                images=[
                    (
                        _chart_data_uri(
                            StullChartWidget, snap.stull if snap else None
                        ),
                        rows[3][1 + index],
                    )
                    for index, snap in enumerate(snaps)
                ],
            ),
            ComparisonChart(
                title="Durability triangle",
                columns=names,
                images=[
                    (
                        _chart_data_uri(
                            DurabilityTriangleWidget, snap.tri if snap else None
                        ),
                        rows[4][1 + index],
                    )
                    for index, snap in enumerate(snaps)
                ],
            ),
        ]

    def comparison_html(self) -> str:
        """The page as a printable sheet: every table that is on show, then
        a Stull chart and a durability triangle for each ticked recipe."""
        tables = [
            snapshot
            for snapshot in (
                self._table_snapshot(self.materials_table, "Glaze materials"),
                self._table_snapshot(self.table, "Prediction and last firing"),
                self._table_snapshot(self.clay_body_table, "Clay bodies"),
                self._table_snapshot(self.fit_table, "Glaze fit on each clay body"),
            )
            if snapshot is not None
        ]
        recipes = len(self._chosen_ids(self.recipe_table))
        bodies = len(self._chosen_ids(self.clay_body_list))
        subtitle = f"{recipes} recipes"
        if bodies:
            subtitle += f" and {bodies} clay bod{'y' if bodies == 1 else 'ies'}"
        batch = self.batch_weight_grams()
        if batch > 0:
            subtitle += f" \u00b7 scaled to {_grams_text(batch)}"
        return comparison_sheet_html(
            tables, subtitle=subtitle, charts=self._comparison_charts()
        )

    def export_comparison(self) -> None:
        """Save the comparison as a PDF or a printable page."""
        if len(self._chosen_ids(self.recipe_table)) < MIN_RECIPES:
            QMessageBox.information(
                self, "Nothing to export", "Tick two or three recipes to compare first."
            )
            return
        suggested = data_dir(self._conn) / f"comparison {date.today().isoformat()}.pdf"
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export comparison",
            str(suggested),
            "PDF (*.pdf);;Printable page (*.html)",
        )
        if not chosen:
            return
        page = self.comparison_html()
        wants_pdf = str(chosen).lower().endswith(".pdf") or "pdf" in (
            selected_filter or ""
        ).lower()
        try:
            if wants_pdf:
                write_pdf(
                    page,
                    chosen,
                    landscape=True,
                    footer="Glaze comparison",
                    title="Glaze comparison",
                )
                show_preview(self, chosen, "Comparison preview")
            else:
                Path(chosen).write_text(page, encoding="utf-8")
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't write the comparison", exc)
            return
        self.export_status.setText(f"Saved {Path(chosen).name}")

    def refresh(self) -> None:
        """Rebuild the comparison from the current ticks.

        Called when a firing test is added, edited or deleted elsewhere, so
        the outcome rows stay true without needing a new tick.
        """
        self._refresh()

    def _last_firing(self, recipe_id: int) -> Optional[FiringTest]:
        """The recipe's most recent firing test, or None (same order as the
        Recipe Log reads)."""
        firings = list_firing_tests(self._conn, recipe_id)
        return firings[0] if firings else None

    def _chosen_ids(self, table: QTableWidget) -> list[int]:
        """The entries whose boxes are ticked, in list order."""
        chosen: list[int] = []
        for row in range(table.rowCount()):
            tick = table.item(row, 0)
            name = table.item(row, 1)
            if tick is None or name is None:
                continue
            if tick.checkState() == Qt.CheckState.Checked:
                chosen.append(name.data(Qt.ItemDataRole.UserRole))
        return chosen

    def _tick_ignored(
        self,
        item: QTableWidgetItem,
        table: QTableWidget,
        hint: QLabel,
        over_limit: str,
    ) -> bool:
        """True when this box change is not a usable tick.

        That covers a list being filled, a name cell, and a fourth tick: three
        columns are the most the page shows, so a fourth box is switched back
        off and the hint says how to swap one out.
        """
        if self._filling or item is None or item.column() != 0:
            return True
        if item.checkState() != Qt.CheckState.Checked:
            return False
        if len(self._chosen_ids(table)) <= MAX_RECIPES:
            return False
        self._filling = True
        item.setCheckState(Qt.CheckState.Unchecked)
        self._filling = False
        hint.setText(over_limit)
        hint.setVisible(True)
        return True

    def _save_recipe_ticks(self) -> None:
        """Remember the ticked recipes for the next visit."""
        if self._settings is not None:
            self._settings.set_comparison_recipe_ids(
                self._chosen_ids(self.recipe_table)
            )

    def _save_clay_body_ticks(self) -> None:
        """Remember the ticked clay bodies for the next visit."""
        if self._settings is not None:
            self._settings.set_comparison_clay_body_ids(
                self._chosen_ids(self.clay_body_list)
            )

    def _on_recipe_ticked(self, item: QTableWidgetItem) -> None:
        ignored = self._tick_ignored(
            item,
            self.recipe_table,
            self.hint_label,
            "Three recipes are the most you can compare. Untick one first.",
        )
        if not ignored:
            self._save_recipe_ticks()
            self._refresh()

    def _on_clay_body_ticked(self, item: QTableWidgetItem) -> None:
        ignored = self._tick_ignored(
            item,
            self.clay_body_list,
            self.clay_body_hint,
            "Three clay bodies are the most you can compare. Untick one first.",
        )
        if ignored:
            return
        self._save_clay_body_ticks()
        self._show_clay_body_hint()
        self._refresh_clay_bodies()

    def _refresh_clay_bodies(self) -> None:
        """Fill the clay body table from the bodies whose boxes are on."""
        bodies = [
            body
            for body in (
                get_clay_body(self._conn, clay_body_id)
                for clay_body_id in self._chosen_ids(self.clay_body_list)
            )
            if body is not None
        ]
        table = self.clay_body_table
        if not bodies:
            table.setRowCount(0)
            table.setColumnCount(0)
            table.setVisible(False)
            self._refresh_fit()
            return
        rows = build_clay_body_rows(*bodies)
        table.setColumnCount(len(bodies))
        self._stretch_columns(table)
        table.setRowCount(len(rows) + 1)
        table.setVerticalHeaderLabels(["Clay body"] + [row[0] for row in rows])
        # Bold, so the row of body names reads as the table's heading.
        name_font = table.font()
        name_font.setBold(True)
        for column, body in enumerate(bodies):
            cell = QTableWidgetItem(body.name)
            cell.setToolTip(body.name)
            cell.setFont(name_font)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            table.setItem(0, column, cell)
        for line, values in enumerate(rows, start=1):
            for column, text in enumerate(values[1:]):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                table.setItem(line, column, cell)
        table.setVisible(True)
        self._fit_table_height(table)
        self._refresh_fit()

    def _refresh_fit(self) -> None:
        """Cross each ticked recipe with each ticked clay body.

        Needs two recipes and one body to say anything, so it stays out of
        the way until then.
        """
        ids = self._chosen_ids(self.recipe_table)
        bodies = [
            body
            for body in (
                get_clay_body(self._conn, clay_body_id)
                for clay_body_id in self._chosen_ids(self.clay_body_list)
            )
            if body is not None
        ]
        table = self.fit_table
        if len(ids) < MIN_RECIPES or not bodies:
            table.setRowCount(0)
            table.setColumnCount(0)
            table.setVisible(False)
            self.fit_label.setVisible(False)
            return

        rows = build_fit_rows(
            bodies, *(self._snapshot_for_recipe_id(recipe_id) for recipe_id in ids)
        )
        table.setColumnCount(len(ids))
        self._stretch_columns(table)
        table.setRowCount(len(rows) + 1)
        table.setVerticalHeaderLabels(["Recipe"] + [name for name, _ in rows])
        for column, recipe_id in enumerate(ids):
            name = self._names.get(recipe_id, "")
            cell = QTableWidgetItem(name)
            cell.setToolTip(name)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            table.setItem(0, column, cell)
        for line, (_, verdicts) in enumerate(rows, start=1):
            for column, verdict in enumerate(verdicts):
                cell = QTableWidgetItem(verdict.text)
                cell.setToolTip(verdict.detail)
                table.setItem(line, column, cell)
        table.setVisible(True)
        self.fit_label.setVisible(True)
        self._fit_table_height(table)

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
        """The same material list for every recipe, one amount column each.

        Each cell's tooltip adds the grams to weigh for the batch weight, so
        the exported sheet can carry both the typed amount and the grams.
        A recipe entered in grams already shows its weight, so it gets no
        extra figure.
        """
        materials = self._cache.as_dict()
        batch = self.batch_weight_grams()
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
                is_percent = item.amount_unit == "percent"
                unit = "%" if is_percent else "g"
                text = f"{item.amount:g} {unit}"
                if is_percent and batch > 0:
                    grams = row_weight_grams(item.amount, item.amount_unit, batch)
                    cells[material.name] = f"{text} = {_grams_text(grams)}"
                else:
                    cells[material.name] = text
            columns.append(cells)

        table = self.materials_table
        table.setColumnCount(len(recipes))
        self._stretch_columns(table)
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
                cell = QTableWidgetItem(text.split(" = ")[0])
                cell.setToolTip(text)
                table.setItem(row, column, cell)
        table.setVisible(True)
        self.materials_label.setVisible(True)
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
        is the only one in view. Move the pages below it into place at once,
        so a later tick that changes no height cannot shift them."""
        table.resizeRowsToContents()
        needed = _table_height_needed(table)
        if table.height() != needed:
            table.setFixedHeight(needed)
            body_layout = self.widget().layout()
            if body_layout is not None:
                body_layout.activate()

    def eventFilter(self, watched, event) -> bool:
        """A wheel turn over a chart scrolls the page, like it does elsewhere."""
        if event.type() == QEvent.Type.Wheel:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y())
            return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_clay_body_hint()
        for tick_list in (getattr(self, "recipe_table", None), getattr(self, "clay_body_list", None)):
            if tick_list is not None:
                self._fit_list_height(tick_list)
        for table in (
            getattr(self, "table", None),
            getattr(self, "materials_table", None),
            getattr(self, "clay_body_table", None),
            getattr(self, "fit_table", None),
        ):
            if table is not None and table.isVisible():
                self._fit_table_height(table)
        # Put the pages below the tables in their new places now, so a later
        # tick that changes nothing tall does not shift them.
        body_layout = self.widget().layout()
        if body_layout is not None:
            body_layout.activate()

    def _refresh(self) -> None:
        """Fill the table and the charts from the recipes whose boxes are on."""
        self._refresh_fit()
        ids = self._chosen_ids(self.recipe_table)
        snaps = [self._snapshot_for_recipe_id(recipe_id) for recipe_id in ids]
        if len(ids) < MIN_RECIPES:
            for table in (self.table, self.materials_table):
                table.setRowCount(0)
                table.setColumnCount(0)
                table.setVisible(False)
            self.materials_label.setVisible(False)
            self._show_charts([])
            self._show_hint(len(ids))
            return

        names = [self._names.get(recipe_id, "") for recipe_id in ids]
        recipes = [get_recipe(self._conn, recipe_id) for recipe_id in ids]
        self._fill_materials(recipes, names)
        rows = build_comparison_rows(*snaps) + build_firing_rows(
            *(self._last_firing(recipe_id) for recipe_id in ids),
            body_names={body.id: body.name for body in list_clay_bodies(self._conn)},
        )
        self.table.setColumnCount(len(ids))
        self._stretch_columns(self.table)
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
