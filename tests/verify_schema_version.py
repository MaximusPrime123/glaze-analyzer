"""
Schema versioning: a fresh database is stamped, and a database created by an
older version is migrated in place without losing what it holds.

Why this suite exists: migrations used to be inferred from which columns
happened to exist. That works while every step is additive, and stops working
the moment one is not (a table rebuild or a backfill). `PRAGMA user_version`
gives those steps a reliable record of what has already run.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SCHEMA_VERSION, get_connection, init_db, schema_version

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


LEGACY_SCHEMA = """
CREATE TABLE materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    aliases TEXT NOT NULL DEFAULT '[]',
    category TEXT NOT NULL DEFAULT 'other',
    oxide_analysis TEXT NOT NULL DEFAULT '{}',
    loi REAL,
    cost_per_unit REAL,
    cost_unit TEXT DEFAULT 'lb',
    usage_count INTEGER NOT NULL DEFAULT 0,
    source_notes TEXT DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    target_cone TEXT,
    notes TEXT DEFAULT '',
    date_created TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE recipe_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE RESTRICT,
    amount REAL NOT NULL,
    amount_unit TEXT NOT NULL DEFAULT 'percent',
    UNIQUE (recipe_id, material_id)
);
CREATE TABLE inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL UNIQUE REFERENCES materials(id) ON DELETE CASCADE,
    quantity REAL NOT NULL DEFAULT 0,
    unit TEXT NOT NULL DEFAULT 'lb',
    reorder_threshold REAL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE firing_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    date_fired TEXT,
    cone_fired TEXT,
    atmosphere TEXT DEFAULT '',
    surface_result TEXT DEFAULT '',
    defects TEXT NOT NULL DEFAULT '[]',
    notes TEXT DEFAULT '',
    photo_paths TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT INTO materials (name) VALUES ('Legacy Feldspar');
INSERT INTO recipes (name, target_cone) VALUES ('Legacy glaze', 'cone 6');
INSERT INTO recipe_items (recipe_id, material_id, amount) VALUES (1, 1, 100);
INSERT INTO firing_tests (recipe_id, date_fired, defects) VALUES (1, '2020-01-01', '["Crazing"]');
"""


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_schema_version_"))

    print("== a fresh database is stamped ==")
    fresh_path = workdir / "fresh.db"
    fresh = init_db(fresh_path)
    try:
        check("fresh database is at the current version", schema_version(fresh) == SCHEMA_VERSION, str(schema_version(fresh)))
        check("version is at least 2", SCHEMA_VERSION >= 2)
        recipe_columns = {row[1] for row in fresh.execute("PRAGMA table_info(recipes)")}
        check("lineage/photo columns exist", {"parent_recipe_id", "hero_photo", "mixed_on"} <= recipe_columns)
        firing_columns = {row[1] for row in fresh.execute("PRAGMA table_info(firing_tests)")}
        check(
            "revision/measurement/schedule columns exist",
            {"recipe_revision_id", "shrinkage_percent", "water_absorption_percent", "schedule_json"}
            <= firing_columns,
        )
        clay_body_columns = {row[1] for row in fresh.execute("PRAGMA table_info(clay_bodies)")}
        check("the clay body COE unit column exists", "coe_unit" in clay_body_columns, str(clay_body_columns))
    finally:
        fresh.close()

    print("== reopening keeps the version ==")
    again = get_connection(fresh_path)
    try:
        check("version survives a reopen", schema_version(again) == SCHEMA_VERSION)
    finally:
        again.close()

    print("== a pre-versioning database is migrated in place ==")
    legacy_path = workdir / "legacy.db"
    legacy = sqlite3.connect(legacy_path)
    legacy.executescript(LEGACY_SCHEMA)
    legacy.execute("PRAGMA user_version = 0")
    legacy.commit()
    legacy.close()

    migrated = get_connection(legacy_path)
    try:
        check("legacy database is stamped", schema_version(migrated) == SCHEMA_VERSION)
        check(
            "legacy recipes row survived",
            migrated.execute("SELECT name FROM recipes WHERE id = 1").fetchone()["name"] == "Legacy glaze",
        )
        check(
            "legacy item survived",
            migrated.execute("SELECT amount FROM recipe_items WHERE id = 1").fetchone()["amount"] == 100,
        )
        check(
            "legacy firing test survived",
            migrated.execute("SELECT defects FROM firing_tests WHERE id = 1").fetchone()["defects"]
            == '["Crazing"]',
        )
        recipe_row = migrated.execute("SELECT * FROM recipes WHERE id = 1").fetchone()
        check("new recipe columns take their defaults", recipe_row["amount_unit"] == "percent")
        check("lineage starts empty", recipe_row["parent_recipe_id"] is None)
        check("hero photo starts empty", recipe_row["hero_photo"] == "")
        firing_row = migrated.execute("SELECT * FROM firing_tests WHERE id = 1").fetchone()
        check("schedule defaults to an empty list", firing_row["schedule_json"] == "[]")
        check("measurements default to unmeasured", firing_row["shrinkage_percent"] is None)
        check("revision link defaults to none", firing_row["recipe_revision_id"] is None)
    finally:
        migrated.close()

    print("== migrating twice is harmless ==")
    twice = get_connection(legacy_path)
    try:
        check("version still current", schema_version(twice) == SCHEMA_VERSION)
        check("still one material", twice.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 1)
        check(
            "still one recipe",
            twice.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 1,
        )
    finally:
        twice.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
