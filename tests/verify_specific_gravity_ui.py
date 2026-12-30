"""
The specific gravity calculator as a user reaches it: the recipe editor's
"SG Calculator..." button, pressed on a real window.

The formulas have their own suite (verify_specific_gravity). What can go wrong
here is the human path: the button not being wired, the dry batch weight not
following the editor's batch weight and unit, a spin box edited but the answer
not refreshed, or an unachievable mix showing a number instead of saying so.
Each check below presses that button and drives the dialog's own widgets.

Run: python tests/verify_specific_gravity_ui.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

import ui.recipe_editor as recipe_editor_module
from core.database import init_db
from core.seed import seed_materials
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    dry_weight_for_finished_volume,
    dry_weight_for_target_volume,
    water_to_add_for_target_sg,
)
from ui.batch_volume_dialog import BatchVolumeDialog
from ui.main_window import MainWindow
from ui.settings import AppSettings
from ui.specific_gravity_dialog import SpecificGravityDialog

passed: list[str] = []
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def water_label(water: float) -> str:
    """The dialog's own rendering, so the check compares like with like."""
    return f"{water:.1f} g (~{water:.1f} mL)"


class RecordedDialog(SpecificGravityDialog):
    """The real dialog, opened by the real modal exec() and accepted at once."""

    instances: list["RecordedDialog"] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.was_shown = False
        RecordedDialog.instances.append(self)

    def exec(self) -> int:
        # Only exec() is replaced, and it still calls QDialog's own: the
        # editor's button opens this dialog exactly as it does for a user,
        # then a queued accept closes it so the suite is not blocked. The
        # timer also records that exec() really showed it.
        def finish() -> None:
            self.was_shown = self.isVisible()
            self.accept()

        QTimer.singleShot(0, finish)
        return super().exec()


def drive_calculator(window: MainWindow, button: QPushButton) -> None:
    """Press the editor's button and exercise the calculator it opens."""
    dry_weight = 750.0

    button.click()
    opened = RecordedDialog.instances
    if not check(
        "pressing it opens one visible calculator, parented to the editor",
        len(opened) == 1
        and opened[0].was_shown
        and opened[0].parent() is window.editor,
        f"{len(opened)} dialog(s)",
    ):
        return
    dialog = opened[0]

    print("== the dialog a user sees ==")
    tabs = dialog.findChild(QTabWidget)
    titles = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check(
        "it opens on the two tabs a user sees",
        titles == ["Measure SG", "Water for target SG"],
        str(titles),
    )

    print("== the editor's batch weight becomes the starting dry weight ==")
    check(
        "percent mode prefills the editor's edited batch weight",
        abs(dialog.dry_weight_spin.value() - dry_weight) < 1e-9
        and abs(
            dialog.dry_weight_spin.value()
            - window.editor.target_batch_weight_grams()
        )
        < 0.05,
        f"dialog={dialog.dry_weight_spin.value()} "
        f"editor={window.editor.target_batch_weight_grams()}",
    )

    print("== Measure SG: weight over volume ==")
    dialog.volume_spin.setValue(100.0)
    dialog.weight_spin.setValue(145.0)
    check(
        "145 g in 100 mL reads 1.450",
        dialog.measured_sg_label.text() == "1.450",
        dialog.measured_sg_label.text(),
    )
    dialog.weight_spin.setValue(300.0)
    dialog.volume_spin.setValue(200.0)
    check(
        "300 g in 200 mL reads 1.500, so the volume is read too",
        dialog.measured_sg_label.text() == "1.500",
        dialog.measured_sg_label.text(),
    )
    dialog.volume_spin.setValue(0.0)
    check(
        "zero volume shows a dash, not a division",
        dialog.measured_sg_label.text() == "\u2014",
        dialog.measured_sg_label.text(),
    )

    print("== Water for target SG: predictions follow the core model ==")
    thin_water = water_to_add_for_target_sg(
        dry_weight, 1.45, DEFAULT_DRY_MATERIAL_SG
    )
    check(
        "the default 1.45 target predicts the core model's water",
        thin_water is not None
        and dialog.water_result_label.text() == water_label(thin_water),
        dialog.water_result_label.text(),
    )

    dialog.target_sg_spin.setValue(1.50)
    thick_water = water_to_add_for_target_sg(
        dry_weight, 1.50, DEFAULT_DRY_MATERIAL_SG
    )
    check(
        "a thicker target recomputes the label and needs less water",
        thin_water is not None
        and thick_water is not None
        and thick_water < thin_water
        and dialog.water_result_label.text() == water_label(thick_water),
        f"{thin_water} -> {dialog.water_result_label.text()}",
    )

    dialog.target_sg_spin.setValue(1.45)
    dialog.dry_material_sg_spin.setValue(2.6)
    denser_water = water_to_add_for_target_sg(dry_weight, 1.45, 2.6)
    check(
        "changing the dry-material SG recomputes the water",
        denser_water is not None
        and dialog.water_result_label.text() == water_label(denser_water),
        dialog.water_result_label.text(),
    )

    dialog.dry_material_sg_spin.setValue(DEFAULT_DRY_MATERIAL_SG)
    dialog.dry_weight_spin.setValue(0.0)
    check(
        "a zero dry batch says it is not achievable",
        water_to_add_for_target_sg(0.0, 1.45, DEFAULT_DRY_MATERIAL_SG) is None
        and dialog.water_result_label.text().startswith("Not achievable")
        and dialog.water_result_label.text().endswith("see the note below."),
        dialog.water_result_label.text(),
    )
    dialog.dry_weight_spin.setValue(dry_weight)
    dialog.close()

    print("== the editor's mode and unit decide the prefill ==")
    window.editor.unit_combo.setCurrentIndex(
        window.editor.unit_combo.findData("grams")
    )
    button.click()
    opened = RecordedDialog.instances
    grams_dialog = opened[-1] if len(opened) == 2 else None
    check(
        "grams mode opens with no dry-weight prefill",
        grams_dialog is not None and grams_dialog.dry_weight_spin.value() == 0.0,
        f"{len(opened)} dialog(s)",
    )
    if grams_dialog is not None:
        grams_dialog.close()

    window.editor.unit_combo.setCurrentIndex(
        window.editor.unit_combo.findData("percent")
    )
    window.editor.batch_weight_unit_combo.setCurrentIndex(
        window.editor.batch_weight_unit_combo.findData("lb")
    )
    window.editor.batch_weight_spin.setValue(2.0)
    button.click()
    opened = RecordedDialog.instances
    pound_dialog = opened[-1] if len(opened) == 3 else None
    check(
        "a pound batch weight is converted for the prefill",
        pound_dialog is not None
        and abs(pound_dialog.dry_weight_spin.value() - 907.2) < 0.05,
        "no third dialog"
        if pound_dialog is None
        else f"{pound_dialog.dry_weight_spin.value()} g for 2 lb",
    )
    if pound_dialog is not None:
        pound_dialog.close()

    print("== From volume... sets the editor's batch weight ==")
    original_volume_dialog = recipe_editor_module.BatchVolumeDialog

    class RecordedVolumeDialog(BatchVolumeDialog):
        instances: list["RecordedVolumeDialog"] = []

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.was_shown = False
            RecordedVolumeDialog.instances.append(self)

        def exec(self) -> int:
            def finish() -> None:
                self.was_shown = self.isVisible()
                self.volume_spin.setValue(1.0)
                self.unit_combo.setCurrentIndex(self.unit_combo.findData("pint"))
                self.target_sg_spin.setValue(1.45)
                self._on_accept()

            QTimer.singleShot(0, finish)
            return super().exec()

    recipe_editor_module.BatchVolumeDialog = RecordedVolumeDialog
    try:
        volume_buttons = [
            button
            for button in window.editor.findChildren(QPushButton)
            if button.text().startswith("From volume")
        ]
        check(
            "the recipe editor offers one From volume button",
            len(volume_buttons) == 1,
            str([button.text() for button in window.editor.findChildren(QPushButton)]),
        )
        window.editor.unit_combo.setCurrentIndex(window.editor.unit_combo.findData("percent"))
        window.editor.batch_weight_unit_combo.setCurrentIndex(
            window.editor.batch_weight_unit_combo.findData("lb")
        )
        window.editor.batch_weight_spin.setValue(2.0)
        if volume_buttons:
            volume_buttons[0].click()
        opened_volume = RecordedVolumeDialog.instances
        check(
            "pressing it opens one visible dialog parented to the editor",
            len(opened_volume) == 1
            and opened_volume[0].was_shown
            and opened_volume[0].parent() is window.editor,
            f"{len(opened_volume)} dialog(s)",
        )
        expected_pint = dry_weight_for_finished_volume(1.0, "pint", 1.45)
        check(
            "accepting sets the batch weight to the pint's dry weight in grams",
            expected_pint is not None
            and window.editor.batch_weight_unit_combo.currentData() == "g"
            and abs(window.editor.batch_weight_spin.value() - expected_pint) < 0.06,
            f"unit={window.editor.batch_weight_unit_combo.currentData()} "
            f"weight={window.editor.batch_weight_spin.value()} expected={expected_pint}",
        )
        check(
            "the weight columns follow the new batch weight",
            abs(window.editor.target_batch_weight_grams() - expected_pint) < 0.06,
            str(window.editor.target_batch_weight_grams()),
        )
        window.editor.unit_combo.setCurrentIndex(window.editor.unit_combo.findData("grams"))
        check(
            "Grams mode disables the From volume button",
            not window.editor.batch_volume_btn.isEnabled(),
        )
        window.editor.unit_combo.setCurrentIndex(window.editor.unit_combo.findData("percent"))
        check(
            "Percent mode enables it again",
            window.editor.batch_volume_btn.isEnabled(),
        )
    finally:
        recipe_editor_module.BatchVolumeDialog = original_volume_dialog


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_sg_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    conn.close()

    print("== the Batch from Volume dialog ==")
    volume_dialog = BatchVolumeDialog()
    pint_dry = dry_weight_for_finished_volume(1.0, "pint", 1.45)
    pint_water = water_to_add_for_target_sg(pint_dry, 1.45, DEFAULT_DRY_MATERIAL_SG)
    check(
        "it starts on one pint at SG 1.45",
        volume_dialog.unit_combo.currentData() == "pint"
        and volume_dialog.volume_spin.value() == 1.0
        and volume_dialog.target_sg_spin.value() == 1.45,
        f"{volume_dialog.unit_combo.currentData()} {volume_dialog.volume_spin.value()} {volume_dialog.target_sg_spin.value()}",
    )
    check(
        "it shows the dry weight and water for a pint",
        volume_dialog.dry_weight_label.text() == f"{pint_dry:.1f} g"
        and volume_dialog.water_label.text() == water_label(pint_water)
        and "473 mL of finished glaze" in volume_dialog.finished_label.text(),
        f"{volume_dialog.dry_weight_label.text()} / {volume_dialog.water_label.text()} / {volume_dialog.finished_label.text()}",
    )
    volume_dialog.unit_combo.setCurrentIndex(volume_dialog.unit_combo.findData("gallon"))
    check(
        "switching to gallons scales the dry weight by eight",
        volume_dialog.dry_weight_label.text()
        == f"{dry_weight_for_finished_volume(1.0, 'gallon', 1.45):.1f} g",
        volume_dialog.dry_weight_label.text(),
    )
    volume_dialog.unit_combo.setCurrentIndex(volume_dialog.unit_combo.findData("mL"))
    volume_dialog.volume_spin.setValue(1000.0)
    check(
        "mL uses the same model as the triaxial test cups",
        volume_dialog.dry_weight_label.text()
        == f"{dry_weight_for_target_volume(1000.0, 1.45):.1f} g",
        volume_dialog.dry_weight_label.text(),
    )
    volume_dialog.volume_spin.setValue(0.0)
    check(
        "a zero volume shows dashes, not a number",
        volume_dialog.dry_weight_label.text() == "\u2014"
        and volume_dialog.water_label.text() == "\u2014",
        volume_dialog.dry_weight_label.text(),
    )
    volume_dialog._on_accept()
    zero_error_shown = (
        volume_dialog.batch_weight_g is None
        and not volume_dialog.error_label.isHidden()
        and "greater than zero" in volume_dialog.error_label.text()
    )
    volume_dialog.volume_spin.setValue(1.0)
    check(
        "accepting a zero volume keeps the dialog open with a message, cleared on edit",
        zero_error_shown and volume_dialog.error_label.isHidden(),
        volume_dialog.error_label.text(),
    )
    volume_dialog.target_sg_spin.setValue(DEFAULT_DRY_MATERIAL_SG)
    volume_dialog._on_accept()
    check(
        "an unachievable target SG is refused with a message",
        volume_dialog.batch_weight_g is None
        and "between 1.0 and the dry material SG" in volume_dialog.error_label.text(),
        volume_dialog.error_label.text(),
    )
    volume_dialog.target_sg_spin.setValue(1.45)
    volume_dialog._on_accept()
    check(
        "a valid accept returns the dry weight in grams",
        volume_dialog.batch_weight_g is not None
        and abs(volume_dialog.batch_weight_g - dry_weight_for_finished_volume(1.0, "mL", 1.45)) < 1e-9,
        str(volume_dialog.batch_weight_g),
    )
    volume_dialog.close()

    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    original_dialog = recipe_editor_module.SpecificGravityDialog
    recipe_editor_module.SpecificGravityDialog = RecordedDialog

    try:
        print("== the editor's button opens the calculator ==")
        buttons = [
            button
            for button in window.editor.findChildren(QPushButton)
            if button.text().startswith("SG Calculator")
        ]
        check(
            "the recipe editor offers one SG calculator button",
            len(buttons) == 1,
            str([button.text() for button in window.editor.findChildren(QPushButton)]),
        )
        if buttons:
            window.editor.unit_combo.setCurrentIndex(
                window.editor.unit_combo.findData("percent")
            )
            window.editor.batch_weight_spin.setValue(750.0)
            drive_calculator(window, buttons[0])
    finally:
        recipe_editor_module.SpecificGravityDialog = original_dialog
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
