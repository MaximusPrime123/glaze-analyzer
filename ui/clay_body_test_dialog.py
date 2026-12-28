"""Add or edit one fired test-bar reading in a clay body's test log."""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from core.clay_body_tests import ClayBodyTest, add_test, update_test
from ui.error_reporting import report_write_failure


def _optional_float(label: str, text: str) -> Optional[float]:
    raw = text.strip().replace(",", ".")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{label} must be a number, or leave it blank.") from exc


class ClayBodyTestDialog(QDialog):
    def __init__(
        self,
        conn: sqlite3.Connection,
        clay_body_id: int,
        clay_body_name: str = "",
        test: Optional[ClayBodyTest] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._clay_body_id = clay_body_id
        self._existing_id = test.id if test is not None else None
        self.saved_test: Optional[ClayBodyTest] = None

        title = "Edit Clay Body Test" if test is not None else "Add Clay Body Test"
        if clay_body_name:
            title += f" — {clay_body_name}"
        self.setWindowTitle(title)
        self.resize(430, 330)

        self.cone_edit = QLineEdit(self)
        self.cone_edit.setPlaceholderText("e.g. cone 6")
        self.cone_edit.setAccessibleName("Test cone")
        self.water_absorption_edit = QLineEdit(self)
        self.water_absorption_edit.setPlaceholderText("e.g. 2.5")
        self.water_absorption_edit.setAccessibleName("Water absorption percent")
        self.fired_shrinkage_edit = QLineEdit(self)
        self.fired_shrinkage_edit.setPlaceholderText("e.g. 8.0")
        self.fired_shrinkage_edit.setAccessibleName("Fired shrinkage percent")
        self.density_edit = QLineEdit(self)
        self.density_edit.setPlaceholderText("e.g. 2.25")
        self.density_edit.setAccessibleName("Fired density")
        self.strength_edit = QLineEdit(self)
        self.strength_edit.setPlaceholderText("e.g. 35.0")
        self.strength_edit.setAccessibleName("Strength MPa")

        if test is not None:
            self.cone_edit.setText(test.cone)
            for edit, value in (
                (self.water_absorption_edit, test.water_absorption),
                (self.fired_shrinkage_edit, test.fired_shrinkage),
                (self.density_edit, test.density),
                (self.strength_edit, test.strength),
            ):
                if value is not None:
                    edit.setText(str(value))

        hint = QLabel(
            "Leave a field blank if you did not measure it. Use one cone per test bar.",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 11px;")

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        form = QFormLayout()
        form.addRow("Cone *", self.cone_edit)
        form.addRow("Water absorption (%)", self.water_absorption_edit)
        form.addRow("Fired shrinkage (%)", self.fired_shrinkage_edit)
        form.addRow("Density (g/cm³)", self.density_edit)
        form.addRow("Strength (MPa)", self.strength_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Save changes" if test is not None else "Add test"
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        try:
            entry = ClayBodyTest(
                id=self._existing_id,
                clay_body_id=self._clay_body_id,
                cone=self.cone_edit.text().strip(),
                water_absorption=_optional_float("Water absorption", self.water_absorption_edit.text()),
                fired_shrinkage=_optional_float("Fired shrinkage", self.fired_shrinkage_edit.text()),
                density=_optional_float("Density", self.density_edit.text()),
                strength=_optional_float("Strength", self.strength_edit.text()),
            )
            if self._existing_id is None:
                entry.id = add_test(self._conn, entry)
            else:
                update_test(self._conn, entry)
        except ValueError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setVisible(True)
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save clay body test", exc)
            return
        self.error_label.setVisible(False)
        self.saved_test = entry
        self.accept()
