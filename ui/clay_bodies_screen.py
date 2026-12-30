"""
Clay Bodies tab: browse/add/edit/delete the user's tracked clay bodies
(name, cone range, COE, recipe, notes), mirroring materials_browser.py's
shape -- Edit/Delete sit next to Name for reachability, same reasoning as
that tab. Emits `changed` whenever the list is modified so the
Chemistry panel's clay-body picker (compatibility/crazing-shivering
check) can refresh without this screen needing to know about it
directly.

When a clay body links a saved recipe, the selected row is placed on the
Fabbri & Fiori geochemical ternary diagram under the table. Below the
diagram are an analysis of that position, cone 6 / cone 10 vitrification
advice, white-body colour advice when the body lands in the white field,
and a glaze picker with fit advice and a trial change preview.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QComboBox,
    QDoubleSpinBox,
)

from core.chemistry.clay_body_advice import (
    ANALYSIS_CAVEAT,
    ANALYSIS_SECTION_TITLES,
    TRIAL_SWAP,
    TRIAL_TARGET_BODY,
    TRIAL_TARGET_GLAZE,
    FitTrialSuggestion,
    GlazeFitAdvice,
    analyze_clay_body,
    estimated_cone_range,
    glaze_fit_advice,
    preview_fit_change,
)
from core.chemistry.fabbri_fiori import FabbriFioriPosition, fabbri_fiori_for_recipe
from core.clay_body_tests import delete_test, list_tests, test_log_summary
from core.models import (
    clay_body_coe_conversion_note,
    clay_body_coe_in_app_unit,
    delete_clay_body,
    get_recipe,
    list_clay_bodies,
    list_materials,
    list_recipes,
)
from ui.error_reporting import report_write_failure
from ui.clay_body_dialog import ClayBodyDialog
from ui.clay_body_test_dialog import ClayBodyTestDialog
from ui.fabbri_fiori_widget import FabbriFioriWidget
from ui.table_cells import compact_table, tooltip_cells

COL_NAME = 0
COL_EDIT = 1
COL_DELETE = 2
COL_CONE_RANGE = 3
COL_COE = 4
COL_RECIPE = 5
COL_NOTES = 6

NO_ANALYSIS_HINT = (
    "Select a clay body with a linked recipe to see its analysis and vitrification advice."
)
NO_GLAZE_HINT = (
    "Select a saved glaze to compare its COE with this clay body and see fit suggestions."
)


class ClayBodiesScreen(QWidget):
    changed = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._bodies = []
        self._recipe_names: dict[int, str] = {}
        self._current_position: Optional[FabbriFioriPosition] = None
        self._current_glaze_advice: Optional[GlazeFitAdvice] = None
        self._fit_trial_suggestion: Optional[FitTrialSuggestion] = None
        self._replace_combo_recipe_id: Optional[int] = None
        self._test_rows = []

        add_btn = QPushButton("+ Add clay body…", self)
        add_btn.clicked.connect(self._on_add_clicked)

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("<b>Clay Bodies</b>", self))
        header_row.addStretch(1)
        header_row.addWidget(add_btn)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(["Name", "", "", "Cone range", "COE (x10⁻⁷/°C)", "Recipe", "Notes"])
        compact_table(self.table, stretch_columns=(COL_NAME,))
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_CONE_RANGE, 90)
        self.table.setColumnWidth(COL_COE, 110)
        self.table.setColumnWidth(COL_RECIPE, 120)
        self.table.setColumnWidth(COL_NOTES, 160)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._update_diagram)

        self.diagram_chart = FabbriFioriWidget(self)
        self.diagram_caption = QLabel(self)
        self.diagram_caption.setWordWrap(True)
        self.diagram_caption.setStyleSheet("color: #333;")
        self.diagram_footnote = QLabel(
            "Other oxides = all remaining oxides in the recipe analysis "
            "(Fe2O3, TiO2, CaO, MgO, Na2O, K2O and minor oxides). "
            "Regions are indicative fields after Fabbri & Fiori (1985); "
            "the Cambodia field follows Ngun et al. (2011).",
            self,
        )
        self.diagram_footnote.setWordWrap(True)
        self.diagram_footnote.setStyleSheet("color: #666; font-size: 10px;")

        self.analysis_placeholder = QLabel(NO_ANALYSIS_HINT, self)
        self.analysis_placeholder.setWordWrap(True)
        self.analysis_placeholder.setStyleSheet("color: #666; font-style: italic;")

        self.analysis_widget = QWidget(self)
        self.analysis_widget.setAccessibleName("Clay body analysis")
        analysis_layout = QVBoxLayout(self.analysis_widget)
        analysis_layout.setContentsMargins(0, 0, 0, 0)
        analysis_caveat = QLabel(ANALYSIS_CAVEAT, self.analysis_widget)
        analysis_caveat.setWordWrap(True)
        analysis_caveat.setStyleSheet("color: #666; font-size: 10px;")
        analysis_layout.addWidget(analysis_caveat)
        self.analysis_labels: dict[str, QLabel] = {}
        for key, title in ANALYSIS_SECTION_TITLES:
            analysis_layout.addWidget(QLabel(f"<b>{title}</b>", self.analysis_widget))
            label = QLabel(self.analysis_widget)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            analysis_layout.addWidget(label)
            self.analysis_labels[key] = label

        analysis_layout.addWidget(
            QLabel("<b>Better vitrification at cone 6 and cone 10</b>", self.analysis_widget)
        )
        analysis_layout.addWidget(QLabel("<b>Cone 6</b>", self.analysis_widget))
        self.cone6_label = QLabel(self.analysis_widget)
        self.cone6_label.setWordWrap(True)
        self.cone6_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        analysis_layout.addWidget(self.cone6_label)
        analysis_layout.addWidget(QLabel("<b>Cone 10</b>", self.analysis_widget))
        self.cone10_label = QLabel(self.analysis_widget)
        self.cone10_label.setWordWrap(True)
        self.cone10_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        analysis_layout.addWidget(self.cone10_label)

        self.whiteness_heading = QLabel(
            "<b>Whiter fired body (white stoneware field)</b>", self.analysis_widget
        )
        self.whiteness_label = QLabel(self.analysis_widget)
        self.whiteness_label.setWordWrap(True)
        self.whiteness_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        analysis_layout.addWidget(self.whiteness_heading)
        analysis_layout.addWidget(self.whiteness_label)

        self.test_log_widget = QWidget(self)
        self.test_log_widget.setAccessibleName("Clay body test log")
        test_log_layout = QVBoxLayout(self.test_log_widget)
        test_log_layout.setContentsMargins(0, 0, 0, 0)
        test_header = QHBoxLayout()
        test_header.addWidget(QLabel("<b>Clay body test log</b>", self.test_log_widget))
        test_header.addStretch(1)
        self.add_test_button = QPushButton("+ Add test…", self.test_log_widget)
        self.add_test_button.setAccessibleName("Add clay body test")
        self.add_test_button.clicked.connect(self._on_add_test_clicked)
        test_header.addWidget(self.add_test_button)
        self.edit_test_button = QPushButton("Edit selected test", self.test_log_widget)
        self.edit_test_button.setAccessibleName("Edit selected clay body test")
        self.edit_test_button.clicked.connect(self._on_edit_test_clicked)
        self.edit_test_button.setEnabled(False)
        test_header.addWidget(self.edit_test_button)
        self.delete_test_button = QPushButton("Delete selected test", self.test_log_widget)
        self.delete_test_button.setAccessibleName("Delete selected clay body test")
        self.delete_test_button.clicked.connect(self._on_delete_test_clicked)
        self.delete_test_button.setEnabled(False)
        test_header.addWidget(self.delete_test_button)
        test_log_layout.addLayout(test_header)
        test_hint = QLabel(
            "Record one row per cone. Low water absorption and high density, "
            "shrinkage, and strength show a mature body.",
            self.test_log_widget,
        )
        test_hint.setWordWrap(True)
        test_hint.setStyleSheet("color: #666; font-size: 10px;")
        test_log_layout.addWidget(test_hint)
        self.test_log_summary = QLabel(self.test_log_widget)
        self.test_log_summary.setWordWrap(True)
        self.test_log_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        test_log_layout.addWidget(self.test_log_summary)
        self.test_log_table = QTableWidget(0, 5, self.test_log_widget)
        self.test_log_table.setHorizontalHeaderLabels(
            [
                "Cone",
                "Water absorption (%)",
                "Fired shrinkage (%)",
                "Density (g/cm³)",
                "Strength (MPa)",
            ]
        )
        compact_table(self.test_log_table)
        self.test_log_table.setColumnWidth(0, 50)
        self.test_log_table.setColumnWidth(1, 125)
        self.test_log_table.setColumnWidth(2, 115)
        self.test_log_table.setColumnWidth(3, 95)
        self.test_log_table.setColumnWidth(4, 100)
        self.test_log_table.verticalHeader().setVisible(False)
        self.test_log_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.test_log_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.test_log_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.test_log_table.itemSelectionChanged.connect(self._update_test_action_buttons)
        self.test_log_table.cellDoubleClicked.connect(lambda _row, _col: self._on_edit_test_clicked())
        self.test_log_table.setMaximumHeight(180)
        test_log_layout.addWidget(self.test_log_table)

        self.fit_widget = QWidget(self)
        self.fit_widget.setAccessibleName("Glaze fit advice")
        fit_layout = QVBoxLayout(self.fit_widget)
        fit_layout.setContentsMargins(0, 0, 0, 0)
        fit_layout.addWidget(QLabel("<b>Glaze fit</b>", self.fit_widget))
        glaze_row = QHBoxLayout()
        glaze_row.addWidget(QLabel("Glaze:", self.fit_widget))
        self.glaze_combo = QComboBox(self.fit_widget)
        self.glaze_combo.setAccessibleName("Glaze for fit advice")
        self.glaze_combo.setAccessibleDescription(
            "Pick a saved recipe to compare its estimated COE with this clay body."
        )
        self.glaze_combo.currentIndexChanged.connect(self._on_glaze_changed)
        glaze_row.addWidget(self.glaze_combo, 1)
        fit_layout.addLayout(glaze_row)
        self.glaze_fit_label = QLabel(self.fit_widget)
        self.glaze_fit_label.setWordWrap(True)
        self.glaze_fit_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fit_layout.addWidget(self.glaze_fit_label)

        self.fit_trial_button = QPushButton("Try suggestion in preview", self.fit_widget)
        self.fit_trial_button.setAccessibleDescription(
            "Fill the trial preview with this suggested change. The recipe is not changed."
        )
        self.fit_trial_button.clicked.connect(self._on_try_suggestion)
        self.fit_trial_button.setVisible(False)
        fit_layout.addWidget(self.fit_trial_button)

        self.preview_hint = QLabel(
            "See how adding, removing, or swapping a material changes estimated COE and fit risk.",
            self.fit_widget,
        )
        self.preview_hint.setWordWrap(True)
        self.preview_hint.setStyleSheet("color: #666; font-size: 10px;")
        preview_title = QLabel("<b>Trial change preview</b>", self.fit_widget)
        preview_title.setAccessibleName("Trial change preview")
        fit_layout.addWidget(preview_title)
        fit_layout.addWidget(self.preview_hint)

        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("Change:", self.fit_widget))
        self.preview_target_combo = QComboBox(self.fit_widget)
        self.preview_target_combo.setAccessibleName("Trial change target")
        self.preview_target_combo.setAccessibleDescription(
            "Choose the clay body recipe or the glaze recipe for the trial change."
        )
        self.preview_target_combo.addItem("Clay body recipe", TRIAL_TARGET_BODY)
        self.preview_target_combo.addItem("Glaze recipe", TRIAL_TARGET_GLAZE)
        self.preview_target_combo.currentIndexChanged.connect(self._update_preview)
        preview_row.addWidget(self.preview_target_combo, 1)
        self.preview_direction_combo = QComboBox(self.fit_widget)
        self.preview_direction_combo.setAccessibleName("Trial change direction")
        self.preview_direction_combo.addItem("Add", 1)
        self.preview_direction_combo.addItem("Remove", -1)
        self.preview_direction_combo.addItem("Swap", TRIAL_SWAP)
        self.preview_direction_combo.currentIndexChanged.connect(self._on_preview_direction_changed)
        preview_row.addWidget(self.preview_direction_combo)
        self.preview_amount_spin = QDoubleSpinBox(self.fit_widget)
        self.preview_amount_spin.setAccessibleName("Trial amount")
        self.preview_amount_spin.setRange(0.1, 50.0)
        self.preview_amount_spin.setDecimals(1)
        self.preview_amount_spin.setSingleStep(0.5)
        self.preview_amount_spin.setValue(2.0)
        self.preview_amount_spin.setSuffix(" %")
        self.preview_amount_spin.valueChanged.connect(self._update_preview)
        preview_row.addWidget(self.preview_amount_spin)
        fit_layout.addLayout(preview_row)

        self.preview_replace_widget = QWidget(self.fit_widget)
        replace_row = QHBoxLayout(self.preview_replace_widget)
        replace_row.setContentsMargins(0, 0, 0, 0)
        replace_row.addWidget(QLabel("Replace:", self.preview_replace_widget))
        self.preview_replace_combo = QComboBox(self.preview_replace_widget)
        self.preview_replace_combo.setAccessibleName("Material to replace")
        self.preview_replace_combo.setAccessibleDescription(
            "Pick a material already in the selected recipe to swap out."
        )
        self.preview_replace_combo.currentIndexChanged.connect(self._update_preview)
        replace_row.addWidget(self.preview_replace_combo, 1)
        self.preview_replace_widget.setVisible(False)
        fit_layout.addWidget(self.preview_replace_widget)

        material_row = QHBoxLayout()
        self.preview_material_label = QLabel("Material:", self.fit_widget)
        material_row.addWidget(self.preview_material_label)
        self.preview_material_combo = QComboBox(self.fit_widget)
        self.preview_material_combo.setAccessibleName("Material for trial change")
        self.preview_material_combo.setAccessibleDescription(
            "Pick a saved material with an oxide analysis to add, remove, or swap in for the trial."
        )
        self.preview_material_combo.currentIndexChanged.connect(self._update_preview)
        material_row.addWidget(self.preview_material_combo, 1)
        fit_layout.addLayout(material_row)

        self.preview_label = QLabel(self.fit_widget)
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fit_layout.addWidget(self.preview_label)

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(QLabel("<b>Fabbri & Fiori diagram</b>", self))
        layout.addWidget(self.diagram_chart)
        layout.addWidget(self.diagram_caption)
        layout.addWidget(self.diagram_footnote)
        layout.addWidget(self.analysis_placeholder)
        layout.addWidget(self.analysis_widget)
        layout.addWidget(self.test_log_widget)
        layout.addWidget(self.fit_widget)

        self.refresh()

    def refresh(self, select_id: Optional[int] = None) -> None:
        bodies = list_clay_bodies(self._conn)
        self._bodies = bodies
        self._replace_combo_recipe_id = None
        recipes = list_recipes(self._conn)
        self._recipe_names = {recipe.id: recipe.name for recipe in recipes}
        self._refresh_glaze_combo(recipes)
        self._refresh_material_combo()
        self.count_label.setText(f"{len(bodies)} clay bod{'y' if len(bodies) == 1 else 'ies'}")

        wanted_id = select_id
        if wanted_id is None:
            wanted_id = self._selected_body_id()

        self.table.blockSignals(True)
        self.table.setRowCount(len(bodies))
        for row, cb in enumerate(bodies):
            self.table.setItem(row, COL_NAME, QTableWidgetItem(cb.name))

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(lambda checked=False, cbid=cb.id: self._on_edit_clicked(cbid))
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip(f"Delete {cb.name}")
            delete_btn.clicked.connect(lambda checked=False, cbid=cb.id, name=cb.name: self._on_delete_clicked(cbid, name))
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_CONE_RANGE, QTableWidgetItem(cb.cone_range or "—"))
            body_coe = clay_body_coe_in_app_unit(cb)
            coe_item = QTableWidgetItem(f"{body_coe:g}" if body_coe is not None else "—")
            coe_note = clay_body_coe_conversion_note(cb)
            if body_coe is not None and coe_note:
                coe_item.setToolTip(f"{body_coe:g} — {coe_note}")
            self.table.setItem(row, COL_COE, coe_item)
            recipe_name = self._recipe_names.get(cb.recipe_id) if cb.recipe_id else None
            self.table.setItem(row, COL_RECIPE, QTableWidgetItem(recipe_name or "—"))
            self.table.setItem(row, COL_NOTES, QTableWidgetItem(cb.notes or ""))
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

        selected_row = None
        if wanted_id is not None:
            for row, cb in enumerate(bodies):
                if cb.id == wanted_id:
                    selected_row = row
                    break
        if selected_row is None:
            for row, cb in enumerate(bodies):
                if cb.recipe_id is not None:
                    selected_row = row
                    break
        if selected_row is None and bodies:
            selected_row = 0
        if selected_row is not None:
            self.table.selectRow(selected_row)
        self.table.blockSignals(False)
        self._update_diagram()

    def _refresh_glaze_combo(self, recipes) -> None:
        previous = self.glaze_combo.currentData()
        self.glaze_combo.blockSignals(True)
        self.glaze_combo.clear()
        self.glaze_combo.addItem("(select a glaze…)", None)
        for recipe in sorted(recipes, key=lambda item: item.name.lower()):
            self.glaze_combo.addItem(recipe.name, recipe.id)
        index = self.glaze_combo.findData(previous)
        self.glaze_combo.setCurrentIndex(index if index >= 0 else 0)
        self.glaze_combo.blockSignals(False)

    def _refresh_material_combo(self) -> None:
        previous = self.preview_material_combo.currentData()
        self.preview_material_combo.blockSignals(True)
        self.preview_material_combo.clear()
        self.preview_material_combo.addItem("(choose a material…)", None)
        for material in sorted(list_materials(self._conn), key=lambda item: item.name.lower()):
            if material.oxide_analysis:
                self.preview_material_combo.addItem(material.name, material.id)
        index = self.preview_material_combo.findData(previous)
        self.preview_material_combo.setCurrentIndex(index if index >= 0 else 0)
        self.preview_material_combo.blockSignals(False)

    def _selected_body_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if 0 <= row < len(self._bodies):
            return self._bodies[row].id
        return None

    def _selected_body(self):
        row = self.table.currentRow()
        if 0 <= row < len(self._bodies):
            return self._bodies[row]
        return None

    def _update_test_action_buttons(self) -> None:
        enabled = 0 <= self.test_log_table.currentRow() < len(self._test_rows)
        self.edit_test_button.setEnabled(enabled)
        self.delete_test_button.setEnabled(enabled)

    def _update_test_log(self, body, position: Optional[FabbriFioriPosition]) -> None:
        self._test_rows = []
        self.test_log_table.setRowCount(0)
        if body is None or body.id is None:
            self.test_log_widget.setVisible(False)
            self.test_log_summary.setText("")
            self._update_test_action_buttons()
            return
        self.test_log_widget.setVisible(True)
        tests = list_tests(self._conn, body.id)
        self._test_rows = tests
        estimated = (
            estimated_cone_range(position)
            if position is not None and position.in_triangle
            else ""
        )
        self.test_log_summary.setText(
            test_log_summary(tests, estimated, has_recipe=body.recipe_id is not None)
        )
        self.test_log_table.setRowCount(len(tests))
        for row, test in enumerate(tests):
            values = [
                test.cone,
                f"{test.water_absorption:.1f}" if test.water_absorption is not None else "—",
                f"{test.fired_shrinkage:.1f}" if test.fired_shrinkage is not None else "—",
                f"{test.density:.2f}" if test.density is not None else "—",
                f"{test.strength:.1f}" if test.strength is not None else "—",
            ]
            for column, value in enumerate(values):
                self.test_log_table.setItem(row, column, QTableWidgetItem(value))
        self.test_log_table.resizeRowsToContents()
        tooltip_cells(self.test_log_table)
        self._update_test_action_buttons()

    def _open_test_dialog(self, test=None) -> None:
        body = self._selected_body()
        if body is None or body.id is None:
            return
        dialog = ClayBodyTestDialog(self._conn, body.id, body.name, test=test, parent=self)
        if dialog.exec() and dialog.saved_test is not None:
            self._update_diagram()

    def _on_add_test_clicked(self) -> None:
        self._open_test_dialog()

    def _on_edit_test_clicked(self) -> None:
        row = self.test_log_table.currentRow()
        if 0 <= row < len(self._test_rows):
            self._open_test_dialog(self._test_rows[row])

    def _on_delete_test_clicked(self) -> None:
        row = self.test_log_table.currentRow()
        if not 0 <= row < len(self._test_rows):
            return
        test = self._test_rows[row]
        cone = test.cone or "this cone"
        confirm = QMessageBox.question(
            self,
            "Delete clay body test",
            f"Delete the test at {cone}? This cannot be undone.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_test(self._conn, test.id)
        except sqlite3.Error as exc:
            report_write_failure(
                self,
                "Couldn't delete clay body test",
                exc,
                summary=f"The test at {cone} is still in the log.",
            )
            return
        self._update_diagram()

    def _update_diagram(self) -> None:
        body = self._selected_body()
        position = None
        if body is None:
            text = "Select a clay body to see its Fabbri and Fiori position."
        elif body.recipe_id is None:
            text = f"{body.name} has no recipe. Choose Edit and pick a Recipe to plot it on the diagram."
        else:
            position = fabbri_fiori_for_recipe(self._conn, body.recipe_id)
            if not position.in_triangle:
                text = " ".join(position.warnings) or "This clay body cannot be placed on the diagram."
            else:
                recipe_name = self._recipe_names.get(body.recipe_id, "Recipe")
                verdict = (
                    "Lands in: " + ", ".join(position.regions) + "."
                    if position.regions
                    else "Outside the named regions."
                )
                text = (
                    f"{body.name} ({recipe_name}): SiO2 {position.sio2_pct:.1f}%, "
                    f"Al2O3 {position.al2o3_pct:.1f}%, other oxides {position.other_pct:.1f}%. {verdict}"
                )
                if position.warnings:
                    text += " " + " ".join(position.warnings)
        self._current_position = (
            position if position is not None and position.in_triangle else None
        )
        self.diagram_chart.set_position(position)
        self.diagram_caption.setText(text)
        self.diagram_chart.setAccessibleDescription(text)
        self._update_test_log(body, position)
        self._update_analysis(body, position)

    def _update_analysis(self, body, position: Optional[FabbriFioriPosition]) -> None:
        if body is None or position is None or not position.in_triangle:
            self._current_glaze_advice = None
            self.analysis_placeholder.setVisible(True)
            if position is not None and position.warnings:
                self.analysis_placeholder.setText(
                    " ".join(position.warnings)
                    + " Analysis needs a clay body inside the diagram."
                )
            else:
                self.analysis_placeholder.setText(NO_ANALYSIS_HINT)
            self.analysis_widget.setVisible(False)
            self.fit_widget.setVisible(False)
            self.glaze_fit_label.setText("")
            self.preview_label.setText("")
            return

        advice = analyze_clay_body(position)
        self.analysis_placeholder.setVisible(False)
        self.analysis_widget.setVisible(True)
        for section in advice.sections:
            label = self.analysis_labels.get(section.key)
            if label is not None:
                label.setText(section.text)
        self.cone6_label.setText(advice.cone6_advice)
        self.cone10_label.setText(advice.cone10_advice)
        white = advice.whiteness_advice is not None
        self.whiteness_heading.setVisible(white)
        self.whiteness_label.setVisible(white)
        self.whiteness_label.setText(advice.whiteness_advice or "")
        self.fit_widget.setVisible(True)
        self._update_glaze_fit()

    def _update_glaze_fit(self) -> None:
        body = self._selected_body()
        position = self._current_position
        if body is None or body.recipe_id is None or position is None or not position.in_triangle:
            self._current_glaze_advice = None
            self.glaze_fit_label.setText("")
            self._set_fit_trial(None)
            self._update_preview()
            return
        glaze_id = self.glaze_combo.currentData()
        if glaze_id is None:
            self._current_glaze_advice = None
            self.glaze_fit_label.setText(NO_GLAZE_HINT)
            self._set_fit_trial(None)
            self._update_preview()
            return
        advice = glaze_fit_advice(
            self._conn,
            body.recipe_id,
            clay_body_coe_in_app_unit(body),
            glaze_id,
            position=position,
        )
        self._current_glaze_advice = advice
        parts = [advice.summary]
        parts.extend(advice.suggestions)
        if advice.caveat:
            parts.append(advice.caveat)
        coe_note = clay_body_coe_conversion_note(body)
        if coe_note and advice.body_coe is not None and not advice.body_coe_estimated:
            parts.append(coe_note)
        self.glaze_fit_label.setText("\n\n".join(part for part in parts if part))
        self._set_fit_trial(advice.trials[0] if advice.trials else None)
        self._update_preview()

    def _set_fit_trial(self, trial: Optional[FitTrialSuggestion]) -> None:
        self._fit_trial_suggestion = trial
        self.fit_trial_button.setVisible(trial is not None)
        if trial is not None:
            self.fit_trial_button.setText(trial.label)

    def _on_try_suggestion(self) -> None:
        if self._fit_trial_suggestion is not None:
            self._fill_preview_from_trial(self._fit_trial_suggestion)

    def _fill_preview_from_trial(self, trial: FitTrialSuggestion) -> None:
        blocked = [
            self.preview_target_combo,
            self.preview_direction_combo,
            self.preview_amount_spin,
            self.preview_material_combo,
        ]
        for widget in blocked:
            widget.blockSignals(True)
        self.preview_target_combo.setCurrentIndex(
            max(0, self.preview_target_combo.findData(trial.target))
        )
        direction = (
            TRIAL_SWAP
            if trial.replace_material_id is not None
            else (1 if trial.amount_pct > 0 else -1)
        )
        self.preview_direction_combo.setCurrentIndex(
            max(0, self.preview_direction_combo.findData(direction))
        )
        self.preview_amount_spin.setValue(abs(trial.amount_pct))
        material_index = self.preview_material_combo.findData(trial.material_id)
        if material_index >= 0:
            self.preview_material_combo.setCurrentIndex(material_index)
        for widget in blocked:
            widget.blockSignals(False)
        self._sync_preview_direction()
        if trial.replace_material_id is not None:
            self._ensure_replace_combo()
            self.preview_replace_combo.blockSignals(True)
            replace_index = self.preview_replace_combo.findData(trial.replace_material_id)
            if replace_index >= 0:
                self.preview_replace_combo.setCurrentIndex(replace_index)
            self.preview_replace_combo.blockSignals(False)
        self._update_preview()

    def _preview_target_recipe_id(self) -> Optional[int]:
        if (self.preview_target_combo.currentData() or TRIAL_TARGET_BODY) == TRIAL_TARGET_BODY:
            body = self._selected_body()
            return body.recipe_id if body is not None else None
        return self.glaze_combo.currentData()

    def _ensure_replace_combo(self) -> None:
        recipe_id = self._preview_target_recipe_id()
        if recipe_id == self._replace_combo_recipe_id:
            return
        self._replace_combo_recipe_id = recipe_id
        previous = self.preview_replace_combo.currentData()
        self.preview_replace_combo.blockSignals(True)
        self.preview_replace_combo.clear()
        self.preview_replace_combo.addItem("(choose a material…)", None)
        recipe = get_recipe(self._conn, recipe_id) if recipe_id is not None else None
        if recipe is not None:
            seen: set[int] = set()
            for item in recipe.items:
                if item.amount <= 0 or item.material_id in seen:
                    continue
                seen.add(item.material_id)
                name = item.material_name or f"Material {item.material_id}"
                self.preview_replace_combo.addItem(name, item.material_id)
        index = self.preview_replace_combo.findData(previous)
        self.preview_replace_combo.setCurrentIndex(index if index >= 0 else 0)
        self.preview_replace_combo.blockSignals(False)

    def _sync_preview_direction(self) -> None:
        is_swap = self.preview_direction_combo.currentData() == TRIAL_SWAP
        self.preview_replace_widget.setVisible(is_swap)
        self.preview_material_label.setText("With:" if is_swap else "Material:")

    def _on_preview_direction_changed(self, _index: int = 0) -> None:
        self._sync_preview_direction()
        self._update_preview()

    def _update_preview(self) -> None:
        body = self._selected_body()
        glaze_id = self.glaze_combo.currentData()
        material_id = self.preview_material_combo.currentData()
        if body is None or body.recipe_id is None:
            self.preview_label.setText("")
            return
        if glaze_id is None:
            self.preview_label.setText(
                "Pick a saved glaze above, then choose a material to preview a trial change."
            )
            return
        is_swap = self.preview_direction_combo.currentData() == TRIAL_SWAP
        if is_swap:
            self._ensure_replace_combo()
        if material_id is None:
            self.preview_label.setText(
                "Choose a material to preview a trial change to the clay body recipe or "
                "the glaze recipe."
            )
            return
        replace_id: Optional[int] = None
        amount = self.preview_amount_spin.value()
        if is_swap:
            replace_id = self.preview_replace_combo.currentData()
            if replace_id is None:
                self.preview_label.setText("Choose the material to replace in the recipe.")
                return
        else:
            amount *= float(self.preview_direction_combo.currentData() or 1)
        body_coe = clay_body_coe_in_app_unit(body)
        preview = preview_fit_change(
            self._conn,
            body.recipe_id,
            body_coe,
            glaze_id,
            self.preview_target_combo.currentData() or TRIAL_TARGET_BODY,
            material_id,
            amount,
            replace_material_id=replace_id,
        )
        parts = [preview.summary]
        if preview.caveat:
            parts.append(preview.caveat)
        coe_note = clay_body_coe_conversion_note(body)
        if coe_note and body_coe is not None:
            parts.append(coe_note)
        self.preview_label.setText("\n\n".join(part for part in parts if part))

    def _on_glaze_changed(self, _index: int = 0) -> None:
        self._update_glaze_fit()

    def _other_names_lower(self, excluding_id: Optional[int]) -> set[str]:
        return {cb.name.lower() for cb in list_clay_bodies(self._conn) if cb.id != excluding_id}

    def _on_add_clicked(self) -> None:
        dialog = ClayBodyDialog(self._conn, other_names_lower=self._other_names_lower(None), parent=self)
        if dialog.exec() and dialog.saved_clay_body is not None:
            self.refresh(select_id=dialog.saved_clay_body.id)
            self.changed.emit()

    def _on_edit_clicked(self, clay_body_id: int) -> None:
        existing = next((cb for cb in list_clay_bodies(self._conn) if cb.id == clay_body_id), None)
        if existing is None:
            return  # deleted from under us -- nothing to edit
        dialog = ClayBodyDialog(
            self._conn,
            existing_clay_body=existing,
            other_names_lower=self._other_names_lower(clay_body_id),
            parent=self,
        )
        if dialog.exec() and dialog.saved_clay_body is not None:
            self.refresh(select_id=dialog.saved_clay_body.id)
            self.changed.emit()

    def _on_delete_clicked(self, clay_body_id: int, name: str) -> None:
        confirm = QMessageBox.question(self, "Delete clay body", f'Delete "{name}"? This cannot be undone.')
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_clay_body(self._conn, clay_body_id)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the main window's recipe delete: report it and
            # leave the row in the table, since the body is still in the DB.
            report_write_failure(
                self, "Couldn't delete clay body", exc, summary=f'"{name}" is still in your clay bodies.'
            )
            return
        self.refresh()
        self.changed.emit()
