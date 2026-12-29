"""
Photo store hygiene: referenced files are never touched, unreferenced ones can
be found and removed, and cleanup cannot escape the photo folder.

Why this suite exists: nothing deletes a photo file when its firing test is
deleted or a photo is swapped, and backups copy the whole folder -- so
unreferenced files accumulate permanently. The cleanup path deletes from disk,
which makes "only under recipe_files, only unreferenced" the two properties
worth testing.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import seeded_conn

from core.models import Recipe, list_materials, save_recipe, set_recipe_hero_photo
from core.photo_store import (
    duplicates,
    normalize_path,
    orphan_photo_paths,
    referenced_photo_paths,
    remove_orphans,
    scan_store,
    total_size,
)
from core.recipe_files import data_dir, delete_photo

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


print("== paths are compared in one spelling ==")
check("a ./ prefix is normalized", normalize_path("./recipe_files/1/a.jpg") == "recipe_files/1/a.jpg")
check("backslashes are normalized", normalize_path("recipe_files\\1\\a.jpg") == "recipe_files/1/a.jpg")
check("surrounding whitespace goes", normalize_path("  recipe_files/1/a.jpg ") == "recipe_files/1/a.jpg")
check("an empty path stays empty", normalize_path("") == "")

print("== what the database references is found ==")
conn = seeded_conn("photo_store")
data = data_dir(conn)
try:
    materials = [m for m in list_materials(conn) if m.oxide_analysis][:2]
    recipe_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Photo store test",
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="",
        ),
        [(m.id, 50.0, "percent", False) for m in materials],
    )
    folder = data / "recipe_files" / str(recipe_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result.jpg").write_bytes(b"same-bytes")
    (folder / "hero.jpg").write_bytes(b"hero-bytes")
    (folder / "orphan.jpg").write_bytes(b"same-bytes")
    (data / "outside-store.txt").write_text("not a photo", encoding="utf-8")

    result_path = f"recipe_files/{recipe_id}/result.jpg"
    hero_path = f"recipe_files/{recipe_id}/hero.jpg"
    conn.execute(
        "INSERT INTO firing_tests (recipe_id, date_fired, photo_paths) VALUES (?, '2026-12-01', ?)",
        (recipe_id, json.dumps([result_path])),
    )
    conn.commit()
    set_recipe_hero_photo(conn, recipe_id, hero_path)

    referenced = referenced_photo_paths(conn)
    check("a firing test's photo is referenced", result_path in referenced, str(referenced))
    check("the hero photo is referenced", hero_path in referenced, str(referenced))
    check("an unreferenced file is not referenced", f"recipe_files/{recipe_id}/orphan.jpg" not in referenced)

    print("== scanning and finding the gaps ==")
    scanned = scan_store(data)
    check("the scan sees every stored file", len(scanned) == 3, str(len(scanned)))
    check("the scan ignores files outside recipe_files", all(p.relative_path.startswith("recipe_files/") for p in scanned))
    check(
        "the scan hashes the contents",
        all(len(photo.sha256) == 64 for photo in scanned),
        str([photo.sha256 for photo in scanned]),
    )
    check(
        "the total size covers the store",
        total_size(data) == len(b"same-bytes") + len(b"hero-bytes") + len(b"same-bytes"),
        str(total_size(data)),
    )
    orphans = orphan_photo_paths(conn, data)
    check("exactly the unreferenced file is an orphan", orphans == [f"recipe_files/{recipe_id}/orphan.jpg"], str(orphans))

    groups = duplicates(data)
    check("identical files are grouped", len(groups) == 1, str(groups))
    check("the group names both copies", len(groups[0].paths) == 2 if groups else False, str(groups))
    check(
        "the group reports reclaimable bytes",
        groups and groups[0].wasted_bytes == len(b"same-bytes"),
        str(groups[0].wasted_bytes if groups else None),
    )

    print("== direct photo deletion refuses paths outside the store ==")
    outside = data / "outside-delete.txt"
    outside.write_bytes(b"not a photo")
    delete_photo(conn, "outside-delete.txt")
    delete_photo(conn, str(outside.resolve()))
    check("a path outside recipe_files is not deleted", outside.is_file())

    print("== cleanup removes only unreferenced files ==")
    removed = remove_orphans(conn, data)
    check("one orphan is removed", removed == 1, str(removed))
    check("the referenced firing photo survives", (folder / "result.jpg").is_file())
    check("the hero photo survives", (folder / "hero.jpg").is_file())
    check("the orphan is gone", not (folder / "orphan.jpg").exists())
    check("a non-photo file beside the store survives", (data / "outside-store.txt").is_file())
    check("nothing outside the store was touched", (data / "outside-store.txt").exists())
    check("a second cleanup has nothing to do", remove_orphans(conn, data) == 0)
    check("duplicates are resolved once the copy is gone", duplicates(data) == [], str(duplicates(data)))

    print("== emptied folders are pruned, used ones are not ==")
    empty_folder = data / "recipe_files" / "999"
    empty_folder.mkdir(parents=True)
    (empty_folder / "stray.jpg").write_bytes(b"stray")
    remove_orphans(conn, data)
    check("an emptied recipe folder is removed", not empty_folder.exists())
    check("a folder with referenced photos stays", folder.is_dir())

    print("== cleanup refuses to delete through a referenced path ==")
    (folder / "duplicate-of-result.jpg").write_bytes(b"same-bytes")
    check(
        "a new unreferenced copy is visible",
        f"recipe_files/{recipe_id}/duplicate-of-result.jpg" in orphan_photo_paths(conn, data),
    )
    remove_orphans(conn, data)
    check("it is removed on the next pass", not (folder / "duplicate-of-result.jpg").exists())
    check("the referenced original is still there", (folder / "result.jpg").is_file())

    print("== the dialog shows the same counts and respects refusal ==")
    from PySide6.QtWidgets import QApplication

    from ui.photo_cleanup_dialog import PhotoCleanupDialog

    app = QApplication.instance() or QApplication([])
    from ui_dialog_support import table_state

    (folder / "dialog-orphan.jpg").write_bytes(b"dialog")
    dialog = PhotoCleanupDialog(conn, data_dir_override=data, confirm=lambda count, size: False)
    check("the dialog counts the orphan", dialog.orphan_count == 1, str(dialog.orphan_count))
    check("the dialog lists it", dialog.orphan_table.rowCount() == 1, str(dialog.orphan_table.rowCount()))

    check(
        "the dialog can select the file a check row names",
        dialog.select_file("recipe_files/{}/dialog-orphan.jpg".format(recipe_id))
        and dialog.orphan_table.currentRow() == 0,
        str(dialog.orphan_table.currentRow()),
    )
    check(
        "an unknown file name selects nothing",
        not dialog.select_file("recipe_files/9999/not-there.jpg"),
        "selected anyway",
    )

    dialog.resize(720, 460)
    dialog.show()
    app.processEvents()
    orphan_layout = table_state(dialog.orphan_table)
    dialog.hide()
    check(
        "the orphan table keeps one-line rows with every cell readable",
        len(orphan_layout["row_heights"]) == 1
        and not dialog.orphan_table.wordWrap()
        and orphan_layout["cells"] == 2
        and orphan_layout["tooltips"],
        str(orphan_layout),
    )

    dialog._on_delete()
    check("refusing the confirmation deletes nothing", (folder / "dialog-orphan.jpg").is_file())

    dialog._confirm = lambda count, size: True
    dialog._on_delete()
    check("confirming deletes it", not (folder / "dialog-orphan.jpg").exists())
    check("the dialog rescans to zero", dialog.orphan_count == 0, str(dialog.orphan_count))
    dialog.close()
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)
