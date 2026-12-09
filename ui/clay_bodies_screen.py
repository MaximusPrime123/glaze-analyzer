"""
Clay Bodies tab: browse/add/edit/delete the user's tracked clay bodies
(name, cone range, COE, notes), mirroring materials_browser.py's shape
-- Edit/Delete sit next to Name for reachability, same reasoning as
that tab. Emits `changed` whenever the list is modified so the
Chemistry panel's clay-body picker (compatibility/crazing-shivering
check) can refresh without this screen needing to know about it
directly.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QMessageBox,
)

from core.models import list_clay_bodies, delete_clay_body
from ui.error_reporting import report_write_failure
from ui.clay_body_dialog import ClayBodyDialog
from ui.table_cells import tooltip_cells

COL_NAME = 0
COL_EDIT = 1
COL_DELETE = 2
COL_CONE_RANGE = 3
COL_COE = 4
COL_NOTES = 5


class ClayBodiesScreen(QWidget):
    changed = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn

        add_btn = QPushButton("+ Add clay body…", self)
        add_btn.clicked.connect(self._on_add_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("<b>Clay Bodies</b>", self))
        header_row.addStretch(1)
        header_row.addWidget(add_btn)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(["Name", "", "", "Cone range", "COE (x10⁻⁷/°C)", "Notes"])
        self.table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_CONE_RANGE, 90)
        self.table.setColumnWidth(COL_COE, 110)
        self.table.setColumnWidth(COL_NOTES, 200)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)

        self.refresh()

    def refresh(self) -> None:
        bodies = list_clay_bodies(self._conn)
        self.count_label.setText(f"{len(bodies)} clay bod{'y' if len(bodies) == 1 else 'ies'}")

        self.table.setRowCount(len(bodies))
        for row, cb in enumerate(bodies):
            name_item = QTableWidgetItem(cb.name)
            name_item.setToolTip(cb.name)
            self.table.setItem(row, COL_NAME, name_item)

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(lambda checked=False, cbid=cb.id: self._on_edit_clicked(cbid))
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip(f"Delete {cb.name}")
            delete_btn.clicked.connect(lambda checked=False, cbid=cb.id, name=cb.name: self._on_delete_clicked(cbid, name))
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_CONE_RANGE, QTableWidgetItem(cb.cone_range or "—"))
            self.table.setItem(row, COL_COE, QTableWidgetItem(f"{cb.coe:g}" if cb.coe is not None else "—"))
            notes_item = QTableWidgetItem(cb.notes or "")
            notes_item.setToolTip(cb.notes or "")
            self.table.setItem(row, COL_NOTES, notes_item)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

    def _other_names_lower(self, excluding_id: Optional[int]) -> set[str]:
        return {cb.name.lower() for cb in list_clay_bodies(self._conn) if cb.id != excluding_id}

    def _on_add_clicked(self) -> None:
        dialog = ClayBodyDialog(self._conn, other_names_lower=self._other_names_lower(None), parent=self)
        if dialog.exec() and dialog.saved_clay_body is not None:
            self.refresh()
            self.changed.emit()

    def _on_edit_clicked(self, clay_body_id: int) -> None:
        existing = next((cb for cb in list_clay_bodies(self._conn) if cb.id == clay_body_id), None)
        if existing is None:
            return  # deleted from under us -- nothing to edit
        dialog = ClayBodyDialog(
            self._conn,
            existing_clay_body=existing,
            other_names_lower=self._other_names_lower(clay_body_id),
            parent=self,
        )
        if dialog.exec() and dialog.saved_clay_body is not None:
            self.refresh()
            self.changed.emit()

    def _on_delete_clicked(self, clay_body_id: int, name: str) -> None:
        confirm = QMessageBox.question(self, "Delete clay body", f'Delete "{name}"? This cannot be undone.')
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_clay_body(self._conn, clay_body_id)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the main window's recipe delete: report it and
            # leave the row in the table, since the body is still in the DB.
            report_write_failure(
                self, "Couldn't delete clay body", exc, summary=f'"{name}" is still in your clay bodies.'
            )
            return
        self.refresh()
        self.changed.emit()
