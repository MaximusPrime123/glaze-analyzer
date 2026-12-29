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

A newly copied photo is cleaned up if the dialog is cancelled, and a
photo removed from the list is deleted only after a successful save and
only when nothing else (the recipe photo, an upload, another test) still
uses the file. A failed save leaves every photo where it was.
"""

from __future__ import annotations

import html
from datetime import date
import sqlite3
from pathlib import Path
from typing import Callable, Optional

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
    QInputDialog,
    QSpinBox,
    QDoubleSpinBox,
    QMessageBox,
)

from core.models import (
    FiringTest,
    add_firing_test,
    get_recipe,
    list_clay_bodies,
    list_recipe_revisions,
    list_recipes,
    update_firing_test,
)
from core.layering import (
    BASE_FIRST,
    LAYER_ORDER_LABELS,
    TOP_FIRST,
    compute_layered_chemistry,
    describe_layers,
    normalize_order,
)
from core import recipe_files
from core.firing_photos import clean_caption, photo_label
from core.photo_store import normalize_path, referenced_photo_paths
from core.firings import (
    Firing,
    attach_test,
    detach_test,
    firing_for_test,
    firings_by_id,
    format_load,
    get_firing,
    repeat_last_firing,
    test_counts_by_firing,
)
from core.fit_record import NO_BODY_WARNING, firing_history_warnings
from ui.chemistry_formatting import format_umf_rows
from ui.error_reporting import report_write_failure
from ui.firing_load_dialog import FiringLoadDialog
from ui.schedule_editor import ScheduleEditor
from ui.schedule_library_dialog import SavedSchedulePicker
from ui.schedule_logic import validate_schedule
from ui.screen_fit import ScreenFittingDialog

ATMOSPHERE_PRESETS = ["Oxidation", "Reduction", "Neutral", "Wood", "Salt/Soda"]
SURFACE_RESULT_PRESETS = ["Glossy", "Satin", "Matte"]
APPLICATION_PRESETS = ["Dip", "Pour", "Spray", "Brush"]
COMMON_DEFECTS = ["Crazing", "Crawling", "Pinholing", "Running"]
PHOTO_FILE_FILTER = "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;All files (*)"


class FiringTestDialog(ScreenFittingDialog):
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
        self._original_photo_paths = list(self._photo_paths)
        self._added_photo_paths: list[str] = []
        # Captions are staged with the paths and saved in the same row, so a
        # cancelled dialog leaves the stored captions alone.
        self._photo_captions: dict[str, str] = (
            dict(existing_test.photo_captions) if existing_test else {}
        )
        self.saved_test: Optional[FiringTest] = None
        # Injectable so a suite can answer without a modal box. The default
        # asks and treats Cancel as the answer.

        self.confirm_previous_failure: Callable[[list[str]], bool] = self._ask_previous_failure

        self.setWindowTitle("Edit Firing Test" if existing_test else "Add Firing Test")
        self.resize(520, 920)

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
        self.clay_body_note = QLabel(NO_BODY_WARNING, self)
        self.clay_body_note.setWordWrap(True)
        self.clay_body_note.setStyleSheet("color: #8a5a00; font-size: 11px;")
        self.clay_body_combo.currentIndexChanged.connect(self._update_clay_body_note)
        self._update_clay_body_note()

        self.application_combo = QComboBox(self)
        self.application_combo.setEditable(True)
        self.application_combo.addItems(APPLICATION_PRESETS)
        self.application_combo.setCurrentText(existing_test.application if existing_test else "")

        self.coats_spin = self._coats_spin()
        self.coats_spin.setValue((existing_test.coats or 0) if existing_test else 0)

        self.sg_spin = QDoubleSpinBox(self)
        self.sg_spin.setRange(0.0, 5.0)
        self.sg_spin.setDecimals(2)
        self.sg_spin.setSingleStep(0.01)
        self.sg_spin.setSpecialValueText("—")
        self.sg_spin.setValue((existing_test.specific_gravity or 0.0) if existing_test else 0.0)

        # -- layered tile ------------------------------------------------------
        # The firing's own recipe is the base glaze. A second recipe can be
        # recorded on top of it; the coat counts decide how much of each glaze
        # is in the fired glass, and the combined chemistry is shown below.
        base_recipe = get_recipe(self._conn, self._recipe_id)
        base_name = base_recipe.name if base_recipe is not None else "this recipe"
        self.base_glaze_label = QLabel(base_name, self)
        self.base_glaze_label.setStyleSheet("color: #333;")

        self.top_recipe_combo = QComboBox(self)
        self.top_recipe_combo.addItem("— single glaze (no second layer) —", None)
        for recipe in list_recipes(self._conn):
            if recipe.id == self._recipe_id:
                continue
            self.top_recipe_combo.addItem(recipe.name, recipe.id)
        if existing_test is not None and existing_test.top_recipe_id is not None:
            top_index = self.top_recipe_combo.findData(existing_test.top_recipe_id)
            if top_index >= 0:
                self.top_recipe_combo.setCurrentIndex(top_index)

        self.base_coats_spin = self._coats_spin()
        self.top_coats_spin = self._coats_spin()
        if existing_test is not None:
            self.base_coats_spin.setValue(existing_test.base_coats or 0)
            self.top_coats_spin.setValue(existing_test.top_coats or 0)

        self.layer_order_combo = QComboBox(self)
        for key in (BASE_FIRST, TOP_FIRST):
            self.layer_order_combo.addItem(LAYER_ORDER_LABELS[key], key)
        stored_order = normalize_order(existing_test.layer_order if existing_test else BASE_FIRST)
        order_index = self.layer_order_combo.findData(stored_order)
        if order_index >= 0:
            self.layer_order_combo.setCurrentIndex(order_index)

        self.layer_chemistry_box = QTextEdit(self)
        self.layer_chemistry_box.setReadOnly(True)
        self.layer_chemistry_box.setFixedHeight(110)
        self.layer_chemistry_box.setStyleSheet("background: #f7f7f2; font-size: 12px;")

        self.top_recipe_combo.currentIndexChanged.connect(self._update_layer_controls)
        self.base_coats_spin.valueChanged.connect(self._update_layer_preview)
        self.top_coats_spin.valueChanged.connect(self._update_layer_preview)
        self.layer_order_combo.currentIndexChanged.connect(self._update_layer_preview)

        # -- which saved formulation was actually fired -----------------------
        # The recipe may have been edited since this tile came out of the kiln;
        # a defect only means something next to the version that produced it.
        self.revision_combo = QComboBox(self)
        self.revision_combo.addItem("— not recorded —", None)
        revisions = list_recipe_revisions(self._conn, self._recipe_id)  # newest first
        for index, revision in enumerate(revisions):
            version = len(revisions) - index
            label = f"v{version} · {revision.saved_at}"
            if index == 0:
                label += " (current)"
            self.revision_combo.addItem(label, revision.id)
        if existing_test is not None and existing_test.recipe_revision_id is not None:
            revision_index = self.revision_combo.findData(existing_test.recipe_revision_id)
            if revision_index >= 0:
                self.revision_combo.setCurrentIndex(revision_index)
        elif existing_test is None and revisions:
            # A new firing almost always used whatever was saved when it was
            # loaded -- offer that as the default, still changeable to blank.
            self.revision_combo.setCurrentIndex(1)

        # -- which kiln load it came out of ------------------------------------
        # A load is the firing; this test is one glaze in it. Deliberately
        # defaults to standalone for a new test: guessing "the last load" would
        # silently group a result with the wrong firing. "Repeat last firing"
        # copies the load only when the user asks for it.
        self.load_combo = QComboBox(self)
        self._populate_loads()
        if existing_test is not None and existing_test.id is not None:
            linked = firing_for_test(self._conn, existing_test.id)
            if linked is not None:
                index = self.load_combo.findData(linked.id)
                if index >= 0:
                    self.load_combo.setCurrentIndex(index)
        self._last_load_index = self.load_combo.currentIndex()
        self.load_combo.currentIndexChanged.connect(self._on_load_changed)

        self.repeat_btn = QPushButton("Repeat last firing", self)
        self.repeat_btn.setToolTip(
            "Copy the cone, atmosphere, body, application, coat count, slip SG, "
            "schedule and load from this recipe's most recent firing"
        )
        self.repeat_btn.setVisible(existing_test is None)
        self.repeat_btn.setEnabled(bool(repeat_last_firing(self._conn, self._recipe_id)))
        self.repeat_btn.clicked.connect(self._on_repeat_last_firing)
        self.repeat_note = QLabel(self)
        self.repeat_note.setStyleSheet("color: #666; font-size: 11px;")
        self.repeat_note.setVisible(False)

        # -- test-tile measurements -----------------------------------------
        # -1 is the "not measured" sentinel so a measured zero (0.0) stays
        # distinguishable from "nobody measured this tile".
        self.shrinkage_spin = self._measurement_spin()
        self.absorption_spin = self._measurement_spin()
        if existing_test is not None and existing_test.shrinkage_percent is not None:
            self.shrinkage_spin.setValue(existing_test.shrinkage_percent)
        if existing_test is not None and existing_test.water_absorption_percent is not None:
            self.absorption_spin.setValue(existing_test.water_absorption_percent)

        measurement_hint = QLabel(
            "Absorption guide, studio rule of thumb rather than a test result: "
            "≤0.5% very vitrified · ≤3% vitrified · >6% porous.",
            self,
        )
        measurement_hint.setWordWrap(True)
        measurement_hint.setStyleSheet("color: #666; font-size: 11px;")

        self.schedule_editor = ScheduleEditor(self)
        self.schedule_editor.set_schedule(existing_test.schedule if existing_test else [])
        self.saved_schedule_picker = SavedSchedulePicker(
            self._conn, self.schedule_editor, self
        )

        form = QFormLayout()
        form.addRow("Date fired", self.date_edit)
        form.addRow("Kiln load", self.load_combo)
        form.addRow("", self.repeat_btn)
        form.addRow("", self.repeat_note)
        form.addRow("Cone fired", self.cone_edit)
        form.addRow("Atmosphere", self.atmosphere_combo)
        form.addRow("Surface result", self.surface_combo)
        form.addRow("Clay body", self.clay_body_combo)
        form.addRow("", self.clay_body_note)
        form.addRow("Applied by", self.application_combo)
        form.addRow("Coats", self.coats_spin)
        form.addRow("Slip SG", self.sg_spin)
        form.addRow("Base glaze", self.base_glaze_label)
        form.addRow("Top glaze (layer)", self.top_recipe_combo)
        form.addRow("Base coats", self.base_coats_spin)
        form.addRow("Top coats", self.top_coats_spin)
        form.addRow("Layer order", self.layer_order_combo)
        form.addRow("Recipe version fired", self.revision_combo)
        form.addRow("Linear shrinkage %", self.shrinkage_spin)
        form.addRow("Water absorption %", self.absorption_spin)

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
        caption_photo_btn = QPushButton("Caption…", self)
        caption_photo_btn.setToolTip("Name what this photo shows, e.g. \"rim\" or \"crazing close-up\"")
        caption_photo_btn.clicked.connect(self._on_edit_caption)
        earlier_photo_btn = QPushButton("Move earlier", self)
        earlier_photo_btn.clicked.connect(lambda: self._on_move_photo(-1))
        later_photo_btn = QPushButton("Move later", self)
        later_photo_btn.clicked.connect(lambda: self._on_move_photo(1))

        photo_buttons = QHBoxLayout()
        photo_buttons.addWidget(add_photo_btn)
        photo_buttons.addWidget(view_photo_btn)
        photo_buttons.addWidget(remove_photo_btn)
        photo_buttons.addWidget(caption_photo_btn)
        photo_buttons.addWidget(earlier_photo_btn)
        photo_buttons.addWidget(later_photo_btn)
        photo_buttons.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        if existing_test:
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save changes")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(
            QLabel("<b>Combined chemistry</b> (by coat share, saved with this tile)", self)
        )
        layout.addWidget(self.layer_chemistry_box)
        layout.addWidget(measurement_hint)
        layout.addWidget(QLabel("<b>Kiln schedule</b> (ramps and holds, optional)", self))
        layout.addWidget(self.saved_schedule_picker)
        layout.addWidget(self.schedule_editor)
        layout.addWidget(QLabel("Defects", self))
        layout.addLayout(defects_layout)
        layout.addWidget(QLabel("Notes", self))
        layout.addWidget(self.notes_edit)
        layout.addWidget(QLabel("Photos", self))
        layout.addWidget(self.photo_list)
        layout.addLayout(photo_buttons)
        layout.addWidget(buttons)

        self._update_layer_controls()

    # -- kiln loads -------------------------------------------------------------

    NEW_LOAD = "__new_load__"

    def _populate_loads(self, selected_id: Optional[int] = None) -> None:
        """Rebuild the load list: standalone, each load (with its test count), New."""
        counts = test_counts_by_firing(self._conn)
        self.load_combo.blockSignals(True)
        self.load_combo.clear()
        self.load_combo.addItem("\u2014 standalone (no load recorded) \u2014", None)
        for firing in firings_by_id(self._conn).values():
            count = counts.get(firing.id, 0)
            label = format_load(firing) + f" \u00b7 {count} test{'s' if count != 1 else ''}"
            self.load_combo.addItem(label, firing.id)
        self.load_combo.addItem("New load\u2026", self.NEW_LOAD)
        if selected_id is not None:
            index = self.load_combo.findData(selected_id)
            if index >= 0:
                self.load_combo.setCurrentIndex(index)
        self.load_combo.blockSignals(False)

    def _on_load_changed(self, _index: int) -> None:
        data = self.load_combo.currentData()
        if data == self.NEW_LOAD:
            # The sentinel is not a choice: put the previous selection back,
            # then let the new-load dialog supply a real one.
            self.load_combo.blockSignals(True)
            self.load_combo.setCurrentIndex(self._last_load_index)
            self.load_combo.blockSignals(False)
            dialog = FiringLoadDialog(self._conn, parent=self)
            if dialog.exec() and dialog.saved_firing is not None:
                firing = dialog.saved_firing
                self._populate_loads(selected_id=firing.id)
                self._last_load_index = self.load_combo.currentIndex()
                self._apply_load(firing)
            return

        self._last_load_index = self.load_combo.currentIndex()
        if isinstance(data, int):
            firing = get_firing(self._conn, data)
            if firing is not None:
                self._apply_load(firing)

    def _apply_load(self, firing: Firing) -> None:
        """Mirror the load's own details into the form.

        The load IS the firing, so its date/cone/atmosphere/schedule are the
        defaults for a test in it. Everything stays editable: the test's
        surface result, measurements and defects are its own, and a firing that
        overshot is worth recording on the test as well.
        """
        if firing.date_fired:
            self.date_edit.setText(firing.date_fired)
        if firing.cone_fired:
            self.cone_edit.setText(firing.cone_fired)
        if firing.atmosphere:
            self.atmosphere_combo.setCurrentText(firing.atmosphere)
        if firing.schedule:
            self.schedule_editor.set_schedule(firing.schedule)

    def _on_repeat_last_firing(self) -> None:
        defaults = repeat_last_firing(self._conn, self._recipe_id)
        if not defaults:
            return
        # Choose the load FIRST: selecting it mirrors the load's own
        # date/atmosphere/schedule, and the repeated values must win over that
        # mirroring (they are what the last firing actually ran).
        firing_id = defaults.get("firing_id")
        if firing_id is not None:
            index = self.load_combo.findData(firing_id)
            if index >= 0:
                self.load_combo.setCurrentIndex(index)
        self.date_edit.setText(defaults["date_fired"])
        self.cone_edit.setText(defaults["cone_fired"])
        self.atmosphere_combo.setCurrentText(defaults["atmosphere"])
        body_id = defaults.get("clay_body_id")
        if body_id is not None:
            index = self.clay_body_combo.findData(body_id)
            if index >= 0:
                self.clay_body_combo.setCurrentIndex(index)
        self.application_combo.setCurrentText(defaults["application"])
        self.coats_spin.setValue(defaults["coats"] or 0)
        self.sg_spin.setValue(defaults["specific_gravity"] or 0.0)
        top_id = defaults.get("top_recipe_id")
        top_index = self.top_recipe_combo.findData(top_id) if top_id is not None else 0
        self.top_recipe_combo.setCurrentIndex(top_index if top_index >= 0 else 0)
        self.base_coats_spin.setValue(defaults.get("base_coats") or 0)
        self.top_coats_spin.setValue(defaults.get("top_coats") or 0)
        order_index = self.layer_order_combo.findData(
            normalize_order(defaults.get("layer_order"))
        )
        if order_index >= 0:
            self.layer_order_combo.setCurrentIndex(order_index)
        self._update_layer_controls()
        self.schedule_editor.set_schedule(defaults["schedule"])
        self.repeat_note.setText(
            "Copied from the last firing \u2014 the recipe version still points at "
            "the current save; review before saving."
        )
        self.repeat_note.setVisible(True)

    # -- layered tile ----------------------------------------------------------

    def _coats_spin(self) -> QSpinBox:
        """A 0-20 coat field whose lowest position means "not recorded"."""
        spin = QSpinBox(self)
        spin.setRange(0, 20)
        spin.setSpecialValueText("—")
        return spin

    @staticmethod
    def _coats_value(spin: QSpinBox) -> Optional[int]:
        return spin.value() or None

    def _layer_is_active(self) -> bool:
        return self.top_recipe_combo.currentData() is not None

    def _update_layer_controls(self) -> None:
        active = self._layer_is_active()
        for widget in (self.base_coats_spin, self.top_coats_spin, self.layer_order_combo):
            widget.setEnabled(active)
        self._update_layer_preview()

    def _update_layer_preview(self) -> None:
        """Show the coat-weighted chemistry of the two layers, live."""
        if not self._layer_is_active():
            self.layer_chemistry_box.setHtml(
                "<span style='color:#666'>Single glaze: this tile records one recipe. "
                "Choose a top glaze to combine two layers.</span>"
            )
            return
        try:
            layered = compute_layered_chemistry(
                self._conn,
                self._recipe_id,
                int(self.top_recipe_combo.currentData()),
                self._coats_value(self.base_coats_spin),
                self._coats_value(self.top_coats_spin),
                self.layer_order_combo.currentData() or BASE_FIRST,
            )
        except ValueError as exc:
            self.layer_chemistry_box.setHtml(
                f"<span style='color:#a33'>{html.escape(str(exc))}</span>"
            )
            return

        lines = [
            html.escape(describe_layers(layered)),
            f"Coat share: base {layered.shares.base * 100:.0f}%, "
            f"top {layered.shares.top * 100:.0f}%.",
        ]
        if layered.umf.si_al_ratio is not None:
            lines.append(f"Combined Si:Al {layered.umf.si_al_ratio:.2f} : 1.")
        rows = format_umf_rows(layered.umf)
        if rows:
            lines.append(
                " · ".join(
                    f"{html.escape(oxide)} {html.escape(value)}" for _, oxide, value in rows
                )
            )
        else:
            lines.append("No combined UMF could be computed.")
        for note in layered.notes + layered.umf.warnings:
            lines.append(f"<span style='color:#666'>{html.escape(note)}</span>")
        self.layer_chemistry_box.setHtml("<br>".join(lines))

    # -- measurements ---------------------------------------------------------

    def _measurement_spin(self) -> QDoubleSpinBox:
        """A 0-100 % field whose lowest position means "not measured"."""
        spin = QDoubleSpinBox(self)
        spin.setRange(-1.0, 100.0)
        spin.setDecimals(1)
        spin.setSingleStep(0.1)
        spin.setSpecialValueText("\u2014 not measured")
        spin.setValue(-1.0)
        return spin

    @staticmethod
    def _measurement_value(spin: QDoubleSpinBox) -> Optional[float]:
        return None if spin.value() < 0 else round(float(spin.value()), 1)

    # -- photos -----------------------------------------------------------------

    def _refresh_photo_list(self) -> None:
        """One row per photo: its file name, then its caption."""
        selected = self.photo_list.currentRow()
        self.photo_list.clear()
        for rel_path in self._photo_paths:
            item = QListWidgetItem(photo_label(rel_path, self._photo_captions.get(rel_path, "")))
            item.setData(Qt.ItemDataRole.UserRole, rel_path)
            self.photo_list.addItem(item)
        if 0 <= selected < self.photo_list.count():
            self.photo_list.setCurrentRow(selected)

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
        self._added_photo_paths.append(rel_path)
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
        # The file is removed only after Save succeeds, so Cancel leaves the
        # stored firing test and its photo intact.
        self._photo_paths.remove(rel_path)
        self._photo_captions.pop(rel_path, None)
        self._refresh_photo_list()

    def reject(self) -> None:
        for rel_path in self._added_photo_paths:
            try:
                recipe_files.delete_photo(self._conn, rel_path)
            except OSError:
                pass
        self._added_photo_paths.clear()
        super().reject()

    def _cleanup_removed_photos(self) -> None:
        saved_paths = {normalize_path(path) for path in self._photo_paths}
        for rel_path in self._added_photo_paths:
            if normalize_path(rel_path) in saved_paths:
                continue
            try:
                recipe_files.delete_photo(self._conn, rel_path)
            except OSError:
                pass
        referenced = referenced_photo_paths(self._conn)
        for rel_path in self._original_photo_paths:
            if normalize_path(rel_path) in saved_paths:
                continue
            if normalize_path(rel_path) in referenced:
                continue
            try:
                recipe_files.delete_photo(self._conn, rel_path)
            except OSError:
                pass
        self._added_photo_paths.clear()

    def _on_edit_caption(self) -> None:
        item = self.photo_list.currentItem()
        if item is None:
            return
        rel_path = item.data(Qt.ItemDataRole.UserRole)
        text, accepted = QInputDialog.getText(
            self,
            "Photo caption",
            "What does this photo show?",
            QLineEdit.EchoMode.Normal,
            self._photo_captions.get(rel_path, ""),
        )
        if not accepted:
            return
        caption = clean_caption(text)
        if caption:
            self._photo_captions[rel_path] = caption
        else:
            self._photo_captions.pop(rel_path, None)
        self._refresh_photo_list()

    def _on_move_photo(self, delta: int) -> None:
        """Move the selected photo one place; the ends are no-ops."""
        item = self.photo_list.currentItem()
        if item is None:
            return
        rel_path = item.data(Qt.ItemDataRole.UserRole)
        index = self._photo_paths.index(rel_path)
        target = index + delta
        if target < 0 or target >= len(self._photo_paths):
            return
        self._photo_paths.insert(target, self._photo_paths.pop(index))
        self._refresh_photo_list()
        self.photo_list.setCurrentRow(target)

    # -- save ----------------------------------------------------------------

    def _collected_defects(self) -> list[str]:
        defects = [label for label, cb in self.defect_checkboxes.items() if cb.isChecked()]
        if self.other_defect_checkbox.isChecked():
            custom_text = self.other_defect_edit.text().strip()
            if custom_text:
                defects.append(custom_text)
        return defects

    def _update_clay_body_note(self) -> None:
        """Show the fit warning while no clay body is recorded."""
        self.clay_body_note.setVisible(self.clay_body_combo.currentData() is None)

    def _ask_previous_failure(self, warnings: list[str]) -> bool:
        """Ask whether to save despite this pairing's recorded failures.

        Cancel is the default and the escape action: the point of the check is
        to make the potter look, not to make saving harder.
        """
        box = QMessageBox(self)
        box.setWindowTitle("This pairing has failed before")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("This recipe has already failed on this clay body.")
        box.setInformativeText(
            "\n\n".join(warnings) + "\n\nSave this firing anyway?"
        )
        save_button = box.addButton("Save anyway", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is save_button

    def _on_accept(self) -> None:
        schedule = self.schedule_editor.schedule()
        problems = validate_schedule(schedule)
        if problems:
            QMessageBox.warning(
                self,
                "Check the kiln schedule",
                "\n".join(problems),
            )
            return

        if self._layer_is_active():
            # Check again now, not only in the live preview: the top recipe
            # could have been deleted while this dialog was open.
            try:
                compute_layered_chemistry(
                    self._conn,
                    self._recipe_id,
                    int(self.top_recipe_combo.currentData()),
                    self._coats_value(self.base_coats_spin),
                    self._coats_value(self.top_coats_spin),
                    self.layer_order_combo.currentData() or BASE_FIRST,
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Check the layered tile", str(exc))
                return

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
            photo_captions=dict(self._photo_captions),
            clay_body_id=self.clay_body_combo.currentData(),
            application=self.application_combo.currentText().strip(),
            coats=self.coats_spin.value() or None,
            specific_gravity=self.sg_spin.value() or None,
            top_recipe_id=self.top_recipe_combo.currentData(),
            base_coats=self._coats_value(self.base_coats_spin),
            top_coats=self._coats_value(self.top_coats_spin),
            layer_order=self.layer_order_combo.currentData() or BASE_FIRST,
            recipe_revision_id=self.revision_combo.currentData(),
            shrinkage_percent=self._measurement_value(self.shrinkage_spin),
            water_absorption_percent=self._measurement_value(self.absorption_spin),
            schedule=schedule,
        )
        # The only moment this can still change your mind: check what this
        # pairing has done before, before the row is written.
        warnings = firing_history_warnings(self._conn, firing_test)
        if warnings and not self.confirm_previous_failure(warnings):
            return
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
        selected_load = self.load_combo.currentData()
        try:
            if isinstance(selected_load, int):
                attach_test(self._conn, firing_test.id, selected_load)
            else:
                detach_test(self._conn, firing_test.id)
        except (ValueError, sqlite3.Error) as exc:
            # The test itself is saved; only the grouping failed. Say so and
            # still close, rather than reporting a save failure that wasn't one.
            report_write_failure(self, "Couldn't link the firing to its kiln load", exc)

        self._cleanup_removed_photos()
        self.saved_test = firing_test
        self.accept()
