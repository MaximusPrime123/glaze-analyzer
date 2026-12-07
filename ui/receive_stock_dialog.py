"""
"Receive stock" dialog: add a delivery to the inventory.

The counterpart to the Inventory tab's "subtract this batch from stock". A
material that is already tracked keeps its own unit and its reorder threshold;
the received amount is converted into that unit (ui.inventory_logic.
receive_plan), so receiving 1 kg of something kept in lb does not rewrite the
row's unit. A material that is not tracked yet is added at the received
quantity and unit.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core.inventory_ledger import record_stock_edit
from core.models import get_inventory_item
from ui.error_reporting import report_write_failure
from ui.inventory_logic import COMMON_UNITS, receive_plan
from ui.material_search_field import MaterialSearchField
from ui.materials_cache import MaterialsCache


class ReceiveStockDialog(QDialog):
    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self.received_material_id: Optional[int] = None

        self.setWindowTitle("Receive stock")
        self.resize(420, 220)

        self.material_field = MaterialSearchField(self._cache, self)
        self.quantity_spin = QDoubleSpinBox(self)
        self.quantity_spin.setRange(0.0, 1_000_000.0)
        self.quantity_spin.setDecimals(2)
        self.unit_combo = QComboBox(self)
        self.unit_combo.setEditable(True)
        self.unit_combo.addItems(COMMON_UNITS)
        self.unit_combo.setCurrentText("lb")

        self.hint_label = QLabel(
            "Added to whatever is already on hand; a tracked material keeps its own unit.",
            self,
        )
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("color: #666; font-size: 11px;")

        form = QFormLayout()
        form.addRow("Material", self.material_field)
        form.addRow("Received", self.quantity_spin)
        form.addRow("Unit", self.unit_combo)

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

    def _on_accept(self) -> None:
        material_id = self.material_field.current_material_id()
        if material_id is None:
            QMessageBox.information(
                self, "Pick a material", "Search for and select the material that arrived."
            )
            return
        existing = get_inventory_item(self._conn, material_id)
        try:
            quantity, unit = receive_plan(
                existing, self.quantity_spin.value(), self.unit_combo.currentText()
            )
            record_stock_edit(
                self._conn,
                material_id,
                quantity,
                unit,
                existing.reorder_threshold if existing is not None else None,
            )
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Couldn't receive that stock",
                exc,
                summary="Nothing in the inventory was changed.",
            )
            return
        self.received_material_id = material_id
        self.accept()
