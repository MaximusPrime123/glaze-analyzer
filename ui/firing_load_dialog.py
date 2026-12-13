"""
Add/Edit Kiln Load dialog.

A load is the firing itself -- date, cone, atmosphere, kiln, notes and the
schedule run -- while each test fired in it keeps its own result. This dialog
only edits the load; attaching tests happens in the firing-test dialog, so
there is exactly one place a test's link is chosen.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.firings import Firing, add_firing, tests_for_firing, update_firing
from ui.error_reporting import report_write_failure
from ui.schedule_editor import ScheduleEditor
from ui.schedule_library_dialog import SavedSchedulePicker
from ui.schedule_logic import validate_schedule
from ui.screen_fit import ScreenFittingDialog

ATMOSPHERE_PRESETS = ["Oxidation", "Reduction", "Neutral", "Wood", "Salt/Soda"]


class FiringLoadDialog(ScreenFittingDialog):
    def __init__(
        self,
        conn,
        existing_firing: Optional[Firing] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._existing = existing_firing
        self.saved_firing: Optional[Firing] = None

        self.setWindowTitle("Edit Kiln Load" if existing_firing else "New Kiln Load")
        self.resize(480, 660)

        self.date_edit = QLineEdit(self)
        self.date_edit.setPlaceholderText("YYYY-MM-DD")
        self.date_edit.setText(
            existing_firing.date_fired if existing_firing else date.today().isoformat()
        )

        self.cone_edit = QLineEdit(self)
        self.cone_edit.setPlaceholderText('e.g. "6" (the cone the load reached)')
        self.cone_edit.setText(existing_firing.cone_fired if existing_firing else "")

        self.atmosphere_combo = QComboBox(self)
        self.atmosphere_combo.setEditable(True)
        self.atmosphere_combo.addItems(ATMOSPHERE_PRESETS)
        self.atmosphere_combo.setCurrentText(
            existing_firing.atmosphere if existing_firing else ""
        )

        self.kiln_edit = QLineEdit(self)
        self.kiln_edit.setPlaceholderText("e.g. Skutt 1027, top shelf")
        self.kiln_edit.setText(existing_firing.kiln if existing_firing else "")

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(70)
        self.notes_edit.setPlaceholderText(
            "Load notes: what else was in it, shelf placement, how the firing went"
        )
        if existing_firing:
            self.notes_edit.setPlainText(existing_firing.notes)

        self.schedule_editor = ScheduleEditor(self)
        self.schedule_editor.set_schedule(existing_firing.schedule if existing_firing else [])
        self.saved_schedule_picker = SavedSchedulePicker(
            self._conn, self.schedule_editor, self
        )

        form = QFormLayout()
        form.addRow("Date fired", self.date_edit)
        form.addRow("Cone fired", self.cone_edit)
        form.addRow("Atmosphere", self.atmosphere_combo)
        form.addRow("Kiln", self.kiln_edit)

        self.attached_label = QLabel(self)
        self.attached_label.setStyleSheet("color: #666; font-size: 11px;")
        self.attached_label.setWordWrap(True)
        if existing_firing and existing_firing.id is not None:
            count = len(tests_for_firing(self._conn, existing_firing.id))
            self.attached_label.setText(
                f"{count} test{'s' if count != 1 else ''} attached to this load."
            )
        else:
            self.attached_label.setText(
                "Tests are attached from the firing-test dialog; this only records the firing."
            )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Save load" if not existing_firing else "Save changes"
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.attached_label)
        layout.addWidget(QLabel("<b>Kiln schedule</b> (what this load ran)", self))
        layout.addWidget(self.saved_schedule_picker)
        layout.addWidget(self.schedule_editor)
        layout.addWidget(QLabel("Notes", self))
        layout.addWidget(self.notes_edit)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        schedule = self.schedule_editor.schedule()
        problems = validate_schedule(schedule)
        if problems:
            QMessageBox.warning(self, "Check the kiln schedule", "\n".join(problems))
            return

        firing = Firing(
            id=self._existing.id if self._existing else None,
            date_fired=self.date_edit.text().strip(),
            cone_fired=self.cone_edit.text().strip(),
            atmosphere=self.atmosphere_combo.currentText().strip(),
            kiln=self.kiln_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
            schedule=schedule,
            created_at=self._existing.created_at if self._existing else None,
        )
        try:
            if self._existing:
                update_firing(self._conn, firing)
            else:
                firing.id = add_firing(self._conn, firing)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't save the kiln load", exc)
            return
        self.saved_firing = firing
        self.accept()
