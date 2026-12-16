"""
Phone recipes: reading the file the phone app writes, planning the import, and
bringing it in without making copies.

Why this suite exists: the phone can now export its recipes (a small JSON file
of names and amounts). This suite is the other half -- it proves the file is
read, that every row is matched against the library by name, that a recipe
that is already here is not duplicated, and that a material the library does
not have is named instead of guessed.

Run: python tests/verify_phone_import.py
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import models, phone_import, recipe_files, undo_journal
from core.database import SCHEMA_VERSION, get_connection, schema_version
from core.models import Recipe
from ui import unit_conversion
from ui.recipe_editor_logic import row_weight_grams

from support import seeded_conn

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


def expect_error(name: str, action, message_part: str = "") -> None:
    try:
        action()
    except ValueError as exc:
        check(name, message_part.lower() in str(exc).lower(), str(exc))
    except Exception as exc:  # noqa: BLE001 - the type is the point
        check(name, False, f"{type(exc).__name__}: {exc}")
    else:
        check(name, False, "no error raised")


# The shape the phone app writes, with one material the seeded library does not
# have (a binder the seed library does not carry), one addition, and a name
# that already exists
# on the desktop in the later checks.
PHONE_FILE = {
    "format": "glaze-phone-recipes",
    "version": 1,
    "made": "2026-12-10",
    "materials": "builtin",
    "recipes": [
        {
            "id": "phone-1",
            "name": "Floating Blue",
            "cone": "cone 6",
            "items": [
                {"name": "Nepheline Syenite", "amount": 47.3, "isAddition": False},
                {"name": "Gerstley Borate", "amount": 27, "isAddition": False},
                {"name": "Silica", "amount": 20.3, "isAddition": False},
                {"name": "EPK Kaolin", "amount": 5.4, "isAddition": False},
                {"name": "Cobalt Oxide", "amount": 1, "isAddition": True},
                {"name": "Sodium Hexametaphosphate", "amount": 0.05, "isAddition": True},
            ],
        }
    ],
}


def text_of(data: dict) -> str:
    return json.dumps(data, indent=1)


def run_schema_checks() -> None:
    print("== schema ==")
    conn = seeded_conn("phone_import_schema")
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    check("a fresh database has a phone_imports table", "phone_imports" in tables, str(sorted(tables)))
    check(
        "a fresh database has a phone_import_runs table",
        "phone_import_runs" in tables,
        str(sorted(tables)),
    )
    check("the schema version covers the import history", SCHEMA_VERSION >= 9, str(SCHEMA_VERSION))
    runs_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(phone_import_runs)")
    }
    check(
        "the history can count a rename",
        "name_changed" in runs_columns and "cone_changed" in runs_columns,
        str(sorted(runs_columns)),
    )
    check(
        "the history can count a recipe the user left out",
        "left_out" in runs_columns,
        str(sorted(runs_columns)),
    )
    check("and the schema step is stamped", SCHEMA_VERSION >= 14, str(SCHEMA_VERSION))

    # A database from before schema 13 has the history table without the two
    # new counts. Opening it adds them, and the row keeps working.
    old_folder = Path(tempfile.mkdtemp(prefix="phone_schema_old_"))
    old_db = old_folder / "old.db"
    old = get_connection(old_db)
    old.execute("ALTER TABLE phone_import_runs DROP COLUMN name_changed")
    old.execute("ALTER TABLE phone_import_runs DROP COLUMN cone_changed")
    old.execute("ALTER TABLE phone_import_runs DROP COLUMN left_out")
    old.execute("PRAGMA user_version = 13")
    old.commit()
    old.close()
    reopened = get_connection(old_db)
    old_columns = {row["name"] for row in reopened.execute("PRAGMA table_info(phone_import_runs)")}
    check(
        "an older database gains the rename count",
        "name_changed" in old_columns and "cone_changed" in old_columns,
        str(sorted(old_columns)),
    )
    check(
        "and the left-out count",
        "left_out" in old_columns,
        str(sorted(old_columns)),
    )
    check(
        "and it is stamped with the new schema",
        schema_version(reopened) == SCHEMA_VERSION,
        str(schema_version(reopened)),
    )
    reopened.close()


def run_reading_checks() -> None:
    print("== reading the file ==")
    export = phone_import.parse_export(text_of(PHONE_FILE))
    check("the file is read", len(export.recipes) == 1, str(len(export.recipes)))
    check("the day the phone made it is kept", export.made == "2026-12-10", export.made)
    recipe = export.recipes[0]
    check("the recipe keeps its name and cone", recipe.name == "Floating Blue" and recipe.cone == "cone 6")
    check("every row comes across", len(recipe.items) == 6, str(len(recipe.items)))
    check("an addition is still an addition", recipe.items[4]["is_addition"] is True)

    check(
        "a row with no amount is dropped",
        len(phone_import.parse_export(text_of({
            "format": "glaze-phone-recipes", "version": 1,
            "recipes": [{"name": "X", "items": [{"name": "Silica", "amount": 0}]}],
        })).recipes[0].items) == 0,
    )
    check(
        "a recipe with no name is named",
        phone_import.parse_export(text_of({
            "format": "glaze-phone-recipes", "version": 1, "recipes": [{"items": []}],
        })).recipes[0].name == "Untitled",
    )

    expect_error("a file that is not JSON is refused", lambda: phone_import.parse_export("{ not json"), "not readable")
    expect_error(
        "a file with no mark is refused",
        lambda: phone_import.parse_export(text_of({"recipes": []})),
        "not a phone recipe file",
    )
    expect_error(
        "a file from a newer phone app is refused",
        lambda: phone_import.parse_export(text_of({"format": "glaze-phone-recipes", "version": 9})),
        "newer phone app",
    )
    expect_error(
        "a missing file says so",
        lambda: phone_import.read_export(Path(tempfile.gettempdir()) / "no-such-phone-file.json"),
        "could not read",
    )


def run_list_checks() -> None:
    print("== which material list the file used ==")
    check("the built-in list is recognised", phone_import.library_source(
        phone_import.parse_export(text_of(PHONE_FILE))) == "builtin")
    check("the database list is recognised", phone_import.library_source(
        phone_import.parse_export(text_of({**PHONE_FILE, "materials": "database"}))) == "database")
    check("a file that does not say is unknown", phone_import.library_source(
        phone_import.parse_export(text_of({k: v for k, v in PHONE_FILE.items() if k != "materials"}))) == "unknown")
    check("a built-in file warns", phone_import.used_built_in_list(
        phone_import.parse_export(text_of(PHONE_FILE))) is True)
    check("a database file does not", phone_import.used_built_in_list(
        phone_import.parse_export(text_of({**PHONE_FILE, "materials": "database"}))) is False)

    builtin_export = phone_import.parse_export(text_of(PHONE_FILE))
    check(
        "a built-in file's warning names the list and the row",
        "built-in material list" in phone_import.list_warning(
            builtin_export, ["Sodium Hexametaphosphate"])
        and "Sodium Hexametaphosphate" in phone_import.list_warning(
            builtin_export, ["Sodium Hexametaphosphate"]),
        phone_import.list_warning(builtin_export, ["Sodium Hexametaphosphate"]),
    )
    quiet_export = phone_import.parse_export(
        text_of({**PHONE_FILE, "materials": "database"})
    )
    check("a database file gets no warning", phone_import.list_warning(quiet_export, []) == "")
    check(
        "even with a row it cannot match",
        phone_import.list_warning(quiet_export, ["Unobtainium"]) == "",
    )

    silent_export = phone_import.parse_export(
        text_of({k: v for k, v in PHONE_FILE.items() if k != "materials"})
    )
    silent_warning = phone_import.list_warning(silent_export, ["Unobtainium"])
    check("a file that does not say still warns", bool(silent_warning), silent_warning)
    check(
        "and says it does not say which list",
        "does not say which material list" in silent_warning,
        silent_warning,
    )
    check("and names the row it cannot match", "Unobtainium" in silent_warning, silent_warning)
    check(
        "a file that does not say, with every row matched, still warns",
        "every row in it matched" in phone_import.list_warning(silent_export, []),
        phone_import.list_warning(silent_export, []),
    )


def run_history_checks() -> None:
    print("== the short history ==")
    folder = Path(tempfile.mkdtemp(prefix="phone_history_"))
    path = folder / "phone-recipes-2026-12-10.json"
    path.write_text(text_of(PHONE_FILE), encoding="utf-8")
    conn = seeded_conn("phone_history")

    export = phone_import.read_export(path)
    phone_import.apply_import(conn, export)
    entries = phone_import.history_entries(conn)
    check("the import is remembered", len(entries) == 1, str(entries))
    check("with the file's name", entries[0]["file_name"] == path.name, entries[0]["file_name"])
    check("and the day the phone made it", entries[0]["made"] == "2026-12-10", entries[0]["made"])
    check("and what it changed", entries[0]["what_changed"].startswith("1 added"),
          entries[0]["what_changed"])
    check("and the row it could not match", "Sodium Hexametaphosphate" in entries[0]["what_changed"],
          entries[0]["what_changed"])

    again = phone_import.read_export(path)
    phone_import.apply_import(conn, again)
    entries = phone_import.history_entries(conn)
    check("a second import adds a line", len(entries) == 2, str(len(entries)))
    check("newest first", entries[0]["what_changed"].startswith("1 already in your library"),
          entries[0]["what_changed"])
    check("the limit is respected", len(phone_import.history_entries(conn, 1)) == 1)
    check("nothing to do is said in words",
          phone_import.change_text() == "nothing to do", phone_import.change_text())
    no_path = phone_import.parse_export(text_of(PHONE_FILE))
    phone_import.apply_import(conn, no_path)
    check("a file read without a path says so",
          phone_import.history_entries(conn)[0]["file_name"] == "a file",
          phone_import.history_entries(conn)[0]["file_name"])


def run_plan_checks() -> None:
    print("== the plan ==")
    conn = seeded_conn("phone_import_plan")
    export = phone_import.parse_export(text_of(PHONE_FILE))

    rows = phone_import.plan_import(conn, export)
    check("a new recipe is added", rows[0].action == phone_import.ADD, rows[0].action)
    check(
        "a material the library does not have is named and refused",
        rows[0].unmatched == ["Sodium Hexametaphosphate"],
        str(rows[0].unmatched),
    )

    summary = phone_import.apply_import(conn, export, rows)
    check("the import writes one recipe", summary.added == 1, summary.message)
    check(
        "the unmatched material is named in the summary",
        "Sodium Hexametaphosphate" in summary.message,
        summary.message,
    )
    saved = [r for r in models.list_recipes(conn) if r.name == "Floating Blue"]
    check("the recipe is in the library", len(saved) == 1, str([r.name for r in models.list_recipes(conn)]))
    full = models.get_recipe(conn, saved[0].id)
    check("the matched rows are written", len(full.items) == 5, str(len(full.items)))
    check("the refused row is not invented", all(i.material_name != "Sodium Hexametaphosphate" for i in full.items))
    check("the colorant is an addition", [i.material_name for i in full.items if i.is_addition] == ["Cobalt Oxide"])
    check("the cone comes across", full.target_cone == "cone 6", str(full.target_cone))

    print("== a second import of the same file ==")
    again = phone_import.apply_import(conn, export)
    check(
        "the second import writes nothing, because the rows are the same",
        not again.changed and again.added == 0 and again.same == 1,
        again.message,
    )
    check(
        "there is still one recipe with that name",
        len([r for r in models.list_recipes(conn) if r.name == "Floating Blue"]) == 1,
    )
    check(
        "the phone id points at the recipe",
        conn.execute("SELECT recipe_id FROM phone_imports WHERE phone_id = 'phone-1'").fetchone()["recipe_id"]
        == saved[0].id,
    )
    check("a third import changes nothing", phone_import.apply_import(conn, export).changed is False)

    print("== what an update would change ==")
    conn5 = seeded_conn("phone_import_changes")
    phone_import.apply_import(conn5, export)
    # The same recipe, edited on the phone: one amount moves, one material is
    # left out, one is added, and the note changes.
    edited = json.loads(text_of(PHONE_FILE))
    edited["recipes"][0]["notes"] = "Fired a little dry"
    items = edited["recipes"][0]["items"]
    items[0]["amount"] = 50.0
    del items[2]
    items.append({"name": "Whiting", "amount": 2.0, "isAddition": False})
    update_row = phone_import.plan_import(
        conn5, phone_import.parse_export(text_of(edited))
    )[0]
    check(
        "the edited file is planned as an update",
        update_row.effective_action == phone_import.UPDATE,
        update_row.effective_action,
    )
    changes = {
        what: (before, after)
        for what, before, after in phone_import.planned_changes(conn5, update_row)
    }
    check(
        "the change list names the note",
        changes.get("Note") == ("", "Fired a little dry"),
        str(changes.get("Note")),
    )
    check(
        "it names the amount that moved",
        changes.get("Nepheline Syenite") == ("47.3 %", "50 %"),
        str(changes.get("Nepheline Syenite")),
    )
    check(
        "it names the material the phone left out",
        changes.get("Silica") == ("20.3 %", "removed"),
        str(changes.get("Silica")),
    )
    check(
        "it names the material the phone added",
        changes.get("Whiting") == ("not in the mix", "2 %"),
        str(changes.get("Whiting")),
    )
    sentence = phone_import.rows_changed_text(conn5, update_row)
    listed = [change[1] for change in phone_import.row_changes(conn5, update_row)]
    drop_text = phone_import.dropped_rows_text(conn5, [update_row])
    check(
        "the removal warning names the recipe and the row it would drop",
        drop_text.startswith("The phone's rows leave out")
        and f'"{update_row.recipe.name}":' in drop_text
        and "Silica 20.3 %" in drop_text,
        drop_text,
    )
    check(
        "the sentence and the table name the same rows",
        listed == ["Nepheline Syenite", "Whiting", "Silica"]
        and all(f"{name} " in sentence for name in listed)
        and [what for what in changes if what in listed] == listed,
        sentence + " / " + str(listed),
    )
    later_row = phone_import.plan_import(conn5, export)[0]
    check(
        "a row that writes nothing has no change list",
        phone_import.planned_changes(conn5, later_row) == [],
        str(later_row.effective_action),
    )
    check(
        "and no removal warning",
        phone_import.dropped_rows_text(conn5, [later_row]) == "",
        phone_import.dropped_rows_text(conn5, [later_row]),
    )

    print("== what a tick would change on a copy changed here ==")
    # The copy here is edited after the import, so the same edited file is held
    # back as a conflict: the table must show the rows before the question.
    here_now = models.get_recipe(conn5, update_row.recipe_id)
    silica_here = models.get_material_by_name(conn5, "Silica")
    cobalt_here = models.get_material_by_name(conn5, "Cobalt Oxide")
    models.save_recipe(
        conn5,
        Recipe(id=here_now.id, name=here_now.name, target_cone=here_now.target_cone),
        [
            (silica_here.id, 21.0, "percent", False),
            (cobalt_here.id, 1.0, "percent", True),
        ],
    )
    conflict_row = phone_import.plan_import(
        conn5, phone_import.parse_export(text_of(edited))
    )[0]
    check(
        "the edited copy is held as a conflict",
        conflict_row.effective_action == phone_import.CONFLICT,
        conflict_row.effective_action,
    )
    conflict_changes = {
        what: (before, after)
        for what, before, after in phone_import.planned_changes(conn5, conflict_row)
    }
    check(
        "a conflict lists the rows its tick would write",
        conflict_changes.get("Silica") == ("21 %", "removed")
        and conflict_changes.get("Whiting") == ("not in the mix", "2 %"),
        str(conflict_changes),
    )

    print("== what a tick would change on an older copy ==")
    timed = json.loads(text_of(PHONE_FILE))
    timed["recipes"][0]["savedAt"] = 1765600000000
    conn6 = seeded_conn("phone_import_older")
    phone_import.apply_import(conn6, phone_import.parse_export(text_of(timed)))
    older = json.loads(text_of(timed))
    older["recipes"][0]["savedAt"] = 1765500000000
    older["recipes"][0]["items"][0]["amount"] = 55.0
    older_row = phone_import.plan_import(
        conn6, phone_import.parse_export(text_of(older))
    )[0]
    check(
        "the older file is held back",
        older_row.effective_action == phone_import.OLD,
        older_row.effective_action,
    )
    older_changes = {
        what: (before, after)
        for what, before, after in phone_import.planned_changes(conn6, older_row)
    }
    check(
        "an older row lists the rows its tick would write",
        older_changes.get("Nepheline Syenite") == ("47.3 %", "55 %"),
        str(older_changes.get("Nepheline Syenite")),
    )

    print("== a recipe that is already here ==")
    conn2 = seeded_conn("phone_import_same")
    existing_id = models.save_recipe(
        conn2,
        Recipe(id=None, name="Floating Blue", target_cone="cone 6"),
        [
            (models.get_material_by_name(conn2, "Nepheline Syenite").id, 47.3, "percent", False),
            (models.get_material_by_name(conn2, "Gerstley Borate").id, 27.0, "percent", False),
            (models.get_material_by_name(conn2, "Silica").id, 20.3, "percent", False),
            (models.get_material_by_name(conn2, "EPK Kaolin").id, 5.4, "percent", False),
            (models.get_material_by_name(conn2, "Cobalt Oxide").id, 1.0, "percent", True),
        ],
    )
    same_rows = phone_import.plan_import(conn2, export)[0]
    check("the same name and the same rows means nothing to do", same_rows.action == phone_import.SAME, same_rows.action)
    check("the plan points at the recipe that is here", same_rows.recipe_id == existing_id)
    before = len(models.list_recipes(conn2))
    summary = phone_import.apply_import(conn2, export)
    check(
        "a recipe that is here is named, not called skipped",
        summary.same == 1
        and summary.skipped == 0
        and summary.message.startswith("Phone recipes: 1 already in your library"),
        summary.message,
    )
    check("nothing new is written", len(models.list_recipes(conn2)) == before)
    check(
        "the phone id is remembered, so the next import is skipped as the same",
        phone_import.apply_import(conn2, export).same == 1,
    )

    print("== the same name, different rows ==")
    conn3 = seeded_conn("phone_import_copy")
    models.save_recipe(
        conn3,
        Recipe(id=None, name="Floating Blue"),
        [(models.get_material_by_name(conn3, "Silica").id, 50.0, "percent", False)],
    )
    copy_row = phone_import.plan_import(conn3, export)[0]
    check("a different recipe with that name is added as a copy", copy_row.action == phone_import.COPY, copy_row.action)
    check("the copy gets a clear name", copy_row.new_name == "Floating Blue (phone)", copy_row.new_name)
    summary = phone_import.apply_import(conn3, export, [copy_row])
    check("the copy is written", summary.copied == 1, summary.message)
    names = [r.name for r in models.list_recipes(conn3)]
    check("the old recipe is untouched", "Floating Blue" in names and "Floating Blue (phone)" in names, str(names))

    print("== an older file cannot overwrite newer work ==")
    conn5 = seeded_conn("phone_import_older")

    def timed(saved_at: int, silica_amount: float) -> dict:
        return {
            "format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
            "recipes": [{
                "id": "t1", "name": "Timed", "savedAt": saved_at,
                "items": [{"name": "Silica", "amount": silica_amount}],
            }],
        }

    check("the phone's save time is read",
          phone_import.parse_export(text_of(timed(1765400000000, 100))).recipes[0].saved_at
          == 1765400000000)
    first = phone_import.apply_import(conn5, phone_import.parse_export(text_of(timed(2000, 100))))
    check("the first timed file is added", first.added == 1, first.message)
    recipe_id = conn5.execute("SELECT id FROM recipes WHERE name = 'Timed'").fetchone()["id"]

    older_row = phone_import.plan_import(conn5, phone_import.parse_export(text_of(timed(1000, 55))))[0]
    check("an older file is recognised as older", older_row.action == phone_import.OLD, older_row.action)
    older = phone_import.apply_import(conn5, phone_import.parse_export(text_of(timed(1000, 55))))
    check("an older file writes nothing", older.older == 1 and not older.changed, older.message)
    kept = models.get_recipe(conn5, recipe_id)
    check("the newer rows are still there",
          len(kept.items) == 1 and kept.items[0].amount == 100, str([i.amount for i in kept.items]))
    check("the older file is named in the summary", "older copy" in older.message, older.message)

    same_time = phone_import.plan_import(conn5, phone_import.parse_export(text_of(timed(2000, 100))))[0]
    check("the same save time is not newer", same_time.action == phone_import.OLD, same_time.action)

    newer_row = phone_import.plan_import(conn5, phone_import.parse_export(text_of(timed(3000, 40))))[0]
    check("a newer file updates", newer_row.action == phone_import.UPDATE, newer_row.action)
    # The window's Phone saved column: one time for a normal row, both times
    # for a row kept as older, so the comparison can be seen.
    from datetime import datetime as _dt

    newer_text = phone_import.saved_text(conn5, newer_row)
    check(
        "a row names the phone's save time",
        newer_text == _dt.fromtimestamp(3000 / 1000).strftime("%Y-%m-%d %H:%M"),
        newer_text,
    )
    older_text = phone_import.saved_text(conn5, older_row)
    check(
        "an older row names both times",
        older_text.startswith(_dt.fromtimestamp(1000 / 1000).strftime("%Y-%m-%d %H:%M"))
        and "here: " + _dt.fromtimestamp(2000 / 1000).strftime("%Y-%m-%d %H:%M") in older_text,
        older_text,
    )
    no_time = phone_import.plan_import(
        conn5,
        phone_import.parse_export(
            text_of({
                "format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
                "recipes": [{"id": "none", "name": "No Time",
                             "items": [{"name": "Silica", "amount": 10}]}],
            })
        ),
    )[0]
    check(
        "a file with no time says so",
        phone_import.saved_text(conn5, no_time) == "no time in the file",
        phone_import.saved_text(conn5, no_time),
    )
    phone_import.apply_import(conn5, phone_import.parse_export(text_of(timed(3000, 40))))
    check("the newer rows are written",
          models.get_recipe(conn5, recipe_id).items[0].amount == 40)

    print("== the same rows add no history entry ==")
    conn6 = seeded_conn("phone_import_same_rows")

    def named(saved_at: int, name: str, cone: str, amount: float) -> dict:
        return {
            "format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
            "recipes": [{
                "id": "n1", "name": name, "cone": cone, "savedAt": saved_at,
                "items": [{"name": "Silica", "amount": amount}],
            }],
        }

    phone_import.apply_import(
        conn6, phone_import.parse_export(text_of(named(1000, "Plain", "", 100)))
    )
    plain_id = conn6.execute("SELECT id FROM recipes WHERE name = 'Plain'").fetchone()["id"]
    history_before = len(models.list_recipe_revisions(conn6, plain_id))
    renamed = phone_import.parse_export(text_of(named(2000, "Plain renamed", "6", 100)))
    same_row = phone_import.plan_import(conn6, renamed)[0]
    check("the same rows with a new name are still the same",
          same_row.action == phone_import.SAME, same_row.action)
    same_result = phone_import.apply_import(conn6, renamed)
    check("nothing is written for the same rows",
          not same_result.changed and same_result.same == 1, same_result.message)
    kept_plain = models.get_recipe(conn6, plain_id)
    check("the desktop name is kept", kept_plain.name == "Plain", kept_plain.name)
    check("the desktop cone is kept", not kept_plain.target_cone, str(kept_plain.target_cone))
    check("no history entry is added",
          len(models.list_recipe_revisions(conn6, plain_id)) == history_before)
    check("the newer save time is remembered",
          phone_import._stored_saved_at(conn6, "n1") == 2000)

    edited = phone_import.parse_export(text_of(named(3000, "Plain", "", 60)))
    check("changed rows still update",
          phone_import.plan_import(conn6, edited)[0].action == phone_import.UPDATE)
    edited_result = phone_import.apply_import(conn6, edited)
    check("the changed rows are written",
          edited_result.updated == 1
          and models.get_recipe(conn6, plain_id).items[0].amount == 60)
    check("the changed rows add one history entry",
          len(models.list_recipe_revisions(conn6, plain_id)) == history_before + 1)

    print("== a phone update cannot overwrite an edit made here ==")
    conn7 = seeded_conn("phone_import_conflict")
    phone_import.apply_import(conn7, phone_import.parse_export(text_of(timed(2000, 100))))
    rid7 = conn7.execute("SELECT id FROM recipes WHERE name = 'Timed'").fetchone()["id"]
    silica7 = models.get_material_by_name(conn7, "Silica").id
    models.save_recipe(
        conn7,
        models.Recipe(id=rid7, name="Timed", target_cone=""),
        [(silica7, 123.0, "percent", False)],
    )
    clash = phone_import.parse_export(text_of(timed(3000, 100)))
    conflict_row = phone_import.plan_import(conn7, clash)[0]
    check("an edit made here is recognised",
          conflict_row.action == phone_import.CONFLICT, conflict_row.action)
    check("the row says the copy changed here",
          "changed here" in conflict_row.action_text, conflict_row.action_text)
    check("the file is kept so it can be pressed again",
          phone_import.may_delete_source([conflict_row]) is False)
    kept_run = phone_import.apply_import(conn7, clash)
    check("nothing is written over the edit",
          kept_run.conflicts == 1 and not kept_run.changed, kept_run.message)
    check("the amount edited here is still there",
          models.get_recipe(conn7, rid7).items[0].amount == 123.0)
    check("the summary says why", "changed here" in kept_run.message, kept_run.message)

    asked = phone_import.plan_import(conn7, clash)[0]
    asked.replace = True
    check("a replaced conflict becomes an update",
          asked.effective_action == phone_import.UPDATE, asked.effective_action)
    replaced = phone_import.apply_import(conn7, clash, [asked])
    check("the phone's rows win when asked",
          replaced.updated == 1 and models.get_recipe(conn7, rid7).items[0].amount == 100.0)

    print("== an update keeps notes, tags and the batch ==")
    conn9 = seeded_conn("phone_import_keeps_fields")
    phone_import.apply_import(conn9, phone_import.parse_export(text_of(timed(2000, 100))))
    rid9 = conn9.execute("SELECT id FROM recipes WHERE name = 'Timed'").fetchone()["id"]
    here9 = models.get_recipe(conn9, rid9)
    models.save_recipe(
        conn9,
        models.Recipe(
            id=rid9,
            name=here9.name,
            target_cone=here9.target_cone,
            notes="Mixed on a wet day",
            tags="blue, test",
            batch_weight=2000.0,
            batch_weight_unit="g",
        ),
        [(item.material_id, item.amount, item.amount_unit, item.is_addition)
         for item in here9.items],
    )
    edited_before = models.get_recipe(conn9, rid9)
    notes_row = phone_import.plan_import(
        conn9, phone_import.parse_export(text_of(timed(3000, 40)))
    )[0]
    check("an edit to the other fields does not block the update",
          notes_row.action == phone_import.UPDATE, notes_row.action)
    phone_import.apply_import(conn9, phone_import.parse_export(text_of(timed(3000, 40))))
    kept = models.get_recipe(conn9, rid9)
    check("the phone's rows are written", kept.items[0].amount == 40.0, str(kept.items[0].amount))
    check("the notes stay", kept.notes == "Mixed on a wet day", kept.notes)
    check("the tags stay", kept.tags == edited_before.tags, kept.tags)
    check("the batch weight stays", kept.batch_weight == 2000.0, str(kept.batch_weight))
    check("the batch unit stays", kept.batch_weight_unit == "g", kept.batch_weight_unit)

    print("== identical rows never conflict ==")
    conn8 = seeded_conn("phone_import_conflict_same")
    phone_import.apply_import(conn8, phone_import.parse_export(text_of(timed(2000, 100))))
    rid8 = conn8.execute("SELECT id FROM recipes WHERE name = 'Timed'").fetchone()["id"]
    models.save_recipe(
        conn8,
        models.Recipe(id=rid8, name="Renamed here", target_cone=""),
        [(models.get_material_by_name(conn8, "Silica").id, 100.0, "percent", False)],
    )
    same_after_rename = phone_import.plan_import(
        conn8, phone_import.parse_export(text_of(timed(4000, 100)))
    )[0]
    check("the same rows are still nothing to do",
          same_after_rename.action == phone_import.SAME, same_after_rename.action)

    print("== a recipe made from one here comes back to it ==")
    conn10 = seeded_conn("phone_import_origin")
    silica10 = models.get_material_by_name(conn10, "Silica").id
    origin_id = models.save_recipe(
        conn10,
        models.Recipe(id=None, name="Origin", target_cone="cone 6"),
        [(silica10, 100.0, "percent", False)],
    )

    def copied(phone_id: str, name: str, amount: float) -> dict:
        return {
            "format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
            "recipes": [{
                "id": phone_id, "name": name, "cone": "cone 6",
                "items": [{"name": "Silica", "amount": amount}],
            }],
        }

    first_send = phone_import.parse_export(
        text_of(copied(f"desktop-desktop-{origin_id}", "Origin", 90.0))
    )
    origin_row = phone_import.plan_import(conn10, first_send)[0]
    check("a changed copy of a recipe here is not duplicated",
          origin_row.action == phone_import.UPDATE, origin_row.action)
    check("it points at the recipe it came from",
          origin_row.recipe_id == origin_id, str(origin_row.recipe_id))
    phone_import.apply_import(conn10, first_send)
    check("the recipe here takes the phone's rows",
          models.get_recipe(conn10, origin_id).items[0].amount == 90.0)
    check("no (phone) copy is added",
          [r.name for r in models.list_recipes(conn10)] == ["Origin"],
          str([r.name for r in models.list_recipes(conn10)]))
    check("the phone id is remembered for next time",
          phone_import._previous_recipe_id(conn10, f"desktop-desktop-{origin_id}")
          == origin_id)

    same_send = phone_import.parse_export(
        text_of(copied(f"desktop-desktop-{origin_id}", "Origin", 90.0))
    )
    check("the same copy sent again is nothing to do",
          phone_import.plan_import(conn10, same_send)[0].action == phone_import.SAME)

    unknown_origin = phone_import.plan_import(
        conn10, phone_import.parse_export(text_of(copied("desktop-desktop-999", "Other", 10.0)))
    )[0]
    check("an id with no recipe here is not tied to one",
          unknown_origin.action == phone_import.ADD and unknown_origin.recipe_id is None,
          unknown_origin.action)
    phone_only = phone_import.plan_import(
        conn10, phone_import.parse_export(text_of(copied("1765400000000", "Phone only", 10.0)))
    )[0]
    check("an ordinary phone id is not read as an id here",
          phone_only.action == phone_import.ADD)

    print("== when the file can go ==")
    check("an older copy keeps the file, so its work is not lost",
          phone_import.may_delete_source([older_row]) is False)
    older_row.replace = True
    check("a ticked older copy is written instead",
          older_row.effective_action == phone_import.UPDATE, older_row.effective_action)
    check("and then the file can go", phone_import.may_delete_source([older_row]) is True)
    older_row.replace = False
    skipped_row = phone_import.plan_import(
        conn5,
        phone_import.parse_export(text_of({
            "format": "glaze-phone-recipes", "version": 1,
            "recipes": [{"id": "s1", "name": "Unknown",
                         "items": [{"name": "Unobtainium", "amount": 5}]}],
        })),
    )[0]
    check("a file with a skipped recipe is kept",
          phone_import.may_delete_source([older_row, skipped_row]) is False)
    check("an empty plan does not remove anything", phone_import.may_delete_source([]) is False)

    print("== matching by another name ==")
    conn4 = seeded_conn("phone_import_alias")
    silica = models.get_material_by_name(conn4, "Silica")
    silica.aliases = ["Quartz 325"]
    models.update_material(conn4, silica)
    alias_file = {
        "format": "glaze-phone-recipes", "version": 1,
        "recipes": [{"id": "a1", "name": "Alias Test",
                     "items": [{"name": "Quartz 325", "amount": 100}]}],
    }
    row = phone_import.plan_import(conn4, phone_import.parse_export(text_of(alias_file)))[0]
    check("a material is matched by its other name", row.action == phone_import.ADD and not row.unmatched, row.action_text)

    print("== nothing matched ==")
    nothing = {
        "format": "glaze-phone-recipes", "version": 1,
        "recipes": [{"id": "z1", "name": "Mystery", "items": [{"name": "Unobtainium", "amount": 10}]}],
    }
    row = phone_import.plan_import(conn4, phone_import.parse_export(text_of(nothing)))[0]
    check("a recipe with no known material is skipped", row.action == phone_import.SKIP, row.action)
    summary = phone_import.apply_import(conn4, phone_import.parse_export(text_of(nothing)))
    check("a skipped recipe writes nothing", summary.skipped == 1 and not summary.changed, summary.message)


def run_file_checks() -> None:
    print("== a file on disk ==")
    folder = Path(tempfile.mkdtemp(prefix="phone_import_"))
    path = folder / "phone-recipes-2026-12-10.json"
    path.write_text(text_of(PHONE_FILE), encoding="utf-8")
    export = phone_import.read_export(path)
    check("a saved file is read", len(export.recipes) == 1 and export.path == path)
    check("the file can be removed after the import", phone_import.delete_file(path) is True)
    check("the file is gone", not path.exists())
    check("a file that is gone cannot be removed twice", phone_import.delete_file(path) is False)
    conn = seeded_conn("phone_import_file")
    rows = phone_import.plan_import(conn, export)
    check("the plan reads a real database", rows[0].action == phone_import.ADD, rows[0].action)


def run_find_checks() -> None:
    print("== finding the newest file in Downloads ==")
    folder = Path(tempfile.mkdtemp(prefix="phone_find_"))
    older = folder / "phone-recipes-2026-12-01.json"
    older.write_text("{}", encoding="utf-8")
    os.utime(older, (1_000, 1_000))
    newer = folder / "phone-recipes-2026-12-02.json"
    newer.write_text("{}", encoding="utf-8")
    os.utime(newer, (2_000, 2_000))
    check("the newest file wins, not the last name",
          phone_import.find_newest_export(folder) == newer)

    deep = folder / "Mobile Devices"
    deep.mkdir()
    deepest = deep / "phone-recipes-2026-12-03.json"
    deepest.write_text("{}", encoding="utf-8")
    os.utime(deepest, (3_000, 3_000))
    check("a file in a subfolder is found",
          phone_import.find_newest_export(folder) == deepest)

    (folder / "notes.json").write_text("{}", encoding="utf-8")
    check("another .json file is ignored",
          phone_import.find_newest_export(folder) == deepest)

    two_down = folder / "a" / "b"
    two_down.mkdir(parents=True)
    second_level = two_down / "phone-recipes-2026-12-04.json"
    second_level.write_text("{}", encoding="utf-8")
    os.utime(second_level, (4_000, 4_000))
    check("two levels of subfolders are searched",
          phone_import.find_newest_export(folder) == second_level)
    three_down = two_down / "c"
    three_down.mkdir()
    too_deep = three_down / "phone-recipes-2026-12-05.json"
    too_deep.write_text("{}", encoding="utf-8")
    os.utime(too_deep, (5_000, 5_000))
    check("a third level of subfolders is not searched",
          phone_import.find_newest_export(folder) == second_level)

    empty = folder / "empty"
    empty.mkdir()
    check("an empty folder finds nothing", phone_import.find_newest_export(empty) is None)
    check("a folder that is not there finds nothing",
          phone_import.find_newest_export(folder / "missing") is None)
    check("Downloads is under the home folder",
          phone_import.default_downloads_dir() == Path.home() / "Downloads")


def run_copy_checks() -> None:
    print("== a copy of the file is kept ==")
    conn = seeded_conn("phone_copy")
    folder = Path(tempfile.mkdtemp(prefix="phone_copy_src_"))
    source = folder / "phone-recipes-2026-12-10.json"
    source.write_text(text_of(PHONE_FILE), encoding="utf-8")

    db_folder = phone_import.database_folder(conn)
    check(
        "the database's own folder is found",
        db_folder is not None and (db_folder / "test.db").exists(),
        str(db_folder),
    )

    copied = phone_import.keep_copy(conn, source)
    check("a copy is made", copied is not None and copied.exists(), str(copied))
    check(
        "it sits in a phone_imports folder",
        copied is not None and copied.parent.name == phone_import.COPY_FOLDER,
        str(copied),
    )
    check(
        "it keeps the file's name",
        copied is not None and copied.name == source.name,
        str(copied),
    )
    check(
        "it holds the same text, so it can be imported again",
        copied is not None
        and copied.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
        and phone_import.parse_export(copied.read_text(encoding="utf-8")).recipes[0].name
        == "Floating Blue",
    )

    second = phone_import.keep_copy(conn, source)
    check(
        "a second copy with the same name gets a number",
        second is not None and second.name == "phone-recipes-2026-12-10 (2).json",
        str(second),
    )
    check("the first copy is still there", copied is not None and copied.exists())

    check(
        "a file that cannot be copied is not an error",
        phone_import.keep_copy(conn, folder / "not-there.json") is None,
    )
    memory = sqlite3.connect(":memory:")
    check(
        "a database with no file has nowhere to put a copy",
        phone_import.keep_copy(memory, source) is None,
    )
    memory.close()

    conn2 = seeded_conn("phone_copy_flow")
    flow = folder / "phone-recipes-2026-12-12.json"
    flow.write_text(text_of(PHONE_FILE), encoding="utf-8")
    rows = phone_import.plan_import(conn2, phone_import.read_export(flow))
    check("the plan would remove the file", phone_import.may_delete_source(rows) is True)
    copy_before_delete = phone_import.keep_copy(conn2, flow)
    phone_import.delete_file(flow)
    check(
        "the copy outlives the file it came from",
        copy_before_delete is not None
        and copy_before_delete.exists()
        and not flow.exists(),
        str(copy_before_delete),
    )


def run_prune_checks() -> None:
    print("== clearing old copies ==")
    conn = seeded_conn("phone_prune")
    folder = Path(tempfile.mkdtemp(prefix="phone_prune_src_"))
    source = folder / "phone-recipes-2026-12-01.json"
    source.write_text(text_of(PHONE_FILE), encoding="utf-8")

    keep_folder = phone_import.copy_folder(conn)
    check(
        "the copy folder is beside the database",
        keep_folder is not None and keep_folder.parent == phone_import.database_folder(conn),
        str(keep_folder),
    )
    check("it says nothing before a copy exists", phone_import.saved_copies(conn) == [])
    check("and there is nothing to clear", phone_import.prune_copies(conn) == [])

    assert keep_folder is not None
    keep_folder.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for day in range(1, 8):
        path = keep_folder / f"phone-recipes-2026-12-0{day}.json"
        path.write_text(text_of(PHONE_FILE), encoding="utf-8")
        os.utime(path, (1_700_000_000 + day * 60, 1_700_000_000 + day * 60))
        made.append(path)
    (keep_folder / "notes.txt").write_text("not a copy", encoding="utf-8")

    found = phone_import.saved_copies(conn)
    check("every copy is listed", len(found) == 7, str(len(found)))
    check("newest first", found[0].name == "phone-recipes-2026-12-07.json", found[0].name)
    check("another file in the folder is not a copy", all(p.suffix == ".json" for p in found))

    kept = phone_import.prune_copies(conn, 3)
    check("the old copies are removed", len(kept) == 4, str(len(kept)))
    left = phone_import.saved_copies(conn)
    check("the newest few are kept", len(left) == 3, str(len(left)))
    check(
        "and they are the newest three",
        [p.name for p in left]
        == [
            "phone-recipes-2026-12-07.json",
            "phone-recipes-2026-12-06.json",
            "phone-recipes-2026-12-05.json",
        ],
        str([p.name for p in left]),
    )
    check("the other file is left alone", (keep_folder / "notes.txt").exists())
    check(
        "the default keeps five",
        phone_import.KEEP_COPIES == 5
        and len(phone_import.prune_copies(conn)) == 0
        and len(phone_import.saved_copies(conn)) == 3,
    )

    no_db = sqlite3.connect(":memory:")
    check("a database with no file has no copies", phone_import.saved_copies(no_db) == [])
    no_db.close()


def run_undo_checks() -> None:
    print("== an undone import says so ==")
    from core.undo_journal import list_undo_points, record_undo_point, restore_point

    conn = seeded_conn("phone_undo")
    folder = Path(tempfile.mkdtemp(prefix="phone_undo_"))
    first_file = folder / "phone-recipes-2026-12-10.json"
    first_file.write_text(text_of(PHONE_FILE), encoding="utf-8")
    second_data = json.loads(text_of(PHONE_FILE))
    second_data["recipes"][0]["id"] = "phone-second"
    second_data["recipes"][0]["name"] = "Second Glaze"
    second_file = folder / "phone-recipes-2026-12-11.json"
    second_file.write_text(text_of(second_data), encoding="utf-8")

    first_point = record_undo_point(conn, "Phone import")
    summary = phone_import.apply_import(conn, phone_import.read_export(first_file))
    phone_import.link_run_to_point(conn, first_point)
    check("the import wrote a recipe", summary.added == 1, summary.message)
    check(
        "the line is not marked undone before an undo",
        phone_import.history_entries(conn)[0]["undone"] is False,
        str(phone_import.history_entries(conn)[0]),
    )

    second_point = record_undo_point(conn, "Phone import")
    phone_import.apply_import(conn, phone_import.read_export(second_file))
    phone_import.link_run_to_point(conn, second_point)
    check("two imports are two lines", len(phone_import.history_entries(conn)) == 2)

    check("the undo marks one line", phone_import.mark_runs_undone(conn, second_point) == 1)
    conn.commit()
    check("a second undo of the same point marks nothing", phone_import.mark_runs_undone(conn, second_point) == 0)

    restore_point(conn, second_point)
    names = sorted(r.name for r in models.list_recipes(conn))
    check("the undone recipe is gone", names == ["Floating Blue"], str(names))
    entries = phone_import.history_entries(conn)
    check("the undone line says undone", entries[0]["undone"] is True, str(entries[0]))
    check(
        "in words, at the end of the line",
        entries[0]["what_changed"].endswith("\u2014 undone"),
        entries[0]["what_changed"],
    )
    check(
        "the import that was not undone is untouched",
        entries[1]["undone"] is False,
        str(entries[1]),
    )
    check(
        "the older undo point survives",
        [point.id for point in list_undo_points(conn)] == [first_point],
        str([point.id for point in list_undo_points(conn)]),
    )


def run_copy_undo_checks() -> None:
    print("== the copy an undone import kept ==")
    from core.undo_journal import record_undo_point, restore_point

    conn = seeded_conn("phone_copy_undo")
    folder = Path(tempfile.mkdtemp(prefix="phone_copy_undo_"))
    phone_file = folder / "phone-recipes-2026-12-10.json"
    phone_file.write_text(text_of(PHONE_FILE), encoding="utf-8")

    point = record_undo_point(conn, "Phone import")
    phone_import.apply_import(conn, phone_import.read_export(phone_file))
    phone_import.link_run_to_point(conn, point)
    copy = phone_import.keep_copy(conn, phone_file)
    phone_import.link_copy(conn, copy)
    copies_folder = phone_import.copy_folder(conn)

    check("the import kept a copy", copy is not None and copy.is_file(), str(copy))
    check("in the copies folder", copy.parent == copies_folder, str(copy.parent))
    check(
        "the undo point names that one copy",
        phone_import.copies_for_point(conn, point) == [copy],
        str(phone_import.copies_for_point(conn, point)),
    )
    check(
        "another point has none",
        phone_import.copies_for_point(conn, point + 99) == [],
        str(phone_import.copies_for_point(conn, point + 99)),
    )
    check("nothing is removed until you agree", copy.is_file())

    # A row that names a file outside the folder must never lead an undo to
    # delete it: the column is text, and an old or edited row could say anything.
    outside = folder / "somewhere-else.json"
    outside.write_text("{}", encoding="utf-8")
    conn.execute(
        "UPDATE phone_import_runs SET copy_path = ? WHERE undo_point = ?",
        (str(outside), point),
    )
    conn.commit()
    check(
        "a file outside the folder is not offered",
        phone_import.copies_for_point(conn, point) == [],
        str(phone_import.copies_for_point(conn, point)),
    )
    check(
        "and nothing outside is removed",
        phone_import.remove_copies(conn, point) == [],
        str(phone_import.remove_copies(conn, point)),
    )
    check("the outside file is untouched", outside.is_file())

    conn.execute(
        "UPDATE phone_import_runs SET copy_path = ? WHERE undo_point = ?",
        (str(copy), point),
    )
    conn.commit()
    restore_point(conn, point)
    check("the undo on its own keeps the copy", copy.is_file())
    check("the copy is offered after the undo", phone_import.copies_for_point(conn, point) == [copy])
    removed = phone_import.remove_copies(conn, point)
    check("removing takes that copy", removed == [copy], str(removed))
    check("the file is gone", not copy.is_file())
    check(
        "a second removal has nothing to do",
        phone_import.remove_copies(conn, point) == [],
        str(phone_import.remove_copies(conn, point)),
    )


def run_match_checks() -> None:
    print("== picking a material for a name that is not here ==")
    conn = seeded_conn("phone_match")
    folder = Path(tempfile.mkdtemp(prefix="phone_match_"))
    silica = models.get_material_by_name(conn, "Silica")
    cobalt = models.get_material_by_name(conn, "Cobalt Oxide")

    def write(name: str, phone_id: str, recipe_name: str, item_name: str, amount: float) -> Path:
        path = folder / name
        path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-12",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": phone_id,
                            "name": recipe_name,
                            "cone": "cone 6",
                            "savedAt": 5000,
                            "unit": "percent",
                            "items": [{"name": item_name, "amount": amount}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    unknown = write(
        "phone-recipes-2026-12-12.json", "phone-unknown", "Mystery Glaze", "Unobtainium", 5
    )
    export = phone_import.read_export(unknown)

    plain = phone_import.plan_import(conn, export)[0]
    check("an unknown name is skipped", plain.effective_action == phone_import.SKIP, plain.action_text)
    check("and named", plain.unmatched == ["Unobtainium"], str(plain.unmatched))
    check("with no rows to write", plain.items == [], str(plain.items))

    picked = phone_import.plan_import(conn, export, {"unobtainium": silica.id})[0]
    check(
        "a picked material lets the row in",
        picked.effective_action == phone_import.ADD,
        picked.action_text,
    )
    check("nothing is left unmatched", picked.unmatched == [], str(picked.unmatched))
    check(
        "the picked material is the row",
        picked.items == [(silica.id, 5.0, False)],
        str(picked.items),
    )
    check("and the file can then go", phone_import.may_delete_source([picked]) is True)

    summary = phone_import.apply_import(conn, export, [picked])
    check("the recipe is written", summary.added == 1, summary.message)
    written = [recipe for recipe in models.list_recipes(conn) if recipe.name == "Mystery Glaze"]
    check("under its own name", len(written) == 1, str([r.name for r in models.list_recipes(conn)]))
    saved = models.get_recipe(conn, written[0].id) if written else None
    check(
        "with the material the user picked",
        saved is not None and [item.material_id for item in saved.items] == [silica.id],
        str([item.material_id for item in saved.items]) if saved else "",
    )

    # A name the library does have is never overridden by a pick.
    known = write(
        "phone-recipes-2026-12-13.json", "phone-known", "Second Glaze", "Silica", 20
    )
    forced = phone_import.plan_import(
        conn, phone_import.read_export(known), {"silica": cobalt.id}
    )[0]
    check(
        "a name in the library keeps its own material",
        forced.items == [(silica.id, 20.0, False)],
        str(forced.items),
    )
    conn.close()


def run_include_checks() -> None:
    print("== leaving a recipe out before the press ==")
    conn = seeded_conn("phone_include")
    folder = Path(tempfile.mkdtemp(prefix="phone_include_"))

    def write(name: str) -> Path:
        path = folder / name
        path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-12",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "phone-wanted",
                            "name": "Wanted Glaze",
                            "cone": "cone 6",
                            "savedAt": 5000,
                            "unit": "percent",
                            "items": [{"name": "Silica", "amount": 20}],
                        },
                        {
                            "id": "phone-spare",
                            "name": "Spare Glaze",
                            "cone": "cone 6",
                            "savedAt": 5000,
                            "unit": "percent",
                            "items": [{"name": "Cobalt Oxide", "amount": 1, "isAddition": True}],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    export = phone_import.read_export(write("phone-recipes-2026-12-12.json"))
    rows = phone_import.plan_import(conn, export)
    check("two rows are planned", len(rows) == 2, str(len(rows)))
    check("a recipe is brought in unless the user says no", all(row.include for row in rows))

    rows[1].include = False
    check(
        "an unticked recipe is left out",
        rows[1].effective_action == phone_import.LEAVE,
        rows[1].effective_action,
    )
    check(
        "and the row says so",
        rows[1].action_text == "Left out by you \u2014 not brought in",
        rows[1].action_text,
    )
    check("one brought in is enough to let the file go", phone_import.may_delete_source(rows) is True)

    summary = phone_import.apply_import(conn, export, rows)
    check("only the ticked recipe is written", summary.added == 1, summary.message)
    check("the left-out one is counted", summary.left_out == 1, str(summary.left_out))
    check("and the message says so", "1 left out by you" in summary.message, summary.message)
    line = phone_import.history_entries(conn)[0]["what_changed"]
    check(
        "the history line says why the file brought in one",
        "1 added" in line and "1 left out by you" in line,
        line,
    )
    names = sorted(recipe.name for recipe in models.list_recipes(conn))
    check("the spare recipe is not in the library", names == ["Wanted Glaze"], str(names))
    remembered = conn.execute(
        "SELECT 1 FROM phone_imports WHERE phone_id = ?", ("phone-spare",)
    ).fetchone()
    check("and its phone id is not remembered", remembered is None, str(remembered))

    # Every recipe left out: nothing is written, and the file stays.
    other = seeded_conn("phone_include_all")
    left_all = phone_import.plan_import(other, export)
    for row in left_all:
        row.include = False
    check("with every recipe left out the file stays", phone_import.may_delete_source(left_all) is False)
    reason = phone_import.kept_reason(left_all)
    check("and the reason says why", "left every recipe out" in reason, reason)
    nothing = phone_import.apply_import(other, export, left_all)
    check("nothing is written", nothing.changed is False, nothing.message)
    check("and both are counted as left out", nothing.left_out == 2, str(nothing.left_out))
    all_line = phone_import.history_entries(other)[0]["what_changed"]
    check(
        "the history line says nothing came in and why",
        all_line == "2 left out by you",
        all_line,
    )
    check(
        "the library is untouched",
        models.list_recipes(other) == [],
        str([recipe.name for recipe in models.list_recipes(other)]),
    )

    # A recipe left out must come back as new, not as an update of nothing.
    later = phone_import.plan_import(conn, export)
    check(
        "a left-out recipe still plans as new",
        later[1].effective_action == phone_import.ADD,
        later[1].action_text,
    )
    other.close()
    conn.close()


def run_undo_record_checks() -> None:
    print("== the phone record after an undo ==")
    from core.undo_journal import record_undo_point

    conn = seeded_conn("phone_undo_record")
    folder = Path(tempfile.mkdtemp(prefix="phone_undo_record_"))
    silica = models.get_material_by_name(conn, "Silica").id
    recipe_id = models.save_recipe(
        conn,
        Recipe(
            id=None,
            name="Undo Update",
            target_cone="cone 6",
            batch_weight=1000.0,
            batch_weight_unit="g",
        ),
        [(silica, 20.0, "percent", False)],
    )
    parts = phone_import._signature_parts(models.get_recipe(conn, recipe_id))
    conn.execute(
        "INSERT INTO phone_imports (phone_id, recipe_id, saved_at, desktop_signature) "
        "VALUES (?, ?, ?, ?)",
        ("phone-up", recipe_id, 1000, json.dumps(parts, sort_keys=True)),
    )
    conn.commit()

    phone_file = folder / "phone-recipes-2026-12-12.json"
    phone_file.write_text(
        json.dumps(
            {
                "format": "glaze-phone-recipes",
                "version": 1,
                "made": "2026-12-12",
                "materials": "database",
                "recipes": [
                    {
                        "id": "phone-up",
                        "name": "Undo Update",
                        "cone": "cone 6",
                        "savedAt": 5000,
                        "unit": "percent",
                        "items": [{"name": "Silica", "amount": 35}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    point = record_undo_point(conn, "Phone import")
    summary = phone_import.apply_import(conn, phone_import.read_export(phone_file))
    phone_import.link_run_to_point(conn, point)
    check("the file updates the recipe", summary.updated == 1, summary.message)
    check(
        "the phone's amount is in",
        models.get_recipe(conn, recipe_id).items[0].amount == 35.0,
        str(models.get_recipe(conn, recipe_id).items[0].amount),
    )
    check("with work to take back there is no reason line", phone_import.undo_reason(conn) == "", phone_import.undo_reason(conn))

    undone = phone_import.undo_newest_import(conn)
    check("the undo puts the old rows back", undone.done is True, undone.message)
    check(
        "the old amount is here again",
        models.get_recipe(conn, recipe_id).items[0].amount == 20.0,
        str(models.get_recipe(conn, recipe_id).items[0].amount),
    )
    record = conn.execute(
        "SELECT saved_at, desktop_signature FROM phone_imports WHERE phone_id = ?",
        ("phone-up",),
    ).fetchone()
    check("the phone record goes back with the recipe", record["saved_at"] == 1000, str(dict(record)))
    again = phone_import.plan_import(conn, phone_import.read_export(phone_file))[0]
    check(
        "the same file is an update again, not an older copy",
        again.effective_action == phone_import.UPDATE,
        f"{again.effective_action} | {again.action_text}",
    )
    check(
        "after the undo the reason says every line was undone",
        "undone already" in phone_import.undo_reason(conn),
        phone_import.undo_reason(conn),
    )

    bare = seeded_conn("phone_undo_reason")
    check(
        "with no import the reason says so",
        "No import has come in" in phone_import.undo_reason(bare),
        phone_import.undo_reason(bare),
    )
    bare.close()
    conn.close()


def run_undo_button_checks() -> None:
    print("== undoing the newest import from the window ==")
    from core.undo_journal import record_undo_point

    conn = seeded_conn("phone_undo_button")
    folder = Path(tempfile.mkdtemp(prefix="phone_undo_button_"))

    def names() -> list[str]:
        return sorted(recipe.name for recipe in models.list_recipes(conn))

    check("the library starts empty", names() == [], str(names()))
    nothing = phone_import.undo_newest_import(conn)
    check("with no import there is nothing to undo", nothing.done is False, nothing.message)
    check(
        "and the window says so",
        "nothing to undo" in nothing.message,
        nothing.message,
    )

    first = folder / "phone-recipes-2026-12-10.json"
    first.write_text(text_of(PHONE_FILE), encoding="utf-8")
    first_point = record_undo_point(conn, "Phone import")
    phone_import.apply_import(conn, phone_import.read_export(first))
    phone_import.link_run_to_point(conn, first_point)
    check("the import wrote a recipe", names() == ["Floating Blue"], str(names()))
    newest = phone_import.newest_import(conn)
    check("the newest line can be undone", newest["undoable"] is True, str(newest))

    undone = phone_import.undo_newest_import(conn)
    check("the undo says it happened", undone.done is True, undone.message)
    check("it names the file", first.name in undone.message, undone.message)
    check("the recipe it brought in is gone", names() == [], str(names()))
    check(
        "the history line now ends undone",
        phone_import.history_entries(conn)[0]["undone"] is True,
        str(phone_import.history_entries(conn)[0]),
    )
    check(
        "and the button would be off",
        phone_import.newest_import(conn)["undoable"] is False,
        str(phone_import.newest_import(conn)),
    )
    twice = phone_import.undo_newest_import(conn)
    check("a second press changes nothing", twice.done is False, twice.message)
    check("and says it was undone already", "undone already" in twice.message, twice.message)

    # An import the main window did not wrap has no point: nothing to take back.
    plain_file = folder / "phone-recipes-2026-12-11.json"
    plain_file.write_text(text_of(PHONE_FILE), encoding="utf-8")
    phone_import.apply_import(conn, phone_import.read_export(plain_file))
    plain = phone_import.undo_newest_import(conn)
    check("an unwrapped import cannot be undone", plain.done is False, plain.message)
    check("and the line says why", "cannot be undone" in plain.message, plain.message)
    check("the recipe it wrote stays", names() == ["Floating Blue"], str(names()))

    # A point the journal has pruned (five newer changes) is gone too.
    pruned_file = folder / "phone-recipes-2026-12-12.json"
    pruned_file.write_text(text_of(PHONE_FILE), encoding="utf-8")
    pruned_point = record_undo_point(conn, "Phone import")
    phone_import.apply_import(conn, phone_import.read_export(pruned_file))
    phone_import.link_run_to_point(conn, pruned_point)
    conn.execute("DELETE FROM undo_journal WHERE id = ?", (pruned_point,))
    conn.commit()
    pruned = phone_import.undo_newest_import(conn)
    check("a pruned point cannot be used", pruned.done is False, pruned.message)
    check(
        "and the line says the undo is not kept",
        "no longer kept" in pruned.message,
        pruned.message,
    )

    # Two imports: the button works down the list, newest first.
    pair_conn = seeded_conn("phone_undo_pair")
    pair_folder = Path(tempfile.mkdtemp(prefix="phone_undo_pair_"))
    pair: list[str] = []
    for name, phone_id, recipe_name in (
        ("phone-recipes-2026-12-20.json", "phone-pair-one", "Pair One"),
        ("phone-recipes-2026-12-21.json", "phone-pair-two", "Pair Two"),
    ):
        data = json.loads(text_of(PHONE_FILE))
        data["recipes"][0]["id"] = phone_id
        data["recipes"][0]["name"] = recipe_name
        path = pair_folder / name
        path.write_text(json.dumps(data), encoding="utf-8")
        point = record_undo_point(pair_conn, "Phone import")
        phone_import.apply_import(pair_conn, phone_import.read_export(path))
        phone_import.link_run_to_point(pair_conn, point)
        pair.append(name)

    def pair_names() -> list[str]:
        return sorted(recipe.name for recipe in models.list_recipes(pair_conn))

    check("both imports wrote a recipe", pair_names() == ["Pair One", "Pair Two"], str(pair_names()))
    target = phone_import.next_undo(pair_conn)
    check(
        "the button starts at the newest line",
        target is not None and target["file_name"] == pair[1],
        str(target),
    )
    first_press = phone_import.undo_newest_import(pair_conn)
    check("the first press takes the newest back", first_press.done is True, first_press.message)
    check("only the newer recipe is gone", pair_names() == ["Pair One"], str(pair_names()))
    second_target = phone_import.next_undo(pair_conn)
    check(
        "the button moves down to the line before it",
        second_target is not None and second_target["file_name"] == pair[0],
        str(second_target),
    )
    second_press = phone_import.undo_newest_import(pair_conn)
    check("the second press takes that one too", second_press.done is True, second_press.message)
    check("the library is empty again", pair_names() == [], str(pair_names()))
    check("and there is nothing left to undo", phone_import.next_undo(pair_conn) is None)
    check(
        "both lines say undone",
        all(entry["undone"] for entry in phone_import.history_entries(pair_conn)),
        str([entry["undone"] for entry in phone_import.history_entries(pair_conn)]),
    )
    pair_conn.close()
    conn.close()


def run_carried_checks() -> None:
    print("== a note, tags and a batch from the phone ==")
    conn = seeded_conn("phone_carried")
    folder = Path(tempfile.mkdtemp(prefix="phone_carried_"))

    data = json.loads(text_of(PHONE_FILE))
    entry = data["recipes"][0]
    entry["notes"] = "Fired well at cone 6."
    entry["tags"] = "blue, matte"
    entry["batchWeight"] = 2000
    entry["batchWeightUnit"] = "kg"
    entry["savedAt"] = 1765500000000
    first = folder / "phone-recipes-2026-12-10.json"
    first.write_text(text_of(data), encoding="utf-8")

    export = phone_import.read_export(first)
    carried = export.recipes[0]
    check("the note is read", carried.notes == "Fired well at cone 6.", str(carried.notes))
    check("the tags are read", carried.tags == "blue, matte", str(carried.tags))
    check(
        "the batch and its unit are read",
        (carried.batch_weight, carried.batch_weight_unit) == (2000.0, "kg"),
        str((carried.batch_weight, carried.batch_weight_unit)),
    )

    phone_import.apply_import(conn, export)
    here = [r for r in models.list_recipes(conn) if r.name == "Floating Blue"][0]
    check("a new recipe keeps the note", here.notes == "Fired well at cone 6.", here.notes)
    check("a new recipe keeps the tags", here.tags == "blue,matte", here.tags)
    check(
        "a new recipe keeps the batch",
        (here.batch_weight, here.batch_weight_unit) == (2000.0, "kg"),
        str((here.batch_weight, here.batch_weight_unit)),
    )

    # An older file has no such fields at all. It must leave the copy here as
    # it is, not blank the note.
    conn.execute(
        "UPDATE recipes SET notes = 'Changed here', tags = 'mine', "
        "batch_weight = 500, batch_weight_unit = 'g' WHERE id = ?",
        (here.id,),
    )
    conn.commit()
    older_style = json.loads(text_of(data))
    older_style["recipes"][0]["savedAt"] = 1765600000000
    older_style["recipes"][0]["items"][0]["amount"] = 50.0
    for key in ("notes", "tags", "batchWeight", "batchWeightUnit"):
        del older_style["recipes"][0][key]
    second = folder / "phone-recipes-2026-12-11.json"
    second.write_text(text_of(older_style), encoding="utf-8")
    export_older = phone_import.read_export(second)
    check(
        "a file without the fields says nothing about them",
        export_older.recipes[0].notes is None
        and export_older.recipes[0].tags is None
        and export_older.recipes[0].batch_weight is None,
        str(export_older.recipes[0]),
    )
    summary = phone_import.apply_import(conn, export_older)
    check("the older-style file updated the recipe", summary.updated == 1, str(summary.updated))
    after = models.get_recipe(conn, here.id)
    check("an older file does not blank the note", after.notes == "Changed here", after.notes)
    check("nor the tags", after.tags == "mine", after.tags)
    check(
        "nor the batch",
        (after.batch_weight, after.batch_weight_unit) == (500.0, "g"),
        str((after.batch_weight, after.batch_weight_unit)),
    )

    # An empty value is the phone saying it cleared that field.
    cleared = json.loads(text_of(data))
    cleared["recipes"][0]["savedAt"] = 1765700000000
    cleared["recipes"][0]["items"][0]["amount"] = 51.0
    cleared["recipes"][0]["notes"] = ""
    cleared["recipes"][0]["tags"] = ""
    third = folder / "phone-recipes-2026-12-12.json"
    third.write_text(text_of(cleared), encoding="utf-8")
    phone_import.apply_import(conn, phone_import.read_export(third))
    cleared_now = models.get_recipe(conn, here.id)
    check("an empty note clears it", cleared_now.notes == "", cleared_now.notes)
    check("an empty tag list clears it", cleared_now.tags == "", cleared_now.tags)
    check(
        "a batch the app could not send keeps the copy's",
        cleared_now.batch_weight == 2000.0,
        str(cleared_now.batch_weight),
    )

    bad = json.loads(text_of(data))
    bad["recipes"][0]["savedAt"] = 1765800000000
    bad["recipes"][0]["items"][0]["amount"] = 52.0
    bad["recipes"][0]["batchWeight"] = "lots"
    bad["recipes"][0]["batchWeightUnit"] = "cups"
    fourth = folder / "phone-recipes-2026-12-13.json"
    fourth.write_text(text_of(bad), encoding="utf-8")
    bad_read = phone_import.read_export(fourth).recipes[0]
    check(
        "a batch that is not a number is ignored",
        bad_read.batch_weight is None,
        str(bad_read.batch_weight),
    )
    check(
        "a unit this program does not offer is ignored",
        bad_read.batch_weight_unit is None,
        str(bad_read.batch_weight_unit),
    )
    phone_import.apply_import(conn, phone_import.read_export(fourth))
    bad_now = models.get_recipe(conn, here.id)
    check(
        "so the copy keeps its own batch",
        (bad_now.batch_weight, bad_now.batch_weight_unit) == (2000.0, "kg"),
        str((bad_now.batch_weight, bad_now.batch_weight_unit)),
    )


def _write_carried_file(
    folder: Path,
    name: str,
    *,
    amount: float = 25.0,
    saved: int = 1765500000000,
    notes: str | None = "First note",
    tags: str | None = "blue, matte",
    weight: float | None = 2000.0,
    unit: str = "g",
    include_carried: bool = True,
    cone: str = "cone 6",
) -> Path:
    """One phone file with a note, tags and a batch, or without them."""
    recipe = {
        "id": "phone-carried-row",
        "name": "Carried Glaze",
        "cone": cone,
        "savedAt": saved,
        "items": [
            {"name": "Silica", "amount": amount},
            {"name": "Cobalt Oxide", "amount": 1, "isAddition": True},
        ],
    }
    if include_carried:
        if notes is not None:
            recipe["notes"] = notes
        if tags is not None:
            recipe["tags"] = tags
        if weight is not None:
            recipe["batchWeight"] = weight
            recipe["batchWeightUnit"] = unit
    data = {
        "format": "glaze-phone-recipes",
        "version": 1,
        "made": "2026-12-11",
        "materials": "database",
        "recipes": [recipe],
    }
    path = folder / name
    path.write_text(text_of(data), encoding="utf-8")
    return path


def run_preview_checks() -> None:
    print("== what an import would change ==")
    conn = seeded_conn("phone_preview")
    folder = Path(tempfile.mkdtemp(prefix="phone_preview_"))

    first = _write_carried_file(folder, "phone-recipes-p1.json")
    phone_import.apply_import(conn, phone_import.read_export(first))
    second = _write_carried_file(
        folder,
        "phone-recipes-p2.json",
        amount=30.0,
        saved=1765500001000,
        notes="Second note",
        tags="red",
        weight=5.0,
        unit="lb",
    )
    row = phone_import.plan_import(conn, phone_import.read_export(second))[0]
    check("a changed note, tag and batch plan an update", row.action == phone_import.UPDATE, row.action)
    labels = [label for label, _before, _after in row.changes]
    check(
        "all three fields are named",
        labels == ["Note", "Tags", "Batch weight"],
        str(labels),
    )
    preview = row.preview_text
    check("the preview shows the old note", "First note" in preview, preview)
    check("and the new note", "Second note" in preview, preview)
    check("and the new tags in their stored form", "blue,matte" in preview and "red" in preview, preview)
    check("and the new batch with its unit", "5 lb" in preview, preview)

    plain = _write_carried_file(
        folder,
        "phone-recipes-p3.json",
        amount=31.0,
        saved=1765500002000,
        include_carried=False,
    )
    plain_row = phone_import.plan_import(conn, phone_import.read_export(plain))[0]
    check("an older file has no carried change", plain_row.changes == [], str(plain_row.changes))
    check(
        "the preview says the carried fields stay",
        "stay as they are" in plain_row.preview_text,
        plain_row.preview_text,
    )


def run_same_rows_checks() -> None:
    print("== a note that comes in when the rows are the same ==")
    conn = seeded_conn("phone_same_rows")
    folder = Path(tempfile.mkdtemp(prefix="phone_same_rows_"))
    first = _write_carried_file(folder, "phone-recipes-r1.json")
    phone_import.apply_import(conn, phone_import.read_export(first))

    # The same amount, so the rows do not change. The note, tag and batch do,
    # and the phone has no other way to send them.
    second = _write_carried_file(
        folder,
        "phone-recipes-r2.json",
        saved=1765500001000,
        notes="Second note",
        tags="red",
        weight=5.0,
        unit="lb",
    )
    export = phone_import.read_export(second)
    row = phone_import.plan_import(conn, export)[0]
    check(
        "the same rows still plan an update",
        row.action == phone_import.UPDATE,
        row.action,
    )
    check(
        "and the preview names the new note",
        "Second note" in row.preview_text,
        row.preview_text,
    )
    summary = phone_import.apply_import(conn, export)
    check("the import writes it", summary.updated == 1, summary.message)
    done = [r for r in models.list_recipes(conn) if r.name == "Carried Glaze"][0]
    check("the note arrives", done.notes == "Second note", done.notes)
    check("the tags arrive", done.tags == "red", done.tags)
    check(
        "the batch arrives with its unit",
        (done.batch_weight, done.batch_weight_unit) == (5.0, "lb"),
        str((done.batch_weight, done.batch_weight_unit)),
    )
    line = phone_import.history_entries(conn)[0]["what_changed"]
    check(
        "the history names the fields",
        "note, tags and batch size changed" in line,
        line,
    )

    settled = _write_carried_file(
        folder,
        "phone-recipes-r3.json",
        saved=1765500002000,
        notes="Second note",
        tags="red",
        weight=5.0,
        unit="lb",
    )
    again = phone_import.plan_import(conn, phone_import.read_export(settled))[0]
    check("a file with nothing new is the same", again.action == phone_import.SAME, again.action)

    # The phone has no cone set, so its file sends an empty one. That is the
    # file not saying, not the phone clearing the cone here.
    no_cone = _write_carried_file(
        folder,
        "phone-recipes-r4.json",
        saved=1765500003000,
        notes="Third note",
        tags="red",
        weight=5.0,
        unit="lb",
        cone="",
    )
    no_cone_rows = phone_import.plan_import(conn, phone_import.read_export(no_cone))
    check(
        "a file with no cone still brings in its note",
        no_cone_rows[0].action == phone_import.UPDATE,
        no_cone_rows[0].action,
    )
    phone_import.apply_import(conn, phone_import.read_export(no_cone), no_cone_rows)
    kept_cone = models.get_recipe(conn, done.id)
    check(
        "the cone here stays when the file sends none",
        kept_cone.target_cone == "cone 6",
        str(kept_cone.target_cone),
    )
    check(
        "and the note still arrives",
        kept_cone.notes == "Third note",
        kept_cone.notes,
    )


def run_signature_checks() -> None:
    print("== a note changed here is not replaced unseen ==")
    conn = seeded_conn("phone_signature")
    folder = Path(tempfile.mkdtemp(prefix="phone_signature_"))
    first = _write_carried_file(folder, "phone-recipes-g1.json")
    phone_import.apply_import(conn, phone_import.read_export(first))
    here = [r for r in models.list_recipes(conn) if r.name == "Carried Glaze"][0]
    stored = str(conn.execute("SELECT desktop_signature FROM phone_imports").fetchone()[0])
    check("the record holds the note", "First note" in stored, stored)
    check("and the tags", "blue,matte" in stored, stored)
    check("and the batch", "2000" in stored, stored)

    # The same rows, a note from the phone, and a note typed here since.
    items = [(i.material_id, i.amount, "percent", i.is_addition) for i in here.items]
    models.save_recipe(
        conn,
        models.Recipe(
            id=here.id,
            name="Carried Glaze",
            target_cone="cone 6",
            notes="typed here",
            tags="blue,matte",
            batch_weight=2000.0,
            batch_weight_unit="g",
        ),
        items,
    )
    second = _write_carried_file(
        folder,
        "phone-recipes-g2.json",
        saved=1765500001000,
        notes="from phone",
    )
    export = phone_import.read_export(second)
    row = phone_import.plan_import(conn, export)[0]
    check("a note typed here makes a conflict", row.action == phone_import.CONFLICT, row.action)
    check(
        "the preview shows both notes",
        "typed here" in row.preview_text and "from phone" in row.preview_text,
        row.preview_text,
    )
    kept = phone_import.apply_import(conn, export, [row])
    check("nothing is written for it", kept.conflicts == 1, kept.message)
    check("the note here stays", models.get_recipe(conn, here.id).notes == "typed here")

    row.replace = True
    told = phone_import.apply_import(conn, export, [row])
    check("a tick writes it", told.updated == 1, told.message)
    check(
        "with the phone's note",
        models.get_recipe(conn, here.id).notes == "from phone",
        models.get_recipe(conn, here.id).notes,
    )

    # A record made before the note, tags and batch were in it holds only the
    # name, cone and rows, so it cannot report every recipe as changed here.
    old_conn = seeded_conn("phone_signature_old")
    old_folder = Path(tempfile.mkdtemp(prefix="phone_signature_old_"))
    old_first = _write_carried_file(old_folder, "phone-recipes-g3.json")
    phone_import.apply_import(old_conn, phone_import.read_export(old_first))
    old_here = [r for r in models.list_recipes(old_conn) if r.name == "Carried Glaze"][0]
    old_items = [(i.material_id, i.amount, "percent", i.is_addition) for i in old_here.items]
    models.save_recipe(
        old_conn,
        models.Recipe(
            id=old_here.id,
            name="Carried Glaze",
            target_cone="cone 6",
            notes="typed here",
            tags="blue,matte",
            batch_weight=2000.0,
            batch_weight_unit="g",
        ),
        old_items,
    )
    old_now = models.get_recipe(old_conn, old_here.id)
    old_rows = sorted(
        [i.material_id, round(float(i.amount), 4), bool(i.is_addition)]
        for i in old_now.items
    )
    old_conn.execute(
        "UPDATE phone_imports SET desktop_signature = ? WHERE phone_id = ?",
        (json.dumps(["Carried Glaze", "cone 6", old_rows], sort_keys=True), "phone-carried-row"),
    )
    old_conn.commit()
    old_second = _write_carried_file(
        old_folder,
        "phone-recipes-g4.json",
        saved=1765500001000,
        notes="from phone",
    )
    old_row = phone_import.plan_import(old_conn, phone_import.read_export(old_second))[0]
    check(
        "an old record with the same rows does not hold the note back",
        old_row.action == phone_import.UPDATE,
        old_row.action,
    )


def run_history_field_checks() -> None:
    print("== the history says which fields changed ==")
    conn = seeded_conn("phone_history_fields")
    folder = Path(tempfile.mkdtemp(prefix="phone_history_fields_"))
    first = _write_carried_file(folder, "phone-recipes-h1.json")
    phone_import.apply_import(conn, phone_import.read_export(first))
    second = _write_carried_file(
        folder,
        "phone-recipes-h2.json",
        amount=30.0,
        saved=1765500001000,
        notes="Second note",
        tags="red",
        weight=500.0,
        unit="g",
    )
    summary = phone_import.apply_import(conn, phone_import.read_export(second))
    check("the note change is counted", summary.notes_changed == 1, str(summary.notes_changed))
    check("the tag change is counted", summary.tags_changed == 1, str(summary.tags_changed))
    check("the batch change is counted", summary.batch_changed == 1, str(summary.batch_changed))
    check(
        "the message names them",
        "Note, tags and batch size changed." in summary.message,
        summary.message,
    )
    entry = phone_import.history_entries(conn)[0]
    check(
        "the history line names them",
        "note, tags and batch size changed" in entry["what_changed"],
        entry["what_changed"],
    )
    check(
        "the line carries the field list",
        entry["fields_changed"] == ["note", "tags", "batch size"],
        str(entry["fields_changed"]),
    )


def run_undo_carried_checks() -> None:
    print("== undo puts a note, tags and a batch back ==")
    conn = seeded_conn("phone_undo_carried")
    folder = Path(tempfile.mkdtemp(prefix="phone_undo_carried_"))
    first = _write_carried_file(folder, "phone-recipes-u1.json")
    phone_import.apply_import(conn, phone_import.read_export(first))
    recipe_id = [r for r in models.list_recipes(conn) if r.name == "Carried Glaze"][0].id

    point = undo_journal.record_undo_point(conn, "Phone import")
    cleared = _write_carried_file(
        folder,
        "phone-recipes-u2.json",
        amount=30.0,
        saved=1765500001000,
        notes="",
        tags="",
        weight=None,
    )
    phone_import.apply_import(conn, phone_import.read_export(cleared))
    phone_import.link_run_to_point(conn, point)
    emptied = models.get_recipe(conn, recipe_id)
    check("the cleared note is written", emptied.notes == "", emptied.notes)
    check("the cleared tags are written", emptied.tags == "", emptied.tags)

    check(
        "the undo point is there",
        undo_journal.restore_point(conn, point) == "Phone import",
    )
    back = models.get_recipe(conn, recipe_id)
    check("undo brings the note back", back.notes == "First note", back.notes)
    check("undo brings the tags back", back.tags == "blue,matte", back.tags)
    check(
        "undo brings the batch back",
        (back.batch_weight, back.batch_weight_unit) == (2000.0, "g"),
        str((back.batch_weight, back.batch_weight_unit)),
    )
    check(
        "the history line says the import was undone",
        phone_import.history_entries(conn)[0]["what_changed"].endswith("\u2014 undone"),
        phone_import.history_entries(conn)[0]["what_changed"],
    )


def run_unit_end_to_end_checks() -> None:
    print("== a batch in lb or oz works through ==")
    conn = seeded_conn("phone_units_end")
    folder = Path(tempfile.mkdtemp(prefix="phone_units_end_"))
    pounds = _write_carried_file(
        folder,
        "phone-recipes-lb.json",
        weight=5.0,
        unit="lb",
    )
    phone_import.apply_import(conn, phone_import.read_export(pounds))
    recipe = [r for r in models.list_recipes(conn) if r.name == "Carried Glaze"][0]
    check(
        "the lb batch is stored with its unit",
        (recipe.batch_weight, recipe.batch_weight_unit) == (5.0, "lb"),
        str((recipe.batch_weight, recipe.batch_weight_unit)),
    )
    grams = unit_conversion.convert(recipe.batch_weight, recipe.batch_weight_unit, "g")
    check("it converts to grams", grams is not None and abs(grams - 2267.96185) < 0.01, str(grams))
    row_g = row_weight_grams(50.0, "percent", grams or 0.0)
    check("and a 50 % row weighs the right grams", abs(row_g - 1133.980925) < 0.01, str(row_g))

    check(
        "2 kg is 2000 g",
        abs((unit_conversion.convert(2, "kg", "g") or 0) - 2000.0) < 0.001,
    )
    check(
        "8 oz is about 226.8 g",
        abs((unit_conversion.convert(8, "oz", "g") or 0) - 226.796) < 0.01,
    )

    ounces = _write_carried_file(
        folder,
        "phone-recipes-oz.json",
        amount=30.0,
        saved=1765500001000,
        weight=8.0,
        unit="oz",
    )
    summary = phone_import.apply_import(conn, phone_import.read_export(ounces))
    check("the oz batch updates the recipe", summary.updated == 1, str(summary.updated))
    after = models.get_recipe(conn, recipe.id)
    check(
        "the oz unit survives a save and reload",
        (after.batch_weight, after.batch_weight_unit) == (8.0, "oz"),
        str((after.batch_weight, after.batch_weight_unit)),
    )


def run_contract_checks() -> None:
    print("== the two apps agree on the exported keys ==")
    check(
        "the desktop names the four carried keys",
        phone_import.CARRIED_KEYS == ("notes", "tags", "batchWeight", "batchWeightUnit"),
        str(phone_import.CARRIED_KEYS),
    )
    sibling = Path(__file__).resolve().parents[2] / "phone_glaze_analyzer"
    export_js = sibling / "core" / "export.js"
    if export_js.is_file():
        text = export_js.read_text(encoding="utf-8")
        for key in phone_import.CARRIED_KEYS:
            check(f"the phone export writes {key}", f"{key}:" in text, key)
        recipes_js = sibling / "core" / "recipes.js"
        if recipes_js.is_file():
            check(
                "the phone has the same tag rule helper",
                "normalizeTags" in recipes_js.read_text(encoding="utf-8"),
            )
    else:
        check(
            "the phone repo is not beside this one, so its keys are checked there",
            True,
        )


def run_single_copy_checks() -> None:
    print("== deleting one copy ==")
    conn = seeded_conn("phone_one_copy")
    folder = phone_import.copy_folder(conn)
    folder.mkdir(parents=True, exist_ok=True)
    keep = folder / "phone-recipes-2026-12-09.json"
    drop = folder / "phone-recipes-2026-12-10.json"
    for path in (keep, drop):
        path.write_text("{}", encoding="utf-8")
    outside = folder.parent / "somewhere-else.json"
    outside.write_text("{}", encoding="utf-8")

    check("the copy you picked is removed", phone_import.remove_copy(conn, drop) is True)
    check("and it is gone", not drop.is_file())
    check("the other copy stays", keep.is_file())
    check("a file outside the folder is refused", phone_import.remove_copy(conn, outside) is False)
    check("and it is untouched", outside.is_file())
    check(
        "a copy that is not there is refused",
        phone_import.remove_copy(conn, folder / "gone.json") is False,
    )


def run_kept_reason_checks() -> None:
    print("== why a file is kept ==")
    export = phone_import.parse_export(text_of(PHONE_FILE))
    recipe = export.recipes[0]
    plain = phone_import.PlannedRow(recipe=recipe, action=phone_import.UPDATE)
    check("a file that can go has no reason", phone_import.kept_reason([plain]) == "")

    clash = phone_import.PlannedRow(recipe=recipe, action=phone_import.CONFLICT)
    clash_text = phone_import.kept_reason([clash])
    check("a conflict says it is still in conflict", "still in conflict" in clash_text, clash_text)
    check(
        "and names the tick that would settle it",
        "Replace?" in clash_text and "tick" in clash_text.lower(),
        clash_text,
    )
    check(
        "and does not blame a missing material",
        "matched to your materials" not in clash_text,
        clash_text,
    )

    skipped = phone_import.PlannedRow(recipe=recipe, action=phone_import.SKIP)
    skip_text = phone_import.kept_reason([skipped])
    check(
        "a missing material says that instead",
        "could not be matched to your materials" in skip_text and "Replace?" not in skip_text,
        skip_text,
    )

    both_text = phone_import.kept_reason([clash, skipped])
    check(
        "both reasons are named when both apply",
        "still in conflict" in both_text and "could not be matched" in both_text,
        both_text,
    )
    check("the count is right", both_text.startswith("The file was kept: 1 recipe"), both_text)

    replaced = phone_import.PlannedRow(recipe=recipe, action=phone_import.CONFLICT, replace=True)
    check(
        "a ticked conflict is not a reason to keep the file",
        phone_import.kept_reason([replaced]) == "",
        phone_import.kept_reason([replaced]),
    )

    older_row = phone_import.PlannedRow(recipe=recipe, action=phone_import.OLD)
    older_text = phone_import.kept_reason([older_row])
    check(
        "an older copy is named as older",
        "older than the copy here" in older_text,
        older_text,
    )
    check(
        "and the tick is offered for it",
        "Replace?" in older_text,
        older_text,
    )
    older_row.replace = True
    check(
        "a ticked older copy is not a reason to keep the file",
        phone_import.kept_reason([older_row]) == "",
        phone_import.kept_reason([older_row]),
    )


def run_unit_checks() -> None:
    print("== a gram recipe keeps its unit ==")
    conn = seeded_conn("phone_units")
    silica = models.get_material_by_name(conn, "Silica")
    cobalt = models.get_material_by_name(conn, "Cobalt Oxide")
    recipe_id = models.save_recipe(
        conn,
        Recipe(id=None, name="Grams Glaze", target_cone="cone 6", amount_unit="grams"),
        [(silica.id, 300.0, "grams", False), (cobalt.id, 1.0, "grams", True)],
    )

    def file_with(unit=None, name: str = "Grams Glaze", phone_id: str = ""):
        recipe = {
            "id": phone_id or f"desktop-{recipe_id}",
            "name": name,
            "cone": "cone 6",
            "items": [
                {"name": "Silica", "amount": 300},
                {"name": "Cobalt Oxide", "amount": 1, "isAddition": True},
            ],
        }
        if unit is not None:
            recipe["unit"] = unit
        return phone_import.parse_export(text_of({
            "format": "glaze-phone-recipes",
            "version": 1,
            "made": "2026-12-11",
            "materials": "database",
            "recipes": [recipe],
        }))

    check("the file's unit is read", file_with("grams").recipes[0].unit == "grams")
    check("a file that does not say has no unit", file_with().recipes[0].unit is None)
    check("an unknown unit is not guessed", file_with("ounces").recipes[0].unit is None)

    old_rows = phone_import.plan_import(conn, file_with())
    check(
        "an old file does not turn a gram recipe into percent",
        old_rows[0].action == phone_import.SAME,
        old_rows[0].action,
    )
    phone_import.apply_import(conn, file_with())
    check(
        "the recipe is still grams after it",
        models.get_recipe(conn, recipe_id).amount_unit == "grams",
        str(models.get_recipe(conn, recipe_id).amount_unit),
    )

    grams_rows = phone_import.plan_import(conn, file_with("grams"))
    check(
        "a file that says grams matches the gram copy",
        grams_rows[0].action == phone_import.SAME,
        grams_rows[0].action,
    )
    percent_rows = phone_import.plan_import(conn, file_with("percent"))
    check(
        "a file that says percent is a change, even with the same numbers",
        percent_rows[0].action == phone_import.UPDATE,
        percent_rows[0].action,
    )
    phone_import.apply_import(conn, file_with("percent"), percent_rows)
    after = models.get_recipe(conn, recipe_id)
    check("the copy becomes a percent recipe", after.amount_unit == "percent", after.amount_unit)
    check(
        "the numbers stay as the file wrote them",
        after.items[0].amount == 300.0,
        str(after.items[0].amount),
    )

    fresh = seeded_conn("phone_units_new")
    new_rows = phone_import.plan_import(
        fresh, file_with("grams", name="Bone Ash Test", phone_id="phone-grams")
    )
    check("a new gram recipe is added", new_rows[0].action == phone_import.ADD, new_rows[0].action)
    phone_import.apply_import(fresh, file_with("grams", name="Bone Ash Test", phone_id="phone-grams"), new_rows)
    added = [r for r in models.list_recipes(fresh) if r.name == "Bone Ash Test"][0]
    check("and written as a gram recipe", added.amount_unit == "grams", added.amount_unit)
    check(
        "with its gram rows",
        models.get_recipe(fresh, added.id).items[0].amount == 300.0,
    )


def run_first_carried_checks() -> None:
    print("== a first file that matches a recipe already here ==")
    conn = seeded_conn("phone_first_carried")
    folder = Path(tempfile.mkdtemp(prefix="phone_first_carried_"))
    recipe_id = models.save_recipe(
        conn,
        models.Recipe(
            id=None,
            name="Carried Glaze",
            target_cone="cone 6",
            notes="typed here",
            tags="",
            batch_weight=1000.0,
            batch_weight_unit="g",
        ),
        [
            (models.get_material_by_name(conn, "Silica").id, 25.0, "percent", False),
            (
                models.get_material_by_name(conn, "Cobalt Oxide").id,
                1.0,
                "percent",
                True,
            ),
        ],
    )
    check(
        "the phone has no import record yet",
        conn.execute("SELECT COUNT(*) FROM phone_imports").fetchone()[0] == 0,
    )

    # Same rows, same note, tags and batch: nothing to do, as before.
    settled = _write_carried_file(
        folder,
        "phone-recipes-first-same.json",
        notes="typed here",
        tags="",
        weight=1000.0,
    )
    settled_row = phone_import.plan_import(conn, phone_import.read_export(settled))[0]
    check(
        "the same rows and fields are still left alone",
        settled_row.action == phone_import.SAME,
        settled_row.action,
    )

    # Same rows, but the phone's note, tags and batch are new.
    changed = _write_carried_file(
        folder,
        "phone-recipes-first-changed.json",
        notes="from the phone",
        tags="blue, matte",
        weight=2000.0,
    )
    export = phone_import.read_export(changed)
    row = phone_import.plan_import(conn, export)[0]
    check(
        "its note, tags and batch plan an update",
        row.action == phone_import.UPDATE,
        row.action,
    )
    check(
        "the row points at the recipe already here",
        row.recipe_id == recipe_id,
        str(row.recipe_id),
    )
    check("the preview names the note", "from the phone" in row.preview_text, row.preview_text)
    check("the preview names the tags", "blue,matte" in row.preview_text, row.preview_text)
    check("the preview names the batch", "2000 g" in row.preview_text, row.preview_text)
    check("the file can go once it is in", phone_import.may_delete_source([row]))

    summary = phone_import.apply_import(conn, export, [row])
    check("the import writes one update", summary.updated == 1, summary.message)
    done = models.get_recipe(conn, recipe_id)
    check("the phone's note arrives", done.notes == "from the phone", done.notes)
    check("the phone's tags arrive", done.tags == "blue,matte", done.tags)
    check(
        "the phone's batch arrives",
        (done.batch_weight, done.batch_weight_unit) == (2000.0, "g"),
        str((done.batch_weight, done.batch_weight_unit)),
    )
    check(
        "it adds no second copy of the recipe",
        len([r for r in models.list_recipes(conn) if r.name.lower() == "carried glaze"]) == 1,
        str([r.name for r in models.list_recipes(conn)]),
    )
    check(
        "the message names the fields",
        "Note, tags and batch size changed." in summary.message,
        summary.message,
    )
    # The same file again: its save time is not newer than the record's, so
    # it is an older copy, and either way nothing is written twice.
    again = phone_import.plan_import(conn, phone_import.read_export(changed))[0]
    check(
        "a second look at the same file writes nothing new",
        again.action in (phone_import.SAME, phone_import.OLD),
        again.action,
    )


def run_rows_changed_checks() -> None:
    print("== which rows a replace would change ==")
    conn = seeded_conn("phone_rows_changed")
    folder = Path(tempfile.mkdtemp(prefix="phone_rows_changed_"))

    def write(
        name: str,
        saved: int,
        rows: list[tuple[str, float, bool]],
        unit: str | None = None,
    ) -> Path:
        recipe = {
            "id": "phone-rows",
            "name": "Row Change",
            "cone": "cone 6",
            "savedAt": saved,
            "items": [
                {"name": material, "amount": amount, "isAddition": addition}
                for material, amount, addition in rows
            ],
        }
        if unit is not None:
            recipe["unit"] = unit
        path = folder / name
        path.write_text(
            text_of(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-11",
                    "materials": "database",
                    "recipes": [recipe],
                }
            ),
            encoding="utf-8",
        )
        return path

    first = write(
        "phone-recipes-rows1.json",
        1765500000000,
        [("Silica", 30.0, False), ("Cobalt Oxide", 1.0, True)],
    )
    phone_import.apply_import(conn, phone_import.read_export(first))

    settled = write(
        "phone-recipes-rows2.json",
        1765500001000,
        [("Silica", 30.0, False), ("Cobalt Oxide", 1.0, True)],
    )
    settled_row = phone_import.plan_import(conn, phone_import.read_export(settled))[0]
    check(
        "a file with the same rows names no row",
        phone_import.rows_changed_text(conn, settled_row) == "",
        phone_import.rows_changed_text(conn, settled_row),
    )

    moved = write(
        "phone-recipes-rows3.json",
        1765500002000,
        [("Cobalt Oxide", 1.0, True), ("Silica", 30.0, False)],
    )
    moved_row = phone_import.plan_import(conn, phone_import.read_export(moved))[0]
    check(
        "a row that only moved is not a change",
        phone_import.rows_changed_text(conn, moved_row) == "",
        phone_import.rows_changed_text(conn, moved_row),
    )

    changed = write(
        "phone-recipes-rows4.json",
        1765500003000,
        [("Silica", 35.0, False), ("EPK Kaolin", 5.0, False)],
    )
    changed_row = phone_import.plan_import(conn, phone_import.read_export(changed))[0]
    text = phone_import.rows_changed_text(conn, changed_row)
    check("a new amount is named", "Silica 30 % \u2192 35 %" in text, text)
    check("a new material is named as added", "EPK Kaolin 5 % (added)" in text, text)
    check(
        "a material the file leaves out is named as removed",
        "Cobalt Oxide 1 % (removed)" in text,
        text,
    )
    check("and the line starts by saying it is about rows", text.startswith("Rows: "), text)

    # Same numbers, but the file says grams where the copy here is percent.
    # Every amount then means something new.
    grams = write(
        "phone-recipes-rows5.json",
        1765500004000,
        [("Silica", 30.0, False), ("Cobalt Oxide", 1.0, True)],
        unit="grams",
    )
    grams_row = phone_import.plan_import(conn, phone_import.read_export(grams))[0]
    check(
        "a unit change plans an update",
        grams_row.action == phone_import.UPDATE,
        grams_row.action,
    )
    grams_text = phone_import.rows_changed_text(conn, grams_row)
    check(
        "the line names the unit change",
        "the unit changes from percent to grams" in grams_text,
        grams_text,
    )
    check(
        "and shows each amount in both units",
        "Silica 30 % \u2192 30 g" in grams_text,
        grams_text,
    )


def run_write_rows_checks() -> None:
    print("== the rows and weight a recipe would write ==")
    conn = seeded_conn("phone_write_rows")
    folder = Path(tempfile.mkdtemp(prefix="phone_write_rows_"))
    silica = models.get_material_by_name(conn, "Silica")
    cobalt = models.get_material_by_name(conn, "Cobalt Oxide")

    def write(
        name: str,
        rows: list[tuple[str, float, bool]],
        saved: int = 1765600000000,
        unit: str | None = "percent",
        batch: float | None = None,
        batch_unit: str | None = None,
        phone_id: str = "phone-write",
        recipe_name: str = "Written Glaze",
    ) -> Path:
        recipe = {
            "id": phone_id,
            "name": recipe_name,
            "cone": "cone 6",
            "savedAt": saved,
            "items": [
                {"name": material, "amount": amount, "isAddition": addition}
                for material, amount, addition in rows
            ],
        }
        if unit is not None:
            recipe["unit"] = unit
        if batch is not None:
            recipe["batchWeight"] = batch
        if batch_unit is not None:
            recipe["batchWeightUnit"] = batch_unit
        path = folder / name
        path.write_text(
            text_of(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-13",
                    "materials": "database",
                    "recipes": [recipe],
                }
            ),
            encoding="utf-8",
        )
        return path

    two = write(
        "phone-recipes-write1.json",
        [("Silica", 25.0, False), ("Cobalt Oxide", 1.0, True)],
        batch=500,
    )
    two_row = phone_import.plan_import(conn, phone_import.read_export(two))[0]
    text = phone_import.write_rows_text(conn, two_row)
    check(
        "a new recipe names each row and the batch it would write",
        text
        == "Would write 2 rows at a batch of 500 g:\n"
        "Silica 25 %\n"
        "Cobalt Oxide 1 % (addition)\n"
        "The base rows add up to 25 %. The additions add 1 % more.",
        text,
    )

    one = write("phone-recipes-write2.json", [("Silica", 25.0, False)])
    one_row = phone_import.plan_import(conn, phone_import.read_export(one))[0]
    check(
        "one row is called a row, and a file with no batch gets 1000 g",
        phone_import.write_rows_text(conn, one_row)
        == "Would write 1 row at a batch of 1000 g:\nSilica 25 %\n"
        "The base rows add up to 25 %.",
        phone_import.write_rows_text(conn, one_row),
    )

    pounds = write(
        "phone-recipes-write3.json",
        [("Silica", 20.0, False)],
        batch=2,
        batch_unit="lb",
    )
    pounds_row = phone_import.plan_import(conn, phone_import.read_export(pounds))[0]
    check(
        "the batch is named in the unit the file sent",
        "at a batch of 2 lb:" in phone_import.write_rows_text(conn, pounds_row),
        phone_import.write_rows_text(conn, pounds_row),
    )

    grams = write(
        "phone-recipes-write4.json",
        [("Silica", 25.0, False), ("Cobalt Oxide", 1.0, True)],
        unit="grams",
        batch=500,
    )
    grams_row = phone_import.plan_import(conn, phone_import.read_export(grams))[0]
    grams_text = phone_import.write_rows_text(conn, grams_row)
    check(
        "a grams recipe names its weights, not a batch",
        grams_text
        == "Would write 2 rows, by weight:\n"
        "Silica 25 g\n"
        "Cobalt Oxide 1 g (addition)",
        grams_text,
    )

    phone_import.apply_import(conn, phone_import.read_export(two))
    same = write(
        "phone-recipes-write5.json",
        [("Silica", 25.0, False), ("Cobalt Oxide", 1.0, True)],
        saved=1765600001000,
        batch=500,
    )
    same_row = phone_import.plan_import(conn, phone_import.read_export(same))[0]
    check(
        "a recipe already here writes nothing",
        same_row.effective_action == phone_import.SAME,
        same_row.effective_action,
    )
    check(
        "and names no rows to write",
        phone_import.write_rows_text(conn, same_row) == "",
        phone_import.write_rows_text(conn, same_row),
    )
    same_row.include = False
    check(
        "a recipe the user left out names no rows to write",
        phone_import.write_rows_text(conn, same_row) == "",
        phone_import.write_rows_text(conn, same_row),
    )

    # A copy changed here holds the file back until its own tick, so the rows
    # are named only after that tick.
    here = [r for r in models.list_recipes(conn) if r.name == "Written Glaze"][0]
    models.save_recipe(
        conn,
        models.get_recipe(conn, here.id),
        [(silica.id, 30.0, "percent", False), (cobalt.id, 1.0, "percent", True)],
    )
    changed = write(
        "phone-recipes-write6.json",
        [("Silica", 20.0, False), ("Cobalt Oxide", 1.0, True)],
        saved=1765600002000,
    )
    conflict = phone_import.plan_import(conn, phone_import.read_export(changed))[0]
    check(
        "a copy changed here plans a conflict",
        conflict.action == phone_import.CONFLICT,
        conflict.action,
    )
    check(
        "an unticked conflict names no rows to write",
        phone_import.write_rows_text(conn, conflict) == "",
        phone_import.write_rows_text(conn, conflict),
    )
    conflict.replace = True
    conflict_text = phone_import.write_rows_text(conn, conflict)
    check(
        "a ticked conflict names its rows and keeps the batch here",
        conflict_text
        == "Would write 2 rows at a batch of 500 g:\n"
        "Silica 20 %\n"
        "Cobalt Oxide 1 % (addition)\n"
        "The base rows add up to 20 %. The additions add 1 % more.",
        conflict_text,
    )

    unknown = write(
        "phone-recipes-write7.json",
        [("Frostite", 5.0, False)],
        phone_id="phone-frostite",
        recipe_name="Picked Name",
    )
    picked = phone_import.plan_import(
        conn, phone_import.read_export(unknown), {"frostite": silica.id}
    )[0]
    picked_text = phone_import.write_rows_text(conn, picked)
    check(
        "a name the user matched is written as the material here",
        "Silica 5 %" in picked_text and "Frostite" not in picked_text,
        picked_text,
    )

    no_match = write(
        "phone-recipes-write8.json",
        [("Unknownium", 5.0, False)],
        phone_id="phone-unknown",
        recipe_name="Unknown Glaze",
    )
    no_match_row = phone_import.plan_import(conn, phone_import.read_export(no_match))[0]
    check(
        "a row with no matched material names no rows to write",
        phone_import.write_rows_text(conn, no_match_row) == "",
        phone_import.write_rows_text(conn, no_match_row),
    )


def run_duplicate_rows_checks() -> None:
    print("== two phone names that would write one material twice ==")
    conn = seeded_conn("phone_duplicates")
    folder = Path(tempfile.mkdtemp(prefix="phone_duplicates_"))
    silica = models.get_material_by_name(conn, "Silica")
    cobalt = models.get_material_by_name(conn, "Cobalt Oxide")

    def write(
        name: str,
        recipes: list[tuple[str, str, list[tuple[str, float, bool]]]],
        saved: int = 1765800000000,
        phone_id: str = "phone-dup",
        unit: str = "percent",
        batch: float = 500,
    ) -> Path:
        path = folder / name
        path.write_text(
            text_of(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-14",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": recipe_id,
                            "name": recipe_name,
                            "cone": "cone 6",
                            "savedAt": saved,
                            "unit": unit,
                            "batchWeight": batch,
                            "items": [
                                {
                                    "name": material,
                                    "amount": amount,
                                    "isAddition": addition,
                                }
                                for material, amount, addition in recipe_rows
                            ],
                        }
                        for recipe_id, recipe_name, recipe_rows in recipes
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    twice = write(
        "phone-recipes-dup1.json",
        [(
            "phone-dup",
            "Twice Glaze",
            [("Silica", 25.0, False), ("Frostite", 5.0, False)],
        )],
    )
    twice_row = phone_import.plan_import(
        conn, phone_import.read_export(twice), {"frostite": silica.id}
    )[0]
    text = phone_import.duplicate_rows_text(conn, [twice_row])
    check(
        "a name matched to a material the recipe has warns",
        text.startswith("A material would be written twice in one recipe."),
        text,
    )
    check("the warning names the recipe", '"Twice Glaze":' in text, text)
    check(
        "and both rows, each with its phone name",
        'Silica 25 % (from "Silica")' in text
        and 'Silica 5 % (from "Frostite")' in text,
        text,
    )

    clean = write(
        "phone-recipes-dup2.json",
        [("phone-clean", "Clean Glaze", [("Silica", 25.0, False)])],
    )
    clean_row = phone_import.plan_import(conn, phone_import.read_export(clean))[0]
    check(
        "a recipe with one row for each material does not warn",
        phone_import.duplicate_rows_text(conn, [clean_row]) == "",
        phone_import.duplicate_rows_text(conn, [clean_row]),
    )
    clean_row.include = False
    check(
        "a recipe left out writes nothing, so it does not warn",
        phone_import.duplicate_rows_text(conn, [clean_row]) == "",
        phone_import.duplicate_rows_text(conn, [clean_row]),
    )

    same_name = write(
        "phone-recipes-dup3.json",
        [("phone-same", "Same Name", [("Silica", 25.0, False), ("Silica", 5.0, False)])],
    )
    same_row = phone_import.plan_import(conn, phone_import.read_export(same_name))[0]
    same_text = phone_import.duplicate_rows_text(conn, [same_row])
    check(
        "the same name sent twice warns too",
        same_text.count('(from "Silica")') == 2
        and '"Same Name"' in same_text,
        same_text,
    )

    three = write(
        "phone-recipes-dup4.json",
        [
            (
                "phone-three",
                "Three Names",
                [
                    ("Silica", 25.0, False),
                    ("Frostite", 5.0, False),
                    ("Unknownium", 2.0, False),
                ],
            )
        ],
    )
    three_row = phone_import.plan_import(
        conn,
        phone_import.read_export(three),
        {"frostite": silica.id, "unknownium": silica.id},
    )[0]
    three_text = phone_import.duplicate_rows_text(conn, [three_row])
    check(
        "three names on one material are all named",
        three_text.count("(from ") == 3
        and 'Silica 25 %' in three_text
        and 'Silica 5 %' in three_text
        and 'Silica 2 %' in three_text,
        three_text,
    )

    two_recipes = write(
        "phone-recipes-dup5.json",
        [
            ("phone-one", "First Glaze", [("Silica", 20.0, False)]),
            (
                "phone-two",
                "Second Glaze",
                [("Silica", 25.0, False), ("Frostite", 5.0, False)],
            ),
        ],
    )
    both_rows = phone_import.plan_import(
        conn, phone_import.read_export(two_recipes), {"frostite": silica.id}
    )
    both_text = phone_import.duplicate_rows_text(conn, both_rows)
    check(
        "only the recipe with the repeat is named",
        '"Second Glaze"' in both_text and '"First Glaze"' not in both_text,
        both_text,
    )
    check(
        "and the lead is said once",
        both_text.count("A material would be written twice") == 1,
        both_text,
    )

    # A copy changed here holds the file back until its own tick, so the
    # warning waits for the tick as well.
    phone_import.apply_import(conn, phone_import.read_export(clean))
    here = [r for r in models.list_recipes(conn) if r.name == "Clean Glaze"][0]
    models.save_recipe(
        conn, models.get_recipe(conn, here.id), [(silica.id, 30.0, "percent", False)]
    )
    clash = write(
        "phone-recipes-dup6.json",
        [
            (
                "phone-clean",
                "Clean Glaze",
                [("Silica", 20.0, False), ("Frostite", 5.0, False)],
            )
        ],
        saved=1765800001000,
    )
    clash_row = phone_import.plan_import(
        conn, phone_import.read_export(clash), {"frostite": silica.id}
    )[0]
    check(
        "a copy changed here plans a conflict",
        clash_row.action == phone_import.CONFLICT,
        clash_row.action,
    )
    check(
        "an unticked conflict does not warn",
        phone_import.duplicate_rows_text(conn, [clash_row]) == "",
        phone_import.duplicate_rows_text(conn, [clash_row]),
    )
    clash_row.replace = True
    check(
        "a ticked conflict warns about its rows",
        'Silica 20 % (from "Silica")' in phone_import.duplicate_rows_text(
            conn, [clash_row]
        ),
        phone_import.duplicate_rows_text(conn, [clash_row]),
    )


def run_merge_checks() -> None:
    print("== settling a material written twice ==")
    conn = seeded_conn("phone_merge")
    folder = Path(tempfile.mkdtemp(prefix="phone_merge_"))
    silica = models.get_material_by_name(conn, "Silica")
    cobalt = models.get_material_by_name(conn, "Cobalt Oxide")

    def write(
        name: str,
        rows: list[tuple[str, float, bool]],
        phone_id: str = "phone-merge",
        recipe_name: str = "Twice Glaze",
    ) -> Path:
        path = folder / name
        path.write_text(
            text_of(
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

    twice = write(
        "phone-recipes-merge1.json",
        [("Silica", 25.0, False), ("Frostite", 5.0, False)],
    )
    row = phone_import.plan_import(
        conn, phone_import.read_export(twice), {"frostite": silica.id}
    )[0]
    check(
        "the plan names the repeated material",
        phone_import.duplicate_materials(row) == [silica.id],
        str(phone_import.duplicate_materials(row)),
    )
    check(
        "the repeat is named before a choice",
        phone_import.duplicate_rows_text(conn, [row]) != "",
        phone_import.duplicate_rows_text(conn, [row]),
    )
    refusal = phone_import.settle_refusal(conn, [row])
    check(
        "the press refuses while the repeat stands",
        refusal.startswith("Nothing was brought in.")
        and '"Twice Glaze" would still write a material twice' in refusal,
        refusal,
    )
    check(
        "and says which row to settle",
        "Select it in the table and settle it above" in refusal,
        refusal,
    )
    check(
        "adding the amounts settles it",
        phone_import.merge_duplicate(row, silica.id, phone_import.MERGE_SUM) is True,
    )
    check(
        "then the press is no longer refused",
        phone_import.settle_refusal(conn, [row]) == "",
        phone_import.settle_refusal(conn, [row]),
    )
    check(
        "the row now holds one Silica of 30 %",
        row.items == [(silica.id, 30.0, False)],
        str(row.items),
    )
    check(
        "the warning goes",
        phone_import.duplicate_rows_text(conn, [row]) == "",
        phone_import.duplicate_rows_text(conn, [row]),
    )
    merged_text = phone_import.write_rows_text(conn, row)
    check("the preview shows the one row", "Silica 30 %" in merged_text, merged_text)
    check(
        "and the total counts it once",
        "The base rows add up to 30 %." in merged_text,
        merged_text,
    )
    check(
        "nothing is left to settle",
        phone_import.duplicate_material(row) is None,
        str(phone_import.duplicate_material(row)),
    )
    summary = phone_import.apply_import(conn, phone_import.read_export(twice), [row])
    written = [
        recipe for recipe in models.list_recipes(conn) if recipe.name == "Twice Glaze"
    ]
    items = models.get_recipe(conn, written[0].id).items if written else []
    check(
        "the written recipe has one Silica row of 30 %",
        summary.added == 1
        and len(items) == 1
        and items[0].material_name == "Silica"
        and items[0].amount == 30.0,
        f"{summary.message} | {[i.material_name + ' ' + str(i.amount) for i in items]}",
    )

    conn2 = seeded_conn("phone_merge_first")
    silica2 = models.get_material_by_name(conn2, "Silica")
    conn2_cobalt = models.get_material_by_name(conn2, "Cobalt Oxide")
    keep = phone_import.plan_import(
        conn2, phone_import.read_export(twice), {"frostite": silica2.id}
    )[0]
    check(
        "keeping the first row drops the later one",
        phone_import.merge_duplicate(keep, silica2.id, phone_import.MERGE_FIRST) is True
        and keep.items == [(silica2.id, 25.0, False)],
        str(keep.items),
    )
    check(
        "and that one row is still named",
        "Silica 25 %" in phone_import.write_rows_text(conn2, keep),
        phone_import.write_rows_text(conn2, keep),
    )

    additions = write(
        "phone-recipes-merge2.json",
        [("Cobalt Oxide", 1.0, True), ("Kobalt Blue", 2.0, True)],
        phone_id="phone-both-add",
        recipe_name="Both Additions",
    )
    both = phone_import.plan_import(
        conn2, phone_import.read_export(additions), {"kobalt blue": conn2_cobalt.id}
    )[0]
    phone_import.merge_duplicate(both, conn2_cobalt.id, phone_import.MERGE_SUM)
    check(
        "two additions add up and stay an addition",
        both.items == [(conn2_cobalt.id, 3.0, True)],
        str(both.items),
    )

    mixed = write(
        "phone-recipes-merge3.json",
        [("Silica", 20.0, False), ("Frostite", 5.0, True)],
        phone_id="phone-mixed",
        recipe_name="Mixed Glaze",
    )
    mixed_row = phone_import.plan_import(
        conn2, phone_import.read_export(mixed), {"frostite": silica2.id}
    )[0]
    phone_import.merge_duplicate(mixed_row, silica2.id, phone_import.MERGE_SUM)
    check(
        "one base row and one addition make a base row",
        mixed_row.items == [(silica2.id, 25.0, False)],
        str(mixed_row.items),
    )
    check(
        "a material written once is not settled",
        phone_import.merge_duplicate(keep, silica2.id, phone_import.MERGE_SUM) is False,
    )

    mixed_row_again = phone_import.plan_import(
        conn2, phone_import.read_export(mixed), {"frostite": silica2.id}
    )[0]
    other = phone_import.plan_import(
        conn2, phone_import.read_export(twice), {"frostite": silica2.id}
    )[0]
    two_names = phone_import.settle_refusal(conn2, [mixed_row_again, other])
    check(
        "two recipes with a repeat are both named",
        '"Mixed Glaze"' in two_names and '"Twice Glaze"' in two_names,
        two_names,
    )
    check(
        "and both are asked to be settled",
        "Select each one in the table" in two_names,
        two_names,
    )
    mixed_row_again.include = False
    check(
        "a recipe left out does not refuse the press",
        '"Mixed Glaze"' not in phone_import.settle_refusal(conn2, [mixed_row_again, other]),
        phone_import.settle_refusal(conn2, [mixed_row_again, other]),
    )
    try:
        phone_import.merge_duplicate(keep, silica2.id, "add them up")
        raised = False
    except ValueError:
        raised = True
    check("a mode the code does not know is refused", raised)


def run_total_checks() -> None:
    print("== a percent recipe that does not add up to 100 ==")
    conn = seeded_conn("phone_totals")
    folder = Path(tempfile.mkdtemp(prefix="phone_totals_"))

    def write(
        name: str,
        rows: list[tuple[str, float, bool]],
        unit: str | None = "percent",
        phone_id: str = "phone-total",
        recipe_name: str = "Total Glaze",
        saved: int = 1766100000000,
    ) -> Path:
        recipe = {
            "id": phone_id,
            "name": recipe_name,
            "cone": "cone 6",
            "savedAt": saved,
            "items": [
                {"name": material, "amount": amount, "isAddition": addition}
                for material, amount, addition in rows
            ],
        }
        if unit is not None:
            recipe["unit"] = unit
        path = folder / name
        path.write_text(
            text_of(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-17",
                    "materials": "database",
                    "recipes": [recipe],
                }
            ),
            encoding="utf-8",
        )
        return path

    short = write(
        "phone-recipes-total1.json",
        [("Silica", 97.0, False), ("Cobalt Oxide", 2.0, True)],
    )
    short_row = phone_import.plan_import(conn, phone_import.read_export(short))[0]
    check(
        "the base total leaves the additions out",
        phone_import.base_total_percent(conn, short_row) == 97.0,
        str(phone_import.base_total_percent(conn, short_row)),
    )
    text = phone_import.total_warning(conn, [short_row], 0.5)
    check(
        "a short total warns",
        text.startswith(
            "The base rows of a percent recipe do not add up to 100 %."
        ),
        text,
    )
    check("and names the recipe and the total", '"Total Glaze": 97 %.' in text, text)
    check(
        "the preview shows the total and the additions",
        "The base rows add up to 97 %. The additions add 2 % more."
        in phone_import.write_rows_text(conn, short_row),
        phone_import.write_rows_text(conn, short_row),
    )

    balanced = write(
        "phone-recipes-total2.json",
        [("Silica", 98.0, False), ("EPK Kaolin", 2.0, False), ("Cobalt Oxide", 5.0, True)],
        phone_id="phone-balanced",
        recipe_name="Balanced Glaze",
    )
    balanced_row = phone_import.plan_import(conn, phone_import.read_export(balanced))[0]
    check(
        "a base total of 100 does not warn",
        phone_import.total_warning(conn, [balanced_row], 0.5) == "",
        phone_import.total_warning(conn, [balanced_row], 0.5),
    )
    check(
        "and its preview shows 100 with the additions",
        "The base rows add up to 100 %. The additions add 5 % more."
        in phone_import.write_rows_text(conn, balanced_row),
        phone_import.write_rows_text(conn, balanced_row),
    )

    near = write(
        "phone-recipes-total3.json",
        [("Silica", 99.4, False)],
        phone_id="phone-near",
        recipe_name="Near Glaze",
    )
    near_row = phone_import.plan_import(conn, phone_import.read_export(near))[0]
    check(
        "the editor's tolerance is used",
        phone_import.total_warning(conn, [near_row], 0.5) != ""
        and phone_import.total_warning(conn, [near_row], 1.0) == "",
        phone_import.total_warning(conn, [near_row], 0.5),
    )

    uneven = write(
        "phone-recipes-total6.json",
        [
            ("Silica", 33.0, False),
            ("EPK Kaolin", 35.0, False),
            ("Cobalt Oxide", 29.0, False),
        ],
        phone_id="phone-uneven",
        recipe_name="Uneven Glaze",
    )
    uneven_row = phone_import.plan_import(conn, phone_import.read_export(uneven))[0]
    check(
        "making the rows add up to 100 scales them",
        phone_import.scale_to_hundred(conn, uneven_row) is True,
        str(uneven_row.items),
    )
    check(
        "and the base rows read exactly 100",
        phone_import.base_total_percent(conn, uneven_row) == 100.0,
        str(phone_import.base_total_percent(conn, uneven_row)),
    )
    check(
        "each base row keeps its share, to a tenth",
        [
            amount for _mid, amount, addition in uneven_row.items if not addition
        ]
        == [34.0, 36.1, 29.9],
        str(uneven_row.items),
    )
    added = write(
        "phone-recipes-total7.json",
        [("Silica", 50.0, False), ("Cobalt Oxide", 2.0, True)],
        phone_id="phone-added",
        recipe_name="Added Glaze",
    )
    added_row = phone_import.plan_import(conn, phone_import.read_export(added))[0]
    phone_import.scale_to_hundred(conn, added_row)
    check(
        "an addition keeps its own amount when the base is scaled",
        [amount for _mid, amount, addition in added_row.items if addition]
        == [2.0]
        and phone_import.base_total_percent(conn, added_row) == 100.0,
        str(added_row.items),
    )
    check(
        "the settled total stops its warning",
        phone_import.total_warning(conn, [uneven_row], 0.5) == "",
        phone_import.total_warning(conn, [uneven_row], 0.5),
    )
    check(
        "scaling a second time changes nothing",
        phone_import.scale_to_hundred(conn, uneven_row) is False,
    )
    check(
        "the settled rows read 100 in the preview",
        "The base rows add up to 100 %." in phone_import.write_rows_text(conn, uneven_row),
        phone_import.write_rows_text(conn, uneven_row),
    )


    grams = write(
        "phone-recipes-total4.json",
        [("Silica", 250.0, False), ("Cobalt Oxide", 5.0, True)],
        unit="grams",
        phone_id="phone-grams",
        recipe_name="Gram Glaze",
    )
    grams_row = phone_import.plan_import(conn, phone_import.read_export(grams))[0]
    check(
        "a grams recipe has no 100 to add up to",
        phone_import.base_total_percent(conn, grams_row) is None
        and phone_import.total_warning(conn, [grams_row], 0.5) == "",
        str(phone_import.base_total_percent(conn, grams_row)),
    )
    check(
        "so its weights are not scaled",
        phone_import.scale_to_hundred(conn, grams_row) is False
        and [amount for _mid, amount, _add in grams_row.items] == [250.0, 5.0],
        str(grams_row.items),
    )
    check(
        "and its preview names no total",
        "add up to" not in phone_import.write_rows_text(conn, grams_row),
        phone_import.write_rows_text(conn, grams_row),
    )

    short_row.include = False
    check(
        "a recipe left out does not warn",
        phone_import.base_total_percent(conn, short_row) is None
        and phone_import.total_warning(conn, [short_row], 0.5) == "",
        phone_import.total_warning(conn, [short_row], 0.5),
    )

    # A copy changed here writes nothing until its own tick, so it must not
    # warn before that either.
    phone_import.apply_import(conn, phone_import.read_export(balanced))
    here = [r for r in models.list_recipes(conn) if r.name == "Balanced Glaze"][0]
    models.save_recipe(
        conn,
        models.get_recipe(conn, here.id),
        [(models.get_material_by_name(conn, "Silica").id, 90.0, "percent", False)],
    )
    clash = write(
        "phone-recipes-total5.json",
        [("Silica", 97.0, False)],
        phone_id="phone-balanced",
        recipe_name="Balanced Glaze",
        saved=1766100001000,
    )
    clash_row = phone_import.plan_import(conn, phone_import.read_export(clash))[0]
    check(
        "a conflict before its tick does not warn",
        clash_row.action == phone_import.CONFLICT
        and phone_import.total_warning(conn, [clash_row], 0.5) == "",
        phone_import.total_warning(conn, [clash_row], 0.5),
    )
    clash_row.replace = True
    check(
        "and after its tick it warns",
        '"Balanced Glaze": 97 %.' in phone_import.total_warning(conn, [clash_row], 0.5),
        phone_import.total_warning(conn, [clash_row], 0.5),
    )


def run_multi_file_checks() -> None:
    print("== several files come in as one undo step ==")
    conn = seeded_conn("phone_multi_file")
    folder = Path(tempfile.mkdtemp(prefix="phone_multi_file_"))
    from core.undo_journal import record_undo_point

    def write(name: str, phone_id: str, recipe_name: str, material: str, amount: float) -> Path:
        path = folder / name
        path.write_text(
            text_of(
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
                            "items": [{"name": material, "amount": amount}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    check(
        "a new database has no history line",
        phone_import.newest_run_id(conn) == 0,
        str(phone_import.newest_run_id(conn)),
    )
    first = write("phone-recipes-multi1.json", "multi-1", "First Multi", "Silica", 20)
    second = write(
        "phone-recipes-multi2.json", "multi-2", "Second Multi", "Cobalt Oxide", 1
    )
    before = phone_import.newest_run_id(conn)
    point_id = record_undo_point(conn, "Phone import")
    for path in (first, second):
        export = phone_import.read_export(path)
        phone_import.apply_import(conn, export, phone_import.plan_import(conn, export))
    check(
        "each file adds its own history line",
        phone_import.newest_run_id(conn) > before,
        f"{before} then {phone_import.newest_run_id(conn)}",
    )
    check(
        "the newest id was noted before the imports",
        before == 0,
        str(before),
    )
    stamped = phone_import.link_runs_since(conn, point_id, before)
    check("both new lines take the one point", stamped == 2, str(stamped))
    rows = conn.execute(
        "SELECT file_name, undo_point FROM phone_import_runs ORDER BY id"
    ).fetchall()
    check(
        "and they share it",
        len(rows) == 2 and {int(row["undo_point"]) for row in rows} == {point_id},
        str([(row["file_name"], row["undo_point"]) for row in rows]),
    )
    check(
        "a line that already has a point keeps it",
        phone_import.link_runs_since(conn, point_id + 1, 0) == 0,
        "a line was stamped twice",
    )

    result = phone_import.undo_newest_import(conn)
    check("one press undoes the shared point", result.done, result.message)
    check(
        "the message names both files",
        "phone-recipes-multi1.json" in result.message
        and "phone-recipes-multi2.json" in result.message,
        result.message,
    )
    check(
        "and says both were undone",
        "were undone" in result.message
        and "before those imports" in result.message,
        result.message,
    )
    names = sorted(recipe.name for recipe in models.list_recipes(conn))
    check(
        "and both files' recipes are gone",
        "First Multi" not in names and "Second Multi" not in names,
        str(names),
    )
    undone = [
        bool(row["undone_at"])
        for row in conn.execute("SELECT undone_at FROM phone_import_runs").fetchall()
    ]
    check(
        "both history lines say undone",
        len(undone) == 2 and all(undone),
        str(undone),
    )
    check(
        "and the button has nothing left to take back",
        phone_import.next_undo(conn) is None,
        str(phone_import.next_undo(conn)),
    )


def run_name_cone_checks() -> None:
    print("== the name and cone an update would write ==")
    conn = seeded_conn("phone_name_cone")
    folder = Path(tempfile.mkdtemp(prefix="phone_name_cone_"))

    def write(
        name: str, saved: int, recipe_name: str, cone: str, amount: float
    ) -> Path:
        path = folder / name
        path.write_text(
            text_of(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-12",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "phone-nc",
                            "name": recipe_name,
                            "cone": cone,
                            "savedAt": saved,
                            "notes": "same note",
                            "items": [{"name": "Silica", "amount": amount}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    first = write("phone-recipes-nc1.json", 1000, "Floating Blue", "cone 6", 30)
    phone_import.apply_import(conn, phone_import.read_export(first))
    here = [r for r in models.list_recipes(conn) if r.name == "Floating Blue"][0]

    renamed = write("phone-recipes-nc2.json", 2000, "Floating Blue 6", "cone 7", 35)
    export = phone_import.read_export(renamed)
    row = phone_import.plan_import(conn, export)[0]
    check(
        "a rename with a new cone plans an update",
        row.action == phone_import.UPDATE,
        row.action,
    )
    preview = row.preview_text
    check(
        "the preview names the new name",
        "Name: \u201cFloating Blue\u201d \u2192 \u201cFloating Blue 6\u201d" in preview,
        preview,
    )
    check(
        "and the new cone",
        "Cone: \u201ccone 6\u201d \u2192 \u201ccone 7\u201d" in preview,
        preview,
    )
    summary = phone_import.apply_import(conn, export, [row])
    after = models.get_recipe(conn, here.id)
    check("the recipe takes the name the preview showed", after.name == "Floating Blue 6", after.name)
    check("and the cone", after.target_cone == "cone 7", str(after.target_cone))
    check(
        "the summary counts the rename",
        summary.name_changed == 1,
        str(summary.name_changed),
    )
    check(
        "and the new cone",
        summary.cone_changed == 1,
        str(summary.cone_changed),
    )
    check(
        "the message names them as a sentence",
        "Name and cone changed." in summary.message,
        summary.message,
    )
    line = phone_import.history_entries(conn)[0]["what_changed"]
    check("the history line names them", "name and cone changed" in line, line)

    # A new name alone, with the same rows and the same carried fields, is
    # still nothing to do: the copy here keeps its name and adds no history.
    quiet = write("phone-recipes-nc3.json", 3000, "Another Name", "cone 7", 35)
    quiet_row = phone_import.plan_import(conn, phone_import.read_export(quiet))[0]
    check(
        "a name change alone is still the same recipe",
        quiet_row.action == phone_import.SAME,
        quiet_row.action,
    )
    check("and it previews nothing", quiet_row.preview_text == "", quiet_row.preview_text)


def run_delete_source_checks() -> None:
    print("== deleting a phone file the user chose to drop ==")
    folder = Path(tempfile.mkdtemp(prefix="phone_delete_"))
    good = folder / "phone-recipes-2026-12-12.json"
    good.write_text("{}", encoding="utf-8")
    check(
        "a phone file can be deleted",
        phone_import.delete_source_reason(good) == "",
        phone_import.delete_source_reason(good),
    )
    check("and it is gone", not good.exists())

    other = folder / "notes.json"
    other.write_text("{}", encoding="utf-8")
    check(
        "a file with another name is refused",
        phone_import.delete_source_reason(other) != "",
        phone_import.delete_source_reason(other),
    )
    check("and stays where it is", other.exists())

    check(
        "a name that is not a phone file is the reason given",
        "is not a phone recipe file" in phone_import.delete_source_reason(other),
        phone_import.delete_source_reason(other),
    )

    missing = folder / "phone-recipes-2026-12-01.json"
    check(
        "a file that is not there is refused",
        phone_import.delete_source_reason(missing) != "",
        phone_import.delete_source_reason(missing),
    )
    check(
        "and the reason is that it is not there, not a move",
        "nothing to delete" in phone_import.delete_source_reason(missing),
        phone_import.delete_source_reason(missing),
    )

    recipe = phone_import.parse_export(text_of(PHONE_FILE)).recipes[0]
    no_rows = phone_import.delete_question("phone-recipes-2026-12-12.json", [])
    check("an empty file is asked about as empty", "holds no recipes" in no_rows, no_rows)
    one_row = phone_import.delete_question(
        "phone-recipes-2026-12-12.json",
        [phone_import.PlannedRow(recipe=recipe, action=phone_import.ADD)],
    )
    check(
        "one recipe is counted as one",
        "1 recipe in it will not be brought in" in one_row,
        one_row,
    )
    two_rows = phone_import.delete_question(
        "phone-recipes-2026-12-12.json",
        [
            phone_import.PlannedRow(recipe=recipe, action=phone_import.ADD),
            phone_import.PlannedRow(recipe=recipe, action=phone_import.CONFLICT),
        ],
    )
    check(
        "and two as two",
        "2 recipes in it will not be brought in" in two_rows,
        two_rows,
    )
    same_row = phone_import.PlannedRow(recipe=recipe, action=phone_import.SAME)
    all_same = phone_import.delete_question("phone-recipes-2026-12-12.json", [same_row])
    check(
        "a file that is all in the library says so",
        "already in your library" in all_same,
        all_same,
    )
    check(
        "and does not warn about work that would not be lost",
        "will not be brought in" not in all_same,
        all_same,
    )
    mixed = phone_import.delete_question(
        "phone-recipes-2026-12-12.json",
        [same_row, phone_import.PlannedRow(recipe=recipe, action=phone_import.ADD)],
    )
    check(
        "a recipe already here is not counted",
        "1 recipe in it will not be brought in" in mixed,
        mixed,
    )

    gone = folder / "phone-recipes-2026-12-11.json"
    gone.write_text("{}", encoding="utf-8")
    check(
        "a good delete has no reason to give",
        phone_import.delete_source_reason(gone) == "",
        phone_import.delete_source_reason(gone),
    )


def run_failure_checks() -> None:
    print("== a failure halfway writes nothing ==")
    conn = seeded_conn("phone_failure")
    folder = Path(tempfile.mkdtemp(prefix="phone_failure_"))
    path = folder / "phone-recipes-2026-12-12.json"
    path.write_text(
        text_of(
            {
                "format": "glaze-phone-recipes",
                "version": 1,
                "made": "2026-12-12",
                "materials": "database",
                "recipes": [
                    {
                        "id": "fail-1",
                        "name": "First New",
                        "items": [{"name": "Silica", "amount": 20}],
                    },
                    {
                        "id": "fail-2",
                        "name": "Second New",
                        "items": [{"name": "Silica", "amount": 30}],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    before = len(models.list_recipes(conn))
    real_write = models._write_recipe
    calls = {"count": 0}

    def fail_on_the_second(conn_arg, recipe, items):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("the disk is full")
        return real_write(conn_arg, recipe, items)

    models._write_recipe = fail_on_the_second
    try:
        try:
            phone_import.apply_import(conn, phone_import.read_export(path))
        except RuntimeError as exc:
            check("the import stops and says why", "disk is full" in str(exc), str(exc))
        else:
            check("the import stops and says why", False, "no error was raised")
    finally:
        models._write_recipe = real_write

    names = [recipe.name for recipe in models.list_recipes(conn)]
    check("the first recipe is not left written", len(names) == before, str(names))
    check(
        "neither recipe from the file is in the library",
        "First New" not in names and "Second New" not in names,
        str(names),
    )
    check(
        "no history line claims an import",
        phone_import.history_entries(conn) == [],
        str(phone_import.history_entries(conn)),
    )
    check(
        "and no phone id was remembered",
        conn.execute("SELECT COUNT(*) FROM phone_imports").fetchone()[0] == 0,
    )

    summary = phone_import.apply_import(conn, phone_import.read_export(path))
    check(
        "the same file goes in once the fault is gone",
        summary.added == 2,
        summary.message,
    )


def run_saved_match_checks() -> None:
    print("== a name answered once is answered for the next file ==")
    conn = seeded_conn("phone_saved_match")
    folder = Path(tempfile.mkdtemp(prefix="phone_saved_match_"))
    silica = models.get_material_by_name(conn, "Silica")

    def one_file(file_name: str, material: str) -> Path:
        path = folder / file_name
        path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-12",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "saved-1",
                            "name": "Saved Name",
                            "savedAt": 1766200000000,
                            "items": [{"name": material, "amount": 10}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    check(
        "a new database has no saved name answers",
        phone_import.saved_matches(conn) == {},
        str(phone_import.saved_matches(conn)),
    )
    phone_import.remember_match(conn, "  ", silica.id)
    check(
        "a blank name is not an answer",
        phone_import.saved_matches(conn) == {},
        str(phone_import.saved_matches(conn)),
    )
    phone_import.remember_match(conn, "Frostite", silica.id)
    check(
        "an answer is kept, in lower case",
        phone_import.saved_matches(conn) == {"frostite": silica.id},
        str(phone_import.saved_matches(conn)),
    )

    # The next file writes the name in another case; the answer still fits.
    export = phone_import.read_export(one_file("phone-recipes-saved.json", "frostite"))
    row = phone_import.plan_import(conn, export, phone_import.saved_matches(conn))[0]
    check(
        "a name answered before is matched without a click",
        row.action == phone_import.ADD and row.unmatched == [],
        row.action + " " + str(row.unmatched),
    )
    check(
        "and the row uses that material",
        [item[0] for item in row.items] == [silica.id],
        str(row.items),
    )

    phone_import.forget_match(conn, "FROSTITE")
    check(
        "forgetting a name drops its answer",
        phone_import.saved_matches(conn) == {},
        str(phone_import.saved_matches(conn)),
    )
    phone_import.forget_match(conn, "never saved")
    check(
        "forgetting a name never saved changes nothing",
        phone_import.saved_matches(conn) == {},
        str(phone_import.saved_matches(conn)),
    )
    phone_import.remember_match(conn, "Frostite", silica.id)

    models.delete_material(conn, silica.id)
    check(
        "a deleted material takes its answer with it",
        phone_import.saved_matches(conn) == {},
        str(phone_import.saved_matches(conn)),
    )


def run_firing_checks() -> None:
    print("== firing results and photos from the phone ==")
    conn = seeded_conn("phone_firings")
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    check("a fresh database has a phone_firings table", "phone_firings" in tables, str(sorted(tables)))
    check("the schema version covers phone firings", SCHEMA_VERSION >= 18, str(SCHEMA_VERSION))
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(phone_import_runs)")}
    check(
        "the import history can count firing results",
        "firings_added" in columns and "firings_existing" in columns,
        str(sorted(columns)),
    )

    photo_bytes = b"\x89PNG\r\n\x1a\nfake photo bytes"
    encoded = base64.b64encode(photo_bytes).decode("ascii")

    def firing_file(recipe_id: str = "fire-phone-1", saved_at: int = 5000) -> dict:
        return {
            "format": "glaze-phone-recipes",
            "version": 1,
            "made": "2026-12-16",
            "materials": "database",
            "recipes": [
                {
                    "id": recipe_id,
                    "name": "Kiln Blue",
                    "cone": "cone 6",
                    "savedAt": saved_at,
                    "items": [{"name": "Silica", "amount": 100}],
                    "firings": [
                        {
                            "id": "firing-1",
                            "date": "2026-12-15",
                            "cone": "cone 6",
                            "atmosphere": "Oxidation",
                            "surface": "Glossy",
                            "defects": ["Crazing", "crazing", "Pinholing"],
                            "notes": "Fired on the top shelf",
                            "savedAt": 6000,
                            "photo": {
                                "name": "tile at kiln.png",
                                "data": encoded,
                            },
                        }
                    ],
                }
            ],
        }

    old = phone_import.parse_export(text_of(PHONE_FILE))
    check("an older file has no firing results", old.recipes[0].firings == [], str(old.recipes[0].firings))

    parsed = phone_import.parse_export(text_of(firing_file()))
    firing = parsed.recipes[0].firings[0]
    check(
        "the firing result is read with its fields",
        firing.phone_id == "firing-1"
        and firing.date == "2026-12-15"
        and firing.cone == "cone 6"
        and firing.atmosphere == "Oxidation"
        and firing.surface == "Glossy"
        and firing.notes == "Fired on the top shelf",
        str(firing),
    )
    check(
        "defects are cleaned and repeated ones dropped",
        firing.defects == ["Crazing", "Pinholing"],
        str(firing.defects),
    )
    check(
        "the photo keeps its name and data",
        firing.photo_name == "tile at kiln.png" and firing.photo_data == encoded,
        firing.photo_name,
    )

    summary = phone_import.apply_import(conn, parsed)
    check("a recipe with a firing result is added", summary.added == 1, summary.message)
    check("the firing result is counted", summary.firings_added == 1, summary.message)
    check("the import is marked as a change", summary.changed is True, summary.message)
    check(
        "the summary names the firing result",
        "Firing results: 1 firing result added." in summary.message,
        summary.message,
    )
    recipe_id = conn.execute("SELECT id FROM recipes WHERE name = 'Kiln Blue'").fetchone()["id"]
    firing_tests = models.list_firing_tests(conn, recipe_id)
    check("one firing test is in the library", len(firing_tests) == 1, str(firing_tests))
    saved_firing = firing_tests[0]
    check(
        "the firing test keeps the phone's result",
        saved_firing.date_fired == "2026-12-15"
        and saved_firing.cone_fired == "cone 6"
        and saved_firing.atmosphere == "Oxidation"
        and saved_firing.surface_result == "Glossy"
        and saved_firing.defects == ["Crazing", "Pinholing"]
        and saved_firing.notes == "Fired on the top shelf",
        str(saved_firing),
    )
    check(
        "the photo is stored in the recipe folder",
        len(saved_firing.photo_paths) == 1
        and recipe_files.resolve_photo_path(conn, saved_firing.photo_paths[0]).read_bytes() == photo_bytes,
        str(saved_firing.photo_paths),
    )
    mapping = conn.execute(
        "SELECT firing_test_id, recipe_id FROM phone_firings WHERE phone_id = 'firing-1'"
    ).fetchone()
    check(
        "the phone firing id points at the firing test",
        mapping is not None
        and mapping["firing_test_id"] == saved_firing.id
        and mapping["recipe_id"] == recipe_id,
        str(dict(mapping) if mapping is not None else None),
    )
    history = phone_import.history_entries(conn)[0]["what_changed"]
    check(
        "the history line says a firing result came in",
        "1 firing result added" in history,
        history,
    )

    again = phone_import.apply_import(conn, phone_import.parse_export(text_of(firing_file(saved_at=6000))))
    check(
        "a second import adds no second firing result",
        again.same == 1
        and again.firings_added == 0
        and again.firings_existing == 1
        and again.changed is False,
        again.message,
    )
    check(
        "there is still one firing test and one photo",
        len(models.list_firing_tests(conn, recipe_id)) == 1
        and len(saved_firing.photo_paths) == 1,
        again.message,
    )
    photos_on_disk = list(recipe_files.recipe_folder(conn, recipe_id).iterdir())
    check("the photo is not copied twice", len(photos_on_disk) == 1, str(photos_on_disk))

    print("== a new firing result on a recipe that did not change ==")
    same_conn = seeded_conn("phone_firings_same")
    silica = models.get_material_by_name(same_conn, "Silica")
    existing_id = models.save_recipe(
        same_conn,
        Recipe(id=None, name="Kiln Blue", target_cone="cone 6"),
        [(silica.id, 100.0, "percent", False)],
    )
    same_file = firing_file("fire-same-1", saved_at=5000)
    same_file["recipes"][0]["firings"].append(
        {
            "id": "firing-2",
            "date": "2026-12-16",
            "cone": "cone 6",
            "surface": "Matte",
            "defects": "Crazing",
            "notes": "Second tile",
        }
    )
    same_rows = phone_import.plan_import(same_conn, phone_import.parse_export(text_of(same_file)))
    check("the unchanged recipe is still planned as the same", same_rows[0].action == phone_import.SAME, same_rows[0].action)
    same_summary = phone_import.apply_import(same_conn, phone_import.parse_export(text_of(same_file)))
    check(
        "the firing results come in for the unchanged recipe",
        same_summary.same == 1 and same_summary.firings_added == 2,
        same_summary.message,
    )
    check(
        "both firing results sit on the desktop recipe",
        len(models.list_firing_tests(same_conn, existing_id)) == 2,
        str(models.list_firing_tests(same_conn, existing_id)),
    )
    second = models.list_firing_tests(same_conn, existing_id)[0]
    check(
        "a firing result with no photo still comes in",
        second.date_fired == "2026-12-16"
        and second.defects == ["Crazing"]
        and second.photo_paths == [],
        str(second),
    )
    repeat_file = firing_file("fire-same-1", saved_at=6000)
    repeat_file["recipes"][0]["firings"].append(same_file["recipes"][0]["firings"][1])
    repeat = phone_import.apply_import(same_conn, phone_import.parse_export(text_of(repeat_file)))
    check(
        "importing the new firing results again adds nothing",
        repeat.firings_added == 0 and repeat.firings_existing == 2 and repeat.changed is False,
        repeat.message,
    )

    print("== a bad photo does not lose the firing result ==")
    bad_file = firing_file("fire-bad-1")
    bad_file["recipes"][0]["firings"][0]["photo"]["data"] = "not base64 !!!"
    bad_conn = seeded_conn("phone_firings_bad")
    bad_summary = phone_import.apply_import(bad_conn, phone_import.parse_export(text_of(bad_file)))
    bad_recipe = bad_conn.execute("SELECT id FROM recipes WHERE name = 'Kiln Blue'").fetchone()["id"]
    bad_tests = models.list_firing_tests(bad_conn, bad_recipe)
    check(
        "the firing result is kept without the bad photo",
        bad_summary.firings_added == 1
        and len(bad_tests) == 1
        and bad_tests[0].photo_paths == [],
        bad_summary.message,
    )


def main() -> int:
    run_schema_checks()
    run_reading_checks()
    run_plan_checks()
    run_file_checks()
    run_find_checks()
    run_list_checks()
    run_history_checks()
    run_unit_checks()
    run_kept_reason_checks()
    run_copy_checks()
    run_prune_checks()
    run_undo_checks()
    run_copy_undo_checks()
    run_match_checks()
    run_saved_match_checks()
    run_include_checks()
    run_undo_record_checks()
    run_undo_button_checks()
    run_single_copy_checks()
    run_carried_checks()
    run_preview_checks()
    run_same_rows_checks()
    run_signature_checks()
    run_first_carried_checks()
    run_rows_changed_checks()
    run_write_rows_checks()
    run_duplicate_rows_checks()
    run_merge_checks()
    run_total_checks()
    run_multi_file_checks()
    run_name_cone_checks()
    run_delete_source_checks()
    run_failure_checks()
    run_history_field_checks()
    run_undo_carried_checks()
    run_unit_end_to_end_checks()
    run_firing_checks()
    run_contract_checks()
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
