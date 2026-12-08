"""
Stock history for one material: what moved the balance, and why.

`inventory.quantity` is one number; this dialog is the explanation behind it.
Rows are newest first with the balance that movement left, and the caption
compares that running total with the stored quantity so a hand-edited balance
(or stock that predates the ledger) is visible instead of trusted.

Balances are withheld when the history window is truncated (a limit was hit):
a running total started partway through the history would look authoritative
while being wrong, so the dialog says the window is partial instead.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.inventory_ledger import inventory_history, ledger_balance
from core.models import get_inventory_item
from ui.inventory_logic import history_rows


class InventoryHistoryDialog(QDialog):
    def __init__(
        self,
        conn,
        material_id: int,
        material_name: str,
        limit: int = 200,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._material_id = material_id
        self._material_name = material_name
        self._limit = limit

        self.setWindowTitle(f"Stock history — {material_name}")
        self.resize(620, 420)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["When", "Change", "Balance after", "Reason", "Note"])
        header = self.table.horizontalHeader()
        # The three facts on the left take only the width their values need;
        # the reason and note share the rest (same split as the blend previews).
        for column in (0, 1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # One line per row: wrapping let resizeRowsToContents() stretch a row to
        # fit a long note, so a few verbose entries pushed the rest of the
        # history out of the window. Single-line cells may elide, so every cell
        # carries its full text as a tooltip (set in refresh()).
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)

        self.caption_label = QLabel(self)
        self.caption_label.setWordWrap(True)
        self.caption_label.setStyleSheet("color: #666; font-size: 11px;")
        self.caption_label.setText(
            "Every purchase, batch deduction and hand adjustment is recorded here. "
            "A balance with no explanation usually means the quantity was edited "
            "directly in the Inventory screen, which still writes the number only."
        )

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.caption_label)
        layout.addWidget(buttons)

        self.refresh()

    # -- data ------------------------------------------------------------------

    def refresh(self) -> None:
        item = get_inventory_item(self._conn, self._material_id)
        stored = item.quantity if item is not None else None
        all_movements = inventory_history(self._conn, self._material_id, limit=self._limit + 1)
        truncated = len(all_movements) > self._limit
        movements = all_movements[: self._limit]
        ledger = ledger_balance(self._conn, self._material_id)

        self.table.setRowCount(len(movements))
        for row, display in enumerate(history_rows(movements, truncated=truncated)):
            movement = display.movement
            self.table.setItem(row, 0, QTableWidgetItem(movement.created_at))
            sign = "+" if movement.delta >= 0 else "−"
            self.table.setItem(
                row, 1, QTableWidgetItem(f"{sign}{abs(movement.delta):g} {movement.unit}")
            )
            self.table.setItem(
                row,
                2,
                QTableWidgetItem(
                    "—" if display.balance_after is None else f"{display.balance_after:g} {movement.unit}"
                ),
            )
            self.table.setItem(row, 3, QTableWidgetItem(display.reason_label))
            self.table.setItem(row, 4, QTableWidgetItem(movement.note or "—"))
        self.table.resizeRowsToContents()
        # Rows are single-line and may elide a long reason or note, so every
        # cell carries its full text as a tooltip rather than hiding it.
        for row in range(self.table.rowCount()):
            for column in range(self.table.columnCount()):
                cell = self.table.item(row, column)
                if cell is not None:
                    cell.setToolTip(cell.text())

        unit = item.unit if item is not None else ""
        if not movements:
            self.summary_label.setText(
                "No movements recorded yet — this balance predates stock history, "
                "or nothing has been added or deducted."
            )
        elif truncated:
            self.summary_label.setText(
                f"Showing the newest {self._limit} movements; the running balance is "
                "left blank because older movements are outside this window."
            )
        elif stored is not None and ledger is not None and abs(stored - ledger) > 1e-6:
            self.summary_label.setText(
                f"On hand {stored:g} {unit}, but these movements add up to {ledger:g} {unit}. "
                "The difference has no recorded reason."
            )
        else:
            self.summary_label.setText(
                f"On hand {stored:g} {unit} — explained by {len(movements)} recorded "
                f"movement{'s' if len(movements) != 1 else ''}."
            )
        self.summary_label.setStyleSheet(
            "color: #b35900;"
            if stored is not None and ledger is not None and abs(stored - ledger) > 1e-6
            else "color: #2e7d32;"
        )
