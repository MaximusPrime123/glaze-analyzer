"""
Photo store cleanup: show what is unreferenced or duplicated, and remove the
unreferenced files.

Nothing here is automatic. A photo file can be temporarily unreferenced while
a firing test is being edited, and a file that is referenced but missing is a
different problem (the status bar reports those). So this is a dialog you open
on purpose, it only deletes files nothing points at, and it says how many
bytes that frees before doing it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.photo_store import duplicates, orphan_photo_paths, remove_orphans, total_size
from core.recipe_files import data_dir
from ui.table_cells import compact_table, tooltip_cells


def _human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class PhotoCleanupDialog(QDialog):
    """Scan the photo folder, list orphans and duplicates, delete orphans."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        parent: Optional[QWidget] = None,
        data_dir_override: Optional[Path] = None,
        confirm: Optional[Callable[[int, str], bool]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Photo cleanup")
        self.resize(720, 460)
        self._conn = conn
        self._data_dir = Path(data_dir_override) if data_dir_override else data_dir(conn)
        self._confirm = confirm or self._ask_confirm
        self.orphan_count = 0
        self.duplicate_group_count = 0

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("Photo store summary")
        self.summary_label.setAccessibleDescription(
            "Space used by photos, with counts of unreferenced files and duplicates."
        )

        self.orphan_table = QTableWidget(0, 2, self)
        self.orphan_table.setHorizontalHeaderLabels(["Unreferenced file", "Size"])
        # A relative path is often long, so the path column takes the width
        # and elides; the size column fits its text.
        compact_table(self.orphan_table, fit_columns=(1,), stretch_columns=(0,))
        self.orphan_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.orphan_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.orphan_table.setAccessibleName("Unreferenced photo files")
        self.orphan_table.setAccessibleDescription(
            "Files in the photo folder that no firing test, uploaded glaze photo or hero photo points at."
        )

        self.duplicates_label = QLabel(self)
        self.duplicates_label.setWordWrap(True)
        self.duplicates_label.setTextFormat(Qt.TextFormat.PlainText)
        self.duplicates_label.setAccessibleName("Duplicate photo groups")
        self.duplicates_label.setAccessibleDescription(
            "Byte-identical copies; cleanup leaves these alone."
        )

        self.rescan_button = QPushButton("&Rescan", self)
        self.rescan_button.clicked.connect(self.rescan)
        self.rescan_button.setAccessibleName("Rescan the photo folder")
        self.rescan_button.setDefault(True)
        self.delete_button = QPushButton("&Delete unreferenced files…", self)
        self.delete_button.clicked.connect(self._on_delete)
        self.delete_button.setAccessibleName("Delete unreferenced photo files")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)

        actions = QHBoxLayout()
        actions.addWidget(self.rescan_button)
        actions.addWidget(self.delete_button)
        actions.addStretch(1)
        actions.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.orphan_table, 1)
        layout.addWidget(self.duplicates_label)
        layout.addLayout(actions)

        self.setTabOrder(self.orphan_table, self.rescan_button)
        self.setTabOrder(self.rescan_button, self.delete_button)
        self.orphan_table.setFocus()

        self.rescan()

    def _ask_confirm(self, count: int, size_text: str) -> bool:
        answer = QMessageBox.question(
            self,
            "Delete unreferenced photos?",
            f"Delete {count} photo file(s) ({size_text}) that no firing test, "
            "uploaded glaze photo or hero photo points at?\n\nFiles still "
            "referenced are never touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def rescan(self) -> None:
        orphans = orphan_photo_paths(self._conn, self._data_dir)
        self.orphan_count = len(orphans)
        groups = duplicates(self._data_dir)
        self.duplicate_group_count = len(groups)
        store_bytes = total_size(self._data_dir)

        self.orphan_table.setRowCount(len(orphans))
        orphan_bytes = 0
        root = self._data_dir
        for row, relative in enumerate(orphans):
            path = root / relative
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            orphan_bytes += size
            self.orphan_table.setItem(row, 0, QTableWidgetItem(relative))
            size_item = QTableWidgetItem(_human_bytes(size))
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.orphan_table.setItem(row, 1, size_item)

        self.orphan_table.resizeRowsToContents()
        tooltip_cells(self.orphan_table)

        self.summary_label.setText(
            f"{store_bytes and (_human_bytes(store_bytes)) or '0 B'} of photos on disk. "
            f"{self.orphan_count} unreferenced file(s), {_human_bytes(orphan_bytes)} "
            f"({self.duplicate_group_count} duplicate group(s))."
        )
        if groups:
            lines = [
                f"• {len(group.paths)} copies of {_human_bytes(group.size)} "
                f"({_human_bytes(group.wasted_bytes)} reclaimable): "
                + ", ".join(group.paths[:3])
                + (" …" if len(group.paths) > 3 else "")
                for group in groups[:5]
            ]
            self.duplicates_label.setText(
                "Identical files — deleting one copy is your call, so cleanup leaves these alone:\n"
                + "\n".join(lines)
            )
        else:
            self.duplicates_label.setText("No byte-identical duplicate photos.")
        self.delete_button.setEnabled(bool(orphans))

    def select_file(self, relative: str) -> bool:
        """Select the row for one file in the list, if it is there."""
        needle = relative.replace("\\", "/")
        for row in range(self.orphan_table.rowCount()):
            item = self.orphan_table.item(row, 0)
            if item is not None and item.text().replace("\\", "/") == needle:
                self.orphan_table.selectRow(row)
                self.orphan_table.scrollToItem(item)
                return True
        return False

    def _on_delete(self) -> None:
        orphans = orphan_photo_paths(self._conn, self._data_dir)
        if not orphans:
            self.rescan()
            return
        bytes_total = 0
        for relative in orphans:
            path = self._data_dir / relative
            try:
                if path.is_file():
                    bytes_total += path.stat().st_size
            except OSError:
                continue
        if not self._confirm(len(orphans), _human_bytes(bytes_total)):
            return
        removed = remove_orphans(self._conn, self._data_dir)
        self.rescan()
        if removed:
            self.summary_label.setText(
                f"Removed {removed} unreferenced file(s). " + self.summary_label.text()
            )
