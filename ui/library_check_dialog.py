"""
Library check: the six health checks in one list.

Each check already has a screen, a dialog or a menu entry of its own. This
window asks all of them at once so a problem cannot hide behind a menu you
forgot to open. It only reads; every row names the place that can fix it.

The table shows problems, not passed checks, because a list of six ticks is
longer to read than one line saying the rest are clear. The summary line carries
that count, including the checks that found nothing.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.library_health import LibraryCheck, check_library, summarise
from ui.table_cells import compact_table, tooltip_cells

COL_CHECK = 0
COL_ITEM = 1
COL_DETAIL = 2
COL_FIX = 3


class LibraryCheckDialog(QDialog):
    """List what needs a fix, and where each fix is."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        db_path: Path | str,
        parent: QWidget | None = None,
        now: datetime | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Check my library")
        self.resize(900, 480)
        self._conn = conn
        self._db_path = Path(db_path)
        self._now = now
        self.checks: list[LibraryCheck] = []

        intro = QLabel(
            "Six read-only checks in one list. Each row names the window or menu "
            "item that fixes it. Nothing here changes your library.",
            self,
        )
        intro.setWordWrap(True)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("Library check summary")
        self.summary_label.setAccessibleDescription(
            "How many problems were found, and which checks found them."
        )

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Check", "Item", "What is wrong", "Where to fix it"])
        # The check and the item take their own width; the explanation and the
        # fix share the rest, so a long photo path cannot push the fix off.
        compact_table(
            self.table,
            fit_columns=(COL_CHECK, COL_ITEM),
            stretch_columns=(COL_DETAIL, COL_FIX),
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAccessibleName("Library check results")
        self.table.setAccessibleDescription(
            "One row per problem: the check that found it, the item, what is "
            "wrong, and where to fix it."
        )

        self.recheck_button = QPushButton("&Re-check", self)
        self.recheck_button.clicked.connect(self.refresh)
        self.recheck_button.setAccessibleName("Run the six checks again")
        self.recheck_button.setDefault(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        actions = QHBoxLayout()
        actions.addWidget(self.recheck_button)
        actions.addStretch(1)
        actions.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table, 1)
        layout.addLayout(actions)

        self.setTabOrder(self.table, self.recheck_button)
        self.table.setFocus()

        self.refresh()

    def refresh(self) -> None:
        """Run all six checks and rebuild the table."""
        self.checks = check_library(self._conn, self._db_path, now=self._now)
        self.summary_label.setText(summarise(self.checks))

        rows = [(check, row) for check in self.checks for row in check.rows]
        self.table.setRowCount(max(len(rows), 1))
        if not rows:
            self.table.setItem(0, COL_CHECK, QTableWidgetItem("Nothing to fix."))
        for position, (check, row) in enumerate(rows):
            self.table.setItem(position, COL_CHECK, QTableWidgetItem(check.title))
            self.table.setItem(position, COL_ITEM, QTableWidgetItem(row.item))
            self.table.setItem(position, COL_DETAIL, QTableWidgetItem(row.detail))
            self.table.setItem(position, COL_FIX, QTableWidgetItem(check.fix))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
