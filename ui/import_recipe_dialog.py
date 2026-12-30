"""
"Import recipe from text" dialog: paste a recipe, check how each line maps
onto the materials database, then hand the rows to the recipe editor.

The editor used to be one row at a time, which made bringing in a formulation
from a book, a workshop handout or glazy.org a retyping exercise.
core.recipe_import does the text parsing and ui.search_logic.best_match makes
the first guess at the material; every guess is editable here, and rows that
aren't a real material are visibly flagged (with the same "Add new material"
action the editor's own rows have) rather than imported as garbage.

The dialog decides nothing about where the rows go -- it hands back
`rows`, `unit_mode`, `suggested_name` and `suggested_cone`, and MainWindow
starts a new recipe with them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from core.glazy import parse_glazy
from core.models import Material
from core.recipe_import import GRAMS, PERCENT, parse_recipe_file, parse_recipe_table
from ui.add_material_dialog import AddMaterialDialog
from ui.material_search_field import MaterialSearchField
from ui.materials_cache import MaterialsCache
from ui.search_logic import best_match, find_exact_match
from ui.unit_conversion import convert
from ui.screen_fit import ScreenFittingDialog

_SKIP = None  # section combo's "don't import this row" value


class ImportRecipeDialog(ScreenFittingDialog):
    def __init__(self, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache
        # Filled in by _rebuild_preview(), read by the caller on accept.
        self.rows: list[tuple[Material, float, bool]] = []
        self.unit_mode = PERCENT
        self.suggested_name: Optional[str] = None
        self.suggested_cone: Optional[str] = None
        # Set while a spreadsheet is loaded: the preview then comes from its
        # chosen columns instead of the paste box.
        self._table = None
        self._table_name: Optional[str] = None
        self._table_path: Optional[Path] = None

        self.setWindowTitle("Import recipe from text")
        self.resize(780, 620)

        self.text_edit = QPlainTextEdit(self)
        # A placeholder is drawn on one line and cannot wrap, so only the short
        # example lives there: a long line was cut off at the right edge. The
        # guidance goes in a label below, which does wrap.
        self.text_edit.setPlaceholderText(
            "Paste a recipe here, one material per line, e.g.\n\n"
            "Silica 25\n"
            "EPK Kaolin 20\n"
            "Custer Feldspar 35\n"
            "Whiting 20\n"
            "+ Cobalt Oxide 2"
        )
        self.paste_hint = QLabel(
            'Weights work too ("Silica 250 g"), and a "Colorants" line switches '
            "the rows below it to additions. A file saved from Glazy (YAML or "
            "GlazeChem text) can be opened instead of pasted.",
            self,
        )
        self.paste_hint.setWordWrap(True)
        self.paste_hint.setStyleSheet("color: #666; font-size: 11px;")


        self.preview = QTableWidget(0, 3, self)
        self.preview.setHorizontalHeaderLabels(["Material", "Amount", "Section"])
        self.preview.verticalHeader().setVisible(False)
        self.preview.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.preview.setColumnWidth(1, 110)
        self.preview.setColumnWidth(2, 150)

        self.summary_label = QLabel(
            "Paste a recipe above -- the preview updates as you type.", self
        )
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("color: #666; font-size: 11px;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add as new recipe")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        # Parsing on every keystroke would rebuild the table (and throw away
        # any material the user had just corrected); debounce instead.
        self._parse_timer = QTimer(self)
        self._parse_timer.setSingleShot(True)
        self._parse_timer.setInterval(300)
        self._parse_timer.timeout.connect(self._rebuild_preview)
        self.text_edit.textChanged.connect(self._parse_timer.start)
        self.text_edit.textChanged.connect(self._leave_table_mode)

        open_button = QPushButton("Open a file…", self)
        open_button.setToolTip("Read a Glazy YAML or GlazeChem text file into the box")
        open_button.clicked.connect(self._on_open_file)
        table_button = QPushButton("Import a table…", self)
        table_button.setToolTip(
            "Read a .csv, .xlsx or .xls recipe table: one column of materials, one of amounts"
        )
        table_button.clicked.connect(self._on_import_table)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("Paste recipe text:", self))
        heading.addStretch(1)
        heading.addWidget(open_button)
        heading.addWidget(table_button)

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

        # A sheet usually has more columns than the two the import needs, so
        # the guess is shown and can be corrected before the preview is used.
        self._columns_row = QWidget(self)
        columns = QHBoxLayout(self._columns_row)
        columns.setContentsMargins(0, 0, 0, 0)
        self._file_label = QLabel("", self._columns_row)
        self._file_label.setStyleSheet("color: #666; font-size: 11px;")
        self.name_column = QComboBox(self._columns_row)
        self.amount_column = QComboBox(self._columns_row)
        columns.addWidget(QLabel("Material column:", self._columns_row))
        columns.addWidget(self.name_column)
        columns.addWidget(QLabel("Amount column:", self._columns_row))
        columns.addWidget(self.amount_column)
        columns.addWidget(self._file_label, 1)
        self._columns_row.setVisible(False)
        self.name_column.currentIndexChanged.connect(self._on_columns_changed)
        self.amount_column.currentIndexChanged.connect(self._on_columns_changed)

        layout = QVBoxLayout(self)
        layout.addLayout(heading)
        layout.addWidget(self._sheet_row)
        layout.addWidget(self._columns_row)
        layout.addWidget(self.paste_hint)
        layout.addWidget(self.text_edit, 1)
        layout.addWidget(
            QLabel("Preview -- correct any material that matched wrongly:", self)
        )
        layout.addWidget(self.preview, 2)
        layout.addWidget(self.summary_label)
        layout.addWidget(buttons)

    # -- preview -------------------------------------------------------------

    def _on_open_file(self) -> None:
        """Load a saved Glazy export into the paste box."""
        chosen, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Open a recipe file",
            "",
            "Glazy or text files (*.yaml *.yml *.txt);;All files (*)",
        )
        if not chosen:
            return
        try:
            text = Path(chosen).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, "Couldn't open the file", str(exc))
            return
        self.text_edit.setPlainText(text)

    def _on_import_table(self) -> None:
        """Read a .csv/.xlsx/.xls recipe table into the same preview."""
        chosen, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Import a recipe table",
            "",
            "Spreadsheets and text (*.csv *.xlsx *.xls *.tsv *.txt);;All files (*)",
        )
        if not chosen:
            return
        try:
            table, columns, parsed = parse_recipe_file(chosen)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Couldn't read that file", str(exc))
            return

        # A pasted-text parse may still be waiting to run; the sheet wins.
        self._parse_timer.stop()
        self._table = table
        self._table_path = Path(chosen)
        self._table_name = Path(chosen).stem or None
        self._file_label.setText(Path(chosen).name)
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        for name in table.available_sheets:
            self.sheet_combo.addItem(name)
        current_sheet = self.sheet_combo.findText(table.sheet_name)
        if current_sheet >= 0:
            self.sheet_combo.setCurrentIndex(current_sheet)
        self.sheet_combo.blockSignals(False)
        self._sheet_row.setVisible(len(table.available_sheets) > 1)
        self._fill_column_boxes(table.headers, columns)
        self._columns_row.setVisible(True)
        self._show_parsed(parsed)

    def _on_sheet_changed(self) -> None:
        """Re-read the workbook when another worksheet is picked."""
        if self._table is None or self._table_path is None or self.sheet_combo.count() == 0:
            return
        chosen_sheet = self.sheet_combo.currentText()
        if chosen_sheet == self._table.sheet_name:
            return
        try:
            table, columns, parsed = parse_recipe_file(self._table_path, sheet=chosen_sheet)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Can't read that worksheet", str(exc))
            return
        self._parse_timer.stop()
        self._table = table
        self._table_name = self._table_path.stem or None
        self._fill_column_boxes(table.headers, columns)
        self._show_parsed(parsed)

    def _fill_column_boxes(self, headers: list[str], columns: tuple[int, int]) -> None:
        for combo in (self.name_column, self.amount_column):
            combo.blockSignals(True)
            combo.clear()
            for index, header in enumerate(headers):
                combo.addItem(header.strip() or f"Column {index + 1}", index)
            combo.blockSignals(False)
        self.name_column.setCurrentIndex(columns[0])
        self.amount_column.setCurrentIndex(columns[1])

    def _on_columns_changed(self) -> None:
        """Re-read the loaded sheet when the column choice changes."""
        if self._table is None:
            return
        try:
            parsed = parse_recipe_table(
                self._table,
                self.name_column.currentIndex(),
                self.amount_column.currentIndex(),
                self._table_name,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Can't read those columns", str(exc))
            return
        self._show_parsed(parsed)

    def _leave_table_mode(self) -> None:
        """Typing in the box goes back to reading the text, not the file."""
        if self._table is not None:
            self._table = None
            self._table_path = None
            self._columns_row.setVisible(False)
            self._sheet_row.setVisible(False)

    def _rebuild_preview(self) -> None:
        recipes = parse_glazy(self.text_edit.toPlainText())
        self._show_parsed(recipes[0], len(recipes) - 1)

    def _show_parsed(self, parsed, extra_recipes: int = 0) -> None:
        self.suggested_name = parsed.name
        self.suggested_cone = parsed.cone

        mode = parsed.unit_mode
        mixed_units = mode == "mixed"
        if mixed_units:
            mode = PERCENT
        self.unit_mode = mode

        self.preview.setRowCount(0)
        unmatched = 0
        left_out_weights = 0
        for row in parsed.rows:
            if mixed_units and row.unit != PERCENT:
                # A weight in an otherwise-percentage paste has no correct
                # percentage, so leave it out instead of importing a number
                # that quietly means something else.
                left_out_weights += 1
                continue

            material = find_exact_match(self._cache.materials, row.material_name)
            if material is None:
                material = best_match(self._cache.materials, row.material_name)

            index = self.preview.rowCount()
            self.preview.insertRow(index)

            field = MaterialSearchField(self._cache, self.preview)
            field.addMaterialRequested.connect(
                lambda text, f=field: self._on_add_material(f, text)
            )
            if material is not None:
                field.set_material(material)
            else:
                field.line_edit.setText(row.material_name)
                field.refresh_status()
                unmatched += 1
            self.preview.setCellWidget(index, 0, field)

            spin = QDoubleSpinBox(self.preview)
            spin.setRange(0.0, 1_000_000.0)
            spin.setDecimals(2)
            if mode == GRAMS:
                spin.setSuffix(" g")
                spin.setValue(convert(row.amount, row.unit, "g") or 0.0)
            else:
                spin.setSuffix(" %")
                spin.setValue(row.amount)
            self.preview.setCellWidget(index, 1, spin)

            section = QComboBox(self.preview)
            section.addItem("Glaze material", False)
            section.addItem("Colorant", True)
            section.addItem("Skip", _SKIP)
            section.setCurrentIndex(1 if row.is_addition else 0)
            self.preview.setCellWidget(index, 2, section)

        self.preview.resizeRowsToContents()
        self._update_summary(
            parsed, mode, unmatched, mixed_units, left_out_weights, extra_recipes
        )

    def _update_summary(
        self,
        parsed,
        mode: str,
        unmatched: int,
        mixed_units: bool,
        left_out_weights: int,
        extra_recipes: int,
    ) -> None:
        parts = [f"{len(parsed.rows)} row(s) found"]
        if parsed.rows:
            if mode == PERCENT:
                base_total = sum(
                    row.amount
                    for row in parsed.rows
                    if row.unit == PERCENT and not row.is_addition
                )
                parts.append(f"base total {base_total:.1f}%")
            else:
                total = sum(
                    convert(row.amount, row.unit, "g") or 0.0 for row in parsed.rows
                )
                parts.append(f"{total:.0f} g total")
        if unmatched:
            parts.append(f"{unmatched} not matched -- pick or add a material")
        if parsed.skipped:
            parts.append(f"{len(parsed.skipped)} line(s) ignored")
        if left_out_weights:
            parts.append(
                f"{left_out_weights} weight row(s) left out -- the paste mixes % and weights"
            )
        if parsed.cone:
            parts.append(f"cone: {parsed.cone}")
        if parsed.name:
            parts.append(f'name: "{parsed.name}"')
        if extra_recipes:
            parts.append(
                f"{extra_recipes} more recipe(s) in this file -- import them one at a time"
            )
        if not parsed.rows:
            parts.append("nothing recognized yet")
        self.summary_label.setText(" · ".join(parts))

    def _on_add_material(self, field: MaterialSearchField, typed_text: str) -> None:
        dialog = AddMaterialDialog(self._cache, initial_name=typed_text, parent=self)
        if dialog.exec() and dialog.created_material is not None:
            field.select_material(dialog.created_material)

    # -- accept --------------------------------------------------------------

    def _on_accept(self) -> None:
        # A paste made moments ago may still be inside the debounce window;
        # parse it now so OK never acts on the previous preview.
        if self._parse_timer.isActive():
            self._parse_timer.stop()
            self._rebuild_preview()

        chosen: list[tuple[Material, float, bool]] = []
        skipped: list[str] = []
        duplicates: list[str] = []

        for index in range(self.preview.rowCount()):
            field: MaterialSearchField = self.preview.cellWidget(index, 0)
            spin: QDoubleSpinBox = self.preview.cellWidget(index, 1)
            section: QComboBox = self.preview.cellWidget(index, 2)
            if field is None or spin is None or section is None:
                continue
            if section.currentData() is _SKIP:
                continue

            material_id = field.current_material_id()
            material = self._cache.by_id(material_id) if material_id is not None else None
            if material is None:
                skipped.append(field.current_text().strip() or f"row {index + 1}")
                continue
            if any(existing.id == material.id for existing, _amount, _addition in chosen):
                duplicates.append(material.name)
                continue
            if spin.value() <= 0:
                skipped.append(material.name)
                continue
            chosen.append((material, spin.value(), bool(section.currentData())))

        if not chosen:
            QMessageBox.information(
                self,
                "Nothing to import",
                "No row has both a material and an amount yet. Pick the materials "
                "that show \"not found\", or paste the recipe again.",
            )
            return

        if skipped or duplicates:
            lines = []
            if skipped:
                lines.append("Skipped (no material or no amount): " + ", ".join(skipped))
            if duplicates:
                lines.append(
                    "Also listed more than once, so only the first was kept: "
                    + ", ".join(duplicates)
                )
            confirm = QMessageBox.question(
                self,
                "Import with some rows left out?",
                "\n\n".join(lines) + f"\n\nImport the other {len(chosen)} row(s)?",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return

        self.rows = chosen
        self.accept()
