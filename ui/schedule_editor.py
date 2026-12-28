"""
Small editable table for a kiln schedule: one row per ramp, each with a rate,
a target temperature and an optional hold.

Used inside the firing-test dialog. The rules live in ui/schedule_logic.py so
they can be tested without Qt; this widget only builds the controls, reads
them back as the JSON-ready list of dicts the model stores, and shows the
summary line.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPushButton,
    QLabel,
    QDoubleSpinBox,
    QSpinBox,
)

from ui.schedule_logic import HOLD, RATE, TARGET, normalize_schedule, schedule_summary

COL_RATE = 0
COL_TARGET = 1
COL_HOLD = 2


class ScheduleEditor(QWidget):
    """A ramp/hold table plus its summary; `changed` fires on any edit."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._loading = False

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Rate °C/h", "Target °C", "Hold min"])
        self.table.horizontalHeader().setSectionResizeMode(
            COL_RATE, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            COL_TARGET, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            COL_HOLD, QHeaderView.ResizeMode.Stretch
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(90)
        self.table.setMaximumHeight(150)

        self.add_btn = QPushButton("+ Add step", self)
        self.add_btn.clicked.connect(lambda: self.add_step())
        self.remove_btn = QPushButton("Remove step", self)
        self.remove_btn.clicked.connect(self._on_remove)

        self.summary_label = QLabel(self)
        self.summary_label.setStyleSheet("color: #666; font-size: 11px;")
        self.summary_label.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(self.summary_label)
        self._refresh_summary()

    # -- public API --------------------------------------------------------

    def add_step(self, rate: float = 100.0, target: float = 600.0, hold: float = 0.0) -> int:
        """Append a ramp row and return its index."""
        row = self.table.rowCount()
        self.table.insertRow(row)

        rate_spin = QDoubleSpinBox(self.table)
        rate_spin.setRange(0.0, 2000.0)
        rate_spin.setDecimals(1)
        rate_spin.setSingleStep(10.0)
        rate_spin.setValue(float(rate))
        rate_spin.valueChanged.connect(self._on_edited)

        target_spin = QDoubleSpinBox(self.table)
        target_spin.setRange(0.0, 1800.0)
        target_spin.setDecimals(1)
        target_spin.setSingleStep(10.0)
        target_spin.setValue(float(target))
        target_spin.valueChanged.connect(self._on_edited)

        hold_spin = QSpinBox(self.table)
        hold_spin.setRange(0, 1440)
        hold_spin.setValue(int(round(float(hold))))
        hold_spin.setSuffix(" min")
        hold_spin.valueChanged.connect(self._on_edited)

        self.table.setCellWidget(row, COL_RATE, rate_spin)
        self.table.setCellWidget(row, COL_TARGET, target_spin)
        self.table.setCellWidget(row, COL_HOLD, hold_spin)
        self._refresh_summary()
        if not self._loading:
            self.changed.emit()
        return row

    def set_schedule(self, steps) -> None:
        """Replace the table with `steps` (dicts from the model)."""
        self._loading = True
        try:
            self.table.setRowCount(0)
            for step in normalize_schedule(steps):
                self.add_step(step[RATE], step[TARGET], step[HOLD])
        finally:
            self._loading = False
        self._refresh_summary()

    def schedule(self) -> list[dict]:
        """The current rows as the model's JSON-ready list of dicts."""
        steps: list[dict] = []
        for row in range(self.table.rowCount()):
            rate = self.table.cellWidget(row, COL_RATE)
            target = self.table.cellWidget(row, COL_TARGET)
            hold = self.table.cellWidget(row, COL_HOLD)
            if rate is None or target is None:
                continue
            steps.append(
                {
                    RATE: float(rate.value()),
                    TARGET: float(target.value()),
                    HOLD: float(hold.value()) if hold is not None else 0.0,
                }
            )
        return steps

    def summary(self) -> str:
        return schedule_summary(self.schedule())

    # -- internals ----------------------------------------------------------

    def _on_remove(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            row = self.table.rowCount() - 1
        if row < 0:
            return
        self.table.removeRow(row)
        self._refresh_summary()
        self.changed.emit()

    def _on_edited(self, *_args) -> None:
        if self._loading:
            return
        self._refresh_summary()
        self.changed.emit()

    def _refresh_summary(self) -> None:
        summary = self.summary()
        self.summary_label.setText(summary or "No schedule recorded — that's fine, add steps if you have them.")
