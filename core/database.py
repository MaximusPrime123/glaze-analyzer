"""
Database connection and schema management.

Pure sqlite3 (Python standard library) — no ORM, no UI dependency.
This module is intentionally simple: it owns schema creation and
connection setup. All actual reads/writes go through core.models,
which contains the repository functions.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


def _default_data_dir() -> Path:
    """Where the live data folder lives.

    From source that's `data/` beside main.py. In a packaged build (see
    build.ps1) the code sits inside `_internal/`, which the next rebuild
    replaces wholesale, so the database goes beside the exe instead -- that
    keeps a packaged app's recipes and photos across rebuilds.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return Path(__file__).resolve().parent.parent / "data"


DEFAULT_DB_PATH = _default_data_dir() / "glaze_analyzer.db"

# Bumped whenever a migration step is added. Stored in SQLite's own
# `PRAGMA user_version`, so an existing database knows which numbered steps it
# has already had instead of every step being re-derived from the shape of the
# tables. Steps must stay ordered and additive; see _MIGRATIONS below.
SCHEMA_VERSION = 23

SCHEMA = """
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------
-- Materials: the master materials database.
-- Oxide analysis is stored as JSON (oxide symbol -> weight %) rather
-- than fixed columns, since the set of oxides that matter varies by
-- material (a colorant oxide is irrelevant for a feldspar, and new
-- oxides show up occasionally in supplier data sheets). This keeps the
-- schema stable as coverage grows.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS materials (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    aliases             TEXT NOT NULL DEFAULT '[]',   -- JSON list of strings
    category            TEXT NOT NULL DEFAULT 'other',
    oxide_analysis      TEXT NOT NULL DEFAULT '{}',   -- JSON dict: {"SiO2": 68.2, ...} weight %
    loi                 REAL,                          -- loss on ignition, weight %
    cost_per_unit       REAL,                          -- user-editable, optional
    cost_unit           TEXT DEFAULT 'lb',              -- unit the cost_per_unit refers to
    usage_count         INTEGER NOT NULL DEFAULT 0,     -- for autocomplete sorting (Phase 3)
    source_notes        TEXT DEFAULT '',
    verified            INTEGER NOT NULL DEFAULT 0,     -- 1 = known-good/seeded data, 0 = user-added/unconfirmed
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_materials_category ON materials(category);
CREATE INDEX IF NOT EXISTS idx_materials_usage ON materials(usage_count DESC);

-- ---------------------------------------------------------------------
-- Recipes: a named collection of (material, amount) pairs. Test-firing
-- results live in firing_tests below (one-to-many -- a recipe can be
-- fired and evaluated more than once), not on the recipe itself; the
-- recipe's own fields are just its formulation + notes.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS recipes (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL,
    target_cone         TEXT,                           -- e.g. "cone 6", "cone 10 reduction"
    notes               TEXT DEFAULT '',
    amount_unit         TEXT NOT NULL DEFAULT 'percent'
        CHECK (amount_unit IN ('percent', 'grams')),    -- the unit the recipe was saved under
    batch_weight        REAL NOT NULL DEFAULT 1000.0,  -- batch size the recipe is mixed at, in batch_weight_unit
    batch_weight_unit   TEXT NOT NULL DEFAULT 'g',
    dry_material_sg     REAL,                           -- dry-material SG for estimates; NULL = average 2.5
    tags                TEXT NOT NULL DEFAULT '',      -- comma-separated, lower-case, e.g. "matte,food safe"
    parent_recipe_id    INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
        -- the recipe this one was derived from (a line/triaxial blend step,
        -- a duplicate-then-edit); NULL for a root recipe. Read-only through
        -- save_recipe: set with models.set_recipe_parent.
    hero_photo          TEXT NOT NULL DEFAULT '',        -- relative path of the best result photo, shown in lists
    mixed_on            TEXT NOT NULL DEFAULT '',        -- date this recipe was last mixed, for the bucket label
    date_created        TEXT NOT NULL DEFAULT (datetime('now')),
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS recipe_items (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    material_id         INTEGER NOT NULL REFERENCES materials(id) ON DELETE RESTRICT,
    amount              REAL NOT NULL,
    amount_unit         TEXT NOT NULL DEFAULT 'percent'  -- 'percent' or 'grams'
        CHECK (amount_unit IN ('percent', 'grams')),
    is_addition         INTEGER NOT NULL DEFAULT 0,      -- 1 = colorant/addition on top of the base 100%, 0 = base glaze material
    UNIQUE (recipe_id, material_id)
);

CREATE INDEX IF NOT EXISTS idx_recipe_items_recipe ON recipe_items(recipe_id);
CREATE INDEX IF NOT EXISTS idx_recipe_items_material ON recipe_items(material_id);

-- ---------------------------------------------------------------------
-- Recipe revisions: one row per distinct saved state of a recipe, so a
-- formulation can be compared with (and rolled back to) the version that
-- was actually fired. The snapshot is JSON -- a copy of the recipe's
-- header fields plus its full item list at that moment -- deliberately
-- denormalized: it must still read correctly after a material is renamed
-- or a row is deleted.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS recipe_revisions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    saved_at            TEXT NOT NULL DEFAULT (datetime('now')),
    snapshot            TEXT NOT NULL                   -- JSON dict, see core/revisions.py
);

CREATE INDEX IF NOT EXISTS idx_recipe_revisions_recipe ON recipe_revisions(recipe_id, id DESC);

-- ---------------------------------------------------------------------
-- Glaze Lookbook photos: photos uploaded on the Lookbook page, each with
-- its own note. The file lives under recipe_files/<recipe_id>/ like the
-- firing photos; this row is what keeps it referenced (schema 17).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS recipe_photos (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    photo_path          TEXT NOT NULL,
    note                TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (recipe_id, photo_path)
);

CREATE INDEX IF NOT EXISTS idx_recipe_photos_recipe ON recipe_photos(recipe_id, id DESC);

-- ---------------------------------------------------------------------
-- Phone imports: which recipe each recipe from the phone app became, so
-- importing the same phone file twice updates instead of copying. The id
-- comes from the phone (see core/phone_import.py).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS phone_imports (
    phone_id            TEXT PRIMARY KEY,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    saved_at            INTEGER NOT NULL DEFAULT 0,   -- the phone's save time, in ms
    -- What the desktop copy looked like when the phone last wrote it: its
    -- name, cone, rows, note, tags and batch size. Compared with the recipe
    -- now: a difference means the recipe was edited here, so a newer phone
    -- file must not overwrite that edit without being asked.
    desktop_signature   TEXT NOT NULL DEFAULT '',
    imported_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Phone import runs: one row per file brought in, so the window can show
-- a short history of which file came in and what it changed. The counts
-- are what the import did at that moment; they are a record, not a source
-- of truth for the library.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS phone_import_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name           TEXT NOT NULL DEFAULT '',
    made                TEXT NOT NULL DEFAULT '',   -- the day the phone wrote it
    imported_at         TEXT NOT NULL DEFAULT (datetime('now')),
    added               INTEGER NOT NULL DEFAULT 0,
    copied              INTEGER NOT NULL DEFAULT 0,
    updated             INTEGER NOT NULL DEFAULT 0,
    same                INTEGER NOT NULL DEFAULT 0,
    skipped             INTEGER NOT NULL DEFAULT 0,
    older               INTEGER NOT NULL DEFAULT 0,
    conflicts           INTEGER NOT NULL DEFAULT 0,
    -- Recipes the user unticked with Bring in? The file held them, and the
    -- line says so, or a short import reads as a fault.
    left_out            INTEGER NOT NULL DEFAULT 0,
    unmatched           TEXT NOT NULL DEFAULT '[]', -- JSON list of names, for the line
    -- How many updated recipes changed each field. The history line then says
    -- "note changed" instead of only "1 updated". A rename and a new cone are
    -- named too: an update writes both over the copy here (schema 13).
    name_changed        INTEGER NOT NULL DEFAULT 0,
    cone_changed        INTEGER NOT NULL DEFAULT 0,
    notes_changed       INTEGER NOT NULL DEFAULT 0,
    tags_changed        INTEGER NOT NULL DEFAULT 0,
    batch_changed       INTEGER NOT NULL DEFAULT 0,
    -- Firing results and photos brought in with this file (schema 18).
    firings_added       INTEGER NOT NULL DEFAULT 0,
    firings_existing    INTEGER NOT NULL DEFAULT 0,
    -- Which undo point covers this import, and whether it was rolled back.
    -- The journal does not snapshot this table, so the line would otherwise
    -- keep claiming recipes an undo has taken away.
    undo_point          INTEGER NOT NULL DEFAULT 0,
    undone_at           TEXT NOT NULL DEFAULT '',
    -- The copy this import left in phone_imports, so an undo can offer to
    -- remove that one file and not another import's copy.
    copy_path           TEXT NOT NULL DEFAULT ''
);

-- ---------------------------------------------------------------------
-- Phone name matches: the user's answer for a phone name this library does
-- not have, kept so the next file does not ask again. The name is stored in
-- lower case, which is how a file's names are compared. A material that is
-- deleted takes its answers with it, so a file is never answered with a
-- material the library no longer holds.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS phone_name_matches (
    name_lower          TEXT PRIMARY KEY,
    material_id         INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    made_at             TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Firing tests: one row per test-firing of a recipe (Phase 5) -- a
-- recipe can be fired and evaluated more than once (different kiln,
-- different load, a reformulation attempt), so this is one-to-many
-- against recipes rather than fields on the recipe itself. Photos are
-- stored on disk (see core/recipe_files.py, one folder per recipe,
-- deleted with the recipe) and referenced here by path only, never as
-- BLOBs.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS firing_tests (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    date_fired          TEXT,                            -- free-text date, e.g. "2026-08-20"
    cone_fired          TEXT,                             -- actual cone reached, e.g. "6" -- may differ from the recipe's target_cone
    atmosphere          TEXT DEFAULT '',                    -- e.g. "Oxidation", "Reduction" -- free text, common values suggested in the UI
    surface_result      TEXT DEFAULT '',                     -- e.g. "Glossy", "Matte", "Satin" -- free text
    clay_body_id        INTEGER REFERENCES clay_bodies(id) ON DELETE SET NULL,  -- which body it was on, if known
    application         TEXT NOT NULL DEFAULT '',           -- e.g. "Dip", "Pour", "Spray" -- free text
    coats               INTEGER,                            -- NULL = not recorded
    specific_gravity    REAL,                               -- applied slip's SG, NULL = not recorded
    top_recipe_id       INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
        -- second glaze on a layered tile; NULL = single glaze (the common case)
    base_coats          INTEGER,                            -- coats of the firing's own recipe, NULL = not recorded
    top_coats           INTEGER,                            -- coats of the top glaze, NULL = not recorded
    layer_order         TEXT NOT NULL DEFAULT 'base_first', -- base_first = base applied first; see core.layering
    recipe_revision_id  INTEGER REFERENCES recipe_revisions(id) ON DELETE SET NULL,
        -- which saved formulation was actually fired (NULL = not recorded);
        -- lets a result be read against the change that produced it
    shrinkage_percent   REAL,                               -- test-tile linear shrinkage, NULL = not measured
    water_absorption_percent REAL,                          -- test-tile absorption, NULL = not measured
    schedule_json       TEXT NOT NULL DEFAULT '[]',          -- JSON list of {"rate_c_per_hour", "target_c", "hold_min"}
    defects             TEXT NOT NULL DEFAULT '[]',           -- JSON list of strings, e.g. ["Crazing", "Pinholing"]
    notes               TEXT DEFAULT '',
    photo_paths         TEXT NOT NULL DEFAULT '[]',            -- JSON list of paths, relative to the database's own directory; their order is the display order
    photo_captions      TEXT NOT NULL DEFAULT '{}',            -- JSON object: photo path -> caption (schema 16), so a caption follows its photo through a reorder
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_firing_tests_recipe ON firing_tests(recipe_id);

-- ---------------------------------------------------------------------
-- Phone firings: which firing test each firing result from the phone app
-- became, so importing the same file twice does not add a second copy. The
-- id comes from the phone (see core/phone_import.py).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS phone_firings (
    phone_id            TEXT PRIMARY KEY,
    firing_test_id      INTEGER NOT NULL REFERENCES firing_tests(id) ON DELETE CASCADE,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    imported_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_phone_firings_recipe ON phone_firings(recipe_id);

-- ---------------------------------------------------------------------
-- Suppliers: who the studio buys materials from. One preferred supplier
-- per inventory row; deleting a supplier leaves the stock row in place.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS suppliers (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Inventory: user's on-hand materials.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inventory (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id         INTEGER NOT NULL UNIQUE REFERENCES materials(id) ON DELETE CASCADE,
    quantity            REAL NOT NULL DEFAULT 0,
    unit                TEXT NOT NULL DEFAULT 'lb',
    supplier_id         INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
    reorder_threshold   REAL,
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Write guards.
-- These are triggers rather than CHECK constraints on
-- recipe_items.amount / inventory.quantity because SQLite can't add a
-- CHECK to a table that already exists without rebuilding it, and
-- rebuilding a user's table is a far riskier migration than this: the
-- triggers install on old and new databases alike through CREATE TRIGGER
-- IF NOT EXISTS, and they leave rows that already exist untouched (only a
-- hand-edited database could hold a non-positive amount, since the recipe
-- editor has always refused to save one).
-- ---------------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS trg_recipe_items_amount_positive_insert
BEFORE INSERT ON recipe_items
WHEN NEW.amount <= 0
BEGIN
    SELECT RAISE(ABORT, 'recipe_items.amount must be greater than 0');
END;

CREATE TRIGGER IF NOT EXISTS trg_recipe_items_amount_positive_update
BEFORE UPDATE OF amount ON recipe_items
WHEN NEW.amount <= 0
BEGIN
    SELECT RAISE(ABORT, 'recipe_items.amount must be greater than 0');
END;

CREATE TRIGGER IF NOT EXISTS trg_inventory_quantity_non_negative_insert
BEFORE INSERT ON inventory
WHEN NEW.quantity < 0
BEGIN
    SELECT RAISE(ABORT, 'inventory.quantity must not be negative');
END;

CREATE TRIGGER IF NOT EXISTS trg_inventory_quantity_non_negative_update
BEFORE UPDATE OF quantity ON inventory
WHEN NEW.quantity < 0
BEGIN
    SELECT RAISE(ABORT, 'inventory.quantity must not be negative');
END;

-- ---------------------------------------------------------------------
-- Clay bodies: the user's own tracked clay bodies, for comparing a
-- glaze's estimated COE against a real body's COE (crazing/shivering
-- risk -- see core/chemistry/compatibility.py). A body's COE is
-- whatever the user enters -- typically taken from a supplier data
-- sheet or their own dilatometer test. An optional recipe_id links a
-- recipe that describes the body's material mix; its oxide analysis
-- places the body on the Fabbri & Fiori clay classification diagram.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS clay_bodies (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    recipe_id           INTEGER REFERENCES recipes(id) ON DELETE SET NULL, -- optional recipe for oxide chemistry
    cone_range          TEXT DEFAULT '',                 -- e.g. "cone 5-6", free text
    coe                 REAL,                              -- value as entered, in coe_unit -- NULL if unknown
    coe_unit            TEXT NOT NULL DEFAULT '',          -- ×10⁻⁷/°C or ppm/°C; blank is an older row in the app's unit
    notes               TEXT DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Clay body test log: one fired bar per row, with the cone it was fired
-- to and the measured readings used to judge maturity. Deleting a body
-- deletes its test rows; nothing here is calculated from the chemistry.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS clay_body_tests (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    clay_body_id        INTEGER NOT NULL REFERENCES clay_bodies(id) ON DELETE CASCADE,
    cone                TEXT NOT NULL DEFAULT '',        -- e.g. "cone 6"
    water_absorption    REAL,                             -- weight %
    fired_shrinkage     REAL,                             -- linear %
    density             REAL,                             -- g/cm3
    strength            REAL,                             -- MPa
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_clay_body_tests_body ON clay_body_tests(clay_body_id, id);

-- ---------------------------------------------------------------------
-- Firings: one kiln LOAD, which can hold many firing tests.
-- A potter fires one kiln with several glazes in it; before this, every
-- firing_tests row carried its own copy of the date/cone/atmosphere/
-- schedule, so one load looked like eight unrelated firings. Tests made
-- before this table existed keep firing_id NULL and still read fine as
-- standalone firings (deliberately not guessed into groups -- two loads on
-- the same day at the same cone are normal).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS firings (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    date_fired          TEXT NOT NULL DEFAULT '',
    cone_fired          TEXT NOT NULL DEFAULT '',
    atmosphere          TEXT NOT NULL DEFAULT '',
    kiln                TEXT NOT NULL DEFAULT '',
    notes               TEXT NOT NULL DEFAULT '',
    schedule_json       TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_firings_date ON firings(date_fired DESC);

-- ---------------------------------------------------------------------
-- Inventory movements: an append-only explanation of the balance in
-- `inventory`. `inventory.quantity` stays the current balance (cheap to
-- read, and what the rest of the app already uses); this table is the
-- audit trail that answers "why is this number what it is" and lets a
-- batch deduction name itself instead of silently changing a total.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inventory_movements (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id         INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    delta               REAL NOT NULL,
    unit                TEXT NOT NULL DEFAULT 'lb',
    reason              TEXT NOT NULL DEFAULT 'adjustment',  -- opening/purchase/mixed/adjustment/correction
    note                TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_inventory_movements_material
    ON inventory_movements(material_id, id DESC);

-- ---------------------------------------------------------------------
-- Undo journal: a full copy of the user's tables taken just before a
-- bulk/destructive operation (material merge, spreadsheet import, bulk
-- tag change). These are single-shot and otherwise irreversible; the
-- journal makes them undoable without touching the append-only revision
-- history. Old points are pruned; the payload is JSON, one entry per table.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS undo_journal (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    label               TEXT NOT NULL,
    payload             TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- Glaze limit sets: named low/high oxide ranges (UMF) to check a recipe
-- against. `ranges_json` is {"CaO": {"min": 0.05, "max": 0.6}, ...}.
-- `builtin_key` is non-empty for the sets shipped with the app; those are
-- read-only (duplicate one to edit it).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS limit_sets (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    cone                TEXT NOT NULL DEFAULT '',
    ranges_json         TEXT NOT NULL DEFAULT '{}',
    notes               TEXT NOT NULL DEFAULT '',
    builtin_key         TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Saved kiln schedules: named ramp/hold programs that can be applied to a
-- firing test or load instead of retyping them every time.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kiln_schedules (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    kind                TEXT NOT NULL DEFAULT '',   -- e.g. bisque, glaze, custom
    notes               TEXT NOT NULL DEFAULT '',
    steps_json          TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Physical test records: the tests that support a food-contact or
-- durability claim (acid/leach, thermal shock, dishwasher, cutlery, a
-- measured COE, and so on). These are separate from a firing test's
-- shrinkage/absorption/defects because one recipe can be tested many
-- times, independently of firing it.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS test_records (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    firing_test_id      INTEGER REFERENCES firing_tests(id) ON DELETE SET NULL,
    test_type           TEXT NOT NULL,                 -- leach_acid, thermal_shock, ...
    date_tested         TEXT NOT NULL DEFAULT '',
    result              TEXT NOT NULL DEFAULT '',       -- pass, fail, value, inconclusive
    value               REAL,                          -- optional measured number
    unit                TEXT NOT NULL DEFAULT '',
    method              TEXT NOT NULL DEFAULT '',
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_test_records_recipe ON test_records(recipe_id, id DESC);

-- ---------------------------------------------------------------------
-- Projects: named groups of recipes (a development series, a class, a
-- production line). A recipe belongs to at most one project; NULL means
-- unfiled. Deleting a project leaves its recipes in place.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS projects (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------
-- Buckets: a batch of glaze that was mixed and is sitting in a bucket.
-- The recipe says what it is; this row says when it was mixed, how big the
-- batch was, what it measured and how much is left. Deleting a recipe takes
-- its buckets with it: a bucket whose glaze is gone cannot be weighed,
-- topped up or reprinted.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS buckets (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id           INTEGER REFERENCES recipes(id) ON DELETE CASCADE,
    mixed_on            TEXT NOT NULL DEFAULT '',    -- YYYY-MM-DD, '' = not recorded
    batch_grams         REAL,                        -- NULL = not recorded
    specific_gravity    REAL,                        -- NULL = not measured
    grams_left          REAL,                        -- NULL = not measured
    target_sg           REAL,                        -- target SG for top-ups; NULL = app default
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_buckets_recipe ON buckets(recipe_id);
"""


def _add_missing_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """`ALTER TABLE ... ADD COLUMN` for whichever of `columns` are missing.

    `CREATE TABLE IF NOT EXISTS` can't add a column to a table that already
    exists, so this is the one migration step the app needs. Each definition
    is a complete "name TYPE [DEFAULT ...]" clause whose default keeps every
    existing row valid.
    """
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
    conn.commit()


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Idempotent schema migrations, safe to run on every connection
    open. Missing TABLES/indexes (a brand new one, like firing_tests
    when Phase 5 shipped) are handled by simply re-running SCHEMA --
    every statement in it is IF NOT EXISTS, so this is a no-op on a
    database that already has them. That alone can't add a COLUMN to a
    table that already existed under an older schema version (SQLite's
    CREATE TABLE IF NOT EXISTS doesn't retroactively alter an existing
    table), which is the only reason this function needs any special-
    case logic beyond just running SCHEMA."""
    current_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current_version > SCHEMA_VERSION:
        raise RuntimeError(
            f"This database was made by a newer version of the app "
            f"(schema {current_version}; this copy supports {SCHEMA_VERSION}). "
            "Update the app before you open it."
        )

    conn.executescript(SCHEMA)
    conn.commit()

    _add_missing_columns(conn, "recipe_items", {
        "is_addition": "is_addition INTEGER NOT NULL DEFAULT 0",
    })
    # Batch size is part of the recipe (it decides every row's weight, and the
    # Inventory tab's needs), and a firing test now records the body and the
    # application it was tested on. Existing rows take the defaults.
    _add_missing_columns(conn, "recipes", {
        "amount_unit": "amount_unit TEXT NOT NULL DEFAULT 'percent'",
        "batch_weight": "batch_weight REAL NOT NULL DEFAULT 1000.0",
        "batch_weight_unit": "batch_weight_unit TEXT NOT NULL DEFAULT 'g'",
        "tags": "tags TEXT NOT NULL DEFAULT ''",
    })
    # Suppliers arrived after inventory did: the column is added in place and
    # existing stock rows simply start without a supplier.
    _add_missing_columns(conn, "phone_imports", {
        "saved_at": "saved_at INTEGER NOT NULL DEFAULT 0",
        "desktop_signature": "desktop_signature TEXT NOT NULL DEFAULT ''",
    })
    # The history gained the undo link after it shipped: an older database has
    # the table without these columns.
    _add_missing_columns(conn, "phone_import_runs", {
        "undo_point": "undo_point INTEGER NOT NULL DEFAULT 0",
        "undone_at": "undone_at TEXT NOT NULL DEFAULT ''",
        "copy_path": "copy_path TEXT NOT NULL DEFAULT ''",
        # Which fields the import changed, for the history line. A rename and
        # a new cone are named too (schema 13).
        "name_changed": "name_changed INTEGER NOT NULL DEFAULT 0",
        "cone_changed": "cone_changed INTEGER NOT NULL DEFAULT 0",
        "notes_changed": "notes_changed INTEGER NOT NULL DEFAULT 0",
        "tags_changed": "tags_changed INTEGER NOT NULL DEFAULT 0",
        "batch_changed": "batch_changed INTEGER NOT NULL DEFAULT 0",
        # Recipes the user unticked in the window (schema 14).
        "left_out": "left_out INTEGER NOT NULL DEFAULT 0",
        # Firing results and photos brought in with a phone file (schema 18).
        "firings_added": "firings_added INTEGER NOT NULL DEFAULT 0",
        "firings_existing": "firings_existing INTEGER NOT NULL DEFAULT 0",
    })
    # A clay body can link a saved recipe for its material mix (schema 19),
    # so its oxide analysis can be placed on the Fabbri & Fiori diagram.
    # A clay body COE can be entered in ppm/°C (schema 21): the row keeps the
    # value as entered and its unit. Existing rows keep a blank unit, which
    # reads as the app's ×10⁻⁷/°C unit.
    _add_missing_columns(conn, "clay_bodies", {
        "recipe_id": "recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL",
        "coe_unit": "coe_unit TEXT NOT NULL DEFAULT ''",
    })
    _add_missing_columns(conn, "inventory", {
        "supplier_id": "supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL",
    })
    # Each bucket remembers its own top-up target SG (schema 22); an older
    # bucket has none and falls back to the app-wide saved target.
    _add_missing_columns(conn, "buckets", {
        "target_sg": "target_sg REAL",
    })
    _add_missing_columns(conn, "firing_tests", {
        "clay_body_id": "clay_body_id INTEGER REFERENCES clay_bodies(id) ON DELETE SET NULL",
        "application": "application TEXT NOT NULL DEFAULT ''",
        "coats": "coats INTEGER",
        "specific_gravity": "specific_gravity REAL",
        "top_recipe_id": "top_recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL",
        "base_coats": "base_coats INTEGER",
        "top_coats": "top_coats INTEGER",
        "layer_order": "layer_order TEXT NOT NULL DEFAULT 'base_first'",
        "recipe_revision_id": "recipe_revision_id INTEGER REFERENCES recipe_revisions(id) ON DELETE SET NULL",
        "shrinkage_percent": "shrinkage_percent REAL",
        "water_absorption_percent": "water_absorption_percent REAL",
        "schedule_json": "schedule_json TEXT NOT NULL DEFAULT '[]'",
        "firing_id": "firing_id INTEGER REFERENCES firings(id) ON DELETE SET NULL",
        # Per-photo captions (schema 16). An older row has none, which reads
        # as "every photo uncaptioned" -- the photos themselves are untouched.
        "photo_captions": "photo_captions TEXT NOT NULL DEFAULT '{}'",
    })
    # Recipe lineage, a chosen result photo, and the date a batch was mixed.
    # These are written through dedicated helpers (models.set_recipe_parent,
    # set_recipe_hero_photo, set_recipe_mixed_on) rather than save_recipe, so
    # an ordinary save can never clear them.
    _add_missing_columns(conn, "recipes", {
        "parent_recipe_id": "parent_recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL",
        "hero_photo": "hero_photo TEXT NOT NULL DEFAULT ''",
        "mixed_on": "mixed_on TEXT NOT NULL DEFAULT ''",
        "project_id": "project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL",
        # Per-recipe dry-material SG for the bucket window's estimates (schema 23).
        "dry_material_sg": "dry_material_sg REAL",
    })
    _backfill_inventory_ledger(conn)
    _record_schema_version(conn)


def _backfill_inventory_ledger(conn: sqlite3.Connection) -> None:
    """Give every pre-ledger stock balance an opening movement, once.

    Runs only while the database still reports an older version, so the
    opening entries cannot be duplicated by later connections. Without this
    the ledger would claim a material has no history while `inventory` shows
    40 lb of it -- the first adjustment would then look like it came from
    nowhere.
    """
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current >= 3:
        return
    rows = conn.execute(
        "SELECT material_id, quantity, unit FROM inventory WHERE quantity != 0"
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            INSERT INTO inventory_movements (material_id, delta, unit, reason, note)
            VALUES (?, ?, ?, 'opening', 'Balance carried over when stock history was added.')
            """,
            (row["material_id"], row["quantity"], row["unit"]),
        )
    if rows:
        conn.commit()


def _record_schema_version(conn: sqlite3.Connection) -> None:
    """Stamp the current version once the additive steps above have run.

    Every migration here is `IF NOT EXISTS`/column-presence checked, so
    re-stamping is harmless; the version exists so future steps that cannot be
    expressed additively (a table rebuild, a data backfill) have a reliable
    "has this already happened?" answer.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a connection with sane defaults (foreign keys on, row factory
    set) and the schema already migrated to the current version."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        _migrate_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    """The version stamped on `conn`'s database (0 = pre-versioning)."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Create the schema if it doesn't exist yet and return an open
    connection. get_connection() already does this (see
    _migrate_schema) -- kept as its own name since it reads clearly at
    the CLI-setup call site in init_db.py."""
    return get_connection(db_path)
