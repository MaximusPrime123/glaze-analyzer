"""
Glaze limit formulas: evaluation, storage, the limits dialog, the Chemistry
tab's status row, and the Stull chart's limit rectangle.

Run with the offscreen Qt platform:
    QT_QPA_PLATFORM=offscreen python tests/verify_limits.py

Every database here is a throwaway seeded copy. The settings object is a temp
.ini file, never the user's real registry entry.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.chemistry.limits import (
    BUILTIN_LIMIT_SETS,
    CUSHING_5_6_KEY,
    LimitRange,
    add_limit_set,
    delete_limit_set,
    duplicate_limit_set,
    ensure_builtin_limit_sets,
    evaluate_limits,
    get_limit_set,
    get_limit_set_by_key,
    list_limit_sets,
    normalize_ranges,
    summarize_checks,
    update_limit_set,
)
from core.chemistry.stull import stull_chart_position
from core.chemistry.umf import UMFResult
from core.models import (
    Recipe,
    RecipeItem,
    add_recipe,
    list_materials,
)
from ui.chemistry_panel import ChemistryPanel
from ui.limits_dialog import LimitsDialog
from ui.settings import AppSettings
from ui.stull_chart_widget import StullChartWidget

passed: list[str] = []
failed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failed.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def make_recipe(conn) -> int:
    materials = {material.name: material for material in list_materials(conn)}
    picks = [
        ("Custer Feldspar", 35.0),
        ("Silica", 25.0),
        ("Whiting", 20.0),
        ("EPK Kaolin", 20.0),
    ]
    items = [
        RecipeItem(
            id=None,
            recipe_id=0,
            material_id=materials[name].id,
            amount=amount,
            amount_unit="percent",
        )
        for name, amount in picks
    ]
    return add_recipe(conn, Recipe(id=None, name="Limits test recipe", target_cone="6", items=items))


def check_umf() -> UMFResult:
    return UMFResult(
        flux={"CaO": 0.2, "K2O": 0.1, "Na2O": 0.05},
        r2o3={"Al2O3": 0.3, "B2O3": 0.2},
        ro2={"SiO2": 3.0},
        total_flux_moles=1.0,
    )


def image_bytes(widget) -> bytes:
    image = QImage(widget.size(), QImage.Format.Format_ARGB32)
    image.fill(0)
    widget.render(image)
    return bytes(image.constBits())


app = QApplication.instance() or QApplication([])
conn = seeded_conn("limits")

print("== built-in limit set ==")
ensure_builtin_limit_sets(conn)
count_after_first = len(list_limit_sets(conn))
ensure_builtin_limit_sets(conn)
count_after_second = len(list_limit_sets(conn))
builtin = get_limit_set_by_key(conn, CUSHING_5_6_KEY)
check("the shipped set is inserted", builtin is not None)
check("inserting the shipped set twice does not duplicate it", count_after_first == count_after_second)
check("the shipped set has 11 oxide ranges", builtin is not None and len(builtin.ranges) == 11, str(len(builtin.ranges) if builtin else 0))
check("the shipped set is marked built-in", bool(builtin and builtin.is_builtin))
check("the shipped set names its cone", builtin is not None and builtin.cone == "5-6", builtin.cone if builtin else "")
check("the shipped set uses the combined KNaO bucket", builtin is not None and "KNaO" in builtin.ranges)
check("the shipped set carries its source note", builtin is not None and "Glazy" in builtin.notes)

print("== evaluation: low, in, high, missing ==")
umf = check_umf()
ranges = {
    "CaO": LimitRange(0.05, 0.1),
    "Al2O3": LimitRange(0.1, 0.3),
    "B2O3": LimitRange(0.4, 0.6),
    "KNaO": LimitRange(0.1, 0.2),
    "SiO2": LimitRange(0.0, 1.0),
    "Li2O": LimitRange(0.0, 0.5),
}
checks = evaluate_limits(ranges, umf)
by_oxide = {item.oxide: item for item in checks}
check("CaO above its maximum is 'high'", by_oxide["CaO"].status == "high", by_oxide["CaO"].status)
check("Al2O3 exactly at its maximum is 'in'", by_oxide["Al2O3"].status == "in", by_oxide["Al2O3"].status)
check("B2O3 below its minimum is 'low'", by_oxide["B2O3"].status == "low", by_oxide["B2O3"].status)
check("KNaO combines K2O and Na2O (0.15 is 'in')", by_oxide["KNaO"].status == "in", by_oxide["KNaO"].status)
check("an oxide absent from the recipe is 'missing', not zero", by_oxide["Li2O"].status == "missing", by_oxide["Li2O"].status)
check("a missing oxide has no value", by_oxide["Li2O"].value is None)
check("checks keep the set's display order", [item.oxide for item in checks] == list(ranges))
summary = summarize_checks(checks)
check("summary counts only the measured oxides", "2 of 5 in range" in summary, summary)
check("summary names the out-of-range oxides", "CaO high" in summary and "B2O3 low" in summary, summary)
check("summary names the missing oxide", "Li2O" in summary and "not present" in summary, summary)

print("== range validation ==")
for label, bad_ranges in (
    ("empty ranges", {}),
    ("a negative minimum", {"CaO": LimitRange(-0.1, 0.5)}),
    ("a minimum above the maximum", {"CaO": LimitRange(0.6, 0.2)}),
    ("an unknown oxide", {"Unobtainium": LimitRange(0.0, 1.0)}),
):
    try:
        normalize_ranges(bad_ranges)
        raised = False
        message = ""
    except ValueError as exc:
        raised = True
        message = str(exc)
    check(f"{label} is refused with a plain message", raised and bool(message), message)

print("== CRUD ==")
custom_id = add_limit_set(
    conn,
    "Test set",
    {"CaO": LimitRange(0.0, 1.0), "SiO2": LimitRange(1.0, 4.0)},
    cone="6",
    notes="A test set.",
)
custom = get_limit_set(conn, custom_id)
check("a custom set round-trips", custom is not None and custom.name == "Test set" and len(custom.ranges) == 2)
check("a custom set is not built-in", custom is not None and not custom.is_builtin)
update_limit_set(conn, custom_id, "Test set edited", {"CaO": LimitRange(0.05, 0.5)}, cone="6", notes="Edited.")
edited = get_limit_set(conn, custom_id)
check("a custom set can be renamed and its ranges replaced", edited is not None and edited.name == "Test set edited" and set(edited.ranges) == {"CaO"})
copy_id = duplicate_limit_set(conn, custom_id)
copy = get_limit_set(conn, copy_id)
check("duplicating makes an editable copy", copy is not None and not copy.is_builtin and copy.name.startswith("Test set edited"))
second_copy_id = duplicate_limit_set(conn, custom_id)
second_copy = get_limit_set(conn, second_copy_id)
check(
    "a second duplicate gets a (copy 2) name",
    second_copy is not None and second_copy.name == "Test set edited (copy 2)",
    second_copy.name if second_copy is not None else "None",
)
delete_limit_set(conn, second_copy_id)
check("the duplicate keeps the ranges", copy is not None and copy.ranges == edited.ranges)
update_limit_set(conn, copy_id, "Test set copy", {"CaO": LimitRange(0.1, 0.2)})
check("the duplicate can be edited", get_limit_set(conn, copy_id).name == "Test set copy")
try:
    update_limit_set(conn, builtin.id, "Changed", builtin.ranges)
    builtin_edited = False
except ValueError:
    builtin_edited = True
check("a built-in set refuses edits", builtin_edited)
try:
    delete_limit_set(conn, builtin.id)
    builtin_deleted = True
except ValueError:
    builtin_deleted = False
check("a built-in set refuses deletion", not builtin_deleted)
check("the built-in set survived the attempts", get_limit_set(conn, builtin.id) is not None)
delete_limit_set(conn, copy_id)
check("a custom set can be deleted", get_limit_set(conn, copy_id) is None)

print("== dialog ==")
recipe_id = make_recipe(conn)
dialog = LimitsDialog(conn, recipe_id=recipe_id)
check("the dialog lists the saved sets", dialog.sets_list.count() >= 2, str(dialog.sets_list.count()))
check("the built-in set is selected by default", dialog.current_set_id() == builtin.id, str(dialog.current_set_id()))
check("the built-in editor is read-only", not dialog.save_button.isEnabled())
check("the check table scores every range in the set", dialog.check_table.rowCount() == len(builtin.ranges), str(dialog.check_table.rowCount()))
check("the check hint names the recipe", "Limits test recipe" in dialog.check_hint.text(), dialog.check_hint.text())

dialog.new_set()
dialog.name_edit.setText("Dialog set")
dialog.cone_edit.setText("6")
dialog.add_range("CaO", 0.0, 0.6)
dialog.add_range("SiO2", 1.0, 4.0)
saved = dialog.save_current()
dialog_set = next((item for item in list_limit_sets(conn) if item.name == "Dialog set"), None)
check("the dialog saves a new set", saved and dialog_set is not None)
check("a repeated oxide is not added twice", dialog.add_range("CaO", 0.0, 0.6) is False and dialog.ranges_table.rowCount() == 2)

dialog.select_set(builtin.id)
copy_from_builtin = dialog.duplicate_current()
check("duplicating a built-in creates an editable copy", copy_from_builtin is not None and not get_limit_set(conn, copy_from_builtin).is_builtin)
dialog.select_set(copy_from_builtin)
dialog.name_edit.setText("Dialog copy")
check("the duplicated set can be saved", dialog.save_current())
check("the renamed copy is stored", get_limit_set(conn, copy_from_builtin).name == "Dialog copy")
check("the duplicated set can be deleted", dialog.delete_current(confirm=False))

dialog.select_set(dialog_set.id)
dialog._populate_check()
check("selecting a set refreshes the check table", len(dialog.current_checks()) == 2, str(len(dialog.current_checks())))

print("== chemistry panel ==")
tmp = tempfile.TemporaryDirectory(prefix="glaze_limits_settings_")
settings = AppSettings(QSettings(str(Path(tmp.name) / "settings.ini"), QSettings.Format.IniFormat))
panel = ChemistryPanel(conn, settings=settings)
materials = {material.name: material for material in list_materials(conn)}
items = [
    (materials["Custer Feldspar"], 35.0),
    (materials["Silica"], 25.0),
    (materials["Whiting"], 20.0),
    (materials["EPK Kaolin"], 20.0),
]
panel.update_from_items(items)
check("the panel loaded the limit sets", panel.limits_combo.count() >= 2, str(panel.limits_combo.count()))
check("the panel checks the recipe by default", "in range" in panel.limits_status.text(), panel.limits_status.text())
check("the Stull chart shows the selected set's SiO2/Al2O3 box", panel.stull_chart.has_limit_box)

strict_id = add_limit_set(conn, "Strict test", {"CaO": LimitRange(0.0, 0.001)})
panel._load_limit_sets()
index = panel.limits_combo.findData(strict_id)
panel.limits_combo.setCurrentIndex(index)
check("choosing a set re-checks the recipe", "CaO high" in panel.limits_status.text(), panel.limits_status.text())
check("an out-of-range result is marked", "#b35900" in panel.limits_status.styleSheet(), panel.limits_status.styleSheet())
panel.limits_combo.setCurrentIndex(0)
check("choosing no set clears the check", "No limit set selected." == panel.limits_status.text(), panel.limits_status.text())
check("choosing no set clears the chart box", not panel.stull_chart.has_limit_box)
panel.deleteLater()
tmp.cleanup()

print("== Stull limit rectangle ==")
chart = StullChartWidget()
chart.resize(420, 340)
position = stull_chart_position(check_umf(), target_cone="6")
chart.set_position(position)
before = image_bytes(chart)
chart.set_limit_box((1.5, 4.0), (0.1, 0.3))
after = image_bytes(chart)
check("the chart records the limit box", chart.has_limit_box)
check("the limit box changes what the chart draws", after != before)
chart.clear_limit_box()
cleared = image_bytes(chart)
check("clearing the box removes it", not chart.has_limit_box and cleared == before)
chart.set_limit_box((4.0, 1.5), (0.3, 0.1))
check("reversed bounds are normalized", chart.limit_box() == ((1.5, 4.0), (0.1, 0.3)), str(chart.limit_box()))
chart.deleteLater()

dialog.deleteLater()
conn.close()

print()
print(f"{len(passed)} passed, {len(failed)} failed")
if failed:
    print("\nFAILURES:")
    for name in failed:
        print(f"  - {name}")
sys.exit(0 if not failed else 1)
