"""
Batch from Volume dialog -- set a recipe's dry batch weight from a finished
glaze volume (mL, US pint, quart or gallon) and a target specific gravity.

Uses the same model as the Specific Gravity window: the finished volume is
solved for the dry material weight, and the water to add is shown beside it.
The assumption (an average dry-material SG of 2.5) is stated on screen, as
in the SG window. OK hands the dry weight back to the recipe editor, which
sets its batch weight to that many grams so the Weight (g) column shows how
much of each material to weigh out.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    TYPICAL_DIPPING_SG_RANGE,
    dry_weight_for_finished_volume,
    volume_to_ml,
    water_to_add_for_target_sg,
)

VOLUME_UNIT_LABELS = (
    ("pint", "pints"),
    ("quart", "quarts"),
    ("gallon", "gallons"),
    ("mL", "mL"),
)


class BatchVolumeDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Batch from Volume")
        self.resize(430, 400)
        self.batch_weight_g: Optional[float] = None

        self.volume_spin = QDoubleSpinBox(self)
        self.volume_spin.setAccessibleName("Finished glaze volume")
        self.volume_spin.setRange(0.0, 100000.0)
        self.volume_spin.setDecimals(2)
        self.volume_spin.setValue(1.0)
        self.volume_spin.valueChanged.connect(self._update_result)

        self.unit_combo = QComboBox(self)
        self.unit_combo.setAccessibleName("Finished glaze volume unit")
        for value, label in VOLUME_UNIT_LABELS:
            self.unit_combo.addItem(label, value)
        volume_row = QHBoxLayout()
        volume_row.addWidget(self.volume_spin, 1)
        volume_row.addWidget(self.unit_combo)

        self.target_sg_spin = QDoubleSpinBox(self)
        self.target_sg_spin.setAccessibleName("Target specific gravity")
        self.target_sg_spin.setRange(1.01, 3.0)
        self.target_sg_spin.setDecimals(3)
        self.target_sg_spin.setSingleStep(0.01)
        self.target_sg_spin.setValue(DEFAULT_TARGET_SG)
        self.target_sg_spin.valueChanged.connect(self._update_result)

        self.dry_material_sg_spin = QDoubleSpinBox(self)
        self.dry_material_sg_spin.setAccessibleName("Dry material specific gravity")
        self.dry_material_sg_spin.setRange(1.5, 4.0)
        self.dry_material_sg_spin.setDecimals(2)
        self.dry_material_sg_spin.setSingleStep(0.05)
        self.dry_material_sg_spin.setValue(DEFAULT_DRY_MATERIAL_SG)
        self.dry_material_sg_spin.valueChanged.connect(self._update_result)

        self.dry_weight_label = QLabel(self)
        self.dry_weight_label.setAccessibleName("Dry batch weight")
        self.dry_weight_label.setStyleSheet("font-weight: bold;")
        self.water_label = QLabel(self)
        self.water_label.setAccessibleName("Water to add")
        self.finished_label = QLabel(self)
        self.finished_label.setWordWrap(True)
        self.finished_label.setStyleSheet("color: #555; font-size: 11px;")
        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        form = QFormLayout()
        form.addRow("Finished glaze volume", volume_row)
        form.addRow("Target specific gravity", self.target_sg_spin)
        form.addRow("Dry material SG (advanced)", self.dry_material_sg_spin)
        form.addRow("Dry batch weight", self.dry_weight_label)
        form.addRow("Water to add", self.water_label)

        lo, hi = TYPICAL_DIPPING_SG_RANGE
        hint = QLabel(
            f"A commonly cited dipping/pouring range is roughly {lo:.2f}-{hi:.2f} SG, "
            "but this varies by glaze and preference -- not a hard rule. \"Dry material "
            "SG\" is a rough average across common glaze materials (default "
            f"{DEFAULT_DRY_MATERIAL_SG:g}; real materials commonly run ~2.5-2.7). "
            "Treat this as a starting prediction and confirm with a weighed sample "
            "once mixed.",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 11px;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Set batch weight")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.finished_label)
        layout.addWidget(hint)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self._on_unit_changed()

    def _on_unit_changed(self, _index: int = 0) -> None:
        self.volume_spin.setSuffix(f" {self.unit_combo.currentText()}")
        self._update_result()

    def _update_result(self, *_args) -> None:
        self.error_label.setVisible(False)
        volume = self.volume_spin.value()
        unit = self.unit_combo.currentData() or "mL"
        target_sg = self.target_sg_spin.value()
        dry_sg = self.dry_material_sg_spin.value()
        ml = volume_to_ml(volume, unit)
        dry = dry_weight_for_finished_volume(volume, unit, target_sg, dry_sg)
        if ml is None or dry is None:
            self.dry_weight_label.setText("—")
            self.water_label.setText("—")
            self.finished_label.setText("")
            return
        water = water_to_add_for_target_sg(dry, target_sg, dry_sg)
        self.dry_weight_label.setText(f"{dry:.1f} g")
        self.water_label.setText(
            f"{water:.1f} g (~{water:.1f} mL)" if water is not None else "—"
        )
        self.finished_label.setText(
            f"That makes {ml:.0f} mL of finished glaze at SG {target_sg:g} "
            f"({ml * target_sg:.1f} g)."
        )

    def _on_accept(self) -> None:
        volume = self.volume_spin.value()
        unit = self.unit_combo.currentData() or "mL"
        target_sg = self.target_sg_spin.value()
        dry_sg = self.dry_material_sg_spin.value()
        dry = dry_weight_for_finished_volume(volume, unit, target_sg, dry_sg)
        if dry is None:
            message = (
                "Enter a finished glaze volume greater than zero."
                if volume <= 0
                else f"Target SG must be between 1.0 and the dry material SG ({dry_sg:g})."
            )
            self.error_label.setText(message)
            self.error_label.setVisible(True)
            return
        self.batch_weight_g = dry
        self.accept()
