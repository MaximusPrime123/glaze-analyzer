"""
Specific gravity calculator dialog: a standalone studio-practice tool
(not tied to a recipe's chemistry -- see core/specific_gravity.py's
docstring) reachable from the recipe editor. Two independent modes,
each its own tab since they take different inputs and answer different
questions:

- "Measure SG": weigh a known volume of already-mixed slurry, get its
  SG directly (weight / volume, since 1 mL water = 1 g).
- "Water for target SG": given a dry batch weight (pre-filled from the
  recipe editor's own batch-weight field when opened from there) and a
  target SG, predicts how much water to mix in.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QFormLayout,
    QDoubleSpinBox,
    QLabel,
    QTabWidget,
    QWidget,
    QDialogButtonBox,
)

from core.specific_gravity import (
    sg_from_weight_volume,
    water_to_add_for_target_sg,
    DEFAULT_DRY_MATERIAL_SG,
    TYPICAL_DIPPING_SG_RANGE,
)


class SpecificGravityDialog(QDialog):
    def __init__(self, initial_dry_weight_g: float = 0.0, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Specific Gravity Calculator")
        self.resize(420, 360)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_measure_tab(), "Measure SG")
        tabs.addTab(self._build_target_tab(initial_dry_weight_g), "Water for target SG")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)

        note = QLabel(
            "Specific gravity here is a studio-mixing helper, not derived "
            "from this recipe's chemistry -- see the water-for-target-SG "
            "tab's own note about the assumption it relies on.",
            self,
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #666; font-size: 11px;")

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(note)
        layout.addWidget(buttons)

    # -- Measure SG tab -----------------------------------------------------------

    def _build_measure_tab(self) -> QWidget:
        tab = QWidget(self)
        self.weight_spin = QDoubleSpinBox(tab)
        self.weight_spin.setRange(0.0, 100000.0)
        self.weight_spin.setDecimals(1)
        self.weight_spin.setSuffix(" g")
        self.weight_spin.valueChanged.connect(self._update_measured_sg)

        self.volume_spin = QDoubleSpinBox(tab)
        self.volume_spin.setRange(0.0, 100000.0)
        self.volume_spin.setDecimals(1)
        self.volume_spin.setSuffix(" mL")
        self.volume_spin.setValue(100.0)
        self.volume_spin.valueChanged.connect(self._update_measured_sg)

        self.measured_sg_label = QLabel(self)
        self.measured_sg_label.setStyleSheet("font-weight: bold;")

        form = QFormLayout()
        form.addRow("Sample weight", self.weight_spin)
        form.addRow("Sample volume", self.volume_spin)
        form.addRow("Specific gravity", self.measured_sg_label)

        hint = QLabel(
            "Fill a known volume (e.g. a 100 mL graduated cylinder, or a "
            "\"pint cup\") with mixed slurry and weigh it -- SG is just "
            "weight over volume, since 1 mL of water weighs 1 g.",
            tab,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 11px;")

        layout = QVBoxLayout(tab)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addStretch(1)
        self._update_measured_sg()
        return tab

    def _update_measured_sg(self) -> None:
        sg = sg_from_weight_volume(self.weight_spin.value(), self.volume_spin.value())
        self.measured_sg_label.setText(f"{sg:.3f}" if sg is not None else "—")

    # -- Water for target SG tab -----------------------------------------------------------

    def _build_target_tab(self, initial_dry_weight_g: float) -> QWidget:
        tab = QWidget(self)
        self.dry_weight_spin = QDoubleSpinBox(tab)
        self.dry_weight_spin.setRange(0.0, 1_000_000.0)
        self.dry_weight_spin.setDecimals(1)
        self.dry_weight_spin.setSuffix(" g")
        self.dry_weight_spin.setValue(initial_dry_weight_g)
        self.dry_weight_spin.valueChanged.connect(self._update_water_target)

        self.target_sg_spin = QDoubleSpinBox(tab)
        self.target_sg_spin.setRange(1.01, 3.0)
        self.target_sg_spin.setDecimals(3)
        self.target_sg_spin.setSingleStep(0.01)
        self.target_sg_spin.setValue(1.45)
        self.target_sg_spin.valueChanged.connect(self._update_water_target)

        self.dry_material_sg_spin = QDoubleSpinBox(tab)
        self.dry_material_sg_spin.setRange(1.5, 4.0)
        self.dry_material_sg_spin.setDecimals(2)
        self.dry_material_sg_spin.setSingleStep(0.05)
        self.dry_material_sg_spin.setValue(DEFAULT_DRY_MATERIAL_SG)
        self.dry_material_sg_spin.valueChanged.connect(self._update_water_target)

        self.water_result_label = QLabel(self)
        self.water_result_label.setStyleSheet("font-weight: bold;")
        self.water_result_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Dry batch weight", self.dry_weight_spin)
        form.addRow("Target specific gravity", self.target_sg_spin)
        form.addRow("Dry material SG (advanced)", self.dry_material_sg_spin)
        form.addRow("Water to add", self.water_result_label)

        lo, hi = TYPICAL_DIPPING_SG_RANGE
        hint = QLabel(
            f"A commonly cited dipping/pouring range is roughly {lo:.2f}-{hi:.2f} "
            "SG, but this varies by application method, glaze, and "
            "preference -- not a hard rule. \"Dry material SG\" is a "
            f"rough average across common glaze materials (default "
            f"{DEFAULT_DRY_MATERIAL_SG:g}, real materials commonly run "
            "~2.5-2.7) -- this app doesn't track a per-material particle "
            "density, so treat this as a starting prediction and confirm "
            "with an actual weighed sample once mixed (the \"Measure SG\" "
            "tab).",
            tab,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 11px;")

        layout = QVBoxLayout(tab)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addStretch(1)
        self._update_water_target()
        return tab

    def _update_water_target(self) -> None:
        water = water_to_add_for_target_sg(
            self.dry_weight_spin.value(),
            self.target_sg_spin.value(),
            self.dry_material_sg_spin.value(),
        )
        if water is None:
            self.water_result_label.setText("Not achievable with these numbers -- see the note below.")
        else:
            self.water_result_label.setText(f"{water:.1f} g (~{water:.1f} mL)")
