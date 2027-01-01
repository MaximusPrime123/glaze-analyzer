"""
Glaze Buckets tab: the buckets of mixed glaze in the studio, with the recipe
each one holds, its mix date, batch size, specific gravity and how much is
left. Edit/Delete sit next to the recipe name, the same reachable place the
Clay Bodies tab uses, and the amount left is an editable field rather than a
separate "use some" action -- a potter adjusts it after a glaze session.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.buckets import (
    Bucket,
    bucket_cannot_reach_note,
    delete_bucket,
    list_buckets,
    remaining_percent,
)
from core.models import list_recipes
from ui.bucket_dialog import BucketDialog
from ui.error_reporting import report_write_failure
from ui.settings import AppSettings
from ui.table_cells import compact_table, tooltip_cells

COL_RECIPE = 0
COL_EDIT = 1
COL_DELETE = 2
COL_MIXED = 3
COL_BATCH = 4
COL_SG = 5
COL_LEFT = 6
COL_SHARE = 7
COL_NOTES = 8


class _WrapRecipeDelegate(QStyledItemDelegate):
    """Wrap the Recipe text so the cannot-reach marker shows in full.

    compact_table turns word wrap off for the table, so this delegate asks
    for wrapping on the Recipe column only and reports the wrapped height.
    """

    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        size = super().sizeHint(option, index)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        table = self.parent()
        if not text or not isinstance(table, QTableWidget):
            return size
        width = max(1, table.columnWidth(index.column()) - 8)
        bounds = option.fontMetrics.boundingRect(
            QRect(0, 0, width, 10_000),
            int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft),
            text,
        )
        size.setHeight(max(size.height(), bounds.height() + 8))
        return size


class BucketsScreen(QWidget):
    changed = Signal()

    def __init__(
        self,
        conn,
        parent: Optional[QWidget] = None,
        settings: Optional[AppSettings] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._settings = settings

        self.add_button = QPushButton("+ New bucket…", self)
        self.add_button.clicked.connect(self._on_add_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("<b>Glaze Buckets</b>", self))
        header_row.addStretch(1)
        header_row.addWidget(self.add_button)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels(
            ["Recipe", "", "", "Mixed", "Batch (g)", "SG", "Left (g)", "Left %", "Notes"]
        )
        compact_table(self.table, stretch_columns=(COL_RECIPE,))
        self.table.setItemDelegateForColumn(COL_RECIPE, _WrapRecipeDelegate(self.table))
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_MIXED, 68)
        self.table.setColumnWidth(COL_BATCH, 60)
        self.table.setColumnWidth(COL_SG, 36)
        self.table.setColumnWidth(COL_LEFT, 54)
        self.table.setColumnWidth(COL_SHARE, 46)
        self.table.setColumnWidth(COL_NOTES, 44)

        self.table.verticalHeader().setVisible(False)
        self._rows_timer = QTimer(self)
        self._rows_timer.setSingleShot(True)
        self._rows_timer.timeout.connect(self.table.resizeRowsToContents)
        self.table.viewport().installEventFilter(self)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table)

        self.refresh()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            # The Recipe column stretches, so its wrapped text needs a new row
            # height after the column widths settle.
            self._rows_timer.start(0)
        return super().eventFilter(watched, event)

    def refresh(self) -> None:
        buckets = list_buckets(self._conn)
        recipes = {recipe.id: recipe for recipe in list_recipes(self._conn)}
        self.count_label.setText(
            f"{len(buckets)} bucket{'s' if len(buckets) != 1 else ''}"
        )
        has_recipes = bool(recipes)
        self.add_button.setEnabled(has_recipes)
        self.add_button.setToolTip(
            "" if has_recipes else "Save a recipe first: a bucket holds one."
        )

        self.table.setRowCount(len(buckets))
        for row, bucket in enumerate(buckets):
            recipe = recipes.get(bucket.recipe_id)
            name = recipe.name if recipe is not None else "Unknown recipe"
            note = bucket_cannot_reach_note(
                bucket, recipe.dry_material_sg if recipe is not None else None
            )
            self.table.setItem(
                row,
                COL_RECIPE,
                QTableWidgetItem(name if note is None else f"{name}  \u00b7  {note}"),
            )

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(
                lambda checked=False, bucket_id=bucket.id: self._on_edit_clicked(bucket_id)
            )
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip("Delete this bucket record")
            delete_btn.clicked.connect(
                lambda checked=False, bucket_id=bucket.id, name=recipe.name if recipe is not None else "this bucket": self._on_delete_clicked(bucket_id, name)
            )
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_MIXED, QTableWidgetItem(bucket.mixed_on or "—"))
            self.table.setItem(
                row, COL_BATCH, QTableWidgetItem(_grams(bucket.batch_grams))
            )
            self.table.setItem(
                row,
                COL_SG,
                QTableWidgetItem(
                    f"{bucket.specific_gravity:.2f}"
                    if bucket.specific_gravity is not None
                    else "—"
                ),
            )
            self.table.setItem(row, COL_LEFT, QTableWidgetItem(_grams(bucket.grams_left)))
            share = remaining_percent(bucket)
            self.table.setItem(
                row, COL_SHARE, QTableWidgetItem("—" if share is None else f"{share:g}%")
            )
            self.table.setItem(row, COL_NOTES, QTableWidgetItem(bucket.notes or ""))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

    def _on_add_clicked(self) -> None:
        dialog = BucketDialog(self._conn, parent=self, settings=self._settings)
        if dialog.exec() and dialog.saved_bucket is not None:
            self.refresh()
            self.changed.emit()

    def _on_edit_clicked(self, bucket_id: int) -> None:
        existing = next((b for b in list_buckets(self._conn) if b.id == bucket_id), None)
        if existing is None:
            return  # deleted from under us -- nothing to edit
        dialog = BucketDialog(
            self._conn, existing_bucket=existing, parent=self, settings=self._settings
        )
        if dialog.exec() and dialog.saved_bucket is not None:
            self.refresh()
            self.changed.emit()

    def _on_delete_clicked(self, bucket_id: int, recipe_name: str) -> None:
        confirm = QMessageBox.question(
            self,
            "Delete bucket",
            f"Remove the {recipe_name} bucket from the list? The recipe is not touched.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_bucket(self._conn, bucket_id)
        except sqlite3.Error as exc:
            report_write_failure(
                self, "Couldn't delete the bucket", exc, summary="The bucket is still listed."
            )
            return
        self.refresh()
        self.changed.emit()


def _grams(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:,.0f}"
