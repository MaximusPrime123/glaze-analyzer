"""
Small helpers for the tables that draw one line per row.

Those tables turn word wrap off, so a cell whose text is wider than its
column shows an ellipsis instead. `compact_table` sets that up with the
column widths the screen wants; `tooltip_cells` keeps the hidden text
reachable, because every text cell gets a tooltip holding its full text.
"""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QTableWidget


def compact_table(
    table: QTableWidget,
    *,
    fit_columns: Iterable[int] = (),
    stretch_columns: Iterable[int] = (),
) -> None:
    """Draw one line per row, with the given columns sized to fit or stretch.

    `fit_columns` take only the width their longest value needs (counts,
    numbers, short labels). `stretch_columns` share what is left (names and
    the estimate text that can be long). A column in neither list keeps the
    width it had.
    """
    header = table.horizontalHeader()
    for column in fit_columns:
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    for column in stretch_columns:
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)


def tooltip_cells(table: QTableWidget) -> None:
    """Give every text cell a tooltip holding its text.

    A cell that already has a tooltip keeps it: a few screens put a longer
    caption there (the variants table's Stull region, for example), and that
    caption says more than the elided text would.
    """
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            cell = table.item(row, column)
            if cell is not None and not cell.toolTip():
                cell.setToolTip(cell.text())
