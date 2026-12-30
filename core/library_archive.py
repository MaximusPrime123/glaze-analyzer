"""
A portable archive of the whole glaze library: one zip that holds the data as
versioned JSON plus every referenced photo.

A database backup (core.backup) is the right tool for "put this machine back
the way it was": it is a byte copy of one schema version. This is the right
tool for "move my library to the new laptop" or "keep a copy that still reads
in five years": the rows travel as JSON, materials are matched by name, and an
import into a library that already has some of them adds only what is missing.

Deliberately not included: `inventory_movements` and `undo_journal` (session
state, not library content), orphaned photos (nothing references them), and
absolute paths (everything is relative to the database's folder).

Import is idempotent by natural key: materials and clay bodies by name,
firings by date/cone/atmosphere/kiln, recipes by name (an imported copy is
recognised by its " (imported)" suffix). Importing the same archive twice adds
nothing the second time -- the point of an archive is that re-running it is
safe.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from core.database import schema_version
from core.recipe_files import RECIPE_FILES_SUBDIR

ARCHIVE_FORMAT = "glaze-analyzer-library"
ARCHIVE_VERSION = 1
MANIFEST_NAME = "manifest.json"
PHOTO_PREFIX = "photos/"

EXPORT_TABLES: tuple[str, ...] = (
    "materials",
    "clay_bodies",
    "clay_body_tests",
    "firings",
    "projects",
    "recipes",
    "recipe_items",
    "recipe_revisions",
    "recipe_photos",
    "firing_tests",
    "test_records",
    "limit_sets",
    "kiln_schedules",
    "inventory",
)

IMPORTED_SUFFIX = " (imported)"


@dataclass
class ExportResult:
    path: Path
    row_counts: dict[str, int]
    photos_written: int
    missing_photos: list[str] = field(default_factory=list)


@dataclass
class ArchiveInfo:
    schema_version: int
    exported_at: str
    row_counts: dict[str, int]
    photo_count: int
    missing_photos: list[str] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(self.row_counts.values())


@dataclass
class ImportResult:
    materials_added: int = 0
    materials_matched: int = 0
    bodies_added: int = 0
    firings_added: int = 0
    recipes_added: int = 0
    recipes_skipped: int = 0
    revisions_added: int = 0
    tests_added: int = 0
    inventory_added: int = 0
    photos_copied: int = 0
    projects_added: int = 0
    limit_sets_added: int = 0
    schedules_added: int = 0
    test_records_added: int = 0
    clay_body_tests_added: int = 0
    recipe_photos_added: int = 0
    skipped_recipe_names: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{self.recipes_added} recipe(s) imported, {self.recipes_skipped} already present, "
            f"{self.materials_added} material(s) added, {self.tests_added} firing test(s), "
            f"{self.photos_copied} photo(s), {self.clay_body_tests_added} clay body test(s)"
        )


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

def _dump_table(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    """Rows as plain dicts, independent of the connection's row factory."""
    cursor = conn.execute(f"SELECT * FROM {table}")
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _norm_photo(path: str) -> str:
    cleaned = (path or "").replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _referenced_photo_files(conn: sqlite3.Connection) -> list[str]:
    """Every distinct referenced photo path, hero photos included."""
    paths: list[str] = []
    seen: set[str] = set()
    for row in conn.execute("SELECT photo_paths FROM firing_tests").fetchall():
        try:
            entries = json.loads(row["photo_paths"])
        except (TypeError, ValueError):
            entries = []
        for entry in entries or []:
            normalized = _norm_photo(str(entry))
            if normalized and normalized not in seen:
                seen.add(normalized)
                paths.append(normalized)
    for row in conn.execute("SELECT hero_photo FROM recipes WHERE hero_photo != ''").fetchall():
        normalized = _norm_photo(row["hero_photo"])
        if normalized and normalized not in seen:
            seen.add(normalized)
            paths.append(normalized)
    for row in conn.execute("SELECT photo_path FROM recipe_photos WHERE photo_path != ''").fetchall():
        normalized = _norm_photo(row["photo_path"])
        if normalized and normalized not in seen:
            seen.add(normalized)
            paths.append(normalized)
    return paths


def export_archive(
    conn: sqlite3.Connection,
    db_path: Path | str,
    out_zip: Path | str,
) -> ExportResult:
    """Write the whole library and its referenced photos to `out_zip`.

    The zip is replaced if it exists. Photos that are referenced but missing
    on disk are listed in the manifest rather than silently dropped, so an
    archive can say "this one was already broken when I made it".
    """
    db_path = Path(db_path)
    data_root = db_path.resolve().parent
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    tables = {table: _dump_table(conn, table) for table in EXPORT_TABLES}
    row_counts = {table: len(rows) for table, rows in tables.items()}

    referenced = _referenced_photo_files(conn)
    present: list[str] = []
    missing: list[str] = []
    for relative in referenced:
        source = (data_root / relative).resolve()
        if source.is_file() and source.is_relative_to(data_root):
            present.append(relative)
        else:
            missing.append(relative)

    manifest = {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "schema_version": schema_version(conn),
        "exported_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"),
        "row_counts": row_counts,
        "photo_count": len(present),
        "missing_photos": missing,
        "tables": tables,
    }

    partial = Path(str(out_zip) + ".part")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=1))
            for relative in present:
                archive.write(data_root / relative, PHOTO_PREFIX + relative)
        partial.replace(out_zip)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise

    return ExportResult(out_zip, row_counts, len(present), missing)


def _read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        raw = archive.read(MANIFEST_NAME)
    except KeyError as exc:
        raise ValueError("Not a glaze library archive (no manifest.json).") from exc
    try:
        manifest = json.loads(raw)
    except ValueError as exc:
        raise ValueError("The archive's manifest is not readable JSON.") from exc
    if not isinstance(manifest, dict):
        raise ValueError("The archive's manifest is not a JSON object.")
    if manifest.get("format") != ARCHIVE_FORMAT:
        raise ValueError("This zip is not a glaze library archive.")
    try:
        version = int(manifest.get("version", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("The archive's manifest has no valid format version.") from exc
    if version > ARCHIVE_VERSION:
        raise ValueError(
            "This archive was written by a newer version of the app "
            f"(format {manifest.get('version')}, this build reads {ARCHIVE_VERSION})."
        )
    return manifest


def inspect_archive(zip_path: Path | str) -> ArchiveInfo:
    """Read an archive's manifest without touching the library."""
    with zipfile.ZipFile(Path(zip_path)) as archive:
        manifest = _read_manifest(archive)
        photo_count = sum(
            1
            for name in archive.namelist()
            if name.startswith(PHOTO_PREFIX) and not name.endswith("/")
        )
    return ArchiveInfo(
        schema_version=int(manifest.get("schema_version", 0)),
        exported_at=str(manifest.get("exported_at", "")),
        row_counts={key: int(value) for key, value in (manifest.get("row_counts") or {}).items()},
        photo_count=photo_count,
        missing_photos=list(manifest.get("missing_photos") or []),
    )


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------

def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]


def _insert(conn: sqlite3.Connection, table: str, values: dict[str, Any]) -> int:
    allowed = set(_table_columns(conn, table))
    columns = [column for column in values if column in allowed]
    if not columns:
        raise ValueError(f"Nothing to insert into {table}")
    cursor = conn.execute(
        f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
        tuple(values[column] for column in columns),
    )
    return int(cursor.lastrowid)


def _photo_recipe_id(path: str) -> Optional[int]:
    """The recipe id named by a stored photo path, if it names one."""
    parts = PurePosixPath(_norm_photo(path)).parts
    if len(parts) >= 3 and parts[0] == RECIPE_FILES_SUBDIR and parts[1].isdigit():
        return int(parts[1])
    return None


def _map_photo_path(path: str, recipe_map: dict[int, int]) -> str:
    """Point a photo path at the imported recipe's folder.

    Paths that do not name a recipe folder (a hand-edited absolute path, say)
    are returned unchanged -- they are reported later by
    core.recipe_files.missing_photos instead of being guessed at.
    """
    normalized = _norm_photo(path)
    parts = PurePosixPath(normalized).parts
    if len(parts) >= 3 and parts[0] == RECIPE_FILES_SUBDIR and parts[1].isdigit():
        source_id = int(parts[1])
        if source_id in recipe_map:
            return "/".join((RECIPE_FILES_SUBDIR, str(recipe_map[source_id]), *parts[2:]))
    return normalized


def _remap_snapshot(raw: str, material_map: dict[int, int]) -> str:
    """Re-point a frozen revision at the imported material ids.

    Without this the revision's item ids would name materials in the source
    database -- which may be different materials, or missing entirely -- while
    its frozen analyses (and so the chemistry) would silently describe
    something else.
    """
    try:
        snapshot = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    for item in snapshot.get("items", []):
        try:
            material_id = int(item.get("material_id"))
        except (TypeError, ValueError):
            continue
        item["material_id"] = material_map.get(material_id, material_id)
    materials = snapshot.get("materials")
    if isinstance(materials, dict):
        remapped: dict[str, Any] = {}
        for key, value in materials.items():
            try:
                source_id = int(key)
            except (TypeError, ValueError):
                remapped[key] = value
                continue
            remapped[str(material_map.get(source_id, source_id))] = value
        snapshot["materials"] = remapped
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"))


def _firing_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    """What two rows must share before one can answer for the other."""
    return tuple(
        str(row.get(name) or "") for name in ("date_fired", "cone_fired", "atmosphere", "kiln")
    )


def _take_firing(
    candidates: list[dict[str, Any]], row: dict[str, Any]
) -> Optional[dict[str, Any]]:
    """Pick one existing load for an archive load, and consume it.

    A kiln can fire twice on one day at one cone in one atmosphere, so two
    archive loads can share a date, cone, atmosphere and kiln. The same
    existing row must never answer for both: whichever archive load has no
    row left keeps a load of its own (the caller inserts one), so a load's
    second test stays on its own load instead of joining the first.

    Among several, the row that also matches the notes, the schedule and the
    creation time wins -- that is the row an earlier import of this archive
    wrote. A row is removed from `candidates` once taken.
    """
    if not candidates:
        return None

    def score(index: int) -> tuple[int, int]:
        matched = sum(
            1
            for name in ("notes", "schedule_json", "created_at")
            if str(candidates[index].get(name) or "") == str(row.get(name) or "")
        )
        return matched, -index

    return candidates.pop(max(range(len(candidates)), key=score))


def _existing_recipe_ids(conn: sqlite3.Connection, name: str) -> list[int]:
    # Escape LIKE's wildcards: a recipe literally named "50% cobalt" must not
    # match every recipe whose name starts with "50".
    escaped = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute(
        "SELECT id FROM recipes WHERE name = ? OR name LIKE ? ESCAPE '\\' ORDER BY id",
        (name, escaped + IMPORTED_SUFFIX + "%"),
    ).fetchall()
    return [int(row["id"]) for row in rows]


def _unique_imported_name(conn: sqlite3.Connection, name: str) -> str:
    candidate = f"{name}{IMPORTED_SUFFIX}"
    counter = 2
    while conn.execute("SELECT 1 FROM recipes WHERE name = ?", (candidate,)).fetchone():
        candidate = f"{name}{IMPORTED_SUFFIX} {counter}"
        counter += 1
    return candidate


def import_archive(
    conn: sqlite3.Connection,
    db_path: Path | str,
    zip_path: Path | str,
) -> ImportResult:
    """Add everything in `zip_path` that is not already in this library.

    One transaction: a failure part-way leaves the library exactly as it was.
    Photo files are copied before the commit, so a copy failure also aborts the
    rows that would have referenced them (a stray file is harmless and the
    cleanup tool removes it; a row pointing at nothing is not).
    """
    db_path = Path(db_path)
    data_root = db_path.resolve().parent
    result = ImportResult()

    with zipfile.ZipFile(Path(zip_path)) as archive:
        manifest = _read_manifest(archive)
        tables = manifest.get("tables") or {}
        if not isinstance(tables, dict):
            raise ValueError("The archive's manifest has no table data.")

        try:
            material_map: dict[int, int] = {}
            for row in tables.get("materials", []):
                existing = conn.execute(
                    "SELECT id FROM materials WHERE name = ?", (row["name"],)
                ).fetchone()
                if existing:
                    material_map[int(row["id"])] = int(existing["id"])
                    result.materials_matched += 1
                    continue
                values = {key: value for key, value in row.items() if key != "id"}
                material_map[int(row["id"])] = _insert(conn, "materials", values)
                result.materials_added += 1

            body_map: dict[int, int] = {}
            added_body_recipes: dict[int, int] = {}
            for row in tables.get("clay_bodies", []):
                existing = conn.execute(
                    "SELECT id FROM clay_bodies WHERE name = ?", (row["name"],)
                ).fetchone()
                if existing:
                    body_map[int(row["id"])] = int(existing["id"])
                    continue
                # The linked recipe is imported later, so insert the body
                # without the foreign key and link it once recipe ids are
                # remapped below.
                values = {
                    key: value
                    for key, value in row.items()
                    if key not in ("id", "recipe_id")
                }
                new_body_id = _insert(conn, "clay_bodies", values)
                body_map[int(row["id"])] = new_body_id
                if row.get("recipe_id"):
                    added_body_recipes[new_body_id] = int(row["recipe_id"])
                result.bodies_added += 1

            for row in tables.get("clay_body_tests", []):
                target_body = body_map.get(int(row["clay_body_id"]))
                if target_body is None:
                    continue
                values = {
                    key: value
                    for key, value in row.items()
                    if key not in ("id", "clay_body_id")
                }
                values["clay_body_id"] = target_body
                exists = conn.execute(
                    """
                    SELECT 1 FROM clay_body_tests
                    WHERE clay_body_id = ? AND cone = ?
                      AND water_absorption IS ? AND fired_shrinkage IS ?
                      AND density IS ? AND strength IS ?
                      AND created_at = ?
                    LIMIT 1
                    """,
                    (
                        target_body,
                        values.get("cone", ""),
                        values.get("water_absorption"),
                        values.get("fired_shrinkage"),
                        values.get("density"),
                        values.get("strength"),
                        values.get("created_at"),
                    ),
                ).fetchone()
                if exists:
                    continue
                _insert(conn, "clay_body_tests", values)
                result.clay_body_tests_added += 1

            project_map: dict[int, int] = {}
            for row in tables.get("projects", []):
                existing = conn.execute(
                    "SELECT id FROM projects WHERE name = ?", (row["name"],)
                ).fetchone()
                if existing:
                    project_map[int(row["id"])] = int(existing["id"])
                    continue
                values = {key: value for key, value in row.items() if key != "id"}
                project_map[int(row["id"])] = _insert(conn, "projects", values)
                result.projects_added += 1

            for row in tables.get("limit_sets", []):
                existing = conn.execute(
                    "SELECT 1 FROM limit_sets WHERE name = ?", (row["name"],)
                ).fetchone()
                if existing:
                    continue
                values = {key: value for key, value in row.items() if key != "id"}
                _insert(conn, "limit_sets", values)
                result.limit_sets_added += 1

            for row in tables.get("kiln_schedules", []):
                existing = conn.execute(
                    "SELECT 1 FROM kiln_schedules WHERE name = ?", (row["name"],)
                ).fetchone()
                if existing:
                    continue
                values = {key: value for key, value in row.items() if key != "id"}
                _insert(conn, "kiln_schedules", values)
                result.schedules_added += 1

            # Loads already here, grouped by what makes two loads look alike.
            # Each one can answer for at most one archive load (see
            # _take_firing): a second test on a same-day load must not have its
            # record folded into the first.
            firing_candidates: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
            for existing in conn.execute(
                """
                SELECT id, date_fired, cone_fired, atmosphere, kiln, notes,
                       schedule_json, created_at
                FROM firings ORDER BY id
                """
            ).fetchall():
                load = {name: existing[name] for name in existing.keys()}
                firing_candidates.setdefault(_firing_key(load), []).append(load)

            firing_map: dict[int, int] = {}
            for row in tables.get("firings", []):
                matched = _take_firing(firing_candidates.get(_firing_key(row), []), row)
                if matched is not None:
                    firing_map[int(row["id"])] = int(matched["id"])
                    continue
                values = {name: value for name, value in row.items() if name != "id"}
                firing_map[int(row["id"])] = _insert(conn, "firings", values)
                result.firings_added += 1

            # Every source recipe id, skipped or not, mapped to the recipe it
            # names here. A layered firing needs this for its top glaze: the
            # top is often a recipe the library already has, and a copied id
            # would name a different recipe.
            recipe_target: dict[int, int] = {}
            recipe_map: dict[int, int] = {}
            # Only recipes that were already here (or an earlier same-name
            # row of this archive not yet paired) can answer for an archive
            # recipe. Checking the table after each insert made a second
            # archive recipe with the same name look "already present" and
            # drop it. Each existing row answers for one archive recipe.
            added_recipe_ids: set[int] = set()
            paired_recipe_ids: set[int] = set()
            for row in tables.get("recipes", []):
                source_id = int(row["id"])
                existing_id = next(
                    (
                        recipe_id
                        for recipe_id in _existing_recipe_ids(conn, row["name"])
                        if recipe_id not in added_recipe_ids
                        and recipe_id not in paired_recipe_ids
                    ),
                    None,
                )
                if existing_id is not None:
                    paired_recipe_ids.add(existing_id)
                    recipe_target[source_id] = existing_id
                    result.recipes_skipped += 1
                    result.skipped_recipe_names.append(row["name"])
                    continue
                values = {
                    key: value
                    for key, value in row.items()
                    if key not in ("id", "parent_recipe_id", "hero_photo", "project_id")
                }
                values["name"] = _unique_imported_name(conn, row["name"])
                values["hero_photo"] = ""
                values["project_id"] = (
                    project_map.get(int(row["project_id"]))
                    if row.get("project_id")
                    else None
                )
                new_id = _insert(conn, "recipes", values)
                added_recipe_ids.add(new_id)
                recipe_map[source_id] = new_id
                recipe_target[source_id] = new_id
                # The hero path is remapped only now: the destination folder is
                # named after the id this recipe just received.
                hero_photo = _map_photo_path(row.get("hero_photo", ""), recipe_map)
                if hero_photo:
                    conn.execute(
                        "UPDATE recipes SET hero_photo = ? WHERE id = ?",
                        (hero_photo, new_id),
                    )
                result.recipes_added += 1

            # Parent links need every recipe inserted first. The same mapping
            # links imported clay bodies to their recipes.
            for row in tables.get("recipes", []):
                source_id = int(row["id"])
                if source_id not in recipe_map:
                    continue
                parent_id = row.get("parent_recipe_id")
                parent_new = recipe_target.get(int(parent_id)) if parent_id else None
                conn.execute(
                    "UPDATE recipes SET parent_recipe_id = ? WHERE id = ?",
                    (parent_new, recipe_map[source_id]),
                )
            for new_body_id, source_recipe_id in added_body_recipes.items():
                target_recipe_id = recipe_target.get(source_recipe_id)
                if target_recipe_id is not None:
                    conn.execute(
                        "UPDATE clay_bodies SET recipe_id = ? WHERE id = ?",
                        (target_recipe_id, new_body_id),
                    )

            for row in tables.get("recipe_items", []):
                source_recipe = int(row["recipe_id"])
                if source_recipe not in recipe_map:
                    continue
                material_new = material_map.get(int(row["material_id"]))
                if material_new is None:
                    continue
                _insert(
                    conn,
                    "recipe_items",
                    {
                        "recipe_id": recipe_map[source_recipe],
                        "material_id": material_new,
                        "amount": row["amount"],
                        "amount_unit": row.get("amount_unit", "percent"),
                        "is_addition": row.get("is_addition", 0),
                    },
                )

            for row in tables.get("recipe_photos", []):
                source_recipe = int(row["recipe_id"])
                if source_recipe not in recipe_map:
                    continue
                photo_path = _map_photo_path(row.get("photo_path", ""), recipe_map)
                if not photo_path:
                    continue
                values = {
                    key: value
                    for key, value in row.items()
                    if key not in ("id", "recipe_id", "photo_path") and value is not None
                }
                values.update(
                    {
                        "recipe_id": recipe_map[source_recipe],
                        "photo_path": photo_path,
                    }
                )
                _insert(conn, "recipe_photos", values)
                result.recipe_photos_added += 1

            revision_map: dict[int, int] = {}
            for row in tables.get("recipe_revisions", []):
                source_recipe = int(row["recipe_id"])
                if source_recipe not in recipe_map:
                    continue
                revision_map[int(row["id"])] = _insert(
                    conn,
                    "recipe_revisions",
                    {
                        "recipe_id": recipe_map[source_recipe],
                        "saved_at": row.get("saved_at"),
                        "snapshot": _remap_snapshot(row.get("snapshot", "{}"), material_map),
                    },
                )
                result.revisions_added += 1

            firing_test_map: dict[int, int] = {}
            for row in tables.get("firing_tests", []):
                source_recipe = int(row["recipe_id"])
                if source_recipe not in recipe_map:
                    continue
                photo_paths = row.get("photo_paths", "[]")
                try:
                    paths = json.loads(photo_paths)
                except (TypeError, ValueError):
                    paths = []
                remapped_paths = [_map_photo_path(str(path), recipe_map) for path in paths]
                # A caption is keyed by its photo's path, so a path that moves
                # into the new recipe folder must carry its caption with it;
                # an old archive has no captions at all.
                try:
                    caption_map = json.loads(row.get("photo_captions") or "{}")
                except (TypeError, ValueError):
                    caption_map = {}
                remapped_captions = {
                    _map_photo_path(str(path), recipe_map): caption
                    for path, caption in (caption_map or {}).items()
                }
                values = {
                    key: value
                    for key, value in row.items()
                    if key
                    not in (
                        "id",
                        "recipe_id",
                        "top_recipe_id",
                        "clay_body_id",
                        "firing_id",
                        "recipe_revision_id",
                        "photo_paths",
                    )
                }
                values.update(
                    {
                        "recipe_id": recipe_map[source_recipe],
                        "top_recipe_id": recipe_target.get(int(row["top_recipe_id"]))
                        if row.get("top_recipe_id")
                        else None,
                        "clay_body_id": body_map.get(int(row["clay_body_id"]))
                        if row.get("clay_body_id")
                        else None,
                        "firing_id": firing_map.get(int(row["firing_id"]))
                        if row.get("firing_id")
                        else None,
                        "recipe_revision_id": revision_map.get(int(row["recipe_revision_id"]))
                        if row.get("recipe_revision_id")
                        else None,
                        "photo_paths": json.dumps(remapped_paths),
                        "photo_captions": json.dumps(remapped_captions),
                    }
                )
                firing_test_map[int(row["id"])] = _insert(conn, "firing_tests", values)
                result.tests_added += 1

            for row in tables.get("test_records", []):
                source_recipe = int(row["recipe_id"])
                if source_recipe not in recipe_map:
                    continue
                values = {
                    key: value
                    for key, value in row.items()
                    if key not in ("id", "recipe_id", "firing_test_id")
                }
                values["recipe_id"] = recipe_map[source_recipe]
                values["firing_test_id"] = (
                    firing_test_map.get(int(row["firing_test_id"]))
                    if row.get("firing_test_id")
                    else None
                )
                dedupe = (
                    values["recipe_id"],
                    values["firing_test_id"],
                    values.get("test_type", ""),
                    values.get("date_tested", ""),
                    values.get("result", ""),
                    values.get("value"),
                    values.get("unit", ""),
                    values.get("method", ""),
                    values.get("notes", ""),
                )
                if conn.execute(
                    """
                    SELECT 1 FROM test_records
                    WHERE recipe_id = ? AND firing_test_id IS ?
                      AND test_type = ? AND date_tested = ? AND result = ?
                      AND value IS ? AND unit = ? AND method = ? AND notes = ?
                    LIMIT 1
                    """,
                    dedupe,
                ).fetchone():
                    continue
                _insert(conn, "test_records", values)
                result.test_records_added += 1

            for row in tables.get("inventory", []):
                material_new = material_map.get(int(row["material_id"]))
                if material_new is None:
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM inventory WHERE material_id = ?", (material_new,)
                ).fetchone()
                if exists:
                    continue
                quantity = row.get("quantity", 0.0)
                unit = row.get("unit", "lb")
                _insert(
                    conn,
                    "inventory",
                    {
                        "material_id": material_new,
                        "quantity": quantity,
                        "unit": unit,
                        "reorder_threshold": row.get("reorder_threshold"),
                    },
                )
                conn.execute(
                    """
                    INSERT INTO inventory_movements (material_id, delta, unit, reason, note)
                    VALUES (?, ?, ?, 'opening', 'Carried in from a library archive.')
                    """,
                    (material_new, quantity, unit),
                )
                result.inventory_added += 1

            # Photos: only files for recipes that were actually imported, so an
            # archive never drags an existing recipe's pictures over its own.
            destination_root = data_root / RECIPE_FILES_SUBDIR
            for name in archive.namelist():
                if not name.startswith(PHOTO_PREFIX) or name.endswith("/"):
                    continue
                relative = name[len(PHOTO_PREFIX):]
                source_recipe = _photo_recipe_id(relative)
                if source_recipe is None or source_recipe not in recipe_map:
                    # Belongs to a recipe that was skipped (or is not a recipe
                    # folder at all) -- leave the existing library untouched.
                    # Comparing the remapped path instead would be wrong: an
                    # import onto an empty library maps id 1 to id 1, so a
                    # real photo would look like an unchanged skip.
                    continue
                mapped = _map_photo_path(relative, recipe_map)
                destination = (data_root / mapped).resolve()
                if not destination.is_relative_to(destination_root.resolve()):
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
                result.photos_copied += 1

            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    return result
