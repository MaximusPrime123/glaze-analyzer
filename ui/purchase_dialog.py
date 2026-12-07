"""
"Add stock" dialog: record stock arriving, at the price actually paid.

The Inventory screen's existing "Receive stock…" path adds a quantity; this
one also records *why* the balance moved (an `inventory_movements` row) and,
when the price is filled in, updates the material's cost to what was paid
today. The batch-cost estimate reads that cost, so the number it shows tracks
the last purchase instead of a price remembered from setup.

The unit is fixed when the caller names one (the panel works on one material's
row): converting across units here would either need density assumptions or
silently corrupt the balance, so the ledger refuses it and this dialog never
offers it.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core.inventory_ledger import record_purchase
from ui.error_reporting import report_write_failure
from ui.inventory_logic import COMMON_UNITS


class PurchaseStockDialog(QDialog):
    """Record a delivery of one material.

    Pass `unit` when the material already has a stock row (the unit is then
    fixed and shown read-only); leave it None for a material that isn't tracked
    yet and the dialog offers the common units instead. `recorded` is True only
    after the movement was written.
    """

    def __init__(
        self,
        conn,
        material_id: int,
        material_name: str,
        unit: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._material_id = material_id
        self._material_name = material_name
        self._fixed_unit = unit
        self.recorded = False

        self.setWindowTitle(f"Add stock — {material_name}")

        self.quantity_spin = QDoubleSpinBox(self)
        self.quantity_spin.setRange(0.0, 1_000_000.0)
        self.quantity_spin.setDecimals(2)
        self.quantity_spin.setSuffix("")

        if unit is not None:
            self._unit_combo = None
            self.unit_widget: QWidget = QLabel(f"{unit}  (this material's stock unit)", self)
        else:
            self._unit_combo = QComboBox(self)
            self._unit_combo.addItems(COMMON_UNITS)
            self._unit_combo.setCurrentText("lb")
            self.unit_widget = self._unit_combo

        self.cost_enabled = QCheckBox("Record the price paid", self)
        self.cost_spin = QDoubleSpinBox(self)
        self.cost_spin.setRange(0.0, 100_000.0)
        self.cost_spin.setDecimals(2)
        self.cost_spin.setPrefix("$ ")
        self.cost_spin.setEnabled(False)
        self.cost_enabled.toggled.connect(self.cost_spin.setEnabled)

        self.note_edit = QLineEdit(self)
        self.note_edit.setPlaceholderText("e.g. 50 lb bag from the supplier")

        self.hint_label = QLabel(
            "Adds to the balance and records the movement, so this quantity has a "
            "reason in the stock history.",
            self,
        )
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("color: #666; font-size: 11px;")

        form = QFormLayout()
        form.addRow("Quantity", self.quantity_spin)
        form.addRow("Unit", self.unit_widget)
        form.addRow("", self.cost_enabled)
        form.addRow("Cost per unit", self.cost_spin)
        form.addRow("Note", self.note_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.hint_label)
        layout.addWidget(buttons)

    # -- public API -----------------------------------------------------------

    def unit(self) -> str:
        if self._unit_combo is not None:
            return self._unit_combo.currentText().strip() or "lb"
        return self._fixed_unit or "lb"

    # -- internals ------------------------------------------------------------

    def _on_accept(self) -> None:
        quantity = self.quantity_spin.value()
        if quantity <= 0:
            QMessageBox.information(
                self, "Enter a quantity", "The quantity received must be greater than 0."
            )
            return
        cost = self.cost_spin.value() if self.cost_enabled.isChecked() else None
        try:
            record_purchase(
                self._conn,
                self._material_id,
                quantity,
                self.unit(),
                cost_per_unit=cost,
                note=self.note_edit.text().strip(),
            )
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                f"Couldn't add stock for {self._material_name}",
                exc,
                summary="Nothing in the inventory was changed.",
            )
            return
        self.recorded = True
        self.accept()
