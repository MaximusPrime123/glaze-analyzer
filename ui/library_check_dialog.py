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

from core.library_health import (
    DUPLICATE_MATERIALS,
    LOW_STOCK,
    MATERIALS_AUDIT,
    STARTER_ALIASES,
    STALE_BACKUP,
    UNUSED_PHOTOS,
    LibraryCheck,
    check_library,
    summarise,
)
from ui.guide import open_user_guide
from ui.screen_fit import screen_room
from ui.table_cells import tooltip_cells

COL_CHECK = 0
COL_ITEM = 1
COL_DETAIL = 2
COL_FIX = 3

DEFAULT_WIDTH = 1000
DEFAULT_HEIGHT = 520

ITEM_WIDTH = 220
ITEM_NARROWEST = 120
REASON_NARROWEST = 200

# Every check has a place to go: a screen, a dialog, or the command that
# makes the backup or adds the starter names. The backup asks before it
# writes, and the alias command shows its plan before it writes.
OPEN_TARGETS = frozenset(
    {
        MATERIALS_AUDIT,
        DUPLICATE_MATERIALS,
        STALE_BACKUP,
        UNUSED_PHOTOS,
        LOW_STOCK,
        STARTER_ALIASES,
    }
)


class LibraryCheckDialog(QDialog):
    """List what needs a fix, and where each fix is."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        db_path: Path | str,
        parent: QWidget | None = None,
        now: datetime | None = None,
        backup_stale_days: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Check my library")
        # At 150% scaling this window was wider and taller than the screen.
        # Take the size asked for, or what the screen has, whichever is less.
        room_width, room_height = screen_room()
        self.resize(min(DEFAULT_WIDTH, room_width), min(DEFAULT_HEIGHT, room_height))
        self._widths_set = False
        self._conn = conn
        self._db_path = Path(db_path)
        self._now = now
        self._backup_stale_days = backup_stale_days
        self.checks: list[LibraryCheck] = []
        self._row_checks: list[str] = []
        # Set to (check key, item) when a row is opened, for the caller to act on.
        self.requested: tuple[str, str] | None = None

        intro = QLabel(
            "Six checks, read-only. Each row names the window or menu item that "
            "fixes it. Double-click a row to go there. Nothing here changes your "
            "library.",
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
        # that is left. The item is held to a width: one long photo path would
        # otherwise take half the table. Text wraps rather than ending in an
        # ellipsis, because a row is no use if its reason is hidden.
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_ITEM, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(COL_DETAIL, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_FIX, QHeaderView.ResizeMode.ResizeToContents)
        header.sectionResized.connect(self._fit_rows)
        self.table.setColumnWidth(COL_ITEM, ITEM_WIDTH)
        self.table.setWordWrap(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAccessibleName("Library check results")
        self.table.setAccessibleDescription(
            "One row per problem: the check that found it, the item, what is "
            "wrong, and where to fix it. Double-click a row to go there."
        )
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)

        self.recheck_button = QPushButton("&Re-check", self)
        self.recheck_button.clicked.connect(self.refresh)
        self.recheck_button.setAccessibleName("Run the six checks again")
        self.recheck_button.setDefault(True)

        self.guide_button = QPushButton("&Guide", self)
        self.guide_button.setToolTip("Open the user guide")
        self.guide_button.setAccessibleName("Open the user guide")
        self.guide_button.clicked.connect(lambda: open_user_guide(self))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        actions = QHBoxLayout()
        actions.addWidget(self.recheck_button)
        actions.addWidget(self.guide_button)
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

    def _on_row_double_clicked(self, row: int, _column: int) -> None:
        """Close the window and ask for the place that fixes this row."""
        if row >= len(self._row_checks):
            return
        key = self._row_checks[row]
        cell = self.table.item(row, COL_ITEM)
        if key not in OPEN_TARGETS or cell is None:
            return
        self.requested = (key, cell.text())
        self.accept()

    def showEvent(self, event) -> None:
        """Fit the table once the window is laid out."""
        super().showEvent(event)
        self._fit_rows()

    def _fit_rows(self, *_args) -> None:
        """Refit the table after the widths settle, and set the columns once."""
        QTimer.singleShot(0, self._fit_table)

    def _fit_table(self) -> None:
        """Fit the columns, once, then the height of every row."""
        if not self._widths_set:
            self._widths_set = True
            self._fit_columns()
        self._measure_rows()

    def _fit_columns(self) -> None:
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
        room = screen_room()[0]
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

    def refresh(self) -> None:
        """Run all six checks and rebuild the table."""
        self.checks = check_library(
            self._conn,
            self._db_path,
            now=self._now,
            max_age_days=self._backup_stale_days,
        )
        self.summary_label.setText(summarise(self.checks))

        rows = [(check, row) for check in self.checks for row in check.rows]
        self._row_checks = [check.key for check, _row in rows]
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
