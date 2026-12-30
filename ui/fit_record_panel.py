"""
Predicted vs recorded fit panel.

A compact read-only table: for each firing of one recipe, the COE risk the app
predicted and the crazing/shivering you actually recorded, with a one-line
agreement count under it. The panel never recomputes chemistry itself -- it
renders `core.fit_record`, so the screen and the tests cannot disagree about
what a prediction was.

Constructible with no database (`FitRecordPanel()`): the empty state is what
the tab shows before a recipe is selected.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.table_cells import compact_table, tooltip_cells

from core.fit_record import (
    AGREES,
    DISAGREES,
    HISTORY_CAVEAT,
    STATUS_LABELS,
    agreement_summary,
    firing_warnings,
    fit_history,
    format_coe_used,
    format_prediction,
    format_summary,
)

COLUMNS = (
    "Date fired",
    "Clay body",
    "COE used",
    "Predicted",
    "Recorded defects",
    "Prediction vs result",
)
PLACEHOLDER = "—"
EMPTY_MESSAGE = "Select a recipe, then log a firing with its clay body to compare prediction with result."
CAPTION = (
    "Crazing and shivering are glaze/body fit failures. This compares the COE "
    "risk predicted for the formulation that was fired with the defects recorded "
    "on the tile -- a disagreement is worth a second look, and agreement is "
    "evidence about your own firings, not a calibration."
)


class FitRecordPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn: Optional[sqlite3.Connection] = None
        self._recipe_id: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.heading = QLabel("Predicted vs recorded fit", self)
        font = self.heading.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        self.heading.setFont(font)
        self.heading.setAccessibleName("Predicted versus recorded fit")
        layout.addWidget(self.heading)

        self.caption = QLabel(CAPTION, self)
        self.caption.setWordWrap(True)
        self.caption.setStyleSheet("color: #555;")
        self.caption.setAccessibleName("What this comparison means")
        layout.addWidget(self.caption)

        self.summary_label = QLabel(EMPTY_MESSAGE, self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("Prediction agreement summary")
        layout.addWidget(self.summary_label)

        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.setAccessibleName("Firings: predicted versus recorded fit")
        self.table.setAccessibleDescription(
            "One row per firing: the predicted COE risk, the defects recorded "
            "on the tile, and whether they agree."
        )
        # One line per firing: the short columns fit their text and the defect
        # list takes the rest of the width and elides.
        compact_table(
            self.table,
            fit_columns=(0, 1, 2, 3, 5),
            stretch_columns=(4,),
        )
        layout.addWidget(self.table, 1)

        self.warnings_label = QLabel("", self)
        self.warnings_label.setWordWrap(True)
        self.warnings_label.setStyleSheet("color: #7a4a00;")
        self.warnings_label.setAccessibleName("Fit warnings")
        self.warnings_label.setVisible(False)
        layout.addWidget(self.warnings_label)

        self.caveat_label = QLabel(HISTORY_CAVEAT, self)
        self.caveat_label.setWordWrap(True)
        self.caveat_label.setStyleSheet("color: #666; font-size: 11px;")
        self.caveat_label.setAccessibleName("About this evidence")
        layout.addWidget(self.caveat_label)

    # -- context -----------------------------------------------------------

    def set_context(self, conn: Optional[sqlite3.Connection], recipe_id: Optional[int]) -> None:
        self._conn = conn
        self._recipe_id = recipe_id
        self.refresh()

    def clear(self) -> None:
        self._conn = None
        self._recipe_id = None
        self.table.setRowCount(0)
        self.summary_label.setText(EMPTY_MESSAGE)
        self.warnings_label.setVisible(False)

    @property
    def recipe_id(self) -> Optional[int]:
        return self._recipe_id

    def row_count(self) -> int:
        return self.table.rowCount()

    # -- rendering ---------------------------------------------------------

    def refresh(self) -> None:
        if self._conn is None or self._recipe_id is None:
            self.clear()
            return
        try:
            history = fit_history(self._conn, self._recipe_id)
            summary = agreement_summary(self._conn, self._recipe_id)
        except sqlite3.Error as exc:
            self.table.setRowCount(0)
            self.summary_label.setText(f"Couldn't read the firing history: {exc}")
            self.warnings_label.setText("")
            self.warnings_label.setVisible(False)
            return

        self.table.setRowCount(len(history))
        for index, row in enumerate(history):
            risk = row.predicted
            date_item = QTableWidgetItem(row.firing.date_fired or PLACEHOLDER)
            body_item = QTableWidgetItem(risk.body_name or PLACEHOLDER)
            if risk.body_conversion_note:
                body_item.setToolTip(
                    f"{risk.body_name or PLACEHOLDER} — {risk.body_conversion_note}"
                )
            coe_item = QTableWidgetItem(format_coe_used(risk))
            predicted_item = QTableWidgetItem(format_prediction(risk))
            recorded_item = QTableWidgetItem(
                ", ".join(row.firing.defects) if row.firing.defects else PLACEHOLDER
            )
            status_item = QTableWidgetItem(STATUS_LABELS.get(row.status, row.status))
            if row.status == DISAGREES:
                status_item.setForeground(QColor("#b00020"))
            elif row.status == AGREES:
                status_item.setForeground(QColor("#1b5e20"))
            tooltip = " ".join(risk.warnings)
            if tooltip:
                predicted_item.setToolTip(tooltip)
            coe_tooltip: list[str] = []
            if risk.measured_coe is not None:
                measured = f"Measured {risk.measured_coe:g}"
                if risk.measured_unit:
                    measured += f" {risk.measured_unit}"
                if risk.measured_date:
                    measured += f" on {risk.measured_date}"
                if risk.measured_method:
                    measured += f" ({risk.measured_method})"
                coe_tooltip.append(measured)
                if risk.measured_conversion_note:
                    coe_tooltip.append(risk.measured_conversion_note)
            if risk.estimated_coe is not None:
                coe_tooltip.append(f"Estimated {risk.estimated_coe:g}")
            if coe_tooltip:
                coe_item.setToolTip(" · ".join(coe_tooltip))
            if row.firing.notes:
                recorded_item.setToolTip(row.firing.notes)
            for column, item in enumerate(
                (date_item, body_item, coe_item, predicted_item, recorded_item, status_item)
            ):
                self.table.setItem(index, column, item)

        self.table.resizeRowsToContents()
        # The predicted and recorded cells keep their longer tooltips.
        tooltip_cells(self.table)

        if history:
            self.summary_label.setText(format_summary(summary))
        else:
            self.summary_label.setText(
                "No firings recorded for this recipe yet -- log one with its clay body to compare."
            )

        warnings: list[str] = []
        if history:
            try:
                warnings = firing_warnings(self._conn, history[0].firing)
            except sqlite3.Error:
                warnings = []
        if warnings:
            self.warnings_label.setText("\n".join(warnings))
            self.warnings_label.setVisible(True)
        else:
            self.warnings_label.setVisible(False)
