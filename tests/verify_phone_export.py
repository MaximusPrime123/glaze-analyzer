"""
Send recipes from this library to the phone app.

Why this suite exists: until now the phone direction was import only, so a
recipe made here could never be opened on the phone. The writer has to produce
the same file the reader accepts, and its records have to make the return trip
safe -- an unchanged copy must not be added twice, and an edit made here after
the export must not be overwritten unseen. The core checks prove the file and
the return; the window checks prove the button writes where the user says.

Run: python tests/verify_phone_export.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtWidgets import QApplication, QMessageBox as RealMessageBox

from core import models, phone_import
from core.models import Recipe
from support import seeded_conn
import ui.phone_import_dialog as dialog_module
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


def temp_folder(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=f"phone_export_{prefix}_"))


def material_id(conn, name: str) -> int:
    material = models.get_material_by_name(conn, name)
    assert material is not None and material.id is not None, name
    return int(material.id)


def export_blue(conn) -> int:
    """One percent recipe with a base row, an addition, and carried fields."""
    silica = material_id(conn, "Silica")
    cobalt = material_id(conn, "Cobalt Oxide")
    return models.save_recipe(
        conn,
        Recipe(
            id=None,
            name="Export Blue",
            target_cone="cone 6",
            notes="Fired well",
            tags="blue, matte",
            batch_weight=2000.0,
            batch_weight_unit="g",
        ),
        [
            (silica, 75.0, "percent", False),
            (material_id(conn, "EPK Kaolin"), 25.0, "percent", False),
            (cobalt, 1.0, "percent", True),
        ],
    )


# ---------------------------------------------------------------------
# The file itself
# ---------------------------------------------------------------------

def run_file_checks() -> None:
    print("== the file the phone reads ==")
    conn = seeded_conn("export_file")
    recipe_id = export_blue(conn)
    body, summary = phone_import.build_export(conn)

    check(
        "the body says it is a phone recipe file",
        body["format"] == phone_import.FORMAT,
    )
    check(
        "the body carries the same version the reader takes",
        body["version"] == phone_import.VERSION,
    )
    check(
        "the file says the names came from this database",
        body["materials"] == phone_import.DATABASE_LIST,
    )
    check("one recipe is in the file", len(body["recipes"]) == 1, str(len(body["recipes"])))

    entry = body["recipes"][0]
    check(
        "the recipe carries a desktop id the reader can trace",
        entry["id"] == f"desktop-{recipe_id}",
        str(entry.get("id")),
    )
    check("the recipe keeps its name", entry["name"] == "Export Blue")
    check("the recipe keeps its cone", entry["cone"] == "cone 6")
    check("the recipe keeps its unit", entry["unit"] == "percent")
    check("the recipe keeps its note", entry["notes"] == "Fired well")
    check(
        "the recipe keeps its tags",
        entry["tags"] == models.normalize_tags("blue, matte"),
        entry["tags"],
    )
    check("the recipe keeps its batch size", entry["batchWeight"] == 2000.0)
    check("the batch size keeps its unit", entry["batchWeightUnit"] == "g")
    check("every row is in the file", len(entry["items"]) == 3, str(len(entry["items"])))

    names = [item["name"] for item in entry["items"]]
    check(
        "each row is written under its material's name here",
        sorted(names) == ["Cobalt Oxide", "EPK Kaolin", "Silica"],
        str(names),
    )
    cobalt = [item for item in entry["items"] if item["name"] == "Cobalt Oxide"][0]
    check("an addition is marked as one", cobalt["isAddition"] is True)
    check("an addition keeps its amount", float(cobalt["amount"]) == 1.0)
    check(
        "the summary counts the recipes and rows",
        (summary.recipes, summary.rows) == (1, 3),
        f"{summary.recipes}, {summary.rows}",
    )
    check(
        "the file has no phone save time, so the phone's own clock decides",
        all("savedAt" not in recipe for recipe in body["recipes"]),
    )

    grams_conn = seeded_conn("export_grams")
    silica = material_id(grams_conn, "Silica")
    models.save_recipe(
        grams_conn,
        Recipe(id=None, name="By Weight", amount_unit="grams"),
        [(silica, 300.0, "grams", False)],
    )
    grams_body, _ = phone_import.build_export(grams_conn)
    check(
        "a grams recipe says grams, not percent",
        grams_body["recipes"][0]["unit"] == "grams",
        grams_body["recipes"][0]["unit"],
    )
    check(
        "a grams recipe keeps its amounts as weights",
        float(grams_body["recipes"][0]["items"][0]["amount"]) == 300.0,
    )


def run_skipped_checks() -> None:
    print("== rows and recipes that cannot be sent ==")
    conn = seeded_conn("export_skipped")
    silica = material_id(conn, "Silica")
    cobalt = material_id(conn, "Cobalt Oxide")
    models.save_recipe(
        conn,
        Recipe(id=None, name="One Row"),
        [(silica, 100.0, "percent", False)],
    )
    models.save_recipe(conn, Recipe(id=None, name="Nothing In It"), [])
    body, summary = phone_import.build_export(conn)

    names = [recipe["name"] for recipe in body["recipes"]]
    check("a recipe with no rows is left out of the file", names == ["One Row"], str(names))
    check("the summary counts the recipe it left out", summary.no_rows == 1, str(summary.no_rows))
    check(
        "the message names what it left out",
        "had no row with an amount" in summary.message,
        summary.message,
    )
    check("the message says the library does not change", "does not change" in summary.message)


# ---------------------------------------------------------------------
# The file comes back
# ---------------------------------------------------------------------

def run_round_trip_checks() -> None:
    print("== the same file coming back ==")
    conn = seeded_conn("export_round")
    recipe_id = export_blue(conn)
    folder = temp_folder("round")
    path = folder / phone_import.export_file_name()

    summary = phone_import.write_export(conn, path)
    check("the file is written where it was asked for", path.is_file(), str(path))
    check("the summary names the file", summary.path == path)

    export = phone_import.read_export(path)
    check("the reader takes the file it was given", len(export.recipes) == 1)
    check("the reader keeps the name", export.recipes[0].name == "Export Blue")
    check("the reader keeps the note", export.recipes[0].notes == "Fired well")
    check(
        "the reader keeps the tags",
        export.recipes[0].tags == models.normalize_tags("blue, matte"),
        str(export.recipes[0].tags),
    )
    check("the reader keeps the batch size", export.recipes[0].batch_weight == 2000.0)
    check("the reader keeps three rows", len(export.recipes[0].items) == 3)
    check(
        "the file says which material list it used",
        phone_import.library_source(export) == phone_import.DATABASE_LIST,
    )

    rows = phone_import.plan_import(conn, export)
    check(
        "an unchanged copy comes back as already here, not as a second recipe",
        rows[0].effective_action == phone_import.SAME,
        rows[0].action_text,
    )
    result = phone_import.apply_import(conn, export, rows)
    check("the return trip writes nothing", not result.changed and result.same == 1)
    here = models.get_recipe(conn, recipe_id)
    check("the recipe here keeps its three rows", here is not None and len(here.items) == 3)
    check("the library still holds one recipe", len(models.list_recipes(conn)) == 1)


def run_edited_here_checks() -> None:
    print("== the copy here changed after the export ==")
    conn = seeded_conn("export_edited_here")
    recipe_id = export_blue(conn)
    path = temp_folder("edited_here") / phone_import.export_file_name()
    phone_import.write_export(conn, path)

    silica = material_id(conn, "Silica")
    kaolin = material_id(conn, "EPK Kaolin")
    cobalt = material_id(conn, "Cobalt Oxide")
    models.save_recipe(
        conn,
        models.get_recipe(conn, recipe_id),
        [
            (silica, 70.0, "percent", False),
            (kaolin, 30.0, "percent", False),
            (cobalt, 1.0, "percent", True),
        ],
    )

    rows = phone_import.plan_import(conn, phone_import.read_export(path))
    check(
        "an edit here since the export is a conflict, not a silent update",
        rows[0].effective_action == phone_import.CONFLICT,
        rows[0].action_text,
    )
    result = phone_import.apply_import(conn, phone_import.read_export(path))
    here = models.get_recipe(conn, recipe_id)
    amounts = sorted(round(float(item.amount), 4) for item in here.items)
    check("the edit here is kept", amounts == [1.0, 30.0, 70.0], str(amounts))
    check("the conflict is reported", result.conflicts == 1, str(result.conflicts))


def run_edited_on_phone_checks() -> None:
    print("== the phone changed a recipe after the export ==")
    conn = seeded_conn("export_edited_phone")
    recipe_id = export_blue(conn)
    path = temp_folder("edited_phone") / phone_import.export_file_name()
    phone_import.write_export(conn, path)

    body = json.loads(path.read_text(encoding="utf-8"))
    for item in body["recipes"][0]["items"]:
        if item["name"] == "Silica":
            item["amount"] = 80
        if item["name"] == "EPK Kaolin":
            item["amount"] = 20
    path.write_text(json.dumps(body), encoding="utf-8")

    export = phone_import.read_export(path)
    rows = phone_import.plan_import(conn, export)
    check(
        "a change made on the phone updates the recipe it came from",
        rows[0].effective_action == phone_import.UPDATE,
        rows[0].action_text,
    )
    check("the change updates the recipe here, not a copy", rows[0].recipe_id == recipe_id)
    phone_import.apply_import(conn, export, rows)
    here = models.get_recipe(conn, recipe_id)
    by_name = {item.material_name: float(item.amount) for item in here.items}
    check("the phone's amounts are written", by_name.get("Silica") == 80.0, str(by_name))
    check("the library still holds one recipe", len(models.list_recipes(conn)) == 1)


# ---------------------------------------------------------------------
# Errors and records
# ---------------------------------------------------------------------

def run_writer_checks() -> None:
    print("== what the writer refuses and records ==")
    empty_conn = seeded_conn("export_empty")
    try:
        phone_import.write_export(empty_conn, temp_folder("empty") / "out.json")
        message = ""
    except ValueError as exc:
        message = str(exc)
    check(
        "an empty library is refused in a sentence, not an empty file",
        "No recipe" in message,
        message,
    )

    conn = seeded_conn("export_errors")
    recipe_id = export_blue(conn)
    folder = temp_folder("errors")
    try:
        phone_import.write_export(conn, folder / "missing" / "out.json")
        message = ""
    except ValueError as exc:
        message = str(exc)
    check(
        "a file that cannot be written says so",
        "Could not write" in message,
        message,
    )
    check("the message names the file", "out.json" in message, message)

    phone_import.write_export(conn, folder / "sent.json")
    row = conn.execute(
        "SELECT phone_id, recipe_id FROM phone_imports WHERE phone_id = ?",
        (f"desktop-{recipe_id}",),
    ).fetchone()
    check("the export records the recipe it sent", row is not None)
    check(
        "the record points at the recipe here",
        row is not None and int(row["recipe_id"]) == recipe_id,
    )

    check(
        "the suggested name is not one the import looks for",
        phone_import.find_newest_export(folder) is None,
    )
    name = phone_import.export_file_name()
    check(
        "the suggested name has the date in it",
        name.startswith(phone_import.EXPORT_PREFIX) and name.endswith(".json"),
        name,
    )
    check(
        "the id it writes is the one the reader traces back",
        phone_import.phone_id(7) == "desktop-7",
    )

    conn2 = seeded_conn("export_encoding")
    models.save_recipe(
        conn2,
        Recipe(id=None, name="Café Crème"),
        [(material_id(conn2, "Silica"), 100.0, "percent", False)],
    )
    path = folder / "accent.json"
    phone_import.write_export(conn2, path)
    text = path.read_text(encoding="utf-8")
    check("a name with an accent is written as UTF-8", "Café" in text, text[:80])
    check(
        "the reader gets the accent back",
        phone_import.read_export(path).recipes[0].name == "Café Crème",
    )


# ---------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------

class Messages:
    """Stands in for QMessageBox: records the boxes instead of showing them."""

    StandardButton = RealMessageBox.StandardButton

    def __init__(self) -> None:
        self.shown: list[str] = []

    def information(self, _parent, _title: str, text: str) -> None:
        self.shown.append(text)

    def warning(self, _parent, _title: str, text: str) -> None:
        self.shown.append(text)


class SaveDialog:
    """Stands in for QFileDialog.getSaveFileName: answers with one path."""

    answer: tuple[str, str] = ("", "")

    @classmethod
    def getSaveFileName(cls, *_args, **_kwargs):
        return cls.answer


def run_window_checks(app) -> None:
    print("== the window's button ==")
    conn = seeded_conn("export_window")
    export_blue(conn)
    folder = temp_folder("window")
    dialog = PhoneImportDialog(conn)

    check("the window has a button that sends recipes", hasattr(dialog, "export_button"))
    check("the button can be pressed", dialog.export_button.isEnabled())
    check(
        "the button says what it does",
        "phone" in dialog.export_button.text().lower(),
        dialog.export_button.text(),
    )
    check("the button explains itself", bool(dialog.export_button.toolTip()))
    check(
        "the line beside it says the library does not change",
        "does not change" in dialog.export_hint.text(),
        dialog.export_hint.text(),
    )

    real_file_dialog = dialog_module.QFileDialog
    real_messages = dialog_module.QMessageBox
    real_write = phone_import.write_export
    dialog_module.QFileDialog = SaveDialog
    dialog_module.QMessageBox = Messages()
    try:
        picked = folder / "sent.json"
        SaveDialog.answer = (str(picked), "Phone recipe file (*.json)")
        dialog.export_recipes()
        check("the button writes the file the user picked", picked.is_file(), str(picked))
        check(
            "the window says what it sent",
            "Sent 1 recipe" in dialog.summary_label.text(),
            dialog.summary_label.text(),
        )
        check(
            "the file the button wrote can be read back",
            len(phone_import.read_export(picked).recipes) == 1,
        )

        dialog.summary_label.setText("")
        before = sorted(path.name for path in folder.iterdir())
        SaveDialog.answer = ("", "")
        dialog.export_recipes()
        after = sorted(path.name for path in folder.iterdir())
        check("cancelling writes nothing", before == after, f"{before} -> {after}")
        check("cancelling leaves the message alone", dialog.summary_label.text() == "")

        def refuse(_conn, _path, _ids=None):
            raise ValueError("No recipe in your library has a row to send to the phone yet.")

        phone_import.write_export = refuse
        SaveDialog.answer = (str(folder / "refused.json"), "")
        dialog.export_recipes()
        shown = dialog_module.QMessageBox.shown
        check(
            "a refused export is shown in a sentence",
            bool(shown) and "No recipe" in shown[-1],
            str(shown),
        )
        check("a refused export writes no file", not (folder / "refused.json").exists())
    finally:
        dialog_module.QFileDialog = real_file_dialog
        dialog_module.QMessageBox = real_messages
        phone_import.write_export = real_write
        dialog.deleteLater()

    app.processEvents()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    run_file_checks()
    run_skipped_checks()
    run_round_trip_checks()
    run_edited_here_checks()
    run_edited_on_phone_checks()
    run_writer_checks()
    run_window_checks(app)
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
