"""
Add/Edit Firing Test dialog (Phase 5 spec item 1): captures one
test-firing of a recipe -- date and cone actually fired, kiln
atmosphere, surface result, defect notes, free-text notes, and optional
photo attachments. Photos are copied into this recipe's own on-disk
folder (core.recipe_files) and referenced by path only, never stored as
a BLOB in the database, per the Phase 5 brief.

Same add/edit dual-mode pattern as add_material_dialog.py: pass
`existing_test` to pre-fill every field from it and save via
update_firing_test() instead of add_firing_test() on accept.

Adding/removing a photo takes effect on disk immediately (copied in /
deleted) rather than being staged until the dialog is accepted -- a
cancelled dialog can leave an orphaned copy in the recipe's folder if a
photo was added, or a genuinely removed one if "Remove" was clicked.
Harmless clutter (the whole folder goes away if the recipe is ever
deleted) rather than a real risk, and staging file operations for
rollback would be a lot of complexity for a single-user desktop app.
"""

from __future__ import annotations

from datetime import date
import sqlite3
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QTextEdit,
    QPushButton,
    QLabel,
    QDialogButtonBox,
    QWidget,
    QListWidget,
    QListWidgetItem,
    QFileDialog,
    QSpinBox,
    QDoubleSpinBox,
)

from core.models import FiringTest, add_firing_test, list_clay_bodies, update_firing_test
from core import recipe_files
from ui.error_reporting import report_write_failure

ATMOSPHERE_PRESETS = ["Oxidation", "Reduction", "Neutral", "Wood", "Salt/Soda"]
SURFACE_RESULT_PRESETS = ["Glossy", "Satin", "Matte"]
APPLICATION_PRESETS = ["Dip", "Pour", "Spray", "Brush"]
COMMON_DEFECTS = ["Crazing", "Crawling", "Pinholing", "Running"]
PHOTO_FILE_FILTER = "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;All files (*)"


class FiringTestDialog(QDialog):
    def __init__(
        self,
        conn,
        recipe_id: int,
        existing_test: Optional[FiringTest] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id = recipe_id
        self._existing_test = existing_test
        self._photo_paths: list[str] = list(existing_test.photo_paths) if existing_test else []
        self.saved_test: Optional[FiringTest] = None

        self.setWindowTitle("Edit Firing Test" if existing_test else "Add Firing Test")
        self.resize(440, 540)

        self.date_edit = QLineEdit(self)
        self.date_edit.setPlaceholderText("YYYY-MM-DD")
        self.date_edit.setText(existing_test.date_fired if existing_test else date.today().isoformat())

        self.cone_edit = QLineEdit(self)
        self.cone_edit.setPlaceholderText("e.g. \"6\" (cone actually reached)")
        self.cone_edit.setText(existing_test.cone_fired if existing_test else "")

        self.atmosphere_combo = QComboBox(self)
        self.atmosphere_combo.setEditable(True)
        self.atmosphere_combo.addItems(ATMOSPHERE_PRESETS)
        self.atmosphere_combo.setCurrentText(existing_test.atmosphere if existing_test else "")

        self.surface_combo = QComboBox(self)
        self.surface_combo.setEditable(True)
        self.surface_combo.addItems(SURFACE_RESULT_PRESETS)
        self.surface_combo.setCurrentText(existing_test.surface_result if existing_test else "")

        # -- what it was tested on ---------------------------------------------
        # Crazing and shivering are properties of the glaze/body pair, so a
        # firing result without the body is hard to read back later. All four
        # are optional: blank means "not recorded", which is honest, rather
        # than a made-up default.
        self.clay_body_combo = QComboBox(self)
        self.clay_body_combo.addItem("— not recorded —", None)
        for body in list_clay_bodies(self._conn):
            self.clay_body_combo.addItem(body.name, body.id)
        if existing_test is not None and existing_test.clay_body_id is not None:
            index = self.clay_body_combo.findData(existing_test.clay_body_id)
            if index >= 0:
                self.clay_body_combo.setCurrentIndex(index)

        self.application_combo = QComboBox(self)
        self.application_combo.setEditable(True)
        self.application_combo.addItems(APPLICATION_PRESETS)
        self.application_combo.setCurrentText(existing_test.application if existing_test else "")

        self.coats_spin = QSpinBox(self)
        self.coats_spin.setRange(0, 20)
        self.coats_spin.setSpecialValueText("—")
        self.coats_spin.setValue((existing_test.coats or 0) if existing_test else 0)

        self.sg_spin = QDoubleSpinBox(self)
        self.sg_spin.setRange(0.0, 5.0)
        self.sg_spin.setDecimals(2)
        self.sg_spin.setSingleStep(0.01)
        self.sg_spin.setSpecialValueText("—")
        self.sg_spin.setValue((existing_test.specific_gravity or 0.0) if existing_test else 0.0)

        form = QFormLayout()
        form.addRow("Date fired", self.date_edit)
        form.addRow("Cone fired", self.cone_edit)
        form.addRow("Atmosphere", self.atmosphere_combo)
        form.addRow("Surface result", self.surface_combo)
        form.addRow("Clay body", self.clay_body_combo)
        form.addRow("Applied by", self.application_combo)
        form.addRow("Coats", self.coats_spin)
        form.addRow("Slip SG", self.sg_spin)

        # -- defects -----------------------------------------------------------
        existing_defects = set(existing_test.defects) if existing_test else set()
        self.defect_checkboxes: dict[str, QCheckBox] = {}
        defects_layout = QVBoxLayout()
        for label in COMMON_DEFECTS:
            cb = QCheckBox(label, self)
            cb.setChecked(label in existing_defects)
            self.defect_checkboxes[label] = cb
            defects_layout.addWidget(cb)

        # Anything already on the record that isn't one of the common
        # checkboxes is a previously-entered custom defect -- restore it
        # into the Other field instead of silently dropping it.
        custom_defects = [d for d in existing_defects if d not in COMMON_DEFECTS]
        self.other_defect_checkbox = QCheckBox("Other:", self)
        self.other_defect_edit = QLineEdit(self)
        self.other_defect_edit.setEnabled(False)
        self.other_defect_checkbox.toggled.connect(self.other_defect_edit.setEnabled)
        if custom_defects:
            self.other_defect_checkbox.setChecked(True)
            self.other_defect_edit.setText("; ".join(custom_defects))
        other_row = QHBoxLayout()
        other_row.addWidget(self.other_defect_checkbox)
        other_row.addWidget(self.other_defect_edit)
        defects_layout.addLayout(other_row)

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setPlaceholderText("Notes on this firing (kiln, shelf position, load, etc.)")
        self.notes_edit.setFixedHeight(60)
        if existing_test:
            self.notes_edit.setPlainText(existing_test.notes)

        # -- photos --------------------------------------------------------------
        self.photo_list = QListWidget(self)
        self.photo_list.setFixedHeight(80)
        self._refresh_photo_list()

        add_photo_btn = QPushButton("+ Add photo…", self)
        add_photo_btn.clicked.connect(self._on_add_photo)
        view_photo_btn = QPushButton("View", self)
        view_photo_btn.clicked.connect(self._on_view_photo)
        remove_photo_btn = QPushButton("Remove", self)
        remove_photo_btn.clicked.connect(self._on_remove_photo)

        photo_buttons = QHBoxLayout()
        photo_buttons.addWidget(add_photo_btn)
        photo_buttons.addWidget(view_photo_btn)
        photo_buttons.addWidget(remove_photo_btn)
        photo_buttons.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        if existing_test:
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save changes")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("Defects", self))
        layout.addLayout(defects_layout)
        layout.addWidget(QLabel("Notes", self))
        layout.addWidget(self.notes_edit)
        layout.addWidget(QLabel("Photos", self))
        layout.addWidget(self.photo_list)
        layout.addLayout(photo_buttons)
        layout.addWidget(buttons)

    # -- photos -----------------------------------------------------------------

    def _refresh_photo_list(self) -> None:
        self.photo_list.clear()
        for rel_path in self._photo_paths:
            item = QListWidgetItem(Path(rel_path).name)
            item.setData(Qt.ItemDataRole.UserRole, rel_path)
            self.photo_list.addItem(item)

    def _on_add_photo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Attach photo", "", PHOTO_FILE_FILTER)
        if not path:
            return
        try:
            rel_path = recipe_files.store_photo(self._conn, self._recipe_id, path)
        except OSError as exc:
            # Copying the file can fail (permissions, disk full, the source
            # disappearing between pick and copy). Report it and leave the
            # photo list untouched rather than letting it escape into the
            # Qt event loop.
            report_write_failure(self, "Couldn't attach photo", exc)
            return
        self._photo_paths.append(rel_path)
        self._refresh_photo_list()

    def _on_view_photo(self) -> None:
        item = self.photo_list.currentItem()
        if item is None:
            return
        rel_path = item.data(Qt.ItemDataRole.UserRole)
        abs_path = recipe_files.resolve_photo_path(self._conn, rel_path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(abs_path)))

    def _on_remove_photo(self) -> None:
        item = self.photo_list.currentItem()
        if item is None:
            return
        rel_path = item.data(Qt.ItemDataRole.UserRole)
        try:
            recipe_files.delete_photo(self._conn, rel_path)
        except OSError as exc:
            # The file is still on disk and still listed, so the record and
            # the file agree -- nothing to roll back, just say so.
            report_write_failure(self, "Couldn't remove photo", exc)
            return
        self._photo_paths.remove(rel_path)
        self._refresh_photo_list()

    # -- save ----------------------------------------------------------------

    def _collected_defects(self) -> list[str]:
        defects = [label for label, cb in self.defect_checkboxes.items() if cb.isChecked()]
        if self.other_defect_checkbox.isChecked():
            custom_text = self.other_defect_edit.text().strip()
            if custom_text:
                defects.append(custom_text)
        return defects

    def _on_accept(self) -> None:
        firing_test = FiringTest(
            id=self._existing_test.id if self._existing_test else None,
            recipe_id=self._recipe_id,
            date_fired=self.date_edit.text().strip() or None,
            cone_fired=self.cone_edit.text().strip() or None,
            atmosphere=self.atmosphere_combo.currentText().strip(),
            surface_result=self.surface_combo.currentText().strip(),
            defects=self._collected_defects(),
            notes=self.notes_edit.toPlainText().strip(),
            photo_paths=list(self._photo_paths),
            clay_body_id=self.clay_body_combo.currentData(),
            application=self.application_combo.currentText().strip(),
            coats=self.coats_spin.value() or None,
            specific_gravity=self.sg_spin.value() or None,
        )
        try:
            if self._existing_test:
                update_firing_test(self._conn, firing_test)
            else:
                firing_test.id = add_firing_test(self._conn, firing_test)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the main window's recipe save: each of these is
            # a single statement, so a failure means nothing was stored. Say so
            # and keep the dialog open with everything the user typed in it.
            report_write_failure(self, "Couldn't save firing test", exc)
            return
        self.saved_test = firing_test
        self.accept()
