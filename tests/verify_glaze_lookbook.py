"""
Glaze Lookbook: search glazes and filter by firing result, surface, defect,
firing date and project; show a thumbnail beside each name; open a glaze's
recipe and photos; change the note as photos are selected; upload a photo with
an optional note; edit uploaded notes; and remove uploaded photos.
It checks confirmation before removal, file deletion, kept files and selection
after removing a middle or last photo.

The suite also checks that uploaded photos are treated as referenced by photo
cleanup, backup verification and library archives, and that the screen is a
working tab in the main window.

Run: python tests/verify_glaze_lookbook.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QMessageBox

from core import recipe_files
from core.backup import create_backup
from core.backup_verify import verify_backup
from core.database import SCHEMA_VERSION, get_connection, init_db, schema_version
from core.glaze_lookbook import (
    MAX_NOTE_LENGTH,
    SOURCE_FIRING,
    SOURCE_UPLOAD,
    PhotoRemoval,
    add_photo,
    clean_note,
    list_glazes,
    lookbook_filter_options,
    photo_entries_for_recipe,
    remove_uploaded_photo,
    set_uploaded_main_photo,
    set_uploaded_note,
)
from core.library_archive import export_archive, import_archive
from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    get_material_by_name,
    get_recipe,
    save_recipe,
    set_recipe_hero_photo,
)
from core.photo_store import orphan_photo_paths, referenced_photo_paths
from core.projects import add_project, set_recipe_project
from core.recipe_files import data_dir
from core.undo_journal import record_undo_point, restore_point
from support import seeded_conn
import ui.main_window as main_window_module
from ui.glaze_lookbook_screen import GlazeLookbookScreen
from ui.main_window import MainWindow
from ui.settings import AppSettings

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


def make_image(path: Path, colour: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(120, 90, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    if not image.save(str(path)):
        raise RuntimeError(f"could not write test image {path}")
    return path


def list_item_by_recipe(widget: QListWidget, recipe_id: int):
    for row in range(widget.count()):
        item = widget.item(row)
        if item.data(Qt.ItemDataRole.UserRole) == recipe_id:
            return item
    return None


def listed_recipe_ids(widget: QListWidget) -> set[int]:
    return {
        int(widget.item(row).data(Qt.ItemDataRole.UserRole))
        for row in range(widget.count())
    }


app = QApplication.instance() or QApplication([])
conn = seeded_conn("glaze_lookbook")
workdir = Path(tempfile.mkdtemp(prefix="glaze_lookbook_files_"))
try:
    data = data_dir(conn)
    db_path = Path(conn.execute("PRAGMA database_list").fetchone()["file"])
    custer = get_material_by_name(conn, "Custer Feldspar")
    silica = get_material_by_name(conn, "Silica")
    epk = get_material_by_name(conn, "EPK Kaolin")

    blue_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Blue Ash Glaze",
            target_cone="cone 6",
            tags="blue, matte",
            notes="A test glaze from the book.",
        ),
        [(custer.id, 60.0, "percent", False), (silica.id, 40.0, "percent", False)],
    )
    clear_id = save_recipe(
        conn,
        Recipe(id=None, name="Clear Cool", target_cone="cone 10", tags="clear"),
        [(epk.id, 100.0, "percent", False)],
    )
    plain_id = save_recipe(
        conn, Recipe(id=None, name="Plain Test", target_cone="cone 6", tags="plain"), []
    )
    project_id = add_project(conn, "Spring Tests")
    set_recipe_project(conn, clear_id, project_id)

    blue_old = recipe_files.store_photo(
        conn, blue_id, make_image(workdir / "blue_old.png", "#aa3333")
    )
    blue_new = recipe_files.store_photo(
        conn, blue_id, make_image(workdir / "blue_new.png", "#33aa33")
    )
    clear_photo = recipe_files.store_photo(
        conn, clear_id, make_image(workdir / "clear.png", "#3333aa")
    )
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=blue_id,
            date_fired="2026-01-01",
            cone_fired="6",
            atmosphere="Reduction",
            surface_result="Matte",
            defects=["Crazing"],
            notes="Rim crazed in reduction",
            photo_paths=[blue_old],
            photo_captions={blue_old: "first rim"},
        ),
    )
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=blue_id,
            date_fired="2026-02-01",
            cone_fired="6",
            atmosphere="Oxidation",
            surface_result="Glossy",
            defects=["Pinholing"],
            notes="Pinholed in thick areas",
            photo_paths=[blue_new],
            photo_captions={blue_new: "crazing close-up"},
        ),
    )
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=clear_id,
            date_fired="2026-02-02",
            cone_fired="10",
            atmosphere="Reduction",
            surface_result="Satin",
            defects=[],
            notes="Clean satin surface",
            photo_paths=[clear_photo],
            photo_captions={},
        ),
    )

    print("== notes and uploaded photos ==")
    check("a note keeps its line breaks", clean_note("  line one\r\nline two  ") == "line one\nline two")
    check("a very long note is capped", len(clean_note("x" * (MAX_NOTE_LENGTH + 500))) == MAX_NOTE_LENGTH)

    upload_source = make_image(workdir / "uploaded.png", "#aaaa33")
    uploaded = add_photo(conn, blue_id, upload_source, "  Uploaded from my phone\nSecond line  ")
    check("the uploaded photo was copied into the recipe's folder", (data / uploaded.path).is_file(), uploaded.path)
    check("the uploaded path names the recipe folder", uploaded.path.startswith(f"recipe_files/{blue_id}/"), uploaded.path)
    check("the uploaded photo keeps its cleaned note", uploaded.note == "Uploaded from my phone\nSecond line", uploaded.note)
    row = conn.execute(
        "SELECT note FROM recipe_photos WHERE recipe_id = ? AND photo_path = ?",
        (blue_id, uploaded.path),
    ).fetchone()
    check("the uploaded note is stored in the database", row is not None and row["note"] == uploaded.note, str(row))

    try:
        add_photo(conn, 999999, upload_source, "no recipe")
        check("a photo for a missing glaze is refused", False, "no error")
    except ValueError:
        check("a photo for a missing glaze is refused", True)
    try:
        add_photo(conn, plain_id, workdir / "not-there.png", "no file")
        check("a missing source file is refused", False, "no error")
    except ValueError:
        check("a missing source file is refused", True)
    fake_photo = workdir / "not_an_image.jpg"
    fake_photo.write_bytes(b"this is not an image")
    rows_before = conn.execute(
        "SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (blue_id,)
    ).fetchone()[0]
    files_before = sorted(p.name for p in recipe_files.recipe_folder(conn, blue_id).iterdir())
    try:
        add_photo(conn, blue_id, fake_photo, "bad file")
        check("a non-image file is refused", False, "no error")
    except ValueError:
        check("a non-image file is refused", True)
    check(
        "a refused upload stores no row",
        conn.execute(
            "SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (blue_id,)
        ).fetchone()[0]
        == rows_before,
    )
    check(
        "a refused upload copies no file",
        sorted(p.name for p in recipe_files.recipe_folder(conn, blue_id).iterdir())
        == files_before,
    )

    print("== the combined photo list ==")
    entries = photo_entries_for_recipe(conn, blue_id)
    check("uploaded and firing photos are combined", len(entries) == 3, str([e.path for e in entries]))
    check("the newest upload is first", entries[0].path == uploaded.path and entries[0].source == SOURCE_UPLOAD)
    check("the first upload carries its own note", entries[0].note == uploaded.note, entries[0].note)
    check("newer firings come next", entries[1].path == blue_new and entries[1].source == SOURCE_FIRING, str(entries))
    check("the firing photo keeps its caption as its note", entries[1].note == "crazing close-up", entries[1].note)
    check("the older firing comes last", entries[2].path == blue_old and entries[2].note == "first rim", str(entries))
    set_recipe_hero_photo(conn, blue_id, blue_old)
    deduped = photo_entries_for_recipe(conn, blue_id)
    check("a hero photo already in the list is not duplicated", len(deduped) == 3, str([e.path for e in deduped]))
    set_recipe_hero_photo(conn, blue_id, "")
    check("a glaze with no photos has an empty list", photo_entries_for_recipe(conn, plain_id) == [])

    print("== searching glazes and choosing thumbnails ==")
    all_glazes = list_glazes(conn)
    check("all saved glazes are listed", len(all_glazes) == 3, str([g.name for g in all_glazes]))
    by_id = {g.recipe_id: g for g in all_glazes}
    check("the uploaded photo supplies the thumbnail when no hero is set", by_id[blue_id].thumbnail_path == uploaded.path, by_id[blue_id].thumbnail_path)
    check("the glaze with a firing photo has a thumbnail", by_id[clear_id].thumbnail_path == clear_photo, by_id[clear_id].thumbnail_path)
    check("the glaze with no photo has no thumbnail", by_id[plain_id].thumbnail_path == "", by_id[plain_id].thumbnail_path)
    check("a search on the name finds the glaze", [g.recipe_id for g in list_glazes(conn, "Blue Ash")] == [blue_id])
    check("a search on a tag finds the glaze", [g.recipe_id for g in list_glazes(conn, "matte")] == [blue_id])
    check("a search on a material finds the glaze", [g.recipe_id for g in list_glazes(conn, "Custer")] == [blue_id])
    check("a search on the cone finds the glaze", [g.recipe_id for g in list_glazes(conn, "cone 10")] == [clear_id])
    check("all search words must match", list_glazes(conn, "Blue cone 10") == [])
    check("a search with no match returns nothing", list_glazes(conn, "zzzz") == [])
    set_recipe_hero_photo(conn, blue_id, blue_old)
    check(
        "the hero photo wins for the thumbnail when it exists",
        {g.recipe_id: g for g in list_glazes(conn)}[blue_id].thumbnail_path == blue_old,
    )
    set_recipe_hero_photo(conn, blue_id, "")

    print("== filtering glazes by firing, date and project ==")
    options = lookbook_filter_options(conn)
    check("the surface filter lists each firing surface", options.surfaces == ("Glossy", "Matte", "Satin"), str(options.surfaces))
    check("the defect filter lists each firing defect", options.defects == ("Crazing", "Pinholing"), str(options.defects))
    check("the project filter lists each project", options.projects == ((project_id, "Spring Tests"),), str(options.projects))
    check(
        "a surface filter finds glazes by firing surface",
        sorted(g.recipe_id for g in list_glazes(conn, surface="Matte")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, surface="Matte")]),
    )
    check(
        "a surface filter matches without regard to case",
        sorted(g.recipe_id for g in list_glazes(conn, surface="satin")) == [clear_id],
        str([g.recipe_id for g in list_glazes(conn, surface="satin")]),
    )
    check(
        "a defect filter finds glazes by firing defect",
        sorted(g.recipe_id for g in list_glazes(conn, defect="Pinholing")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, defect="Pinholing")]),
    )
    check(
        "a defect filter finds nothing for an unused defect",
        list_glazes(conn, defect="Shivering") == [],
    )
    check(
        "surface and defect filters combine on the same firing",
        sorted(g.recipe_id for g in list_glazes(conn, surface="Matte", defect="Crazing")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, surface="Matte", defect="Crazing")]),
    )
    check(
        "surface and defect filters do not combine across different firings",
        list_glazes(conn, surface="Glossy", defect="Crazing") == [],
        str([g.recipe_id for g in list_glazes(conn, surface="Glossy", defect="Crazing")]),
    )
    check(
        "a firing date range finds glazes fired in that range",
        sorted(g.recipe_id for g in list_glazes(conn, fired_from="2026-02-01", fired_to="2026-02-02")) == [blue_id, clear_id],
        str([g.recipe_id for g in list_glazes(conn, fired_from="2026-02-01", fired_to="2026-02-02")]),
    )
    check(
        "a firing date range includes both end dates",
        sorted(g.recipe_id for g in list_glazes(conn, fired_from="2026-02-01", fired_to="2026-02-01")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, fired_from="2026-02-01", fired_to="2026-02-01")]),
    )
    check(
        "a from date filter finds later firings",
        sorted(g.recipe_id for g in list_glazes(conn, fired_from="2026-02-02")) == [clear_id],
        str([g.recipe_id for g in list_glazes(conn, fired_from="2026-02-02")]),
    )
    check(
        "a to date filter finds earlier firings",
        sorted(g.recipe_id for g in list_glazes(conn, fired_to="2026-01-31")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, fired_to="2026-01-31")]),
    )
    check(
        "a firing date filter omits glazes with no firing in range",
        list_glazes(conn, fired_from="2026-03-01") == [],
        str([g.recipe_id for g in list_glazes(conn, fired_from="2026-03-01")]),
    )
    check(
        "a firing date range combines with surface and defect on the same firing",
        sorted(g.recipe_id for g in list_glazes(conn, surface="Glossy", defect="Pinholing", fired_from="2026-02-01", fired_to="2026-02-01")) == [blue_id]
        and list_glazes(conn, surface="Matte", defect="Crazing", fired_from="2026-02-01") == []
    )
    check(
        "a project filter finds that project's glazes",
        sorted(g.recipe_id for g in list_glazes(conn, project_id=project_id)) == [clear_id],
        str([g.recipe_id for g in list_glazes(conn, project_id=project_id)]),
    )
    check(
        "the unfiled project filter finds glazes with no project",
        sorted(g.recipe_id for g in list_glazes(conn, unfiled_only=True)) == [blue_id, plain_id],
        str([g.recipe_id for g in list_glazes(conn, unfiled_only=True)]),
    )
    check(
        "search matches a firing surface",
        sorted(g.recipe_id for g in list_glazes(conn, "Glossy")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, "Glossy")]),
    )
    check(
        "search matches a firing defect",
        sorted(g.recipe_id for g in list_glazes(conn, "Pinholing")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, "Pinholing")]),
    )
    check(
        "search matches firing notes",
        sorted(g.recipe_id for g in list_glazes(conn, "thick areas")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, "thick areas")]),
    )
    check(
        "search matches firing atmosphere",
        sorted(g.recipe_id for g in list_glazes(conn, "Reduction")) == [blue_id, clear_id],
        str([g.recipe_id for g in list_glazes(conn, "Reduction")]),
    )
    check(
        "search matches a firing date",
        sorted(g.recipe_id for g in list_glazes(conn, "2026-01-01")) == [blue_id],
        str([g.recipe_id for g in list_glazes(conn, "2026-01-01")]),
    )
    check(
        "search matches a project name",
        sorted(g.recipe_id for g in list_glazes(conn, "Spring Tests")) == [clear_id],
        str([g.recipe_id for g in list_glazes(conn, "Spring Tests")]),
    )

    print("== showing the firing that matched ==")
    unfiltered = {g.recipe_id: g for g in list_glazes(conn)}
    blue_latest = unfiltered[blue_id]
    check(
        "an unfiltered glaze shows its latest firing",
        not blue_latest.firing_match
        and len(blue_latest.firing_matches) == 1
        and blue_latest.firing_matches[0].date_fired == "2026-02-01"
        and blue_latest.firing_matches[0].surface_result == "Glossy"
        and blue_latest.firing_matches[0].defects == ("Pinholing",),
        str(blue_latest.firing_matches),
    )
    check(
        "a glaze with no firing shows no firing details",
        unfiltered[plain_id].firing_matches == ()
        and not unfiltered[plain_id].firing_match,
        str(unfiltered[plain_id]),
    )
    matte_blue = next(
        g for g in list_glazes(conn, surface="Matte") if g.recipe_id == blue_id
    )
    check(
        "a surface filter returns the firing that matched",
        matte_blue.firing_match
        and len(matte_blue.firing_matches) == 1
        and matte_blue.firing_matches[0].date_fired == "2026-01-01"
        and matte_blue.firing_matches[0].surface_result == "Matte"
        and matte_blue.firing_matches[0].defects == ("Crazing",)
        and "Rim crazed" in matte_blue.firing_matches[0].notes,
        str(matte_blue.firing_matches),
    )
    pinholed_blue = next(
        g for g in list_glazes(conn, "Pinholing") if g.recipe_id == blue_id
    )
    check(
        "a search returns the firing whose details matched",
        pinholed_blue.firing_match
        and len(pinholed_blue.firing_matches) == 1
        and pinholed_blue.firing_matches[0].date_fired == "2026-02-01"
        and pinholed_blue.firing_matches[0].surface_result == "Glossy"
        and pinholed_blue.firing_matches[0].defects == ("Pinholing",),
        str(pinholed_blue.firing_matches),
    )
    name_blue = next(
        g for g in list_glazes(conn, "Blue Ash") if g.recipe_id == blue_id
    )
    check(
        "a name-only search shows the latest firing",
        not name_blue.firing_match
        and name_blue.firing_matches[0].date_fired == "2026-02-01",
        str(name_blue.firing_matches),
    )
    mixed_blue = next(
        g for g in list_glazes(conn, "Pinholed", surface="Matte") if g.recipe_id == blue_id
    )
    check(
        "filter and search show both matching firings when different firings match each",
        mixed_blue.firing_match
        and [f.date_fired for f in mixed_blue.firing_matches]
        == ["2026-02-01", "2026-01-01"],
        str(mixed_blue.firing_matches),
    )
    spread_blue = next(
        g for g in list_glazes(conn, "Rim Pinholed", surface="Matte") if g.recipe_id == blue_id
    )
    check(
        "filter and a search spread across firings show both firings",
        spread_blue.firing_match
        and [f.date_fired for f in spread_blue.firing_matches]
        == ["2026-02-01", "2026-01-01"],
        str(spread_blue.firing_matches),
    )

    print("== cleanup, backup and archive see uploaded photos ==")
    referenced = referenced_photo_paths(conn)
    check("an uploaded photo is referenced", uploaded.path in referenced)
    check("an uploaded photo is not an orphan", uploaded.path not in orphan_photo_paths(conn, data))
    backup = create_backup(conn, db_path, keep=1)
    report = verify_backup(backup)
    check("a backup carrying an uploaded photo verifies", report.ok, str(report.problems))
    check("the uploaded photo counts as present in the backup", report.photo_count >= 4, str(report.photo_count))
    archive_path = workdir / "lookbook.zip"
    exported = export_archive(conn, db_path, archive_path)
    check("the archive counts the uploaded photo", exported.photos_written >= 4, str(exported.photos_written))
    check("the archive includes the uploaded photo row", exported.row_counts.get("recipe_photos") == 1, str(exported.row_counts))
    target_dir = workdir / "target"
    target_db = target_dir / "data.db"
    target = init_db(target_db)
    try:
        imported = import_archive(target, target_db, archive_path)
        check("the archive imports the uploaded photo row", imported.recipe_photos_added == 1, str(imported.recipe_photos_added))
        imported_recipe = target.execute(
            "SELECT id FROM recipes WHERE name LIKE 'Blue Ash Glaze%'"
        ).fetchone()
        imported_photo = target.execute(
            "SELECT photo_path, note FROM recipe_photos WHERE recipe_id = ?",
            (imported_recipe["id"],),
        ).fetchone() if imported_recipe else None
        check(
            "the imported note travels with the photo",
            imported_photo is not None and imported_photo["note"] == uploaded.note,
            str(dict(imported_photo) if imported_photo else None),
        )
        check(
            "the imported photo points at the new recipe folder",
            imported_photo is not None
            and imported_photo["photo_path"].startswith(f"recipe_files/{imported_recipe['id']}/"),
            str(imported_photo["photo_path"] if imported_photo else None),
        )
        check(
            "the imported uploaded photo file exists",
            imported_photo is not None and (target_dir / imported_photo["photo_path"]).is_file(),
        )
    finally:
        target.close()

    print("== undo keeps uploaded photos and older databases upgrade ==")
    point = record_undo_point(conn, "Lookbook undo probe")
    conn.execute("DELETE FROM recipe_photos WHERE id = ?", (uploaded.row_id,))
    conn.commit()
    restore_point(conn, point)
    restored = conn.execute(
        "SELECT note FROM recipe_photos WHERE id = ?", (uploaded.row_id,)
    ).fetchone()
    check(
        "an undo restores an uploaded photo row",
        restored is not None and restored["note"] == uploaded.note,
        str(restored),
    )
    old_path = workdir / "schema16.db"
    old = init_db(old_path)
    old_recipe = save_recipe(
        old, Recipe(id=None, name="Old glaze", target_cone="cone 6"), []
    )
    old.execute("DROP TABLE recipe_photos")
    old.execute("PRAGMA user_version = 16")
    old.commit()
    old.close()
    upgraded = get_connection(old_path)
    try:
        tables = {
            row["name"]
            for row in upgraded.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        check("opening a schema-16 database adds recipe_photos", "recipe_photos" in tables)
        check(
            "the upgraded database is stamped with the current schema",
            schema_version(upgraded) == SCHEMA_VERSION,
            str(schema_version(upgraded)),
        )
        old_row = upgraded.execute(
            "SELECT name FROM recipes WHERE id = ?", (old_recipe,)
        ).fetchone()
        check(
            "an existing recipe survives the upgrade",
            old_row is not None and old_row["name"] == "Old glaze",
            str(dict(old_row) if old_row else None),
        )
    finally:
        upgraded.close()

    print("== editing and removing uploaded photos in core ==")
    edit_conn = seeded_conn("glaze_lookbook_edit")
    try:
        edit_id = save_recipe(
            edit_conn,
            Recipe(id=None, name="Edit and remove glaze", target_cone="cone 6"),
            [],
        )
        edit_photo = add_photo(
            edit_conn,
            edit_id,
            make_image(workdir / "edit_photo.png", "#4499cc"),
            "Original note",
        )
        check(
            "an uploaded note can be changed",
            set_uploaded_note(edit_conn, edit_id, edit_photo.path, "  Edited note\nline two  "),
        )
        edited_entry = photo_entries_for_recipe(edit_conn, edit_id)[0]
        check(
            "the edited note is cleaned and appears in the photo list",
            edited_entry.note == "Edited note\nline two",
            edited_entry.note,
        )
        check(
            "editing a note on an unknown upload is refused",
            not set_uploaded_note(edit_conn, edit_id, "recipe_files/999/none.jpg", "x"),
        )
        check(
            "an uploaded photo can be set as the main photo",
            set_uploaded_main_photo(edit_conn, edit_id, edit_photo.path),
        )
        check(
            "the recipe stores the uploaded photo as its main photo",
            get_recipe(edit_conn, edit_id).hero_photo == edit_photo.path,
            get_recipe(edit_conn, edit_id).hero_photo,
        )
        edit_summary = next(
            g for g in list_glazes(edit_conn) if g.recipe_id == edit_id
        )
        check(
            "the Lookbook thumbnail uses the uploaded main photo",
            edit_summary.thumbnail_path == edit_photo.path,
            edit_summary.thumbnail_path,
        )
        check(
            "setting a missing upload as the main photo is refused",
            not set_uploaded_main_photo(
                edit_conn, edit_id, "recipe_files/999/none.jpg"
            ),
        )
        check(
            "a refused main photo change keeps the old main photo",
            get_recipe(edit_conn, edit_id).hero_photo == edit_photo.path,
            get_recipe(edit_conn, edit_id).hero_photo,
        )
        check(
            "removing an uploaded photo removes its row",
            remove_uploaded_photo(edit_conn, edit_id, edit_photo.path).removed,
        )
        check(
            "removing the main upload clears the recipe main photo",
            get_recipe(edit_conn, edit_id).hero_photo == "",
            get_recipe(edit_conn, edit_id).hero_photo,
        )
        check(
            "removing an uploaded photo deletes its file",
            not (data_dir(edit_conn) / edit_photo.path).exists(),
        )
        check(
            "removing the same uploaded photo again does nothing",
            not remove_uploaded_photo(edit_conn, edit_id, edit_photo.path).removed,
        )
        kept_photo = add_photo(
            edit_conn,
            edit_id,
            make_image(workdir / "kept_photo.png", "#cc9944"),
            "Firing photo too",
        )
        add_firing_test(
            edit_conn,
            FiringTest(
                id=None,
                recipe_id=edit_id,
                date_fired="2026-03-01",
                photo_paths=[kept_photo.path],
            ),
        )
        set_recipe_hero_photo(edit_conn, edit_id, kept_photo.path)
        kept = remove_uploaded_photo(edit_conn, edit_id, kept_photo.path)
        check(
            "removing the main upload clears the setting and keeps a file another record uses",
            kept.removed
            and kept.kept_in_use
            and (data_dir(edit_conn) / kept_photo.path).is_file()
            and get_recipe(edit_conn, edit_id).hero_photo == "",
            f"{kept} / {get_recipe(edit_conn, edit_id).hero_photo!r}",
        )
        error_photo = add_photo(
            edit_conn,
            edit_id,
            make_image(workdir / "cleanup_error.png", "#55aa77"),
            "Cleanup error",
        )
        with patch(
            "core.photo_store.referenced_photo_paths",
            side_effect=sqlite3.OperationalError("cleanup read failed"),
        ):
            cleanup_error = remove_uploaded_photo(
                edit_conn, edit_id, error_photo.path
            )
        check(
            "a cleanup error still reports the row removed",
            cleanup_error.removed
            and not cleanup_error.file_deleted
            and (data_dir(edit_conn) / error_photo.path).is_file(),
            str(cleanup_error),
        )
    finally:
        edit_conn.close()

    print("== the Lookbook screen ==")
    screen = GlazeLookbookScreen(conn)
    screen.resize(760, 760)
    screen.show()
    app.processEvents()
    edit_requests: list[int] = []
    hero_requests: list[int] = []
    screen.recipeOpenRequested.connect(edit_requests.append)
    screen.heroPhotoChanged.connect(hero_requests.append)
    try:
        check("the screen lists every glaze", screen.glaze_list.count() == 3, str(screen.glaze_list.count()))
        check("no glaze starts selected", screen.glaze_list.currentRow() == -1, str(screen.glaze_list.currentRow()))
        check("upload is disabled before a glaze is selected", not screen.upload_btn.isEnabled())
        check("edit recipe is disabled before a glaze is selected", not screen.edit_recipe_btn.isEnabled())
        check("setting a main photo is disabled before a glaze is selected", not screen.set_main_photo_btn.isEnabled())
        check("clearing a main photo is disabled before a glaze is selected", not screen.clear_main_photo_btn.isEnabled())
        check("note editing is disabled before a glaze is selected", not screen.edit_note_btn.isEnabled())
        check("removing a photo is disabled before a glaze is selected", not screen.remove_photo_btn.isEnabled())
        check("the detail area starts with a prompt", screen.recipe_title.text() == "Select a glaze", screen.recipe_title.text())

        blue_item = list_item_by_recipe(screen.glaze_list, blue_id)
        clear_item = list_item_by_recipe(screen.glaze_list, clear_id)
        plain_item = list_item_by_recipe(screen.glaze_list, plain_id)
        check("a glaze with a photo shows a thumbnail icon", blue_item is not None and not blue_item.icon().isNull())
        check("a glaze with a firing photo shows a thumbnail icon", clear_item is not None and not clear_item.icon().isNull())
        check("a glaze with no photo has no thumbnail icon", plain_item is not None and plain_item.icon().isNull())
        check("the name is next to the thumbnail", blue_item is not None and blue_item.text().startswith("Blue Ash Glaze"))
        check(
            "the list shows firing details for each glaze",
            blue_item is not None
            and "2026-02-01" in blue_item.text()
            and "Glossy" in blue_item.text()
            and "Pinholing" in blue_item.text()
            and plain_item is not None
            and "No firings recorded" in plain_item.text(),
            blue_item.text() if blue_item else "",
        )

        screen.search_edit.setText("clear")
        screen.find_btn.click()
        check("Find filters the glaze list", screen.glaze_list.count() == 1 and screen.glaze_list.item(0).text().startswith("Clear Cool"), str(screen.glaze_list.count()))
        screen.search_edit.setText("")
        screen.find_btn.click()
        check("clearing the search lists every glaze again", screen.glaze_list.count() == 3, str(screen.glaze_list.count()))

        check(
            "the surface filter lists firing surfaces",
            screen.surface_combo.findData("Matte") >= 0 and screen.surface_combo.findData("Satin") >= 0,
            str([screen.surface_combo.itemText(i) for i in range(screen.surface_combo.count())]),
        )
        check(
            "the defect filter lists firing defects",
            screen.defect_combo.findData("Crazing") >= 0 and screen.defect_combo.findData("Pinholing") >= 0,
            str([screen.defect_combo.itemText(i) for i in range(screen.defect_combo.count())]),
        )
        check(
            "the project filter lists projects and unfiled glazes",
            screen.project_combo.findData(project_id) >= 0 and screen.project_combo.findData("unfiled") >= 0,
            str([screen.project_combo.itemText(i) for i in range(screen.project_combo.count())]),
        )
        screen.surface_combo.setCurrentIndex(screen.surface_combo.findData("Matte"))
        app.processEvents()
        screen.refresh()
        app.processEvents()
        check(
            "the surface filter shows glazes with that surface and survives a refresh",
            screen.surface_combo.currentData() == "Matte"
            and listed_recipe_ids(screen.glaze_list) == {blue_id},
            f"{screen.surface_combo.currentData()!r} / {listed_recipe_ids(screen.glaze_list)}",
        )
        filtered_blue_item = list_item_by_recipe(screen.glaze_list, blue_id)
        check(
            "the list shows the firing that matched the surface filter",
            filtered_blue_item is not None
            and "2026-01-01" in filtered_blue_item.text()
            and "Matte" in filtered_blue_item.text()
            and "Crazing" in filtered_blue_item.text(),
            filtered_blue_item.text() if filtered_blue_item else "",
        )
        screen.defect_combo.setCurrentIndex(screen.defect_combo.findData("Crazing"))
        app.processEvents()
        check(
            "surface and defect filters combine on the same firing",
            listed_recipe_ids(screen.glaze_list) == {blue_id},
            str(listed_recipe_ids(screen.glaze_list)),
        )
        screen.surface_combo.setCurrentIndex(screen.surface_combo.findData("Glossy"))
        app.processEvents()
        check(
            "surface and defect filters on different firings show no glaze",
            screen.glaze_list.count() == 0
            and screen.count_label.text() == "No glazes match these filters.",
            f"{screen.glaze_list.count()} / {screen.count_label.text()}",
        )
        screen.clear_filters_btn.click()
        app.processEvents()
        check(
            "Clear filters resets the search and filter choices",
            screen.glaze_list.count() == 3
            and screen.surface_combo.currentIndex() == 0
            and screen.defect_combo.currentIndex() == 0
            and screen.project_combo.currentIndex() == 0
            and screen.search_edit.text() == "",
            f"{screen.glaze_list.count()} / {screen.surface_combo.currentIndex()} / {screen.search_edit.text()!r}",
        )
        screen.defect_combo.setCurrentIndex(screen.defect_combo.findData("Pinholing"))
        app.processEvents()
        check("the defect filter finds glazes with that defect", listed_recipe_ids(screen.glaze_list) == {blue_id}, str(listed_recipe_ids(screen.glaze_list)))
        screen.clear_filters_btn.click()
        app.processEvents()

        screen.fired_from_edit.setText("2026-01-01")
        screen.fired_to_edit.setText("2026-01-31")
        screen.fired_from_edit.setFocus()
        QTest.keyClick(screen.fired_from_edit, Qt.Key.Key_Return)
        app.processEvents()
        check(
            "Enter in a firing date box shows glazes fired in that range",
            listed_recipe_ids(screen.glaze_list) == {blue_id},
            str(listed_recipe_ids(screen.glaze_list)),
        )
        screen.fired_from_edit.setText("2026-02-01")
        screen.fired_to_edit.setText("2026-02-02")
        screen.fired_from_edit.editingFinished.emit()
        app.processEvents()
        check(
            "the firing date range includes both end dates",
            listed_recipe_ids(screen.glaze_list) == {blue_id, clear_id},
            str(listed_recipe_ids(screen.glaze_list)),
        )
        screen.fired_from_edit.setText("2026-13-01")
        screen.fired_from_edit.editingFinished.emit()
        app.processEvents()
        check(
            "an invalid firing date explains the date format",
            screen.glaze_list.count() == 0
            and screen.count_label.text() == "Use YYYY-MM-DD for firing dates.",
            f"{screen.glaze_list.count()} / {screen.count_label.text()}",
        )
        screen.clear_filters_btn.click()
        app.processEvents()
        screen.fired_from_edit.setText("2026-03-01")
        screen.fired_to_edit.setText("2026-02-01")
        screen.fired_from_edit.editingFinished.emit()
        app.processEvents()
        check(
            "a reversed firing date range explains the date order",
            screen.glaze_list.count() == 0
            and screen.count_label.text() == "The firing From date is after the To date.",
            f"{screen.glaze_list.count()} / {screen.count_label.text()}",
        )
        screen.clear_filters_btn.click()
        app.processEvents()

        screen.project_combo.setCurrentIndex(screen.project_combo.findData(project_id))
        app.processEvents()
        check("the project filter shows the project's glazes", listed_recipe_ids(screen.glaze_list) == {clear_id}, str(listed_recipe_ids(screen.glaze_list)))
        screen.project_combo.setCurrentIndex(screen.project_combo.findData("unfiled"))
        app.processEvents()
        check(
            "the project filter can show unfiled glazes",
            listed_recipe_ids(screen.glaze_list) == {blue_id, plain_id},
            str(listed_recipe_ids(screen.glaze_list)),
        )
        screen.clear_filters_btn.click()
        app.processEvents()
        screen.search_edit.setText("Pinholed")
        app.processEvents()
        check("Lookbook search finds firing notes", listed_recipe_ids(screen.glaze_list) == {blue_id}, str(listed_recipe_ids(screen.glaze_list)))
        pinholed_item = list_item_by_recipe(screen.glaze_list, blue_id)
        check(
            "the list shows the firing that matched the search",
            pinholed_item is not None
            and "2026-02-01" in pinholed_item.text()
            and "Glossy" in pinholed_item.text()
            and "Pinholing" in pinholed_item.text(),
            pinholed_item.text() if pinholed_item else "",
        )
        screen.search_edit.setText("Spring Tests")
        app.processEvents()
        check("Lookbook search finds a project name", listed_recipe_ids(screen.glaze_list) == {clear_id}, str(listed_recipe_ids(screen.glaze_list)))
        screen.clear_filters_btn.click()
        app.processEvents()
        check(
            "Clear filters shows every glaze and clears the selection",
            screen.glaze_list.count() == 3 and screen.glaze_list.currentRow() == -1,
            f"{screen.glaze_list.count()} / {screen.glaze_list.currentRow()}",
        )

        for label, widget in (
            ("search", screen.search_edit),
            ("Find", screen.find_btn),
            ("surface filter", screen.surface_combo),
            ("defect filter", screen.defect_combo),
            ("fired from date", screen.fired_from_edit),
            ("fired to date", screen.fired_to_edit),
            ("project filter", screen.project_combo),
            ("Clear filters", screen.clear_filters_btn),
            ("glaze list", screen.glaze_list),
            ("recipe", screen.recipe_box),
            ("firing details", screen.firing_details),
            ("photo list", screen.photo_list),
            ("photo note", screen.note_box),
            ("Previous photo", screen.prev_btn),
            ("Next photo", screen.next_btn),
            ("Upload photo", screen.upload_btn),
            ("Edit recipe", screen.edit_recipe_btn),
            ("main photo status", screen.main_photo_label),
            ("Use as main photo", screen.set_main_photo_btn),
            ("Clear main photo", screen.clear_main_photo_btn),
            ("Edit note", screen.edit_note_btn),
            ("Remove photo", screen.remove_photo_btn),
        ):
            check(f"the {label} control announces a name", bool((widget.accessibleName() or "").strip()), widget.accessibleName())

        blue_item = list_item_by_recipe(screen.glaze_list, blue_id)
        screen.glaze_list.setCurrentItem(blue_item)
        app.processEvents()
        check("selecting a glaze opens its recipe", screen.recipe_title.text() == "Blue Ash Glaze", screen.recipe_title.text())
        check("the recipe shows its materials", "Custer Feldspar" in screen.recipe_box.toPlainText() and "Silica" in screen.recipe_box.toPlainText(), screen.recipe_box.toPlainText())
        check("the recipe shows its saved notes", "A test glaze from the book." in screen.recipe_box.toPlainText(), screen.recipe_box.toPlainText())
        check("the glaze's photos are listed", screen.photo_list.count() == 3, str(screen.photo_list.count()))
        check("the photo counter names the position", screen.photo_counter.text() == "Photo 1 of 3", screen.photo_counter.text())
        check("the first photo's note is shown under it", screen.note_box.toPlainText() == uploaded.note, screen.note_box.toPlainText())
        check("the first photo is loaded", not screen.image_label.pixmap().isNull())
        check("an uploaded photo can have its note edited", screen.edit_note_btn.isEnabled())
        check("an uploaded photo can be removed", screen.remove_photo_btn.isEnabled())
        check("edit recipe is enabled for the selected glaze", screen.edit_recipe_btn.isEnabled())
        check(
            "the detail view shows the latest firing",
            "Latest firing" in screen.firing_details.text()
            and "2026-02-01" in screen.firing_details.text()
            and "Glossy" in screen.firing_details.text()
            and "Pinholing" in screen.firing_details.text(),
            screen.firing_details.text(),
        )
        screen.search_edit.setText("Crazing")
        app.processEvents()
        check(
            "the detail view shows the firing that matched the search",
            "Matching firing" in screen.firing_details.text()
            and "2026-01-01" in screen.firing_details.text()
            and "Matte" in screen.firing_details.text()
            and "Crazing" in screen.firing_details.text(),
            screen.firing_details.text(),
        )
        screen.search_edit.setText("")
        app.processEvents()
        check(
            "clearing the search shows the latest firing again",
            "Latest firing" in screen.firing_details.text()
            and "2026-02-01" in screen.firing_details.text(),
            screen.firing_details.text(),
        )
        screen.edit_recipe_btn.click()
        check("edit recipe asks the main window to open the selected glaze", edit_requests == [blue_id], str(edit_requests))
        check("a glaze with no main photo says so", screen.main_photo_label.text() == "No main photo.", screen.main_photo_label.text())
        check("an uploaded photo can be set as the main photo", screen.set_main_photo_btn.isEnabled())
        check("clearing is disabled while no main photo is set", not screen.clear_main_photo_btn.isEnabled())
        screen.set_main_photo_btn.click()
        app.processEvents()
        check(
            "setting the main photo saves it and tells the window",
            get_recipe(conn, blue_id).hero_photo == uploaded.path
            and hero_requests == [blue_id]
            and screen.main_photo_label.text() == "This photo is the main photo."
            and screen.clear_main_photo_btn.isEnabled()
            and not screen.set_main_photo_btn.isEnabled(),
            f"{get_recipe(conn, blue_id).hero_photo} / {hero_requests} / {screen.main_photo_label.text()}",
        )

        screen.photo_list.setCurrentRow(1)
        app.processEvents()
        check("choosing photo 2 changes the counter", screen.photo_counter.text() == "Photo 2 of 3", screen.photo_counter.text())
        check("choosing photo 2 changes the note", screen.note_box.toPlainText() == "crazing close-up", screen.note_box.toPlainText())
        check("a firing photo cannot have its note edited here", not screen.edit_note_btn.isEnabled())
        check("a firing photo cannot be removed here", not screen.remove_photo_btn.isEnabled())
        check(
            "a firing photo cannot be chosen as the main photo",
            not screen.set_main_photo_btn.isEnabled()
            and screen.main_photo_label.text() == "Another photo is the main photo.",
            screen.main_photo_label.text(),
        )
        screen.clear_main_photo_btn.click()
        app.processEvents()
        check(
            "clearing the main photo removes the setting and tells the window",
            get_recipe(conn, blue_id).hero_photo == ""
            and hero_requests == [blue_id, blue_id]
            and screen.main_photo_label.text() == "No main photo."
            and not screen.clear_main_photo_btn.isEnabled(),
            f"{get_recipe(conn, blue_id).hero_photo!r} / {hero_requests} / {screen.main_photo_label.text()}",
        )
        screen.photo_list.setCurrentRow(2)
        app.processEvents()
        check("choosing photo 3 changes the note", screen.note_box.toPlainText() == "first rim", screen.note_box.toPlainText())
        check("an older firing photo also keeps editing off", not screen.edit_note_btn.isEnabled())
        screen.next_btn.click()
        app.processEvents()
        check("Next wraps to the first photo", screen.photo_counter.text() == "Photo 1 of 3" and screen.note_box.toPlainText() == uploaded.note, screen.note_box.toPlainText())
        screen.prev_btn.click()
        app.processEvents()
        check("Previous wraps to the last photo", screen.photo_counter.text() == "Photo 3 of 3" and screen.note_box.toPlainText() == "first rim", screen.note_box.toPlainText())

        plain_item = list_item_by_recipe(screen.glaze_list, plain_id)
        screen.glaze_list.setCurrentItem(plain_item)
        app.processEvents()
        check("a glaze with no photos says so", "No photos saved" in screen.image_label.text(), screen.image_label.text())
        check(
            "a glaze with no firing says so in the detail view",
            screen.firing_details.text() == "No firings recorded for this glaze.",
            screen.firing_details.text(),
        )
        check("its note box says there is no photo", screen.note_box.toPlainText() == "No photo to show a note for.", screen.note_box.toPlainText())
        check("upload is enabled for the selected glaze", screen.upload_btn.isEnabled())
        check("note editing is disabled with no photo", not screen.edit_note_btn.isEnabled())
        check("photo removal is disabled with no photo", not screen.remove_photo_btn.isEnabled())
        check(
            "main photo controls are off with no photo",
            screen.main_photo_label.text() == "No main photo."
            and not screen.set_main_photo_btn.isEnabled()
            and not screen.clear_main_photo_btn.isEnabled(),
            screen.main_photo_label.text(),
        )

        print("== uploading a photo with a note ==")
        first_upload = make_image(workdir / "phone_photo.png", "#33aaaa")
        count_before = conn.execute("SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)).fetchone()[0]
        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=(str(first_upload), ""),
        ), patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("  Fresh upload note  ", True),
        ):
            screen.upload_btn.click()
        app.processEvents()
        count_after = conn.execute("SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)).fetchone()[0]
        check("uploading stores one photo row", count_after == count_before + 1, f"{count_before} -> {count_after}")
        check("the new photo is selected", screen.photo_list.count() == 1 and screen.photo_counter.text() == "Photo 1 of 1", screen.photo_counter.text())
        check("the note typed during upload is shown", screen.note_box.toPlainText() == "Fresh upload note", screen.note_box.toPlainText())
        check("the uploaded photo is loaded on screen", not screen.image_label.pixmap().isNull())
        check(
            "a newly uploaded photo can become the main photo",
            screen.set_main_photo_btn.isEnabled()
            and not screen.clear_main_photo_btn.isEnabled()
            and screen.main_photo_label.text() == "No main photo.",
            f"{screen.set_main_photo_btn.isEnabled()} / {screen.clear_main_photo_btn.isEnabled()} / {screen.main_photo_label.text()}",
        )
        plain_item = list_item_by_recipe(screen.glaze_list, plain_id)
        check("the glaze now has a thumbnail in the list", plain_item is not None and not plain_item.icon().isNull())

        bad_upload = workdir / "bad_upload.jpg"
        bad_upload.write_bytes(b"not an image")
        bad_rows_before = conn.execute(
            "SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)
        ).fetchone()[0]
        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=(str(bad_upload), ""),
        ), patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText"
        ) as bad_note_dialog, patch(
            "ui.glaze_lookbook_screen.report_write_failure"
        ) as bad_report:
            screen.upload_btn.click()
        app.processEvents()
        check("an unreadable upload shows a failure", bad_report.called)
        check("an unreadable upload does not ask for a note", not bad_note_dialog.called)
        check(
            "an unreadable upload stores no row",
            conn.execute(
                "SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)
            ).fetchone()[0]
            == bad_rows_before,
        )

        second_upload = make_image(workdir / "second_photo.png", "#aa33aa")
        count_before = conn.execute("SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)).fetchone()[0]
        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=(str(second_upload), ""),
        ), patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("should not save", False),
        ):
            screen.upload_btn.click()
        app.processEvents()
        count_after = conn.execute("SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)).fetchone()[0]
        check("cancelling the note box cancels the upload", count_after == count_before, f"{count_before} -> {count_after}")
        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=("", ""),
        ):
            screen.upload_btn.click()
        check("cancelling the file picker uploads nothing", conn.execute("SELECT COUNT(*) FROM recipe_photos WHERE recipe_id = ?", (plain_id,)).fetchone()[0] == count_before)

        third_upload = make_image(workdir / "third_photo.png", "#999933")
        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=(str(third_upload), ""),
        ), patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("", True),
        ):
            screen.upload_btn.click()
        app.processEvents()
        check("a photo can be uploaded with no note", screen.photo_list.count() == 2 and screen.note_box.toPlainText() == "No note for this photo.", screen.note_box.toPlainText())
        check("the first upload's note stays with its photo", screen.photo_list.item(1).toolTip() == "Fresh upload note", screen.photo_list.item(1).toolTip())

        print("== editing and removing uploaded photos ==")
        screen.photo_list.setCurrentRow(1)
        app.processEvents()
        check("the uploaded photo shows its own note", screen.note_box.toPlainText() == "Fresh upload note", screen.note_box.toPlainText())
        check("the upload's edit button is enabled", screen.edit_note_btn.isEnabled())
        with patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("ignored text", False),
        ):
            screen.edit_note_btn.click()
        app.processEvents()
        check("cancelling note editing keeps the old note", screen.note_box.toPlainText() == "Fresh upload note", screen.note_box.toPlainText())
        with patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("  Edited upload note\nSecond line  ", True),
        ):
            screen.edit_note_btn.click()
        app.processEvents()
        check("editing a note shows the new note", screen.note_box.toPlainText() == "Edited upload note\nSecond line", screen.note_box.toPlainText())
        stored_note = conn.execute(
            "SELECT note FROM recipe_photos WHERE recipe_id = ? AND id = "
            "(SELECT MIN(id) FROM recipe_photos WHERE recipe_id = ?)",
            (plain_id, plain_id),
        ).fetchone()["note"]
        check("editing a note saves it to the database", stored_note == "Edited upload note\nSecond line", stored_note)
        check("the photo strip shows the edited note", screen.photo_list.item(1).toolTip() == "Edited upload note\nSecond line", screen.photo_list.item(1).toolTip())

        screen.photo_list.setCurrentRow(0)
        app.processEvents()
        check("the newest upload has no note", screen.note_box.toPlainText() == "No note for this photo.", screen.note_box.toPlainText())
        newest = conn.execute(
            "SELECT photo_path FROM recipe_photos WHERE recipe_id = ? ORDER BY id DESC LIMIT 1",
            (plain_id,),
        ).fetchone()
        newest_file = data / newest["photo_path"]
        check("the newest upload file exists before removal", newest_file.is_file())
        with patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ) as confirm_no:
            screen.remove_photo_btn.click()
        app.processEvents()
        check("removing asks for confirmation", confirm_no.called)
        check("answering No keeps the photo row", screen.photo_list.count() == 2, str(screen.photo_list.count()))
        check("answering No keeps the photo file", newest_file.is_file())
        with patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            screen.remove_photo_btn.click()
        app.processEvents()
        check("answering Yes removes the photo row", screen.photo_list.count() == 1 and screen.photo_counter.text() == "Photo 1 of 1", screen.photo_counter.text())
        check("answering Yes deletes the photo file", not newest_file.exists())
        check("the next photo's note shows after removal", screen.note_box.toPlainText() == "Edited upload note\nSecond line", screen.note_box.toPlainText())
        check("the remaining upload is still editable", screen.edit_note_btn.isEnabled() and screen.remove_photo_btn.isEnabled())

        for upload_name, upload_note in (
            ("middle_photo.png", "Second upload note"),
            ("last_photo.png", "Third upload note"),
        ):
            with patch(
                "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
                return_value=(str(make_image(workdir / upload_name, "#668844")), ""),
            ), patch(
                "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
                return_value=(upload_note, True),
            ):
                screen.upload_btn.click()
            app.processEvents()
        check("three uploads are listed before the middle removal", screen.photo_list.count() == 3, str(screen.photo_list.count()))
        screen.photo_list.setCurrentRow(1)
        app.processEvents()
        with patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            screen.remove_photo_btn.click()
        app.processEvents()
        check("removing a middle photo moves to the next photo", screen.photo_counter.text() == "Photo 2 of 2" and screen.note_box.toPlainText() == "Edited upload note\nSecond line", screen.photo_counter.text() + " / " + screen.note_box.toPlainText())

        with patch(
            "ui.glaze_lookbook_screen.QFileDialog.getOpenFileName",
            return_value=(str(make_image(workdir / "fourth_photo.png", "#884466")), ""),
        ), patch(
            "ui.glaze_lookbook_screen.QInputDialog.getMultiLineText",
            return_value=("Fourth upload note", True),
        ):
            screen.upload_btn.click()
        app.processEvents()
        screen.photo_list.setCurrentRow(2)
        app.processEvents()
        with patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            screen.remove_photo_btn.click()
        app.processEvents()
        check("removing the last photo moves to the previous photo", screen.photo_counter.text() == "Photo 2 of 2" and screen.note_box.toPlainText() == "Third upload note", screen.photo_counter.text() + " / " + screen.note_box.toPlainText())

        screen.photo_list.setCurrentRow(0)
        app.processEvents()
        with patch(
            "ui.glaze_lookbook_screen.remove_uploaded_photo",
            return_value=PhotoRemoval(True, False, True),
        ), patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ), patch(
            "ui.glaze_lookbook_screen.QMessageBox.information"
        ) as kept_info:
            screen.remove_photo_btn.click()
        app.processEvents()
        check("a file kept for another record explains why", kept_info.called)
        with patch(
            "ui.glaze_lookbook_screen.remove_uploaded_photo",
            return_value=PhotoRemoval(True, False, False),
        ), patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ), patch(
            "ui.glaze_lookbook_screen.QMessageBox.warning"
        ) as delete_warning:
            screen.remove_photo_btn.click()
        app.processEvents()
        check("a file that cannot be deleted shows a warning", delete_warning.called)

        screen.photo_list.setCurrentRow(0)
        app.processEvents()
        vanished_path = screen.photo_list.item(0).data(Qt.ItemDataRole.UserRole)
        vanished_file = data / vanished_path
        saved_bytes = vanished_file.read_bytes()
        vanished_file.unlink()
        with patch(
            "ui.glaze_lookbook_screen.report_write_failure"
        ) as missing_main_report:
            screen.set_main_photo_btn.click()
        app.processEvents()
        check(
            "setting a main photo whose file vanished shows a failure",
            missing_main_report.called and get_recipe(conn, plain_id).hero_photo == "",
            f"{missing_main_report.called} / {get_recipe(conn, plain_id).hero_photo!r}",
        )
        vanished_file.write_bytes(saved_bytes)
        screen.refresh()
        app.processEvents()

        missing_path = screen.photo_list.item(1).data(Qt.ItemDataRole.UserRole)
        missing_file = data / missing_path
        missing_bytes = missing_file.read_bytes()
        missing_file.unlink()
        screen.photo_list.setCurrentRow(1)
        app.processEvents()
        check(
            "an uploaded photo with a missing file cannot be set as main photo",
            not screen.set_main_photo_btn.isEnabled(),
        )
        missing_file.write_bytes(missing_bytes)

        screen.photo_list.setCurrentRow(0)
        app.processEvents()
        screen.set_main_photo_btn.click()
        app.processEvents()
        main_path = get_recipe(conn, plain_id).hero_photo
        main_file = data / main_path
        hero_before = len(hero_requests)
        with patch(
            "ui.glaze_lookbook_screen.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as main_confirm:
            screen.remove_photo_btn.click()
        app.processEvents()
        check(
            "removing the main upload warns that the main photo clears",
            main_confirm.called and "main photo" in str(main_confirm.call_args),
            str(main_confirm.call_args),
        )
        check(
            "removing the main upload clears the main photo and deletes the file",
            get_recipe(conn, plain_id).hero_photo == ""
            and not main_file.exists()
            and screen.main_photo_label.text() == "No main photo.",
            f"{get_recipe(conn, plain_id).hero_photo!r} / {main_file.exists()} / {screen.main_photo_label.text()}",
        )
        check(
            "removing the main upload tells the window the main photo changed",
            len(hero_requests) == hero_before + 1 and hero_requests[-1] == plain_id,
            str(hero_requests),
        )
    finally:
        screen.close()
        screen.deleteLater()

    print("== the tab is wired into the main window ==")
    settings = AppSettings(
        QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
    )
    window = MainWindow(db_path, settings=settings)
    try:
        labels = [window.side_tabs.tabText(i) for i in range(window.side_tabs.count())]
        check("the main window has a Glaze Lookbook tab", "Glaze Lookbook" in labels, str(labels))
        check(
            "the Glaze Lookbook keeps its saved tab position",
            "Glaze Lookbook" in labels and labels.index("Glaze Lookbook") == 11,
            str(labels),
        )

        lookbook_item = list_item_by_recipe(window.glaze_lookbook_screen.glaze_list, plain_id)
        check("the main window's Lookbook lists the plain glaze", lookbook_item is not None)
        window.glaze_lookbook_screen.glaze_list.setCurrentItem(lookbook_item)
        app.processEvents()
        window.glaze_lookbook_screen.edit_recipe_btn.click()
        app.processEvents()
        check(
            "Edit recipe opens the selected glaze in the main editor",
            window.current_recipe_id == plain_id
            and window.editor.name_edit.text() == "Plain Test",
            f"{window.current_recipe_id} / {window.editor.name_edit.text()}",
        )
        window.open_recipe_by_id(clear_id)
        window.recipe_search.setText("zzzz-no-match")
        check("the sidebar search hides every glaze", window.recipe_list.count() == 0, str(window.recipe_list.count()))
        window.glaze_lookbook_screen.glaze_list.setCurrentItem(lookbook_item)
        app.processEvents()
        window.glaze_lookbook_screen.edit_recipe_btn.click()
        app.processEvents()
        check(
            "Edit recipe clears a sidebar search that hides the glaze",
            window.recipe_search.text() == ""
            and window.current_recipe_id == plain_id
            and window.recipe_list.count() == 3,
            f"{window.recipe_search.text()!r} / {window.current_recipe_id} / {window.recipe_list.count()}",
        )

        window.open_recipe_by_id(clear_id)
        window.editor.name_edit.setText("Changed clear")
        window.recipe_search.setText("zzzz-no-match")
        window.glaze_lookbook_screen.glaze_list.setCurrentItem(lookbook_item)
        app.processEvents()
        with patch(
            "ui.main_window.ask_unsaved_changes",
            return_value=main_window_module.UNSAVED_CANCEL,
        ):
            window.glaze_lookbook_screen.edit_recipe_btn.click()
        app.processEvents()
        check(
            "cancelling Edit recipe keeps the recipe and the sidebar search",
            window.current_recipe_id == clear_id
            and window.editor.name_edit.text() == "Changed clear"
            and window.recipe_search.text() == "zzzz-no-match"
            and window.recipe_list.count() == 0,
            f"{window.current_recipe_id} / {window.editor.name_edit.text()!r} / {window.recipe_search.text()!r} / {window.recipe_list.count()}",
        )
        with patch(
            "ui.main_window.ask_unsaved_changes",
            return_value=main_window_module.UNSAVED_DISCARD,
        ):
            window.glaze_lookbook_screen.edit_recipe_btn.click()
        app.processEvents()
        check(
            "discarding changes opens the glaze and clears the sidebar search",
            window.current_recipe_id == plain_id
            and window.editor.name_edit.text() == "Plain Test"
            and window.recipe_search.text() == "",
            f"{window.current_recipe_id} / {window.editor.name_edit.text()!r} / {window.recipe_search.text()!r}",
        )

        project_id = add_project(window.conn, "Lookbook filter project")
        set_recipe_project(window.conn, clear_id, project_id)
        window._on_projects_changed()
        app.processEvents()
        check(
            "a project change refreshes the Lookbook project filter",
            window.glaze_lookbook_screen.project_combo.findData(project_id) >= 0,
            str([window.glaze_lookbook_screen.project_combo.itemText(i) for i in range(window.glaze_lookbook_screen.project_combo.count())]),
        )
        window.project_filter.setCurrentIndex(window.project_filter.findData(project_id))
        app.processEvents()
        window.open_recipe_by_id(clear_id)
        check(
            "the project filter hides other glazes from the sidebar",
            window.recipe_list.count() == 1 and window.current_recipe_id == clear_id,
            f"{window.recipe_list.count()} / {window.current_recipe_id}",
        )
        lookbook_item = list_item_by_recipe(window.glaze_lookbook_screen.glaze_list, plain_id)
        window.glaze_lookbook_screen.glaze_list.setCurrentItem(lookbook_item)
        app.processEvents()
        window.glaze_lookbook_screen.edit_recipe_btn.click()
        app.processEvents()
        check(
            "Edit recipe clears a project filter that hides the glaze",
            window.project_filter.currentData() == "all"
            and window.current_recipe_id == plain_id
            and window.recipe_list.count() == 3,
            f"{window.project_filter.currentData()!r} / {window.current_recipe_id} / {window.recipe_list.count()}",
        )

        main_item = list_item_by_recipe(window.glaze_lookbook_screen.glaze_list, plain_id)
        window.glaze_lookbook_screen.glaze_list.setCurrentItem(main_item)
        window.glaze_lookbook_screen.photo_list.setCurrentRow(0)
        app.processEvents()
        plain_sidebar = window._find_recipe_item(plain_id)
        check(
            "the plain glaze has no sidebar icon before a main photo",
            plain_sidebar is not None and plain_sidebar.icon().isNull(),
        )
        window.glaze_lookbook_screen.set_main_photo_btn.click()
        app.processEvents()
        plain_sidebar = window._find_recipe_item(plain_id)
        check(
            "setting a main photo updates the recipe and the sidebar icon",
            get_recipe(window.conn, plain_id).hero_photo.startswith(
                f"recipe_files/{plain_id}/"
            )
            and plain_sidebar is not None
            and not plain_sidebar.icon().isNull()
            and "Recipe photo updated" in window.statusBar().currentMessage(),
            f"{get_recipe(window.conn, plain_id).hero_photo!r} / {window.statusBar().currentMessage()!r}",
        )
        window.glaze_lookbook_screen.clear_main_photo_btn.click()
        app.processEvents()
        plain_sidebar = window._find_recipe_item(plain_id)
        check(
            "clearing the main photo clears the recipe and the sidebar icon",
            get_recipe(window.conn, plain_id).hero_photo == ""
            and plain_sidebar is not None
            and plain_sidebar.icon().isNull(),
            get_recipe(window.conn, plain_id).hero_photo,
        )

        calls: list[str] = []
        original = window.glaze_lookbook_screen.refresh
        window.glaze_lookbook_screen.refresh = lambda *_a: calls.append("refresh")
        try:
            window.firing_history_panel.firingTestsChanged.emit()
            check("a firing change refreshes the Lookbook", calls.count("refresh") == 1, str(calls))
            window._refresh_library_views()
            check("a library refresh refreshes the Lookbook", calls.count("refresh") == 2, str(calls))
        finally:
            window.glaze_lookbook_screen.refresh = original
    finally:
        window.close()
        window.conn.close()

    check("the schema version covers recipe photos", SCHEMA_VERSION >= 17, str(SCHEMA_VERSION))
finally:
    conn.close()
    shutil.rmtree(workdir, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)
