"""
Find recipes by measured properties: cone, COE, required/excluded materials,
durability zone.

This is not a second search box -- it is the question the chemistry engine
exists to answer ("what can I make at cone 6 without barium that isn't a
durability risk"), pointed at the saved library. The dialog owns only controls
and presentation; every decision about what matches lives in
core/recipe_filter.py so it can be tested without Qt.

A recipe that cannot be evaluated appears in the summary count rather than
quietly vanishing from the table: a filter that silently hides half the library
is worse than one that says "2 could not be evaluated (missing analyses)".
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.chemistry.cone_temps import CONE_ORDER
from core.models import list_materials
from core.recipe_filter import FilterReport, RecipeFilter, filter_recipes
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

ANY_CONE = "Any"
ANY_COE = 0.0  # the spins' special-value text; a real COE is never 0


class _MaterialPicker(QGroupBox):
    """A combo of every material plus a list of the ones chosen."""

    changed = Signal()

    def __init__(self, materials: list[tuple[int, str]], title: str, parent=None):
        super().__init__(title, parent)
        self.combo = QComboBox(self)
        for material_id, name in materials:
            self.combo.addItem(name, material_id)
        self.combo.setAccessibleName(f"{title}: material to add")
        self.add_button = QPushButton("Add", self)
        self.add_button.clicked.connect(self._add_current)
        self.add_button.setAccessibleName(f"Add to {title.lower()}")
        self.chosen = QListWidget(self)
        self.chosen.setMaximumHeight(90)
        self.chosen.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.chosen.setAccessibleName(f"{title}: chosen materials")
        self.chosen.setAccessibleDescription("Materials this condition applies to.")
        self.remove_button = QPushButton("Remove", self)
        self.remove_button.clicked.connect(self._remove_current)
        self.remove_button.setAccessibleName(f"Remove from {title.lower()}")

        top = QHBoxLayout()
        top.addWidget(self.combo, 1)
        top.addWidget(self.add_button)
        bottom = QHBoxLayout()
        bottom.addWidget(self.chosen, 1)
        bottom.addWidget(self.remove_button)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(bottom)

    def _add_current(self) -> None:
        material_id = self.combo.currentData()
        if material_id is None:
            return
        self.add_material(int(material_id))

    def _remove_current(self) -> None:
        row = self.chosen.currentRow()
        if row < 0:
            return
        self.chosen.takeItem(row)
        self.changed.emit()

    def add_material(self, material_id: int) -> None:
        if material_id in self.selected_ids():
            return
        index = self.combo.findData(material_id)
        name = self.combo.itemText(index) if index >= 0 else f"Material {material_id}"
        item = QListWidgetItem(name)
        item.setData(Qt.ItemDataRole.UserRole, material_id)
        self.chosen.addItem(item)
        self.changed.emit()

    def clear(self) -> None:
        if not self.chosen.count():
            return
        self.chosen.clear()
        self.changed.emit()

    def selected_ids(self) -> frozenset[int]:
        return frozenset(
            int(self.chosen.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(self.chosen.count())
        )


class ChemistryFilterDialog(ScreenFittingDialog):
    """Filter the library by cone/COE/zone/materials and open a result."""

    open_recipe_requested = Signal(int)  # recipe_id

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        self._report = FilterReport()
        self._rows: list[int] = []  # recipe ids, in table row order

        self.setWindowTitle("Find recipes by chemistry")
        self.resize(820, 620)

        materials = sorted(
            ((material.id, material.name) for material in list_materials(conn)),
            key=lambda pair: pair[1].casefold(),
        )

        self.cone_min_combo = self._cone_combo()
        self.cone_max_combo = self._cone_combo()
        self.cone_min_combo.setAccessibleName("Lowest cone")
        self.cone_max_combo.setAccessibleName("Highest cone")
        self.cone_min_combo.setAccessibleDescription("Inclusive lower cone bound; Any by default.")
        self.cone_max_combo.setAccessibleDescription("Inclusive upper cone bound; Any by default.")
        cone_row = QHBoxLayout()
        cone_row.addWidget(self.cone_min_combo, 1)
        cone_row.addWidget(QLabel("to", self))
        cone_row.addWidget(self.cone_max_combo, 1)

        self.coe_min_spin = self._coe_spin()
        self.coe_max_spin = self._coe_spin()
        self.coe_min_spin.setAccessibleName("Lowest COE")
        self.coe_max_spin.setAccessibleName("Highest COE")
        self.coe_min_spin.setAccessibleDescription("Minimum COE, x10^-7 per degree C. Zero means Any.")
        self.coe_max_spin.setAccessibleDescription("Maximum COE, x10^-7 per degree C. Zero means Any.")
        coe_row = QHBoxLayout()
        coe_row.addWidget(self.coe_min_spin, 1)
        coe_row.addWidget(QLabel("to", self))
        coe_row.addWidget(self.coe_max_spin, 1)

        self.require_picker = _MaterialPicker(materials, "Must contain", self)
        self.exclude_picker = _MaterialPicker(materials, "Must not contain", self)

        form = QFormLayout()
        form.addRow("Cone", cone_row)
        form.addRow("COE (\u00d710\u207b\u2077/\u00b0C)", coe_row)

        pickers = QHBoxLayout()
        pickers.addWidget(self.require_picker, 1)
        pickers.addWidget(self.exclude_picker, 1)

        self.zone_checks = {}
        zone_box = QGroupBox("Durability zone", self)
        zone_layout = QHBoxLayout(zone_box)
        for zone in ("low", "moderate", "high"):
            box = QPushButton(zone.title(), zone_box)
            box.setCheckable(True)
            box.setToolTip(
                "Leave all three unpressed to accept any zone. Press one or "
                "more to require that zone."
            )
            box.toggled.connect(lambda _checked=False: self.apply_filter())
            self.zone_checks[zone] = box
            zone_layout.addWidget(box)

        self.reset_button = QPushButton("&Reset", self)
        self.reset_button.setAccessibleName("Reset every filter condition")
        self.reset_button.clicked.connect(self.reset_conditions)
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("color: #444;")

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["Recipe", "Cone", "COE", "Si:Al", "Zone"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Recipes matching the chemistry filter")
        self.table.setAccessibleDescription(
            "Recipe, target cone, estimated COE, Si:Al ratio and durability zone."
        )
        # The recipe name takes the width and elides; the four short columns
        # fit their text.
        compact_table(self.table, fit_columns=(1, 2, 3, 4), stretch_columns=(0,))
        self.table.doubleClicked.connect(lambda _index: self.open_current())

        self.open_button = QPushButton("&Open recipe", self)
        self.open_button.setAccessibleName("Open the selected recipe")
        self.open_button.setDefault(True)
        self.open_button.clicked.connect(self.open_current)
        self.open_button.setEnabled(False)
        self.table.itemSelectionChanged.connect(
            lambda: self.open_button.setEnabled(self.table.currentRow() >= 0)
        )

        controls = QVBoxLayout()
        controls.addLayout(form)
        controls.addLayout(pickers)
        controls.addWidget(zone_box)
        controls.addWidget(self.reset_button)

        footer = QHBoxLayout()
        footer.addWidget(self.summary_label, 1)
        footer.addWidget(self.open_button)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

        for combo in (self.cone_min_combo, self.cone_max_combo):
            combo.currentIndexChanged.connect(lambda _index=0: self.apply_filter())
        for spin in (self.coe_min_spin, self.coe_max_spin):
            spin.valueChanged.connect(lambda _value=0.0: self.apply_filter())
        self.require_picker.changed.connect(self.apply_filter)
        self.exclude_picker.changed.connect(self.apply_filter)

        self.setTabOrder(self.cone_min_combo, self.cone_max_combo)
        self.setTabOrder(self.cone_max_combo, self.coe_min_spin)
        self.setTabOrder(self.coe_min_spin, self.coe_max_spin)
        self.setTabOrder(self.coe_max_spin, self.table)
        self.setTabOrder(self.table, self.open_button)
        self.setTabOrder(self.open_button, self.reset_button)
        self.cone_min_combo.setFocus()

        self.apply_filter()

    # -- construction helpers ---------------------------------------------

    def _cone_combo(self) -> QComboBox:
        combo = QComboBox(self)
        combo.addItem(ANY_CONE, None)
        for cone in CONE_ORDER:
            combo.addItem(f"Cone {cone}", cone)
        return combo

    def _coe_spin(self) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(self)
        spin.setRange(ANY_COE, 400.0)
        spin.setDecimals(1)
        spin.setSingleStep(1.0)
        spin.setSpecialValueText("Any")
        return spin

    # -- public API (also used by tests and the main window) --------------

    def current_filter(self) -> Optional[RecipeFilter]:
        """The filter the controls describe, or None when they contradict."""
        try:
            return RecipeFilter(
                cone_min=self.cone_min_combo.currentData(),
                cone_max=self.cone_max_combo.currentData(),
                coe_min=self.coe_min_spin.value() or None,
                coe_max=self.coe_max_spin.value() or None,
                exclude_material_ids=self.exclude_picker.selected_ids(),
                require_material_ids=self.require_picker.selected_ids(),
                durability_zones=frozenset(
                    zone for zone, box in self.zone_checks.items() if box.isChecked()
                ),
            )
        except ValueError as exc:
            self.summary_label.setText(str(exc))
            self.table.setRowCount(0)
            self._rows = []
            self._report = FilterReport()
            self.open_button.setEnabled(False)
            return None

    def apply_filter(self) -> FilterReport:
        """Recompute the table for the current controls; returns the report."""
        filter_ = self.current_filter()
        if filter_ is None:
            return FilterReport()
        self._report = filter_recipes(self._conn, filter_)
        self._populate(self._report)
        return self._report

    def report(self) -> FilterReport:
        return self._report

    def result_recipe_ids(self) -> list[int]:
        return list(self._rows)

    def set_cone_range(self, cone_min: Optional[str], cone_max: Optional[str]) -> None:
        def index_for(combo: QComboBox, cone: Optional[str]) -> int:
            if not cone:
                return 0
            found = combo.findData(cone)
            return found if found >= 0 else 0

        self.cone_min_combo.setCurrentIndex(index_for(self.cone_min_combo, cone_min))
        self.cone_max_combo.setCurrentIndex(index_for(self.cone_max_combo, cone_max))
        self.apply_filter()

    def set_coe_range(self, coe_min: Optional[float], coe_max: Optional[float]) -> None:
        self.coe_min_spin.setValue(coe_min if coe_min is not None else ANY_COE)
        self.coe_max_spin.setValue(coe_max if coe_max is not None else ANY_COE)
        self.apply_filter()

    def require_material(self, material_id: int) -> None:
        self.require_picker.add_material(material_id)

    def exclude_material(self, material_id: int) -> None:
        self.exclude_picker.add_material(material_id)

    def reset_conditions(self) -> None:
        for combo in (self.cone_min_combo, self.cone_max_combo):
            combo.setCurrentIndex(0)
        for spin in (self.coe_min_spin, self.coe_max_spin):
            spin.setValue(ANY_COE)
        self.require_picker.clear()
        self.exclude_picker.clear()
        for box in self.zone_checks.values():
            box.setChecked(False)
        self.apply_filter()

    # -- presentation ------------------------------------------------------

    def _populate(self, report: FilterReport) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(report.matches))
        self._rows = []
        for row, result in enumerate(report.matches):
            self._rows.append(result.recipe_id)
            coe = f"{result.coe:.1f}" if result.coe is not None else "\u2014"
            si_al = f"{result.si_al:.2f}" if result.si_al is not None else "\u2014"
            values = [
                result.name,
                result.target_cone or "\u2014",
                coe,
                si_al,
                (result.durability_zone or "\u2014").title(),
            ]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, result.recipe_id)
                self.table.setItem(row, column, item)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
        self.table.blockSignals(False)
        self.table.clearSelection()
        if report.matches:
            self.table.selectRow(0)
        self.open_button.setEnabled(bool(report.matches))
        self.summary_label.setText(report.summary_line())

    def current_recipe_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def open_current(self) -> bool:
        recipe_id = self.current_recipe_id()
        if recipe_id is None:
            return False
        self.open_recipe_requested.emit(recipe_id)
        self.accept()
        return True
