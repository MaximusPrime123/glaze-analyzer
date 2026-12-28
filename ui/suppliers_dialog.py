"""
Suppliers dialog: add, rename and delete the shops a studio buys materials
from.

One form does both jobs -- "Add supplier" while nothing is being edited,
"Save changes" when a row's Edit was pressed -- because the second dialog for
two fields would be more window than form. Deleting a supplier never touches
stock: the inventory row keeps its quantity and loses only the link.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.suppliers import Supplier, add_supplier, delete_supplier, list_suppliers, update_supplier
from ui.error_reporting import report_write_failure
from ui.table_cells import compact_table, tooltip_cells

COL_NAME = 0
COL_NOTES = 1
COL_EDIT = 2
COL_DELETE = 3


class SuppliersDialog(QDialog):
    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._editing: Optional[Supplier] = None

        self.setWindowTitle("Suppliers")
        self.resize(520, 380)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText('e.g. "Pottery Supply House"')
        self.notes_edit = QLineEdit(self)
        self.notes_edit.setPlaceholderText("Phone, account number, delivery day")

        self.save_button = QPushButton("Add supplier", self)
        self.save_button.clicked.connect(self._on_save)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self._reset_form)
        self.cancel_button.setVisible(False)

        form = QHBoxLayout()
        form.addWidget(self.name_edit, stretch=2)
        form.addWidget(self.notes_edit, stretch=3)
        form.addWidget(self.save_button)
        form.addWidget(self.cancel_button)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Name", "Notes", "", ""])
        compact_table(self.table, stretch_columns=(COL_NAME, COL_NOTES))
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Suppliers</b>", self))
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self.reload()

    def reload(self) -> None:
        suppliers = list_suppliers(self._conn)
        self.count_label.setText(
            f"{len(suppliers)} supplier{'s' if len(suppliers) != 1 else ''}"
        )
        self.table.setRowCount(len(suppliers))
        for row, supplier in enumerate(suppliers):
            self.table.setItem(row, COL_NAME, QTableWidgetItem(supplier.name))
            self.table.setItem(row, COL_NOTES, QTableWidgetItem(supplier.notes))

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(
                lambda checked=False, supplier_id=supplier.id: self._begin_edit(supplier_id)
            )
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip(f"Delete {supplier.name}")
            delete_btn.clicked.connect(
                lambda checked=False, supplier_id=supplier.id, name=supplier.name: self._on_delete(
                    supplier_id, name
                )
            )
            self.table.setCellWidget(row, COL_DELETE, delete_btn)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

    def _begin_edit(self, supplier_id: int) -> None:
        supplier = next((s for s in list_suppliers(self._conn) if s.id == supplier_id), None)
        if supplier is None:
            return  # deleted from under us
        self._editing = supplier
        self.name_edit.setText(supplier.name)
        self.notes_edit.setText(supplier.notes)
        self.save_button.setText("Save changes")
        self.cancel_button.setVisible(True)
        self.name_edit.setFocus()

    def _reset_form(self) -> None:
        self._editing = None
        self.name_edit.clear()
        self.notes_edit.clear()
        self.save_button.setText("Add supplier")
        self.cancel_button.setVisible(False)

    def _on_save(self) -> None:
        supplier = Supplier(
            id=self._editing.id if self._editing else None,
            name=self.name_edit.text(),
            notes=self.notes_edit.text(),
        )
        try:
            if self._editing:
                update_supplier(self._conn, supplier)
            else:
                add_supplier(self._conn, supplier)
        except ValueError as exc:
            # A blank name or a duplicate: the form stays as typed.
            QMessageBox.warning(self, "Supplier not saved", str(exc))
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the supplier", exc)
            return
        self._reset_form()
        self.reload()

    def _on_delete(self, supplier_id: int, name: str) -> None:
        confirm = QMessageBox.question(
            self,
            "Delete supplier",
            f'Delete "{name}"? Stock rows that used it stay; they lose the supplier.',
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_supplier(self._conn, supplier_id)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't delete the supplier", exc)
            return
        if self._editing is not None and self._editing.id == supplier_id:
            self._reset_form()
        self.reload()
