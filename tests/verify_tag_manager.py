"""
Validation suite for the tag manager (ui/tag_manager_dialog.py) and the bulk
tag helpers it drives in core.models.

Covers tag counts, renaming across every recipe (including a merge when the
target tag already exists), deleting a tag, adding/removing a tag on a checked
selection, refusal paths, and the dialog's offscreen state and signals.

Run: python tests/verify_tag_manager.py   (offscreen Qt; throwaway databases)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.models import (
    Recipe,
    all_tags,
    apply_tag,
    get_material_by_name,
    get_recipe,
    list_recipes,
    normalize_tags,
    remove_tag,
    remove_tag_from_recipes,
    rename_tag,
    save_recipe,
    split_tags,
    tag_counts,
)
from core.undo_journal import list_undo_points, restore_point, undo_last
from ui.tag_manager_dialog import COL_COUNT, COL_TAG, EMPTY_TAGS_TEXT, TagManagerDialog
from ui_dialog_support import table_state

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_recipe(conn, name: str, tags: str = "") -> int:
    silica = get_material_by_name(conn, "Silica")
    kaolin = get_material_by_name(conn, "EPK Kaolin")
    return save_recipe(
        conn,
        Recipe(id=None, name=name, target_cone="cone 6", tags=tags, amount_unit="percent"),
        [(silica.id, 50.0, "percent", False), (kaolin.id, 50.0, "percent", False)],
    )


def tag_row(dialog: TagManagerDialog, tag: str) -> int:
    for row in range(dialog.tag_table.rowCount()):
        item = dialog.tag_table.item(row, COL_TAG)
        if item is not None and item.text() == tag:
            return row
    raise AssertionError(f"{tag!r} is not in the tag table")


def run() -> None:
    app = QApplication.instance() or QApplication([])

    conn = seeded_conn("tag_manager")
    first = make_recipe(conn, "Cone 6 Clear", "base, food safe")
    second = make_recipe(conn, "Matte Base", "base")
    third = make_recipe(conn, "Shino Test", "test")

    print("== counts ==")
    check("tag_counts counts each tag per recipe", tag_counts(conn) == {"base": 2, "food safe": 1, "test": 1}, str(tag_counts(conn)))
    check("all_tags is ordered by use", all_tags(conn)[0] == "base", str(all_tags(conn)))
    check("split_tags reads the stored field", split_tags("base, food safe") == ["base", "food safe"])
    check("normalize_tags lower-cases, trims and de-duplicates", normalize_tags(" A, a , B ") == "a,b")

    print("== rename across recipes ==")
    changed = rename_tag(conn, "base", "foundation")
    check("rename touches every recipe carrying the tag", changed == 2, str(changed))
    check("the old tag is gone everywhere", "base" not in tag_counts(conn))
    check("both recipes now carry the new tag", tag_counts(conn).get("foundation") == 2)

    changed = rename_tag(conn, "foundation", "food safe")
    check("renaming onto an existing tag merges the two", changed == 2, str(changed))
    check("the merged tag is stored once per recipe", split_tags(get_recipe(conn, first).tags).count("food safe") == 1, get_recipe(conn, first).tags)
    # The third recipe never carried "base", so the merge covers the two that did.
    check("the merged count covers both renamed recipes", tag_counts(conn).get("food safe") == 2, str(tag_counts(conn)))
    check("no empty tag is left behind", "" not in tag_counts(conn))

    refused_empty = False
    try:
        rename_tag(conn, "food safe", "  ")
    except ValueError:
        refused_empty = True
    check("an empty rename is refused", refused_empty)
    refused_comma = False
    try:
        rename_tag(conn, "food safe", "a,b")
    except ValueError:
        refused_comma = True
    check("a comma in a tag name is refused", refused_comma)

    print("== bulk add and remove ==")
    added = apply_tag(conn, [first, second], "cone6")
    check("apply_tag adds to the selected recipes only", added == 2)
    check("the unselected recipe did not get the tag", "cone6" not in split_tags(get_recipe(conn, third).tags))
    check("re-applying the same tag changes nothing", apply_tag(conn, [first, second], "cone6") == 0)
    check(
        "a tag already on one recipe is skipped, the other still gets it",
        apply_tag(conn, [first, third], "cone6") == 1,
    )

    removed = remove_tag_from_recipes(conn, [first], "cone6")
    check("remove_tag_from_recipes removes it from one recipe", removed == 1)
    check("the other recipe keeps the tag", "cone6" in split_tags(get_recipe(conn, second).tags))
    check("removing a tag a recipe does not have is a no-op", remove_tag_from_recipes(conn, [first], "cone6") == 0)

    removed = remove_tag(conn, "test")
    check("remove_tag drops it from every recipe", removed == 1)
    check("the tag count drops to the remaining tags", "test" not in tag_counts(conn))

    print("== dialog: loading ==")
    dialog = TagManagerDialog(conn)
    counts = tag_counts(conn)
    check("one table row per tag", dialog.tag_table.rowCount() == len(counts), str(dialog.tag_table.rowCount()))
    row = tag_row(dialog, "food safe")
    check("the tag name is shown", dialog.tag_table.item(row, COL_TAG).text() == "food safe")
    check("its recipe count is shown", dialog.tag_table.item(row, COL_COUNT).text() == str(counts["food safe"]))
    check("every saved recipe is listed", dialog.recipe_list.count() == 3, str(dialog.recipe_list.count()))
    check("the count line summarises tags and recipes", "tag(s)" in dialog.count_label.text() and "recipe(s)" in dialog.count_label.text())
    check("nothing is checked to begin with", dialog.selected_recipe_ids() == [])

    dialog.resize(820, 520)
    dialog.show()
    app.processEvents()
    tag_layout = table_state(dialog.tag_table)
    dialog.hide()
    check(
        "the tag table keeps one-line rows with every cell readable",
        len(tag_layout["row_heights"]) == 1
        and not dialog.tag_table.wordWrap()
        and tag_layout["cells"] == dialog.tag_table.rowCount() * 2
        and tag_layout["tooltips"],
        str(tag_layout),
    )

    dialog.filter_edit.setText("clea")
    check("the recipe filter narrows the list", dialog.recipe_list.count() == 1, str(dialog.recipe_list.count()))
    dialog.filter_edit.setText("no-such-recipe")
    check("an empty filter result explains itself", "No recipe matches" in dialog.status_label.text())
    dialog.filter_edit.setText("")
    check("clearing the filter restores every recipe", dialog.recipe_list.count() == 3)
    check(
        "clearing the filter clears the empty-result message",
        "No recipe matches" not in dialog.status_label.text(),
        dialog.status_label.text(),
    )

    print("== dialog: bulk actions and signals ==")
    emissions: list[int] = []
    dialog.tagsChanged.connect(lambda: emissions.append(1))

    dialog.set_checked_recipe_ids([second, third])
    check("checked recipes are reported back", sorted(dialog.selected_recipe_ids()) == sorted([second, third]))
    dialog.tag_input.setCurrentText("studio")
    dialog.add_btn.click()
    check("adding a tag to the checks writes it", "studio" in split_tags(get_recipe(conn, second).tags))
    check("the first recipe was not checked, so it is unchanged", "studio" not in split_tags(get_recipe(conn, first).tags))
    check("the add emitted tagsChanged once", len(emissions) == 1, str(emissions))
    check("the table picked up the new tag", dialog.tag_table.rowCount() == len(tag_counts(conn)))
    check("the status line names the action", "Added" in dialog.status_label.text(), dialog.status_label.text())

    dialog.tag_input.setCurrentText("studio")
    dialog.remove_btn.click()
    check("removing the tag from the checks writes it", "studio" not in split_tags(get_recipe(conn, second).tags))
    check("the remove emitted tagsChanged", len(emissions) == 2, str(emissions))

    dialog.tag_input.setCurrentText("")
    dialog.add_btn.click()
    check("adding with no tag name is refused", "Type or pick a tag" in dialog.status_label.text())
    dialog.tag_input.setCurrentText("studio")
    dialog.set_checked_recipe_ids([])
    dialog.add_btn.click()
    check("adding with nothing checked is refused", "Check at least one recipe" in dialog.status_label.text())

    print("== dialog: rename and delete ==")
    dialog.refresh()
    dialog.tag_table.selectRow(tag_row(dialog, "food safe"))
    dialog.tag_input.setCurrentText("food-safe")
    dialog.rename_btn.click()
    check("rename through the dialog rewrites the recipes", "food-safe" in split_tags(get_recipe(conn, first).tags))
    check("the old tag is gone after the dialog rename", "food safe" not in tag_counts(conn))
    check("the dialog refresh dropped the old row", dialog.tag_table.rowCount() == len(tag_counts(conn)))

    dialog.tag_table.selectRow(tag_row(dialog, "cone6"))
    dialog.delete_tag("cone6", confirmed=True)
    check("delete removes the tag from the database", "cone6" not in tag_counts(conn))
    check("delete reports what it did", "Deleted" in dialog.status_label.text(), dialog.status_label.text())

    print("== dialog: refresh and empty state ==")
    make_recipe(conn, "Fresh Recipe", "brand new")
    dialog.refresh()
    check("refresh picks up a recipe added elsewhere", tag_row(dialog, "brand new") >= 0)
    check("the recipe count follows", dialog.recipe_list.count() == 4, str(dialog.recipe_list.count()))

    empty_conn = seeded_conn("tag_manager_empty")
    empty_dialog = TagManagerDialog(empty_conn)
    check("no tags means no tag rows", empty_dialog.tag_table.rowCount() == 0)
    check("the empty state names the next step", empty_dialog.empty_tags_label.text() == EMPTY_TAGS_TEXT)
    check("the empty state is visible", empty_dialog.empty_tags_label.isVisibleTo(empty_dialog))
    check("the tag table is hidden when empty", not empty_dialog.tag_table.isVisibleTo(empty_dialog))
    check("rename/delete are disabled with no tags", not empty_dialog.rename_btn.isEnabled() and not empty_dialog.delete_btn.isEnabled())
    check("a database with no recipes says so", "No saved recipes" in empty_dialog.status_label.text())

    print("== bulk edits can be undone ==")
    undo_conn = seeded_conn("tag_manager_undo")
    alpha = make_recipe(undo_conn, "Alpha Base", "base, food safe")
    beta = make_recipe(undo_conn, "Beta Base", "base")
    undo_dialog = TagManagerDialog(undo_conn)
    undo_dialog.set_checked_recipe_ids([alpha, beta])
    undo_dialog.tag_input.setCurrentText("studio")
    undo_dialog.add_btn.click()
    points = list_undo_points(undo_conn)
    check("adding a tag records an undo point", len(points) == 1, str(points))
    check(
        "the point names the action and the tag",
        bool(points) and points[0].label == 'Add tag "studio"',
        points[0].label if points else "",
    )
    restore_point(undo_conn, points[0].id)
    undo_dialog.refresh()
    check(
        "undo takes the added tag off both recipes",
        all("studio" not in split_tags(get_recipe(undo_conn, rid).tags) for rid in (alpha, beta)),
    )
    check("undo consumes its point", list_undo_points(undo_conn) == [], str(list_undo_points(undo_conn)))

    undo_dialog.set_checked_recipe_ids([alpha])
    undo_dialog.tag_input.setCurrentText("food safe")
    undo_dialog.remove_btn.click()
    check("the removal reached the database", "food safe" not in split_tags(get_recipe(undo_conn, alpha).tags))
    label = undo_last(undo_conn)
    undo_dialog.refresh()
    check("undo puts a removed tag back", "food safe" in split_tags(get_recipe(undo_conn, alpha).tags))
    check("the remove point names the action and tag", label == 'Remove tag "food safe"', str(label))

    undo_dialog.tag_table.selectRow(tag_row(undo_dialog, "base"))
    undo_dialog.tag_input.setCurrentText("foundation")
    undo_dialog.rename_btn.click()
    check("the rename reached the database", "foundation" in split_tags(get_recipe(undo_conn, alpha).tags))
    label = undo_last(undo_conn)
    undo_dialog.refresh()
    check(
        "undo reverses a rename everywhere",
        all("foundation" not in split_tags(get_recipe(undo_conn, rid).tags) for rid in (alpha, beta)),
    )
    check("undo puts the old tag back on both recipes", tag_counts(undo_conn).get("base") == 2, str(tag_counts(undo_conn)))
    check("the rename point names both tags", label == 'Rename tag "base" to "foundation"', str(label))

    undo_dialog.tag_table.selectRow(tag_row(undo_dialog, "base"))
    undo_dialog.delete_tag("base", confirmed=True)
    check("the delete reached the database", "base" not in tag_counts(undo_conn))
    label = undo_last(undo_conn)
    undo_dialog.refresh()
    check("undo brings a deleted tag back on every recipe", tag_counts(undo_conn).get("base") == 2, str(tag_counts(undo_conn)))
    check("the delete point names the tag", label == 'Delete tag "base"', str(label))

    undo_dialog.set_checked_recipe_ids([alpha])
    undo_dialog.tag_input.setCurrentText("studio")
    undo_dialog.add_btn.click()
    points_before = len(list_undo_points(undo_conn))
    undo_dialog.add_btn.click()
    check(
        "re-applying an existing tag leaves no undo point",
        len(list_undo_points(undo_conn)) == points_before,
        str(list_undo_points(undo_conn)),
    )

    for suite_pass in PASS:
        print(f"[PASS] {suite_pass}")
    for failure in FAIL:
        print(f"[FAIL] {failure}")

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    run()
