"""
Glaze limits dialog: manage named low/high oxide ranges and check the current
recipe against them.

The dialog is presentation only -- validation, storage and the low/in/high
decision all live in core/chemistry/limits.py. A built-in set is shown but not
editable; Duplicate makes an editable copy so a mistaken edit cannot destroy
the shipped reference ranges.

It can be opened with a recipe id (the menu path) or with an already-computed
UMF (the Chemistry tab, which does not keep a recipe id). Both paths show the
same check table.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.chemistry.limits import (
    LIMIT_OXIDES,
    LimitRange,
    LimitSet,
    add_limit_set,
    delete_limit_set,
    duplicate_limit_set,
    ensure_builtin_limit_sets,
    evaluate_limits,
    get_limit_set,
    list_limit_sets,
    summarize_checks,
    update_limit_set,
)
from core.chemistry.umf import UMFResult, compute_umf
from core.models import get_recipe, list_materials
from ui.error_reporting import report_write_failure
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

STATUS_COLORS = {
    "low": "#b35900",
    "high": "#c62828",
    "in": "#2e7d32",
    "missing": "#666666",
}


class LimitsDialog(ScreenFittingDialog):
    """Manage limit sets and score a recipe (or a supplied UMF) against one."""

    def __init__(
        self,
        conn,
        recipe_id: Optional[int] = None,
        umf: Optional[UMFResult] = None,
        recipe_label: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id = recipe_id
        self._supplied_umf = umf
        self._recipe_label = recipe_label
        self._editing_id: Optional[int] = None
        self._builtin = False
        self._checks = []

        self.setWindowTitle("Glaze limits")
        self.resize(940, 660)

        intro = QLabel(
            "Limit formulas are broad guidelines for stable, functional glazes. "
            "Different published sets disagree, decorative glazes often sit outside "
            "them, and a glaze inside a range is not automatically food safe.",
            self,
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #555;")

        # -- left: saved sets ------------------------------------------------
        self.sets_list = QListWidget(self)
        self.sets_list.setAccessibleName("Saved limit sets")
        self.sets_list.currentItemChanged.connect(lambda *_: self._on_selection_changed())
        self.new_button = QPushButton("&New", self)
        self.duplicate_button = QPushButton("D&uplicate", self)
        self.delete_button = QPushButton("De&lete", self)
        self.new_button.clicked.connect(self.new_set)
        self.duplicate_button.clicked.connect(self.duplicate_current)
        self.delete_button.clicked.connect(lambda: self.delete_current(confirm=True))
        for button in (self.new_button, self.duplicate_button, self.delete_button):
            button.setMinimumWidth(90)

        left_buttons = QHBoxLayout()
        left_buttons.addWidget(self.new_button)
        left_buttons.addWidget(self.duplicate_button)
        left_buttons.addWidget(self.delete_button)

        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Limit sets</b>", self))
        left.addWidget(self.sets_list, 1)
        left.addLayout(left_buttons)

        # -- right: editor ---------------------------------------------------
        self.name_edit = QLineEdit(self)
        self.name_edit.setAccessibleName("Limit set name")
        self.cone_edit = QLineEdit(self)
        self.cone_edit.setAccessibleName("Cone this limit set applies to")
        self.cone_edit.setPlaceholderText("e.g. 5-6")
        self.notes_edit = QPlainTextEdit(self)
        self.notes_edit.setAccessibleName("Limit set notes and source")
        self.notes_edit.setMaximumHeight(64)

        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Cone", self.cone_edit)
        form.addRow("Notes", self.notes_edit)

        self.ranges_table = QTableWidget(0, 3, self)
        self.ranges_table.setHorizontalHeaderLabels(["Oxide", "Min (UMF)", "Max (UMF)"])
        compact_table(self.ranges_table, fit_columns=(1, 2), stretch_columns=(0,))
        self.ranges_table.verticalHeader().setVisible(False)
        self.ranges_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ranges_table.setAccessibleName("Oxide ranges")

        self.oxide_combo = QComboBox(self)
        self.oxide_combo.setAccessibleName("Oxide to add")
        self.oxide_combo.addItems(LIMIT_OXIDES)
        self.add_range_button = QPushButton("Add oxide", self)
        self.add_range_button.clicked.connect(self._add_selected_oxide)
        self.remove_range_button = QPushButton("Remove", self)
        self.remove_range_button.clicked.connect(self.remove_range)

        range_buttons = QHBoxLayout()
        range_buttons.addWidget(self.oxide_combo, 1)
        range_buttons.addWidget(self.add_range_button)
        range_buttons.addWidget(self.remove_range_button)

        self.save_button = QPushButton("&Save set", self)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.save_current)
        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)

        editor = QVBoxLayout()
        editor.addLayout(form)
        editor.addWidget(QLabel("<b>Oxide ranges</b>", self))
        editor.addWidget(self.ranges_table, 1)
        editor.addLayout(range_buttons)
        save_row = QHBoxLayout()
        save_row.addWidget(self.status_label, 1)
        save_row.addWidget(self.save_button)
        editor.addLayout(save_row)

        right = QWidget(self)
        right.setLayout(editor)

        top = QHBoxLayout()
        top.addLayout(left, 0)
        top.addWidget(right, 1)

        # -- bottom: check against the recipe --------------------------------
        check_box = QGroupBox("Check current recipe", self)
        self.check_hint = QLabel(self)
        self.check_hint.setWordWrap(True)
        self.check_hint.setStyleSheet("color: #444;")
        self.check_table = QTableWidget(0, 5, self)
        self.check_table.setHorizontalHeaderLabels(["Oxide", "Value", "Min", "Max", "Status"])
        compact_table(self.check_table, fit_columns=(1, 2, 3, 4), stretch_columns=(0,))
        self.check_table.verticalHeader().setVisible(False)
        self.check_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.check_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.check_table.setAccessibleName("Recipe checked against the selected limits")
        check_layout = QVBoxLayout(check_box)
        check_layout.addWidget(self.check_hint)
        check_layout.addWidget(self.check_table, 1)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(top, 1)
        layout.addWidget(check_box, 1)

        self._refresh_sets()

    # -- database / selection ------------------------------------------------

    def _refresh_sets(self, select_id: Optional[int] = None) -> None:
        ensure_builtin_limit_sets(self._conn)
        sets = list_limit_sets(self._conn)
        previous = select_id if select_id is not None else self.current_set_id()
        self.sets_list.blockSignals(True)
        self.sets_list.clear()
        for limit_set in sets:
            item = QListWidgetItem(limit_set.display_label)
            item.setData(Qt.ItemDataRole.UserRole, limit_set.id)
            self.sets_list.addItem(item)
        target = None
        for row in range(self.sets_list.count()):
            if self.sets_list.item(row).data(Qt.ItemDataRole.UserRole) == previous:
                target = row
                break
        if target is not None:
            self.sets_list.setCurrentRow(target)
        elif self.sets_list.count():
            self.sets_list.setCurrentRow(0)
        self.sets_list.blockSignals(False)
        self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        item = self.sets_list.currentItem()
        if item is None:
            self._clear_editor()
            return
        set_id = item.data(Qt.ItemDataRole.UserRole)
        limit_set = get_limit_set(self._conn, int(set_id)) if set_id is not None else None
        if limit_set is None:
            self._clear_editor()
            return
        self._load_set(limit_set)

    def _load_set(self, limit_set: LimitSet) -> None:
        self._editing_id = limit_set.id
        self._builtin = limit_set.is_builtin
        self.name_edit.setText(limit_set.name)
        self.cone_edit.setText(limit_set.cone)
        self.notes_edit.setPlainText(limit_set.notes)
        self.ranges_table.setRowCount(0)
        for oxide, rng in limit_set.ranges.items():
            self.add_range(oxide, rng.min, rng.max)
        self._set_editor_enabled(not self._builtin)
        self.delete_button.setEnabled(not self._builtin and limit_set.id is not None)
        self.status_label.setText(
            "Built-in set: read-only. Use Duplicate to edit a copy."
            if self._builtin
            else ""
        )
        self._populate_check()

    def _set_editor_enabled(self, enabled: bool) -> None:
        for widget in (
            self.name_edit,
            self.cone_edit,
            self.notes_edit,
            self.ranges_table,
            self.oxide_combo,
            self.add_range_button,
            self.remove_range_button,
            self.save_button,
        ):
            widget.setEnabled(enabled)

    def _clear_editor(self) -> None:
        self._editing_id = None
        self._builtin = False
        self.name_edit.clear()
        self.cone_edit.clear()
        self.notes_edit.clear()
        self.ranges_table.setRowCount(0)
        self._set_editor_enabled(False)
        self.delete_button.setEnabled(False)
        self.status_label.clear()
        self._populate_check()

    # -- public API (also used by tests) ------------------------------------

    def current_set_id(self) -> Optional[int]:
        item = self.sets_list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def select_set(self, set_id: int) -> bool:
        for row in range(self.sets_list.count()):
            if self.sets_list.item(row).data(Qt.ItemDataRole.UserRole) == set_id:
                self.sets_list.setCurrentRow(row)
                return True
        return False

    def current_checks(self):
        return list(self._checks)

    def new_set(self) -> None:
        self.sets_list.blockSignals(True)
        self.sets_list.clearSelection()
        self.sets_list.setCurrentItem(None)
        self.sets_list.blockSignals(False)
        self._editing_id = None
        self._builtin = False
        self.name_edit.setText("New limit set")
        self.cone_edit.clear()
        self.notes_edit.clear()
        self.ranges_table.setRowCount(0)
        self._set_editor_enabled(True)
        self.delete_button.setEnabled(False)
        self.status_label.setText("New set (not saved yet).")
        self.name_edit.setFocus()
        self.name_edit.selectAll()
        self._populate_check()

    def add_range(self, oxide: str, low: float, high: float) -> bool:
        """Add one row; a repeated oxide selects the existing row instead."""
        for row in range(self.ranges_table.rowCount()):
            if self.ranges_table.item(row, 0).text() == oxide:
                self.ranges_table.selectRow(row)
                return False
        row = self.ranges_table.rowCount()
        self.ranges_table.insertRow(row)
        oxide_item = QTableWidgetItem(oxide)
        oxide_item.setFlags(oxide_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.ranges_table.setItem(row, 0, oxide_item)
        for column, value in ((1, low), (2, high)):
            spin = QDoubleSpinBox(self.ranges_table)
            spin.setRange(0.0, 99.0)
            spin.setDecimals(3)
            spin.setSingleStep(0.01)
            spin.setValue(float(value))
            spin.setAccessibleName(f"{oxide} {'minimum' if column == 1 else 'maximum'}")
            self.ranges_table.setCellWidget(row, column, spin)
        return True

    def _add_selected_oxide(self) -> None:
        self.add_range(self.oxide_combo.currentText(), 0.0, 1.0)

    def remove_range(self) -> None:
        row = self.ranges_table.currentRow()
        if row >= 0:
            self.ranges_table.removeRow(row)

    def _read_ranges(self) -> dict[str, LimitRange]:
        ranges: dict[str, LimitRange] = {}
        for row in range(self.ranges_table.rowCount()):
            oxide = self.ranges_table.item(row, 0).text()
            low_widget = self.ranges_table.cellWidget(row, 1)
            high_widget = self.ranges_table.cellWidget(row, 2)
            ranges[oxide] = LimitRange(low_widget.value(), high_widget.value())
        return ranges

    def save_current(self) -> bool:
        ranges = self._read_ranges()
        try:
            if self._editing_id is None:
                new_id = add_limit_set(
                    self._conn,
                    self.name_edit.text(),
                    ranges,
                    cone=self.cone_edit.text(),
                    notes=self.notes_edit.toPlainText(),
                )
            else:
                update_limit_set(
                    self._conn,
                    self._editing_id,
                    self.name_edit.text(),
                    ranges,
                    cone=self.cone_edit.text(),
                    notes=self.notes_edit.toPlainText(),
                )
                new_id = self._editing_id
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return False
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the limit set", exc)
            return False
        self._refresh_sets(select_id=new_id)
        self.status_label.setText("Saved.")
        return True

    def duplicate_current(self) -> Optional[int]:
        set_id = self.current_set_id()
        if set_id is None:
            return None
        try:
            new_id = duplicate_limit_set(self._conn, set_id)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return None
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't duplicate the limit set", exc)
            return None
        self._refresh_sets(select_id=new_id)
        self.status_label.setText("Duplicated. Edit and save the copy.")
        return new_id

    def delete_current(self, confirm: bool = True) -> bool:
        set_id = self.current_set_id()
        if set_id is None:
            return False
        if confirm:
            answer = QMessageBox.question(
                self,
                "Delete limit set",
                "Delete this limit set? Recipes are not changed.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            delete_limit_set(self._conn, set_id)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return False
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't delete the limit set", exc)
            return False
        self._refresh_sets()
        return True

    # -- the check table -----------------------------------------------------

    def _umf_for_check(self) -> Optional[UMFResult]:
        if self._supplied_umf is not None:
            return self._supplied_umf
        if self._recipe_id is None:
            return None
        recipe = get_recipe(self._conn, self._recipe_id)
        if recipe is None or not recipe.items:
            return None
        materials = {material.id: material for material in list_materials(self._conn)}
        items = []
        for item in recipe.items:
            material = materials.get(item.material_id)
            if material is not None:
                items.append((material, item.amount))
        if not items:
            return None
        return compute_umf(items)

    def _recipe_name(self) -> str:
        if self._recipe_label:
            return self._recipe_label
        if self._recipe_id is not None:
            recipe = get_recipe(self._conn, self._recipe_id)
            if recipe is not None:
                return recipe.name
        return "current recipe"

    def _populate_check(self) -> None:
        self.check_table.setRowCount(0)
        self._checks = []
        self.check_hint.setStyleSheet("color: #444;")
        umf = self._umf_for_check()
        if umf is None:
            self.check_hint.setText("No recipe loaded, so there is nothing to check.")
            return
        set_id = self.current_set_id()
        limit_set = get_limit_set(self._conn, set_id) if set_id is not None else None
        if limit_set is None:
            self.check_hint.setText("Select a limit set to check the current recipe.")
            return
        checks = evaluate_limits(limit_set.ranges, umf)
        self._checks = checks
        self.check_table.setRowCount(len(checks))
        for row, check in enumerate(checks):
            value = f"{check.value:.3f}" if check.value is not None else "\u2014"
            values = [
                check.oxide,
                value,
                f"{check.low:g}",
                f"{check.high:g}",
                check.label,
            ]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 4:
                    item.setForeground(QBrush(QColor(STATUS_COLORS.get(check.status, "#000000"))))
                self.check_table.setItem(row, column, item)
        self.check_table.resizeRowsToContents()
        tooltip_cells(self.check_table)
        summary = summarize_checks(checks)
        self.check_hint.setText(f"{self._recipe_name()}: {summary}")
        if any(check.status in ("low", "high") for check in checks):
            self.check_hint.setStyleSheet("color: #b35900; font-weight: bold;")
        elif checks and all(check.status == "in" for check in checks):
            self.check_hint.setStyleSheet("color: #2e7d32; font-weight: bold;")
        else:
            self.check_hint.setStyleSheet("color: #444;")
