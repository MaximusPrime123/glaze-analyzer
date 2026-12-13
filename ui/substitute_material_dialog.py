"""
Substitution preview dialog: pick a material the recipe uses, compare candidate
replacements' chemistry, and apply one as unsaved editor rows.

The dialog never writes to the database. It returns `applied_rows` (a copy of
the rows with the chosen material swapped in, same amount and section) so the
recipe stays in the editor's normal unsaved-changes flow: the potter reviews
the row list, saves if they agree, and the swap lands in the revision history
like any other edit.

Chemistry is computed by core.chemistry.substitution, which runs the same
forward engine as the Chemistry tab -- this dialog only formats what it gets.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.chemistry.substitution import propose_material_substitutions, recipe_materials
from core.models import Material
from ui.recipe_editor_logic import RowState
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

PLACEHOLDER = "\u2014"


def _coe_text(value: Optional[float]) -> str:
    return PLACEHOLDER if value is None else f"{value:.1f}"


def _ratio_text(value: Optional[float]) -> str:
    return PLACEHOLDER if value is None else f"{value:.2f}"


def _cone_text(value: Optional[str]) -> str:
    return PLACEHOLDER if value in (None, "") else f"cone {value}"


def _region_text(value: str) -> str:
    return PLACEHOLDER if value in ("", "undefined") else value.replace("_", " ")


class SubstituteMaterialDialog(ScreenFittingDialog):
    """Compare 1:1 material substitutions for one row of the current recipe."""

    def __init__(
        self,
        conn,
        materials_by_id: dict[int, Material],
        rows: list[RowState],
        replace_material_id: Optional[int] = None,
        amount_unit: str = "percent",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Substitute a material")
        self.resize(980, 520)
        self.conn = conn
        self.materials_by_id = materials_by_id
        self.rows = list(rows)
        self.amount_unit = amount_unit
        self.proposals = []
        self.applied_rows: Optional[list[RowState]] = None

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Swap one material for another at the same weight and see what it does to this "
            "recipe's estimated chemistry. Nothing is saved until you save the recipe.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Replace:", self))
        self.material_combo = QComboBox(self)
        self.material_combo.setMinimumWidth(260)
        self.material_combo.currentIndexChanged.connect(self._refresh_proposals)
        picker_row.addWidget(self.material_combo)
        picker_row.addWidget(QLabel("with any material the recipe doesn't already use.", self))
        picker_row.addStretch(1)
        layout.addLayout(picker_row)

        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels(
            [
                "Candidate",
                "Match",
                "COE before",
                "COE after",
                "Cone",
                "Si:Al",
                "Stull region",
                "Risk",
                "Notes",
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        # The candidate name and the notes take the width and elide; the
        # numeric columns fit their text so a number never hides.
        compact_table(
            self.table,
            fit_columns=(1, 2, 3, 4, 5, 6, 7),
            stretch_columns=(0, 8),
        )
        self.table.itemSelectionChanged.connect(self._update_detail)
        self.table.itemDoubleClicked.connect(lambda _item: self.apply_selected())
        layout.addWidget(self.table, 1)

        self.detail = QLabel("", self)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        self.totals_label = QLabel("", self)
        self.totals_label.setWordWrap(True)
        layout.addWidget(self.totals_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        self.apply_button = QPushButton("Use selected material", self)
        self.apply_button.setDefault(True)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_selected)
        buttons.addWidget(cancel)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

        self._populate_materials(replace_material_id)

    # -- setup / selection -----------------------------------------------------

    def _populate_materials(self, replace_material_id: Optional[int]) -> None:
        targets = recipe_materials(self._items(), self.materials_by_id)
        self.material_combo.blockSignals(True)
        for material, amount, addition in targets:
            suffix = " (addition)" if addition else ""
            self.material_combo.addItem(f"{material.name} \u00b7 {amount:g}{suffix}", material.id)
        self.material_combo.blockSignals(False)

        if replace_material_id is not None:
            index = self.material_combo.findData(replace_material_id)
            if index >= 0:
                self.material_combo.setCurrentIndex(index)
        if self.material_combo.count() == 0:
            self._show_empty("Add at least one material to the recipe before substituting one.")
            return
        self._refresh_proposals()

    def _items(self) -> list[tuple[int, float, str, bool]]:
        return [
            (row.material_id, row.amount, self.amount_unit, row.is_addition)
            for row in self.rows
            if row.material_id is not None
        ]

    def select_replacement(self, material_id: int) -> bool:
        """Choose which recipe material to replace (for tests and callers)."""
        index = self.material_combo.findData(material_id)
        if index < 0:
            return False
        self.material_combo.setCurrentIndex(index)
        return True

    # -- proposals -------------------------------------------------------------

    def _refresh_proposals(self) -> None:
        self.table.setRowCount(0)
        self.proposals = []
        self.apply_button.setEnabled(False)
        self.detail.setText("")
        self.totals_label.setText("")

        replace_id = self.material_combo.currentData()
        if replace_id is None:
            self._show_empty("Choose a material to replace.")
            return

        self.proposals = propose_material_substitutions(
            self._items(),
            replace_id,
            list(self.materials_by_id.values()),
            self.materials_by_id,
        )
        if not self.proposals:
            self._show_empty(
                "No candidates to compare -- every other material is already in the recipe, "
                "or there are no other materials in the library."
            )
            return

        self.table.blockSignals(True)
        self.table.setRowCount(len(self.proposals))
        for row_index, proposal in enumerate(self.proposals):
            notes = " ".join(proposal.notes[:2]) or "Chemistry essentially unchanged."
            cells = [
                proposal.candidate.name,
                f"{proposal.similarity:.2f}",
                _coe_text(proposal.coe_before),
                _coe_text(proposal.coe_after),
                _cone_text(proposal.cone_after),
                _ratio_text(proposal.si_al_after),
                _region_text(proposal.region_after),
                proposal.risk_after,
                notes,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column in (1, 2, 3, 4, 5, 7):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row_index, column, item)
        self.table.blockSignals(False)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
        self.table.selectRow(0)
        self._update_detail()

    def _show_empty(self, message: str) -> None:
        self.detail.setText(message)
        self.apply_button.setEnabled(False)
        self.totals_label.setText("")

    def select_proposal(self, index: int) -> bool:
        if 0 <= index < self.table.rowCount():
            self.table.selectRow(index)
            self._update_detail()
            return True
        return False

    def selected_proposal(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        index = rows[0].row()
        if 0 <= index < len(self.proposals):
            return self.proposals[index]
        return None

    def _update_detail(self) -> None:
        proposal = self.selected_proposal()
        self.apply_button.setEnabled(proposal is not None)
        if proposal is None:
            return
        parts = [f"<b>{proposal.candidate.name}</b> replaces "
                 f"<b>{self.material_combo.currentText().split(' \u00b7 ')[0]}</b>."]
        if proposal.coe_delta is not None:
            parts.append(
                f"COE {proposal.coe_before:.1f} \u2192 {proposal.coe_after:.1f} "
                f"({proposal.coe_delta:+.1f}), cone {_cone_text(proposal.cone_before)} \u2192 "
                f"{_cone_text(proposal.cone_after)}."
            )
        if proposal.notes:
            parts.append(" ".join(proposal.notes))
        self.detail.setText(" ".join(parts))
        self.totals_label.setText(
            f"Recipe total stays {proposal.total_after:g} {self.amount_unit} "
            f"(base {proposal.base_total_after:g}) \u2014 the swap keeps the original amount "
            "rather than renormalizing."
        )

    # -- apply -----------------------------------------------------------------

    def apply_selected(self) -> bool:
        """Accept the selected proposal; returns False when nothing is selected."""
        proposal = self.selected_proposal()
        if proposal is None:
            return False
        swapped: list[RowState] = []
        for row in self.rows:
            if row.material_id is None or row.material_id != self.material_combo.currentData():
                swapped.append(
                    RowState(
                        material_id=row.material_id,
                        material_name=row.material_name,
                        amount=row.amount,
                        is_addition=row.is_addition,
                    )
                )
                continue
            swapped.append(
                RowState(
                    material_id=proposal.candidate.id,
                    material_name=proposal.candidate.name,
                    amount=row.amount,
                    is_addition=row.is_addition,
                )
            )
        self.applied_rows = swapped
        self.accept()
        return True
