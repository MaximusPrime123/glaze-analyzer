"""
Materials Database tab: browse every material in the database (not
scoped to the current recipe or to inventory -- the full set), search/
filter it live, add new materials directly rather than only via the
recipe editor's inline "not found" flow, and edit or delete existing
ones.

Requested after a real bug made it look like the database was missing
standard materials: the recipe editor's search dropdown was silently
capping itself to 50 results (see ui/search_logic.py's MAX_DROPDOWN_RESULTS
fix), so anything alphabetically past roughly "I" was invisible once the
database grew past that. This tab uses ui/search_logic.py's uncapped
filter_materials() directly -- a table with a scrollbar handles any
material count fine, so there's no reason for it to truncate at all.

Deleting a material is blocked up front (not just left to the DB's
foreign-key error) if it's used in any saved recipe -- recipe_items has
ON DELETE RESTRICT specifically so a recipe never silently loses an
ingredient, so this checks for that first and explains which recipes
are in the way rather than surfacing a raw constraint error. A material
only tracked in inventory (ON DELETE CASCADE there) can be deleted
freely; the confirmation just says so, since that inventory row goes
with it.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QMessageBox,
)

from core.models import delete_material, get_inventory_item
from ui.materials_cache import MaterialsCache
from ui.search_logic import filter_materials
from ui.table_cells import tooltip_cells
from ui.add_material_dialog import AddMaterialDialog

# Edit/Delete sit right next to Name (not at the far right) so they're
# still reachable without horizontal scrolling even when the panel is
# narrow -- the informational columns are what scroll instead, since
# browsing them is lower-stakes than reaching the action buttons.
COL_NAME = 0
COL_EDIT = 1
COL_DELETE = 2
COL_CATEGORY = 3
COL_VERIFIED = 4
COL_OXIDES = 5
COL_COST = 6


class MaterialsBrowser(QWidget):
    def __init__(self, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search by name or alias…")
        self.search_edit.textChanged.connect(self._refresh)

        add_btn = QPushButton("+ Add material…", self)
        add_btn.clicked.connect(self._on_add_clicked)

        search_row = QHBoxLayout()
        search_row.addWidget(self.search_edit, stretch=1)
        search_row.addWidget(add_btn)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ["Name", "", "", "Category", "Verified", "Oxide analysis", "Cost"]
        )
        # Only Name stretches -- with Edit/Delete added, two competing
        # stretch columns (Name and Oxide analysis) squeezed both down
        # to unreadable widths. Oxide analysis gets a generous fixed
        # width instead; it's already a truncated summary, so a fixed
        # width with an ellipsis reads fine.
        self.table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_CATEGORY, 75)
        self.table.setColumnWidth(COL_VERIFIED, 55)
        self.table.setColumnWidth(COL_OXIDES, 180)
        self.table.setColumnWidth(COL_COST, 70)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # Qt's default word-wrap made narrow cells (Name, Oxide analysis)
        # balloon into multi-line rows of uneven height -- one row per
        # material reads much better than that in a browsing table.
        # Overflow just truncates with an ellipsis instead.
        self.table.setWordWrap(False)

        layout = QVBoxLayout(self)
        layout.addLayout(search_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)

        self._cache.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        query = self.search_edit.text()
        results = filter_materials(self._cache.materials, query)

        total = len(self._cache.materials)
        if query.strip():
            self.count_label.setText(f"Showing {len(results)} of {total} materials")
        else:
            self.count_label.setText(f"{total} materials")

        self.table.setRowCount(len(results))
        for row, m in enumerate(results):
            name_item = QTableWidgetItem(m.name)
            name_item.setToolTip(m.name)
            self.table.setItem(row, COL_NAME, name_item)

            # Table is fully rebuilt on every refresh (not incrementally
            # edited), so capturing m.id by value in these closures is
            # safe -- no stale-row-index risk the way a persistent,
            # incrementally-edited table would have.
            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(lambda checked=False, mid=m.id: self._on_edit_clicked(mid))
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip(f"Delete {m.name}")
            delete_btn.clicked.connect(lambda checked=False, mid=m.id: self._on_delete_clicked(mid))
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_CATEGORY, QTableWidgetItem(m.category))
            self.table.setItem(row, COL_VERIFIED, QTableWidgetItem("✓" if m.verified else ""))

            if m.oxide_analysis:
                oxide_summary = ", ".join(f"{ox} {pct:g}%" for ox, pct in m.oxide_analysis.items())
            else:
                oxide_summary = "— none entered"
            oxide_item = QTableWidgetItem(oxide_summary)
            oxide_item.setToolTip(oxide_summary)
            self.table.setItem(row, COL_OXIDES, oxide_item)

            if m.cost_per_unit is not None:
                cost_text = f"${m.cost_per_unit:g}/{m.cost_unit}"
            else:
                cost_text = "—"
            self.table.setItem(row, COL_COST, QTableWidgetItem(cost_text))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

    def _on_add_clicked(self) -> None:
        dialog = AddMaterialDialog(self._cache, parent=self)
        dialog.exec()
        # AddMaterialDialog already calls cache.refresh() on success,
        # which fires cache.changed and triggers our own _refresh() --
        # nothing else to do here either way (success or cancel).

    def _on_edit_clicked(self, material_id: int) -> None:
        material = self._cache.by_id(material_id)
        if material is None:
            return  # deleted from under us (e.g. another window) -- nothing to edit
        dialog = AddMaterialDialog(self._cache, existing_material=material, parent=self)
        dialog.exec()
        # Same cache.changed -> _refresh() wiring as _on_add_clicked.

    def _recipes_using_material(self, material_id: int) -> list[str]:
        rows = self._cache.conn.execute(
            """
            SELECT DISTINCT r.name
            FROM recipes r JOIN recipe_items ri ON ri.recipe_id = r.id
            WHERE ri.material_id = ?
            ORDER BY r.name
            """,
            (material_id,),
        ).fetchall()
        return [row["name"] for row in rows]

    def _on_delete_clicked(self, material_id: int) -> None:
        material = self._cache.by_id(material_id)
        if material is None:
            return

        recipes_using_it = self._recipes_using_material(material_id)
        if recipes_using_it:
            QMessageBox.warning(
                self,
                "Can't delete",
                f'"{material.name}" is used in {len(recipes_using_it)} saved recipe(s): '
                f'{", ".join(recipes_using_it)}.\n\n'
                "Remove it from those recipes first, or edit it instead of deleting it.",
            )
            return

        message = f'Delete "{material.name}"? This cannot be undone.'
        inv_item = get_inventory_item(self._cache.conn, material_id)
        if inv_item is not None:
            message += (
                f"\n\nThis will also remove it from your inventory "
                f"({inv_item.quantity:g} {inv_item.unit} on hand)."
            )

        confirm = QMessageBox.question(self, "Delete material", message)
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            delete_material(self._cache.conn, material_id)
        except Exception as exc:  # defensive -- the recipe-usage check above should already catch this
            QMessageBox.warning(self, "Could not delete", f'Could not delete "{material.name}": {exc}')
            return

        self._cache.refresh()
