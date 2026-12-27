"""
Add/Edit Clay Body dialog -- mirrors add_material_dialog.py's shape
(optional numeric field via an enable checkbox, same validation-message
pattern). A clay body holds a name, typical cone range, optional COE,
notes, and an optional link to a saved recipe that describes its
material mix. The linked recipe's oxide analysis places the body on the
Fabbri & Fiori diagram in the Clay Bodies tab.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QDoubleSpinBox,
    QCheckBox,
    QTextEdit,
    QLabel,
    QDialogButtonBox,
    QWidget,
    QComboBox,
)

from core.models import ClayBody, add_clay_body, update_clay_body, list_recipes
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
        self.resize(430, 410)

        self.name_edit = QLineEdit(existing_clay_body.name if existing_clay_body else "", self)
        self.name_edit.setPlaceholderText('e.g. "B-Mix 5"')

        self.cone_range_edit = QLineEdit(existing_clay_body.cone_range if existing_clay_body else "", self)
        self.cone_range_edit.setPlaceholderText('e.g. "cone 5-6" (free text)')

        has_coe = existing_clay_body is not None and existing_clay_body.coe is not None
        self.coe_enabled = QCheckBox("COE known:", self)
        self.coe_enabled.setChecked(has_coe)
        self.coe_spin = QDoubleSpinBox(self)
        self.coe_spin.setRange(0.0, 300.0)
        self.coe_spin.setDecimals(1)
        self.coe_spin.setSuffix(" x10⁻⁷/°C")
        self.coe_spin.setEnabled(has_coe)
        if has_coe:
            self.coe_spin.setValue(existing_clay_body.coe)
        self.coe_enabled.toggled.connect(self.coe_spin.setEnabled)
        coe_row = QHBoxLayout()
        coe_row.addWidget(self.coe_enabled)
        coe_row.addWidget(self.coe_spin)
        coe_row.addStretch(1)

        coe_hint = QLabel(
            "From a supplier data sheet or your own dilatometer test.",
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
        self.error_label.setVisible(False)

        clay_body = ClayBody(
            id=self._existing.id if self._existing else None,
            name=name,
            cone_range=self.cone_range_edit.text().strip(),
            coe=self.coe_spin.value() if self.coe_enabled.isChecked() else None,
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
