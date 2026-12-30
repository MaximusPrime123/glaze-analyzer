#!/usr/bin/env python3
"""
Projects: named recipe groups.

Two halves, matching the code. core/projects.py owns the table and the rules
(unique names, one project per recipe, deleting a project leaves its recipes
unfiled). ui/projects_dialog.py is the manager that moves recipes in and out.
The suite drives both against throwaway databases and never touches the live
library.

Run: python tests/verify_projects.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from core import models, projects
from support import seeded_conn
from ui.projects_dialog import COL_NAME, ProjectsDialog

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
    else:
        FAIL.append(name + (f" -- {detail}" if detail else ""))
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))


def add_recipe(conn, name: str) -> int:
    return models.add_recipe(conn, models.Recipe(id=None, name=name))


def raises_value_error(func) -> str:
    try:
        func()
    except ValueError as exc:
        return str(exc)
    return ""


def run() -> bool:
    # ===================================================================
    # core.projects: names, counts, assignment, delete
    # ===================================================================
    print("== projects: core ==")

    conn = seeded_conn("projects_core")
    alpha = add_recipe(conn, "Alpha Clear")
    beta = add_recipe(conn, "Beta Matte")
    gamma = add_recipe(conn, "Gamma Celadon")

    project_id = projects.add_project(conn, "Cone 6 tests", "liner tests")
    check("add_project returns an id", isinstance(project_id, int) and project_id > 0)
    loaded = projects.get_project(conn, project_id)
    check("get_project reads the name and notes", loaded is not None and loaded.name == "Cone 6 tests" and loaded.notes == "liner tests")
    check("a new project starts with no recipes", loaded is not None and loaded.recipe_count == 0)
    check("list_projects includes the project", [p.name for p in projects.list_projects(conn)] == ["Cone 6 tests"])

    check(
        "a duplicate name is refused, ignoring case",
        "already exists" in raises_value_error(lambda: projects.add_project(conn, "cone 6 TESTS")),
    )
    check(
        "a blank name is refused",
        "Enter a project name" in raises_value_error(lambda: projects.add_project(conn, "   ")),
    )
    check(
        "a name is trimmed and spaces are collapsed",
        projects.get_project(conn, projects.add_project(conn, "  Glaze   trials  ")).name == "Glaze trials",
    )

    projects.set_recipe_project(conn, alpha, project_id)
    projects.set_recipe_project(conn, beta, project_id)
    check("assigned recipes are in the project", projects.project_recipe_ids(conn, project_id) == {alpha, beta})
    check("recipes_in_project returns the saved recipes", {r.name for r in projects.recipes_in_project(conn, project_id)} == {"Alpha Clear", "Beta Matte"})
    check("an unassigned recipe is in the unfiled list", [r.name for r in projects.list_unfiled_recipes(conn)] == ["Gamma Celadon"])
    check("recipe_ids_for_project(None) means unfiled", projects.recipe_ids_for_project(conn, None) == {gamma})
    check("the recipe/project map covers every recipe", projects.recipe_project_map(conn) == {alpha: project_id, beta: project_id, gamma: None})

    projects.update_project(conn, project_id, "Cone 6 liner", "changed")
    renamed = projects.get_project(conn, project_id)
    check("update_project renames and recounts", renamed is not None and renamed.name == "Cone 6 liner" and renamed.notes == "changed" and renamed.recipe_count == 2)

    other_id = projects.add_project(conn, "Cone 10 tests")
    check(
        "renaming onto another project's name is refused",
        "already exists" in raises_value_error(lambda: projects.update_project(conn, other_id, "cone 6 LINER")),
    )

    check(
        "a missing project is refused for a recipe",
        "no longer exists" in raises_value_error(lambda: projects.set_recipe_project(conn, alpha, 99999)),
    )
    check(
        "a missing recipe is refused",
        "no longer exists" in raises_value_error(lambda: projects.set_recipe_project(conn, 99999, other_id)),
    )

    assignments = projects.save_assignments(conn, other_id, [gamma], [])
    check("save_assignments files a recipe", assignments == (1, 0) and projects.project_recipe_ids(conn, other_id) == {gamma})
    removed = projects.save_assignments(conn, other_id, [], [gamma])
    check("save_assignments unfiles an unchecked recipe", removed == (0, 1) and gamma in projects.recipe_ids_for_project(conn, None))

    projects.set_recipe_project(conn, gamma, other_id)
    unfiled = projects.delete_project(conn, other_id)
    check("delete_project returns how many were unfiled", unfiled == 1)
    check("the deleted project is gone", projects.get_project(conn, other_id) is None)
    check("the recipe survives the delete", models.get_recipe(conn, gamma) is not None)
    check("the recipe is unfiled after the delete", gamma in projects.recipe_ids_for_project(conn, None))
    check(
        "deleting a missing project is refused",
        "no longer exists" in raises_value_error(lambda: projects.delete_project(conn, 99999)),
    )

    # ===================================================================
    # ui.projects_dialog: create, assign, rename, filter, delete
    # ===================================================================
    print("== projects: dialog ==")

    app = QApplication.instance() or QApplication([])
    conn2 = seeded_conn("projects_ui")
    alpha2 = add_recipe(conn2, "Alpha Clear")
    beta2 = add_recipe(conn2, "Beta Matte")
    gamma2 = add_recipe(conn2, "Gamma Celadon")
    beta2_recipe = models.get_recipe(conn2, beta2)
    beta2_recipe.tags = "matte, test"
    models.save_recipe(conn2, beta2_recipe, beta2_recipe.items)

    dialog = ProjectsDialog(conn2)
    check("the dialog starts in new-project mode", dialog.selected_project_id() is None)
    check("the dialog offers every recipe", set(dialog.visible_recipe_names()) == {"Alpha Clear", "Beta Matte", "Gamma Celadon"})

    dialog.new_project()
    dialog.name_edit.setText("Cone 6 tests")
    dialog.notes_edit.setPlainText("liner work")
    dialog.set_checked_recipe_ids([alpha2, beta2])
    check("checking recipes updates the count", dialog.selected_recipe_ids() == {alpha2, beta2})
    check("the dialog shows unsaved changes", dialog.dirty_label.isVisible() or dialog._is_dirty())

    check("saving a new project succeeds", dialog.save_project())
    first_id = dialog.selected_project_id()
    check("the saved project is selected", first_id is not None)
    check("the project name was written", projects.get_project(conn2, first_id).name == "Cone 6 tests")
    check("the checked recipes were filed", projects.project_recipe_ids(conn2, first_id) == {alpha2, beta2})
    check("the dialog status names the saved project", "Saved" in dialog.status_label.text() and "Cone 6 tests" in dialog.status_label.text())
    check("saving clears the unsaved note", not dialog._is_dirty())

    dialog.new_project()
    dialog.name_edit.setText("Cone 10 tests")
    dialog.set_checked_recipe_ids([gamma2])
    check("a second project saves", dialog.save_project())
    second_id = dialog.selected_project_id()
    check("the second project has its recipe", projects.project_recipe_ids(conn2, second_id) == {gamma2})

    dialog.refresh(select_id=first_id)
    check("selecting a project checks its recipes", dialog.selected_recipe_ids() == {alpha2, beta2})
    dialog.set_checked_recipe_ids([alpha2])
    check("unchecking a recipe and saving succeeds", dialog.save_project())
    check("the unchecked recipe is now unfiled", beta2 in projects.recipe_ids_for_project(conn2, None))
    check("the remaining recipe stays filed", projects.project_recipe_ids(conn2, first_id) == {alpha2})

    dialog.refresh(select_id=first_id)
    dialog.filter_edit.setText("matte")
    check("the filter matches a tag", dialog.visible_recipe_names() == ["Beta Matte"])
    dialog.filter_edit.setText("Alpha")
    check("the filter matches a name", dialog.visible_recipe_names() == ["Alpha Clear"])
    dialog.set_checked_recipe_ids([beta2])
    dialog.filter_edit.setText("")
    check(
        "a check made while filtered survives clearing the filter",
        dialog.selected_recipe_ids() == {beta2},
    )
    dialog.filter_edit.setText("no-such-recipe")
    check(
        "an empty filter explains itself",
        "No recipe matches" in dialog.status_label.text(),
        dialog.status_label.text(),
    )
    dialog.filter_edit.setText("")
    check(
        "clearing the filter clears the empty-result message",
        "No recipe matches" not in dialog.status_label.text(),
        dialog.status_label.text(),
    )

    print("== projects: unsaved edits are protected ==")
    check("the dialog is dirty before leaving", dialog._is_dirty())
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
        kept = dialog.new_project()
    check(
        "New project asks before discarding unsaved edits",
        asked.called
        and not kept
        and dialog.selected_project_id() == first_id
        and dialog.name_edit.text() == "Cone 6 tests"
        and dialog._is_dirty(),
        f"asked={asked.called} kept={kept} text={dialog.name_edit.text()!r}",
    )
    other_row = next(
        row
        for row in range(dialog.project_table.rowCount())
        if dialog.project_table.item(row, COL_NAME).data(Qt.ItemDataRole.UserRole) == second_id
    )
    dialog.project_table.blockSignals(True)
    dialog.project_table.selectRow(other_row)
    dialog.project_table.blockSignals(False)
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
        dialog._on_project_selected()
    check(
        "switching projects asks before discarding unsaved edits",
        asked.called
        and dialog.selected_project_id() == first_id
        and dialog.name_edit.text() == "Cone 6 tests"
        and dialog.project_table.currentRow() != other_row,
        f"asked={asked.called} id={dialog.selected_project_id()} row={dialog.project_table.currentRow()}",
    )
    dialog.project_table.blockSignals(True)
    dialog.project_table.selectRow(other_row)
    dialog.project_table.blockSignals(False)
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as asked:
        dialog._on_project_selected()
    check(
        "answering Yes switches to the other project",
        asked.called
        and dialog.selected_project_id() == second_id
        and not dialog._is_dirty()
        and dialog.name_edit.text() == "Cone 10 tests",
        f"asked={asked.called} id={dialog.selected_project_id()} text={dialog.name_edit.text()!r}",
    )
    dialog.new_project()
    dialog.name_edit.setText("Cone 10 tests")
    check("a duplicate project name is refused", not dialog.save_project())
    check("the refusal explains why", "already exists" in dialog.status_label.text())
    check(
        "the refused save did not create a project",
        len(projects.list_projects(conn2)) == 2,
    )
    check("the refused save kept the dialog open", dialog.selected_project_id() is None)

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        dialog.new_project()
    dialog.name_edit.setText("   ")
    check("a blank name is refused", not dialog.save_project())
    check("the blank-name refusal is explained", "Enter a project name" in dialog.status_label.text())

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        dialog.refresh(select_id=second_id)
    check("delete asks for the right project", dialog.delete_project(confirmed=True))
    check("the deleted project is gone from the dialog", projects.get_project(conn2, second_id) is None)
    check("its recipe survives", models.get_recipe(conn2, gamma2) is not None)
    check("its recipe is unfiled", gamma2 in projects.recipe_ids_for_project(conn2, None))
    check("the delete status says recipes are unfiled", "unfiled" in dialog.status_label.text().lower())

    detail = dialog.count_label.text()
    check("the footer counts projects and recipes", "project(s)" in detail and "recipe(s)" in detail)

    dialog.close()
    app.processEvents()

    print("== projects: close guard ==")

    def show_dirty_project_dialog() -> ProjectsDialog:
        new_dialog = ProjectsDialog(conn2)
        new_dialog.show()
        app.processEvents()
        new_dialog.name_edit.setText("Unsaved rename")
        return new_dialog

    close_dialog = show_dirty_project_dialog()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
        closed = close_dialog.close()
    app.processEvents()
    check(
        "the window close asks about unsaved edits",
        asked.called and not closed and close_dialog.isVisible(),
        f"asked={asked.called} closed={closed} visible={close_dialog.isVisible()}",
    )
    check(
        "answering No to the window close keeps the edits",
        close_dialog.name_edit.text() == "Unsaved rename",
        close_dialog.name_edit.text(),
    )
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as asked:
        closed = close_dialog.close()
    app.processEvents()
    check(
        "answering Yes to the window close closes the dialog",
        asked.called and closed and not close_dialog.isVisible(),
        f"asked={asked.called} closed={closed} visible={close_dialog.isVisible()}",
    )

    button_dialog = show_dirty_project_dialog()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
        button_dialog.close_btn.click()
    app.processEvents()
    check(
        "the Close button asks about unsaved edits",
        asked.called and button_dialog.isVisible(),
        f"asked={asked.called} visible={button_dialog.isVisible()}",
    )
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as asked:
        button_dialog.close_btn.click()
    app.processEvents()
    check(
        "answering Yes to the Close button closes the dialog",
        asked.called and not button_dialog.isVisible(),
        f"asked={asked.called} visible={button_dialog.isVisible()}",
    )

    escape_dialog = show_dirty_project_dialog()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
        QTest.keyClick(escape_dialog, Qt.Key.Key_Escape)
    app.processEvents()
    check(
        "Escape asks about unsaved edits",
        asked.called
        and escape_dialog.isVisible()
        and escape_dialog.name_edit.text() == "Unsaved rename",
        f"asked={asked.called} visible={escape_dialog.isVisible()} text={escape_dialog.name_edit.text()!r}",
    )
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as asked:
        QTest.keyClick(escape_dialog, Qt.Key.Key_Escape)
    app.processEvents()
    check(
        "answering Yes to Escape closes the dialog",
        asked.called and not escape_dialog.isVisible(),
        f"asked={asked.called} visible={escape_dialog.isVisible()}",
    )

    modal_dialog = ProjectsDialog(conn2)
    modal_dialog.name_edit.setText("Unsaved modal rename")
    question_calls: list[str] = []
    visible_when_asked: list[bool] = []

    def modal_answer(*_args, **_kwargs):
        question_calls.append("asked")
        visible_when_asked.append(modal_dialog.isVisible())
        return (
            QMessageBox.StandardButton.No
            if len(question_calls) == 1
            else QMessageBox.StandardButton.Yes
        )

    QTimer.singleShot(50, modal_dialog.close)
    QTimer.singleShot(200, modal_dialog.close)
    with patch.object(QMessageBox, "question", side_effect=modal_answer):
        result = modal_dialog.exec()
    app.processEvents()
    check(
        "a modal close asks before closing each time",
        len(question_calls) == 2 and visible_when_asked == [True, True],
        f"asks={len(question_calls)} visible={visible_when_asked}",
    )
    check(
        "answering No keeps the modal dialog open, and Yes closes it",
        result == 0
        and not modal_dialog.isVisible()
        and modal_dialog.name_edit.text() == "Unsaved modal rename",
        f"result={result} visible={modal_dialog.isVisible()} "
        f"text={modal_dialog.name_edit.text()!r}",
    )

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    for name in FAIL:
        print(f"  FAILED: {name}")
    return not FAIL


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
