"""
A small cone <-> temperature reference dialog.

Cones measure heat work, not temperature, so this is deliberately a lookup, not
a calculator: it shows the published temperature for a cone at a standard
climb, and the nearest cone for a temperature. core.chemistry.cone_temps owns
the table; this dialog only displays it.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from core.chemistry.cone_temps import (
    celsius_to_fahrenheit,
    cone_to_celsius,
    format_cone_temp,
    nearest_cone,
    normalize_cone,
)


class ConeConverterDialog(QDialog):
    """Type a cone or a temperature; see the other one."""

    def __init__(self, cone_text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Cone and temperature")
        self.resize(420, 220)

        self.cone_edit = QLineEdit(self)
        self.cone_edit.setPlaceholderText("e.g. cone 6, 04, 010")
        self.cone_edit.setText(cone_text or "")
        self.cone_edit.textChanged.connect(self._from_cone)

        self.cone_result = QLabel(self)
        self.cone_result.setWordWrap(True)

        self.temp_spin = QDoubleSpinBox(self)
        self.temp_spin.setRange(0.0, 1600.0)
        self.temp_spin.setDecimals(0)
        self.temp_spin.setSingleStep(10.0)
        self.temp_spin.setSuffix(" °C")
        self.temp_spin.setValue(1225.0)
        self.temp_spin.valueChanged.connect(self._from_temperature)

        self.temp_result = QLabel(self)
        self.temp_result.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Cone", self.cone_edit)
        form.addRow("", self.cone_result)
        form.addRow("Temperature", self.temp_spin)
        form.addRow("", self.temp_result)

        note = QLabel(
            "Cones are a measure of heat work: the temperature a cone bends at "
            "depends on how fast the kiln climbed and how long it soaked. These "
            "are the usual self-supporting figures at 108 °F/hr -- use the cones "
            "in the kiln for the real answer.",
            self,
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #666; font-size: 11px;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addStretch(1)
        layout.addWidget(buttons)

        self._from_cone(self.cone_edit.text())
        self._from_temperature(self.temp_spin.value())

    def _from_cone(self, text: str) -> None:
        key = normalize_cone(text)
        if key is None:
            self.cone_result.setText("Not a cone this reference covers." if text.strip() else "")
            return
        self.cone_result.setText(format_cone_temp(text))
        # Keep the temperature side in step without re-entering it by hand.
        celsius = cone_to_celsius(key)
        if celsius is not None:
            self.temp_spin.blockSignals(True)
            self.temp_spin.setValue(celsius)
            self.temp_spin.blockSignals(False)
            self._from_temperature(celsius)

    def _from_temperature(self, celsius: float) -> None:
        cone = nearest_cone(celsius)
        if cone is None:
            self.temp_result.setText("")
            return
        fahrenheit = celsius_to_fahrenheit(celsius)
        self.temp_result.setText(
            f"{celsius:.0f} °C ({fahrenheit:.0f} °F) is closest to cone {cone}"
        )
