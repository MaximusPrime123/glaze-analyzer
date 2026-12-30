"""
Materials trust audit screen.

A read-only list of the materials whose oxide analysis cannot be trusted, and
which recipes are affected by each. The audit itself lives in
core/materials_audit.py; this screen is the place to see it, filter it, and
jump straight into fixing the analysis with the same edit dialog the Materials
Database tab uses.

Editing a material matters here more than anywhere else, because the row that
brought you to this screen is usually the reason: a missing oxide, a LOI that
was never recorded, or a hand-entered figure nobody has confirmed against a
supplier sheet.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from core.material_lookup import apply_analysis_fill, plan_analysis_fill
from core.materials_audit import AuditFinding, audit_materials, summarise
from ui.add_material_dialog import AddMaterialDialog
from ui.analysis_fill_dialog import AnalysisFillDialog
from ui.bulk_operation import BulkOperationError, run_bulk_operation
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.table_cells import compact_table, tooltip_cells

COL_SEVERITY = 0
COL_MATERIAL = 1
COL_PROBLEM = 2
COL_USED_IN = 3

_SEVERITY_LABEL = {"high": "High", "medium": "Medium", "low": "Low"}


class MaterialsAuditScreen(QWidget):
    """Findings table with a filter and an Edit action per material."""

    # Emitted after a material is edited here, so other panels holding their
    # own copy of the analysis (the materials cache broadcasts a refresh, but
    # the chemistry tab's current recipe is recomputed by the main window)
    # can follow.
    changed = Signal()

    def __init__(self, conn: sqlite3.Connection, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache
        self._findings: list[AuditFinding] = []

        title = QLabel("<b>Materials trust audit</b>", self)
        explanation = QLabel(
            "Every chemistry number comes from these analyses. This lists the "
            "materials used in a saved recipe whose analysis is missing, does "
            "not add up to about 100%, or has never been confirmed.",
            self,
        )
        explanation.setWordWrap(True)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter by material, problem or recipe…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)

        recheck_btn = QPushButton("Re-check", self)
        recheck_btn.setToolTip("Run the audit again (materials may have changed in another tab)")
        recheck_btn.clicked.connect(self.refresh)

        self.fill_btn = QPushButton("Fill analyses…", self)
        self.fill_btn.setToolTip(
            "Fill missing or untrusted analyses from your library and the starter "
            "list. Shows a preview before saving."
        )
        self.fill_btn.setAccessibleName("Fill missing or untrusted material analyses")
        self.fill_btn.setEnabled(False)
        self.fill_btn.clicked.connect(self._on_fill_analyses)

        self.edit_btn = QPushButton("Edit material…", self)
        self.edit_btn.setEnabled(False)
        self.edit_btn.clicked.connect(self._on_edit_clicked)

        buttons = QHBoxLayout()
        buttons.addWidget(self.filter_edit, 1)
        buttons.addWidget(recheck_btn)
        buttons.addWidget(self.fill_btn)
        buttons.addWidget(self.edit_btn)

        self.summary_label = QLabel(self)
        self.summary_label.setStyleSheet("color: #666;")
        self.summary_label.setWordWrap(True)

        self.fill_status_label = QLabel(self)
        self.fill_status_label.setStyleSheet("color: #1b5e20;")
        self.fill_status_label.setWordWrap(True)
        self.fill_status_label.setVisible(False)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Severity", "Material", "Problem", "Used in"])
        # Severity and material name take only their own width; the problem and
        # the recipes it affects share the rest.
        compact_table(
            self.table,
            fit_columns=(COL_SEVERITY, COL_MATERIAL),
            stretch_columns=(COL_PROBLEM, COL_USED_IN),
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(lambda _item: self._on_edit_clicked())

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(explanation)
        layout.addLayout(buttons)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.fill_status_label)
        layout.addWidget(self.table, 1)

        self.refresh()

    # -- data -----------------------------------------------------------------

    def refresh(self) -> None:
        """Re-run the audit and rebuild the table."""
        self._findings = audit_materials(self._conn)
        self.summary_label.setText(summarise(self._findings))
        self.fill_btn.setEnabled(bool(self._findings))
        self.fill_status_label.clear()
        self.fill_status_label.setVisible(False)
        self._apply_filter()

    def _visible_findings(self) -> list[AuditFinding]:
        needle = self.filter_edit.text().strip().lower()
        if not needle:
            return list(self._findings)
        return [
            finding
            for finding in self._findings
            if needle in finding.material_name.lower()
            or needle in finding.detail.lower()
            or needle in finding.code.lower()
            or needle in finding.used_in.lower()
        ]

    def _apply_filter(self, _text: str = "") -> None:
        findings = self._visible_findings()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for finding in findings:
            row = self.table.rowCount()
            self.table.insertRow(row)
            severity_item = QTableWidgetItem(_SEVERITY_LABEL.get(finding.severity, finding.severity))
            severity_item.setData(Qt.ItemDataRole.UserRole, finding.material_id)
            if finding.severity == "high":
                severity_item.setForeground(QColor("#b00020"))
            elif finding.severity == "medium":
                severity_item.setForeground(QColor("#8a6d00"))
            self.table.setItem(row, COL_SEVERITY, severity_item)
            self.table.setItem(row, COL_MATERIAL, QTableWidgetItem(finding.material_name))
            self.table.setItem(row, COL_PROBLEM, QTableWidgetItem(finding.detail))
            self.table.setItem(row, COL_USED_IN, QTableWidgetItem(finding.used_in))
        self.table.blockSignals(False)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
        self._on_selection_changed()

    # -- actions --------------------------------------------------------------

    def selected_material_id(self) -> Optional[int]:
        items = self.table.selectedItems()
        if not items:
            return None
        row = items[0].row()
        severity_item = self.table.item(row, COL_SEVERITY)
        return severity_item.data(Qt.ItemDataRole.UserRole) if severity_item else None

    def select_material(self, material_id: int) -> bool:
        """Clear the filter, then select the row for one material."""
        self.filter_edit.clear()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, COL_SEVERITY)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == material_id:
                self.table.selectRow(row)
                self.table.scrollToItem(item)
                return True
        return False

    def _on_selection_changed(self) -> None:
        self.edit_btn.setEnabled(self.selected_material_id() is not None)

    def _on_edit_clicked(self) -> None:
        material_id = self.selected_material_id()
        if material_id is None:
            return
        material = self._cache.by_id(material_id)
        if material is None:
            self.refresh()
            return
        dialog = AddMaterialDialog(self._cache, existing_material=material, parent=self)
        if not dialog.exec():
            return
        # AddMaterialDialog refreshes the shared cache on save. Re-running the
        # audit is what actually clears (or keeps) this row.
        self.refresh()
        self.changed.emit()

    def _on_fill_analyses(self) -> None:
        """Preview exact-match fills for the flagged materials, then save them."""
        findings = audit_materials(self._conn)
        proposals, unmatched = plan_analysis_fill(self._cache.materials, findings)
        dialog = AnalysisFillDialog(proposals, unmatched, parent=self)
        if not dialog.exec() or not proposals:
            return
        try:
            _point_id, updated = run_bulk_operation(
                self._conn,
                f"Fill material analyses ({len(proposals)})",
                lambda: apply_analysis_fill(self._conn, proposals),
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            summary = (
                "The fill stopped and the library could not be rolled back."
                if isinstance(exc, BulkOperationError)
                else "Nothing was filled; the library was restored."
            )
            report_write_failure(
                self, "Couldn't fill the material analyses", exc, summary=summary
            )
            self.refresh()
            return
        self._cache.refresh()
        self.refresh()
        self.changed.emit()
        self.fill_status_label.setText(
            f"Filled {updated} material analyses from your library and the starter "
            "list. Use Edit → Undo bulk change… to put them back."
        )
        self.fill_status_label.setVisible(True)
