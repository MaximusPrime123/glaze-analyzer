"""
Kiln loads: one firing that holds many glaze tests, plus "repeat last firing".

Why this suite exists: every firing test used to carry its own copy of the
date/cone/atmosphere/schedule, so one kiln load looked like several unrelated
firings that happened to share a date. A load is now its own row, tests point
at it, and the kiln log can answer "how did that load come out?".

Deliberate history rule under test: tests recorded before loads existed stay
unlinked (shown as standalone), never guessed into groups.

Run: python tests/verify_firings.py
"""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.firings import (
    Firing,
    add_firing,
    attach_test,
    delete_firing,
    detach_test,
    firing_for_test,
    firing_ids_for_tests,
    firings_by_id,
    format_load,
    get_firing,
    list_firings,
    repeat_last_firing,
    test_counts_by_firing,
    tests_for_firing,
    update_firing,
)
from core.models import (
    ClayBody,
    FiringTest,
    Recipe,
    add_clay_body,
    add_firing_test,
    get_firing_test,
    list_materials,
    save_recipe,
)
from support import seeded_conn
from ui_dialog_support import table_state
from ui.kiln_log_screen import COL_LOAD as LOG_COL_LOAD
from ui.kiln_log_screen import STANDALONE_LOAD, KilnLogScreen
from ui.firing_history_panel import COL_LOAD as HISTORY_COL_LOAD
from ui.firing_history_panel import FiringHistoryPanel
import ui.firing_load_dialog as firing_load_dialog
import ui.firing_test_dialog as firing_test_dialog
from ui.firing_load_dialog import FiringLoadDialog
from ui.firing_test_dialog import FiringTestDialog

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
        return True
    FAIL.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


class FakeMessageBox:
    """Records warnings instead of blocking on a modal box."""

    boxes: list[tuple[str, str, str]] = []

    @classmethod
    def reset(cls) -> None:
        cls.boxes = []

    @classmethod
    def warning(cls, parent, title, text, *args, **kwargs):
        cls.boxes.append(("warning", title, text))
        return None


SCHEDULE = [
    {"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20},
    {"rate_c_per_hour": 80, "target_c": 1225, "hold_min": 0},
]


def make_recipe(conn, name: str) -> int:
    materials = [m for m in list_materials(conn) if m.oxide_analysis][:2]
    return save_recipe(
        conn,
        Recipe(
            id=None,
            name=name,
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="",
        ),
        [(m.id, 60.0 if i == 0 else 40.0, "percent", False) for i, m in enumerate(materials)],
    )


def main() -> int:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("firings")

    recipe_a = make_recipe(conn, "Floating Blue")
    recipe_b = make_recipe(conn, "Tenmoku")

    print("== loads store, order and round-trip ==")
    load_one = add_firing(
        conn,
        Firing(
            id=None,
            date_fired="2026-02-01",
            cone_fired="6",
            atmosphere="Oxidation",
            kiln="Skutt 1027",
            notes="Top shelf, slow cool",
            schedule=SCHEDULE,
        ),
    )
    load_two = add_firing(
        conn, Firing(id=None, date_fired="2026-03-01", cone_fired="10", atmosphere="Reduction")
    )
    load_undated = add_firing(conn, Firing(id=None, cone_fired="04"))
    order = [firing.id for firing in list_firings(conn)]
    check("newest load comes first", order[0] == load_two, str(order))
    check("undated loads sort last", order[-1] == load_undated, str(order))

    stored = get_firing(conn, load_one)
    check(
        "a load keeps its date, cone, kiln, notes and schedule",
        stored is not None
        and stored.cone_fired == "6"
        and stored.kiln == "Skutt 1027"
        and stored.notes == "Top shelf, slow cool"
        and stored.schedule == SCHEDULE,
        repr(stored),
    )
    check(
        "its label reads like a firing",
        format_load(stored) == "2026-02-01 · cone 6 · Oxidation · Skutt 1027",
        format_load(stored),
    )

    stored.kiln = "Skutt 1027 (bottom)"
    update_firing(conn, stored)
    check("an edited load is saved", get_firing(conn, load_one).kiln.endswith("(bottom)"))

    print("== tests attach to a load ==")
    test_a1 = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_a,
            date_fired="2026-02-01",
            cone_fired="6",
            atmosphere="Oxidation",
            surface_result="Glossy",
        ),
    )
    test_a2 = add_firing_test(
        conn,
        FiringTest(id=None, recipe_id=recipe_a, date_fired="2026-04-01", cone_fired="6"),
    )
    test_b1 = add_firing_test(
        conn, FiringTest(id=None, recipe_id=recipe_b, date_fired="2026-02-15", cone_fired="10")
    )

    check("a fresh test has no load", firing_for_test(conn, test_a1) is None)
    attach_test(conn, test_a1, load_one)
    attach_test(conn, test_b1, load_one)
    check("the test reports its load", firing_for_test(conn, test_a1).id == load_one)
    check(
        "one query maps every linked test",
        firing_ids_for_tests(conn) == {test_a1: load_one, test_b1: load_one},
        str(firing_ids_for_tests(conn)),
    )
    check(
        "the load counts its tests",
        test_counts_by_firing(conn) == {load_one: 2},
        str(test_counts_by_firing(conn)),
    )
    check(
        "tests_for_firing lists them",
        {test.id for test in tests_for_firing(conn, load_one)} == {test_a1, test_b1},
        str([t.id for t in tests_for_firing(conn, load_one)]),
    )
    detach_test(conn, test_b1)
    check("detaching unlinks without deleting", get_firing_test(conn, test_b1) is not None and firing_for_test(conn, test_b1) is None)
    try:
        attach_test(conn, test_a1, 999999)
        check("attaching to a missing load is refused", False, "no error")
    except ValueError:
        check("attaching to a missing load is refused", True)

    print("== deleting a load keeps its results ==")
    attach_test(conn, test_a2, load_two)
    delete_firing(conn, load_two)
    check("the test outlives the load", get_firing_test(conn, test_a2) is not None)
    check("and is unlinked rather than dangling", firing_for_test(conn, test_a2) is None)

    print("== repeat last firing ==")
    unfired_recipe = make_recipe(conn, "Never Fired")
    check(
        "an unfired recipe has nothing to repeat",
        repeat_last_firing(conn, unfired_recipe) == {},
        str(repeat_last_firing(conn, unfired_recipe)),
    )
    body_id = add_clay_body(conn, ClayBody(id=None, name="Test Stoneware", coe=58.0))
    latest = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=recipe_a,
            date_fired="2026-05-01",
            cone_fired="6",
            atmosphere="Reduction",
            clay_body_id=body_id,
            application="Dip",
            coats=2,
            specific_gravity=1.42,
            schedule=SCHEDULE,
        ),
    )
    attach_test(conn, latest, load_one)
    defaults = repeat_last_firing(conn, recipe_a)
    check(
        "the setup fields are carried over",
        defaults.get("cone_fired") == "6"
        and defaults.get("atmosphere") == "Reduction"
        and defaults.get("clay_body_id") == body_id
        and defaults.get("application") == "Dip"
        and defaults.get("coats") == 2
        and abs(defaults.get("specific_gravity") - 1.42) < 1e-9
        and defaults.get("schedule") == SCHEDULE,
        str(defaults),
    )
    check("the load is carried over too", defaults.get("firing_id") == load_one, str(defaults.get("firing_id")))
    check("the date is today, not the old firing's", defaults.get("date_fired") == date.today().isoformat(), str(defaults.get("date_fired")))
    check(
        "the fired recipe version is NOT carried over",
        "recipe_revision_id" not in defaults,
        str(sorted(defaults)),
    )

    print("== firing dialog: choosing a load ==")
    dialog = FiringTestDialog(conn, recipe_a)
    check(
        "a new test defaults to standalone",
        dialog.load_combo.currentData() is None,
        str(dialog.load_combo.currentData()),
    )
    check("every load is offered", dialog.load_combo.count() == len(list_firings(conn)) + 2, str(dialog.load_combo.count()))
    check("the repeat action is offered for a new test", dialog.repeat_btn.isVisibleTo(dialog) and dialog.repeat_btn.isEnabled())

    index = dialog.load_combo.findData(load_one)
    dialog.load_combo.setCurrentIndex(index)
    check(
        "picking a load mirrors its date and cone",
        dialog.date_edit.text() == "2026-02-01" and dialog.cone_edit.text() == "6",
        f"{dialog.date_edit.text()} / {dialog.cone_edit.text()}",
    )
    check("picking a load mirrors its schedule", len(dialog.schedule_editor.schedule()) == 2)
    dialog._on_accept()
    saved = dialog.saved_test
    check("the saved test is linked to the load", saved is not None and firing_for_test(conn, saved.id).id == load_one)

    edit_dialog = FiringTestDialog(conn, recipe_a, existing_test=get_firing_test(conn, saved.id))
    check("edit mode preselects the load", edit_dialog.load_combo.currentData() == load_one)
    edit_dialog.load_combo.setCurrentIndex(0)
    edit_dialog._on_accept()
    check(
        "choosing standalone clears the link",
        firing_for_test(conn, saved.id) is None,
        str(firing_for_test(conn, saved.id)),
    )

    repeat_dialog = FiringTestDialog(conn, recipe_a)
    repeat_dialog._on_repeat_last_firing()
    check(
        "the repeat action copies the last setup",
        repeat_dialog.cone_edit.text() == "6"
        and repeat_dialog.atmosphere_combo.currentText() == "Reduction"
        and repeat_dialog.application_combo.currentText() == "Dip"
        and repeat_dialog.coats_spin.value() == 2
        and len(repeat_dialog.schedule_editor.schedule()) == 2,
    )
    check(
        "and selects the load it came from",
        repeat_dialog.load_combo.currentData() == load_one,
        str(repeat_dialog.load_combo.currentData()),
    )
    check("a note explains what was copied", not repeat_dialog.repeat_note.isHidden())

    print("== load dialog ==")
    load_dialog = FiringLoadDialog(conn)
    load_dialog.date_edit.setText("2026-06-01")
    load_dialog.cone_edit.setText("6")
    load_dialog.kiln_edit.setText("Test kiln")
    load_dialog.schedule_editor.set_schedule(SCHEDULE)
    load_dialog._on_accept()
    check(
        "a new load saves with its schedule",
        load_dialog.saved_firing is not None
        and load_dialog.saved_firing.id is not None
        and get_firing(conn, load_dialog.saved_firing.id).schedule == SCHEDULE,
    )

    bad_dialog = FiringLoadDialog(conn)
    bad_dialog.schedule_editor.set_schedule([{"rate_c_per_hour": 0, "target_c": 600, "hold_min": 0}])
    original_box = firing_load_dialog.QMessageBox
    firing_load_dialog.QMessageBox = FakeMessageBox
    FakeMessageBox.reset()
    try:
        bad_dialog._on_accept()
    finally:
        firing_load_dialog.QMessageBox = original_box
    check("an invalid schedule refuses to save a load", bad_dialog.saved_firing is None)
    check(
        "and says which step is wrong",
        bool(FakeMessageBox.boxes) and "Step 1" in FakeMessageBox.boxes[0][2],
        str(FakeMessageBox.boxes),
    )

    print("== the dialog's \"New load\" path ==")
    new_load_id = add_firing(
        conn, Firing(id=None, date_fired="2026-07-01", cone_fired="5", atmosphere="Neutral")
    )

    class FakeLoadDialog:
        """Stands in for the modal new-load dialog."""

        def __init__(self, conn, existing_firing=None, parent=None):
            self.saved_firing = Firing(
                id=new_load_id,
                date_fired="2026-07-01",
                cone_fired="5",
                atmosphere="Neutral",
            )
            FakeLoadDialog.opened += 1

        opened = 0

        def exec(self):
            return 1

    new_load_dialog = FiringTestDialog(conn, recipe_a)
    original_load_dialog = firing_test_dialog.FiringLoadDialog
    firing_test_dialog.FiringLoadDialog = FakeLoadDialog
    previous = new_load_dialog.load_combo.currentIndex()
    try:
        new_load_dialog.load_combo.setCurrentIndex(new_load_dialog.load_combo.findData(FiringTestDialog.NEW_LOAD))
    finally:
        firing_test_dialog.FiringLoadDialog = original_load_dialog
    check("the new-load entry opened a load dialog", FakeLoadDialog.opened == 1, str(FakeLoadDialog.opened))
    check(
        "the new load is selected afterwards",
        new_load_dialog.load_combo.currentData() == new_load_id,
        str(new_load_dialog.load_combo.currentData()),
    )
    check(
        "and its details are mirrored into the form",
        new_load_dialog.date_edit.text() == "2026-07-01" and new_load_dialog.cone_edit.text() == "5",
        f"{new_load_dialog.date_edit.text()} / {new_load_dialog.cone_edit.text()}",
    )
    check(
        "the sentinel itself is never left selected",
        new_load_dialog.load_combo.currentData() != FiringTestDialog.NEW_LOAD,
        str(previous),
    )

    print("== kiln log shows and filters loads ==")
    log = KilnLogScreen(conn)
    rows = {entry.firing_test.id: row for row, entry in enumerate(log.visible_entries())}

    # Make sure a linked test is visible (test_a1 is in load_one).
    attach_test(conn, test_a1, load_one)
    log.refresh()
    rows = {entry.firing_test.id: row for row, entry in enumerate(log.visible_entries())}
    load_text = log.table.item(rows[test_a1], LOG_COL_LOAD).text()
    check("a linked test names its load", "2026-02-01" in load_text and "cone 6" in load_text, load_text)
    check(
        "an unlinked test reads as standalone",
        log.table.item(rows[test_a2], LOG_COL_LOAD).text() == "\u2014",
        log.table.item(rows[test_a2], LOG_COL_LOAD).text(),
    )

    log.load_combo.setCurrentIndex(log.load_combo.findData(load_one))
    filtered = {entry.firing_test.id for entry in log.visible_entries()}
    check("the load filter keeps exactly that load", filtered == {test_a1, latest}, str(filtered))
    log.load_combo.setCurrentIndex(log.load_combo.findData(STANDALONE_LOAD))
    standalone = {entry.firing_test.id for entry in log.visible_entries()}
    check("standalone-only excludes linked tests", test_a1 not in standalone and test_a2 in standalone, str(standalone))
    log.load_combo.setCurrentIndex(0)
    log.search_edit.setText("skutt")
    check(
        "the load's kiln is searchable",
        {entry.firing_test.id for entry in log.visible_entries()} == {test_a1, latest},
        str([entry.firing_test.id for entry in log.visible_entries()]),
    )
    log.search_edit.setText("")

    print("== firing history shows the load ==")
    panel = FiringHistoryPanel(conn)
    panel.set_recipe(recipe_a)
    history_rows = {
        panel.table.item(row, 0).data(Qt.ItemDataRole.UserRole): row
        for row in range(panel.table.rowCount())
        if panel.table.item(row, 0) is not None
    }
    history_row = history_rows.get(latest)
    check("the firing has a history row", history_row is not None, str(history_rows))
    if history_row is not None:
        check(
            "the Load column names the load",
            "cone 6" in panel.table.item(history_row, HISTORY_COL_LOAD).text(),
            panel.table.item(history_row, HISTORY_COL_LOAD).text(),
        )
        panel.table.selectRow(history_row)
        details = panel.details_box.toPlainText()
        check("the details explain the load", "Kiln load" in details, details[:300])

    panel.resize(900, 460)
    panel.show()
    QApplication.processEvents()
    history_layout = table_state(panel.table)
    panel.close()
    check(
        "the firing history table keeps one-line rows with every cell readable",
        panel.table.rowCount() > 0
        and len(history_layout["row_heights"]) == 1
        and not panel.table.wordWrap()
        and history_layout["tooltips_present"],
        str(history_layout),
    )

    conn.close()

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILURES:")
        for name in FAIL:
            print(f"  - {name}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
