"""
Clay Bodies tab: browse/add/edit/delete the user's tracked clay bodies
(name, cone range, COE, recipe, notes), mirroring materials_browser.py's
shape -- Edit/Delete sit next to Name for reachability, same reasoning as
that tab. Emits `changed` whenever the list is modified so the
Chemistry panel's clay-body picker (compatibility/crazing-shivering
check) can refresh without this screen needing to know about it
directly.

When a clay body links a saved recipe, the selected row is placed on the
Fabbri & Fiori geochemical ternary diagram under the table.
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
    QMessageBox,
)

from core.chemistry.fabbri_fiori import fabbri_fiori_for_recipe
from core.models import list_clay_bodies, delete_clay_body, list_recipes
from ui.error_reporting import report_write_failure
from ui.clay_body_dialog import ClayBodyDialog
from ui.fabbri_fiori_widget import FabbriFioriWidget
from ui.table_cells import compact_table, tooltip_cells

COL_NAME = 0
COL_EDIT = 1
COL_DELETE = 2
COL_CONE_RANGE = 3
COL_COE = 4
COL_RECIPE = 5
COL_NOTES = 6


class ClayBodiesScreen(QWidget):
    changed = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._bodies = []
        self._recipe_names: dict[int, str] = {}

        add_btn = QPushButton("+ Add clay body…", self)
        add_btn.clicked.connect(self._on_add_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("<b>Clay Bodies</b>", self))
        header_row.addStretch(1)
        header_row.addWidget(add_btn)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(["Name", "", "", "Cone range", "COE (x10⁻⁷/°C)", "Recipe", "Notes"])
        compact_table(self.table, stretch_columns=(COL_NAME,))
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_CONE_RANGE, 90)
        self.table.setColumnWidth(COL_COE, 110)
        self.table.setColumnWidth(COL_RECIPE, 120)
        self.table.setColumnWidth(COL_NOTES, 160)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._update_diagram)

        self.diagram_chart = FabbriFioriWidget(self)
        self.diagram_caption = QLabel(self)
        self.diagram_caption.setWordWrap(True)
        self.diagram_caption.setStyleSheet("color: #333;")
        self.diagram_footnote = QLabel(
            "Other oxides = all remaining oxides in the recipe analysis "
            "(Fe2O3, TiO2, CaO, MgO, Na2O, K2O and minor oxides). "
            "Regions are indicative fields after Fabbri & Fiori (1985); "
            "the Cambodia field follows Ngun et al. (2011).",
            self,
        )
        self.diagram_footnote.setWordWrap(True)
        self.diagram_footnote.setStyleSheet("color: #666; font-size: 10px;")

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(QLabel("<b>Fabbri & Fiori diagram</b>", self))
        layout.addWidget(self.diagram_chart)
        layout.addWidget(self.diagram_caption)
        layout.addWidget(self.diagram_footnote)

        self.refresh()

    def refresh(self, select_id: Optional[int] = None) -> None:
        bodies = list_clay_bodies(self._conn)
        self._bodies = bodies
        recipes = list_recipes(self._conn)
        self._recipe_names = {recipe.id: recipe.name for recipe in recipes}
        self.count_label.setText(f"{len(bodies)} clay bod{'y' if len(bodies) == 1 else 'ies'}")

        wanted_id = select_id
        if wanted_id is None:
            wanted_id = self._selected_body_id()

        self.table.blockSignals(True)
        self.table.setRowCount(len(bodies))
        for row, cb in enumerate(bodies):
            self.table.setItem(row, COL_NAME, QTableWidgetItem(cb.name))

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(lambda checked=False, cbid=cb.id: self._on_edit_clicked(cbid))
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip(f"Delete {cb.name}")
            delete_btn.clicked.connect(lambda checked=False, cbid=cb.id, name=cb.name: self._on_delete_clicked(cbid, name))
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_CONE_RANGE, QTableWidgetItem(cb.cone_range or "—"))
            self.table.setItem(row, COL_COE, QTableWidgetItem(f"{cb.coe:g}" if cb.coe is not None else "—"))
            recipe_name = self._recipe_names.get(cb.recipe_id) if cb.recipe_id else None
            self.table.setItem(row, COL_RECIPE, QTableWidgetItem(recipe_name or "—"))
            self.table.setItem(row, COL_NOTES, QTableWidgetItem(cb.notes or ""))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

        selected_row = None
        if wanted_id is not None:
            for row, cb in enumerate(bodies):
                if cb.id == wanted_id:
                    selected_row = row
                    break
        if selected_row is None:
            for row, cb in enumerate(bodies):
                if cb.recipe_id is not None:
                    selected_row = row
                    break
        if selected_row is None and bodies:
            selected_row = 0
        if selected_row is not None:
            self.table.selectRow(selected_row)
        self.table.blockSignals(False)
        self._update_diagram()

    def _selected_body_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if 0 <= row < len(self._bodies):
            return self._bodies[row].id
        return None

    def _selected_body(self):
        row = self.table.currentRow()
        if 0 <= row < len(self._bodies):
            return self._bodies[row]
        return None

    def _update_diagram(self) -> None:
        body = self._selected_body()
        position = None
        if body is None:
            text = "Select a clay body to see its Fabbri and Fiori position."
        elif body.recipe_id is None:
            text = f"{body.name} has no recipe. Choose Edit and pick a Recipe to plot it on the diagram."
        else:
            position = fabbri_fiori_for_recipe(self._conn, body.recipe_id)
            if not position.in_triangle:
                text = " ".join(position.warnings) or "This clay body cannot be placed on the diagram."
            else:
                recipe_name = self._recipe_names.get(body.recipe_id, "Recipe")
                verdict = (
                    "Lands in: " + ", ".join(position.regions) + "."
                    if position.regions
                    else "Outside the named regions."
                )
                text = (
                    f"{body.name} ({recipe_name}): SiO2 {position.sio2_pct:.1f}%, "
                    f"Al2O3 {position.al2o3_pct:.1f}%, other oxides {position.other_pct:.1f}%. {verdict}"
                )
                if position.warnings:
                    text += " " + " ".join(position.warnings)
        self.diagram_chart.set_position(position)
        self.diagram_caption.setText(text)
        self.diagram_chart.setAccessibleDescription(text)

    def _other_names_lower(self, excluding_id: Optional[int]) -> set[str]:
        return {cb.name.lower() for cb in list_clay_bodies(self._conn) if cb.id != excluding_id}

    def _on_add_clicked(self) -> None:
        dialog = ClayBodyDialog(self._conn, other_names_lower=self._other_names_lower(None), parent=self)
        if dialog.exec() and dialog.saved_clay_body is not None:
            self.refresh(select_id=dialog.saved_clay_body.id)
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
            self.refresh(select_id=dialog.saved_clay_body.id)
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
