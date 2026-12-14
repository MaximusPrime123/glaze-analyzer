"""
The import window: the table, the button, and what a press does.

Why this suite exists: the window is the only way a phone recipe comes back,
and its button decides whether the file can be removed and its phone ids
recorded. The core plan is covered by verify_phone_import.py; this suite
checks the words the user reads and the press itself, with the message box
replaced by a recorder.

Run: python tests/verify_phone_import_dialog.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox as RealMessageBox

from core import models, phone_import
from core.database import get_connection
from core.models import Recipe
from core.seed import seed_materials
import ui.phone_copies_dialog as copies_module
import ui.phone_import_dialog as dialog_module
from ui.phone_copies_dialog import PhoneCopiesDialog
from ui.phone_import_dialog import PhoneImportDialog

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


def words(label) -> str:
    """The words a warning label shows, with its links and escaping removed."""
    return unescape(re.sub(r"<[^>]+>", "", label.text()))


class Messages:
    """Stands in for QMessageBox: records the boxes instead of showing them."""

    # The dialog compares the answer with QMessageBox.StandardButton.Yes, so
    # the stand-in carries the real enum.
    StandardButton = RealMessageBox.StandardButton

    def __init__(self) -> None:
        self.shown: list[str] = []
        self.asked: list[str] = []
        self.answer = True

    def information(self, _parent, _title: str, text: str) -> None:
        self.shown.append(text)

    def warning(self, _parent, _title: str, text: str) -> None:
        self.shown.append("WARNING: " + text)

    def question(self, _parent, _title: str, text, _buttons=None, _default=None):
        self.asked.append(text)
        return (
            RealMessageBox.StandardButton.Yes
            if self.answer
            else RealMessageBox.StandardButton.No
        )


def phone_file(
    folder: Path,
    name: str,
    amount: float,
    saved_at: int | None = None,
    material: str = "Silica",
    phone_id: str = "phone-a",
    with_cobalt: bool = True,
    materials: str | None = "builtin",
    notes: str | None = None,
    tags: str | None = None,
    batch_weight: float | None = None,
    batch_unit: str = "g",
    unit: str | None = None,
) -> Path:
    items = [{"name": material, "amount": amount}]
    if with_cobalt:
        items.append({"name": "Cobalt Oxide", "amount": 1, "isAddition": True})
    recipe = {
        "id": phone_id,
        "name": "Floating Blue",
        "cone": "cone 6",
        "items": items,
    }
    if saved_at is not None:
        recipe["savedAt"] = saved_at
    if unit is not None:
        recipe["unit"] = unit
    if notes is not None:
        recipe["notes"] = notes
    if tags is not None:
        recipe["tags"] = tags
    if batch_weight is not None:
        recipe["batchWeight"] = batch_weight
        recipe["batchWeightUnit"] = batch_unit
    data = {
        "format": "glaze-phone-recipes",
        "version": 1,
        "made": "2026-12-10",
        "recipes": [recipe],
    }
    if materials is not None:
        data["materials"] = materials
    path = folder / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def cell(dialog: PhoneImportDialog, row: int, column: int) -> str:
    item = dialog.table.item(row, column)
    return item.text() if item is not None else ""


def tick_row(dialog: PhoneImportDialog, row: int, checked: bool = True) -> None:
    """Tick one recipe's replace box, as a person would."""
    item = dialog.table.item(row, 3)
    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)


folder = Path(tempfile.mkdtemp(prefix="phone_dialog_"))
app = QApplication.instance() or QApplication([])
conn = get_connection(folder / "test.db")
seed_materials(conn)
silica = models.get_material_by_name(conn, "Silica")
cobalt = models.get_material_by_name(conn, "Cobalt Oxide")
recipe_id = models.save_recipe(
    conn,
    Recipe(id=None, name="Floating Blue", target_cone="cone 6"),
    [(silica.id, 25.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
)

messages = Messages()
dialog_module.QMessageBox = messages

try:
    print("== a file whose recipe is already here ==")
    first = phone_file(folder, "phone-recipes-2026-12-10.json", 25.0)
    dialog = PhoneImportDialog(conn)
    check("the file is read", dialog.load_file(first) is True)
    check("the file name and day show", "made 2026-12-10" in dialog.path_label.text(),
          dialog.path_label.text())
    check("one row is shown", dialog.table.rowCount() == 1, str(dialog.table.rowCount()))
    check("the recipe is named", cell(dialog, 0, 0) == "Floating Blue", cell(dialog, 0, 0))
    check(
        "the row says nothing is to be done",
        cell(dialog, 0, 1) == "Already in your library, the same rows — nothing to do",
        cell(dialog, 0, 1),
    )
    check("no material is missing", cell(dialog, 0, 2) == "", cell(dialog, 0, 2))
    check(
        "a recipe with nothing to replace gets no tick",
        dialog.table.item(0, 3).data(Qt.ItemDataRole.CheckStateRole) is None,
    )
    check(
        "the summary offers the press",
        dialog.summary_label.text()
        == "1 recipe(s) in the file. Nothing to change. Press Bring these in to "
        "record this file and remove it.",
        dialog.summary_label.text(),
    )
    check("Bring these in is enabled", dialog.import_button.isEnabled())

    print("== pressing it ==")
    dialog.do_import()
    check("a message is shown", len(messages.shown) == 1, str(messages.shown))
    text = messages.shown[-1] if messages.shown else ""
    check("the message says the file was removed",
          f"The file {first.name} was removed" in text, text)
    check(
        "the message says the recipe is already here, not skipped",
        "1 already in your library" in text and "skipped" not in text,
        text,
    )
    check("the file is gone", not first.exists())
    kept = folder / "phone_imports" / first.name
    check("a copy of the file is kept", kept.exists(), str(kept))
    check(
        "the copy can be read again",
        kept.exists()
        and json.loads(kept.read_text(encoding="utf-8"))["format"] == "glaze-phone-recipes",
    )
    check(
        "the copy is linked to the import, for an undo to offer it",
        conn.execute(
            "SELECT copy_path FROM phone_import_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()["copy_path"]
        == str(kept),
        str(
            conn.execute(
                "SELECT copy_path FROM phone_import_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()["copy_path"]
        ),
    )
    check(
        "the message says where the copy is",
        "phone_imports" in text and first.name in text,
        text,
    )
    stored = conn.execute(
        "SELECT recipe_id, saved_at FROM phone_imports WHERE phone_id = 'phone-a'"
    ).fetchone()
    check("the phone id is recorded", stored is not None and stored["recipe_id"] == recipe_id,
          str(dict(stored) if stored is not None else None))

    print("== the same recipe, changed on the phone ==")
    edited = phone_file(folder, "phone-recipes-2026-12-11.json", 30.0, saved_at=1765500000000)
    dialog2 = PhoneImportDialog(conn)
    check("the changed file is read", dialog2.load_file(edited) is True)
    check(
        "the changed rows update the recipe that came in before",
        cell(dialog2, 0, 1) == "Update the recipe this phone recipe came in as before",
        cell(dialog2, 0, 1),
    )
    check("Bring these in is enabled for the change", dialog2.import_button.isEnabled())

    # The change itself, before the press: a small table names each row and
    # field the update would write over the copy here.
    dialog2.table.selectRow(0)
    app.processEvents()
    change_rows = [
        [dialog2.change_table.item(row, column).text() for column in range(3)]
        for row in range(dialog2.change_table.rowCount())
    ]
    check(
        "the selected update lists the row it would change",
        not dialog2.change_table.isHidden()
        and change_rows == [["Silica", "25 %", "30 %"]],
        str(change_rows),
    )
    headings = [
        dialog2.change_table.horizontalHeaderItem(column).text()
        for column in range(dialog2.change_table.columnCount())
    ]
    check(
        "the table says which side is which",
        headings == ["What", "Your copy", "From the phone"],
        str(headings),
    )
    check(
        "the pane drops the lines the table repeats",
        dialog2.changes_label.isHidden()
        and dialog2.rows_label.text()
        == "At a batch of 1000 g. The base rows add up to 30 %. "
        "The additions add 1 % more.",
        dialog2.rows_label.text(),
    )
    # At the window's small size, with the total warning and the change table
    # both up, the recipes table must still show its own row, and the table
    # must sit right under it.
    dialog2.resize(976, 659)
    dialog2.show()
    for _ in range(5):
        app.processEvents()
    floor = (
        dialog2.table.horizontalHeader().height()
        + 3 * dialog2.table.verticalHeader().defaultSectionSize()
    )
    check(
        "the recipes table sets a floor of three rows",
        dialog2.table.minimumHeight() >= floor,
        f"minimum {dialog2.table.minimumHeight()} / floor {floor}",
    )
    check(
        "so the row stays readable when the warning and table show",
        dialog2.table.viewport().height() >= dialog2.table.rowHeight(0),
        f"viewport {dialog2.table.viewport().height()} / row {dialog2.table.rowHeight(0)}",
    )
    gap = dialog2.change_table.y() - (dialog2.table.y() + dialog2.table.height())
    check(
        "the change table sits right under the recipes",
        -2 <= gap <= 12,
        f"gap {gap}",
    )

    dialog2.table.clearSelection()
    app.processEvents()
    check(
        "the change table goes when no row is chosen",
        dialog2.change_table.isHidden(),
    )
    dialog2.table.selectRow(0)
    app.processEvents()
    from datetime import datetime as _dt

    check(
        "the row shows the phone's save time",
        cell(dialog2, 0, 5) == _dt.fromtimestamp(1765500000000 / 1000).strftime("%Y-%m-%d %H:%M"),
        cell(dialog2, 0, 5),
    )
    dialog2.do_import()
    check("the message says it updated", "1 updated." in messages.shown[-1], messages.shown[-1])
    check("the file is gone", not edited.exists())
    names = [r.name for r in models.list_recipes(conn)]
    check("no copy was added", names == ["Floating Blue"], str(names))
    changed = models.get_recipe(conn, recipe_id)
    check("the new amount is written", changed.items[0].amount == 30.0, str(changed.items[0].amount))
    check("one history entry records the change",
          len(models.list_recipe_revisions(conn, recipe_id)) == 2,
          str(len(models.list_recipe_revisions(conn, recipe_id))))

    print("== an older copy of the same recipe ==")
    older = phone_file(folder, "phone-recipes-2026-12-09.json", 12.0, saved_at=1000)
    dialog3 = PhoneImportDialog(conn)
    check("the older file is read", dialog3.load_file(older) is True)
    check(
        "the row says it is older",
        cell(dialog3, 0, 1) == "Older than the copy in your library — kept as it is",
        cell(dialog3, 0, 1),
    )
    here_time = _dt.fromtimestamp(1765500000000 / 1000).strftime("%Y-%m-%d %H:%M")
    check(
        "an older row shows both times",
        cell(dialog3, 0, 5)
        == _dt.fromtimestamp(1000 / 1000).strftime("%Y-%m-%d %H:%M") + " — here: " + here_time,
        cell(dialog3, 0, 5),
    )
    check("the button can still record the file", dialog3.import_button.isEnabled())
    check(
        "the older recipe gets its own tick, unticked",
        dialog3.table.item(0, 3).checkState() == Qt.CheckState.Unchecked,
        str(dialog3.table.item(0, 3).checkState()),
    )
    dialog3.table.selectRow(0)
    app.processEvents()
    check(
        "an older row lists the rows its tick would change",
        not dialog3.change_table.isHidden()
        and [
            dialog3.change_table.item(line, 0).text()
            for line in range(dialog3.change_table.rowCount())
        ]
        == ["Silica"],
        str([
            dialog3.change_table.item(line, 0).text()
            for line in range(dialog3.change_table.rowCount())
        ]),
    )
    check(
        "and it shows your copy and the older phone's",
        dialog3.change_table.item(0, 1).text() == "30 %"
        and dialog3.change_table.item(0, 2).text() == "12 %",
        dialog3.change_table.item(0, 1).text()
        + " / "
        + dialog3.change_table.item(0, 2).text(),
    )
    dialog3.do_import()
    check("the message says the older copy was kept",
          "1 older copy kept as it is" in messages.shown[-1], messages.shown[-1])
    check("the file stays, so a slow phone clock loses nothing", older.exists())
    check(
        "the message says why the file stays",
        "older than the copy here" in messages.shown[-1],
        messages.shown[-1],
    )
    check("the rows did not change", models.get_recipe(conn, recipe_id).items[0].amount == 30.0)

    # The phone's clock was behind, but the user can still take its copy.
    messages.answer = True
    tick_row(dialog3, 0)
    check(
        "a tick turns the older row into an update",
        cell(dialog3, 0, 1) == "Update the recipe this phone recipe came in as before",
        cell(dialog3, 0, 1),
    )
    check(
        "and the question shows the amount that would replace the copy",
        any("Silica 30 % \u2192 12 %" in text for text in messages.asked),
        str(messages.asked[-1:]),
    )
    dialog3.do_import()
    check(
        "the phone's older amount is written",
        models.get_recipe(conn, recipe_id).items[0].amount == 12.0,
        str(models.get_recipe(conn, recipe_id).items[0].amount),
    )
    check("and then the file is gone", not older.exists())

    print("== the recipe was edited here after the last import ==")
    models.save_recipe(
        conn,
        Recipe(
            id=recipe_id,
            name="Floating Blue",
            target_cone="cone 6",
            notes="typed here",
        ),
        [(silica.id, 44.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )
    clash = phone_file(
        folder,
        "phone-recipes-2026-12-12.json",
        50.0,
        saved_at=1765600000000,
        notes="from phone",
        tags="blue, matte",
        batch_weight=2000,
    )
    dialog3b = PhoneImportDialog(conn)
    check("the newer file is read", dialog3b.load_file(clash) is True)
    check(
        "the row says the copy changed here",
        cell(dialog3b, 0, 1)
        == "Your copy changed here since the last import — kept as it is",
        cell(dialog3b, 0, 1),
    )
    tick = dialog3b.table.item(0, 3)
    check(
        "the recipe gets its own tick, unticked",
        tick is not None
        and tick.data(Qt.ItemDataRole.CheckStateRole) is not None
        and tick.checkState() == Qt.CheckState.Unchecked,
        str(tick.checkState()) if tick is not None else "no item",
    )
    check(
        "the column says what the tick does",
        dialog3b.table.horizontalHeaderItem(3).text() == "Replace?",
        dialog3b.table.horizontalHeaderItem(3).text(),
    )
    widths = sum(dialog3b.table.columnWidth(column) for column in range(4))
    check(
        "the window is wide enough for the Replace? column",
        widths <= dialog3b.width() - 60,
        f"columns take {widths} of {dialog3b.width()}",
    )

    check("the button is off until the user answers",
          not dialog3b.import_button.isEnabled())
    check("the summary says nothing will be written",
          "changed here since the last import" in dialog3b.summary_label.text(),
          dialog3b.summary_label.text())
    check("the file is kept", clash.exists())

    print("== what the selected row would change ==")
    dialog3b.table.selectRow(0)
    preview = dialog3b.changes_label.text()
    check("the preview names the note here", "typed here" in preview, preview)
    check("and the note from the phone", "from phone" in preview, preview)
    check("and the batch", "2000 g" in preview, preview)
    check("and the tags", "blue,matte" in preview, preview)

    messages.answer = False
    tick_row(dialog3b, 0)
    check(
        "a refused replace leaves the tick off",
        dialog3b.table.item(0, 3).checkState() == Qt.CheckState.Unchecked,
        str(dialog3b.table.item(0, 3).checkState()),
    )
    check("and nothing is written", not dialog3b.import_button.isEnabled())
    check(
        "the question shows both notes",
        any("typed here" in text and "from phone" in text for text in messages.asked),
        str(messages.asked),
    )
    check(
        "the question names the row that changes",
        any("Silica 44 % \u2192 50 %" in text for text in messages.asked),
        str(messages.asked),
    )
    messages.answer = True
    tick_row(dialog3b, 0)
    check(
        "a tick makes it an update",
        cell(dialog3b, 0, 1) == "Update the recipe this phone recipe came in as before",
        cell(dialog3b, 0, 1),
    )
    check("the button is on after the tick", dialog3b.import_button.isEnabled())
    dialog3b.do_import()
    check("the message says it updated", "1 updated." in messages.shown[-1], messages.shown[-1])
    check(
        "the message says the note changed, as a sentence",
        ". Note, tags and batch size changed." in messages.shown[-1],
        messages.shown[-1],
    )
    newest_history = dialog3b.history.item(0, 2).text()
    check(
        "the history line names the changed fields",
        "note, tags and batch size changed" in newest_history,
        newest_history,
    )

    check("the file is gone", not clash.exists())
    check("the phone's rows replaced the edit",
          models.get_recipe(conn, recipe_id).items[0].amount == 50.0,
          str(models.get_recipe(conn, recipe_id).items[0].amount))

    print("== a note changed here, with the rows the same ==")
    models.save_recipe(
        conn,
        Recipe(
            id=recipe_id,
            name="Floating Blue",
            target_cone="cone 6",
            notes="newer here",
            tags="blue,matte",
            batch_weight=2000.0,
            batch_weight_unit="g",
        ),
        [(silica.id, 50.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )
    note_only = phone_file(
        folder,
        "phone-recipes-2026-12-13.json",
        50.0,
        saved_at=1765650000000,
        notes="older phone note",
        tags="blue, matte",
        batch_weight=2000,
    )
    dialog_note = PhoneImportDialog(conn)
    check("the note-only file is read", dialog_note.load_file(note_only) is True)
    check(
        "the row says the copy changed here",
        cell(dialog_note, 0, 1)
        == "Your copy changed here since the last import — kept as it is",
        cell(dialog_note, 0, 1),
    )
    check(
        "the button is off until the user answers",
        not dialog_note.import_button.isEnabled(),
    )
    messages.answer = False
    tick_row(dialog_note, 0)
    check(
        "the question shows both notes",
        any("newer here" in text and "older phone note" in text for text in messages.asked),
        str(messages.asked[-1:] if messages.asked else []),
    )
    check(
        "a No leaves the tick off",
        dialog_note.table.item(0, 3).checkState() == Qt.CheckState.Unchecked,
    )
    check(
        "the note here is still here",
        models.get_recipe(conn, recipe_id).notes == "newer here",
        models.get_recipe(conn, recipe_id).notes,
    )
    messages.answer = True
    tick_row(dialog_note, 0)
    dialog_note.do_import()
    check(
        "a tick takes the phone's note",
        models.get_recipe(conn, recipe_id).notes == "older phone note",
        models.get_recipe(conn, recipe_id).notes,
    )

    print("== two changed recipes, one tick ==")

    def write_pair(blue: float, second: float, saved: int) -> Path:
        pair = folder / "phone-recipes-pair.json"
        pair.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-14",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "phone-a",
                            "name": "Floating Blue",
                            "cone": "cone 6",
                            "savedAt": saved,
                            "items": [
                                {"name": "Silica", "amount": blue},
                                {"name": "Cobalt Oxide", "amount": 1, "isAddition": True},
                            ],
                        },
                        {
                            "id": "phone-second",
                            "name": "Second Glaze",
                            "cone": "cone 6",
                            "savedAt": saved,
                            "items": [
                                {"name": "Silica", "amount": second},
                                {"name": "Cobalt Oxide", "amount": 1, "isAddition": True},
                            ],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        return pair

    second_id = models.save_recipe(
        conn,
        Recipe(id=None, name="Second Glaze", target_cone="cone 6"),
        [(silica.id, 40.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )
    both = PhoneImportDialog(conn)
    check("the pair file is read", both.load_file(write_pair(60.0, 40.0, 1765700000000)) is True)
    check("the file holds two recipes", both.table.rowCount() == 2, str(both.table.rowCount()))
    both.do_import()
    check("both are written the first time", "1 updated" in messages.shown[-1], messages.shown[-1])

    models.save_recipe(
        conn,
        Recipe(id=recipe_id, name="Floating Blue", target_cone="cone 6"),
        [(silica.id, 45.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )
    models.save_recipe(
        conn,
        Recipe(id=second_id, name="Second Glaze", target_cone="cone 6"),
        [(silica.id, 55.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )

    clash2 = PhoneImportDialog(conn)
    check("the newer pair file is read", clash2.load_file(write_pair(80.0, 65.0, 1765800000000)) is True)
    check(
        "both changed recipes clash",
        cell(clash2, 0, 1).startswith("Your copy changed here")
        and cell(clash2, 1, 1).startswith("Your copy changed here"),
        cell(clash2, 0, 1) + " / " + cell(clash2, 1, 1),
    )
    check(
        "both have their own tick, unticked",
        all(
            clash2.table.item(row, 3).checkState() == Qt.CheckState.Unchecked
            for row in (0, 1)
        ),
    )
    check("nothing is enabled with no tick", not clash2.import_button.isEnabled())

    tick_row(clash2, 0)
    check(
        "the ticked row becomes an update",
        cell(clash2, 0, 1) == "Update the recipe this phone recipe came in as before",
        cell(clash2, 0, 1),
    )
    check(
        "the other row is left as it was",
        cell(clash2, 1, 1).startswith("Your copy changed here"),
        cell(clash2, 1, 1),
    )
    check("the button is on for the one ticked", clash2.import_button.isEnabled())

    clash2.do_import()
    check(
        "the ticked recipe takes the phone's rows",
        models.get_recipe(conn, recipe_id).items[0].amount == 80.0,
        str(models.get_recipe(conn, recipe_id).items[0].amount),
    )
    check(
        "the other keeps the copy done here",
        models.get_recipe(conn, second_id).items[0].amount == 55.0,
        str(models.get_recipe(conn, second_id).items[0].amount),
    )
    check(
        "the file is kept while one recipe is still in conflict",
        (folder / "phone-recipes-pair.json").exists(),
    )
    kept_message = messages.shown[-1]
    check(
        "the message names the unticked conflict",
        "still in conflict" in kept_message and "Replace?" in kept_message,
        kept_message,
    )
    check(
        "the message does not blame a missing material",
        "could not be matched" not in kept_message,
        kept_message,
    )

    print("== the newest file in Downloads is loaded by itself ==")
    downloads = folder / "Downloads"
    (downloads / "Mobile Devices").mkdir(parents=True)
    older_file = phone_file(
        downloads, "phone-recipes-2026-12-01.json", 30.0, phone_id="phone-old"
    )
    newer_file = phone_file(
        downloads / "Mobile Devices",
        "phone-recipes-2026-12-13.json",
        30.0,
        phone_id="phone-new",
    )
    os.utime(older_file, (1_000, 1_000))
    os.utime(newer_file, (2_000, 2_000))
    auto = PhoneImportDialog(conn)
    check("the newest file is found", auto.load_newest(downloads) is True)
    check(
        "it is the newer one from the subfolder",
        auto.path_label.text().startswith("phone-recipes-2026-12-13"),
        auto.path_label.text(),
    )
    check("the table is filled from it", auto.table.rowCount() == 1)
    check("choosing a file by hand still works", auto.load_file(older_file) is True)
    empty = folder / "empty-downloads"
    empty.mkdir()
    quiet = PhoneImportDialog(conn)
    check("an empty Downloads says so", quiet.load_newest(empty) is False)
    check(
        "and points at the picker",
        "choose the file" in quiet.path_label.text().lower(),
        quiet.path_label.text(),
    )

    print("== the window opens before the scan answers ==")
    # The scan of Downloads runs on its own thread, so the window is on screen
    # first: a very large Downloads folder must not keep it closed.
    early = PhoneImportDialog(conn)
    early.load_newest_when_shown(downloads)
    check(
        "the window says it is looking while it opens",
        "Looking in Downloads" in early.path_label.text(),
        early.path_label.text(),
    )
    early.show()
    deadline = time.time() + 10
    while time.time() < deadline and early.table.rowCount() == 0:
        app.processEvents()
        time.sleep(0.02)
    check(
        "the scan's answer fills the table",
        early.table.rowCount() == 1
        and early.path_label.text().startswith("phone-recipes-2026-12-13"),
        early.path_label.text(),
    )
    early.close()

    late = PhoneImportDialog(conn)
    late.load_newest_when_shown(empty)
    late.show()
    deadline = time.time() + 10
    while time.time() < deadline and late.path_label.text().startswith("Looking"):
        app.processEvents()
        time.sleep(0.02)
    check(
        "an empty Downloads says so when the scan ends",
        "choose the file" in late.path_label.text().lower()
        and late.table.rowCount() == 0,
        late.path_label.text(),
    )
    late.close()

    print("== a file chosen by hand beats a scan still running ==")
    # A scan that is slow on purpose: it waits here until the test lets it go,
    # so the choice below is made while the scan is still out.
    held = threading.Event()
    real_find = phone_import.find_newest_export

    def slow_find(folder_path, depth=3):
        held.wait(10)
        return real_find(folder_path, depth)

    picked = phone_file(
        folder, "phone-recipes-picked.json", 20.0, phone_id="phone-picked"
    )
    chooser = PhoneImportDialog(conn)
    phone_import.find_newest_export = slow_find
    real_chooser = dialog_module.QFileDialog

    class OneFile:
        @staticmethod
        def getOpenFileNames(*_args, **_kwargs):
            return [str(picked)], "Phone recipe file (*.json)"

    try:
        chooser.load_newest_when_shown(downloads)
        chooser.show()
        app.processEvents()
        dialog_module.QFileDialog = OneFile
        chooser.choose_file()
        check(
            "the file picked by hand fills the table at once",
            chooser.path_label.text().startswith("phone-recipes-picked.json")
            and chooser.table.rowCount() == 1,
            chooser.path_label.text(),
        )
        held.set()
        deadline = time.time() + 10
        while time.time() < deadline and chooser._scan_watch is not None and chooser._scan_watch.isActive():
            app.processEvents()
            time.sleep(0.02)
        check(
            "the scan's late answer does not replace the picked file",
            chooser.path_label.text().startswith("phone-recipes-picked.json")
            and chooser.table.rowCount() == 1,
            chooser.path_label.text(),
        )
    finally:
        held.set()
        phone_import.find_newest_export = real_find
        dialog_module.QFileDialog = real_chooser
        chooser.close()

    print("== a scan that dies does not leave the window looking ==")

    def broken_find(*_args, **_kwargs):
        raise RuntimeError("the scan died")

    failing = PhoneImportDialog(conn)
    phone_import.find_newest_export = broken_find
    try:
        failing.load_newest_when_shown(empty)
        failing.show()
        deadline = time.time() + 10
        while time.time() < deadline and failing.path_label.text().startswith("Looking"):
            app.processEvents()
            time.sleep(0.02)
        check(
            "a scan that dies asks for a file instead of looking forever",
            "choose the file" in failing.path_label.text().lower()
            and not failing._scan_watch.isActive(),
            failing.path_label.text(),
        )
    finally:
        phone_import.find_newest_export = real_find
        failing.close()

    # The same fallback when the thread ends before it can leave any answer.
    # The real scan is held open, so only the empty answer below can move the
    # window off its "Looking..." line.
    started = threading.Event()
    release = threading.Event()

    def held_find(folder_path, depth=3):
        started.set()
        release.wait(10)
        return real_find(folder_path, depth)

    silent = PhoneImportDialog(conn)
    phone_import.find_newest_export = held_find
    try:
        silent.load_newest_when_shown(empty)
        silent.show()
        deadline = time.time() + 10
        while time.time() < deadline and not started.is_set():
            app.processEvents()
            time.sleep(0.02)
        silent._scan_ended(
            threading.Thread(target=lambda: None), [], silent._file_choices
        )
        check(
            "a scan that ends with no answer also asks for a file",
            "choose the file" in silent.path_label.text().lower()
            and not silent._scan_watch.isActive(),
            silent.path_label.text(),
        )
    finally:
        release.set()
        phone_import.find_newest_export = real_find
        silent.close()

    print("== a material the library does not have ==")
    unknown = phone_file(
        folder,
        "phone-recipes-unknown.json",
        5.0,
        material="Unobtainium",
        phone_id="phone-unknown",
        with_cobalt=False,
    )
    dialog4 = PhoneImportDialog(conn)
    check("the file is read", dialog4.load_file(unknown) is True)
    check(
        "the row says it is skipped",
        cell(dialog4, 0, 1) == "Skip — no row matched a material in your library",
        cell(dialog4, 0, 1),
    )
    check("the missing material is named", cell(dialog4, 0, 2) == "Unobtainium", cell(dialog4, 0, 2))
    check("the button is off, so the file stays for another try",
          not dialog4.import_button.isEnabled())
    check("the file is still there", unknown.exists())

    print("== a file made with the built-in material list ==")
    check(
        "the window warns before the press",
        not dialog4.builtin_label.isHidden(),
    )
    warning = dialog4.builtin_label.text()
    check("the warning names the built-in list", "built-in material list" in warning, warning)
    check("the warning names the row that cannot match", "Unobtainium" in warning, warning)
    check(
        "the warning says the row is left out",
        "left out of its recipe" in warning,
        warning,
    )
    from_db = phone_file(
        folder,
        "phone-recipes-db.json",
        5.0,
        material="Silica",
        phone_id="phone-db",
        materials="database",
    )
    quiet_db = PhoneImportDialog(conn)
    check("the database file is read", quiet_db.load_file(from_db) is True)
    check("a database file does not warn", quiet_db.builtin_label.isHidden())

    print("== a file that does not say which list it used ==")
    silent = phone_file(
        folder,
        "phone-recipes-old.json",
        5.0,
        material="Unobtainium",
        phone_id="phone-silent",
        with_cobalt=False,
        materials=None,
    )
    old = PhoneImportDialog(conn)
    check("the old file is read", old.load_file(silent) is True)
    check("the window warns", not old.builtin_label.isHidden())
    old_warning = old.builtin_label.text()
    check(
        "the warning says the file does not say which list it used",
        "does not say which material list" in old_warning,
        old_warning,
    )
    check("the warning names the row", "Unobtainium" in old_warning, old_warning)
    quiet_silent = phone_file(
        folder,
        "phone-recipes-old-clean.json",
        5.0,
        material="Silica",
        phone_id="phone-silent-clean",
        with_cobalt=False,
        materials=None,
    )
    clean = PhoneImportDialog(conn)
    check("a clean old file is read", clean.load_file(quiet_silent) is True)
    check("it still warns that the list is unknown", not clean.builtin_label.isHidden())

    print("== the earlier imports ==")
    check("the window lists the imports already made", dialog4.history.rowCount() >= 4,
          str(dialog4.history.rowCount()))
    from_db.unlink()
    newest = PhoneImportDialog(conn)
    check("earlier imports are shown in a new window", newest.history.rowCount() >= 3,
          str(newest.history.rowCount()))
    files = [
        newest.history.item(row, 0).text() if newest.history.item(row, 0) else ""
        for row in range(newest.history.rowCount())
    ]
    check("one line names a file that came in",
          any(name.startswith("phone-recipes-") for name in files), str(files))
    changed_column = newest.history.item(0, 2).text() if newest.history.item(0, 2) else ""
    check("the line says what changed", bool(changed_column), changed_column)

    newest_run = conn.execute(
        "SELECT max(id) AS id FROM phone_import_runs"
    ).fetchone()["id"]
    conn.execute(
        "UPDATE phone_import_runs SET undone_at = datetime('now') WHERE id = ?",
        (newest_run,),
    )
    conn.commit()
    after_undo = PhoneImportDialog(conn)
    undone_text = after_undo.history.item(0, 2).text()
    check(
        "an undone import says so in the window",
        undone_text.endswith("\u2014 undone"),
        undone_text,
    )

    fresh = get_connection(folder / "fresh.db")
    try:
        seed_materials(fresh)
        bare = PhoneImportDialog(fresh)
        check("with no imports the table is hidden", bare.history.isHidden())
        check("and the label says so", "no phone file has come in yet" in bare.history_label.text(),
              bare.history_label.text())
    finally:
        fresh.close()
    print("== deleting the file from the window ==")
    drop = phone_file(folder, "phone-recipes-2026-12-07.json", 33.0, saved_at=1765400000000)
    dialog_del = PhoneImportDialog(conn)
    asked_before = len(messages.asked)
    dialog_del.delete_phone_file()
    check(
        "with no file the delete button asks nothing",
        len(messages.asked) == asked_before,
        str(messages.asked[asked_before:]),
    )
    check("and nothing is reported as deleted", dialog_del.summary_label.text() == "", dialog_del.summary_label.text())
    check("the delete button is off with no file", not dialog_del.delete_button.isEnabled())
    check(
        "the delete button has a clear name",
        dialog_del.delete_button.text() == "Delete the file",
        dialog_del.delete_button.text(),
    )
    check("the file is read", dialog_del.load_file(drop) is True)
    check("the delete button is on once a file is read", dialog_del.delete_button.isEnabled())
    check(
        "the material warning is up for this file",
        not dialog_del.builtin_label.isHidden(),
        dialog_del.builtin_label.text(),
    )
    messages.answer = False
    dialog_del.delete_phone_file()
    check("a No keeps the file", drop.exists())
    check(
        "the question says the recipe will not be brought in",
        "1 recipe in it will not be brought in" in messages.asked[-1],
        messages.asked[-1],
    )
    check("and the table keeps its rows", dialog_del.table.rowCount() == 1)
    messages.answer = True
    dialog_del.delete_phone_file()
    check("a Yes removes the file", not drop.exists())
    check("the table is cleared", dialog_del.table.rowCount() == 0)
    check("the import button is off again", not dialog_del.import_button.isEnabled())
    check(
        "the material warning is cleared",
        dialog_del.builtin_label.isHidden(),
        dialog_del.builtin_label.text(),
    )
    check(
        "and its words are gone",
        dialog_del.builtin_label.text() == "",
        dialog_del.builtin_label.text(),
    )
    check(
        "the window says what happened",
        "was deleted" in dialog_del.summary_label.text(),
        dialog_del.summary_label.text(),
    )
    check("and the button cannot be pressed twice", not dialog_del.delete_button.isEnabled())

    print("== a file the button must not delete ==")
    other = folder / "notes.json"
    other.write_text(
        json.dumps({"format": "glaze-phone-recipes", "version": 1, "recipes": []}),
        encoding="utf-8",
    )
    dialog_bad = PhoneImportDialog(conn)
    check("a file with another name is still read", dialog_bad.load_file(other) is True)
    messages.answer = True
    dialog_bad.delete_phone_file()
    bad_warning = messages.shown[-1]
    check(
        "the warning names the name as the reason",
        "not a phone recipe file" in bad_warning,
        bad_warning,
    )
    check(
        "and does not blame a move or a locked file",
        "moved" not in bad_warning and "open in another program" not in bad_warning,
        bad_warning,
    )
    check("the file stays where it is", other.exists())

    print("== a copy's line shows in full ==")
    models.save_recipe(
        conn,
        Recipe(id=None, name="Copper Red", target_cone="cone 10"),
        [(silica.id, 40.0, "percent", False)],
    )
    copy_file = folder / "phone-recipes-2026-12-08.json"
    copy_file.write_text(
        json.dumps(
            {
                "format": "glaze-phone-recipes",
                "version": 1,
                "made": "2026-12-08",
                "materials": "database",
                "recipes": [
                    {
                        "id": "phone-red",
                        "name": "Copper Red",
                        "cone": "cone 10",
                        "items": [{"name": "Silica", "amount": 45}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    dialog_copy = PhoneImportDialog(conn)
    check("the copy file is read", dialog_copy.load_file(copy_file) is True)
    line = cell(dialog_copy, 0, 1)
    check(
        "the copy's line names the new recipe in full",
        line.startswith(
            "Add as a copy, because a recipe with this name is already different:"
        )
        and '"Copper Red (phone)"' in line,
        line,
    )
    check(
        "the line wraps, so its row is taller than one line",
        dialog_copy.table.wordWrap()
        and dialog_copy.table.rowHeight(0)
        > dialog_copy.table.fontMetrics().height() + 4,
        f"row {dialog_copy.table.rowHeight(0)} high, "
        f"one line {dialog_copy.table.fontMetrics().height()}",
    )

    print("== the copies kept from phone files ==")
    copies_dir = folder / "copies_test"
    copies_conn = get_connection(copies_dir / "copies.db")
    try:
        empty = PhoneCopiesDialog(copies_conn)
        check(
            "with no copies the window says so",
            "No copies are kept yet" in empty.summary_label.text(),
            empty.summary_label.text(),
        )
        check("and offers nothing to clear", not empty.clear_button.isEnabled())
        check("and nothing to bring in", not empty.bring_button.isEnabled())
        check("and nothing to delete", not empty.delete_button.isEnabled())
        empty.bring_in()
        check("so it hands back no file", empty.chosen is None, str(empty.chosen))

        copies_folder = copies_dir / "phone_imports"
        copies_folder.mkdir(parents=True, exist_ok=True)
        for day in range(1, 8):
            path = copies_folder / f"phone-recipes-2026-12-0{day}.json"
            path.write_text("{\"format\": \"glaze-phone-recipes\"}", encoding="utf-8")
            os.utime(path, (1_700_000_000 + day * 60, 1_700_000_000 + day * 60))

        shown = PhoneCopiesDialog(copies_conn)
        check("every copy is listed", shown.table.rowCount() == 7, str(shown.table.rowCount()))
        check(
            "newest first",
            cell(shown, 0, 0) == "phone-recipes-2026-12-07.json",
            cell(shown, 0, 0),
        )
        check(
            "the summary says what clearing would do",
            "removes the 2 oldest" in shown.summary_label.text(),
            shown.summary_label.text(),
        )
        check("there is something to clear", shown.clear_button.isEnabled())

        class Answers:
            def __init__(self, answer):
                self.answer = answer
                self.asked: list[str] = []

            def question(self, _parent, _title, text, *_args):
                self.asked.append(text)
                return self.answer

        original_box = copies_module.QMessageBox
        refusing = Answers(copies_module.NO)
        copies_module.QMessageBox = refusing
        try:
            shown.clear_old()
        finally:
            copies_module.QMessageBox = original_box
        check("it asks first", len(refusing.asked) == 1, str(refusing.asked))
        check("a No keeps every copy", len(list(copies_folder.iterdir())) == 7)

        agreeing = Answers(copies_module.YES)
        copies_module.QMessageBox = agreeing
        try:
            shown.clear_old()
        finally:
            copies_module.QMessageBox = original_box
        left = sorted(path.name for path in copies_folder.iterdir())
        check("a Yes removes the old copies", len(left) == 5, str(left))
        check(
            "the newest five stay",
            left[0] == "phone-recipes-2026-12-03.json"
            and left[-1] == "phone-recipes-2026-12-07.json",
            str(left),
        )
        check(
            "the summary says what went",
            "Removed 2 copies. The newest 5 stay." in shown.summary_label.text(),
            shown.summary_label.text(),
        )
        check("nothing is left to clear", not shown.clear_button.isEnabled())
        check("the list is down to five", shown.table.rowCount() == 5, str(shown.table.rowCount()))

        # Bringing a copy in: the button hands the chosen file back and closes
        # with Accepted, and the window opens the import on it.
        again = PhoneCopiesDialog(copies_conn)
        check("there is something to bring in", again.bring_button.isEnabled())
        check(
            "the newest copy is picked for you",
            again.selected_copy() == copies_folder / "phone-recipes-2026-12-07.json",
            str(again.selected_copy()),
        )
        again.table.selectRow(2)
        picked = again.selected_copy()
        check(
            "picking a row picks that copy",
            picked == copies_folder / "phone-recipes-2026-12-05.json",
            str(picked),
        )
        again.bring_in()
        check("it hands that copy back", again.chosen == picked, str(again.chosen))
        check(
            "and closes as accepted",
            again.result() == copies_module.QDialog.DialogCode.Accepted,
            str(again.result()),
        )
        after_pick = PhoneCopiesDialog(copies_conn)
        check(
            "a fresh window starts with the newest again",
            after_pick.selected_copy() == copies_folder / "phone-recipes-2026-12-07.json",
            str(after_pick.selected_copy()),
        )
        check("and a copy is not removed by bringing it in", len(left) == 5, str(left))

        # Deleting just the one you picked, after asking.
        one = PhoneCopiesDialog(copies_conn)
        check("there is a way to delete one copy", one.delete_button.isEnabled())
        row = [path.name for path in one._copies].index(
            "phone-recipes-2026-12-05.json"
        )
        one.table.selectRow(row)
        target = one.selected_copy()
        check(
            "the selection is the copy to delete",
            target.name == "phone-recipes-2026-12-05.json",
            str(target),
        )
        one_no = Answers(copies_module.NO)
        copies_module.QMessageBox = one_no
        try:
            one.delete_selected()
        finally:
            copies_module.QMessageBox = original_box
        check("it asks before deleting one copy", len(one_no.asked) == 1, str(one_no.asked))
        check("the question names the file", target.name in one_no.asked[0], one_no.asked[0])
        check("a No keeps that copy", target.is_file())
        check("and the list still has five", one.table.rowCount() == 5)

        one_yes = Answers(copies_module.YES)
        copies_module.QMessageBox = one_yes
        try:
            one.delete_selected()
        finally:
            copies_module.QMessageBox = original_box
        check("a Yes removes just that copy", not target.is_file())
        check("the other four stay", len(list(copies_folder.iterdir())) == 4)
        check("the list is down to four", one.table.rowCount() == 4, str(one.table.rowCount()))
        check(
            "the summary names the file",
            one.summary_label.text() == "Removed phone-recipes-2026-12-05.json.",
            one.summary_label.text(),
        )
        check(
            "with four left there is nothing to clear",
            not one.clear_button.isEnabled(),
        )
    finally:
        copies_conn.close()

    print("== picking a material for a name the library does not have ==")
    pick_conn = get_connection(folder / "pick.db")
    try:
        seed_materials(pick_conn)
        pick_silica = models.get_material_by_name(pick_conn, "Silica")
        pick_file = phone_file(
            folder,
            "phone-recipes-pick.json",
            6.0,
            material="Obtainium",
            phone_id="phone-pick",
            with_cobalt=False,
            materials="database",
        )
        pick = PhoneImportDialog(pick_conn)
        check("the file is read", pick.load_file(pick_file) is True)
        check(
            "the row is skipped before a pick",
            cell(pick, 0, 1).startswith("Skip"),
            cell(pick, 0, 1),
        )
        box = pick.table.cellWidget(0, 2)
        check("the row offers a way to pick a material", box is not None)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check("one list for the one unknown name", len(combos) == 1, str(len(combos)))
        check(
            "the list starts at leaving it out",
            bool(combos) and combos[0].currentText() == "Leave it out",
            combos[0].currentText() if combos else "",
        )
        silica_position = combos[0].findData(pick_silica.id) if combos else -1
        check(
            "the list holds this library's materials",
            silica_position > 0,
            str(silica_position),
        )
        combos[0].setCurrentIndex(silica_position)
        check(
            "the row can come in after the pick",
            cell(pick, 0, 1) == "Add as a new recipe",
            cell(pick, 0, 1),
        )
        check("the name is no longer listed as missing", cell(pick, 0, 2) == "", cell(pick, 0, 2))
        check("the import button is on", pick.import_button.isEnabled())
        check(
            "the summary says it will be brought in",
            "1 will be brought in" in pick.summary_label.text(),
            pick.summary_label.text(),
        )
        # The answer outlives this window: the next file with that name needs
        # no click at all.
        another = PhoneImportDialog(pick_conn)
        next_file = phone_file(
            folder,
            "phone-recipes-next.json",
            7.0,
            material="Obtainium",
            phone_id="phone-next",
            with_cobalt=False,
            materials="database",
        )
        check("the next file is read in a new window", another.load_file(next_file) is True)
        next_box = another.table.cellWidget(0, 2)
        next_labels = (
            next_box.findChildren(dialog_module.QLabel) if next_box is not None else []
        )
        check(
            "a name answered before needs no click",
            cell(another, 0, 1) == "Add as a new recipe",
            cell(another, 0, 1),
        )
        check(
            "and the row says the answer was saved",
            any("saved answer" in label.text() for label in next_labels),
            str([label.text() for label in next_labels]),
        )

        # A pick is saved for the next file, so the row keeps a saved-answer
        # line here too: the answer can be changed or forgotten in this
        # window, not only in the file that comes next.
        box = pick.table.cellWidget(0, 2)
        pick_labels = box.findChildren(dialog_module.QLabel) if box is not None else []
        pick_combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check(
            "a pick keeps a saved-answer line on the row",
            any("saved answer" in label.text() for label in pick_labels),
            str([label.text() for label in pick_labels]),
        )
        check(
            "and shows the material the pick chose",
            bool(pick_combos) and pick_combos[0].currentText() == "Silica",
            pick_combos[0].currentText() if pick_combos else "no list",
        )

        # A name the library does not have can be made into a material here,
        # so the plan, the file and the ticks are not lost.
        asked: list[str] = []
        answer = {"accept": True}

        class FakeAddMaterial:
            def __init__(self, cache, initial_name="", existing_material=None, parent=None):
                self.cache = cache
                asked.append(initial_name)
                self.created_material = None

            def exec(self):
                if not answer["accept"]:
                    return 0
                models.add_material(
                    self.cache.conn,
                    models.Material(id=None, name=asked[-1], category="other"),
                )
                self.created_material = models.get_material_by_name(
                    self.cache.conn, asked[-1]
                )
                return dialog_module.QDialog.DialogCode.Accepted

        original_add = dialog_module.AddMaterialDialog
        dialog_module.AddMaterialDialog = FakeAddMaterial
        try:
            maker = PhoneImportDialog(pick_conn)
            make_file = phone_file(
                folder,
                "phone-recipes-make.json",
                5.0,
                material="Frostite",
                phone_id="phone-make",
                with_cobalt=False,
                materials="database",
            )
            check("a second file with an unknown name is read", maker.load_file(make_file) is True)
            box = maker.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            texts = [combos[0].itemText(i) for i in range(combos[0].count())] if combos else []
            check(
                "the list offers to add the name to the library",
                bool(texts) and texts[-1] == "Add this material to your library\u2026",
                texts[-1] if texts else "no list",
            )
            answer["accept"] = False
            combos[0].setCurrentIndex(combos[0].count() - 1)
            check(
                "the add box is given the phone name",
                asked == ["Frostite"],
                str(asked),
            )
            check(
                "a refused box adds no material",
                models.get_material_by_name(pick_conn, "Frostite") is None,
            )
            box = maker.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            check(
                "and the list goes back to leaving it out",
                bool(combos) and combos[0].currentText() == "Leave it out",
                combos[0].currentText() if combos else "",
            )
            check(
                "the row is still skipped",
                cell(maker, 0, 1).startswith("Skip"),
                cell(maker, 0, 1),
            )
            check(
                "a refused box keeps the list, so the row can still be answered",
                box is not None and len(combos) == 1,
                str(len(combos)),
            )
            answer["accept"] = True
            box = maker.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            combos[0].setCurrentIndex(combos[0].count() - 1)
            made = models.get_material_by_name(pick_conn, "Frostite")
            check("an accepted box adds the material", made is not None)
            check(
                "and the row can come in with it",
                cell(maker, 0, 1) == "Add as a new recipe",
                cell(maker, 0, 1),
            )
            check(
                "the name is no longer missing",
                cell(maker, 0, 2) == "",
                cell(maker, 0, 2),
            )
            check(
                "its list goes once the name is matched",
                maker.table.cellWidget(0, 2) is None,
                "a list is still there",
            )
            check(
                "the summary says it will be brought in",
                "1 will be brought in" in maker.summary_label.text(),
                maker.summary_label.text(),
            )

            # A row with two unknown names keeps its list after the first
            # answer, because the row can still be changed.
            two_names = PhoneImportDialog(pick_conn)
            two_path = folder / "phone-recipes-two-names.json"
            two_path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-12",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": "phone-two-names",
                                "name": "Two Names",
                                "cone": "cone 6",
                                "savedAt": 1766200000000,
                                "unit": "percent",
                                "items": [
                                    {"name": "Mysterium", "amount": 5},
                                    {"name": "Wondrium", "amount": 5},
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            check("a row with two unknown names is read", two_names.load_file(two_path) is True)
            box = two_names.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            check("both names get a list", len(combos) == 2, str(len(combos)))
            if len(combos) == 2:
                combos[0].setCurrentIndex(combos[0].findData(pick_silica.id))
            box = two_names.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            labels = box.findChildren(dialog_module.QLabel) if box is not None else []
            check(
                "one answer keeps the list for the other name",
                len(combos) == 2
                and any("Mysterium \u2014 saved answer" in label.text() for label in labels),
                str([label.text() for label in labels]) + " / " + str(len(combos)),
            )
            if combos:
                combos[0].setCurrentIndex(combos[0].findData(pick_silica.id))
            box = two_names.table.cellWidget(0, 2)
            labels = box.findChildren(dialog_module.QLabel) if box is not None else []
            saved_lines = [label.text() for label in labels]
            check(
                "and both answers keep a saved-answer line",
                "Mysterium \u2014 saved answer" in saved_lines
                and "Wondrium \u2014 saved answer" in saved_lines,
                str(saved_lines),
            )

            # A name an earlier file answered says so on the row, and the pick
            # can be changed or forgotten right there.
            # A name the library still does not have, with one answer kept.
            phone_import.remember_match(pick_conn, "Kryptonite", pick_silica.id)
            saved_file = phone_file(
                folder,
                "phone-recipes-saved-answer.json",
                5.0,
                material="Kryptonite",
                phone_id="phone-saved-answer",
                with_cobalt=False,
                materials="database",
            )
            saved_view = PhoneImportDialog(pick_conn)
            check(
                "a file with a name answered before is read",
                saved_view.load_file(saved_file) is True,
            )
            box = saved_view.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            labels = box.findChildren(dialog_module.QLabel) if box is not None else []
            check(
                "the row says the answer is from an earlier file",
                any("saved answer" in label.text() for label in labels),
                str([label.text() for label in labels]),
            )
            check(
                "and it shows the material that answer picked",
                bool(combos) and combos[0].currentText() == "Silica",
                combos[0].currentText() if combos else "no list",
            )
            cobalt = models.get_material_by_name(pick_conn, "Cobalt Oxide")
            combos[0].setCurrentIndex(combos[0].findData(cobalt.id))
            check(
                "the answer can be changed from the row",
                phone_import.saved_matches(pick_conn).get("kryptonite") == cobalt.id,
                str(phone_import.saved_matches(pick_conn)),
            )
            check(
                "and the row still comes in",
                not cell(saved_view, 0, 1).startswith("Skip"),
                cell(saved_view, 0, 1),
            )
            box = saved_view.table.cellWidget(0, 2)
            combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
            check(
                "the list offers to forget the answer",
                bool(combos) and combos[0].itemText(combos[0].count() - 1)
                == "Forget this saved answer",
                combos[0].itemText(combos[0].count() - 1) if combos else "no list",
            )
            combos[0].setCurrentIndex(combos[0].count() - 1)
            check(
                "forgetting the answer drops it",
                "kryptonite" not in phone_import.saved_matches(pick_conn),
                str(phone_import.saved_matches(pick_conn)),
            )
            check(
                "and the row asks for the name again",
                cell(saved_view, 0, 1).startswith("Skip")
                and cell(saved_view, 0, 2) == "Kryptonite",
                cell(saved_view, 0, 1) + " / " + cell(saved_view, 0, 2),
            )
        finally:
            dialog_module.AddMaterialDialog = original_add

        pick.do_import()
        picked = [r for r in models.list_recipes(pick_conn) if r.name == "Floating Blue"]
        check("the import writes the recipe", len(picked) == 1, str([r.name for r in models.list_recipes(pick_conn)]))
        pick_saved = models.get_recipe(pick_conn, picked[0].id) if picked else None
        check(
            "with the material that was picked",
            pick_saved is not None
            and [item.material_id for item in pick_saved.items] == [pick_silica.id],
            str([item.material_id for item in pick_saved.items]) if pick_saved else "",
        )
    finally:
        pick_conn.close()

    print("== leaving a recipe out before the press ==")

    def two_recipe_file(name: str) -> Path:
        path = folder / name
        path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-10",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "leave-wanted",
                            "name": "Wanted Glaze",
                            "cone": "cone 6",
                            "savedAt": 1766200000000,
                            "unit": "percent",
                            "items": [{"name": "Silica", "amount": 20}],
                        },
                        {
                            "id": "leave-spare",
                            "name": "Spare Glaze",
                            "cone": "cone 6",
                            "savedAt": 1766200000000,
                            "unit": "percent",
                            "items": [
                                {"name": "Cobalt Oxide", "amount": 1, "isAddition": True}
                            ],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    leave_conn = get_connection(folder / "leave.db")
    try:
        seed_materials(leave_conn)
        leave = PhoneImportDialog(leave_conn)
        check("the two-recipe file is read", leave.load_file(two_recipe_file("phone-recipes-leave.json")) is True)
        check("two rows are shown", leave.table.rowCount() == 2, str(leave.table.rowCount()))
        check(
            "the header asks whether to bring each one in",
            leave.table.horizontalHeaderItem(4).text() == "Bring in?",
            leave.table.horizontalHeaderItem(4).text(),
        )
        order = [leave.table.horizontalHeader().logicalIndex(v) for v in range(6)]
        check(
            "the columns read: tick, name, time, action, missing, replace",
            order == [4, 0, 5, 1, 2, 3],
            str(order),
        )
        order = [leave.table.horizontalHeader().logicalIndex(v) for v in range(6)]
        check(
            "the columns read: tick, name, time, action, missing, replace",
            order == [4, 0, 5, 1, 2, 3],
            str(order),
        )
        # One press for the whole file: the buttons set the same Bring in?
        # tick a row has, so the summary and the press follow them.
        empty = PhoneImportDialog(leave_conn)
        check(
            "the bulk ticks are off before a file is chosen",
            not empty.tick_all_button.isEnabled()
            and not empty.tick_none_button.isEnabled(),
        )
        check(
            "a file turns them on",
            leave.tick_all_button.isEnabled() and leave.tick_none_button.isEnabled(),
        )
        leave.tick_none_button.click()
        ticks = [
            leave.table.item(row, 4).checkState()
            for row in range(leave.table.rowCount())
        ]
        check(
            "Tick none unticks every row",
            ticks == [Qt.CheckState.Unchecked, Qt.CheckState.Unchecked],
            str(ticks),
        )
        check(
            "and every line says it is left out",
            [cell(leave, row, 1) for row in range(2)]
            == ["Left out by you \u2014 not brought in"] * 2,
            str([cell(leave, row, 1) for row in range(2)]),
        )
        check(
            "the summary says all are left out",
            "all left out by you" in leave.summary_label.text(),
            leave.summary_label.text(),
        )
        check("and the press is off", not leave.import_button.isEnabled())
        leave.tick_all_button.click()
        ticks = [
            leave.table.item(row, 4).checkState()
            for row in range(leave.table.rowCount())
        ]
        check(
            "Tick all ticks every row",
            ticks == [Qt.CheckState.Checked, Qt.CheckState.Checked],
            str(ticks),
        )
        check(
            "and the summary counts them again",
            "2 will be brought in" in leave.summary_label.text()
            and "left out" not in leave.summary_label.text(),
            leave.summary_label.text(),
        )
        check("and the press is on", leave.import_button.isEnabled())

        # The columns answer the window, not one fixed width: no gap at a wide
        # size, no clipped last column at a narrow one.
        leave.show()
        # The smallest window the user can make must hold all five columns,
        # headings and all, with nothing cut off and no gap at the end.
        leave.resize(leave.minimumWidth(), 620)
        app.processEvents()
        header = leave.table.horizontalHeader()
        room = leave.table.viewport().width()
        check(
            "the columns fill the smallest window",
            abs(header.length() - room) <= 2,
            f"{header.length()} of {room}",
        )
        for column in range(5):
            check(
                f"heading {column} fits its column at the smallest size",
                header.sectionSize(column) >= header.sectionSizeHint(column),
                f"{header.sectionSize(column)} of {header.sectionSizeHint(column)}",
            )
        leave.resize(960, 620)
        app.processEvents()
        for width in (1300, 700):
            leave.resize(width, 620)
            app.processEvents()
            laid_out = leave.table.horizontalHeader().length()
            room = leave.table.viewport().width()
            check(
                f"the columns fill a {width} px window",
                abs(laid_out - room) <= 2,
                f"{laid_out} of {room}",
            )
        leave.resize(960, 620)
        tick = leave.table.item(0, 4)
        check("every row has that tick", tick is not None)
        check(
            "and it starts ticked",
            tick is not None and tick.checkState() == Qt.CheckState.Checked,
            str(tick.checkState()) if tick is not None else "",
        )
        tick.setCheckState(Qt.CheckState.Unchecked)
        check(
            "an unticked row says it is left out",
            cell(leave, 0, 1) == "Left out by you \u2014 not brought in",
            cell(leave, 0, 1),
        )
        check(
            "the summary counts it",
            "1 left out by you" in leave.summary_label.text(),
            leave.summary_label.text(),
        )
        check(
            "and the other one will still come in",
            "1 will be brought in" in leave.summary_label.text(),
            leave.summary_label.text(),
        )
        leave.do_import()
        names = sorted(recipe.name for recipe in models.list_recipes(leave_conn))
        # The first row was the one unticked, so the second is the one written.
        check("only the recipe still ticked came in", names == ["Spare Glaze"], str(names))
        history = leave.history.item(0, 2)
        check(
            "the history line says one was left out",
            history is not None and "1 left out by you" in history.text(),
            history.text() if history is not None else "no line",
        )
    finally:
        leave_conn.close()

    all_conn = get_connection(folder / "leave-all.db")
    try:
        seed_materials(all_conn)
        all_file = two_recipe_file("phone-recipes-leave-all.json")
        keep = PhoneImportDialog(all_conn)
        keep.load_file(all_file)
        for row in range(keep.table.rowCount()):
            item = keep.table.item(row, 4)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        check(
            "with every recipe left out the button is off",
            not keep.import_button.isEnabled(),
        )
        check(
            "and the summary says so",
            "all left out by you" in keep.summary_label.text(),
            keep.summary_label.text(),
        )
        keep.do_import()
        check("nothing is written", models.list_recipes(all_conn) == [])
        check("and the file stays", all_file.exists())
        check(
            "with the reason said",
            "left every recipe out" in messages.shown[-1],
            messages.shown[-1],
        )
    finally:
        all_conn.close()

    print("== undoing the newest import from the window ==")
    from core.undo_journal import record_undo_point

    undo_conn = get_connection(folder / "undo.db")
    try:
        seed_materials(undo_conn)
        quiet = PhoneImportDialog(undo_conn)
        check(
            "with no import the undo button is off",
            not quiet.undo_button.isEnabled(),
        )
        check(
            "and it has a clear name",
            quiet.undo_button.text() == "Undo the newest import",
            quiet.undo_button.text(),
        )
        check(
            "and the window says why it is off",
            "No import has come in yet" in quiet.undo_hint.text(),
            quiet.undo_hint.text(),
        )
        undo_file = phone_file(
            folder,
            "phone-recipes-2026-12-20.json",
            25.0,
            saved_at=1766000000000,
            phone_id="phone-undo",
            materials="database",
        )
        check("the file is read", quiet.load_file(undo_file) is True)
        point = record_undo_point(undo_conn, "Phone import")
        quiet.do_import()
        # The main window ties the line to its point after the dialog closes;
        # this is the same link, made here because no main window is open.
        dialog_module.phone_import.link_run_to_point(undo_conn, point)

        after = PhoneImportDialog(undo_conn)
        check(
            "the undo button is on after an import",
            after.undo_button.isEnabled(),
        )
        # A file still on disk and loaded in the window must be read again by
        # the undo: its plan was made against the library the undo changes
        # back. This second file holds the same recipe, so it is "already in
        # your library" before the undo and new to it after.
        still_here = phone_file(
            folder,
            "phone-recipes-2026-12-21.json",
            25.0,
            saved_at=1766000001000,
            phone_id="phone-undo",
            materials="database",
        )
        check("the second file is read", after.load_file(still_here) is True)
        check(
            "before the undo its recipe is already in the library",
            cell(after, 0, 1).startswith("Already in your library"),
            cell(after, 0, 1),
        )
        after.undo_import()
        check(
            "the loaded file is read again against the restored library",
            cell(after, 0, 1) == "Add as a new recipe",
            cell(after, 0, 1),
        )
        check(
            "and the table still has one row",
            after.table.rowCount() == 1,
            str(after.table.rowCount()),
        )
        names = sorted(recipe.name for recipe in models.list_recipes(undo_conn))
        check("the import is taken back", "Floating Blue" not in names, str(names))
        check(
            "the window says it was undone",
            "was undone" in messages.shown[-1],
            messages.shown[-1],
        )
        line = after.history.item(0, 2).text() if after.history.item(0, 2) else ""
        check("the history line ends undone", line.endswith("\u2014 undone"), line)
        check("and the button is off again", not after.undo_button.isEnabled())
        check(
            "with the reason on screen",
            "undone already" in after.undo_hint.text(),
            after.undo_hint.text(),
        )
    finally:
        undo_conn.close()

    print("== the undo button works down the list ==")
    walk_conn = get_connection(folder / "walk.db")
    try:
        seed_materials(walk_conn)
        walk = PhoneImportDialog(walk_conn)

        def walk_file(name: str, phone_id: str, recipe_name: str) -> Path:
            data = {
                "format": "glaze-phone-recipes",
                "version": 1,
                "made": "2026-12-10",
                "materials": "database",
                "recipes": [
                    {
                        "id": phone_id,
                        "name": recipe_name,
                        "cone": "cone 6",
                        "savedAt": 1766100000000,
                        "unit": "percent",
                        "items": [{"name": "Silica", "amount": 20}],
                    }
                ],
            }
            path = folder / name
            path.write_text(json.dumps(data), encoding="utf-8")
            return path

        for name, phone_id, recipe_name in (
            ("phone-recipes-2026-12-22.json", "phone-walk-1", "Walk One"),
            ("phone-recipes-2026-12-23.json", "phone-walk-2", "Walk Two"),
        ):
            walk.load_file(walk_file(name, phone_id, recipe_name))
            walk_point = record_undo_point(walk_conn, "Phone import")
            walk.do_import()
            dialog_module.phone_import.link_run_to_point(walk_conn, walk_point)

        walked = PhoneImportDialog(walk_conn)
        check(
            "two imports are in the list",
            walked.history.rowCount() == 2,
            str(walked.history.rowCount()),
        )
        check("the undo button is on with two lines", walked.undo_button.isEnabled())
        walked.undo_import()
        names = sorted(recipe.name for recipe in models.list_recipes(walk_conn))
        check("the first press takes the newest back", names == ["Walk One"], str(names))
        check(
            "and the button stays on for the line before it",
            walked.undo_button.isEnabled(),
        )
        walked.undo_import()
        names = sorted(recipe.name for recipe in models.list_recipes(walk_conn))
        check("the second press takes that one too", names == [], str(names))
        check("then the button goes off", not walked.undo_button.isEnabled())
    finally:
        walk_conn.close()
    print("== the rows follow a change to the library ==")
    lib_conn = get_connection(folder / "library-change.db")
    try:
        seed_materials(lib_conn)
        lib_silica = models.get_material_by_name(lib_conn, "Silica")
        phone_import.remember_match(lib_conn, "Kryptonite", lib_silica.id)
        change_path = folder / "phone-recipes-library.json"
        change_path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-24",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "phone-library-1",
                            "name": "Library Change",
                            "cone": "cone 6",
                            "savedAt": 1766200000000,
                            "unit": "percent",
                            "items": [{"name": "Kryptonite", "amount": 10}],
                        },
                        {
                            "id": "phone-library-2",
                            "name": "Second Change",
                            "cone": "cone 6",
                            "savedAt": 1766200000000,
                            "unit": "percent",
                            "items": [{"name": "Wondrium", "amount": 10}],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        change = PhoneImportDialog(lib_conn)
        check(
            "a file with a saved answer and an unknown name is read",
            change.load_file(change_path) is True,
        )
        check(
            "both recipes get a row",
            change.table.rowCount() == 2,
            str(change.table.rowCount()),
        )

        def lists(dialog: PhoneImportDialog, row: int):
            box = dialog.table.cellWidget(row, 2)
            return (
                box.findChildren(dialog_module.QComboBox) if box is not None else []
            )

        def labels(dialog: PhoneImportDialog, row: int):
            box = dialog.table.cellWidget(row, 2)
            return box.findChildren(dialog_module.QLabel) if box is not None else []

        def offered(dialog: PhoneImportDialog, row: int) -> list[str]:
            combos = lists(dialog, row)
            if not combos:
                return []
            return [combos[0].itemText(i) for i in range(combos[0].count())]

        check(
            "the saved answer is on its row before the change",
            any("saved answer" in label.text() for label in labels(change, 0)),
            str([label.text() for label in labels(change, 0)]),
        )
        # The user leaves the first recipe out, then the library changes.
        change.table.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
        check(
            "a material added later is not in a list read before it",
            "Frostite" not in offered(change, 1),
            str(offered(change, 1)),
        )
        models.add_material(
            lib_conn,
            models.Material(id=None, name="Frostite", category="opacifier"),
        )
        change.refresh_library()
        check(
            "a material added while the window is open is offered after the check",
            "Frostite" in offered(change, 1),
            str(offered(change, 1)),
        )
        check(
            "and the row the user left out stays left out",
            cell(change, 0, 1) == "Left out by you \u2014 not brought in"
            and change.table.item(0, 4).checkState() == Qt.CheckState.Unchecked,
            cell(change, 0, 1),
        )

        # A pick that points at a material the library then loses must not
        # stay in the plan: the row would try to write a material that is gone.
        tio2 = models.get_material_by_name(lib_conn, "Frostite")
        combos = lists(change, 1)
        combos[0].setCurrentIndex(combos[0].findData(tio2.id))
        check(
            "the pick for the unknown name is saved",
            phone_import.saved_matches(lib_conn).get("wondrium") == tio2.id,
            str(phone_import.saved_matches(lib_conn)),
        )
        models.delete_material(lib_conn, tio2.id)
        change.refresh_library()
        check(
            "a deleted material takes its answer with it",
            "wondrium" not in phone_import.saved_matches(lib_conn),
            str(phone_import.saved_matches(lib_conn)),
        )
        check(
            "and the row asks for the name again",
            cell(change, 1, 2) == "Wondrium" and bool(lists(change, 1)),
            cell(change, 1, 2) + " / " + str(len(lists(change, 1))),
        )
        check(
            "the deleted material is not in its list",
            "Frostite" not in offered(change, 1)
            and offered(change, 1)[:1] == ["Leave it out"],
            str(offered(change, 1)),
        )
        check(
            "and the row is skipped, not written with a missing id",
            cell(change, 1, 1).startswith("Skip"),
            cell(change, 1, 1),
        )

        # A rename can give the library the phone's own name, which settles
        # the row without a pick at all.
        lib_silica = models.get_material_by_name(lib_conn, "Silica")
        lib_silica.name = "Kryptonite"
        models.update_material(lib_conn, lib_silica)
        change.refresh_library()
        check(
            "a material renamed to the phone's name matches the row",
            cell(change, 0, 2) == "" and change.table.cellWidget(0, 2) is None,
            cell(change, 0, 2)
            + " / "
            + ("list" if change.table.cellWidget(0, 2) else "empty"),
        )
        check(
            "and no saved answer is shown for it",
            not any("saved answer" in label.text() for label in labels(change, 0)),
            str([label.text() for label in labels(change, 0)]),
        )
        check(
            "the renamed material is in the other row's list, under its new name",
            "Kryptonite" in offered(change, 1) and "Silica" not in offered(change, 1),
            str(offered(change, 1)),
        )

        models.delete_material(
            lib_conn, models.get_material_by_name(lib_conn, "Kryptonite").id
        )
        change.refresh_library()
        check(
            "a deleted match drops the saved answer too",
            "kryptonite" not in phone_import.saved_matches(lib_conn),
            str(phone_import.saved_matches(lib_conn)),
        )
        check(
            "and its row asks for the name again",
            cell(change, 0, 2) == "Kryptonite" and bool(lists(change, 0)),
            cell(change, 0, 2) + " / " + str(len(lists(change, 0))),
        )
        check(
            "with both rows still in file order",
            change.table.rowCount() == 2 and cell(change, 1, 0) == "Second Change",
            cell(change, 1, 0),
        )
        check(
            "and the left-out row still left out",
            cell(change, 0, 1) == "Left out by you \u2014 not brought in",
            cell(change, 0, 1),
        )

        no_file = PhoneImportDialog(lib_conn)
        no_file.refresh_library()
        check(
            "a check with no file does nothing",
            no_file.table.rowCount() == 0,
            str(no_file.table.rowCount()),
        )
    finally:
        lib_conn.close()

    print("== the rows and weight before the press ==")
    rows_conn = get_connection(folder / "write-rows.db")
    try:
        seed_materials(rows_conn)
        row_silica = models.get_material_by_name(rows_conn, "Silica")
        row_cobalt = models.get_material_by_name(rows_conn, "Cobalt Oxide")
        first_rows = phone_file(
            folder,
            "phone-recipes-write-a.json",
            25.0,
            saved_at=1765700000000,
            phone_id="phone-write",
            materials="database",
            batch_weight=500,
        )
        view = PhoneImportDialog(rows_conn)
        check("the file is read for the rows preview", view.load_file(first_rows) is True)
        view.table.selectRow(0)
        app.processEvents()
        preview = view.rows_label.text()
        check(
            "the rows line names the batch",
            preview.startswith("Would write 2 rows at a batch of 500 g:"),
            preview,
        )
        check(
            "and each row with its amount",
            "Silica 25 %" in preview and "Cobalt Oxide 1 % (addition)" in preview,
            preview,
        )
        check(
            "the line above still names the fields that move",
            "Nothing in this row's note, tags or batch size changes."
            in view.changes_label.text(),
            view.changes_label.text(),
        )
        view.table.clearSelection()
        app.processEvents()
        check(
            "with no row selected the rows line is empty",
            view.rows_label.text() == "",
            view.rows_label.text(),
        )

        # A grams file's amounts are the weights, so it names no batch.
        grams_rows = phone_file(
            folder,
            "phone-recipes-write-grams.json",
            25.0,
            saved_at=1765700100000,
            phone_id="phone-write-grams",
            materials="database",
            unit="grams",
        )
        grams_view = PhoneImportDialog(rows_conn)
        grams_view.load_file(grams_rows)
        grams_view.table.selectRow(0)
        app.processEvents()
        grams_text = grams_view.rows_label.text()
        check(
            "a grams recipe names its weights, not a batch",
            grams_text.startswith("Would write 2 rows, by weight:")
            and "Silica 25 g" in grams_text
            and "batch" not in grams_text,
            grams_text,
        )

        # A recipe already here writes nothing, so there are no rows to show.
        view.do_import()
        same_rows = phone_file(
            folder,
            "phone-recipes-write-b.json",
            25.0,
            saved_at=1765700200000,
            phone_id="phone-write",
            materials="database",
            batch_weight=500,
        )
        same_view = PhoneImportDialog(rows_conn)
        same_view.load_file(same_rows)
        same_view.table.selectRow(0)
        app.processEvents()
        check(
            "a recipe already here shows no rows to write",
            same_view.rows_label.text() == "",
            same_view.rows_label.text(),
        )

        # A copy changed here holds the file back until its own tick, and the
        # rows line follows that tick.
        here = [r for r in models.list_recipes(rows_conn) if r.name == "Floating Blue"][0]
        models.save_recipe(
            rows_conn,
            models.get_recipe(rows_conn, here.id),
            [
                (row_silica.id, 30.0, "percent", False),
                (row_cobalt.id, 1.0, "percent", True),
            ],
        )
        clash_rows = phone_file(
            folder,
            "phone-recipes-write-c.json",
            20.0,
            saved_at=1765700300000,
            phone_id="phone-write",
            materials="database",
            batch_weight=500,
        )
        clash_view = PhoneImportDialog(rows_conn)
        clash_view.load_file(clash_rows)
        clash_view.table.selectRow(0)
        app.processEvents()
        check(
            "a conflict shows no rows before its tick",
            cell(clash_view, 0, 1).startswith("Your copy changed here")
            and clash_view.rows_label.text() == "",
            cell(clash_view, 0, 1) + " / " + clash_view.rows_label.text(),
        )
        check(
            "a conflict lists the row its tick would change",
            not clash_view.change_table.isHidden()
            and [
                clash_view.change_table.item(line, 0).text()
                for line in range(clash_view.change_table.rowCount())
            ]
            == ["Silica"],
            str([
                clash_view.change_table.item(line, 0).text()
                for line in range(clash_view.change_table.rowCount())
            ]),
        )
        check(
            "and the table shows your copy and the phone's",
            clash_view.change_table.item(0, 1).text() == "30 %"
            and clash_view.change_table.item(0, 2).text() == "20 %",
            clash_view.change_table.item(0, 1).text()
            + " / "
            + clash_view.change_table.item(0, 2).text(),
        )
        check(
            "and the lines the table covers stay out of the pane",
            clash_view.changes_label.isHidden()
            and clash_view.rows_label.isHidden(),
            "sentence hidden: "
            + str(clash_view.changes_label.isHidden())
            + ", rows hidden: "
            + str(clash_view.rows_label.isHidden()),
        )
        tick_row(clash_view, 0)
        app.processEvents()
        clash_rows = [
            clash_view.change_table.item(line, 0).text()
            for line in range(clash_view.change_table.rowCount())
        ]
        check(
            "a tick lists the row it would change",
            clash_rows == ["Silica"],
            str(clash_rows),
        )
        clash_text = clash_view.rows_label.text()
        check(
            "and the batch the file sent",
            "At a batch of 500 g." in clash_text,
            clash_text,
        )

        # A recipe the user leaves out writes nothing, so its rows go away.
        leave_rows = phone_file(
            folder,
            "phone-recipes-write-d.json",
            15.0,
            saved_at=1765700400000,
            phone_id="phone-write-leave",
            materials="database",
            batch_weight=500,
        )
        leave_view = PhoneImportDialog(rows_conn)
        leave_view.load_file(leave_rows)
        leave_view.table.selectRow(0)
        app.processEvents()
        check(
            "a ticked recipe shows its rows",
            "Silica 15 %" in leave_view.rows_label.text(),
            leave_view.rows_label.text(),
        )
        leave_view.table.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
        app.processEvents()
        check(
            "and a left-out recipe shows none",
            leave_view.rows_label.text() == "",
            leave_view.rows_label.text(),
        )
    finally:
        rows_conn.close()

    print("== a material that would be written twice ==")
    dup_conn = get_connection(folder / "duplicate.db")
    try:
        seed_materials(dup_conn)
        dup_silica = models.get_material_by_name(dup_conn, "Silica")

        def dup_file(name: str, rows: list[tuple[str, float]], phone_id: str) -> Path:
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-14",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": "Twice Glaze",
                                "cone": "cone 6",
                                "savedAt": 1765800000000,
                                "unit": "percent",
                                "batchWeight": 500,
                                "items": [
                                    {"name": material, "amount": amount}
                                    for material, amount in rows
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        dup_path = dup_file(
            "phone-recipes-dup.json", [("Silica", 25.0), ("Frostite", 5.0)], "phone-dup"
        )
        dup_view = PhoneImportDialog(dup_conn)
        check("the file is read for the duplicate check", dup_view.load_file(dup_path) is True)
        check(
            "no repeat is named before the name is answered",
            dup_view.duplicate_label.isHidden(),
            dup_view.duplicate_label.text(),
        )
        box = dup_view.table.cellWidget(0, 2)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check("the unknown name has a list", len(combos) == 1, str(len(combos)))
        if combos:
            combos[0].setCurrentIndex(combos[0].findData(dup_silica.id))
        dup_text = words(dup_view.duplicate_label)
        check(
            "a pick that repeats a material warns",
            not dup_view.duplicate_label.isHidden(),
            dup_text,
        )
        check(
            "the warning names the recipe and both rows",
            '"Twice Glaze"' in dup_text
            and 'Silica 25 % (from "Silica")' in dup_text
            and 'Silica 5 % (from "Frostite")' in dup_text,
            dup_text,
        )
        check("and the press is still allowed", dup_view.import_button.isEnabled())
        check(
            "the warning's name links to its row",
            'href="recipe:0"' in dup_view.duplicate_label.text(),
            dup_view.duplicate_label.text(),
        )
        dup_view.table.clearSelection()
        app.processEvents()
        check("no row chosen offers no fix", dup_view.settle_box.isHidden())
        dup_view.select_row_at("recipe:0")
        app.processEvents()
        check(
            "the link chooses the row and shows the fixes",
            dup_view.table.currentRow() == 0 and not dup_view.repeat_box.isHidden(),
            str(dup_view.table.currentRow()),
        )
        dup_view.select_row_at("nowhere")
        app.processEvents()
        check(
            "a link that names no row leaves the fix on show",
            not dup_view.repeat_box.isHidden(),
            dup_view.settle_label.text(),
        )
        dup_view.table.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
        app.processEvents()
        check(
            "a left-out recipe clears the warning",
            dup_view.duplicate_label.isHidden(),
            dup_view.duplicate_label.text(),
        )
        dup_view.table.item(0, 4).setCheckState(Qt.CheckState.Checked)
        app.processEvents()
        check(
            "and ticking it again brings the warning back",
            not dup_view.duplicate_label.isHidden(),
            dup_view.duplicate_label.text(),
        )

        same = dup_file(
            "phone-recipes-dup-same.json",
            [("Silica", 25.0), ("Silica", 5.0)],
            "phone-same",
        )
        same_view = PhoneImportDialog(dup_conn)
        same_view.load_file(same)
        same_text = words(same_view.duplicate_label)
        check(
            "the same name sent twice warns at once",
            not same_view.duplicate_label.isHidden(),
            same_text,
        )
        check(
            "and says which name wrote both rows",
            same_text.count('(from "Silica")') == 2,
            same_text,
        )
    finally:
        dup_conn.close()

    print("== a pick keeps its saved answer on the row ==")
    keep_conn = get_connection(folder / "keep-answer.db")
    try:
        seed_materials(keep_conn)
        keep_silica = models.get_material_by_name(keep_conn, "Silica")
        keep_cobalt = models.get_material_by_name(keep_conn, "Cobalt Oxide")

        def keep_file(name: str, material: str, phone_id: str) -> Path:
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-15",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": "Keep Glaze",
                                "cone": "cone 6",
                                "savedAt": 1765900000000,
                                "unit": "percent",
                                "items": [{"name": material, "amount": 10}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        picked_file = keep_file("phone-recipes-keep.json", "Kryptonite", "phone-keep")
        view = PhoneImportDialog(keep_conn)
        check("the file is read for the kept answer", view.load_file(picked_file) is True)
        box = view.table.cellWidget(0, 2)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check("the unknown name has a list", len(combos) == 1, str(len(combos)))
        if combos:
            combos[0].setCurrentIndex(combos[0].findData(keep_silica.id))
        box = view.table.cellWidget(0, 2)
        labels = box.findChildren(dialog_module.QLabel) if box is not None else []
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check(
            "a pick keeps a saved-answer line on the row",
            any("Kryptonite \u2014 saved answer" in label.text() for label in labels),
            str([label.text() for label in labels]),
        )
        check(
            "with the material just picked",
            bool(combos) and combos[0].currentText() == "Silica",
            combos[0].currentText() if combos else "no list",
        )
        check(
            "and the answer is saved for the next file",
            phone_import.saved_matches(keep_conn).get("kryptonite") == keep_silica.id,
            str(phone_import.saved_matches(keep_conn)),
        )
        check(
            "the row still comes in",
            cell(view, 0, 1) == "Add as a new recipe",
            cell(view, 0, 1),
        )
        if combos:
            combos[0].setCurrentIndex(combos[0].findData(keep_cobalt.id))
        check(
            "the answer can be changed after the pick",
            phone_import.saved_matches(keep_conn).get("kryptonite") == keep_cobalt.id,
            str(phone_import.saved_matches(keep_conn)),
        )
        box = view.table.cellWidget(0, 2)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check(
            "and the line still shows the new material",
            bool(combos) and combos[0].currentText() == "Cobalt Oxide",
            combos[0].currentText() if combos else "no list",
        )
        if combos:
            combos[0].setCurrentIndex(combos[0].count() - 1)
        check(
            "the answer can be forgotten after the pick",
            "kryptonite" not in phone_import.saved_matches(keep_conn),
            str(phone_import.saved_matches(keep_conn)),
        )
        check(
            "and the row asks for the name again",
            cell(view, 0, 1).startswith("Skip") and cell(view, 0, 2) == "Kryptonite",
            cell(view, 0, 1) + " / " + cell(view, 0, 2),
        )

        plain_file = keep_file(
            "phone-recipes-keep-plain.json", "Silica", "phone-keep-plain"
        )
        plain = PhoneImportDialog(keep_conn)
        plain.load_file(plain_file)
        check(
            "a name the library has leaves the cell empty",
            plain.table.cellWidget(0, 2) is None and cell(plain, 0, 2) == "",
            cell(plain, 0, 2),
        )
    finally:
        keep_conn.close()

    print("== several files in one window ==")
    multi_conn = get_connection(folder / "multi-file.db")
    try:
        seed_materials(multi_conn)

        def multi_file(name: str, phone_id: str, recipe_name: str, material: str) -> Path:
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-16",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": recipe_name,
                                "cone": "cone 6",
                                "savedAt": 1766000000000,
                                "unit": "percent",
                                "items": [{"name": material, "amount": 20}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        a_path = multi_file("phone-recipes-multi-a.json", "multi-a", "First Multi", "Silica")
        b_path = multi_file(
            "phone-recipes-multi-b.json", "multi-b", "Second Multi", "Cobalt Oxide"
        )
        view = PhoneImportDialog(multi_conn)
        check(
            "two files are read at once",
            view.load_files([a_path, b_path]) is True,
        )
        check("one row for each recipe", view.table.rowCount() == 2, str(view.table.rowCount()))
        check(
            "each row names its own file",
            "phone-recipes-multi-a.json" in cell(view, 0, 0)
            and "phone-recipes-multi-b.json" in cell(view, 1, 0),
            cell(view, 0, 0) + " / " + cell(view, 1, 0),
        )
        check(
            "the line above the table counts the files",
            "2 files" in view.path_label.text(),
            view.path_label.text(),
        )
        check(
            "the summary speaks of the files",
            "2 recipe(s) in the files" in view.summary_label.text(),
            view.summary_label.text(),
        )
        check("and the press is on", view.import_button.isEnabled())
        view.do_import()
        names = sorted(recipe.name for recipe in models.list_recipes(multi_conn))
        check(
            "both files' recipes are written",
            names == ["First Multi", "Second Multi"],
            str(names),
        )
        # By name, not by list order: list_recipes sorts on date_created, which
        # datetime('now') gives to the second, so the two writes may land in
        # different seconds -- and the order then flips under load.
        by_name = {
            r.name: [item.material_name for item in models.get_recipe(multi_conn, r.id).items]
            for r in models.list_recipes(multi_conn)
        }
        check(
            "with each recipe's own material",
            by_name == {"First Multi": ["Silica"], "Second Multi": ["Cobalt Oxide"]},
            str(by_name),
        )
        check("both files are removed", not a_path.exists() and not b_path.exists())
        check(
            "two history lines are kept",
            view.history.rowCount() == 2,
            str(view.history.rowCount()),
        )
        check(
            "the message names both files",
            "phone-recipes-multi-a.json" in messages.shown[-1]
            and "phone-recipes-multi-b.json" in messages.shown[-1],
            messages.shown[-1],
        )

        good = multi_file("phone-recipes-multi-c.json", "multi-c", "Third Multi", "Silica")
        bad = folder / "not-a-phone-file.json"
        bad.write_text("{}", encoding="utf-8")
        fresh = PhoneImportDialog(multi_conn)
        check("one good file is read", fresh.load_file(good) is True)
        rows_before = fresh.table.rowCount()
        check(
            "a refused file refuses the whole choice",
            fresh.load_files([good, bad]) is False,
        )
        check(
            "and the table keeps what it had",
            fresh.table.rowCount() == rows_before,
            str(fresh.table.rowCount()),
        )
        check(
            "with the reason shown",
            messages.shown[-1].startswith("WARNING:"),
            messages.shown[-1],
        )

        # Two files in one window share one undo point, so the window's own
        # Undo must name both of them when it takes them back.
        from core.undo_journal import record_undo_point

        pair_a = multi_file("phone-recipes-pair-a.json", "pair-a", "Pair A", "Silica")
        pair_b = multi_file(
            "phone-recipes-pair-b.json", "pair-b", "Pair B", "Cobalt Oxide"
        )
        pair_view = PhoneImportDialog(multi_conn)
        check("the pair of files is read", pair_view.load_files([pair_a, pair_b]) is True)
        before_pair = phone_import.newest_run_id(multi_conn)
        point = record_undo_point(multi_conn, "Phone import")
        pair_view.do_import()
        dialog_module.phone_import.link_runs_since(multi_conn, point, before_pair)
        undo_view = PhoneImportDialog(multi_conn)
        undo_view.undo_import()
        undo_text = messages.shown[-1]
        check(
            "the undo message names the first file",
            "phone-recipes-pair-a.json" in undo_text,
            undo_text,
        )
        check(
            "and the second file",
            "phone-recipes-pair-b.json" in undo_text,
            undo_text,
        )
        check(
            "and says both were undone",
            "were undone" in undo_text and "before those imports" in undo_text,
            undo_text,
        )
        pair_names = sorted(recipe.name for recipe in models.list_recipes(multi_conn))
        check(
            "and both recipes are gone",
            "Pair A" not in pair_names and "Pair B" not in pair_names,
            str(pair_names),
        )

        # Two files can hold the same recipe. The second must be planned after
        # the first is written, or it adds a copy of what the first added.
        share_a = multi_file(
            "phone-recipes-shared-a.json", "shared-1", "Shared Glaze", "Silica"
        )
        share_b = folder / "phone-recipes-shared-b.json"
        share_b.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-16",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "shared-1",
                            "name": "Shared Glaze",
                            "cone": "cone 6",
                            "savedAt": 1766000001000,
                            "unit": "percent",
                            "items": [{"name": "Silica", "amount": 28}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        share_view = PhoneImportDialog(multi_conn)
        check(
            "two files with one recipe are read",
            share_view.load_files([share_a, share_b]) is True,
        )
        check(
            "both plan the shared recipe as new before the press",
            cell(share_view, 0, 1) == "Add as a new recipe"
            and cell(share_view, 1, 1) == "Add as a new recipe",
            cell(share_view, 0, 1) + " / " + cell(share_view, 1, 1),
        )
        share_view.do_import()
        copies = [
            recipe
            for recipe in models.list_recipes(multi_conn)
            if recipe.name == "Shared Glaze"
        ]
        check(
            "the second file does not add a copy",
            len(copies) == 1,
            str([recipe.name for recipe in models.list_recipes(multi_conn)]),
        )
        share_items = (
            [
                round(item.amount)
                for item in models.get_recipe(multi_conn, copies[0].id).items
            ]
            if copies
            else []
        )
        check(
            "it updates the recipe the first file wrote",
            share_items == [28],
            str(share_items),
        )
        check(
            "both shared files are removed",
            not share_a.exists() and not share_b.exists(),
        )
    finally:
        multi_conn.close()

    print("== settling a material written twice ==")
    settle_conn = get_connection(folder / "settle.db")
    try:
        seed_materials(settle_conn)
        settle_silica = models.get_material_by_name(settle_conn, "Silica")

        def settle_file(name: str, rows, phone_id: str) -> Path:
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-18",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": "Twice Glaze",
                                "cone": "cone 6",
                                "savedAt": 1765800000000,
                                "unit": "percent",
                                "batchWeight": 500,
                                "items": [
                                    {"name": m, "amount": a, "isAddition": add}
                                    for m, a, add in rows
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        twice = settle_file(
            "phone-recipes-settle1.json",
            [("Silica", 25.0, False), ("Frostite", 5.0, False)],
            "phone-settle",
        )
        view = PhoneImportDialog(settle_conn)
        check("the two names are read", view.load_file(twice) is True)
        box = view.table.cellWidget(0, 2)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        check("the second name has a list", len(combos) == 1, str(len(combos)))
        if combos:
            combos[0].setCurrentIndex(combos[0].findData(settle_silica.id))
        check(
            "the repeat warns before a choice",
            not view.duplicate_label.isHidden(),
            view.duplicate_label.text(),
        )
        check("no fix is offered before a row is chosen", view.settle_box.isHidden())
        view.table.selectRow(0)
        app.processEvents()
        check(
            "the chosen row offers the two fixes",
            not view.settle_box.isHidden(),
            view.settle_label.text(),
        )
        check(
            "and names the material",
            "Silica is written twice" in view.settle_label.text(),
            view.settle_label.text(),
        )
        check(
            "both fixes are ready",
            view.merge_button.isEnabled() and view.keep_button.isEnabled(),
        )
        before = len(messages.shown)
        view.do_import()
        refused_text = messages.shown[-1] if len(messages.shown) > before else ""
        check(
            "the press refuses while the repeat stands",
            "Nothing was brought in" in refused_text
            and '"Twice Glaze" would still write a material twice' in refused_text,
            refused_text,
        )
        check(
            "and says what to do",
            "Select it in the table and settle it above" in refused_text,
            refused_text,
        )
        check(
            "nothing is written and the file stays",
            not [r for r in models.list_recipes(settle_conn) if "Twice" in r.name]
            and twice.exists(),
            str([r.name for r in models.list_recipes(settle_conn)]),
        )
        check(
            "the refusal chooses the recipe it names",
            view.table.currentRow() == 0
            and view.table.item(0, 4).checkState() == Qt.CheckState.Checked,
            str(view.table.currentRow()),
        )
        check(
            "so the two fixes show at once",
            not view.settle_box.isHidden()
            and view.merge_button.isEnabled(),
            view.settle_label.text(),
        )
        view.merge_button.click()
        app.processEvents()
        check(
            "adding the amounts clears the warning",
            view.duplicate_label.isHidden(),
            view.duplicate_label.text(),
        )
        check(
            "the preview shows one row of 30 %",
            "Silica 30 %" in view.rows_label.text(),
            view.rows_label.text(),
        )
        check(
            "and the total counts it once",
            "The base rows add up to 30 %." in view.rows_label.text(),
            view.rows_label.text(),
        )
        check(
            "the repeat fixes go once settled",
            view.repeat_box.isHidden(),
            view.settle_label.text(),
        )
        check(
            "the row keeps its action and stays ticked",
            cell(view, 0, 1) == "Add as a new recipe"
            and view.table.item(0, 4).checkState() == Qt.CheckState.Checked,
            cell(view, 0, 1),
        )
        view.do_import()
        settled = [
            r for r in models.list_recipes(settle_conn) if r.name == "Twice Glaze"
        ]
        items = models.get_recipe(settle_conn, settled[0].id).items if settled else []
        check(
            "the press writes one Silica row of 30 %",
            len(items) == 1 and items[0].material_name == "Silica" and items[0].amount == 30.0,
            str([(i.material_name, i.amount) for i in items]),
        )

        keep_path = settle_file(
            "phone-recipes-settle2.json",
            [("Silica", 20.0, False), ("Frostite", 3.0, False)],
            "phone-keep",
        )
        keep_view = PhoneImportDialog(settle_conn)
        keep_view.load_file(keep_path)
        box = keep_view.table.cellWidget(0, 2)
        combos = box.findChildren(dialog_module.QComboBox) if box is not None else []
        if combos:
            combos[0].setCurrentIndex(combos[0].findData(settle_silica.id))
        keep_view.table.selectRow(0)
        app.processEvents()
        keep_view.keep_button.click()
        app.processEvents()
        check(
            "keeping the first row leaves 20 %",
            "Silica 20 %" in keep_view.rows_label.text()
            and "Silica 3 %" not in keep_view.rows_label.text(),
            keep_view.rows_label.text(),
        )
        keep_view.do_import()
        # The second file's name is taken, so its recipe comes in as a copy.
        kept = [
            r
            for r in models.list_recipes(settle_conn)
            if r.name == "Twice Glaze (phone)"
        ]
        kept_items = models.get_recipe(settle_conn, kept[0].id).items if kept else []
        check(
            "and the press writes 20 % only",
            len(kept_items) == 1 and kept_items[0].amount == 20.0,
            str([(i.material_name, i.amount) for i in kept_items]),
        )

        plain = settle_file(
            "phone-recipes-settle3.json",
            [("Silica", 100.0, False)],
            "phone-plain",
        )
        plain_view = PhoneImportDialog(settle_conn)
        plain_view.load_file(plain)
        plain_view.table.selectRow(0)
        app.processEvents()
        check(
            "a row with no repeat offers no fix",
            plain_view.settle_box.isHidden(),
            plain_view.settle_label.text(),
        )
    finally:
        settle_conn.close()

    print("== a percent recipe that does not add up to 100 ==")
    total_conn = get_connection(folder / "totals.db")
    try:
        seed_materials(total_conn)

        def total_file(
            name: str,
            rows: list[tuple[str, float, bool]],
            unit: str = "percent",
            phone_id: str = "phone-total",
            recipe_name: str = "Loose Glaze",
        ) -> Path:
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-17",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": recipe_name,
                                "cone": "cone 6",
                                "savedAt": 1766100000000,
                                "unit": unit,
                                "items": [
                                    {
                                        "name": material,
                                        "amount": amount,
                                        "isAddition": addition,
                                    }
                                    for material, amount, addition in rows
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        loose = total_file(
            "phone-recipes-loose.json",
            [("Silica", 97.0, False), ("Cobalt Oxide", 2.0, True)],
        )
        loose_view = PhoneImportDialog(total_conn)
        check("a short percent recipe is read", loose_view.load_file(loose) is True)
        loose_text = words(loose_view.total_label)
        check(
            "a short total warns above the table",
            not loose_view.total_label.isHidden(),
            loose_text,
        )
        check(
            "and names the recipe and its total",
            '"Loose Glaze": 97 %.' in loose_text,
            loose_text,
        )
        loose_view.table.selectRow(0)
        app.processEvents()
        check(
            "the rows preview shows the total",
            "The base rows add up to 97 %. The additions add 2 % more."
            in loose_view.rows_label.text(),
            loose_view.rows_label.text(),
        )
        loose_view.table.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
        app.processEvents()
        check(
            "a recipe left out clears the warning",
            loose_view.total_label.isHidden(),
            loose_view.total_label.text(),
        )
        loose_view.table.item(0, 4).setCheckState(Qt.CheckState.Checked)
        app.processEvents()
        check(
            "and ticking it again brings it back",
            not loose_view.total_label.isHidden(),
            loose_view.total_label.text(),
        )
        check(
            "the total warning's name links to its row",
            'href="recipe:0"' in loose_view.total_label.text(),
            loose_view.total_label.text(),
        )
        loose_view.table.clearSelection()
        app.processEvents()
        loose_view.select_row_at("recipe:0")
        app.processEvents()
        check(
            "the link shows the two total fixes",
            loose_view.table.currentRow() == 0 and not loose_view.total_box.isHidden(),
            loose_view.settle_total_label.text(),
        )
        check(
            "the short total offers its own fixes",
            not loose_view.total_box.isHidden()
            and "The base rows add up to 97 %" in loose_view.settle_total_label.text(),
            loose_view.settle_total_label.text(),
        )
        check(
            "the repeat fixes stay hidden for it",
            loose_view.repeat_box.isHidden(),
            loose_view.settle_label.text(),
        )
        loose_view.hundred_button.click()
        app.processEvents()
        check(
            "making them add up to 100 settles it",
            loose_view.total_label.isHidden(),
            loose_view.total_label.text(),
        )
        check(
            "the preview follows at once",
            "The base rows add up to 100 %." in loose_view.rows_label.text()
            and "Silica 100 %" in loose_view.rows_label.text(),
            loose_view.rows_label.text(),
        )
        check("and the fixes go", loose_view.settle_box.isHidden())
        loose_view.do_import()
        scaled = [r for r in models.list_recipes(total_conn) if r.name == "Loose Glaze"]
        scaled_items = (
            models.get_recipe(total_conn, scaled[0].id).items if scaled else []
        )
        check(
            "the press writes the scaled amounts",
            [(i.material_name, i.amount) for i in scaled_items]
            == [("Silica", 100.0), ("Cobalt Oxide", 2.0)],
            str([(i.material_name, i.amount) for i in scaled_items]),
        )

        kept_total = total_file(
            "phone-recipes-kept-total.json",
            [("Silica", 60.0, False), ("EPK Kaolin", 37.0, False)],
            phone_id="phone-kept-total",
            recipe_name="Sixty Glaze",
        )
        kept_view = PhoneImportDialog(total_conn)
        kept_view.load_file(kept_total)
        kept_view.table.selectRow(0)
        app.processEvents()
        kept_view.leave_total_button.click()
        app.processEvents()
        check(
            "leaving them as they are clears the warning",
            kept_view.total_label.isHidden(),
            kept_view.total_label.text(),
        )
        check(
            "and the preview still names 97",
            "The base rows add up to 97 %." in kept_view.rows_label.text(),
            kept_view.rows_label.text(),
        )
        kept_view.do_import()
        sixty = [r for r in models.list_recipes(total_conn) if r.name == "Sixty Glaze"]
        sixty_items = models.get_recipe(total_conn, sixty[0].id).items if sixty else []
        check(
            "and the press writes the amounts the file sent",
            [(i.material_name, i.amount) for i in sixty_items]
            == [("Silica", 60.0), ("EPK Kaolin", 37.0)],
            str([(i.material_name, i.amount) for i in sixty_items]),
        )

        fine = total_file(
            "phone-recipes-fine.json",
            [
                ("Silica", 98.0, False),
                ("EPK Kaolin", 2.0, False),
                ("Cobalt Oxide", 5.0, True),
            ],
            phone_id="phone-fine",
            recipe_name="Fine Glaze",
        )
        fine_view = PhoneImportDialog(total_conn)
        fine_view.load_file(fine)
        check(
            "a base total of 100 does not warn",
            fine_view.total_label.isHidden(),
            fine_view.total_label.text(),
        )
        fine_view.table.selectRow(0)
        app.processEvents()
        check(
            "and its preview still names the total",
            "The base rows add up to 100 %. The additions add 5 % more."
            in fine_view.rows_label.text(),
            fine_view.rows_label.text(),
        )

        gram_file = total_file(
            "phone-recipes-grams.json",
            [("Silica", 250.0, False), ("Cobalt Oxide", 5.0, True)],
            unit="grams",
            phone_id="phone-grams",
            recipe_name="Gram Glaze",
        )
        gram_view = PhoneImportDialog(total_conn)
        gram_view.load_file(gram_file)
        gram_view.table.selectRow(0)
        app.processEvents()
        check(
            "a grams recipe warns about no total",
            gram_view.total_label.isHidden(),
            gram_view.total_label.text(),
        )
        check(
            "and names no total in its preview",
            "add up to" not in gram_view.rows_label.text(),
            gram_view.rows_label.text(),
        )
    finally:
        total_conn.close()

    print("== settling every recipe at once ==")
    all_conn = get_connection(folder / "settle_all.db")
    try:
        seed_materials(all_conn)
        all_path = folder / "phone-recipes-all.json"
        all_path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-18",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": phone_id,
                            "name": recipe_name,
                            "cone": "cone 6",
                            "savedAt": 1765800000000,
                            "unit": "percent",
                            "batchWeight": 500,
                            "items": [
                                {"name": m, "amount": a, "isAddition": add}
                                for m, a, add in rows
                            ],
                        }
                        for phone_id, recipe_name, rows in [
                            ("all-1", "Twice One", [("Silica", 25.0, False), ("Silica", 5.0, False)]),
                            ("all-2", "Twice Two", [("EPK Kaolin", 20.0, False), ("EPK Kaolin", 10.0, False)]),
                            ("all-3", "Short One", [("Silica", 60.0, False), ("EPK Kaolin", 37.0, False)]),
                            ("all-4", "Fine One", [("Silica", 100.0, False)]),
                        ]
                    ],
                }
            ),
            encoding="utf-8",
        )
        all_view = PhoneImportDialog(all_conn)
        all_view.load_file(all_path)
        check(
            "both bulk fixes are offered",
            all_view.merge_all_button.isEnabled()
            and all_view.hundred_all_button.isEnabled(),
        )
        all_view.merge_all_button.click()
        app.processEvents()
        check(
            "one press settles every repeat",
            all_view.duplicate_label.isHidden(),
            all_view.duplicate_label.text(),
        )
        all_view.table.selectRow(0)
        app.processEvents()
        first = all_view.rows_label.text()
        check(
            "the first recipe shows one row of 30 %",
            "Silica 30 %" in first and "Silica 5 %" not in first,
            first,
        )
        all_view.table.selectRow(1)
        app.processEvents()
        check(
            "and the second shows one row too",
            "EPK Kaolin 30 %" in all_view.rows_label.text(),
            all_view.rows_label.text(),
        )
        all_view.hundred_all_button.click()
        app.processEvents()
        check(
            "one press settles every short total",
            all_view.total_label.isHidden(),
            all_view.total_label.text(),
        )
        all_view.table.selectRow(2)
        app.processEvents()
        check(
            "the short recipe now adds up to 100",
            "The base rows add up to 100 %." in all_view.rows_label.text(),
            all_view.rows_label.text(),
        )
        check(
            "and both bulk fixes are off when nothing needs them",
            not all_view.merge_all_button.isEnabled()
            and not all_view.hundred_all_button.isEnabled(),
        )
        all_view.do_import()
        written = {
            r.name: [(i.material_name, i.amount) for i in models.get_recipe(all_conn, r.id).items]
            for r in models.list_recipes(all_conn)
        }
        check(
            "the press writes the settled amounts",
            written.get("Twice One") == [("Silica", 100.0)]
            and written.get("Twice Two") == [("EPK Kaolin", 100.0)],
            str(written),
        )
        check(
            "and the scaled total",
            written.get("Short One") == [("Silica", 61.9), ("EPK Kaolin", 38.1)],
            str(written.get("Short One")),
        )
    finally:
        all_conn.close()

    # An update replaces the whole mix, so a row the phone leaves out is gone
    # after the press. The warning above the table must name it before then.
    drop_conn = get_connection(folder / "drop_warning.db")
    try:
        seed_materials(drop_conn)

        def drop_file(name, rows, saved_at):
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-14",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": "drop-phone-1",
                                "name": "Drop Test",
                                "cone": "cone 6",
                                "unit": "percent",
                                "savedAt": saved_at,
                                "items": [
                                    {"name": m, "amount": a, "isAddition": False}
                                    for m, a in rows
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        drop_first = drop_file(
            "phone-recipes-drop-first.json",
            [("Silica", 40.0), ("Whiting", 10.0)],
            1765800000000,
        )
        phone_import.apply_import(drop_conn, phone_import.read_export(drop_first))
        drop_second = drop_file(
            "phone-recipes-drop-second.json", [("Silica", 30.0)], 1765900000000
        )
        drop_view = PhoneImportDialog(drop_conn)
        try:
            check("the file that drops a row is read", drop_view.load_file(drop_second) is True)
            warning = words(drop_view.drop_label)
            check(
                "the window warns that a row would be removed",
                not drop_view.drop_label.isHidden()
                and '"Drop Test"' in warning
                and "Whiting 10 %" in warning,
                warning,
            )
            drop_view.table.item(0, 4).setCheckState(Qt.CheckState.Unchecked)
            app.processEvents()
            check(
                "an unticked recipe drops nothing, so the warning goes",
                drop_view.drop_label.isHidden(),
                drop_view.drop_label.text(),
            )
        finally:
            drop_view.close()
    finally:
        drop_conn.close()

    # A fix rewrites the amounts, so the change table must show the new numbers
    # at once. The table needs a copy here to compare with, so the file comes
    # in twice: the first import makes the copy, the second changes it.
    settle_conn = get_connection(folder / "settle_table.db")
    try:
        seed_materials(settle_conn)

        def settle_file(name, rows_by_recipe, saved_at):
            path = folder / name
            path.write_text(
                json.dumps(
                    {
                        "format": "glaze-phone-recipes",
                        "version": 1,
                        "made": "2026-12-14",
                        "materials": "database",
                        "recipes": [
                            {
                                "id": phone_id,
                                "name": recipe_name,
                                "cone": "cone 6",
                                "unit": "percent",
                                "savedAt": saved_at,
                                "items": [
                                    {"name": m, "amount": a, "isAddition": False}
                                    for m, a in rows
                                ],
                            }
                            for phone_id, recipe_name, rows in rows_by_recipe
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return path

        settle_first = settle_file(
            "phone-recipes-settle-first.json",
            [
                ("settle-loose", "Loose Update", [("Silica", 40.0), ("Whiting", 10.0)]),
                ("settle-repeat", "Repeat Update", [("Silica", 30.0)]),
            ],
            1765800000000,
        )
        phone_import.apply_import(settle_conn, phone_import.read_export(settle_first))
        settle_second = settle_file(
            "phone-recipes-settle-second.json",
            [
                ("settle-loose", "Loose Update", [("Silica", 55.0), ("Whiting", 42.0)]),
                ("settle-repeat", "Repeat Update", [("Silica", 20.0), ("Silica", 5.0)]),
            ],
            1765900000000,
        )
        settle_view = PhoneImportDialog(settle_conn)
        check("the second file is read", settle_view.load_file(settle_second) is True)

        def shown_changes(view):
            return [
                [view.change_table.item(line, column).text() for column in range(3)]
                for line in range(view.change_table.rowCount())
            ]

        settle_view.table.selectRow(0)
        app.processEvents()
        check(
            "the change table shows the file's own amounts",
            shown_changes(settle_view)
            == [["Silica", "40 %", "55 %"], ["Whiting", "10 %", "42 %"]],
            str(shown_changes(settle_view)),
        )
        settle_view.hundred_button.click()
        app.processEvents()
        scaled = shown_changes(settle_view)
        scaled_values = [float(line[2].split(" ")[0]) for line in scaled]
        check(
            "make them add up to 100 rewrites the change table at once",
            [line[0] for line in scaled] == ["Silica", "Whiting"]
            and "55 %" not in [line[2] for line in scaled]
            and "42 %" not in [line[2] for line in scaled]
            and abs(sum(scaled_values) - 100.0) < 0.2,
            str(scaled),
        )
        settle_view.table.selectRow(1)
        app.processEvents()
        check(
            "a repeated material shows twice before the fix",
            [line[0] for line in shown_changes(settle_view)] == ["Silica", "Silica"],
            str(shown_changes(settle_view)),
        )
        # The copy here holds one Silica row, so only one line can be compared
        # with it. The second line is a row the file adds.
        check(
            "the copy's amount is used once, so the second line is not in the mix",
            shown_changes(settle_view)
            == [["Silica", "30 %", "20 %"], ["Silica", "not in the mix", "5 %"]],
            str(shown_changes(settle_view)),
        )
        settle_view.merge_all_button.click()
        app.processEvents()
        check(
            "add all the amounts into one row rewrites the table at once",
            shown_changes(settle_view) == [["Silica", "30 %", "25 %"]],
            str(shown_changes(settle_view)),
        )
    finally:
        settle_conn.close()

finally:
    conn.close()
    shutil.rmtree(folder, ignore_errors=True)

print()
print(f"{len(passed)} passed, {len(failures)} failed")
sys.exit(1 if failures else 0)
