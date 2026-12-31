"""
Add/Edit Bucket dialog: the recipe, the mix date, the batch size, the
specific gravity and how much is left.

The three numbers are optional and typed as text, because a blank field means
"not recorded" and a spin box would have to invent a zero for that. Blank is
shown as an em dash in the table, never as 0 g or 1.00 SG.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.buckets import Bucket, add_bucket, apply_top_up, bucket_estimate_sg, update_bucket
from core.models import get_recipe, list_recipes, set_recipe_dry_material_sg
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    MAX_DRY_MATERIAL_SG,
    MAX_TARGET_SG,
    MIN_DRY_MATERIAL_SG,
    MIN_TARGET_SG,
    MIN_TOP_UP_G,
    target_sg_limit_note,
    top_up_for_target_sg,
)
from ui.error_reporting import report_write_failure
from ui.settings import AppSettings


def _number(text: str) -> Optional[float]:
    """A typed number, or None for a blank field. A comma is ignored."""
    cleaned = text.strip().replace(",", "")
    if not cleaned:
        return None
    value = float(cleaned)
    if not math.isfinite(value):
        raise ValueError("amounts must be finite numbers")
    return value


def _text_from(value: Optional[float]) -> str:
    return "" if value is None else f"{value:g}"


def _amount(value: float) -> str:
    """A weight or volume for the top-up line: one decimal below 10."""
    return f"{value:,.1f}" if value < 10 else f"{value:,.0f}"


class BucketDialog(QDialog):
    def __init__(
        self,
        conn,
        existing_bucket: Optional[Bucket] = None,
        parent: Optional[QWidget] = None,
        settings: Optional[AppSettings] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._existing = existing_bucket
        self._settings = settings
        self.saved_bucket: Optional[Bucket] = None

        self.setWindowTitle("Edit Bucket" if existing_bucket else "New Bucket")
        self.resize(420, 480)

        self.recipe_combo = QComboBox(self)
        for recipe in list_recipes(conn):
            self.recipe_combo.addItem(recipe.name, recipe.id)
        if existing_bucket is not None and existing_bucket.recipe_id is not None:
            index = self.recipe_combo.findData(existing_bucket.recipe_id)
            if index >= 0:
                self.recipe_combo.setCurrentIndex(index)
        self.recipe_combo.currentIndexChanged.connect(self._on_recipe_changed)

        self.mixed_edit = QLineEdit(
            existing_bucket.mixed_on if existing_bucket else date.today().isoformat(), self
        )
        self.mixed_edit.setPlaceholderText("YYYY-MM-DD")

        self.batch_edit = QLineEdit(
            _text_from(existing_bucket.batch_grams) if existing_bucket else "", self
        )
        self.batch_edit.setPlaceholderText("e.g. 4000 (blank = not recorded)")

        self.sg_edit = QLineEdit(
            _text_from(existing_bucket.specific_gravity) if existing_bucket else "", self
        )
        self.sg_edit.setPlaceholderText("e.g. 1.42 (blank = not measured)")

        self.left_edit = QLineEdit(
            _text_from(existing_bucket.grams_left) if existing_bucket else "", self
        )
        self.left_edit.setPlaceholderText("e.g. 1200 (blank = not measured)")

        initial_target = DEFAULT_TARGET_SG
        if existing_bucket is not None:
            initial_target, _source = bucket_estimate_sg(existing_bucket)
        elif settings is not None:
            initial_target = settings.bucket_target_sg()
        self.target_sg_spin = QDoubleSpinBox(self)
        self.target_sg_spin.setRange(MIN_TARGET_SG, MAX_TARGET_SG)
        self.target_sg_spin.setDecimals(3)
        self.target_sg_spin.setSingleStep(0.01)
        self.target_sg_spin.setValue(initial_target)
        self._target_changed = False
        self._syncing_target = False
        self.target_sg_spin.valueChanged.connect(self._on_target_changed)

        self.dry_material_sg_spin = QDoubleSpinBox(self)
        self.dry_material_sg_spin.setRange(MIN_DRY_MATERIAL_SG, MAX_DRY_MATERIAL_SG)
        self.dry_material_sg_spin.setDecimals(2)
        self.dry_material_sg_spin.setSingleStep(0.05)
        self.dry_material_sg_spin.setValue(self._recipe_dry_sg(self.recipe_combo.currentData()))
        self.dry_material_sg_spin.valueChanged.connect(self._update_topup)

        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(60)
        self.notes_edit.setPlaceholderText("Notes (bucket size, water added, where it lives)")
        if existing_bucket is not None:
            self.notes_edit.setPlainText(existing_bucket.notes)

        self.target_source_label = QLabel(self)
        self.target_source_label.setWordWrap(True)
        self.target_source_label.setStyleSheet("color: #555; font-size: 11px;")
        self.target_source_label.setAccessibleName("Estimate target SG source")
        self.target_source_label.setAccessibleDescription(
            "Explains when the estimate target follows this bucket's recorded SG."
        )
        self.target_source_label.setVisible(False)

        self.topup_label = QLabel(self)
        self.topup_label.setWordWrap(True)
        self.topup_label.setStyleSheet("color: #555; font-size: 11px;")
        self.topup_label.setVisible(False)
        self.sg_edit.textChanged.connect(self._on_sg_changed)
        self.left_edit.textChanged.connect(self._update_topup)

        self.record_button = QPushButton("Record top-up", self)
        self.record_button.setToolTip(
            "Set the SG to the target, add the top-up to the amount left and "
            "notes. Then click Save changes."
        )
        self.record_button.setVisible(False)
        self.record_button.clicked.connect(self._record_topup)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        form = QFormLayout()
        form.addRow("Recipe *", self.recipe_combo)
        form.addRow("Mixed on", self.mixed_edit)
        form.addRow("Batch (g)", self.batch_edit)
        form.addRow("Specific gravity", self.sg_edit)
        form.addRow("Amount left (g)", self.left_edit)
        form.addRow("Target specific gravity", self.target_sg_spin)
        form.addRow("", self.target_source_label)
        form.addRow("Dry material SG (advanced)", self.dry_material_sg_spin)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        if existing_bucket is not None:
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save changes")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.topup_label)
        layout.addWidget(self.record_button)
        layout.addWidget(QLabel("Notes", self))
        layout.addWidget(self.notes_edit)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)
        self._update_target_source_label()
        self._update_topup()

    def _recipe_dry_sg(self, recipe_id) -> float:
        """The dry-material SG saved for this recipe, or the average default."""
        if recipe_id is not None:
            recipe = get_recipe(self._conn, recipe_id)
            if recipe is not None and recipe.dry_material_sg is not None:
                return recipe.dry_material_sg
        return DEFAULT_DRY_MATERIAL_SG

    def _save_recipe_dry_sg(self, recipe_id) -> None:
        """Write the dry-material SG on the recipe only when it changed."""
        if recipe_id is None:
            return
        chosen = self.dry_material_sg_spin.value()
        if abs(chosen - self._recipe_dry_sg(recipe_id)) < 1e-9:
            return
        set_recipe_dry_material_sg(self._conn, recipe_id, chosen)

    def _on_recipe_changed(self, *_args) -> None:
        self.dry_material_sg_spin.setValue(self._recipe_dry_sg(self.recipe_combo.currentData()))

    def _on_target_changed(self, *_args) -> None:
        if self._syncing_target:
            return
        self._target_changed = True
        self._update_target_source_label()
        self._update_topup()

    def _on_sg_changed(self, *_args) -> None:
        self._sync_target_to_recorded()
        self._update_target_source_label()
        self._update_topup()

    def _follows_recorded_sg(self) -> bool:
        """True when an old bucket without its own target SG uses its recorded SG."""
        return (
            self._existing is not None
            and self._existing.target_sg is None
            and not self._target_changed
        )

    def _sync_target_to_recorded(self) -> None:
        """Let an old bucket without its own target SG follow its recorded SG."""
        if not self._follows_recorded_sg():
            return
        try:
            sg = _number(self.sg_edit.text())
        except ValueError:
            return
        new_target = sg if sg is not None else DEFAULT_TARGET_SG
        if abs(self.target_sg_spin.value() - new_target) < 1e-12:
            return
        self._syncing_target = True
        try:
            self.target_sg_spin.setValue(new_target)
        finally:
            self._syncing_target = False

    def _update_target_source_label(self) -> None:
        """Say when an old bucket without a target SG uses its recorded SG."""
        if not self._follows_recorded_sg():
            self.target_source_label.setVisible(False)
            return
        try:
            sg = _number(self.sg_edit.text())
        except ValueError:
            self.target_source_label.setText(
                "No target SG of its own: the estimate follows the recorded SG."
            )
        else:
            if sg is not None:
                self.target_source_label.setText(
                    "No target SG of its own: uses the recorded SG "
                    f"{sg:g} as the estimate target."
                )
            else:
                self.target_source_label.setText(
                    "No target SG or recorded SG: uses "
                    f"{DEFAULT_TARGET_SG:g} as the estimate target."
                )
        self.target_source_label.setVisible(True)

    def _hide_topup(self) -> None:
        self.topup_label.setVisible(False)
        self.record_button.setVisible(False)

    def _update_topup(self, *_args) -> None:
        """Say how much dry material or water brings the bucket to the target SG."""
        try:
            sg = _number(self.sg_edit.text())
            left = _number(self.left_edit.text())
        except ValueError:
            self._hide_topup()
            return
        target_sg = self.target_sg_spin.value()
        dry_sg = self.dry_material_sg_spin.value()
        limit_note = target_sg_limit_note(target_sg, dry_sg)
        if limit_note is not None:
            self.topup_label.setText(limit_note)
            self.topup_label.setVisible(True)
            self.record_button.setVisible(False)
            return
        top_up = (
            top_up_for_target_sg(sg, left, target_sg=target_sg, dry_material_sg=dry_sg)
            if sg is not None and left is not None
            else None
        )
        if top_up is None:
            self._hide_topup()
            return
        kind, grams = top_up
        can_record = kind in ("dry", "water") and grams >= MIN_TOP_UP_G
        if can_record:
            amount = _amount(grams)
            details = (
                f"to reach SG {target_sg:g} (dry-material SG {dry_sg:g}). "
                "Confirm with a weighed sample."
            )
            if kind == "dry":
                text = (
                    f"SG is too low: add about {amount} g of dry material "
                    f"to the {_amount(left)} g of slurry {details}"
                )
            else:
                text = (
                    f"SG is too high: add about {amount} g ({amount} mL) of water "
                    f"to the {_amount(left)} g of slurry {details}"
                )
        else:
            # At the target, or so close that the rounded top-up would be 0 g.
            text = f"SG is at the target SG {target_sg:g}; no top-up needed."
        self.topup_label.setText(text)
        self.topup_label.setVisible(True)
        self.record_button.setVisible(can_record)

    def _bucket_from_form(self) -> Bucket:
        """The bucket the form shows now. Raises ValueError for non-numbers."""
        target_sg = self.target_sg_spin.value()
        if (
            self._existing is not None
            and self._existing.target_sg is None
            and not self._target_changed
        ):
            # Keep an old bucket without its own target SG on its recorded SG.
            target_sg = None
        return Bucket(
            id=self._existing.id if self._existing else None,
            recipe_id=self.recipe_combo.currentData(),
            mixed_on=self.mixed_edit.text().strip(),
            batch_grams=_number(self.batch_edit.text()),
            specific_gravity=_number(self.sg_edit.text()),
            grams_left=_number(self.left_edit.text()),
            target_sg=target_sg,
            notes=self.notes_edit.toPlainText().strip(),
        )

    def _record_topup(self) -> None:
        """Apply the suggested top-up to the form: new SG, amount left and note."""
        self.error_label.setVisible(False)
        try:
            bucket = self._bucket_from_form()
        except ValueError:
            self._show_error("Amounts and specific gravity must be numbers, without units.")
            return
        try:
            updated = apply_top_up(
                bucket,
                target_sg=self.target_sg_spin.value(),
                dry_material_sg=self.dry_material_sg_spin.value(),
            )
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self.sg_edit.setText(_text_from(updated.specific_gravity))
        self.left_edit.setText(_text_from(updated.grams_left))
        self.notes_edit.setPlainText(updated.notes)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _on_accept(self) -> None:
        self.error_label.setVisible(False)
        try:
            bucket = self._bucket_from_form()
        except ValueError:
            self._show_error("Amounts and specific gravity must be numbers, without units.")
            return

        try:
            if self._existing:
                update_bucket(self._conn, bucket)
            else:
                add_bucket(self._conn, bucket)
            self._save_recipe_dry_sg(bucket.recipe_id)
        except ValueError as exc:
            # A rule about what was typed (an impossible amount, a bad date):
            # show it on the form and leave everything in place.
            self._show_error(str(exc))
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the bucket", exc)
            return

        if self._settings is not None and bucket.target_sg is not None:
            self._settings.set_bucket_target_sg(bucket.target_sg)
            self._settings.sync()
        self.saved_bucket = bucket
        self.accept()
