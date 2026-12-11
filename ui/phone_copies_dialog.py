"""The copies kept from phone files (File -> Phone import copies...).

A good import copies the phone file into data/phone_imports before it removes
the original, so the same file can be tried again. That folder grows by one file
per import; this window lists what is there and clears all but the newest few.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core import phone_import

# Kept as constants so a test can stand in for QMessageBox and still answer.
YES = QMessageBox.StandardButton.Yes
NO = QMessageBox.StandardButton.No


def _copies_text(count: int) -> str:
    return "1 copy" if count == 1 else f"{count} copies"


class PhoneCopiesDialog(QDialog):
    """See the kept copies, then clear all but the newest few."""

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        self._copies: list[Path] = []

        self.setWindowTitle("Phone import copies")
        self.resize(620, 420)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "A copy of each phone file is kept in data\\phone_imports, so an "
            "import can be tried again: choose the copy with Choose the phone "
            "file… in the import window. Clearing removes the oldest copies "
            f"and keeps the newest {phone_import.KEEP_COPIES}.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["File", "Size", "Saved"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 320)
        self.table.setColumnWidth(1, 90)
        layout.addWidget(self.table, 1)

        self.summary_label = QLabel("", self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        buttons = QDialogButtonBox(self)
        self.clear_button = buttons.addButton(
            f"Delete all but the newest {phone_import.KEEP_COPIES}",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.clear_button.clicked.connect(self.clear_old)
        close_button = buttons.addButton("Close", QDialogButtonBox.ButtonRole.RejectRole)
        close_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

        self._fill()

    def _fill(self) -> None:
        """Read the folder and show what is in it."""
        self._copies = phone_import.saved_copies(self._conn)
        self.table.setRowCount(len(self._copies))
        for index, path in enumerate(self._copies):
            try:
                stat = path.stat()
                size = f"{max(1, round(stat.st_size / 1024))} KB"
                saved = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                size, saved = "0 KB", ""
            for column, text in enumerate((path.name, size, saved)):
                self.table.setItem(index, column, QTableWidgetItem(text))

        keep = phone_import.KEEP_COPIES
        self.clear_button.setEnabled(len(self._copies) > keep)
        if not self._copies:
            self.summary_label.setText("No copies are kept yet.")
        elif len(self._copies) <= keep:
            self.summary_label.setText(
                f"{_copies_text(len(self._copies))} kept. The newest {keep} stay, "
                "so there is nothing to clear."
            )
        else:
            self.summary_label.setText(
                f"{_copies_text(len(self._copies))} kept. Clearing removes the "
                f"{len(self._copies) - keep} oldest and keeps the newest {keep}."
            )

    def clear_old(self) -> None:
        """Delete all but the newest few, after asking."""
        keep = phone_import.KEEP_COPIES
        answer = QMessageBox.question(
            self,
            "Phone import copies",
            f"Delete all but the newest {keep} copies? The recipes already in "
            "your library do not change.",
            YES | NO,
            NO,
        )
        if answer != YES:
            return
        removed = phone_import.prune_copies(self._conn, keep)
        self._fill()
        self.summary_label.setText(
            f"Removed {_copies_text(len(removed))}. The newest {keep} stay."
        )
