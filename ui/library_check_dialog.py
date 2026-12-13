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

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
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

ITEM_WIDTH = 220
ITEM_NARROWEST = 120
REASON_NARROWEST = 200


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
        # At 150% scaling this window was wider and taller than the screen.
        # Take the size asked for, or what the screen has, whichever is less.
        width, height = 1000, 520
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            room = screen.availableGeometry()
            width = min(width, room.width() - 24)
            height = min(height, room.height() - 24)
        self.resize(width, height)
        self._sized = False
        self._conn = conn
        self._db_path = Path(db_path)
        self._now = now
        self.checks: list[LibraryCheck] = []

        intro = QLabel(
            "Six checks, read-only. Each row names the window or menu item that "
            "fixes it. Nothing here changes your library.",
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
        # "What is wrong" is the sentence worth reading, so it takes the space
        # that is left. The item is held to a fixed width: one long photo path
        # would otherwise take half the table. Text wraps rather than ending in
        # an ellipsis, because a row is no use if its reason is hidden.
        compact_table(self.table, fit_columns=(COL_CHECK,), stretch_columns=(COL_DETAIL,))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_ITEM, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(COL_FIX, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(COL_ITEM, ITEM_WIDTH)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().sectionResized.connect(self._fit_rows)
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

    def showEvent(self, event) -> None:
        """Fit the table once the window is laid out."""
        super().showEvent(event)
        self._fit_rows()

    def _fit_rows(self, *_args) -> None:
        """Fit the table after the widths settle, and set the widths once."""
        QTimer.singleShot(0, self, self._fit_table)

    def _fit_table(self) -> None:
        """Fit the rows, and once, fit the columns to the screen."""
        if not self._sized:
            self._sized = True
            self._fit_widths()
        self._measure_rows()

    def _measure_rows(self) -> None:
        """Set each row's height to the text it wraps to.

        `resizeRowsToContents` can read a column width the window has not
        applied yet, which leaves rows too short after a resize. Measure
        against the widths the columns have at this moment instead.
        """
        metrics = self.table.fontMetrics()
        pad = 6
        for row in range(self.table.rowCount()):
            height = metrics.height()
            for column in range(self.table.columnCount()):
                item = self.table.item(row, column)
                if item is None or not item.text():
                    continue
                width = max(self.table.columnWidth(column) - pad * 2, 1)
                wrapped = metrics.boundingRect(
                    0, 0, width, 10_000, Qt.TextFlag.TextWordWrap, item.text()
                )
                height = max(height, wrapped.height())
            self.table.setRowHeight(row, height + pad)

    def _fit_widths(self) -> None:
        """Shrink the item column if needed, and set the least width the window uses.

        The check and fix columns take the width their text needs. The item
        gives way first, down to 120 px. The window may then shrink no
        further than the point where the reason column has 200 px, unless
        the screen itself is narrower than that.
        """
        header = self.table.horizontalHeader()
        fixed = header.sectionSize(COL_CHECK) + header.sectionSize(COL_FIX)
        # The scrollbar and the window frame take width the columns cannot use.
        overhead = self.width() - self.table.viewport().width()
        if overhead <= 0:
            overhead = self.table.verticalScrollBar().sizeHint().width() + 20
        screen = QGuiApplication.primaryScreen()
        room = screen.availableGeometry().width() - 24 if screen else self.width()
        item = max(
            ITEM_NARROWEST,
            min(ITEM_WIDTH, room - fixed - REASON_NARROWEST - overhead),
        )
        self.table.setColumnWidth(COL_ITEM, item)
        needed = fixed + item + REASON_NARROWEST + overhead
        if needed > room:
            # The screen cannot hold all four columns side by side, so keep
            # the reason at its least width and let the table scroll sideways.
            header.setSectionResizeMode(COL_DETAIL, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(COL_DETAIL, REASON_NARROWEST)
        self.setMinimumWidth(min(needed, room))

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
        self._fit_rows()
        tooltip_cells(self.table)
