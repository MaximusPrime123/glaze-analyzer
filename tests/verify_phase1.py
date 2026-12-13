#!/usr/bin/env python3
"""
Phase 1 smoke test / verification script.

Runs against a throwaway temp database (never touches the real one) and
exercises every piece of the Phase 1 data model:
  - materials DB: seeding, lookup by name, alias search, category filter
  - recipe model: create a recipe with (material, amount) pairs, read it back
  - inventory model: add on-hand materials, low-stock detection

Run: python tests/verify_phase1.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import init_db
from core.seed import (
    add_missing_seed_aliases,
    add_missing_seed_materials,
    missing_seed_aliases,
    seed_materials,
)
from core import models
from core import recipe_files
from core import test_records


def check(label: str, condition: bool) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}")
    if not condition:
        FAILURES.append(label)


FAILURES: list[str] = []


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        conn = init_db(db_path)

        # --- Seeding ---------------------------------------------------
        inserted, skipped = seed_materials(conn)
        check("seeds materials on empty db", inserted >= 80)
        check("no materials skipped on first seed", skipped == 0)

        count = models.material_count(conn)
        check("material_count matches inserted", count == inserted)

        inserted2, skipped2 = seed_materials(conn)
        check("re-seeding inserts nothing new", inserted2 == 0)
        check("re-seeding skips all existing", skipped2 == count)

        # --- Topping up a library that already exists --------------------
        # A renamed seed material keeps its old name as an alias, so the seed
        # must not add a second copy under the old name.
        conn.execute(
            "UPDATE materials SET name = ?, aliases = ? WHERE name = ?",
            ("Kyanite 48 (mine)", '["Kyanite"]', "Kyanite"),
        )
        conn.commit()
        topped_up, _ = seed_materials(conn)
        check("a seed material you renamed is not added again", topped_up == 0)
        check(
            "and the old name stays gone",
            models.get_material_by_name(conn, "Kyanite") is None,
        )

        # The top-up on a fresh library: the path with the backup, and the one
        # both the menu and the script take.
        top_db = Path(tmp) / "topup.db"
        top_conn = init_db(top_db)
        seed_materials(top_conn)
        top_conn.execute("DELETE FROM materials WHERE name = ?", ("CMC (Gum Solution)",))
        top_conn.commit()
        custer_before = models.get_material_by_name(top_conn, "Custer Feldspar").oxide_analysis
        added, backup = add_missing_seed_materials(top_conn, top_db)
        gum = models.get_material_by_name(top_conn, "CMC (Gum Solution)")
        check("the top-up adds only the missing material", added == 1 and gum is not None)
        check("and it comes back with its aliases", gum is not None and "CMC" in gum.aliases)
        check("and it leaves a backup copy behind", Path(backup).is_file())
        check(
            "and an analysis already in the library is not touched",
            models.get_material_by_name(top_conn, "Custer Feldspar").oxide_analysis
            == custer_before,
        )
        top_conn.close()

        # The other way round: a name the library already has matches a
        # starter's alias, so the starter is not added under its own name.
        near_db = Path(tmp) / "near.db"
        near_conn = init_db(near_db)
        seed_materials(near_conn)
        near_conn.execute("DELETE FROM materials WHERE name = ?", ("Kyanite",))
        near_conn.commit()
        models.add_material(
            near_conn,
            models.Material(id=None, name="Kyanite 48", category="other", oxide_analysis={}),
        )
        added_near, _ = add_missing_seed_materials(near_conn, near_db)
        check("a starter you have under an alias is not added again", added_near == 0)
        near_conn.close()

        # --- Starter aliases for rows the library already has -------------
        # A library made before a starter gained a name keeps the old alias
        # list, so "Silica 400 mesh" misses the row. Only aliases may change.
        alias_db = Path(tmp) / "aliases.db"
        alias_conn = init_db(alias_db)
        seed_materials(alias_conn)
        alias_conn.execute(
            "UPDATE materials SET aliases = ?, oxide_analysis = ? WHERE name = ?",
            ('["Quartz"]', '{"SiO2": 99.5}', "Silica"),
        )
        alias_conn.commit()
        plan = missing_seed_aliases(alias_conn)
        check("the alias plan picks the starter row", [m.name for m, _ in plan] == ["Silica"])
        check(
            "and it lists each name the row lacks",
            plan and set(plan[0][1]) == {
                "Flint",
                "Silica 200 mesh",
                "Silica 325 mesh",
                "Silica 400 mesh",
            },
        )
        rows_changed, names_added, alias_backup = add_missing_seed_aliases(alias_conn, alias_db)
        silica_row = models.get_material_by_name(alias_conn, "Silica")
        check("adding the names changes one row", rows_changed == 1)
        check("and adds the four names", names_added == 4)
        check("the alias the row had is kept", "Quartz" in silica_row.aliases)
        check("and the row answers to the mesh names", "Silica 400 mesh" in silica_row.aliases)
        check("the analysis is left as it was", silica_row.oxide_analysis == {"SiO2": 99.5})
        check("a backup copy is behind it", Path(alias_backup).is_file())
        check("a second run has nothing to add", missing_seed_aliases(alias_conn) == [])

        # Two rows answering to one starter would make a name mean both, so
        # the plan leaves them for Merge duplicate materials.
        models.add_material(
            alias_conn,
            models.Material(
                id=None, name="Silica 400 mesh", category="other", oxide_analysis={}
            ),
        )
        alias_conn.commit()
        check(
            "two rows answering to one starter are left for a merge",
            all(
                m.name not in {"Silica", "Silica 400 mesh"}
                for m, _ in missing_seed_aliases(alias_conn)
            ),
        )
        alias_conn.close()

        # --- Lookup ------------------------------------------------------
        custer = models.get_material_by_name(conn, "Custer Feldspar")
        check("lookup by exact name works", custer is not None)
        check("oxide_analysis parsed as dict", isinstance(custer.oxide_analysis, dict))
        check("oxide values look sane (SiO2 ~71%)", 60 < custer.oxide_analysis.get("SiO2", 0) < 80)
        check("verified flag true for seed data", custer.verified is True)

        # alias search
        results = models.search_materials(conn, "custer spar")
        check("alias substring search finds Custer Feldspar", any(m.name == "Custer Feldspar" for m in results))

        # The mesh grades are names for the same material, so the field offers
        # all three and each one resolves to Silica.
        silica = models.get_material_by_name(conn, "Silica")
        check(
            "Silica answers to the 200, 325 and 400 mesh names",
            {"Silica 200 mesh", "Silica 325 mesh", "Silica 400 mesh"}
            <= set(silica.aliases),
        )

        # category filter
        feldspars = models.list_materials(conn, category="feldspar")
        check("category filter returns only feldspars", all(m.category == "feldspar" for m in feldspars))
        check("category filter finds multiple feldspars", len(feldspars) >= 5)

        # unverified stain flagged correctly
        stain = models.get_material_by_name(conn, "Cobalt Blue Stain")
        check("proprietary stain marked unverified", stain is not None and stain.verified is False)

        # --- Add a user material (unverified by default) -----------------
        custom = models.Material(
            id=None,
            name="Test Studio Custom Frit",
            aliases=["Test Frit"],
            category="frit",
            oxide_analysis={"SiO2": 60.0, "B2O3": 15.0, "CaO": 10.0, "Na2O": 5.0, "K2O": 5.0, "Al2O3": 5.0},
            loi=0.0,
            source_notes="user-added, unconfirmed",
            verified=False,
        )
        custom_id = models.add_material(conn, custom)
        fetched_custom = models.get_material(conn, custom_id)
        check("user-added material round-trips correctly", fetched_custom.name == "Test Studio Custom Frit")
        check("user-added material defaults to unverified", fetched_custom.verified is False)

        # usage counter (drives Phase 3 autocomplete ordering)
        models.increment_usage(conn, custer.id)
        models.increment_usage(conn, custer.id)
        bumped = models.get_material(conn, custer.id)
        check("usage_count increments", bumped.usage_count == 2)

        ordered = models.list_materials(conn, order_by_usage=True)
        check("usage-ordered list puts most-used material first", ordered[0].id == custer.id)

        # --- Recipe model --------------------------------------------------
        epk = models.get_material_by_name(conn, "EPK Kaolin")
        silica = models.get_material_by_name(conn, "Silica")
        whiting = models.get_material_by_name(conn, "Whiting")

        recipe = models.Recipe(
            id=None,
            name="Test Cone 6 Clear",
            target_cone="cone 6",
            notes="Verification test recipe",
            items=[
                models.RecipeItem(id=None, recipe_id=0, material_id=custer.id, amount=40.0),
                models.RecipeItem(id=None, recipe_id=0, material_id=epk.id, amount=10.0),
                models.RecipeItem(id=None, recipe_id=0, material_id=silica.id, amount=30.0),
                models.RecipeItem(id=None, recipe_id=0, material_id=whiting.id, amount=20.0, is_addition=True),
            ],
        )
        recipe_id = models.add_recipe(conn, recipe)
        fetched_recipe = models.get_recipe(conn, recipe_id)

        check("recipe round-trips with correct name", fetched_recipe.name == "Test Cone 6 Clear")
        check("recipe has all 4 items", len(fetched_recipe.items) == 4)
        check("recipe items carry material_name via join", all(i.material_name for i in fetched_recipe.items))
        check("recipe totals to 100%", abs(fetched_recipe.total_amount() - 100.0) < 0.001)

        fetched_custer_item = next(i for i in fetched_recipe.items if i.material_id == custer.id)
        fetched_whiting_item = next(i for i in fetched_recipe.items if i.material_id == whiting.id)
        check("is_addition defaults to False when not specified", fetched_custer_item.is_addition is False)
        check("is_addition round-trips as True when set", fetched_whiting_item.is_addition is True)

        # update an item (upsert behavior)
        models.add_recipe_item(conn, recipe_id, custer.id, 45.0)
        updated_recipe = models.get_recipe(conn, recipe_id)
        custer_item = next(i for i in updated_recipe.items if i.material_id == custer.id)
        check("recipe item amount updates in place (no duplicate row)", custer_item.amount == 45.0)
        check("item count unchanged after update", len(updated_recipe.items) == 4)

        # remove an item
        models.remove_recipe_item(conn, recipe_id, whiting.id)
        after_removal = models.get_recipe(conn, recipe_id)
        check("recipe item removed", len(after_removal.items) == 3)

        recipes = models.list_recipes(conn)
        check("list_recipes returns the test recipe", any(r.id == recipe_id for r in recipes))

        # --- save_recipe (Phase 3's edit/save flow): the recipe's own fields
        # and its item list in one call, one transaction.
        renamed = models.Recipe(
            id=recipe_id,
            name="Test Cone 6 Clear (renamed)",
            target_cone="cone 6",
            notes="Renamed via save_recipe",
            items=[],
        )
        saved_id = models.save_recipe(
            conn,
            renamed,
            [(custer.id, 50.0, "percent", False), (whiting.id, 25.0, "percent", True)],
        )
        after_save = models.get_recipe(conn, recipe_id)
        check("save_recipe returns the existing recipe's id", saved_id == recipe_id)
        check("save_recipe renames the recipe", after_save.name == "Test Cone 6 Clear (renamed)")
        check("save_recipe replaces the full item list (count)", len(after_save.items) == 2)
        check(
            "save_recipe drops items no longer present (EPK, Silica removed)",
            all(i.material_id not in (epk.id, silica.id) for i in after_save.items),
        )
        new_custer_item = next(i for i in after_save.items if i.material_id == custer.id)
        check("save_recipe updates amount on a kept item", new_custer_item.amount == 50.0)
        check(
            "save_recipe re-adds a previously-removed item (whiting)",
            any(i.material_id == whiting.id for i in after_save.items),
        )
        new_whiting_item = next(i for i in after_save.items if i.material_id == whiting.id)
        check("save_recipe carries is_addition through", new_whiting_item.is_addition is True)

        # --- Firing tests (Phase 5) -----------------------------------------
        ft1 = models.FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired="2026-06-01",
            cone_fired="6",
            atmosphere="Oxidation",
            surface_result="Glossy",
            defects=["Crazing"],
            notes="First test tile",
        )
        ft1_id = models.add_firing_test(conn, ft1)
        ft2 = models.FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired="2026-07-15",
            cone_fired="6",
            atmosphere="Reduction",
            surface_result="Matte",
            defects=[],
            notes="Reformulated, reduction firing",
        )
        ft2_id = models.add_firing_test(conn, ft2)

        fetched_ft1 = models.get_firing_test(conn, ft1_id)
        check("firing test round-trips", fetched_ft1 is not None and fetched_ft1.surface_result == "Glossy")
        check("firing test defects list round-trips", fetched_ft1.defects == ["Crazing"])

        firing_history = models.list_firing_tests(conn, recipe_id)
        check("a recipe can have more than one firing test", len(firing_history) == 2)
        check(
            "list_firing_tests orders most-recently-fired first",
            firing_history[0].date_fired == "2026-07-15" and firing_history[1].date_fired == "2026-06-01",
        )

        fetched_ft2 = models.get_firing_test(conn, ft2_id)
        fetched_ft2.surface_result = "Satin"
        fetched_ft2.defects = ["Pinholing", "Other: slight orange peel"]
        models.update_firing_test(conn, fetched_ft2)
        updated_ft2 = models.get_firing_test(conn, ft2_id)
        check("update_firing_test updates surface_result", updated_ft2.surface_result == "Satin")
        check("update_firing_test updates defects", updated_ft2.defects == ["Pinholing", "Other: slight orange peel"])

        models.delete_firing_test(conn, ft1_id)
        check("delete_firing_test removes just that one", len(models.list_firing_tests(conn, recipe_id)) == 1)

        # --- Recipe Log aggregate view (Phase 5) ----------------------------
        test_records.add_record(
            conn,
            test_records.TestRecord(
                id=None,
                recipe_id=recipe_id,
                test_type="leach_acid",
                date_tested="2026-08-02",
                result="pass",
                method="24 h in 4% acetic acid",
            ),
        )
        log_entries = models.list_recipe_log_entries(conn)
        check("list_recipe_log_entries returns one entry per recipe", len(log_entries) == len(models.list_recipes(conn)))
        this_entry = next(e for e in log_entries if e.recipe.id == recipe_id)
        check("RecipeLogEntry carries the recipe's materials-used", "Custer Feldspar" in this_entry.material_names)
        check("RecipeLogEntry carries the recipe's firing history", len(this_entry.firing_tests) == 1)
        check("RecipeLogEntry carries the recipe's physical tests", len(this_entry.test_records) == 1)
        check(
            "RecipeLogEntry keeps the physical test type",
            this_entry.test_records[0].test_type == "leach_acid",
        )

        # --- Per-recipe file storage (Phase 5) -------------------------------
        source_photo = Path(tmp) / "test_tile_photo.jpg"
        source_photo.write_bytes(b"not a real jpg, just test bytes")
        stored_rel_path = recipe_files.store_photo(conn, recipe_id, source_photo)
        check("store_photo returns a path relative to the db directory", not Path(stored_rel_path).is_absolute())
        stored_abs_path = recipe_files.resolve_photo_path(conn, stored_rel_path)
        check("store_photo actually copies the file", stored_abs_path.exists())
        check(
            "store_photo copies content correctly",
            stored_abs_path.read_bytes() == b"not a real jpg, just test bytes",
        )

        ft_with_photo = models.FiringTest(
            id=None, recipe_id=recipe_id, date_fired="2026-08-01", photo_paths=[stored_rel_path],
        )
        ft_photo_id = models.add_firing_test(conn, ft_with_photo)
        check(
            "firing test with a photo round-trips photo_paths",
            models.get_firing_test(conn, ft_photo_id).photo_paths == [stored_rel_path],
        )

        recipe_folder = recipe_files.recipe_folder(conn, recipe_id)
        check("recipe's file folder exists before delete", recipe_folder.exists())
        models.delete_recipe(conn, recipe_id)
        check("deleting a recipe cascades its firing_tests (FK)", models.list_firing_tests(conn, recipe_id) == [])
        check("deleting a recipe removes its whole file folder", not recipe_folder.exists())

        # --- Inventory model -----------------------------------------------
        models.upsert_inventory(conn, custer.id, quantity=25.0, unit="lb", reorder_threshold=10.0)
        models.upsert_inventory(conn, epk.id, quantity=5.0, unit="lb", reorder_threshold=10.0)
        models.upsert_inventory(conn, silica.id, quantity=50.0, unit="lb")

        inv_item = models.get_inventory_item(conn, custer.id)
        check("inventory item round-trips", inv_item is not None and inv_item.quantity == 25.0)
        check("inventory item carries material_name via join", inv_item.material_name == "Custer Feldspar")

        all_inv = models.list_inventory(conn)
        check("list_inventory returns 3 items", len(all_inv) == 3)

        low = models.list_low_stock(conn)
        check("low_stock flags EPK (5 <= 10 threshold)", any(i.material_id == epk.id for i in low))
        check("low_stock excludes Custer (25 > 10 threshold)", all(i.material_id != custer.id for i in low))
        check("low_stock excludes items with no threshold set", all(i.material_id != silica.id for i in low))

        # update via upsert (no duplicate row)
        models.upsert_inventory(conn, custer.id, quantity=20.0, unit="lb", reorder_threshold=10.0)
        updated_inv = models.get_inventory_item(conn, custer.id)
        check("inventory upsert updates existing row", updated_inv.quantity == 20.0)
        check("inventory row count unchanged after upsert", len(models.list_inventory(conn)) == 3)

        # -- clay bodies (COE tracking for crazing/shivering compatibility) --
        cb_id = models.add_clay_body(
            conn, models.ClayBody(id=None, name="B-Mix 5", cone_range="cone 5-6", coe=62.0, notes="Laguna")
        )
        cb = models.get_clay_body(conn, cb_id)
        check("clay body round-trips", cb is not None and cb.name == "B-Mix 5" and cb.coe == 62.0)

        models.add_clay_body(conn, models.ClayBody(id=None, name="Speckled Buff", coe=58.0))
        all_bodies = models.list_clay_bodies(conn)
        check("list_clay_bodies returns both bodies, alphabetical", [b.name for b in all_bodies] == ["B-Mix 5", "Speckled Buff"])

        cb.coe = 65.0
        models.update_clay_body(conn, cb)
        updated_cb = models.get_clay_body(conn, cb_id)
        check("clay body update persists", updated_cb.coe == 65.0)

        models.delete_clay_body(conn, cb_id)
        check("clay body delete removes it", models.get_clay_body(conn, cb_id) is None)
        check("clay body delete leaves the other body alone", len(models.list_clay_bodies(conn)) == 1)

        # --- Recipe batch size, firing-test body, batch deduction -----------

        batch_recipe_id = models.add_recipe(
            conn,
            models.Recipe(
                id=None,
                name="Batch checks",
                target_cone="cone 6",
                notes="",
                amount_unit="grams",
                batch_weight=2000.0,
                batch_weight_unit="lb",
                items=[],
            ),
        )
        batch_recipe = models.get_recipe(conn, batch_recipe_id)
        check("a recipe stores its amount unit", batch_recipe.amount_unit == "grams")
        check(
            "a recipe stores its batch weight and unit",
            batch_recipe.batch_weight == 2000.0 and batch_recipe.batch_weight_unit == "lb",
        )

        batch_recipe.batch_weight = 750.0
        batch_recipe.batch_weight_unit = "g"
        models.save_recipe(conn, batch_recipe, [(custer.id, 100.0, "grams", False)])
        reloaded_batch = models.get_recipe(conn, batch_recipe_id)
        check(
            "saving a recipe keeps its edited batch size",
            reloaded_batch.batch_weight == 750.0 and reloaded_batch.batch_weight_unit == "g",
        )

        batch_recipe.tags = "Matte, Food safe, matte"
        models.save_recipe(conn, batch_recipe, [(custer.id, 100.0, "grams", False)])
        check(
            "recipe tags round-trip, normalized",
            models.get_recipe(conn, batch_recipe_id).tags == "matte,food safe",
        )

        firing_body_id = models.add_clay_body(conn, models.ClayBody(id=None, name="Firing Body", coe=60.0))
        body_ft_id = models.add_firing_test(
            conn,
            models.FiringTest(
                id=None,
                recipe_id=batch_recipe_id,
                date_fired="2026-02-01",
                clay_body_id=firing_body_id,
                application="Dip",
                coats=2,
                specific_gravity=1.42,
            ),
        )
        body_ft = models.get_firing_test(conn, body_ft_id)
        check("a firing test records the clay body it was tested on", body_ft.clay_body_id == firing_body_id)
        check(
            "a firing test records how the glaze was applied",
            (body_ft.application, body_ft.coats, body_ft.specific_gravity) == ("Dip", 2, 1.42),
        )

        body_ft.application = "Spray"
        body_ft.coats = None
        models.update_firing_test(conn, body_ft)
        updated_body_ft = models.get_firing_test(conn, body_ft_id)
        check(
            "editing a firing test clears an unset coat count",
            updated_body_ft.application == "Spray" and updated_body_ft.coats is None,
        )
        check("editing a firing test keeps the clay body", updated_body_ft.clay_body_id == firing_body_id)

        models.delete_clay_body(conn, firing_body_id)
        orphaned_ft = models.get_firing_test(conn, body_ft_id)
        check("deleting a clay body keeps the firing test", orphaned_ft is not None)
        check(
            "deleting a clay body unlinks the firing test rather than deleting it",
            orphaned_ft.clay_body_id is None,
        )

        models.set_inventory_quantities(conn, [(custer.id, 12.5, "lb"), (epk.id, 4.0, "lb")])
        check(
            "a batch deduction writes every material's new quantity",
            models.get_inventory_item(conn, custer.id).quantity == 12.5
            and models.get_inventory_item(conn, epk.id).quantity == 4.0,
        )

        def refused_write(action) -> bool:
            try:
                action()
            except sqlite3.IntegrityError:
                return True
            return False

        refused_batch = refused_write(
            lambda: models.set_inventory_quantities(conn, [(custer.id, 11.0, "lb"), (epk.id, -1.0, "lb")])
        )
        check("a batch deduction that would store negative stock is refused", refused_batch)
        check(
            "a refused batch deduction changes none of the quantities",
            models.get_inventory_item(conn, custer.id).quantity == 12.5,
        )

        # An older database (no batch-size or firing-body columns) must still
        # open: the migration adds the columns and every existing row takes a
        # usable default rather than being dropped or blocking startup.
        legacy_path = Path(tmp) / "legacy.db"
        legacy = sqlite3.connect(legacy_path)
        legacy.executescript(
            "CREATE TABLE recipes (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,"
            " target_cone TEXT, notes TEXT DEFAULT '',"
            " date_created TEXT NOT NULL DEFAULT (datetime('now')), created_at TEXT, updated_at TEXT);"
            "CREATE TABLE firing_tests (id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id INTEGER NOT NULL,"
            " date_fired TEXT, cone_fired TEXT, atmosphere TEXT DEFAULT '', surface_result TEXT DEFAULT '',"
            " defects TEXT NOT NULL DEFAULT '[]', notes TEXT DEFAULT '',"
            " photo_paths TEXT NOT NULL DEFAULT '[]', created_at TEXT);"
            "INSERT INTO recipes (name) VALUES ('Legacy');"
        )
        legacy.commit()
        legacy.close()

        migrated = init_db(legacy_path)
        try:
            legacy_row = migrated.execute(
                "SELECT amount_unit, batch_weight, batch_weight_unit FROM recipes"
            ).fetchone()
            check(
                "an older database gains the recipe batch columns with usable defaults",
                tuple(legacy_row) == ("percent", 1000.0, "g"),
            )
            recipe_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(recipes)")}
            check("an older database gains the recipe tags column", "tags" in recipe_columns)
            ft_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(firing_tests)")}
            check(
                "an older database gains the firing-test body/application columns",
                {"clay_body_id", "application", "coats", "specific_gravity"} <= ft_columns,
            )
        finally:
            migrated.close()

        # --- Schema write guards --------------------------------------------
        # The database itself refuses non-positive amounts and negative
        # stock, so a future importer or script can't corrupt the chemistry by
        # bypassing the editor's own validation.
        def refused(action):
            try:
                action()
                return None
            except sqlite3.IntegrityError as exc:
                return str(exc)

        guard_recipe_id = models.add_recipe(
            conn, models.Recipe(id=None, name="Guard checks", target_cone=None, notes="", items=[])
        )

        zero_amount = refused(
            lambda: conn.execute(
                "INSERT INTO recipe_items (recipe_id, material_id, amount) VALUES (?, ?, 0)",
                (guard_recipe_id, custer.id),
            )
        )
        check("a zero-amount recipe item is refused by the database", zero_amount is not None)
        check("the refusal names the amount rule", "greater than 0" in (zero_amount or ""))

        negative_amount = refused(
            lambda: conn.execute(
                "INSERT INTO recipe_items (recipe_id, material_id, amount) VALUES (?, ?, -5)",
                (guard_recipe_id, epk.id),
            )
        )
        check("a negative recipe amount is refused by the database", negative_amount is not None)

        conn.execute(
            "INSERT INTO recipe_items (recipe_id, material_id, amount) VALUES (?, ?, 10.0)",
            (guard_recipe_id, silica.id),
        )
        conn.commit()
        zeroed = refused(
            lambda: conn.execute(
                "UPDATE recipe_items SET amount = 0 WHERE recipe_id = ?", (guard_recipe_id,)
            )
        )
        check("updating a stored amount to zero is refused", zeroed is not None)
        stored_amount = conn.execute(
            "SELECT amount FROM recipe_items WHERE recipe_id = ?", (guard_recipe_id,)
        ).fetchone()["amount"]
        check("the refused update left the stored amount alone", stored_amount == 10.0)

        negative_stock = refused(lambda: models.upsert_inventory(conn, silica.id, quantity=-1.0, unit="lb"))
        check("negative inventory quantity is refused by the database", negative_stock is not None)
        models.upsert_inventory(conn, silica.id, quantity=0.0, unit="lb")
        check(
            "zero inventory is allowed -- that just means you ran out",
            models.get_inventory_item(conn, silica.id).quantity == 0.0,
        )

        reopened = init_db(db_path)
        try:
            still_refused = refused(
                lambda: reopened.execute(
                    "INSERT INTO recipe_items (recipe_id, material_id, amount) VALUES (?, ?, 0)",
                    (guard_recipe_id, custer.id),
                )
            )
        finally:
            reopened.close()
        check("the guards are re-installed when an existing database is reopened", still_refused is not None)

        conn.close()

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("All Phase 1 checks passed.")


if __name__ == "__main__":
    main()
