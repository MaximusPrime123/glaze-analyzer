"""
Portable library archive: export everything a library needs as one zip, import
it into another library, and import it twice without duplicating anything.

Why this suite exists: a database backup is a byte copy of one schema version,
which is the wrong shape for moving a library to another machine or keeping a
copy that still reads years later. The rows travel as JSON, photos travel with
them, material ids are remapped (including inside frozen revision snapshots),
and a second import adds nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import seeded_conn

from core.database import SCHEMA_VERSION, init_db
from core.library_archive import (
    ARCHIVE_FORMAT,
    export_archive,
    import_archive,
    inspect_archive,
)
from core.models import (
    Material,
    Recipe,
    add_material,
    list_materials,
    list_recipe_revisions,
    save_recipe,
    set_recipe_hero_photo,
)
from core.inventory_ledger import reconcile
from core.recipe_files import data_dir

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


workdir = Path(tempfile.mkdtemp(prefix="glaze_archive_test_"))
try:
    print("== a source library with photos, a firing and a revision ==")
    source = seeded_conn("archive_source")
    source_dir = data_dir(source)
    materials = [m for m in list_materials(source) if m.oxide_analysis][:2]
    recipe_id = save_recipe(
        source,
        Recipe(
            id=None,
            name="Archive glaze",
            target_cone="6",
            notes="Portable library test",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="archive",
        ),
        [(m.id, 50.0, "percent", False) for m in materials],
    )
    top_recipe_id = save_recipe(
        source,
        Recipe(id=None, name="Archive top", target_cone="6"),
        [(materials[1].id, 100.0, "percent", False)],
    )
    folder = source_dir / "recipe_files" / str(recipe_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result.jpg").write_bytes(b"photo-one")
    (folder / "hero.jpg").write_bytes(b"photo-two")
    (folder / "orphan.jpg").write_bytes(b"nobody points here")
    result_rel = f"recipe_files/{recipe_id}/result.jpg"
    hero_rel = f"recipe_files/{recipe_id}/hero.jpg"
    set_recipe_hero_photo(source, recipe_id, hero_rel)

    source.execute("INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Archive body', '5-6', 61.0)")
    body_id = source.execute("SELECT id FROM clay_bodies WHERE name = 'Archive body'").fetchone()["id"]
    source.execute(
        "INSERT INTO firings (date_fired, cone_fired, atmosphere, kiln) VALUES ('2026-12-01', '6', 'Oxidation', 'Test kiln')"
    )
    firing_id = source.execute("SELECT id FROM firings ORDER BY id DESC LIMIT 1").fetchone()["id"]
    revision_id = list_recipe_revisions(source, recipe_id)[0].id
    source.execute(
        """
        INSERT INTO firing_tests
            (recipe_id, top_recipe_id, base_coats, top_coats, layer_order, firing_id,
             date_fired, cone_fired, clay_body_id, recipe_revision_id, defects, photo_paths)
        VALUES (?, ?, 2, 1, 'top_first', ?, '2026-12-01', '6', ?, ?, ?, ?)
        """,
        (recipe_id, top_recipe_id, firing_id, body_id, revision_id, json.dumps(["Pinholing"]), json.dumps([result_rel])),
    )
    source.execute(
        "INSERT INTO inventory (material_id, quantity, unit) VALUES (?, 5.0, 'lb')",
        (materials[0].id,),
    )
    source.execute("INSERT INTO projects (name, notes) VALUES ('Archive project', 'Portable')")
    project_id = source.execute("SELECT id FROM projects WHERE name = 'Archive project'").fetchone()["id"]
    source.execute("UPDATE recipes SET project_id = ? WHERE id = ?", (project_id, recipe_id))
    source.execute(
        "INSERT INTO limit_sets (name, cone, ranges_json, notes) VALUES ('Archive limits', '6', ?, '')",
        (json.dumps({"CaO": {"min": 0.1, "max": 0.6}}),),
    )
    source.execute(
        "INSERT INTO kiln_schedules (name, kind, notes, steps_json) VALUES ('Archive firing', 'Glaze', '', ?)",
        (json.dumps([{"rate_c_per_hour": 120, "target_c": 600, "hold_min": 20}]),),
    )
    test_id = source.execute(
        "SELECT id FROM firing_tests WHERE recipe_id = ? ORDER BY id DESC LIMIT 1", (recipe_id,)
    ).fetchone()["id"]
    source.execute(
        """
        INSERT INTO test_records (recipe_id, firing_test_id, test_type, date_tested, result, method, notes)
        VALUES (?, ?, 'leach_acid', '2026-12-02', 'pass', 'Acid soak', '')
        """,
        (recipe_id, test_id),
    )
    source.commit()

    print("== export writes a self-describing archive ==")
    archive_path = workdir / "library.zip"
    exported = export_archive(source, source_dir / "glaze.db", archive_path)
    check("the archive exists", archive_path.is_file())
    check("the export counted rows", exported.row_counts.get("recipes") == 2, str(exported.row_counts))
    check("it exported both referenced photos", exported.photos_written == 2, str(exported.photos_written))
    check("it had nothing missing to report", exported.missing_photos == [], str(exported.missing_photos))

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
    check("the manifest names the format", manifest["format"] == ARCHIVE_FORMAT, str(manifest.get("format")))
    check("the manifest records the schema version", manifest.get("schema_version") == SCHEMA_VERSION, str(manifest.get("schema_version")))
    check("every export table is in the manifest", "recipe_revisions" in manifest["tables"], str(sorted(manifest["tables"])))
    check("referenced photos travel", any(name.endswith("result.jpg") for name in names), str(names))
    check("orphaned photos do not", not any("orphan" in name for name in names), str(names))

    info = inspect_archive(archive_path)
    check("inspect reads the manifest without the library", info.row_counts.get("recipes") == 2, str(info.row_counts))
    check("inspect counts the photos", info.photo_count == 2, str(info.photo_count))
    check("inspect reports the total rows", info.total_rows > 5, str(info.total_rows))

    print("== import into a different library remaps ids and paths ==")
    target_dir = workdir / "target"
    target_dir.mkdir()
    target_db = target_dir / "data.db"
    target = init_db(target_db)
    add_material(
        target,
        Material(id=None, name="Existing kaolin", oxide_analysis={"SiO2": 46.0, "Al2O3": 39.0}),
    )
    # A recipe here first, so the imported recipe ids cannot match the source's
    # by luck -- a copied top_recipe_id would then point at the wrong recipe.
    save_recipe(target, Recipe(id=None, name="Local glaze", target_cone="6"), [])
    source_silica_id = materials[0].id
    imported = import_archive(target, target_db, archive_path)
    check("both recipes are imported", imported.recipes_added == 2, str(imported.recipes_added))
    check("its materials came with it", imported.materials_added >= 2, str(imported.materials_added))
    check("its firing test came with it", imported.tests_added == 1, str(imported.tests_added))
    check("its revision came with it", imported.revisions_added >= 1, str(imported.revisions_added))
    check("both photos were copied", imported.photos_copied == 2, str(imported.photos_copied))

    new_recipe = target.execute(
        "SELECT * FROM recipes WHERE name LIKE 'Archive glaze%'"
    ).fetchone()
    check("the imported recipe carries the imported suffix", new_recipe is not None and new_recipe["name"] != "Archive glaze", str(new_recipe["name"] if new_recipe else None))
    new_recipe_id = new_recipe["id"]
    check(
        "the material ids were remapped, not reused blindly",
        target.execute("SELECT id FROM materials WHERE name = ?", (materials[0].name,)).fetchone()["id"]
        != source_silica_id,
        "ids happened to match -- the remap test is not proving anything",
    )

    new_hero = new_recipe["hero_photo"]
    check(
        "the hero photo points at the imported recipe's folder",
        new_hero == f"recipe_files/{new_recipe_id}/hero.jpg",
        new_hero,
    )
    check("the hero photo file exists", (target_dir / new_hero).is_file())
    test_row = target.execute("SELECT * FROM firing_tests WHERE recipe_id = ?", (new_recipe_id,)).fetchone()
    check("the test's photo points at the imported folder", json.loads(test_row["photo_paths"]) == [f"recipe_files/{new_recipe_id}/result.jpg"], str(test_row["photo_paths"]))
    check("the test's photo file exists", (target_dir / json.loads(test_row["photo_paths"])[0]).is_file())
    imported_top = target.execute(
        "SELECT * FROM recipes WHERE name LIKE 'Archive top%'"
    ).fetchone()
    check("the top glaze recipe came with the archive", imported_top is not None)
    check(
        "the imported recipe ids differ from the source ids",
        imported_top is not None and imported_top["id"] != top_recipe_id,
        f"source={top_recipe_id} imported={imported_top['id'] if imported_top else None}",
    )
    check(
        "the firing's top glaze points at the imported top recipe",
        imported_top is not None
        and test_row["top_recipe_id"] == imported_top["id"]
        and test_row["top_recipe_id"] != new_recipe_id,
        f"top={test_row['top_recipe_id']} imported_top={imported_top['id'] if imported_top else None} base={new_recipe_id}",
    )
    check(
        "the coat counts survived the move",
        (test_row["base_coats"], test_row["top_coats"]) == (2, 1),
        str((test_row["base_coats"], test_row["top_coats"])),
    )
    check(
        "the layer order survived the move",
        test_row["layer_order"] == "top_first",
        str(test_row["layer_order"]),
    )
    check("the firing load was linked", test_row["firing_id"] is not None)
    check("the clay body was linked", test_row["clay_body_id"] is not None)
    check("the clay body kept its COE", target.execute("SELECT coe FROM clay_bodies WHERE name = 'Archive body'").fetchone()["coe"] == 61.0)
    imported_project = target.execute("SELECT id FROM projects WHERE name = 'Archive project'").fetchone()
    check("the project came with the recipe", imported_project is not None)
    check(
        "the imported recipe keeps its project",
        imported_project is not None and new_recipe["project_id"] == imported_project["id"],
        str(new_recipe["project_id"]),
    )
    check(
        "the limit set came along",
        target.execute("SELECT 1 FROM limit_sets WHERE name = 'Archive limits'").fetchone() is not None,
    )
    check(
        "the saved schedule came along",
        target.execute("SELECT 1 FROM kiln_schedules WHERE name = 'Archive firing'").fetchone() is not None,
    )
    imported_test = target.execute(
        "SELECT * FROM test_records WHERE recipe_id = ?", (new_recipe_id,)
    ).fetchone()
    check("the physical test came with the recipe", imported_test is not None)
    check(
        "the physical test kept its firing link",
        imported_test is not None and imported_test["firing_test_id"] is not None,
        str(imported_test["firing_test_id"] if imported_test is not None else None),
    )
    check(
        "the stock quantity came along",
        target.execute(
            "SELECT quantity FROM inventory WHERE material_id = (SELECT id FROM materials WHERE name = ?)",
            (materials[0].name,),
        ).fetchone()["quantity"]
        == 5.0,
    )
    check(
        "imported stock is explained by an opening ledger movement",
        reconcile(target) == [],
        str(reconcile(target)),
    )

    print("== a frozen revision keeps its chemistry and gets new ids ==")
    new_revisions = list_recipe_revisions(target, new_recipe_id)
    check("the revision exists", len(new_revisions) == 1, str(len(new_revisions)))
    snapshot = new_revisions[0].snapshot
    target_material_ids = {
        row["id"] for row in target.execute("SELECT id FROM materials").fetchall()
    }
    check(
        "every item points at a material in this library",
        all(item["material_id"] in target_material_ids for item in snapshot["items"]),
        str([item["material_id"] for item in snapshot["items"]]),
    )
    check(
        "the frozen analyses were re-keyed too",
        set(int(key) for key in snapshot.get("materials", {})) <= target_material_ids,
        str(list(snapshot.get("materials", {}))),
    )
    check(
        "the frozen chemistry survived the move",
        bool(snapshot.get("chemistry")) and snapshot["chemistry"].get("coe_x10_7", 0) > 0,
        str(snapshot.get("chemistry")),
    )

    print("== importing the same archive twice adds nothing ==")
    counts_before = {
        table: target.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("materials", "recipes", "recipe_items", "recipe_revisions", "firing_tests", "clay_bodies", "clay_body_tests", "firings", "inventory", "projects", "test_records", "limit_sets", "kiln_schedules")
    }
    second = import_archive(target, target_db, archive_path)
    check("the second import adds no recipe", second.recipes_added == 0, str(second.recipes_added))
    check("it reports both recipes as present", second.recipes_skipped == 2, str(second.recipes_skipped))
    check("it copies no photo again", second.photos_copied == 0, str(second.photos_copied))
    check("it adds no firing test", second.tests_added == 0, str(second.tests_added))
    check("it adds no revision", second.revisions_added == 0, str(second.revisions_added))
    counts_after = {
        table: target.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in counts_before
    }
    check("every table count is unchanged", counts_after == counts_before, f"{counts_before} -> {counts_after}")

    print("== a top glaze the library already has is linked, not duplicated ==")
    skip_dir = workdir / "skip_target"
    skip_dir.mkdir()
    skip_db = skip_dir / "data.db"
    skip_target = init_db(skip_db)
    existing_top = save_recipe(skip_target, Recipe(id=None, name="Archive top", target_cone="6"), [])
    import_archive(skip_target, skip_db, archive_path)
    skip_row = skip_target.execute("SELECT * FROM firing_tests ORDER BY id LIMIT 1").fetchone()
    check(
        "the firing links to the top glaze already present",
        skip_row is not None and skip_row["top_recipe_id"] == existing_top,
        f"top={skip_row['top_recipe_id'] if skip_row else None} existing={existing_top}",
    )
    check(
        "the archive did not add a second copy of the top glaze",
        skip_target.execute(
            "SELECT COUNT(*) FROM recipes WHERE name LIKE 'Archive top%'"
        ).fetchone()[0] == 1,
    )
    skip_target.close()

    print("== two loads on the same day keep two loads and two tests ==")
    same = seeded_conn("archive_same_day")
    same_dir = data_dir(same)
    base_material = [m for m in list_materials(same) if m.oxide_analysis][0]
    twice_id = save_recipe(
        same,
        Recipe(id=None, name="Twice fired", target_cone="6"),
        [(base_material.id, 100.0, "percent", False)],
    )
    same.execute(
        "INSERT INTO firings (date_fired, cone_fired, atmosphere, kiln, notes) "
        "VALUES ('2026-12-04', '6', 'Oxidation', 'Test kiln', 'first load')"
    )
    first_load = same.execute("SELECT id FROM firings ORDER BY id DESC LIMIT 1").fetchone()["id"]
    same.execute(
        "INSERT INTO firings (date_fired, cone_fired, atmosphere, kiln, notes) "
        "VALUES ('2026-12-04', '6', 'Oxidation', 'Test kiln', 'second load')"
    )
    second_load = same.execute("SELECT id FROM firings ORDER BY id DESC LIMIT 1").fetchone()["id"]
    for load_id, surface in ((first_load, "Glossy"), (second_load, "Matte")):
        same.execute(
            "INSERT INTO firing_tests (recipe_id, firing_id, date_fired, cone_fired, surface_result) "
            "VALUES (?, ?, '2026-12-04', '6', ?)",
            (twice_id, load_id, surface),
        )
    same.commit()
    same_archive = workdir / "same_day.zip"
    export_archive(same, same_dir / "glaze.db", same_archive)

    same_target_dir = workdir / "same_target"
    same_target_dir.mkdir()
    same_target_db = same_target_dir / "data.db"
    same_target = init_db(same_target_db)
    same_imported = import_archive(same_target, same_target_db, same_archive)
    check(
        "both same-day loads come across",
        same_imported.firings_added == 2,
        str(same_imported.firings_added),
    )
    check("both tests come across", same_imported.tests_added == 2, str(same_imported.tests_added))
    loads = same_target.execute("SELECT id, notes FROM firings ORDER BY id").fetchall()
    check("the imported library keeps two loads", len(loads) == 2, str([row["notes"] for row in loads]))
    check(
        "the loads keep their own notes",
        sorted(row["notes"] for row in loads) == ["first load", "second load"],
        str([row["notes"] for row in loads]),
    )
    surfaces_by_load = {
        row["notes"]: row["surface"]
        for row in same_target.execute(
            """
            SELECT firings.notes AS notes, firing_tests.surface_result AS surface
            FROM firing_tests JOIN firings ON firings.id = firing_tests.firing_id
            """
        ).fetchall()
    }
    check(
        "each test stays with its own load",
        surfaces_by_load == {"first load": "Glossy", "second load": "Matte"},
        str(surfaces_by_load),
    )
    again = import_archive(same_target, same_target_db, same_archive)
    check("importing it again adds no load", again.firings_added == 0, str(again.firings_added))
    same_count = same_target.execute("SELECT COUNT(*) FROM firings").fetchone()[0]
    check("and the library still has two loads", same_count == 2, str(same_count))
    same_target.close()
    same.close()

    print("== clay body tests remap to the target body and do not duplicate ==")
    body_source = seeded_conn("archive_body_tests_source")
    body_source_dir = data_dir(body_source)
    body_source.execute("INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Filler body', '5-6', 60.0)")
    body_source.execute("INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Logged body', '6-9', 62.0)")
    source_logged_id = body_source.execute(
        "SELECT id FROM clay_bodies WHERE name = 'Logged body'"
    ).fetchone()["id"]
    body_source.execute(
        """
        INSERT INTO clay_body_tests
            (clay_body_id, cone, water_absorption, fired_shrinkage, density, strength)
        VALUES (?, 'cone 6', 12.0, 4.0, 1.9, 12.0)
        """,
        (source_logged_id,),
    )
    body_source.commit()
    body_archive = workdir / "body_tests.zip"
    body_export = export_archive(body_source, body_source_dir / "glaze.db", body_archive)
    check(
        "the archive carries the clay body test",
        body_export.row_counts.get("clay_body_tests") == 1,
        str(body_export.row_counts.get("clay_body_tests")),
    )

    body_target_dir = workdir / "body_target"
    body_target_dir.mkdir()
    body_target_db = body_target_dir / "data.db"
    body_target = init_db(body_target_db)
    body_target.execute("INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Local body one', '', 60.0)")
    body_target.execute("INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Local body two', '', 61.0)")
    body_target.commit()
    body_import = import_archive(body_target, body_target_db, body_archive)
    target_logged_id = body_target.execute(
        "SELECT id FROM clay_bodies WHERE name = 'Logged body'"
    ).fetchone()["id"]
    imported_tests = body_target.execute("SELECT * FROM clay_body_tests").fetchall()
    check("the clay body test is imported", body_import.clay_body_tests_added == 1, str(body_import.clay_body_tests_added))
    check(
        "the test is linked to the imported body's new id",
        len(imported_tests) == 1
        and target_logged_id != source_logged_id
        and imported_tests[0]["clay_body_id"] == target_logged_id,
        f"source={source_logged_id} target={target_logged_id} tests={[row['clay_body_id'] for row in imported_tests]}",
    )
    check(
        "the imported test keeps its cone and readings",
        len(imported_tests) == 1
        and imported_tests[0]["cone"] == "cone 6"
        and imported_tests[0]["water_absorption"] == 12.0
        and imported_tests[0]["fired_shrinkage"] == 4.0
        and imported_tests[0]["density"] == 1.9
        and imported_tests[0]["strength"] == 12.0,
        str(dict(imported_tests[0]) if imported_tests else None),
    )
    check(
        "local bodies did not receive the imported test",
        body_target.execute(
            """
            SELECT COUNT(*) FROM clay_body_tests
            WHERE clay_body_id IN (SELECT id FROM clay_bodies WHERE name LIKE 'Local body%')
            """
        ).fetchone()[0] == 0,
    )
    check(
        "the import summary reports the clay body test",
        "1 clay body test(s)" in body_import.summary(),
        body_import.summary(),
    )
    body_again = import_archive(body_target, body_target_db, body_archive)
    check(
        "a second import adds no clay body test",
        body_again.clay_body_tests_added == 0
        and body_target.execute("SELECT COUNT(*) FROM clay_body_tests").fetchone()[0] == 1,
        str(body_again.clay_body_tests_added),
    )
    body_target.close()
    body_source.close()

    print("== a non-archive zip is refused, not half-imported ==")
    junk = workdir / "junk.zip"
    with zipfile.ZipFile(junk, "w") as archive:
        archive.writestr("readme.txt", "not ours")
    try:
        inspect_archive(junk)
        check("a zip without a manifest is refused", False, "no error")
    except ValueError:
        check("a zip without a manifest is refused", True)

    newer = workdir / "newer.zip"
    with zipfile.ZipFile(newer, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps({"format": ARCHIVE_FORMAT, "version": 99, "tables": {}}),
        )
    try:
        inspect_archive(newer)
        check("an archive from a newer app version is refused", False, "no error")
    except ValueError:
        check("an archive from a newer app version is refused", True)

    print("== the dialog exports and imports through the same code ==")
    from PySide6.QtWidgets import QApplication

    from ui.archive_dialog import ArchiveDialog

    app = QApplication.instance() or QApplication([])
    dialog = ArchiveDialog(source, source_dir / "glaze.db")
    dialog_path = workdir / "dialog.zip"
    result = dialog.export_to(dialog_path)
    check("the dialog exports", dialog_path.is_file() and result.photos_written == 2)
    dialog.inspect_from(dialog_path)
    check("the dialog shows what it read", "recipes" in dialog.summary_label.text(), dialog.summary_label.text())
    dialog.close()
    source.close()
    target.close()
finally:
    shutil.rmtree(workdir, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)
