"""
Bench mode: a large-type weigh-out screen for standing at the scale.

The recipe editor is built for entering and adjusting a recipe -- dense
tables, small spin boxes, a chemistry readout. That is the wrong surface at
the bench, where the job is "weigh 500 g of this, tick it off, weigh the next
thing" with wet hands and a bucket in the way. This dialog is a separate,
read-only view of the same rows: one line per material, large type, a tick per
row and a running progress line.

It owns no database connection and takes no core.models objects -- it is
handed `RowState` rows and the recipe's batch weight, exactly what
`RecipeEditor.row_states()` and `RecipeEditor.target_batch_weight_grams()`
return. That keeps it a pure view (nothing here can change a recipe) and lets
the whole thing be driven headlessly in a test.

Weights come from ui.recipe_editor_logic.row_weight_grams, the same function
the editor's own "Weight (g)" column uses, so the number on this screen can
never disagree with the number in the table.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.hazards import flag_materials, hazards_present
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    target_sg_limit_note,
    water_to_add_for_target_sg,
)
from ui.recipe_editor_logic import GRAMS, RowState, row_weight_grams
from ui.table_cells import compact_table, tooltip_cells

COL_TICK = 0
COL_MATERIAL = 1
COL_WEIGHT = 2

NAME_POINT_SIZE = 20
WEIGHT_POINT_SIZE = 24
TICK_POINT_SIZE = 22


def format_grams_value(grams: float) -> str:
    """A weight with no unit suffix, rounded the way a scale reads.

    Whole grams whenever the value is effectively whole (the usual case for a
    weighed batch), one decimal below that so a small colorant addition like
    0.8 g does not disappear. Plain ASCII digits only -- no dashes of any kind
    -- so it reads cleanly in a large font on a shop screen.
    """
    if abs(grams - round(grams)) < 0.005:
        return f"{int(round(grams))}"
    return f"{grams:.1f}"


def format_grams(grams: float) -> str:
    """`format_grams_value` with the unit, for the per-row weight column."""
    return f"{format_grams_value(grams)} g"


@dataclass
class _DisplayRow:
    row_state: RowState
    weight_g: float
    table_row: int
    weighed: bool = False


class _BenchTable(QTableWidget):
    """The table, with the bench keyboard shortcuts.

    Space/Enter toggles the highlighted row, R resets, and Up/Down keep Qt's
    normal row navigation. The shortcuts live on the table rather than the
    dialog so they cannot fire while one of the dialog's buttons has focus.
    """

    toggleCurrent = Signal(int)
    resetRequested = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        key = event.key()
        if key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            row = self.currentRow()
            if row >= 0:
                self.toggleCurrent.emit(row)
            event.accept()
            return
        if key == Qt.Key.Key_R:
            self.resetRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class BenchModeDialog(QDialog):
    """Large-type weigh-out view over a recipe's rows.

    Construct with the values the editor already exposes:

        BenchModeDialog(
            recipe_name=editor.name_edit.text(),
            cone=editor.target_cone_edit.text(),
            rows=editor.row_states(),
            amount_unit=editor.amount_unit,
            batch_weight_g=editor.target_batch_weight_grams(),
            target_sg=bucket_sg_or_none,
            dry_material_sg=recipe.dry_material_sg,
            bucket_label="mixed 2026-12-28 · 1,000 g batch · target SG 1.5",
        )

    `target_sg` is the SG the water row is estimated for; None uses
    DEFAULT_TARGET_SG (the same 1.45 the batch-from-volume dialog starts on).
    `dry_material_sg` is the recipe's saved dry-material SG; None uses the
    average DEFAULT_DRY_MATERIAL_SG, as the bench sheet does. `bucket_label`
    is the chosen bucket's mix date, batch and SG value with its source; it
    is shown under the header when the bucket's SG sets the estimate.

    Rows with no amount or no name are skipped: there is nothing to weigh, and
    a row of zeroes would only pad the tick count.
    """

    def __init__(
        self,
        recipe_name: str,
        cone: str,
        rows: list[RowState],
        amount_unit: str,
        batch_weight_g: float,
        target_sg: Optional[float] = None,
        dry_material_sg: Optional[float] = None,
        bucket_label: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Bench mode: {recipe_name.strip() or 'Untitled recipe'}")
        self.setMinimumSize(760, 620)

        self._amount_unit = amount_unit
        self._batch_weight_g = float(batch_weight_g or 0.0)
        self._target_sg = float(target_sg) if target_sg is not None else DEFAULT_TARGET_SG
        self._dry_from_recipe = dry_material_sg is not None
        self._dry_material_sg = (
            float(dry_material_sg) if dry_material_sg is not None else DEFAULT_DRY_MATERIAL_SG
        )
        self._display: list[_DisplayRow] = []
        self._divider_row: Optional[int] = None

        base_rows = [row for row in rows if not row.is_addition]
        addition_rows = [row for row in rows if row.is_addition]

        header = QLabel(self)
        title = recipe_name.strip() or "Untitled recipe"
        detail = f"Cone {cone.strip()}" if cone.strip() else "No target cone"
        header.setText(f"<div style='font-size:26pt; font-weight:600'>{_escape(title)}</div>"
                       f"<div style='font-size:14pt; color:#555'>{_escape(detail)}"
                       f"  ·  batch {format_grams(self._batch_weight_g) if amount_unit != GRAMS else 'as entered'}</div>")

        self.bucket_label = QLabel(self)
        self.bucket_label.setAccessibleName("Bucket for water estimate")
        self.bucket_label.setAccessibleDescription(
            "The bucket used for the Water to add estimate."
        )
        self.bucket_label.setStyleSheet("font-size:12pt; color:#555;")
        self.bucket_label.setWordWrap(True)
        if bucket_label:
            self.bucket_label.setText(f"Bucket: {_escape(bucket_label)}")
        else:
            self.bucket_label.setVisible(False)

        self.progress_label = QLabel(self)
        self.progress_label.setStyleSheet("font-size:18pt; font-weight:600; color:#123;")
        self.progress_label.setMinimumHeight(38)
        self.progress_label.setAccessibleName("Weighing progress")
        self.progress_label.setAccessibleDescription(
            "How many materials are ticked and how many grams are weighed so far."
        )

        self.table = _BenchTable(0, 3, self)
        self.table.setHorizontalHeaderLabels(["", "Material", "Weigh"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.horizontalHeader().setSectionResizeMode(COL_TICK, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(COL_WEIGHT, QHeaderView.ResizeMode.Fixed)
        # The name takes the width; a long name elides rather than wrapping
        # into a second line, which would push the next material down.
        compact_table(self.table, stretch_columns=(COL_MATERIAL,))
        self.table.setColumnWidth(COL_TICK, 64)
        self.table.setColumnWidth(COL_WEIGHT, 190)
        self.table.toggleCurrent.connect(self._on_toggle_table_row)
        self.table.resetRequested.connect(self.reset)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.setAccessibleName("Weigh-out materials")
        self.table.setAccessibleDescription(
            "One row per material with its weight, then water to add (not ticked). "
            "Space or Enter ticks the highlighted row; R resets every tick."
        )

        self.water_note = QLabel(self)
        self.water_note.setWordWrap(True)
        self.water_note.setStyleSheet("font-size:11pt; color:#555;")
        self.water_note.setVisible(False)

        # Hazard flags stand beside the weigh-out, not in a menu: this screen
        # exists to stand at the scale, and the warning is for that moment.
        self.hazard_label = QLabel(self)
        self.hazard_label.setWordWrap(True)
        self.hazard_label.setStyleSheet(
            "font-size:11pt; color:#7a3d00; background:#fff4e6; "
            "border-radius:4px; padding:6px;"
        )
        self.hazard_label.setAccessibleName("Hazard warnings")
        shown = hazards_present(
            flag_materials(row.material_name for row in rows if row.amount > 0)
        )
        if shown:
            lines = [f"<b>Hazards: {_escape(', '.join(h.label for h in shown))}.</b>"]
            lines.extend(_escape(h.care) for h in shown)
            self.hazard_label.setText("<br>".join(lines))
        else:
            self.hazard_label.setText("")
            self.hazard_label.setVisible(False)

        next_btn = QPushButton("&Next unweighed", self)
        next_btn.setMinimumHeight(40)
        next_btn.clicked.connect(self.next_unweighed)
        next_btn.setAccessibleName("Next unweighed material")
        next_btn.setDefault(True)
        reset_btn = QPushButton("&Reset", self)
        reset_btn.setMinimumHeight(40)
        reset_btn.clicked.connect(self.reset)
        reset_btn.setAccessibleName("Reset all ticks")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(next_btn)
        button_row.addWidget(reset_btn)
        button_row.addStretch(1)
        button_row.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(header)
        layout.addWidget(self.bucket_label)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self.water_note)
        layout.addWidget(self.hazard_label)
        layout.addLayout(button_row)

        self._populate(base_rows, addition_rows)
        tooltip_cells(self.table)
        self._refresh_progress()
        if self.table.rowCount():
            self.table.setCurrentCell(self._first_selectable_row(), COL_MATERIAL)

        # The table is where the work happens, so it takes focus; keyboard users
        # move from it to the two actions and then the Close button.
        self.setTabOrder(self.table, next_btn)
        self.setTabOrder(next_btn, reset_btn)
        self.table.setFocus()

    # -- building -------------------------------------------------------------

    def _populate(self, base_rows: list[RowState], addition_rows: list[RowState]) -> None:
        usable_base = [row for row in base_rows if self._usable(row)]
        usable_additions = [row for row in addition_rows if self._usable(row)]
        for row in usable_base:
            self._add_material_row(row)
        # The divider only earns its place when there is a section on both
        # sides of it to separate.
        if usable_base and usable_additions:
            self._add_divider()
        for row in usable_additions:
            self._add_material_row(row)
        self._add_water_row()

    def _add_water_row(self) -> None:
        dry_batch_g = self.total_grams()
        water_g = water_to_add_for_target_sg(
            dry_batch_g, self._target_sg, self._dry_material_sg
        )
        if water_g is None:
            limit_note = target_sg_limit_note(self._target_sg, self._dry_material_sg)
            if dry_batch_g > 0 and limit_note is not None:
                self.water_note.setText(limit_note)
                self.water_note.setVisible(True)
            return
        table_row = self.table.rowCount()
        self.table.insertRow(table_row)
        self.table.setRowHeight(table_row, 58)

        # Enabled (so it paints like the dry weights) but not selectable, so
        # arrow keys and Space never land on it and it stays out of the ticks.
        name_item = QTableWidgetItem("Water to add")
        name_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        name_item.setFont(QFont("Segoe UI", NAME_POINT_SIZE))
        self.table.setItem(table_row, COL_MATERIAL, name_item)

        weight_item = QTableWidgetItem(format_grams(water_g))
        weight_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        weight_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        weight_item.setFont(QFont("Segoe UI", WEIGHT_POINT_SIZE))
        self.table.setItem(table_row, COL_WEIGHT, weight_item)

        if self._dry_from_recipe:
            dry_source = f"this recipe's dry-material SG of {self._dry_material_sg:g}"
        else:
            dry_source = f"an average dry-material SG of {self._dry_material_sg:g}"
        self.water_note.setText(
            f"Water to add is an estimate for SG {self._target_sg:g} at {dry_source}; "
            "1 g = 1 mL. Confirm with a weighed sample once mixed."
        )
        self.water_note.setVisible(True)

    @staticmethod
    def _usable(row: RowState) -> bool:
        return row.amount > 0 and bool(row.material_name.strip())

    def _add_material_row(self, row: RowState) -> None:
        table_row = self.table.rowCount()
        self.table.insertRow(table_row)
        self.table.setRowHeight(table_row, 58)
        weight_g = row_weight_grams(row.amount, self._amount_unit, self._batch_weight_g)

        tick_item = QTableWidgetItem("")
        tick_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        tick_item.setFont(QFont("Segoe UI", TICK_POINT_SIZE))
        self.table.setItem(table_row, COL_TICK, tick_item)

        name_item = QTableWidgetItem(row.material_name.strip())
        name_item.setFont(QFont("Segoe UI", NAME_POINT_SIZE))
        self.table.setItem(table_row, COL_MATERIAL, name_item)

        weight_item = QTableWidgetItem(format_grams(weight_g))
        weight_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        weight_item.setFont(QFont("Segoe UI", WEIGHT_POINT_SIZE))
        self.table.setItem(table_row, COL_WEIGHT, weight_item)

        self._display.append(_DisplayRow(row_state=row, weight_g=weight_g, table_row=table_row))
        self._style_row(self._display[-1])

    def _add_divider(self) -> None:
        table_row = self.table.rowCount()
        self.table.insertRow(table_row)
        self.table.setRowHeight(table_row, 34)
        item = QTableWidgetItem("Colorants (added on top of the base)")
        font = QFont("Segoe UI", 12)
        font.setItalic(True)
        item.setFont(font)
        item.setForeground(QColor("#666"))
        item.setFlags(Qt.ItemFlag.NoItemFlags)  # not selectable -- Up/Down skip it
        # The span shows the item in its top-left cell, so it goes in column 0.
        self.table.setItem(table_row, COL_TICK, item)
        self.table.setSpan(table_row, COL_TICK, 1, 3)
        self._divider_row = table_row

    # -- state ----------------------------------------------------------------

    def _entry(self, index: int) -> Optional[_DisplayRow]:
        """The display row at `index` (0-based, divider excluded)."""
        if 0 <= index < len(self._display):
            return self._display[index]
        return None

    def _entry_for_table_row(self, table_row: int) -> Optional[_DisplayRow]:
        for entry in self._display:
            if entry.table_row == table_row:
                return entry
        return None

    def _first_selectable_row(self) -> int:
        return self._display[0].table_row if self._display else 0

    def _on_toggle_table_row(self, table_row: int) -> None:
        """Keyboard toggle: the table reports a table row, not a weigh index."""
        entry = self._entry_for_table_row(table_row)
        if entry is not None:
            self._set_entry_weighed(entry, not entry.weighed)

    def _on_cell_clicked(self, table_row: int, _column: int) -> None:
        entry = self._entry_for_table_row(table_row)
        if entry is not None:
            self._set_entry_weighed(entry, not entry.weighed)

    def toggle_row(self, index: int) -> None:
        """Toggle weigh row `index` (0-based over materials, divider excluded)."""
        entry = self._entry(index)
        if entry is not None:
            self._set_entry_weighed(entry, not entry.weighed)

    def set_row_weighed(self, index: int, weighed: bool) -> None:
        entry = self._entry(index)
        if entry is not None:
            self._set_entry_weighed(entry, weighed)

    def _set_entry_weighed(self, entry: _DisplayRow, weighed: bool) -> None:
        entry.weighed = bool(weighed)
        self._style_row(entry)
        self._refresh_progress()

    def is_weighed(self, index: int) -> bool:
        entry = self._entry(index)
        return bool(entry and entry.weighed)

    @property
    def weighed_count(self) -> int:
        return sum(1 for entry in self._display if entry.weighed)

    @property
    def row_count(self) -> int:
        """Weigh-out rows (the colorant divider is not one)."""
        return len(self._display)

    def remaining_rows(self) -> list[RowState]:
        return [entry.row_state for entry in self._display if not entry.weighed]

    def total_grams(self) -> float:
        return round(sum(entry.weight_g for entry in self._display), 2)

    def weighed_grams(self) -> float:
        return round(sum(entry.weight_g for entry in self._display if entry.weighed), 2)

    @property
    def display_rows(self) -> list[tuple[str, float, bool]]:
        """(material name, grams, is_addition) in on-screen order -- for tests."""
        return [
            (entry.row_state.material_name.strip(), entry.weight_g, entry.row_state.is_addition)
            for entry in self._display
        ]

    def reset(self) -> None:
        for entry in self._display:
            entry.weighed = False
            self._style_row(entry)
        self._refresh_progress()
        if self._display:
            self.table.setCurrentCell(self._display[0].table_row, COL_MATERIAL)

    def next_unweighed(self) -> Optional[int]:
        """Highlight the next unweighed row after the cursor, wrapping once.

        Returns the weigh row's index (divider excluded), or None when
        everything is ticked.
        """
        if not self._display:
            return None
        current_row = self.table.currentRow()
        order = list(range(len(self._display)))
        start = next(
            (i for i, entry in enumerate(self._display) if entry.table_row == current_row), None
        )
        if start is not None:
            order = order[start + 1:] + order[: start + 1]
        for index in order:
            if not self._display[index].weighed:
                self.table.setCurrentCell(self._display[index].table_row, COL_MATERIAL)
                return index
        return None

    # -- painting -------------------------------------------------------------

    def _style_row(self, entry: _DisplayRow) -> None:
        weighed = entry.weighed
        self.table.item(entry.table_row, COL_TICK).setText("✓" if weighed else "")
        for column, size in ((COL_TICK, TICK_POINT_SIZE), (COL_MATERIAL, NAME_POINT_SIZE), (COL_WEIGHT, WEIGHT_POINT_SIZE)):
            item = self.table.item(entry.table_row, column)
            if item is None:
                continue
            font = item.font()
            font.setPointSize(size)
            font.setStrikeOut(weighed and column != COL_TICK)
            item.setFont(font)
            item.setForeground(QColor("#9a9a9a") if weighed else QColor("#1c1c1c"))

    def _refresh_progress(self) -> None:
        total = self.row_count
        done = self.weighed_count
        self.progress_label.setText(
            f"{done} of {total} weighed  ·  "
            f"{format_grams_value(self.weighed_grams())} / {format_grams_value(self.total_grams())} g"
        )
        if total and done == total:
            self.progress_label.setStyleSheet("font-size:18pt; font-weight:600; color:#2e7d32;")
        else:
            self.progress_label.setStyleSheet("font-size:18pt; font-weight:600; color:#123;")


def _escape(text: str) -> str:
    """Minimal HTML escaping for the two header labels."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
