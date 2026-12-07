"""
Validation suite for core/backup.py -- the app's only protection against
losing the database, since this project is not a git repository and the
studio's records live in one file.

Covers: taking a consistent copy, timestamped names (including two copies in
the same second), rotation, restoring (including restoring an OLD copy while
newer ones exist, which pruning must not delete out from under the restore),
the safety copy a restore leaves behind, and the refusal paths for files that
are not usable backups.

Run: python tests/verify_backup_restore.py
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import models
from core.backup import (
    BACKUP_KEEP,
    backup_folder,
    create_backup,
    export_backup,
    inspect_backup,
    integrity_problems,
    latest_backup_age_days,
    list_backups,
    prune_backups,
    restore_backup,
    stale_backup_note,
)
from core.database import get_connection

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def refused(action) -> str | None:
    """The message a refused action raised, or None if it went through."""
    try:
        action()
    except ValueError as exc:
        return str(exc)
    return None


def run() -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="glaze_backup_test_"))
    db_path = tmp / "data" / "app.db"
    conn = get_connection(db_path)
    try:
        custer = models.add_material(conn, models.Material(id=None, name="Custer Feldspar"))
        models.add_recipe(
            conn,
            models.Recipe(
                id=None,
                name="First",
                target_cone="cone 6",
                notes="",
                items=[
                    models.RecipeItem(
                        id=None,
                        recipe_id=0,
                        material_id=custer,
                        amount=100.0,
                        amount_unit="percent",
                        is_addition=False,
                    )
                ],
            ),
        )

        print("== creating a copy ==")
        copy = create_backup(conn, db_path)
        check(
            "a backup lands in the database's own backups folder",
            copy.parent == backup_folder(db_path) and copy.is_file(),
            str(copy),
        )
        check(
            "it is named with a timestamp",
            copy.name.startswith("glaze_analyzer-") and copy.name.endswith(".db"),
            copy.name,
        )
        check("no .part file is left behind", list(backup_folder(db_path).glob("*.part")) == [])
        check("the copy passes an integrity check on its own", inspect_backup(copy) == [], str(inspect_backup(copy)))

        copy_conn = sqlite3.connect(copy)
        try:
            recipes = [row[0] for row in copy_conn.execute("SELECT name FROM recipes ORDER BY name")]
            materials = [row[0] for row in copy_conn.execute("SELECT name FROM materials ORDER BY name")]
        finally:
            copy_conn.close()
        check("the copy holds the same recipes", recipes == ["First"], str(recipes))
        check("the copy holds the same materials", materials == ["Custer Feldspar"], str(materials))

        second = create_backup(conn, db_path)
        check(
            "two copies taken in the same second get distinct names",
            second != copy and copy.exists() and second.exists(),
            f"{copy.name} / {second.name}",
        )

        print("== rotation ==")
        for _ in range(BACKUP_KEEP + 2):
            create_backup(conn, db_path)
        copies = list_backups(db_path)
        check("only the newest copies are kept", len(copies) == BACKUP_KEEP, str(len(copies)))
        # Newest first means by creation time. A name check would only pass
        # until pruning freed a counter and a later copy reused it.
        mtimes = [path.stat().st_mtime_ns for path in copies]
        check("they come back newest first", mtimes == sorted(mtimes, reverse=True), str([p.name for p in copies]))

        removed = prune_backups(db_path, keep=2)
        check("pruning keeps the requested number", len(list_backups(db_path)) == 2, str(len(list_backups(db_path))))
        check("pruning reports what it deleted", len(removed) == BACKUP_KEEP - 2, str(len(removed)))
        check(
            "pruning refuses a keep below 1",
            refused(lambda: prune_backups(db_path, keep=0)) is not None,
        )

        print("== restoring ==")
        good = create_backup(conn, db_path)
        models.add_recipe(conn, models.Recipe(id=None, name="Second", target_cone=None, notes="", items=[]))
        check(
            "the live database holds both recipes before restoring",
            sorted(r.name for r in models.list_recipes(conn)) == ["First", "Second"],
        )

        safety = restore_backup(conn, db_path, good)
        names = [r.name for r in models.list_recipes(conn)]
        check("restoring brings back the state the copy held", names == ["First"], str(names))
        check("the connection still works after a restore", models.material_count(conn) == 1)
        check(
            "the restore is itself undoable: a safety copy is returned",
            safety.is_file() and safety in list_backups(db_path),
            safety.name,
        )
        safety_conn = sqlite3.connect(safety)
        try:
            saved = sorted(row[0] for row in safety_conn.execute("SELECT name FROM recipes"))
        finally:
            safety_conn.close()
        check("the safety copy holds what was replaced", saved == ["First", "Second"], str(saved))

        print("== restoring an old copy while newer ones exist ==")
        old = create_backup(conn, db_path, keep=BACKUP_KEEP + 3)
        for _ in range(BACKUP_KEEP + 1):
            create_backup(conn, db_path, keep=BACKUP_KEEP + 3)
        check("the old copy is still on disk before the restore", old.is_file())

        models.add_recipe(conn, models.Recipe(id=None, name="Added Later", target_cone=None, notes="", items=[]))
        restore_backup(conn, db_path, old)
        check(
            "an old copy can still be restored over newer data",
            [r.name for r in models.list_recipes(conn)] == ["First"],
            str([r.name for r in models.list_recipes(conn)]),
        )
        check(
            "... and pruning from its own restore does not delete it",
            old.is_file(),
            str(old),
        )

        print("== refusing a bad file ==")
        live_before = [r.name for r in models.list_recipes(conn)]
        copies_before = len(list_backups(db_path))

        junk = tmp / "junk.db"
        junk.write_bytes(b"this is not a sqlite database" * 50)
        check(
            "a file that isn't a database is refused",
            refused(lambda: restore_backup(conn, db_path, junk)) is not None,
        )
        check("a refused restore leaves the live data alone", [r.name for r in models.list_recipes(conn)] == live_before)
        check("a refused restore takes no safety copy", len(list_backups(db_path)) == copies_before)

        unrelated = tmp / "unrelated.db"
        other = sqlite3.connect(unrelated)
        other.execute("CREATE TABLE something_else (x INTEGER)")
        other.commit()
        other.close()
        message = refused(lambda: restore_backup(conn, db_path, unrelated))
        check("a database without the app's tables is refused", message is not None)
        check("the refusal says which tables are missing", "missing tables" in (message or ""), str(message))

        check("a healthy database reports no integrity problems", integrity_problems(conn) == [])

        # ===================================================================
        # off-machine copies and the staleness reminder
        # ===================================================================
        print("== off-machine copies and the backup reminder ==")

        exported = tmp / "usb" / "glaze-backup.db"
        export_backup(conn, exported)
        check("export_backup writes the copy where it was asked", exported.exists() and exported.stat().st_size > 0)
        check("an exported copy is a usable backup", inspect_backup(exported) == [], str(inspect_backup(exported)))

        exported_conn = sqlite3.connect(exported)
        try:
            exported_names = sorted(
                row[0] for row in exported_conn.execute("SELECT name FROM recipes")
            )
        finally:
            exported_conn.close()
        check(
            "the exported copy carries the same recipes",
            exported_names == sorted(recipe.name for recipe in models.list_recipes(conn)),
            str(exported_names),
        )

        check(
            "a freshly written copy is less than a day old",
            (latest_backup_age_days(db_path) or 99.0) < 1.0,
        )
        check("a fresh backup does not trigger the reminder", stale_backup_note(db_path) is None)
        check(
            "a backup older than the limit is reported",
            "backup" in (stale_backup_note(db_path, max_age_days=0.0) or "").lower(),
        )
        never_backed_up = tmp / "no-backups-here" / "app.db"
        check(
            "a database with no backups says so at startup",
            "no database backup" in (stale_backup_note(never_backed_up) or "").lower(),
            str(stale_backup_note(never_backed_up)),
        )
        check(
            "no backups means no age",
            latest_backup_age_days(never_backed_up) is None,
        )
    finally:
        conn.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for item in FAIL:
            print(f"  - {item}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
