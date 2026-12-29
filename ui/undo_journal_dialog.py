"""
Undo history for bulk operations.

The editor's undo covers typing; this covers the operations that rewrite the
whole library at once (material merge, spreadsheet import, bulk tag apply).
It is deliberately its own dialog rather than a Ctrl+Z shortcut: undoing one
of these is a big, state-wide action, so it names what it will undo and asks.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import phone_import
from core.undo_journal import UndoPoint, list_undo_points, restore_point
from ui.table_cells import compact_table, tooltip_cells


class UndoJournalDialog(QDialog):
    """Browse recent bulk operations and roll one back."""

    # Emitted with the label of the operation that was undone.
    undone = Signal(str)
    # Emitted after the list changes (undo, refresh), for the host to redraw.
    points_changed = Signal()

    def __init__(self, conn: sqlite3.Connection, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Undo Bulk Change")
        self.resize(620, 420)
        self._conn = conn
        self._points: list[UndoPoint] = []

        # Injectable so tests (and a future headless flow) never open a modal.
        self.confirm: Callable[[str, str], bool] = self._ask_confirmation
        self.notify_error: Callable[[str, str], None] = lambda title, text: QMessageBox.critical(
            self, title, text
        )

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Only bulk operations appear here: a material merge, a library "
            "import, a bulk tag change, or a phone import. Undoing one restores "
            "the library as it was just before that operation, and discards any "
            "newer bulk change made since. Recipe revisions and photos are "
            "untouched."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.empty_label = QLabel(
            "Nothing to undo. Bulk operations you run will show up here.", self
        )
        self.empty_label.setWordWrap(True)
        self.empty_label.setStyleSheet("color: #666;")
        layout.addWidget(self.empty_label)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["When", "Operation", "Rows"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # An operation label can be long, so it takes the width and elides;
        # the timestamp and the row count fit their text.
        compact_table(self.table, fit_columns=(0, 2), stretch_columns=(1,))
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        # Says what happened to a phone copy after an undo, when there was one.
        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.undo_button = QPushButton("Undo selected change", self)
        self.undo_button.clicked.connect(self.undo_selected)
        buttons.addWidget(self.undo_button)
        buttons.addStretch(1)
        refresh_button = QPushButton("Refresh", self)
        refresh_button.clicked.connect(self.refresh)
        buttons.addWidget(refresh_button)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self.refresh()

    # -- data ----------------------------------------------------------
    def refresh(self) -> None:
        self._points = list_undo_points(self._conn)
        self.table.setRowCount(len(self._points))
        for row, point in enumerate(self._points):
            when = QTableWidgetItem(point.created_at)
            when.setData(Qt.ItemDataRole.UserRole, point.id)
            self.table.setItem(row, 0, when)
            self.table.setItem(row, 1, QTableWidgetItem(point.label))
            rows_item = QTableWidgetItem(f"{point.row_count:,}")
            rows_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 2, rows_item)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
        self.table.setVisible(bool(self._points))
        self.empty_label.setVisible(not self._points)
        self._update_buttons()

    def selected_point(self) -> Optional[UndoPoint]:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._points):
            return None
        return self._points[row]

    def _update_buttons(self) -> None:
        self.undo_button.setEnabled(self.selected_point() is not None)

    # -- actions -------------------------------------------------------
    def undo_selected(self) -> str:
        """Restore the selected point; returns its label ("" when nothing selected)."""
        point = self.selected_point()
        if point is None:
            return ""
        question = (
            f"Undo \"{point.label}\"?\n\n"
            "The library goes back to how it was just before that operation. "
            "Any bulk change made after it is discarded. Recipe revisions and "
            "photo files are not affected."
        )
        if not self.confirm("Undo this change?", question):
            return ""
        try:
            label = restore_point(self._conn, point.id)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self.notify_error("Couldn't undo that change", str(exc))
            self.refresh()
            return ""
        self.refresh()
        self._offer_copy_removal(point.id)
        self.points_changed.emit()
        self.undone.emit(label)
        return label

    def _offer_copy_removal(self, point_id: int) -> None:
        """Ask once whether to remove the copy a phone import kept."""
        self.status_label.setVisible(False)
        copies = phone_import.copies_for_point(self._conn, point_id)
        if not copies:
            return
        names = "\n".join(path.name for path in copies)
        folder = copies[0].parent.name
        if not self.confirm(
            "Remove the phone copy too?",
            f"The undo took the imported recipes back, but the copy the import "
            f"kept is still in {folder}:\n\n{names}\n\nRemove it? That file "
            "could not be brought in again.",
        ):
            return
        removed = phone_import.remove_copies(self._conn, point_id)
        if removed:
            word = "copy" if len(removed) == 1 else "copies"
            self.status_label.setText(
                f"Removed {len(removed)} {word} from {folder}."
            )
            self.status_label.setVisible(True)

    def _ask_confirmation(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
