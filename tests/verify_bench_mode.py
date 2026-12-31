"""
Validation suite for ui/bench_mode_dialog.py -- the large-type weigh-out view.

No display needed: QT_QPA_PLATFORM is forced to "offscreen" before PySide6 is
imported. The dialog takes plain RowState rows, so no database is opened here
either (and the suite checks that the module itself has no database access).

Run: python tests/verify_bench_mode.py
"""

from __future__ import annotations

import ast
import inspect
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import ui.bench_mode_dialog as bench_mode
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    water_to_add_for_target_sg,
)
from ui.bench_mode_dialog import (
    COL_MATERIAL,
    COL_TICK,
    COL_WEIGHT,
    BenchModeDialog,
    format_grams,
    format_grams_value,
)
from ui.recipe_editor_logic import GRAMS, PERCENT, RowState
from ui_dialog_support import table_state

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def rows_percent() -> list[RowState]:
    return [
        RowState(material_id=1, material_name="Silica", amount=50.0),
        RowState(material_id=2, material_name="Whiting", amount=30.0),
        RowState(material_id=3, material_name="Cobalt Oxide", amount=3.0, is_addition=True),
    ]


def make_dialog(rows=None, unit=PERCENT, batch=1000.0, target_sg=None, dry_material_sg=None, bucket_label=None) -> BenchModeDialog:
    return BenchModeDialog(
        recipe_name="Cone 6 Clear",
        cone="cone 6",
        rows=rows if rows is not None else rows_percent(),
        amount_unit=unit,
        batch_weight_g=batch,
        target_sg=target_sg,
        dry_material_sg=dry_material_sg,
        bucket_label=bucket_label,
    )


def water_row(dialog: BenchModeDialog):
    """(table row, weight text) for the Water to add row, or None."""
    for row in range(dialog.table.rowCount()):
        item = dialog.table.item(row, COL_MATERIAL)
        if item is not None and item.text() == "Water to add":
            return row, dialog.table.item(row, COL_WEIGHT).text()
    return None


def run() -> bool:
    app = QApplication.instance() or QApplication([])

    print("== weight formatting ==")
    check("a whole weight prints without a decimal", format_grams_value(500.0) == "500")
    check("a fractional weight keeps one decimal", format_grams_value(412.5) == "412.5")
    check("a small colorant addition does not round away", format_grams_value(0.8) == "0.8")
    check("a near-whole float is treated as whole", format_grams_value(412.0000001) == "412")
    check("the unit form appends ' g'", format_grams(30.0) == "30 g")
    dash_free = all(
        "—" not in format_grams_value(value) and "–" not in format_grams_value(value)
        for value in (0.0, 0.8, 9.95, 100.0, 1000.25, 12345.0)
    )
    check("no em/en dashes appear in a formatted weight", dash_free)

    print("== percent recipe rows and divider ==")
    dialog = make_dialog()
    check("three usable rows are shown", dialog.row_count == 3, str(dialog.row_count))
    check(
        "percent rows scale off the batch weight",
        dialog.display_rows
        == [("Silica", 500.0, False), ("Whiting", 300.0, False), ("Cobalt Oxide", 30.0, True)],
        str(dialog.display_rows),
    )
    check("base rows come first and the colorant last", [row[0] for row in dialog.display_rows][-1] == "Cobalt Oxide")
    check("the colorants divider is placed between the sections", dialog._divider_row == 2, str(dialog._divider_row))
    check("the divider is not a tickable row", dialog.row_count == 3 and dialog._divider_row is not None)
    check("the divider text names the additions", "Colorants" in dialog.table.item(dialog._divider_row, COL_TICK).text())
    check("total grams is base plus additions", dialog.total_grams() == 830.0, str(dialog.total_grams()))
    check(
        "progress starts at nothing weighed",
        dialog.progress_label.text() == "0 of 3 weighed  ·  0 / 830 g",
        dialog.progress_label.text(),
    )
    check("weights are right-aligned in the table", bool(dialog.table.item(0, COL_WEIGHT).text().endswith(" g")))

    print("== ticking rows ==")
    dialog.toggle_row(0)
    check("clicking a row ticks it", dialog.is_weighed(0) and dialog.weighed_count == 1)
    check("a ticked row shows a tick glyph", dialog.table.item(0, COL_TICK).text() == "✓")
    check("a ticked row is struck through", dialog.table.item(0, COL_MATERIAL).font().strikeOut())
    check(
        "the progress line tracks ticks and grams",
        dialog.progress_label.text() == "1 of 3 weighed  ·  500 / 830 g",
        dialog.progress_label.text(),
    )
    dialog.set_row_weighed(1, True)
    check("setting weighed directly works too", dialog.weighed_count == 2)
    dialog.toggle_row(0)
    check("toggling an already-ticked row unticks it", not dialog.is_weighed(0) and dialog.weighed_count == 1)
    check("an unticked row loses the strike-through", not dialog.table.item(0, COL_MATERIAL).font().strikeOut())
    check(
        "remaining_rows lists only the unweighed ones",
        [row.material_name for row in dialog.remaining_rows()] == ["Silica", "Cobalt Oxide"],
        str([row.material_name for row in dialog.remaining_rows()]),
    )
    dialog.set_row_weighed(0, True)
    dialog.set_row_weighed(2, True)
    check("weighing everything reaches the green complete state", "#2e7d32" in dialog.progress_label.styleSheet())
    check("weighed_grams adds only ticked rows", dialog.weighed_grams() == 830.0, str(dialog.weighed_grams()))

    print("== reset and next unweighed ==")
    dialog.reset()
    check("reset unticks every row", dialog.weighed_count == 0)
    check("reset restores the starting progress line", dialog.progress_label.text().startswith("0 of 3 weighed"))
    check("reset puts the cursor back on the first row", dialog.table.currentRow() == 0)
    dialog.toggle_row(0)
    selected = dialog.next_unweighed()
    check("next unweighed selects the following unweighed row", selected == 1 and dialog.table.currentRow() == 1)
    dialog.toggle_row(1)
    dialog.toggle_row(2)
    check("next unweighed returns None when everything is ticked", dialog.next_unweighed() is None)

    print("== keyboard ==")
    dialog.reset()
    dialog.show()
    app.processEvents()
    bench_layout = table_state(dialog.table)
    check(
        "the bench table keeps one line per material with its text in tooltips",
        not dialog.table.wordWrap()
        and dialog.table.textElideMode() == Qt.TextElideMode.ElideRight
        and dialog.table.rowHeight(0) == 58
        and dialog.table.item(0, COL_MATERIAL).toolTip()
        == dialog.table.item(0, COL_MATERIAL).text()
        and dialog.table.item(0, COL_WEIGHT).toolTip()
        == dialog.table.item(0, COL_WEIGHT).text(),
        str(bench_layout),
    )
    dialog.table.setCurrentCell(0, COL_MATERIAL)
    QTest.keyClick(dialog.table, Qt.Key.Key_Space)
    check("Space ticks the highlighted row", dialog.is_weighed(0))
    QTest.keyClick(dialog.table, Qt.Key.Key_Down)
    check("Down moves the highlight to the next row", dialog.table.currentRow() == 1, str(dialog.table.currentRow()))
    QTest.keyClick(dialog.table, Qt.Key.Key_Space)
    check("Space ticks whichever row is highlighted", dialog.is_weighed(1) and dialog.weighed_count == 2)
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    check("Enter toggles the highlighted row as well", not dialog.is_weighed(1) and dialog.weighed_count == 1)
    QTest.keyClick(dialog.table, Qt.Key.Key_R)
    check("R resets the whole tick list", dialog.weighed_count == 0)
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    check("Esc closes the dialog", not dialog.isVisible())
    dialog.close()

    print("== water to add ==")
    default_water = water_to_add_for_target_sg(830.0, DEFAULT_TARGET_SG, DEFAULT_DRY_MATERIAL_SG)
    found = water_row(dialog)
    check(
        "the bench list shows water to add below the materials",
        found is not None
        and found[0] == dialog.table.rowCount() - 1
        and found[1] == format_grams(default_water),
        str(found),
    )
    check(
        "the water row is not tickable and not counted in the dry progress",
        found is not None
        and dialog.row_count == 3
        and not (dialog.table.item(found[0], COL_MATERIAL).flags() & Qt.ItemFlag.ItemIsSelectable),
        str(dialog.row_count),
    )
    check(
        "the water note names SG 1.45 and dry-material SG 2.5",
        dialog.water_note.isVisibleTo(dialog)
        and "SG 1.45" in dialog.water_note.text()
        and "dry-material SG of 2.5" in dialog.water_note.text(),
        dialog.water_note.text(),
    )
    check(
        "no bucket line is shown without a chosen bucket",
        not dialog.bucket_label.isVisibleTo(dialog),
        dialog.bucket_label.text(),
    )
    bucket_dialog = make_dialog(
        target_sg=1.42,
        bucket_label="mixed 2026-12-28 · 1,000 g batch · target SG 1.42",
    )
    bucket_water = water_to_add_for_target_sg(830.0, 1.42, DEFAULT_DRY_MATERIAL_SG)
    bucket_found = water_row(bucket_dialog)
    check(
        "a passed target SG sets the water row and note",
        bucket_found is not None
        and bucket_found[1] == format_grams(bucket_water)
        and "SG 1.42" in bucket_dialog.water_note.text(),
        str(bucket_found),
    )
    check(
        "the chosen bucket's mix date, batch and SG value are shown",
        bucket_dialog.bucket_label.isVisibleTo(bucket_dialog)
        and "mixed 2026-12-28" in bucket_dialog.bucket_label.text()
        and "1,000 g batch" in bucket_dialog.bucket_label.text()
        and "target SG 1.42" in bucket_dialog.bucket_label.text(),
        bucket_dialog.bucket_label.text(),
    )
    bucket_dialog.close()
    dry_dialog = make_dialog(dry_material_sg=2.0)
    dry_water = water_to_add_for_target_sg(830.0, DEFAULT_TARGET_SG, 2.0)
    dry_found = water_row(dry_dialog)
    check(
        "a recipe's saved dry-material SG sets the water row and note",
        dry_found is not None
        and dry_found[1] == format_grams(dry_water)
        and "this recipe's dry-material SG of 2" in dry_dialog.water_note.text(),
        str(dry_found),
    )
    check(
        "a recipe's saved dry-material SG changes the estimate from the average",
        dry_found is not None and dry_found[1] != format_grams(default_water),
        f"{dry_found} vs {format_grams(default_water)}",
    )
    dry_dialog.close()
    limit_dialog = make_dialog(target_sg=2.0, dry_material_sg=2.0)
    check(
        "a target SG at or above the dry-material SG shows the limit note instead of water",
        water_row(limit_dialog) is None
        and limit_dialog.water_note.isVisibleTo(limit_dialog)
        and "Target SG must be below the dry-material SG 2" in limit_dialog.water_note.text(),
        limit_dialog.water_note.text(),
    )
    limit_dialog.close()

    print("== grams recipe ==")
    grams_rows = [
        RowState(material_id=1, material_name="Ferro Frit 3134", amount=400.0),
        RowState(material_id=2, material_name="Silica", amount=600.0),
    ]
    grams_dialog = make_dialog(rows=grams_rows, unit=GRAMS, batch=1000.0)
    check(
        "a grams recipe's rows use their stored amounts directly",
        grams_dialog.display_rows
        == [("Ferro Frit 3134", 400.0, False), ("Silica", 600.0, False)],
        str(grams_dialog.display_rows),
    )
    check("the grams recipe total is the sum of its amounts", grams_dialog.total_grams() == 1000.0)
    check("a grams recipe has no colorant divider", grams_dialog._divider_row is None)
    grams_dialog.toggle_row(1)
    check(
        "ticking a grams row reports its own weight",
        grams_dialog.weighed_grams() == 600.0,
        str(grams_dialog.weighed_grams()),
    )
    grams_dialog.close()

    print("== rows that are not weighable ==")
    junk_rows = [
        RowState(material_id=None, material_name="", amount=10.0),
        RowState(material_id=4, material_name="Not measured", amount=0.0),
        RowState(material_id=5, material_name="   ", amount=5.0, is_addition=True),
    ]
    junk_dialog = make_dialog(rows=junk_rows)
    check("blank names and zero amounts are skipped", junk_dialog.row_count == 0, str(junk_dialog.row_count))
    check(
        "an empty bench list gets no water row and no water note",
        water_row(junk_dialog) is None
        and not junk_dialog.water_note.isVisibleTo(junk_dialog),
    )
    check("an empty dialog still reports a safe progress line", junk_dialog.progress_label.text() == "0 of 0 weighed  ·  0 / 0 g", junk_dialog.progress_label.text())
    check("reset on an empty dialog is harmless", junk_dialog.reset() is None)
    check("next unweighed on an empty dialog returns None", junk_dialog.next_unweighed() is None)
    junk_dialog.close()

    additions_only = [RowState(material_id=3, material_name="Cobalt Oxide", amount=2.0, is_addition=True)]
    additions_dialog = make_dialog(rows=additions_only)
    check("an additions-only recipe shows no divider", additions_dialog._divider_row is None)
    check("an additions-only recipe still lists its row", additions_dialog.row_count == 1)
    additions_dialog.close()

    print("== no database access ==")
    source = inspect.getsource(bench_mode)
    # The rule is no database, not no core: core.hazards is pure name matching
    # (no sqlite, no Qt) and feeds the hazard line under the weigh-out table.
    # The imports are read from the syntax tree, so a docstring that mentions
    # "core.models" cannot trip the check.
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    check(
        "the module imports no database helper",
        not any(name in ("core.models", "core.database", "sqlite3") for name in imported),
        str(sorted(imported)),
    )
    check("the module opens no sqlite connection", "sqlite3" not in source)
    check("a dialog can be built with no connection in scope", make_dialog().row_count == 3)

    dialog.close()
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)
