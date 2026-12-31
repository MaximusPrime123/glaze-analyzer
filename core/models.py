"""
Data model + repository (CRUD) layer.

Dataclasses describe the shape of each record; the *_repository functions
do the actual SQLite reads/writes. No UI imports here — this module is
safe to reuse from a desktop app, a REST API, or a mobile front end.
"""

from __future__ import annotations

import json
import math
import sqlite3

from core.revisions import (
    formulation_of,
    has_frozen_chemistry,
    header_from_snapshot,
    snapshot_from_recipe,
)
from core.specific_gravity import MAX_DRY_MATERIAL_SG, MIN_DRY_MATERIAL_SG
from core.test_records import (
    COE_UNIT,
    TestRecord,
    coe_conversion_summary,
    coe_in_app_unit,
    coe_unit_factor,
    list_records,
)
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Iterable, Optional


def _utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string, for the *_at TEXT columns.

    Derived from a timezone-aware `datetime.now(timezone.utc)` rather than
    the deprecated `datetime.utcnow()` (which Python 3.12+ warns about and
    has scheduled for removal).

    The offset is then dropped from the *stored text* only, to keep this
    exactly in the format previous versions wrote and that existing rows
    already contain: this app's timestamps sit next to schema defaults
    based on SQLite's `datetime('now')`, so introducing a `+00:00` suffix
    partway through a column's history would mix three textual formats in
    one field. The value itself is UTC either way -- the awareness is in
    how it's obtained, not in the digits.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


@contextmanager
def _transaction(conn: sqlite3.Connection):
    """Group several statements into one atomic unit of work.

    Commits once on success; on ANY exception (including KeyboardInterrupt)
    rolls the whole group back and re-raises. That is what keeps a composite
    write -- a recipe row plus its item rows, or a replaced item list -- from
    ending up half-saved when one statement in the middle fails.

    Inside a block, use the private non-committing helpers
    (`_insert_recipe_item` / `_delete_recipe_item`), never the public
    wrappers: `add_recipe_item()` and `remove_recipe_item()` commit on their
    own and would end the transaction early.
    """
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


# =======================================================================
# Dataclasses
# =======================================================================

@dataclass
class Material:
    id: Optional[int]
    name: str
    aliases: list[str] = field(default_factory=list)
    category: str = "other"
    oxide_analysis: dict[str, float] = field(default_factory=dict)  # {"SiO2": 68.2, ...} weight %
    loi: Optional[float] = None
    cost_per_unit: Optional[float] = None
    cost_unit: str = "lb"
    usage_count: int = 0
    source_notes: str = ""
    verified: bool = False

    @staticmethod
    def from_row(row: sqlite3.Row) -> "Material":
        return Material(
            id=row["id"],
            name=row["name"],
            aliases=json.loads(row["aliases"]),
            category=row["category"],
            oxide_analysis=json.loads(row["oxide_analysis"]),
            loi=row["loi"],
            cost_per_unit=row["cost_per_unit"],
            cost_unit=row["cost_unit"],
            usage_count=row["usage_count"],
            source_notes=row["source_notes"],
            verified=bool(row["verified"]),
        )


@dataclass
class RecipeItem:
    id: Optional[int]
    recipe_id: int
    material_id: int
    amount: float
    amount_unit: str = "percent"  # 'percent' or 'grams'
    is_addition: bool = False  # True = colorant/addition on top of the base 100%, False = base glaze material
    # convenience fields populated on read (not stored in recipe_items table)
    material_name: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "RecipeItem":
        return RecipeItem(
            id=row["id"],
            recipe_id=row["recipe_id"],
            material_id=row["material_id"],
            amount=row["amount"],
            amount_unit=row["amount_unit"],
            is_addition=bool(row["is_addition"]),
            material_name=row["material_name"] if "material_name" in row.keys() else None,
        )


@dataclass
class Recipe:
    id: Optional[int]
    name: str
    target_cone: Optional[str] = None
    notes: str = ""
    date_created: Optional[str] = None
    items: list[RecipeItem] = field(default_factory=list)
    # The unit the recipe was entered under and the batch size it is mixed at.
    # Both are part of the recipe: without them, re-opening a 2000 g batch
    # recomputes every weight, the inventory verdict and the cost against
    # whatever default the editor happens to start with.
    amount_unit: str = "percent"
    batch_weight: float = 1000.0
    batch_weight_unit: str = "g"
    tags: str = ""  # comma-separated free text, normalized by normalize_tags()
    # Read-only on this dataclass: these four are written through their own
    # helpers (set_recipe_parent / set_recipe_hero_photo / set_recipe_mixed_on /
    # set_recipe_dry_material_sg) so that an ordinary save -- whose Recipe was
    # built without them -- can never silently clear them.
    parent_recipe_id: Optional[int] = None
    hero_photo: str = ""
    mixed_on: str = ""
    dry_material_sg: Optional[float] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "Recipe":
        return Recipe(
            id=row["id"],
            name=row["name"],
            target_cone=row["target_cone"],
            notes=row["notes"],
            date_created=row["date_created"],
            amount_unit=row["amount_unit"],
            batch_weight=row["batch_weight"],
            batch_weight_unit=row["batch_weight_unit"],
            tags=row["tags"],
            parent_recipe_id=row["parent_recipe_id"],
            hero_photo=row["hero_photo"],
            mixed_on=row["mixed_on"],
            dry_material_sg=row["dry_material_sg"],
        )

    def total_amount(self) -> float:
        return sum(item.amount for item in self.items)


def _json_object_column(row: sqlite3.Row, column: str) -> dict[str, str]:
    """Read a JSON-object column, tolerating a row from before it existed.

    init_db adds the column to every stored database, so the guard only covers
    a row built by hand in an older shape (and a hand-edited database).
    """
    try:
        raw = row[column]
    except (IndexError, KeyError):
        return {}
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(key): str(caption) for key, caption in value.items()}


@dataclass
class FiringTest:
    """One test-firing of a recipe (Phase 5) -- a recipe can have any
    number of these (different kiln, different load, a reformulation
    attempt), which is why this is its own table rather than fields on
    Recipe itself."""
    id: Optional[int]
    recipe_id: int
    date_fired: Optional[str] = None
    cone_fired: Optional[str] = None
    atmosphere: str = ""
    surface_result: str = ""
    defects: list[str] = field(default_factory=list)
    notes: str = ""
    photo_paths: list[str] = field(default_factory=list)  # paths relative to the db's own directory -- see core.recipe_files; list order is the display order
    # Per-photo captions, by path, so a caption stays with its own photo when
    # the list is reordered -- see core.firing_photos.
    photo_captions: dict[str, str] = field(default_factory=dict)
    created_at: Optional[str] = None
    # What it was tested ON. Crazing and shivering are properties of the
    # glaze/body pair, so a firing result is uninterpretable without it.
    clay_body_id: Optional[int] = None  # NULL = not recorded; cleared if the body is deleted
    application: str = ""  # e.g. "Dip", "Pour", "Spray" -- free text
    coats: Optional[int] = None
    specific_gravity: Optional[float] = None
    # A layered tile fires two glazes: this recipe (the base) plus a second
    # recipe on top. NULL top_recipe_id means the usual single glaze. The
    # coats of each layer decide the combined chemistry -- see core.layering.
    top_recipe_id: Optional[int] = None
    base_coats: Optional[int] = None
    top_coats: Optional[int] = None
    layer_order: str = "base_first"  # base_first or top_first
    # Which saved formulation was fired. The defect on a tile is only
    # interpretable next to the change that produced it, and the recipe may
    # have been edited since -- so the revision is stored, not assumed.
    recipe_revision_id: Optional[int] = None
    # Test-tile measurements. NULL means "not measured", never 0 -- a tile
    # that cracked and could not be measured is not a zero-shrinkage tile.
    shrinkage_percent: Optional[float] = None  # linear shrinkage, %
    water_absorption_percent: Optional[float] = None
    # The kiln schedule actually run: [{"rate_c_per_hour", "target_c", "hold_min"}, ...]
    schedule: list[dict] = field(default_factory=list)

    @staticmethod
    def from_row(row: sqlite3.Row) -> "FiringTest":
        return FiringTest(
            id=row["id"],
            recipe_id=row["recipe_id"],
            date_fired=row["date_fired"],
            cone_fired=row["cone_fired"],
            atmosphere=row["atmosphere"],
            surface_result=row["surface_result"],
            defects=json.loads(row["defects"]),
            notes=row["notes"],
            photo_paths=json.loads(row["photo_paths"]),
            photo_captions=_json_object_column(row, "photo_captions"),
            created_at=row["created_at"],
            clay_body_id=row["clay_body_id"],
            application=row["application"],
            coats=row["coats"],
            specific_gravity=row["specific_gravity"],
            top_recipe_id=row["top_recipe_id"],
            base_coats=row["base_coats"],
            top_coats=row["top_coats"],
            layer_order=row["layer_order"] or "base_first",
            recipe_revision_id=row["recipe_revision_id"],
            shrinkage_percent=row["shrinkage_percent"],
            water_absorption_percent=row["water_absorption_percent"],
            schedule=json.loads(row["schedule_json"]),
        )


@dataclass
class RecipeLogEntry:
    """Read-only aggregate view for the Recipe Log screen (Phase 5) --
    not a table of its own, just a recipe plus the pieces of it that
    the log's search/filters need. See list_recipe_log_entries()."""
    recipe: Recipe
    material_names: list[str]
    firing_tests: list[FiringTest]
    test_records: list[TestRecord] = field(default_factory=list)


@dataclass
class KilnLogEntry:
    """One firing test plus the recipe it belongs to, for the kiln log
    (every firing across every recipe, by date)."""
    firing_test: FiringTest
    recipe_id: int
    recipe_name: str
    recipe_cone: Optional[str] = None


@dataclass
class ClayBody:
    """A user-tracked clay body, for comparing a glaze's estimated COE
    against a real body's COE (see core.chemistry.compatibility). `coe`
    is whatever the user enters (a supplier data sheet figure or their
    own dilatometer reading). An optional `recipe_id` links a saved
    recipe that describes the body's material mix; its oxide analysis
    places the body on the Fabbri & Fiori diagram."""
    id: Optional[int]
    name: str
    cone_range: str = ""
    coe: Optional[float] = None  # value as entered; see coe_unit
    notes: str = ""
    recipe_id: Optional[int] = None
    # The unit `coe` was entered in (×10⁻⁷/°C, ppm/°C or ×10⁻⁶ in/in/°F).
    # Blank means an older row, which is already in the app's ×10⁻⁷/°C unit.
    coe_unit: str = ""

    @staticmethod
    def from_row(row: sqlite3.Row) -> "ClayBody":
        keys = row.keys()
        return ClayBody(
            id=row["id"],
            name=row["name"],
            cone_range=row["cone_range"],
            coe=row["coe"],
            notes=row["notes"],
            recipe_id=row["recipe_id"] if "recipe_id" in keys else None,
            coe_unit=row["coe_unit"] if "coe_unit" in keys else "",
        )


def clay_body_coe_in_app_unit(body: ClayBody) -> Optional[float]:
    """The clay body's COE in the app's ×10⁻⁷/°C unit, or None if unusable.

    A blank unit is an older row and is already in the app's unit, so it is
    returned unchanged. A ppm/°C or ×10⁻⁶ in/in/°F value converts by the same
    factor and the same positive-number rule as a measured glaze COE.
    """
    if body.coe is None:
        return None
    value = float(body.coe)
    if not math.isfinite(value):
        return None
    unit = (body.coe_unit or "").strip() or COE_UNIT
    factor = coe_unit_factor(unit)
    if factor is None:
        return None
    if factor == 1.0:
        return value
    return coe_in_app_unit(value, unit)


def clay_body_coe_conversion_note(body: ClayBody) -> str:
    """A plain sentence saying the body COE was converted, or ''."""
    unit = (body.coe_unit or "").strip() or COE_UNIT
    summary = coe_conversion_summary(body.coe, unit)
    return f"Clay body COE was {summary}." if summary else ""

@dataclass
class InventoryItem:
    id: Optional[int]
    material_id: int
    quantity: float
    unit: str = "lb"
    reorder_threshold: Optional[float] = None
    material_name: Optional[str] = None
    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "InventoryItem":
        keys = row.keys()
        return InventoryItem(
            id=row["id"],
            material_id=row["material_id"],
            quantity=row["quantity"],
            unit=row["unit"],
            reorder_threshold=row["reorder_threshold"],
            material_name=row["material_name"] if "material_name" in keys else None,
            supplier_id=row["supplier_id"] if "supplier_id" in keys else None,
            supplier_name=row["supplier_name"] if "supplier_name" in keys else None,
        )


# =======================================================================
# Materials repository
# =======================================================================

def add_material(conn: sqlite3.Connection, m: Material) -> int:
    cur = conn.execute(
        """
        INSERT INTO materials
            (name, aliases, category, oxide_analysis, loi, cost_per_unit,
             cost_unit, usage_count, source_notes, verified)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            m.name,
            json.dumps(m.aliases),
            m.category,
            json.dumps(m.oxide_analysis),
            m.loi,
            m.cost_per_unit,
            m.cost_unit,
            m.usage_count,
            m.source_notes,
            int(m.verified),
        ),
    )
    conn.commit()
    return cur.lastrowid


def get_material(conn: sqlite3.Connection, material_id: int) -> Optional[Material]:
    row = conn.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    return Material.from_row(row) if row else None


def get_material_by_name(conn: sqlite3.Connection, name: str) -> Optional[Material]:
    row = conn.execute("SELECT * FROM materials WHERE name = ?", (name,)).fetchone()
    return Material.from_row(row) if row else None


def list_materials(
    conn: sqlite3.Connection,
    category: Optional[str] = None,
    order_by_usage: bool = False,
) -> list[Material]:
    query = "SELECT * FROM materials"
    params: tuple = ()
    if category:
        query += " WHERE category = ?"
        params = (category,)
    query += " ORDER BY usage_count DESC, name ASC" if order_by_usage else " ORDER BY name ASC"
    rows = conn.execute(query, params).fetchall()
    return [Material.from_row(r) for r in rows]


def search_materials(conn: sqlite3.Connection, query: str) -> list[Material]:
    """Match on name or aliases (simple substring match, case-insensitive)."""
    like = f"%{query.lower()}%"
    rows = conn.execute(
        "SELECT * FROM materials WHERE lower(name) LIKE ? OR lower(aliases) LIKE ? "
        "ORDER BY usage_count DESC, name ASC",
        (like, like),
    ).fetchall()
    return [Material.from_row(r) for r in rows]


def update_material(conn: sqlite3.Connection, m: Material) -> None:
    if m.id is None:
        raise ValueError("Material.id is required for update_material")
    conn.execute(
        """
        UPDATE materials SET
            name = ?, aliases = ?, category = ?, oxide_analysis = ?, loi = ?,
            cost_per_unit = ?, cost_unit = ?, usage_count = ?, source_notes = ?,
            verified = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            m.name,
            json.dumps(m.aliases),
            m.category,
            json.dumps(m.oxide_analysis),
            m.loi,
            m.cost_per_unit,
            m.cost_unit,
            m.usage_count,
            m.source_notes,
            int(m.verified),
            _utc_now_iso(),
            m.id,
        ),
    )
    conn.commit()


def increment_usage(conn: sqlite3.Connection, material_id: int) -> None:
    """Bump a material's usage counter — used by the Phase 3 autocomplete to
    push frequently-used materials to the top of the dropdown."""
    conn.execute(
        "UPDATE materials SET usage_count = usage_count + 1 WHERE id = ?",
        (material_id,),
    )
    conn.commit()


def delete_material(conn: sqlite3.Connection, material_id: int) -> None:
    conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))
    conn.commit()


def material_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS c FROM materials").fetchone()["c"]


# =======================================================================
# Recipes repository
# =======================================================================

def add_recipes(conn: sqlite3.Connection, recipes: list[Recipe]) -> list[int]:
    """Insert several NEW recipes, each with its items, as ONE transaction.

    All-or-nothing: if any recipe or any of its items fails (an invalid
    amount_unit, a material_id with no matching material), the whole batch is
    rolled back and nothing is saved. That is what the line-blend and
    triaxial dialogs need -- a half-saved blend series is worse than none.
    `r.id` is ignored on every entry, so the returned ids are always fresh and
    are in the order the recipes were given.
    """
    recipe_ids: list[int] = []
    with _transaction(conn):
        for r in recipes:
            recipe_ids.append(
                _write_recipe(
                    conn,
                    replace(r, id=None),
                    [(i.material_id, i.amount, i.amount_unit, i.is_addition) for i in r.items],
                )
            )
    return recipe_ids


def add_recipe(conn: sqlite3.Connection, r: Recipe) -> int:
    """Insert ONE new recipe and its items as one transaction -- a one-recipe
    add_recipes(). `r.id` is ignored and the returned id is always fresh."""
    return add_recipes(conn, [r])[0]


def _insert_recipe_item(
    conn: sqlite3.Connection,
    recipe_id: int,
    material_id: int,
    amount: float,
    amount_unit: str = "percent",
    is_addition: bool = False,
) -> int:
    """Upsert one recipe_items row WITHOUT committing -- the caller owns the
    transaction (see _transaction). `add_recipe_item` is the public,
    self-committing wrapper for single-row callers."""
    if amount_unit not in ("percent", "grams"):
        raise ValueError("amount_unit must be 'percent' or 'grams'")
    cur = conn.execute(
        """
        INSERT INTO recipe_items (recipe_id, material_id, amount, amount_unit, is_addition)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(recipe_id, material_id) DO UPDATE SET
            amount = excluded.amount, amount_unit = excluded.amount_unit,
            is_addition = excluded.is_addition
        """,
        (recipe_id, material_id, amount, amount_unit, int(is_addition)),
    )
    return cur.lastrowid


def add_recipe_item(
    conn: sqlite3.Connection,
    recipe_id: int,
    material_id: int,
    amount: float,
    amount_unit: str = "percent",
    is_addition: bool = False,
) -> int:
    """Add/replace a single item and commit it. For a whole-recipe save use
    save_recipe(), which writes this row inside the recipe's own transaction."""
    row_id = _insert_recipe_item(conn, recipe_id, material_id, amount, amount_unit, is_addition)
    conn.commit()
    return row_id


def _replace_recipe_items(
    conn: sqlite3.Connection,
    recipe_id: int,
    items: list[tuple[int, float, str, bool]],
) -> None:
    """Delete items no longer present, upsert the rest. Does NOT commit --
    the caller owns the transaction.

    Run inside one, the deletes roll back with any later failure: the recipe
    keeps exactly the item list it had before the call, never a mix of old
    and new rows."""
    existing_rows = conn.execute(
        "SELECT material_id FROM recipe_items WHERE recipe_id = ?", (recipe_id,)
    ).fetchall()
    existing_ids = {row["material_id"] for row in existing_rows}
    new_ids = {material_id for material_id, _, _, _ in items}

    for material_id in existing_ids - new_ids:
        _delete_recipe_item(conn, recipe_id, material_id)
    for material_id, amount, amount_unit, is_addition in items:
        _insert_recipe_item(conn, recipe_id, material_id, amount, amount_unit, is_addition)


def _write_recipe(
    conn: sqlite3.Connection,
    r: Recipe,
    items: list[tuple[int, float, str, bool]],
) -> int:
    """Insert (when r.id is None) or update the recipe row, then replace its
    item list. Does NOT commit -- the caller owns the transaction."""
    if r.id is None:
        recipe_id = conn.execute(
            "INSERT INTO recipes (name, target_cone, notes, amount_unit, batch_weight, "
            "batch_weight_unit, tags) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                r.name,
                r.target_cone,
                r.notes,
                r.amount_unit,
                r.batch_weight,
                r.batch_weight_unit,
                normalize_tags(r.tags),
            ),
        ).lastrowid
    else:
        conn.execute(
            "UPDATE recipes SET name = ?, target_cone = ?, notes = ?, amount_unit = ?, "
            "batch_weight = ?, batch_weight_unit = ?, tags = ?, updated_at = ? WHERE id = ?",
            (
                r.name,
                r.target_cone,
                r.notes,
                r.amount_unit,
                r.batch_weight,
                r.batch_weight_unit,
                normalize_tags(r.tags),
                _utc_now_iso(),
                r.id,
            ),
        )
        recipe_id = r.id
    _replace_recipe_items(conn, recipe_id, items)
    _record_recipe_revision(conn, recipe_id)
    return recipe_id


def save_recipe(
    conn: sqlite3.Connection,
    r: Recipe,
    items: list[tuple[int, float, str, bool]],
) -> int:
    """Save a recipe's own fields AND its full item list as ONE transaction.

    This is what the recipe editor's Save button calls. Splitting it into two
    self-committing calls -- one for the header, one for the items -- leaves a
    window where a failure (an invalid amount_unit, a material_id with no
    matching material, a disk error) commits the rename but not the
    formulation, so the database holds a renamed recipe with its previous
    item list.

    `r.id is None` inserts a brand-new recipe; otherwise the existing row is
    updated (and its updated_at bumped). `items` is a list of
    (material_id, amount, amount_unit, is_addition) tuples describing the
    complete item list. Returns the recipe id (the new one when inserting)
    and rolls everything back if any part fails.

    This is the only entry point that writes a recipe's fields together with
    its items; add_recipe() is a create-only adapter over it. No committing
    "update just the header" helper is exported on purpose -- that call is
    what made the editor's save non-atomic.
    """
    with _transaction(conn):
        return _write_recipe(conn, r, items)


@dataclass
class RecipeRevision:
    """One saved state of a recipe -- see core.revisions for the snapshot shape."""

    id: int
    recipe_id: int
    saved_at: str
    snapshot: dict

    @staticmethod
    def from_row(row: sqlite3.Row) -> "RecipeRevision":
        return RecipeRevision(
            id=row["id"],
            recipe_id=row["recipe_id"],
            saved_at=row["saved_at"],
            snapshot=json.loads(row["snapshot"]),
        )


def list_recipe_revisions(conn: sqlite3.Connection, recipe_id: int) -> list[RecipeRevision]:
    """Every recorded state of a recipe, newest first."""
    rows = conn.execute(
        "SELECT * FROM recipe_revisions WHERE recipe_id = ? ORDER BY id DESC", (recipe_id,)
    ).fetchall()
    return [RecipeRevision.from_row(row) for row in rows]


def get_recipe_revision(conn: sqlite3.Connection, revision_id: int) -> Optional[RecipeRevision]:
    row = conn.execute("SELECT * FROM recipe_revisions WHERE id = ?", (revision_id,)).fetchone()
    return RecipeRevision.from_row(row) if row else None


def restore_recipe_revision(conn: sqlite3.Connection, revision_id: int) -> int:
    """Write a revision's formulation back over its recipe; returns the id.

    The restore is itself a normal save, so it records a new revision: undoing
    a restore is just restoring the newer entry, and nothing is ever lost.
    Raises ValueError if the revision is gone or one of its materials no longer
    exists (the FK would refuse the insert anyway -- saying so is clearer).
    """
    revision = get_recipe_revision(conn, revision_id)
    if revision is None:
        raise ValueError(f"Revision {revision_id} does not exist")
    header = header_from_snapshot(revision.snapshot)
    items = [
        (item["material_id"], item["amount"], item["amount_unit"], bool(item["is_addition"]))
        for item in revision.snapshot.get("items", [])
    ]
    return save_recipe(conn, Recipe(id=revision.recipe_id, **header), items)


def duplicate_recipe(
    conn: sqlite3.Connection,
    recipe_id: int,
    new_name: Optional[str] = None,
) -> int:
    """Copy a recipe (and only the recipe -- no firing history or photos).

    Returns the new recipe's id. The name gets a "(copy)" suffix, and a numeric
    one after that if that name is taken, so duplicating twice never collides.
    """
    source = get_recipe(conn, recipe_id)
    if source is None:
        raise ValueError(f"Recipe {recipe_id} does not exist")
    base_name = (new_name or f"{source.name} (copy)").strip()
    existing_names = {r.name for r in list_recipes(conn)}
    candidate = base_name
    counter = 2
    while candidate in existing_names:
        candidate = f"{base_name} {counter}"
        counter += 1
    items = [
        (item.material_id, item.amount, item.amount_unit, item.is_addition)
        for item in source.items
    ]
    copy = Recipe(
        id=None,
        name=candidate,
        target_cone=source.target_cone,
        notes=source.notes,
        amount_unit=source.amount_unit,
        batch_weight=source.batch_weight,
        batch_weight_unit=source.batch_weight_unit,
        tags=source.tags,
    )
    new_id = save_recipe(conn, copy, items)
    if source.dry_material_sg is not None:
        set_recipe_dry_material_sg(conn, new_id, source.dry_material_sg)
    return new_id


def set_inventory_quantities(
    conn: sqlite3.Connection,
    updates: list[tuple[int, float, str]],
    reason: str = "adjustment",
    note: str = "",
) -> None:
    """Set several inventory rows' (quantity, unit) in ONE transaction.

    Used by the Inventory tab's "subtract this batch from stock": a failure
    partway through must not leave some materials deducted and not others.
    Only rows that already exist are updated -- this never creates an
    inventory record for a material that wasn't tracked.

    Each changed quantity also writes an `inventory_movements` row carrying
    the delta, so the audit trail explains the new balance instead of only
    recording it. `reason` names the operation ("mixed" for a batch
    deduction, the default for a hand-entered correction).
    """
    with _transaction(conn):
        for material_id, quantity, unit in updates:
            row = conn.execute(
                "SELECT quantity, unit FROM inventory WHERE material_id = ?",
                (material_id,),
            ).fetchone()
            if row is None:
                continue
            movement_note = note
            if row["unit"] != unit:
                # A unit change is a reset in the new unit: the old and new
                # numbers are not comparable (same rule as record_stock_edit).
                delta = float(quantity)
                movement_note = (
                    (note + " " if note else "")
                    + f"Unit changed from {row['unit']} to {unit}."
                )
            else:
                delta = float(quantity) - float(row["quantity"])
            conn.execute(
                "UPDATE inventory SET quantity = ?, unit = ?, updated_at = ? WHERE material_id = ?",
                (quantity, unit, _utc_now_iso(), material_id),
            )
            if delta or row["unit"] != unit:
                conn.execute(
                    """
                    INSERT INTO inventory_movements (material_id, delta, unit, reason, note)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (material_id, delta, unit, reason, movement_note),
                )


def normalize_tags(tags: str) -> str:
    """Store tags consistently: trimmed, lower-case, comma-separated, unique.

    Kept as text rather than a join table because tags are free-form labels the
    user types in one field; the sidebar search splits them again with
    split_tags().
    """
    seen: list[str] = []
    for tag in (tags or "").split(","):
        clean = tag.strip().lower()
        if clean and clean not in seen:
            seen.append(clean)
    return ",".join(seen)


def split_tags(tags: str) -> list[str]:
    """The individual tags stored in a recipe's `tags` field."""
    return [tag for tag in normalize_tags(tags).split(",") if tag]


def _record_recipe_revision(conn: sqlite3.Connection, recipe_id: int) -> bool:
    """Append a revision row if this save actually changed the formulation.

    Does NOT commit -- save_recipe() owns the transaction, so a revision and
    the state it records are written together or not at all. A save that
    changes nothing (pressing Save twice) adds no row, so the history stays a
    list of real edits instead of a list of button presses.
    """
    snapshot_json = _recipe_snapshot_json(conn, recipe_id)
    latest = conn.execute(
        "SELECT id, snapshot FROM recipe_revisions WHERE recipe_id = ? ORDER BY id DESC LIMIT 1",
        (recipe_id,),
    ).fetchone()
    if latest is not None:
        previous = json.loads(latest["snapshot"])
        if formulation_of(previous) == formulation_of(json.loads(snapshot_json)):
            # Same formulation. If this revision predates frozen chemistry,
            # upgrade it in place rather than appending a row that would read
            # as an edit. An already-frozen revision is left alone: its whole
            # point is that later library changes must not touch it.
            if not has_frozen_chemistry(previous):
                conn.execute(
                    "UPDATE recipe_revisions SET snapshot = ? WHERE id = ?",
                    (snapshot_json, latest["id"]),
                )
            return False
    conn.execute(
        "INSERT INTO recipe_revisions (recipe_id, snapshot) VALUES (?, ?)",
        (recipe_id, snapshot_json),
    )
    return True


def _recipe_snapshot_json(conn: sqlite3.Connection, recipe_id: int) -> str:
    """Serialize a recipe together with the analyses its chemistry used.

    The analyses are read here, at save time, precisely so the revision keeps
    the inputs it was predicted from (see core.revisions). A material that no
    longer exists simply contributes no entry -- the item and its saved name
    still appear, which is the honest record of what was mixed.
    """
    recipe = get_recipe(conn, recipe_id)
    if recipe is None:
        raise ValueError(f"Recipe {recipe_id} does not exist")
    material_ids = sorted({item.material_id for item in recipe.items})
    analyses: dict[int, dict[str, object]] = {}
    if material_ids:
        placeholders = ",".join("?" for _ in material_ids)
        rows = conn.execute(
            f"SELECT id, name, oxide_analysis, loi FROM materials WHERE id IN ({placeholders})",
            material_ids,
        ).fetchall()
        analyses = {
            row["id"]: {
                "name": row["name"],
                "oxide_analysis": json.loads(row["oxide_analysis"]),
                "loi": row["loi"],
            }
            for row in rows
        }
    snapshot = snapshot_from_recipe(recipe, analyses=analyses)
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"))


def get_recipe(conn: sqlite3.Connection, recipe_id: int) -> Optional[Recipe]:
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        return None
    recipe = Recipe.from_row(row)
    item_rows = conn.execute(
        """
        SELECT ri.*, m.name AS material_name
        FROM recipe_items ri
        JOIN materials m ON m.id = ri.material_id
        WHERE ri.recipe_id = ?
        ORDER BY ri.amount DESC
        """,
        (recipe_id,),
    ).fetchall()
    recipe.items = [RecipeItem.from_row(r) for r in item_rows]
    return recipe


def list_recipes(conn: sqlite3.Connection) -> list[Recipe]:
    # id breaks a tie on date_created, which datetime('now') gives to the
    # second: two recipes saved in the same second come back newest first,
    # in a fixed order rather than whatever the table happens to return.
    rows = conn.execute("SELECT * FROM recipes ORDER BY date_created DESC, id DESC").fetchall()
    return [Recipe.from_row(r) for r in rows]


def recipe_names_in_use(conn: sqlite3.Connection, names: Iterable[str]) -> set[str]:
    """Which of `names` already belong to a saved recipe.

    Blend dialogs use this to refuse a second identical batch before asking
    the user to confirm it -- recipe names are not unique in the schema, and
    silently creating duplicate names makes the library ambiguous.
    """
    wanted = list(dict.fromkeys(names))
    if not wanted:
        return set()
    placeholders = ",".join("?" for _ in wanted)
    rows = conn.execute(
        f"SELECT name FROM recipes WHERE name IN ({placeholders})", wanted
    ).fetchall()
    return {row["name"] for row in rows}


def delete_recipe(conn: sqlite3.Connection, recipe_id: int) -> None:
    """Deletes the recipe and (via ON DELETE CASCADE) its recipe_items
    and firing_tests rows, then removes its on-disk file folder (Phase
    5 firing-test photos) in one step -- see core.recipe_files.

    The database delete runs inside _transaction, so it is all-or-nothing: a
    failure rolls back and leaves the recipe (and its items and firing tests)
    exactly as they were. The folder removal happens only after that commits,
    so a failure there can never leave the database in a half-deleted state."""
    with _transaction(conn):
        conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    from core.recipe_files import delete_recipe_folder

    delete_recipe_folder(conn, recipe_id)


def _delete_recipe_item(conn: sqlite3.Connection, recipe_id: int, material_id: int) -> None:
    """Delete one recipe_items row WITHOUT committing -- the caller owns the
    transaction (see _transaction)."""
    conn.execute(
        "DELETE FROM recipe_items WHERE recipe_id = ? AND material_id = ?",
        (recipe_id, material_id),
    )


def remove_recipe_item(conn: sqlite3.Connection, recipe_id: int, material_id: int) -> None:
    """Remove a single item and commit it."""
    _delete_recipe_item(conn, recipe_id, material_id)
    conn.commit()


# =======================================================================
# Firing tests repository (Phase 5)
# =======================================================================

def _insert_firing_test(conn: sqlite3.Connection, ft: FiringTest) -> int:
    """Insert one firing test row WITHOUT committing -- the caller owns the
    transaction (see _transaction). `add_firing_test` is the public wrapper."""
    cur = conn.execute(
        """
        INSERT INTO firing_tests
            (recipe_id, date_fired, cone_fired, atmosphere, surface_result, defects, notes, photo_paths,
             photo_captions, clay_body_id, application, coats, specific_gravity, top_recipe_id,
             base_coats, top_coats, layer_order, recipe_revision_id,
             shrinkage_percent, water_absorption_percent, schedule_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ft.recipe_id,
            ft.date_fired,
            ft.cone_fired,
            ft.atmosphere,
            ft.surface_result,
            json.dumps(ft.defects),
            ft.notes,
            json.dumps(ft.photo_paths),
            json.dumps(ft.photo_captions),
            ft.clay_body_id,
            ft.application,
            ft.coats,
            ft.specific_gravity,
            ft.top_recipe_id,
            ft.base_coats,
            ft.top_coats,
            ft.layer_order or "base_first",
            ft.recipe_revision_id,
            ft.shrinkage_percent,
            ft.water_absorption_percent,
            json.dumps(ft.schedule),
        ),
    )
    return cur.lastrowid


def add_firing_test(conn: sqlite3.Connection, ft: FiringTest) -> int:
    firing_test_id = _insert_firing_test(conn, ft)
    conn.commit()
    return firing_test_id


def get_firing_test(conn: sqlite3.Connection, firing_test_id: int) -> Optional[FiringTest]:
    row = conn.execute("SELECT * FROM firing_tests WHERE id = ?", (firing_test_id,)).fetchone()
    return FiringTest.from_row(row) if row else None


def list_firing_tests(conn: sqlite3.Connection, recipe_id: int) -> list[FiringTest]:
    """Most recently fired first; undated entries (NULL date_fired)
    sort after every dated one -- SQLite orders NULL as the smallest
    value, so DESC naturally puts them last."""
    rows = conn.execute(
        "SELECT * FROM firing_tests WHERE recipe_id = ? "
        "ORDER BY date_fired DESC, created_at DESC, id DESC",
        (recipe_id,),
    ).fetchall()
    return [FiringTest.from_row(r) for r in rows]


def list_all_firing_tests(conn: sqlite3.Connection) -> list[KilnLogEntry]:
    """Every firing test in the library, newest fired first, with its
    recipe attached -- the kiln log's source. Undated tests sort last."""
    rows = conn.execute(
        """
        SELECT ft.*, r.name AS recipe_name, r.target_cone AS recipe_cone
        FROM firing_tests ft
        JOIN recipes r ON r.id = ft.recipe_id
        ORDER BY ft.date_fired DESC, ft.created_at DESC, ft.id DESC
        """
    ).fetchall()
    return [
        KilnLogEntry(
            firing_test=FiringTest.from_row(row),
            recipe_id=row["recipe_id"],
            recipe_name=row["recipe_name"],
            recipe_cone=row["recipe_cone"],
        )
        for row in rows
    ]


def latest_recipe_revision_id(conn: sqlite3.Connection, recipe_id: int) -> Optional[int]:
    """Id of the newest recorded revision, or None before the first save."""
    row = conn.execute(
        "SELECT id FROM recipe_revisions WHERE recipe_id = ? ORDER BY id DESC LIMIT 1",
        (recipe_id,),
    ).fetchone()
    return row["id"] if row else None


def update_firing_test(conn: sqlite3.Connection, ft: FiringTest) -> None:
    if ft.id is None:
        raise ValueError("FiringTest.id is required for update_firing_test")
    conn.execute(
        """
        UPDATE firing_tests SET
            date_fired = ?, cone_fired = ?, atmosphere = ?, surface_result = ?,
            defects = ?, notes = ?, photo_paths = ?, photo_captions = ?,
            clay_body_id = ?, application = ?, coats = ?, specific_gravity = ?,
            top_recipe_id = ?, base_coats = ?, top_coats = ?, layer_order = ?,
            recipe_revision_id = ?, shrinkage_percent = ?, water_absorption_percent = ?,
            schedule_json = ?
        WHERE id = ?
        """,
        (
            ft.date_fired,
            ft.cone_fired,
            ft.atmosphere,
            ft.surface_result,
            json.dumps(ft.defects),
            ft.notes,
            json.dumps(ft.photo_paths),
            json.dumps(ft.photo_captions),
            ft.clay_body_id,
            ft.application,
            ft.coats,
            ft.specific_gravity,
            ft.top_recipe_id,
            ft.base_coats,
            ft.top_coats,
            ft.layer_order or "base_first",
            ft.recipe_revision_id,
            ft.shrinkage_percent,
            ft.water_absorption_percent,
            json.dumps(ft.schedule),
            ft.id,
        ),
    )
    conn.commit()


def delete_firing_test(conn: sqlite3.Connection, firing_test_id: int) -> None:
    conn.execute("DELETE FROM firing_tests WHERE id = ?", (firing_test_id,))
    conn.commit()


# =======================================================================
# Recipe Log (Phase 5) -- read-only aggregate view
# =======================================================================

def list_recipe_log_entries(conn: sqlite3.Connection) -> list[RecipeLogEntry]:
    """One RecipeLogEntry per recipe, with its materials-used and full
    firing-test history attached, for the Recipe Log screen's
    search/filter to work against. Recipe counts in an app like this
    are small (a hobbyist's personal formulation log, not a production
    database), so the straightforward per-recipe get_recipe()/
    list_firing_tests() calls here favor simplicity over the query
    consolidation a much larger dataset would call for."""
    entries = []
    for summary in list_recipes(conn):
        full = get_recipe(conn, summary.id)
        material_names = [item.material_name for item in full.items if item.material_name]
        firing_tests = list_firing_tests(conn, summary.id)
        test_records = list_records(conn, summary.id)
        entries.append(
            RecipeLogEntry(
                recipe=full,
                material_names=material_names,
                firing_tests=firing_tests,
                test_records=test_records,
            )
        )
    return entries


# =======================================================================
# Clay bodies repository
# =======================================================================

def add_clay_body(conn: sqlite3.Connection, cb: ClayBody) -> int:
    cur = conn.execute(
        "INSERT INTO clay_bodies (name, recipe_id, cone_range, coe, coe_unit, notes) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (cb.name, cb.recipe_id, cb.cone_range, cb.coe, cb.coe_unit, cb.notes),
    )
    conn.commit()
    return cur.lastrowid


def get_clay_body(conn: sqlite3.Connection, clay_body_id: int) -> Optional[ClayBody]:
    row = conn.execute("SELECT * FROM clay_bodies WHERE id = ?", (clay_body_id,)).fetchone()
    return ClayBody.from_row(row) if row else None


def list_clay_bodies(conn: sqlite3.Connection) -> list[ClayBody]:
    rows = conn.execute("SELECT * FROM clay_bodies ORDER BY name ASC").fetchall()
    return [ClayBody.from_row(r) for r in rows]


def update_clay_body(conn: sqlite3.Connection, cb: ClayBody) -> None:
    if cb.id is None:
        raise ValueError("ClayBody.id is required for update_clay_body")
    conn.execute(
        "UPDATE clay_bodies SET name = ?, recipe_id = ?, cone_range = ?, coe = ?, "
        "coe_unit = ?, notes = ?, updated_at = ? WHERE id = ?",
        (cb.name, cb.recipe_id, cb.cone_range, cb.coe, cb.coe_unit, cb.notes, _utc_now_iso(), cb.id),
    )
    conn.commit()


def delete_clay_body(conn: sqlite3.Connection, clay_body_id: int) -> None:
    conn.execute("DELETE FROM clay_bodies WHERE id = ?", (clay_body_id,))
    conn.commit()


# =======================================================================
# Inventory repository
# =======================================================================

def upsert_inventory(
    conn: sqlite3.Connection,
    material_id: int,
    quantity: float,
    unit: str = "lb",
    reorder_threshold: Optional[float] = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO inventory (material_id, quantity, unit, reorder_threshold, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(material_id) DO UPDATE SET
            quantity = excluded.quantity,
            unit = excluded.unit,
            reorder_threshold = excluded.reorder_threshold,
            updated_at = excluded.updated_at
        """,
        (material_id, quantity, unit, reorder_threshold, _utc_now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def get_inventory_item(conn: sqlite3.Connection, material_id: int) -> Optional[InventoryItem]:
    row = conn.execute(
        """
        SELECT inv.*, m.name AS material_name, s.name AS supplier_name
        FROM inventory inv
        JOIN materials m ON m.id = inv.material_id
        LEFT JOIN suppliers s ON s.id = inv.supplier_id
        WHERE inv.material_id = ?
        """,
        (material_id,),
    ).fetchone()
    return InventoryItem.from_row(row) if row else None


def list_inventory(conn: sqlite3.Connection) -> list[InventoryItem]:
    rows = conn.execute(
        """
        SELECT inv.*, m.name AS material_name, s.name AS supplier_name
        FROM inventory inv
        JOIN materials m ON m.id = inv.material_id
        LEFT JOIN suppliers s ON s.id = inv.supplier_id
        ORDER BY m.name ASC
        """
    ).fetchall()
    return [InventoryItem.from_row(r) for r in rows]


def list_low_stock(conn: sqlite3.Connection) -> list[InventoryItem]:
    rows = conn.execute(
        """
        SELECT inv.*, m.name AS material_name, s.name AS supplier_name
        FROM inventory inv
        JOIN materials m ON m.id = inv.material_id
        LEFT JOIN suppliers s ON s.id = inv.supplier_id
        WHERE inv.reorder_threshold IS NOT NULL
          AND inv.quantity <= inv.reorder_threshold
        ORDER BY m.name ASC
        """
    ).fetchall()
    return [InventoryItem.from_row(r) for r in rows]


def remove_inventory_item(conn: sqlite3.Connection, material_id: int) -> None:
    conn.execute("DELETE FROM inventory WHERE material_id = ?", (material_id,))
    conn.commit()


# =======================================================================
# Recipe lineage, hero photo, batch date and dry-material SG
#
# Kept out of save_recipe() on purpose: a Recipe built by the editor carries
# none of these (they are read-only on the dataclass), so writing them on
# every save would clear them. These setters are the only writers.
# =======================================================================

def set_recipe_parent(
    conn: sqlite3.Connection, recipe_id: int, parent_id: Optional[int]
) -> None:
    if parent_id is not None and parent_id == recipe_id:
        raise ValueError("a recipe cannot be its own parent")
    conn.execute(
        "UPDATE recipes SET parent_recipe_id = ?, updated_at = ? WHERE id = ?",
        (parent_id, _utc_now_iso(), recipe_id),
    )
    conn.commit()


def set_recipe_hero_photo(conn: sqlite3.Connection, recipe_id: int, photo_path: str) -> None:
    """Pick the photo that represents this recipe in lists and labels."""
    conn.execute(
        "UPDATE recipes SET hero_photo = ?, updated_at = ? WHERE id = ?",
        (photo_path or "", _utc_now_iso(), recipe_id),
    )
    conn.commit()


def set_recipe_mixed_on(conn: sqlite3.Connection, recipe_id: int, mixed_on: str) -> None:
    conn.execute(
        "UPDATE recipes SET mixed_on = ?, updated_at = ? WHERE id = ?",
        (mixed_on or "", _utc_now_iso(), recipe_id),
    )
    conn.commit()


def set_recipe_dry_material_sg(
    conn: sqlite3.Connection, recipe_id: int, dry_material_sg: Optional[float]
) -> None:
    """The dry-material SG used for this recipe's top-up hint."""
    if dry_material_sg is not None and (
        not math.isfinite(dry_material_sg)
        or not MIN_DRY_MATERIAL_SG <= dry_material_sg <= MAX_DRY_MATERIAL_SG
    ):
        raise ValueError(
            f"Dry material SG should be between {MIN_DRY_MATERIAL_SG:g} and {MAX_DRY_MATERIAL_SG:g}."
        )
    cursor = conn.execute(
        "UPDATE recipes SET dry_material_sg = ?, updated_at = ? WHERE id = ?",
        (dry_material_sg, _utc_now_iso(), recipe_id),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError("That recipe is no longer in the database.")


def recipe_children(conn: sqlite3.Connection, recipe_id: int) -> list[Recipe]:
    rows = conn.execute(
        "SELECT * FROM recipes WHERE parent_recipe_id = ? ORDER BY name ASC", (recipe_id,)
    ).fetchall()
    return [Recipe.from_row(row) for row in rows]


def recipe_root(conn: sqlite3.Connection, recipe_id: int) -> int:
    """The ancestor with no parent of `recipe_id`'s variant family.

    Guards against a cycle (only reachable by hand-editing the database) by
    stopping after visiting every recipe once.
    """
    seen = {recipe_id}
    current = recipe_id
    while True:
        row = conn.execute(
            "SELECT parent_recipe_id FROM recipes WHERE id = ?", (current,)
        ).fetchone()
        parent = row["parent_recipe_id"] if row else None
        if parent is None or parent in seen:
            return current
        seen.add(parent)
        current = parent


def recipe_family(conn: sqlite3.Connection, recipe_id: int) -> list[Recipe]:
    """The root of this recipe's family plus every descendant, breadth-first.

    Used by the variants screen: a line blend's generated steps are all
    children of the saved root, and a step that is later edited into a keeper
    can itself gain children.
    """
    root_id = recipe_root(conn, recipe_id)
    root = get_recipe(conn, root_id)
    if root is None:
        return []
    family: list[Recipe] = [root]
    queue = [root_id]
    seen = {root_id}
    while queue:
        current = queue.pop(0)
        for child in recipe_children(conn, current):
            if child.id in seen:
                continue
            seen.add(child.id)
            family.append(child)
            queue.append(child.id)
    return family


# =======================================================================
# Tags -- the recipes.tags column is free text, so these are the bulk
# operations that keep it manageable (rename one tag everywhere, add a tag
# to a selection, drop one).
# =======================================================================

def all_tags(conn: sqlite3.Connection) -> list[str]:
    """Every distinct tag in use, with how many recipes carry it."""
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT tags FROM recipes"):
        for tag in split_tags(row["tags"]):
            counts[tag] = counts.get(tag, 0) + 1
    return sorted(counts, key=lambda tag: (-counts[tag], tag))


def tag_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT tags FROM recipes"):
        for tag in split_tags(row["tags"]):
            counts[tag] = counts.get(tag, 0) + 1
    return dict(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))


def _write_tags(conn: sqlite3.Connection, recipe_id: int, tags: list[str]) -> None:
    conn.execute(
        "UPDATE recipes SET tags = ?, updated_at = ? WHERE id = ?",
        (normalize_tags(",".join(tags)), _utc_now_iso(), recipe_id),
    )


def rename_tag(conn: sqlite3.Connection, old: str, new: str) -> int:
    """Rename `old` to `new` on every recipe that has it; returns the count.

    If a recipe already carries `new`, the two collapse into one tag instead of
    being stored twice. Refuses an empty name or a pure no-op.
    """
    old_tag = normalize_tags(old)
    new_tag = normalize_tags(new)
    if not old_tag or not new_tag:
        raise ValueError("tag names must not be empty")
    if "," in new_tag:
        raise ValueError("a tag name cannot contain a comma")
    if new_tag == old_tag:
        raise ValueError("the new tag name is the same as the old one")
    changed = 0
    with _transaction(conn):
        for row in conn.execute("SELECT id, tags FROM recipes").fetchall():
            tags = split_tags(row["tags"])
            if old_tag not in tags:
                continue
            tags = [tag for tag in tags if tag != old_tag]
            if new_tag not in tags:
                tags.append(new_tag)
            _write_tags(conn, row["id"], tags)
            changed += 1
    return changed


def apply_tag(conn: sqlite3.Connection, recipe_ids: list[int], tag: str) -> int:
    """Add `tag` to each recipe that doesn't already have it; returns the count
    of recipes actually changed."""
    clean = normalize_tags(tag)
    if not clean or "," in clean:
        raise ValueError("enter a single tag name")
    changed = 0
    with _transaction(conn):
        for recipe_id in recipe_ids:
            row = conn.execute("SELECT tags FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
            if row is None:
                continue
            tags = split_tags(row["tags"])
            if clean in tags:
                continue
            tags.append(clean)
            _write_tags(conn, recipe_id, tags)
            changed += 1
    return changed


def remove_tag_from_recipes(
    conn: sqlite3.Connection, recipe_ids: list[int], tag: str
) -> int:
    """Drop `tag` from just the given recipes; returns how many changed."""
    clean = normalize_tags(tag)
    if not clean:
        raise ValueError("tag name must not be empty")
    changed = 0
    with _transaction(conn):
        for recipe_id in recipe_ids:
            row = conn.execute("SELECT tags FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
            if row is None:
                continue
            tags = split_tags(row["tags"])
            if clean not in tags:
                continue
            _write_tags(conn, recipe_id, [t for t in tags if t != clean])
            changed += 1
    return changed


def remove_tag(conn: sqlite3.Connection, tag: str) -> int:
    """Drop `tag` from every recipe; returns how many recipes changed."""
    clean = normalize_tags(tag)
    if not clean:
        raise ValueError("tag name must not be empty")
    changed = 0
    with _transaction(conn):
        for row in conn.execute("SELECT id, tags FROM recipes").fetchall():
            tags = split_tags(row["tags"])
            if clean not in tags:
                continue
            _write_tags(conn, row["id"], [t for t in tags if t != clean])
            changed += 1
    return changed
