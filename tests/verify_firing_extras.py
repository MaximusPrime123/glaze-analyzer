"""
Firing-test extras (post-Phase-5): the pieces that close the change -> fire ->
evaluate loop. A firing test can record which saved version of the recipe was
fired, the kiln schedule and the test-tile measurements, and the Firing History
tab then says what has changed in the formulation since that firing.

Run: python tests/verify_firing_extras.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox as RealQMessageBox

from core import recipe_files
from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    get_firing_test,
    get_recipe,
    latest_recipe_revision_id,
    list_materials,
    list_recipe_revisions,
    save_recipe,
)
from support import seeded_conn
from ui.schedule_logic import schedule_summary, validate_schedule
from ui.schedule_editor import ScheduleEditor

import ui.firing_test_dialog as firing_test_dialog
import ui.firing_history_panel as firing_history_panel

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


class FakeMessageBox:
    """Records warnings instead of blocking on a modal box."""

    StandardButton = RealQMessageBox.StandardButton
    boxes: list[tuple[str, str]] = []

    @classmethod
    def warning(cls, _parent, title, text, *_a, **_k):
        cls.boxes.append((title, text))

    @classmethod
    def reset(cls):
        cls.boxes.clear()


def row_for(panel, firing_test_id: int) -> int:
    for row in range(panel.table.rowCount()):
        item = panel.table.item(row, firing_history_panel.COL_DATE)
        if item is not None and item.data(Qt.ItemDataRole.UserRole) == firing_test_id:
            return row
    return -1


def run() -> bool:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("firing_extras")

    materials = list_materials(conn)
    first, second = materials[0], materials[1]

    recipe = Recipe(
        id=None,
        name="Version Test",
        target_cone="cone 6",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
    )
    recipe_id = save_recipe(
        conn,
        recipe,
        [
            (first.id, 60.0, "percent", False),
            (second.id, 40.0, "percent", False),
        ],
    )
    revision_one = latest_recipe_revision_id(conn, recipe_id)
    check("a saved recipe has a recorded version", revision_one is not None)

    # =====================================================================
    print("== schedule logic ==")
    # =====================================================================
    good_steps = [
        {"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20},
        {"rate_c_per_hour": 80, "target_c": 1225, "hold_min": 0},
    ]
    check("a valid schedule has no problems", validate_schedule(good_steps) == [])
    check(
        "a zero rate is refused",
        any("rate" in problem for problem in validate_schedule(
            [{"rate_c_per_hour": 0, "target_c": 600, "hold_min": 0}]
        )),
    )
    check(
        "a negative hold is refused",
        any("hold" in problem for problem in validate_schedule(
            [{"rate_c_per_hour": 100, "target_c": 600, "hold_min": -1}]
        )),
    )
    check(
        "a missing target is refused by step number",
        validate_schedule([{"rate_c_per_hour": 100, "hold_min": 0}])[0].startswith("Step 1"),
    )
    check(
        "the summary reads like a kiln program",
        "120 °C/h to 600 °C, hold 20 min" in schedule_summary(good_steps)
        and "80 °C/h to 1225 °C" in schedule_summary(good_steps),
        schedule_summary(good_steps),
    )
    check("an empty schedule has an empty summary", schedule_summary([]) == "")

    # =====================================================================
    print("== firing dialog: version, schedule, measurements ==")
    # =====================================================================
    dialog = firing_test_dialog.FiringTestDialog(conn, recipe_id)
    check(
        "a new firing defaults to the current saved version",
        dialog.revision_combo.currentData() == revision_one,
        f"got {dialog.revision_combo.currentData()} want {revision_one}",
    )
    check(
        "the current version is labelled as current",
        "(current)" in dialog.revision_combo.currentText(),
        dialog.revision_combo.currentText(),
    )
    dialog.schedule_editor.set_schedule(good_steps)
    check(
        "the dialog's schedule editor round-trips the steps",
        len(dialog.schedule_editor.schedule()) == 2
        and dialog.schedule_editor.schedule()[0]["target_c"] == 600.0,
    )
    check(
        "the editor shows the same summary the model does",
        dialog.schedule_editor.summary() == schedule_summary(good_steps),
    )

    # Invalid schedule: refused, with the row named, and nothing stored.
    dialog.schedule_editor.set_schedule(
        [{"rate_c_per_hour": 0, "target_c": 600, "hold_min": 0}]
    )
    FakeMessageBox.reset()
    original_box = firing_test_dialog.QMessageBox
    firing_test_dialog.QMessageBox = FakeMessageBox
    try:
        dialog._on_accept()
    finally:
        firing_test_dialog.QMessageBox = original_box
    check(
        "an invalid schedule refuses to save and keeps the dialog open",
        dialog.saved_test is None,
        f"saved={dialog.saved_test!r}",
    )
    check(
        "the refusal names the step and the rate",
        FakeMessageBox.boxes
        and "Step 1" in FakeMessageBox.boxes[0][1]
        and "rate" in FakeMessageBox.boxes[0][1],
        str(FakeMessageBox.boxes),
    )

    # Valid save with measurements: blank absorption stays None.
    dialog.schedule_editor.set_schedule(good_steps)
    dialog.shrinkage_spin.setValue(4.5)
    dialog.absorption_spin.setValue(-1.0)
    dialog._on_accept()
    saved = dialog.saved_test
    check(
        "a valid firing saves with its version, schedule and measurements",
        saved is not None
        and saved.id is not None
        and saved.recipe_revision_id == revision_one
        and saved.shrinkage_percent == 4.5
        and saved.water_absorption_percent is None
        and len(saved.schedule) == 2,
        f"saved={saved!r}",
    )
    stored = get_firing_test(conn, saved.id)
    check(
        "the measurements and schedule survive the database round-trip",
        stored is not None
        and stored.shrinkage_percent == 4.5
        and stored.water_absorption_percent is None
        and stored.schedule[1]["target_c"] == 1225.0
        and stored.recipe_revision_id == revision_one,
        f"stored={stored!r}",
    )

    zero_dialog = firing_test_dialog.FiringTestDialog(conn, recipe_id)
    zero_dialog.shrinkage_spin.setValue(0.0)
    zero_dialog.absorption_spin.setValue(0.0)
    zero_dialog._on_accept()
    check(
        "a measured zero is kept as zero, not treated as not measured",
        zero_dialog.saved_test is not None
        and zero_dialog.saved_test.shrinkage_percent == 0.0
        and zero_dialog.saved_test.water_absorption_percent == 0.0,
        f"saved={zero_dialog.saved_test!r}",
    )

    edit_dialog = firing_test_dialog.FiringTestDialog(conn, recipe_id, existing_test=stored)
    check(
        "edit mode pre-fills the linked version",
        edit_dialog.revision_combo.currentData() == revision_one,
    )
    check(
        "edit mode pre-fills the schedule and measurements",
        len(edit_dialog.schedule_editor.schedule()) == 2
        and edit_dialog.shrinkage_spin.value() == 4.5
        and edit_dialog.absorption_spin.value() == -1.0,
    )

    # =====================================================================
    print("== firing history: what changed since this firing ==")
    # =====================================================================
    # Edit the recipe (60/40 -> 55/45) and save: a second version now exists.
    current = get_recipe(conn, recipe_id)
    items = [
        (item.material_id, 55.0 if item.material_id == first.id else 45.0, "percent", False)
        for item in current.items
    ]
    save_recipe(conn, current, items)
    revisions = list_recipe_revisions(conn, recipe_id)
    check("the edit added a second recorded version", len(revisions) == 2, f"got {len(revisions)}")

    panel = firing_history_panel.FiringHistoryPanel(conn)
    panel.set_recipe(recipe_id)
    row = row_for(panel, saved.id)
    check("the firing has a row in the history", row >= 0)
    panel.table.selectRow(row)
    details = panel.details_box.toPlainText()
    check(
        "selecting an older firing lists what changed since it",
        "What changed since this firing" in details,
        details[:200],
    )
    check(
        "the diff names the material whose amount changed",
        first.name in details and "55" in details and "60" in details,
        details[:300],
    )
    check(
        "the measurements are shown in the details",
        "shrinkage 4.5%" in details and "absorption" not in details,
        details[:300],
    )
    check(
        "the history row shows the shrinkage, and an em dash for unmeasured absorption",
        panel.table.item(row, firing_history_panel.COL_SHRINK).text() == "4.5%"
        and panel.table.item(row, firing_history_panel.COL_ABSORB).text() == "—",
        f"{panel.table.item(row, firing_history_panel.COL_SHRINK).text()} / "
        f"{panel.table.item(row, firing_history_panel.COL_ABSORB).text()}",
    )

    # A firing that used the current version reports no changes.
    newest_dialog = firing_test_dialog.FiringTestDialog(conn, recipe_id)
    newest_dialog._on_accept()
    newest = newest_dialog.saved_test
    panel.refresh()
    panel.table.selectRow(row_for(panel, newest.id))
    newest_details = panel.details_box.toPlainText()
    check(
        "a firing of the current version reports nothing changed",
        "nothing; it used the current saved version" in newest_details,
        newest_details[:240],
    )

    # =====================================================================
    print("== firing history: linking an unlinked firing ==")
    # =====================================================================
    unlinked_id = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired="2026-01-01",
            cone_fired="6",
            recipe_revision_id=None,
        ),
    )
    panel.refresh()
    panel.table.selectRow(row_for(panel, unlinked_id))
    check(
        "an unlinked firing says so",
        "isn't linked to a saved version" in panel.details_box.toPlainText(),
        panel.details_box.toPlainText()[:200],
    )
    check(
        "the link button is offered for an unlinked firing",
        not panel.link_version_btn.isHidden(),
    )
    panel._on_link_to_current()
    linked = get_firing_test(conn, unlinked_id)
    check(
        "linking records the newest saved version",
        linked.recipe_revision_id == latest_recipe_revision_id(conn, recipe_id),
        f"got {linked.recipe_revision_id}",
    )
    panel.table.selectRow(row_for(panel, unlinked_id))
    check(
        "a linked-to-current firing now reads as unchanged",
        "nothing; it used the current saved version" in panel.details_box.toPlainText(),
    )
    check(
        "the link button is gone once the firing is linked",
        panel.link_version_btn.isHidden(),
    )

    # =====================================================================
    print("== hero photo ==")
    # =====================================================================
    folder = recipe_files.recipe_folder(conn, recipe_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tile.jpg").write_bytes(b"not a real jpeg, just a file")
    relative_photo = f"recipe_files/{recipe_id}/tile.jpg"
    hero_test_id = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired="2026-02-02",
            cone_fired="6",
            surface_result="Glossy",
            photo_paths=[relative_photo],
        ),
    )
    panel.refresh()
    photo_index = next(
        (i for i, (_caption, path) in enumerate(panel.photo_gallery._photos) if path == relative_photo),
        -1,
    )
    check("the firing photo is in the gallery", photo_index >= 0)
    panel.photo_gallery._index = photo_index
    panel.photo_gallery._refresh_display()
    check(
        "the hero button is available when the gallery has a photo",
        panel.photo_gallery.hero_btn.isEnabled(),
    )
    emitted: list[int] = []
    panel.heroPhotoChanged.connect(emitted.append)
    panel.photo_gallery._on_use_as_hero()
    check(
        "choosing the photo stores it as the recipe photo",
        get_recipe(conn, recipe_id).hero_photo == relative_photo,
        get_recipe(conn, recipe_id).hero_photo,
    )
    check(
        "the panel announces the new recipe photo",
        emitted == [recipe_id],
        f"got {emitted}",
    )
    panel.photo_gallery._refresh_display()
    check(
        "the gallery caption marks the recipe photo",
        "recipe photo" in panel.photo_gallery.caption_label.text(),
        panel.photo_gallery.caption_label.text(),
    )

    # =====================================================================
    print("== deleting a firing test keeps shared photos ==")
    # =====================================================================
    class _DeleteBox(FakeMessageBox):
        @classmethod
        def question(cls, *_a, **_k):
            return RealQMessageBox.StandardButton.Yes

    original_panel_box = firing_history_panel.QMessageBox
    firing_history_panel.QMessageBox = _DeleteBox
    try:
        panel._on_delete_clicked(hero_test_id)
    finally:
        firing_history_panel.QMessageBox = original_panel_box
    check(
        "deleting a firing test keeps its photo when the recipe uses it too",
        (folder / "tile.jpg").is_file()
        and get_recipe(conn, recipe_id).hero_photo == relative_photo
        and get_firing_test(conn, hero_test_id) is None,
        f"file={(folder / 'tile.jpg').is_file()} hero={get_recipe(conn, recipe_id).hero_photo}",
    )
    (folder / "only-this-test.jpg").write_bytes(b"own photo")
    own_relative = f"recipe_files/{recipe_id}/only-this-test.jpg"
    own_test_id = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired="2026-02-03",
            cone_fired="6",
            photo_paths=[own_relative],
        ),
    )
    panel.refresh()
    firing_history_panel.QMessageBox = _DeleteBox
    try:
        panel._on_delete_clicked(own_test_id)
    finally:
        firing_history_panel.QMessageBox = original_panel_box
    check(
        "deleting a firing test removes a photo that nothing else uses",
        not (folder / "only-this-test.jpg").exists(),
        str((folder / "only-this-test.jpg").exists()),
    )

    # =====================================================================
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
