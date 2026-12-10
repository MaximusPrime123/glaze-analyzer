"""
Buy list: the inventory rows at or below their reorder point, with the shop
to order each one from.

The inventory table can answer this too, by reading every row and comparing
two numbers. This dialog answers it in one look, which is what the question
("what do I need to order?") actually asks.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.reorder import buy_lines, without_supplier
from ui.suppliers_dialog import SuppliersDialog
from ui.table_cells import compact_table, tooltip_cells

COL_MATERIAL = 0
COL_ON_HAND = 1
COL_REORDER = 2
COL_BUY = 3
COL_SUPPLIER = 4


class BuyListDialog(QDialog):
    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn

        self.setWindowTitle("Buy list")
        self.resize(680, 400)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")
        self.count_label.setWordWrap(True)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["Material", "On hand", "Reorder at", "Buy at least", "Supplier"]
        )
        compact_table(self.table, stretch_columns=(COL_MATERIAL, COL_SUPPLIER))
        self.table.setColumnWidth(COL_ON_HAND, 90)
        self.table.setColumnWidth(COL_REORDER, 90)
        self.table.setColumnWidth(COL_BUY, 100)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        suppliers_btn = QPushButton("Suppliers…", self)
        suppliers_btn.setToolTip("Add, rename or delete the shops you buy from")
        suppliers_btn.clicked.connect(self._on_suppliers_clicked)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        bottom = QHBoxLayout()
        bottom.addWidget(suppliers_btn)
        bottom.addStretch(1)
        bottom.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>What to buy</b>", self))
        layout.addWidget(
            QLabel(
                "Every stock row at or below its reorder point. Set a reorder "
                "point on the Inventory screen.",
                self,
            )
        )
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)
        layout.addLayout(bottom)

        self.reload()

    def reload(self) -> None:
        lines = buy_lines(self._conn)
        self.table.setRowCount(len(lines))
        for row, line in enumerate(lines):
            self.table.setItem(row, COL_MATERIAL, QTableWidgetItem(line.material_name))
            self.table.setItem(
                row, COL_ON_HAND, _number(f"{line.on_hand:g} {line.unit}")
            )
            self.table.setItem(
                row, COL_REORDER, _number(f"{line.reorder_at:g} {line.unit}")
            )
            self.table.setItem(row, COL_BUY, _number(f"{line.buy_at_least:g} {line.unit}"))
            self.table.setItem(row, COL_SUPPLIER, QTableWidgetItem(line.supplier or "—"))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

        if not lines:
            self.count_label.setText("Nothing is at or below its reorder point.")
            return
        missing = without_supplier(lines)
        note = f"{len(lines)} material{'s' if len(lines) != 1 else ''} to buy"
        if missing:
            note += f" \u00b7 {missing} with no supplier set"
        self.count_label.setText(note)

    def _on_suppliers_clicked(self) -> None:
        SuppliersDialog(self._conn, self).exec()
        # A renamed or deleted supplier changes this list, and reload is cheap.
        self.reload()


def _number(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return item
