"""
Saved kiln schedules: one shared implementation of the step rules, a CRUD
library, and the picker embedded in both firing dialogs.

Why this suite exists: a schedule used to live only on the firing test or
load that ran it, so the same program was retyped for every firing. The
library makes it reusable, but the rules must stay identical to the ones the
firing dialogs already enforce -- hence the re-export checks first.

Run: QT_QPA_PLATFORM=offscreen python tests/verify_schedule_library.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtWidgets import QApplication

import core.schedule_steps as steps_module
import ui.schedule_logic as legacy
from core.models import Recipe, list_materials, save_recipe
from core.schedule_steps import (
    normalize_schedule,
    normalize_step,
    schedule_summary,
    validate_schedule,
)
from core.schedules import (
    KilnSchedule,
    add_schedule,
    delete_schedule,
    duplicate_schedule,
    get_schedule,
    list_schedules,
    update_schedule,
)
from support import seeded_conn
from ui_dialog_support import Reporter
from ui.firing_load_dialog import FiringLoadDialog
from ui.firing_test_dialog import FiringTestDialog
from ui.schedule_library_dialog import ScheduleLibraryDialog

STEPS = [
    {"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20},
    {"rate_c_per_hour": 80, "target_c": 1225, "hold_min": 0},
]


def make_recipe(conn) -> int:
    materials = [m for m in list_materials(conn) if m.oxide_analysis][:2]
    return save_recipe(
        conn,
        Recipe(
            id=None,
            name="Schedule Test Glaze",
            target_cone="cone 6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="",
        ),
        [
            (m.id, 60.0 if index == 0 else 40.0, "percent", False)
            for index, m in enumerate(materials)
        ],
    )


def run() -> int:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("schedule_library")
    report = Reporter()

    # =====================================================================
    print("== one implementation of the step rules ==")
    # =====================================================================
    report.check(
        "the UI module re-exports the core normalizer, not a copy",
        legacy.normalize_step is steps_module.normalize_step,
    )
    report.check(
        "the UI module re-exports the core validator",
        legacy.validate_schedule is steps_module.validate_schedule,
    )
    report.check(
        "the UI module re-exports the core summary",
        legacy.schedule_summary is steps_module.schedule_summary,
    )
    normalized = normalize_step({"rate_c_per_hour": "100", "target_c": "600"})
    report.check(
        "a missing hold means no soak, not an invalid step",
        normalized == {"rate_c_per_hour": 100.0, "target_c": 600.0, "hold_min": 0.0},
        str(normalized),
    )
    report.check(
        "normalizing drops an unusable step but keeps a good one",
        normalize_schedule([{"rate_c_per_hour": 100}, STEPS[0]]) == [STEPS[0]],
    )
    report.check("a valid schedule has no problems", validate_schedule(STEPS) == [])
    report.check(
        "a zero rate is refused",
        any("rate" in problem for problem in validate_schedule(
            [{"rate_c_per_hour": 0, "target_c": 600, "hold_min": 0}]
        )),
    )
    report.check(
        "a negative hold is refused",
        any("hold" in problem for problem in validate_schedule(
            [{"rate_c_per_hour": 100, "target_c": 600, "hold_min": -1}]
        )),
    )
    report.check(
        "the summary still reads like a kiln program",
        schedule_summary(STEPS)
        == "120 \u00b0C/h to 600 \u00b0C, hold 20 min \u00b7 80 \u00b0C/h to 1225 \u00b0C",
        schedule_summary(STEPS),
    )

    # =====================================================================
    print("== saved schedule storage ==")
    # =====================================================================
    original_id = add_schedule(
        conn,
        KilnSchedule(
            id=None,
            name="Slow glaze",
            kind="Glaze",
            notes="Drop and hold",
            steps=STEPS,
        ),
    )
    stored = get_schedule(conn, original_id)
    report.check(
        "a saved schedule round-trips its name, kind, notes and steps",
        stored is not None
        and stored.name == "Slow glaze"
        and stored.kind == "Glaze"
        and stored.notes == "Drop and hold"
        and stored.steps == STEPS,
        repr(stored),
    )
    report.check(
        "the list is alphabetical and includes it",
        [schedule.name for schedule in list_schedules(conn)] == ["Slow glaze"],
        str([schedule.name for schedule in list_schedules(conn)]),
    )

    stored.notes = "Edited note"
    stored.steps = [{"rate_c_per_hour": 150, "target_c": 700, "hold_min": 0}]
    update_schedule(conn, stored)
    edited = get_schedule(conn, original_id)
    report.check(
        "an edit updates the notes and steps",
        edited.notes == "Edited note" and edited.steps[0]["target_c"] == 700.0,
        repr(edited),
    )

    copy_id = duplicate_schedule(conn, original_id)
    copy = get_schedule(conn, copy_id)
    report.check(
        "a duplicate gets a collision-free (copy) name and the same steps",
        copy is not None
        and copy.name == "Slow glaze (copy)"
        and copy.steps == edited.steps,
        repr(copy),
    )
    second_copy_id = duplicate_schedule(conn, original_id)
    second_copy = get_schedule(conn, second_copy_id)
    report.check(
        "a second duplicate does not collide with the first",
        second_copy is not None
        and second_copy.name == "Slow glaze (copy 2)"
        and second_copy.id != copy_id,
        repr(second_copy),
    )

    try:
        add_schedule(conn, KilnSchedule(id=None, name="Slow Glaze", steps=STEPS))
        report.check("a name that differs only in case is refused", False, "no error")
    except ValueError as exc:
        report.check(
            "a name that differs only in case is refused",
            "already exists" in str(exc),
            str(exc),
        )

    try:
        add_schedule(conn, KilnSchedule(id=None, name="  ", steps=STEPS))
        report.check("a blank name is refused", False, "no error")
    except ValueError as exc:
        report.check("a blank name is refused", "name" in str(exc).lower(), str(exc))

    try:
        add_schedule(conn, KilnSchedule(id=None, name="No steps", steps=[]))
        report.check("a schedule with no steps is refused", False, "no error")
    except ValueError as exc:
        report.check(
            "a schedule with no steps is refused",
            "at least one" in str(exc),
            str(exc),
        )

    try:
        add_schedule(
            conn,
            KilnSchedule(
                id=None,
                name="Bad rate",
                steps=[{"rate_c_per_hour": 0, "target_c": 600, "hold_min": 0}],
            ),
        )
        report.check("an invalid step is refused", False, "no error")
    except ValueError as exc:
        report.check(
            "an invalid step is refused and names the step",
            "Step 1" in str(exc) and "rate" in str(exc),
            str(exc),
        )

    before_refusal = get_schedule(conn, original_id)
    refused = KilnSchedule(
        id=original_id,
        name="Slow glaze",
        kind="Glaze",
        notes="Should not land",
        steps=[],
    )
    try:
        update_schedule(conn, refused)
    except ValueError:
        pass
    after_refusal = get_schedule(conn, original_id)
    report.check(
        "a refused update leaves the stored row unchanged",
        after_refusal.notes == "Edited note" and after_refusal.steps == before_refusal.steps,
        repr(after_refusal),
    )

    delete_schedule(conn, second_copy_id)
    report.check(
        "deleting removes only that schedule", get_schedule(conn, second_copy_id) is None
    )

    # =====================================================================
    print("== library dialog ==")
    # =====================================================================
    dialog = ScheduleLibraryDialog(conn)
    dialog.confirm_discard = lambda: True
    dialog.confirm_delete = lambda: True
    before_count = dialog.schedules_list.count()

    dialog._on_new()
    dialog.name_edit.setText("Library program")
    dialog.kind_combo.setCurrentText("Bisque")
    dialog.notes_edit.setPlainText("First library entry")
    dialog.schedule_editor.set_schedule(STEPS)
    dialog._on_save()
    library_id = dialog._current_id
    library = get_schedule(conn, library_id) if library_id is not None else None
    report.check(
        "New then Save writes the schedule",
        library is not None
        and library.name == "Library program"
        and library.kind == "Bisque"
        and library.steps == STEPS,
        repr(library),
    )
    report.check(
        "the list grows by one and selects the saved row",
        dialog.schedules_list.count() == before_count + 1
        and dialog.schedules_list.currentItem() is not None
        and dialog.schedules_list.currentItem().data(0x0100) == library_id,
        f"count={dialog.schedules_list.count()}",
    )
    report.check("the save reports success", "Saved" in dialog.status_label.text())

    dialog.notes_edit.setPlainText("Updated in the dialog")
    dialog._on_save()
    report.check(
        "saving an existing schedule updates rather than duplicates",
        get_schedule(conn, library_id).notes == "Updated in the dialog"
        and len(list_schedules(conn)) == before_count + 1,
    )

    dialog._on_duplicate()
    duplicate_id = dialog._current_id
    duplicate = get_schedule(conn, duplicate_id) if duplicate_id is not None else None
    report.check(
        "Duplicate makes a second row named as a copy",
        duplicate is not None
        and duplicate.id != library_id
        and duplicate.name == "Library program (copy)"
        and duplicate.steps == STEPS,
        repr(duplicate),
    )
    dialog._on_delete()
    report.check(
        "Delete removes the selected copy",
        get_schedule(conn, duplicate_id) is None
        and dialog.schedules_list.count() == before_count + 1,
    )

    invalid_count = len(list_schedules(conn))
    dialog._on_new()
    dialog.name_edit.setText("")
    dialog.schedule_editor.set_schedule(STEPS)
    dialog._on_save()
    report.check(
        "the dialog refuses a blank name without writing",
        len(list_schedules(conn)) == invalid_count and "name" in dialog.status_label.text().lower(),
        dialog.status_label.text(),
    )
    dialog.name_edit.setText("No steps here")
    dialog.schedule_editor.set_schedule([])
    dialog._on_save()
    report.check(
        "the dialog refuses an empty schedule without writing",
        len(list_schedules(conn)) == invalid_count
        and "at least one" in dialog.status_label.text(),
        dialog.status_label.text(),
    )

    # Unsaved edits: a refused discard keeps the selection and the text; an
    # accepted discard loads the clicked schedule.
    report.check("there are two schedules to switch between", dialog.schedules_list.count() >= 2)
    dialog.schedules_list.setCurrentRow(0)
    first_name = dialog.name_edit.text()
    dialog.name_edit.setText("Changed but not saved")
    dialog.confirm_discard = lambda: False
    dialog.schedules_list.setCurrentRow(1)
    report.check(
        "a refused discard keeps the current selection",
        dialog.schedules_list.currentRow() == 0
        and dialog.name_edit.text() == "Changed but not saved",
        f"row={dialog.schedules_list.currentRow()} name={dialog.name_edit.text()}",
    )
    dialog.confirm_discard = lambda: True
    dialog.schedules_list.setCurrentRow(1)
    report.check(
        "an accepted discard loads the clicked schedule",
        dialog.schedules_list.currentRow() == 1
        and dialog.name_edit.text() != "Changed but not saved"
        and dialog.name_edit.text() != first_name,
        f"row={dialog.schedules_list.currentRow()} name={dialog.name_edit.text()}",
    )
    dialog.close()

    # =====================================================================
    print("== firing dialogs: apply, never on selection alone ==")
    # =====================================================================
    recipe_id = make_recipe(conn)
    apply_id = add_schedule(
        conn,
        KilnSchedule(id=None, name="Dialog apply", kind="Glaze", steps=STEPS),
    )

    test_dialog = FiringTestDialog(conn, recipe_id)
    picker = test_dialog.saved_schedule_picker
    index = picker.combo.findData(apply_id)
    report.check(
        "the firing-test dialog offers saved schedules",
        index > 0,
        f"index={index} count={picker.combo.count()}",
    )
    test_dialog.schedule_editor.set_schedule([])
    picker.combo.setCurrentIndex(index)
    report.check(
        "selecting a saved schedule alone does not change the firing",
        test_dialog.schedule_editor.schedule() == [],
        str(test_dialog.schedule_editor.schedule()),
    )
    picker.apply_btn.click()
    report.check(
        "Apply replaces the schedule editor's steps",
        test_dialog.schedule_editor.schedule() == STEPS,
        str(test_dialog.schedule_editor.schedule()),
    )
    report.check(
        "Apply says the firing still has to be saved",
        "Applied" in picker.status_label.text() and "Save" in picker.status_label.text(),
        picker.status_label.text(),
    )

    load_dialog = FiringLoadDialog(conn)
    load_picker = load_dialog.saved_schedule_picker
    load_index = load_picker.combo.findData(apply_id)
    report.check(
        "the kiln-load dialog offers the same saved schedules",
        load_index > 0,
        f"index={load_index} count={load_picker.combo.count()}",
    )
    load_dialog.schedule_editor.set_schedule([])
    load_picker.combo.setCurrentIndex(load_index)
    report.check(
        "selecting in the load dialog alone does not change the load",
        load_dialog.schedule_editor.schedule() == [],
    )
    load_picker.apply_btn.click()
    report.check(
        "Apply in the load dialog replaces its steps",
        load_dialog.schedule_editor.schedule() == STEPS,
    )

    test_dialog.close()
    load_dialog.close()
    conn.close()
    return report.finish()


if __name__ == "__main__":
    sys.exit(run())
