"""
Test curves dialog: shrinkage and absorption against cone, for a recipe or
a clay body.

The numbers are the ones already recorded on firing tests; this dialog only
places them. Recipe and clay-body series are kept apart because they answer
different questions: a recipe's own tests show how it behaves on the bodies
it was tried on, a body's tests show how it behaves under every glaze fired
on it.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from core.curves import (
    ABSORPTION,
    RECIPE,
    SHRINKAGE,
    OwnerCurves,
    measured_test_count,
    owners_with_curves,
)
from core.models import list_all_firing_tests, list_clay_bodies
from ui.test_curve_widget import TestCurveWidget


class TestCurvesDialog(QDialog):
    def __init__(self, conn, initial_recipe_id: Optional[int] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Test curves")
        self.resize(760, 400)

        bodies = {body.id: body.name for body in list_clay_bodies(conn)}
        self.owners = owners_with_curves(list_all_firing_tests(conn), bodies)

        self.explanation_label = QLabel(
            "Shrinkage and absorption from your firing tests, placed at the cone "
            "each tile was fired to.",
            self,
        )
        self.explanation_label.setWordWrap(True)
        self.explanation_label.setStyleSheet("color: #555;")

        self.owner_combo = QComboBox(self)
        for owner in self.owners:
            self.owner_combo.addItem(owner.label)
        if initial_recipe_id is not None:
            index = next(
                (
                    position
                    for position, owner in enumerate(self.owners)
                    if owner.kind == RECIPE and owner.owner_id == initial_recipe_id
                ),
                0,
            )
            self.owner_combo.setCurrentIndex(index)
        self.owner_combo.currentIndexChanged.connect(self._refresh)

        self.shrinkage_widget = TestCurveWidget("#1565c0", self)
        self.absorption_widget = TestCurveWidget("#2e7d32", self)

        charts = QHBoxLayout()
        for title, widget in (
            ("<b>Shrinkage %</b> vs cone", self.shrinkage_widget),
            ("<b>Absorption %</b> vs cone", self.absorption_widget),
        ):
            column = QVBoxLayout()
            column.addWidget(QLabel(title, self))
            column.addWidget(widget)
            charts.addLayout(column, 1)

        self.note_label = QLabel(self)
        self.note_label.setStyleSheet("color: #666;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.explanation_label)
        layout.addWidget(self.owner_combo)
        layout.addLayout(charts, 1)
        layout.addWidget(self.note_label)
        layout.addWidget(buttons)

        if not self.owners:
            self.owner_combo.setEnabled(False)
            self.explanation_label.setText(
                "No firing test has a shrinkage or absorption value yet. Add one "
                "on a firing test and it appears here."
            )
        self._refresh()

    def current_owner(self) -> Optional[OwnerCurves]:
        index = self.owner_combo.currentIndex()
        if 0 <= index < len(self.owners):
            return self.owners[index]
        return None

    def _refresh(self) -> None:
        owner = self.current_owner()
        if owner is None:
            self.shrinkage_widget.set_curve(None)
            self.absorption_widget.set_curve(None)
            self.note_label.setText("")
            return

        self.shrinkage_widget.set_curve(owner.curve(SHRINKAGE))
        self.absorption_widget.set_curve(owner.curve(ABSORPTION))

        shown = measured_test_count(owner.curves)
        # Both curves skip the same cone-less tests, so take one curve's count
        # rather than adding them into a double count.
        skipped = max((curve.skipped_no_cone for curve in owner.curves), default=0)
        note = f"{shown} measured test{'s' if shown != 1 else ''}"
        if skipped:
            note += f" \u00b7 {skipped} not shown: no cone recorded"
        self.note_label.setText(note)
