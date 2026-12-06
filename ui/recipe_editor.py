"""
Recipe-entry screen (Phase 3 spec item 1): recipe metadata + two tables
of material/amount rows, each material cell a MaterialSearchField.

Split into two sections (requested after Phase 3/4 use): a larger
"Glaze Materials" table for the base recipe, expected to total ~100%,
and a smaller "Colorants" table below it for colorants/stains/opacifiers
added on top of that base -- conventional ceramics practice specifies
these as "+X%" additions rather than folding them into the base 100%,
so the colorants section's own total is shown *combined* with the base
(base + colorants), which is expected to exceed 100 whenever any
colorant rows are present. Which table a row lives in is itself the
only record of whether it's an addition -- see RowState.is_addition and
core.models.RecipeItem.is_addition, which is what actually persists the
distinction to the database.

Phase 2's UMF math requires one consistent amount unit across the whole
recipe (umf_from_recipe raises on mixed units) even though Phase 1's
schema technically allows a unit per row -- so this editor exposes a
single recipe-level Percent/Grams selector rather than Phase 1's
per-row unit field, and applies it to every row (both sections) when
saving.

Batch weight scaling (added on request, alongside specific gravity /
clay body / recipe comparison / line blends): a "Batch weight" field
converts every row's percentage into actual grams to weigh out for a
real batch (ui.recipe_editor_logic.row_weight_grams -- percentages are
already "grams per 100g of target batch" once a target weight is
picked, and colorant percentages scale off that same base-100
reference, not the combined total, matching how they're specified).
Only meaningful in Percent mode; in Grams mode each row's amount
already IS its weight, so the Weight column just mirrors it and the
batch-weight input is disabled.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QComboBox,
    QDoubleSpinBox,
    QPushButton,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTextEdit,
    QMessageBox,
)

from core.models import Material, Recipe
from ui.materials_cache import MaterialsCache
from ui.material_search_field import MaterialSearchField
from ui.add_material_dialog import AddMaterialDialog
from ui.unit_conversion import convert
from ui.specific_gravity_dialog import SpecificGravityDialog
from ui.recipe_editor_logic import (
    RowState,
    PERCENT,
    GRAMS,
    base_total_amount,
    addition_total_amount,
    total_amount,
    is_percent_total_balanced,
    validate_rows_for_save,
    rows_to_db_items,
    row_weight_grams,
)


class RecipeEditor(QWidget):
    recipeChanged = Signal()  # rows/amounts/unit changed -- parent should recompute chemistry

    COL_MATERIAL = 0
    COL_AMOUNT = 1
    COL_WEIGHT = 2
    COL_REMOVE = 3

    def __init__(self, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache
        # Snapshot of everything the user can change, as of the last load or
        # save -- see is_modified(). None until a recipe has been loaded or
        # cleared, which reads as "nothing to lose yet".
        self._clean_snapshot: Optional[tuple] = None

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("e.g. \"Cone 6 Clear\"")
        self.name_edit.textChanged.connect(lambda _text: self.recipeChanged.emit())

        self.target_cone_edit = QLineEdit(self)
        self.target_cone_edit.setPlaceholderText("e.g. \"cone 6\" (free text)")

        self.unit_combo = QComboBox(self)
        self.unit_combo.addItem("Percent", PERCENT)
        self.unit_combo.addItem("Grams", GRAMS)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)

        self.batch_weight_spin = QDoubleSpinBox(self)
        self.batch_weight_spin.setRange(0.0, 1_000_000.0)
        self.batch_weight_spin.setDecimals(1)
        self.batch_weight_spin.setValue(1000.0)
        self.batch_weight_spin.valueChanged.connect(self._update_weight_columns)
        self.batch_weight_unit_combo = QComboBox(self)
        for unit_key in ("g", "kg", "lb", "oz"):
            self.batch_weight_unit_combo.addItem(unit_key, unit_key)
        self.batch_weight_unit_combo.currentIndexChanged.connect(self._update_weight_columns)
        sg_calculator_btn = QPushButton("SG Calculator…", self)
        sg_calculator_btn.clicked.connect(self._on_open_sg_calculator)
        batch_weight_row = QHBoxLayout()
        batch_weight_row.addWidget(self.batch_weight_spin)
        batch_weight_row.addWidget(self.batch_weight_unit_combo)
        batch_weight_row.addWidget(sg_calculator_btn)

        self.tags_edit = QLineEdit(self)
        self.tags_edit.setPlaceholderText("e.g. matte, food safe, customer name (comma-separated)")
        self.tags_edit.textChanged.connect(lambda _text: self.recipeChanged.emit())

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(50)
        self.notes_edit.setPlaceholderText("Notes")

        # Tightened from Qt's defaults -- the recipe name/cone/unit/notes
        # form was eating enough vertical space on its own that a recipe
        # with more than a handful of material rows ran out of room
        # below it (see main_window.py's editor_scroll for the other
        # half of that fix -- this alone doesn't add scrolling, it just
        # leaves more room before scrolling is needed).
        form = QFormLayout()
        form.setVerticalSpacing(4)
        form.setContentsMargins(0, 0, 0, 4)
        form.addRow("Recipe name *", self.name_edit)
        form.addRow("Target cone", self.target_cone_edit)
        form.addRow("Tags", self.tags_edit)
        form.addRow("Amount unit", self.unit_combo)
        form.addRow("Batch weight", batch_weight_row)
        form.addRow("Notes", self.notes_edit)

        # -- base glaze materials (larger, ~100%) --------------------------------
        self.base_table = self._build_table()
        # A floor so the table doesn't get squeezed down to a sliver by
        # the layout when space is tight -- main_window.py wraps this
        # whole editor in a QScrollArea, so anything beyond this height
        # scrolls at the pane level instead. Larger than the colorants
        # table's floor below, per "one larger section... a second
        # smaller section".
        self.base_table.setMinimumHeight(180)

        add_base_btn = QPushButton("+ Add material row", self)
        add_base_btn.clicked.connect(lambda: self.add_row(self.base_table))

        self.base_total_label = QLabel(self)

        base_buttons = QHBoxLayout()
        base_buttons.addWidget(add_base_btn)
        base_buttons.addStretch(1)
        base_buttons.addWidget(self.base_total_label)

        # -- colorants / additions (smaller, added on top of the base) ------------
        self.addition_table = self._build_table()
        self.addition_table.setMinimumHeight(70)

        add_addition_btn = QPushButton("+ Add colorant row", self)
        add_addition_btn.clicked.connect(lambda: self.add_row(self.addition_table))

        self.addition_total_label = QLabel(self)

        addition_buttons = QHBoxLayout()
        addition_buttons.addWidget(add_addition_btn)
        addition_buttons.addStretch(1)
        addition_buttons.addWidget(self.addition_total_label)

        section_label_style = "font-weight: bold;"
        base_section_label = QLabel("Glaze Materials", self)
        base_section_label.setStyleSheet(section_label_style)
        addition_section_label = QLabel("Colorants", self)
        addition_section_label.setStyleSheet(section_label_style)

        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.addLayout(form)
        layout.addWidget(base_section_label)
        layout.addWidget(self.base_table)
        layout.addLayout(base_buttons)
        layout.addWidget(addition_section_label)
        layout.addWidget(self.addition_table)
        layout.addLayout(addition_buttons)

        self.add_row(self.base_table)  # start with one empty base row for convenience
        self._update_total_labels()
        self._on_unit_changed()  # sets initial batch-weight enabled state + weight column

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, 4, self)
        table.setHorizontalHeaderLabels(["Material", "Amount", "Weight (g)", ""])
        table.horizontalHeader().setStretchLastSection(False)
        table.horizontalHeader().setSectionResizeMode(self.COL_MATERIAL, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(self.COL_AMOUNT, 100)
        table.setColumnWidth(self.COL_WEIGHT, 90)
        table.setColumnWidth(self.COL_REMOVE, 32)
        table.verticalHeader().setVisible(False)
        return table

    # -- unit -----------------------------------------------------------------

    @property
    def amount_unit(self) -> str:
        return self.unit_combo.currentData()

    def _on_unit_changed(self) -> None:
        suffix = " %" if self.amount_unit == PERCENT else " g"
        for table in (self.base_table, self.addition_table):
            for row in range(table.rowCount()):
                spin = table.cellWidget(row, self.COL_AMOUNT)
                if spin is not None:
                    spin.setSuffix(suffix)
        # Batch weight only means anything in Percent mode -- in Grams
        # mode each row's amount already IS its weight (see
        # row_weight_grams's docstring), so scaling by a separate target
        # weight would be meaningless.
        is_percent = self.amount_unit == PERCENT
        self.batch_weight_spin.setEnabled(is_percent)
        self.batch_weight_unit_combo.setEnabled(is_percent)
        self._update_total_labels()
        self._update_weight_columns()
        self.recipeChanged.emit()

    # -- batch weight -----------------------------------------------------------

    def target_batch_weight_grams(self) -> float:
        unit = self.batch_weight_unit_combo.currentData() or "g"
        return convert(self.batch_weight_spin.value(), unit, "g") or 0.0

    def _on_open_sg_calculator(self) -> None:
        initial = self.target_batch_weight_grams() if self.amount_unit == PERCENT else 0.0
        dialog = SpecificGravityDialog(initial_dry_weight_g=initial, parent=self)
        dialog.exec()

    def _update_weight_columns(self) -> None:
        target_g = self.target_batch_weight_grams()
        for table in (self.base_table, self.addition_table):
            for row in range(table.rowCount()):
                spin: QDoubleSpinBox = table.cellWidget(row, self.COL_AMOUNT)
                amount = spin.value() if spin else 0.0
                grams = row_weight_grams(amount, self.amount_unit, target_g)
                item = table.item(row, self.COL_WEIGHT)
                if item is None:
                    item = QTableWidgetItem()
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    table.setItem(row, self.COL_WEIGHT, item)
                item.setText(f"{grams:.1f} g")

    # -- rows -----------------------------------------------------------------

    def add_row(self, table: QTableWidget, material: Optional[Material] = None, amount: float = 0.0) -> None:
        """Adds a row to whichever table is passed -- self.base_table for
        a glaze material, self.addition_table for a colorant. Which
        table a row lives in is the only thing that determines its
        is_addition status (see row_states())."""
        row = table.rowCount()
        table.insertRow(row)

        field = MaterialSearchField(self._cache, table)
        if material is not None:
            field.set_material(material)
        field.materialResolved.connect(self._on_row_changed)
        field.materialCleared.connect(self._on_row_changed)
        field.addMaterialRequested.connect(lambda text, f=field: self._on_add_material_requested(f, text))
        table.setCellWidget(row, self.COL_MATERIAL, field)

        spin = QDoubleSpinBox(table)
        spin.setRange(0.0, 100000.0)
        spin.setDecimals(2)
        spin.setSuffix(" %" if self.amount_unit == PERCENT else " g")
        spin.setValue(amount)
        spin.valueChanged.connect(self._on_row_changed)
        table.setCellWidget(row, self.COL_AMOUNT, spin)

        remove_btn = QPushButton("✕", table)
        remove_btn.setFixedWidth(28)
        remove_btn.clicked.connect(lambda checked=False, t=table, btn=remove_btn: self._remove_row(t, btn))
        table.setCellWidget(row, self.COL_REMOVE, remove_btn)

        self._on_row_changed()

    def replace_rows(self, rows: list[tuple[Material, float, bool]], unit: str) -> None:
        """Replace both tables with `rows` -- used by the paste-in importer.

        The header fields (name, cone, tags, batch weight) are left alone so
        the importer can fill in a new recipe's rows first and then add the
        suggested name and cone it found in the pasted text.
        """
        self.base_table.setRowCount(0)
        self.addition_table.setRowCount(0)
        self.unit_combo.setCurrentIndex(0 if unit == PERCENT else 1)
        for material, amount, is_addition in rows:
            target = self.addition_table if is_addition else self.base_table
            self.add_row(target, material=material, amount=amount)
        self._on_row_changed()

    def _row_of_widget(self, table: QTableWidget, widget: QWidget) -> Optional[int]:
        for row in range(table.rowCount()):
            for col in range(table.columnCount()):
                if table.cellWidget(row, col) is widget:
                    return row
        return None

    def _remove_row(self, table: QTableWidget, button: QPushButton) -> None:
        row = self._row_of_widget(table, button)
        if row is not None:
            table.removeRow(row)
            self._on_row_changed()

    def _on_add_material_requested(self, field: MaterialSearchField, typed_text: str) -> None:
        dialog = AddMaterialDialog(self._cache, initial_name=typed_text, parent=self)
        if dialog.exec() and dialog.created_material is not None:
            field.select_material(dialog.created_material)
            # A new material may now also resolve OTHER rows (in either
            # section) that had the same unresolved text sitting in them
            # -- give every field a chance to re-check itself.
            # field.select_material() above already triggered one
            # recompute via materialResolved, but that happens BEFORE
            # this loop runs, so it wouldn't have picked up any other
            # row's now-resolved state -- force one more recompute
            # afterward to be sure.
            for table in (self.base_table, self.addition_table):
                for row in range(table.rowCount()):
                    other = table.cellWidget(row, self.COL_MATERIAL)
                    if other is not None and other is not field:
                        other.refresh_status()
            self._on_row_changed()

    def _on_row_changed(self) -> None:
        self._update_total_labels()
        self._update_weight_columns()
        self.recipeChanged.emit()

    # -- state in/out -----------------------------------------------------------

    def _row_states_from_table(self, table: QTableWidget, is_addition: bool) -> list[RowState]:
        states = []
        for row in range(table.rowCount()):
            field: MaterialSearchField = table.cellWidget(row, self.COL_MATERIAL)
            spin: QDoubleSpinBox = table.cellWidget(row, self.COL_AMOUNT)
            states.append(
                RowState(
                    material_id=field.current_material_id() if field else None,
                    material_name=field.current_text() if field else "",
                    amount=spin.value() if spin else 0.0,
                    is_addition=is_addition,
                )
            )
        return states

    def row_states(self) -> list[RowState]:
        return self._row_states_from_table(self.base_table, is_addition=False) + self._row_states_from_table(
            self.addition_table, is_addition=True
        )

    def _update_total_labels(self) -> None:
        rows = self.row_states()
        base_total = base_total_amount(rows)
        addition_total = addition_total_amount(rows)
        combined_total = total_amount(rows)

        if self.amount_unit == PERCENT:
            balanced = is_percent_total_balanced(base_total)
            color = "#2e7d32" if balanced else "#b35900"
            note = "" if balanced else "  (expected ~100%)"
            self.base_total_label.setText(f"<span style='color:{color}'>Total: {base_total:.1f}%{note}</span>")
            self.addition_total_label.setText(
                f"Colorants: {addition_total:.1f}%  —  Recipe total (with base): {combined_total:.1f}%"
            )
        else:
            self.base_total_label.setText(f"Total: {base_total:.1f} g")
            self.addition_total_label.setText(
                f"Colorants: {addition_total:.1f} g  —  Recipe total (with base): {combined_total:.1f} g"
            )

    def clear(self) -> None:
        self.base_table.setRowCount(0)
        self.addition_table.setRowCount(0)
        self.name_edit.clear()
        self.target_cone_edit.clear()
        self.notes_edit.clear()
        self.tags_edit.clear()
        self.unit_combo.setCurrentIndex(0)  # Percent
        self.batch_weight_spin.setValue(1000.0)
        self.batch_weight_unit_combo.setCurrentIndex(self.batch_weight_unit_combo.findData("g"))
        self.add_row(self.base_table)
        self.mark_clean()

    def load_recipe(self, recipe: Recipe) -> None:
        self.base_table.setRowCount(0)
        self.addition_table.setRowCount(0)
        self.name_edit.setText(recipe.name)
        self.target_cone_edit.setText(recipe.target_cone or "")
        self.notes_edit.setPlainText(recipe.notes or "")
        self.tags_edit.setText(getattr(recipe, "tags", "") or "")

        # A saved recipe's items may technically mix amount_units
        # (Phase 1's schema allows a unit per row even though this
        # editor enforces one unit going forward) -- default the
        # selector to whatever the first item uses. Nothing in this app
        # actually creates a mixed-unit recipe, but warn loudly rather
        # than silently misinterpret one if it ever happens (e.g. data
        # edited directly in the DB), since treating a grams amount as
        # a percent amount (or vice versa) would badly skew the recipe.
        units_present = {item.amount_unit for item in recipe.items}
        if len(units_present) > 1:
            QMessageBox.warning(
                self,
                "Mixed amount units",
                f'"{recipe.name}" has items saved under more than one amount '
                f"unit ({', '.join(sorted(units_present))}). This editor shows "
                "every row's raw amount under a single selected unit -- the "
                "numbers below may not mean what they look like until you "
                "review each row. Saving will normalize everything to "
                "whichever unit is selected.",
            )
        # The stored unit is the recipe's own (item rows carry a unit too, but
        # saving normalizes them, so the header is authoritative).
        self.unit_combo.setCurrentIndex(0 if recipe.amount_unit == PERCENT else 1)
        self.batch_weight_spin.setValue(recipe.batch_weight)
        unit_index = self.batch_weight_unit_combo.findData(recipe.batch_weight_unit)
        if unit_index >= 0:
            self.batch_weight_unit_combo.setCurrentIndex(unit_index)

        if not recipe.items:
            self.add_row(self.base_table)
        else:
            materials_by_id = self._cache.as_dict()
            for item in recipe.items:
                material = materials_by_id.get(item.material_id)
                target_table = self.addition_table if item.is_addition else self.base_table
                self.add_row(target_table, material=material, amount=item.amount)
        self.mark_clean()

    def to_recipe(self, existing_id: Optional[int]) -> Recipe:
        """Build a Recipe object from current editor state. Caller is
        responsible for calling validate_rows_for_save() first."""
        return Recipe(
            id=existing_id,
            name=self.name_edit.text().strip(),
            target_cone=self.target_cone_edit.text().strip() or None,
            notes=self.notes_edit.toPlainText().strip(),
            tags=self.tags_edit.text().strip(),
            amount_unit=self.amount_unit,
            batch_weight=self.batch_weight_spin.value(),
            batch_weight_unit=self.batch_weight_unit_combo.currentData(),
        )

    def validate_for_save(self) -> list[str]:
        errors = []
        if not self.name_edit.text().strip():
            errors.append("Recipe name is required.")
        errors.extend(validate_rows_for_save(self.row_states()))
        return errors

    def db_items(self) -> list[tuple[int, float, str, bool]]:
        return rows_to_db_items(self.row_states(), self.amount_unit)

    # -- unsaved-changes tracking ---------------------------------------------

    def _state_snapshot(self) -> tuple:
        """Comparable form of everything a save would write: the header
        fields, the amount unit, and each row's material, typed text, amount
        and section. The typed text is included so half-typed text that
        doesn't resolve yet still counts as an edit."""
        return (
            self.name_edit.text().strip(),
            self.target_cone_edit.text().strip(),
            self.tags_edit.text().strip(),
            self.notes_edit.toPlainText().strip(),
            self.amount_unit,
            round(self.batch_weight_spin.value(), 6),
            self.batch_weight_unit_combo.currentData(),
            tuple(
                (row.material_id, row.material_name.strip(), round(row.amount, 6), row.is_addition)
                for row in self.row_states()
            ),
        )

    def mark_clean(self) -> None:
        """Record the current state as saved (or as loaded)."""
        self._clean_snapshot = self._state_snapshot()

    def is_modified(self) -> bool:
        """True when the editor holds changes a save would write.

        Compared against a snapshot rather than a flag flipped by
        recipeChanged, so typing something and then undoing it (or
        programmatically reloading the same recipe) reads as unmodified
        again -- and so merely focusing a row is not mistaken for an edit.
        """
        return self._clean_snapshot is not None and self._state_snapshot() != self._clean_snapshot

    def confirm_and_get_errors(self) -> Optional[list[str]]:
        """Convenience for the save button: returns None if valid,
        otherwise shows a message box and returns the error list."""
        errors = self.validate_for_save()
        if errors:
            QMessageBox.warning(self, "Can't save recipe", "\n".join(f"• {e}" for e in errors))
            return errors
        return None
