"""
"Scale batch to stock" dialog: turn "this is all I have left of X" into a
batch size.

A potter usually decides a batch size first and discovers the shortfall
afterwards. This dialog asks the inverse question -- how big a batch would use
exactly the rest of one material -- and shows the consequence for every other
row before anything changes. The math is in ui.inventory_logic
(scale_to_stock / limiting_stock_plan); this module is presentation only and
writes nothing. The panel that opens it emits the chosen batch weight.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QVBoxLayout,
    QWidget,
)

from ui.inventory_logic import (
    MaterialNeed,
    ScalePlan,
    limiting_stock_plan,
    plan_summary,
    scale_to_stock,
)
from ui.recipe_editor_logic import PERCENT


class ScaleToStockDialog(QDialog):
    """Pick a material, say how much is left, preview the batch it implies."""

    def __init__(
        self,
        needs: list[MaterialNeed],
        inventory_by_material_id: dict,
        batch_weight_g: float,
        amount_unit: str = PERCENT,
        display_unit: str = "g",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._needs = needs
        self._batch_weight_g = batch_weight_g
        self._amount_unit = amount_unit
        self._display_unit = display_unit
        self.chosen_plan: Optional[ScalePlan] = None

        self.setWindowTitle("Scale batch to stock")
        self.resize(520, 420)

        self.limiting_need, self.limiting_plan = limiting_stock_plan(
            needs, inventory_by_material_id, batch_weight_g, amount_unit
        )

        self.material_combo = QComboBox(self)
        for need in needs:
            on_hand = (
                f"{need.on_hand_g:,.0f} g on hand"
                if need.on_hand_g is not None
                else "on-hand unit? can't compare"
            )
            self.material_combo.addItem(f"{need.material_name} — {on_hand}", need.material_id)

        self.use_up_spin = QDoubleSpinBox(self)
        self.use_up_spin.setRange(0.0, 10_000_000.0)
        self.use_up_spin.setDecimals(1)
        self.use_up_spin.setSuffix(" g")

        self.preview_label = QLabel(self)
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet("font-size: 16px; font-weight: bold;")

        self.reason_label = QLabel(self)
        self.reason_label.setWordWrap(True)
        self.reason_label.setStyleSheet("color: #b35900;")
        self.reason_label.setVisible(False)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(
            ["Material", "Needed now", "At new batch", "On hand"]
        )
        header = self.table.horizontalHeader()
        # The material name takes the room; the three weights need only their
        # own width (same split as the blend previews).
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # One line per row: wrapping let resizeRowsToContents() stretch a row to
        # fit a long material name and push the rest of the plan out of view.
        # Single-line cells may elide, so every cell carries its full text as a
        # tooltip (set in _populate_table).
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.hint_label = QLabel(
            "Only percent recipes can be scaled: their quantities are proportional to batch "
            "size. Grams recipes list absolute amounts, so there is nothing to scale.",
            self,
        )
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("color: #666; font-size: 11px;")

        form = QFormLayout()
        form.addRow("Use up all of", self.material_combo)
        form.addRow("Amount left", self.use_up_spin)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Use this batch")
        self.buttons.accepted.connect(self._on_accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.preview_label)
        layout.addWidget(self.reason_label)
        layout.addWidget(self.table)
        layout.addWidget(self.hint_label)
        layout.addWidget(self.buttons)

        self.material_combo.currentIndexChanged.connect(self._on_material_changed)
        self.use_up_spin.valueChanged.connect(self._update_preview)

        self._select_initial_material()
        self._update_preview()

    # -- public (also used by the tests) ---------------------------------------

    @property
    def selected_material_id(self) -> Optional[int]:
        data = self.material_combo.currentData()
        return int(data) if data is not None else None

    def current_plan(self) -> Optional[ScalePlan]:
        material_id = self.selected_material_id
        if material_id is None:
            return None
        return scale_to_stock(
            self._needs,
            material_id,
            self.use_up_spin.value(),
            self._batch_weight_g,
            self._amount_unit,
        )

    def select_material(self, material_id: int) -> None:
        index = self.material_combo.findData(material_id)
        if index >= 0:
            self.material_combo.setCurrentIndex(index)

    # -- internals -------------------------------------------------------------

    def _select_initial_material(self) -> None:
        """Default to whatever limits the current batch, then to anything in stock."""
        candidates = []
        if self.limiting_need is not None:
            candidates.append(self.limiting_need.material_id)
        candidates.extend(
            need.material_id
            for need in sorted(
                self._needs,
                key=lambda n: (-(n.on_hand_g or 0.0), n.material_name.lower()),
            )
        )
        for material_id in candidates:
            index = self.material_combo.findData(material_id)
            if index >= 0:
                self.material_combo.setCurrentIndex(index)
                return

    def _need_for_selected(self) -> Optional[MaterialNeed]:
        material_id = self.selected_material_id
        return next((n for n in self._needs if n.material_id == material_id), None)

    def _on_material_changed(self) -> None:
        need = self._need_for_selected()
        available = need.on_hand_g if need is not None and need.on_hand_g else 0.0
        self.use_up_spin.blockSignals(True)
        self.use_up_spin.setValue(available)
        self.use_up_spin.blockSignals(False)
        self._update_preview()

    def _update_preview(self) -> None:
        plan = self.current_plan()
        self.chosen_plan = plan
        has_plan = plan is not None
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(has_plan)
        self.table.setRowCount(0)
        self.reason_label.setVisible(not has_plan)

        if plan is None:
            self.preview_label.setText("No batch size available")
            self.reason_label.setText(self._refusal_reason())
            return

        self.preview_label.setText(self._plan_text(plan))
        self._populate_table(plan)

    def _refusal_reason(self) -> str:
        if self._amount_unit != PERCENT:
            return "This recipe's amounts are in grams, so its quantities don't scale with batch size."
        need = self._need_for_selected()
        if need is None:
            return "Choose a material that is in the recipe."
        if need.on_hand_g is None:
            return (
                "The on-hand unit for this material isn't one this app can convert "
                "(g, kg, lb, oz) -- fix that in the Inventory screen first."
            )
        if not need.needed_g or need.needed_g <= 0:
            return "This material has no amount in the recipe."
        if self.use_up_spin.value() <= 0:
            return "Enter how much of this material is left."
        return "Nothing to scale."

    def _plan_text(self, plan: ScalePlan) -> str:
        text = f"New batch: {plan.batch_weight_g:,.1f} g"
        converted = plan.batch_weight_in(self._display_unit)
        if converted is not None and self._display_unit != "g":
            text += f"  ({converted:,.2f} {self._display_unit})"
        text += f"  —  {plan.factor:.2f}× the current batch"
        return text

    def _populate_table(self, plan: ScalePlan) -> None:
        self.table.setRowCount(len(plan.scaled))
        for row, scaled in enumerate(plan.scaled):
            need = next((n for n in self._needs if n.material_id == scaled.material_id), None)
            current = need.needed_g if need is not None else 0.0
            self.table.setItem(row, 0, QTableWidgetItem(scaled.material_name))
            self.table.setItem(row, 1, QTableWidgetItem(f"{current:,.1f} g"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{scaled.needed_g:,.1f} g"))
            if scaled.on_hand_g is None:
                on_hand_text, color = "? can't compare", "#b35900"
            else:
                on_hand_text = f"{scaled.on_hand_g:,.1f} g"
                color = "#2e7d32" if scaled.sufficient else "#c62828"
            item = QTableWidgetItem(on_hand_text)
            item.setForeground(QColor(color))
            self.table.setItem(row, 3, item)
        self.table.resizeRowsToContents()
        # Rows are single-line and may elide a long material name, so every
        # cell carries its full text as a tooltip rather than hiding it.
        for row in range(self.table.rowCount()):
            for column in range(self.table.columnCount()):
                cell = self.table.item(row, column)
                if cell is not None:
                    cell.setToolTip(cell.text())

    # -- accept ----------------------------------------------------------------

    def _on_accept(self) -> None:
        plan = self.current_plan()
        if plan is None:
            return  # the button is disabled; this is a guard, not the path
        self.chosen_plan = plan
        self.accept()
