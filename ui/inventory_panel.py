"""
Recipe <-> inventory cross-reference panel (Phase 4 spec items 2-4):
shown alongside the chemistry panel for whatever recipe is currently in
the editor. For a given batch size, shows per material: on hand vs.
needed and whether there's enough, plus a derived shopping list for any
shortfall and (if cost data is available) a rough total cost estimate.

All the actual math lives in ui/inventory_logic.py (pure, no Qt) -- this
module is display + the batch-size input, same split as chemistry_panel
is to core.chemistry.

MainWindow calls refresh(rows, amount_unit) on every recipe change
(mirroring how it already drives chemistry_panel from the same row
state) and again on any inventory edit, so this panel's own batch-size
control also has to be able to recompute against the *last* row state
without the caller re-pushing it -- see _recompute().
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QDoubleSpinBox,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QGroupBox,
    QPushButton,
    QMessageBox,
)

from core.inventory_ledger import reconcile
from core.models import get_inventory_item, list_inventory, set_inventory_quantities
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.recipe_editor_logic import RowState, PERCENT, GRAMS
from ui.unit_conversion import convert
from ui.inventory_logic import (
    MaterialNeed,
    ScalePlan,
    compute_batch_needs,
    deduction_plan,
    limiting_stock_plan,
    shopping_list_items,
    needs_review_items,
    estimate_batch_cost,
    plan_summary,
    reconcile_lines,
)
from ui.inventory_history_dialog import InventoryHistoryDialog
from ui.purchase_dialog import PurchaseStockDialog
from ui.scale_to_stock_dialog import ScaleToStockDialog

BATCH_UNITS = ["g", "kg", "lb", "oz"]


class InventoryPanel(QWidget):
    # On-hand quantities were changed from here (mixing a batch), so any other
    # view of the inventory needs to reload.
    inventoryChanged = Signal()
    # A batch size chosen by "Scale batch to stock" -- (value, unit) in the
    # panel's currently displayed batch unit. MainWindow applies it to the
    # editor so the saved recipe and every other panel follow.
    batchWeightSuggested = Signal(float, str)

    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self._last_rows: list[RowState] = []
        self._last_amount_unit: str = PERCENT
        self._last_needs: list[MaterialNeed] = []
        # Asked for (rows, amount_unit) right before a deduction, so a click
        # inside the editor's debounce window plans from the rows as they are
        # now rather than the last ones pushed here. See set_rows_provider.
        self._rows_provider = None
        # Limiting-material bookkeeping, refreshed with every recompute.
        self._last_batch_weight_g = 0.0
        self._last_limit_need = None
        self._last_limit_plan = None
        # Named in the movement a batch deduction records, so the stock history
        # says which recipe consumed the material rather than just "same day".
        self._recipe_name = "This recipe"
        # Last reconcile() result, so the details dialog doesn't re-query
        # between the warning appearing and the user clicking it.
        self._reconcile_rows: list[tuple[int, float, float]] = []

        # -- batch size ------------------------------------------------------
        self.batch_size_spin = QDoubleSpinBox(self)
        self.batch_size_spin.setRange(0.0, 1_000_000.0)
        self.batch_size_spin.setDecimals(1)
        self.batch_size_spin.setValue(1000.0)
        self.batch_size_spin.valueChanged.connect(self._recompute)

        self.batch_unit_combo = QComboBox(self)
        self.batch_unit_combo.addItems(BATCH_UNITS)
        self.batch_unit_combo.currentIndexChanged.connect(self._recompute)

        self.batch_size_note = QLabel(self)
        self.batch_size_note.setStyleSheet("color: #666; font-style: italic;")
        self.batch_size_note.setWordWrap(True)

        batch_row = QHBoxLayout()
        batch_row.addWidget(self.batch_size_spin)
        batch_row.addWidget(self.batch_unit_combo)
        batch_row.addStretch(1)

        batch_form = QFormLayout()
        batch_form.addRow("Batch size", batch_row)

        # -- needs table -------------------------------------------------------
        self.needs_table = QTableWidget(0, 4, self)
        self.needs_table.setHorizontalHeaderLabels(["Material", "Needed", "On hand", "Status"])
        needs_header = self.needs_table.horizontalHeader()
        # The material name takes the room; the quantities and status need only
        # their own width. One line per row: wrapping stretched a row to fit a
        # long name, so a few verbose rows hid the rest of the list.
        needs_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            needs_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.needs_table.setWordWrap(False)
        self.needs_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.needs_table.verticalHeader().setVisible(False)
        self.needs_table.itemSelectionChanged.connect(self._update_stock_actions)
        self.needs_table.itemDoubleClicked.connect(lambda *_args: self._on_history_clicked())

        self.empty_label = QLabel(self)
        self.empty_label.setStyleSheet("color: #666; font-style: italic;")
        self.empty_label.setWordWrap(True)

        # -- shopping list ------------------------------------------------------
        shopping_box = QGroupBox("Shopping list (shortfall for this batch)", self)
        self.shopping_table = QTableWidget(0, 2, self)
        self.shopping_table.setHorizontalHeaderLabels(["Material", "Need to buy"])
        self.shopping_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.shopping_table.setWordWrap(False)
        self.shopping_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.shopping_table.verticalHeader().setVisible(False)
        self.shopping_empty_label = QLabel("Nothing needed -- inventory covers this batch.", self)
        self.shopping_empty_label.setStyleSheet("color: #2e7d32;")
        shopping_layout = QVBoxLayout(shopping_box)
        shopping_layout.addWidget(self.shopping_table)
        shopping_layout.addWidget(self.shopping_empty_label)

        # -- needs review (unconvertible units) ----------------------------------
        self.review_label = QLabel(self)
        self.review_label.setStyleSheet("color: #b35900;")
        self.review_label.setWordWrap(True)
        self.review_label.setVisible(False)

        # -- cost estimate --------------------------------------------------------
        cost_box = QGroupBox("Estimated batch cost", self)
        self.cost_label = QLabel(self)
        self.cost_label.setWordWrap(True)
        cost_layout = QVBoxLayout(cost_box)
        cost_layout.addWidget(self.cost_label)

        # -- stock ledger actions ------------------------------------------------
        self.stock_history_btn = QPushButton("Stock history…", self)
        self.stock_history_btn.setToolTip(
            "Every purchase, batch deduction and adjustment behind this material's "
            "on-hand quantity"
        )
        self.stock_history_btn.setEnabled(False)
        self.stock_history_btn.clicked.connect(self._on_history_clicked)

        self.add_stock_btn = QPushButton("Add stock…", self)
        self.add_stock_btn.setToolTip(
            "Record stock arriving, at the price paid, so the cost estimate follows it"
        )
        self.add_stock_btn.setEnabled(False)
        self.add_stock_btn.clicked.connect(self._on_add_stock_clicked)

        stock_buttons = QHBoxLayout()
        stock_buttons.addWidget(self.stock_history_btn)
        stock_buttons.addWidget(self.add_stock_btn)
        stock_buttons.addStretch(1)

        # -- unexplained balances ------------------------------------------------
        self.reconcile_label = QLabel(self)
        self.reconcile_label.setStyleSheet("color: #b35900;")
        self.reconcile_label.setWordWrap(True)
        self.reconcile_label.setVisible(False)

        self.reconcile_details_btn = QPushButton("What isn't explained?", self)
        self.reconcile_details_btn.setVisible(False)
        self.reconcile_details_btn.clicked.connect(self._on_reconcile_details)

        layout = QVBoxLayout(self)
        layout.addLayout(batch_form)
        layout.addWidget(self.batch_size_note)
        layout.addWidget(self.empty_label)
        self.scale_btn = QPushButton("Scale batch to stock…", self)
        self.scale_btn.setToolTip(
            "Work backwards from what is left of one material to the batch size "
            "that would use it up exactly"
        )
        self.scale_btn.setEnabled(False)
        self.scale_btn.clicked.connect(self._on_scale_to_stock_clicked)

        self.limit_label = QLabel(self)
        self.limit_label.setStyleSheet("color: #b35900;")
        self.limit_label.setWordWrap(True)
        self.limit_label.setVisible(False)

        self.deduct_btn = QPushButton("Subtract this batch from inventory", self)
        self.deduct_btn.setToolTip(
            "Deduct the grams listed above from on-hand stock and save the new quantities."
        )
        self.deduct_btn.setEnabled(False)
        self.deduct_btn.clicked.connect(self._on_deduct_clicked)

        layout.addWidget(self.limit_label)
        layout.addWidget(self.scale_btn)
        layout.addWidget(QLabel("<b>On hand vs. needed</b>", self))
        layout.addWidget(self.needs_table)
        layout.addLayout(stock_buttons)
        layout.addWidget(self.deduct_btn)
        layout.addWidget(self.review_label)
        layout.addWidget(shopping_box)
        layout.addWidget(cost_box)
        layout.addWidget(self.reconcile_label)
        layout.addWidget(self.reconcile_details_btn)

        self._set_empty_state("Add materials and amounts to the recipe to see inventory needs.")

    # -- public API ---------------------------------------------------------------

    def current_needs(self) -> list[MaterialNeed]:
        """The rows behind the last refresh, for exporting the shopping list."""
        return list(self._last_needs)

    def refresh(self, rows: list[RowState], amount_unit: str) -> None:
        """Call whenever the recipe's rows/amounts/unit change."""
        self._last_rows = rows
        self._last_amount_unit = amount_unit
        self._sync_batch_controls_to_unit(amount_unit)
        self._recompute()

    def set_rows_provider(self, provider) -> None:
        """Register a callable returning (rows, amount_unit) as they are now.

        MainWindow points this at the editor. The panel is normally driven by
        refresh() on a debounce, so without this a deduction clicked a moment
        after an edit would plan from the previous row state.
        """
        self._rows_provider = provider

    def set_recipe_context(self, name: str) -> None:
        """Name the recipe in the movement a batch deduction records."""
        self._recipe_name = (name or "").strip() or "This recipe"

    def adopt_batch_weight(self, batch_weight: float, unit: str) -> None:
        """Follow the loaded recipe's saved batch size.

        Called when a recipe is opened, so this tab starts from the batch that
        recipe is actually mixed at rather than a default. The controls stay
        editable afterwards for "what if I mix a bigger batch".
        """
        index = self.batch_unit_combo.findText(unit)
        if index >= 0:
            self.batch_unit_combo.setCurrentIndex(index)
        self.batch_size_spin.setValue(batch_weight)

    def on_inventory_changed(self) -> None:
        """Call whenever the on-hand inventory itself changes (e.g. the
        Inventory dialog is open alongside this panel and the user edits
        a quantity) -- recomputes against the same recipe state."""
        self._recompute()

    # -- internal -----------------------------------------------------------------

    def _sync_batch_controls_to_unit(self, amount_unit: str) -> None:
        is_grams_recipe = amount_unit == GRAMS
        self.batch_size_spin.setEnabled(not is_grams_recipe)
        self.batch_unit_combo.setEnabled(not is_grams_recipe)
        if is_grams_recipe:
            self.batch_size_note.setText(
                "This recipe's amounts are already absolute grams, so batch size is just "
                "the recipe total -- the batch size field above is unused."
            )
        else:
            self.batch_size_note.setText(
                "This recipe's amounts are percentages -- enter the actual batch weight you "
                "want to make so needed quantities can be calculated."
            )

    def _recompute(self) -> None:
        # The audit is about the stock itself, so it is refreshed even when the
        # recipe has no usable rows (the early return below would skip it).
        self._update_reconcile_status()
        materials_by_id = self._cache.as_dict()
        inventory_by_material_id = {
            item.material_id: item for item in list_inventory(self._conn)
        }

        if self._last_amount_unit == GRAMS:
            batch_size_grams = None  # ignored by compute_batch_needs for grams recipes
        else:
            batch_size_grams = convert(
                self.batch_size_spin.value(), self.batch_unit_combo.currentText(), "g"
            )

        needs, notes = compute_batch_needs(
            self._last_rows, self._last_amount_unit, batch_size_grams,
            materials_by_id, inventory_by_material_id,
        )

        if not needs:
            self._set_empty_state(notes[-1] if notes else "Add materials and amounts to see inventory needs.")
            return

        self._last_batch_weight_g = batch_size_grams or 0.0
        self._update_limit_hint(needs, inventory_by_material_id)
        self.empty_label.setVisible(False)
        self.needs_table.setVisible(True)
        self.scale_btn.setEnabled(self._last_amount_unit == PERCENT)
        self._populate_needs_table(needs)
        self._populate_shopping_list(needs)
        self._populate_needs_review(needs)
        self._populate_cost_estimate(needs, materials_by_id)
        self._last_needs = needs
        self.deduct_btn.setEnabled(True)
        if self.needs_table.currentRow() < 0:
            self.needs_table.selectRow(0)
        self._update_stock_actions()

    def _update_limit_hint(self, needs: list[MaterialNeed], inventory_by_material_id: dict) -> None:
        """Name the material the current batch is actually limited by, if any.

        The same calculation the dialog uses to pick its default, surfaced
        here so the constraint is visible before opening anything.
        """
        self._last_limit_need, self._last_limit_plan = limiting_stock_plan(
            needs, inventory_by_material_id, self._last_batch_weight_g, self._last_amount_unit
        )
        if self._last_limit_need is None:
            self.limit_label.setVisible(False)
            return
        if self._last_limit_plan is None:
            text = (
                f"Limited by {self._last_limit_need.material_name}: no usable stock left, "
                "so this batch cannot be mixed from what is on hand."
            )
        else:
            text = (
                f"Limited by {self._last_limit_need.material_name}: "
                + plan_summary(self._last_limit_plan, self.batch_unit_combo.currentText())
            )
        self.limit_label.setText(text)
        self.limit_label.setVisible(True)

    def _set_empty_state(self, message: str) -> None:
        self._last_needs = []
        self._last_limit_plan = None
        self._last_limit_need = None
        self._last_batch_weight_g = 0.0
        self.deduct_btn.setEnabled(False)
        self.scale_btn.setEnabled(False)
        self.stock_history_btn.setEnabled(False)
        self.add_stock_btn.setEnabled(False)
        self.limit_label.setVisible(False)
        self.empty_label.setText(message)
        self.empty_label.setVisible(True)
        self.needs_table.setRowCount(0)
        self.needs_table.setVisible(False)
        self.shopping_table.setRowCount(0)
        self.shopping_empty_label.setVisible(True)
        self.review_label.setVisible(False)
        self.cost_label.setText("—")

    @staticmethod
    def _tooltip_cells(table: QTableWidget) -> None:
        """Give every text cell its full text as a tooltip (rows are one line)."""
        for row in range(table.rowCount()):
            for column in range(table.columnCount()):
                cell = table.item(row, column)
                if cell is not None and not cell.toolTip():
                    cell.setToolTip(cell.text())

    def _populate_needs_table(self, needs: list[MaterialNeed]) -> None:
        self.needs_table.setRowCount(len(needs))
        for row, need in enumerate(needs):
            self.needs_table.setItem(row, 0, QTableWidgetItem(need.material_name))
            self.needs_table.setItem(row, 1, QTableWidgetItem(f"{need.needed_g:,.1f} g"))
            self.needs_table.setItem(row, 2, QTableWidgetItem(need.on_hand_display))

            if need.sufficient is True:
                status_text, color = "✓ enough on hand", "#2e7d32"
            elif need.sufficient is False:
                status_text, color = f"⚠ short {need.shortfall_g:,.1f} g", "#c62828"
            else:
                status_text, color = "? can't compare (unit)", "#b35900"
            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(QColor(color))
            self.needs_table.setItem(row, 3, status_item)
        self.needs_table.resizeRowsToContents()
        self._tooltip_cells(self.needs_table)

    def _populate_shopping_list(self, needs: list[MaterialNeed]) -> None:
        shortfalls = shopping_list_items(needs)
        self.shopping_table.setRowCount(len(shortfalls))
        for row, need in enumerate(shortfalls):
            self.shopping_table.setItem(row, 0, QTableWidgetItem(need.material_name))
            self.shopping_table.setItem(row, 1, QTableWidgetItem(f"{need.shortfall_g:,.1f} g"))
        self.shopping_table.resizeRowsToContents()
        self._tooltip_cells(self.shopping_table)
        self.shopping_table.setVisible(bool(shortfalls))
        self.shopping_empty_label.setVisible(not shortfalls)

    def _populate_needs_review(self, needs: list[MaterialNeed]) -> None:
        review = needs_review_items(needs)
        if not review:
            self.review_label.setVisible(False)
            return
        names = ", ".join(n.material_name for n in review)
        self.review_label.setText(
            f"Can't compare on-hand quantity for: {names} -- their inventory unit isn't "
            "one this app recognizes (g, kg, lb, oz). Update the unit in the Inventory "
            "screen to get a real comparison."
        )
        self.review_label.setVisible(True)

    def _on_scale_to_stock_clicked(self) -> None:
        """Ask how much is left, then offer the batch it implies."""
        if self._rows_provider is not None:
            rows, amount_unit = self._rows_provider()
            self.refresh(rows, amount_unit)
        if not self._last_needs or self._last_amount_unit != PERCENT:
            return

        inventory_by_material_id = {
            item.material_id: item for item in list_inventory(self._conn)
        }
        dialog = ScaleToStockDialog(
            self._last_needs,
            inventory_by_material_id,
            self._last_batch_weight_g,
            self._last_amount_unit,
            display_unit=self.batch_unit_combo.currentText(),
            parent=self,
        )
        if dialog.exec() and dialog.chosen_plan is not None:
            self.apply_scale_plan(dialog.chosen_plan)

    def apply_scale_plan(self, plan: ScalePlan) -> None:
        """Adopt a chosen batch size here and announce it for the editor."""
        unit = self.batch_unit_combo.currentText()
        value = convert(plan.batch_weight_g, "g", unit)
        if value is None:
            value, unit = plan.batch_weight_g, "g"
        self.adopt_batch_weight(value, unit)
        self.batchWeightSuggested.emit(value, unit)

    def _selected_need(self):
        """The needs-table row the stock actions apply to, if any."""
        row = self.needs_table.currentRow()
        if row < 0 or row >= len(self._last_needs):
            return None
        return self._last_needs[row]

    def _update_stock_actions(self) -> None:
        need = self._selected_need()
        self.stock_history_btn.setEnabled(need is not None)
        self.add_stock_btn.setEnabled(need is not None)

    def _on_history_clicked(self) -> None:
        need = self._selected_need()
        if need is None:
            return
        dialog = InventoryHistoryDialog(
            self._conn, need.material_id, need.material_name, parent=self
        )
        dialog.exec()

    def _on_add_stock_clicked(self) -> None:
        need = self._selected_need()
        if need is None:
            return
        existing = get_inventory_item(self._conn, need.material_id)
        # A tracked material keeps its own unit; an untracked one picks from
        # the common units. Either way the ledger refuses a cross-unit write
        # rather than converting behind the user's back.
        unit = existing.unit if existing is not None else None
        dialog = PurchaseStockDialog(
            self._conn, need.material_id, need.material_name, unit=unit, parent=self
        )
        if dialog.exec() and dialog.recorded:
            self.inventoryChanged.emit()
            self._recompute()

    def _update_reconcile_status(self) -> None:
        self._reconcile_rows = reconcile(self._conn)
        if not self._reconcile_rows:
            self.reconcile_label.setVisible(False)
            self.reconcile_details_btn.setVisible(False)
            return
        count = len(self._reconcile_rows)
        self.reconcile_label.setText(
            f"{count} material{'s' if count != 1 else ''} with a stock total the "
            "recorded movements don't explain."
        )
        self.reconcile_label.setVisible(True)
        self.reconcile_details_btn.setVisible(True)

    def _on_reconcile_details(self) -> None:
        lines = reconcile_lines(self._reconcile_rows, self._cache.as_dict())
        QMessageBox.information(
            self,
            "Unexplained stock totals",
            "\n".join(lines)
            + "\n\nA total is explained when every change is a recorded movement "
            "(purchase, batch mix or adjustment). Editing the quantity directly "
            "in the Inventory screen writes the number without recording why, so "
            "its balance won't match. The recipes you mix from this panel always "
            "record themselves.",
        )

    def _on_deduct_clicked(self) -> None:
        """Write this batch's grams back to stock, all-or-nothing."""
        # Recompute from the editor's current rows first: the editor debounces
        # its recipeChanged signal, so clicking right after an edit would
        # otherwise deduct the amounts from before that edit.
        if self._rows_provider is not None:
            rows, amount_unit = self._rows_provider()
            self.refresh(rows, amount_unit)

        if not self._last_needs:
            return
        inventory_by_material_id = {item.material_id: item for item in list_inventory(self._conn)}
        deductions, skipped = deduction_plan(self._last_needs, inventory_by_material_id)
        if not deductions:
            QMessageBox.information(
                self,
                "Nothing to subtract",
                "None of these materials has an on-hand quantity that can be "
                "compared -- add them in the Inventory screen first.",
            )
            return

        lines = [
            f"• {d.material_name}: {d.new_quantity:g} {d.unit} left" for d in deductions[:8]
        ]
        if len(deductions) > len(lines):
            lines.append(f"…and {len(deductions) - len(lines)} more")
        summary = "\n".join(lines)
        if skipped:
            summary += "\n\nSkipped (no comparable stock): " + ", ".join(skipped)

        confirm = QMessageBox.question(
            self, "Subtract this batch?", f"Subtract this batch from inventory?\n\n{summary}"
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        note = f"{self._recipe_name} batch"
        if self._last_batch_weight_g > 0:
            note += f", {self._last_batch_weight_g:,.0f} g"
        try:
            set_inventory_quantities(
                self._conn,
                [(d.material_id, d.new_quantity, d.unit) for d in deductions],
                reason="mixed",
                note=note,
            )
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Couldn't update inventory",
                exc,
                summary="No quantities were changed.",
            )
            return

        self.inventoryChanged.emit()
        self._recompute()

    def _populate_cost_estimate(self, needs: list[MaterialNeed], materials_by_id) -> None:
        estimate = estimate_batch_cost(needs, materials_by_id)
        if estimate.total_cost is None:
            self.cost_label.setText("No cost data entered for any material in this recipe.")
            return
        text = f"~${estimate.total_cost:,.2f} ({estimate.priced_material_count} of {len(needs)} materials priced)"
        missing = estimate.unpriced_materials + estimate.unconvertible_cost_unit_materials
        if missing:
            text += "\nNot included (no usable cost data): " + ", ".join(missing)
        self.cost_label.setText(text)
