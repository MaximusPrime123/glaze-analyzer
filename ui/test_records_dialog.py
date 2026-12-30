"""
Physical test records for one recipe: add, edit and delete the checks that
are not visible on a fired tile (acid leaching, thermal shock, dishwasher,
cutlery marking, freeze/thaw, a measured COE).

The table is an index; the form holds the detail. Nothing is calculated here:
the result is what the user recorded, and the date and method are free text so
a test can be read back in the way the studio actually ran it.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.fit_record import estimated_coe_for_recipe
from core.models import get_recipe, list_firing_tests
from core.recipe_files import data_dir
from core.test_report import physical_test_report_html
from core.test_records import (
    COE_UNIT,
    COE_UNITS_TEXT,
    TEST_TYPES,
    TestRecord,
    add_record,
    coe_conversion_basis,
    coe_unit_factor,
    delete_record,
    format_record,
    get_record,
    list_records,
    measured_coe_conversion_note,
    summarize_records,
    test_type_description,
    test_type_label,
    update_record,
    validate_record,
)
from ui.error_reporting import report_write_failure
from ui.pdf_export import write_pdf
from ui.pdf_preview import show_preview
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

RESULT_CHOICES = (
    ("Pass", "pass"),
    ("Fail", "fail"),
    ("Inconclusive", "inconclusive"),
    ("Measured", "measured"),
)

def _firing_label(test) -> str:
    pieces = [test.date_fired or "undated"]
    if test.cone_fired:
        pieces.append(f"cone {test.cone_fired}")
    if test.surface_result:
        pieces.append(test.surface_result)
    return " · ".join(pieces)


class TestRecordFormDialog(ScreenFittingDialog):
    """Add or edit one physical test record."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        recipe_id: int,
        existing: Optional[TestRecord] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id = recipe_id
        self._existing = existing
        self.saved_record: Optional[TestRecord] = None

        self.setWindowTitle("Edit Test Record" if existing else "Add Test Record")
        self.resize(480, 500)

        self.type_combo = QComboBox(self)
        for entry in TEST_TYPES:
            self.type_combo.addItem(entry["label"], entry["key"])
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)

        self.description_label = QLabel(self)
        self.description_label.setWordWrap(True)
        self.description_label.setStyleSheet("color: #666; font-size: 11px;")

        self.date_edit = QLineEdit(self)
        self.date_edit.setPlaceholderText("YYYY-MM-DD")
        self.date_edit.setText(existing.date_tested if existing else date.today().isoformat())

        self.result_combo = QComboBox(self)
        for label, value in RESULT_CHOICES:
            self.result_combo.addItem(label, value)

        self.value_edit = QLineEdit(self)
        self.value_edit.setPlaceholderText("optional number")
        self.value_edit.setValidator(QDoubleValidator(-1e9, 1e9, 3, self))

        self.unit_edit = QLineEdit(self)
        self.unit_edit.setPlaceholderText(f"e.g. cycles, % loss, {COE_UNIT}")
        self.unit_edit.setToolTip(
            f"For a measured COE, use {COE_UNITS_TEXT}; "
            "ppm/°C and ×10⁻⁶ in/in/°F are converted automatically."
        )

        self.conversion_label = QLabel(self)
        self.conversion_label.setWordWrap(True)
        self.conversion_label.setStyleSheet("color: #555; font-size: 11px;")
        self.conversion_label.setVisible(False)
        self.value_edit.textChanged.connect(self._update_conversion_note)
        self.unit_edit.textChanged.connect(self._update_conversion_note)

        self.method_edit = QLineEdit(self)
        self.method_edit.setPlaceholderText("how the test was run")

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setPlaceholderText("What you saw, and anything worth repeating next time.")
        self.notes_edit.setMaximumHeight(90)

        self.firing_combo = QComboBox(self)
        self.firing_combo.addItem("— not linked to a firing —", None)
        for firing in list_firing_tests(conn, recipe_id):
            self.firing_combo.addItem(_firing_label(firing), firing.id)

        if existing is not None:
            index = self.type_combo.findData(existing.test_type)
            if index >= 0:
                self.type_combo.setCurrentIndex(index)
            result_index = self.result_combo.findData(existing.result)
            if result_index >= 0:
                self.result_combo.setCurrentIndex(result_index)
            if existing.value is not None:
                self.value_edit.setText(f"{existing.value:g}")
            self.unit_edit.setText(existing.unit)
            self.method_edit.setText(existing.method)
            self.notes_edit.setPlainText(existing.notes)
            if existing.firing_test_id is not None:
                firing_index = self.firing_combo.findData(existing.firing_test_id)
                if firing_index >= 0:
                    self.firing_combo.setCurrentIndex(firing_index)
        self._on_type_changed()

        form = QFormLayout()
        form.addRow("Test", self.type_combo)
        form.addRow("", self.description_label)
        form.addRow("Date", self.date_edit)
        form.addRow("Result", self.result_combo)
        form.addRow("Measured value", self.value_edit)
        form.addRow("Unit", self.unit_edit)
        form.addRow("", self.conversion_label)
        form.addRow("Method", self.method_edit)
        form.addRow("Linked firing", self.firing_combo)
        form.addRow("Notes", self.notes_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _on_type_changed(self) -> None:
        key = self.type_combo.currentData()
        self.description_label.setText(test_type_description(key))
        if key == "measured_coe":
            index = self.result_combo.findData("measured")
            if index >= 0:
                self.result_combo.setCurrentIndex(index)
            if not self.unit_edit.text().strip():
                self.unit_edit.setText(COE_UNIT)
        self._update_conversion_note()

    def _update_conversion_note(self) -> None:
        """Show the converted value when a measured COE uses ppm/°C or in/in/°F."""
        value = self._value()
        unit = self.unit_edit.text().strip()
        factor = coe_unit_factor(unit)
        if (
            self.type_combo.currentData() == "measured_coe"
            and value is not None
            and math.isfinite(value)
            and value > 0
            and factor is not None
            and factor != 1.0
        ):
            converted = value * factor
            self.conversion_label.setText(
                f"Will save {value:g} {unit} and use "
                f"the converted value {converted:g} {COE_UNIT} in fit checks "
                f"({coe_conversion_basis(unit)})."
            )
            self.conversion_label.setVisible(True)
        else:
            self.conversion_label.setText("")
            self.conversion_label.setVisible(False)

    def _value(self) -> Optional[float]:
        text = self.value_edit.text().strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def build_record(self) -> TestRecord:
        return TestRecord(
            id=self._existing.id if self._existing else None,
            recipe_id=self._recipe_id,
            test_type=self.type_combo.currentData() or "",
            date_tested=self.date_edit.text().strip(),
            result=self.result_combo.currentData() or "",
            value=self._value(),
            unit=self.unit_edit.text().strip(),
            method=self.method_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
            firing_test_id=self.firing_combo.currentData(),
        )

    def _on_accept(self) -> None:
        record = self.build_record()
        if self.value_edit.text().strip() and record.value is None:
            QMessageBox.warning(
                self,
                "Check the measured value",
                "The measured value must be a number, or left blank.",
            )
            return
        problems = validate_record(self._conn, record)
        if problems:
            QMessageBox.warning(self, "Check the test record", "\n".join(problems))
            return
        try:
            if self._existing is not None:
                update_record(self._conn, record)
                self.saved_record = get_record(self._conn, record.id)
            else:
                record.id = add_record(self._conn, record)
                self.saved_record = get_record(self._conn, record.id)
        except Exception as exc:  # noqa: BLE001 - the message is the useful part
            QMessageBox.warning(self, "Could not save the test record", str(exc))
            return
        self.accept()


class TestRecordsDialog(ScreenFittingDialog):
    """Every physical test recorded for one saved recipe."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        recipe_id: Optional[int],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id = recipe_id
        self._recipe = get_recipe(conn, recipe_id) if recipe_id is not None else None

        self.setWindowTitle("Physical Tests")
        self.resize(900, 520)

        title = QLabel(self)
        title.setStyleSheet("font-size: 14px; font-weight: bold;")
        if self._recipe is not None:
            title.setText(f"Physical tests — {self._recipe.name}")
        else:
            title.setText("Physical tests")

        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #666; font-size: 11px;")
        self.hint.setText(
            "These are your recorded results (acid leaching, thermal shock, dishwasher, "
            "cutlery, freeze/thaw, a measured COE). The app does not calculate them."
        )

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)

        self.table = QTableWidget(self)
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels(
            ["Date", "Test", "Result", "Value", "Method", "Firing", "Notes"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Physical test records")
        self.table.setAccessibleDescription(
            "Date, test type, result, measured value, method, linked firing and notes."
        )
        self.table.itemDoubleClicked.connect(lambda _item: self._edit_selected())

        self.empty_label = QLabel(self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("color: #777;")

        self.add_button = QPushButton("Add test…", self)
        self.edit_button = QPushButton("Edit…", self)
        self.delete_button = QPushButton("Delete", self)
        self.report_button = QPushButton("Save report…", self)
        self.report_button.setToolTip(
            "Write a printable PDF or HTML page with every physical test for this recipe."
        )
        close_button = QPushButton("Close", self)
        self.add_button.clicked.connect(self._add)
        self.edit_button.clicked.connect(self._edit_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        self.report_button.clicked.connect(self._save_report)
        close_button.clicked.connect(self.accept)
        self.table.itemSelectionChanged.connect(self._update_buttons)

        self.report_status = QLabel(self)
        self.report_status.setWordWrap(True)
        self.report_status.setStyleSheet("color: #555; font-size: 11px;")

        button_row = QHBoxLayout()
        button_row.addWidget(self.add_button)
        button_row.addWidget(self.edit_button)
        button_row.addWidget(self.delete_button)
        button_row.addStretch(1)
        button_row.addWidget(self.report_button)
        button_row.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(self.hint)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.report_status)
        layout.addLayout(button_row)

        if self._recipe_id is None:
            self.add_button.setEnabled(False)
            self.report_button.setEnabled(False)
            self.empty_label.setText("Save the recipe before you add physical tests.")
            self.empty_label.setVisible(True)
        self.refresh()

    # -- table ------------------------------------------------------------
    def refresh(self) -> None:
        self.table.setRowCount(0)
        if self._recipe_id is None:
            self.summary_label.setText("No recipe is open.")
            self.empty_label.setVisible(True)
            self._update_buttons()
            return

        records = list_records(self._conn, self._recipe_id)
        summary = summarize_records(records)
        summary_text = summary.text()
        if summary.latest_coe is not None:
            estimate = estimated_coe_for_recipe(self._conn, self._recipe_id)
            if estimate is not None:
                summary_text += f" · current estimate {estimate:g}"
        self.summary_label.setText(summary_text)

        firings = {test.id: _firing_label(test) for test in list_firing_tests(self._conn, self._recipe_id)}
        for row, record in enumerate(records):
            self.table.insertRow(row)
            values = [
                record.date_tested or "—",
                test_type_label(record.test_type),
                record.result.capitalize() if record.result else "—",
                (
                    f"{record.value:g} {record.unit}".strip()
                    if record.value is not None
                    else "—"
                ),
                record.method or "—",
                firings.get(record.firing_test_id, "—") if record.firing_test_id else "—",
                record.notes or "—",
            ]
            conversion_note = measured_coe_conversion_note(record)
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, record.id)
                    cell.setToolTip(format_record(record))
                elif column == 3 and conversion_note:
                    cell.setToolTip(f"{text} — {conversion_note}")
                self.table.setItem(row, column, cell)

        compact_table(
            self.table,
            fit_columns=(0, 1, 2, 3, 5),
            stretch_columns=(4, 6),
        )
        tooltip_cells(self.table)
        self.empty_label.setText("No physical tests recorded yet.")
        self.empty_label.setVisible(not records)
        self._update_buttons()

    def selected_record_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return int(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _update_buttons(self) -> None:
        has_selection = self.selected_record_id() is not None
        self.edit_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)
        self.table.setVisible(self.table.rowCount() > 0)

    # -- actions ----------------------------------------------------------
    def _add(self) -> None:
        if self._recipe_id is None:
            return
        form = TestRecordFormDialog(self._conn, self._recipe_id, parent=self)
        if form.exec() == QDialog.DialogCode.Accepted and form.saved_record is not None:
            self.refresh()
            self.select_record(form.saved_record.id)

    def _edit_selected(self) -> None:
        record_id = self.selected_record_id()
        if record_id is None:
            return
        record = get_record(self._conn, record_id)
        if record is None:
            self.refresh()
            return
        form = TestRecordFormDialog(self._conn, self._recipe_id, record, parent=self)
        if form.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            self.select_record(record_id)

    def select_record(self, record_id: Optional[int]) -> None:
        """Highlight a record, for Ctrl+K and other callers that know its id."""
        if record_id is None:
            return
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == record_id:
                self.table.selectRow(row)
                return

    def _delete_selected(self) -> None:
        record_id = self.selected_record_id()
        if record_id is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete this test record?",
            "The record will be removed. This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_record(self._conn, record_id)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't delete the test record", exc)
            return
        self.refresh()

    def _save_report(self) -> None:
        """Write the printable test report as a PDF or a self-contained HTML page."""
        if self._recipe_id is None or self._recipe is None:
            return
        records = list_records(self._conn, self._recipe_id)
        firings = {
            test.id: _firing_label(test)
            for test in list_firing_tests(self._conn, self._recipe_id)
        }
        page = physical_test_report_html(
            self._recipe,
            records,
            firing_labels=firings,
        )

        safe_name = "".join(
            ch if ch.isalnum() or ch in " -_" else "_" for ch in self._recipe.name
        ).strip() or "recipe"
        suggested = (
            data_dir(self._conn)
            / f"{safe_name} physical tests {date.today().isoformat()}.pdf"
        )
        chosen, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Print physical test report",
            str(suggested),
            "PDF (*.pdf);;Printable page (*.html)",
        )
        if not chosen:
            return

        lower = str(chosen).lower()
        filter_text = (selected_filter or "").lower()
        wants_pdf = lower.endswith(".pdf") or "pdf" in filter_text
        try:
            if wants_pdf:
                write_pdf(
                    page,
                    chosen,
                    landscape=True,
                    footer=self._recipe.name,
                    title=f"{self._recipe.name} physical tests",
                )
                show_preview(self, chosen, "Test report preview")
            else:
                Path(chosen).write_text(page, encoding="utf-8")
        except (OSError, RuntimeError) as exc:
            report_write_failure(self, "Couldn't write the test report", exc)
            return

        self.report_status.setText(f"Report written to {Path(chosen).name}")
