"""
Photo-inclusive backups: the database snapshot and the firing-test photos are
saved together, pruned together, and restored together.

Why this suite exists: the backup feature originally copied only the `.db`.
Photos live in `data/recipe_files/<recipe>/`, referenced by path, so a restore
after a disk problem brought back every recipe and every firing test -- pointing
at pictures that no longer existed, with nothing in the UI saying so.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.backup import (
    create_backup,
    export_backup,
    list_backups,
    photo_folder_for_backup,
    prune_backups,
    restore_backup,
)
from core.database import init_db
from core.models import Recipe, add_firing_test, add_recipe, FiringTest, list_firing_tests, list_recipes
from core.recipe_files import (
    RECIPE_FILES_SUBDIR,
    data_dir,
    missing_photos,
    resolve_photo_path,
    store_photo,
)
from core.seed import seed_materials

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


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_photo_backup_"))
    db_path = workdir / "glaze_analyzer.db"
    source_photo = workdir / "tile.jpg"
    source_photo.write_bytes(b"\xff\xd8\xff\xe0 not-really-a-jpeg but a real file")
    conn = init_db(db_path)
    seed_materials(conn)

    try:
        print("== setup ==")
        recipe_id = add_recipe(
            conn,
            Recipe(id=None, name="Backup test glaze", target_cone="cone 6"),
        )
        relative = store_photo(conn, recipe_id, source_photo)
        firing_id = add_firing_test(
            conn,
            FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-08-20", photo_paths=[relative]),
        )
        check("photo stored under the recipe folder", relative.startswith(RECIPE_FILES_SUBDIR + "/"))
        check("photo file exists", resolve_photo_path(conn, relative).is_file())
        # A backup's photo folder mirrors `recipe_files/` itself (contents
        # directly inside `<backup>.files/`), which is what makes restore a
        # straight copy back over the live folder.
        inside_backup = Path(relative).relative_to(RECIPE_FILES_SUBDIR)

        print("== a backup carries the photos ==")
        first = create_backup(conn, db_path, keep=5)
        photos = photo_folder_for_backup(first)
        check("photo folder sits beside the .db", photos.is_dir(), str(photos))
        check(
            "backup contains the referenced photo",
            (photos / inside_backup).is_file(),
            str(photos / inside_backup),
        )
        check("no .part folder left behind", not Path(str(photos) + ".part").exists())

        print("== pruning removes the photo folder too ==")
        second = create_backup(conn, db_path, keep=1)
        # Same-second names get a counter, so order is deterministic.
        remaining = list_backups(db_path)
        removed = [p for p in (first, second) if p not in remaining]
        check("pruning kept exactly one copy", len(remaining) == 1, str(remaining))
        check(
            "pruned copy's photo folder was deleted",
            all(not photo_folder_for_backup(p).exists() for p in removed),
        )

        print("== restore brings the photos back ==")
        live_photo = resolve_photo_path(conn, relative)
        live_photo.unlink()
        check("live photo gone before restore", not live_photo.is_file())
        safety = restore_backup(conn, db_path, remaining[0])
        check("restored photo is on disk again", live_photo.is_file(), str(live_photo))
        check(
            "safety copy captured the live photo folder",
            photo_folder_for_backup(safety).is_dir(),
            str(photo_folder_for_backup(safety)),
        )
        check("safety copy is a usable database", safety.is_file())
        restored_tests = list_firing_tests(conn, recipe_id)
        check("the firing test still points at that photo", restored_tests[0].photo_paths == [relative])
        check("the recipe survived the restore", len(list_recipes(conn)) == 1)

        print("== missing photos are reported ==")
        check("nothing missing while the file is there", missing_photos(conn) == [])
        live_photo.unlink()
        missing = missing_photos(conn)
        check("a deleted photo is reported", len(missing) == 1, str(missing))
        check("the report names the firing test", missing[0].firing_test_id == firing_id)
        check("the report names the path", missing[0].path == relative)

        print("== copying a backup elsewhere includes photos ==")
        # Re-attach a photo first: the missing-photo section above deliberately
        # deleted the only one.
        export_photo = store_photo(conn, recipe_id, source_photo)
        exported = workdir / "usb" / "glaze-export.db"
        export_backup(conn, exported)
        check("exported database written", exported.is_file())
        check(
            "exported photo folder written",
            (
                photo_folder_for_backup(exported)
                / Path(export_photo).relative_to(RECIPE_FILES_SUBDIR)
            ).is_file(),
        )
        exported_conn = sqlite3.connect(exported)
        try:
            count = exported_conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        finally:
            exported_conn.close()
        check("exported database is complete", count == 1, str(count))

        print("== an old backup with no photo folder leaves live photos alone ==")
        no_photos = workdir / "old-backup.db"
        no_photos.write_bytes(second.read_bytes())
        keep_photo = resolve_photo_path(conn, store_photo(conn, recipe_id, source_photo))
        restore_backup(conn, db_path, no_photos)
        check("live photos untouched by a photo-less backup", keep_photo.is_file())

        print("== pruning is still bounded ==")
        for _ in range(3):
            create_backup(conn, db_path, keep=2)
        check("only two backups remain", len(list_backups(db_path)) == 2, str(len(list_backups(db_path))))
        check(
            "each remaining backup has its photos",
            all(photo_folder_for_backup(p).is_dir() for p in list_backups(db_path)),
        )
    finally:
        conn.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
