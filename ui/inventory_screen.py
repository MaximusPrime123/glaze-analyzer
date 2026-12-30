"""
Inventory management screen (Phase 4 spec item 1): view, add, and edit
on-hand materials -- quantity, unit, and an optional reorder threshold.

A non-modal QDialog (like add_material_dialog.py, but left open via
.show() rather than .exec() so it can sit alongside the main window
while the user cross-references a recipe against it) built directly on
Phase 1's inventory repository functions (core.models.upsert_inventory /
list_inventory / remove_inventory_item) -- no new schema or logic layer
needed there, Phase 1 already covers it.

Existing rows are edited in place with an immediate save per field
change (no separate "save" button/draft state) -- simplest match for
what's essentially a small spreadsheet, and avoids a lost-edits trap if
the user closes the dialog without remembering to click Save. Adding a
new material reuses the same searchable MaterialSearchField widget
Phase 3 built for recipe rows, per the brief.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QTableWidget,
    QTableWidgetItem,
    QDoubleSpinBox,
    QComboBox,
    QCheckBox,
    QPushButton,
    QLabel,
    QMessageBox,
    QWidget,
)

from core.inventory_ledger import record_stock_edit
from core.models import (
    list_inventory,
    remove_inventory_item,
)
from core.suppliers import list_suppliers, set_material_supplier
from ui.buy_list_dialog import BuyListDialog
from ui.suppliers_dialog import SuppliersDialog
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.inventory_logic import COMMON_UNITS
from ui.material_search_field import MaterialSearchField
from ui.add_material_dialog import AddMaterialDialog
from ui.receive_stock_dialog import ReceiveStockDialog
from ui.table_cells import compact_table, tooltip_cells


class InventoryScreen(QDialog):
    # Emitted after any add/edit/remove that actually persisted --
    # main_window listens so an open recipe's cross-reference panel
    # stays live while this dialog is open alongside it.
    inventoryChanged = Signal()

    COL_MATERIAL = 0
    COL_QUANTITY = 1
    COL_UNIT = 2
    COL_THRESHOLD_ENABLED = 3
    COL_THRESHOLD = 4
    COL_SUPPLIER = 5
    COL_REMOVE = 6

    def __init__(self, conn, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self._loading = False  # guards against save-on-load feedback loops

        self.setWindowTitle("Inventory")
        self.resize(640, 480)

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ["Material", "Quantity", "Unit", "Track reorder?", "Reorder threshold", "Supplier", ""]
        )
        # The material name takes the width and elides; every other column
        # holds a widget and takes only the width that widget needs.
        compact_table(
            self.table,
            fit_columns=(
                self.COL_QUANTITY,
                self.COL_UNIT,
                self.COL_THRESHOLD_ENABLED,
                self.COL_THRESHOLD,
                self.COL_SUPPLIER,
                self.COL_REMOVE,
            ),
            stretch_columns=(self.COL_MATERIAL,),
        )
        self.table.verticalHeader().setVisible(False)

        # -- add-new-material row --------------------------------------------
        self.new_material_field = MaterialSearchField(self._cache, self)
        self.new_quantity_spin = QDoubleSpinBox(self)
        self.new_quantity_spin.setRange(0.0, 1_000_000.0)
        self.new_quantity_spin.setDecimals(2)
        self.new_unit_combo = QComboBox(self)
        self.new_unit_combo.setEditable(True)
        self.new_unit_combo.addItems(COMMON_UNITS)
        self.new_unit_combo.setCurrentText("lb")
        self.new_threshold_enabled = QCheckBox("Reorder at:", self)
        self.new_threshold_spin = QDoubleSpinBox(self)
        self.new_threshold_spin.setRange(0.0, 1_000_000.0)
        self.new_threshold_spin.setDecimals(2)
        self.new_threshold_spin.setEnabled(False)
        self.new_threshold_enabled.toggled.connect(self.new_threshold_spin.setEnabled)
        add_btn = QPushButton("+ Add to inventory", self)
        add_btn.clicked.connect(self._on_add_clicked)

        add_row = QHBoxLayout()
        add_row.addWidget(self.new_material_field, stretch=2)
        add_row.addWidget(self.new_quantity_spin)
        add_row.addWidget(self.new_unit_combo)
        add_row.addWidget(self.new_threshold_enabled)
        add_row.addWidget(self.new_threshold_spin)
        add_row.addWidget(add_btn)

        receive_btn = QPushButton("Receive stock…", self)
        receive_btn.setToolTip("Add a delivery to on-hand stock (converts into the row's own unit).")
        receive_btn.clicked.connect(self._on_receive_clicked)
        buy_btn = QPushButton("Buy list…", self)
        buy_btn.setToolTip("Every row at or below its reorder point, with the supplier to order from")
        buy_btn.clicked.connect(self._on_buy_list_clicked)
        suppliers_btn = QPushButton("Suppliers…", self)
        suppliers_btn.setToolTip("Add, rename or delete the shops you buy from")
        suppliers_btn.clicked.connect(self._on_suppliers_clicked)

        close_btn = QPushButton("Close", self)
        close_btn.clicked.connect(self.close)
        bottom_row = QHBoxLayout()
        bottom_row.addWidget(receive_btn)
        bottom_row.addWidget(buy_btn)
        bottom_row.addWidget(suppliers_btn)
        bottom_row.addStretch(1)
        bottom_row.addWidget(close_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>On-hand materials</b>", self))
        layout.addWidget(self.table)
        layout.addWidget(QLabel("Add a material to inventory", self))
        layout.addLayout(add_row)
        layout.addLayout(bottom_row)

        self._cache.changed.connect(self._on_cache_changed)
        self.reload()

    # -- loading -------------------------------------------------------------

    def reload(self) -> None:
        self._loading = True
        self.table.setRowCount(0)
        suppliers = list_suppliers(self._conn)
        for item in list_inventory(self._conn):
            self._add_row(item, suppliers)
        # Rows stay at their default height: the spin boxes and buttons set
        # it, and shrinking to the text would clip them.
        tooltip_cells(self.table)
        self._loading = False

    def select_material(self, material_id: int) -> bool:
        """Scroll to one material and select its row."""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.COL_MATERIAL)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == material_id:
                self.table.selectRow(row)
                self.table.scrollToItem(item)
                return True
        return False

    def _on_cache_changed(self) -> None:
        # A material added elsewhere (e.g. via the recipe editor's "add
        # new material" flow) doesn't change inventory rows, but the
        # new-material search field's own dropdown needs to know about
        # it -- MaterialSearchField already listens to the cache itself,
        # so there's nothing else to do here except keep this hook for
        # symmetry/future use.
        pass

    def _add_row(self, item, suppliers) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        name_item = QTableWidgetItem(item.material_name or f"Material {item.material_id}")
        name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        name_item.setData(Qt.ItemDataRole.UserRole, item.material_id)
        self.table.setItem(row, self.COL_MATERIAL, name_item)

        qty_spin = QDoubleSpinBox(self.table)
        qty_spin.setRange(0.0, 1_000_000.0)
        qty_spin.setDecimals(2)
        qty_spin.setValue(item.quantity)
        qty_spin.valueChanged.connect(self._on_row_widget_changed)
        self.table.setCellWidget(row, self.COL_QUANTITY, qty_spin)

        unit_combo = QComboBox(self.table)
        unit_combo.setEditable(True)
        unit_combo.addItems(sorted(set(COMMON_UNITS) | {item.unit}))
        unit_combo.setCurrentText(item.unit)
        unit_combo.currentTextChanged.connect(self._on_row_widget_changed)
        self.table.setCellWidget(row, self.COL_UNIT, unit_combo)

        threshold_enabled = QCheckBox(self.table)
        threshold_enabled.setChecked(item.reorder_threshold is not None)
        self.table.setCellWidget(row, self.COL_THRESHOLD_ENABLED, threshold_enabled)

        threshold_spin = QDoubleSpinBox(self.table)
        threshold_spin.setRange(0.0, 1_000_000.0)
        threshold_spin.setDecimals(2)
        threshold_spin.setValue(item.reorder_threshold or 0.0)
        threshold_spin.setEnabled(item.reorder_threshold is not None)
        threshold_enabled.toggled.connect(threshold_spin.setEnabled)
        threshold_enabled.toggled.connect(self._on_row_widget_changed)
        threshold_spin.valueChanged.connect(self._on_row_widget_changed)
        self.table.setCellWidget(row, self.COL_THRESHOLD, threshold_spin)

        supplier_combo = QComboBox(self.table)
        supplier_combo.addItem("—", None)
        for supplier in suppliers:
            supplier_combo.addItem(supplier.name, supplier.id)
        selected = supplier_combo.findData(item.supplier_id)
        supplier_combo.setCurrentIndex(max(selected, 0))
        supplier_combo.currentIndexChanged.connect(self._on_supplier_widget_changed)
        self.table.setCellWidget(row, self.COL_SUPPLIER, supplier_combo)

        remove_btn = QPushButton("✕", self.table)
        remove_btn.setFixedWidth(28)
        remove_btn.clicked.connect(lambda checked=False, r=row: self._remove_row(r))
        self.table.setCellWidget(row, self.COL_REMOVE, remove_btn)

    # -- row helpers -----------------------------------------------------------

    def _material_id_of_row(self, row: int) -> int:
        return self.table.item(row, self.COL_MATERIAL).data(Qt.ItemDataRole.UserRole)

    def _row_of_button_or_widget(self, widget: QWidget) -> Optional[int]:
        for row in range(self.table.rowCount()):
            for col in range(self.table.columnCount()):
                if self.table.cellWidget(row, col) is widget:
                    return row
        return None

    def _on_row_widget_changed(self, *_args) -> None:
        """Save the row that owns the widget that changed.

        The row index is looked up from the sender on every edit, not
        captured when the row was added: removing a row shifts every row
        below it, and a captured index would then save another material's
        values over the moved row.
        """
        if self._loading:
            return
        sender = self.sender()
        row = self._row_of_button_or_widget(sender) if sender is not None else None
        if row is not None:
            self._save_row(row)

    def _on_supplier_widget_changed(self, *_args) -> None:
        if self._loading:
            return
        sender = self.sender()
        row = self._row_of_button_or_widget(sender) if sender is not None else None
        if row is not None:
            self._save_supplier(row)

    def _save_row(self, row: int) -> None:
        if self._loading or row >= self.table.rowCount():
            return
        material_id = self._material_id_of_row(row)
        qty_spin: QDoubleSpinBox = self.table.cellWidget(row, self.COL_QUANTITY)
        unit_combo: QComboBox = self.table.cellWidget(row, self.COL_UNIT)
        threshold_enabled: QCheckBox = self.table.cellWidget(row, self.COL_THRESHOLD_ENABLED)
        threshold_spin: QDoubleSpinBox = self.table.cellWidget(row, self.COL_THRESHOLD)

        unit = unit_combo.currentText().strip() or "lb"
        threshold = threshold_spin.value() if threshold_enabled.isChecked() else None
        try:
            record_stock_edit(
                self._conn, material_id, qty_spin.value(), unit, threshold,
                note="Edited in the Inventory screen.",
            )
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the main window's recipe save: report it rather
            # than letting it escape into the Qt event loop. The edited value
            # stays in the row so the user can retry, and no change signal is
            # emitted because nothing was stored.
            report_write_failure(self, "Couldn't save inventory", exc)
            return
        self.inventoryChanged.emit()

    def _save_supplier(self, row: int) -> None:
        if self._loading or row >= self.table.rowCount():
            return
        material_id = self._material_id_of_row(row)
        combo: QComboBox = self.table.cellWidget(row, self.COL_SUPPLIER)
        try:
            set_material_supplier(self._conn, material_id, combo.currentData())
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't save the supplier", exc)
            return
        # The shopping list prints "from <supplier>", so other views follow.
        self.inventoryChanged.emit()

    def _remove_row(self, row: int) -> None:
        # Buttons shift with the table as rows are removed, so re-derive
        # the current row from the button rather than trusting the row
        # index captured at connect time (same pattern as recipe_editor's
        # _remove_row via _row_of_widget).
        button = self.sender()
        actual_row = self._row_of_button_or_widget(button) if button else row
        if actual_row is None:
            return
        material_id = self._material_id_of_row(actual_row)
        material_name = self.table.item(actual_row, self.COL_MATERIAL).text()
        confirm = QMessageBox.question(
            self, "Remove from inventory", f'Remove "{material_name}" from inventory?'
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_inventory_item(self._conn, material_id)
        except (ValueError, sqlite3.Error) as exc:
            # Leave the row in place: it is still tracked in the database, so
            # removing it from the table would show a state that isn't real.
            report_write_failure(
                self,
                "Couldn't remove from inventory",
                exc,
                summary=f'"{material_name}" is still in your inventory.',
            )
            return
        self.table.removeRow(actual_row)
        self.inventoryChanged.emit()

    # -- receiving -------------------------------------------------------------

    def _on_receive_clicked(self) -> None:
        dialog = ReceiveStockDialog(self._conn, self._cache, self)
        if dialog.exec():
            self.reload()
            self.inventoryChanged.emit()

    def _on_buy_list_clicked(self) -> None:
        BuyListDialog(self._conn, self).exec()

    def _on_suppliers_clicked(self) -> None:
        dialog = SuppliersDialog(self._conn, self)
        dialog.exec()
        # Names may have changed or a supplier gone: reload the row combos, and
        # tell the shopping list, which prints the name.
        self.reload()
        self.inventoryChanged.emit()

    # -- add new ---------------------------------------------------------------

    def _on_add_clicked(self) -> None:
        material_id = self.new_material_field.current_material_id()
        if material_id is None:
            typed = self.new_material_field.current_text().strip()
            if typed:
                dialog = AddMaterialDialog(self._cache, initial_name=typed, parent=self)
                if dialog.exec() and dialog.created_material is not None:
                    self.new_material_field.select_material(dialog.created_material)
                    material_id = dialog.created_material.id
            if material_id is None:
                QMessageBox.information(
                    self, "Pick a material", "Search for and select a material before adding it to inventory."
                )
                return

        existing_ids = {self._material_id_of_row(r) for r in range(self.table.rowCount())}
        if material_id in existing_ids:
            QMessageBox.information(
                self, "Already tracked",
                "That material is already in inventory -- edit its row above instead of adding it twice.",
            )
            return

        unit = self.new_unit_combo.currentText().strip() or "lb"
        threshold = self.new_threshold_spin.value() if self.new_threshold_enabled.isChecked() else None
        try:
            record_stock_edit(
                self._conn, material_id, self.new_quantity_spin.value(), unit, threshold,
                note="Added in the Inventory screen.",
            )
        except (ValueError, sqlite3.Error) as exc:
            # Report and leave the add form as the user left it, so nothing
            # typed is lost and the row doesn't appear in the table until it
            # really exists.
            report_write_failure(self, "Couldn't add to inventory", exc)
            return

        # Clear through the field so its resolved material id goes with the
        # text; a bare line_edit.clear() leaves the last material selected.
        self.new_material_field.set_material(None)
        self.new_quantity_spin.setValue(0.0)
        self.new_threshold_enabled.setChecked(False)
        self.new_threshold_spin.setValue(0.0)

        self.reload()
        self.inventoryChanged.emit()
