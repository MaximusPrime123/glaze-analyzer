"""
Add/Edit Clay Body dialog -- mirrors add_material_dialog.py's shape
(optional numeric field via an enable checkbox, same validation-message
pattern). A clay body holds a name, typical cone range, optional COE,
notes, and an optional link to a saved recipe that describes its
material mix. The linked recipe's oxide analysis places the body on the
Fabbri & Fiori diagram in the Clay Bodies tab.
"""

from __future__ import annotations

import math
import sqlite3
from typing import Optional

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QCheckBox,
    QTextEdit,
    QLabel,
    QDialogButtonBox,
    QWidget,
    QComboBox,
)

from core.models import ClayBody, add_clay_body, update_clay_body, list_recipes
from core.test_records import COE_UNIT, COE_UNITS_TEXT, coe_conversion_basis, coe_unit_factor
from ui.error_reporting import report_write_failure


class ClayBodyDialog(QDialog):
    def __init__(
        self,
        conn,
        existing_clay_body: Optional[ClayBody] = None,
        other_names_lower: Optional[set[str]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._existing = existing_clay_body
        self._other_names_lower = other_names_lower or set()
        self.saved_clay_body: Optional[ClayBody] = None

        self.setWindowTitle("Edit Clay Body" if existing_clay_body else "Add Clay Body")
        self.resize(430, 450)

        self.name_edit = QLineEdit(existing_clay_body.name if existing_clay_body else "", self)
        self.name_edit.setPlaceholderText('e.g. "B-Mix 5"')

        self.cone_range_edit = QLineEdit(existing_clay_body.cone_range if existing_clay_body else "", self)
        self.cone_range_edit.setPlaceholderText('e.g. "cone 5-6" (free text)')

        has_coe = existing_clay_body is not None and existing_clay_body.coe is not None
        self.coe_enabled = QCheckBox("COE known:", self)
        self.coe_enabled.setChecked(has_coe)
        self.coe_edit = QLineEdit(self)
        self.coe_edit.setPlaceholderText("e.g. 500")
        self.coe_edit.setValidator(QDoubleValidator(0.0, 1e9, 3, self))
        self.coe_edit.setAccessibleName("Clay body COE value")
        self.coe_unit_edit = QLineEdit(self)
        self.coe_unit_edit.setPlaceholderText(f"{COE_UNIT} or ppm/°C")
        self.coe_unit_edit.setToolTip(
            f"Use {COE_UNITS_TEXT}; ppm/°C and ×10⁻⁶ in/in/°F are converted automatically."
        )
        self.coe_unit_edit.setAccessibleName("Clay body COE unit")
        self.coe_edit.setEnabled(has_coe)
        self.coe_unit_edit.setEnabled(has_coe)
        if has_coe:
            self.coe_edit.setText(f"{existing_clay_body.coe:g}")
            self.coe_unit_edit.setText(existing_clay_body.coe_unit or COE_UNIT)
        self.coe_enabled.toggled.connect(self._on_coe_toggled)
        self.coe_edit.textChanged.connect(self._update_conversion_note)
        self.coe_unit_edit.textChanged.connect(self._update_conversion_note)
        coe_row = QHBoxLayout()
        coe_row.addWidget(self.coe_enabled)
        coe_row.addWidget(self.coe_edit)
        coe_row.addWidget(self.coe_unit_edit)
        coe_row.addStretch(1)

        self.coe_conversion_label = QLabel(self)
        self.coe_conversion_label.setWordWrap(True)
        self.coe_conversion_label.setStyleSheet("color: #555; font-size: 11px;")
        self.coe_conversion_label.setAccessibleName("Clay body COE conversion note")
        self.coe_conversion_label.setVisible(False)

        coe_hint = QLabel(
            "From a supplier data sheet or your own dilatometer test. "
            f"Use {COE_UNITS_TEXT}; ppm/°C and ×10⁻⁶ in/in/°F are converted automatically.",
            self,
        )
        coe_hint.setWordWrap(True)
        coe_hint.setStyleSheet("color: #666; font-size: 11px;")

        self.recipe_combo = QComboBox(self)
        self.recipe_combo.setAccessibleName("Clay body recipe")
        self.recipe_combo.setAccessibleDescription(
            "Optional saved recipe that gives this clay body its material mix for the Fabbri and Fiori diagram."
        )
        self.recipe_combo.addItem("(none)", None)
        for recipe in sorted(list_recipes(conn), key=lambda item: item.name.lower()):
            self.recipe_combo.addItem(recipe.name, recipe.id)
        if existing_clay_body is not None and existing_clay_body.recipe_id is not None:
            recipe_index = self.recipe_combo.findData(existing_clay_body.recipe_id)
            if recipe_index >= 0:
                self.recipe_combo.setCurrentIndex(recipe_index)
        recipe_hint = QLabel(
            "Optional. Pick a saved recipe for this clay body's material mix. "
            "The Clay Bodies tab then shows where it lands on the Fabbri & Fiori diagram.",
            self,
        )
        recipe_hint.setWordWrap(True)
        recipe_hint.setStyleSheet("color: #666; font-size: 11px;")

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(60)
        self.notes_edit.setPlaceholderText("Notes (supplier, firing behavior, etc.)")
        if existing_clay_body:
            self.notes_edit.setPlainText(existing_clay_body.notes)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        form = QFormLayout()
        form.addRow("Name *", self.name_edit)
        form.addRow("Cone range", self.cone_range_edit)
        form.addRow("COE", coe_row)
        form.addRow("", self.coe_conversion_label)
        form.addRow("Recipe", self.recipe_combo)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        if existing_clay_body:
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save changes")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(coe_hint)
        layout.addWidget(recipe_hint)
        layout.addWidget(QLabel("Notes", self))
        layout.addWidget(self.notes_edit)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)
        self._update_conversion_note()

    def _on_coe_toggled(self, checked: bool) -> None:
        self.coe_edit.setEnabled(checked)
        self.coe_unit_edit.setEnabled(checked)
        if checked and not self.coe_unit_edit.text().strip():
            self.coe_unit_edit.setText(COE_UNIT)
        self._update_conversion_note()

    def _coe_value(self) -> Optional[float]:
        text = self.coe_edit.text().strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def _update_conversion_note(self) -> None:
        """Show the converted value when the entered COE uses ppm/°C or in/in/°F."""
        value = self._coe_value()
        unit = self.coe_unit_edit.text().strip()
        factor = coe_unit_factor(unit)
        if (
            self.coe_enabled.isChecked()
            and value is not None
            and math.isfinite(value)
            and value > 0
            and factor is not None
            and factor != 1.0
        ):
            converted = value * factor
            self.coe_conversion_label.setText(
                f"Will save {value:g} {unit} and use the converted value "
                f"{converted:g} {COE_UNIT} in fit checks ({coe_conversion_basis(unit)})."
            )
            self.coe_conversion_label.setVisible(True)
        else:
            self.coe_conversion_label.setText("")
            self.coe_conversion_label.setVisible(False)

    def _on_accept(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.error_label.setText("Name is required.")
            self.error_label.setVisible(True)
            return
        if name.lower() in self._other_names_lower:
            self.error_label.setText(f'A clay body named "{name}" already exists.')
            self.error_label.setVisible(True)
            return
        coe_value: Optional[float] = None
        coe_unit = ""
        if self.coe_enabled.isChecked():
            coe_value = self._coe_value()
            if coe_value is None or not math.isfinite(coe_value) or coe_value <= 0:
                self.error_label.setText("Enter a COE greater than zero.")
                self.error_label.setVisible(True)
                return
            coe_unit = self.coe_unit_edit.text().strip()
            if coe_unit_factor(coe_unit) is None:
                if coe_unit:
                    message = (
                        f"COE unit '{coe_unit}' is not supported; "
                        f"use {COE_UNITS_TEXT}."
                    )
                else:
                    message = f"Use {COE_UNITS_TEXT} as the COE unit."
                self.error_label.setText(message)
                self.error_label.setVisible(True)
                return
        self.error_label.setVisible(False)

        clay_body = ClayBody(
            id=self._existing.id if self._existing else None,
            name=name,
            cone_range=self.cone_range_edit.text().strip(),
            coe=coe_value,
            coe_unit=coe_unit,
            notes=self.notes_edit.toPlainText().strip(),
            recipe_id=self.recipe_combo.currentData(),
        )

        try:
            if self._existing:
                update_clay_body(self._conn, clay_body)
                saved_id = clay_body.id
            else:
                saved_id = add_clay_body(self._conn, clay_body)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the other save paths: a message box instead of
            # an exception escaping into the Qt event loop, with the dialog and
            # everything typed into it left open. The inline label above stays
            # for the name checks, which are about this form's input rather
            # than a failed write.
            report_write_failure(self, "Couldn't save clay body", exc)
            return

        clay_body.id = saved_id
        self.saved_clay_body = clay_body
        self.accept()
