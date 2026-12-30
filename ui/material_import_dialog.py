"""
Bulk material import dialog: pick a .csv/.xlsx/.xls, confirm the column mapping,
preview what will change, then write it.

The mapping UI exists because no two supplier sheets agree on headers. Guessing
gets a normal sheet right (see core.material_import.guess_mapping), but guessing
wrong about which column is SiO2 would corrupt the analysis silently -- so every
column is shown with its header text from the file and can be corrected before
anything is imported. A workbook with more than one worksheet shows a
Worksheet picker. A sheet whose headers name no Name column gets the first
mostly-text column guessed as Name.

Nothing is written until Import is pressed, and the summary afterwards names
how many materials were created, updated and skipped, plus every row that could
not be read (with its spreadsheet row number). The dialog stays open on that
summary rather than closing immediately, so the numbers can actually be read.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.material_import import (
    FIELD_LABELS,
    IGNORE,
    ImportPlan,
    OXIDE_SYMBOLS,
    Table,
    apply_plan,
    build_materials,
    describe_changes,
    fill_missing_stock,
    group_issues_by_row,
    guess_mapping,
    merged_material,
    merged_updates,
    plan_import,
    stock_fill_count,
    read_table,
    written_materials,
)
from core.materials_audit import analysis_total, off_total_value
from core.models import Material
from ui.add_material_dialog import AddMaterialDialog
from ui.bulk_operation import BulkOperationError, run_bulk_operation
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache
from ui.screen_fit import ScreenFittingDialog

MODE_ADD = "add"
MODE_UPDATE = "update"

PREVIEW_ROWS = 6
PREVIEW_NAMES_MAX_HEIGHT = 150
SUMMARY_MAX_HEIGHT = 180
UPDATE_CHANGE_MAX_LINES = 20
UPDATE_WARNING_MAX_LINES = 12


def _oxide_value_parts(material: Material) -> list[str]:
    symbols = [s for s in OXIDE_SYMBOLS if s in material.oxide_analysis]
    symbols += sorted(set(material.oxide_analysis) - set(OXIDE_SYMBOLS))
    return [f"{symbol} {material.oxide_analysis[symbol]:g}%" for symbol in symbols]


def _parsed_values_text(material: Material) -> str:
    """Oxide values in standard order, then LOI, for the preview line."""
    values = _oxide_value_parts(material)
    if material.loi is not None:
        values.append(f"LOI {material.loi:g}%")
    return ", ".join(values) if values else "no oxides"


def _parsed_line(material: Material, name: str) -> str:
    return (
        f"Parsed: {name} -- {_parsed_values_text(material)} "
        f"({len(material.oxide_analysis)} oxide(s), "
        f"total {analysis_total(material):g}%)"
    )


def analysis_summary_lines(plan: ImportPlan) -> list[str]:
    """Parsed values, count and total per written row, plus kept old values."""
    lines = [_parsed_line(material, material.name) for material in plan.to_create]
    for existing, incoming in plan.to_update:
        lines.append(_parsed_line(incoming, existing.name))
        kept: list[str] = []
        if not incoming.oxide_analysis and existing.oxide_analysis:
            kept.extend(_oxide_value_parts(existing))
        if incoming.loi is None and existing.loi is not None:
            kept.append(f"LOI {existing.loi:g}%")
        if kept:
            lines.append(
                f"Kept from existing: {existing.name} -- {', '.join(kept)}"
            )
    return lines


def leave_out_warned_rows(plan: ImportPlan) -> tuple[ImportPlan, list[Material]]:
    """Split a plan into rows to import and rows left out for analysis warnings."""
    kept = ImportPlan(skipped=list(plan.skipped), issues=list(plan.issues))
    left_out: list[Material] = []
    for material in plan.to_create:
        if analysis_warning_line(material):
            left_out.append(material)
        else:
            kept.to_create.append(material)
    for existing, incoming in plan.to_update:
        merged = merged_material(existing, incoming)
        if analysis_warning_line(merged):
            left_out.append(merged)
        else:
            kept.to_update.append((existing, incoming))
    return kept, left_out


def update_change_lines(plan: ImportPlan) -> list[str]:
    """Old and new values for changed updates, capped at a fixed line count."""
    blocks: list[tuple[str, list[str]]] = []
    for existing, incoming in plan.to_update:
        changes = describe_changes(existing, incoming)
        if changes:
            blocks.append((existing.name, changes))
    if not blocks:
        return []

    def block_lines(name: str, changes: list[str]) -> list[str]:
        return [f"{name}:"] + [f"  {change}" for change in changes]

    first_name, first_changes = blocks[0]
    first_block = block_lines(first_name, first_changes)
    if len(first_block) > UPDATE_CHANGE_MAX_LINES:
        room = UPDATE_CHANGE_MAX_LINES - 2
        lines = first_block[: 1 + room]
        lines.append(f"  … and {len(first_changes) - room} more value(s).")
        if len(blocks) > 1:
            lines.append(f"… and {len(blocks) - 1} more updated material(s).")
        return lines
    lines: list[str] = []
    for index, (name, changes) in enumerate(blocks):
        block = block_lines(name, changes)
        if len(lines) + len(block) > UPDATE_CHANGE_MAX_LINES:
            lines.append(f"… and {len(blocks) - index} more updated material(s).")
            break
        lines.extend(block)
    return lines


def analysis_warning_line(material: Material) -> Optional[str]:
    """The warning line for one material, or None when its analysis is fine."""
    if not material.oxide_analysis:
        return f"No oxide analysis: {material.name}"
    total = off_total_value(material)
    if total is not None:
        return (
            f"Check oxide total: {material.name} "
            f"({total:g}%; should be about 100%)"
        )
    return None


def analysis_warning_materials(materials: list[Material]) -> list[Material]:
    return [material for material in materials if analysis_warning_line(material)]


def analysis_warning_lines(materials: list[Material]) -> list[str]:
    """One warning line per material with no analysis or an off-total one."""
    return [
        line
        for material in materials
        if (line := analysis_warning_line(material)) is not None
    ]


class MaterialImportDialog(ScreenFittingDialog):
    """Import materials from a spreadsheet. `result_summary` holds the outcome."""

    def __init__(
        self,
        cache: MaterialsCache,
        parent: Optional[QWidget] = None,
        fill_stock: bool = False,
        undo_label: str = "Import materials",
    ):
        super().__init__(parent)
        self._cache = cache
        self._fill_stock = fill_stock
        self._undo_label = undo_label
        self._table: Optional[Table] = None
        self._path: Optional[Path] = None
        self._mapping_combos: dict[int, QComboBox] = {}
        self.result_summary = ""
        # True once any Import press has written; keeps a completed summary
        # visible when another file is loaded in the same dialog.
        self.imported_any = False

        self.setWindowTitle("Import materials from a spreadsheet")
        self.resize(860, 640)

        intro = QLabel(
            "Read materials from a .csv, .xlsx or .xls file. Check the column mapping "
            "below before importing -- a misread oxide column changes every "
            "calculation that uses the material.",
            self,
        )
        intro.setWordWrap(True)

        self.path_edit = QLineEdit(self)
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("No file chosen")
        browse_btn = QPushButton("Choose file…", self)
        browse_btn.clicked.connect(self._on_browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        # A workbook can hold several worksheets; the chosen one is re-read
        # when the picker changes.
        self._sheet_row = QWidget(self)
        sheet_row = QHBoxLayout(self._sheet_row)
        sheet_row.setContentsMargins(0, 0, 0, 0)
        self.sheet_combo = QComboBox(self._sheet_row)
        self.sheet_combo.setAccessibleName("Worksheet")
        sheet_row.addWidget(QLabel("Worksheet:", self._sheet_row))
        sheet_row.addWidget(self.sheet_combo)
        sheet_row.addStretch(1)
        self._sheet_row.setVisible(False)
        self.sheet_combo.currentIndexChanged.connect(self._on_sheet_changed)

        self.preview_table = QTableWidget(0, 0, self)
        self.preview_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.preview_table.setMaximumHeight(150)

        self.mapping_container = QWidget(self)
        self.mapping_layout = QGridLayout(self.mapping_container)
        self.mapping_layout.setContentsMargins(0, 0, 0, 0)
        self.mapping_layout.setHorizontalSpacing(8)
        mapping_scroll = QScrollArea(self)
        mapping_scroll.setWidgetResizable(True)
        mapping_scroll.setWidget(self.mapping_container)
        mapping_scroll.setMinimumHeight(160)

        self.plan_label = QLabel(self)
        self.plan_label.setWordWrap(True)
        self.plan_label.setStyleSheet("color: #333;")
        self.plan_label.setVisible(False)

        self.plan_names_label = QLabel(self)
        self.plan_names_label.setWordWrap(True)
        self.plan_names_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.plan_names_label.setStyleSheet("color: #555;")
        self.plan_names_scroll = QScrollArea(self)
        self.plan_names_scroll.setAccessibleName("Materials affected by this import")
        self.plan_names_scroll.setWidgetResizable(True)
        self.plan_names_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.plan_names_scroll.setMaximumHeight(PREVIEW_NAMES_MAX_HEIGHT)
        self.plan_names_scroll.setWidget(self.plan_names_label)
        self.plan_names_scroll.setVisible(False)

        self.leave_out_warnings_check = QCheckBox(
            "Leave out rows with analysis warnings", self
        )
        self.leave_out_warnings_check.setChecked(False)
        self.leave_out_warnings_check.setVisible(not fill_stock)
        self.leave_out_warnings_check.toggled.connect(self._update_plan_preview)

        self.mode_combo = QComboBox(self)
        self.mode_combo.addItem("Add new materials (skip names that already exist)", MODE_ADD)
        self.mode_combo.addItem("Update existing materials by name", MODE_UPDATE)
        self.mode_combo.currentIndexChanged.connect(self._update_plan_preview)

        self.summary_content = QWidget(self)
        summary_layout = QVBoxLayout(self.summary_content)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(4)
        self.summary_label = QLabel(self.summary_content)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.summary_label.setStyleSheet("color: #333;")
        self.summary_label.setVisible(False)
        summary_layout.addWidget(self.summary_label)
        self.summary_fix_label = QLabel(
            "Click a warned material to edit it:", self.summary_content
        )
        self.summary_fix_label.setStyleSheet("color: #555;")
        self.summary_fix_label.setVisible(False)
        summary_layout.addWidget(self.summary_fix_label)
        self.summary_fix_layout = QVBoxLayout()
        self.summary_fix_layout.setContentsMargins(0, 0, 0, 0)
        self.summary_fix_layout.setSpacing(2)
        summary_layout.addLayout(self.summary_fix_layout)
        self.summary_warning_buttons: list[QPushButton] = []
        self._summary_prefix_lines: list[str] = []
        self._summary_suffix_text = ""
        self._summary_warning_ids: list[int] = []
        self.summary_scroll = QScrollArea(self)
        self.summary_scroll.setAccessibleName("Import result summary")
        self.summary_scroll.setWidgetResizable(True)
        self.summary_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.summary_scroll.setMaximumHeight(SUMMARY_MAX_HEIGHT)
        self.summary_scroll.setWidget(self.summary_content)
        self.summary_scroll.setVisible(False)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.import_btn = self.buttons.addButton("Import", QDialogButtonBox.ButtonRole.AcceptRole)
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self._on_import)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(path_row)
        layout.addWidget(self._sheet_row)
        layout.addWidget(QLabel("First rows of the file", self))
        layout.addWidget(self.preview_table)
        layout.addWidget(QLabel("Column mapping", self))
        layout.addWidget(mapping_scroll, 1)
        layout.addWidget(self.plan_label)
        layout.addWidget(self.plan_names_scroll)
        layout.addWidget(self.leave_out_warnings_check)
        layout.addWidget(QLabel("When a name already exists in the library:", self))
        layout.addWidget(self.mode_combo)
        layout.addWidget(self.summary_scroll)
        layout.addWidget(self.buttons)

    # -- loading -----------------------------------------------------------

    def _on_browse(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            "Choose a materials file",
            str(Path.home()),
            "Spreadsheets and CSV (*.csv *.xlsx *.xls *.txt);;All files (*)",
        )
        if chosen:
            self.load_file(Path(chosen))

    def load_file(self, path: Path) -> None:
        """Read `path` and rebuild the preview and mapping widgets."""
        try:
            table = read_table(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Couldn't read that file", str(exc))
            return
        self._path = Path(path)
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        for name in table.available_sheets:
            self.sheet_combo.addItem(name)
        current_sheet = self.sheet_combo.findText(table.sheet_name)
        if current_sheet >= 0:
            self.sheet_combo.setCurrentIndex(current_sheet)
        self.sheet_combo.blockSignals(False)
        self._sheet_row.setVisible(len(table.available_sheets) > 1)
        self._show_table(table)

    def _on_sheet_changed(self) -> None:
        """Re-read the workbook when another worksheet is picked."""
        if self._path is None or self.sheet_combo.count() == 0:
            return
        chosen_sheet = self.sheet_combo.currentText()
        if self._table is not None and chosen_sheet == self._table.sheet_name:
            return
        try:
            table = read_table(self._path, sheet=chosen_sheet)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Can't read that worksheet", str(exc))
            if self._table is not None:
                current = self.sheet_combo.findText(self._table.sheet_name)
                if current >= 0:
                    self.sheet_combo.blockSignals(True)
                    self.sheet_combo.setCurrentIndex(current)
                    self.sheet_combo.blockSignals(False)
            return
        self._show_table(table)

    def _show_table(self, table: Table) -> None:
        self._table = table
        if self._path is not None:
            self.path_edit.setText(str(self._path))
        self._fill_preview(table)
        self._rebuild_mapping(
            table,
            guess_mapping(table.headers, table.rows, guess_stock=self._fill_stock),
        )
        self.mode_combo.setEnabled(True)
        self.import_btn.setEnabled(True)
        self.leave_out_warnings_check.setEnabled(True)
        self.summary_label.setVisible(False)
        self.summary_scroll.setVisible(False)
        self._clear_summary_warning_buttons()
        if not self.imported_any:
            self.result_summary = ""
        self._update_plan_preview()

    def _fill_preview(self, table: Table) -> None:
        self.preview_table.clear()
        self.preview_table.setColumnCount(len(table.headers))
        self.preview_table.setHorizontalHeaderLabels(
            [header or f"Column {index + 1}" for index, header in enumerate(table.headers)]
        )
        shown = table.rows[:PREVIEW_ROWS]
        self.preview_table.setRowCount(len(shown))
        for row_index, row in enumerate(shown):
            for column_index, value in enumerate(row):
                self.preview_table.setItem(row_index, column_index, QTableWidgetItem(value))
        # Every column fits its content, so the preview never elides or
        # wraps; a tooltip sweep would add nothing here.
        self.preview_table.resizeColumnsToContents()

    def _choices(self) -> list[tuple[str, str]]:
        choices = [(IGNORE, "(ignore this column)")]
        choices += [
            (key, label)
            for key, label in FIELD_LABELS.items()
            if key != "stock" or self._fill_stock
        ]
        choices += [(symbol, symbol) for symbol in OXIDE_SYMBOLS]
        return choices

    def _rebuild_mapping(self, table: Table, mapping: dict[int, str]) -> None:
        while self.mapping_layout.count():
            item = self.mapping_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._mapping_combos = {}
        choices = self._choices()
        for index, header in enumerate(table.headers):
            header_label = QLabel(header or f"Column {index + 1}", self.mapping_container)
            header_label.setStyleSheet("color: #555;")
            combo = QComboBox(self.mapping_container)
            for value, label in choices:
                combo.addItem(label, value)
            wanted = mapping.get(index, IGNORE)
            position = combo.findData(wanted)
            combo.setCurrentIndex(position if position >= 0 else 0)
            self.mapping_layout.addWidget(header_label, index, 0)
            self.mapping_layout.addWidget(combo, index, 1)
            self._mapping_combos[index] = combo
            combo.currentIndexChanged.connect(self._update_plan_preview)
        self.mapping_layout.setRowStretch(len(table.headers), 1)

    # -- importing ---------------------------------------------------------

    def current_mapping(self) -> dict[int, str]:
        return {index: combo.currentData() for index, combo in self._mapping_combos.items()}

    def _plan_for(self, materials: list[Material]) -> tuple[ImportPlan, list[Material]]:
        plan = plan_import(
            materials, self._cache.materials, mode=self.mode_combo.currentData()
        )
        if self.leave_out_warnings_check.isChecked() and not self._fill_stock:
            return leave_out_warned_rows(plan)
        return plan, []

    def _update_plan_preview(self) -> None:
        """Show what Import would create, update and skip, and the names."""
        if self._table is None:
            self.plan_label.setVisible(False)
            self.plan_names_scroll.setVisible(False)
            return
        mapping = self.current_mapping()
        materials, issues = build_materials(
            self._table, mapping, self._table.source_name
        )
        name_lines: list[str] = []
        issue_rows = group_issues_by_row(issues)
        for row_number, issue_name, problems in issue_rows:
            name_lines.append(
                f"Row {row_number} cannot be read: "
                f"{issue_name or '(no name)'} -- {'; '.join(problems)}"
            )
        if not materials:
            text = "Preview: nothing can be read with this mapping."
        else:
            plan, left_out = self._plan_for(materials)
            text = (
                f"Preview: {len(plan.to_create)} to create, "
                f"{len(plan.to_update)} to update, {len(plan.skipped)} to skip."
            )
            if issue_rows:
                text += f" {len(issue_rows)} row(s) cannot be read and will be left out."
            if left_out:
                text += f" {len(left_out)} row(s) with analysis warnings will be left out."
            if "stock" in mapping.values():
                pending = stock_fill_count(self._cache.conn, materials)
                text += f" Stock fills {pending} row(s) where no stock is tracked."
            if plan.skipped:
                text += " Skipped rows are not checked for analysis warnings."
            name_lines.extend(analysis_summary_lines(plan))
            written = written_materials(plan)
            name_lines.extend(analysis_warning_lines(written))
            if left_out:
                name_lines.extend(analysis_warning_lines(left_out))
                name_lines.append(
                    "Will leave out: " + ", ".join(m.name for m in left_out)
                )
            if plan.to_create:
                name_lines.append(
                    "Will create: " + ", ".join(m.name for m in plan.to_create)
                )
            if plan.to_update:
                name_lines.append(
                    "Will update: "
                    + ", ".join(existing.name for existing, _incoming in plan.to_update)
                )
            if plan.skipped:
                name_lines.append("Will skip: " + ", ".join(plan.skipped))
        self.plan_label.setText(text)
        self.plan_label.setVisible(True)
        self.plan_names_label.setText("\n".join(name_lines))
        self.plan_names_scroll.setVisible(bool(name_lines))

    def _on_import(self) -> None:
        if self._table is None:
            return
        self.result_summary = ""
        mapping = self.current_mapping()
        materials, issues = build_materials(self._table, mapping, self._table.source_name)
        mode = self.mode_combo.currentData()
        issue_rows = group_issues_by_row(issues)

        if not materials:
            lines = ["Nothing could be read from this file."]
            lines += [
                f"Row {row}: {name or '(no name)'} -- {'; '.join(problems)}"
                for row, name, problems in issue_rows[:12]
            ]
            if len(issue_rows) > 12:
                lines.append(f"\u2026 and {len(issue_rows) - 12} more")
            self._show_summary("\n".join(lines), error=True)
            return

        plan, left_out = self._plan_for(materials)
        plan.issues = issues
        pending_stock = (
            stock_fill_count(self._cache.conn, materials)
            if "stock" in mapping.values()
            else 0
        )
        would_change = len(plan.to_create) + len(plan.to_update) + pending_stock
        if would_change == 0:
            message = (
                f"Nothing to import: {len(left_out)} row(s) with analysis "
                "warnings were left out."
                if left_out
                else f"Nothing to do: all {len(plan.skipped)} name(s) already exist "
                "and the mode is \"add new\". Choose \"Update existing\" to refresh "
                "their analyses."
            )
            self._show_summary(message, error=True)
            return

        if mode == MODE_UPDATE:
            question = (
                f"This will replace the analysis of {len(plan.to_update)} existing "
                "material(s) with data from the file. Names, usage ranking and "
                "verified flags are kept.\n\n"
            )
            change_lines = update_change_lines(plan)
            if change_lines:
                question += (
                    "Old and new values:\n"
                    + "\n".join(change_lines)
                    + "\n\n"
                )
            update_warnings = analysis_warning_lines(merged_updates(plan))
            if update_warnings:
                warning_lines = update_warnings[:UPDATE_WARNING_MAX_LINES]
                hidden_warnings = len(update_warnings) - len(warning_lines)
                if hidden_warnings:
                    warning_lines.append(f"\u2026 and {hidden_warnings} more warning(s).")
                question += (
                    "Check these rows before you continue:\n"
                    + "\n".join(warning_lines)
                    + "\n\n"
                )
            question += "Continue?"
            confirm = QMessageBox.question(
                self,
                "Update existing materials?",
                question,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return

        stock_note = (
            f"Filled from {self._table.source_name}."
            if self._table.source_name
            else "Filled from an imported material list."
        )

        def write_import():
            result = apply_plan(self._cache.conn, plan)
            stock_filled = fill_missing_stock(
                self._cache.conn, materials, note=stock_note
            )
            return result, stock_filled

        try:
            _point_id, (result, stock_filled) = run_bulk_operation(
                self._cache.conn,
                f"{self._undo_label} — {self._table.source_name}",
                write_import,
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            summary = (
                "The import stopped and the library could not be rolled back."
                if isinstance(exc, BulkOperationError)
                else "Nothing was imported; the library was restored."
            )
            report_write_failure(
                self, "Couldn't import the materials", exc, summary=summary
            )
            return

        self.imported_any = True
        self._cache.refresh()
        lines = [
            f"Created {len(result.created)} material(s), updated {len(result.updated)}, "
            f"skipped {len(result.skipped)} that already existed."
        ]
        if result.created:
            lines.append("Created: " + ", ".join(result.created[:20]) + ("…" if len(result.created) > 20 else ""))
        if result.updated:
            lines.append("Updated: " + ", ".join(result.updated[:20]) + ("…" if len(result.updated) > 20 else ""))
        if stock_filled:
            lines.append(
                f"Filled stock for {len(stock_filled)} material(s) where no stock was tracked."
            )
        if left_out:
            lines.append(
                f"Left out {len(left_out)} row(s) with analysis warnings."
            )
        summary_prefix_lines = list(lines)
        written = written_materials(plan)
        written_warnings = analysis_warning_lines(written)
        warned_saved: list[Material] = []
        if written_warnings:
            lines.append("\nCheck these imported materials:")
            lines += written_warnings
            saved_by_name = {
                material.name.casefold(): material
                for material in self._cache.materials
            }
            warned_saved = [
                saved_by_name[material.name.casefold()]
                for material in analysis_warning_materials(written)
                if material.name.casefold() in saved_by_name
            ]
        summary_suffix_start = len(lines)
        if issue_rows:
            lines.append(
                f"\n{len(issue_rows)} row(s) could not be read and were left out:"
            )
            lines += [
                f"  Row {row}: {name or '(no name)'} -- {'; '.join(problems)}"
                for row, name, problems in issue_rows[:12]
            ]
            if len(issue_rows) > 12:
                lines.append(f"  … and {len(issue_rows) - 12} more")
        self._show_summary(
            "\n".join(lines),
            warned_materials=warned_saved,
            summary_prefix_lines=summary_prefix_lines,
            summary_suffix_text="\n".join(lines[summary_suffix_start:]),
        )
        self.result_summary = lines[0]
        self.import_btn.setEnabled(False)
        self.mode_combo.setEnabled(False)
        self.leave_out_warnings_check.setEnabled(False)
        self.plan_label.setVisible(False)
        self.plan_names_scroll.setVisible(False)

    def _clear_summary_warning_buttons(self) -> None:
        for button in self.summary_warning_buttons:
            self.summary_fix_layout.removeWidget(button)
            button.setParent(None)
            button.deleteLater()
        self.summary_warning_buttons.clear()
        self.summary_fix_label.setVisible(False)

    def _set_summary_warning_buttons(self, materials: list[Material]) -> None:
        self._clear_summary_warning_buttons()
        for material in materials:
            if material.id is None:
                continue
            button = QPushButton(material.name, self.summary_content)
            button.setAccessibleName(f"Edit material {material.name}")
            button.setToolTip(f"Open the material editor for {material.name}")
            button.clicked.connect(
                lambda _checked=False, material_id=material.id: self._open_material_editor(
                    material_id
                )
            )
            self.summary_fix_layout.addWidget(button)
            self.summary_warning_buttons.append(button)
        self.summary_fix_label.setVisible(bool(self.summary_warning_buttons))

    def _show_summary(
        self,
        text: str,
        error: bool = False,
        warned_materials: Optional[list[Material]] = None,
        summary_prefix_lines: Optional[list[str]] = None,
        summary_suffix_text: str = "",
    ) -> None:
        self.summary_label.setText(text)
        self.summary_label.setStyleSheet("color: #c62828;" if error else "color: #333;")
        warned_materials = warned_materials or []
        self._summary_prefix_lines = (
            list(summary_prefix_lines) if summary_prefix_lines is not None else []
        )
        self._summary_suffix_text = summary_suffix_text
        self._summary_warning_ids = [
            material.id for material in warned_materials if material.id is not None
        ]
        self._set_summary_warning_buttons(warned_materials)
        self.summary_scroll.verticalScrollBar().setValue(0)
        self.summary_label.setVisible(True)
        self.summary_scroll.setVisible(True)

    def _refresh_summary_warnings(self) -> None:
        materials = [
            material
            for material_id in self._summary_warning_ids
            if (material := self._cache.by_id(material_id)) is not None
        ]
        warning_materials = analysis_warning_materials(materials)
        lines = list(self._summary_prefix_lines)
        if warning_materials:
            lines.append("\nCheck these imported materials:")
            lines += analysis_warning_lines(warning_materials)
        if self._summary_suffix_text:
            lines.append(self._summary_suffix_text)
        self.summary_label.setText("\n".join(lines))
        self._set_summary_warning_buttons(warning_materials)

    def _open_material_editor(self, material_id: int) -> None:
        material = self._cache.by_id(material_id)
        if material is None:
            return
        dialog = AddMaterialDialog(
            self._cache, existing_material=material, parent=self
        )
        dialog.exec()
        if dialog.created_material is not None:
            self._refresh_summary_warnings()
