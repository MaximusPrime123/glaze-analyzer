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

from PySide6.QtCore import Signal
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

from core.models import list_inventory, set_inventory_quantities
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.recipe_editor_logic import RowState, PERCENT, GRAMS
from ui.unit_conversion import convert
from ui.inventory_logic import (
    MaterialNeed,
    compute_batch_needs,
    deduction_plan,
    shopping_list_items,
    needs_review_items,
    estimate_batch_cost,
)

BATCH_UNITS = ["g", "kg", "lb", "oz"]


class InventoryPanel(QWidget):
    # On-hand quantities were changed from here (mixing a batch), so any other
    # view of the inventory needs to reload.
    inventoryChanged = Signal()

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
        self.needs_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.needs_table.verticalHeader().setVisible(False)

        self.empty_label = QLabel(self)
        self.empty_label.setStyleSheet("color: #666; font-style: italic;")
        self.empty_label.setWordWrap(True)

        # -- shopping list ------------------------------------------------------
        shopping_box = QGroupBox("Shopping list (shortfall for this batch)", self)
        self.shopping_table = QTableWidget(0, 2, self)
        self.shopping_table.setHorizontalHeaderLabels(["Material", "Need to buy"])
        self.shopping_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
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

        layout = QVBoxLayout(self)
        layout.addLayout(batch_form)
        layout.addWidget(self.batch_size_note)
        layout.addWidget(self.empty_label)
        self.deduct_btn = QPushButton("Subtract this batch from inventory", self)
        self.deduct_btn.setToolTip(
            "Deduct the grams listed above from on-hand stock and save the new quantities."
        )
        self.deduct_btn.setEnabled(False)
        self.deduct_btn.clicked.connect(self._on_deduct_clicked)

        layout.addWidget(QLabel("<b>On hand vs. needed</b>", self))
        layout.addWidget(self.needs_table)
        layout.addWidget(self.deduct_btn)
        layout.addWidget(self.review_label)
        layout.addWidget(shopping_box)
        layout.addWidget(cost_box)

        self._set_empty_state("Add materials and amounts to the recipe to see inventory needs.")

    # -- public API ---------------------------------------------------------------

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

        self.empty_label.setVisible(False)
        self.needs_table.setVisible(True)
        self._populate_needs_table(needs)
        self._populate_shopping_list(needs)
        self._populate_needs_review(needs)
        self._populate_cost_estimate(needs, materials_by_id)
        self._last_needs = needs
        self.deduct_btn.setEnabled(True)

    def _set_empty_state(self, message: str) -> None:
        self._last_needs = []
        self.deduct_btn.setEnabled(False)
        self.empty_label.setText(message)
        self.empty_label.setVisible(True)
        self.needs_table.setRowCount(0)
        self.needs_table.setVisible(False)
        self.shopping_table.setRowCount(0)
        self.shopping_empty_label.setVisible(True)
        self.review_label.setVisible(False)
        self.cost_label.setText("—")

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

    def _populate_shopping_list(self, needs: list[MaterialNeed]) -> None:
        shortfalls = shopping_list_items(needs)
        self.shopping_table.setRowCount(len(shortfalls))
        for row, need in enumerate(shortfalls):
            self.shopping_table.setItem(row, 0, QTableWidgetItem(need.material_name))
            self.shopping_table.setItem(row, 1, QTableWidgetItem(f"{need.shortfall_g:,.1f} g"))
        self.shopping_table.resizeRowsToContents()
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

        try:
            set_inventory_quantities(
                self._conn,
                [(d.material_id, d.new_quantity, d.unit) for d in deductions],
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
