"""
Solve a recipe from a target UMF (unity molecular formula).

The solver itself already lives in `core.chemistry.solver` and is covered by
`tests/verify_phase2.py`; this dialog is the missing way to use it from the
app. Enter a target formula, choose the material pool (the whole library or
only what is in stock), solve, and save the result as a normal percent-basis
recipe.

The dialog owns only controls and presentation. Every number comes from the
existing solver, so the result here cannot disagree with the tested engine.
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.chemistry.solver import KNAO, SolverResult, solve_formulation
from core.models import (
    Recipe,
    RecipeItem,
    add_recipe,
    get_material_by_name,
    list_inventory,
    list_materials,
)
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

# The oxides a potter normally sets in a target formula. "Add oxide" lets a
# user enter any other symbol the engine knows.
COMMON_OXIDES = (
    "SiO2",
    "Al2O3",
    "B2O3",
    "CaO",
    "MgO",
    KNAO,
    "K2O",
    "Na2O",
    "Li2O",
    "ZnO",
    "BaO",
    "SrO",
    "TiO2",
    "Fe2O3",
)


def _format_value(value: float) -> str:
    """A compact, exact-enough UMF value for an editable cell."""
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


class TargetSolverDialog(ScreenFittingDialog):
    """Solve for a recipe that best matches entered UMF oxide targets."""

    recipe_saved = Signal(int)  # new recipe id

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        self._result: Optional[SolverResult] = None
        self._material_by_name: dict[str, object] = {}
        self.saved_recipe_id: Optional[int] = None

        self.setWindowTitle("Solve a recipe from a target UMF")
        self.resize(780, 740)

        title = QLabel(
            "<b>Enter the target formula</b> in UMF (fluxes sum to 1.0). "
            "Blank or zero rows are ignored.",
            self,
        )
        title.setWordWrap(True)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("Name for the new recipe")
        self.name_edit.setAccessibleName("New recipe name")
        self.cone_edit = QLineEdit(self)
        self.cone_edit.setPlaceholderText("e.g. 6")
        self.cone_edit.setAccessibleName("Target cone")

        header = QFormLayout()
        header.addRow("Recipe name", self.name_edit)
        header.addRow("Target cone", self.cone_edit)

        # -- target table -------------------------------------------------
        self.target_table = QTableWidget(0, 2, self)
        self.target_table.setHorizontalHeaderLabels(["Oxide", "Target UMF"])
        self.target_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.target_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.target_table.verticalHeader().setVisible(False)
        self.target_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.target_table.setAccessibleName("Target formula oxides")
        self.target_table.setAccessibleDescription(
            "Oxide symbol and its target UMF value. Blank values are ignored."
        )
        self.target_table.setMinimumHeight(220)
        for oxide in COMMON_OXIDES:
            self.add_target_row(oxide)

        self.add_row_button = QPushButton("Add oxide", self)
        self.add_row_button.clicked.connect(lambda: self.add_target_row(""))
        self.remove_row_button = QPushButton("Remove row", self)
        self.remove_row_button.clicked.connect(self._remove_current_row)
        row_buttons = QHBoxLayout()
        row_buttons.addWidget(self.add_row_button)
        row_buttons.addWidget(self.remove_row_button)
        row_buttons.addStretch(1)

        target_box = QGroupBox("Target formula (UMF)", self)
        target_layout = QVBoxLayout(target_box)
        target_layout.addWidget(self.target_table)
        target_layout.addLayout(row_buttons)

        # -- pool and solve ----------------------------------------------
        self.inventory_only = QCheckBox("Use only materials in my inventory", self)
        self.inventory_only.setToolTip(
            "Leave this off to solve with every material in the database."
        )
        self.solve_button = QPushButton("&Solve", self)
        self.solve_button.setDefault(True)
        self.solve_button.clicked.connect(self.solve)

        solve_row = QHBoxLayout()
        solve_row.addWidget(self.inventory_only)
        solve_row.addStretch(1)
        solve_row.addWidget(self.solve_button)

        # -- result ------------------------------------------------------
        self.status_label = QLabel("Enter a target and press Solve.", self)
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName("Solver result summary")
        self.warnings_view = QPlainTextEdit(self)
        self.warnings_view.setReadOnly(True)
        self.warnings_view.setMaximumHeight(110)
        self.warnings_view.setAccessibleName("Solver warnings")
        self.result_table = QTableWidget(0, 2, self)
        self.result_table.setHorizontalHeaderLabels(["Material", "Solved %"])
        self.result_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.setAccessibleName("Solved recipe")
        self.result_table.setAccessibleDescription(
            "Material name and its weight percentage in the solved recipe."
        )
        compact_table(self.result_table, fit_columns=(1,), stretch_columns=(0,))
        self.result_table.setMinimumHeight(160)
        tooltip_cells(self.result_table)

        result_box = QGroupBox("Solved recipe", self)
        result_layout = QVBoxLayout(result_box)
        result_layout.addWidget(self.status_label)
        result_layout.addWidget(self.warnings_view)
        result_layout.addWidget(self.result_table)

        # -- actions -----------------------------------------------------
        self.save_button = QPushButton("&Save as recipe", self)
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_as_recipe)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        actions.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(header)
        layout.addWidget(target_box)
        layout.addLayout(solve_row)
        layout.addWidget(result_box, 1)
        layout.addLayout(actions)

    @property
    def solved_result(self):
        """The last solver result, or None (read-only for callers)."""
        return self._result

    # -- target rows ------------------------------------------------------
    def add_target_row(self, oxide: str = "", value: Optional[float] = None) -> int:
        """Append one editable oxide row and return its index."""
        row = self.target_table.rowCount()
        self.target_table.insertRow(row)
        self.target_table.setItem(row, 0, QTableWidgetItem(oxide))
        self.target_table.setItem(
            row, 1, QTableWidgetItem("" if value is None else _format_value(value))
        )
        return row

    def _remove_current_row(self) -> None:
        row = self.target_table.currentRow()
        if row < 0 and self.target_table.rowCount():
            row = self.target_table.rowCount() - 1
        if row >= 0:
            self.target_table.removeRow(row)

    def read_targets(self) -> tuple[dict[str, float], list[str]]:
        """The entered formula, plus plain-language input errors."""
        targets: dict[str, float] = {}
        seen_oxides: set[str] = set()
        errors: list[str] = []
        for row in range(self.target_table.rowCount()):
            oxide_item = self.target_table.item(row, 0)
            value_item = self.target_table.item(row, 1)
            oxide = (oxide_item.text() if oxide_item else "").strip()
            text = (value_item.text() if value_item else "").strip()
            if not oxide and not text:
                continue
            if not oxide:
                errors.append(f"Row {row + 1}: enter an oxide symbol or clear the value.")
                continue
            if not text:
                continue  # a named oxide with a blank value is ignored
            try:
                value = float(text)
            except ValueError:
                errors.append(f"Row {row + 1}: {oxide} needs a number, not {text!r}.")
                continue
            if not math.isfinite(value):
                errors.append(f"Row {row + 1}: {oxide} needs a finite number.")
                continue
            if value < 0:
                errors.append(f"Row {row + 1}: {oxide} cannot be negative.")
                continue
            if value == 0:
                continue
            oxide_key = oxide.casefold()
            if oxide_key in seen_oxides:
                errors.append(f"{oxide} appears more than once; keep one row.")
                continue
            seen_oxides.add(oxide_key)
            targets[oxide] = value
        keys = {oxide.casefold() for oxide in targets}
        if KNAO.casefold() in keys and keys & {"k2o", "na2o"}:
            errors.append(
                f"Use {KNAO} alone or K2O and Na2O separately, not both."
            )
        return targets, errors

    # -- material pool ----------------------------------------------------
    def available_materials(self) -> list:
        """Every usable material in the chosen pool, sorted by name."""
        materials = list_materials(self._conn)
        if self.inventory_only.isChecked():
            stock_ids = {item.material_id for item in list_inventory(self._conn)}
            materials = [m for m in materials if m.id in stock_ids]
        return [m for m in materials if m.oxide_analysis]

    # -- solve ------------------------------------------------------------
    def solve(self) -> None:
        self._result = None
        self._material_by_name = {}
        self.save_button.setEnabled(False)
        self.result_table.setRowCount(0)
        self.warnings_view.clear()
        self.status_label.setText("Solving…")

        name = self.name_edit.text().strip()
        targets, errors = self.read_targets()
        if not name:
            errors.insert(0, "Enter a name for the new recipe.")
        if not targets and not errors:
            errors.append("Enter at least one oxide target above zero.")
        if errors:
            self.status_label.setText("Not solved.")
            self.status_label.setStyleSheet("color: #9b1c1c;")
            QMessageBox.warning(self, "Target solver", "\n".join(errors))
            return

        materials = self.available_materials()
        if not materials:
            self.status_label.setText("Not solved: the material pool is empty.")
            self.status_label.setStyleSheet("color: #9b1c1c;")
            QMessageBox.warning(
                self,
                "Target solver",
                "No materials are available. Turn off the inventory-only box, "
                "or add materials to your inventory.",
            )
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.solve_button.setEnabled(False)
        try:
            result = solve_formulation(targets, materials)
        except Exception as exc:  # pragma: no cover - defensive
            self.status_label.setText("The solver failed.")
            self.status_label.setStyleSheet("color: #9b1c1c;")
            QMessageBox.critical(self, "Target solver", f"The solver failed:\n{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.solve_button.setEnabled(True)

        self._result = result
        self._material_by_name = {material.name: material for material in materials}
        self._show_result(result)
        self.save_button.setEnabled(bool(result.success and result.weight_pct))

    def _show_result(self, result: SolverResult) -> None:
        self.result_table.setRowCount(0)
        if not result.success:
            self.status_label.setText(
                "No usable recipe was found. Read the warnings below and try "
                "a smaller or different target."
            )
            self.status_label.setStyleSheet("color: #9b1c1c;")
            self.warnings_view.setPlainText("\n".join(result.warnings))
            return

        score = result.overall_fit_score
        color = "#1a7f37" if score >= 90 else "#b35900" if score >= 70 else "#9b1c1c"
        self.status_label.setText(
            f"Fit score: {score:.1f} / 100 — {len(result.weight_pct)} materials."
        )
        self.status_label.setStyleSheet(f"color: {color}; font-weight: bold;")

        for name, pct in result.weight_pct.items():
            row = self.result_table.rowCount()
            self.result_table.insertRow(row)
            self.result_table.setItem(row, 0, QTableWidgetItem(name))
            item = QTableWidgetItem(f"{pct:.2f}")
            item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.result_table.setItem(row, 1, item)

        notes = list(result.warnings)
        if result.unreachable_oxides:
            notes.insert(
                0,
                "No available material supplies: "
                + ", ".join(sorted(result.unreachable_oxides))
                + ". Those targets cannot be reached.",
            )
        if result.poorly_matched_oxides:
            notes.insert(
                0,
                "Off target by more than 25% on: "
                + ", ".join(sorted(result.poorly_matched_oxides))
                + ".",
            )
        self.warnings_view.setPlainText("\n".join(notes))
        tooltip_cells(self.result_table)

    # -- save -------------------------------------------------------------
    def save_as_recipe(self) -> None:
        if not self._result or not self._result.success or not self._result.weight_pct:
            return

        items: list[RecipeItem] = []
        for name, pct in self._result.weight_pct.items():
            material = self._material_by_name.get(name) or get_material_by_name(
                self._conn, name
            )
            if material is None or material.id is None:
                QMessageBox.critical(
                    self,
                    "Could not save the recipe",
                    f"Material {name!r} is no longer in the library.",
                )
                return
            items.append(
                RecipeItem(
                    id=None,
                    recipe_id=0,
                    material_id=material.id,
                    amount=float(pct),
                    amount_unit="percent",
                    is_addition=False,
                )
            )

        recipe = Recipe(
            id=None,
            name=self.name_edit.text().strip(),
            target_cone=self.cone_edit.text().strip() or None,
            notes=(
                "Solved from a target UMF. Check the fit score and run a test "
                "tile before trusting it."
            ),
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            items=items,
        )
        try:
            recipe_id = add_recipe(self._conn, recipe)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Could not save the recipe",
                f"The recipe was not saved:\n{exc}",
            )
            return

        self.saved_recipe_id = recipe_id
        self.recipe_saved.emit(recipe_id)
        self.accept()
