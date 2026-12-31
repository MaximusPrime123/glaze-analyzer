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

from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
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
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    MAX_DRY_MATERIAL_SG,
    MIN_DRY_MATERIAL_SG,
)
from ui.materials_cache import MaterialsCache
from ui.material_search_field import MaterialSearchField
from ui.add_material_dialog import AddMaterialDialog
from ui.missing_analysis_bar import MissingAnalysisBar
from ui.unit_conversion import convert
from ui.batch_volume_dialog import BatchVolumeDialog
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
    unanalysed_materials,
    missing_analysis_warning,
    off_total_materials,
    analysis_total_warning,
)
from ui.editor_history import (
    EditorHistory,
    clear_draft,
    draft_payload,
    write_draft,
)


# How long after the last edit a snapshot becomes one undo step. Long enough
# that typing a word or nudging a spin box lands as one step, short enough that
# pausing to think and then pressing Ctrl+Z does what the user expects.
HISTORY_DEBOUNCE_MS = 600

# Drafts are written less often than undo steps: the point is to survive a
# crash or a power cut, not to be a keystroke log.
DRAFT_DEBOUNCE_MS = 2000


class RecipeEditor(QWidget):
    recipeChanged = Signal()  # rows/amounts/unit changed -- parent should recompute chemistry
    # Availability of the editor's own undo/redo, for the main window's menu
    # actions (the shortcuts live on the widget itself, see __init__).
    undoAvailable = Signal(bool)
    redoAvailable = Signal(bool)

    COL_MATERIAL = 0
    COL_AMOUNT = 1
    COL_WEIGHT = 2
    COL_REMOVE = 3

    def __init__(self, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache
        # A library change (for example adding oxides to a material) must
        # refresh the missing-analysis warning without a row edit.
        self._cache.changed.connect(self._on_materials_cache_changed)
        # Snapshot of everything the user can change, as of the last load or
        # save -- see is_modified(). None until a recipe has been loaded or
        # cleared, which reads as "nothing to lose yet".
        self._clean_snapshot: Optional[tuple] = None

        # Undo/redo over whole-editor snapshots. The timer coalesces a burst of
        # edits into one step (see ui.editor_history); `_rebuilding` suppresses
        # both history and recipeChanged while a snapshot is being applied, so
        # undo does not record itself as a new edit or recompute chemistry once
        # per restored row.
        self._history = EditorHistory()
        self._rebuilding = False
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(HISTORY_DEBOUNCE_MS)
        self._history_timer.timeout.connect(self.flush_history)

        # Crash-safe draft of unsaved edits. Off unless a path provider is set
        # (main_window installs one pointing at the app's data folder), so a
        # bare editor in a test never writes files.
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(DRAFT_DEBOUNCE_MS)
        self._draft_timer.timeout.connect(self.flush_draft)
        self._draft_path_provider = None
        self._draft_recipe_id: Optional[int] = None
        self._last_undo_available = False
        self._last_redo_available = False

        self.name_edit = QLineEdit(self)
        self.name_edit.setAccessibleName("Recipe name")
        self.name_edit.setPlaceholderText("e.g. \"Cone 6 Clear\"")
        self.name_edit.textChanged.connect(self._on_header_changed)

        self.target_cone_edit = QLineEdit(self)
        self.target_cone_edit.setAccessibleName("Target cone")
        self.target_cone_edit.setPlaceholderText("e.g. \"cone 6\" (free text)")
        self.target_cone_edit.textChanged.connect(lambda _text: self._note_edit())

        self.unit_combo = QComboBox(self)
        self.unit_combo.setAccessibleName("Amount unit")
        self.unit_combo.addItem("Percent", PERCENT)
        self.unit_combo.addItem("Grams", GRAMS)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)

        self.batch_weight_spin = QDoubleSpinBox(self)
        self.batch_weight_spin.setAccessibleName("Batch weight")
        self.batch_weight_spin.setRange(0.0, 1_000_000.0)
        self.batch_weight_spin.setDecimals(1)
        self.batch_weight_spin.setValue(1000.0)
        self.batch_weight_spin.valueChanged.connect(self._on_batch_weight_changed)
        self.batch_weight_unit_combo = QComboBox(self)
        self.batch_weight_unit_combo.setAccessibleName("Batch weight unit")
        for unit_key in ("g", "kg", "lb", "oz"):
            self.batch_weight_unit_combo.addItem(unit_key, unit_key)
        self.batch_weight_unit_combo.currentIndexChanged.connect(self._on_batch_weight_changed)
        sg_calculator_btn = QPushButton("SG Calculator…", self)
        sg_calculator_btn.setAccessibleName("Open SG Calculator")
        sg_calculator_btn.clicked.connect(self._on_open_sg_calculator)
        self.batch_volume_btn = QPushButton("From volume…", self)
        self.batch_volume_btn.setAccessibleName("Set batch weight from volume")
        self.batch_volume_btn.setToolTip(
            "Set the batch weight from a finished glaze volume (pints, quarts, "
            "gallons or mL) and a target SG."
        )
        self.batch_volume_btn.clicked.connect(self._on_batch_from_volume)
        batch_weight_row = QHBoxLayout()
        batch_weight_row.addWidget(self.batch_weight_spin)
        batch_weight_row.addWidget(self.batch_weight_unit_combo)
        batch_weight_row.addWidget(sg_calculator_btn)
        batch_weight_row.addWidget(self.batch_volume_btn)

        self.dry_material_sg_edit = QLineEdit(self)
        self.dry_material_sg_edit.setAccessibleName("Dry material SG")
        self.dry_material_sg_edit.setPlaceholderText("blank = average 2.5 (1.5 to 4.0)")
        self.dry_material_sg_edit.setToolTip(
            "Dry-material SG used for the bench sheet and bench mode water estimate. "
            "Leave blank to use the average 2.5."
        )
        self.dry_material_sg_edit.textChanged.connect(lambda _text: self._note_edit())

        self.tags_edit = QLineEdit(self)
        self.tags_edit.setAccessibleName("Tags")
        self.tags_edit.setPlaceholderText("e.g. matte, food safe, customer name (comma-separated)")
        self.tags_edit.textChanged.connect(lambda _text: self.recipeChanged.emit())
        self.tags_edit.textChanged.connect(lambda _text: self._note_edit())

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setAccessibleName("Notes")
        self.notes_edit.setFixedHeight(50)
        self.notes_edit.setPlaceholderText("Notes")
        self.notes_edit.textChanged.connect(self._note_edit)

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
        form.addRow("Dry material SG", self.dry_material_sg_edit)
        form.addRow("Notes", self.notes_edit)

        # -- base glaze materials (larger, ~100%) --------------------------------
        self.base_table = self._build_table()
        self.base_table.setAccessibleName("Glaze materials")
        # A floor so the table doesn't get squeezed down to a sliver by
        # the layout when space is tight -- main_window.py wraps this
        # whole editor in a QScrollArea, so anything beyond this height
        # scrolls at the pane level instead. Larger than the colorants
        # table's floor below, per "one larger section... a second
        # smaller section".
        self.base_table.setMinimumHeight(180)

        add_base_btn = QPushButton("+ Add material row", self)
        add_base_btn.setAccessibleName("Add material row")
        add_base_btn.clicked.connect(lambda: self.add_row(self.base_table))

        self.base_total_label = QLabel(self)

        base_buttons = QHBoxLayout()
        base_buttons.addWidget(add_base_btn)
        base_buttons.addStretch(1)
        base_buttons.addWidget(self.base_total_label)

        # -- colorants / additions (smaller, added on top of the base) ------------
        self.addition_table = self._build_table()
        self.addition_table.setAccessibleName("Colorants")
        self.addition_table.setMinimumHeight(70)

        add_addition_btn = QPushButton("+ Add colorant row", self)
        add_addition_btn.setAccessibleName("Add colorant row")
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

        self.analysis_warning_label = QLabel(self)
        self.analysis_warning_label.setAccessibleName("Missing oxide analysis warning")
        self.analysis_warning_label.setWordWrap(True)
        self.analysis_warning_label.setStyleSheet("color: #b35900;")
        self.analysis_warning_label.setVisible(False)
        layout.addWidget(self.analysis_warning_label)
        self.analysis_fix_bar = MissingAnalysisBar(cache, self)
        self.analysis_fix_bar.materialEdited.connect(self._on_analysis_edited)
        layout.addWidget(self.analysis_fix_bar)

        self.total_warning_label = QLabel(self)
        self.total_warning_label.setAccessibleName("Oxide total warning")
        self.total_warning_label.setWordWrap(True)
        self.total_warning_label.setStyleSheet("color: #b35900;")
        self.total_warning_label.setVisible(False)
        layout.addWidget(self.total_warning_label)

        self.add_row(self.base_table)  # start with one empty base row for convenience
        self._update_total_labels()
        self._on_unit_changed()  # sets initial batch-weight enabled state + weight column

        # Editor-scoped, so Ctrl+Z does not depend on the main window's focus or
        # on the window having a menu. These deliberately supersede a focused
        # QLineEdit's native undo: one history has to cover the header fields
        # AND both tables, otherwise undoing after deleting a row would walk
        # back through old keystrokes in whichever text field was last focused
        # instead of restoring the row.
        undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        undo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        undo_shortcut.activated.connect(self.undo)
        redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, self)
        redo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        redo_shortcut.activated.connect(self.redo)
        # StandardKey.Redo is Ctrl+Y on Windows; Ctrl+Shift+Z is the other
        # binding people arrive with from other editors.
        redo_alt = QShortcut(QKeySequence("Ctrl+Shift+Z"), self)
        redo_alt.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        redo_alt.activated.connect(self.redo)

        self._reset_history()
        # The blank editor is the baseline state that is_modified() compares
        # against. Without this, a recipe typed into a fresh editor (for
        # example at startup with an empty library) never counts as modified,
        # so closing or switching away would not ask before losing it.
        self.mark_clean()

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
        self.batch_volume_btn.setEnabled(is_percent)
        self._update_total_labels()
        self._update_weight_columns()
        self._note_edit()
        if not self._rebuilding:
            self.recipeChanged.emit()

    def _on_batch_weight_changed(self) -> None:
        self._update_weight_columns()
        self._note_edit()

    def _on_header_changed(self, _text: str = "") -> None:
        self._note_edit()
        if not self._rebuilding:
            self.recipeChanged.emit()

    # -- batch weight -----------------------------------------------------------

    def target_batch_weight_grams(self) -> float:
        unit = self.batch_weight_unit_combo.currentData() or "g"
        return convert(self.batch_weight_spin.value(), unit, "g") or 0.0

    def _on_open_sg_calculator(self) -> None:
        initial = self.target_batch_weight_grams() if self.amount_unit == PERCENT else 0.0
        dialog = SpecificGravityDialog(initial_dry_weight_g=initial, parent=self)
        dialog.exec()

    def _on_batch_from_volume(self) -> None:
        dialog = BatchVolumeDialog(parent=self)
        if dialog.exec() and dialog.batch_weight_g is not None:
            self.set_batch_weight_grams(dialog.batch_weight_g)

    def set_batch_weight_grams(self, grams: float) -> None:
        """Set the batch weight in grams, as the From volume... dialog asks."""
        index = self.batch_weight_unit_combo.findData("g")
        if index >= 0:
            self.batch_weight_unit_combo.setCurrentIndex(index)
        self.batch_weight_spin.setValue(grams)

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
        self._name_table_rows(table)

        self._on_row_changed()

    def _name_table_rows(self, table: QTableWidget) -> None:
        """Give each row's controls a name that says which row they belong to.

        Called after a row is added or removed, so the numbers stay right
        when rows shift up.
        """
        for row in range(table.rowCount()):
            field = table.cellWidget(row, self.COL_MATERIAL)
            field.line_edit.setAccessibleName(f"Material, row {row + 1}")
            field.add_button.setAccessibleName(f"Add new material from row {row + 1}")
            table.cellWidget(row, self.COL_AMOUNT).setAccessibleName(f"Amount, row {row + 1}")
            table.cellWidget(row, self.COL_REMOVE).setAccessibleName(f"Remove row {row + 1}")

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
            self._name_table_rows(table)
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
        self._note_edit()
        if not self._rebuilding:
            self.recipeChanged.emit()

    # -- undo/redo + drafts -----------------------------------------------------

    def _note_edit(self) -> None:
        """An edit happened: schedule the undo snapshot and the draft write.

        Suppressed while a snapshot is being applied, so undoing does not
        record itself as a new edit (which would make redo unreachable).
        """
        if self._rebuilding:
            return
        self._history_timer.start()
        if self._draft_path_provider is not None:
            self._draft_timer.start()

    def current_state_dict(self) -> dict:
        """A complete, JSON-safe description of the editor's current state.

        Typed-but-unresolved material text is included deliberately: undoing
        after half-typing a material name should put the text back, not just
        the resolved rows.
        """
        return {
            "name": self.name_edit.text(),
            "target_cone": self.target_cone_edit.text(),
            "tags": self.tags_edit.text(),
            "notes": self.notes_edit.toPlainText(),
            "amount_unit": self.amount_unit,
            "batch_weight": round(float(self.batch_weight_spin.value()), 6),
            "batch_weight_unit": self.batch_weight_unit_combo.currentData() or "g",
            "dry_material_sg": self.dry_material_sg_edit.text(),
            "rows": [
                {
                    "material_id": row.material_id,
                    "material_name": row.material_name,
                    "amount": round(float(row.amount), 6),
                    "is_addition": bool(row.is_addition),
                }
                for row in self.row_states()
            ],
        }

    def flush_history(self) -> None:
        """Commit any debounced edits as one undo step, immediately.

        Public so the main window (and the tests) can force a snapshot before
        an action that expects the history to be current, without waiting out
        the debounce.
        """
        self._history_timer.stop()
        if self._history.push(self.current_state_dict()):
            self._emit_history_availability()

    def history_depth(self) -> int:
        return self._history.depth

    def can_undo(self) -> bool:
        return self._history.can_undo

    def can_redo(self) -> bool:
        return self._history.can_redo

    def undo(self) -> bool:
        self.flush_history()
        state = self._history.undo()
        if state is None:
            return False
        self._apply_state(state)
        self._emit_history_availability()
        return True

    def redo(self) -> bool:
        # Flushing first is deliberate: if there are pending edits, redo has
        # nothing to go forward to any more, and push() discards that branch.
        self.flush_history()
        state = self._history.redo()
        if state is None:
            return False
        self._apply_state(state)
        self._emit_history_availability()
        return True

    def restore_state(self, state: dict) -> None:
        """Apply a saved snapshot (draft recovery) and make it the newest state."""
        self._apply_state(state)
        self._history.push(self.current_state_dict())
        self._emit_history_availability()

    def _apply_state(self, state: dict) -> None:
        self._rebuilding = True
        try:
            unit = state.get("amount_unit", PERCENT)
            self.unit_combo.setCurrentIndex(0 if unit == PERCENT else 1)
            self.name_edit.setText(str(state.get("name", "")))
            self.target_cone_edit.setText(str(state.get("target_cone", "")))
            self.tags_edit.setText(str(state.get("tags", "")))
            self.notes_edit.setPlainText(str(state.get("notes", "")))
            self.batch_weight_spin.setValue(float(state.get("batch_weight", 1000.0) or 0.0))
            unit_index = self.batch_weight_unit_combo.findData(
                state.get("batch_weight_unit", "g") or "g"
            )
            if unit_index >= 0:
                self.batch_weight_unit_combo.setCurrentIndex(unit_index)
            self.dry_material_sg_edit.setText(str(state.get("dry_material_sg", "") or ""))

            self.base_table.setRowCount(0)
            self.addition_table.setRowCount(0)
            materials_by_id = self._cache.as_dict()
            for row in state.get("rows", []):
                target_table = self.addition_table if row.get("is_addition") else self.base_table
                material = materials_by_id.get(row.get("material_id"))
                self.add_row(target_table, material=material, amount=float(row.get("amount", 0.0) or 0.0))
                if material is None and row.get("material_name"):
                    field = target_table.cellWidget(target_table.rowCount() - 1, self.COL_MATERIAL)
                    if field is not None:
                        field.line_edit.setText(str(row["material_name"]))
                        field.refresh_status()
            self._update_total_labels()
            self._update_weight_columns()
        finally:
            self._rebuilding = False
        # Restored state is the new current state; pushing it is a no-op when
        # it is the same state undo moved away from, which keeps redo intact.
        self.flush_history()
        self._note_edit()
        self.recipeChanged.emit()

    def _reset_history(self) -> None:
        """Restart undo from the current state (a load, a clear, startup)."""
        self._history_timer.stop()
        self._history.reset(self.current_state_dict())
        self._emit_history_availability()

    def _emit_history_availability(self) -> None:
        undo_available = self._history.can_undo
        redo_available = self._history.can_redo
        if undo_available != self._last_undo_available:
            self._last_undo_available = undo_available
            self.undoAvailable.emit(undo_available)
        if redo_available != self._last_redo_available:
            self._last_redo_available = redo_available
            self.redoAvailable.emit(redo_available)

    # -- crash-safe drafts ------------------------------------------------------

    def set_draft_path_provider(self, provider) -> None:
        """Where to write recovery drafts: a zero-argument callable returning a
        Path (or None to disable). Off by default so tests never write files."""
        self._draft_path_provider = provider

    def _draft_path(self) -> Optional[Path]:
        if self._draft_path_provider is None:
            return None
        try:
            value = self._draft_path_provider()
        except Exception:  # a bad provider must not break editing
            return None
        return Path(value) if value else None

    def set_draft_interval_ms(self, interval_ms: int) -> None:
        """Change how long the editor waits before writing its crash-safe draft.

        Owned by the Preferences dialog. A bare editor keeps the built-in
        default, so a test that never touches settings still behaves the same.
        """
        self._draft_timer.setInterval(max(250, int(interval_ms)))

    def flush_draft(self) -> None:
        """Write the recovery draft now, if drafts are enabled."""
        self._draft_timer.stop()
        path = self._draft_path()
        if path is None:
            return
        if self._clean_snapshot is not None and not self.is_modified():
            # Undoing back to the saved state, or editing and reverting, must
            # not leave a recovery draft that would be offered next launch.
            clear_draft(path)
            return
        try:
            write_draft(
                path,
                draft_payload(
                    self.current_state_dict(),
                    self._draft_recipe_id,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
        except OSError:
            # Best effort by design: a failed draft must never interrupt the
            # edit the user is in the middle of.
            pass

    def _clear_draft_file(self) -> None:
        path = self._draft_path()
        if path is not None:
            clear_draft(path)

    @property
    def draft_recipe_id(self) -> Optional[int]:
        return self._draft_recipe_id

    def set_draft_recipe(self, recipe_id: Optional[int]) -> None:
        """Set which saved recipe later drafts belong to (after a first save)."""
        self._draft_recipe_id = recipe_id

    def discard_draft(self) -> None:
        """Drop the recovery draft without changing the editor's contents.

        Used when the user closes and chooses "Don't save", so the next start
        does not offer the edits back.
        """
        self._draft_timer.stop()
        self._clear_draft_file()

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

    def _on_materials_cache_changed(self) -> None:
        """The material library changed; re-check the totals and warnings."""
        self._update_total_labels()

    def _on_analysis_edited(self) -> None:
        """A warning button saved an analysis; refresh the chemistry too."""
        self._update_total_labels()
        self.recipeChanged.emit()

    def _update_total_labels(self) -> None:
        rows = self.row_states()
        base_total = base_total_amount(rows)
        addition_total = addition_total_amount(rows)
        combined_total = total_amount(rows)

        missing_materials = unanalysed_materials(rows, self._cache.as_dict())
        missing = [m.name for m in missing_materials]
        if missing:
            self.analysis_warning_label.setText(missing_analysis_warning(missing))
        self.analysis_warning_label.setVisible(bool(missing))
        self.analysis_fix_bar.set_materials(missing_materials)

        off_total = off_total_materials(rows, self._cache.as_dict())
        if off_total:
            self.total_warning_label.setText(analysis_total_warning(off_total))
        self.total_warning_label.setVisible(bool(off_total))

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

    def clear(self, amount_unit: str = PERCENT) -> None:
        self._draft_recipe_id = None
        self.base_table.setRowCount(0)
        self.addition_table.setRowCount(0)
        self.name_edit.clear()
        self.target_cone_edit.clear()
        self.notes_edit.clear()
        self.tags_edit.clear()
        unit_index = self.unit_combo.findData(amount_unit)
        self.unit_combo.setCurrentIndex(unit_index if unit_index >= 0 else 0)
        self.batch_weight_spin.setValue(1000.0)
        self.batch_weight_unit_combo.setCurrentIndex(self.batch_weight_unit_combo.findData("g"))
        self.dry_material_sg_edit.clear()
        self.add_row(self.base_table)
        self.mark_clean()
        self._reset_history()

    def load_recipe(self, recipe: Recipe) -> None:
        self._draft_recipe_id = recipe.id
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
        self.dry_material_sg_edit.setText(
            "" if recipe.dry_material_sg is None else f"{recipe.dry_material_sg:g}"
        )

        if not recipe.items:
            self.add_row(self.base_table)
        else:
            materials_by_id = self._cache.as_dict()
            for item in recipe.items:
                material = materials_by_id.get(item.material_id)
                target_table = self.addition_table if item.is_addition else self.base_table
                self.add_row(target_table, material=material, amount=item.amount)
        self.mark_clean()
        # Loading is not an undoable action: history restarts from the loaded
        # recipe so Ctrl+Z can never pull another recipe's rows in.
        self._reset_history()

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

    def dry_material_sg_value(self) -> Optional[float]:
        """The dry-material SG typed on the form, or None when blank."""
        text = self.dry_material_sg_edit.text().strip()
        if not text:
            return None
        value = float(text)
        if not MIN_DRY_MATERIAL_SG <= value <= MAX_DRY_MATERIAL_SG:
            raise ValueError(text)
        return value

    def validate_for_save(self) -> list[str]:
        errors = []
        if not self.name_edit.text().strip():
            errors.append("Recipe name is required.")
        try:
            self.dry_material_sg_value()
        except ValueError:
            errors.append(
                f"Dry material SG must be a number from {MIN_DRY_MATERIAL_SG:g} "
                f"to {MAX_DRY_MATERIAL_SG:g}, or blank for the average "
                f"{DEFAULT_DRY_MATERIAL_SG:g}."
            )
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
            self.dry_material_sg_edit.text().strip(),
            tuple(
                (row.material_id, row.material_name.strip(), round(row.amount, 6), row.is_addition)
                for row in self.row_states()
            ),
        )

    def mark_clean(self) -> None:
        """Record the current state as saved (or as loaded).

        The undo history is deliberately NOT reset here: after saving, Ctrl+Z
        should still be able to walk back through the edits that led to the
        saved state. The recovery draft, however, is no longer needed, so it is
        deleted (drafts exist only for work that has not reached the database).
        """
        self._clean_snapshot = self._state_snapshot()
        self._draft_timer.stop()
        self._clear_draft_file()

    def is_modified(self) -> bool:
        """True when the editor holds changes a save would write.

        Compared against a snapshot rather than a flag flipped by
        recipeChanged, so typing something and then undoing it (or
        programmatically reloading the same recipe) reads as unmodified
        again -- and so merely focusing a row is not mistaken for an edit.
        """
        return self._clean_snapshot is not None and self._state_snapshot() != self._clean_snapshot

    def saved_tags(self) -> Optional[str]:
        """The tags in the last loaded or saved snapshot, or None before one."""
        if self._clean_snapshot is None:
            return None
        return self._clean_snapshot[2]

    def sync_saved_tags(self, tags: str) -> None:
        """Show tags written elsewhere without dropping other unsaved edits."""
        value = str(tags or "")
        self.tags_edit.blockSignals(True)
        self.tags_edit.setText(value)
        self.tags_edit.blockSignals(False)
        if self._clean_snapshot is not None:
            snapshot = list(self._clean_snapshot)
            snapshot[2] = value.strip()
            self._clean_snapshot = tuple(snapshot)

    def confirm_and_get_errors(self) -> Optional[list[str]]:
        """Convenience for the save button: returns None if valid,
        otherwise shows a message box and returns the error list."""
        errors = self.validate_for_save()
        if errors:
            QMessageBox.warning(self, "Can't save recipe", "\n".join(f"• {e}" for e in errors))
            return errors
        return None
