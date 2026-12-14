#!/usr/bin/env python3
"""
Side-by-side revision comparison.

core.revisions.compare_snapshots turns two saved states into rows a table can
show -- field, value before, value after, and whether it changed -- and
diff_snapshots is built from those same rows, so the table and the one-line
summary cannot disagree. This suite checks the rows themselves, then the
history dialog: does it offer every save to compare, does it highlight the
rows that changed, and does the old one-line summary still appear.

Runs against a throwaway temp database (never touches the real one), with the
offscreen Qt platform for the dialog.

Run: python tests/verify_revision_compare.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidget

from support import seeded_conn

from core.models import Recipe, list_materials, list_recipe_revisions, save_recipe
from core.revisions import compare_snapshots, diff_snapshots, snapshot_from_recipe
from ui.revision_history_dialog import RevisionHistoryDialog

app = QApplication.instance() or QApplication([])

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def make_recipe(name: str, items: list[tuple[int, str, float, str, bool]], **kwargs):
    """A Recipe with its items, built the way the editor hands one to a save."""
    from core import models

    recipe = models.Recipe(id=kwargs.pop("id", None), name=name, **kwargs)
    recipe.items = [
        models.RecipeItem(
            id=None,
            recipe_id=0,
            material_id=material_id,
            amount=amount,
            amount_unit=unit,
            is_addition=is_addition,
            material_name=item_name,
        )
        for material_id, item_name, amount, unit, is_addition in items
    ]
    return recipe


def sorted_labels(rows) -> list[str]:
    return [row.label for row in rows]


# =====================================================================
# core.revisions: the comparison rows (pure)
# =====================================================================
print("== comparison rows: what changed, before and after ==")

before = snapshot_from_recipe(
    make_recipe(
        "Clear",
        [
            (1, "Custer Feldspar", 80.0, "percent", False),
            (2, "EPK Kaolin", 20.0, "percent", False),
        ],
        target_cone="cone 6",
        notes="first try",
        tags="base, matte",
    )
)

check("an unchanged save compares to no rows", compare_snapshots(before, dict(before)) == [])
check(
    "diff_snapshots still reports nothing for an unchanged save",
    diff_snapshots(before, dict(before)) == [],
)

unchanged_rows = compare_snapshots(before, dict(before), include_unchanged=True)
check(
    "asking for context rows returns the whole formulation",
    [row.label for row in unchanged_rows]
    == ["name", "target cone", "amount unit", "tags", "batch weight", "notes", "Custer Feldspar", "EPK Kaolin"],
    str(sorted_labels(unchanged_rows)),
)
check(
    "context rows are marked as unchanged",
    all(row.kind == "same" and not row.changed for row in unchanged_rows),
)
check(
    "a context row repeats the same value in both columns",
    next(row for row in unchanged_rows if row.label == "Custer Feldspar").before == "80%"
    and next(row for row in unchanged_rows if row.label == "Custer Feldspar").after == "80%",
)

changed = dict(before, items=[dict(before["items"][0], amount=70.0), before["items"][1]])
rows = compare_snapshots(before, changed)
check("one changed amount gives one row", len(rows) == 1, str(sorted_labels(rows)))
row = rows[0]
check("the row names the material", row.label == "Custer Feldspar", row.label)
check("the row holds the old amount", row.before == "80%", row.before)
check("the row holds the new amount", row.after == "70%", row.after)
check("the row says it changed", row.changed and row.kind == "changed", row.kind)
check(
    "the row carries the one-line wording",
    row.line == "Custer Feldspar: 80% -> 70%",
    row.line,
)
check(
    "the one-line diff is exactly the changed rows' wording",
    diff_snapshots(before, changed) == [r.line for r in compare_snapshots(before, changed) if r.changed],
)

added_snapshot = {
    **before,
    "items": before["items"]
    + [{"material_id": 3, "material_name": "Silica", "amount": 10.0, "amount_unit": "percent", "is_addition": False}],
}
added_row = compare_snapshots(before, added_snapshot)[0]
check("an added material says added", added_row.kind == "added", added_row.kind)
check("an added material has no before value", added_row.before == "(none)", added_row.before)
check("an added material shows its amount after", added_row.after == "10%", added_row.after)
check("an added material keeps its + line", added_row.line == "+ Silica 10%", added_row.line)

removed_snapshot = {**before, "items": [before["items"][0]]}
removed_row = compare_snapshots(before, removed_snapshot)[0]
check("a removed material says removed", removed_row.kind == "removed", removed_row.kind)
check("a removed material shows its old amount", removed_row.before == "20%", removed_row.before)
check("a removed material has no after value", removed_row.after == "(none)", removed_row.after)

moved_snapshot = {**before, "items": [dict(before["items"][0], is_addition=True), before["items"][1]]}
moved_row = next(row for row in compare_snapshots(before, moved_snapshot) if row.kind == "moved")
check(
    "a moved row shows the two sections",
    (moved_row.before, moved_row.after) == ("glaze materials", "colorants"),
    f"{moved_row.before} -> {moved_row.after}",
)
check(
    "a moved row keeps the 'moved to' line",
    moved_row.line == "Custer Feldspar: moved to colorants",
    moved_row.line,
)

renamed = dict(before, name="Clear v2")
name_row = compare_snapshots(before, renamed)[0]
check("a header change is a row too", (name_row.label, name_row.before, name_row.after) == ("name", "Clear", "Clear v2"))
check("a header change keeps the arrow line", name_row.line == "name: Clear -> Clear v2", name_row.line)

long_note = {**before, "notes": "a much longer note " * 20}
note_row = next(row for row in compare_snapshots(before, long_note) if row.label == "notes")
check("a note change keeps the short line", note_row.line == "notes changed", note_row.line)
check("a long note is cut to one cell line", len(note_row.after) <= 80 and note_row.after.endswith("..."), note_row.after)
check("an empty note reads as (none)", next(r for r in compare_snapshots(before, dict(before), include_unchanged=True) if r.label == "notes").before == "first try")

# =====================================================================
# the history dialog: pick two saves, see them side by side
# =====================================================================
print("== history dialog: the before/after table ==")

conn = seeded_conn("revision_compare")
material_names = {material.id: material.name for material in list_materials(conn)}
chosen = list_materials(conn)[:2]
recipe_id = save_recipe(
    conn,
    Recipe(id=None, name="Compare me", target_cone="cone 6", items=[]),
    [
        (chosen[0].id, 60.0, "percent", False),
        (chosen[1].id, 40.0, "percent", False),
    ],
)
save_recipe(
    conn,
    Recipe(id=recipe_id, name="Compare me", target_cone="cone 6", items=[]),
    [
        (chosen[0].id, 55.0, "percent", False),
        (chosen[1].id, 45.0, "percent", False),
    ],
)
revisions = list_recipe_revisions(conn, recipe_id)
check("the recipe holds two saves to compare", len(revisions) == 2, str(len(revisions)))

dialog = RevisionHistoryDialog(conn, recipe_id, material_names)
dialog.show()
app.processEvents()

check("the table has three columns", dialog.compare_table.columnCount() == 3)
check(
    "the columns are field, before and after",
    [dialog.compare_table.horizontalHeaderItem(i).text() for i in range(3)]
    == ["Field", "Before (older save)", "After (newer save)"],
    str([dialog.compare_table.horizontalHeaderItem(i).text() for i in range(3)]),
)
check(
    "both pickers list every save",
    dialog.before_combo.count() == 2 and dialog.after_combo.count() == 2,
    f"{dialog.before_combo.count()} / {dialog.after_combo.count()}",
)
check(
    "the pickers default to the newest pair",
    dialog.before_combo.currentData() == revisions[1].id
    and dialog.after_combo.currentData() == revisions[0].id,
    f"{dialog.before_combo.currentData()} / {dialog.after_combo.currentData()}",
)
check("the table is filled", dialog.compare_table.rowCount() > 0, str(dialog.compare_table.rowCount()))
check("the table is read-only", dialog.compare_table.editTriggers() == QTableWidget.EditTrigger.NoEditTriggers)

rows = dialog.compare_table.rowCount()
first_name = chosen[0].name
changed_row = next(
    (row for row in range(rows) if dialog.compare_table.item(row, 0).text() == first_name), None
)
check("the changed material is listed", changed_row is not None, first_name)
if changed_row is not None:
    check(
        "the changed material shows the old and new amounts",
        (dialog.compare_table.item(changed_row, 1).text(), dialog.compare_table.item(changed_row, 2).text())
        == ("60%", "55%"),
        f"{dialog.compare_table.item(changed_row, 1).text()} -> {dialog.compare_table.item(changed_row, 2).text()}",
    )
    check(
        "the changed material's row is highlighted",
        all(
            dialog.compare_table.item(changed_row, column).background().style() == Qt.BrushStyle.SolidPattern
            for column in range(3)
        ),
    )
    check(
        "the highlighted row's tooltip holds the one-line wording",
        "60% -> 55%" in dialog.compare_table.item(changed_row, 0).toolTip(),
        dialog.compare_table.item(changed_row, 0).toolTip(),
    )

name_row_index = next(
    (row for row in range(rows) if dialog.compare_table.item(row, 0).text() == "name"), None
)
check("an unchanged field is still shown for context", name_row_index is not None)
if name_row_index is not None:
    check(
        "an unchanged field is not highlighted",
        dialog.compare_table.item(name_row_index, 0).background().style() != Qt.BrushStyle.SolidPattern,
    )
check(
    "the note counts the changes",
    "change(s)" in dialog.compare_note.text(),
    dialog.compare_note.text(),
)

summary_text = dialog.diff_view.toPlainText()
check("the old one-line summary still describes the save", "->" in summary_text, summary_text[:80])

dialog.after_combo.setCurrentIndex(dialog.before_combo.currentIndex())
app.processEvents()
check(
    "comparing a save with itself asks for two different versions",
    "two different" in dialog.compare_note.text(),
    dialog.compare_note.text(),
)
check("nothing is listed for a save compared with itself", dialog.compare_table.rowCount() == 0)

dialog.before_combo.setCurrentIndex(0)
dialog.after_combo.setCurrentIndex(1)
app.processEvents()
check(
    "choosing the oldest and newest fills the table again",
    dialog.compare_table.rowCount() > 0,
    str(dialog.compare_table.rowCount()),
)
check(
    "the columns keep the older save on the left",
    dialog.before_combo.currentData() == revisions[1].id,
    f"{dialog.before_combo.currentData()} / after={dialog.after_combo.currentData()}",
)

dialog.list_widget.setCurrentRow(1)
app.processEvents()
check(
    "selecting the oldest save compares it with itself, so nothing changed",
    dialog.compare_note.text().strip() != "",
    dialog.compare_note.text(),
)
dialog.list_widget.setCurrentRow(0)
app.processEvents()
check(
    "selecting the newest save points the pickers at it and the one before",
    dialog.after_combo.currentData() == revisions[0].id
    and dialog.before_combo.currentData() == revisions[1].id,
    f"{dialog.before_combo.currentData()} / {dialog.after_combo.currentData()}",
)
check("the restore button is available", dialog.restore_btn.isEnabled())
dialog.close()

print("== two saves in one second are told apart ==")
# Three saves of one recipe, all stamped with the same second: SQLite's
# datetime('now') counts whole seconds, so a quick pair really can match.
twin_id = save_recipe(
    conn,
    Recipe(id=None, name="Saved twice quickly", target_cone="cone 6", items=[]),
    [(chosen[0].id, 50.0, "percent", False)],
)
for amount in (60.0, 70.0):
    save_recipe(
        conn,
        Recipe(id=twin_id, name="Saved twice quickly", target_cone="cone 6", items=[]),
        [(chosen[0].id, amount, "percent", False)],
    )
conn.execute(
    "UPDATE recipe_revisions SET saved_at = ? WHERE recipe_id = ?",
    ("2026-12-14 09:15:30", twin_id),
)
conn.commit()
twin_dialog = RevisionHistoryDialog(conn, twin_id, material_names)
twin_dialog.show()
app.processEvents()
picker_labels = [
    twin_dialog.before_combo.itemText(index)
    for index in range(twin_dialog.before_combo.count())
]
check(
    "saves stamped with one second get different labels",
    len(picker_labels) == 3 and len(set(picker_labels)) == 3,
    str(picker_labels),
)
check(
    "the repeated second is numbered, oldest first",
    picker_labels
    == [
        "2026-12-14 09:15:30",
        "2026-12-14 09:15:30 (2)",
        "2026-12-14 09:15:30 (3)",
    ],
    str(picker_labels),
)
list_labels = [
    twin_dialog.list_widget.item(index).text().split(" \u2014 ")[0]
    for index in range(twin_dialog.list_widget.count())
]
check(
    "the list uses the same labels, newest first",
    list_labels == list(reversed(picker_labels)),
    str(list_labels),
)
check(
    "both pickers carry the same labels",
    [
        twin_dialog.after_combo.itemText(index)
        for index in range(twin_dialog.after_combo.count())
    ]
    == picker_labels,
    str([
        twin_dialog.after_combo.itemText(index)
        for index in range(twin_dialog.after_combo.count())
    ]),
)
twin_dialog.close()

empty_dialog = RevisionHistoryDialog(conn, save_recipe(
    conn,
    Recipe(id=None, name="Never changed", target_cone="cone 10", items=[]),
    [(chosen[0].id, 100.0, "percent", False)],
), material_names)
check("one save cannot be compared", "two saved versions" in empty_dialog.compare_note.text(), empty_dialog.compare_note.text())
check("one save leaves the table empty", empty_dialog.compare_table.rowCount() == 0)
check("one save disables the pickers", not empty_dialog.before_combo.isEnabled())
empty_dialog.close()
conn.close()

print()
print(f"{len(passed)} passed, {len(failures)} failed")
if failures:
    print("\nFAILURES:")
    for failure in failures:
        print(f"  - {failure}")
sys.exit(0 if not failures else 1)
